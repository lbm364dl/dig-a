"""R129.5: what the scan has lost, stated once as a limit of the source.

A column cut at the gutter on every left-hand page, a corner torn away, a strip the binding hides: no reader and no person can say what
was printed there, and asking about it cell by cell (a held doubt each, first-look places, a person's queue) only says it again a hundred
times. A limit says it once, for whoever uses the data:

  {id: Lnnn, pages: [pdf pages], col: column id | None, region: [x0, y0, x1, y1] permille | None, why: a print reason (edge-cut,
   binding, damaged …), what: what is still visible (words), seen: what the print shows (words), by, at}

kept per book in library/sources/<slug>/limits.jsonl (events: limit, drop, whole). A cell is under a limit when its page is one of the
limit's pages and its column is the limit's column (any table of the page with that column), or its box (dig-a pin) has its centre in the
limit's region.

What it changes (and nothing else):
  - a cell under a limit that holds only what is printed (a held form with '?' for each character lost) is no place for a first look
    and no doubt for a person: its doubts are shown "Lost from the scan" with the limit, and hand-in accepts them;
  - a cell under a limit that holds a whole figure is listed by `dig-a limit SLUG` (a digit a reader completed?), and hand-in names it
    until the agent gives its form or says it is printed whole (`--whole`);
  - the export says the limit (the .diga.json `limits`, each cell's status), the viewer shows it on the cell's card.
The cells' values are never written from the limit: the agent gives each held form (`--forms FILE`, one `rNNN FORM` a line).
"""
from __future__ import annotations

import re

from . import lib

PRINT_WHY = ("edge-cut", "binding", "damaged", "faint", "not-printed", "smudge", "rule-hides")


def path(slug: str):
    return lib.source_dir(slug) / "limits.jsonl"


def parse_pages(spec: str, total: int | None = None) -> list[int]:
    """'56' '56,58' '20-578' '20-578:even' (every even page of the range) '21-577:odd' -> sorted pdf pages."""
    out: set[int] = set()
    for part in re.split(r"[,\s]+", str(spec or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(?:pdf|p)?(\d+)(?:[-–](\d+))?(?::(even|odd))?", part)
        if not m:
            raise lib.DigaError(f"pages '{spec}': give pdf pages as 56, 56,58, 20-578 or 20-578:even (every even page of the range)")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        ps = range(lo, hi + 1)
        if m.group(3):
            ps = [p for p in ps if p % 2 == (0 if m.group(3) == "even" else 1)]
        out.update(ps)
    bad = [p for p in out if p < 1 or (total and p > total)]
    if bad:
        raise lib.DigaError(f"pdf pages {sorted(bad)[:5]} are outside the book ({total} pages)")
    if not out:
        raise lib.DigaError("give the pages the limit is on (--pages)")
    return sorted(out)


def say_pages(pages: list[int]) -> str:
    if not pages:
        return "no page"
    if len(pages) == 1:
        return f"pdf {pages[0]}"
    if pages == list(range(pages[0], pages[-1] + 1)):
        return f"pdf {pages[0]}-{pages[-1]}"
    if all(b - a == 2 for a, b in zip(pages, pages[1:])):
        return f"every {'even' if pages[0] % 2 == 0 else 'odd'} pdf page {pages[0]}-{pages[-1]}"
    return "pdf " + ", ".join(map(str, pages[:12])) + (f" … ({len(pages)} pages)" if len(pages) > 12 else "")


def events(slug: str) -> list[dict]:
    p = path(slug)
    return lib.read_jsonl(p) if p.exists() else []


def limits(slug: str) -> dict[str, dict]:
    """{id: limit} in force (dropped ones left out), each with `whole`: {(page, element, row, col)} the agent said are printed whole."""
    out: dict[str, dict] = {}
    for e in events(slug):
        if e.get("event") == "limit":
            out[e["id"]] = {**e, "whole": set()}
        elif e.get("event") == "drop":
            out.pop(e.get("id"), None)
        elif e.get("event") == "whole" and e.get("id") in out:
            out[e["id"]]["whole"].update(tuple(x) for x in e.get("cells") or [])
    return out


def describe(lim: dict) -> str:
    where = (f"column '{lim['col']}'" if lim.get("col") else "") + (" in " if lim.get("col") and lim.get("region") else "") + (
        "the region " + " ".join(f"{v:.0f}" for v in lim["region"]) + " (permille of the page)" if lim.get("region") else "")
    return (f"{lim['id']} {say_pages(lim['pages'])}, {where or 'the whole page'}: lost from the scan ({lim['why']}). "
            f"Still visible: {lim['what']}")


def _inside(box, region) -> bool:
    if not box or not region:
        return False
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def on_cell(slug: str, page: int, col: str | None, box=None, lims: dict | None = None) -> dict | None:
    """The limit a cell of this page and column (its pin box, for a region) is under, or None."""
    for lim in (limits(slug) if lims is None else lims).values():
        if page not in lim["pages"]:
            continue
        if lim.get("col") and lim["col"] != col:
            continue
        if lim.get("region") and not _inside(box, lim["region"]):
            continue
        if not lim.get("col") and not lim.get("region"):
            continue        # a limit names a column or a region: never a whole page by default
        return lim
    return None


def cells_of(el, st: dict | None = None, lims: dict | None = None) -> dict[tuple[str, str], dict]:
    """{(row, col): limit} for the cells of an element under a limit."""
    slug = el.ref.slug
    lims = limits(slug) if lims is None else lims
    here = [l for l in lims.values() if el.ref.page in l["pages"]]
    if not here:
        return {}
    st = st or el.state()
    cols = {c["id"] for c in st["columns"]}
    boxes = {}
    if any(l.get("region") for l in here):
        from . import pin
        side = pin.load(el, st)
        boxes = {(c["row"], c["col"]): c.get("box") for c in (side or {}).get("cells") or []}
    out = {}
    for rid, cells in st["rows"].items():
        for c in cols:
            lim = on_cell(slug, el.ref.page, c, boxes.get((rid, c)), {l["id"]: l for l in here})
            if lim:
                out[(rid, c)] = lim
    return out


def held(value) -> bool:
    """A cell that holds only what is printed under a limit: a held form ('312,74?', '?,???'), or nothing printed at all."""
    v = str(value or "").strip()
    return not v or "?" in v


def accepted(el, st: dict, i: dict, under: dict | None = None) -> dict | None:
    """The limit an open doubt is accepted under (its cell is under a limit and holds only what is printed), or None."""
    r, c = i.get("row"), i.get("col")
    if not (r and c) or r not in st["rows"]:
        return None
    under = cells_of(el, st) if under is None else under
    lim = under.get((r, c))
    return lim if lim and held(st["rows"][r].get(c)) else None


def whole_figures(el, st: dict | None = None, lims: dict | None = None) -> list[tuple[str, str, str, dict]]:
    """Cells under a limit that hold a whole figure (no '?') the agent has not said is printed whole: [(row, col, value, limit)]."""
    st = st or el.state()
    out = []
    for (r, c), lim in cells_of(el, st, lims).items():
        v = str(st["rows"][r].get(c) or "").strip()
        if not v or "?" in v or not re.search(r"\d", v):
            continue
        if (el.ref.page, el.ref.element, r, c) in lim["whole"]:
            continue
        out.append((r, c, v, lim))
    return out


def add(slug: str, pages: list[int], col: str | None, region, why: str, what: str, seen: str, by: str) -> dict:
    if why not in PRINT_WHY:
        raise lib.DigaError(f"--why says what took it from the scan: one of {', '.join(PRINT_WHY)}")
    if not col and not region:
        raise lib.DigaError("a limit names what it covers: --column COL (that column of every table on those pages) and/or --region x0,y0,x1,y1")
    for k, v in (("--what", what), ("--seen", seen)):
        if len((v or "").strip()) < 10:
            raise lib.DigaError(f"{k} \"…\" in words: {'what is still visible (the leading digits, the first letters …)' if k == '--what' else 'what the print shows there'}")
    return lib.append_jsonl(path(slug), lambda ex: {
        "event": "limit", "id": f"L{sum(1 for e in ex if e.get('event') == 'limit') + 1:03d}", "pages": pages, "col": col, "region": region,
        "why": why, "what": what.strip(), "seen": seen.strip(), "by": by, "at": lib.now()})


def drop(slug: str, lid: str, reason: str, by: str) -> dict:
    if lid not in limits(slug):
        raise lib.DigaError(f"{slug} has no limit {lid} in force")
    return lib.append_jsonl(path(slug), lambda ex: {"event": "drop", "id": lid, "reason": reason, "by": by, "at": lib.now()})


def mark_whole(slug: str, lid: str, cells: list[tuple], seen: str, by: str) -> dict:
    return lib.append_jsonl(path(slug), lambda ex: {"event": "whole", "id": lid, "cells": [list(c) for c in cells], "seen": seen, "by": by,
                                                    "at": lib.now()})


def form_fits(form: str, value: str) -> str | None:
    """Why a held form does not stand for what the cell holds now (None when it does): the form keeps the characters it shows in
    place ('312,74?' for '312,742'), a '?' for each one lost; a form with more characters than the cell is refused only when the
    shown digits disagree with the cell's."""
    f, v = str(form).strip(), str(value or "").strip()
    if "?" not in f:
        return "a held form has a '?' for each character the scan lost (a figure printed whole: --whole)"
    if not re.fullmatch(r"[\d?.,'\s -]+", f):
        return "a held form is the figure's characters and '?'"
    if not v or "?" in v:
        return None         # nothing to compare: the cell held nothing, or a form already
    shown = [(k, ch) for k, ch in enumerate(f) if ch.isdigit()]
    if len(f) == len(v) and any(v[k] != ch for k, ch in shown):
        return f"the form shows digits the cell's '{v}' does not have where it has them"
    return None


def for_export(slug: str, page: int) -> list[dict]:
    return [{"id": l["id"], "column": l.get("col"), "region": l.get("region"), "pages": say_pages(l["pages"]), "why": l["why"],
             "still_visible": l["what"], "seen": l["seen"], "by": l["by"], "at": l["at"]}
            for l in limits(slug).values() if page in l["pages"]]
