// The online function (src/diga/web/lib/handler.js) against a fake WebDAV store. Run by tests/test_online.py:
//   node tests/online_handler.test.mjs   with DIGA_TEST_HASH = a hash `dig-a reviews user` made for password "pw-anna-1"
import assert from "node:assert/strict";
import { handle, gate, validate, parseUsers, checkPassword, _reset } from "../src/diga/web/lib/handler.js";

const DAV = "https://cloud.test/remote.php/dav/files/svc/diga";
const store = new Map([["books.json", JSON.stringify({ books: ["book"] })],
  ["book/comments.json", JSON.stringify({ comments: [{ id: "c001", text: "old" }], imported: ["20260101T000000000Z-ben-aaaaaa.json"] })],
  ["book/reviews/20260101T000000000Z-ben-aaaaaa.json", JSON.stringify({ kind: "comment", text: "imported already" })],
  ["images/book/p0001.jpg", "JPEG"]]);
const calls = [];
globalThis.fetch = async (url, opt = {}) => {
  url = String(url);
  calls.push([opt.method || "GET", url]);
  assert.ok(url.startsWith(DAV + "/"), "only the store is called: " + url);
  assert.equal(opt.headers.authorization, "Basic " + btoa("svc:app-pw"));
  const p = decodeURIComponent(url.slice(DAV.length + 1)).replace(/\/$/, "");
  const m = opt.method || "GET";
  if (m === "GET") return store.has(p) ? new Response(store.get(p)) : new Response("", { status: 404 });
  if (m === "PUT") {
    const dir = p.split("/").slice(0, -1).join("/");
    if (!store.has(dir + "/")) return new Response("", { status: 409 });
    if (store.has(p) && opt.headers["if-none-match"] === "*") return new Response("", { status: 412 });
    store.set(p, opt.body); return new Response("", { status: 201 });
  }
  if (m === "MKCOL") { store.set(p + "/", ""); return new Response("", { status: 201 }); }
  if (m === "PROPFIND") {
    const names = [...store.keys()].filter(k => k.startsWith(p + "/") && !k.slice(p.length + 1).includes("/"));
    if (!names.length && !store.has(p + "/")) return new Response("", { status: 404 });
    const xml = `<d:multistatus xmlns:d="DAV:"><d:response><d:href>/x/${p}/</d:href></d:response>` +
      names.map(n => `<d:response><d:href>/x/${encodeURIComponent(n.split("/").pop())}</d:href></d:response>`).join("") + "</d:multistatus>";
    return new Response(xml, { status: 207 });
  }
  return new Response("", { status: 405 });
};
store.set("book/reviews/", "");

const env = { DIGA_SECRET: "x".repeat(40), DIGA_USERS: `anna:${process.env.DIGA_TEST_HASH}\n# a comment line`, NC_DAV_URL: DAV,
  NC_USER: "svc", NC_APP_PASSWORD: "app-pw", DIGA_IMAGES: "share" };
const SITE = "https://site.test";
const req = (path, { method = "GET", body, cookie, origin, type = "application/json" } = {}) => new Request(SITE + path, {
  method, body: body === undefined ? undefined : (typeof body === "string" ? body : JSON.stringify(body)),
  headers: { ...(body !== undefined ? { "content-type": type } : {}), ...(cookie ? { cookie } : {}), ...(origin ? { origin } : {}) } });
const J = async r => [r.status, await r.json()];

// users and passwords: the form `dig-a reviews user` writes
assert.deepEqual(Object.keys(parseUsers(env.DIGA_USERS)), ["anna"]);
assert.equal(await checkPassword("pw-anna-1", process.env.DIGA_TEST_HASH), true);
assert.equal(await checkPassword("pw-anna-2", process.env.DIGA_TEST_HASH), false);

// login
assert.deepEqual(await J(await handle(req("/fn/me"), env)), [200, { user: null, images: "share" }]);
assert.equal((await handle(req("/fn/login", { method: "POST", body: { user: "anna", password: "nope" } }), env)).status, 401);
assert.equal((await handle(req("/fn/login", { method: "POST", body: { user: "eve", password: "pw-anna-1" } }), env)).status, 401);
assert.equal((await handle(req("/fn/login", { method: "POST", body: "user=anna", type: "application/x-www-form-urlencoded" }), env)).status, 415);
let r = await handle(req("/fn/login", { method: "POST", body: { user: "Anna", password: "pw-anna-1" } }), env);
assert.equal(r.status, 200);
const sc = r.headers.get("set-cookie");
assert.match(sc, /^diga_session=[^;]+; Path=\/; HttpOnly; SameSite=Strict; Max-Age=\d+; Secure$/);
const cookie = sc.split(";")[0];
assert.deepEqual((await J(await handle(req("/fn/me", { cookie }), env)))[1].user, "anna");
// a forged or tampered cookie is nobody
assert.equal((await J(await handle(req("/fn/me", { cookie: cookie.replace(/.$/, c => c === "A" ? "B" : "A") }), env)))[1].user, null);
assert.equal((await J(await handle(req("/fn/me", { cookie }), { ...env, DIGA_SECRET: "y".repeat(40) })))[1].user, null);
// a user taken out of the list is out at once
assert.equal((await J(await handle(req("/fn/me", { cookie }), { ...env, DIGA_USERS: "" })))[1].user, null);

// writes
assert.equal((await handle(req("/fn/write", { method: "POST", body: { kind: "comment" } }), env)).status, 401);
const write = body => handle(req("/fn/write", { method: "POST", body, cookie, origin: SITE }), env);
assert.equal((await handle(req("/fn/write", { method: "POST", body: {}, cookie, origin: "https://evil.test" }), env)).status, 403);
for (const [bad, why] of [
  [{ kind: "comment", slug: "nobook", page: 1, text: "x" }, /no such book/],
  [{ kind: "comment", slug: "book", page: 1 }, /needs some text/],
  [{ kind: "comment", slug: "book", page: 1, text: "x", ref: "book/p2/t7" }, /on this page/],
  [{ kind: "comment", slug: "book", page: 1, text: "x", box: [5, 5, 1, 9] }, /permille/],
  [{ kind: "comment", slug: "book", page: 1, text: "x".repeat(4001) }, /at most 4000/],
  [{ kind: "fix", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", proposed: "200" }, /seen/],
  [{ kind: "edit", slug: "book", id: "c001" }, /needs some text/],
  [{ kind: "answer", slug: "book", id: "../x", text: "y" }, /id/],
  [{ kind: "comment", slug: "book", page: 1, text: "x", targets: [{ ref: "book/p1/t7" }, { ref: "other/p1/t7" }] }, /on this page/],
  [{ kind: "rm", slug: "book" }, /kind/]]) {
  const [s, j] = await J(await write(bad));
  assert.ok(s === 400 || s === 404, JSON.stringify(bad) + " -> " + s);
  assert.match(j.error, why);
}
assert.equal((await handle(req("/fn/write", { method: "POST", body: "x".repeat(17000), cookie }), env)).status, 413);
let [s, rec] = await J(await write({ kind: "comment", slug: "book", page: 1, text: "look", ref: "book/p1/t7", row: "r002", col: "maize", doubt: true, send: true, by: "mallory",
  targets: [{ ref: "book/p1/t7", row: "r002", col: "maize" }, { box: [1, 2, 3, 4], label: "a note" }], extra: "dropped" }));
assert.equal(s, 200);
assert.equal(rec.user, "anna");                        // the session says who, never the body
assert.equal(rec.by, undefined); assert.equal(rec.extra, undefined);
assert.match(rec.file, /^\d{8}T\d{9}Z-anna-[a-z0-9]{6,}\.json$/);
assert.equal(rec.wid, "w-" + rec.file.split("-").pop().replace(".json", ""));
assert.equal(rec.targets.length, 2);
assert.deepEqual(JSON.parse(store.get(`book/reviews/${rec.file}`)), rec);
[s, rec] = await J(await write({ kind: "fix", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", proposed: "200", seen: "200", value: "260" }));
assert.equal(s, 200); assert.equal(rec.proposed, "200");
// R48: a figure settled online, and taken back
for (const [bad, why] of [
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "fix", value: "200" }, /held/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "drop", value: "200", held: "260" }, /action/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "fix", value: "200", held: "260", confidence: "high" }, /confidence/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "fix", value: "", held: "260" }, /print reads/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p2/t7", row: "r002", col: "maize", action: "fix", value: "2", held: "260" }, /on this page/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", action: "as_printed" }, /figure .* or on a doubt/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", issue: "i004", action: "fix", value: "2" }, /as_printed/],
  [{ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "use", value: "2", held: "2?", issues: ["../x"] }, /issues/],
  [{ kind: "unsettle", slug: "book", id: "c001" }, /settle taken back/]]) {
  const [s, j] = await J(await write(bad));
  assert.equal(s, 400, JSON.stringify(bad) + " -> " + s);
  assert.match(j.error, why);
}
[s, rec] = await J(await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "fix", value: " 200 ",
  held: "260", issues: ["i004", "i004"], ocr_differs: true, by: "mallory" }));
assert.equal(s, 200);
assert.equal(rec.user, "anna"); assert.equal(rec.by, undefined);
assert.equal(rec.value, "200"); assert.equal(rec.held, "260"); assert.deepEqual(rec.issues, ["i004"]); assert.equal(rec.ocr_differs, true);
assert.match(rec.wid, /^w-[a-z0-9]{6,}$/);
const settleWid = rec.wid;
assert.equal(rec.confidence, undefined);
[s, rec] = await J(await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "use", value: "200",
  held: "2?0", issues: ["i004"], confidence: "low" }));          // R123.4: a reviewer not sure of the answer
assert.equal(s, 200); assert.equal(rec.confidence, "low");
[s, rec] = await J(await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "as_printed", value: "", held: "" }));
assert.equal(s, 200); assert.equal(rec.held, ""); assert.deepEqual(rec.issues, []);       // an empty cell confirmed as printed
[s, rec] = await J(await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r003", issue: "i007", action: "as_printed" }));
assert.equal(s, 200); assert.equal(rec.row, undefined); assert.equal(rec.issue, "i007");
[s, rec] = await J(await write({ kind: "unsettle", slug: "book", id: settleWid }));
assert.equal(s, 200); assert.equal(rec.id, settleWid); assert.equal(rec.wid, undefined);
[s, rec] = await J(await write({ kind: "send", slug: "book", id: "c001", text: "ignored for a send" }));
assert.equal(s, 200); assert.equal(rec.text, undefined);
// a new folder is made when it is missing
store.delete("book/reviews/");
for (const k of [...store.keys()]) if (k.startsWith("book/reviews/") && !k.includes("ben")) store.delete(k);
[s, rec] = await J(await write({ kind: "answer", slug: "book", id: "w-abcdef", text: "me too" }));
assert.equal(s, 200);
assert.ok(store.has("book/reviews/"));

// reads: comments.json and the files not imported yet
_reset();
[s, rec] = await J(await handle(req("/fn/comments?slug=book", { cookie }), env));
assert.equal(s, 200);
assert.deepEqual(rec.published.comments.map(c => c.id), ["c001"]);
assert.deepEqual(rec.events.map(e => e.text), ["me too"]);         // the imported file is skipped
assert.equal(rec.more, false);
assert.equal((await handle(req("/fn/comments?slug=nobook", { cookie }), env)).status, 404);
assert.equal((await handle(req("/fn/comments?slug=book"), env)).status, 401);

// images through the function only when asked for, and only signed in
assert.equal((await handle(req("/fn/img/book/p0001.jpg", { cookie }), env)).status, 404);
const penv = { ...env, DIGA_IMAGES: "proxy" };
r = await handle(req("/fn/img/book/p0001.jpg", { cookie }), penv);
assert.equal(r.status, 200); assert.equal(await r.text(), "JPEG");
assert.equal((await handle(req("/fn/img/book/p0001.jpg"), penv)).status, 401);
assert.equal((await handle(req("/fn/img/../users.txt", { cookie }), penv)).status, 404);

// DIGA_PRIVATE: the data needs the session, the page does not
assert.equal(await gate(req("/data/books.json"), env), null);
assert.equal((await gate(req("/data/books.json"), { ...env, DIGA_PRIVATE: "1" })).status, 401);
assert.equal(await gate(req("/data/books.json", { cookie }), { ...env, DIGA_PRIVATE: "1" }), null);
assert.equal(await gate(req("/index.html"), { ...env, DIGA_PRIVATE: "1" }), null);

// rate limits: 30 writes a minute per user
_reset();
let last;
for (let i = 0; i < 31; i++) last = await write({ kind: "answer", slug: "book", id: "c001", text: "n" + i });
assert.equal(last.status, 429);
// settling figures counts apart (one write a figure): 90 a minute, and comments being limited does not stop them
for (let i = 0; i < 90; i++) last = await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "as_printed", value: "1", held: "1" });
assert.equal(last.status, 200);
last = await write({ kind: "settle", slug: "book", page: 1, ref: "book/p1/t7", row: "r002", col: "maize", action: "as_printed", value: "1", held: "1" });
assert.equal(last.status, 429);
for (let i = 0; i < 25; i++) last = await handle(req("/fn/login", { method: "POST", body: { user: "anna", password: "x" } }), env);
assert.equal(last.status, 429);

// validate() on its own: only known fields survive
assert.deepEqual(Object.keys(validate({ kind: "close", slug: "book", id: "c001", text: "done", junk: 1 }, "anna")).sort(), ["id", "kind", "slug", "text", "user", "v"]);
console.log("handler: all checks passed");
