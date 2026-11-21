"""Checks a table can run on itself. They say where to look, never what to write."""
from __future__ import annotations

import re

from . import numfmt
from .structure import NOT_DATA


def number(s: str | None, fmt=None):
    """The number a printed cell states, or None if it is not one, read with the book's number format (numfmt.of(slug); the older
    bool decimal_comma is still taken). Indisch t253 ('0,975' is 0.975 in a book whose decimal mark is the comma) and t106 ('27,—' is 27)
    are declarations of that book now (source.json "numbers"), not rules here."""
    return numfmt.value(s, fmt)


_GLUED_PERCENT = re.compile(r"^(?P<fig>.*?\d)\s+[\d.,]+\s*%\s*$", re.S)


def unglue_percent(s: str | None) -> str | None:
    """'657 524 31,86%': a figure with the italic percentage line printed under it, read into one cell (Indisch t246, t245A: no
    sum relation was found until the percent lines were split by script). The figure is what adds; a cell that is only a
    percentage stays a percentage (number() does not read it) and no sum includes it."""
    m = _GLUED_PERCENT.match(s or "")
    return m.group("fig") if m else s


def tolerance(spec):
    """A book's allowance for printed rounding (source.json "sum_tolerance": 2 = absolute; "1%" or 0.01 as a string with % = relative
    to the total). Returns (absolute, relative)."""
    if spec in (None, "", 0):
        return 0.0, 0.0
    if isinstance(spec, dict):
        return float(spec.get("abs", 0)), float(spec.get("rel", 0))
    if isinstance(spec, str) and spec.strip().endswith("%"):
        return 0.0, float(spec.strip()[:-1].replace(",", ".")) / 100
    return float(spec), 0.0


def _relation(vec, total, members, mean=False, tol=(0.0, 0.0)):
    """How well `total` equals the sum (or the mean) of `members`, position by position."""
    comparable, matches, bad, near = 0, 0, [], []
    big = 0
    for k, t in enumerate(vec[total]):
        ms = [vec[m][k] for m in members]
        if t is None or t == 0 or sum(m is not None for m in ms) < 2:
            continue
        if mean and any(m is None for m in ms):
            continue
        comparable += 1
        s = sum(m or 0 for m in ms)
        if (abs(s / len(ms) - t) <= (0.0051 if isinstance(t, float) else 0.5)) if mean else (abs(s - t) < 1e-9):
            matches += 1
            big = max(big, abs(t))
        elif not mean and abs(s - t) <= max(tol[0], tol[1] * abs(t)) + 1e-9:
            near.append((k, t, s))      # within the book's printed rounding (source.json "sum_tolerance"): listed, no doubt; never used to find a relation
        else:
            bad.append((k, t, round(s / len(ms), 3) if mean else s))
    return comparable, matches, bad, near, big


def _holds(comparable, matches):
    return matches >= 2 and matches / comparable >= 0.6


def mine_sums(ids: list[str], vec: dict[str, list], tol=(0.0, 0.0), no_total: set | None = None) -> list[dict]:
    """Find the arithmetic a table states about itself: a line that is the sum
    of the lines just before it (a block and its total); a grand total that is
    the sum of the blocks' totals and of loose lines between them; a line that
    is the mean of the lines before it. A relation is believed when it holds
    in most positions; where it then fails, something was misread or misprinted."""
    found, totals, in_block = [], [], set()
    block_of = {}             # a found total -> its members
    strong_block = set()      # members of blocks that hold in every position with 3 or more matches
    for i, total in enumerate(ids):
        best = None
        if no_total and total in no_total:
            continue        # a row recorded as data, heading, note or units is not a total (docs/faithful.md)

        def consider(members, of, mean=False):
            nonlocal best
            c, m, bad, near, big = _relation(vec, total, members, mean, tol)
            if mean and bad and (m < 3 or m / c < 0.75):
                # a mean within half a unit agrees by chance far more often than a sum: of the mean doubts settled by 2026-11-18 (Indisch,
                # IIA, Mulhall) the 19 from relations held in 2 of 3 places or under 3 in 4 were all false alarms (Indisch c003), and every
                # real misread or misprint (16) came from one held in 3 places or more and at least 3 in 4
                return
            if bad and c <= 3 and big <= 5:
                return      # two of three small counts (0, 1, 2) agree by chance: not enough to believe a relation and doubt the third (Indisch t35b)
            if bad and c <= 3 and of == "blocks":
                return      # a grand total of blocks believed from 2 of 3 positions is a coincidence as easily as a relation (Indisch p119: Tot. of a block + M. of the next)
            if c and _holds(c, m) and (best is None or (m / c, m) > (best["matches"] / best["comparable"], best["matches"])):
                best = {"total": total, "members": members, "comparable": c, "matches": m, "bad": bad, "near": near, "of": of}

        for j in range(i - 2, -1, -1):
            span = ids[j:i]
            if any(r in block_of and not set(block_of[r]) <= set(span) for r in span):
                continue      # a span that holds a block's total but cuts the block off from its members is not a sum (Indisch p119: Tot. of one block + M. of the next 'summed' to the V.F. line)
            consider(span, "lines")
        if best is None:
            units = [r for r in ids[:i] if r not in in_block]   # block totals and loose lines
            for k in range(2, len(units) + 1):
                consider(units[-k:], "blocks")
                if best:
                    break
            if in_block - strong_block:
                # a block found on weak evidence (it fails somewhere, or holds in 2 positions) may be a coincidence that hides its
                # lines from the grand total (Indisch t35b: 'Diphterie' read as the sum of the three lines above it, and the true
                # grand total then failed in 7 columns): also try the lines with the weak blocks' members left in, keep the better
                first = best
                best = None
                units = [r for r in ids[:i] if r not in strong_block]
                for k in range(2, len(units) + 1):
                    consider(units[-k:], "blocks")
                    if best:
                        break
                if first and (best is None or (first["matches"] / first["comparable"], first["matches"]) >= (best["matches"] / best["comparable"], best["matches"])):
                    best = first
        if best is None:
            # a total printed ABOVE its parts (Indisch t247: '8. Tapiocaproducten' then wortels, meel, flake ...): the lines below
            # that follow it up to where the sum stops holding; a line with no figures in the span adds nothing
            for j in range(i + 2, min(len(ids), i + 41)):
                consider(ids[i + 1:j + 1], "lines below")
        if best is None:
            for j in range(i - 3, -1, -1):
                consider(ids[j:i], "mean", mean=True)
        if best:
            found.append(best)
            if best["of"] == "lines below":
                totals.append(total)
                in_block.update(best["members"])
            elif best["of"] != "mean":
                totals.append(total)
                block_of[total] = best["members"]
                in_block.update(best["members"])
                if not best["bad"] and best["matches"] >= 3:
                    strong_block.update(best["members"])
            else:
                in_block.add(total)
    return found


_RATE_LABEL = re.compile(r"\bper\s*(1[\s._]?000|100|10[\s._]?000)\b|%|procent|percent|pro mille|‰", re.I)


def _strided_columns(ids, vec, tol):
    """A total column that adds every 2nd or 3rd column before it: granted / refused pairs, male / female / total triples
    (Indisch t27: 'total_granted' = the five '_granted' columns, with a '_refused' column between each; the contiguous search
    cannot see it, so `check` listed no column relation at all). Found by a looser search than the contiguous one, so it wants
    80% of the positions, not 60%."""
    found = []
    for i, total in enumerate(ids):
        best = None
        for k in (2, 3):
            members = ids[i - k::-k][::-1] if i - k >= 0 else []
            for m in range(2, len(members) + 1):
                sel = members[-m:]
                c, mt, bad, near, big = _relation(vec, total, sel, False, tol)
                if c and _holds(c, mt) and mt >= 3 and mt / c >= 0.8 and not (bad and c <= 3 and big <= 5) \
                        and (best is None or (mt / c, mt) > (best["matches"] / best["comparable"], best["matches"])):
                    best = {"total": total, "members": sel, "comparable": c, "matches": mt, "bad": bad, "near": near, "of": f"every {k}th column"}
        if best:
            found.append(best)
    return found


def _recorded(st: dict) -> dict[str, str]:
    return {r: v["role"] for r, v in (st.get("roles") or {}).items() if r in st["rows"]}


def _covered(st: dict) -> set:
    """Cells a span covers (not its anchor): printed, though the grid holds the value once. A span down rows covers its
    columns on the lines below its first row too."""
    return {(x, c) for r, ss in (st.get("spans") or {}).items() for sp in ss for x in [r] + list(sp.get("down") or [])
            for c in sp["cols"] if (x, c) != (r, sp["anchor"])}


_WORD = re.compile(r"[^\W\d_]{2}")
_STUB_NAME = re.compile(r"(labels?|stub|row_?labels?)", re.I)


def _carries_words(st: dict, col: str, fmt=None) -> list[str]:
    """The rows whose cell in `col` carries words (not a figure, with two letters running), when they are a fifth of its filled
    cells or two of them; [] otherwise."""
    vals = [(r, str(cells.get(col) or "").strip()) for r, cells in st["rows"].items()]
    vals = [(r, v) for r, v in vals if v.strip(" -–—_.…,\"'»„") != ""]
    words = [r for r, v in vals if number(unglue_percent(v), fmt) is None and _WORD.search(v)]
    return words if len(words) >= 2 or (words and len(words) * 5 >= len(vals)) else []


def holds_labels(st: dict, fmt=None) -> bool:
    """Does the table's first column hold the line labels (the stub)? Yes when its cells carry words (a fifth of its filled cells, or
    two of them: 'biscuits 27', '12 Rijst' beside codes like '27' and '1939', Indisch t247), when a line recorded as a heading
    (section, item) has its words there, or when the column is recorded as the labels (id or name 'label'). No when it is figures
    only: a table split across a spread prints its labels on the left page only, and the right page's first column is figures
    (Censo ejidal p92/t01) that add like any other."""
    if not st.get("columns"):
        return True
    c0 = st["columns"][0]
    if _STUB_NAME.fullmatch(str(c0["id"])) or _STUB_NAME.fullmatch(str(c0.get("name") or "")):
        return True
    rec = _recorded(st)
    if any(rec.get(r) in ("section", "item") and number(unglue_percent(str(st["rows"][r].get(c0["id"]) or "")), fmt) is None
           and _WORD.search(str(st["rows"][r].get(c0["id"]) or "")) for r in st["rows"]):
        return True
    return bool(_carries_words(st, c0["id"], fmt))


def first_column_may_add(st: dict, fmt=None) -> bool:
    """The first column is summed like any other column of figures (numeric, addable) unless it holds the labels (holds_labels) or
    stands left of them: figures printed before the labels key the line (a number, a code, a rate: the French tables' 'TAUX moyen
    d'évaluation' before 'PAYS de provenance'; the line numbers before the labels of Censo ejidal p33/t02), they are not a quantity
    of it."""
    if holds_labels(st, fmt):
        return False
    return not (len(st["columns"]) > 1 and _carries_words(st, st["columns"][1]["id"], fmt))


def table_sums(st: dict, fmt=None, sum_tolerance=None, as_printed: bool = True) -> list[dict]:
    """Sum relations down the rows and across the columns of an element's content. Recorded row roles are used (a data,
    heading, note, units or head row is never a total; note, units and head rows add nothing); a span is tried in each column it covers
    and the result says which reading closes (rel["span_readings"]).
    The first column takes part when it is figures by the same tests as any other column and neither holds the labels nor stands
    left of them (first_column_may_add): a right-hand page of a spread.
    `as_printed` (the default): cells with a ? are unread, also those other print has settled. With False they count with their
    restored value (R92), which is not relied on yet: with more cells readable the mined relations change and displace the
    recorded totals and blocks (Mappas pdf 42, 51, 57, 101: false failures; judge 20261118T141919-judge-3867). Recorded roles
    must come before mined relations first."""
    if not as_printed:          # R92: a cell other print settles counts with its value (asked for: see the note at the parameter)
        from .element import with_restored
        st = with_restored(st)
    return _table_sums(st, fmt, sum_tolerance)


def figure_columns(st: dict, fmt=None) -> list[int]:
    """The positions of the columns table_sums adds: figures (numeric), that add (addable), the first only when first_column_may_add."""
    return _table_sums(st, fmt, None, columns_only=True)


def first_column_adds(st: dict, fmt=None) -> bool:
    """Does the sum search take the table's first column as a column of figures (a right-hand page of a spread)?"""
    return 0 in figure_columns(st, fmt)


def value_columns(st: dict, fmt=None) -> list[str]:
    """The ids of the columns a sum or an identity may take a figure from: all but the first, and the first too when it adds
    (first_column_adds). What every check that once skipped 'the label column' uses."""
    ids = [c["id"] for c in st["columns"]]
    return ids if ids and first_column_adds(st, fmt) else ids[1:]


def _table_sums(st: dict, fmt=None, sum_tolerance=None, columns_only: bool = False):
    cols = [c["id"] for c in st["columns"]]
    rows = list(st["rows"])
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    grid = {r: [None if r in silent else number(unglue_percent(st["rows"][r].get(c)), fmt) for c in cols] for r in rows}
    names = {c["id"]: (c.get("name") or c["id"]).lower() for c in st["columns"]}
    heads: dict[str, str] = {}
    # the recorded printed header says what a column is (Dutch/English text, units): an average or a percentage does not add
    # (Indisch c080: 50 false sum doubts on t134b, 8 on t136, each 'Gem. p. leener / Average per borrower')
    for h in st.get("header") or []:
        for c in h.get("cols", []):
            if c in names:
                heads[c] = heads.get(c, "") + " " + str(h.get("text", "")).lower()
    # down the rows a span is read as printed: its value stands in every column it covers (each column's reading, counted or
    # not, is then tried and said by _span_readings); a grid holds it once, in one column, which is storage, not a reading
    spread = {r: list(v) for r, v in grid.items()}
    for r, ss in (st.get("spans") or {}).items():
        if r in spread and r not in silent:
            for sp in ss:
                v = number(unglue_percent(st["rows"][r].get(sp["anchor"])), fmt)
                for c in sp["cols"]:
                    if c in cols:
                        spread[r][cols.index(c)] = v

    def addable(k):
        """Percentages, indexes and columns of years do not add (Indisch Verslag t192: false sum doubts on both)."""
        if re.search(r"%|percent|procent|pct|p\.\s*c\.|index|ratio|verhouding|^years?$|^jaar|^année|per[\s_]*(1[\s._]?000|100\b|km|ha\b|head|hoofd|inw)|‰|dichtheid|density", names[cols[k]]):
            return False
        if re.search(r"\bgem\.|gemiddeld|\baver\.|\baverages?\b|\bavg\b|\bmean\b|%|percent|procent", names[cols[k]] + " " + heads.get(cols[k], "")):
            return False
        # a rate per unit, per head or per cent, a price or a ratio does not add (Mulhall c050: 9 false doubts on pdf 58-60, 'Shillings
        # per Inhabitant', 'per ton', 'Rate')
        if re.search(r"(^|[\s_./])per([\s_.]|$)|(^|[\s_])(rates?|ratio|proportion|prices?|each)([\s_.,]|$)|per\s*(cent|head|acre|ton|inhab)",
                     names[cols[k]] + " " + heads.get(cols[k], "")):
            return False
        if re.fullmatch(r"\s*((jaar|years?|ann[ée]es?|jahre?|anno|año)\s*/?\s*)+", heads.get(cols[k], ""), re.I):
            return False        # a column of years is a label, not figures (Indisch t221 'Jaar / Year': sum slips hidden until left out)
        vals = [grid[r][k] for r in rows if grid[r][k] is not None]
        # the printed line numbers of a page (1, 2, 3 … running down, often repeated at the right edge of a right-hand page so the
        # lines can be followed across the fold): a count of lines, never a figure that adds (Censo ejidal pdf 28, 204: one false
        # sum doubt per block on every right page)
        # (a column named for numbers, or a run from 1: figures that happen to run 11, 12, 13 … are figures)
        if len(vals) >= 4 and all(float(v).is_integer() for v in vals) and all(b - a == 1 for a, b in zip(vals, vals[1:])) and \
                (vals[0] == 1 or re.match(r"(n|no|nr|nos|num\w*|n[°º]|#|line|lin|regel\w*|ligne|row|r[ée]f)([\s_.]|$)", names[cols[k]])):
            return False
        return not (vals and all(float(v).is_integer() and 1700 <= v <= 2050 for v in vals))
    def numeric(k):
        """A column of figures, however many of its cells are dashes (Indisch t250: 15 of 48 cells filled in Dalny/Korea, and leaving it
        out broke the row sums); a text column has many filled cells that are not figures."""
        n = sum(spread[r][k] is not None for r in rows)
        text = sum(spread[r][k] is None and (st["rows"][r].get(cols[k]) or "").strip(" -–—_.") != "" for r in rows)
        return n >= 2 and n >= 2 * text
    # the label column never adds: labels that carry codes ('27', '1939', '12 Rijst') made it look like a column of figures and
    # a failing column in every row sum (Indisch t247). A first column that is figures, not labels and not left of them adds (the
    # right-hand page of a spread, whose labels are printed on the left page only: Censo ejidal p34 r007/i, p70 r009/g were not
    # checked; first_column_may_add)
    numeric_cols = [k for k, c in enumerate(cols) if (k > 0 or first_column_may_add(st, fmt)) and numeric(k) and addable(k)]
    first = bool(numeric_cols) and numeric_cols[0] == 0
    if columns_only:
        return numeric_cols
    out = []
    # two lists printed side by side (Mulhall: label | tons | £ || sundries | £) share their lines but not their totals: a word column
    # between figure columns starts another list, summed on its own; the recorded roles describe the first list's lines (c048)
    def wordy(k):
        vals = [(st["rows"][r].get(cols[k]) or "").strip() for r in rows]
        vals = [v for v in vals if v.strip(" -–—_.…,\"") != ""]
        return len(vals) >= 2 and sum(number(v, fmt) is None and not re.search(r"\d", v) and bool(re.search(r"[^\W\d_]{2}", v)) for v in vals) * 2 > len(vals)
    splits = [k for k in range(1 if first else 2, len(cols)) if not numeric(k) and wordy(k) and any(j < k for j in numeric_cols) and any(j > k for j in numeric_cols)]
    groups, cur = [], []
    for k in numeric_cols:
        if cur and any(cur[-1] < s_ < k for s_ in splits):
            groups.append(cur)
            cur = []
        cur.append(k)
    if cur:
        groups.append(cur)
    no_total = {r for r, v in rec.items() if v not in ("total", "subtotal")}
    for gi, grp in enumerate(groups):
        down = {r: [spread[r][k] for k in grp] for r in rows}
        for rel in mine_sums(rows, down, tolerance(sum_tolerance), (no_total or None) if gi == 0 else None):
            rel["axis"] = "rows"
            rel["bad"] = [{"row": rel["total"], "col": cols[grp[k]], "printed": t, "sum": s} for k, t, s in rel["bad"]]
            rel["near"] = [{"row": rel["total"], "col": cols[grp[k]], "printed": t, "sum": s} for k, t, s in rel["near"]]
            if len(groups) > 1:
                rel["list"] = gi + 1
            out.append(rel)
    ncols = [cols[k] for k in numeric_cols]
    # a line of rates ('Per 1000 Europeanen', '% of total') does not add across: left out of the column relations (Indisch t35b: printed 10,62, 'sum' 21,07)
    rate_row = {r: bool(_RATE_LABEL.search(" ".join(str(v) for v in st["rows"][r].values() if number(v, fmt) is None))) for r in rows}
    across = {cols[k]: [None if rate_row[r] else grid[r][k] for r in rows] for k in numeric_cols}
    # the strided search keeps empty columns in their place (a 'refused' column that is all dashes still counts as one of the pair)
    every = {cols[k]: [None if rate_row[r] else grid[r][k] for r in rows] for k in range(0 if first else 1, len(cols))}
    contiguous = [rel for grp in groups for rel in mine_sums([cols[k] for k in grp], {cols[k]: across[cols[k]] for k in grp}, tolerance(sum_tolerance))]
    seen = {r["total"] for r in contiguous}
    for rel in contiguous + [r for r in _strided_columns(cols[0 if first else 1:], every, tolerance(sum_tolerance)) if r["total"] not in seen]:
        rel["axis"] = "columns"
        rel["bad"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["bad"]]
        rel["near"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["near"]]
        out.append(rel)
    # a cell not fully read ('4.8?3$392') states no number: a sum it takes part in is not checked there, never failed (it was read as
    # a blank, and the total then "did not add": Mappas pdf 9 resumo, two false doubts on cells that each had a value to use)
    held = {(r, c) for r in rows for c in cols if "?" in str(st["rows"][r].get(c) or "")}
    if held:
        for rel in out:
            cells = (lambda b: [(rel["total"], b["col"])] + [(m, b["col"]) for m in rel["members"]]) if rel["axis"] == "rows" else \
                    (lambda b: [(b["row"], rel["total"])] + [(b["row"], m) for m in rel["members"]])
            keep = [b for b in rel["bad"] if not any(x in held for x in cells(b))]
            if len(keep) != len(rel["bad"]):
                rel["unread"] = [b for b in rel["bad"] if b not in keep]
                rel["bad"] = keep
    # a total figure already in a relation found across the columns is not tried again: (line, column) where that relation compares
    mined = {(rel["total"], cols[k]) for rel in out if rel["axis"] == "rows" for k in numeric_cols
             if spread[rel["total"]][k] is not None and sum(spread[m][k] is not None for m in rel["members"]) >= 2}
    out += block_sums(st, rows, cols, grid, numeric_cols, rec, fmt, tolerance(sum_tolerance), mined)
    if st.get("spans"):
        for rel in out:
            if not rel.get("terms"):
                _span_readings(st, rel, cols, grid, fmt, tolerance(sum_tolerance))
    # a yield (a quantity per area or per head: rate_column) is no sum: where it fails, it is said (rel["rate"]), never a doubt. The
    # search above still weighs its places as before: left out of the weighing, relations held in 5 of 8 places over FAO's rounded
    # totals were believed (fao-crops-1949 p36, p91-97: 14 false doubts, run 20261119T010052-tool-7583)
    # a line of the sum whose cell has digits but is not a figure as the book prints them ('78!': a stray '!' for a 1) states no number,
    # and the sum counted it as nothing: said on each failure that has one, so the explanation tries it first and the doubt names it
    # (anuario-es-1943 pdf 65: Barcelona 1942 '78!', the column off by 781, 'no likely cause found'). A total that is not a figure is
    # not compared at all: said too (rel["unfigured"]); the figure check raises a doubt on the cell itself (stray_cells)
    for rel in out:
        for b in rel.get("bad") or []:
            nf = not_figure_cells(st, rel, b, fmt)
            if nf:
                b["not_figures"] = nf
        if not rel.get("terms") and rel.get("of") != "mean":
            unf = []
            if rel["axis"] == "rows":
                for c in cols:
                    t = _cell_text(st["rows"][rel["total"]].get(c))
                    if numfmt.not_a_figure(unglue_percent(t), fmt) and sum(grid[m][cols.index(c)] is not None for m in rel["members"]) >= 2:
                        unf.append({"row": rel["total"], "col": c, "text": t.strip()})
            else:
                for r in rows:
                    t = _cell_text(st["rows"][r].get(rel["total"]))
                    if r not in silent and numfmt.not_a_figure(unglue_percent(t), fmt) and \
                            sum(grid[r][cols.index(m)] is not None for m in rel["members"] if m in cols) >= 2:
                        unf.append({"row": r, "col": rel["total"], "text": t.strip()})
            if unf:
                rel["unfigured"] = unf
    rates = {cols[k] for k in numeric_cols if rate_column(names[cols[k]], heads.get(cols[k], ""))}
    for rel in out if rates else ():
        moved = [b for b in rel.get("bad") or [] if b["col"] in rates]
        if moved:
            rel["bad"] = [b for b in rel["bad"] if b["col"] not in rates]
            rel["rate"] = moved
    return out


def _cell_text(v) -> str:
    """A cell's printed text: a cell kept as a dict (a reading's {'text': …, 'col_span': …}) is its text, never its keys' digits."""
    if isinstance(v, dict):
        v = v.get("text")
    return "" if v is None else str(v)


def sum_cells(rel: dict, b: dict) -> tuple[list[tuple], list[tuple]]:
    """(total cells, line cells) of a relation at the position of one failure `b` ({row, col}), as table_sums gives them."""
    if rel.get("terms"):
        return [(r, c) for r, c, _ in rel["terms"]["total"]], [(r, c) for r, c, _ in rel["terms"]["members"]]
    if rel["axis"] == "rows":
        return [(rel["total"], b["col"])], [(m, b["col"]) for m in rel["members"]]
    return [(b["row"], rel["total"])], [(b["row"], m) for m in rel["members"]]


def not_figure_cells(st: dict, rel: dict, b: dict, fmt=None) -> list[dict]:
    """The lines of a failing sum whose cell has digits but states no number as the book prints figures (numfmt.not_a_figure: '78!',
    '1!.445', a figure with a footnote key glued on), which the sum counts as nothing: [{row, col, text}]. A sum read from recorded
    totals (block_sums) takes only the lines with a figure: the lines of its block between them that are not one are named here too.
    Blanks, dashes and marks with no digit, and a held '?', are not named: they stay what they are."""
    rows = list(st["rows"])
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    tcells, mcells = sum_cells(rel, b)
    if rel.get("terms") and mcells:
        pos = {r: i for i, r in enumerate(rows)}
        mcols = sorted({c for _, c in mcells})
        lo = min(pos[r] for r, _ in mcells if r in pos)
        hi = max(pos[r] for r, _ in tcells if r in pos)
        for r in rows[lo:hi]:
            if r in silent or rec.get(r) in ("total", "subtotal"):
                continue
            mcells += [(r, c) for c in mcols if (r, c) not in mcells]
    out = []
    for r, c in mcells:
        if r in silent:
            continue
        t = _cell_text((st["rows"].get(r) or {}).get(c))
        if numfmt.not_a_figure(unglue_percent(t), fmt):
            out.append({"row": r, "col": c, "text": t.strip()})
    return out


_LETTER_DIGIT = re.compile(r"\d[^\W\d_]|[^\W\d_]\d")


def stray_cells(st: dict, fmt=None) -> list[dict]:
    """Cells of a column of figures that are figures but for characters a reader put for digits it did not make out ('78!', '1!.445',
    '3.4O5'), by the book's own number format (numfmt.stray_figure): [{row, col, text, kind, stray, reads, values}]. A column of figures:
    not the stub, with three figures or more and at least twice as many figures as cells of other text; lines recorded as headings,
    notes, units or heads are left out. A letter at a figure's edge ('10B') is a code as often as a misread: taken only in a column
    with no other cell where letters and digits touch; a column where they touch in three cells or more holds codes and keeps its
    letters ('I 1937', 'No. 4b'); a '!' or '|' is taken in any column of figures (kind "stray"). A cell of digits and the marks of
    figures only that does not group as the book prints figures ('1,412,996' in a book of points, '3.603.6', '24.', two figures read
    into one cell) is named too (kind "marks", no reading). What the book's format declares (its part marks, 'none' marks, figures in
    parentheses) is a figure and never named here; a footnote key, a percent sign, a code or a unit beside a figure is not this."""
    if not st.get("columns") or not st.get("rows"):
        return []
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    cols = [c["id"] for c in st["columns"]]
    stub = holds_labels(st, fmt)
    out = []
    for k, c in enumerate(cols):
        if k == 0 and stub:
            continue
        vals = [(r, _cell_text(st["rows"][r].get(c)).strip()) for r in st["rows"] if r not in silent]
        vals = [(r, v) for r, v in vals if v]
        figs = sum(number(unglue_percent(v), fmt) is not None for _, v in vals)
        other = sum(number(unglue_percent(v), fmt) is None and v.strip(" -–—_.…·,\"'»„") != "" for _, v in vals)
        if figs < 3 or figs < 2 * other:
            continue
        lettered = [r for r, v in vals if _LETTER_DIGIT.search(v)]
        for r, v in vals:
            x = numfmt.stray_figure(v, fmt)
            if x:
                if x["edge_letter"] and [q for q in lettered if q != r]:
                    continue
                if x["letters"] and len(lettered) >= 3 and not any(ch in numfmt.STRAY_SYMBOLS for ch in x["stray"]):
                    continue            # a column where letters touch digits in three cells or more holds codes
                out.append({"row": r, "col": c, "text": v, "kind": "stray", "stray": x["stray"], "reads": x["reads"], "values": x["values"]})
            elif _MARKS_ONLY.fullmatch(v) and numfmt.not_a_figure(v, fmt):
                # digits and the marks of figures only, but not grouped as the book prints figures: '1,412,996' in a book of points,
                # '3.603.6', '24.', two figures read into one cell ('1.460\n1.900')
                out.append({"row": r, "col": c, "text": v, "kind": "marks", "stray": "", "reads": [], "values": []})
    return out


_MARKS_ONLY = re.compile(r"[+\-−–]?\s*[\d.,]+(?:\s+[\d.,]+)*")


def rate_column(name: str, head: str = "") -> bool:
    """Is a column a yield or a price, a quantity per area, per head or per unit sold, written as a unit ('100 kg/hectare', 'q/ha',
    'bu/acre', 'quintaux par hectare', 'precio del q.m.'), in its name or its recorded printed head? The FAO crop yearbooks print
    'Yield - Rendement' over '100 kg/hectare' beside area and production: a continent's or the world's yield is no sum of its
    countries' (fao-crops-1952 p61 r042, 4 false sum doubts; fao-crops-1949 p34 8; all settled 'not an error'). A price column
    ('PRECIO DEL Q.M.', anuario-es-1932 cereales-a/leguminosas, ~58 false sum doubts across 8 pages) is no sum either, for the same
    reason: both are a figure per unit, not a count or a harvest. The word alone is not a rate: 'Yield, Million Bushels' (Mulhall
    p58 t104) and 'Normale opbrengst / Normal yield' (Indisch t200) are harvests that add."""
    t = f"{name or ''} {head or ''}".lower()
    return bool(_RATE_UNIT.search(t) or _PER_AREA.search(t) or _PRICE.search(t))


# a quantity per area or per head, with a slash: '100 kg/hectare', 'kg/ha', 'q/ha', 't/ha', 'm. t. /hectare', 'bu/acre', 'lb/acre'
# an abbreviation may carry its own stops ('h.a', 'h.a.' for hectárea, as a table narrow on space prints it)
_AREA = r"(ha|h\.\s*a\.?|hect\w*|hekt\w*|ettar\w*|acres?|ac|bouws?|head|t[êe]te|kopf|cabeza|capita|inhab\w*)"
_RATE_UNIT = re.compile(r"(?<![^\W\d_])(kg|kgs|kilos?|kilogram\w*|q|qx|qu|ql|quintal\w*|dz|dt|doppelzentner|t|tons?|tonnes?|bu|bush\w*|"
                        r"lbs?|cwt|hl|hectol\w*|piculs?|pikols?)\.?\s*/\s*" + _AREA + r"(?![^\W\d_])")
# the same in words: 'par hectare', 'pro Hektar', 'por hectárea', 'je ha', 'à l'hectare', 'all'ettaro' ('per …' does not add already)
_PER_AREA = re.compile(r"(?<![^\W\d_])(par|pro|por|je|à\s+l'|a\s+la|all')\s*" + _AREA + r"(?![^\W\d_])")
# a price (what one unit sells or buys for, a figure per unit, never a count): 'precio', 'price', 'prix', 'preis', 'prezzo', with
# or without naming what it is a price of ('precio del q.m.', 'prix du quintal')
_PRICE = re.compile(r"(?<![^\W\d_])(precios?|prices?|prix|preis\w*|prezz\w*)(?![^\W\d_])")


def _unit_key(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().rstrip(".").casefold()


def sub_columns(st: dict, fmt=None) -> dict:
    """Columns that hold the small unit of the quantity in the column on their left, by the book's declaration (source.json
    "numbers".sub_units) and what the table prints: {sub column: {"main": column, "radix": {row: radix}, "mark": printed}}. A column is
    one when a units line of the table (role units) or its column head prints a declared mark there. Where the units lines of a
    column print different marks (blocks in different units), each holds from its line down to the next; the lines above the first
    have no radix (their unit was printed on another page) unless the column prints one mark only."""
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt
    decl = {_unit_key(m): (m, r) for m, r in (fmt.sub_units or ())}
    if not decl:
        return {}
    cols = [c["id"] for c in st["columns"]]
    rows = list(st["rows"])
    rec = _recorded(st)
    out = {}
    for k, c in enumerate(cols):
        if k < 2:
            continue
        marks = [(i, _unit_key(st["rows"][r].get(c))) for i, r in enumerate(rows) if rec.get(r) == "units" and _unit_key(st["rows"][r].get(c))]
        heads = [_unit_key(h.get("text")) for h in st.get("header") or [] if h.get("cols") == [c]]
        marks = [(i, m) for i, m in marks if m in decl]
        heads = [m for m in heads if m in decl]
        if not marks and not heads:
            continue
        radix = {}
        if len({m for _, m in marks} | set(heads)) == 1:
            r_ = decl[(marks[0][1] if marks else heads[0])][1]
            radix = {r: r_ for r in rows}
        else:
            cur = decl[heads[0]][1] if heads else None
            at = dict(marks)
            for i, r in enumerate(rows):
                if i in at:
                    cur = decl[at[i]][1]
                radix[r] = cur
        out[c] = {"main": cols[k - 1], "radix": radix, "mark": decl[(marks[0][1] if marks else heads[0])][0]}
    return out


def compound_text(v, radix: int | None) -> str:
    """A quantity held in its small unit, as the two columns print it: 201909 with radix 32 -> '6.309 + 21/32'."""
    if not radix:
        return str(int(v) if float(v).is_integer() else v)
    sign = "-" if v < 0 else ""
    a, b = divmod(abs(int(v)), radix)
    return f"{sign}{a:,}".replace(",", ".") + f" + {b}/{radix}"


_HELD, _NOUNIT = "held", "no unit"


def _through(t, s, offs: list) -> list | None:
    """The block totals (of those that are off) whose own differences account for a total of totals not closing: the fewest
    whose lines, put in place of their printed totals, make it close. None when no choice does (at most 8 are tried)."""
    from itertools import combinations
    offs = offs[:8]
    for n in range(1, len(offs) + 1):
        for pick in combinations(offs, n):
            if abs(t - (s - sum(o for _, o in pick))) < 1e-9:
                return [m for m, _ in pick]
    return None


def _places(s) -> int:
    """How many decimals a printed figure shows (0 for a whole number or no figure)."""
    return _decimals(str(s or "")) or 0
_BLOCK_OF = {"same": "block", "stepped": "block, total in the next column", "totals": "totals"}


def block_sums(st: dict, rows, cols, grid, numeric_cols, rec, fmt=None, tol=(0.0, 0.0), skip: set | None = None) -> list[dict]:
    """The sums of a table whose totals are recorded (roles subtotal, total): tall lists of blocks, each a run of lines and its
    total, which the search across columns (mine_sums) cannot believe because a line has one or two figures (Mappas pdf 28, 187:
    'no sum relations found' on pages of twenty blocks). For each total line and each column it has a figure in, the lines it can be
    the sum of, read from the layout:

      block                              the lines with a figure in that column since the total line before;
      block, total in the next column    the total stands one column to the right of its lines (an inner and an outer money column):
                                         the lines of the nearest column to the left that the total line leaves blank, since the
                                         total before in its own column;
      totals                             the totals above in its column, with the lines that belong to no block (a line carried from
                                         the page before, role carried): a page or grand total.

    A quantity over two columns (sub_columns) adds as one. A kind is believed when it closes for two total figures of the table or
    more and for at least 6 in 10 of those it can be tried on, by its own record; where a believed sum then fails, something was misread or misprinted. A sum with a cell not fully read ('1?2') is not checked. A total of totals that closes when a block total that is itself off is
    replaced by its lines is not a failure of its own (`through`: those block totals; the slip is there). Relations carry `terms` (the cells and their weights), `at`
    (the total's column) and `member_col` where the lines stand in another column."""
    totals = [r for r in rows if rec.get(r) in ("subtotal", "total")]
    if not totals:
        return []
    subs = sub_columns(st, fmt)
    sub_of = {v["main"]: s for s, v in subs.items()}
    idx = {c: k for k, c in enumerate(cols)}
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    V = []                                # virtual columns: (id, sub column or None), left to right
    for k in numeric_cols:
        c = cols[k]
        if c in subs:
            continue
        V.append((c, sub_of.get(c) if sub_of.get(c) in [cols[j] for j in numeric_cols] or sub_of.get(c) in subs else None))
    raw = lambda r, c: str(st["rows"][r].get(c) or "")

    def terms(r, v):
        c, s = V[v]
        if s is None:
            return [(r, c, 1)]
        R = subs[s]["radix"].get(r)
        return [(r, c, R), (r, s, 1)]

    def val(r, v):
        if r in silent:
            return None
        c, s = V[v]
        if "?" in raw(r, c) or (s and "?" in raw(r, s)):
            return _HELD
        m = grid[r][idx[c]]
        if s is None:
            return m
        b = grid[r][idx[s]]
        if m is None and b is None:
            return None
        R = subs[s]["radix"].get(r)
        if R is None:
            return _NOUNIT
        return (m or 0) * R + (b or 0)

    is_tot = lambda r: rec.get(r) in ("subtotal", "total")
    pos = {r: i for i, r in enumerate(rows)}
    cands = {}                            # (total row, v) -> [(kind, members, member v)]
    for T in totals:
        i = pos[T]
        for v in range(len(V)):
            if val(T, v) is None or (T, V[v][0]) in (skip or ()):
                continue
            # totals printed one under another with no lines between. Two layouts print so, and the figures say which:
            #   parts and their total (French p289: 'Pays étrangers', 'Colonies et pays de protectorat', then the total, the colony
            #   lines printed among the foreign ones): the last adds all the lines above the run, and which lines each part adds is
            #   not said by the layout, so the parts are not tried;
            #   a block's total with the page total under it (Mappas pdf 28): the last does not add those lines, and each is tried
            #   as it stands.
            j = i
            k = i
            while k + 1 < len(rows) and is_tot(rows[k + 1]) and val(rows[k + 1], v) is not None:
                k += 1
            f = i
            while f > 0 and is_tot(rows[f - 1]) and val(rows[f - 1], v) is not None:
                f -= 1
            if k > f:                       # T stands in a run rows[f..k]
                bef = [r for r in rows[:f] if rec.get(r) in ("section", "item") or (is_tot(r) and val(r, v) is not None)]
                p0 = pos[bef[-1]] if bef else -1
                above = [val(r, v) for r in rows[p0 + 1:f] if not is_tot(r) and val(r, v) is not None]
                last = val(rows[k], v)
                run_v = [val(r, v) for r in rows[f:k]]
                ok = lambda xs: not any(x in (_HELD, _NOUNIT) for x in xs + [last])
                # parts and their total: the last is the sum of the totals above it in the run (518 + 16 = 534), or of the lines
                parts = (len(run_v) >= 2 and ok(run_v) and abs(last - sum(run_v)) < 1e-9) or (len(above) >= 2 and ok(above) and abs(last - sum(above)) < 1e-9)
                if parts and i < k:
                    continue
                if parts:
                    j = f
            # the lines of a block end at the total before: one with a figure in this column, or in the next (a total set one
            # column to the right of its lines closed them)
            # ... or at a heading (the lines of another item are not this total's)
            before = [r for r in rows[:j] if rec.get(r) in ("section", "item") or (is_tot(r) and (val(r, v) is not None or (v + 1 < len(V) and val(r, v + 1) is not None)))]
            p = pos[before[-1]] if before else -1
            got = []
            same = [r for r in rows[p + 1:i] if not is_tot(r) and val(r, v) is not None]
            if len(same) >= 2 and not all(rec.get(r) == "carried" for r in same):
                got.append(("same", same, v))
            a = v - 1                       # the column just to the left, blank on the total's line
            if a >= 0 and V[v][1] is None and V[a][1] is None and val(T, a) is None:
                before = [r for r in rows[:j] if rec.get(r) in ("section", "item") or (is_tot(r) and val(r, v) is not None)]
                q = pos[before[-1]] if before else -1
                ms = [r for r in rows[q + 1:i] if not is_tot(r) and val(r, a) is not None]
                # the total's own column is empty down the block (but for a line carried from the page before)
                if ms and all(val(r, v) is None or rec.get(r) == "carried" for r in rows[q + 1:i] if not is_tot(r)):
                    got.append(("stepped", ms, a))
            if got:
                cands[(T, v)] = got
    for T in totals:                        # a total line with no lines of its own: the total of the totals above, and of the lines in
        i = pos[T]                          # no block (a line carried from the page before)
        for v in range(len(V)):
            if (T, v) in cands or rec.get(T) != "total" or val(T, v) is None or (T, V[v][0]) in (skip or ()):
                continue
            grand = [r for r in rows[:i] if rec.get(r) == "total" and val(r, v) is not None]
            g = pos[grand[-1]] if grand else -1
            # a line above a total of its column is in that total's block, whether the block was tried or not (a block of one line
            # and its subtotal: Mappas pdf 9); a carried line is in none
            # ... but not when that total's own lines stand one column to the left: a figure in the total's column beside them is
            # a line of its own (Mappas pdf 28: the duty of a second rate, printed on its own line of the importancia column)
            tots = [pos[r] for r in rows[g + 1:i] if is_tot(r) and val(r, v) is not None]
            stepped = {pos[t] for (t, v_), got in cands.items() if any(k == "stepped" for k, _, _ in got)}
            nxt = lambda r: next((x for x in tots if x > pos[r]), None)
            tot = [r for r in rows[g + 1:i] if val(r, v) is not None
                   and (is_tot(r) or rec.get(r) == "carried" or nxt(r) is None or nxt(r) in stepped)]
            if len(tot) >= 2 and any(is_tot(r) for r in tot):
                cands[(T, v)] = [("totals", tot, v)]

    def measure(T, v, kind, ms, mv):
        t = val(T, v)
        vs = [val(r, mv) for r in ms]
        if t in (_HELD, _NOUNIT) or any(x in (_HELD, _NOUNIT) for x in vs):
            who = [T] * (t in (_HELD, _NOUNIT)) + [r for r, x in zip(ms, vs) if x in (_HELD, _NOUNIT)]
            return None, who
        return t, sum(vs)

    fam = {k: [0, 0] for k in _BLOCK_OF}          # kind -> [closes, tried]
    chosen = {}
    for key, got in cands.items():
        res = [(k, ms, mv, measure(key[0], key[1], k, ms, mv)) for k, ms, mv in got]
        closing = [x for x in res if x[3][0] is not None and abs(x[3][0] - x[3][1]) < 1e-9]
        if closing:
            chosen[key] = closing[0]
            fam[closing[0][0]][0] += 1
            fam[closing[0][0]][1] += 1
        else:
            chosen[key] = res                      # decided below, when it is known which kinds the table shows
    for key, res in list(chosen.items()):
        if isinstance(res, tuple):
            continue
        res.sort(key=lambda x: -fam[x[0]][0])
        chosen[key] = res[0]
        if res[0][3][0] is not None:
            fam[res[0][0]][1] += 1
    off = {(T, v): t - s for (T, v), (kind, ms, mv, (t, s)) in chosen.items() if kind != "totals" and t is not None}
    thru = {}
    for (T, v), (kind, ms, mv, (t, s)) in chosen.items():
        if kind == "totals" and t is not None and abs(t - s) >= 1e-9:
            thr = _through(t, s, [(m, off[(m, v)]) for m in ms if off.get((m, v))])
            if thr:
                thru[(T, v)] = thr
                fam["totals"][0] += 1
    out = []
    # (`off`: what each block total is off by, printed less its lines; a total of totals that agrees with the lines, not with a
    # block total that is itself off, has no slip of its own)
    for (T, v), (kind, ms, mv, (t, s)) in chosen.items():
        c_, t_ = fam[kind]
        believed = c_ >= 2 and c_ / t_ >= 0.6          # each kind on its own record in this table, never on another kind's
        R = subs[V[v][1]]["radix"].get(T) if V[v][1] else None
        rel = {"total": T, "members": ms, "axis": "rows", "of": _BLOCK_OF[kind], "at": V[v][0], "comparable": 0 if t is None else 1, "matches": 0,
               "bad": [], "near": [], "family": list(fam[kind]),
               "terms": {"total": [list(x) for x in terms(T, v)], "members": [list(x) for r in ms for x in terms(r, mv)]}}
        if V[mv][0] != V[v][0]:
            rel["member_col"] = V[mv][0]
        if R:
            rel["radix"], rel["sub_col"] = R, V[v][1]
        if not believed:
            # too few of this kind close in the table to rely on it: said (dig-a check prints it), never a doubt, and no cell is
            # held by it (Mappas pdf 187: four value blocks dropped without a line)
            rel["unbelieved"] = "closes" if t is not None and abs(t - s) < 1e-9 else "not checked" if t is None else "does not close"
            rel["comparable"] = 0
            if t is not None and abs(t - s) >= 1e-9:
                rel["would"] = {"row": T, "col": V[v][0], "printed": t, "sum": s}
        elif t is None:
            rel["unchecked"] = s                    # the lines not fully read (or with no unit known): the sum cannot be tried
        elif abs(t - s) < 1e-9:
            rel["matches"] = 1
        elif not R and _places(raw(T, V[v][0])) < max(_places(raw(r, V[mv][0])) for r in ms) and abs(t - s) < 10 ** -_places(raw(T, V[v][0])):
            # a total printed to fewer decimals than its lines is rounded: within one of its last place it agrees (FAO p103: Total 1, lines 0.2 + 1.3)
            rel["near"].append({"row": T, "col": V[v][0], "printed": t, "sum": s})
        elif (T, v) in thru:
            # Mappas pdf 28: a block total misprinted 1.000$000 too high, the page total right by the lines
            thr = thru[(T, v)]
            rel["through"], rel["through_off"] = thr, sum(off[(m, v)] for m in thr)
            rel["near"].append({"row": T, "col": V[v][0], "printed": t, "sum": s})
        else:
            b = {"row": T, "col": V[v][0], "printed": t, "sum": s}
            if R:
                b.update(printed_text=compound_text(t, R), sum_text=compound_text(s, R), diff_text=compound_text(t - s, R))
            elif float(t).is_integer() and float(s).is_integer():
                # the figures as the book writes them (14.081$260), not as plain numbers
                like = raw(T, V[v][0]).strip()
                wr = lambda x: ("-" if x < 0 else "") + numfmt.regroup(str(abs(int(x))), like, fmt)
                b.update(printed_text=like, sum_text=wr(s), diff_text=wr(t - s))
            (rel["near"] if abs(t - s) <= max(tol[0], tol[1] * abs(t)) + 1e-9 else rel["bad"]).append(b)
        out.append(rel)
    return out


def _span_readings(st, rel, cols, grid, fmt, tol):
    """A value printed across columns (a span) is held once, in its anchor column. Where a relation touches one, try it both
    ways and say which closes: down the rows, per column, with the spanned values counted in that column or not; across a
    line, counted once (as held) or in each column it covers. A failure that one reading closes is no longer a failure: it
    moves to rel["span_closes"] with the reading that closes it."""
    spans = {r: ss for r, ss in st["spans"].items() if r in st["rows"]}
    readings, closes = [], []

    def val(r, c):
        return grid[r][cols.index(c)]

    def ok(t, ms):
        if t is None or t == 0 or sum(m is not None for m in ms) < min(2, len(ms)):
            return None
        d = abs(sum(m or 0 for m in ms) - t)
        return d < 1e-9 or d <= max(tol[0], tol[1] * abs(t)) + 1e-9

    def span_value(sp, r):
        return number(unglue_percent(st["rows"][r].get(sp["anchor"])), fmt)

    if rel["axis"] == "rows" and rel["of"] != "mean":
        lines = [rel["total"]] + list(rel["members"])
        for r, ss in spans.items():
            for sp in ss:
                if sp.get("down") and r in lines:
                    # held once, on its first line: down the rows it counts once, as printed (each line would count it twice)
                    readings.append({"row": r, "rows": [r] + list(sp["down"]), "cols": [structure_text(sp["cols"])], "once_down": True})
        cspans = {r: [x for x in ss if not x.get("down")] for r, ss in spans.items()}
        touched_cols = sorted({c for r in lines for sp in cspans.get(r, []) for c in sp["cols"]}, key=cols.index)
        for c in touched_cols:
            def reading(inside):
                def v(r):
                    sp = next((x for x in cspans.get(r, []) if c in x["cols"]), None)
                    return (span_value(sp, r) if inside else None) if sp else val(r, c)
                return ok(v(rel["total"]), [v(m) for m in rel["members"]])
            rows_in = [r for r in lines[1:] + lines[:1] if any(c in sp["cols"] for sp in cspans.get(r, []))]
            res = {"col": c, "rows": rows_in, "counted": reading(True), "not_counted": reading(False)}
            readings.append(res)
            # the relation was found with the spans counted in every column they cover: a failure there that the other reading closes is not a failure
            bad = next((b for b in rel["bad"] if b["row"] == rel["total"] and b["col"] == c), None)
            if bad and res["not_counted"]:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": f"the spanned values not counted in {c}"})
    elif rel["axis"] == "columns":
        members = list(rel["members"])
        # a value printed once for several lines (a span DOWN rows: a brace) belongs to those lines together, not to one of
        # them: the relation is compared over those lines as one (the other columns summed over them), never line by line
        for r, ss in spans.items():
            for sp in ss:
                if not sp.get("down") or not set(sp["cols"]) & set(members + [rel["total"]]):
                    continue
                lines = [r] + [x for x in sp["down"] if x in st["rows"]]

                def together(c):
                    if c in sp["cols"]:
                        return span_value(sp, r)
                    vs = [val(x, c) for x in lines]
                    return None if all(v is None for v in vs) else sum(v or 0 for v in vs)
                verdict = ok(together(rel["total"]), [together(m) for m in members])
                readings.append({"row": r, "rows": lines, "cols": [structure_text(sp["cols"])], "together": verdict})
                bads = [b for b in rel["bad"] if b["row"] in lines]
                for b in bads:
                    rel["bad"].remove(b)
                if verdict is False:
                    t, ms = together(rel["total"]), [together(m) for m in members]
                    rel["bad"].append({"row": r, "col": rel["total"], "printed": t, "sum": sum(m or 0 for m in ms),
                                       "over": lines})
                elif bads:
                    closes.extend({**b, "reading": f"the value printed once for {lines[0]}..{lines[-1]}, "
                                   + ("compared with those lines together" if verdict else "not comparable line by line")} for b in bads)
        for r, ss in spans.items():
            ss = [sp for sp in ss if not sp.get("down")]
            touch = [sp for sp in ss if set(sp["cols"]) & set(members + [rel["total"]])]
            if not touch:
                continue
            def v(c, spread):
                sp = next((x for x in touch if c in x["cols"]), None)
                if sp and spread:
                    return span_value(sp, r)
                return val(r, c)
            once, spread = ok(v(rel["total"], False), [v(m, False) for m in members]), ok(v(rel["total"], True), [v(m, True) for m in members])
            inside = {c for sp in touch for c in sp["cols"]}
            if once is None and set(members) <= inside and rel["total"] not in inside:
                # the members all lie under one printed value (int_inv..int_loans printed once): the total is that value (Indisch VIII-7-c)
                t, sv = val(r, rel["total"]), [span_value(sp, r) for sp in touch]
                once = None if t is None or None in sv else abs(sum(sv) - t) <= max(tol[0], tol[1] * abs(t)) + 1e-9
            # a value printed across a column that adds and one that does not (a count centred over g1n..g1a with an average beside
            # it): left out of the line, the other members may still close (Indisch c085)
            rest = [m for m in members if m not in inside]
            left_out = ok(val(r, rel["total"]), [val(r, m) for m in rest]) if rest and rel["total"] not in inside else None
            readings.append({"row": r, "cols": [structure_text(sp["cols"]) for sp in touch], "once": once, "each_column": spread,
                             "not_counted": left_out})
            bad = next((b for b in rel["bad"] if b["row"] == r), None)
            if bad and spread and not once:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value counted in each column it covers"})
            elif bad and once:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value counted once"})
            elif bad and left_out:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value not counted in this line"})
    if readings:
        rel["span_readings"] = readings
    if closes:
        rel["span_closes"] = closes


def structure_text(cols):
    return cols[0] if len(cols) == 1 else f"{cols[0]}..{cols[-1]}"


def span_reading_text(rel) -> list[str]:
    """What `check` says about spans in a relation: which reading closes in each column or line."""
    out = []
    word = lambda x: "closes" if x else "fails" if x is False else "cannot be compared"
    for r in rel.get("span_readings", []):
        if "together" in r or "once_down" in r:
            lines = f"{r['rows'][0]}..{r['rows'][-1]}"
            if "once_down" in r:
                out.append(f"span: {', '.join(r['cols'])} printed once for {lines}: counted once down the rows")
            else:
                out.append(f"span: {', '.join(r['cols'])} printed once for {lines}: compared with those lines together, "
                           + ("closes" if r["together"] else "fails" if r["together"] is False else "cannot be compared"))
            continue
        if "col" in r:
            rows = ", ".join(r["rows"][:6]) + (" …" if len(r["rows"]) > 6 else "")
            if r["counted"] and r["not_counted"]:
                verdict = "closes either way"
            elif r["counted"] and r["not_counted"] is None:
                verdict = "closes counting the spanned values in this column (without them nothing is left to compare)"
            elif r["counted"]:
                verdict = "closes only when the spanned values count in this column"
            elif r["not_counted"]:
                verdict = "closes only when the spanned values do not count in this column"
            else:
                verdict = f"counted: {word(r['counted'])}; not counted: {word(r['not_counted'])}"
            out.append(f"span: {r['col']} (spanned values in {rows}): {verdict}")
        else:
            verdict = ("closes either way" if r["once"] and r["each_column"] else "closes counting it once" if r["once"]
                       else "closes counting it in each column it covers" if r["each_column"]
                       else "closes only when it is not counted in this line" if r.get("not_counted")
                       else f"once: {word(r['once'])}; in each column: {word(r['each_column'])}; not counted: {word(r.get('not_counted'))}")
            out.append(f"span: {r['row']} ({', '.join(r['cols'])}): {verdict}")
    return out


def shape_odd(st: dict, min_block: int = 5, share: float = 0.8) -> list[dict]:
    """Lines whose number of filled cells differs from their block's usual number. A block is a run of lines with
    something in them (a line with no cells, or a lone one, ends it). It counts only where most lines agree. A dropped
    column or two merged lines leaves a line with fewer (or more) cells, which sums cannot see."""
    cols = [c["id"] for c in st["columns"]][1:]
    out, block = [], []
    cov, rec = _covered(st), _recorded(st)

    def close():
        counts = [n for _, n in block]
        if len(block) >= min_block:
            usual = max(set(counts), key=counts.count)
            if counts.count(usual) / len(block) >= share:
                # a dropped column or a merge moves the count by one or two; a line with far fewer cells is a heading or a note
                # which columns: the line's own, and those most lines of the block fill (what a reader is to compare)
                pats = [tuple(c for c in cols if str(st["rows"][r].get(c) or "").strip() or (r, c) in cov) for r, n in block if n == usual]
                common = max(set(pats), key=pats.count) if pats else ()
                out.extend({"row": r, "filled": n, "usual": usual, "block": len(block), "usual_cols": list(common),
                            "cols": [c for c in cols if str(st["rows"][r].get(c) or "").strip() or (r, c) in cov]}
                           for r, n in block if n != usual and abs(n - usual) <= 2)
        block.clear()
    for rid, cells in st["rows"].items():
        n = sum(1 for c in cols if str(cells.get(c) or "").strip() or (rid, c) in cov)     # a span fills every column it is printed across
        if rec.get(rid) in ("total", "subtotal", "carried"):
            continue        # a recorded total prints more figures than its items (French c116, c117: 7 cells against 5): not judged with them;
                            # so does a line carried from the page before (running totals in the total columns too: Mappas pdf 28)
        if n == 0 or (n == 1 and len(cols) > 3) or rec.get(rid) in ("section", "item", *NOT_DATA):
            close()
        else:
            block.append((rid, n))
    close()
    return out


def shape_text(st: dict, o: dict) -> str:
    """What a shape doubt says, for a reader who knows the book and not dig-a (R82, Mappas pdf 28: "I don't really understand this
    doubt"): which columns this line fills, which the lines around it fill, and the two things it can be."""
    name = {c["id"]: (c.get("name") or c["id"]) for c in st["columns"]}
    for h in sorted(st.get("header") or [], key=lambda h: -len(h.get("cols") or [])):      # the printed head over the column alone, when recorded
        if len(h.get("cols") or []) == 1 and str(h.get("text") or "").strip():
            name[h["cols"][0]] = re.sub(r"\s+", " ", str(h["text"])).strip().rstrip(".")
    say = lambda ids: ", ".join(f"‘{name.get(c, c)}’" for c in ids)
    here, around = o.get("cols") or [], o.get("usual_cols") or []
    more = [c for c in here if c not in around]
    less = [c for c in around if c not in here]
    diff = "; ".join(x for x in (f"it also has {say(more)}" if more else "", f"it lacks {say(less)}" if less else "") if x)
    return (f"This line has figures in {o['filled']} columns where the {o['block']} lines around it have {o['usual']}"
            + (f" ({say(around)})" if around else "") + (f": {diff}" if diff else "") + ". "
            "If it is a total, or a line carried over from another page, that is its kind of line: record it as such and this is "
            "settled. Otherwise look at the print: two lines may have been merged or split, or a column lost (sums cannot see this).")


def periodic_gaps(st: dict, min_gaps: int = 3) -> list[dict]:
    """A figure column that is empty in every k-th line (k >= 2) while it is filled in the lines between: the dropped last
    cell of one kind of line in a block table (Indisch 11A: the h lines of 11 blocks of h / e / Tot lines lacked their grand
    Tot cell; 11 of 33 lines are too many for shape_odd, which wants 80% of a block to agree). Reports the column and the
    lines; a column legitimately blank on every third line is settled with dig-a confirm."""
    cols = [c["id"] for c in st["columns"]][1:]
    cov, rec = _covered(st), _recorded(st)
    rows = [(rid, {c: (v if (rid, c) not in cov else "span") for c, v in cells.items()}) for rid, cells in st["rows"].items()
            if sum(1 for c in cols if str(cells.get(c) or "").strip() or (rid, c) in cov) * 2 >= len(cols) - 1 and len(cols) > 2
            and rec.get(rid) not in ("section", "item", *NOT_DATA)]
    out = []
    if len(rows) < 3 * min_gaps:
        return out
    for c in cols:
        gaps = [i for i, (_, cells) in enumerate(rows) if not str(cells.get(c) or "").strip()]
        if len(gaps) < min_gaps or len(gaps) * 2 > len(rows):
            continue
        steps = {b - a for a, b in zip(gaps, gaps[1:])}
        if len(steps) == 1 and (k := steps.pop()) >= 2 and len(rows) >= k * len(gaps) - k:
            out.append({"col": c, "rows": [rows[i][0] for i in gaps], "every": k, "of": len(rows)})
    return out


def merged_columns(st: dict, min_rows: int = 3, share: float = 0.5) -> list[dict]:
    """Columns printed without rules and read as one: the cells of a column hold several figures set apart by space ('1 4.1 4.0 3.9',
    '44 43 42': Crockett pdf 200, the P.P. block) in at least `min_rows` lines and in at least `share` of its filled lines. Each
    {col, lines, filled, k (the usual number of figures), rows, kept (the reason it was accepted as one column, or None)}. A column
    accepted as one (`dig-a split-column REF COL --keep-as-one --reason …`) is reported with `kept`; checks raise nothing on it."""
    from .pin import figures_of
    out = []
    kept = st.get("kept_columns") or {}
    for c in [c["id"] for c in st["columns"]][1:]:
        filled, multi = 0, []
        for rid, cells in st["rows"].items():
            v = str(cells.get(c) or "").strip()
            if not v:
                continue
            filled += 1
            n = len(figures_of(v))
            if n > 1:
                multi.append((rid, n))
        if len(multi) >= min_rows and len(multi) >= share * filled:
            ks = [n for _, n in multi]
            out.append({"col": c, "lines": len(multi), "filled": filled, "k": max(set(ks), key=ks.count), "rows": [r for r, _ in multi],
                        "kept": kept.get(c)})
    return out


def empty_columns(st: dict, min_rows: int = 5) -> list[str]:
    """Figure columns with nothing in any line while another column is mostly filled: a column the reader dropped
    or left blank on every line (Indisch p281: Dec and Totaal), which no per-line comparison can see."""
    cols = [c["id"] for c in st["columns"]][1:]
    rows = list(st["rows"].values())
    if len(rows) < min_rows or len(cols) < 2:
        return []
    cov = _covered(st)
    filled = {c: sum(1 for rid, r in st["rows"].items() if str(r.get(c) or "").strip() or (rid, c) in cov) for c in cols}
    if max(filled.values()) < len(rows) / 2:
        return []
    return [c for c in cols if filled[c] == 0]



# ---- identities a table states about itself ------------------------------------------------------------------------
# `dig-a identity REF "totaal = runderen + buffels"`: agents kept writing one-off scripts for these (Indisch row identities,
# group lines, stock-flow chains, shares summing to 100; French Pays étrangers + Colonies = Total; yield = production / area).

_DASHES = {"", "-", "—", "–", "‒", "−", "_", "--", "- -", "—.—", "-.-"}
_NO_FIGURE = {"x", "X", "×", "..", "...", "…", "„", "»", "id.", "do."}
_COMPARE = {"=": "==", "==": "==", ">=": ">=", "<=": "<=", ">": ">", "<": "<"}
_FUNCS = ("mean", "sum", "min", "max")
_OPS = {"+", "-", "*", "/", "(", ")", ",", "..."}


class _Blank(float):
    """An empty or dash cell: 0 in a sum, left out of a mean."""


class _Dots(_Blank):
    """'...' / '..' / '…' (nothing stated): counted as 0 (left out of a mean); a line it is in that then fails is unknown, not failing.
    Before, a '...' made every line (or column) it stood in unknown: Mulhall identities skipped whole columns."""


def _ident_mean(*v):
    v = [x for x in v if not isinstance(x, _Blank)]
    return sum(v) / len(v) if v else _Blank(0.0)


_ENV = {"mean": _ident_mean, "sum": lambda *v: sum(v),
        "min": lambda *v: min([x for x in v if not isinstance(x, _Blank)] or [0.0]),
        "max": lambda *v: max([x for x in v if not isinstance(x, _Blank)] or [0.0])}


def cell_value(s, fmt=None):
    """A cell for an identity: a number, _Blank for empty/dash (0 in a sum), None when unknown ('?' digits, a printed cross,
    a ditto mark, text)."""
    t = (s or "").strip()
    if numfmt.coerce(fmt).parens and numfmt.PARENTHESIZED.fullmatch(t):
        n = number(t, fmt)              # '(43)': a figure the book declares a number (numfmt "parens"), not a footnote key before nothing
        if n is not None:
            return float(n)
    t = re.sub(r"^\(\d{1,2}\)\s*|^\d{1,2}\)\s+|^[a-z]\)\s*", "", t)          # a footnote key left before the figure
    if t in _DASHES:
        return _Blank(0.0)
    if t in ("..", "...", "…", ". . .", "....") or re.fullmatch(r"\.{2,}|…+", t):
        return _Dots(0.0)
    if "?" in t or t in _NO_FIGURE:
        return None
    n = number(t, fmt)                  # '4,—' (a round figure with a dash for its cents) only where the book declares it (numfmt "none")
    return None if n is None else float(n)


def _tokens(expr: str) -> list[str]:
    toks = re.findall(r">=|<=|==|=|<|>|\.\.\.|…|[-+*/(),]|[^\s\-+*/(),=<>]+", expr)
    return ["..." if t == "…" else t for t in toks]


def _expand(toks: list[str], order: list[str]) -> list[str]:
    """'c01 + ... + c19' and 'mean(c01, ..., c12)' and 'c01 ... c19' (a run, by the order of the table)."""
    out, depth = [], []
    for i, t in enumerate(toks):
        if t == "(":
            depth.append(i > 0 and toks[i - 1] in _FUNCS)
        elif t == ")" and depth:
            depth.pop()
        if t != "...":
            out.append(t)
            continue
        left = next((x for x in reversed(toks[:i]) if x in order), None)
        right = next((x for x in toks[i + 1:] if x in order), None)
        if left is None or right is None or order.index(right) <= order.index(left):
            raise ValueError("'...' must stand between two names of the table, the first before the second (c01 + ... + c19)")
        mid = order[order.index(left) + 1:order.index(right)]
        if toks[i - 1] not in order:                       # 'a + ... + b': the operator around the dots joins the run
            sep = toks[i - 1]
            if not mid:
                out.pop()                                  # 'a + ... + b' with nothing between: 'a + b'
                continue
            for k, m in enumerate(mid):
                out += ([sep] if k else []) + [m]
        else:                                              # 'a ... b': a sum, or a list inside mean(...)
            sep = "," if depth and depth[-1] else "+"
            for m in mid:
                out += [sep, m]
            out.append(sep)
    return out


def parse_identity(expr: str, row_ids: list[str], col_ids: list[str]) -> dict:
    """An identity over the columns of one line ('totaal = a + b', checked on every line) or over lines ('r076 = r051 + r055',
    checked in every figure column). Comparisons: = >= <= (chained: 'min <= avg <= max'); + - * / ( ) and numbers; mean() sum()
    min() max(); '...' for a run. Returns the comparison as python source over placeholders and the names used."""
    import ast
    toks = _tokens(expr)
    names = [t for i, t in enumerate(toks) if t not in _COMPARE and t not in _OPS and not re.fullmatch(r"\d+(\.\d+)?", t)
             and not (t in _FUNCS and i + 1 < len(toks) and toks[i + 1] == "(")]
    if not names:
        raise ValueError(f"no names of lines or columns in '{expr}'")
    if all(n in row_ids for n in names) and not all(n in col_ids for n in names):
        mode, order = "rows", row_ids
    else:
        mode, order = "columns", col_ids
        missing = [n for n in names if n not in col_ids]
        if missing:
            raise ValueError(f"no column {', '.join(map(repr, missing))}; columns: {', '.join(col_ids)}"
                             + (f"; lines are {row_ids[0]}..{row_ids[-1]}" if row_ids else ""))
    toks = _expand(toks, order)
    used, src = [], []
    for i, t in enumerate(toks):
        if t in _COMPARE:
            src.append(_COMPARE[t])
        elif t in order and not (t in _FUNCS and i + 1 < len(toks) and toks[i + 1] == "("):
            if t not in used:
                used.append(t)
            src.append(f"_v{used.index(t)}")
        else:
            src.append(t)
    tree = ast.parse(" ".join(src), mode="eval")
    ok = (ast.Expression, ast.Compare, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd,
          ast.Constant, ast.Name, ast.Call, ast.Load, ast.Eq, ast.GtE, ast.LtE, ast.Gt, ast.Lt)
    for node in ast.walk(tree):
        if not isinstance(node, ok) or (isinstance(node, ast.Name) and not (node.id in _FUNCS or re.fullmatch(r"_v\d+", node.id))) \
                or (isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.keywords)):
            raise ValueError(f"cannot read '{expr}': use names, numbers, + - * / ( ), mean/sum/min/max and = >= <=")
    if not isinstance(tree.body, ast.Compare):
        raise ValueError(f"'{expr}' compares nothing: write 'total = a + b' (or >=, <=)")
    sides = [compile(ast.Expression(n), "<identity>", "eval") for n in [tree.body.left] + tree.body.comparators]
    texts = [s.strip() for s in re.split(r">=|<=|==|=|<|>", expr)]
    ops = [type(o).__name__ for o in tree.body.ops]
    return {"expr": expr, "mode": mode, "names": used, "sides": sides, "texts": texts, "ops": ops}


def _ident_holds(op, d, tol):
    return {"Eq": abs(d) <= tol, "GtE": d >= -tol, "LtE": d <= tol, "Gt": d > -tol, "Lt": d < tol}[op]


def check_identity(st: dict, expr: str, fmt=None, tol=(0.0, 0.0), rows: list[str] | None = None,
                   cols: list[str] | None = None) -> dict:
    """Where an identity the table states fails. Empty cells and dashes count 0 (left out of a mean); '?' digits, crosses and
    text make that line (or column) unknown, not failing. Says where to look, never what to write."""
    col_ids = [c["id"] for c in st["columns"]]
    row_ids = list(st["rows"])
    p = parse_identity(expr, row_ids, col_ids)
    if p["mode"] == "columns":
        units = [(r, {n: st["rows"][r].get(n) for n in p["names"]}) for r in (rows or row_ids)]
    else:
        units = [(c, {n: st["rows"][n].get(c) for n in p["names"]}) for c in (cols or value_columns(st, fmt))]
    out = {"mode": p["mode"], "expr": expr, "checked": 0, "unknown": 0, "bad": []}
    for key, cells in units:
        vals = [cell_value(cells[n], fmt) for n in p["names"]]
        if all(isinstance(v, _Blank) for v in vals):
            continue                                       # a heading line, or a column this line leaves empty
        if p["mode"] == "rows" and all(v is None or isinstance(v, _Blank) for v in vals):
            continue                                       # a column of text (labels, units) among the lines
        if None in vals:
            out["unknown"] += 1
            continue
        env = dict(_ENV, **{f"_v{i}": v for i, v in enumerate(vals)})
        try:
            sides = [float(eval(s, {"__builtins__": {}}, env)) for s in p["sides"]]
        except (ZeroDivisionError, ValueError, TypeError):
            out["unknown"] += 1
            continue
        out["checked"] += 1
        for k, op in enumerate(p["ops"]):
            L, R = sides[k], sides[k + 1]
            d = L - R
            if not _ident_holds(op, d, tol[0] + tol[1] * max(abs(L), abs(R)) + 1e-9):
                if any(isinstance(v, _Dots) for v in vals):
                    out["checked"] -= 1
                    out["unknown"] += 1        # '...' read as nothing does not close it: unknown, not a slip
                    break
                row, col = (key, p["names"][0]) if p["mode"] == "columns" else (p["names"][0], key)
                text = (st["rows"][row].get(col_ids[0]) or "").strip() or \
                    next((v for c in col_ids if (v := (st["rows"][row].get(c) or "").strip()) and cell_value(v, fmt) is None), "")
                out["bad"].append({"row": row, "col": col, "label": text,
                                   "left": L, "right": R, "diff": d, "op": op, "texts": (p["texts"][k], p["texts"][k + 1])})
                break
    return out


# ---- printed percentages (project step 14: Indisch t225 percent-of-increase slips needed a script) ----------------------------------

_PCT_HEAD = re.compile(r"%|percent|procent|pour\s*cent|p\.\s*c\.|toe-? of afneming|increase|decrease|accroissement|augmentation|diminution", re.I)


def _decimals(s: str) -> int | None:
    t = re.sub(r"[\s  +\-−–]", "", s or "")
    m = re.fullmatch(r"\d+(?:[.,](\d+|[—_\-]+))?%?", t)
    if not m:
        return None
    return len(m.group(1)) if m.group(1) and m.group(1)[0].isdigit() else 0


def percent_relations(st: dict, fmt=None, min_share: float = 0.8) -> list[dict]:
    """Columns of printed percentages recomputed from the figures beside them. A column is a percentage when its name or recorded header
    says so (%, percent, procent, 'toe- of afneming', increase). For each, the forms tried are a share 100·A/B and a change 100·(A−B)/B over
    every pair of figure columns, and a share of a total line 100·A[r]/A[t]; the one that holds in most lines (at least 3, and min_share
    of the lines it can be computed on) is kept. A line where it is off by more than one unit of the last printed decimal is `bad`.
    Rounding: half a unit holds; up to one unit (a truncated print) is not raised."""
    cols = [c["id"] for c in st["columns"]]
    rows = [r for r in st["rows"] if (st.get("roles") or {}).get(r, {}).get("role") not in NOT_DATA]
    names = {c["id"]: (c.get("name") or c["id"]) for c in st["columns"]}
    heads: dict[str, str] = {}
    for h in st.get("header") or []:
        for c in h.get("cols", []):
            heads[c] = heads.get(c, "") + " " + str(h.get("text", ""))
    pct = [c for c in cols[1:] if _PCT_HEAD.search(names[c] + " " + heads.get(c, "")) or re.search(r"(^|_)p(ct)?\d*$|pct|perc", c)]
    if not pct:
        return []
    val = {(r, c): number(st["rows"][r].get(c), fmt) for r in rows for c in cols[1:]}
    figs = [c for c in cols[1:] if c not in pct and sum(val[(r, c)] is not None for r in rows) >= 3]
    totals = [r for r in rows if (st.get("roles") or {}).get(r, {}).get("role") == "total"]
    out = []
    for p in pct:
        dec = [d for d in (_decimals(st["rows"][r].get(p)) for r in rows) if d is not None]
        if len(dec) < 3:
            continue
        unit = 10.0 ** -max(dec)
        cands = []
        for a in figs:
            for b in figs:
                if a == b:
                    continue
                cands.append(("change", a, b, lambda r, a=a, b=b: (100.0 * (val[(r, a)] - val[(r, b)]) / val[(r, b)]) if val[(r, a)] is not None and val[(r, b)] else None))
                cands.append(("share", a, b, lambda r, a=a, b=b: (100.0 * val[(r, a)] / val[(r, b)]) if val[(r, a)] is not None and val[(r, b)] else None))
            for t in totals:
                cands.append(("share of line", a, t, lambda r, a=a, t=t: (100.0 * val[(r, a)] / val[(t, a)]) if val[(r, a)] is not None and val[(t, a)] else None))
        best = None
        for kind, a, b, f in cands:
            m, comp, bad = 0, 0, []
            for r in rows:
                pv, cv = val[(r, p)], f(r)
                if pv is None or cv is None:
                    continue
                comp += 1
                d = abs(abs(pv) - abs(cv)) if kind != "change" else abs(pv - cv)
                if d <= 1.01 * unit:
                    m += 1
                else:
                    bad.append({"row": r, "col": p, "printed": pv, "sum": round(cv, max(dec))})
            if m >= 3 and m >= min_share * comp:
                dist = abs(cols.index(a) - cols.index(p)) + (abs(cols.index(b) - cols.index(p)) if b in cols else 0)
                key = (m, -len(bad), -dist)
                if best is None or key > best[0]:
                    best = (key, {"axis": "columns", "total": p, "of": "percent", "kind": kind, "members": [a, b], "matches": m,
                                  "comparable": comp, "bad": bad, "near": []})
        if best:
            out.append(best[1])
    return out


# ---- a column computed from another by a printed rate (a duty at 7 per cent of the value) -----------------------------------------

_FRAC = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3}
_RATE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)?\s*([½¼¾⅓⅔]|\d/\d)?\s*(?:%|por\s*%|p\.?\s*%|per\s*cent\.?|p\.?\s*c\.?|pour\s*cent|pct\.?)\s*%?\s*$", re.I)


def rate_of(text) -> float | None:
    """The rate a cell prints ('7 por %', '1½ por %', '20 %', '2 per cent'), as a fraction of one; None when it is not a rate."""
    m = _RATE.match(str(text or ""))
    if not m or not (m.group(1) or m.group(2)):
        return None
    f = m.group(2)
    part = _FRAC.get(f, (int(f[0]) / int(f[2]) if f and "/" in f and int(f[2]) else 0.0)) if f else 0.0
    return (float((m.group(1) or "0").replace(",", ".")) + part) / 100


def rate_relations(st: dict, fmt=None, repeated: dict | None = None, min_rows: int = 3, share: float = 0.6) -> list[dict]:
    """Columns computed from another by a rate the table prints: [{rate_col, base, col, rows: [{row, rate, expected, printed, off}],
    holds, of}], where on at least `min_rows` lines and `share` of those that can be compared the cell of `col` is the cell of
    `base` times the line's rate, to one unit of the last place either way (a rate is applied and then rounded or cut). `repeated`:
    the table's repeat marks resolved (repeats.of), so a rate printed as `»` under `7 por %` is that rate. Arithmetic that says where
    to look, like the sums; it changes nothing."""
    if st.get("kind") != "table":
        return []
    rep = repeated or {}
    cols = [c["id"] for c in st["columns"]]
    text = lambda r, c: (rep.get((r, c)) or {}).get("value") or st["rows"][r].get(c)
    order = list(st["rows"])
    out = []
    for rc in cols:
        rates = {r: rate_of(text(r, rc)) for r in st["rows"]}
        rates = {r: v for r, v in rates.items() if v}
        if len(rates) < min_rows:
            continue
        num = {c: {r: number(st["rows"][r].get(c), fmt) for r in rates if "?" not in str(st["rows"][r].get(c) or "")} for c in cols if c != rc}
        for a in num:
            for b in num:
                if a == b:
                    continue
                rows = []
                for r, rate in rates.items():
                    x, y = num[a].get(r), num[b].get(r)
                    if x is None or not x:
                        continue
                    if y is None:           # the computed cell is not read (a ? in it): what the rate gives, for whoever settles it
                        if "?" in str(st["rows"][r].get(b) or ""):
                            rows.append({"row": r, "rate": rate, "expected": x * rate, "printed": None, "off": 0.0, "held": True})
                        continue
                    # a base printed once for several rates (one value, then lines of a rate and a duty each): none of them is rate x base
                    k = order.index(r)
                    nxt = order[k + 1] if k + 1 < len(order) else None
                    prv = order[k - 1] if k else None
                    cont = lambda q: q is not None and q in rates and not str(st["rows"][q].get(a) or "").strip() and str(st["rows"][q].get(b) or "").strip()
                    exp = x * rate
                    rows.append({"row": r, "rate": rate, "expected": exp, "printed": y, "off": y - exp, **({"several": True} if cont(nxt) or cont(prv) else {})})
                rows_all, rows = rows, [w for w in rows if not w.get("held") and not w.get("several")]
                ok = [w for w in rows if abs(w["off"]) <= 1.0000001]
                if len(ok) >= min_rows and len(ok) >= share * len(rows):
                    out.append({"rate_col": rc, "base": a, "col": b, "rows": rows, "holds": len(ok), "of": len(rows),
                                "held": [w for w in rows_all if w.get("held")], "bad": [w for w in rows if abs(w["off"]) > 1.0000001]})
    return out
