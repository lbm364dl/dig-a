"""A viewer: the raw scan beside what dig-a extracted from it, for every book in the library.

A person records here, through route_post and nothing else: a comment on a cell, a row, an element or a region of the
scan (comments.jsonl beside the book), raised as a doubt for an agent if asked, and its answer; a decision on a figure (as
printed, a correction, a held digit's value) or on a printed line no part holds; a note on the print. Readings, boxes and method are not changed here. Everything comes through dig-a's own functions (the element's state, its readings,
the rough layer, coverage); this module only gathers it into JSON for one HTML page (viewer.html, no build step, no
network). Each book is indexed lazily and each element summary is cached against its event log's size and mtime, so a
page change or the refresh button picks up what agents have written meanwhile.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pymupdf

from . import repeats
from . import settles
from . import asked, firstlook
from . import lib, mapview, numfmt, pdf, pin, printed, reasons, words
from .items import working_copy
from .element import (Element, differences, held_by_restoring, held_form_error, last_doubt_of_held, is_low, is_person, is_untold_person, label_of,
                      match_cols, match_rows, person_claim, person_untold, reviewer_words, with_restored, LOW)

# The viewer's page is kept in parts (viewer_page/: the skeleton, the styles by area, the script by area; parts.txt gives their order)
# and served as one HTML page, the parts joined as they stand: no build step, no framework, and the page a browser gets is one file.
PAGE = Path(__file__).with_name("viewer_page")


def page_parts() -> list[Path]:
    return [PAGE / p.strip() for p in (PAGE / "parts.txt").read_text(encoding="utf-8").splitlines() if p.strip()]


def page_html() -> str:
    """The viewer's page: its parts, in order, joined."""
    return "".join(p.read_text(encoding="utf-8") for p in page_parts())
SETTLE = ("resolve", "resettle")      # R52: a doubt's settlement, and a later one when the understanding changed: the latest counts
HELD = re.compile(r"\d\?|\?\d|^\s*\?+\s*$")
BIG_REPAIR = (5, 0.10)          # a "big repair": at least this many cells, and at least this share of the filled cells
_SUMMARY: dict = {}              # (events.jsonl path) -> (signature, summary)


def _sig(path: Path):
    try:
        s = path.stat()
        return (s.st_mtime_ns, s.st_size)
    except OSError:
        return None


def role(name: str, kind: str) -> str:
    n = name.lower()
    if n.startswith("head"):
        return "head"
    if n.startswith(("foot", "fn")):
        return "footnote"
    if n.startswith(("content", "toc")):
        return "contents"
    return kind or "text"


_LOGS: dict = {}          # a book's pages folder -> (when listed, logs)


def _logs(slug: str) -> list[Path]:
    """A book's element logs. Listed again at most every two seconds: every open tab asks for the book's signature every two
    seconds, and listing a book's directories is thousands of system calls, each of which gives up the interpreter's lock."""
    root = lib.source_dir(slug) / "pages"
    hit = _LOGS.get(root)
    now = time.monotonic()
    if hit and now - hit[0] < 2 and _IN_SERVER[0]:
        return hit[1]
    logs = sorted(root.glob("*/*/events.jsonl"))
    _LOGS[root] = (now, logs)
    return logs


def _element(slug: str, log: Path) -> Element:
    return Element(lib.Ref(lib.source(slug)["slug"], int(log.parent.parent.name), log.parent.name))


def region(el: Element, st: dict):
    """The box an element was read from (permille), and whose reading recorded it. The base reading's box, else the latest
    reading that has one (a typed import has none: the machine reading it replaced does)."""
    if not st["base"]:
        return None, None
    base = el.reading(st["base"])
    if base.get("box"):
        return base["box"], "base reading"
    for e in reversed(el.events()):
        if e["event"] == "reading":
            b = el.reading(e["reading"]).get("box")
            if b:
                return b, f"an earlier reading ({e['reading']}): the base is typed"
    return None, None


def first_reading_id(el: Element, events=None, st: dict | None = None) -> str | None:
    """The reading to call "the first reading": the earliest one that actually read something. A reading that came back
    blank or nearly (a failed first try: Tableau 1928 p97 exp has one with 6 empty rows before the real draft) is skipped
    when a later one that is not a typed import has the content; otherwise the very first reading."""
    evs = events if events is not None else el.events()
    ids = list(dict.fromkeys(e["reading"] for e in evs if e["event"] == "reading"))
    if not ids:
        return None
    want = _filled(st) if st else 0

    def filled(rd):
        return sum(1 for r in rd["rows"] for v in r["cells"].values() if (v or "").strip())
    from .readers import degenerate
    for rid in ids:
        rd = el.reading(rid)
        if rd["method"].get("reader") == "import" and rid != ids[0]:
            continue
        if degenerate(rd.get("columns") or [], rd.get("rows") or []) and len(ids) > 1:
            continue        # a degenerate answer (one character per cell) replaced later: a failed try, not the first reading (R26)
        if filled(rd) >= 0.25 * want:
            return rid
    return ids[0]


def failed_tries(el: Element, first_id: str | None, events=None) -> int:
    """Readings before the one counted as first: blank or degenerate tries that were replaced (R26)."""
    evs = events if events is not None else el.events()
    ids = list(dict.fromkeys(e["reading"] for e in evs if e["event"] == "reading"))
    return ids.index(first_id) if first_id in ids else 0


def _filled(st: dict) -> int:
    return sum(1 for cells in st["rows"].values() for v in cells.values() if (v or "").strip())


def _compare(st: dict, other: dict, fmt=None, keys: dict | None = None, looked=None) -> dict:
    """Where another reading differs from the content as it stands: the matched rows and columns, the differing cells, and
    the rows only one of them has. dig-a pairs rows by position when both have as many rows (match_rows), which pairs
    every line wrongly when the first reading lacks one line and invented another. So the pairing by printed labels, which
    dig-a uses when the counts differ, is tried as well (by giving the reading one empty spare row) and the pairing with
    fewer differences is kept; `aligned` says which. Every line is compared in place; the lines the reading set a column or two
    over (`slid`, element.slid_lines) are said apart, for the card to mark what it read there (_slid_at)."""
    best = None
    for how, rd in (("position", other), ("labels", {**other, "rows": other["rows"] + [{"id": "\u0000spare", "cells": {}}]})):
        rowmap = {a: b for a, b in match_rows(st, rd, fmt).items() if b != "\u0000spare"}
        d = differences(st, rd, fmt, keys, looked, find_slid=True)
        cost = len(d["diffs"]) + len(d["only_other"]) + len(d["only_current"])
        if best is None or cost < best[0]:
            best = (cost, how, rowmap, d)
        if how == "position" and len(other["rows"]) != len(st["rows"]):
            break                    # dig-a already paired by labels
    _, how, rowmap, d = best
    return {"rowmap": rowmap, "colmap": match_cols(st, other), "diffs": d["diffs"], "only_first": d["only_other"], "reading": other,
            "only_settled": d["only_current"], "same_layout": len(other["columns"]) == len(st["columns"]), "aligned": how,
            "slid": d.get("slid") or {}}


def _slid_at(c: dict, row: str, col: str) -> dict | None:
    """On a line the other reading (a `_compare`) set a column or two over: {"shift": k, "col": its column for this figure under
    that shift, or None}. The card shows that value marked as from a slid line, never as a plain reading of the cell (either the
    reading or the table slid the line), nor the figure of the column beside it. None: the line is not slid there."""
    sl = (c.get("slid") or {}).get(row)
    if sl and col in sl["cols"]:
        return {"shift": sl["shift"], "col": sl["cols"][col]}
    return None


def printed_cells(st: dict, keys: dict, looked, comps: dict, fmt=None) -> dict:
    asked = {(d["row"], d["col"]) for c in comps.values() for d in c["diffs"]}
    out = {}
    for r, col in sorted(asked):
        now = printed.read((st["rows"].get(r) or {}).get(col) or "", keys.get((r, col)), fmt=fmt, looked=(r, col) in looked)
        groups: list[dict] = [{"printed": now, "spellings": [], "is_current": True}]
        slid = []
        for rid, c in comps.items():
            orow, ocol, sl = c["rowmap"].get(r), c["colmap"].get(col), _slid_at(c, r, col)
            if sl:
                text = next((x["cells"].get(sl["col"]) for x in c["reading"]["rows"] if x["id"] == orow), None) if orow and sl["col"] else None
                slid.append({"reading": rid, "shift": sl["shift"], "text": text or "",
                             "same": bool(text) and not printed.doubt(now, printed.read(text, fmt=fmt))})
                continue
            if not (orow and ocol):
                continue
            rd = c["reading"]
            text = next((x["cells"].get(ocol) for x in rd["rows"] if x["id"] == orow), None)
            if text is None:
                continue
            held = (((rd.get("method") or {}).get("footnote_keys_moved_out") or {}).get(orow) or {}).get(ocol)
            p = printed.read(text, held, fmt=fmt)
            g = next((g for g in groups if not printed.doubt(g["printed"], p)), None)
            if g is None:
                g = {"printed": p, "spellings": [], "is_current": False}
                groups.append(g)
            g["spellings"].append({"reading": rid, "text": text, **({"key": held} if held else {})})
        if len(groups) < 2 and not slid:
            continue
        out[_k(r, col)] = {"cell": now.view(), "readings": [{**_parts_of(g["printed"]), "spellings": g["spellings"], "is_current": g["is_current"],
                                                             **({"differs": list(printed.doubt(now, g["printed"]))} if not g["is_current"] else {})}
                                                            for g in groups],
                           **({"slid": slid} if slid else {})}
    return out


def _parts_of(p) -> dict:
    v = p.view()
    return {k: v[k] for k in ("figure", "keys", "marks", "bracket", "apart") if k in v}


def _distance(st: dict, rd: dict, fmt=None, keys: dict | None = None, looked=None, comps: dict | None = None) -> dict:
    """How far one reading is from the table as it stands, for the History tab: cells that differ, rows only the
    reading has (dropped since) and rows only the settled table has (added since), out of the settled table's filled cells;
    and, cell by cell, what the reading says where it differs (`differ`, "row|col" -> its value) and which rows and columns of
    the table it covers at all (`rows_in`, `cols_in`): the History tab paints from them who gave each figure."""
    filled = _filled(st)
    try:
        c = _compare(st, rd, fmt, keys, looked)
    except Exception:
        return {"cells": None, "dropped": None, "added": None, "filled": filled, "aligned": None}
    if comps is not None:
        comps[rd["id"]] = c
    return {"cells": len(c["diffs"]), "dropped": len(c["only_first"]), "added": len(c["only_settled"]), "filled": filled,
            "rows": len(st["rows"]), "aligned": c["aligned"],
            "differ": {f"{d['row']}|{d['col']}": d["other"] for d in c["diffs"]}, "rows_in": sorted(c["rowmap"]), "cols_in": sorted(c["colmap"])}


SPLIT = re.compile(r"split from ([\w.-]+/p\d+/[\w-]+)")


def _parent(el: Element) -> Element | None:
    """The element this one was cut out of ("split from slug/p750/rawL" in a reading's method), if it says so."""
    for e in reversed(el.events()):
        if e["event"] == "reading":
            m = SPLIT.search(str(el.reading(e["reading"])["method"].get("how") or ""))
            if m:
                try:
                    p = Element(lib.Ref.parse(m.group(1)))
                except lib.DigaError:
                    return None
                return p if p.exists() and p.ref != el.ref else None
    return None


def _any_box(el: Element):
    """The latest box any reading of an element recorded, retired or not."""
    for e in reversed(el.events()):
        if e["event"] == "reading":
            b = el.reading(e["reading"]).get("box")
            if b:
                return b
    return None


def _tilt(slug: str, page: int) -> float:
    """The scan's tilt (dy/dx in permille) when the rough layer is OCR: `place_rows` gives each row's height with the tilt taken
    out (the height at the page's left edge), so a place drawn on the scan has to put it back: y(x) = y + tilt * x. A text layer
    has no tilt (the page is drawn straight)."""
    return pdf.rough_tilt(slug, page)


def _approx_box(el: Element, st: dict, column: list) -> list | None:
    """A tighter box for a table cut out of a column, from where its rows are in the rough layer (text layer or cached
    OCR; never run here). Only when most rows were found themselves, not placed between neighbours; the answer spans
    the first to the last row inside the column's width, and is marked approximate wherever it is drawn."""
    rows = [(r, label_of(st["columns"], c, numfmt.of(el.ref.slug, el.ref)), {k: v for k, v in c.items() if k != st["columns"][0]["id"]}) for r, c in st["rows"].items()]
    if st["kind"] != "table" or len(rows) < 3:
        return None
    try:
        placed = pdf.place_rows(el.ref.slug, el.ref.page, rows, column)
    except Exception:
        return None
    found = [v["y"] for v in placed.values() if v["how"].startswith("its ")]
    if len(found) < max(3, 0.7 * len(rows)):
        return None
    pitch = max(4.0, min(v.get("pitch", 10.0) for v in placed.values()))
    t = _tilt(el.ref.slug, el.ref.page)             # the rows' heights are at x = 0: on a tilted scan they run down to the right
    lo, hi = min(t * column[0], t * column[2]), max(t * column[0], t * column[2])
    return [column[0], max(column[1], min(found) + lo - pitch * 0.8), column[2], min(column[3], max(found) + hi + pitch * 0.8)]


def _title(st: dict) -> str:
    """A few words that say which table or text this is: the first column's name and the first label, or the first line."""
    if not st["rows"]:
        return ""
    first = next(iter(st["rows"].values()))
    if st["kind"] == "text" or len(st["columns"]) == 1:
        return (first.get(st["columns"][0]["id"]) or "")[:44]
    name = str(st["columns"][0].get("name") or "")
    if re.fullmatch(r"(c\d+|label|text|col\d*|r\d+)", name.strip().lower()):
        name = ""
    lab = label_of(st["columns"], first)
    return (f"{name} {lab}".strip() if lab and lab != name else name)[:44]


def summarize(el: Element, deep: bool = True) -> dict | None:
    """One element at a glance. `deep` also looks for a tighter box in the rough layer (slow over a whole book: the book
    listing does not need boxes and passes False)."""
    log = el.log
    sig = (_sig(log), _sig(pin.sidecar_path(el)))
    hit = _SUMMARY.get((str(log), deep))
    if hit and hit[0] == sig:
        return hit[1]
    evs = el.events()
    st = el.state(events=evs)
    if not st["base"]:
        out = None
    else:
        box, how = region(el, st)
        kind_of_box, parent, column = ("own" if box else None), None, None
        if not box:                 # no box of its own: the region of the column or strip it was cut from, if the reading says
            par = _parent(el)
            column = _any_box(par) if par else None
            if column:
                parent = par.ref.element
                box, kind_of_box = column, "column"
                how = f"no box of its own: read from {parent} (its box is the whole region {parent} was read from)"
                tight = _approx_box(el, st, column) if deep else None
                if tight:
                    box, kind_of_box = tight, "approx"
                    how = f"approximate: its rows found in the rough layer, inside the region of {parent}"
        side = pin.load(el, st) if deep else None
        rep = {}
        if deep and side and not side["stale"]:          # lines printed inside a table of the page are the table's: not this element's place
            try:
                from . import items as I
                rep = I.repeats_table(el, st)
            except Exception:          # noqa: BLE001
                rep = {}
            if rep and len(rep) < len(st["rows"]):
                side = {**side, "cells": [c for c in side["cells"] if c["row"] not in rep]}
        h = pin.hull(side) if side and not side["stale"] and st["kind"] != "figure" else None   # a figure's box is the picture's, not its lettering's
        if h:       # pinned: the cells' own hull is where the table is printed; the read box may be an earlier draft's (322 of 361 French tables)
            box, kind_of_box, how = [max(0, h[0] - 4), max(0, h[1] - 4), min(1000, h[2] + 4), min(1000, h[3] + 4)], "pinned", \
                "hull of the pinned cells (dig-a pin); the read box was " + ("none" if not box else " ".join(str(round(v)) for v in box))
        parts = None
        if h and side:          # printed in pieces (an entry that goes on at the top of the next column): one region per piece, not one
            parts = regions([c["box"] for c in side["cells"] if c.get("box")])          # hull over the page between them
            parts = [[max(0, p[0] - 4), max(0, p[1] - 4), min(1000, p[2] + 4), min(1000, p[3] + 4)] for p in parts] if len(parts) > 1 else None
        first = first_reading_id(el, evs, st)
        repairs = 0
        if first and (first != st["base"] or st["corrected"] or st["version"] > 1):
            try:
                c = _compare(st, el.reading(first), numfmt.of(el.ref.slug, el.ref))
                repairs = len(c["diffs"]) + len(c["only_first"]) + len(c["only_settled"])
            except Exception:
                repairs = 0
        filled = _filled(st)
        _res = with_restored(st, el)["restored"]
        held = sum(1 for rid, cells in st["rows"].items() for cid, v in cells.items() if HELD.search(v or "") and (rid, cid) not in _res)
        mis = sum(1 for i in st["issues"].values() if i.get("outcome") == "misprint kept")
        n_open = sum(1 for i in st["issues"].values() if i["open"])
        rd = el.reading(st["base"])
        out = {"ref": str(el.ref), "page": el.ref.page, "element": el.ref.element, "role": role(el.ref.element, st["kind"]),
               "kind": st["kind"], "version": st["version"], "rows": len(st["rows"]) - (len(rep) if deep and len(rep) < len(st["rows"]) else 0), "cols": len(st["columns"]),
               "open": n_open, "held": held, "misprints": mis, "repairs": repairs, "filled": filled,
               "big": repairs >= BIG_REPAIR[0] and repairs >= BIG_REPAIR[1] * max(1, filled),
               "box": box, "box_how": how, "box_kind": kind_of_box, "parent": parent, "column_box": column, "parts": parts,
               "pinned": (None if not side else ("stale" if side["stale"] else "current")), "pin_share": (side["counts"]["share"] if side else None),
               "title": _title(st), "name": st.get("name"), "name_src": st.get("name_src"), "retired": st.get("retired") or None, "reader": rd["method"].get("reader"), "model": rd["method"].get("model"),
               "first_reader": (el.reading(first)["method"].get("reader") if first else None), "notes": len(st["notes"]),
               "ocr": ocr_disagree(el, st, evs) if st["kind"] == "table" else None,
               "pin_outdated": bool(pin.sidecar_path(el).exists() and (lib.read_json(pin.sidecar_path(el)) or {}).get("code", 1) < pin.PIN_CODE)}
    out["blocks"] = _blocks_brief(el, st) if deep else []
    try:
        from . import items as I
        out["rough"] = I.rough_layer(el, st) if deep else False        # the page's rough layer: a working element, not a part
    except Exception:          # noqa: BLE001
        out["rough"] = False
    _SUMMARY[(str(log), deep)] = (sig, out)
    return out


def _key_side(st: dict, keys: dict, el=None) -> str:
    """Where this table prints its footnote marks, before the figure or after it, so marks set aside from the figures are shown on
    the side the print has them. Told by the table itself: the marks still written with a figure in its cells ('*10.9', '12.4²'); with
    none to go by, a key written 'N)' was read from in front of the figure (that is how a leading raised mark is transcribed), and
    any other after it."""
    try:                 # the reading recorded it when it set the marks aside
        rec = (el.reading(st["base"]).get("method") or {}).get("footnote_keys_side") if el is not None and st.get("base") else None
    except Exception:          # noqa: BLE001
        rec = None
    if rec in ("before", "after"):
        return rec
    before = after = 0
    for cells in st["rows"].values():
        for v in cells.values():
            t = str(v or "").strip()
            if re.match(r"^[*†‡§¹²³⁴-⁹]\s*[\d(]", t) or re.match(r"^\d{1,2}\)\s*[\d(]", t):
                before += 1
            elif re.search(r"\d\)?\s*[*†‡§¹²³⁴-⁹]$", t):
                after += 1
    if before or after:
        return "before" if before >= after else "after"
    ks = [str(k or "").strip() for k in keys.values()]
    return "before" if ks and sum(1 for k in ks if re.fullmatch(r"\d{1,2}\)", k)) >= len(ks) / 2 else "after"


def _blocks_brief(el: Element, st: dict) -> list[dict]:
    """R72: a text's blocks for the page's parts tree: [{id, role, how, lines, box, text (its first words), row (its first row)}]."""
    if st["kind"] != "text" or not st["rows"] or st.get("retired"):
        return []
    try:
        from . import paras
        return [{"id": b["id"], "role": b["role"], "how": b["how"], "lines": len(b["rows"]), "box": b["box"], "row": b["rows"][0],
                 "text": b["text"][:90], "full": b["text"], **({"path": b["path"]} if b.get("path") else {}), **({"part": b["part"]} if b.get("part") else {}),
                 **({"part_rows": b["part_rows"]} if b.get("part_rows") else {})}
                for b in paras.blocks(el, st)]
    except Exception:          # noqa: BLE001  (the tree still shows the part)
        return []


# ---- a book ---------------------------------------------------------------------------------

def _anchors(slug: str) -> dict[int, str]:
    out = {p: f.get("printed") for p, f in lib.page_facts(slug).items() if f.get("printed")}
    for an in lib.read_jsonl(lib.source_dir(slug) / "anchors.jsonl"):
        out[an["pdf_page"]] = an["printed"]
    return out


def _sections(slug: str) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for m in lib.read_map(slug):
        label = (m.get("label") or "").strip()
        text = f"{label} {m['title']}".strip() if label and not m["title"].lower().startswith(label.lower()) else m["title"]
        for p in m.get("pdf_pages") or []:
            out.setdefault(int(p), []).append(text[:90])
    return out


def units(slug: str) -> dict | None:
    from . import harness
    try:
        _, st, since = harness.state(slug)
    except lib.DigaError:
        return None
    except Exception:
        return None
    counts: dict = {}
    for v in st.values():
        counts[v["state"]] = counts.get(v["state"], 0) + 1
    return {"total": len(st), **counts}


def _code_files() -> list[Path]:
    """diga's own code: the page and the Python behind the API."""
    here = Path(__file__).parent
    return [PAGE / "parts.txt", *page_parts(), *sorted(here.glob("*.py"))]


_STARTED = {}


def _ui_sig() -> str:
    """The viewer's code as served: the page (read on every load) and the Python that was loaded when the server started.
    The page reloads itself when this changes; the server restarts itself when its Python changes (hot reload)."""
    page = max(p.stat().st_mtime_ns for p in [PAGE / "parts.txt", *page_parts()])
    return hashlib.sha1(f"{page}-{_STARTED.get('py', '')}".encode()).hexdigest()[:12]


def _py_sig() -> str:
    return ",".join(str(f.stat().st_mtime_ns) for f in _code_files() if f.suffix == ".py")


def _watch_code(srv) -> None:
    """Restart this server in place when dig-a's Python changes, so a code change shows without anyone restarting it.
    Waits until the files stop changing (an editor or agent may write several), and keeps serving if the new code
    does not even import."""
    import subprocess
    import time
    _STARTED["py"] = _py_sig()
    while True:
        time.sleep(1.5)
        try:
            now = _py_sig()
        except OSError:
            continue
        if now == _STARTED["py"]:
            continue
        time.sleep(1.5)
        if _py_sig() != now:
            continue                                     # still being written
        ok = subprocess.run([sys.executable, "-c", "import diga.viewer, diga.cli"], capture_output=True, text=True)
        if ok.returncode:
            print("dig-a viewer: the changed code does not import; still serving the old one:\n" + ok.stderr[-600:], flush=True)
            _STARTED["py"] = now
            continue
        print("dig-a viewer: code changed, restarting", flush=True)
        srv.server_close()
        _stop_workers()
        os.execv(sys.executable, [sys.executable, *sys.argv])


def book_signature(slug: str) -> str:
    h = hashlib.sha1()
    for log in _logs(slug):
        h.update(f"{log}{_sig(log)}".encode())
    return h.hexdigest()[:12]


def books() -> list[dict]:
    out = []
    for f in sorted((lib.home() / "sources").glob("*/source.json")):
        s = lib.read_json(f)
        n = len(_logs(s["slug"]))
        out.append({"slug": s["slug"], "title": (s["facts"].get("title") or {}).get("value") or s.get("original_filename") or s["slug"],
                    "pdf_pages": s["pdf_pages"], "elements_on_disk": n, "placement": s.get("placement") is not False,
                    "text_layer": bool(s.get("text_layer")), "has_blob": (lib.home() / "blobs" / f"{s['sha256']}.pdf").exists()})
    return out


def book(slug: str) -> dict:
    """The whole book at a glance: the unit counts, and per pdf page what is on it and how worrying it is."""
    s = lib.source(slug)
    slug = s["slug"]
    printed, sections = _anchors(slug), _sections(slug)
    pages: dict[int, dict] = {}
    totals = {"elements": 0, "open": 0, "held": 0, "misprints": 0, "big": 0, "repairs": 0, "ocr": 0, "pin_outdated": 0}
    for log in _logs(slug):
        sm = summarize(_element(slug, log), deep=False)
        if not sm or sm["retired"]:
            continue
        if sm.get("kind") == "text" and sm.get("reader") in ("ocr", "textlayer"):
            continue                # the page's rough machine text: kept for agents, not a reading of the page
        pg = pages.setdefault(sm["page"], {"n": 0, "open": 0, "held": 0, "misprints": 0, "big": 0, "repairs": 0, "ocr": 0, "ocr_checked": 0,
                                            "pin_outdated": 0})
        pg["n"] += 1
        if sm.get("ocr"):
            pg["ocr"] += sm["ocr"]["open"]
            pg["ocr_checked"] += sm["ocr"]["checked"]
        pg["pin_outdated"] += 1 if sm.get("pin_outdated") else 0
        for k in ("open", "held", "misprints", "repairs"):
            pg[k] += sm[k]
        pg["big"] += 1 if sm["big"] else 0
        totals["elements"] += 1
        for k in ("open", "held", "misprints", "repairs"):
            totals[k] += sm[k]
        totals["big"] += 1 if sm["big"] else 0
        totals["ocr"] += (sm.get("ocr") or {}).get("open", 0)
        totals["pin_outdated"] += 1 if sm.get("pin_outdated") else 0
    rows = []
    maps = set(mapview.map_pages(slug))      # pages with a map trial's polygons beside them (R38)
    sizes: dict[int, tuple[float, float]] = {}     # each page's shape, so the page drawer can lay thumbnails out before they load
    try:
        with pymupdf.open(lib.blob(slug)) as doc:
            for p in range(1, s["pdf_pages"] + 1):
                r = pdf._page(doc, p).rect
                sizes[p] = (round(r.width, 1), round(r.height, 1))
    except Exception:
        sizes = {}
    for p in range(1, s["pdf_pages"] + 1):
        pg = pages.get(p, {"n": 0, "open": 0, "held": 0, "misprints": 0, "big": 0, "repairs": 0, "ocr": 0, "ocr_checked": 0, "pin_outdated": 0})
        wh = sizes.get(p)
        rows.append({"pdf": p, "printed": printed.get(p), "section": "; ".join(sections.get(p, []))[:120], **pg, **({"map": True} if p in maps else {}),
                     **({"w": wh[0], "h": wh[1]} if wh else {})})
    t = (s["facts"].get("title") or {}).get("value") or s.get("original_filename") or slug
    return {"slug": slug, "title": t, "pdf_pages": s["pdf_pages"], "placement": s.get("placement") is not False,
            "text_layer": bool(s.get("text_layer")), "units": units(slug), "pages_read": len(pages), "totals": totals,
            "sig": book_signature(slug), "maps": sorted(maps), "pages": rows}


# ---- one page -------------------------------------------------------------------------------

def reading_order(els: list[dict]) -> None:
    """Sets `order` and `group` on a page's elements. Groups: "page" (has a box, own or approximate), "nobox" (only the
    region it was cut from, or nothing), "scratch" (retired, or a raw read others were cut from). Within "page": top to
    bottom, with side-by-side (narrow) boxes read left column then right between the full-width ones."""
    for e in els:
        e["group"] = "scratch" if e["scratch"] else ("page" if e["box"] and e["box_kind"] in ("own", "approx") else "nobox")
    placed = [e for e in els if e["group"] == "page"]
    wide = sorted((e for e in placed if e["box"][2] - e["box"][0] >= 700), key=lambda e: e["box"][1])

    def key(e):
        b = e["box"]
        if e in wide:
            return (2 * wide.index(e) + 1, 0, b[1])
        above = sum(1 for w in wide if w["box"][1] < b[1])
        return (2 * above, 0 if (b[0] + b[2]) / 2 < 500 else 1, b[1])

    def other(e):       # no position: by the column it was cut from (left first), then by name
        c = e["column_box"]
        return (0 if c is None else (0 if (c[0] + c[2]) / 2 < 500 else 1), e["element"])
    seq = sorted(placed, key=key) + sorted((e for e in els if e["group"] == "nobox"), key=other) + \
        sorted((e for e in els if e["group"] == "scratch"), key=lambda e: e["element"])
    for i, e in enumerate(seq):
        e["order"] = i
    els[:] = seq


def page_size(slug: str, page: int) -> tuple[float, float]:
    with pymupdf.open(lib.blob(slug)) as doc:
        pg = pdf._page(doc, page)
        return pg.rect.width, pg.rect.height


def _hull(boxes):
    bs = [b for b in boxes if b]
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)] if bs else None


def _fold(t) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(t or "").lower())


def page_tree(els: list[dict]) -> list[dict]:
    """The page as one tree, the way a reader takes it in: top-level parts first, each with what is inside it (R72). Nothing is
    worked out from positions. The nesting is what a reading of the page gave (its groups, as deep as they go: blocks.py); a page
    nobody read for structure is its parts side by side.
    A node: {id, kind: group|block|part, label, box, children?, ref?, row?, role?}. A `part` is an element (a table, a figure, a
    text); a `block` a paragraph, heading … of a text read as blocks; a `group` what the reading said holds them. A table block that
    names its table IS that table: one node, at the table's own place. A group is where its members are (their hull).
    A text read line by line whose words the page's reading already holds is not shown beside it (`held_by` on the element)."""
    live = [e for e in els if not e.get("scratch")]
    byref = {e["ref"]: e for e in live}
    whole = [e for e in live if e.get("structure_from") == "reading" and not e.get("region")]     # a reading of the page whole
    held_words = {_fold(w) for e in whole for b in e.get("blocks") or [] for w in str(b.get("full") or b.get("text") or "").split()}
    used: set = set()

    taken: dict = {}                 # part -> the rows of it already placed (a part printed in several places is placed line by line)
    rowbox: dict = {}

    def row_boxes(ref):
        if ref not in rowbox:
            out = {}
            try:
                from . import witness
                el = Element(lib.Ref.parse(ref))
                for u in witness._units(el, el.state()):
                    if u["boxes"]:
                        out.setdefault(u["row"], []).extend(u["boxes"])
            except Exception:          # noqa: BLE001
                pass
            rowbox[ref] = {r: _hull(bs) for r, bs in out.items()}
        return rowbox[ref]

    def part(e, rows=None):
        if rows:
            taken.setdefault(e["ref"], set()).update(rows)
            rb = row_boxes(e["ref"])
            # where those lines are, and nowhere else: lines with no place have none (never the whole part's extent)
            return {"kind": "part", "ref": e["ref"], "rows": list(rows), "label": e.get("name") or e["element"],
                    "box": _hull([rb.get(r) for r in rows]), "role": e.get("role") or e["kind"]}
        used.add(e["ref"])
        n = {"kind": "part", "ref": e["ref"], "label": e.get("name") or e["element"], "box": e.get("box"), "role": e.get("role") or e["kind"]}
        if e.get("structure_from") == "reading":
            n["children"] = of_blocks(e)
            n["box"] = _hull([c["box"] for c in n["children"]]) or n["box"]
        return n

    by_rows: dict = {}               # part -> every line of it some block names
    for e0 in live:
        for b0 in e0.get("blocks") or []:
            if b0.get("part") and b0.get("part_rows"):
                by_rows.setdefault(b0["part"], set()).update(b0["part_rows"])

    def all_rows(ref):
        try:
            return list(Element(lib.Ref.parse(ref)).state()["rows"])
        except Exception:          # noqa: BLE001
            return []

    def of_blocks(e):
        root: list = []
        for b in e.get("blocks") or []:
            if b["role"] == "line":
                continue
            level = root
            for g in b.get("path") or []:
                last = level[-1] if level else None
                if not (last and last["kind"] == "group" and last["label"] == g["label"]):
                    last = {"kind": "group", "label": g["label"], "box": None, "said": g.get("box"), "children": []}
                    level.append(last)
                level = last["children"]
            x = byref.get(b.get("part")) if b.get("part") else None        # a block that is a recorded part IS that part, whatever it is
            if x is not None and b.get("part_rows"):
                live_rows = set(all_rows(x["ref"]))             # a line since taken out of the part (a column head moved to its table) is not there
                rows_ = [r for r in b["part_rows"] if r in live_rows and r not in taken.get(x["ref"], ())]
                if rows_:
                    level.append(part(x, rows_))
            elif x is not None and x["ref"] in by_rows and x["ref"] not in used:
                # the part is placed line by line elsewhere: named whole here, it is the lines no other block names
                rows_ = [r for r in all_rows(x["ref"]) if r not in by_rows[x["ref"]] and r not in taken.get(x["ref"], ())]
                if rows_:
                    level.append(part(x, rows_))
            elif x is not None and x["ref"] not in used and x["ref"] not in taken:
                level.append(part(x))
            elif b.get("part") and (b.get("part") in used or b.get("part") in taken):
                continue
            else:
                level.append({"kind": "block", "ref": e["ref"], "row": b["row"], "role": b["role"], "box": b.get("box"),
                              "label": b["text"] if b["role"] != "table" or b["text"].strip() not in ("", "▦") else "a table no part holds yet"})

        def close(ns):
            for n in ns:
                if n["kind"] == "group":
                    close(n["children"])
                    n["children"] = [c for c in n["children"] if not (c["kind"] == "group" and not c["children"])]   # a group left with nothing
                    n["box"] = _hull([c["box"] for c in n["children"]]) or n.pop("said", None)
                    n.pop("said", None)
        close(root)
        return root
    top: list = []
    for e in whole:                      # the page's own reading is the page: its blocks and groups stand at the top
        used.add(e["ref"])
        top += of_blocks(e)
    for ref_, rs in list(taken.items()):          # lines of a part that the build placed nowhere stay in view, after the rest
        e_ = byref.get(ref_)
        if e_ is None or ref_ in used:
            continue
        try:
            left = [r for r in Element(lib.Ref.parse(ref_)).state()["rows"] if r not in rs]
        except Exception:          # noqa: BLE001
            left = []
        used.add(ref_)
        if left:
            n_ = part(e_, left)
            n_["unplaced"] = True
            top.append(n_)
    for e in live:
        if e["ref"] in used or e.get("inside"):
            continue
        if whole and e["kind"] == "text" and e.get("structure_from") != "reading":
            mine = [_fold(w) for b in e.get("blocks") or [] for w in str(b.get("full") or b.get("text") or "").split()]
            mine = [w for w in mine if w]
            if not mine and not e.get("rows"):
                continue                                   # an element with nothing in it is not a part of the page
            if mine and sum(1 for w in mine if w in held_words) >= 0.8 * len(mine):
                e["held_by"] = whole[0]["ref"]            # the same print, read before line by line: the page's reading holds it
                continue
        top.append(part(e))

    def number(ns, pre):
        for i, n in enumerate(ns):
            n["id"] = f"{pre}{i}"
            number(n.get("children") or [], f"{pre}{i}.")
    number(top, "")
    return top


def page_view(slug: str, page: int) -> dict:
    s = lib.source(slug)
    slug = s["slug"]
    w, h = page_size(slug, page)
    els = []
    for log in _logs(slug):
        if int(log.parent.parent.name) == page:
            sm = summarize(_element(slug, log))
            if sm:
                els.append(dict(sm))
    parents = {e["parent"] for e in els if e["parent"]}
    for e in els:       # a column read that other elements were cut from, or a retired element, is scratch
        e["scratch"] = bool(e["retired"]) or e["element"] in parents or working_copy(e["element"]) or bool(e.get("rough"))
    reading_order(els)
    # R72: the hierarchy of the page's parts by where they are printed: a table or a figure printed inside the extent of a running
    # text (a column of prose with its tables) is inside that text. `inside`: the ref of the smallest such text; the text's `holds`.
    live = [e for e in els if not e["scratch"] and e.get("box")]
    # first what was read: a text read as blocks says which tables stand among its blocks (blocks.held_parts)
    from . import blocks as _B
    byref = {e["ref"]: e for e in els}
    for t in live:
        if t["kind"] != "text":
            continue
        try:
            tel = Element(lib.Ref.parse(t["ref"]))
            tst = tel.state()
            rd = tel.reading(tst["base"])
        except Exception:          # noqa: BLE001
            continue
        if not _B.is_blocks_reading(rd):
            continue
        t["structure_from"] = "reading"
        t["region"] = rd.get("box")
        for _row, ref in _B.held_parts(rd):
            if ref and ref in byref and not byref[ref].get("inside"):
                byref[ref]["inside"] = t["ref"]
                t.setdefault("holds", []).append(ref)
    # Nothing is worked out from positions: a page whose structure nobody read shows its parts side by side, as what they are.
    tree = page_tree(els)
    printed = _anchors(slug).get(page)
    # R61: the items this page holds (entries, articles, tables, page furniture), each with its parts' regions here; each element
    # says which item it is part of, so the page can open on its items and show an item's parts when it is picked
    from . import items as I
    def _cell_boxes(ref):          # an item's regions come from its parts' own cell boxes, not their hulls (head and page number apart)
        try:
            el = Element(lib.Ref.parse(ref))
            st = el.state()
            side = pin.load(el, st)
            bs = [c["box"] for c in (side or {}).get("cells") or [] if c.get("box") and not (side or {}).get("stale")]
            bs += [h["box"] for h in pin.agent_boxes(el, st).values()]
            if bs:                         # a table's printed column headings are part of it: its outline holds them too
                bs += [h["box"] for h in (side or {}).get("header") or [] if h.get("box") and not (side or {}).get("stale")]
            return bs
        except Exception:          # noqa: BLE001
            return []
    regions = {e["ref"]: (_cell_boxes(e["ref"]) or e.get("parts") or ([e["box"]] if e.get("box") else [])) for e in els if not e.get("scratch")}
    page_items = I.on_page(slug, page, regions, row_boxes=_row_boxes)
    rough = {e["ref"] for e in els if e.get("rough")}          # the page's rough layer is no part of an item, whatever was recorded
    for it in page_items:
        it["parts"] = [p for p in it["parts"] if p["ref"] not in rough]
    page_items = [it for it in page_items if it["parts"]]
    page_items += implicit_items([e for e in els if not e.get("scratch")], page_items, regions)
    for it in page_items:          # a block of rows of an element in no item sits inside that element's own entry
        refs = {p["ref"] for p in it["parts"]}
        if not it.get("within") and len(refs) == 1 and all(p.get("rows") for p in it["parts"]):
            host = next((x for x in page_items if x.get("implicit") and x["parts"][0]["ref"] in refs), None)
            if host:
                it["within"] = host["id"]
                host.setdefault("children", []).append(it["id"])
                it["boxes"] = [it["box"]] if it.get("box") else []
    # the page's things in reading order, by where each begins (an entry that goes on in the next column by its first piece; full-width
    # ones between the columns, left column then right)
    at = [{"box": (it.get("boxes") or [it["box"]])[0], "box_kind": "own", "scratch": False, "column_box": None, "element": it["id"], "it": it} for it in page_items]
    reading_order(at)
    page_items = [x["it"] for x in at]
    of = {p["ref"]: {"id": it["id"], "role": p["role"], "title": it["title"], "kind": it["kind"], **({"implicit": True} if it.get("implicit") else {})}
          for it in page_items for p in it["parts"] if not p.get("rows")}       # rows of it in an item of their own: still the element's item
    for e in els:
        e["item"] = of.get(e["ref"])
    return {"slug": slug, "page": page, "printed": printed, "width_pt": w, "height_pt": h, "elements": els, "tree": tree, "items": page_items,
            "section": "; ".join(_sections(slug).get(page, [])), "pdf_pages": s["pdf_pages"], "placement": s.get("placement") is not False,
            "layout": words.regions(slug, page), "layout_model": (words.load_layout(slug, page) or {}).get("model"), "words": words.summary(slug, page)}


def _row_boxes(ref: str) -> dict[str, list]:
    """R61: each row's boxes on the scan, for an item made of rows: its cells' pinned boxes (and boxes recorded by hand), else where
    the row is placed (rows_placed: the reading's row box, or the rough layer)."""
    out: dict[str, list] = {}
    try:
        cv = cells_view(ref)
        for c in cv.get("cells") or []:
            if c.get("box") and c.get("status") != "blank" and not cv.get("stale"):
                out.setdefault(c["row"], []).append(c["box"])
        el = Element(lib.Ref.parse(ref))
        if any(r not in out for r in el.state()["rows"]):
            for r, p in (rows_placed(ref).get("rows") or {}).items():
                if r not in out and p.get("box"):
                    out[r] = [p["box"]]
    except Exception:          # noqa: BLE001  (an outline is a nicety: the item is still listed without it)
        pass
    return out


_ROLE_KIND = {"head": "page heading", "footnote": "footnotes", "contents": "contents"}


def implicit_items(els: list[dict], page_items: list[dict], regions_of: dict[str, list]) -> list[dict]:
    """R61 on pages with no items (done before items were asked for) or with some elements left out of them: each element that is part
    of no item stands as a top-level thing of its own, an item-like entry flagged `implicit` with that one element as its part, so the
    viewer opens every page the same way (one outline per thing, listed on the right, picked to show its parts)."""
    held = {p["ref"] for it in page_items for p in it["parts"] if not p.get("rows")}
    out = []
    for e in els:
        if e["ref"] in held:
            continue
        rs = regions_of.get(e["ref"]) or []
        kind = _ROLE_KIND.get(e.get("role")) or e.get("kind") or "text"
        title = e.get("name") or {"head": "Page heading", "footnotes": "Footnotes", "notes": "Notes"}.get(e["element"]) or e.get("title") or e["element"]
        out.append({"id": "el:" + e["element"], "implicit": True, "kind": kind, "title": title, "pages": [e["page"]], "parents": [],
                    "parts": [{"ref": e["ref"], "role": kind}], "regions": rs, "from": None, "on": None,
                    # outlined where the element is drawn on its own (its box, or its pieces): a table's cells set apart by space are
                    # not places apart, as an item's parts can be
                    "box": e.get("box"), "boxes": (e.get("parts") if len(e.get("parts") or []) > 1 else [e["box"]]) if e.get("box") else [],
                    "furniture": False})
    return out


def left_out(slug: str, page: int) -> list[str]:
    """The `left_out` entries of method/*.toml that name this pdf page: what was deliberately not held, and why."""
    out = []

    def walk(d):
        for k, v in d.items():
            if isinstance(v, dict):
                walk(v)
            elif k == "left_out":
                out.extend(map(str, v if isinstance(v, list) else [v]))
    for f in (lib.source_dir(slug) / "method").glob("*.toml"):
        try:
            walk(tomllib.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    hits = []
    for text in out:
        t = re.sub(r"\bp(\d+)\b", r"pdf \1", text)
        named = set()
        for run in re.findall(r"\bpdf\s+((?:\d+(?:\s*[-–]\s*\d+)?(?:\s*(?:,|and|&)\s*)?)+)", t):
            for a, b in re.findall(r"(\d+)(?:\s*[-–]\s*(\d+))?", run):
                named.update(range(int(a), int(b or a) + 1))
        if page in named:
            hits.append(text)
    return hits


_COV: dict = {}         # (slug, page) -> (signature, coverage)


def _cov_sig(slug: str, page: int) -> tuple:
    """What a page's coverage rests on: its elements' records and boxes, its rough layer, the book's method files and source."""
    logs = sorted((lib.source_dir(slug) / "pages" / f"{page:04d}").glob("*/events.jsonl")) or \
        [l for l in _logs(slug) if int(l.parent.parent.name) == page]
    return (tuple((str(l), _sig(l), _sig(l.with_name("pin.json"))) for l in logs),
            _sig(words.words_path(slug, page)), _sig(lib.cache_dir(slug) / "ocr" / f"p{page:04d}.json"),
            tuple((str(f), _sig(f)) for f in sorted((lib.source_dir(slug) / "method").glob("*.toml"))),
            _sig(lib.source_dir(slug) / "source.json"), _sig(lib.source_dir(slug) / "looked.jsonl"))     # answers (R123.2) take lines off


def coverage(slug: str, page: int) -> dict:
    """`dig-a coverage` for one page, as data. It is not run where it would have to OCR the page first (slow): the
    page then says so. Kept against what it rests on (`_cov_sig`), so the attention list and the page view share one run."""
    s = lib.source(slug)
    slug = s["slug"]
    sig = _cov_sig(slug, page)
    hit = _COV.get((slug, page))
    if hit and hit[0] == sig:
        return json.loads(hit[1])
    out = _coverage(slug, page)
    _COV[(slug, page)] = (sig, json.dumps(out))
    return out


def _coverage(slug: str, page: int) -> dict:
    """The page's coverage by place (coverage.py) in the viewer's shape: `unheld` the lines hand-in refuses (no part holds them where
    they are printed), `misplaced` and `text_only` the weaker statements, for information."""
    from . import coverage as C
    r = C.page(slug, page)          # never OCRs here: a page with no words says so
    if not r["available"]:
        return r
    pct = round(100 * r["held_words"] / r["words"]) if r["words"] else None
    keep = lambda u: {k: u.get(k) for k in ("y", "box", "text", "how", "by", "with", "key", "untold", "untold_by") if u.get(k) is not None}
    return {"slug": r["slug"], "page": page, "left_out": r["left_out"], "available": True,
            "summary": f"{r['held_words']} of {r['words']} printed words are held where they are printed", "found": r["held_words"],
            "words": r["words"], "percent": pct, "unheld": [keep(u) for u in C.asking(slug, r)],
            "answered": [{**keep(u), "answer_by": a.get("by"), "because": a.get("because")} for u, a in C.answered(slug, r)[1]
                         if not a.get("untold")],
            "set_aside": r["set_aside"], "unsure": r["unsure"],
            "misplaced": [keep(u) for u in r["unheld"] if u["how"] == "misplaced"], "text_only": [keep(u) for u in r["text_only"]],
            "note": (f"{', '.join(x.rsplit('/', 1)[-1] for x in r['not_counted'])} not counted: a copy of the rough layer or a working read"
                     if r["not_counted"] else None)}


# ---- one element ----------------------------------------------------------------------------

def _use_fits(el, st: dict, r, c, use):
    """The value a misprint says should stand, if it can stand there: where the figure is in a sum of the table, only a value with
    which that sum closes (a 'use' that is the total, not the figure, as old records hold: tabgencom pdf 311 'use 4.431' for 360)."""
    if use is None or not (r and c) or st["kind"] != "table":
        return use
    from . import checks, refresh
    dec, tol = numfmt.of(el.ref.slug, el.ref), lib.source(el.ref.slug).get("sum_tolerance")
    try:
        sm = refresh.cell_sums(el, st, dec, tol).get((r, c))
    except Exception:          # noqa: BLE001  (no sum read: nothing to hold it against)
        return use
    if not sm:
        return use
    val = lambda x, y: checks.number(str(use) if (x, y) == (r, c) else (st["rows"].get(x) or {}).get(y), dec)
    t, ms = val(*sm["total"]), [val(*m) for m in sm["members"]]
    if t is None or any(v is None for v in ms):
        return use
    return use if abs(t - sum(ms)) <= 1e-6 + (tol or 0) else None


def _k(row, col) -> str:
    return f"{row}|{col or ''}"


def _fact_now(el, st: dict, fact: dict, row, col) -> dict:
    """R114: a recorded fact as the viewer draws it: each relation checked again against the cells as they are now (`holds_now`)."""
    from . import facts
    try:
        return facts.recheck(el, st, fact, row, col)
    except Exception:          # noqa: BLE001 (a fact recorded by an older dig-a: shown as recorded)
        return fact


def _brief_event(e: dict) -> dict:
    keep = ("row", "col", "before", "after", "reason", "seen", "outcome", "note", "text", "reading", "reader", "model", "issue", "fact",
            "decision", "use", "found_by", "id", "why", "evidence", "source", "replaces", "key", "old", "new", "verdict", "withdraws", "role", "cols", "anchor", "align", "clear", "cell", "cells", "op",
            "wide", "box", "figures", "traced", "near", "wider", "differs", "no_token", "ocr_noise", "share", "agent", "text_traced", "engines")
    return {"n": e["n"], "event": e["event"], "at": e["at"][:16].replace("T", " "), "by": e["by"],
            **{k: e[k] for k in keep if e.get(k) not in (None, "")}}


_FN_EL = re.compile(r"^(foot|fn|notes?\b)", re.I)
# A note's leading mark: '(1) …', '1) …', 'a) …', '1. …', '* …'. Not a decimal figure ('15.9 Jamaica': a factor in a list of notes)
# R103: a run of one symbol is a key of its own ('**) Données dont…' is the note **, not *)
_FN_LEAD = re.compile(r"^\s*\(?\s*(\d{1,2}|\*+|†+|‡+|§+|[a-z])\s*\)\s*\S|^\s*(\d{1,2}|\*+|†+|‡+|§+)(?:\.(?!\d)|\s)\s*\S")
_FN_SPLIT = re.compile(r"\s+(?=\(\d{1,2}\)\s)")


def _mark_tokens(s: str) -> list[str]:
    """Every mark a key prints, in order: '(1)' -> ['1'], '10,13)' -> ['10', '13'], '3) *' -> ['3', '*'], '12) 13)' -> ['12', '13']
    (marks.tokens: one parser for every place a key is read)."""
    from .marks import tokens
    return tokens(s)


_SUP = str.maketrans("¹²³⁴⁵⁶⁷⁸⁹", "123456789")

# A key in a label, not at its end: '<word> N)' or '<word> N,M)', then only marks, punctuation, closing brackets and remarks in brackets
_LBL_KEY = re.compile(r"(?<=\S)\s+(\d{1,2}(?:\s*,\s*\d{1,2})*\))")
_LBL_MORE = re.compile(r"[\s.,;:]+(\d{1,2}(?:\s*,\s*\d{1,2})*\)|[*†‡§]+\)?|[a-z]\))")      # '2) *', '5) a)', '5) . . . b)', '5) §)'
_LBL_TAIL = re.compile(r"(?:\s*\([^()]*\)|[\s.,;:)\]…·])*")                                   # '3).', '6))', '5) (concluded)', '2) .'


def label_key(v: str) -> list[str]:
    """The marks of a key printed in a label after a word, wherever it stands: 'AUTRICHE 2) *' -> ['2', '*'], 'Belgique 2) .' -> ['2'],
    'Kenya 6))' -> ['6'], 'AGAVES 5) (concluded)' -> ['5'], 'Angola 5). . . . a)' -> ['5', 'a']. Not a key in the middle of running
    words ('Zone 2) north', 'Indochine 2): Annam') nor a number with no word before it ('(1950 2)'); a symbol glued to the key's
    bracket ('Hawaii 1)*') is left to the other forms, as before. marks.tokens reads the marks."""
    from .marks import tokens
    for m in _LBL_KEY.finditer(v):
        before = v[:m.start()].split()
        if not before or not re.search(r"[A-Za-zÀ-ɏ]", before[-1]):
            continue
        key, at = [m.group(1)], m.end()
        while (n := _LBL_MORE.match(v, at)):
            key.append(n.group(1))
            at = n.end()
        if _LBL_TAIL.fullmatch(v[at:]):
            return [t for k in key for t in tokens(k)]
    return []


def footnote_links(el: Element, st: dict, keys: dict, recs: list | None = None) -> dict:
    """R36: every footnote mark in the table (a key dig-a set aside, '(1)' alone in a heading's cell, '6) 5.4' before a figure,
    'Kenya 13)' after a label, 'AUTRICHE 2) *' or 'AGAVES 5) (concluded)'
    inside one: label_key) with the footnote it points to: {"row|col": [{mark, text, ref, page, row, box, via} or {mark, missing,
    why?, none?…}]}, wherever it is printed (cite.resolve_mark: where the table's notes are recorded to be, its item's notes, this page,
    the next, the one before). A '(11)' among the figures of a data line is a figure in brackets, not a mark, unless a key was set aside there."""
    if st["kind"] != "table":
        return {}
    from . import structure
    try:
        roles = {r["id"]: r["role"] for r in structure.faithful(st)["rows"]}
    except Exception:
        roles = {}
    labels = role(el.ref.element or "", st["kind"]) == "table"     # a page's head held as a table is not a table's label
    from . import cite, printrefs
    from .marks import printed
    recs = printrefs.recorded(el) if recs is None else recs
    nk = None                       # R103: the keys the table's notes print, asked once a cell holds text
    own = not cite.FN_EL.match(el.ref.element or "")         # the notes themselves: their keys are their own, not marks
    found: dict[tuple, list[str]] = {}
    for (rid, cid), k in keys.items():
        ms = found.setdefault((rid, cid), [])
        ms.extend(t for t in _mark_tokens(k) if t not in ms)        # '† †': two marks printed, one note: linked once
    for rid, cells in st["rows"].items():
        for cid, v in cells.items():
            v = (v or "").strip()
            if not v:
                continue
            ms = []
            m = re.fullmatch(r"\(\s*(\d{1,2}|[*†‡§])\s*\)", v)
            if m and roles.get(rid, "data") not in ("data", "total", "subtotal"):
                ms = [m.group(1)]
            elif (m := re.match(r"(\d{1,2}(?:\s*,\s*\d{1,2})*)\)\s+\S", v)):
                ms = _mark_tokens(m.group(1))
            elif re.search(r"[A-Za-zÀ-ɏ]{2}", v) and (m := re.search(r"\s(\d{1,2}(?:\s*,\s*\d{1,2})*)\)$", v)):
                ms = _mark_tokens(m.group(1))
            elif labels and re.search(r"[A-Za-zÀ-ɏ]{2}", v) and (ms := label_key(v)):
                pass                     # 'AUTRICHE 2) *', 'Bulgarie 2).', 'Kenya 6))', 'AGAVES 5) (concluded)': a key after a word
            elif (m := re.match(r"^([*†‡§]|[¹²³⁴⁵⁶⁷⁸⁹]+)\s*\(?-?\d", v)) or (m := re.search(r"\d\)?\s*([*†‡§]|[¹²³⁴⁵⁶⁷⁸⁹]+)$", v)):
                # a mark written with the figure, before or after it ('*18.2', '12.4†', '²(22.1)'): the same mark as one set aside
                ms = [m.group(1).translate(_SUP)]
            if own and roles.get(rid) not in ("note", "units") and re.search(r"[^\d\s.,]", v):
                # R103: a mark in any form the table's notes use as keys ('Canada a)', 'États-Unis ** a)', a label that is
                # only 'b)', 'Totaux §)'); in a page's head held as a table, as in running text ('SUPERFICIE *), PRODUCTION')
                nk = cite.note_keys(el, st, recs) if nk is None else nk
                ms = ms + [t for t in printed(v, nk, "label" if labels else "text") if t not in ms]
            if ms:
                found.setdefault((rid, cid), []).extend(t for t in ms if t not in found.get((rid, cid), []))
    if not found:
        return {}
    return {_k(rid, cid): [cite._link(cite.resolve_mark(el, t, rid, cid, st=st, recs=recs)) for t in ms] for (rid, cid), ms in found.items()}


def regions(boxes: list[list[float]], gap: float | None = None) -> list[list[float]]:
    """Boxes grouped into the separate places they are printed. Two boxes are in one place when they share a column (overlap across)
    or a line (overlap down): a headword beside its line, lines and diagrams one under the other. Pieces that share neither (the end
    of an entry at the top of the next column) are separate places. Each place is the hull of its boxes, left column first."""
    groups: list[list[list[float]]] = []
    for b in boxes:
        def joins(b, o):
            over_x, over_y = min(b[2], o[2]) > max(b[0], o[0]), min(b[3], o[3]) > max(b[1], o[1])
            if gap is None:
                return over_x or over_y
            # `gap`: only near each other (an item's parts fill the space between them; the running head and the page number do not)
            return over_x and max(b[1], o[1]) - min(b[3], o[3]) < gap or over_y and max(b[0], o[0]) - min(b[2], o[2]) < gap
        near = [g for g in groups if any(joins(b, o) for o in g)]
        merged = [b] + [o for g in near for o in g]
        groups = [g for g in groups if g not in near] + [merged]
    hulls = [[min(o[0] for o in g), min(o[1] for o in g), max(o[2] for o in g), max(o[3] for o in g)] for g in groups]
    merged = True
    while merged:                  # places that overlap are one place (a box inside a group's area that touches none of its members)
        merged = False
        for i in range(len(hulls)):
            for j in range(i + 1, len(hulls)):
                a, b = hulls[i], hulls[j]
                if min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1]):
                    hulls[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del hulls[j]
                    merged = True
                    break
            if merged:
                break
    return sorted(hulls, key=lambda h: (h[0], h[1]))


def _placed_cols(el: Element, st: dict) -> list:
    if st.get("kind") != "table" or not pin.sidecar_path(el).exists():
        return []
    try:
        side = pin.load(el, st)
    except (lib.DigaError, OSError, ValueError, KeyError):
        return []
    placed = {c["col"] for c in side.get("cells") or [] if c.get("box") and c.get("how") in ("token", "crop", "agent", "ink", "reading")}
    return [c["id"] for c in st["columns"] if c["id"] in placed]


def element_view(ref_text: str, reading: str | None = None, upto: int | None = None) -> dict:
    ref = lib.Ref.parse(ref_text).need("page", "element")
    el = Element(ref).must_exist()
    evs = el.events()
    if upto is not None:            # as it stood after event n (the timeline)
        full = evs
        evs = [e for e in full if e["n"] <= upto]
        if not any(e["event"] == "adopt" for e in evs):     # before anything was taken as the table: show the first table
            first = next((e["n"] for e in full if e["event"] == "adopt"), None)
            evs = [e for e in full if first is not None and e["n"] <= first] or full
    st = el.state(events=evs)
    cols = st["columns"]
    keys = el.keys(st)
    info = summarize(el) or {}
    box, box_how = info.get("box"), info.get("box_how")
    base = el.reading(st["base"])
    retired = el.retired_readings()
    readings = []
    looked = set(st.get("key_edits") or {})
    comps: dict = {}
    for e in evs:
        if e["event"] == "reading" and e["reading"] not in {r["id"] for r in readings}:
            rd = el.reading(e["reading"])
            readings.append({"id": rd["id"], "reader": rd["method"].get("reader"), "model": rd["method"].get("model"),
                             "made": rd["made"][:16].replace("T", " "), "by": rd["by"], "rows": len(rd["rows"]),
                             "cols": len(rd["columns"]), "is_base": rd["id"] == st["base"], "retired": retired.get(rd["id"]),
                             "box": rd.get("box"), "how": rd["method"].get("how"), "distance": _distance(st, rd, numfmt.of(el.ref.slug, el.ref), keys, looked,
                                                                              comps if rd["id"] != st["base"] and rd["id"] not in retired else None)})
    first_id = reading or first_reading_id(el, evs, st)
    first = None
    if first_id and (reading or first_id != st["base"]):     # asked for by name, the base too: its fixes since adoption
        rd = el.reading(first_id)
        c = _compare(st, rd, numfmt.of(el.ref.slug, el.ref), keys, looked)
        first = {"id": rd["id"], "reader": rd["method"].get("reader"), "model": rd["method"].get("model"), "made": rd["made"][:16].replace("T", " "),
                 "columns": rd["columns"], "rows": rd["rows"], "box": rd.get("box"), **c,
                 "diffs": [{**d, "first_row": c["rowmap"].get(d["row"]), "first_col": c["colmap"].get(d["col"])} for d in c["diffs"]]}
    now_restored = with_restored(st, el)["restored"]
    # cell marks
    held, corrected, doubts, settled, misprints, notes, suggestions = [], {}, {}, {}, {}, {}, {}
    rownotes, rowdoubts, elemdoubts = {}, {}, []
    for rid, cells in st["rows"].items():
        for cid, v in cells.items():
            if HELD.search(v or "") and (rid, cid) not in now_restored:
                held.append(_k(rid, cid))
    for (rid, cid), v in st["corrected"].items():
        cs = [_brief_event(e) for e in evs if e["event"] == "correct" and e["row"] == rid and e["col"] == cid]
        corrected[_k(rid, cid)] = cs
    # how each doubt was settled, in the settler's words (the last resolve event's note and what was seen), and the coded reason's text
    settle_ev, reason_txt = {}, {}
    from . import cite
    ccache: dict = {}
    for e in evs:
        if e["event"] in SETTLE and e.get("issue"):
            settle_ev[e["issue"]] = e
        elif e["event"] == "reasons" and e.get("issue") and e.get("text"):
            reason_txt[e["issue"]] = (e["text"], e.get("at"), e.get("by"))
    wbox_v: dict = {}
    for i in st["issues"].values():
        item = {k: i.get(k) for k in ("id", "reason", "found_by", "by", "decision", "use", "outcome", "value", "at")}
        se = settle_ev.get(i["id"])
        if se and not i["open"]:
            item["settled_by"], item["settled_at"] = se.get("by"), se.get("at")
            item["settled_note"] = (se.get("note") or "")[:4000] or None      # in full: a note on a misprint carries its arithmetic (it was cut at 600, mid-word)
            item["settled_seen"] = (se.get("seen") or "")[:200] or None
        if reason_txt.get(i["id"]):
            t, at, by = reason_txt[i["id"]]
            item["reason_text"], item["reason_at"], item["reason_by"] = t[:4000], at, by
        item.update(reasons.view(i))         # R45: check, why, evidence codes and their chips; the text is the tooltip
        item["cites"] = cite.view(i.get("cites"), ccache)        # R52: what the explanation rests on, with its text and box
        if len(i.get("settlements") or []) > 1 or i.get("resettled"):     # R52: settled again: every settlement, oldest first
            item["settlements"] = [{**{k: v for k, v in x.items() if k != "cites"}, "cites": cite.view(x.get("cites"), ccache)}
                                   for x in i.get("settlements") or []]
            item["resettled"] = True
        item["open"] = i["open"]
        item["detail"] = i.get("detail")
        if i["open"]:
            item.update(_low_of(i), **_weighed(el, st, wbox_v, i))         # R123.4 a reviewer not sure; R123.5 how much it matters
        if i.get("fact"):           # R114: what the agent recorded, as fields (facts.py); each relation checked again against the cells now
            item["fact"] = _fact_now(el, st, i["fact"], i.get("row"), i.get("col"))
        if i["open"]:
            if i.get("row") and i.get("col"):
                named = _named_values((st["rows"].get(i["row"]) or {}).get(i["col"]), [i.get("decision"), i.get("reason")], numfmt.of(el.ref.slug, el.ref))
                if named:
                    item["named"] = named
                doubts.setdefault(_k(i["row"], i["col"]), []).append(item)
            elif i.get("row"):
                rowdoubts.setdefault(i["row"], []).append(item)
            else:
                elemdoubts.append(item)
        else:
            settled.setdefault(_k(i.get("row"), i.get("col")), []).append(item)
            if i.get("outcome") == "misprint kept":
                misprints[_k(i.get("row"), i.get("col"))] = item
    for n in st["notes"]:
        item = {"n": n["n"], "text": n["text"], "by": n["by"], "cites": cite.view(n.get("cites"), ccache)}
        if n.get("col"):
            notes.setdefault(_k(n["row"], n["col"]), []).append(item)
        else:
            rownotes.setdefault(n["row"], []).append(item)
    for (rid, cid), sg in st["suggestions"].items():
        suggestions[_k(rid, cid)] = {**sg, **reasons.view(st["issues"].get(sg.get("issue")))}
        if sg.get("fact"):
            suggestions[_k(rid, cid)]["fact"] = _fact_now(el, st, sg["fact"], rid, cid)
    # R92: a cell other print settles holds its value; what the print shows there and what the value rests on go with it
    shown = with_restored(st, el)
    restored = {_k(r, c): {"printed": shown["printed"][(r, c)], "use": x["use"], "issue": x["issue"], "rests": [settles.say(s) for s in x["settles"]],
                           **({"person": _person_of(x["settles"])} if is_person(x["settles"]) else {})}      # R122: a reviewer read it
                for (r, c), x in shown["restored"].items()}
    rows = [{"id": rid, "label": label_of(cols, cells, numfmt.of(el.ref.slug, el.ref)), "cells": cells, **_row_marked(st, rid)} for rid, cells in shown["rows"].items()]
    # the sum each doubted, settled or misprinted figure takes part in (closing or not): its card shows it in the sum tab, as a check's
    # own sum doubt does, whoever raised the doubt
    asked = set(doubts) | set(settled) | set(misprints)
    sums: dict = {}
    if asked and st["kind"] == "table":
        from . import refresh
        try:
            cs = refresh.cell_sums(el, st, numfmt.of(el.ref.slug, el.ref), lib.source(el.ref.slug).get("sum_tolerance"))
        except Exception:          # noqa: BLE001  (a table the sums cannot read shows no sum)
            cs = {}
        sums = {k: cs[tuple(k.split("|", 1))] for k in asked if tuple(k.split("|", 1)) in cs}
    return {"ref": str(el.ref), "slug": el.ref.slug, "page": el.ref.page, "element": el.ref.element,
            "role": role(el.ref.element, st["kind"]), "kind": st["kind"], "version": st["version"],
            "base": {"id": base["id"], "reader": base["method"].get("reader"), "model": base["method"].get("model"),
                     "how": base["method"].get("how"), "by": base["by"], "made": base["made"][:16].replace("T", " "),
                     "hint": (base["method"].get("hint") or "")[:600]},
            "pictures": _pictures(el, st),
            "columns": cols, "rows": rows, "box": box, "box_how": box_how, "box_kind": info.get("box_kind"), "parent": info.get("parent"),
            "column_box": info.get("column_box"), "title": info.get("title"), "name": st.get("name"), "name_src": st.get("name_src"),
            "readings": readings, "first": first, "first_id": first_id,
            "held": held, "restored": restored, "repeats": {_k(r, c): x for (r, c), x in repeats.of(el, st).items()}, "corrected": corrected, "doubts": doubts, "rowdoubts": rowdoubts, "elemdoubts": elemdoubts,
            "settled": settled, "misprints": misprints, "sums": sums, "notes": notes, "rownotes": rownotes, "suggestions": suggestions,
            "keys": {_k(r, c): k for (r, c), k in keys.items()}, "key_side": _key_side(st, keys, el),
            "placed_cols": _placed_cols(el, st),
            "printed": printed_cells(st, keys, looked, comps, numfmt.of(el.ref.slug, el.ref)) if st["kind"] == "table" else {},
            "history": [_brief_event(e) for e in evs if not e.get("auto")][-400:], "retired": st.get("retired") or None,
            # how the book prints its figures, when it declares it (R80): the viewer reads a cell as a number the same way
            **({"numbers": {"decimal": _nf.decimal, "thousands": list(_nf.thousands), "parts": [list(p) for p in _nf.parts]}}
               if (_nf := numfmt.of(el.ref.slug, el.ref)) != numfmt.DEFAULT else {}),
            "structure": structure_view(st), **_text_view(el, st), **_marks_view(el, st, keys), **_answers_view(el), **_limits_view(el, st), **_legend_view(el, st)}


def _legend_view(el: Element, st: dict) -> dict:
    try:
        from . import legend as G
        ents = G.entries(el.ref.slug)
        if not ents or st.get("kind") != "table":
            return {}
        force = G.in_force(el, ents)
        ms = G.meanings(el, st, ents)
        un = G.unexplained(el, st, ents)
        unc = G.uncarried(el, st, ents)
    except Exception:          # noqa: BLE001
        return {}
    from . import shown
    return {"legend": [e.view() for e in force.values()],
            "meanings": {_k(r, c): [m.view() for m in xs] for (r, c), xs in ms.items()},
            "marks_unexplained": [{**u, "cells": [x.replace("/", "|") for x in u["cells"]]} for u in un],
            "marks_uncarried": unc,
            "legend_stale": [e.id for e in force.values() if e.shown() and shown.stale_here(e, el, st)],
            "legend_unshown": [{"entry": e.id, "mark": e.mark.say(), "why": e.why_not} for e in ents if e.shown() and not e.holds],
            **({"type_readings": len(G.type_readings(el)),
                "type_doubted": {_k(p["row"], p["col"]): {"stored": p["stored"], "readings": p["readings"]} for p in G.type_parts(el, st, ents)}}
               if G.type_entries(el, ents) else {})}


def _limits_view(el: Element, st: dict) -> dict:
    """R129.5: `limits` {"row|col": {id, why, what, seen, pages}} for the cells under a stated limit of the source, and `limit_list`
    the limits on this page (the viewer says them on the cell's card and over the table)."""
    try:
        from . import limits as _LM
        under = _LM.cells_of(el, st)
    except Exception:          # noqa: BLE001  (an unreadable limits file never breaks the element view)
        return {}
    if not under:
        return {}
    ls = {l["id"]: {"id": l["id"], "why": l["why"], "what": l["what"], "seen": l["seen"], "column": l.get("col"),
                    "pages": _LM.say_pages(l["pages"])} for l in under.values()}
    return {"limits": {_k(r, c): ls[l["id"]] for (r, c), l in under.items()}, "limit_list": list(ls.values())}


def _pictures(el: Element, st: dict) -> dict:
    """The pictures printed in cells (▣), each with its box: {row: {col: [box…]}} for those inside a text, and the cells that are one
    picture ({row: {col: [box]}}, from the cell's own box), so the viewer shows the picture where the text has ▣."""
    from . import pictures as PX
    out: dict = {}
    for key, rs in PX.index(el, st).items():          # R62: each with its id, what it shows, what it corresponds to
        if key[0] == "lost" or not rs or None in rs:
            continue
        out.setdefault(key[0], {})[key[1]] = [{"id": r["id"], "box": r["box"], "shows": r.get("shows"), "corresponds": r.get("corresponds")}
                                              for r in rs]
    hand = pin.agent_boxes(el, st)
    for r, cells in st["rows"].items():
        for c, v in cells.items():
            if str(v or "").strip() == pin.PICTURE and (r, c) in hand and c not in out.get(r, {}):
                out.setdefault(r, {})[c] = [{"id": None, "box": hand[(r, c)]["box"]}]
    return out


def _text_view(el: Element, st: dict) -> dict:
    """R56: where each row and printed line is on the scan (`lines`, `blocks`, `lines_info`: lines.py), the rows' roles, displayed
    equations, references and a figure's description (`text`: blocks.py), and the row boxes given by the reading or by hand."""
    from . import blocks as B
    from . import lines as L
    hand = {r: e["box"] for (r, c), e in pin.agent_boxes(el, st).items()}
    out = {"row_boxes": {**st["boxes"], **hand}, "contents": None, "paras": [], "lines": {}, "blocks": {}, "lines_info": None, "in_table": {}}
    try:                              # lines of this text that are printed inside a table of the page (its head typed again): not shown twice
        from . import items as I
        out["in_table"] = I.repeats_table(el, st)
    except Exception:          # noqa: BLE001
        pass
    if not st.get("base"):
        return {**out, "text": None}
    try:
        placed = L.view(el, st)
    except Exception as e:          # noqa: BLE001  (placing never breaks the element view)
        placed = {"lines": {}, "blocks": {}, "lines_info": {"why": f"placing failed: {e}"}}
    out.update(placed)
    try:                              # R72: the text as its blocks (paragraphs, headings …), each made of rows
        from . import paras
        out["paras"] = paras.blocks(el, st, placed)
    except Exception:          # noqa: BLE001
        out["paras"] = []
    try:
        from . import contents as C
        if C.is_contents(el, st):          # R71: a contents page's lines, hierarchy and links
            out["contents"] = C.view(el, st)
    except Exception as e:          # noqa: BLE001
        out["contents"] = {"structured": False, "entries": [], "tree": [], "problems": [], "why": f"failed: {e}"}
    try:
        out["text"] = B.text_view(el, st, placed)
    except Exception as e:          # noqa: BLE001
        out["text"] = {"blocks": False, "roles": {}, "groups": [], "equations": [], "references": [], "figure": None, "why": f"failed: {e}"}
    return out


def _answers_view(el: Element) -> dict:
    """R55 (docs/queries.md): answers about this element and the coverage notes on its rows, for chips.
    answers: [{id, question, summary, at, by, stale, stale_why, records, rows, cells, versions}] (summary is plain text, no markup);
    coverage: {"row|col" or "row|": [{id, status, includes, excludes, frontiers, from, to, says, source: {ref, row, mark, page}, text}]}."""
    out = {"answers": [], "coverage": {}}
    try:
        from . import ask, covnotes
        out["answers"] = ask.about(str(el.ref))
        for c in covnotes.applying(el.ref.slug, str(el.ref)):
            item = {k: c.get(k) for k in ("id", "status", "includes", "excludes", "frontiers", "from", "to", "says")}
            item["source"] = {k: c["source"].get(k) for k in ("ref", "row", "mark", "page")}
            item["text"] = covnotes.words(c)
            for x in c.get("applies_to") or []:
                if x["ref"] == str(el.ref):
                    out["coverage"].setdefault(_k(x.get("row"), x.get("col")), []).append(item)
    except Exception:          # noqa: BLE001  (an unreadable answer or note never breaks the element view)
        pass
    return out


def _row_marked(st: dict, rid: str) -> dict:
    """R53: a row's printed formatting for the viewer: {"marked": {col: marked text}} where the print is formatted (docs/markup.md)."""
    got = {c: m for (r, c), m in (st.get("marked") or {}).items() if r == rid}
    return {"marked": got} if got else {}


def _marks_view(el: Element, st: dict, keys: dict) -> dict:
    """R36: `footnotes` {"row|col": [{mark, text, ref, page, row, box, via}]} for the marks in cells (box: the footnote line on the scan,
    in /api/cells coordinates; page: where it is printed), and `header_footnotes` [{cols, levels, text, marks: [link]}] for marks printed
    in header cells ('Tot. (1)'); a mark leading nowhere is {mark, missing, why?} or, recorded to have no note, {mark, missing, none,
    because, looked, why}. `xrefs` {"row|col" | "row|" | "": [{kind, text, status, target, why, n}]}: references recorded by hand (R69)."""
    from . import cite
    try:
        tm = cite.table_marks(el, st, keys)
    except Exception:          # noqa: BLE001  (a page whose footnotes cannot be read still shows its table)
        return {"footnotes": footnote_links(el, st, keys), "header_footnotes": []}
    try:          # a mark printed in running text (a title's '(1)') leads to its note like a mark in a cell
        for k_, v_ in cite.marks_in_text(el, st).items():
            have_ = {x.get("mark") for x in tm["cells"].get(k_, [])}
            tm["cells"].setdefault(k_, []).extend(x for x in v_ if x.get("mark") not in have_)
    except Exception:          # noqa: BLE001
        pass
    from . import printrefs
    try:          # R69: references an agent recorded by hand ("see Table 12", "(continued)"), by cell or line, with their target
        xr = {}
        for r in printrefs.recorded(el):
            if r["kind"] == "note" and (r.get("mark") or not r.get("text")):
                continue          # where the table's marks lead: shown on the marks
            xr.setdefault(_k(r["row"], r["col"]) if r.get("row") else "", []).append(
                {"kind": r["kind"], "text": r.get("text"), "status": printrefs.status_of(r["target"]),
                 "target": printrefs.target_view(r["target"]), "why": r.get("why"), "n": r["n"]})
    except Exception:          # noqa: BLE001
        xr = {}
    return {"footnotes": tm["cells"], "header_footnotes": tm["header"], "xrefs": xr}


def structure_view(st: dict) -> dict:
    """The faithful layer for the viewer (docs/faithful.md): the printed header as cells and as a tree, every row's role
    (recorded or inferred), and the spans. `recorded` is false when nothing is recorded (all roles are then inferred)."""
    from . import structure
    if st["kind"] != "table":
        return {"recorded": False, "header": [], "header_depth": 0, "header_tree": [], "leaf_heads": {}, "roles": {}, "spans": [], "lines": {}}
    f = structure.faithful(st)
    held: dict = {}
    for (r, c), h in structure.held_for(st, f.get("holds") or []).items():
        held.setdefault(r, {})[c] = h["row"]
    return {"recorded": structure.has_structure(st), "header": f["header"], "header_depth": structure.header_depth(f["header"]),
            "header_problems": structure.check_header(f["header"], st["columns"]),
            "header_tree": f["header_tree"], "leaf_heads": f["leaf_heads"],
            "roles": {r["id"]: {"role": r["role"], "wide": r["wide"], "recorded": r["recorded"], **({"of": r["of"]} if r.get("of") else {})}
                      for r in f["rows"]},
            "lines": {r["id"]: {**({"indent": r["indent"]["level"], "indent_how": r["indent"]["how"]} if r.get("indent") else {}),
                                **({"under": r["under"]["row"], "under_how": r["under"]["how"]} if r.get("under") else {}),
                                **({"gathered": r["gathered"]} if r.get("gathered") else {}),
                                **({"wrap": r["wrap"]} if r.get("wrap") else {}),
                                **({"held": held[r["id"]]} if r["id"] in held else {})}
                      for r in f["rows"] if r.get("indent") or r.get("under") or r.get("gathered") or r.get("wrap") or r["id"] in held},
            "spans": f["spans"], "gathers": f.get("gathers") or [],
            # a figure printed once for several lines, kept in the cell it is stored in: which lines it is for (lines[].held:
            # {COL: the stored row} on each of them; the stored cell is no figure of its own line)
            "holds": [{k: h[k] for k in ("row", "col", "value", "rows", "of", "terms") if h.get(k) is not None} for h in f.get("holds") or []],
            "levels": (lv := structure.cell_levels(st, f.get("gathers") or [])), "depth": structure.column_depth(f.get("gathers") or [], lv),
            "braces": [{"rows": g["rows"], "col": p["col"], "label": p["text"], "margin": True} for g in f.get("gathers") or []
                       for p in g["points"] if p["kind"] == "label" and p.get("place") == "margin"]}


OCR_OFF = ("near", "differs", "wider")       # pin statuses where the page's OCR read something other than the settled value (R41)
# R49: `ocr_noise` (a word that cannot be the printed figure, pin.noise_why) is not among them: no mark, no count, no value offered


def _checked(el: Element, st: dict, evs: list | None = None) -> dict:
    """Cells checked against the print: a doubt settled as printed, not an error or misprint kept, or a value typed with what is
    seen. Pin's disagreement with the OCR stays as information there; the viewer draws such a cell as checked, not as a problem (c008)."""
    evs = evs if evs is not None else el.events()
    seen = {e["issue"]: e.get("seen") or e.get("note") or "" for e in evs if e["event"] in SETTLE}
    solver = {e["issue"]: (e.get("by"), e.get("at")) for e in evs if e["event"] in SETTLE}
    checked = {}
    for e in evs:
        if e["event"] == "correct" and e.get("seen") and e.get("row") and e.get("col"):
            checked[_k(e["row"], e["col"])] = {"by": e.get("by"), "at": e.get("at"), "how": "typed from the print", "seen": str(e["seen"])[:160]}
        elif (e["event"] == "checked" and e.get("seen") and e.get("row") and e.get("col")     # c010: checked with no doubt open (confirm)
              and (st["rows"].get(e["row"]) or {}).get(e["col"]) == e.get("value")):         # while the cell holds the value checked
            checked[_k(e["row"], e["col"])] = {"by": e.get("by"), "at": e.get("at"), "how": e.get("outcome") or "as printed", "seen": str(e["seen"])[:160],
                                               **({"fact": e["fact"]} if e.get("fact") else {})}
    for i in st["issues"].values():
        if not i["open"] and i.get("row") and i.get("col") and i.get("outcome") in ("as printed", "not an error", "misprint kept"):
            by, at = solver.get(i["id"], (None, None))
            checked[_k(i["row"], i["col"])] = {"by": by or i.get("by"), "at": at, "how": i["outcome"], "seen": seen.get(i["id"], "")[:160],
                                               **({"fact": i["fact"]} if i.get("fact") else {})}
    return checked


def ocr_disagree(el: Element, st: dict, evs: list | None = None) -> dict | None:
    """How many settled cells the page's OCR reads otherwise (R41): `open` not yet checked against the print, `checked` checked.
    None when the element was never pinned or its pin is stale."""
    side = lib.read_json(pin.sidecar_path(el))
    if not side or side.get("version") != st["version"]:
        return None
    pin.renoise(side, st)            # a pin made before the noise rule (R49): its noise is not counted as a disagreement
    off = [_k(c["row"], c["col"]) for c in side["cells"] if c.get("status") in OCR_OFF]
    chk = _checked(el, st, evs)
    n = sum(1 for k in off if k in chk)
    return {"open": len(off) - n, "checked": n, "outdated": side.get("code", 1) < pin.PIN_CODE}


def _word_at(toks: list, box: list) -> dict | None:
    """The engine's word that sits on a cell's box (most overlap, at least half the box's height shared)."""
    best, score = None, 0.0
    for t in toks:
        ox = min(t[3], box[2]) - max(t[1], box[0])
        oy = min(t[4], box[3]) - max(t[2], box[1])
        if ox <= 0 or oy < 0.5 * min(t[4] - t[2], box[3] - box[1]):
            continue
        if ox * oy > score:
            best, score = t, ox * oy
    return {"text": best[0], "conf": best[5] if len(best) > 5 else None} if best else None


READER_SAYS = {
    "vlm": "the vision model",
    "diga-suite": "dig-a suite",
    "diga-suite:4bit": "dig-a suite",
    "diga-vlm": "dig-a VLM",
    "diga-vlm:4bit": "dig-a VLM",
    "import": "an agent, typed from the scan",
    "ocr": "OCR",
    "textlayer": "the PDF's text layer",
    "agent": "an agent, typed from the scan",
    "typed": "an agent, typed from the scan",
}


def _cell_stories(el: Element, st: dict, cells: list[dict], checked: dict) -> dict:
    """For each cell the OCR reads otherwise (R41): every reading's value for it (the vision model's, an agent's typed one, …), what
    each OCR engine read there on the page and in the close-up second look, and who settled the value and how."""
    if not cells:
        return {}
    evs = el.events()
    base = st["base"]
    adopt = {e["reading"]: e for e in evs if e["event"] == "adopt"}
    readings = []
    for e in evs:
        if e["event"] != "reading":
            continue
        try:
            rd = el.reading(e["reading"])
        except lib.DigaError:
            continue
        m = rd.get("method") or {}
        try:
            cmp = _compare(st, rd, numfmt.of(el.ref.slug, el.ref))
        except Exception:
            cmp = None
        readings.append((e["reading"], m, rd, cmp, e))
    got = words.load_words(el.ref.slug, el.ref.page) or {"engines": {}}
    out = {}
    for c in cells:
        key = _k(c["row"], c["col"])
        rs = []
        for rid, m, rd, cmp, e in readings:
            val, sl = None, None
            if cmp is not None:
                orow, ocol, sl = cmp["rowmap"].get(c["row"]), cmp["colmap"].get(c["col"]), _slid_at(cmp, c["row"], c["col"])
                if sl:              # a line it set a column over: what it read for this figure under the shift, marked so
                    ocol = sl["col"]
                if orow and ocol:
                    val = next((r["cells"].get(ocol) for r in rd["rows"] if r["id"] == orow), None)
            reader = m.get("reader") or rid.split("-")[0]
            rs.append({"id": rid, "reader": reader, "says": READER_SAYS.get(reader, reader), "model": m.get("model"), "by": rd.get("by") or e.get("by"),
                       "made": rd.get("made") or e.get("at"), "value": val, "base": rid == base, **({"slid": sl["shift"]} if sl else {}),
                       "adopted": (adopt.get(rid) or {}).get("reason") if rid == base else None})
        fixes = [e for e in evs if e["event"] == "correct" and e.get("row") == c["row"] and e.get("col") == c["col"]]
        if fixes:
            f = fixes[-1]
            settled = {"how": "corrected", "by": f.get("by"), "at": f.get("at"), "before": f.get("before"), "seen": f.get("seen"), "reason": f.get("reason")}
            if (f.get("evidence") or {}).get("basis") == "reconciled" and not f.get("seen"):
                settled.update(how="reconciled", families=f["evidence"].get("families") or [], relation=f["evidence"].get("relation"))
        else:
            b = next((r for r in rs if r["base"]), None)
            settled = {"how": "reading", "reader": b and b["reader"], "says": b and b["says"], "model": b and b["model"], "by": b and b["by"],
                       "at": b and b["made"], "reason": b and b["adopted"]} if b else {"how": "unknown"}
        ocr = {e: _word_at(r.get("tokens") or [], c["box"]) for e, r in got["engines"].items()}
        # R49: what an engine read that cannot be the printed figure is not offered as a value: it goes to *_noise with why
        d = pin.dg(pin.main_fig(st["rows"].get(c["row"], {}).get(c["col"]) or ""))
        ocr = {e: w for e, w in ocr.items() if w}
        onz = {e: pin.noise_why(d, w["text"], conf=w.get("conf")) for e, w in ocr.items()}
        crop = c.get("crop") or None
        cnz = {e: pin.crop_noise(d, v) for e, v in (crop or {}).items() if e != "dpi" and isinstance(v, str)}
        out[key] = {"readings": rs, "settled": settled, "checked": checked.get(key),
                    "ocr": {e: w for e, w in ocr.items() if not onz[e]},
                    "crop": {k: v for k, v in crop.items() if not cnz.get(k)} if crop else crop, "was": c.get("was"),
                    **({"ocr_noise": {e: {**ocr[e], "why": w} for e, w in onz.items() if w}} if any(onz.values()) else {}),
                    **({"crop_noise": {e: {"text": crop[e], "why": w} for e, w in cnz.items() if w}} if any(cnz.values()) else {})}
    return out


def cells_view(ref_text: str) -> dict:
    """The pinned boxes of an element's cells (dig-a pin) for the scan: by status, with the doubts at their cells and the printed
    lines no cell holds. `pinned` is false when never pinned, `stale` when the element changed since."""
    ref = lib.Ref.parse(ref_text).need("page", "element")
    el = Element(ref).must_exist()
    st = el.state()
    side = pin.load(el, st)
    hand0 = pin.agent_boxes(el, st)
    def _hand_cell(r: str, k: str, h: dict) -> dict:
        val_present = bool(str((st["rows"].get(r) or {}).get(k) or "").strip())
        return {
            "row": r,
            "col": k,
            "box": h["box"],
            "how": "agent",
            "status": "agent" if val_present else "blank",
            **({"poly": h["poly"]} if h.get("poly") else {}),
        }

    if side is None and hand0:      # boxes recorded from a file or by hand, never pinned: shown as they are (as `dig-a view --cells` does)
        side = {"stale": False, "version": st["version"], "engines": [], "skew": 0.0, "pitch": None, "counts": {}, "at": None,
                "cells": [_hand_cell(r, k, h) for (r, k), h in hand0.items()]}
    if side is None:
        return {"pinned": False, "cells": [], "unclaimed": []}
    if not side.get("stale"):       # a box given by hand for a cell the pin holds no entry for (a text column the pin did not place): drawn too
        have = {(c["row"], c["col"]) for c in side["cells"]}
        side["cells"] = list(side["cells"]) + [_hand_cell(r, k, h)
                                               for (r, k), h in hand0.items() if (r, k) not in have and r in st["rows"]]
    doubts = {}
    wbox: dict = {}
    for i in st["issues"].values():
        if i["open"] and i.get("row") and i.get("col"):
            doubts.setdefault(_k(i["row"], i["col"]), []).append({"id": i["id"], "found_by": i["found_by"], "reason": i["reason"][:4000],      # whole: the card shows it all (it was cut at 240)
                                                                   "decision": i.get("decision"), "use": i.get("use"), **reasons.view(i),
                                                                   **_low_of(i), **_weighed(el, st, wbox, i),          # R123.4, R123.5
                                                                   **({"settles": [settles.say(s) for s in i["settles"]],
                                                                       **({"person": _person_of(i["settles"])} if is_person(i["settles"]) else {})}
                                                                      if i.get("settles") and i.get("use") is not None
                                                                      and all(settles.holds(el, st, i["row"], i["col"], str(i["use"]), s) for s in i["settles"]) else {})})
    checked = _checked(el, st)
    story = _cell_stories(el, st, [c for c in side["cells"] if c["status"] in OCR_OFF], checked)
    # a text printed over several lines or in pieces: the box of each line (or piece), so the scan draws its shape, not one rectangle
    # (a paragraph that wraps round a figure keeps its notch; viewer.html renderCells draws `boxes` as one outline)
    pieces = {(r, k): h["parts"] for (r, k), h in pin.agent_boxes(el, st).items() if h.get("parts")}
    if st["kind"] == "text" or pin.text_like(el, st):
        try:
            from . import lines as L
            for rid, ls in (L.view(el, st).get("lines") or {}).items():
                bs = [l["box"] for l in ls if l.get("box")]
                col = next(iter(st["rows"].get(rid) or {}), None)
                if bs and col and (rid, col) not in pieces:
                    pieces[(rid, col)] = bs          # one line too: the line's box (carried to the marks the OCR left out) is the row's box
        except Exception:          # noqa: BLE001  (the shape is a nicety: one rectangle is drawn without it)
            pass
    def _box_of(c):
        """One box per row everywhere (scan, focus, band): a text row's lines when they are placed, else its pinned box."""
        ps = pieces.get((c["row"], c["col"]))
        return [min(b[0] for b in ps), min(b[1] for b in ps), max(b[2] for b in ps), max(b[3] for b in ps)] if ps else c["box"]
    from . import structure
    applies = {g["id"]: g["applies"] for g in structure.gathers(st)} if st["kind"] == "table" else {}
    def _cell_status(c):
        val = st["rows"].get(c["row"], {}).get(c["col"])
        if c["how"] in ("agent", "reading") and not str(val or "").strip():
            return "blank"
        return c["status"]

    def _cell_poly(c):
        p = c.get("poly") or (hand0.get((c["row"], c["col"])) or {}).get("poly")
        return p if isinstance(p, list) and len(p) >= 3 else None

    cells = [{"row": c["row"], "col": c["col"], "box": _box_of(c), "how": c["how"], "status": _cell_status(c), "token": c.get("token"), "conf": c.get("conf"),
              "ink": c.get("ink"), "engines": c.get("engines"), "value": st["rows"].get(c["row"], {}).get(c["col"]),
              **({"poly": _cell_poly(c)} if _cell_poly(c) else {}),
              **({"marked": st["marked"][(c["row"], c["col"])]} if (c["row"], c["col"]) in st.get("marked", {}) else {}),   # R53
              "split": c.get("split"), "tight": c.get("tight"), "checked": checked.get(_k(c["row"], c["col"])),
              **({"approx": pin.approx_why(c)} if pin.approx_why(c) else {}),
              **({"noise": c["noise"], "noisy": c.get("noisy")} if c["status"] == "ocr_noise" else {}),
              "blank_doubt": bool(doubts.get(_k(c["row"], c["col"])) and _cell_status(c) == "blank"),
              **({"story": story[_k(c["row"], c["col"])]} if _k(c["row"], c["col"]) in story else {}),
              **({"boxes": pieces[(c["row"], c["col"])]} if len(pieces.get((c["row"], c["col"])) or []) > 1 else {})} for c in side["cells"]]
    return {"pinned": True, "stale": side["stale"], "outdated": side.get("outdated", False), "made": side.get("at"), "version": side["version"], "now": st["version"], "engines": side["engines"], "skew": side["skew"],
            "pitch": side["pitch"], "counts": side["counts"], "hull": pin.hull(side), "cells": cells, "doubts": doubts,
            "unclaimed": _lines_on(el, st, side),
            "header": [{"box": h["box"], "text": h["text"], "cols": h["cols"], "how": h["how"], "token": h.get("token"), "source": h.get("source")}
                       for h in side.get("header", [])],
            "labels": [{**{k: l.get(k) for k in ("gather", "row", "rows", "col", "place", "level", "text", "box", "how", "status")},
                        "applies": applies.get(l.get("gather"), l.get("rows"))} for l in side.get("labels") or []],
            "marks": [{"gather": gid, "box": h["box"], "by": h.get("by")} for gid, h in pin.mark_hand(el, st).items()],
            "region": side.get("unclaimed", {}).get("region")}


def _lines_on(el, st: dict, side: dict) -> list[dict]:
    h = pin.hull(side)
    try:
        cov = coverage(el.ref.slug, el.ref.page) if h else {}
    except Exception:
        cov = {}
    if not cov.get("available"):
        return []
    tops: dict = {}
    for c in side["cells"]:
        if c.get("box") and c["row"] in st["rows"]:
            tops[c["row"]] = min(tops.get(c["row"], 1e9), c["box"][1])
    out = []
    for u, a in [(u, None) for u in cov.get("unheld") or []] + [(u, u) for u in cov.get("answered") or []]:
        b = u.get("box")
        if not b or min(b[2], h[2]) <= max(b[0], h[0]) or not h[1] - 8 <= u["y"] <= h[3] + 8:
            continue
        after = next((r for r in reversed(st["rows"]) if r in tops and tops[r] < u["y"]), None)
        out.append({"boxes": [b], "text": u["text"], "y": u["y"], "after": after, "weak": False, "key": u.get("key"),
                    "why": f"an agent's finding: {u['untold']}" if u.get("untold") else "no table or text holds it where it is printed",
                    "decided": {"outcome": "answered", "seen": _short(a.get("because"), 200), "by": a.get("answer_by")} if a else None,
                    "place": line_place(st["rows"], after, u["text"], b, side["cells"])})
    return out


def rows_placed(ref_text: str) -> dict:
    """Where each row is printed, when anything can say: boxes the reading recorded, else the rough layer's placement
    (not where a book has turned the placement check off, nor where the page has no rough layer yet: it is never OCRed here)."""
    from . import cli
    ref = lib.Ref.parse(ref_text).need("page", "element")
    el = Element(ref).must_exist()
    st = el.state()
    src = lib.source(ref.slug)
    box = (summarize(el) or {}).get("box")
    x0, x1 = (box[0], box[2]) if box else (0, 1000)
    out = {}
    for rid, b in st["boxes"].items():
        out[rid] = {"box": b, "how": "the reading recorded this line's place"}
    for (rid, _c), h in pin.agent_boxes(el, st).items():          # a box recorded for the row (by an agent, by hand) wins
        out[rid] = {"box": h["box"], "how": "recorded for this row (dig-a pin)"}
    why = None
    if len(out) < len(st["rows"]):
        if src.get("placement") is False:
            why = "this book turns placement off (source.json placement = false): row positions are not trusted here"
        elif (not src["text_layer"] or src.get("rough_layer") == "ocr") and ref.page not in pdf.ocr_have(ref.slug):
            why = "no rough layer for this page yet (dig-a ocr), so rows cannot be placed"
        else:
            tilt = _tilt(ref.slug, ref.page)
            try:
                placed = cli._rows_placed(el, st)
            except Exception as e:      # a place to look, never required
                placed, why = {}, f"placement failed: {e}"
            for rid, p in placed.items():
                if rid in out:
                    continue
                half = max(4.0, p.get("pitch", 10.0) * 0.6)
                ya, yb = p["y"] + tilt * x0, p["y"] + tilt * x1     # the line's height at the two ends of the box
                out[rid] = {"box": [x0, max(0, min(ya, yb) - half), x1, min(1000, max(ya, yb) + half)], "how": p["how"], "approx": True,
                            "poly": [[x0, ya - half], [x1, yb - half], [x1, yb + half], [x0, ya + half]] if tilt else None}
            if not placed and not why:
                why = "the rough layer found no words to place the rows by"
    return {"rows": out, "why": why if not out else None}


# ---- pictures -------------------------------------------------------------------------------

def image(slug: str, page: int, box=None, width: int | None = None, dpi: int | None = None) -> Path:
    """A JPEG of a page or a region of it, kept under library/cache/<slug>/viewer/. `width` is in pixels of the whole page
    (so a region comes out at the same sharpness); `dpi` is explicit and capped."""
    s = lib.source(slug)
    slug = s["slug"]
    path = lib.blob(slug)
    with pymupdf.open(path) as doc:
        pg = pdf._page(doc, page)
        if dpi is None:
            dpi = 72.0 * (width or 1400) / pg.rect.width
        dpi = max(30.0, min(float(dpi), 600.0))
        clip = pdf._clip(pg, box)
        side = max(clip.width, clip.height) if clip else max(pg.rect.width, pg.rect.height)
        dpi = int(min(dpi, 14000 * 72.0 / side))         # never a picture too large to hold
        tag = "full" if not box else "-".join(str(int(v)) for v in box)
        out = lib.cache_dir(slug) / "viewer" / f"p{page:04d}_{tag}@{int(dpi)}.jpg"
        if not out.exists():
            pix = pg.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csRGB)
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.jpg")
            tmp.write_bytes(pix.tobytes("jpeg", jpg_quality=82))
            tmp.replace(out)
    return out


# ---- comments: what a person reading the viewer wants an agent to look at ---------------------
# library/sources/<book>/comments.jsonl, append only: {"event": "comment"|"answer"|"close"|"reopen"|"edit"|"delete", ...}. A comment on a
# cell, a row, an element or a region of the scan. It can also raise a doubt (found_by "person") on the cell, so the
# agents that work open doubts pick it up; `dig-a comments` lists them with a brief to hand to an agent.

_CLOCK = threading.Lock()
_NAME = re.compile(r"[\w.:@ ()',/+&-]{1,200}")     # agents sign as 'claude subagent (opus, step 13) for X': parentheses and commas are fine
# a run's own name is long ('claude subagent (sonnet, mappas-brasil-1841-42 mg-import-26-31, run 20261117T…-mg-import-26-31-ab12)':
# over 100 characters): refused as 'a short name' although every character was allowed (Mappas c021)


def _bad_name(by: str) -> str:
    """Why a signature is refused, for the message."""
    by = by or ""
    if not by.strip():
        return "by: a name is needed"
    if len(by) > 200:
        return f"by: at most 200 characters ({len(by)} given)"
    odd = sorted({ch for ch in by if not re.fullmatch(r"[\w.:@ ()',/+&-]", ch)})
    return "by: letters, digits, spaces and . : @ ( ) ' , / + & - only (not " + " ".join(repr(c) for c in odd) + ")"
_KEY = re.compile(r"[\w.-]{1,80}")


def _comments_file(slug: str) -> Path:
    return lib.source_dir(slug) / "comments.jsonl"


def comments(slug: str, page: int | None = None, open_only: bool = False) -> list[dict]:
    f, out = _comments_file(slug), {}
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") == "comment":
                out[e["id"]] = {**{k: v for k, v in e.items() if k != "event"}, "open": True, "answers": []}
            elif e.get("id") in out:
                c = out[e["id"]]
                if e["event"] == "edit":                  # the author rewrote it; the old text stays in the file
                    c.setdefault("versions", []).append({"at": c.get("edited") or c.get("at"), "text": c["text"]})
                    c["text"], c["edited"] = e.get("text", c["text"]), e.get("at")
                    continue
                if e["event"] == "delete":                # withdrawn: no longer listed, still in the file
                    c["deleted"] = True
                    continue
                if e["event"] == "cause":                 # R34: the cause recorded after the answer (comments --cause-of)
                    c["cause"] = e.get("cause")
                    continue
                if e["event"] == "send":                  # handed to an agent: waiting until an answer comes (again, if it was answered)
                    c["sent"], c["sent_by"], c["queued"] = e.get("at"), e.get("by"), True
                    c.setdefault("sends", []).append({"at": e.get("at"), "by": e.get("by")})
                    c.pop("needs", None)                  # sent again: the worker may take it again
                    continue
                if e["event"] == "needs_coordinator":     # a comments run failed on it once: left for the coordinator, never retried by itself
                    c["needs"] = {k: e.get(k) for k in ("run", "why", "at")}
                    c["queued"] = False
                    continue
                if e.get("text"):
                    c["answers"].append({"at": e.get("at"), "by": e.get("by"), "text": e["text"], "event": e["event"],
                                         **({"cause": e["cause"]} if e.get("cause") else {}), **({"reply": True} if e.get("reply") else {})})
                    if e["event"] in ("answer", "close"):     # an answer since it was sent: no longer waiting
                        c["queued"] = False
                if e["event"] in ("close", "reopen"):
                    c["open"] = e["event"] == "reopen"
    v = [c for c in out.values() if not c.get("deleted") and (page is None or c.get("page") == page) and (c["open"] or not open_only)]
    for c in v:
        c["queued"] = bool(c.get("queued") and c["open"])     # closed: nothing left for an agent to do
        c["brief"] = comment_brief(c)
    return v


def queued(slug: str | None = None) -> list[dict]:
    """Comments a person sent to an agent ("Send to agent" in the viewer) that have no answer since they were last sent,
    oldest first, from every book or one."""
    slugs = [slug] if slug else [f.parent.name for f in sorted((lib.home() / "sources").glob("*/source.json"))]
    out = [c for s in slugs for c in comments(s, open_only=True) if c.get("queued")]
    return sorted(out, key=lambda c: c.get("sent") or "")


def comment_brief(c: dict) -> str:
    """What to hand an agent: the comment, where it points, and how to look."""
    target = c.get("target") or c.get("ref") or f"{c['slug']} pdf page {c['page']}"
    lines = [f"A person reading the dig-a viewer left comment {c['id']} ({c.get('by')}, {c.get('at')}):",
             f"  \"{html.unescape(c['text'])}\""]      # a label once saved from a tooltip kept its entities ('d&#39;évaluation')
    ts = c.get("targets") or [c]
    if len(ts) > 1:
        lines.append(f"On {len(ts)} things on pdf page {c['page']}:")
    for t in ts:
        if len(ts) > 1:
            lines.append(f"  - {t.get('target') or ('a region of the scan' if t.get('box') else 'the page')}")
        else:
            lines.append(f"On: {target}")
        if t.get("label") or t.get("column"):
            lines.append(f"    line {t.get('label')!r}" + (f", column {t.get('column')!r}, cell holds {t.get('value')!r} (when the comment was made)" if t.get("column") else ""))
        if t.get("map"):
            m = t["map"]
            lines.append(f"    map: {m.get('name') or m['feature']} (polygon {m['feature']}"
                         + (f", doubt {m['doubt']}" if m.get("doubt") else "") + (f", kind {m['kind']}" if m.get("kind") else "")
                         + (f", at {m['lonlat']}" if m.get("lonlat") else "") + f") in maps/p{c['page']:03d}/map.geojson")
        if t.get("box"):
            lines.append(f"    scan: pdf page {c['page']}, box {' '.join(str(round(x)) for x in t['box'])} (permille of the page)")
        if len(ts) > 1 and t.get("doubt"):
            lines.append(f"    raised as doubt {t['doubt']}")
    if c.get("doubt"):
        lines.append(f"  raised as doubt {c['doubt']} on {c.get('ref')}")
    if c.get("sent") and c.get("answers"):      # sent again after an answer: look again, with what was said so far
        lines.append(f"  sent again {str(c['sent'])[:16]} by {c.get('sent_by')}: look again. Answered so far:")
        lines += [f"    > {a.get('by')} {str(a.get('at'))[:16]}: {a['text']}" for a in c["answers"]]
    look = f"dig-a view {target}" if c.get("ref") and len(ts) == 1 else f"dig-a view {c['slug']}/p{c['page']}"
    if c.get("box") and len(ts) == 1:
        look += f"\n  dig-a view {c['slug']}/p{c['page']} --box {' '.join(str(round(x)) for x in c['box'])}"
    lines += ["Look at the page yourself and find out how this came to be (the readings, the history, the checks):",
              f"  {look}" + (f"\n  dig-a readings {c['ref']}" if c.get("ref") else ""),
              "Fix what the print shows with --seen. Then answer for the reviewer, who knows the book, not dig-a: say what was",
              "wrong on the page and what it reads now, in a sentence or two; if a tool was changed, say only what that changes for",
              "the book (e.g. 'header boxes now include the units line on every page'). No file names, functions, commands, ids or",
              "status codes. 'Fixed.' is a fine answer when that is all there is. Say plainly what you could not check:",
              f"  dig-a comments {c['slug']} --answer {c['id']} --text \"...\" [--close]",
              "A real error on the page means the checks missed it: first file why (dig-a complaints BOOK --file UNIT --text",
              f"\"comment {c['id']}: …\"), which the answer then finds; if the page had no error, add --no-error \"why\"."]
    return "\n".join(lines)


def _comment_target(slug: str, page: int, d: dict, need: bool = False) -> dict:
    """One thing a comment points at, checked: an element (ref), a line (row), a cell (col), a region of the scan (box),
    or several of these; `label` names a region (a pink line's text, a header). Element, line, column name and the cell's
    value are filled in from the record; `_el` (dropped before storing) is the element, for raising doubts."""
    t: dict = {}
    box = d.get("box")
    if box is not None:
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(x, (int, float)) for x in box)
                and 0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000):
            raise Bad("box must be [x0, y0, x1, y1] in permille")
        t["box"] = [round(float(x), 1) for x in box]
    ref, row, col = d.get("ref"), d.get("row"), d.get("col")
    if ref:
        if not isinstance(ref, str) or not ref.startswith(f"{slug}/p{page}/"):
            raise Bad("ref must be an element on this page")
        for k in (row, col):
            if k is not None and not (isinstance(k, str) and _KEY.fullmatch(k)):
                raise Bad("row and col are ids such as r002 and maize")
        try:
            el = Element(lib.Ref.parse(ref)).must_exist()
            st = el.state()
        except lib.DigaError as e:
            raise Bad(str(e), 404)
        if row and row not in st["rows"]:
            raise Bad(f"{ref} has no row {row}")
        if col and col not in {x["id"] for x in st["columns"]}:
            raise Bad(f"{ref} has no column {col}")
        t.update(ref=ref, target="/".join(x for x in (ref, row, col) if x))
        if row:
            t.update(row=row, label=label_of(st["columns"], st["rows"][row], numfmt.of(slug)))
        if col:
            t.update(col=col, column=next((x.get("name") or x["id"] for x in st["columns"] if x["id"] == col), col))
            if row:
                t["value"] = st["rows"][row].get(col)
        t["_el"] = el
    if d.get("label") and not t.get("label"):
        t["label"] = str(d["label"])[:200]
    m = d.get("map")
    if m is not None:      # a polygon or a doubt of the map on this page (R40): maps/pNNN/map.geojson
        if not isinstance(m, dict) or not isinstance(m.get("feature"), str) or not m["feature"].strip():
            raise Bad("map: {feature, doubt, kind, lonlat}, feature being a polygon of the page's map")
        t["map"] = {k: str(m[k])[:200] for k in ("feature", "doubt", "kind", "name", "lonlat") if m.get(k) is not None}
    if need and not t.get("ref") and not t.get("box"):
        raise Bad("each target needs a ref (an element on this page) or a box")
    return t


def add_comment(slug: str, d: dict) -> dict:
    text = str(d.get("text") or "").strip()
    if not text or len(text) > 4000:
        raise Bad("a comment needs some text (at most 4000 characters)")
    by = str(d.get("by") or os.environ.get("DIGA_BY") or "viewer").strip()
    if not _NAME.fullmatch(by):
        raise Bad(_bad_name(by))
    page = d.get("page")
    if not isinstance(page, int) or not 1 <= page <= lib.source(slug)["pdf_pages"]:
        raise Bad("page: the pdf page number")
    c = {"event": "comment", "slug": slug, "page": page, "by": by, "text": text}
    raw = d.get("targets")
    if raw is not None:
        if not isinstance(raw, list) or not 1 <= len(raw) <= 60 or not all(isinstance(t, dict) for t in raw):
            raise Bad("targets: a list of 1 to 60 things on this page, each {ref, row, col, box, label}")
        targets = [_comment_target(slug, page, t, need=True) for t in raw]
    else:
        targets = [_comment_target(slug, page, d)]
    seen, uniq = set(), []
    for t in targets:                    # the same cell picked twice is one target
        k = json.dumps({k: v for k, v in t.items() if not k.startswith("_")}, sort_keys=True)
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    targets = uniq
    # the first target's fields stay at the top, so a reader that knows only one target still works
    c.update({k: v for k, v in targets[0].items() if not k.startswith("_")})
    if len(targets) > 1:
        c["targets"] = [{k: v for k, v in t.items() if not k.startswith("_")} for t in targets]
    with _CLOCK:
        f = _comments_file(slug)
        n = sum(1 for line in f.read_text(encoding="utf-8").splitlines() if '"event": "comment"' in line) if f.exists() else 0
        c["id"] = f"c{n + 1:03d}"
        c["at"] = lib.now()
        if d.get("doubt"):               # a doubt on every element, line or cell it points at
            ids = []
            for t, ct in zip(targets, c.get("targets") or [c]):
                if t.get("_el") is None:
                    continue
                try:
                    iss = t["_el"].issue(t.get("row"), t.get("col"), f"comment {c['id']} from {by} in the viewer: {text}", by, found_by="person")
                except lib.DigaError as e:
                    raise Bad(str(e))
                if iss:
                    ct["doubt"] = iss["id"]
                    ids.append(iss["id"])
            if ids:
                c["doubt"] = ids[0] if "targets" not in c else ", ".join(ids)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
            if d.get("send"):                   # "Save and send": handed to an agent at once
                fh.write(json.dumps({"event": "send", "id": c["id"], "by": by, "at": c["at"]}, ensure_ascii=False) + "\n")
    return next(x for x in comments(slug) if x["id"] == c["id"])


def answer_comment(slug: str, cid: str, text: str | None, by: str, event: str = "answer", cause: dict | None = None,
                   reply: bool = False) -> dict:
    """An answer, close, reopen, edit, delete or send on a comment. `cause` (R34): {"complaint": [ids]} or {"no_error": why}.
    `reply`: the reader's words back on an answer that does not settle it: kept in the comment's thread and the comment is sent to
    the agents again, who are shown the whole thread (comment_brief)."""
    if event not in ("answer", "close", "reopen", "edit", "delete", "send", "cause"):
        raise Bad("event: answer, close, reopen, edit, delete, send or cause")
    if event == "cause" and not cause:
        raise Bad("a cause event needs the cause")
    c = next((c for c in comments(slug) if c["id"] == cid), None)
    if c is None:
        raise Bad(f"{slug} has no comment {cid}", 404)
    if event == "send" and not c["open"]:
        raise Bad(f"{cid} is closed: reopen it to send it to an agent")
    text = (text or "").strip()
    if event in ("answer", "edit") and not text:
        raise Bad(f"an {event} needs some text")
    if not _NAME.fullmatch(by or ""):
        raise Bad(_bad_name(by))
    e = {"event": event, "id": cid, "by": by, "at": lib.now()}
    if text:
        e["text"] = text[:4000]
    if cause:
        e["cause"] = cause
    if reply and event == "answer":
        if not c["open"]:
            raise Bad(f"{cid} is closed: reopen it to reply")
        e["reply"] = True
    with _CLOCK, _comments_file(slug).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        if e.get("reply"):                  # a reply goes back to the agents with the thread
            fh.write(json.dumps({"event": "send", "id": cid, "by": by, "at": e["at"]}, ensure_ascii=False) + "\n")
    return next((x for x in comments(slug) if x["id"] == cid), {"id": cid, "deleted": True})


# ---- the review inbox: everything to look at, across every book (R17) -------------------------------
# One list per kind: comments (all, with their answers), open doubts, held digits (?), misprints kept, and printed lines
# no cell holds (the open check:unclaimed doubts: only the strong lines are raised). Each element's items are cached
# against its event log's signature and each book's against the signature of all its logs and its comments file, so a
# second look costs a stat per log. Everything comes from Element.state and comments(), as `dig-a issues` reads them.

_REVIEW_EL: dict = {}            # events.jsonl path -> (signature, items)
_REVIEW_BOOK: dict = {}          # slug -> (signature, items)
_NAMES: dict = {}                # element ref -> (name, name_src) (R46), filled as element_review reads each element
REVIEW_KINDS = ("comment", "doubt", "held", "misprint", "unclaimed", "restored")      # restored: settled by evidence dig-a checked (R82): for information


def _short(s: str, n: int = 240) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _hull(boxes) -> list | None:
    bs = [b for b in boxes or [] if isinstance(b, (list, tuple)) and len(b) == 4]
    if not bs:
        return None
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def _toks(s) -> list[str]:
    return [t.strip(".,;:") for t in str(s or "").split() if t.strip(".,;:")]


def line_place(rows: dict, after: str | None, text: str, box=None, cells=()) -> dict:
    """Where in the table a printed line no cell holds belongs, for the viewer to point at it beside the scan.
    `rows` the table's rows in order ({row id: {col: value}}), `after` the row it is printed after (None: above the first),
    `box` its box on the scan (permille), `cells` the pinned cells ({row, col, box}).
    `rows` (between): the row it follows and the next one. `cells`: the cell whose value prints the line's words in a row next to it
    (`how` "text": e.g. '4 17.6 17.2 16.8' holds the line '17.2 16.8'), else the cells of those rows straight above or below it on the scan
    (`how` "position"), else none (`how` None: nothing in the table corresponds; the rows still say where it sits)."""
    order = list(rows)
    i = order.index(after) if after in rows else -1
    near = [order[j] for j in (i, i + 1) if 0 <= j < len(order)]
    between = near[:]
    want = _toks(text)
    flat = "".join(want)
    look = near + [order[j] for j in (i - 1, i + 2) if 0 <= j < len(order) and order[j] not in near]
    if want and (len(flat) >= 2):
        hits = []
        for r in look:
            for col, v in (rows.get(r) or {}).items():
                have = _toks(v)
                # the line's words as a run of the cell's words (spacing aside: '17.2 16.8' in '4 17.6 17.216.8')
                if any("".join(have[a:z]) == flat for a in range(len(have)) for z in range(a + 1, len(have) + 1)):
                    hits.append((r, col))
        if hits:
            def dx(h):   # among several, the one printed nearest the line across the page
                cb = next((c.get("box") for c in cells if c.get("row") == h[0] and c.get("col") == h[1] and c.get("box")), None)
                return abs((cb[0] + cb[2]) / 2 - (box[0] + box[2]) / 2) if cb and box else 0
            hits.sort(key=lambda h: (look.index(h[0]), dx(h)))
            r, col = hits[0]
            return {"rows": [r], "between": between, "cells": [f"{r}|{col}"], "how": "text"}
    if box:
        over = []
        for c in cells:
            b = c.get("box")
            if c.get("row") in near and b and min(b[2], box[2]) - max(b[0], box[0]) > 0.3 * min(b[2] - b[0], box[2] - box[0]):
                over.append(f"{c['row']}|{c['col']}")
        if over:   # a line across most of the table points at its rows, not at every cell in them
            return {"rows": near, "between": between, "cells": over if len(over) <= 2 * len(near) else [], "how": "position"}
    return {"rows": near, "between": between, "cells": [], "how": None}


def element_review(el: Element) -> list[dict]:
    """The review items of one element: its open doubts, held cells, misprints kept and unclaimed printed lines."""
    log = el.log
    from . import limits as _LM
    sig = (_sig(log), _sig(pin.sidecar_path(el)), _sig(_LM.path(el.ref.slug)))
    hit = _REVIEW_EL.get(str(log))
    if hit and hit[0] == sig and str(el.ref) in _NAMES:
        return hit[1]
    evs = el.events()
    st = el.state(events=evs)
    out: list[dict] = []
    if st["base"] and not st.get("retired"):
        cols = st["columns"]
        names = {c["id"]: str(c.get("name") or c["id"]) for c in cols}
        at = {e["n"]: e["at"] for e in evs}
        resolved = {e["issue"]: e for e in evs if e["event"] in SETTLE}
        base_made = el.reading(st["base"]).get("made")
        ref = el.ref
        here = f"{ref.slug}/p{ref.page}/{ref.element}"

        def where(row, col):
            cells = st["rows"].get(row) if row else None
            return {"slug": ref.slug, "page": ref.page, "element": ref.element, "name": st.get("name"), "name_src": st.get("name_src"),
                    "ref": here, "row": row, "col": col,
                    "label": _short(label_of(cols, cells, numfmt.of(el.ref.slug, el.ref)), 60) if cells else None, "column": names.get(col) if col else None,
                    "value": cells.get(col) if cells and col else None,
                    "href": "/".join(x for x in (here, row, col) if x)}
        restored_at: set = set()
        under_lim = None
        wbox: dict = {}          # R123.5: the element's context for weighing its doubts, made once
        for i in st["issues"].values():
            row, col = i.get("row"), i.get("col")
            if row and row not in st["rows"]:          # a doubt on a row since dropped: point at the element
                row, col = None, None
            if i["open"] and i.get("found_by") == "check:unclaimed":
                continue
            if i["open"]:
                kind = "doubt"
                d = i.get("detail") or {}
                item = {**where(row, col), "kind": kind, "id": i["id"], "found_by": i.get("found_by"), "text": _short(i.get("reason"), 600),
                        "at": i.get("at"), "by": i.get("by"), "decision": i.get("decision"), "use": i.get("use"), "decided_by": i.get("decided_by"),
                        "doubted": i.get("value"), **reasons.view(i), **_weighed(el, st, wbox, i), **_low_of(i)}
                if d.get("tried") is not None:      # R50: dig-a's attempt to explain a failing sum, shown with the doubt
                    item.update(tried=d["tried"], explain=d.get("explain"), explain_said=d.get("said"), candidates=d.get("candidates"))
                if kind == "doubt" and under_lim is None:
                    under_lim = _LM.cells_of(el, st)
                lim = _LM.accepted(el, st, i, under_lim) if kind == "doubt" else None
                if lim:                             # R129.5: what the scan lost, stated once for the book: asked of nobody
                    item.update(limit=lim["id"], weight=0.0, weight_why=f"lost from the scan ({lim['why']}), stated once as a limit of "
                                f"the source: asked of nobody")
                elif kind == "doubt":                 # R124: an agent's first, or the print's own; else it waits for a person
                    to, first = firstlook.route(st, i)
                    if to == "agent":
                        item.update(waits="agent", waits_why=firstlook.WHY[first])
                    elif to == "print":
                        item.update(in_print=True, weight=0.0, weight_why="the print disagrees with itself: asked of nobody")
                    elif firstlook.looked(st, i):
                        item.update(looked=firstlook.looked(st, i).get("said"))
                if kind == "doubt" and _restored(el, st, i):       # other print leaves one reading and dig-a checked it: it waits for nobody
                    both = is_person(i["settles"]) and any(s.get("kind") != "person" for s in i["settles"])
                    st_ = settles.stated(i["settles"])          # R138: a stated uncertainty is not a figure someone verified
                    item.update(kind="restored", text=_short(((st_[0].upper() + st_[1:] + ": ") if st_ else
                                                              "Restored from evidence and by a reviewer's reading of the print: " if both else
                                                              "Restored by a reviewer's reading of the print: " if is_person(i["settles"]) else
                                                              "Restored from evidence: ") + "; ".join(settles.say(s) for s in i["settles"]), 600),
                                **({"person": _person_of(i["settles"])} if is_person(i["settles"]) else {}))
                    restored_at.add((row, col))
                    item.update(weight=0.0, weight_why="restored: asked of nobody")
                out.append(item)
            elif i.get("outcome") == "misprint kept":
                r = resolved.get(i["id"]) or {}
                sg = st["suggestions"].get((i.get("row"), i.get("col"))) or {}
                out.append({**where(row, col), "kind": "misprint", "id": i["id"], "text": _short(r.get("note") or i.get("reason"), 600),
                            "seen": r.get("seen"), "at": r.get("at") or i.get("at"), "by": r.get("by") or i.get("by"),
                            "use": _use_fits(el, st, row, col, sg.get("value") or i.get("use")), "decision": sg.get("text") or i.get("decision"), **reasons.view(i)})
        doubts_at = {}
        for i in st["issues"].values():
            if i["open"] and i.get("row") and i.get("col"):
                doubts_at.setdefault((i["row"], i["col"]), i)
        for rid, cells in st["rows"].items():
            for cid, v in cells.items():
                if not HELD.search(v or "") or (rid, cid) in restored_at:        # a restored cell keeps its ? (it shows the print): listed once, as restored
                    continue
                sg = st["suggestions"].get((rid, cid)) or {}
                iss = doubts_at.get((rid, cid)) or {}
                touched = st["touched"].get((rid, cid)) or []
                if under_lim is None:
                    under_lim = _LM.cells_of(el, st)
                lim = under_lim.get((rid, cid))
                if lim:          # R129.5: lost from the scan, stated once: listed for information, asked of nobody
                    out.append({**where(rid, cid), "kind": "held", "id": f"{rid}/{cid}", "limit": lim["id"], "use": None,
                                "text": _short(f"Lost from the scan ({lim['why']}), stated once for the book: {lim['what']}", 600),
                                "at": at.get(touched[-1]) if touched else base_made, "by": lim["by"], "weight": 0.0,
                                "weight_why": "lost from the scan, stated once as a limit of the source: asked of nobody"})
                    continue
                out.append({**where(rid, cid), "kind": "held", "id": f"{rid}/{cid}",
                            "text": _short(sg.get("text") or iss.get("decision") or iss.get("reason") or "a digit the scan does not show clearly", 600),
                            "use": sg.get("value") if sg.get("value") is not None else iss.get("use"),
                            "doubt": iss.get("id"), "at": at.get(touched[-1]) if touched else base_made, "by": sg.get("by") or iss.get("by"),
                            **reasons.view(iss or None), **_low_of(iss),
                            **_weighed(el, st, wbox, {**(iss or {}), "row": rid, "col": cid, "use": sg.get("value") if sg.get("value") is not None else iss.get("use")})})
        _asked_review(el, st, out)
    _REVIEW_EL[str(log)] = (sig, out)
    _NAMES[str(el.ref)] = (st.get("name"), st.get("name_src"))
    return out


def _asked_review(el, st: dict, out: list[dict]) -> None:
    left = _settles_itself(el, st)
    for it in out:
        k = it["kind"]
        if k == "held" and not it.get("doubt"):
            sg = st["suggestions"].get((it.get("row"), it.get("col"))) or {}
            i = {**(st["issues"].get(sg.get("issue")) or {}), "decision": sg.get("text"), "use": sg.get("value")}
        else:
            i = st["issues"].get(it.get("doubt") if k == "held" else it.get("id")) or {}
        kind = "doubt" if k == "held" and it.get("doubt") else k
        it.update(asked.of(
            kind, i, value=it.get("value"), use=it.get("use"), decision=_decision(i) if i else None,
            restored=k == "restored", limit=bool(it.get("limit")), in_print=bool(it.get("in_print")),
            route=asked.AGENT if it.get("waits") == "agent" else None, route_why=it.get("waits_why"),
            settles_itself=i.get("id") in left if i.get("id") else False,
            checked=asked.misprint_checked(el, st, i) if k == "misprint" else None))


def _comment_where(c: dict) -> tuple[list | None, str]:
    """Where a comment points, as a box on its page and how precise it is: its own region (or a target's), else the cell's box,
    the row's, the table's from the element's pinned cells; (None, "page") when nothing narrower is known."""
    if c.get("box"):
        return c["box"], "region"
    tg = c.get("targets") or []
    for t in tg:
        if t.get("box"):
            return t["box"], "region"
    t0 = tg[0] if tg else {}
    ref, row, col = c.get("ref") or t0.get("ref"), c.get("row") or t0.get("row"), c.get("col") or t0.get("col")
    if not ref:
        return None, "page"
    try:
        side = lib.read_json(pin.sidecar_path(Element(lib.Ref.parse(ref))))
    except Exception:
        side = None
    cells = [x for x in (side or {}).get("cells", []) if x.get("box")]
    hull = lambda bs: [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)] if bs else None
    if row and col:
        hit = next((x["box"] for x in cells if x["row"] == row and x["col"] == col), None)
        if hit:
            return hit, "cell"
    if row:
        h = hull([x["box"] for x in cells if x["row"] == row])
        if h:
            return h, "row"
    h = hull([x["box"] for x in cells])
    return (h, "table") if h else (None, "page")


def _comment_items(slug: str, printed: dict) -> list[dict]:
    out = []
    for c in comments(slug):
        answers = [a for a in c["answers"] if a.get("text")]
        status = "closed" if not c["open"] else "sent" if c.get("queued") else \
            ("answered" if any(a.get("event") == "answer" or a.get("by") != c.get("by") for a in answers) else "open")
        ref = c.get("ref")
        el = ref.split("/")[2] if ref and ref.count("/") >= 2 else None
        href = "/".join(x for x in (ref, c.get("row"), c.get("col")) if x) if ref else f"{slug}/p{c['page']}"
        nm = _NAMES.get(ref) or (None, None)
        out.append({"kind": "comment", "slug": slug, "page": c["page"], "printed": printed.get(c["page"]), "element": el, "ref": ref,
                    "name": nm[0], "name_src": nm[1],
                    "row": c.get("row"), "col": c.get("col"), "label": c.get("label"), "column": c.get("column"), "value": c.get("value"),
                    "id": c["id"], "text": c["text"], "by": c.get("by"), "at": c.get("at"), "status": status, "open": c["open"],
                    "answers": answers, "doubt": c.get("doubt"), "box": c.get("box"), "edited": c.get("edited"), "sent": c.get("sent"),
                    "last": max([c.get("at") or ""] + [a.get("at") or "" for a in answers]), "href": href,
                    "targets": c.get("targets"), "where": dict(zip(("box", "level"), _comment_where(c))),
                    **asked.of("comment", comment_state=status)})
    return out


def book_review(slug: str) -> list[dict]:
    """Every review item of one book, cached against its logs' and comments file's signatures."""
    logs = _logs(slug)
    h = hashlib.sha1()
    for log in logs:
        h.update(f"{log}{_sig(log)}{_sig(log.with_name('pin.json'))}".encode())
    for f in (_comments_file(slug), lib.source_dir(slug) / "anchors.jsonl", lib.source_dir(slug) / "looked.jsonl",
              lib.source_dir(slug) / "source.json", *sorted((lib.source_dir(slug) / "method").glob("*.toml"))):
        h.update(f"{f}{_sig(f)}".encode())
    for p in sorted({int(log.parent.parent.name) for log in logs}):
        h.update(f"{p}{_sig(words.words_path(slug, p))}{_sig(lib.cache_dir(slug) / 'ocr' / f'p{p:04d}.json')}".encode())
    sig = h.hexdigest()
    hit = _REVIEW_BOOK.get(slug)
    if hit and hit[0] == sig:
        return hit[1]
    # one indexing of a book at a time: the bell asks every minute in every open tab, and indexing a book can take longer than
    # that; each ask started its own, until the server did nothing else (2026-11-20: pages waited over 30 s)
    with _REVIEW_LOCKS.setdefault(slug, threading.Lock()):
        hit = _REVIEW_BOOK.get(slug)
        if hit and hit[0] == sig:
            return hit[1]
        items, names = _review_pool().submit(_book_review_items, slug).result() if _IN_SERVER[0] else _book_review_items(slug)
        _NAMES.update(names)          # the elements' names, read in the worker, for the attention lists of this process
        _REVIEW_BOOK[slug] = (sig, items)
        return items


def _book_review_items(slug: str) -> tuple[list[dict], dict]:
    printed = _anchors(slug)
    items, refs = [], []
    for log in _logs(slug):
        el = _element(slug, log)
        refs.append(str(el.ref))
        for it in element_review(el):
            items.append({**it, "printed": printed.get(it["page"])})
    return items + _line_items(slug, printed) + _comment_items(slug, printed), {r: _NAMES[r] for r in refs if r in _NAMES}


def _line_items(slug: str, printed: dict) -> list[dict]:
    from . import harness as _H
    named = _H.left_out_pages(slug)
    out = []
    for p in sorted({int(log.parent.parent.name) for log in _logs(slug)} - named):
        try:
            cov = coverage(slug, p)
        except Exception:
            continue
        on: dict = {}
        for log in (lib.source_dir(slug) / "pages" / f"{p:04d}").glob("*/events.jsonl") if cov.get("unheld") else ():
            el = _element(slug, log)
            st = el.state()
            side = pin.load(el, st) if st.get("kind") == "table" and not st.get("retired") and pin.sidecar_path(el).exists() else None
            for ln in _lines_on(el, st, side) if side and not side["stale"] else []:
                on.setdefault(ln["key"], (str(el.ref), el.ref.element, ln))
        for u in cov.get("unheld") or [] if cov.get("available") else []:
            ref, element, ln = on.get(u.get("key"), (None, None, {}))
            out.append({"kind": "unclaimed", "slug": slug, "page": p, "printed": printed.get(p), "element": element, "ref": ref,
                        "row": ln.get("after"), "after": ln.get("after"), "place": ln.get("place"),
                        "col": None, "id": u.get("key") or f"y{u['y']}", "found_by": "coverage", "text": _short(u["text"], 300),
                        "why": f"an agent's finding: {u['untold']}" if u.get("untold") else "printed on the page; no table or text holds it where it is printed",
                        "box": u.get("box"), "y": u["y"], "href": "/".join(x for x in (ref, ln.get("after")) if x) if ref else f"{slug}/p{p}", "by": u.get("untold_by") or "dig-a coverage",
                        **({"untold": u["untold"]} if u.get("untold") else {}), **asked.of("line", untold=u.get("untold"))})
    return out


# In the server, a book's review is indexed in a process of its own. Indexing every book is minutes of pure Python; in a thread of
# the server it held the interpreter's lock, and a request that touches many files (the list of books: thousands of directory
# reads, each giving the lock up and waiting up to 5 ms to get it back) took a minute instead of a third of a second.
_REVIEW_LOCKS: dict = {}
_IN_SERVER = [False]
_POOL: list = []


def _review_pool():
    if not _POOL:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        _POOL.append(ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                                         initializer=_end_with_parent, initargs=(os.getpid(),)))
    return _POOL[0]


def _end_with_parent(parent: int) -> None:
    """In a worker process: end when the server that started it is gone. A worker waits on a pipe it holds open itself, so it
    never learns that its server was killed; left alone it stays for good with the book's review in memory (324 of them held
    45 GB on 2026-11-25, and a run was stopped for lack of memory)."""
    import threading
    import time

    def watch():
        while os.getppid() == parent:
            time.sleep(2)
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


def _stop_workers() -> None:
    """End this server's worker processes before it replaces itself (os.execv): the new server keeps the process id, so the old
    workers would still see their parent alive, and it knows nothing of them."""
    import multiprocessing
    kids = multiprocessing.active_children()
    for k in kids:
        k.terminate()
    for k in kids:
        k.join(2)
        if k.is_alive():
            k.kill()
    _POOL.clear()


def _weighed(el, st: dict, box: dict, i: dict) -> dict:
    """R123.5: {weight, weight_why} of an open doubt (or a held cell, or a figure the OCR reads otherwise, given as a doubt-like
    {row, col, use, detail}): how much it matters, so a list can put the gravest first (weight.py). `box` keeps the element's context."""
    from . import weight
    try:
        if "ctx" not in box:
            box["ctx"] = weight.context(el, st)
        w = weight.weigh(st, i, box["ctx"])
    except Exception:          # noqa: BLE001  (a doubt that cannot be weighed is listed all the same)
        return {}
    return {"weight": w["weight"], "weight_why": w["why"]}


def _low_of(i: dict | None) -> dict:
    """R123.4: a reviewer's answer they were not sure of, on a doubt: {confidence: 'low', candidate, low_by}; {} otherwise."""
    if not i or not is_low(i):
        return {}
    return {"confidence": LOW, "candidate": i.get("use") if i.get("use") is not None else (i.get("detail") or {}).get("candidate"),
            "low_by": reviewer_words(i.get("decided_by") or i.get("by"))}


def _person_of(claims) -> dict:
    """R122: who read the print and when, for a restoration that rests on a person's reading ({by, at})."""
    p = next(s for s in claims if s.get("kind") == "person")
    return {"by": p.get("by"), "who": reviewer_words(p.get("by")), "at": str(p.get("at") or "")[:10],
            "checked_too": any(s.get("kind") != "person" for s in claims),
            **({"untold": True, "held": p.get("held"), "note": p.get("note"), "proposal": p.get("proposal")} if p.get("untold") else {})}       # judge cfaa: name both where both exist


def _restored(el, st: dict, i: dict) -> bool:
    """Is this open doubt settled by evidence that dig-a checked and that still holds (R82)? The same test as the page's list."""
    r, c = i.get("row"), i.get("col")
    try:
        return bool(i.get("settles") and i.get("use") is not None and r and c
                    and all(settles.holds(el, st, r, c, str(i["use"]), s) for s in i["settles"]))
    except Exception:          # noqa: BLE001  (a claim that cannot be checked is not a restoration)
        return False


def review(kind: str | None = None, slug: str | None = None) -> dict:
    """The review inbox across every book in the library (or one), optionally one kind only. `counts` are always for every kind."""
    import time
    t0 = time.perf_counter()
    if kind and kind not in REVIEW_KINDS:
        raise Bad(f"kind: one of {', '.join(REVIEW_KINDS)}")
    bks, items, opn = [], [], 0
    for b in books():
        if slug and b["slug"] != slug:
            continue
        its = book_review(b["slug"]) if b["elements_on_disk"] or _comments_file(b["slug"]).exists() else []
        its = [{**it, **asked.unworked(it, _unit_open(b["slug"], it.get("page")))} if it.get("waits_on") == asked.PERSON else it for it in its]
        n = {k: 0 for k in REVIEW_KINDS}
        for it in its:
            n[it["kind"]] += 1
        opn += sum(1 for it in its if it["kind"] == "comment" and it["open"])
        one = [it for it in its if not (it["kind"] == "held" and it.get("doubt")) and not (it["kind"] == "comment" and not it["open"])]
        a, cf = {k: 0 for k in REVIEW_KINDS}, {k: 0 for k in REVIEW_KINDS}
        for it in one:
            if asked.work(it):
                a[it["kind"]] += 1
            elif asked.confirm(it):
                cf[it["kind"]] += 1
        bks.append({"slug": b["slug"], "title": b["title"], "counts": n, "asked": a, "confirm": cf, "waits": asked.count(one)})
        items += [it for it in its if not kind or it["kind"] == kind]
    counts = {k: sum(b["counts"][k] for b in bks) for k in REVIEW_KINDS}
    counts["open_comments"] = opn
    ask = {k: sum(b["asked"][k] for b in bks) for k in REVIEW_KINDS}
    ask["total"] = sum(ask.values())
    conf = {k: sum(b["confirm"][k] for b in bks) for k in REVIEW_KINDS}
    conf["total"] = sum(conf.values())
    return {"items": items, "counts": counts, "asked": ask, "confirm": conf,
            "waits": {w: sum(b["waits"][w] for b in bks) for w in (asked.PERSON, asked.AGENT, asked.NOBODY)}, "books": [b for b in bks if any(b["counts"].values())], "ms": round(1000 * (time.perf_counter() - t0))}


_LAST_ASKED = [0.0]          # when the page last asked for something: the warm-up gives way to it


def warm_review():
    """Index every book once in the background when the server starts, so the first look at the inbox is quick. Book by book, and
    only while nobody is asking for anything: indexing every book takes minutes of the one interpreter, and the server restarts on
    every change to dig-a's code, so a warm-up that ran straight through left the pages a reviewer opened waiting half a minute."""
    import time
    try:
        for b in books():
            while time.time() - _LAST_ASKED[0] < 3:
                time.sleep(0.5)
            if b["elements_on_disk"] or _comments_file(b["slug"]).exists():
                book_review(b["slug"])
    except Exception:
        pass


# ---- one page's attention list: every thing on it that waits for a person -------------------------------------------------
# One entry per place, under one kind (a figure with an open doubt is a doubt, the OCR's other reading said on it):
#   doubt     an open doubt on a cell, a line or a whole element (red ?)          figure  the OCR reads another figure, unchecked (amber dot)
#   held      a digit held with ? and no open doubt on it (yellow ? square)       line    a printed line no table or text holds (pink bar)
#   comment   an open comment, with its state (blue bubble)                       misprint  a misprint kept (violet †; for information)
#   placement boxes missing, off the page, suspect, pictures without a box, boxes nobody reviewed (slate dashed square; for agents),
#             in a second call (`attention_placement`): pin.placement measures the page's characters from its OCR words.

ATT_KINDS = ("doubt", "figure", "held", "line", "comment", "unexplained", "misprint", "pnote", "placement")
_ATT_EL: dict = {}          # events.jsonl path -> (signature, entries, done counts)
_DIGITS: dict = {}          # (slug, page, book signature) -> pin.digit_samples: one page kept
_ATT_PL: dict = {}          # events.jsonl path -> (signature, entries)
_WHO = {"reviewer": "a reviewer", "look": "an agent", "readers": "another reading", "sample": "a sample drawn to look at",
        "book-script": "the book's own check", "pin": "the OCR check", "unclaimed": "the unheld-line check"}


def _att_who(issue: dict) -> tuple[str, str]:
    """(check code, who raised it in words): a check, a reader, an agent, a reviewer."""
    chk = reasons.check_of(issue.get("found_by"))
    if chk in _WHO:
        return chk, _WHO[chk]
    return chk, f"a check ({reasons.chip('check', chk)['label'].lower()})"


_NATURE = {"misprint": "a misprint in the book", "sum-off": "a sum that does not close", "identity-off": "a printed identity that does not hold",
           "rounding": "a rounding difference", "transposed": "digits that look transposed", "misplaced": "a figure maybe on the wrong line",
           "shape": "cells dropped or merged", "look-alike": "a look-alike character", "readers-differ": "the readers disagree",
           "reader-unsure": "a reader could not make out a character",
           "ocr-differs": "the OCR reads it otherwise", "unheld-line": "a printed line no cell holds",
           "not-figure": "a character in a figure that is no digit", "false-alarm": "a check that misreads the table"}
_PRINT_WHY = ("not-printed", "binding", "edge-cut", "faint", "rule-hides", "damaged", "smudge")


def _nature(issue: dict) -> str | None:
    """What kind of doubt this is, in a few words, from its reason codes: a misprint kept is not an unreadable digit nor a failing sum."""
    why = list(issue.get("why") or [])
    out = []
    for c in sorted(why, key=lambda c: c != "misprint"):
        if c in _PRINT_WHY:
            t = f"hard to read on the scan ({reasons.chip('why', c)['label'].lower()})"
        else:
            t = _NATURE.get(c) or reasons.chip("why", c)["label"].lower()
        if t not in out:
            out.append(t)
    return "; ".join(out[:2]) or None


def _decision(issue: dict) -> str | None:
    """The decision taken meanwhile, without the reason it often repeats at its start."""
    d, r = str(issue.get("decision") or "").strip(), str(issue.get("reason") or "").strip()
    if not d or d == r:
        return None
    if r and d.startswith(r):
        d = d[len(r):].lstrip(" ;,.:")
    return _sentence(d, 200) or None


def _att_why(issue: dict | None) -> list[str]:
    return [reasons.chip("why", c)["label"] for c in (issue or {}).get("why") or []]


def _sentence(s, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1].rsplit(" ", 1)[0] + "…"


def _calm(t: str) -> str:
    """A printed heading in capitals as the reader would say it: 'PARAPLUIES ET PARASOLS : EN COTON' -> 'Parapluies et parasols : en coton'."""
    def one(m):
        w = m.group(0)
        return w.lower() if w.isupper() and len(w) > 1 else w
    t = re.sub(r"[^\W\d_]+", one, t)
    return re.sub(r"(^|[—–.]\s+)([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), t) if t else t


def _head_words(side: dict | None, col: str, cols: list[dict]) -> str:
    """A column in the reader's words: the printed heads over it, top to bottom ('Commerce général › au brut'), else its name."""
    hs = sorted((h for h in (side or {}).get("header") or [] if col in (h.get("cols") or []) and h.get("text")), key=lambda h: (h.get("box") or [0, 0])[1])
    out = []
    for h in hs:
        t = re.sub(r"\s+", " ", re.sub(r"\s*/\s*", " ", re.sub(r"[.\s]+$", "", str(h["text"])))).strip()
        t = _calm(t)
        if t and t not in out:
            out.append(t)
    if out:
        return " › ".join(out)[:90]
    return str(next((c.get("name") or c["id"] for c in cols if c["id"] == col), col))[:90]


def _el_name(el: Element, st: dict) -> str:
    return st.get("name") or {"head": "Page heading", "footnotes": "Footnotes", "notes": "Notes"}.get(el.ref.element) or _title(st) or el.ref.element


def _scratch_refs(slug: str, page: int) -> tuple[list[tuple[Path, dict]], set[str]]:
    """The page's elements (log, summary) and the refs that are scratch (retired, a read others were cut from, a trial): as page_view."""
    els = []
    for log in _logs(slug):
        if int(log.parent.parent.name) == page:
            sm = summarize(_element(slug, log))
            if sm:
                els.append((log, sm))
    parents = {sm["parent"] for _, sm in els if sm["parent"]}
    scratch = {sm["ref"] for _, sm in els if sm["retired"] or sm["element"] in parents or working_copy(sm["element"])}
    return els, scratch


def limits_held(v) -> bool:
    from . import limits as _LM
    return _LM.held(v)


def element_attention(el: Element, box: list | None = None) -> tuple[list[dict], dict]:
    """The attention entries of one element (all kinds but comments, lines found by coverage and placement), and what is done on it."""
    log = el.log
    from . import limits as _LM
    sig = (_sig(log), _sig(pin.sidecar_path(el)), tuple(box or ()), _sig(_LM.path(el.ref.slug)))
    hit = _ATT_EL.get(str(log))
    if hit and hit[0] == sig:
        return hit[1], hit[2]
    evs = el.events()
    st = el.state(events=evs)
    out: list[dict] = []
    done = {"doubt": 0, "figure": 0, "comment": 0}
    if not st["base"] or st.get("retired"):
        _ATT_EL[str(log)] = (sig, out, done)
        return out, done
    cols = st["columns"]
    side = pin.load(el, st)
    cbox = {(c["row"], c["col"]): c["box"] for c in (side or {}).get("cells") or [] if c.get("box")}
    name = _el_name(el, st)
    ref = str(el.ref)

    def row_box(r):
        bs = [b for (rr, _c), b in cbox.items() if rr == r]
        return _hull(bs) if bs else (st["boxes"].get(r) or None)

    roles: dict = {}

    def unlabelled(r):
        """A line with no label of its own (a total under a heading): its role, and the heading or line above it that has one."""
        if not roles and st["kind"] == "table":
            try:
                from . import structure
                roles.update({x["id"]: x["role"] for x in structure.faithful(st)["rows"]})
            except Exception:          # noqa: BLE001
                roles["_"] = None
        ids = list(st["rows"])
        role = roles.get(r)
        if role == "total":
            from . import structure
            h = structure.heading_over(st, r) if r in ids else None
            lab = words_of(st["rows"][h]) if h else None
            return f"total of ‘{_short(lab, 48)}’" if lab else "total"
        for p in reversed(ids[:ids.index(r)] if r in ids else []):
            lab = words_of(st["rows"][p])
            if lab:
                return f"the line after ‘{_short(lab, 48)}’"
        return lineword(r)

    def lineword(r):
        return f"line {list(st['rows']).index(r) + 1}" if r in st["rows"] else r

    def words_of(cells):
        """A line's label as the reader says it: without the figures printed before it (a rate in the first column), and none when it
        has no words at all (a total line whose first cell is a figure)."""
        first = str(cells.get(cols[0]["id"]) or "").strip() if cols else ""
        lab = label_of(cols[1:], cells, numfmt.of(el.ref.slug, el.ref)) if len(cols) > 1 and not re.search(r"[^\W\d_]{2}", first) else label_of(cols, cells, numfmt.of(el.ref.slug, el.ref))
        return _calm(lab) if re.search(r"[^\W\d_]{2}", lab or "") else None

    def where(r, c):
        cells = st["rows"].get(r) if r else None
        lab = words_of(cells) if cells else None
        if cells and not lab:
            lab = unlabelled(r)
        if cells and (st["kind"] == "text" or len(cols) == 1):
            lab = f"{lineword(r)}: ‘{_short(next(iter(cells.values()), '') or '', 40)}’"
        cb = cbox.get((r, c)) if r and c else None
        rb = row_box(r) if r and not cb else None
        return {"ref": ref, "element": name, "row": r, "col": c, "label": _short(lab, 70) if lab else None,
                "column": _head_words(side, c, cols) if c and st["kind"] == "table" and len(cols) > 1 else None,
                "value": cells.get(c) if cells and c else None, "box": cb or rb or box, "at": "cell" if cb else "row" if rb else "element"}
    doubted, taken = set(), set()
    under_lim = None          # R129.5: the cells under a stated limit of the source, found once when a doubt needs it
    wbox: dict = {}          # R123.5: the element's context for weighing what is listed, made once
    fresh = bool(side and not side.get("stale"))
    seen = _checked(el, st, evs) if fresh else {}
    ocr_seen = {_k(c["row"], c["col"]) for c in side["cells"] if c.get("status") in OCR_OFF and _k(c["row"], c["col"]) in seen} if fresh else set()
    done["figure"] = len(ocr_seen)
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if r and r not in st["rows"]:
            r, c = None, None
        if not i["open"]:
            if i.get("outcome") != "closes now" and _k(i.get("row"), i.get("col")) not in ocr_seen:    # a figure checked counts once
                done["doubt"] += 1
            if i.get("outcome") == "misprint kept":
                sg = st["suggestions"].get((i.get("row"), i.get("col"))) or {}
                out.append({**where(r, c), "kind": "misprint", "key": f"misprint|{ref}|{i['id']}", "id": i["id"],
                            "what": _sentence(i.get("reason"), 200), "why": _att_why(i), "use": _use_fits(el, st, r, c, sg.get("value") or i.get("use"))})
            continue
        if (i.get("settles") and i.get("use") is not None and r and c        # R82: other print leaves one reading, and dig-a checked it;
                and all(settles.holds(el, st, r, c, str(i["use"]), s) for s in i["settles"])):      # checked again: the cells may have changed
            taken.add((r, c))
            if is_untold_person(i["settles"]):
                done["doubt"] += 1
                p = _person_of(i["settles"])
                out.append({**where(r, c), "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "done": True, "who": _att_who(i)[1],
                            "what": _sentence(i.get("reason")), "decision": _decision(i), "use": i.get("use"), "nature": _nature(i),
                            "person": p, "untold": i.get("use"),
                            "untold_why": f"a reviewer ({p['who']}, {p['at']}) looked at the print and could not tell it: not told on this "
                                          f"copy, kept as {i.get('use')}" + (f" ({p['note']})" if p.get("note") else "")})
                continue
            out.append({**where(r, c), "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "restored": True, "who": _att_who(i)[1],
                        "use": i.get("use"), "what": _sentence(i.get("reason")), "decision": _decision(i), "nature": _nature(i),
                        "by": i.get("decided_by"), "rests": [settles.say(s) for s in i["settles"]],
                        **({"person": _person_of(i["settles"])} if is_person(i["settles"]) else {})})
            continue
        if _taken_by_person(st, i):         # a person chose what to use for it in the viewer: it does not wait for a person any more
            done["doubt"] += 1
            if r and c:
                taken.add((r, c))
            # kept for the viewer's "done" (shown on asking): where it is, what was chosen
            out.append({**where(r, c), "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "done": True, "who": _att_who(i)[1],
                        "what": _sentence(i.get("reason")), "decision": _decision(i), "use": i.get("use"), "nature": _nature(i)})
            continue
        if i.get("found_by") == "check:unclaimed":
            continue
        if under_lim is None:
            from . import limits as _LM
            under_lim = _LM.cells_of(el, st)
        lim = under_lim.get((r, c)) if r and c else None
        if lim and limits_held(st["rows"][r].get(c)):          # R129.5: what the scan lost, stated once: asked of nobody
            taken.add((r, c))
            out.append({**where(r, c), "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "done": True, "limit": lim["id"],
                        "who": _att_who(i)[1], "what": f"Lost from the scan ({lim['why']}): {lim['what']}", "nature": _nature(i)})
            continue
        where_to, first = firstlook.route(st, i)          # R124: what waits for an agent's look first, what the print disagrees in
        if where_to == "print":          # a sum gap nothing explains, noted on the print: the note stands for it ("In the print")
            if r and c:
                taken.add((r, c))
            continue
        chk, who = _att_who(i)
        one = r and not c and len(cols) == 1 and r in st["rows"]          # a text's line: its one cell
        w = where(r, cols[0]["id"] if one else c)
        if one:
            w["col"] = None
        if r and c:
            doubted.add((r, c))
        now, use = w["value"] if w["value"] is not None else i.get("value"), i.get("use")
        if now is not None and len(str(now)) > 24:          # a line of text doubted on a character or a word: what is kept is that part
            now = use if use is not None and str(use) in str(now) else None
        out.append({**w, "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "who": who, "check": chk, "why": _att_why(i), "nature": _nature(i),
                    "for_agent": where_to == "agent", **({"first": first} if first in ("disagreement", "sum gap", "sum gap seen") else {}),
                    **({"waits_why": firstlook.WHY[first]} if where_to == "agent" else {}),
                    **({"looked": firstlook.looked(st, i)["said"]} if where_to == "person" and firstlook.looked(st, i) else {}),
                    "kept": bool(use is not None and now is not None and str(use) == str(now)),
                    "what": _sentence(i.get("reason")), "decision": _decision(i), "use": use, "held_now": now,
                    **_weighed(el, st, wbox, i), **_low_of(i)})
    # notes on the print (R83): where the book does not agree with itself, written by a person or an agent; listed "In the print"
    for nt in st.get("notes") or []:
        if nt.get("about") != "print":
            continue
        r0 = nt.get("row") if nt.get("row") in st["rows"] else None
        c0 = nt.get("col") if r0 and nt.get("col") in st["rows"][r0] else None
        cells = [{"ref": x.get("ref"), "row": x.get("row"), "col": x.get("col"), "text": x.get("text")} for x in nt.get("cites") or [] if x.get("row")]
        out.append({**where(r0, c0), "kind": "pnote", "key": f"pnote|{ref}|{nt['n']}", "n": nt["n"], "by": nt.get("by"), "noted_at": nt.get("at"),
                    "what": str(nt.get("text") or ""), "cells": cells})
    # what a person settled from the print in the viewer (as printed, or typed): kept for the viewer's "decided", one a figure
    mine = {e["issue"] for e in evs if e["event"] == "resolve" and e.get("note") == "checked against the print in the viewer"}
    cells_done = {(i["row"], i["col"]) for i in st["issues"].values() if i["id"] in mine and i.get("row") and i.get("col")}
    cells_done |= {(e["row"], e["col"]) for e in evs if e["event"] == "correct" and e.get("row") and e.get("col")
                   and str(e.get("reason") or "").startswith("a reviewer read the print in the viewer")}
    for i in st["issues"].values():          # a line's or the table's doubt a person settled in the viewer
        if i["id"] in mine and not i.get("col"):
            r0 = i.get("row") if i.get("row") in st["rows"] else None
            out.append({**where(r0, None), "kind": "doubt", "key": f"doubt|{ref}|{i['id']}", "id": i["id"], "done": True,
                        "who": _att_who(i)[1], "what": _sentence(i.get("reason")), "nature": _nature(i)})
    for r, c in sorted(cells_done - taken):
        if r in st["rows"] and c in st["rows"][r]:
            out.append({**where(r, c), "kind": "figure", "key": f"figure|{ref}|{_k(r, c)}", "done": True, "what": "checked against the print in the viewer"})
    # figures the page's OCR reads otherwise and nobody checked against the print (the "Check N figures" bar; the amber dots)
    if fresh:
        figs = []
        for c in side["cells"]:
            if c.get("status") not in OCR_OFF:
                continue
            k = _k(c["row"], c["col"])
            if k in seen or (c["row"], c["col"]) in taken:
                continue
            if under_lim is None:
                from . import limits as _LM
                under_lim = _LM.cells_of(el, st)
            if (c["row"], c["col"]) in under_lim and limits_held((st["rows"].get(c["row"]) or {}).get(c["col"])):
                continue        # R129.5: the OCR reads something else where the scan lost the print: nothing to check there
            hit = next((e for e in out if e["kind"] == "doubt" and e["row"] == c["row"] and e["col"] == c["col"]), None)
            if hit:                     # one entry per place: the doubt says the OCR's reading too
                hit["ocr"] = c.get("token")
                continue
            figs.append(c)
        # dig-a's rule for agents (refresh.ocr_worth) finds some not worth a look; where its reason is evidence for the settled value
        # (refresh.OCR_EVIDENCE: an engine reads it, the sums hold with it) the figure does not wait for a person: it is kept for
        # information with the rule's reason. Tables only, as for agents.
        from . import refresh
        skip: dict = {}
        if figs and st["kind"] == "table":
            try:
                refresh.ocr_filter(el, st, figs, skip, habits={})          # only its evidence reasons are used below: no walk of the book
            except Exception:          # noqa: BLE001  (a rule that cannot run hides nothing)
                skip = {}
        for c in figs:
            k = _k(c["row"], c["col"])
            why = skip.get((c["row"], c["col"]))
            if why and why.split(" (")[0] not in refresh.OCR_EVIDENCE:
                why = None          # a reason that rests on no evidence of the value (the engines disagree, a habit, …): not evidence
            e = {**where(c["row"], c["col"]), "kind": "figure", "key": f"figure|{ref}|{k}", "status": c["status"], "ocr": c.get("token"),
                 "what": STATUS_TXT_ATT.get(c["status"], "the OCR reads something else here") + (f"; {why.split(' (')[0]}" if why else ""),
                 **_weighed(el, st, wbox, {"row": c["row"], "col": c["col"], "detail": {"token": c.get("token")}})}
            if not why:
                # R124: the OCR alone reading otherwise is a place for an agent to look first, never a person's question by itself: kept
                # in view for information, with where its look stands (the readers on a close crop agreed, or not looked at yet)
                fl = firstlook.looked(st, row=c["row"], col=c["col"])
                if fl and fl.get("verdict") in ("agree", "sum"):
                    skip_msg = ("a sum of the table closes with the settled value" if fl.get("verdict") == "sum"
                                else "the readers on a close crop read the settled value")
                    e.update(informed=True, skip=skip_msg, looked=fl.get("said"))
                else:
                    e.update(informed=True, for_agent=True, first="figure", skip="an agent looks first: the readers on a close crop, the sums")
                out.append(e)
                continue
            if why:
                # said as a doubt is said (its check, its codes and their chips, the check's sentence), with what backs the value:
                # the sum it takes part in, which the card shows as it shows a sum that is off
                e.update(informed=True, skip=why)
                v = (st["rows"].get(c["row"]) or {}).get(c["col"])
                sm = None
                if why.startswith("the sums hold"):
                    try:
                        sm = refresh.held_sums(el, st, numfmt.of(el.ref.slug, el.ref), lib.source(el.ref.slug).get("sum_tolerance")).get((c["row"], c["col"]))
                    except Exception:          # noqa: BLE001  (the sum unknown: the reason still stands)
                        sm = None
                code = "ocr" if why.startswith("an engine") else (
                    "row-identity" if sm and sm["total"][0] == c["row"] and sm["members"] and sm["members"][0][0] == c["row"] else "column-sum")
                e.update(reasons.view({"found_by": "check:pin", "why": ["ocr-differs"], "evidence": [code]}),
                         reason=f"the OCR reads '{c.get('token')}' where '{v}' is settled", **({"sum": sm} if sm else {}))
            out.append(e)
    if under_lim is None:
        from . import limits as _LM
        under_lim = _LM.cells_of(el, st)
    for r, cells in st["rows"].items():
        for c, v in cells.items():
            if not HELD.search(v or "") or (r, c) in doubted or (r, c) in taken:
                continue
            if (r, c) in under_lim:          # R129.5: held under a stated limit of the source: nothing for anyone to look at
                continue
            sg = st["suggestions"].get((r, c)) or {}
            iss = st["issues"].get(sg.get("issue")) if sg.get("issue") else None
            k = _k(r, c)
            prev = next((e for e in out if e["kind"] == "figure" and e["row"] == r and e["col"] == c), None)
            if prev:
                out.remove(prev)
            out.append({**where(r, c), "kind": "held", "key": f"held|{ref}|{k}", "use": sg.get("value"), "why": _att_why(iss),
                        "what": _sentence(sg.get("text") or "a digit the print does not show clearly, kept as ?", 200),
                        **({"ocr": prev.get("ocr")} if prev else {}), **_weighed(el, st, wbox, {"row": r, "col": c, "use": sg.get("value")})})
    _asked_of(el, st, out)
    _ATT_EL[str(log)] = (sig, out, done)
    return out, done


def _settles_itself(el, st: dict) -> set:
    from . import refresh
    try:
        return {x["issue"] for x in refresh.left_items(el, st)}
    except (lib.DigaError, KeyError, ValueError, TypeError):
        return set()


def _asked_of(el, st: dict, out: list[dict]) -> None:
    left = None
    for e in out:
        i = asked.issue_of(st, e)
        if e["kind"] in ("doubt", "held") and left is None:
            left = _settles_itself(el, st)
        own = bool(left and i.get("id") in left)
        e.update(asked.of_entry(e, i, settles_itself=own, checked=asked.misprint_checked(el, st, i) if e["kind"] == "misprint" else None))


def _taken_by_person(st: dict, i: dict) -> bool:
    """An open doubt for which a person chose, in the viewer, the value to use (settle_cell 'use'): the print stays unclear and the
    doubt stays in the record, but nobody is asked about it again. Known by the person's answer to the suggestion ('accepted'); a choice
    made before that answer was recorded is known by the decision the viewer wrote."""
    if i.get("use") is None or not i.get("col") or is_low(i):   # a whole line's doubt; a low-confidence answer (R123.4) asks again
        return False
    sg = st["suggestions"].get((i.get("row"), i.get("col"))) or {}
    if sg.get("verdict") == "accepted" and str(sg.get("value")) == str(i.get("use")):
        return True
    return str(i.get("decision") or "").startswith("a reviewer takes ")


STATUS_TXT_ATT = {"near": "the OCR reads it a digit apart", "wider": "the OCR reads it with extra marks",
                  "differs": "the OCR reads another figure here"}


def attention(slug: str, page: int, with_comments: bool = True, cov: dict | None = None) -> dict:
    """What on one pdf page waits for a person, in one list (viewer: the page's "Needs attention"): entries with their kind, place
    (box in permille), the element, line and column in the reader's words, and one line on what is in doubt. `coverage` is the page's
    coverage as /api/coverage gives it (the viewer draws it from here, not from a second call). Placement comes after, apart."""
    import time
    t0 = time.perf_counter()
    s = lib.source(slug)
    slug = s["slug"]
    els, scratch = _scratch_refs(slug, page)
    entries: list[dict] = []
    decided: list[dict] = []         # what a person already decided on this page (the viewer shows them on asking)
    restored: list[dict] = []        # what other print settles (R82): restored by an agent, checked; for information
    informed: list[dict] = []        # figures the OCR reads otherwise that dig-a's rule finds not worth a look (`skip` says why); for information
    done = {"doubt": 0, "figure": 0, "comment": 0}
    for log, sm in els:
        if sm["ref"] in scratch:
            continue
        es, dn = element_attention(_element(slug, log), sm.get("box"))
        entries += [dict(e) for e in es if not e.get("done") and not e.get("restored") and not e.get("informed")]
        informed += [dict(e) for e in es if e.get("informed")]
        decided += [dict(e) for e in es if e.get("done")]
        restored += [dict(e) for e in es if e.get("restored")]
        for k, v in dn.items():
            done[k] += v
    # a mark or a way of printing figures that nothing explains: one entry a table and mark, never one a cell
    from . import printrefs
    for log, sm in els:
        if sm["ref"] in scratch or sm.get("kind") != "table":
            continue
        try:
            el = _element(slug, log)
            st = el.state()
            us = printrefs.unexplained(el, st)
            if not us:
                continue
            side = pin.load(el, st)
            boxes = {f"{c['row']}/{c['col']}": c["box"] for c in (side or {}).get("cells") or [] if c.get("box")} if side and not side.get("stale") else {}
        except Exception:          # noqa: BLE001
            continue
        for u in us:
            first = next((boxes[c] for c in u["cells"] if c in boxes), None) or sm.get("box")
            entries.append({"kind": "unexplained", "key": f"unexplained|{sm['ref']}|{u['mark']}|{u['state']}", "ref": sm["ref"],
                            "element": (_NAMES.get(sm["ref"]) or (None,))[0], "box": first, "at": "table", "mark": u["mark"], "state": u["state"],
                            "n": u["n"], "cells": [c.replace("/", "|") for c in u["cells"]],
                            "what": f"{u['what']} on {u['n']} figure{'s' if u['n'] != 1 else ''}: "
                                    + ("no explanation found in this copy" if u["state"] == "not-found" else "nobody has looked for its explanation yet"),
                            "why": u.get("why"), "looked": u.get("looked"), "who": "references", **asked.of("unexplained", mark_state=u["state"])})
    try:
        cov = cov if cov is not None else coverage(slug, page)
    except Exception as e:          # noqa: BLE001  (the rest of the list stands without it)
        cov = {"slug": slug, "page": page, "available": False, "why": f"coverage failed: {e}", "left_out": []}
    from . import harness as _H
    waived = _H.left_out_entries(slug, page) if cov.get("available") and cov.get("unheld") else []   # as hand-in and the refresh list read them
    for u in (cov.get("unheld") or []) if cov.get("available") else []:
        b = u.get("box")
        # a page a left_out entry names: its lines are waived at hand-in and asked by no list, so nothing waits in them; listed for
        # information with the entry's words, and answerable still (`looked --item`) by an agent who finds a real line there
        (informed if waived else entries).append({"kind": "line", "key": f"line|{slug}/p{page}|{u['y']}", "ref": None, "element": None, "text": _short(u["text"], 160), "y": u["y"],
                        "box": [max(0, b[0] - 4), max(0, b[1] - 4), min(1000, b[2] + 4), min(1000, b[3] + 4)] if b else
                        [30, max(0, u["y"] - 8), 970, min(1000, u["y"] + 8)], "at": "line",
                        "what": "printed on the page; no table or text holds it where it is printed" + (
                            f" (its words are held elsewhere: {u['by'].split('/', 2)[-1]})" if u.get("how") == "elsewhere" and u.get("by") else "") + (
                            "; not asked: the book's method leaves this page's unheld lines out (" + _short("; ".join(waived), 200) + ")" if waived else ""),
                        "who": "coverage", **({"item": u["key"]} if u.get("key") else {}),     # the key `looked --item` answers
                        **({"untold": u["untold"], "untold_by": u.get("untold_by")} if u.get("untold") else {}),
                        **({"informed": True, "left_out": waived, "skip": "left out: " + "; ".join(_short(t, 200) for t in waived)} if waived else {}),
                        **asked.of("line", left_out=bool(waived), untold=u.get("untold"))})
    if with_comments:
        from . import commentwork
        cs = comments(slug, page)
        done["comment"] = sum(1 for c in cs if not c["open"])
        opn = [c for c in cs if c["open"]]
        try:
            opn = commentwork.with_states(slug, opn)
        except Exception:          # noqa: BLE001  (a comment without its state is still listed)
            pass
        for c in opn:
            st = c.get("state") or {}
            if st.get("kind") == "answered" and not c.get("queued"):
                state = "answered: read the answer, then close it"
            else:
                state = st.get("text") or ("waiting for an agent" if c.get("queued") else "saved, not sent to agents")
            b, level = _comment_where(c)
            t0_ = (c.get("targets") or [c])[0]
            entries.append({"kind": "comment", "key": f"comment|{slug}|{c['id']}", "id": c["id"], "ref": c.get("ref") or t0_.get("ref"),
                            "element": (_NAMES.get(c.get("ref")) or (None,))[0], "row": c.get("row"), "col": c.get("col"),
                            "label": _short(c.get("label"), 70) if c.get("label") else None, "column": c.get("column"), "value": c.get("value"),
                            "box": b, "at": level, "by": c.get("by"), "what": _sentence(html.unescape(c.get("text") or ""), 220),
                            "state": (st.get("kind") or ("waiting" if c.get("queued") else "saved")), "state_text": state,
                            "answers": len([a for a in c.get("answers") or [] if a.get("text")]), "targets": len(c.get("targets") or []) or 1,
                            # the latest answer in full: the card shows it where the comment is, with the way to close it
                            **({"answer": html.unescape(str(st.get("answer") or "")), "answer_by": st.get("by")} if st.get("kind") == "answered" and st.get("answer") else {}),
                            # the thread so far: answers and the reader's replies, in order
                            "thread": [{"by": a.get("by"), "text": html.unescape(str(a["text"])), "reply": bool(a.get("reply"))}
                                       for a in c.get("answers") or [] if a.get("text")],
                            **asked.of("comment", comment_state=st.get("kind") or ("waiting" if c.get("queued") else "saved"))})
    unit = _unit_open(slug, page)
    if unit:
        for e in entries:
            e.update(asked.unworked(e, unit))
    order = {k: i for i, k in enumerate(ATT_KINDS)}
    entries.sort(key=lambda e: (order[e["kind"]], (e.get("box") or [0, 1001])[1], (e.get("box") or [0])[0]))
    counts = {k: sum(1 for e in entries if e["kind"] == k and asked.work(e)) for k in ATT_KINDS}
    conf = {k: sum(1 for e in entries if e["kind"] == k and asked.confirm(e)) for k in ATT_KINDS}
    listed = entries + informed + restored + decided
    return {"slug": slug, "page": page, "entries": entries, "counts": counts, "total": sum(counts.values()),
            "confirm": conf, "confirm_total": sum(conf.values()),
            "waits": asked.count(listed), "groups": asked.groups(listed),
            "done": done, "decided": decided, "restored": restored, "for_information": informed, "placement": s.get("placement") is not False, "coverage": cov, "ms": round(1000 * (time.perf_counter() - t0))}


_TOCHECK: dict = {}          # slug -> {"sig", "pages", "done", "seen", "of"}: counted page by page in a thread of its own
_UNITS: dict = {}


def _unit_open(slug: str, page: int) -> tuple | None:
    from . import harness as _H
    try:
        sig = (_sig(_H.path(slug)), _sig(_H.log_path(slug)))
    except OSError:
        return None
    hit = _UNITS.get(slug)
    if not hit or hit[0] != sig:
        by: dict = {}
        try:
            _h, st, _n = _H.state(slug)
        except (lib.DigaError, KeyError, ValueError, TypeError):
            st = {}
        for uid, u in st.items():
            if u["unit"].get("kind") == "plan":
                continue
            for p in u["unit"].get("pages") or []:
                if u["state"] == "done":
                    by[p] = None
                elif p not in by:
                    by[p] = (uid, u["state"])
        hit = _UNITS[slug] = (sig, by)
    return hit[1].get(page)


def _tocheck_count(a: dict) -> int:
    return sum(1 for e in a["entries"] if asked.work(e))


def _tocheck_pages(slug: str, pages: list[int]) -> dict:
    out, gs, cf = {}, {}, {}
    for p in pages:
        try:
            a = attention(slug, p)
        except Exception:          # noqa: BLE001  (a page that cannot be listed counts nothing here; the page itself says why)
            continue
        n = _tocheck_count(a)
        if n:
            out[str(p)] = n
        m = sum(1 for e in a["entries"] if asked.confirm(e))
        if m:
            cf[str(p)] = m
        for g, x in (a.get("groups") or {}).items():
            gs[g] = gs.get(g, 0) + x["n"]
    return {"pages": out, "groups": gs, "confirm": cf}


def book_tocheck(slug: str, wait: bool = False) -> dict:
    """{pages: {pdf page: n}, total, pages_with, done, seen, of}: what waits for a person on each read page of the book, by the same
    list the page shows under "To check" (attention): not what the print itself gets wrong (misprints kept, notes on the print), not
    what waits for an agent, not what is restored or backed. A book of many pages takes a while the first time, so it is counted in
    a thread of its own and this answers at once with what is counted so far (`done` false; ask again); `wait` counts to the end.
    Kept while nothing in the book changes."""
    import threading
    slug = lib.source(slug)["slug"]
    sig = book_signature(slug)
    job = _TOCHECK.get(slug)
    if not job or job["sig"] != sig:
        todo = sorted({int(log.parent.parent.name) for log in _logs(slug)})
        job = _TOCHECK[slug] = {"sig": sig, "pages": {}, "groups": {}, "confirm": {}, "done": False, "seen": 0, "of": len(todo)}

        def run(job=job, todo=todo):
            # in the server, counted by the indexing process a few pages at a time (see _review_pool): counting is pure Python
            for i in range(0, len(todo), 8):
                if _TOCHECK.get(slug) is not job:          # the book changed meanwhile: a newer count has taken over
                    return
                part = todo[i:i + 8]
                got = _review_pool().submit(_tocheck_pages, slug, part).result() if _IN_SERVER[0] else _tocheck_pages(slug, part)
                job["pages"].update(got["pages"])
                job["confirm"].update(got["confirm"])
                for g, n in got["groups"].items():
                    job["groups"][g] = job["groups"].get(g, 0) + n
                job["seen"] += len(part)
            job["done"] = True
        t = threading.Thread(target=run, daemon=True)
        job["thread"] = t
        t.start()
    if wait:
        job["thread"].join()
    gs = dict(job["groups"])
    return {"slug": slug, "pages": dict(job["pages"]), "total": sum(job["pages"].values()), "pages_with": len(job["pages"]),
            "confirm_pages": dict(job["confirm"]), "confirm_total": sum(job["confirm"].values()),
            "groups": {g: {"waits_on": asked.GROUPS[g][0], "means": asked.GROUPS[g][1], "n": n} for g, n in sorted(gs.items())},
            "waits": {w: sum(n for g, n in gs.items() if asked.GROUPS[g][0] == w) for w in (asked.PERSON, asked.AGENT, asked.NOBODY)},
            "done": job["done"], "seen": job["seen"], "of": job["of"]}


def attention_placement(slug: str, page: int) -> dict:
    """The page's placement faults (pin.placement per element: cells with no box, boxes off the page, suspect boxes, pictures with no box,
    and boxes nobody reviewed), one entry per element and fault. Apart from `attention` because it reads the page's OCR words to size its
    characters: cached per element against its log, its boxes and the page's words."""
    import time
    t0 = time.perf_counter()
    s = lib.source(slug)
    slug = s["slug"]
    if s.get("placement") is False:
        return {"slug": slug, "page": page, "entries": [], "off": True, "ms": 0}
    els, scratch = _scratch_refs(slug, page)
    wsig = _sig(words.words_path(slug, page))
    vsig = _sig(pin.views_path(slug))
    memo: dict = {}
    out: list[dict] = []
    for log, sm in els:
        if sm["ref"] in scratch:
            continue
        el = _element(slug, log)
        sig = (_sig(log), _sig(pin.sidecar_path(el)), wsig, vsig)
        hit = _ATT_PL.get(str(log))
        if hit and hit[0] == sig:
            out += hit[1]
            continue
        es: list[dict] = []
        try:
            p = pin.placement(el, char=memo)
        except Exception:          # noqa: BLE001  (an element that cannot be measured is left out of this group)
            p = None
        if p and (p["pinned"] or p["missing"]):
            st = el.state()
            side = pin.load(el, st)
            cbox = {(c["row"], c["col"]): c["box"] for c in (side or {}).get("cells") or [] if c.get("box")}
            name, ref = _el_name(el, st), str(el.ref)

            def cells_of(items):
                ks = []
                for x in items:
                    m = re.match(r"([\w.-]+)/([\w.-]+)", str(x))
                    if m:
                        ks.append((m.group(1), m.group(2)))
                return ks
            for fault, what in (("missing", "{n} with no box on the scan"), ("off_page", "{n} with a box off the page"),
                                ("suspect", "{n} with a box that looks wrong"), ("pictures_missing", "{n} with pictures in the text not all boxed"),
                                ("pictures_off", "{n} picture box{es} off the ink")):
                items = p.get(fault) or []
                if not items:
                    continue
                ks = cells_of(items)
                bs = [cbox[k] for k in ks if k in cbox]
                n = len(items)
                es.append({"kind": "placement", "key": f"placement|{ref}|{fault}", "fault": fault, "ref": ref, "element": name,
                           "cells": [f"{r}|{c}" for r, c in ks][:60], "box": _hull(bs) if bs else sm.get("box"), "at": "cells" if bs else "element",
                           "what": what.format(n=f"{n} cell{'s' if n != 1 else ''}" if fault != "pictures_off" else n, es="es" if n != 1 else ""),
                           "detail": [str(x) for x in items[:6]], "n": n})
            if p["pinned"] and p["boxed"] and not p["reviewed"] and not p["stale"]:
                es.append({"kind": "placement", "key": f"placement|{ref}|unreviewed", "fault": "unreviewed", "ref": ref, "element": name,
                           "cells": [], "box": sm.get("box"), "at": "element", "n": p["boxed"],
                           "what": f"{p['boxed']} boxes nobody has reviewed on the scan yet" + ("" if p["viewed"] else " (nor looked at)")})
        _ATT_PL[str(log)] = (sig, es)
        out += es
    out.sort(key=lambda e: ((e.get("box") or [0, 1001])[1], (e.get("box") or [0])[0]))
    return {"slug": slug, "page": page, "entries": out, "ms": round(1000 * (time.perf_counter() - t0))}


def _on_cell(el, row, col) -> list[dict]:
    """The open doubts on this one figure. A doubt on its whole line (a shape check, a sum) is another question: a choice made for the
    figure does not answer it."""
    return [i for i in el.open_issues(row, col) if i.get("col") == col]


def settle_cell(slug: str, d: dict) -> dict:
    """A reviewer's decision on one figure, from the viewer (R48), recorded with dig-a's own element events:
    as_printed: the print reads what the table holds (its open doubts settled 'as printed'; with none open, one is raised and settled,
                so the figure counts as checked); fix: the print reads `value` (a correction, seen = value);
    use: take the suggested value for a held digit (a decision on its doubt; the held form stays as printed).
    `confidence: "low"` (R123.4) on any of them: the reviewer is not sure. Recorded with the answer, which then settles nothing: the cell
    stays a doubt for an agent or another person, with the reviewer's value as a candidate, never as evidence (see _low_answer)."""
    if d.get("line"):
        return settle_line(slug, d)
    ref = str(d.get("ref") or "")
    if not ref.startswith(slug + "/"):
        raise Bad("ref must be slug/p<page>/<element>")
    row, col, action = str(d.get("row") or ""), str(d.get("col") or ""), str(d.get("action") or "")
    value = str(d.get("value") if d.get("value") is not None else "").strip()
    by = str(d.get("by") or os.environ.get("DIGA_BY") or "viewer")
    conf = str(d.get("confidence") or "").strip().lower() or None
    if conf not in (None, LOW):
        raise Bad("confidence: 'low', or none")
    el = Element(lib.Ref.parse(ref)).must_exist()
    st = el.state()
    if conf and d.get("issue") and not col:
        iid = str(d["issue"])
        iss = st["issues"].get(iid)
        if not iss or not iss["open"] or iss.get("col"):
            raise Bad(f"{ref} has no open doubt {iid} on a line or the whole table")
        if action != "as_printed":
            raise Bad("a doubt on a line or a table is settled as_printed, or answered with a comment")
        try:
            el.decide(iid, "a reviewer looked at the print in the viewer: right as printed, they think, but not sure (low confidence): "
                           "a candidate, not evidence", by, evidence=["close-look"], confidence=LOW)
        except lib.DigaError as e:
            raise Bad(str(e))
        return {"ok": True, "low": True, "open": [iid]}
    if d.get("issue") and not col:          # a doubt on a whole line or table: a person looked and it is right as printed
        iid = str(d["issue"])
        iss = st["issues"].get(iid)
        if not iss or not iss["open"] or iss.get("col"):
            raise Bad(f"{ref} has no open doubt {iid} on a line or the whole table")
        if action != "as_printed":
            raise Bad("a doubt on a line or a table is settled as_printed, or answered with a comment")
        try:
            el.resolve(iid, "as printed", by, note="checked against the print in the viewer", evidence=["close-look"])
        except lib.DigaError as e:
            raise Bad(str(e))
        return {"ok": True, "settled": [iid]}
    if row not in st["rows"] or col not in st["rows"][row]:
        raise Bad(f"{ref} has no cell {row}/{col}")
    now = st["rows"][row][col]
    if conf:
        if action == "untold":
            raise Bad("'not told on this copy' is a sure answer: what the print shows, a ? where nobody can read a digit; not sure "
                      "of that, leave the doubt open")
        if action not in ("as_printed", "fix", "use"):
            raise Bad("action is as_printed, fix or use")
        try:
            return _low_answer(el, st, row, col, action, value, by, d)
        except lib.DigaError as e:
            raise Bad(str(e))
    try:
        if action == "as_printed":
            if value != now:
                raise Bad(f"the table now holds '{now}', not '{value}': look again")
            opn = _on_cell(el, row, col)
            if not opn:
                el.issue(row, col, f"a reviewer looked at the print in the viewer: it reads '{value}'", by, found_by="person",
                         why=["ocr-differs"] if d.get("ocr_differs") else None, again=True)
                opn = _on_cell(el, row, col)
            for i in opn:
                el.resolve(i["id"], "as printed", by, note="checked against the print in the viewer", seen=value, evidence=["close-look"])
            return {"ok": True, "settled": [i["id"] for i in opn], "value": now}
        if action == "untold":
            return _untold_answer(el, st, row, col, value, by, d)
        if action == "fix":
            if not value and d.get("nothing") and str(now or "").strip():
                ev = el.correct(row, col, "", by, "a reviewer read the print in the viewer: nothing is printed there", seen=None,
                                expect=str(d.get("expect", now)))
                return {"ok": True, "before": ev.get("before"), "value": "", "nothing": True, **_sums_after(el, by, row, col)}
            if not value:
                raise Bad("say what the print reads" + ("; where nothing is printed and the cell is blank, it is as printed" if d.get("nothing") else ""))
            ev = el.correct(row, col, value, by, "a reviewer read the print in the viewer", seen=value, expect=str(d.get("expect", now)))
            return {"ok": True, "before": ev.get("before"), "value": value, **_sums_after(el, by, row, col)}
        if action == "use":
            opn = _on_cell(el, row, col)
            if not opn or not value:
                raise Bad("no open doubt with a value to take here")
            # R122: the reviewer looked at the print and chose: their reading restores the held cell (settle evidence of kind person)
            looked = [person_claim(by, now, value)] if not str(now or "").strip() or settles.fits_print(now, value, numfmt.of(slug)) else None
            for i in opn:
                el.decide(i["id"], f"a reviewer takes {value} (the suggested value) in the viewer", by, use=value, evidence=["close-look"],
                          settles=looked)
            el.review_suggestion(row, col, "accepted", by)      # a person's answer: the doubt no longer waits for one (attention list)
            return {"ok": True, "decided": [i["id"] for i in opn], "use": value}
    except lib.DigaError as e:
        raise Bad(str(e))
    raise Bad("action is as_printed, fix, use or untold")


def _untold_answer(el: Element, st: dict, row: str, col: str, form: str, by: str, d: dict) -> dict:
    now = str(st["rows"][row][col] or "")
    if d.get("expect") is not None and str(d["expect"]) != now:
        raise Bad(f"the table now holds '{now}', not '{d['expect']}': look again")
    why = held_form_error(now, form, bool(d.get("count_differs")))
    if why:
        raise Bad(why)
    opn = _on_cell(el, row, col)
    if any(i.get("settles") and not is_person(i["settles"]) and _restored(el, st, i) for i in opn):
        raise Bad(f"{row}/{col} is restored from evidence dig-a checked: the print not showing the digit is what that restoration "
                  "says already; if the print shows another figure, fix it")
    prev = next((i for i in opn if i.get("use") not in (None, "") and str(i["use"]) != form), None)
    proposal = ({"use": str(prev["use"]), "by": prev.get("decided_by") or prev.get("by"), "decision": _short(prev.get("decision"), 200),
                 "issue": prev["id"]} if prev else None)
    before = None
    if form != now:
        ev = el.correct(row, col, form, by, "a reviewer looked at the print in the viewer: not told on this copy", seen=None, expect=now)
        before = ev.get("before")
    if not opn:
        el.issue(row, col, f"a reviewer looked at the print in the viewer: it cannot be told on this copy, '{form}'", by, found_by="person", again=True)
        opn = _on_cell(el, row, col)
    if proposal and (row, col) in el.state()["suggestions"]:
        el.review_suggestion(row, col, "rejected", by)
    note = str(d.get("note") or "").strip()[:200] or None
    claim = person_untold(by, form, form, note=note, proposal=proposal)
    if before is not None:
        claim["held"] = before
    for i in opn:
        el.decide(i["id"], "a reviewer looked at the print in the viewer: not told on this copy" + (f" ({note})" if note else ""), by,
                  use=form, evidence=["close-look"], settles=[claim])
    return {"ok": True, "untold": form, "before": before, "decided": [i["id"] for i in opn], "proposal": proposal}


LINE_ANSWERS = {"held": "the table holds it already: its words are in the cells of that line",
                "not_table": "it is no part of the table (printed apart from it, or not print)"}


def settle_line(slug: str, d: dict) -> dict:
    """R123.2: a reviewer's answer to a printed line the page's coverage says no part holds (the viewer's 'printed, not held' entry,
    `item` its key), when no doubt was raised for it: {page, line: KEY, answer: held | not_table, text?, held_by?: [PART/ROW[/COL]]}.
    A person's look at the print, recorded under their name in the book's answers (looked.jsonl, as `dig-a looked` records an agent's)
    with `person` the answer: the line leaves the list (coverage.answered) while the line is the same; a line that changes asks again.
    `held_by`, when given, is checked as an agent's is (the units must spell the line). Returns {ok, line, answer}."""
    from . import coverage as C, looked
    key, answer = str(d.get("line") or "").strip(), str(d.get("answer") or "").strip()
    if answer not in LINE_ANSWERS:
        raise Bad("answer: held (the table holds it already) or not_table (it is no part of the table)")
    try:
        page = int(d.get("page"))
    except (TypeError, ValueError):
        raise Bad("page: the pdf page the line is printed on")
    by = str(d.get("by") or os.environ.get("DIGA_BY") or "viewer")
    r = C.page(slug, page)
    u = next((x for x in C.answered(slug, r)[0] if x.get("key") == key), None)
    if u is None:
        raise Bad(f"no printed line {key} waits on pdf {page} now (answered, or the page changed): look at the list again")
    held_by = [str(x).strip() for x in d.get("held_by") or [] if str(x).strip()]
    if held_by:
        got = C.spelled_by(slug, page, u["text"], held_by)
        if not got["ok"]:
            raise Bad(f"{key}: {got['why']}")
    note = str(d.get("text") or "").strip()[:500]
    looked.add(slug, f"{slug}/p{page}", key, u["text"][:300], (note or LINE_ANSWERS[answer]), by,
               what=f"printed, not held: '{u['text'][:200]}'", person=answer, held_by=held_by)
    _COV.pop((slug, page), None)
    return {"ok": True, "line": key, "answer": answer}


LOW_SAID = {"as_printed": "it reads as printed, '{v}'", "fix": "it reads '{v}'", "use": "the suggested value {v} is right"}


def _low_answer(el: Element, st: dict, row: str, col: str, action: str, value: str, by: str, d: dict) -> dict:
    """R123.4: a reviewer's answer on a figure, marked as not sure. Settles nothing (R92: a value nobody is sure of is no evidence; R122:
    only a sure reading restores): every doubt open on the cell stays open, and the reviewer's value is kept as a candidate on it (the
    value to use meanwhile, with `confidence: low`), never as a person's reading (no settle of kind person, no 'accepted' suggestion).
    With no doubt open, one is raised under the reviewer's name so the cell is asked again.
      as_printed  the doubts stay open; the printed value is the candidate.
      fix         the correction is written (the reviewer saw the figure held is wrong: their reading replaces one they judged wrong,
                  with the event marked low), and a doubt is raised on the cell (what it held before, the candidate now) so it is not
                  counted as checked: a correction is a reading at the print, the doubt says it is not a sure one.
      use         the value is the candidate on the cell's doubts; the held form (`?`) stays.
    Returns {ok, low: true, open: [doubt ids], ...}."""
    now = st["rows"][row][col]
    if action == "as_printed" and value != now:
        raise Bad(f"the table now holds '{now}', not '{value}': look again")
    if action in ("fix", "use") and not value:
        raise Bad("say what the print reads" if action == "fix" else "no open doubt with a value to take here")
    if action == "use" and not _on_cell(el, row, col):
        raise Bad("no open doubt with a value to take here")
    out: dict = {"ok": True, "low": True}
    if action == "fix":
        ev = el.correct(row, col, value, by, "a reviewer's low-confidence reading of the print in the viewer", seen=None,
                        expect=str(d.get("expect", now)), confidence=LOW)
        out.update(before=ev.get("before"), value=value, **_sums_after(el, by, row, col))
    said = LOW_SAID[action].format(v=value)
    reason = (f"a reviewer looked at the print in the viewer and thinks {said}, but is not sure (low confidence)"
              + (f"; the cell held '{now}' before" if action == "fix" else "") + ": look at the print again")
    if not _on_cell(el, row, col):
        el.issue(row, col, reason, by, found_by="person", detail={"candidate": value, "held_before": now, "confidence": LOW},
                 evidence=["close-look"], confidence=LOW, again=True)
    opn = _on_cell(el, row, col)
    decision = f"a reviewer reads {value} at the print in the viewer, not sure of it (low confidence): a candidate, not evidence"
    for i in opn:
        el.decide(i["id"], decision, by, use=value, evidence=["close-look"], confidence=LOW)
    out["open"] = [i["id"] for i in opn]
    if action == "use":
        out["use"] = value
    return out


def _sums_after(el: Element, by: str, row: str | None = None, col: str | None = None) -> dict:
    """After a figure was corrected in the viewer: the sum doubts of the table that the correction closes are closed ("closes now",
    as `dig-a check` does), so the one who found the misread line among a total's possible causes is not asked about the total
    again; and those still off are named. {closed: [{id, row, col, value}], still_off: [{id, row, col, value}]}"""
    from . import checks
    try:
        st = el.state()
        src = lib.source(el.ref.slug)
        rels = checks.table_sums(st, numfmt.of(el.ref.slug, el.ref), src.get("sum_tolerance"))
    except Exception:          # noqa: BLE001  (the correction stands whatever the sums say)
        return {}
    bad = {(b["row"], b["col"]) for r in rels for b in r["bad"] + (r.get("rate") or [])}      # a yield is no sum: never "closes now"
    out = {"closed": [], "still_off": []}
    for i in el.open_issues():
        if i.get("found_by") != "check:sum" or not i.get("row") or not i.get("col") or held_by_restoring(st, i):
            continue        # a doubt restoring its held cell (R82) stays: the sum holds with its value to use, not with the print
        if last_doubt_of_held(el, i):
            continue        # a figure still held with ? keeps its last doubt, as `dig-a check` keeps it
        it = {"id": i["id"], "row": i["row"], "col": i["col"], "value": (st["rows"].get(i["row"]) or {}).get(i["col"])}
        if (i["row"], i["col"]) in bad:
            out["still_off"].append(it)
        else:
            el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the arithmetic that raised this holds (a figure was corrected in the viewer)")
            out["closed"].append(it)
    # what the value just entered disagrees with: a rate the table prints (a duty at 7 per cent of the value beside it). Said at the
    # moment it happens, so a slip of the hand, or a reading the page's own arithmetic speaks against, is seen (Mappas pdf 72 r063)
    try:
        fmt = numfmt.of(el.ref.slug, el.ref)
        heads = {c["id"]: (c.get("name") or c["id"]) for c in st["columns"]}
        for rel in checks.rate_relations(st, fmt, repeats.of(el, st)):
            if col not in (rel["base"], rel["col"]):
                continue
            w = next((w for w in rel["rows"] if w["row"] == row), None)
            if w and abs(w["off"]) > 1.0000001:
                pct = f"{w['rate'] * 100:g}"
                out.setdefault("against", []).append({
                    "rate": pct, "base": st["rows"][row].get(rel["base"]), "base_col": heads[rel["base"]], "col": heads[rel["col"]],
                    "printed": st["rows"][row].get(rel["col"]), "expected": round(w["expected"]), "off": round(w["off"]),
                    "holds": rel["holds"], "of": rel["of"]})
    except Exception:          # noqa: BLE001
        pass
    return out


def _named_values(printed: str, texts: list, fmt) -> list[str]:
    """The figures an agent names in a doubt's own words that the cell could read (R90: 'the agent did suggest … 66 but didnt offer
    that as an option'): written in the book's format, not the value in the cell, and fitting what the cell shows (each ? one
    character the print does not show; a cell with no ? takes figures of its own length). In the order they are named."""
    out: list[str] = []
    printed = str(printed or "").strip()
    if not printed or not any(ch.isdigit() for ch in printed):
        return out
    for t in texts:
        for tok in re.findall(r"[\d][\d.,:$'’ ]*[\d]|\d", str(t or "")):
            tok = tok.strip(" .,")
            if tok == printed or tok in out or numfmt.value(tok, fmt) is None:
                continue
            if "?" in printed:
                ok = settles.fits_print(printed, tok, fmt)
            else:
                ok = len(tok) == len(printed) and sum(a != b for a, b in zip(tok, printed)) <= 2 and re.sub(r"\d", "0", tok) == re.sub(r"\d", "0", printed)
            if ok:
                out.append(tok)
    return out[:4]


def print_note(slug: str, d: dict) -> dict:
    """A note on what the print shows where it does not agree with itself (R83), from the viewer: on a cell, a line or the whole table,
    with the other cells it involves (`cells`: 'rNNN/col' of the same table, 'pN/part/rNNN/col' of another). It is part of the table's
    record (an element note, `about: print`), not a message to an agent. `withdraw`: the note's number, to take it back."""
    ref = str(d.get("ref") or "")
    if not ref.startswith(slug + "/"):
        raise Bad("ref must be slug/p<page>/<element>")
    by = str(d.get("by") or os.environ.get("DIGA_BY") or "viewer")
    if not _NAME.fullmatch(by):
        raise Bad(_bad_name(by))
    el = Element(lib.Ref.parse(ref)).must_exist()
    st = el.state()
    if d.get("withdraw"):
        n = int(d["withdraw"])
        if not any(x["n"] == n and x.get("about") == "print" for x in st.get("notes") or []):
            raise Bad(f"{ref} has no note on the print n{n}")
        el._append("note", by, row=None, col=None, text=f"withdraws note n{n}", withdraws=n)
        return {"ok": True, "withdrawn": n}
    text = str(d.get("text") or "").strip()
    if not text:
        raise Bad("a note needs some text")
    row, col = (str(d.get("row")) if d.get("row") else None), (str(d.get("col")) if d.get("col") else None)
    if row and row not in st["rows"]:
        raise Bad(f"{ref} has no line {row}")
    if col and (not row or col not in st["rows"][row]):
        raise Bad(f"{ref} has no cell {row}/{col}")
    from . import cite
    try:
        cites = cite.parse_many(el.ref, st, [str(c) for c in d.get("cells") or [] if c])
        ev = el.note(row, col, text[:4000], by, cites=cites or None, about="print")
    except lib.DigaError as e:
        raise Bad(str(e))
    return {"ok": True, "n": ev["n"]}


def route_post(path: str, d: dict):
    """(content type, body) for a POST: comments, and a reviewer's decision on a figure (R48)."""
    if not isinstance(d, dict):
        raise Bad("send a JSON object")
    slug = _slug({"slug": [str(d.get("slug") or "")]})
    if path in ("/api/settle", "/api/note"):         # R83: a note on the print, written in the viewer
        got = settle_cell(slug, d) if path == "/api/settle" else print_note(slug, d)
        if _IN_SERVER[0]:
            after_answer(slug, d)
        return "json", got
    if path == "/api/comment":
        return "json", add_comment(slug, d)
    if path == "/api/comment/answer":
        return "json", answer_comment(slug, str(d.get("id") or ""), d.get("text"),
                                      str(d.get("by") or os.environ.get("DIGA_BY") or "viewer"), str(d.get("event") or "answer"),
                                      reply=bool(d.get("reply")))
    raise Bad("not found", 404)


_AFTER: dict = {"pending": {}, "busy": set(), "lock": threading.Lock()}


def _page_of(d: dict) -> int | None:
    m = re.match(r"[\w.-]+/p(\d+)/", str(d.get("ref") or ""))
    if m:
        return int(m.group(1))
    return d["page"] if isinstance(d.get("page"), int) else None


def after_answer(slug: str, d: dict, run=None) -> None:
    page = _page_of(d)
    if page is None:
        return
    who = str(d.get("by") or os.environ.get("DIGA_BY") or "viewer")
    with _AFTER["lock"]:
        _AFTER["pending"].setdefault(slug, {})[page] = who
        if slug in _AFTER["busy"]:
            return
        _AFTER["busy"].add(slug)
    threading.Thread(target=_after_drain, args=(slug, run or _recheck_pages), daemon=True).start()


def _after_drain(slug: str, run) -> None:
    while True:
        with _AFTER["lock"]:
            got = _AFTER["pending"].pop(slug, None)
            if not got:
                _AFTER["busy"].discard(slug)
                return
        try:
            run(slug, sorted(got), f"a person's answer in the viewer ({', '.join(sorted(set(got.values())))})")
        except Exception as e:          # noqa: BLE001
            print(f"dig-a viewer: the hand-in check after an answer on {slug} could not run: {type(e).__name__}: {e}", flush=True)


def _recheck_pages(slug: str, pages: list, after: str) -> None:
    import subprocess
    out = subprocess.run([sys.executable, "-m", "diga", "harness", "recheck", slug, "--pages", ",".join(map(str, pages)), "--after", after],
                         capture_output=True, text=True, timeout=3600)
    for line in (out.stdout or "").splitlines():
        if line.startswith(slug) or "owes a refresh" in line:
            print(f"dig-a viewer: {line}", flush=True)


# ---- cost (R39): what each unit cost, from library/sources/<book>/costs.jsonl as `dig-a cost` last wrote it ----------

def costs(slug: str) -> dict:
    """cost.viewer_json plus what the panel shows at a glance: the weekly-limit share with its range, $ per page, and the
    overhead's part. Read only; an empty answer when nothing was measured for the book."""
    from . import cost
    import statistics
    d = cost.viewer_json(slug)
    done = [r for r in d["units"] if r.get("status") == "done"]
    sp = [r.get("subscription_pct") or {} for r in done]
    pages = sum(len(r.get("pages") or []) for r in done)
    over = sum(sum((r.get("overhead_usd") or {}).values()) for r in done)
    unit_usd = sum(r.get("usd") or 0 for r in done)
    return {**d, "slug": slug, "pages_done": pages, "per_page_usd": d["usd"] / pages if pages else None,
            "unit_usd": unit_usd, "overhead_usd": over,
            "week": {"pct": sum(x.get("pct", 0) for x in sp), "lo": sum(x.get("lo", 0) for x in sp), "hi": sum(x.get("hi", 0) for x in sp),
                     "borrowed": any(x.get("borrowed") for x in sp), "unknown": sum(1 for r in done if not r.get("subscription_pct"))},
            "median_wall_s": statistics.median([r["wall_s"] for r in done]) if done else None}


# ---- the server -----------------------------------------------------------------------------

class Bad(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _slug(q) -> str:
    v = (q.get("slug") or [""])[0]
    if not re.fullmatch(r"[\w.-]+", v):
        raise Bad("slug missing or malformed")
    try:
        return lib.source(v)["slug"]
    except lib.DigaError as e:
        raise Bad(str(e), 404)


def _int(q, name, default=None) -> int:
    try:
        return int((q.get(name) or [default])[0])
    except (TypeError, ValueError):
        raise Bad(f"{name} must be a whole number")


def _page_no(q, slug) -> int:
    p = _int(q, "page")
    n = lib.source(slug)["pdf_pages"]
    if not 1 <= p <= n:
        raise Bad(f"pdf page {p} is outside 1..{n}", 404)
    return p


def _box(q):
    v = (q.get("box") or [""])[0]
    if not v:
        return None
    try:
        b = [float(x) for x in v.split(",")]
    except ValueError:
        raise Bad("box must be x0,y0,x1,y1 in permille")
    if len(b) != 4 or not (0 <= b[0] < b[2] <= 1000 and 0 <= b[1] < b[3] <= 1000):
        raise Bad("box must be x0,y0,x1,y1 in permille, inside 0..1000, with x0<x1 and y0<y1")
    return b


def route(path: str, q: dict):
    """(content type, bytes) for a GET."""
    if path == "/":
        return "text/html; charset=utf-8", page_html().encode("utf-8")
    if path == "/favicon.ico":
        return "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect x="3" y="2" width="10" height="12" fill="#9a3412"/></svg>'
    if path == "/api/books":
        return "json", {"books": books()}
    if path == "/api/book":
        return "json", book(_slug(q))
    if path == "/api/costs":        # R39: per unit and per book, from costs.jsonl
        return "json", costs(_slug(q))
    if path == "/api/sig":
        return "json", {"sig": book_signature(_slug(q)), "ui": _ui_sig()}
    if path == "/api/page":
        slug = _slug(q)
        return "json", page_view(slug, _page_no(q, slug))
    if path == "/api/element":
        slug = _slug(q)
        ref = (q.get("ref") or [""])[0]
        if not ref.startswith(slug + "/"):
            raise Bad("ref must be slug/p<page>/<element>")
        try:
            up = (q.get("upto") or [""])[0]
            return "json", element_view(ref, (q.get("reading") or [None])[0], upto=int(up) if up.isdigit() else None)
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    if path == "/api/answer":       # R55: one answer with its cites resolved (text, label, box), polygon and area check, staleness
        from . import ask
        try:
            return "json", ask.view((q.get("id") or [""])[0])
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    if path == "/api/answers":      # R55: every answer, one line each
        from . import ask
        return "json", {"answers": [{"id": x["id"], "question": x["question"], "summary": x.get("summary") or "", "at": x["at"],
                                     "records": x.get("records") or [], "stale": bool(ask.stale(x)), "versions": x.get("versions", 1)}
                                    for x in ask.answers().values()]}
    if path == "/api/timeline":     # the element's history as steps (timeline.py)
        slug = _slug(q)
        ref = (q.get("ref") or [""])[0]
        if not ref.startswith(slug + "/"):
            raise Bad("ref must be slug/p<page>/<element>")
        from . import timeline
        try:
            return "json", timeline.steps(ref)
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    if path == "/api/rows":
        slug = _slug(q)
        ref = (q.get("ref") or [""])[0]
        if not ref.startswith(slug + "/"):
            raise Bad("ref must be slug/p<page>/<element>")
        try:
            return "json", rows_placed(ref)
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    if path == "/api/cells":
        slug = _slug(q)
        ref = (q.get("ref") or [""])[0]
        if not ref.startswith(slug + "/"):
            raise Bad("ref must be slug/p<page>/<element>")
        try:
            return "json", cells_view(ref)
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    if path == "/api/digits":       # R84: the page's own well-printed digits, to compare a hard one with
        slug = _slug(q)
        n = _page_no(q, slug)
        key = (slug, n, book_signature(slug))
        if key not in _DIGITS:
            _DIGITS.clear()
            _DIGITS[key] = pin.digit_samples(slug, n)
        return "json", {"slug": slug, "page": n, "digits": _DIGITS[key]}
    if path == "/api/coverage":
        slug = _slug(q)
        return "json", coverage(slug, _page_no(q, slug))
    if path == "/api/attention":    # the page's "Needs attention" list (with its coverage); part=placement: the box faults, asked for after
        slug = _slug(q)
        n = _page_no(q, slug)
        return "json", attention_placement(slug, n) if (q.get("part") or [""])[0] == "placement" else attention(slug, n)
    if path == "/api/tocheck":      # what waits for a person on every page of the book, counted as the page's own list counts it
        return "json", book_tocheck(_slug(q))
    if path == "/api/reasons":      # R45: the reason codes (label, icon, group, colour) the review items and doubts carry
        return "json", reasons.api()
    if path == "/api/review":
        kind = (q.get("kind") or [""])[0] or None
        return "json", review(kind, _slug(q) if q.get("slug") else None)
    if path == "/api/comments":     # R63: each comment with its state (saved, waiting, working, answered, needs the coordinator)
        from . import commentwork
        slug = _slug(q)
        return "json", {"comments": commentwork.with_states(slug, comments(slug, _page_no(q, slug) if q.get("page") else None)),
                        "worker": commentwork.worker_status()}
    if path == "/api/map":         # R38: the map on a pdf page (polygons, legend, georeference, checks, AI layers); read only
        slug = _slug(q)
        return "json", mapview.map_view(slug, _page_no(q, slug))
    if path == "/api/map/modern":  # Natural Earth warped onto the scan through the inverse georeference
        slug = _slug(q)
        return "json", mapview.modern(slug, _page_no(q, slug))
    if path == "/mapimg":           # an overlay picture the map trial drew (overlay*.jpg beside the map)
        slug = _slug(q)
        f = mapview.overlay_path(slug, _page_no(q, slug), (q.get("name") or [""])[0])
        if not f:
            raise Bad("no such overlay", 404)
        return "jpeg", f.read_bytes()
    if path == "/img":
        slug = _slug(q)
        page = _page_no(q, slug)
        dpi = _int(q, "dpi") if q.get("dpi") else None
        width = _int(q, "w") if q.get("w") else None
        try:
            return "jpeg", image(slug, page, _box(q), width, dpi).read_bytes()
        except lib.DigaError as e:
            raise Bad(str(e), 404)
    raise Bad("not found", 404)


def handler():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, data: bytes, kind: str, cache: str = "no-store"):
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.send_header("cache-control", cache)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            _LAST_ASKED[0] = time.time()
            try:
                kind, body = route(u.path, parse_qs(u.query))
            except Bad as e:
                return self._send(e.code, json.dumps({"error": str(e)}).encode(), "application/json")
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:      # a half-written file while an agent works: say so, the page asks again
                return self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")
            if kind == "json":
                self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            elif kind == "jpeg":
                self._send(200, body, "image/jpeg", "max-age=3600")
            else:
                self._send(200, body, kind)

        def do_POST(self):
            """What route_post records (comments, notes, decisions). JSON bodies, from this page only: a form on another site cannot send JSON without a
            preflight this server never answers, and the Origin, when sent, must be this server."""
            o = self.headers.get("origin")
            if o and urlparse(o).netloc != self.headers.get("host"):
                return self._send(403, b'{"error": "other origin"}', "application/json")
            if not (self.headers.get("content-type") or "").startswith("application/json"):
                return self._send(415, b'{"error": "send application/json"}', "application/json")
            n = int(self.headers.get("content-length") or 0)
            if n > 65536:
                return self._send(413, b'{"error": "too large"}', "application/json")
            try:
                kind, body = route_post(urlparse(self.path).path, json.loads(self.rfile.read(n) or b"{}"))
            except Bad as e:
                return self._send(e.code, json.dumps({"error": str(e)}).encode(), "application/json")
            except ValueError:
                return self._send(400, b'{"error": "not JSON"}', "application/json")
            except Exception as e:
                return self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")
            self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    return Handler


def serve(port: int = 8770, host: str = "127.0.0.1", agents: bool = False):
    import signal
    # the command line lets SIGPIPE kill the process (right for `dig-a ... | head`); a server must not die when a browser
    # closes a connection mid-reply (a reload): the write then fails with BrokenPipeError in that one request instead
    if hasattr(signal, "SIGPIPE"):               # Windows has no SIGPIPE: there a closed connection only raises in that request
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    srv = ThreadingHTTPServer((host, port), handler())
    srv.daemon_threads = True
    _IN_SERVER[0] = True
    sys.setswitchinterval(0.001)       # a request that reads many files waits less for the lock behind one that computes
    import faulthandler
    import signal
    faulthandler.register(signal.SIGUSR1, all_threads=True)      # `kill -USR1 PID`: every thread's stack in the log, to see what is slow
    threading.Thread(target=warm_review, daemon=True).start()
    threading.Thread(target=_watch_code, args=(srv,), daemon=True).start()
    if agents:                 # R63: comments sent to agents start runs from here (the same loop as `dig-a comments --work`)
        from . import commentwork
        commentwork.start_thread(say=lambda *m: print("dig-a viewer:", *m, flush=True))
    print(f"dig-a viewer: http://{host}:{port}/   (comments, notes and decisions on figures are recorded; Ctrl-C to stop; only this computer can reach it)"
          + ("; comments sent to agents start runs (--agents)" if agents else ""), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
