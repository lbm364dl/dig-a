"""Repeat marks: a cell that prints "the same as above" (R94).

Old tables print a mark instead of repeating a value down a column: `»`, `"`, `„`, `do.`, `id.`, `idem`, `ditto`. The cell is kept
as printed (the mark is what the page shows: docs/faithful.md); what it stands for is known beside it, so that a reader of the
table, an export for use and a check can work with the value:

    of(el, st) -> {(row, col): {"mark": "»", "from": "r007", "value": "Arrobas"}}

The value is that of the nearest cell above in the same column that holds something other than a repeat mark; blank cells between
(a total line, a heading) do not break the run. `from` is None when nothing stands above in this table (the first line of a page
that continues another): the value is then on the page before, and dig-a does not guess it.

Which marks: the well-known ones below, unless the book says otherwise in its source.json, `"repeat_marks": ["»", "do."]`
(its own list) or `"repeat_marks": []` (this book's `»` or `"` mean something else: none is resolved).
"""
from __future__ import annotations

import re

from . import lib

DEFAULT_MARKS = ("»", "››", ">>", "\"", "”", "“", "″", "〃", "„", ",,", "''", "’’", "do.", "do", "d.o", "dº", "d°", "id.", "id", "idem", "ditto",
                 "dito", "dto.", "dto", "ibid.", "—\"—", "-\"-", "— » —", "- » -")


def _norm(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().casefold()


def marks_of(slug: str) -> tuple:
    """The repeat marks of a book: its own list (source.json `repeat_marks`), else the well-known ones."""
    own = (lib.source(slug) or {}).get("repeat_marks")
    return tuple(_norm(m) for m in own) if own is not None else tuple(_norm(m) for m in DEFAULT_MARKS)


def is_mark(text, marks) -> str | None:
    """The mark a cell consists of ('»', or the same mark printed twice or more: '» »'), or None."""
    t = _norm(text)
    if not t:
        return None
    if t in marks:
        return t
    parts = t.split(" ")
    return parts[0] if len(parts) > 1 and parts[0] in marks and all(p == parts[0] for p in parts) else None


def resolve(st: dict, marks) -> dict:
    """{(row, col): {mark, from, value}} for every cell of the state that is a repeat mark."""
    out: dict = {}
    if not marks or st.get("kind") != "table":
        return out
    from .checks import _recorded
    roles = _recorded(st)                # a note or a units line is not a value of the column
    for c in [c["id"] for c in st.get("columns") or []]:
        last = None                      # (row, value) of the nearest cell above that says something itself
        for r, cells in st["rows"].items():
            v = cells.get(c)
            if roles.get(r) in ("note", "units"):
                continue
            m = is_mark(v, marks)
            if m:
                out[(r, c)] = {"mark": m, "from": last[0] if last else None, "value": last[1] if last else None}
            elif _norm(v):
                last = (r, str(v))
    return out


def of(el, st: dict | None = None) -> dict:
    st = el.state() if st is None else st
    return resolve(st, marks_of(el.ref.slug))


def with_values(st: dict, el) -> dict:
    """The state with every resolved repeat mark holding the value it stands for: what a tidy export or a check works with.
    `repeated` keeps {(row, col): {mark, from, value}}; a mark with nothing above stays as printed. The state is not changed."""
    rep = of(el, st)
    rows = st["rows"]
    if any(x["from"] for x in rep.values()):
        rows = dict(rows)
        for (r, c), x in rep.items():
            if x["from"]:
                rows[r] = {**rows[r], c: x["value"]}
    return {**st, "rows": rows, "repeated": rep}
