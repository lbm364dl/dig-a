// Vercel Routing Middleware: with FOLIO_PRIVATE=1 the site's data (data/) needs a login too. Untested on Vercel itself
// (docs/online.md); returning nothing lets the request through.
import { gate } from "./lib/handler.js";

export const config = { matcher: "/data/:path*" };

export default async function middleware(request) {
  const r = await gate(request, process.env);
  return r || undefined;
}
