"""Unit & contract tests for DigaRestoreNet inference speed, tiled batching, and training flywheel."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import time

import cv2
import numpy as np
from PIL import Image
import pytest


@pytest.fixture(autouse=True)
def _require_torch():
    torch = pytest.importorskip("torch")
    prev_threads = torch.get_num_threads()
    if prev_threads > 4:
        torch.set_num_threads(4)
    try:
        yield torch
    finally:
        if prev_threads > 4:
            torch.set_num_threads(prev_threads)


def _make_clean_scan(w: int = 2400, h: int = 3200) -> Image.Image:
    """Synthetic crisp 350-DPI archival ledger scan."""
    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    for y in range(200, h - 200, 56):
        arr[y : y + 3, 150 : w - 150] = 35
        arr[y + 12 : y + 30, 200:700] = 25
        arr[y + 12 : y + 30, 1200:1550] = 25
        arr[y + 12 : y + 30, 1750:2100] = 25
    return Image.fromarray(arr)


def _make_dark_shadowed_phone_photo(w: int = 2400, h: int = 3200) -> Image.Image:
    """Synthetic handheld phone photo with warm cast, heavy shadow gradient, and dark desk border."""
    arr = np.full((h, w, 3), 185.0, dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = 1.0 - 0.45 * (xx / w) - 0.25 * (yy / h)
    arr[:, :, 0] *= grad * 1.08
    arr[:, :, 1] *= grad * 0.96
    arr[:, :, 2] *= grad * 0.78
    shadow = np.exp(-(((xx - w * 0.65) / (w * 0.28)) ** 2 + ((yy - h * 0.55) / (h * 0.30)) ** 2))
    arr *= 1.0 - 0.50 * shadow[:, :, None]
    by, bx = max(8, int(h * 0.03)), max(8, int(w * 0.03))
    arr[:by, :] = 30.0
    arr[-by:, :] = 30.0
    arr[:, :bx] = 30.0
    arr[:, -bx:] = 30.0
    for y in range(200, h - 200, 56):
        arr[y : y + 3, 150 : w - 150] *= 0.25
        arr[y + 12 : y + 30, 200:700] *= 0.22
        arr[y + 12 : y + 30, 1200:1550] *= 0.22
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def test_restore_docstring_and_param_count():
    from diga.models import restore as restore_mod
    from diga.models.restore import DigaRestoreNet

    assert "~19.4M params" in (restore_mod.__doc__ or "")
    assert "~7M params" not in (restore_mod.__doc__ or "")
    net = DigaRestoreNet()
    n_params = sum(p.numel() for p in net.parameters())
    assert 19_000_000 <= n_params <= 20_000_000


def test_assess_scan_quality_speed_and_separation():
    from diga.models.restore import assess_scan_quality

    clean = _make_clean_scan(2400, 3200)
    phone = _make_dark_shadowed_phone_photo(2400, 3200)

    # Warm-up one small call so OpenCV lazy init is excluded
    _ = assess_scan_quality(Image.new("RGB", (128, 128), (240, 240, 240)))

    clean_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        q_clean = assess_scan_quality(clean)
        clean_times.append((time.perf_counter() - t0) * 1000.0)
    med_clean_ms = sorted(clean_times)[1]

    phone_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        q_phone = assess_scan_quality(phone)
        phone_times.append((time.perf_counter() - t0) * 1000.0)
    med_phone_ms = sorted(phone_times)[1]

    assert med_clean_ms < 50.0, f"clean 2400x3200 assess_scan_quality median took {med_clean_ms:.1f}ms ({clean_times})"
    assert med_phone_ms < 50.0, f"phone 2400x3200 assess_scan_quality median took {med_phone_ms:.1f}ms ({phone_times})"
    assert q_clean.needs_restore is False
    assert q_clean.needs_rectify is False
    assert q_phone.needs_restore is True
    assert q_phone.needs_rectify is True
    assert q_phone.degradation_score > q_clean.degradation_score + 0.5

    # Verify rotated text page triggers skew detection accurately
    small_arr = np.asarray(clean.reduce(4), dtype=np.uint8)
    sh, sw = small_arr.shape[:2]
    mat = cv2.getRotationMatrix2D((sw * 0.5, sh * 0.5), 3.0, 1.0)
    rot_arr = cv2.warpAffine(small_arr, mat, (sw, sh), borderValue=(245, 245, 245))
    q_skew = assess_scan_quality(rot_arr)
    assert q_skew.needs_rectify is True
    assert abs(q_skew.skew_deg - (-3.0)) < 0.6


def test_batched_tiled_restore_matches_unbatched(tmp_path: Path):
    import torch
    from diga.models.restore import DigaRestoreNet, DigaRestorer

    torch.manual_seed(7)
    cfg = {"width": 8, "enc_blocks": [1, 1, 1, 1], "middle_blocks": 1, "dec_blocks": [1, 1, 1, 1]}
    net = DigaRestoreNet(
        width=cfg["width"],
        enc_blocks=tuple(cfg["enc_blocks"]),
        middle_blocks=cfg["middle_blocks"],
        dec_blocks=tuple(cfg["dec_blocks"]),
    ).eval()
    ckpt_path = tmp_path / "tiny_restore.pt"
    torch.save({"model": net.state_dict(), "config": cfg}, ckpt_path)

    restorer = DigaRestorer(checkpoint=ckpt_path, device="cpu")
    rng = np.random.default_rng(42)
    arr = rng.integers(20, 245, size=(144, 160, 3), dtype=np.uint8)
    img = Image.fromarray(arr)

    seen_batches: list[int] = []
    orig_forward = restorer.net.forward

    def spy_forward(inp: torch.Tensor) -> torch.Tensor:
        seen_batches.append(int(inp.shape[0]))
        return orig_forward(inp)

    restorer.net.forward = spy_forward  # type: ignore[method-assign]
    out_batched, meta_b = restorer.restore_image(
        img, tile_size=64, overlap=16, tile_batch=4, force=True, rectify=False
    )
    restorer.net.forward = orig_forward  # type: ignore[method-assign]

    out_unbatched, meta_u = restorer.restore_image(
        img, tile_size=64, overlap=16, tile_batch=1, force=True, rectify=False
    )

    assert meta_b["restored"] is True
    assert meta_u["restored"] is True
    assert any(b > 1 for b in seen_batches), f"expected batched tiles (>1), got {seen_batches}"
    assert max(seen_batches) <= 4
    assert out_batched.size == img.size
    assert out_batched.mode == "RGB"

    b_np = np.asarray(out_batched, dtype=np.int16)
    u_np = np.asarray(out_unbatched, dtype=np.int16)
    assert b_np.shape == (144, 160, 3)
    assert int(b_np.min()) >= 0 and int(b_np.max()) <= 255
    assert int(np.max(np.abs(b_np - u_np))) <= 1

    # Edge case: single vertical tile, multiple horizontal tiles
    narrow = Image.fromarray(rng.integers(20, 245, size=(48, 160, 3), dtype=np.uint8))
    nb, _ = restorer.restore_image(narrow, tile_size=64, overlap=16, tile_batch=4, force=True, rectify=False)
    nu, _ = restorer.restore_image(narrow, tile_size=64, overlap=16, tile_batch=1, force=True, rectify=False)
    assert nb.size == narrow.size
    assert int(np.max(np.abs(np.asarray(nb, dtype=np.int16) - np.asarray(nu, dtype=np.int16)))) <= 1


def test_tiled_forward_cuda_bf16_amp_and_clean_cpu_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import torch
    from diga.models.restore import DigaRestoreNet, DigaRestorer

    cfg = {"width": 8, "enc_blocks": [1, 1, 1, 1], "middle_blocks": 1, "dec_blocks": [1, 1, 1, 1]}
    net = DigaRestoreNet(
        width=cfg["width"],
        enc_blocks=tuple(cfg["enc_blocks"]),
        middle_blocks=cfg["middle_blocks"],
        dec_blocks=tuple(cfg["dec_blocks"]),
    ).eval()
    ckpt_path = tmp_path / "tiny_amp.pt"
    torch.save({"model": net.state_dict(), "config": cfg}, ckpt_path)
    restorer = DigaRestorer(checkpoint=ckpt_path, device="cpu")

    amp_calls: list[tuple[tuple, dict]] = []

    @contextmanager
    def fake_autocast(*args, **kwargs):
        amp_calls.append((args, kwargs))
        yield

    monkeypatch.setattr(torch.amp, "autocast", fake_autocast)
    x = torch.rand(1, 3, 128, 128)

    # CPU path (use_amp=False) must stay clean and not enter torch.amp.autocast
    _ = restorer._tiled_forward(x, tile_size=64, overlap=16, use_amp=False, tile_batch=4)
    assert amp_calls == []

    # CUDA path (use_amp=True) must enter torch.amp.autocast("cuda", dtype=torch.bfloat16) per batch
    _ = restorer._tiled_forward(x, tile_size=64, overlap=16, use_amp=True, tile_batch=4)
    assert len(amp_calls) >= 1
    for args, kwargs in amp_calls:
        assert args == ("cuda",)
        assert kwargs.get("dtype") == torch.bfloat16


def test_train_restore_cli_parser_and_gpu_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from diga.models import train_restore

    parser = train_restore.build_arg_parser()
    defaults = parser.parse_args(["--data", str(tmp_path / "d"), "--out", str(tmp_path / "o")])
    assert defaults.init_from is None
    assert defaults.grad_accum == 1
    assert defaults.no_gpu_lock is False

    custom = parser.parse_args(
        [
            "--data",
            str(tmp_path / "d"),
            "--out",
            str(tmp_path / "o"),
            "--init-from",
            str(tmp_path / "best.pt"),
            "--batch-size",
            "4",
            "--grad-accum",
            "6",
            "--no-gpu-lock",
        ]
    )
    assert custom.init_from == tmp_path / "best.pt"
    assert custom.batch_size == 4
    assert custom.grad_accum == 6
    assert custom.no_gpu_lock is True

    # Verify fair GPU lock is acquired locally and skipped with --no-gpu-lock
    lock_calls: list[str] = []
    impl_calls: list[bool] = []

    @contextmanager
    def fake_gpu_lock(what: str = ""):
        lock_calls.append(what)
        yield

    monkeypatch.setattr(train_restore, "_gpu_lock", fake_gpu_lock)
    monkeypatch.setattr(train_restore, "_train_impl", lambda args: impl_calls.append(bool(args.no_gpu_lock)))

    train_restore.train(defaults)
    assert lock_calls == ["train_restore"]
    train_restore.train(custom)
    assert lock_calls == ["train_restore"]
    assert impl_calls == [False, True]


def test_train_restore_init_from_seeds_best_pt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import torch
    from diga.models import train_restore
    from diga.models.restore import DigaRestoreNet

    # Force CPU so unit test never contends with local GPU workloads
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)

    data_dir = tmp_path / "data"
    for split in ("train", "val"):
        sdir = data_dir / split
        sdir.mkdir(parents=True)
        names = []
        for idx in range(2):
            fname = f"p{idx}.png"
            arr = np.full((64, 64, 3), 240, dtype=np.uint8)
            arr[20:24, 8:56] = 30
            arr[40:44, 8:56] = 30
            Image.fromarray(arr).save(sdir / fname)
            names.append(fname)
        (sdir / "patches.txt").write_text("\n".join(names) + "\n")

    cfg = {"width": 8, "enc_blocks": [1, 1, 1, 1], "middle_blocks": 1, "dec_blocks": [1, 1, 1, 1]}
    init_net = DigaRestoreNet(
        width=cfg["width"],
        enc_blocks=tuple(cfg["enc_blocks"]),
        middle_blocks=cfg["middle_blocks"],
        dec_blocks=tuple(cfg["dec_blocks"]),
    )
    init_ckpt = tmp_path / "init_best.pt"
    torch.save({"model": init_net.state_dict(), "config": cfg}, init_ckpt)

    out_dir = tmp_path / "staging"
    # Use lr=0.0 so epoch 1 cannot strictly beat epoch 0 PSNR: verifies seeded best.pt survives cleanly
    args = train_restore.build_arg_parser().parse_args(
        [
            "--data",
            str(data_dir),
            "--out",
            str(out_dir),
            "--init-from",
            str(init_ckpt),
            "--epochs",
            "1",
            "--batch-size",
            "1",
            "--grad-accum",
            "2",
            "--crop-size",
            "64",
            "--lr",
            "0.0",
            "--workers",
            "0",
            "--no-gpu-lock",
        ]
    )
    train_restore.train(args)

    best_path = out_dir / "best.pt"
    assert best_path.is_file()
    saved = torch.load(best_path, map_location="cpu", weights_only=True)
    assert saved["config"] == cfg
    assert saved["metrics"]["epoch"] == 0
    assert saved["metrics"]["init_from"] == str(init_ckpt)

    hist = json.loads((out_dir / "history.json").read_text())
    assert len(hist) == 2
    assert hist[0]["epoch"] == 0
    assert hist[1]["epoch"] == 1
