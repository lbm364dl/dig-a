"""DigaSuite: Closed-loop, self-verifying multi-model faithful extraction engine.

Combines three custom-trained neural models from two independent architecture families:
1. ``DigaRestore`` (NAFNet residual U-Net + geometric perspective/deskew rectifier)
   — adaptively restores degraded phone photos & archival scans while leaving clean
     scans lossless.
2. ``DigaVLM`` (fine-tuned Qwen3.5-4B hybrid linear+full attention VLM)
   — extracts faithful tables in Grounded Faithful Table (GFT) format, emitting
     columns[x0-x1], rows[y0-y1], roles, headers, notes, and exact cell boxes.
3. ``DigaCell`` (independent ConvNeXt-2D + 6-layer Transformer cell recognizer)
   — batches 350-DPI crops of ALL cells in <0.4s, producing independent second-family
     readings, calibrated cell/character probabilities, and footnote-key detection.
4. Selective High-Res Zoom Arbitration + Column Arithmetic Cross-Check
   — automatically zooms in at 400 DPI on ONLY the ~2-5% of cells where the two
     independent families disagree or a column sum breaks, resolving subtle digit
     and superscript-key errors without human intervention.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
import importlib.util
import inspect
from itertools import combinations
import math
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
from PIL import Image
try:
    from rapidfuzz.distance import Levenshtein as _Levenshtein
except ModuleNotFoundError:
    _Levenshtein = None

from .degrade import map_box_permille, map_poly_permille
from .format import gft_to_diga_reading
try:
    from .metrics import (
        has_footnote_key,
        is_figure_cell,
        norm_digits_only,
        norm_figure_canonical,
        strip_footnote_key,
    )
except ModuleNotFoundError:
    _FALLBACK_DASH_RE = re.compile(r"^[\s\-_‒–—−~.·…]+$")
    _FALLBACK_KEY_RE = re.compile(
        r"(?:\^[^^\s]{1,6}\^|\([a-z]\)|(?<!\d)\d{1,2}\)|(?<!\w)[a-z]\)|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡§]+\)?)"
    )

    def is_figure_cell(val: str) -> bool:
        s = (val or "").strip()
        if not s:
            return False
        digits = sum(c.isdigit() for c in s)
        letters = sum(c.isalpha() for c in s)
        return digits > 0 and digits >= letters

    def has_footnote_key(val: str) -> bool:
        return bool(_FALLBACK_KEY_RE.search(val or ""))

    def strip_footnote_key(val: str) -> str:
        s = _FALLBACK_KEY_RE.sub(" ", val or "")
        return " ".join(s.split())

    def norm_figure_canonical(val: str) -> str:
        s = " ".join((val or "").strip().split())
        if not s:
            return ""
        if _FALLBACK_DASH_RE.match(s):
            return "-"
        return re.sub(r"(?<=\d)\s+(?=\d)", "", s)

    def norm_digits_only(val: str) -> str:
        s = norm_figure_canonical(val)
        if s in ("", "-"):
            return s
        return re.sub(r"[^0-9.,\-]", "", s)

from ..structure import says_total
try:
    from .onnx_runners import assess_scan_quality, rectify_page
except ModuleNotFoundError:
    from .restore import assess_scan_quality, rectify_page  # type: ignore[no-redef]
from .vlm_reader import DEFAULT_BASE_MODEL, DigaVLM

if TYPE_CHECKING:
    from .cell_ocr import CellPrediction, DigaCellRecognizer
    from .restore import DigaRestorer


def _normalized_similarity(a: str, b: str) -> float:
    if _Levenshtein is not None:
        return float(_Levenshtein.normalized_similarity(a, b))
    if a == b:
        return 1.0
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return 0.0
    if n < m:
        a, b = b, a
        n, m = m, n
    prev = list(range(m + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * m
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return 1.0 - (prev[m] / float(n))

_NUM_PARSE_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_DOT_THOUSANDS_RE = re.compile(r"^-?[1-9]\d{0,2}(?:\.(?:\d{3})+)+$")
_DOT_THOUSANDS_COMMA_DEC_RE = re.compile(r"^-?[1-9]\d{0,2}(?:\.(?:\d{3})+)+,\d+$")
_MULTI_DOT_THOUSANDS_RE = re.compile(r"^-?\d{1,3}(?:\.\d{3}){2,}$")
_MIXED_DOT_THOUSANDS_RE = re.compile(r"^-?\d{1,3}(?:[ .]\d{3})*\.\d{3}(?:[ .]\d{3})+(?:,\d+)?$")
_DOT_DECIMAL_RE = re.compile(r"\.\d{1,2}(?:\D|$)")
_ZERO_DECIMAL_RE = re.compile(r"^-?0\.\d+$")
_SUBTOTAL_LABEL_RE = re.compile(r"(?:^|\b)sub[- ]?total(?:es|s)?\b", re.IGNORECASE)
_CARRIED_LABEL_RE = re.compile(r"\banterior(?:es)?\b|\breport(?:er|é)?\b", re.IGNORECASE)
_DATE_CELL_RE = re.compile(r"^(?:[A-Za-z]{1,4}\.?\s+)?\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}$")
_DASH_OVERRIDE_VALS = frozenset({"-", "—", "–", "...", "…"})
_DASH_SLOT_VALS = frozenset({"-", "—", "–", "...", "…", "»"})
_SUITE_KEY_RE = re.compile(
    r"(?:\^[^^\s]{1,6}\^|\^[*†‡§]+\)?|\([a-z]\)|(?<!\d)\d{1,2}\)|(?<!\w)[a-z]\)|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡§]+\)?)"
)
_SUITE_KEY_SPLIT_RE = re.compile(f"({_SUITE_KEY_RE.pattern})")
_THOUSANDS_INT_RE = re.compile(r"^[1-9]\d{0,2}(?:(?:[ .]\d{3})+|(?:[ ,]\d{3})+)$")
_UNAMBIG_THOUSANDS_INT_RE = re.compile(
    r"^[1-9]\d{0,2}(?:(?: \d{3})+|(?:[ .]\d{3}){2,}|(?:[ ,]\d{3}){2,})$"
)
_PLAIN_INT_RE = re.compile(r"^\d+$")
_THOUSANDS_COMMA_DEC_RE = re.compile(r"^([1-9]\d{0,2}(?:[ .]\d{3})+|\d+),(\d+)$")
_THOUSANDS_DOT_DEC_RE = re.compile(r"^([1-9]\d{0,2}(?:[ ,]\d{3})+|\d+)\.(\d+)$")


def _parse_float(s: str, *, dot_thousands: bool = False) -> float | None:
    raw_s = strip_footnote_key(s)
    c = norm_figure_canonical(raw_s)
    if not c or c in ("-", "—", "..."):
        return None
    # Multi-dot or mixed dot+space thousands (e.g. '1.234.567', '4.102 802') are always dot-thousands
    if _MULTI_DOT_THOUSANDS_RE.match(c) or _MIXED_DOT_THOUSANDS_RE.match(raw_s):
        c_no_sep = c.replace(".", "").replace(",", ".")
    elif dot_thousands:
        c_no_sep = re.sub(r"(?<=\d)\.(?=(?:\d{3})+(?:\D|$))", "", c)
        c_no_sep = c_no_sep.replace(",", ".")
    else:
        # Remove thousands commas when followed by groups of 3 digits: 1,234,567 -> 1234567
        c_no_sep = re.sub(r"(?<=\d),(?=(?:\d{3})+(?:\D|$))", "", c)
        c_no_sep = c_no_sep.replace(",", ".")
    if _NUM_PARSE_RE.match(c_no_sep):
        try:
            return float(c_no_sep)
        except ValueError:
            return None
    return None


def _col_uses_dot_thousands(
    rows: list[list[str]], col_idx: int, extra_vals: tuple[str, ...] = ()
) -> bool:
    """Infer whether a numeric column uses European dot-thousands (e.g. '17.580', '4.102 802')."""
    n_dot_th = 0
    n_short_dec = 0
    vals = [rows[r][col_idx] for r in range(len(rows)) if col_idx < len(rows[r])]
    vals.extend(extra_vals)
    for raw in vals:
        c = norm_figure_canonical(strip_footnote_key(raw))
        if not c or c == "-":
            continue
        if _DOT_THOUSANDS_RE.match(c) or _DOT_THOUSANDS_COMMA_DEC_RE.match(c):
            n_dot_th += 1
        elif _DOT_DECIMAL_RE.search(c) or _ZERO_DECIMAL_RE.match(c):
            n_short_dec += 1
    return n_dot_th > 0 and n_dot_th >= 3 * n_short_dec


def _col_sum_tolerance(
    rows: list[list[str]],
    col_idx: int,
    *,
    dot_thousands: bool,
    extra_vals: tuple[str, ...] = (),
) -> float:
    """Scale arithmetic sum-closure tolerance to match the column's decimal precision."""
    max_dec = 0
    vals = [rows[r][col_idx] for r in range(len(rows)) if col_idx < len(rows[r])]
    vals.extend(extra_vals)
    for raw in vals:
        raw_s = strip_footnote_key(raw)
        c = norm_figure_canonical(raw_s)
        if not c or c == "-":
            continue
        if _MULTI_DOT_THOUSANDS_RE.match(c) or _MIXED_DOT_THOUSANDS_RE.match(raw_s):
            c_clean = c.replace(".", "").replace(",", ".")
        elif dot_thousands:
            # In European dot-thousands columns, decimals use commas; stray dots (e.g. '5.0 0') are not decimal precision.
            c_clean = c.replace(".", "").replace(",", ".")
        else:
            c_clean = re.sub(r"(?<=\d),(?=(?:\d{3})+(?:\D|$))", "", c).replace(",", ".")
        if _NUM_PARSE_RE.match(c_clean) and "." in c_clean:
            max_dec = max(max_dec, len(c_clean.split(".", 1)[1]))
    if max_dec == 0:
        return 0.5
    return 0.5 * (10.0 ** (-min(max_dec, 4)))


def _effective_roles(rows: list[list[str]], roles: list[str | None]) -> list[str | None]:
    """Infer missing total/subtotal rows from standard label keywords in the first two columns."""
    out: list[str | None] = [
        roles[r] if r < len(roles) else None for r in range(len(rows))
    ]
    for r, row in enumerate(rows):
        if out[r] not in (None, "data", "item"):
            continue
        for cell in row[:2]:
            lbl = (cell or "").strip()
            if not lbl or _CARRIED_LABEL_RE.search(lbl):
                continue
            if _SUBTOTAL_LABEL_RE.search(lbl):
                out[r] = "subtotal"
                break
            if says_total(lbl, anywhere=True):
                out[r] = "total"
                break
    return out


def _same_stripped_body(a: str, b: str) -> bool:
    """Return True if two strings have the same body once footnote keys are stripped."""
    sa = strip_footnote_key(a)
    sb = strip_footnote_key(b)
    da = norm_digits_only(sa)
    db = norm_digits_only(sb)
    if db:
        return da == db
    return bool(sb) and norm_figure_canonical(sa) == norm_figure_canonical(sb)


def _extract_figure_keys_and_body(s: str) -> tuple[list[str], int, str] | None:
    parts = _SUITE_KEY_SPLIT_RE.split(s)
    keys = [parts[i] for i in range(1, len(parts), 2)]
    bodies = [(i, " ".join(parts[i].split())) for i in range(0, len(parts), 2) if parts[i].strip()]
    if len(bodies) != 1:
        return None
    return keys, bodies[0][0], bodies[0][1]


def _split_sign(body: str) -> tuple[str, str]:
    if body.startswith(("-", "−")):
        return "-", body[1:].lstrip()
    if body.startswith("+"):
        return "+", body[1:].lstrip()
    return "", body


def _same_figure_digits_only(a: str, b: str) -> bool:
    """Return True when two figure cells have identical keys and digits, differing only in thousands separators."""
    sa = (a or "").strip()
    sb = (b or "").strip()
    if not sa or not sb or not is_figure_cell(sa) or not is_figure_cell(sb):
        return False
    if has_footnote_key(sa) != has_footnote_key(sb):
        return False

    pa = _extract_figure_keys_and_body(sa)
    pb = _extract_figure_keys_and_body(sb)
    if pa is None or pb is None:
        return False
    keys_a, body_idx_a, body_a = pa
    keys_b, body_idx_b, body_b = pb
    if keys_a != keys_b or body_idx_a != body_idx_b:
        return False

    da = re.sub(r"\D", "", body_a)
    db = re.sub(r"\D", "", body_b)
    if not da or da != db:
        return False

    sign_a, num_a = _split_sign(body_a)
    sign_b, num_b = _split_sign(body_b)
    if sign_a != sign_b:
        return False

    # Both are thousands-grouped integers (e.g. '1.391 078' vs '1.391.078', '1 234' vs '1,234')
    if _THOUSANDS_INT_RE.match(num_a) and _THOUSANDS_INT_RE.match(num_b):
        return True

    # Plain integers or unambiguous thousands-grouped integers (space or >=2 groups; never 3-dec floats)
    a_plain = bool(_PLAIN_INT_RE.match(num_a))
    b_plain = bool(_PLAIN_INT_RE.match(num_b))
    if (a_plain or _UNAMBIG_THOUSANDS_INT_RE.match(num_a)) and (
        b_plain or _UNAMBIG_THOUSANDS_INT_RE.match(num_b)
    ):
        return True

    # Decimals with identical decimal separator & decimal digits, differing only in thousands separators
    ma_c, mb_c = _THOUSANDS_COMMA_DEC_RE.match(num_a), _THOUSANDS_COMMA_DEC_RE.match(num_b)
    if ma_c and mb_c:
        return (
            re.sub(r"\D", "", ma_c.group(1)) == re.sub(r"\D", "", mb_c.group(1))
            and ma_c.group(2) == mb_c.group(2)
        )
    ma_d, mb_d = _THOUSANDS_DOT_DEC_RE.match(num_a), _THOUSANDS_DOT_DEC_RE.match(num_b)
    if ma_d and mb_d:
        return (
            re.sub(r"\D", "", ma_d.group(1)) == re.sub(r"\D", "", mb_d.group(1))
            and ma_d.group(2) == mb_d.group(2)
        )
    return False


def snap_cell_box_to_ink(
    gray: np.ndarray,
    box_pm: list[float],
    *,
    search_y_pm: float = 10.0,
    search_x_pm: float = 4.0,
) -> list[float]:
    """Refine a predicted [x0, y0, x1, y1] permille box vertically onto local ink.

    On curved book spreads and tilted phone photos, a row's global [y0, y1] can
    drift by several permille between left and right columns. This searches a
    small vertical window inside the column, suppresses thin horizontal table
    rules, and recenters the box onto the local ink row when ink is present.
    """
    h, w = gray.shape[:2]
    x0_pm, y0_pm, x1_pm, y1_pm = box_pm
    bh = max(3.0, y1_pm - y0_pm)
    bw = max(2.0, x1_pm - x0_pm)

    sx0 = max(0, int((x0_pm - search_x_pm) * w / 1000.0))
    sx1 = min(w, int(math.ceil((x1_pm + search_x_pm) * w / 1000.0)))
    sy0 = max(0, int((y0_pm - search_y_pm) * h / 1000.0))
    sy1 = min(h, int(math.ceil((y1_pm + search_y_pm) * h / 1000.0)))
    if sx1 - sx0 < 6 or sy1 - sy0 < 6:
        return list(box_pm)

    win = gray[sy0:sy1, sx0:sx1]
    # Adaptive local threshold relative to window paper background (robust to shadows!)
    bg = float(np.percentile(win, 82))
    ink = (bg - win.astype(np.float32)).clip(min=0.0)
    thr = max(18.0, bg * 0.14)
    mask = (ink > thr).astype(np.float32)

    # Suppress full-width horizontal rules (>82% of column width black on one scanline)
    row_frac = mask.mean(axis=1)
    mask[row_frac > 0.82, :] = 0.0
    # Suppress full-height vertical rules (>82% of window height black on one column)
    col_frac = mask.mean(axis=0)
    mask[:, col_frac > 0.82] = 0.0

    # Find best vertical slice of height `bh_px` maximizing ink mass (with gentle prior toward original center)
    bh_px = max(4, int(round(bh * h / 1000.0)))
    win_h = mask.shape[0]
    if bh_px >= win_h or mask.sum() < 4.0:
        return list(box_pm)

    y_prof = mask.sum(axis=1)
    csum = np.concatenate([[0.0], np.cumsum(y_prof)])
    orig_top = int(round((y0_pm * h / 1000.0) - sy0))
    best_score = -1.0
    best_y = max(0, min(win_h - bh_px, orig_top))
    for y in range(0, win_h - bh_px + 1):
        mass = float(csum[y + bh_px] - csum[y])
        # Mild Gaussian prior favoring original predicted y0 when two lines exist in window
        dist = abs(y - orig_top) / max(3.0, bh_px * 0.75)
        score = mass * math.exp(-0.22 * dist * dist)
        if score > best_score:
            best_score = score
            best_y = y

    if best_score < 3.0:
        return list(box_pm)

    new_y0 = (sy0 + best_y) * 1000.0 / h
    new_y1 = (sy0 + best_y + bh_px) * 1000.0 / h
    return [round(x0_pm, 1), round(max(0.0, new_y0), 1), round(x1_pm, 1), round(min(1000.0, new_y1), 1)]


def extract_clean_ink_mask(img: Image.Image) -> np.ndarray:
    """Build an adaptive local ink mask with long table rules suppressed."""
    gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    sw, sh = max(32, w // 4), max(32, h // 4)
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(11, (min(sh, sw) // 18) | 1)
    bg_s = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg_s = cv2.GaussianBlur(bg_s.astype(np.float32), (0, 0), sigmaX=k * 0.5)
    bg = cv2.resize(bg_s, (w, h), interpolation=cv2.INTER_CUBIC)
    ink = np.clip(bg - gray.astype(np.float32), 0.0, 255.0)
    thr = np.maximum(16.0, bg * 0.14)
    mask = (ink > thr).astype(np.uint8)

    hl = max(45, int(w * 0.045))
    h_rules = cv2.dilate(
        cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hl, 1))),
        np.ones((3, 3), np.uint8),
    )
    vl = max(40, int(h * 0.04))
    v_rules = cv2.dilate(
        cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, vl))),
        np.ones((3, 3), np.uint8),
    )
    clean = mask.copy()
    clean[(h_rules > 0) | (v_rules > 0)] = 0
    return clean


def _build_curved_poly(
    x0_pm: float,
    x1_pm: float,
    y_at_x,
    dy_top: float,
    dy_bot: float,
    v_slope: float = 0.0,
) -> tuple[list[float], list[list[float]]]:
    """Build an oriented tilted quad (4 pts) or curved ribbon polygon (8 pts) and its AABB in permille.

    ``v_slope = dx_pm / dy_pm`` slants the left/right side edges along the local vertical column
    rule (or perpendicular to the tilted text baseline when unruled) so all four edges match
    skewed/keystone scans instead of drawing strictly vertical side walls.
    """
    xm = 0.5 * (x0_pm + x1_pm)
    y_l = float(y_at_x(x0_pm))
    y_m = float(y_at_x(xm))
    y_r = float(y_at_x(x1_pm))
    sag = abs(y_m - 0.5 * (y_l + y_r))
    if sag >= 0.25 and (x1_pm - x0_pm) >= 30.0:
        xs = [x0_pm + (x1_pm - x0_pm) * i / 3.0 for i in range(4)]
    else:
        xs = [x0_pm, x1_pm]
    # Clamp side slant to sensible perspective bounds (<= ~14 deg)
    vs = float(np.clip(v_slope, -0.25, 0.25))
    top_pts = [
        [
            round(max(0.0, min(1000.0, x + vs * dy_top)), 1),
            round(max(0.0, min(1000.0, float(y_at_x(x)) + dy_top)), 1),
        ]
        for x in xs
    ]
    bot_pts = [
        [
            round(max(0.0, min(1000.0, x + vs * dy_bot)), 1),
            round(max(0.0, min(1000.0, float(y_at_x(x)) + dy_bot)), 1),
        ]
        for x in reversed(xs)
    ]
    poly = top_pts + bot_pts
    aabb = [
        round(min(p[0] for p in poly), 1),
        round(min(p[1] for p in poly), 1),
        round(max(p[0] for p in poly), 1),
        round(max(p[1] for p in poly), 1),
    ]
    return aabb, poly


def _align_columns_x(
    mask: np.ndarray,
    v_rules: np.ndarray,
    rows: list[list[str]],
    col_x: dict[int, tuple[float, float]],
    row_y: dict[int, tuple[float, float]],
    *,
    roles: list[str | None] | None = None,
    s_global: float = 0.0,
    v_slope_global: float = 0.0,
) -> tuple[dict[int, tuple[float, float]], dict[int, tuple[float | None, float | None]]]:
    """Align drifted horizontal column bounds to vertical table rules or body ink columns.

    Handles both ruled tables (matching columns monotonically to vertical-rule slots) and
    unruled or partially ruled tables (snapping empty or edge-clipped columns onto clean
    body ink clusters) while leaving already-aligned columns untouched.
    """
    c_sorted = sorted(col_x.keys())
    r_keys = sorted(row_y.keys())
    if len(c_sorted) < 2 or len(r_keys) < 2:
        return dict(col_x), {}

    H, W = mask.shape
    scale_px = max(1.0, min(W, H) / 1600.0)
    rule_margin_pm = max(2.0, (max(2, int(round(2.5 * scale_px))) + 0.5) * 1000.0 / W)

    y_centers = np.array([(row_y[r][0] + row_y[r][1]) * 0.5 for r in r_keys], dtype=np.float64)
    diffs = np.diff(y_centers)
    pos_diffs = diffs[diffs > 3.0]
    row_pitch = float(np.median(pos_diffs)) if len(pos_diffs) else 18.0
    y_body0_pm = max(0.0, min(row_y[r][0] for r in r_keys))
    y_body1_pm = min(1000.0, max(row_y[r][1] for r in r_keys))
    y_mid = 0.5 * (y_body0_pm + y_body1_pm)
    y0_px = max(0, int(y_body0_pm * H / 1000.0))
    y1_px = min(H, int(math.ceil(y_body1_pm * H / 1000.0)))
    if y1_px - y0_px < 8:
        return dict(col_x), {}

    def _deshear_x_profile(bin_img: np.ndarray) -> np.ndarray:
        sl = bin_img[y0_px:y1_px, :]
        h_sl = float(y1_px - y0_px)
        if abs(v_slope_global) < 0.002:
            return (sl > 0).sum(axis=0).astype(np.float32) / h_sl
        ry, rx = np.where(sl > 0)
        if len(rx) == 0:
            return np.zeros(W, dtype=np.float32)
        y_pm = (y0_px + ry.astype(np.float32) + 0.5) * (1000.0 / H)
        x_desh = np.round(rx.astype(np.float32) - v_slope_global * (y_pm - y_mid) * (W / 1000.0)).astype(np.int32)
        valid = (x_desh >= 0) & (x_desh < W)
        return np.bincount(x_desh[valid], minlength=W).astype(np.float32) / h_sl

    v_prof = _deshear_x_profile(v_rules)
    ink_prof = _deshear_x_profile(mask)
    px_per_pm = W / 1000.0

    # Per-column active and dense (non-dash) row lists
    col_active_rows: dict[int, list[int]] = {}
    col_dense_rows: dict[int, list[int]] = {}
    for c in c_sorted:
        act: list[int] = []
        dense: list[int] = []
        for r in r_keys:
            if roles and r < len(roles) and roles[r] == "section" and c > 0:
                continue
            v = rows[r][c].strip() if c < len(rows[r]) else ""
            if v:
                act.append(r)
                if v not in _DASH_SLOT_VALS:
                    dense.append(r)
        col_active_rows[c] = act
        col_dense_rows[c] = dense

    # Extract clean vertical rule bands (merging double rules within <= 8 pm and dropping scan borders)
    raw_min_x0 = min(col_x[c][0] for c in c_sorted)
    raw_max_x1 = max(col_x[c][1] for c in c_sorted)
    raw_x_mid = 0.5 * (raw_min_x0 + raw_max_x1)
    v_runs: list[tuple[float, float, float]] = []
    in_run = False
    r0 = 0
    for x in range(W):
        if v_prof[x] >= 0.30 and not in_run:
            in_run = True
            r0 = x
        elif (v_prof[x] < 0.30 or x == W - 1) and in_run:
            in_run = False
            r1 = x if v_prof[x] < 0.30 else W
            v_runs.append((r0 * 1000.0 / W, r1 * 1000.0 / W, float(v_prof[r0:r1].max())))
    merged_rules: list[tuple[float, float, float, float]] = []
    for a, b, s in v_runs:
        if merged_rules and a - merged_rules[-1][1] <= 8.0:
            pa, pb, _, ps = merged_rules[-1]
            merged_rules[-1] = (pa, b, 0.5 * (pa + b), max(ps, s))
        else:
            merged_rules.append((a, b, 0.5 * (a + b), s))
    rule_bands: list[tuple[float, float, float, float]] = []
    for a, b, xc, s in merged_rules:
        if s < 0.38 or (b - a) > 22.0:
            continue
        if xc < 15.0 and raw_min_x0 > 40.0:
            continue
        if xc > 985.0 and raw_max_x1 < 960.0:
            continue
        rule_bands.append((a, b, xc, s))

    def _interval_ink_info(a_pm: float, b_pm: float, margin_pm: float = 0.0) -> tuple[float, tuple[float, float] | None]:
        lo = min(b_pm, a_pm + margin_pm)
        hi = max(lo, b_pm - margin_pm)
        px0 = max(0, int(round(lo * px_per_pm)))
        px1 = min(W, int(round(hi * px_per_pm)))
        if px1 - px0 < 2:
            return 0.0, None
        seg = ink_prof[px0:px1]
        mass = float(seg.sum()) * (1000.0 / W)
        if mass < 0.02:
            return mass, None
        k_s = max(3, int(round(2.5 * px_per_pm)) | 1)
        seg_s = cv2.blur(seg[None, :], (k_s, 1)).ravel()
        thr = max(3.0 / max(1, y1_px - y0_px), 0.004)
        nz = np.where((seg >= thr) | (seg_s >= thr * 0.7))[0]
        if len(nz) == 0:
            return mass, None
        # Filter tiny edge specks while keeping real single-row leading digits
        runs: list[tuple[int, int, float]] = []
        rs = int(nz[0])
        prev = rs
        for idx in nz[1:]:
            ii = int(idx)
            if ii > prev + max(2, int(round(1.5 * px_per_pm))):
                runs.append((rs, prev + 1, float(seg[rs : prev + 1].sum()) * (1000.0 / W)))
                rs = ii
            prev = ii
        runs.append((rs, prev + 1, float(seg[rs : prev + 1].sum()) * (1000.0 / W)))
        kept = [rn for rn in runs if (rn[1] - rn[0]) * (1000.0 / W) >= 2.2 or rn[2] >= 0.04]
        if not kept:
            kept = runs
        ix0 = (px0 + kept[0][0]) * 1000.0 / W
        ix1 = (px0 + kept[-1][1]) * 1000.0 / W
        return mass, (ix0, ix1)

    # Precompute cumulative ink counts for each row band (used for fast layout scoring)
    row_csums: dict[int, tuple[float, np.ndarray]] = {}
    band_half_pm = max(0.60 * row_pitch, 10.0)
    if abs(s_global) < 0.008:
        for r in r_keys:
            ry_m = 0.5 * (row_y[r][0] + row_y[r][1])
            ry0 = max(0, int((ry_m - band_half_pm) * H / 1000.0))
            ry1 = min(H, int(math.ceil((ry_m + band_half_pm) * H / 1000.0)))
            cs = np.zeros(W + 1, dtype=np.int32)
            np.cumsum((mask[ry0:ry1, :] > 0).sum(axis=0), out=cs[1:])
            row_csums[r] = (ry_m, cs)

    def _cell_has_ink(r: int, lo_pm: float, hi_pm: float) -> bool:
        if hi_pm <= lo_pm + 0.5:
            return False
        cx_c = 0.5 * (lo_pm + hi_pm)
        if r in row_csums:
            ry_m, cs = row_csums[r]
            dx_r = v_slope_global * (ry_m - y_mid)
            p0 = max(0, min(W, int(round((lo_pm + dx_r) * px_per_pm))))
            p1 = max(p0, min(W, int(round((hi_pm + dx_r) * px_per_pm))))
            return int(cs[p1] - cs[p0]) >= 3
        ry_m = 0.5 * (row_y[r][0] + row_y[r][1]) + s_global * (cx_c - raw_x_mid)
        dx_r = v_slope_global * (ry_m - y_mid)
        ry0 = max(0, int((ry_m - band_half_pm) * H / 1000.0))
        ry1 = min(H, int(math.ceil((ry_m + band_half_pm) * H / 1000.0)))
        p0 = max(0, min(W, int(round((lo_pm + dx_r) * px_per_pm))))
        p1 = max(p0, min(W, int(round((hi_pm + dx_r) * px_per_pm))))
        if ry1 <= ry0 or p1 <= p0:
            return False
        return int((mask[ry0:ry1, p0:p1] > 0).sum()) >= 3

    def _edge_is_cut(edge_pm: float) -> bool:
        px = max(0, min(W - 1, int(round(edge_pm * px_per_pm))))
        win = ink_prof[max(0, px - 2) : min(W, px + 3)]
        if len(win) == 0 or float(win.max()) < 0.06:
            return False
        # Verify ink extends on both sides of the cut, bridging tiny intra-number digit gaps
        thr_c = 0.015
        max_gap_px = max(2, int(round(4.5 * px_per_pm)))
        l_px = px
        gap = 0
        while l_px > 0 and gap <= max_gap_px:
            if ink_prof[l_px - 1] >= thr_c:
                l_px -= 1
                gap = 0
            else:
                gap += 1
                l_px -= 1
        l_px += gap
        r_px = px
        gap = 0
        while r_px + 1 < W and gap <= max_gap_px:
            if ink_prof[r_px + 1] >= thr_c:
                r_px += 1
                gap = 0
            else:
                gap += 1
                r_px += 1
        r_px -= gap
        left_ext = (px - l_px) * 1000.0 / W
        right_ext = (r_px - px) * 1000.0 / W
        return left_ext >= 2.0 and right_ext >= 2.5

    def _find_rule_in(lo_pm: float, hi_pm: float) -> tuple[float, float, float, float] | None:
        cands = [rb for rb in rule_bands if lo_pm <= rb[2] <= hi_pm]
        if not cands:
            return None
        mid = 0.5 * (lo_pm + hi_pm)
        return max(cands, key=lambda rb: (rb[3], -abs(rb[2] - mid)))

    def _eval_layout(
        cand_x: dict[int, tuple[float, float]],
        cand_rules: dict[int, tuple[float | None, float | None]] | None = None,
    ) -> dict[str, Any]:
        hit_rates: dict[int, float] = {}
        eff_bounds: dict[int, tuple[float, float]] = {}
        total_hits = 0
        total_dense = 0
        rule_cross = 0
        edge_cuts = 0
        empty_cols = 0
        overlaps = 0
        bad_cols: set[int] = set()

        for ci, c in enumerate(c_sorted):
            x0, x1 = cand_x[c]
            cx = 0.5 * (x0 + x1)
            if ci + 1 < len(c_sorted) and x1 > cand_x[c_sorted[ci + 1]][0] + 1.0:
                overlaps += 1
            for rb in rule_bands:
                if x0 < rb[0] - 3.0 and x1 > rb[1] + 3.0:
                    rule_cross += 1
                    bad_cols.add(c)
                    break

            left_lim = (cand_x[c - 1][1] + x0) * 0.5 if (c - 1) in cand_x else max(0.0, x0 - 18.0)
            right_lim = (x1 + cand_x[c + 1][0]) * 0.5 if (c + 1) in cand_x else min(1000.0, x1 + 24.0)

            rb_l = rb_r = None
            if cand_rules is not None and c in cand_rules:
                rl_c, rr_c = cand_rules[c]
                if rl_c is not None:
                    rb_l = _find_rule_in(rl_c - 10.0, rl_c + 10.0)
                if rr_c is not None:
                    rb_r = _find_rule_in(rr_c - 10.0, rr_c + 10.0)
            else:
                if (c - 1) in cand_x:
                    prev_cx = 0.5 * (cand_x[c - 1][0] + cand_x[c - 1][1])
                    l_lo = prev_cx + 0.15 * (cx - prev_cx)
                    l_hi = cx - 0.10 * (cx - prev_cx)
                    half_l = max(12.0, 0.5 * (l_hi - l_lo))
                    mid_l = 0.5 * (l_lo + l_hi)
                    rb_l = _find_rule_in(mid_l - half_l, mid_l + half_l)
                if (c + 1) in cand_x:
                    next_cx = 0.5 * (cand_x[c + 1][0] + cand_x[c + 1][1])
                    r_lo = cx + 0.10 * (next_cx - cx)
                    r_hi = next_cx - 0.15 * (next_cx - cx)
                    half_r = max(12.0, 0.5 * (r_hi - r_lo))
                    mid_r = 0.5 * (r_lo + r_hi)
                    rb_r = _find_rule_in(mid_r - half_r, mid_r + half_r)
                else:
                    rb_r = _find_rule_in(min(995.0, x1 + 14.0) - 24.0, min(995.0, x1 + 14.0) + 24.0)

            eff_l = (rb_l[1] + rule_margin_pm) if rb_l is not None else max(
                left_lim, x0 - (16.0 if (c - 1) not in cand_x else 5.0)
            )
            eff_r = (rb_r[0] - rule_margin_pm) if rb_r is not None else right_lim
            eff_bounds[c] = (eff_l, eff_r)

            if rb_l is None and (c - 1) in cand_x and _edge_is_cut(eff_l):
                edge_cuts += 1
                bad_cols.add(c)
            if rb_r is None and _edge_is_cut(eff_r):
                edge_cuts += 1
                bad_cols.add(c)

            d_rows = col_dense_rows[c]
            if d_rows:
                hits = sum(1 for r in d_rows if _cell_has_ink(r, eff_l, eff_r))
                hr = hits / float(len(d_rows))
                hit_rates[c] = hr
                total_hits += hits
                total_dense += len(d_rows)
                if len(d_rows) >= 2 and hr < 0.35:
                    empty_cols += 1
                    bad_cols.add(c)
            else:
                hit_rates[c] = 1.0

        slot_collisions = 0
        if rule_bands:
            r_centers = [rb[2] for rb in rule_bands]
            seen_slots: set[int] = set()
            for c in c_sorted:
                cx = 0.5 * (cand_x[c][0] + cand_x[c][1])
                s_idx = sum(1 for rc in r_centers if rc < cx)
                if s_idx in seen_slots:
                    slot_collisions += 1
                    bad_cols.add(c)
                seen_slots.add(s_idx)

        defects = rule_cross + edge_cuts + empty_cols + slot_collisions
        return {
            "hit_rates": hit_rates,
            "eff_bounds": eff_bounds,
            "total_hits": total_hits,
            "total_dense": total_dense,
            "rule_cross": rule_cross,
            "edge_cuts": edge_cuts,
            "empty_cols": empty_cols,
            "slot_collisions": slot_collisions,
            "overlaps": overlaps,
            "defects": defects,
            "bad_cols": bad_cols,
        }

    raw_eval = _eval_layout(col_x)
    n_cols = len(c_sorted)

    # --- Case 1: Ruled tables (vertical rules partition the table body into >= N column slots) ---
    if rule_bands:
        rule_slots: list[tuple[float, float, float | None, float | None, float, tuple[float, float] | None]] = []
        # Optional left-open slot before the first vertical rule
        first_l = rule_bands[0][0]
        if first_l >= 25.0:
            lo_chk = max(0.0, first_l - 320.0)
            m_l, sp_l = _interval_ink_info(lo_chk, first_l, margin_pm=rule_margin_pm)
            if m_l >= 0.25 or (0.5 * (col_x[c_sorted[0]][0] + col_x[c_sorted[0]][1]) < first_l - 5.0 and m_l >= 0.04):
                rule_slots.append((0.0, first_l, None, rule_bands[0][2], m_l, sp_l))
        # Interior slots bounded on both sides by vertical rules
        for i in range(len(rule_bands) - 1):
            s_l = rule_bands[i][1]
            s_r = rule_bands[i + 1][0]
            if s_r - s_l >= 12.0:
                m_i, sp_i = _interval_ink_info(s_l, s_r, margin_pm=rule_margin_pm)
                rule_slots.append((s_l, s_r, rule_bands[i][2], rule_bands[i + 1][2], m_i, sp_i))
        # Optional right-open slot after the last vertical rule
        last_r = rule_bands[-1][1]
        if 1000.0 - last_r >= 25.0:
            hi_chk = min(1000.0, last_r + 320.0)
            m_r, sp_r = _interval_ink_info(last_r, hi_chk, margin_pm=rule_margin_pm)
            if m_r >= 0.25 or (0.5 * (col_x[c_sorted[-1]][0] + col_x[c_sorted[-1]][1]) > last_r + 5.0 and m_r >= 0.04):
                rule_slots.append((last_r, 1000.0, rule_bands[-1][2], None, m_r, sp_r))

        m_slots = len(rule_slots)
        if m_slots >= n_cols:
            # Monotonic 1D DP matching N columns to M rule slots (0 <= m_0 < ... < m_{N-1} < M)
            inf = 1e12
            dp = np.full((n_cols, m_slots), inf, dtype=np.float64)
            parent = np.full((n_cols, m_slots), -1, dtype=np.int32)

            def _slot_cost(i: int, j: int) -> float:
                c = c_sorted[i]
                x0, x1 = col_x[c]
                cx = 0.5 * (x0 + x1)
                w = x1 - x0
                s_l, s_r, _, _, mass_j, sp_j = rule_slots[j]
                sw = s_r - s_l
                slot_cx = 0.5 * (sp_j[0] + sp_j[1]) if sp_j is not None else 0.5 * (s_l + s_r)
                cost = abs(cx - slot_cx) / 60.0
                if s_l <= cx <= s_r:
                    cost -= 0.55
                n_d = len(col_dense_rows[c])
                n_a = len(col_active_rows[c])
                if n_d >= 2:
                    cost += 6.0 if mass_j < 0.12 else -1.5
                elif n_a >= 1 and mass_j < 0.03:
                    cost += 1.0
                if w > sw + 25.0:
                    cost += 3.0 * (w - sw) / 100.0
                return cost

            for j in range(m_slots - n_cols + 1):
                dp[0, j] = _slot_cost(0, j)
            for i in range(1, n_cols):
                for j in range(i, m_slots - (n_cols - 1 - i)):
                    sc = _slot_cost(i, j)
                    best_v = inf
                    best_p = -1
                    for pj in range(i - 1, j):
                        skip_pen = 0.6 * (j - pj - 1)
                        if j - pj > 1:
                            for sk in range(pj + 1, j):
                                if rule_slots[sk][4] >= 0.5:
                                    skip_pen += 2.0
                        v = dp[i - 1, pj] + sc + skip_pen
                        if v < best_v:
                            best_v = v
                            best_p = pj
                    dp[i, j] = best_v
                    parent[i, j] = best_p

            end_j = int(np.argmin(dp[n_cols - 1]))
            if dp[n_cols - 1, end_j] < inf * 0.5:
                assign = [0] * n_cols
                cur_j = end_j
                for i in range(n_cols - 1, -1, -1):
                    assign[i] = cur_j
                    cur_j = int(parent[i, cur_j])

                prop_x: dict[int, tuple[float, float]] = {}
                prop_rules: dict[int, tuple[float | None, float | None]] = {}
                for i, c in enumerate(c_sorted):
                    s_l, s_r, rl_c, rr_c, _, sp_j = rule_slots[assign[i]]
                    inner_l = s_l + rule_margin_pm if rl_c is not None else s_l
                    inner_r = s_r - rule_margin_pm if rr_c is not None else s_r
                    if inner_r <= inner_l + 2.0:
                        inner_l, inner_r = s_l, s_r
                    if sp_j is not None:
                        px0 = max(inner_l, sp_j[0] - 2.0)
                        px1 = min(inner_r, sp_j[1] + 2.0)
                        if px1 <= px0 + 2.0:
                            px0, px1 = inner_l, inner_r
                    else:
                        px0, px1 = inner_l, inner_r
                    prop_x[c] = (round(px0, 1), round(px1, 1))
                    prop_rules[c] = (rl_c, rr_c)

                if raw_eval["defects"] == 0 and raw_eval["overlaps"] == 0:
                    # Layout is already defect-free: keep raw col_x if every column stays inside its matched slot
                    all_inside = all(
                        rule_slots[assign[i]][0] - 4.0 <= 0.5 * (col_x[c][0] + col_x[c][1]) <= rule_slots[assign[i]][1] + 4.0
                        for i, c in enumerate(c_sorted)
                    )
                    if all_inside:
                        return dict(col_x), prop_rules

                prop_eval = _eval_layout(prop_x, cand_rules=prop_rules)
                healthy_cols = [
                    c
                    for c in c_sorted
                    if len(col_dense_rows[c]) >= 2
                    and c not in raw_eval["bad_cols"]
                    and raw_eval["hit_rates"][c] >= 0.70
                ]
                healthy_ok = all(
                    prop_eval["hit_rates"][c] >= max(0.55, raw_eval["hit_rates"][c] - 0.15)
                    for c in healthy_cols
                )
                # When at least half the columns are already healthy, keep each healthy column
                # anchored inside its own rule slot rather than shifting healthy columns by +/-1 slot.
                if healthy_ok and len(healthy_cols) >= 0.5 * n_cols:
                    for i, c in enumerate(c_sorted):
                        if c in healthy_cols:
                            s_l, s_r = rule_slots[assign[i]][0], rule_slots[assign[i]][1]
                            raw_cx = 0.5 * (col_x[c][0] + col_x[c][1])
                            if not (s_l - 4.0 <= raw_cx <= s_r + 4.0):
                                healthy_ok = False
                                break
                improved_hits = prop_eval["total_hits"] >= raw_eval["total_hits"] + max(
                    2, int(0.05 * max(1, raw_eval["total_dense"]))
                )
                fixed_defects = (
                    prop_eval["defects"] < raw_eval["defects"]
                    and prop_eval["total_hits"] >= int(0.90 * raw_eval["total_hits"])
                )
                if healthy_ok and (improved_hits or fixed_defects):
                    return prop_x, prop_rules

    # --- Case 2: Unruled or partially ruled tables with empty or edge-clipped columns ---
    if raw_eval["empty_cols"] == 0 and raw_eval["edge_cuts"] == 0:
        return dict(col_x), {}

    healthy_set = {
        c
        for c in c_sorted
        if len(col_dense_rows[c]) >= 2
        and c not in raw_eval["bad_cols"]
        and raw_eval["hit_rates"][c] >= 0.70
    }
    healthy_masses = [
        _interval_ink_info(col_x[c][0], col_x[c][1])[0] for c in healthy_set
    ]
    med_healthy_mass = float(np.median([m for m in healthy_masses if m > 0.05])) if healthy_masses else 0.0
    min_cl_mass = max(0.15, 0.06 * med_healthy_mass)

    # Known clean separators between adjacent already-healthy columns prevent accidental merges
    healthy_seps = [
        0.5 * (col_x[c_sorted[i]][1] + col_x[c_sorted[i + 1]][0])
        for i in range(n_cols - 1)
        if c_sorted[i] in healthy_set
        and c_sorted[i + 1] in healthy_set
        and col_x[c_sorted[i + 1]][0] > col_x[c_sorted[i]][1] + 4.0
    ]

    pos_gaps = [
        col_x[c_sorted[i + 1]][0] - col_x[c_sorted[i]][1]
        for i in range(n_cols - 1)
        if col_x[c_sorted[i + 1]][0] - col_x[c_sorted[i]][1] > 4.0
    ]
    med_gutter = float(np.median(pos_gaps)) if pos_gaps else 30.0
    merge_gap_pm = float(np.clip(med_gutter * 0.28, 4.0, 12.0))
    thr_cl = max(3.0 / max(1, y1_px - y0_px), 0.025 if len(r_keys) >= 6 else 0.012)

    raw_clusters: list[tuple[float, float, float]] = []
    in_c = False
    c0_px = 0
    for x in range(W):
        if ink_prof[x] >= thr_cl and not in_c:
            in_c = True
            c0_px = x
        elif (ink_prof[x] < thr_cl or x == W - 1) and in_c:
            in_c = False
            c1_px = x if ink_prof[x] < thr_cl else W
            m_c = float(ink_prof[c0_px:c1_px].sum()) * (1000.0 / W)
            raw_clusters.append((c0_px * 1000.0 / W, c1_px * 1000.0 / W, m_c))

    def _barrier_between(a_pm: float, b_pm: float) -> bool:
        return any(a_pm < rb[2] < b_pm for rb in rule_bands) or any(a_pm < s < b_pm for s in healthy_seps)

    # Merge intra-column gaps (thousands spaces) while never bridging across rules or healthy column gaps
    clusters: list[tuple[float, float, float]] = []
    for a, b, m in raw_clusters:
        if clusters and (a - clusters[-1][1]) <= merge_gap_pm and not _barrier_between(clusters[-1][1], a):
            pa, _, pm = clusters[-1]
            clusters[-1] = (pa, b, pm + m)
        else:
            clusters.append((a, b, m))

    # Merge multi-word sub-clusters belonging to an already-healthy column (e.g. col 0 labels)
    healthy_spans = [(col_x[c][0] - 4.0, col_x[c][1] + 4.0) for c in healthy_set]
    merged_cl: list[tuple[float, float, float]] = []
    for a, b, m in clusters:
        if (b <= 15.0 and raw_min_x0 > 40.0) or (a >= 985.0 and raw_max_x1 < 960.0):
            continue
        if merged_cl and not _barrier_between(merged_cl[-1][1], a):
            pa, pb, pm = merged_cl[-1]
            if any(h0 <= pa and b <= h1 for h0, h1 in healthy_spans):
                merged_cl[-1] = (pa, b, pm + m)
                continue
        if ((b - a) < 2.5 and m < 0.10) or m < min_cl_mass:
            continue
        merged_cl.append((a, b, m))

    k_cl = len(merged_cl)
    if k_cl >= n_cols:
        col_steps = [
            0.5 * (col_x[c_sorted[i + 1]][0] + col_x[c_sorted[i + 1]][1])
            - 0.5 * (col_x[c_sorted[i]][0] + col_x[c_sorted[i]][1])
            for i in range(n_cols - 1)
        ]
        med_step = float(np.median(col_steps)) if col_steps else 80.0
        max_shift = max(160.0, 2.5 * med_step)

        inf = 1e12
        dp = np.full((n_cols, k_cl), inf, dtype=np.float64)
        parent = np.full((n_cols, k_cl), -1, dtype=np.int32)

        def _cl_cost(i: int, j: int) -> float:
            c = c_sorted[i]
            x0, x1 = col_x[c]
            cx = 0.5 * (x0 + x1)
            cl_l, cl_r, cl_m = merged_cl[j]
            cl_cx = 0.5 * (cl_l + cl_r)
            dist = abs(cx - cl_cx)
            if dist > max_shift:
                return inf * 0.5
            is_healthy = c in healthy_set
            cost = dist / (35.0 if is_healthy else 70.0)
            if max(x0, cl_l) < min(x1, cl_r):
                cost -= 1.0 if is_healthy else 0.25
            if len(col_dense_rows[c]) >= 2 and cl_m < min_cl_mass:
                cost += 5.0
            return cost

        for j in range(k_cl - n_cols + 1):
            dp[0, j] = _cl_cost(0, j)
        for i in range(1, n_cols):
            for j in range(i, k_cl - (n_cols - 1 - i)):
                sc = _cl_cost(i, j)
                if sc >= inf * 0.25:
                    continue
                best_v = inf
                best_p = -1
                for pj in range(i - 1, j):
                    if dp[i - 1, pj] >= inf * 0.25:
                        continue
                    v = dp[i - 1, pj] + sc + 0.5 * (j - pj - 1)
                    if v < best_v:
                        best_v = v
                        best_p = pj
                dp[i, j] = best_v
                parent[i, j] = best_p

        end_j = int(np.argmin(dp[n_cols - 1]))
        if dp[n_cols - 1, end_j] < inf * 0.25:
            assign = [0] * n_cols
            cur_j = end_j
            for i in range(n_cols - 1, -1, -1):
                assign[i] = cur_j
                cur_j = int(parent[i, cur_j])
            prop_x = {}
            for i, c in enumerate(c_sorted):
                cl_l, cl_r, _ = merged_cl[assign[i]]
                prop_x[c] = (round(max(0.0, cl_l - 2.0), 1), round(min(1000.0, cl_r + 2.0), 1))
            monotonic = all(
                prop_x[c_sorted[i]][1] <= prop_x[c_sorted[i + 1]][0] + 1.0 for i in range(n_cols - 1)
            )
            # Reject any cluster that accidentally merged two previously distinct healthy columns
            no_swallow = all(
                sum(
                    1
                    for hc in healthy_set
                    if prop_x[c][0] - 2.0 <= 0.5 * (col_x[hc][0] + col_x[hc][1]) <= prop_x[c][1] + 2.0
                )
                <= 1
                for c in c_sorted
            )
            if monotonic and no_swallow:
                prop_eval = _eval_layout(prop_x)
                healthy_ok = all(
                    prop_eval["hit_rates"][c] >= max(0.55, raw_eval["hit_rates"][c] - 0.15)
                    for c in healthy_set
                )
                if healthy_ok and (
                    prop_eval["total_hits"] > raw_eval["total_hits"]
                    or (prop_eval["defects"] < raw_eval["defects"] and prop_eval["total_hits"] >= raw_eval["total_hits"])
                ):
                    return prop_x, {}

    return dict(col_x), {}


def refine_table_cell_geometry(
    img: Image.Image,
    rows: list[list[str]],
    raw_boxes: dict[tuple[int, int], list[float]],
    roles: list[str | None] | None = None,
    *,
    ink_and_vrules: tuple[np.ndarray, np.ndarray] | None = None,
    return_slots: bool = False,
    out_x_bounds: dict[tuple[int, int], tuple[float, float]] | None = None,
) -> (
    tuple[dict[tuple[int, int], list[float]], dict[tuple[int, int], list[list[float]]]]
    | tuple[
        dict[tuple[int, int], list[float]],
        dict[tuple[int, int], list[list[float]]],
        dict[tuple[int, int], list[float]],
    ]
):
    """Align VLM grid boxes to curved/tilted baselines, returning tight AABBs and polygons.

    Tracks the page's smooth vertical baseline surface dy(x, y) continuously across columns
    via center-out propagation and IRLS quadratic smoothing, masks ink along curved monotonic
    row-midpoint fences so wide tilted cells never invade neighbor rows, tightens in baseline-
    relative coordinates, and emits BOTH ``cell_boxes`` (AABB) and ``cell_polys`` (tilted quad
    or curved ribbon polygon) ONLY for non-empty cells (never fake boxes on empty/section slots).
    When ``return_slots=True``, also returns ``slot_boxes`` (including blank non-section cells)
    in the same single pass.
    """
    if not rows or not raw_boxes:
        return ({}, {}, {}) if return_slots else ({}, {})
    mask, v_rules = ink_and_vrules if ink_and_vrules is not None else _extract_ink_and_vrules(img)
    H, W = mask.shape
    scale_px = max(1.0, min(W, H) / 1600.0)
    n_rows = len(rows)
    n_cols = max((len(r) for r in rows), default=0)
    if n_cols == 0:
        return ({}, {}, {}) if return_slots else ({}, {})

    col_x: dict[int, tuple[float, float]] = {}
    for c in range(n_cols):
        xs = [(raw_boxes[(r, c)][0], raw_boxes[(r, c)][2]) for r in range(n_rows) if (r, c) in raw_boxes]
        if xs:
            col_x[c] = (float(np.median([a for a, _ in xs])), float(np.median([b for _, b in xs])))
    row_y: dict[int, tuple[float, float]] = {}
    for r in range(n_rows):
        ys = [(raw_boxes[(r, c)][1], raw_boxes[(r, c)][3]) for c in range(n_cols) if (r, c) in raw_boxes]
        if ys:
            row_y[r] = (float(np.median([a for a, _ in ys])), float(np.median([b for _, b in ys])))
    if len(row_y) < 2 or not col_x:
        out_b: dict[tuple[int, int], list[float]] = {}
        out_p: dict[tuple[int, int], list[list[float]]] = {}
        out_s: dict[tuple[int, int], list[float]] = {}
        for (r, c), b in raw_boxes.items():
            if r >= n_rows or c >= n_cols:
                continue
            if roles and r < len(roles) and roles[r] == "section" and c > 0:
                continue
            fb = [round(float(v), 1) for v in b]
            out_s[(r, c)] = fb
            if c < len(rows[r]) and rows[r][c].strip():
                out_b[(r, c)] = fb
                out_p[(r, c)] = [[fb[0], fb[1]], [fb[2], fb[1]], [fb[2], fb[3]], [fb[0], fb[3]]]
        return (out_b, out_p, out_s) if return_slots else (out_b, out_p)

    r_keys = sorted(row_y.keys())
    y_centers_init = np.array([(row_y[r][0] + row_y[r][1]) / 2.0 for r in r_keys])
    diffs = np.diff(y_centers_init)
    pos_diffs = diffs[diffs > 3.0]
    row_pitch = float(np.median(pos_diffs)) if len(pos_diffs) else 18.0
    line_h_pm = max(7.0, min(22.0, row_pitch * 0.60))
    half_h_px = max(2, int(round(line_h_pm * 0.5 * H / 1000.0)))

    c_sorted = sorted(col_x.keys())
    x_tab0 = max(0, int(min(col_x[c][0] for c in c_sorted) * W / 1000.0))
    x_tab1 = min(W, int(math.ceil(max(col_x[c][1] for c in c_sorted) * W / 1000.0)))
    y_tab0 = max(0, int(max(0.0, y_centers_init[0] - row_pitch) * H / 1000.0))
    y_tab1 = min(H, int(math.ceil(min(1000.0, y_centers_init[-1] + row_pitch) * H / 1000.0)))
    x_mid_pm = 0.5 * (min(col_x[c][0] for c in c_sorted) + max(col_x[c][1] for c in c_sorted))

    # Estimate global baseline tilt slope s_global = dy_pm / dx_pm via fast sheared projection sharpness.
    # Handles steep phone tilts (up to ~9 deg) without blurring wide label columns during horizontal projection.
    s_global = 0.0
    tab_mask = mask[y_tab0:y_tab1, x_tab0:x_tab1]
    ty_nz, tx_nz = np.where(tab_mask > 0)
    if len(tx_nz) >= 40:
        step = max(1, len(tx_nz) // 16000)
        xs_s = (x_tab0 + tx_nz[::step].astype(np.float32) + 0.5) * (1000.0 / W) - x_mid_pm
        ys_s = (y_tab0 + ty_nz[::step].astype(np.float32) + 0.5) * (1000.0 / H)
        n_bins = 500
        kern = np.array([0.25, 0.5, 0.25], dtype=np.float32)

        def _shear_score(slp: float) -> float:
            yr = ys_s - slp * xs_s
            idx = np.clip((yr * (n_bins / 1000.0)).astype(np.int32), 0, n_bins - 1)
            hist = np.bincount(idx, minlength=n_bins).astype(np.float32)
            hist = np.convolve(hist, kern, mode="same")
            # Mild prior toward 0 tilt when profiles tie
            return float(np.dot(hist, hist)) * math.exp(-0.5 * (slp / 0.22) ** 2)

        coarse = np.linspace(-0.16, 0.16, 65)
        best_s = max(coarse, key=_shear_score)
        fine = np.linspace(float(best_s) - 0.008, float(best_s) + 0.008, 17)
        s_global = float(max(fine, key=_shear_score))

    v_slope_global = float(np.clip(-s_global * ((H / max(1.0, float(W))) ** 2), -0.25, 0.25))
    col_x, col_rule_bounds = _align_columns_x(
        mask,
        v_rules,
        rows,
        col_x,
        row_y,
        roles=roles,
        s_global=s_global,
        v_slope_global=v_slope_global,
    )
    x_mid_pm = 0.5 * (min(col_x[c][0] for c in c_sorted) + max(col_x[c][1] for c in c_sorted))

    col_profs: dict[int, np.ndarray] = {}
    col_active: dict[int, list[int]] = {}
    col_dense_act: dict[int, list[int]] = {}
    for c in c_sorted:
        x0_pm, x1_pm = col_x[c]
        cx_pm = 0.5 * (x0_pm + x1_pm)
        x0_px = max(0, int(x0_pm * W / 1000.0))
        x1_px = min(W, int(math.ceil(x1_pm * W / 1000.0)))
        if x1_px - x0_px < 4:
            continue
        # De-shear ink pixels inside column c around its center cx_pm so wide tilted columns stay sharp
        cy_nz, cx_nz = np.where(mask[:, x0_px:x1_px] > 0)
        if len(cy_nz) > 0:
            x_pix_pm = (x0_px + cx_nz.astype(np.float32) + 0.5) * (1000.0 / W)
            y_desh = np.round(cy_nz.astype(np.float32) - s_global * (x_pix_pm - cx_pm) * (H / 1000.0)).astype(np.int32)
            valid = (y_desh >= 0) & (y_desh < H)
            prof = np.bincount(y_desh[valid], minlength=H).astype(np.float32)
        else:
            prof = np.zeros(H, dtype=np.float32)
        col_profs[c] = cv2.blur(prof[:, None], (1, max(3, 2 * half_h_px + 1))).ravel()
        act = [r for r in r_keys if c < len(rows[r]) and rows[r][c].strip()]
        dense_act = [r for r in act if rows[r][c].strip() not in _DASH_SLOT_VALS]
        col_dense_act[c] = dense_act
        if len(dense_act) >= 3:
            col_active[c] = dense_act
        elif len(act) >= 3:
            col_active[c] = act
        else:
            col_active[c] = r_keys

    valid_cols = [c for c in c_sorted if c in col_profs]
    if not valid_cols:
        return ({}, {}, {}) if return_slots else ({}, {})

    # Skip sparse or ditto/dash-dominated columns during center-out propagation so wide tables
    # bridge directly across dense columns without accumulating a full-row phase slip.
    dense_cols = [c for c in valid_cols if len(col_dense_act[c]) >= 0.5 * len(r_keys)]
    if not dense_cols:
        dense_cols = list(valid_cols)

    y_mid = float(np.mean(y_centers_init))
    y_span = max(100.0, float(y_centers_init[-1] - y_centers_init[0]))

    col_act_geom: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for c in valid_cols:
        yc_act = np.array([(row_y[r][0] + row_y[r][1]) / 2.0 for r in col_active[c]], dtype=np.float64)
        col_act_geom[c] = (yc_act, (yc_act - y_mid) / y_span)

    def _score_col_ab(
        c: int,
        a: float,
        b: float,
        a_ref: float,
        b_ref: float,
        a_sigma: float,
        b_sigma: float = 32.0,
    ) -> float:
        prof_s = col_profs[c]
        yc_act, yn_act = col_act_geom[c]
        ys_pm = yc_act + a + b * yn_act
        ys_px = np.clip(np.round(ys_pm * H / 1000.0).astype(int), 0, H - 1)
        if len(ys_pm) >= 2:
            mid_pm = (ys_pm[:-1] + ys_pm[1:]) * 0.5
            mid_px = np.clip(np.round(mid_pm * H / 1000.0).astype(int), 0, H - 1)
            mid_pen = 0.55 * float(prof_s[mid_px].mean())
        else:
            mid_pen = 0.0
        prior = math.exp(-0.5 * ((a - a_ref) / a_sigma) ** 2 - 0.5 * ((b - b_ref) / b_sigma) ** 2)
        return (float(prof_s[ys_px].mean()) - mid_pen) * prior

    def _search_ab(
        c: int,
        a_center: float,
        b_center: float,
        a_rad: float,
        b_rad: float,
        a_sigma: float,
        b_steps: int = 13,
        a_steps: int = 25,
        b_sigma: float = 32.0,
    ) -> tuple[float, float]:
        best_s = -1e9
        best = (a_center, b_center)
        for a in np.linspace(a_center - a_rad, a_center + a_rad, a_steps):
            for b in np.linspace(b_center - b_rad, b_center + b_rad, b_steps):
                s = _score_col_ab(c, float(a), float(b), a_center, b_center, a_sigma, b_sigma=b_sigma)
                if s > best_s:
                    best_s = s
                    best = (float(a), float(b))
        return best

    # Seed from a central, well-populated, non-oversized dense column (minimal tilt shift)
    seed_c = max(
        dense_cols,
        key=lambda c: len(col_dense_act[c])
        - 0.6 * abs((col_x[c][0] + col_x[c][1]) * 0.5 - x_mid_pm) / 100.0
        - 0.4 * max(0.0, (col_x[c][1] - col_x[c][0]) - 140.0) / 100.0,
    )
    seed_idx = dense_cols.index(seed_c)
    seed_cx = 0.5 * (col_x[seed_c][0] + col_x[seed_c][1])
    seed_a0 = s_global * (seed_cx - x_mid_pm)
    seed_a_rad = min(24.0, max(12.0, row_pitch * 0.75))
    seed_a_sigma = max(7.0, row_pitch * 0.50)
    seed_b_rad = min(48.0, max(16.0, row_pitch * 1.5))
    seed_b_sigma = max(16.0, seed_b_rad * 0.85)
    col_ab: dict[int, tuple[float, float]] = {
        seed_c: _search_ab(
            seed_c,
            seed_a0,
            0.0,
            seed_a_rad,
            seed_b_rad,
            seed_a_sigma,
            b_steps=25,
            a_steps=33,
            b_sigma=seed_b_sigma,
        )
    }

    # Propagate residual curl across dense columns around s_global while bounding cumulative drift
    # in both shift (a) and vertical scale (b) so columns cannot slip by +1/-1 row phase.
    seed_a, seed_b = col_ab[seed_c]
    step_lim = min(14.0, max(4.0, row_pitch * 0.35))
    b_step_lim = min(8.0, max(2.0, min(row_pitch * 0.35, 0.04 * y_span)))
    b_step_sigma = max(2.0, b_step_lim * 0.85)
    for i in range(seed_idx + 1, len(dense_cols)):
        prev_c, cur_c = dense_cols[i - 1], dense_cols[i]
        cur_cx = 0.5 * (col_x[cur_c][0] + col_x[cur_c][1])
        prev_cx = 0.5 * (col_x[prev_c][0] + col_x[prev_c][1])
        dx = cur_cx - prev_cx
        a_pred = col_ab[prev_c][0] + s_global * dx
        if i >= seed_idx + 2:
            p2 = dense_cols[i - 2]
            dx1 = max(1.0, prev_cx - 0.5 * (col_x[p2][0] + col_x[p2][1]))
            res_slope = ((col_ab[prev_c][0] - col_ab[p2][0]) - s_global * dx1) / dx1
            a_pred += float(np.clip(res_slope * dx, -step_lim * 0.6, step_lim * 0.6))
        dx_seed = cur_cx - seed_cx
        a_global = seed_a + s_global * dx_seed
        max_drift = min(row_pitch * 0.85, max(row_pitch * 0.45, abs(dx_seed) * 0.06))
        b_max_drift = min(row_pitch * 0.85, max(row_pitch * 0.45, abs(dx_seed) * 0.00010 * y_span))
        a_pred = float(np.clip(a_pred, a_global - max_drift, a_global + max_drift))
        b_pred = float(np.clip(col_ab[prev_c][1], seed_b - b_max_drift, seed_b + b_max_drift))
        a_found, b_found = _search_ab(
            cur_c, a_pred, b_pred, step_lim, b_step_lim, step_lim * 0.85, b_sigma=b_step_sigma
        )
        a_found = float(np.clip(a_found, a_global - max_drift, a_global + max_drift))
        b_found = float(np.clip(b_found, seed_b - b_max_drift, seed_b + b_max_drift))
        col_ab[cur_c] = (a_found, b_found)

    for i in range(seed_idx - 1, -1, -1):
        prev_c, cur_c = dense_cols[i + 1], dense_cols[i]
        cur_cx = 0.5 * (col_x[cur_c][0] + col_x[cur_c][1])
        prev_cx = 0.5 * (col_x[prev_c][0] + col_x[prev_c][1])
        dx = cur_cx - prev_cx
        a_pred = col_ab[prev_c][0] + s_global * dx
        if i <= seed_idx - 2:
            p2 = dense_cols[i + 2]
            dx1 = prev_cx - 0.5 * (col_x[p2][0] + col_x[p2][1])
            if abs(dx1) >= 1.0:
                res_slope = ((col_ab[prev_c][0] - col_ab[p2][0]) - s_global * dx1) / dx1
                a_pred += float(np.clip(res_slope * dx, -step_lim * 0.6, step_lim * 0.6))
        dx_seed = cur_cx - seed_cx
        a_global = seed_a + s_global * dx_seed
        max_drift = min(row_pitch * 0.85, max(row_pitch * 0.45, abs(dx_seed) * 0.06))
        b_max_drift = min(row_pitch * 0.85, max(row_pitch * 0.45, abs(dx_seed) * 0.00010 * y_span))
        a_pred = float(np.clip(a_pred, a_global - max_drift, a_global + max_drift))
        b_pred = float(np.clip(col_ab[prev_c][1], seed_b - b_max_drift, seed_b + b_max_drift))
        a_found, b_found = _search_ab(
            cur_c, a_pred, b_pred, step_lim, b_step_lim, step_lim * 0.85, b_sigma=b_step_sigma
        )
        a_found = float(np.clip(a_found, a_global - max_drift, a_global + max_drift))
        b_found = float(np.clip(b_found, seed_b - b_max_drift, seed_b + b_max_drift))
        col_ab[cur_c] = (a_found, b_found)

    pa = pb = None
    if len(dense_cols) >= 2:
        cx = np.array([(col_x[c][0] + col_x[c][1]) * 0.5 for c in dense_cols])
        av = np.array([col_ab[c][0] for c in dense_cols])
        bv = np.array([col_ab[c][1] for c in dense_cols])
        base_w = np.array([max(1.0, float(len(col_dense_act[c]))) for c in dense_cols])
        weights = base_w.copy()
        deg = min(2, len(dense_cols) - 1)
        for _ in range(3 if len(dense_cols) >= 3 else 1):
            pa = np.poly1d(np.polyfit(cx, av, deg, w=weights))
            pb = np.poly1d(np.polyfit(cx, bv, deg, w=weights))
            res = np.abs(av - pa(cx))
            weights = base_w / (1.0 + (res / 4.0) ** 2)
        assert pa is not None and pb is not None
        for c in valid_cols:
            x_c = 0.5 * (col_x[c][0] + col_x[c][1])
            col_ab[c] = (float(pa(x_c)), float(pb(x_c)))
    else:
        for c in valid_cols:
            if c not in col_ab:
                x_c = 0.5 * (col_x[c][0] + col_x[c][1])
                col_ab[c] = (seed_a + s_global * (x_c - seed_cx), col_ab[seed_c][1])

    yc0_list = [
        (row_y[r][0] + row_y[r][1]) * 0.5 if r in row_y else (y_centers_init[0] + r * row_pitch)
        for r in range(n_rows)
    ]
    yn_list = [(yc0 - y_mid) / y_span for yc0 in yc0_list]

    def _ab_at(x_pm: float, fallback_c: int) -> tuple[float, float]:
        if pa is not None and pb is not None:
            return float(pa(x_pm)), float(pb(x_pm))
        return col_ab.get(fallback_c, (0.0, 0.0))

    def _row_ycs_at(x_pm: float, fallback_c: int) -> list[float]:
        a_x, b_x = _ab_at(x_pm, fallback_c)
        out_y: list[float] = []
        for r in range(n_rows):
            yc = yc0_list[r] + a_x + b_x * yn_list[r]
            if out_y and yc < out_y[-1] + 4.0:
                yc = out_y[-1] + 4.0
            out_y.append(yc)
        return out_y

    def _row_fences_at(r: int, x_pm: float, fallback_c: int) -> tuple[float, float, float]:
        ycs_x = _row_ycs_at(x_pm, fallback_c)
        yc = ycs_x[r]
        y_top = (ycs_x[r - 1] + yc) * 0.5 if r > 0 else max(0.0, yc - row_pitch * 0.55)
        y_bot = (yc + ycs_x[r + 1]) * 0.5 if r + 1 < n_rows else min(1000.0, yc + row_pitch * 0.55)
        y_top = max(y_top, yc - row_pitch * 0.60)
        y_bot = min(y_bot, yc + row_pitch * 0.60)
        return yc, y_top, y_bot

    pad_y_pm = min(0.5, 1.0 * 1000.0 / H)
    pad_x_pm = min(0.6, 1.0 * 1000.0 / W)
    rule_margin_px = max(2, int(round(2.5 * scale_px)))
    min_cc_area = max(3, int(round(3.0 * scale_px * scale_px)))
    max_shred_w = max(3, int(round(2.5 * scale_px)))
    max_hrule_h = max(3, int(round(3.0 * scale_px)))
    edge_margin_px = max(2, int(round(2.5 * scale_px)))

    v_csum = np.zeros((H + 1, W), dtype=np.int32)
    np.cumsum(v_rules, axis=0, out=v_csum[1:])
    max_dx_tilt = abs(v_slope_global) * (
        max(
            abs(float(y_centers_init[0]) - y_mid),
            abs(float(y_centers_init[-1]) - y_mid),
            0.5 * y_span,
        )
        + 20.0
    )

    rule_margin_pm = (rule_margin_px + 0.5) * 1000.0 / W
    cc_gap_px = max(2, int(round(2.0 * scale_px)))
    refined_boxes: dict[tuple[int, int], list[float]] = {}
    refined_polys: dict[tuple[int, int], list[list[float]]] = {}
    refined_slots: dict[tuple[int, int], list[float]] = {}
    for c in c_sorted:
        x0_pm, x1_pm = col_x[c]
        rule_l_pm, rule_r_pm = col_rule_bounds.get(c, (None, None))
        left_lim = (col_x[c - 1][1] + x0_pm) * 0.5 if (c - 1) in col_x else max(0.0, x0_pm - 18.0)
        right_lim = (x1_pm + col_x[c + 1][0]) * 0.5 if (c + 1) in col_x else min(1000.0, x1_pm + 24.0)
        if rule_l_pm is not None:
            left_lim = max(left_lim, rule_l_pm + rule_margin_pm)
        if rule_r_pm is not None:
            right_lim = min(right_lim, rule_r_pm - rule_margin_pm)
        cx_cur = 0.5 * (x0_pm + x1_pm)
        l_search_lo = (0.5 * (col_x[c - 1][0] + col_x[c - 1][1]) + 0.15 * (cx_cur - 0.5 * (col_x[c - 1][0] + col_x[c - 1][1]))) if (c - 1) in col_x else max(0.0, x0_pm - 24.0)
        l_search_hi = (cx_cur - 0.10 * (cx_cur - 0.5 * (col_x[c - 1][0] + col_x[c - 1][1]))) if (c - 1) in col_x else x0_pm
        r_search_lo = (cx_cur + 0.10 * (0.5 * (col_x[c + 1][0] + col_x[c + 1][1]) - cx_cur)) if (c + 1) in col_x else x1_pm
        r_search_hi = (0.5 * (col_x[c + 1][0] + col_x[c + 1][1]) - 0.15 * (0.5 * (col_x[c + 1][0] + col_x[c + 1][1]) - cx_cur)) if (c + 1) in col_x else min(1000.0, x1_pm + 28.0)
        nbr_l_edge = col_x[c - 1][1] if (c - 1) in col_x else max(0.0, x0_pm - 24.0)
        nbr_r_edge = col_x[c + 1][0] if (c + 1) in col_x else min(1000.0, x1_pm + 28.0)
        sx0_pm = max(
            0.0,
            min(left_lim, l_search_lo, nbr_l_edge, rule_l_pm if rule_l_pm is not None else left_lim) - max_dx_tilt,
        )
        sx1_pm = min(
            1000.0,
            max(right_lim, r_search_hi, nbr_r_edge, rule_r_pm if rule_r_pm is not None else right_lim) + max_dx_tilt,
        )
        px0_base = max(0, int(sx0_pm * W / 1000.0))
        px1_base = min(W, int(math.ceil(sx1_pm * W / 1000.0)))
        if px1_base - px0_base < 4:
            continue

        xs_col_pm = (np.arange(px0_base, px1_base, dtype=np.float32) + 0.5) * 1000.0 / W
        if pa is not None and pb is not None:
            a_vec = pa(xs_col_pm).astype(np.float32)
            b_vec = pb(xs_col_pm).astype(np.float32)
        else:
            a_c, b_c = col_ab.get(c, (0.0, 0.0))
            a_vec = np.full_like(xs_col_pm, a_c)
            b_vec = np.full_like(xs_col_pm, b_c)

        # Precompute monotonic curved row centers for every pixel column in this column slot
        y_mat = np.empty((n_rows, px1_base - px0_base), dtype=np.float32)
        for r in range(n_rows):
            yc_v = yc0_list[r] + a_vec + b_vec * yn_list[r]
            if r > 0:
                yc_v = np.maximum(yc_v, y_mat[r - 1] + 4.0)
            y_mat[r] = yc_v

        mid_col_idx = max(0, min(px1_base - px0_base - 1, int(round(cx_cur * W / 1000.0)) - px0_base))
        for r in range(n_rows):
            val = rows[r][c].strip() if c < len(rows[r]) else ""
            is_empty = not val
            if is_empty and not return_slots:
                continue
            if roles and r < len(roles) and roles[r] == "section" and c > 0:
                continue
            # Also allow cells whose raw box was absent if we have row/col geometry
            if (r, c) not in raw_boxes and r not in row_y:
                continue

            ym_row = float(y_mat[r, mid_col_idx])
            # Shift horizontal column search bounds along the global page tilt so top and bottom
            # rows of mildly skewed scans keep their outermost digits inside the slot.
            dx_row = v_slope_global * (ym_row - y_mid)
            x0_r = max(0.0, min(1000.0, x0_pm + dx_row))
            x1_r = max(0.0, min(1000.0, x1_pm + dx_row))
            left_lim_r = max(0.0, min(1000.0, left_lim + dx_row))
            right_lim_r = max(0.0, min(1000.0, right_lim + dx_row))
            l_lo_r = max(0.0, min(1000.0, l_search_lo + dx_row))
            l_hi_r = max(0.0, min(1000.0, l_search_hi + dx_row))
            r_lo_r = max(0.0, min(1000.0, r_search_lo + dx_row))
            r_hi_r = max(0.0, min(1000.0, r_search_hi + dx_row))

            # Snap horizontal cell boundaries strictly to row-local vertical column rules when present!
            # Center the search on aligned table-level rules when known, else the inter-column interval.
            if rule_l_pm is not None:
                rb_l = _local_vrule_band(
                    v_rules,
                    ym_row,
                    max(0.0, min(1000.0, rule_l_pm + dx_row)),
                    half_search_pm=14.0,
                    v_csum=v_csum,
                )
            elif (c - 1) in col_x:
                rb_l = _local_vrule_band(
                    v_rules,
                    ym_row,
                    0.5 * (l_lo_r + l_hi_r),
                    half_search_pm=max(12.0, 0.5 * (l_hi_r - l_lo_r)),
                    v_csum=v_csum,
                )
            else:
                rb_l = None

            if rule_r_pm is not None:
                rb_r = _local_vrule_band(
                    v_rules,
                    ym_row,
                    max(0.0, min(1000.0, rule_r_pm + dx_row)),
                    half_search_pm=14.0,
                    v_csum=v_csum,
                )
            elif (c + 1) in col_x:
                rb_r = _local_vrule_band(
                    v_rules,
                    ym_row,
                    0.5 * (r_lo_r + r_hi_r),
                    half_search_pm=max(12.0, 0.5 * (r_hi_r - r_lo_r)),
                    v_csum=v_csum,
                )
            else:
                rb_r = _local_vrule_band(
                    v_rules, ym_row, min(995.0, x1_r + 14.0), half_search_pm=24.0, v_csum=v_csum
                )

            if rb_l is not None:
                c_left_pm = (rb_l[1] + rule_margin_px + 0.5) * 1000.0 / W
                px0 = max(px0_base, min(px1_base - 4, rb_l[1] + rule_margin_px))
            else:
                c_left_pm = max(left_lim_r, x0_r - (16.0 if (c - 1) not in col_x else 5.0))
                px0 = max(px0_base, min(px1_base - 4, int(c_left_pm * W / 1000.0)))

            if rb_r is not None:
                c_right_pm = (rb_r[0] - rule_margin_px - 0.5) * 1000.0 / W
                px1 = min(px1_base, max(px0 + 4, rb_r[0] - rule_margin_px))
            else:
                c_right_pm = right_lim_r
                px1 = min(px1_base, max(px0 + 4, int(math.ceil(c_right_pm * W / 1000.0))))

            if px1 - px0 < 4:
                continue

            # When an unruled horizontal edge slices a glyph connected component in half, extend it
            # to the next clean vertical whitespace gap without crossing into neighbor column ink.
            if rb_l is None or rb_r is None:
                row_y0_px = max(0, int(math.floor((ym_row - row_pitch * 0.45) * H / 1000.0)))
                row_y1_px = min(H, int(math.ceil((ym_row + row_pitch * 0.45) * H / 1000.0)))
                if row_y1_px > row_y0_px:
                    if rb_r is None and px1 < px1_base and mask[row_y0_px:row_y1_px, px1 - 1].any() and mask[row_y0_px:row_y1_px, px1].any():
                        hard_r_pm = min(
                            1000.0,
                            (col_x[c + 1][0] + dx_row - 2.0) if (c + 1) in col_x else (x1_r + 28.0),
                        )
                        if rule_r_pm is not None:
                            hard_r_pm = min(hard_r_pm, rule_r_pm + dx_row - rule_margin_pm)
                        hard_r_px = min(px1_base, max(px1, int(math.ceil(hard_r_pm * W / 1000.0))))
                        if hard_r_px > px1:
                            band_r = mask[row_y0_px:row_y1_px, px1:hard_r_px].any(axis=0)
                            gap_run = 0
                            ext_end = None
                            for k_i, has_ink in enumerate(band_r):
                                if has_ink:
                                    gap_run = 0
                                else:
                                    gap_run += 1
                                    if gap_run >= cc_gap_px:
                                        ext_end = px1 + k_i - gap_run + 2
                                        break
                            if ext_end is None and not band_r[-1]:
                                ext_end = hard_r_px
                            if ext_end is not None and ext_end > px1:
                                px1 = min(hard_r_px, ext_end)
                                c_right_pm = px1 * 1000.0 / W

                    if rb_l is None and px0 > px0_base and mask[row_y0_px:row_y1_px, px0].any() and mask[row_y0_px:row_y1_px, px0 - 1].any():
                        hard_l_pm = max(
                            0.0,
                            (col_x[c - 1][1] + dx_row + 2.0) if (c - 1) in col_x else (x0_r - 24.0),
                        )
                        if rule_l_pm is not None:
                            hard_l_pm = max(hard_l_pm, rule_l_pm + dx_row + rule_margin_pm)
                        hard_l_px = max(px0_base, min(px0, int(hard_l_pm * W / 1000.0)))
                        if hard_l_px < px0:
                            band_l = mask[row_y0_px:row_y1_px, hard_l_px:px0].any(axis=0)
                            gap_run = 0
                            ext_start = None
                            for k_i in range(len(band_l) - 1, -1, -1):
                                if band_l[k_i]:
                                    gap_run = 0
                                else:
                                    gap_run += 1
                                    if gap_run >= cc_gap_px:
                                        ext_start = hard_l_px + k_i + gap_run - 1
                                        break
                            if ext_start is None and not band_l[0]:
                                ext_start = hard_l_px
                            if ext_start is not None and ext_start < px0:
                                px0 = max(hard_l_px, ext_start)
                                c_left_pm = px0 * 1000.0 / W

            if out_x_bounds is not None:
                out_x_bounds[(r, c)] = (c_left_pm, c_right_pm)

            sl_x0 = px0 - px0_base
            sl_x1 = px1 - px0_base
            yc_v = y_mat[r, sl_x0:sl_x1]
            y_top_v = (y_mat[r - 1, sl_x0:sl_x1] + yc_v) * 0.5 if r > 0 else np.maximum(0.0, yc_v - row_pitch * 0.55)
            y_bot_v = (yc_v + y_mat[r + 1, sl_x0:sl_x1]) * 0.5 if r + 1 < n_rows else np.minimum(1000.0, yc_v + row_pitch * 0.55)
            y_top_v = np.maximum(y_top_v, yc_v - row_pitch * 0.60)
            y_bot_v = np.minimum(y_bot_v, yc_v + row_pitch * 0.60)

            py0 = max(0, int(math.floor(float(y_top_v.min()) * H / 1000.0)))
            py1 = min(H, int(math.ceil(float(y_bot_v.max()) * H / 1000.0)))

            y_at_x = lambda x_val, _r=r, _c=c: _row_fences_at(_r, x_val, _c)[0]

            if py1 - py0 >= 4:
                slot = mask[py0:py1, px0:px1].copy()
                # Apply exact curved row fences column-by-column so tilted cells never grab neighbor rows!
                ys_grid = np.arange(py0, py1, dtype=np.float32)[:, None]
                yt_px = (y_top_v * H / 1000.0)[None, :]
                yb_px = (y_bot_v * H / 1000.0)[None, :]
                slot[(ys_grid < yt_px) | (ys_grid > yb_px)] = 0

                is_dash_cell = val in _DASH_SLOT_VALS
                n_lbl, lbls, stats, _ = cv2.connectedComponentsWithStats(slot, connectivity=8)
                slot_h = py1 - py0
                slot_w = px1 - px0
                glyph_comps: list[tuple[int, float, float, float, int]] = []
                hrule_comps: list[tuple[int, float, float, float, int]] = []
                for li in range(1, n_lbl):
                    area = int(stats[li, cv2.CC_STAT_AREA])
                    ch = int(stats[li, cv2.CC_STAT_HEIGHT])
                    cw = int(stats[li, cv2.CC_STAT_WIDTH])
                    cx_l = int(stats[li, cv2.CC_STAT_LEFT])
                    cy_t = int(stats[li, cv2.CC_STAT_TOP])
                    if area < min_cc_area:
                        continue
                    near_edge = cx_l <= edge_margin_px or (cx_l + cw) >= (slot_w - edge_margin_px)
                    # Drop thin edge-adjacent vertical rule shreds regardless of height
                    if near_edge and cw <= max_shred_w and ch >= 2.2 * cw:
                        continue
                    if cw > max(24, int(slot_w * 0.25)):
                        cy_p, cx_p = np.where(lbls == li)
                        dy_p = (py0 + cy_p.astype(np.float32) + 0.5) * 1000.0 / H - yc_v[cx_p]
                        dy0 = float(dy_p.min())
                        dy1 = float(dy_p.max())
                    else:
                        cx_mid = min(slot_w - 1, max(0, cx_l + cw // 2))
                        yc_loc = float(yc_v[cx_mid])
                        dy0 = (py0 + cy_t) * 1000.0 / H - yc_loc
                        dy1 = (py0 + cy_t + ch) * 1000.0 / H - yc_loc
                    dy_mid = 0.5 * (dy0 + dy1)
                    is_hrule = (not is_dash_cell) and (ch <= max_hrule_h) and (cw >= max(8, int(slot_w * 0.45)))
                    if is_hrule:
                        hrule_comps.append((li, dy0, dy1, dy_mid, area))
                    else:
                        glyph_comps.append((li, dy0, dy1, dy_mid, area))

                keep = np.zeros_like(slot)
                if glyph_comps:
                    raw_row_h = (row_y[r][1] - row_y[r][0]) if r in row_y else line_h_pm
                    is_multiline_row = raw_row_h > row_pitch * 1.45
                    dy_sigma = max(4.0, row_pitch * 0.35)
                    comp_w = [
                        area * math.exp(-0.5 * (dy_mid / dy_sigma) ** 2)
                        for _, _, _, dy_mid, area in glyph_comps
                    ]
                    best_idx = 0
                    best_band_w = -1.0
                    for i, (_, d0_i, d1_i, _, _) in enumerate(glyph_comps):
                        h_i = max(0.5, d1_i - d0_i)
                        bw_sum = 0.0
                        for j, (_, d0_j, d1_j, _, _) in enumerate(glyph_comps):
                            ov = min(d1_i, d1_j) - max(d0_i, d0_j)
                            if ov > 0.0 and ov >= 0.20 * min(h_i, max(0.5, d1_j - d0_j)):
                                bw_sum += comp_w[j]
                        if bw_sum > best_band_w:
                            best_band_w = bw_sum
                            best_idx = i
                    _, b_d0, b_d1, _, _ = glyph_comps[best_idx]
                    b_h = max(0.5, b_d1 - b_d0)
                    core_indices = [
                        j
                        for j, (_, d0_j, d1_j, dmid_j, _) in enumerate(glyph_comps)
                        if (
                            (min(b_d1, d1_j) - max(b_d0, d0_j)) >= 0.35 * min(b_h, max(0.5, d1_j - d0_j))
                            or (b_d0 <= dmid_j <= b_d1)
                        )
                    ]
                    if not core_indices:
                        core_indices = [best_idx]
                    tall_core = [
                        j for j in core_indices if (glyph_comps[j][2] - glyph_comps[j][1]) >= 0.40 * b_h
                    ] or core_indices
                    # Use mass-weighted 25th/75th vertical quantiles across tall core glyphs so a single
                    # raised footnote key or outlier cannot inflate the core band and admit stray specks.
                    tc_ws = [comp_w[j] for j in tall_core]
                    tot_tw = max(1e-6, sum(tc_ws))

                    def _wquant(vals_w: list[tuple[float, float]], q: float) -> float:
                        vals_w.sort(key=lambda t: t[0])
                        acc = 0.0
                        target = q * tot_tw
                        for v, wv in vals_w:
                            acc += wv
                            if acc >= target:
                                return v
                        return vals_w[-1][0]

                    core_dy0 = _wquant([(glyph_comps[j][1], comp_w[j]) for j in tall_core], 0.25)
                    core_dy1 = _wquant([(glyph_comps[j][2], comp_w[j]) for j in tall_core], 0.75)
                    core_h = max(3.0, core_dy1 - core_dy0)
                    compat_y0 = core_dy0 - 0.55 * core_h
                    compat_y1 = core_dy1 + 0.35 * core_h
                    for j, (li, d0_j, d1_j, _, _) in enumerate(glyph_comps):
                        if is_multiline_row or j == best_idx or (d0_j >= compat_y0 and d1_j <= compat_y1):
                            keep[lbls == li] = 1
                    detach_gap = max(0.5, 0.08 * core_h)
                    for li, d0_h, d1_h, _, _ in hrule_comps:
                        if d1_h >= core_dy0 - detach_gap and d0_h <= core_dy1 + detach_gap:
                            keep[lbls == li] = 1

                ys_nz, xs_nz = np.where(keep > 0)
                if len(xs_nz) >= 3:
                    bx0_pm = max(c_left_pm, float((px0 + int(xs_nz.min())) * 1000.0 / W) - pad_x_pm)
                    bx1_pm = min(c_right_pm, float((px0 + int(xs_nz.max()) + 1) * 1000.0 / W) + pad_x_pm)
                    by0_pm = max(0.0, float((py0 + int(ys_nz.min())) * 1000.0 / H) - pad_y_pm)
                    by1_pm = min(1000.0, float((py0 + int(ys_nz.max()) + 1) * 1000.0 / H) + pad_y_pm)
                    tight_aabb = [round(bx0_pm, 1), round(by0_pm, 1), round(bx1_pm, 1), round(by1_pm, 1)]
                    refined_slots[(r, c)] = tight_aabb
                    if is_empty:
                        continue
                    # Measure vertical ink extent relative to the curved row centerline!
                    y_ink_pm = (py0 + ys_nz.astype(np.float32) + 0.5) * 1000.0 / H
                    yc_ink_pm = yc_v[xs_nz]
                    dy_ink = y_ink_pm - yc_ink_pm
                    max_half_dy = row_pitch * 0.52
                    dy_top = max(-max_half_dy, float(dy_ink.min()) - pad_y_pm)
                    dy_bot = min(max_half_dy, float(dy_ink.max()) + pad_y_pm)

                    # Compute local horizontal baseline slope and vertical side-wall slant (dx_pm / dy_pm).
                    # Prefer actual local vertical column rule slant (captures trapezoidal perspective keystone!),
                    # falling back to perpendicular to the tilted baseline when unruled.
                    dx_span = max(1.0, bx1_pm - bx0_pm)
                    h_slope = (float(y_at_x(bx1_pm)) - float(y_at_x(bx0_pm))) / dx_span
                    v_slope = -h_slope * ((H / max(1.0, float(W))) ** 2)
                    rule_slopes: list[float] = []
                    for rb, approx_x in ((rb_l, c_left_pm), (rb_r, c_right_pm)):
                        if rb is None:
                            continue
                        rb_hi = _local_vrule_band(
                            v_rules, max(20.0, ym_row - 90.0), approx_x, half_search_pm=18.0, v_csum=v_csum
                        )
                        rb_lo = _local_vrule_band(
                            v_rules, min(980.0, ym_row + 90.0), approx_x, half_search_pm=18.0, v_csum=v_csum
                        )
                        if rb_hi is not None and rb_lo is not None:
                            dy_r = min(980.0, ym_row + 90.0) - max(20.0, ym_row - 90.0)
                            if dy_r >= 40.0:
                                dx_r = (0.5 * (rb_lo[0] + rb_lo[1]) - 0.5 * (rb_hi[0] + rb_hi[1])) * 1000.0 / W
                                rule_slopes.append(dx_r / dy_r)
                    if rule_slopes:
                        v_slope = float(np.mean(rule_slopes))

                    # Emit true oriented/curved polygon whenever the local page surface is tilted or curved
                    # (never discard real skew into a flat rectangle just because a cell is narrow!).
                    if abs(h_slope) >= 0.004 or abs(v_slope) >= 0.004 or (dy_bot - dy_top) < (by1_pm - by0_pm) - 0.35:
                        # Refine horizontal bounds in de-slanted coordinates so slanted side walls never clip ink corners
                        x_ink_pm = (px0 + xs_nz.astype(np.float32) + 0.5) * 1000.0 / W
                        x_desl = x_ink_pm - float(np.clip(v_slope, -0.25, 0.25)) * dy_ink
                        sx0_o = max(c_left_pm, float(x_desl.min()) - pad_x_pm)
                        sx1_o = min(c_right_pm, float(x_desl.max()) + pad_x_pm)
                        if sx1_o <= sx0_o + 1.0:
                            sx0_o, sx1_o = bx0_pm, bx1_pm
                        _, poly = _build_curved_poly(sx0_o, sx1_o, y_at_x, dy_top, dy_bot, v_slope=v_slope)
                    else:
                        poly = [
                            [tight_aabb[0], tight_aabb[1]],
                            [tight_aabb[2], tight_aabb[1]],
                            [tight_aabb[2], tight_aabb[3]],
                            [tight_aabb[0], tight_aabb[3]],
                        ]
                    refined_boxes[(r, c)] = tight_aabb
                    refined_polys[(r, c)] = poly
                    continue

            # Fallback (ink too faint/thin or blank slot): emit curved slot polygon
            fb_x0 = max(c_left_pm, x0_r) if rb_l is not None else x0_r
            fb_x1 = min(c_right_pm, x1_r) if rb_r is not None else x1_r
            if fb_x1 <= fb_x0 + 2.0:
                fb_x0, fb_x1 = c_left_pm, c_right_pm
            fb_h_slope = (float(y_at_x(fb_x1)) - float(y_at_x(fb_x0))) / max(1.0, fb_x1 - fb_x0)
            fb_v_slope = -fb_h_slope * ((H / max(1.0, float(W))) ** 2)
            aabb, poly = _build_curved_poly(fb_x0, fb_x1, y_at_x, -line_h_pm * 0.5, line_h_pm * 0.5, v_slope=fb_v_slope)
            refined_slots[(r, c)] = aabb
            if not is_empty:
                refined_boxes[(r, c)] = aabb
                refined_polys[(r, c)] = poly

    # Preserve centered row-height boxes for dash/ditto cells so DigaCellNet never upscales
    # a 1.5 pm horizontal stroke 10x and hallucinates text.
    non_dash_hs = [
        b[3] - b[1]
        for (rr, cc), b in refined_boxes.items()
        if rr < n_rows and cc < len(rows[rr]) and rows[rr][cc].strip() not in _DASH_SLOT_VALS
    ]
    median_line_h_pm = float(np.median(non_dash_hs)) if non_dash_hs else line_h_pm
    min_dash_h_pm = max(median_line_h_pm, 11.0)
    for (rr, cc), b in list(refined_boxes.items()):
        if rr < n_rows and cc < len(rows[rr]) and rows[rr][cc].strip() in _DASH_SLOT_VALS:
            cur_h = b[3] - b[1]
            if cur_h < min_dash_h_pm:
                yc_d = 0.5 * (b[1] + b[3])
                new_y0 = max(0.0, math.floor((yc_d - 0.5 * min_dash_h_pm) * 10.0) / 10.0)
                new_y1 = min(1000.0, math.ceil((yc_d + 0.5 * min_dash_h_pm) * 10.0) / 10.0)
                refined_boxes[(rr, cc)] = [b[0], new_y0, b[2], new_y1]
                refined_slots[(rr, cc)] = refined_boxes[(rr, cc)]
                if (rr, cc) in refined_polys:
                    poly = refined_polys[(rr, cc)]
                    half_n = len(poly) // 2
                    add_h = 0.5 * (min_dash_h_pm - cur_h)
                    refined_polys[(rr, cc)] = [
                        [
                            pt[0],
                            round(
                                max(0.0, pt[1] - add_h)
                                if idx < half_n
                                else min(1000.0, pt[1] + add_h),
                                1,
                            ),
                        ]
                        for idx, pt in enumerate(poly)
                    ]

    return (refined_boxes, refined_polys, refined_slots) if return_slots else (refined_boxes, refined_polys)


def refine_table_cell_boxes(
    img: Image.Image,
    rows: list[list[str]],
    raw_boxes: dict[tuple[int, int], list[float]],
) -> dict[tuple[int, int], list[float]]:
    """Backward-compatible wrapper returning tight refined AABB cell boxes."""
    boxes, _ = refine_table_cell_geometry(img, rows, raw_boxes)
    return boxes


_FIG_MARGIN_KEY_RE = re.compile(r"^(?:\d{1,2}\)|[a-z]\)|[*†‡§#]{1,3}\)?)$")
_LBL_MARGIN_KEY_RE = re.compile(r"^(?:[*†‡§]{1,3}\s+[a-z]\)|[a-z]\)|\d{1,2}\)|[*†‡§]{1,3}\)?)$")

_MARGIN_KEY_PROMPT = (
    "What exact footnote reference key is printed in this crop?\n"
    "Examples: 1), 2), 3), 4), 5), 6), a), b), * a), ** a), *, **, †, §).\n"
    "Ignore any faint paper crease or border line. Return ONLY the exact key characters, or NONE if no key is present."
)


def _extract_ink_and_vrules(img: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """Return (clean_ink_mask, v_rules_mask) at image resolution."""
    gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    scale_px = max(1.0, min(w, h) / 1600.0)
    dil = max(3, int(round(2.0 * scale_px)) * 2 + 1)
    dil_kernel = np.ones((dil, dil), np.uint8)

    sw, sh = max(32, w // 4), max(32, h // 4)
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(11, (min(sh, sw) // 18) | 1)
    bg_s = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg_s = cv2.GaussianBlur(bg_s.astype(np.float32), (0, 0), sigmaX=k * 0.5)
    bg = cv2.resize(bg_s, (w, h), interpolation=cv2.INTER_CUBIC)
    ink = np.clip(bg - gray.astype(np.float32), 0.0, 255.0)
    mask = (ink > np.maximum(16.0, bg * 0.14)).astype(np.uint8)

    hl = max(45, int(w * 0.045))
    h_rules_raw = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hl, 1)))
    # Exclude thick vertical ink blocks (e.g. tall bold text or tilted ink bars) from thin horizontal rules
    max_hrule_thick = max(7, int(round(6.0 * scale_px)))
    thick_v = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max_hrule_thick)))
    h_rules_raw[thick_v > 0] = 0
    h_rules = cv2.dilate(h_rules_raw, dil_kernel)
    vl = max(36, int(h * 0.055))
    v_rules_raw = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, vl)))
    v_rules = cv2.dilate(v_rules_raw, dil_kernel)
    clean = mask.copy()
    clean[(h_rules > 0) | (v_rules > 0)] = 0
    return clean, v_rules_raw


def _local_vrule_band(
    v_rules: np.ndarray,
    y_pm: float,
    approx_x_pm: float,
    half_search_pm: float = 22.0,
    *,
    v_csum: np.ndarray | None = None,
) -> tuple[int, int] | None:
    """Locate (left_px, right_px) of the vertical column rule near approx_x_pm around row y_pm."""
    h, w = v_rules.shape
    yc = int(y_pm * h / 1000.0)
    ry0, ry1 = max(0, yc - max(18, int(0.05 * h))), min(h, yc + max(18, int(0.05 * h)))
    lx = max(0, int((approx_x_pm - half_search_pm) * w / 1000.0))
    rx = min(w, int((approx_x_pm + half_search_pm) * w / 1000.0))
    if rx - lx < 4 or ry1 - ry0 < 8:
        return None
    if v_csum is not None:
        prof = (v_csum[ry1, lx:rx] - v_csum[ry0, lx:rx]).astype(np.float32) / float(ry1 - ry0)
    else:
        prof = v_rules[ry0:ry1, lx:rx].mean(axis=0)
    peak_i = int(np.argmax(prof))
    if prof[peak_i] < 0.32:
        return None
    strong = np.where(prof >= 0.28)[0]
    near = [int(i) for i in strong if abs(int(i) - peak_i) <= 22]
    return lx + min(near), lx + max(near) + 1


def _pad_clean_key_crop(
    img: Image.Image, v_rules: np.ndarray, kx0: int, ky0: int, kx1: int, ky1: int
) -> Image.Image:
    """Crop an isolated footnote key, whiten any vertical rule residue, and add clean paper padding."""
    arr = np.array(img.crop((kx0, ky0, kx1, ky1)).convert("RGB"))
    bg_col = np.percentile(arr.reshape(-1, 3), 85, axis=0).astype(np.uint8)
    v_sl = v_rules[ky0:ky1, kx0:kx1]
    if v_sl.shape[:2] == arr.shape[:2] and v_sl.any():
        dil = cv2.dilate(v_sl, np.ones((3, 5), np.uint8))
        arr[dil > 0] = bg_col
    # Paper-colored border padding ensures glyphs right beside a vertical rule (like '6)') never touch the frame edge
    b = max(6, int(round(arr.shape[0] * 0.22)))
    padded = np.full((arr.shape[0] + 2 * b, arr.shape[1] + 2 * b, 3), bg_col, dtype=np.uint8)
    padded[b : b + arr.shape[0], b : b + arr.shape[1]] = arr
    out = Image.fromarray(padded)
    if out.height < 96:
        out = out.resize((max(48, int(out.width * 96 / max(1, out.height))), 96), Image.Resampling.LANCZOS)
    return out


def detect_margin_footnote_candidates(
    img: Image.Image,
    rows: list[list[str]],
    roles: list[str | None],
    boxes: dict[tuple[int, int], list[float]],
    col_x: dict[int, tuple[float, float]],
    *,
    ink_and_vrules: tuple[np.ndarray, np.ndarray] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect isolated left-margin keys in figure cells and right-margin keys after leader dots in labels."""
    if not rows or not boxes or not col_x:
        return [], []
    clean, v_rules = ink_and_vrules if ink_and_vrules is not None else _extract_ink_and_vrules(img)
    h, w = clean.shape
    v_csum = np.zeros((h + 1, w), dtype=np.int32)
    np.cumsum(v_rules, axis=0, out=v_csum[1:])
    n_cols = max((len(r) for r in rows), default=0)

    ref_l: dict[int, float] = {}
    ref_r: dict[int, float] = {}
    for c in range(n_cols):
        ls = [b[0] for (_, cc), b in boxes.items() if cc == c]
        rs = [b[2] for (_, cc), b in boxes.items() if cc == c]
        if ls:
            ref_l[c] = float(np.percentile(ls, 10))
            ref_r[c] = float(np.percentile(rs, 90))
        elif c in col_x:
            ref_l[c], ref_r[c] = col_x[c]

    fig_cands: list[dict[str, Any]] = []
    for r in range(len(rows)):
        if r < len(roles) and roles[r] == "section":
            continue
        for c in range(1, len(rows[r])):
            val = rows[r][c].strip()
            if not val or not is_figure_cell(val) or has_footnote_key(val) or _DATE_CELL_RE.match(val):
                continue
            b = boxes.get((r, c))
            if b is None or (c - 1) not in ref_r or c not in ref_l:
                continue
            ym = 0.5 * (b[1] + b[3])
            approx_l = 0.5 * (ref_r[c - 1] + ref_l[c])
            rb_l = _local_vrule_band(v_rules, ym, approx_l, v_csum=v_csum)
            px0 = (rb_l[1] + 2) if rb_l else int((approx_l + 2.0) * w / 1000.0)
            if (c + 1) in ref_l and c in ref_r:
                rb_r = _local_vrule_band(v_rules, ym, 0.5 * (ref_r[c] + ref_l[c + 1]), v_csum=v_csum)
                px1 = min((rb_r[0] - 2) if rb_r else w, int((b[2] + 3.0) * w / 1000.0))
            else:
                px1 = min(w, int((b[2] + 3.0) * w / 1000.0))
            py0 = max(0, int((b[1] - 2.5) * h / 1000.0))
            py1 = min(h, int((b[3] + 2.5) * h / 1000.0))
            if px1 - px0 < 12 or py1 - py0 < 8:
                continue
            slot = clean[py0:py1, px0:px1]
            slot_h = py1 - py0
            n_l, _, stats, _ = cv2.connectedComponentsWithStats(slot, connectivity=8)
            comps = [
                (int(x), int(y), int(x + cw), int(y + ch), int(a))
                for x, y, cw, ch, a in stats[1:]
                if a >= 14 and ch >= slot_h * 0.28 and not (ch >= slot_h * 0.85 and cw <= 5)
            ]
            if len(comps) < 2:
                continue
            comps.sort(key=lambda t: t[0])
            clusters: list[list[int]] = []
            for comp in comps:
                if not clusters or comp[0] > clusters[-1][2] + max(6, int(slot_h * 0.48)):
                    clusters.append(list(comp))
                else:
                    clusters[-1][1] = min(clusters[-1][1], comp[1])
                    clusters[-1][2] = max(clusters[-1][2], comp[2])
                    clusters[-1][3] = max(clusters[-1][3], comp[3])
                    clusters[-1][4] += comp[4]
            if len(clusters) < 2:
                continue
            val_ws_groups = val.split()
            if len(val_ws_groups) >= 2 and len(clusters) <= len(val_ws_groups):
                continue
            left_cl = clusters[0]
            gap = clusters[1][0] - left_cl[2]
            left_w = left_cl[2] - left_cl[0]
            # Filter leading-digit splits across a thousands/decimal dot on European numbers
            if "." in val:
                n_dot_groups = len([p for p in re.split(r"[.\s]+", val) if p])
                if len(clusters) <= n_dot_groups:
                    if gap < int(slot_h * 0.95):
                        continue
                    if (
                        gap <= max(24, int(slot_h * 1.15))
                        and slot[int(slot_h * 0.45) :, left_cl[2] : clusters[1][0]].any()
                    ):
                        continue
            if gap >= max(10, int(slot_h * 0.58)) and left_w <= max(36, int(slot_h * 1.5)):
                pad_x = max(3, int(slot_h * 0.14))
                pad_y = max(3, int(slot_h * 0.16))
                kx0 = max(px0, px0 + left_cl[0] - pad_x)
                ky0 = max(0, py0 + left_cl[1] - pad_y)
                kx1 = min(px1, px0 + left_cl[2] + pad_x)
                ky1 = min(h, py0 + left_cl[3] + pad_y)
                fig_cands.append({
                    "row": r,
                    "col": c,
                    "crop": _pad_clean_key_crop(img, v_rules, kx0, ky0, kx1, ky1),
                    "key_box_pm": [
                        round(kx0 * 1000.0 / w, 1),
                        round(ky0 * 1000.0 / h, 1),
                        round(kx1 * 1000.0 / w, 1),
                        round(ky1 * 1000.0 / h, 1),
                    ],
                })

    lbl_cands: list[dict[str, Any]] = []
    col0_vals = [rows[r][0].strip() for r in range(len(rows)) if rows[r] and rows[r][0].strip()]
    col0_is_text = bool(col0_vals) and sum(not is_figure_cell(v) for v in col0_vals) / len(col0_vals) >= 0.5
    if col0_is_text and 0 in col_x and 1 in ref_l and 0 in ref_r:
        for r in range(len(rows)):
            if r < len(roles) and roles[r] == "section":
                continue
            val = rows[r][0].strip() if rows[r] else ""
            if not val or has_footnote_key(val):
                continue
            b = boxes.get((r, 0))
            if b is None:
                r_ys = [(boxes[(r, cc)][1], boxes[(r, cc)][3]) for cc in range(1, len(rows[r])) if (r, cc) in boxes]
                if not r_ys:
                    continue
                b = [col_x[0][0], float(np.median([a for a, _ in r_ys])), col_x[0][1], float(np.median([z for _, z in r_ys]))]
            ym = 0.5 * (b[1] + b[3])
            rb_r = _local_vrule_band(v_rules, ym, 0.5 * (ref_r[0] + ref_l[1]), v_csum=v_csum)
            px1 = (rb_r[0] - 2) if rb_r else int((0.5 * (ref_r[0] + ref_l[1]) - 3.0) * w / 1000.0)
            col0_l_px = int(col_x[0][0] * w / 1000.0)
            col0_w_px = px1 - col0_l_px
            if col0_w_px < 40:
                continue
            px0 = max(col0_l_px + int(col0_w_px * 0.62), int((b[0] + 35.0) * w / 1000.0))
            py0 = max(0, int((b[1] - 2.5) * h / 1000.0))
            py1 = min(h, int((b[3] + 2.5) * h / 1000.0))
            if px1 - px0 < 12 or py1 - py0 < 8:
                continue
            slot = clean[py0:py1, px0:px1]
            slot_h = py1 - py0
            n_l, _, stats, _ = cv2.connectedComponentsWithStats(slot, connectivity=8)
            tall = []
            for x, y, cw, ch, a in stats[1:]:
                if ch < slot_h * 0.28 or a < 22:
                    continue
                # Filter thin vertical rules and tall multi-row brace stems touching top/bottom
                if ch >= slot_h * 0.85 and cw <= max(7, int(slot_h * 0.35)):
                    continue
                if x <= 1 and cw > slot_h * 0.5:
                    continue
                tall.append((int(x), int(y), int(x + cw), int(y + ch), int(a)))
            if not tall:
                continue
            tx0, ty0 = min(t[0] for t in tall), min(t[1] for t in tall)
            tx1, ty1 = max(t[2] for t in tall), max(t[3] for t in tall)
            pad_x = max(3, int(slot_h * 0.14))
            pad_y = max(4, int(slot_h * 0.22))
            kx0 = max(px0, px0 + tx0 - pad_x)
            ky0 = max(py0, py0 + ty0 - pad_y)
            kx1 = min(px1, px0 + tx1 + pad_x)
            ky1 = min(py1, py0 + ty1 + pad_y)
            lbl_cands.append({
                "row": r,
                "col": 0,
                "crop": _pad_clean_key_crop(img, v_rules, kx0, ky0, kx1, ky1),
                "key_box_pm": [
                    round(kx0 * 1000.0 / w, 1),
                    round(ky0 * 1000.0 / h, 1),
                    round(kx1 * 1000.0 / w, 1),
                    round(ky1 * 1000.0 / h, 1),
                ],
            })

    return fig_cands, lbl_cands


def _should_accept_zoom_override(
    rows: list[list[str]],
    r_idx: int,
    c_idx: int,
    vlm_val: str,
    cand_val: str,
    cell_conf: float,
) -> bool:
    """Guard against self-confirming neighbor-row overwrites during zoom arbitration.

    A cropped reader lacks row context, so a slightly slipped box causes both DigaCellNet
    and zoomed VLM to agree on the neighboring row's value. Reject any non-sum override
    that copies an adjacent row's value, touches a non-numeric text label, or replaces a
    figure with a structurally unrelated number.
    """
    c_clean = (cand_val or "").strip()
    v_clean = (vlm_val or "").strip()
    if not c_clean or cell_conf < 0.78:
        return False

    c_norm = norm_figure_canonical(c_clean)
    v_norm = norm_figure_canonical(v_clean)
    if c_norm == v_norm or _same_figure_digits_only(v_clean, c_clean):
        return False

    v_is_dash = v_clean in _DASH_OVERRIDE_VALS
    c_is_dash = c_clean in _DASH_OVERRIDE_VALS

    # Never let a non-LLM crop reader overwrite a non-empty text/province label
    if v_clean and not is_figure_cell(v_clean) and not v_is_dash:
        return False

    # Reject if candidate equals the cell directly above or below in the same column
    # (the classic vertical box-slip signature: Irlande -> Italie, r10 -> r09)
    neighbors = set()
    for nr in (r_idx - 1, r_idx + 1):
        if 0 <= nr < len(rows) and c_idx < len(rows[nr]):
            nv = norm_figure_canonical(rows[nr][c_idx])
            if nv:
                neighbors.add(nv)
    if c_norm in neighbors and v_norm != c_norm:
        return False

    # Filling a blank VLM cell with a non-neighbor high-confidence figure is safe
    if not v_clean:
        return is_figure_cell(c_clean)

    # Allow dash <-> figure overrides with high confidence (still guarded by neighbor check above)
    if v_is_dash:
        return is_figure_cell(c_clean)
    if c_is_dash:
        return is_figure_cell(v_clean)

    # Both non-empty figures: require plausible single-cell edit (not a completely different row)
    if not is_figure_cell(c_clean):
        return False
    dv = re.sub(r"\D", "", strip_footnote_key(v_clean))
    dc = re.sub(r"\D", "", strip_footnote_key(c_clean))
    if dv and dc:
        if len(dv) == 1 and len(dc) == 1:
            return True
        if abs(len(dv) - len(dc)) > 1:
            return False
        if _normalized_similarity(dv, dc) < 0.45:
            return False
    return True


def _crop_cell_from_image(
    img: Image.Image,
    box_pm: list[float],
    pad_x_frac: float = 0.10,
    pad_y_frac: float = 0.22,
    *,
    max_pad_x_pm: float = 8.0,
    max_pad_y_pm: float = 6.0,
    x_bounds_pm: tuple[float, float] | None = None,
) -> Image.Image:
    w, h = img.size
    bw = max(2.0, box_pm[2] - box_pm[0])
    bh = max(3.0, box_pm[3] - box_pm[1])
    px = max(2.5, min(max_pad_x_pm, bw * pad_x_frac))
    py = max(2.0, min(max_pad_y_pm, bh * pad_y_frac))
    bx0 = box_pm[0] - px
    bx1 = box_pm[2] + px
    if x_bounds_pm is not None:
        lo_x, hi_x = x_bounds_pm
        bx0 = max(min(box_pm[0], lo_x), bx0)
        bx1 = min(max(box_pm[2], hi_x), bx1)
    x0 = max(0, min(w - 1, int(math.floor(bx0 * w / 1000.0))))
    y0 = max(0, min(h - 1, int(math.floor((box_pm[1] - py) * h / 1000.0))))
    x1 = max(x0 + 1, min(w, int(math.ceil(bx1 * w / 1000.0))))
    y1 = max(y0 + 1, min(h, int(math.ceil((box_pm[3] + py) * h / 1000.0))))
    return img.crop((x0, y0, x1, y1))


def _crop_cell_from_poly(
    img: Image.Image,
    box_pm: list[float],
    poly_pm: list[list[float]] | None,
    *,
    pad_x_frac: float = 0.10,
    pad_y_frac: float = 0.22,
    max_pad_x_pm: float = 8.0,
    max_pad_y_pm: float = 6.0,
    x_bounds_pm: tuple[float, float] | None = None,
) -> Image.Image:
    """Crop a cell, rectifying tilted or curved polygons into upright horizontal images.

    Straight polygons (< 1.5 permille vertical rise across their width) delegate directly
    to axis-aligned cropping with zero resampling overhead.
    """
    def _fallback() -> Image.Image:
        return _crop_cell_from_image(
            img,
            box_pm,
            pad_x_frac=pad_x_frac,
            pad_y_frac=pad_y_frac,
            max_pad_x_pm=max_pad_x_pm,
            max_pad_y_pm=max_pad_y_pm,
            x_bounds_pm=x_bounds_pm,
        )

    if poly_pm is None or len(poly_pm) < 4:
        return _fallback()

    mid = len(poly_pm) // 2
    tl, tr, br, bl = poly_pm[0], poly_pm[mid - 1], poly_pm[mid], poly_pm[-1]
    if abs(tl[1] - tr[1]) < 1.5 and abs(bl[1] - br[1]) < 1.5:
        return _fallback()

    w, h = img.size
    sx = w / 1000.0
    sy = h / 1000.0
    tl_px = np.array([tl[0] * sx, tl[1] * sy], dtype=np.float64)
    tr_px = np.array([tr[0] * sx, tr[1] * sy], dtype=np.float64)
    br_px = np.array([br[0] * sx, br[1] * sy], dtype=np.float64)
    bl_px = np.array([bl[0] * sx, bl[1] * sy], dtype=np.float64)

    u_vec = 0.5 * ((tr_px - tl_px) + (br_px - bl_px))
    v_vec = 0.5 * ((bl_px - tl_px) + (br_px - tr_px))
    w_px = float(np.linalg.norm(u_vec))
    h_px = float(np.linalg.norm(v_vec))
    if w_px < 1.5 or h_px < 1.5 or u_vec[0] <= 0.5 or v_vec[1] <= 0.5:
        return _fallback()
    u_hat = u_vec / w_px
    v_hat = v_vec / h_px
    if float(u_hat[0] * v_hat[1] - u_hat[1] * v_hat[0]) <= 0.2:
        return _fallback()

    # Expand normal margins if a multi-point curved ribbon bows outside its corner chords.
    sag_top_px = 0.0
    sag_bot_px = 0.0
    if len(poly_pm) > 4:
        t_dir = tr_px - tl_px
        t_len = float(np.linalg.norm(t_dir))
        if t_len > 1e-3:
            t_n = np.array([-t_dir[1], t_dir[0]], dtype=np.float64) / t_len
            for pt in poly_pm[1 : mid - 1]:
                p_px = np.array([pt[0] * sx, pt[1] * sy], dtype=np.float64)
                sag_top_px = max(sag_top_px, float(np.dot(tl_px - p_px, t_n)))
        b_dir = br_px - bl_px
        b_len = float(np.linalg.norm(b_dir))
        if b_len > 1e-3:
            b_n = np.array([-b_dir[1], b_dir[0]], dtype=np.float64) / b_len
            for pt in poly_pm[mid + 1 : -1]:
                p_px = np.array([pt[0] * sx, pt[1] * sy], dtype=np.float64)
                sag_bot_px = max(sag_bot_px, float(np.dot(p_px - bl_px, b_n)))

    poly_w_pm = max(2.0, w_px * 1000.0 / max(1, w))
    poly_h_pm = max(3.0, h_px * 1000.0 / max(1, h))
    pad_x_px = max(2.5, min(max_pad_x_pm, poly_w_pm * pad_x_frac)) * sx
    pad_y_px = max(2.0, min(max_pad_y_pm, poly_h_pm * pad_y_frac)) * sy

    tl_v = tl_px - (pad_y_px + sag_top_px) * v_hat
    tr_v = tr_px - (pad_y_px + sag_top_px) * v_hat
    br_v = br_px + (pad_y_px + sag_bot_px) * v_hat
    bl_v = bl_px + (pad_y_px + sag_bot_px) * v_hat

    min_left_x = min(float(tl_v[0]), float(bl_v[0]))
    max_right_x = max(float(tr_v[0]), float(br_v[0]))
    if x_bounds_pm is not None:
        lo_x_px = max(0.0, x_bounds_pm[0] * sx)
        hi_x_px = min(float(w), x_bounds_pm[1] * sx)
        lim_l_px = min(min_left_x, lo_x_px)
        lim_r_px = max(max_right_x, hi_x_px)
    else:
        lim_l_px = min(min_left_x, 0.0)
        lim_r_px = max(max_right_x, float(w))

    ux = max(1e-6, float(u_hat[0]))
    pad_l = min(pad_x_px, max(0.0, (min_left_x - lim_l_px) / ux))
    pad_r = min(pad_x_px, max(0.0, (lim_r_px - max_right_x) / ux))

    src = np.array(
        [
            tl_v - pad_l * u_hat,
            tr_v + pad_r * u_hat,
            br_v + pad_r * u_hat,
            bl_v - pad_l * u_hat,
        ],
        dtype=np.float32,
    )

    rx0 = max(0, int(math.floor(float(src[:, 0].min()))) - 2)
    ry0 = max(0, int(math.floor(float(src[:, 1].min()))) - 2)
    rx1 = min(w, int(math.ceil(float(src[:, 0].max()))) + 2)
    ry1 = min(h, int(math.ceil(float(src[:, 1].max()))) + 2)
    if rx1 - rx0 < 2 or ry1 - ry0 < 2:
        return _fallback()

    out_w = max(
        4,
        int(
            round(
                0.5
                * (
                    float(np.linalg.norm(src[1] - src[0]))
                    + float(np.linalg.norm(src[2] - src[3]))
                )
            )
        ),
    )
    out_h = max(
        4,
        int(
            round(
                0.5
                * (
                    float(np.linalg.norm(src[3] - src[0]))
                    + float(np.linalg.norm(src[2] - src[1]))
                )
            )
        ),
    )

    roi = np.asarray(img.crop((rx0, ry0, rx1, ry1)).convert("RGB"))
    src_local = src - np.array([rx0 + 0.5, ry0 + 0.5], dtype=np.float32)
    dst = np.array(
        [
            [-0.5, -0.5],
            [float(out_w) - 0.5, -0.5],
            [float(out_w) - 0.5, float(out_h) - 0.5],
            [-0.5, float(out_h) - 0.5],
        ],
        dtype=np.float32,
    )
    M = cv2.getPerspectiveTransform(src_local, dst)
    warped = cv2.warpPerspective(
        roi,
        M,
        (out_w, out_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return Image.fromarray(warped)


def _vertical_sum_blocks(eff_roles: list[str | None]) -> list[tuple[int, int, int]]:
    """Return vertical sum blocks as (tot_row, data_start, data_end) half-open ranges.

    Supports both standard bottom totals/subtotals and a top-of-table total at row 0
    when roles[0] == 'total' and no bottom total closes that leading block.
    """
    n = len(eff_roles)
    if n < 3:
        return []
    blocks: list[tuple[int, int, int]] = []
    for r in range(n):
        if eff_roles[r] not in ("total", "subtotal"):
            continue
        start = 0
        for prev in range(r - 1, -1, -1):
            if eff_roles[prev] in ("section", "total", "subtotal", "head"):
                start = prev + 1
                break
        if r - start >= 2:
            blocks.append((r, start, r))
    if eff_roles[0] == "total":
        stop = 1
        while stop < n and eff_roles[stop] not in ("section", "total", "subtotal", "head"):
            stop += 1
        has_bottom_total = stop < n and eff_roles[stop] in ("total", "subtotal")
        if not has_bottom_total and (stop - 1) >= 2:
            blocks.append((0, 1, stop))
    return blocks


def _check_sum_closure(
    rows: list[list[str]],
    roles: list[str | None],
    col_idx: int,
    row_idx: int,
    candidate_val: str,
) -> bool:
    """Return True if substituting candidate_val at (row_idx, col_idx) makes a total row sum close."""
    n = len(rows)
    if row_idx < 0 or row_idx >= n or col_idx < 0 or col_idx >= len(rows[row_idx]):
        return False
    eff_roles = _effective_roles(rows, roles)
    blocks = _vertical_sum_blocks(eff_roles)
    if not blocks:
        return False
    dot_th = _col_uses_dot_thousands(rows, col_idx, extra_vals=(candidate_val,))
    tol = _col_sum_tolerance(rows, col_idx, dot_thousands=dot_th, extra_vals=(candidate_val,))

    cand_num = _parse_float(candidate_val, dot_thousands=dot_th)
    raw_cur = rows[row_idx][col_idx]
    cur_clean = norm_figure_canonical(raw_cur)
    cur_parsed = _parse_float(raw_cur, dot_thousands=dot_th)
    if cand_num is None:
        return False
    if cur_parsed is None:
        if cur_clean not in ("", "-"):
            return False
        cur_num = 0.0
    else:
        cur_num = cur_parsed
    if abs(cand_num - cur_num) < 1e-6:
        return False

    for tot_row, start, end in blocks:
        if row_idx == tot_row:
            tot = 0.0
            cnt = 0
            for r in range(start, end):
                if col_idx >= len(rows[r]):
                    continue
                v = _parse_float(rows[r][col_idx], dot_thousands=dot_th)
                if v is not None:
                    tot += v
                    cnt += 1
            if cnt >= 2 and abs(tot - cur_num) > tol and abs(tot - cand_num) <= tol:
                return True
        elif start <= row_idx < end:
            if col_idx >= len(rows[tot_row]):
                continue
            tot_val = _parse_float(rows[tot_row][col_idx], dot_thousands=dot_th)
            if tot_val is None:
                continue
            s_cur = 0.0
            cnt = 0
            for r in range(start, end):
                if col_idx >= len(rows[r]):
                    continue
                v = _parse_float(rows[r][col_idx], dot_thousands=dot_th)
                if v is not None:
                    s_cur += v
                    cnt += 1
            cnt_new = cnt + (1 if cur_parsed is None else 0)
            if cnt_new < 2 or cnt < 1:
                continue
            s_new = s_cur - cur_num + cand_num
            if abs(s_cur - tot_val) > tol and abs(s_new - tot_val) <= tol:
                return True
    return False


def _breaks_closed_sum(
    rows: list[list[str]],
    roles: list[str | None],
    col_idx: int,
    row_idx: int,
    candidate_val: str,
) -> bool:
    """Return True if substituting candidate_val at (row_idx, col_idx) breaks a currently closing sum block."""
    n = len(rows)
    if row_idx < 0 or row_idx >= n or col_idx < 0 or col_idx >= len(rows[row_idx]):
        return False
    eff_roles = _effective_roles(rows, roles)
    if eff_roles[row_idx] in ("section", "head"):
        return False
    blocks = _vertical_sum_blocks(eff_roles)
    if not blocks:
        return False

    dot_th = _col_uses_dot_thousands(rows, col_idx)
    tol_cur = _col_sum_tolerance(rows, col_idx, dot_thousands=dot_th)
    tol_new = min(
        tol_cur,
        _col_sum_tolerance(rows, col_idx, dot_thousands=dot_th, extra_vals=(candidate_val,)),
    )

    raw_cur = rows[row_idx][col_idx]
    cur_parsed = _parse_float(raw_cur, dot_thousands=dot_th)
    cand_parsed = _parse_float(candidate_val, dot_thousands=dot_th)

    for tot_row, start, end in blocks:
        if row_idx == tot_row:
            if cur_parsed is None:
                continue
            tot = 0.0
            cnt = 0
            for r in range(start, end):
                if col_idx >= len(rows[r]):
                    continue
                v = _parse_float(rows[r][col_idx], dot_thousands=dot_th)
                if v is not None:
                    tot += v
                    cnt += 1
            if cnt >= 2 and abs(tot - cur_parsed) <= tol_cur:
                if cand_parsed is None or abs(tot - cand_parsed) > tol_new:
                    return True
        elif start <= row_idx < end:
            if col_idx >= len(rows[tot_row]):
                continue
            tot_val = _parse_float(rows[tot_row][col_idx], dot_thousands=dot_th)
            if tot_val is None:
                continue
            s_cur = 0.0
            cnt = 0
            for r in range(start, end):
                if col_idx >= len(rows[r]):
                    continue
                v = _parse_float(rows[r][col_idx], dot_thousands=dot_th)
                if v is not None:
                    s_cur += v
                    cnt += 1
            if cnt < 2 or abs(s_cur - tot_val) > tol_cur:
                continue
            cur_num = cur_parsed if cur_parsed is not None else 0.0
            cand_num = cand_parsed if cand_parsed is not None else 0.0
            s_new = s_cur - cur_num + cand_num
            if abs(s_new - tot_val) > tol_new:
                return True
    return False


@dataclass(frozen=True)
class _RowRelation:
    kind: str  # "add3", "sum_n", "diff4"
    terms: tuple[tuple[int, int], ...]  # ((col_idx, coeff in {-1, +1}), ...)
    tol: float


def _canonical_terms(terms: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    ordered = sorted(terms, key=lambda t: t[0])
    if ordered and ordered[0][1] < 0:
        ordered = [(c, -s) for c, s in ordered]
    return tuple(ordered)


def _discover_row_relations(
    rows: list[list[str]], roles: list[str | None]
) -> list[_RowRelation]:
    """Auto-discover exact horizontal equations holding across a majority of parsed rows.

    Detects 3-column sums (a + b == c), multi-column sums (c_tot == sum(other_cols)),
    and 4-column net differences (a - b == c - d) when holding on >= max(4, int(0.75 * n_parsed)).
    """
    n_rows = len(rows)
    n_cols = max((len(r) for r in rows), default=0)
    if n_rows < 4 or n_cols < 3:
        return []
    eff_roles = _effective_roles(rows, roles)
    cand_rows = [
        r for r in range(n_rows) if eff_roles[r] not in ("section", "head", "note", "units")
    ]
    if len(cand_rows) < 4:
        return []

    n_cand = len(cand_rows)
    col_dot_th = {c: _col_uses_dot_thousands(rows, c) for c in range(n_cols)}
    col_tol = {c: _col_sum_tolerance(rows, c, dot_thousands=col_dot_th[c]) for c in range(n_cols)}

    num_cols: list[int] = []
    col_v_list: list[np.ndarray] = []
    col_ok_list: list[np.ndarray] = []
    col_pres_list: list[np.ndarray] = []
    col_nz_list: list[np.ndarray] = []
    for c in range(n_cols):
        v_arr = np.zeros(n_cand, dtype=np.float64)
        ok_arr = np.zeros(n_cand, dtype=bool)
        pres_arr = np.zeros(n_cand, dtype=bool)
        nz_arr = np.zeros(n_cand, dtype=bool)
        dot_th = col_dot_th[c]
        for idx, r in enumerate(cand_rows):
            raw = rows[r][c] if c < len(rows[r]) else ""
            v = _parse_float(raw, dot_thousands=dot_th)
            if v is not None:
                v_arr[idx] = v
                ok_arr[idx] = True
                pres_arr[idx] = True
                if abs(v) > 1e-9:
                    nz_arr[idx] = True
            elif norm_figure_canonical(strip_footnote_key(raw)) in ("", "-"):
                ok_arr[idx] = True
        n_pres = int(pres_arr.sum())
        n_nz = int(nz_arr.sum())
        n_bad = n_cand - int(ok_arr.sum())
        if n_pres >= 1 and n_nz >= 1 and n_pres >= n_bad:
            num_cols.append(c)
            col_v_list.append(v_arr)
            col_ok_list.append(ok_arr)
            col_pres_list.append(pres_arr)
            col_nz_list.append(nz_arr)

    m = len(num_cols)
    if m < 3:
        return []

    V = np.stack(col_v_list, axis=1)      # [R, M]
    OK = np.stack(col_ok_list, axis=1)    # [R, M]
    PRES = np.stack(col_pres_list, axis=1)
    NZ = np.stack(col_nz_list, axis=1)

    def _score_terms(idx_terms: list[tuple[int, int]]) -> tuple[int, int, float, np.ndarray] | None:
        idxs = [i for i, _ in idx_terms]
        row_ok = np.all(OK[:, idxs], axis=1)
        n_pres_r = PRES[:, idxs].sum(axis=1)
        any_nz_r = np.any(NZ[:, idxs], axis=1)
        valid_r = row_ok & (n_pres_r >= 2) & any_nz_r
        n_parsed = int(valid_r.sum())
        if n_parsed < 4:
            return None
        tol = max(col_tol[num_cols[i]] for i in idxs)
        coeffs = np.array([s for _, s in idx_terms], dtype=np.float64)
        res = V[valid_r][:, idxs] @ coeffs
        hits_sub = np.abs(res) <= tol
        n_hits = int(hits_sub.sum())
        if n_hits < max(4, int(0.75 * n_parsed)):
            return None
        nz_hits = NZ[valid_r][hits_sub][:, idxs]
        if not bool(np.all(np.any(nz_hits, axis=0))):
            return None
        return n_hits, n_parsed, tol, valid_r

    def _subset_max_hits(idx_terms: list[tuple[int, int]], tol: float, valid_r: np.ndarray) -> int:
        best_sub = 0
        for drop_k in range(len(idx_terms)):
            sub = idx_terms[:drop_k] + idx_terms[drop_k + 1 :]
            s_idxs = [i for i, _ in sub]
            s_coeffs = np.array([s for _, s in sub], dtype=np.float64)
            s_res = V[valid_r][:, s_idxs] @ s_coeffs
            best_sub = max(best_sub, int((np.abs(s_res) <= tol).sum()))
        return best_sub

    seen_terms: set[tuple[tuple[int, int], ...]] = set()
    add3_found: list[tuple[_RowRelation, int]] = []
    sum_n_found: list[tuple[_RowRelation, int]] = []
    diff4_found: list[tuple[_RowRelation, int]] = []

    # 1. 3-column additive: a + b == c
    for i, j, k in combinations(range(m), 3):
        for pat in (((i, 1), (j, 1), (k, -1)), ((i, 1), (j, -1), (k, 1)), ((i, -1), (j, 1), (k, 1))):
            sc = _score_terms(list(pat))
            if sc is None:
                continue
            n_hits, _, tol, _ = sc
            c_terms = _canonical_terms([(num_cols[ix], s) for ix, s in pat])
            if c_terms not in seen_terms:
                seen_terms.add(c_terms)
                add3_found.append((_RowRelation("add3", c_terms, tol), n_hits))

    # 2. Multi-column sum (4+ columns): c_tot == sum(other_cols)
    if m >= 4:
        for k in range(m):
            cand_others: list[tuple[int, ...]] = []
            seen_o: set[tuple[int, ...]] = set()
            all_other = tuple(j for j in range(m) if j != k)
            if len(all_other) >= 3:
                seen_o.add(all_other)
                cand_others.append(all_other)
            for a in range(0, k - 2):
                sl = tuple(range(a, k))
                if sl not in seen_o:
                    seen_o.add(sl)
                    cand_others.append(sl)
            for b in range(k + 4, m + 1):
                sl = tuple(range(k + 1, b))
                if sl not in seen_o:
                    seen_o.add(sl)
                    cand_others.append(sl)
            for others in cand_others:
                idx_terms = [(k, -1)] + [(j, 1) for j in others]
                sc = _score_terms(idx_terms)
                if sc is None:
                    continue
                n_hits, _, tol, valid_r = sc
                if _subset_max_hits(idx_terms, tol, valid_r) >= n_hits:
                    continue
                c_terms = _canonical_terms([(num_cols[ix], s) for ix, s in idx_terms])
                if c_terms not in seen_terms:
                    seen_terms.add(c_terms)
                    sum_n_found.append((_RowRelation("sum_n", c_terms, tol), n_hits))

    # 3. 4-column net difference: a - b == c - d
    if m >= 4:
        for i, j, k, l in combinations(range(m), 4):
            if m > 16 and (l - i) > 8:
                continue
            for pat in (
                ((i, 1), (j, -1), (k, -1), (l, 1)),
                ((i, 1), (j, 1), (k, -1), (l, -1)),
                ((i, 1), (j, -1), (k, 1), (l, -1)),
            ):
                idx_terms = list(pat)
                sc = _score_terms(idx_terms)
                if sc is None:
                    continue
                n_hits, _, tol, valid_r = sc
                if _subset_max_hits(idx_terms, tol, valid_r) >= n_hits:
                    continue
                c_terms = _canonical_terms([(num_cols[ix], s) for ix, s in idx_terms])
                if c_terms not in seen_terms:
                    seen_terms.add(c_terms)
                    diff4_found.append((_RowRelation("diff4", c_terms, tol), n_hits))

    # Drop partial 3-column shadows subsumed by a strictly stronger 4+ column relation
    superset_rels = [(frozenset(c for c, _ in rel.terms), hits) for rel, hits in (diff4_found + sum_n_found)]
    out: list[_RowRelation] = []
    for rel, hits in add3_found:
        cset = frozenset(c for c, _ in rel.terms)
        if any(cset.issubset(sc) and hits < sh for sc, sh in superset_rels):
            continue
        out.append(rel)
    out.extend(rel for rel, _ in sum_n_found)
    out.extend(rel for rel, _ in diff4_found)
    return out


def _diff4_excluded_columns(
    rows: list[list[str]], roles: list[str | None], row_rels: list[_RowRelation]
) -> set[int]:
    """Return columns in discovered 4-column difference relations whose totals are net differences."""
    diff4_rels = [rel for rel in row_rels if rel.kind == "diff4"]
    if not diff4_rels:
        return set()
    eff_roles = _effective_roles(rows, roles)
    data_rows = [
        r for r in range(len(rows)) if eff_roles[r] not in ("section", "head", "total", "subtotal", "note", "units")
    ]
    n_data = len(data_rows)
    excl: set[int] = set()
    dot_cache: dict[int, bool] = {}

    def _nz_rows(c: int) -> set[int]:
        if c not in dot_cache:
            dot_cache[c] = _col_uses_dot_thousands(rows, c)
        dt = dot_cache[c]
        out_r: set[int] = set()
        for r in data_rows:
            if c < len(rows[r]):
                v = _parse_float(rows[r][c], dot_thousands=dt)
                if v is not None and abs(v) > 1e-9:
                    out_r.add(r)
        return out_r

    for rel in diff4_rels:
        pos = [c for c, s in rel.terms if s > 0]
        neg = [c for c, s in rel.terms if s < 0]
        if len(pos) != 2 or len(neg) != 2 or n_data == 0:
            excl.update(c for c, _ in rel.terms)
            continue
        nz_map = {c: _nz_rows(c) for c, _ in rel.terms}
        # In net-difference tables, the paired +/- difference columns are mutually exclusive per row
        for p_a, n_a, p_b, n_b in (
            (pos[0], neg[0], pos[1], neg[1]),
            (pos[0], neg[1], pos[1], neg[0]),
        ):
            both_a = len(nz_map[p_a] & nz_map[n_a])
            both_b = len(nz_map[p_b] & nz_map[n_b])
            lim = max(0, int(0.10 * n_data))
            if both_a <= lim and both_b > max(1, 3 * both_a):
                excl.update((p_a, n_a))
                break
            if both_b <= lim and both_a > max(1, 3 * both_b):
                excl.update((p_b, n_b))
                break
    return excl


def _eval_row_relation(
    rows: list[list[str]],
    rel: _RowRelation,
    r_idx: int,
    *,
    override: tuple[int, str] | None = None,
) -> float | None:
    """Evaluate signed residual of a horizontal relation on row r_idx, or None if unparseable."""
    res = 0.0
    n_present = 0
    n_nonzero = 0
    row = rows[r_idx]
    for c, coeff in rel.terms:
        if override is not None and override[0] == c:
            raw = override[1]
            dot_th = _col_uses_dot_thousands(rows, c, extra_vals=(raw,))
        else:
            raw = row[c] if c < len(row) else ""
            dot_th = _col_uses_dot_thousands(rows, c)
        v = _parse_float(raw, dot_thousands=dot_th)
        if v is not None:
            res += coeff * v
            n_present += 1
            if abs(v) > 1e-9:
                n_nonzero += 1
        elif norm_figure_canonical(strip_footnote_key(raw)) in ("", "-"):
            continue
        else:
            return None
    if n_present < 2 or n_nonzero < 1:
        return None
    return res


def _check_row_eq_closure(
    rows: list[list[str]],
    roles: list[str | None],
    row_rels: list[_RowRelation],
    r_idx: int,
    c_idx: int,
    cand_val: str,
) -> bool:
    """Return True if substituting cand_val at (r_idx, c_idx) closes a broken horizontal relation."""
    if not row_rels or r_idx < 0 or r_idx >= len(rows) or c_idx < 0 or c_idx >= len(rows[r_idx]):
        return False
    eff_roles = _effective_roles(rows, roles)
    if eff_roles[r_idx] in ("section", "head", "note", "units"):
        return False
    dot_th = _col_uses_dot_thousands(rows, c_idx, extra_vals=(cand_val,))
    cand_num = _parse_float(cand_val, dot_thousands=dot_th)
    if cand_num is None:
        if norm_figure_canonical(strip_footnote_key(cand_val)) not in ("", "-"):
            return False
        cand_num = 0.0
    cur_parsed = _parse_float(rows[r_idx][c_idx], dot_thousands=dot_th)
    cur_num = cur_parsed if cur_parsed is not None else 0.0
    if abs(cand_num - cur_num) < 1e-6:
        return False

    closed_any = False
    for rel in row_rels:
        if not any(c == c_idx for c, _ in rel.terms):
            continue
        cur_res = _eval_row_relation(rows, rel, r_idx)
        new_res = _eval_row_relation(rows, rel, r_idx, override=(c_idx, cand_val))
        if cur_res is not None and abs(cur_res) <= rel.tol:
            if new_res is None or abs(new_res) > rel.tol:
                return False
        elif cur_res is not None and abs(cur_res) > rel.tol:
            if new_res is not None and abs(new_res) <= rel.tol:
                closed_any = True
    return closed_any


def _breaks_closed_row_eq(
    rows: list[list[str]],
    roles: list[str | None],
    row_rels: list[_RowRelation],
    r_idx: int,
    c_idx: int,
    cand_val: str,
) -> bool:
    """Return True if substituting cand_val at (r_idx, c_idx) breaks an already-closed row equation."""
    if not row_rels or r_idx < 0 or r_idx >= len(rows) or c_idx < 0 or c_idx >= len(rows[r_idx]):
        return False
    eff_roles = _effective_roles(rows, roles)
    if eff_roles[r_idx] in ("section", "head", "note", "units"):
        return False
    for rel in row_rels:
        if not any(c == c_idx for c, _ in rel.terms):
            continue
        cur_res = _eval_row_relation(rows, rel, r_idx)
        if cur_res is None or abs(cur_res) > rel.tol:
            continue
        new_res = _eval_row_relation(rows, rel, r_idx, override=(c_idx, cand_val))
        if new_res is None or abs(new_res) > rel.tol:
            return True
    return False


def _row_breaks_any_rel(
    rows: list[list[str]],
    eff_roles: list[str | None],
    row_rels: list[_RowRelation],
    r_idx: int,
    c_idx: int | None = None,
) -> bool:
    """Return True if row r_idx currently fails any discovered horizontal relation (optionally involving c_idx)."""
    if not row_rels or r_idx < 0 or r_idx >= len(rows):
        return False
    if eff_roles[r_idx] in ("section", "head", "note", "units"):
        return False
    for rel in row_rels:
        if c_idx is not None and not any(c == c_idx for c, _ in rel.terms):
            continue
        cur_res = _eval_row_relation(rows, rel, r_idx)
        if cur_res is not None and abs(cur_res) > rel.tol:
            return True
    return False


def _vertical_sum_residual_effect(
    rows: list[list[str]],
    v_blocks: list[tuple[int, int, int]],
    diff4_excl_cols: set[int],
    col_idx: int,
    row_idx: int,
    candidate_val: str,
) -> str:
    """Return how candidate_val affects vertical sum blocks containing (row_idx, col_idx).

    Returns one of: 'no_block', 'breaks', 'reduces', 'closes'.
    """
    if col_idx in diff4_excl_cols:
        return "no_block"
    relevant = [
        blk for blk in v_blocks if row_idx == blk[0] or (blk[1] <= row_idx < blk[2])
    ]
    if not relevant:
        return "no_block"
    dot_th = _col_uses_dot_thousands(rows, col_idx, extra_vals=(candidate_val,))
    tol_cur = _col_sum_tolerance(rows, col_idx, dot_thousands=dot_th)
    tol_new = min(
        tol_cur,
        _col_sum_tolerance(rows, col_idx, dot_thousands=dot_th, extra_vals=(candidate_val,)),
    )
    cand_num = _parse_float(candidate_val, dot_thousands=dot_th)
    if cand_num is None:
        return "breaks"
    cur_parsed = _parse_float(rows[row_idx][col_idx], dot_thousands=dot_th)
    cur_num = cur_parsed if cur_parsed is not None else 0.0

    best_effect = "no_block"
    for tot_row, start, end in relevant:
        if col_idx >= len(rows[tot_row]):
            continue
        tot_val = _parse_float(rows[tot_row][col_idx], dot_thousands=dot_th)
        if tot_val is None and row_idx != tot_row:
            continue
        s_cur = 0.0
        cnt = 0
        for r in range(start, end):
            if col_idx >= len(rows[r]):
                continue
            v = _parse_float(rows[r][col_idx], dot_thousands=dot_th)
            if v is not None:
                s_cur += v
                cnt += 1
        if cnt < 2:
            continue
        if row_idx == tot_row:
            if cur_parsed is None:
                continue
            old_res = abs(s_cur - cur_parsed)
            new_res = abs(s_cur - cand_num)
        else:
            assert tot_val is not None
            old_res = abs(s_cur - tot_val)
            new_res = abs((s_cur - cur_num + cand_num) - tot_val)
        if old_res <= tol_cur:
            if new_res > tol_new:
                return "breaks"
            continue
        if new_res <= tol_new:
            best_effect = "closes"
        elif new_res < old_res - 1e-6:
            if best_effect != "closes":
                best_effect = "reduces"
        else:
            return "breaks"
    return best_effect


def _substitute_runner_up_digit(vlm_val: str, cp_text: str, pos: int, alt_ch: str) -> str:
    """Substitute single digit alt_ch at pos in cp_text, preserving vlm_val formatting and keys."""
    if pos < 0 or pos >= len(cp_text):
        return cp_text
    cp_parts = _SUITE_KEY_SPLIT_RE.split(cp_text)
    cp_bodies = [
        (i, cp_parts[i]) for i in range(0, len(cp_parts), 2) if cp_parts[i].strip()
    ]
    vlm_parts = _SUITE_KEY_SPLIT_RE.split(vlm_val)
    vlm_bodies = [
        (i, vlm_parts[i]) for i in range(0, len(vlm_parts), 2) if vlm_parts[i].strip()
    ]
    if len(cp_bodies) == 1 and len(vlm_bodies) == 1:
        cp_bidx, cp_body = cp_bodies[0]
        vlm_bidx, vlm_body = vlm_bodies[0]
        cp_body_start = sum(len(p) for p in cp_parts[:cp_bidx])
        rel_pos = pos - cp_body_start
        if 0 <= rel_pos < len(cp_body):
            cp_digits = re.sub(r"\D", "", cp_body)
            vlm_digits = re.sub(r"\D", "", vlm_body)
            if cp_digits and cp_digits == vlm_digits:
                target_didx = sum(1 for ch in cp_body[:rel_pos] if ch.isdigit())
                cur_didx = 0
                for v_pos, v_ch in enumerate(vlm_body):
                    if v_ch.isdigit():
                        if cur_didx == target_didx:
                            if v_ch == cp_text[pos]:
                                vlm_parts[vlm_bidx] = (
                                    vlm_body[:v_pos] + alt_ch + vlm_body[v_pos + 1 :]
                                )
                                return "".join(vlm_parts)
                            break
                        cur_didx += 1
    return cp_text[:pos] + alt_ch + cp_text[pos + 1 :]


def _apply_runner_up_double_sum(
    rows: list[list[str]],
    roles: list[str | None],
    cell_preds: dict[tuple[int, int], CellPrediction],
    col_reliable: dict[int, bool],
    boxes_reliable: bool,
    row_rels: list[_RowRelation],
    v_blocks: list[tuple[int, int, int]],
    diff4_excl_cols: set[int],
    verified_by: dict[tuple[int, int], str],
    cell_conf: dict[tuple[int, int], float],
    disagreements: list[dict[str, Any]],
    *,
    min_runner_up_prob: float = 0.015,
) -> list[tuple[int, int, str, str]]:
    """Resolve visually ambiguous single digits via DigaCell runner-ups closing row + column sums.

    Only applies a single-digit swap when DigaCell assigns runner-up probability >= min_runner_up_prob
    (preserving crisp printed misprints), the swap closes a broken horizontal row equation, and it
    closes or strictly reduces a broken vertical sum without breaking any closed sum or equation.
    """
    if not row_rels or not v_blocks or not cell_preds:
        return []
    eff_roles = _effective_roles(rows, roles)
    cands: list[tuple[int, float, int, int, str, str, CellPrediction]] = []
    for (r_idx, c_idx), cp in cell_preds.items():
        if r_idx < 0 or r_idx >= len(rows) or c_idx < 0 or c_idx >= len(rows[r_idx]):
            continue
        if c_idx in diff4_excl_cols:
            continue
        if not col_reliable.get(c_idx, boxes_reliable):
            continue
        if not cp.text or not cp.runner_ups or len(cp.runner_ups) != len(cp.text):
            continue
        cur_val = rows[r_idx][c_idx].strip()
        if not cur_val or not is_figure_cell(cur_val) or not is_figure_cell(cp.text):
            continue
        if not _row_breaks_any_rel(rows, eff_roles, row_rels, r_idx, c_idx):
            continue
        cur_digits = re.sub(r"\D", "", strip_footnote_key(cur_val))
        if not cur_digits:
            continue
        for pos, (alt_ch, alt_p) in enumerate(cp.runner_ups):
            if alt_p < min_runner_up_prob:
                continue
            if not cp.text[pos].isdigit() or len(alt_ch) != 1 or not alt_ch.isdigit():
                continue
            if alt_ch == cp.text[pos]:
                continue
            cand_val = _substitute_runner_up_digit(cur_val, cp.text, pos, alt_ch)
            if has_footnote_key(cur_val) and not has_footnote_key(cand_val):
                continue
            cand_digits = re.sub(r"\D", "", strip_footnote_key(cand_val))
            if len(cand_digits) != len(cur_digits):
                continue
            if sum(a != b for a, b in zip(cur_digits, cand_digits)) != 1:
                continue
            if not _check_row_eq_closure(rows, roles, row_rels, r_idx, c_idx, cand_val):
                continue
            v_eff = _vertical_sum_residual_effect(
                rows, v_blocks, diff4_excl_cols, c_idx, r_idx, cand_val
            )
            if v_eff not in ("closes", "reduces"):
                continue
            cands.append(
                (1 if v_eff == "closes" else 0, float(alt_p), r_idx, c_idx, cur_val, cand_val, cp)
            )

    cands.sort(key=lambda t: (t[0], t[1]), reverse=True)
    applied: list[tuple[int, int, str, str]] = []
    used_cells: set[tuple[int, int]] = set()
    for _, alt_p, r_idx, c_idx, orig_val, cand_val, cp in cands:
        if (r_idx, c_idx) in used_cells:
            continue
        if not _check_row_eq_closure(rows, roles, row_rels, r_idx, c_idx, cand_val):
            continue
        v_eff = _vertical_sum_residual_effect(
            rows, v_blocks, diff4_excl_cols, c_idx, r_idx, cand_val
        )
        if v_eff not in ("closes", "reduces"):
            continue
        if _breaks_closed_sum(rows, roles, c_idx, r_idx, cand_val):
            continue
        if _breaks_closed_row_eq(rows, roles, row_rels, r_idx, c_idx, cand_val):
            continue
        rows[r_idx][c_idx] = cand_val
        verified_by[(r_idx, c_idx)] = "runner_up_double_sum"
        cell_conf[(r_idx, c_idx)] = round(min(0.97, max(0.86, 0.85 + 0.30 * alt_p)), 4)
        disagreements.append(
            {
                "row": r_idx,
                "col": c_idx,
                "vlm": orig_val,
                "cell": cp.text,
                "chosen": cand_val,
                "how": "runner_up_double_sum",
                "cell_conf": cp.confidence,
                "runner_up_prob": round(alt_p, 4),
            }
        )
        used_cells.add((r_idx, c_idx))
        applied.append((r_idx, c_idx, orig_val, cand_val))
    return applied


def _vlm_generate_no_cache(
    vlm: Any,
    img: Image.Image,
    prompt: str,
    *,
    max_new_tokens: int,
    max_pixels: int,
) -> str:
    """Invoke vlm.generate with cache_prompt=False when the implementation accepts it."""
    gen = vlm.generate
    supports_cache_prompt = False
    try:
        params = inspect.signature(gen).parameters
        supports_cache_prompt = (
            "cache_prompt" in params
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        )
    except (TypeError, ValueError):
        supports_cache_prompt = False
    if supports_cache_prompt:
        return gen(
            img,
            prompt,
            max_new_tokens=max_new_tokens,
            max_pixels=max_pixels,
            cache_prompt=False,
        )
    return gen(img, prompt, max_new_tokens=max_new_tokens, max_pixels=max_pixels)


def _broken_sum_columns(
    rows: list[list[str]],
    roles: list[str | None],
    *,
    row_rels: list[_RowRelation] | None = None,
) -> set[int]:
    """Return column indices that contain at least one non-closing total/subtotal block."""
    n = len(rows)
    if n < 3:
        return set()
    n_cols = max((len(r) for r in rows), default=0)
    eff_roles = _effective_roles(rows, roles)
    blocks = _vertical_sum_blocks(eff_roles)
    if not blocks:
        return set()
    rels = row_rels if row_rels is not None else _discover_row_relations(rows, roles)
    excl_cols = _diff4_excluded_columns(rows, roles, rels)

    broken: set[int] = set()
    for c_idx in range(n_cols):
        if c_idx in excl_cols:
            continue
        dot_th = _col_uses_dot_thousands(rows, c_idx)
        tol = _col_sum_tolerance(rows, c_idx, dot_thousands=dot_th)
        for tot_row, start, end in blocks:
            if c_idx >= len(rows[tot_row]):
                continue
            tot_val = _parse_float(rows[tot_row][c_idx], dot_thousands=dot_th)
            if tot_val is None:
                continue
            s_cur = 0.0
            cnt = 0
            for r in range(start, end):
                if c_idx >= len(rows[r]):
                    continue
                v = _parse_float(rows[r][c_idx], dot_thousands=dot_th)
                if v is not None:
                    s_cur += v
                    cnt += 1
            if cnt >= 1 and abs(s_cur - tot_val) > tol:
                broken.add(c_idx)
                break
    return broken


@dataclass
class SuiteResult:
    columns: list[str]
    rows: list[list[str]]
    roles: list[str | None]
    head_texts: list[str] | None
    notes: str
    cell_boxes: dict[tuple[int, int], list[float]]
    cell_confidence: dict[tuple[int, int], float]
    verified_by: dict[tuple[int, int], str]
    cell_polys: dict[tuple[int, int], list[list[float]]] = field(default_factory=dict)
    disagreements: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    restore_meta: dict[str, Any] = field(default_factory=dict)
    boxes_reliable: bool = True

    def to_diga_reading(
        self, model_name: str = "diga-suite-v1", region_box: list[float] | None = None
    ) -> dict[str, Any]:
        parsed = {
            "columns": self.columns,
            "rows": self.rows,
            "roles": self.roles,
            "head_texts": self.head_texts,
            "notes": self.notes,
            "cell_boxes": self.cell_boxes,
            "cell_polys": self.cell_polys,
        }
        method = {
            "reader": "diga-suite",
            "family": "diga-multi-family",
            "model": model_name,
            "timings": self.timings,
            "n_disagreements": len(self.disagreements),
            "restored": bool(self.restore_meta.get("restored", False)),
            "boxes_reliable": bool(self.boxes_reliable),
        }
        out = gft_to_diga_reading(parsed, method, region_box=region_box)
        col_ids = [col["id"] for col in out["columns"]]
        out["confidence"] = {
            f"r{r + 1:03d}/{col_ids[c]}": conf
            for (r, c), conf in self.cell_confidence.items()
            if 0 <= c < len(col_ids)
        }
        out["verified_by"] = {
            f"r{r + 1:03d}/{col_ids[c]}": how
            for (r, c), how in self.verified_by.items()
            if 0 <= c < len(col_ids)
        }
        enriched_disagreements: list[dict[str, Any]] = []
        for d in self.disagreements:
            entry = dict(d)
            r_idx = entry.get("row")
            c_idx = entry.get("col")
            if isinstance(r_idx, int):
                entry.setdefault("row_id", f"r{r_idx + 1:03d}")
            if isinstance(c_idx, int) and 0 <= c_idx < len(col_ids):
                entry.setdefault("col_id", col_ids[c_idx])
            enriched_disagreements.append(entry)
        out["disagreements"] = enriched_disagreements
        return out


def _resolve_suite_device(device: str | None) -> str:
    from .diga_bridge import resolve_device

    return resolve_device(device)


def _resolve_bundle_dir(ckpt: Path | str | None, subdir: str) -> Path:
    if ckpt is None:
        from . import models_dir

        return models_dir() / subdir
    p = Path(ckpt)
    return p if p.is_dir() else p.parent


def _onnx_cell_variant_ready(cell_dir: Path, variant: str) -> str | None:
    if importlib.util.find_spec("onnxruntime") is None:
        return None
    if not (cell_dir / "meta.json").is_file():
        return None
    has_fp32 = (cell_dir / "encoder.onnx").is_file() and (cell_dir / "decoder_step.onnx").is_file()
    has_int8 = (cell_dir / "encoder_int8.onnx").is_file() and (cell_dir / "decoder_step_int8.onnx").is_file()
    if variant == "int8" and has_int8:
        return "int8"
    if has_fp32:
        return "fp32"
    if has_int8:
        return "int8"
    return None


def _onnx_restore_variant_ready(restore_dir: Path, variant: str) -> str | None:
    if importlib.util.find_spec("onnxruntime") is None:
        return None
    has_fp32 = (restore_dir / "model.onnx").is_file()
    has_int8 = (restore_dir / "model_int8.onnx").is_file()
    if variant == "int8" and has_int8:
        return "int8"
    if has_fp32:
        return "fp32"
    if has_int8:
        return "int8"
    return None


def _load_cell_recognizer(cell_ckpt: Path | str | None, device: str) -> Any:
    cell_dir = _resolve_bundle_dir(cell_ckpt, "diga_cell")
    variant_req = os.environ.get("DIGA_ONNX_VARIANT", "fp32").strip().lower() or "fp32"
    onnx_var = _onnx_cell_variant_ready(cell_dir, variant_req)
    if device == "cpu" and onnx_var is not None:
        from .onnx_runners import OnnxCellRecognizer

        return OnnxCellRecognizer(cell_dir, variant=onnx_var)
    try:
        from .cell_ocr import DigaCellRecognizer
    except ModuleNotFoundError:
        if onnx_var is not None:
            from .onnx_runners import OnnxCellRecognizer

            return OnnxCellRecognizer(cell_dir, variant=onnx_var)
        return None
    return DigaCellRecognizer(checkpoint=cell_ckpt, device=device)


def _load_restorer(restore_ckpt: Path | str | None, device: str) -> Any:
    restore_dir = _resolve_bundle_dir(restore_ckpt, "diga_restore")
    variant_req = os.environ.get("DIGA_ONNX_VARIANT", "fp32").strip().lower() or "fp32"
    onnx_var = _onnx_restore_variant_ready(restore_dir, variant_req)
    if device == "cpu" and onnx_var is not None:
        from .onnx_runners import OnnxRestorer

        return OnnxRestorer(restore_dir, variant=onnx_var)
    try:
        from .restore import DigaRestorer
    except ModuleNotFoundError:
        if onnx_var is not None:
            from .onnx_runners import OnnxRestorer

            return OnnxRestorer(restore_dir, variant=onnx_var)
        return None
    return DigaRestorer(checkpoint=restore_ckpt, device=device)


class DigaSuite:
    """Closed-loop multi-model extraction pipeline: Restore -> VLM -> Cell -> Arbitrate."""

    def __init__(
        self,
        *,
        restore_ckpt: Path | str | None = None,
        cell_ckpt: Path | str | None = None,
        vlm_adapter: Path | str | None = None,
        vlm_base: str = DEFAULT_BASE_MODEL,
        load_vlm_4bit: bool = False,
        enable_restore: bool = True,
        enable_cell: bool = True,
        enable_arbitration: bool = True,
        enable_box_refine: bool = True,
        max_arbitrate_cells: int = 24,
        device: str | None = None,
        torch_lock: Any | None = None,
    ):
        self.enable_restore = enable_restore
        self.enable_cell = enable_cell
        self.enable_arbitration = enable_arbitration
        self.enable_box_refine = enable_box_refine
        self.max_arbitrate_cells = max_arbitrate_cells
        self._restore_ckpt = restore_ckpt
        resolved_device = _resolve_suite_device(device)
        self._device = resolved_device
        self.torch_lock = torch_lock

        # Lazily instantiated only when force_restore=True or q.needs_restore actually fires
        self.restorer: Any = None

        self.cell_ocr: Any = None
        if enable_cell:
            try:
                self.cell_ocr = _load_cell_recognizer(cell_ckpt, resolved_device)
            except FileNotFoundError:
                self.cell_ocr = None

        self.vlm = DigaVLM(
            adapter_dir=vlm_adapter,
            base_model=vlm_base,
            load_in_4bit=load_vlm_4bit,
            device=resolved_device,
        )

    def _torch_ctx(self):
        lock = getattr(self, "torch_lock", None)
        return lock if lock is not None else nullcontext()

    def _vlm_ctx(self):
        if getattr(self.vlm, "server_client", None) is None:
            return self._torch_ctx()
        return nullcontext()

    def _get_restorer(self) -> Any:
        if not self.enable_restore:
            return None
        if self.restorer is None:
            dev = self._device or _resolve_suite_device(None)
            self.restorer = _load_restorer(self._restore_ckpt, dev)
        return self.restorer

    def extract_table(
        self,
        img: Image.Image,
        *,
        hi_res_img: Image.Image | None = None,
        hint: str | None = None,
        force_restore: bool = False,
    ) -> SuiteResult:
        """Run full closed-loop faithful table extraction on a scan or phone photo."""
        timings: dict[str, float] = {}
        rgb = img.convert("RGB")
        orig_w, orig_h = rgb.size

        # --- Stage 1: Safe Geometric Rectification (Severe Skew Only) & Optional Neural Restore ---
        # DigaVLM was trained directly on tilted phone photos, and cubic resampling for mild
        # tilts (<5 deg) blurs 9-pt serif text and adds solid corner wedges. Only rectify when
        # skew is severe (>=5 deg) or when force_restore=True; refine_table_cell_boxes() tracks
        # mild tilts and page curl directly on the original un-resampled pixels.
        t0 = time.time()
        restore_meta: dict[str, Any] = {"restored": False}
        work_img = rgb
        q = None
        if self.enable_restore:
            if force_restore:
                with self._torch_ctx():
                    restorer = self._get_restorer()
                    if restorer is not None:
                        work_img, restore_meta = restorer.restore_image(rgb, force=True, rectify=True)
            else:
                q = assess_scan_quality(rgb)
                restore_meta = {"quality_before": q.__dict__, "restored": False, "rectify": {}}
                # Selective shadow/darkness gating: avoid firing NAFNet on well-lit blurry scans
                # where neural sharpening hallucinates serif strokes; only restore heavy cast shadows
                # or dark underexposed phone photos.
                if q.illum_std >= 0.16 or q.bg_median <= 0.45:
                    with self._torch_ctx():
                        restorer = self._get_restorer()
                        if restorer is not None:
                            work_img, restore_meta = restorer.restore_image(
                                rgb, force=True, rectify=(abs(q.skew_deg) >= 5.0)
                            )
                elif abs(q.skew_deg) >= 5.0:
                    work_img, rinfo = rectify_page(rgb, q)
                    restore_meta["rectify"] = {"applied": rinfo["applied"]}
                    if rinfo.get("H_inv") is not None:
                        restore_meta["H_inv"] = rinfo["H_inv"]
                    if rinfo.get("H_fwd") is not None:
                        restore_meta["H_fwd"] = rinfo["H_fwd"]
        timings["restore_s"] = round(time.time() - t0, 3)

        # High-res crop source: keep raw 350-DPI pixels unless force_restore or severely dark photo
        # (avoids tiled 350-DPI stroke hallucination and cuts 3-6s VRAM/GPU contention on shadowed pages).
        crop_source = work_img
        if hi_res_img is not None:
            hi_rgb = hi_res_img.convert("RGB")
            if not restore_meta.get("rectify", {}).get("applied"):
                need_hi_restore = force_restore or (q is not None and q.bg_median <= 0.45)
                if need_hi_restore and restore_meta.get("restored") and self.restorer is not None:
                    with self._torch_ctx():
                        crop_source, _ = self.restorer.restore_image(hi_rgb, force=True, rectify=False)
                else:
                    crop_source = hi_rgb

        # --- Stage 2: Grounded Faithful Table Extraction (DigaVLM) ---
        # Overlap read-only CPU ink/rule extraction on finalized crop_source during VLM wait.
        t1 = time.time()
        ink_pool: ThreadPoolExecutor | None = None
        ink_future = None
        if self.enable_box_refine or self.enable_arbitration:
            ink_pool = ThreadPoolExecutor(max_workers=1)
            ink_future = ink_pool.submit(_extract_ink_and_vrules, crop_source)
        try:
            with self._vlm_ctx():
                parsed = self.vlm.read_table(work_img, hint=hint)
        except Exception:
            if ink_pool is not None:
                ink_pool.shutdown(wait=True)
            raise
        timings["vlm_s"] = round(time.time() - t1, 3)

        columns: list[str] = parsed["columns"]
        rows: list[list[str]] = [list(r) for r in parsed["rows"]]
        roles: list[str | None] = list(parsed["roles"])
        raw_cell_boxes: dict[tuple[int, int], list[float]] = {
            k: [float(x) for x in v] for k, v in parsed["cell_boxes"].items()
        }
        # Build full cartesian slot boxes (including blank non-section slots) so DigaCell can still
        # detect digits in cells the VLM left blank, while output cell_boxes/cell_polys only keep
        # non-empty printed cells (no fake boxes on empty/section cells).
        slot_boxes: dict[tuple[int, int], list[float]] = dict(raw_cell_boxes)
        col_boxes = parsed.get("col_boxes") or []
        row_boxes = parsed.get("row_boxes") or []
        for r_i, yb in enumerate(row_boxes):
            if yb is None:
                continue
            for c_i, xb in enumerate(col_boxes):
                if xb is not None and (r_i, c_i) not in slot_boxes:
                    slot_boxes[(r_i, c_i)] = [float(xb[0]), float(yb[0]), float(xb[1]), float(yb[1])]

        ink_and_vrules: tuple[np.ndarray, np.ndarray] | None = None
        if ink_pool is not None:
            try:
                if ink_future is not None and rows and (
                    (self.enable_box_refine and slot_boxes) or self.enable_arbitration
                ):
                    ink_and_vrules = ink_future.result()
            finally:
                ink_pool.shutdown(wait=True)

        cell_x_bounds: dict[tuple[int, int], tuple[float, float]] = {}
        cell_polys: dict[tuple[int, int], list[list[float]]] = {}
        if self.enable_box_refine and slot_boxes and rows:
            if ink_and_vrules is None:
                ink_and_vrules = _extract_ink_and_vrules(crop_source)
            cell_boxes, cell_polys, slot_boxes = refine_table_cell_geometry(
                crop_source,
                rows,
                slot_boxes,
                roles=roles,
                ink_and_vrules=ink_and_vrules,
                return_slots=True,
                out_x_bounds=cell_x_bounds,
            )
        else:
            cell_boxes = dict(raw_cell_boxes)
            # Fallback column bounds from VLM col_boxes midpoints so crops stay inside their column
            for c_i, xb in enumerate(col_boxes):
                if xb is None:
                    continue
                lo_x = 0.5 * (float(col_boxes[c_i - 1][1]) + float(xb[0])) if c_i > 0 and col_boxes[c_i - 1] is not None else 0.0
                hi_x = 0.5 * (float(xb[1]) + float(col_boxes[c_i + 1][0])) if c_i + 1 < len(col_boxes) and col_boxes[c_i + 1] is not None else 1000.0
                for r_i in range(len(rows)):
                    cell_x_bounds[(r_i, c_i)] = (lo_x, hi_x)
        cell_conf: dict[tuple[int, int], float] = {}
        verified_by: dict[tuple[int, int], str] = {}
        disagreements: list[dict[str, Any]] = []

        # Pre-classify figure vs pure non-figure text columns so Stage 3 skips wide text-only
        # label columns (which never receive cell-OCR overrides and dominate autoregressive decode).
        fig_cols: list[int] = []
        skip_cell_cols: set[int] = set()
        for c_idx in range(len(columns)):
            n_fig_c = 0
            n_non_dash_c = 0
            for r_idx in range(len(rows)):
                if roles[r_idx] == "section" and c_idx > 0:
                    continue
                vlm_val = rows[r_idx][c_idx].strip() if c_idx < len(rows[r_idx]) else ""
                if vlm_val and vlm_val not in _DASH_SLOT_VALS:
                    n_non_dash_c += 1
                    if is_figure_cell(vlm_val):
                        n_fig_c += 1
            if n_fig_c > 0 and (n_fig_c / max(1, n_non_dash_c) >= 0.40):
                fig_cols.append(c_idx)
            elif n_non_dash_c >= 2 and (n_fig_c / max(1, n_non_dash_c) < 0.15):
                skip_cell_cols.add(c_idx)
        if not fig_cols:
            skip_cell_cols.clear()

        # --- Stage 3: Independent 2nd-Family Batch Verification (DigaCell) ---
        t2 = time.time()
        cell_preds: dict[tuple[int, int], CellPrediction] = {}
        if self.cell_ocr is not None and slot_boxes and rows:
            coords: list[tuple[int, int]] = []
            crops: list[Image.Image] = []
            for r_idx in range(len(rows)):
                for c_idx in range(len(columns)):
                    if c_idx in skip_cell_cols:
                        continue
                    box = cell_boxes.get((r_idx, c_idx)) or slot_boxes.get((r_idx, c_idx))
                    if box is None:
                        continue
                    # Skip full-width section headings with empty body cells
                    if roles[r_idx] == "section" and c_idx > 0 and not rows[r_idx][c_idx]:
                        continue
                    coords.append((r_idx, c_idx))
                    crops.append(
                        _crop_cell_from_poly(
                            crop_source,
                            box,
                            cell_polys.get((r_idx, c_idx)),
                            x_bounds_pm=cell_x_bounds.get((r_idx, c_idx)),
                        )
                    )

            if crops:
                with self._torch_ctx():
                    preds = self.cell_ocr.predict_batch(crops, batch_size=128)
                for coord, pred in zip(coords, preds):
                    cell_preds[coord] = pred
        timings["cell_ocr_s"] = round(time.time() - t2, 3)

        # --- Stage 4: Cross-Family Reconciliation, Sum Check & 400-DPI Arbitration ---
        t3 = time.time()

        # Measure per-column cross-family agreement and compute overall reliability on figure
        # columns so long col-0 text labels never trip a global kill switch.
        col_stats: dict[int, tuple[int, int]] = {}
        col_reliable: dict[int, bool] = {}
        for c_idx in range(len(columns)):
            c_checked = 0
            c_agree = 0
            for r_idx in range(len(rows)):
                vlm_val = rows[r_idx][c_idx].strip() if c_idx < len(rows[r_idx]) else ""
                cp = cell_preds.get((r_idx, c_idx))
                if cp is not None and (vlm_val or cp.text):
                    c_checked += 1
                    if (
                        norm_figure_canonical(vlm_val) == norm_figure_canonical(cp.text)
                        or _same_figure_digits_only(vlm_val, cp.text)
                    ):
                        c_agree += 1
            col_stats[c_idx] = (c_checked, c_agree)
            col_reliable[c_idx] = (c_checked < 4) or (c_agree / max(1, c_checked) >= 0.30)

        if fig_cols:
            fig_checked = sum(col_stats[c][0] for c in fig_cols)
            fig_agree = sum(col_stats[c][1] for c in fig_cols)
            boxes_reliable = (fig_checked < 6) or (fig_agree / max(1, fig_checked) >= 0.30)
        else:
            all_checked = sum(v[0] for v in col_stats.values())
            all_agree = sum(v[1] for v in col_stats.values())
            boxes_reliable = (all_checked < 8) or (all_agree / max(1, all_checked) >= 0.30)

        # Auto-discover horizontal row equations and net-difference exclusions once for Stage 4
        row_rels = _discover_row_relations(rows, roles)
        eff_roles_s4 = _effective_roles(rows, roles)
        v_blocks = _vertical_sum_blocks(eff_roles_s4)
        diff4_excl_cols = _diff4_excluded_columns(rows, roles, row_rels)

        # First pass: exact agreements + Rule 1 (vertical sum closure) + Rule 1h (horizontal row-eq closure)
        disputed_raw: list[tuple[int, int, str, CellPrediction]] = []
        for r_idx in range(len(rows)):
            for c_idx in range(len(columns)):
                vlm_val = rows[r_idx][c_idx].strip()
                cp = cell_preds.get((r_idx, c_idx))
                if cp is None:
                    verified_by[(r_idx, c_idx)] = "vlm_only"
                    cell_conf[(r_idx, c_idx)] = 0.85
                    continue

                v_norm = norm_figure_canonical(vlm_val)
                c_norm = norm_figure_canonical(cp.text)
                if v_norm == c_norm or _same_figure_digits_only(vlm_val, cp.text):
                    verified_by[(r_idx, c_idx)] = "both_families_agree"
                    # Combined independent-family confidence!
                    cell_conf[(r_idx, c_idx)] = round(1.0 - (1.0 - cp.confidence) * 0.15, 4)
                else:
                    col_ok_r1 = (
                        col_reliable.get(c_idx, boxes_reliable)
                        and bool(cp.text)
                        and is_figure_cell(cp.text)
                        and cp.confidence >= 0.70
                    )
                    # Rule 1: Vertical column sum closes uniquely with DigaCell's non-empty figure reading!
                    if (
                        col_ok_r1
                        and c_idx not in diff4_excl_cols
                        and _check_sum_closure(rows, roles, c_idx, r_idx, cp.text)
                        and not _breaks_closed_row_eq(rows, roles, row_rels, r_idx, c_idx, cp.text)
                    ):
                        rows[r_idx][c_idx] = cp.text
                        verified_by[(r_idx, c_idx)] = "sum_and_cell"
                        cell_conf[(r_idx, c_idx)] = round(min(0.995, cp.confidence + 0.08), 4)
                        disagreements.append(
                            {
                                "row": r_idx,
                                "col": c_idx,
                                "vlm": vlm_val,
                                "cell": cp.text,
                                "chosen": cp.text,
                                "how": "sum_and_cell",
                                "cell_conf": cp.confidence,
                            }
                        )
                    # Rule 1h: Horizontal row equation closes uniquely with DigaCell's non-empty figure reading!
                    elif (
                        col_ok_r1
                        and _check_row_eq_closure(rows, roles, row_rels, r_idx, c_idx, cp.text)
                        and not (
                            c_idx not in diff4_excl_cols
                            and _breaks_closed_sum(rows, roles, c_idx, r_idx, cp.text)
                        )
                    ):
                        rows[r_idx][c_idx] = cp.text
                        verified_by[(r_idx, c_idx)] = "row_eq_and_cell"
                        cell_conf[(r_idx, c_idx)] = round(min(0.995, cp.confidence + 0.08), 4)
                        disagreements.append(
                            {
                                "row": r_idx,
                                "col": c_idx,
                                "vlm": vlm_val,
                                "cell": cp.text,
                                "chosen": cp.text,
                                "how": "row_eq_and_cell",
                                "cell_conf": cp.confidence,
                            }
                        )
                    else:
                        disputed_raw.append((r_idx, c_idx, vlm_val, cp))

        # Prioritize remaining disagreements, boosting cells inside broken sums or broken row equations
        broken_sum_cols = _broken_sum_columns(rows, roles, row_rels=row_rels)
        to_arbitrate: list[tuple[float, int, int, str, CellPrediction]] = []
        for r_idx, c_idx, vlm_val, cp in disputed_raw:
            if not cp.text and vlm_val:
                prio = cp.confidence * 0.15
            else:
                prio = cp.confidence + (
                    0.30 if (is_figure_cell(vlm_val) and is_figure_cell(cp.text)) else 0.0
                )
                prio += 0.25 if cp.has_key_prob > 0.4 else 0.0
            if c_idx in broken_sum_cols:
                prio += 0.40
            if _row_breaks_any_rel(rows, eff_roles_s4, row_rels, r_idx, c_idx):
                prio += 0.40
            to_arbitrate.append((prio, r_idx, c_idx, vlm_val, cp))

        # Run selective high-res zoom arbitration on top disputed cells (concurrently on llama-server -np 4!)
        to_arbitrate.sort(key=lambda x: x[0], reverse=True)
        arb_jobs: list[tuple[int, Image.Image, str, str]] = []
        for idx, (_, r_idx, c_idx, vlm_val, cp) in enumerate(to_arbitrate):
            breaks_sum = (c_idx not in diff4_excl_cols) and _breaks_closed_sum(
                rows, roles, c_idx, r_idx, cp.text
            )
            breaks_row = _breaks_closed_row_eq(rows, roles, row_rels, r_idx, c_idx, cp.text)
            breaks_any = breaks_sum or breaks_row
            can_override = (
                _should_accept_zoom_override(rows, r_idx, c_idx, vlm_val, cp.text, cp.confidence)
                and not breaks_any
            )
            wants_key = bool(
                vlm_val
                and cp.has_key_prob > 0.4
                and not has_footnote_key(vlm_val)
                and (vlm_val not in _DASH_SLOT_VALS or has_footnote_key(cp.text))
            )
            # Prune dash/blank cells with no confident figure signal from broken-sum/row zooms
            has_fig_signal = is_figure_cell(vlm_val) or (
                is_figure_cell(cp.text) and cp.confidence >= 0.55
            )
            in_broken_sum = c_idx in broken_sum_cols and not breaks_any and has_fig_signal
            in_broken_row = (
                _row_breaks_any_rel(rows, eff_roles_s4, row_rels, r_idx, c_idx)
                and not breaks_any
                and has_fig_signal
            )
            col_ok = col_reliable.get(c_idx, boxes_reliable) or (wants_key and boxes_reliable)
            if (
                self.enable_arbitration
                and col_ok
                and len(arb_jobs) < self.max_arbitrate_cells
                and (can_override or wants_key or in_broken_sum or in_broken_row)
            ):
                box = cell_boxes.get((r_idx, c_idx)) or slot_boxes.get((r_idx, c_idx))
                if box is not None:
                    zoom_crop = _crop_cell_from_poly(
                        crop_source,
                        box,
                        cell_polys.get((r_idx, c_idx)),
                        pad_x_frac=0.22,
                        pad_y_frac=0.45,
                        max_pad_x_pm=10.0,
                        max_pad_y_pm=8.0,
                        x_bounds_pm=cell_x_bounds.get((r_idx, c_idx)),
                    )
                    arb_jobs.append((idx, zoom_crop, vlm_val, cp.text))

        arb_results: dict[int, str] = {}
        if arb_jobs:
            if self.vlm.server_client is not None and len(arb_jobs) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(arb_jobs))) as pool:
                    outs = list(
                        pool.map(
                            lambda j: self.vlm.arbitrate_cell(j[1], candidates=[j[2], j[3]]),
                            arb_jobs,
                        )
                    )
                for j, out_s in zip(arb_jobs, outs):
                    arb_results[j[0]] = out_s
            else:
                with self._vlm_ctx():
                    for j in arb_jobs:
                        arb_results[j[0]] = self.vlm.arbitrate_cell(j[1], candidates=[j[2], j[3]])

        for idx, (_, r_idx, c_idx, vlm_val, cp) in enumerate(to_arbitrate):
            chosen = vlm_val
            how = "disputed_kept_vlm"
            conf = round(max(0.45, 0.78 * (1.0 - 0.4 * cp.confidence)), 4)

            if idx in arb_results:
                arb = arb_results[idx]
                can_override = _should_accept_zoom_override(rows, r_idx, c_idx, vlm_val, cp.text, cp.confidence)
                a_norm = norm_figure_canonical(arb)
                v_norm = norm_figure_canonical(vlm_val)
                c_norm = norm_figure_canonical(cp.text)
                arb_cand = arb or cp.text
                arb_breaks_sum = (c_idx not in diff4_excl_cols) and _breaks_closed_sum(
                    rows, roles, c_idx, r_idx, arb_cand
                )
                arb_breaks_row = _breaks_closed_row_eq(rows, roles, row_rels, r_idx, c_idx, arb_cand)

                if can_override and a_norm == c_norm and not arb_breaks_sum and not arb_breaks_row:
                    # Rule 2: Independent ConvNeXt-2D AND 400-DPI zoomed VLM agree -> OVERRIDE!
                    chosen = arb_cand
                    how = "zoom_confirmed_cell"
                    conf = round(min(0.99, 0.55 + 0.44 * cp.confidence), 4)
                elif (
                    arb
                    and is_figure_cell(arb)
                    and a_norm != v_norm
                    and c_idx not in diff4_excl_cols
                    and _check_sum_closure(rows, roles, c_idx, r_idx, arb)
                    and not _breaks_closed_row_eq(rows, roles, row_rels, r_idx, c_idx, arb)
                ):
                    # Rule 2b: 400-DPI zoomed VLM closes a broken column sum!
                    chosen = arb
                    how = "sum_and_zoom"
                    conf = 0.96
                elif (
                    arb
                    and is_figure_cell(arb)
                    and a_norm != v_norm
                    and _check_row_eq_closure(rows, roles, row_rels, r_idx, c_idx, arb)
                    and not (
                        c_idx not in diff4_excl_cols
                        and _breaks_closed_sum(rows, roles, c_idx, r_idx, arb)
                    )
                ):
                    # Rule 2h: 400-DPI zoomed VLM closes a broken horizontal row equation!
                    chosen = arb
                    how = "row_eq_and_zoom"
                    conf = 0.96
                elif a_norm == v_norm:
                    chosen = vlm_val
                    how = "zoom_confirmed_vlm"
                    conf = round(max(0.80, 1.0 - 0.35 * cp.confidence), 4)
                elif (
                    arb
                    and has_footnote_key(arb)
                    and not has_footnote_key(vlm_val)
                    and vlm_val
                    and _same_stripped_body(arb, vlm_val)
                ):
                    # Rule 3: 400-DPI zoom recovered a raised footnote key on the EXACT same body!
                    chosen = arb
                    how = "zoom_confirmed_key"
                    conf = 0.88

            rows[r_idx][c_idx] = chosen
            verified_by[(r_idx, c_idx)] = how
            cell_conf[(r_idx, c_idx)] = conf
            disagreements.append(
                {
                    "row": r_idx,
                    "col": c_idx,
                    "vlm": vlm_val,
                    "cell": cp.text,
                    "chosen": chosen,
                    "how": how,
                    "cell_conf": cp.confidence,
                }
            )

        # Pass 3: Faithful visual runner-up double-sum closure on remaining broken row+col intersections
        if self.enable_arbitration and row_rels and v_blocks and cell_preds:
            _apply_runner_up_double_sum(
                rows,
                roles,
                cell_preds,
                col_reliable,
                boxes_reliable,
                row_rels,
                v_blocks,
                diff4_excl_cols,
                verified_by,
                cell_conf,
                disagreements,
            )
        timings["arbitrate_s"] = round(time.time() - t3, 3)

        # --- Stage 5: Margin Footnote-Key Recovery (Left Figure Margin + Right Label Margin) ---
        # Recovers printed footnote keys (e.g. '4) 4.358', '5) 93', '6) 584', 'Canada a)', 'b)',
        # 'Totaux §)') that full-page SFT models omit when keys sit across wide gaps or leader dots.
        # Uses figure-column boxes_reliable (independent of col-0 text DigaCellNet agreement).
        t4 = time.time()
        if self.enable_arbitration and boxes_reliable and cell_boxes and rows:
            col_x_map = {
                c_i: (float(xb[0]), float(xb[1]))
                for c_i, xb in enumerate(col_boxes)
                if xb is not None
            }
            if ink_and_vrules is None:
                ink_and_vrules = _extract_ink_and_vrules(crop_source)
            fig_kc, lbl_kc = detect_margin_footnote_candidates(
                crop_source, rows, roles, cell_boxes, col_x_map, ink_and_vrules=ink_and_vrules
            )
            eff_roles_s5 = _effective_roles(rows, roles)
            tot_lbl_prompt = (
                "Read this zoomed total row label carefully, preserving exact footnote symbols such as §), *, †, 1), 2). "
                "Omit leader dots. Return ONLY the exact printed label."
            )
            s5_jobs: list[tuple[str, Any, Image.Image, str, int, int]] = []
            for cand in fig_kc[:12]:
                s5_jobs.append(("fig", cand, cand["crop"], _MARGIN_KEY_PROMPT, 16, 65_536))
            for cand in lbl_kc[:10]:
                s5_jobs.append(("lbl", cand, cand["crop"], _MARGIN_KEY_PROMPT, 16, 65_536))
            for r_i, role in enumerate(eff_roles_s5):
                if role not in ("total", "subtotal") or not rows[r_i]:
                    continue
                lv = rows[r_i][0].strip()
                if not lv or not re.search(r"\b[\d§$]\)$", lv):
                    continue
                b0 = cell_boxes.get((r_i, 0))
                if b0 is None:
                    continue
                zc = _crop_cell_from_image(
                    crop_source,
                    b0,
                    pad_x_frac=0.20,
                    pad_y_frac=0.40,
                    max_pad_x_pm=10.0,
                    max_pad_y_pm=8.0,
                    x_bounds_pm=cell_x_bounds.get((r_i, 0)),
                )
                s5_jobs.append(("tot", (r_i, lv), zc, tot_lbl_prompt, 24, 131_072))

            s5_raws: list[str] = []
            if s5_jobs:
                if self.vlm.server_client is not None and len(s5_jobs) > 1:
                    with ThreadPoolExecutor(max_workers=min(4, len(s5_jobs))) as pool:
                        s5_raws = list(
                            pool.map(
                                lambda j: _vlm_generate_no_cache(
                                    self.vlm, j[2], j[3], max_new_tokens=j[4], max_pixels=j[5]
                                ),
                                s5_jobs,
                            )
                        )
                else:
                    with self._vlm_ctx():
                        s5_raws = [
                            _vlm_generate_no_cache(
                                self.vlm, j[2], j[3], max_new_tokens=j[4], max_pixels=j[5]
                            )
                            for j in s5_jobs
                        ]

            for (kind, payload, _, _, _, _), raw_k in zip(s5_jobs, s5_raws):
                ktxt = (raw_k.splitlines() or [""])[0].strip()
                if kind == "fig":
                    cand = payload
                    r_i, c_i = cand["row"], cand["col"]
                    if _FIG_MARGIN_KEY_RE.match(ktxt):
                        old_v = rows[r_i][c_i].strip()
                        rows[r_i][c_i] = f"{ktxt} {old_v}"
                        verified_by[(r_i, c_i)] = "margin_key_vlm"
                        cell_conf[(r_i, c_i)] = 0.90
                        kb = cand["key_box_pm"]
                        if (r_i, c_i) in cell_boxes:
                            cb = cell_boxes[(r_i, c_i)]
                            nb = [min(cb[0], kb[0]), min(cb[1], kb[1]), max(cb[2], kb[2]), max(cb[3], kb[3])]
                            cell_boxes[(r_i, c_i)] = nb
                            if (r_i, c_i) in cell_polys and kb[0] < cb[0]:
                                p_old = cell_polys[(r_i, c_i)]
                                cell_polys[(r_i, c_i)] = [
                                    [min(pt[0], kb[0]) if idx in (0, len(p_old) - 1) else pt[0], pt[1]]
                                    for idx, pt in enumerate(p_old)
                                ]
                elif kind == "lbl":
                    cand = payload
                    r_i = cand["row"]
                    if _LBL_MARGIN_KEY_RE.match(ktxt):
                        old_v = rows[r_i][0].strip()
                        rows[r_i][0] = f"{old_v} {ktxt}".strip() if old_v else ktxt
                        verified_by[(r_i, 0)] = "margin_key_vlm"
                        cell_conf[(r_i, 0)] = 0.90
                        kb = cand["key_box_pm"]
                        if (r_i, 0) in cell_boxes:
                            cb = cell_boxes[(r_i, 0)]
                            nb = [min(cb[0], kb[0]), min(cb[1], kb[1]), max(cb[2], kb[2]), max(cb[3], kb[3])]
                            cell_boxes[(r_i, 0)] = nb
                            if (r_i, 0) in cell_polys and kb[2] > cb[2]:
                                p_old = cell_polys[(r_i, 0)]
                                mid = len(p_old) // 2
                                cell_polys[(r_i, 0)] = [
                                    [max(pt[0], kb[2]) if idx in (mid - 1, mid) else pt[0], pt[1]]
                                    for idx, pt in enumerate(p_old)
                                ]
                        else:
                            cell_boxes[(r_i, 0)] = list(kb)
                            cell_polys[(r_i, 0)] = [[kb[0], kb[1]], [kb[2], kb[1]], [kb[2], kb[3]], [kb[0], kb[3]]]
                elif kind == "tot":
                    r_i, lv = payload
                    if ktxt and "§" in ktxt and lv.split()[0].lower() == ktxt.split()[0].lower():
                        rows[r_i][0] = ktxt
                        verified_by[(r_i, 0)] = "margin_key_vlm"
        timings["footnote_key_s"] = round(time.time() - t4, 3)

        # Ensure output cell_boxes & cell_polys match final non-empty cells exactly
        # (adding tight geometry for any blank cell rescued in Stage 4, dropping empty cells)
        need_refit = any(
            rows[r][c].strip() and (r, c) not in cell_boxes
            for r in range(len(rows))
            for c in range(len(columns))
            if (r, c) in slot_boxes
        )
        if need_refit and self.enable_box_refine and slot_boxes:
            cell_boxes, cell_polys = refine_table_cell_geometry(
                crop_source, rows, slot_boxes, roles=roles, ink_and_vrules=ink_and_vrules
            )
        else:
            cell_boxes = {
                (r, c): b
                for (r, c), b in cell_boxes.items()
                if r < len(rows) and c < len(rows[r]) and rows[r][c].strip()
            }
            cell_polys = {k: p for k, p in cell_polys.items() if k in cell_boxes}

        timings["total_s"] = round(time.time() - t0, 3)

        # Map bounding boxes & polygons back to original image coordinates if rectification warped geometry
        H_inv = restore_meta.get("H_inv")
        if H_inv is not None:
            mapped_boxes = {
                k: map_box_permille(b, H_inv, orig_w, orig_h) for k, b in cell_boxes.items()
            }
            mapped_polys = {
                k: map_poly_permille(p, H_inv, orig_w, orig_h) for k, p in cell_polys.items()
            }
        else:
            mapped_boxes = cell_boxes
            mapped_polys = cell_polys

        return SuiteResult(
            columns=columns,
            rows=rows,
            roles=roles,
            head_texts=parsed.get("head_texts"),
            notes=parsed.get("notes", ""),
            cell_boxes=mapped_boxes,
            cell_polys=mapped_polys,
            cell_confidence=cell_conf,
            verified_by=verified_by,
            disagreements=disagreements,
            timings=timings,
            restore_meta={k: v for k, v in restore_meta.items() if k not in ("H_inv", "H_fwd")},
            boxes_reliable=boxes_reliable,
        )
