/* dig-a viewer, online copy (R31, docs/online.md). `dig-a publish` puts this script in the published page, before the
   viewer's own script, and calls DIGA_STATIC.install() after it. The viewer is unchanged: it still asks /api/... and
   /img?...; this script answers those from the published JSON files and image URLs (site.json says where), and sends
   comments and proposed fixes to the site's function (/fn/), which keeps each as one file in a Nextcloud folder.
   What only the local viewer can do (a crop at any dpi, coverage worked out on demand, seeing agents' work as it happens)
   is said where it would show. */
(() => {
"use strict";
const ORIG = window.fetch.bind(window);
const FS = window.DIGA_STATIC = { cfg: null, user: undefined, cm: new Map(), el: new Map(), pages: new Map(), books: new Map() };
const ok = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const P4 = n => "p" + String(n).padStart(4, "0");
const here = p => new URL(p, document.baseURI).href;
const getJSON = async (p, opt) => { const r = await ORIG(here(p), opt); if (!r.ok) { const e = new Error(r.status === 404 ? "not in the online copy" : "HTTP " + r.status); e.status = r.status; throw e; } return r.json(); };
const cfgP = getJSON("site.json", { cache: "no-cache" }).then(c => (FS.cfg = c)).catch(e => { FS.cfg = { books: [], error: e.message }; return FS.cfg; });
const fnUrl = p => here((FS.cfg && FS.cfg.function || "fn").replace(/^\//, "").replace(/\/?$/, "/") + p);
const TRANSPARENT = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
const say = (t, cls) => { try { status(t, cls); } catch (e) { /* the viewer is not up yet */ } };

/* ---- the function ---- */
async function fn(path, opt = {}) {
  const r = await ORIG(fnUrl(path), { credentials: "same-origin", cache: "no-store", ...opt,
    headers: { ...(opt.body ? { "content-type": "application/json" } : {}), ...(opt.headers || {}) } });
  let j = {};
  try { j = await r.json(); } catch (e) { j = { error: "the function did not answer (" + r.status + ")" }; }
  if (r.status === 401 && path !== "login") { FS.user = null; renderUser(); }
  if (!r.ok) { const e = new Error(j.error || r.status); e.status = r.status; throw e; }
  return j;
}
async function me() {
  if (FS.user !== undefined) return FS.user;
  try { FS.user = (await fn("me")).user || null; } catch (e) { FS.user = null; FS.fnDown = e.message; }
  renderUser();
  return FS.user;
}

/* ---- comments: what `dig-a publish` wrote (comments.json in the Nextcloud folder), plus the reviewer files since,
   folded the way viewer.comments() folds comments.jsonl ---- */
async function bookComments(slug, force) {
  const hit = FS.cm.get(slug);
  if (hit && !force && hit.t > Date.now() - 5000) return hit.v;
  if (!(await me())) return { published: { comments: [], imported: [], aliases: {} }, events: [] };
  let v = await fn("comments?slug=" + encodeURIComponent(slug));
  for (let i = 0; v.more && i < 5; i++) v = await fn("comments?slug=" + encodeURIComponent(slug));     // a long list arrives in parts
  const mine = (hit && hit.mine || []).filter(e => !v.events.some(x => x.file === e.file));
  FS.cm.set(slug, { t: Date.now(), v, mine });
  return v;
}
const who = u => "reviewer " + u;
function fixText(e) { return `Proposed fix: ${e.proposed}. The scan shows: ${e.seen}.` + (e.text ? " " + e.text : ""); }
function fold(slug, data, mine) {
  const pub = data.published || {}, alias = pub.aliases || {}, out = new Map();
  for (const c of pub.comments || []) out.set(c.id, JSON.parse(JSON.stringify(c)));
  const evs = [...(data.events || []), ...(mine || [])].sort((a, b) => String(a.file).localeCompare(String(b.file)));
  for (const e of evs) {
    const by = who(e.user);
    if (e.kind === "comment" || e.kind === "fix") {
      const c = { slug, id: e.wid, page: e.page, by, at: e.at, text: e.kind === "fix" ? fixText(e) : e.text, open: true, answers: [], online: true };
      for (const k of ["ref", "row", "col", "box", "label", "column", "value", "targets"]) if (e[k] != null) c[k] = e[k];
      if (c.ref) c.target = [c.ref, c.row, c.col].filter(Boolean).join("/");
      if (e.kind === "fix") c.fix = { proposed: e.proposed, seen: e.seen };
      if (e.doubt || e.kind === "fix") c.doubt = "(on import)";
      if (e.send) { c.sent = e.at; c.sent_by = by; c.queued = true; }
      out.set(c.id, c);
      continue;
    }
    const c = out.get(alias[e.id] || e.id);
    if (!c) continue;
    if (e.kind === "edit") { if (c.by !== by) continue; (c.versions = c.versions || []).push({ at: c.edited || c.at, text: c.text }); c.text = e.text || c.text; c.edited = e.at; continue; }
    if (e.kind === "delete") { if (c.by === by) c.deleted = true; continue; }
    if (e.kind === "send") { c.sent = e.at; c.sent_by = by; c.queued = true; (c.sends = c.sends || []).push({ at: e.at, by }); continue; }
    if (e.text) { c.answers.push({ at: e.at, by, text: e.text, event: e.kind }); if (e.kind === "answer" || e.kind === "close") c.queued = false; }
    if (e.kind === "close" || e.kind === "reopen") c.open = e.kind === "reopen";
  }
  const v = [...out.values()].filter(c => !c.deleted);
  for (const c of v) { c.queued = !!(c.queued && c.open); c.brief = c.online || !c.brief ? brief(c) : c.brief; }
  return v;
}
function brief(c) {
  const target = c.target || c.ref || `${c.slug} pdf page ${c.page}`;
  const L = [`A reviewer of the online viewer left comment ${c.id} (${c.by}, ${c.at}):`, `  "${c.text}"`, `On: ${target}`];
  if (c.label || c.column) L.push(`  line ${JSON.stringify(c.label ?? null)}, column ${JSON.stringify(c.column ?? null)}, cell holds ${JSON.stringify(c.value ?? null)} (when the comment was made)`);
  if (c.box) L.push(`  scan: pdf page ${c.page}, box ${c.box.map(Math.round).join(" ")} (permille of the page)`);
  if (c.online) L.push("  (online: `dig-a reviews pull` brings it into the book, then it is answered with dig-a comments)");
  return L.join("\n");
}
async function comments(slug) {
  const d = await bookComments(slug);
  return fold(slug, d, (FS.cm.get(slug) || {}).mine);
}
function commentItem(c, printed) {           // viewer._comment_items, for the Review list
  const answers = c.answers.filter(a => a.text);
  const status = !c.open ? "closed" : c.queued ? "sent" : answers.some(a => a.event === "answer" || a.by !== c.by) ? "answered" : "open";
  const ref = c.ref, el = ref && ref.split("/").length >= 3 ? ref.split("/")[2] : null;
  return { kind: "comment", slug: c.slug, page: c.page, printed: (printed || {})[c.page] ?? null, element: el, ref, row: c.row, col: c.col,
    label: c.label, column: c.column, value: c.value, id: c.id, text: c.text, by: c.by, at: c.at, status, open: c.open, answers,
    doubt: c.doubt, box: c.box, edited: c.edited, sent: c.sent, targets: c.targets,
    last: [c.at || "", ...answers.map(a => a.at || "")].sort().pop(), href: ref ? [ref, c.row, c.col].filter(Boolean).join("/") : `${c.slug}/p${c.page}` };
}

/* ---- the published JSON, cut the way the viewer asks for it ---- */
async function book(slug) {
  const b = await getJSON(`data/${slug}/book.json`, { cache: "no-cache" });
  FS.books.set(slug, b);
  return b;
}
async function page(slug, n) {
  const k = `${slug}/${n}`;
  if (FS.pages.has(k)) return FS.pages.get(k);
  let pv;
  try { pv = await getJSON(`data/${slug}/${P4(n)}.json`); }
  catch (e) {
    if (e.status !== 404) throw e;
    const b = FS.books.get(slug) || await book(slug), row = b.pages[n - 1] || {};
    pv = { slug, page: n, printed: row.printed || null, width_pt: row.w || b.w || 595, height_pt: row.h || b.h || 842, elements: [], section: row.section || "",
      pdf_pages: b.pdf_pages, placement: b.placement, layout: [], layout_model: null, words: null, _img: null, _missing: true };
    say(`pdf page ${n} is not in the online copy: nothing has been read on it yet`);
  }
  FS.pages.set(k, pv);
  return pv;
}
async function element(slug, ref) {
  const hit = FS.el.get(ref);
  if (hit && hit.t > Date.now() - 60000) return hit.v;
  const [, p, e] = ref.split("/");
  const parts = await getJSON(`data/${slug}/${P4(+p.slice(1))}.parts.json`);      // a page's parts come in one file
  const t = Date.now();
  for (const [k, x] of Object.entries(parts)) FS.el.set(`${slug}/${p}/${k}`, { t, v: x });
  if (!(e in parts)) throw Object.assign(new Error("that part is not in the online copy"), { status: 404 });
  return parts[e];
}

async function answer(u, init) {
  await cfgP;
  const q = Object.fromEntries(u.searchParams), path = u.pathname.replace(/^.*\/api\//, "/api/");
  const method = (init && init.method || "GET").toUpperCase();
  try {
    if (method === "POST") return await write(path, JSON.parse(init.body || "{}"));
    switch (path) {
      case "/api/books": return ok(await getJSON("data/books.json", { cache: "no-cache" }));
      case "/api/book": return ok(await book(q.slug));
      case "/api/sig": { const b = FS.books.get(q.slug); return ok({ sig: b ? b.sig : null }); }
      case "/api/page": { const pv = await page(q.slug, +q.page); const { _coverage, _attention, ...rest } = pv; return ok(rest); }
      case "/api/attention": {      // the page's "Needs attention" list, when the publish wrote it (no comments: those come from the store)
        if (q.part === "placement") return ok({ error: "box faults are not in the online copy" }, 404);
        const pv = await page(q.slug, +q.page);
        return pv._attention ? ok(withPendingAtt({ ...pv._attention, placement: false, coverage: pv._coverage || null }, await pendingSettles(q.slug, +q.page)))
          : ok({ error: "the online copy has no attention list for this page" }, 404);
      }
      case "/api/timeline": {         // History: the steps written when the part was published
        const v = await element(q.slug, q.ref);
        return v._timeline ? ok(v._timeline) : ok({ error: "no history in the online copy of this part yet" }, 404);
      }
      case "/api/element": {
        const v = await element(q.slug, q.ref), { _cells, _rows, _readings, _timeline, ...el } = v;
        if (q.reading && !(q.reading === el.first_id && el.first)) {
          const [, p, e] = q.ref.split("/");
          const R = _readings ? ((await getJSON(`data/${q.slug}/${P4(+p.slice(1))}.readings.json`))[e] || {}) : {};
          if (!(q.reading in R)) return ok({ error: "that reading is not in the online copy" }, 404);
          return ok({ ...el, first: R[q.reading], first_id: q.reading });
        }
        return ok(withPendingEl(el, await pendingSettles(q.slug, null, q.ref)));
      }
      case "/api/cells": return ok(withPendingCells((await element(q.slug, q.ref))._cells || { pinned: false, cells: [], unclaimed: [] }, await pendingSettles(q.slug, null, q.ref)));
      case "/api/settle/pending": return ok({ pending: await pendingSettles(q.slug, q.page ? +q.page : null, q.ref || null) });
      case "/api/rows": return ok((await element(q.slug, q.ref))._rows || { rows: {}, why: "not in the online copy" });
      case "/api/digits": {            // R84: the page's own well-printed digits, worked out when the page was published
        const pv = await page(q.slug, +q.page);
        return ok({ slug: q.slug, page: +q.page, digits: pv._digits || {} });
      }
      case "/api/coverage": {
        const pv = await page(q.slug, +q.page);
        return ok(pv._coverage || { slug: q.slug, page: +q.page, left_out: [], available: false,
          why: "the online copy has no coverage for this page (it is worked out in the local viewer, dig-a coverage)" });
      }
      case "/api/comments": {
        let v = [];
        try { v = await comments(q.slug); } catch (e) { say("comments: " + e.message, "new"); }
        return ok({ comments: q.page ? v.filter(c => c.page === +q.page) : v });
      }
      case "/api/review": return ok(await review(q.kind, q.slug));
    }
    return ok({ error: "not in the online copy" }, 404);
  } catch (e) {
    return ok({ error: e.message }, e.status || 500);
  }
}

async function review(kind, slug) {
  const t0 = performance.now(), R = await getJSON("data/review.json", { cache: "no-cache" });
  const KINDS = ["comment", "doubt", "held", "misprint", "unclaimed"];
  let items = R.items.filter(it => !slug || it.slug === slug);
  if (await me()) {
    const slugs = slug ? [slug] : (FS.cfg.books || []).map(b => b.slug || b);
    const lists = await Promise.all(slugs.map(s => comments(s).catch(() => [])));
    lists.forEach((cs, i) => { for (const c of cs) items.push(commentItem(c, (R.printed || {})[slugs[i]])); });
    const ps = (await Promise.all(slugs.map(s => pendingSettles(s).catch(() => [])))).flat();      // R48: an answer given here, not brought in yet
    if (ps.length) items = items.map(it => { const p = ps.find(x => settleHits(x, it)); return p ? { ...it, pending: p } : it; });
  }
  const books = (R.books || []).filter(b => !slug || b.slug === slug).map(b => {
    const n = Object.fromEntries(KINDS.map(k => [k, 0]));
    for (const it of items) if (it.slug === b.slug) n[it.kind]++;
    return { slug: b.slug, title: b.title, counts: n };
  });
  const counts = Object.fromEntries(KINDS.map(k => [k, books.reduce((a, b) => a + b.counts[k], 0)]));
  counts.open_comments = items.filter(it => it.kind === "comment" && it.open).length;
  // R153: what waits for a person, and an agent's working values to confirm apart; items stored before R153 carry no waits_on and give neither
  const tally = f => { const n = Object.fromEntries(KINDS.map(k => [k, 0])); let total = 0; for (const it of items) if (it.waits_on === "person" && !it.pending && f(it)) { if (it.kind in n) n[it.kind]++; total++; } return { ...n, total }; };
  const labelled = items.some(it => it.waits_on), asked = labelled ? tally(it => it.group !== "unproved") : null, confirm = labelled ? tally(it => it.group === "unproved") : null;
  return { items: kind ? items.filter(it => it.kind === kind) : items, counts, ...(labelled ? { asked, confirm } : {}), books: books.filter(b => Object.values(b.counts).some(Boolean)),
    ms: Math.round(performance.now() - t0), online: true };
}

/* ---- writes: the viewer's two POSTs, plus a proposed fix, go to the function ---- */
async function write(path, d) {
  if (!(await me())) { openLogin(path.startsWith("/api/settle") ? "Sign in to settle figures." : "Sign in to leave comments and propose fixes."); return ok({ error: "sign in first (top right)" }, 401); }
  let rec;
  if (path === "/api/comment") {
    const body = { kind: d._fix ? "fix" : "comment", slug: d.slug, page: d.page, text: d.text };
    for (const k of ["ref", "row", "col", "box", "doubt", "send", "targets", "label", "column", "value", "proposed", "seen"]) if (d[k] != null) body[k] = d[k];
    if (body.ref && body.row && body.col && body.value == null) {      // what the cell held when the reviewer looked
      try { const el = await element(d.slug, body.ref), r = el.rows.find(x => x.id === body.row), c = el.columns.find(x => x.id === body.col);
        if (r && r.cells[body.col] != null) body.value = String(r.cells[body.col]); if (r && body.label == null && r.label) body.label = String(r.label).slice(0, 200);
        if (c && body.column == null) body.column = String(c.name || c.id); } catch (e) { /* only context */ }
    }
    rec = await fn("write", { method: "POST", body: JSON.stringify(body) });
  } else if (path === "/api/comment/answer") {
    if (d.event === "edit" || d.event === "delete") {
      const c = (await comments(d.slug)).find(x => x.id === d.id);
      if (c && c.by !== who(FS.user)) return ok({ error: "online, you can edit or delete only your own comments" }, 403);
    }
    rec = await fn("write", { method: "POST", body: JSON.stringify({ kind: d.event || "answer", slug: d.slug, id: d.id, text: d.text }) });
  } else if (path === "/api/settle") {
    return settleWrite(d);
  } else if (path === "/api/settle/cancel") {
    return settleCancel(d);
  } else return ok({ error: "not found" }, 404);
  const hit = FS.cm.get(rec.slug);
  if (hit) { (hit.mine = hit.mine || []).push(rec); hit.t = 0; }
  else FS.cm.set(rec.slug, { t: 0, v: { published: { comments: [] }, events: [] }, mine: [rec] });
  const all = await comments(rec.slug);
  const c = all.find(x => x.id === (rec.wid || rec.id)) || { id: rec.wid || rec.id, deleted: true };
  return ok({ ...c, queued: c.queued, doubt: c.doubt, brief: c.brief });
}

/* ---- R48: a figure settled online. The viewer's POST /api/settle (as printed, the suggested value, another value) becomes one
   reviewer write of kind "settle" with what the cell held and the doubts open on it when the reviewer looked; `dig-a reviews pull`
   applies it as the local viewer does, or keeps it as a comment when the book moved on. Until the next publish the site's data
   does not know it: every answer not yet brought in (anyone's, newest last) is merged here into /api/element, /api/cells and
   /api/attention in their own shapes, with `pending` on what it touched; POST /api/settle/cancel {slug, wid} takes one's own back. */
const cellK = (row, col) => `${row}|${col || ""}`;
const clone = o => (typeof structuredClone === "function" ? structuredClone(o) : JSON.parse(JSON.stringify(o)));
function settlesOf(slug, data, mine) {
  const evs = [...(data.events || []), ...(mine || [])].filter((e, i, a) => a.findIndex(x => x.file === e.file) === i)
    .sort((a, b) => String(a.file).localeCompare(String(b.file)));
  const out = [];
  for (const e of evs) {
    if (e.kind === "settle" && e.wid && e.line) continue;     // a printed line's answer (R123.2): it changes no element until the pull
    if (e.kind === "settle" && e.wid) out.push({ wid: e.wid, file: e.file, slug, page: e.page, ref: e.ref, row: e.row || null, col: e.col || null,
      issue: e.issue || null, action: e.action, value: e.value ?? null, held: e.held ?? null, issues: e.issues || [], confidence: e.confidence || null, at: e.at, user: e.user,
      note: e.note || null, nothing: !!e.nothing,
      by: who(e.user), mine: e.user === FS.user, pending: true });
    else if (e.kind === "unsettle") { const i = out.findIndex(p => p.wid === e.id && p.user === e.user); if (i >= 0) out.splice(i, 1); }
  }
  return out;
}
async function pendingSettles(slug, page, ref) {
  if (!slug || !(await me())) return [];
  let d;
  try { d = await bookComments(slug); } catch (e) { return []; }
  return settlesOf(slug, d, (FS.cm.get(slug) || {}).mine).filter(p => (!page || p.page === page) && (!ref || p.ref === ref));
}
const settleHits = (p, it) => it.ref === p.ref && (p.col ? it.row === p.row && it.col === p.col : it.id === p.issue);
const SETTLED_NOTE = "checked against the print in the online viewer; it comes into the book at the next publish";
function heldFormError(now, form, differs) {
  now = String(now ?? "").trim(); form = String(form ?? "").trim();
  if (!form.includes("?")) return "say what the print shows with a ? for each digit nobody can read ('3?8'); a figure read in full is as_printed or fix";
  if (form.length > 60 || /\p{L}/u.test(form)) return "the held form is the figure as printed: its digits, a ? for each digit nobody can read, its separators";
  if (now && !/[\d?]/.test(now)) return `the cell holds '${now}', no figure: 'not told' is said of a figure`;
  if (form === "?") return null;
  if (differs) {
    const cell = [...now].filter(ch => /\d/.test(ch));
    let k = 0;
    for (const d of [...form].filter(ch => /\d/.test(ch))) { while (k < cell.length && cell[k] !== d) k++; if (k >= cell.length) return `'${form}' keeps a digit '${now}' does not hold in that order: a digit read that the cell does not hold is a fix, then 'not told' on what is left`; k++; }
    return null;
  }
  if (form.length !== now.length) return `'${form}' has ${form.length} characters where the cell holds '${now}' (${now.length}): keep its digits and separators as printed, a ? for each digit nobody can read; where the print shows another number of digits, say so (count_differs), or a single ? where they cannot be counted`;
  for (let k = 0; k < now.length; k++) {
    const a = now[k], b = form[k];
    if (a === b || (b === "?" && /\d/.test(a))) continue;
    if (a === "?" && /\d/.test(b)) return `place ${k + 1}: the cell holds ? where this reads ${b}: a digit read there is a fix, not 'not told'`;
    if (/\d/.test(a) && /\d/.test(b)) return `place ${k + 1}: the cell holds ${a} where this says ${b}: changing a readable digit is a fix, not 'not told'`;
    return `place ${k + 1}: the cell holds '${a}' where this says '${b}': the separators stay as printed`;
  }
  return null;
}
const UNTOLD_SAID = p => `a reviewer looked at the print in the viewer: not told on this copy${p.note ? ` (${p.note})` : ""}`;
const untoldPerson = p => ({ by: p.by, who: p.by, at: String(p.at || "").slice(0, 10), checked_too: false, untold: true, held: p.held, note: p.note || null, pending: true });
function settledItem(i, p, outcome) {
  return { ...i, open: false, outcome, settled_by: p.by, settled_at: p.at, settled_note: SETTLED_NOTE, settled_seen: p.value || p.held || null, pending: p };
}
/* the element as /api/element gives it, with the pending answers on it; one whose cell no longer holds what the reviewer saw is
   listed with `stale: true` and changes nothing (the pull keeps it as a comment) */
function withPendingEl(el, ps) {
  if (!ps.length) return el;
  el = clone(el);
  el.pending = [];
  for (const p0 of ps) {
    const p = { ...p0 };
    el.pending.push(p);
    if (!p.col) {               // a doubt on a line or the whole table, right as printed
      let found = false;
      for (const [r, L] of [...Object.entries(el.rowdoubts || {}), [null, el.elemdoubts || []]]) {
        const i = L.findIndex(x => x.id === p.issue);
        if (i < 0) continue;
        const [it] = L.splice(i, 1);
        if (r != null && !L.length) delete el.rowdoubts[r];
        const sk = r == null ? "None|" : cellK(r, null);          // the key the local viewer gives a doubt on the whole table (Python's None)
        (el.settled[sk] = el.settled[sk] || []).push(settledItem(it, p, "as printed"));
        found = true;
      }
      if (!found) p.stale = true;
      continue;
    }
    const row = (el.rows || []).find(r => r.id === p.row), k = cellK(p.row, p.col);
    if (!row || String(row.cells[p.col] ?? "") !== String(p.held ?? "")) { p.stale = true; continue; }
    const open = (el.doubts || {})[k] || [];
    if (p.confidence === "low") {      // R123.4: not sure: nothing is settled; a fix is written, the reviewer's value a candidate
      if (p.action === "fix") { row.cells[p.col] = p.value; if (row.marked) delete row.marked[p.col]; }
      for (const i of open) Object.assign(i, { confidence: "low", candidate: p.value || p.held, use: p.value || p.held, pending: p });
      continue;
    }
    if (p.action === "use") {
      for (const i of open) Object.assign(i, { decision: `a reviewer takes ${p.value} (the suggested value) in the viewer`, use: p.value, pending: p });
      continue;
    }
    if (p.action === "untold") {
      row.cells[p.col] = p.value;
      if (row.marked) delete row.marked[p.col];
      const person = untoldPerson(p), rests = [`a person looked at the print (${p.by}) and could not tell it: not told on this copy, kept as ${p.value}`];
      for (const i of open) Object.assign(i, { decision: UNTOLD_SAID(p), use: p.value, settles: rests, person, pending: p });
      el.restored = el.restored || {};
      el.restored[k] = { printed: p.value, use: p.value, issue: (open[0] || {}).id || null, rests, person, pending: p };
      continue;
    }
    if (p.action === "fix") {
      row.cells[p.col] = p.value;
      if (row.marked) delete row.marked[p.col];
      (el.corrected[k] = el.corrected[k] || []).push({ n: null, event: "correct", at: String(p.at || "").slice(0, 16).replace("T", " "), by: p.by,
        row: p.row, col: p.col, before: p.held, after: p.value, seen: p.value, reason: "a reviewer read the print in the online viewer", pending: p });
    }
    const outcome = p.action === "fix" ? "corrected" : "as printed";
    const done = open.length ? open.map(i => settledItem(i, p, outcome))
      : p.action === "as_printed" ? [settledItem({ id: null, row: p.row, col: p.col, reason: `a reviewer looked at the print in the viewer: it reads '${p.held}'`,
          found_by: "person", by: p.by, at: p.at }, p, "as printed")] : [];
    if (el.doubts) delete el.doubts[k];
    if (done.length) el.settled[k] = [...(el.settled[k] || []), ...done];
  }
  return el;
}
/* /api/cells: the cell's value and its `checked`, its open doubts gone (or decided, for a suggested value) */
function withPendingCells(cv, ps) {
  ps = ps.filter(p => p.col);
  if (!ps.length) return cv;
  cv = clone(cv);
  cv.pending = [];
  for (const p0 of ps) {
    const p = { ...p0 }, k = cellK(p.row, p.col), c = (cv.cells || []).find(x => x.row === p.row && x.col === p.col);
    cv.pending.push(p);
    if (c && String(c.value ?? "") !== String(p.held ?? "")) { p.stale = true; continue; }
    if (p.confidence === "low") {      // R123.4: the doubts stay, the value a candidate
      if (c && p.action === "fix") { c.value = p.value; delete c.marked; }
      for (const i of (cv.doubts || {})[k] || []) Object.assign(i, { confidence: "low", candidate: p.value || p.held, pending: p });
      continue;
    }
    if (p.action === "use") { for (const i of (cv.doubts || {})[k] || []) Object.assign(i, { decision: `a reviewer takes ${p.value} (the suggested value) in the viewer`, use: p.value, pending: p }); continue; }
    if (p.action === "untold") {
      if (c) { c.value = p.value; delete c.marked; c.untold = { ...untoldPerson(p), pending: p }; }
      for (const i of (cv.doubts || {})[k] || []) Object.assign(i, { decision: UNTOLD_SAID(p), use: p.value, person: untoldPerson(p), pending: p });
      continue;
    }
    if (cv.doubts) delete cv.doubts[k];
    if (c) {
      if (p.action === "fix") { c.value = p.value; delete c.marked; }
      c.checked = { by: p.by, at: p.at, how: p.action === "fix" ? "typed from the print" : "as printed", seen: p.value || p.held || "", pending: p };
      c.blank_doubt = false;
    }
  }
  return cv;
}
/* the page's "Needs attention": what an answer here settles moves to `decided` (as the local list does once it is recorded) */
function withPendingAtt(att, ps) {
  if (!ps.length || !att.entries) return att;
  att = clone(att);
  att.pending = ps;
  const keep = [];
  for (const e of att.entries) {
    const p = ["doubt", "figure", "held", "line"].includes(e.kind) && ps.find(x => settleHits(x, e) && !(x.col && String(e.value ?? x.held) !== String(x.held ?? "")));
    if (!p) { keep.push(e); continue; }
    if (p.confidence === "low") { keep.push({ ...e, confidence: "low", candidate: p.value || p.held, pending: p }); continue; }     // R123.4: still asked
    (att.decided = att.decided || []).push({ ...e, done: true, pending: p, what: p.action === "fix" ? (p.nothing ? "nothing printed there (online)" : `corrected to ${p.value} in the online viewer`) : p.action === "use" ? `takes ${p.value} (online)`
      : p.action === "untold" ? `not told on this copy: ${p.value} (online)` : "checked against the print in the online viewer",
      ...(p.action === "untold" ? { untold: p.value, waits_on: "nobody", group: "decided", waits_why: `a reviewer (${p.by}) looked at the print and could not tell it: not told on this copy, kept as ${p.value}${p.note ? ` (${p.note})` : ""}` } : {}) });
    // R153: `counts` holds a person's work only, and working values to confirm are counted apart in `confirm`
    const conf = e.group === "unproved", work = !e.waits_on || (e.waits_on === "person" && !conf);
    if (work && att.counts && att.counts[e.kind]) { att.counts[e.kind]--; }
    if (conf && e.waits_on === "person" && att.confirm && att.confirm[e.kind]) { att.confirm[e.kind]--; }
    if (att.done && e.kind in att.done) att.done[e.kind]++;
  }
  att.entries = keep;
  return att;
}
function rememberWrite(rec) {
  const hit = FS.cm.get(rec.slug);
  if (hit) { (hit.mine = hit.mine || []).push(rec); hit.t = 0; }
  else FS.cm.set(rec.slug, { t: 0, v: { published: { comments: [] }, events: [] }, mine: [rec] });
}
async function settleWrite(d) {
  if (d.line) {          // R123.2: a printed line no part holds, answered by the reviewer (brought in by the pull: viewer.settle_line)
    const body = { kind: "settle", slug: String(d.slug || ""), page: +d.page, line: String(d.line), answer: d.answer };
    if (d.text) body.text = String(d.text);
    const rec = await fn("write", { method: "POST", body: JSON.stringify(body) });
    rememberWrite(rec);
    FS.pages.delete(`${body.slug}/${rec.page}`);
    return ok({ ok: true, line: body.line, answer: body.answer, pending: true, wid: rec.wid, at: rec.at, by: who(rec.user) });
  }
  const slug = String(d.slug || ""), ref = String(d.ref || ""), m = /^[^/]+\/p(\d+)\/[^/]+$/.exec(ref);
  if (!m || !ref.startsWith(slug + "/")) return ok({ error: "ref must be slug/p<page>/<element>" }, 400);
  const body = { kind: "settle", slug, page: +m[1], ref, action: d.action };
  if (d.confidence === "low") body.confidence = "low";          // R123.4: a reviewer not sure of the answer: the pull leaves it open
  let res;
  if (d.col) {
    const el = withPendingEl((({ _cells, _rows, _readings, ...x }) => x)(await element(slug, ref)), await pendingSettles(slug, null, ref));
    const row = (el.rows || []).find(r => r.id === d.row), col = (el.columns || []).find(c => c.id === d.col);
    if (!row || !(d.col in row.cells)) return ok({ error: `${ref} has no cell ${d.row}/${d.col}` }, 400);
    const held = String(row.cells[d.col] ?? ""), value = String(d.value ?? "").trim();
    if (d.action === "as_printed" && value !== held) return ok({ error: `the table now holds '${held}', not '${value}': look again` }, 400);
    const issues = ((el.doubts || {})[cellK(d.row, d.col)] || []).map(i => i.id).filter(Boolean);
    if (d.action === "use" && !issues.length) return ok({ error: "no open doubt with a value to take here" }, 400);
    if (d.action === "untold") {
      if (d.confidence === "low") return ok({ error: "'not told on this copy' is a sure answer; not sure of it, leave the doubt open" }, 400);
      const why = heldFormError(held, value, d.count_differs === true);
      if (why) return ok({ error: why }, 400);
      if (d.count_differs === true) body.count_differs = true;
      if (d.note) body.note = String(d.note).trim().slice(0, 200);
    }
    if (d.action === "fix" && !value) {
      if (!d.nothing) return ok({ error: "say what the print reads" }, 400);
      if (!held.trim()) return ok({ error: "say what the print reads; where nothing is printed and the cell is blank, it is as printed" }, 400);
      body.nothing = true;
    }
    Object.assign(body, { row: d.row, col: d.col, value, held, issues, ocr_differs: !!d.ocr_differs });
    if (row.label) body.label = String(row.label).slice(0, 200);
    if (col) body.column = String(col.name || col.id).slice(0, 200);
    res = d.action === "fix" ? { before: held, value, ...(body.nothing ? { nothing: true } : {}) } : d.action === "use" ? { decided: issues, use: value }
      : d.action === "untold" ? { untold: value, before: value !== held ? held : null, decided: issues } : { settled: issues, value: held };
  } else {
    Object.assign(body, { issue: d.issue });
    res = { settled: [d.issue] };
  }
  const rec = await fn("write", { method: "POST", body: JSON.stringify(body) });
  rememberWrite(rec);
  FS.pages.delete(`${slug}/${rec.page}`);       // nothing cached stands for the cell as it was
  return ok({ ok: true, ...res, pending: true, wid: rec.wid, at: rec.at, by: who(rec.user) });
}
async function settleCancel(d) {
  const slug = String(d.slug || ""), wid = String(d.wid || d.id || "");
  const p = (await pendingSettles(slug)).find(x => x.wid === wid);
  if (!p) return ok({ error: "no answer of that id waits to be brought in (brought in already, or taken back)" }, 404);
  if (!p.mine) return ok({ error: "online, you can take back only your own answers" }, 403);
  const rec = await fn("write", { method: "POST", body: JSON.stringify({ kind: "unsettle", slug, id: wid, ...(d.text ? { text: String(d.text) } : {}) }) });
  rememberWrite(rec);
  return ok({ ok: true, cancelled: wid, ref: p.ref, row: p.row, col: p.col, issue: p.issue });
}

window.fetch = function (input, init) {
  try {
    const u = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, location.href);
    if (u.origin === location.origin && /\/api\//.test(u.pathname) && !u.pathname.includes("/fn/")) return answer(u, init);
  } catch (e) { /* not ours */ }
  return ORIG(input, init);
};

/* ---- images: the viewer sets /img?slug=&page=&w= (or &box=&dpi=) on <img> and <a>; here they become the published
   JPEGs. Each page has a fixed set of sizes (site.json images.levels); a region is cut from the sharpest one ---- */
function imgUrl(slug, page, level) {
  const pv = FS.pages.get(`${slug}/${page}`), im = pv && pv._img;
  /* the page's own data may not be loaded yet when the viewer asks for its image (a link opened straight on a page):
     the base image always exists, so ask for that rather than draw nothing */
  const thumbs = im ? im.thumb : FS.cfg.images && FS.cfg.images.levels && FS.cfg.images.levels.thumb;   // a page not opened yet: site.json says thumbnails exist
  const name = level === "thumb" && thumbs ? `${P4(page)}-t.jpg` : im && level === "max" && im.max ? `${P4(page)}-max.jpg` : im && level !== "base" && im.hi ? `${P4(page)}-hi.jpg` : `${P4(page)}.jpg`;
  const t = (FS.cfg.images && FS.cfg.images.url) || "cloud/images/{path}";
  return here(t.replace("{path}", `${slug}/${name}`).replace("{dir}", encodeURIComponent("/" + slug)).replace("{file}", encodeURIComponent(name)));
}
function mapImg(s, el) {
  const u = new URL(s, location.href), q = Object.fromEntries(u.searchParams), slug = q.slug, page = +q.page;
  const pv = FS.pages.get(`${slug}/${page}`), im = pv && pv._img;
  if (!q.box && +q.w <= 300) return imgUrl(slug, page, "thumb");
  if (!q.box) return imgUrl(slug, page, im && im.max && +q.w > im.hi * 1.15 ? "max" : im && im.hi && +q.w > im.base * 1.15 ? "hi" : "base");
  if (!im) return TRANSPARENT;
  const top = imgUrl(slug, page, "max");
  if (el && el.id === "cropImg") cropInto(el, top, q.box.split(",").map(Number));
  return el && el.tagName === "A" ? top : el && el.id === "cropImg" ? top : TRANSPARENT;   // the zoom layer is not needed: the page itself is published at the scan's own sharpness
}
function cropInto(imgEl, url, box) {
  let cv = imgEl.parentNode && imgEl.parentNode.querySelector("canvas.fs-crop");
  if (!cv) { cv = document.createElement("canvas"); cv.className = "fs-crop"; cv.style.cssText = "max-width:100%;max-height:100%;display:block;margin:auto"; imgEl.after(cv); }
  imgEl.style.display = "none";
  const big = new Image();
  big.onload = () => {
    const W = big.naturalWidth, H = big.naturalHeight, sx = box[0] / 1000 * W, sy = box[1] / 1000 * H, sw = (box[2] - box[0]) / 1000 * W, sh = (box[3] - box[1]) / 1000 * H;
    cv.width = Math.max(1, Math.round(sw)); cv.height = Math.max(1, Math.round(sh));
    cv.getContext("2d").drawImage(big, sx, sy, sw, sh, 0, 0, cv.width, cv.height);
    cv.title = `cut from the published scan (${W} px wide); a crop at any dpi is only in the local viewer`;
  };
  big.src = url;
}
/* a region shown as an <img> (the cell's close-up card, the figure's crop, a diagram's picture): cut from the sharpest published image
   of the page in the browser, once that image is loaded (each page image fetched once), and set as the <img>'s picture */
const BIG = new Map();
function bigImage(url) {
  if (!BIG.has(url)) BIG.set(url, new Promise((ok, no) => { const b = new Image(); b.onload = () => ok(b); b.onerror = no; b.src = url; }));
  return BIG.get(url);
}
function cutRegion(url, box) {
  return bigImage(url).then(big => {
    const W = big.naturalWidth, H = big.naturalHeight, sx = box[0] / 1000 * W, sy = box[1] / 1000 * H;
    const sw = Math.max(1, (box[2] - box[0]) / 1000 * W), sh = Math.max(1, (box[3] - box[1]) / 1000 * H);
    const cv = document.createElement("canvas");
    cv.width = Math.round(sw); cv.height = Math.round(sh);
    cv.getContext("2d").drawImage(big, sx, sy, sw, sh, 0, 0, cv.width, cv.height);
    return cv.toDataURL("image/jpeg", 0.92);
  });
}
for (const [proto, prop] of [[HTMLImageElement.prototype, "src"], [HTMLAnchorElement.prototype, "href"]]) {
  const d = Object.getOwnPropertyDescriptor(proto, prop), was = new WeakMap();
  Object.defineProperty(proto, prop, { configurable: true, enumerable: true,
    get() { const real = d.get.call(this), w = was.get(this); return w && w.mapped === real ? w.asked : real; },
    set(v) {
      const s = String(v);
      if (s.startsWith("/img?") && FS.cfg) {
        const mapped = mapImg(s, this), asked = new URL(s, location.href).href;
        d.set.call(this, mapped || TRANSPARENT);
        was.set(this, { asked, mapped: d.get.call(this) });
        const q = new URL(s, location.href).searchParams, im = FS.pages.get(`${q.get("slug")}/${+q.get("page")}`);
        if (q.get("box") && this.tagName === "IMG" && this.id !== "cropImg" && im && im._img) {
          const el = this, top = imgUrl(q.get("slug"), +q.get("page"), "max");
          cutRegion(top, q.get("box").split(",").map(Number)).then(data => {
            const w = was.get(el);
            if (w && w.asked === asked) { d.set.call(el, data); was.set(el, { asked, mapped: data }); }     // still the region asked for
          }).catch(() => {});
        }
      } else { was.delete(this); d.set.call(this, v); }
    } });
}

/* an <img src="/img?..."> written as HTML (a card's crops, the page's digit samples) never passes the setter above: the same picture
   is given to it here, as soon as it is in the page */
function adoptImgs(root) {
  const list = root.tagName === "IMG" ? [root] : root.querySelectorAll ? root.querySelectorAll('img[src^="/img?"]') : [];
  for (const im of list) { const s = im.getAttribute("src"); if (s && s.startsWith("/img?")) im.src = s; }
}
if (typeof MutationObserver !== "undefined") new MutationObserver(ms => { for (const m of ms) for (const n of m.addedNodes) if (n.nodeType === 1) adoptImgs(n); })
  .observe(document.documentElement, { childList: true, subtree: true });

/* ---- sign in, and the badge that says this is the online copy ---- */
const CSS = `.fs-badge{font-size:11.5px;padding:2px 7px;border:1px solid var(--line,#ccc);border-radius:10px;color:var(--dim,#666);white-space:nowrap}
#fsUser{white-space:nowrap}
#fsLoginDlg{border:1px solid var(--line);border-radius:14px;padding:0;background:var(--card);color:var(--ink);box-shadow:0 24px 64px rgba(0,0,0,.45);width:min(360px,calc(100vw - 32px))}
#fsLoginDlg::backdrop{background:rgba(8,10,14,.62);backdrop-filter:blur(3px)}
#fsLoginDlg form{display:flex;flex-direction:column;gap:12px;padding:28px 28px 24px}
#fsLoginDlg form>b{font-family:"EB Garamond",Georgia,serif;font-size:26px;font-weight:600;letter-spacing:.01em}
#fsLoginDlg .why{margin:-6px 0 6px;font-size:13.5px;color:var(--dim)}
#fsLoginDlg input{font:inherit;font-size:15px;padding:10px 12px;border:1px solid var(--line);border-radius:9px;background:var(--pane);color:var(--ink);outline:none}
#fsLoginDlg input:focus{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 28%,transparent)}
#fsLoginDlg .err{min-height:1em;font-size:13px}
#fsLoginDlg form>div{margin-top:6px}
#fsLoginDlg button{font:inherit;padding:9px 16px;border-radius:9px;border:1px solid var(--line);background:transparent;color:var(--ink);cursor:pointer}
#fsLoginDlg button.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink,#fff);font-weight:600}
#theme{display:none!important}
#fsFix{border:1px solid var(--line,#ccc);border-radius:6px;margin:10px 0 0;padding:6px 10px 8px;font-size:12.5px}
#fsFix legend{font-weight:600;padding:0 4px}
#fsFix .r{display:flex;gap:8px;align-items:center;margin:4px 0}
#fsFix .r label{min-width:150px}
#fsFix input{flex:1;font:inherit;padding:3px 6px}`;
function renderUser() {
  const b = document.getElementById("fsUser");
  if (!b) return;
  b.textContent = FS.user ? `${FS.user} · Sign out` : "Sign in";
  b.dataset.tip = FS.user ? "Signed in: your comments and proposed fixes are saved under your name. Click to sign out."
    : "Sign in to leave comments and propose fixes" + (FS.fnDown ? ` (the sign-in service did not answer: ${FS.fnDown})` : "");
  const by = document.getElementById("noteBy");
  if (by) { by.value = FS.user ? who(FS.user) : ""; by.disabled = true; }
}
function openLogin(why) {
  const d = document.getElementById("fsLoginDlg");
  d.querySelector(".why").textContent = why || "";
  d.querySelector(".err").textContent = "";
  d.showModal();
  setTimeout(() => d.querySelector("[name=user]").focus(), 20);
}
function install() {
  document.documentElement.dataset.theme = "dark";      /* the online copy is always dark, no switch for now */
  try { localStorage.setItem("fv-theme", "dark"); } catch (e) { /* private window */ }
  const st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st);
  const ref = document.getElementById("refresh");
  const pub = FS.cfg && FS.cfg.published ? String(FS.cfg.published).slice(0, 16).replace("T", " ") : "";
  const badge = document.createElement("span");
  badge.className = "fs-badge"; badge.textContent = "online copy";
  badge.dataset.tip = `The online copy of the dig-a viewer, published ${pub || "by dig-a publish"}. It shows the books as they were then; comments and proposed fixes go to the maintainer, and agents answer them after <code>dig-a reviews pull</code>.\nOnly in the local viewer: crops at any dpi, coverage worked out on demand, and agents' work as it happens.`;
  const user = document.createElement("button");
  user.id = "fsUser"; user.type = "button";
  user.onclick = async () => {
    if (!FS.user) return openLogin("");
    try { await fn("logout", { method: "POST", body: "{}" }); } catch (e) { /* the cookie goes anyway */ }
    FS.user = null; FS.cm.clear(); renderUser(); try { loadNotes(); } catch (e) { /* not ready */ } say("signed out");
  };
  if (ref) { ref.before(badge, user); ref.dataset.tip = "Reload the book, the page and the element from the online copy, and the comments from the store"; }
  const dlg = document.createElement("dialog");
  dlg.id = "fsLoginDlg";
  dlg.innerHTML = `<form><b>Sign in</b><span class="why dim"></span>
    <input name="user" autocomplete="username" placeholder="name" maxlength="32" required>
    <input name="password" type="password" autocomplete="current-password" placeholder="password" maxlength="200" required>
    <span class="err warn"></span><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" data-x>Cancel</button><button type="submit" class="primary">Sign in</button></div></form>`;
  document.body.appendChild(dlg);
  dlg.querySelector("[data-x]").onclick = () => dlg.close();
  /* a private copy: the books themselves need the login, so ask for it at once instead of showing "HTTP 401" */
  (async () => {
    if (await me()) return;
    try { const r = await ORIG(here("data/books.json"), { credentials: "same-origin", cache: "no-store" }); FS.gated = r.status === 401; } catch (e) { /* offline */ }
    if (FS.gated) openLogin("Sign in to see the books.");
  })();
  dlg.querySelector("form").onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    try {
      const j = await fn("login", { method: "POST", body: JSON.stringify({ user: f.user.value.trim().toLowerCase(), password: f.password.value }) });
      FS.user = j.user; f.password.value = ""; dlg.close(); renderUser(); FS.cm.clear(); say(`signed in as ${j.user}`);
      if (FS.gated) { location.reload(); return; }      /* the books were behind the login: load them now */
      try { loadNotes(); if (RV.data) reviewLoad(true).catch(() => {}); } catch (err) { /* not ready */ }
    } catch (err) { f.querySelector(".err").textContent = err.message; }
  };
  /* propose a fix: on a cell, besides the comment */
  const form = document.getElementById("noteForm"), foot = form && form.querySelector(".dft");
  if (form && foot) {
    const fs = document.createElement("fieldset");
    fs.id = "fsFix"; fs.style.display = "none";
    fs.innerHTML = `<legend>Propose a fix for this cell</legend>
      <div class="r"><label for="fsFixVal">The cell should hold</label><input id="fsFixVal" maxlength="200" placeholder="e.g. 158"></div>
      <div class="r"><label for="fsFixSeen">What the scan shows</label><input id="fsFixSeen" maxlength="500" placeholder="as printed, e.g. 158"></div>
      <div class="r"><span class="dim" style="flex:1">It becomes an open doubt on the cell under your name; an agent settles it against the print. The text above, if any, goes with it.</span><button type="button" id="fsFixGo">Propose fix</button></div>`;
    foot.before(fs);
    document.getElementById("fsFixGo").onclick = async () => {
      const t = S.noteT || {}, v = document.getElementById("fsFixVal").value.trim(), seen = document.getElementById("fsFixSeen").value.trim();
      const err = document.getElementById("noteErr");
      if (!v || !seen) { err.textContent = "Give both: the value the cell should hold, and what the scan shows."; return; }
      const r = await answer(new URL("/api/comment", location.href), { method: "POST", body: JSON.stringify({ _fix: true, slug: S.slug, page: S.page, ref: t.ref, row: t.row, col: t.col, proposed: v, seen, text: document.getElementById("noteText").value.trim() || undefined }) });
      const j = await r.json();
      if (!r.ok) { err.textContent = j.error; return; }
      document.getElementById("noteDlg").close();
      say(`fix proposed for ${t.row} · ${t.col}: ${v} (it becomes a doubt when the maintainer imports the reviews)`);
      try { loadNotes(); } catch (e) { /* not ready */ }
    };
  }
  if (typeof window.openNote === "function") {
    const orig = window.openNote;
    window.openNote = function (t) {
      orig.apply(this, arguments);
      const fx = document.getElementById("fsFix");
      if (fx) { fx.style.display = t && t.ref && t.row && t.col ? "" : "none"; document.getElementById("fsFixVal").value = ""; document.getElementById("fsFixSeen").value = ""; }
      renderUser();
      if (!FS.user) document.getElementById("noteErr").textContent = "Sign in (top right) to save a comment.";
    };
  }
  const dpi = document.getElementById("cropDpi");
  if (dpi) { dpi.disabled = true; dpi.title = "Online, a crop is cut from the published scan at its own sharpness; any dpi only in the local viewer"; }
  me();
}
FS.install = () => cfgP.then(install);
})();
