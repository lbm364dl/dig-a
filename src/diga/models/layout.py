"""DigaLayoutNet: Fast unified historical document region and text-line detector.

Detects semantic layout regions (table, heading, running_head, footnote,
paragraph, figure) with instance-separating shrunk cores alongside DBNet-style
text-line polygons in a single ConvNeXt-Tiny + FPN pass.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Sequence

import cv2
import numpy as np
from PIL import Image
try:
    import timm
except ModuleNotFoundError:
    timm = None  # type: ignore[assignment]
try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ModuleNotFoundError:
    torch = None  # type: ignore[assignment]
    nn = None  # type: ignore[assignment]
    F = None  # type: ignore[assignment]

_NN_MODULE: type[Any] = nn.Module if nn is not None else object


def _maybe_inference_mode(fn: Any) -> Any:
    return torch.inference_mode()(fn) if torch is not None else fn

from . import models_dir

LAYOUT_CLASSES: tuple[str, ...] = (
    "table",
    "heading",
    "running_head",
    "footnote",
    "paragraph",
    "figure",
)
NUM_LAYOUT_CLASSES: int = len(LAYOUT_CLASSES)
CLASS_TO_IDX: dict[str, int] = {name: i for i, name in enumerate(LAYOUT_CLASSES)}
DEFAULT_BACKBONE: str = "convnext_tiny.fb_in22k_ft_in1k"

_CLASS_MIN_AREA_PM2: dict[str, float] = {
    "table": 8000.0,
    "figure": 5000.0,
    "paragraph": 150.0,
    "footnote": 250.0,
    "heading": 150.0,
    "running_head": 100.0,
}
_CLASS_MIN_CORE_PM2: dict[str, float] = {
    "table": 1200.0,
    "figure": 800.0,
}
_CLASS_MIN_DIM_PM: dict[str, tuple[float, float]] = {
    "table": (80.0, 25.0),
    "figure": (40.0, 40.0),
}
_CLASS_SCORE_THRESH: dict[str, float] = {
    "table": 0.65,
    "figure": 0.65,
    "footnote": 0.60,
    "heading": 0.55,
    "running_head": 0.55,
    "paragraph": 0.55,
}


@dataclass
class LayoutRegion:
    """Detected page region in [0, 1000] permille coordinates."""

    label: str
    score: float
    box: list[float]
    poly: list[list[float]]


@dataclass
class TextLinePoly:
    """Detected printed text-line polygon in [0, 1000] permille coordinates."""

    score: float
    box: list[float]
    poly: list[list[float]]


@dataclass
class LayoutResult:
    """Unified layout and text-line detection output for one page image."""

    regions: list[LayoutRegion]
    lines: list[TextLinePoly]
    sec: float
    img_size: tuple[int, int]


# ---------------------------------------------------------------------------
# Geometry & Polygon Utilities (Pure NumPy + OpenCV)
# ---------------------------------------------------------------------------


def box_iou(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute axis-aligned IoU between two [x0, y0, x1, y1] boxes."""
    ix0 = max(float(a[0]), float(b[0]))
    iy0 = max(float(a[1]), float(b[1]))
    ix1 = min(float(a[2]), float(b[2]))
    iy1 = min(float(a[3]), float(b[3]))
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
    area_b = max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
    denom = area_a + area_b - inter
    return float(inter / denom) if denom > 1e-6 else 0.0


def offset_polygon(pts: np.ndarray, dist: float, miter_limit: float = 0.35) -> np.ndarray:
    """Offset a simple 2D polygon outward (dist > 0) or inward (dist < 0) along edge normals.

    Operates in image coordinates (x right, y down) with miter limiting to avoid
    spikes on sharp corners.
    """
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < 3 or abs(dist) < 1e-9:
        return arr.copy()

    x, y = arr[:, 0], arr[:, 1]
    area2 = float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
    if abs(area2) < 1e-6:
        return arr.copy()
    # Ensure clockwise orientation in screen coords (x right, y down) so outward normal is (dy, -dx)
    if area2 < 0.0:
        arr = arr[::-1].copy()

    edges = np.roll(arr, -1, axis=0) - arr
    lens = np.linalg.norm(edges, axis=1)
    keep = lens > 1e-6
    arr = arr[keep]
    if len(arr) < 3:
        return arr.copy()

    edges = np.roll(arr, -1, axis=0) - arr
    lens = np.linalg.norm(edges, axis=1, keepdims=True)
    normals = np.stack([edges[:, 1], -edges[:, 0]], axis=1) / np.maximum(lens, 1e-6)
    n_prev = np.roll(normals, 1, axis=0)
    bisector = n_prev + normals
    denom = np.sum(bisector * normals, axis=1, keepdims=True)
    denom = np.maximum(denom, miter_limit)
    return arr + bisector * (dist / denom)


def shrink_region_polygon(
    poly: Sequence[Sequence[float]],
    shrink_ratio: float = 0.30,
    min_span_pm: float = 6.0,
) -> np.ndarray:
    """Shrink a region polygon vertically and horizontally toward its center.

    A 30% shrink keeps each instance core centered at 0.70x width and 0.70x height
    (15% inset from each edge), leaving a clean moat between adjacent tables.
    """
    pts = np.asarray(poly, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 3:
        return pts
    x0, x1 = float(pts[:, 0].min()), float(pts[:, 0].max())
    y0, y1 = float(pts[:, 1].min()), float(pts[:, 1].max())
    w = max(1e-3, x1 - x0)
    h = max(1e-3, y1 - y0)
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)

    target_scale = max(0.25, 1.0 - shrink_ratio)
    sx = max(target_scale, min(1.0, min_span_pm / w))
    sy = max(target_scale, min(1.0, min_span_pm / h))
    out = pts.copy()
    out[:, 0] = cx + (pts[:, 0] - cx) * sx
    out[:, 1] = cy + (pts[:, 1] - cy) * sy
    return out


def shrink_line_polygon_px(
    pts_px: np.ndarray,
    shrink_frac: float = 0.25,
    min_thickness_px: float = 1.0,
) -> tuple[np.ndarray, float]:
    """Shrink a text-line polygon in feature-map pixel coords along its edge normals.

    Uses the exact perimeter-area quadratic thickness
    ``H = (P/2 - sqrt(max(0, (P/2)^2 - 4A))) / 2``, which equals the true local
    ribbon height for straight, tilted, and curved lines alike. Capped so thin
    lines stay at least ``min_thickness_px`` thick on the stride-2 grid.
    """
    arr = np.asarray(pts_px, dtype=np.float64)
    if arr.ndim != 2 or len(arr) < 3:
        return arr, 0.0
    x, y = arr[:, 0], arr[:, 1]
    area = 0.5 * abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)))
    edges = np.roll(arr, -1, axis=0) - arr
    peri = float(np.sum(np.linalg.norm(edges, axis=1)))
    if area < 1e-3 or peri < 1e-3:
        return arr, 0.0
    half_p = 0.5 * peri
    disc = max(0.0, half_p * half_p - 4.0 * area)
    h_loc = 0.5 * (half_p - float(np.sqrt(disc)))
    w_loc = max(h_loc, 0.5 * (half_p + float(np.sqrt(disc))))
    if h_loc <= min_thickness_px:
        return arr, 0.0
    max_d = max(0.0, 0.5 * (h_loc - min_thickness_px))
    d = min(shrink_frac * h_loc, 0.25 * w_loc, max_d)
    if d <= 1e-4:
        return arr, 0.0
    shrunk = offset_polygon(arr, -d)
    # Guard against degenerate self-inverted polygons on tiny fragments
    sx, sy = shrunk[:, 0], shrunk[:, 1]
    s_area = 0.5 * abs(float(np.sum(sx * np.roll(sy, -1) - np.roll(sx, -1) * sy)))
    if s_area < 0.25:
        return arr, 0.0
    return shrunk, float(d)


def rasterize_polygon_exact(
    canvas: np.ndarray,
    pts_px: np.ndarray,
    value: int = 1,
    supersample: int = 4,
    cov_thresh: float = 0.5,
) -> None:
    """Rasterize a subpixel polygon onto a 2D uint8 canvas via supersampled coverage."""
    arr = np.asarray(pts_px, dtype=np.float64)
    if arr.ndim != 2 or len(arr) < 3:
        return
    h, w = canvas.shape[:2]
    if supersample <= 1:
        cv2.fillPoly(
            canvas, [np.round(arr * 16.0).astype(np.int32)], int(value), shift=4
        )
        return
    # Local bounding-box supersampling keeps rasterization fast (<0.1ms per polygon)
    pad = 2
    x0 = max(0, int(np.floor(arr[:, 0].min())) - pad)
    y0 = max(0, int(np.floor(arr[:, 1].min())) - pad)
    x1 = min(w, int(np.ceil(arr[:, 0].max())) + pad + 1)
    y1 = min(h, int(np.ceil(arr[:, 1].max())) + pad + 1)
    cw, ch = x1 - x0, y1 - y0
    if cw <= 0 or ch <= 0:
        return
    s = int(supersample)
    local = (arr - np.array([x0, y0], dtype=np.float64)) * s + (0.5 * s)
    hr = np.zeros((ch * s, cw * s), dtype=np.uint8)
    cv2.fillPoly(
        hr, [np.round((local - 0.5) * 16.0).astype(np.int32)], 255, shift=4
    )
    ds = cv2.resize(hr, (cw, ch), interpolation=cv2.INTER_AREA)
    thresh_u8 = int(round(255.0 * float(cov_thresh)))
    mask = ds >= thresh_u8
    if not mask.any():
        # Single centroid pixel fallback keeps subpixel fragments represented without bloating edges
        cx = int(np.clip(round(float(arr[:, 0].mean())), 0, w - 1))
        cy = int(np.clip(round(float(arr[:, 1].mean())), 0, h - 1))
        canvas[cy, cx] = value
        return
    roi = canvas[y0:y1, x0:x1]
    roi[mask] = value


# ---------------------------------------------------------------------------
# DigaLayoutNet Architecture (ConvNeXt-Tiny + Lightweight FPN + Dual Heads)
# ---------------------------------------------------------------------------


class _ConvBNSiLU(_NN_MODULE):
    def __init__(
        self,
        in_ch: int,
        out_ch: int,
        kernel_size: int | tuple[int, int] = 3,
        padding: int | tuple[int, int] | None = None,
        groups: int = 1,
    ):
        super().__init__()
        if padding is None:
            if isinstance(kernel_size, tuple):
                padding = (kernel_size[0] // 2, kernel_size[1] // 2)
            else:
                padding = kernel_size // 2
        self.conv = nn.Conv2d(
            in_ch, out_ch, kernel_size, padding=padding, groups=groups, bias=False
        )
        self.bn = nn.BatchNorm2d(out_ch)
        self.act = nn.SiLU(inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.act(self.bn(self.conv(x)))


class _LightweightFPN(_NN_MODULE):
    """Multi-scale Feature Pyramid Network fusing strides (4, 8, 16, 32) to stride 4."""

    def __init__(self, in_channels: Sequence[int], dim: int = 128):
        super().__init__()
        if len(in_channels) != 4:
            raise ValueError(f"Expected 4 backbone feature levels, got {len(in_channels)}")
        if dim % 4 != 0:
            raise ValueError(f"FPN dim must be divisible by 4, got {dim}")
        self.dim = dim
        sub_dim = dim // 4

        self.laterals = nn.ModuleList(
            [_ConvBNSiLU(ch, dim, kernel_size=1, padding=0) for ch in in_channels]
        )
        self.smooth = nn.ModuleList(
            [_ConvBNSiLU(dim, sub_dim, kernel_size=3, padding=1) for _ in range(4)]
        )
        self.fuse = _ConvBNSiLU(dim, dim, kernel_size=3, padding=1)

    def forward(self, feats: Sequence[torch.Tensor]) -> torch.Tensor:
        c2, c3, c4, c5 = feats
        p5 = self.laterals[3](c5)
        p4 = self.laterals[2](c4) + F.interpolate(
            p5, size=c4.shape[-2:], mode="bilinear", align_corners=False
        )
        p3 = self.laterals[1](c3) + F.interpolate(
            p4, size=c3.shape[-2:], mode="bilinear", align_corners=False
        )
        p2 = self.laterals[0](c2) + F.interpolate(
            p3, size=c2.shape[-2:], mode="bilinear", align_corners=False
        )

        target_hw = p2.shape[-2:]
        s2 = self.smooth[0](p2)
        s3 = F.interpolate(
            self.smooth[1](p3), size=target_hw, mode="bilinear", align_corners=False
        )
        s4 = F.interpolate(
            self.smooth[2](p4), size=target_hw, mode="bilinear", align_corners=False
        )
        s5 = F.interpolate(
            self.smooth[3](p5), size=target_hw, mode="bilinear", align_corners=False
        )
        return self.fuse(torch.cat([s2, s3, s4, s5], dim=1))


class _RegionHead(_NN_MODULE):
    """Predicts semantic region logits and shrunk instance-core logits at stride 4."""

    def __init__(self, dim: int, num_classes: int):
        super().__init__()
        self.tower = nn.Sequential(
            _ConvBNSiLU(dim, dim, kernel_size=3),
            _ConvBNSiLU(dim, dim, kernel_size=3),
        )
        self.sem_out = nn.Conv2d(dim, num_classes, kernel_size=1)
        self.core_out = nn.Conv2d(dim, num_classes, kernel_size=1)
        nn.init.constant_(self.sem_out.bias, -2.0)
        nn.init.constant_(self.core_out.bias, -2.0)

    def forward(self, feat: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = self.tower(feat)
        return self.sem_out(h), self.core_out(h)


class _TextLineDBHead(_NN_MODULE):
    """DBNet-style stride-2 text-line probability, threshold, and binarization head."""

    def __init__(self, dim: int, db_k: float = 50.0):
        super().__init__()
        self.db_k = float(db_k)
        mid = max(32, dim // 2)
        self.up_proj = _ConvBNSiLU(dim, mid, kernel_size=1, padding=0)
        # Wide horizontal (1x5) followed by (3x3) captures tilted text-line runs at stride 2
        self.tower = nn.Sequential(
            _ConvBNSiLU(mid, mid, kernel_size=(1, 5), padding=(0, 2)),
            _ConvBNSiLU(mid, mid, kernel_size=3, padding=1),
        )
        self.prob_out = nn.Conv2d(mid, 1, kernel_size=1)
        self.thresh_out = nn.Conv2d(mid, 1, kernel_size=1)
        nn.init.constant_(self.prob_out.bias, -2.0)
        nn.init.constant_(self.thresh_out.bias, 0.0)

    def forward(
        self, feat: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        up = F.interpolate(feat, scale_factor=2, mode="bilinear", align_corners=False)
        h = self.tower(self.up_proj(up))
        prob_logits = self.prob_out(h)
        thresh_logits = self.thresh_out(h)
        # Compute differentiable binarization in float32 for numerical stability under BF16
        prob = torch.sigmoid(prob_logits.float())
        thresh = torch.sigmoid(thresh_logits.float())
        db_map = torch.sigmoid(self.db_k * (prob - thresh))
        return prob_logits, thresh, db_map


class DigaLayoutNet(_NN_MODULE):
    """Unified historical document layout region + text-line polygon network.

    Takes ``(B, 3, H, W)`` float RGB tensors in ``[0, 1]`` (or already ImageNet
    normalized when ``normalized=True``) and returns stride-4 region predictions
    and stride-2 text-line predictions:
    - ``region_sem_logits``: ``(B, 6, H/4, W/4)`` full region logits
    - ``region_core_logits``: ``(B, 6, H/4, W/4)`` shrunk instance-core logits
    - ``line_prob_logits``: ``(B, 1, H/2, W/2)`` shrunk text-line probability logits
    - ``line_thresh``: ``(B, 1, H/2, W/2)`` differentiable threshold map in ``(0, 1)``
    - ``line_db``: ``(B, 1, H/2, W/2)`` differentiable binary map in ``(0, 1)``
    """

    def __init__(
        self,
        backbone_name: str = DEFAULT_BACKBONE,
        *,
        pretrained: bool = True,
        fpn_dim: int = 128,
        num_classes: int = NUM_LAYOUT_CLASSES,
        db_k: float = 50.0,
    ):
        if torch is None or timm is None:
            raise RuntimeError(
                "DigaLayoutNet requires PyTorch and timm (use OnnxLayoutDetector for CPU ONNX inference)"
            )
        super().__init__()
        self.backbone_name = backbone_name
        self.fpn_dim = int(fpn_dim)
        self.num_classes = int(num_classes)
        self.db_k = float(db_k)

        self.backbone = timm.create_model(
            backbone_name,
            pretrained=pretrained,
            features_only=True,
            out_indices=(0, 1, 2, 3),
        )
        in_channels = list(self.backbone.feature_info.channels())
        self.fpn = _LightweightFPN(in_channels, dim=self.fpn_dim)
        self.region_head = _RegionHead(self.fpn_dim, self.num_classes)
        self.line_head = _TextLineDBHead(self.fpn_dim, db_k=self.db_k)

        mean = torch.tensor([0.485, 0.456, 0.406], dtype=torch.float32).view(1, 3, 1, 1)
        std = torch.tensor([0.229, 0.224, 0.225], dtype=torch.float32).view(1, 3, 1, 1)
        self.register_buffer("img_mean", mean, persistent=False)
        self.register_buffer("img_std", std, persistent=False)

    def forward(
        self, x: torch.Tensor, *, normalized: bool = False
    ) -> dict[str, torch.Tensor]:
        if not normalized:
            x = (x - self.img_mean.to(dtype=x.dtype)) / self.img_std.to(dtype=x.dtype)
        feats = self.backbone(x)
        fused = self.fpn(feats)
        region_sem_logits, region_core_logits = self.region_head(fused)
        line_prob_logits, line_thresh, line_db = self.line_head(fused)
        return {
            "region_sem_logits": region_sem_logits,
            "region_core_logits": region_core_logits,
            "line_prob_logits": line_prob_logits,
            "line_thresh": line_thresh,
            "line_db": line_db,
        }


# ---------------------------------------------------------------------------
# Fast Pure-OpenCV/NumPy Post-Processing (<10ms per page)
# ---------------------------------------------------------------------------


def _nms_regions(regions: list[LayoutRegion], iou_thresh: float = 0.55) -> list[LayoutRegion]:
    """Class-wise greedy IoU non-maximum suppression."""
    if len(regions) <= 1:
        return regions
    kept: list[LayoutRegion] = []
    by_class: dict[str, list[LayoutRegion]] = {}
    for reg in regions:
        by_class.setdefault(reg.label, []).append(reg)
    for cls_regs in by_class.values():
        cls_regs.sort(key=lambda r: r.score, reverse=True)
        cls_kept: list[LayoutRegion] = []
        for cand in cls_regs:
            if all(box_iou(cand.box, prev.box) < iou_thresh for prev in cls_kept):
                cls_kept.append(cand)
        kept.extend(cls_kept)
    return kept


def _partition_component_by_cores(
    u_crop: np.ndarray,
    c_crop: np.ndarray,
    c_stats: np.ndarray,
    seeds: list[int],
    ux: int,
    uy: int,
    max_exact_seeds: int = 24,
) -> list[tuple[np.ndarray, int]]:
    """Assign pixels of a connected semantic component to distinct core seeds.

    Uses scale-aware anisotropic distance from each shrunk core so unequal-sized
    adjacent tables split at their true gap rather than stealing area from each
    other. Falls back to OpenCV Voronoi distanceTransformWithLabels when a noisy
    component has more than ``max_exact_seeds`` seeds.
    """
    uh, uw = u_crop.shape
    if len(seeds) > max_exact_seeds:
        seed_mask = np.isin(c_crop, seeds)
        inv = (~seed_mask).astype(np.uint8)
        _, vor = cv2.distanceTransformWithLabels(
            inv, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_CCOMP
        )
        # Map Voronoi labels back to core seed ids
        out: list[tuple[np.ndarray, int]] = []
        for sid in seeds:
            vlbls = vor[c_crop == sid]
            if vlbls.size == 0:
                continue
            vl = int(vlbls[0])
            mask = u_crop & (vor == vl)
            if mask.any():
                out.append((mask, sid))
        return out

    yy, xx = np.mgrid[0:uh, 0:uw].astype(np.float32)
    best_d = np.full((uh, uw), 1e9, dtype=np.float32)
    assign = np.full((uh, uw), -1, dtype=np.int32)

    for idx, sid in enumerate(seeds):
        sx, sy, sw, sh, _ = c_stats[sid]
        lx0 = float(sx - ux)
        ly0 = float(sy - uy)
        lx1 = float(lx0 + sw - 1)
        ly1 = float(ly0 + sh - 1)
        # A 30%-shrunk core has width 0.70*W, so expected outward expansion is (0.15/0.70)*w
        dx_exp = max(1.0, float(sw) * (0.15 / 0.70))
        dy_exp = max(1.0, float(sh) * (0.15 / 0.70))
        seed_m = c_crop == sid
        dx = np.maximum(0.0, np.maximum(lx0 - xx, xx - lx1)) / dx_exp
        dy = np.maximum(0.0, np.maximum(ly0 - yy, yy - ly1)) / dy_exp
        dt = cv2.distanceTransform(
            (~seed_m).astype(np.uint8), cv2.DIST_L2, 3
        ) / max(1.0, 0.5 * (dx_exp + dy_exp))
        dist = 0.5 * np.hypot(dx, dy) + 0.5 * dt
        dist[seed_m] = -1.0
        better = u_crop & (dist < best_d)
        best_d[better] = dist[better]
        assign[better] = idx

    return [(assign == idx, sid) for idx, sid in enumerate(seeds)]


def decode_regions(
    sem_probs: np.ndarray,
    core_probs: np.ndarray,
    *,
    classes: Sequence[str] = LAYOUT_CLASSES,
    core_thresh: float = 0.45,
    sem_thresh: float = 0.40,
    nms_iou: float = 0.55,
    min_area_pm2: float | None = None,
) -> list[LayoutRegion]:
    """Decode per-class semantic and shrunk-core probability maps into LayoutRegions.

    Parameters
    ----------
    sem_probs:
        Float array ``(C, H, W)`` in ``[0, 1]`` for full region masks.
    core_probs:
        Float array ``(C, H, W)`` in ``[0, 1]`` for shrunk instance-core masks.
    """
    c_num, h, w = sem_probs.shape
    scale_x = 1000.0 / float(w)
    scale_y = 1000.0 / float(h)
    regions: list[LayoutRegion] = []

    for ci in range(min(c_num, len(classes))):
        label = classes[ci]
        sem_c = sem_probs[ci]
        core_c = core_probs[ci]
        if float(sem_c.max()) < sem_thresh and float(core_c.max()) < core_thresh:
            continue

        sem_bin = (sem_c >= sem_thresh).astype(np.uint8)
        core_bin = (core_c >= core_thresh).astype(np.uint8)
        union_bin = sem_bin | core_bin
        if not union_bin.any():
            continue

        n_u, u_lbl, u_stats, _ = cv2.connectedComponentsWithStats(
            union_bin, connectivity=8
        )
        n_c, c_lbl, c_stats, _ = cv2.connectedComponentsWithStats(
            core_bin, connectivity=8
        )
        min_area = (
            float(min_area_pm2)
            if min_area_pm2 is not None
            else _CLASS_MIN_AREA_PM2.get(label, 100.0)
        )
        px_area_pm2 = scale_x * scale_y
        min_core_px = max(2, int(round(_CLASS_MIN_CORE_PM2.get(label, 0.0) / max(1e-6, px_area_pm2))))
        min_w_pm, min_h_pm = _CLASS_MIN_DIM_PM.get(label, (4.0, 3.0))
        score_min = _CLASS_SCORE_THRESH.get(label, sem_thresh)

        for ui in range(1, n_u):
            ux, uy, uw, uh, uarea = u_stats[ui]
            if uarea < 3:
                continue
            u_crop = u_lbl[uy : uy + uh, ux : ux + uw] == ui
            c_crop = c_lbl[uy : uy + uh, ux : ux + uw]
            sem_crop = sem_c[uy : uy + uh, ux : ux + uw]
            core_crop = core_c[uy : uy + uh, ux : ux + uw]

            seeds = [
                int(s)
                for s in np.unique(c_crop[u_crop])
                if s > 0 and c_stats[s, cv2.CC_STAT_AREA] >= min_core_px
            ]
            if not seeds:
                # Fallback for ultra-thin single-line headings/running heads with weak core
                sem_mean = float(sem_crop[u_crop].mean())
                if sem_mean < (sem_thresh + 0.08):
                    continue
                instances: list[tuple[np.ndarray, int | None]] = [(u_crop, None)]
            elif len(seeds) == 1:
                instances = [(u_crop, seeds[0])]
            else:
                instances = [
                    (m, sid)
                    for m, sid in _partition_component_by_cores(
                        u_crop, c_crop, c_stats, seeds, int(ux), int(uy)
                    )
                ]

            for inst_mask, sid in instances:
                if int(inst_mask.sum()) < 3:
                    continue
                cnts, _ = cv2.findContours(
                    inst_mask.astype(np.uint8),
                    cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE,
                )
                if not cnts:
                    continue
                cnt = max(cnts, key=cv2.contourArea)
                peri = cv2.arcLength(cnt, True)
                approx = cv2.approxPolyDP(cnt, max(0.5, 0.008 * peri), True)
                pts_src = approx if len(approx) >= 3 else cnt
                pts = pts_src.reshape(-1, 2).astype(np.float64)
                pts[:, 0] = np.clip((pts[:, 0] + float(ux) + 0.5) * scale_x, 0.0, 1000.0)
                pts[:, 1] = np.clip((pts[:, 1] + float(uy) + 0.5) * scale_y, 0.0, 1000.0)

                x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
                x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
                bw_pm, bh_pm = x1 - x0, y1 - y0
                if bw_pm < min_w_pm or bh_pm < min_h_pm or (bw_pm * bh_pm) < min_area:
                    continue

                sem_score = float(sem_crop[inst_mask].mean())
                if sid is not None:
                    seed_m = c_crop == sid
                    core_score = float(core_crop[seed_m].mean()) if seed_m.any() else sem_score
                    score = 0.5 * sem_score + 0.5 * core_score
                else:
                    score = sem_score
                if score < score_min:
                    continue

                poly = [[round(float(px), 1), round(float(py), 1)] for px, py in pts]
                box = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]
                regions.append(
                    LayoutRegion(
                        label=label,
                        score=round(float(np.clip(score, 0.0, 1.0)), 4),
                        box=box,
                        poly=poly,
                    )
                )

    regions = _nms_regions(regions, iou_thresh=nms_iou)
    regions.sort(key=lambda r: (round(r.box[1], 1), round(r.box[0], 1)))
    return regions


def decode_lines(
    line_probs: np.ndarray,
    *,
    line_thresh: float = 0.40,
    unclip_alpha: float = 0.40,
    min_score: float = 0.45,
    min_width_pm: float = 5.0,
    min_height_pm: float = 3.0,
) -> list[TextLinePoly]:
    """Decode a shrunk DBNet text-line probability map ``(H, W)`` into TextLinePolys.

    Uses exact per-component pixel area over length to recover true local line
    thickness cleanly on thin historical lines:
    - Straight or tilted lines decode via oriented ``minAreaRect`` expansion.
    - Curved lines (e.g. arched spine text) decode via simplified contour normal
      outward polygon offset.
    """
    if line_probs.ndim == 3:
        prob = line_probs[0]
    else:
        prob = line_probs
    h, w = prob.shape
    if float(prob.max()) < line_thresh:
        return []

    scale_x = 1000.0 / float(w)
    scale_y = 1000.0 / float(h)
    binary = (prob >= line_thresh).astype(np.uint8)
    n_cc, cc_labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)

    lines: list[TextLinePoly] = []
    for k in range(1, n_cc):
        x, y, bw, bh, pix_area = stats[k]
        if pix_area < 2:
            continue
        sub = cc_labels[y : y + bh, x : x + bw] == k
        score = float(prob[y : y + bh, x : x + bw][sub].mean())
        if score < min_score:
            continue

        cnts, _ = cv2.findContours(
            sub.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not cnts:
            continue
        cnt = max(cnts, key=cv2.contourArea)
        cnt_full = cnt + np.array([[[int(x), int(y)]]], dtype=np.int32)

        (cx, cy), (rw, rh), ang = cv2.minAreaRect(cnt_full)
        long_side = float(max(rw, rh)) + 1.0
        short_side = float(pix_area) / max(long_side, 1.0)
        d_exp = float(unclip_alpha) * short_side

        rect_area = max(1.0, (float(rw) + 1.0) * (float(rh) + 1.0))
        fill_ratio = float(pix_area) / rect_area
        peri = cv2.arcLength(cnt_full, True)

        if fill_ratio < 0.70 and long_side > 16.0 and peri > 0.0:
            # Curved text line (arched book gutter): simplified ribbon with outward offset
            half_p = 0.5 * float(peri)
            disc = max(0.0, half_p * half_p - 4.0 * float(pix_area))
            h_curved = max(1.0, 0.5 * (half_p - float(np.sqrt(disc))))
            d_curved = float(unclip_alpha) * h_curved
            eps = max(0.75, min(1.8, 0.005 * float(peri)))
            approx = cv2.approxPolyDP(cnt_full, eps, True)
            pts_px = approx.reshape(-1, 2).astype(np.float64)
            if len(pts_px) >= 3:
                expanded = offset_polygon(pts_px, d_curved + 0.35)
            else:
                expanded = cv2.boxPoints(
                    (
                        (cx, cy),
                        (
                            (long_side + 2.0 * d_exp) if rw >= rh else (short_side + 2.0 * d_exp),
                            (short_side + 2.0 * d_exp) if rw >= rh else (long_side + 2.0 * d_exp),
                        ),
                        ang,
                    )
                ).astype(np.float64)
        else:
            if rw >= rh:
                new_rw = long_side + 2.0 * d_exp
                new_rh = short_side + 2.0 * d_exp
            else:
                new_rw = short_side + 2.0 * d_exp
                new_rh = long_side + 2.0 * d_exp
            expanded = cv2.boxPoints(((cx, cy), (new_rw, new_rh), ang)).astype(np.float64)

        pts_pm = np.empty_like(expanded)
        pts_pm[:, 0] = np.clip((expanded[:, 0] + 0.5) * scale_x, 0.0, 1000.0)
        pts_pm[:, 1] = np.clip((expanded[:, 1] + 0.5) * scale_y, 0.0, 1000.0)

        x0, y0 = float(pts_pm[:, 0].min()), float(pts_pm[:, 1].min())
        x1, y1 = float(pts_pm[:, 0].max()), float(pts_pm[:, 1].max())
        if (x1 - x0) < min_width_pm or (y1 - y0) < min_height_pm:
            continue

        poly = [[round(float(px), 1), round(float(py), 1)] for px, py in pts_pm]
        box = [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]
        lines.append(
            TextLinePoly(
                score=round(float(np.clip(score, 0.0, 1.0)), 4),
                box=box,
                poly=poly,
            )
        )

    # Reading-order sort: group into horizontal bands by vertical center, then left-to-right
    lines.sort(key=lambda ln: (round(0.5 * (ln.box[1] + ln.box[3]) / 6.0), round(ln.box[0], 1)))
    return lines


# ---------------------------------------------------------------------------
# High-Level Inference Wrapper
# ---------------------------------------------------------------------------


def preprocess_layout_image(img: Image.Image, input_size: int = 1024) -> np.ndarray:
    """Resize a PIL page image to ``(input_size, input_size, 3)`` RGB uint8."""
    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    h, w = arr.shape[:2]
    if h == input_size and w == input_size:
        return arr
    interp = cv2.INTER_AREA if max(h, w) > input_size else cv2.INTER_LINEAR
    return cv2.resize(arr, (input_size, input_size), interpolation=interp)


class DigaLayoutDetector:
    """High-level batched inference wrapper for DigaLayoutNet."""

    def __init__(
        self,
        checkpoint: Path | str | None = None,
        device: str | None = None,
        *,
        input_size: int | None = None,
        core_thresh: float = 0.45,
        sem_thresh: float = 0.40,
        line_thresh: float = 0.40,
        unclip_alpha: float | None = None,
    ):
        if torch is None or timm is None:
            raise RuntimeError(
                "DigaLayoutDetector requires PyTorch and timm (use OnnxLayoutDetector for CPU ONNX inference)"
            )
        self.device = torch.device(
            device or ("cuda" if torch.cuda.is_available() else "cpu")
        )
        ckpt_path = (
            Path(checkpoint)
            if checkpoint is not None
            else (models_dir() / "diga_layout" / "best.pt")
        )
        if not ckpt_path.exists():
            raise FileNotFoundError(f"DigaLayout checkpoint not found at {ckpt_path}")
        self.checkpoint = ckpt_path

        state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
        cfg = state.get("config") or {}
        self.classes: tuple[str, ...] = tuple(cfg.get("classes") or LAYOUT_CLASSES)
        self.input_size: int = int(input_size or cfg.get("input_size", 1024))
        self.core_thresh = float(core_thresh)
        self.sem_thresh = float(sem_thresh)
        self.line_thresh = float(line_thresh)
        self.unclip_alpha = float(
            unclip_alpha
            if unclip_alpha is not None
            else cfg.get("line_unclip_alpha", 0.40)
        )

        self.model = DigaLayoutNet(
            backbone_name=str(cfg.get("backbone", DEFAULT_BACKBONE)),
            pretrained=False,
            fpn_dim=int(cfg.get("fpn_dim", 128)),
            num_classes=len(self.classes),
            db_k=float(cfg.get("db_k", 50.0)),
        )
        sd = state.get("model") or state.get("state_dict")
        if sd is None:
            raise KeyError(
                f"DigaLayout checkpoint {ckpt_path} missing 'model'/'state_dict' weights"
            )
        self.model.load_state_dict(sd, strict=True)
        self.model.to(self.device).eval()

    @classmethod
    def load(
        cls,
        checkpoint: Path | str | None = None,
        device: str | None = None,
        **kwargs: Any,
    ) -> DigaLayoutDetector:
        """Load a DigaLayoutDetector from a checkpoint file."""
        return cls(checkpoint=checkpoint, device=device, **kwargs)

    @_maybe_inference_mode
    def detect(
        self, img: Image.Image, input_size: int | None = None
    ) -> LayoutResult:
        """Detect regions and text-line polygons on a single page image."""
        return self.detect_batch([img], input_size=input_size, batch_size=1)[0]

    @_maybe_inference_mode
    def detect_batch(
        self,
        imgs: Sequence[Image.Image],
        input_size: int | None = None,
        batch_size: int = 8,
    ) -> list[LayoutResult]:
        """Detect regions and text-line polygons on a batch of page images."""
        if not imgs:
            return []
        size = int(input_size or self.input_size)
        use_amp = self.device.type == "cuda"
        results: list[LayoutResult] = []
        bs = max(1, int(batch_size))

        for start in range(0, len(imgs), bs):
            chunk = imgs[start : start + bs]
            t0 = time.perf_counter()
            sizes = [(im.width, im.height) for im in chunk]
            batch_u8 = np.stack(
                [preprocess_layout_image(im, input_size=size) for im in chunk], axis=0
            )
            x = (
                torch.from_numpy(batch_u8)
                .to(self.device, non_blocking=use_amp)
                .permute(0, 3, 1, 2)
                .float()
                .div_(255.0)
            )
            amp_ctx = (
                torch.amp.autocast("cuda", dtype=torch.bfloat16)
                if use_amp
                else nullcontext()
            )
            with amp_ctx:
                out = self.model(x)
            sem_np = torch.sigmoid(out["region_sem_logits"].float()).cpu().numpy()
            core_np = torch.sigmoid(out["region_core_logits"].float()).cpu().numpy()
            line_np = torch.sigmoid(out["line_prob_logits"].float()).cpu().numpy()
            nn_dt = time.perf_counter() - t0
            per_img_nn = nn_dt / float(len(chunk))

            for idx, img_sz in enumerate(sizes):
                tp0 = time.perf_counter()
                regs = decode_regions(
                    sem_np[idx],
                    core_np[idx],
                    classes=self.classes,
                    core_thresh=self.core_thresh,
                    sem_thresh=self.sem_thresh,
                )
                lns = decode_lines(
                    line_np[idx],
                    line_thresh=self.line_thresh,
                    unclip_alpha=self.unclip_alpha,
                )
                post_dt = time.perf_counter() - tp0
                results.append(
                    LayoutResult(
                        regions=regs,
                        lines=lns,
                        sec=round(per_img_nn + post_dt, 4),
                        img_size=img_sz,
                    )
                )
        return results
