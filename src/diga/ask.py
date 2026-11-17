"""R55: questions to the library (docs/queries.md). `dig-a ask` gathers the evidence for a question about a record, and stores the
answer an agent (or the maintainer) writes from it.

Evidence, in the order an answer should use it:
  1. the record: its row and cells, the table's name and head, the footnotes its marks point to, coverage notes applying to it;
  2. the same book elsewhere: rows of other elements that print the same name (definition tables, end notes, other tables);
  3. other books: rows that print the name (or a name the gazetteer gives for the same unit);
  4. the gazetteer entries for the name at the date, with their polygons and area checks; earlier answers about the same records.

An answer is stored in library/answers/<id>.jsonl (events: one `answer` per version; old versions stay) and rendered to <id>.md:
  {question, asked_by, records, summary, claims: [{text, cites: [resolved R52 cite], outside: [{title, url?, feature?}], confidence}],
   polygon: {gazetteer?, dataset, features, recipe?, area_check}, open: [..], gaps: [{text, scope, complaint}],
   gazetteer: [ids], coverage: ["slug:cvNNN"], depends_on: [{ref, version} | {gazetteer, version} | {coverage, n} | {file, sha256}]}
It is stale when anything in depends_on changed since (`dig-a ask --stale`).
"""
from __future__ import annotations

import re
from pathlib import Path

from . import cite, covnotes, gazetteer, geo, lib, numfmt
from .covnotes import norm
from .element import Element, all_elements, label_of

CONFIDENCE = ("high", "medium", "low")


def root() -> Path:
    return lib.home() / "answers"


def _path(aid: str) -> Path:
    return root() / f"{aid}.jsonl"


# ---- the evidence pack --------------------------------------------------------------------------------------------------------

def name_of(label: str) -> str:
    """The printed name of a row label, without its keys, dots and leaders: 'Allemagne 1)' -> 'Allemagne', '**) Cameroun (mand. brit.)'
    -> 'Cameroun (mand. brit.)'."""
    s = re.sub(r"\^?\(?\b\d{1,2}\)\^?|\*+\)?|[§†‡]|\.{2,}|(?:\s\.)+", " ", str(label or ""))
    return " ".join(s.split()).strip(" .,:;")


def _terms(name: str) -> list[str]:
    """Search terms for a name: the whole name normalised, and its first word when that is long enough to be telling."""
    n = norm(name)
    out = [n] if n else []
    head = norm(re.split(r"[(,:]", name)[0])
    if head and head != n and len(head) >= 4:
        out.append(head)
    return out


def _row_text(cells: dict) -> str:
    return " | ".join(v.strip() for v in cells.values() if (v or "").strip())


def _scan(terms: list[str], skip: set, books: list[str] | None = None, limit: int = 60) -> list[dict]:
    """Rows of every element (all books, or those named) whose text holds one of the terms as whole words."""
    rx = [re.compile(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])") for t in terms if t]
    if not rx:
        return []
    out = []
    slugs = books or sorted(d.name for d in (lib.home() / "sources").iterdir() if (d / "pages").is_dir())
    for slug in slugs:
        for el in all_elements(slug):
            if str(el.ref) in skip:
                continue
            try:
                st = el.state()
            except Exception:      # noqa: BLE001
                continue
            if st.get("retired") or not st.get("base"):
                continue
            rids = list(st["rows"])
            for i, (rid, cells) in enumerate(st["rows"].items()):
                t = _row_text(cells)
                if any(r.search(norm(t)) for r in rx):
                    fn = bool(cite.FN_EL.match(el.ref.element))
                    hit = {"ref": f"{el.ref}/{rid}", "element": st.get("name") or el.ref.element, "kind": "footnote" if fn else st["kind"],
                           "page": el.ref.page, "text": t[:400]}
                    if st["kind"] == "text":     # the lines after it: a heading or a sentence is read with what follows
                        hit["context"] = " ".join(_row_text(st["rows"][r]) for r in rids[i + 1:i + 5])[:600]
                    out.append(hit)
                    if len(out) >= 2000:
                        break
    # what defines a name comes first: running text (introductions, end notes), footnotes, then tables
    rank = {"text": 0, "footnote": 1}
    return sorted(out, key=lambda h: (rank.get(h["kind"], 2), h["ref"].split("/")[0], h["page"]))[:limit]


def record(ref_text: str) -> dict:
    """One record: {ref, element, name, page, label, name_printed, cells, header, footnotes, coverage, version}."""
    ref = lib.Ref.parse(ref_text).need("page", "element", "row")
    el = Element(lib.Ref(ref.slug, ref.page, ref.element)).must_exist()
    st = el.state()
    if ref.row not in st["rows"]:
        raise lib.FolioError(f"{ref}: no such row (rows: {', '.join(list(st['rows'])[:12])} …)")
    cells = st["rows"][ref.row]
    lab = label_of(st["columns"], cells, numfmt.of(ref.slug))
    tm = cite.table_marks(el, st)
    fns = []
    for rc, links in tm["cells"].items():
        r, _, c = rc.partition("|")
        if r == ref.row:
            fns += [{"at": f"{r}/{c}" if c else r, **{k: L.get(k) for k in ("mark", "ref", "row", "page", "text", "missing") if L.get(k) is not None}}
                    for L in links]
    for m in covnotes.marks_on(ref.slug, [ref.page]):
        if m["ref"] == str(el.ref) and m["row"] == ref.row and not any(f.get("mark") == m["mark"] for f in fns):
            n = next((x for x in cite.page_footnotes(ref.slug, m["fn"]["page"] or ref.page) if x["ref"] == m["fn"]["ref"] and x["row"] == m["fn"]["row"]), None)
            fns.append({"at": f"{m['row']}/{m['col']}", "mark": m["mark"], "ref": m["fn"]["ref"], "row": m["fn"]["row"], "page": m["fn"]["page"],
                        "text": (n or {}).get("text")})
    hdr = [{"cols": h["cols"], "text": h["text"]} for h in st.get("header") or []]
    cov = [{"id": f"{ref.slug}:{c['id']}", "status": c["status"], "says": covnotes.describe(c)} for c in covnotes.applying(ref.slug, str(el.ref), ref.row)]
    return {"ref": f"{el.ref}/{ref.row}", "element": str(el.ref), "name": st.get("name"), "page": ref.page, "label": lab,
            "name_printed": name_of(lab), "cells": cells, "columns": [c["id"] for c in st["columns"]], "header": hdr,
            "footnotes": fns, "coverage": cov, "version": el.version()}


def evidence(question: str, refs: list[str], names: list[str] | None = None, date: str | None = None, limit: int = 40) -> dict:
    """The evidence pack for a question about records (and/or names): what an answer is built from, in order."""
    recs = [record(r) for r in refs]
    names = list(dict.fromkeys([*(names or []), *(r["name_printed"] for r in recs)]))
    books = sorted({lib.Ref.parse(r).slug for r in refs})
    skip = {r["element"] for r in recs}
    same_book, other_books, gaz = [], [], []
    for nm in names:
        terms = _terms(nm)
        same_book += _scan(terms, skip, books, limit)
        gaz += [g for g in gazetteer.lookup(nm, date) if g["id"] not in {x["id"] for x in gaz}]
    alt = {p["name"] for g in gaz for p in g.get("printed") or []} - set(names)
    for nm in [*names, *sorted(alt)]:
        others = sorted({d.name for d in (lib.home() / "sources").iterdir() if (d / "pages").is_dir()} - set(books))
        other_books += _scan(_terms(nm), skip, others, limit)
    for r in recs:
        gaz += [g for g in gazetteer.by_ref(r["ref"]) if g["id"] not in {x["id"] for x in gaz}]
    for g in gaz:
        g["area_check"] = gazetteer.area_check(g)
    prior = [a for a in answers().values() if set(a.get("records") or []) & set(refs) or set(a.get("gazetteer") or []) & {g["id"] for g in gaz}]
    dedup = lambda xs: list({x["ref"]: x for x in xs}.values())
    return {"question": question, "date": date, "records": recs, "names": names,
            "same_book": dedup(same_book)[:limit], "other_books": dedup(other_books)[:limit],
            "gazetteer": gaz, "answers": [{"id": a["id"], "question": a["question"], "summary": a.get("summary"), "stale": stale(a)} for a in prior],
            "geo": {ds: geo.available(ds) for ds in geo.DATASETS},
            "how": "build the answer in this order: the record and its footnotes and coverage notes; the same book (definition tables, "
                   "end notes); other books; the gazetteer and outside sources (cited by title, version, feature). Write it as JSON "
                   "(dig-a ask --template) and store it: dig-a ask \"QUESTION\" --ref REF --answer FILE --by NAME"}


TEMPLATE = {
    "question": "which area does IIA 1938-39 'Allemagne 1)' stand for, and which polygon?",
    "records": ["iia-1938-39/p312/crops/r004"],
    "summary": "one or two plain sentences: the answer (no markup)",
    "claims": [{"text": "a statement", "cites": ["iia-1938-39/p40/area/r002", "fn:iia-1938-39/p312/footnotes/r003"],
                "outside": [{"title": "CShapes 2.0", "feature": "cshapes-2.0:255@1920-02-10"}], "confidence": "high"}],
    "gazetteer": ["germany-1920-1938"],
    "polygon": {"gazetteer": "germany-1920-1938"},
    "coverage": ["iia-1938-39:cv001"],
    "open": ["what stays uncertain"],
    "gaps": [{"text": "what the library lacked for this answer", "scope": "book"}],
}


# ---- storing --------------------------------------------------------------------------------------------------------------------

def answer_id(question: str, records: list[str]) -> str:
    base = records[0] if records else question
    s = norm(base.replace("/", " ")).replace(" ", "-")
    q = lib.sha256_bytes(f"{question}|{'|'.join(sorted(records))}".encode())[:6]
    return f"{s[:60]}-{q}"


def _cite(text: str, base: lib.Ref | None) -> dict:
    """A claim's book cite, checked and stored as the R52 targets are: absolute refs, fn:REF, fn:MARK@pN (with a record as base)."""
    t = text.strip()
    body = t.split(":", 1)[1] if t.lower().startswith(("fn:", "footnote:")) else t
    parts = body.strip("/").split("/")
    if len(parts) >= 2 and re.fullmatch(r"p0*\d+", parts[1]):
        r = lib.Ref.parse(body.split("@")[0])
        if r.element is None:            # a page no element holds yet (say so in the claim): cited, not resolvable to a line
            return {"kind": "page", "ref": str(r), "page": r.page, "text": f"page {r.page} (pdf)"}
        b = lib.Ref(r.slug, r.page, r.element)
    else:
        b = base
    if b is None:
        raise lib.FolioError(f"cite '{t}': give an absolute ref (slug/pN/element[/row[/col]]) when no record is asked about")
    st = Element(lib.Ref(b.slug, b.page, b.element)).must_exist().state()
    return cite.parse(lib.Ref(b.slug, b.page, b.element), st, t, st.get("name"))


def _depends(rec: dict) -> list[dict]:
    els = set()
    for r in rec.get("records") or []:
        x = lib.Ref.parse(r)
        els.add(str(lib.Ref(x.slug, x.page, x.element)))
    for c in rec.get("claims") or []:
        for t in c.get("cites") or []:
            if t.get("kind") != "page":
                els.add(t["ref"])
    out = [{"ref": e, "version": Element(lib.Ref.parse(e)).version()} for e in sorted(els)]
    g = gazetteer.entries()
    for gid in rec.get("gazetteer") or []:
        out.append({"gazetteer": gid, "version": g[gid]["version"]})
    for cv in rec.get("coverage") or []:
        slug, _, cid = cv.partition(":")
        out.append({"coverage": cv, "n": covnotes.notes(slug)[cid]["n"]})
    for f in rec.get("files") or []:
        p = Path(f) if Path(f).is_absolute() else lib.home().parent / f
        out.append({"file": f, "sha256": lib.sha256_file(p) if p.exists() else None})
    return out


def store(data: dict, by: str, file_gaps: bool = True) -> dict:
    """Check an answer written by an agent and keep it as a new version. Returns the stored record."""
    q = (data.get("question") or "").strip()
    if not q:
        raise lib.FolioError("an answer needs its question")
    recs = [str(lib.Ref.parse(r).need("page", "element", "row")) for r in data.get("records") or []]
    for r in recs:
        record(r)                     # the record must exist
    base = lib.Ref.parse(recs[0]) if recs else None
    bad, claims = [], []
    for i, c in enumerate(data.get("claims") or [], 1):
        if not (c.get("text") or "").strip():
            bad.append(f"claim {i}: no text")
            continue
        cs = []
        for t in c.get("cites") or []:
            try:
                cs.append(_cite(t, base))
            except lib.FolioError as e:
                bad.append(f"claim {i}: {e}")
        if not cs and not c.get("outside"):
            bad.append(f"claim {i}: cites nothing (a page, row, cell or footnote; or an outside source)")
        if c.get("confidence") and c["confidence"] not in CONFIDENCE:
            bad.append(f"claim {i}: confidence is one of {', '.join(CONFIDENCE)}")
        claims.append({"text": c["text"].strip(), "cites": cs, "outside": c.get("outside") or [], "confidence": c.get("confidence")})
    if not claims:
        bad.append("no claims: an answer is a list of claims, each citing the print or an outside source")
    g = gazetteer.entries()
    for gid in data.get("gazetteer") or []:
        if gid not in g:
            bad.append(f"gazetteer: no entry {gid} (dig-a gazetteer --put FILE first)")
    for cv in data.get("coverage") or []:
        slug, _, cid = cv.partition(":")
        try:
            if cid not in covnotes.notes(lib.source(slug)["slug"]):
                bad.append(f"coverage: no note {cv}")
        except lib.FolioError as e:
            bad.append(f"coverage {cv}: {e}")
    pol = dict(data.get("polygon") or {})
    if pol.get("gazetteer"):
        e = g.get(pol["gazetteer"])
        if not e:
            bad.append(f"polygon: no gazetteer entry {pol['gazetteer']}")
        else:
            pol = {"gazetteer": e["id"], **(e.get("polygon") or {}), "book_km2": gazetteer.book_area(e),
                   "area_ref": next((a.get("ref") for a in e.get("area") or [] if a.get("km2")), None), "area_check": gazetteer.area_check(e)}
    elif pol.get("features"):
        pol["area_check"] = geo.area_check(pol.get("book_km2"), pol["features"], pol.get("dataset") or "cshapes-2.0")
    gaps = [x if isinstance(x, dict) else {"text": str(x)} for x in data.get("gaps") or []]
    for x in gaps:
        x.setdefault("scope", "book")
        if x["scope"] not in ("book", "dig-a"):
            bad.append(f"gap '{x['text'][:40]}': scope is book or dig-a")
    if bad:
        raise lib.FolioError("answer refused:\n  " + "\n  ".join(bad))
    aid = data.get("id") or answer_id(q, recs)
    prev = versions(aid)
    rec = {"id": aid, "question": q, "asked_by": data.get("asked_by") or by, "records": recs, "summary": (data.get("summary") or "").strip(),
           "claims": claims, "polygon": pol or None, "open": list(data.get("open") or []), "gaps": gaps,
           "gazetteer": list(data.get("gazetteer") or []), "coverage": list(data.get("coverage") or []), "files": list(data.get("files") or []),
           "changed": data.get("changed") or (None if not prev else "revised")}
    rec["depends_on"] = _depends(rec)
    if file_gaps and recs:
        for x in gaps:
            x["complaint"] = _file_gap(lib.Ref.parse(recs[0]).slug, aid, x, by)

    def make(ex):
        return {"n": max((e["n"] for e in ex), default=0) + 1, "event": "answer", "by": by, "at": lib.now(), **rec}
    out = lib.append_jsonl(_path(aid), make)
    (root() / f"{aid}.md").write_text(render(out), encoding="utf-8")
    return out


def _file_gap(slug: str, aid: str, gap: dict, by: str) -> str:
    """A gap is a complaint (docs/harness.md): the same words again count as the same complaint seen again, so recurring gaps rank."""
    from . import harness as H
    cs = H.complaints(slug)
    unit = f"ask:{aid}"
    words = lambda t: norm(re.sub(r"^R55 gap \([^)]*\):\s*", "", t or ""))     # the gap's words, without the answer it was first filed by
    same = next((c for c in cs.values() if words(c["text"]) == words(gap["text"]) and c["status"] not in ("fixed", "rejected")), None)
    if same:
        if unit not in same["units"]:
            lib.append_jsonl(H.complaints_path(slug), lambda ex: {"at": lib.now(), "by": by, "event": "seen", "id": same["id"], "unit": unit})
        return same["id"]

    def make(ex):
        nums = [int(e["id"][1:]) for e in ex if str(e.get("id", ""))[1:].isdigit()]
        return {"at": lib.now(), "by": by, "event": "new", "id": f"c{max(nums, default=0) + 1:03d}", "unit": unit,
                "text": f"R55 gap ({aid}): {gap['text']}", "scope": "dig-a" if gap["scope"] == "dig-a" else "book"}
    return lib.append_jsonl(H.complaints_path(slug), make)["id"]


# ---- reading answers back ---------------------------------------------------------------------------------------------------------

def versions(aid: str) -> list[dict]:
    return lib.read_jsonl(_path(aid))


def answers() -> dict[str, dict]:
    out = {}
    if not root().is_dir():
        return out
    for p in sorted(root().glob("*.jsonl")):
        vs = lib.read_jsonl(p)
        if vs:
            out[p.stem] = {**vs[-1], "versions": len(vs)}
    return out


def stale(a: dict) -> list[str]:
    """What changed since the answer was stored (empty: up to date)."""
    out = []
    g = None
    for d in a.get("depends_on") or []:
        try:
            if "ref" in d:
                v = Element(lib.Ref.parse(d["ref"])).version()
                if v != d["version"]:
                    out.append(f"{d['ref']} v{d['version']} -> v{v}")
            elif "gazetteer" in d:
                g = gazetteer.entries() if g is None else g
                cur = (g.get(d["gazetteer"]) or {}).get("version")
                if cur != d["version"]:
                    out.append(f"gazetteer {d['gazetteer']} changed")
            elif "coverage" in d:
                slug, _, cid = d["coverage"].partition(":")
                cur = (covnotes.notes(slug).get(cid) or {}).get("n")
                if cur != d["n"]:
                    out.append(f"coverage note {d['coverage']} changed")
            elif "file" in d:
                p = Path(d["file"]) if Path(d["file"]).is_absolute() else lib.home().parent / d["file"]
                if (lib.sha256_file(p) if p.exists() else None) != d["sha256"]:
                    out.append(f"file {d['file']} changed")
        except lib.FolioError as e:
            out.append(f"{d}: {e}")
    # a new gazetteer entry naming one of the records also makes the answer stale
    known = set(a.get("gazetteer") or [])
    for r in a.get("records") or []:
        for e in gazetteer.by_ref(r):
            if e["id"] not in known and e["at"] > a["at"]:
                out.append(f"new gazetteer entry {e['id']} for {r}")
    return out


def about(ref: str) -> list[dict]:
    """Answers whose records or cites point at this element (or a row or cell of it): for the viewer."""
    out = []
    for a in answers().values():
        rows, cells = set(), set()
        hit = False
        for r in a.get("records") or []:
            x = lib.Ref.parse(r)
            if str(lib.Ref(x.slug, x.page, x.element)) == ref:
                hit = True
                rows.add(x.row)
        for c in a.get("claims") or []:
            for t in c.get("cites") or []:
                if t.get("ref") == ref:
                    hit = True
                    if t.get("col"):
                        cells.add(f"{t['row']}|{t['col']}")
                    elif t.get("row"):
                        rows.add(t["row"])
        if hit:
            st = stale(a)
            out.append({"id": a["id"], "question": a["question"], "summary": a.get("summary") or "", "at": a["at"], "by": a["by"],
                        "stale": bool(st), "stale_why": st, "records": a.get("records") or [], "rows": sorted(r for r in rows if r),
                        "cells": sorted(cells), "versions": a.get("versions", 1)})
    return out


def view(aid: str) -> dict:
    """An answer for the viewer: every cite resolved (text, label, box), the polygon with its area check, staleness."""
    vs = versions(aid)
    if not vs:
        raise lib.FolioError(f"no answer {aid}")
    a = vs[-1]
    cache: dict = {}
    claims = [{**c, "cites": [cite.resolve(t, cache) if t.get("kind") != "page" else t for t in c["cites"]]} for c in a["claims"]]
    return {**a, "claims": claims, "stale": bool(stale(a)), "stale_why": stale(a), "versions": len(vs)}


def render(a: dict) -> str:
    """The answer as Markdown for reading (library/answers/<id>.md)."""
    L = [f"# {a['question']}", "", f"Answer `{a['id']}`, version {a['n']}, by {a['by']}, {a['at'][:16].replace('T', ' ')}.", ""]
    if a.get("summary"):
        L += [a["summary"], ""]
    if a.get("records"):
        L += ["Records: " + ", ".join(f"`{r}`" for r in a["records"]), ""]
    L += ["## Claims", ""]
    for c in a["claims"]:
        src = [f"`{t['ref']}" + (f"/{t['row']}" if t.get("row") else "") + (f"/{t['col']}" if t.get("col") else "") + "`"
               + (f" (footnote {t['mark']})" if t.get("kind") == "footnote" and t.get("mark") else "") for t in c["cites"]]
        src += [o.get("title", "") + (f" {o['feature']}" if o.get("feature") else "") + (f" <{o['url']}>" if o.get("url") else "") for o in c["outside"]]
        L.append(f"- {c['text']}" + (f" [{c['confidence']}]" if c.get("confidence") else "") + f" — {'; '.join(src)}")
    pol = a.get("polygon")
    if pol:
        ac = pol.get("area_check") or {}
        L += ["", "## Polygon", "", f"- {pol.get('dataset') or ''} " + ", ".join(pol.get("features") or []) + (f"; recipe: {pol['recipe']}" if pol.get("recipe") else "")]
        if ac.get("diff_pct") is not None:
            L.append(f"- area check: book {ac['book_km2']:,.0f} km², polygon {ac['polygon_km2']:,.0f} km², {ac['diff_pct']:+.2f} % ({ac['verdict']})")
        elif ac:
            L.append(f"- area check: {ac.get('verdict')}")
    if a.get("open"):
        L += ["", "## Open", ""] + [f"- {x}" for x in a["open"]]
    if a.get("gaps"):
        L += ["", "## Gaps", ""] + [f"- {x['text']} (complaint {x.get('complaint', '-')}, {x['scope']})" for x in a["gaps"]]
    L += ["", "Depends on: " + ", ".join(d.get("ref") or d.get("gazetteer") or d.get("coverage") or d.get("file") for d in a.get("depends_on") or []), ""]
    return "\n".join(L)
