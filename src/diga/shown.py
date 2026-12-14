from __future__ import annotations

import re

from . import lib

READINGS = {"whole": ("none", "above"), "wrap": ("value", "none", "negative"), "apart": ("value", "none"),
            "key": ("value", "none", "negative"), "type": ("value", "none", "negative")}
SAY = {"none": "adds nothing", "above": "stands for the figure above it", "value": "counts as its figure",
       "negative": "counts as the figure's negative"}
MIN_HOLDS = 20
RIVAL = 0.05


def _figure(text: str, mark) -> str:
    t = " ".join(str(text or "").split())
    if mark.form == "wrap":
        t = re.sub(r"^[(\[]\s*|\s*[)\]]$", "", t)
    elif mark.form == "apart":
        t = re.sub(r"\s*\[\(.*\)\]\s*$", "", t)
    elif mark.form == "key" and mark.text:
        t = t.removeprefix(mark.text).removesuffix(mark.text).strip()
    return t


def _above(st: dict, rid: str, col: str, fmt, cells: set) -> str:
    from . import numfmt
    last = ""
    for r, row in st["rows"].items():
        if r == rid:
            return last
        v = str(row.get(col) or "").strip()
        if (r, col) not in cells and numfmt.value(v, fmt) is not None:
            last = v
    return last


def substituted(st: dict, cells: set, mark, reading: str, fmt) -> dict:
    rows = {r: dict(c) for r, c in st["rows"].items()}
    for r, c in cells:
        v = st["rows"][r].get(c)
        if reading == "none":
            rows[r][c] = "0"
        elif reading == "above":
            rows[r][c] = _above(st, r, c, fmt, cells)
        else:
            f = _figure(v, mark)
            rows[r][c] = ("-" + f.lstrip("-−")) if reading == "negative" else f
    return {**st, "rows": rows}


def _instances(st: dict, fmt, cells: set) -> dict:
    from . import aligned
    out = {}
    for rel in aligned.sums_of(st, fmt):
        for r, c in cells:
            terms = aligned._sum_terms(rel, st, r, c)
            if terms:
                out.setdefault(frozenset(terms), (terms, float(rel.get("tol") or 0.0)))
    return out


def _holds(st: dict, fmt, terms: list, tol: float) -> bool | None:
    from . import numfmt
    tot, s, big = 0.0, 0.0, 0.0
    for (r, c), f in terms:
        v = numfmt.value(str((st["rows"].get(r) or {}).get(c) or "").strip(), fmt)
        if f > 0:
            if v is None:
                return None
            tot += v
        s += f * (v or 0.0)
        big = max(big, abs(v or 0.0))
    if not big:
        return None
    return abs(s) <= tol + 1e-6 * max(1.0, abs(tot))


def table(el, st: dict, mark, cells: set, fmt=None) -> dict:
    from . import numfmt
    fmt = fmt or numfmt.of(el.ref.slug, el.ref)
    readings = READINGS[mark.form]
    subs = {r: substituted(st, cells, mark, r, fmt) for r in readings}
    found: dict = {}
    for r in readings:
        found.update(_instances(subs[r], fmt, cells))
    out = {r: {"hold": 0, "only": 0} for r in readings}
    off = n = 0
    for terms, tol in found.values():
        if all(k in cells for k, _f in terms):
            continue
        got = {r: _holds(subs[r], fmt, terms, tol) for r in readings}
        if all(h is None for h in got.values()):
            continue
        n += 1
        held = [r for r, h in got.items() if h]
        for r in held:
            out[r]["hold"] += 1
        if len(held) == 1:
            out[held[0]]["only"] += 1
        off += not held
    return {"readings": out, "sums": n, "off": off}


def _in_scope(scope, el, chain) -> bool:
    if scope.level == "book":
        return True
    if scope.level == "pages":
        return el.ref.page in scope.pages
    if scope.level == "item":
        return scope.item in chain
    return scope.ref == str(el.ref)


def measure(slug: str, mark, scope, ents: list | None = None, els=None) -> dict:
    from . import legend as G
    from .element import all_elements
    slug = lib.source(slug)["slug"]
    ents = G.entries(slug) if ents is None else ents
    same = [e for e in ents if e.mark.key() == mark.key() and not _same(e.scope, scope)]
    mine = G.Entry("new", mark, None, (), None, scope, "none")
    total = {r: {"hold": 0, "only": 0} for r in READINGS[mark.form]}
    tables, ncells, sums, off = {}, 0, 0, 0
    for el in (all_elements(slug) if els is None else els):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st.get("kind") != "table":
            continue
        chain = G._item_chain(el) if scope.level == "item" or any(e.scope.level == "item" for e in same) else []
        if not _in_scope(scope, el, chain):
            continue
        here = G._rank(mine, el, chain, scope.col)
        if any((r := G._rank(e, el, chain, e.scope.col)) is not None and r < here for e in same):
            continue
        x = G.used(el, st).get(mark.key())
        if not x:
            continue
        cells = {tuple(c.split("/", 1)) for c in x["cells"]}
        if scope.level == "column":
            cells = {k for k in cells if k[1] == scope.col}
        if not cells:
            continue
        got = table(el, st, mark, cells)
        for r, n in got["readings"].items():
            total[r]["hold"] += n["hold"]
            total[r]["only"] += n["only"]
        sums += got["sums"]
        off += got["off"]
        tables[str(el.ref)] = st["version"]
        ncells += len(cells)
    return {"readings": total, "sums": sums, "off": off, "tables": tables, "cells": ncells, "when": lib.now()}


def _same(a, b) -> bool:
    return (a.level, a.item, tuple(a.pages), a.ref, a.col) == (b.level, b.item, tuple(b.pages), b.ref, b.col)


def winner(ev: dict) -> tuple[str | None, str]:
    rs = ev["readings"]
    best = max(rs, key=lambda r: (rs[r]["only"], rs[r]["hold"]))
    only = rs[best]["only"]
    rival = max((rs[r]["only"] for r in rs if r != best), default=0)
    if only < MIN_HOLDS:
        return None, (f"only {only} sums that hold a cell with the mark close when it {SAY[best]} and under no other reading (at "
                      f"least {MIN_HOLDS}, a measured parameter: docs/citations.md)")
    if rival > RIVAL * only:
        return None, (f"{rival} sums close under another reading only, against {only} when it {SAY[best]} (at most {RIVAL:.0%} as "
                      f"many, a measured parameter: docs/citations.md): the sums do not tell the meanings apart")
    return best, ""


def say(ev: dict) -> str:
    rs = ev["readings"]
    parts = [f"{n['only']} close only when it {SAY[r]} ({n['hold']} with it)" for r, n in rs.items()]
    return (f"{ev['sums']} sums through {ev['cells']} cells with the mark in {len(ev['tables'])} tables: {'; '.join(parts)}; "
            f"{ev['off']} close under no reading")


def stale_here(e, el, st: dict) -> bool:
    from . import legend as G
    was = (e.evidence or {}).get("tables") or {}
    if was.get(str(el.ref)) == st["version"]:
        return False
    return str(el.ref) in was or bool(G.used(el, st).get(e.mark.key()))


def stale(slug: str, e, els=None) -> list[str]:
    from . import legend as G
    from .element import all_elements
    out = []
    for el in (all_elements(slug) if els is None else els):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st.get("kind") != "table":
            continue
        chain = G._item_chain(el) if e.scope.level == "item" else []
        if _in_scope(e.scope, el, chain) and stale_here(e, el, st):
            out.append(str(el.ref))
    return out
