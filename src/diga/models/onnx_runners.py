"""Pure CPU ONNX Runtime runners for dig-a neural models (zero PyTorch imports).

Provides drop-in CPU inference wrappers using only ``onnxruntime``, ``numpy``,
``PIL`` (and OpenCV lazily for geometric scan rectification and layout decoding):
- ``OnnxCellRecognizer``: ConvNeXt + KV-cached Transformer cell OCR matching
  ``DigaCellRecognizer`` predictions, calibrated confidences, and runner-ups.
- ``OnnxRestorer``: Tiled Hann-windowed NAFNet document restorer + scan quality
  assessment and geometric rectification matching ``DigaRestorer``.
- ``OnnxLayoutDetector``: ConvNeXt + FPN semantic layout region and DBNet
  text-line detector matching ``DigaLayoutDetector``.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
import onnxruntime as ort
from PIL import Image

from . import models_dir

if TYPE_CHECKING:
    from .layout import LayoutResult

PAD_ID = 0
BOS_ID = 1
EOS_ID = 2
UNK_ID = 3

CATEGORIES: tuple[str, ...] = ("fig", "label", "blank", "dash", "key", "hard")

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)
_MEAN_F32 = np.asarray(IMAGENET_MEAN, dtype=np.float32)
_STD_F32 = np.asarray(IMAGENET_STD, dtype=np.float32)
_U8_TO_F32 = np.arange(256, dtype=np.float32) / np.float32(255.0)
_U8_TO_NORM = np.stack(
    [(_U8_TO_F32 - np.float32(m)) / np.float32(s) for m, s in zip(IMAGENET_MEAN, IMAGENET_STD)],
    axis=0,
)
_HALF_INV_255 = np.float32(0.5 / 255.0)


# ---------------------------------------------------------------------------
# ONNX Runtime CPU Session Configuration
# ---------------------------------------------------------------------------


def _default_cpu_threads() -> int:
    env = os.environ.get("DIGA_ONNX_THREADS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    cpus = os.cpu_count() or 4
    return max(1, min(12, cpus // 2 if cpus >= 4 else cpus))


def _make_cpu_session(
    onnx_path: Path,
    *,
    num_threads: int | None = None,
    inter_op_threads: int = 1,
) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.intra_op_num_threads = int(num_threads) if num_threads is not None else _default_cpu_threads()
    opts.inter_op_num_threads = max(1, int(inter_op_threads))
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return ort.InferenceSession(str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"])


def _resolve_model_dir(path: Path | str | None, default_subdir: str) -> tuple[Path, Path | None]:
    """Resolve a directory, meta.json, .onnx, or .pt checkpoint path into (dir, explicit_onnx)."""
    if path is None:
        return models_dir() / default_subdir, None
    p = Path(path)
    if p.is_dir():
        return p, None
    if p.suffix == ".onnx":
        return p.parent, p
    # Accepts meta.json or a .pt checkpoint path and resolves to the sibling ONNX bundle.
    return p.parent, None


def _softmax_last(x: np.ndarray) -> np.ndarray:
    x64 = x.astype(np.float32, copy=False)
    shifted = x64 - np.max(x64, axis=-1, keepdims=True)
    ex = np.exp(shifted)
    return ex / np.sum(ex, axis=-1, keepdims=True)


# ---------------------------------------------------------------------------
# Cell Preprocessing & Tokenizer (Pure NumPy + PIL)
# ---------------------------------------------------------------------------


class _OnnxCellTokenizer:
    """Lossless character decoder matching ``CellTokenizer`` using saved ``vocab``."""

    def __init__(self, itos: Sequence[str]):
        self.itos: list[str] = list(itos)
        self.stoi: dict[str, int] = {ch: i for i, ch in enumerate(self.itos)}

    @property
    def vocab_size(self) -> int:
        return len(self.itos)

    def decode(self, ids: Sequence[int]) -> str:
        out: list[str] = []
        for idx in ids:
            if idx == EOS_ID:
                break
            if idx in (PAD_ID, BOS_ID):
                continue
            if idx == UNK_ID:
                out.append("?")
            elif 0 <= idx < len(self.itos):
                out.append(self.itos[idx])
        return "".join(out)

    def char_of(self, idx: int) -> str:
        if 0 <= idx < len(self.itos):
            return self.itos[idx]
        return "?"


def _resize_crop_u8(
    img: Image.Image, target_h: int, max_w: int
) -> tuple[np.ndarray, int, bool]:
    w, h = img.size
    new_w = max(8, min(max_w, int(round(w * (target_h / max(1, h))))))
    mode = img.mode
    if mode == "L":
        resized = (
            img if (w == new_w and h == target_h) else img.resize((new_w, target_h), Image.Resampling.BICUBIC)
        )
        return np.asarray(resized, dtype=np.uint8), new_w, True
    rgb = img if mode == "RGB" else img.convert("RGB")
    resized = (
        rgb if (w == new_w and h == target_h) else rgb.resize((new_w, target_h), Image.Resampling.BICUBIC)
    )
    return np.asarray(resized, dtype=np.uint8), new_w, False


def _border_median_gray(g: np.ndarray, buf: np.ndarray, mid: int) -> np.float32:
    half = g.shape[0] * 2
    buf[:half] = g[:, :2].reshape(-1)
    buf[half:] = g[:, -2:].reshape(-1)
    buf.partition((mid - 1, mid))
    return np.float32((np.float32(buf[mid - 1]) + np.float32(buf[mid])) * _HALF_INV_255)


def _border_median_rgb(arr: np.ndarray, buf: np.ndarray, mid: int) -> np.ndarray:
    half = arr.shape[0] * 2
    buf[:half] = arr[:, :2, :].reshape(-1, 3)
    buf[half:] = arr[:, -2:, :].reshape(-1, 3)
    buf.partition((mid - 1, mid), axis=0)
    return (buf[mid - 1].astype(np.float32) + buf[mid].astype(np.float32)) * _HALF_INV_255


def prepare_cell_batch_numpy(
    crops: Sequence[Image.Image],
    target_h: int = 64,
    max_w: int = 384,
    *,
    normalize: bool = True,
) -> np.ndarray:
    """Preprocess crops into a contiguous ``[B, 3, target_h, max_w]`` float32 NumPy array."""
    n = len(crops)
    if n == 0:
        return np.empty((0, 3, target_h, max_w), dtype=np.float32)

    mid = target_h * 2
    border_rgb = np.empty((target_h * 4, 3), dtype=np.uint8)
    border_gray = np.empty(target_h * 4, dtype=np.uint8)
    out = np.empty((n, 3, target_h, max_w), dtype=np.float32)
    lut = _U8_TO_NORM if normalize else None

    for i, im in enumerate(crops):
        arr_u8, new_w, is_gray = _resize_crop_u8(im, target_h, max_w)
        if is_gray:
            if lut is not None:
                out[i, 0, :, :new_w] = lut[0, arr_u8]
                out[i, 1, :, :new_w] = lut[1, arr_u8]
                out[i, 2, :, :new_w] = lut[2, arr_u8]
            else:
                out[i, :, :, :new_w] = _U8_TO_F32[arr_u8]
            if new_w < max_w:
                bg = _border_median_gray(arr_u8, border_gray, mid)
                if normalize:
                    out[i, :, :, new_w:] = ((bg - _MEAN_F32) / _STD_F32)[:, None, None]
                else:
                    out[i, :, :, new_w:] = bg
        else:
            if lut is not None:
                out[i, 0, :, :new_w] = lut[0, arr_u8[:, :, 0]]
                out[i, 1, :, :new_w] = lut[1, arr_u8[:, :, 1]]
                out[i, 2, :, :new_w] = lut[2, arr_u8[:, :, 2]]
            else:
                out[i, 0, :, :new_w] = _U8_TO_F32[arr_u8[:, :, 0]]
                out[i, 1, :, :new_w] = _U8_TO_F32[arr_u8[:, :, 1]]
                out[i, 2, :, :new_w] = _U8_TO_F32[arr_u8[:, :, 2]]
            if new_w < max_w:
                bg_rgb = _border_median_rgb(arr_u8, border_rgb, mid)
                if normalize:
                    bg_rgb = (bg_rgb - _MEAN_F32) / _STD_F32
                out[i, :, :, new_w:] = bg_rgb[:, None, None]
    return out


# ---------------------------------------------------------------------------
# OnnxCellRecognizer
# ---------------------------------------------------------------------------


@dataclass
class CellPrediction:
    text: str
    confidence: float
    min_char_conf: float
    char_confs: list[float]
    runner_ups: list[tuple[str, float]]
    category: str
    has_key_prob: float


class OnnxCellRecognizer:
    """Zero-PyTorch CPU ONNX Runtime recognizer matching ``DigaCellRecognizer``."""

    def __init__(
        self,
        model_dir: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
    ):
        root_dir, _ = _resolve_model_dir(model_dir, "diga_cell")
        meta_path = root_dir / "meta.json"
        if not meta_path.exists():
            raise FileNotFoundError(f"ONNX cell metadata not found at {meta_path}")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.meta: dict[str, Any] = meta
        self.model_dir = root_dir

        chosen = variant or str(meta.get("variant", "fp32"))
        variants = meta.get("variants") or {}
        if chosen in variants:
            enc_name = str(variants[chosen]["encoder"])
            dec_name = str(variants[chosen]["decoder"])
        elif chosen == "int8":
            enc_name = "encoder_int8.onnx"
            dec_name = "decoder_step_int8.onnx"
        else:
            enc_name = str(meta.get("encoder_file", "encoder.onnx"))
            dec_name = str(meta.get("decoder_file", "decoder_step.onnx"))

        enc_path = root_dir / enc_name
        dec_path = root_dir / dec_name
        if not enc_path.exists():
            raise FileNotFoundError(f"ONNX cell encoder not found at {enc_path}")
        if not dec_path.exists():
            raise FileNotFoundError(f"ONNX cell decoder not found at {dec_path}")

        self.variant = chosen
        self.encoder_path = enc_path
        self.decoder_path = dec_path
        self.encoder_sess = _make_cpu_session(enc_path, num_threads=num_threads)
        self.decoder_sess = _make_cpu_session(dec_path, num_threads=num_threads)

        self.img_h = int(meta.get("target_h", 64))
        self.img_w = int(meta.get("max_w", 384))
        self.max_len = int(meta.get("max_len", 76))
        self.temperature = max(0.05, float(meta.get("temperature", 1.0)))
        self.d_model = int(meta.get("d_model", 384))
        self.n_layers = int(meta.get("n_layers", 6))
        self.n_heads = int(meta.get("n_heads", 6))
        self.head_dim = self.d_model // self.n_heads
        self.normalized_input = bool(meta.get("normalized_input", True))
        self.categories: tuple[str, ...] = tuple(meta.get("categories") or CATEGORIES)
        self._blank_cat_idx = self.categories.index("blank") if "blank" in self.categories else 2
        self._key_cat_idx = self.categories.index("key") if "key" in self.categories else 4

        vocab = meta.get("vocab")
        if not vocab:
            raise KeyError(f"ONNX cell metadata at {meta_path} is missing 'vocab'")
        self.tokenizer = _OnnxCellTokenizer(vocab)

    @classmethod
    def load(
        cls,
        checkpoint: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
    ) -> OnnxCellRecognizer:
        """Load an ``OnnxCellRecognizer`` from a model directory or sibling checkpoint path."""
        return cls(model_dir=checkpoint, variant=variant, num_threads=num_threads)

    def encode_batch(
        self, images: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Run encoder returning ``(cat_logits, cross_k, cross_v)``."""
        cat_logits, cross_k, cross_v = self.encoder_sess.run(
            ["cat_logits", "cross_k", "cross_v"],
            {"images": np.ascontiguousarray(images, dtype=np.float32)},
        )
        return cat_logits, cross_k, cross_v

    def greedy_decode_batch(
        self,
        images: np.ndarray,
        max_steps: int = 64,
    ) -> tuple[list[list[int]], list[list[float]], list[list[tuple[int, float]]], np.ndarray]:
        """KV-cached batched greedy decoding with active-batch shrinking on EOS."""
        bsz = int(images.shape[0])
        if bsz == 0:
            return [], [], [], np.empty((0, len(self.categories)), dtype=np.float32)

        cat_logits, cross_k, cross_v = self.encode_batch(images)
        cat_probs = _softmax_last(cat_logits)
        steps = min(int(max_steps), self.max_len)

        out_ids: list[list[int]] = [[] for _ in range(bsz)]
        out_probs: list[list[float]] = [[] for _ in range(bsz)]
        out_runner: list[list[tuple[int, float]]] = [[] for _ in range(bsz)]
        if steps <= 0:
            return out_ids, out_probs, out_runner, cat_probs

        past_k = np.zeros((self.n_layers, bsz, self.n_heads, 0, self.head_dim), dtype=np.float32)
        past_v = np.zeros((self.n_layers, bsz, self.n_heads, 0, self.head_dim), dtype=np.float32)
        cur_tok = np.full((bsz, 1), BOS_ID, dtype=np.int64)
        active_idx: list[int] = list(range(bsz))
        inv_temp = np.float32(1.0 / self.temperature)

        for step in range(steps):
            pos_arr = np.array([step], dtype=np.int64)
            logits, past_k, past_v = self.decoder_sess.run(
                ["logits", "present_k", "present_v"],
                {
                    "tok_id": cur_tok,
                    "pos": pos_arr,
                    "cross_k": cross_k,
                    "cross_v": cross_v,
                    "past_k": past_k,
                    "past_v": past_v,
                },
            )
            probs = _softmax_last(logits * inv_temp)
            # Extract top-2 ids and probs per active item deterministically.
            part = np.argpartition(-probs, 2, axis=-1)[:, :2]
            rows = np.arange(probs.shape[0])[:, None]
            part_probs = probs[rows, part]
            swap = part_probs[:, 1] > part_probs[:, 0]
            top1_i = np.where(swap, part[:, 1], part[:, 0])
            top2_i = np.where(swap, part[:, 0], part[:, 1])
            top1_p = np.where(swap, part_probs[:, 1], part_probs[:, 0])
            top2_p = np.where(swap, part_probs[:, 0], part_probs[:, 1])

            keep_local: list[int] = []
            for local_i, orig_b in enumerate(active_idx):
                tid = int(top1_i[local_i])
                if tid != EOS_ID:
                    out_ids[orig_b].append(tid)
                    out_probs[orig_b].append(float(top1_p[local_i]))
                    out_runner[orig_b].append((int(top2_i[local_i]), float(top2_p[local_i])))
                    keep_local.append(local_i)

            if not keep_local or step + 1 >= steps:
                break

            if len(keep_local) < len(active_idx):
                keep_arr = np.asarray(keep_local, dtype=np.int64)
                cur_tok = top1_i[keep_arr].astype(np.int64)[:, None]
                past_k = np.ascontiguousarray(past_k[:, keep_arr])
                past_v = np.ascontiguousarray(past_v[:, keep_arr])
                cross_k = np.ascontiguousarray(cross_k[:, keep_arr])
                cross_v = np.ascontiguousarray(cross_v[:, keep_arr])
                active_idx = [active_idx[k] for k in keep_local]
            else:
                cur_tok = top1_i.astype(np.int64)[:, None]

        return out_ids, out_probs, out_runner, cat_probs

    def predict_batch(
        self,
        crops: Sequence[Image.Image],
        batch_size: int = 32,
        max_steps: int = 64,
        *,
        return_runner_ups: bool = True,
    ) -> list[CellPrediction]:
        """Recognize cell crops on CPU with calibrated per-cell and per-char confidences."""
        if not crops:
            return []
        results: list[CellPrediction] = []
        bs = max(1, int(batch_size))
        for start in range(0, len(crops), bs):
            chunk = crops[start : start + bs]
            batch = prepare_cell_batch_numpy(
                chunk,
                target_h=self.img_h,
                max_w=self.img_w,
                normalize=self.normalized_input,
            )
            ids_b, probs_b, run_b, cat_np = self.greedy_decode_batch(batch, max_steps=max_steps)

            for i in range(len(chunk)):
                txt = self.tokenizer.decode(ids_b[i]).strip()
                cprobs = probs_b[i]
                if cprobs:
                    seq_conf = float(
                        math.exp(sum(math.log(max(1e-6, p)) for p in cprobs) / len(cprobs))
                    )
                    min_conf = float(min(cprobs))
                else:
                    seq_conf = float(cat_np[i, self._blank_cat_idx])
                    min_conf = seq_conf
                runners = (
                    [(self.tokenizer.char_of(rid), round(rp, 4)) for rid, rp in run_b[i]]
                    if return_runner_ups
                    else []
                )
                cat_idx = int(np.argmax(cat_np[i]))
                key_prob = float(cat_np[i, self._key_cat_idx])
                results.append(
                    CellPrediction(
                        text=txt,
                        confidence=round(seq_conf, 4),
                        min_char_conf=round(min_conf, 4),
                        char_confs=[round(p, 4) for p in cprobs],
                        runner_ups=runners,
                        category=self.categories[cat_idx],
                        has_key_prob=round(key_prob, 4),
                    )
                )
        return results

    def read_cells(
        self,
        crops: Sequence[Image.Image],
        batch_size: int = 32,
        max_steps: int = 64,
        *,
        return_runner_ups: bool = True,
    ) -> list[CellPrediction]:
        """Alias for ``predict_batch``."""
        return self.predict_batch(
            crops,
            batch_size=batch_size,
            max_steps=max_steps,
            return_runner_ups=return_runner_ups,
        )

    def read_batch(
        self,
        crops: Sequence[Image.Image],
        batch_size: int = 32,
        max_steps: int = 64,
        *,
        return_runner_ups: bool = True,
    ) -> list[CellPrediction]:
        """Alias for ``predict_batch``."""
        return self.predict_batch(
            crops,
            batch_size=batch_size,
            max_steps=max_steps,
            return_runner_ups=return_runner_ups,
        )


# ---------------------------------------------------------------------------
# Pure-NumPy / OpenCV Scan Quality Assessment & Geometric Rectification
# ---------------------------------------------------------------------------


@dataclass
class ScanQuality:
    illum_std: float
    bg_median: float
    color_cast: float
    sharpness: float
    dark_border: float
    skew_deg: float
    degradation_score: float
    needs_restore: bool
    needs_rectify: bool


def _u8_hist_quantile(hist: np.ndarray, total: float, q: float) -> float:
    if total <= 0:
        return 0.0
    cdf = np.cumsum(hist)
    return float(min(255, int(np.searchsorted(cdf, total * q))))


def estimate_skew_deg(gray: np.ndarray, max_angle: float = 8.0) -> float:
    """Projection-variance fine text-line skew estimator."""
    import cv2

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


def assess_scan_quality(img: Image.Image | np.ndarray) -> ScanQuality:
    """Assess illumination, contrast, border, and skew without importing PyTorch."""
    import cv2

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

    gh, gw = gray.shape
    k = max(15, (min(gh, gw) // 22) | 1)
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    sh, sw = bg.shape
    inner = bg[int(sh * 0.05) : int(sh * 0.95), int(sw * 0.05) : int(sw * 0.95)]
    illum_std = float(cv2.meanStdDev(inner)[1][0, 0] / 255.0)
    bg_hist = cv2.calcHist([inner], [0], None, [256], [0, 256]).ravel()
    bg_median = float(_u8_hist_quantile(bg_hist, float(inner.size), 0.5) / 255.0)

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

    bw = max(2, int(min(sh, sw) * 0.02))
    border_px = np.concatenate(
        [gray[:bw, :].ravel(), gray[-bw:, :].ravel(), gray[:, :bw].ravel(), gray[:, -bw:].ravel()]
    )
    dark_border = float((border_px < 110).mean())

    lap = cv2.Laplacian(gray, cv2.CV_32F)
    sharpness = float(cv2.meanStdDev(lap)[1][0, 0] / 40.0)
    skew_deg = estimate_skew_deg(gray)

    score = (
        max(0.0, (illum_std - 0.045) * 4.0)
        + max(0.0, (0.82 - bg_median) * 2.2)
        + max(0.0, (color_cast - 0.06) * 2.5)
        + max(0.0, (0.65 - min(1.0, sharpness)) * 0.8)
    )
    return ScanQuality(
        illum_std=round(illum_std, 4),
        bg_median=round(bg_median, 4),
        color_cast=round(color_cast, 4),
        sharpness=round(sharpness, 4),
        dark_border=round(dark_border, 4),
        skew_deg=round(skew_deg, 2),
        degradation_score=round(float(score), 4),
        needs_restore=bool(score >= 0.42),
        needs_rectify=bool(dark_border >= 0.45 or abs(skew_deg) >= 1.2),
    )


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
    """Correct perspective page borders and fine skew without PyTorch."""
    import cv2

    arr = np.array(img.convert("RGB"), dtype=np.uint8)
    h, w = arr.shape[:2]
    q = quality or assess_scan_quality(arr)
    info: dict[str, Any] = {"applied": [], "H_fwd": None, "H_inv": None}

    if not q.needs_rectify:
        return img, info

    H_total = np.eye(3, dtype=np.float64)

    if q.dark_border >= 0.45:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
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
                    center = src.mean(axis=0, keepdims=True)
                    src = np.clip(center + (src - center) * 1.01, [0, 0], [w - 1, h - 1]).astype(np.float32)

                    quad_mask = np.zeros((h, w), dtype=np.uint8)
                    cv2.fillConvexPoly(quad_mask, np.round(src).astype(np.int32), 255)
                    bg_loc = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=11.0)
                    stroke = ((bg_loc - gray.astype(np.float32)) > 16.0).astype(np.uint8)
                    bm_y, bm_x = max(4, int(h * 0.02)), max(4, int(w * 0.02))
                    stroke[:bm_y, :] = 0
                    stroke[-bm_y:, :] = 0
                    stroke[:, :bm_x] = 0
                    stroke[:, -bm_x:] = 0
                    total_stroke = int(stroke.sum())
                    outside_stroke = int(stroke[quad_mask == 0].sum())
                    if outside_stroke / max(1, total_stroke) < 0.008:
                        dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
                        Hp = cv2.getPerspectiveTransform(src, dst)
                        arr = cv2.warpPerspective(
                            arr, Hp, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
                        )
                        H_total = Hp @ H_total
                        info["applied"].append("perspective_quad")

    gray2 = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    ang = estimate_skew_deg(gray2)
    if 0.7 <= abs(ang) <= 8.0:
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
# OnnxRestorer
# ---------------------------------------------------------------------------


class OnnxRestorer:
    """Zero-PyTorch CPU ONNX Runtime document restorer matching ``DigaRestorer``."""

    def __init__(
        self,
        model_dir: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
    ):
        root_dir, explicit_onnx = _resolve_model_dir(model_dir, "diga_restore")
        self.model_dir = root_dir
        self.meta: dict[str, Any] = {}
        self.padder_size = 16
        self.sess: ort.InferenceSession | None = None
        self.model_path: Path | None = None

        meta_path = root_dir / "meta.json"
        if meta_path.exists():
            self.meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.padder_size = int(self.meta.get("padder_size", 16))

        if explicit_onnx is not None:
            model_path = explicit_onnx
        else:
            chosen = variant or str(self.meta.get("variant", "fp32"))
            variants = self.meta.get("variants") or {}
            if chosen in variants:
                model_name = str(variants[chosen])
            else:
                model_name = str(self.meta.get("model_file", "model.onnx"))
            model_path = root_dir / model_name

        if model_path.exists():
            self.model_path = model_path
            self.sess = _make_cpu_session(model_path, num_threads=num_threads)
        elif model_dir is not None:
            raise FileNotFoundError(f"ONNX restore model not found at {model_path}")

    @classmethod
    def load(
        cls,
        checkpoint: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
    ) -> OnnxRestorer:
        """Load an ``OnnxRestorer`` from a model directory, .onnx file, or sibling checkpoint."""
        return cls(model_dir=checkpoint, variant=variant, num_threads=num_threads)

    def restore_tensor(self, x: np.ndarray) -> np.ndarray:
        """Run ``DigaRestoreNet`` ONNX graph on a ``[B, 3, H, W]`` float32 array in ``[0, 1]``."""
        if self.sess is None:
            raise RuntimeError("OnnxRestorer has no loaded ONNX model")
        inp = np.ascontiguousarray(x, dtype=np.float32)
        _, _, h, w = inp.shape
        pad_h = max(0, self.padder_size - h)
        pad_w = max(0, self.padder_size - w)
        if pad_h or pad_w:
            inp = np.ascontiguousarray(
                np.pad(inp, ((0, 0), (0, 0), (0, pad_h), (0, pad_w)), mode="edge")
            )
        out = self.sess.run(["restored"], {"image": inp})[0]
        if pad_h or pad_w:
            out = out[:, :, :h, :w]
        return np.clip(out, 0.0, 1.0)

    def restore_image(
        self,
        img: Image.Image,
        *,
        tile_size: int = 1024,
        overlap: int = 128,
        tile_batch: int = 1,
        force: bool = False,
        rectify: bool = True,
    ) -> tuple[Image.Image, dict[str, Any]]:
        """Restore a page image adaptively on CPU (skips clean scans unless ``force=True``)."""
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

        if self.sess is None or (not force and not q.needs_restore):
            return work, meta

        arr = np.asarray(work, dtype=np.float32) / np.float32(255.0)
        h, w, _ = arr.shape
        x = np.ascontiguousarray(arr.transpose(2, 0, 1)[None, :, :, :])

        if h <= tile_size and w <= tile_size:
            out = self.restore_tensor(x)
        else:
            out = self._tiled_forward(x, tile_size=tile_size, overlap=overlap, tile_batch=tile_batch)

        out_np = np.clip(out[0].transpose(1, 2, 0) * 255.0, 0.0, 255.0).astype(np.uint8)
        meta["restored"] = True
        return Image.fromarray(out_np), meta

    def _tiled_forward(
        self,
        x: np.ndarray,
        tile_size: int,
        overlap: int,
        tile_batch: int = 1,
    ) -> np.ndarray:
        _, _, h, w = x.shape
        stride = max(1, int(tile_size) - int(overlap))
        acc = np.zeros_like(x, dtype=np.float32)
        wsum = np.zeros((1, 1, h, w), dtype=np.float32)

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

        wy = (
            np.maximum(np.hanning(ph).astype(np.float32), 0.05)
            if len(ys) > 1
            else np.ones(ph, dtype=np.float32)
        )
        wx = (
            np.maximum(np.hanning(pw).astype(np.float32), 0.05)
            if len(xs) > 1
            else np.ones(pw, dtype=np.float32)
        )
        w_tile = (wy[:, None] * wx[None, :])[None, None, :, :]

        batch_sz = max(1, int(tile_batch))
        for start in range(0, len(coords), batch_sz):
            chunk = coords[start : start + batch_sz]
            patches = np.concatenate(
                [x[:, :, y0:y1, x0:x1] for y0, y1, x0, x1 in chunk],
                axis=0,
            )
            preds = self.restore_tensor(patches)
            for idx, (y0, y1, x0, x1) in enumerate(chunk):
                acc[:, :, y0:y1, x0:x1] += preds[idx : idx + 1] * w_tile
                wsum[:, :, y0:y1, x0:x1] += w_tile

        return np.clip(acc / np.maximum(wsum, 1e-6), 0.0, 1.0)


# ---------------------------------------------------------------------------
# OnnxLayoutDetector
# ---------------------------------------------------------------------------


def _sigmoid(x: np.ndarray) -> np.ndarray:
    x32 = np.clip(x.astype(np.float32, copy=False), -60.0, 60.0)
    return (1.0 / (1.0 + np.exp(-x32))).astype(np.float32, copy=False)


def prepare_layout_batch_numpy(
    imgs: Sequence[Image.Image],
    input_size: int = 1024,
    *,
    normalize: bool = True,
) -> np.ndarray:
    """Preprocess page images into a contiguous ``[B, 3, S, S]`` float32 NumPy batch."""
    n = len(imgs)
    size = int(input_size)
    if n == 0:
        return np.empty((0, 3, size, size), dtype=np.float32)

    from .layout import preprocess_layout_image

    out = np.empty((n, 3, size, size), dtype=np.float32)
    lut = _U8_TO_NORM if normalize else None
    for i, im in enumerate(imgs):
        arr_u8 = preprocess_layout_image(im, input_size=size)
        if lut is not None:
            out[i, 0] = lut[0, arr_u8[:, :, 0]]
            out[i, 1] = lut[1, arr_u8[:, :, 1]]
            out[i, 2] = lut[2, arr_u8[:, :, 2]]
        else:
            out[i, 0] = _U8_TO_F32[arr_u8[:, :, 0]]
            out[i, 1] = _U8_TO_F32[arr_u8[:, :, 1]]
            out[i, 2] = _U8_TO_F32[arr_u8[:, :, 2]]
    return out


class OnnxLayoutDetector:
    """Zero-PyTorch CPU ONNX Runtime layout detector matching ``DigaLayoutDetector``."""

    def __init__(
        self,
        model_dir: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
        input_size: int | None = None,
        core_thresh: float = 0.45,
        sem_thresh: float = 0.40,
        line_thresh: float = 0.40,
        unclip_alpha: float | None = None,
    ):
        from .layout import LAYOUT_CLASSES

        root_dir, explicit_onnx = _resolve_model_dir(model_dir, "diga_layout")
        self.model_dir = root_dir
        self.meta: dict[str, Any] = {}
        meta_path = root_dir / "meta.json"
        if meta_path.exists():
            self.meta = json.loads(meta_path.read_text(encoding="utf-8"))

        chosen = variant or str(self.meta.get("variant", "fp32"))
        if explicit_onnx is not None:
            model_path = explicit_onnx
        else:
            variants = self.meta.get("variants") or {}
            if chosen in variants:
                model_name = str(variants[chosen])
            elif chosen == "int8":
                model_name = "model_int8.onnx"
            else:
                model_name = str(self.meta.get("model_file", "model.onnx"))
            model_path = root_dir / model_name

        if not model_path.exists():
            raise FileNotFoundError(f"ONNX layout model not found at {model_path}")

        self.variant = chosen
        self.model_path = model_path
        self.sess = _make_cpu_session(model_path, num_threads=num_threads)

        self.classes: tuple[str, ...] = tuple(self.meta.get("classes") or LAYOUT_CLASSES)
        self.input_size: int = int(input_size or self.meta.get("input_size", 1024))
        self.normalized_input: bool = bool(self.meta.get("normalized_input", True))
        self.core_thresh = float(core_thresh)
        self.sem_thresh = float(sem_thresh)
        self.line_thresh = float(line_thresh)
        self.unclip_alpha = float(
            unclip_alpha
            if unclip_alpha is not None
            else self.meta.get("line_unclip_alpha", 0.40)
        )

    @classmethod
    def load(
        cls,
        checkpoint: Path | str | None = None,
        *,
        variant: str | None = None,
        num_threads: int | None = None,
        **kwargs: Any,
    ) -> OnnxLayoutDetector:
        """Load an ``OnnxLayoutDetector`` from a directory, .onnx file, or sibling checkpoint."""
        return cls(model_dir=checkpoint, variant=variant, num_threads=num_threads, **kwargs)

    def detect(
        self, img: Image.Image, input_size: int | None = None
    ) -> LayoutResult:
        """Detect regions and text-line polygons on a single page image."""
        return self.detect_batch([img], input_size=input_size, batch_size=1)[0]

    def detect_batch(
        self,
        imgs: Sequence[Image.Image],
        input_size: int | None = None,
        batch_size: int = 4,
    ) -> list[LayoutResult]:
        """Detect regions and text-line polygons on a batch of page images on CPU."""
        if not imgs:
            return []
        from .layout import LayoutResult, decode_lines, decode_regions

        size = int(input_size or self.input_size)
        results: list[LayoutResult] = []
        bs = max(1, int(batch_size))

        for start in range(0, len(imgs), bs):
            chunk = imgs[start : start + bs]
            t0 = time.perf_counter()
            sizes = [(im.width, im.height) for im in chunk]
            batch = prepare_layout_batch_numpy(
                chunk,
                input_size=size,
                normalize=self.normalized_input,
            )
            sem_logits, core_logits, line_logits = self.sess.run(
                ["region_sem_logits", "region_core_logits", "line_prob_logits"],
                {"images": np.ascontiguousarray(batch, dtype=np.float32)},
            )
            sem_np = _sigmoid(sem_logits)
            core_np = _sigmoid(core_logits)
            line_np = _sigmoid(line_logits)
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
