"""Items: the things a reader names (a dictionary entry, an article, a table, a section, the page's furniture), each made of elements,
possibly over several pages, possibly inside another item. Requests R61.

An item is a map entry (map.jsonl: id, kind, title, pdf_pages, and `parent` for the item it sits in). An element says what it is part of
with a `part_of` event: the item, its role in it (text, forms, sources, caption, continuation…) and, when the item goes on over pages,
`continues_from` / `continues_on` (pdf pages). The viewer opens a page on its items and shows an item's parts when it is picked (an
element in no item, on pages done before items, is shown as an item of its own: viewer.page_view). Every unit handed in must have every
element on its pages part of an item (harness.verify; units accepted before that are not held to it)."""
from __future__ import annotations

import re

from . import lib
from .element import Element, all_elements

SCRATCH = re.compile(r"raw|scratch|trial|tmp|scan", re.I)      # working elements: never asked to be part of an item (hand-in and refresh)
FURNITURE = ("page", "running head", "furniture")       # kinds of item that are the page's own furniture, not content


def items(slug: str) -> dict[str, dict]:
    return {m["id"]: m for m in lib.read_map(slug)}


def add_item(slug: str, kind: str, title: str, pages: list[int], basis: str, by: str, parent: str | None = None,
             label: str | None = None) -> dict:
    known = items(slug)
    if parent and parent not in known:
        raise lib.FolioError(f"no item {parent} in the map of {slug} (dig-a map {slug})")
    return lib.append_jsonl(lib.source_dir(slug) / "map.jsonl", lambda ex: {
        "id": f"m{len(ex) + 1:03d}", "kind": kind, "label": label, "title": title, "printed_page": None, "pdf_pages": sorted(set(pages)),
        "basis": basis, **({"parent": parent} if parent else {}), "by": by, "at": lib.now()})


def update_item(slug: str, item: str, by: str, parent: str | None = None, add_pages: list[int] | None = None,
                title: str | None = None, no_parent: bool = False) -> dict:
    """Change an item of the map: its parent (the section it sits in), more pdf pages (a section that goes on), its title. The map keeps
    every version (a later line with the same id stands)."""
    known = items(slug)
    if item not in known:
        raise lib.FolioError(f"no item {item} in the map of {slug}")
    if parent and parent not in known:
        raise lib.FolioError(f"no item {parent} in the map of {slug}")
    if parent == item:
        raise lib.FolioError("an item cannot sit in itself")
    m = dict(known[item])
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
    if title:
        m["title"] = title
    m.update(by=by, at=lib.now())
    return lib.append_jsonl(lib.source_dir(slug) / "map.jsonl", lambda ex: m)


def set_part(el: Element, item: str | None, role: str | None, by: str, continues_from: int | None = None,
             continues_on: int | None = None) -> dict:
    """Record that the element is part of an item (None takes it back)."""
    if item is not None:
        m = items(el.ref.slug).get(item)
        if not m:
            raise lib.FolioError(f"no item {item} in the map of {el.ref.slug}: add it first (dig-a map-add {el.ref.slug} --kind … "
                                 f"--title … --pdf-pages … [--parent mNNN] --basis …)")
        if m.get("pdf_pages") and el.ref.page not in m["pdf_pages"]:
            raise lib.FolioError(f"{item} ({m['title']}) is on pdf {m['pdf_pages']}, not {el.ref.page}: give the item this page too")
    return el._append("part_of", by, item=item, role=role, continues_from=continues_from, continues_on=continues_on)


def part_of(el: Element) -> dict | None:
    """The latest `part_of` of the element: {item, role, continues_from, continues_on}, or None."""
    last = None
    for e in el.events():
        if e["event"] == "part_of":
            last = e
    return None if not last or not last.get("item") else {k: last.get(k) for k in ("item", "role", "continues_from", "continues_on")}


def on_page(slug: str, page: int, boxes: dict[str, list[list[float]]]) -> list[dict]:
    """The items with parts on this page, for the viewer: each with its title, kind, parent chain, its parts here (ref, role) and the
    regions of those parts on this page (`boxes`: element ref -> its regions), and where it goes on or comes from."""
    known = items(slug)
    got: dict[str, dict] = {}
    for el in all_elements(slug, pages=[page]):
        p = part_of(el)
        if not p or p["item"] not in known:
            continue
        m = known[p["item"]]
        it = got.setdefault(m["id"], {"id": m["id"], "kind": m["kind"], "title": m["title"], "pages": m.get("pdf_pages") or [],
                                      "parents": _parents(known, m), "parts": [], "regions": [], "from": None, "on": None})
        it["parts"].append({"ref": str(el.ref), "role": p.get("role")})
        it["regions"] += boxes.get(str(el.ref)) or []
        it["from"] = it["from"] or p.get("continues_from")
        it["on"] = it["on"] or p.get("continues_on")
    from .viewer import regions as group
    out = []
    for it in got.values():
        rs = it["regions"]
        it["box"] = [min(b[0] for b in rs), min(b[1] for b in rs), max(b[2] for b in rs), max(b[3] for b in rs)] if rs else None
        # printed in places apart on this page (an entry that goes on at the top of the next column, the running head and the page
        # number): one region per place, not one box over the page between them
        it["boxes"] = group(rs, gap=40.0) if rs else []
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
    """At hand-in (R61): every element with content is part of an item (page furniture is an item of its own kind)."""
    out = []
    for el in els:
        st = el.state()
        if not st["rows"] or st.get("retired") or SCRATCH.match(el.ref.element):
            continue
        if not part_of(el):
            out.append(f"{el.ref} is part of no item: dig-a part {el.ref} --of mNNN --as ROLE (the entry, article or table it belongs "
                       f"to, made with dig-a map-add; the running head and page number are an item of kind 'page')")
    return out
