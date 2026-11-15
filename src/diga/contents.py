"""R71: contents pages, lists of tables and indexes understood as what they are: the book describing its own structure
(docs/contents.md).

A contents element stays a table of three printed columns, `label` (the number or letter printed before the title), `title` (as
printed, with markup) and `page` (the printed page number or numbers), so show, pin, coverage and export work on it as on any table.
What each printed line is, is kept beside the cells, on the reading's rows (`line`: {role, level, leaders}) and, when someone
corrects it, as an `entry` event (`dig-a contents REF/ROW --as ROLE --level LEVEL`):

  role    title, column-head, entry, continuation, note, footnote, running-head, page-number, signature, other
  level   (entries) part, chapter, section, subsection, group, table, subtable, figure, appendix, term, subterm, other

Leader dots are not content: a line only notes that they are printed (`leaders`).

Derived when asked, nothing stored:
  entries   every line with its role and, for entries, level, pages and parent (the nearest entry before it of a higher level)
  links     each printed page number as the pdf page that prints it (anchors.jsonl and the pages a glance saw; an offset is carried
            only between two seen pages that agree, or past the last one, never across another series or a gap), and for a table
            or figure the element on that page that names it; a link that cannot be made says why
  problems  the link check: a list that runs backwards, a page that holds another table, a page cell that is not a number, a table
            with no page where the others print one
  tree      the entries nested by level, for the viewer
"""
from __future__ import annotations

import re

from . import lib
from . import markup as M

ROLES = ("title", "column-head", "entry", "continuation", "note", "footnote", "running-head", "page-number", "signature", "other")
LEVELS = ("part", "chapter", "section", "subsection", "group", "table", "subtable", "figure", "appendix", "term", "subterm", "other")
RANK = {"part": 0, "chapter": 1, "section": 2, "appendix": 2, "subsection": 3, "group": 4, "table": 5, "figure": 5, "subtable": 6,
        "term": 7, "subterm": 8, "other": 9}
FURNITURE = ("running-head", "page-number", "signature")
COLUMNS = [{"id": "label", "name": "label"}, {"id": "title", "name": "title"}, {"id": "page", "name": "page"}]
LAYOUT = "contents-1"
ID_RX = re.compile(r"^(contents?|toc|index|reg|register|inhoud|sommaire|table-?des-?mati|list-?of-?tables|lot)(\d+|[-_].*)?$", re.I)
# the element's name is the page's own title ("Contents", "Index (continued)"), not a table that starts with the word ("Index numbers of …")
NAME_RX = re.compile(r"^\s*(contents|table of contents|index|register|inhoud|sommaire|table des mati[eè]res|list of tables)\s*($|[(,.:;·—–-])", re.I)
_ALIAS = {"heading": "entry", "header": "running-head", "running head": "running-head", "column-header": "column-head",
          "caption": "title", "page number": "page-number", "folio": "page-number"}

PROMPT = """
Return only JSON: {"lines": [...], "notes": "..."}.

This page is a table of contents, a list of tables or an index. Give every printed line of it, in reading order: where the page prints
its list in several columns side by side, read the first column down to its foot, then the next column, and so on.
Each item is {"role": ROLE, "level": LEVEL, "label": "...", "title": "...", "page": "...", "extra": {...}, "leaders": true or false, "box_2d": [ymin, xmin, ymax, xmax]}.
ROLE is one of:
  title (the page's own title: "TABLE OF CONTENTS", "INDEX", "LIST OF TABLES"),
  column-head (a word printed over a column of the list: "Page", "No.", "Table"; one item each time it is printed),
  entry (a line that names something in the book: a part, chapter or section heading, a group heading, a table, an index term; with or without a page number),
  continuation (a heading printed again where the list carries on in the next column or page, e.g. "CHAPTER II (continued)"),
  note (a line that explains the list), footnote (a note at the foot of the page),
  running-head (the line at the top naming the book or section), page-number (the page's own printed number, e.g. "iii"), signature, other.
LEVEL (for entries; "" for the rest) is one of: part, chapter, section, subsection, group (an unnumbered heading that gathers the entries below
it), table, subtable (a lettered part of a numbered table: A, B), figure, appendix, term (an index term), subterm (a term set in under
another), other. Entries printed alike (same type, same indent) get the same level: a heading printed like the section headings is a
section even when it carries a page number.
"label": the number or letter printed apart, before the title, in a column of its own ("6", "74A", "B"), "" if none. A number that is
part of the heading's words ("SECTION III - CROPS", "CHAPTER IV") stays in the title and the label is "".
"title": the words as printed, marks such as * kept (write a printed asterisk as \\*). An entry printed over two lines is ONE item, its
lines joined with a space (a word broken by a hyphen at the line end joined).
"page": the page number printed for it, as printed ("32", "iii"); several as printed ("12, 45-47"); "" if none.
"extra": only when the list prints another column besides these (a former number, a date, a second page number): its value for this
line under the column's printed head, e.g. {"Former No.": "12"}; the same head on every line. Leave "extra" out when there is none.
"leaders": true when a row of dots or dashes runs from the title to the page number. Never write the dots themselves.
A brace that joins two labels to one title: one entry, the labels as printed with " / " between them ("102A / B").
"box_2d": where the item stands in the image, [ymin, xmin, ymax, xmax] in thousandths of the image height and width (0 to 1000).
{MARKUP}"""


# ---- reading -------------------------------------------------------------------------------------------------------------------

def _clean(v) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


def table_role(role: str, level: str | None, page: str) -> str | None:
    """The line's role as a table row (structure.ROLES), so the table tools read a contents page rightly: a heading with no page
    number is a section, a line that is not an entry is a note; an entry with its page is a data row (no role recorded)."""
    if role == "entry":
        return None if page else "section"
    return "note"


def parse_answer(got: dict, region=None) -> tuple[list[dict], list[dict], dict]:
    """The model's answer as (columns, rows, counts); a row is {id, cells: {label, title, page}, line: {role, level?, leaders?},
    role? (its role as a table row), marked?, box?}."""
    from .blocks import page_box
    items = got.get("lines") or got.get("entries") or got.get("rows")
    if not isinstance(items, list) or not items:
        raise lib.FolioError("the model returned no lines for this contents page")
    rows, roles, levels = [], {}, {}
    extra: dict[str, dict] = {}       # other printed columns: id -> {id, name (the printed head)}
    for it in items:
        if not isinstance(it, dict):
            it = {"role": "other", "title": str(it)}
        role = _clean(it.get("role")).lower().replace("_", "-") or "entry"
        role = _ALIAS.get(role, role)
        if role not in ROLES:
            role = "other"
        cells, marked = {}, {}
        for c in ("label", "title", "page"):
            m = _clean(it.get(c))
            p = M.plain(m) if m else ""
            cells[c] = p
            if m and p != m:
                marked[c] = m
        for head, val in (it.get("extra") or {}).items() if isinstance(it.get("extra"), dict) else ():
            cid = lib.slugify(str(head), "x", 20).replace("-", "_")
            if cid in ("label", "title", "page"):
                cid += "_2"
            extra.setdefault(cid, {"id": cid, "name": _clean(head)})
            m = _clean(val)
            cells[cid] = M.plain(m) if m else ""
            if m and cells[cid] != m:
                marked[cid] = m
        if not any(cells.values()):
            continue
        line = {"role": role}
        if role == "entry":
            lv = _clean(it.get("level")).lower()
            line["level"] = lv if lv in LEVELS else "other"
            levels[line["level"]] = levels.get(line["level"], 0) + 1
        if it.get("leaders") is True or str(it.get("leaders")).lower() == "true":
            line["leaders"] = True
        row = {"id": f"r{len(rows) + 1:03d}", "cells": cells, "line": line}
        tr = table_role(role, line.get("level"), cells["page"])
        if tr:
            row.update(role=tr, wide=True)
        if marked:
            row["marked"] = marked
        bx = page_box(it.get("box_2d") or it.get("box"), region)
        if bx:
            row["box"] = bx
        rows.append(row)
        roles[role] = roles.get(role, 0) + 1
    for r in rows:                    # every line has every column, in the print's order: label, the other columns, title, page
        r["cells"] = {c: r["cells"].get(c, "") for c in ("label", *extra, "title", "page")}
    cols = [dict(COLUMNS[0]), *extra.values(), dict(COLUMNS[1]), dict(COLUMNS[2])]
    return cols, rows, {"roles": roles, "levels": levels, "leaders": sum(1 for r in rows if r["line"].get("leaders"))}


def read(reader: str, slug: str, page: int, box=None, hint: str | None = None) -> tuple[list[dict], list[dict], dict, str | None]:
    """Ask a vision model for the page's lines: (columns, rows, method, notes)."""
    from . import readers
    got, method = readers.ask_page(reader, slug, page, PROMPT, box, hint)
    cols, rows, counts = parse_answer(got, box)
    method.update(layout=LAYOUT, prompt_version=readers.PROMPT_VERSION, **counts)
    return cols, rows, method, got.get("notes") or None


# ---- what an element is, and what its lines are ----------------------------------------------------------------------------------

def _base(el, st: dict) -> dict:
    try:
        return el.reading(st["base"]) if st.get("base") else {}
    except Exception:          # noqa: BLE001
        return {}


def is_contents(el, st: dict | None = None) -> bool:
    """A contents page, list of tables, register or index: by its id (`contents`, `index`, `reg` …), its name, or a contents reading."""
    if ID_RX.match(el.ref.element):
        return True
    if st is None:
        return False
    return bool(NAME_RX.match(st.get("name") or "")) or (_base(el, st).get("method") or {}).get("layout") == LAYOUT


def which(ents: list[dict]) -> str:
    """`contents` (a list in the book's page order) or `index` (a list in another order, alphabetical as a rule), told by the list
    itself: its page numbers, series by series, go back more than now and then. Never by the element's name: a register may be either."""
    steps = back = 0
    last: dict = {}
    for e in ents:
        if e.get("role") != "entry" or not e.get("pages"):
            continue
        n = lib.page_number(e["pages"][0])
        if not n:
            continue
        if n[0] in last:
            steps += 1
            back += n[1] < last[n[0]]
        last[n[0]] = n[1]
    return "index" if steps >= 4 and back > 0.2 * steps else "contents"


def lines(el, st: dict, events: list[dict] | None = None) -> dict[str, dict]:
    """{row: {role, level?, leaders?, from}} for the rows as they stand: what the base reading says of each line, then the `entry`
    events recorded since that reading became the base."""
    out = {}
    for r in _base(el, st).get("rows") or []:
        if r.get("line") and r["id"] in st["rows"]:
            out[r["id"]] = {**r["line"], "from": "reading"}
    read = dict(out)
    since = 0
    events = el.events() if events is None else events
    for ev in events:
        if ev["event"] in ("reading", "adopt") and ev.get("reading") == st.get("base"):
            since = ev["n"]
    for ev in events:
        if ev["event"] != "entry" or ev["n"] < since or ev["row"] not in st["rows"]:
            continue
        if ev.get("role"):
            v = {"role": ev["role"], "from": "event"}
            if ev["role"] == "entry":
                v["level"] = ev.get("level") or (out.get(ev["row"]) or {}).get("level") or "other"
            if (out.get(ev["row"]) or {}).get("leaders"):
                v["leaders"] = True
            out[ev["row"]] = v
        elif ev["row"] in read:            # taken back: what the reading says stands again
            out[ev["row"]] = read[ev["row"]]
        else:
            out.pop(ev["row"], None)
    return out


def set_line(el, row: str, role: str | None, level: str | None, by: str, reason: str | None = None) -> dict:
    """Record what a printed line is (role None: back to what the reading says)."""
    st = el.state()
    if row not in st["rows"]:
        raise lib.FolioError(f"{el.ref} has no row '{row}'")
    if role is not None and role not in ROLES:
        raise lib.FolioError(f"a contents line is one of {', '.join(ROLES)}, not '{role}'")
    if level is not None and level not in LEVELS:
        raise lib.FolioError(f"a level is one of {', '.join(LEVELS)}, not '{level}'")
    if level and role != "entry":
        raise lib.FolioError("only an entry has a level")
    return el._append("entry", by, row=row, role=role, level=level if role == "entry" else None, reason=reason)


def structured(el, st: dict, ln: dict | None = None) -> bool:
    """Understood as contents: at least one line is an entry with a level."""
    ln = lines(el, st) if ln is None else ln
    return any(v.get("role") == "entry" and v.get("level") for v in ln.values())


# ---- entries -----------------------------------------------------------------------------------------------------------------

def _cols(st: dict) -> tuple[str | None, str | None, str | None]:
    """(label, title, page) columns: by id or name, else by what they hold (a plain register read with its own column names)."""
    ids = [c["id"] for c in st["columns"]]
    names = {c["id"]: (c.get("name") or "").strip().lower() for c in st["columns"]}

    def find(*want):
        for w in want:
            for i in ids:
                if i == w or names[i] == w:
                    return i
        return None
    page = find("page", "pages", "p") or (ids[-1] if len(ids) > 1 else None)
    words = {i: sum(len(re.sub(r"[^A-Za-z]", "", (c.get(i) or ""))) for c in st["rows"].values()) for i in ids if i != page}
    title = find("title", "text") or \
        (max(words, key=lambda i: (words[i], -ids.index(i))) if words and max(words.values()) > 0 else (ids[1] if len(ids) > 2 else ids[0] if ids else None))
    label = find("label", "no", "nr", "no.", "number") or \
        (ids[ids.index(title) - 1] if title in ids and ids.index(title) > 0 and ids[ids.index(title) - 1] != page else None)
    return label, title, page


def pages_of(text: str) -> list[str]:
    """The printed page numbers a page cell gives, the first of each range: '12, 45-47' -> ['12', '45']."""
    out = []
    for part in re.split(r"[,;]", text or ""):
        part = part.strip()
        if not part:
            continue
        first = re.split(r"\s*[-–—]\s*", part)[0].strip().strip(".")
        if lib.page_number(first):
            out.append(first)
    return out


def cell_boxes(el, st: dict) -> dict[str, dict[str, list]]:
    """{row: {col: box}} from the element's pins, when it is pinned at this version."""
    try:
        from . import pin
        side = pin.load(el, st)
    except Exception:          # noqa: BLE001
        return {}
    if not side or side.get("stale"):
        return {}
    out: dict = {}
    for c in side.get("cells") or []:
        if c.get("box") and c.get("row") and c.get("col"):
            out.setdefault(c["row"], {})[c["col"]] = c["box"]
    return out


def _fold(s: str) -> str:
    s = re.sub(r"\((?:continued|concluded|cont\.?|suite|fin|vervolg|slot)\)", "", s or "", flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def entries(el, st: dict, ln: dict | None = None) -> list[dict]:
    """Every row in order: {row, role, label, title, page, box, box_how?, boxes?, marked?, leaders?} and, for entries, level, pages,
    parent (the nearest earlier entry of a higher level; a continuation line brings back the entry it continues) and depth."""
    lc, tc, pc = _cols(st)
    ln = lines(el, st) if ln is None else ln
    marked = st.get("marked") or {}
    pinned = cell_boxes(el, st)
    out, stack = [], []        # stack: (rank, row) of the entries above the next one
    by_title: dict = {}
    for rid, cells in st["rows"].items():
        v = ln.get(rid) or {}
        role = v.get("role")
        title = (cells.get(tc) or "").strip() if tc else ""
        e = {"row": rid, "role": role, "label": (cells.get(lc) or "").strip() if lc else "", "title": title,
             "page": (cells.get(pc) or "").strip() if pc else "", "box": (st.get("boxes") or {}).get(rid)}
        mk = {name: marked[(rid, c)] for name, c in (("label", lc), ("title", tc), ("page", pc)) if c and marked.get((rid, c))}
        if mk:
            e["marked"] = mk
        cb = {name: pinned[rid][c] for name, c in (("label", lc), ("title", tc), ("page", pc)) if c and c in pinned.get(rid, {})}
        if cb:              # the entry's box runs over what is found of it on the print (label to page)
            bs = list(cb.values())
            e["box"] = [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]
            e["box_how"], e["boxes"] = "pinned", cb
        elif e["box"]:
            e["box_how"] = "reading"
        if v.get("leaders"):
            e["leaders"] = True
        if role == "entry":
            e["level"] = v.get("level") or "other"
            e["pages"] = pages_of(e["page"])
            rank = RANK.get(e["level"], 9)
            while stack and stack[-1][0] >= rank:
                stack.pop()
            e["parent"] = stack[-1][1] if stack else None
            e["depth"] = len(stack)
            stack.append((rank, rid))
            by_title[_fold(title)] = (rid, list(stack))
        elif role == "continuation":
            hit = next((x for k, x in by_title.items() if k and _fold(title).startswith(k)), None)
            if hit:
                e["continues"] = hit[0]
                stack = list(hit[1])
        out.append(e)
    return out


# ---- links -------------------------------------------------------------------------------------------------------------------

def known_pages(slug: str) -> dict[int, tuple[str, int, str]]:
    """pdf page -> (series, number, how) for every page whose printed number was seen: a glance (skims), then anchors.jsonl."""
    out = {}
    for p, r in lib.page_facts(slug).items():
        n = lib.page_number(r.get("printed"))
        if n:
            out[int(p)] = (n[0], n[1], "glance")
    for an in lib.read_jsonl(lib.source_dir(slug) / "anchors.jsonl"):
        n = lib.page_number(an.get("printed"))
        if n:
            out[int(an["pdf_page"])] = (n[0], n[1], "anchor")
    return in_run(out)


def in_run(known: dict) -> dict:
    """The seen pages without those that break the book's run: within a series printed numbers rise with the pdf pages, so a number
    that does not (a glance that misread '1065' as '65') is left out, keeping the longest rising run; an anchor is kept before a glance."""
    out = {}
    for series in {v[0] for v in known.values()}:
        pts = sorted((p, v) for p, v in known.items() if v[0] == series)
        best = [(1 + (v[2] == "anchor") * 0.001, [i]) for i, (p, v) in enumerate(pts)]       # (weight, indexes) of the best run ending at i
        for i, (p, v) in enumerate(pts):
            for j in range(i):
                if pts[j][1][1] < v[1] and best[j][0] + 1 + (v[2] == "anchor") * 0.001 > best[i][0]:
                    best[i] = (best[j][0] + 1 + (v[2] == "anchor") * 0.001, best[j][1] + [i])
        if best:
            for i in max(best, key=lambda b: b[0])[1]:
                out[pts[i][0]] = pts[i][1]
    return out


def pdf_of(printed: str, known: dict, n_pages: int) -> dict:
    """{pdf, how, why, basis?}: the pdf page that prints `printed`. Seen (an anchor or a glance), or carried between two seen pages
    whose offsets agree, or carried past the last seen page; else pdf None and why."""
    t = lib.page_number(printed)
    if not t:
        return {"pdf": None, "how": None, "why": f"'{printed}' is not a page number"}
    same = {p: v for p, v in known.items() if v[0] == t[0]}
    hit = sorted(p for p, v in same.items() if v[1] == t[1])
    if hit:
        return {"pdf": hit[0], "how": same[hit[0]][2], "why": None}
    below = max((p for p, v in same.items() if v[1] < t[1]), key=lambda p: same[p][1], default=None)
    above = min((p for p, v in same.items() if v[1] > t[1]), key=lambda p: same[p][1], default=None)
    ob = below - same[below][1] if below is not None else None
    oa = above - same[above][1] if above is not None else None

    def says(p):
        return str(known[p][1]) if known[p][0] == "arabic" else f"a {known[p][0]} number"
    if below is not None and above is not None:
        if ob == oa:
            return {"pdf": t[1] + ob, "how": "between", "why": None,
                    "basis": f"pdf {below} prints {same[below][1]}, pdf {above} prints {same[above][1]}: the same offset"}
        return {"pdf": None, "how": None, "why": f"the scan does not run straight here: pdf {below} prints {same[below][1]} and pdf {above} "
                f"prints {same[above][1]}, so where printed {printed} is (or whether the scan has it) is not known"}

    def crosses(p, base):
        """A seen page between the carried pdf page and the page carried from that prints something else (another series, or
        this very place): the scan is not one straight run there."""
        lo, hi = sorted((p, base))
        bad = [q for q in known if lo <= q <= hi and q != base and (known[q][0] != t[0] or q == p)]
        return min(bad, key=lambda q: abs(q - p)) if bad else None
    if below is not None:
        p = t[1] + ob
        if p > n_pages:
            return {"pdf": None, "how": None, "why": f"past the end of the scan: it has {n_pages} pdf pages and the last page seen, pdf {below}, "
                    f"prints {same[below][1]} (printed {printed} would be pdf {p})"}
        x = crosses(p, below)
        if x is not None:
            return {"pdf": None, "how": None, "why": f"pdf {x} prints {says(x)}, between pdf {below} (printed {same[below][1]}) and where "
                    f"printed {printed} would be: not placed"}
        return {"pdf": p, "how": "carried", "why": None, "basis": f"offset of pdf {below} (prints {same[below][1]}) carried; not seen"}
    if above is not None:
        p = t[1] + oa
        if p < 1:
            return {"pdf": None, "how": None, "why": f"before the start of the scan (pdf {above} prints {same[above][1]})"}
        x = crosses(p, above)
        if x is not None:
            return {"pdf": None, "how": None, "why": f"not in the scan's run: pdf {x} prints {says(x)}, between where printed {printed} "
                    f"would be (pdf {p}) and pdf {above} (printed {same[above][1]})"}
        return {"pdf": p, "how": "carried", "why": None, "basis": f"offset of pdf {above} (prints {same[above][1]}) carried back; not seen"}
    return {"pdf": None, "how": None, "why": f"no page of the {t[0]} series has its printed number recorded (dig-a anchor)"}


def page_index(slug: str) -> dict[int, list[dict]]:
    """pdf page -> the live elements an entry can name [{ref, element, name, kind}]: tables and figures, not working elements."""
    from .element import all_elements
    from .items import SCRATCH
    out: dict[int, list[dict]] = {}
    for e in all_elements(slug):
        if SCRATCH.search(e.ref.element) or ID_RX.match(e.ref.element):
            continue
        st = e.state()
        if not st.get("base") or st.get("retired") or st["kind"] not in ("table", "figure"):
            continue
        out.setdefault(e.ref.page, []).append({"ref": str(e.ref), "element": e.ref.element, "name": st.get("name") or "", "kind": st["kind"]})
    return out


_TABLE_RX = re.compile(r"\b(?:table|tableau|tabel|tabla|tab\.?)\s*0*(\d{1,4}[a-z]?)\b")


def _number(label: str, parent_label: str | None = None) -> str | None:
    """The table number an entry names: '74A' -> '74A'; a subtable 'B' under '74A' -> '74B'; '102A / B' -> '102A'."""
    lab = (label or "").split("/")[0].strip().strip(".")
    if re.fullmatch(r"\d{1,4}[A-Za-z]?", lab):
        return lab
    if re.fullmatch(r"[A-Za-z]", lab) and parent_label:
        m = re.match(r"(\d{1,4})", parent_label)
        return f"{m.group(1)}{lab}" if m else None
    return None


def _names_table(x: dict, num: str) -> bool:
    n = num.lower()
    digits = re.match(r"\d+", n).group(0)
    m = _TABLE_RX.search(x["name"].lower())
    if m and (m.group(1) == n or (m.group(1) == digits and len(n) > len(digits)) or (m.group(1).rstrip("abcdefgh") == digits and n == digits)):
        return True
    m = re.fullmatch(r"t0*(\d{1,4})([a-z]?)(?:[-_].*)?", x["element"].lower())
    return bool(m and m.group(1) == digits and (not m.group(2) or n == digits or n.endswith(m.group(2))))


def _table_on(x: dict) -> str | None:
    m = _TABLE_RX.search(x["name"].lower())
    if m:
        return m.group(1)
    m = re.fullmatch(r"t0*(\d{1,4}[a-z]?)", x["element"].lower())
    return m.group(1) if m else None


def _title_hit(x: dict, title: str) -> bool:
    a, b = _fold(title).split(), _fold(x["name"])
    words = [w for w in a if len(w) > 3]
    return bool(words) and sum(1 for w in words if w in b) >= max(1, (len(words) + 1) // 2)


def link(e: dict, parent: dict | None, known: dict, idx: dict, n_pages: int) -> list[dict]:
    """One link per printed page of an entry: {printed, pdf, how, basis?, element, name, also?, why, other_table?}."""
    out = []
    for pr in e.get("pages") or []:
        r = pdf_of(pr, known, n_pages)
        ln = {"printed": pr, "pdf": r["pdf"], "how": r["how"], "element": None, "name": None, "why": r["why"]}
        if r.get("basis"):
            ln["basis"] = r["basis"]
        if r["pdf"] is None:
            out.append(ln)
            continue
        here = idx.get(r["pdf"]) or []
        if e.get("level") not in ("table", "subtable", "figure"):
            ln["why"] = "a heading: the page is linked, the heading is not an element of its own"
        elif not here:
            ln["why"] = f"pdf {r['pdf']} has no table read yet: the page is linked, no element"
        else:
            num = _number(e.get("label") or "", (parent or {}).get("label"))
            hits = [x for x in here if num and _names_table(x, num)] or [x for x in here if _title_hit(x, e.get("title") or "")]
            if hits:
                ln.update(element=hits[0]["ref"], name=hits[0]["name"] or None)
                if hits[1:]:
                    ln["also"] = [x["ref"] for x in hits[1:]]
            else:
                other = sorted({t for x in here if (t := _table_on(x))})
                ln["why"] = (f"pdf {r['pdf']} holds " + (f"table {', '.join(other)}" if other else f"{len(here)} element(s)")
                             + (f", none names table {num}" if num else ", none with this title"))
                if other and num:
                    ln["other_table"] = other
        out.append(ln)
    return out


def links(el, st: dict, ents: list[dict] | None = None, idx: dict | None = None, known: dict | None = None) -> list[dict]:
    """The entries with their links (`links`: one per printed page)."""
    slug = el.ref.slug
    ents = entries(el, st) if ents is None else ents
    known = known_pages(slug) if known is None else known
    idx = page_index(slug) if idx is None else idx
    n_pages = lib.source(slug)["pdf_pages"]
    by_row = {x["row"]: x for x in ents}
    for e in ents:
        if e["role"] == "entry":
            e["links"] = link(e, by_row.get(e.get("parent")), known, idx, n_pages)
    return ents


def check(ents: list[dict], kind: str = "contents") -> list[dict]:
    """The link check: [{row, what}]. A contents list runs forward, so a page number lower than the one before it (same series) is a
    misread or a misprint to look at (an index is alphabetical and is not checked this way); a page whose elements name another
    table; a page cell that is not a number; a table with no page and nothing under it where the others print one."""
    out = []
    last = None
    for e in ents:
        if e["role"] != "entry":
            continue
        for ln in e.get("links") or []:
            if ln.get("other_table"):
                out.append({"row": e["row"], "what": f"printed page {ln['printed']} (pdf {ln['pdf']}) holds table {', '.join(ln['other_table'])}, "
                            f"not {e.get('label')}: a misread page number, or the table starts elsewhere"})
        if kind == "contents" and e.get("pages"):
            n = lib.page_number(e["pages"][0])
            if last and n and n[0] == last[0][0] and n[1] < last[0][1]:
                out.append({"row": e["row"], "what": f"page {e['pages'][0]} comes after page {last[1]} ({last[2]}): the list runs backwards here"})
            if n:
                last = (n, e["pages"][0], e["row"])
        if e["page"] and not e.get("pages"):
            out.append({"row": e["row"], "what": f"'{e['page']}' is not a page number"})
    with_page: dict = {}
    for e in ents:
        if e["role"] == "entry":
            with_page.setdefault(e["level"], []).append(bool(e.get("pages")))
    for e in ents:
        if e["role"] == "entry" and e["level"] in ("table", "subtable") and not e.get("pages"):
            ws = with_page.get(e["level"]) or []
            if sum(ws) >= 0.8 * len(ws) and not any(x.get("parent") == e["row"] for x in ents):
                out.append({"row": e["row"], "what": f"a {e['level']} with no page number and nothing under it, where the others print one"})
    return out


# ---- views -------------------------------------------------------------------------------------------------------------------

def _tally(xs) -> dict:
    n: dict = {}
    for x in xs:
        n[x] = n.get(x, 0) + 1
    return n


def _nest(ref, ents: list[dict]) -> list[dict]:
    nodes, top = {}, []
    for e in ents:
        if e["role"] != "entry":
            continue
        n = {"row": e["row"], "ref": f"{ref}/{e['row']}", "level": e["level"], "label": e["label"], "title": e["title"], "page": e["page"],
             "box": e.get("box"), "links": e.get("links") or [], "children": []}
        if e.get("marked"):
            n["marked"] = e["marked"]
        nodes[e["row"]] = n
        (nodes[e["parent"]]["children"] if e.get("parent") in nodes else top).append(n)
    return top


def view(el, st: dict, idx: dict | None = None, known: dict | None = None) -> dict:
    """The element's `contents` for the viewer and `dig-a contents --json` (docs/contents.md)."""
    ln = lines(el, st)
    ents = links(el, st, entries(el, st, ln), idx, known)
    k = which(ents)
    probs = check(ents, k)
    ne = [e for e in ents if e["role"] == "entry"]
    lk = [x for e in ne for x in e.get("links") or []]
    return {"kind": k, "structured": structured(el, st, ln), "entries": ents, "tree": _nest(el.ref, ents), "problems": probs,
            "furniture": [e["row"] for e in ents if e["role"] in FURNITURE],
            "counts": {"rows": len(ents), "entries": len(ne), "unclassified": sum(1 for e in ents if not e["role"]),
                       "pages_named": len(lk), "to_page": sum(1 for x in lk if x["pdf"]),
                       "seen": sum(1 for x in lk if x["how"] in ("anchor", "glance")),
                       "to_element": sum(1 for x in lk if x["element"]), "unlinked": sum(1 for x in lk if not x["pdf"]),
                       "levels": _tally(e["level"] for e in ne), "problems": len(probs)}}


def book(slug: str) -> dict:
    """{elements: [{ref, page, kind, structured, rows, entries}], skimmed: [pdf pages a glance called contents or index that hold no
    contents element]} for one book."""
    from .element import all_elements
    els, pages = [], set()
    for e in all_elements(slug):
        if not ID_RX.match(e.ref.element):
            continue
        st = e.state()
        if not st.get("base") or st.get("retired") or not st["rows"]:
            continue
        ln = lines(e, st)
        pages.add(e.ref.page)
        els.append({"ref": str(e.ref), "page": e.ref.page, "kind": which(entries(e, st, ln)), "structured": structured(e, st, ln),
                    "rows": len(st["rows"]), "entries": sum(1 for v in ln.values() if v.get("role") == "entry")})
    skim = sorted(p for p, r in lib.page_facts(slug).items() if r.get("kind") in ("contents", "index") and p not in pages)
    return {"elements": els, "skimmed": skim}
