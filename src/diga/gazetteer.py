"""R55: the gazetteer, names by date. A printed name (as printed, per book and language) -> a unit with the dates it is valid for, its
area as a book prints it, and the polygon(s) that stand for it, every statement cited.

library/gazetteer/entries.jsonl holds events: {n, event: entry, id, by, at, entry} (a later entry with the same id is a new version; old
ones stay). An entry:

  {id, name, kind, valid: {from, to}, printed: [{book, name, lang, refs: [ref], years?, note?}],
   area: [{km2, ref, as_of?}], polygon: {dataset, features: [fid], recipe?, note?}, coverage: ["slug:cvNNN"],
   not: [{name, why}], sources: [{title, url?, fetched?}], notes}

`check` refuses refs that do not exist and polygon features the dataset does not have; the area check (geo.area_check) is computed
from the first area and the features, never typed.
"""
from __future__ import annotations

import re

from . import geo, lib
from .covnotes import norm

KINDS = ("state", "colony", "protectorate", "mandate", "federation", "leased territory", "region", "province", "group", "other")


def root():
    return lib.home() / "gazetteer"


def path():
    return root() / "entries.jsonl"


def events() -> list[dict]:
    return lib.read_jsonl(path())


def entries() -> dict[str, dict]:
    """{id: latest entry, with version (its event n) and versions (count)}."""
    out = {}
    for e in events():
        prev = out.get(e["id"])
        out[e["id"]] = {**e["entry"], "id": e["id"], "version": e["n"], "versions": (prev["versions"] + 1) if prev else 1,
                        "by": e["by"], "at": e["at"]}
    return out


def _ref_ok(r: str) -> str | None:
    """Why a cited ref does not resolve, or None."""
    from .element import Element
    try:
        ref = lib.Ref.parse(r)
    except Exception as e:      # noqa: BLE001
        return f"{r}: {e}"
    if ref.element is None:
        return None if ref.page else f"{r}: names no page"
    el = Element(lib.Ref(ref.slug, ref.page, ref.element))
    if not el.exists():
        return f"{r}: no element"
    st = el.state()
    if ref.row and ref.row not in st["rows"]:
        return f"{r}: no row {ref.row}"
    if ref.col and ref.col not in {c["id"] for c in st["columns"]}:
        return f"{r}: no column {ref.col}"
    return None


def check(entry: dict) -> list[str]:
    """What is wrong with an entry (empty: fine)."""
    bad = []
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", entry.get("id") or ""):
        bad.append("id: lower case, digits and '-' (e.g. germany-1920-1938)")
    if not entry.get("name"):
        bad.append("name: what the unit is, in words")
    if entry.get("kind") not in KINDS:
        bad.append(f"kind: one of {', '.join(KINDS)}")
    v = entry.get("valid") or {}
    for k in ("from", "to"):
        if v.get(k) and not re.fullmatch(r"1[0-9]{3}(-\d\d(-\d\d)?)?", str(v[k])):
            bad.append(f"valid.{k}: YYYY or YYYY-MM-DD")
    if not entry.get("printed"):
        bad.append("printed: at least one name as a book prints it, with its refs")
    for p in entry.get("printed") or []:
        if not p.get("book") or not p.get("name"):
            bad.append("printed: each {book, name, refs}")
        for r in p.get("refs") or []:
            if (w := _ref_ok(r)):
                bad.append(f"printed {p.get('name')}: {w}")
    for a in entry.get("area") or []:
        if a.get("ref") and (w := _ref_ok(a["ref"])):
            bad.append(f"area: {w}")
    pol = entry.get("polygon") or {}
    if pol.get("features"):
        ds = pol.get("dataset") or "cshapes-2.0"
        if geo.available(ds):
            for f in pol["features"]:
                if not geo.feature(f, ds):
                    bad.append(f"polygon: {ds} has no feature {f}")
    elif not pol.get("recipe"):
        bad.append("polygon: features [gwcode@from] of a dataset, or a recipe to build it (say so when there is none)")
    for c in entry.get("coverage") or []:
        slug, _, cid = c.partition(":")
        from . import covnotes
        try:
            if cid not in covnotes.notes(lib.source(slug)["slug"]):
                bad.append(f"coverage: no note {c}")
        except lib.FolioError as e:
            bad.append(f"coverage {c}: {e}")
    return bad


def book_area(entry: dict) -> float | None:
    for a in entry.get("area") or []:
        if a.get("km2"):
            return float(a["km2"])
    return None


def area_check(entry: dict) -> dict | None:
    pol = entry.get("polygon") or {}
    if not pol.get("features"):
        return None
    return geo.area_check(book_area(entry), pol["features"], pol.get("dataset") or "cshapes-2.0")


def put(entry: dict, by: str) -> dict:
    bad = check(entry)
    if bad:
        raise lib.FolioError("gazetteer entry refused:\n  " + "\n  ".join(bad))
    entry = {k: v for k, v in entry.items() if k not in ("version", "versions", "by", "at", "area_check")}

    def make(ex):
        return {"n": max((e["n"] for e in ex), default=0) + 1, "event": "entry", "id": entry["id"], "by": by, "at": lib.now(), "entry": entry}
    return lib.append_jsonl(path(), make)


def _in(date: str | None, valid: dict) -> bool:
    if not date:
        return True
    d = str(date)
    lo, hi = str(valid.get("from") or "0000"), str(valid.get("to") or "9999")
    # a year matches a range that touches it
    return (lo[:len(d)] <= d <= hi[:len(d)]) if len(d) == 4 else (lo <= d <= hi)


def _in_years(date: str | None, years: str | None) -> bool:
    """A book that keeps a unit for years after it changed ('1928-1938' for Germany in its 1937 frontiers) means it for those years."""
    m = re.fullmatch(r"\s*(1\d{3})\s*(?:-\s*(1\d{3}))?\s*", str(years or ""))
    return bool(date and m and m.group(1) <= str(date)[:4] <= (m.group(2) or m.group(1)))


def lookup(name: str, date: str | None = None, book: str | None = None) -> list[dict]:
    """Entries whose printed name (accents, case and marks aside) is or starts the name asked, valid at the date, printed in that book."""
    n = norm(name)
    out = []
    for e in entries().values():
        hit = None
        for p in e.get("printed") or []:
            pn = norm(p["name"])
            if book and p.get("book") != book:
                continue
            if pn and (pn == n or n.startswith(pn + " ") or pn.startswith(n + " ") or pn == n.split(" ")[0]):
                hit = p
                break
        if hit is None and not book and n and n in norm(e.get("name")):
            hit = {"name": e["name"], "book": None}
        if hit is not None and (_in(date, e.get("valid") or {}) or _in_years(date, hit.get("years"))):
            out.append({**e, "matched": hit})
    return out


def by_ref(ref: str) -> list[dict]:
    """Entries that cite this element or row among their printed refs."""
    out = []
    for e in entries().values():
        for p in e.get("printed") or []:
            if any(r == ref or r.startswith(ref + "/") or ref.startswith(r + "/") for r in p.get("refs") or []):
                out.append(e)
                break
    return out
