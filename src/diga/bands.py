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
import sys

from . import checks, lib, pdf, readers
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
        raise lib.DigaError("bands: give at least 3 lines a band and an overlap smaller than that (e.g. --bands 12 --overlap 2)")
    box = list(box or (0, 0, 1000, 1000))
    ys = lines_in(slug, page, box)
    if len(ys) < 2:
        raise lib.DigaError(f"bands: the rough layer finds no printed lines in {box} (dig-a ocr the page first, or give --box)")
    gaps = sorted(b - a for a, b in zip(ys, ys[1:]))
    pitch = gaps[len(gaps) // 2]
    if len(ys) <= n:
        return [box]
    tilt = _tilt(slug, page, box)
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


def _tilt(slug: str, page: int, box) -> float:
    return abs(pdf.rough_tilt(slug, page)) * max(abs(box[0] - 500), abs(box[2] - 500))     # a tilted line rises across the strip


ANSWER_CAP = 16000       # the longest answer asked of the model for one strip (readers._ask's default)
ANSWER_FLOOR = 4000      # the least: a strip of a few short lines still has room for indented JSON and a note


def answer_tokens(slug: str, page: int, box, ncols: int | None) -> int:
    """About how many tokens the answer for this strip takes: every cell of every printed line as indented JSON (a few tokens each)
    and the characters printed in the strip (the rough layer's words). An estimate, to size the answer and to split a strip before
    asking when one answer could not hold it."""
    ws = [w for w in (pdf.page_words(slug, page) or [])
          if box[0] <= (w["box"][0] + w["box"][2]) / 2 <= box[2] and box[1] <= (w["box"][1] + w["box"][3]) / 2 <= box[3]]
    nlines = len(lines_in(slug, page, box))
    if not ncols:          # not known yet (the first strip names the columns): the most words on one line
        per: dict = {}
        for w in ws:
            k = round(w.get("y", w["box"][1]) / 4)
            per[k] = per.get(k, 0) + 1
        ncols = max(per.values(), default=1)
    chars = sum(len(w.get("text") or "") for w in ws)
    return int(nlines * ncols * 6 + chars / 2.5 + 200)


def answer_budget(est: int) -> int:
    """The answer's length limit for a strip whose answer is about `est` tokens: four times that (125 band strips read on Indisch
    used at most 3.4 times the estimate), so a full answer fits and a model
    that runs on (a line of leader dots written out without end, Indisch p361: 16000 tokens twice, 454 s) stops early."""
    return max(ANSWER_FLOOR, min(ANSWER_CAP, 4 * est))


COMPACT = "Answer in compact JSON: no indentation and no line breaks inside the JSON, one line for each row."


def halves(slug: str, page: int, box, overlap: int, pitch: float) -> tuple[list[float], list[float]] | None:
    """The strip `box` cut in two strips of its printed lines that share `overlap` lines, as `cut` cuts (the first keeps the top
    edge, the second the bottom); None when it holds too few lines to cut (each half must have a line the other has not)."""
    ys = lines_in(slug, page, box)
    if len(ys) < overlap + 3:
        return None
    j = (len(ys) + overlap + 1) // 2
    tilt = _tilt(slug, page, box)
    a = [box[0], box[1], box[2], min(box[3], ys[j - 1] + 0.6 * pitch + tilt)]
    b = [box[0], max(box[1], ys[j - overlap] - 0.6 * pitch - tilt), box[2], box[3]]
    return a, b


_STRIP_ONLY_METHOD_KEYS = frozenset({
    "usage", "dpi", "box",
    "confidence", "verified_by", "disagreements", "n_disagreements",
    "roles", "head_texts", "boxes_reliable", "timings",
})


def _hint(columns: list[str], k: int, of: int, first: bool, extra: str | None, head: bool = False,
          json_schema: bool = True) -> str:
    cols = " | ".join(columns)
    said = (f"This image is strip {k} of {of} cut across one table, top to bottom. "
            + ("The table's column headings are at its top. " if first else
               "At the top, above a thin white gap, the table's column headings are repeated so that you know the columns: never "
               "return heading lines as rows. Below the gap are the table's lines of this strip. " if head else
               "The column headings are printed above this strip and are not in the image. ")
            + f"The table has {len(columns)} columns, left to right: {cols}. Return exactly these columns, in this order, "
            + ('as "columns", ' if json_schema else "")
            + "and one row per printed line of the strip, every line the strip shows, also a line cut at the top or "
              "bottom edge if its figures can be read. A figure belongs to the line it is printed on: keep each figure on the "
              "line of its own label, and leave a cell empty where its line prints nothing in that column.")
    return said + ("\n" + extra if extra else "")


def own_labels(cols: list[dict], rows: list[dict]) -> list[str]:
    """Each line's own label, as compared between strips: its label cells less those that say the same on every line that fills
    them (a group's name printed once against a brace, which a strip may write before each of its lines; a unit, 'Idem'), less a
    prefix all the lines share (a group's name written into the label cell itself); accents, keys and punctuation out
    (element._norm). Judge 20261123T112350-judge-c3da: whole joined labels called different lines alike ('2a Mancha y
    Extremadura Albacete' / '… Caceres'), and a suffix rule called Wheat and Buckwheat alike."""
    per = []
    for r in rows:
        cells = r["cells"]
        parts = []
        for i, c in enumerate(cols):
            v = (cells.get(c["id"]) or "").strip()
            if i == 0 or (v and checks.number(v) is None and v != "-"):
                if _norm(v):
                    parts.append((i, _norm(v)))
            elif v:
                break
        per.append(parts)
    # a cell that says what the line above says, on most lines that fill it, is a group's or a unit's, not the line's own
    said: dict = {}
    for k, parts in enumerate(per):
        prev = dict(per[k - 1]) if k else {}
        for i, v in parts:
            n, rep = said.get(i, (0, 0))
            said[i] = (n + 1, rep + (prev.get(i) == v))
    same = {i for i, (n, rep) in said.items() if n >= 2 and rep * 2 >= n - 1 and rep}
    out = []
    for parts in per:
        own = [v for i, v in parts if i not in same]
        out.append("".join(own) if own else "".join(v for _i, v in parts))
    full = [x for x in out if x]
    if len(full) >= 3:
        pre = full[0]
        for x in full[1:]:
            while pre and not x.startswith(pre):
                pre = pre[:-1]
        if len(pre) >= 4 and all(len(x) - len(pre) >= 3 for x in full):
            out = [x[len(pre):] if x else x for x in out]
    return out


def _sigs(cols: list[dict], rows: list[dict]) -> list[tuple[str, tuple]]:
    labs = own_labels(cols, rows)
    return [(lab, tuple(re.sub(r"\D", "", r["cells"].get(c["id"]) or "") for c in cols[1:])) for lab, r in zip(labs, rows)]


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


def seam_slips(cols: list[dict], above: list[dict], below: list[dict], overlap: int = 2) -> int:
    """R116: the shared lines of two strips where one strip slipped: a line both strips name alike whose figures one strip gives
    to another of the shared lines (iia-1938-39 pdf 236, a curved page: strip 3 gave Coton the figures strip 2 gave Ricin, and so
    on down). How many such lines; 0 when the shared lines go together the same way in both. Only for a reader whose labels can
    be trusted to pair lines."""
    def figs(r):
        return {c["id"]: re.sub(r"\D", "", r["cells"].get(c["id"]) or "") for c in cols[1:] if re.search(r"\d", r["cells"].get(c["id"]) or "")}

    def alike(f1, f2):
        both = [c for c in f1 if c in f2]
        # figures that tell a line: four digits or more, not all naughts (lines of zeros are alike everywhere: IIA pdf 363)
        return bool(both) and all(f1[c] == f2[c] for c in both) and sum(len(f1[c].strip("0")) for c in both) >= 4

    # both strips' lines named in one go, so a prefix the lines share is taken off alike on both sides (Tabgencom pdf 78)
    labs = own_labels(cols, above + below)
    la, lb = labs[:len(above)], labs[len(above):]

    def held(f, lab, others, olabs):
        """The line, named alike, carries the same figures in the other strip: the seam holds for it (a total of a group of one
        line prints its line's figures: Anuario 1908 pdf 6, Baleares and TOTAL)."""
        return any(alike(f, figs(z)) and _labels_alike(lab, lz) for z, lz in zip(others, olabs))

    n = 0
    for i, (x, lx) in enumerate(zip(below, lb)):
        fx = figs(x)
        if len(lx) < 4 or not fx:
            continue
        if held(fx, lx, above, la):
            continue
        for j, (y, ly) in enumerate(zip(above, la)):
            # the same printed line sits where the overlap puts it, two lines off at most (a slip, a fragment read as a line): a
            # label printed again further off ('TOTAL' of the group above) is another line (Anuario 1923 pdf 11)
            if abs(j - (len(above) - overlap + i)) > 2:
                continue
            fy = figs(y)
            if not fy or alike(fx, fy) or not _labels_alike(lx, ly) or held(fy, ly, below, lb):
                continue
            # its figures are another line's: a line named otherwise in the other strip carries them
            if any(alike(fx, figs(z)) and not _labels_alike(lx, lz) for z, lz in zip(above, la) if z is not y) or \
                    any(alike(fy, figs(z)) and not _labels_alike(ly, lz) for z, lz in zip(below, lb) if z is not x):
                n += 1
    return n


def stitch(strips: list[tuple[list[dict], list[dict]]], overlap: int, judge=None, labels: bool = True,
           rows_from: list | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """Join strips read one after another into one table: the columns of the first strip; each next strip's columns by position
    (a strip that gives another number of columns is set aside); its first lines matched to the last lines so far where the
    shared lines agree (figures first, labels where a line has none), a fragment of a line at the strip's top edge (no figure)
    passed over. Of a shared line, the version farther from its strip's edge is kept, the earlier one where the two give it
    different labels. Returns (columns, rows, seams): per strip, the lines it shared, how alike, the label conflicts, and the
    shared lines whose figures one strip put on another line (`slips`, R116; only with `labels`: a reader whose labels pair
    lines). `rows_from`, when given, gets each row's [strip, line in the strip]."""
    cols0, rows0 = strips[0]
    ids = [c["id"] for c in cols0]
    # `edge`: how many lines from a cut the line was read (the region's own top and bottom are no cut)
    acc = [{"cells": dict(r["cells"]), "edge": len(rows0) - i, "from": [1, i]} for i, r in enumerate(rows0)]
    seams = []
    for k, (cols, rows) in enumerate(strips[1:], start=2):
        if len(cols) != len(cols0):
            seams.append({"strip": k, "skipped": f"{len(cols)} columns, not {len(cols0)}"})
            continue
        last = k == len(strips)
        mapped = [{"cells": {ids[i]: r["cells"].get(c["id"], "") for i, c in enumerate(cols)},
                   "edge": i + 1 if last else min(i + 1, len(rows) - i), "from": [k, i]} for i, r in enumerate(rows)]
        slipped = seam_slips(cols0, acc[-(overlap + 2):], mapped[:overlap + 2], overlap) if labels else 0
        ab = _sigs(cols0, acc + mapped)          # named in one go: a shared prefix comes off alike on both sides
        a, b = ab[:len(acc)], ab[len(acc):]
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
            for x, y, (lx, fx), (ly, fy) in zip(acc[len(acc) - t:], mapped[s:s + t], a[len(a) - t:], b[s:s + t]):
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
        seams.append({"strip": k, "shared": t, "skipped_top": s, "expected": overlap, "alike": round(score, 2), "label_conflicts": conflicts,
                      "slips": slipped})
    out = [{"id": f"r{i + 1:03d}", "cells": r["cells"]} for i, r in enumerate(acc)]
    if rows_from is not None:
        rows_from.extend(r["from"] for r in acc)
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
    is_vlm = reader == "vlm" or reader.startswith("vlm:")
    is_custom = readers.is_custom(reader)

    def ask(k, b, first=None, split=False, compact=False):
        """One strip asked (None when it failed). `split`: an answer that would not fit, or did not, is asked again as the strip cut
        in two (halves; each again, down to a few lines) and the parts come back as a list of (strip, box), in order. A strip too
        small to cut is asked once more for compact JSON (`compact`), as a cut-off answer always was."""
        nonlocal names, last
        first = k == 1 if first is None else first
        extra = {}
        if is_vlm:
            est = answer_tokens(slug, page, b, len(names) if names else None)
            if split and est > ANSWER_CAP // 2 and (hv := halves(slug, page, b, overlap, pitch)):
                methods.append({"box": b, "failed": f"split before asking: about {est} tokens of answer, more than one answer holds",
                                "split": list(hv)})
                return _parts(k, hv, first)
            extra = {"max_tokens": answer_budget(est), "retry_overflow": False}
        h = _hint(names, k, len(boxes), first, hint, bool(head and not first), json_schema=not is_custom) if names else hint
        if compact and not is_custom:
            h = (h + "\n" if h else "") + COMPACT
        try:
            cols, rows, method, note = readers.read(reader, slug, page, "table", b, h, head=None if first else head, **extra)
        except readers.Overflow as e:
            hv = halves(slug, page, b, overlap, pitch) if split else None
            methods.append({"box": b, "failed": f"answer cut off at {extra.get('max_tokens')} tokens"
                            + ("; asked again in two" if hv else "" if compact else "; asked again for compact JSON")
                            + f": {str(e)[:120]}", **({"split": list(hv)} if hv else {})})
            if hv:
                print(f"  strip {k}: the answer ran past {extra.get('max_tokens')} tokens; asking for it in two parts", file=sys.stderr, flush=True)
                return _parts(k, hv, first)
            if compact:
                return None
            print(f"  strip {k}: the answer ran past {extra.get('max_tokens')} tokens; asking once more for compact JSON", file=sys.stderr, flush=True)
            return ask(k, b, first, compact=True)
        except lib.DigaError as e:
            methods.append({"box": b, "failed": str(e)[:200]})
            return None
        method = method or {}
        if not cols or not rows:
            failed_m = {"box": b, "failed": "reader returned no rows",
                        "usage": method.get("usage"), "dpi": method.get("dpi")}
            if isinstance(method.get("timings"), dict):
                failed_m["timings"] = method["timings"]
            methods.append(failed_m)
            return None
        if names is None:
            names = [c["name"] for c in cols]
        # R116: the figures the strip gives in each column (by position), to count against the page's printed lines (agree.py)
        figs = [sum(1 for r in rows if re.search(r"\d", r["cells"].get(c["id"]) or "") and not re.search(r"[^\W\d_]{2}", r["cells"].get(c["id"]) or ""))
                for c in cols]
        m_entry = {"box": b, "rows": len(rows), "columns": len(cols), "usage": method.get("usage"), "dpi": method.get("dpi"),
                   "figures_at": figs}
        if isinstance(method.get("timings"), dict):
            m_entry["timings"] = method["timings"]
        methods.append(m_entry)
        if note:
            notes.append(f"strip {k}: {note}")
        last = method
        return cols, rows

    def _parts(k, hv, first):
        out = []
        for n_, hb in enumerate(hv):
            got = ask(k, hb, first and n_ == 0, split=True)
            if got is None:
                continue
            out += got if isinstance(got, list) else [(got, hb)]
        return out

    for k, b in enumerate(boxes, start=1):
        got = ask(k, b, split=True)
        if isinstance(got, list):             # asked in parts: each part is a strip of its own, in order
            for g, hb in got:
                strips.append(g)
                where.append((k, hb))
        elif got:
            strips.append(got)
            where.append((k, b))
    if not strips:
        raise lib.DigaError("bands: no strip could be read: " + "; ".join(m.get("failed", "") for m in methods))
    judge = page_judge(slug, page, box, strips[0][0])
    labels = not (readers.configured().get(reader) or {}).get("compare_figures_only")     # a local OCR model's labels do not pair lines
    cols0, rows, seams = stitch(strips, overlap, judge, labels)
    # a strip whose shared lines carry other labels than the strip before gives them has slipped at its top edge (the label of a
    # line cut there, its figures not): it is asked once more with a line more above, and the answer that agrees is kept
    for s in seams:
        if s.get("label_conflicts") and s["label_conflicts"] * 2 >= max(1, s["shared"]):
            i = s["strip"] - 1
            k, b = where[i]
            b2 = [b[0], max(0.0, b[1] - pitch), b[2], b[3]]
            got = ask(k, b2, first=b[1] <= boxes[0][1])
            if not got or isinstance(got, list):
                continue
            trial = strips[:i] + [got] + strips[i + 1:]
            _c, _r, seams2 = stitch(trial, overlap, judge, labels)
            s2 = next((x for x in seams2 if x["strip"] == s["strip"]), {})
            s["retried"] = {"box": b2, "label_conflicts": s2.get("label_conflicts")}
            if (s2.get("label_conflicts") or 0) < s["label_conflicts"]:
                strips, where[i] = trial, (k, b2)
                s["retried"]["kept"] = True
    rows_from: list = []
    cols0, rows, seams2 = stitch(strips, overlap, judge, labels, rows_from)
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
    use = {"input_tokens": sum((m.get("usage") or {}).get("input_tokens") or 0 for m in methods),
           "output_tokens": sum((m.get("usage") or {}).get("output_tokens") or 0 for m in methods)}
    method = {k: v for k, v in last.items() if k not in _STRIP_ONLY_METHOD_KEYS}
    method.setdefault("reader", reader)
    strip_totals = [
        float(t["total_s"])
        for m in methods
        if isinstance((t := m.get("timings")), dict)
        and isinstance(t.get("total_s"), (int, float))
        and not isinstance(t.get("total_s"), bool)
    ]
    if strip_totals:
        method["timings"] = {"total_s": round(sum(strip_totals), 3)}
    # each strip read (the last asked of a strip asked twice) with its figures per column of the table, and where each row came from
    kept = {tuple(b) for _k, b in where}
    for m_ in methods:
        at = m_.pop("figures_at", None)
        if at is not None and tuple(m_["box"]) in kept and len(at) == len(cols):
            m_["figures"] = {c["id"]: n_ for c, n_ in zip(cols, at)}
    # in the order stitched (rows_from and the seams count strips so, from 1)
    strips_read = [next(m_ for m_ in reversed(methods) if m_["box"] == b and not m_.get("failed")) for _k, b in where]
    method.update(usage=use, bands={"lines": n, "overlap": overlap, "strips": strips_read, "asked": methods, "seams": seams,
                                    "head": head, "rows_from": rows_from},
                  how=f"read in {len(boxes)} strips of {n} printed lines, {overlap} shared, stitched by the shared lines (dig-a reread --bands)")
    return cols, rows, method, "; ".join(notes) or None
