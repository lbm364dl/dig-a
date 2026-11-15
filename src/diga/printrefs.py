"""Printed references (R69): what a page prints that points elsewhere in the book, each with its target, recorded once.

A reference is a footnote mark (a raised key on a figure or label, '(1)' in a header cell), "See notes at end of table", "(continued)",
"see Table 12", "voir page 45", "cf. Art. 62", "Eq. (3)", "Fig. 41", a units or abbreviations key printed once for a section, a symbol
explained in a legend. dig-a finds some itself and they are listed here with the ones an agent records:

  mark      footnote marks of a table, from the reading (cite.table_marks: keys set aside, marks in cells, marks in header cells)
  text      references in running text (R56: blocks.references: Eq. (3), Fig. 41, Art. 62)
  recorded  what an agent recorded by hand (`dig-a refs REF --add …`): any kind, printed words, where, target

A target is one of
  element   an element (or a line of one) of the book: {"type": "element", "ref": "slug/pN/el", "row"?}. Extracted, or to be extracted:
            a unit may make that element on a page outside its own (the gate allows exactly the elements its references name)
  place     a pdf page (and a box when looked at) that is not extracted: {"type": "place", "page", "box"?}; a link is enough
  external  another work (a citation of a source): {"type": "external", "text"}; never chased
  none      not found, with why and what was looked at: {"type": "none", "because": not-printed|not-a-mark|not-found, "looked"}

Stored as `xref` events on the element where the reference is printed: {kind, row?, col?, mark?, key?, text?, target, why?}; a
later `xref` with `withdraws: N` takes one back. A recorded `note` reference with a mark and no row stands for every mark of that
kind in the element ('the notes of this table are on p110': `--kind note --to p110/footnotes`, all marks; `--mark 3` for one).

At hand-in (harness.verify, `refs_bound`) every reference on the unit's pages has a target; a recorded element target exists.
"""
from __future__ import annotations

import re

from . import lib
from .element import Element, all_elements

KINDS = ("note", "continuation", "table", "figure", "equation", "article", "page", "section", "key", "other")
BECAUSE = ("not-printed", "not-a-mark", "not-found")
OK = ("linked", "place", "external", "none")          # statuses a hand-in accepts; "unresolved" is refused


# ---- the record ------------------------------------------------------------------------------------------------------------------

def recorded(el: Element, evs: list | None = None) -> list[dict]:
    """The references recorded on an element, in force: [{n, kind, row, col, mark, key, text, target, why, by, at}]."""
    evs = el.events() if evs is None else evs
    out, gone = [], set()
    for e in evs:
        if e["event"] != "xref":
            continue
        if e.get("withdraws"):
            gone.add(e["withdraws"])
            continue
        out.append({"kind": e.get("what"), **{k: e.get(k) for k in ("n", "row", "col", "mark", "key", "text", "target", "why", "by", "at")}})
    return [r for r in out if r["n"] not in gone]


def _page_of(s: str) -> int:
    m = re.fullmatch(r"(?:pdf\s*)?p?0*(\d+)", s.strip())
    if not m:
        raise lib.FolioError(f"'{s}': a pdf page is pN")
    return int(m.group(1))


def parse_target(base: lib.Ref, to: str | None = None, place: str | None = None, external: str | None = None,
                 none: str | None = None, looked: str | None = None, box: list | None = None) -> dict:
    """One target from the command line. `to`: pN/ELEMENT[/ROW] or SLUG/pN/ELEMENT[/ROW] (need not be extracted yet);
    `place`: pN; `external`: the work cited; `none`: not-printed | not-a-mark | not-found, with `looked`."""
    given = [x for x in (to, place, external, none) if x]
    if len(given) != 1:
        raise lib.FolioError("give one target: --to pN/ELEMENT[/ROW] (an element of the book, extracted or to extract), --place pN "
                             "(a page not extracted), --external \"the work cited\", or --none not-printed|not-a-mark|not-found --looked \"…\"")
    if to:
        t = to.strip().strip("/")
        parts = t.split("/")
        ref = lib.Ref.parse(f"{base.slug}/{t}") if re.fullmatch(r"p0*\d+", parts[0]) else lib.Ref.parse(t)
        if ref.slug != base.slug:
            raise lib.FolioError(f"--to {to}: another book; a reference outside this book is --external")
        if ref.page is None or not ref.element:
            raise lib.FolioError(f"--to {to}: an element is pN/ELEMENT (a page alone is --place pN)")
        if ref.col:
            raise lib.FolioError(f"--to {to}: a reference points at an element or one of its lines, not a cell")
        out = {"type": "element", "ref": str(lib.Ref(ref.slug, ref.page, ref.element))}
        if ref.row:
            out["row"] = ref.row
        return out
    if place:
        out = {"type": "place", "page": _page_of(place)}
        if box:
            out["box"] = [float(x) for x in box]
        return out
    if external:
        return {"type": "external", "text": external.strip()}
    if none not in BECAUSE:
        raise lib.FolioError(f"--none {none}: one of {', '.join(BECAUSE)}")
    if not (looked or "").strip():
        raise lib.FolioError("--none needs --looked \"what you looked at\" (the end of the table, its last page, the section's notes page …)")
    return {"type": "none", "because": none, "looked": looked.strip()}


def record(el: Element, kind: str, target: dict, by: str, row: str | None = None, col: str | None = None, mark: str | None = None,
           key: str | None = None, text: str | None = None, why: str | None = None) -> dict:
    """Record a printed reference on the element where it is printed."""
    if kind not in KINDS:
        raise lib.FolioError(f"--kind {kind}: one of {', '.join(KINDS)}")
    st = el.state()
    if row and row not in st["rows"]:
        raise lib.FolioError(f"{el.ref} has no row {row}")
    if col and col not in {c["id"] for c in st["columns"]}:
        raise lib.FolioError(f"{el.ref} has no column {col}")
    if not (text or "").strip() and kind != "note":          # a table's notes: the marks are what is printed
        raise lib.FolioError("--printed \"the words printed\" (what on the page points elsewhere: 'See notes at end of table', 'see Table 12')")
    if target["type"] in ("place", "none") and not (why or "").strip():
        raise lib.FolioError("--why \"…\" one line: " + ("why a link to the page is enough and nothing is extracted" if target["type"] == "place"
                                                      else "why there is no target (what the mark is, or that the book prints no note)"))
    if target["type"] == "place" and kind == "note":
        raise lib.FolioError("a note is part of what its table says: extract it (an element on its page, --to pN/footnotes), "
                             "or say there is none (--none … --looked …)")
    return el._append("xref", by, what=kind, row=row, col=col, mark=mark, key=key, text=(text or "").strip() or None, target=target,
                      why=(why or "").strip() or None)


def withdraw(el: Element, n: int, why: str, by: str) -> dict:
    if not any(r["n"] == n for r in recorded(el)):
        raise lib.FolioError(f"{el.ref} has no recorded reference x{n} in force (dig-a refs {el.ref})")
    return el._append("xref", by, withdraws=n, why=why)


# ---- targets ---------------------------------------------------------------------------------------------------------------------

def target_view(t: dict | None) -> dict:
    """A target as it stands now: {type, ref?, row?, page?, box?, text?, label, exists?}."""
    if not t:
        return {"type": None, "label": "no target"}
    if t["type"] == "element":
        ref = lib.Ref.parse(t["ref"])
        el = Element(ref)
        out = {"type": "element", "ref": t["ref"], "row": t.get("row"), "page": ref.page}
        if not el.exists():
            return {**out, "exists": False, "label": f"{ref.element} on pdf {ref.page}, not extracted yet"}
        st = el.state()
        name = st.get("name") or ref.element
        if t.get("row"):
            cells = st["rows"].get(t["row"])
            if cells is None:
                return {**out, "exists": False, "label": f"{name}, pdf {ref.page}: no line {t['row']}"}
            text = " ".join((v or "").strip() for v in cells.values() if (v or "").strip())
            from .cite import _row_box
            from . import pin
            try:
                side = pin.load(el, st)
            except Exception:          # noqa: BLE001
                side = None
            return {**out, "exists": True, "text": text[:400], "box": _row_box(side, t["row"]) if side else None,
                    "label": f"{name}, pdf {ref.page}"}
        return {**out, "exists": not st.get("retired"), "text": name, "label": f"{name}, pdf {ref.page}"}
    if t["type"] == "place":
        return {"type": "place", "page": t["page"], "box": t.get("box"), "label": f"printed on pdf {t['page']} (not extracted)"}
    if t["type"] == "external":
        return {"type": "external", "text": t.get("text"), "label": f"another work: {t.get('text')}"}
    return {"type": "none", "because": t.get("because"), "looked": t.get("looked"),
            "label": {"not-printed": "the book prints no note for it", "not-a-mark": "not a reference (e.g. an exponent or a unit)",
                      "not-found": "not found"}.get(t.get("because"), "none") + (f"; looked at: {t.get('looked')}" if t.get("looked") else "")}


def status_of(t: dict | None) -> str:
    if not t:
        return "unresolved"
    if t["type"] == "element":
        return "linked" if target_view(t).get("exists") else "unresolved"
    return t["type"]


# ---- the references of an element -----------------------------------------------------------------------------------------------

def references(el: Element, st: dict | None = None, text_refs: bool = True) -> list[dict]:
    """Every reference printed in the element: [{source: mark|text|recorded, kind, row, col, cols?, text, mark?, key?, status,
    target (target_view), via?, why?, n?}]. Status: linked, place, external, none, or unresolved (with why)."""
    from . import cite
    st = el.state() if st is None else st
    if not st.get("base") or st.get("retired"):
        return []
    recs = recorded(el)
    used = set()
    out = []
    if st["kind"] == "table" and not cite.FN_EL.match(el.ref.element):
        tm = cite.table_marks(el, st)
        for rc, links in tm["cells"].items():
            row, _, col = rc.partition("|")
            for L in links:
                out.append(_mark_ref(L, row, col, None))
        for h in tm["header"]:
            for L in h["marks"]:
                out.append(_mark_ref(L, None, None, h))
        used |= {x["n"] for x in out if x.get("n")}
    if text_refs and st["kind"] == "text":
        from . import blocks
        try:
            trs = blocks.text_view(el, st, None)["references"]
        except Exception:          # noqa: BLE001  (a text that cannot be laid out still has its recorded references)
            trs = []
        for r in trs:
            rec = next((x for x in recs if x["row"] == r["row"] and x["n"] not in used
                        and ((x.get("key") and x["key"] == r["key"] and x["kind"] == r["kind"]) or (x.get("text") and x["text"] == r["text"]))), None)
            if rec:
                used.add(rec["n"])
                tv = target_view(rec["target"])
                out.append({"source": "text", "kind": r["kind"], "row": r["row"], "col": None, "text": r["text"], "key": r["key"],
                            "status": status_of(rec["target"]), "target": tv, "via": "recorded", "why": rec.get("why"), "n": rec["n"]})
            elif r.get("target"):
                t = r["target"]
                out.append({"source": "text", "kind": r["kind"], "row": r["row"], "col": None, "text": r["text"], "key": r["key"],
                            "status": "linked", "target": {"type": "element", "exists": True, **t}, "via": t.get("how")})
            else:
                out.append({"source": "text", "kind": r["kind"], "row": r["row"], "col": None, "text": r["text"], "key": r["key"],
                            "status": "unresolved", "target": None, "why": r.get("unresolved")})
    for rec in recs:
        if rec["n"] in used or (rec["kind"] == "note" and (rec.get("mark") or not rec.get("text"))):
            continue          # where a table's marks lead: shown on the marks it resolves
        out.append({"source": "recorded", "kind": rec["kind"], "row": rec.get("row"), "col": rec.get("col"), "text": rec.get("text"),
                    "mark": rec.get("mark"), "key": rec.get("key"), "status": status_of(rec["target"]), "target": target_view(rec["target"]),
                    "why": rec.get("why"), "n": rec["n"], "by": rec.get("by")})
    return out


def _mark_ref(L: dict, row, col, h) -> dict:
    base = {"source": "mark", "kind": "note", "row": row or None, "col": col or None, "mark": L["mark"], "text": f"({L['mark']})"}
    if h:
        base.update(cols=h["cols"], header=h["text"])
    if L.get("n"):
        base["n"] = L["n"]
    if not L.get("missing"):
        return {**base, "status": "linked", "via": L.get("via"),
                "target": {"type": "element", "exists": True, "ref": L["ref"], "row": L["row"], "page": L["page"], "text": L.get("text"),
                           "box": L.get("box"), "label": f"footnote ({L['mark']}), pdf {L['page']}"}}
    if L.get("none"):
        return {**base, "status": "none", "why": L.get("why"), "target": target_view({"type": "none", "because": L.get("because"), "looked": L.get("looked")})}
    if L.get("external"):
        return {**base, "status": "external", "why": L.get("why"), "target": target_view({"type": "external", "text": L.get("external")})}
    return {**base, "status": "unresolved", "target": None, "why": L.get("why") or "no footnote with this mark on this page, the next or the one before, "
            "and no place recorded for this table's notes"}


def problems(els: list[Element]) -> list[str]:
    """At hand-in: every reference printed on these elements has a target."""
    out = []
    for el in els:
        try:
            refs = references(el)
        except Exception as e:          # noqa: BLE001
            out.append(f"{el.ref}: its references could not be read ({e})")
            continue
        bad = [r for r in refs if r["status"] not in OK]
        if not bad:
            continue
        marks = [r for r in bad if r["source"] == "mark"]
        other = [r for r in bad if r["source"] != "mark"]
        if marks:
            show = ", ".join(sorted({f"({r['mark']})" for r in marks}))
            where = "; ".join(sorted({(f"{r['row']}/{r['col']}" if r.get("row") else f"head '{r.get('header')}'") for r in marks}))[:160]
            out.append(f"{el.ref}: {len(marks)} footnote marks {show} lead to no footnote ({where}). Notes belong to the table wherever "
                       f"they are printed: at the end of the table, at the foot of its last page, on a notes page of the section. Look "
                       f"there (dig-a page, dig-a view, dig-a find for the mark or 'notes'), extract the notes as an element on their page "
                       f"if they are not (dig-a refs {el.ref} --add --kind note --to pN/footnotes first: that lets you make it), part of "
                       f"the table's item, and link: dig-a refs {el.ref} --add --kind note --to pN/footnotes [--mark M]. The book prints no "
                       f"note for a mark, or it is not a mark (an exponent, a unit): dig-a refs {el.ref}[/ROW/COL] --add --kind note "
                       f"--mark M --none not-printed|not-a-mark --looked \"what you looked at\" --why \"…\". "
                       f"See them all: dig-a refs {el.ref.slug}/p{el.ref.page} --list")
        for r in other:
            out.append(f"{el.ref}/{r.get('row') or ''}: '{r.get('text')}' ({r['kind']}) has no target: {r.get('why') or ''}. "
                       f"Find what it points at and record it: dig-a refs {el.ref}/{r.get('row') or 'ROW'} --add --kind {r['kind']} "
                       f"--printed \"{r.get('text') or '…'}\" --to pN/ELEMENT (extracted, or extract it when your pages cannot be read "
                       f"without it) | --place pN --why \"…\" | --external \"…\" | --none not-found --looked \"…\" --why \"…\"")
    return out


# ---- work outside a unit's pages ------------------------------------------------------------------------------------------------

def outside_targets(slug: str, pages) -> dict[tuple[int, str], list[str]]:
    """Elements outside these pages that references recorded on these pages point at: {(page, element): [the citing element refs]}.
    A unit may make and work these elements (the gate, runner.gate_check), and is held to them at hand-in like its own."""
    pages = set(pages)
    out: dict = {}
    for el in all_elements(slug, pages=pages):
        for r in recorded(el):
            t = r.get("target") or {}
            if t.get("type") != "element":
                continue
            ref = lib.Ref.parse(t["ref"])
            if ref.page not in pages:
                out.setdefault((ref.page, ref.element), []).append(str(el.ref))
    return out


def outside_elements(slug: str, pages) -> list[Element]:
    """The elements a unit made (or links to) outside its own pages that exist."""
    out = []
    for (p, e) in sorted(outside_targets(slug, pages)):
        el = Element(lib.Ref(slug, p, e))
        if el.exists() and not el.state().get("retired"):
            out.append(el)
    return out


def made_for_others(slug: str, pages) -> list[str]:
    """Elements on these pages that references printed on other pages point at (made by the unit of those pages, or to be): for the
    brief of the unit that owns these pages, so it keeps them and does not make them again."""
    pages = set(pages)
    out = []
    root = lib.source_dir(slug) / "pages"
    for log in sorted(root.glob("*/*/events.jsonl")):
        if int(log.parent.parent.name) in pages:
            continue
        if '"xref"' not in log.read_text(errors="replace"):
            continue
        el = Element(lib.Ref(lib.source(slug)["slug"], int(log.parent.parent.name), log.parent.name))
        for r in recorded(el):
            t = r.get("target") or {}
            if t.get("type") == "element":
                ref = lib.Ref.parse(t["ref"])
                if ref.page in pages:
                    out.append(f"p{ref.page}/{ref.element} ({r['kind']} of p{el.ref.page}/{el.ref.element}"
                               f"{'' if Element(ref).exists() else ', not extracted yet'})")
    return sorted(set(out))


# ---- notes of a table: where its marks lead -------------------------------------------------------------------------------------

def note_record(recs: list[dict], mark: str, row: str | None, col: str | None) -> dict | None:
    """The recorded note reference that covers a mark at a cell (or a header cell: row None): the most specific one."""
    best, score = None, 0
    for r in recs:
        if r["kind"] != "note":
            continue
        if r.get("mark") and r["mark"] != mark:
            continue
        if r.get("row") and not r.get("col") and not r.get("mark") and r.get("text"):
            s = 1               # "See notes at end of table" printed in the title line: where all the table's notes are
        elif r.get("row"):
            if r["row"] != row or (r.get("col") and r["col"] != col):
                continue
            s = 4 if r.get("col") else 3
        else:
            s = 2 if r.get("mark") else 1
        if s >= score:
            best, score = r, s
    return best


_ITEM_CACHE: dict = {}
_PART_CACHE: dict = {}


def item_notes(el: Element) -> list[str]:
    """The notes of the item the element is part of: its parts that are footnotes (by id or role) and the note targets recorded on
    its other parts (a table that goes on over pages shares its notes: say it once, on any part, or make the notes part of the item)."""
    from . import cite, items
    try:
        pk = (str(el.ref), el.log.stat().st_mtime_ns, el.log.stat().st_size)
    except OSError:
        return []
    if pk not in _PART_CACHE:          # asked once per mark: the element's own log read once while it is unchanged
        _PART_CACHE[pk] = items.part_of(el)
    p = _PART_CACHE[pk]
    if not p:
        return []
    m = items.items(el.ref.slug).get(p["item"])
    if not m:
        return []
    pages = m.get("pdf_pages") or []
    root = lib.source_dir(el.ref.slug) / "pages"
    logs = sorted(l for pg in pages for l in root.glob(f"{int(pg):04d}/*/events.jsonl"))
    mp = lib.source_dir(el.ref.slug) / "map.jsonl"
    sig = (tuple((str(l), l.stat().st_mtime_ns, l.stat().st_size) for l in logs), mp.stat().st_mtime_ns, mp.stat().st_size)
    ck = (el.ref.slug, p["item"])
    if ck in _ITEM_CACHE and _ITEM_CACHE[ck][0] == sig:
        return _ITEM_CACHE[ck][1]
    out = []
    for log in logs:
        other = Element(lib.Ref(el.ref.slug, int(log.parent.parent.name), log.parent.name))
        q = items.part_of(other)
        if not q or q["item"] != p["item"] or other.state().get("retired"):
            continue
        if cite.FN_EL.match(other.ref.element) or re.search(r"foot|note", q.get("role") or "", re.I):
            out.append(str(other.ref))
        for r in recorded(other):
            t = r.get("target") or {}
            if r["kind"] == "note" and t.get("type") == "element" and not r.get("mark") and not r.get("col") and (not r.get("row") or r.get("text")):
                out.append(t["ref"])
    out = list(dict.fromkeys(out))
    _ITEM_CACHE[ck] = (sig, out)
    return out


# ---- listing ---------------------------------------------------------------------------------------------------------------------

def say_ref(el: Element, r: dict) -> str:
    where = f"{el.ref}" + (f"/{r['row']}" if r.get("row") else "") + (f"/{r['col']}" if r.get("col") else "") + (f" head '{r['header']}'" if r.get("header") else "")
    words = r.get("text") or ""
    t = r.get("target") or {}
    if r["status"] == "linked":
        got = f"-> {t.get('label') or t.get('ref')}" + (f": {str(t.get('text'))[:70]!r}" if t.get("text") else "") + (f"  [{r['via']}]" if r.get("via") else "")
    elif r["status"] in ("place", "external", "none"):
        got = f"-> {t.get('label')}" + (f"  ({r['why']})" if r.get("why") else "")
    else:
        got = f"UNRESOLVED: {r.get('why') or ''}"
    return f"{where}  {r['kind']} {words!r} {got}" + (f"  x{r['n']}" if r.get("n") else "")
