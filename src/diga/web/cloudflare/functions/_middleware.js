// Cloudflare Pages: with FOLIO_PRIVATE=1 the site's data (data/) needs a login too; otherwise every request passes.
import { gate } from "../lib/handler.js";

export const onRequest = async context => (await gate(context.request, context.env)) || context.next();
