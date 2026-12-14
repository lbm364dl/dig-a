"""Repeat marks: a cell that prints "the same as above" (R94).

Old tables print a mark instead of repeating a value down a column: `»`, `"`, `„`, `do.`, `id.`, `idem`, `ditto`. The cell is kept
as printed (the mark is what the page shows: docs/faithful.md); what it stands for is known beside it, so that a reader of the
table, an export for use and a check can work with the value:

    of(el, st) -> {(row, col): {"mark": "»", "from": "r007", "value": "Arrobas"}}

The value is that of the nearest cell above in the same column that is written out in full; blank cells between (a total line, a
heading) do not break the run. A value with a mark in it (`17 »` under `7 por %`) is read word for word against the value above
(`17 por %`, `part`). dig-a does not guess where it cannot know (`from` None): nothing stands above in this table (the first line
of a page that continues another); or the mark stands under a value that is itself written with a mark, which the print uses
both ways (`either` gives the two readings; the page's agent settles it from the row's arithmetic, `dig-a decide … --settled-by`).

dig-a's reading is a default, never the last word: whoever looks at the page says otherwise where the mark means something else
(inches, seconds, a sign of the table's own, an opening quote) or stands for another value than dig-a takes, for one cell, a column
or the whole table (`dig-a repeat`, the `repeat` event; state `repeat_says`). `dig-a repeat REF` lists every mark and how it is read.

Which marks: the well-known ones below, unless the book says otherwise in its source.json, `"repeat_marks": ["»", "do."]`
(its own list) or `"repeat_marks": []` (this book's `»` or `"` mean something else: none is resolved).
"""
from __future__ import annotations

import functools
import re
import unicodedata

from . import lib

DEFAULT_MARKS = ("»", "››", ">>", "\"", "”", "“", "″", "〃", "„", ",,", "''", "’’", "do.", "do", "d.o", "dº", "d°", "id.", "id", "idem", "ditto",
                 "dito", "dto.", "dto", "ibid.", "—\"—", "-\"-", "— » —", "- » -")


def _norm(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().casefold()


def marks_of(slug: str) -> tuple:
    """The repeat marks of a book: its own list (source.json `repeat_marks`), else the well-known ones."""
    own = (lib.source(slug) or {}).get("repeat_marks")
    return tuple(_norm(m) for m in own) if own is not None else tuple(_norm(m) for m in DEFAULT_MARKS)


_LEADERS = re.compile(r"[\s.]+$")


def _bare(t: str) -> str:
    t = _LEADERS.sub("", unicodedata.normalize("NFKD", t).replace("°", "o"))
    return " ".join("".join(ch for ch in t if not unicodedata.combining(ch)).split())


@functools.lru_cache(maxsize=64)
def _bares(marks: tuple) -> frozenset:
    return frozenset(b for b in map(_bare, marks) if b)


def _one(t: str, marks) -> bool:
    return t in marks or (_bare(t) or None) in _bares(tuple(marks))


def _holds_value(v, labels: bool = True) -> bool:
    from .structure import says_total
    t = _bare(_norm(v))
    return bool(t) and not all(says_total(w) or w == "grand" for w in t.split(" ")) and (labels or not says_total(t))


def is_mark(text, marks) -> str | None:
    """The mark a cell consists of ('»', or the same mark printed twice or more: '» »'), or None."""
    t = _norm(text)
    if not t:
        return None
    if _one(t, marks):
        return t
    parts = t.split(" ")
    return parts[0] if len(parts) > 1 and _one(parts[0], marks) and all(_bare(p) == _bare(parts[0]) for p in parts) else None


def _symbol(m: str) -> bool:
    return not any(ch.isalnum() for ch in m)


def _part(text, marks) -> list | None:
    """The words of a cell that is a value with a repeat mark in it ('17 »' under '7 por %'), or None. Only marks that are
    signs count inside a cell: a word such as `do` or `id` is a repeat mark when it is the whole cell, and a word like any other
    inside one ('Rio Grande do Sul')."""
    t = str(text or "")
    if "«" in t or ("“" in t and "”" in t) or ("„" in t and "“" in t):          # a quotation («  », “ ”, „ “), not a repeat
        return None
    toks = _norm(text).split(" ")
    if len(toks) < 2 or not any(_one(t, marks) and _symbol(t) for t in toks) or all(_one(t, marks) for t in toks):
        return None
    return str(text).split()


def _fill(words: list, above: str, marks) -> str | None:
    """A value with marks in it, read against the whole value above: each mark stands for the words above it. Word for word
    when both have as many; one mark may stand for several words ('17 »' under '7 por %': '17 por %'). None when the two do not
    line up."""
    A = above.split()
    at = [k for k, w in enumerate(words) if _one(_norm(w), marks) and _symbol(_norm(w))]
    if len(words) == len(A):
        return " ".join(A[k] if k in at else w for k, w in enumerate(words))
    if len(at) == 1 and len(A) > len(words):
        k = at[0]
        return " ".join(words[:k] + A[k:k + len(A) - len(words) + 1] + words[k + 1:])
    return None


def resolve(st: dict, marks, fmt=None) -> dict:
    """{(row, col): {mark, from, value}} for every cell of the state that is a repeat mark or has one in it (`part`).
    `from` and `value` are None where dig-a does not know: nothing above, a part that does not line up, or (`either`) a mark
    under a value that is itself written with a mark, which the print uses both ways."""
    out: dict = {}
    if not marks or st.get("kind") != "table":
        return out
    from . import numfmt
    from .checks import _recorded
    roles = _recorded(st)                # a note or a units line is not a value of the column
    said = st.get("repeat_says") or {}
    fc = figure_columns(st, marks, fmt)
    for c in [c["id"] for c in st.get("columns") or []]:
        whole = None                     # (row, value) of the nearest cell above written out in full
        part = None                      # the value of a cell with a mark in it, when that is the nearest cell above that says something
        for r, cells in st["rows"].items():
            v = cells.get(c)
            if roles.get(r) in ("note", "units", "head"):      # no value of the column (a head line: column heads)
                continue
            m = is_mark(v, marks)
            words = None if m else _part(v, marks)
            # what someone who looked at the print said comes before dig-a's reading: of this cell, else its column, else the table
            say = said.get((r, c)) or said.get((None, c)) or said.get((None, None))
            if say and say["says"] == "value" and (r, c) in said and _norm(v):
                out[(r, c)] = {"mark": m or _norm(v), "from": None, "value": str(say["value"]), "said": say.get("by"), "seen": say.get("seen")}
                part = None
            elif say and say["says"] == "not" and (m or words):
                whole, part = (r, str(v)), None          # it means what it prints: a value like any other
            elif m and part is not None:
                # Mappas: under '5 »' (5 por %) a bare » is the line above on some pages and the general rate on others
                out[(r, c)] = {"mark": m, "from": None, "value": None,
                               "either": [x for x in (part, whole[1] if whole else None) if x]}
            elif m and whole and not _symbol(m) and numfmt.is_figure(whole[1], fmt):
                out[(r, c)] = {"mark": m, "from": None, "value": None, "under": "figure"}
            elif m and not _symbol(m) and c in fc:
                out[(r, c)] = {"mark": m, "from": None, "value": None, "under": "figures"}
            elif m:
                out[(r, c)] = {"mark": m, "from": whole[0], "value": whole[1]} if whole else {"mark": m, "from": None, "value": None, "top": True}
            elif words:
                val = _fill(words, whole[1], marks) if whole else None
                mk = next(_norm(w) for w in words if _one(_norm(w), marks) and _symbol(_norm(w)))
                out[(r, c)] = {"mark": mk, "from": whole[0] if whole and val else None, "value": val, "part": True}
                part = None if val is not None and whole and _norm(val) == _norm(whole[1]) else (val or str(v))   # '7 »' under '7 por %' says the same again
            elif _holds_value(v, c == st["columns"][0]["id"]):
                whole, part = (r, str(v)), None
    return out


def figure_marks(slug: str) -> str:
    """What a bare mark means in a column of figures: "above" (the default: the value above) or "nothing" (source.json
    `"figure_marks": "nothing"`: this book prints `»` there for none / not there, and dig-a never fills it)."""
    v = (lib.source(slug) or {}).get("figure_marks")
    return v if v in ("above", "nothing") else "above"


def figure_columns(st: dict, marks, fmt=None) -> set:
    """The columns that hold figures: at least 3 cells that are not marks, at least half of them figures."""
    from . import numfmt
    out = set()
    for c in [c["id"] for c in st.get("columns") or []]:
        vals = [str(cells.get(c) or "").strip() for cells in st["rows"].values()]
        vals = [v for v in vals if v and not is_mark(v, marks)]
        if len(vals) >= 3 and sum(1 for v in vals if numfmt.is_figure(v, fmt)) >= 0.5 * len(vals):
            out.add(c)
    return out


def _goes_on_from(el, st: dict, upto: str):
    from . import across, items
    from .element import all_elements
    parts = across.before(el, st)
    if (items.part_of(el) or {}).get("continues_from"):
        hit = next((x for x in parts if x[2].startswith("declared")), None)
        if hit:
            return hit
    if not parts:
        return None
    rows = list(st["rows"])
    texts = [str(v) for r in rows[:rows.index(upto) + 1] for v in st["rows"][r].values() if v]
    for e in all_elements(el.ref.slug, pages={el.ref.page}):
        if e.ref.element.startswith(("head", "title")) and str(e.ref) != str(el.ref):
            texts += [str(v) for cells in (e.state().get("rows") or {}).values() for v in cells.values() if v]
    said = next((t for t in texts if across.CONT.search(t)), None)
    return (parts[0][0], parts[0][1], f"the print says it goes on ('{across.CONT.search(said).group(0).strip()}'): {parts[0][2]}") if said else None


def _last_of(e, s: dict, pos: int, depth: int):
    from .checks import _recorded
    cols = [c["id"] for c in s.get("columns") or []]
    if pos >= len(cols):
        return None
    c, roles, rp = cols[pos], _recorded(s), of(e, s, depth + 1)
    for r in reversed(list(s["rows"])):
        if roles.get(r) in ("note", "units", "head") or not _holds_value(s["rows"][r].get(c), pos == 0):
            continue
        x = rp.get((r, c))
        if x is None:
            return f"p{e.ref.page}/{e.ref.element}/{r}", str(s["rows"][r][c])
        if x["value"] is None or x.get("part") or x.get("nothing"):
            return None
        return x.get("far") or f"p{e.ref.page}/{e.ref.element}/{x['from'] or r}", str(x["value"])
    return None


def _carried(el, st: dict, rep: dict, fmt, depth: int) -> dict:
    from . import numfmt
    went = _goes_on_from(el, st, next(r for r in st["rows"] if any(x.get("top") for (rr, _), x in rep.items() if rr == r)))
    if not went:
        return rep
    e, s, how = went
    cols = [c["id"] for c in st["columns"]]
    got: dict = {}
    out = dict(rep)
    for (r, c), x in rep.items():
        if not x.get("top"):
            continue
        if c not in got:
            got[c] = _last_of(e, s, cols.index(c), depth)
        if got[c] is None:
            continue
        far, val = got[c]
        if not _symbol(x["mark"]) and numfmt.is_figure(val, fmt):
            out[(r, c)] = {"mark": x["mark"], "from": None, "value": None, "under": "figure"}
        else:
            out[(r, c)] = {"mark": x["mark"], "from": None, "value": val, "far": far, "how": how}
    return out


def of(el, st: dict | None = None, depth: int = 0) -> dict:
    st = el.state() if st is None else st
    from . import across, numfmt
    marks = marks_of(el.ref.slug)
    fmt = numfmt.of(el.ref.slug, el.ref)
    rep = resolve(st, marks, fmt)
    if depth < across.MAX_PARTS and any(x.get("top") for x in rep.values()):
        rep = _carried(el, st, rep, fmt, depth)
    if rep and figure_marks(el.ref.slug) == "nothing":
        fc = figure_columns(st, marks, fmt)
        # a whole mark in a column of figures is "nothing": no value, no source row, never the one above (a mark with a part of a value stays)
        rep = {k: ({"mark": x["mark"], "from": None, "value": None, "nothing": True} if k[1] in fc and not x.get("part") and not x.get("said") else x)
               for k, x in rep.items()}
    return rep


def with_values(st: dict, el) -> dict:
    """The state with every resolved repeat mark holding the value it stands for: what a tidy export or a check works with.
    `repeated` keeps {(row, col): {mark, from, value}}; a mark with nothing above stays as printed. The state is not changed."""
    rep = of(el, st)
    rows = st["rows"]
    if any(x["value"] is not None for x in rep.values()):
        rows = dict(rows)
        for (r, c), x in rep.items():
            if x["value"] is not None:
                rows[r] = {**rows[r], c: x["value"]}
    return {**st, "rows": rows, "repeated": rep}
