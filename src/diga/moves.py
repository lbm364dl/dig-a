"""R119: what an agent moves, it says per cell. Moving a reader's figures to another cell (another column of its line, another line,
a part of a merged cell) is a command that records each move: from where, to where, from which reading, and the diagnosis it answers
(`dig-a move`; `dig-a slips --move` is its case for a slip doubt). A whole import is not the way to move figures: `import` refuses a
file that takes readers' figures to another line than any reader read them on, and says and doubts one put in another column of its
line (`moved_by_import`, `refused`, `refusal`, `said`, `raise_doubts`).

What a move needs (as `slips --move`, R115):

- **a diagnosis** with fields (`--answers iNNN`: `dig-a diagnose`, a check:slip doubt): the move stays inside its lines and columns;
- **the print**: a crop naming a figure the move puts somewhere (`--crop "DPI: rNNN/col=FIG"`), a sum that closes only once moved,
  or the page's own words placing the moved figure in its new column and line (the rough layer, where it can tell);
- **in more than one place when it is long** (`spread`): a move or diagnosis over more than SHORT lines is shown on at least two of
  them, set at least SPREAD of the run apart. One look shows one line: a run of figures that slipped or sit in another column starts
  and ends somewhere (where the reader skipped or doubled a line, where a column's heads change), and the claim that thirty lines are
  off rests on the ends. Two cells at least half the run apart bound it: what lies outside them is at most a quarter of the run on
  each side, not the whole of it extrapolated from one line. A run of three lines or fewer is shown by one look (its other lines
  are next to the one seen, on the same crop).
- **no word of the page against it**: where the page prints the moved figure in its old place (its column on its line) and not in
  the new one, the move is refused (the table was right there: a brace group, a figure printed between two columns).

Nothing typed: every value moved is one a reader read, in the table or a kept reading.
"""
from __future__ import annotations

import re

from . import lib, numfmt

SHORT = 3            # a run of this many lines or fewer is shown by one look
SPREAD = 0.5         # a longer run: two lines at least, this share of the run apart (first to last seen, counted inclusively)
NEAR = 3             # a figure moved this many lines or fewer counts as a move between lines (a slip is a line or a few, slips.MAX_SHIFT)


# ---- where readers' figures went: the cells of a table set against what a reader read --------------------------------------------

def _keys(v: str, fmt) -> set:
    """A cell's keys (typed.tokens) and those of the figures in it as the book prints them ('31 150 21 910': '31 150', '21 910')."""
    from . import typed as T
    return T.tokens(v, fmt) | {T.numfmt_key(t, fmt) for t in _figs(v, fmt)}


def _key(v: str, fmt) -> str:
    from . import typed as T
    return T.numfmt_key(v, fmt)


def _col_map(mine: list[list[str]], theirs: list[list[str]], pairs: dict[int, int], fmt) -> dict[int, int]:
    """Which column of the other reading each of ours is: the pairing of columns that puts most equal figures side by side on paired
    lines, in whatever order (a column dropped, added or put elsewhere by an import is structure: censo p28 moved its line numbers
    from first to last; heads renamed, a spill column left out); a tie keeps the position. A column the other lacks pairs with
    nothing."""
    from . import typed as T
    nm = max((len(r) for r in mine), default=0)
    nt = max((len(r) for r in theirs), default=0)
    if not nm or not nt:
        return {}
    score = [[0.0] * nt for _ in range(nm)]
    for i, j in pairs.items():
        a, b = mine[i], theirs[j]
        for p in range(len(a)):
            if not T.has_figure(a[p]):
                continue
            k = _key(a[p], fmt)
            for q in range(len(b)):
                if k == _key(b[q], fmt):
                    score[p][q] += 1
    for p in range(min(nm, nt)):
        score[p][p] += 0.01          # a tie keeps the position
    # in order (an alignment, as of two sequences): the usual case, and robust where two columns hold the same figures (a table's
    # general and special trade, often equal)
    dp = [[0.0] * (nt + 1) for _ in range(nm + 1)]
    for p in range(nm - 1, -1, -1):
        for q in range(nt - 1, -1, -1):
            dp[p][q] = max(dp[p + 1][q], dp[p][q + 1], score[p][q] + dp[p + 1][q + 1])
    inorder, p, q = {}, 0, 0
    while p < nm and q < nt:
        if score[p][q] > 0 and dp[p][q] == score[p][q] + dp[p + 1][q + 1]:
            inorder[p] = q
            p, q = p + 1, q + 1
        elif dp[p][q] == dp[p + 1][q]:
            p += 1
        else:
            q += 1
    # in any order (a column put elsewhere): taken only where it pairs clearly more equal figures than the order allows
    out, used = {}, set()
    for sc, p, q in sorted(((score[p][q], p, q) for p in range(nm) for q in range(nt) if score[p][q] > 0),
                           key=lambda x: (-x[0], abs(x[1] - x[2]), x[1])):
        if p in out or q in used:
            continue
        out[p] = q
        used.add(q)
    total = lambda m: sum(score[p][q] for p, q in m.items())
    return out if total(out) >= total(inorder) + 1 else inorder


def _beside(w: str, v: str, fmt) -> bool:
    """Does the cell `w` hold the figure `v` among other text (words, a key, leader dots, a mark: 'Great Britain . . 7',
    '1836 . . . 136.1', 'E. 31-12-32', '6*2'), not as a figure of its own or as one of a merged cell's figures ('31 150 21 910')?
    Taking it out on its own line is structure (a label split from its figure, a key set apart), no move."""
    from . import typed as T
    f = "".join((T.bare(v) or v or "").split())         # spacing aside ('30- 6-32' read 'E.    30-  6-32')
    w = "".join((w or "").split())
    at = w.find(f) if f else -1
    if at >= 0:
        rest = w[:at] + " " + w[at + len(f):]
    else:
        k = _key(f, fmt)
        hit = next(((a, b) for a, b, t in _runs(w, fmt) if _key(t, fmt) == k), None)
        if not hit:
            return False
        rest = w[:hit[0]] + " " + w[hit[1]:]
    for a, b, _t in reversed(_runs(rest, fmt)):
        rest = rest[:a] + " " + rest[b:]
    return bool(rest.strip(" ,()[]\u00a0\u2009"))


def _label(line: list[str]) -> str:
    """A line's words (its label, a heading, a unit), letters only: what names the line apart from its figures and codes."""
    from .element import _norm
    return "".join(ch for ch in _norm(" ".join(v for v in line if _WORDS.search(v or ""))) if ch.isalpha())


def _like(x: str, y: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio() if x and y else 0.0


def _wrapped(line: list[str], theirs: list[list[str]], jl: int, jf: int, fmt) -> bool:
    """Is our line's label one the other reading has wrapped over two lines, its figures on the last (iia p317 'United Kingdom;
    England / and Wales.' over '721 760 …')? As the stored cells show it: the label's line just above the figures' line, holding
    no figure, and its words with those of the figures' line (none, or the label's end) are our label. Structure: one line."""
    from . import typed as T
    if jl != jf - 1 or any(T.figure_cell(v, q, fmt) for q, v in enumerate(theirs[jl])):
        return False
    return _like(_label(line), _label(theirs[jl]) + _label(theirs[jf])) >= 0.85


def _repair(mine: list[list[str]], theirs: list[list[str]], pairs: dict[int, int]) -> tuple[dict[int, int], dict[int, dict]]:
    """Lines paired by the figures they share whose labels differ, where the other reading has our line's label on a line near by:
    paired by the label instead (judge d77a: the reader slid its codes a line against the labels, indisch p3 '8B' beside 'Indeeling…';
    or a run of its figures, mappas p11 Grã-Bretanha's beside 'Hollanda'). Against the label's line, what slid is what is named as
    moved (the codes, the run of figures), not the figures that stayed with the label. Only labels of four letters or more, found once near by, like ours (0.85) and unlike
    the line the figures pair with (under 0.6); a label repeated near by (a ditto, 'Total' in every block) pairs nothing. A line no
    figure pairs stays unpaired: paired by its label alone, figures equal by chance a few lines off were named moved (fao-crops-1952
    p88, tabgencom p211 a rate set on its heading's line).
    Returns (pairs, {our line: {"figures": their line the figures pair with or None, "label": their line of our label}})."""
    lab_m = [_label(x) for x in mine]
    lab_t = [_label(x) for x in theirs]
    out, rep = dict(pairs), {}

    def near_label(i, lo, hi):
        if len(lab_m[i]) < 4:
            return None
        hits = [jj for jj in range(max(0, lo), min(len(theirs), hi + 1)) if _like(lab_m[i], lab_t[jj]) >= 0.85]
        return hits[0] if len(hits) == 1 else None
    for i, j in sorted(pairs.items()):
        if _like(lab_m[i], lab_t[j]) >= 0.6:
            continue
        jj = near_label(i, j - NEAR, j + NEAR)
        if jj is None or jj == j:
            continue
        other = next((i2 for i2, j2 in pairs.items() if j2 == jj and i2 != i), None)
        if other is not None and _like(lab_m[other], lab_t[jj]) >= 0.85:
            continue                     # that line is another's of ours by figures and label alike
        rep[i] = {"figures": j, "label": jj}
    for i, x in rep.items():
        out[i] = x["label"]
    taken = {}
    for i, j in out.items():
        taken.setdefault(j, []).append(i)
    for j, iis in taken.items():         # two of ours on one line of theirs: the label's owner keeps it
        if len(iis) > 1:
            for i in iis:
                if i not in rep:
                    del out[i]
    return out, rep


def placed(mine: list[list[str]], theirs: list[list[str]], fmt, repair: bool = True) -> dict:
    """Each figure cell of `mine` (lines of values, label first) against another reading's lines: `same` where that reading has the
    figure in the same place (its paired line, its paired column; a part of a merged cell counts), `moves` where it has it in another
    cell that no longer holds it here (another column of the line, a line or a few off, a part of a merged cell elsewhere), else
    `absent`. Lines are paired by the figures they share (typed.match_lines), then with `repair` by their label where the reader has it
    on another line (`_repair`); columns by the equal figures they hold (`_col_map`), and a figure at the same column position of its
    line is in place too. {"same": {(i, a)}, "moves": [{"to": (i, a), "from": (j, b), "value"}], "absent": {(i, a)}, "pairs", "cols",
    "repaired"}."""
    from . import typed as T
    pairs = T.match_lines(mine, theirs, fmt)
    cmap = _col_map(mine, theirs, pairs, fmt)
    pairs, repaired = _repair(mine, theirs, pairs) if repair else (pairs, {})
    back_rows = {j: i for i, j in pairs.items()}
    back_cols = {b: a for a, b in cmap.items()}
    out = {"same": set(), "moves": [], "absent": set(), "pairs": pairs, "cols": cmap, "repaired": repaired}

    def holds(j, b, v, k):
        return j is not None and b is not None and b < len(theirs[j]) and (k in _keys(theirs[j][b], fmt) or T.held_in(v, _keys(theirs[j][b], fmt), fmt))
    for i, line in enumerate(mine):
        for a, v in enumerate(line):
            if not T.figure_cell(v, a, fmt) or re.search(r"(?:\.\s*){3,}$|…$", v.strip()):
                continue                       # a label that leads to its figure ('35-37 . . .', mulhall p680): no figure of its own
            j, b = pairs.get(i), cmap.get(a)
            fig = T.bare(v) or v               # the figure without the footnote keys beside it ('6) * 2' is a 2 keyed 6) and *)
            k = _key(fig, fmt)
            # in place: in its paired column, or at the same column position of its line (judge d77a: where `_col_map` pairs a column
            # with another and loses one, mappas p46 'cada paiz', tabgencom p162 net, the reader's figure at the file's own place is
            # no move)
            if holds(j, b, v, k) or holds(j, a, v, k):
                out["same"].add((i, a))
                continue
            if j is None:
                out["absent"].add((i, a))
                continue
            best = None
            for jj in range(max(0, j - NEAR), min(len(theirs), j + NEAR + 1)):
                for bb, w in enumerate(theirs[jj]):
                    if bb == 0 and jj != j or (jj == j and bb == b) or not T.has_figure(w):
                        continue
                    if k not in _keys(w, fmt):
                        continue
                    if jj == j and _beside(w, v, fmt):
                        best = ((-1, -1), jj, bb)          # on its own line, out of a cell with other text: in place
                        break
                    # the figure left that place: the cell of ours that stands for it holds it no more (a figure read twice is no move)
                    ii, aa = back_rows.get(jj), back_cols.get(bb)
                    if ii is not None and aa is not None and aa < len(mine[ii]) and k in _keys(mine[ii][aa], fmt):
                        continue
                    d = (abs(jj - j), abs(bb - (b if b is not None else bb)))
                    if best is None or d < best[0]:
                        best = (d, jj, bb)
                if best and best[0] == (-1, -1):
                    break
            if best and best[0] == (-1, -1):
                out["same"].add((i, a))
                continue
            if best and (len(re.sub(r"\D", "", fig)) >= 2 or best[1] == j):
                out["moves"].append({"to": (i, a), "from": (best[1], best[2]), "value": v, "line": best[1] == j,
                                     "col": back_cols.get(best[2])})
            else:
                out["absent"].add((i, a))
    return out


def exempt() -> bool:
    """The maintainer, outside a run, may import a table that moves figures (as slips.answered lets them adopt without --answers)."""
    import os
    return bool(os.environ.get("DIGA_MAINTAINER") and not os.environ.get("DIGA_RUN"))


def moved_by_import(el, cols: list[dict], rows: list[dict], evs: list | None = None) -> list[dict]:
    """R119: the figures of a file about to be imported that sit in another place than any reader read them, and that some reader
    (the table as it stands or a kept reading not typed by an agent) has in another cell that the file no longer holds them in: moved by
    hand. [{"row", "col", "value", "from": "rNNN/COL" (the table's or the reading's ids), "reading"}] in the file's ids. Empty when the
    element has no content yet (a first import has nothing to move)."""
    from . import typed as T
    if evs is None:
        if not el.exists():
            return []
        evs = el.events()
    fmt = numfmt.of(el.ref.slug, el.ref)
    st = el.state(events=evs)
    if not st.get("columns"):
        return []
    refs = [("content", st["columns"], [{"id": r, "cells": c} for r, c in st["rows"].items()])]
    for rid, rd in T.model_readings(el, evs, typed_too=True):
        refs.append((rid, rd["columns"], rd["rows"]))
    out = moved_cells(cols, rows, refs, st.get("spans") or {}, fmt)
    for x in out:
        if x.get("reading") == "content":
            x["version"] = st.get("version")       # the table as it stood before this import: its ids are that version's (judge 6bbe)
    return out


def refused(m: dict) -> bool:
    """Is a move `moved_by_import` found one an import is refused for: a figure taken to another line. A figure put in another column
    of its line is said and doubted on its cell, never refused (judge d77a: of the same-line moves checked on the print about one in
    four was a reader's column fault; the rest were a line re-aligned after a label or key cell the reader split or merged, a value
    centred over two columns, or nothing moved; no rule on the stored cells tells them apart)."""
    return not m.get("line")


def moved_cells(cols: list[dict], rows: list[dict], refs: list[tuple], spans_now: dict | None = None, fmt=None) -> list[dict]:
    """`moved_by_import` on given references [(name, columns, rows)], the first named 'content' with the table's spans `spans_now`.

    Lines are paired by the figures they share; where a line's label is on another line of the reader (judge d77a, `_repair`):
    - its figures all on the one line they pair with (or only a one-digit code apart): the reader's labels or codes slid against its
      figures; the line is said re-paired (`repaired`, kind 'labels', not refused: a label taken to another line moves no figure, iia
      p351's section name beside the head's years), its figures stay where the reader read them;
    - its figures split between that line and others (mappas p11: Grã-Bretanha's total with its label, the rest of its figures beside
      'Hollanda'): figures were taken to another line; they are named against the label's line (`of` the re-paired line, refused
      with it), never the figures that stayed with the label."""
    from . import typed as T
    st = {"spans": spans_now or {}}
    mine = T._lines(cols, rows)
    same, moved, inplace = set(), {}, set()
    ids = [c["id"] for c in cols]
    lab = lambda line: next((v for v in line if _WORDS.search(v or "")), "")
    for name, rcols, rrows in refs:
        theirs = T._lines(rcols, rrows)
        pf = placed(mine, theirs, fmt, repair=False)
        pl = placed(mine, theirs, fmt)
        rep = pl["repaired"]
        cross = {m["to"][0] for m in pf["moves"] if not m["line"]}
        by_label = {i for i, r in rep.items() if r["figures"] is None or i in cross}
        id_at = {r["id"]: q for q, r in enumerate(rrows)}
        here = {x for x in pf["same"] if x[0] not in by_label} | {x for x in pl["same"] if x[0] in by_label}
        same |= here
        back = {b: a for a, b in pf["cols"].items()}
        named = set()
        for m in [m for m in pf["moves"] if m["to"][0] not in by_label] + [m for m in pl["moves"] if m["to"][0] in by_label]:
            j, b = m["from"]
            i, a = m["to"]
            if i in by_label and rep[i]["figures"] is not None and m["line"]:
                continue        # on a re-paired line, a figure in another column of the label's line says nothing more
            if m["line"] and m["col"] is not None:
                # one value printed across both columns (a span, in the file or the table): which of them holds it is no move
                spans = [set(sp.get("cols") or []) for sp in rows[i].get("spans") or []]
                spans += [{ids[back[q]] for q, c in enumerate(rcols) if c["id"] in sp["cols"] and q in back}
                          for sp in (st.get("spans") or {}).get(rrows[j]["id"], []) if name == "content"]
                if any({ids[a], ids[m["col"]]} <= s for s in spans):
                    continue
            # the reader's line of the same id holds the figure at the same column position: nothing moved (judge d77a: iia p351's
            # head years 'from r001/c02 to r001/c02', a line paired elsewhere by its figures)
            jid = id_at.get(rows[i]["id"])
            if jid is not None and a < len(theirs[jid]) and (_key(T.bare(m["value"]) or m["value"], fmt) in _keys(theirs[jid][a], fmt)):
                same.add((i, a))
                here.add((i, a))
                continue
            x = {"value": m["value"], "from": f"{rrows[j]['id']}/{rcols[b]['id']}", "reading": name, "line": m["line"]}
            if m["col"] is not None:
                x["from_col"] = ids[m["col"]]          # the file's column for the one the figure was read in
            if i in by_label:
                x["of"] = rows[i]["id"]
                x["repaired"] = {"label": rrows[rep[i]["label"]]["id"],
                                 "figures": rrows[rep[i]["figures"]]["id"] if rep[i]["figures"] is not None else None}
                if not m["line"]:
                    named.add(i)
            moved.setdefault(m["to"], x)
        # a line in place in this reference: its figures where the reader has them, its label too (the union over references decides
        # a re-paired line's kind: judge 20261123T165852-judge-30be, a table re-imported as it stands was refused where a kept reading
        # put a line's figures beside another label)
        cells = {}
        for x in pf["same"] | pf["absent"] | {m["to"] for m in pf["moves"]}:
            cells.setdefault(x[0], set()).add(x)
        inplace |= {i for i, c in cells.items() if i not in rep and c <= here}
        for i, r in rep.items():
            if r["figures"] is None:
                continue
            fig = i in named    # figures taken to another line (refused); else the label or a one-digit code is on another line: said
            # the line itself, said re-paired with its label cell named (which slid, labels and codes or figures, is the print's to say)
            a = next((q for q, v in enumerate(mine[i]) if _WORDS.search(v or "")), 0)
            jl, jf = r["label"], r["figures"]
            ql = next((q for q, v in enumerate(theirs[jl]) if _WORDS.search(v or "")), 0)
            figs = [v for q, v in enumerate(mine[i]) if T.figure_cell(v, q, fmt)][:8]
            moved.setdefault((i, a), {"value": mine[i][a], "from": f"{rrows[jl]['id']}/{rcols[ql]['id']}", "reading": name,
                                      "line": not fig, "_wrap": _wrapped(mine[i], theirs, jl, jf, fmt),
                                      "repaired": {"label": rrows[jl]["id"], "figures": rrows[jf]["id"], "figures_label": lab(theirs[jf]),
                                                   "kind": "figures" if fig else "labels", "figs": figs}})
    out = [{"row": rows[i]["id"], "col": ids[a], "_i": i, **x} for (i, a), x in sorted(moved.items()) if (i, a) not in same]
    # a re-paired line, after the union: in place in some reference, nothing to say; a figure of it still taken to another line,
    # refused with it ('figures'); else kept, its label cell doubted on the print ('labels': the reader's labels or its figures slid,
    # the stored cells cannot tell which: iia p369 and tabgencom p78 were figure slips, iia p351 and indisch p3 label slips)
    live = {x["of"] for x in out if x.get("of") and not x["line"]}
    final = []
    for x in out:
        i = x.pop("_i")
        wrap = x.pop("_wrap", False)
        r = x.get("repaired")
        if r and r.get("figures") and "of" not in x:
            if i in inplace:
                continue
            fig = x["row"] in live
            if wrap and not fig:
                continue        # a label printed over two lines, its figures on the last: one line of the table (iia p317)
            x["line"] = not fig
            x["repaired"] = {**r, "kind": "figures" if fig else "labels"}
        final.append(x)
    return final


# ---- a move: the reader's figures put where the print has them, each recorded per cell --------------------------------------------

_CELL = re.compile(r"(r\d{3,})/([\w.-]+?)(?:#(\d+))?$")


_WORDS = re.compile(r"[^\W\d_]{2}")        # a cell with words in it (a label, a key such as 'E.' beside a date is not one)


def _runs(v: str, fmt=None) -> list[tuple[int, int, str]]:
    """The figures of a cell, in order, as (start, end, text), read with the book's number format (numfmt.runs_re: groups of three
    after a thousands mark, a space among them, belong to one figure: FAO '31 150 21 910' is '31 150' and '21 910', censo
    '11 827 707' one figure; the book's part marks join a figure's parts)."""
    return [(m.start(), m.end(), m.group()) for m in numfmt.runs_re(fmt).finditer(v or "")]


def _figs(v: str, fmt=None) -> list[str]:
    """The figures of a cell, in order (a merged cell holds two or more)."""
    return [t for _a, _b, t in _runs(v, fmt)]


def _rest(v: str, take: list[int | None], fmt=None) -> str:
    """What a cell keeps when figures leave it: its text without the figures taken (`take`: the k-th figure, 1-based; None the
    cell's one figure, or the whole cell when it holds only figures). Words, keys and marks stay ('1 Aguascalientes' moving its 1
    keeps 'Aguascalientes'; '12 Baja California 3 400' moving 3 400 keeps '12 Baja California')."""
    v = v or ""
    runs = _runs(v, fmt)
    if None in take and not _WORDS.search(v) and len(runs) <= 1:
        return ""
    cut = set()
    for k in take:
        if k is None:
            cut |= set(range(len(runs))) if not _WORDS.search(v) else ({0} if len(runs) == 1 else set())
        elif 1 <= k <= len(runs):
            cut.add(k - 1)
    out, at = [], 0
    for i, (a, b, _t) in enumerate(runs):
        if i in cut:
            out.append(v[at:a])
            at = b
    out.append(v[at:])
    return " ".join("".join(out).split())


def plan(el, st: dict, rows: list[str] | None = None, from_col: str | None = None, to_col: str | None = None, shift: int = 0,
         mapping: str | None = None, reading: str | None = None, fmt=None) -> list[dict]:
    """The moves asked for, as [{row, col, now, new, src: (row, col), part, reading}] (targets) plus the cells they leave
    ({..., "leave": True}): a figure moved within the table leaves its old cell without it (blank, or the rest of a merged cell, or
    the words and keys printed beside it), unless another figure moves in. Two ways to say them:

    - a range: `rows` (the table's lines whose figures move), `from_col` -> `to_col` (default the same), `shift` lines on (+ down);
    - a map: 'rNNN/X>rMMM/Y, …', a source cell's k-th figure as 'rNNN/X#k' (a merged cell split).

    With `reading`, the figures come from that kept reading and nothing is left in the table: a map names the reading's own row and
    column ids; a range names the table's lines, each paired to the reading's line that shares its figures and label
    (typed.match_lines; a reading numbers its own lines, a band reading has its head lines too), and is refused where a line pairs with
    none. A figure is split out of a cell by the book's number format; a cell with words moves its one figure, not its words. Every
    value is one a reader read: nothing typed."""
    from . import typed as T
    if fmt is None and el is not None:
        fmt = numfmt.of(el.ref.slug, el.ref)
    order = list(st["rows"])
    colids = [c["id"] for c in st["columns"]]
    src_rows, src_cols = st["rows"], colids
    rd = None
    if reading:
        rd = el.reading(reading)
        src_rows = {r["id"]: r["cells"] for r in rd["rows"]}
        src_cols = [c["id"] for c in rd["columns"]]
    pairs = []          # (source row, source col, part or None, target row, target col)
    if mapping:
        for item in re.split(r"[,;]\s*|\s+(?=r\d)", mapping.strip()):
            if not item.strip():
                continue
            a, _, b = item.partition(">")
            ma, mb = _CELL.match(a.strip()), _CELL.match(b.strip())
            if not (ma and mb) or mb.group(3):
                raise lib.DigaError(_teach_map(item))
            pairs.append((ma.group(1), ma.group(2), int(ma.group(3)) if ma.group(3) else None, mb.group(1), mb.group(2)))
    else:
        if not (rows and from_col):
            raise lib.DigaError("say what moves: --rows rA..rB --from-col X [--to-col Y] [--shift K], or --map 'rNNN/X>rMMM/Y …'")
        to_col = to_col or from_col
        if to_col == from_col and not shift and not reading:
            raise lib.DigaError("--from-col and --to-col are the same and no --shift: nothing moves")
        pos = {r: i for i, r in enumerate(order)}
        line_of = {r: r for r in rows}
        if rd is not None:
            # the reading's own lines, paired to the table's by the figures and label they share
            mine = T._lines(st["columns"], st["rows"])
            theirs = T._lines(rd["columns"], rd["rows"])
            pr = T.match_lines(mine, theirs, fmt)
            rids = [r["id"] for r in rd["rows"]]
            line_of = {order[i]: rids[j] for i, j in pr.items()}
            lost = [r for r in rows if r not in line_of]
            if lost:
                from . import guide
                raise lib.DigaError(guide.teach(
                    "a range taken from another reading pairs each of the table's lines with the reading's line that shares its "
                    "figures and label (a reading numbers its own lines)",
                    f"{', '.join(lost[:8])} pair with no line of {reading}",
                    [f"dig-a show {el.ref} --reading {reading} (its line ids), then dig-a move {el.ref} --answers iNNN --reading {reading} "
                     f"--map \"rNNN/X>rMMM/Y …\" (the reading's ids on the left, the table's on the right)"],
                    escape=f"if the reading's lines are not the table's at all, it is no source for a move: `dig-a flag {el.ref} --why other "
                           "--reason \"…\"`"))
        for r in rows:
            j = pos[r] + shift if r in pos else None
            if j is None or not 0 <= j < len(order):
                continue
            pairs.append((line_of[r], from_col, None, order[j], to_col))
    out, moved_out = [], {}
    for sr, sc, part, tr, tc in pairs:
        if sr not in src_rows or sc not in src_cols:
            raise lib.DigaError(f"{sr}/{sc}: no such cell in {'reading ' + reading if reading else str(el.ref)}")
        if tr not in st["rows"] or tc not in colids:
            raise lib.DigaError(f"{tr}/{tc}: no such cell in {el.ref}")
        v = src_rows[sr].get(sc) or ""
        figs = _figs(v, fmt)
        if part:
            if part > len(figs):
                raise lib.DigaError(f"{sr}/{sc}#{part}: the cell holds {len(figs)} figure(s) as this book prints them: '{v}'"
                                     + (f" ({' | '.join(figs)})" if figs else ""))
            new = figs[part - 1]
        elif _WORDS.search(v):
            if len(figs) > 1:
                raise lib.DigaError(f"{sr}/{sc}: '{v}' holds words and {len(figs)} figures ({' | '.join(figs)}): name the one that "
                                     f"moves, {sr}/{sc}#1 … #{len(figs)} (--map); the words stay where they are")
            new = figs[0] if figs else ""
        else:
            new = v.strip()
        if not re.search(r"\d", new):
            continue                    # a blank, a dash or dots move nothing: the print's structure is the agent's (structure, span)
        out.append({"row": tr, "col": tc, "now": st["rows"][tr].get(tc) or "", "new": new, "src": (sr, sc), "part": part, "reading": reading})
        if not reading:
            moved_out.setdefault((sr, sc), []).append(part)
    targets = {(m["row"], m["col"]) for m in out}
    for (sr, sc), parts in moved_out.items():
        if (sr, sc) in targets:
            continue
        now = st["rows"][sr].get(sc) or ""
        out.append({"row": sr, "col": sc, "now": now, "new": _rest(now, parts, fmt), "leave": True,
                    "to": [f"{m['row']}/{m['col']}" for m in out if m.get("src") == (sr, sc) and not m.get("leave")]})
    return [m for m in out if m["now"] != m["new"]]


def _teach_map(item: str) -> str:
    from . import guide
    return guide.teach("a move names each cell as rNNN/COL, the source first: 'rNNN/X>rMMM/Y'; a part of a merged cell as rNNN/X#2",
                       f"--map '{item}' is not of that form",
                       ["--map \"r012/c02>r012/c03, r013/c02#2>r013/c03\""])


def page_says(el, st: dict, todo: list[dict], words: list[dict] | None = None, box=None, fmt=None) -> dict:
    """Where the page's words (the rough layer) put each moved figure, where they can tell: {(row, col): "yes" | "no"} for the
    targets. 'yes': the figure is printed on the target's line, in the target's column. 'no': it is printed in the place it leaves
    (its old column on its old line) and not in the new one: the table was right there. A column's place is taken from the table's
    figures that do not move, found once on the page on their own line (never from the figures being moved)."""
    from . import pdf, slips
    fmt = fmt if fmt is not None or el is None else numfmt.of(el.ref.slug, el.ref)
    if words is None:
        words = pdf.page_words(el.ref.slug, el.ref.page)
        box = box or slips.table_box(el, st)
    if not words:
        return {}
    m = slips.measure(st, words, fmt, box)
    if not m.get("y_at"):
        return {}
    y_at, ws, tol = m["y_at"], m["words"], slips.NEAR * (m["pitch"] or 10)
    found = m["found"]
    involved = {(t["row"], t["col"]) for t in todo} | {t["src"] for t in todo if t.get("src") and not t.get("reading")}
    xs: dict = {}
    for r, cells in st["rows"].items():
        if r not in found:
            continue
        for c in [c["id"] for c in st["columns"]][1:]:
            if (r, c) in involved:
                continue
            d = slips._fig(cells.get(c), fmt)
            if not d:
                continue
            ps = [p for p in pdf._value_places(ws, d) if abs(p["y"] - y_at(r, (p["box"][0] + p["box"][2]) / 2)) <= tol]
            if len(ps) == 1:
                xs.setdefault(c, []).append((ps[0]["box"][0] + ps[0]["box"][2]) / 2)
    mids = {c: sorted(v)[len(v) // 2] for c, v in xs.items() if len(v) >= 2}
    if len(mids) < 2:
        return {}
    order = sorted(mids, key=mids.get)

    def column(x):
        best = min(order, key=lambda c: abs(mids[c] - x))
        i = order.index(best)
        gaps = [abs(mids[order[k]] - mids[best]) for k in (i - 1, i + 1) if 0 <= k < len(order)]
        return best if abs(x - mids[best]) <= 0.5 * min(gaps) else None

    out = {}
    for t in todo:
        if t.get("leave"):
            continue
        d = slips._fig(t["new"], fmt)
        if not d or t["row"] not in found:
            continue
        here = there = False
        sr, sc = t["src"]
        for p in pdf._value_places(ws, d):
            x = (p["box"][0] + p["box"][2]) / 2
            col = column(x)
            if abs(p["y"] - y_at(t["row"], x)) <= tol and col == t["col"]:
                here = True
            if not t.get("reading") and sr in found and abs(p["y"] - y_at(sr, x)) <= tol and col == sc:
                there = True
        if here:
            out[(t["row"], t["col"])] = "yes"
        elif there:
            out[(t["row"], t["col"])] = "no"
    return out


def looks(st: dict, named: list[tuple], want: dict) -> dict:
    from . import slips
    out = {}
    for r, c, f, dpi, _ in named:
        if (r, c) in want and slips._digits(f) and slips._digits(f) == slips._digits(want[(r, c)]):
            out.setdefault((r, c), f"crop at {dpi} dpi" if dpi else "crop")
    for (r, c), s in (st.get("suggestions") or {}).items():
        if (r, c) not in want or (r, c) in out or not slips._digits(s.get("value") or ""):
            continue
        if slips._digits(s["value"]) != slips._digits(want[(r, c)]):
            continue
        crops = [e for e in ((s.get("fact") or {}).get("evidence") or []) if isinstance(e, dict) and e.get("kind") == "crop"]
        if crops:
            out[(r, c)] = f"{s.get('issue')}: crop at {crops[0].get('dpi')} dpi" if crops[0].get("dpi") else f"{s.get('issue')}: crop"
    return out


def spread(rows_seen: set, run: list[str], order: list[str], sum_ok: bool = True) -> str | None:
    """None when the evidence's lines show a run in more than one place (SHORT, SPREAD); else a refusal that teaches (guide.teach):
    what was shown, the rule, the next command. `sum_ok`: a sum's lines count as shown here (a move; a shift diagnosis), so it is
    offered; for other diagnoses a sum adds no lines and is not."""
    from . import guide
    pos = {r: i for i, r in enumerate(order)}
    idx = sorted(pos[r] for r in run if r in pos)
    if not idx:
        return None
    n = idx[-1] - idx[0] + 1
    if n <= SHORT:
        return None
    seen = sorted({pos[r] for r in rows_seen if r in pos and idx[0] <= pos[r] <= idx[-1]})
    need = max(2, -(-n // 2) if SPREAD == 0.5 else int(SPREAD * n + 0.999))
    if len(seen) >= 2 and seen[-1] - seen[0] + 1 >= need:
        return None
    where = ", ".join(order[i] for i in seen) or "no line of it"
    far = order[idx[-1]] if not seen or seen[0] - idx[0] <= idx[-1] - seen[-1] else order[idx[0]]
    nxt = [f"look at the print near {far} (dig-a crossread REF/{far}, or dig-a view), and give both looks: "
           f"--crop \"DPI: {order[seen[0]] if seen else order[idx[0]]}/COL=FIG {far}/COL=FIG\""]
    if sum_ok:
        nxt.append("or --sum \"RELATION\" over cells of the run that closes only once the figures move")
    nxt.append("or narrow --rows to the lines you did see, and diagnose the rest when you have looked at them")
    return guide.teach(
        f"a run of more than {SHORT} lines is shown on two lines at least {need} lines apart, counted inclusively (half the run: its "
        "ends bound it, one look is not taken for all its lines)",
        f"{n} lines ({order[idx[0]]}..{order[idx[-1]]}) shown on {where}", nxt)


def check(el, st: dict, todo: list[dict], iss: dict, crop: str | None = None, relation: str | None = None, words=None, box=None) -> dict:
    """What lets these figures move (R115, R119): they stay inside what the diagnosis `iss` names; the print bears them out (a crop
    naming a moved figure where the move puts it, a sum that closes only once they move, the page's words placing them), on more
    than one line of a long run (`spread`); and no word of the page puts a moved figure back where it was (`page_says` 'no').
    Returns the evidence as fields; raises DigaError, with the cells, otherwise."""
    from . import facts, guide, slips
    d = iss.get("detail") or {}
    targets = [t for t in todo if not t.get("leave")]
    if not targets:
        raise lib.DigaError(f"{iss['id']}: nothing to move (every figure named is already where the move would put it)")
    drows = set(d.get("rows") or ([iss["row"]] if iss.get("row") else []))
    dcols = set(d.get("cols") or ([iss["col"]] if iss.get("col") else []))
    if d.get("figs"):                     # a check:slip doubt: its figures' lines and the lines they are printed on
        drows |= {f["row"] for f in d["figs"]} | {f["printed_on"] for f in d["figs"] if f.get("printed_on")}
    if drows:
        out = sorted({t["row"] for t in targets if t["row"] not in drows and (t.get("reading") or t["src"][0] not in drows)})
        if out:
            raise lib.DigaError(guide.teach(
                "a move stays inside the lines and columns of the diagnosis it answers",
                f"--answers {iss['id']} is about {min(drows)}..{max(drows)}; the move reaches {', '.join(out[:6])}",
                [f"dig-a diagnose {el.ref} --kind … --rows (those lines) … with what showed it; then the move with --answers of it"]))
    if dcols and d.get("kind") != "lost-column":
        out = sorted({f"{t['src'][1]}>{t['col']}" for t in targets if t["col"] not in dcols and t["src"][1] not in dcols})
        if out:
            raise lib.DigaError(guide.teach(
                "a move stays inside the lines and columns of the diagnosis it answers",
                f"--answers {iss['id']} is about the columns {', '.join(sorted(dcols))}; the move is {', '.join(out)}",
                [f"dig-a diagnose {el.ref} … --cols FROM,TO (the columns whose figures move), then the move with --answers of it"]))
    want = {(t["row"], t["col"]): t["new"] for t in targets}
    seen_rows, ev = set(), {}
    named = []
    if crop:
        m = re.match(r"\s*(\d+)\s*:\s*(.*)", crop)
        got = slips.crop_figs(crop)
        if not m or not got:
            raise lib.DigaError(f"--crop '{crop}': 'DPI: rNNN/col=FIG …', what you saw printed in named cells")
        named += [(r, c, f, int(m.group(1)), True) for r, c, f in got]
    dcrop = (d.get("evidence") or {}).get("crop") or {}
    named += [(k.split("/", 1)[0], k.split("/", 1)[1], f, dcrop.get("dpi"), False) for k, f in (dcrop.get("saw") or {}).items()]
    bad = [f"{r}/{c}: you saw {f}, the move would put {want[(r, c)]}" for r, c, f, _, _ in named
           if (r, c) in want and slips._digits(f) != slips._digits(want[(r, c)])]
    if bad:
        raise lib.DigaError(guide.teach(
            "figures move only where the print bears the move out",
            "the print you saw does not bear out the move: " + "; ".join(bad) + "; not moved",
            [f"where the table is right there: dig-a confirm {el.ref} --issue {iss['id']} --outcome \"not an error\" --seen \"…\""]))
    on = [x for x in named if (x[0], x[1]) in want]
    if crop and not any(x[4] for x in on):
        raise lib.DigaError(f"--crop '{crop}': name a figure you saw printed where the move puts one (it changes "
                             f"{', '.join(f'{r}/{c}' for r, c in list(want)[:6])})")
    if on:
        ev["crop"] = {"dpi": on[0][3], "saw": {f"{r}/{c}": f for r, c, f, _, _ in on}}
        seen_rows |= {x[0] for x in on}
    rel = relation or ((d.get("evidence") or {}).get("sum") or {}).get("relation")
    if rel:
        over = {(t["row"], t["col"]): t["new"] for t in todo}
        try:
            facts.relation(el, st, rel, overrides=over)
            closes = True
        except lib.DigaError as e:
            closes = False
            if relation:
                raise lib.DigaError(f"--sum '{relation}' does not close with the figures moved: {e}")
        if closes:
            try:
                facts.relation(el, st, rel)
                stands = True
            except lib.DigaError:
                stands = False
            if stands and relation:
                raise lib.DigaError(f"--sum '{relation}' closes as the table stands too: it shows nothing about the move")
            if not stands:
                ev["sum"] = rel
                named_rows = set(re.findall(r"r\d{3,}", rel))
                seen_rows |= {t["row"] for t in todo if t["row"] in named_rows}
    page = page_says(el, st, todo, words, box)
    src_of = {(t["row"], t["col"]): t["src"] for t in targets}
    looked = looks(st, named, want)
    over = {k: looked[k] for k, v in page.items() if v == "no" and k in looked and src_of[k][1] == k[1]}
    no = [f"{r}/{c} '{want[(r, c)]}'" for (r, c), v in page.items() if v == "no" and (r, c) not in over]
    if no:
        between = [x for x in no if src_of[tuple(x.split(" ")[0].split("/"))][1] == x.split(" ")[0].split("/")[1]]
        raise lib.DigaError(guide.teach(
            "no word of the page may put a moved figure back where it was (a brace group, a figure printed between two columns); "
            "the words pair a figure with a line by its height, so for a figure moved to another line of its own column a look at "
            "the cell outweighs them (a crop naming it, or a decision recorded on it with a crop)",
            f"the page's words print {', '.join(no[:6])}{f' and {len(no) - 6} more' if len(no) > 6 else ''} in the place the move takes "
            f"{'them' if len(no) > 1 else 'it'} from, not where it puts {'them' if len(no) > 1 else 'it'}, and no look at "
            f"{'them' if len(no) > 1 else 'it'} is recorded: not moved",
            [f"look at the print (dig-a view {el.ref}/{no[0].split(' ')[0]})"]
            + ([f"where you saw each on its new line: the same move with --crop \"DPI: "
                + " ".join(f"{x.split(' ')[0]}=FIG" for x in between[:4]) + (" …" if len(between) > 4 else "") + "\""] if between else [])
            + [f"where the table is right: dig-a confirm {el.ref} --issue {iss['id']} --outcome \"not an error\" --seen \"…\""]))
    if over:
        ev["page_against"] = {f"{r}/{c}": v for (r, c), v in sorted(over.items())}
        seen_rows |= {r for r, _ in over}
    yes = sorted(f"{r}/{c}" for (r, c), v in page.items() if v == "yes")
    if yes:
        ev["page"] = yes
        seen_rows |= {k.split("/")[0] for k in yes}
    if not ev:
        raise lib.DigaError(guide.teach(
            "figures move only where the print bears the move out: a figure seen where the move puts it, a sum that closes only once "
            "moved, or the page's words placing it",
            "the call names no figure seen, no sum, and the page's words place none of the moved figures",
            [f"dig-a crossread {el.ref}/{targets[0]['row']} (or dig-a view it), then the same move with --crop \"DPI: rNNN/col=FIG\"",
             "or --sum \"RELATION\" over cells that closes only once moved"]))
    run = sorted({t["row"] for t in targets}, key=list(st["rows"]).index)
    why = spread(seen_rows, run, list(st["rows"]))
    if why:
        raise lib.DigaError(f"the move covers {why}".replace("REF/", f"{el.ref}/"))
    return ev


def not_reached(el, iss: dict) -> dict:
    d = iss.get("detail") or {}
    rows, cols = set(), set()
    for e in el.events():
        x = e.get("evidence") if e.get("event") == "correct" else None
        if not isinstance(x, dict) or x.get("basis") != "move" or x.get("issue") != iss["id"]:
            continue
        rows.add(e["row"])
        cols.add(e["col"])
    order = list(el.state()["rows"])
    lines = [r for r in order if r in set(d.get("rows") or []) - rows]
    columns = [] if d.get("kind") == "lost-column" else [c for c in d.get("cols") or [] if c not in cols]
    return {"lines": lines, "columns": columns}


def shown(ev: dict) -> str:
    out = []
    for k, v in ev.items():
        if k == "page_against":
            out.append("a look at " + ", ".join(f"{c} ({w})" for c, w in v.items()) + " against the page's words")
        elif isinstance(v, list):
            out.append(f"{k} {', '.join(v)}")
        elif isinstance(v, str):
            out.append(f"{k} {v}")
        else:
            out.append(f"{k} {', '.join(f'{c}={f}' for c, f in (v.get('saw') or {}).items())}")
    return ", ".join(out)


def apply(el, st: dict, todo: list[dict], iss: dict, ev: dict, by: str) -> dict:
    """Write the moves, each a correction of its own cell recording where the figure came from (and from which reading), where a
    figure went, the diagnosis it answers and the evidence (`check`). The values were all taken before any is written (`plan`)."""
    d = iss.get("detail") or {}
    kind = d.get("kind") or ("shift" if str(iss.get("found_by", "")).endswith(":slip") else None)
    fmt = numfmt.of(el.ref.slug, el.ref)
    keys_before = el.keys(st)
    base = st.get("base")
    base_rows = {}
    if base:
        try:
            base_rows = {r["id"]: r["cells"] for r in el.reading(base)["rows"]}
        except lib.DigaError:
            pass
    for t in todo:
        if t.get("leave"):
            el.correct(t["row"], t["col"], t["new"], by, f"moved out to {', '.join(t['to'])} ({iss['id']}: {kind})", None,
                       {"basis": "move", "issue": iss["id"], "kind": kind, "to": t["to"], **ev}, t["now"])
            continue
        sr, sc = t["src"]
        rid = t["reading"]
        if not rid and t["new"] in _figs((base_rows.get(sr) or {}).get(sc) or "", fmt) + [((base_rows.get(sr) or {}).get(sc) or "").strip()]:
            rid = base           # the figure is the base reading's own there
        src = f"{sr}/{sc}" + (f"#{t['part']}" if t.get("part") else "")
        el.correct(t["row"], t["col"], t["new"], by, f"moved from {src}" + (f" of {t['reading']}" if t["reading"] else "")
                   + f" ({iss['id']}: {kind})", None,
                   {"basis": "move", "issue": iss["id"], "kind": kind, "from": src, "reading": rid, **ev}, t["now"])
    keys = key_moves(el, st, todo, keys_before, fmt)
    for (r, c), (key, before, why) in keys["set"].items():
        el._append("key", by, row=r, col=c, key=key, before=before, seen=None, reason=f"{why} ({iss['id']}: {kind})",
                   evidence={"basis": "move", "issue": iss["id"]})
    return {"moved": sum(1 for t in todo if not t.get("leave")), "left": sum(1 for t in todo if t.get("leave")),
            "keys": keys["said"], "keys_left": keys["left"]}


def _reading_keys(el, rid: str) -> dict[tuple, str]:
    """The footnote keys a kept reading set aside, {(row, col): key} in its own ids."""
    try:
        rd = el.reading(rid)
    except lib.DigaError:
        return {}
    return {(r, c): k for r, marks in ((rd.get("method") or {}).get("footnote_keys_moved_out") or {}).items()
            for c, k in (marks or {}).items() if k}


def key_moves(el, st: dict, todo: list[dict], keys: dict[tuple, str], fmt=None) -> dict:
    """A footnote key set aside beside a figure goes where the figure goes.

    - a figure moved whole out of a cell of the table takes that cell's key to its new cell, and the cell it left loses it unless a
      figure moving in brings one;
    - a figure taken from a kept reading brings the key that reading set aside beside it, if any (the table's key there stays when
      the reading has none: nothing says it is not printed);
    - a figure taken out of a merged cell (#k) or out of a cell with words leaves the key where it is: which figure it is printed
      beside, the move cannot say. Those are told (`left`), with the command for each;
    - a cell whose figure is written over (not moved on) keeps its key when the figure moving in brings none: told, never dropped.

    Returns {"set": {(row, col): (key or None, before, why)}, "said": [text], "left": [text]}."""
    new: dict[tuple, str | None] = {}
    why: dict[tuple, str] = {}
    left = []
    rkeys: dict[str, dict] = {}
    whole_src = set()
    for t in todo:
        if t.get("leave"):
            continue
        sr, sc = t["src"]
        tgt = (t["row"], t["col"])
        if t.get("reading"):
            rk = rkeys.setdefault(t["reading"], _reading_keys(el, t["reading"]))
            k = rk.get((sr, sc))
            if k:
                new[tgt], why[tgt] = k, f"set aside beside {t['new']} in {t['reading']} at {sr}/{sc}, moved with it"
            continue
        k = keys.get((sr, sc))
        src_now = (st["rows"].get(sr) or {}).get(sc) or ""
        if t.get("part") or _WORDS.search(src_now):
            if k:
                left.append(f"{sr}/{sc} keeps its key '{k}': it held more than the figure {t['new']} that went to {tgt[0]}/{tgt[1]}; "
                            f"if the key is printed beside that figure: dig-a key {el.ref}/{tgt[0]}/{tgt[1]} --set \"{k}\" --seen … and "
                            f"dig-a key {el.ref}/{sr}/{sc} --remove --seen …")
            continue
        whole_src.add((sr, sc))
        new[tgt] = k
        why[tgt] = f"moved with its figure from {sr}/{sc}" if k else f"the figure from {sr}/{sc} has no key set aside"
    targets = {(t["row"], t["col"]) for t in todo if not t.get("leave")}
    emptied = {(t["row"], t["col"]) for t in todo if t.get("leave")}     # `slips --move` copies a run back and empties nothing
    for cell in (whole_src - targets) & emptied:
        new[cell], why[cell] = None, "its figure moved out, the key with it"
    out, said = {}, []
    for cell, k in new.items():
        before = keys.get(cell)
        if k == before:
            continue
        if k is None and before is not None and cell in targets and cell not in whole_src:
            # the figure here is overwritten, not moved on: its key may be printed here, the figure moving in has none: keep it, told
            left.append(f"{cell[0]}/{cell[1]} keeps its key '{before}' (the figure moved in has none set aside; if the key is not "
                        f"printed beside it: dig-a key {el.ref}/{cell[0]}/{cell[1]} --remove --seen …)")
            continue
        out[cell] = (k, before, why[cell])
        said.append(f"{cell[0]}/{cell[1]} key {before!r} -> {k!r}")
    return {"set": out, "said": said, "left": left}


# ---- what the import gate says: refused (another line, lines re-paired) and said and doubted (another column of the line) ----------

def _src(x: dict) -> str:
    """Where the figure or label was before this import: the table as it stood (its version), or a kept reading."""
    if x.get("reading") in (None, "content"):
        return "the table before this import" + (f" (v{x['version']})" if x.get("version") is not None else "")
    return f"reading {x['reading']}"


def _cell(x: dict) -> str:
    return f"{x['row']}/{x['col']} '{x['value']}' (at {x['from']} of {_src(x)})"


def _figs_of(x: dict) -> str:
    return " ".join((x.get("repaired") or {}).get("figs") or []) or "its figures"


def _span_cmd(ref, x: dict, order: list[str] | None = None) -> str | None:
    """`dig-a span` over the two columns a figure went between on its line (a value printed across both: centred over two heads)."""
    if not x.get("from_col") or x["from_col"] == x["col"]:
        return None
    a, b = x["from_col"], x["col"]
    if order and a in order and b in order and order.index(a) > order.index(b):
        a, b = b, a
    return f"dig-a span {ref}/{x['row']}/{a} --to {b} --align centre --seen \"…\""


def refusal(ref, hard: list[dict]) -> str:
    """The import gate's refusal (guide.teach): figures taken to another line, and lines re-paired (a line whose figures the reader has
    beside another label: its labels, codes or figures slid), each said as what it is."""
    from . import guide
    lines = [x for x in hard if _relabelled(x)]
    with_ = {}
    for x in hard:
        if x.get("of"):
            with_.setdefault(x["of"], []).append(x)
    rep_rows = {x["row"] for x in lines}
    figs = [x for x in hard if x not in lines and x.get("of") not in rep_rows]
    said = []
    if lines:
        said.append(f"{len(lines)} lines re-paired: " + "; ".join(
            f"{x['row']} '{x['value'][:40]}' has the figures the reader read on its {x['repaired']['figures']} "
            f"'{(x['repaired'].get('figures_label') or '').rstrip('. ')[:40]}'; the reader has this label on its {x['repaired']['label']}" + (" (the reader has these there: " + ", ".join(f"{y['col']} '{y['value']}'" for y in with_.get(x["row"], [])[:4]) + ")"
                                           if with_.get(x["row"]) else "")
            for x in lines[:6]) + (f" … and {len(lines) - 6} more" if len(lines) > 6 else ""))
    if figs:
        said.append(f"{len(figs)} figures taken to another line than any reader read them on: " + ", ".join(_cell(x) for x in figs[:8])
                    + (f" … and {len(figs) - 8} more" if len(figs) > 8 else ""))
    nxt = []
    if lines:
        r0 = lines[0]["row"]
        nxt.append(f"look at the print on a re-paired line (dig-a view {ref}/{r0}) and say which slid: the reader's figures against its "
                   f"labels (dig-a diagnose {ref} --kind shift --rows … --crop \"DPI: {r0}/COL=FIG\", then dig-a move {ref} --answers iNNN "
                   f"--rows … --from-col X --shift K), or its labels or codes against the figures (dig-a diagnose {ref} --kind labels "
                   f"--rows …; codes are moved with dig-a move --map, a label is said as printed with dig-a fix {ref}/rNNN/COL --to \"…\" "
                   "--seen \"…\" --reason …)")
    if figs:
        nxt.append(f"dig-a diagnose {ref} --kind shift|misplaced-column|… --rows … --cols … --crop \"DPI: rNNN/col=FIG …\" (what showed it), "
                   f"then dig-a move {ref} --answers iNNN --rows … --from-col X [--to-col Y] --shift K (or --map \"rNNN/X>rMMM/Y\"; slipped "
                   "lines: dig-a slips --move)")
    nxt.append("then import the structure over the table as it stands")
    return guide.teach(
        "figures come from the readers and stay on the line a reader read them on; taking one to another line is a command that records "
        "the move with the diagnosis it answers (R119), never a whole import. Structure passes, and a figure put in another column of "
        "its line is said and doubted, not refused",
        f"{ref}: " + "; ".join(said) + "; nothing was kept", nxt,
        escape=f"if the print really has these figures where your file puts them and no reader ever read them there, do not work around "
               f"this: `dig-a flag {ref} --why other --reason \"…\"` and say so in your report")


def _relabelled(x: dict) -> bool:
    """An entry that is a line said re-paired (its label cell), not a figure."""
    return bool((x.get("repaired") or {}).get("figures")) and "of" not in x


def said(ref, soft: list[dict], order: list[str] | None = None) -> str:
    """What the import says, keeping the file: figures put in another column of their line (each doubted on its cell once the file is
    the base), and lines re-paired where the reader's labels or codes slid against its figures (the figures stay as read)."""
    from . import guide
    lines = [x for x in soft if _relabelled(x)]
    figs = [x for x in soft if not _relabelled(x)]
    out = []
    if lines:
        out.append(guide.teach(
            "a line the file sets with another label than the one it had beside these figures is kept, and its label doubted "
            "(check:move) when the file is the base: only the print says whether the label is printed on the line of these figures",
            f"{len(lines)} lines re-paired: " + "; ".join(
                f"{x['row']} '{x['value'][:40]}' beside {_figs_of(x)} (beside them {_src(x)} had "
                f"'{(x['repaired'].get('figures_label') or '').rstrip('. ')[:40]}')" for x in lines[:6])
            + (f" … and {len(lines) - 6} more" if len(lines) > 6 else ""),
            [f"look at the print (dig-a view {ref}/{lines[0]['row']}): is each label printed on the line of its figures? Yes: confirm the "
             f"doubt (dig-a confirm {ref}/ROW/COL --issue iNNN --seen \"…\"), whichever slid in the reading",
             f"No: the table before had it right there: put the label back (dig-a fix {ref}/ROW/COL --to \"…\" --seen \"…\" --reason …) "
             f"or move the figures (dig-a diagnose {ref} --kind shift --rows … then dig-a move {ref} --answers iNNN)"],
            escape=f"if the page is otherwise, record what is true (`dig-a flag {ref} --why other --reason \"…\"`) and say so in your report"))
    if figs:
        sp = next((c for c in (_span_cmd(ref, x, order) for x in figs) if c), None)
        nxt = [f"look at the print (dig-a view {ref}/{figs[0]['row']}/{figs[0]['col']}): where it is printed in the file's column, "
               f"dig-a confirm {ref}/ROW/COL --seen \"…\""]
        if sp:
            nxt.append(f"one value printed across both columns (centred over two heads): {sp} (in a lines file: FIG{{span=2,centre}})")
        nxt.append(f"where the table before had it right: dig-a move {ref} --answers iNNN (the cell's doubt) --map \"ROW/COL>ROW/FROM\"")
        out.append(guide.teach(
            "a figure put in another column of its line than a reader read it in is kept, said here and doubted on its cell (check:move) "
            "when the file is the base: a reader's column fault, a line re-aligned after a label or key cell, a value printed across two "
            "columns, or nothing moved; the print says which",
            f"{len(figs)} figures in another column of their line: " + ", ".join(_cell(x) for x in figs[:8])
            + (f" … and {len(figs) - 8} more" if len(figs) > 8 else ""), nxt,
            escape=f"if none of these fits the page, record what is true (`dig-a flag {ref} --why other --reason \"…\"`) and say so in your report"))
    return "\n".join("  " + t.replace("\n", "\n  ") for t in out)


def raise_doubts(el, by: str, out=print) -> int:
    """The base, an import that put figures elsewhere on their line or set lines with other labels (its method's `moved`): a doubt
    check:move on each figure cell that still holds the figure (where it was as fields, so `dig-a move --answers` of it moves it back),
    and one per run of consecutive re-paired lines on the first line's label cell, asking what the print answers: is each label
    printed on the line of its figures (judge 20261123T172658-judge-6bbe: whichever slid in the reading, a right file looks alike)."""
    st = el.state()
    if not st.get("base"):
        return 0
    try:
        rd = el.reading(st["base"])
    except lib.DigaError:
        return 0
    n = 0
    order = [c["id"] for c in st["columns"]]
    pos = {r: k for k, r in enumerate(st["rows"])}
    held = lambda x: (st["rows"].get(x["row"]) or {}).get(x["col"], "").strip() == (x["value"] or "").strip()
    moved = (rd.get("method") or {}).get("moved") or []
    labels = sorted((x for x in moved if (x.get("repaired") or {}).get("kind") == "labels" and "of" not in x and x["row"] in pos and held(x)),
                    key=lambda x: pos[x["row"]])
    runs = []
    for x in labels:
        if runs and pos[x["row"]] == pos[runs[-1][-1]["row"]] + 1:
            runs[-1].append(x)
        else:
            runs.append([x])
    for run in runs:
        x0 = run[0]
        r, c = x0["row"], x0["col"]
        span = r if len(run) == 1 else f"{r}..{run[-1]['row']}"
        each = "; ".join(f"{x['row']} '{x['value'][:40]}': {_figs_of(x)}" for x in run[:8]) + (f" … and {len(run) - 8} more" if len(run) > 8 else "")
        iss = el.issue(r, c, f"the import set {'these lines' if len(run) > 1 else 'this line'} with another label than {_src(x0)} had beside "
                       f"the same figures ({each}). Is each label printed on the line of its figures? Look at the print (dig-a view "
                       f"{el.ref}/{r}). Yes: dig-a confirm {el.ref}/{r}/{c} --issue (this doubt) --seen \"…\", whichever slid in the "
                       f"reading. No: the table before had it right there: put the label back (dig-a fix {el.ref}/ROW/{c} --to \"…\" "
                       f"--seen \"…\" --reason …), or move the figures (dig-a diagnose {el.ref} --kind shift --rows {span} … then "
                       f"dig-a move {el.ref} --answers (this doubt) …)",
                       by, found_by="check:move",
                       detail={"rows": [x["row"] for x in run], "cols": [c], "kind": "re-paired", "reading": x0.get("reading"),
                               "version": x0.get("version"),
                               "lines": [{"row": x["row"], "label": x["value"], "figures": (x.get("repaired") or {}).get("figs") or [],
                                          "before_label": (x.get("repaired") or {}).get("figures_label"),
                                          "before_ids": {"figures": x["repaired"]["figures"], "label": x["repaired"]["label"]}}
                                         for x in run]})
        n += bool(iss)
    for x in moved:
        if x.get("repaired") or not held(x):
            continue
        r, c = x["row"], x["col"]
        sp = _span_cmd(el.ref, x, order)
        was = x.get("from_col") or x["from"].split("/", 1)[-1]
        iss = el.issue(r, c, f"the import put '{x['value']}' here; {_src(x)} had it in column {was} of this line. Is it printed in this "
                       f"column? Look at the print (dig-a view {el.ref}/{r}/{c}). Yes: dig-a confirm {el.ref}/{r}/{c} --issue (this doubt) "
                       f"--seen \"…\""
                       + (f"; printed once across both columns: {sp}" if sp else "")
                       + (f"; no, it is printed in {x['from_col']}: dig-a move {el.ref} --answers (this doubt) --map \"{r}/{c}>{r}/{x['from_col']}\""
                          if x.get("from_col") else ""),
                       by, found_by="check:move",
                       detail={"rows": [r], "cols": sorted({c, x.get("from_col") or c}), "value": x["value"], "from": x["from"],
                               "reading": x.get("reading"), "version": x.get("version")})
        n += bool(iss)
    if n:
        out(f"  {n} doubts check:move: figures the import put in another column of their line, and runs of lines it set with other "
            "labels; each settled on the print")
    return n
