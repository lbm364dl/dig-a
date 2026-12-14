"""CPU ONNX Runtime model tests: zero-PyTorch runtime, parity, and export roundtrips."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

from diga.models.onnx_runners import (
    CATEGORIES,
    CellPrediction,
    OnnxCellRecognizer,
    OnnxLayoutDetector,
    OnnxRestorer,
    prepare_cell_batch_numpy,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
WEIGHTS_DIR = REPO_ROOT / "weights"
TEST_CROPS_DIR = REPO_ROOT / "data" / "v2" / "cell_crops" / "test"


def _load_real_test_crops(count: int = 32) -> tuple[list[Image.Image], list[str]]:
    manifest = TEST_CROPS_DIR / "manifest.jsonl"
    if not manifest.exists():
        pytest.skip(f"Test crop manifest not found at {manifest}")
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    step = max(1, len(rows) // count)
    picked = rows[::step][:count]
    crops = [Image.open(TEST_CROPS_DIR / r["image"]).convert("RGB") for r in picked]
    gts = [str(r["text"]).strip() for r in picked]
    return crops, gts


def _make_clean_scan(w: int = 320, h: int = 400) -> Image.Image:
    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    for y in range(40, h - 40, 28):
        arr[y : y + 2, 24 : w - 24] = 35
        arr[y + 8 : y + 18, 40:120] = 25
        arr[y + 8 : y + 18, 160:260] = 25
    return Image.fromarray(arr)


# ---------------------------------------------------------------------------
# Zero-PyTorch Plain-CPU Tests (run in both .venv and .venv-ml)
# ---------------------------------------------------------------------------


def test_onnx_runners_never_imports_torch():
    env = dict(os.environ)
    src_path = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = (
        f"{src_path}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_path
    )
    code = (
        "import sys; "
        "import diga.models.onnx_runners as m; "
        "assert 'torch' not in sys.modules, 'torch was imported by onnx_runners'; "
        "assert 'timm' not in sys.modules, 'timm was imported by onnx_runners'; "
        "assert hasattr(m, 'OnnxCellRecognizer') and hasattr(m, 'OnnxRestorer')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_prepare_cell_batch_numpy_shapes_and_edge_cases():
    empty = prepare_cell_batch_numpy([], target_h=64, max_w=384)
    assert empty.shape == (0, 3, 64, 384)
    assert empty.dtype == np.float32

    rng = np.random.default_rng(7)
    crops = [
        Image.fromarray(rng.integers(20, 240, (28, 90), dtype=np.uint8), mode="L"),
        Image.fromarray(rng.integers(20, 240, (32, 120, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 240, (30, 80, 4), dtype=np.uint8), mode="RGBA"),
        Image.fromarray(rng.integers(0, 255, (1, 1, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 240, (20, 900, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(0, 255, (24, 60), dtype=np.uint8), mode="L").convert("1"),
    ]
    for normalize in (False, True):
        batch = prepare_cell_batch_numpy(crops, target_h=64, max_w=384, normalize=normalize)
        assert batch.shape == (len(crops), 3, 64, 384)
        assert batch.dtype == np.float32
        assert batch.flags["C_CONTIGUOUS"]
        assert np.isfinite(batch).all()
        if not normalize:
            assert float(batch.min()) >= 0.0
            assert float(batch.max()) <= 1.0


def test_onnx_cell_recognizer_real_weights_cpu(monkeypatch):
    cell_dir = WEIGHTS_DIR / "diga_cell"
    meta_path = cell_dir / "meta.json"
    if not meta_path.exists():
        pytest.skip(f"Exported ONNX cell weights not found at {meta_path}")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(WEIGHTS_DIR))

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for key in (
        "source_pt_mtime",
        "source_pt_size",
        "temperature",
        "target_h",
        "max_w",
        "max_len",
        "vocab",
        "d_model",
        "n_layers",
        "n_heads",
        "variant",
    ):
        assert key in meta, f"meta.json missing required key {key!r}"

    crops, gts = _load_real_test_crops(16)
    rec = OnnxCellRecognizer(cell_dir, variant="fp32")
    preds = rec.predict_batch(crops, batch_size=8)
    assert len(preds) == len(crops)
    for p in preds:
        assert isinstance(p, CellPrediction)
        assert isinstance(p.text, str)
        assert 0.0 <= p.confidence <= 1.0
        assert 0.0 <= p.min_char_conf <= 1.0
        assert len(p.char_confs) == len(p.runner_ups)
        assert p.category in CATEGORIES
        assert 0.0 <= p.has_key_prob <= 1.0

    # Aliases and sibling checkpoint resolution
    preds_alias = rec.read_cells(crops[:4], batch_size=4, return_runner_ups=False)
    assert [p.text for p in preds_alias] == [p.text for p in preds[:4]]
    assert all(p.runner_ups == [] for p in preds_alias)

    preds_rb = rec.read_batch(crops[:4], batch_size=4)
    assert [p.text for p in preds_rb] == [p.text for p in preds[:4]]

    rec_from_pt = OnnxCellRecognizer.load(cell_dir / "best.pt", variant="fp32")
    assert [p.text for p in rec_from_pt.predict_batch(crops[:4], batch_size=4)] == [
        p.text for p in preds[:4]
    ]

    exact = sum(p.text == g for p, g in zip(preds, gts)) / len(gts)
    assert exact >= 0.5, f"Unexpectedly low accuracy on real test crops: {exact:.2%}"

    # Verify INT8 variant if exported
    if (cell_dir / "encoder_int8.onnx").exists() and (cell_dir / "decoder_step_int8.onnx").exists():
        rec_q = OnnxCellRecognizer(cell_dir, variant="int8")
        q_preds = rec_q.predict_batch(crops, batch_size=8)
        assert len(q_preds) == len(crops)
        agree = sum(a.text == b.text for a, b in zip(preds, q_preds)) / len(crops)
        assert agree >= 0.85, f"INT8 vs FP32 agreement too low: {agree:.2%}"


def test_onnx_restorer_real_weights_cpu(monkeypatch):
    rest_dir = WEIGHTS_DIR / "diga_restore"
    meta_path = rest_dir / "meta.json"
    if not meta_path.exists() or not (rest_dir / "model.onnx").exists():
        pytest.skip(f"Exported ONNX restorer weights not found at {rest_dir}")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(WEIGHTS_DIR))

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for key in ("source_pt_mtime", "source_pt_size", "padder_size", "variant", "model_file"):
        assert key in meta, f"restore meta.json missing {key!r}"

    restorer = OnnxRestorer(rest_dir)
    # Clean scan should skip neural restoration automatically
    clean = _make_clean_scan(320, 400)
    out_clean, meta_clean = restorer.restore_image(clean, force=False, rectify=True)
    assert meta_clean["restored"] is False
    assert out_clean.size == clean.size

    # Forced restore on an odd non-multiple-of-16 size (single pass)
    rng = np.random.default_rng(11)
    odd_img = Image.fromarray(rng.integers(40, 220, (130, 165, 3), dtype=np.uint8))
    out_odd, meta_odd = restorer.restore_image(odd_img, tile_size=256, force=True, rectify=False)
    assert meta_odd["restored"] is True
    assert out_odd.size == odd_img.size
    assert out_odd.mode == "RGB"

    # Tiled Hann-windowed restore: tile_batch=1 vs tile_batch=2 must match
    tiled_img = Image.fromarray(rng.integers(40, 220, (160, 192, 3), dtype=np.uint8))
    out_b1, meta_b1 = restorer.restore_image(
        tiled_img, tile_size=96, overlap=24, tile_batch=1, force=True, rectify=False
    )
    out_b2, meta_b2 = restorer.restore_image(
        tiled_img, tile_size=96, overlap=24, tile_batch=2, force=True, rectify=False
    )
    assert meta_b1["restored"] is True and meta_b2["restored"] is True
    diff = np.abs(np.asarray(out_b1, dtype=np.int16) - np.asarray(out_b2, dtype=np.int16)).max()
    assert int(diff) <= 1, f"Tiled batching mismatch: max pixel diff {diff}"


# ---------------------------------------------------------------------------
# PyTorch vs ONNX Parity & Export Roundtrip Tests (.venv-ml)
# ---------------------------------------------------------------------------


def test_cell_pytorch_vs_onnx_exact_parity_real_crops():
    torch = pytest.importorskip("torch")
    from diga.models.cell_ocr import BOS_ID, DigaCellRecognizer, preprocess_cell_batch

    cell_dir = WEIGHTS_DIR / "diga_cell"
    if not (cell_dir / "best.pt").exists() or not (cell_dir / "encoder.onnx").exists():
        pytest.skip("Both PyTorch and ONNX cell weights are required for parity test")

    prev_threads = torch.get_num_threads()
    if prev_threads > 4:
        torch.set_num_threads(4)
    try:
        crops, _ = _load_real_test_crops(32)
        pt_rec = DigaCellRecognizer(checkpoint=cell_dir / "best.pt", device="cpu")
        onnx_rec = OnnxCellRecognizer(cell_dir, variant="fp32", num_threads=4)

        # 1. Exact preprocessing parity
        pt_batch = preprocess_cell_batch(
            crops[:8], target_h=pt_rec.img_h, max_w=pt_rec.img_w, device="cpu", normalize=True
        )
        np_batch = prepare_cell_batch_numpy(
            crops[:8], target_h=onnx_rec.img_h, max_w=onnx_rec.img_w, normalize=True
        )
        assert float(np.abs(pt_batch.numpy() - np_batch).max()) < 1e-6

        # 2. Raw encoder & decoder step logit parity (< 1e-3)
        with torch.inference_mode():
            pt_mem, _, pt_cat = pt_rec.model.encode_image(pt_batch, normalized=True)
        ort_mem, ort_cat, ort_ck, ort_cv = onnx_rec.encoder_sess.run(None, {"images": np_batch})
        assert float(np.abs(pt_mem.numpy() - ort_mem).max()) < 1e-3
        assert float(np.abs(pt_cat.numpy() - ort_cat).max()) < 1e-3

        # Step 0 raw logits vs PyTorch forward([BOS])
        tok0 = torch.full((8, 1), BOS_ID, dtype=torch.long)
        with torch.inference_mode():
            x0 = pt_rec.model.tok_emb(tok0) + pt_rec.model.dec_pos[:, :1, :]
            causal0 = torch.zeros((1, 1), dtype=torch.bool)
            h0 = pt_rec.model.decoder(x0, pt_mem, tgt_mask=causal0)
            pt_logits0 = pt_rec.model.lm_head(pt_rec.model.dec_norm(h0[:, 0, :])).numpy()

        pk0 = np.zeros((onnx_rec.n_layers, 8, onnx_rec.n_heads, 0, onnx_rec.head_dim), dtype=np.float32)
        pv0 = np.zeros_like(pk0)
        ort_logits0, pk1, pv1 = onnx_rec.decoder_sess.run(
            ["logits", "present_k", "present_v"],
            {
                "tok_id": tok0.numpy(),
                "pos": np.array([0], dtype=np.int64),
                "cross_k": ort_ck,
                "cross_v": ort_cv,
                "past_k": pk0,
                "past_v": pv0,
            },
        )
        max_logit_diff = float(np.abs(pt_logits0 - ort_logits0).max())
        assert max_logit_diff < 1e-3, f"Step-0 max logit diff {max_logit_diff} >= 1e-3"

        # Step 1 raw logits with non-empty KV cache
        next_tok = ort_logits0.argmax(axis=-1, keepdims=True).astype(np.int64)
        tgt2 = torch.cat([tok0, torch.from_numpy(next_tok)], dim=1)
        with torch.inference_mode():
            x2 = pt_rec.model.tok_emb(tgt2) + pt_rec.model.dec_pos[:, :2, :]
            causal2 = torch.triu(torch.ones((2, 2), dtype=torch.bool), diagonal=1)
            h2 = pt_rec.model.decoder(x2, pt_mem, tgt_mask=causal2)
            pt_logits1 = pt_rec.model.lm_head(pt_rec.model.dec_norm(h2[:, 1, :])).numpy()

        ort_logits1, _, _ = onnx_rec.decoder_sess.run(
            ["logits", "present_k", "present_v"],
            {
                "tok_id": next_tok,
                "pos": np.array([1], dtype=np.int64),
                "cross_k": ort_ck,
                "cross_v": ort_cv,
                "past_k": pk1,
                "past_v": pv1,
            },
        )
        max_logit_diff1 = float(np.abs(pt_logits1 - ort_logits1).max())
        assert max_logit_diff1 < 1e-3, f"Step-1 max logit diff {max_logit_diff1} >= 1e-3"

        # 3. Full end-to-end string & confidence parity across 32 real crops
        pt_preds = pt_rec.predict_batch(crops, batch_size=16)
        ort_preds = onnx_rec.predict_batch(crops, batch_size=16)
        matches = sum(a.text == b.text for a, b in zip(pt_preds, ort_preds))
        parity = matches / len(crops)
        assert parity >= 0.995, f"String parity {parity:.4%} ({matches}/{len(crops)}) < 99.5%"
        max_conf_diff = max(abs(a.confidence - b.confidence) for a, b in zip(pt_preds, ort_preds))
        assert max_conf_diff < 1e-3, f"Confidence diff {max_conf_diff} >= 1e-3"
    finally:
        if prev_threads > 4:
            torch.set_num_threads(prev_threads)


def test_restore_pytorch_vs_onnx_exact_parity():
    torch = pytest.importorskip("torch")
    from diga.models.restore import DigaRestorer

    rest_dir = WEIGHTS_DIR / "diga_restore"
    if not (rest_dir / "best.pt").exists() or not (rest_dir / "model.onnx").exists():
        pytest.skip("Both PyTorch and ONNX restorer weights are required for parity test")

    prev_threads = torch.get_num_threads()
    if prev_threads > 4:
        torch.set_num_threads(4)
    try:
        pt_rest = DigaRestorer(checkpoint=rest_dir / "best.pt", device="cpu")
        ort_rest = OnnxRestorer(rest_dir, num_threads=4)

        rng = np.random.default_rng(99)
        # 1. Tensor-level exact parity on non-multiple-of-16 input
        x_np = rng.random((1, 3, 130, 165), dtype=np.float32)
        with torch.inference_mode():
            pt_out = pt_rest.net(torch.from_numpy(x_np)).numpy()
        ort_out = ort_rest.restore_tensor(x_np)
        max_diff = float(np.abs(pt_out - ort_out).max())
        assert max_diff < 1e-3, f"Restorer tensor max_abs_diff {max_diff} >= 1e-3"

        # 2. Tiled Hann-windowed image-level parity
        img = Image.fromarray(rng.integers(30, 230, (160, 192, 3), dtype=np.uint8))
        pt_img, pt_meta = pt_rest.restore_image(
            img, tile_size=96, overlap=24, tile_batch=2, force=True, rectify=False
        )
        ort_img, ort_meta = ort_rest.restore_image(
            img, tile_size=96, overlap=24, tile_batch=2, force=True, rectify=False
        )
        assert pt_meta["restored"] is True and ort_meta["restored"] is True
        px_diff = int(
            np.abs(np.asarray(pt_img, dtype=np.int16) - np.asarray(ort_img, dtype=np.int16)).max()
        )
        assert px_diff <= 1, f"Tiled image max uint8 pixel diff {px_diff} > 1"
    finally:
        if prev_threads > 4:
            torch.set_num_threads(prev_threads)


def test_export_onnx_roundtrip_synthetic_cell_restore_and_layout(tmp_path: Path):
    torch = pytest.importorskip("torch")
    from diga.models.cell_ocr import CellTokenizer, DEFAULT_CHARS, DigaCellNet, DigaCellRecognizer
    from diga.models.export_onnx import export_cell_onnx, export_layout_onnx, export_restore_onnx
    from diga.models.layout import DigaLayoutNet, LAYOUT_CLASSES
    from diga.models.restore import DigaRestoreNet, DigaRestorer

    torch.manual_seed(21)

    # 1. Synthetic DigaCellNet export + runner parity
    tok = CellTokenizer(DEFAULT_CHARS)
    cell_cfg = {
        "chars": tok.chars,
        "backbone": "convnext_atto",
        "d_model": 32,
        "dec_layers": 2,
        "nhead": 4,
        "max_len": 16,
        "img_h": 32,
        "img_w": 128,
    }
    cell_net = DigaCellNet(
        vocab_size=tok.vocab_size,
        backbone_name=cell_cfg["backbone"],
        d_model=cell_cfg["d_model"],
        dec_layers=cell_cfg["dec_layers"],
        nhead=cell_cfg["nhead"],
        max_len=cell_cfg["max_len"],
        pretrained=False,
        img_h=cell_cfg["img_h"],
        img_w=cell_cfg["img_w"],
    ).eval()
    cell_ckpt = tmp_path / "cell" / "best.pt"
    cell_ckpt.parent.mkdir(parents=True)
    torch.save({"model": cell_net.state_dict(), "config": cell_cfg, "temperature": 1.15}, cell_ckpt)

    cell_res = export_cell_onnx(cell_ckpt, out_dir=cell_ckpt.parent, verify=True)
    assert cell_res["verify"]["max_mem_diff"] < 1e-3
    assert cell_res["verify"]["max_cat_diff"] < 1e-3
    assert cell_res["verify"]["max_logit_diff"] < 1e-3

    rng = np.random.default_rng(5)
    synth_crops = [
        Image.fromarray(rng.integers(20, 240, (24, 80, 3), dtype=np.uint8)),
        Image.fromarray(rng.integers(20, 240, (28, 60), dtype=np.uint8), mode="L"),
    ]
    pt_preds = DigaCellRecognizer(cell_ckpt, device="cpu").predict_batch(synth_crops, max_steps=8)
    ort_preds = OnnxCellRecognizer(cell_ckpt.parent).predict_batch(synth_crops, max_steps=8)
    assert [p.text for p in pt_preds] == [p.text for p in ort_preds]

    # 2. Synthetic DigaRestoreNet export + runner parity
    rest_cfg = {"width": 8, "enc_blocks": [1, 1, 1, 1], "middle_blocks": 1, "dec_blocks": [1, 1, 1, 1]}
    rest_net = DigaRestoreNet(
        width=8, enc_blocks=(1, 1, 1, 1), middle_blocks=1, dec_blocks=(1, 1, 1, 1)
    ).eval()
    rest_ckpt = tmp_path / "restore" / "best.pt"
    rest_ckpt.parent.mkdir(parents=True)
    torch.save({"model": rest_net.state_dict(), "config": rest_cfg}, rest_ckpt)

    rest_res = export_restore_onnx(rest_ckpt, out_dir=rest_ckpt.parent, verify=True)
    assert rest_res["verify"]["max_abs_diff"] < 1e-3

    img = Image.fromarray(rng.integers(30, 230, (70, 93, 3), dtype=np.uint8))
    pt_out, _ = DigaRestorer(rest_ckpt, device="cpu").restore_image(img, force=True, rectify=False)
    ort_out, _ = OnnxRestorer(rest_ckpt.parent).restore_image(img, force=True, rectify=False)
    assert int(np.abs(np.asarray(pt_out, dtype=np.int16) - np.asarray(ort_out, dtype=np.int16)).max()) <= 1

    # 3. Synthetic DigaLayoutNet export hook verification
    lay_cfg = {
        "backbone": "convnext_atto",
        "fpn_dim": 32,
        "classes": list(LAYOUT_CLASSES),
        "db_k": 50.0,
        "input_size": 256,
    }
    lay_net = DigaLayoutNet(
        backbone_name=lay_cfg["backbone"],
        pretrained=False,
        fpn_dim=lay_cfg["fpn_dim"],
        num_classes=len(LAYOUT_CLASSES),
        db_k=lay_cfg["db_k"],
    ).eval()
    lay_ckpt = tmp_path / "layout" / "best.pt"
    lay_ckpt.parent.mkdir(parents=True)
    torch.save({"model": lay_net.state_dict(), "config": lay_cfg}, lay_ckpt)

    lay_res = export_layout_onnx(lay_ckpt, out_dir=lay_ckpt.parent, verify=True)
    assert Path(lay_res["model"]).exists()
    assert Path(lay_res["meta"]).exists()
    for out_name, diff in lay_res["verify"].items():
        assert diff < 1e-3, f"Layout ONNX output {out_name} diff {diff} >= 1e-3"

    from diga.models.layout import DigaLayoutDetector

    lay_img = _make_clean_scan(256, 256)
    pt_lay = DigaLayoutDetector(lay_ckpt, device="cpu").detect(lay_img)
    ort_det = OnnxLayoutDetector(lay_ckpt.parent)
    ort_raw = ort_det.sess.run(
        ["region_sem_logits", "region_core_logits", "line_prob_logits"],
        {"images": np.zeros((1, 3, 256, 256), dtype=np.float32)},
    )
    assert ort_raw[0].shape == (1, len(LAYOUT_CLASSES), 64, 64)
    assert ort_raw[1].shape == (1, len(LAYOUT_CLASSES), 64, 64)
    assert ort_raw[2].shape == (1, 1, 128, 128)
    ort_lay = ort_det.detect(lay_img)
    assert pt_lay.img_size == ort_lay.img_size == (256, 256)
    assert [(r.label, r.box) for r in pt_lay.regions] == [(r.label, r.box) for r in ort_lay.regions]
    assert [ln.box for ln in pt_lay.lines] == [ln.box for ln in ort_lay.lines]


# ---------------------------------------------------------------------------
# End-to-End Zero-Torch CPU Wiring Tests (DigaSuite, diga_bridge, CLI)
# ---------------------------------------------------------------------------


def _write_synthetic_layout_onnx(dst_dir: Path, input_size: int = 128) -> Path:
    """Write a minimal valid ONNX layout graph + meta.json with zero torch/onnx imports."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    grid = input_size // 4
    line_grid = input_size // 2

    def _varint(n: int) -> bytes:
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    def _f_varint(num: int, val: int) -> bytes:
        return _varint((num << 3) | 0) + _varint(val)

    def _f_bytes(num: int, data: bytes) -> bytes:
        return _varint((num << 3) | 2) + _varint(len(data)) + data

    def _tensor(name: str, arr: np.ndarray) -> bytes:
        a = np.ascontiguousarray(arr, dtype=np.float32)
        buf = bytearray()
        for d in a.shape:
            buf += _f_varint(1, int(d))
        buf += _f_varint(2, 1)
        buf += _f_bytes(8, name.encode())
        buf += _f_bytes(9, a.tobytes())
        return bytes(buf)

    def _vinfo(name: str, dims: list[int | str]) -> bytes:
        sbuf = bytearray()
        for d in dims:
            dbuf = _f_varint(1, d) if isinstance(d, int) else _f_bytes(2, d.encode())
            sbuf += _f_bytes(1, dbuf)
        tt = _f_varint(1, 1) + _f_bytes(2, bytes(sbuf))
        return _f_bytes(1, name.encode()) + _f_bytes(2, _f_bytes(1, tt))

    def _node(op_type: str, inputs: list[str], outputs: list[str], attrs: list[bytes] = ()) -> bytes:
        b = bytearray()
        for x in inputs:
            b += _f_bytes(1, x.encode())
        for y in outputs:
            b += _f_bytes(2, y.encode())
        b += _f_bytes(4, op_type.encode())
        for a in attrs:
            b += _f_bytes(5, a)
        return bytes(b)

    def _attr_ints(name: str, vals: list[int]) -> bytes:
        b = _f_bytes(1, name.encode()) + _f_varint(20, 7)
        for v in vals:
            b += _f_varint(7, v)
        return b

    def _attr_int(name: str, val: int) -> bytes:
        return _f_bytes(1, name.encode()) + _f_varint(20, 2) + _f_varint(3, val)

    sem = np.full((1, 6, grid, grid), -6.0, dtype=np.float32)
    sem[0, 0, 4:24, 3:29] = 6.0  # class 0 = table
    core = np.full((1, 6, grid, grid), -6.0, dtype=np.float32)
    core[0, 0, 6:22, 6:26] = 6.0
    line = np.full((1, 1, line_grid, line_grid), -6.0, dtype=np.float32)
    line[0, 0, 16:22, 10:54] = 6.0
    zero = np.array([0.0], dtype=np.float32)

    nodes = [
        _node("ReduceMean", ["images"], ["m"], [_attr_ints("axes", [0, 1, 2, 3]), _attr_int("keepdims", 0)]),
        _node("Mul", ["m", "zero"], ["z"]),
        _node("Add", ["c_sem", "z"], ["region_sem_logits"]),
        _node("Add", ["c_core", "z"], ["region_core_logits"]),
        _node("Add", ["c_line", "z"], ["line_prob_logits"]),
    ]
    graph = bytearray()
    for nd in nodes:
        graph += _f_bytes(1, nd)
    graph += _f_bytes(2, b"synth_layout")
    for nm, arr in (("zero", zero), ("c_sem", sem), ("c_core", core), ("c_line", line)):
        graph += _f_bytes(5, _tensor(nm, arr))
    graph += _f_bytes(11, _vinfo("images", ["B", 3, input_size, input_size]))
    graph += _f_bytes(12, _vinfo("region_sem_logits", [1, 6, grid, grid]))
    graph += _f_bytes(12, _vinfo("region_core_logits", [1, 6, grid, grid]))
    graph += _f_bytes(12, _vinfo("line_prob_logits", [1, 1, line_grid, line_grid]))

    opset = _f_bytes(1, b"") + _f_varint(2, 13)
    model_bytes = _f_varint(1, 7) + _f_bytes(8, opset) + _f_bytes(7, bytes(graph))

    onnx_path = dst_dir / "model.onnx"
    onnx_path.write_bytes(model_bytes)
    meta = {
        "model_type": "diga_layout",
        "variant": "fp32",
        "model_file": "model.onnx",
        "variants": {"fp32": "model.onnx"},
        "normalized_input": True,
        "input_size": input_size,
        "stride_divisor": 32,
        "region_stride": 4,
        "line_stride": 2,
        "classes": ["table", "heading", "running_head", "footnote", "paragraph", "figure"],
        "line_unclip_alpha": 0.40,
    }
    (dst_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return onnx_path


def test_suite_and_bridge_cpu_mode_imports_zero_torch(monkeypatch, tmp_path: Path):
    from diga.models import diga_bridge

    # 1. resolve_device honors DIGA_DEVICE and CUDA_VISIBLE_DEVICES=""
    monkeypatch.setenv("DIGA_DEVICE", "cpu")
    assert diga_bridge.resolve_device() == "cpu"
    monkeypatch.setenv("DIGA_DEVICE", "cuda")
    assert diga_bridge.resolve_device() == "cuda"
    monkeypatch.setenv("DIGA_DEVICE", "auto")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    assert diga_bridge.resolve_device() == "cpu"

    # 2. Default GPU lock path uses ~/.cache/dig-a/locks/gpu.lock and honors DIGA_GPU_LOCK
    monkeypatch.delenv("DIGA_GPU_LOCK", raising=False)
    assert diga_bridge._gpu_lock_path() == Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"
    custom_lock = tmp_path / "custom.lock"
    monkeypatch.setenv("DIGA_GPU_LOCK", str(custom_lock))
    assert diga_bridge._gpu_lock_path() == custom_lock

    # 3. Clean subprocess proves DigaSuite + diga_bridge load OnnxCellRecognizer + OnnxRestorer with zero torch
    import importlib.util

    has_real_onnx = (
        (WEIGHTS_DIR / "diga_cell" / "encoder.onnx").is_file()
        and (WEIGHTS_DIR / "diga_cell" / "meta.json").is_file()
        and (WEIGHTS_DIR / "diga_restore" / "model.onnx").is_file()
    )
    block_torch_prelude = (
        "import importlib.abc, sys\n"
        "class _BlockML(importlib.abc.MetaPathFinder):\n"
        "    def __init__(self, orig):\n"
        "        self._orig = orig\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if name.split('.', 1)[0] in ('torch', 'timm', 'rapidfuzz'):\n"
        "            return None\n"
        "        for f in self._orig:\n"
        "            spec = f.find_spec(name, path, target)\n"
        "            if spec is not None:\n"
        "                return spec\n"
        "        return None\n"
        "sys.meta_path[:] = [_BlockML(list(sys.meta_path))]\n"
        if importlib.util.find_spec("torch") is not None
        else "import sys\n"
    )
    env = dict(os.environ)
    src_path = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_path
    env["DIGA_DEVICE"] = "cpu"
    env["CUDA_VISIBLE_DEVICES"] = ""
    env["DIGA_MODELS_DIR"] = str(WEIGHTS_DIR)
    env["DIGA_MODELS_PYTHON"] = "off"
    env["DIGA_VLM_SERVER"] = "http://127.0.0.1:18795"

    script = (
        block_torch_prelude
        + "from pathlib import Path\n"
        "import numpy as np\n"
        "from PIL import Image\n"
        "from diga.models import diga_bridge, suite, vlm_reader\n"
        "from diga.models.layout import LAYOUT_CLASSES, LayoutResult, decode_regions, decode_lines\n"
        "from diga.models.onnx_runners import OnnxCellRecognizer, OnnxLayoutDetector, OnnxRestorer\n"
        "assert 'torch' not in sys.modules, 'torch imported at module import'\n"
        "assert 'timm' not in sys.modules, 'timm imported at module import'\n"
        "assert diga_bridge.resolve_device() == 'cpu'\n"
        f"has_real = {has_real_onnx!r}\n"
        "if has_real:\n"
        "    assert diga_bridge.onnx_cell_available()\n"
        "    assert diga_bridge.onnx_restore_available()\n"
        "    class _StubSrv:\n"
        "        total_slots = 1\n"
        "        def generate(self, img, prompt, **kw):\n"
        "            if kw.get('cache_prompt') is False:\n"
        "                return '1234'\n"
        "            return (\n"
        "                'COLS: label[40-260] | c01[320-480]\\n'\n"
        "                'R 80-130 | France | 1234\\n'\n"
        "                'R 150-200 {total} | Total | 1234\\n'\n"
        "            )\n"
        "    vlm_reader._LlamaServerClient.connect = classmethod(lambda cls, url=None: _StubSrv())\n"
        "    diga_bridge._vlm_server_live = lambda timeout=0.5: True\n"
        "    readers = diga_bridge.available_readers()\n"
        "    assert readers['diga-suite:4bit']['available'] is True\n"
        "    assert readers['diga-suite:4bit']['mode'] == 'in-process-cpu'\n"
        "    s = suite.DigaSuite(device='cpu', enable_restore=True, enable_cell=True, enable_arbitration=True)\n"
        "    assert isinstance(s.cell_ocr, OnnxCellRecognizer)\n"
        "    rest = s._get_restorer()\n"
        "    assert isinstance(rest, OnnxRestorer)\n"
        "    shared_cell = diga_bridge._get_shared_cell_recognizer(Path(diga_bridge.models_dir()) / 'diga_cell' / 'best.pt', device='cpu')\n"
        "    shared_rest = diga_bridge._get_shared_restorer(Path(diga_bridge.models_dir()) / 'diga_restore' / 'best.pt', device='cpu')\n"
        "    assert isinstance(shared_cell, OnnxCellRecognizer)\n"
        "    assert isinstance(shared_rest, OnnxRestorer)\n"
        "    arr = np.full((300, 400, 3), 245, dtype=np.uint8)\n"
        "    arr[28:38, 20:100] = 30\n"
        "    arr[28:38, 130:190] = 30\n"
        "    res = s.extract_table(Image.fromarray(arr))\n"
        "    assert len(res.rows) == 2, f'unexpected rows: {res.rows}'\n"
        "    assert res.rows[0][0] == 'France', f'unexpected row 0: {res.rows[0]}'\n"
        "    assert 'torch' not in sys.modules, 'torch imported during CPU DigaSuite execution'\n"
        "    assert 'timm' not in sys.modules, 'timm imported during CPU DigaSuite execution'\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_onnx_layout_detector_synthetic_roundtrip(monkeypatch, tmp_path: Path):
    import pymupdf
    from diga import cli
    from diga.models import diga_bridge
    from diga.models.layout import LayoutResult

    lay_dir = tmp_path / "weights" / "diga_layout"
    onnx_path = _write_synthetic_layout_onnx(lay_dir, input_size=128)

    # 1. Direct OnnxLayoutDetector.detect() returns valid LayoutResult with table region + text line
    det = OnnxLayoutDetector(lay_dir)
    img = _make_clean_scan(320, 400)
    res = det.detect(img)
    assert isinstance(res, LayoutResult)
    assert res.img_size == (320, 400)
    assert res.sec >= 0.0
    assert any(r.label == "table" and r.score > 0.9 for r in res.regions)
    assert len(res.lines) >= 1
    assert res.lines[0].score > 0.9

    # Loading via sibling .onnx path matches directory loading
    res_direct = OnnxLayoutDetector.load(onnx_path).detect(img)
    assert [(r.label, r.box) for r in res_direct.regions] == [(r.label, r.box) for r in res.regions]
    assert [ln.box for ln in res_direct.lines] == [ln.box for ln in res.lines]

    # 2. diga_bridge.detect_layout runs in-process on CPU ONNX with zero torch and zero _gpu_lock
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    monkeypatch.setenv("DIGA_DEVICE", "cpu")
    monkeypatch.setenv("DIGA_MODELS_PYTHON", "off")
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)
    monkeypatch.delenv("DIGA_FORCE_ML_SUBPROCESS", raising=False)
    monkeypatch.setattr(diga_bridge, "_CACHED_LAYOUT_DETECTOR", None)
    monkeypatch.setattr(diga_bridge, "_CACHED_LAYOUT_CKPT", None)

    def _forbid_gpu_lock(*_a, **_kw):
        raise AssertionError("_gpu_lock must not be called in CPU ONNX layout mode")

    monkeypatch.setattr(diga_bridge, "_gpu_lock", _forbid_gpu_lock)

    pdf_path = tmp_path / "lay.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=600)
    pg.insert_text((50, 80), "Table 1  1234")
    doc.save(str(pdf_path))
    doc.close()
    assert cli.main(["add", str(pdf_path), "--slug", "lay-cpu-book", "--from", "test"]) == 0

    assert diga_bridge.onnx_layout_available() is True
    assert diga_bridge.layout_available() is True
    out = diga_bridge.detect_layout("lay-cpu-book", 1, dpi=100)
    assert out["model"] == "diga-layout"
    assert any(r["label"] == "table" for r in out["regions"])
    assert len(out["lines"]) >= 1


def test_models_status_reports_cpu_and_onnx_readiness(monkeypatch, tmp_path: Path, capsys):
    from diga import cli
    from diga.models import diga_bridge

    wdir = tmp_path / "weights"
    (wdir / "diga_cell").mkdir(parents=True)
    for fname in ("meta.json", "encoder.onnx", "decoder_step.onnx", "encoder_int8.onnx", "decoder_step_int8.onnx"):
        (wdir / "diga_cell" / fname).write_bytes(b"ok")
    (wdir / "diga_restore").mkdir(parents=True)
    (wdir / "diga_restore" / "model.onnx").write_bytes(b"ok")
    cpu_srv = wdir / "llama_cpp_cpu" / "llama-server"
    cpu_srv.parent.mkdir(parents=True)
    cpu_srv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cpu_srv.chmod(cpu_srv.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_MODELS_DIR", str(wdir))
    monkeypatch.setenv("DIGA_DEVICE", "cpu")
    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    monkeypatch.setenv("DIGA_MODELS_PYTHON", "off")
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)

    assert diga_bridge.cpu_llama_server_path() == cpu_srv
    assert cli.main(["models", "status", "--json"]) == 0
    out = capsys.readouterr().out

    assert "device          : cpu (DIGA_DEVICE=cpu)" in out
    assert "diga-cell ONNX   : ready (FP32 + INT8)" in out
    assert "diga-restore ONNX: ready (FP32)" in out
    assert "diga-layout ONNX : missing" in out
    assert "CPU ready" in out

    data = json.loads(out[out.index("{") :])
    assert data["device"] == "cpu"
    assert data["diga_device_env"] == "cpu"
    assert data["onnxruntime"] is True
    assert data["onnx"]["diga_cell"] == {"ready": True, "variants": ["FP32", "INT8"]}
    assert data["onnx"]["diga_restore"] == {"ready": True, "variants": ["FP32"]}
    assert data["onnx"]["diga_layout"] == {"ready": False, "path": None}
    assert data["llama_server"]["cpu_binary"] == str(cpu_srv)
    assert data["llama_server"]["gpu_binary"] is None

    # Adding diga_layout/model.onnx flips diga-layout ONNX readiness to True
    lay_onnx = _write_synthetic_layout_onnx(wdir / "diga_layout", input_size=128)
    assert cli.main(["models", "status", "--json"]) == 0
    out2 = capsys.readouterr().out
    data2 = json.loads(out2[out2.index("{") :])
    assert data2["onnx"]["diga_layout"] == {"ready": True, "path": str(lay_onnx)}
    assert data2["diga_layout"]["available"] is True
