"""Zero-leakage dataset & benchmark builder from dig-a's historical library.

Splits strictly by ENTIRE BOOK so validation and test books are 100% unseen
during training (different centuries, languages, fonts, layouts, and scanners).

Builds four modular datasets under ``out_dir``:
1. ``benchmark_test/``: Locked held-out test suite across 4 completely unseen
   books (IIA 1938-39, Censo Ejidal MX 1935, TDC FR 1847-56, Anuario ES 1908)
   plus external Dutch 1849 Census (``volkstelling-nl-1849-fri``), paired with
   clean archival scans, realistic bad phone-photo renders, and extreme
   degradations, PLUS recorded legacy VLM readings for apples-to-apples scoring.
2. ``restoration/``: High-res 512x512 archival scan patches + donor bleed pages
   for training DigaRestoreNet.
3. ``cell_crops/``: 200k+ verified 300-DPI cell crops from pin.json (heavily
   oversampling the 51k+ verified hard corrections and footnote-keyed cells)
   for training DigaCellNet (and 10k held-out unseen-book test crops).
4. ``vlm_sft/``: Multi-task grounded faithful extraction dataset (full tables
   clean + phone-photo with homography-mapped row/col boxes, high-res bands,
   faithful running text, and 400-DPI hard-correction zoom-arbitration crops)
   for fine-tuning DigaVLM on A100.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 compatibility
    import tomli as tomllib  # type: ignore[no-redef]

import cv2
import numpy as np
from PIL import Image
import pymupdf

from .degrade import degrade_page, map_box_permille
from .format import (
    ARBITRATE_PROMPT,
    BLOCKS_PROMPT,
    STRUCTURE_PROMPT,
    TABLE_PROMPT,
    TEXT_PROMPT,
    build_structure_prompt,
    encode_blocks,
    encode_structure,
    serialize_table,
    serialize_text,
)
try:
    from .metrics import has_footnote_key, is_figure_cell
except ModuleNotFoundError:  # lean .venv without rapidfuzz
    _KEY_RE = re.compile(
        r"(?:\^[^^\s]{1,6}\^|\([a-z]\)|(?<!\d)\d{1,2}\)|(?<!\w)[a-z]\)|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡§]+\)?)"
    )

    def has_footnote_key(val: str) -> bool:
        return bool(_KEY_RE.search(val or ""))

    def is_figure_cell(val: str) -> bool:
        s = (val or "").strip()
        if not s:
            return False
        digits = sum(c.isdigit() for c in s)
        letters = sum(c.isalpha() for c in s)
        return digits > 0 and digits >= letters

SPLITS_TOML = Path(__file__).resolve().parent / "splits.toml"


def load_splits_config(path: Path | None = None) -> dict[str, Any]:
    """Load the immutable split lock registry from splits.toml."""
    cfg_path = path or SPLITS_TOML
    return tomllib.loads(cfg_path.read_text(encoding="utf-8"))


_SPLITS_CFG = load_splits_config()

# Strictly disjoint BOOK-LEVEL splits (kept for backward compatibility; builders call resolve_splits())
TRAIN_BOOKS = [
    "fao-crops-1949",
    "fao-crops-1952",
    "fao-crops-1953",
    "fao-crops-1955",
    "fao-crops-1960",
    "indisch-verslag-1940",
    "tabgencom-fr-1928-p1",
    "tdc-fr-1867-1876-p1",
    "anuario-es-1932",
    "anuario-es-1943",
    "mulhall-dictionary-1899",
    "mulhall-dictionary-1903",
    "mappas-brasil-1841-42",
    "crockett-trig-1896",
    "ziyuan-2012",
]

VAL_BOOKS: list[str] = list(_SPLITS_CFG.get("locked_val") or [])

TEST_BOOKS: list[str] = list(_SPLITS_CFG.get("locked_test") or [])

PRE_HARNESS_ALLOW: frozenset[str] = frozenset(_SPLITS_CFG.get("pre_harness_allow") or [])

# Pages specifically benchmarked in docs/readers.md for iia-1938-39
DOCS_BENCHMARK_IIA_PAGES = [302, 303, 304, 305, 328, 329, 372, 373, 384, 385, 386, 387]

_VALID_PIN_STATUS = frozenset({"traced", "text", "near", "dash", "blank", "wider", "ink"})
_TRUSTED_PIN_HOW = frozenset({"reading", "agent"})


def _is_valid_cell_pin(status: str, how: str) -> bool:
    """Accept traced/valid pin statuses AND explicit agent/reading pinbox overrides (even if status=='no_token')."""
    return (how in _TRUSTED_PIN_HOW) or (status in _VALID_PIN_STATUS)


def _source_sha256(lib_root: Path, slug: str) -> str | None:
    sj = lib_root / "sources" / slug / "source.json"
    if not sj.exists():
        return None
    try:
        sha = str(json.loads(sj.read_text()).get("sha256") or "").strip().lower()
        return sha or None
    except Exception:
        return None


def is_book_harness_allowed(
    lib_root: Path,
    slug: str,
    pre_harness_allow: set[str] | frozenset[str] | None = None,
) -> bool:
    """Return True if book has harness.toml or is allow-listed in pre_harness_allow."""
    allow = PRE_HARNESS_ALLOW if pre_harness_allow is None else pre_harness_allow
    return (lib_root / "sources" / slug / "harness.toml").exists() or slug in allow


def accepted_pages(
    lib_root: Path,
    slug: str,
    pre_harness_allow: set[str] | frozenset[str] | None = None,
) -> set[int] | None:
    """Return the set of accepted 1-based page numbers for ``slug``, or ``None`` if all pages are eligible.

    - Books with a ``harness.toml`` declaring ``[[unit]]`` entries restrict harvesting strictly
      to pages belonging to units whose final state in ``harness-log.jsonl`` is ``done``.
    - Minimal ``harness.toml`` files without ``[[unit]]`` entries or allow-listed pre-harness
      books without ``harness.toml`` return ``None`` (all pages eligible).
    - Unlisted books without ``harness.toml`` return an empty set.
    """
    allow = PRE_HARNESS_ALLOW if pre_harness_allow is None else pre_harness_allow
    sdir = lib_root / "sources" / slug
    hpath = sdir / "harness.toml"
    if not hpath.exists():
        return None if slug in allow else set()
    try:
        cfg = tomllib.loads(hpath.read_text(encoding="utf-8"))
    except Exception:
        return set()
    units = cfg.get("unit") or []
    if not units:
        return None
    ustate: dict[str, str] = {
        str(u["id"]): ("done" if u.get("settled_by") else "todo")
        for u in units
        if isinstance(u, dict) and u.get("id")
    }
    log_path = sdir / "harness-log.jsonl"
    if log_path.exists():
        try:
            for raw in log_path.read_text(encoding="utf-8").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                ev = json.loads(raw)
                uid = str(ev.get("unit") or "")
                if uid not in ustate:
                    continue
                kind = ev.get("event")
                if kind == "claimed":
                    ustate[uid] = "claimed"
                elif kind == "done":
                    ustate[uid] = "done"
                elif kind in ("rejected", "released"):
                    ustate[uid] = "todo"
        except Exception:
            pass
    done_pages: set[int] = set()
    for u in units:
        if not isinstance(u, dict) or not u.get("id"):
            continue
        if ustate.get(str(u["id"])) == "done":
            for p in u.get("pages") or []:
                try:
                    done_pages.add(int(p))
                except (TypeError, ValueError):
                    continue
    return done_pages


def resolve_splits(
    lib_root: Path,
    *,
    splits_path: Path | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Resolve (train, val, test) book splits from splits.toml with zero-leakage assertions.

    - ``locked_test`` and ``locked_val`` are permanently locked.
    - ``edition_groups`` bind companion scans (e.g. mulhall-dictionary-1903 -> mulhall-dictionary-1899)
      so different scans of the same edition can never straddle splits.
    - Any other book directory under ``lib_root / "sources"`` auto-discovers into ``train``.
    - Hard-asserts zero slug overlap, zero edition-group overlap, and zero PDF ``sha256`` overlap
      across ``(train, val, test)`` before harvesting a single crop.
    """
    cfg = load_splits_config(splits_path)
    locked_test = list(cfg.get("locked_test") or [])
    locked_val = list(cfg.get("locked_val") or [])
    edition_groups: dict[str, str] = {
        str(k): str(v) for k, v in (cfg.get("edition_groups") or {}).items()
    }

    def _canonical_edition(slug: str) -> str:
        cur = slug
        seen: set[str] = set()
        while cur in edition_groups and cur not in seen:
            seen.add(cur)
            cur = edition_groups[cur]
        return cur

    locked_test_set = set(locked_test)
    locked_val_set = set(locked_val)
    assert not (locked_test_set & locked_val_set), (
        f"Slug overlap in splits.toml between locked_val and locked_test: "
        f"{sorted(locked_test_set & locked_val_set)}"
    )

    locked_test_ed = {_canonical_edition(s) for s in locked_test}
    locked_val_ed = {_canonical_edition(s) for s in locked_val}
    assert not (locked_test_ed & locked_val_ed), (
        f"Edition-group overlap between locked_val and locked_test: "
        f"{sorted(locked_test_ed & locked_val_ed)}"
    )

    train: list[str] = []
    val: list[str] = list(locked_val)
    test: list[str] = list(locked_test)
    slug_sha: dict[str, str] = {}

    sources_dir = lib_root / "sources"
    discovered: list[str] = []
    if sources_dir.exists():
        discovered = sorted(
            d.name for d in sources_dir.iterdir() if d.is_dir() and not d.name.startswith(".")
        )

    for slug in discovered:
        sha = _source_sha256(lib_root, slug)
        if sha:
            slug_sha[slug] = sha
        canon = _canonical_edition(slug)
        if slug in locked_test_set or canon in locked_test_ed:
            if slug not in test:
                test.append(slug)
        elif slug in locked_val_set or canon in locked_val_ed:
            if slug not in val:
                val.append(slug)
        else:
            train.append(slug)

    # Also resolve sha256 for any locked slugs present on disk
    for slug in (*val, *test):
        if slug not in slug_sha:
            sha = _source_sha256(lib_root, slug)
            if sha:
                slug_sha[slug] = sha

    # Hard leakage invariants: zero slug, edition-group, or PDF sha256 overlap
    train_set, val_set, test_set = set(train), set(val), set(test)
    assert not (train_set & val_set), f"Slug overlap between train and val: {sorted(train_set & val_set)}"
    assert not (train_set & test_set), f"Slug overlap between train and test: {sorted(train_set & test_set)}"
    assert not (val_set & test_set), f"Slug overlap between val and test: {sorted(val_set & test_set)}"

    train_ed = {_canonical_edition(s) for s in train}
    val_ed = {_canonical_edition(s) for s in val}
    test_ed = {_canonical_edition(s) for s in test}
    assert not (train_ed & val_ed), f"Edition-group overlap between train and val: {sorted(train_ed & val_ed)}"
    assert not (train_ed & test_ed), f"Edition-group overlap between train and test: {sorted(train_ed & test_ed)}"
    assert not (val_ed & test_ed), f"Edition-group overlap between val and test: {sorted(val_ed & test_ed)}"

    train_shas = {slug_sha[s] for s in train if s in slug_sha}
    val_shas = {slug_sha[s] for s in val if s in slug_sha}
    test_shas = {slug_sha[s] for s in test if s in slug_sha}
    assert not (train_shas & test_shas), (
        f"PDF sha256 leakage between train and test: {sorted(train_shas & test_shas)}"
    )
    assert not (train_shas & val_shas), (
        f"PDF sha256 leakage between train and val: {sorted(train_shas & val_shas)}"
    )
    assert not (val_shas & test_shas), (
        f"PDF sha256 leakage between val and test: {sorted(val_shas & test_shas)}"
    )

    return train, val, test


def _load_source_pdf(lib_root: Path, slug: str) -> Path | None:
    sj = lib_root / "sources" / slug / "source.json"
    if not sj.exists():
        return None
    meta = json.loads(sj.read_text())
    sha = meta.get("sha256", "")
    if sha:
        p = lib_root / "blobs" / f"{sha}.pdf"
        if p.exists():
            return p
    return None


def _render_pdf_page(doc: pymupdf.Document, page_1based: int, dpi: int) -> Image.Image:
    page = doc[page_1based - 1]
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _crop_permille(img: Image.Image, box_pm: list[float]) -> Image.Image:
    w, h = img.size
    x0 = max(0, min(w - 1, int(math.floor(box_pm[0] * w / 1000.0))))
    y0 = max(0, min(h - 1, int(math.floor(box_pm[1] * h / 1000.0))))
    x1 = max(x0 + 1, min(w, int(math.ceil(box_pm[2] * w / 1000.0))))
    y1 = max(y0 + 1, min(h, int(math.ceil(box_pm[3] * h / 1000.0))))
    return img.crop((x0, y0, x1, y1))


_NOTE_KEY_RE = re.compile(
    r"footnote\s+key\s+['\"`]([^'\"`\s]{1,8})['\"`]\s+(?:printed\s+)?(before|after)",
    re.IGNORECASE,
)


def _reattach_note_footnote_keys(
    rows_list: list[list[str]],
    row_ids: list[str],
    col_ids: list[str],
    events: list[dict[str, Any]],
) -> None:
    """Re-attach printed footnote keys recorded on note events when st['rows'] stores bare figures.

    Some books store inline figure footnote keys (e.g. '4)' before '4358') as separate `note`
    events while stripping them from the settled cell string. Re-attaching them in SFT targets
    teaches DigaVLM to keep printed footnote keys directly in its single-pass GFT output.
    """
    rid_to_i = {rid: i for i, rid in enumerate(row_ids)}
    cid_to_i = {cid: i for i, cid in enumerate(col_ids)}
    for ev in events:
        if ev.get("event") != "note" or not ev.get("row") or not ev.get("col"):
            continue
        ri = rid_to_i.get(str(ev["row"]))
        ci = cid_to_i.get(str(ev["col"]))
        if ri is None or ci is None:
            continue
        val = rows_list[ri][ci].strip()
        if not val or has_footnote_key(val):
            continue
        txt = str(ev.get("text") or ev.get("note") or "")
        m = _NOTE_KEY_RE.search(txt)
        if not m:
            continue
        key, pos = m.group(1).strip(), m.group(2).lower()
        if pos == "before":
            rows_list[ri][ci] = f"{key} {val}"
        else:
            rows_list[ri][ci] = f"{val} {key}"


def _extract_element_record(lib_root: Path, slug: str, page: int, el_name: str) -> dict[str, Any] | None:
    """Read settled element state, pin + agent boxes, corrections, and raw baseline readings."""
    os.environ["DIGA_HOME"] = str(lib_root)
    import diga.element as element
    import diga.items as items
    import diga.lib as lib
    import diga.pin as pin

    if el_name == "blocks" or items.working_copy(el_name):
        return None
    el_dir = lib_root / "sources" / slug / "pages" / f"{page:04d}" / el_name
    if not (el_dir / "events.jsonl").exists():
        return None
    try:
        el = element.Element(lib.Ref(slug, page, el_name))
        st = el.state()
    except Exception:
        return None

    if st.get("retired") or not st.get("base") or items.rough_layer(el, st):
        return None

    rows_dict = st.get("rows") or {}
    cols = st.get("columns") or []
    if not rows_dict or not cols:
        return None

    open_issues = el.open_issues()
    n_open = len(open_issues)
    n_undecided = sum(1 for iss in open_issues if not iss.get("decision"))
    col_ids = [c["id"] for c in cols]
    col_names = [c.get("name") or c["id"] for c in cols]
    row_ids = list(rows_dict.keys())
    rows_list: list[list[str]] = []
    for rid in row_ids:
        rdict = rows_dict[rid]
        if not isinstance(rdict, dict):
            return None
        rows_list.append([str(rdict.get(cid, "") or "") for cid in col_ids])

    roles_map = st.get("roles") or {}
    roles_list = [
        (roles_map[rid].get("role") if isinstance(roles_map.get(rid), dict) else roles_map.get(rid))
        for rid in row_ids
    ]

    # Collect verified correction cells (hard negatives where legacy VLM erred!)
    evs = el.events()
    _reattach_note_footnote_keys(rows_list, row_ids, col_ids, evs)
    corrected_cells: dict[tuple[str, str], dict[str, str]] = {}
    for ev in evs:
        if ev.get("event") == "correct" and ev.get("row") and ev.get("col"):
            corrected_cells[(str(ev["row"]), str(ev["col"]))] = {
                "before": str(ev.get("before", "") or ""),
                "after": str(ev.get("after", "") or ""),
                "reason": str(ev.get("reason") or ev.get("why") or ""),
            }

    # Resolve cell & header boxes: overlay pin.agent_boxes(el, st) on top of pin.load(el, st)
    cell_boxes: dict[tuple[int, int], list[float]] = {}
    cell_status: dict[tuple[int, int], str] = {}
    cell_how: dict[tuple[int, int], str] = {}
    header_boxes: list[list[float]] = []
    rid_to_idx = {rid: i for i, rid in enumerate(row_ids)}
    cid_to_idx = {cid: i for i, cid in enumerate(col_ids)}

    side = None
    try:
        side = pin.load(el, st)
    except Exception:
        side = None
    if side is None and (el_dir / "pin.json").exists():
        try:
            side = json.loads((el_dir / "pin.json").read_text())
        except Exception:
            side = None

    if side:
        for pc in side.get("cells") or []:
            b = pc.get("box")
            if not b or len(b) != 4:
                continue
            ri = rid_to_idx.get(pc.get("row"))
            ci = cid_to_idx.get(pc.get("col"))
            if ri is None or ci is None:
                continue
            if b[2] > b[0] and b[3] > b[1]:
                cell_boxes[(ri, ci)] = [float(x) for x in b]
                cell_status[(ri, ci)] = str(pc.get("status", ""))
                cell_how[(ri, ci)] = str(pc.get("how", ""))
        for hc in side.get("header") or []:
            b = hc.get("box")
            if b and len(b) == 4 and b[2] > b[0] and b[3] > b[1]:
                header_boxes.append([float(x) for x in b])

    try:
        hand = pin.agent_boxes(el, st)
    except Exception:
        hand = {}
    for (rid, cid), h in hand.items():
        b = h.get("box")
        if not b or len(b) != 4 or b[2] <= b[0] or b[3] <= b[1]:
            continue
        ri = rid_to_idx.get(rid)
        ci = cid_to_idx.get(cid)
        if ri is None or ci is None:
            continue
        how = "reading" if str(h.get("src") or "").startswith("reading") else "agent"
        cell_boxes[(ri, ci)] = [float(x) for x in b]
        cell_how[(ri, ci)] = how
        cell_status.setdefault((ri, ci), "no_token")

    try:
        hand_hdr = pin.agent_boxes(el, st, header=True, side=side)
    except Exception:
        hand_hdr = {}
    for (rid, _hk), h in hand_hdr.items():
        if rid != "header":
            continue
        b = h.get("box")
        if b and len(b) == 4 and b[2] > b[0] and b[3] > b[1]:
            header_boxes.append([float(x) for x in b])

    # Compute tight column x-spans and row y-spans from pin.json
    col_x: list[tuple[float, float] | None] = []
    for ci in range(len(col_ids)):
        xs0 = [cell_boxes[(ri, ci)][0] for ri in range(len(row_ids)) if (ri, ci) in cell_boxes]
        xs1 = [cell_boxes[(ri, ci)][2] for ri in range(len(row_ids)) if (ri, ci) in cell_boxes]
        if xs0:
            col_x.append((float(np.percentile(xs0, 10)), float(np.percentile(xs1, 90))))
        else:
            col_x.append(None)

    row_y: list[tuple[float, float] | None] = []
    for ri in range(len(row_ids)):
        ys0 = [cell_boxes[(ri, ci)][1] for ci in range(len(col_ids)) if (ri, ci) in cell_boxes]
        ys1 = [cell_boxes[(ri, ci)][3] for ci in range(len(col_ids)) if (ri, ci) in cell_boxes]
        if ys0:
            row_y.append((float(np.median(ys0)), float(np.median(ys1))))
        else:
            row_y.append(None)

    # Compute overall element bounding box on page (including headers!)
    all_boxes = list(cell_boxes.values()) + header_boxes
    if all_boxes:
        ex0 = max(0.0, min(b[0] for b in all_boxes) - 18.0)
        ey0 = max(0.0, min(b[1] for b in all_boxes) - (18.0 if header_boxes else 45.0))
        ex1 = min(1000.0, max(b[2] for b in all_boxes) + 18.0)
        ey1 = min(1000.0, max(b[3] for b in all_boxes) + 18.0)
        el_box = [ex0, ey0, ex1, ey1]
        sy0 = max(0.0, min(b[1] for b in all_boxes) - (20.0 if header_boxes else 95.0))
        structure_box = [ex0, sy0, ex1, ey1]
    else:
        reg, _ = el.region()
        el_box = [float(x) for x in reg] if reg and len(reg) == 4 else [0.0, 0.0, 1000.0, 1000.0]
        structure_box = list(el_box)

    # Collect raw machine readings (for baseline scoring on held-out test books)
    raw_readings: list[dict[str, Any]] = []
    rd_dir = el_dir / "readings"
    if rd_dir.exists():
        for rf in sorted(rd_dir.glob("*.json")):
            try:
                rd = json.loads(rf.read_text())
                m = rd.get("method") or {}
                r_rows = rd.get("rows") or []
                r_cols = rd.get("columns") or []
                if not r_rows or not r_cols:
                    continue
                rcids = [c["id"] if isinstance(c, dict) else str(c) for c in r_cols]
                mat = []
                for rr in r_rows:
                    if isinstance(rr, dict):
                        cells = rr.get("cells", rr)
                        mat.append([str(cells.get(c, "") or "") for c in rcids])
                    elif isinstance(rr, list):
                        mat.append([str(x or "") for x in rr])
                raw_readings.append(
                    {
                        "file": rf.name,
                        "reader": m.get("reader", ""),
                        "model": m.get("answered_by") or m.get("model") or m.get("reader") or "",
                        "rows": mat,
                        "columns": rcids,
                    }
                )
            except Exception:
                continue

    # Leaf header texts if available
    head_texts = None
    hdr = st.get("header") or []
    if hdr:
        leaf_map: dict[str, list[str]] = {cid: [] for cid in col_ids}
        for hc in hdr:
            txt = str(hc.get("text", "") or "").strip()
            for cid in hc.get("cols") or []:
                if cid in leaf_map and txt:
                    leaf_map[cid].append(txt)
        head_texts = [" / ".join(leaf_map[cid]) if leaf_map[cid] else col_names[i] for i, cid in enumerate(col_ids)]

    is_text = len(col_ids) == 1 and col_ids[0] in ("text", "line", "label")

    return {
        "slug": slug,
        "page": page,
        "element": el_name,
        "kind": str(st.get("kind") or ""),
        "n_open": n_open,
        "n_undecided": n_undecided,
        "is_text": is_text,
        "col_ids": col_ids,
        "col_names": col_names,
        "head_texts": head_texts,
        "header": [dict(h) for h in hdr],
        "spans": {str(k): [dict(s) for s in v] for k, v in (st.get("spans") or {}).items()},
        "roles_raw": {
            str(k): (dict(v) if isinstance(v, dict) else {"role": str(v), "wide": False})
            for k, v in roles_map.items()
        },
        "row_ids": row_ids,
        "rows": rows_list,
        "roles": roles_list,
        "cell_boxes": cell_boxes,
        "cell_status": cell_status,
        "cell_how": cell_how,
        "col_x": col_x,
        "row_y": row_y,
        "el_box": el_box,
        "structure_box": structure_box,
        "corrected_cells": corrected_cells,
        "raw_readings": raw_readings,
    }


def _remap_range(lo: float, hi: float, crop_lo: float, crop_hi: float) -> tuple[float, float]:
    span = max(1.0, crop_hi - crop_lo)
    nlo = max(0.0, min(1000.0, (lo - crop_lo) * 1000.0 / span))
    nhi = max(nlo + 1.0, min(1000.0, (hi - crop_lo) * 1000.0 / span))
    return (nlo, nhi)


def _remap_box(box: list[float], crop: list[float]) -> list[float]:
    nx0, nx1 = _remap_range(box[0], box[2], crop[0], crop[2])
    ny0, ny1 = _remap_range(box[1], box[3], crop[1], crop[3])
    return [nx0, ny0, nx1, ny1]


def _fit_max_side(img: Image.Image, max_side: int) -> Image.Image:
    w, h = img.size
    m = max(w, h)
    if m <= max_side:
        return img
    scale = max_side / m
    return img.resize((max(32, int(w * scale)), max(32, int(h * scale))), Image.Resampling.LANCZOS)


_NON_TABLE_CELL_ELEMENTS = frozenset({"text", "footnotes", "head", "blocks", "contents"})
_NON_TABLE_CELL_PREFIXES = ("fn", "footnote", "head", "block")


def _is_non_table_cell_element(el_name: str, is_text: bool = False) -> bool:
    """Return True for prose, footnote, head, block, or contents elements excluded from cell_crops."""
    low = el_name.lower()
    return is_text or low in _NON_TABLE_CELL_ELEMENTS or low.startswith(_NON_TABLE_CELL_PREFIXES)


def _is_non_table_vlm_element(el_name: str) -> bool:
    """Return True for footnote/head elements routed out of VLM Task B (table)."""
    low = el_name.lower()
    return low in ("footnotes", "head") or low.startswith(("footnote", "head", "fn"))


def _build_schema_hint(rec: dict[str, Any]) -> str | None:
    """Build a left-to-right column schema hint from header texts or readable column names."""
    head_texts = rec.get("head_texts")
    col_names = rec.get("col_names") or []
    col_ids = rec.get("col_ids") or []
    raw_cols = head_texts if head_texts else (col_names if col_names else col_ids)
    labels: list[str] = []
    for i, raw in enumerate(raw_cols):
        s = " ".join(str(raw or "").split()).strip()
        if not s:
            fallback = col_names[i] if i < len(col_names) else (col_ids[i] if i < len(col_ids) else "")
            s = " ".join(str(fallback or "").split()).strip() or f"c{i:02d}"
        if len(s) > 48:
            s = s[:45].rstrip() + "..."
        labels.append(s)
    if not labels:
        return None
    return "Columns (left to right): " + ", ".join(labels)


def _use_schema_hint(slug: str, page: int, element: str, copy_idx: int, ratio: float = 0.35) -> bool:
    """Deterministic ~35% selector for schema-hinted Task B table prompts."""
    digest = hashlib.md5(f"{slug}:{page}:{element}:{copy_idx}".encode("utf-8")).digest()
    return (int.from_bytes(digest[:4], "big") / float(1 << 32)) < ratio


def _classify_cell_candidates(
    rec: dict[str, Any],
) -> list[tuple[int, int, list[float], str, str, bool, bool]]:
    """Return valid cell crop candidates with category and hard/key flags."""
    row_ids = rec["row_ids"]
    col_ids = rec["col_ids"]
    cell_status = rec["cell_status"]
    cell_how = rec.get("cell_how") or {}
    candidates: list[tuple[int, int, list[float], str, str, bool, bool]] = []
    for (ri, ci), box in rec["cell_boxes"].items():
        status = cell_status.get((ri, ci), "")
        how = cell_how.get((ri, ci), "")
        if not _is_valid_cell_pin(status, how):
            continue
        val = rec["rows"][ri][ci].strip()
        if len(val) > 64:
            continue
        is_hard = (row_ids[ri], col_ids[ci]) in rec["corrected_cells"]
        is_key = has_footnote_key(val)
        if is_hard:
            cat = "hard"
        elif is_key:
            cat = "key"
        elif val == "":
            cat = "blank"
        elif val in ("-", "—", "–", "...", "…", "»", '"'):
            cat = "dash"
        elif is_figure_cell(val):
            cat = "fig"
        else:
            cat = "label"
        candidates.append((ri, ci, box, val, cat, is_hard, is_key))
    return candidates


def _save_cell_crop(
    page_img: Image.Image,
    img_out: Path,
    slug: str,
    pnum: int,
    el_name: str,
    row_id: str,
    col_id: str,
    ri: int,
    ci: int,
    box: list[float],
    val: str,
    cat: str,
    is_hard: bool,
    is_key: bool,
) -> dict[str, Any] | None:
    """Pad, crop, save JPEG, and return manifest record (or None if box/crop invalid)."""
    bw = box[2] - box[0]
    bh = box[3] - box[1]
    if bw < 2.0 or bh < 3.0 or bw > 480.0 or bh > 120.0:
        return None
    # Expand box slightly (2-4 permille padding) so ascenders/keys/decimals are never clipped
    pad_x = max(2.5, min(8.0, bw * 0.10))
    pad_y = max(2.0, min(6.0, bh * 0.22))
    pbox = [
        max(0.0, box[0] - pad_x),
        max(0.0, box[1] - pad_y),
        min(1000.0, box[2] + pad_x),
        min(1000.0, box[3] + pad_y),
    ]
    crop = _crop_permille(page_img, pbox)
    cw, ch = crop.size
    if cw < 10 or ch < 8:
        return None
    fname = f"p{pnum:04d}_{el_name}_r{ri:03d}_c{ci:02d}.jpg"
    crop.save(img_out / fname, format="JPEG", quality=93)
    is_ditto = val.strip() == "»"
    key_style: str | None = ("caret" if "^" in val else "non_caret") if is_key else None
    return {
        "image": f"images/{slug}/{fname}",
        "text": val,
        "slug": slug,
        "page": pnum,
        "element": el_name,
        "row": row_id,
        "col": col_id,
        "category": cat,
        "is_hard": is_hard,
        "is_key": is_key,
        "is_ditto": is_ditto,
        "key_style": key_style,
        "box": [round(x, 1) for x in box],
    }


def _process_book_cells(
    args: tuple[str, str, str, int, int, int] | tuple[str, str, str, int, int, int, bool]
) -> list[dict[str, Any]]:
    """Worker: extract verified 300-DPI cell crops from one book.

    When ``hard_first=True`` (train split), runs a two-pass harvester:
    - Pass 1 across ALL eligible pages: collects 100% of ``is_hard`` (``event == "correct"``)
      and ``is_key`` cells without random page truncation or per-element caps.
    - Pass 2 across shuffled pages: fills the remaining quota up to ``max_cells`` with
      stratified random ``fig``/``label``/``dash``/``blank`` cells.

    When ``hard_first=False`` (val/test splits), samples cleanly up to ``max_cells`` per book
    to preserve unbiased book-balanced evaluation splits.
    """
    if len(args) == 7:
        lib_root_s, slug, out_dir_s, max_cells, dpi, seed, hard_first = args
    else:
        lib_root_s, slug, out_dir_s, max_cells, dpi, seed = args
        hard_first = True

    lib_root = Path(lib_root_s)
    out_dir = Path(out_dir_s)
    pdf_path = _load_source_pdf(lib_root, slug)
    if pdf_path is None:
        return []

    rng = random.Random(seed)
    pages_root = lib_root / "sources" / slug / "pages"
    if not pages_root.exists():
        return []

    page_dirs = sorted(p for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
    done_pages = accepted_pages(lib_root, slug)
    if done_pages is not None:
        page_dirs = [p for p in page_dirs if int(p.name) in done_pages]
    if not page_dirs:
        return []

    img_out = out_dir / "images" / slug
    img_out.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    records: list[dict[str, Any]] = []
    counts = {"hard": 0, "key": 0, "fig": 0, "label": 0, "dash": 0, "blank": 0}
    max_blank = int(max_cells * 0.08)
    max_dash = int(max_cells * 0.10)

    try:
        if hard_first:
            taken_keys: set[tuple[int, str, int, int]] = set()
            pass2_by_page: dict[
                int, list[tuple[str, list[str], list[str], list[tuple[int, int, list[float], str, str, bool, bool]]]]
            ] = {}

            # --- Pass 1: 100% of is_hard and is_key cells across ALL eligible pages (uncapped) ---
            for pdir in page_dirs:
                pnum = int(pdir.name)
                if pnum < 1 or pnum > len(doc):
                    continue
                p1_els: list[
                    tuple[str, list[str], list[str], list[tuple[int, int, list[float], str, str, bool, bool]]]
                ] = []
                p2_els: list[
                    tuple[str, list[str], list[str], list[tuple[int, int, list[float], str, str, bool, bool]]]
                ] = []
                for el_dir in sorted(pdir.iterdir()):
                    if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                        continue
                    if _is_non_table_cell_element(el_dir.name):
                        continue
                    rec = _extract_element_record(lib_root, slug, pnum, el_dir.name)
                    if (
                        rec is None
                        or rec["n_undecided"] > 0
                        or not rec["cell_boxes"]
                        or _is_non_table_cell_element(rec["element"], rec["is_text"])
                    ):
                        continue
                    cands = _classify_cell_candidates(rec)
                    priority = [c for c in cands if c[5] or c[6]]
                    rest = [c for c in cands if not (c[5] or c[6])]
                    if priority:
                        p1_els.append((rec["element"], rec["row_ids"], rec["col_ids"], priority))
                    if rest:
                        p2_els.append((rec["element"], rec["row_ids"], rec["col_ids"], rest))
                if p2_els:
                    pass2_by_page[pnum] = p2_els
                if not p1_els:
                    continue

                page_img = _render_pdf_page(doc, pnum, dpi=dpi)
                for el_name, row_ids, col_ids, priority in p1_els:
                    for ri, ci, box, val, cat, is_hard, is_key in priority:
                        key = (pnum, el_name, ri, ci)
                        if key in taken_keys:
                            continue
                        saved = _save_cell_crop(
                            page_img, img_out, slug, pnum, el_name,
                            row_ids[ri], col_ids[ci], ri, ci, box, val, cat, is_hard, is_key,
                        )
                        if saved is not None:
                            taken_keys.add(key)
                            counts[cat] += 1
                            records.append(saved)

            # --- Pass 2: fill remaining quota up to max_cells with stratified random non-hard/non-key cells ---
            remaining = max_cells - len(records)
            if remaining > 0 and pass2_by_page:
                pass2_pages = list(pass2_by_page.keys())
                rng.shuffle(pass2_pages)
                n_p2 = len(pass2_pages)
                per_el_cap = max(30, min(160, remaining // max(1, min(n_p2, 150)))) if n_p2 > 20 else remaining

                for pnum in pass2_pages:
                    if len(records) >= max_cells:
                        break
                    p2_els = pass2_by_page[pnum]
                    # Skip rendering if every remaining cell on this page hits blank/dash caps
                    has_any = any(
                        (pnum, el_name, ri, ci) not in taken_keys
                        and not (cat == "blank" and counts["blank"] >= max_blank)
                        and not (cat == "dash" and val.strip() != "»" and counts["dash"] >= max_dash)
                        for el_name, _, _, rest in p2_els
                        for ri, ci, _, val, cat, _, _ in rest
                    )
                    if not has_any:
                        continue
                    page_img = _render_pdf_page(doc, pnum, dpi=dpi)
                    for el_name, row_ids, col_ids, rest in p2_els:
                        if len(records) >= max_cells:
                            break
                        rng.shuffle(rest)
                        taken = 0
                        for ri, ci, box, val, cat, is_hard, is_key in rest:
                            if len(records) >= max_cells or taken >= per_el_cap:
                                break
                            key = (pnum, el_name, ri, ci)
                            if key in taken_keys:
                                continue
                            if cat == "blank" and counts["blank"] >= max_blank:
                                continue
                            if cat == "dash" and val.strip() != "»" and counts["dash"] >= max_dash:
                                continue
                            saved = _save_cell_crop(
                                page_img, img_out, slug, pnum, el_name,
                                row_ids[ri], col_ids[ci], ri, ci, box, val, cat, is_hard, is_key,
                            )
                            if saved is not None:
                                taken_keys.add(key)
                                counts[cat] += 1
                                taken += 1
                                records.append(saved)
        else:
            # Clean book-balanced single-pass sampling for val / test splits
            rng.shuffle(page_dirs)
            n_pgs = len(page_dirs)
            per_el_cap = max(30, min(160, max_cells // max(1, min(n_pgs, 150)))) if n_pgs > 20 else max_cells
            for pdir in page_dirs:
                if len(records) >= max_cells:
                    break
                pnum = int(pdir.name)
                if pnum < 1 or pnum > len(doc):
                    continue
                els = []
                for el_dir in sorted(pdir.iterdir()):
                    if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                        continue
                    if _is_non_table_cell_element(el_dir.name):
                        continue
                    rec = _extract_element_record(lib_root, slug, pnum, el_dir.name)
                    if (
                        rec is None
                        or rec["n_undecided"] > 0
                        or not rec["cell_boxes"]
                        or _is_non_table_cell_element(rec["element"], rec["is_text"])
                    ):
                        continue
                    els.append(rec)
                if not els:
                    continue

                page_img = _render_pdf_page(doc, pnum, dpi=dpi)
                for rec in els:
                    if len(records) >= max_cells:
                        break
                    row_ids = rec["row_ids"]
                    col_ids = rec["col_ids"]
                    candidates = _classify_cell_candidates(rec)
                    rng.shuffle(candidates)
                    candidates.sort(key=lambda x: (0 if x[5] else (1 if x[6] else 2)))

                    taken = 0
                    for ri, ci, box, val, cat, is_hard, is_key in candidates:
                        if len(records) >= max_cells or taken >= per_el_cap:
                            break
                        if cat == "blank" and counts["blank"] >= max_blank:
                            continue
                        if cat == "dash" and val.strip() != "»" and counts["dash"] >= max_dash:
                            continue
                        saved = _save_cell_crop(
                            page_img, img_out, slug, pnum, rec["element"],
                            row_ids[ri], col_ids[ci], ri, ci, box, val, cat, is_hard, is_key,
                        )
                        if saved is not None:
                            counts[cat] += 1
                            taken += 1
                            records.append(saved)
    finally:
        doc.close()
    return records


def build_cell_dataset(
    lib_root: Path,
    out_dir: Path,
    *,
    train_per_book: int = 18000,
    val_per_book: int = 4000,
    test_per_book: int = 2500,
    dpi: int = 300,
    workers: int = 12,
) -> dict[str, int]:
    """Build train / val / test cell-crop datasets strictly split by book via splits.toml."""
    train_books, val_books, test_books = resolve_splits(lib_root)
    allow = frozenset(load_splits_config().get("pre_harness_allow") or [])
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, int] = {}

    for split, books, cap, hard_first in [
        ("train", train_books, train_per_book, True),
        ("val", val_books, val_per_book, False),
        ("test", test_books, test_per_book, False),
    ]:
        split_dir = out_dir / split
        split_dir.mkdir(parents=True, exist_ok=True)
        eligible = [
            slug
            for slug in books
            if (lib_root / "sources" / slug).is_dir() and is_book_harness_allowed(lib_root, slug, allow)
        ]
        tasks = [
            (str(lib_root), slug, str(split_dir), cap, dpi, 1000 + i * 37, hard_first)
            for i, slug in enumerate(eligible)
        ]
        by_slug: dict[str, list[dict[str, Any]]] = {}
        if tasks:
            with ProcessPoolExecutor(max_workers=max(1, min(workers, len(tasks)))) as ex:
                futs = {ex.submit(_process_book_cells, t): t[1] for t in tasks}
                for fut in as_completed(futs):
                    slug = futs[fut]
                    try:
                        recs = fut.result()
                        by_slug[slug] = recs
                        n_hard = sum(1 for r in recs if r.get("is_hard"))
                        n_key = sum(1 for r in recs if r.get("is_key"))
                        print(
                            f"[cell_crops/{split}] {slug}: {len(recs)} crops (hard={n_hard}, key={n_key})",
                            flush=True,
                        )
                    except Exception as e:
                        print(f"[cell_crops/{split}] {slug} ERROR: {e}", flush=True)

        all_recs: list[dict[str, Any]] = []
        for slug in eligible:
            all_recs.extend(by_slug.get(slug, []))

        if split == "val":
            random.Random(42).shuffle(all_recs)

        manifest = split_dir / "manifest.jsonl"
        with manifest.open("w") as f:
            for r in all_recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        summary[split] = len(all_recs)
    return summary


def _process_book_restoration(args: tuple[str, str, str, int, int, int]) -> list[str]:
    """Worker: extract crisp 512x512 archival scan patches with real ink from one book."""
    lib_root_s, slug, out_dir_s, max_patches, dpi, seed = args
    lib_root = Path(lib_root_s)
    out_dir = Path(out_dir_s)
    pdf_path = _load_source_pdf(lib_root, slug)
    if pdf_path is None:
        return []
    rng = random.Random(seed)
    doc = pymupdf.open(str(pdf_path))
    n_pages = len(doc)
    if n_pages == 0:
        doc.close()
        return []
    page_indices = list(range(1, n_pages + 1))
    rng.shuffle(page_indices)

    patch_dir = out_dir / "patches" / slug
    patch_dir.mkdir(parents=True, exist_ok=True)
    donor_dir = out_dir / "donors"
    donor_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    donors_saved = 0

    try:
        for pnum in page_indices:
            if len(paths) >= max_patches:
                break
            img = _render_pdf_page(doc, pnum, dpi=dpi)
            arr = np.array(img)
            h, w = arr.shape[:2]
            if h < 512 or w < 512:
                continue
            if donors_saved < 6:
                dpath = donor_dir / f"{slug}_p{pnum:04d}.jpg"
                _fit_max_side(img, 1024).save(dpath, format="JPEG", quality=88)
                donors_saved += 1

            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            # Sample up to 8 ink-bearing 512x512 patches per page
            got = 0
            for attempt in range(28):
                if got >= 8 or len(paths) >= max_patches:
                    break
                y0 = rng.randint(0, h - 512)
                x0 = rng.randint(0, w - 512)
                gpatch = gray[y0 : y0 + 512, x0 : x0 + 512]
                # Require real text/table ink (std > 22 and dark pixel share between 2% and 45%)
                dark_share = float((gpatch < 150).mean())
                if gpatch.std() < 22.0 or dark_share < 0.02 or dark_share > 0.45:
                    continue
                fname = f"p{pnum:04d}_{x0}_{y0}.png"
                fpath = patch_dir / fname
                Image.fromarray(arr[y0 : y0 + 512, x0 : x0 + 512]).save(fpath)
                paths.append(f"patches/{slug}/{fname}")
                got += 1
    finally:
        doc.close()
    return paths


def build_restoration_dataset(
    lib_root: Path,
    out_dir: Path,
    *,
    train_per_book: int = 850,
    val_per_book: int = 400,
    dpi: int = 200,
    workers: int = 12,
) -> dict[str, int]:
    """Build high-res 512x512 archival scan patches for DigaRestoreNet."""
    train_books, val_books, _ = resolve_splits(lib_root)
    allow = frozenset(load_splits_config().get("pre_harness_allow") or [])
    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, int] = {}
    for split, books, cap in [
        ("train", train_books, train_per_book),
        ("val", val_books, val_per_book),
    ]:
        sdir = out_dir / split
        sdir.mkdir(parents=True, exist_ok=True)
        eligible = [
            slug
            for slug in books
            if (lib_root / "sources" / slug).is_dir() and is_book_harness_allowed(lib_root, slug, allow)
        ]
        tasks = [
            (str(lib_root), slug, str(sdir), cap, dpi, 2000 + i * 53)
            for i, slug in enumerate(eligible)
        ]
        all_paths: list[str] = []
        if tasks:
            with ProcessPoolExecutor(max_workers=max(1, min(workers, len(tasks)))) as ex:
                for fut in as_completed([ex.submit(_process_book_restoration, t) for t in tasks]):
                    all_paths.extend(fut.result())
        (sdir / "patches.txt").write_text("\n".join(all_paths) + "\n")
        summary[split] = len(all_paths)
        print(f"[restoration/{split}] total patches = {len(all_paths)}", flush=True)
    return summary


def _process_book_vlm(
    args: tuple[str, str, str, int, int, list[str], int] | tuple[str, str, str, int, int, list[str], int, list[str] | None]
) -> list[dict[str, Any]]:
    """Worker: build multi-task VLM SFT examples (tables, bands, text, hard crops) for one book."""
    if len(args) == 8:
        lib_root_s, slug, out_dir_s, max_tables, max_hard_crops, donor_paths, seed, pre_allow = args
    else:
        lib_root_s, slug, out_dir_s, max_tables, max_hard_crops, donor_paths, seed = args
        pre_allow = None
    lib_root = Path(lib_root_s)
    out_dir = Path(out_dir_s)
    pdf_path = _load_source_pdf(lib_root, slug)
    if pdf_path is None:
        return []

    rng = random.Random(seed)
    pages_root = lib_root / "sources" / slug / "pages"
    if not pages_root.exists():
        return []
    page_dirs = sorted(p for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
    done_pages = accepted_pages(lib_root, slug, set(pre_allow) if pre_allow is not None else None)
    if done_pages is not None:
        page_dirs = [p for p in page_dirs if int(p.name) in done_pages]
    if not page_dirs:
        return []
    rng.shuffle(page_dirs)

    img_dir = out_dir / "images" / slug
    img_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    examples: list[dict[str, Any]] = []
    n_tables = 0
    n_bands = 0
    n_text = 0
    n_hard = 0

    def _pick_donor() -> Image.Image | None:
        if not donor_paths:
            return None
        try:
            return Image.open(rng.choice(donor_paths)).convert("RGB")
        except Exception:
            return None

    try:
        for pdir in page_dirs:
            if n_tables >= max_tables and n_hard >= max_hard_crops:
                break
            pnum = int(pdir.name)
            if pnum < 1 or pnum > len(doc):
                continue

            els = []
            for el_dir in sorted(pdir.iterdir()):
                if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                    continue
                rec = _extract_element_record(lib_root, slug, pnum, el_dir.name)
                if rec is None or rec["n_undecided"] > 0:
                    continue
                els.append(rec)
            if not els:
                continue

            # Render at 200 DPI for tables/bands/text; render 350 DPI only if extracting hard cell crops
            page_img = _render_pdf_page(doc, pnum, dpi=200)
            page_img_hi: Image.Image | None = None

            for rec in els:
                nrows = len(rec["rows"])
                ncols = len(rec["col_ids"])
                is_fn_or_head = _is_non_table_vlm_element(rec["element"])

                # --- Task A: Faithful Running Text (1-column text & routed footnote/head elements) ---
                if (rec["is_text"] or is_fn_or_head) and nrows >= 3 and nrows <= 65 and n_text < max_tables // 3:
                    crop_box = rec["el_box"]
                    crop = _fit_max_side(_crop_permille(page_img, crop_box), 1400)
                    line_boxes = [
                        _remap_range(yb[0], yb[1], crop_box[1], crop_box[3]) if yb else None
                        for yb in rec["row_y"]
                    ]
                    text_lines = [
                        r[0] if len(r) == 1 else " ".join(c.strip() for c in r if c.strip())
                        for r in rec["rows"]
                    ]
                    target = serialize_text(text_lines, line_boxes)
                    if len(target) > 4500:
                        continue
                    # 50% clean, 50% realistic phone-photo degraded
                    deg_sev = rng.choice(["clean", "clean", "mild", "moderate", "phone_photo"])
                    if deg_sev != "clean":
                        crop, dmeta = degrade_page(
                            crop,
                            severity=deg_sev,
                            seed=rng.randint(1, 10_000_000),
                            bleed_img=_pick_donor(),
                            allow_geometry=(deg_sev == "phone_photo"),
                        )
                        if dmeta.homography is not None:
                            cw, ch = crop.size
                            new_lb = []
                            for yb in line_boxes:
                                if yb is None:
                                    new_lb.append(None)
                                else:
                                    mb = map_box_permille([50.0, yb[0], 950.0, yb[1]], dmeta.homography, cw, ch)
                                    new_lb.append((mb[1], mb[3]))
                            target = serialize_text(text_lines, new_lb)

                    fname = f"txt_p{pnum:04d}_{rec['element']}_{deg_sev}.jpg"
                    crop.save(img_dir / fname, format="JPEG", quality=90)
                    examples.append(
                        {
                            "task": "text",
                            "severity": deg_sev,
                            "slug": slug,
                            "page": pnum,
                            "element": rec["element"],
                            "image": f"images/{slug}/{fname}",
                            "prompt": TEXT_PROMPT,
                            "target": target,
                        }
                    )
                    n_text += 1
                    continue

                # --- Task B: Faithful Grounded Tables (clean + phone-photo + bands!) ---
                if not rec["is_text"] and not is_fn_or_head and nrows >= 3 and ncols >= 2 and n_tables < max_tables:
                    # Fit dense historical tables within max_seq_len=8192 token budget
                    if nrows <= 75 and ncols <= 24:
                        # Randomly use tight crop (75%) or full page (25% when single main table)
                        use_full = (len(els) == 1 and rng.random() < 0.25)
                        crop_box = [0.0, 0.0, 1000.0, 1000.0] if use_full else rec["el_box"]
                        base_crop = _fit_max_side(_crop_permille(page_img, crop_box), 1536)

                        col_boxes = [
                            _remap_range(xb[0], xb[1], crop_box[0], crop_box[2]) if xb else None
                            for xb in rec["col_x"]
                        ]
                        row_boxes = [
                            _remap_range(yb[0], yb[1], crop_box[1], crop_box[3]) if yb else None
                            for yb in rec["row_y"]
                        ]
                        clean_target = serialize_table(
                            rec["col_ids"],
                            rec["rows"],
                            col_boxes=col_boxes,
                            row_boxes=row_boxes,
                            roles=rec["roles"],
                            head_texts=rec["head_texts"],
                        )
                        if len(clean_target) <= 22000:
                            # Emit BOTH clean and degraded (phone_photo/extreme) copies for priority
                            # books (tdc-fr, anuario-es), ditto-bearing tables, and corrected tables.
                            has_corr = len(rec["corrected_cells"]) >= 2
                            has_ditto = any(c.strip() == "»" for row in rec["rows"] for c in row)
                            has_multiline = any("\n" in c for row in rec["rows"] for c in row)
                            is_priority_dual = slug.startswith(("tdc-fr", "anuario-es")) or has_ditto
                            if is_priority_dual and n_tables + 1 < max_tables:
                                sevs = ["clean", rng.choice(["phone_photo", "extreme"])]
                            elif has_corr and n_tables + 1 < max_tables:
                                sevs = ["clean", rng.choice(["moderate", "phone_photo", "extreme"])]
                            else:
                                sevs = [rng.choice(["clean", "clean", "mild", "moderate", "phone_photo", "phone_photo"])]
                            schema_hint = _build_schema_hint(rec)
                            for s_idx, deg_sev in enumerate(sevs):
                                if deg_sev == "clean":
                                    img_out = base_crop
                                    tgt = clean_target
                                else:
                                    img_out, dmeta = degrade_page(
                                        base_crop,
                                        severity=deg_sev,
                                        seed=rng.randint(1, 10_000_000),
                                        bleed_img=_pick_donor(),
                                        allow_geometry=True,
                                    )
                                    cw, ch = img_out.size
                                    if dmeta.homography is not None:
                                        m_cb = [
                                            (
                                                map_box_permille([xb[0], 50.0, xb[1], 950.0], dmeta.homography, cw, ch)[0],
                                                map_box_permille([xb[0], 50.0, xb[1], 950.0], dmeta.homography, cw, ch)[2],
                                            )
                                            if xb
                                            else None
                                            for xb in col_boxes
                                        ]
                                        m_rb = [
                                            (
                                                map_box_permille([50.0, yb[0], 950.0, yb[1]], dmeta.homography, cw, ch)[1],
                                                map_box_permille([50.0, yb[0], 950.0, yb[1]], dmeta.homography, cw, ch)[3],
                                            )
                                            if yb
                                            else None
                                            for yb in row_boxes
                                        ]
                                    else:
                                        m_cb, m_rb = col_boxes, row_boxes
                                    tgt = serialize_table(
                                        rec["col_ids"],
                                        rec["rows"],
                                        col_boxes=m_cb,
                                        row_boxes=m_rb,
                                        roles=rec["roles"],
                                        head_texts=rec["head_texts"],
                                    )

                                use_hint = bool(schema_hint) and _use_schema_hint(
                                    slug, pnum, rec["element"], s_idx
                                )
                                prompt_text = f"{TABLE_PROMPT}\nHint: {schema_hint}" if use_hint else TABLE_PROMPT
                                fname = f"tbl_p{pnum:04d}_{rec['element']}_{deg_sev}_{s_idx}.jpg"
                                img_out.save(img_dir / fname, format="JPEG", quality=90)
                                examples.append(
                                    {
                                        "task": "table",
                                        "severity": deg_sev,
                                        "slug": slug,
                                        "page": pnum,
                                        "element": rec["element"],
                                        "has_corrections": has_corr,
                                        "has_ditto": has_ditto,
                                        "has_multiline": has_multiline,
                                        "has_hint": use_hint,
                                        "n_rows": nrows,
                                        "n_cols": ncols,
                                        "n_cells": nrows * ncols,
                                        "image": f"images/{slug}/{fname}",
                                        "prompt": prompt_text,
                                        "target": tgt,
                                    }
                                )
                                n_tables += 1

                    # --- Task C: High-Res Band Slices (for tall dense tables >= 18 rows!) ---
                    if nrows >= 18 and ncols <= 18 and n_bands < max_tables // 2 and any(rec["row_y"]):
                        band_len = rng.randint(8, 15)
                        start_r = rng.randint(0, nrows - band_len)
                        end_r = start_r + band_len
                        valid_ys = [rec["row_y"][r] for r in range(start_r, end_r) if rec["row_y"][r]]
                        if len(valid_ys) >= band_len - 2:
                            by0 = max(0.0, min(y[0] for y in valid_ys) - 12.0)
                            by1 = min(1000.0, max(y[1] for y in valid_ys) + 12.0)
                            bbox = [rec["el_box"][0], by0, rec["el_box"][2], by1]
                            if page_img_hi is None:
                                page_img_hi = _render_pdf_page(doc, pnum, dpi=300)
                            bcrop = _fit_max_side(_crop_permille(page_img_hi, bbox), 1536)
                            bcb = [
                                _remap_range(xb[0], xb[1], bbox[0], bbox[2]) if xb else None
                                for xb in rec["col_x"]
                            ]
                            brb = [
                                _remap_range(rec["row_y"][r][0], rec["row_y"][r][1], bbox[1], bbox[3])
                                if rec["row_y"][r]
                                else None
                                for r in range(start_r, end_r)
                            ]
                            deg_sev = rng.choice(["clean", "mild", "moderate", "phone_photo"])
                            if deg_sev != "clean":
                                bcrop, _ = degrade_page(
                                    bcrop,
                                    severity=deg_sev,
                                    seed=rng.randint(1, 10_000_000),
                                    bleed_img=_pick_donor(),
                                    allow_geometry=False,
                                )
                            btgt = serialize_table(
                                rec["col_ids"],
                                rec["rows"][start_r:end_r],
                                col_boxes=bcb,
                                row_boxes=brb,
                                roles=rec["roles"][start_r:end_r],
                            )
                            if len(btgt) <= 3500:
                                fname = f"bnd_p{pnum:04d}_{rec['element']}_r{start_r}_{deg_sev}.jpg"
                                bcrop.save(img_dir / fname, format="JPEG", quality=91)
                                examples.append(
                                    {
                                        "task": "band",
                                        "severity": deg_sev,
                                        "slug": slug,
                                        "page": pnum,
                                        "element": rec["element"],
                                        "image": f"images/{slug}/{fname}",
                                        "prompt": TABLE_PROMPT,
                                        "target": btgt,
                                    }
                                )
                                n_bands += 1

                # --- Task D: 350-DPI Hard-Correction Cell Arbitration Crops ---
                if rec["corrected_cells"] and n_hard < max_hard_crops:
                    rid_to_idx = {rid: i for i, rid in enumerate(rec["row_ids"])}
                    cid_to_idx = {cid: i for i, cid in enumerate(rec["col_ids"])}
                    hard_items = list(rec["corrected_cells"].items())
                    rng.shuffle(hard_items)
                    for (rid, cid), cinfo in hard_items[:6]:
                        if n_hard >= max_hard_crops:
                            break
                        ri = rid_to_idx.get(rid)
                        ci = cid_to_idx.get(cid)
                        if ri is None or ci is None or (ri, ci) not in rec["cell_boxes"]:
                            continue
                        val = rec["rows"][ri][ci].strip()
                        if len(val) > 60:
                            continue
                        box = rec["cell_boxes"][(ri, ci)]
                        if page_img_hi is None:
                            page_img_hi = _render_pdf_page(doc, pnum, dpi=350)
                        bw, bh = box[2] - box[0], box[3] - box[1]
                        pad_x = max(6.0, min(20.0, bw * 0.25))
                        pad_y = max(4.0, min(14.0, bh * 0.45))
                        pbox = [
                            max(0.0, box[0] - pad_x),
                            max(0.0, box[1] - pad_y),
                            min(1000.0, box[2] + pad_x),
                            min(1000.0, box[3] + pad_y),
                        ]
                        ccrop = _crop_permille(page_img_hi, pbox)
                        if min(ccrop.size) < 16:
                            continue
                        # Scale small crops up cleanly so vision encoder sees every serif & superscript!
                        if ccrop.height < 84:
                            s = 84.0 / ccrop.height
                            ccrop = ccrop.resize(
                                (min(768, max(32, int(ccrop.width * s))), 84),
                                Image.Resampling.LANCZOS,
                            )
                        deg_sev = rng.choice(["clean", "clean", "mild", "phone_photo"])
                        if deg_sev != "clean":
                            ccrop, _ = degrade_page(
                                ccrop,
                                severity=deg_sev,
                                seed=rng.randint(1, 10_000_000),
                                allow_geometry=False,
                            )
                        fname = f"arb_p{pnum:04d}_{rec['element']}_{rid}_{cid}.jpg"
                        ccrop.save(img_dir / fname, format="JPEG", quality=93)
                        examples.append(
                            {
                                "task": "arbitrate",
                                "severity": deg_sev,
                                "slug": slug,
                                "page": pnum,
                                "element": rec["element"],
                                "image": f"images/{slug}/{fname}",
                                "prompt": ARBITRATE_PROMPT,
                                "target": val,
                            }
                        )
                        n_hard += 1
    finally:
        doc.close()
    return examples


def _valid_box4(box: Any) -> list[float] | None:
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        x0, y0, x1, y1 = (max(0.0, min(1000.0, float(v))) for v in box)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _hull_boxes(boxes: list[list[float]]) -> list[float] | None:
    valid = [b for b in (_valid_box4(x) for x in boxes) if b is not None]
    if not valid:
        return None
    return [
        min(b[0] for b in valid),
        min(b[1] for b in valid),
        max(b[2] for b in valid),
        max(b[3] for b in valid),
    ]


def _is_whole_page_box(box: list[float]) -> bool:
    return box[0] <= 10.0 and box[1] <= 10.0 and box[2] >= 990.0 and box[3] >= 990.0


def _box_overlap_ratio(inner: list[float], outer: list[float]) -> float:
    ix0 = max(inner[0], outer[0])
    iy0 = max(inner[1], outer[1])
    ix1 = min(inner[2], outer[2])
    iy1 = min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = max(1e-6, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / area


def _resolve_part_text_and_box(
    part_el: Any,
    part_st: dict[str, Any],
    part_rd: dict[str, Any],
    part_rows: list[str] | None,
    fallback_box: list[float] | None,
) -> tuple[str, list[float] | None]:
    """Resolve printed marked text and bounding box for a non-table part-pointer block."""
    import diga.pin as pin

    rows_dict = part_st.get("rows") or {}
    cols = part_st.get("columns") or []
    col_ids = [c["id"] for c in cols]
    marked_map = part_st.get("marked") or {}
    if part_rows:
        target_rids = [r for r in part_rows if r in rows_dict]
    else:
        all_rids = list(rows_dict.keys())
        target_rids = all_rids if len(all_rids) <= 25 else []

    text_lines: list[str] = []
    for rid in target_rids:
        rcells = rows_dict.get(rid) or {}
        parts = []
        for cid in col_ids:
            val = marked_map.get((rid, cid))
            if val is None or str(val).strip() == "":
                val = rcells.get(cid, "")
            s = str(val or "").strip()
            if s:
                parts.append(s)
        if parts:
            text_lines.append(" ".join(parts))
    resolved_text = "\n".join(text_lines).strip()

    resolved_box = _valid_box4(fallback_box)
    if resolved_box is None and target_rids:
        target_set = set(target_rids)
        boxes: list[list[float]] = []
        try:
            side = pin.load(part_el, part_st)
        except Exception:
            side = None
        if side:
            for pc in side.get("cells") or []:
                if pc.get("row") in target_set:
                    b = _valid_box4(pc.get("box"))
                    if b is not None:
                        boxes.append(b)
        try:
            hand = pin.agent_boxes(part_el, part_st)
        except Exception:
            hand = {}
        for (rid, _cid), h in hand.items():
            if rid in target_set:
                b = _valid_box4(h.get("box"))
                if b is not None:
                    boxes.append(b)
        if not boxes:
            for rr in (part_rd or {}).get("rows") or []:
                if rr.get("id") in target_set:
                    b = _valid_box4(rr.get("box"))
                    if b is not None:
                        boxes.append(b)
                    for cb in (rr.get("cell_boxes") or {}).values():
                        b2 = _valid_box4(cb)
                        if b2 is not None:
                            boxes.append(b2)
        resolved_box = _hull_boxes(boxes)
    return resolved_text, resolved_box


def _transform_blocks_payload(
    payload: dict[str, Any],
    box_fn: Any,
) -> dict[str, Any]:
    """Apply ``box_fn(box4) -> box4 | None`` to every box inside a Task E blocks payload."""
    blocks_out: list[dict[str, Any]] = []
    for blk in payload.get("blocks") or []:
        nb: dict[str, Any] = {
            "role": blk["role"],
            "text": blk["text"],
            "box": box_fn(blk["box"]) if blk.get("box") is not None else None,
            "group": [
                {
                    "label": g["label"],
                    "box": box_fn(g["box"]) if g.get("box") is not None else None,
                }
                for g in (blk.get("group") or [])
            ],
        }
        if blk.get("part"):
            nb["part"] = blk["part"]
        if blk.get("pictures"):
            nb["pictures"] = [
                {
                    "box": box_fn(pc["box"]) if pc.get("box") is not None else None,
                    "shows": pc.get("shows"),
                }
                for pc in blk["pictures"]
            ]
        blocks_out.append(nb)

    figs_out: list[dict[str, Any]] = []
    for fig in payload.get("figures") or []:
        figs_out.append(
            {
                "number": fig.get("number"),
                "box": box_fn(fig["box"]) if fig.get("box") is not None else None,
                "caption": fig.get("caption"),
                "caption_box": box_fn(fig["caption_box"]) if fig.get("caption_box") is not None else None,
                "shows": fig.get("shows"),
                "labels": [
                    {
                        "text": lb["text"],
                        "box": box_fn(lb["box"]) if lb.get("box") is not None else None,
                    }
                    for lb in (fig.get("labels") or [])
                ],
            }
        )
    return {
        "blocks": blocks_out,
        "figures": figs_out,
        "notes": payload.get("notes") or "",
    }


def _remap_blocks_payload(payload: dict[str, Any], crop_box: list[float]) -> dict[str, Any]:
    if _is_whole_page_box(crop_box):
        return _transform_blocks_payload(payload, lambda b: _valid_box4(b))
    return _transform_blocks_payload(payload, lambda b: _valid_box4(_remap_box(b, crop_box)))


def _warp_blocks_payload(
    payload: dict[str, Any],
    homography: np.ndarray | None,
    w: int,
    h: int,
) -> dict[str, Any]:
    if homography is None:
        return payload
    return _transform_blocks_payload(
        payload,
        lambda b: _valid_box4(map_box_permille(b, homography, w, h)),
    )


def _extract_page_blocks_records(lib_root: Path, slug: str, page: int) -> list[dict[str, Any]]:
    """Extract accepted Task E page-block payloads (with resolved part pointers and figures)."""
    os.environ["DIGA_HOME"] = str(lib_root)
    import diga.blocks as blocks_mod
    import diga.element as element
    import diga.items as items
    import diga.lib as lib
    import diga.pin as pin

    pdir = lib_root / "sources" / slug / "pages" / f"{page:04d}"
    if not pdir.is_dir():
        return []

    blocks_els: list[tuple[str, Any, dict[str, Any], dict[str, Any]]] = []
    figure_els: list[tuple[str, Any, dict[str, Any], dict[str, Any]]] = []
    other_els: dict[str, tuple[Any, dict[str, Any], dict[str, Any]]] = {}

    for el_dir in sorted(pdir.iterdir()):
        if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
            continue
        el_name = el_dir.name
        if items.working_copy(el_name):
            continue
        try:
            el = element.Element(lib.Ref(slug, page, el_name))
            st = el.state()
        except Exception:
            continue
        if st.get("retired") or not st.get("base") or items.rough_layer(el, st):
            continue
        try:
            rd = el.reading(st["base"])
        except Exception:
            continue
        other_els[el_name] = (el, st, rd)
        n_undecided = sum(1 for iss in el.open_issues() if not iss.get("decision"))
        if n_undecided > 0:
            continue
        kind = st.get("kind")
        if kind == "figure":
            figure_els.append((el_name, el, st, rd))
        elif kind == "text" and blocks_mod.is_blocks_reading(rd) and (st.get("rows") or {}):
            blocks_els.append((el_name, el, st, rd))

    if not blocks_els:
        return []

    records: list[dict[str, Any]] = []
    for blk_name, blk_el, blk_st, blk_rd in blocks_els:
        raw_reg = _valid_box4(blk_rd.get("box"))
        if raw_reg is not None and not _is_whole_page_box(raw_reg):
            crop_box = raw_reg
        else:
            crop_box = [0.0, 0.0, 1000.0, 1000.0]

        matched_figures: list[dict[str, Any]] = []
        attached_fig_names: set[str] = set()
        for fname, fel, fst, frd in figure_els:
            finfo = fst.get("figure") or {}
            fbox = _valid_box4(finfo.get("box")) or _valid_box4(frd.get("box"))
            if fbox is None:
                try:
                    fbox = _valid_box4(fel.region(fst)[0])
                except Exception:
                    fbox = None
            if not _is_whole_page_box(crop_box) and fbox is not None:
                if _box_overlap_ratio(fbox, crop_box) < 0.30:
                    continue
            attached_fig_names.add(fname)
            fmarked = fst.get("marked") or {}
            frd_by_id = {r["id"]: r for r in (frd.get("rows") or []) if isinstance(r, dict) and r.get("id")}
            cap_text = finfo.get("caption_marked") or finfo.get("caption")
            cap_box = None
            labels_out: list[dict[str, Any]] = []
            for frid, fcells in (fst.get("rows") or {}).items():
                frow_rd = frd_by_id.get(frid) or {}
                frole = (fst.get("roles") or {}).get(frid, {}).get("role") or frow_rd.get("role") or "label"
                ftxt = fmarked.get((frid, "text")) or (fcells.get("text") if isinstance(fcells, dict) else "") or ""
                ftxt = str(ftxt).strip()
                f_rbox = _valid_box4(frow_rd.get("box"))
                if frole == "caption":
                    if ftxt and not cap_text:
                        cap_text = ftxt
                    if f_rbox is not None and cap_box is None:
                        cap_box = f_rbox
                elif ftxt:
                    labels_out.append({"text": ftxt, "box": f_rbox})
            matched_figures.append(
                {
                    "number": str(finfo.get("number") or "").strip() or None,
                    "box": fbox,
                    "caption": str(cap_text).strip() if cap_text and str(cap_text).strip() else None,
                    "caption_box": cap_box,
                    "shows": str(finfo.get("shows") or "").strip() or None,
                    "labels": labels_out,
                }
            )

        said = blocks_mod.build_said(blk_st, blk_rd)
        rd_rows_by_id = {
            r["id"]: r for r in (blk_rd.get("rows") or []) if isinstance(r, dict) and r.get("id")
        }
        marked_map = blk_st.get("marked") or {}
        out_blocks: list[dict[str, Any]] = []
        table_idx_by_part: dict[str, int] = {}

        for rid in blk_st["rows"]:
            binfo = said.get(rid) or {"role": "paragraph", "part": None, "part_rows": None, "path": None}
            role = str(binfo.get("role") or "paragraph")
            part_ref = binfo.get("part")
            part_rows = binfo.get("part_rows")
            path_out = [
                {
                    "label": str(g.get("label") or "").strip(),
                    "box": _valid_box4(g.get("box")),
                }
                for g in (binfo.get("path") or [])
                if isinstance(g, dict) and str(g.get("label") or "").strip()
            ]
            rd_row = rd_rows_by_id.get(rid) or {}
            blk_box = _valid_box4(rd_row.get("box"))
            raw_pics = (rd_row.get("pictures") or {}).get("text") if isinstance(rd_row.get("pictures"), dict) else None
            pics_out = [
                {"box": pb, "shows": None}
                for pb in (_valid_box4(p) for p in (raw_pics or []))
                if pb is not None
            ]

            if not part_ref:
                raw_txt = marked_map.get((rid, "text"))
                if raw_txt is None or str(raw_txt).strip() == "":
                    raw_txt = (blk_st["rows"][rid] or {}).get("text") or ""
                txt = str(raw_txt).replace("\r\n", "\n").replace("\r", "").strip()
                if not txt:
                    continue
                entry: dict[str, Any] = {
                    "role": role,
                    "text": txt,
                    "box": blk_box,
                    "group": path_out,
                }
                if pics_out:
                    entry["pictures"] = pics_out
                out_blocks.append(entry)
                continue

            part_name = str(part_ref).rsplit("/", 1)[-1]
            if part_name in attached_fig_names:
                continue

            part_hit = other_els.get(part_name)
            if part_hit is not None:
                part_el, part_st, part_rd = part_hit
                pkind = part_st.get("kind")
                is_data_table = pkind == "table" and not pin.text_like(part_el, part_st)
                if pkind == "figure":
                    tbox = _valid_box4((part_st.get("figure") or {}).get("box")) or blk_box
                    out_blocks.append({"role": "figure", "text": "▦", "box": tbox, "group": path_out})
                elif is_data_table or role == "table":
                    tbox = _valid_box4(blocks_mod._part_page_box(part_el, part_st)) or blk_box
                    if part_ref in table_idx_by_part:
                        prev = out_blocks[table_idx_by_part[part_ref]]
                        if tbox is not None:
                            prev["box"] = _hull_boxes([x for x in (prev.get("box"), tbox) if x is not None])
                        pg, qg = prev.get("group") or [], path_out
                        common = 0
                        while common < len(pg) and common < len(qg) and pg[common]["label"] == qg[common]["label"]:
                            common += 1
                        prev["group"] = pg[:common]
                        continue
                    table_idx_by_part[part_ref] = len(out_blocks)
                    out_blocks.append({"role": "table", "text": "▦", "box": tbox, "group": path_out})
                else:
                    resolved_txt, resolved_box = _resolve_part_text_and_box(
                        part_el, part_st, part_rd, part_rows, blk_box
                    )
                    if not resolved_txt:
                        continue
                    out_blocks.append(
                        {
                            "role": role,
                            "text": resolved_txt,
                            "box": resolved_box,
                            "group": path_out,
                        }
                    )
            else:
                raw_txt = marked_map.get((rid, "text")) or (blk_st["rows"][rid] or {}).get("text") or ""
                txt = str(raw_txt).strip() or ("▦" if role == "table" else "")
                if not txt:
                    continue
                out_blocks.append({"role": role, "text": txt, "box": blk_box, "group": path_out})

        if not out_blocks and not matched_figures:
            continue

        payload = _remap_blocks_payload(
            {"blocks": out_blocks, "figures": matched_figures, "notes": ""},
            crop_box,
        )
        clean_target = encode_blocks(payload)
        if not clean_target.strip() or len(clean_target) > 20000:
            continue

        is_pure_part_build = (
            bool(said)
            and all(bool(b.get("part")) for b in said.values())
            and not matched_figures
        )
        has_figures = bool(matched_figures) or any(
            b["role"] == "figure" or "▣" in b["text"] for b in payload["blocks"]
        )
        has_display_math = any(
            b["role"] == "display" or "$$" in b["text"] for b in payload["blocks"]
        )
        has_inline_math = any("$" in b["text"] for b in payload["blocks"])
        has_groups = any(bool(b.get("group")) for b in payload["blocks"])

        records.append(
            {
                "slug": slug,
                "page": page,
                "element": blk_name,
                "crop_box": crop_box,
                "payload": payload,
                "is_pure_part_build": is_pure_part_build,
                "has_figures": has_figures,
                "has_display_math": has_display_math,
                "has_inline_math": has_inline_math,
                "has_groups": has_groups,
                "n_blocks": len(payload["blocks"]),
                "n_figures": len(payload["figures"]),
            }
        )
    return records


def _scan_book_blocks(
    args: tuple[str, str] | tuple[str, str, list[str] | None]
) -> list[dict[str, Any]]:
    """Worker: scan accepted pages of one book for Task E blocks payloads without PDF rendering."""
    if len(args) == 3:
        lib_root_s, slug, pre_allow = args
    else:
        lib_root_s, slug = args
        pre_allow = None
    lib_root = Path(lib_root_s)
    if _load_source_pdf(lib_root, slug) is None:
        return []
    pages_root = lib_root / "sources" / slug / "pages"
    if not pages_root.exists():
        return []
    page_dirs = sorted(p for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
    done_pages = accepted_pages(lib_root, slug, set(pre_allow) if pre_allow is not None else None)
    if done_pages is not None:
        page_dirs = [p for p in page_dirs if int(p.name) in done_pages]
    out: list[dict[str, Any]] = []
    for pdir in page_dirs:
        pnum = int(pdir.name)
        out.extend(_extract_page_blocks_records(lib_root, slug, pnum))
    return out


def _select_blocks_records(
    records_by_slug: dict[str, list[dict[str, Any]]],
    *,
    is_train: bool,
    max_pure_part_blocks: int = 450,
) -> dict[str, list[dict[str, Any]]]:
    """Keep 100% of direct-block pages and deterministically stratify-downsample pure part builds in train."""
    if not is_train:
        return {slug: list(recs) for slug, recs in records_by_slug.items() if recs}

    kept_by_slug: dict[str, list[dict[str, Any]]] = {}
    pure_queues: dict[str, list[dict[str, Any]]] = {}
    for slug in sorted(records_by_slug.keys()):
        recs = records_by_slug[slug]
        direct = [r for r in recs if not r["is_pure_part_build"]]
        pure = [r for r in recs if r["is_pure_part_build"]]
        if direct:
            kept_by_slug[slug] = list(direct)
        if pure:
            seed = int(hashlib.md5(f"pure_blocks:{slug}".encode("utf-8")).hexdigest()[:8], 16)
            shuffled = list(pure)
            random.Random(seed).shuffle(shuffled)
            pure_queues[slug] = shuffled

    # Stratified round-robin selection across books up to max_pure_part_blocks
    cap = max(0, int(max_pure_part_blocks))
    taken_pure = 0
    active_slugs = sorted(pure_queues.keys())
    cursors = {s: 0 for s in active_slugs}
    while taken_pure < cap and active_slugs:
        next_active: list[str] = []
        for slug in active_slugs:
            if taken_pure >= cap:
                break
            idx = cursors[slug]
            q = pure_queues[slug]
            if idx < len(q):
                kept_by_slug.setdefault(slug, []).append(q[idx])
                cursors[slug] = idx + 1
                taken_pure += 1
                if cursors[slug] < len(q):
                    next_active.append(slug)
        active_slugs = next_active

    for slug in list(kept_by_slug.keys()):
        kept_by_slug[slug].sort(key=lambda r: (r["page"], r["element"]))
    return kept_by_slug


def _render_book_blocks(
    args: tuple[str, str, str, list[dict[str, Any]], list[str], int, bool, int, int]
) -> list[dict[str, Any]]:
    """Worker: render selected Task E blocks pages with rare-class train upsampling."""
    (
        lib_root_s,
        slug,
        out_dir_s,
        records,
        donor_paths,
        seed,
        is_train,
        figure_upsample,
        display_math_upsample,
    ) = args
    if not records:
        return []
    lib_root = Path(lib_root_s)
    out_dir = Path(out_dir_s)
    pdf_path = _load_source_pdf(lib_root, slug)
    if pdf_path is None:
        return []

    rng = random.Random(seed)
    img_dir = out_dir / "images" / slug
    img_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    examples: list[dict[str, Any]] = []

    def _pick_donor() -> Image.Image | None:
        if not donor_paths:
            return None
        try:
            return Image.open(rng.choice(donor_paths)).convert("RGB")
        except Exception:
            return None

    by_page: dict[int, list[dict[str, Any]]] = {}
    for rec in records:
        by_page.setdefault(rec["page"], []).append(rec)

    upsample_cycle = ["clean", "mild", "moderate", "phone_photo", "clean", "mild", "moderate", "phone_photo"]
    try:
        for pnum in sorted(by_page.keys()):
            if pnum < 1 or pnum > len(doc):
                continue
            page_img = _render_pdf_page(doc, pnum, dpi=200)
            for rec in by_page[pnum]:
                crop_box = rec["crop_box"]
                base_crop = _fit_max_side(_crop_permille(page_img, crop_box), 1536)
                payload = rec["payload"]

                if not is_train:
                    sevs = ["clean"]
                else:
                    n_copies = 1
                    if rec["has_figures"]:
                        n_copies = max(n_copies, int(figure_upsample))
                    if rec["has_display_math"]:
                        n_copies = max(n_copies, int(display_math_upsample))
                    if n_copies == 1:
                        sevs = [rng.choice(["clean", "clean", "clean", "mild", "moderate", "phone_photo"])]
                    else:
                        sevs = [upsample_cycle[k % len(upsample_cycle)] for k in range(n_copies)]

                for c_idx, deg_sev in enumerate(sevs):
                    if deg_sev == "clean":
                        img_out = base_crop
                        tgt_payload = payload
                    else:
                        img_out, dmeta = degrade_page(
                            base_crop,
                            severity=deg_sev,
                            seed=rng.randint(1, 10_000_000),
                            bleed_img=_pick_donor(),
                            allow_geometry=(deg_sev == "phone_photo"),
                        )
                        cw, ch = img_out.size
                        tgt_payload = _warp_blocks_payload(payload, dmeta.homography, cw, ch)
                    target = encode_blocks(tgt_payload)
                    if not target.strip() or len(target) > 20000:
                        continue
                    fname = f"blk_p{pnum:04d}_{rec['element']}_{deg_sev}_{c_idx}.jpg"
                    img_out.save(img_dir / fname, format="JPEG", quality=90)
                    examples.append(
                        {
                            "task": "blocks",
                            "severity": deg_sev,
                            "copy_idx": c_idx,
                            "slug": slug,
                            "page": pnum,
                            "element": rec["element"],
                            "is_pure_part_build": rec["is_pure_part_build"],
                            "has_figures": rec["has_figures"],
                            "has_display_math": rec["has_display_math"],
                            "has_inline_math": rec["has_inline_math"],
                            "has_groups": rec["has_groups"],
                            "n_blocks": rec["n_blocks"],
                            "n_figures": rec["n_figures"],
                            "image": f"images/{slug}/{fname}",
                            "prompt": BLOCKS_PROMPT,
                            "target": target,
                        }
                    )
    finally:
        doc.close()
    return examples


def _process_book_structure(
    args: tuple[str, str, str, int, list[str], int, bool, int]
    | tuple[str, str, str, int, list[str], int, bool, int, list[str] | None]
) -> list[dict[str, Any]]:
    """Worker: harvest Task F multi-row header, row-role, and span/brace examples for one book."""
    if len(args) == 9:
        lib_root_s, slug, out_dir_s, max_tables, donor_paths, seed, is_train, spans_upsample, pre_allow = args
    else:
        lib_root_s, slug, out_dir_s, max_tables, donor_paths, seed, is_train, spans_upsample = args
        pre_allow = None
    lib_root = Path(lib_root_s)
    out_dir = Path(out_dir_s)
    pdf_path = _load_source_pdf(lib_root, slug)
    if pdf_path is None:
        return []

    pages_root = lib_root / "sources" / slug / "pages"
    if not pages_root.exists():
        return []
    page_dirs = sorted(p for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
    done_pages = accepted_pages(lib_root, slug, set(pre_allow) if pre_allow is not None else None)
    if done_pages is not None:
        page_dirs = [p for p in page_dirs if int(p.name) in done_pages]
    if not page_dirs:
        return []

    rng = random.Random(seed)
    candidates: list[dict[str, Any]] = []
    for pdir in page_dirs:
        if not is_train and len(candidates) >= max_tables:
            break
        pnum = int(pdir.name)
        for el_dir in sorted(pdir.iterdir()):
            if not is_train and len(candidates) >= max_tables:
                break
            if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                continue
            if _is_non_table_vlm_element(el_dir.name):
                continue
            rec = _extract_element_record(lib_root, slug, pnum, el_dir.name)
            if rec is None or rec["n_undecided"] > 0 or rec["is_text"]:
                continue
            if rec.get("kind") not in ("", "table"):
                continue
            nrows = len(rec["rows"])
            ncols = len(rec["col_ids"])
            if nrows < 2 or nrows > 90 or ncols < 2 or ncols > 24:
                continue
            if not (rec["header"] or rec["roles_raw"] or rec["spans"]):
                continue
            candidates.append(rec)

    if not candidates:
        return []

    # Prioritize span-bearing tables in train so caps never drop brace/span examples
    if is_train:
        span_cands = [r for r in candidates if r["spans"]]
        plain_cands = [r for r in candidates if not r["spans"]]
        rng.shuffle(span_cands)
        rng.shuffle(plain_cands)
        selected = (span_cands + plain_cands)[:max_tables]
    else:
        selected = candidates[:max_tables]

    by_page: dict[int, list[dict[str, Any]]] = {}
    for rec in selected:
        by_page.setdefault(rec["page"], []).append(rec)

    img_dir = out_dir / "images" / slug
    img_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    examples: list[dict[str, Any]] = []

    def _pick_donor() -> Image.Image | None:
        if not donor_paths:
            return None
        try:
            return Image.open(rng.choice(donor_paths)).convert("RGB")
        except Exception:
            return None

    try:
        for pnum in sorted(by_page.keys()):
            if pnum < 1 or pnum > len(doc):
                continue
            page_img = _render_pdf_page(doc, pnum, dpi=200)
            for rec in by_page[pnum]:
                target = encode_structure(
                    {
                        "columns": rec["col_ids"],
                        "rows": rec["row_ids"],
                        "header": rec["header"],
                        "roles": rec["roles_raw"],
                        "spans": rec["spans"],
                    }
                )
                if not target.strip():
                    continue
                prompt = build_structure_prompt(
                    rec["col_ids"], rec["rows"], row_ids=rec["row_ids"], max_cell_chars=28
                )
                if len(prompt) + len(target) > 20000:
                    prompt = build_structure_prompt(
                        rec["col_ids"], rec["rows"], row_ids=rec["row_ids"], max_cell_chars=16
                    )
                if len(prompt) + len(target) > 20000:
                    continue

                base_crop = _fit_max_side(_crop_permille(page_img, rec["structure_box"]), 1536)
                has_spans = bool(rec["spans"])
                n_spans = sum(len(v) for v in rec["spans"].values())
                header_depth = max((int(h["levels"][1]) for h in rec["header"]), default=0)

                if not is_train:
                    sevs = ["clean"]
                elif has_spans and spans_upsample > 1:
                    sevs = ["clean"] + [
                        rng.choice(["mild", "moderate", "phone_photo"])
                        for _ in range(int(spans_upsample) - 1)
                    ]
                else:
                    sevs = [rng.choice(["clean", "clean", "clean", "mild", "moderate", "phone_photo"])]

                for c_idx, deg_sev in enumerate(sevs):
                    if deg_sev == "clean":
                        img_out = base_crop
                    else:
                        img_out, _ = degrade_page(
                            base_crop,
                            severity=deg_sev,
                            seed=rng.randint(1, 10_000_000),
                            bleed_img=_pick_donor(),
                            allow_geometry=(deg_sev == "phone_photo"),
                        )
                    fname = f"str_p{pnum:04d}_{rec['element']}_{deg_sev}_{c_idx}.jpg"
                    img_out.save(img_dir / fname, format="JPEG", quality=90)
                    examples.append(
                        {
                            "task": "structure",
                            "severity": deg_sev,
                            "copy_idx": c_idx,
                            "slug": slug,
                            "page": pnum,
                            "element": rec["element"],
                            "has_header": bool(rec["header"]),
                            "header_depth": header_depth,
                            "has_spans": has_spans,
                            "n_spans": n_spans,
                            "has_roles": bool(rec["roles_raw"]),
                            "n_roles": len(rec["roles_raw"]),
                            "n_rows": len(rec["rows"]),
                            "n_cols": len(rec["col_ids"]),
                            "image": f"images/{slug}/{fname}",
                            "prompt": prompt,
                            "target": target,
                        }
                    )
    finally:
        doc.close()
    return examples


_V2_VLM_TASKS = frozenset({"table", "band", "text", "arbitrate"})
_V3_VLM_TASKS = frozenset({"blocks", "structure"})
ALL_VLM_TASKS = _V2_VLM_TASKS | _V3_VLM_TASKS


def _run_pool(fn: Any, items_list: list[Any], workers: int) -> list[tuple[Any, Any, Exception | None]]:
    """Run ``fn`` across ``items_list`` using ProcessPoolExecutor when ``workers > 1``."""
    if not items_list:
        return []
    if workers <= 1 or len(items_list) == 1:
        results: list[tuple[Any, Any, Exception | None]] = []
        for item in items_list:
            try:
                results.append((item, fn(item), None))
            except Exception as exc:
                results.append((item, None, exc))
        return results
    out: list[tuple[Any, Any, Exception | None]] = []
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(items_list)))) as ex:
        futs = {ex.submit(fn, item): item for item in items_list}
        for fut in as_completed(futs):
            item = futs[fut]
            try:
                out.append((item, fut.result(), None))
            except Exception as exc:
                out.append((item, None, exc))
    return out


def build_vlm_dataset(
    lib_root: Path,
    out_dir: Path,
    donor_dir: Path | None = None,
    *,
    train_tables_per_book: int = 550,
    train_hard_per_book: int = 250,
    val_tables_per_book: int = 120,
    val_hard_per_book: int = 80,
    workers: int = 12,
    include_v3_tasks: bool = False,
    tasks: set[str] | tuple[str, ...] | list[str] | None = None,
    train_structure_per_book: int = 1000,
    val_structure_per_book: int = 500,
    max_pure_part_blocks: int = 450,
    figure_upsample: int = 4,
    display_math_upsample: int = 8,
    spans_upsample: int = 2,
    max_books: int | None = None,
    include_test: bool = False,
    splits_path: Path | None = None,
) -> dict[str, int]:
    """Build multi-task grounded faithful SFT dataset for DigaVLM via splits.toml."""
    train_books, val_books, test_books = resolve_splits(lib_root, splits_path=splits_path)
    allow = frozenset(load_splits_config(splits_path).get("pre_harness_allow") or [])
    out_dir.mkdir(parents=True, exist_ok=True)
    donors = [str(p) for p in sorted(donor_dir.glob("*.jpg"))] if donor_dir and donor_dir.exists() else []
    summary: dict[str, int] = {}

    if tasks is not None:
        active_tasks = {str(t).strip().lower() for t in tasks if str(t).strip()}
    else:
        active_tasks = set(_V2_VLM_TASKS) | (set(_V3_VLM_TASKS) if include_v3_tasks else set())

    run_base = bool(active_tasks & _V2_VLM_TASKS)
    run_blocks = "blocks" in active_tasks
    run_structure = "structure" in active_tasks

    split_specs: list[tuple[str, list[str], int, int, int]] = [
        ("train", train_books, train_tables_per_book, train_hard_per_book, train_structure_per_book),
        ("val", val_books, val_tables_per_book, val_hard_per_book, val_structure_per_book),
    ]
    if include_test:
        split_specs.append(("test", test_books, val_tables_per_book, val_hard_per_book, val_structure_per_book))

    for split, books, tcap, hcap, scap in split_specs:
        is_train = split == "train"
        sdir = out_dir / split
        sdir.mkdir(parents=True, exist_ok=True)
        eligible = [
            slug
            for slug in books
            if (lib_root / "sources" / slug).is_dir() and is_book_harness_allowed(lib_root, slug, allow)
        ]
        if max_books is not None and max_books > 0:
            eligible = eligible[:max_books]

        allow_list = sorted(allow)
        by_slug: dict[str, list[dict[str, Any]]] = {slug: [] for slug in eligible}

        # Tasks A-D: table, band, text, arbitrate
        if run_base and eligible:
            base_jobs = [
                (str(lib_root), slug, str(sdir), tcap, hcap, donors, 3000 + i * 71, allow_list)
                for i, slug in enumerate(eligible)
            ]
            for job, exs, err in _run_pool(_process_book_vlm, base_jobs, workers):
                slug = job[1]
                if err is not None:
                    print(f"[vlm_sft/{split}] {slug} ERROR: {err}", flush=True)
                    continue
                filtered = [e for e in exs if e["task"] in active_tasks]
                by_slug[slug].extend(filtered)

        # Task F: multi-row headers, row roles, spans/braces
        if run_structure and eligible:
            struct_jobs = [
                (
                    str(lib_root),
                    slug,
                    str(sdir),
                    scap,
                    donors,
                    5000 + i * 97,
                    is_train,
                    spans_upsample if is_train else 1,
                    allow_list,
                )
                for i, slug in enumerate(eligible)
            ]
            for job, exs, err in _run_pool(_process_book_structure, struct_jobs, workers):
                slug = job[1]
                if err is not None:
                    print(f"[vlm_sft/{split}/structure] {slug} ERROR: {err}", flush=True)
                    continue
                by_slug[slug].extend(exs)

        # Task E: page blocks, nested groups, figures, LaTeX math
        if run_blocks and eligible:
            scan_jobs = [(str(lib_root), slug, allow_list) for slug in eligible]
            scanned_by_slug: dict[str, list[dict[str, Any]]] = {}
            for job, recs, err in _run_pool(_scan_book_blocks, scan_jobs, workers):
                slug = job[1]
                if err is not None:
                    print(f"[vlm_sft/{split}/blocks-scan] {slug} ERROR: {err}", flush=True)
                    continue
                if recs:
                    scanned_by_slug[slug] = recs

            selected_by_slug = _select_blocks_records(
                scanned_by_slug,
                is_train=is_train,
                max_pure_part_blocks=max_pure_part_blocks,
            )
            render_jobs = [
                (
                    str(lib_root),
                    slug,
                    str(sdir),
                    selected_by_slug[slug],
                    donors,
                    7000 + i * 113,
                    is_train,
                    figure_upsample if is_train else 1,
                    display_math_upsample if is_train else 1,
                )
                for i, slug in enumerate(eligible)
                if slug in selected_by_slug
            ]
            for job, exs, err in _run_pool(_render_book_blocks, render_jobs, workers):
                slug = job[1]
                if err is not None:
                    print(f"[vlm_sft/{split}/blocks] {slug} ERROR: {err}", flush=True)
                    continue
                by_slug[slug].extend(exs)

        all_ex: list[dict[str, Any]] = []
        for slug in eligible:
            exs = by_slug.get(slug, [])
            by_t: dict[str, int] = {}
            for e in exs:
                by_t[e["task"]] = by_t.get(e["task"], 0) + 1
            print(f"[vlm_sft/{split}] {slug}: {len(exs)} {by_t}", flush=True)
            all_ex.extend(exs)
        if split in ("val", "test"):
            random.Random(42).shuffle(all_ex)
        with (sdir / "manifest.jsonl").open("w", encoding="utf-8") as f:
            for e in all_ex:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        summary[split] = len(all_ex)
    return summary


def build_benchmark_test(
    lib_root: Path,
    out_dir: Path,
    donor_dir: Path | None = None,
    extra_lib_root: Path | None = None,
    per_book: int = 12,
    *,
    vt_lib_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Build the locked, leak-free held-out test benchmark across locked test books."""
    train_books, val_books, test_books = resolve_splits(lib_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    donors = [Image.open(p).convert("RGB") for p in sorted(donor_dir.glob("*.jpg"))[:20]] if donor_dir and donor_dir.exists() else []
    rng = random.Random(20261212)

    non_test_shas = {
        sha
        for s in (*train_books, *val_books)
        if (sha := _source_sha256(lib_root, s))
    }

    ext_lib_root = extra_lib_root if extra_lib_root is not None else vt_lib_root
    bench_specs: list[tuple[Path, str, list[int] | None, int]] = []
    for slug in test_books:
        if slug == "volkstelling-nl-1849-fri":
            if (lib_root / "sources" / slug).exists():
                bench_specs.append((lib_root, slug, None, 8))
            elif ext_lib_root and (ext_lib_root / "sources" / slug).exists():
                ext_sha = _source_sha256(ext_lib_root, slug)
                assert not (ext_sha and ext_sha in non_test_shas), (
                    f"External benchmark book {slug} sha256 collides with train/val: {ext_sha}"
                )
                bench_specs.append((ext_lib_root, slug, None, 8))
        elif (lib_root / "sources" / slug).exists():
            if slug == "iia-1938-39":
                bench_specs.append((lib_root, slug, DOCS_BENCHMARK_IIA_PAGES, 14))
            elif slug == "anuario-es-1908":
                bench_specs.append((lib_root, slug, None, min(per_book, 10)))
            else:
                bench_specs.append((lib_root, slug, None, per_book))
        elif ext_lib_root and (ext_lib_root / "sources" / slug).exists():
            ext_sha = _source_sha256(ext_lib_root, slug)
            assert not (ext_sha and ext_sha in non_test_shas), (
                f"External benchmark book {slug} sha256 collides with train/val: {ext_sha}"
            )
            bench_specs.append((ext_lib_root, slug, None, per_book))

    records: list[dict[str, Any]] = []
    for root_dir, slug, preferred_pages, cap in bench_specs:
        pdf_path = _load_source_pdf(root_dir, slug)
        if pdf_path is None:
            continue
        doc = pymupdf.open(str(pdf_path))
        pages_root = root_dir / "sources" / slug / "pages"
        if not pages_root.exists():
            doc.close()
            continue
        all_pnums = sorted(int(p.name) for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
        if slug != "volkstelling-nl-1849-fri":
            done_pages = accepted_pages(root_dir, slug)
            if done_pages is not None:
                all_pnums = [p for p in all_pnums if p in done_pages]
        ordered = []
        if preferred_pages:
            for pp in preferred_pages:
                if pp in all_pnums:
                    ordered.append(pp)
        rest = [pp for pp in all_pnums if pp not in ordered]
        rng.shuffle(rest)
        ordered.extend(rest)

        taken = 0
        try:
            for pnum in ordered:
                if taken >= cap:
                    break
                pdir = pages_root / f"{pnum:04d}"
                for el_dir in sorted(pdir.iterdir()):
                    if taken >= cap:
                        break
                    if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                        continue
                    rec = _extract_element_record(root_dir, slug, pnum, el_dir.name)
                    if rec is None or rec["is_text"] or not rec["cell_boxes"]:
                        continue
                    if rec["n_undecided"] > 0 and slug != "volkstelling-nl-1849-fri":
                        continue
                    nrows = len(rec["rows"])
                    ncols = len(rec["col_ids"])
                    if nrows < 4 or nrows > 62 or ncols < 3 or ncols > 18:
                        continue

                    item_id = f"{slug}__p{pnum:04d}__{rec['element']}"
                    item_dir = out_dir / item_id
                    item_dir.mkdir(parents=True, exist_ok=True)

                    page_200 = _render_pdf_page(doc, pnum, dpi=200)
                    page_350 = _render_pdf_page(doc, pnum, dpi=350)
                    cbox = rec["el_box"]
                    clean_crop = _fit_max_side(_crop_permille(page_200, cbox), 1536)
                    clean_hi = _crop_permille(page_350, cbox)
                    clean_crop.save(item_dir / "clean.png")
                    clean_hi.save(item_dir / "clean_hi.jpg", format="JPEG", quality=94)

                    seed_base = int(hashlib.md5(item_id.encode()).hexdigest()[:8], 16)
                    donor = donors[seed_base % len(donors)] if donors else None

                    phone_img, phone_meta = degrade_page(
                        clean_crop, severity="phone_photo", seed=seed_base, bleed_img=donor, allow_geometry=True
                    )
                    phone_img.save(item_dir / "phone.png")

                    # Also build aligned-geometry phone photo (for direct restoration PSNR/SSIM + OCR comparison)
                    phone_aligned, _ = degrade_page(
                        clean_crop, severity="phone_photo", seed=seed_base + 1, bleed_img=donor, allow_geometry=False
                    )
                    phone_aligned.save(item_dir / "phone_aligned.png")

                    extreme_img, ext_meta = degrade_page(
                        clean_crop, severity="extreme", seed=seed_base + 2, bleed_img=donor, allow_geometry=True
                    )
                    extreme_img.save(item_dir / "extreme.png")

                    # Remap GT cell boxes into clean_crop permille
                    gt_boxes = {
                        f"{ri},{ci}": [round(x, 1) for x in _remap_box(b, cbox)]
                        for (ri, ci), b in rec["cell_boxes"].items()
                    }
                    # Remap GT cell boxes into phone.png permille via homography
                    pw, ph = phone_img.size
                    gt_boxes_phone = {
                        k: map_box_permille(b, phone_meta.homography, pw, ph)
                        for k, b in gt_boxes.items()
                    }

                    entry = {
                        "id": item_id,
                        "slug": slug,
                        "page": pnum,
                        "element": rec["element"],
                        "columns": rec["col_ids"],
                        "col_names": rec["col_names"],
                        "head_texts": rec["head_texts"],
                        "rows": rec["rows"],
                        "roles": rec["roles"],
                        "gt_cell_boxes": gt_boxes,
                        "gt_cell_boxes_phone": gt_boxes_phone,
                        "phone_ops": phone_meta.ops,
                        "extreme_ops": ext_meta.ops,
                        "raw_readings": rec["raw_readings"],
                    }
                    (item_dir / "truth.json").write_text(json.dumps(entry, ensure_ascii=False, indent=1))
                    records.append(entry)
                    taken += 1
        finally:
            doc.close()
        print(f"[benchmark_test] {slug}: {taken} held-out tables", flush=True)

    (out_dir / "index.json").write_text(
        json.dumps([{"id": r["id"], "slug": r["slug"], "page": r["page"], "nrows": len(r["rows"]), "ncols": len(r["columns"])} for r in records], indent=2)
    )
    return records


def _default_lib_root() -> Path:
    from .. import lib
    return lib.home()


def _default_data_root() -> Path:
    return Path(__file__).resolve().parents[3] / "data"


def build_all(
    lib_root: Path | None = None,
    out_root: Path | None = None,
    extra_lib_root: Path | None = None,
    workers: int = 12,
    include_v3_tasks: bool = False,
) -> None:
    lib_root = lib_root or _default_lib_root()
    out_root = out_root or _default_data_root()
    print("=== 1/4 Building Restoration Dataset ===", flush=True)
    build_restoration_dataset(lib_root, out_root / "restoration", workers=workers)
    donor_dir = out_root / "restoration" / "train" / "donors"

    print("=== 2/4 Building Locked Held-Out Benchmark ===", flush=True)
    build_benchmark_test(
        lib_root,
        out_root / "benchmark_test",
        donor_dir=donor_dir,
        extra_lib_root=extra_lib_root,
    )

    print("=== 3/4 Building Verified Cell-Crop Dataset ===", flush=True)
    build_cell_dataset(lib_root, out_root / "cell_crops", workers=workers)

    print("=== 4/4 Building Multi-Task VLM SFT Dataset ===", flush=True)
    build_vlm_dataset(
        lib_root,
        out_root / "vlm_sft",
        donor_dir=donor_dir,
        workers=workers,
        include_v3_tasks=include_v3_tasks,
    )


def _resolve_vlm_out_dir(out_root: Path) -> Path:
    return out_root if out_root.name == "vlm_sft" else (out_root / "vlm_sft")


def build_cli_parser() -> Any:
    import argparse

    ap = argparse.ArgumentParser(description="Build zero-leakage dig-a neural model datasets.")
    ap.add_argument("--lib", type=Path, default=_default_lib_root())
    ap.add_argument("--out", type=Path, default=_default_data_root())
    ap.add_argument(
        "--extra-lib",
        dest="extra_lib",
        type=Path,
        default=None,
        help="Optional secondary dig-a library path for external held-out test books.",
    )
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument(
        "--only",
        choices=["all", "restoration", "benchmark", "cells", "vlm", "vlm_v3"],
        default="all",
    )
    ap.add_argument(
        "--task",
        choices=["all", "restoration", "benchmark", "cells", "vlm", "vlm_v3"],
        default=None,
        help="Alias for --only (e.g. --task vlm_v3).",
    )
    ap.add_argument("--version", choices=["v2", "v3"], default="v2")
    ap.add_argument("--include-v3-tasks", action="store_true")
    ap.add_argument(
        "--tasks",
        type=str,
        default=None,
        help="Comma-separated VLM task subset (table,band,text,arbitrate,blocks,structure).",
    )
    ap.add_argument("--max-books", type=int, default=None)
    ap.add_argument("--max-pure-part-blocks", type=int, default=450)
    ap.add_argument("--figure-upsample", type=int, default=4)
    ap.add_argument("--display-math-upsample", type=int, default=8)
    ap.add_argument("--spans-upsample", type=int, default=2)
    ap.add_argument("--include-test", action="store_true")
    return ap


if __name__ == "__main__":
    args = build_cli_parser().parse_args()
    mode = args.task or args.only
    include_v3 = bool(args.include_v3_tasks or args.version == "v3" or mode == "vlm_v3")
    parsed_tasks = (
        [t.strip() for t in args.tasks.split(",") if t.strip()]
        if args.tasks
        else None
    )
    donor_dir = args.out / "restoration" / "train" / "donors"
    if not donor_dir.exists() and args.out.name == "vlm_sft":
        donor_dir = args.out.parent / "restoration" / "train" / "donors"

    if mode == "all":
        build_all(
            args.lib,
            args.out,
            args.extra_lib,
            workers=args.workers,
            include_v3_tasks=include_v3,
        )
    elif mode == "restoration":
        build_restoration_dataset(args.lib, args.out / "restoration", workers=args.workers)
    elif mode == "benchmark":
        build_benchmark_test(
            args.lib,
            args.out / "benchmark_test",
            donor_dir=donor_dir,
            extra_lib_root=args.extra_lib,
        )
    elif mode == "cells":
        build_cell_dataset(args.lib, args.out / "cell_crops", workers=args.workers)
    elif mode in ("vlm", "vlm_v3"):
        build_vlm_dataset(
            args.lib,
            _resolve_vlm_out_dir(args.out),
            donor_dir=donor_dir,
            workers=args.workers,
            include_v3_tasks=include_v3,
            tasks=parsed_tasks,
            max_pure_part_blocks=args.max_pure_part_blocks,
            figure_upsample=args.figure_upsample,
            display_math_upsample=args.display_math_upsample,
            spans_upsample=args.spans_upsample,
            max_books=args.max_books,
            include_test=args.include_test,
        )
