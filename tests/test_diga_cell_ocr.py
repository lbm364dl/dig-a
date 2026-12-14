"""Tests for DigaCellNet preprocessing, KV-cached decoding, and checkpoint compatibility."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image
import pytest
torch = pytest.importorskip("torch")

from diga.models.cell_ocr import (
    BOS_ID,
    CATEGORIES,
    CellPrediction,
    CellTokenizer,
    DEFAULT_CHARS,
    DigaCellNet,
    DigaCellRecognizer,
    EOS_ID,
    IMAGENET_MEAN,
    IMAGENET_STD,
    preprocess_cell_batch,
    preprocess_cell_image,
)


def _reference_preprocess_single(
    img: Image.Image, target_h: int = 64, max_w: int = 384, *, normalize: bool = True
) -> np.ndarray:
    """Naive single-crop reference matching the original (arr / 255.0 - mean) / std math."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    new_w = max(8, min(max_w, int(round(w * (target_h / max(1, h))))))
    resized = rgb.resize((new_w, target_h), Image.Resampling.BICUBIC)
    arr = np.array(resized, dtype=np.float32) / 255.0
    border = np.concatenate([arr[:, :2, :].reshape(-1, 3), arr[:, -2:, :].reshape(-1, 3)], axis=0)
    bg = np.median(border, axis=0)
    canvas = np.broadcast_to(bg[None, None, :], (target_h, max_w, 3)).copy()
    canvas[:, :new_w, :] = arr
    chw = canvas.transpose(2, 0, 1)
    if normalize:
        mean = np.asarray(IMAGENET_MEAN, dtype=np.float32)[:, None, None]
        std = np.asarray(IMAGENET_STD, dtype=np.float32)[:, None, None]
        chw = (chw - mean) / std
    return chw


def _diverse_crops(seed: int = 42) -> list[Image.Image]:
    """Cover grayscale, RGB, RGBA, 1-bit, tiny, wide, tall, exact-fit, and half-integer median."""
    rng = np.random.default_rng(seed)
    half_int_arr = np.vstack(
        [
            np.full((32, 48, 3), 240, dtype=np.uint8),
            np.full((32, 48, 3), 241, dtype=np.uint8),
        ]
    )
    half_int_gray = np.vstack(
        [
            np.full((32, 48), 210, dtype=np.uint8),
            np.full((32, 48), 211, dtype=np.uint8),
        ]
    )
    return [
        Image.fromarray(rng.integers(20, 250, (28, 90), dtype=np.uint8), mode="L"),
        Image.fromarray(rng.integers(20, 250, (64, 384), dtype=np.uint8), mode="L"),
        Image.fromarray(rng.integers(20, 250, (32, 120, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (64, 384, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (1, 1, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (2, 2), dtype=np.uint8), mode="L"),
        Image.fromarray(rng.integers(20, 250, (3, 5, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (20, 900, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (400, 10, 3), dtype=np.uint8), mode="RGB"),
        Image.fromarray(rng.integers(20, 250, (240, 12), dtype=np.uint8), mode="L"),
        Image.fromarray(rng.integers(20, 250, (30, 80, 4), dtype=np.uint8), mode="RGBA"),
        Image.fromarray(rng.integers(0, 256, (30, 80), dtype=np.uint8), mode="L").convert("1"),
        Image.fromarray(half_int_arr, mode="RGB"),
        Image.fromarray(half_int_gray, mode="L"),
    ]


def _make_tiny_net(
    vocab_size: int | None = None,
    *,
    max_len: int = 16,
    img_h: int = 32,
    img_w: int = 128,
    seed: int = 17,
) -> DigaCellNet:
    torch.manual_seed(seed)
    tok = CellTokenizer(DEFAULT_CHARS)
    return DigaCellNet(
        vocab_size=vocab_size or tok.vocab_size,
        backbone_name="convnext_atto",
        d_model=32,
        dec_layers=2,
        nhead=4,
        max_len=max_len,
        pretrained=False,
        img_h=img_h,
        img_w=img_w,
    ).eval()


@pytest.mark.parametrize("normalize", [False, True])
def test_preprocess_batch_matches_reference_single_crop_cpu(normalize: bool):
    crops = _diverse_crops()
    ref = np.stack(
        [_reference_preprocess_single(im, target_h=64, max_w=384, normalize=normalize) for im in crops],
        axis=0,
    )
    got = preprocess_cell_batch(crops, target_h=64, max_w=384, device="cpu", normalize=normalize)

    assert got.dtype == torch.float32
    assert got.device.type == "cpu"
    assert got.is_contiguous()
    assert tuple(got.shape) == (len(crops), 3, 64, 384)
    max_diff = float(np.abs(got.numpy() - ref).max())
    assert max_diff < 1e-5, f"max abs diff {max_diff} >= 1e-5 (normalize={normalize})"

    if not normalize:
        for i, im in enumerate(crops):
            single = preprocess_cell_image(im, target_h=64, max_w=384).transpose(2, 0, 1)
            assert float(np.abs(single - ref[i]).max()) < 1e-5


@pytest.mark.parametrize("normalize", [False, True])
def test_preprocess_batch_matches_reference_cuda(normalize: bool):
    if not torch.cuda.is_available():
        pytest.skip("CUDA unavailable")

    crops = _diverse_crops()
    ref = np.stack(
        [_reference_preprocess_single(im, target_h=64, max_w=384, normalize=normalize) for im in crops],
        axis=0,
    )
    got = preprocess_cell_batch(crops, target_h=64, max_w=384, device="cuda", normalize=normalize)

    assert got.dtype == torch.float32
    assert got.device.type == "cuda"
    assert got.is_contiguous()
    assert tuple(got.shape) == (len(crops), 3, 64, 384)
    assert float(np.abs(got.cpu().numpy() - ref).max()) < 1e-5

    # Also exercise the full-width (no-padding) fast path on GPU.
    full_w = [
        Image.fromarray(np.full((64, 384, 3), 180, dtype=np.uint8), mode="RGB"),
        Image.fromarray(np.full((32, 400), 90, dtype=np.uint8), mode="L"),
    ]
    ref_fw = np.stack(
        [_reference_preprocess_single(im, target_h=64, max_w=384, normalize=normalize) for im in full_w],
        axis=0,
    )
    got_fw = preprocess_cell_batch(full_w, target_h=64, max_w=384, device="cuda", normalize=normalize)
    assert float(np.abs(got_fw.cpu().numpy() - ref_fw).max()) < 1e-5


def test_preprocess_batch_empty():
    out = preprocess_cell_batch([], target_h=32, max_w=128, device="cpu", normalize=True)
    assert tuple(out.shape) == (0, 3, 32, 128)
    assert out.dtype == torch.float32


def test_greedy_decode_empty_and_zero_steps():
    net = _make_tiny_net(max_len=12)

    empty = torch.empty((0, 3, 32, 128), dtype=torch.float32)
    ids, probs, runners, cat_p = net.greedy_decode_batch(empty, max_steps=8)
    assert ids == []
    assert probs == []
    assert runners == []
    assert tuple(cat_p.shape) == (0, len(CATEGORIES))

    one = torch.rand(1, 3, 32, 128)
    ids0, probs0, runners0, cat_p0 = net.greedy_decode_batch(one, max_steps=0)
    assert ids0 == [[]]
    assert probs0 == [[]]
    assert runners0 == [[]]
    assert tuple(cat_p0.shape) == (1, len(CATEGORIES))
    assert float(cat_p0.sum().item()) == pytest.approx(1.0, abs=1e-5)


def test_greedy_decode_single_item_and_matches_forward_reference():
    net = _make_tiny_net(max_len=12, seed=23)
    with torch.no_grad():
        net.lm_head.bias.zero_()
        net.lm_head.bias[EOS_ID] = 0.8

    imgs = torch.rand(1, 3, 32, 128)
    ids_b, probs_b, run_b, cat_p = net.greedy_decode_batch(imgs, max_steps=8)
    assert len(ids_b) == 1
    assert tuple(cat_p.shape) == (1, len(CATEGORIES))
    assert float(cat_p[0].sum().item()) == pytest.approx(1.0, abs=1e-5)

    # Compare KV-cached greedy decoding step-by-step against standard net.forward().
    ref_ids: list[int] = []
    ref_probs: list[float] = []
    ref_runners: list[tuple[int, float]] = []
    cur = torch.tensor([[BOS_ID]], dtype=torch.long)
    temp = float(net.temperature.item())
    with torch.inference_mode():
        for _ in range(8):
            logits, _, _ = net(imgs, cur)
            step_probs = torch.softmax(logits[:, -1, :].float() / temp, dim=-1)
            top2_p, top2_i = step_probs.topk(2, dim=-1)
            tid = int(top2_i[0, 0].item())
            if tid == EOS_ID:
                break
            ref_ids.append(tid)
            ref_probs.append(float(top2_p[0, 0].item()))
            ref_runners.append((int(top2_i[0, 1].item()), float(top2_p[0, 1].item())))
            cur = torch.cat([cur, top2_i[:, :1]], dim=1)

    assert ids_b[0] == ref_ids
    assert probs_b[0] == pytest.approx(ref_probs, abs=1e-5)
    assert [r[0] for r in run_b[0]] == [r[0] for r in ref_runners]
    assert [r[1] for r in run_b[0]] == pytest.approx([r[1] for r in ref_runners], abs=1e-5)
    for p_top, (rid, p_run), tid in zip(probs_b[0], run_b[0], ids_b[0]):
        assert rid != tid
        assert 0.0 <= p_run <= p_top <= 1.0


def test_greedy_decode_early_eos_compaction_and_normalized_equivalence():
    net = _make_tiny_net(max_len=16, seed=99)
    with torch.no_grad():
        net.lm_head.bias.zero_()
        net.lm_head.bias[EOS_ID] = 1.65

    torch.manual_seed(99)
    imgs = torch.rand(4, 3, 32, 128)
    b_ids, b_probs, b_run, b_cat = net.greedy_decode_batch(imgs, max_steps=12)

    lengths = [len(seq) for seq in b_ids]
    assert len(set(lengths)) >= 2 or min(lengths) < 12

    for i in range(imgs.shape[0]):
        s_ids, s_probs, s_run, s_cat = net.greedy_decode_batch(imgs[i : i + 1], max_steps=12)
        assert b_ids[i] == s_ids[0]
        assert b_probs[i] == pytest.approx(s_probs[0], abs=1e-5)
        assert [r[0] for r in b_run[i]] == [r[0] for r in s_run[0]]
        assert [r[1] for r in b_run[i]] == pytest.approx([r[1] for r in s_run[0]], abs=1e-5)
        assert torch.allclose(b_cat[i], s_cat[0], atol=1e-5)

    # Pre-normalized input with normalized=True must match raw [0, 1] input with normalized=False.
    mean = torch.tensor(IMAGENET_MEAN, dtype=torch.float32).view(1, 3, 1, 1)
    std = torch.tensor(IMAGENET_STD, dtype=torch.float32).view(1, 3, 1, 1)
    imgs_norm = (imgs - mean) / std
    n_ids, n_probs, n_run, n_cat = net.greedy_decode_batch(imgs_norm, max_steps=12, normalized=True)
    assert n_ids == b_ids
    for i in range(imgs.shape[0]):
        assert n_probs[i] == pytest.approx(b_probs[i], abs=1e-5)
        assert [r[0] for r in n_run[i]] == [r[0] for r in b_run[i]]
    assert torch.allclose(n_cat, b_cat, atol=1e-5)


def test_greedy_decode_max_len_termination():
    net = _make_tiny_net(max_len=7, seed=11)
    # Suppress EOS completely so decoding must terminate at max_steps / model.max_len.
    with torch.no_grad():
        net.lm_head.bias.zero_()
        net.lm_head.bias[EOS_ID] = -100.0

    imgs = torch.rand(2, 3, 32, 128)

    # Requesting fewer steps than max_len stops at max_steps.
    ids_short, probs_short, run_short, _ = net.greedy_decode_batch(imgs, max_steps=4)
    assert [len(s) for s in ids_short] == [4, 4]
    assert [len(p) for p in probs_short] == [4, 4]
    assert [len(r) for r in run_short] == [4, 4]

    # Requesting more steps than model.max_len safely clamps to model.max_len instead of crashing.
    ids_cap, probs_cap, run_cap, _ = net.greedy_decode_batch(imgs, max_steps=20)
    assert [len(s) for s in ids_cap] == [7, 7]
    assert [len(p) for p in probs_cap] == [7, 7]
    assert [len(r) for r in run_cap] == [7, 7]


def test_greedy_decode_temperature_scaling_and_has_key_prob(tmp_path: Path):
    net = _make_tiny_net(max_len=10, seed=31)
    key_idx = CATEGORIES.index("key")
    blank_idx = CATEGORIES.index("blank")
    with torch.no_grad():
        net.lm_head.bias.zero_()
        net.lm_head.bias[EOS_ID] = -50.0
        # Make one character clearly favored with a non-trivial margin so temperature shifts probs.
        net.lm_head.weight.mul_(0.1)
        net.lm_head.bias[10] = 2.0
        net.lm_head.bias[11] = 1.0

    imgs = torch.rand(2, 3, 32, 128)
    net.temperature.fill_(0.5)
    ids_cold, probs_cold, _, _ = net.greedy_decode_batch(imgs, max_steps=3)
    net.temperature.fill_(2.0)
    ids_warm, probs_warm, _, _ = net.greedy_decode_batch(imgs, max_steps=3)

    # Positive temperature scaling preserves greedy argmax but softens probabilities.
    assert ids_cold == ids_warm
    for pc, pw in zip(probs_cold[0], probs_warm[0]):
        assert pc > pw

    # Verify exact softmax(logits / T) match at step 0.
    with torch.inference_mode():
        logits0, _, _ = net(imgs[:1], torch.tensor([[BOS_ID]], dtype=torch.long))
        expected_p = float(torch.softmax(logits0[0, 0].float() / 2.0, dim=-1).max().item())
    assert probs_warm[0][0] == pytest.approx(expected_p, abs=1e-5)

    # Verify has_key_prob reflects the category head probability for "key".
    with torch.no_grad():
        final_cat: torch.nn.Linear = net.cat_head[-1]  # type: ignore[assignment]
        final_cat.weight.zero_()
        final_cat.bias.zero_()
        final_cat.bias[key_idx] = 8.0

    tok = CellTokenizer(DEFAULT_CHARS)
    ckpt = tmp_path / "key_test.pt"
    torch.save(
        {
            "model": net.state_dict(),
            "config": {
                "chars": tok.chars,
                "backbone": "convnext_atto",
                "d_model": 32,
                "dec_layers": 2,
                "nhead": 4,
                "max_len": 10,
                "img_h": 32,
                "img_w": 128,
            },
            "temperature": 2.0,
        },
        ckpt,
    )
    rec = DigaCellRecognizer.load(ckpt, device="cpu")
    crop = Image.new("RGB", (64, 24), (242, 240, 236))
    preds = rec.predict_batch([crop], max_steps=3)
    assert len(preds) == 1
    assert preds[0].category == "key"
    assert preds[0].has_key_prob > 0.99

    # Also verify blank cell confidence falls back to blank category probability when EOS fires immediately.
    with torch.no_grad():
        rec.model.lm_head.bias.zero_()
        rec.model.lm_head.bias[EOS_ID] = 20.0
        final_cat_loaded: torch.nn.Linear = rec.model.cat_head[-1]  # type: ignore[assignment]
        final_cat_loaded.bias.zero_()
        final_cat_loaded.bias[blank_idx] = 6.0
    blank_preds = rec.predict_batch([crop], max_steps=3)
    assert blank_preds[0].text == ""
    assert blank_preds[0].category == "blank"
    assert blank_preds[0].confidence > 0.98
    assert blank_preds[0].has_key_prob < 0.01


def test_state_dict_has_no_extra_non_persistent_keys():
    net = _make_tiny_net(max_len=12)
    sd = net.state_dict()
    assert "temperature" in sd
    for k in ("_img_mean", "_img_std", "_inv_255_std", "_mean_over_std"):
        assert k not in sd


def test_checkpoint_roundtrip_train_cell_v2_and_compat_variants(tmp_path: Path):
    tok = CellTokenizer(DEFAULT_CHARS)
    net = _make_tiny_net(vocab_size=tok.vocab_size, max_len=24, img_h=32, img_w=128, seed=7)
    net.temperature.fill_(1.45)

    # Exact schema written by train_cell.py v2 after calibration.
    cfg = {
        "chars": tok.chars,
        "backbone": "convnext_atto",
        "d_model": 32,
        "dec_layers": 2,
        "nhead": 4,
        "max_len": 24,
        "img_h": 32,
        "img_w": 128,
    }
    v2_ckpt = tmp_path / "best_v2.pt"
    torch.save(
        {
            "model": net.state_dict(),
            "config": cfg,
            "metrics": {"epoch": 1, "combined": 0.95},
            "temperature": 1.45,
            "final_val_clean": {"n": 10, "exact_acc": 0.96},
            "final_val_phone": {"n": 10, "exact_acc": 0.94},
        },
        v2_ckpt,
    )

    rec = DigaCellRecognizer.load(v2_ckpt, device="cpu")
    assert rec.img_h == 32
    assert rec.img_w == 128
    assert rec.tokenizer.chars == tok.chars
    assert float(rec.model.temperature.item()) == pytest.approx(1.45, abs=1e-6)
    assert rec.predict_batch([]) == []

    crops = _diverse_crops(seed=5)[:5]
    preds = rec.predict_batch(crops, batch_size=2, max_steps=6)
    assert len(preds) == 5
    for pred in preds:
        assert isinstance(pred, CellPrediction)
        assert isinstance(pred.text, str)
        assert 0.0 <= pred.confidence <= 1.0
        assert 0.0 <= pred.min_char_conf <= 1.0
        assert 0.0 <= pred.has_key_prob <= 1.0
        assert pred.category in CATEGORIES
        assert len(pred.char_confs) == len(pred.runner_ups)

    # Alternate schema: cfg + vocab list (itos) + state_dict without temperature buffer + top-level temperature.
    sd_no_temp = {k: v for k, v in net.state_dict().items() if k != "temperature"}
    alt_ckpt = tmp_path / "alt_v2.pt"
    torch.save(
        {
            "state_dict": sd_no_temp,
            "cfg": {
                "vocab": tok.itos,
                "backbone": "convnext_atto",
                "d_model": 32,
                "dec_layers": 2,
                "nhead": 4,
                "max_len": 24,
                "img_h": 32,
                "img_w": 128,
            },
            "temperature": 1.75,
        },
        alt_ckpt,
    )
    rec_alt = DigaCellRecognizer.load(alt_ckpt, device="cpu")
    assert rec_alt.tokenizer.chars == tok.chars
    assert float(rec_alt.model.temperature.item()) == pytest.approx(1.75, abs=1e-6)
    alt_preds = rec_alt.predict_batch(crops[:2], max_steps=6)
    assert len(alt_preds) == 2

    with pytest.raises(FileNotFoundError):
        DigaCellRecognizer.load(tmp_path / "missing.pt", device="cpu")


def test_real_weights_checkpoint_loads_if_present():
    ckpt = Path(__file__).resolve().parents[1] / "weights" / "diga_cell" / "best.pt"
    if not ckpt.exists():
        pytest.skip("Local weights/diga_cell/best.pt not present")
    rec = DigaCellRecognizer.load(ckpt, device="cpu")
    assert rec.img_h == 64 and rec.img_w == 384
    assert float(rec.model.temperature.item()) > 0.0
    crop = Image.new("RGB", (80, 28), (242, 240, 235))
    preds = rec.predict_batch([crop], max_steps=8)
    assert len(preds) == 1
    assert preds[0].category in CATEGORIES
