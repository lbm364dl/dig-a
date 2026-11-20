"""Reading a table in bands (R115, R112): the same reader on strips of N printed lines with some lines of overlap, stitched by
the lines' labels and figures into one reading. A reading of a whole page slips lines far more often than one of a small region
(survey of 2026-11-20: whole page 6.7% of readings, half 2.3%, band 1.0%), so a slipped table is read again in smaller parts
rather than typed.

`cut` finds the printed lines of the region on the rough layer and cuts strips; `read` asks the reader for each strip, told the
table's columns (the heads are printed above the strip, not in it); `stitch` joins the strips where their overlapping lines agree.
Nothing is written here: `dig-a reread REF --bands N` keeps the result as one reading of the element.
"""
from __future__ import annotations

import difflib
import re

from . import lib, pdf, readers
from .element import _norm, label_of, table

HEAD_MAX = 0.35      # the head is looked for in the top part of the region only
_YEAR = re.compile(r"^(1[6-9]\d\d|20\d\d)([-–/]\d{1,4})?$")


def head_box(slug: str, page: int, box) -> list[float] | None:
    """The table's column heads: the region's top down to its first line of figures (a line with two figures or more that are
    not years, as the rough layer reads it), looked for in its top third. None when no such line is found there."""
    words = pdf.page_words(slug, page) or []
    x0, y0, x1, y1 = box or (0, 0, 1000, 1000)
    inside = [w for w in words if x0 <= (w["box"][0] + w["box"][2]) / 2 <= x1 and y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1]
    if not inside:
        return None
    rows: dict = {}
    for w in inside:
        rows.setdefault(round(w["y"] / 4), []).append(w)
    limit = y0 + HEAD_MAX * (y1 - y0)
    for key in sorted(rows):
        ws = rows[key]
        top = min(w["box"][1] for w in ws)
        if top > limit:
            return None
        figs = [w for w in ws if re.fullmatch(r"[\d.,' ]*\d[\d.,' ]*", w["text"].strip()) and not _YEAR.match(w["text"].strip())
                and len(re.sub(r"\D", "", w["text"])) >= 1]
        if len(figs) >= 2:
            return [x0, y0, x1, top - 1] if top - 1 - y0 > 4 else None
    return None


def lines_in(slug: str, page: int, box) -> list[float]:
    """The heights (permille of the page, as printed: no tilt taken out) of the printed lines of a region, from the rough layer."""
    words = pdf.page_words(slug, page) or []
    x0, y0, x1, y1 = box or (0, 0, 1000, 1000)
    # `y` has the scan's tilt taken out, so the pieces of one printed line share it; heights are given back at the page's middle
    sk = pdf.rough_tilt(slug, page)
    ys = sorted(w["y"] + sk * 500 for w in words
                if x0 <= (w["box"][0] + w["box"][2]) / 2 <= x1 and y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1)
    def group(tol):
        out, cur = [], []
        for y in ys:
            if cur and y - cur[0] > tol:
                out.append(sum(cur) / len(cur))
                cur = []
            cur.append(y)
        if cur:
            out.append(sum(cur) / len(cur))
        return out
    first = group(2.5)
    if len(first) < 3:
        return first
    gaps = sorted(b - a for a, b in zip(first, first[1:]))
    return group(max(2.5, 0.5 * gaps[len(gaps) // 2]))     # pieces of one line a little apart (two OCR engines, a tilt) are one line


def cut(slug: str, page: int, box, n: int = 12, overlap: int = 2, head: float | None = None) -> list[list[float]]:
    """Strips of `n` printed lines, each overlapping the next by `overlap` lines, over the region `box` (the whole page when
    None). The first strip starts at the region's top (with the heads); the last ends at its bottom. A strip's edges lie half
    a line beyond its first and last line, so a line cut at an edge is read whole in the next strip."""
    if n < 3 or overlap < 0 or overlap >= n:
        raise lib.FolioError("bands: give at least 3 lines a band and an overlap smaller than that (e.g. --bands 12 --overlap 2)")
    box = list(box or (0, 0, 1000, 1000))
    ys = lines_in(slug, page, box)
    if len(ys) < 2:
        raise lib.FolioError(f"bands: the rough layer finds no printed lines in {box} (dig-a ocr the page first, or give --box)")
    gaps = sorted(b - a for a, b in zip(ys, ys[1:]))
    pitch = gaps[len(gaps) // 2]
    if len(ys) <= n:
        return [box]
    tilt = abs(pdf.rough_tilt(slug, page)) * max(abs(box[0] - 500), abs(box[2] - 500))     # a tilted line rises across the strip
    out, i = [], 0
    while i < len(ys):
        j = min(i + n, len(ys))
        top = box[1] if i == 0 else ys[i] - 0.6 * pitch - tilt
        bot = box[3] if j == len(ys) else ys[j - 1] + 0.6 * pitch + tilt
        out.append([box[0], max(box[1], top), box[2], min(box[3], bot)])
        if j == len(ys):
            break
        i = j - overlap
        if len(ys) - i <= overlap + 1:          # what is left is the overlap alone: the strip before already holds it
            break
    if out[-1][3] < box[3]:
        out[-1][3] = box[3]
    return out


def _hint(columns: list[str], k: int, of: int, first: bool, extra: str | None, head: bool = False) -> str:
    cols = " | ".join(columns)
    said = (f"This image is strip {k} of {of} cut across one table, top to bottom. "
            + ("The table's column headings are at its top. " if first else
               "At the top, above a thin white gap, the table's column headings are repeated so that you know the columns: never "
               "return heading lines as rows. Below the gap are the table's lines of this strip. " if head else
               "The column headings are printed above this strip and are not in the image. ")
            + f"The table has {len(columns)} columns, left to right: {cols}. Return exactly these columns, in this order, as "
              "\"columns\", and one row per printed line of the strip, every line the strip shows, also a line cut at the top or "
              "bottom edge if its figures can be read. A figure belongs to the line it is printed on: keep each figure on the "
              "line of its own label, and leave a cell empty where its line prints nothing in that column.")
    return said + ("\n" + extra if extra else "")


def _sig(cols: list[dict], cells: dict) -> tuple[str, tuple]:
    lab = _norm(label_of(cols, cells))
    figs = tuple(re.sub(r"\D", "", cells.get(c["id"]) or "") for c in cols[1:])
    return lab, figs


def _labels_alike(la: str, lb: str) -> bool:
    # labels as two strips read them differ in a letter or two ('Fil$ de coton', 'colisant'): alike from 0.8
    return bool(la and lb and difflib.SequenceMatcher(None, la, lb).ratio() >= 0.8)


def _same(a, b) -> float:
    """How alike two lines of two strips are, 0 to 1: by their figures where both have some (a strip's edge line can carry the
    label of its neighbour, never its figures), else by the label."""
    (la, fa), (lb, fb) = a, b
    both = [(x, y) for x, y in zip(fa, fb) if x and y]
    if both:
        return sum(x == y for x, y in both) / len(both)
    if any(fa) or any(fb):
        return 0.0
    return 1.0 if _labels_alike(la, lb) else (0.5 if not (la or lb) else 0.0)


def page_judge(slug: str, page: int, box, cols: list[dict]):
    """Which of two versions of a line the page bears out: the one whose figures are printed on its label's line (the rough
    layer's words). Returns judge(cells_a, cells_b) -> 'a', 'b' or None (the page does not tell)."""
    from . import slips
    words = slips._within(pdf.page_words(slug, page) or [], box)
    if not words:
        return None
    pitch = slips._pitch(words)

    def off(cells):
        label = label_of(cols, cells)
        key = slips._letters(" ".join(label.split()[:3]))[:12]
        if len(key) < 4:
            return None
        ly = [w["y"] for w in words if slips._letters(w["text"])[:4] == key[:4]]
        fy = []
        for c in cols[1:]:
            d = re.sub(r"\D", "", cells.get(c["id"]) or "")
            if len(d) >= 2:
                ps = pdf._value_places(words, d)
                if len(ps) == 1:
                    fy.append(ps[0]["y"])
        if not ly or not fy:
            return None
        return min(sorted(abs(f - y) for f in fy)[len(fy) // 2] for y in ly)

    def judge(a, b):
        oa, ob = off(a), off(b)
        if oa is None or ob is None or abs(oa - ob) < pitch / 3:
            return None
        return "a" if oa < ob else "b"
    return judge


def stitch(strips: list[tuple[list[dict], list[dict]]], overlap: int, judge=None) -> tuple[list[dict], list[dict], list[dict]]:
    """Join strips read one after another into one table: the columns of the first strip; each next strip's columns by position
    (a strip that gives another number of columns is set aside); its first lines matched to the last lines so far where the
    shared lines agree (figures first, labels where a line has none), a fragment of a line at the strip's top edge (no figure)
    passed over. Of a shared line, the version farther from its strip's edge is kept, the earlier one where the two give it
    different labels. Returns (columns, rows, seams): per strip, the lines it shared, how alike, and the label conflicts."""
    cols0, rows0 = strips[0]
    ids = [c["id"] for c in cols0]
    # `edge`: how many lines from a cut the line was read (the region's own top and bottom are no cut)
    acc = [{"cells": dict(r["cells"]), "edge": len(rows0) - i} for i, r in enumerate(rows0)]
    seams = []
    for k, (cols, rows) in enumerate(strips[1:], start=2):
        if len(cols) != len(cols0):
            seams.append({"strip": k, "skipped": f"{len(cols)} columns, not {len(cols0)}"})
            continue
        last = k == len(strips)
        mapped = [{"cells": {ids[i]: r["cells"].get(c["id"], "") for i, c in enumerate(cols)},
                   "edge": i + 1 if last else min(i + 1, len(rows) - i)} for i, r in enumerate(rows)]
        a = [_sig(cols0, r["cells"]) for r in acc]
        b = [_sig(cols0, r["cells"]) for r in mapped]
        best = (0.0, 0, 0)
        for s in range(0, 3):
            if s > len(b) or (s and any(b[s - 1][1])):
                break               # only lines without figures (a cut fragment) are passed over
            for t in range(1, min(len(a), len(b) - s, 2 * overlap + 6) + 1):
                sims = [_same(x, y) for x, y in zip(a[-t:], b[s:s + t])]
                score = sum(sims) - 1.2 * sum(v < 0.5 for v in sims)
                if score > best[0] + 1e-9:
                    best = (score, t, s)
        score, t, s = best
        conflicts = 0
        if t:
            shared_rows = []
            for x, y in zip(acc[len(acc) - t:], mapped[s:s + t]):
                (lx, fx), (ly, fy) = _sig(cols0, x["cells"]), _sig(cols0, y["cells"])
                if any(fx) != any(fy):          # a line cut at the edge lost its figures in one strip: the other's
                    shared_rows.append(x if any(fx) else y)
                elif lx and ly and not _labels_alike(lx, ly):
                    conflicts += 1
                    # the page says which version has its figures on its label's line; else the earlier strip's
                    shared_rows.append(y if judge and judge(x["cells"], y["cells"]) == "b" else x)
                else:
                    shared_rows.append(x if x["edge"] >= y["edge"] else y)
            acc = acc[:len(acc) - t] + shared_rows + mapped[s + t:]
        else:
            acc += mapped
        seams.append({"strip": k, "shared": t, "skipped_top": s, "expected": overlap, "alike": round(score, 2), "label_conflicts": conflicts})
    out = [{"id": f"r{i + 1:03d}", "cells": r["cells"]} for i, r in enumerate(acc)]
    return cols0, out, seams


def read(reader: str, slug: str, page: int, box, columns: list[str] | None, n: int = 12, overlap: int = 2,
         hint: str | None = None, keep: list | None = None) -> tuple[list[dict], list[dict], dict, str | None]:
    """Read a table region in strips with one reader and stitch them. `columns` are the table's column names (its current
    columns, so every strip answers in the same shape); None lets the first strip name them. Returns as readers.read."""
    boxes = cut(slug, page, box, n, overlap)
    ys = lines_in(slug, page, box)
    gaps = sorted(b - a for a, b in zip(ys, ys[1:]))
    pitch = gaps[len(gaps) // 2] if gaps else 10.0
    strips, methods, notes, where = [], [], [], []
    names = columns
    last = None

    # R116: each strip but the first is read with the table's column heads stacked above it
    head = head_box(slug, page, box)

    def ask(k, b):
        nonlocal names, last
        h = _hint(names, k, len(boxes), k == 1, hint, bool(head and k > 1)) if names else hint
        try:
            cols, rows, method, note = readers.read(reader, slug, page, "table", b, h, head=head if k > 1 else None)
        except lib.FolioError as e:
            methods.append({"box": b, "failed": str(e)[:200]})
            return None
        if names is None:
            names = [c["name"] for c in cols]
        methods.append({"box": b, "rows": len(rows), "columns": len(cols), "usage": method.get("usage"), "dpi": method.get("dpi")})
        if note:
            notes.append(f"strip {k}: {note}")
        last = method
        return cols, rows

    for k, b in enumerate(boxes, start=1):
        got = ask(k, b)
        if got:
            strips.append(got)
            where.append((k, b))
    if not strips:
        raise lib.FolioError("bands: no strip could be read: " + "; ".join(m.get("failed", "") for m in methods))
    judge = page_judge(slug, page, box, strips[0][0])
    cols0, rows, seams = stitch(strips, overlap, judge)
    # a strip whose shared lines carry other labels than the strip before gives them has slipped at its top edge (the label of a
    # line cut there, its figures not): it is asked once more with a line more above, and the answer that agrees is kept
    for s in seams:
        if s.get("label_conflicts") and s["label_conflicts"] * 2 >= max(1, s["shared"]):
            i = s["strip"] - 1
            k, b = where[i]
            b2 = [b[0], max(0.0, b[1] - pitch), b[2], b[3]]
            got = ask(k, b2)
            if not got:
                continue
            trial = strips[:i] + [got] + strips[i + 1:]
            _c, _r, seams2 = stitch(trial, overlap, judge)
            s2 = next((x for x in seams2 if x["strip"] == s["strip"]), {})
            s["retried"] = {"box": b2, "label_conflicts": s2.get("label_conflicts")}
            if (s2.get("label_conflicts") or 0) < s["label_conflicts"]:
                strips, where[i] = trial, (k, b2)
                s["retried"]["kept"] = True
    cols0, rows, seams2 = stitch(strips, overlap, judge)
    for s, s2 in zip(seams, seams2):
        if s.get("retried"):
            s2["retried"] = s["retried"]
    seams = seams2
    if keep is not None:
        keep.extend(strips)
    cols = cols0
    if columns and len(columns) == len(cols0):      # the table's own column names, so the reading pairs with it column by column
        cols, _ = table(columns, [])
        rows = [{"id": r["id"], "cells": {cols[i]["id"]: r["cells"].get(c0["id"], "") for i, c0 in enumerate(cols0)}} for r in rows]
    use = {"input_tokens": sum((m.get("usage") or {}).get("input_tokens", 0) for m in methods),
           "output_tokens": sum((m.get("usage") or {}).get("output_tokens", 0) for m in methods)}
    method = {k: v for k, v in last.items() if k not in ("usage", "dpi")}
    method.update(usage=use, bands={"lines": n, "overlap": overlap, "strips": methods, "seams": seams, "head": head},
                  how=f"read in {len(boxes)} strips of {n} printed lines, {overlap} shared, stitched by the shared lines (dig-a reread --bands)")
    return cols, rows, method, "; ".join(notes) or None
