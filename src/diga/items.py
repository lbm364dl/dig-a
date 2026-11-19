"""Items: the things a reader names (a dictionary entry, an article, a table, a section, the page's furniture), each made of elements,
possibly over several pages, possibly inside another item. Requests R61.

An item is a map entry (map.jsonl: id, kind, title, pdf_pages, and `parent` for the item it sits in). An element says what it is part of
with a `part_of` event: the item, its role in it (text, forms, sources, caption, continuation…) and, when the item goes on over pages,
`continues_from` / `continues_on` (pdf pages). The viewer opens a page on its items and shows an item's parts when it is picked (an
element in no item, on pages done before items, is shown as an item of its own: viewer.page_view). Every unit handed in must have every
element on its pages part of an item (harness.verify; units accepted before that are not held to it).

A part can also be rows of an element (`dig-a part REF --rows r001-r004 --of mNNN --as ROLE`, event `rows_part_of`): in a table the
thing a reader names is often a block of rows (a good with its countries and its total, a country's block). Such a row item normally sits
inside the item its element is part of (`--parent`); rows in no range stay parts of the element's own item. On a page it is shown inside
that item (`within`), one level down, outlined by its rows' boxes. It is optional structure: hand-in asks only that every element is
part of an item."""
from __future__ import annotations

import re

from . import lib, numfmt
from .element import Element, all_elements

SCRATCH = re.compile(r"raw|scratch|trial|tmp|scan", re.I)      # working elements: never asked to be part of an item (hand-in and refresh)
FURNITURE = ("page", "running head", "furniture")       # kinds of item that are the page's own furniture, not content
_PART = ("item", "role", "continues_from", "continues_on")


def rough_layer(el: Element, st: dict | None = None) -> bool:
    """The page's rough layer: the whole page as a machine read it line by line (the PDF's text layer, or the OCR: `dig-a text`), kept so
    agents can search and compare, on a page whose content other elements hold (a table, a text someone read). It is not a part of the
    page: its lines are the table's figures and the heads again. A page whose only element is such a text has not been read: it
    is shown as not read, never as content."""
    st = st or el.state()
    if st.get("kind") != "text" or not st.get("base"):
        return False
    try:
        rd = el.reading(st["base"])
    except Exception:          # noqa: BLE001
        return False
    if (rd.get("method") or {}).get("reader") not in ("ocr", "textlayer") or rd.get("box"):
        return False
    return True          # also when it is the page's only element: a page nobody read is not shown as read (the maintainer, 2026-11-15)
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element or SCRATCH.match(o.ref.element):
            continue
        ost = o.state()
        if not ost.get("base") or ost.get("retired") or not ost["rows"]:
            continue
        try:
            reader = (o.reading(ost["base"]).get("method") or {}).get("reader")
        except Exception:          # noqa: BLE001
            reader = None
        if ost["kind"] != "text" or reader not in ("ocr", "textlayer"):
            return True
    return False


def rows_that_are_the_head(st: dict) -> list[str]:
    """Rows of a table whose cells are, cell for cell, what the table's recorded printed header says over the same columns (its lowest
    line): the head typed once more as a row of figures. A fact from the table's own record (nothing is guessed from places). Whether the print
    really repeats the line is the agent's to say (`dig-a looked`); a role on the row does not say it (a role can be wrong)."""
    if st.get("kind") != "table" or not st.get("header"):
        return []
    fold = lambda t: re.sub(r"[^0-9a-zà-ÿ]+", "", str(t or "").lower())
    low: dict = {}
    for h in st["header"]:
        for c in h.get("cols") or []:
            lv = (h.get("levels") or [1, 1])[-1]
            if c not in low or lv >= low[c][0]:
                low[c] = (lv, fold(h.get("text")) if len(h.get("cols") or []) == 1 else "")
    out = []
    for rid, cells in st["rows"].items():
        vals = {c: fold(v) for c, v in cells.items() if fold(v)}
        if len(vals) >= 3 and sum(1 for c, v in vals.items() if low.get(c, (0, ""))[1] == v) >= 0.8 * len(vals):
            out.append(rid)
    return out


# a period as column heads print it: a year, a split year, a range, several of them ('1928', '1928-29', '1928-1932', '1928-29/1932-33')
PERIOD = re.compile(r"(?P<a>(?:1[6-9]|20)\d\d)(?:[-–—/](?:\d{2}|\d{4}))*")
PERIOD_STEP = 25            # the most years between two period heads side by side ('1913 | 1925 | 1938'): more is figures


def _periods_in_order(starts: list[int]) -> bool:
    """Do these first years run as column heads do: each one the same as the one before or a few years on (or back, for a table that
    prints the latest first), a new block starting again at or before the earliest so far ('1935 … 1938 | 1928-1932 | 1933'), new
    blocks fewer than a third of the steps? Figures that only look like years (1673 | 1768 | 2006 | 1675) jump about."""
    for sign in (1, -1):
        xs = [sign * x for x in starts]
        lo, restarts, ok = xs[0], 0, True
        for a, b in zip(xs, xs[1:]):
            if 0 <= b - a <= PERIOD_STEP:
                pass
            elif b < a and b <= lo:
                restarts += 1
            else:
                ok = False
                break
            lo = min(lo, b)
        if ok and restarts * 3 < len(xs) - 1:
            return True
    return False


def period_head_rows(st: dict) -> list[dict]:
    """Body rows with no role that print column heads: of their cells but the first (at least 3 filled), all but at most one are a
    period (a year, a split year 1928-29/1932-33, a range 1928-1932: PERIOD) or the recorded header's own leaf text over that column,
    and the periods run in order as heads do (_periods_in_order: a row of figures between 1600 and 2099 does not). [{row, first
    (the first row of the body, directly under the header), cells}]. A row that says, cell for cell, what the header says is
    rows_that_are_the_head's, not this."""
    if st.get("kind") != "table" or len(st.get("columns") or []) < 4:
        return []
    fold = lambda t: re.sub(r"[^0-9a-zà-ÿ]+", "", str(t or "").lower())
    leaf: dict = {}
    for h in st.get("header") or []:
        cs = h.get("cols") or []
        lv = (h.get("levels") or [1, 1])[-1]
        if len(cs) == 1 and (cs[0] not in leaf or lv >= leaf[cs[0]][0]):
            leaf[cs[0]] = (lv, fold(h.get("text")))
    cols = [c["id"] for c in st["columns"]][1:]
    roles, again = st.get("roles") or {}, set(rows_that_are_the_head(st))
    out = []
    for i, (rid, cells) in enumerate(st["rows"].items()):
        if rid in roles or rid in again:
            continue
        vals = [(c, "".join(str(cells.get(c) or "").split())) for c in cols]
        vals = [(c, v) for c, v in vals if v]
        if len(vals) < 3:
            continue
        starts, like = [], 0
        for c, v in vals:
            m = PERIOD.fullmatch(v)
            if m:
                starts.append(int(m.group("a")))
                like += 1
            elif leaf.get(c, (0, ""))[1] and leaf[c][1] == fold(v):
                like += 1
        # one head out of its place may be a misread or a misprint (iia p321: '… 1936 | 1937 | 1934' where 1938 is due)
        ordered = len(starts) < 2 or _periods_in_order(starts) or (
            len(starts) >= 4 and any(_periods_in_order(starts[:k] + starts[k + 1:]) for k in range(len(starts))))
        if like >= max(3, len(vals) - 1) and ordered:
            out.append({"row": rid, "first": i == 0, "cells": {c: cells.get(c) for c, _ in vals}})
    return out


def head_row_place(el: Element, st: dict, row: str) -> dict | None:
    """Where a row that says what the header says is printed, against the table's printed head (R78), from the table's pins:
    {"where": "head" | "below", "row_y": [y0, y1], "head_y": [y0, y1], "why"}. "head": the row stands on the head's lowest line over the
    same columns, or right under it where that line has no printed word of its own (its words are the row's: one printing held twice).
    "below": it stands lower, among the body (the print repeats the line). None when the table is not pinned or the row has no box."""
    from . import pin
    side = pin.load(el, st)
    if not side or side.get("stale"):
        return None
    low: dict = {}
    for h in side.get("header") or []:
        if not h.get("box"):
            continue
        lv = (h.get("levels") or [1, 1])[-1]
        for c in h.get("cols") or []:
            if c not in low or lv > low[c][0]:
                low[c] = (lv, h)
    rb = {c["col"]: c["box"] for c in side["cells"] if c["row"] == row and c.get("box") and c.get("how") in pin.BOXED}
    cols = [c for c in rb if c in low]
    if not cols:
        return None
    ry = [min(rb[c][1] for c in cols), max(rb[c][3] for c in cols)]
    hy = [min(low[c][1]["box"][1] for c in cols), max(low[c][1]["box"][3] for c in cols)]
    over = min(ry[1], hy[1]) - max(ry[0], hy[0])
    own = sum(1 for c in cols if low[c][1].get("how") in ("token", "crop", "agent"))
    first = next(iter(st["rows"]), None) == row
    if over > 0.3 * min(ry[1] - ry[0], hy[1] - hy[0]):
        where, why = "head", "on the head's lowest line"
    elif 2 * own < len(cols) and first and ry[0] - hy[1] < 1.5 * max(1.0, ry[1] - ry[0]):
        where, why = "head", "right under where the head's lowest line was guessed: that line has no printed word of its own, the row holds them"
    else:
        where, why = "below", f"{round(ry[0] - hy[1])}‰ below the head's lowest line"
    return {"where": where, "row_y": [round(v) for v in ry], "head_y": [round(v) for v in hy], "why": why}


def head_lines_outside(el: Element, st: dict | None = None) -> dict[str, str]:
    """{row: the table's ref} for the lines of a text part that the page's layout sees inside a table, above what the table records
    as its printed head, and that the table's head does not hold: column heads (the top line of a head of two lines, a unit over the
    columns) that were typed as lines of the page heading and are no part of the table. A fact from a second witness (the layout
    model's table region), for the agent to look at; nothing is said where the page has no layout or the table no placed head."""
    from . import pin, witness, words
    st = st or el.state()
    if not st.get("base") or st.get("retired") or not st["rows"] or st.get("kind") not in ("text", "table") or SCRATCH.match(el.ref.element):
        return {}
    if st["kind"] == "table" and not pin.text_like(el, st):
        return {}
    regs = [r for r in words.regions(el.ref.slug, el.ref.page) if str(r.get("label")) == "table"]
    if not regs:
        return {}
    mine: dict = {}
    for u in witness._units(el, st):
        for b in u["boxes"]:
            m = mine.get(u["row"])
            mine[u["row"]] = b if m is None else [min(m[0], b[0]), min(m[1], b[1]), max(m[2], b[2]), max(m[3], b[3])]
    out: dict = {}
    fold = lambda t: set(w for w in re.sub(r"[^0-9a-zà-ÿ]+", " ", str(t or "").lower()).split() if len(w) > 2)
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element or SCRATCH.match(o.ref.element):
            continue
        ost = o.state()
        if ost.get("kind") != "table" or ost.get("retired") or not ost["rows"] or pin.text_like(o, ost):
            continue
        side = pin.load(o, ost)
        hull = pin.hull(side) if side and not side.get("stale") else None
        if not hull:
            continue
        reg = next((r["box"] for r in regs if min(r["box"][2], hull[2]) - max(r["box"][0], hull[0]) > 0.7 * (hull[2] - hull[0])
                    and min(r["box"][3], hull[3]) - max(r["box"][1], hull[1]) > 0.7 * (hull[3] - hull[1])), None)
        if not reg or reg[1] >= hull[1] - 2:
            continue                           # the layout sees no more of the table above its recorded top
        held = set().union(*[fold(h.get("text")) for h in ost.get("header") or []]) if ost.get("header") else set()
        for r, b in mine.items():
            x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if reg[0] <= x <= reg[2] and reg[1] <= y < hull[1]:
                ws = fold(" ".join(str(v or "") for v in st["rows"][r].values()).split("|", 1)[-1])
                if ws and len(ws & held) < 0.6 * len(ws):
                    out[r] = str(o.ref)
    return out


def repeats_table(el: Element, st: dict | None = None) -> dict[str, str]:
    """{row: the table's ref} for the lines of a page head, a text or a notes element that are printed inside a table of the page: the
    table's column heads typed again as text ('column head: Omschrijving', '1934-38 | 1946 | …'). The table holds them (its printed
    head, R68); as text they are a second copy a reader sees twice. Told by where they are placed: inside the table's own extent
    (its cells and its printed head), not by their words. Nothing is said of an element or a table that is not placed."""
    from . import pin
    st = st or el.state()
    if not st.get("base") or st.get("retired") or not st["rows"]:
        return {}
    F = numfmt.of(el.ref.slug)
    figs = sum(1 for cells in st["rows"].values() for v in list(cells.values())[1:] if numfmt.plain_figure(str(v or "x"), F))
    if st["kind"] == "table" and figs > len(st["rows"]):       # a table of figures is not a text about a table
        return {}
    side = pin.load(el, st)
    mine: dict = {}
    for c in (side or {}).get("cells") or []:
        if c.get("box") and c.get("how") != "grid" and not (side or {}).get("stale"):
            b = mine.get(c["row"])
            mine[c["row"]] = c["box"] if b is None else [min(b[0], c["box"][0]), min(b[1], c["box"][1]), max(b[2], c["box"][2]), max(b[3], c["box"][3])]
    for (r, k), h in pin.agent_boxes(el, st).items():
        mine.setdefault(r, h["box"])
    if not mine:
        return {}
    out: dict = {}
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element or SCRATCH.match(o.ref.element):
            continue
        ost = o.state()
        if ost.get("kind") != "table" or ost.get("retired") or not ost["rows"]:
            continue
        oside = pin.load(o, ost)
        if not oside or oside.get("stale"):
            continue
        heads = [h["box"] for h in oside.get("header") or [] if h.get("box") and h.get("how") != "grid"]
        cells = [c["box"] for c in oside.get("cells") or [] if c.get("box") and c.get("how") not in ("grid", None)]
        if len(cells) < 4 or not heads:
            continue                       # only a table whose printed head is placed: the lines above its figures are then known to be its head
        # the table's head band: from the top of its printed head to the top of its first line of figures. Only there is a line of
        # text the table's head typed again; a note boxed (rightly or wrongly) among the figures is not a column head (FAO, IIA
        # refreshes of 2026-11-15: year-only footnotes '1938.', '1936/37.' were flagged)
        top, first = min(b[1] for b in heads), min(b[1] for b in cells)
        if first <= top:
            continue
        ext = [min(b[0] for b in cells + heads), top, max(b[2] for b in cells + heads), first]
        fn = bool(re.match(r"(foot|fn|notes?\b)", el.ref.element, re.I))
        fold = lambda t: set(w for w in re.sub(r"[^0-9a-zà-ÿ]+", " ", str(t or "").lower()).split() if len(w) > 1)
        head_words = set().union(*[fold(h.get("text")) for h in oside.get("header") or []]) if oside.get("header") else set()
        for r, b in mine.items():
            x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if fn:
                continue            # a notes element is never the table's head: its lines are notes wherever the pin put them
            if not (ext[0] <= x <= ext[2] and ext[1] - 1 <= y < ext[3]):
                continue
            # placed in the head band AND made of the head's words: a sentence of the text whose box was put on the table by mistake
            # shares few words with the head and is not it (Mulhall 1899 pdf 25: 'The ratios of capital and products … were:—')
            if "".join(str(v or "") for v in st["rows"][r].values()).strip() == "▦":
                continue            # a block that stands for the table itself in a blocks reading: the table's place in the text, not its head typed again
            mine_words = fold(" ".join(str(v or "") for v in st["rows"][r].values()))
            if head_words and mine_words and len(mine_words & head_words) < 0.5 * len(mine_words):
                continue
            out.setdefault(r, str(o.ref))
    return out


def working(el: Element, st: dict | None = None) -> bool:
    """A working element, never asked to be placed, named or part of an item: a scratch read by its name, or the page's rough layer."""
    return bool(SCRATCH.match(el.ref.element)) or rough_layer(el, st)


def items(slug: str) -> dict[str, dict]:
    """The live items of the map (lib.read_map: an item dropped as a duplicate is left out, one that sat in it sits in its stand-in)."""
    return {m["id"]: m for m in lib.read_map(slug)}


def _no_item(slug: str, item: str) -> str:
    """Why an id is not a live item: dropped (and for which), or not in the map."""
    gone = lib.map_dropped(slug)
    if item in gone:
        to = lib.live_item(item, gone)
        return f"{item} was dropped from the map of {slug}" + (f" as the same as {gone[item]}: use {to}" if to else " (dig-a map " + slug + ")")
    return f"no item {item} in the map of {slug} (dig-a map {slug})"


def add_item(slug: str, kind: str, title: str, pages: list[int], basis: str, by: str, parent: str | None = None,
             label: str | None = None) -> dict:
    known = items(slug)
    if parent and parent not in known:
        raise lib.FolioError(_no_item(slug, parent))
    return lib.append_jsonl(lib.source_dir(slug) / "map.jsonl", lambda ex: {
        "id": lib.next_map_id(ex), "kind": kind, "label": label, "title": title, "printed_page": None, "pdf_pages": sorted(set(pages)),
        "basis": basis, **({"parent": parent} if parent else {}), "by": by, "at": lib.now()})


def parts_on(slug: str, item: str, pages: list[int]) -> list[str]:
    """What is part of the item on these pdf pages: elements (`book/p65/t01`) and rows of elements (`book/p65/t01 rows r001–r004`),
    as read now (a part recorded in an item dropped as the same as this one counts as this one's)."""
    out = []
    for el in all_elements(slug, pages=set(pages)) if pages else []:
        if (part_of(el) or {}).get("item") == item:
            out.append(str(el.ref))
        rows = [r for r, v in row_parts(el).items() if v["item"] == item]
        if rows:
            out.append(f"{el.ref} rows {rows[0]}–{rows[-1]}" if len(rows) > 1 else f"{el.ref} row {rows[0]}")
    return out


def update_item(slug: str, item: str, by: str, parent: str | None = None, add_pages: list[int] | None = None,
                title: str | None = None, no_parent: bool = False, pages: list[int] | None = None, kind: str | None = None) -> dict:
    """Change an item of the map: its parent (the section it sits in), more pdf pages (a section that goes on), its title; its pdf
    pages as a whole (`pages`: a page mapped by mistake taken away; refused while an element or rows on that page are part of the
    item), its kind (a bookmark mapped as a section that is a table). The map keeps every version (a later line with the same id
    stands)."""
    known = items(slug)
    if item not in known:
        raise lib.FolioError(_no_item(slug, item))
    if parent and parent not in known:
        raise lib.FolioError(_no_item(slug, parent))
    if parent == item:
        raise lib.FolioError("an item cannot sit in itself")
    if pages is not None and add_pages:
        raise lib.FolioError("--pages gives all the item's pages, --add-pages adds to them: one or the other")
    if pages is not None and not pages:
        raise lib.FolioError("--pages needs the item's pages (one at least)")
    if kind is not None and not kind.strip():
        raise lib.FolioError("--kind needs a kind (table, section, entry, page …)")
    if pages is not None:
        n = lib.source(slug).get("pdf_pages")
        bad = sorted({p for p in pages if p < 1 or (n and p > n)})
        if bad:
            raise lib.FolioError(f"pdf {', '.join(map(str, bad))} {'is' if len(bad) == 1 else 'are'} outside the book ({n} pages)")
    m = dict(next(x for x in lib.read_map(slug, everything=True) if x["id"] == item))     # the version as stored, not as shown
    if pages is not None:
        off = sorted(set(m.get("pdf_pages") or []) - set(pages))
        held = parts_on(slug, item, off)
        if held:
            raise lib.FolioError(f"{', '.join(held[:6])}{' …' if len(held) > 6 else ''} {'is' if len(held) == 1 else 'are'} part of "
                                 f"{item} on pdf {', '.join(map(str, off))}: the page cannot be taken from the item while they are; "
                                 f"make them part of the item they belong to first (dig-a part REF --of mNNN [--rows …])")
    p = parent
    while p:                        # no cycle: the new parent must not sit (however deep) in this item
        if p == item:
            raise lib.FolioError(f"{parent} sits in {item}: it cannot be its parent")
        p = known.get(p, {}).get("parent")
    if parent:
        m["parent"] = parent
    if no_parent:
        m.pop("parent", None)
    if add_pages:
        m["pdf_pages"] = sorted(set(m.get("pdf_pages") or []) | set(add_pages))
    if pages is not None:
        m["pdf_pages"] = sorted(set(pages))
    if title:
        m["title"] = title
    if kind is not None:
        m["kind"] = kind.strip()
    m.update(by=by, at=lib.now())
    return lib.append_jsonl(lib.source_dir(slug) / "map.jsonl", lambda ex: m)


def drop_item(slug: str, item: str, by: str, reason: str, same_as: str | None = None) -> dict:
    """Take an item out of the map, keeping its history: a new version of it marked `dropped` (with `same_as`, the item it duplicates,
    and `drop_reason`). The map and every command that reads it skip it from then on; an element, rows or an item that were part of
    it are shown in `same_as`. Refused when `same_as` is not a live item, is the item itself or sits in it; when the item has items in it
    or elements part of it and no `same_as` says where they go; when it is on pdf pages `same_as` is not on."""
    if not (reason or "").strip():
        raise lib.FolioError("say why the item goes: --reason \"…\" (with --same-as) or --drop \"…\"")
    known = items(slug)
    if item not in known:
        raise lib.FolioError(_no_item(slug, item))
    if same_as is not None:
        if same_as == item:
            raise lib.FolioError(f"{item} cannot be the same as itself: --same-as names the item that stays")
        if same_as not in known:
            raise lib.FolioError(_no_item(slug, same_as))
        if item in {p["id"] for p in _parents(known, known[same_as])}:
            raise lib.FolioError(f"{same_as} sits in {item}: move it out first (dig-a map-set {slug} {same_as} --parent … | --no-parent)")
        off = sorted(set(known[item].get("pdf_pages") or []) - set(known[same_as].get("pdf_pages") or []))
        if off:
            raise lib.FolioError(f"{item} is on pdf {', '.join(map(str, off))}, {same_as} is not: if it is printed there too, "
                                 f"dig-a map-set {slug} {same_as} --add-pages {' '.join(map(str, off))} first; if {item} was "
                                 f"mapped there by mistake, dig-a map-set {slug} {item} --pages … (its right pages) first")
    else:
        kids = sorted(i for i, m in known.items() if m.get("parent") == item)
        if kids:
            raise lib.FolioError(f"{item} has items in it ({', '.join(kids[:8])}{' …' if len(kids) > 8 else ''}): say which item they "
                                 f"belong to with --same-as mMMM, or move them first (dig-a map-set {slug} mNNN --parent …)")
        held = [str(el.ref) for el in all_elements(slug, pages=known[item].get("pdf_pages") or None)
                if (part_of(el) or {}).get("item") == item or any(v["item"] == item for v in row_parts(el).values())]
        if held:
            raise lib.FolioError(f"{', '.join(held[:6])}{' …' if len(held) > 6 else ''} {'is' if len(held) == 1 else 'are'} part of {item}: "
                                 f"say which item they belong to with --same-as mMMM, or make them part of another first (dig-a part)")
    m = dict(next(x for x in lib.read_map(slug, everything=True) if x["id"] == item))
    m.update(dropped=True, drop_reason=reason.strip(), by=by, at=lib.now())
    m.pop("same_as", None)
    if same_as:
        m["same_as"] = same_as
    return lib.append_jsonl(lib.source_dir(slug) / "map.jsonl", lambda ex: m)


def _item_on_page(el: Element, item: str) -> dict:
    m = items(el.ref.slug).get(item)
    if not m and item in lib.map_dropped(el.ref.slug):
        raise lib.FolioError(_no_item(el.ref.slug, item))
    if not m:
        raise lib.FolioError(f"no item {item} in the map of {el.ref.slug}: add it first (dig-a map-add {el.ref.slug} --kind … "
                             f"--title … --pdf-pages … [--parent mNNN] --basis …)")
    if m.get("pdf_pages") and el.ref.page not in m["pdf_pages"]:
        raise lib.FolioError(f"{item} ({m['title']}) is on pdf {m['pdf_pages']}, not {el.ref.page}: give the item this page too")
    return m


def set_part(el: Element, item: str | None, role: str | None, by: str, continues_from: int | None = None,
             continues_on: int | None = None) -> dict:
    """Record that the element is part of an item (None takes it back)."""
    if item is not None:
        _item_on_page(el, item)
    return el._append("part_of", by, item=item, role=role, continues_from=continues_from, continues_on=continues_on)


def part_of(el: Element) -> dict | None:
    """The latest `part_of` of the element: {item, role, continues_from, continues_on}, or None. An item dropped from the map as the
    same as another is read as that other (`item_dropped`: the one recorded)."""
    last = None
    for e in el.events():
        if e["event"] == "part_of":
            last = e
    return None if not last or not last.get("item") else _live({k: last.get(k) for k in _PART}, el.ref.slug)


def _live(p: dict, slug: str) -> dict | None:
    gone = lib.map_dropped(slug)
    if p["item"] not in gone:
        return p
    to = lib.live_item(p["item"], gone)
    return {**p, "item": to, "item_dropped": p["item"]} if to else None


# ---- rows of an element as parts of items (a good's block in a table) ----------------------------------------------------------

def parse_rows(spec: str, order: list[str]) -> list[str]:
    """`r001-r004,r010` (ranges in the element's row order, and single rows) -> the row ids, in row order."""
    pos = {r: i for i, r in enumerate(order)}
    got: set[str] = set()
    for piece in (x.strip() for x in spec.split(",")):
        if not piece:
            continue
        a, _, b = piece.partition("-")
        a, b = a.strip(), (b.strip() or a.strip())
        for r in (a, b):
            if r not in pos:
                raise lib.FolioError(f"no row {r} in this element" + (f" (rows {order[0]} to {order[-1]})" if order else ""))
        if pos[b] < pos[a]:
            raise lib.FolioError(f"{piece}: the range runs backwards")
        got.update(order[pos[a]:pos[b] + 1])
    if not got:
        raise lib.FolioError("no rows given (e.g. --rows r001-r004 or r001-r004,r010)")
    return sorted(got, key=pos.__getitem__)


def row_parts(el: Element, events: list[dict] | None = None) -> dict[str, dict]:
    """The rows of the element that are parts of items of their own (`rows_part_of` events): {row: {item, role, continues_from,
    continues_on}}. A row id follows its row when a new reading is adopted with a row map; a row gone from the element drops out
    (when `events` is given, as under the log's lock, the rows are not checked against the element's state)."""
    out: dict[str, dict] = {}
    for e in el.events() if events is None else events:
        if e["event"] == "adopt" and e.get("rowmap"):
            rm = e["rowmap"]
            out = {rm.get(r, r): v for r, v in out.items()}
        elif e["event"] == "rows_part_of":
            for r in e.get("rows") or []:
                if e.get("item"):
                    out[r] = {k: e.get(k) for k in _PART}
                else:
                    out.pop(r, None)
    if events is None and out:
        rows = el.state()["rows"]
        out = {r: v for r, v in out.items() if r in rows}
        if lib.map_dropped(el.ref.slug):          # rows part of an item dropped as the same as another: read as that other
            out = {r: w for r, v in out.items() if (w := _live(v, el.ref.slug))}
    return out


def set_rows_part(el: Element, rows: list[str], item: str | None, role: str | None, by: str, continues_from: int | None = None,
                  continues_on: int | None = None) -> dict:
    """Record that rows of the element are part of an item (None takes them back). A row is part of one row item at most: rows
    already in another item are refused (overlapping ranges: take them back first)."""
    if item is not None:
        _item_on_page(el, item)

    def build(existing):
        if item is not None:
            held = row_parts(el, existing)
            clash = [f"{r} ({held[r]['item']})" for r in rows if r in held and held[r]["item"] != item]
            if clash:
                raise lib.FolioError(f"{el.ref}: rows already part of another item: {', '.join(clash)} (ranges may not overlap; take "
                                     f"them back first: dig-a part {el.ref} --rows … --none)")
        return {}
    return el._append("rows_part_of", by, build, item=item, rows=list(rows), role=role, continues_from=continues_from,
                      continues_on=continues_on)


def row_title(cols: list[dict], cells: dict, col: str | None = None) -> str:
    """A row's words for a title: the given column, else the cells that hold letters (a heading row's label, not its figures)."""
    if col:
        return (cells.get(col) or "").strip()
    words = [(cells.get(c["id"]) or "").strip() for c in cols]
    return " ".join([w for w in words if any(ch.isalpha() for ch in w)] or [w for w in words if w])


def blocks_from_roles(el: Element, role: str) -> list[dict]:
    """Blocks of rows that each begin at a row recorded with this role and run until the next such row (or the table's end):
    [{first, rows}]. Rows before the first such row are in no block (they stay parts of the element's own item)."""
    st = el.state()
    order = list(st["rows"])
    starts = [i for i, r in enumerate(order) if (st["roles"].get(r) or {}).get("role") == role]
    return [{"first": order[i], "rows": order[i:(starts[k + 1] if k + 1 < len(starts) else len(order))]} for k, i in enumerate(starts)]


# ---- the page's items, for the viewer -------------------------------------------------------------------------------------------

def on_page(slug: str, page: int, boxes: dict[str, list[list[float]]], row_boxes=None) -> list[dict]:
    """The items with parts on this page, for the viewer: each with its title, kind, parent chain, its parts here (ref, role) and the
    regions of those parts on this page (`boxes`: element ref -> its regions), and where it goes on or comes from.
    A part that is rows of an element carries `rows`, and its regions are those rows' boxes (`row_boxes(ref)` -> {row: [boxes]}). An
    item whose parts are all rows of elements that are parts of one other item here is `within` that item (shown inside it, one level
    down); that item lists it in `children`."""
    known = items(slug)
    got: dict[str, dict] = {}
    own: dict[str, str] = {}            # element ref -> the item it is part of here

    def entry(m):
        return got.setdefault(m["id"], {"id": m["id"], "kind": m["kind"], "title": m["title"], "pages": m.get("pdf_pages") or [],
                                        "parents": _parents(known, m), "parts": [], "regions": [], "from": None, "on": None})

    def goes(it, p):
        it["from"] = it["from"] or p.get("continues_from")
        it["on"] = it["on"] or p.get("continues_on")
    for el in all_elements(slug, pages=[page]):
        ref = str(el.ref)
        p = part_of(el)
        if p and p["item"] in known:
            it = entry(known[p["item"]])
            own[ref] = it["id"]
            it["parts"].append({"ref": ref, "role": p.get("role")})
            it["regions"] += boxes.get(ref) or []
            goes(it, p)
        rp = row_parts(el)
        if not rp:
            continue
        rb = (row_boxes(ref) if row_boxes else None) or {}
        by_item: dict[str, list[str]] = {}
        for r, v in rp.items():
            if v["item"] in known:
                by_item.setdefault(v["item"], []).append(r)
        for iid, rows in by_item.items():
            it = entry(known[iid])
            it["parts"].append({"ref": ref, "role": rp[rows[0]].get("role"), "rows": rows})
            it["regions"] += [b for r in rows for b in rb.get(r) or []]
            goes(it, rp[rows[0]])
    for it in got.values():
        holders = {own.get(p["ref"]) if p.get("rows") else None for p in it["parts"]}
        if len(holders) == 1 and None not in holders and it["id"] not in holders:
            it["within"] = next(iter(holders))
    for it in got.values():
        it["children"] = [c["id"] for c in got.values() if c.get("within") == it["id"]]
    from .viewer import regions as group
    out = []
    for it in got.values():
        rs = it["regions"]
        it["box"] = [min(b[0] for b in rs), min(b[1] for b in rs), max(b[2] for b in rs), max(b[3] for b in rs)] if rs else None
        # printed in places apart on this page (an entry that goes on at the top of the next column, the running head and the page
        # number): one region per place, not one box over the page between them; a block of rows of one table is one place
        it["boxes"] = ([it["box"]] if it.get("within") else group(rs, gap=40.0)) if rs else []
        it["furniture"] = it["kind"] in FURNITURE
        out.append(it)
    return sorted(out, key=lambda i: (i["box"] or [0, 0])[0] > 500 if i["box"] else True)


def _parents(known: dict, m: dict) -> list[dict]:
    out, seen = [], set()
    while m.get("parent") and m["parent"] in known and m["parent"] not in seen:
        seen.add(m["parent"])
        m = known[m["parent"]]
        out.append({"id": m["id"], "kind": m["kind"], "title": m["title"]})
    return out


def problems(els: list[Element]) -> list[str]:
    """At hand-in (R61): every element with content is part of an item (page furniture is an item of its own kind). Row items (a
    block of a table's rows) are optional structure: not asked for here."""
    out = []
    for el in els:
        st = el.state()
        if not st["rows"] or st.get("retired") or working(el, st):
            continue
        if not part_of(el):
            rp = row_parts(el)
            full = [r for r, cells in st["rows"].items() if any(str(v or "").strip() for v in cells.values())]
            if full and all(r in rp for r in full):
                continue            # every row with content is part of an item of its own (`part --rows`): the element is placed
            if rp:
                left = [r for r in full if r not in rp]
                out.append(f"{el.ref} is part of no item, and {len(left)} of its rows are in no row item ({', '.join(left[:6])}"
                           f"{' …' if len(left) > 6 else ''}): dig-a part {el.ref} --rows … --of mNNN --as ROLE for them, or "
                           f"dig-a part {el.ref} --of mNNN --as ROLE for the whole")
                continue
            out.append(f"{el.ref} is part of no item: dig-a part {el.ref} --of mNNN --as ROLE (the entry, article or table it belongs "
                       f"to, made with dig-a map-add; the running head and page number are an item of kind 'page')")
    return out
