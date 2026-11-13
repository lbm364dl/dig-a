// Run the published site on this computer, for a test before deploying: the static files from public/ and /fn/* through
// the same handler the hosts run (lib/handler.js). Only for local tests: node dev.mjs [--port 8788] [--env FILE]
//   FILE holds KEY=VALUE lines (FOLIO_SECRET, FOLIO_USERS, NC_DAV_URL, NC_USER, NC_APP_PASSWORD, ...).
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { readFileSync, existsSync } from "node:fs";
import { join, normalize, extname, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { handle, gate } from "./lib/handler.js";

const here = dirname(fileURLToPath(import.meta.url));
const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const port = +arg("--port", 8788), host = arg("--host", "127.0.0.1");
const env = { ...process.env };
const envFile = arg("--env", join(here, ".dev.vars"));
if (existsSync(envFile)) {
  for (const line of readFileSync(envFile, "utf8").split("\n")) {
    const m = /^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)\s*$/.exec(line);
    if (m) env[m[1]] = m[2].replace(/^"(.*)"$/, "$1");
  }
}
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".json": "application/json", ".jpg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml" };
const root = join(here, "public");

createServer(async (req, res) => {
  const url = `http://${req.headers.host}${req.url}`;
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const request = new Request(url, { method: req.method, headers: req.headers, body: ["GET", "HEAD"].includes(req.method) ? undefined : Buffer.concat(chunks) });
  let response = await gate(request, env);
  if (!response && new URL(url).pathname.startsWith("/fn/")) response = await handle(request, env);
  if (!response) {
    let p = decodeURIComponent(new URL(url).pathname);
    if (p.endsWith("/")) p += "index.html";
    const f = normalize(join(root, p));
    if (!f.startsWith(root)) response = new Response("no", { status: 403 });
    else {
      try { response = new Response(await readFile(f), { headers: { "content-type": TYPES[extname(f)] || "application/octet-stream", "cache-control": "no-cache" } }); }
      catch (e) { response = new Response("not found", { status: 404 }); }
    }
  }
  const headers = {};
  response.headers.forEach((v, k) => { headers[k] = v; });
  res.writeHead(response.status, headers);
  res.end(Buffer.from(await response.arrayBuffer()));
}).listen(port, host, () => console.log(`dig-a online, local test: http://${host}:${port}/  (static site + /fn/*)`));
