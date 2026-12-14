"""R123.5: how much an open doubt matters, so a list can put the gravest first.

General, from what dig-a knows of the doubt and its table, never from one book's rules: how much the figure could change (the places
its `?` stand for, the other readings named for it, the gap of a sum that is off), measured against the figure itself and against the
largest figure of its column (its total, as a rule); a total weighs a little more; a label, a line of words, little. Nothing is hidden
or closed by it (the record stays whole): it only ranks. `weigh` gives {weight: 0..1, why: a plain reason}.

  '534.00?'   a last digit of a large total: could change it by up to 9 of 534 009          -> low
  '?58'       a first digit lost: could change it by up to 900 of 958                         -> high
  a sum off by 2 of 43 203 (a source's own small misprint)                                    -> low
"""
from __future__ import annotations

import math
import re

from . import numfmt

LABEL, LINE, TABLE, UNREAD, UNSAID, RESTORED, FLOOR = 0.1, 0.45, 0.5, 0.8, 0.3, 0.0, 0.01
_HELD = re.compile(r"\?")
_LETTERS = re.compile(r"[^\W\d_]{2}")


def _n(v, fmt):
    try:
        x = numfmt.value(str(v), fmt) if v is not None else None
    except Exception:          # noqa: BLE001  (a value dig-a cannot read is no figure here)
        return None
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _say(x: float) -> str:
    """A figure in plain words: grouped by thin spaces, at most two decimals."""
    x = abs(x)
    if x >= 100 or float(x).is_integer():
        return f"{round(x):,}".replace(",", " ")
    return f"{x:,.2f}".replace(",", " ").rstrip("0").rstrip(".")


def _f(share: float) -> float:
    """A share (change / size) on a scale of 0 (one part in 10 000 or less) to 1 (as large as the figure itself or more)."""
    if share <= 0:
        return 0.0
    return max(0.0, min(1.0, (math.log10(share) + 4) / 4))


def context(el, st: dict) -> dict:
    """What every doubt of one element is weighed against: the largest figure of each column, and each line's role (a total)."""
    fmt = numfmt.of(el.ref.slug, el.ref)
    scale: dict = {}
    for cells in st["rows"].values():
        for c, v in cells.items():
            x = _n(_HELD.sub("0", str(v or "")), fmt) if v else None
            if x is not None:
                scale[c] = max(scale.get(c, 0.0), abs(x))
    roles: dict = {}
    if st.get("kind") == "table":
        try:
            from . import structure
            roles = {r["id"]: r.get("role") for r in structure.faithful(st)["rows"]}
        except Exception:          # noqa: BLE001  (without roles nothing is a total: the weight stands on the figures)
            roles = {}
    return {"fmt": fmt, "scale": scale, "roles": roles}


def _alternatives(i: dict, now: str, fmt) -> list[str]:
    """The other values the doubt names for the cell: the value to use, the OCR's or another reading's figure, and the figures its
    own words name that the cell could read (viewer._named_values)."""
    d = i.get("detail") or {}
    out = [i.get("use"), d.get("token"), d.get("before"), d.get("after"), d.get("other"), d.get("candidate"), d.get("proposed")]
    try:
        from .viewer import _named_values
        out += _named_values(now, [i.get("reason"), i.get("decision")], fmt)
    except Exception:          # noqa: BLE001
        pass
    return [str(x) for x in out if x not in (None, "")]


def weigh(st: dict, i: dict, ctx: dict, restored: bool = False) -> dict:
    """{weight, why}: how much this open doubt (or a held cell, given as {row, col, use}) matters. An open question weighs at least
    FLOOR, so a restored cell (asked of nobody, 0) always comes after it."""
    if restored:
        return {"weight": RESTORED, "why": "restored: asked of nobody"}
    w = _weigh(st, i, ctx)
    return {**w, "weight": max(FLOOR, w["weight"])}


def _weigh(st: dict, i: dict, ctx: dict) -> dict:
    r, c = i.get("row"), i.get("col")
    fmt = ctx["fmt"]
    if not r:
        return {"weight": TABLE, "why": "a doubt on the whole table"}
    if r not in st["rows"]:
        return {"weight": LINE, "why": "a doubt on a line no longer in the table"}
    if not c:
        txt = str((i.get("detail") or {}).get("text") or "")
        nfig = len([t for t in re.findall(r"\d[\d.,]*", txt)])
        if i.get("found_by") == "check:unclaimed" and nfig:
            return {"weight": 0.6, "why": f"a printed line no cell holds: {nfig} figure{'s' if nfig != 1 else ''} may be missing from the table"}
        return {"weight": LINE, "why": "a doubt on a whole line"}
    now = str(i.get("_text") or (st["rows"].get(r) or {}).get(c) or "").strip()
    total = ctx["roles"].get(r) == "total"
    bump = lambda w: min(1.0, w + 0.1) if total else w
    tail = "; a total" if total else ""
    if now and _LETTERS.search(now) and _n(_HELD.sub("0", now), fmt) is None:
        held = [t for t in re.findall(r"[\d?][\d?.,]*[\d?]|\?", now) if "?" in t and re.search(r"\d", t)]
        if held:          # a line of words with a figure in it held (a footnote's '?.500 francs'): weighed as that figure
            return _weigh(st, {"row": r, "col": c, "_text": max(held, key=len)}, ctx)
        return {"weight": LABEL, "why": "words, not a figure: no figure changes"}
    if not now:
        return {"weight": UNSAID, "why": "an empty cell: what belongs there is not said"}
    if now.replace("?", "").strip(" .,$") == "":
        return {"weight": bump(UNREAD), "why": "the whole figure is unread" + tail}
    lo, hi = _n(_HELD.sub("0", now), fmt), _n(_HELD.sub("9", now), fmt)
    if lo is None or hi is None:
        return {"weight": LABEL, "why": "not a figure dig-a reads: no figure changes"}
    col_max = max(ctx["scale"].get(c, 0.0), abs(hi), 1.0)
    d = i.get("detail") or {}
    printed, summed = d.get("printed"), d.get("sum")
    gap = abs(printed - summed) if isinstance(printed, (int, float)) and isinstance(summed, (int, float)) else None
    if gap and gap > 0.5 * abs(printed):
        gap = None          # no misread figure: the relation dig-a tried counts a subtotal twice or lines that are not read
    if "?" in now:
        change = hi - lo
    else:
        digits = len(re.sub(r"\D", "", now))
        # another reading of this cell has about as many digits: a value of another size named for it (a total put as the value to
        # use of one of its lines) is no reading of this print
        alts = [x for a in _alternatives(i, now, fmt) if abs(len(re.sub(r"\D", "", a)) - digits) <= 1
                for x in (_n(a, fmt),) if x is not None]
        change = max((abs(x - lo) for x in alts), default=0.0)
    if gap and gap > change:          # a sum that is off: what is in doubt is the gap, somewhere in the sum
        base = max(abs(printed), 1.0)
        w = bump(0.5 * _f(gap / base) + 0.5 * _f(gap / col_max))
        pct = 100 * gap / base
        return {"weight": round(w, 2), "why": f"a sum off by {_say(gap)} of {_say(printed)} ({pct:.2g}%)" + tail}
    if change <= 0:
        return {"weight": bump(UNSAID), "why": "no other reading is named for it: how far it could be off is not said" + tail}
    of = max(abs(hi), abs(lo), 1.0)
    w = bump(0.5 * _f(change / of) + 0.5 * _f(change / col_max))
    why = f"could change the value by up to {_say(change)} of {_say(of)}"
    if col_max > of * 10:
        why += f" (its column reaches {_say(col_max)})"
    return {"weight": round(w, 2), "why": why + tail}
