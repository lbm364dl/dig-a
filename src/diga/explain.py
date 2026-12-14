"""R50: before a sum doubt reaches a person, dig-a tries to explain it, and says what it tried.

Deterministic and cheap. It never changes a value: it proposes (which cell, which value, why) and the agent of the unit
or a reviewer confirms against the print. What it tries, for a total T that does not equal the sum S of its lines:

- one digit misread, in the total or in one line, by a pair of digits that look alike in print (CONFUSION, from the
  corrections recorded in the books);
- a digit dropped or added in one figure; two neighbouring digits swapped;
- a line counted twice, a line in the sum that the total leaves out (a subtotal), a nearby line the total also takes in;
- the difference carried: the total's line is itself the sum of lines that each miss by part of the same difference
  (a footnoted 'Tot.' that includes what the parts leave out, a slip further down); the slip is in those lines, not here;
- a note on the table that names the printed figure or the difference.

A value candidate is dropped when it would break another sum that holds now (the same cell in a line and a column
sum); one that also closes another failing sum, or that the OCR or another reading reads on the page, is preferred.
An explanation is offered only when exactly one candidate stands. `attempt()` returns the dict that goes into the
doubt's `detail` (keys `tried`, `explain`, `candidates`, `said`, `v`)."""
from __future__ import annotations

import re

from . import checks, numfmt
from .structure import says_total

VERSION = 1

# Digit pairs a reader confuses in letterpress figures, counted from the 536 one-digit corrections recorded in all books'
# events (2026-11-13: 3/8 229, 1/4 64, 0/9 34, 2/3 30, 3/5 25, 0/6 21, 5/8 13, 3/4 11, 5/6 10, 3/9 9, 8/9 8, 4/6 7,
# 1/2 7, 0/1 7, 6/8 6, 0/2 6, 1/3 5; every other pair 4 or fewer). Kept: 5 or more, and the pairs the maintainer names
# (1/7, 2/7, 0/8: R50).
CONFUSION = {
    ("3", "8"): 229, ("1", "4"): 64, ("0", "9"): 34, ("2", "3"): 30, ("3", "5"): 25, ("0", "6"): 21, ("5", "8"): 13,
    ("3", "4"): 11, ("5", "6"): 10, ("3", "9"): 9, ("8", "9"): 8, ("4", "6"): 7, ("1", "2"): 7, ("0", "1"): 7,
    ("6", "8"): 6, ("0", "2"): 6, ("1", "3"): 5, ("1", "7"): 2, ("2", "7"): 2, ("0", "8"): 1,
}
LOOKS = {}
for (a, b), n in CONFUSION.items():
    LOOKS.setdefault(a, {})[b] = n
    LOOKS.setdefault(b, {})[a] = n

STEPS = [
    ("figure", "a line that is not a figure ('78!': a stray character for a digit), which the sum counted as nothing"),
    ("digit", "one digit misread (3/8, 1/4, 0/9, 2/3, 3/5 …) in the total or a line"),
    ("length", "a digit dropped or added in one figure"),
    ("swap", "two neighbouring digits swapped"),
    ("lines", "a line counted twice, left out of the total, or taken in from nearby"),
    ("carried", "the difference carried from the lines this total adds"),
    ("notes", "a note on the table about this figure"),
]
LABEL = dict(STEPS)


def fmt(v) -> str:
    """A number as the books print it: thousands by thin spaces (here plain spaces)."""
    if v is None:
        return "?"
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,}".replace(",", " ")
    return f"{int(v):,}".replace(",", " ")


def _parse(s: str | None, dec: bool):
    """(value, digits, scale) of a printed figure, or None when it is not a plain figure (held '7?6', text, a dash)."""
    v = checks.number(checks.unglue_percent(s), dec)
    if v is None or "?" in (s or ""):
        return None
    digits = re.sub(r"\D", "", checks.unglue_percent(s) or "")
    if not digits or int(digits) == 0:
        return None
    scale = abs(v) / int(digits)
    return v, digits, scale


def _regroup(digits: str, like: str, fmt=None) -> str:
    """A changed digit string written the way the original was (spaces in thousands or not, the book's part marks)."""
    return numfmt.regroup(digits, like, fmt)


def _same(a, b) -> bool:
    return a is not None and b is not None and abs(a - b) < 1e-6


def value_candidates(s: str, target, dec: bool, slack: float = 0.0) -> list[dict]:
    """Ways one figure, printed `s`, could have been misread so that it is really `target`: one look-alike digit, a digit
    dropped or added, two neighbouring digits swapped. [{kind, value (as printed), pair, weight}]. `slack` (R132): the sum is one of
    rounded figures, so the figure it wants is known only that closely: a candidate within it counts."""
    p = _parse(s, dec)
    if p is None or target is None:
        return []
    _same = (lambda a, b: a is not None and b is not None and abs(a - b) <= slack + 1e-6) if slack else globals()["_same"]
    v, digits, scale = p
    sign = -1 if v < 0 else 1
    idx = [i for i, ch in enumerate(s) if ch.isdigit()]
    if len(idx) != len(digits):
        return []           # a figure with a mark or a percentage glued to it: positions would not line up
    out = []

    def val(ds):
        return sign * round(int(ds) * scale, 6) if ds else None

    for k, i in enumerate(idx):
        d = s[i]
        for e, n in LOOKS.get(d, {}).items():
            ds = digits[:k] + e + digits[k + 1:]
            if ds[0] == "0" and len(ds) > 1:
                continue
            if _same(val(ds), target):
                out.append({"kind": "digit", "value": s[:i] + e + s[i + 1:], "pair": f"{d}/{e}", "weight": n,
                            "said": f"{d} and {e} look alike"})
    if float(scale).is_integer() or scale >= 1:          # whole figures only: a dropped digit in a decimal shifts the mark
        for k in range(len(digits)):
            ds = digits[:k] + digits[k + 1:]
            if ds and _same(val(ds), target):
                out.append({"kind": "length", "value": _regroup(ds, s, dec), "weight": 1, "said": f"one digit {digits[k]} fewer"})
        for k in range(len(digits) + 1):
            for e in "0123456789":
                ds = digits[:k] + e + digits[k:]
                if ds[0] == "0":
                    continue
                if _same(val(ds), target):
                    out.append({"kind": "length", "value": _regroup(ds, s, dec), "weight": 1, "said": f"one digit {e} more"})
    for k in range(len(idx) - 1):
        a, b = idx[k], idx[k + 1]
        if s[a] == s[b] or b != a + 1 and s[a + 1:b].strip():
            continue
        ds = digits[:k] + digits[k + 1] + digits[k] + digits[k + 2:]
        if ds[0] != "0" and _same(val(ds), target):
            out.append({"kind": "swap", "value": s[:a] + s[b] + s[a + 1:b] + s[a] + s[b + 1:], "weight": 1,
                        "said": f"{s[a]}{s[b]} the other way round"})
    seen, uniq = set(), []
    for c in out:
        if c["value"] not in seen:
            seen.add(c["value"])
            uniq.append(c)
    return uniq


def _keeps_digits(shown: str, value: str) -> bool:
    """Does `value` keep the digits a cell shows, in order, adding no more digits than it has characters that are neither a digit, a
    space nor a mark ('78#' -> 781: one; '12 a)' -> 12: none)?"""
    have, want = re.sub(r"\D", "", shown or ""), re.sub(r"\D", "", value or "")
    it = iter(want)
    if not have or not all(ch in it for ch in have):
        return False
    odd = len(re.sub(r"[\d\s.,\-–—()]", "", shown or ""))
    return len(want) - len(have) <= odd


def _grid(st: dict, dec: bool) -> dict:
    cols = [c["id"] for c in st["columns"]]
    return {(r, c): checks.number(checks.unglue_percent(cells.get(c)), dec)
            for r, cells in st["rows"].items() for c in (cols if set(cells) <= set(cols) else [*cols, *(k for k in cells if k not in cols)])}


def over_pages(el, st: dict, dec=None) -> tuple[list[dict], dict]:
    """R132: the sums of the table's totals whose block began on a part before (across.continued), and the state they are tried
    on: the table's rows with those parts' lines beside them (named pN/part/rNNN, their own column ids). ([], st) where no total's
    block is cut by the top of the table."""
    from . import across
    try:
        rels = across.continued(el, st, dec if dec is not None else numfmt.of(el.ref.slug, el.ref), local=True)
    except Exception:          # noqa: BLE001  (a part before that cannot be read: no sum over pages)
        rels = []
    if not rels:
        return [], st
    far = {}
    for r in rels:
        far.update(r.get("far") or {})
    return rels, {**st, "rows": {**st["rows"], **far}}


def _cells_of(rel: dict, at: str) -> tuple[tuple, list[tuple]]:
    """The total cell and the member cells of a relation at one position (a column for a sum down the rows, a row for one
    across the columns)."""
    if rel["axis"] == "rows":
        return (rel["total"], at), [(m, at) for m in rel["members"]]
    return (at, rel["total"]), [(at, m) for m in rel["members"]]


def _terms(rel: dict, at: str) -> tuple[list, list]:
    """The cells of a relation at one position with what each counts: ([(cell, weight)] of the total, [(cell, weight)] of the lines).
    A relation found from recorded totals (checks.block_sums) names its cells itself: the lines may stand in another column, and a
    quantity over two columns counts the large unit `radix` times."""
    if rel.get("terms"):
        f = lambda xs: [((r, c), w) for r, c, w in xs]
        return f(rel["terms"]["total"]), f(rel["terms"]["members"])
    t, ms = _cells_of(rel, at)
    return [(t, 1)], [(m, 1) for m in ms]


def gap(grid: dict, rel: dict, at: str, override: dict | None = None):
    """printed total minus the sum of its lines at one position; None when it cannot be compared (as _relation)."""
    g = (lambda k: override[k] if override and k in override else grid.get(k))
    if rel.get("terms"):
        ts, ms = _terms(rel, at)
        if rel.get("unchecked") or any(w is None for _, w in ts + ms) or all(g(c) is None for c, _ in ts) or all(g(c) is None for c, _ in ms):
            return None
        # a total of totals found to close by the lines of a block total that is itself off (`through`) is measured that way
        return round(sum((g(c) or 0) * w for c, w in ts) - sum((g(c) or 0) * w for c, w in ms) + rel.get("through_off", 0), 6)
    t, ms = _cells_of(rel, at)
    tv, mv = g(t), [g(m) for m in ms]
    if tv is None or tv == 0 or sum(m is not None for m in mv) < 2 or rel.get("of") == "mean":
        return None
    return round(tv - sum(m or 0 for m in mv), 6)


def _positions(rel: dict, st: dict) -> list[str]:
    return [c["id"] for c in st["columns"]] if rel["axis"] == "rows" else list(st["rows"])


def _involving(rels: list[dict], cell: tuple) -> list[tuple[dict, str]]:
    """Every (relation, position) the cell takes part in, as total or as a line."""
    r, c = cell
    out = []
    for rel in rels:
        if rel.get("of") == "mean":
            continue
        if rel.get("unbelieved"):
            continue
        if rel.get("terms"):
            if any((x[0], x[1]) == cell for x in rel["terms"]["total"] + rel["terms"]["members"]):
                out.append((rel, rel["at"]))
        elif rel["axis"] == "rows" and (r == rel["total"] or r in rel["members"]):
            out.append((rel, c))
        elif rel["axis"] == "columns" and (c == rel["total"] or c in rel["members"]):
            out.append((rel, r))
    return out


def _label(st: dict, row: str, dec=None) -> str:
    from .element import label_of
    cells = st["rows"].get(row) or {}
    return re.sub(r"\s+", " ", label_of(st["columns"], cells, dec) or row).strip()[:60]


def _colname(st: dict, col: str) -> str:
    return next((str(c.get("name") or c["id"]) for c in st["columns"] if c["id"] == col), col)


def _where(st: dict, cell: tuple, axis: str, dec=None) -> str:
    r, c = cell
    return f"'{_label(st, r, dec)}' ({_colname(st, c)})"


def _ocr_reads(side_cells: dict | None, cell: tuple) -> list[str]:
    """What the OCR read on the cell's box: the word traced to it and the close-up crop reads, as digit strings."""
    c = (side_cells or {}).get(cell)
    if not c:
        return []
    reads = [c.get("token")] + [v for k, v in (c.get("crop") or {}).items() if k != "dpi"]
    return [re.sub(r"\D", "", str(x)) for x in reads if x and re.sub(r"\D", "", str(x))]


def attempt(st: dict, rel: dict, bad: dict, rels: list[dict], dec=None, side_cells: dict | None = None,
            readings=None) -> dict:
    """Try to explain one failing sum. `rel` and `bad` as checks.table_sums gives them; `rels` every relation of the
    table (to test candidates against); `side_cells` {(row, col): pin cell} from the pin sidecar; `readings(row, col)`
    -> {reading id: value} from the element's other readings. Returns {v, tried, explain, candidates, said}."""
    grid = _grid(st, dec)
    at = bad["col"] if rel["axis"] == "rows" else bad["row"]
    tterms, mterms = _terms(rel, at)
    tcell, mcells = tterms[0][0], [c for c, w in mterms if w == 1 or not rel.get("radix")]
    weight = dict(tterms + mterms)
    tcells = {c for c, _ in tterms}
    printed, ssum = bad["printed"], bad["sum"]
    diff = round(printed - ssum, 6)
    slack = float(rel.get("tol") or 0.0)         # R132: a sum of rounded figures (a block over pages in thousands): the gap is known that closely
    _same = (lambda a, b: a is not None and b is not None and abs(a - b) <= slack + 1e-6) if slack else globals()["_same"]
    found = {k: [] for k, _ in STEPS}
    raw = lambda cell: (st["rows"].get(cell[0]) or {}).get(cell[1])

    # 0: a line whose cell has digits but is not a figure as the book prints them ('78!'), which the sum counted as nothing: read as
    # the figure its stray characters most likely stand for ('!' for 1), or, when no such reading closes, with the difference as its
    # value. Tried first: a cell that states no number is a fault of the record whatever else is wrong (anuario-es-1943 pdf 65:
    # Barcelona 1942 '78!', the column off by 781 and 'nothing explains it')
    nfs = bad.get("not_figures")
    if nfs is None:
        nfs = checks.not_figure_cells(st, rel, bad, dec)
    for x in nfs:
        cell = (x["row"], x["col"])
        w = weight.get(cell, 1) or 1
        need = round(diff / w, 6)
        if abs(need) < 1e-9:
            continue
        where = _where(st, cell, rel["axis"], dec)
        sx = numfmt.stray_figure(x["text"], dec)
        hit = next((r for r, v in zip(sx["reads"], sx["values"]) if _same(v, need)), None) if sx else None
        if hit:
            found["figure"].append({"kind": "figure", "row": cell[0], "col": cell[1], "value": hit, "from": x["text"], "read": True,
                                    "said": f"{where} reads '{x['text']}', not a figure (the '{sx['stray']}' is no digit); as {hit} the sum closes"})
        else:
            v = _regroup(str(int(abs(need))), x["text"], dec) if float(need).is_integer() else fmt(abs(need))
            v = ("-" if need < 0 else "") + v
            found["figure"].append({"kind": "figure", "row": cell[0], "col": cell[1], "value": v, "from": x["text"], "read": False,
                                    "said": f"{where} reads '{x['text']}', not a figure, and the sum counts it as nothing; with {v} there "
                                            f"(the difference) the sum closes"})

    # 1-3: one figure misread (the total or one line); a cell that counts `w` each (the large unit of a quantity over two columns)
    # is off by the difference / w
    for cell, w in tterms + mterms:
        v = grid.get(cell)
        if v is None or not w:
            continue
        target = v - diff / w if cell in tcells else v + diff / w
        for c in value_candidates(raw(cell), round(target, 6), dec, slack):
            found[c["kind"]].append({**c, "row": cell[0], "col": cell[1], "from": raw(cell), "role": "total" if cell in tcells else "line"})
    if rel.get("radix"):
        mcells = []          # lines left out or counted twice are not tried on a quantity over two columns (one line is two cells)

    # 4: lines counted twice, left out, or taken in (not for a difference under 10: a line of 1 or 2 matches by chance)
    for cell in (mcells if abs(diff) >= 10 else []):
        v = grid.get(cell)
        if v is not None and v != 0 and _same(-diff, v):
            found["lines"].append({"kind": "lines", "row": cell[0], "col": cell[1], "value": None, "from": raw(cell),
                                   "said": f"the total leaves out {_where(st, cell, rel['axis'], dec)} ({fmt(v)}), a subtotal or a line it does not include"})
        elif v is not None and v != 0 and _same(diff, v):
            found["lines"].append({"kind": "lines", "row": cell[0], "col": cell[1], "value": None, "from": raw(cell),
                                   "said": f"{_where(st, cell, rel['axis'], dec)} ({fmt(v)}) is counted twice in the total, or a line of the same figure is missing"})
    if abs(diff) >= 10:
        if rel["axis"] == "rows":
            ids = list(st["rows"])
            near = [ids[i] for i in range(len(ids)) if ids[i] not in rel["members"] and ids[i] != rel["total"]
                    and abs(i - ids.index(rel["total"])) <= len(rel["members"]) + 2]
            others = [(r, at) for r in near]
        else:
            others = [(at, c) for c in checks.value_columns(st, dec) if c not in rel["members"] and c != rel["total"]]
        for cell in others:
            v = grid.get(cell)
            if v is not None and _same(diff, v):
                found["lines"].append({"kind": "lines", "row": cell[0], "col": cell[1], "value": None, "from": raw(cell),
                                       "said": f"the total also takes in {_where(st, cell, rel['axis'], dec)} ({fmt(v)})"})

    # 5: carried from the lines it adds (the doubt's line is itself a total, on the other axis)
    carried = None
    for other in rels:
        if rel.get("terms") or other.get("terms"):
            continue
        if other is rel or other["axis"] == rel["axis"] or other.get("of") == "mean":
            continue
        if other["total"] != (bad["row"] if rel["axis"] == "columns" else bad["col"]):
            continue
        gaps = {m: gap(grid, rel, m) for m in other["members"]}
        off = {m: g for m, g in gaps.items() if g}
        if off and _same(sum(off.values()), diff):
            names = ", ".join(f"'{_label(st, m, dec)}' ({fmt(g)})" if rel["axis"] == "columns" else f"{_colname(st, m)} ({fmt(g)})" for m, g in off.items())
            carried = {"kind": "carried", "row": bad["row"], "col": bad["col"], "value": None, "from": raw((bad["row"], bad["col"])),
                       "lines": list(off), "said": f"the same difference is in the lines this total adds: {names}; the slip, or what the "
                                                     f"total includes beyond its parts, is there, not here"}
            found["carried"].append(carried)
            break

    # 6: a note on the table that names this figure or the difference
    pv = raw(tcell) or ""
    keys = {re.sub(r"\D", "", pv)} | ({re.sub(r"\D", "", fmt(abs(diff)))} if abs(diff) >= 100 else set())
    for n in st.get("notes") or []:
        flat = re.sub(r"(?<=\d)[\s   .](?=\d{3})", "", n.get("text") or "")
        if any(k and len(k) >= 3 and re.search(rf"(?<!\d){k}(?!\d)", flat) for k in keys):
            found["notes"].append({"kind": "notes", "row": bad["row"], "col": bad["col"], "value": None, "from": pv,
                                   "said": "a note on this table says: " + re.sub(r"\s+", " ", n["text"]).strip()[:300]})

    # weigh the value candidates: drop one that breaks a sum that holds now; prefer one that closes another, or that is read
    values = [c for k in ("figure", "digit", "length", "swap") for c in found[k]]
    for c in values:
        cell = (c["row"], c["col"])
        nv = checks.number(checks.unglue_percent(c["value"]), dec)
        c["support"], c["breaks"] = [], []
        for orel, pos in _involving(rels, cell):
            if orel is rel and pos == at:
                continue
            before, after = gap(grid, orel, pos), gap(grid, orel, pos, {cell: nv})
            if before is None or after is None:
                continue
            what = f"the sum {'down' if orel['axis'] == 'rows' else 'across'} at {_label(st, pos, dec) if orel['axis'] == 'columns' else _colname(st, pos)}"
            t_ = float(orel.get("tol") or 0.0) + 1e-9
            if abs(before) <= t_ < abs(after):
                c["breaks"].append(what)
            elif abs(after) <= t_ < abs(before):
                c["support"].append(f"it also closes {what}")
        digits = re.sub(r"\D", "", c["value"])
        reads = _ocr_reads(side_cells, cell)
        if digits in reads:
            c["support"].append(f"the OCR reads {c['value']} there")
        elif reads and all(r == re.sub(r"\D", "", c["from"] or "") for r in reads):
            c["ocr_reads_printed"] = True
        if readings:
            try:
                others = readings(cell[0], cell[1]) or {}
            except Exception:       # a reading laid out otherwise: no say
                others = {}
            if any(re.sub(r"\D", "", str(v or "")) == digits for v in others.values()):
                c["support"].append(f"another reading of the page has {c['value']}")
    for k in ("digit", "length", "swap"):
        found[k] = [c for c in found[k] if not c["breaks"]]
    values = [c for k in ("digit", "length", "swap") for c in found[k]]

    explain = None
    # a line that is not a figure comes first: read as the digits its stray characters stand for and closing, it is the cause; with the
    # difference as its value, only when that value keeps the digits it shows, in order ('78#' and 781; '12 a)' and 12), one cell alone
    figs = [c for c in found["figure"] if not c["breaks"]]
    read = [c for c in figs if c["read"]]
    fits = [c for c in figs if not c["read"] and _keeps_digits(c["from"], c["value"])]
    if len(read) == 1:
        explain = read[0]
    elif not read and len(found["figure"]) == 1 and len(fits) == 1:
        explain = fits[0]
    elif carried:
        explain = carried
    else:
        pool = values + found["lines"]
        if len(pool) == 1:
            explain = pool[0]
        elif len(pool) > 1:
            backed = [c for c in pool if c.get("support")]
            if len(backed) == 1:
                explain = backed[0]
            else:
                digit = [c for c in found["digit"]]
                if len(digit) == 1 and not found["lines"] and digit[0]["weight"] >= 20:
                    explain = digit[0]      # one common look-alike against only dropped/added/swapped digits: the look-alike
    # the figure step is said only where a line is not a figure: an attempt on any other sum stays what it was, so recording it again
    # (dig-a check, explain-sums --write) does not turn the doubts agents already looked at into new ones
    tried = [{"step": k, "label": LABEL[k], "found": len(found[k])} for k, _ in STEPS if k != "figure" or nfs]
    if nfs:                 # the viewer's card lists what was tried when nothing explains the sum: the line is named there too
        tried[0]["label"] = ("lines that are not figures, counted as nothing: " + "; ".join(
            f"{_label(st, x['row'], dec)} reads '{x['text']}'" for x in nfs[:3]) + (" …" if len(nfs) > 3 else ""))
    cands = [_public(c, st, dec) for c in (found["figure"] + values + found["lines"] + found["carried"] + found["notes"])][:8]
    if explain:
        e = _public(explain, st, dec)
        said = e["why"]
    else:
        e = None
        ways = values + found["lines"]
        if ways:
            said = (f"{len(ways)} ways would make it add up and nothing tells them apart: "
                    + "; ".join(_public(c, st, dec)["why"] for c in ways[:3]) + (" …" if len(ways) > 3 else ""))
        else:
            said = "tried " + ", ".join(LABEL[k] for k, _ in STEPS if k not in ("notes", "figure")) + f": nothing explains a difference of {checks.compound_text(diff, rel['radix']) if rel.get('radix') else fmt(diff)}"
        if found["notes"]:
            said = found["notes"][0]["said"] + ". " + said
        if nfs:             # never silent: a line the sum counted as nothing is named, whatever else was found
            said = ("; ".join(f"{_where(st, (x['row'], x['col']), rel['axis'], dec)} reads '{x['text']}', not a figure, and counts as "
                              f"nothing in this sum" for x in nfs[:3]) + (f" (and {len(nfs) - 3} more)" if len(nfs) > 3 else "") + ". " + said)
    return {"v": VERSION, "tried": tried, "explain": e, "candidates": cands, "said": said, "diff": diff}


# ---- a sum doubt dig-a's check did not raise (Mappas c010/c015, French c138/c218/c222) ----------------------------------------
# A doubt about a total raised by an agent or by a book's own script ('the ports add to …, the TOTAL is …') got no attempt: the
# attempt ran only on the doubts `dig-a check` raised from a relation it believes. So the reviewer saw no possible causes, and the
# refresh list said 'dig-a never tried' after every decision. Such a doubt is now tried on the sum it is about, found as below; when
# none is found, that is what dig-a records and says.

def _texts_of_col(st: dict, col: str) -> list[str]:
    c = next((c for c in st["columns"] if c["id"] == col), None)
    if c is None:
        return []
    return [str(c["id"]).replace("_", " "), str(c.get("name") or "")] + [str(h.get("text") or "") for h in st.get("header") or [] if h.get("cols") == [col]]


def total_column(st: dict, col: str) -> bool:
    """The column is headed as a total (TOTAL, Totaal, Totaux, Tot., Somme …) by its name or its own printed header cell."""
    return any(says_total(t.strip()) for t in _texts_of_col(st, col) if t.strip())


def raised_elsewhere(i: dict) -> bool:
    """An open doubt about a sum on one cell that dig-a's own sum check did not raise (an agent's, a book script's)."""
    from . import reasons
    if not (i.get("open") and i.get("row") and i.get("col")) or i.get("found_by") == "check:sum":
        return False
    return reasons.check_of(i.get("found_by")) == "sum" or "sum-off" in (i.get("why") or [])


def own_relation(st: dict, row: str, col: str, dec=None, rels: list[dict] = ()) -> tuple[dict | None, dict | None, str]:
    """The sum a doubt on (row, col) is about, when it was not raised by dig-a's check: (rel, bad, how it was found) as
    checks.table_sums gives them, or (None, None, why none). In this order:
      1. a relation the check finds with this figure as its total, also one it does not rely on (too few of its kind close in the
         table: no doubt is raised from it, but a doubt someone else raised is about it);
      2. across the line: the figure's column is headed as a total (TOTAL, Totaal, Totaux): the line's other figure columns,
         believed only when they add to the total column in another line of the table;
      3. down the column: the figure's line has the role total or subtotal: the lines with a figure in the column since the total
         line before, believed only when they add to that line in another column.
    A sum with a figure not fully read ('?223$568') in it is not tried: that figure, not the total, is what is unknown."""
    grid = _grid(st, dec)
    cell = (row, col)
    raw = lambda c: str((st["rows"].get(c[0]) or {}).get(c[1]) or "")
    if grid.get(cell) is None:
        return None, None, (f"the figure is not fully read ({raw(cell)}): the sum may settle its hidden digits" if "?" in raw(cell)
                            else f"the figure ({raw(cell) or 'blank'}) is not a plain figure")
    held = lambda cells: [c for c in cells if "?" in raw(c)]

    def bad_of(rel, at):
        ts, ms = _terms(rel, at)
        g = gap(grid, rel, at)
        if g is None or abs(g) <= float(rel.get("tol") or 0.0) + 1e-9:
            return None
        printed = round(sum((grid.get(c) or 0) * w for c, w in ts), 6)
        return {"row": row, "col": col, "printed": printed, "sum": round(printed - g, 6)}

    for rel in rels:
        if rel.get("of") == "mean":
            continue
        if rel.get("terms"):
            if cell not in [(r, c) for r, c, _ in rel["terms"]["total"]]:
                continue
            at = rel["at"]
        elif rel["axis"] == "rows" and rel["total"] == row:
            at = col
        elif rel["axis"] == "columns" and rel["total"] == col:
            at = row
        else:
            continue
        if rel.get("unbelieved") and (rel.get("family") or [0])[0] < 1:
            continue        # a kind of sum that closes nowhere in the table says nothing about which lines this total adds
        h = held([c for c, _ in sum(_terms(rel, at), [])])
        if h:
            return None, None, f"the sum the check finds there takes in {', '.join(f'{r}/{c}' for r, c in h)}, not fully read"
        b = bad_of(rel, at)
        if b and rel.get("over"):       # R132: its lines began on a part before (or: a block under a total no role is recorded on)
            return rel, b, (f"the block {'over ' + ' and '.join(rel['over']) + ' ' if len(rel['over']) > 1 else ''}from {rel['start']}, {rel['n']} lines"
                            + (f" (figures in a rounded unit: the sum closes within {rel['tol']:g})" if rel.get("tol") else ""))
        if b:
            how = "the sum dig-a's check finds there" + (" (a kind of sum it raises no doubt from: too few of its kind close in this table)" if rel.get("unbelieved") else "")
            return rel, b, how
        if rel.get("over") and gap(grid, rel, at) is not None:
            return None, None, (f"the block over {' and '.join(rel['over'])} from {rel['start']} ({rel['n']} lines) closes with the figures "
                                "as they stand" + (f", within its rounding ({rel['tol']:g})" if rel.get("tol") else "") + ": nothing to explain")
    rows = list(st["rows"])
    cols = [c["id"] for c in st["columns"]]
    if total_column(st, col):
        members = [c for c in checks.value_columns(st, dec) if c != col and not total_column(st, c) and sum(grid.get((r, c)) is not None for r in rows) >= 2]
        rel = {"axis": "columns", "total": col, "members": members, "of": "line"}
        closes = [r for r in rows if r != row and gap(grid, rel, r) == 0]
        if len(members) >= 2 and closes:
            h = held([(row, m) for m in members])
            if h:
                return None, None, f"the sum across its line takes in {', '.join(f'{r}/{c}' for r, c in h)}, not fully read"
            b = bad_of(rel, row)
            if b:
                return rel, b, (f"the sum across its line of the other figure columns ({_colname(st, members[0])} to {_colname(st, members[-1])}), "
                                f"which add to {_colname(st, col)} in {len(closes)} other line{'s' if len(closes) > 1 else ''}")
    roles = {r: v["role"] for r, v in (st.get("roles") or {}).items() if r in st["rows"]}
    if roles.get(row) in ("total", "subtotal"):
        k = rows.index(row)
        start = max((j for j in range(k) if roles.get(rows[j]) in ("total", "subtotal")), default=-1)
        members = [r for r in rows[start + 1:k] if roles.get(r) not in ("heading", "note", "units", "head", "section")]
        rel = {"axis": "rows", "total": row, "members": members, "of": "block"}
        if len(members) >= 2:
            closes = [c for c in checks.value_columns(st, dec) if c != col and gap(grid, rel, c) == 0]
            if closes:
                h = held([(m, col) for m in members])
                if h:
                    return None, None, f"the sum of the lines above takes in {', '.join(f'{r}/{c}' for r, c in h)}, not fully read"
                b = bad_of(rel, col)
                if b:
                    return rel, b, (f"the sum of the lines above it since the total before ('{_label(st, members[0], dec)}' to "
                                    f"'{_label(st, members[-1], dec)}'), which add to its line in {len(closes)} other column{'s' if len(closes) > 1 else ''}")
    return None, None, ("dig-a finds no sum on this page with this figure as its total that closes elsewhere in the table (no relation of "
                        "the check, no total column whose line adds up in another line, no total line whose block adds up in another column): "
                        "its lines may be printed on another page, or the sum is of another kind")


def attempt_doubt(st: dict, i: dict, rels: list[dict], dec=None, side_cells: dict | None = None, readings=None) -> dict:
    """The attempt for a doubt raised_elsewhere: explain it on its own_relation, with the relation in the result (so the viewer shows
    the printed total, the sum and the difference); or, when no sum is found, a record of that ('norel'), so the doubt is not listed
    again as never tried."""
    if (i["row"], i["col"]) in (st.get("restored") or {}):
        # R132: a doubt that is the cell's restoration (a value to use with a claim dig-a checked, which still holds): the sum it
        # speaks of closes with that value; there is no failing sum to explain (tabgencom p66 r036 '5?5', restored 545 by its block)
        return {"v": VERSION, "tried": [{"step": "relation", "label": "finding the sum this figure is the total of", "found": 0}],
                "explain": None, "candidates": [], "norel": True,
                "said": "nothing to explain: the cell is restored from evidence dig-a checked (its claim holds with the value to use)"}
    rel, bad, how = own_relation(st, i["row"], i["col"], dec, rels)
    if rel is None:
        return {"v": VERSION, "tried": [{"step": "relation", "label": "finding the sum this figure is the total of", "found": 0}],
                "explain": None, "candidates": [], "said": f"not tried: {how}", "norel": True}
    att = attempt(st, rel, bad, rels, dec, side_cells, readings)
    att["said"] = f"taken as {how}: {att['said']}"
    att.update(members=rel["members"], axis=rel["axis"], printed=bad["printed"], sum=bad["sum"], own=how)
    if rel.get("terms"):
        att.update({k: rel[k] for k in ("member_col", "radix", "sub_col", "of", "over", "tol") if rel.get(k)})
    return att


def _public(c: dict, st: dict, dec=None) -> dict:
    """A candidate as the viewer gets it: {kind, row, col, value, from, why, support}."""
    if c["kind"] in ("digit", "length", "swap"):
        who = f"'{_label(st, c['row'], dec)}', {_colname(st, c['col'])}"
        why = f"{who} as {c['value']}, not {c['from']} ({c['said']}), makes the sum agree"
        if c.get("support"):
            why += "; " + "; ".join(c["support"])
        if c.get("ocr_reads_printed"):
            why += f"; the OCR reads {c['from']} there too"
        why += f". On the print: {c['value']} means a misreading, {c['from']} a misprint in the book"
    else:
        why = c["said"]
        if c["kind"] == "figure" and c.get("support"):
            why += "; " + "; ".join(c["support"])
    out = {"kind": c["kind"], "row": c["row"], "col": c["col"], "value": c.get("value"), "from": c.get("from"), "why": why}
    if c.get("support"):
        out["support"] = list(c["support"])
    if c.get("lines"):
        out["lines"] = list(c["lines"])
    return out


def overruled(el, before_st: dict, after_st: dict, row: str, col: str, before: str, after: str, dec=None, tol=None) -> dict | None:
    """A figure changed against what every reading of the page has (R85). Two readings or more that agree are evidence; one more look
    that says otherwise, on digits that look alike, is not enough by itself (Mappas pdf 187: both readings 493, changed to 403 with no
    doubt; the reviewer reads 493). None when it is not that case (fewer than two readings, they do not agree on the old figure, not a
    figure). Else {readings, before, after, supports, breaks}: `supports` the sums that did not close and close with the new figure,
    `breaks` those that closed and no longer do. With a support the change stands by arithmetic; without one a doubt is due."""
    from . import aligned, printed
    fmt = numfmt.coerce(dec) if not isinstance(dec, numfmt.Format) else dec
    cell = (row, col)
    try:
        kb, ka = el.keys(before_st).get(cell), el.keys(after_st).get(cell)
    except Exception:          # noqa: BLE001
        kb = ka = None
    was = printed.read(before, kb, fmt=fmt, looked=cell in (before_st.get("key_edits") or {}))
    now = printed.read(after, ka, fmt=fmt, looked=True)
    if not (was.digits and now.digits) or "?" in now.digits:
        return None
    figure = lambda x, y: bool(set(printed.differ(x, y)) & set(printed.FIGURE_PARTS))
    if not figure(was, now):
        return None
    try:
        rd = el.readings_of_cell(row, col, before_st) or {}
        held = aligned.held_said(aligned.align(el, before_st), row, col)
    except Exception:          # noqa: BLE001  (a reading laid out otherwise has no say)
        return None
    if len(rd) < 2 or any(figure(printed.read(v, held.get(k), fmt=fmt), was) for k, v in rd.items()):
        return None
    g0, g1 = _grid(before_st, dec), _grid(after_st, dec)
    supports, breaks = [], []
    r0 = checks.table_sums(before_st, dec, tol)
    for rel, pos in _involving(r0, cell):
        a, b = gap(g0, rel, pos), gap(g1, rel, pos)
        if a is None or b is None:
            continue
        what = f"the sum at {rel['total']}" + (f"/{rel['at']}" if rel.get("at") else f" ({pos})")
        if a != 0 and b == 0:
            supports.append(what)
        elif a == 0 and b != 0:
            breaks.append(what)
    return {"readings": len(rd), "before": before, "after": after, "supports": supports, "breaks": breaks}


def _far_readings(el, st: dict, own):
    """readings(row, col) for the lines of a sum over pages: this table's from its own readings, another part's (pN/part/rNNN) from that
    part's."""
    def read(r, c):
        if "/" not in str(r):
            return own(r, c)
        from . import aligned
        return dict(enumerate(aligned.evidence(el, st).read(r, c)))
    return read


def pin_cells(side: dict | None) -> dict:
    """{(row, col): pin cell} of a sidecar that is current; {} otherwise."""
    if not side or side.get("stale"):
        return {}
    return {(c["row"], c["col"]): c for c in side.get("cells") or []}


def outcome(att: dict) -> str:
    """What an attempt found, in one word: norel (no sum found to try), explained (one candidate stands), ambiguous (several), none."""
    if att.get("norel"):
        return "norel"
    if att.get("explain"):
        return "explained"
    return "ambiguous" if any(c.get("kind") in ("digit", "length", "swap", "lines") for c in att.get("candidates") or []) else "none"


def nothing_explains(i: dict) -> bool:
    """R124: an open sum doubt (dig-a's own, or one an agent or a script raised about a sum) that dig-a tried to explain and found
    nothing for: no misread digit, no line counted twice or left out, no explanation and no candidate (R124: an agent's place, which
    it looks into however it sees fit: several misreads, a line missing, an error of the print)."""
    if not i.get("open") or not (i.get("found_by") == "check:sum" or raised_elsewhere(i)):
        return False
    d = i.get("detail") or {}
    return bool(d.get("tried")) and outcome(d) == "none"


def attempts(el, st: dict | None = None, dec=None, tol=None) -> list[tuple[dict, dict | None]]:
    """[(doubt, attempt)] for every open sum doubt of an element (`dig-a explain-sums`, `dig-a first-look`): dig-a's own (check:sum) on
    the sum it doubts, as the table stands (None when that sum no longer fails: stale, left for the next `dig-a check`); one an agent or
    a book's script raised, on the sum it is about, the cells as other print restores them (R92)."""
    from . import lib, pin
    from .element import with_restored
    issues = [i for i in el.open_issues()]
    own = [i for i in issues if i.get("found_by") == "check:sum"]
    others = [i for i in issues if raised_elsewhere(i)]
    if not own and not others:
        return []
    st = st or el.state()
    dec = dec if dec is not None else numfmt.of(el.ref.slug, el.ref)
    tol = tol if tol is not None else lib.source(el.ref.slug).get("sum_tolerance")
    rels = checks.table_sums(st, dec, tol)
    side = pin_cells(pin.load(el, st)) if pin.sidecar_path(el).exists() else {}
    readings = lambda x, y: el.readings_of_cell(x, y, st)
    out: list[tuple[dict, dict | None]] = []
    if others:
        rst = with_restored(st, el)
        over, wide = over_pages(el, rst, dec)          # R132: a total whose lines began on a part before is tried on them
        cut = {(r["total"], r["at"]) for r in over}
        rels_o = over + [r for r in rels if not (r.get("terms") and (r.get("total"), r.get("at")) in cut)]
        out += [(i, attempt_doubt(wide, i, rels_o, dec, side, _far_readings(el, st, readings) if over else readings)) for i in others]
    for i in own:
        d = i.get("detail") or {}
        hit = next(((r, b) for r in rels for b in r["bad"] if b["row"] == i.get("row") and b["col"] == i.get("col")
                    and r["axis"] == d.get("axis", r["axis"]) and (not d.get("members") or r["members"] == d["members"])), None)
        hit = hit or next(((r, b) for r in rels for b in r["bad"] if b["row"] == i.get("row") and b["col"] == i.get("col")), None)
        out.append((i, attempt(st, hit[0], hit[1], rels, dec, side, readings) if hit else None))
    return out
