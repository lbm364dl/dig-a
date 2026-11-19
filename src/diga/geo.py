"""R55: boundary datasets kept in library/geo/ (README there: source, version, licence) and the area check.

Answers and gazetteer entries cite a feature by dataset and id, never its geometry. A CShapes 2.0 feature is `gwcode@valid-from`
(`255@1920-02-10`): the dataset's own country code and the first day the feature is valid (the gwsyear/month/day fields; the gwsdate
strings are UTC, 23:00 the day before). The area check compares the book's printed km² with the dataset's own `area` (km²).

library/geo/ is never published (online.py copies only the viewer's JSON; nothing here holds geometry for the viewer).
"""
from __future__ import annotations

import json
from pathlib import Path

from . import lib

DATASETS = {"cshapes-2.0": {"file": "cshapes-2.0/cshapes2.geojson", "licence": "CC BY-NC-SA 4.0",
                            "title": "CShapes 2.0 (ETH Zürich ICR), states and dependencies 1886-2019"}}
_IDX: dict = {}
# under ~0.5 % the same territory; a few % the same unit, another survey or its edges; more: another unit or date (trial R55)
SAME, CLOSE = 0.5, 5.0


def root() -> Path:
    return lib.home() / "geo"


def _date(y, m, d) -> str:
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


def features(dataset: str = "cshapes-2.0") -> dict[str, dict]:
    """{feature id: properties (name, gwcode, from, to, area_km2)}; geometry left out. {} when the dataset is not on this machine."""
    if dataset not in DATASETS:
        raise lib.FolioError(f"no dataset '{dataset}' (known: {', '.join(DATASETS)})")
    p = root() / DATASETS[dataset]["file"]
    if not p.exists():
        return {}
    key = (dataset, p.stat().st_mtime)
    if key not in _IDX:
        out = {}
        for f in json.loads(p.read_text(encoding="utf-8"))["features"]:
            q = f["properties"]
            fid = f"{q['gwcode']}@{_date(q['gwsyear'], q['gwsmonth'], q['gwsday'])}"
            out[fid] = {"id": fid, "name": q["cntry_name"], "gwcode": q["gwcode"], "from": _date(q["gwsyear"], q["gwsmonth"], q["gwsday"]),
                        "to": _date(q["gweyear"], q["gwemonth"], q["gweday"]), "area_km2": q.get("area"), "capital": q.get("capname")}
        _IDX.clear()
        _IDX[key] = out
    return _IDX[key]


def available(dataset: str = "cshapes-2.0") -> bool:
    return (root() / DATASETS.get(dataset, {}).get("file", "-")).exists()


def feature(fid: str, dataset: str = "cshapes-2.0") -> dict | None:
    return features(dataset).get(str(fid))


def at(gwcode: int, date: str, dataset: str = "cshapes-2.0") -> dict | None:
    """The feature of that code valid on that date (YYYY or YYYY-MM-DD; a year means its 1 July)."""
    d = date if len(date) > 4 else f"{date}-07-01"
    for f in features(dataset).values():
        if f["gwcode"] == int(gwcode) and f["from"] <= d <= f["to"]:
            return f
    return None


def search(name: str, date: str | None = None, dataset: str = "cshapes-2.0") -> list[dict]:
    d = (date if date and len(date) > 4 else f"{date}-07-01") if date else None
    n = name.lower()
    return [f for f in features(dataset).values() if n in f["name"].lower() and (d is None or f["from"] <= d <= f["to"])]


def area_check(book_km2: float | None, fids: list[str], dataset: str = "cshapes-2.0") -> dict:
    """{book_km2, polygon_km2, diff_pct, verdict, features: [{id, name, from, to, area_km2}], missing?}."""
    fs = [feature(f, dataset) for f in fids]
    out = {"dataset": dataset, "features": [f for f in fs if f], "book_km2": book_km2}
    if not available(dataset):
        return {**out, "verdict": "dataset not on this machine (library/geo/README.md)", "missing": list(fids)}
    miss = [fid for fid, f in zip(fids, fs) if not f]
    if miss:
        return {**out, "verdict": f"no such feature: {', '.join(miss)}", "missing": miss}
    poly = sum(f["area_km2"] or 0 for f in fs)
    out["polygon_km2"] = poly
    if not book_km2 or not poly:
        return {**out, "verdict": "no area to compare"}
    pct = round(100.0 * (poly - book_km2) / book_km2, 2)
    a = abs(pct)
    verdict = ("same territory" if a < SAME else "same unit, other survey or edges" if a <= CLOSE else "another unit or date: look again")
    return {**out, "diff_pct": pct, "verdict": verdict}


def number(v, decimal: str = ",") -> float | None:
    """A printed figure as a number, with the book's decimal mark: '470.715' -> 470715 and '1,49' -> 1.49 (decimal ','),
    '4,227,510' -> 4227510 (decimal '.')."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "")
    if not s:
        return None
    thou = "." if decimal == "," else ","
    s = s.replace(thou, "").replace(decimal, ".")
    try:
        return float(s)
    except ValueError:
        return None
