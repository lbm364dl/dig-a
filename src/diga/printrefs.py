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


def searchable(slug: str) -> tuple[int, int, list[int]]:
    """(pages that can be searched, pages of the book, the pages that cannot): a page can be searched when the PDF has a text layer
    or the page has word boxes (`dig-a ocr`). "Not printed anywhere in the book" can only be said of a book searched whole."""
    from . import pdf, words
    src = lib.source(slug)
    n = int(src["pdf_pages"])
    if src.get("text_layer"):
        return n, n, []
    rough = pdf.ocr_have(slug)
    missing = [p for p in range(1, n + 1) if p not in rough and not words.words_path(slug, p).exists()]
    return n - len(missing), n, missing


def page_text_lines(slug: str, page: int) -> list[str]:
    """A page's printed lines for searching, from whatever machine reading it has: the rough line OCR, else its word boxes."""
    from . import pdf, words
    if page in pdf.ocr_have(slug):
        return pdf.page_lines(slug, page) or []
    toks = words.tokens(slug, page)
    if not toks:
        return []
    import statistics
    from . import lines as L
    toks = [t for t in toks if t["text"].strip()]
    H = statistics.median([t["box"][3] - t["box"][1] for t in toks]) if toks else 4.0
    return [" ".join(t["text"] for t in seg) for seg in L.reading_order(toks, H)]


def scan_gaps(slug: str) -> list[str]:
    """Printed pages the scan does not have, told by the page numbers seen: two scanned pages next to each other in the scan's run
    whose printed numbers are further apart than the pages between them ('pdf 4 prints 4, pdf 6 prints 13: printed 5-12 are not all
    in the scan'). A key printed on a page the scan lacks cannot be called "not printed"."""
    from . import contents
    known = contents.known_pages(slug)
    out = []
    for series in sorted({v[0] for v in known.values()}):
        pts = sorted((p, v[1]) for p, v in known.items() if v[0] == series)
        for (p1, n1), (p2, n2) in zip(pts, pts[1:]):
            if n2 - n1 > p2 - p1:
                lost = (n2 - n1) - (p2 - p1)
                out.append(f"pdf {p1} prints {n1} and pdf {p2} prints {n2}: {lost} printed page{'s' if lost > 1 else ''} between {n1} and {n2} "
                           f"{'are' if lost > 1 else 'is'} not in the scan")
    return out


def _runs(pages: list[int]) -> str:
    out, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        out.append(str(pages[i]) if i == j else f"{pages[i]}-{pages[j]}")
        i = j + 1
    return ",".join(out)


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
        raise lib.DigaError(f"'{s}': a pdf page is pN")
    return int(m.group(1))


def parse_target(base: lib.Ref, to: str | None = None, place: str | None = None, external: str | None = None,
                 none: str | None = None, looked: str | None = None, box: list | None = None) -> dict:
    """One target from the command line. `to`: pN/ELEMENT[/ROW] or SLUG/pN/ELEMENT[/ROW] (need not be extracted yet);
    `place`: pN; `external`: the work cited; `none`: not-printed | not-a-mark | not-found, with `looked`."""
    given = [x for x in (to, place, external, none) if x]
    if len(given) != 1:
        raise lib.DigaError("give one target: --to pN/ELEMENT[/ROW] (an element of the book, extracted or to extract), --place pN "
                             "(a page not extracted), --external \"the work cited\", or --none not-printed|not-a-mark|not-found --looked \"…\"")
    if to:
        t = to.strip().strip("/")
        parts = t.split("/")
        ref = lib.Ref.parse(f"{base.slug}/{t}") if re.fullmatch(r"p0*\d+", parts[0]) else lib.Ref.parse(t)
        if ref.slug != base.slug:
            raise lib.DigaError(f"--to {to}: another book; a reference outside this book is --external")
        if ref.page is None or not ref.element:
            raise lib.DigaError(f"--to {to}: an element is pN/ELEMENT (a page alone is --place pN)")
        if ref.col:
            raise lib.DigaError(f"--to {to}: a reference points at an element or one of its lines, not a cell")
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
        raise lib.DigaError(f"--none {none}: one of {', '.join(BECAUSE)}")
    if not (looked or "").strip():
        raise lib.DigaError("--none needs --looked \"what you looked at\" (the end of the table, its last page, the section's notes page …)")
    return {"type": "none", "because": none, "looked": looked.strip()}


def record(el: Element, kind: str, target: dict, by: str, row: str | None = None, col: str | None = None, mark: str | None = None,
           key: str | None = None, text: str | None = None, why: str | None = None) -> dict:
    """Record a printed reference on the element where it is printed."""
    if kind not in KINDS:
        raise lib.DigaError(f"--kind {kind}: one of {', '.join(KINDS)}")
    st = el.state()
    if row and row not in st["rows"]:
        raise lib.DigaError(f"{el.ref} has no row {row}")
    if col and col not in {c["id"] for c in st["columns"]}:
        raise lib.DigaError(f"{el.ref} has no column {col}")
    if not (text or "").strip() and kind != "note":          # a table's notes: the marks are what is printed
        raise lib.DigaError("--printed \"the words printed\" (what on the page points elsewhere: 'See notes at end of table', 'see Table 12')")
    if target["type"] in ("place", "none") and not (why or "").strip():
        raise lib.DigaError("--why \"…\" one line: " + ("why a link to the page is enough and nothing is extracted" if target["type"] == "place"
                                                      else "why there is no target (what the mark is, or that the book prints no note)"))
    if target["type"] == "place" and kind == "note":
        raise lib.DigaError("a note is part of what its table says: extract it (an element on its page, --to pN/footnotes), "
                             "or say there is none (--none … --looked …)")
    return el._append("xref", by, what=kind, row=row, col=col, mark=mark, key=key, text=(text or "").strip() or None, target=target,
                      why=(why or "").strip() or None)


def withdraw(el: Element, n: int, why: str, by: str) -> dict:
    if not any(r["n"] == n for r in recorded(el)):
        raise lib.DigaError(f"{el.ref} has no recorded reference x{n} in force (dig-a refs {el.ref})")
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


def searched_whole(t: dict, slug: str | None) -> bool:
    """Was "not printed" said of a book searched whole? The verdict carries how much could be searched when it was given; one given
    before that was recorded stands only where the book has a text layer (every page could always be searched)."""
    sr = t.get("searched")
    if sr:
        if sr.get("pages", 0) < sr.get("of", 1):
            return False
        try:                      # every scanned page was searched, but the scan lacks printed pages: "printed nowhere" cannot be said
            return not scan_gaps(slug) if slug else True
        except Exception:          # noqa: BLE001
            return True
    try:
        return bool(slug and lib.source(slug).get("text_layer"))
    except Exception:          # noqa: BLE001
        return False


NOT_WHOLE = ("said to be printed nowhere, but part of the book could not be searched or the scan lacks printed pages: dig-a find BOOK \"…\" --whole, "
             "then link it, or --none not-found --looked \"which printed pages the scan lacks\"")


def status_of(t: dict | None, slug: str | None = None) -> str:
    if not t:
        return "unresolved"
    if t["type"] == "none" and t.get("because") == "not-printed" and slug and not searched_whole(t, slug):
        return "unresolved"
    if t["type"] == "element":
        return "linked" if target_view(t).get("exists") else "unresolved"
    return t["type"]


# ---- the references of an element -----------------------------------------------------------------------------------------------

# ---- conventions: a way of printing figures that means something, explained once in the book ---------------------------------------

CONVENTIONS = {"( )": "figures printed in parentheses", "italic": "figures printed in italics", "bold": "figures printed in bold"}
_PAREN = re.compile(r"^\s*[*†‡§]?\s*\(\s*[\d][\d\s.,]*\)\s*$")
_ITAL = re.compile(r"^\s*\*[^*]*\d[^*]*\*\s*$")
_BOLD = re.compile(r"^\s*\*\*[^*]*\d[^*]*\*\*\s*$")
_KEYS: dict = {}


def conventions(st: dict) -> dict[str, list[str]]:
    """{convention: [row/col …]} for a table: figures in parentheses, in italics or in bold (from the cells and their markup). A
    convention used in a table means something the book says once (its explanatory notes, the head of the section): R69."""
    out: dict = {}
    marked = st.get("marked") or {}
    for rid, cells in st["rows"].items():
        for col, v in cells.items():
            m = marked.get((rid, col)) or ""
            for name, hit in (("( )", _PAREN.match(str(v or ""))), ("bold", _BOLD.match(m)), ("italic", _ITAL.match(m) and not _BOLD.match(m))):
                if hit:
                    out.setdefault(name, []).append(f"{rid}/{col}")
    return out


def book_wide(kind: str | None, mark: str | None) -> bool:
    """A reference whose answer holds for the whole book: a key (a way of printing, a symbol explained once), or a note on a symbol
    (an asterisk, a dagger: not a numbered note, which is each table's own)."""
    return bool(mark) and (kind == "key" or (kind == "note" and not re.search(r"[0-9A-Za-z]", str(mark))))


def series_looked(t: dict | None, slug: str | None) -> bool:
    """R136: was a "nothing explains it" about a book-wide key said after looking in the other editions of the book's series too (a
    search dig-a kept: `dig-a find BOOK … --series`), or has the book no other edition in the library?"""
    if not t or t.get("type") != "none":
        return True
    if (t.get("searched") or {}).get("series"):
        return True
    try:
        from . import series
        return not (slug and series.members(slug))
    except Exception:          # noqa: BLE001
        return False


SERIES_FIND_DAYS = 14


def series_search(slug: str) -> dict | None | bool:
    """R136: the latest search of this book's series dig-a kept (`dig-a find BOOK … --series` or `--library`, within SERIES_FIND_DAYS),
    covering every other edition in the library: {at, pattern, scope, books: {slug: {hits, pages, of}}}. None when the book has no
    other edition (nothing to look in); False when it has and no such search was kept."""
    import json
    from datetime import datetime, timedelta, timezone
    from . import series
    others = set(series.members(slug))
    if not others:
        return None
    f = lib.home() / "cache" / lib.source(slug)["slug"] / "finds.jsonl"
    if not f.exists():
        return False
    since = datetime.now(timezone.utc) - timedelta(days=SERIES_FIND_DAYS)
    best = False
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            at = datetime.fromisoformat(r["at"])
        except Exception:          # noqa: BLE001
            continue
        if at >= since and others <= set(r.get("books") or {}):
            best = r
    return best


def _key_rank(r: dict, slug: str) -> int:
    """Which of several records of one book-wide key speaks for the book: one that found it, then one that looked in the series too."""
    t = r.get("target") or {}
    if t.get("type") != "none":
        return 3
    return 2 if series_looked(t, slug) else 1


def book_keys(slug: str) -> dict[str, dict]:
    """{convention or mark: the recorded key reference} over the whole book: a key found once holds for every table that uses it.
    Of several records of one key, the one that found it speaks for the book, then one that looked in the series too, then the first."""
    import time
    hit = _KEYS.get(slug)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    from .element import all_elements
    out: dict = {}
    for e in all_elements(slug):
        try:
            for r in recorded(e):
                if not r.get("mark") or status_of(r["target"], slug) == "unresolved":
                    continue
                # a key of the book; or a symbol found to have no explanation in this copy: that holds for every table that prints it
                if r["kind"] == "key" or (book_wide(r["kind"], r["mark"]) and r["target"].get("type") in ("none", "external")):
                    have = out.get(r["mark"])
                    if have is None or _key_rank(r, slug) > _key_rank(have, slug):
                        out[r["mark"]] = {**r, "at_ref": str(e.ref)}
        except Exception:          # noqa: BLE001
            continue
    _KEYS[slug] = (time.time(), out)
    return out


def book_stated(slug: str) -> list[dict]:
    """R136: the book-wide keys recorded as explained nowhere, once for the book: [{mark, what, at, looked, why, series: bool}]."""
    out = []
    for mark, r in sorted(book_keys(slug).items()):
        t = r.get("target") or {}
        if t.get("type") != "none":
            continue
        out.append({"mark": mark, "what": CONVENTIONS.get(mark) or f"the mark {mark}", "at": r["at_ref"], "because": t.get("because"),
                    "looked": t.get("looked"), "why": r.get("why"), "series": series_looked(t, slug),
                    "books": sorted(b for b in ((t.get("searched") or {}).get("series") or {}).get("books") or {} if b != slug)})
    return out


def convention_refs(el: Element, st: dict, recs: list[dict]) -> list[dict]:
    if st.get("kind") != "table":
        return []
    out = []
    keys = None
    for name, where in conventions(st).items():
        rec = next((r for r in reversed(recs) if r["kind"] == "key" and r.get("mark") == name), None)      # the latest in force
        if rec is None or status_of(rec["target"], el.ref.slug) == "unresolved":
            keys = book_keys(el.ref.slug) if keys is None else keys
            rec = keys.get(name) or rec
        base = {"source": "convention", "kind": "key", "row": None, "col": None, "mark": name, "text": CONVENTIONS[name],
                "cells": where[:12], "n_cells": len(where)}
        if rec and status_of(rec["target"], el.ref.slug) != "unresolved":
            out.append({**base, "status": status_of(rec["target"], el.ref.slug), "target": target_view(rec["target"]), "via": "recorded" if not rec.get("at_ref") else f"the book's key, recorded at {rec['at_ref']}",
                        "why": rec.get("why"), "n": rec.get("n")})
        else:
            out.append({**base, "status": "unresolved", "target": None,
                        "why": f"{len(where)} {CONVENTIONS[name]} ({', '.join(where[:4])}{' …' if len(where) > 4 else ''}) and nothing recorded says what that means: "
                               f"the book says it once (explanatory notes, the head of the section, a notes page): dig-a find {el.ref.slug} \"parenthes|brackets|italic\" --whole, "
                               f"then in the other editions of its series (R136): the same with --series; "
                               f"record it once for the book: dig-a refs {el.ref} --add --kind key --mark \"{name}\" --to pN/ELEMENT[/ROW] --why \"what it says\" "
                               f"(not in the scan: --none not-found --looked \"…\")"})
    return out


def unexplained(el: Element, st: dict | None = None) -> list[dict]:
    """The marks and ways of printing in a table that nothing explains: one entry a mark, not one a cell. [{mark, what, state:
    not-found | not-looked, cells, n, why, looked}]. `not-found`: searched for and not in this copy (pages missing from the scan);
    `not-looked`: nobody has searched yet. A mark the book truly prints no note for (searched whole, nothing missing) is settled: not listed."""
    st = el.state() if st is None else st
    if st.get("kind") != "table":
        return []
    out: dict = {}
    bk = None
    for r in references(el, st, text_refs=False):
        t = r.get("target") or {}
        if r["status"] == "unresolved":
            state = "not-looked"
        elif r["status"] == "none" and t.get("because") == "not-found":
            state = "not-found"
        else:
            continue
        if r["source"] not in ("mark", "convention"):
            continue
        if state == "not-found" and book_wide("key" if r["source"] == "convention" else r.get("kind"), r.get("mark")):
            # R136: a way of printing or a symbol the book explains nowhere is the book's, said once: asked on the table where it is
            # recorded until the series has been looked in too, and then on none (a stated uncertainty: `refs BOOK --unexplained`)
            bk = book_keys(el.ref.slug) if bk is None else bk
            rec = bk.get(r.get("mark"))
            if rec and (rec.get("target") or {}).get("type") == "none":
                if series_looked(rec["target"], el.ref.slug) or rec["at_ref"] != str(el.ref):
                    continue
                state = "not-found"
                r = {**r, "why": f"recorded once for the book as explained nowhere in this copy, but not looked for in the other editions of "
                                 f"its series (R136): dig-a find {el.ref.slug} \"PATTERN\" --series [--whole]; then record it again (refs "
                                 f"{el.ref} --add --kind key --mark \"{r.get('mark')}\" --to … | --none not-found --looked \"…\")"}
        k = (r.get("mark"), state)
        e = out.setdefault(k, {"mark": r.get("mark"), "what": r.get("text") if r["source"] == "convention" else f"the mark {r.get('mark')}",
                               "state": state, "cells": [], "n": 0, "why": r.get("why"), "looked": t.get("looked")})
        if r["source"] == "convention":
            e["cells"] += r.get("cells") or []
            e["n"] += r.get("n_cells") or 0
        elif r.get("row"):
            e["cells"].append(f"{r['row']}/{r['col']}")
            e["n"] += 1
    return list(out.values())


def book_unexplained(slug: str) -> list[dict]:
    """The same over a book, one entry a mark: [{mark, what, state, tables, n, why, looked, first}]."""
    out: dict = {}
    for e in all_elements(slug):
        try:
            st = e.state()
            if st.get("kind") != "table" or st.get("retired") or not st.get("base"):
                continue
            for u in unexplained(e, st):
                k = (u["mark"], u["state"])
                x = out.setdefault(k, {"mark": u["mark"], "what": u["what"], "state": u["state"], "tables": 0, "n": 0, "why": u["why"],
                                       "looked": u["looked"], "first": str(e.ref)})
                x["tables"] += 1
                x["n"] += u["n"]
        except Exception:          # noqa: BLE001
            continue
    return sorted(out.values(), key=lambda x: -x["n"])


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
        bk = None
        for x in out:            # a symbol nobody followed in this table, settled once for the book elsewhere
            if x["source"] == "mark" and x["status"] == "unresolved" and x.get("mark") and not re.search(r"[0-9A-Za-z]", x["mark"]):
                bk = book_keys(el.ref.slug) if bk is None else bk
                rec = bk.get(x["mark"])
                if rec:
                    x.update(status=status_of(rec["target"], el.ref.slug), target=target_view(rec["target"]), why=rec.get("why"),
                             via=f"the book's record at {rec['at_ref']}")
        cv = convention_refs(el, st, recs)
        out += cv
        used |= {x["n"] for x in cv if x.get("n") and x.get("via") == "recorded"}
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
                            "status": status_of(rec["target"], el.ref.slug), "target": tv, "via": "recorded", "why": (NOT_WHOLE if status_of(rec["target"], el.ref.slug) == "unresolved" and rec["target"].get("type") == "none" else rec.get("why")), "n": rec["n"]})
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
                    "mark": rec.get("mark"), "key": rec.get("key"), "status": status_of(rec["target"], el.ref.slug), "target": target_view(rec["target"]),
                    "why": rec.get("why"), "n": rec["n"], "by": rec.get("by")})
    return out


def _mark_ref(L: dict, row, col, h) -> dict:
    base = {"source": "mark", "kind": "note", "row": row or None, "col": col or None, "mark": L["mark"], "text": f"({L['mark']})"}
    if h:
        base.update(cols=h["cols"], header=h["text"])
    if L.get("n"):
        base["n"] = L["n"]
    if not L.get("missing"):
        return {**base, "status": "linked", "via": L.get("via"), **({"lacks": L["lacks"]} if L.get("lacks") else {}),
                "target": {"type": "element", "exists": True, "ref": L["ref"], "row": L["row"], "page": L["page"], "text": L.get("text"),
                           "box": L.get("box"), "label": f"footnote ({L['mark']}), pdf {L['page']}"}}
    if L.get("none"):
        return {**base, "status": "none", "why": L.get("why"), "target": target_view({"type": "none", "because": L.get("because"), "looked": L.get("looked")})}
    if L.get("external"):
        return {**base, "status": "external", "why": L.get("why"), "target": target_view({"type": "external", "text": L.get("external")})}
    return {**base, "status": "unresolved", "target": None, "why": L.get("why") or "no footnote with this mark on this page, the next or the one before, "
            "and no place recorded for this table's notes"}


def mixed_marks(el: Element, st: dict | None = None) -> list[str]:
    """A table that holds one footnote mark two ways: set aside from the figure in some cells, written into the value in others
    ('55' with mark '*' beside '*10.9'). Then the same printed mark is a link in one column and plain text in the next, and only
    some of them are followed to their note. One way throughout: the mark apart from the figure (`dig-a key`)."""
    st = el.state() if st is None else st
    if st.get("kind") != "table" or not st.get("base"):
        return []
    try:
        keys = el.keys(st)
    except Exception:          # noqa: BLE001
        return []
    from .marks import tokens
    toks = {cell: tokens(k) or [re.sub(r"[()\s]", "", str(k))] for cell, k in keys.items() if k}      # '3) *': the marks 3 and *
    aside = {t for ts in toks.values() for t in ts}
    out = []
    for sym in sorted(aside):
        if not sym or sym.isalnum() and len(sym) > 2:
            continue
        rx = re.compile(r"^\s*" + re.escape(sym) + r"\)?\s*[\d(]|[\d)]\s*" + re.escape(sym) + r"\)?\s*$")
        inline = [f"{r}/{c}" for r, cells in st["rows"].items() for c, v in cells.items() if (r, c) not in keys and rx.search(str(v or ""))]
        n_aside = sum(1 for ts in toks.values() if sym in ts)
        if inline and not sym.isdigit():
            out.append(f"{el.ref}: the mark '{sym}' is set aside from the figure in {n_aside} cells and written into the value in {len(inline)} "
                       f"({', '.join(inline[:5])}{' …' if len(inline) > 5 else ''}): hold it one way, apart from the figure "
                       f"(dig-a key {el.ref}/ROW/COL --set \"{sym}\" with the figure corrected to its digits, --seen what is printed)")
    return out


def key_in_text(el: Element, st: dict | None = None) -> list[dict]:
    """Cells that hold their footnote key twice: set aside, and again at the end of their text in show --lines notation
    ('269[4) *]' with the key '4) *' set aside; or '24[17,18)]' with '17)'): [{row, col, value, key, figure}]. An import --lines
    that read one mark only left the rest of a combined key in the cell (fao-crops-1952, 11 cells). The text's bracket is a key of
    marks (marks.tokens) holding every mark of the key set aside: equal to it, or a combined form of it. A bracket that is no key
    of marks ('95[(125)]', '66[±]': dig-a's way to write a printed bracket) or that holds none of the key's marks is not named."""
    from .marks import key_after, tokens
    st = el.state() if st is None else st
    if st.get("kind") != "table" or not st.get("base"):
        return []
    try:
        keys = el.keys(st)
    except Exception:          # noqa: BLE001
        return []
    out = []
    for (rid, cid), k in keys.items():
        v = ((st["rows"].get(rid) or {}).get(cid) or "").strip()
        got = key_after(v)
        mine = tokens(k)
        if got and mine and set(mine) <= set(tokens(got[1])):
            out.append({"row": rid, "col": cid, "value": v, "key": k, "figure": got[0]})
    return out


def key_in_text_fix(el: Element, got: list[dict]) -> str:
    """What to do about cells key_in_text names."""
    g = got[0]
    return (f"the cell is the figure only, its key is set aside: dig-a fix {el.ref}/{g['row']}/{g['col']} --to \"{g['figure']}\" "
            f"--expect \"{g['value']}\" --seen \"what is printed\" --reason \"the key was held twice\" (and dig-a key "
            f"{el.ref}/ROW/COL --set \"…\" --seen \"…\" when the key set aside lacks a mark the text has)")


def key_in_text_problem(el: Element, st: dict | None = None) -> str | None:
    """The hand-in message for key_in_text, or None."""
    got = key_in_text(el, st)
    if not got:
        return None
    show = ", ".join(f"{g['row']}/{g['col']} '{g['value']}' key '{g['key']}'" for g in got[:5]) + (" …" if len(got) > 5 else "")
    return f"{el.ref}: {len(got)} cells hold their footnote key twice, set aside and again in the text ({show}): {key_in_text_fix(el, got)}"


def problems(els: list[Element], key_text: bool = True) -> list[str]:
    """At hand-in: every reference printed on these elements has a target, a table holds each mark one way, and no cell holds its
    key twice (`key_text`: the refresh lists those as an item of their own)."""
    out = []
    for el in els:
        try:
            out += mixed_marks(el)
        except Exception:          # noqa: BLE001
            pass
        if key_text:
            try:
                m = key_in_text_problem(el)
                if m:
                    out.append(m)
            except Exception:          # noqa: BLE001
                pass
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
    A unit may make and work these elements (the gate, runner.gate_check), and is held to them at hand-in like its own.
    R110: so is an element of the same book a doubt on these pages waits on (`--waits-on pN/ELEMENT`): the part of another page the unit
    reads to settle it (a reading on a region of that page)."""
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
        for i in el.state()["issues"].values():
            for w in i.get("waits_on") or []:
                ref = lib.Ref.parse(w["ref"])
                if ref.element and ref.slug == el.ref.slug and ref.page not in pages and str(el.ref) not in out.get((ref.page, ref.element), []):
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
        if '"xref"' not in log.read_text(errors="replace", encoding="utf-8"):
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

def mark_key(m) -> str:
    """A footnote mark as compared: spaces and the brackets it is shown or typed in left out ('(1)', ' 1 ', '[1]' are '1'; Fao c046)."""
    t = str(m or "").strip()
    while len(t) > 2 and t[0] + t[-1] in ("()", "[]"):
        t = t[1:-1].strip()
    return t


def note_record(recs: list[dict], mark: str, row: str | None, col: str | None) -> dict | None:
    """The recorded note reference that covers a mark at a cell (or a header cell: row None): the most specific one."""
    best, score = None, 0
    for r in recs:
        if r["kind"] != "note":
            continue
        if r.get("mark") and mark_key(r["mark"]) != mark_key(mark):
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
        if r.get("lacks"):          # led away from the notes its own page prints
            got += (f"  (not among this page's notes, {', '.join(x.split('/', 1)[-1] for x in r['lacks'])}: a misread key or note number, "
                    f"or notes numbered through the table)")
    elif r["status"] in ("place", "external", "none"):
        got = f"-> {t.get('label')}" + (f"  ({r['why']})" if r.get("why") else "")
    else:
        got = f"UNRESOLVED: {r.get('why') or ''}"
    return f"{where}  {r['kind']} {words!r} {got}" + (f"  x{r['n']}" if r.get("n") else "")
