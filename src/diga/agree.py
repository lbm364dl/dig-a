"""Two readers on bands: a figure is settled where they agree and its line is confirmed on the page (R116).

Two independent readers (the vision model and a local OCR model of another family) read the same table in bands with the header
(`dig-a reread REF --bands 12 --second paddle-vl`). Agreement alone is not enough: both readers see the same strip, and on a
curved page, at a strip's cut edge or on a table with no labels they put the same figures on the same wrong line (trial of
2026-11-20: most of the 0.8–1.0% of agreed figures still wrong). So a figure is settled only when

- both readers give it alike (the same characters, points, commas and sign: a separator that differs is a difference, R108);
- its line is confirmed on the page for at least one of them, and no evidence puts it on another line:
  - **on its line**: the rough layer prints the figure on its label's line (slips.measure: labels found down the page, the figures'
    height fitted against them);
  - **its line held**: another figure of the same line is on its label's line, none is off, and the column in its strip holds as
    many figures as the page prints there;
  - **counted**: for each reader, the column in its strip holds as many figures as the page prints in that column there;
  - **off**: the rough layer finds the figure on another row's line (a reader that says on and one that says off: on wins);
  - **seam**: the strip's top seam shows a slip (a line both strips name alike, whose figures one strip gives to another of the
    shared lines): its first lines are not confirmed, whatever the rest says (iia-1938-39 pdf 236, a curved page);
- and no sum of the table, over the settled figures, fails where it takes part (censo-ejidal-mx-1935 pdf 203: both readers read
  an italic 9 as 0 in a total).

Everything else goes to the readers on a crop (`dig-a crossread`), then to an agent's or a person's eye. This says where to look,
never what to write; nothing is written here.

Measured on the trial's 15 tables (3,902 figures, docs/readers.md "Two readers on bands"): agreement alone settles 86.3% with 0.86%
of them wrong; with the line check 80.0% with 0.35% wrong.
"""
from __future__ import annotations

import difflib
import re
import statistics

from . import checks, pdf, slips
from .element import label_of

SEAM_ROWS = None       # a seam that slipped leaves the strip below it unconfirmed: this many of its lines (None: all; a slip at the
#                        cut runs on down the strip on a curved page, iia-1938-39 pdf 236, and Mappas 1841 pdf 16)
_SPACE = re.compile(r"[\s   ]+")
_DASH = re.compile(r"^[—–‒―−-]+$")
_DOTS = re.compile(r"^[.…·]{2,}$|^…$")


def norm(v) -> str:
    """A cell as two readers must both give it: spaces out, one dash, one leader; markup a reader adds (*…*, **…**) out.
    Points, commas, signs, parentheses and keys stay: a difference there is a difference (R108)."""
    v = str(v or "").strip()
    v = re.sub(r"(?<!\S)\*{1,2}(\S.*?\S|\S)\*{1,2}(?!\S)", r"\1", v)
    v = re.sub(r"</?(sup|sub|b|i)>", "", v)
    v = _SPACE.sub("", v)
    if _DASH.match(v):
        return "-"
    if _DOTS.match(v):
        return "…"
    return v.replace("−", "-")


def is_figure(v, fmt=None) -> bool:
    n = norm(v)
    return bool(re.search(r"\d", n)) and not re.search(r"[^\W\d_]{2}", n)


def figure_columns(cols: list[dict], rows: list[dict], fmt=None) -> list[str]:
    """The columns that hold figures (most of their filled cells are figures), the label column apart."""
    out = []
    for c in cols[1:]:
        vals = [r["cells"].get(c["id"]) for r in rows if norm(r["cells"].get(c["id"]))]
        if vals and sum(is_figure(v, fmt) for v in vals) * 2 >= len(vals):
            out.append(c["id"])
    return out


# ---- pairing the two readers' lines ---------------------------------------------------------------------------------------------

def _letters(s: str) -> str:
    return slips._letters(re.sub(r"\]\([^)]*\)", "]", s or ""))


def pair_rows(cols: list[dict], a: list[dict], b: list[dict], figcols: list[str], fmt=None) -> dict[str, str]:
    """Reader B's line for each of reader A's lines ({a_row: b_row}): a monotone alignment that maximises the figures the two
    give alike, labels counting where both give one (a local OCR model's labels are poor: its figures pair the lines)."""
    def score(x, y):
        s = 0.0
        for c in figcols:
            u, v = norm(x["cells"].get(c)), norm(y["cells"].get(c))
            if u and v and u == v and re.search(r"\d", u):
                s += 1.0
        la, lb = _letters(label_of(cols, x["cells"], fmt)), _letters(label_of(cols, y["cells"], fmt))
        if len(la) >= 3 and len(lb) >= 3:
            s += 1.0 if difflib.SequenceMatcher(None, la, lb).ratio() >= 0.8 else 0.0
        return s
    n, m = len(a), len(b)
    D = [[0.0] * (m + 1) for _ in range(n + 1)]
    P = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = score(a[i - 1], b[j - 1])
            opts = (D[i - 1][j - 1] + s if s > 0 else -1.0, D[i - 1][j], D[i][j - 1])
            k = max(range(3), key=lambda t: opts[t])
            D[i][j], P[i][j] = opts[k], k
    out, i, j = {}, n, m
    while i > 0 and j > 0:
        k = P[i][j]
        if k == 0:
            out[a[i - 1]["id"]] = b[j - 1]["id"]
            i, j = i - 1, j - 1
        elif k == 1:
            i -= 1
        else:
            j -= 1
    return out


def pair_columns(a: dict, b: dict) -> dict[str, str]:
    """Reader B's column for each of reader A's ({a_col: b_col}): the same columns when both have as many (a reading in bands is
    told the table's columns); else a monotone alignment that maximises the figures the two columns share (a local OCR model finds
    its own columns, and may split or merge one); the label columns go together."""
    ca, cb = a["columns"], b["columns"]
    if len(ca) == len(cb):
        return {x["id"]: y["id"] for x, y in zip(ca, cb)}
    from collections import Counter

    def bag(rd, c):
        return Counter(v for v in (norm(r["cells"].get(c)) for r in rd["rows"]) if re.search(r"\d", v))
    ba, bb = [bag(a, c["id"]) for c in ca], [bag(b, c["id"]) for c in cb]
    n, m = len(ca), len(cb)

    def sc(i, j):
        return 1 if i == 0 and j == 0 else (0 if i == 0 or j == 0 else sum((ba[i] & bb[j]).values()))
    D = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            s = sc(i, j)
            D[i][j] = max(D[i + 1][j], D[i][j + 1], D[i + 1][j + 1] + s if s else -1)
    out, i, j = {}, 0, 0
    while i < n and j < m:
        s = sc(i, j)
        if s and D[i][j] == D[i + 1][j + 1] + s:
            out[ca[i]["id"]] = cb[j]["id"]
            i, j = i + 1, j + 1
        elif D[i][j] == D[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


# ---- is a reader's figure on its printed line? ------------------------------------------------------------------------------------

def column_places(cols: list[dict], rows: list[dict], figcols: list[str], words: list[dict]) -> dict[str, tuple[float, float]]:
    """Each figure column's middle and width on the page, from the reader's figures found once on the rough layer."""
    out = {}
    for c in figcols:
        xs = []
        for r in rows:
            d = re.sub(r"\D", "", norm(r["cells"].get(c)))
            if len(d) >= 3:
                ps = pdf._value_places(words, d)
                if len(ps) == 1:
                    xs.append(((ps[0]["box"][0] + ps[0]["box"][2]) / 2, ps[0]["box"][2] - ps[0]["box"][0]))
        if len(xs) >= 3:
            out[c] = (statistics.median(x for x, _ in xs), statistics.median(w for _, w in xs))
    return out


def printed_in(words: list[dict], place: tuple[float, float], top: float, bot: float, pitch: float) -> int:
    """How many printed lines carry a figure in a column's strip between two heights."""
    mid, wid = place
    ys = sorted(w["y"] for w in words if top <= w["y"] <= bot and abs((w["box"][0] + w["box"][2]) / 2 - mid) <= max(0.6 * wid, 6)
                and re.search(r"\d", w["text"]) and not re.search(r"[^\W\d_]{2}", w["text"]))
    n, first = 0, None
    for y in ys:
        if first is None or y - first > 0.5 * pitch:
            n += 1
            first = y
    return n


def placement(rd: dict, words: list[dict] | None, fmt=None, box=None, overlap: int = 2) -> dict:
    """Where reader `rd`'s figures sit on the page: {(row, col): (state, why)}, state 'on' (its line confirmed), 'off' (on another
    line, or a seam slipped above it) or None (not told). A banded reading (method.bands with rows_from, the strips' figures and
    the seams' slips: bands.read) is also checked strip by strip; any other reading by the rough layer alone."""
    cols, rows = rd["columns"], rd["rows"]
    figcols = figure_columns(cols, rows, fmt)
    out: dict = {}
    if not words:
        return out
    st = slips.as_table(rd)
    m = slips.measure(st, words, fmt, box)
    pitch = m.get("pitch") or 10.0
    shift = {k: f["shift"] for k, f in m["figs"].items()}
    bands = (rd.get("method") or {}).get("bands") or {}
    src = bands.get("rows_from") or []
    strips = bands.get("strips") or []
    slipped = {s["strip"] for s in bands.get("seams") or [] if s.get("slips")}
    places = column_places(cols, rows, figcols, words) if strips else {}
    counted: dict = {}          # (strip, col) -> (figure lines the page prints there, figures the reader gave there)
    head = bands.get("head")
    for k, s in enumerate(strips, start=1):
        if not s.get("box") or "figures" not in s:
            continue
        top = max(s["box"][1], head[3]) if k == 1 and head else s["box"][1]      # the first strip holds the heads (years …)
        for c in figcols:
            if c in places and c in s["figures"]:
                counted[(k, c)] = (printed_in(words, places[c], top, s["box"][3], pitch), s["figures"][c])
    for i, r in enumerate(rows):
        k, pos = (src[i] if i < len(src) and src[i] else (None, None))
        here = {c: shift.get((r["id"], c)) for c in figcols}
        anchored = any(v == 0 for v in here.values()) and not any(v not in (None, 0) for v in here.values())
        for c in figcols:
            if not is_figure(r["cells"].get(c), fmt):
                continue
            if k in slipped and pos is not None and (SEAM_ROWS is None or pos < overlap + SEAM_ROWS):
                out[(r["id"], c)] = ("off", f"strip {k}'s top seam slipped")
                continue
            sh = here[c]
            cnt = counted.get((k, c)) if k else None
            if sh == 0:
                out[(r["id"], c)] = ("on", "on its label's line")
            elif sh is not None:
                out[(r["id"], c)] = ("off", f"printed {abs(sh)} line{'s' * (abs(sh) > 1)} {'below' if sh > 0 else 'above'}")
            elif anchored and not (cnt and cnt[0] > cnt[1]):     # held, unless the strip lost a figure of this column
                out[(r["id"], c)] = ("on", "its line held by another figure of it")
            elif cnt and cnt[0] == cnt[1]:
                out[(r["id"], c)] = ("counted", f"strip {k} holds as many figures in this column as the page prints")
            else:
                out[(r["id"], c)] = (None, "line not told")
    return out


def _placed(sa, sb) -> tuple[bool, str]:
    """Is a figure both readers give alike on its line? On for one of them and off for none (on wins over a lone off of the
    rough layer, never over a slipped seam); or counted for both."""
    states = [s for s in (sa, sb) if s]
    seam = [w for s, w in states if s == "off" and "seam" in w]
    if seam:
        return False, seam[0]
    if any(s == "on" for s, _ in states):
        return True, next(w for s, w in states if s == "on")
    if any(s == "off" for s, _ in states):
        return False, next(w for s, w in states if s == "off")
    if sa and sb and sa[0] == "counted" and sb[0] == "counted":
        return True, "counted in both readers' strips"
    return False, "line not confirmed"


# ---- the comparison -------------------------------------------------------------------------------------------------------------

def compare(a: dict, b: dict, words: list[dict] | None, fmt=None, box=None, overlap: int = 2, sums: bool = True,
            lines: bool = True) -> dict:
    """Readers A and B of one table (readings as stored: columns, rows, method). Returns {"cells": {(row, col): {"state", "a",
    "b", "why"}}, "count": {state: n}, "pairs": {a_row: b_row}} with rows and columns of reading A; state is 'settled' (alike, line
    confirmed, no failing sum), 'unplaced' (alike, line not confirmed), 'sum' (alike, in a failing sum), 'differ', 'one' (one
    reader only)."""
    cols = a["columns"]
    bcol = pair_columns(a, b)
    bm = dict(b.get("method") or {})
    if bm.get("bands"):             # reader B's strips counted by its own columns: carried over to A's
        bb = dict(bm["bands"])
        bb["strips"] = [dict(s, figures={c: s["figures"][bcol[c]] for c in bcol if bcol[c] in s["figures"]}) if "figures" in s else s
                        for s in bb.get("strips") or []]
        bm["bands"] = bb
    b = dict(b, columns=cols, method=bm, rows=[{"id": r["id"], "cells": {c["id"]: (r["cells"].get(bcol[c["id"]], "") if c["id"] in bcol
                                                                                   else "") for c in cols}} for r in b["rows"]])
    figcols = figure_columns(cols, a["rows"], fmt)
    pairs = pair_rows(cols, a["rows"], b["rows"], figcols, fmt)
    brows = {r["id"]: r for r in b["rows"]}
    pa, pb = placement(a, words, fmt, box, overlap), placement(b, words, fmt, box, overlap)
    out: dict = {}
    for r in a["rows"]:
        rb = brows.get(pairs.get(r["id"]))
        for c in figcols:
            va, vb = r["cells"].get(c), (rb["cells"].get(c) if rb else None)
            fa, fb = is_figure(va, fmt), is_figure(vb, fmt)
            if not fa and not fb:
                continue
            cell = {"a": va, "b": vb}
            if fa and fb and norm(va) == norm(vb):
                ok, why = _placed(pa.get((r["id"], c)), pb.get((rb["id"], c))) if lines else (True, "alike (line not checked)")
                cell.update(state="settled" if ok else "unplaced", why=why)
            elif fa and fb:
                cell.update(state="differ", why="the readers differ")
            else:
                cell.update(state="one", why=f"only reader {'A' if fa else 'B'} gives a figure")
            out[(r["id"], c)] = cell
    if sums:
        held = {k for k, v in out.items() if v["state"] != "settled"}
        st = {"columns": cols, "rows": {r["id"]: {c["id"]: ("?" if (r["id"], c["id"]) in held else norm(r["cells"].get(c["id"])))
                                                  for c in cols} for r in a["rows"]}, "roles": {}, "spans": {}}
        for rel in checks.table_sums(st, fmt):
            for bad in rel.get("bad") or []:
                if rel["axis"] == "rows":
                    cells = [(rel["total"], bad["col"])] + [(m, bad["col"]) for m in rel["members"]]
                else:
                    cells = [(bad["row"], rel["total"])] + [(bad["row"], m) for m in rel["members"] if isinstance(m, str)]
                said = f"a sum fails: {bad['row']}/{bad['col']} printed {bad['printed']}, the lines add to {bad['sum']}"
                for k in cells:
                    if k in out and out[k]["state"] == "settled":
                        out[k].update(state="sum", why=said)
    count: dict = {}
    for v in out.values():
        count[v["state"]] = count.get(v["state"], 0) + 1
    return {"cells": out, "count": count, "pairs": pairs, "figure_columns": figcols}
