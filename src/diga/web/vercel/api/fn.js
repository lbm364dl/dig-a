// Vercel adapter: /fn/* is rewritten here (vercel.json); the portable handler does the rest (lib/handler.js).
import { handle } from "../lib/handler.js";

export const config = { runtime: "edge" };

export default function (request) {
  return handle(request, process.env);
}
