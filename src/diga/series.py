"""Which books of the library belong together (R136): the editions and volumes of one series.

A question about a convention of a book (a type style, a symbol, a unit) is looked for in the book and then in the other editions of
its series before it is anyone's question. This says which books those are, and how dig-a knows:

  recorded  the book's fact `series` (`dig-a fact SLUG series NAME --basis "…"`; `none`: the book belongs to no series)
  inferred  the slug up to its first year ('fao-crops-1953' -> 'fao-crops', 'iia-1938-39' -> 'iia', 'hertslet-africa-1896-v1' ->
            'hertslet-africa'): a guess from how books are named here, said as one; a book whose slug has no year is in no series

A recorded series of another book counts for it too: a book recorded in 'fao-production-yearbook' and one inferred as 'fao-crops'
are two series until someone records the second.
"""
from __future__ import annotations

import re

from . import lib

_YEAR = re.compile(r"^[12]\d{3}")


def inferred(slug: str) -> str | None:
    """The series a slug names: its words before the first that starts with a year; None when no word does, or none comes before."""
    parts = slug.split("-")
    for i, p in enumerate(parts):
        if _YEAR.match(p):
            return "-".join(parts[:i]) or None
    return None


def _slugs() -> list[str]:
    return sorted(d.parent.name for d in (lib.home() / "sources").glob("*/source.json"))


def of(slug: str) -> dict:
    """{name, how: recorded|inferred|none, basis}: the series of one book."""
    s = lib.source(slug)
    f = (s.get("facts") or {}).get("series")
    if f and str(f.get("value") or "").strip():
        v = str(f["value"]).strip()
        if v.lower() == "none":
            return {"name": None, "how": "recorded", "basis": f.get("basis")}
        return {"name": v, "how": "recorded", "basis": f.get("basis")}
    name = inferred(s["slug"])
    return {"name": name, "how": "inferred" if name else "none",
            "basis": f"the slug up to its first year ('{s['slug']}')" if name else "the slug has no year"}


def groups() -> dict[str, list[str]]:
    """{series: [slugs]} over the library; a book in no series is not listed."""
    out: dict = {}
    for slug in _slugs():
        try:
            n = of(slug)["name"]
        except Exception:          # noqa: BLE001  (a source that cannot be read belongs to nothing)
            continue
        if n:
            out.setdefault(n, []).append(slug)
    return out


def members(slug: str) -> list[str]:
    """The other books of the library in this book's series, in slug order (the book itself left out)."""
    n = of(slug)["name"]
    if not n:
        return []
    return [s for s in groups().get(n, []) if s != lib.source(slug)["slug"]]
