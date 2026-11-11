"""Checks a table can run on itself. They say where to look, never what to write."""
from __future__ import annotations

import re


def number(s: str | None, decimal_comma: bool = False):
    """The number a printed cell states, or None if it is not one. In a book whose decimal mark is the comma
    and whose thousands are spaces (source.json "decimal": ","), '0,975' is 0.975, not 975 (Indisch t253)."""
    if s is None:
        return None
    t = re.sub(r"[\s   ]", "", s)
    t = re.sub(r"^\+", "", t).replace("\u2212", "-").replace("\u2013", "-")     # a printed plus sign (Indisch 188 Correctie) and typographic minus
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if decimal_comma and re.fullmatch(r"-?\d+,\d+", t):
        return float(t.replace(",", "."))
    if re.fullmatch(r"-?\d{1,3}([.,]\d{3})+", t):
        return int(re.sub(r"[.,]", "", t))
    if re.fullmatch(r"-?\d+[.,]\d+", t):
        return float(t.replace(",", "."))
    return None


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
        elif not mean and abs(s - t) <= max(tol[0], tol[1] * abs(t)) + 1e-9:
            near.append((k, t, s))      # within the book's printed rounding (source.json "sum_tolerance"): listed, no doubt; never used to find a relation
        else:
            bad.append((k, t, round(s / len(ms), 3) if mean else s))
    return comparable, matches, bad, near


def _holds(comparable, matches):
    return matches >= 2 and matches / comparable >= 0.6


def mine_sums(ids: list[str], vec: dict[str, list], tol=(0.0, 0.0)) -> list[dict]:
    """Find the arithmetic a table states about itself: a line that is the sum
    of the lines just before it (a block and its total); a grand total that is
    the sum of the blocks' totals and of loose lines between them; a line that
    is the mean of the lines before it. A relation is believed when it holds
    in most positions; where it then fails, something was misread or misprinted."""
    found, totals, in_block = [], [], set()
    for i, total in enumerate(ids):
        best = None

        def consider(members, of, mean=False):
            nonlocal best
            c, m, bad, near = _relation(vec, total, members, mean, tol)
            if c and _holds(c, m) and (best is None or (m / c, m) > (best["matches"] / best["comparable"], best["matches"])):
                best = {"total": total, "members": members, "comparable": c, "matches": m, "bad": bad, "near": near, "of": of}

        for j in range(i - 2, -1, -1):
            consider(ids[j:i], "lines")
        if best is None:
            units = [r for r in ids[:i] if r not in in_block]   # block totals and loose lines
            for k in range(2, len(units) + 1):
                consider(units[-k:], "blocks")
                if best:
                    break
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
                in_block.update(best["members"])
            else:
                in_block.add(total)
    return found


def table_sums(st: dict, decimal_comma: bool = False, sum_tolerance=None) -> list[dict]:
    """Sum relations down the rows and across the columns of an element's content."""
    cols = [c["id"] for c in st["columns"]]
    rows = list(st["rows"])
    grid = {r: [number(st["rows"][r].get(c), decimal_comma) for c in cols] for r in rows}
    names = {c["id"]: (c.get("name") or c["id"]).lower() for c in st["columns"]}

    def addable(k):
        """Percentages, indexes and columns of years do not add (Indisch Verslag t192: false sum doubts on both)."""
        if re.search(r"%|percent|procent|pct|p\.\s*c\.|index|ratio|verhouding|^years?$|^jaar|^année|per[\s_]*(1[\s._]?000|100\b|km|ha\b|head|hoofd|inw)|‰|dichtheid|density", names[cols[k]]):
            return False
        vals = [grid[r][k] for r in rows if grid[r][k] is not None]
        return not (vals and all(float(v).is_integer() and 1800 <= v <= 1999 for v in vals))
    def numeric(k):
        """A column of figures, however many of its cells are dashes (Indisch t250: 15 of 48 cells filled in Dalny/Korea, and leaving it
        out broke the row sums); a text column has many filled cells that are not figures."""
        n = sum(grid[r][k] is not None for r in rows)
        text = sum(grid[r][k] is None and (st["rows"][r].get(cols[k]) or "").strip(" -–—_.") != "" for r in rows)
        return n >= 2 and n >= 2 * text
    numeric_cols = [k for k, c in enumerate(cols) if numeric(k) and addable(k)]
    out = []
    down = {r: [grid[r][k] for k in numeric_cols] for r in rows}
    for rel in mine_sums(rows, down, tolerance(sum_tolerance)):
        rel["axis"] = "rows"
        rel["bad"] = [{"row": rel["total"], "col": cols[numeric_cols[k]], "printed": t, "sum": s} for k, t, s in rel["bad"]]
        rel["near"] = [{"row": rel["total"], "col": cols[numeric_cols[k]], "printed": t, "sum": s} for k, t, s in rel["near"]]
        out.append(rel)
    ncols = [cols[k] for k in numeric_cols]
    across = {cols[k]: [grid[r][k] for r in rows] for k in numeric_cols}
    for rel in mine_sums(ncols, across, tolerance(sum_tolerance)):
        rel["axis"] = "columns"
        rel["bad"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["bad"]]
        rel["near"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["near"]]
        out.append(rel)
    return out


def shape_odd(st: dict, min_block: int = 5, share: float = 0.8) -> list[dict]:
    """Lines whose number of filled cells differs from their block's usual number. A block is a run of lines with
    something in them (a line with no cells, or a lone one, ends it). It counts only where most lines agree. A dropped
    column or two merged lines leaves a line with fewer (or more) cells, which sums cannot see."""
    cols = [c["id"] for c in st["columns"]][1:]
    out, block = [], []

    def close():
        counts = [n for _, n in block]
        if len(block) >= min_block:
            usual = max(set(counts), key=counts.count)
            if counts.count(usual) / len(block) >= share:
                # a dropped column or a merge moves the count by one or two; a line with far fewer cells is a heading or a note
                out.extend({"row": r, "filled": n, "usual": usual, "block": len(block)} for r, n in block if n != usual and abs(n - usual) <= 2)
        block.clear()
    for rid, cells in st["rows"].items():
        n = sum(1 for c in cols if str(cells.get(c) or "").strip())
        if n == 0 or (n == 1 and len(cols) > 3):
            close()
        else:
            block.append((rid, n))
    close()
    return out


def empty_columns(st: dict, min_rows: int = 5) -> list[str]:
    """Figure columns with nothing in any line while another column is mostly filled: a column the reader dropped
    or left blank on every line (Indisch p281: Dec and Totaal), which no per-line comparison can see."""
    cols = [c["id"] for c in st["columns"]][1:]
    rows = list(st["rows"].values())
    if len(rows) < min_rows or len(cols) < 2:
        return []
    filled = {c: sum(1 for r in rows if str(r.get(c) or "").strip()) for c in cols}
    if max(filled.values()) < len(rows) / 2:
        return []
    return [c for c in cols if filled[c] == 0]

