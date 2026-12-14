"""R110: a doubt that waits on print elsewhere in the book remembers that place.

An agent that leaves a doubt open because a place it has not read would settle it (a per-country table, a summary, the same series in
another part) records that place on the doubt: `dig-a decide|flag|hold REF … --waits-on PLACE[:what]`, PLACE `pN`, `pN/ELEMENT[/ROW[/COL]]`
or `SLUG/pN…`. It is stored as a `waits` event on the doubt ({issue, waits_on: [{ref, page, element?, what?}]}); the latest one stands.

- The place is **read** when something on it is read after the wait was recorded: an element made or a reading added or adopted on that
  page (on that element for an element target), or the unit holding the page accepted or refreshed. Then the doubt is **due**: it goes
  back on its own unit's refresh list (kind `waits`), until it is settled or decided again after that reading.
- A place already read is not waited on: an element target that exists is refused (settle with it, `--settled-by same:…`, or cite it),
  and so is a page whose unit is accepted. A page read in part (some of its elements, its unit not done) may be waited on.
- An element target that does not exist yet is the part the unit means to read there: the run gate lets the unit make it (as a printed
  reference's target, printrefs.outside_targets), and hand-in holds it like the unit's own.
- `said`: open doubts whose words say another place would settle them, with no place recorded (the catch-up for doubts left before R110);
  `backfill` records a place where the words name exactly one pdf page, other than the doubt's own, that is not read.
- `map_for`: the book's map entries a doubt's row label or table name points at, with their pages and whether they are read: the agent
  goes to the book's own structure first; `dig-a find` is a helper, and its silence proves nothing.
"""
from __future__ import annotations

import re
import unicodedata

from . import lib

SOURCE = "waits-backfill-v1"

# Words saying that another place of the book would settle the doubt: English, French, Spanish, Portuguese, Dutch. A sign to look, never
# proof; measured on the library's open doubts on 2026-11-20 (docs/review.md).
SAID = re.compile(r"""
  not\s+yet\s+(?:been\s+)?(?:read|extracted|transcribed|done)\b
 |(?:pdf|page|p\.?)\s*\d+[^.;|]{0,40}?\bnot\s+(?:been\s+)?(?:read|extracted)\b
 |(?:table|tableau|cuadro|quadro|mappa|resumo|recapitula\w*|page)\b[^.;|]{0,60}?\bnot\s+(?:yet\s+)?(?:been\s+)?(?:read|extracted)\b
 |would\s+(?:settle|decide|confirm|resolve)\b
 |could\s+(?:settle|decide|confirm|resolve)\s+(?:it|this|the)\b
 |\b(?:other|another|separate|companion)\s+(?:table|part|section|chapter|volume)\b
 |\bsee\s+(?:table|tableau)\s+\w
 |\btables?\b[^.;|]{0,40}\bby\s+(?:country|product|commodity|origin|destination|province|state)\b
 |\b(?:per|by)[- ]country\s+table
 |\b(?:product|country|commodity|summary|recapitulation|r[ée]sum[ée])\s+tables?\b
 |elsewhere\s+in\s+the\s+(?:book|volume)
 |\b(?:check|compare|cross[- ]check)(?:ed)?\s+(?:it\s+)?(?:against|with)\s+(?:the\s+)?(?:\w+\s+)?(?:tables?\b|p(?:df|age)?\s*\d)
 |pas\s+encore\s+(?:lu|extrait)|tableau\s+par\s+pays|autre\s+tableau|voir\s+(?:le\s+)?tableau|ailleurs\s+dans
 |a[uú]n\s+no\s+(?:le[ií]d|extra[ií]d)|todav[ií]a\s+no\s+(?:le[ií]d|extra[ií]d)|otr[ao]\s+(?:tabla|cuadro)|v[ée]ase\s+(?:el\s+)?cuadro
 |cuadro\s+por\s+pa[ií]s
 |ainda\s+n[aã]o\s+(?:lid|extra[ií]d)|outr[ao]\s+(?:tabela|quadro|mappa)|ver\s+(?:o\s+)?(?:quadro|mappa)
 |nog\s+niet\s+gelezen|andere\s+tabel
""", re.I | re.X)
# a pdf page named in words ('pdf 109', 'p119', 'pdf p119', 'page 45'); not 'p.' followed by a printed page number of the book's own
PAGE = re.compile(r"\b(?:pdf\s*(?:pages?\s*|p\.?\s*)?|p(?=\d)|page\s+)(\d{1,4})\b", re.I)


# ---- the place -------------------------------------------------------------------------------------------------------------------

def parse(base: lib.Ref, text: str) -> dict:
    """One --waits-on value, checked: {ref, page, element?, row?, col?, what?}. PLACE[:what]; PLACE is pN, pN/ELEMENT[/ROW[/COL]] or
    SLUG/pN… . Refused: no such page, the doubt's own element, an element target that is read (settle with it or cite it), a page
    whose unit is accepted."""
    t = (text or "").strip()
    place, _, what = t.partition(":")
    place = place.strip().strip("/")
    if not place:
        raise lib.DigaError("an empty --waits-on: give the place, pN[/ELEMENT][:what it shows]")
    parts = place.split("/")
    if re.fullmatch(r"p0*\d+", parts[0]):
        ref = lib.Ref.parse(f"{base.slug}/{place}")
    elif len(parts) >= 2 and re.fullmatch(r"p0*\d+", parts[1]):
        ref = lib.Ref.parse(place)
    else:
        raise lib.DigaError(f"--waits-on {text!r}: a place of the book is pN, pN/ELEMENT[/ROW[/COL]] or SLUG/pN… (then ':what it shows')")
    n = lib.source(ref.slug).get("pdf_pages")
    if n and not 1 <= ref.page <= int(n):
        raise lib.DigaError(f"--waits-on {place}: the book has {n} pdf pages")
    if (ref.slug, ref.page, ref.element) == (base.slug, base.page, base.element):
        raise lib.DigaError(f"--waits-on {place}: that is the doubt's own table; a doubt waits on print elsewhere")
    w = {"ref": str(ref), "page": ref.page}
    if ref.element:
        w["element"] = ref.element
    if ref.row:
        w["row"] = ref.row
    if ref.col:
        w["col"] = ref.col
    if what.strip():
        w["what"] = " ".join(what.split())[:200]
    read, how = read_now(w)
    if read:
        raise lib.DigaError(f"--waits-on {place}: {how}. A place that is read is not waited on: look there now and settle with it "
                             f"(dig-a decide REF --use VALUE --settled-by same:{_rel(base, w)}), or cite it (--cites {_rel(base, w)}) "
                             "and say what it shows")
    return w


def _rel(base: lib.Ref, w: dict) -> str:
    r = lib.Ref.parse(w["ref"])
    return str(r).split("/", 1)[1] if r.slug == base.slug else str(r)


def parse_many(base: lib.Ref, texts: list[str] | None) -> list[dict]:
    out = []
    for t in texts or []:
        w = parse(base, t)
        if w not in out:
            out.append(w)
    return out


def _live_with_rows(el) -> bool:
    try:
        st = el.state()
    except Exception:          # noqa: BLE001
        return False
    return bool(st.get("rows")) and not st.get("retired")


def _unit_of(slug: str, page: int) -> dict | None:
    from . import harness as H
    try:
        units = H.load(slug).get("unit") or []
    except lib.DigaError:
        return None
    return next((u for u in units if page in (u.get("pages") or []) and u.get("kind") != "plan"), None)


def read_now(w: dict) -> tuple[bool, str]:
    """Is the place read as it stands? (read, how said). An element target: the element exists with rows. A page: its unit is accepted
    (a page read in part is not read: what is waited on may not be among its parts)."""
    from .element import Element
    ref = lib.Ref.parse(w["ref"])
    if ref.element:
        el = Element(lib.Ref(ref.slug, ref.page, ref.element))
        if el.exists() and _live_with_rows(el):
            return True, f"{ref.slug}/p{ref.page}/{ref.element} is read"
        return False, f"{ref.slug}/p{ref.page}/{ref.element} is not read yet"
    u = _unit_of(ref.slug, ref.page)
    if u:
        from . import harness as H
        _h, st, _s = H.state(ref.slug)
        if (st.get(u["id"]) or {}).get("state") == "done":
            return True, f"pdf {ref.page} is read (its unit {u['id']} is accepted)"
    return False, f"pdf {ref.page} is not read yet"


def _read_times(slug: str, ctx: dict) -> dict:
    """{page: [at, …]}: when units holding a page were accepted or refreshed (harness-log), once per book."""
    key = ("units", slug)
    if key not in ctx:
        from . import harness as H
        out: dict = {}
        try:
            units = {u["id"]: u for u in H.load(slug).get("unit") or []}
            for e in H.events(slug):
                if e.get("event") in ("done", "refreshed") and e.get("unit") in units:
                    for p in units[e["unit"]].get("pages") or []:
                        out.setdefault(p, []).append((e["at"], f"unit {e['unit']} {'accepted' if e['event'] == 'done' else 'refreshed'}"))
        except lib.DigaError:
            pass
        ctx[key] = out
    return ctx[key]


def _element_reads(el) -> list[tuple[str, str]]:
    """When an element was read: made, a reading added, a reading adopted. [(at, how)]."""
    out = []
    evs = el.events()
    if evs:
        out.append((evs[0].get("at") or "", f"{el.ref.element} made"))
    for e in evs[1:]:
        if e.get("event") in ("reading", "adopt"):
            out.append((e.get("at") or "", f"{el.ref.element}: reading {'adopted' if e['event'] == 'adopt' else 'added'}"))
    return out


def read_at(w: dict, ctx: dict | None = None) -> tuple[str | None, str | None]:
    """The latest time the place was read, and how: (at, how), or (None, None) when nothing there is read."""
    from .element import Element, all_elements
    ctx = {} if ctx is None else ctx
    ref = lib.Ref.parse(w["ref"])
    key = ("place", ref.slug, ref.page, ref.element)
    if key in ctx:
        return ctx[key]
    times: list[tuple[str, str]] = []
    if ref.element:
        el = Element(lib.Ref(ref.slug, ref.page, ref.element))
        if el.exists() and _live_with_rows(el):
            times += _element_reads(el)
    else:
        for el in all_elements(ref.slug, pages={ref.page}):
            if _live_with_rows(el):
                times += _element_reads(el)
    times += _read_times(ref.slug, ctx).get(ref.page, []) if (not ref.element or times) else []
    got = max(times) if times else (None, None)
    ctx[key] = got
    return got


# ---- the doubts that wait --------------------------------------------------------------------------------------------------------

def waiting(slug: str, pages=None, ctx: dict | None = None) -> list[dict]:
    """Every open doubt with a place recorded, one entry per place: {ref, issue, row, col, place, page, what, since, read_at, how, due}.
    `due`: the place was read after the wait was recorded and the doubt was not decided again since; `unread`: nothing there was read
    since the wait was recorded."""
    from .element import all_elements
    ctx = {} if ctx is None else ctx
    out = []
    for el in all_elements(slug, pages=pages):
        evp = el.dir / "events.jsonl"
        if not evp.is_file() or b'"waits_on"' not in evp.read_bytes():
            continue
        st = el.state()
        for i in st["issues"].values():
            if not i.get("open") or not i.get("waits_on"):
                continue
            for w in i["waits_on"]:
                at, how = read_at(w, ctx)
                after = max(str(w.get("since") or ""), str(i.get("decided_at") or ""))
                out.append({"ref": str(el.ref), "issue": i["id"], "row": i.get("row"), "col": i.get("col"), "place": w["ref"],
                            "page": w["page"], "what": w.get("what"), "since": w.get("since"), "read_at": at, "how": how,
                            "due": bool(at and at > after), "unread": not at or at <= str(w.get("since") or "")})
    return out


def summary(slug: str, ws: list[dict] | None = None) -> dict:
    """{waiting: doubts on places not read since, places: {place: n} of those, due: doubts whose place was read since}."""
    ws = waiting(slug) if ws is None else ws
    places: dict = {}
    for w in ws:
        if w["unread"]:
            places[w["place"]] = places.get(w["place"], 0) + 1
    return {"waiting": len({(w["ref"], w["issue"]) for w in ws if w["unread"]}),
            "places": dict(sorted(places.items(), key=lambda kv: (-kv[1], kv[0]))),
            "due": len({(w["ref"], w["issue"]) for w in ws if w["due"]})}


def status_line(slug: str) -> str | None:
    """One line for `harness status` and `refresh-list`: how many doubts wait on places not read, which places, how many are due."""
    n = summary(slug)
    if not n["waiting"] and not n["due"]:
        return None
    ps = list(n["places"].items())
    return (f"waiting on print elsewhere (R110): {n['waiting']} open doubts wait on {len(ps)} places not read yet"
            + (": " + ", ".join(f"{p.split('/', 1)[1] if p.startswith(slug + '/') else p} ({k})" for p, k in ps[:10])
               + (f" … and {len(ps) - 10} more" if len(ps) > 10 else "") if ps else "")
            + (f"; {n['due']} come back to their unit's refresh list (the place is read now)" if n["due"] else "")
            + f" (dig-a waits {slug})")


def text_of(i: dict) -> str:
    return " | ".join(str(x) for x in (i.get("reason"), i.get("decision"), i.get("other_text"),
                                       *[s.get("note") for s in i.get("settlements") or []]) if x)


def named_pages(text: str, own: int) -> list[int]:
    """The pdf pages words name, other than the doubt's own: 'pdf 109', 'p119', 'pdf p119', 'page 45'; a range 'pdf 39-61' is each of
    its pages (up to 40 of them)."""
    out: set = set()
    t = text or ""
    for m in PAGE.finditer(t):
        a = int(m.group(1))
        r = re.match(r"\s*[-–]\s*(\d{1,4})\b", t[m.end():])
        b = int(r.group(1)) if r else a
        out |= set(range(a, b + 1)) if a < b <= a + 40 else {a}
    return sorted(out - {own})


def said(slug: str, pages=None) -> list[dict]:
    """Open doubts whose words say another place would settle them and that record no place: {ref, issue, row, col, words, text, at,
    pages (the pdf pages the matched words name, else those the whole text names; never the doubt's own), unread (those not read
    now)}. `at`: when the words were written (the latest decision, else the doubt)."""
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=pages):
        st = el.state()
        for i in st["issues"].values():
            if not i.get("open") or i.get("waits_on"):
                continue
            t = text_of(i)
            m = SAID.search(t)
            if not m:
                continue
            ps = named_pages(m.group(0), el.ref.page) or named_pages(t, el.ref.page)
            out.append({"ref": str(el.ref), "issue": i["id"], "row": i.get("row"), "col": i.get("col"), "words": m.group(0), "text": t,
                        "at": i.get("decided_at") or i.get("at"), "pages": ps,
                        "unread": [p for p in ps if not read_now({"ref": f"{slug}/p{p}", "page": p})[0]]})
    return out


def backfill(slug: str, write: bool = False, by: str = "dig-a waits --backfill") -> dict:
    """The catch-up for doubts left before R110: where the words that say another place would settle a doubt name exactly one pdf
    page, that page is recorded as the place it waits on, from the time the words were written. A page read since then makes the doubt
    come back at once (kind `waits` of its unit's refresh). The rest (no page named, or several) stay listed by their words for the
    refresh: the agent finds the place, the map first. {said, structured: [{…, place, due, how}], left: [..]}"""
    from .element import Element
    res: dict = {"said": 0, "structured": [], "left": []}
    ctx: dict = {}
    for s in said(slug):
        res["said"] += 1
        if len(s["pages"]) != 1:
            res["left"].append(s)
            continue
        p = s["pages"][0]
        w = {"ref": f"{slug}/p{p}", "page": p, "what": f"named in the doubt's words: {s['words'][:120]}", "since": s["at"]}
        at, how = read_at(w, ctx)
        res["structured"].append({**s, "place": w["ref"], "due": bool(at and at > str(s["at"] or "")), "how": how})
        if write:
            Element(lib.Ref.parse(s["ref"])).waits(s["issue"], [w], by, source=SOURCE)
    return res


# ---- asking the map --------------------------------------------------------------------------------------------------------------

STOP = set("""the and for with from that this other total totals table tables page pages part parts year years see also
les des une aux par sur pour dans avec autres autre total totaux tableau tableaux
los las del por con para otros otras cuadro cuadros
dos das por com para outros outras quadro mappa
het een van voor met andere tabel""".split())


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return s.lower()


def words(s: str) -> set[str]:
    """Distinctive words, accents folded, a plural's s or x dropped (Café, Cafés; Bois, Bois)."""
    return {re.sub(r"(?<=\w{3})[sx]$", "", w) for w in re.findall(r"[a-z]{3,}", fold(s)) if w not in STOP}


def map_for(slug: str, ref: lib.Ref, limit: int = 12, lines: int = 6) -> dict:
    """The map entries that the doubt's row label points at, on other pages, and (R132) the lines of other parts that print the same
    thing with their figures: {label, head: the heading the row stands under in its table, name: the table's, entries: [{id, kind,
    title, pages, score, read: {page: [elements]}, accepted: [pages]}], lines: [across.elsewhere's], more}. A title that is the label
    is first; then the share of the label's words the title has; then the words of the heading above the row (the country over a line
    of goods, the item over a line of countries: not the table's first heading, which names another block), the table's name where the
    row stands under none."""
    from .element import Element, all_elements, label_of
    from . import across, numfmt
    el = Element(lib.Ref(ref.slug, ref.page, ref.element)) if ref.element else None
    label, name, head, found = "", "", "", {"lines": [], "more": 0}
    if el is not None and el.exists():
        st = el.state()
        name = st.get("name") or ""
        if ref.row and ref.row in st["rows"]:
            label = label_of(st["columns"], st["rows"][ref.row], numfmt.of(slug))
            try:
                head = across.heading_above(el, st, ref.row)
                cands = [str(st["rows"][ref.row].get(ref.col) or "")] if ref.col else []
                found = across.elsewhere(el, st, ref.row, [c for c in cands if c and "?" not in c], lines)
            except Exception:          # noqa: BLE001  (the other parts cannot be read: the map alone)
                pass
    lw, nw = words(label), words(head) or words(name)
    want = lw or nw
    out = []
    if want:
        for m in lib.read_map(slug):
            ps = [int(p) for p in m.get("pdf_pages") or []]
            if not ps or ps == [ref.page]:
                continue
            title = f"{m.get('label') or ''} {m.get('title') or ''}"
            tw = words(title)
            if not tw:
                continue
            exact = bool(lw) and fold(" ".join(sorted(lw))) == fold(" ".join(sorted(tw)))
            share = len(lw & tw) / len(lw) if lw else 0.0
            nshare = len(nw & tw) / len(nw) if nw else 0.0
            if not exact and share < 0.5 and nshare < 0.6:
                continue
            out.append({"id": m["id"], "kind": m.get("kind"), "title": m.get("title"), "pages": ps,
                        "score": round((2 if exact else 0) + share + 0.5 * nshare, 2)})
    out.sort(key=lambda e: (-e["score"], e["pages"][0]))
    out = out[:limit]
    for e in out:
        e["read"] = {p: sorted(x.ref.element for x in all_elements(slug, pages={p}) if _live_with_rows(x)) for p in e["pages"][:6]}
        e["accepted"] = [p for p in e["pages"][:6] if read_now({"ref": f"{slug}/p{p}", "page": p})[0]]
    return {"label": label, "name": name, "head": head, "entries": out, "lines": found["lines"], "more": found["more"]}
