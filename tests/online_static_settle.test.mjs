// R48 online, end to end in node: the published viewer's static.js (the site's side) and the function (lib/handler.js) with a
// fake R2 bucket, on a book `dig-a publish` wrote. A reviewer settles a figure, sees it pending, takes it back, settles again;
// the review files are left in OUT for `dig-a reviews pull` (tests/test_online_settle.py).
//   node tests/online_static_settle.test.mjs PUBLIC CLOUD OUT   with FOLIO_TEST_HASH (password "pw-anna-1")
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
const env = { FOLIO_SECRET: "x".repeat(40), FOLIO_USERS: `anna:${process.env.FOLIO_TEST_HASH}`, FOLIO_BUCKET: bucket };
let jar = "";
async function net(input, opt = {}) {                    // the network as the page sees it: the site's files and its function
  const u = new URL(typeof input === "string" ? input : input.url, SITE);
  if (u.pathname.startsWith("/fn/")) {
    const r = await handle(new Request(u.href, { method: opt.method || "GET", body: opt.body,
      headers: { ...(opt.headers || {}), ...(jar ? { cookie: jar } : {}), origin: SITE } }), env);
    const sc = r.headers.get("set-cookie");
    if (sc) jar = sc.split(";")[0];
    return r;
  }
  const f = join(PUB, decodeURIComponent(u.pathname));
  return existsSync(f) && statSync(f).isFile() ? new Response(readFileSync(f)) : new Response("", { status: 404 });
}
globalThis.window = globalThis;
globalThis.fetch = net;
globalThis.location = new URL(SITE + "/");
const dlg = { showModal() { dlg.shown = true; }, querySelector: () => ({ textContent: "", focus() {} }) };     // the sign-in form
globalThis.document = { baseURI: SITE + "/", getElementById: id => (id === "fsLoginDlg" ? dlg : null), documentElement: { dataset: {} } };
globalThis.HTMLImageElement = class {}; globalThis.HTMLAnchorElement = class {};
vm.runInThisContext(readFileSync(new URL("../src/diga/web/static.js", import.meta.url), "utf8"));

const api = async (path, body) => {
  const r = await window.fetch(SITE + path, body ? { method: "POST", body: JSON.stringify(body) } : undefined);
  return [r.status, await r.json()];
};
const T7 = "book/p1/t7", EL = `/api/element?slug=book&ref=${T7}`, CELLS = `/api/cells?slug=book&ref=${T7}`;
const cell = (el, r, c) => el.rows.find(x => x.id === r).cells[c];

// signed out: no write
let [s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "fix", value: "200" });
assert.equal(s, 401); assert.equal(dlg.shown, true);
assert.equal((await net("/fn/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ user: "anna", password: "pw-anna-1" }) })).status, 200);
window.FOLIO_STATIC.user = undefined;                    // as after a sign-in: asked again

[s, j] = await api(EL);
assert.equal(s, 200); assert.equal(cell(j, "r002", "maize"), "260");
const doubt = j.doubts["r002|maize"][0].id;
assert.equal(j.pending, undefined);

// as printed, with a value other than the table's: refused as locally
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r001", col: "rice", action: "as_printed", value: "31" });
assert.equal(s, 400); assert.match(j.error, /now holds '30'/);

// "the print reads 200": pending, shown in the shapes the local API gives once it is recorded
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "fix", value: "200", by: "ignored" });
assert.equal(s, 200, JSON.stringify(j));
assert.equal(j.ok, true); assert.equal(j.before, "260"); assert.equal(j.value, "200"); assert.equal(j.pending, true); assert.match(j.wid, /^w-/);
const first = j.wid;
let rec = JSON.parse([...objs.entries()].find(([k]) => k.startsWith("book/reviews/"))[1]);
assert.equal(rec.kind, "settle"); assert.equal(rec.held, "260"); assert.deepEqual(rec.issues, [doubt]); assert.equal(rec.user, "anna");
[s, j] = await api(EL);
assert.equal(cell(j, "r002", "maize"), "200");
assert.equal(j.doubts["r002|maize"], undefined);
assert.equal(j.settled["r002|maize"].find(x => x.id === doubt).outcome, "corrected");
assert.equal(j.pending.length, 1); assert.equal(j.pending[0].mine, true); assert.equal(j.pending[0].by, "reviewer anna");
assert.equal(j.corrected["r002|maize"].at(-1).after, "200");
[s, j] = await api(CELLS);                                  
assert.equal(s, 200); assert.equal((j.doubts || {})["r002|maize"], undefined); assert.equal(j.pending.length, 1);
const c = j.cells.find(x => x.row === "r002" && x.col === "maize");
assert.ok(c, "the pinned cell");
assert.equal(c.value, "200"); assert.equal(c.checked.how, "typed from the print"); assert.ok(c.checked.pending);
[s, j] = await api("/api/settle/pending?slug=book&page=1");
assert.deepEqual(j.pending.map(p => p.wid), [first]);

// taken back: the cell is as published again
[s, j] = await api("/api/settle/cancel", { slug: "book", wid: first });
assert.equal(s, 200); assert.equal(j.cancelled, first);
[s, j] = await api(EL);
assert.equal(cell(j, "r002", "maize"), "260"); assert.equal(j.doubts["r002|maize"][0].id, doubt); assert.equal(j.pending, undefined);
[s, j] = await api("/api/settle/cancel", { slug: "book", wid: first });
assert.equal(s, 404);

// settled again, and a figure confirmed as printed
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r002", col: "maize", action: "fix", value: "200" });
assert.equal(s, 200);
[s, j] = await api("/api/settle", { slug: "book", ref: T7, row: "r001", col: "rice", action: "as_printed", value: "30", ocr_differs: true });
assert.equal(s, 200); assert.deepEqual(j.settled, []); assert.equal(j.value, "30");
[s, j] = await api(EL);
assert.equal(j.settled["r001|rice"][0].outcome, "as printed"); assert.equal(j.pending.length, 2);
// comments are not disturbed by the settle files
[s, j] = await api("/api/comments?slug=book&page=1");
assert.equal(s, 200); assert.deepEqual(j.comments, []);

for (const [k, v] of objs) if (k.startsWith("book/reviews/")) { mkdirSync(join(OUT, "book", "reviews"), { recursive: true }); writeFileSync(join(OUT, k), v); }
console.log("static settle ok");
