"""Dataset harvester and Vertex-ready training pipeline for DigaLayoutNet.

Two CLI modes:
1. ``--harvest --lib <library> --out <data_dir>``:
   Builds a zero-leakage book-split layout + text-line dataset enforced by
   ``splits.toml``. Filters to accepted pages (done harness units and
   allow-listed books) with zero undecided open issues, excludes retired /
   working-copy / rough-layer elements, cleans table pin boxes against outliers
   and sub-page regions, deduplicates part-linked build blocks, and combines
   ``lines.json`` ink-fitted boxes with gutter-split word-line clusters.
2. ``--data <data_dir> --out <run_dir>``:
   Trains DigaLayoutNet with weighted sampling (oversampling rare figure and
   multi-table pages), figure copy-paste, tracked geometric + photometric scan
   degradations, gap-weighted OHEM BCE + masked Dice + DBNet threshold loss,
   5-class macro-F1 / table / multi-table / text-line validation, Spot resume,
   and GCS syncing.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import nullcontext
import json
import math
from pathlib import Path
import random
import subprocess
import time
from typing import Any, Sequence

import cv2
import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler

from .degrade import degrade_page
from .layout import (
    CLASS_TO_IDX,
    DEFAULT_BACKBONE,
    LAYOUT_CLASSES,
    NUM_LAYOUT_CLASSES,
    DigaLayoutNet,
    LayoutRegion,
    TextLinePoly,
    box_iou,
    decode_lines,
    decode_regions,
    preprocess_layout_image,
    rasterize_polygon_exact,
    shrink_line_polygon_px,
    shrink_region_polygon,
)

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 compatibility
    import tomli as tomllib  # type: ignore[no-redef]

try:
    from .diga_bridge import _gpu_lock
except Exception:  # minimal container without local GPU queue lock
    _gpu_lock = None  # type: ignore[assignment]

EVAL_5_CLASSES: tuple[str, ...] = (
    "table",
    "heading",
    "running_head",
    "footnote",
    "paragraph",
)


# ---------------------------------------------------------------------------
# Geometry Helpers for Harvesting, Augmentation, and Evaluation
# ---------------------------------------------------------------------------


def _box_to_poly(box: Sequence[float]) -> list[list[float]]:
    x0, y0, x1, y1 = [round(float(v), 1) for v in box]
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _poly_to_box(poly: Sequence[Sequence[float]]) -> list[float]:
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]


def _valid_box(
    box: Any, *, min_coord: float = -20.0, max_coord: float = 1020.0
) -> list[float] | None:
    """Validate box coords lie within ``[min_coord, max_coord]`` and clamp to ``[0, 1000]``."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in box]
    except (TypeError, ValueError):
        return None
    if x0 < min_coord or y0 < min_coord or x1 > max_coord or y1 > max_coord:
        return None
    x0 = max(0.0, min(1000.0, x0))
    y0 = max(0.0, min(1000.0, y0))
    x1 = max(0.0, min(1000.0, x1))
    y1 = max(0.0, min(1000.0, y1))
    if x1 <= x0 + 0.5 or y1 <= y0 + 0.5:
        return None
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


def _box_intersection(a: Sequence[float], b: Sequence[float]) -> float:
    ix0 = max(float(a[0]), float(b[0]))
    iy0 = max(float(a[1]), float(b[1]))
    ix1 = min(float(a[2]), float(b[2]))
    iy1 = min(float(a[3]), float(b[3]))
    return max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)


def _box_area(b: Sequence[float]) -> float:
    return max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))


def _union_boxes(boxes: Sequence[Sequence[float]], pad: float = 0.0) -> list[float] | None:
    if not boxes:
        return None
    x0 = max(0.0, min(float(b[0]) for b in boxes) - pad)
    y0 = max(0.0, min(float(b[1]) for b in boxes) - pad)
    x1 = min(1000.0, max(float(b[2]) for b in boxes) + pad)
    y1 = min(1000.0, max(float(b[3]) for b in boxes) + pad)
    return _valid_box([x0, y0, x1, y1])


def _tilted_quad_from_boxes(
    boxes: Sequence[Sequence[float]], skew_hint: float = 0.0
) -> tuple[list[float], list[list[float]]] | None:
    """Build a tight axis-aligned box and (when skewed) tilted 4-corner quad from sub-boxes."""
    valid = [b for b in boxes if _valid_box(b) is not None]
    if not valid:
        return None
    x0 = min(float(b[0]) for b in valid)
    x1 = max(float(b[2]) for b in valid)
    y0 = min(float(b[1]) for b in valid)
    y1 = max(float(b[3]) for b in valid)
    box = _valid_box([x0, y0, x1, y1])
    if box is None:
        return None

    span_x = x1 - x0
    slope = float(skew_hint)
    if len(valid) >= 2 and span_x >= 90.0:
        xs = np.array([0.5 * (float(b[0]) + float(b[2])) for b in valid], dtype=np.float64)
        y_tops = np.array([float(b[1]) for b in valid], dtype=np.float64)
        y_bots = np.array([float(b[3]) for b in valid], dtype=np.float64)
        if float(xs.max() - xs.min()) >= 60.0:
            y_mids = 0.5 * (y_tops + y_bots)
            xm = float(xs.mean())
            ym = float(y_mids.mean())
            denom = float(np.sum((xs - xm) ** 2))
            if denom > 1.0:
                fit_slope = float(np.sum((xs - xm) * (y_mids - ym)) / denom)
                if abs(fit_slope) <= 0.18:
                    slope = fit_slope

    if abs(slope) > 0.002 and span_x >= 80.0:
        xm = 0.5 * (x0 + x1)
        res_top = [float(b[1]) - slope * (0.5 * (float(b[0]) + float(b[2])) - xm) for b in valid]
        res_bot = [float(b[3]) - slope * (0.5 * (float(b[0]) + float(b[2])) - xm) for b in valid]
        yt_c = float(min(res_top))
        yb_c = float(max(res_bot))
        dx_l = x0 - xm
        dx_r = x1 - xm
        poly = [
            [round(x0, 1), round(max(0.0, min(1000.0, yt_c + slope * dx_l)), 1)],
            [round(x1, 1), round(max(0.0, min(1000.0, yt_c + slope * dx_r)), 1)],
            [round(x1, 1), round(max(0.0, min(1000.0, yb_c + slope * dx_r)), 1)],
            [round(x0, 1), round(max(0.0, min(1000.0, yb_c + slope * dx_l)), 1)],
        ]
        return _poly_to_box(poly), poly
    return box, _box_to_poly(box)


# ---------------------------------------------------------------------------
# Library Harvester (--harvest)
# ---------------------------------------------------------------------------

_BLOCK_ROLE_MAP: dict[str, str] = {
    "running-head": "running_head",
    "running head": "running_head",
    "running_head": "running_head",
    "header": "running_head",
    "page-number": "running_head",
    "page number": "running_head",
    "page_number": "running_head",
    "heading": "heading",
    "title": "heading",
    "section-heading": "heading",
    "footnote": "footnote",
    "note": "footnote",
    "paragraph": "paragraph",
    "text": "paragraph",
    "display": "paragraph",
    "equation": "paragraph",
    "formula": "paragraph",
    "example": "paragraph",
    "problem": "paragraph",
    "exercise": "paragraph",
    "answer": "paragraph",
    "list-item": "paragraph",
    "list": "paragraph",
    "caption": "paragraph",
    "signature": "paragraph",
    "other": "paragraph",
    "table": "table",
}

_VALID_PIN_STATUS = frozenset({"traced", "text", "near", "dash", "blank", "wider", "ink"})
_TRUSTED_PIN_HOW = frozenset({"agent", "reading"})
_INK_PIN_STATUS = frozenset({"traced", "text", "near", "dash", "wider", "ink"})


def _is_valid_table_pin(status: str, how: str) -> bool:
    return (status in _VALID_PIN_STATUS) or (how in _TRUSTED_PIN_HOW)


def _load_source_pdf_path(lib_root: Path, slug: str) -> Path | None:
    sj = lib_root / "sources" / slug / "source.json"
    if not sj.exists():
        return None
    try:
        meta = json.loads(sj.read_text(encoding="utf-8"))
    except Exception:
        return None
    sha = str(meta.get("sha256") or "").strip()
    if not sha:
        return None
    pdf = lib_root / "blobs" / f"{sha}.pdf"
    return pdf if pdf.exists() else None


def _accepted_pages_for_book(
    lib_root: Path,
    slug: str,
    pre_harness_allow: frozenset[str],
) -> set[int] | None:
    """Return accepted page numbers for a book, or ``None`` to allow all page dirs.

    - Harness books (with ``harness.toml`` defining units): union of pages across
      units marked ``done`` in ``harness-log.jsonl`` (excluding ``plan``).
    - Allow-listed pre-harness books (or minimal harness files without units):
      ``None`` (all page dirs eligible).
    - Unaccepted books without harness or allow-list entry: empty ``set()``.
    """
    src_dir = lib_root / "sources" / slug
    harness_toml = src_dir / "harness.toml"
    if harness_toml.exists():
        try:
            cfg = tomllib.loads(harness_toml.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
        units = cfg.get("unit") or []
        if not units:
            return None
        units_by_id: dict[str, list[int]] = {}
        for u in units:
            uid = str(u.get("id") or "")
            raw_pages = u.get("pages") or []
            pgs: list[int] = []
            for p in raw_pages:
                try:
                    pgs.append(int(p))
                except (TypeError, ValueError):
                    continue
            if uid:
                units_by_id[uid] = pgs

        log_path = src_dir / "harness-log.jsonl"
        if not log_path.exists():
            return set()
        done_pages: set[int] = set()
        for ln in log_path.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            if ev.get("event") == "done" and ev.get("unit") != "plan":
                uid = str(ev.get("unit") or "")
                done_pages.update(units_by_id.get(uid, ()))
        return done_pages

    if slug in pre_harness_allow:
        return None
    return set()


def _load_page_words(lib_root: Path, slug: str, page: int) -> tuple[list[list[float]], float]:
    """Load fitted OCR word boxes and estimated page skew from words JSON."""
    candidates = [
        lib_root / "cache" / slug / "words" / f"p{page:04d}.json",
        lib_root / "sources" / slug / "words" / f"p{page:04d}.json",
    ]
    data = None
    for path in candidates:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                break
            except Exception:
                continue
    if data is None:
        return [], 0.0

    raw_tokens: list[Any] = []
    skew = 0.0
    if isinstance(data, dict) and isinstance(data.get("engines"), dict):
        engines = data["engines"]
        chosen = None
        for pref in ("paddle", "rapid"):
            rec = engines.get(pref)
            if isinstance(rec, dict) and rec.get("tokens"):
                chosen = rec
                break
        if chosen is None:
            for rec in engines.values():
                if isinstance(rec, dict) and rec.get("tokens"):
                    chosen = rec
                    break
        if chosen is not None:
            raw_tokens = list(chosen.get("tokens") or [])
            try:
                skew = float(chosen.get("skew") or 0.0)
            except (TypeError, ValueError):
                skew = 0.0
    elif isinstance(data, dict) and isinstance(data.get("tokens"), list):
        raw_tokens = data["tokens"]
        try:
            skew = float(data.get("skew") or 0.0)
        except (TypeError, ValueError):
            skew = 0.0
    elif isinstance(data, list):
        raw_tokens = data

    boxes: list[list[float]] = []
    for tok in raw_tokens:
        if isinstance(tok, (list, tuple)) and len(tok) >= 5:
            conf = float(tok[5]) if len(tok) >= 6 and tok[5] is not None else 1.0
            if conf < 0.30:
                continue
            b = _valid_box(tok[1:5])
        elif isinstance(tok, dict):
            conf = float(tok.get("conf", 1.0) or 1.0)
            if conf < 0.30:
                continue
            b = _valid_box(tok.get("box") or tok.get("bbox"))
        else:
            b = None
        if b is None:
            continue
        bh = b[3] - b[1]
        if bh < 2.0 or bh > 80.0:
            continue
        boxes.append(b)
    return boxes, skew


def _load_element_lines_json(el_dir: Path) -> tuple[list[dict[str, Any]], dict[str, list[float]]]:
    """Load ink-fitted line boxes and block hull boxes from ``lines.json`` if present."""
    lj_path = el_dir / "lines.json"
    if not lj_path.exists():
        return [], {}
    try:
        data = json.loads(lj_path.read_text(encoding="utf-8"))
    except Exception:
        return [], {}

    fitted_lines: list[dict[str, Any]] = []
    block_boxes: dict[str, list[float]] = {}
    raw_lines = data.get("lines")
    if isinstance(raw_lines, dict):
        for rid, entries in raw_lines.items():
            row_boxes: list[list[float]] = []
            for entry in entries or []:
                if not isinstance(entry, dict):
                    continue
                vb = _valid_box(entry.get("box"))
                if vb is not None and (vb[3] - vb[1]) <= 70.0:
                    fitted_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                    row_boxes.append(vb)
            u = _union_boxes(row_boxes)
            if u is not None:
                block_boxes[str(rid)] = u

    raw_blocks = data.get("blocks")
    if isinstance(raw_blocks, dict):
        for rid, binfo in raw_blocks.items():
            if str(rid) not in block_boxes and isinstance(binfo, dict):
                vb = _valid_box(binfo.get("box"))
                if vb is not None:
                    block_boxes[str(rid)] = vb

    return fitted_lines, block_boxes


def _cluster_words_into_lines(
    word_boxes: Sequence[list[float]],
    skew: float = 0.0,
    *,
    min_gutter_pm: float = 26.0,
    gutter_height_mult: float = 2.2,
) -> list[dict[str, Any]]:
    """Cluster fitted tokens into deskewed text lines, splitting across column gutters.

    Using a gutter threshold of ``max(26 permille, 2.2 * median_line_height)``
    keeps normal prose/heading word runs intact while preventing table cells or
    multi-column text from merging across wide horizontal whitespace.
    """
    if not word_boxes:
        return []

    def _deskew_yc(b: Sequence[float]) -> float:
        xc = 0.5 * (b[0] + b[2])
        yc = 0.5 * (b[1] + b[3])
        return yc - skew * (xc - 500.0)

    ordered = sorted(word_boxes, key=lambda b: (_deskew_yc(b), b[0]))
    y_groups: list[list[list[float]]] = []
    group_stats: list[tuple[float, float]] = []

    for b in ordered:
        yc = _deskew_yc(b)
        bh = b[3] - b[1]
        best_i = -1
        best_dist = 1e9
        for gi in range(len(y_groups) - 1, -1, -1):
            gyc, gh = group_stats[gi]
            tol = max(3.5, 0.48 * min(bh, gh))
            dist = abs(yc - gyc)
            if dist <= tol and dist < best_dist:
                best_dist = dist
                best_i = gi
            elif yc - gyc > max(18.0, 2.5 * bh):
                break
        if best_i >= 0:
            grp = y_groups[best_i]
            grp.append(b)
            med_h = float(np.median([x[3] - x[1] for x in grp]))
            mean_yc = float(np.mean([_deskew_yc(x) for x in grp]))
            group_stats[best_i] = (mean_yc, med_h)
        else:
            y_groups.append([b])
            group_stats.append((yc, bh))

    lines: list[dict[str, Any]] = []
    for grp in y_groups:
        grp.sort(key=lambda b: b[0])
        med_h = float(np.median([b[3] - b[1] for b in grp]))
        gap_thresh = max(min_gutter_pm, gutter_height_mult * med_h)

        cur: list[list[float]] = [grp[0]]
        sub_lines: list[list[list[float]]] = []
        for b in grp[1:]:
            prev_x1 = max(x[2] for x in cur)
            if (b[0] - prev_x1) > gap_thresh:
                sub_lines.append(cur)
                cur = [b]
            else:
                cur.append(b)
        sub_lines.append(cur)

        for seg in sub_lines:
            quad = _tilted_quad_from_boxes(seg, skew_hint=skew)
            if quad is None:
                continue
            box, poly = quad
            if (box[2] - box[0]) < 4.0 or (box[3] - box[1]) < 2.5:
                continue
            lines.append({"box": box, "poly": poly})
    return lines


def _drop_container_lines(lines: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop multi-line container boxes that enclose two or more distinct smaller lines."""
    n = len(lines)
    if n < 3:
        return list(lines)
    boxes = [ln["box"] for ln in lines]
    heights = [b[3] - b[1] for b in boxes]
    areas = [max(1e-6, _box_area(b)) for b in boxes]
    drop: set[int] = set()
    for i in range(n):
        ab = boxes[i]
        ah = heights[i]
        ax0, ay0, ax1, ay1 = ab
        covered_boxes: list[list[float]] = []
        for j in range(n):
            if i == j:
                continue
            bh = heights[j]
            if bh >= 0.7 * ah:
                continue
            bb = boxes[j]
            if bb[2] <= ax0 or bb[0] >= ax1 or bb[3] <= ay0 or bb[1] >= ay1:
                continue
            inter = _box_intersection(ab, bb)
            if inter / areas[j] > 0.7:
                if all(box_iou(bb, prev) < 0.3 for prev in covered_boxes):
                    covered_boxes.append(bb)
                    if len(covered_boxes) >= 2:
                        drop.add(i)
                        break
    return [ln for i, ln in enumerate(lines) if i not in drop]


def _dedup_lines(
    primary_lines: Sequence[dict[str, Any]],
    extra_lines: Sequence[dict[str, Any]],
    iou_thresh: float = 0.45,
    contain_thresh: float = 0.65,
) -> list[dict[str, Any]]:
    """Combine and deduplicate text lines, preferring ink-fitted lines.json boxes."""
    # Remove multi-line container blocks before deduplication so they cannot suppress child lines
    n_primary = len(primary_lines)
    combined = list(primary_lines) + list(extra_lines)
    if len(combined) >= 3:
        tagged = [(idx < n_primary, ln) for idx, ln in enumerate(combined)]
        filtered_boxes = _drop_container_lines(combined)
        kept_ids = {id(ln) for ln in filtered_boxes}
        primary_clean = [ln for is_p, ln in tagged if is_p and id(ln) in kept_ids]
        extra_clean = [ln for is_p, ln in tagged if not is_p and id(ln) in kept_ids]
    else:
        primary_clean = list(primary_lines)
        extra_clean = list(extra_lines)

    kept: list[dict[str, Any]] = []

    def _is_dup(cand: dict[str, Any]) -> bool:
        cb = cand["box"]
        ca = max(1e-6, _box_area(cb))
        ch = cb[3] - cb[1]
        for prev in kept:
            pb = prev["box"]
            if box_iou(cb, pb) >= iou_thresh:
                return True
            inter = _box_intersection(cb, pb)
            ph = pb[3] - pb[1]
            if inter / ca >= contain_thresh and ph <= 2.4 * max(ch, 1.0):
                return True
            pa = max(1e-6, _box_area(pb))
            if inter / pa >= contain_thresh and ch <= 2.4 * max(ph, 1.0):
                return True
        return False

    for ln in primary_clean:
        if not _is_dup(ln):
            kept.append(ln)
    for ln in extra_clean:
        if not _is_dup(ln):
            kept.append(ln)

    kept = _drop_container_lines(kept)
    kept.sort(key=lambda ln: (round(0.5 * (ln["box"][1] + ln["box"][3]) / 6.0), ln["box"][0]))
    return kept


def _load_base_reading(el_dir: Path, st: dict[str, Any]) -> dict[str, Any] | None:
    base_id = st.get("base")
    if not base_id:
        return None
    rd_path = el_dir / "readings" / f"{base_id}.json"
    if not rd_path.exists():
        return None
    try:
        return json.loads(rd_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _base_reading_boxes(rd: dict[str, Any] | None) -> dict[str, list[float]]:
    if not rd:
        return {}
    out: dict[str, list[float]] = {}
    for row in rd.get("rows") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        rid = str(row["id"])
        box = _valid_box(row.get("box"))
        if box is None and isinstance(row.get("box_2d"), (list, tuple)) and len(row["box_2d"]) == 4:
            ymin, xmin, ymax, xmax = row["box_2d"]
            box = _valid_box([xmin, ymin, xmax, ymax])
        if box is not None:
            out[rid] = box
    return out


def _part_element_name(part_ref: Any) -> str | None:
    if not part_ref:
        return None
    s = str(part_ref).strip()
    if not s:
        return None
    return s.rsplit("/", 1)[-1]


def _extract_page_annotations(
    lib_root: Path,
    slug: str,
    pnum: int,
    *,
    include_undecided: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Extract cleaned ground-truth regions and text-line polygons for one page."""
    import diga.blocks as blocks_mod
    import diga.element as element
    import diga.items as items
    import diga.lib as lib
    import diga.pin as pin

    pdir = lib_root / "sources" / slug / "pages" / f"{pnum:04d}"
    if not pdir.is_dir():
        return None

    live_elements: list[tuple[str, Path, Any, dict[str, Any], dict[str, Any] | None]] = []
    retired_names: set[str] = set()
    with lib.home_override(lib_root):
        for el_dir in sorted(pdir.iterdir()):
            if not el_dir.is_dir() or not (el_dir / "events.jsonl").exists():
                continue
            el_name = el_dir.name
            if items.working_copy(el_name):
                continue
            try:
                el = element.Element(lib.Ref(slug, pnum, el_name))
                st = el.state()
            except Exception:
                continue
            if st.get("retired"):
                retired_names.add(el_name)
                continue
            try:
                if items.rough_layer(el, st):
                    continue
            except Exception:
                pass

            n_undecided = sum(1 for iss in el.open_issues() if not iss.get("decision"))
            if not include_undecided and n_undecided > 0:
                return None

            side = None
            try:
                side = pin.load(el, st)
            except Exception:
                side = None
            if side is None and (el_dir / "pin.json").exists():
                try:
                    side = json.loads((el_dir / "pin.json").read_text(encoding="utf-8"))
                except Exception:
                    side = None
            live_elements.append((el_name, el_dir, el, st, side))

        if not live_elements:
            return None

        regions: list[dict[str, Any]] = []
        standalone_names: set[str] = set()
        explicit_table_boxes: list[list[float]] = []
        explicit_figure_boxes: list[list[float]] = []
        fitted_lines: list[dict[str, Any]] = []
        fallback_pin_lines: list[dict[str, Any]] = []
        text_elements: list[tuple[str, Path, Any, dict[str, Any], dict[str, Any] | None]] = []

        # Pass 1: standalone table, figure, head, and footnotes elements
        for el_name, el_dir, el, st, side in live_elements:
            low = el_name.lower()
            el_kind = str(st.get("kind") or "").lower()

            is_figure = el_kind == "figure" or low == "figure" or low.startswith("fig")
            is_head = low == "head" or low.startswith("head")
            is_fn = low in ("footnotes", "footnote", "notes", "note") or low.startswith(
                ("footnote", "fn", "note")
            )
            is_blocks_or_text = (
                low in ("text", "blocks", "build")
                or (el_kind == "text" and bool(st.get("roles")))
                or (el_kind == "text" and not is_figure and not is_head and not is_fn)
            )

            if is_figure:
                standalone_names.add(el_name)
                reg_box = None
                try:
                    rb, _ = el.region()
                    reg_box = _valid_box(rb)
                except Exception:
                    reg_box = None
                if reg_box is None and isinstance(st.get("figure"), dict):
                    reg_box = _valid_box(st["figure"].get("box"))
                if reg_box is None and side:
                    cboxes = [_valid_box(c.get("box")) for c in (side.get("cells") or [])]
                    reg_box = _union_boxes([b for b in cboxes if b is not None])
                if reg_box is not None:
                    regions.append(
                        {"label": "figure", "box": reg_box, "poly": _box_to_poly(reg_box)}
                    )
                    explicit_figure_boxes.append(reg_box)
                continue

            if is_head:
                standalone_names.add(el_name)
                lj_lines, _ = _load_element_lines_json(el_dir)
                fitted_lines.extend(lj_lines)

                head_boxes: list[list[float]] = [ln["box"] for ln in lj_lines]
                if not head_boxes and side:
                    for c in side.get("cells") or []:
                        sub_list = c.get("boxes")
                        if isinstance(sub_list, list) and sub_list:
                            for sb in sub_list:
                                vb = _valid_box(sb)
                                if vb is not None:
                                    head_boxes.append(vb)
                                    fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                        else:
                            vb = _valid_box(c.get("box"))
                            if vb is not None:
                                head_boxes.append(vb)
                                if (vb[3] - vb[1]) <= 55.0:
                                    fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                if not head_boxes:
                    for vb_raw in (st.get("boxes") or {}).values():
                        vb = _valid_box(vb_raw)
                        if vb is not None:
                            head_boxes.append(vb)
                if not head_boxes:
                    try:
                        rb, _ = el.region()
                        vb = _valid_box(rb)
                        if vb is not None:
                            head_boxes.append(vb)
                    except Exception:
                        pass

                # Merge at element level: at most 1 running_head (y1 <= 110) + 1 heading (y1 > 110)
                rh_boxes = [b for b in head_boxes if b[3] <= 110.0]
                hd_boxes = [b for b in head_boxes if b[3] > 110.0]
                rh_union = _union_boxes(rh_boxes, pad=2.0)
                hd_union = _union_boxes(hd_boxes, pad=2.0)
                if rh_union is not None:
                    regions.append(
                        {"label": "running_head", "box": rh_union, "poly": _box_to_poly(rh_union)}
                    )
                if hd_union is not None:
                    regions.append(
                        {"label": "heading", "box": hd_union, "poly": _box_to_poly(hd_union)}
                    )
                continue

            if is_fn:
                standalone_names.add(el_name)
                lj_lines, _ = _load_element_lines_json(el_dir)
                fitted_lines.extend(lj_lines)

                fn_boxes: list[list[float]] = [ln["box"] for ln in lj_lines]
                if not fn_boxes and side:
                    for c in side.get("cells") or []:
                        sub_list = c.get("boxes")
                        if isinstance(sub_list, list) and sub_list:
                            for sb in sub_list:
                                vb = _valid_box(sb)
                                if vb is not None:
                                    fn_boxes.append(vb)
                                    fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                        else:
                            vb = _valid_box(c.get("box"))
                            if vb is not None:
                                fn_boxes.append(vb)
                                if (vb[3] - vb[1]) <= 55.0:
                                    fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                if not fn_boxes:
                    for vb_raw in (st.get("boxes") or {}).values():
                        vb = _valid_box(vb_raw)
                        if vb is not None:
                            fn_boxes.append(vb)
                reg_box = _union_boxes(fn_boxes, pad=2.0)
                if reg_box is None:
                    try:
                        rb, _ = el.region()
                        reg_box = _valid_box(rb)
                    except Exception:
                        reg_box = None
                if reg_box is not None:
                    regions.append(
                        {"label": "footnote", "box": reg_box, "poly": _box_to_poly(reg_box)}
                    )
                continue

            if is_blocks_or_text:
                text_elements.append((el_name, el_dir, el, st, side))
                continue

            # Standalone table element
            standalone_names.add(el_name)
            valid_body_boxes: list[list[float]] = []
            ink_cell_boxes: list[list[float]] = []
            raw_header_boxes: list[list[float]] = []
            skew_val = 0.0

            if side:
                try:
                    skew_val = float(side.get("skew") or 0.0)
                except (TypeError, ValueError):
                    skew_val = 0.0
                for c in side.get("cells") or []:
                    status = str(c.get("status") or "")
                    how = str(c.get("how") or "")
                    if not _is_valid_table_pin(status, how):
                        continue
                    vb = _valid_box(c.get("box"))
                    if vb is None:
                        continue
                    valid_body_boxes.append(vb)
                    if status in _INK_PIN_STATUS or how in _TRUSTED_PIN_HOW:
                        ink_cell_boxes.append(vb)
                for hc in side.get("header") or []:
                    vb = _valid_box(hc.get("box"))
                    if vb is not None:
                        raw_header_boxes.append(vb)

            try:
                hand = pin.agent_boxes(el, st)
            except Exception:
                hand = {}
            for (_rid, _cid), h in hand.items():
                vb = _valid_box(h.get("box"))
                if vb is not None:
                    valid_body_boxes.append(vb)
                    ink_cell_boxes.append(vb)

            try:
                hand_hdr = pin.agent_boxes(el, st, header=True, side=side)
            except Exception:
                hand_hdr = {}
            for (rid, _hk), h in hand_hdr.items():
                if rid == "header":
                    vb = _valid_box(h.get("box"))
                    if vb is not None:
                        raw_header_boxes.append(vb)

            region_box = None
            try:
                rb, _ = el.region()
                region_box = _valid_box(rb)
            except Exception:
                region_box = None

            is_subpage = region_box is not None and (
                (region_box[2] - region_box[0]) < 950.0
                or (region_box[3] - region_box[1]) < 900.0
            )
            if is_subpage and region_box is not None and valid_body_boxes:
                rx0, ry0, rx1, ry1 = region_box
                in_reg_body = [
                    b
                    for b in valid_body_boxes
                    if (
                        b[0] >= rx0 - 45.0
                        and b[2] <= rx1 + 45.0
                        and b[1] >= ry0 - 45.0
                        and b[3] <= ry1 + 45.0
                    )
                ]
                if len(in_reg_body) >= max(1, len(valid_body_boxes) // 2):
                    valid_body_boxes = in_reg_body
                    raw_header_boxes = [
                        hb
                        for hb in raw_header_boxes
                        if (
                            hb[0] >= rx0 - 45.0
                            and hb[2] <= rx1 + 45.0
                            and hb[1] >= ry0 - 45.0
                            and hb[3] <= ry1 + 45.0
                        )
                    ]

            # Retain header boxes only when spatially near this table's body
            kept_header_boxes: list[list[float]] = []
            body_union = _union_boxes(valid_body_boxes)
            if body_union is not None:
                bx0, by0, bx1, by1 = body_union
                for hb in raw_header_boxes:
                    if (
                        hb[1] >= by0 - 180.0
                        and hb[3] <= by1 + 20.0
                        and hb[0] >= bx0 - 80.0
                        and hb[2] <= bx1 + 80.0
                    ):
                        kept_header_boxes.append(hb)
            else:
                kept_header_boxes = list(raw_header_boxes)

            pin_box = _union_boxes(valid_body_boxes + kept_header_boxes, pad=2.5)
            if pin_box is None:
                fallback_boxes = [
                    vb
                    for vb in (_valid_box(x) for x in (st.get("boxes") or {}).values())
                    if vb is not None
                ]
                if not fallback_boxes:
                    fallback_boxes = list(_base_reading_boxes(_load_base_reading(el_dir, st)).values())
                pin_box = _union_boxes(fallback_boxes, pad=2.5)

            # Trust sub-page el.region() when pin_box strongly disagrees (< 0.25 IoU)
            final_box = pin_box
            if region_box is not None:
                if final_box is None:
                    final_box = region_box
                elif is_subpage and box_iou(final_box, region_box) < 0.25:
                    final_box = region_box

            if final_box is not None:
                regions.append(
                    {"label": "table", "box": final_box, "poly": _box_to_poly(final_box)}
                )
                explicit_table_boxes.append(final_box)

            # Gutter-split fallback lines from table cells/headers (used when words JSON is absent)
            tbl_tokens = ink_cell_boxes + kept_header_boxes
            if tbl_tokens:
                fallback_pin_lines.extend(_cluster_words_into_lines(tbl_tokens, skew=skew_val))

        # Pass 2: text / blocks / build elements (with part-link deduplication)
        # Process plain prose elements first so standalone_names includes them before build
        plain_text = [
            t for t in text_elements if t[0].lower() not in ("build", "blocks") and not t[3].get("roles")
        ]
        structured_text = [
            t for t in text_elements if t[0].lower() in ("build", "blocks") or bool(t[3].get("roles"))
        ]

        for el_name, el_dir, el, st, side in plain_text:
            standalone_names.add(el_name)
            lj_lines, _ = _load_element_lines_json(el_dir)
            fitted_lines.extend(lj_lines)

            all_boxes = [ln["box"] for ln in lj_lines]
            if not all_boxes and side:
                for c in side.get("cells") or []:
                    sub_list = c.get("boxes")
                    if isinstance(sub_list, list) and sub_list:
                        for sb in sub_list:
                            vb = _valid_box(sb)
                            if vb is not None:
                                all_boxes.append(vb)
                                fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                    else:
                        vb = _valid_box(c.get("box"))
                        if vb is not None:
                            all_boxes.append(vb)
                            if (vb[3] - vb[1]) <= 55.0:
                                fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
            if not all_boxes:
                for vb_raw in (st.get("boxes") or {}).values():
                    vb = _valid_box(vb_raw)
                    if vb is not None:
                        all_boxes.append(vb)
            reg_box = _union_boxes(all_boxes, pad=2.0)
            if reg_box is None:
                try:
                    rb, _ = el.region()
                    reg_box = _valid_box(rb)
                except Exception:
                    reg_box = None
            if reg_box is not None:
                lbl = (
                    "running_head"
                    if (el_name.lower() == "page" and reg_box[3] <= 110.0)
                    else "paragraph"
                )
                regions.append(
                    {"label": lbl, "box": reg_box, "poly": _box_to_poly(reg_box)}
                )

        for el_name, el_dir, el, st, side in structured_text:
            lj_lines, lj_block_boxes = _load_element_lines_json(el_dir)
            fitted_lines.extend(lj_lines)

            base_rd = _load_base_reading(el_dir, st)
            rd_boxes = _base_reading_boxes(base_rd)
            st_boxes = st.get("boxes") or {}
            roles_map = st.get("roles") or {}
            rows_map = st.get("rows") or {}

            try:
                said = blocks_mod.build_said(st, base_rd)
            except Exception:
                said = {}

            pin_by_row: dict[str, dict[str, Any]] = {}
            if side:
                for c in side.get("cells") or []:
                    rid = str(c.get("row") or "")
                    if rid and rid not in pin_by_row:
                        pin_by_row[rid] = c

            for rid, row_vals in rows_map.items():
                rid_s = str(rid)
                binfo = said.get(rid_s) or {}

                # Skip build/blocks rows linking to an already-extracted standalone or retired part
                linked_name = _part_element_name(binfo.get("part"))
                if linked_name and (linked_name in standalone_names or linked_name in retired_names):
                    continue

                raw_role = roles_map.get(rid_s)
                if isinstance(raw_role, dict):
                    role_str = str(raw_role.get("role") or binfo.get("role") or "paragraph")
                else:
                    role_str = str(raw_role or binfo.get("role") or "paragraph")
                mapped = _BLOCK_ROLE_MAP.get(role_str.strip().lower(), "paragraph")

                b_box = lj_block_boxes.get(rid_s)
                pc = pin_by_row.get(rid_s)
                if pc is not None:
                    sub_list = pc.get("boxes")
                    if isinstance(sub_list, list) and sub_list:
                        valid_subs = [
                            b for b in (_valid_box(x) for x in sub_list) if b is not None
                        ]
                        if not lj_lines:
                            for sb in valid_subs:
                                fallback_pin_lines.append({"box": sb, "poly": _box_to_poly(sb)})
                        if b_box is None:
                            b_box = _union_boxes(valid_subs)
                    elif b_box is None:
                        vb = _valid_box(pc.get("box"))
                        if vb is not None:
                            b_box = vb
                            if not lj_lines and (vb[3] - vb[1]) <= 55.0:
                                fallback_pin_lines.append({"box": vb, "poly": _box_to_poly(vb)})
                if b_box is None:
                    b_box = _valid_box(st_boxes.get(rid_s))
                if b_box is None:
                    b_box = rd_boxes.get(rid_s)
                if b_box is None:
                    continue

                row_txt = ""
                if isinstance(row_vals, dict):
                    row_txt = str(row_vals.get("text") or "").strip()

                if mapped == "table" or row_txt == "\u25a6":
                    b_area = max(1e-6, _box_area(b_box))
                    covered_tbl = any(
                        box_iou(b_box, tb) >= 0.35
                        or (_box_intersection(b_box, tb) / b_area) >= 0.50
                        for tb in explicit_table_boxes
                    )
                    covered_fig = any(
                        box_iou(b_box, fb) >= 0.35
                        or (_box_intersection(b_box, fb) / b_area) >= 0.50
                        for fb in explicit_figure_boxes
                    )
                    if covered_tbl or covered_fig:
                        continue
                    if row_txt == "\u25a6" and mapped != "table":
                        continue
                    if mapped == "table" and (b_box[3] - b_box[1]) < 35.0:
                        continue

                regions.append(
                    {"label": mapped, "box": b_box, "poly": _box_to_poly(b_box)}
                )
                if mapped == "table":
                    explicit_table_boxes.append(b_box)

    # Pass 3: combine lines.json ink-fitted boxes with gutter-split words/p*.json clusters
    word_boxes, word_skew = _load_page_words(lib_root, slug, pnum)
    word_lines = _cluster_words_into_lines(word_boxes, skew=word_skew)
    secondary_lines = word_lines + fallback_pin_lines
    lines = _dedup_lines(fitted_lines, secondary_lines)

    if not regions and not lines:
        return None
    regions.sort(key=lambda r: (r["box"][1], r["box"][0]))
    return regions, lines


def _harvest_book_worker(
    args: tuple[str, str, str, int, list[int] | None, bool]
) -> list[dict[str, Any]]:
    """Worker: render accepted pages of one book and extract layout + text-line records."""
    import pymupdf

    lib_root_s, slug, split_out_s, dpi, accepted_pages_list, include_undecided = args
    lib_root = Path(lib_root_s)
    split_out = Path(split_out_s)
    pdf_path = _load_source_pdf_path(lib_root, slug)
    if pdf_path is None:
        return []

    pages_root = lib_root / "sources" / slug / "pages"
    if not pages_root.is_dir():
        return []
    accepted_set = set(accepted_pages_list) if accepted_pages_list is not None else None
    page_dirs = sorted(p for p in pages_root.iterdir() if p.is_dir() and p.name.isdigit())
    if not page_dirs:
        return []

    img_dir = split_out / "images" / slug
    img_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    records: list[dict[str, Any]] = []
    try:
        for pdir in page_dirs:
            pnum = int(pdir.name)
            if pnum < 1 or pnum > len(doc):
                continue
            if accepted_set is not None and pnum not in accepted_set:
                continue
            ann = _extract_page_annotations(
                lib_root, slug, pnum, include_undecided=include_undecided
            )
            if ann is None:
                continue
            regions, lines = ann
            fname = f"p{pnum:04d}.jpg"
            img_path = img_dir / fname
            if img_path.is_file() and img_path.stat().st_size > 0:
                with Image.open(img_path) as existing:
                    width, height = existing.size
            else:
                page = doc[pnum - 1]
                pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                img.save(img_path, format="JPEG", quality=90)
                width, height = pix.width, pix.height
            records.append(
                {
                    "image": f"images/{slug}/{fname}",
                    "slug": slug,
                    "page": pnum,
                    "width": width,
                    "height": height,
                    "regions": regions,
                    "lines": lines,
                }
            )
    finally:
        doc.close()
    return records


def harvest_dataset(
    lib_root: Path,
    out_dir: Path,
    *,
    dpi: int = 150,
    workers: int = 8,
    splits_path: Path | None = None,
    include_undecided: bool = False,
) -> dict[str, Any]:
    """Harvest layout + text-line manifests under ``out_dir/{train,val,test}``.

    Enforces strict book, edition-group, and PDF sha256 disjointness via
    ``splits.toml`` before writing a single page.
    """
    from .dataset import load_splits_config, resolve_splits

    cfg = load_splits_config(splits_path)
    pre_harness_allow = frozenset(cfg.get("pre_harness_allow") or [])
    train_books, val_books, test_books = resolve_splits(lib_root, splits_path=splits_path)
    split_map = {"train": train_books, "val": val_books, "test": test_books}

    out_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, Any] = {"dpi": dpi, "splits": {}}

    for split_name, books in split_map.items():
        split_out = out_dir / split_name
        split_out.mkdir(parents=True, exist_ok=True)
        tasks: list[tuple[str, str, str, int, list[int] | None, bool]] = []
        for slug in books:
            if not (lib_root / "sources" / slug / "pages").is_dir():
                continue
            acc_pages = _accepted_pages_for_book(lib_root, slug, pre_harness_allow)
            if acc_pages is not None and len(acc_pages) == 0:
                continue
            tasks.append(
                (
                    str(lib_root),
                    slug,
                    str(split_out),
                    int(dpi),
                    sorted(acc_pages) if acc_pages is not None else None,
                    bool(include_undecided),
                )
            )

        all_recs: list[dict[str, Any]] = []
        if workers <= 1 or len(tasks) <= 1:
            for t in tasks:
                all_recs.extend(_harvest_book_worker(t))
        else:
            with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
                futs = [pool.submit(_harvest_book_worker, t) for t in tasks]
                for fut in as_completed(futs):
                    all_recs.extend(fut.result())

        all_recs.sort(key=lambda r: (r["slug"], r["page"]))
        manifest_path = split_out / "manifest.jsonl"
        with manifest_path.open("w", encoding="utf-8") as mf:
            for rec in all_recs:
                mf.write(json.dumps(rec, ensure_ascii=False) + "\n")

        cls_counts = {c: 0 for c in LAYOUT_CLASSES}
        multi_tbl_pages = 0
        total_lines = 0
        for rec in all_recs:
            n_tbl = 0
            for reg in rec["regions"]:
                lbl = reg["label"]
                if lbl in cls_counts:
                    cls_counts[lbl] += 1
                if lbl == "table":
                    n_tbl += 1
            if n_tbl >= 2:
                multi_tbl_pages += 1
            total_lines += len(rec["lines"])

        split_stat = {
            "books": sorted({r["slug"] for r in all_recs}),
            "pages": len(all_recs),
            "multi_table_pages": multi_tbl_pages,
            "regions": cls_counts,
            "lines": total_lines,
        }
        stats["splits"][split_name] = split_stat
        print(
            f"[harvest:{split_name}] books={len(split_stat['books'])} pages={len(all_recs)} "
            f"multi_table_pages={multi_tbl_pages} regions={cls_counts} lines={total_lines}",
            flush=True,
        )

    (out_dir / "harvest_stats.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return stats


# ---------------------------------------------------------------------------
# Target Map Generation, Figure Copy-Paste & Geometric/Scan Augmentation
# ---------------------------------------------------------------------------


def _transform_poly_affine(
    poly: Sequence[Sequence[float]],
    mat: np.ndarray,
    w: int,
    h: int,
    flip_h: bool = False,
) -> list[list[float]] | None:
    """Apply optional horizontal flip + pixel affine matrix ``M`` to a permille polygon."""
    pts = np.asarray(poly, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 3:
        return None
    if flip_h:
        pts = pts.copy()
        pts[:, 0] = 1000.0 - pts[:, 0]
    px = np.empty_like(pts)
    px[:, 0] = pts[:, 0] * float(w) / 1000.0
    px[:, 1] = pts[:, 1] * float(h) / 1000.0

    ones = np.ones((len(px), 1), dtype=np.float64)
    hom = np.hstack([px, ones])
    warped = hom @ mat.T
    orig_w = max(1e-3, float(warped[:, 0].max() - warped[:, 0].min()))
    orig_h = max(1e-3, float(warped[:, 1].max() - warped[:, 1].min()))

    pm = np.empty_like(warped)
    pm[:, 0] = np.clip(warped[:, 0] * 1000.0 / float(w), 0.0, 1000.0)
    pm[:, 1] = np.clip(warped[:, 1] * 1000.0 / float(h), 0.0, 1000.0)

    cw = float(pm[:, 0].max() - pm[:, 0].min()) * float(w) / 1000.0
    ch = float(pm[:, 1].max() - pm[:, 1].min()) * float(h) / 1000.0
    if (cw * ch) < 0.25 * (orig_w * orig_h):
        return None
    if (pm[:, 0].max() - pm[:, 0].min()) < 3.0 or (pm[:, 1].max() - pm[:, 1].min()) < 2.0:
        return None
    return [[round(float(x), 1), round(float(y), 1)] for x, y in pm]


def build_layout_targets(
    regions: Sequence[dict[str, Any]],
    lines: Sequence[dict[str, Any]],
    feat_h: int,
    feat_w: int,
    *,
    region_shrink: float = 0.30,
    line_scale: int = 2,
    line_shrink_frac: float = 0.25,
    line_min_thickness_px: float = 1.0,
    thresh_min: float = 0.3,
    thresh_max: float = 0.7,
    occluder_boxes: Sequence[Sequence[float]] = (),
) -> dict[str, np.ndarray]:
    """Rasterize stride-4 region semantic/core maps and stride-2 DBNet text-line maps."""
    reg_sem = np.zeros((NUM_LAYOUT_CLASSES, feat_h, feat_w), dtype=np.uint8)
    reg_core = np.zeros((NUM_LAYOUT_CLASSES, feat_h, feat_w), dtype=np.uint8)
    inst_dil_count = np.zeros((NUM_LAYOUT_CLASSES, feat_h, feat_w), dtype=np.uint16)
    scale = np.array([float(feat_w) / 1000.0, float(feat_h) / 1000.0], dtype=np.float64)

    fig_idx = CLASS_TO_IDX["figure"]
    occ_mask = np.zeros((feat_h, feat_w), dtype=np.uint8)
    for ob in occluder_boxes:
        pts_px = np.asarray(_box_to_poly(ob), dtype=np.float64) * scale - 0.5
        rasterize_polygon_exact(occ_mask, pts_px, value=1, supersample=4)

    regs_by_cls: dict[int, list[Sequence[Sequence[float]]]] = {}
    for reg in regions:
        ci = CLASS_TO_IDX.get(str(reg.get("label") or ""))
        if ci is None:
            continue
        poly = reg.get("poly") or (_box_to_poly(reg["box"]) if reg.get("box") else None)
        if not poly or len(poly) < 3:
            continue
        regs_by_cls.setdefault(ci, []).append(poly)

    min_span_pm = max(6.0, 1.5 * 1000.0 / float(min(feat_h, feat_w)))
    gap_k = max(5, int(round(min(feat_h, feat_w) * 0.05)) | 1)
    gap_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (gap_k, gap_k))

    for ci, polys in regs_by_cls.items():
        multi_inst = len(polys) >= 2
        for poly in polys:
            pts_px = np.asarray(poly, dtype=np.float64) * scale - 0.5
            rasterize_polygon_exact(reg_sem[ci], pts_px, value=1, supersample=4)

            core_poly = shrink_region_polygon(
                poly, shrink_ratio=region_shrink, min_span_pm=min_span_pm
            )
            core_px = core_poly * scale - 0.5
            rasterize_polygon_exact(reg_core[ci], core_px, value=1, supersample=4)

            if multi_inst:
                inst_m = np.zeros((feat_h, feat_w), dtype=np.uint8)
                rasterize_polygon_exact(inst_m, pts_px, value=1, supersample=4)
                dil_m = cv2.dilate(inst_m, gap_kernel, iterations=1)
                inst_dil_count[ci] += (dil_m > 0).astype(np.uint16)

    line_h = int(feat_h) * max(1, int(line_scale))
    line_w = int(feat_w) * max(1, int(line_scale))
    line_scale_xy = np.array([float(line_w) / 1000.0, float(line_h) / 1000.0], dtype=np.float64)
    line_full = np.zeros((line_h, line_w), dtype=np.uint8)
    line_shrunk = np.zeros((line_h, line_w), dtype=np.uint8)
    for ln in lines:
        poly = ln.get("poly") or (_box_to_poly(ln["box"]) if ln.get("box") else None)
        if not poly or len(poly) < 3:
            continue
        pts_px = np.asarray(poly, dtype=np.float64) * line_scale_xy - 0.5
        rasterize_polygon_exact(line_full, pts_px, value=1, supersample=4)
        shrunk_px, _ = shrink_line_polygon_px(
            pts_px,
            shrink_frac=line_shrink_frac,
            min_thickness_px=line_min_thickness_px,
        )
        rasterize_polygon_exact(line_shrunk, shrunk_px, value=1, supersample=4)

    # Clear occluded non-figure masks under copy-pasted figure patches so targets stay consistent
    if occ_mask.any():
        occ_b = occ_mask > 0
        for ci in range(NUM_LAYOUT_CLASSES):
            if ci != fig_idx:
                reg_sem[ci][occ_b] = 0
                reg_core[ci][occ_b] = 0
                inst_dil_count[ci][occ_b] = 0
        if (line_h, line_w) == (feat_h, feat_w):
            occ_line_b = occ_b
        else:
            occ_line_b = (
                cv2.resize(occ_mask, (line_w, line_h), interpolation=cv2.INTER_NEAREST) > 0
            )
        line_full[occ_line_b] = 0
        line_shrunk[occ_line_b] = 0

    # Emphasize core-border moats inside semantic footprints (5x) and inter-instance gaps (8x)
    core_weight = np.ones((NUM_LAYOUT_CLASSES, feat_h, feat_w), dtype=np.float32)
    core_gap_mask = (reg_sem > 0) & (reg_core == 0)
    core_weight[core_gap_mask] = 5.0
    inter_inst_gap = (inst_dil_count >= 2) & (reg_core == 0)
    core_weight[inter_inst_gap] = 8.0

    line_weight = np.ones((line_h, line_w), dtype=np.float32)
    if line_full.any():
        k3 = np.ones((3, 3), dtype=np.uint8)
        dil = cv2.dilate(line_full, k3, iterations=1)
        ero = cv2.erode(line_full, k3, iterations=1)
        edge = (dil ^ ero).astype(np.uint8)
        band = (cv2.dilate(line_full, np.ones((5, 5), dtype=np.uint8), iterations=1) > 0) & (
            line_shrunk == 0
        )
        line_weight[band] = 3.0
        thresh_mask = (band | (edge > 0)).astype(np.float32)
        dist = cv2.distanceTransform((edge == 0).astype(np.uint8), cv2.DIST_L2, 3)
        norm_d = np.clip(dist / 2.5, 0.0, 1.0)
        thresh_gt = (
            thresh_min + (1.0 - norm_d) * (thresh_max - thresh_min)
        ).astype(np.float32) * thresh_mask + thresh_min * (1.0 - thresh_mask)
    else:
        thresh_mask = np.zeros((line_h, line_w), dtype=np.float32)
        thresh_gt = np.full((line_h, line_w), thresh_min, dtype=np.float32)

    return {
        "region_sem": reg_sem.astype(np.float32),
        "region_core": reg_core.astype(np.float32),
        "core_weight": core_weight,
        "line_prob": line_shrunk.astype(np.float32)[None, :, :],
        "line_thresh": thresh_gt[None, :, :],
        "line_thresh_mask": thresh_mask[None, :, :],
        "line_weight": line_weight[None, :, :],
    }


def _paste_figure_patch(
    arr: np.ndarray,
    fig_crop: np.ndarray,
    regions: list[dict[str, Any]],
    lines: list[dict[str, Any]],
) -> tuple[np.ndarray, list[dict[str, Any]], list[dict[str, Any]], list[float] | None]:
    """Copy-paste a train-split figure patch onto a page with consistent label updates."""
    h, w = arr.shape[:2]
    fh, fw = fig_crop.shape[:2]
    if fh < 16 or fw < 16 or h < 64 or w < 64:
        return arr, regions, lines, None

    scale = random.uniform(0.45, 0.90)
    nw = max(32, min(int(w * 0.72), int(round(fw * scale))))
    nh = max(32, min(int(h * 0.55), int(round(fh * scale))))
    patch = cv2.resize(fig_crop, (nw, nh), interpolation=cv2.INTER_AREA)

    # Prefer low-overlap placement across a few random candidates
    best_xy: tuple[int, int] | None = None
    best_overlap = 1e12
    for _ in range(6):
        px0 = random.randint(max(0, int(w * 0.04)), max(0, w - nw - int(w * 0.04)))
        py0 = random.randint(max(0, int(h * 0.08)), max(0, h - nh - int(h * 0.06)))
        cand = [
            px0 * 1000.0 / w,
            py0 * 1000.0 / h,
            (px0 + nw) * 1000.0 / w,
            (py0 + nh) * 1000.0 / h,
        ]
        ov = sum(_box_intersection(cand, r["box"]) for r in regions)
        if ov < best_overlap:
            best_overlap = ov
            best_xy = (px0, py0)
            if ov <= 1.0:
                break
    if best_xy is None:
        return arr, regions, lines, None

    px0, py0 = best_xy
    out = arr.copy()
    # Soft 3px edge feather avoids hard synthetic paste seams
    alpha = np.ones((nh, nw, 1), dtype=np.float32)
    bdr = min(3, nh // 6, nw // 6)
    if bdr >= 1:
        ramp = np.linspace(0.25, 1.0, bdr, dtype=np.float32)
        alpha[:bdr, :, 0] *= ramp[:, None]
        alpha[-bdr:, :, 0] *= ramp[::-1, None]
        alpha[:, :bdr, 0] *= ramp[None, :]
        alpha[:, -bdr:, 0] *= ramp[None, ::-1]
    roi = out[py0 : py0 + nh, px0 : px0 + nw].astype(np.float32)
    out[py0 : py0 + nh, px0 : px0 + nw] = np.clip(
        roi * (1.0 - alpha) + patch.astype(np.float32) * alpha, 0, 255
    ).astype(np.uint8)

    paste_box = [
        round(px0 * 1000.0 / w, 1),
        round(py0 * 1000.0 / h, 1),
        round((px0 + nw) * 1000.0 / w, 1),
        round((py0 + nh) * 1000.0 / h, 1),
    ]
    kept_regions = [
        r
        for r in regions
        if (_box_intersection(r["box"], paste_box) / max(1e-6, _box_area(r["box"]))) < 0.65
    ]
    kept_regions.append(
        {"label": "figure", "box": paste_box, "poly": _box_to_poly(paste_box)}
    )
    kept_lines = [
        ln
        for ln in lines
        if (_box_intersection(ln["box"], paste_box) / max(1e-6, _box_area(ln["box"]))) < 0.50
    ]
    return out, kept_regions, kept_lines, paste_box


class LayoutPageDataset(Dataset):
    """Dataset of historical pages with region + text-line polygon targets."""

    def __init__(
        self,
        split_dir: Path,
        *,
        input_size: int = 1024,
        is_train: bool = True,
        degrade_prob: float = 0.72,
        region_shrink: float = 0.30,
        figure_paste_prob: float = 0.22,
    ):
        self.root = split_dir
        self.input_size = int(input_size)
        self.is_train = bool(is_train)
        self.degrade_prob = float(degrade_prob)
        self.region_shrink = float(region_shrink)
        self.figure_paste_prob = float(figure_paste_prob) if is_train else 0.0
        manifest = split_dir / "manifest.jsonl"
        self.records: list[dict[str, Any]] = [
            json.loads(ln)
            for ln in manifest.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        # Index train-split figure annotations for copy-paste augmentation (lazy crop load)
        self._figure_refs: list[tuple[str, list[float]]] = []
        if self.is_train and self.figure_paste_prob > 0.0:
            for rec in self.records:
                for reg in rec.get("regions") or []:
                    if reg.get("label") == "figure" and reg.get("box"):
                        self._figure_refs.append((rec["image"], list(reg["box"])))

    def __len__(self) -> int:
        return len(self.records)

    def sample_weights(self) -> list[float]:
        """Compute balanced per-page sampling weights for WeightedRandomSampler.

        - Oversamples rare figure pages (12x) so the figure detector learns cleanly.
        - Boosts 2-3 table pages (2.0x) and 4+ panel table pages (1.5x) so
          multi-table separation gets strong representation every epoch.
        """
        weights: list[float] = []
        for rec in self.records:
            regs = rec.get("regions") or []
            has_fig = any(r.get("label") == "figure" for r in regs)
            n_tbl = sum(1 for r in regs if r.get("label") == "table")
            if has_fig:
                w = 12.0
            elif n_tbl in (2, 3):
                w = 2.0
            elif n_tbl >= 4:
                w = 1.5
            else:
                w = 1.0
            weights.append(w)
        return weights

    def _sample_figure_crop(self) -> np.ndarray | None:
        if not self._figure_refs:
            return None
        img_rel, box = random.choice(self._figure_refs)
        try:
            src = Image.open(self.root / img_rel).convert("RGB")
        except Exception:
            return None
        sw, sh = src.size
        x0 = max(0, min(sw - 2, int(round(box[0] * sw / 1000.0))))
        y0 = max(0, min(sh - 2, int(round(box[1] * sh / 1000.0))))
        x1 = max(x0 + 2, min(sw, int(round(box[2] * sw / 1000.0))))
        y1 = max(y0 + 2, min(sh, int(round(box[3] * sh / 1000.0))))
        return np.asarray(src.crop((x0, y0, x1, y1)), dtype=np.uint8)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        rec = self.records[idx]
        img = Image.open(self.root / rec["image"]).convert("RGB")
        regions = list(rec.get("regions") or [])
        lines = list(rec.get("lines") or [])
        occluders: list[list[float]] = []

        if self.is_train:
            arr = np.asarray(img, dtype=np.uint8)
            h, w = arr.shape[:2]

            # 0. Optional figure copy-paste onto non-figure pages
            has_fig = any(r.get("label") == "figure" for r in regions)
            if (
                not has_fig
                and self._figure_refs
                and random.random() < self.figure_paste_prob
            ):
                fcrop = self._sample_figure_crop()
                if fcrop is not None:
                    arr, regions, lines, pbox = _paste_figure_patch(arr, fcrop, regions, lines)
                    if pbox is not None:
                        occluders.append(pbox)

            # 1. Tracked geometric augmentation (flip + scale + tilt +-4.5 deg + shift)
            flip_h = random.random() < 0.5
            if flip_h:
                arr = np.ascontiguousarray(arr[:, ::-1, :])

            angle = random.uniform(-4.5, 4.5) if random.random() < 0.85 else 0.0
            scale_base = random.uniform(0.84, 1.14) if random.random() < 0.85 else 1.0
            aspect_jit = random.uniform(0.93, 1.07) if random.random() < 0.60 else 1.0
            sx = scale_base * aspect_jit
            sy = scale_base / aspect_jit
            dx = random.uniform(-0.06, 0.06) * w if random.random() < 0.80 else 0.0
            dy = random.uniform(-0.06, 0.06) * h if random.random() < 0.80 else 0.0

            cx, cy = 0.5 * w, 0.5 * h
            rad = math.radians(angle)
            ca, sa = math.cos(rad), math.sin(rad)
            mat = np.array(
                [
                    [ca * sx, -sa * sy, cx - ca * sx * cx + sa * sy * cy + dx],
                    [sa * sx, ca * sy, cy - sa * sx * cx - ca * sy * cy + dy],
                ],
                dtype=np.float64,
            )
            bg_rgb = tuple(int(v) for v in np.percentile(arr[::8, ::8].reshape(-1, 3), 85, axis=0))
            arr = cv2.warpAffine(
                arr,
                mat,
                (w, h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=bg_rgb,
            )

            aug_regions: list[dict[str, Any]] = []
            for reg in regions:
                poly = reg.get("poly") or _box_to_poly(reg["box"])
                tp = _transform_poly_affine(poly, mat, w, h, flip_h=flip_h)
                if tp is not None:
                    aug_regions.append(
                        {"label": reg["label"], "box": _poly_to_box(tp), "poly": tp}
                    )
            aug_lines: list[dict[str, Any]] = []
            for ln in lines:
                poly = ln.get("poly") or _box_to_poly(ln["box"])
                tp = _transform_poly_affine(poly, mat, w, h, flip_h=flip_h)
                if tp is not None:
                    aug_lines.append({"box": _poly_to_box(tp), "poly": tp})
            aug_occ: list[list[float]] = []
            for ob in occluders:
                tp = _transform_poly_affine(_box_to_poly(ob), mat, w, h, flip_h=flip_h)
                if tp is not None:
                    aug_occ.append(_poly_to_box(tp))
            regions, lines, occluders = aug_regions, aug_lines, aug_occ

            # 2. Photometric scan/phone degradations (shadows, lighting, blur, JPEG, noise)
            if random.random() < self.degrade_prob:
                sev = random.choices(
                    ["mild", "moderate", "phone_photo", "extreme"],
                    weights=[0.30, 0.35, 0.27, 0.08],
                )[0]
                deg_img, _ = degrade_page(
                    arr,
                    severity=sev,
                    seed=random.randint(1, 10_000_000),
                    allow_geometry=False,
                )
                img = deg_img
            else:
                img = Image.fromarray(arr)

        arr_in = preprocess_layout_image(img, input_size=self.input_size)
        x = torch.from_numpy(arr_in).permute(2, 0, 1).float().div_(255.0)
        feat_sz = self.input_size // 4
        targets = build_layout_targets(
            regions,
            lines,
            feat_sz,
            feat_sz,
            region_shrink=self.region_shrink,
            occluder_boxes=occluders,
        )
        return {
            "image": x,
            "region_sem": torch.from_numpy(targets["region_sem"]),
            "region_core": torch.from_numpy(targets["region_core"]),
            "core_weight": torch.from_numpy(targets["core_weight"]),
            "line_prob": torch.from_numpy(targets["line_prob"]),
            "line_thresh": torch.from_numpy(targets["line_thresh"]),
            "line_thresh_mask": torch.from_numpy(targets["line_thresh_mask"]),
            "line_weight": torch.from_numpy(targets["line_weight"]),
            "gt_regions": regions,
            "gt_lines": lines,
        }


def _collate_layout(batch: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "image": torch.stack([b["image"] for b in batch], dim=0),
        "region_sem": torch.stack([b["region_sem"] for b in batch], dim=0),
        "region_core": torch.stack([b["region_core"] for b in batch], dim=0),
        "core_weight": torch.stack([b["core_weight"] for b in batch], dim=0),
        "line_prob": torch.stack([b["line_prob"] for b in batch], dim=0),
        "line_thresh": torch.stack([b["line_thresh"] for b in batch], dim=0),
        "line_thresh_mask": torch.stack([b["line_thresh_mask"] for b in batch], dim=0),
        "line_weight": torch.stack([b["line_weight"] for b in batch], dim=0),
        "gt_regions": [b["gt_regions"] for b in batch],
        "gt_lines": [b["gt_lines"] for b in batch],
    }


# ---------------------------------------------------------------------------
# Multi-Task Loss (Masked Dice + Gap-Weighted OHEM BCE + DBNet Threshold L1)
# ---------------------------------------------------------------------------


def _ohem_bce_with_logits(
    logits: torch.Tensor,
    target: torch.Tensor,
    *,
    neg_pos_ratio: float = 3.0,
    min_neg: int = 256,
    pixel_weight: torch.Tensor | None = None,
) -> torch.Tensor:
    """Binary cross-entropy with optional pixel weighting and online hard negative mining."""
    logits_f = logits.float()
    target_f = target.float()
    per_px = F.binary_cross_entropy_with_logits(logits_f, target_f, reduction="none")
    if pixel_weight is not None:
        per_px = per_px * pixel_weight.float()
    pos_mask = target_f > 0.5
    neg_mask = ~pos_mask

    bsz = logits_f.shape[0]
    losses: list[torch.Tensor] = []
    for i in range(bsz):
        p_loss = per_px[i][pos_mask[i]]
        n_loss = per_px[i][neg_mask[i]]
        n_pos = int(p_loss.numel())
        n_neg_avail = int(n_loss.numel())
        n_neg = min(n_neg_avail, max(min_neg, int(round(n_pos * neg_pos_ratio))))
        if n_neg > 0:
            hard_neg, _ = torch.topk(n_loss, k=n_neg, sorted=False)
        else:
            hard_neg = n_loss
        denom = max(1, n_pos + int(hard_neg.numel()))
        losses.append((p_loss.sum() + hard_neg.sum()) / float(denom))
    return torch.stack(losses).mean()


def _soft_dice_loss(probs: torch.Tensor, target: torch.Tensor, eps: float = 1.0) -> torch.Tensor:
    """Smooth per-channel soft Dice loss averaged strictly over present target channels."""
    p = probs.float().flatten(2)
    t = target.float().flatten(2)
    present = t.sum(dim=-1) > 0.5
    if not bool(present.any()):
        return probs.float().sum() * 0.0
    inter = (p * t).sum(dim=-1)
    denom = p.sum(dim=-1) + t.sum(dim=-1)
    dice = (2.0 * inter + eps) / (denom + eps)
    return (1.0 - dice)[present].mean()


class DigaLayoutLoss(nn.Module):
    """Combined region semantic, shrunk core, and DBNet text-line loss."""

    def __init__(
        self,
        *,
        w_sem: float = 1.0,
        w_core: float = 1.5,
        w_line_prob: float = 1.0,
        w_line_db: float = 1.0,
        w_line_thresh: float = 10.0,
    ):
        super().__init__()
        self.w_sem = float(w_sem)
        self.w_core = float(w_core)
        self.w_line_prob = float(w_line_prob)
        self.w_line_db = float(w_line_db)
        self.w_line_thresh = float(w_line_thresh)

    def forward(
        self, preds: dict[str, torch.Tensor], batch: dict[str, torch.Tensor]
    ) -> tuple[torch.Tensor, dict[str, float]]:
        sem_logits = preds["region_sem_logits"].float()
        core_logits = preds["region_core_logits"].float()
        line_prob_logits = preds["line_prob_logits"].float()
        line_thresh = preds["line_thresh"].float()
        line_db = preds["line_db"].float()

        gt_sem = batch["region_sem"].float()
        gt_core = batch["region_core"].float()
        gt_core_w = batch.get("core_weight")
        gt_line = batch["line_prob"].float()
        gt_thresh = batch["line_thresh"].float()
        gt_tmask = batch["line_thresh_mask"].float()
        gt_line_w = batch.get("line_weight")

        l_sem = _ohem_bce_with_logits(sem_logits, gt_sem, neg_pos_ratio=3.0) + _soft_dice_loss(
            torch.sigmoid(sem_logits), gt_sem
        )
        l_core = _ohem_bce_with_logits(
            core_logits, gt_core, neg_pos_ratio=3.0, pixel_weight=gt_core_w
        ) + _soft_dice_loss(torch.sigmoid(core_logits), gt_core)
        l_lprob = _ohem_bce_with_logits(
            line_prob_logits, gt_line, neg_pos_ratio=3.0, pixel_weight=gt_line_w
        ) + _soft_dice_loss(torch.sigmoid(line_prob_logits), gt_line)
        l_ldb = _soft_dice_loss(line_db, gt_line)
        l_lthr = ((line_thresh - gt_thresh).abs() * gt_tmask).sum() / gt_tmask.sum().clamp(min=1.0)

        total = (
            self.w_sem * l_sem
            + self.w_core * l_core
            + self.w_line_prob * l_lprob
            + self.w_line_db * l_ldb
            + self.w_line_thresh * l_lthr
        )
        parts = {
            "sem": round(float(l_sem.item()), 4),
            "core": round(float(l_core.item()), 4),
            "line_prob": round(float(l_lprob.item()), 4),
            "line_db": round(float(l_ldb.item()), 4),
            "line_thresh": round(float(l_lthr.item()), 4),
        }
        return total, parts


# ---------------------------------------------------------------------------
# Validation Metrics (5-class macro-F1/mAP5, table F1/IoU, multi-table split, line F1)
# ---------------------------------------------------------------------------


def _greedy_match_boxes(
    pred_boxes: Sequence[Sequence[float]],
    gt_boxes: Sequence[Sequence[float]],
    iou_thresh: float = 0.5,
) -> tuple[int, list[float]]:
    """Greedy 1-to-1 box matching at ``iou_thresh``. Returns ``(tp, matched_ious)``."""
    if not pred_boxes or not gt_boxes:
        return 0, []
    pairs: list[tuple[float, int, int]] = []
    for pi, pb in enumerate(pred_boxes):
        for gi, gb in enumerate(gt_boxes):
            iou = box_iou(pb, gb)
            if iou >= iou_thresh:
                pairs.append((iou, pi, gi))
    pairs.sort(key=lambda x: x[0], reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    matched_ious: list[float] = []
    for iou, pi, gi in pairs:
        if pi not in used_p and gi not in used_g:
            used_p.add(pi)
            used_g.add(gi)
            matched_ious.append(iou)
    return len(matched_ious), matched_ious


def _average_precision_50(
    scored_preds: Sequence[tuple[float, int, Sequence[float]]],
    gt_by_page: dict[int, list[Sequence[float]]],
    iou_thresh: float = 0.5,
) -> float:
    """Compute exact VOC-style all-point AP@0.5 across a validation split for one class."""
    n_gt = sum(len(v) for v in gt_by_page.values())
    if n_gt == 0:
        return 0.0
    if not scored_preds:
        return 0.0
    ordered = sorted(scored_preds, key=lambda x: x[0], reverse=True)
    matched: dict[int, set[int]] = {pid: set() for pid in gt_by_page}
    tp = np.zeros(len(ordered), dtype=np.float64)
    fp = np.zeros(len(ordered), dtype=np.float64)
    for idx, (_score, pid, pbox) in enumerate(ordered):
        glist = gt_by_page.get(pid) or []
        best_iou = 0.0
        best_gi = -1
        for gi, gbox in enumerate(glist):
            if gi in matched[pid]:
                continue
            iou = box_iou(pbox, gbox)
            if iou > best_iou:
                best_iou = iou
                best_gi = gi
        if best_iou >= iou_thresh and best_gi >= 0:
            tp[idx] = 1.0
            matched[pid].add(best_gi)
        else:
            fp[idx] = 1.0

    cum_tp = np.cumsum(tp)
    cum_fp = np.cumsum(fp)
    rec = cum_tp / float(n_gt)
    prec = cum_tp / np.maximum(cum_tp + cum_fp, 1e-9)
    mrec = np.concatenate(([0.0], rec, [1.0]))
    mpre = np.concatenate(([0.0], prec, [0.0]))
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    chg = np.where(mrec[1:] != mrec[:-1])[0]
    return float(np.sum((mrec[chg + 1] - mrec[chg]) * mpre[chg + 1]))


def _f1_from_counts(tp: int, n_pred: int, n_gt: int) -> float:
    denom = n_pred + n_gt
    return (2.0 * tp / float(denom)) if denom > 0 else 1.0


@torch.inference_mode()
def evaluate_layout(
    model: DigaLayoutNet,
    loader: DataLoader,
    crit: DigaLayoutLoss,
    device: torch.device,
) -> dict[str, float]:
    """Evaluate 5-class macro-mAP/F1, table F1/IoU, multi-table split acc, and text-line F1.

    Selects ``combined`` strictly on the 5 well-populated classes
    ``(table, heading, running_head, footnote, paragraph)`` + multi-table split
    accuracy + text-line F1 so rare ``figure`` counts on validation never distort
    early stopping.
    """
    model.eval()
    use_amp = device.type == "cuda"

    cls_tp = {c: 0 for c in LAYOUT_CLASSES}
    cls_pred = {c: 0 for c in LAYOUT_CLASSES}
    cls_gt = {c: 0 for c in LAYOUT_CLASSES}
    cls_scored_preds: dict[str, list[tuple[float, int, Sequence[float]]]] = {
        c: [] for c in LAYOUT_CLASSES
    }
    cls_gt_by_page: dict[str, dict[int, list[Sequence[float]]]] = {
        c: {} for c in LAYOUT_CLASSES
    }
    table_ious: list[float] = []

    line_tp = 0
    line_pred = 0
    line_gt = 0

    multi_tbl_total = 0
    multi_tbl_exact = 0
    loss_acc = 0.0
    n_batches = 0
    page_counter = 0

    for batch in loader:
        imgs = batch["image"].to(device, non_blocking=True)
        t_batch = {
            k: batch[k].to(device, non_blocking=True)
            for k in (
                "region_sem",
                "region_core",
                "core_weight",
                "line_prob",
                "line_thresh",
                "line_thresh_mask",
                "line_weight",
            )
            if k in batch
        }
        amp_ctx = (
            torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else nullcontext()
        )
        with amp_ctx:
            preds = model(imgs)
            loss, _ = crit(preds, t_batch)
        loss_acc += float(loss.item())
        n_batches += 1

        sem_np = torch.sigmoid(preds["region_sem_logits"].float()).cpu().numpy()
        core_np = torch.sigmoid(preds["region_core_logits"].float()).cpu().numpy()
        line_np = torch.sigmoid(preds["line_prob_logits"].float()).cpu().numpy()

        for i in range(imgs.shape[0]):
            pid = page_counter
            page_counter += 1
            pred_regs: list[LayoutRegion] = decode_regions(sem_np[i], core_np[i])
            pred_lns: list[TextLinePoly] = decode_lines(line_np[i])
            gt_regs = batch["gt_regions"][i]
            gt_lns = batch["gt_lines"][i]

            for c in LAYOUT_CLASSES:
                p_regs_c = [r for r in pred_regs if r.label == c]
                p_boxes = [r.box for r in p_regs_c]
                g_boxes = [r["box"] for r in gt_regs if r.get("label") == c]
                cls_gt_by_page[c][pid] = g_boxes
                for r in p_regs_c:
                    cls_scored_preds[c].append((r.score, pid, r.box))

                tp, m_ious = _greedy_match_boxes(p_boxes, g_boxes, iou_thresh=0.5)
                cls_tp[c] += tp
                cls_pred[c] += len(p_boxes)
                cls_gt[c] += len(g_boxes)
                if c == "table":
                    table_ious.extend(m_ious)
                    if len(g_boxes) >= 2:
                        multi_tbl_total += 1
                        if len(p_boxes) == len(g_boxes) and tp == len(g_boxes):
                            multi_tbl_exact += 1

            p_lboxes = [ln.box for ln in pred_lns]
            g_lboxes = [ln["box"] for ln in gt_lns]
            ltp, _ = _greedy_match_boxes(p_lboxes, g_lboxes, iou_thresh=0.5)
            line_tp += ltp
            line_pred += len(p_lboxes)
            line_gt += len(g_lboxes)

    table_f1 = _f1_from_counts(cls_tp["table"], cls_pred["table"], cls_gt["table"])
    table_iou = float(np.mean(table_ious)) if table_ious else 0.0
    figure_f1 = (
        _f1_from_counts(cls_tp["figure"], cls_pred["figure"], cls_gt["figure"])
        if (cls_gt["figure"] > 0 or cls_pred["figure"] > 0)
        else 0.0
    )

    present_5_aps = [
        _average_precision_50(cls_scored_preds[c], cls_gt_by_page[c], iou_thresh=0.5)
        for c in EVAL_5_CLASSES
        if cls_gt[c] > 0
    ]
    map5 = float(np.mean(present_5_aps)) if present_5_aps else 0.0

    present_5_f1s = [
        _f1_from_counts(cls_tp[c], cls_pred[c], cls_gt[c])
        for c in EVAL_5_CLASSES
        if (cls_gt[c] > 0 or cls_pred[c] > 0)
    ]
    region_mf1 = float(np.mean(present_5_f1s)) if present_5_f1s else 0.0

    line_f1 = _f1_from_counts(line_tp, line_pred, line_gt)
    multi_acc = (
        float(multi_tbl_exact) / float(multi_tbl_total) if multi_tbl_total > 0 else 0.0
    )

    if multi_tbl_total > 0:
        combined = 0.40 * map5 + 0.20 * table_f1 + 0.20 * multi_acc + 0.20 * line_f1
    else:
        combined = 0.50 * map5 + 0.25 * table_f1 + 0.25 * line_f1

    return {
        "val_loss": round(loss_acc / max(1, n_batches), 4),
        "map5": round(map5, 4),
        "table_f1@0.5": round(table_f1, 4),
        "table_iou": round(table_iou, 4),
        "region_mf1@0.5": round(region_mf1, 4),
        "figure_f1@0.5": round(figure_f1, 4),
        "line_f1@0.5": round(line_f1, 4),
        "multi_table_split_acc": round(multi_acc, 4),
        "multi_table_pages": multi_tbl_total,
        "combined": round(combined, 5),
    }


# ---------------------------------------------------------------------------
# Training Loop (Vertex AI Spot & Local GPU Ready)
# ---------------------------------------------------------------------------


def _sync_gcs(out_dir: Path, gcs_out: str | None) -> None:
    if not gcs_out:
        return
    subprocess.run(
        ["gsutil", "-m", "-q", "rsync", "-r", str(out_dir), gcs_out.rstrip("/")],
        check=False,
    )


def _configure_cuda_perf() -> None:
    """Enable TF32 tensor-core math and cuDNN autotuning."""
    if hasattr(torch.backends, "cuda") and hasattr(torch.backends.cuda, "matmul"):
        torch.backends.cuda.matmul.allow_tf32 = True
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.allow_tf32 = True
        torch.backends.cudnn.benchmark = True
    if hasattr(torch, "set_float32_matmul_precision"):
        torch.set_float32_matmul_precision("high")


def _build_adamw(
    params: Any,
    *,
    device: torch.device,
    **kwargs: Any,
) -> torch.optim.AdamW:
    """Construct AdamW with fused CUDA kernels when supported."""
    if device.type == "cuda":
        try:
            return torch.optim.AdamW(params, fused=True, **kwargs)
        except (TypeError, RuntimeError):
            pass
    return torch.optim.AdamW(params, **kwargs)


def _train_impl(args: argparse.Namespace) -> None:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cuda":
        _configure_cuda_perf()
    args.out.mkdir(parents=True, exist_ok=True)

    train_ds = LayoutPageDataset(
        args.data / "train",
        input_size=args.input_size,
        is_train=True,
        degrade_prob=args.degrade_prob,
    )
    val_ds = LayoutPageDataset(
        args.data / "val",
        input_size=args.input_size,
        is_train=False,
    )
    grad_accum = max(1, int(args.grad_accum))

    weights = train_ds.sample_weights()
    n_samples_epoch = (
        int(args.samples_per_epoch)
        if (args.samples_per_epoch and args.samples_per_epoch > 0)
        else len(train_ds)
    )
    sampler = WeightedRandomSampler(weights, num_samples=n_samples_epoch, replacement=True)

    print(
        f"DigaLayoutNet: train={len(train_ds)} samples/ep={n_samples_epoch} val={len(val_ds)} "
        f"input={args.input_size} batch={args.batch_size} grad_accum={grad_accum} "
        f"lr={args.lr:.2e} device={device}",
        flush=True,
    )

    pin_mem = device.type == "cuda"
    val_workers = 0 if args.workers == 0 else max(2, args.workers // 2)
    train_loader_kw: dict[str, Any] = {}
    if args.workers > 0:
        train_loader_kw["prefetch_factor"] = 2
    train_loader = DataLoader(
        train_ds,
        batch_size=args.batch_size,
        sampler=sampler,
        collate_fn=_collate_layout,
        num_workers=args.workers,
        pin_memory=pin_mem,
        drop_last=n_samples_epoch >= args.batch_size,
        persistent_workers=args.workers > 0,
        **train_loader_kw,
    )
    val_loader_kw: dict[str, Any] = {}
    if val_workers > 0:
        val_loader_kw["persistent_workers"] = True
        val_loader_kw["prefetch_factor"] = 2
    val_loader = DataLoader(
        val_ds,
        batch_size=max(1, args.batch_size),
        shuffle=False,
        collate_fn=_collate_layout,
        num_workers=val_workers,
        pin_memory=pin_mem,
        **val_loader_kw,
    )

    resuming = bool(args.resume and (args.out / "last.pt").exists())
    init_ckpt = None
    if not resuming and args.init_from is not None:
        init_path = Path(args.init_from)
        if not init_path.is_file():
            raise FileNotFoundError(f"--init-from checkpoint not found: {init_path}")
        init_ckpt = torch.load(init_path, map_location="cpu", weights_only=True)

    cfg: dict[str, Any] = {
        "backbone": args.backbone,
        "fpn_dim": args.fpn_dim,
        "num_classes": NUM_LAYOUT_CLASSES,
        "classes": list(LAYOUT_CLASSES),
        "db_k": 50.0,
        "input_size": args.input_size,
        "region_shrink": 0.30,
        "line_stride": 2,
        "line_unclip_alpha": 0.40,
    }
    use_pretrained = (init_ckpt is None) and (not resuming) and (not args.no_pretrained)
    model = DigaLayoutNet(
        backbone_name=args.backbone,
        pretrained=use_pretrained,
        fpn_dim=args.fpn_dim,
        num_classes=NUM_LAYOUT_CLASSES,
        db_k=50.0,
    ).to(device)
    print(
        f"DigaLayoutNet params: {sum(p.numel() for p in model.parameters()) / 1e6:.2f}M",
        flush=True,
    )

    bb_params = list(model.backbone.parameters())
    bb_ids = {id(p) for p in bb_params}
    head_params = [p for p in model.parameters() if id(p) not in bb_ids]
    opt = _build_adamw(
        [
            {"params": bb_params, "lr": args.lr * 0.3},
            {"params": head_params, "lr": args.lr},
        ],
        device=device,
        weight_decay=1e-2,
    )

    updates_per_epoch = max(1, math.ceil(len(train_loader) / grad_accum))
    total_steps = max(1, args.epochs * updates_per_epoch)
    warmup = min(400, max(10, total_steps // 12))

    def lr_fn(step: int) -> float:
        if step < warmup:
            return float(step + 1) / float(warmup)
        prog = (step - warmup) / max(1, total_steps - warmup)
        return 0.02 + 0.98 * 0.5 * (1.0 + math.cos(math.pi * prog))

    sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_fn)
    crit = DigaLayoutLoss().to(device)
    use_amp = device.type == "cuda"

    best_score = -1.0
    history: list[dict[str, Any]] = []
    start_epoch = 1

    if resuming:
        print(f"Resuming DigaLayoutNet from {args.out / 'last.pt'}", flush=True)
        prev = torch.load(args.out / "last.pt", map_location=device, weights_only=True)
        model.load_state_dict(prev["model"])
        if "optimizer" in prev:
            opt.load_state_dict(prev["optimizer"])
        if "scheduler" in prev:
            sched.load_state_dict(prev["scheduler"])
        prev_epoch = int(prev.get("epoch") or (prev.get("metrics") or {}).get("epoch") or 0)
        start_epoch = prev_epoch + 1
        best_score = float(prev.get("best_score", -1.0))
        if (args.out / "history.json").exists():
            try:
                history = json.loads((args.out / "history.json").read_text(encoding="utf-8"))
            except Exception:
                history = []
        if best_score < 0.0 and (args.out / "best.pt").exists():
            bm = torch.load(args.out / "best.pt", map_location="cpu", weights_only=True).get(
                "metrics", {}
            )
            best_score = float(bm.get("combined", -1.0))
    elif init_ckpt is not None:
        model.load_state_dict(init_ckpt["model"])
        print(f"Warm-started DigaLayoutNet from {args.init_from}", flush=True)
        init_m = evaluate_layout(model, val_loader, crit, device)
        best_score = float(init_m["combined"])
        init_rec = {"epoch": 0, "train_loss": None, **init_m, "sec": 0.0}
        history.append(init_rec)
        print(
            f"[epoch 00/{args.epochs}] loss=0.0000 map5={init_m['map5']:.4f} "
            f"table_f1={init_m['table_f1@0.5']:.4f} multi_split={init_m['multi_table_split_acc']:.4f} "
            f"line_f1={init_m['line_f1@0.5']:.4f} (0.0s)",
            flush=True,
        )
        torch.save(
            {"model": model.state_dict(), "config": cfg, "metrics": init_rec},
            args.out / "best.pt",
        )
        (args.out / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")

    for epoch in range(start_epoch, args.epochs + 1):
        model.train()
        t0 = time.time()
        loss_sum = 0.0
        n_b = 0
        accum = 0
        opt.zero_grad(set_to_none=True)

        for batch in train_loader:
            imgs = batch["image"].to(device, non_blocking=True)
            t_batch = {
                k: batch[k].to(device, non_blocking=True)
                for k in (
                    "region_sem",
                    "region_core",
                    "core_weight",
                    "line_prob",
                    "line_thresh",
                    "line_thresh_mask",
                    "line_weight",
                )
                if k in batch
            }
            amp_ctx = (
                torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else nullcontext()
            )
            with amp_ctx:
                preds = model(imgs)
                loss, _ = crit(preds, t_batch)
            (loss / grad_accum).backward()
            loss_sum += float(loss.item())
            n_b += 1
            accum += 1
            if accum >= grad_accum:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)
                accum = 0

        if accum > 0:
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)

        val_m = evaluate_layout(model, val_loader, crit, device)
        dt = time.time() - t0
        rec: dict[str, Any] = {
            "epoch": epoch,
            "train_loss": round(loss_sum / max(1, n_b), 4),
            **val_m,
            "sec": round(dt, 1),
        }
        history.append(rec)
        print(
            f"[epoch {epoch:02d}/{args.epochs}] loss={rec['train_loss']:.4f} "
            f"map5={val_m['map5']:.4f} table_f1={val_m['table_f1@0.5']:.4f} "
            f"multi_split={val_m['multi_table_split_acc']:.4f} "
            f"line_f1={val_m['line_f1@0.5']:.4f} ({dt:.1f}s)",
            flush=True,
        )

        if float(val_m["combined"]) > best_score:
            best_score = float(val_m["combined"])
            torch.save(
                {"model": model.state_dict(), "config": cfg, "metrics": rec},
                args.out / "best.pt",
            )

        torch.save(
            {
                "model": model.state_dict(),
                "optimizer": opt.state_dict(),
                "scheduler": sched.state_dict(),
                "epoch": epoch,
                "best_score": best_score,
                "config": cfg,
                "metrics": rec,
            },
            args.out / "last.pt",
        )
        (args.out / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
        if args.gcs_out and (epoch % 3 == 0 or epoch == args.epochs):
            _sync_gcs(args.out, args.gcs_out)

    if not (args.out / "best.pt").exists():
        torch.save(
            {"model": model.state_dict(), "config": cfg, "metrics": history[-1] if history else {}},
            args.out / "best.pt",
        )
    (args.out / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    (args.out / "DONE.txt").write_text("TRAINING_COMPLETE\n", encoding="utf-8")
    _sync_gcs(args.out, args.gcs_out)


def train(args: argparse.Namespace) -> None:
    if getattr(args, "no_gpu_lock", False) or _gpu_lock is None:
        lock_ctx = nullcontext()
    else:
        lock_ctx = _gpu_lock("train_layout")
    with lock_ctx:
        _train_impl(args)


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Harvest historical layout datasets or train DigaLayoutNet."
    )
    ap.add_argument(
        "--harvest",
        action="store_true",
        help="Harvest layout + text-line manifests from a dig-a library.",
    )
    ap.add_argument("--lib", type=Path, default=None, help="Library root directory for --harvest.")
    ap.add_argument("--dpi", type=int, default=150, help="Page render DPI during --harvest.")
    ap.add_argument("--splits-path", type=Path, default=None, help="Optional custom splits.toml.")
    ap.add_argument(
        "--include-undecided",
        action="store_true",
        help="Allow pages whose live elements have undecided open issues during --harvest.",
    )
    ap.add_argument("--data", type=Path, default=None, help="Dataset directory containing train/val.")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for harvest or run.")
    ap.add_argument("--init-from", type=Path, default=None, help="Warm-start checkpoint path.")
    ap.add_argument("--backbone", type=str, default=DEFAULT_BACKBONE)
    ap.add_argument("--fpn-dim", type=int, default=128)
    ap.add_argument("--input-size", type=int, default=1024)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--samples-per-epoch", type=int, default=0)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--degrade-prob", type=float, default=0.72)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--gcs-out", type=str, default=None)
    ap.add_argument("--no-pretrained", action="store_true")
    ap.add_argument("--no-gpu-lock", action="store_true")
    return ap


def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    if args.harvest:
        if args.lib is None:
            raise SystemExit("--harvest requires --lib <library_dir>")
        harvest_dataset(
            args.lib,
            args.out,
            dpi=args.dpi,
            workers=args.workers,
            splits_path=args.splits_path,
            include_undecided=args.include_undecided,
        )
    else:
        if args.data is None:
            raise SystemExit("Training mode requires --data <dataset_dir>")
        train(args)


if __name__ == "__main__":
    main()
