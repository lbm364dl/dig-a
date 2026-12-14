// R155 online: a reviewer answers "not told on this copy" on the published site (static.js and the function, as
// tests/online_static_settle.test.mjs runs them): checked at once, pending until the pull, shown in the shapes the local API gives,
// taken back, answered again. The review files are left in OUT for `dig-a reviews pull` (tests/test_untold_by_person.py).
//   node tests/online_untold.test.mjs PUBLIC CLOUD OUT   with DIGA_TEST_HASH (password "pw-anna-1")
import assert from "node:assert/strict";
import { readFileSync, existsSync, mkdirSync, writeFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import vm from "node:vm";
import { handle } from "../src/diga/web/lib/handler.js";

const [PUB, CLOUD, OUT] = process.argv.slice(2);
const SITE = "https://site.test";
const objs = new Map();
const walk = d => readdirSync(d).flatMap(n => statSync(join(d, n)).isDirectory() ? walk(join(d, n)) : [join(d, n)]);
for (const f of walk(CLOUD)) if (f.endsWith(".json")) objs.set(relative(CLOUD, f), readFileSync(f, "utf8"));
const bucket = {
  async get(k) { return objs.has(k) ? { body: new Blob([objs.get(k)]).stream(), text: async () => objs.get(k) } : null; },
  async head(k) { return objs.has(k) ? { key: k } : null; },
  async put(k, v) { objs.set(k, String(v)); return { key: k }; },
  async list({ prefix = "", delimiter } = {}) {
    let keys = [...objs.keys()].filter(k => k.startsWith(prefix)).sort();
    if (delimiter) keys = keys.filter(k => !k.slice(prefix.length).includes(delimiter));
    return { objects: keys.map(key => ({ key })), truncated: false };
  },
};
const env = { DIGA_SECRET: "x".repeat(40), DIGA_USERS: `anna:${process.env.DIGA_TEST_HASH}`, DIGA_BUCKET: bucket };
let jar = "";
async function net(input, opt = {}) {
  const u = new URL(typeof input === "string" ? input : input.url, SITE);
  if (u.pathname.startsWith("/fn/")) {
    const r = await handle(new Request(u.href, { method: opt.method || "GET", body: opt.body,
      headers: { ...(opt.headers || {}), ...(jar ? { cookie: jar } : {}), origin: SITE } }), env);
    const sc = r.headers.get("set-cookie");
    if (sc) jar = sc.split(";")[0];
    return r;
  }
  const f = join(PUB, decodeURIComponent(u.pathname));
  return existsSync(f) && statSync(f).isFile() ? new Response(readFileSync(f), { status: 200 }) : new Response("", { status: 404 });
}
globalThis.window = globalThis;
globalThis.fetch = net;
globalThis.location = new URL(SITE + "/");
const dlg = { showModal() { dlg.shown = true; }, querySelector: () => ({ textContent: "", focus() {} }) };
globalThis.document = { baseURI: SITE + "/", getElementById: id => (id === "fsLoginDlg" ? dlg : null), documentElement: { dataset: {} } };
globalThis.HTMLImageElement = class {}; globalThis.HTMLAnchorElement = class {};
vm.runInThisContext(readFileSync(new URL("../src/diga/web/static.js", import.meta.url), "utf8"));

const api = async (path, body) => {
  const r = await window.fetch(SITE + path, body ? { method: "POST", body: JSON.stringify(body) } : undefined);
  return [r.status, await r.json()];
};
const T7 = "book/p1/t7", EL = `/api/element?slug=book&ref=${T7}`, CELLS = `/api/cells?slug=book&ref=${T7}`, ATT = "/api/attention?slug=book&page=1";
const cell = (el, r, c) => el.rows.find(x => x.id === r).cells[c];
assert.equal((await net("/fn/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ user: "anna", password: "pw-anna-1" }) })).status, 200);
window.DIGA_STATIC.user = undefined;

let [s, j] = await api(EL);
assert.equal(cell(j, "r002", "maize"), "2?0");
const doubt = j.doubts["r002|maize"][0].id;
[s, j] = await api(ATT);
const attHas = (a, r, c) => (a.entries || []).some(e => e.row === r && e.col === c);
const before = s === 200 ? j : null;
if (before) assert.ok(attHas(before, "r002", "maize"));

// checked at once, as the book's side checks it: a readable digit changed, no ?, not sure, a fix with nothing said
for (const [body, re] of [[{ value: "2?1" }, /readable digit|holds \? where/], [{ value: "200" }, /a \? for each digit/],
  [{ value: "2?0", confidence: "low" }, /sure answer/], [{ value: "2?" }, /characters/]]) {
  [s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "untold", ...body });
  assert.equal(s, 400, JSON.stringify(j)); assert.match(j.error, re);
}
assert.equal([...objs.keys()].filter(k => k.startsWith("book/reviews/")).length, 0);

// not told on this copy: pending, the cell holds the held form, its doubt answered, the list follows at once
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "untold", value: "2?0", note: "a blot" });
assert.equal(s, 200, JSON.stringify(j));
assert.equal(j.untold, "2?0"); assert.equal(j.before, null); assert.deepEqual(j.decided, [doubt]); assert.equal(j.pending, true);
const first = j.wid;
let rec = JSON.parse([...objs.entries()].find(([k]) => k.startsWith("book/reviews/"))[1]);
assert.equal(rec.action, "untold"); assert.equal(rec.value, "2?0"); assert.equal(rec.held, "2?0"); assert.equal(rec.note, "a blot");
[s, j] = await api(EL);
const d = j.doubts["r002|maize"][0];
assert.equal(d.use, "2?0"); assert.match(d.decision, /not told on this copy \(a blot\)/); assert.equal(d.person.untold, true);
assert.equal(j.restored["r002|maize"].use, "2?0");
[s, j] = await api(CELLS);
assert.equal(j.cells.find(x => x.row === "r002" && x.col === "maize").untold.untold, true);
if (before) {
  [s, j] = await api(ATT);
  assert.ok(!attHas(j, "r002", "maize"));
  const dd = j.decided.find(e => e.row === "r002" && e.col === "maize");
  assert.equal(dd.group, "decided"); assert.equal(dd.waits_on, "nobody"); assert.match(dd.waits_why, /could not tell it/);
}

// taken back: as published again
[s, j] = await api("/api/settle/cancel", { slug: "book", wid: first });
assert.equal(s, 200);
[s, j] = await api(EL);
assert.equal(j.doubts["r002|maize"][0].use, "200"); assert.equal(j.pending, undefined);

// answered again, and a figure read in full that the reviewer cannot read: 75 -> 7?
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "untold", value: "2?0" });
assert.equal(s, 200);
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r003", col: "rice", action: "untold", value: "7?" });
assert.equal(s, 200, JSON.stringify(j)); assert.equal(j.before, "75");
[s, j] = await api(EL);
assert.equal(cell(j, "r003", "rice"), "7?");

for (const [k, v] of objs) if (k.startsWith("book/reviews/")) { mkdirSync(join(OUT, "book", "reviews"), { recursive: true }); writeFileSync(join(OUT, k), v); }
console.log("untold online ok" + (before ? " (with the attention list)" : ""));
