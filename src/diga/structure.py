"""The printed structure of a table, kept beside its flat grid: the faithful layer (docs/faithful.md).

The grid (rows x column ids) stays what checks, pins and exports read. Three things the print shows and a grid loses are
recorded on top of it, as printed, never resolved:

  header   the printed column head as cells with spans: each cell's text exactly as printed (units too: 'Quintaux
           métriques', 'mille fr.'), the leaf columns it stands over (first..last) and the header lines it fills (1 = top).
           The flat column ids are the leaves. A tree is derived from it (a cell's parent stands over it, on a line above).
  roles    what a row is: section (a heading over the table), item (an item heading), data, subtotal, total, carried (the
           amounts brought forward from the page or column before: 'Transporte', 'Report', 'Brought forward'; it adds into
           what follows and is never the total of lines of this page), note, units, head (a line of the body that prints
           column heads for the lines below it: a block's own periods 'HÉMISPHÈRE SUD | 1928-29/1932-33 | 1933-34' under a
           table headed '1928-1932 | 1933'; no data line: sums and exports leave it out, and the lines below it, down to the next
           head line or the table's end, take its texts as their column heads);
           and whether its label spans the full width. Recorded rows keep their role; others are inferred where needed.
  spans    one printed value across several columns (a figure centred across 'au brut' and 'au net', a merged cell):
           the columns it covers, its alignment where it matters, and the column of the grid that holds its value
           (the anchor). The value is held once, in the anchor; the other covered cells stay blank. It is not copied
           into each column and it is not a value of its anchor column: checks try it in each column it covers.

Syntax shared by `import --lines`, `show --lines` and `structure --apply`:

  ^1 COMMERCE GÉNÉRAL = cg_brut..cg_val      a header cell on header line 1 over the leaves cg_brut to cg_val
  ^1-3 TAUX moyen d'évaluation = taux        a cell filling header lines 1 to 3 over one leaf
  # A. Met een Inh. taal als voertaal        a heading across the table: role section, label full width
  #{item} 027. — BORATE DE MANGANÈSE O.      an item heading, label full width
  Russia | _ | _ | _                         a row with nothing in its cells and no role recorded (not a heading)
  {total} | Total | 88{span=2,centre} | 65   a row's role; a cell printed across 2 columns, centred
                                             (`{span=2,centre,@2}`: the grid holds its value in the 2nd column it covers)
  role r005 total [wide]  /  role r005 -     (structure files) record or clear a role
  span r007 cg_brut..cg_net [centre]         (structure files) record a span; `nospan r007 cg_brut` clears it
  Ireland | 7{down=2} | 3                    a figure printed once for this line and the next (a brace, or a figure set
  Scotland | _ | 4                           between two lines): a span DOWN rows; the lines below write _ in its cells
  span r007 total through r008               (structure files) the same; `span r007 a..b centre through r009` both ways
"""
from __future__ import annotations

import os
import re

from . import lib

ROLES = ("section", "item", "data", "subtotal", "total", "carried", "mean", "note", "units", "head")
NOT_DATA = ("note", "units", "head")       # roles of a line that holds no figure of the table: sums, figure checks and exports skip it
HEADING = ("section", "item")
ALIGN = {"centre": "centre", "center": "centre", "c": "centre", "left": "left", "l": "left", "right": "right", "r": "right"}

ROLE_PREFIX = re.compile(r"^\{\s*(?P<role>" + "|".join(ROLES) + r")(?P<wide>\s+wide)?\s*\}\s*")
_SPAN_OPT = r"(?:span\s*=?\s*\d+|down\s*=?\s*\d+|centre|center|left|right|c|l|r|@\d+|mark\s*=\s*[^,\s{}]+|nomark)"
SPAN_SUFFIX = re.compile(r"\{\s*(?P<opts>(?:span|down)\s*=?\s*\d+(?:\s*[,\s]\s*" + _SPAN_OPT + r")*)\s*\}$")


def span_suffix(token: str) -> dict | None:
    """A cell's span marker: '50{span=2,centre}', '50{span=2,centre,@2}', '7{down=3}' (printed once for this line and the 2
    below), '7{span=2,down=2}'. Returns {"start", "n" (columns), "down" (lines, this one included), "align", "at"} or None."""
    m = SPAN_SUFFIX.search(token)
    if not m:
        return None
    out = {"start": m.start(), "n": 1, "down": 1, "align": None, "at": 1}
    for t in re.split(r"\s*[,\s]\s*", m.group("opts").strip()):
        if not t:
            continue
        k = re.fullmatch(r"(span|down)\s*=?\s*(\d+)", t)
        if k:
            out["n" if k.group(1) == "span" else "down"] = int(k.group(2))
        elif t.startswith("@"):
            out["at"] = int(t[1:])
        elif t == "nomark":
            out["marks"] = []
        elif t.startswith("mark"):
            out.setdefault("marks", []).append(parse_mark(t.split("=", 1)[1]))
        else:
            out["align"] = ALIGN.get(t.lower())
    return out


GATHER_PREFIX = re.compile(r"^(?P<label>[^{}]*?)\s*\{\s*gather\s*=?\s*(?P<n>\d+)(?P<opts>(?:\s*,\s*(?:mark\s*=\s*[^,\s{}]+|nomark|margin|each))*)\s*\}\s*(?P<rest>.*)$")


def gather_prefixes(token: str) -> tuple[list[dict], str]:
    out = []
    while True:
        m = GATHER_PREFIX.match(token)
        if not m:
            return out, token
        g = {"label": m.group("label").strip() or None, "n": int(m.group("n")), "marks": None, "place": "in"}
        for t in [x.strip() for x in m.group("opts").split(",") if x.strip()]:
            if t == "nomark":
                g["marks"] = []
            elif t in ("margin", "each"):
                g["place"] = t
            else:
                g["marks"] = (g["marks"] or []) + [parse_mark(t.split("=", 1)[1])]
        out.append(g)
        token = m.group("rest")


def format_gather_prefix(g: dict, n: int) -> str:
    opts = [f"gather={n}"]
    if g.get("marks") == []:
        opts.append("nomark")
    opts += [f"mark={format_mark(m)}" for m in g.get("marks") or [] if m.get("col") and m.get("opens")]
    lab = g.get("label") or {}
    if lab.get("place") in ("margin", "each"):
        opts.append(lab["place"])
    return ((lab.get("text") or "") + " {" + ",".join(opts) + "} ").lstrip()


def format_span_suffix(sp: dict) -> str:
    """The marker show --lines writes after a spanned value (the inverse of span_suffix)."""
    parts = []
    if len(sp["cols"]) > 1:
        parts.append(f"span={len(sp['cols'])}")
    if sp.get("down"):
        parts.append(f"down={len(sp['down']) + 1}")
    if sp.get("align"):
        parts.append(sp["align"])
    at = sp["cols"].index(sp["anchor"]) + 1
    if at > 1:
        parts.append(f"@{at}")
    if sp.get("marks") == []:
        parts.append("nomark")
    parts += [f"mark={format_mark(m)}" for m in sp.get("marks") or [] if m.get("col") and m.get("opens")]
    return "{" + ",".join(parts) + "}"
HEADER_LINE = re.compile(r"^\^(?P<top>\d+)(?:-(?P<bottom>\d+))?\s+(?P<rest>.*)$")
_TOTAL_WORDS = r"grand\s+totals?|totals?|totales|totalen|totali|totale|totaal|totaux|tot\.|somme|summa|summe|soma|sumas?|insgesamt|gesamt|zusammen|ensemble"
_TOTAL_SIGNS = r"合计|总计|共计|合計|総計"
_TOTAL_FIRST = re.compile(rf"\W*(?:(?:{_TOTAL_WORDS}|tot)(?!\w)|{_TOTAL_SIGNS})", re.I)
_TOTAL_ANYWHERE = re.compile(rf"(?<!\w)(?:{_TOTAL_WORDS})(?!\w)|{_TOTAL_SIGNS}", re.I)
# a cell that is nothing but a total word (marks and keys aside): 'Total', 'Totale', 'Total 1)', 'Total[^2^]'
_BARE_TOTAL = re.compile(rf"\W*(?:{_TOTAL_WORDS})\W*(?:\[?\^?[\d*†‡§a-z]{{1,2}}\^?\]?\)?\W*)?", re.I)


def says_total(text: str, anywhere: bool = False) -> bool:
    t = str(text or "").replace("_", " ")
    return bool(_TOTAL_ANYWHERE.search(t) if anywhere else _TOTAL_FIRST.match(t))


# ---- columns -------------------------------------------------------------------------------------------------------

def resolve_column(token: str, columns: list[dict]) -> str | None:
    """A column named in a structure line: its id; else its printed name (any case); else cNN (the NNth column, label c01)."""
    ids = [c["id"] for c in columns]
    if token in ids:
        return token
    low = [str(c.get("name") or "").strip().lower() for c in columns]
    if token.strip().lower() in low:
        return ids[low.index(token.strip().lower())]
    m = re.fullmatch(r"c(\d+)", token)
    if m and f"c{int(m.group(1)):02d}" in ids:
        return f"c{int(m.group(1)):02d}"
    if m and 1 <= int(m.group(1)) <= len(ids):
        return ids[int(m.group(1)) - 1]
    from . import argforms
    got = argforms.column_exact(token, columns)
    return got[0] if len(got) == 1 else None


def col_range(columns: list[dict], spec: str) -> list[str]:
    """'a..b' or 'a' -> the column ids from a to b in table order. Refuses a name it cannot find or a range that runs back."""
    ids = [c["id"] for c in columns]
    a, _, b = spec.strip().partition("..")
    ca, cb = resolve_column(a.strip(), columns), resolve_column((b or a).strip(), columns)
    if ca is None or cb is None:
        from . import argforms
        argforms.column((a if ca is None else b).strip(), columns)
    i, j = ids.index(ca), ids.index(cb)
    if j < i:
        raise lib.DigaError(f"'{spec}' runs backwards: name the left column first")
    return ids[i:j + 1]


def span_text(cols: list[str]) -> str:
    return cols[0] if len(cols) == 1 else f"{cols[0]}..{cols[-1]}"


# ---- header --------------------------------------------------------------------------------------------------------

def parse_header_line(line: str, columns: list[dict]) -> dict:
    """'^1 COMMERCE GÉNÉRAL = cg_brut..cg_val' -> {"text", "cols": [first..last], "levels": [top, bottom]}."""
    m = HEADER_LINE.match(line.strip())
    if not m:
        raise lib.DigaError(f"a header line is '^N text = first..last' (or '^N-M …' for a cell over several header lines): '{line.strip()[:60]}'")
    text, sep, spec = m.group("rest").rpartition("=")
    if not sep or not spec.strip():
        raise lib.DigaError(f"a header line needs '= column' or '= first..last' at its end: '{line.strip()[:60]}'")
    top = int(m.group("top"))
    bottom = int(m.group("bottom") or top)
    if top < 1 or bottom < top:
        raise lib.DigaError(f"header lines count from 1 at the top, the first not below the second: '{line.strip()[:60]}'")
    return {"text": text.strip(), "cols": col_range(columns, spec), "levels": [top, bottom]}


def format_header_line(cell: dict) -> str:
    lv = cell["levels"]
    return f"^{lv[0]}{'' if lv[1] == lv[0] else '-' + str(lv[1])} {cell['text']} = {span_text(cell['cols'])}"


def check_header(cells: list[dict], columns: list[dict]) -> list[str]:
    """What is wrong with a header: a column it names that the table lacks, a range out of order, two cells on one spot."""
    ids = [c["id"] for c in columns]
    out, taken = [], {}
    for c in cells:
        missing = [x for x in c["cols"] if x not in ids]
        if missing:
            out.append(f"'{c['text']}' stands over {', '.join(missing)}, which the table has no longer")
            continue
        idx = [ids.index(x) for x in c["cols"]]
        if idx != list(range(idx[0], idx[0] + len(idx))):
            out.append(f"'{c['text']}' stands over columns that are not side by side in the table")
        for lv in range(c["levels"][0], c["levels"][1] + 1):
            for x in c["cols"]:
                if (lv, x) in taken:
                    out.append(f"'{c['text']}' and '{taken[(lv, x)]}' both fill header line {lv} over {x}")
                taken[(lv, x)] = c["text"]
    return out


def header_depth(cells: list[dict]) -> int:
    return max((c["levels"][1] for c in cells), default=0)


def tree(cells: list[dict], columns: list[dict]) -> list[dict]:
    """The header as a tree: each node {text, cols, levels, children}; a cell's parent is the nearest cell on a line above
    that stands over all its columns."""
    ids = [c["id"] for c in columns]
    pos = lambda c: ids.index(c["cols"][0]) if c["cols"][0] in ids else 10 ** 6
    nodes = [{"text": c["text"], "cols": list(c["cols"]), "levels": list(c["levels"]), "children": []}
             for c in sorted(cells, key=lambda c: (c["levels"][0], pos(c)))]
    roots = []
    for n in nodes:
        parents = [p for p in nodes if p["levels"][1] < n["levels"][0] and set(n["cols"]) <= set(p["cols"])]
        if parents:
            max(parents, key=lambda p: p["levels"][1])["children"].append(n)
        else:
            roots.append(n)
    return roots


def _head_words(text: str) -> list[str]:
    import unicodedata
    t = unicodedata.normalize("NFKD", text or "").lower()
    return [w for w in re.findall(r"[a-z0-9]+", "".join(ch for ch in t if not unicodedata.combining(ch))) if len(w) >= 2]


def head_agrees(donor: list[dict], printed: list[dict]) -> dict:
    """Does a recorded head (of a table with the same column ids) match the head printed over this table? `printed`: the cells read from
    the words above the first row (pin.read_head). Words: the share of the donor's words the printed head spells (letters folded, a
    word of 2+ letters, fuzzy at one letter in 5). Geometry: the share of the donor's cells that a printed cell over overlapping columns
    spells for half its words. Same column ids are not the same head (Mulhall p62: a neighbour's head gave 1 of 17 cells right).
    Returns {ok, words, cells, why}."""
    import difflib
    pw = [w for c in printed for w in _head_words(c["text"])]
    if len(pw) < 4:
        # nothing to judge it by: the head over this table could not be read (a half page under one head, a head cut off): offered
        return {"ok": True, "words": 0.0, "cells": 0.0, "unseen": {}, "why": "no printed head could be read over this table to compare it with"}

    def has(w, pool):
        return w in pool or any(len(w) >= 4 and difflib.SequenceMatcher(None, w, p).ratio() >= 0.8 for p in pool)
    dw = [w for c in donor for w in _head_words(c["text"])]
    if not dw:
        return {"ok": False, "words": 0.0, "cells": 0.0, "unseen": {}, "why": "the recorded head holds no words"}
    words = sum(has(w, set(pw)) for w in dw) / len(dw)
    hit = n = 0
    unseen = {}             # donor cell index -> what the page prints over its columns
    for i, c in enumerate(donor):
        ws = _head_words(c["text"])
        if not ws:
            continue
        n += 1
        over = [p for p in printed if set(p["cols"]) & set(c["cols"])]
        pool = {w for p in over for w in _head_words(p["text"])}
        if sum(has(w, pool) for w in ws) / len(ws) >= 0.5:
            hit += 1
        else:
            unseen[i] = " | ".join(p["text"] for p in over)
    cells = hit / n if n else 0.0
    # measured on 240 tables with a recorded head and a donor (Mulhall, Indisch, French): a right donor's words are found 35-100% in the
    # head read from the print (the reading is weak on staggered and bilingual heads), so only a clear mismatch is refused
    ok = words >= 0.4 or cells >= 0.5
    return {"ok": ok, "words": round(words, 2), "cells": round(cells, 2), "unseen": unseen,
            "why": f"{words:.0%} of its words and {cells:.0%} of its cells match the words printed above the first row"}


def leaf_paths(cells: list[dict], columns: list[dict]) -> dict[str, list[str]]:
    """Each leaf column's printed head, top to bottom: {'cg_brut': ['COMMERCE GÉNÉRAL', 'QUANTITÉS importées', 'au brut', 'Quintaux métriques']}."""
    out = {}
    for c in columns:
        over = sorted((h for h in cells if c["id"] in h["cols"]), key=lambda h: h["levels"][0])
        out[c["id"]] = [h["text"] for h in over]
    return out


# ---- roles ---------------------------------------------------------------------------------------------------------

_DERIVED: dict = {}
_DERIVED_FROM = ("rows", "columns", "roles", "spans", "gathers", "holds", "wraps", "indents", "reaches", "applies", "pin_at")


def _kept(name: str, st: dict, compute):
    import pickle
    try:
        said = repr([st.get(k) for k in _DERIVED_FROM])
    except Exception:
        return compute(st)
    hit = _DERIVED.get((name, id(st)))
    if hit is not None and hit[0] is st and hit[1] == said:
        return pickle.loads(hit[2])
    got = compute(st)
    try:
        blob = pickle.dumps(got, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:
        return got
    if len(_DERIVED) > 512:
        _DERIVED.clear()
    _DERIVED[(name, id(st))] = (st, said, blob)
    return got


_TEXT_COLUMNS: dict = {}


def text_columns(st: dict) -> list[str]:
    """The label column and any column that mostly holds words (French 'pays' beside 'taux', Indisch 'sex')."""
    cols = tuple(c["id"] for c in st["columns"])
    try:
        key = (cols, tuple(tuple(r.get(c) for c in cols) for r in st["rows"].values()))
        got = _TEXT_COLUMNS.get(key)
    except (TypeError, AttributeError):
        return _text_columns(st)
    if got is None:
        got = _TEXT_COLUMNS[key] = _text_columns(st)
        if len(_TEXT_COLUMNS) > 4000:
            _TEXT_COLUMNS.clear()
            _TEXT_COLUMNS[key] = got
    return list(got)


def _text_columns(st: dict) -> list[str]:
    from .checks import number
    cols = [c["id"] for c in st["columns"]]
    out = cols[:1]
    for c in cols[1:]:
        vals = [(r.get(c) or "").strip() for r in st["rows"].values()]
        vals = [v for v in vals if v and v.strip(" -–—_.…") != ""]
        if vals and sum(number(v) is None and not re.search(r"\d", v) for v in vals) * 2 > len(vals):
            out.append(c)
    return out


def covered(st: dict) -> dict[tuple, dict]:
    """{(row, col): span} for every cell a span covers, the anchor included."""
    out = {}
    for rid, spans in st.get("spans", {}).items():
        for s in spans:
            for r in [rid] + list(s.get("down") or []):
                for c in s["cols"]:
                    out[(r, c)] = s
    return out


MARK_KINDS = ("brace", "bracket", "rule")
OPENS = ("right", "left")
PLACES = ("in", "each", "margin")


def check_mark(m, ids: list[str]) -> dict:
    if isinstance(m, str):
        m = parse_mark(m)
    if m.get("kind") not in MARK_KINDS:
        raise lib.DigaError(f"a mark is one of {', '.join(MARK_KINDS)} (or none where nothing is printed), not '{m.get('kind')}'")
    if m.get("opens") not in OPENS:
        raise lib.DigaError(f"the side the {m['kind']} opens to, toward the lines it encloses: right ('{{') or left ('}}'), not '{m.get('opens')}'")
    if m.get("col") not in ids:
        raise lib.DigaError(f"the column the {m['kind']} stands in (one of {', '.join(ids)}), not '{m.get('col')}'")
    return {"kind": m["kind"], "col": m["col"], "opens": m["opens"]}


def parse_mark(text: str) -> dict:
    parts = [x.strip() for x in str(text).split(":")]
    if len(parts) != 3:
        raise lib.DigaError(f"a mark is KIND:COLUMN:SIDE ('brace:pays:right': a brace standing in the pays column, opening right to "
                             f"the lines it encloses), not '{text}'")
    return {"kind": parts[0].lower(), "col": parts[1], "opens": parts[2].lower()}


def parse_marks(texts, ids: list[str]) -> list | None:
    if not texts:
        return None
    if [str(t).strip().lower() for t in texts] == ["none"]:
        return []
    if any(str(t).strip().lower() == "none" for t in texts):
        raise lib.DigaError("'none' says no mark is printed: it stands alone, never beside a mark")
    return [check_mark(t, ids) for t in texts]


def format_mark(m: dict) -> str:
    return f"{m['kind']}:{m.get('col') or '?'}:{m.get('opens') or '?'}"


def gathers(st: dict) -> list[dict]:
    return _kept('gathers', st, _gathers)


def _gathers(st: dict) -> list[dict]:
    order = {r: i for i, r in enumerate(st["rows"])}
    ids = [c["id"] for c in st["columns"]]
    out: dict = {}

    def get(rows):
        key = (rows[0], rows[-1])
        if key not in out:
            out[key] = {"id": f"{rows[0]}..{rows[-1]}", "row": rows[0], "rows": rows, "points": [], "marks": None}
        return out[key]
    for rid, ss in st.get("spans", {}).items():
        if rid not in order:
            continue
        for s in ss:
            rows = [rid] + [r for r in s.get("down") or [] if r in order]
            if len(rows) < 2:
                continue
            get(rows)["points"].append({"kind": "cell", "col": s["anchor"], "cols": list(s["cols"]), "row": rid,
                                        "value": st["rows"][rid].get(s["anchor"], ""), **({"align": s["align"]} if s.get("align") else {})})
    for h in holds(st):
        get(h["rows"])["points"].append({"kind": "cell", "col": h["col"], "cols": [h["col"]], "row": h["row"], "value": h["value"],
                                         "held": True, **({"of": h["of"]} if h.get("of") else {})})
    for v in (st.get("gathers") or {}).values():
        rows = [r for r in v["rows"] if r in order]
        if len(rows) < 2:
            continue
        g = get(rows)
        if v.get("label"):
            g["points"].append({"kind": "label", **v["label"]})
        if v.get("marks") is not None:
            g["marks"] = (g["marks"] or []) + [dict(m) for m in v["marks"]]
        g.update({k: v[k] for k in ("by", "seen", "n") if v.get(k) is not None})
    res = sorted(out.values(), key=lambda g: (order[g["row"]], -len(g["rows"])))
    pos = lambda c: ids.index(c) if c in ids else -1
    for g in res:
        g["points"].sort(key=lambda p: pos(p["col"]))
        rs = set(g["rows"])
        outer = [h for h in res if h is not g and rs <= set(h["rows"])]
        g["in"] = min(outer, key=lambda h: len(h["rows"]))["id"] if outer else None
    by_id = {g["id"]: g for g in res}
    for g in res:
        for p in g["points"]:
            lv, up = 0, g["in"]
            while up:
                if any(q["col"] == p["col"] for q in by_id[up]["points"]):
                    lv += 1
                up = by_id[up]["in"]
            p["level"] = lv
        for m in g["marks"] or []:
            if m.get("col") is None or m.get("opens") not in OPENS:
                continue
            right = m["opens"] == "right"
            side = [p for p in g["points"] if (pos(p["col"]) <= pos(m["col"]) if right else pos(p["col"]) >= pos(m["col"]))]
            if side:
                p = side[-1] if right else side[0]
                now = "after" if right else "before"
                p["brace"] = now if p.get("brace") in (None, now) else "both"
        g["printed"] = None if g["marks"] is None else ("none" if not g["marks"] else ",".join(sorted({m["kind"] for m in g["marks"]})))
    said = st.get("applies") or {}
    for g in res:
        a = said.get(g["id"])
        rows = [r for r in (a or {}).get("rows") or [] if r in order]
        if a and set(g["rows"]) <= set(rows):
            g.update(applies=rows, applies_how="recorded", **{f"applies_{k}": a[k] for k in ("by", "seen", "n", "rule") if a.get(k) is not None})
        else:
            g.update(applies=list(g["rows"]), applies_how="printed")
    return res


def holds(st: dict) -> list[dict]:
    """The figures printed once for several lines and kept in the cell they are stored in (`dig-a brace … --figure`): a mean set at a
    brace's point between two lines, one mean for three goods, a decade mean braced over several blocks. Each: row and col (where it is
    stored, the line it stands level with or the one above where it stands between two), value, rows (the lines it is printed for, its
    own among them), of (the lines it is taken over, where the print says they are not those: the TOTAUX lines of three goods; None:
    the rows), terms (of, else the rows that carry figures). A hold whose cell was emptied since (its figure moved) holds nothing."""
    return _kept('holds', st, _holds)


def _holds(st: dict) -> list[dict]:
    order = {r: i for i, r in enumerate(st["rows"])}
    out = []
    for h in (st.get("holds") or {}).values():
        rows = [r for r in h["rows"] if r in order]
        if h["row"] not in order or len(rows) < 2:
            continue
        value = str(st["rows"][h["row"]].get(h["col"]) or "")
        if not value.strip():
            continue
        of = [r for r in h.get("of") or [] if r in order] or None
        terms = of or [r for r in figure_rows(st, rows) if r != h["row"] or _carries_more(st, r, h["col"])]
        out.append({"row": h["row"], "col": h["col"], "value": value, "rows": rows, "of": of, "terms": terms or rows,
                    **{k: h[k] for k in ("n", "by", "seen") if h.get(k) is not None}})
    return sorted(out, key=lambda h: (order[h["row"]], h["col"]))


def _carries_more(st: dict, rid: str, col: str) -> bool:
    texts = set(text_columns(st))
    return any(str(v or "").strip() not in ("", "_") for c, v in st["rows"][rid].items() if c not in texts and c != col)


def held_for(st: dict, got: list[dict] | None = None) -> dict[tuple, dict]:
    """{(row, col): the hold} for every line a held figure is printed for, its own line among them: what a sum or a mean check reads
    at that line in that column is no figure of the line's own but the one figure printed once for those lines together (the hold's
    value, stored at hold['row']), taken over hold['terms']. A check of one line's own figures leaves these cells out; a check of
    the lines together reads the hold once. Where two figures are held for the same lines in one column (a Quantités and a Valeurs
    mean), a line's cell gives the first; structure.holds lists them all."""
    out = {}
    got = holds(st) if got is None else got
    for h in got:
        for r in h["rows"]:
            out.setdefault((r, h["col"]), h)
    for h in got:                       # a stored cell names its own figure (two means for the same lines: Quantités, then Valeurs)
        out[(h["row"], h["col"])] = h
    return out


def lone_figures(st: dict, got: list[dict] | None = None) -> list[dict]:
    """Figures that look printed once for several lines and are stored on one of them, not held: in the lines of a recorded gather
    with no label at its point (a brace over a good's countries), two or more of which carry figures in other columns, a column of
    figures in which exactly one of those lines holds a figure and the others are blank (no dash). A place to look, never a record:
    the print says which lines the figure stands beside, and which it is taken over. [{row, col, value, rows (the gather's lines)}]
    A gather with a label at its point (a total's label beside its Quantités and Valeurs lines) is left out: there the one filled cell
    of a column is the line's own figure (the Valeurs line's mean), not one printed for both."""
    got = gathers(st) if got is None else got
    texts = set(text_columns(st))
    cols = [c["id"] for c in st["columns"] if c["id"] not in texts]
    held = held_for(st)
    blank = lambda r, c: str(st["rows"][r].get(c) or "").strip() in ("", "_")
    out, seen = [], set()
    for g in got:
        if any(p["kind"] == "label" for p in g["points"]):
            continue
        lines = figure_rows(st, g["rows"])
        if len(lines) < 2:
            continue
        for c in cols:
            filled = [r for r in lines if not blank(r, c)]
            if len(filled) != 1 or (filled[0], c) in held or (filled[0], c) in seen:
                continue
            if sum(1 for r in lines if any(not blank(r, k) for k in cols if k != c)) < 2:
                continue
            seen.add((filled[0], c))
            out.append({"row": filled[0], "col": c, "value": str(st["rows"][filled[0]][c]), "rows": list(g["rows"])})
    return out


def figure_lines(st: dict) -> dict[tuple, list[str]]:
    """{(row, col): the lines} of each figure printed once for several lines: a span down rows (held on its first line) and a held
    figure (held where it is stored). Its box may stand anywhere beside those lines, usually halfway down them."""
    out = {}
    for rid, ss in (st.get("spans") or {}).items():
        for sp in ss:
            if sp.get("down") and rid in st["rows"]:
                out[(rid, sp["anchor"])] = [rid] + [r for r in sp["down"] if r in st["rows"]]
    for h in holds(st):
        out[(h["row"], h["col"])] = list(h["rows"])
    return out


def gathered(st: dict, got: list[dict] | None = None) -> dict[str, list[str]]:
    got = gathers(st) if got is None else got
    out: dict = {}
    for g in sorted(got, key=lambda g: len(g["rows"])):
        for r in g["rows"]:
            out.setdefault(r, []).append(g["id"])
    return out


def word_points(st: dict, g: dict, texts=None) -> list[dict]:
    texts = set(text_columns(st)) if texts is None else texts
    ids = [c["id"] for c in st["columns"]]
    at = [i for i, c in enumerate(ids) if c not in texts]
    stub = {c for i, c in enumerate(ids) if c in texts and (not at or i < at[0] or i > at[-1])}
    return [p for p in g["points"] if (p["kind"] == "label" and p.get("place") != "each")
            or (p["kind"] == "cell" and not p.get("held") and p["col"] in stub and str(p.get("value") or "").strip())]


def group_of(st: dict, gid: str, got: list[dict] | None = None) -> dict:
    got = gathers(st) if got is None else got
    g = next((x for x in got if x["id"] == gid), None)
    if g is None:
        raise lib.DigaError(f"no lines are gathered as {gid}: a group is named by the lines its label is printed beside, rFIRST..rLAST "
                             "(dig-a applies REF lists them)")
    if not word_points(st, g):
        raise lib.DigaError(f"{gid} holds no label: only figures stand at its point, held for their own lines (dig-a brace --figure)")
    return g


def applies_problem(st: dict, gid: str, rows: list[str], fmt=None) -> str | None:
    got = gathers(st)
    g = group_of(st, gid, got)
    may = {x["gather"]: ([x["applies"]] if x["how"] == "recorded" else
                         [x["proposed"][:k] for k in range(len(x["proposed"]), len(x["printed"]) - 1, -1)]) for x in groups(st, fmt)}
    return _problem(st, g, rows, _labelled(st, got), may)


def _labelled(st: dict, got: list[dict]) -> list[tuple[dict, list[dict]]]:
    texts = set(text_columns(st))
    return [(g, pts) for g in got if (pts := word_points(st, g, texts))]


def _problem(st: dict, g: dict, rows: list[str], labs: list, may: dict) -> str | None:
    order = list(st["rows"])
    if rows[:len(g["rows"])] != g["rows"]:
        return f"the lines a label applies to begin with the lines it is printed beside ({g['rows'][0]}..{g['rows'][-1]})"
    i = order.index(rows[0])
    if order[i:i + len(rows)] != rows:
        return "the lines a label applies to run on, one after the other"
    mine = next(pts for h, pts in labs if h is g)
    lv = min(p["level"] for p in mine)
    cols = {p["col"] for p in mine}
    rs = set(rows)
    for h, pts in labs:
        if h is g:
            continue
        ways = may.get(h["id"]) or [h["applies"]]
        theirs = [q for q in pts if q["col"] in cols]
        if theirs and set(g["rows"]) < set(ways[0]) and not rs <= set(ways[0]):
            far = [r for r in rows if r not in ways[0]]
            return (f"{', '.join(far)} {'lie' if len(far) > 1 else 'lies'} outside {h['id']}, the lines of the label it stands inside "
                    f"({ways[0][0]}..{ways[0][-1]})")
        if h["rows"][0] in rs and h["rows"][0] not in g["rows"] and any(q["level"] <= lv for q in theirs):
            return f"{h['rows'][0]} begins '{theirs[0].get('text') or theirs[0].get('value')}', a label of its own at the same level"
        if all(set(w) & rs and not set(w) <= rs and not rs <= set(w) for w in ways):
            w = ways[0]
            said = ("is recorded to apply to" if h["applies_how"] == "recorded" else
                    "is printed beside" if len(ways) == 1 else f"is printed beside {h['id']} and proposed for")
            return f"the lines would cut through {h['id']} '{pts[0].get('text') or pts[0].get('value')}', which {said} {w[0]}..{w[-1]}"
    return None


def _closes(st: dict, rid: str, terms: list[str], cols: list[str], fmt=None) -> int:
    from .checks import number
    sums = []
    for c in cols:
        got = [x for x in (number(str(st["rows"][r].get(c) or ""), fmt) for r in terms) if x is not None]
        if len(got) >= 2:
            sums.append(sum(got))
    vals = [number(str(st["rows"][rid].get(c) or ""), fmt) for c in cols]
    return sum(1 for v in vals if v and any(abs(s - v) < 0.5 for s in sums))


def _said_in(st: dict, r: str, cols: list, cov: dict) -> str | None:
    for c in cols:
        if not c:
            continue
        v = str(st["rows"][r].get(c) or "").strip()
        if v:
            return f"{r}, which prints '{v}' in {c}"
        if (r, c) in cov:
            return f"{r}, under another label held in {c}"
    return None


def _walk(st: dict, g: dict, pts: list, labs: list, reach: dict, ctx: dict, fmt=None) -> tuple[list[str], str]:
    texts, ids, figs, rl, cov, order, held_at = (ctx[k] for k in ("texts", "ids", "figs", "rl", "cov", "order", "held_at"))
    cols = [c for c in [None] + ids if c in {p["col"] for p in pts}]
    lv = min(p["level"] for p in pts)
    outer = [h for h, hp in labs if h is not g and set(g["rows"]) < set(reach[h["id"]])
             and any(q["col"] in cols and q["level"] < lv for q in hp)] if reach else []
    inner = min(outer, key=lambda h: len(reach[h["id"]])) if outer else None
    end = order.index(reach[inner["id"]][-1]) if inner else len(order) - 1
    start = order.index(reach[inner["id"]][0]) if inner else 0
    own = [r for r in figure_rows(st, g["rows"]) if rl[r]["role"] not in TOTALISH + NOT_DATA]
    mine_cols = {c for r in own for c in figs if str(st["rows"][r].get(c) or "").strip() not in ("", "_") and (r, c) not in held_at}
    ext, stop = [], "the end of " + (f"{inner['id']}, the lines of the label it stands inside" if inner else "the table")
    for r in order[order.index(g["rows"][-1]) + 1:end + 1]:
        role = rl[r]["role"]
        if role in NOT_DATA or role in HEADING or rl[r]["wide"]:
            stop = f"{r}, a {role} line" + (" across the table" if rl[r]["wide"] else "")
            break
        said = _said_in(st, r, cols, cov)
        if said:
            stop = said
            break
        begins = next((hp for h, hp in labs if h["rows"][0] == r and h is not g
                       and any(q["col"] in cols and q["level"] <= lv for q in hp)), None)
        if begins:
            q = next(q for q in begins if q["col"] in cols)
            stop = f"{r}, where '{q.get('text') or q.get('value')}' begins"
            break
        wider = [x for x in order[start:order.index(r)] if x not in g["rows"] and rl[x]["role"] not in TOTALISH + NOT_DATA]
        if own and wider and role in TOTALISH:
            mine, more = _closes(st, r, own, figs, fmt), _closes(st, r, own + wider, figs, fmt)
            if more >= 2 and more > mine:
                stop = f"{r}, whose figures are the sum of lines beyond the group in {more} columns (a total of more than it)"
                break
        under = [rl[x]["role"] for x in ext if rl[x]["role"] in RANK]
        if role in RANK and under and RANK[role] > max(RANK[x] for x in under):
            stop = f"{r}, a {role} line after the {under[-1]} line the group already has (a total of more than it)"
            break
        filled = [c for c in figs if str(st["rows"][r].get(c) or "").strip() not in ("", "_")]
        if own and filled and role not in TOTALISH and not set(filled) & mine_cols and not _closes(st, r, own, figs, fmt):
            stop = f"{r}, whose figures stand only in columns where the group's own lines hold none ({', '.join(filled[:3])})"
            break
        if role not in TOTALISH and not any(str(st["rows"][r].get(c) or "").strip() for c in texts):
            stop = f"{r}, which prints no label of its own and is no total"
            break
        ext.append(r)
    return ext, stop


def _fit(st: dict, g: dict, rows: list[str], stop: str, labs: list, reach: dict) -> tuple[list[str], str, str | None]:
    others = {k: [v] for k, v in reach.items() if k != g["id"]}
    while True:
        bad = _problem(st, g, rows, labs, others)
        if not bad:
            return rows, stop, None
        if len(rows) == len(g["rows"]):
            return rows, f"its own lines: {bad}", bad
        stop = f"{rows[-1]}: through it {bad}"
        rows = rows[:-1]


def groups(st: dict, fmt=None) -> list[dict]:
    got = gathers(st)
    texts = set(text_columns(st))
    ids = [c["id"] for c in st["columns"]]
    order = list(st["rows"])
    held = holds(st)
    ctx = {"texts": texts, "ids": ids, "figs": [c for c in ids if c not in texts], "rl": roles(st), "cov": covered(st), "order": order,
           "held_at": set(held_for(st, held))}
    labs = _labelled(st, got)
    reach, stop = {}, {}
    for g, pts in labs:
        ext, stop[g["id"]] = _walk(st, g, pts, labs, {}, ctx, fmt)
        reach[g["id"]] = g["applies"] if g["applies_how"] == "recorded" else g["rows"] + ext
    for _ in range(len(order) + 1):
        moved = False
        for g, pts in labs:
            if g["applies_how"] == "recorded":
                continue
            ext, why = _walk(st, g, pts, labs, reach, ctx, fmt)
            rows = g["rows"] + ext
            if len(rows) > len(reach[g["id"]]):
                rows, why = reach[g["id"]], stop[g["id"]]
            rows, why, _ = _fit(st, g, rows, why, labs, reach)
            if rows != reach[g["id"]] or why != stop[g["id"]]:
                moved = moved or rows != reach[g["id"]]
                reach[g["id"]], stop[g["id"]] = rows, why
        if not moved:
            break
    rl, figs = ctx["rl"], ctx["figs"]
    out = []
    for g, pts in labs:
        ext, why = _walk(st, g, pts, labs, reach, ctx, fmt)
        page = g["rows"] + ext
        if g["applies_how"] == "recorded":
            rows, why, cross = _fit(st, g, page, why, labs, reach)
        else:
            rows, why = reach[g["id"]], stop[g["id"]]
            cross = _problem(st, g, rows, labs, {k: [v] for k, v in reach.items() if k != g["id"]})
        ext = rows[len(g["rows"]):]
        own = [r for r in figure_rows(st, g["rows"]) if rl[r]["role"] not in TOTALISH + NOT_DATA]
        lines = []
        for r in ext:
            cells = label_cells(st, r, got)
            lines.append({"row": r, "role": rl[r]["role"],
                          "label": " ".join(str(cells.get(c) or "").strip() for c in ids if c in texts and str(cells.get(c) or "").strip()),
                          **({"sum_of_group": _closes(st, r, own, figs, fmt), "columns": len(figs)} if own and figure_rows(st, [r]) else {})})
        ties = [{"row": h["row"], "col": h["col"], "value": h["value"], "rows": h["rows"], "of": [x for x in h["of"] if x in ext]}
                for h in held if h.get("of") and set(h["rows"]) & set(g["rows"]) and set(h["of"]) & set(ext)]
        out.append({"gather": g["id"], "points": [{"col": p["col"], "text": p.get("text") or p.get("value"), "level": p["level"]} for p in pts],
                    "printed": list(g["rows"]), "proposed": list(rows), "lines": lines, "holds": ties, "stop": why,
                    **({"crosses": cross} if cross else {}), **({"page": page} if len(page) > len(rows) else {}),
                    "applies": g["applies"], "how": g["applies_how"], "rule": g.get("applies_rule")})
    return out


def groups_open(st: dict, fmt=None) -> list[dict]:
    return open_of(groups(st, fmt))


def open_of(got: list[dict]) -> list[dict]:
    return [x for x in got if x["how"] != "recorded" and len(x["proposed"]) > len(x["printed"])]


def column_depth(got: list[dict], levels: dict | None = None) -> dict:
    out: dict = {}
    for g in got:
        for p in g["points"]:
            k = p["col"] if p["col"] is not None else ""
            out[k] = max(out.get(k, 0), p["level"] + 1)
    for cells in (levels or {}).values():
        for c, lv in cells.items():
            out[c] = max(out.get(c, 0), lv + 1)
    return out


def cell_levels(st: dict, got: list[dict] | None = None) -> dict[str, dict[str, int]]:
    got = gathers(st) if got is None else got
    held = set(covered(st))
    out: dict = {}
    for g in got:
        for p in g["points"]:
            if p["kind"] == "cell" and p["level"]:
                for c in p["cols"]:
                    out.setdefault(p["row"], {})[c] = p["level"]
    for col in {p["col"] for g in got for p in g["points"] if p.get("col")}:
        for rid in st["rows"]:
            if (rid, col) in held:
                continue
            lv = sum(1 for g in got if rid in g["rows"] and any(p["col"] == col and not (p["kind"] == "cell" and p["row"] == rid)
                                                                 for p in g["points"]))
            if lv:
                out.setdefault(rid, {})[col] = lv
    return out


def label_points(st: dict, rid: str, got: list[dict] | None = None) -> dict[str, list[str]]:
    got = gathers(st) if got is None else got
    out: dict = {}
    for g in sorted(got, key=lambda g: -len(g["rows"])):
        if rid in g["rows"]:
            for p in g["points"]:
                if p["kind"] == "label" and p.get("place") == "in" and p.get("col"):
                    out.setdefault(p["col"], []).append(p["text"])
    return out


def held_labels(st: dict, rid: str, got: list[dict] | None = None) -> list[str]:
    got = gathers(st) if got is None else got
    return [p["text"] for g in got if g["rows"][0] == rid for p in g["points"] if p["kind"] == "label" and p.get("place") == "in"]


def label_cells(st: dict, rid: str, got: list[dict] | None = None) -> dict:
    cells = dict(st["rows"][rid])
    for c, texts in label_points(st, rid, got).items():
        cells[c] = " ".join(texts + [str(cells.get(c) or "").strip()]).strip()
    return cells


def labels_to_look_at(st: dict) -> list[dict]:
    texts = text_columns(st)
    ids = [c["id"] for c in st["columns"]]
    out = []
    for g in (st.get("gathers") or {}).values():
        lab = g.get("label") or {}
        rows = [r for r in g["rows"] if r in st["rows"]]
        if lab.get("place") == "margin" and len(rows) > 1:
            out.append({"row": rows[0], "last": rows[-1], "col": None, "text": lab["text"], "kind": "margin"})
    for rid, ss in st.get("spans", {}).items():
        for s in ss:
            a = s["anchor"]
            if not s.get("down") or a not in texts or rid not in st["rows"] or ids.index(a) + 1 >= len(ids):
                continue
            rows = [rid] + [r for r in s["down"] if r in st["rows"]]
            b = next((c for c in ids[ids.index(a) + 1:] if any(str(st["rows"][r].get(c) or "").strip() for r in rows)), None)
            if b in texts and says_total(st["rows"][rid].get(a) or "") and all(str(st["rows"][r].get(b) or "").strip() for r in rows):
                out.append({"row": rid, "last": rows[-1], "col": a, "next": b, "text": str(st["rows"][rid][a]).strip(), "kind": "beside"})
    return out


WRAP_READS = ("continues", "part")


def figure_rows(st: dict, rows: list[str]) -> list[str]:
    texts = set(text_columns(st))
    return [r for r in rows if any(str(v or "").strip() not in ("", "_") for c, v in st["rows"][r].items() if c not in texts)]


def wraps(st: dict) -> list[dict]:
    return _kept('wraps', st, _wraps)


def _wraps(st: dict) -> list[dict]:
    out = []
    for first, w in (st.get("wraps") or {}).items():
        rows = [r for r in w["rows"] if r in st["rows"]]
        if len(rows) < 2:
            continue
        held = figure_rows(st, rows)
        out.append({"row": rows[0], "rows": rows, "figures": held[0] if held else None, "reads": w.get("reads"),
                    **{k: w[k] for k in ("by", "seen") if w.get(k)}})
    return out


def wrap_text(texts: list[str], reads: str | None) -> str:
    parts = [t.strip() for t in texts if str(t or "").strip()]
    if reads != "continues":
        return " / ".join(parts)
    out = ""
    for t in parts:
        out = out[:-1] + t if out.endswith("-") and t[:1].islower() else (out + " " + t).strip()
    return out


def wrapped_cells(st: dict, rid: str, got: list[dict] | None = None) -> dict:
    cells = dict(st["rows"][rid])
    for w in wraps(st) if got is None else got:
        if w["figures"] == rid:
            for c in text_columns(st):
                cells[c] = wrap_text([st["rows"][r].get(c) or "" for r in w["rows"]], w["reads"])
    return cells


def label_down(st: dict) -> dict[str, int]:
    """{row: lines below it} for a row whose label holds a value printed once down several lines (a span down in a column of words:
    a goods name beside a brace over its block). Its print stands anywhere on those lines: centred (TDC p56), on the first (Indisch
    p306), so a check that finds the row by its label allows that many lines (c010, judge 74a5)."""
    from .checks import _carries_words
    words = {c["id"] for c in st["columns"] if _carries_words(st, c["id"])}
    out = {}
    for rid, spans in st.get("spans", {}).items():
        n = max((len(s["down"]) for s in spans if s.get("down") and set(s["cols"]) & words), default=0)
        if n and rid in st["rows"]:
            out[rid] = n
    return out


def below(st: dict) -> dict[tuple, tuple]:
    """{(row, col): (anchor row, span)} for the cells a span DOWN rows covers on the lines below its anchor row."""
    out = {}
    for rid, spans in st.get("spans", {}).items():
        for s in spans:
            for r in s.get("down") or []:
                for c in s["cols"]:
                    out[(r, c)] = (rid, s)
    return out


def infer_role(st: dict, rid: str, texts: list[str] | None = None, got: list[dict] | None = None) -> tuple[str, bool]:
    """A role guessed from the row alone: (role, label spans the width). Only used where nothing is recorded."""
    texts = texts if texts is not None else text_columns(st)
    cells = st["rows"][rid]
    cov = covered(st)
    vals = [c["id"] for c in st["columns"] if c["id"] not in texts]
    filled = [c for c in vals if (cells.get(c) or "").strip() or (rid, c) in cov]
    words = " ".join((cells.get(c) or "").strip() for c in texts if (cells.get(c) or "").strip())
    if not filled:
        return ("section" if words else "data"), bool(words)
    said = [c for c in texts if says_total(cells.get(c) or "")]
    kinds = kind_columns(st) if said else {}
    named = [c for c in texts if _LETTER.search(cells.get(c) or "") and not says_total(cells.get(c) or "")]
    # 'Total' as the value of a kind column on half its lines or more, on a line that names something else, says what the line
    # covers ('Austria | a d | Total' against 'Factory': the type of production; 'leaving the country | tot': the line's only kind),
    # not a total: a table does not total as many lines as it adds ('| tot' under 'm', 'v f', 'k ch' with no name stays one)
    said = [c for c in said if c not in kinds or kinds[c]["total"] < 0.5 or not named]
    # a bare 'Total' under a name, on a line whose kind is not the one a name's first line has ('Austria | Beef and veal', then
    # 'Total | Pork'; 'Austria | Cattle', then 'Total | Calves') is the name's second line, which says the country's coverage
    # ('Commercial', 'Inspected' stand there too), not a total of the lines above. 'Total | Horses' opening its own Horses, Mules,
    # Asses (a continent's total) and 'Totaal | M.' heading a block keep their role.
    if said and kinds:
        order = list(st["rows"])
        i = order.index(rid)
        up = st["rows"][order[i - 1]] if i else {}

        def later_kind(k):
            here = _kind_value(cells.get(k))
            return bool(here and _LETTER.search(here) and not says_total(here) and here != kinds[k]["first"])
        if any(later_kind(k) for k in kinds):
            said = [c for c in said if c in kinds or not (_BARE_TOTAL.fullmatch(cells.get(c) or "")
                                                          and _LETTER.search(up.get(c) or "") and not says_total(up.get(c) or ""))]
    if said or any(says_total(t) for t in held_labels(st, rid, got)):
        return "total", False
    return "data", False


_LETTER = re.compile(r"[^\W\d_]")


def _kind_value(v) -> str:
    return re.sub(r"\W+", " ", str(v or "")).strip().lower()


def kind_columns(st: dict) -> dict[str, dict]:
    """{column: {total: share of its lines that say total, first: the kind a name's first line has}} for the text columns past the
    first that hold a few values over and over (a kind column: 'Total' / 'Factory', 'Beef and veal' / 'Pork' / 'Total', 'm' / 'v f'
    / 'tot'): at least 4 lines filled with words, each value on 3 lines on average."""
    return _kept('kind_columns', st, _kind_columns)


def _kind_columns(st: dict) -> dict[str, dict]:
    import collections
    texts = text_columns(st)
    out = {}
    for c in texts[1:]:
        vals = [v for v in (_kind_value(r.get(c)) for r in st["rows"].values()) if _LETTER.search(v)]
        if len(vals) < 4 or len(set(vals)) * 3 > len(vals):
            continue
        firsts = collections.Counter(_kind_value(r.get(c)) for r in st["rows"].values()
                                     if _LETTER.search(r.get(texts[0]) or "") and not says_total(r.get(texts[0]) or "") and _LETTER.search(r.get(c) or ""))
        out[c] = {"total": sum(says_total(v) for v in vals) / len(vals), "first": firsts.most_common(1)[0][0] if firsts else None}
    return out


def word_totals_to_look_at(st: dict) -> list[str]:
    """Lines recorded total or subtotal (no 'of') on a 'Total' that, on this layout, says a kind or a name's second line, not a total
    (infer_role: 'Austria | Total' among 'Factory' lines, 'Total | Pork' under 'Austria | Beef and veal'), and that the arithmetic
    does not find to be the sum of other lines: a role recorded on the word alone, to be looked at again on the print."""
    rec = st.get("roles", {})
    cand = [rid for rid, r in rec.items() if r.get("role") in ("total", "subtotal") and not r.get("of") and rid in st["rows"]]
    if not cand:
        return []
    texts = text_columns(st)
    got = gathers(st) if st.get("gathers") else []
    cand = [rid for rid in cand if any(says_total(st["rows"][rid].get(c) or "") for c in texts)
            and infer_role(st, rid, texts, got)[0] == "data"]
    if not cand:
        return []
    sums = _arith_totals(st)
    return [rid for rid in cand if rid not in sums]


def roles(st: dict) -> dict[str, dict]:
    """Every row's role: {rid: {role, wide, recorded}}: what was recorded, else what the row looks like."""
    return _kept('roles', st, _roles)


def _roles(st: dict) -> dict[str, dict]:
    texts = text_columns(st)
    got = gathers(st) if st.get("gathers") else []
    out = {}
    for rid in st["rows"]:
        r = st.get("roles", {}).get(rid)
        if r:
            out[rid] = {"role": r["role"], "wide": bool(r.get("wide")), "recorded": True, **({"of": list(r["of"])} if r.get("of") else {})}
        else:
            role, wide = infer_role(st, rid, texts, got)
            out[rid] = {"role": role, "wide": wide, "recorded": False}
    return out


TOTALISH = ("total", "subtotal", "carried", "mean")
RANK = {"subtotal": 1, "total": 2}
APPLIES_RULE = 2


def indent_column(st: dict) -> str | None:
    from . import indent
    pr = indent.printed(st)
    cols = indent.words_columns(st)
    said = {c for v in (st.get("indents") or {}).values() for c in v}
    return next((c for c in cols if (pr.get(c) or {}).get("rows") or c in said), None)


def levels(st: dict, col: str | None = None) -> dict[str, dict]:
    from . import indent
    col = col or indent_column(st)
    if not col:
        return {}
    pr = indent.printed(st)
    out = {r: {"level": v["level"], "how": "printed", "col": col, "x": v["x"], "box": v["box"], "box_how": v["how"]}
           for r, v in ((pr.get(col) or {}).get("rows") or {}).items() if r in st["rows"]}
    for other, v in pr.items():
        if other != col and v.get("rows"):
            tol = 1.5 * max(v["gap"], pr[col]["gap"])
            for r, x in v["rows"].items():
                if r in out and abs(x["off"] - pr[col]["rows"][r]["off"]) > tol:
                    del out[r]
    for r, v in (st.get("indents") or {}).items():
        if col in v and r in st["rows"]:
            out[r] = {"level": v[col]["level"], "how": "recorded", "col": col, "by": v[col].get("by"), "seen": v[col].get("seen")}
    return out


def reach(st: dict) -> dict:
    return _kept('reach', st, _reach)


def _reach(st: dict) -> dict:
    rl = roles(st)
    lv = levels(st)
    rows = list(st["rows"])
    heads: dict = {}
    for i, h in enumerate(rows):
        role = rl[h]["role"]
        said = (st.get("reaches") or {}).get(h)
        if said:
            heads[h] = {"rows": [r for r in said["rows"] if r in st["rows"]], "how": "recorded", "by": said.get("by"), "seen": said.get("seen")}
            continue
        if h not in lv:
            continue
        got: list = []
        pend: list = []
        for r in rows[i + 1:]:
            rr = rl[r]["role"]
            if rr in (TOTALISH + ("section",) if role == "item" else () if role == "section" else HEADING + TOTALISH):
                break
            if r not in lv or rr in NOT_DATA:
                if rr in HEADING:
                    got = []
                    break
                pend.append(r)
                continue
            if lv[r]["level"] <= lv[h]["level"] or (role not in HEADING and lv[r]["level"] > lv[h]["level"] + 1):
                break
            got += pend + [r]
            pend = []
        if any(rl[x]["role"] not in NOT_DATA for x in pend):
            got = []
        if got:
            how = "recorded" if any(lv[r]["how"] == "recorded" for r in got + [h] if r in lv) else "printed"
            heads[h] = {"rows": got, "how": how}
    for i, h in enumerate(rows):
        role = rl[h]["role"]
        if h in heads or role not in HEADING:
            continue
        stop = ("section",) if role == "section" else HEADING
        ext: list = []
        first = None
        outer = {x for k, v in heads.items() if v["how"] != "assumed" and rows.index(k) < i and h in v["rows"] for x in v["rows"]}
        for r in rows[i + 1:]:
            if first is None and r in lv:
                first = lv[r]["level"]
            if r in ext:
                continue
            if r in outer and h in lv and r in lv and lv[r]["level"] <= lv[h]["level"]:
                break
            if rl[r]["role"] in stop:
                inner = heads.get(r)
                if not (inner and inner["how"] != "assumed" and r in lv and first is not None and lv[r]["level"] >= first):
                    break
                ext += [r] + [x for x in inner["rows"] if x not in ext]
                continue
            ext.append(r)
        heads[h] = {"rows": ext, "how": "assumed"}
    for w in wraps(st):
        for r in w["rows"]:
            if r != w["figures"]:
                heads.pop(r, None)
    under: dict = {}
    for h in sorted(heads, key=rows.index):
        for r in heads[h]["rows"]:
            under[r] = h
    wr = wraps(st)
    got = gathers(st)
    return {"heads": heads, "under": under, "levels": lv, "gathers": got, "gathered": gathered(st, got), "wraps": wr}


def heading_over(st: dict, row: str, got: dict | None = None) -> str | None:
    got = got or reach(st)
    rl = roles(st)
    rows = list(st["rows"])
    start = row
    if rl[row]["role"] in TOTALISH:
        start = next((r for r in reversed(rows[:rows.index(row)]) if rl[r]["role"] not in TOTALISH + NOT_DATA), None)
        if start and rl[start]["role"] in HEADING:
            return start
    h = got["under"].get(start) if start else None
    while h and rl[h]["role"] not in HEADING:
        h = got["under"].get(h)
    return h


def placed(st: dict) -> dict[str, dict]:
    got = reach(st)
    out: dict = {r: {} for r in st["rows"]}
    for r, v in got["levels"].items():
        out[r]["indent"] = {"level": v["level"], "how": v["how"], "col": v["col"],
                            **({"box": v["box"], "box_how": v["box_how"]} if v["how"] == "printed" else {"by": v.get("by"), "seen": v.get("seen")})}
    for r, h in got["under"].items():
        out[r]["under"] = {"row": h, "how": got["heads"][h]["how"]}
    for r, ids in got["gathered"].items():
        out[r]["gathered"] = ids
    for w in got["wraps"]:
        for r in w["rows"]:
            out[r]["wrap"] = {"rows": w["rows"], "figures": w["figures"], "reads": w["reads"]}
    return out


def _runs(st: dict, rows: list[str]) -> str:
    order = list(st["rows"])
    out, run = [], []
    for r in sorted(rows, key=order.index):
        if run and order.index(r) == order.index(run[-1]) + 1:
            run.append(r)
        else:
            if run:
                out.append(run)
            run = [r]
    if run:
        out.append(run)
    return ",".join(x[0] if len(x) == 1 else f"{x[0]}..{x[-1]}" for x in out)


def printed_lines(st: dict) -> list[str]:
    from . import indent
    got = reach(st)
    out = []
    for col, v in indent.printed(st).items():
        if v.get("none"):
            out.append(f"# indent {col}: none recorded ({v['none']})")
        elif v.get("rows"):
            lv = {r: x["level"] for r, x in v["rows"].items()}
            out.append(f"# indent {col} (printed: where each label's box on its own ink starts, against the column's flush edge; steps "
                       f"{', '.join(str(x) for x in v['steps'])} permille): {len(lv)} lines; set in or out: "
                       + (", ".join(f"{r} {lv[r]}" for r in st["rows"] if lv.get(r)) or "none"))
    for h, v in got["heads"].items():
        if v["how"] != "recorded":
            out.append(f"# under {h} {_runs(st, v['rows']) or 'none'}   ({v['how']})")
    return out


# ---- the faithful form ---------------------------------------------------------------------------------------------

def has_structure(st: dict) -> bool:
    return bool(st.get("header") or st.get("roles") or st.get("spans") or st.get("gathers") or st.get("wraps") or st.get("holds"))


def printed_cells(st: dict, rid: str) -> list[dict]:
    """A row as printed, left to right: {"cols": [...], "value"} per cell, a span as one cell (with its alignment)."""
    cells = st["rows"][rid]
    spans = {s["cols"][0]: s for s in st.get("spans", {}).get(rid, [])}
    under = {s["cols"][0]: (a, s) for (r, c), (a, s) in below(st).items() if r == rid}
    held = {c: h for (r, c), h in held_for(st).items() if r == rid}
    out, skip = [], set()
    for c in [x["id"] for x in st["columns"]]:
        if c in skip:
            continue
        h = held.get(c)
        if h and h["row"] == rid:          # a figure printed once for several lines, stored on this one: not this line's own
            out.append({"cols": [c], "value": cells.get(c, ""), "held": {"rows": h["rows"], **({"of": h["of"]} if h.get("of") else {})}})
            continue
        if h:
            out.append({"cols": [c], "value": cells.get(c, ""), "held_by": h["row"]})
            continue
        s = spans.get(c)
        if s:
            skip.update(s["cols"])
            out.append({"cols": list(s["cols"]), "value": cells.get(s["anchor"], ""), "align": s.get("align"), "anchor": s["anchor"],
                        **({"rows": [rid] + list(s["down"])} if s.get("down") else {})})
        elif c in under:
            a, s = under[c]
            skip.update(s["cols"])
            out.append({"cols": list(s["cols"]), "under": a})       # printed once on a line above, over this line too
        else:
            out.append({"cols": [c], "value": cells.get(c, "")})
    return out


def head_rows(st: dict) -> dict[str, dict]:
    """The lines of the body recorded with role head (column heads printed inside the table, for the lines below them):
    {head row: {"heads": {column: text as printed} (its filled cells), "rows": the lines under it, down to the next head line or
    the table's end}}. A head line is no data line; the lines under it read its texts as their column heads."""
    rec = st.get("roles") or {}
    out: dict = {}
    cur = None
    for rid, cells in st["rows"].items():
        if (rec.get(rid) or {}).get("role") == "head":
            cur = rid
            out[rid] = {"heads": {c["id"]: cells.get(c["id"]) for c in st["columns"] if str(cells.get(c["id"]) or "").strip()}, "rows": []}
        elif cur:
            out[cur]["rows"].append(rid)
    return out


def under_head(st: dict) -> dict[str, str]:
    """{row: the head line above it} for the lines a recorded head line stands over."""
    return {r: h for h, v in head_rows(st).items() for r in v["rows"]}


def faithful(st: dict) -> dict:
    """The table as printed: header cells and tree, each row's role and its printed cells (a span once, with its columns).
    A line under a recorded head line names it (`head`); `head_rows` gives each head line's texts and the lines it stands over."""
    rl = roles(st)
    hr = head_rows(st)
    up = {r: h for h, v in hr.items() for r in v["rows"]}
    lines = placed(st)
    got = gathers(st)
    brace = {(p["row"], p["col"]): p.get("brace") for g in got for p in g["points"] if p["kind"] == "cell" and p.get("brace")}
    texts = set(text_columns(st))
    applies = {(p["row"], p["col"]): g["applies"] for g in got for p in word_points(st, g, texts) if p["kind"] == "cell"}
    return {
        "columns": [{"id": c["id"], "name": c.get("name")} for c in st["columns"]],
        "header": [dict(h) for h in st.get("header", [])],
        "header_tree": tree(st.get("header", []), st["columns"]),
        "leaf_heads": leaf_paths(st.get("header", []), st["columns"]),
        "rows": [{"id": rid, **rl[rid], "cells": printed_cells(st, rid), **({"head": up[rid]} if rid in up else {}), **lines[rid]}
                 for rid in st["rows"]],
        **({"head_rows": [{"row": h, **v} for h, v in hr.items()]} if hr else {}),
        "spans": [{"row": rid, "cols": s["cols"], "anchor": s["anchor"], "value": st["rows"][rid].get(s["anchor"], ""), "align": s.get("align"),
                   **({"rows": [rid] + [r for r in s["down"] if r in st["rows"]]} if s.get("down") else {}),
                   **({"brace": brace[(rid, s["anchor"])]} if (rid, s["anchor"]) in brace else {}),
                   **({"applies": applies[(rid, s["anchor"])]} if (rid, s["anchor"]) in applies else {})}
                  for rid, ss in st.get("spans", {}).items() if rid in st["rows"] for s in ss],
        **({"gathers": got} if got else {}),
        **({"holds": hl} if (hl := holds(st)) else {}),
        "note": ("rows[].role is recorded where recorded is true and inferred from the row otherwise; a span is one printed value "
                 "over the columns it lists and down the rows it lists (a brace, a figure printed once for several lines), held in "
                 "the grid once, at its anchor column of its first row: it is not a value of that column or that line alone; a "
                 "printed cell with 'under' is covered by the span held on that row"
                 + ("; a row with role head prints column heads inside the table: it is no data line, and each row naming it "
                    "under 'head' reads its texts (head_rows) as its column heads" if hr else "")
                 + ("; a gather (gathers) is lines a printed mark encloses (or a label set once beside them with no mark): rows, the "
                    "marks (kind, the column it stands in, the side it opens to toward its lines; an empty list: printed with no mark; null: "
                    "not said), the points (what stands at the mark's point: a cell of the grid held on the first line, or a label held by "
                    "the gather itself, printed in a column (place in: the lines do not repeat it; place each: each line's label holds it "
                    "whole) or in the margin outside every column), each point's level in its column (0 outermost), brace: the side of "
                    "the point the mark stands (before, after, both), and in: the gather whose lines take in these; rows[].gathered names the "
                    "gathers that take in a line, innermost first: the line stands under what is at their point; applies: the lines the "
                    "labels at its point apply to, its own lines and those printed for it after them (its totals), with applies_how: "
                    "recorded (said after a look) or printed (the lines it is printed beside, nothing more said); a span in a column of "
                    "words that is a gather's point carries the same applies" if got else "")
                 + ("; holds: a figure printed once for several lines (at a brace's point, between two lines, over several blocks), "
                    "kept once in the cell it is stored in (row, col: the line it stands level with, or the one above where it stands "
                    "between two) and held for rows; of: the lines it is taken over where the print says they are not those; terms: of, "
                    "else the rows with figures. It is no figure of the line it is stored on: that cell says held (the rows), and each "
                    "other line it is printed for says held_by (the row it is stored on) in that column" if hl else "")
                 + ("; rows[].wrap: a name printed over these lines, which hold one line of figures (figures: the line that holds "
                    "them); reads: continues (the lines are one name) or part (the later line names a part of the first), as said "
                    "after a look, else null" if st.get("wraps") else "")
                 + "; indent is where a line's label starts on the page, in the steps its column shows (0 the column's flush edge, "
                   "1 set in one step, -1 set out), with how it is known: printed (the label's box on its own ink, box given) or recorded "
                   "(said by whoever looked); no indent where neither says; under names the line it stands under and how that is known: "
                   "printed (the lines the print sets in under it), recorded, or assumed (a heading with nothing else known: down to the "
                   "next heading)"),
    }


# ---- showing -------------------------------------------------------------------------------------------------------

ROLE_TAG = {"section": "sect", "item": "item", "data": "", "subtotal": "sub", "total": "tot", "carried": "carr", "mean": "mean", "note": "note",
            "units": "unit", "head": "head"}


def render(st: dict, marked: dict[str, dict[str, str]], wide: bool = False) -> list[str]:
    """The printed form as text: header lines with their spans, the column ids, then rows with their recorded roles; a
    full-width label across the line; a spanned value once, centred across the columns it covers."""
    cols = [c["id"] for c in st["columns"]]
    cut = 10_000 if wide else 28
    rec = st.get("roles", {})
    spans = {rid: {s["cols"][0]: s for s in ss} for rid, ss in st.get("spans", {}).items()}
    under = below(st)
    ids = [r for r in st["rows"]]
    w = {c: min(cut, max([len(c)] + [len(marked[r].get(c, "")) for r in ids if not (rec.get(r) or {}).get("wide")
                                      and not any(c in s["cols"] and len(s["cols"]) > 1 for s in spans.get(r, {}).values())])) for c in cols}
    rw = max([3] + [len(r) for r in ids])
    tw = max([0] + [len(ROLE_TAG.get(v["role"], "")) for v in rec.values()])
    lead = rw + 2 + (tw + 2 if tw else 0)

    def width(cs):
        return sum(w[c] for c in cs) + 2 * (len(cs) - 1)

    # a printed head wider than the figures under it widens its columns (narrow cells first), up to the cut per column
    for h in sorted((h for h in st.get("header", []) if all(x in cols for x in h["cols"])), key=lambda h: len(h["cols"])):
        need = min(len(h["text"]), cut * len(h["cols"])) - width(h["cols"])
        k = 0
        while need > 0:
            c = h["cols"][k % len(h["cols"])]
            if w[c] < cut or wide:
                w[c] += 1
                need -= 1
            elif all(w[x] >= cut for x in h["cols"]):
                break
            k += 1

    def place(text, cs, align):
        text = text[:width(cs)] if not wide else text
        return text.center(width(cs)) if align == "centre" else text.ljust(width(cs)) if align == "left" else text.rjust(width(cs))

    out = []
    cells = st.get("header", [])
    for lv in range(1, header_depth(cells) + 1):
        parts, i = [], 0
        while i < len(cols):
            h = next((h for h in cells if h["cols"][0] == cols[i] and h["levels"][0] <= lv <= h["levels"][1] and all(x in cols for x in h["cols"])), None)
            if h:
                parts.append(place(h["text"] if h["levels"][0] == lv else "", h["cols"], "centre"))
                i += len(h["cols"])
            else:
                parts.append(" " * w[cols[i]])
                i += 1
        out.append((" " * lead + "  ".join(parts)).rstrip())
    if cells:
        out.append(" " * lead + "-" * width(cols))
    # (a ^ in a cell: the value printed on a line above covers this line too, a span down rows)
    left = set(text_columns(st))           # words are set flush left, figures flush right
    out.append(("row".ljust(rw) + "  " + ("".ljust(tw) + "  " if tw else "") + "  ".join(c.ljust(w[c]) if c in left else c.rjust(w[c]) for c in cols)).rstrip())
    for rid in ids:
        r = rec.get(rid) or {}
        head = rid.ljust(rw) + "  " + (ROLE_TAG.get(r.get("role"), "").ljust(tw) + "  " if tw else "")
        if r.get("wide"):
            out.append((head + "  ".join(v for c in cols if (v := marked[rid].get(c, "")))).rstrip())
            continue
        parts, i = [], 0
        while i < len(cols):
            s = spans.get(rid, {}).get(cols[i])
            if s and len(s["cols"]) > 1:
                parts.append(place(marked[rid].get(s["anchor"], ""), s["cols"], s.get("align") or "centre"))
                i += len(s["cols"])
                continue
            if (rid, cols[i]) in under:
                u = under[(rid, cols[i])][1]
                parts.append(place("^", u["cols"], "centre"))          # printed once on a line above, over this one too
                i += len(u["cols"])
                continue
            v = marked[rid].get(cols[i], "")
            parts.append(v[:cut].ljust(w[cols[i]]) if cols[i] in left else v[:cut].rjust(w[cols[i]]))
            i += 1
        out.append((head + "  ".join(parts)).rstrip())
    return out


def summary_lines(st: dict) -> list[str]:
    """The structure as text lines in the structure-file syntax (what `structure --apply` reads)."""
    out = [format_header_line(h) for h in sorted(st.get("header", []), key=lambda h: (h["levels"][0], [c["id"] for c in st["columns"]].index(h["cols"][0]) if h["cols"][0] in [c["id"] for c in st["columns"]] else 0))]
    for rid in st["rows"]:
        r = st.get("roles", {}).get(rid)
        if r:
            out.append(f"role {rid} {r['role']}" + (" wide" if r.get("wide") else ""))
    for rid in st["rows"]:
        for s in st.get("spans", {}).get(rid, []):
            out.append(f"span {rid} {span_text(s['cols'])}" + (f" {s['align']}" if s.get("align") else "")
                       + (f" @{s['anchor']}" if s["anchor"] != s["cols"][0] else "")
                       + (f" through {s['down'][-1]}" if s.get("down") else ""))
    for g in (st.get("gathers") or {}).values():
        rows = [r for r in g["rows"] if r in st["rows"]]
        if len(rows) > 1:
            out.append(format_gather(g, rows))
    for g in gathers(st) if st.get("applies") else []:
        if g["applies_how"] == "recorded":
            out.append(f"applies {g['id']} through {g['applies'][-1]}")
    for rid in st["rows"]:
        for col, v in ((st.get("indents") or {}).get(rid) or {}).items():
            out.append(f"indent {rid} {col} {v['level']}")
    for h in holds(st):
        out.append(format_hold(h, st))
    for w in wraps(st):
        out.append(f"wrap {w['row']} through {w['rows'][-1]}" + (f" {w['reads']}" if w["reads"] else ""))
    for rid in st["rows"]:
        v = (st.get("reaches") or {}).get(rid)
        if v is not None:
            out.append(f"under {rid} " + (",".join(v["rows"]) or "none"))
    return out


# ---- structure files: parse ------------------------------------------------------------------------------------------

def format_gather(g: dict, rows: list[str]) -> str:
    marks = g.get("marks")
    said = [m for m in marks or [] if m.get("col") and m.get("opens")]
    out = f"gather {rows[0]} through {rows[-1]}"
    out += " mark none" if marks == [] else "".join(f" mark {format_mark(m)}" for m in said)
    lab = g.get("label")
    if lab:
        out += (" margin" if lab.get("place") == "margin" else f" {lab['place']} {lab['col']}") + f" = {lab['text']}"
    if marks and len(said) < len(marks):
        out += "  # a brace is printed: the column it stands in and the side it opens to are not said"
    return out


def format_hold(h: dict, st: dict) -> str:
    return f"figure {h['row']} {h['col']} for {_ranges(h['rows'], st)}" + (f" of {_ranges(h['of'], st)}" if h.get("of") else "")


def _ranges(rows: list[str], st: dict) -> str:
    """'r001..r006' for lines that run on in the table's order, 'r006,r013,r019' otherwise (what rows_of reads back)."""
    order = list(st["rows"])
    i = order.index(rows[0]) if rows and rows[0] in order else -1
    if len(rows) > 2 and i >= 0 and order[i:i + len(rows)] == list(rows):
        return f"{rows[0]}..{rows[-1]}"
    return ",".join(rows)


HOLD_LINE = re.compile(r"figure\s+(\S+)\s+(\S+)\s+for\s+(\S+)(?:\s+of\s+(\S+))?")


def parse_hold(line: str, st: dict, k: int = 0) -> tuple:
    m = HOLD_LINE.fullmatch(line)
    if not m:
        raise lib.DigaError(f"line {k}: a held figure is 'figure rNNN COLUMN for rA..rB [of rX,rY,rZ]' (the cell it is stored in, the "
                             f"lines it is printed for, the lines it is taken over where not those): '{line[:60]}'")
    col = resolve_column(m.group(2), st["columns"])
    if col is None:
        raise lib.DigaError(f"line {k}: no column '{m.group(2)}'")
    return m.group(1), col, rows_of(st, m.group(3)), rows_of(st, m.group(4)) if m.group(4) else None


GATHER_LINE = re.compile(r"gather\s+(\S+)\s+through\s+(\S+)(.*)$")


def parse_gather(line: str, st: dict, k: int = 0) -> tuple:
    m = GATHER_LINE.fullmatch(line)
    if not m:
        raise lib.DigaError(f"line {k}: a gather line is 'gather rNNN through rMMM [mark KIND:COLUMN:SIDE ...|mark none] "
                             f"[in COLUMN|each COLUMN|margin = LABEL]': '{line[:60]}'")
    rows_down(st, m.group(1), m.group(2))
    rest, _, label = m.group(3).partition(" = ")
    toks = rest.split()
    ids = [c["id"] for c in st["columns"]]
    marks, col, place, i = [], None, None, 0
    while i < len(toks):
        t = toks[i]
        if t == "mark" and i + 1 < len(toks):
            marks.append(toks[i + 1])
            i += 2
        elif t in ("in", "each") and i + 1 < len(toks):
            place, col = t, resolve_column(toks[i + 1], st["columns"])
            if col is None:
                raise lib.DigaError(f"line {k}: no column '{toks[i + 1]}'")
            i += 2
        elif t == "margin":
            place = "margin"
            i += 1
        else:
            raise lib.DigaError(f"line {k}: '{t}' is none of: mark KIND:COLUMN:SIDE, mark none, in COLUMN, each COLUMN, margin")
    if bool(place) != bool(label.strip()):
        raise lib.DigaError(f"line {k}: a label needs where it is printed and its words: 'in COLUMN = TEXT', 'each COLUMN = TEXT' or 'margin = TEXT'")
    marks = parse_marks(marks, ids)
    if marks is None and not place:
        raise lib.DigaError(f"line {k}: say the mark (mark brace:COLUMN:right, or mark none) and/or the label at its point")
    return m.group(1), m.group(2), marks, label.strip() or None, col, place


def parse_structure(text: str, st: dict) -> dict:
    """A structure file -> {"header": [cells] or None, "roles": [(row, role|None, wide)], "spans": [(row, cols, align, anchor, down)],
    "nospans": [(row, col)], "braces": [(row, last, col, label, margin)]}. Lines: '^…' header cells, 'role rNNN ROLE [wide]' ('-' clears),
    'span rNNN a..b [align] [@anchor]', 'nospan rNNN col', 'brace rNNN through rMMM COL [margin] = LABEL' (R127; margin: the label printed in the margin, in no column). A line starting with '#' and
    anything after two spaces and '#' are comments."""
    header, rl, sp, nosp, br, ind, und, ga, wr, ho, ap = [], [], [], [], [], [], [], [], [], [], []
    for k, raw in enumerate(text.splitlines(), 1):
        line = re.split(r"\s{2,}#", raw)[0].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("^"):
            header.append(parse_header_line(line, st["columns"]))
            continue
        toks = line.split()
        kind = toks[0]
        if kind in ("role", "span", "nospan", "brace", "gather", "wrap", "indent", "under", "figure") and len(toks) >= 3 and toks[1] not in st["rows"]:
            raise lib.DigaError(f"line {k}: no row '{toks[1]}' in the table")
        if kind == "role" and len(toks) in (3, 4):
            role = None if toks[2] == "-" else toks[2]
            if role is not None and role not in ROLES:
                raise lib.DigaError(f"line {k}: role is one of {', '.join(ROLES)} (or - to clear), not '{toks[2]}'")
            if len(toks) == 4 and toks[3] != "wide":
                raise lib.DigaError(f"line {k}: after the role only 'wide' may follow")
            rl.append((toks[1], role, len(toks) == 4))
        elif kind == "span" and len(toks) >= 3:
            cols = col_range(st["columns"], toks[2])
            align, anchor, down = None, None, []
            rest = toks[3:]
            if "through" in rest:
                k2 = rest.index("through")
                if k2 + 1 >= len(rest):
                    raise lib.DigaError(f"line {k}: 'through' needs the last row the value is printed down to")
                down = rows_down(st, toks[1], rest[k2 + 1])
                rest = rest[:k2] + rest[k2 + 2:]
            for t in rest:
                if t.startswith("@"):
                    anchor = resolve_column(t[1:], st["columns"])
                    if anchor not in cols:
                        raise lib.DigaError(f"line {k}: the anchor {t[1:]} is not among the columns {span_text(cols)}")
                elif t.lower() in ALIGN:
                    align = ALIGN[t.lower()]
                else:
                    raise lib.DigaError(f"line {k}: '{t}' is neither an alignment (centre, left, right), @anchor nor 'through rNNN'")
            sp.append((toks[1], cols, align, anchor, down))
        elif kind == "brace":
            m = re.fullmatch(r"brace\s+(\S+)\s+through\s+(\S+)\s+(\S+)(\s+margin)?\s*=\s*(.+)", line)
            if not m:
                raise lib.DigaError(f"line {k}: a brace line is 'brace rNNN through rMMM COLUMN [margin] = LABEL': '{line[:60]}'")
            col = resolve_column(m.group(3), st["columns"])
            if col is None:
                raise lib.DigaError(f"line {k}: no column '{m.group(3)}'")
            rows_down(st, m.group(1), m.group(2))
            br.append((m.group(1), m.group(2), col, m.group(5).strip(), bool(m.group(4))))
        elif kind == "gather":
            ga.append(parse_gather(line, st, k))
        elif kind == "figure":
            ho.append(parse_hold(line, st, k))
        elif kind == "applies":
            m = re.fullmatch(r"applies\s+(r\S+)\.\.(r\S+)\s+through\s+(\S+)", line)
            if not m or not all(x in st["rows"] for x in m.groups()):
                raise lib.DigaError(f"line {k}: an applies line is 'applies rFIRST..rLAST through rNNN' (the lines a label is printed beside, "
                                     f"then the last line it applies to), rows of the table: '{line[:60]}'")
            ap.append((f"{m.group(1)}..{m.group(2)}", m.group(3)))
        elif kind == "wrap":
            m = re.fullmatch(r"wrap\s+(\S+)\s+through\s+(\S+)(?:\s+(\S+))?", line)
            if not m or (m.group(3) and m.group(3) not in WRAP_READS):
                raise lib.DigaError(f"line {k}: a wrap line is 'wrap rNNN through rMMM [continues|part]': '{line[:60]}'")
            rows_down(st, m.group(1), m.group(2))
            wr.append((m.group(1), m.group(2), m.group(3)))
        elif kind == "indent" and len(toks) == 4:
            c = resolve_column(toks[2], st["columns"])
            if c is None:
                raise lib.DigaError(f"line {k}: no column '{toks[2]}'")
            if toks[3] != "-" and not re.fullmatch(r"-?\d", toks[3]):
                raise lib.DigaError(f"line {k}: an indent is a step of the column, 0 flush, 1 set in one step, -1 set out (or - to clear), not '{toks[3]}'")
            ind.append((toks[1], c, None if toks[3] == "-" else int(toks[3])))
        elif kind == "under" and len(toks) == 3:
            rows = None if toks[2] == "-" else [] if toks[2] == "none" else rows_of(st, toks[2])
            if rows and list(st["rows"]).index(rows[0]) <= list(st["rows"]).index(toks[1]):
                raise lib.DigaError(f"line {k}: the lines a line stands over come after it")
            und.append((toks[1], rows))
        elif kind == "nospan" and len(toks) == 3:
            c = resolve_column(toks[2], st["columns"])
            if c is None:
                raise lib.DigaError(f"line {k}: no column '{toks[2]}'")
            nosp.append((toks[1], c))
        else:
            raise lib.DigaError(f"line {k}: not a structure line ('^N text = a..b', 'role rNNN ROLE [wide]', 'span rNNN a..b [centre] [through rMMM]', 'nospan rNNN col', 'gather rNNN through rMMM [mark brace:COL:right] [in COL = LABEL]', 'figure rNNN COL for rA..rB [of rX,rY]', 'indent rNNN COL LEVEL', 'under rNNN rA..rB', 'applies rA..rB through rNNN'): '{line[:60]}'")
    return {"header": header or None, "roles": rl, "spans": sp, "nospans": nosp, "braces": br, "gathers": ga, "wraps": wr, "indents": ind, "unders": und,
            "holds": ho, "applies": ap}


def rows_down(st: dict, row: str, last: str) -> list[str]:
    """The rows below `row` through `last`, in table order (a span down rows covers them)."""
    order = list(st["rows"])
    if last not in st["rows"]:
        raise lib.DigaError(f"no row '{last}' in the table")
    i, j = order.index(row), order.index(last)
    if j <= i:
        raise lib.DigaError(f"'through {last}': name a row below {row}")
    return order[i + 1:j + 1]


def rows_of(st: dict, spec: str) -> list[str]:
    order = list(st["rows"])
    out = []
    for part in [p.strip() for p in str(spec).split(",") if p.strip()]:
        a, _, b = part.partition("..")
        for r in (a, b or a):
            if r not in st["rows"]:
                raise lib.DigaError(f"no row '{r}' in the table (its rows: {order[0]} … {order[-1]})" if order else f"no row '{r}'")
        i, j = order.index(a), order.index(b or a)
        if j < i:
            raise lib.DigaError(f"'{part}': the first row comes before the last")
        out += [r for r in order[i:j + 1] if r not in out]
    return out


def span_anchor(st: dict, row: str, cols: list[str], anchor: str | None = None, down: list[str] | None = None) -> str:
    """The column that holds a span's value: the one given, else the one covered cell that is filled. Refuses when the
    covered cells hold more than one value (they are separate printed values, not one) or none. A span down rows holds its
    value on its first row: the cells it covers on the lines below must be blank."""
    for r in down or []:
        held = [c for c in cols if (st["rows"].get(r, {}).get(c) or "").strip()]
        if held:
            raise lib.DigaError(f"{r}: {', '.join(held)} hold{'s' if len(held) == 1 else ''} {', '.join(repr(st['rows'][r][c]) for c in held)}: "
                                 f"a value printed once over {row} to {down[-1]} is held on {row} only, the cells below stay blank")
    cells = st["rows"][row]
    filled = [c for c in cols if (cells.get(c) or "").strip()]
    if anchor:
        others = [c for c in filled if c != anchor]
        if others:
            raise lib.DigaError(f"{row}: {', '.join(others)} also hold values ({', '.join(repr(cells[c]) for c in others)}): a span is ONE printed value")
        if not (cells.get(anchor) or "").strip():
            raise lib.DigaError(f"{row}/{anchor} is blank: a span holds a printed value")
        return anchor
    if len(filled) != 1:
        raise lib.DigaError(f"{row}: the cells {span_text(cols)} hold {len(filled)} values ({', '.join(repr(cells[c]) for c in filled) or 'none'}); "
                             "a span is one printed value over several columns, held in one of them")
    return filled[0]


# ---- proposing structure for an existing element (migration) ----------------------------------------------------------

_VOCAB: dict = {}
_WORD = re.compile(r"[^\W\d_]{2,}", re.U)


def _fold(w: str) -> str:
    import unicodedata
    w = unicodedata.normalize("NFKD", w.lower())
    return "".join(ch for ch in w if not unicodedata.combining(ch))


def book_vocab(slug: str) -> set:
    """Words the book is known to print: every recorded header cell, column name and typed label or text of the book (c113)."""
    from .element import all_elements
    if slug in _VOCAB:
        return _VOCAB[slug]
    v = set()
    for el in all_elements(slug):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        # every word typed in the book: heads, column names, and the labels and texts of every element (typed by agents, so spelled)
        texts = [h.get("text") or "" for h in st.get("header") or []] + [str(c.get("name") or "") for c in st["columns"]]
        texts += [str(x or "") for cells in st["rows"].values() for x in cells.values() if x and not str(x)[:1].isdigit()]
        for t in texts:
            v.update(_fold(w) for w in _WORD.findall(t.replace("_", " ")))
    _VOCAB[slug] = v
    return v


def head_reliability(cells: list[dict], vocab: set) -> dict:
    """How much of a head read from the page's words looks like words the book prints: {words, known, share, odd: [...]}. Letters in
    another script (an OCR engine's CJK guess) are never known. c113: Indisch p77 t18 read 'reeasoarr esu gou aapun somnbaa', '云'."""
    ws = [w for h in cells for w in _WORD.findall(str(h.get("text") or ""))]
    known = [w for w in ws if _fold(w) in vocab and re.fullmatch(r"[A-Za-zÀ-ɏ]+", w)]
    odd = [w for w in ws if w not in known]
    return {"words": len(ws), "known": len(known), "share": round(len(known) / len(ws), 2) if ws else None, "odd": odd[:12]}


HEAD_RELIABLE = 0.5       # under half of the words known to the book: the head read from the page is OCR garbage, not proposed


def _base_head_texts(st: dict, base_rd: dict | None) -> dict[str, str]:
    """Printed header text per current column id from the base reading's method['head_texts'], if present."""
    if not base_rd:
        return {}
    raw = (base_rd.get("method") or {}).get("head_texts")
    if not isinstance(raw, list) or not raw:
        return {}
    ids = [c["id"] for c in st["columns"]]
    id_set = set(ids)
    col_now = st.get("col_now") or {}
    base_cols = base_rd.get("columns") or []
    out: dict[str, str] = {}
    if base_cols and len(raw) <= len(base_cols):
        for bc, text in zip(base_cols, raw):
            cid = col_now.get(bc["id"], bc["id"])
            val = " ".join(str(text or "").split())
            if cid in id_set and val:
                out[cid] = val
    elif len(raw) == len(ids):
        for cid, text in zip(ids, raw):
            val = " ".join(str(text or "").split())
            if val:
                out[cid] = val
    return out


def _head_cells_from_texts(ids: list[str], head_map: dict[str, str], min_depth: int = 1) -> list[dict]:
    """Turn per-column printed head texts (optionally ' / '-separated top-to-bottom levels) into non-overlapping header cells."""
    parts: dict[str, list[str]] = {}
    for cid in ids:
        raw = head_map.get(cid)
        if not raw:
            continue
        segs = [s for s in (" ".join(p.split()) for p in raw.split(" / ")) if s]
        if segs:
            parts[cid] = segs
    if not parts:
        return []
    depth = max(min_depth, max(len(p) for p in parts.values()))
    cells: list[dict] = []
    for lv in range(1, depth + 1):
        i = 0
        while i < len(ids):
            cid = ids[i]
            segs = parts.get(cid)
            if not segs or lv > len(segs):
                i += 1
                continue
            text = segs[lv - 1]
            bottom = depth if lv == len(segs) else lv
            j = i + 1
            if depth > 1 and lv < len(segs):
                prefix = segs[:lv]
                while j < len(ids):
                    nsegs = parts.get(ids[j])
                    if nsegs and lv < len(nsegs) and nsegs[:lv] == prefix:
                        j += 1
                    else:
                        break
            cells.append({"text": text, "cols": ids[i:j], "levels": [lv, bottom]})
            i = j
    return cells


def _norm_head_text(text: str) -> str:
    """Fold case, accents, punctuation and whitespace for comparing printed header text."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(text or "")).lower()
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _head_cell_matches_head_texts(cell: dict, head_map: dict[str, str]) -> bool:
    """Whether a neighbour-copied header cell matches the base reading's head_texts over its column span."""
    if not head_map:
        return False
    cols = cell.get("cols") or []
    spans = [head_map[c] for c in cols if c in head_map]
    if not spans or len(spans) < len(cols):
        return False
    dn = _norm_head_text(cell.get("text") or "")
    if not dn:
        return False
    d_words = dn.split()

    def _span_matches(raw: str) -> bool:
        segs = [_norm_head_text(p) for p in raw.split(" / ")]
        full = _norm_head_text(raw)
        if dn == full or dn in segs:
            return True
        if dn.isdigit():
            return False
        if f" {dn} " in f" {full} ":
            return True
        if any(w.isdigit() for w in d_words):
            return False
        return any(all(w in set(seg.split()) for w in d_words) for seg in segs if seg)

    return all(_span_matches(s) for s in spans)


def _base_roles(st: dict, base_rd: dict | None, texts: list[str]) -> dict[str, str]:
    """Non-data row roles from the base reading's method['roles'] (dict by row id or list aligned to base rows),
    kept only for rows whose current text still matches the base reading."""
    if not base_rd:
        return {}
    raw = (base_rd.get("method") or {}).get("roles")
    base_rows = base_rd.get("rows") or []
    if not raw or not base_rows:
        return {}
    cand: dict[str, tuple[dict, str]] = {}
    if isinstance(raw, list):
        for br, role in zip(base_rows, raw):
            if isinstance(role, str) and role in ROLES and role != "data":
                cand[br["id"]] = (br, role)
    elif isinstance(raw, dict):
        for br in base_rows:
            role = raw.get(br["id"])
            if isinstance(role, str) and role in ROLES and role != "data":
                cand[br["id"]] = (br, role)
    if not cand:
        return {}
    ids = [c["id"] for c in st["columns"]]
    col_now = st.get("col_now") or {}
    out: dict[str, str] = {}
    for rid, cur in st["rows"].items():
        hit = cand.get(rid)
        if not hit:
            continue
        br, role = hit
        base_cells = {col_now.get(k, k): v for k, v in (br.get("cells") or {}).items()}
        cur_lbl = [str(cur.get(c) or "").strip() for c in texts]
        base_lbl = [str(base_cells.get(c) or "").strip() for c in texts]
        if any(base_lbl) and role not in (*HEADING, "head", "units"):
            matched = cur_lbl == base_lbl
        else:
            matched = [str(cur.get(c) or "").strip() for c in ids] == [str(base_cells.get(c) or "").strip() for c in ids]
        if matched:
            out[rid] = role
    return out


def _structure_crop_box(el, st: dict, side: dict | None) -> list[float] | None:
    """Compute a permille crop box covering the table body and its printed header."""
    cell_boxes: list[list[float]] = []
    hdr_boxes: list[list[float]] = []
    if side and not side.get("stale"):
        for c in side.get("cells") or []:
            b = c.get("box")
            if b and len(b) == 4 and b[2] > b[0] and b[3] > b[1]:
                cell_boxes.append([float(v) for v in b])
        for h in side.get("header") or []:
            b = h.get("box")
            if b and len(b) == 4 and b[2] > b[0] and b[3] > b[1]:
                hdr_boxes.append([float(v) for v in b])
    all_b = cell_boxes + hdr_boxes
    if all_b:
        return [
            max(0.0, min(b[0] for b in all_b) - 18.0),
            max(0.0, min(b[1] for b in all_b) - (20.0 if hdr_boxes else 95.0)),
            min(1000.0, max(b[2] for b in all_b) + 18.0),
            min(1000.0, max(b[3] for b in all_b) + 18.0),
        ]
    if hasattr(el, "region"):
        try:
            reg = el.region(st)[0]
            if reg and len(reg) == 4 and reg[2] > reg[0] and reg[3] > reg[1]:
                return [
                    max(0.0, float(reg[0])),
                    max(0.0, float(reg[1]) - 20.0),
                    min(1000.0, float(reg[2])),
                    min(1000.0, float(reg[3])),
                ]
        except Exception:          # noqa: BLE001
            pass
    return None


def _should_use_local_vlm(use_vlm: bool | None) -> bool:
    """Return whether structure proposal should query the local llama-server."""
    if use_vlm is False:
        return False
    if os.environ.get("DIGA_VLM_STRUCTURE", "").strip().lower() in ("0", "false", "off", "no"):
        return False
    if use_vlm is True:
        return True
    from . import readers
    return readers.is_custom(readers.default_reader("table"))


def propose_local_vlm(el, st: dict, side: dict | None = None) -> dict | None:
    """Query the live local llama-server for printed headers, row roles, and cell/brace spans."""
    ref = getattr(el, "ref", None)
    slug = getattr(ref, "slug", None)
    page = getattr(ref, "page", None)
    cols = st.get("columns") or []
    rows = st.get("rows") or {}
    if not slug or not isinstance(page, int) or not cols or not rows:
        return None

    from .models import diga_bridge, vlm_reader

    try:
        base_url, media_marker = diga_bridge.llama_server_props()
    except Exception:          # noqa: BLE001
        return None

    col_ids = [c["id"] for c in cols]
    row_ids = list(rows.keys())
    rows_mat = [
        [str((rows[rid] or {}).get(cid, "") or "") for cid in col_ids]
        for rid in row_ids
    ]
    crop_box = _structure_crop_box(el, st, side)
    try:
        img = diga_bridge.render_page_rgb(slug, page, dpi=200, box=crop_box)
        vlm = vlm_reader.DigaVLM.from_server(base_url, media_marker)
        pred = vlm.propose_structure(img, col_ids, rows_mat, row_ids=row_ids)
    except Exception:          # noqa: BLE001
        return None

    if not isinstance(pred, dict):
        return None
    if not (pred.get("header") or pred.get("roles") or pred.get("spans")):
        return None
    return pred


def _format_vlm_spans(st: dict, raw_spans: dict, existing_keys: set[tuple]) -> list[str]:
    """Validate local VLM span proposals against the table grid and format structure lines."""
    order = list(st["rows"])
    row_idx = {r: i for i, r in enumerate(order)}
    ids = [c["id"] for c in st["columns"]]
    id_set = set(ids)
    seen = set(existing_keys)
    for rid, ss in (st.get("spans") or {}).items():
        for s in ss:
            seen.add((rid, tuple(s.get("cols") or ()), tuple(s.get("down") or ())))

    out: list[str] = []
    for rid in order:
        for sp in raw_spans.get(rid) or []:
            if not isinstance(sp, dict):
                continue
            scols = [c for c in (sp.get("cols") or []) if c in id_set]
            if not scols:
                continue
            col_pos = [ids.index(c) for c in scols]
            if col_pos != list(range(col_pos[0], col_pos[0] + len(col_pos))):
                continue
            raw_down = [r for r in (sp.get("down") or []) if r in row_idx]
            down: list[str] = []
            if raw_down:
                try:
                    down = rows_down(st, rid, raw_down[-1])
                except lib.DigaError:
                    continue
            if len(scols) <= 1 and not down:
                continue
            key = (rid, tuple(scols), tuple(down))
            if key in seen:
                continue
            cand_anchor = sp.get("anchor") if sp.get("anchor") in scols else None
            try:
                resolved_anchor = span_anchor(st, rid, scols, anchor=cand_anchor, down=down or None)
            except lib.DigaError:
                try:
                    resolved_anchor = span_anchor(st, rid, scols, anchor=None, down=down or None)
                except lib.DigaError:
                    continue
            seen.add(key)
            align = sp.get("align") if sp.get("align") in ("centre", "left", "right") else None
            out.append(
                f"span {rid} {span_text(scols)}"
                + (f" {align}" if align else "")
                + (f" @{resolved_anchor}" if resolved_anchor != scols[0] else "")
                + (f" through {down[-1]}" if down else "")
                + "  # diga-vlm"
            )
    return out


def propose(
    el,
    st: dict,
    side: dict | None = None,
    hints: list[str] | None = None,
    head: dict | None = None,
    *,
    use_vlm: bool | None = None,
) -> list[str]:
    """A structure file proposed from the column names, the labels and the pinned boxes. Every line is a proposal for an agent
    to check against the page, edit and apply (`dig-a structure REF --apply FILE --seen …`); nothing is applied here."""
    cols = st["columns"]
    ids = [c["id"] for c in cols]
    texts = text_columns(st)
    base_rd: dict | None = None
    if st.get("base"):
        try:
            base_rd = el.reading(st["base"])
        except Exception:
            base_rd = None
    base_method = (base_rd or {}).get("method") or {}
    head_map = _base_head_texts(st, base_rd)
    reader_name = base_method.get("reader") or "base reading"
    vlm_pred = propose_local_vlm(el, st, side) if _should_use_local_vlm(use_vlm) else None
    vlm_header: list[dict] = []
    if not st.get("header") and vlm_pred and vlm_pred.get("header"):
        cand_hdr = [
            {"text": str(h["text"]).strip(), "cols": list(h["cols"]), "levels": list(h["levels"])}
            for h in vlm_pred["header"]
            if isinstance(h, dict) and str(h.get("text") or "").strip() and h.get("cols") and h.get("levels")
        ]
        if cand_hdr and not check_header(cand_hdr, cols):
            vlm_header = cand_hdr
    proposed_head: list[dict] = []
    out = [f"# structure proposed for {el.ref}@{st['version']}: check every line against the page, edit, then",
           f"#   dig-a structure {el.ref} --apply FILE --seen \"what the page shows\"",
           "# Header texts below come from column ids and names: replace each with the words printed (units too, e.g. 'mille fr.'),",
           "# add the lines the names do not show, delete what is not printed."]
    for h in hints or []:
        out.append(f"# hint: {h}")
    # header: read from the print (the words above the first row, their lines and x extents: pin.read_head); else from the base reading's head_texts or column ids
    if not st.get("header") and vlm_header and not (head and head.get("from") and head.get("cells")):
        out.append("# header proposed by local DigaVLM: check the words, the lines (^N) and the columns each cell stands over")
        for h in sorted(vlm_header, key=lambda h: (h["levels"][0], ids.index(h["cols"][0]))):
            out.append(format_header_line(h))
        proposed_head = list(vlm_header)
        bare = [c for c in ids if not any(c in h["cols"] for h in vlm_header)]
        if bare and head_map:
            bare_map = {c: head_map[c] for c in bare if c in head_map}
            if bare_map:
                extra = _head_cells_from_texts(ids, bare_map, min_depth=max(header_depth(vlm_header), 1))
                for h in extra:
                    out.append(format_header_line(h) + f"  # from {reader_name} head_texts")
                proposed_head.extend(extra)
                bare = [c for c in bare if c not in bare_map]
        if bare:
            out.append(f"# no printed head found over {', '.join(bare)}: add it if the page prints one")
    elif not st.get("header") and head and head.get("cells"):
        out.append(f"# header copied from {head['from']}, which has the same columns ({head.get('agrees', '')}): check it against this page"
                   if head.get("from") else
                   f"# header read from the page's words above the first row ({head['lines']} printed lines): check the words, "
                   "the lines (^N) and the columns each cell stands over")
        ids_order = [c["id"] for c in cols]
        unseen = dict(head.get("unseen") or {})
        if head.get("from") and head_map and unseen:
            for i in list(unseen):
                if isinstance(i, int) and 0 <= i < len(head["cells"]) and _head_cell_matches_head_texts(head["cells"][i], head_map):
                    unseen.pop(i, None)
        if head.get("from") and head.get("other_table"):
            out.append(f"# WARNING: {head['from']} is another printed table ({head['other_table']}) with the same column ids: its head may "
                       "not be this one's; check every cell")
        if head.get("from") and head.get("refused"):
            out.append(f"# WARNING: the words printed above this table do not match that head ({head['refused']}): it may be another table's; "
                       "the head read from the page is listed below it, commented")
        for i, h in sorted(enumerate(head["cells"]), key=lambda ih: (ih[1]["levels"][0], ids_order.index(ih[1]["cols"][0]))):
            out.append(format_header_line(h) + (f"  # at x {h['box'][0]:.0f}-{h['box'][2]:.0f}" if h.get("box") else "")
                       + (f"  # CHECK: the page reads here '{unseen[i][:80]}'" if i in unseen and unseen[i] else
                          "  # CHECK: no printed word found over these columns" if i in unseen else ""))
        proposed_head = list(head["cells"])
        if head.get("printed"):
            out.append("# the head read from the page's words above the first row:")
            for h in sorted(head["printed"], key=lambda h: (h["levels"][0], ids_order.index(h["cols"][0]) if h["cols"][0] in ids_order else 0)):
                out.append("# " + format_header_line(h))
        bare = [c for c in ids_order if not any(c in h["cols"] for h in head["cells"])]
        if bare and not head.get("from") and head_map:
            bare_map = {c: head_map[c] for c in bare if c in head_map}
            if bare_map:
                extra = _head_cells_from_texts(ids_order, bare_map, min_depth=max(header_depth(head["cells"]), 1))
                for h in extra:
                    out.append(format_header_line(h) + f"  # from {reader_name} head_texts")
                proposed_head.extend(extra)
                bare = [c for c in bare if c not in bare_map]
        if bare:
            out.append(f"# no printed head found over {', '.join(bare)}: add it if the page prints one")
    elif not st.get("header") and head_map:
        if head and head.get("why"):
            out.append(f"# header not read from the page: {head['why']}; drafted from {reader_name} head_texts instead")
        else:
            out.append(f"# header drafted from {reader_name} head_texts: check the words, the lines (^N) and the columns each cell stands over")
        proposed_head = _head_cells_from_texts(ids, head_map)
        for h in proposed_head:
            out.append(format_header_line(h))
        bare = [c for c in ids if not any(c in h["cols"] for h in proposed_head)]
        if bare:
            out.append(f"# no printed head found over {', '.join(bare)}: add it if the page prints one")
    elif not st.get("header"):
        if head and head.get("why"):
            out.append(f"# header not read from the page: {head['why']}; drafted from the column ids instead")
        groups, i = [], 0
        parts = [c["id"].split("_", 1) for c in cols]
        while i < len(cols):
            j = i
            if len(parts[i]) == 2 and cols[i]["id"] not in texts:
                while j + 1 < len(cols) and len(parts[j + 1]) == 2 and parts[j + 1][0] == parts[i][0] and cols[j + 1]["id"] not in texts:
                    j += 1
            groups.append((i, j))
            i = j + 1
        two = any(j > i for i, j in groups)
        # the names the base reading gave (before any rename): often the printed leaf heads ('British', 'Imported')
        base_cols = (base_rd or {}).get("columns") or []
        first_name = {ids[k]: base_cols[k].get("name") for k in range(len(ids)) if len(base_cols) == len(ids)}
        for i, j in groups:
            if j > i:
                out.append(f"^1 {parts[i][0]} = {ids[i]}..{ids[j]}")
                for k in range(i, j + 1):
                    name = cols[k].get("name") or ""
                    if not name or name == ids[k] or lib.slugify(name, "", 48) == ids[k]:
                        name = first_name.get(ids[k]) or ""
                    leaf = name if name and name != ids[k] else parts[k][1]
                    out.append(f"^2 {leaf} = {ids[k]}")
            else:
                name = cols[i].get("name") or ids[i]
                out.append(f"^1{'-2' if two else ''} {name} = {ids[i]}")
    else:
        out += [format_header_line(h) for h in st["header"]]
    # roles: what the rows look like (only rows that are not plain data lines), and what the arithmetic says: a line that is the sum
    # of the lines before it is a total, or a subtotal when a later total adds it in turn (Mulhall 'Europe', 'U. Kingdom'); its
    # label may print no word (French, Indisch M. / V. F. lines of a 'Totaal' block)
    sums = _arith_totals(st)
    doubt_totals = set(word_totals_to_look_at(st)) if st.get("roles") else set()
    reader_roles = _base_roles(st, base_rd, texts)
    vlm_roles: dict[str, dict] = {}
    for rid, rv in ((vlm_pred or {}).get("roles") or {}).items():
        if isinstance(rv, dict):
            rname = str(rv.get("role") or "").strip().lower()
            if rname in ROLES and rname != "data":
                vlm_roles[rid] = {"role": rname, "wide": bool(rv.get("wide"))}
    for rid in st["rows"]:
        if rid in st.get("roles", {}):
            r = st["roles"][rid]
            out.append(f"role {rid} {r['role']}" + (" wide" if r.get("wide") else "") + "  # recorded"
                       + ("; CHECK: its 'Total' reads as a kind or a name's second line here and no sum closes on it: data?"
                          if rid in doubt_totals else ""))
            continue
        role, wide = infer_role(st, rid, texts)
        label = " ".join((st["rows"][rid].get(c) or "").strip() for c in texts if (st["rows"][rid].get(c) or "").strip())
        rrole = reader_roles.get(rid)
        vrole = vlm_roles.get(rid)
        if role == "section":
            # a numbered heading ('026. —', '1.', 'a.', '(1) 038 — …' with its footnote key first) heads an item; capitals or an
            # unnumbered heading head a section (French c105: '(1) 038 —' was proposed a section)
            item = any(ITEM_HEAD.match(st["rows"][rid].get(c) or "") for c in texts)
            if item:
                out.append(f"role {rid} item{' wide' if wide else ''}  # no figures: '{label[:50]}'")
            elif vrole and vrole["role"] in ("section", "item", "note", "units", "head"):
                out.append(f"role {rid} {vrole['role']}{' wide' if (vrole['wide'] or wide) else ''}  # no figures; diga-vlm: '{' '.join(label.split())[:50]}'")
            elif rrole in ("item", "note", "units"):
                out.append(f"role {rid} {rrole}{' wide' if wide else ''}  # no figures; {reader_name}: '{' '.join(label.split())[:50]}'")
            else:
                out.append(f"role {rid} section{' wide' if wide else ''}  # no figures: '{label[:50]}'")
        elif rid in sums:
            kind, members = sums[rid]
            if kind == "total" and vrole and vrole["role"] in ("subtotal", "carried"):
                kind = vrole["role"]
            out.append(f"role {rid} {kind}  # the sum of {members[0]}..{members[-1]}" + (f"; label '{label[:30]}'" if label else "; no label printed"))
        elif role == "total":
            if vrole and vrole["role"] in ("subtotal", "carried", "mean"):
                out.append(f"role {rid} {vrole['role']}  # diga-vlm: '{label[:40]}'")
            else:
                out.append(f"role {rid} total  # label '{label[:40]}'")
        elif vrole:
            clean_label = " ".join(label.split())
            out.append(f"role {rid} {vrole['role']}{' wide' if vrole['wide'] else ''}  # diga-vlm" + (f": '{clean_label[:40]}'" if clean_label else ""))
        elif rrole:
            clean_label = " ".join(label.split())
            out.append(f"role {rid} {rrole}  # {reader_name}" + (f": '{clean_label[:40]}'" if clean_label else ""))
    # spans: a pinned figure whose box reaches past the right edge of its column's figures into a blank neighbour
    pin_spans: list[str] = []
    if side and not side.get("stale"):
        pin_spans = _propose_spans(st, side, texts, st.get("header") or proposed_head)
        out += pin_spans
    existing_span_keys: set[tuple] = set()
    for sl in pin_spans:
        sp_toks = sl.split()
        if len(sp_toks) >= 3 and sp_toks[0] == "span":
            existing_span_keys.add((sp_toks[1], tuple(col_range(cols, sp_toks[2])), ()))
    vlm_spans = _format_vlm_spans(st, (vlm_pred or {}).get("spans") or {}, existing_span_keys) if vlm_pred else []
    out += vlm_spans
    if not (side and not side.get("stale")):
        if side:
            out.append("# pin is stale (the element changed since it was pinned): dig-a pin REF, then propose again to see spans")
        elif not vlm_spans:
            out.append("# no pin: dig-a pin REF shows where each figure sits; a figure across two columns becomes a span proposal")
    # figures stored on one line of a gather's lines, the only one in their column there: held for the lines where the print sets them
    # once beside those lines (a mean at a brace's point); commented, to uncomment after a look at the page
    for x in lone_figures(st):
        out.append(f"# figure {x['row']} {x['col']} for {_ranges(x['rows'], st)}  # CHECK '{x['value']}' is printed once for these lines "
                   "(at a brace's point, between two lines)? the lines the brace encloses; 'of rA,rB' where it is taken over others (a "
                   "total line); then uncomment")
    return out


ITEM_HEAD = re.compile(r"^\s*(?:\(\d{1,2}\)\s*|\d{1,2}\)\s+)?(\d{1,4}(?:\s*(?:bis|ter|quater))?|[a-z]|[IVX]{1,4})\s*(?:[.)]|\s[—–-])\s*")


def _arith_totals(st: dict) -> dict[str, tuple[str, list[str]]]:
    """{row: ("total" | "subtotal", members)}: lines check:sum finds to be the sum of others (down the rows, holding in most columns,
    with the recorded roles set aside). A total that a later total adds in turn is a subtotal."""
    from . import checks
    bare = {**st, "roles": {}}
    try:
        rels = [r for r in checks.table_sums(bare) if r["axis"] == "rows" and r["of"] in ("lines", "blocks", "lines below")]
    except Exception:
        return {}
    rels = [r for r in rels if r["comparable"] and r["matches"] / r["comparable"] >= 0.75 and r["matches"] >= 2]
    tot = {r["total"]: r["members"] for r in rels}
    inner = {m for r in rels for m in r["members"] if m in tot}
    return {t: ("subtotal" if t in inner else "total", ms) for t, ms in tot.items()}


def _propose_spans(st: dict, side: dict, texts: list[str], head: list[dict] = ()) -> list[str]:
    """Spans where the pinned box shows a figure across a printed rule: a figure whose box runs over a vertical rule of the table
    (the rule between 'au brut' and 'au net', printed in other blocks and broken where the figure stands) into a blank neighbour.
    Without rules found (side["rules_x"], from the scan) nothing is proposed: a figure set flush right in a wide column is not a
    span (French c104: 1-2 digit figures in 'au net' were proposed as spans into the next column)."""
    ids = [c["id"] for c in st["columns"]]
    cells = {(c["row"], c["col"]): c for c in side["cells"]}
    traced = [c for c in side["cells"] if c["status"] in ("traced", "near") and c["col"] not in texts and c.get("box")]
    rules = side.get("rules_x") or []
    cen = {}
    for col in ids:
        xs = sorted((c["box"][0] + c["box"][2]) / 2 for c in traced if c["col"] == col)
        if len(xs) >= 3:
            cen[col] = xs[len(xs) // 2]
    out = []
    for c in traced:
        col, rid = c["col"], c["row"]
        k = ids.index(col) if col in ids else -1
        if k < 0 or col not in cen or rid not in st["rows"]:
            continue
        x0, x1 = c["box"][0], c["box"][2]
        # centred on the rule: a figure set flush against a rule (its box often takes in the rule's ink) only reaches it; a single
        # digit is too narrow to tell
        mid = (x0 + x1) / 2
        across = [r for r in rules if abs(r - mid) < max(1.0, 0.2 * (x1 - x0))] if len(re.sub(r"\D", "", st["rows"][rid].get(col) or "")) >= 2 else []
        if not across:
            continue
        rx = across[0]
        j = k + 1 if rx > cen[col] else k - 1
        if j < 1 or j >= len(ids) or ids[j] in texts or (st["rows"][rid].get(ids[j]) or "").strip():
            continue
        a_, b_ = sorted((k, j))
        if any(len(h["cols"]) >= 2 and (ids[a_] in h["cols"]) != (ids[b_] in h["cols"]) for h in head):
            continue        # the rule parts two groups of the head (QUANTITÉS | VALEURS): a figure is not printed across it
        out.append(f"span {rid} {ids[a_]}..{ids[b_]} centre  # '{st['rows'][rid].get(col)}' at x {x0:.1f}-{x1:.1f} runs over the rule at x {rx:.1f}")
    # a figure no word traced, between rows whose figures in that column are spans, is probably one too: said, for a look
    found = {(l.split()[1], l.split()[2]) for l in out}
    order = list(st["rows"])
    for i, rid in enumerate(order[1:-1], 1):
        for (r, cc) in list(found):
            col, nxt = cc.split("..")
            if r != order[i - 1] or (rid, cc) in found or (order[i + 1], cc) not in found:
                continue
            cell = cells.get((rid, col)) or {}
            if (st["rows"][rid].get(col) or "").strip() and not (st["rows"][rid].get(nxt) or "").strip() and cell.get("status") not in ("traced", "near"):
                out.append(f"span {rid} {cc} centre  # '{st['rows'][rid].get(col)}' not traced to a word; the rows above and below are spans: look")
    return sorted(out, key=lambda l: (order.index(l.split()[1]), l))
