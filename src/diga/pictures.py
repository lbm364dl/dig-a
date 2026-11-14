"""The pictures of a book (R62): every drawn form, seal, symbol or small drawing printed among the text or in a cell (▣), each with a
stable id, its box, the hash of its crop, what it shows and what it corresponds to. A register per book: library/sources/<slug>/pictures.jsonl
(a later line with the same id replaces the earlier one; `removed` retires an id, never reused).

A picture inside a text is the k-th ▣ of its cell; the record keeps a few characters on each side of it, so an edit of the text that adds
or drops a ▣ before it cannot move its id to another ▣: the record is matched by its context, and one whose context is gone is reported
as lost. A cell that is only ▣ (a forms table's drawn form) is a picture with k = 0 and the cell's box.

Addresses: SLUG/pNNN/ELEMENT/ROW#ID, e.g. ziyuan-2012/p1106/e0/r002#p1106-3."""
from __future__ import annotations

import hashlib
import re

from . import lib
from .element import Element, all_elements

PICTURE = "▣"
CTX = 4          # characters kept on each side of an inline picture to find it again after an edit


def path(slug: str):
    return lib.source_dir(slug) / "pictures.jsonl"


def register(slug: str) -> dict[str, dict]:
    out = {}
    for r in lib.read_jsonl(path(slug)):
        out[r["id"]] = r
    return {k: v for k, v in out.items() if not v.get("removed")}


def _all_ids(slug: str) -> set[str]:
    return {r["id"] for r in lib.read_jsonl(path(slug))}


def new_id(slug: str, page: int, taken: set[str] | None = None) -> str:
    taken = taken if taken is not None else _all_ids(slug)
    n = 1 + max([int(m.group(1)) for i in taken for m in [re.fullmatch(rf"p{page:04d}-(\d+)", i)] if m] or [0])
    return f"p{page:04d}-{n}"


def positions(v: str) -> list[int]:
    """Where the inline pictures stand in a cell's text (character offsets); [] for a cell that is only ▣ (a picture itself)."""
    v = str(v or "")
    return [] if v.strip() == PICTURE else [i for i, ch in enumerate(v) if ch == PICTURE]


def context(v: str, at: int) -> tuple[str, str]:
    return v[max(0, at - CTX):at], v[at + 1:at + 1 + CTX]


def crop_sha(slug: str, page: int, box: list[float]) -> str | None:
    """The hash of the picture's crop at 300 dpi (the same pixels give the same hash; a changed scan or box does not)."""
    try:
        from . import pdf
        p = pdf.render(lib.blob(slug), page, lib.cache_dir(slug) / f"_pic_{page:04d}_{'-'.join(str(round(v, 1)) for v in box)}.png", 300, box)
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    except Exception:          # noqa: BLE001  (no original here: the hash is made where the scan is)
        return None


def add(el: Element, row: str, col: str, k: int, box: list[float], by: str, shows: str | None = None, corresponds: str | None = None,
        src: str | None = None, pid: str | None = None) -> dict:
    """Record (or update) the picture at the k-th ▣ of a cell (k = 0 for a cell that is only ▣)."""
    st = el.state()
    v = str((st["rows"].get(row) or {}).get(col) or "")
    pos = positions(v)
    whole = v.strip() == PICTURE
    if not whole and not 0 <= k < len(pos):
        raise lib.FolioError(f"{el.ref}/{row}/{col} has {len(pos)} pictures (▣) in its text: no picture {k + 1}")
    if not (len(box) == 4 and 0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000):
        raise lib.FolioError(f"picture box {box} is not [x0, y0, x1, y1] in permille of the page")
    before, after = ("", "") if whole else context(v, pos[k])
    if pid is None:          # the same picture again (same cell, same place in the text) keeps its id
        here = index(el, st, migrate=True).get((row, col)) or []
        old = here[k] if k < len(here) else None
        pid = old["id"] if old and old.get("id") else new_id(el.ref.slug, el.ref.page)
    rec = {"id": pid, "ref": str(el.ref), "page": el.ref.page, "row": row, "col": col, "k": 0 if whole else k, "whole": whole,
           "before": before, "after": after, "box": [round(float(x), 1) for x in box], "sha": crop_sha(el.ref.slug, el.ref.page, box),
           "shows": shows, "corresponds": corresponds, "src": src, "by": by, "at": lib.now()}
    lib.append_jsonl(path(el.ref.slug), lambda ex: rec)
    return rec


def remove(slug: str, pid: str, by: str, why: str) -> None:
    lib.append_jsonl(path(slug), lambda ex: {"id": pid, "removed": True, "why": why, "by": by, "at": lib.now()})


def index(el: Element, st: dict | None = None, migrate: bool = False) -> dict[tuple, list]:
    """{(row, col): [record or None, one per ▣ in the cell's text now]} (a cell that is only ▣: one entry). Records are matched to the
    ▣ by their context; a record whose context is gone is under the key ('lost', id)."""
    st = st or el.state()
    recs = [r for r in register(el.ref.slug).values() if r["ref"] == str(el.ref)]
    if migrate:            # only where something writes anyway: a read never changes the register
        _migrate(el, st, recs)
        recs = [r for r in register(el.ref.slug).values() if r["ref"] == str(el.ref)]
    else:
        recs = recs + _provisional(el, st, recs)
    out: dict = {}
    by_cell: dict = {}
    for r in recs:
        by_cell.setdefault((r["row"], r["col"]), []).append(r)
    for (row, col), rs in by_cell.items():
        v = str((st["rows"].get(row) or {}).get(col) or "")
        if v.strip() == PICTURE:
            out[(row, col)] = [max(rs, key=lambda r: r["at"])]
            continue
        pos = positions(v)
        slots: list = [None] * len(pos)
        for r in sorted(rs, key=lambda r: r["k"]):
            ctxs = [context(v, p) for p in pos]
            exact = [i for i, c in enumerate(ctxs) if slots[i] is None and c == (r["before"], r["after"])]
            near = [i for i, c in enumerate(ctxs) if slots[i] is None and (c[0][-2:] == r["before"][-2:] or c[1][:2] == r["after"][:2])]
            pick = exact or near
            if pick:
                slots[min(pick, key=lambda i: abs(i - r["k"]))] = r
            else:
                out[("lost", r["id"])] = r
        out[(row, col)] = slots
    return out


def _provisional(el: Element, st: dict, recs: list[dict]) -> list[dict]:
    """Picture boxes recorded before the register, as records without an id (counted, shown; ids come at the next write)."""
    have = {(r["row"], r["col"]) for r in recs}
    out = []
    for e in el.events():
        if e["event"] != "pinpictures" or (e.get("row"), e.get("col")) in have or e.get("row") not in st["rows"]:
            continue
        v = str(st["rows"][e["row"]].get(e["col"]) or "")
        pos = positions(v)
        if len(pos) == len(e.get("figures") or []):
            out = [r for r in out if (r["row"], r["col"]) != (e["row"], e["col"])]
            for k, b in enumerate(e["figures"]):
                before, after = context(v, pos[k])
                out.append({"id": None, "ref": str(el.ref), "page": el.ref.page, "row": e["row"], "col": e["col"], "k": k, "whole": False,
                            "before": before, "after": after, "box": b, "shows": None, "corresponds": None, "at": e.get("at") or ""})
    return out


def _migrate(el: Element, st: dict, recs: list[dict]) -> None:
    """Picture boxes recorded before the register (`pinpictures` events) get ids once, in their order."""
    have = {(r["row"], r["col"]) for r in recs}
    taken = None
    for e in el.events():
        if e["event"] != "pinpictures" or (e.get("row"), e.get("col")) in have or e.get("row") not in st["rows"]:
            continue
        v = str(st["rows"][e["row"]].get(e["col"]) or "")
        pos = positions(v)
        if len(pos) != len(e.get("figures") or []):
            continue
        taken = taken if taken is not None else _all_ids(el.ref.slug)
        for k, b in enumerate(e["figures"]):
            pid = new_id(el.ref.slug, el.ref.page, taken)
            taken.add(pid)
            before, after = context(v, pos[k])
            lib.append_jsonl(path(el.ref.slug), lambda ex, pid=pid, k=k, b=b, before=before, after=after: {
                "id": pid, "ref": str(el.ref), "page": el.ref.page, "row": e["row"], "col": e["col"], "k": k, "whole": False,
                "before": before, "after": after, "box": b, "sha": crop_sha(el.ref.slug, el.ref.page, b), "shows": None,
                "corresponds": None, "src": "migrated from " + str(e.get("src") or "pin"), "by": e.get("by"), "at": lib.now()})
        have.add((e["row"], e["col"]))


def ink_fit(g, box: list[float]) -> tuple[str | None, list[str]]:
    """A picture's box against the ink at its own four edges (dense text leaves gaps between characters no wider than those inside one,
    so only the edges are judged): an edge 'cuts' when strokes cross it (ink just inside and just outside, no gap right outside); it
    'takes in' ink when, inside the box near that edge, an empty gap sets ink apart from the rest. Returns (problem or None, the edges).
    No fix is proposed: the agent looks at the page (a fix found from the ink alone was right about half the time on 字源)."""
    if g is None:
        return None, []
    import numpy as np
    Hp, Wp = g.shape
    x0, x1 = int(box[0] / 1000 * Wp), int(box[2] / 1000 * Wp)
    y0, y1 = int(box[1] / 1000 * Hp), int(box[3] / 1000 * Hp) + 1
    w, h = x1 - x0, y1 - y0
    if w < 6 or h < 6:
        return None, []
    mx, my = w // 2, h // 2
    lo, hi, top, bot = max(0, x0 - mx), min(Wp, x1 + mx), max(0, y0 - my), min(Hp, y1 + my)
    thr = min(160, float(np.percentile(g[top:bot, lo:hi], 90)) - 60)     # from the paper's brightness: a bold form can fill half the area
    cols = (g[y0:y1, lo:hi] < thr).sum(axis=0) >= 2          # ink columns across the box's rows
    rows = (g[top:bot, x0:x1] < thr).sum(axis=1) >= 2         # ink rows across the box's columns

    def edges(ink, a0, a1, name0, name1, size):
        gap = max(2, size // 12)
        empty = lambda a, b: a >= 0 and b <= len(ink) and a < b and not ink[a:b].any()
        out = []
        if ink[a0] and a0 > 0 and ink[a0 - 1] and not empty(a0 - gap - 1, a0 - 1):
            out.append(("cuts", name0))
        if ink[a1 - 1] and a1 < len(ink) and ink[a1] and not empty(a1 + 1, a1 + gap + 1):
            out.append(("cuts", name1))
        third = max(gap + 1, size // 3)
        if any(empty(x, x + gap) and ink[a0:x].any() and ink[x + gap:a1].any() for x in range(a0 + 1, a0 + third)):
            out.append(("takes in", name0))
        if any(empty(x - gap, x) and ink[x:a1].any() and ink[a0:x - gap].any() for x in range(a1 - 1, a1 - third, -1)):
            out.append(("takes in", name1))
        return out
    found = edges(cols, x0 - lo, x1 - lo, "left", "right", w) + edges(rows, y0 - top, y1 - top, "top", "bottom", h)
    if not found:
        return None, []
    return ("cuts" if any(k == "cuts" for k, _ in found) else "neighbour"), [f"{k} at the {e}" for k, e in found]


def box_problems(el: Element, st: dict | None = None) -> list[str]:
    """Inline pictures whose box cuts their ink or takes in a neighbour's, with the box their ink suggests."""
    st = st or el.state()
    from . import lines
    g = lines.gray(el.ref.slug, el.ref.page)
    out = []
    for key, rs in index(el, st).items():
        if key[0] == "lost":
            continue
        for r in rs or []:
            if r and not r.get("whole"):
                why, where = ink_fit(g, r["box"])
                if why:
                    out.append(f"{key[0]}/{key[1]}#{r['id']} box {r['box']}: {', '.join(where)} (look at it: dig-a view {el.ref} --cells)")
    return out


def missing(el: Element, st: dict | None = None) -> list[str]:
    """Cells whose text holds a ▣ with no picture record."""
    st = st or el.state()
    idx = index(el, st)
    out = []
    for rid, cells in st["rows"].items():
        for col, v in cells.items():
            n = len(positions(v))
            if n and (len(idx.get((rid, col)) or []) != n or None in (idx.get((rid, col)) or [])):
                got = sum(1 for x in (idx.get((rid, col)) or []) if x)
                out.append(f"{rid}/{col} ({got} of {n} pictures in its text have an id and a box)")
    return out


def check(slug: str, pages: list[int] | None = None, hashes: bool = False) -> list[str]:
    """Problems: a ▣ with no record, a record whose place in the text is gone, an id used twice, a crop whose pixels changed."""
    out, seen = [], {}
    for r in lib.read_jsonl(path(slug)):
        if not r.get("removed") and r["id"] in seen and seen[r["id"]] != (r["ref"], r["row"], r["col"]):
            out.append(f"{r['id']}: used for two places ({seen[r['id']]} and {(r['ref'], r['row'], r['col'])})")
        seen.setdefault(r["id"], (r.get("ref"), r.get("row"), r.get("col")))
    for el in all_elements(slug, pages=pages):
        st = el.state()
        if not st["rows"]:
            continue
        idx = index(el, st)
        out += [f"{el.ref}/{m}" for m in missing(el, st)]
        out += [f"{el.ref}: picture {k[1]} lost its place in the text (its context is no longer there)" for k in idx if k[0] == "lost"]
        out += [f"{el.ref}/{p}" for p in box_problems(el, st)]
        if hashes:
            for (row, col), rs in idx.items():
                for r in rs if row != "lost" else []:
                    if r and r.get("sha") and crop_sha(slug, el.ref.page, r["box"]) not in (None, r["sha"]):
                        out.append(f"{el.ref}/{row}#{r['id']}: its crop's pixels changed since it was recorded")
    return out
