"""R55: coverage notes as structure. What a printed name, row or figure includes or leaves out, and from/to when.

A footnote "1) Y compris la Sarre", a note "* Frontières de 1937", a key beside the 1936 figures "6) Y compris le Tigrai" each define
the area a record stands for. A coverage note records it, citing its source on the page (R52):

  {id, source: {ref, row, mark, page, text}, applies_to: [{ref, row, col?, label, years?}], includes: [..], excludes: [..],
   frontiers?, from?, to?, says?, status: proposed|confirmed|rejected, src}

Kept per book in library/sources/<slug>/coverage.jsonl (events: note, confirm, reject, revise). `propose` reads a footnote's words
deterministically (Y compris / Non compris / incl. / excl. / Includes / Excludes / Frontières de / à partir de / depuis / from …) and
finds the cells and rows that carry its mark on the page and the facing pages. Footnotes that speak of an area in other words are left to
an agent: the refresh item `coverage` lists them (`unstructured`).
"""
from __future__ import annotations

import re
import unicodedata

from . import lib, numfmt

SRC = "backfill-coverage-v1"
STATUSES = ("proposed", "confirmed", "rejected")

# words that open an inclusion or an exclusion (French, English, Dutch, Italian, German as they appear in the library's books)
EXC = r"non\s+compris|sans|à\s+l'exclusion\s+d[eu']s?|excluding|excludes?|excl\.|exclusive\s+of|not\s+including|except(?:ing)?|zonder|uitgezonderd|escluso|escluse|ohne|ausschl\.?"
INC = r"y\s+compris|including|includes?|incl\.|inclusive\s+of|met\s+inbegrip\s+van|inclusief|compreso|compresi|compresa|einschl\.?"
_CLAUSE = re.compile(rf"(?P<w>{EXC}|{INC})\s+(?P<obj>.+?)(?=(?:\s*[;—–]\s*|(?<!\b[A-Z])\.\s+(?=[A-ZÀ-Ý])|\.\s*$|$|\s+(?:{EXC}|{INC})\s))", re.I)
_EXC = re.compile(rf"^(?:{EXC})$", re.I)
_FRONT = re.compile(r"fronti[eè]res?\s+(?:de|du|d'|of)\s+(?:\w+\s+)?(1[89]\d\d)|(1[89]\d\d)\s+(?:area|frontiers|boundaries)|"
                    r"(?:boundaries|frontiers|territory)\s+(?:of|as\s+(?:at|in))\s+(1[89]\d\d)", re.I)
_MONTHS = "janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre|" \
          "january|february|march|april|may|june|july|august|september|october|november|december"
_FROM = re.compile(rf"(?:[àa]\s+partir\s+d[eu']s?|depuis(?:\s+le)?|dès|from|since|as\s+from|vanaf|sinds|dal|seit)\s+(?:l'année\s+|the\s+year\s+|le\s+)?"
                   rf"(?:(\d{{1,2}})(?:er)?\s+({_MONTHS})\s+)?(1[89]\d\d)", re.I)
_TO = re.compile(r"(?:jusqu'(?:à|en|au)|until|up\s+to|till|tot)\s+(?:l'année\s+|the\s+year\s+)?(1[89]\d\d)", re.I)
# a footnote that speaks of an area, a territory or a date of change, in words `propose` does not structure: the refresh item lists it
HINT = re.compile(rf"(?:{EXC}|{INC})\b|compris|fronti[eè]re|frontier|boundar|territo|annex|rattach|réuni|fait\s+partie|"
                  r"part\s+of|separat|séparé|détaché|ceded|cédé|mandat|mandate|zone|province|colonie|colony|ancien\s+territoire|former\s+territory", re.I)
# what an inclusion is about: a place (a capitalised name, an island, a zone …) or the figure's content (a product, a kind of area)
_PLACE = re.compile(r"\b(?:territo\w*|[iî]les?|islands?|zone|province|r[ée]gion|colonie|colony|fronti\w+|partie\s+(?:europ|asiat)\w*|"
                    r"part\s+of|eaux|waters?|laisse\s+de\s+la\s+mer)\b|(?:^|\s)(?:l['’]|la\s+|le\s+|les\s+|the\s+)?[A-ZÀ-Ý][a-zà-ÿ]{2,}", re.U)
# a footnote line that runs several keyed notes together: '1) See note … —2) Average … —4) Including Tigray.'
_RUN = re.compile(r"\s*[—–]+\s*(?=\(?(?:\d{1,2}|[a-z]|\*{1,2}|[§†‡])\s*\)\s)")
_LEAD = re.compile(r"^\s*\(?\s*(\d{1,2}|[a-z]|\*{1,2}|[§†‡])\s*\)\s*")
_MON = {m: i for i, ms in enumerate(("janvier january", "février fevrier february", "mars march", "avril april", "mai may", "juin june",
                                      "juillet july", "août aout august", "septembre september", "octobre october", "novembre november",
                                      "décembre decembre december"), 1) for m in ms.split()}


def path(slug: str):
    return lib.source_dir(slug) / "coverage.jsonl"


def norm(s: str) -> str:
    """Accents, case, dots and footnote marks off: for matching names."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\^?\(?\b\d{1,2}\)\^?|\*+\)?|[§†‡]", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def parse(text: str) -> dict:
    """What a footnote's words say about coverage: {includes, excludes, frontiers, from, to}; empty lists when it says none of it."""
    t = " ".join(str(text or "").split())
    t = re.sub(r"^\s*\(?\s*(?:\d{1,2}|[a-z*§†]+)\s*\)\s*", "", t)          # the key at its head
    out = {"includes": [], "excludes": [], "frontiers": None, "from": None, "to": None}
    for m in _CLAUSE.finditer(t):
        obj = m.group("obj").strip(" ,.;:")
        obj = re.split(r"\s*[;—–]\s*|,\s+(?:dont|of which|whose|qui|which)\b", obj)[0].strip(" ,.;:")
        if not obj or len(obj) > 200:
            continue
        (out["excludes"] if _EXC.match(m.group("w").strip()) else out["includes"]).append(obj)
    m = _FRONT.search(t)
    if m:
        out["frontiers"] = next(g for g in m.groups() if g)
    m = _FROM.search(t)
    if m:
        d, mon, y = m.groups()
        out["from"] = f"{y}-{_MON[mon.lower()]:02d}-{int(d):02d}" if d and mon and mon.lower() in _MON else y
    m = _TO.search(t)
    if m:
        out["to"] = m.group(1)
    return out


def says_anything(p: dict) -> bool:
    return bool(p["includes"] or p["excludes"] or p["frontiers"])


def about(p: dict) -> str:
    """'area' when the note names a place or a frontier, else 'content' (a product, a kind of area, a part of the figure)."""
    if p.get("frontiers") or any(_PLACE.search(x) for x in (p.get("includes") or []) + (p.get("excludes") or [])):
        return "area"
    return "content"


# ---- the notes as they stand ---------------------------------------------------------------------------------------------------

def events(slug: str) -> list[dict]:
    return lib.read_jsonl(path(slug))


def notes(slug: str) -> dict[str, dict]:
    """{id: note as it stands} (revise replaces fields; confirm/reject set the status with who and why)."""
    out: dict[str, dict] = {}
    for e in events(slug):
        if e["event"] == "note":
            out[e["id"]] = {**{k: v for k, v in e.items() if k not in ("event",)}, "slug": slug, "history": [e["n"]]}
        elif e["id"] in out:
            c = out[e["id"]]
            c["history"].append(e["n"])
            c["n"] = e["n"]
            if e["event"] == "revise":
                c.update({k: v for k, v in e.items() if k in ("includes", "excludes", "frontiers", "from", "to", "says", "applies_to", "cites")})
            elif e["event"] in ("confirm", "reject"):
                c.update(status="confirmed" if e["event"] == "confirm" else "rejected", checked_by=e["by"], checked_at=e["at"], how=e.get("how"))
    return out


def all_notes() -> list[dict]:
    out = []
    for p in sorted((lib.home() / "sources").glob("*/coverage.jsonl")):
        out += notes(p.parent.name).values()
    return out


def applying(slug: str, ref: str, row: str | None = None) -> list[dict]:
    """The notes (not rejected) that apply to an element, or to one of its rows (a note on a cell of the row counts)."""
    out = []
    for c in notes(slug).values():
        if c["status"] == "rejected":
            continue
        for a in c.get("applies_to") or []:
            if a["ref"] == ref and (row is None or a.get("row") == row):
                out.append(c)
                break
    return out


def _append(slug: str, rec: dict) -> dict:
    def make(ex):
        n = max((e["n"] for e in ex), default=0) + 1
        if rec["event"] == "note" and not rec.get("id"):
            ids = [int(e["id"][2:]) for e in ex if e.get("event") == "note" and e["id"][2:].isdigit()]
            rec["id"] = f"cv{max(ids, default=0) + 1:03d}"
        return {"n": n, **rec, "at": lib.now()}
    return lib.append_jsonl(path(slug), make)


def add(slug: str, source: dict, applies_to: list[dict], parsed: dict, by: str, status: str = "proposed", src: str = "agent",
        says: str | None = None, cites: list | None = None) -> dict:
    return _append(slug, {"event": "note", "by": by, "source": source, "applies_to": applies_to, "includes": parsed.get("includes") or [],
                          "excludes": parsed.get("excludes") or [], "frontiers": parsed.get("frontiers"), "from": parsed.get("from"),
                          "to": parsed.get("to"), "says": says, "status": status, "src": src, "cites": cites or [],
                          "about": parsed.get("about") or about(parsed)})


def check(slug: str, cid: str, ok: bool, by: str, how: str | None = None) -> dict:
    if cid not in notes(slug):
        raise lib.DigaError(f"no coverage note {cid} in {slug}")
    return _append(slug, {"event": "confirm" if ok else "reject", "id": cid, "by": by, "how": how})


def revise(slug: str, cid: str, by: str, **fields) -> dict:
    if cid not in notes(slug):
        raise lib.DigaError(f"no coverage note {cid} in {slug}")
    return _append(slug, {"event": "revise", "id": cid, "by": by, **{k: v for k, v in fields.items() if v is not None}})


# ---- where a footnote's mark is printed -------------------------------------------------------------------------------------------

_BARE = re.compile(r"^\s*\(?\s*(\d{1,2}|[a-z]|\*{1,2})\s*\)\s*$")
_STAR = re.compile(r"(?:^|\s)(\*{1,2})\)?(?:\s|$)")


def _years(st: dict) -> dict[str, str]:
    """{column: year} from the recorded header or the first lines (a line of years over the columns, as in the IIA crop tables)."""
    out = {c["id"]: c["id"] for c in st["columns"] if re.fullmatch(r"1[89]\d\d(?:-\d{2,4})?", c["id"])}
    if out:
        return out
    for h in st.get("header") or []:
        m = re.search(r"\b(1[89]\d\d(?:\s*-\s*\d{2,4})?)\b", h.get("text") or "")
        if m and len(h.get("cols") or []) == 1:
            out[h["cols"][0]] = m.group(1)
    if out:
        return out
    for cells in list(st["rows"].values())[:3]:
        ys = {c: m.group(1) for c, v in cells.items() if (m := re.fullmatch(r"\s*(1[89]\d\d(?:\s*-\s*\d{2,4})?)\s*", v or ""))}
        if len(ys) >= 2:
            return ys
    return {}


def marks_on(slug: str, pages) -> list[dict]:
    """Every footnote mark printed in a table on these pages, with the footnote it points to: [{ref, row, col, label, year, mark, fn: {ref, row}}].
    The links dig-a already makes (viewer.footnote_links: keys set aside, '6) 5.4', 'Kenya 13)') and two more: a cell holding only a key
    (the IIA area table's key column '4)'), and a '*' or '**' printed in a label ('Allemagne *', '**) Cameroun (mand. brit.)')."""
    from . import cite
    from .element import Element, all_elements, label_of
    from .viewer import footnote_links
    out = []
    for el in all_elements(slug, pages=set(pages)):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st["kind"] != "table" or not st.get("base") or st.get("retired") or cite.FN_EL.match(el.ref.element):
            continue
        years = _years(st)
        first = st["columns"][0]["id"] if st["columns"] else None
        seen = set()

        def put(rid, cid, mark, fn):
            k = (rid, cid, mark)
            # only a footnote printed on the cell's own page: a mark on a page without footnotes is not tied to a neighbour's (another
            # table's notes can carry the same key)
            if k in seen or not fn or fn.get("missing") or (fn.get("page") is not None and fn.get("page") != el.ref.page):
                return
            seen.add(k)
            if re.fullmatch(r"\(\s*\d{1,2}\s*\)", (st["rows"][rid].get(cid) or "").strip()) and (rid, cid) not in keys:
                return          # '(6)' printed among figures is a figure in brackets (IIA sub-rows), not a mark
            yr = years.get(cid) or (cid if re.fullmatch(r"1[89]\d\d(?:-\d{2,4})?", str(cid or "")) else None)   # keys kept under an old column id
            out.append({"ref": str(el.ref), "row": rid, "col": cid, "label": label_of(st["columns"], st["rows"][rid], numfmt.of(slug)),
                        "year": yr, "mark": mark, "fn": {"ref": fn["ref"], "row": fn["row"], "page": fn.get("page")}})
        keys = el.keys(st)
        try:
            links = footnote_links(el, st, keys)
        except Exception:          # noqa: BLE001
            links = {}
        here = _fn_rows(slug, [el.ref.page])          # this page's footnotes, run-on lines split at their keys

        def own(mk):
            return next((n for n in here if n["mark"] == mk), None)
        for rc, ls in links.items():
            rid, _, cid = rc.partition("|")
            for L in ls:
                put(rid, cid or None, L["mark"], L if not L.get("missing") else own(L["mark"]))
        for rid, cells in st["rows"].items():
            for cid, v in cells.items():
                v = v or ""
                ms = []
                if (m := _BARE.match(v)) and cid != first:
                    ms = [m.group(1)]
                elif cid in (first, "label", "pays", "name") or re.search(r"[A-Za-zÀ-ÿ]{3}", v):
                    ms = [m.group(1) for m in _STAR.finditer(v)]
                for mk in ms:
                    put(rid, cid, mk, own(mk) or cite.find_footnote(slug, el.ref.page, mk, el.ref, st.get("name")))
    return out


def _fn_rows(slug: str, pages) -> list[dict]:
    from . import cite
    out = []
    for p in sorted(set(pages)):
        got = cite.page_footnotes(slug, p)
        # a block of the page's text that is the footnotes part (→ footnote: part footnotes) holds the same notes as that part's
        # lines: the notes are the part's, listed once; the block stands for them only where the part has no lines on the page
        own = {n["ref"] for n in got if not n.get("held_by")}
        for n in got:
            if n.get("held_by") in own:
                continue
            parts = _RUN.split(n["text"] or "")
            if len(parts) > 1:          # several keyed notes in one line: one entry per key, each with its own words
                for i, part in enumerate(parts):
                    m = _LEAD.match(part)
                    mk = n["mark"] if i == 0 else (m.group(1) if m else None)
                    if mk and not any(o["ref"] == n["ref"] and o["row"] == n["row"] and o["mark"] == mk for o in out):
                        out.append({**n, "mark": mk, "text": part.strip()})
                continue
            if not any(o["ref"] == n["ref"] and o["row"] == n["row"] and o["mark"] == n["mark"] for o in out):
                out.append(n)
    return out


def propose(slug: str, pages=None, write: bool = False, by: str = "dig-a coverage-note --backfill") -> dict:
    """Coverage notes read from the footnotes' own words, each applied to the cells and rows that carry its mark.
    {footnotes, coverage_like, proposed: [note], already, unstructured: [footnote]}. Writes them (status proposed) with `write`."""
    from .element import all_elements
    pages = sorted({el.ref.page for el in all_elements(slug)}) if pages is None else sorted(set(pages))
    have = {(c["source"]["ref"], c["source"].get("row"), c["source"].get("mark")): c for c in notes(slug).values()}
    fns = _fn_rows(slug, pages)
    near = sorted({q for p in pages for q in (p - 1, p, p + 1)})
    marks = marks_on(slug, near)
    out = {"footnotes": len(fns), "coverage_like": 0, "proposed": [], "already": 0, "unstructured": [], "revised": 0}
    for n in fns:
        if not HINT.search(n["text"] or ""):
            continue
        out["coverage_like"] += 1
        k = (n["ref"], n["row"], n["mark"])
        app = [{"ref": m["ref"], "row": m["row"], "col": m["col"], "label": m["label"], **({"year": m["year"]} if m.get("year") else {})}
               for m in marks if m["fn"]["ref"] == n["ref"] and m["fn"]["row"] == n["row"] and m["mark"] == n["mark"]]
        if k in have:
            out["already"] += 1
            old = have[k]
            # a proposal of an older run, nobody has looked at it: its cells follow the current marks
            if old.get("src") == SRC and old["status"] == "proposed" and old.get("applies_to") != app:
                out["revised"] += 1
                if write:
                    revise(slug, old["id"], by, applies_to=app)
            continue
        p = parse(n["text"])
        if not says_anything(p):
            out["unstructured"].append(n)
            continue
        src = {"ref": n["ref"], "row": n["row"], "mark": n["mark"], "page": n["page"], "text": n["text"]}
        rec = {"source": src, "applies_to": app, **p, "about": about(p)}
        out["proposed"].append(rec)
        if write:
            add(slug, src, app, rec, by, status="proposed", src=SRC,
                cites=[{"kind": "footnote", "ref": n["ref"], "row": n["row"], "mark": n["mark"], "page": n["page"], "text": n["text"][:200]}])
    return out


def unstructured(slug: str, pages) -> list[dict]:
    """Footnotes on these pages that speak of an area, territory or date of change and have no coverage note: the refresh item."""
    have = {(c["source"]["ref"], c["source"].get("row")) for c in notes(slug).values()}
    out = []
    for n in _fn_rows(slug, pages):
        if HINT.search(n["text"] or "") and (n["ref"], n["row"]) not in have:
            out.append(n)
    return out


def describe(c: dict) -> str:
    """One line a reader understands: 'Allemagne 1) (p312 crops r004): includes la Sarre; from 1933 [proposed]'."""
    parts = []
    if c.get("includes"):
        parts.append("includes " + "; ".join(c["includes"]))
    if c.get("excludes"):
        parts.append("excludes " + "; ".join(c["excludes"]))
    if c.get("frontiers"):
        parts.append(f"frontiers of {c['frontiers']}")
    if c.get("from"):
        parts.append(f"from {c['from']}")
    if c.get("to"):
        parts.append(f"to {c['to']}")
    if c.get("says"):
        parts.append(c["says"])
    app = c.get("applies_to") or []
    where = ", ".join(sorted({f"{a['label'][:30]}" + (f" ({a['year']})" if a.get("year") else "") for a in app})[:4]) + (" …" if len(app) > 4 else "")
    return f"{c.get('id', '?')} [{c.get('status')}{', ' + c['about'] if c.get('about') else ''}] fn ({c['source'].get('mark')}) p{c['source'].get('page')}: {'; '.join(parts) or '?'}" + \
        (f" — on {where}" if where else " — on no marked cell found")


def words(c: dict) -> str:
    """For a reviewer (viewer tooltips): plain words, no ids or markup. 'Includes la Sarre (footnote 1, p312). Not checked yet.'"""
    parts = []
    if c.get("includes"):
        parts.append("includes " + "; ".join(c["includes"]))
    if c.get("excludes"):
        parts.append("excludes " + "; ".join(c["excludes"]))
    if c.get("frontiers"):
        parts.append(f"frontiers of {c['frontiers']}")
    if c.get("from"):
        parts.append(f"from {c['from']}")
    if c.get("to"):
        parts.append(f"until {c['to']}")
    if c.get("says"):
        parts.append(c["says"])
    s = "; ".join(parts) or "a note on what the figure covers"
    src = c.get("source") or {}
    where = f"footnote {src['mark']}, p{src.get('page')}" if src.get("mark") else f"p{src.get('page')}"
    state = {"proposed": " Read from the footnote's words, not checked yet.", "confirmed": "", "rejected": " Rejected."}.get(c.get("status"), "")
    return f"{s[0].upper()}{s[1:]} ({where}).{state}"
