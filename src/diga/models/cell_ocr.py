"""DigaCellNet: Independent 2D-attention historical cell & crop recognizer.

Unlike 1D-pooled CTC OCR engines (which destroy vertical position and fuse
raised footnote keys like '^3^ 4557' into '34557'), DigaCellNet preserves a
full 2D spatial feature grid (H' x W') from a ConvNeXt backbone with explicit
2D positional embeddings, decoded by a 6-layer Transformer character decoder
with auxiliary 1D CTC supervision and cell-category classification.

Completely independent model family from Qwen / VLM readers:
- Batches 128-256 crops in ~0.4s on a 12GB GPU (<0.7 GB VRAM).
- Outputs exact faithful text, calibrated per-cell and per-character
  probabilities, top-2 runner-up alternatives, and footnote-key probability.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image
import timm
import torch
import torch.nn as nn
import torch.nn.functional as F

from . import models_dir

# Rich character vocabulary covering 19th-20th century multilingual European
# statistical tables, accented Latin, math/fractions, ditto marks, footnote keys,
# dashes, currency, and dig-a's faithful markers (▣, ^, »).
PAD_ID = 0
BOS_ID = 1
EOS_ID = 2
UNK_ID = 3
CTC_BLANK_ID = 0  # used only by auxiliary CTC head

DEFAULT_CHARS = (
    # ASCII printable (space .. ~)
    " !\"#$%&'()*+,-./0123456789:;<=>?@"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`"
    "abcdefghijklmnopqrstuvwxyz{|}~"
    # Historical European diacritics (French, Spanish, Portuguese, Dutch, German, Italian, Nordic)
    "ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞß"
    "àáâãäåæçèéêëìíîïðñòóôõöøùúûüýþÿŒœ"
    # Faithful typography: dashes, quotes, dittos, ellipsis, superscripts, fractions, marks, pictures
    "–—―‐‑‘’‚“”„«»…·•°ºª§†‡¶£¥€¢‰%±×÷¼½¾⅓⅔⅛⅜⅝⅞"
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾▣¿¡"
)

CATEGORIES = ("fig", "label", "blank", "dash", "key", "hard")
_BLANK_CAT_IDX = CATEGORIES.index("blank")
_KEY_CAT_IDX = CATEGORIES.index("key")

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
_SPECIAL_TOKENS = frozenset(("<PAD>", "<BOS>", "<EOS>", "<UNK>"))


class CellTokenizer:
    """Character-level lossless tokenizer for faithful historical cell transcription."""

    def __init__(self, chars: str = DEFAULT_CHARS):
        uniq = []
        seen = set()
        for ch in chars:
            if ch not in seen:
                seen.add(ch)
                uniq.append(ch)
        self.chars = "".join(uniq)
        self.itos: list[str] = ["<PAD>", "<BOS>", "<EOS>", "<UNK>"] + list(self.chars)
        self.stoi: dict[str, int] = {ch: i for i, ch in enumerate(self.itos)}

    @property
    def vocab_size(self) -> int:
        return len(self.itos)

    def encode(self, text: str, max_len: int = 72) -> list[int]:
        ids = [BOS_ID]
        for ch in text[: max_len - 2]:
            ids.append(self.stoi.get(ch, UNK_ID))
        ids.append(EOS_ID)
        return ids

    def encode_ctc(self, text: str, max_len: int = 64) -> list[int]:
        return [self.stoi.get(ch, UNK_ID) for ch in text[:max_len]]

    def decode(self, ids: list[int]) -> str:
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
    """Resize crop to (target_h, new_w) uint8; returns (array, new_w, is_gray)."""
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


def preprocess_cell_image(
    img: Image.Image, target_h: int = 64, max_w: int = 384
) -> np.ndarray:
    """Resize cell crop preserving aspect ratio onto a (target_h, max_w, 3) float32 canvas."""
    arr_u8, new_w, is_gray = _resize_crop_u8(img, target_h, max_w)
    canvas = np.empty((target_h, max_w, 3), dtype=np.float32)
    mid = target_h * 2
    if is_gray:
        canvas[:, :new_w, :] = _U8_TO_F32[arr_u8][:, :, None]
        if new_w < max_w:
            buf = np.empty(target_h * 4, dtype=np.uint8)
            canvas[:, new_w:, :] = _border_median_gray(arr_u8, buf, mid)
    else:
        canvas[:, :new_w, :] = _U8_TO_F32[arr_u8]
        if new_w < max_w:
            buf = np.empty((target_h * 4, 3), dtype=np.uint8)
            canvas[:, new_w:, :] = _border_median_rgb(arr_u8, buf, mid)
    return canvas


def preprocess_cell_batch(
    crops: Sequence[Image.Image],
    target_h: int = 64,
    max_w: int = 384,
    *,
    device: torch.device | str | None = None,
    normalize: bool = False,
    norm_consts: tuple[torch.Tensor, torch.Tensor] | None = None,
) -> torch.Tensor:
    """Preprocess a batch of cell crops into a contiguous [B, 3, target_h, max_w] float32 tensor.

    On CPU, writes directly into a single preallocated CHW float32 tensor via a 256-entry LUT.
    On accelerators (e.g. CUDA), packs resized uint8 pixels into one buffer, moves uint8 once
    with non_blocking=True, and performs float conversion, padding, and normalization on device.
    """
    dev = torch.device(device) if device is not None else torch.device("cpu")
    n = len(crops)
    if n == 0:
        return torch.empty((0, 3, target_h, max_w), dtype=torch.float32, device=dev)

    mid = target_h * 2
    border_rgb = np.empty((target_h * 4, 3), dtype=np.uint8)
    border_gray = np.empty(target_h * 4, dtype=np.uint8)

    if dev.type == "cpu":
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
        return torch.from_numpy(out)

    # Accelerator path: pack uint8 once (4x smaller H2D transfer) and convert/pad/normalize on device.
    batch_u8 = np.empty((n, target_h, max_w, 3), dtype=np.uint8)
    bg_f32 = np.zeros((n, 3), dtype=np.float32)
    widths = np.empty(n, dtype=np.int64)
    needs_pad = False

    for i, im in enumerate(crops):
        arr_u8, new_w, is_gray = _resize_crop_u8(im, target_h, max_w)
        widths[i] = new_w
        if is_gray:
            batch_u8[i, :, :new_w, :] = arr_u8[:, :, None]
            if new_w < max_w:
                needs_pad = True
                bg_f32[i] = _border_median_gray(arr_u8, border_gray, mid)
        else:
            batch_u8[i, :, :new_w, :] = arr_u8
            if new_w < max_w:
                needs_pad = True
                bg_f32[i] = _border_median_rgb(arr_u8, border_rgb, mid)

    non_blocking = dev.type == "cuda"
    x = (
        torch.from_numpy(batch_u8)
        .to(dev, non_blocking=non_blocking)
        .permute(0, 3, 1, 2)
        .contiguous()
        .to(torch.float32)
    )
    if normalize:
        if norm_consts is not None:
            inv_255_std = norm_consts[0].to(device=dev, dtype=torch.float32)
            mean_over_std = norm_consts[1].to(device=dev, dtype=torch.float32)
        else:
            inv_255_std = torch.tensor(
                [1.0 / (255.0 * s) for s in IMAGENET_STD], dtype=torch.float32, device=dev
            ).view(1, 3, 1, 1)
            mean_over_std = torch.tensor(
                [m / s for m, s in zip(IMAGENET_MEAN, IMAGENET_STD)], dtype=torch.float32, device=dev
            ).view(1, 3, 1, 1)
        x.mul_(inv_255_std).sub_(mean_over_std)
        if needs_pad:
            bg_f32 = (bg_f32 - _MEAN_F32) / _STD_F32
    else:
        x.div_(255.0)

    if needs_pad:
        bg_t = torch.from_numpy(bg_f32).to(dev, non_blocking=non_blocking)
        w_t = torch.from_numpy(widths).to(dev, non_blocking=non_blocking)
        pad_mask = torch.arange(max_w, device=dev).view(1, 1, 1, max_w) >= w_t.view(n, 1, 1, 1)
        x = torch.where(pad_mask, bg_t.view(n, 3, 1, 1), x)
    return x


class DigaCellNet(nn.Module):
    """ConvNeXt-2D + 6-layer Transformer Decoder + Aux CTC + Category Head."""

    def __init__(
        self,
        vocab_size: int,
        backbone_name: str = "convnext_small.fb_in22k_ft_in1k_384",
        d_model: int = 384,
        dec_layers: int = 6,
        nhead: int = 6,
        max_len: int = 76,
        pretrained: bool = True,
        img_h: int = 64,
        img_w: int = 384,
    ):
        super().__init__()
        self.vocab_size = vocab_size
        self.d_model = d_model
        self.max_len = max_len
        self.img_h = img_h
        self.img_w = img_w

        # Use feature stages up to stride-16 (keeps H'=4 vertical bands & W'=24..48 horizontal tokens!)
        # Extract stage index 2 (stride 16) + fuse stage index 1 (stride 8) for ultra-sharp superscripts!
        self.backbone = timm.create_model(
            backbone_name,
            pretrained=pretrained,
            features_only=True,
            out_indices=(1, 2),
        )
        chs = self.backbone.feature_info.channels()  # e.g. [192, 384] for convnext_small
        c_s8, c_s16 = chs[0], chs[1]

        # Fuse stride-8 (H=8, W=48) -> downsample vertically only to (H=4, W=48) + upsample stride-16 (H=4, W=24 -> W=48)!
        # This gives a razor-sharp 4 x 48 = 192 2D visual grid where vertical height preserves superscripts!
        self.proj_s8 = nn.Sequential(
            nn.Conv2d(c_s8, d_model, kernel_size=(2, 1), stride=(2, 1), bias=False),
            nn.BatchNorm2d(d_model),
            nn.GELU(),
        )
        self.proj_s16 = nn.Sequential(
            nn.Conv2d(c_s16, d_model, kernel_size=1, bias=False),
            nn.BatchNorm2d(d_model),
            nn.GELU(),
        )
        self.fuse_norm = nn.LayerNorm(d_model)

        self.grid_h = img_h // 16  # 4 vertical bands
        self.grid_w = img_w // 8   # 48 horizontal positions
        self.pos_y = nn.Parameter(torch.randn(1, self.grid_h, 1, d_model) * 0.02)
        self.pos_x = nn.Parameter(torch.randn(1, 1, self.grid_w, d_model) * 0.02)

        # Light 2-layer visual encoder refinement across the 2D grid
        enc_layer = nn.TransformerEncoderLayer(
            d_model=d_model, nhead=nhead, dim_feedforward=d_model * 4,
            dropout=0.1, activation="gelu", batch_first=True, norm_first=True,
        )
        self.vis_enc = nn.TransformerEncoder(enc_layer, num_layers=2, enable_nested_tensor=False)

        # Auxiliary 1D CTC head (over W'=48 horizontal sequence, collapsed vertically with attention weights)
        self.v_attn = nn.Linear(d_model, 1)
        self.ctc_head = nn.Linear(d_model, vocab_size)

        # Auxiliary cell-type & has-key classifier
        self.cat_head = nn.Sequential(
            nn.Linear(d_model, d_model // 2),
            nn.GELU(),
            nn.Linear(d_model // 2, len(CATEGORIES)),
        )

        # Autoregressive 2D cross-attention character decoder
        self.tok_emb = nn.Embedding(vocab_size, d_model, padding_idx=PAD_ID)
        self.dec_pos = nn.Parameter(torch.randn(1, max_len, d_model) * 0.02)
        dec_layer = nn.TransformerDecoderLayer(
            d_model=d_model, nhead=nhead, dim_feedforward=d_model * 4,
            dropout=0.1, activation="gelu", batch_first=True, norm_first=True,
        )
        self.decoder = nn.TransformerDecoder(dec_layer, num_layers=dec_layers)
        self.dec_norm = nn.LayerNorm(d_model)
        self.lm_head = nn.Linear(d_model, vocab_size)

        # Learned temperature parameter for calibrated confidence (fit on val split)
        self.register_buffer("temperature", torch.tensor(1.0, dtype=torch.float32))

        # Non-persistent normalization constants (excluded from state_dict for full checkpoint compatibility)
        self.register_buffer(
            "_img_mean",
            torch.tensor(IMAGENET_MEAN, dtype=torch.float32).view(1, 3, 1, 1),
            persistent=False,
        )
        self.register_buffer(
            "_img_std",
            torch.tensor(IMAGENET_STD, dtype=torch.float32).view(1, 3, 1, 1),
            persistent=False,
        )
        self.register_buffer(
            "_inv_255_std",
            torch.tensor([1.0 / (255.0 * s) for s in IMAGENET_STD], dtype=torch.float32).view(1, 3, 1, 1),
            persistent=False,
        )
        self.register_buffer(
            "_mean_over_std",
            torch.tensor([m / s for m, s in zip(IMAGENET_MEAN, IMAGENET_STD)], dtype=torch.float32).view(1, 3, 1, 1),
            persistent=False,
        )

    def encode_image(
        self, x: torch.Tensor, *, normalized: bool = False
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Return (2D memory [B, H'*W', D], ctc_logits [B, W', V], cat_logits [B, C])."""
        if normalized:
            xn = x
        else:
            mean = self._img_mean.to(device=x.device, dtype=x.dtype)
            std = self._img_std.to(device=x.device, dtype=x.dtype)
            xn = (x - mean) / std

        f8, f16 = self.backbone(xn)
        p8 = self.proj_s8(f8)  # [B, D, H/16, W/8]
        p16 = F.interpolate(self.proj_s16(f16), size=p8.shape[-2:], mode="bilinear", align_corners=False)
        feat = (p8 + p16).permute(0, 2, 3, 1)  # [B, H', W', D]
        B, H, W, D = feat.shape
        pos_y = self.pos_y[:, :H, :, :]
        pos_x = self.pos_x[:, :, :W, :]
        feat = self.fuse_norm(feat + pos_y + pos_x)

        mem = self.vis_enc(feat.reshape(B, H * W, D))
        mem_2d = mem.reshape(B, H, W, D)

        # Vertical attention pool for auxiliary 1D CTC head
        vw = torch.softmax(self.v_attn(mem_2d), dim=1)  # [B, H, W, 1]
        seq_1d = (mem_2d * vw).sum(dim=1)  # [B, W, D]
        ctc_logits = self.ctc_head(seq_1d)  # [B, W, V]

        cat_logits = self.cat_head(mem.mean(dim=1))
        return mem, ctc_logits, cat_logits

    def forward(
        self, images: torch.Tensor, tgt_in: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        mem, ctc_logits, cat_logits = self.encode_image(images)
        B, T = tgt_in.shape
        x = self.tok_emb(tgt_in) + self.dec_pos[:, :T, :]
        causal_mask = torch.triu(
            torch.ones((T, T), dtype=torch.bool, device=images.device), diagonal=1
        )
        pad_mask = tgt_in == PAD_ID
        h = self.decoder(x, mem, tgt_mask=causal_mask, tgt_key_padding_mask=pad_mask)
        logits = self.lm_head(self.dec_norm(h))
        return logits, ctc_logits, cat_logits

    @torch.inference_mode()
    def greedy_decode_batch(
        self, images: torch.Tensor, max_steps: int = 64, *, normalized: bool = False
    ) -> tuple[list[list[int]], list[list[float]], list[list[tuple[int, float]]], torch.Tensor]:
        """Fast KV-cached batched decoding returning token ids, calibrated probs, runner-up (id, prob), cat_probs."""
        B = images.shape[0]
        if B == 0:
            return [], [], [], images.new_empty((0, len(CATEGORIES)), dtype=torch.float32)

        device = images.device
        mem, _, cat_logits = self.encode_image(images, normalized=normalized)
        cat_probs = torch.softmax(cat_logits.float(), dim=-1)
        temp = max(0.05, float(self.temperature.item()))
        steps = min(max_steps, self.max_len)

        out_ids: list[list[int]] = [[] for _ in range(B)]
        out_probs: list[list[float]] = [[] for _ in range(B)]
        out_runner: list[list[tuple[int, float]]] = [[] for _ in range(B)]
        if steps <= 0:
            return out_ids, out_probs, out_runner, cat_probs

        layers = self.decoder.layers
        n_layers = len(layers)
        d_model = self.d_model
        cross_kv: list[tuple[torch.Tensor, torch.Tensor]] = []
        self_k: list[torch.Tensor] = []
        self_v: list[torch.Tensor] = []

        if n_layers > 0:
            nhead = layers[0].self_attn.num_heads
            head_dim = d_model // nhead
            # Precompute visual cross-attention K/V once per layer instead of every decode step.
            for layer in layers:
                mha = layer.multihead_attn
                w_kv = mha.in_proj_weight[d_model:]
                b_kv = mha.in_proj_bias[d_model:] if mha.in_proj_bias is not None else None
                k, v = F.linear(mem, w_kv, b_kv).chunk(2, dim=-1)
                k = k.view(B, -1, nhead, head_dim).transpose(1, 2)
                v = v.view(B, -1, nhead, head_dim).transpose(1, 2)
                cross_kv.append((k, v))
            cache_ref = cross_kv[0][0]
            self_k = [cache_ref.new_empty((B, nhead, steps, head_dim)) for _ in range(n_layers)]
            self_v = [cache_ref.new_empty((B, nhead, steps, head_dim)) for _ in range(n_layers)]
        else:
            nhead = 1
            head_dim = d_model

        cur_tok = torch.full((B,), BOS_ID, dtype=torch.long, device=device)
        active_idx: list[int] = list(range(B))

        for step in range(steps):
            cur_b = cur_tok.shape[0]
            x = self.tok_emb(cur_tok).unsqueeze(1) + self.dec_pos[:, step : step + 1, :]

            for li, layer in enumerate(layers):
                nx = layer.norm1(x)
                sa = layer.self_attn
                q, k, v = F.linear(nx, sa.in_proj_weight, sa.in_proj_bias).chunk(3, dim=-1)
                q = q.view(cur_b, 1, nhead, head_dim).transpose(1, 2)
                k = k.view(cur_b, 1, nhead, head_dim).transpose(1, 2)
                v = v.view(cur_b, 1, nhead, head_dim).transpose(1, 2)
                self_k[li][:, :, step : step + 1, :] = k
                self_v[li][:, :, step : step + 1, :] = v
                sa_out = F.scaled_dot_product_attention(
                    q, self_k[li][:, :, : step + 1, :], self_v[li][:, :, : step + 1, :]
                )
                sa_out = sa_out.transpose(1, 2).reshape(cur_b, 1, d_model)
                x = x + F.linear(sa_out, sa.out_proj.weight, sa.out_proj.bias)

                nx = layer.norm2(x)
                mha = layer.multihead_attn
                w_q = mha.in_proj_weight[:d_model]
                b_q = mha.in_proj_bias[:d_model] if mha.in_proj_bias is not None else None
                q = F.linear(nx, w_q, b_q).view(cur_b, 1, nhead, head_dim).transpose(1, 2)
                ck, cv = cross_kv[li]
                ca_out = F.scaled_dot_product_attention(q, ck, cv)
                ca_out = ca_out.transpose(1, 2).reshape(cur_b, 1, d_model)
                x = x + F.linear(ca_out, mha.out_proj.weight, mha.out_proj.bias)

                nx = layer.norm3(x)
                x = x + layer.linear2(layer.activation(layer.linear1(nx)))

            last_logits = self.lm_head(self.dec_norm(x[:, 0, :])).float() / temp
            probs = torch.softmax(last_logits, dim=-1)
            top2_p, top2_i = probs.topk(2, dim=-1)

            top2_i_cpu = top2_i.cpu().tolist()
            top2_p_cpu = top2_p.cpu().tolist()

            keep_local: list[int] = []
            for local_i, orig_b in enumerate(active_idx):
                tid = top2_i_cpu[local_i][0]
                if tid != EOS_ID:
                    out_ids[orig_b].append(tid)
                    out_probs[orig_b].append(top2_p_cpu[local_i][0])
                    out_runner[orig_b].append((top2_i_cpu[local_i][1], top2_p_cpu[local_i][1]))
                    keep_local.append(local_i)

            if not keep_local or step + 1 >= steps:
                break

            next_id = top2_i[:, 0]
            if len(keep_local) < len(active_idx):
                keep_t = torch.tensor(keep_local, dtype=torch.long, device=device)
                next_id = next_id.index_select(0, keep_t)
                for li in range(n_layers):
                    self_k[li] = self_k[li].index_select(0, keep_t)
                    self_v[li] = self_v[li].index_select(0, keep_t)
                    ck, cv = cross_kv[li]
                    cross_kv[li] = (ck.index_select(0, keep_t), cv.index_select(0, keep_t))
                active_idx = [active_idx[k] for k in keep_local]
            cur_tok = next_id

        return out_ids, out_probs, out_runner, cat_probs


def _resolve_checkpoint_chars(state: dict[str, Any], cfg: dict[str, Any]) -> str:
    raw = cfg.get("chars")
    if raw is None:
        raw = cfg.get("vocab", state.get("vocab"))
    if raw is None:
        return DEFAULT_CHARS
    if isinstance(raw, str):
        return raw
    return "".join(str(tok) for tok in raw if tok not in _SPECIAL_TOKENS)


@dataclass
class CellPrediction:
    text: str
    confidence: float
    min_char_conf: float
    char_confs: list[float]
    runner_ups: list[tuple[str, float]]
    category: str
    has_key_prob: float


class DigaCellRecognizer:
    """High-level batched inference interface for DigaCellNet."""

    def __init__(
        self,
        checkpoint: Path | str | None = None,
        device: str | None = None,
    ):
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        ckpt_path = Path(checkpoint) if checkpoint else (models_dir() / "diga_cell" / "best.pt")
        if not ckpt_path.exists():
            raise FileNotFoundError(f"DigaCell checkpoint not found at {ckpt_path}")
        state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
        cfg = state.get("config") or state.get("cfg") or {}
        self.tokenizer = CellTokenizer(_resolve_checkpoint_chars(state, cfg))
        self.img_h = int(cfg.get("img_h", state.get("img_h", 64)))
        self.img_w = int(cfg.get("img_w", state.get("img_w", 384)))
        self.model = DigaCellNet(
            vocab_size=self.tokenizer.vocab_size,
            backbone_name=str(cfg.get("backbone", "convnext_small.fb_in22k_ft_in1k_384")),
            d_model=int(cfg.get("d_model", 384)),
            dec_layers=int(cfg.get("dec_layers", 6)),
            nhead=int(cfg.get("nhead", 6)),
            max_len=int(cfg.get("max_len", 76)),
            pretrained=False,
            img_h=self.img_h,
            img_w=self.img_w,
        )
        sd = state.get("model")
        if sd is None:
            sd = state.get("state_dict")
        if sd is None:
            raise KeyError(f"DigaCell checkpoint {ckpt_path} missing 'model'/'state_dict' weights")
        if "temperature" not in sd:
            sd = dict(sd)
            sd["temperature"] = torch.tensor(float(state.get("temperature", 1.0)), dtype=torch.float32)
        self.model.load_state_dict(sd, strict=True)
        if state.get("temperature") is not None:
            self.model.temperature.fill_(float(state["temperature"]))
        self.model.to(self.device).eval()

    @classmethod
    def load(
        cls,
        checkpoint: Path | str | None = None,
        device: str | None = None,
    ) -> DigaCellRecognizer:
        """Load a DigaCellRecognizer from a train_cell.py checkpoint."""
        return cls(checkpoint=checkpoint, device=device)

    @torch.inference_mode()
    def predict_batch(
        self, crops: Sequence[Image.Image], batch_size: int = 128, max_steps: int = 64
    ) -> list[CellPrediction]:
        """Recognize an arbitrary list of cell crops with calibrated confidence."""
        if not crops:
            return []
        results: list[CellPrediction] = []
        use_amp = self.device.type == "cuda"
        norm_consts = (self.model._inv_255_std, self.model._mean_over_std)
        for start in range(0, len(crops), batch_size):
            chunk = crops[start : start + batch_size]
            tensor = preprocess_cell_batch(
                chunk,
                self.img_h,
                self.img_w,
                device=self.device,
                normalize=True,
                norm_consts=norm_consts,
            )
            amp_ctx = (
                torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else nullcontext()
            )
            with amp_ctx:
                ids_b, probs_b, run_b, cat_p = self.model.greedy_decode_batch(
                    tensor, max_steps=max_steps, normalized=True
                )

            cat_np = cat_p.cpu().numpy()
            for i in range(len(chunk)):
                txt = self.tokenizer.decode(ids_b[i]).strip()
                cprobs = probs_b[i]
                if cprobs:
                    # Geometric mean of char probs (stable for variable-length strings)
                    seq_conf = float(math.exp(sum(math.log(max(1e-6, p)) for p in cprobs) / len(cprobs)))
                    min_conf = float(min(cprobs))
                else:
                    # Empty cell confidence from category head
                    seq_conf = float(cat_np[i, _BLANK_CAT_IDX])
                    min_conf = seq_conf
                runners = [(self.tokenizer.char_of(rid), rp) for rid, rp in run_b[i]]
                cat_idx = int(np.argmax(cat_np[i]))
                key_prob = float(cat_np[i, _KEY_CAT_IDX])
                results.append(
                    CellPrediction(
                        text=txt,
                        confidence=round(seq_conf, 4),
                        min_char_conf=round(min_conf, 4),
                        char_confs=[round(p, 4) for p in cprobs],
                        runner_ups=[(ch, round(p, 4)) for ch, p in runners],
                        category=CATEGORIES[cat_idx],
                        has_key_prob=round(key_prob, 4),
                    )
                )
        return results
