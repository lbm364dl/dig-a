"""R135: a reader taught by the book's own digits.

A book holds thousands of digits whose identity nobody had to read: every cell of a believed sum that closes exactly. This module
cuts those digits out of the scan, keeps them as the book's own examples of its 0-9, and reads any other figure cell of the book by
its nearest examples: per digit a reading, how sure, the runner-up. It is one more reader, of a family of its own (it fails
otherwise than a vision model or an OCR engine: it knows this book's crossbarless 4 and its 9 with a faint tail because sums taught
it), shown where a doubt on a figure is raised, held or closed, and used to sweep a book for figures it reads otherwise.

It is evidence, never a decision: it writes no value and closes no doubt. Its sureness is the sureness it had on pages it had not
seen; on the hardest cells it has been wrong where it was sure (feasibility test, docs/requests.md R135).

  teach(slug)            collect, cut, measure on held-out pages, keep the examples (the book's cache, `glyphs/`); says whether the
                         book can have it at all: enough digits in closing sums, word boxes on its figures, a reading that holds
                         on pages held out
  reads(el, st)          every figure cell of one table as it reads it (kept per table version); at(el, st, row, col) one cell
  says(read)             its words for the cell's evidence; value(read) what it gives as a reading (digits it is sure of)
  sweep(slug, pages)     the figures it reads otherwise than the table holds, most sure first, each with what to look at
  items(slug, pages)     the same as the refresh list's `glyphs` items (R64): accepted units' cells to look at
  status(slug), status_words(slug)

How a cell is cut: its word's box (the pin's, or dig-a's own matcher on the stored words where the table is not pinned) on the
scan at its own resolution; connected components (rules, specks, points, commas and raised keys left out, pieces one over the other
joined); where that gives as many glyphs as the figure has digits and tall marks, glyph k is character k. Else, where the book's
digits stand on one pitch (measured per page from the clean cells), a grid at that pitch is laid on the ink from the figure's right
end. A cell whose box reads another figure, whose cut is inconsistent, or that reads two or more digits otherwise than the table
is refused, with the reason.

How it reads: glyphs on a 24x32 canvas in the line's band, 64 principal components, and per digit 0-9 the mean distance to its
three nearest examples; the digit with the smallest, sure as 1 - nearest/next. "Sure" and "leans" are thresholds set when the book
is taught, per kind of cut: the sureness at which its held-out digits were right 99% of the time (sure; those above it far more
often, the share is kept and said) and 90% (leans). numpy, cv2 and pymupdf only; no GPU.

Sums that close on two wrong figures: a line and its total misread alike at one place close too (TDC pdf 42: 810 with 10,116
where the print has 840 with 10,146). When a book is taught, every labelled cell is read by examples of other pages; a closing sum
that closes as well with what the reader reads in two or more of its cells is such a pair: its cells teach nothing, and their
share is kept (`pairs`). The sweep names such pairs.
"""
from __future__ import annotations

import collections
import itertools
import json
import os
import re
import statistics
import time
from pathlib import Path

from . import lib, numfmt
from .items import working_copy

CODE = 2                # raise when the cut or the reading changes: examples and kept reads made by older code are not used
#                         (2, R138: teaching counts which digit the other readers read for which, `confused`; odd spaces refused)
W, H = 24, 32           # a glyph's canvas
DIM = 64                # principal components kept
CAP = 8000              # examples kept a digit
FOLD_CAP = 3000         # examples a digit when the book is read by examples of other pages (held-out measure)
TEACH_PAGES = 200       # table pages a book is taught from at most, spread over it (a typeface levels off far earlier)
MIN_DIGITS = 2000       # labelled digits a book needs; MIN_EACH of each of 0-9
MIN_EACH = 40
MIN_BOXED = 0.5         # share of sum-fixed cells whose word box reads the figure (or is one digit off)
SURE_RIGHT, LEAN_RIGHT = 0.99, 0.90         # how often digits AT the least sureness called "sure" and "leans" were right, held out
SURE_STRICT = 0.999     # R138: "sure" is asked where it reads against the table or against a reader, and there a digit right 99
#                         times in 100 is not enough: a table is wrong at about one digit in a thousand, so a reading against it
#                         at a sureness where this reader errs once in a hundred is a false alarm more often than not (TDC held
#                         out: at sureness 0.20-0.25 it erred on 1.3% of digits, at 0.30-0.35 on 0.1%; looks on 19 plain cells of
#                         its accepted pages: right on 15 of 15 from 0.30, on 0 of 4 under). So the line is where it was right
#                         999 times in 1,000 AT that sureness, in bins of 3,000, on a book with digits enough to measure it
MIN_SURE_SHARE = 0.5    # a book whose reader is sure of fewer of its held-out digits than this cannot have it
SURE_FLOOR, LEAN_FLOOR = 0.30, 0.08         # never called sure (leaning) under this sureness, whatever a small book's held-out digits
#                         say (0.30: under it the looks and both large books' held-out digits are against "sure"; it was 0.15)
CAL_MIN = 2400          # held-out digits of one kind of cut before its sureness is measured on them alone
ACCEPT = ("traced", "near")                 # pin statuses of a box that holds the cell's figure (its word reads it, or is one digit off)
FAMILY = WHO = "the book's own digits"
_SLOT = re.compile(r"[\d?]")


def enabled() -> bool:
    return str(os.environ.get("DIGA_GLYPHS", "1")).strip().lower() not in ("0", "off", "no", "false")


def root(slug: str) -> Path:
    """Where a book's examples and kept reads are: its cache (`glyphs/`), or DIGA_GLYPHS_DIR/SLUG (a library read without writing)."""
    env = os.environ.get("DIGA_GLYPHS_DIR")
    return (Path(env) / lib.source(slug)["slug"]) if env else lib.cache_dir(slug) / "glyphs"


class _threads:
    """numpy's and OpenCV's own threads held to n while the block runs. With none set a matrix product takes every core of the
    machine: on 32 cores beside other runs, five times the processor time for two and a half times the speed (measured), and the
    reader is taught before a unit starts on a machine that is doing other work. Best effort: numpy's bundled OpenBLAS is asked
    through its own call (the environment has no threadpoolctl); where it cannot be asked, nothing changes. A bound already set
    lower (OPENBLAS_NUM_THREADS) is kept."""

    def __init__(self, n: int):
        self.n, self.back = max(1, int(n)), []

    def __enter__(self):
        try:
            import cv2
            was = cv2.getNumThreads()
            cv2.setNumThreads(min(self.n, was) if was > 0 else self.n)
            self.back.append((cv2.setNumThreads, was))
        except Exception:          # noqa: BLE001
            pass
        try:
            import ctypes
            import glob
            import numpy
            for f in glob.glob(os.path.join(os.path.dirname(os.path.dirname(numpy.__file__)), "numpy.libs", "*openblas*")):
                h = ctypes.CDLL(f)
                for name in ("scipy_openblas_{}_num_threads64_", "scipy_openblas_{}_num_threads", "openblas_{}_num_threads64_", "openblas_{}_num_threads"):
                    set_, get_ = getattr(h, name.format("set"), None), getattr(h, name.format("get"), None)
                    if set_ and get_:
                        was = int(get_())
                        set_(min(self.n, was) if was > 0 else self.n)
                        self.back.append((set_, was))
                        break
        except Exception:          # noqa: BLE001
            pass
        return self

    def __exit__(self, *exc):
        for f, was in reversed(self.back):
            try:
                f(was)
            except Exception:          # noqa: BLE001
                pass
        return False


def _workers(workers: int | None) -> int:
    """How many processes (and threads of the reading) teach and warm use: what was asked, else half the cores, at most 8."""
    return int(workers) if workers else max(1, min(8, (os.cpu_count() or 2) // 2))


# ---- the scan and the cut ----------------------------------------------------------------------------------------------------------

_GRAY: collections.OrderedDict = collections.OrderedDict()


def page_gray(slug: str, page: int):
    """The page as grey pixels at the scan's own resolution (the largest image laid on it; 300 dpi where it holds none), at most
    700 dpi. Kept for the last three pages."""
    import numpy as np
    import pymupdf
    key = (lib.source(slug)["slug"], page)
    if key in _GRAY:
        _GRAY.move_to_end(key)
        return _GRAY[key]
    with pymupdf.open(str(lib.blob(slug))) as doc:
        pg = doc[page - 1]
        dpi = 0.0
        for info in pg.get_image_info():
            w_in = (info["bbox"][2] - info["bbox"][0]) / 72.0
            if w_in > 0 and info.get("width"):
                dpi = max(dpi, info["width"] / w_in)
        dpi = min(700.0, dpi) if dpi >= 72 else 300.0
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(dpi / 72.0, dpi / 72.0), colorspace=pymupdf.csGRAY)
        g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    _GRAY[key] = g
    while len(_GRAY) > 3:
        _GRAY.popitem(last=False)
    return g


def _columns(comps):
    """Pieces one over the other (overlapping in x by half the narrower) are one glyph."""
    cols = []
    for x, y, w, h, a in sorted(comps):
        if cols:
            c = cols[-1]
            ov = min(c[2], x + w) - max(c[0], x)
            if ov >= 0.5 * min(c[2] - c[0], w):
                c[0], c[1], c[2], c[3], c[4] = min(c[0], x), min(c[1], y), max(c[2], x + w), max(c[3], y + h), c[4] + a
                continue
        cols.append([x, y, x + w, y + h, a])
    return cols


def look(g, box, hd: float, up: int = 1) -> dict | None:
    """A cell's crop: box (x0, y0, x1, y1 in page pixels) with room around it, enlarged `up` times; its ink without rules, specks
    and the lines above and below; its pieces; the line's band (top, bottom). hd: a digit's height in page pixels."""
    import cv2
    import numpy as np
    Hp, Wp = g.shape
    x0, y0, x1, y1 = box
    px, py = int(round(1.0 * hd)), int(round(0.45 * hd)) + 1
    X0, Y0, X1, Y1 = max(0, int(x0) - px), max(0, int(y0) - py), min(Wp, int(x1) + px + 1), min(Hp, int(y1) + py + 1)
    roi = g[Y0:Y1, X0:X1]
    if roi.size == 0 or roi.shape[0] < 3 or roi.shape[1] < 3:
        return None
    if up != 1:
        roi = cv2.resize(roi, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    hdu = hd * up
    two = len(np.unique(roi[::2, ::2])) <= 2          # a bilevel scan
    if two:
        raw = roi < 128
    else:
        t, _ = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        raw = roi < t
    nlab, lab, stats, _ = cv2.connectedComponentsWithStats(raw.astype(np.uint8), 8)
    Rh = raw.shape[0]
    bx0, bx1 = (x0 - X0) * up, (x1 - X0) * up
    by0, by1 = (y0 - Y0) * up, (y1 - Y0) * up
    comps, keep = [], np.zeros(nlab, bool)
    for i in range(1, nlab):
        x, y, w, h, a = (int(v) for v in stats[i, :5])
        if y <= 0 and y + h >= Rh:                        # a rule down the whole crop
            continue
        if h > 1.6 * hdu or a < 0.012 * hdu * hdu:         # a rule piece, a speck
            continue
        if w < 0.2 * hdu and h > 1.15 * hdu:               # a thin tall stroke: a rule
            continue
        cy = y + h / 2
        if cy < by0 - 0.25 * hdu or cy > by1 + 0.25 * hdu:      # ink of the line above or below
            continue
        if w > 3 * h and h < 0.3 * hdu:                    # a dash, a rule piece lying flat
            continue
        comps.append((x, y, w, h, a))
        keep[i] = True
    ink = keep[lab]
    near = [c for c in comps if c[0] + c[2] >= bx0 - 0.35 * hdu and c[0] <= bx1 + 0.35 * hdu]
    cols = _columns(near)
    tall = [c for c in cols if (c[3] - c[1]) >= 0.6 * hdu]
    if tall:
        top, bot = float(np.median([c[1] for c in tall])), float(np.median([c[3] for c in tall]))
    else:
        top, bot = float(by0), float(by1)
    lohi = None if two else (float(np.percentile(roi, 2)), float(np.median(roi)))
    return {"roi": roi, "ink": ink, "cols": cols, "band": (top, bot), "bx": (bx0, bx1), "hdu": hdu, "tall": len(tall), "lohi": lohi,
            "bw": (x1 - x0) * up}


def cc_glyphs(L: dict, n: int):
    """The glyphs by connected components, when they are exactly n: each as tall as a digit, reaching into the upper part of the
    line's band (a comma or a point stays low) and down to its foot (a raised key does not). [(x0, x1)] or None."""
    top, bot = L["band"]
    hm = bot - top
    if not L["tall"] or hm <= 0:
        return None
    gl = [c for c in L["cols"] if (c[3] - c[1]) >= 0.55 * hm and c[1] < top + 0.4 * hm and c[3] > bot - 0.25 * hm]
    L["full"] = len(gl)
    L["widest"] = max((c[2] - c[0] for c in gl), default=0)
    # characters set raised and smaller before the first full-size glyph (a footnote key: its foot well above the line's)
    first = min((c[0] for c in gl), default=None)
    L["raised"] = sum(1 for c in L["cols"] if first is not None and c[2] <= first + 1 and 0.3 * hm <= (c[3] - c[1]) < 0.85 * hm
                      and c[3] < bot - 0.25 * hm and c[1] < top + 0.3 * hm)
    if len(gl) != n:
        return None
    return [(int(c[0]), int(c[2])) for c in gl]


def pattern(text: str) -> list[tuple[str, str]]:
    """The glyphs a figure prints at a digit's height, in order: [(character, what stands between it and the glyph before)].
    Digits, a held '?', and marks as tall as a digit (pin.MARK: a cifrão, brackets, a letter)."""
    from . import pin
    m = pin.main_fig(str(text or "")).strip()
    out, gap = [], ""
    for ch in m:
        if ch.isdigit() or ch == "?" or pin.MARK.match(ch):
            out.append((ch, gap if out else ""))
            gap = ""
        else:
            gap += ch
    return out


def rel_centres(pat: list, adv_d: float, adv_s: dict) -> list[float]:
    """How far left of the last glyph's centre each glyph's centre stands, at the page's pitch: a digit's width between glyphs of
    one group, the page's own measure across each separator ('.', ',', a space)."""
    rel = [0.0] * len(pat)
    off = 0.0
    for k in range(len(pat) - 2, -1, -1):
        gap = pat[k + 1][1]
        off += adv_s.get(gap[:1] if gap.strip() else " ", adv_s.get(" ", adv_d * 1.65) if gap == GROUP else adv_d * 1.65) if gap else adv_d
        rel[k] = off
    return rel


def grid_fit(L: dict, rel, adv: float):
    """The centre of the last glyph (crop pixels) that lays the pitch grid best on the ink: ink weighed by a triangle around each
    slot's centre, less the ink left of the first slot and right of the last. The box is fitted to its word's ink, so the last
    glyph ends near its right edge."""
    import numpy as np
    top, bot = L["band"]
    hm = max(2.0, bot - top)
    ink = L["ink"]
    y0 = int(max(0, top - 0.15 * hm))
    prof = ink[y0:int(top + 0.62 * hm)].sum(axis=0).astype(np.float32)      # above the band's foot: no comma, no point
    xs = np.arange(len(prof), dtype=np.float32)
    bx1 = L["bx"][1]
    half = adv / 2
    rel = np.asarray(rel, dtype=np.float32)
    best, bs = None, None
    for s in np.arange(bx1 - 1.3 * adv, bx1 + 0.1 * adv, 1.0):
        cen = s - rel
        w = np.clip(1 - np.abs(xs[None, :] - cen[:, None]) / half, 0, None).max(axis=0)
        left, right = cen.min() - half, cen.max() + half
        out = ((xs < left) & (xs > left - 0.8 * adv)) | ((xs > right) & (xs < right + 0.8 * adv))
        sc = float((prof * w).sum() - prof[out].sum())
        if best is None or sc > best:
            best, bs = sc, float(s)
    return bs, (best or 0.0)


def grid_glyphs(L: dict, cen, adv: float):
    """The ink's extent in each slot (half a pitch each side of its centre); an empty slot keeps its window."""
    import numpy as np
    top, bot = L["band"]
    hm = max(2.0, bot - top)
    ink = L["ink"]
    prof = ink[int(max(0, top - 0.15 * hm)):int(min(ink.shape[0], bot + 0.15 * hm))].sum(axis=0)
    out = []
    for c in cen:
        a, b = max(0, int(round(c - adv / 2))), min(len(prof), int(round(c + adv / 2)))
        if b <= a:
            out.append((a, a + 1))
            continue
        nz = np.nonzero(prof[a:b])[0]
        out.append((a, b) if len(nz) == 0 else (a + int(nz[0]), a + int(nz[-1]) + 1))
    return out


def norm(L: dict, gx0: int, gx1: int):
    """One glyph on the canvas, as ink (0 paper .. 255 ink): the line's band scaled to the canvas's height, the glyph centred."""
    import cv2
    import numpy as np
    roi = L["roi"]
    top, bot = L["band"]
    hm = max(2.0, bot - top)
    m = 0.08 * hm
    y0, y1 = int(max(0, np.floor(top - m))), int(min(roi.shape[0], np.ceil(bot + m)))
    x0, x1 = max(0, gx0 - 1), min(roi.shape[1], gx1 + 1)
    im = roi[y0:y1, x0:x1]
    if im.size == 0:
        return np.zeros((H, W), np.uint8)
    lohi = L.get("lohi")
    if lohi is not None and lohi[1] > lohi[0] + 10:
        im = (np.clip((lohi[1] - im.astype(np.float32)) / (lohi[1] - lohi[0]), 0, 1) * 255).astype(np.uint8)
    else:
        im = 255 - im
    s = (H - 2) / im.shape[0]
    nw = max(1, int(round(im.shape[1] * s)))
    im = cv2.resize(im, (min(nw, W), H - 2), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    out = np.zeros((H, W), np.uint8)
    xo = (W - im.shape[1]) // 2
    out[1:H - 1, xo:xo + im.shape[1]] = im
    return out


# ---- a table's cells with their boxes ----------------------------------------------------------------------------------------------

def boxes(el, st: dict) -> tuple[dict, str]:
    """{(row, col): the pin's cell} and where the boxes come from: 'pin' (the table's placing, as it stands), 'trace' (dig-a's own
    matcher run now on the page's stored words: a table not pinned yet, or pinned before it changed), 'none' (no words stored)."""
    from . import pin, words
    from .element import label_of
    side = None
    try:
        if pin.sidecar_path(el).exists():
            side = pin.load(el, st)
    except Exception:          # noqa: BLE001
        side = None
    if side and not side.get("stale") and side.get("cells"):
        return {(c["row"], c["col"]): c for c in side["cells"]}, "pin"
    try:
        toks = words.tokens(el.ref.slug, el.ref.page, None)
        if not toks:
            return {}, "none"
        F = numfmt.of(el.ref.slug, el.ref)
        toks = [pin.trim_junk(t) for t in toks]
        kst = pin.with_keys(el, st)
        rows = [(rid, label_of(st["columns"], cells, F), dict(cells)) for rid, cells in kst["rows"].items()]
        spans = pin.trace_spans(st)
        pin._ORDER["on"] = pin.order_on(el.ref.slug)
        res = pin.trace(st["columns"], rows, toks, beside=pin._siblings(el)[3], spans=spans, fmt=F, wide=pin.wide_rows(st))
    except Exception:          # noqa: BLE001
        res = None
    if not res:
        return {}, "none"
    return {(c["row"], c["col"]): c for c in res["cells"]}, "trace"


def figure_cells(el, st: dict) -> tuple[list[dict], str]:
    """Every cell of a table that prints a figure (a held one too), with its box: [{row, col, now, pat, box, status, how}]."""
    from . import pin
    F = numfmt.of(el.ref.slug, el.ref)
    bx, src = boxes(el, st)
    out = []
    for rid, cells in st["rows"].items():
        for c in st["columns"]:
            v = str(cells.get(c["id"]) or "")
            if not re.search(r"\d", v) or not pin.isfig(v, F):
                continue
            pat = pattern(v)
            if not any(ch.isdigit() for ch, _ in pat):
                continue
            b = bx.get((rid, c["id"])) or {}
            out.append({"row": rid, "col": c["id"], "now": v, "pat": pat, "box": b.get("box"), "status": b.get("status"),
                        "how": b.get("how"), "token": b.get("token"), "src": src})
    return out, src


def fits_held(now: str, token: str | None) -> bool:
    """Does the word in a held cell's box read the cell's figure: as many digits as the cell has places, every digit the cell
    shows the same ('3.693' for '3.?93')? Then the box is on the cell's own word, whatever digit it has at the hidden place."""
    from . import pin
    shown = _SLOT.findall(_main(now))
    d = pin.dg(token or "")
    return bool(shown) and len(d) == len(shown) and all(a == "?" or a == b for a, b in zip(shown, d))


def box_words(c: dict) -> tuple[str, bool]:
    """How the box a cell was read in stands to the cell, in a word, and whether it is the cell's own word (only then does its
    reading count as a reader's for "a digit on record"): 'traced' (the word in it reads the figure; for a held cell, reads it
    but for the hidden digit), 'near' (the word is one digit off: it may be the neighbour's), each with ' now' where the table
    is not pinned and dig-a's matcher placed the box for this reading only."""
    held = "?" in str(c.get("now") or "")
    own = fits_held(c["now"], c.get("token")) if held else c.get("status") == "traced"
    word = "traced" if own else "near" if c.get("status") == "near" else str(c.get("status") or "no word")
    return word + (" now" if c.get("src") == "trace" else ""), bool(own)


GROUP = "\u2261"         # the step between groups of three where the page prints them and the table holds the figure plain


def _keyed(now: str) -> bool:
    """Does the cell hold more than its figure: a footnote key before or after it, a star, something held apart in [ ]?"""
    from . import pin
    v = str(now or "").strip()
    return bool(pin.lead_key(v) or pin.apart(v) or pin.main_fig(v).strip() != v or re.search(r"[*†‡§¹²³⁴⁵⁶⁷⁸⁹⁰]|\d\s*\)\s*$", v))


def _stands(cc: list, rel: list, adv: float) -> bool:
    """Do the pieces (their x-ranges) stand where the figure's pattern puts its glyphs: at the page's pitch, or all at one pitch of
    their own between 0.7 and 1.15 of it (three glyphs or more: a line fitted through their centres, none further off it than 0.3
    of the pitch)?"""
    import numpy as np
    cen = np.array([(a + e) / 2 for a, e in cc], dtype=np.float64)
    r = np.asarray(rel, dtype=np.float64)
    n = len(cen)
    if n < 2:
        return True
    if n == 2:
        return abs((cen[1] - cen[0]) - (r[0] - r[1])) <= 0.3 * adv
    A = np.vstack([np.ones(n), -r]).T
    (a0, sc), *_ = np.linalg.lstsq(A, cen, rcond=None)
    return bool(0.7 <= sc <= 1.15 and np.abs(cen - (a0 - sc * r)).max() <= 0.3 * adv * sc)


def cut_cells(g, cells: list[dict]) -> dict:
    """Cut the cells of one table of a page (the grey page `g`). Each cell gets `cut` ('cc': components and the pitch grid agree;
    'pitch': the grid alone) with `glyphs` (canvas images, one a character of its pattern) or `refused` (why). Returns the
    page's measures: {hd, up, adv, sep: {separator: its pitch}, n_pitch}."""
    import numpy as np
    Hp, Wp = g.shape
    hs = [c["box"][3] - c["box"][1] for c in cells if c.get("box") and c.get("status") == "traced" and c.get("how") in ("token", "crop")]
    if not hs:
        hs = [c["box"][3] - c["box"][1] for c in cells if c.get("box") and c.get("how") in ("token", "crop", "agent", "reading")]
    if not hs:
        for c in cells:
            c["refused"] = "no word box on the table's figures"
        return {}
    hd = statistics.median(hs) / 1000 * Hp
    up = int(min(6, max(1, round(36.0 / max(hd, 1.0)))))
    same, sep, todo = [], collections.defaultdict(list), []
    for c in cells:
        c.pop("refused", None)
        c.pop("glyphs", None)
        n = len(c["pat"])
        if not c.get("box"):
            c["refused"] = "no box"
            continue
        if c.get("how") not in ("token", "crop", "agent", "reading", "ink"):
            c["refused"] = "no word box (a slot of the grid: where the figure stands in it is not known)"
            continue
        if c.get("status") not in ACCEPT and not ("?" in c["now"] and fits_held(c["now"], c.get("token"))):
            # (a held cell too: the word in its box must read the digits the cell shows, or be one digit off them as any other)
            c["refused"] = (f"its word's box reads another figure ('{c.get('token')}')" if c.get("token") else "no word of the page reads it in its box")
            continue
        b = c["box"]
        L = look(g, (b[0] / 1000 * Wp, b[1] / 1000 * Hp, b[2] / 1000 * Wp, b[3] / 1000 * Hp), hd, up)
        if L is None or not L["cols"]:
            c["refused"] = "no ink in its box"
            continue
        cc = cc_glyphs(L, n)
        c["odd"] = numfmt.odd_space_group(_main(c["now"]))      # '1 98', '5 3.0': a space that groups no thousands (numfmt.same_spacing)
        if cc is not None and n > 1 and not c["odd"]:
            cen = [(a + e) / 2 for a, e in cc]
            for k in range(1, n):
                gap = c["pat"][k][1]
                if all(ch.isdigit() or ch == "?" for ch in (c["pat"][k][0], c["pat"][k - 1][0])):
                    (sep[gap[:1] if gap.strip() else " "] if gap else same).append(cen[k] - cen[k - 1])
        todo.append((c, L, cc))
    adv = float(np.median(same)) if len(same) >= 20 else None
    spread = float((np.percentile(same, 75) - np.percentile(same, 25)) / adv) if adv else None
    advs = {k: float(np.median(v)) for k, v in sep.items() if len(v) >= 8}
    # a table may hold a figure plain ('61300') that the page prints in groups of three ('61 300': fao-crops-1953): seen on the
    # cells whose pieces are as many as their digits, where a wider step stands at every group of three from the right and
    # nowhere else. Then a plain figure of the page is cut as printed in groups (the step measured on those cells)
    plain = lambda c: len(c["pat"]) >= 4 and all((ch.isdigit() or ch == "?") and not gap for ch, gap in c["pat"])      # noqa: E731
    yes, no, steps = 0, 0, []
    if adv:
        for c, L, cc in todo:
            if cc is None or not plain(c):
                continue
            n = len(cc)
            cen = [(a + e) / 2 for a, e in cc]
            wide = {k for k in range(1, n) if cen[k] - cen[k - 1] > 1.3 * adv}
            if wide == {k for k in range(1, n) if (n - k) % 3 == 0}:
                yes += 1
                steps += [cen[k] - cen[k - 1] for k in wide]
            elif not wide:
                no += 1
    groups = float(np.median(steps)) if yes >= 5 and yes > 2 * no else None
    if groups:
        advs[GROUP] = groups
        same = [d for d in same if d <= 1.3 * adv]          # the steps between groups are no measure of the pitch
        if len(same) >= 20:
            adv = float(np.median(same))
            spread = float((np.percentile(same, 75) - np.percentile(same, 25)) / adv)
    for c, L, cc in todo:
        marks = any(not (ch.isdigit() or ch == "?") for ch, _ in c["pat"])
        gl = None
        n = len(c["pat"])
        in_groups = [(ch, GROUP if k and (n - k) % 3 == 0 else "") for k, (ch, _gap) in enumerate(c["pat"])] if plain(c) else None
        if groups and in_groups:        # as the page prints it
            c["pat"], in_groups = in_groups, None
        keyed = _keyed(c["now"])
        if c.pop("odd", False):
            # the table holds digits after a space that are no group of three: a raised key read into the figure, or a figure read
            # apart (dig-a counts '1 98' and '198' as two readings: numfmt.same_spacing). It is not read as one figure; where the
            # cut shows the raised character, that is said
            if L.get("raised") and L.get("full") == n - L["raised"] and (not adv or L.get("widest", 0) <= 1.25 * adv):
                c["raised"] = L["raised"]
                c["refused"] = (f"{L['raised']} raised, smaller character{'s' * (L['raised'] > 1)} stand{'s' * (L['raised'] == 1)} before "
                                f"{L['full']} full-size digits where the table has {n} digits: a footnote key may have been read as the "
                                "figure's first digit")
            else:
                c["refused"] = ("the table holds digits after a space that are no group of three (a key read into the figure, or a "
                                "figure read apart): it is not read as one figure")
            continue
        if adv and not marks:
            rel = rel_centres(c["pat"], adv, advs)
            # (a page too thin to show whether it prints groups: a plain figure is tried both ways, as held and in groups of three)
            rel_g = rel_centres(in_groups, adv, advs) if in_groups else None
            if cc is not None:
                # its pieces are as many as its glyphs: they must stand as the pattern says, at the page's pitch or at one pitch of
                # their own (a long total set tighter to fit its column: TDC's 'Valeurs' lines)
                if not _stands(cc, rel, adv) and not (rel_g and _stands(cc, rel_g, adv)):
                    c["refused"] = "its pieces and the page's pitch do not agree on where its digits stand"
                    continue
                gl, c["cut"] = cc, "cc"
            elif L.get("raised") and L.get("full") == n - L["raised"] and L.get("widest", 0) <= 1.25 * adv and "?" not in c["now"]:
                # one glyph too few at full size, and a raised smaller character before them: what a footnote key read as the
                # figure's first digit looks like (said, not decided: the cell may also be a figure whose first digit is damaged)
                c["raised"] = L["raised"]
                c["refused"] = (f"{L['raised']} raised, smaller character{'s' * (L['raised'] > 1)} stand{'s' * (L['raised'] == 1)} before "
                                f"{L['full']} full-size digits where the table has {n} digits: a footnote key may have been read as the "
                                "figure's first digit")
                continue
            elif keyed:
                c["refused"] = "a key or mark stands beside the figure and its digits do not separate: the pitch has no sure end to start from"
                continue
            elif L["bw"] > (rel_g or rel)[0] + 2.5 * adv:
                c["refused"] = "its word's box runs over more than this figure"
                continue
            elif L["bw"] < rel[0] + 0.2 * adv:        # (from the first glyph's left to the last one's right: the centres' span and two half glyphs)
                c["refused"] = "its digits do not separate, and its word's box is shorter than the figure at the page's pitch"
                continue
            else:
                s, sc = grid_fit(L, rel, adv)
                if rel_g and L["bw"] >= rel_g[0] + 0.2 * adv:
                    s2, sc2 = grid_fit(L, rel_g, adv)
                    if sc2 > 1.05 * sc:
                        s, rel = s2, rel_g
                gl, c["cut"] = grid_glyphs(L, [s - r for r in rel], adv), "pitch"
        elif cc is not None:
            gl, c["cut"] = cc, "cc"
        else:
            c["refused"] = ("a mark as tall as a digit stands in the figure and its pieces do not separate" if marks else
                            "its digits do not separate, and the page gives no pitch to cut them by")
            continue
        c["glyphs"] = [norm(L, a, e) for a, e in gl]
        c["hm"] = L["band"][1] - L["band"][0]
    return {"hd": hd, "up": up, "adv": adv, "spread": spread, "sep": advs, "n_pitch": len(same), "groups": bool(groups)}


# ---- the examples: nearest neighbours on principal components ------------------------------------------------------------------------

class Index:
    """The book's examples: Z (n, DIM) sorted by digit, with `starts` where each digit's begin, and the page each was cut from
    (a page is never read by its own examples: what it reads there would be the table's own figure given back)."""

    def __init__(self, mu, P, Z, y, pages=None):
        import numpy as np
        o = np.argsort(y, kind="stable")
        self.mu, self.P, self.Z, self.y = mu, P, np.ascontiguousarray(Z[o], dtype=np.float32), np.asarray(y)[o]
        self.pages = (np.asarray(pages)[o] if pages is not None else np.zeros(len(o), np.int32)).astype(np.int32)
        self.zz = (self.Z ** 2).sum(1)
        self.starts = np.searchsorted(self.y, np.arange(11))

    @classmethod
    def fit(cls, X, y, pages=None, sample: int = 40000, seed: int = 0):
        """X: (n, H*W) float32 0..1."""
        import numpy as np
        rng = np.random.default_rng(seed)
        s = X[rng.choice(len(X), min(len(X), sample), replace=False)] if len(X) > sample else X
        mu = s.mean(0)
        _, _, vt = np.linalg.svd(s - mu, full_matrices=False)
        P = vt[:DIM].T.astype(np.float32)
        return cls(mu.astype(np.float32), P, (X - mu) @ P, np.asarray(y), pages)

    def read(self, X, chunk: int = 2000, not_page: int | None = None):
        """(digit, sure 0..1, runner-up) per glyph: the digit whose three nearest examples are nearest on average; sure as
        1 - that distance / the next digit's. `not_page`: the examples cut from that page are left out."""
        import numpy as np
        n = len(X)
        pred, conf, second = np.zeros(n, np.int8), np.zeros(n, np.float32), np.zeros(n, np.int8)
        if n == 0 or len(self.Z) == 0:
            return pred, conf, second
        Zt = ((np.asarray(X, dtype=np.float32) - self.mu) @ self.P).astype(np.float32)
        own = np.nonzero(self.pages == not_page)[0] if not_page is not None else ()
        for a in range(0, n, chunk):
            z = Zt[a:a + chunk]
            d = np.maximum(self.zz[None, :] - 2 * z @ self.Z.T + (z ** 2).sum(1)[:, None], 0)
            if len(own):
                d[:, own] = np.inf
            m = np.full((len(z), 10), np.inf, np.float32)
            for c in range(10):
                s0, s1 = int(self.starts[c]), int(self.starts[c + 1])
                if s1 <= s0:
                    continue
                k = min(3, s1 - s0)
                part = np.sqrt(np.partition(d[:, s0:s1], k - 1, axis=1)[:, :k])
                part[~np.isfinite(part)] = np.nan
                with np.errstate(all="ignore"):
                    mm = np.nanmean(part, axis=1)
                m[:, c] = np.where(np.isnan(mm), np.inf, mm)
            o = np.argsort(m, 1)
            r = np.arange(len(z))
            pred[a:a + chunk], second[a:a + chunk] = o[:, 0], o[:, 1]
            with np.errstate(all="ignore"):
                cf = 1 - m[r, o[:, 0]] / np.maximum(m[r, o[:, 1]], 1e-6)
            conf[a:a + chunk] = np.where(np.isfinite(cf), cf, 0.0)
        return pred, conf, second

    def save(self, path: Path) -> None:
        import numpy as np
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.npz")
        np.savez_compressed(tmp, mu=self.mu, P=self.P, Z=self.Z.astype(np.float16), y=self.y.astype(np.int8), pages=self.pages)
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path):
        import numpy as np
        d = np.load(path)
        return cls(d["mu"], d["P"], d["Z"].astype(np.float32), d["y"].astype(np.int64), d["pages"] if "pages" in d else None)


def _sample(y, cap: int, seed: int = 0):
    """At most `cap` of each digit, at random."""
    import numpy as np
    rng = np.random.default_rng(seed)
    keep = []
    for d in range(10):
        ix = np.nonzero(y == d)[0]
        keep.append(rng.choice(ix, cap, replace=False) if len(ix) > cap else ix)
    return np.sort(np.concatenate(keep)) if keep else np.zeros(0, int)


# ---- teaching ----------------------------------------------------------------------------------------------------------------------

def _equations(el, st: dict, F, open_: list | None = None) -> list[list]:
    """The believed sums of a table that close exactly with the table's values, two or more of their lines carrying a figure, all
    their cells on this table: [[(row, col, coefficient, text)]]. dig-a's own sums and its own filter (aligned.sums_of, _sum_terms).
    `open_` (a list to fill): those that do not close, each with what it is off by: [(cells, total less lines)]."""
    from . import aligned
    cols = [c["id"] for c in st["columns"]]
    try:
        rels = aligned.sums_of(st, F, el)
    except Exception:          # noqa: BLE001
        return []
    out, seen = [], set()
    for rel in rels:
        probes = []
        if rel.get("terms"):
            t = rel["terms"].get("total") or []
            if t:
                probes.append((t[0][0], t[0][1]))
        elif rel.get("axis") == "rows":
            probes += [(rel["total"], c) for c in cols]
        else:
            probes += [(r, rel["total"]) for r in st["rows"]]
        for row, col in probes:
            try:
                cells = aligned._sum_terms(rel, st, row, col)
            except Exception:          # noqa: BLE001
                cells = None
            if not cells or any("/" in rk for (rk, _c), _f in cells):
                continue
            key = tuple(sorted((k, f) for k, f in cells))
            if key in seen:
                continue
            seen.add(key)
            tot, ok, lines_, items = 0.0, True, 0, []
            for (rk, c), f in cells:
                text = str((st["rows"].get(rk) or {}).get(c) or "")
                if "?" in text:
                    ok = False
                    break
                n = aligned._num(text, F)
                if n is None:
                    if aligned._blank(text, F) or not any(ch.isdigit() for ch in text):
                        continue
                    ok = False
                    break
                tot += f * n
                lines_ += f < 0
                items.append((rk, c, f, text))
            if ok and lines_ >= 2 and abs(tot) < 1e-6:
                out.append(items)
            elif ok and lines_ >= 2 and open_ is not None:
                open_.append((items, tot))
    return out


def _readers_said(el, st: dict, F, families: bool = False) -> dict:
    """{(row, col): [digits each reader of the table read there]}: the kept readings (not a typed table) and the OCR's word. With
    `families`: [(the reading's family, aligned.family_of, its digits)]."""
    from . import aligned, pin
    out: dict = collections.defaultdict(list)
    try:
        al = aligned.align(el, st, fmt=F)
        for i, r in enumerate(al["spine"]["rows"]):
            for a, c in enumerate(al["spine"]["cols"]):
                for rid, v in aligned.said(al, i, a, readers_only=True).items():
                    if (v or "").strip():
                        d = pin.dg(pin.main_fig(v))
                        out[(r, c)].append((aligned.family_of(al["readings"][rid].get("reader")), d) if families else d)
    except Exception:          # noqa: BLE001
        pass
    return out


def _one_read(ds: set, ch: str, other: set) -> int:
    """One digit for what a family of readers read at a place where the sum fixes `ch`: a digit other than the sum's that the
    other family read too, else one other than the sum's, else the sum's; -1 where the family read none there."""
    if not ds:
        return -1
    off = sorted(d for d in ds if d != ch)
    both = [d for d in off if d in other]
    return int((both or off or [ch])[0])


def _teach_page(args):
    """One page's labelled digits (a worker): the cells of its tables' closing sums, cut. Returns (page, glyph images, per-glyph
    rows, cells, equations, page measures, tables seen, seconds)."""
    import numpy as np
    from . import aligned, pin
    from .element import all_elements
    slug, page = args
    t0 = time.time()
    X, rows, cells_out, eqs_out, measures, tables = [], [], [], [], [], 0
    try:
        els = [e for e in all_elements(slug, pages=[page])]
    except Exception:          # noqa: BLE001
        els = []
    F = numfmt.of(slug)
    g = None
    for el in els:
        try:
            st = el.state()
            if st.get("kind") != "table" or st.get("retired") or not st.get("rows") or working_copy(el.ref.element):
                continue
            tables += 1
            eqs = _equations(el, st, F)
            if not eqs:
                continue
            fixed = {(r, c) for items in eqs for r, c, _f, _t in items}
            cells, _src = figure_cells(el, st)
            cells = [c for c in cells if "?" not in c["now"]]
            if g is None:
                g = page_gray(slug, page)
            m = cut_cells(g, cells)
            if m:
                measures.append(m)
            said = _readers_said(el, st, F, families=True)
            at = {}
            for c in cells:
                if (c["row"], c["col"]) not in fixed:
                    continue
                digits = "".join(ch for ch, _ in c["pat"] if ch.isdigit())
                rec = {"ref": str(el.ref), "row": c["row"], "col": c["col"], "now": c["now"], "status": c.get("status"),
                       "cut": c.get("cut"), "refused": c.get("refused"), "g0": len(X), "n": 0}
                if c.get("glyphs") is not None and c.get("status") in ACCEPT:
                    tok = pin.dg(c.get("token") or "") if c.get("how") in ("token", "crop") else ""
                    by_fam = [(f, r) for f, r in said.get((c["row"], c["col"]), []) + ([(aligned.OCR, tok)] if tok else [])
                              if len(r) == len(digits)]
                    readers = [r for _f, r in by_fam]
                    k = 0
                    for (ch, _gap), im in zip(c["pat"], c["glyphs"]):
                        if not ch.isdigit():
                            continue
                        X.append(im)
                        vis = {r[k] for f, r in by_fam if f in aligned.VISION_FAMILIES}
                        ocr = {r[k] for f, r in by_fam if f == aligned.OCR}
                        rows.append((page, len(cells_out), k, int(ch), 0 if c["cut"] == "cc" else 1,
                                     int(any(r[k] != ch for r in readers)), _one_read(vis, ch, ocr), _one_read(ocr, ch, vis)))
                        k += 1
                    rec["n"] = k
                at[(c["row"], c["col"])] = len(cells_out)
                cells_out.append(rec)
            for items in eqs:
                eqs_out.append([(at.get((r, c), -1), f, t) for r, c, f, t in items])
        except Exception:          # noqa: BLE001  (a table that cannot be read teaches nothing)
            continue
    Xa = np.array(X, np.uint8).reshape(-1, H, W)
    return page, Xa, rows, cells_out, eqs_out, measures, tables, time.time() - t0


def symbol_blocks(slug: str) -> dict[int, int]:
    """{page: the block of pages its image shares a JBIG2 symbol dictionary with}: glyphs of such pages can be copies of one symbol,
    so pages of a block are held out together when the reader is measured. {} where the scan shares none."""
    out: dict = {}
    try:
        import pymupdf
        with pymupdf.open(str(lib.blob(slug))) as doc:
            for n in range(doc.page_count):
                for im in doc[n].get_images(full=True):
                    dp = doc.xref_get_key(im[0], "DecodeParms")
                    if dp[0] == "dict" and "JBIG2Globals" in dp[1] and im[2] > 1000:
                        out[n + 1] = int(dp[1].split("JBIG2Globals")[1].split()[0])
    except Exception:          # noqa: BLE001
        return {}
    return out


def _table_pages(slug: str) -> list[int]:
    root_ = lib.source_dir(slug) / "pages"
    return sorted({int(p.parent.parent.name) for p in root_.glob("*/*/events.jsonl")})


def _threshold(conf, ok, right: float):
    """The sureness from which answers were right `right` of the time AT that sureness (not on average above it): the held-out
    digits in bins of equal count by sureness, each bin's share right made to rise with sureness (pooling bins out of order, so
    that a few wrong labels among the surest do not move it), and the first bin that reaches `right`. (threshold, share of
    digits at or above it, share of those right), or None when no bin reaches it."""
    import numpy as np
    n = len(conf)
    if n < 200:
        return None
    o = np.argsort(conf, kind="stable")
    c, k = conf[o], ok[o].astype(float)
    per = max(100, int(round(3 / max(1e-6, 1 - right))))      # digits in a local window: enough that none wrong says `right` (3/n)
    if n < per:
        return None
    bin_sz = min(per, max(250, n // 20))
    nb = int(min(200, max(2, n // bin_sz)))
    edges = np.linspace(0, n, nb + 1).astype(int)
    blocks = []          # [sum right, count, first index]
    for a, e in zip(edges[:-1], edges[1:]):
        blocks.append([float(k[a:e].sum()), int(e - a), int(a)])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            x = blocks.pop()
            blocks[-1][0] += x[0]
            blocks[-1][1] += x[1]
    for sm, cnt, first in blocks:
        if sm / cnt >= right and n - first >= per and float(k[first:first + per].mean()) >= right:
            return float(c[first]), float((n - first) / n), float(k[first:].mean())
    return None


def _alt_text(text: str, k: int, d: int) -> str:
    """The figure with its k-th digit replaced."""
    out, j = [], 0
    for ch in text:
        if ch.isdigit():
            out.append(str(d) if j == k else ch)
            j += 1
        else:
            out.append(ch)
    return "".join(out)


def teach(slug: str, workers: int | None = None, say=None, pages=None) -> dict:
    """Teach the book's reader from its closing sums and keep it (root(slug)): index.npz and meta.json. Returns the meta: `ok`
    (the book can have it) or `why` not, what it was taught from, how it read pages held out. Writes nothing else. It takes
    `workers` cores and no more (the pages are cut on that many processes, then the reading on that many threads)."""
    with _threads(_workers(workers)):
        return _teach(slug, workers, say, pages)


def _teach(slug: str, workers: int | None = None, say=None, pages=None) -> dict:
    import numpy as np
    from concurrent.futures import ProcessPoolExecutor
    from . import aligned
    slug = lib.source(slug)["slug"]
    t0 = time.time()
    say = say or (lambda *_: None)
    F = numfmt.of(slug)
    allp = _table_pages(slug)
    use = [p for p in allp if pages is None or p in set(pages)]
    if len(use) > TEACH_PAGES:
        use = [use[int(i * len(use) / TEACH_PAGES)] for i in range(TEACH_PAGES)]
    workers = _workers(workers)
    res = []
    if workers > 1 and len(use) > 3:
        with ProcessPoolExecutor(min(workers, len(use))) as pool:
            for k, r in enumerate(pool.map(_teach_page, [(slug, p) for p in use], chunksize=2)):
                res.append(r)
                if (k + 1) % 50 == 0:
                    say(f"  {k + 1} of {len(use)} pages cut")
    else:
        res = [_teach_page((slug, p)) for p in use]
    Xs, R, C, E, M, tables, off, goff = [], [], [], [], [], 0, 0, 0
    for page, X, rows, cells, eqs, measures, nt, _sec in res:
        Xs.append(X)
        R += [(p, ci + off, k, d, cut, mis, vis, ocr) for p, ci, k, d, cut, mis, vis, ocr in rows]
        for c in cells:
            c["g0"] += goff
            c["page"] = page
        E += [[(ci + off if ci >= 0 else -1, f, t) for ci, f, t in items] for items in eqs]
        C += cells
        M += measures
        tables += nt
        off += len(cells)
        goff += len(X)
    X = (np.concatenate(Xs) if Xs else np.zeros((0, H, W), np.uint8)).reshape(-1, H * W).astype(np.float32) / 255.0
    R = np.array(R, dtype=np.int64).reshape(-1, 8)
    page_, cell_, pos_, y, cut_, mis_, vis_, ocr_ = (R[:, k] for k in range(8))
    by_digit = np.bincount(y, minlength=10).tolist() if len(y) else [0] * 10
    n_fixed = len(C)
    n_boxed = sum(1 for c in C if c["status"] in ACCEPT)
    n_cut = sum(1 for c in C if c["n"])
    refused = collections.Counter(re.sub(r"\('.*?'\)", "(…)", c["refused"]) for c in C if c.get("refused"))
    advs = [m["adv"] / (m["hd"] * m["up"]) for m in M if m.get("adv")]
    spreads = [m["spread"] for m in M if m.get("spread") is not None]
    before = status(slug) or {}
    at = lib.now()
    # `first`: since when the book has had a reader that can be asked (a look made before did not have its evidence: items)
    meta = {"code": CODE, "slug": slug, "at": at, "first": (before.get("first") if before.get("ok") else None) or at, "ok": False, "why": [],
            "tables": tables, "table_pages": len(allp),
            "pages_taught": len({int(p) for p in page_}) if len(page_) else 0, "pages_read": len(use),
            "cells_fixed": n_fixed, "cells_boxed": n_boxed, "cells_cut": n_cut, "digits": int(len(y)), "by_digit": by_digit,
            "refused": dict(refused.most_common(6)),
            "cut": {"cc": sum(1 for c in C if c.get("cut") == "cc" and c["n"]), "pitch": sum(1 for c in C if c.get("cut") == "pitch" and c["n"])},
            "pitch": {"fixed": bool(advs) and len(advs) >= max(1, len(M) // 3) and (statistics.median(spreads) if spreads else 1) <= 0.2,
                      "of_height": round(statistics.median(advs), 3) if advs else None,
                      "spread": round(statistics.median(spreads), 3) if spreads else None, "pages": len(advs)},
            "up": int(statistics.median([m["up"] for m in M])) if M else None}
    if n_fixed == 0:
        meta["why"].append("none of its tables holds a believed sum that closes exactly: nothing fixes a digit without a reader")
    elif n_boxed < MIN_BOXED * n_fixed:
        meta["why"].append(f"only {n_boxed} of {n_fixed} cells of its closing sums have a word box that reads the figure (dig-a ocr, then "
                           "dig-a pin, give them)")
    if not meta["why"] and (len(y) < MIN_DIGITS or min(by_digit) < MIN_EACH):
        meta["why"].append(f"{len(y)} digits stand in closing sums and could be cut ({', '.join(f'{d}: {n}' for d, n in enumerate(by_digit))}): "
                           f"{MIN_DIGITS} are needed, {MIN_EACH} of each")
    d_ = root(slug)
    d_.mkdir(parents=True, exist_ok=True)
    if meta["why"]:
        meta["sec"] = round(time.time() - t0, 1)
        lib.write_json(d_ / "meta.json", meta)
        return meta
    # ---- read every labelled digit by examples of other pages (or of other symbol blocks)
    blocks = symbol_blocks(slug)
    grp = np.array([blocks.get(int(p), int(p)) for p in page_]) if blocks else page_
    ug = np.unique(grp)
    K = 5 if len(ug) >= 10 else max(2, len(ug)) if len(ug) >= 2 else 1
    rng = np.random.default_rng(0)
    rng.shuffle(ug)
    fold_of = {int(g_): i % K for i, g_ in enumerate(ug)}
    fold = np.array([fold_of[int(g_)] for g_ in grp])
    pred, conf, second = np.zeros(len(y), np.int8), np.zeros(len(y), np.float32), np.zeros(len(y), np.int8)
    if K >= 2:
        for k in range(K):
            tr = np.nonzero(fold != k)[0]
            te = np.nonzero(fold == k)[0]
            if not len(te) or not len(tr):
                continue
            tr = tr[_sample(y[tr], FOLD_CAP, seed=k)]
            ix = Index.fit(X[tr], y[tr], page_[tr], seed=k)
            pred[te], conf[te], second[te] = ix.read(X[te])
            say(f"  held out {k + 1} of {K}: {len(te)} digits read by {len(tr)} examples of other pages")
    ok = pred == y
    # per cell: the places it reads otherwise
    g_of = collections.defaultdict(list)
    for i in range(len(y)):
        g_of[int(cell_[i])].append(i)
    off_cells = {ci: [i for i in gi if not ok[i]] for ci, gi in g_of.items()}
    two_off = {ci for ci, bad in off_cells.items() if len(bad) >= 2}          # the reader would refuse them (a cut or box fault)
    # sums that close on what it reads too, in two or more of their cells
    pair_cells, pair_sums, examples = set(), 0, []
    for items in E:
        alt = [(ci, f, t, off_cells[ci][0]) for ci, f, t in items if ci >= 0 and len(off_cells.get(ci) or []) == 1]
        if len(alt) < 2 or len(alt) > 6:
            continue
        hit = None
        for r in range(len(alt), 1, -1):
            for sub in itertools.combinations(alt, r):
                tot = 0.0
                for ci, f, t, i in sub:
                    a_, b_ = aligned._num(t, F), aligned._num(_alt_text(t, int(pos_[i]), int(pred[i])), F)
                    if a_ is None or b_ is None:
                        tot = None
                        break
                    tot += f * (b_ - a_)
                if tot is not None and abs(tot) < 1e-6:
                    hit = sub
                    break
            if hit:
                break
        if hit:
            pair_sums += 1
            pair_cells |= {ci for ci, _f, _t, _i in hit}
            if len(examples) < 12:
                examples.append([{"cell": f"{C[ci]['ref']}/{C[ci]['row']}/{C[ci]['col']}", "table": t,
                                  "reads": _alt_text(t, int(pos_[i]), int(pred[i]))} for ci, _f, t, i in hit])
    drop_cells = two_off | pair_cells
    keep = np.array([int(c) not in drop_cells for c in cell_]) if len(y) else np.zeros(0, bool)
    # sureness: per kind of cut, on the cells it would not refuse; a pair's cells are not counted (their labels are in question)
    cal = np.array([int(c) not in two_off and int(c) not in pair_cells for c in cell_])
    sure, lean, held = {}, {}, {}
    for kind, code in (("cc", 0), ("pitch", 1)):
        s = cal & (cut_ == code)
        if not s.any():
            continue
        held[kind] = {"digits": int(s.sum()), "right": round(float(ok[s].mean()), 5)}
        # a kind of cut with few held-out digits is measured on all of them together (a bin of 300 says 99%, and several are needed)
        m_ = s if s.sum() >= CAL_MIN else cal
        t_s = _threshold(conf[m_], ok[m_].astype(float), SURE_RIGHT)
        t_x = _threshold(conf[m_], ok[m_].astype(float), SURE_STRICT)      # (None on a book too small for bins of 3,000: the floor)
        t_l = _threshold(conf[m_], ok[m_].astype(float), LEAN_RIGHT)
        if t_s:
            sure[kind] = round(max(t_s[0], t_x[0] if t_x else 0.0, SURE_FLOOR), 4)
            held[kind]["line"] = "999 in 1,000 right at that sureness" if t_x and t_x[0] >= max(t_s[0], SURE_FLOOR) else f"the floor ({SURE_FLOOR})"
            above = s & (conf >= sure[kind])
            held[kind].update(sure_share=round(float(above.sum() / s.sum()), 4), sure_right=round(float(ok[above].mean()), 5) if above.any() else None)
        lean[kind] = round(min(max(t_l[0] if t_l else LEAN_FLOOR, LEAN_FLOOR), sure.get(kind, 9)), 4)
    s_all = cal
    is_sure = np.zeros(len(y), bool)
    for kind, code in (("cc", 0), ("pitch", 1)):
        if kind in sure:
            is_sure |= cal & (cut_ == code) & (conf >= sure[kind])
    mis = cal & (mis_ == 1)
    meta["held_out"] = {
        "split": ("pages sharing a symbol dictionary held out together" if blocks else "by page") if K >= 2 else "none (one page)",
        "folds": K, "digits": int(s_all.sum()), "right": round(float(ok[s_all].mean()), 5) if s_all.any() else None,
        "by_cut": held, "sure_share": round(float(is_sure[s_all].mean()), 4) if s_all.any() else 0.0,
        "sure_right": round(float(ok[is_sure].mean()), 5) if is_sure.any() else None,
        "misread": {"places": int(mis.sum()), "right": round(float(ok[mis].mean()), 4) if mis.any() else None,
                    "sure": int((mis & is_sure).sum()), "sure_right": round(float(ok[mis & is_sure].mean()), 4) if (mis & is_sure).any() else None,
                    "sure_wrong": int((mis & is_sure & ~ok).sum())},
        "cells_two_off": len(two_off), "lone_off": sum(1 for ci, bad in off_cells.items() if len(bad) == 1 and ci not in pair_cells)}
    meta["sure"], meta["lean"] = sure, lean
    # ---- R138: which digit the other readers read for which, at the places a closing sum fixes (their own confusions in this
    # book: what a digit they have "on record" against a sum is worth there), and what this reader read at those very places
    def _pairs(read):
        m_ = read >= 0
        off_ = m_ & (read != y)
        return {"n": np.bincount(y[m_], minlength=10).tolist(),
                "pairs": dict(collections.Counter(f"{int(a)}>{int(b)}" for a, b in zip(y[off_], read[off_])).most_common())}
    # how right it was at each sureness, on every held-out digit and at the places that matter: where another reader of the table
    # had read another digit than the sum fixes (there it reads against a reader, as it does where it is asked to break a tie)
    edges = SURENESS_BINS
    meta["held_out"]["by_sureness"] = [
        {"from": lo, "n": int(b_.sum()), "wrong": int((b_ & ~ok).sum()), "contested": int((b_ & mis).sum()), "contested_wrong": int((b_ & mis & ~ok).sum())}
        for lo, hi in zip(edges[:-1], edges[1:]) for b_ in (cal & (conf >= lo) & (conf < hi),)]
    both = (vis_ >= 0) & (vis_ == ocr_)
    rec = both & (vis_ != y) & cal          # both families read one digit there and the sum fixes another: "on record" against it
    meta["confused"] = {
        "vision": _pairs(vis_), "ocr": _pairs(ocr_), "both": _pairs(np.where(both, vis_, -1)),
        "record": {"places": int(rec.sum()), "sum_sure": int((rec & is_sure & ok).sum()),
                   "record_sure": int((rec & is_sure & (pred == vis_)).sum()),
                   "third_sure": int((rec & is_sure & ~ok & (pred != vis_)).sum()), "unsure": int((rec & ~is_sure).sum())},
        # this reader, sure, on pages held out: which digit for which (what "sure of the sum's digit" could be wrong by)
        "own": {"n": np.bincount(y[is_sure], minlength=10).tolist(),
                "pairs": dict(collections.Counter(f"{int(a)}>{int(b)}" for a, b in zip(y[is_sure & ~ok], pred[is_sure & ~ok])).most_common())}}
    # where it read against the table on held-out cells of closing sums, sure (the cells it would refuse left out): alone against
    # the sum (arithmetic against it), or in a pair. What its words quote on such a place, instead of its share right when sure
    lone_sure = 0
    for ci, bad in off_cells.items():
        if len(bad) == 1 and ci not in pair_cells:
            i = bad[0]
            lone_sure += bool(is_sure[i]) if len(is_sure) else 0
    meta["contradicts"] = {"cells": int(len(g_of) - len(two_off)), "against_sum": int(lone_sure), "pairs": int(len(pair_cells))}
    meta["pairs"] = {"sums": pair_sums, "cells": len(pair_cells), "share_of_cells": round(len(pair_cells) / max(1, n_cut), 5),
                     "examples": examples}
    if K < 2:
        meta["why"].append("its closing sums stand on one page: nothing can be held out to measure the reader")
    elif not sure or meta["held_out"]["sure_share"] < MIN_SURE_SHARE:
        meta["why"].append(f"on pages held out it read {100 * (meta['held_out']['right'] or 0):.1f}% of digits right and was sure "
                           f"of only {100 * meta['held_out']['sure_share']:.0f}% (sure: right {100 * SURE_RIGHT:.0f} times in 100 at the "
                           "least): not a reader to show")
    # ---- the examples kept: every cut cell of a closing sum but those it reads two digits off and the pairs
    ix_keep = np.nonzero(keep)[0]
    ix_keep = ix_keep[_sample(y[ix_keep], CAP)]
    index = Index.fit(X[ix_keep], y[ix_keep], page_[ix_keep])
    index.save(d_ / "index.npz")
    meta["examples"] = int(len(ix_keep))
    meta["ok"] = not meta["why"]
    meta["stamp"] = f"{CODE}-{meta['at']}-{len(ix_keep)}"
    meta["sec"] = round(time.time() - t0, 1)
    lib.write_json(d_ / "meta.json", meta)
    _INDEX.pop(slug, None)
    _READS.clear()
    return meta


# ---- status ------------------------------------------------------------------------------------------------------------------------

def status(slug: str) -> dict | None:
    """The book's reader as it was last taught (meta.json), or None when it never was; `stale`: made by older code."""
    try:
        m = lib.read_json(root(slug) / "meta.json")
    except Exception:          # noqa: BLE001
        m = None
    if not m:
        return None
    m["stale"] = m.get("code") != CODE
    return m


def usable(slug: str) -> dict | None:
    """The meta of a reader that can be asked now (taught, the book can have it, made by this code), else None."""
    if not enabled():
        return None
    m = status(slug)
    return m if m and m.get("ok") and not m.get("stale") and (root(slug) / "index.npz").exists() else None


def grown(slug: str, m: dict) -> str | None:
    """Why teaching it again would matter now, or None: older code; or it was taught from fewer pages than it may use and the book
    has a quarter more table pages since."""
    if m.get("stale"):
        return "it was taught by an older version of the reader"
    try:
        n = len(_table_pages(slug))
    except Exception:          # noqa: BLE001
        return None
    if m.get("pages_read", 0) < TEACH_PAGES and n >= 1.25 * max(1, m.get("table_pages", 0)) + 2:
        return f"the book has {n} table pages now, {m.get('table_pages')} when it was taught"
    return None             # (tables corrected since change few examples: a typeface is learned from 5 to 50 pages)


def due(slug: str) -> str | None:
    """Why the book's reader is to be taught now, or None: it never was; it was taught by older code; or the book has grown since
    (grown). A book that could not have it is not taught again until it has grown."""
    m = status(slug)
    if not m:
        return "it was never taught"
    return grown(slug, m)


def teach_if_due(slug: str, workers: int | None = None, say=None, read: bool = True) -> dict | None:
    """Teach the book's reader when it is due (due), one process at a time for a book (a wave starts several runs at once: the
    others wait and find it taught), and read the whole book with it (warm) so that the evidence, the sweep and the refresh list
    find the reads made. Returns the meta when it taught, None when nothing was due. What dig-a runs itself before a unit, a
    refresh or a triage starts (runner.execute), and `dig-a glyphs BOOK --teach --if-due`."""
    from . import filelock
    slug = lib.source(slug)["slug"]
    if not enabled() or not due(slug):
        return None
    d = root(slug)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "teach.lock", "a+") as fh:
        filelock.lock(fh)
        try:
            why = due(slug)             # taught meanwhile by the run that held the lock
            if not why:
                return None
            if say:
                say(f"teaching {WHO} of {slug} ({why})")
            m = teach(slug, workers=workers, say=say)
            if read and m.get("ok"):
                warm(slug, workers=workers, say=say)
                tally(slug)
            return m
        finally:
            filelock.unlock(fh)


def _pc(x) -> str:
    return "?" if x is None else f"{100 * x:.1f}%" if x < 0.9995 else f"{100 * x:.2f}%"


def status_words(slug: str) -> list[str]:
    """What an agent reads about the book's reader: whether the book has it, what it was taught from, how it read pages held out."""
    m = status(slug)
    name = f"{WHO} ({lib.source(slug)['slug']})"
    if not m:
        return [f"{name}: not taught yet. dig-a teaches it itself before the book's next unit, refresh or triage run starts; now: dig-a "
                f"glyphs {lib.source(slug)['slug']} --teach (it reads the book's closing sums, says whether the book can have this reader, "
                "and reads the whole book with it: minutes for a book of hundreds of pages; nothing in the tables changes)"]
    if not m.get("ok"):
        return [f"{name}: this book cannot have it (tried {m.get('at', '')[:10]}): " + "; ".join(m.get("why") or ["no reason kept"])
                + ". Taught again when its tables hold more closing sums: dig-a glyphs SLUG --teach"]
    h = m["held_out"]
    bc = h.get("by_cut") or {}
    out = [f"{name}: taught {m['at'][:10]} from {m['digits']:,} digits of {m['pages_taught']} pages, each fixed by a sum that closes "
           f"exactly (no reader's word), {m.get('examples', 0):,} kept as examples.",
           f"  on pages held out ({h['split']}): {_pc(h['right'])} of {h['digits']:,} digits read right; it was sure of "
           f"{_pc(h['sure_share'])} of them, and right on {_pc(h['sure_right'])} of those. "
           + "; ".join(f"cells cut {'by their pieces' if k == 'cc' else 'by the page pitch'}: {_pc(v['right'])}" for k, v in bc.items()) + "."]
    ms = h.get("misread") or {}
    if ms.get("places"):
        out.append(f"  where another reader of the table (a vision reading, the OCR's word) had read another digit than the sum fixes: right on "
                   f"{_pc(ms['right'])} of {ms['places']:,} places" + (f" ({_pc(ms['sure_right'])} of the {ms['sure']:,} it was sure of)" if ms.get("sure") else "") + ".")
    p = m.get("pairs") or {}
    out.append(f"  digits {'stand on one pitch (' + str(m['pitch']['of_height']) + ' of their height)' if m['pitch'].get('fixed') else 'do not stand on one pitch: cells whose digits touch are refused'}"
               f"; {m['cells_cut']:,} of {m['cells_fixed']:,} cells of closing sums could be cut"
               + (f"; {p['sums']} of the sums it was taught from close as well on what it reads in two of their cells (a line and its "
                  f"total misread alike: {p['cells']} cells, left out of the examples; dig-a glyphs SLUG --sweep names such pairs)" if p.get("sums") else "") + ".")
    c = m.get("contradicts") or {}
    lk = looked(m["slug"])
    names = {"sum": "against a closing sum", "mends": "where its figure closes a failing sum", "readings": "where no sum checks"}
    seen = "; ".join(f"{names.get(k, k)}, the look read its digit in {v[0]} of {v[0] + v[1]}" for k, v in lk.items() if isinstance(v, list) and v[0] + v[1])
    out.append("  Those are the easy cells (sums that close: readers mostly had them right). Where it reads against the table: on pages "
               f"held out it read another digit, sure, against a closing sum in {c.get('against_sum', '?')} of {c.get('cells', 0):,} cells, "
               "arithmetic against it in every one. "
               + (f"Looks recorded in the book at cells it read otherwise, counted {str(lk.get('at') or '')[:10]} (a look can be wrong too): {seen}." if seen else
                  "No look at such a cell is recorded in the book yet." if lk else
                  f"The looks recorded in the book are not counted yet (counted whenever the whole book is read: dig-a glyphs {m['slug']} --teach, or --sweep)."))
    out.append("  It is evidence, never a decision. On the cell's own traced word it counts as a reader of its own family for the "
               "digits it is sure of; it and the OCR's word read one box and are one witness.")
    why = grown(slug, m)
    if why:
        out.append(f"  teach it again ({why}): dig-a glyphs {m['slug']} --teach")
    return out


# ---- reading a table ---------------------------------------------------------------------------------------------------------------

_INDEX: dict = {}
_READS: collections.OrderedDict = collections.OrderedDict()


def _index(slug: str, m: dict):
    got = _INDEX.get(slug)
    if not got or got[0] != m.get("stamp"):
        got = (m.get("stamp"), Index.load(root(slug) / "index.npz"))
        _INDEX[slug] = got
    return got[1]


def _word(conf: float, cut: str, m: dict) -> str:
    s, l_ = (m.get("sure") or {}).get(cut), (m.get("lean") or {}).get(cut)
    return "sure" if s is not None and conf >= s else "leans" if l_ is not None and conf >= l_ else "unsure"


def read_cells(slug: str, cells: list[dict], m: dict, page: int | None = None, index=None) -> None:
    """Read the cut cells (cut_cells) of one page with the book's examples, those cut from that page left out (its own figures
    would be given back): each gets `read`: {digits, conf, runner, sure, off, held} or keeps `refused`. A cell it reads two or
    more digits otherwise than the table shows is refused (a cut or a box off the figure)."""
    import numpy as np
    ix = index if index is not None else _index(slug, m)
    with _threads(4):          # (one table, asked inside a unit's check that runs beside eleven others: never every core)
        return _read_cells(ix, cells, m, page)


def _read_cells(ix, cells: list[dict], m: dict, page: int | None) -> None:
    import numpy as np
    todo = [c for c in cells if c.get("glyphs") is not None]
    flat, owner = [], []
    for c in todo:
        for (ch, _gap), im in zip(c["pat"], c["glyphs"]):
            if ch.isdigit() or ch == "?":
                flat.append(im)
                owner.append(c)
    if not flat:
        return
    X = np.array(flat, np.uint8).reshape(len(flat), -1).astype(np.float32) / 255.0
    pred, conf, second = ix.read(X, not_page=page)
    k = 0
    for c in todo:
        shown = [ch for ch, _ in c["pat"] if ch.isdigit() or ch == "?"]
        n = len(shown)
        p, cf, sc = pred[k:k + n], conf[k:k + n], second[k:k + n]
        k += n
        off = [j for j in range(n) if shown[j] != "?" and str(int(p[j])) != shown[j]]
        if len(off) >= 2:
            c["refused"] = (f"it reads {len(off)} digits otherwise than the table ('{''.join(str(int(x)) for x in p)}'): the cut or the "
                            "box is not on the figure, not trusted")
            continue
        if off and "?" in shown:
            # a held figure: the digits it shows are all that says the cut is on the figure (tabgencom p320/right r012 '12.?9?': a
            # box cut short at the left put the grid a digit off, and the 9 was read at the place of the hidden 0)
            c["refused"] = (f"it reads a digit the cell shows otherwise ('{''.join(str(int(x)) for x in p)}'): the cut is not trusted for "
                            "the digit the cell does not show")
            continue
        bw, own = box_words(c)
        c["read"] = {"box": bw, "own": own, "digits": "".join(str(int(x)) for x in p), "conf": [round(float(x), 3) for x in cf],
                     "runner": "".join(str(int(x)) for x in sc), "sure": [_word(float(x), c["cut"], m) for x in cf],
                     "off": off, "held": [j for j in range(n) if shown[j] == "?"], "cut": c["cut"]}


def _reads_file(slug: str, el) -> Path:
    """Where one table's reads are kept: the book's cache folder `glyph-reads` (beside the reader under DIGA_GLYPHS_DIR). The kept
    checks take that folder for what it is (track.PURE_CACHES): a cache that gives the same answer whatever it holds, since a kept
    read is used only for the table state, the table version and the teaching it was made with. So a unit's check that reads a
    table for the first time (and writes its reads) is still kept, and is not computed again because the reads were written."""
    name = f"p{el.ref.page:04d}.{el.ref.element}.json"
    if os.environ.get("DIGA_GLYPHS_DIR"):
        return root(slug) / "reads" / name
    return lib.cache_dir(lib.source(slug)["slug"]) / "glyph-reads" / name


def _as_reads(cells: list[dict]) -> dict:
    return {(c["row"], c["col"]): ({"now": c["now"], "read": c["read"]} if c.get("read") else
                                   {"now": c["now"], "refused": c.get("refused") or "not cut", **({"raised": c["raised"]} if c.get("raised") else {})})
            for c in cells}


def _keep(el, st: dict, m: dict, out: dict) -> None:
    """Keep one table's reads: in memory, and in the book's glyph folder (a library that cannot be written reads again next time)."""
    from . import pin
    fp = pin.fingerprint(st)
    _READS[(str(el.ref), fp, st.get("version"), m.get("stamp"))] = out
    while len(_READS) > 256:
        _READS.popitem(last=False)
    try:
        f = _reads_file(el.ref.slug, el)
        f.parent.mkdir(parents=True, exist_ok=True)
        lib.write_json(f, {"fp": fp, "version": st.get("version"), "stamp": m.get("stamp"),
                           "cells": {f"{r}/{c}": v for (r, c), v in out.items()}})
    except Exception:          # noqa: BLE001
        pass


def reads(el, st: dict | None = None) -> dict:
    """{(row, col): the cell as the book's own digits read it}: {now, read: {digits, conf, runner, sure, off, held, cut}} or
    {now, refused: why}. {} where the book has no reader. Kept in memory and in the book's glyph folder while the table and the
    examples stay as they are."""
    from . import pin
    slug = el.ref.slug
    m = usable(slug)
    if not m:
        return {}
    st = st or el.state()
    if st.get("kind") != "table" or not st.get("rows"):
        return {}
    fp = pin.fingerprint(st)
    key = (str(el.ref), fp, st.get("version"), m.get("stamp"))
    if key in _READS:
        _READS.move_to_end(key)
        return _READS[key]
    out = None
    try:
        kept = lib.read_json(_reads_file(slug, el))
        if kept and kept.get("fp") == fp and kept.get("stamp") == m.get("stamp") and kept.get("version") == st.get("version"):
            out = {tuple(k.split("/", 1)): v for k, v in kept["cells"].items()}
            _READS[key] = out
            return out
    except Exception:          # noqa: BLE001
        out = None
    cells, _src = figure_cells(el, st)
    try:
        cut_cells(page_gray(slug, el.ref.page), cells)
        read_cells(slug, cells, m, el.ref.page)
    except Exception as e:          # noqa: BLE001  (a page that cannot be drawn: nothing is read)
        for c in cells:
            c.pop("read", None)
            c.setdefault("refused", f"the page could not be cut ({type(e).__name__})")
    out = _as_reads(cells)
    _keep(el, st, m, out)
    return out


def at(el, st: dict | None, row: str, col: str) -> dict | None:
    """One cell as the book's own digits read it (reads), or None: no reader, or no figure there."""
    try:
        return reads(el, st).get((row, col))
    except Exception:          # noqa: BLE001
        return None


def _fill(now: str, digits) -> str:
    """The figure as the table prints it with these characters at its digits and held places."""
    it = iter(digits)
    from . import pin
    main = pin.main_fig(str(now or "")).strip()
    return "".join(next(it, ch) if (ch.isdigit() or ch == "?") else ch for ch in main)


def value(r: dict | None, sure_only: bool = True) -> str | None:
    """What it gives as a reading of the cell (aligned.readings_of): the figure with the digits it is sure of. A place it is not sure
    of is '?' where the cell shows no digit or it reads another than the cell shows (a reader says which characters it could not
    make out, R113: it then says nothing of that place), and keeps the cell's digit where it reads the same, unsure (nothing rests
    on such a place: the cell shows it). None where the cell is refused, not read, or was read in a box that is not its own
    word's (a word one digit off may be the neighbour's)."""
    if not r or not r.get("read") or not r["read"].get("own", True):
        return None             # (a box that is not the cell's own word: what it reads there is said, and counts for nothing)
    rd = r["read"]
    shown = [ch for ch in _SLOT.findall(_main(r["now"]))]
    out = []
    for j, d in enumerate(rd["digits"]):
        if rd["sure"][j] == "sure" or (not sure_only and rd["sure"][j] == "leans"):
            out.append(d)
        elif j < len(shown) and shown[j] == d:
            out.append(d)
        else:
            out.append("?")
    return _fill(r["now"], out)


def _main(now: str) -> str:
    from . import pin
    return pin.main_fig(str(now or "")).strip()


def otherwise(r: dict | None) -> dict | None:
    """Where it reads another digit than the table shows, sure: {value: the figure as it reads it, at: the place, digit, runner,
    conf}; None where it reads the table's figure, is not sure of the digit that differs, or the cell is held or refused."""
    if not r or not r.get("read") or "?" in r["now"]:
        return None
    rd = r["read"]
    if len(rd["off"]) != 1 or rd["sure"][rd["off"][0]] != "sure":
        return None
    j = rd["off"][0]
    shown = _SLOT.findall(_main(r["now"]))
    return {"value": _fill(r["now"], [rd["digits"][k] if k == j else shown[k] for k in range(len(shown))]), "at": j,
            "digit": rd["digits"][j], "table": shown[j], "runner": rd["runner"][j], "conf": rd["conf"][j]}


def says(r: dict | None, m: dict | None = None) -> str | None:
    """Its words on one cell, for the cell's evidence: what it reads at each digit it reads otherwise than the table or the cell
    does not show, how sure, the next nearest, in which box; or that it reads the table's figure; or why it cannot cut the cell.
    No rate is quoted here: how often it is right where it reads against the table depends on what it reads against (context).
    None where there is nothing to say (no reader)."""
    if not r:
        return None
    if r.get("refused"):
        return f"{WHO} cannot cut this cell ({r['refused']})"
    rd = r["read"]
    shown = _SLOT.findall(_main(r["now"]))
    box = rd.get("box") or "traced"
    where = ("" if box == "traced" else f"; read in a box {box}: " + (
        "placed for this reading, the table is not pinned" if box == "traced now" else
        "the OCR's word in it is a digit off the cell's figure, so the box may be a neighbour's and this counts for nothing on record"))
    parts = []
    for j in sorted(set(rd["off"]) | set(rd["held"])):
        w = rd["sure"][j]
        what = "which the cell does not show" if j in rd["held"] else f"where the table has {shown[j]}"
        if w == "sure":
            parts.append(f"read {rd['digits'][j]} at digit [{j}], {what}, sure (next nearest {rd['runner'][j]})")
        elif w == "leans":
            parts.append(f"lean to {rd['digits'][j]} at digit [{j}], {what}, not sure (or {rd['runner'][j]})")
        else:
            parts.append(f"cannot tell digit [{j}], {what} ({rd['digits'][j]} or {rd['runner'][j]})")
    if parts:
        return f"{WHO} {'; '.join(parts)}{where}: evidence, never a decision"
    weak = [j for j, w in enumerate(rd["sure"]) if w != "sure"]
    if not weak:
        return f"{WHO} read {_fill(r['now'], rd['digits'])} as the table has it, sure of every digit{where}"
    return (f"{WHO} read {_fill(r['now'], rd['digits'])} as the table has it, not sure of digit "
            + ", ".join(f"[{j}] ({rd['digits'][j]} or {rd['runner'][j]})" for j in weak) + where)


SURENESS_BINS = (0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 1.01)
NOT_TOLD = ("unsure", "refused", "near")        # at_held: the book's own digits do not tell the digit either
CONFUSED_MIN = 5        # R138: a pair of digits counts as a confusion of this book's readers from this many places a closing sum
CONFUSED_RATE = 0.001   # fixed one digit and those readers read the other, and from this share of the places the sums fix that
#                         digit: one in a thousand is about how often a book's print itself differs from its sums at a cell (TDC:
#                         4 figures in some 3,000 accepted cells), and a record is no evidence between two digits only where the
#                         readers that made it mix them up more often than that (tabgencom, both families: 4 read as 1 at 16
#                         of 6,912 places, no other pair at more than 2; TDC: 4 as 1 at 185 of 17,000, 9 as 0 at 47)


def at_held(r: dict | None, places: list[int]) -> dict:
    """What the book's own digits say at the places a cell holds ('?'), for the rule between a sum and the readers on record
    (R138): {state, reads, lean, conf, runner, box, why}. state:

      sure      it reads a digit at every such place, sure, in the cell's own box: `reads` (what counts as a reader's reading)
      near      it reads them, sure, in a box that is not the cell's own word (it may be the neighbour's): counts for nothing
      unsure    it reads the cell and is not sure of a digit there (`lean`: what it leans to or reads nearest)
      refused   it cannot cut the cell (`why`)
      none      the book has no such reader, or the cell is no figure cell it reads

    `unsure`, `refused` and `near` (NOT_TOLD) are "this reader cannot tell it either": what backs a look that cannot tell."""
    if not r:
        return {"state": "none"}
    if r.get("refused") or not r.get("read"):
        return {"state": "refused", "why": r.get("refused") or "not cut"}
    rd = r["read"]
    if not places or any(k >= len(rd["digits"]) for k in places):
        return {"state": "refused", "why": "its digits do not line up with the cell's"}
    reads = "".join(str(rd["digits"][k]) for k in places)
    out = {"reads": None, "lean": reads, "conf": [round(float(rd["conf"][k]), 2) for k in places],
           "runner": "".join(str(rd["runner"][k]) for k in places), "box": rd.get("box") or "traced", "cut": rd.get("cut")}
    if any(rd["sure"][k] != "sure" for k in places):
        return {**out, "state": "unsure"}
    if not rd.get("own", True):
        return {**out, "state": "near"}
    return {**out, "state": "sure", "reads": reads}


def line_measured(m: dict | None, cut: str | None) -> bool:
    """Is the book's sure line, for this kind of cut, one measured on its own held-out digits (999 in 1,000 right at that
    sureness), not the floor a book too small to measure it gets? (judge df69: Mappas, at the floor, was wrong on 3 of 88
    contested digits it called sure, and both its cells of the first kind lean to the record's digit.)"""
    by = ((m or {}).get("held_out") or {}).get("by_cut") or {}
    return str((by.get(cut or "") or {}).get("line") or "").startswith("999")


def contested_words(m: dict | None) -> str:
    """How right it was, sure, where the tie-break is used: at the places another reader of the table had read another digit
    than a closing sum fixes, on pages held out (judge df69: there it is wrong about ten times as often as on all digits, so
    that is the rate to quote, not the 999 in 1,000 its line was set by). '' where the book has no such count."""
    ms = ((m or {}).get("held_out") or {}).get("misread") or {}
    n = int(ms.get("sure") or 0)
    if not n or ms.get("sure_right") is None:
        return ""
    wrong = int(ms["sure_wrong"]) if ms.get("sure_wrong") is not None else int(round(n * (1 - float(ms["sure_right"]))))
    return (f"where another reader of this book had read another digit than a closing sum fixes, it was sure at {n:,} places and "
            f"wrong at {wrong} of them (pages held out)")


def differs_now(kept: dict | None, now: dict | None) -> str | None:
    """A settlement keeps what the book's own digits read when it was made (judge df69: a reteach must not undo it in silence,
    nor leave it standing unseen). Does the reader as taught now say otherwise at the place? The words, or None: it read a
    digit, sure, and now does not read that digit so; or it was not sure, and now reads a digit, sure."""
    if not kept:
        return None
    now = now or {"state": "none"}
    if kept.get("state") == "sure" and not (now.get("state") == "sure" and now.get("reads") == kept.get("reads")):
        return f"it rests on {WHO} reading {kept.get('reads')} there, sure; as taught now: {held_words(now)}"
    if kept.get("state") == "unsure" and now.get("state") == "sure":
        return f"it rests on {WHO} not being sure there; as taught now: {held_words(now)}"
    return None


def held_words(o: dict) -> str:
    """at_held in words, for a refusal and a claim: 'the book's own digits read 4 there, sure, in the cell's own box'."""
    st = o.get("state")
    if st == "sure":
        return f"{WHO} read {o['reads']} there, sure, in the cell's own box (next nearest {o['runner']})"
    if st == "near":
        return f"{WHO} read {o['lean']} in a box {o['box']}, which may be a neighbour's: that counts for nothing"
    if st == "unsure":
        return f"{WHO} are not sure there either ({o['lean']} or {o['runner']})"
    if st == "refused":
        return f"{WHO} cannot cut the cell ({o.get('why')})"
    return "this book has no reader taught by its own digits (dig-a glyphs BOOK)"


def confusion(m: dict | None, x: str, y: str, families: list | None = None) -> dict:
    """R138: do this book's readers read digit `y` where its closing sums fix `x`? Counted at teaching (meta `confused`) over every
    digit of the cells its closing sums fix: {vision: [places, of], ocr: [...], both: [...], measured, by, words}. `both`: the
    places where the vision model and the OCR read the same other digit, which is what "on record" against a sum is.

    `measured`: the two families together read `y` for `x` at CONFUSED_MIN places or more, and at CONFUSED_RATE of the places or
    more. Then a `y` on record is no evidence between the two digits: it is what both read where the print has `x`, too. Judged
    on both families whoever has the digit on record (`by` and the single counts are said for information): one family's own
    confusions are many more pairs (the OCR alone reads 0 for 6 at 22 places of tabgencom), and where they were tried on the
    print the record held (pdf 96 imp r012, 120 exp r027). Not measured where the book was taught before this was counted, or
    the cell holds more than one digit."""
    from . import aligned
    c = (m or {}).get("confused") or {}
    out = {"x": x, "y": y, "measured": False, "by": None}
    if not c or len(str(x)) != 1 or len(str(y)) != 1 or x == y:
        return {**out, "words": "which digit this book's readers read for which is not counted (dig-a glyphs BOOK --teach counts it)" if not c else ""}
    for k in ("vision", "ocr", "both"):
        t = c.get(k) or {}
        out[k] = [int((t.get("pairs") or {}).get(f"{x}>{y}", 0)), int((t.get("n") or [0] * 10)[int(x)])]
    fams = set(families or [])
    has_vis = bool(fams & set(aligned.VISION_FAMILIES))
    by = "both" if (has_vis and aligned.OCR in fams) or not fams else "vision" if has_vis else "ocr" if aligned.OCR in fams else None
    n, of = out["both"]
    out.update(by=by, measured=bool(n >= CONFUSED_MIN and of and n / of >= CONFUSED_RATE))
    out["words"] = (f"where this book's closing sums fix {x}, the vision model and the OCR both read {y} at {n} of {of:,} places "
                    f"(counted at teaching; the vision model alone at {out['vision'][0]}, the OCR alone at {out['ocr'][0]})")
    return out


CONTEXT_KINDS = ("sum", "pair", "mends", "readings", "held")


def context(kind: str | None, m: dict | None, slug: str | None = None) -> str | None:
    """What is measured, in this book, of how often it is right where it reads against the table, for one kind of place (judge
    a8f5: the share of its sure digits right on held-out pages is no measure of that, those are the easy cells):

      sum       against a sum that closes with the table's figure only: on held-out pages arithmetic was against every such
                reading (its misread, or a print that differs from the sum); how many there were says how often it does that
      pair      the sum closes on what it reads in another of its cells too: arithmetic cannot tell
      mends     the table's figure leaves a believed sum off and the one it reads closes it
      readings  no sum says which is printed (against readings that agree with the table, or that differ)
      held      a digit the cell does not show

    Where nothing is measured it says so. Only what teaching measured is quoted (meta.json): these words are part of a cell's
    evidence, which the kept checks of every unit read (track), so they do not move with a count that changes as the book is
    worked. What the looks recorded in the book showed at such places is counted apart (tally) and said by `dig-a glyphs BOOK`."""
    if kind not in CONTEXT_KINDS:
        return None
    c = (m or {}).get("contradicts") or {}
    seen = f" What looks at such places showed in this book: dig-a glyphs {slug}." if slug else ""
    if kind == "sum":
        base = (f"Against a sum that closes with the table's figure: on this book's pages held out it read so, sure, in {c['against_sum']} "
                f"of {c['cells']:,} cells of closing sums, and arithmetic was against it in every one (its own misread, or a print that "
                "differs from the sum)." if c.get("cells") else "Against a sum that closes with the table's figure: not measured on this book.")
    elif kind == "pair":
        base = ("The sum closes on what it reads in another of its cells too: arithmetic cannot tell the two"
                + (f" (on pages held out {c['pairs']} cells stood so)." if c.get("cells") else "."))
    elif kind == "mends":
        base = "The figure it reads closes a sum the table's figure leaves off: arithmetic and this reader agree."
    elif kind == "held":
        base = "How often it is right at a digit a cell does not show is not measured on this book's held-out pages (those cells show every digit)."
    else:
        base = "No sum says which is printed here: how often it is right against the readings is not measured on this book's held-out pages."
    return base + seen


def looked(slug: str) -> dict:
    """The book's record of looks at cells it read otherwise, as last counted (tally): {kind: [showed its digit, showed the
    table's]}; {} where never counted."""
    try:
        return lib.read_json(root(slug) / "looked.json") or {}
    except Exception:          # noqa: BLE001
        return {}


def tally(slug: str, pages=None) -> dict:
    """Count, from the tables' own records, what the looks at the print showed where it read otherwise than the table, by kind of
    place, and keep it (looked.json) for `dig-a glyphs BOOK` (never read by a cell's evidence: context):

      showed its digit       a correction made after a look (`fix --seen`) that changed one digit to the one it reads there, sure:
                             before the fix it read against the table, and the print was as it read
      showed the table's     a look recorded on the cell that reads the figure the table holds (confirmed, settled as printed,
                             corrected to it) where it reads another digit there, sure

    The kind is that of the place before the look: in a sum that closed with the table's figure (`sum`), in one the table's
    figure left off (`mends`), or in none (`readings`). Reads no page: only kept reads (warm, the sweep) are counted."""
    from . import aligned, pin, typed as T
    from .element import all_elements
    m = usable(slug)
    out = {k: [0, 0] for k in ("sum", "mends", "readings")}
    if not m:
        return out
    F = numfmt.of(slug)
    for el in all_elements(m["slug"], pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
            if st.get("kind") != "table" or st.get("retired") or not st.get("rows"):
                continue
            kept = lib.read_json(_reads_file(m["slug"], el))
            if not (kept and kept.get("stamp") == m.get("stamp") and kept.get("version") == st.get("version")):
                continue
            rs = {tuple(k.split("/", 1)): v for k, v in kept["cells"].items()}
            lk = aligned.looks(el, st)
            fixes = {}
            for e in el.events():
                if e.get("event") == "correct" and str(e.get("seen") or "").strip() and e.get("row") and e.get("col"):
                    fixes[(e["row"], e["col"])] = e
            def kind_of(row, col, text):
                """The kind of place the cell was with `text` in it."""
                st2 = dict(st, rows={**st["rows"], row: {**st["rows"][row], col: text}})
                op: list = []
                cl = _equations(el, st2, F, op)
                if any((r, c) == (row, col) for items in cl for r, c, _f, _t in items):
                    return "sum"
                if any((r, c) == (row, col) for items, _t in op for r, c, _f, _t2 in items):
                    return "mends"
                return "readings"
            for (row, col), r in rs.items():
                rd = r.get("read")
                now = r.get("now") or ""
                if not rd or "?" in now:
                    continue
                e = fixes.get((row, col))
                o = otherwise(r)
                if o and lk.get((row, col)) and (lk[(row, col)].get("value") == now or printed.same_number(str(lk[(row, col)].get("value") or ""), now, F)):
                    out[kind_of(row, col, now)][1] += 1          # someone looked and read the table's figure; it reads another, sure
                elif e and not rd["off"] and str(e.get("after")) == now:
                    a_, b_ = pin.dg(pin.main_fig(str(e.get("before") or ""))), pin.dg(pin.main_fig(now))
                    d = [j for j in range(len(b_)) if len(a_) == len(b_) and a_[j] != b_[j]]
                    if len(d) == 1 and rd["sure"][d[0]] == "sure" and "?" not in str(e.get("before")):
                        out[kind_of(row, col, str(e["before"]))][0] += 1      # the look changed the digit to the one it reads, sure
        except Exception:          # noqa: BLE001
            continue
    try:
        if pages is None:
            root(m["slug"]).mkdir(parents=True, exist_ok=True)
            lib.write_json(root(m["slug"]) / "looked.json", dict(out, at=lib.now()))
    except Exception:          # noqa: BLE001
        pass
    return out


# ---- the sweep ---------------------------------------------------------------------------------------------------------------------

def _looked(el, st: dict) -> dict:
    from . import aligned
    try:
        return aligned.looks(el, st)
    except Exception:          # noqa: BLE001
        return {}


def table_findings(el, st: dict, leans: bool = False) -> list[dict]:
    """The figures of one table the book's own digits read otherwise than it holds (sure; with `leans`, those it leans to as well),
    and the held digits it reads: [{ref, row, col, now, reads, at, digit, runner, conf, word, kind, readers, sums, doubts, looked,
    look}]. kind: 'held' (a digit the cell does not show), 'mends' (in a believed sum that fails with the table's figure and closes
    with the one it reads), 'pair' (in a sum that closes, and closes as well on what it reads in another of the sum's cells), 'sum'
    (in a sum that closes with the table's figure only), 'agreed' (every reading of the cell agrees with the table), 'differ' (a
    reading of the cell reads as it does), 'alone' (no reading of the cell kept)."""
    from . import aligned, pin, settles, typed as T
    rs = reads(el, st)
    if not rs:
        return []
    F = numfmt.of(el.ref.slug, el.ref)
    cand = {}
    for (row, col), r in rs.items():
        rd = r.get("read")
        if not rd:
            continue
        for j in sorted(set(rd["off"]) | set(rd["held"])):
            w = rd["sure"][j]
            if w == "sure" or (leans and w == "leans"):
                cand[(row, col)] = (r, j, w)
                break
    keys = [(rc, r) for rc, r in rs.items() if r.get("raised")]
    if not cand and not keys:
        return []
    failing: list = []
    eqs = _equations(el, st, F, failing)
    by_cell, open_by = collections.defaultdict(list), collections.defaultdict(list)
    for items in eqs:
        for r_, c_, _f, _t in items:
            by_cell[(r_, c_)].append(items)
    for items, tot in failing:
        for r_, c_, _f, _t in items:
            open_by[(r_, c_)].append((items, tot))
    said = _readers_said(el, st, F)
    bx, _src = boxes(el, st)
    looked = _looked(el, st)
    dpi = settles.untold_dpi(el.ref.slug, el.ref.page)
    doubts = collections.defaultdict(list)
    for i in st["issues"].values():
        if i.get("open") and i.get("row") and i.get("col"):
            doubts[(i["row"], i["col"])].append(i["id"])
    out = []
    for (row, col), (r, j, w) in cand.items():
        rd = r["read"]
        now = r["now"]
        shown = _SLOT.findall(_main(now))
        reads_ = _fill(now, [rd["digits"][k] if k == j else shown[k] for k in range(len(shown))])
        tok = (bx.get((row, col)) or {})
        readers = list(said.get((row, col), []))
        ocr = pin.dg(tok.get("token") or "") if tok.get("how") in ("token", "crop") else ""
        mine, tab = pin.dg(reads_), pin.dg(now)
        f = {"ref": f"{el.ref}/{row}/{col}", "row": row, "col": col, "now": now, "reads": reads_, "at": j, "digit": rd["digits"][j],
             "runner": rd["runner"][j], "conf": rd["conf"][j], "word": w, "cut": rd["cut"], "box": rd.get("box") or "traced",
             "own_box": bool(rd.get("own", True)), "doubts": doubts.get((row, col), []),
             "readers": {"table": sum(1 for x in readers if x == tab), "as_it_reads": sum(1 for x in readers if x == mine),
                         "other": sum(1 for x in readers if x not in (tab, mine)), "ocr": tok.get("token") if ocr else None},
             "sums": [], "look": f"dig-a view {el.ref}/{row}/{col} --dpi {dpi}"}
        lk = looked.get((row, col))
        if lk and (lk.get("value") == now or printed.same_number(str(lk.get("value") or ""), now, F)):
            f["looked"] = f"{lk.get('by')} looked at the print and read {now} ({lk.get('how')})"
            f["looked_at"], f["looked_by_person"] = lk.get("at"), "person" in str(lk.get("how") or "")
        if j in rd["held"]:
            f["kind"] = "held"
        else:
            pair = None
            for items in by_cell.get((row, col), []):
                # what it reads otherwise, sure, in the sum's other cells: does the sum close on those figures too?
                others = []
                for r_, c_, fc, t in items:
                    o = otherwise(rs.get((r_, c_))) if (r_, c_) != (row, col) else None
                    if o:
                        others.append((r_, c_, fc, t, o["value"]))
                me = next(((r_, c_, fc, t, reads_) for r_, c_, fc, t in items if (r_, c_) == (row, col)), None)
                total = next((f"{r_}/{c_}" for r_, c_, fc, _t in items if fc > 0), "")
                hit = None
                for n_ in range(min(len(others), 5), 0, -1) if me else ():
                    for sub in itertools.combinations(others, n_):
                        tot = 0.0
                        for _r, _c, fc, t, v in (me, *sub):
                            a_, b_ = aligned._num(t, F), aligned._num(v, F)
                            tot = None if a_ is None or b_ is None or tot is None else tot + fc * (b_ - a_)
                        if tot is not None and abs(tot) < 1e-6:
                            hit = sub
                            break
                    if hit:
                        break
                f["sums"].append({"total": total, "lines": sum(1 for x in items if x[2] < 0),
                                  "with": [{"cell": f"{r_}/{c_}", "table": t, "reads": v} for r_, c_, _fc, t, v in (hit or [])]})
                pair = pair or hit
            for items, tot in open_by.get((row, col), []):      # a believed sum that fails with the table's figure and closes with this one
                fc, t = next((fc, t) for r_, c_, fc, t in items if (r_, c_) == (row, col))
                a_, b_ = aligned._num(t, F), aligned._num(reads_, F)
                if a_ is not None and b_ is not None and abs(tot + fc * (b_ - a_)) < 1e-6:
                    f["mends"] = {"total": next((f"{r_}/{c_}" for r_, c_, f2, _t in items if f2 > 0), ""), "off": round(abs(tot), 6),
                                  "lines": sum(1 for x in items if x[2] < 0)}
                    break
            f["kind"] = ("mends" if f.get("mends") else "pair" if pair else "sum" if f["sums"] else
                         "agreed" if readers and f["readers"]["as_it_reads"] == 0 and f["readers"]["other"] == 0 and (not ocr or ocr == tab)
                         else "differ" if readers or ocr else "alone")
        out.append(f)
    for (row, col), r in keys:          # a raised, smaller character before the full-size digits: a footnote key read as a digit?
        lk = looked.get((row, col))
        f = {"ref": f"{el.ref}/{row}/{col}", "row": row, "col": col, "now": r["now"], "reads": None, "at": 0, "digit": None, "runner": None,
             "conf": 0.0, "word": "sure", "cut": None, "kind": "key", "raised": r["raised"], "doubts": doubts.get((row, col), []),
             "readers": {"table": 0, "as_it_reads": 0, "other": 0, "ocr": (bx.get((row, col)) or {}).get("token")}, "sums": [],
             "look": f"dig-a view {el.ref}/{row}/{col} --dpi {dpi}"}
        if lk and (lk.get("value") == r["now"] or printed.same_number(str(lk.get("value") or ""), r["now"], F)):
            f["looked"] = f"{lk.get('by')} looked at the print and read {r['now']} ({lk.get('how')})"
        out.append(f)
    return out


def finding_line(f: dict) -> str:
    """One finding in words: what the table holds, what the book's own digits read, what the other evidence says, what to look at."""
    rd = f["readers"]
    if f["kind"] == "key":
        return (f"{f['ref']}  table {f['now']}  {f['raised']} raised, smaller character{'s' * (f['raised'] > 1)} before the full-size "
                f"digits, one digit fewer at full size than the table has: a footnote key read as the figure's first digit?"
                + (f"  | the OCR's word '{rd['ocr']}'" if rd.get("ocr") else "") + (f"  | open: {', '.join(f['doubts'])}" if f["doubts"] else "")
                + (f"  | {f['looked']}" if f.get("looked") else "") + f"  | look: {f['look']}")
    who = []
    if rd["table"]:
        who.append(f"{rd['table']} reading{'s' * (rd['table'] > 1)} as the table")
    if rd["as_it_reads"]:
        who.append(f"{rd['as_it_reads']} as it reads")
    if rd["other"]:
        who.append(f"{rd['other']} another figure")
    if rd.get("ocr"):
        who.append(f"the OCR's word '{rd['ocr']}'")
    sums = ""
    for s in f["sums"][:2]:
        if s["with"]:
            sums += (f"; the sum to {s['total']} closes with the table's figures, and closes as well with {f['reads']} here and "
                     + " and ".join(f"{x['reads']} at {x['cell']} (table {x['table']})" for x in s["with"])
                     + ", which it reads there too: a line and its total misread alike close a sum")
        else:
            sums += f"; the sum to {s['total']} ({s['lines']} lines) closes with {f['now']} and not with {f['reads']}: the print may differ from the arithmetic, or it misreads"
    if f.get("mends"):
        x = f["mends"]
        sums += (f"; the sum to {x['total']} ({x['lines']} lines) is off by {x['off']:g} with the table's figure and closes with {f['reads']}")
    held = f["kind"] == "held"
    return (f"{f['ref']}  table {f['now']}  {'reads' if f['word'] == 'sure' else 'leans to'} "
            + (f"{f['digit']} at the digit the cell does not show ([{f['at']}])" if held else f"{f['reads']} ([{f['at']}] {f['digit']}")
            + ("" if held else ")") + f", {f['word']} {f['conf']:.2f}, next nearest {f['runner']}, box {f.get('box') or 'traced'}"
            + (f"  | {', '.join(who)}" if who else "  | no reading of the cell kept") + sums
            + (f"  | open: {', '.join(f['doubts'])}" if f["doubts"] else "")
            + (f"  | {f['looked']}" if f.get("looked") else "") + f"  | look: {f['look']}")


def _sweep_page(args):
    """A worker: the figure cells of one page's tables, cut (not read: the reading is done once, in the caller)."""
    from .element import all_elements
    slug, page = args
    out = []
    try:
        g = None
        for el in all_elements(slug, pages=[page]):
            st = el.state()
            if st.get("kind") != "table" or st.get("retired") or not st.get("rows") or working_copy(el.ref.element):
                continue
            cells, _src = figure_cells(el, st)
            if not cells:
                continue
            if g is None:
                g = page_gray(slug, page)
            cut_cells(g, cells)
            out.append((str(el.ref), cells))
    except Exception:          # noqa: BLE001
        pass
    return page, out


def warm(slug: str, pages=None, workers: int | None = None, say=None) -> int:
    """Read every table of these pages (all the book's) whose reads are not kept yet, and keep them, so that the evidence and the
    sweep find them made: the pages are cut side by side, the reading is done here. Returns how many tables were read."""
    with _threads(_workers(workers)):
        return _warm(slug, pages, workers, say)


def _warm(slug: str, pages=None, workers: int | None = None, say=None) -> int:
    from concurrent.futures import ProcessPoolExecutor
    from . import pin
    from .element import Element, all_elements
    m = usable(slug)
    if not m:
        return 0
    slug = m["slug"]
    use = [p for p in _table_pages(slug) if pages is None or p in set(pages)]
    todo = []
    for p in use:                       # a page whose tables all have their reads kept is not cut again
        try:
            for el in all_elements(slug, pages=[p]):
                st = el.state()
                if st.get("kind") != "table" or st.get("retired") or not st.get("rows"):
                    continue
                kept = lib.read_json(_reads_file(slug, el))
                if not (kept and kept.get("fp") == pin.fingerprint(st) and kept.get("stamp") == m.get("stamp")
                        and kept.get("version") == st.get("version")):
                    todo.append(p)
                    break
        except Exception:          # noqa: BLE001
            todo.append(p)
    workers = _workers(workers)
    n = 0

    def take(tabs):
        nonlocal n
        for ref, cells in tabs:
            el = Element(lib.Ref.parse(ref))
            st = el.state()
            read_cells(slug, cells, m, el.ref.page)
            _keep(el, st, m, _as_reads(cells))
            n += 1
    if workers > 1 and len(todo) > 3:
        with ProcessPoolExecutor(min(workers, len(todo))) as pool:
            for k, (_page, tabs) in enumerate(pool.map(_sweep_page, [(slug, p) for p in todo], chunksize=2)):
                take(tabs)
                if say and (k + 1) % 50 == 0:
                    say(f"  {k + 1} of {len(todo)} pages read")
    else:
        for p in todo:
            take(_sweep_page((slug, p))[1])
    if pages is None:
        tally(slug)
    return n


KIND_ORDER = {"mends": 0, "pair": 1, "agreed": 2, "sum": 3, "differ": 4, "alone": 5, "held": 6, "key": 7}
KIND_WORDS = {"mends": "in a sum that fails with the table's figure and closes with the one it reads",
              "pair": "in a sum that closes, and closes as well on what it reads in another of the sum's cells",
              "key": "a raised, smaller character stands before the digits, and one digit fewer is of full size than the table has",
              "sum": "in a sum that closes with the table's figure only",
              "agreed": "every reading of the cell agrees with the table",
              "differ": "a reading of the cell reads as it does, or another figure",
              "alone": "no reading of the cell is kept beside the table's figure",
              "held": "a digit the cell does not show"}


def sweep(slug: str, pages=None, leans: bool = False, workers: int | None = None, say=None) -> list[dict]:
    """The figures of these pages (all the book's) it reads otherwise than the table holds, and the held digits it reads, the most
    sure first. Evidence only: nothing is written but its own kept reads."""
    from .element import all_elements
    m = usable(slug)
    if not m:
        return []
    slug = m["slug"]
    ps = [p for p in _table_pages(slug) if pages is None or p in set(pages)]
    if len(ps) > 3:
        warm(slug, ps, workers, say)
    out = []
    for el in all_elements(slug, pages=set(ps)):
        try:
            st = el.state()
            if st.get("kind") != "table" or st.get("retired") or not st.get("rows") or working_copy(el.ref.element):
                continue
            out += table_findings(el, st, leans)
        except Exception:          # noqa: BLE001
            continue
    out.sort(key=lambda f: (f["word"] != "sure", -f["conf"]))
    return out


def items(slug: str, pages=None) -> list[dict]:
    """R64 catch-up, as the refresh list's add() arguments, per table of these pages: the figures the book's own digits read
    otherwise and are sure of, that nobody looked at since the book has this reader. A look recorded on the cell that reads the
    table's figure takes it off the list when it was made after the book's reader was first taught (it had this evidence), or by
    a person; a look made before (tdc-fr-1867-1876-p1 pdf 24 r003/1876: 1,219 corrected to 1,249 "after a look" to close a sum
    that 4,840 for 4,810 closes too) is said in the line and the cell is listed once more. Nothing is refused at hand-in for it:
    each is a place to look, right or wrong on the print."""
    from . import settles
    from .element import all_elements
    from .items import working
    m = usable(slug)
    if not m:
        return []
    first = str(m.get("first") or m.get("at") or "")

    def off(f):
        return bool(f.get("looked")) and (f.get("looked_by_person") or str(f.get("looked_at") or "") >= first)
    out = []
    for el in all_elements(slug, pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
            if st.get("kind") != "table" or not st.get("base") or st.get("retired") or not st.get("rows") or working(el, st):
                continue
            fs = [f for f in table_findings(el, st) if f["kind"] not in ("held", "key") and not off(f)]
        except Exception:          # noqa: BLE001
            continue
        try:            # R138: settlements that rest on what the book's own digits read, where the reader as taught now says otherwise
            lapsed = []
            rs_now = None
            for i in st["issues"].values():
                r_, c_ = i.get("row"), i.get("col")
                kept = next((k for x in (i.get("settles") or []) if isinstance(x, dict)
                             for k in (x.get("own") or (x.get("nobody") or {}).get("own"),) if isinstance(k, dict) and k.get("state")), None)
                if not (i.get("open") and r_ and c_ and kept):
                    continue
                rs_now = reads(el, st) if rs_now is None else rs_now
                at_ = [k for k, ch in enumerate(re.findall(r"[\d?]", str((st["rows"].get(r_) or {}).get(c_) or ""))) if ch == "?"]
                why = differs_now(kept, at_held(rs_now.get((r_, c_)), at_))
                if why:
                    lapsed.append((f"{r_}/{c_}", f"{i['id']} {r_}/{c_} '{st['rows'][r_][c_]}' to use {i.get('use')}: {why}"))
            if lapsed:
                dpi = settles.untold_dpi(slug, el.ref.page)
                out.append(dict(kind="glyphs", where=str(el.ref),
                                what=f"{len(lapsed)} settlements rest on what the book's own digits read when they were made, and the "
                                     "reader as taught now says otherwise (they still stand on what was read then, kept on the claim): "
                                     + "; ".join(x for _c, x in lapsed[:3]) + (" …" if len(lapsed) > 3 else ""),
                                fix=f"look at each on a crop (dig-a view {el.ref}/ROW/COL --dpi {dpi}) and decide it again with what you "
                                    "see (dig-a decide …/ROW/COL --issue iNNN --use … --settled-by … --crop \"DPI:[k]=d|? …\"): the new "
                                    "decision rests on the reader as it is now, or on your look",
                                cells=[c for c, _x in lapsed], every=[x for _c, x in lapsed], show_every=True))
        except Exception:          # noqa: BLE001
            pass
        if not fs:
            continue
        fs.sort(key=lambda f: (KIND_ORDER.get(f["kind"], 9), -f["conf"]))
        said = [f"{f['row']}/{f['col']} {f['now']} read {f['reads']} ({KIND_WORDS[f['kind']]}"
                + ("; looked at before the book had this reader, the look read the table's figure" if f.get("looked") else "") + ")" for f in fs]
        dpi = settles.untold_dpi(slug, el.ref.page)
        out.append(dict(kind="glyphs", where=str(el.ref),
                        what=f"{len(fs)} figures the book's own digits (a reader taught by its closing sums) read otherwise, sure: "
                             + "; ".join(said[:4]) + (" …" if len(said) > 4 else ""),
                        fix=f"look at each on a crop (dig-a view {el.ref}/ROW/COL --dpi {dpi}); dig-a glyphs {el.ref}/ROW/COL says what it "
                            "reads digit by digit. The print shows the table's figure: record the look (dig-a confirm …/ROW/COL "
                            "--no-doubt --seen \"what the crop shows\"), it is off the list. The print shows the other figure: "
                            "dig-a fix …/ROW/COL --to … --seen \"what the crop shows\" (in a sum that closes on both, its other cell "
                            "too). It cannot be told: dig-a hold …/ROW/COL with what is seen. The reader is evidence, never a decision",
                        cells=[f"{f['row']}/{f['col']}" for f in fs], every=said, show_every=True))
    return out
