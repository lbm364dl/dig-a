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

import re

from . import lib

ROLES = ("section", "item", "data", "subtotal", "total", "carried", "note", "units", "head")
NOT_DATA = ("note", "units", "head")       # roles of a line that holds no figure of the table: sums, figure checks and exports skip it
HEADING = ("section", "item")
ALIGN = {"centre": "centre", "center": "centre", "c": "centre", "left": "left", "l": "left", "right": "right", "r": "right"}

ROLE_PREFIX = re.compile(r"^\{\s*(?P<role>" + "|".join(ROLES) + r")(?P<wide>\s+wide)?\s*\}\s*")
_SPAN_OPT = r"(?:span\s*=?\s*\d+|down\s*=?\s*\d+|centre|center|left|right|c|l|r|@\d+)"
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
        else:
            out["align"] = ALIGN.get(t.lower())
    return out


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
    return "{" + ",".join(parts) + "}"
HEADER_LINE = re.compile(r"^\^(?P<top>\d+)(?:-(?P<bottom>\d+))?\s+(?P<rest>.*)$")
TOTAL_LABEL = re.compile(r"^\s*(?:(?:grand\s+total|total|totaal|totaux|totale|summa|ensemble)\b|tot\.)", re.I)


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
    if m and 1 <= int(m.group(1)) <= len(ids):
        return ids[int(m.group(1)) - 1]
    return None


def col_range(columns: list[dict], spec: str) -> list[str]:
    """'a..b' or 'a' -> the column ids from a to b in table order. Refuses a name it cannot find or a range that runs back."""
    ids = [c["id"] for c in columns]
    a, _, b = spec.strip().partition("..")
    ca, cb = resolve_column(a.strip(), columns), resolve_column((b or a).strip(), columns)
    if ca is None or cb is None:
        raise lib.FolioError(f"no column '{a if ca is None else b}' (columns: {', '.join(ids)})")
    i, j = ids.index(ca), ids.index(cb)
    if j < i:
        raise lib.FolioError(f"'{spec}' runs backwards: name the left column first")
    return ids[i:j + 1]


def span_text(cols: list[str]) -> str:
    return cols[0] if len(cols) == 1 else f"{cols[0]}..{cols[-1]}"


# ---- header --------------------------------------------------------------------------------------------------------

def parse_header_line(line: str, columns: list[dict]) -> dict:
    """'^1 COMMERCE GÉNÉRAL = cg_brut..cg_val' -> {"text", "cols": [first..last], "levels": [top, bottom]}."""
    m = HEADER_LINE.match(line.strip())
    if not m:
        raise lib.FolioError(f"a header line is '^N text = first..last' (or '^N-M …' for a cell over several header lines): '{line.strip()[:60]}'")
    text, sep, spec = m.group("rest").rpartition("=")
    if not sep or not spec.strip():
        raise lib.FolioError(f"a header line needs '= column' or '= first..last' at its end: '{line.strip()[:60]}'")
    top = int(m.group("top"))
    bottom = int(m.group("bottom") or top)
    if top < 1 or bottom < top:
        raise lib.FolioError(f"header lines count from 1 at the top, the first not below the second: '{line.strip()[:60]}'")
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

def text_columns(st: dict) -> list[str]:
    """The label column and any column that mostly holds words (French 'pays' beside 'taux', Indisch 'sex')."""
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


def below(st: dict) -> dict[tuple, tuple]:
    """{(row, col): (anchor row, span)} for the cells a span DOWN rows covers on the lines below its anchor row."""
    out = {}
    for rid, spans in st.get("spans", {}).items():
        for s in spans:
            for r in s.get("down") or []:
                for c in s["cols"]:
                    out[(r, c)] = (rid, s)
    return out


def infer_role(st: dict, rid: str, texts: list[str] | None = None) -> tuple[str, bool]:
    """A role guessed from the row alone: (role, label spans the width). Only used where nothing is recorded."""
    texts = texts if texts is not None else text_columns(st)
    cells = st["rows"][rid]
    cov = covered(st)
    vals = [c["id"] for c in st["columns"] if c["id"] not in texts]
    filled = [c for c in vals if (cells.get(c) or "").strip() or (rid, c) in cov]
    words = " ".join((cells.get(c) or "").strip() for c in texts if (cells.get(c) or "").strip())
    if not filled:
        return ("section" if words else "data"), bool(words)
    if any(TOTAL_LABEL.match((cells.get(c) or "")) for c in texts):
        return "total", False
    return "data", False


def roles(st: dict) -> dict[str, dict]:
    """Every row's role: {rid: {role, wide, recorded}}: what was recorded, else what the row looks like."""
    texts = text_columns(st)
    out = {}
    for rid in st["rows"]:
        r = st.get("roles", {}).get(rid)
        if r:
            out[rid] = {"role": r["role"], "wide": bool(r.get("wide")), "recorded": True}
        else:
            role, wide = infer_role(st, rid, texts)
            out[rid] = {"role": role, "wide": wide, "recorded": False}
    return out


# ---- the faithful form ---------------------------------------------------------------------------------------------

def has_structure(st: dict) -> bool:
    return bool(st.get("header") or st.get("roles") or st.get("spans"))


def printed_cells(st: dict, rid: str) -> list[dict]:
    """A row as printed, left to right: {"cols": [...], "value"} per cell, a span as one cell (with its alignment)."""
    cells = st["rows"][rid]
    spans = {s["cols"][0]: s for s in st.get("spans", {}).get(rid, [])}
    under = {s["cols"][0]: (a, s) for (r, c), (a, s) in below(st).items() if r == rid}
    out, skip = [], set()
    for c in [x["id"] for x in st["columns"]]:
        if c in skip:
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
    return {
        "columns": [{"id": c["id"], "name": c.get("name")} for c in st["columns"]],
        "header": [dict(h) for h in st.get("header", [])],
        "header_tree": tree(st.get("header", []), st["columns"]),
        "leaf_heads": leaf_paths(st.get("header", []), st["columns"]),
        "rows": [{"id": rid, **rl[rid], "cells": printed_cells(st, rid), **({"head": up[rid]} if rid in up else {})} for rid in st["rows"]],
        **({"head_rows": [{"row": h, **v} for h, v in hr.items()]} if hr else {}),
        "spans": [{"row": rid, "cols": s["cols"], "anchor": s["anchor"], "value": st["rows"][rid].get(s["anchor"], ""), "align": s.get("align"),
                   **({"rows": [rid] + [r for r in s["down"] if r in st["rows"]]} if s.get("down") else {})}
                  for rid, ss in st.get("spans", {}).items() if rid in st["rows"] for s in ss],
        "note": ("rows[].role is recorded where recorded is true and inferred from the row otherwise; a span is one printed value "
                 "over the columns it lists and down the rows it lists (a brace, a figure printed once for several lines), held in "
                 "the grid once, at its anchor column of its first row: it is not a value of that column or that line alone; a "
                 "printed cell with 'under' is covered by the span held on that row"
                 + ("; a row with role head prints column heads inside the table: it is no data line, and each row naming it "
                    "under 'head' reads its texts (head_rows) as its column heads" if hr else "")),
    }


# ---- showing -------------------------------------------------------------------------------------------------------

ROLE_TAG = {"section": "sect", "item": "item", "data": "", "subtotal": "sub", "total": "tot", "carried": "carr", "note": "note", "units": "unit",
            "head": "head"}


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
    return out


# ---- structure files: parse ------------------------------------------------------------------------------------------

def parse_structure(text: str, st: dict) -> dict:
    """A structure file -> {"header": [cells] or None, "roles": [(row, role|None, wide)], "spans": [(row, cols, align, anchor, down)],
    "nospans": [(row, col)]}. Lines: '^…' header cells, 'role rNNN ROLE [wide]' ('-' clears), 'span rNNN a..b [align] [@anchor]',
    'nospan rNNN col'. A line starting with '#' and anything after two spaces and '#' are comments."""
    header, rl, sp, nosp = [], [], [], []
    for k, raw in enumerate(text.splitlines(), 1):
        line = re.split(r"\s{2,}#", raw)[0].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("^"):
            header.append(parse_header_line(line, st["columns"]))
            continue
        toks = line.split()
        kind = toks[0]
        if kind in ("role", "span", "nospan") and len(toks) >= 3 and toks[1] not in st["rows"]:
            raise lib.FolioError(f"line {k}: no row '{toks[1]}' in the table")
        if kind == "role" and len(toks) in (3, 4):
            role = None if toks[2] == "-" else toks[2]
            if role is not None and role not in ROLES:
                raise lib.FolioError(f"line {k}: role is one of {', '.join(ROLES)} (or - to clear), not '{toks[2]}'")
            if len(toks) == 4 and toks[3] != "wide":
                raise lib.FolioError(f"line {k}: after the role only 'wide' may follow")
            rl.append((toks[1], role, len(toks) == 4))
        elif kind == "span" and len(toks) >= 3:
            cols = col_range(st["columns"], toks[2])
            align, anchor, down = None, None, []
            rest = toks[3:]
            if "through" in rest:
                k2 = rest.index("through")
                if k2 + 1 >= len(rest):
                    raise lib.FolioError(f"line {k}: 'through' needs the last row the value is printed down to")
                down = rows_down(st, toks[1], rest[k2 + 1])
                rest = rest[:k2] + rest[k2 + 2:]
            for t in rest:
                if t.startswith("@"):
                    anchor = resolve_column(t[1:], st["columns"])
                    if anchor not in cols:
                        raise lib.FolioError(f"line {k}: the anchor {t[1:]} is not among the columns {span_text(cols)}")
                elif t.lower() in ALIGN:
                    align = ALIGN[t.lower()]
                else:
                    raise lib.FolioError(f"line {k}: '{t}' is neither an alignment (centre, left, right), @anchor nor 'through rNNN'")
            sp.append((toks[1], cols, align, anchor, down))
        elif kind == "nospan" and len(toks) == 3:
            c = resolve_column(toks[2], st["columns"])
            if c is None:
                raise lib.FolioError(f"line {k}: no column '{toks[2]}'")
            nosp.append((toks[1], c))
        else:
            raise lib.FolioError(f"line {k}: not a structure line ('^N text = a..b', 'role rNNN ROLE [wide]', 'span rNNN a..b [centre] [through rMMM]', 'nospan rNNN col'): '{line[:60]}'")
    return {"header": header or None, "roles": rl, "spans": sp, "nospans": nosp}


def rows_down(st: dict, row: str, last: str) -> list[str]:
    """The rows below `row` through `last`, in table order (a span down rows covers them)."""
    order = list(st["rows"])
    if last not in st["rows"]:
        raise lib.FolioError(f"no row '{last}' in the table")
    i, j = order.index(row), order.index(last)
    if j <= i:
        raise lib.FolioError(f"'through {last}': name a row below {row}")
    return order[i + 1:j + 1]


def span_anchor(st: dict, row: str, cols: list[str], anchor: str | None = None, down: list[str] | None = None) -> str:
    """The column that holds a span's value: the one given, else the one covered cell that is filled. Refuses when the
    covered cells hold more than one value (they are separate printed values, not one) or none. A span down rows holds its
    value on its first row: the cells it covers on the lines below must be blank."""
    for r in down or []:
        held = [c for c in cols if (st["rows"].get(r, {}).get(c) or "").strip()]
        if held:
            raise lib.FolioError(f"{r}: {', '.join(held)} hold{'s' if len(held) == 1 else ''} {', '.join(repr(st['rows'][r][c]) for c in held)}: "
                                 f"a value printed once over {row} to {down[-1]} is held on {row} only, the cells below stay blank")
    cells = st["rows"][row]
    filled = [c for c in cols if (cells.get(c) or "").strip()]
    if anchor:
        others = [c for c in filled if c != anchor]
        if others:
            raise lib.FolioError(f"{row}: {', '.join(others)} also hold values ({', '.join(repr(cells[c]) for c in others)}): a span is ONE printed value")
        if not (cells.get(anchor) or "").strip():
            raise lib.FolioError(f"{row}/{anchor} is blank: a span holds a printed value")
        return anchor
    if len(filled) != 1:
        raise lib.FolioError(f"{row}: the cells {span_text(cols)} hold {len(filled)} values ({', '.join(repr(cells[c]) for c in filled) or 'none'}); "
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


def propose(el, st: dict, side: dict | None = None, hints: list[str] | None = None, head: dict | None = None) -> list[str]:
    """A structure file proposed from the column names, the labels and the pinned boxes. Every line is a proposal for an agent
    to check against the page, edit and apply (`dig-a structure REF --apply FILE --seen …`); nothing is applied here."""
    cols = st["columns"]
    ids = [c["id"] for c in cols]
    texts = text_columns(st)
    out = [f"# structure proposed for {el.ref}@{st['version']}: check every line against the page, edit, then",
           f"#   dig-a structure {el.ref} --apply FILE --seen \"what the page shows\"",
           "# Header texts below come from column ids and names: replace each with the words printed (units too, e.g. 'mille fr.'),",
           "# add the lines the names do not show, delete what is not printed."]
    for h in hints or []:
        out.append(f"# hint: {h}")
    # header: read from the print (the words above the first row, their lines and x extents: pin.read_head); else from the ids
    if not st.get("header") and head and head.get("cells"):
        out.append(f"# header copied from {head['from']}, which has the same columns ({head.get('agrees', '')}): check it against this page"
                   if head.get("from") else
                   f"# header read from the page's words above the first row ({head['lines']} printed lines): check the words, "
                   "the lines (^N) and the columns each cell stands over")
        ids_order = [c["id"] for c in cols]
        unseen = head.get("unseen") or {}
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
        if head.get("printed"):
            out.append("# the head read from the page's words above the first row:")
            for h in sorted(head["printed"], key=lambda h: (h["levels"][0], ids_order.index(h["cols"][0]) if h["cols"][0] in ids_order else 0)):
                out.append("# " + format_header_line(h))
        bare = [c for c in ids_order if not any(c in h["cols"] for h in head["cells"])]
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
        try:
            base_cols = el.reading(st["base"])["columns"]
        except Exception:
            base_cols = []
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
    for rid in st["rows"]:
        if rid in st.get("roles", {}):
            r = st["roles"][rid]
            out.append(f"role {rid} {r['role']}" + (" wide" if r.get("wide") else "") + "  # recorded")
            continue
        role, wide = infer_role(st, rid, texts)
        label = " ".join((st["rows"][rid].get(c) or "").strip() for c in texts if (st["rows"][rid].get(c) or "").strip())
        if role == "section":
            # a numbered heading ('026. —', '1.', 'a.', '(1) 038 — …' with its footnote key first) heads an item; capitals or an
            # unnumbered heading head a section (French c105: '(1) 038 —' was proposed a section)
            item = any(ITEM_HEAD.match(st["rows"][rid].get(c) or "") for c in texts)
            out.append(f"role {rid} {'item' if item else 'section'}{' wide' if wide else ''}  # no figures: '{label[:50]}'")
        elif rid in sums:
            kind, members = sums[rid]
            out.append(f"role {rid} {kind}  # the sum of {members[0]}..{members[-1]}" + (f"; label '{label[:30]}'" if label else "; no label printed"))
        elif role == "total":
            out.append(f"role {rid} total  # label '{label[:40]}'")
    # spans: a pinned figure whose box reaches past the right edge of its column's figures into a blank neighbour
    if side and not side.get("stale"):
        out += _propose_spans(st, side, texts, st.get("header") or (head or {}).get("cells") or [])
    elif side:
        out.append("# pin is stale (the element changed since it was pinned): dig-a pin REF, then propose again to see spans")
    else:
        out.append("# no pin: dig-a pin REF shows where each figure sits; a figure across two columns becomes a span proposal")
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
