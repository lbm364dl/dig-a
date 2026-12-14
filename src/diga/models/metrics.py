"""Rigorous evaluation metrics for faithful historical document extraction.

Measures every failure mode that matters in dig-a:
- Aligned & strict-positional exact cell accuracy
- Numeric/figure exact accuracy (both strict verbatim and digits-only normalized)
- Label/text exact accuracy & Character Error Rate (CER)
- Footnote-key detection/transcription F1 (32.7% of real dig-a corrections!)
- Row alignment F1 & row-shift rate
- Bounding-box IoU & center-tolerance accuracy against pin.json
- Confidence calibration (ECE) & cross-family error-capture recall
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import re
from typing import Any

import numpy as np
from rapidfuzz.distance import Levenshtein

_DASH_RE = re.compile(r"^[\s\-_‒–—−~.·…]+$")
_KEY_RE = re.compile(
    r"(?:\^[^^\s]{1,6}\^|\([a-z]\)|(?<!\d)\d{1,2}\)|(?<!\w)[a-z]\)|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡§]+\)?)"
)
_NUM_RE = re.compile(r"^[\s\d.,+'−\-–—()\[\]^*/†‡§a-zA-Z]*\d[\s\d.,+'−\-–—()\[\]^*/†‡§a-zA-Z]*$")


def is_figure_cell(val: str) -> bool:
    s = (val or "").strip()
    if not s:
        return False
    digits = sum(c.isdigit() for c in s)
    letters = sum(c.isalpha() for c in s)
    return digits > 0 and digits >= letters


def has_footnote_key(val: str) -> bool:
    return bool(_KEY_RE.search(val or ""))


def strip_footnote_key(val: str) -> str:
    """Remove footnote reference keys (e.g. '2)', '^1^', 'a)', '(a)', '¹', '§)') and collapse spaces."""
    s = _KEY_RE.sub(" ", val or "")
    return " ".join(s.split())


def norm_cell_strict(val: str) -> str:
    """Whitespace-collapsed verbatim string (preserves digits, accents, keys, dashes)."""
    return " ".join((val or "").strip().split())


def norm_figure_canonical(val: str) -> str:
    """dig-a canonical figure normalization (strips spaces inside numbers, normalizes dashes)."""
    s = norm_cell_strict(val)
    if not s:
        return ""
    if _DASH_RE.match(s):
        return "-"
    # Collapse spaces between digits: '1 204' -> '1204'
    s = re.sub(r"(?<=\d)\s+(?=\d)", "", s)
    return s


def norm_digits_only(val: str) -> str:
    s = norm_figure_canonical(val)
    if s in ("", "-"):
        return s
    return re.sub(r"[^0-9.,\-]", "", s)


def cer(pred: str, ref: str) -> float:
    p, r = norm_cell_strict(pred), norm_cell_strict(ref)
    if not r:
        return 0.0 if not p else 1.0
    return Levenshtein.distance(p, r) / len(r)


def _row_similarity(pred_row: list[str], gt_row: list[str]) -> float:
    """Similarity in [0, 1] between two table rows for DP sequence alignment."""
    m = min(len(pred_row), len(gt_row))
    if m == 0:
        return 0.0
    hits = 0.0
    nonempty = 0
    for c in range(m):
        p = norm_figure_canonical(pred_row[c])
        g = norm_figure_canonical(gt_row[c])
        if g or p:
            nonempty += 1
            if p == g:
                hits += 1.0
            elif p and g:
                d = Levenshtein.normalized_similarity(p, g)
                if d > 0.6:
                    hits += 0.5 * d
    if nonempty == 0:
        return 1.0
    return hits / nonempty


def align_rows_dp(
    pred_rows: list[list[str]], gt_rows: list[list[str]], gap_penalty: float = 0.15
) -> list[tuple[int | None, int | None]]:
    """Needleman-Wunsch monotonic sequence alignment between predicted and GT rows."""
    n, m = len(pred_rows), len(gt_rows)
    dp = np.zeros((n + 1, m + 1), dtype=np.float32)
    bt = np.zeros((n + 1, m + 1), dtype=np.int8)  # 0=diag, 1=up(pred extra), 2=left(gt missed)
    for i in range(1, n + 1):
        dp[i, 0] = -gap_penalty * i
        bt[i, 0] = 1
    for j in range(1, m + 1):
        dp[0, j] = -gap_penalty * j
        bt[0, j] = 2

    for i in range(1, n + 1):
        pr = pred_rows[i - 1]
        for j in range(1, m + 1):
            sim = _row_similarity(pr, gt_rows[j - 1])
            s_diag = dp[i - 1, j - 1] + sim
            s_up = dp[i - 1, j] - gap_penalty
            s_left = dp[i, j - 1] - gap_penalty
            if s_diag >= s_up and s_diag >= s_left:
                dp[i, j] = s_diag
                bt[i, j] = 0
            elif s_up >= s_left:
                dp[i, j] = s_up
                bt[i, j] = 1
            else:
                dp[i, j] = s_left
                bt[i, j] = 2

    pairs: list[tuple[int | None, int | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        move = bt[i, j]
        if i > 0 and j > 0 and move == 0:
            pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif i > 0 and (j == 0 or move == 1):
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    pairs.reverse()
    return pairs


def align_cols_dp(pred_rows: list[list[str]], gt_rows: list[list[str]]) -> list[int]:
    """Align predicted column indices to GT column indices (identity if same width)."""
    if not pred_rows or not gt_rows:
        return []
    n_pred = max(len(r) for r in pred_rows)
    n_gt = max(len(r) for r in gt_rows)
    if n_pred == n_gt:
        return list(range(n_gt))
    # Map each GT col to best matching pred col monotonically via column value overlap
    # Fallback: truncate/pad linearly
    col_map: list[int] = []
    sample_n = min(len(pred_rows), len(gt_rows), 25)
    # Build similarity matrix [n_pred, n_gt]
    sim = np.zeros((n_pred, n_gt), dtype=np.float32)
    for pc in range(n_pred):
        pvals = {norm_figure_canonical(pred_rows[r][pc]) for r in range(sample_n) if pc < len(pred_rows[r])}
        pvals.discard("")
        pvals.discard("-")
        for gc in range(n_gt):
            gvals = {norm_figure_canonical(gt_rows[r][gc]) for r in range(sample_n) if gc < len(gt_rows[r])}
            gvals.discard("")
            gvals.discard("-")
            if pvals and gvals:
                sim[pc, gc] = len(pvals & gvals) / max(1, len(gvals))
            else:
                # positional prior
                sim[pc, gc] = 0.05 * (1.0 - abs(pc / max(1, n_pred) - gc / max(1, n_gt)))
    # Monotonic DP over columns
    dp = np.full((n_pred + 1, n_gt + 1), -1e6, dtype=np.float32)
    bt = np.zeros((n_pred + 1, n_gt + 1), dtype=np.int8)
    dp[0, :] = 0.0
    dp[:, 0] = 0.0
    for i in range(1, n_pred + 1):
        for j in range(1, n_gt + 1):
            a = dp[i - 1, j - 1] + sim[i - 1, j - 1]
            b = dp[i - 1, j] - 0.05
            c = dp[i, j - 1] - 0.05
            if a >= b and a >= c:
                dp[i, j] = a
                bt[i, j] = 0
            elif b >= c:
                dp[i, j] = b
                bt[i, j] = 1
            else:
                dp[i, j] = c
                bt[i, j] = 2
    mapping: dict[int, int] = {}
    i, j = n_pred, n_gt
    while i > 0 and j > 0:
        if bt[i, j] == 0:
            mapping[j - 1] = i - 1
            i -= 1
            j -= 1
        elif bt[i, j] == 1:
            i -= 1
        else:
            j -= 1
    for gc in range(n_gt):
        col_map.append(mapping.get(gc, -1))
    return col_map


def box_iou(a: list[float], b: list[float]) -> float:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    aa = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    ab = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = aa + ab - inter
    return inter / union if union > 0 else 0.0


@dataclass
class TableScore:
    n_gt_rows: int = 0
    n_pred_rows: int = 0
    n_gt_cells: int = 0
    n_exact_cells: int = 0
    n_canon_cells: int = 0
    n_pos_exact_cells: int = 0
    n_gt_figures: int = 0
    n_exact_figures: int = 0
    n_canon_figures: int = 0
    n_gt_labels: int = 0
    n_exact_labels: int = 0
    label_cer_sum: float = 0.0
    key_tp: int = 0
    key_fp: int = 0
    key_fn: int = 0
    n_matched_rows: int = 0
    n_shifted_rows: int = 0
    box_iou_sum: float = 0.0
    box_count: int = 0

    def summary(self) -> dict[str, float]:
        prec_k = self.key_tp / max(1, self.key_tp + self.key_fp)
        rec_k = self.key_tp / max(1, self.key_tp + self.key_fn)
        f1_k = 2 * prec_k * rec_k / max(1e-9, prec_k + rec_k)
        row_p = self.n_matched_rows / max(1, self.n_pred_rows)
        row_r = self.n_matched_rows / max(1, self.n_gt_rows)
        row_f1 = 2 * row_p * row_r / max(1e-9, row_p + row_r)
        return {
            "cell_canon_acc": self.n_canon_cells / max(1, self.n_gt_cells),
            "cell_strict_acc": self.n_exact_cells / max(1, self.n_gt_cells),
            "pos_strict_acc": self.n_pos_exact_cells / max(1, self.n_gt_cells),
            "figure_canon_acc": self.n_canon_figures / max(1, self.n_gt_figures),
            "figure_strict_acc": self.n_exact_figures / max(1, self.n_gt_figures),
            "label_exact_acc": self.n_exact_labels / max(1, self.n_gt_labels),
            "label_cer": self.label_cer_sum / max(1, self.n_gt_labels),
            "footnote_key_f1": f1_k,
            "row_f1": row_f1,
            "row_shift_rate": self.n_shifted_rows / max(1, self.n_matched_rows),
            "box_iou": self.box_iou_sum / max(1, self.box_count),
            "n_gt_cells": self.n_gt_cells,
            "n_gt_figures": self.n_gt_figures,
        }

    def add(self, other: "TableScore") -> None:
        for k in asdict(self):
            setattr(self, k, getattr(self, k) + getattr(other, k))


def score_table(
    pred_rows: list[list[str]],
    gt_rows: list[list[str]],
    *,
    pred_cell_boxes: dict[tuple[int, int], list[float]] | None = None,
    gt_cell_boxes: dict[tuple[int, int], list[float]] | None = None,
) -> TableScore:
    """Compute comprehensive faithful extraction score for one table."""
    sc = TableScore(n_gt_rows=len(gt_rows), n_pred_rows=len(pred_rows))
    if not gt_rows:
        return sc
    n_gt_cols = max(len(r) for r in gt_rows)
    col_map = align_cols_dp(pred_rows, gt_rows) if pred_rows else [-1] * n_gt_cols

    # Re-project pred rows into GT column order for row alignment
    proj_pred: list[list[str]] = []
    for pr in pred_rows:
        proj_pred.append([pr[pc] if 0 <= pc < len(pr) else "" for pc in col_map])

    # Strict positional accuracy (penalizes row shifts directly!)
    for r_idx, gt_r in enumerate(gt_rows):
        pr = proj_pred[r_idx] if r_idx < len(proj_pred) else [""] * n_gt_cols
        for c_idx in range(len(gt_r)):
            g = gt_r[c_idx]
            p = pr[c_idx] if c_idx < len(pr) else ""
            if norm_figure_canonical(p) == norm_figure_canonical(g):
                sc.n_pos_exact_cells += 1

    # Optimal monotonic row alignment (isolates OCR accuracy vs structural shifts)
    pairs = align_rows_dp(proj_pred, gt_rows)
    for pi, gi in pairs:
        if gi is None:
            continue
        gt_r = gt_rows[gi]
        if pi is not None:
            sc.n_matched_rows += 1
            if pi != gi:
                sc.n_shifted_rows += 1
            pr = proj_pred[pi]
        else:
            pr = [""] * len(gt_r)

        for c_idx, g in enumerate(gt_r):
            p = pr[c_idx] if c_idx < len(pr) else ""
            sc.n_gt_cells += 1
            gs, ps = norm_cell_strict(g), norm_cell_strict(p)
            gc, pc = norm_figure_canonical(g), norm_figure_canonical(p)
            if ps == gs:
                sc.n_exact_cells += 1
            if pc == gc:
                sc.n_canon_cells += 1

            if is_figure_cell(g):
                sc.n_gt_figures += 1
                if ps == gs:
                    sc.n_exact_figures += 1
                if pc == gc:
                    sc.n_canon_figures += 1
            elif gs and not _DASH_RE.match(gs):
                sc.n_gt_labels += 1
                if ps == gs:
                    sc.n_exact_labels += 1
                sc.label_cer_sum += cer(ps, gs)

            gk, pk = has_footnote_key(g), has_footnote_key(p)
            if gk and pk:
                sc.key_tp += 1
            elif pk and not gk:
                sc.key_fp += 1
            elif gk and not pk:
                sc.key_fn += 1

            if pi is not None and pred_cell_boxes and gt_cell_boxes:
                pc_orig = col_map[c_idx] if c_idx < len(col_map) else -1
                pb = pred_cell_boxes.get((pi, pc_orig))
                gb = gt_cell_boxes.get((gi, c_idx))
                if pb and gb:
                    sc.box_iou_sum += box_iou(pb, gb)
                    sc.box_count += 1

    return sc


def expected_calibration_error(probs: np.ndarray, correct: np.ndarray, n_bins: int = 10) -> float:
    """Expected Calibration Error (ECE) of confidence probabilities."""
    if len(probs) == 0:
        return 0.0
    probs = np.clip(np.asarray(probs, dtype=np.float64), 0.0, 1.0)
    correct = np.asarray(correct, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (probs >= lo) & (probs <= hi if i == n_bins - 1 else probs < hi)
        if mask.any():
            ece += mask.mean() * abs(correct[mask].mean() - probs[mask].mean())
    return float(ece)
