// dig-a online: the one small function behind the static viewer (docs/online.md).
//
// Portable: it speaks the web's own Request and Response, so the same code runs as a Cloudflare Pages Function, a Vercel
// function and under node for local tests (dev.mjs). Only an adapter differs: it hands over the request and an `env` of
// strings. Nothing secret is in the site: the store's access, the session key and the users live in env (or in a users
// file in the private part of the store). The store is an R2 bucket bound as DIGA_BUCKET (Cloudflare), else a WebDAV folder.
//
// Routes, under /fn/:
//   POST login {user, password}       a signed, httpOnly session cookie
//   POST logout                       clears it
//   GET  me                           {user} or {user: null}
//   POST write {slug, kind, ...}      one reviewer write (kinds: comment, fix, answer, close, reopen, edit, delete, send, and R48's
//                                     settle {page, ref, row, col | issue, action, value, held, issues, confidence?} or {page, line, answer, text?} and unsettle {id}) -> ONE new JSON file <slug>/reviews/<time>-<user>-<id>.json (WebDAV PUT,
//                                     never overwritten, never appended: concurrent reviewers cannot conflict)
//   GET  comments?slug=               <slug>/comments.json (written by `dig-a publish`) and the review files not yet imported
//   GET  img/<path>                   images/<path> from the Nextcloud folder, when images are kept behind the login (DIGA_IMAGES=proxy)
//
// env: DIGA_SECRET (session key, 32+ characters), DIGA_USERS ("name:pbkdf2$..." lines, or JSON {name: hash}) and/or
// DIGA_USERS_FILE (a path in the store, e.g. users.txt), DIGA_BUCKET (an R2 binding, not a string) or else NC_DAV_URL
// (WebDAV URL of the folder), NC_USER, NC_APP_PASSWORD, DIGA_IMAGES ("share" or "proxy"), DIGA_PRIVATE ("1": the site's data needs a login too, see gate()),
// DIGA_INSECURE_COOKIE ("1" only for a local http test).

const enc = new TextEncoder();
const COOKIE = "diga_session";
const DAY = 86400;
const SESSION_DAYS = 14;
const MAX_BODY = 16384;
const LIST_TTL = 10_000;          // a book's listing and comments.json are cached this long (ms) in one running instance
const MAX_GETS = 40;              // review files fetched per call (Cloudflare's free plan allows 50 subrequests per call)
const KINDS = ["comment", "answer", "close", "reopen", "edit", "delete", "send", "fix", "settle", "unsettle"];
const ACTIONS = ["as_printed", "fix", "use", "untold"];   // a reviewer's decision on a figure (R48), as the local viewer's /api/settle takes it
const RE = {
  slug: /^[\w.-]{1,80}$/, user: /^[a-z0-9][a-z0-9._-]{0,31}$/, key: /^[\w.-]{1,80}$/,
  cid: /^(c\d{1,6}|w-[a-z0-9]{6,24})$/, wid: /^w-[a-z0-9]{6,24}$/, issue: /^i\d{1,6}$/, path: /^[\w.-]+\/[\w.-]+\.(jpg|jpeg|png)$/,
};

// ---- small helpers ---------------------------------------------------------------------------

const json = (obj, status = 200, headers = {}) => new Response(JSON.stringify(obj), {
  status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...headers } });
const fail = (msg, status = 400) => json({ error: msg }, status);
const b64u = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64 = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
const now = () => Math.floor(Date.now() / 1000);

async function hmac(secret, text) {
  const k = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return b64u(await crypto.subtle.sign("HMAC", k, enc.encode(text)));
}

function same(a, b) {               // constant-time string compare
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

// "pbkdf2$<iterations>$<salt b64>$<hash b64>" as `dig-a reviews user` writes it (PBKDF2-HMAC-SHA256, 32 bytes)
export async function checkPassword(password, stored) {
  const m = /^pbkdf2\$(\d{1,7})\$([A-Za-z0-9+/=_-]+)\$([A-Za-z0-9+/=_-]+)$/.exec(stored || "");
  if (!m || typeof password !== "string" || password.length > 200) return false;
  const iter = Math.min(+m[1], 100000);           // Workers cap PBKDF2 at 100000 iterations
  const k = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: unb64(m[2]), iterations: iter }, k, 256);
  return same(b64u(bits), b64u(unb64(m[3])));
}

export function parseUsers(text) {
  const out = {};
  text = String(text || "").trim();
  if (!text) return out;
  if (text.startsWith("{")) {
    try { Object.assign(out, JSON.parse(text)); } catch (e) { /* ignored: not JSON */ }
    return out;
  }
  for (const line of text.split(/[\n;]+/)) {
    const t = line.trim();
    if (!t || t.startsWith("#")) continue;
    const i = t.indexOf(":");
    if (i > 0) out[t.slice(0, i).trim()] = t.slice(i + 1).trim();
  }
  return out;
}

// ---- state kept by one running instance (a best effort: instances come and go) ---------------------

const MEM = { lists: new Map(), files: new Map(), users: null, books: null, rate: new Map() };

export function _reset() {          // for tests
  MEM.lists.clear(); MEM.files.clear(); MEM.users = null; MEM.books = null; MEM.rate.clear();
}

function limited(key, max, windowSec) {
  const t = now(), w = (MEM.rate.get(key) || []).filter(x => x > t - windowSec);
  if (w.length >= max) { MEM.rate.set(key, w); return true; }
  w.push(t); MEM.rate.set(key, w);
  if (MEM.rate.size > 5000) MEM.rate.clear();
  return false;
}

// ---- the store: a Cloudflare R2 bucket, or a WebDAV folder (Nextcloud) --------------------------------
// Both give the same four calls on paths relative to the tree `dig-a publish` writes in OUT/cloud: get (a Response),
// text (or null), put (a new file only: an existing one is never replaced) and list (the .json names directly in a folder).

function store(env) {
  const b = env.DIGA_BUCKET;
  if (b && typeof b.put === "function" && typeof b.list === "function") return r2(b);
  return dav(env);
}

function r2(bucket) {              // an R2 bucket bound to the function as DIGA_BUCKET (Cloudflare Pages: Settings → Bindings)
  return {
    async get(p) {
      const o = await bucket.get(p);
      return o ? new Response(o.body, { status: 200 }) : new Response("", { status: 404 });
    },
    async text(p) { const o = await bucket.get(p); return o ? o.text() : null; },
    async put(p, body) {
      // reviewer files have a time and a random id in their name, so two writers never pick the same one; never replace one anyway
      if (await bucket.head(p)) return new Response("", { status: 412 });
      await bucket.put(p, body, { httpMetadata: { contentType: "application/json" } });
      return new Response("", { status: 201 });
    },
    async list(p) {
      const out = [];
      let cursor;
      do {
        const r = await bucket.list({ prefix: p.replace(/\/+$/, "") + "/", delimiter: "/", cursor });
        for (const o of r.objects) {
          const name = o.key.split("/").pop();
          if (/^[\w.-]+\.json$/.test(name)) out.push(name);
        }
        cursor = r.truncated ? r.cursor : undefined;
      } while (cursor);
      return out.sort();
    },
  };
}

function dav(env) {
  const base = String(env.NC_DAV_URL || "").replace(/\/+$/, "");
  if (!base) throw new Error("no store: bind an R2 bucket as DIGA_BUCKET, or set NC_DAV_URL (docs/online.md)");
  const auth = "Basic " + btoa(`${env.NC_USER || ""}:${env.NC_APP_PASSWORD || ""}`);
  const url = p => base + "/" + p.split("/").map(encodeURIComponent).join("/");
  const req = (method, p, opt = {}) => fetch(url(p), { method, ...opt, headers: { authorization: auth, ...(opt.headers || {}) } });
  return {
    async get(p) { return req("GET", p); },
    async text(p) { const r = await req("GET", p); return r.ok ? r.text() : null; },
    async put(p, body) {
      const opt = { body, headers: { "content-type": "application/json", "if-none-match": "*" } };
      let r = await req("PUT", p, opt);
      if (r.status === 404 || r.status === 409) {           // a missing folder: make it, then try again
        const parts = p.split("/").slice(0, -1);
        for (let i = 1; i <= parts.length; i++) await req("MKCOL", parts.slice(0, i).join("/"));
        r = await req("PUT", p, opt);
      }
      return r;
    },
    async list(p) {                                          // names of the files directly in a folder
      const r = await req("PROPFIND", p + "/", { headers: { depth: "1", "content-type": "application/xml" },
        body: '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>' });
      if (r.status === 404) return [];
      if (!r.ok) throw new Error(`PROPFIND ${p}: ${r.status}`);
      const xml = await r.text(), out = [];
      for (const m of xml.matchAll(/<(?:[\w-]+:)?href>([^<]+)<\/(?:[\w-]+:)?href>/g)) {
        const name = decodeURIComponent(m[1].replace(/\/+$/, "").split("/").pop());
        if (/^[\w.-]+\.json$/.test(name)) out.push(name);
      }
      return out.sort();
    },
  };
}

async function users(env) {
  // a users file is read again after a minute: taking a user out of it ends their session within a minute
  if (MEM.users && MEM.users.k === env.DIGA_USERS && MEM.users.t > Date.now() - 60_000) return MEM.users.v;
  const v = parseUsers(env.DIGA_USERS);
  if (env.DIGA_USERS_FILE) {
    try { Object.assign(v, parseUsers(await store(env).text(env.DIGA_USERS_FILE))); } catch (e) { /* env users still work */ }
  }
  MEM.users = { t: Date.now(), k: env.DIGA_USERS, v };
  return v;
}

async function books(env) {         // the slugs `dig-a publish` wrote to books.json in the Nextcloud folder
  if (MEM.books && MEM.books.t > Date.now() - 300_000) return MEM.books.v;
  let v = null;
  const S = store(env);             // no store set up is said as such, not as "no such book"
  try { v = JSON.parse(await S.text("books.json") || "null"); } catch (e) { v = null; }
  v = Array.isArray(v) ? v : (v && v.books) || [];
  MEM.books = { t: Date.now(), v: new Set(v.map(b => typeof b === "string" ? b : b.slug)) };
  return MEM.books.v;
}

// ---- sessions --------------------------------------------------------------------------------------

function secret(env) {
  const s = env.DIGA_SECRET || "";
  if (s.length < 32) throw new Error("DIGA_SECRET must be set, 32 characters or more");
  return s;
}

function cookieOf(request, name) {
  for (const part of (request.headers.get("cookie") || "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) return part.slice(i + 1).trim();
  }
  return null;
}

export async function sessionUser(request, env) {
  const c = cookieOf(request, COOKIE);
  if (!c) return null;
  const [u, exp, sig] = c.split(".");
  if (!u || !exp || !sig || +exp < now()) return null;
  let user;
  try { user = new TextDecoder().decode(unb64(u)); } catch (e) { return null; }
  if (!RE.user.test(user) || !same(sig, await hmac(secret(env), `${u}.${exp}`))) return null;
  const known = await users(env);
  return Object.prototype.hasOwnProperty.call(known, user) ? user : null;     // a user taken out of the list is out at once
}

function cookie(request, env, value, maxAge) {
  const insecure = env.DIGA_INSECURE_COOKIE === "1" && new URL(request.url).protocol === "http:";
  return `${COOKIE}=${value}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${maxAge}${insecure ? "" : "; Secure"}`;
}

// ---- input -----------------------------------------------------------------------------------------

async function body(request) {
  if (!(request.headers.get("content-type") || "").startsWith("application/json")) throw new Bad("send application/json", 415);
  const t = await request.text();
  if (t.length > MAX_BODY) throw new Bad("too large", 413);
  try { return JSON.parse(t || "{}"); } catch (e) { throw new Bad("not JSON"); }
}

class Bad extends Error { constructor(m, status = 400) { super(m); this.status = status; } }

const str = (v, n, name) => {
  if (v == null || v === "") return undefined;
  if (typeof v !== "string") throw new Bad(`${name} must be text`);
  v = v.trim();
  if (v.length > n) throw new Bad(`${name}: at most ${n} characters`);
  return v || undefined;
};

// one write as the reviewer sent it -> the record kept in the Nextcloud folder (only known fields, each checked)
export function validate(d, user, knownBooks) {
  if (!d || typeof d !== "object" || Array.isArray(d)) throw new Bad("send a JSON object");
  const kind = d.kind;
  if (!KINDS.includes(kind)) throw new Bad(`kind: one of ${KINDS.join(", ")}`);
  const slug = String(d.slug || "");
  if (!RE.slug.test(slug) || (knownBooks && !knownBooks.has(slug))) throw new Bad("no such book", 404);
  const out = { v: 1, kind, slug };
  if (kind === "settle") return settle(d, out, user);
  if (kind === "unsettle") {          // the reviewer takes back a settle of theirs not yet brought into the book
    if (typeof d.id !== "string" || !RE.wid.test(d.id)) throw new Bad("id: the settle taken back, such as w-1a2b3c");
    out.id = d.id;
    const t = str(d.text, 4000, "text");
    if (t !== undefined) out.text = t;
    out.user = user;
    return out;
  }
  if (kind === "comment" || kind === "fix") {
    const page = d.page;
    if (!Number.isInteger(page) || page < 1 || page > 100000) throw new Bad("page: the pdf page number");
    out.page = page;
    if (d.ref != null) {
      if (typeof d.ref !== "string" || !d.ref.startsWith(`${slug}/p${page}/`) || !RE.key.test(d.ref.split("/")[2] || "") || d.ref.split("/").length !== 3)
        throw new Bad("ref must be an element on this page");
      out.ref = d.ref;
    }
    for (const k of ["row", "col"]) {
      if (d[k] == null) continue;
      if (typeof d[k] !== "string" || !RE.key.test(d[k]) || !out.ref) throw new Bad("row and col are ids such as r002 and maize, on an element");
      out[k] = d[k];
    }
    if (d.box != null) {
      const b = d.box;
      if (!(Array.isArray(b) && b.length === 4 && b.every(x => typeof x === "number" && isFinite(x)) && 0 <= b[0] && b[0] < b[2] && b[2] <= 1000 && 0 <= b[1] && b[1] < b[3] && b[3] <= 1000))
        throw new Bad("box must be [x0, y0, x1, y1] in permille");
      out.box = b.map(x => Math.round(x * 10) / 10);
    }
    if (d.targets != null) {          // R32: a comment may point at several things at once
      if (!Array.isArray(d.targets) || d.targets.length > 60) throw new Bad("targets: a list of 1 to 60 things on this page");
      out.targets = d.targets.map(t => target(t, slug, page));
      if (!out.targets.length) delete out.targets;
    }
    out.text = str(d.text, 4000, "text");
    for (const [k, n] of [["label", 200], ["column", 200], ["value", 500]]) { const v = str(d[k], n, k); if (v !== undefined) out[k] = v; }
    if (kind === "comment") {
      if (!out.text) throw new Bad("a comment needs some text (at most 4000 characters)");
      if (d.doubt === true) { if (!out.ref) throw new Bad("a doubt is raised on an element, a row or a cell"); out.doubt = true; }
      if (d.send === true) out.send = true;
    } else {
      if (!out.row || !out.col) throw new Bad("a fix is proposed for one cell (ref, row, col)");
      out.proposed = str(d.proposed, 200, "proposed");
      if (out.proposed === undefined) throw new Bad("proposed: the value the cell should hold");
      out.seen = str(d.seen, 500, "seen");
      if (out.seen === undefined) throw new Bad("seen: what the scan shows at that cell, as printed");
    }
  } else {
    if (typeof d.id !== "string" || !RE.cid.test(d.id)) throw new Bad("id: the comment, such as c003 or w-1a2b3c");
    out.id = d.id;
    const t = str(d.text, 4000, "text");
    if ((kind === "answer" || kind === "edit") && !t) throw new Bad(`an ${kind} needs some text`);
    if (t !== undefined && kind !== "delete" && kind !== "send") out.text = t;
  }
  out.user = user;
  return out;
}

// R48: a reviewer's decision on one figure, or on a doubt on a whole line or table: what the local viewer's /api/settle takes
// (ref, row, col, action, value, ocr_differs, or ref, issue, action as_printed), plus what the reviewer saw when they decided:
// `held` the cell's value then, `issues` the open doubts on it then. `dig-a reviews pull` applies it only if the book still
// holds that; otherwise the decision is kept as a comment on the cell (src/diga/online.py, docs/online.md)
function settle(d, out, user) {
  const page = d.page;
  if (!Number.isInteger(page) || page < 1 || page > 100000) throw new Bad("page: the pdf page number");
  out.page = page;
  if (d.line != null) {           // R123.2: a printed line no part holds, answered: the table holds it already, or it is not the table's
    if (typeof d.line !== "string" || !/^[\w-]{1,80}$/.test(d.line)) throw new Bad("line: the line's key, such as held-dffaeb28");
    if (!["held", "not_table"].includes(d.answer)) throw new Bad("answer: held or not_table");
    out.line = d.line; out.answer = d.answer;
    const t = str(d.text, 4000, "text"); if (t !== undefined) out.text = t;
    out.user = user;
    return out;
  }
  if (typeof d.ref !== "string" || !d.ref.startsWith(`${out.slug}/p${page}/`) || d.ref.split("/").length !== 3 || !RE.key.test(d.ref.split("/")[2]))
    throw new Bad("ref must be an element on this page");
  out.ref = d.ref;
  if (!ACTIONS.includes(d.action)) throw new Bad(`action: one of ${ACTIONS.join(", ")}`);
  out.action = d.action;
  for (const k of ["row", "col"]) {
    if (d[k] == null || d[k] === "") continue;
    if (typeof d[k] !== "string" || !RE.key.test(d[k])) throw new Bad("row and col are ids such as r002 and maize");
    out[k] = d[k];
  }
  if (d.issue != null && d.issue !== "") {
    if (typeof d.issue !== "string" || !RE.issue.test(d.issue)) throw new Bad("issue: a doubt's id such as i004");
    out.issue = d.issue;
  }
  if (out.col) {
    if (!out.row) throw new Bad("a figure is a row and a column");
    if (typeof d.held !== "string" || d.held.length > 500) throw new Bad("held: what the cell held when you looked (text, at most 500 characters)");
    out.held = d.held;
    const v = d.value == null ? "" : d.value;
    if (typeof v !== "string" || v.length > 500) throw new Bad("value: text, at most 500 characters");
    out.value = v.trim();
    if (out.action === "fix" && !out.value && d.nothing === true) out.nothing = true;
    else if (out.action !== "as_printed" && !out.value) throw new Bad(out.action === "fix" ? "say what the print reads" : out.action === "untold"
      ? "untold: what the print shows, a ? for each digit nobody can read (3?8)" : "use: the value to take");
    if (out.action === "untold") {
      if (!out.value.includes("?")) throw new Bad("untold: a ? for each digit nobody can read (3?8); a figure read in full is as_printed or fix");
      if (d.count_differs === true) out.count_differs = true;
      const n = str(d.note, 200, "note"); if (n !== undefined) out.note = n;
    }
    if (d.issues != null) {
      if (!Array.isArray(d.issues) || d.issues.length > 40 || !d.issues.every(x => typeof x === "string" && RE.issue.test(x)))
        throw new Bad("issues: the ids of the doubts open on the cell when you looked");
      out.issues = [...new Set(d.issues)];
    } else out.issues = [];
    if (d.ocr_differs === true) out.ocr_differs = true;
  } else {
    if (!out.issue) throw new Bad("a settle is on a figure (row, col) or on a doubt on a line or table (issue)");
    if (out.action !== "as_printed") throw new Bad("a doubt on a line or a table is settled as_printed, or answered with a comment");
    if (out.row) delete out.row;
  }
  if (d.confidence != null && d.confidence !== "") {      // R123.4: the reviewer is not sure; the pull leaves the doubt open
    if (d.confidence !== "low") throw new Bad("confidence: \"low\", or none");
    if (out.action === "untold") throw new Bad("'not told on this copy' is a sure answer; not sure of it, leave the doubt open");
    out.confidence = "low";
  }
  for (const [k, n] of [["label", 200], ["column", 200], ["text", 4000]]) { const v = str(d[k], n, k); if (v !== undefined) out[k] = v; }
  out.user = user;
  return out;
}

// one of a comment's targets (R32): {ref, row, col, box, label} on the comment's page, each optional but at least a ref or a box
function target(t, slug, page) {
  if (!t || typeof t !== "object" || Array.isArray(t)) throw new Bad("each target is an object {ref, row, col, box, label}");
  const o = {};
  if (t.ref != null) {
    const m = typeof t.ref === "string" && /^([\w.-]+)\/p(\d{1,6})\/([\w.-]{1,80})$/.exec(t.ref);
    if (!m || m[1] !== slug || +m[2] !== page) throw new Bad("a target's ref is an element on this page: slug/p<page>/<element>");
    o.ref = t.ref;
  }
  for (const k of ["row", "col"]) {
    if (t[k] == null) continue;
    if (typeof t[k] !== "string" || !RE.key.test(t[k]) || !o.ref) throw new Bad("a target's row and col are ids, on an element");
    o[k] = t[k];
  }
  if (t.box != null) {
    const b = t.box;
    if (!(Array.isArray(b) && b.length === 4 && b.every(x => typeof x === "number" && isFinite(x)) && 0 <= b[0] && b[0] < b[2] && b[2] <= 1000 && 0 <= b[1] && b[1] < b[3] && b[3] <= 1000))
      throw new Bad("a target's box is [x0, y0, x1, y1] in permille");
    o.box = b.map(x => Math.round(x * 10) / 10);
  }
  const lab = str(t.label, 200, "a target's label");
  if (lab !== undefined) o.label = lab;
  if (!o.ref && !o.box) throw new Bad("a target needs a ref or a box");
  return o;
}

function stamp() {
  const d = new Date(), p = (n, w = 2) => String(n).padStart(w, "0");
  return `${d.getUTCFullYear()}${p(d.getUTCMonth() + 1)}${p(d.getUTCDate())}T${p(d.getUTCHours())}${p(d.getUTCMinutes())}${p(d.getUTCSeconds())}${p(d.getUTCMilliseconds(), 3)}Z`;
}

function rid() {
  const a = new Uint8Array(5);
  crypto.getRandomValues(a);
  return [...a].map(x => x.toString(36).padStart(2, "0")).join("").slice(0, 8);
}

// ---- reads ----------------------------------------------------------------------------------------

async function bookComments(env, slug) {
  const hit = MEM.lists.get(slug);
  if (hit && hit.t > Date.now() - LIST_TTL) return hit.v;
  const D = store(env);
  const [cj, names] = await Promise.all([D.text(`${slug}/comments.json`), D.list(`${slug}/reviews`)]);
  let published = null;
  try { published = cj ? JSON.parse(cj) : null; } catch (e) { published = null; }
  const imported = new Set((published && published.imported) || []);
  const want = names.filter(n => !imported.has(n));
  const missing = want.filter(n => !MEM.files.has(`${slug}/${n}`));
  const fetchNow = missing.slice(0, MAX_GETS);
  await Promise.all(fetchNow.map(async n => {
    const t = await D.text(`${slug}/reviews/${n}`);
    try { if (t) MEM.files.set(`${slug}/${n}`, JSON.parse(t)); } catch (e) { /* a broken file is skipped */ }
  }));
  const events = want.map(n => MEM.files.get(`${slug}/${n}`)).filter(Boolean);
  const v = { slug, published: published || { comments: [], imported: [] }, events, more: missing.length > fetchNow.length };
  if (!v.more) MEM.lists.set(slug, { t: Date.now(), v });
  return v;
}

// ---- the router -----------------------------------------------------------------------------------

function route(url) {               // "/fn/comments" -> "comments"; a rewrite may pass it as ?path= instead
  const u = new URL(url);
  const i = u.pathname.indexOf("/fn/");
  return i >= 0 ? u.pathname.slice(i + 4) : (u.searchParams.get("path") || "");
}

function sameOrigin(request) {      // a write must come from the site's own page (with SameSite=Strict, a second lock)
  const o = request.headers.get("origin");
  if (!o) return true;
  try { return new URL(o).host === new URL(request.url).host || o === request.headers.get("x-diga-origin"); } catch (e) { return false; }
}

export async function handle(request, env = {}) {
  try {
    return await dispatch(request, env);
  } catch (e) {
    if (e instanceof Bad) return fail(e.message, e.status);
    return fail("the function failed: " + (e && e.message || e), 500);
  }
}

async function dispatch(request, env) {
  const r = route(request.url), method = request.method;
  if (method === "POST" && !sameOrigin(request)) return fail("other origin", 403);
  if (r === "login" && method === "POST") {
    const d = await body(request);
    const user = String(d.user || "").trim().toLowerCase(), ip = request.headers.get("cf-connecting-ip") || request.headers.get("x-forwarded-for") || "?";
    if (limited(`login:${ip}`, 20, 600) || limited(`login:${user}`, 10, 600)) return fail("too many tries: wait a few minutes", 429);
    const known = await users(env);
    const ok = RE.user.test(user) && Object.prototype.hasOwnProperty.call(known, user) && await checkPassword(String(d.password || "").trim(), known[user]);   /* a pasted password often brings a space */
    if (!ok) return fail("wrong name or password", 401);
    const exp = now() + SESSION_DAYS * DAY, u = b64u(enc.encode(user));
    const value = `${u}.${exp}.${await hmac(secret(env), `${u}.${exp}`)}`;
    return json({ user }, 200, { "set-cookie": cookie(request, env, value, SESSION_DAYS * DAY) });
  }
  if (r === "logout" && method === "POST") return json({ user: null }, 200, { "set-cookie": cookie(request, env, "", 0) });
  const user = await sessionUser(request, env);
  if (r === "me" && method === "GET") return json({ user, images: env.DIGA_IMAGES || "share" });
  if (!user) return fail("sign in first", 401);
  if (r === "write" && method === "POST") {
    const d = await body(request);
    // a decision on a figure is one write a figure (R48): a reviewer going through a page settles many, so those count apart
    const fig = d && (d.kind === "settle" || d.kind === "unsettle");
    if (fig ? limited(`s:${user}`, 90, 60) || limited(`sd:${user}`, 5000, DAY) : limited(`w:${user}`, 30, 60) || limited(`wd:${user}`, 600, DAY))
      return fail("too many writes: wait a minute", 429);
    const rec = validate(d, user, await books(env));
    const id = rid(), ts = stamp(), file = `${ts}-${user}-${id}.json`;
    rec.at = new Date().toISOString();
    rec.file = file;
    if (rec.kind === "comment" || rec.kind === "fix" || rec.kind === "settle") rec.wid = `w-${id}`;
    const res = await store(env).put(`${rec.slug}/reviews/${file}`, JSON.stringify(rec));
    if (!res.ok) return fail(`the store refused it (${res.status})`, 502);
    MEM.files.set(`${rec.slug}/${file}`, rec);
    const hit = MEM.lists.get(rec.slug);
    if (hit) hit.v.events.push(rec);
    return json(rec);
  }
  if (r === "comments" && method === "GET") {
    const slug = new URL(request.url).searchParams.get("slug") || "";
    if (!RE.slug.test(slug) || !(await books(env)).has(slug)) return fail("no such book", 404);
    return json(await bookComments(env, slug));
  }
  if (r.startsWith("img/") && method === "GET") {
    if ((env.DIGA_IMAGES || "share") !== "proxy") return fail("images are served from the share link, not here", 404);
    const p = r.slice(4);
    if (!RE.path.test(p)) return fail("no such image", 404);
    const res = await store(env).get(`images/${p}`);
    if (!res.ok) return fail("no such image", res.status === 404 ? 404 : 502);
    return new Response(res.body, { headers: { "content-type": "image/jpeg", "cache-control": "private, max-age=86400" } });
  }
  return fail("not found", 404);
}

// DIGA_PRIVATE=1: the site's own data (data/, site.json) needs a login too. The page itself and its script stay
// public so the sign-in form can show. Returns a Response to send instead, or null to go on.
export async function gate(request, env = {}) {
  if (env.DIGA_PRIVATE !== "1") return null;
  const p = new URL(request.url).pathname;
  if (!p.startsWith("/data/")) return null;
  try {
    if (await sessionUser(request, env)) return null;
  } catch (e) { return fail("the function is not set up: " + e.message, 500); }
  return fail("sign in first", 401);
}
