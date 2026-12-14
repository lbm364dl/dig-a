"""Run one function over every element of the library, in parallel (`dig-a over SCRIPT`).

A change to dig-a is measured over every book before and after. A script that walks the library in one process takes many minutes
when it loads pins, words or sums for each element; this runs the script's `each(el, st)` on all processors. The script is a Python
file defining

    def each(el, st):      # el: diga.element.Element, st: its state (el.state())
        return {...}       # anything JSON can hold; None: nothing to say of this element

Results come back as (ref, result) in the library's order. It reads only: `each` must change nothing.
"""
from __future__ import annotations

import json
import os
import runpy
import time
from concurrent.futures import ProcessPoolExecutor

from . import lib


def refs(books: list[str] | None = None, kind: str | None = "table") -> list[str]:
    from .element import all_elements
    names = books or sorted(p.name for p in (lib.home() / "sources").iterdir() if p.is_dir())
    out = []
    for b in names:
        for el in all_elements(lib.source(b)["slug"]):
            try:
                st = el.state()
            except Exception:          # noqa: BLE001  (an element that cannot be read is not measured)
                continue
            if st.get("retired") or (kind and kind != "all" and st.get("kind") != kind):
                continue
            out.append(str(el.ref))
    return out


def _work(job):
    script, chunk = job
    from .element import Element
    each = runpy.run_path(script)["each"]
    out = []
    for r in chunk:
        try:
            el = Element(lib.Ref.parse(r))
            res = each(el, el.state())
        except Exception as e:          # noqa: BLE001  (one element failing is a result, not the end of the measurement)
            res = {"error": f"{type(e).__name__}: {e}"[:300]}
        if res is not None:
            out.append((r, res))
    return out


def run(script: str, books: list[str] | None = None, kind: str | None = "table", workers: int | None = None) -> tuple[list, dict]:
    """([(ref, result)], {elements, seconds, workers}) of `each` in `script` over the library's elements of that kind."""
    t0 = time.time()
    all_refs = refs(books, kind)
    n = max(1, min(workers or (os.cpu_count() or 4), 32, len(all_refs) or 1))
    size = max(1, len(all_refs) // (n * 6) or 1)
    jobs = [(script, all_refs[i:i + size]) for i in range(0, len(all_refs), size)]
    if n == 1:
        parts = [_work(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=n) as ex:
            parts = list(ex.map(_work, jobs))
    return [x for p in parts for x in p], {"elements": len(all_refs), "seconds": round(time.time() - t0, 1), "workers": n}


def totals(results: list) -> dict:
    """Per book and in all: how many elements said something, and the sum of every number in their results (dict results)."""
    out: dict = {}
    for ref, res in results:
        for key in (ref.split("/")[0], "all books"):
            t = out.setdefault(key, {"elements": 0})
            t["elements"] += 1
            if isinstance(res, dict):
                for k, v in res.items():
                    if isinstance(v, bool) or not isinstance(v, (int, float)):
                        v = 1 if k == "error" else len(v) if isinstance(v, (list, dict)) else None
                    if v is not None:
                        t[k] = round(t.get(k, 0) + v, 6)
    return out


def write(results: list, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for ref, res in results:
            fh.write(json.dumps({"ref": ref, "result": res}, ensure_ascii=False) + "\n")
