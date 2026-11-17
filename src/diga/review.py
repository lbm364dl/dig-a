"""A page for a person: every open doubt, with the place on the page it is
about, what the readings said, what was decided meanwhile, and buttons to
settle it. Served on this computer only; a static snapshot has no buttons."""
from __future__ import annotations

import base64
import html
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import lib, numfmt, pdf
from .element import Element, all_elements, label_of

CSS = """
:root{--bg:#f6f5f1;--card:#fff;--ink:#1d1d1b;--dim:#6b6a65;--line:#dcdad2;--accent:#9a3412;--ok:#166534;--warn:#fff7e6}
@media(prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecebe6;--dim:#a3a29b;--line:#34332f;--accent:#fdba74;--ok:#86efac;--warn:#2a2415}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 60px}h1{font-size:20px;margin:0 0 2px}.sub{color:var(--dim);margin:0 0 18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:0 0 16px}
.ref{font:12px ui-monospace,monospace;color:var(--dim);word-break:break-all}.what{font-size:17px;margin:4px 0 6px}
.val{font:600 17px ui-monospace,monospace;color:var(--accent)}.why{margin:6px 0}
.dec{background:var(--warn);border-left:3px solid var(--accent);padding:6px 10px;margin:8px 0;border-radius:0 4px 4px 0}
.shot{position:relative;margin:10px 0 4px;border:1px solid var(--line);overflow:hidden;border-radius:4px;background:#fff}
.shot img{display:block;width:100%}.mark{position:absolute;border:2px solid #dc2626;border-radius:3px;box-shadow:0 0 0 2000px rgba(0,0,0,.06)}
.zoom img{max-width:100%;max-height:120px;border:1px solid var(--line);border-radius:4px;background:#fff}
.cap{font-size:12px;color:var(--dim)}.cap a{color:var(--accent)}table{border-collapse:collapse;margin:6px 0;font-size:13px}td{padding:2px 12px 2px 0}td.v{font-family:ui-monospace,monospace}
.acts{display:inline-flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0}.q{margin:10px 0 4px}
button{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
button.p{background:var(--ink);color:var(--bg);border-color:var(--ink)}input{font:inherit;padding:6px 8px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);width:9em}
.done{color:var(--ok);font-weight:600}.fail{color:#dc2626;font-weight:600}code{font:12px ui-monospace,monospace;background:var(--bg);padding:1px 4px;border-radius:3px}
"""

JS = """
async function act(card, box, action, value){
  let out;
  try {
    const r = await fetch('/act', {method:'POST', headers:{'content-type':'application/json'},
      body: JSON.stringify({ref: card.dataset.ref, action, value})});
    out = await r.json();
  } catch (err) {
    box.insertAdjacentHTML('beforeend', '<span class="fail">Not saved: the review page is no longer running on this computer. Start it again with dig-a review and reload.</span>');
    return;
  }
  box.innerHTML = out.ok ? '<span class="done">' + out.message + '</span>' : '<span class="fail">' + out.message + '</span>';
  if (out.ok && !card.querySelector('button')) { const n = document.getElementById('n'); n.textContent = String(Number(n.textContent) - 1); }
}
document.addEventListener('click', e => {
  const b = e.target.closest('button[data-act]'); if (!b) return;
  const box = b.closest('.acts'); const input = box.querySelector('input');
  if (b.dataset.act === 'printed_is' && !input.value.trim()) { input.focus(); return; }
  act(b.closest('.card'), box, b.dataset.act, input ? input.value.trim() : '');
});
"""


def _png(slug, page, box, dpi):
    name = f"review_p{page:04d}@{dpi}_" + "-".join(str(int(v)) for v in box) + ".png"
    return base64.b64encode(pdf.render(lib.blob(slug), page, lib.cache_dir(slug) / name, dpi, box).read_bytes()).decode()


def doubts(slugs, everything=False):
    """What a person may want to see: cells with an open doubt about what is printed, and cells
    carrying a suggestion nobody has reviewed. By default only those an agent has handed over
    with a suggestion; the rest are still being worked."""
    from .cli import _where, printed_label
    out = []
    for slug in slugs:
        src = lib.source(slug)
        for el in all_elements(slug):
            st = el.state()
            cells = {}
            for i in st["issues"].values():
                if i["open"] and (everything or i.get("decision")):
                    cells.setdefault((i.get("row"), i.get("col")), {"issues": []})["issues"].append(i)
            for key, sug in st["suggestions"].items():
                if sug["status"] == "not reviewed":
                    cells.setdefault(key, {"issues": []})
            for (row, col), c in cells.items():
                sug = st["suggestions"].get((row, col))
                history = [i for i in st["issues"].values() if i.get("row") == row and i.get("col") == col]
                ref = lib.Ref(slug, el.ref.page, el.ref.element, None, row, col)
                where = _where(el, st, row, col) if row and row in st["rows"] else None
                if not where:       # never leave a person without the page: fall back to the crop a correction kept, then the element's region
                    kept = [ev["evidence"] for ev in el.events() if ev["event"] == "correct" and ev.get("row") == row
                            and ev.get("col") == col and (ev.get("evidence") or {}).get("box")]
                    region = el.reading(st["base"]).get("box")
                    if kept:
                        where = {"box": kept[-1]["box"], "how": "the crop kept with the last correction of this cell"}
                    elif region:
                        where = {"box": region, "how": "the region this element was read from; the cell itself could not be placed"}
                band = cell = None
                if where:
                    b = where["box"]
                    band = [0, max(0, b[1] - 28), 1000, min(1000, b[3] + 28)]
                    if b[2] - b[0] < 600:
                        cell = b
                out.append({"ref": str(ref), "slug": slug, "page": el.ref.page, "element": el.ref.element,
                            "open": c["issues"], "history": history, "suggestion": sug,
                            "title": (src["facts"].get("title") or {}).get("value") or slug, "printed": printed_label(slug, el.ref.page),
                            "label": label_of(st["columns"], st["rows"][row], numfmt.of(slug)) if row and row in st["rows"] else "",
                            "value": st["rows"][row].get(col) if row and col and row in st["rows"] else None,
                            "heads": (next(iter(st["rows"].values())).get(col) or "") if col and st["rows"] else "",
                            "readings": el.readings_of_cell(row, col, st) if row and col and row in st["rows"] else {},
                            "band": band, "cell": cell, "how": where["how"] if where else None})
    return out


def page(slugs, static=False, everything=False):
    items = doubts(slugs, everything)
    e = html.escape
    parts = [f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>dig-a review</title><style>{CSS}</style><main><h1>For a person to look at</h1>"
             f"<p class=sub>" + " · ".join(f"<a href='/?book={e(x)}'>{e(x)}</a>" for x in slugs) + f"</p>"
             f"<p class=sub><span id=n>{len(items)}</span> cells in {e(', '.join(slugs))}. Two separate questions per cell: "
             f"what is printed, and what to do about it. Answering one does not answer the other.</p>"]
    for d in items:
        sug = d["suggestion"]
        parts.append(f"<section class=card data-ref='{e(d['ref'])}'>"
                     f"<div class=ref>{e(d['ref'])} · {e(d['title'][:70])} · pdf page {d['page']}"
                     + (f", printed {e(str(d['printed']))}" if d["printed"] else "") + "</div>")
        col = d["ref"].rsplit("/", 1)[-1] if d["value"] is not None else ""
        if d["value"] is not None:
            parts.append(f"<div class=what>{e(d['label'] or '(row)')} → {e(col)}"
                         f"{(' (' + e(d['heads']) + ')') if d['heads'] and d['heads'] != d['value'] else ''}: recorded <span class=val>{e(d['value']) or '(blank)'}</span></div>")
        else:
            parts.append(f"<div class=what>{e(d['label'] or 'the whole ' + d['element'])}</div>")
        for i in d["history"]:
            state = "open" if i["open"] else f"settled: {e(i.get('outcome', ''))}"
            parts.append(f"<div class=why>{e(i['reason'])} <span class=cap>[{e(i['found_by'])}, raised by {e(i['by'])}; {state}]</span></div>")
        if len(d["readings"]) > 1:
            parts.append("<table>" + "".join(f"<tr><td class=cap>{e(k)}</td><td class=v>{e(v) or '(blank)'}</td></tr>" for k, v in d["readings"].items()) + "</table>")
        links = (f"<div class=cap><a href='/pdf/{e(d['slug'])}.pdf#page={d['page']}' target=_blank>open the original PDF at pdf page {d['page']}</a>"
                 f" · <a href='/page/{e(d['slug'])}/{d['page']}.png' target=_blank>the whole page as an image</a></div>") if not static else ""
        if d["band"]:
            b, c = d["band"], d["cell"]
            mark = ""
            z = [max(0, c[0] - 25), max(0, c[1] - 6), min(1000, c[2] + 25), min(1000, c[3] + 6)] if c else None
            if z:       # the box marks exactly the area shown enlarged below
                mark = (f"<div class=mark style='left:{z[0] / 10:.2f}%;width:{(z[2] - z[0]) / 10:.2f}%;"
                        f"top:{(z[1] - b[1]) / (b[3] - b[1]) * 100:.1f}%;height:{(z[3] - z[1]) / (b[3] - b[1]) * 100:.1f}%'></div>")
            parts.append(f"<div class=shot><img alt='the page around this row' src='data:image/png;base64,{_png(d['slug'], d['page'], b, 170)}'>{mark}</div>")
            if z:
                parts.append(f"<div class=zoom><img alt='the area in the red box, enlarged' src='data:image/png;base64,{_png(d['slug'], d['page'], z, 500)}'></div>")
            parts.append(links)
            parts.append(f"<div class=cap>placed by {e(d['how'])}; the red box is the area shown enlarged, around where the tool thinks the value is (not proof)</div>")
        else:
            parts.append(f"<div class=shot><img alt='the whole page' src='data:image/png;base64,{_png(d['slug'], d['page'], [0, 0, 1000, 1000], 110)}'></div>"
                         f"<div class=cap>the cell could not be placed on the page, so the whole page is shown</div>" + links)
        # question 1: what is printed
        parts.append("<div class=q><b>1. What is printed?</b> ")
        if d["open"]:
            if static:
                parts.append(f"<span class=cap>open. <code>dig-a confirm {e(d['ref'])} --seen \"…\"</code> or <code>dig-a fix …</code></span>")
            else:
                parts.append("<span class=acts data-q=print><button data-act=printed_ok>As recorded</button>"
                             + ("<span>or it is printed as</span><input aria-label='printed value'><button data-act=printed_is>Save</button>" if d["value"] is not None else "")
                             + "</span>")
        else:
            last = d["history"][-1] if d["history"] else None
            parts.append(f"<span class=done>settled</span> <span class=cap>{e(last.get('outcome', '')) if last else ''}</span>")
        parts.append("</div>")
        # question 2: what to do about it
        if sug:
            parts.append(f"<div class=dec><b>2. Suggestion for whoever uses this figure:</b> {e(sug['text'])}"
                         + (f" <b>Suggested value:</b> <span class=val>{e(sug['value'])}</span>" if sug.get("value") else "")
                         + f" <span class=cap>— {e(sug['by'])}; {e(sug['status'])}</span>")
            if sug["status"] == "not reviewed" and not static:
                parts.append("<div class=acts data-q=use><button data-act=accept>Agree</button><button data-act=reject>Disagree: no suggested value</button></div>")
            parts.append("</div>")
        parts.append("</section>")
    if not items:
        parts.append("<p>Nothing is waiting for a person.</p>")
    return "".join(parts) + ("" if static else f"<script>{JS}</script>") + "</main></html>"


def settle(body: dict, by: str) -> str:
    """One answer to one question. What is printed: printed_ok, printed_is. The suggestion: accept, reject."""
    from .cli import _evidence
    ref = lib.Ref.parse(body["ref"])
    el = Element(ref)
    st = el.state()
    opened = [i for i in st["issues"].values() if i["open"] and i.get("row") == ref.row and i.get("col") == ref.col]
    act = body["action"]
    if act == "printed_ok":
        for i in opened:
            el.resolve(i["id"], "as printed", by, seen="looked at the crop on the review page")
        return "recorded: printed as recorded"
    if act == "printed_is":
        ev = el.correct(ref.row, ref.col, body["value"], by, "set by a person on the review page", body["value"],
                        _evidence(el, st, ref.row, ref.col, None), st["rows"][ref.row][ref.col])
        return f"corrected: '{ev['before']}' → '{body['value']}'"
    if act in ("accept", "reject"):
        el.review_suggestion(ref.row, ref.col, "accepted" if act == "accept" else "rejected", by)
        return "suggestion accepted" if act == "accept" else "suggestion rejected"
    raise lib.FolioError("unknown action")


def serve(slugs, by: str, port: int, everything=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, kind):
            data = body.encode()
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            import re as _re
            m = _re.fullmatch(r"/pdf/([\w.-]+)\.pdf", self.path.split("#")[0])
            n = _re.fullmatch(r"/page/([\w.-]+)/(\d+)\.png", self.path)
            q = _re.fullmatch(r"/\?book=([\w.-]+)", self.path)
            if self.path == "/" or (q and q.group(1) in slugs):
                self._send(200, page([q.group(1)] if q else slugs, everything=everything), "text/html; charset=utf-8")
            elif m and m.group(1) in slugs:              # the source file itself, so the browser's viewer opens it at the page
                data = lib.blob(m.group(1)).read_bytes()
                self.send_response(200)
                self.send_header("content-type", "application/pdf")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif n and n.group(1) in slugs:
                png = pdf.render(lib.blob(n.group(1)), int(n.group(2)), lib.cache_dir(n.group(1)) / f"review_full_p{int(n.group(2)):04d}.png", 150)
                data = png.read_bytes()
                self.send_response(200)
                self.send_header("content-type", "image/png")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                self._send(200, json.dumps({"ok": True, "message": settle(body, by)}), "application/json")
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "message": f"not done: {e}"}), "application/json")
    print(f"review page for {by}: http://127.0.0.1:{port}/   (Ctrl-C to stop; only this computer can reach it)", flush=True)
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
