// Cloudflare Pages Functions adapter: every /fn/* request goes to the portable handler (lib/handler.js).
import { handle } from "../../lib/handler.js";

export const onRequest = context => handle(context.request, context.env);
