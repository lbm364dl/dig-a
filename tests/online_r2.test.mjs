// The online function with its store in a Cloudflare R2 bucket (bound as FOLIO_BUCKET), against a fake bucket that keeps
// R2's calls (get/head/put/list with prefix, delimiter and pages). Run by tests/test_online.py with FOLIO_TEST_HASH set.
import assert from "node:assert/strict";
import { handle, _reset } from "../src/diga/web/lib/handler.js";

const objs = new Map([["books.json", JSON.stringify({ books: ["book"] })],
  ["users.txt", ""],
  ["book/comments.json", JSON.stringify({ comments: [{ id: "c001", text: "old" }], imported: ["20260101T000000000Z-ben-aaaaaa.json"] })],
  ["book/reviews/20260101T000000000Z-ben-aaaaaa.json", JSON.stringify({ kind: "comment", text: "imported already" })],
  ["book/reviews/20260102T000000000Z-ben-bbbbbb.json", JSON.stringify({ kind: "comment", text: "not yet imported" })],
  ["book/reviews/sub/deeper.json", "{}"],
  ["images/book/p0001.jpg", "JPEG"]]);
const obj = v => ({ body: new Blob([v]).stream(), text: async () => v });
const bucket = {
  async get(k) { return objs.has(k) ? obj(objs.get(k)) : null; },
  async head(k) { return objs.has(k) ? { key: k } : null; },
  async put(k, v) { objs.set(k, String(v)); return { key: k }; },
  async list({ prefix = "", delimiter, cursor } = {}) {     // two keys a page, so paging is exercised
    let keys = [...objs.keys()].filter(k => k.startsWith(prefix)).sort();
    if (delimiter) keys = keys.filter(k => !k.slice(prefix.length).includes(delimiter));
    const at = cursor ? +cursor : 0, page = keys.slice(at, at + 2);
    return { objects: page.map(key => ({ key })), truncated: at + 2 < keys.length, cursor: String(at + 2) };
  },
};
globalThis.fetch = async url => { throw new Error("no network call with an R2 store: " + url); };

const env = { FOLIO_SECRET: "x".repeat(40), FOLIO_USERS: `anna:${process.env.FOLIO_TEST_HASH}`, FOLIO_BUCKET: bucket, FOLIO_IMAGES: "share" };
const SITE = "https://site.test";
const req = (path, { method = "GET", body, cookie } = {}) => new Request(SITE + path, {
  method, body: body === undefined ? undefined : JSON.stringify(body),
  headers: { ...(body !== undefined ? { "content-type": "application/json" } : {}), ...(cookie ? { cookie } : {}), origin: SITE } });

let r = await handle(req("/fn/login", { method: "POST", body: { user: "anna", password: "pw-anna-1" } }), env);
assert.equal(r.status, 200);
const cookie = r.headers.get("set-cookie").split(";")[0];

// a write is one new object under <slug>/reviews/
r = await handle(req("/fn/write", { method: "POST", cookie, body: { kind: "comment", slug: "book", page: 3, text: "a look" } }), env);
assert.equal(r.status, 200, await r.clone().text());
const rec = await r.json();
assert.ok(objs.has(`book/reviews/${rec.file}`) && JSON.parse(objs.get(`book/reviews/${rec.file}`)).text === "a look");
assert.equal((await handle(req("/fn/write", { method: "POST", cookie, body: { kind: "comment", slug: "nobook", page: 1, text: "x" } }), env)).status, 404);

// comments: the published ones, and the review files not yet imported (over several list pages; not files in sub-folders)
_reset();
r = await handle(req("/fn/login", { method: "POST", body: { user: "anna", password: "pw-anna-1" } }), env);
const c2 = r.headers.get("set-cookie").split(";")[0];
const got = await (await handle(req("/fn/comments?slug=book", { cookie: c2 }), env)).json();
assert.equal(got.published.comments[0].id, "c001");
assert.deepEqual(got.events.map(e => e.text).sort(), ["a look", "not yet imported"]);

// images behind the login come from the bucket
const penv = { ...env, FOLIO_IMAGES: "proxy" };
r = await handle(req("/fn/img/book/p0001.jpg", { cookie: c2 }), penv);
assert.equal(r.status, 200);
assert.equal(await r.text(), "JPEG");
assert.equal((await handle(req("/fn/img/book/p0002.jpg", { cookie: c2 }), penv)).status, 404);

// no store at all: said plainly
_reset();                            // nothing cached from the reads above
const none = await handle(req("/fn/comments?slug=book", { cookie: c2 }), { ...env, FOLIO_BUCKET: undefined });
assert.equal(none.status, 500);
assert.match((await none.json()).error, /bind an R2 bucket as FOLIO_BUCKET, or set NC_DAV_URL/);
console.log("r2 ok");
