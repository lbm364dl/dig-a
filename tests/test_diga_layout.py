"""Tests for DigaLayoutNet, post-processing decoders, inference wrapper, and harvester."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pymupdf
import pytest

cv2 = pytest.importorskip("cv2")
torch = pytest.importorskip("torch")
from torch.utils.data import DataLoader

from diga.models.layout import (
    CLASS_TO_IDX,
    LAYOUT_CLASSES,
    DigaLayoutDetector,
    DigaLayoutNet,
    LayoutRegion,
    LayoutResult,
    TextLinePoly,
    box_iou,
    decode_lines,
    decode_regions,
    rasterize_polygon_exact,
    shrink_region_polygon,
)
from diga.models.train_layout import (
    DigaLayoutLoss,
    LayoutPageDataset,
    _collate_layout,
    _dedup_lines,
    _soft_dice_loss,
    build_layout_targets,
    evaluate_layout,
    harvest_dataset,
)


def _poly_iou(poly_a: np.ndarray | list[list[float]], poly_b: np.ndarray | list[list[float]], grid: int = 512) -> float:
    m1 = np.zeros((grid, grid), dtype=np.uint8)
    m2 = np.zeros((grid, grid), dtype=np.uint8)
    p1 = np.round(np.asarray(poly_a, dtype=np.float64) * grid / 1000.0).astype(np.int32)
    p2 = np.round(np.asarray(poly_b, dtype=np.float64) * grid / 1000.0).astype(np.int32)
    cv2.fillPoly(m1, [p1], 1)
    cv2.fillPoly(m2, [p2], 1)
    inter = int((m1 & m2).sum())
    union = int((m1 | m2).sum())
    return float(inter) / float(max(1, union))


def test_forward_pass_shapes_and_gradients():
    torch.manual_seed(42)
    model = DigaLayoutNet(pretrained=False, fpn_dim=128)
    model.train()

    x = torch.rand(2, 3, 512, 512)
    out = model(x)

    assert out["region_sem_logits"].shape == (2, len(LAYOUT_CLASSES), 128, 128)
    assert out["region_core_logits"].shape == (2, len(LAYOUT_CLASSES), 128, 128)
    assert out["line_prob_logits"].shape == (2, 1, 256, 256)
    assert out["line_thresh"].shape == (2, 1, 256, 256)
    assert out["line_db"].shape == (2, 1, 256, 256)
    assert float(out["line_thresh"].detach().min().item()) >= 0.0
    assert float(out["line_thresh"].detach().max().item()) <= 1.0
    assert float(out["line_db"].detach().min().item()) >= 0.0
    assert float(out["line_db"].detach().max().item()) <= 1.0

    # Build realistic synthetic targets and verify gradients reach every branch
    targets = build_layout_targets(
        regions=[
            {"label": "table", "box": [60.0, 150.0, 940.0, 700.0]},
            {"label": "running_head", "box": [200.0, 30.0, 800.0, 65.0]},
        ],
        lines=[
            {"box": [200.0, 32.0, 800.0, 58.0]},
            {"box": [80.0, 200.0, 900.0, 224.0]},
        ],
        feat_h=128,
        feat_w=128,
    )
    batch = {
        k: torch.from_numpy(v).unsqueeze(0).repeat(2, 1, 1, 1)
        for k, v in targets.items()
    }
    crit = DigaLayoutLoss()
    loss, parts = crit(out, batch)
    assert torch.isfinite(loss), f"Non-finite loss: {loss}"
    assert set(parts.keys()) == {"sem", "core", "line_prob", "line_db", "line_thresh"}

    loss.backward()
    for name, mod in [
        ("backbone", model.backbone),
        ("fpn", model.fpn),
        ("region_head", model.region_head),
        ("line_head", model.line_head),
    ]:
        grads = [p.grad for p in mod.parameters() if p.requires_grad and p.grad is not None]
        assert grads, f"No gradients on {name}"
        assert all(torch.isfinite(g).all() for g in grads), f"Non-finite grad on {name}"
        assert any(g.abs().sum().item() > 0.0 for g in grads), f"Zero grad on {name}"


def test_multi_table_separation_stacked_and_side_by_side():
    grid = 256
    tbl_idx = CLASS_TO_IDX["table"]

    # Case A: two stacked tables separated by a 15 permille gap
    t_top = [50.0, 100.0, 950.0, 480.0]
    t_bot = [50.0, 495.0, 950.0, 880.0]
    targets_stacked = build_layout_targets(
        regions=[{"label": "table", "box": t_top}, {"label": "table", "box": t_bot}],
        lines=[],
        feat_h=grid,
        feat_w=grid,
    )

    # Clean semantic map
    regs_clean = decode_regions(targets_stacked["region_sem"], targets_stacked["region_core"])
    tbls_clean = [r for r in regs_clean if r.label == "table"]
    assert len(tbls_clean) == 2
    assert box_iou(tbls_clean[0].box, t_top) > 0.90
    assert box_iou(tbls_clean[1].box, t_bot) > 0.90

    # Intentionally bridge the 15 permille semantic gap via 7x7 dilation;
    # shrunk cores must STILL cleanly separate the two stacked tables!
    sem_bridged = targets_stacked["region_sem"].copy()
    sem_bridged[tbl_idx] = cv2.dilate(
        (sem_bridged[tbl_idx] > 0.5).astype(np.uint8), np.ones((7, 7), np.uint8)
    ).astype(np.float32)
    regs_bridged = decode_regions(sem_bridged, targets_stacked["region_core"])
    tbls_bridged = [r for r in regs_bridged if r.label == "table"]
    assert len(tbls_bridged) == 2
    assert box_iou(tbls_bridged[0].box, t_top) > 0.85
    assert box_iou(tbls_bridged[1].box, t_bot) > 0.85

    # Case B: two side-by-side tables separated by a 15 permille horizontal gap (also bridged!)
    t_left = [40.0, 120.0, 490.0, 880.0]
    t_right = [505.0, 120.0, 960.0, 880.0]
    targets_side = build_layout_targets(
        regions=[{"label": "table", "box": t_left}, {"label": "table", "box": t_right}],
        lines=[],
        feat_h=grid,
        feat_w=grid,
    )
    sem_side_bridged = targets_side["region_sem"].copy()
    sem_side_bridged[tbl_idx] = cv2.dilate(
        (sem_side_bridged[tbl_idx] > 0.5).astype(np.uint8), np.ones((7, 7), np.uint8)
    ).astype(np.float32)
    regs_side = decode_regions(sem_side_bridged, targets_side["region_core"])
    tbls_side = sorted([r for r in regs_side if r.label == "table"], key=lambda r: r.box[0])
    assert len(tbls_side) == 2
    assert box_iou(tbls_side[0].box, t_left) > 0.85
    assert box_iou(tbls_side[1].box, t_right) > 0.85


def test_tilted_and_curved_text_line_decoding():
    grid = 256
    tilt_deg = 6.0
    dy = 700.0 * float(np.tan(np.radians(tilt_deg)))
    gt_tilted: list[list[list[float]]] = []
    for y_base in (180.0, 260.0, 340.0):
        gt_tilted.append(
            [
                [100.0, y_base],
                [800.0, y_base + dy],
                [800.0, y_base + dy + 22.0],
                [100.0, y_base + 22.0],
            ]
        )

    targets = build_layout_targets(
        regions=[],
        lines=[{"poly": p} for p in gt_tilted],
        feat_h=grid,
        feat_w=grid,
    )
    decoded = decode_lines(targets["line_prob"])
    assert len(decoded) == 3
    assert all(isinstance(ln, TextLinePoly) for ln in decoded)
    for gt_poly, pred_ln in zip(gt_tilted, decoded):
        iou = _poly_iou(gt_poly, pred_ln.poly, grid=512)
        assert iou > 0.70, f"Tilted line polygon IoU too low: {iou:.3f}"

    # Verify curved (arched book-spine) text line decodes to a tight ribbon polygon
    xs = np.linspace(120.0, 880.0, 9)
    top_y = 650.0 - 45.0 * np.sin(np.pi * (xs - 120.0) / 760.0)
    bot_y = top_y + 26.0
    curved_poly = [[float(x), float(y)] for x, y in zip(xs, top_y)] + [
        [float(x), float(y)] for x, y in zip(xs[::-1], bot_y[::-1])
    ]
    targets_curved = build_layout_targets(
        regions=[],
        lines=[{"poly": curved_poly}],
        feat_h=grid,
        feat_w=grid,
    )
    decoded_curved = decode_lines(targets_curved["line_prob"])
    assert len(decoded_curved) == 1
    assert len(decoded_curved[0].poly) >= 5
    assert _poly_iou(curved_poly, decoded_curved[0].poly, grid=512) > 0.70


def test_rasterize_polygon_exact_thin_adjacent_lines_no_fusion():
    # Three tightly stacked 5 permille lines separated by 2 permille gaps at stride-2 (512x512)
    gt_boxes = [
        [100.0, 200.0, 820.0, 205.0],
        [100.0, 207.0, 820.0, 212.0],
        [100.0, 214.0, 820.0, 219.0],
    ]
    targets = build_layout_targets(
        regions=[],
        lines=[{"box": b} for b in gt_boxes],
        feat_h=256,
        feat_w=256,
    )
    assert targets["line_prob"].shape == (1, 512, 512)
    assert targets["line_weight"].shape == (1, 512, 512)
    decoded = decode_lines(targets["line_prob"])
    assert len(decoded) == 3, f"Thin adjacent lines fused: got {len(decoded)} decoded lines"
    for gb, pred in zip(gt_boxes, decoded):
        assert box_iou(gb, pred.box) >= 0.60, f"Low IoU {box_iou(gb, pred.box):.3f} for {gb} vs {pred.box}"

    # Subpixel polygon (< 0.5px coverage) leaves exactly 1 centroid pixel without edge bloat
    canvas = np.zeros((32, 32), dtype=np.uint8)
    tiny = np.array([[10.0, 12.0], [10.2, 12.0], [10.2, 12.2], [10.0, 12.2]], dtype=np.float64)
    rasterize_polygon_exact(canvas, tiny, value=1)
    assert int(canvas.sum()) == 1
    assert int(canvas[12, 10]) == 1


def test_masked_soft_dice_and_core_gap_merge_penalty():
    # 1. Absent-channel Soft-Dice must be exact 0.0 (not ~0.9997) with valid grad
    probs = torch.full((2, len(LAYOUT_CLASSES), 32, 32), 0.15, requires_grad=True)
    zero_t = torch.zeros_like(probs)
    d_empty = _soft_dice_loss(probs, zero_t)
    assert float(d_empty.item()) == 0.0
    d_empty.backward()
    assert probs.grad is not None and float(probs.grad.abs().max().item()) == 0.0

    # Changing absent channels must have zero effect on Soft-Dice when only class 0 is present
    t_one = torch.zeros((1, len(LAYOUT_CLASSES), 32, 32))
    t_one[0, 0, 8:24, 8:24] = 1.0
    p_a = torch.full_like(t_one, 0.05)
    p_a[0, 0, 8:24, 8:24] = 0.85
    p_b = p_a.clone()
    p_b[0, 1:, :, :] = 0.90  # huge noise on absent channels
    assert float(_soft_dice_loss(p_a, t_one).item()) == pytest.approx(
        float(_soft_dice_loss(p_b, t_one).item()), abs=1e-6
    )

    # 2. Merging two adjacent table cores must produce a large loss jump via core_weight (5x/8x moat)
    t_top = [50.0, 100.0, 950.0, 480.0]
    t_bot = [50.0, 495.0, 950.0, 880.0]
    targets = build_layout_targets(
        regions=[{"label": "table", "box": t_top}, {"label": "table", "box": t_bot}],
        lines=[{"box": [80.0, 150.0, 800.0, 165.0]}],
        feat_h=128,
        feat_w=128,
    )
    tbl_idx = CLASS_TO_IDX["table"]
    cw = targets["core_weight"][tbl_idx]
    assert float(cw.max()) == 8.0
    assert (cw == 5.0).any()
    assert (cw == 8.0).any()

    batch = {k: torch.from_numpy(v).unsqueeze(0) for k, v in targets.items()}
    crit = DigaLayoutLoss()

    def _logits_from_mask(m: torch.Tensor) -> torch.Tensor:
        return torch.where(m > 0.5, torch.full_like(m, 4.0), torch.full_like(m, -4.0))

    preds_clean = {
        "region_sem_logits": _logits_from_mask(batch["region_sem"]),
        "region_core_logits": _logits_from_mask(batch["region_core"]),
        "line_prob_logits": _logits_from_mask(batch["line_prob"]),
        "line_thresh": batch["line_thresh"].clone(),
        "line_db": batch["line_prob"].clone(),
    }
    loss_clean, parts_clean = crit(preds_clean, batch)

    # Bridge the inter-table moat so the two cores merge into one solid block
    merged_core = batch["region_core"].clone()
    ys = torch.where(merged_core[0, tbl_idx].sum(dim=1) > 0)[0]
    xs = torch.where(merged_core[0, tbl_idx].sum(dim=0) > 0)[0]
    merged_core[0, tbl_idx, int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1] = 1.0
    preds_merged = dict(preds_clean)
    preds_merged["region_core_logits"] = _logits_from_mask(merged_core)
    loss_merged, parts_merged = crit(preds_merged, batch)

    assert parts_merged["core"] - parts_clean["core"] > 0.5, (
        f"Expected large core loss jump on merged tables, got {parts_clean['core']} -> {parts_merged['core']}"
    )
    assert float(loss_merged.item() - loss_clean.item()) > 0.75


def test_sample_weights_multitable_and_figures(tmp_path: Path):
    sdir = tmp_path / "split"
    sdir.mkdir()
    recs = [
        {"image": "a.jpg", "regions": [], "lines": []},
        {"image": "b.jpg", "regions": [{"label": "table", "box": [0, 0, 100, 100]}], "lines": []},
        {"image": "c.jpg", "regions": [{"label": "table", "box": [0, 0, 100, 100]}] * 2, "lines": []},
        {"image": "d.jpg", "regions": [{"label": "table", "box": [0, 0, 100, 100]}] * 3, "lines": []},
        {"image": "e.jpg", "regions": [{"label": "table", "box": [0, 0, 100, 100]}] * 4, "lines": []},
        {
            "image": "f.jpg",
            "regions": [{"label": "table", "box": [0, 0, 100, 100]}] * 4 + [{"label": "figure", "box": [0, 0, 50, 50]}],
            "lines": [],
        },
    ]
    (sdir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    ds = LayoutPageDataset(sdir, input_size=128, is_train=True)
    assert ds.sample_weights() == [1.0, 1.0, 2.0, 2.0, 1.5, 12.0]


def test_dedup_lines_drops_multiline_container():
    # Multi-line container block covering 3 single-row lines must be dropped without suppressing children
    container = {"box": [50.0, 100.0, 400.0, 130.0]}
    rows = [
        {"box": [55.0, 101.0, 390.0, 108.0]},
        {"box": [55.0, 111.0, 390.0, 118.0]},
        {"box": [55.0, 121.0, 390.0, 128.0]},
    ]
    out = _dedup_lines([container], rows)
    assert len(out) == 3
    assert [ln["box"] for ln in out] == [r["box"] for r in rows]


def test_checkpoint_save_load_and_detect_roundtrip(tmp_path: Path):
    torch.manual_seed(7)
    net = DigaLayoutNet(pretrained=False, fpn_dim=64)
    ckpt_path = tmp_path / "best.pt"
    torch.save(
        {
            "model": net.state_dict(),
            "config": {
                "backbone": net.backbone_name,
                "fpn_dim": 64,
                "num_classes": len(LAYOUT_CLASSES),
                "classes": list(LAYOUT_CLASSES),
                "db_k": 50.0,
                "input_size": 512,
                "line_unclip_alpha": 0.40,
            },
        },
        ckpt_path,
    )

    detector = DigaLayoutDetector.load(ckpt_path, device="cpu")
    img1 = Image.fromarray(np.full((640, 480, 3), 240, dtype=np.uint8))
    img2 = Image.fromarray(np.full((500, 700, 3), 235, dtype=np.uint8))

    res = detector.detect(img1, input_size=512)
    assert isinstance(res, LayoutResult)
    assert res.img_size == (480, 640)
    assert res.sec >= 0.0
    for r in res.regions:
        assert isinstance(r, LayoutRegion)
        assert r.label in LAYOUT_CLASSES
        assert 0.0 <= r.box[0] < r.box[2] <= 1000.0
        assert 0.0 <= r.box[1] < r.box[3] <= 1000.0

    batch_res = detector.detect_batch([img1, img2], input_size=512, batch_size=2)
    assert len(batch_res) == 2
    assert batch_res[0].img_size == (480, 640)
    assert batch_res[1].img_size == (700, 500)


def _make_pdf_blob(blobs_dir: Path, text_tag: str, n_pages: int = 2) -> str:
    blobs_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for p in range(n_pages):
        page = doc.new_page(width=600, height=800)
        page.insert_text((60, 45), f"RUNNING HEAD {text_tag} p{p + 1}", fontsize=11)
        page.insert_text((60, 110), "Section Heading", fontsize=14)
        page.draw_rect(pymupdf.Rect(40, 150, 560, 400), width=1.0)
        page.insert_text((60, 200), "Row 1    1234    5678", fontsize=11)
        page.draw_rect(pymupdf.Rect(40, 420, 560, 620), width=1.0)
        page.insert_text((60, 470), "Row A    999     888", fontsize=11)
        page.insert_text((60, 740), "(1) Footnote text here.", fontsize=9)
    pdf_bytes = doc.tobytes()
    doc.close()
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    (blobs_dir / f"{sha}.pdf").write_bytes(pdf_bytes)
    return sha


def _write_element(
    el_dir: Path,
    *,
    kind: str,
    columns: list[dict],
    rows: list[dict],
    box: list[float] | None = None,
    extra_events: list[dict] | None = None,
    pin_data: dict | None = None,
    lines_data: dict | None = None,
) -> None:
    el_dir.mkdir(parents=True, exist_ok=True)
    rd_dir = el_dir / "readings"
    rd_dir.mkdir(parents=True, exist_ok=True)
    rd_id = "import-00000001"
    reading = {
        "id": rd_id,
        "kind": kind,
        "method": {"reader": "vlm", "model": "synthetic"},
        "columns": columns,
        "rows": rows,
    }
    if box is not None:
        reading["box"] = box
    (rd_dir / f"{rd_id}.json").write_text(json.dumps(reading), encoding="utf-8")

    events = [
        {"n": 1, "event": "reading", "at": "2026-01-01T00:00:00+00:00", "by": "test", "reading": rd_id, "reader": "vlm"},
        {"n": 2, "event": "adopt", "at": "2026-01-01T00:00:00+00:00", "by": "test", "reading": rd_id, "reason": "first"},
    ]
    for ev in extra_events or []:
        ev_copy = dict(ev)
        ev_copy.setdefault("n", len(events) + 1)
        ev_copy.setdefault("at", "2026-01-01T00:00:00+00:00")
        ev_copy.setdefault("by", "test")
        events.append(ev_copy)
    (el_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
    )
    if pin_data is not None:
        (el_dir / "pin.json").write_text(json.dumps(pin_data), encoding="utf-8")
    if lines_data is not None:
        (el_dir / "lines.json").write_text(json.dumps(lines_data), encoding="utf-8")


def test_harvester_synthetic_book_splits_regions_and_lines(tmp_path: Path):
    lib_root = tmp_path / "lib"
    blobs = lib_root / "blobs"
    sha_train = _make_pdf_blob(blobs, "TRAIN", n_pages=2)
    sha_val = _make_pdf_blob(blobs, "VAL", n_pages=1)

    splits_toml = tmp_path / "splits.toml"
    splits_toml.write_text(
        'locked_test = []\nlocked_val = ["book-val"]\npre_harness_allow = ["book-val"]\n[edition_groups]\n',
        encoding="utf-8",
    )

    # --- Train book (with harness.toml marking only page 1 done) ---
    train_src = lib_root / "sources" / "book-train"
    train_src.mkdir(parents=True)
    (train_src / "source.json").write_text(json.dumps({"slug": "book-train", "sha256": sha_train}))
    (train_src / "harness.toml").write_text(
        '[[unit]]\nid = "u1"\npages = [1]\n\n[[unit]]\nid = "u2"\npages = [2]\n',
        encoding="utf-8",
    )
    (train_src / "harness-log.jsonl").write_text(
        json.dumps({"event": "done", "unit": "u1"}) + "\n", encoding="utf-8"
    )

    p1 = train_src / "pages" / "0001"
    # Table 1 with a decided open issue (n_undecided == 0!) + one distant outlier header to be dropped
    _write_element(
        p1 / "t01",
        kind="table",
        columns=[{"id": "c1", "name": "Item"}, {"id": "c2", "name": "Val"}],
        rows=[{"id": "r001", "cells": {"c1": "Wheat", "c2": "1234"}}],
        extra_events=[
            {"event": "issue", "id": "i001", "found_by": "check:sum", "row": "r001", "col": "c2", "open": True},
            {"event": "decide", "issue": "i001", "decision": "misprint in source", "use": "1234"},
        ],
        pin_data={
            "skew": 0.0,
            "cells": [
                {"row": "r001", "col": "c1", "status": "traced", "how": "token", "box": [70.0, 220.0, 210.0, 240.0]},
                {"row": "r001", "col": "c2", "status": "traced", "how": "token", "box": [650.0, 220.0, 760.0, 240.0]},
                # Out-of-bounds bad grid box that must be filtered out
                {"row": "r001", "col": "c2", "status": "no_token", "how": "grid", "box": [10.0, 950.0, 990.0, 990.0]},
            ],
            "header": [
                {"cols": ["c1"], "box": [70.0, 185.0, 210.0, 205.0]},
                # Stray distant header > 180 permille below/above table body -> must be dropped
                {"cols": ["c2"], "box": [70.0, 880.0, 210.0, 900.0]},
            ],
        },
    )
    # Table 2 stacked cleanly below Table 1
    _write_element(
        p1 / "t02",
        kind="table",
        columns=[{"id": "c1", "name": "Item"}, {"id": "c2", "name": "Val"}],
        rows=[{"id": "r001", "cells": {"c1": "Rye", "c2": "567"}}],
        pin_data={
            "skew": 0.0,
            "cells": [
                {"row": "r001", "col": "c1", "status": "traced", "how": "token", "box": [70.0, 520.0, 200.0, 540.0]},
                {"row": "r001", "col": "c2", "status": "traced", "how": "token", "box": [650.0, 520.0, 760.0, 540.0]},
            ],
            "header": [{"cols": ["c1"], "box": [70.0, 485.0, 200.0, 505.0]}],
        },
    )
    # Head element containing both a top running-head line (y1 <= 110) and a lower title heading (y1 > 110)
    _write_element(
        p1 / "head",
        kind="text",
        columns=[{"id": "text", "name": "text"}],
        rows=[
            {"id": "l001", "cells": {"text": "STATISTICAL ABSTRACT"}},
            {"id": "l002", "cells": {"text": "TABLE I. CROPS"}},
        ],
        lines_data={
            "lines": {
                "l001": [{"box": [250.0, 35.0, 750.0, 55.0], "text": "STATISTICAL ABSTRACT"}],
                "l002": [{"box": [300.0, 125.0, 700.0, 148.0], "text": "TABLE I. CROPS"}],
            }
        },
    )
    # Footnotes element with lines.json
    _write_element(
        p1 / "footnotes",
        kind="text",
        columns=[{"id": "text", "name": "text"}],
        rows=[{"id": "l001", "cells": {"text": "(1) Official return."}}],
        lines_data={
            "lines": {
                "l001": [{"box": [80.0, 910.0, 420.0, 930.0], "text": "(1) Official return."}]
            }
        },
    )
    # Notes element (must be labeled footnote, never standalone table!)
    _write_element(
        p1 / "notes",
        kind="table",
        columns=[{"id": "text", "name": "text"}],
        rows=[{"id": "l001", "cells": {"text": "Note: preliminary figures."}}],
        lines_data={
            "lines": {
                "l001": [{"box": [80.0, 940.0, 480.0, 960.0], "text": "Note: preliminary figures."}]
            }
        },
    )
    # Figure element
    _write_element(
        p1 / "fig1",
        kind="figure",
        columns=[{"id": "text", "name": "text"}],
        rows=[{"id": "r001", "cells": {"text": "Fig. 1"}}],
        box=[780.0, 640.0, 950.0, 840.0],
    )
    # Build element with a paragraph, a part-linked block pointing to t01, a retired part link
    # pointing to t_retired, and an unlinked thin role="table" strip (< 35pm) that must all be skipped
    _write_element(
        p1 / "build",
        kind="text",
        columns=[{"id": "text", "name": "text"}],
        rows=[
            {"id": "b001", "role": "table", "part": "book-train/p1/t01", "box": [70.0, 185.0, 760.0, 240.0], "cells": {"text": "\u25a6"}},
            {"id": "b002", "role": "paragraph", "box": [70.0, 650.0, 720.0, 740.0], "cells": {"text": "Explanatory paragraph text."}},
            {"id": "b003", "role": "table", "part": "book-train/p1/t_retired", "box": [100.0, 300.0, 400.0, 400.0], "cells": {"text": "\u25a6"}},
            {"id": "b004", "role": "table", "box": [70.0, 430.0, 760.0, 450.0], "cells": {"text": "Thin header strip"}},
        ],
        lines_data={
            "lines": {
                "b002": [
                    {"box": [70.0, 652.0, 720.0, 672.0], "text": "Explanatory paragraph"},
                    {"box": [70.0, 680.0, 500.0, 700.0], "text": "text."},
                    # Multi-line container covering both b002 lines -> must be dropped by _dedup_lines
                    {"box": [68.0, 650.0, 722.0, 702.0], "text": "Explanatory paragraph text."},
                ]
            },
            "blocks": {"b002": {"box": [70.0, 652.0, 720.0, 700.0]}},
        },
    )
    # Retired table (must be excluded!)
    _write_element(
        p1 / "t_retired",
        kind="table",
        columns=[{"id": "c1", "name": "Item"}],
        rows=[{"id": "r001", "cells": {"c1": "Old"}}],
        box=[100.0, 300.0, 400.0, 400.0],
        extra_events=[{"event": "retire", "reason": "duplicate"}],
    )
    # Working-copy table (must be excluded via items.working_copy!)
    _write_element(
        p1 / "raw_t01",
        kind="table",
        columns=[{"id": "c1", "name": "Item"}],
        rows=[{"id": "r001", "cells": {"c1": "Draft"}}],
        box=[100.0, 300.0, 400.0, 400.0],
    )
    # Rough OCR layer (must be excluded via items.rough_layer!)
    rough_dir = p1 / "text"
    _write_element(
        rough_dir,
        kind="text",
        columns=[{"id": "text", "name": "text"}],
        rows=[{"id": "l001", "cells": {"text": "Rough OCR dump"}}],
    )
    rough_rd = rough_dir / "readings" / "import-00000001.json"
    rough_obj = json.loads(rough_rd.read_text(encoding="utf-8"))
    rough_obj["method"] = {"reader": "ocr", "model": "rapid"}
    rough_rd.write_text(json.dumps(rough_obj), encoding="utf-8")
    # Page 2 in unaccepted unit u2 (must NOT be harvested!)
    p2 = train_src / "pages" / "0002"
    _write_element(
        p2 / "t01",
        kind="table",
        columns=[{"id": "c1", "name": "Item"}],
        rows=[{"id": "r001", "cells": {"c1": "NotDone"}}],
        box=[80.0, 150.0, 900.0, 500.0],
    )

    # Cached words JSON with two column cells on the same y-band separated by a wide gutter
    wdir = lib_root / "cache" / "book-train" / "words"
    wdir.mkdir(parents=True)
    (wdir / "p0001.json").write_text(
        json.dumps(
            {
                "dpi": 200,
                "engines": {
                    "paddle": {
                        "skew": 0.0,
                        "tokens": [
                            ["Wheat", 72.0, 222.0, 140.0, 238.0, 0.99],
                            ["1234", 655.0, 222.0, 755.0, 238.0, 0.98],
                            ["Margin", 72.0, 780.0, 150.0, 796.0, 0.97],
                            ["note", 158.0, 780.0, 210.0, 796.0, 0.96],
                        ],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # --- Val book (pre_harness_allow) ---
    val_src = lib_root / "sources" / "book-val"
    val_src.mkdir(parents=True)
    (val_src / "source.json").write_text(json.dumps({"slug": "book-val", "sha256": sha_val}))
    _write_element(
        val_src / "pages" / "0001" / "t01",
        kind="table",
        columns=[{"id": "c1", "name": "A"}],
        rows=[{"id": "r001", "cells": {"c1": "10"}}],
        pin_data={
            "skew": 0.0,
            "cells": [{"row": "r001", "col": "c1", "status": "traced", "how": "token", "box": [100.0, 200.0, 850.0, 450.0]}],
            "header": [],
        },
    )

    out_dir = tmp_path / "data_layout"
    stats = harvest_dataset(lib_root, out_dir, dpi=96, workers=1, splits_path=splits_toml)

    assert stats["splits"]["train"]["pages"] == 1
    assert stats["splits"]["val"]["pages"] == 1
    assert stats["splits"]["test"]["pages"] == 0

    train_recs = [json.loads(ln) for ln in (out_dir / "train" / "manifest.jsonl").read_text().splitlines() if ln.strip()]
    val_recs = [json.loads(ln) for ln in (out_dir / "val" / "manifest.jsonl").read_text().splitlines() if ln.strip()]
    assert [r["slug"] for r in train_recs] == ["book-train"]
    assert train_recs[0]["page"] == 1
    assert [r["slug"] for r in val_recs] == ["book-val"]
    assert (out_dir / "train" / train_recs[0]["image"]).exists()

    regs = train_recs[0]["regions"]
    labels = [r["label"] for r in regs]
    assert labels.count("table") == 2, f"Expected 2 tables (no part dup, no retired, no thin strip, no notes), got {labels}"
    assert labels.count("running_head") == 1
    assert labels.count("heading") == 1
    assert labels.count("paragraph") == 1
    assert labels.count("footnote") == 2  # footnotes + notes
    assert labels.count("figure") == 1

    # Verify distant outlier header (y=880..900) and out-of-bounds grid cell were NOT merged into t01
    t01_box = sorted([r["box"] for r in regs if r["label"] == "table"], key=lambda b: b[1])[0]
    assert t01_box[3] < 260.0, f"Outlier box contaminated t01: {t01_box}"

    # Verify gutter-split words kept 'Wheat' and '1234' separate (not merged into a 680pm wide box)
    lines = train_recs[0]["lines"]
    # Verify multi-line container covering b002 lines (h=52pm) was dropped while both child lines stayed
    b002_lines = [ln["box"] for ln in lines if 645.0 <= ln["box"][1] <= 705.0 and ln["box"][3] <= 710.0]
    assert len(b002_lines) == 2 and all((b[3] - b[1]) <= 25.0 for b in b002_lines), (
        f"Container box leaked into b002 lines: {b002_lines}"
    )
    y230_lines = [ln["box"] for ln in lines if 215.0 <= 0.5 * (ln["box"][1] + ln["box"][3]) <= 245.0]
    assert len(y230_lines) == 2, f"Expected 2 gutter-split cell lines at y~230, got {y230_lines}"
    # Verify words.json extra line ("Margin note") was harvested as one merged phrase
    y788_lines = [ln["box"] for ln in lines if 775.0 <= 0.5 * (ln["box"][1] + ln["box"][3]) <= 800.0]
    assert len(y788_lines) == 1 and y788_lines[0][2] >= 205.0

    # Re-harvesting into the same out_dir reuses existing rendered JPEGs cleanly
    img_path = out_dir / "train" / train_recs[0]["image"]
    mtime_before = img_path.stat().st_mtime_ns
    stats_reuse = harvest_dataset(lib_root, out_dir, dpi=96, workers=1, splits_path=splits_toml)
    assert stats_reuse["splits"]["train"]["pages"] == 1
    assert img_path.stat().st_mtime_ns == mtime_before

    # End-to-end Dataset + Model + Loss + Evaluator smoke check on harvested output
    ds = LayoutPageDataset(out_dir / "train", input_size=256, is_train=True, degrade_prob=0.5)
    assert ds.sample_weights() == [12.0]  # rare figure oversampling weight
    sample = ds[0]
    assert sample["image"].shape == (3, 256, 256)
    assert sample["region_sem"].shape == (len(LAYOUT_CLASSES), 64, 64)
    assert sample["core_weight"].shape == (len(LAYOUT_CLASSES), 64, 64)
    assert sample["line_prob"].shape == (1, 128, 128)
    assert sample["line_weight"].shape == (1, 128, 128)

    val_ds = LayoutPageDataset(out_dir / "val", input_size=256, is_train=False)
    val_loader = DataLoader(val_ds, batch_size=1, collate_fn=_collate_layout)
    net = DigaLayoutNet(pretrained=False, fpn_dim=64)
    metrics = evaluate_layout(net, val_loader, DigaLayoutLoss(), torch.device("cpu"))
    for key in ("val_loss", "map5", "table_f1@0.5", "table_iou", "region_mf1@0.5", "line_f1@0.5", "multi_table_split_acc"):
        assert key in metrics

    # Verify zero-leakage PDF sha256 assertion fires if val duplicates train PDF sha256
    (val_src / "source.json").write_text(json.dumps({"slug": "book-val", "sha256": sha_train}))
    with pytest.raises(AssertionError, match="sha256"):
        harvest_dataset(lib_root, tmp_path / "leak_out", dpi=96, workers=1, splits_path=splits_toml)


def test_train_cli_and_spot_resume_smoke(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    from diga.models.train_layout import main as train_main

    # Build minimal 1-page train & val manifests on disk
    data_dir = tmp_path / "data"
    for split in ("train", "val"):
        sdir = data_dir / split
        idir = sdir / "images" / "book-a"
        idir.mkdir(parents=True)
        img = Image.fromarray(np.full((256, 256, 3), 245, dtype=np.uint8))
        img.save(idir / "p0001.jpg", format="JPEG", quality=90)
        rec = {
            "image": "images/book-a/p0001.jpg",
            "slug": "book-a",
            "page": 1,
            "width": 256,
            "height": 256,
            "regions": [
                {"label": "table", "box": [60.0, 120.0, 940.0, 480.0], "poly": [[60.0, 120.0], [940.0, 120.0], [940.0, 480.0], [60.0, 480.0]]},
                {"label": "table", "box": [60.0, 500.0, 940.0, 860.0], "poly": [[60.0, 500.0], [940.0, 500.0], [940.0, 860.0], [60.0, 860.0]]},
            ],
            "lines": [
                {"box": [80.0, 160.0, 880.0, 185.0], "poly": [[80.0, 160.0], [880.0, 160.0], [880.0, 185.0], [80.0, 185.0]]},
            ],
        }
        (sdir / "manifest.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")

    out_dir = tmp_path / "run"
    # Epoch 1
    train_main([
        "--data", str(data_dir),
        "--out", str(out_dir),
        "--epochs", "1",
        "--batch-size", "1",
        "--samples-per-epoch", "1",
        "--input-size", "128",
        "--fpn-dim", "64",
        "--workers", "0",
        "--no-pretrained",
        "--no-gpu-lock",
    ])
    assert (out_dir / "best.pt").exists()
    assert (out_dir / "last.pt").exists()
    assert (out_dir / "history.json").exists()
    assert (out_dir / "DONE.txt").exists()
    hist1 = json.loads((out_dir / "history.json").read_text(encoding="utf-8"))
    assert len(hist1) == 1 and hist1[0]["epoch"] == 1

    # Spot resume to epoch 2
    train_main([
        "--data", str(data_dir),
        "--out", str(out_dir),
        "--epochs", "2",
        "--batch-size", "1",
        "--samples-per-epoch", "1",
        "--input-size", "128",
        "--fpn-dim", "64",
        "--workers", "0",
        "--resume",
        "--no-pretrained",
        "--no-gpu-lock",
    ])
    hist2 = json.loads((out_dir / "history.json").read_text(encoding="utf-8"))
    assert [h["epoch"] for h in hist2] == [1, 2]
    out_txt = capsys.readouterr().out
    assert "[epoch 01/1]" in out_txt and "map5=" in out_txt and "table_f1=" in out_txt
    assert "[epoch 02/2]" in out_txt and "multi_split=" in out_txt and "line_f1=" in out_txt

    # Reload saved best.pt cleanly via DigaLayoutDetector.load()
    det = DigaLayoutDetector.load(out_dir / "best.pt", device="cpu")
    res = det.detect(Image.fromarray(np.full((256, 256, 3), 240, dtype=np.uint8)), input_size=128)
    assert isinstance(res, LayoutResult)

