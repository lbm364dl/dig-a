"""What the print does not show but other print settles (R82).

A digit under a blot, two letters worn away: the cell keeps what is printed (`14.081$26?`), a doubt says why, and a decision says what
to use. Where other print leaves one reading only, that is not a question for a person: the agent restores the value and says what it
rests on, as a claim dig-a can check. Three kinds of claim:

  sum:TOTAL=PART+PART+…   the printed total is the sum of these printed cells, one of which is the doubted cell: with the value to use
                          in its place the sum closes exactly. One unknown in a sum has one answer, so nothing else fits.
  same:CELL               the same words (or the same figure) are printed whole in another cell: the value to use is what stands there.
  rate:CELL=BASE*RATE@SRC a figure computed from another printed figure by a printed rate (a duty at 7 per cent of a value, a share of a
                          total): CELL or BASE is the doubted cell; RATE is a number (`7%`, `1½%`, `0.015`) and SRC where it is printed
                          (a cell, `rNNN/taxa`, or a heading, `head:TEXT`), which must state that number. A rate is printed rounded or
                          truncated, so it is not an equation: every reading of the doubted cell (each `?` tried) is put in, and the
                          claim holds only when exactly one of them leaves |CELL - BASE x RATE| within the book's tolerance
                          (source.json `sum_tolerance`, else one unit of the last printed place of CELL). A cut last digit (`96$65?`,
                          where 96$657 and 96$658 both fit) leaves several and is refused: a person is asked.

A cell is `rNNN/col` of the same table, or `pN/part/rNNN/col` of another part of the book. Every other cell of the claim must be
readable (no `?`, no open doubt), with three exceptions in a sum:
  - a cell restored from evidence (its open doubts carry a value to use and checked claims that still hold) counts by its value to
    use; a chain is followed, and one that comes back to the cell rests on itself and does not count;
  - the total, when its only open doubt is the sum doubt on this very sum (the slip the unread digits explain);
  - several held cells restored together (`together`, decide --with CELL=VALUE): every assignment of their unread digits (each `?`
    a digit) is tried, and the claim holds only when exactly one closes the sum, and it is the values given. Two blots at the same
    place value leave several and are refused with the count: a person is asked.
A claim that does not hold is refused with the numbers, and the doubt stays a question for a person. The checked claim is kept on
the decision (`settles`); the cell itself is not changed (docs/faithful.md): exports carry the value to use.

An agent cannot use this to make a doubt go away: without a claim that holds, a decision is a suggestion and a person is asked.
"""
from __future__ import annotations

import itertools
import math
import re
import threading
from fractions import Fraction

from . import checks, lib, numfmt

HELD = re.compile(r"\?")


def _cell(el, st: dict, ref: str):
    """(element, state, row, col, text) of `rNNN/col` here or `pN/part/rNNN/col` elsewhere in the book."""
    parts = [p for p in str(ref).strip().split("/") if p]
    if len(parts) == 2:
        e, s, (row, col) = el, st, parts
    elif len(parts) == 4:
        from .element import Element
        e = Element(lib.Ref.parse(f"{el.ref.slug}/{parts[0]}/{parts[1]}")).must_exist()
        s, row, col = e.state(), parts[2], parts[3]
    else:
        raise lib.FolioError(f"'{ref}': a cell is rNNN/col (this table) or pN/part/rNNN/col (another part of the book)")
    if row not in s["rows"] or col not in s["rows"][row]:
        raise lib.FolioError(f"{e.ref} has no cell {row}/{col}")
    return e, s, row, col, str(s["rows"][row][col] or "")


def fits_print(printed: str, use: str, fmt=None) -> bool:
    """Does the value to use agree with what the cell shows? Every character the print shows must be there, in order; each `?` stands
    for one character the print does not show (a digit with the thousands mark beside it, a letter). '?815$277' fits '1.815$277',
    not '815$277' (a digit is there, unread) and not '395.686$677'; 'Estados do R?? da Prata' fits 'Estados do Rio da Prata', not
    'Hespanha'."""
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt
    seps = "".join(re.escape(m) for m in (fmt.thousands or ())) or "."
    rx = "".join(rf"[^\s][{seps}]?" if ch == "?" else r"\s+" if ch.isspace() else re.escape(ch)
                 for ch in re.sub(r"\s+", " ", str(printed or "").strip()))
    return re.fullmatch(rx, re.sub(r"\s+", " ", str(use or "").strip()), re.I) is not None


def _doubted(e, s: dict, r: str, c: str) -> list[str]:
    return [i["id"] for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]


_LOCAL = threading.local()          # per thread: the cells being checked now (a claim that runs back through one rests on itself),
                                    # and what one check found already restored or not (a cross table would otherwise be checked
                                    # again along every path through it)


def _checking() -> list:
    if not hasattr(_LOCAL, "stack"):
        _LOCAL.stack, _LOCAL.memo, _LOCAL.cycles = [], {}, 0
    return _LOCAL.stack


class _Top:
    """One check from the outside: the memo lives as long as it does."""
    def __enter__(self):
        self.top = not _checking()
        if self.top:
            _LOCAL.memo, _LOCAL.cycles = {}, 0

    def __exit__(self, *exc):
        if self.top:
            _LOCAL.memo = {}


def restored(e, s: dict, r: str, c: str):
    """The value to use of a cell restored from evidence: every open doubt on it carries a value to use and checked claims, the
    same value, and every claim still holds against the cells as they are now. None otherwise (held, or a doubt for a person).
    A chain is followed; a claim that comes back to a cell being checked does not count (it would rest on itself)."""
    key = (str(e.ref), r, c)
    with _Top():
        if key in _checking():
            _LOCAL.cycles += 1
            return None
        if key in _LOCAL.memo:
            return _LOCAL.memo[key]
        mine = [i for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]
        uses = {str(i.get("use")) for i in mine}
        if not mine or any(i.get("use") is None or not i.get("settles") for i in mine) or len(uses) != 1:
            _LOCAL.memo[key] = None
            return None
        use, cycles = uses.pop(), _LOCAL.cycles
        _checking().append(key)
        try:
            out = use if all(holds(e, s, r, c, use, cl) for i in mine for cl in i["settles"]) else None
        finally:
            _checking().pop()
        if out is not None or _LOCAL.cycles == cycles:      # a 'no' that met a cell being checked holds only on this path
            _LOCAL.memo[key] = out
        return out


def _sum_doubt_of(e, s: dict, r: str, c: str, total: tuple, parts: set) -> bool:
    """Is every open doubt on this cell a sum doubt (check:sum) on this very sum: the cell its total, the parts its lines?"""
    mine = [i for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]
    if not mine:
        return False
    for i in mine:
        d = i.get("detail") or {}
        if i.get("found_by") != "check:sum" or (str(e.ref), r, c) != total or not d.get("members"):
            return False
        if d.get("axis") == "rows":
            lines = {(str(e.ref), m, d.get("member_col") or c) for m in d["members"]}
        elif d.get("axis") == "columns":
            lines = {(str(e.ref), r, m) for m in d["members"]}
        else:
            return False
        if lines != parts:
            return False
    return True


def _assignments(cells: list, fmt) -> tuple[int, list, dict]:
    """The value assignments of the held cells that close a sum (sign x value of every cell adds to 0). `cells`: [(sign, key,
    printed, fixed value or None)], the held ones with no fixed value; each `?` is one digit the print does not show, and two
    readings of a cell with the same value are one. (how many close, a few of them [{key: value}], {key: {value: a reading}})."""
    if sum(str(p).count("?") for _s, _k, p, v in cells if v is None) > _JOINT_MAX:
        raise lib.FolioError(f"sum: more than {_JOINT_MAX} digits unread in the cells restored together: too many to try; restore some "
                             f"cells first (on their own, or by another claim) and count them as restored")
    fixed, var, shown = Fraction(0), [], {}
    for sign, key, printed, v in cells:
        if v is not None:
            fixed += sign * _num(v)
            continue
        bits, opts = printed.split("?"), {}
        for combo in itertools.product("0123456789", repeat=len(bits) - 1):
            t = bits[0] + "".join(d + b for d, b in zip(combo, bits[1:]))
            x = numfmt.value(t, fmt)
            if x is not None:
                opts.setdefault(_num(x), t)
        shown[key] = opts
        var.append((sign, key, list(opts)))
    # in whole units of the finest place (integers add fast), then partial sums cell by cell, each with how many assignments reach
    # it and a few of them: counted exactly, no full product built
    den = 1
    for x in [fixed] + [x for _s, _k, o in var for x in o]:
        den = den * x.denominator // math.gcd(den, x.denominator)
    reach: dict = {0: (1, [{}])}
    for sign, key, opts in var:
        nxt: dict = {}
        for acc, (n, ways) in reach.items():
            for x in opts:
                a = acc + sign * int(x * den)
                m, w = nxt.get(a, (0, []))
                nxt[a] = (m + n, w + [{**y, key: x} for y in ways[:6 - len(w)]] if len(w) < 6 else w)
        reach = nxt
    fixed = int(fixed * den)
    n, some = reach.get(-fixed, (0, []))
    return n, some, shown


def _fold(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().rstrip(".").casefold()


def check(el, st: dict, row: str, col: str, use: str, claim: str, together: dict | None = None) -> dict:
    """The claim, checked: what is kept on the decision. Raises FolioError with the reason when it does not hold. `together`
    ({cell: value to use}, sum: only): other held cells of the sum restored with this one (docs/review.md)."""
    if together and not str(claim).strip().lower().startswith("sum:"):
        raise lib.FolioError("cells restored together (--with) go with a sum: claim only")
    fmt = numfmt.of(el.ref.slug)
    kind, _, spec = str(claim).partition(":")
    kind, spec = kind.strip().lower(), spec.strip()
    here = (str(el.ref), row, col)
    printed = str(st["rows"][row][col] or "")
    if not fits_print(printed, use, fmt):          # the evidence may settle what is NOT shown; it may not contradict what is
        raise lib.FolioError(f"'{use}' does not fit what the cell shows ('{printed}'): every printed character must be there, "
                             f"each ? one character the print does not show")
    if kind == "same":
        e, _s, r, c, text = _cell(el, st, spec)
        if (str(e.ref), r, c) == here:
            raise lib.FolioError("same: names the doubted cell itself; it must be another place where the same is printed whole")
        if HELD.search(text) or _doubted(e, _s, r, c):
            raise lib.FolioError(f"same:{spec} holds '{text}', itself not clear or doubted: it settles nothing")
        if _fold(text) != _fold(use):
            raise lib.FolioError(f"same:{spec} prints '{text}', not '{use}'")
        return {"kind": "same", "cell": f"{e.ref}/{r}/{c}", "text": text}
    if kind == "sum":
        return _sum(el, st, use, spec, fmt, here, together or {})
    if kind == "rate":
        return _rate(el, st, row, col, use, spec, fmt, here)
    raise lib.FolioError("a claim is sum:TOTAL=PART+PART+…, same:CELL or rate:CELL=BASE*RATE@SOURCE (docs/review.md, settled by evidence)")


def sum_cells(el, st: dict, claim: str) -> list[str]:
    """The cells a sum: claim names, each `slug/pN/part/rNNN/col` ([] for another kind of claim)."""
    kind, _, spec = str(claim).partition(":")
    if kind.strip().lower() != "sum":
        return []
    total_ref, _eq, parts_s = spec.strip().partition("=")
    out = []
    for ref in [total_ref] + [p for p in parts_s.split("+") if p.strip()]:
        e, _s, r, c, _t = _cell(el, st, ref)
        out.append(f"{e.ref}/{r}/{c}")
    return out


def _sum(el, st: dict, use: str, spec: str, fmt, here: tuple, together: dict) -> dict:
    """sum:TOTAL=PART+PART+…  One unknown: with the value to use in its place the sum closes exactly. Every other cell counts by
    what is printed, or, restored from evidence whose claims still hold, by its value to use (a chain is followed; one that comes
    back to the cell rests on itself and does not count); the total's own sum doubt on this very sum does not stop it.
    Several unknowns restored together (`together`): every assignment of their unread digits is tried, and the claim holds only
    when exactly one closes the sum, and it is the values given."""
    total_ref, eq, parts_s = spec.partition("=")
    refs = [p for p in parts_s.split("+") if p.strip()]
    if not eq or not refs:
        raise lib.FolioError("sum: is TOTAL=PART+PART+… (cells), one of them the doubted cell")
    cells = []                                       # (ref as written, key, full name, element, state, row, col, text)
    for ref in [total_ref] + refs:
        e, _s, r, c, text = _cell(el, st, ref)
        full = f"{e.ref}/{r}/{c}"
        if any(x[2] == full for x in cells):
            raise lib.FolioError(f"sum: {ref} is named twice: each printed cell counts once")
        cells.append((ref.strip(), (str(e.ref), r, c), full, e, _s, r, c, text))
    if sum(x[1] == here for x in cells) != 1:
        raise lib.FolioError("sum: the doubted cell must be in the sum exactly once (as the total or as one of its parts)")
    with_ = {}                                       # key -> (ref as written, value to use)
    for ref, u in together.items():
        e, _s, r, c, text = _cell(el, st, ref)
        key = (str(e.ref), r, c)
        if key == here:
            raise lib.FolioError(f"sum: {ref} is the doubted cell itself; --with names the other cells restored with it")
        if key not in {x[1] for x in cells}:
            raise lib.FolioError(f"sum: {ref} is not a cell of this sum: cells restored together are cells of the claim")
        if not fits_print(text, u, fmt):
            raise lib.FolioError(f"sum: '{u}' does not fit what {ref} shows ('{text}'): every printed character must be there, "
                                 f"each ? one character the print does not show")
        if numfmt.value(u, fmt) is None:
            raise lib.FolioError(f"sum: {ref} to use '{u}' is not a figure in this book's format")
        with_[key] = (ref, str(u))
    total_key, part_keys = cells[0][1], {x[1] for x in cells[1:]}
    terms, rest, sum_doubt = [], {}, False            # (sign, key, printed, value or None when its digits are tried)
    top = _Top()
    top.__enter__()
    _checking().append(here)
    try:
        for i, (ref, key, full, e, _s, r, c, text) in enumerate(cells):
            sign = -1 if i == 0 else 1
            if key == here or key in with_:
                u = use if key == here else with_[key][1]
                v = numfmt.value(u, fmt)
                if v is None:
                    raise lib.FolioError(f"sum: {ref} holds '{u}', not a figure in this book's format")
                terms.append((sign, key, (str(st["rows"][here[1]][here[2]] or "") if key == here else text), v, u))
                continue
            if not HELD.search(text) and not _doubted(e, _s, r, c):
                v = numfmt.value(text, fmt)
            elif (u := restored(e, _s, r, c)) is not None:
                v = numfmt.value(u, fmt)
                rest[full] = u
            elif not HELD.search(text) and _sum_doubt_of(e, _s, r, c, total_key, part_keys):
                v, sum_doubt = numfmt.value(text, fmt), True
            else:
                raise lib.FolioError(f"sum: {ref} holds '{text}', itself not clear or doubted: a sum with two unknowns settles neither"
                                     + (f" (restore it with this cell: --with {ref}=VALUE, or first on its own)" if HELD.search(text) else ""))
            if v is None:
                raise lib.FolioError(f"sum: {ref} holds '{rest.get(full, text)}', not a figure in this book's format")
            terms.append((sign, key, text, v, None))
    finally:
        _checking().pop()
        top.__exit__()
    out = {"kind": "sum", "total": cells[0][2], "parts": [x[2] for x in cells[1:]]}
    if rest:
        out["restored"] = rest
    if sum_doubt:
        out["total_doubted"] = True
    if not with_:                                   # one unknown: it closes exactly with the value, or not at all
        vals = [t[3] for t in terms]
        if vals[0] != sum(vals[1:]):
            raise lib.FolioError(f"sum: with '{use}' the parts add to {sum(vals[1:])} and the total is {vals[0]}: it does not close "
                                 f"(off by {vals[0] - sum(vals[1:])})" + _carried_left_out(cells, _num(vals[0]) - sum(_num(v) for v in vals[1:]), fmt))
        return out
    # several unknowns: every assignment of their unread digits is tried; one only may close, and it is the values given
    name = {x[1]: x[0] for x in cells}
    n, some, shown = _assignments([(s, k, p, None if u is not None else v) for s, k, p, v, u in terms], fmt)
    given = {k: _num(v) for _s, k, _p, v, u in terms if u is not None}
    show = lambda a: ", ".join(f"{name[k]} {shown[k][a[k]]}" for k in name if k in a)
    if n == 0:
        off = -sum(s * _num(v) for s, _k, _p, v, _u in terms)
        raise lib.FolioError(f"sum: no reading of the unread digits closes the sum (with the values given it is off by {_fig(off)}"
                             f"{_carried_left_out(cells, off, fmt)}): the evidence leaves none; a person is asked")
    if n > 1:
        raise lib.FolioError(f"sum: {n} assignments of the unread digits close the sum ({'; '.join(show(a) for a in some)}"
                             f"{' …' if n > len(some) else ''}): the evidence leaves more than one reading; a person is asked")
    if some[0] != given:
        raise lib.FolioError(f"sum: the one assignment that closes is {show(some[0])}, not the values given")
    out["together"] = {next(x[2] for x in cells if x[1] == k): u for k, (_r, u) in with_.items()}
    out["assignments"] = 1
    return out


def _carried_left_out(cells: list, off, fmt) -> str:
    """The words a refused sum adds when a carried line ('Transporte', role carried) in a column of the claim's cells is not among
    its terms and is exactly what the sum is off by (mappas c027 p58: 'off by 23733000', the page's Transporte left out).
    Said only: the claim is refused all the same, and the agent writes it again with the line."""
    if not off:
        return ""
    named = {x[1] for x in cells}
    seen, hits = set(), []
    for ref_w, _key, _full, e, s, _r, col, _t in cells:          # the total's column first, then the parts'
        if (str(e.ref), col) in seen:
            continue
        seen.add((str(e.ref), col))
        for rid, role in (s.get("roles") or {}).items():
            if (role or {}).get("role") != "carried" or (str(e.ref), rid, col) in named or rid not in s["rows"]:
                continue
            text = str(s["rows"][rid].get(col) or "")
            v = numfmt.value(text, fmt) if text and not HELD.search(text) else None
            if v is not None and _num(v) == off:
                hits.append((rid, col, text, ref_w.count("/") == 1, e))
    if not hits:
        return ""
    rid, col, text, here, e = hits[0]
    ref = f"{rid}/{col}" if here else f"p{e.ref.page}/{e.ref.element}/{rid}/{col}"
    return (f"; the carried line {rid} ('{text}', role carried) of column {col} is not among the terms, and with it the sum "
            f"closes: name it as a part (+{ref})")


def _fig(x: Fraction):
    return x.numerator if x.denominator == 1 else float(x)


# ---- rate: a figure computed from another printed figure by a printed rate ---------------------------------------------------------

_FRAC = {"½": Fraction(1, 2), "¼": Fraction(1, 4), "¾": Fraction(3, 4), "⅓": Fraction(1, 3), "⅔": Fraction(2, 3), "⅛": Fraction(1, 8),
         "⅜": Fraction(3, 8), "⅝": Fraction(5, 8), "⅞": Fraction(7, 8)}
_FRAC_RX = "|".join(map(re.escape, _FRAC)) + r"|[1-7]/[248]"
_RATE = re.compile(r"(?:(\d+(?:[.,]\d+)?)\s*(" + _FRAC_RX + r")?|(" + _FRAC_RX + r"))\s*(%|‰)?")
_PERCENT = re.compile(r"%|‰|\bcent|\bp\.\s*c\b|\bpct\b|\bprocent|\bv\.\s*h\b", re.I)
_TOO_MANY = 300_000
_JOINT_MAX = 6          # digits unread in the cells of one sum restored together: 10^6 assignments at most


def _frac(n: str | None, f: str | None) -> Fraction:
    out = Fraction(n.replace(",", ".")) if n else Fraction(0)
    if f:
        out += _FRAC[f] if f in _FRAC else Fraction(f)
    return out


def _rate_of(text: str) -> tuple[Fraction, Fraction, str]:
    """RATE of a claim: (the number as written, the factor it means, the text). '7%' -> (7, 7/100); '1½%' -> (3/2, 3/200); '0.07' -> (7/100, 7/100)."""
    m = _RATE.fullmatch(str(text).strip())
    if not m or not (m.group(1) or m.group(3)):
        raise lib.FolioError(f"rate: '{text}' is not a rate: a number, with % or ‰ when the print gives it so (7%, 1½%, 0.015)")
    n = _frac(m.group(1), m.group(2) or m.group(3))
    return n, n / {"%": 100, "‰": 1000}.get(m.group(4) or "", 1), str(text).strip()


def _states(text: str, number: Fraction, factor: Fraction) -> bool:
    """Does the printed source state this rate? A number in it equal to the claim's number as written ('7 por %' states 7%), or, where
    the print says per cent, a number whose hundredth is the factor ('20 por cento' states 0.2)."""
    pct = _PERCENT.search(text or "")
    for m in _RATE.finditer(text or ""):
        if not (m.group(1) or m.group(3)):
            continue
        n = _frac(m.group(1), m.group(2) or m.group(3))
        if n == number or n == factor or (pct and n / (1000 if "‰" in pct.group(0) else 100) == factor):
            return True
    return False


def _unit(text: str, fmt) -> Fraction:
    """One unit of the last printed place of a figure: 1 of the smallest unit for a whole or parted figure ('2$410' = 2410 réis),
    0.01 for '4,69'."""
    v = numfmt.value(text, fmt)
    if isinstance(v, float):
        mark = fmt.decimal if fmt.decimal and fmt.decimal in text else ("," if "," in text and "." not in text else ".")
        return Fraction(1, 10 ** len(re.sub(r"\D", "", text.rsplit(mark, 1)[-1])))
    return Fraction(1)


def _num(v) -> Fraction:
    return Fraction(str(v)) if isinstance(v, float) else Fraction(v)


def readings(printed: str, fmt) -> list[tuple[str, object]]:
    """Every figure the cell may hold: each `?` tried as each digit, a digit with a thousands mark beside it, or a mark alone (what
    fits_print allows of a figure), kept when it reads as a figure of the book's format. [(text, value)]; refused when there are
    too many to try."""
    held = printed.count("?")
    marks = [*dict.fromkeys([*(fmt.thousands or ()), *([fmt.decimal] if fmt.decimal else []), *(m for m, _ in fmt.parts)])]
    alts = [*"0123456789", *(d + m for d in "0123456789" for m in (fmt.thousands or ())), *marks]
    if len(alts) ** held > _TOO_MANY:
        raise lib.FolioError(f"rate: '{printed}' has {held} characters unread: too many readings to try each one")
    bits = printed.split("?")
    out, seen = [], set()
    for combo in itertools.product(alts, repeat=held):
        t = bits[0] + "".join(c + b for c, b in zip(combo, bits[1:]))
        v = numfmt.value(t, fmt)
        if v is not None and t not in seen and fits_print(printed, t, fmt):
            seen.add(t)
            out.append((t, v))
    return out


def _source(el, st: dict, spec: str) -> tuple[str, str]:
    """(what is stored, the printed text) of where the rate is printed: a cell, or a heading (head:TEXT[@REF]) of the table."""
    if spec.lower().startswith(("head:", "header:")):
        from . import cite
        c = cite.parse(el.ref, st, spec)
        return spec, str(c.get("text") or "")
    e, s, r, c, text = _cell(el, st, spec)
    if HELD.search(text) or _doubted(e, s, r, c):
        raise lib.FolioError(f"rate: the rate's source {spec} holds '{text}', itself not clear or doubted: it settles nothing")
    return f"{e.ref}/{r}/{c}", text


def _rate(el, st: dict, row: str, col: str, use: str, spec: str, fmt, here) -> dict:
    m = re.fullmatch(r"([^=*@]+)=([^=*@]+)\*([^@]+)@(.+)", spec)
    if not m:
        raise lib.FolioError("rate: is CELL=BASE*RATE@SOURCE: CELL the figure computed, BASE the figure it is computed from, one of them "
                             "the doubted cell; RATE the rate (7%, 1½%, 0.015) and SOURCE where it is printed (rNNN/col, head:TEXT)")
    number, factor, rate_text = _rate_of(m.group(3))
    if factor <= 0:
        raise lib.FolioError(f"rate: '{rate_text}' is no rate to compute a figure by")
    src, src_text = _source(el, st, m.group(4).strip())
    if not _states(src_text, number, factor):
        raise lib.FolioError(f"rate: the source {m.group(4).strip()} prints '{src_text}', which does not state {rate_text}: cite where the "
                             f"rate is printed (a ditto mark under it is not the rate)")
    sides = []
    for ref in (m.group(1), m.group(2)):
        e, _s, r, c, text = _cell(el, st, ref)
        mine = (str(e.ref), r, c) == here
        if not mine and (HELD.search(text) or _doubted(e, _s, r, c)):
            raise lib.FolioError(f"rate: {ref.strip()} holds '{text}', itself not clear or doubted: a rate with two unknowns settles neither")
        if numfmt.value(use if mine else text, fmt) is None:
            raise lib.FolioError(f"rate: {ref.strip()} holds '{use if mine else text}', not a figure in this book's format")
        sides.append((f"{e.ref}/{r}/{c}", mine, text))
    if sides[0][0] == sides[1][0]:
        raise lib.FolioError("rate: CELL and BASE are the same cell")
    if sum(s[1] for s in sides) != 1:
        raise lib.FolioError("rate: the doubted cell must be CELL or BASE")
    (cell_ref, cell_mine, cell_text), (base_ref, _bm, base_text) = sides
    printed = str(st["rows"][row][col] or "")
    tol_abs, tol_rel = checks.tolerance(lib.source(el.ref.slug).get("sum_tolerance"))

    def off(v_cell, v_base):
        c_, b_ = _num(v_cell), _num(v_base)
        unit = (_unit(use if cell_mine else cell_text, fmt) if not (tol_abs or tol_rel)
                else max(_num(tol_abs), _num(tol_rel) * abs(c_)))
        return c_ - b_ * factor, unit

    fit = []
    for t, v in readings(printed, fmt):
        d, unit = off(v, numfmt.value(base_text, fmt)) if cell_mine else off(numfmt.value(cell_text, fmt), v)
        if abs(d) <= unit:
            fit.append((t, v))
    values = list(dict.fromkeys(v for _t, v in fit))
    u = numfmt.value(use, fmt)
    d, unit = off(u, numfmt.value(base_text, fmt)) if cell_mine else off(numfmt.value(cell_text, fmt), u)
    say_off = lambda x: f"{float(x):.6g}"
    if abs(d) > unit:
        raise lib.FolioError(f"rate: with '{use}', {use if cell_mine else cell_text} - {base_text if cell_mine else use} x {rate_text} "
                             f"is {say_off(d)}, beyond the tolerance {say_off(unit)}: it does not hold"
                             + (f"; the reading that fits is {fit[0][0]}" if len(values) == 1 else ""))
    if len(values) > 1:
        rel = f"{base_text} x {rate_text}" if cell_mine else f"{cell_text} / {rate_text}"
        raise lib.FolioError(f"rate: {len(values)} readings of '{printed}' come within {say_off(unit)} of {rel} "
                             f"({', '.join(t for t, _v in fit[:6])}{' …' if len(fit) > 6 else ''}): the evidence leaves more than one "
                             f"reading; a person is asked")
    return {"kind": "rate", "cell": cell_ref, "base": base_ref, "rate": rate_text, "source": src, "source_text": src_text[:80],
            "tolerance": say_off(unit)}


def holds(el, st: dict, row: str, col: str, use: str, stored: dict) -> bool:
    """Does a claim kept on a decision still hold against the cells as they are now? (the viewer before it lists a cell as restored,
    `harness done`): a cell of the claim corrected or doubted since takes the restoration back to a person."""
    slug = el.ref.slug
    short = lambda full: full[len(slug) + 1:] if str(full).startswith(slug + "/") else full
    here = lambda full: "/".join(short(full).split("/")[2:]) if short(full).split("/")[:2] == str(el.ref).split("/")[1:3] else short(full)
    try:
        if stored.get("kind") == "same":
            check(el, st, row, col, use, "same:" + here(stored["cell"]))
        elif stored.get("kind") == "sum":
            check(el, st, row, col, use, "sum:" + here(stored["total"]) + "=" + "+".join(here(p) for p in stored["parts"]),
                  together={here(k): v for k, v in (stored.get("together") or {}).items()})
        elif stored.get("kind") == "rate":
            src = stored["source"]
            check(el, st, row, col, use, f"rate:{here(stored['cell'])}={here(stored['base'])}*{stored['rate']}@"
                  + (src if src.lower().startswith(("head:", "header:")) else here(src)))
        else:
            return False
        return True
    except lib.FolioError:
        return False


def say(s: dict) -> str:
    """One checked claim in a reader's words."""
    if s.get("kind") == "same":
        return f"the same is printed whole at {s['cell'].split('/', 1)[1]} (‘{s.get('text', '')}’)"
    if s.get("kind") == "sum":
        short = lambda k: k.split("/", 1)[1]
        out = f"the total at {short(s['total'])} is the sum of {len(s['parts'])} printed cells and closes only with this value"
        if s.get("together"):
            out += (", together with " + ", ".join(f"{short(k)} = {v}" for k, v in s["together"].items())
                    + " (of every reading of their hidden digits, only this one closes)")
        if s.get("restored"):
            out += ", counting " + ", ".join(f"{short(k)} as restored ({v})" for k, v in s["restored"].items())
        return out
    if s.get("kind") == "rate":
        src = s["source"] if str(s["source"]).lower().startswith(("head:", "header:")) else s["source"].split("/", 1)[1]
        return (f"{s['cell'].split('/', 1)[1]} is {s['rate']} of {s['base'].split('/', 1)[1]} (the rate printed at {src}, "
                f"‘{s.get('source_text', '')}’), within {s.get('tolerance', '1')}: only this reading fits")
    return str(s)
