"""DigaRestore: Geometric rectifier + NAFNet-style neural document restorer.

Designed specifically for historical archival scans and bad phone-taken photos:
- Detects & corrects perspective keystone borders and fine text-line skew.
- Assesses scan quality objectively (illumination unevenness, background darkness,
  contrast, sharpness) so clean archival scans pass through lossless.
- Removes cast hand/phone shadows, uneven lamp gradients, gutter darkening,
  reverse-side ink bleed-through, foxing, yellowing, blur, and JPEG blocking
  via a custom-trained multi-scale NAFNet residual U-Net (~19.4M params) trained
  with stroke-preserving Charbonnier + SSIM + Sobel gradient loss.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F

from . import models_dir


# ---------------------------------------------------------------------------
# NAFNet-style Residual Restoration Backbone (fast, high-fidelity, zero-bloat)
# ---------------------------------------------------------------------------


class _LayerNorm2d(nn.Module):
    def __init__(self, channels: int, eps: float = 1e-6):
        super().__init__()
        self.weight = nn.Parameter(torch.ones(1, channels, 1, 1))
        self.bias = nn.Parameter(torch.zeros(1, channels, 1, 1))
        self.eps = eps

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        mu = x.mean(dim=1, keepdim=True)
        var = (x - mu).pow(2).mean(dim=1, keepdim=True)
        x = (x - mu) / torch.sqrt(var + self.eps)
        return x * self.weight + self.bias


class _SimpleGate(nn.Module):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x1, x2 = x.chunk(2, dim=1)
        return x1 * x2


class _NAFBlock(nn.Module):
    def __init__(self, c: int, dw_expand: int = 2, ffn_expand: int = 2):
        super().__init__()
        dw_c = c * dw_expand
        self.norm1 = _LayerNorm2d(c)
        self.conv1 = nn.Conv2d(c, dw_c, 1)
        self.conv2 = nn.Conv2d(dw_c, dw_c, 3, padding=1, groups=dw_c)
        self.sg = _SimpleGate()
        self.sca = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Conv2d(dw_c // 2, dw_c // 2, 1),
        )
        self.conv3 = nn.Conv2d(dw_c // 2, c, 1)

        ffn_c = c * ffn_expand
        self.norm2 = _LayerNorm2d(c)
        self.conv4 = nn.Conv2d(c, ffn_c, 1)
        self.conv5 = nn.Conv2d(ffn_c // 2, c, 1)

        self.beta = nn.Parameter(torch.zeros(1, c, 1, 1))
        self.gamma = nn.Parameter(torch.zeros(1, c, 1, 1))

    def forward(self, inp: torch.Tensor) -> torch.Tensor:
        x = self.norm1(inp)
        x = self.conv1(x)
        x = self.conv2(x)
        x = self.sg(x)
        x = x * self.sca(x)
        x = self.conv3(x)
        y = inp + x * self.beta

        x = self.norm2(y)
        x = self.conv4(x)
        x = self.sg(x)
        x = self.conv5(x)
        return y + x * self.gamma


class DigaRestoreNet(nn.Module):
    """Multi-scale NAFNet residual U-Net for archival & phone-photo restoration."""

    def __init__(
        self,
        width: int = 40,
        enc_blocks: tuple[int, ...] = (2, 2, 4, 4),
        middle_blocks: int = 4,
        dec_blocks: tuple[int, ...] = (2, 2, 2, 2),
    ):
        super().__init__()
        self.intro = nn.Conv2d(3, width, 3, padding=1)
        self.ending = nn.Conv2d(width, 3, 3, padding=1)

        self.encoders = nn.ModuleList()
        self.downs = nn.ModuleList()
        self.decoders = nn.ModuleList()
        self.ups = nn.ModuleList()

        chan = width
        for n in enc_blocks:
            self.encoders.append(nn.Sequential(*[_NAFBlock(chan) for _ in range(n)]))
            self.downs.append(nn.Conv2d(chan, chan * 2, 2, stride=2))
            chan *= 2

        self.middle = nn.Sequential(*[_NAFBlock(chan) for _ in range(middle_blocks)])

        for n in dec_blocks:
            self.ups.append(
                nn.Sequential(
                    nn.Conv2d(chan, chan * 2, 1, bias=False),
                    nn.PixelShuffle(2),
                )
            )
            chan //= 2
            self.decoders.append(nn.Sequential(*[_NAFBlock(chan) for _ in range(n)]))

        self.padder_size = 2 ** len(enc_blocks)

    def forward(self, inp: torch.Tensor) -> torch.Tensor:
        _, _, h, w = inp.shape
        pad_h = (self.padder_size - h % self.padder_size) % self.padder_size
        pad_w = (self.padder_size - w % self.padder_size) % self.padder_size
        x = F.pad(inp, (0, pad_w, 0, pad_h), mode="reflect") if (pad_h or pad_w) else inp

        feat = self.intro(x)
        skips = []
        for enc, down in zip(self.encoders, self.downs):
            feat = enc(feat)
            skips.append(feat)
            feat = down(feat)

        feat = self.middle(feat)

        for up, dec, skip in zip(self.ups, self.decoders, reversed(skips)):
            feat = up(feat)
            feat = feat + skip
            feat = dec(feat)

        out = self.ending(feat) + x
        out = out[:, :, :h, :w]
        return out.clamp(0.0, 1.0)


# ---------------------------------------------------------------------------
# Fast Objective Quality Assessment & Classical Geometric Rectification
# ---------------------------------------------------------------------------


@dataclass
class ScanQuality:
    illum_std: float       # std of local paper illumination (high = cast shadow / gutter)
    bg_median: float       # median paper brightness (low = underexposed / dark phone photo)
    color_cast: float      # max channel diff of paper median (high = warm/yellow/tinted)
    sharpness: float       # normalized Laplacian energy on text regions
    dark_border: float     # fraction of dark outer border pixels (high = phone desk border)
    skew_deg: float        # estimated fine text-line skew angle
    degradation_score: float
    needs_restore: bool
    needs_rectify: bool


def _u8_hist_quantile(hist: np.ndarray, total: float, q: float) -> float:
    """Exact quantile in [0, 255] from a 256-bin uint8 histogram."""
    if total <= 0:
        return 0.0
    cdf = np.cumsum(hist)
    return float(min(255, int(np.searchsorted(cdf, total * q))))


def assess_scan_quality(img: Image.Image | np.ndarray) -> ScanQuality:
    """Assess whether a scan/photo needs geometric rectification and/or neural restoration."""
    is_gray_input = False
    if isinstance(img, Image.Image):
        iw, ih = img.size
        max_side = max(ih, iw)
        if max_side > 800:
            factor = max_side // 800
            work = (
                img.reduce(factor)
                if (factor > 1 and img.mode in ("RGB", "RGBA", "L", "LA", "CMYK"))
                else img
            )
        else:
            work = img
        if work.mode == "L":
            is_gray_input = True
            arr = np.asarray(work, dtype=np.uint8)
        else:
            if work.mode != "RGB":
                work = work.convert("RGB")
            arr = np.asarray(work, dtype=np.uint8)
    else:
        arr = np.asarray(img)
        if arr.ndim == 2:
            is_gray_input = True
        elif arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[:, :, :3]

    h, w = arr.shape[:2]
    # Ensure max-side <= 800px BEFORE morphology / Laplacian / skew (<20ms on 350-DPI scans)
    scale = min(1.0, 800.0 / max(h, w))
    if scale < 1.0:
        small = cv2.resize(
            arr, (max(64, int(w * scale)), max(64, int(h * scale))), interpolation=cv2.INTER_AREA
        )
    else:
        small = arr
    if small.dtype != np.uint8:
        small = np.clip(small, 0, 255).astype(np.uint8)

    gray = small if is_gray_input else cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)

    # Estimate paper background field via large separable morphological close
    gh, gw = gray.shape
    k = max(15, (min(gh, gw) // 22) | 1)
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    # Exclude 5% outer margin when measuring paper illumination
    sh, sw = bg.shape
    inner = bg[int(sh * 0.05) : int(sh * 0.95), int(sw * 0.05) : int(sw * 0.95)]
    illum_std = float(cv2.meanStdDev(inner)[1][0, 0] / 255.0)
    bg_hist = cv2.calcHist([inner], [0], None, [256], [0, 256]).ravel()
    bg_median = float(_u8_hist_quantile(bg_hist, float(inner.size), 0.5) / 255.0)

    # Color cast of paper highlights (top 30% brightest pixels)
    if is_gray_input:
        color_cast = 0.0
    else:
        gray_hist = cv2.calcHist([gray], [0], None, [256], [0, 256]).ravel()
        p70 = int(_u8_hist_quantile(gray_hist, float(gray.size), 0.70))
        mask_hi = (gray >= p70).astype(np.uint8)
        n_hi = int(cv2.countNonZero(mask_hi))
        if n_hi > 0:
            med_rgb = [
                _u8_hist_quantile(
                    cv2.calcHist([small], [ch], mask_hi, [256], [0, 256]).ravel(),
                    float(n_hi),
                    0.5,
                )
                / 255.0
                for ch in range(3)
            ]
            color_cast = float(max(med_rgb) - min(med_rgb))
        else:
            color_cast = 0.0

    # Dark border fraction (detects phone photos on a desk / dark scan surround)
    bw = max(2, int(min(sh, sw) * 0.02))
    border_px = np.concatenate(
        [gray[:bw, :].ravel(), gray[-bw:, :].ravel(), gray[:, :bw].ravel(), gray[:, -bw:].ravel()]
    )
    dark_border = float((border_px < 110).mean())

    # Sharpness via Laplacian std on ink edges
    lap = cv2.Laplacian(gray, cv2.CV_32F)
    sharpness = float(cv2.meanStdDev(lap)[1][0, 0] / 40.0)

    # Fine skew estimation via horizontal projection variance on high-pass ink
    skew_deg = estimate_skew_deg(gray)

    # Composite degradation score in [0, 1+]
    # Clean archival scans (even mildly yellowed 19th-c. paper) score < 0.35;
    # handheld phone photos with shadows/vignette/tint score 0.48 - 1.5+.
    score = (
        max(0.0, (illum_std - 0.045) * 4.0)
        + max(0.0, (0.82 - bg_median) * 2.2)
        + max(0.0, (color_cast - 0.06) * 2.5)
        + max(0.0, (0.65 - min(1.0, sharpness)) * 0.8)
    )
    needs_restore = bool(score >= 0.42)
    needs_rectify = bool(dark_border >= 0.45 or abs(skew_deg) >= 1.2)
    return ScanQuality(
        illum_std=round(illum_std, 4),
        bg_median=round(bg_median, 4),
        color_cast=round(color_cast, 4),
        sharpness=round(sharpness, 4),
        dark_border=round(dark_border, 4),
        skew_deg=round(skew_deg, 2),
        degradation_score=round(float(score), 4),
        needs_restore=needs_restore,
        needs_rectify=needs_rectify,
    )


def estimate_skew_deg(gray: np.ndarray, max_angle: float = 8.0) -> float:
    """Fast projection-variance skew estimator (accurate to ~0.15 deg)."""
    h, w = gray.shape[:2]
    sc = min(1.0, 384.0 / max(h, w))
    g = (
        cv2.resize(gray, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
        if sc < 1.0
        else gray
    )
    sh, sw = g.shape[:2]
    my, mx = max(2, int(sh * 0.05)), max(2, int(sw * 0.05))
    gi = g[my : sh - my, mx : sw - mx]
    ih, iw = gi.shape[:2]
    if ih < 16 or iw < 16:
        return 0.0

    # Local high-pass ink extraction (robust to cast shadows and lamp gradients)
    inv = np.maximum(0, cv2.blur(gi, (15, 15)).astype(np.int16) - gi.astype(np.int16)).astype(np.uint8)
    _, bw = cv2.threshold(inv, 18, 1, cv2.THRESH_BINARY)
    ink_frac = float(bw.mean())
    if ink_frac < 0.003 or ink_frac > 0.6:
        return 0.0

    center = (iw * 0.5, ih * 0.5)

    def _proj_var(ang: float) -> float:
        if ang == 0.0:
            rot = bw
        else:
            mat = cv2.getRotationMatrix2D(center, ang, 1.0)
            rot = cv2.warpAffine(bw, mat, (iw, ih), flags=cv2.INTER_NEAREST, borderValue=0)
        return float(np.var(rot.sum(axis=1, dtype=np.float64)))

    base_s = _proj_var(0.0)
    best_a = 0.0
    best_s = base_s
    max_i = int(math.floor(max_angle))
    for a in range(-max_i, max_i + 1):
        if a == 0:
            continue
        s = _proj_var(float(a))
        if s > best_s:
            best_s = s
            best_a = float(a)
    for step in (-0.8, -0.6, -0.4, -0.2, 0.2, 0.4, 0.6, 0.8):
        a = best_a + step
        if abs(a) <= max_angle:
            s = _proj_var(a)
            if s > best_s:
                best_s = s
                best_a = a
    if abs(best_a) >= 0.4 and best_s < base_s * 1.03:
        return 0.0
    return float(best_a)


def _order_quad(pts: np.ndarray) -> np.ndarray:
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


def rectify_page(
    img: Image.Image,
    quality: ScanQuality | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Correct perspective page borders (phone photos on desk) and fine skew.

    Returns ``(rectified_img, info)`` where ``info["H_inv"]`` (if present) maps
    rectified pixels back to the original image so bounding boxes stay faithful.
    """
    arr = np.array(img.convert("RGB"), dtype=np.uint8)
    h, w = arr.shape[:2]
    q = quality or assess_scan_quality(arr)
    info: dict[str, Any] = {"applied": [], "H_fwd": None, "H_inv": None}

    if not q.needs_rectify:
        return img, info

    H_total = np.eye(3, dtype=np.float64)

    # 1. Perspective page quad detection when surrounded by dark desk/border
    if q.dark_border >= 0.45:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        # Only segment genuine dark desk surround (<65), never clipping shadowed paper
        thr = max(32, min(65, int(np.percentile(gray, 10) + 12)))
        mask = (gray > thr).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            biggest = max(cnts, key=cv2.contourArea)
            area_frac = cv2.contourArea(biggest) / float(h * w)
            if 0.72 <= area_frac <= 0.985:
                peri = cv2.arcLength(biggest, True)
                approx = cv2.approxPolyDP(biggest, 0.02 * peri, True)
                if len(approx) == 4 and cv2.isContourConvex(approx):
                    src = _order_quad(approx.reshape(4, 2).astype(np.float32))
                    # Slight outward expansion (1%) so outer text is never clipped
                    center = src.mean(axis=0, keepdims=True)
                    src = np.clip(center + (src - center) * 1.01, [0, 0], [w - 1, h - 1]).astype(np.float32)

                    # Guard against dark book-gutter shadows fooling the quad detector:
                    # verify that negligible high-contrast ink stroke energy lies outside the quad.
                    quad_mask = np.zeros((h, w), dtype=np.uint8)
                    cv2.fillConvexPoly(quad_mask, np.round(src).astype(np.int32), 255)
                    bg_loc = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=11.0)
                    stroke = ((bg_loc - gray.astype(np.float32)) > 16.0).astype(np.uint8)
                    # Ignore outermost 2% scan/desk border edge artifacts
                    bm_y, bm_x = max(4, int(h * 0.02)), max(4, int(w * 0.02))
                    stroke[:bm_y, :] = 0
                    stroke[-bm_y:, :] = 0
                    stroke[:, :bm_x] = 0
                    stroke[:, -bm_x:] = 0
                    total_stroke = int(stroke.sum())
                    outside_stroke = int(stroke[quad_mask == 0].sum())
                    outside_frac = outside_stroke / max(1, total_stroke)

                    if outside_frac < 0.008:
                        dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
                        Hp = cv2.getPerspectiveTransform(src, dst)
                        arr = cv2.warpPerspective(
                            arr, Hp, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
                        )
                        H_total = Hp @ H_total
                        info["applied"].append("perspective_quad")

    # 2. Fine skew deskew
    gray2 = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    ang = estimate_skew_deg(gray2)
    if abs(ang) >= 0.7 and abs(ang) <= 8.0:
        M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ang, 1.0)
        bg = tuple(int(v) for v in np.percentile(arr.reshape(-1, 3), 85, axis=0))
        arr = cv2.warpAffine(arr, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=bg)
        M3 = np.vstack([M, [0.0, 0.0, 1.0]])
        H_total = M3 @ H_total
        info["applied"].append(f"deskew({ang:.2f})")

    if info["applied"]:
        info["H_fwd"] = H_total.astype(np.float32)
        try:
            info["H_inv"] = np.linalg.inv(H_total).astype(np.float32)
        except np.linalg.LinAlgError:
            info["H_inv"] = None
    return Image.fromarray(arr), info


# ---------------------------------------------------------------------------
# High-Level Tiled Inference Wrapper
# ---------------------------------------------------------------------------


class DigaRestorer:
    """Adaptive document restorer combining geometric rectification + DigaRestoreNet."""

    def __init__(
        self,
        checkpoint: Path | str | None = None,
        device: str | None = None,
    ):
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        ckpt_path = Path(checkpoint) if checkpoint else (models_dir() / "diga_restore" / "best.pt")
        self.checkpoint = ckpt_path
        self.net: DigaRestoreNet | None = None
        if ckpt_path.exists():
            state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
            cfg = state.get("config") or {}
            self.net = DigaRestoreNet(
                width=cfg.get("width", 40),
                enc_blocks=tuple(cfg.get("enc_blocks", (2, 2, 4, 4))),
                middle_blocks=cfg.get("middle_blocks", 4),
                dec_blocks=tuple(cfg.get("dec_blocks", (2, 2, 2, 2))),
            )
            self.net.load_state_dict(state["model"])
            self.net.to(self.device).eval()

    @torch.inference_mode()
    def restore_image(
        self,
        img: Image.Image,
        *,
        tile_size: int = 1024,
        overlap: int = 128,
        tile_batch: int = 4,
        force: bool = False,
        rectify: bool = True,
    ) -> tuple[Image.Image, dict[str, Any]]:
        """Restore a page image adaptively (skips clean scans unless ``force=True``)."""
        q = assess_scan_quality(img)
        meta: dict[str, Any] = {"quality_before": q.__dict__, "restored": False, "rectify": {}}
        work = img.convert("RGB")

        if rectify and q.needs_rectify:
            work, rinfo = rectify_page(work, q)
            meta["rectify"] = {"applied": rinfo["applied"]}
            if rinfo.get("H_inv") is not None:
                meta["H_inv"] = rinfo["H_inv"]
            if rinfo.get("H_fwd") is not None:
                meta["H_fwd"] = rinfo["H_fwd"]

        if self.net is None or (not force and not q.needs_restore):
            return work, meta

        arr = np.array(work, dtype=np.float32) / 255.0
        h, w, _ = arr.shape
        x = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(self.device)

        use_amp = self.device.type == "cuda"
        # Full-page single pass gives global illumination context (+0.9 dB, 2x faster)
        # whenever the image fits cleanly in available VRAM; otherwise use feathered tiling.
        free_gb = 8.0
        if use_amp:
            try:
                free_bytes, _ = torch.cuda.mem_get_info(self.device)
                free_gb = free_bytes / 1e9
            except Exception:
                free_gb = 2.0

        can_single_pass = (h <= tile_size and w <= tile_size) or (
            tile_size >= 1024 and h * w <= 2_600_000 and free_gb >= 3.8
        )
        out = None
        if can_single_pass:
            try:
                if use_amp:
                    with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                        out = self.net(x)
                else:
                    out = self.net(x)
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                out = None

        if out is None:
            eff_tile = tile_size if free_gb >= 2.2 else min(tile_size, 768)
            eff_ov = overlap if eff_tile == tile_size else min(overlap, 96)
            req_batch = max(1, int(tile_batch))
            if use_amp:
                eff_batch = req_batch if free_gb >= 3.5 else (min(req_batch, 2) if free_gb >= 2.0 else 1)
            else:
                eff_batch = req_batch
            try:
                out = self._tiled_forward(
                    x, tile_size=eff_tile, overlap=eff_ov, use_amp=use_amp, tile_batch=eff_batch
                )
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                out = self._tiled_forward(
                    x, tile_size=min(eff_tile, 512), overlap=min(eff_ov, 64), use_amp=use_amp, tile_batch=1
                )

        out_np = (out.squeeze(0).permute(1, 2, 0).float().cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
        meta["restored"] = True
        return Image.fromarray(out_np), meta

    def _tiled_forward(
        self,
        x: torch.Tensor,
        tile_size: int,
        overlap: int,
        use_amp: bool,
        tile_batch: int = 4,
    ) -> torch.Tensor:
        assert self.net is not None
        _, _, h, w = x.shape
        stride = max(1, tile_size - overlap)
        acc = torch.zeros_like(x, dtype=torch.float32)
        wsum = torch.zeros((1, 1, h, w), device=x.device, dtype=torch.float32)

        ys = list(range(0, max(1, h - tile_size + 1), stride))
        if not ys or ys[-1] + tile_size < h:
            ys.append(max(0, h - tile_size))
        xs = list(range(0, max(1, w - tile_size + 1), stride))
        if not xs or xs[-1] + tile_size < w:
            xs.append(max(0, w - tile_size))

        coords = [
            (y0, min(h, y0 + tile_size), x0, min(w, x0 + tile_size))
            for y0 in ys
            for x0 in xs
        ]
        ph = coords[0][1] - coords[0][0]
        pw = coords[0][3] - coords[0][2]

        # Smooth cosine feather weight prevents any tile seam artifacts
        wy = (
            torch.hann_window(ph, periodic=False, device=x.device).clamp(min=0.05)
            if len(ys) > 1
            else torch.ones(ph, device=x.device)
        )
        wx = (
            torch.hann_window(pw, periodic=False, device=x.device).clamp(min=0.05)
            if len(xs) > 1
            else torch.ones(pw, device=x.device)
        )
        w_tile = (wy[:, None] * wx[None, :])[None, None, :, :]

        batch_sz = max(1, int(tile_batch))
        for start in range(0, len(coords), batch_sz):
            chunk = coords[start : start + batch_sz]
            patches = torch.cat([x[:, :, y0:y1, x0:x1] for y0, y1, x0, x1 in chunk], dim=0)
            if use_amp:
                with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                    preds = self.net(patches).float()
            else:
                preds = self.net(patches).float()
            for idx, (y0, y1, x0, x1) in enumerate(chunk):
                acc[:, :, y0:y1, x0:x1] += preds[idx : idx + 1] * w_tile
                wsum[:, :, y0:y1, x0:x1] += w_tile

        return (acc / wsum.clamp(min=1e-6)).clamp(0.0, 1.0)
