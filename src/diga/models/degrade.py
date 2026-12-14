"""Physics-based historical scan and bad phone-photo degradation engine.

Simulates the real failure modes that break modern PDF OCR engines on
archival volumes and casual smartphone photographs:
- 3D cylindrical book-page curvature and spine gutter shadow
- Handheld camera perspective keystone distortion and roll rotation
- Uneven room/lamp illumination, lens vignette, color cast, and cast phone/hand shadows
- Reverse-side ink bleed-through from real donor pages
- Archival paper yellowing, foxing spots, creases, dust specks, faded/broken or heavy ink
- Optical defocus, handheld motion blur, low-DPI softening, CMOS noise, and JPEG blocking

All transforms are deterministic given ``seed`` and track geometric transforms
(when perspective/rotation is applied) so bounding boxes remain exact.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Literal

import cv2
import numpy as np
from PIL import Image

Severity = Literal["clean", "mild", "moderate", "phone_photo", "extreme"]


@dataclass
class DegradationMeta:
    severity: str
    seed: int
    ops: list[str] = field(default_factory=list)
    homography: np.ndarray | None = None  # 3x3 mapping orig (x,y) -> degraded (x,y)
    rotation_deg: float = 0.0
    jpeg_quality: int = 95
    gutter_side: str | None = None


def _to_rgb_np(img: Image.Image | np.ndarray) -> np.ndarray:
    if isinstance(img, Image.Image):
        arr = np.array(img.convert("RGB"), dtype=np.uint8)
    else:
        arr = np.asarray(img)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        elif arr.shape[2] == 4:
            arr = arr[:, :, :3]
        arr = arr.astype(np.uint8)
    return arr


def _apply_paper_aging_and_bleed(
    arr: np.ndarray,
    rng: np.random.Generator,
    bleed_img: np.ndarray | None,
    strength: float,
    ops: list[str],
) -> np.ndarray:
    """Warm archival paper tint, foxing spots, and reverse-side ink bleed-through."""
    h, w = arr.shape[:2]
    f = arr.astype(np.float32) / 255.0

    # Paper yellowing / warm sepia tint (stronger in paper highlights)
    if rng.random() < 0.75 * strength + 0.15:
        r_tint = 1.0 - rng.uniform(0.0, 0.06 * strength)
        g_tint = 1.0 - rng.uniform(0.03 * strength, 0.13 * strength)
        b_tint = 1.0 - rng.uniform(0.08 * strength, 0.25 * strength)
        tint = np.array([r_tint, g_tint, b_tint], dtype=np.float32)
        f = np.clip(f * tint[None, None, :], 0.0, 1.0)
        ops.append("paper_tint")

    # Reverse-side ink bleed-through (mirrored donor page or self-mirrored shifted)
    if rng.random() < 0.55 * strength:
        if bleed_img is not None:
            donor = _to_rgb_np(bleed_img)
            donor = cv2.resize(donor, (w, h), interpolation=cv2.INTER_AREA)
            donor = cv2.flip(donor, 1)  # mirror like reverse side of sheet
        else:
            donor = cv2.flip(arr, 1)
            shift_y = int(rng.integers(-max(4, h // 25), max(5, h // 25)))
            donor = np.roll(donor, shift_y, axis=0)
        donor_gray = cv2.cvtColor(donor, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        # Only dark ink bleeds through paper; blur slightly like paper diffusion
        donor_blur = cv2.GaussianBlur(donor_gray, (0, 0), sigmaX=rng.uniform(0.6, 1.5))
        alpha = rng.uniform(0.08, 0.24 * min(1.3, strength))
        bleed_mask = 1.0 - alpha * (1.0 - donor_blur)
        f = np.clip(f * bleed_mask[:, :, None], 0.0, 1.0)
        ops.append(f"bleed({alpha:.2f})")

    # Foxing stains / archival blotches
    if rng.random() < 0.45 * strength:
        n_spots = int(rng.integers(3, 14))
        stain = np.ones((h, w, 3), dtype=np.float32)
        for _ in range(n_spots):
            cx = int(rng.integers(0, w))
            cy = int(rng.integers(0, h))
            rx = int(rng.integers(max(6, w // 80), max(14, w // 14)))
            ry = int(rng.integers(max(6, h // 80), max(14, h // 14)))
            yy, xx = np.ogrid[
                max(0, cy - ry * 2) : min(h, cy + ry * 2),
                max(0, cx - rx * 2) : min(w, cx + rx * 2),
            ]
            dist = ((xx - cx) / max(1, rx)) ** 2 + ((yy - cy) / max(1, ry)) ** 2
            g = np.exp(-0.5 * dist).astype(np.float32)
            depth = rng.uniform(0.05, 0.22 * min(1.2, strength))
            # brownish stain
            patch = stain[
                max(0, cy - ry * 2) : min(h, cy + ry * 2),
                max(0, cx - rx * 2) : min(w, cx + rx * 2),
            ]
            patch[:, :, 0] *= 1.0 - depth * 0.45 * g
            patch[:, :, 1] *= 1.0 - depth * 0.72 * g
            patch[:, :, 2] *= 1.0 - depth * 1.00 * g
        f = np.clip(f * stain, 0.0, 1.0)
        ops.append(f"foxing({n_spots})")

    return (f * 255.0).astype(np.uint8)


def _apply_ink_degradation(
    arr: np.ndarray, rng: np.random.Generator, strength: float, ops: list[str]
) -> np.ndarray:
    """Broken/faded historical type or heavy ink bleed + low contrast."""
    r = rng.random()
    if r < 0.30 * strength:
        # Faded / broken lead type (slight dilation of white background)
        k = int(rng.choice([2, 3]))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        eroded_ink = cv2.dilate(arr, kernel, iterations=1)
        blend = rng.uniform(0.25, 0.65 * min(1.2, strength))
        arr = cv2.addWeighted(arr, 1.0 - blend, eroded_ink, blend, 0)
        ops.append("faded_ink")
    elif r < 0.55 * strength:
        # Heavy / smudged ink (slight erosion of white background)
        k = int(rng.choice([2, 3]))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        heavy = cv2.erode(arr, kernel, iterations=1)
        blend = rng.uniform(0.20, 0.55 * min(1.2, strength))
        arr = cv2.addWeighted(arr, 1.0 - blend, heavy, blend, 0)
        ops.append("heavy_ink")

    # Contrast fade (grey washed-out scan / backlit phone shot)
    if rng.random() < 0.55 * strength:
        f = arr.astype(np.float32)
        low_lift = rng.uniform(8.0, 48.0 * min(1.3, strength))
        hi_drop = rng.uniform(0.0, 32.0 * min(1.3, strength))
        scale = max(0.45, (255.0 - low_lift - hi_drop) / 255.0)
        f = f * scale + low_lift
        arr = np.clip(f, 0, 255).astype(np.uint8)
        ops.append("low_contrast")

    return arr


def _apply_book_curl_and_gutter(
    arr: np.ndarray, rng: np.random.Generator, strength: float, ops: list[str]
) -> tuple[np.ndarray, str | None]:
    """3D cylindrical book spine curvature and realistic dark gutter shadow."""
    if rng.random() > 0.70 * strength:
        return arr, None
    h, w = arr.shape[:2]
    side = "left" if rng.random() < 0.5 else "right"
    x = np.linspace(0.0, 1.0, w, dtype=np.float32)
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)
    d = x if side == "left" else (1.0 - x)  # distance from spine [0..1]

    # Nonlinear horizontal compression & vertical arc near the gutter
    curl = rng.uniform(0.015, 0.048 * min(1.3, strength))
    bend = np.exp(-d / rng.uniform(0.14, 0.26))
    # Vertical arch bends top & bottom slightly toward spine center
    map_x = np.tile(np.arange(w, dtype=np.float32)[None, :], (h, 1))
    map_y = np.tile(np.arange(h, dtype=np.float32)[:, None], (1, w))
    # Horizontal foreshortening near spine
    dx = (1.0 if side == "left" else -1.0) * curl * w * 0.45 * bend[None, :]
    dy = curl * h * 0.65 * bend[None, :] * (2.0 * y[:, None] - 1.0)
    warped = cv2.remap(
        arr,
        (map_x + dx).astype(np.float32),
        (map_y + dy).astype(np.float32),
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )

    # Cosine / exponential gutter shadow
    shadow_depth = rng.uniform(0.18, 0.52 * min(1.3, strength))
    shadow_width = rng.uniform(0.08, 0.22)
    shade = 1.0 - shadow_depth * np.exp(-d / shadow_width)
    out = np.clip(warped.astype(np.float32) * shade[None, :, None], 0, 255).astype(np.uint8)
    ops.append(f"book_curl({side},{shadow_depth:.2f})")
    return out, side


def _apply_phone_lighting_and_shadows(
    arr: np.ndarray, rng: np.random.Generator, strength: float, ops: list[str]
) -> np.ndarray:
    """Uneven phone/lamp lighting gradient, radial vignette, and cast hand/phone shadow."""
    h, w = arr.shape[:2]
    f = arr.astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    xn = xx / max(1.0, w - 1.0)
    yn = yy / max(1.0, h - 1.0)

    illum = np.ones((h, w), dtype=np.float32)

    # Smooth directional lamp gradient (bright corner -> dim opposite corner)
    if rng.random() < 0.85 * strength:
        angle = rng.uniform(0.0, 2.0 * math.pi)
        grad = (xn - 0.5) * math.cos(angle) + (yn - 0.5) * math.sin(angle)
        amp = rng.uniform(0.12, 0.42 * min(1.3, strength))
        illum *= np.clip(1.0 + amp * grad, 0.35, 1.25)
        ops.append("lamp_gradient")

    # Lens vignette
    if rng.random() < 0.65 * strength:
        r2 = (xn - 0.5) ** 2 + (yn - 0.5) ** 2
        vig = rng.uniform(0.15, 0.48 * min(1.2, strength))
        illum *= np.clip(1.0 - vig * r2 * 2.0, 0.40, 1.0)
        ops.append("vignette")

    # Cast phone / hand shadow band with realistic soft penumbra
    if rng.random() < 0.70 * strength:
        angle = rng.uniform(-0.8, 0.8) + (math.pi / 2.0 if rng.random() < 0.5 else 0.0)
        proj = (xn - 0.5) * math.cos(angle) + (yn - 0.5) * math.sin(angle)
        edge = rng.uniform(-0.35, 0.35)
        softness = rng.uniform(0.025, 0.11)
        depth = rng.uniform(0.22, 0.55 * min(1.25, strength))
        sig = 1.0 / (1.0 + np.exp(-(proj - edge) / softness))
        if rng.random() < 0.5:
            sig = 1.0 - sig
        illum *= 1.0 - depth * sig
        ops.append(f"cast_shadow({depth:.2f})")

    # Global exposure shift (underexposed dark phone shot or overexposed glare)
    if rng.random() < 0.5 * strength:
        exp_gain = rng.uniform(0.74, 1.12)
        illum *= exp_gain

    out = np.clip(f * illum[:, :, None], 0, 255).astype(np.uint8)
    return out


def _apply_perspective_and_rotation(
    arr: np.ndarray, rng: np.random.Generator, strength: float, ops: list[str]
) -> tuple[np.ndarray, np.ndarray | None, float]:
    """Handheld camera keystone perspective warp and roll tilt."""
    if rng.random() > 0.75 * strength:
        return arr, None, 0.0
    h, w = arr.shape[:2]
    src = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)

    # Subtle-to-moderate perspective keystone (keeping full content inside frame!)
    max_j = min(0.065, 0.038 * strength)
    inset_x = w * rng.uniform(0.01, max_j)
    inset_y = h * rng.uniform(0.01, max_j)
    dst = src.copy()
    # Apply coherent keystone (top narrower or side narrower like angled phone)
    if rng.random() < 0.5:
        # Top or bottom narrower
        top_narrow = rng.random() < 0.5
        dx = w * rng.uniform(0.015, max_j * 1.15)
        if top_narrow:
            dst[0, 0] += dx
            dst[1, 0] -= dx
        else:
            dst[3, 0] += dx
            dst[2, 0] -= dx
    else:
        # Left or right narrower
        left_narrow = rng.random() < 0.5
        dy = h * rng.uniform(0.015, max_j * 1.15)
        if left_narrow:
            dst[0, 1] += dy
            dst[3, 1] -= dy
        else:
            dst[1, 1] += dy
            dst[2, 1] -= dy

    # Plus small individual corner jitter & roll rotation
    dst += np.column_stack(
        [
            rng.uniform(-inset_x * 0.4, inset_x * 0.4, size=4),
            rng.uniform(-inset_y * 0.4, inset_y * 0.4, size=4),
        ]
    ).astype(np.float32)
    rot_deg = float(rng.uniform(-4.0 * min(1.3, strength), 4.0 * min(1.3, strength)))
    cx, cy = w / 2.0, h / 2.0
    rad = math.radians(rot_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    R = np.array([[ca, -sa], [sa, ca]], dtype=np.float32)
    dst = (dst - np.array([cx, cy], dtype=np.float32)) @ R.T + np.array([cx, cy], dtype=np.float32)

    # Keep all 4 corners inside the canvas with slight dark desk border
    min_xy = dst.min(axis=0)
    max_xy = dst.max(axis=0)
    span = np.maximum(max_xy - min_xy, 1.0)
    pad = 0.015 * min(w, h)
    scale = min((w - 2 * pad) / span[0], (h - 2 * pad) / span[1], 1.0)
    dst = (dst - min_xy) * scale + np.array(
        [(w - span[0] * scale) / 2.0, (h - span[1] * scale) / 2.0], dtype=np.float32
    )

    H = cv2.getPerspectiveTransform(src, dst)
    bg_val = tuple(int(rng.integers(25, 95)) for _ in range(3))  # dark wood/desk border
    warped = cv2.warpPerspective(
        arr, H, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=bg_val
    )
    ops.append(f"perspective(rot={rot_deg:.1f})")
    return warped, H, rot_deg


def _apply_optics_noise_jpeg(
    arr: np.ndarray, rng: np.random.Generator, strength: float, ops: list[str]
) -> tuple[np.ndarray, int]:
    """Defocus/motion blur, low-DPI softening, sensor noise, speckles, and JPEG artifacts."""
    h, w = arr.shape[:2]

    # Low-DPI downscale + upscale (simulates low-res phone sensor or compressed archive PDF)
    if rng.random() < 0.55 * strength:
        scale = rng.uniform(max(0.45, 0.85 - 0.30 * strength), 0.90)
        nw, nh = max(64, int(w * scale)), max(64, int(h * scale))
        arr = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA)
        arr = cv2.resize(arr, (w, h), interpolation=cv2.INTER_LINEAR)
        ops.append(f"low_res({scale:.2f})")

    # Defocus OR handheld linear motion blur
    blur_r = rng.random()
    if blur_r < 0.45 * strength:
        sigma = rng.uniform(0.4, 1.35 * min(1.3, strength))
        arr = cv2.GaussianBlur(arr, (0, 0), sigmaX=sigma)
        ops.append(f"defocus({sigma:.2f})")
    elif blur_r < 0.72 * strength:
        ksize = int(rng.choice([3, 5, 7])) if strength >= 0.8 else 3
        angle = rng.uniform(0.0, 180.0)
        kernel = np.zeros((ksize, ksize), dtype=np.float32)
        kernel[ksize // 2, :] = 1.0
        M = cv2.getRotationMatrix2D((ksize / 2.0 - 0.5, ksize / 2.0 - 0.5), angle, 1.0)
        kernel = cv2.warpAffine(kernel, M, (ksize, ksize))
        s = kernel.sum()
        if s > 0:
            kernel /= s
            arr = cv2.filter2D(arr, -1, kernel)
            ops.append(f"motion_blur({ksize})")

    # CMOS sensor noise + archival dust specks
    if rng.random() < 0.80 * strength:
        sigma = rng.uniform(3.0, 14.0 * min(1.3, strength))
        noise = rng.normal(0.0, sigma, size=arr.shape).astype(np.float32)
        arr = np.clip(arr.astype(np.float32) + noise, 0, 255).astype(np.uint8)
        ops.append(f"noise({sigma:.1f})")

    if rng.random() < 0.35 * strength:
        n_specks = int(rng.integers(30, int(180 * strength) + 31))
        ys = rng.integers(0, h, size=n_specks)
        xs = rng.integers(0, w, size=n_specks)
        arr[ys, xs] = rng.integers(0, 60, size=(n_specks, 1))
        ops.append(f"specks({n_specks})")

    # JPEG compression blocking & ringing
    q = 95
    if rng.random() < 0.85 * strength:
        q = int(rng.integers(max(18, int(48 - 22 * strength)), max(35, int(72 - 22 * strength))))
        ok, enc = cv2.imencode(".jpg", cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), q])
        if ok:
            arr = cv2.cvtColor(cv2.imdecode(enc, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
            ops.append(f"jpeg(Q={q})")

    return arr, q


def degrade_page(
    img: Image.Image | np.ndarray,
    severity: Severity = "phone_photo",
    seed: int = 0,
    bleed_img: Image.Image | np.ndarray | None = None,
    allow_geometry: bool = True,
) -> tuple[Image.Image, DegradationMeta]:
    """Apply realistic historical-scan & phone-photo degradations to a page image.

    Parameters
    ----------
    img:
        Clean or archival source page image.
    severity:
        One of ``clean``, ``mild``, ``moderate``, ``phone_photo``, ``extreme``.
    seed:
        Deterministic RNG seed for reproducibility.
    bleed_img:
        Optional donor page image for realistic reverse-side ink bleed-through.
    allow_geometry:
        If ``False``, skips book curl and perspective/rotation warps (useful for
        pixel-aligned restoration training where input and target must register).
    """
    arr = _to_rgb_np(img)
    meta = DegradationMeta(severity=severity, seed=seed)
    if severity == "clean":
        return Image.fromarray(arr), meta

    strength_map = {
        "mild": 0.45,
        "moderate": 0.75,
        "phone_photo": 1.0,
        "extreme": 1.30,
    }
    strength = strength_map[severity]
    rng = np.random.default_rng(seed)

    bleed_arr = _to_rgb_np(bleed_img) if bleed_img is not None else None
    arr = _apply_paper_aging_and_bleed(arr, rng, bleed_arr, strength, meta.ops)
    arr = _apply_ink_degradation(arr, rng, strength, meta.ops)

    if allow_geometry:
        arr, meta.gutter_side = _apply_book_curl_and_gutter(arr, rng, strength, meta.ops)

    arr = _apply_phone_lighting_and_shadows(arr, rng, strength, meta.ops)

    if allow_geometry:
        arr, meta.homography, meta.rotation_deg = _apply_perspective_and_rotation(
            arr, rng, strength, meta.ops
        )

    arr, meta.jpeg_quality = _apply_optics_noise_jpeg(arr, rng, strength, meta.ops)
    return Image.fromarray(arr), meta


def _apply_cell_rule_slivers(
    arr: np.ndarray, rng: np.random.Generator, strength: float
) -> np.ndarray:
    """Inject realistic 350-DPI vertical divider and horizontal accounting rule slivers.

    Simulates loose neural crop boxes grazing column/row rules:
    - Faint/sharp vertical column divider slivers (with optional 1 px scanner halo)
      within the outer 1-5 px left/right edges.
    - Faint/moderate horizontal accounting rule slivers (with optional 1 px soft halo)
      within the outer 1-3 px top/bottom edges.

    Blends with ``np.minimum`` so faint halos darken paper without lightening dark glyph ink.
    """
    h, w = arr.shape[:2]
    f: np.ndarray | None = None

    def _ensure_f() -> np.ndarray:
        nonlocal f
        if f is None:
            f = arr.astype(np.float32)
        return f

    # 1a. Vertical column divider rule sliver near left/right 1-5 px edge
    if w >= 6 and rng.random() < min(0.50, 0.28 * strength):
        img_f = _ensure_f()
        side_r = rng.random()
        if side_r < 0.45:
            sides: tuple[str, ...] = ("left",)
        elif side_r < 0.90 or w < 16:
            sides = ("right",)
        else:
            sides = ("left", "right")

        max_edge = min(5, max(1, w // 4))
        for side in sides:
            sharp = rng.random() < 0.50
            if sharp:
                ink_val = float(rng.integers(15, 95))
                alpha = float(rng.uniform(0.65, 0.95))
            else:
                ink_val = float(rng.integers(95, 185))
                alpha = float(rng.uniform(0.22, 0.55))

            max_thick = min(3, max(1, w // 14))
            thick = int(rng.integers(1, max_thick + 1))
            max_off = max(0, min(max_edge - thick, w - thick))
            off = int(rng.integers(0, max_off + 1))
            x0 = off if side == "left" else max(0, w - thick - off)
            x1 = min(w, x0 + thick)

            y_profile = np.linspace(
                float(rng.uniform(0.80, 1.0)),
                float(rng.uniform(0.80, 1.0)),
                h,
                dtype=np.float32,
            )[:, None, None]

            a_core = np.clip(alpha * y_profile, 0.0, 1.0)
            strip = img_f[:, x0:x1, :]
            img_f[:, x0:x1, :] = np.minimum(strip, strip * (1.0 - a_core) + ink_val * a_core)

            # Optional 1 px scanner-MTF halo adjacent to vertical rule core
            if rng.random() < 0.65:
                a_halo = np.clip(alpha * float(rng.uniform(0.30, 0.55)) * y_profile, 0.0, 1.0)
                for hx in (x0 - 1, x1):
                    if 0 <= hx < w:
                        hstrip = img_f[:, hx : hx + 1, :]
                        img_f[:, hx : hx + 1, :] = np.minimum(
                            hstrip, hstrip * (1.0 - a_halo) + ink_val * a_halo
                        )

    # 1b. Horizontal accounting rule sliver near top/bottom 1-3 px edge
    if h >= 6 and rng.random() < min(0.35, 0.16 * strength):
        img_f = _ensure_f()
        edge_r = rng.random()
        if edge_r < 0.45:
            edges: tuple[str, ...] = ("top",)
        elif edge_r < 0.90 or h < 12:
            edges = ("bottom",)
        else:
            edges = ("top", "bottom")

        max_edge = min(3, max(1, h // 4))
        for edge in edges:
            sharp = rng.random() < 0.30
            if sharp:
                ink_val = float(rng.integers(25, 100))
                alpha = float(rng.uniform(0.55, 0.85))
            else:
                ink_val = float(rng.integers(90, 185))
                alpha = float(rng.uniform(0.20, 0.55))

            max_thick = min(2, max(1, h // 8))
            thick = int(rng.integers(1, max_thick + 1))
            max_off = max(0, min(max_edge - thick, h - thick))
            off = int(rng.integers(0, max_off + 1))
            y0 = off if edge == "top" else max(0, h - thick - off)
            y1 = min(h, y0 + thick)

            if w >= 12 and rng.random() < 0.30:
                span = max(4, int(round(w * float(rng.uniform(0.55, 0.95)))))
                hx0 = 0 if rng.random() < 0.5 else max(0, w - span)
                hx1 = min(w, hx0 + span)
            else:
                hx0, hx1 = 0, w

            x_profile = np.linspace(
                float(rng.uniform(0.80, 1.0)),
                float(rng.uniform(0.80, 1.0)),
                hx1 - hx0,
                dtype=np.float32,
            )[None, :, None]

            a_core = np.clip(alpha * x_profile, 0.0, 1.0)
            strip = img_f[y0:y1, hx0:hx1, :]
            img_f[y0:y1, hx0:hx1, :] = np.minimum(strip, strip * (1.0 - a_core) + ink_val * a_core)

            # Optional 1 px soft halo adjacent to horizontal rule core
            if rng.random() < 0.55:
                a_halo = np.clip(alpha * float(rng.uniform(0.28, 0.50)) * x_profile, 0.0, 1.0)
                for hy in (y0 - 1, y1):
                    if 0 <= hy < h:
                        hstrip = img_f[hy : hy + 1, hx0:hx1, :]
                        img_f[hy : hy + 1, hx0:hx1, :] = np.minimum(
                            hstrip, hstrip * (1.0 - a_halo) + ink_val * a_halo
                        )

    if f is None:
        return arr
    return np.clip(f, 0.0, 255.0).astype(np.uint8)


def degrade_cell(
    crop: Image.Image | np.ndarray,
    severity: Severity = "moderate",
    seed: int | None = None,
) -> Image.Image:
    """Fast, physically realistic cell-crop augmentation for DigaCell training.

    Crucially injects stray vertical/horizontal table rules near crop edges,
    micro-skew, ink breaking/bleed, shadow ramps, blur, and JPEG blocking so
    the cell recognizer never mistakes a vertical rule for '1' or collapses on
    bad phone crops.
    """
    arr = _to_rgb_np(crop)
    if severity == "clean":
        return Image.fromarray(arr)

    rng = np.random.default_rng(seed)
    strength = {"mild": 0.45, "moderate": 0.80, "phone_photo": 1.05, "extreme": 1.35}[severity]
    h, w = arr.shape[:2]
    if h < 4 or w < 4:
        return Image.fromarray(arr)

    # 1. Realistic 350-DPI vertical column divider & horizontal accounting rule slivers
    #    (teaches model to IGNORE table rule halos instead of reading them as '1' or '-')
    arr = _apply_cell_rule_slivers(arr, rng, strength)

    # 2. Ink break / bleed
    r = rng.random()
    if r < 0.25 * strength:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
        arr = cv2.addWeighted(arr, 0.55, cv2.dilate(arr, k, 1), 0.45, 0)
    elif r < 0.45 * strength:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
        arr = cv2.addWeighted(arr, 0.6, cv2.erode(arr, k, 1), 0.4, 0)

    # 3. Micro-rotation / affine shear (curved page lines & tilted phone shots)
    if rng.random() < 0.55 * strength:
        angle = float(rng.uniform(-4.0 * strength, 4.0 * strength))
        shear = float(rng.uniform(-0.06 * strength, 0.06 * strength))
        M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
        M[0, 1] += shear
        bg = tuple(int(x) for x in np.median(arr.reshape(-1, 3), axis=0))
        arr = cv2.warpAffine(arr, M, (w, h), borderMode=cv2.BORDER_CONSTANT, borderValue=bg)

    # 4. Illumination ramp + shadow darkening + yellowing
    if rng.random() < 0.80 * strength:
        f = arr.astype(np.float32)
        xx = np.linspace(-0.5, 0.5, w, dtype=np.float32)[None, :]
        yy = np.linspace(-0.5, 0.5, h, dtype=np.float32)[:, None]
        gx = rng.uniform(-0.35, 0.35) * strength
        gy = rng.uniform(-0.25, 0.25) * strength
        gain = rng.uniform(0.55, 1.12)
        illum = np.clip(gain * (1.0 + gx * xx + gy * yy), 0.30, 1.25)
        tint = np.array(
            [1.0, 1.0 - rng.uniform(0.0, 0.08 * strength), 1.0 - rng.uniform(0.0, 0.18 * strength)],
            dtype=np.float32,
        )
        f = f * illum[:, :, None] * tint[None, None, :]
        # Optional contrast compression
        if rng.random() < 0.45 * strength:
            lift = rng.uniform(5.0, 42.0 * min(1.2, strength))
            f = f * (1.0 - lift / 255.0) + lift
        arr = np.clip(f, 0, 255).astype(np.uint8)

    # 5. Low-res / defocus / motion blur
    if rng.random() < 0.50 * strength:
        scale = rng.uniform(max(0.45, 0.80 - 0.22 * strength), 0.90)
        nw, nh = max(8, int(w * scale)), max(8, int(h * scale))
        arr = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA)
        arr = cv2.resize(arr, (w, h), interpolation=cv2.INTER_LINEAR)

    if rng.random() < 0.45 * strength:
        sigma = rng.uniform(0.35, 1.1 * min(1.3, strength))
        arr = cv2.GaussianBlur(arr, (0, 0), sigmaX=sigma)

    # 6. Sensor noise + JPEG compression
    if rng.random() < 0.70 * strength:
        sigma = rng.uniform(2.5, 12.0 * min(1.2, strength))
        arr = np.clip(
            arr.astype(np.float32) + rng.normal(0.0, sigma, size=arr.shape).astype(np.float32),
            0,
            255,
        ).astype(np.uint8)

    if rng.random() < 0.70 * strength:
        q = int(rng.integers(max(18, int(45 - 18 * strength)), max(38, int(72 - 18 * strength))))
        ok, enc = cv2.imencode(".jpg", cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), q])
        if ok:
            arr = cv2.cvtColor(cv2.imdecode(enc, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)

    return Image.fromarray(arr)


def map_box_permille(
    box: list[float], homography: np.ndarray | None, width: int, height: int
) -> list[float]:
    """Transform a [x0, y0, x1, y1] permille box through a pixel homography."""
    if homography is None:
        return list(box)
    x0, y0, x1, y1 = [float(v) for v in box]
    pts = np.array(
        [
            [x0 * width / 1000.0, y0 * height / 1000.0],
            [x1 * width / 1000.0, y0 * height / 1000.0],
            [x1 * width / 1000.0, y1 * height / 1000.0],
            [x0 * width / 1000.0, y1 * height / 1000.0],
        ],
        dtype=np.float32,
    ).reshape(-1, 1, 2)
    out = cv2.perspectiveTransform(pts, homography).reshape(-1, 2)
    nx0 = float(np.clip(out[:, 0].min() * 1000.0 / width, 0.0, 1000.0))
    ny0 = float(np.clip(out[:, 1].min() * 1000.0 / height, 0.0, 1000.0))
    nx1 = float(np.clip(out[:, 0].max() * 1000.0 / width, 0.0, 1000.0))
    ny1 = float(np.clip(out[:, 1].max() * 1000.0 / height, 0.0, 1000.0))
    return [round(nx0, 1), round(ny0, 1), round(nx1, 1), round(ny1, 1)]


def map_poly_permille(
    poly: list[list[float]], homography: np.ndarray | None, width: int, height: int
) -> list[list[float]]:
    """Transform a [[x, y], ...] permille polygon through a pixel homography."""
    if homography is None or not poly:
        return [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in poly]
    pts = np.array(
        [[float(p[0]) * width / 1000.0, float(p[1]) * height / 1000.0] for p in poly],
        dtype=np.float32,
    ).reshape(-1, 1, 2)
    out = cv2.perspectiveTransform(pts, homography).reshape(-1, 2)
    return [
        [
            round(float(np.clip(x * 1000.0 / width, 0.0, 1000.0)), 1),
            round(float(np.clip(y * 1000.0 / height, 0.0, 1000.0)), 1),
        ]
        for x, y in out
    ]
