"""Witnesses: what other, independent machine readings of a page say where a part stands (a tool, not a source of truth).

A page usually has several readings nobody chose as its text: the text embedded in the PDF, and the words of each OCR engine. Each
reads the print by itself and slips in its own way. Laid beside a part of the page (a block of its text, a cell of a table), they
show where to look: a figure the part has that a witness reads otherwise, or a figure a witness reads there that the part lacks.

Nothing here decides anything. A difference is a place to look at the print, never a correction and never a refusal; agreement is
not proof either (two machines can share a slip). The agent looks and judges.

The comparison is made where each unit of the part is printed (its own box: a block's lines as placed, a cell as pinned), so nothing
about the page's layout is assumed: no columns, no bands. A unit with no place on the scan is said to be not compared.
"""
from __future__ import annotations

import collections
import re

from . import lib, pin, words
from .element import Element

# a figure: groups of three digits after a separator belong to it ('1,367', '1 367 000'); any other space ends it ('1897 6' is two)
_NUM = re.compile(r"\d{1,3}(?:[.,'\u00a0\u202f ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")


def figures(text: str) -> list[str]:
    """The figures a piece of text holds, each as its digits (separators and spaces between digits dropped): '1,367' and '1 367' are 1367."""
    return [re.sub(r"\D", "", m) for m in _NUM.findall(str(text or ""))]


def witnesses(slug: str, page: int) -> dict[str, list[dict]]:
    """{name: [{text, box}]} for every independent reading of the page's words there is: each OCR engine by itself, and the PDF's own
    text layer when the book has one it trusts. Empty when the page has none."""
    out: dict = {}
    for eng in words.ENGINES:
        toks = words.tokens(slug, page, [eng])
        if toks:
            out[f"OCR ({eng})"] = [{"text": t["text"], "box": t["box"]} for t in toks]
    src = lib.source(slug)
    if src.get("text_layer") and src.get("rough_layer") != "ocr":
        try:
            import pymupdf
            from . import pdf
            with pymupdf.open(lib.blob(slug)) as doc:
                pg = pdf._page(doc, page)
                r = pg.rect
                ws = [{"text": w, "box": [(x0 - r.x0) / r.width * 1000, (y0 - r.y0) / r.height * 1000,
                                           (x1 - r.x0) / r.width * 1000, (y1 - r.y0) / r.height * 1000]}
                      for x0, y0, x1, y1, w, *_ in pg.get_text("words")]
            if ws:
                out["PDF text layer"] = _registered(ws, [t for v in out.values() for t in v])
        except Exception:          # noqa: BLE001  (no text layer to read: one witness fewer)
            pass
    return out


def _registered(ws: list[dict], ref: list[dict]) -> list[dict]:
    """A text layer is laid over the scan by whoever made the PDF, often a little off. Where the OCR's words (found on the scan itself)
    are there, the layer is put in register with them: the words both spell alike, once each, give the shift and stretch along and down
    the page (a straight-line fit, the far-off pairs left out). With too few such words it is left as it is."""
    def once(ts):
        c = collections.Counter(t["text"] for t in ts)
        return {t["text"]: t["box"] for t in ts if c[t["text"]] == 1 and len(t["text"]) >= 4}
    a, b = once(ws), once(ref)
    both = [(a[k], b[k]) for k in a if k in b]
    if len(both) < 8:
        return ws
    import numpy as np

    def fit(i):
        x = np.array([(p[i] + p[i + 2]) / 2 for p, _ in both])
        y = np.array([(q[i] + q[i + 2]) / 2 for _, q in both])
        k, c = np.polyfit(x, y, 1)
        r = np.abs(k * x + c - y)
        keep = r <= max(3.0, 2.5 * float(np.median(r)))
        if keep.sum() >= 6:
            k, c = np.polyfit(x[keep], y[keep], 1)
        return float(k), float(c)
    (kx, cx), (ky, cy) = fit(0), fit(1)
    if not (0.8 < kx < 1.25 and 0.8 < ky < 1.25):
        return ws
    return [{"text": t["text"], "box": [kx * t["box"][0] + cx, ky * t["box"][1] + cy, kx * t["box"][2] + cx, ky * t["box"][3] + cy]} for t in ws]


def _units(el: Element, st: dict) -> list[dict]:
    """The part's units with their place: [{row, col, text, boxes}] (a text's blocks by their printed lines; a table's cells)."""
    out = []
    if st["kind"] == "text" or (st["kind"] == "table" and len(st["columns"]) == 1):
        from . import lines
        v = lines.view(el, st)
        col = st["columns"][-1]["id"] if st["columns"] else "text"
        for rid, cells in st["rows"].items():
            text = str(cells.get(col) or "")
            if text.strip() in ("", "▦"):
                continue
            ls = [L["box"] for L in (v.get("lines") or {}).get(rid) or [] if L.get("box")]
            b = ((v.get("blocks") or {}).get(rid) or {}).get("box")
            out.append({"row": rid, "col": col, "text": text, "boxes": ls or ([b] if b else [])})
        return out
    side = pin.load(el, st) or {}
    boxed = {(c["row"], c["col"]): c["box"] for c in side.get("cells") or [] if c.get("box") and not side.get("stale")}
    for (r, c), h in pin.agent_boxes(el, st).items():
        boxed[(r, c)] = h["box"]
    for rid, cells in st["rows"].items():
        for cid, v in cells.items():
            if str(v or "").strip():
                b = boxed.get((rid, cid))
                out.append({"row": rid, "col": cid, "text": str(v), "boxes": [b] if b else []})
    return out


def compare(el: Element, st: dict | None = None) -> dict:
    """{"witnesses": [names], "units": n, "not_compared": n, "differences": [{row, col, text, witness, lacks: [figures the witness does
    not read there], extra: [figures it reads there that the part lacks], reads: what it reads there}]}."""
    st = st or el.state()
    W = witnesses(el.ref.slug, el.ref.page)
    units = _units(el, st)
    diffs, skipped = [], 0
    per: dict = {name: [] for name in W}                # witness -> [(unit, mine, theirs, reads)]
    for u in units:
        if not u["boxes"]:
            skipped += 1
            continue
        mine = collections.Counter(figures(u["text"]))
        for name, toks in W.items():
            inside = [t for t in toks if any(b[0] - 2 <= (t["box"][0] + t["box"][2]) / 2 <= b[2] + 2 and
                                             b[1] - 2 <= (t["box"][1] + t["box"][3]) / 2 <= b[3] + 2 for b in u["boxes"])]
            hh = sorted(t["box"][3] - t["box"][1] for t in inside)
            reads = " ".join(t["text"] for ln in pin.group_lines(inside, 0.0, hh[len(hh) // 2] if hh else 4.0)
                             for t in sorted(ln["toks"], key=lambda t: t["box"][0]))
            per[name].append((u, mine, collections.Counter(figures(reads)), reads))
    # A witness's words are not always laid exactly where they are printed (a text layer a line off). A figure it reads in the part,
    # only in the unit beside, is the same figure displaced, not another reading. So what counts is what differs over the whole part;
    # each such figure is then shown at the unit where it shows.
    for name, rows_ in per.items():
        all_mine, all_theirs = collections.Counter(), collections.Counter()
        for _, m, t, _ in rows_:
            all_mine.update(m)
            all_theirs.update(t)
        lack_left, extra_left = all_mine - all_theirs, all_theirs - all_mine
        for u, m, t, reads in rows_:
            lacks, extra = [], []
            for f in sorted((m - t).elements()):
                if lack_left[f] > 0:
                    lack_left[f] -= 1
                    lacks.append(f)
            for f in sorted((t - m).elements()):
                if extra_left[f] > 0:
                    extra_left[f] -= 1
                    extra.append(f)
            if lacks or extra:
                diffs.append({"row": u["row"], "col": u["col"], "text": u["text"], "witness": name, "lacks": lacks, "extra": extra, "reads": reads})
    return {"witnesses": list(W), "units": len(units), "not_compared": skipped, "differences": diffs}


def held_only_by(el: Element, st: dict | None = None) -> list[tuple[str, str]]:
    """[(row, figure)] for the figures this part holds that no other part of the page in use holds: what would be held nowhere if this
    part went out of use. A fact for whoever retires a part to look at, not a refusal (a figure can be a misreading; a part can be a
    true duplicate whose twin reads a figure otherwise)."""
    from .element import all_elements
    st = st or el.state()
    others = collections.Counter()
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if ost.get("retired") or not ost.get("base"):
            continue
        try:
            from . import items as _I
            if _I.rough_layer(o, ost):
                continue
        except Exception:          # noqa: BLE001
            pass
        for cells in ost["rows"].values():
            for v in cells.values():
                others.update(figures(v))
    out = []
    for rid, cells in st["rows"].items():
        for v in cells.values():
            for f in figures(v):
                if others[f] > 0:
                    others[f] -= 1
                else:
                    out.append((rid, f))
    return out


def _others(el: Element):
    from .element import all_elements
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if ost.get("retired") or not ost.get("base"):
            continue
        try:
            from . import items as _I
            if _I.rough_layer(o, ost) or _I.working(o, ost):
                continue
        except Exception:          # noqa: BLE001
            pass
        yield o, ost


def would_lose(el: Element, st: dict | None = None) -> dict:
    """What the page's record would no longer hold if this part went out of use (R78): {rows, hand_boxes, forms: [the printed forms
    of words (as typed, with their hyphens, dashes and leaders) no other part of the page in use writes so], figures: held_only_by}.
    A fact for whoever retires a part, never a refusal: a part read line by line keeps the print's lines and their boxes, which a
    reading that joins the lines into paragraphs does not."""
    st = st or el.state()
    mine = [(rid, str(v)) for rid, cells in st["rows"].items() for v in cells.values() if str(v or "").strip() not in ("", "▦")]
    others = collections.Counter()
    for o, ost in _others(el):
        for cells in ost["rows"].values():
            for v in cells.values():
                others.update(str(v or "").split())
    forms = []
    for rid, v in mine:
        for w in v.split():
            if others[w] > 0:
                others[w] -= 1
            else:
                forms.append(w)
    try:
        hand = len(pin.agent_boxes(el, st))
    except Exception:          # noqa: BLE001
        hand = 0
    try:
        figs = held_only_by(el, st)
    except Exception:          # noqa: BLE001
        figs = []
    return {"rows": len({r for r, _ in mine}), "hand_boxes": hand, "forms": forms, "figures": figs}


def lose_said(el: Element, got: dict | None = None) -> str:
    """would_lose in words, for a list item or the retire command."""
    got = would_lose(el) if got is None else got
    bits = [f"{got['rows']} rows as printed"]
    if got["hand_boxes"]:
        bits.append(f"{got['hand_boxes']} boxes drawn by hand")
    if got["forms"]:
        bits.append(f"{len(got['forms'])} printed forms no other part writes so (" + ", ".join(repr(f) for f in got["forms"][:8])
                    + (" …" if len(got["forms"]) > 8 else "") + ")")
    if got["figures"]:
        bits.append(f"{len(got['figures'])} figures no other part holds")
    return "; ".join(bits)
