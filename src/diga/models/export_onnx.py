"""Export trained dig-a neural models to CPU-ready ONNX Runtime artifacts.

Supports:
- ``DigaCellNet`` -> ``encoder.onnx`` + KV-cached ``decoder_step.onnx`` + ``meta.json``
- ``DigaRestoreNet`` -> dynamic-size ``model.onnx`` + ``meta.json``
- ``DigaLayoutNet`` -> dynamic-size ``model.onnx`` + ``meta.json``

Optional INT8 dynamic quantization can be generated alongside FP32 graphs so
accuracy and throughput can be measured before enabling INT8 as default.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
from typing import Any, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from . import models_dir

DEFAULT_OPSET = 18


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _source_stat(ckpt_path: Path) -> tuple[float, int, str]:
    resolved = ckpt_path.resolve()
    st = resolved.stat()
    return float(st.st_mtime), int(st.st_size), str(resolved)


def quantize_onnx_dynamic(
    src_path: Path,
    dst_path: Path,
    *,
    op_types: Sequence[str] = ("MatMul", "Gemm"),
    per_channel: bool = True,
) -> Path:
    """Apply ONNX Runtime dynamic per-channel INT8 quantization to ``src_path``."""
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from onnxruntime.quantization.shape_inference import quant_pre_process

    src_path = Path(src_path)
    dst_path = Path(dst_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="diga_onnx_q_") as td:
        prep_path = Path(td) / "prep.onnx"
        model_in = src_path
        try:
            quant_pre_process(
                str(src_path),
                str(prep_path),
                skip_optimization=False,
                skip_onnx_shape=False,
                skip_symbolic_shape=False,
            )
            if prep_path.exists():
                model_in = prep_path
        except Exception:
            model_in = src_path

        quantize_dynamic(
            model_input=str(model_in),
            model_output=str(dst_path),
            op_types_to_quantize=list(op_types),
            per_channel=per_channel,
            weight_type=QuantType.QInt8,
        )
    return dst_path


# ---------------------------------------------------------------------------
# DigaCellNet Export (Encoder + KV-Cached Single-Step Decoder)
# ---------------------------------------------------------------------------


class _CellEncoderExport(nn.Module):
    """Export wrapper returning visual memory, category logits, and cross-attention K/V."""

    def __init__(self, model: nn.Module):
        super().__init__()
        self.model = model
        layers = model.decoder.layers
        self.n_layers = len(layers)
        self.n_heads = int(layers[0].self_attn.num_heads) if self.n_layers > 0 else 1
        self.head_dim = int(model.d_model // self.n_heads)

    def forward(
        self, images: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        mem, _, cat_logits = self.model.encode_image(images, normalized=True)
        bsz, seq_len, d_model = mem.shape
        cross_ks: list[torch.Tensor] = []
        cross_vs: list[torch.Tensor] = []
        for layer in self.model.decoder.layers:
            mha = layer.multihead_attn
            w_kv = mha.in_proj_weight[d_model:]
            b_kv = mha.in_proj_bias[d_model:] if mha.in_proj_bias is not None else None
            k, v = F.linear(mem, w_kv, b_kv).chunk(2, dim=-1)
            k = k.view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
            v = v.view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
            cross_ks.append(k)
            cross_vs.append(v)
        return mem, cat_logits, torch.stack(cross_ks, dim=0), torch.stack(cross_vs, dim=0)


class _CellDecoderStepExport(nn.Module):
    """Export wrapper executing one KV-cached Transformer decoder step."""

    def __init__(self, model: nn.Module):
        super().__init__()
        self.model = model
        layers = model.decoder.layers
        self.n_layers = len(layers)
        self.n_heads = int(layers[0].self_attn.num_heads) if self.n_layers > 0 else 1
        self.head_dim = int(model.d_model // self.n_heads)
        self.scale = float(self.head_dim) ** -0.5

    def forward(
        self,
        tok_id: torch.Tensor,
        pos: torch.Tensor,
        cross_k: torch.Tensor,
        cross_v: torch.Tensor,
        past_k: torch.Tensor,
        past_v: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        bsz = tok_id.shape[0]
        d_model = int(self.model.d_model)
        pos_emb = self.model.dec_pos.index_select(1, pos)
        x = self.model.tok_emb(tok_id) + pos_emb

        present_ks: list[torch.Tensor] = []
        present_vs: list[torch.Tensor] = []
        for li, layer in enumerate(self.model.decoder.layers):
            nx = layer.norm1(x)
            sa = layer.self_attn
            q, k, v = F.linear(nx, sa.in_proj_weight, sa.in_proj_bias).chunk(3, dim=-1)
            q = q.view(bsz, 1, self.n_heads, self.head_dim).transpose(1, 2)
            k = k.view(bsz, 1, self.n_heads, self.head_dim).transpose(1, 2)
            v = v.view(bsz, 1, self.n_heads, self.head_dim).transpose(1, 2)

            full_k = torch.cat([past_k[li], k], dim=2)
            full_v = torch.cat([past_v[li], v], dim=2)
            present_ks.append(full_k)
            present_vs.append(full_v)

            sa_scores = torch.matmul(q, full_k.transpose(-2, -1)) * self.scale
            sa_out = torch.matmul(torch.softmax(sa_scores, dim=-1), full_v)
            sa_out = sa_out.transpose(1, 2).reshape(bsz, 1, d_model)
            x = x + F.linear(sa_out, sa.out_proj.weight, sa.out_proj.bias)

            nx = layer.norm2(x)
            mha = layer.multihead_attn
            w_q = mha.in_proj_weight[:d_model]
            b_q = mha.in_proj_bias[:d_model] if mha.in_proj_bias is not None else None
            q = F.linear(nx, w_q, b_q).view(bsz, 1, self.n_heads, self.head_dim).transpose(1, 2)
            ca_scores = torch.matmul(q, cross_k[li].transpose(-2, -1)) * self.scale
            ca_out = torch.matmul(torch.softmax(ca_scores, dim=-1), cross_v[li])
            ca_out = ca_out.transpose(1, 2).reshape(bsz, 1, d_model)
            x = x + F.linear(ca_out, mha.out_proj.weight, mha.out_proj.bias)

            nx = layer.norm3(x)
            x = x + layer.linear2(layer.activation(layer.linear1(nx)))

        logits = self.model.lm_head(self.model.dec_norm(x[:, 0, :]))
        return logits, torch.stack(present_ks, dim=0), torch.stack(present_vs, dim=0)


def export_cell_onnx(
    checkpoint: Path | str | None = None,
    out_dir: Path | str | None = None,
    *,
    opset: int = DEFAULT_OPSET,
    quantize_int8: bool = False,
    use_int8_default: bool = False,
    int8_op_types: Sequence[str] = ("MatMul", "Gemm"),
    verify: bool = False,
) -> dict[str, Any]:
    """Export ``DigaCellNet`` to ``encoder.onnx``, ``decoder_step.onnx``, and ``meta.json``."""
    from .cell_ocr import BOS_ID, CATEGORIES, DigaCellRecognizer

    ckpt_path = Path(checkpoint) if checkpoint else (models_dir() / "diga_cell" / "best.pt")
    if not ckpt_path.exists():
        raise FileNotFoundError(f"DigaCell checkpoint not found at {ckpt_path}")

    target_dir = Path(out_dir) if out_dir else ckpt_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    recog = DigaCellRecognizer(checkpoint=ckpt_path, device="cpu")
    model = recog.model.eval()
    n_layers = len(model.decoder.layers)
    n_heads = int(model.decoder.layers[0].self_attn.num_heads)
    head_dim = int(model.d_model // n_heads)
    img_h = int(recog.img_h)
    img_w = int(recog.img_w)
    grid_h = img_h // 16
    grid_w = img_w // 8
    seq_len = grid_h * grid_w

    enc_wrap = _CellEncoderExport(model).eval()
    dec_wrap = _CellDecoderStepExport(model).eval()

    enc_path = target_dir / "encoder.onnx"
    dec_path = target_dir / "decoder_step.onnx"

    batch_enc = torch.export.Dim("batch", min=1, max=512)
    width_blocks = torch.export.Dim("width_blocks", min=1, max=max(2, img_w // 16))
    dummy_img = torch.randn(2, 3, img_h, img_w, dtype=torch.float32)

    with torch.inference_mode():
        torch.onnx.export(
            enc_wrap,
            (dummy_img,),
            str(enc_path),
            opset_version=opset,
            dynamo=True,
            external_data=False,
            input_names=["images"],
            output_names=["memory", "cat_logits", "cross_k", "cross_v"],
            dynamic_shapes={"images": {0: batch_enc, 3: 16 * width_blocks}},
        )

        batch_dec = torch.export.Dim("batch", min=1, max=512)
        seq_dec = torch.export.Dim("seq", min=1, max=max(64, seq_len * 2))
        past_dec = torch.export.Dim("past_len", min=0, max=max(64, int(model.max_len) + 16))

        dummy_tok = torch.full((2, 1), BOS_ID, dtype=torch.long)
        dummy_pos = torch.tensor([1], dtype=torch.long)
        dummy_ck = torch.randn(n_layers, 2, n_heads, seq_len, head_dim, dtype=torch.float32)
        dummy_cv = torch.randn(n_layers, 2, n_heads, seq_len, head_dim, dtype=torch.float32)
        dummy_pk = torch.randn(n_layers, 2, n_heads, 3, head_dim, dtype=torch.float32)
        dummy_pv = torch.randn(n_layers, 2, n_heads, 3, head_dim, dtype=torch.float32)

        torch.onnx.export(
            dec_wrap,
            (dummy_tok, dummy_pos, dummy_ck, dummy_cv, dummy_pk, dummy_pv),
            str(dec_path),
            opset_version=opset,
            dynamo=True,
            external_data=False,
            input_names=["tok_id", "pos", "cross_k", "cross_v", "past_k", "past_v"],
            output_names=["logits", "present_k", "present_v"],
            dynamic_shapes={
                "tok_id": {0: batch_dec},
                "pos": None,
                "cross_k": {1: batch_dec, 3: seq_dec},
                "cross_v": {1: batch_dec, 3: seq_dec},
                "past_k": {1: batch_dec, 3: past_dec},
                "past_v": {1: batch_dec, 3: past_dec},
            },
        )

    enc_int8_path: Path | None = None
    dec_int8_path: Path | None = None
    if quantize_int8 or use_int8_default:
        enc_int8_path = quantize_onnx_dynamic(
            enc_path, target_dir / "encoder_int8.onnx", op_types=int8_op_types
        )
        dec_int8_path = quantize_onnx_dynamic(
            dec_path, target_dir / "decoder_step_int8.onnx", op_types=int8_op_types
        )

    state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    cfg = state.get("config") or state.get("cfg") or {}
    mtime, size, resolved = _source_stat(ckpt_path)

    variant = "int8" if use_int8_default else "fp32"
    meta: dict[str, Any] = {
        "model_type": "diga_cell",
        "variant": variant,
        "opset": int(opset),
        "source_pt": resolved,
        "source_pt_mtime": mtime,
        "source_pt_size": size,
        "encoder_file": enc_int8_path.name if (use_int8_default and enc_int8_path) else enc_path.name,
        "decoder_file": dec_int8_path.name if (use_int8_default and dec_int8_path) else dec_path.name,
        "variants": {
            "fp32": {"encoder": enc_path.name, "decoder": dec_path.name},
        },
        "normalized_input": True,
        "temperature": float(model.temperature.item()),
        "target_h": img_h,
        "max_w": img_w,
        "max_len": int(model.max_len),
        "d_model": int(model.d_model),
        "n_layers": n_layers,
        "n_heads": n_heads,
        "backbone": str(cfg.get("backbone", "convnext_small.fb_in22k_ft_in1k_384")),
        "categories": list(CATEGORIES),
        "vocab": list(recog.tokenizer.itos),
        "chars": str(recog.tokenizer.chars),
    }
    if enc_int8_path and dec_int8_path:
        meta["variants"]["int8"] = {"encoder": enc_int8_path.name, "decoder": dec_int8_path.name}

    meta_path = target_dir / "meta.json"
    _atomic_write_json(meta_path, meta)

    result: dict[str, Any] = {
        "target": "cell",
        "out_dir": str(target_dir),
        "encoder": str(enc_path),
        "decoder_step": str(dec_path),
        "meta": str(meta_path),
        "variant": variant,
    }
    if enc_int8_path and dec_int8_path:
        result["encoder_int8"] = str(enc_int8_path)
        result["decoder_step_int8"] = str(dec_int8_path)

    if verify:
        import onnxruntime as ort

        enc_sess = ort.InferenceSession(str(enc_path), providers=["CPUExecutionProvider"])
        dec_sess = ort.InferenceSession(str(dec_path), providers=["CPUExecutionProvider"])
        tx = torch.randn(2, 3, img_h, img_w, dtype=torch.float32)
        with torch.inference_mode():
            pt_mem, pt_cat, pt_ck, pt_cv = enc_wrap(tx)
            pt_pk = torch.zeros((n_layers, 2, n_heads, 0, head_dim), dtype=torch.float32)
            pt_pv = torch.zeros((n_layers, 2, n_heads, 0, head_dim), dtype=torch.float32)
            tok0 = torch.full((2, 1), BOS_ID, dtype=torch.long)
            pos0 = torch.tensor([0], dtype=torch.long)
            pt_log, _, _ = dec_wrap(tok0, pos0, pt_ck, pt_cv, pt_pk, pt_pv)
        ort_mem, ort_cat, ort_ck, ort_cv = enc_sess.run(None, {"images": tx.numpy()})
        ort_log, _, _ = dec_sess.run(
            None,
            {
                "tok_id": tok0.numpy(),
                "pos": pos0.numpy(),
                "cross_k": ort_ck,
                "cross_v": ort_cv,
                "past_k": pt_pk.numpy(),
                "past_v": pt_pv.numpy(),
            },
        )
        result["verify"] = {
            "max_mem_diff": float(np.abs(pt_mem.numpy() - ort_mem).max()),
            "max_cat_diff": float(np.abs(pt_cat.numpy() - ort_cat).max()),
            "max_logit_diff": float(np.abs(pt_log.numpy() - ort_log).max()),
        }
    return result


# ---------------------------------------------------------------------------
# DigaRestoreNet Export (Dynamic H, W with Internal Reflect Padding)
# ---------------------------------------------------------------------------


class _RestoreExport(nn.Module):
    """Export wrapper for ``DigaRestoreNet`` supporting arbitrary dynamic ``(H, W) >= padder_size``."""

    def __init__(self, model: nn.Module):
        super().__init__()
        self.model = model
        self.padder_size = int(model.padder_size)

    def forward(self, image: torch.Tensor) -> torch.Tensor:
        h = image.shape[2]
        w = image.shape[3]
        pad_h = (self.padder_size - (h % self.padder_size)) % self.padder_size
        pad_w = (self.padder_size - (w % self.padder_size)) % self.padder_size
        x = F.pad(image, (0, pad_w, 0, pad_h), mode="reflect")

        feat = self.model.intro(x)
        skips: list[torch.Tensor] = []
        for enc, down in zip(self.model.encoders, self.model.downs):
            feat = enc(feat)
            skips.append(feat)
            feat = down(feat)
        feat = self.model.middle(feat)
        for up, dec, skip in zip(self.model.ups, self.model.decoders, reversed(skips)):
            feat = up(feat)
            feat = feat + skip
            feat = dec(feat)

        out = self.model.ending(feat) + x
        return out[:, :, :h, :w].clamp(0.0, 1.0)


def export_restore_onnx(
    checkpoint: Path | str | None = None,
    out_dir: Path | str | None = None,
    *,
    opset: int = DEFAULT_OPSET,
    quantize_int8: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    """Export ``DigaRestoreNet`` to ``model.onnx`` and ``meta.json``."""
    from .restore import DigaRestoreNet

    ckpt_path = Path(checkpoint) if checkpoint else (models_dir() / "diga_restore" / "best.pt")
    if not ckpt_path.exists():
        raise FileNotFoundError(f"DigaRestore checkpoint not found at {ckpt_path}")

    target_dir = Path(out_dir) if out_dir else ckpt_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    cfg = state.get("config") or {}
    width = int(cfg.get("width", 40))
    enc_blocks = tuple(int(v) for v in cfg.get("enc_blocks", (2, 2, 4, 4)))
    middle_blocks = int(cfg.get("middle_blocks", 4))
    dec_blocks = tuple(int(v) for v in cfg.get("dec_blocks", (2, 2, 2, 2)))

    net = DigaRestoreNet(
        width=width,
        enc_blocks=enc_blocks,
        middle_blocks=middle_blocks,
        dec_blocks=dec_blocks,
    )
    net.load_state_dict(state["model"])
    net.eval()

    wrap = _RestoreExport(net).eval()
    model_path = target_dir / "model.onnx"

    padder = int(net.padder_size)
    b_dim = torch.export.Dim("batch", min=1, max=32)
    h_dim = torch.export.Dim("height", min=padder, max=4096)
    w_dim = torch.export.Dim("width", min=padder, max=4096)
    dummy = torch.rand(2, 3, padder * 4 + 6, padder * 5 + 3, dtype=torch.float32)

    with torch.inference_mode():
        torch.onnx.export(
            wrap,
            (dummy,),
            str(model_path),
            opset_version=opset,
            dynamo=True,
            external_data=False,
            input_names=["image"],
            output_names=["restored"],
            dynamic_shapes={"image": {0: b_dim, 2: h_dim, 3: w_dim}},
        )

    int8_path: Path | None = None
    if quantize_int8:
        int8_path = quantize_onnx_dynamic(model_path, target_dir / "model_int8.onnx")

    mtime, size, resolved = _source_stat(ckpt_path)
    meta: dict[str, Any] = {
        "model_type": "diga_restore",
        "variant": "fp32",
        "opset": int(opset),
        "source_pt": resolved,
        "source_pt_mtime": mtime,
        "source_pt_size": size,
        "model_file": model_path.name,
        "variants": {"fp32": model_path.name},
        "padder_size": padder,
        "width": width,
        "enc_blocks": list(enc_blocks),
        "middle_blocks": middle_blocks,
        "dec_blocks": list(dec_blocks),
    }
    if int8_path:
        meta["variants"]["int8"] = int8_path.name

    meta_path = target_dir / "meta.json"
    _atomic_write_json(meta_path, meta)

    result: dict[str, Any] = {
        "target": "restore",
        "out_dir": str(target_dir),
        "model": str(model_path),
        "meta": str(meta_path),
        "variant": "fp32",
    }
    if int8_path:
        result["model_int8"] = str(int8_path)

    if verify:
        import onnxruntime as ort

        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        tx = torch.rand(1, 3, 130, 165, dtype=torch.float32)
        with torch.inference_mode():
            pt_out = net(tx).numpy()
        ort_out = sess.run(None, {"image": tx.numpy()})[0]
        result["verify"] = {"max_abs_diff": float(np.abs(pt_out - ort_out).max())}
    return result


# ---------------------------------------------------------------------------
# DigaLayoutNet Export Hook (ConvNeXt + FPN Region & Text-Line Detector)
# ---------------------------------------------------------------------------


class _LayoutExport(nn.Module):
    """Export wrapper returning stride-4 region logits and stride-2 text-line tensors."""

    def __init__(self, model: nn.Module):
        super().__init__()
        self.model = model

    def forward(
        self, images: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        out = self.model(images, normalized=True)
        return (
            out["region_sem_logits"],
            out["region_core_logits"],
            out["line_prob_logits"],
            out["line_thresh"],
            out["line_db"],
        )


def export_layout_onnx(
    checkpoint: Path | str | None = None,
    out_dir: Path | str | None = None,
    *,
    opset: int = DEFAULT_OPSET,
    quantize_int8: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    """Export ``DigaLayoutNet`` to ``model.onnx`` and ``meta.json``."""
    from .layout import DEFAULT_BACKBONE, LAYOUT_CLASSES, DigaLayoutNet

    ckpt_path = Path(checkpoint) if checkpoint else (models_dir() / "diga_layout" / "best.pt")
    if not ckpt_path.exists():
        raise FileNotFoundError(f"DigaLayout checkpoint not found at {ckpt_path}")

    target_dir = Path(out_dir) if out_dir else ckpt_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    state = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    cfg = state.get("config") or {}
    classes = tuple(cfg.get("classes") or LAYOUT_CLASSES)
    backbone = str(cfg.get("backbone", DEFAULT_BACKBONE))
    fpn_dim = int(cfg.get("fpn_dim", 128))
    db_k = float(cfg.get("db_k", 50.0))
    input_size = int(cfg.get("input_size", 1024))

    net = DigaLayoutNet(
        backbone_name=backbone,
        pretrained=False,
        fpn_dim=fpn_dim,
        num_classes=len(classes),
        db_k=db_k,
    )
    sd = state.get("model") or state.get("state_dict")
    if sd is None:
        raise KeyError(f"DigaLayout checkpoint {ckpt_path} missing 'model'/'state_dict' weights")
    net.load_state_dict(sd, strict=True)
    net.eval()

    wrap = _LayoutExport(net).eval()
    model_path = target_dir / "model.onnx"

    b_dim = torch.export.Dim("batch", min=1, max=16)
    h_blocks = torch.export.Dim("h_blocks", min=4, max=96)
    w_blocks = torch.export.Dim("w_blocks", min=4, max=96)
    dummy_sz = max(256, min(input_size, 512))
    dummy_sz = (dummy_sz // 32) * 32
    dummy = torch.randn(2, 3, dummy_sz, dummy_sz, dtype=torch.float32)

    with torch.inference_mode():
        torch.onnx.export(
            wrap,
            (dummy,),
            str(model_path),
            opset_version=opset,
            dynamo=True,
            external_data=False,
            input_names=["images"],
            output_names=[
                "region_sem_logits",
                "region_core_logits",
                "line_prob_logits",
                "line_thresh",
                "line_db",
            ],
            dynamic_shapes={"images": {0: b_dim, 2: 32 * h_blocks, 3: 32 * w_blocks}},
        )

    int8_path: Path | None = None
    if quantize_int8:
        int8_path = quantize_onnx_dynamic(model_path, target_dir / "model_int8.onnx")

    mtime, size, resolved = _source_stat(ckpt_path)
    meta: dict[str, Any] = {
        "model_type": "diga_layout",
        "variant": "fp32",
        "opset": int(opset),
        "source_pt": resolved,
        "source_pt_mtime": mtime,
        "source_pt_size": size,
        "model_file": model_path.name,
        "variants": {"fp32": model_path.name},
        "normalized_input": True,
        "input_size": input_size,
        "stride_divisor": 32,
        "region_stride": 4,
        "line_stride": 2,
        "classes": list(classes),
        "backbone": backbone,
        "fpn_dim": fpn_dim,
        "db_k": db_k,
        "line_unclip_alpha": float(cfg.get("line_unclip_alpha", 0.40)),
    }
    if int8_path:
        meta["variants"]["int8"] = int8_path.name

    meta_path = target_dir / "meta.json"
    _atomic_write_json(meta_path, meta)

    result: dict[str, Any] = {
        "target": "layout",
        "out_dir": str(target_dir),
        "model": str(model_path),
        "meta": str(meta_path),
        "variant": "fp32",
    }
    if int8_path:
        result["model_int8"] = str(int8_path)

    if verify:
        import onnxruntime as ort

        sess = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        tx = torch.randn(1, 3, dummy_sz, dummy_sz, dtype=torch.float32)
        with torch.inference_mode():
            pt_outs = wrap(tx)
        ort_outs = sess.run(None, {"images": tx.numpy()})
        diffs = {
            name: float(np.abs(p.numpy() - o).max())
            for name, p, o in zip(
                ["region_sem_logits", "region_core_logits", "line_prob_logits", "line_thresh", "line_db"],
                pt_outs,
                ort_outs,
            )
        }
        result["verify"] = diffs
    return result


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m diga.models.export_onnx",
        description="Export trained dig-a PyTorch models to CPU-ready ONNX Runtime artifacts.",
    )
    parser.add_argument(
        "--target",
        choices=("all", "cell", "restore", "layout"),
        default="all",
        help="Model target to export (default: all available checkpoints).",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Optional explicit .pt checkpoint path (used for single-target export).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory (for --target all, writes into <out-dir>/diga_<target>/).",
    )
    parser.add_argument("--opset", type=int, default=DEFAULT_OPSET, help="ONNX opset version.")
    parser.add_argument(
        "--int8",
        action="store_true",
        help="Also generate INT8 dynamic quantized ONNX files alongside FP32.",
    )
    parser.add_argument(
        "--use-int8",
        action="store_true",
        help="Set INT8 as the default variant in meta.json (implies --int8).",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run a quick PyTorch vs ONNX Runtime numerical parity check after export.",
    )
    args = parser.parse_args(argv)

    results: list[dict[str, Any]] = []
    if args.target == "all":
        root_out = args.out_dir
        cell_ckpt = models_dir() / "diga_cell" / "best.pt"
        if cell_ckpt.exists():
            results.append(
                export_cell_onnx(
                    checkpoint=cell_ckpt,
                    out_dir=(root_out / "diga_cell") if root_out else None,
                    opset=args.opset,
                    quantize_int8=args.int8 or args.use_int8,
                    use_int8_default=args.use_int8,
                    verify=args.verify,
                )
            )
        restore_ckpt = models_dir() / "diga_restore" / "best.pt"
        if restore_ckpt.exists():
            results.append(
                export_restore_onnx(
                    checkpoint=restore_ckpt,
                    out_dir=(root_out / "diga_restore") if root_out else None,
                    opset=args.opset,
                    quantize_int8=args.int8,
                    verify=args.verify,
                )
            )
        layout_ckpt = models_dir() / "diga_layout" / "best.pt"
        if layout_ckpt.exists():
            results.append(
                export_layout_onnx(
                    checkpoint=layout_ckpt,
                    out_dir=(root_out / "diga_layout") if root_out else None,
                    opset=args.opset,
                    quantize_int8=args.int8,
                    verify=args.verify,
                )
            )
    elif args.target == "cell":
        results.append(
            export_cell_onnx(
                checkpoint=args.checkpoint,
                out_dir=args.out_dir,
                opset=args.opset,
                quantize_int8=args.int8 or args.use_int8,
                use_int8_default=args.use_int8,
                verify=args.verify,
            )
        )
    elif args.target == "restore":
        results.append(
            export_restore_onnx(
                checkpoint=args.checkpoint,
                out_dir=args.out_dir,
                opset=args.opset,
                quantize_int8=args.int8,
                verify=args.verify,
            )
        )
    elif args.target == "layout":
        results.append(
            export_layout_onnx(
                checkpoint=args.checkpoint,
                out_dir=args.out_dir,
                opset=args.opset,
                quantize_int8=args.int8,
                verify=args.verify,
            )
        )

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
