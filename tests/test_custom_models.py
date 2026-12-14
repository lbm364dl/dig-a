"""Offline unit & contract tests for diga.models custom neural extraction suite."""
from __future__ import annotations

import numpy as np
from PIL import Image
import pytest

torch = pytest.importorskip("torch")

from diga.models.cell_ocr import (
    CellTokenizer,
    DEFAULT_CHARS,
    DigaCellNet,
    preprocess_cell_image,
)
from diga.models.degrade import degrade_cell, degrade_page, map_box_permille
from diga.models.format import (
    gft_to_diga_reading,
    parse_table,
    parse_text,
    serialize_table,
    serialize_text,
)
from diga.models.metrics import (
    box_iou,
    cer,
    expected_calibration_error,
    has_footnote_key,
    score_table,
)
from diga.models.restore import DigaRestoreNet, assess_scan_quality, rectify_page
from diga.models.suite import _check_sum_closure, snap_cell_box_to_ink


def _synthetic_page(w: int = 320, h: int = 240) -> Image.Image:
    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    # Draw dark horizontal table rules and ink bars
    for y in range(40, h - 20, 22):
        arr[y : y + 2, 20 : w - 20] = 35
        arr[y + 6 : y + 14, 30:110] = 25
        arr[y + 6 : y + 14, 150:195] = 25
        arr[y + 6 : y + 14, 220:270] = 25
    return Image.fromarray(arr)


def test_gft_table_roundtrip_and_diga_pin_boxes():
    cols = ["label", "c01", "c02"]
    rows = [
        ["ASIE.", "", ""],
        ["Indes | brit. 1)", "2) 1 204", "-"],
        ["Côte d'Ivoire", "»", "45.6"],
        ["Total", "1 204", "45.6"],
    ]
    cboxes = [(40.0, 290.0), (300.0, 420.0), (430.0, 560.0)]
    rboxes = [(100.0, 120.0), (130.0, 150.0), (160.0, 180.0), (190.0, 210.0)]
    roles = ["section", "data", "data", "total"]
    head = ["PAYS", "1934", "1935"]

    gft = serialize_table(
        cols, rows, col_boxes=cboxes, row_boxes=rboxes, roles=roles, head_texts=head, notes="1) Note."
    )
    parsed = parse_table(gft)
    assert parsed["columns"] == cols
    assert parsed["rows"] == rows
    assert parsed["roles"] == ["section", None, None, "total"]
    assert parsed["head_texts"] == head
    assert parsed["notes"] == "1) Note."
    assert parsed["cell_boxes"][(1, 1)] == [300, 130, 420, 150]

    # Verify full-page remapping for dig-a pin --from-reading
    rd = gft_to_diga_reading(parsed, {"reader": "diga-suite"}, region_box=[100.0, 200.0, 900.0, 800.0])
    assert len(rd["rows"]) == 4
    box_r2_c01 = rd["rows"][1]["cell_boxes"]["c01"]
    assert box_r2_c01 == [340.0, 278.0, 436.0, 290.0]


def test_gft_text_roundtrip():
    lines = ["as in Spain was:—", "Revenue . . . . . £5,800,000", "Seal: ▣"]
    yboxes = [(91.0, 103.0), (110.0, 122.0), (130.0, 145.0)]
    raw = serialize_text(lines, yboxes)
    parsed = parse_text(raw)
    assert parsed["lines"] == lines
    assert parsed["line_boxes"] == [(91, 103), (110, 122), (130, 145)]


def test_degrade_page_and_cell_determinism():
    page = _synthetic_page()
    d1, m1 = degrade_page(page, severity="phone_photo", seed=77, allow_geometry=True)
    d2, m2 = degrade_page(page, severity="phone_photo", seed=77, allow_geometry=True)
    assert np.array_equal(np.array(d1), np.array(d2))
    assert m1.ops == m2.ops
    assert len(m1.ops) >= 2

    # Homography box mapping stays inside [0, 1000]
    mapped = map_box_permille([100.0, 200.0, 400.0, 250.0], m1.homography, page.width, page.height)
    assert 0.0 <= mapped[0] < mapped[2] <= 1000.0
    assert 0.0 <= mapped[1] < mapped[3] <= 1000.0

    # Cell crop degradation determinism
    crop = page.crop((20, 40, 120, 62))
    c1 = degrade_cell(crop, severity="phone_photo", seed=19)
    c2 = degrade_cell(crop, severity="phone_photo", seed=19)
    assert np.array_equal(np.array(c1), np.array(c2))


def test_metrics_alignment_keys_and_calibration():
    gt = [
        ["France 1)", "1 204", "45.6"],
        ["Belgique", "2) 310", "-"],
        ["Total", "1 514", "45.6"],
    ]
    # Simulate a shifted reading with 1 extra top row and 1 missing footnote key
    pred = [
        ["Header noise", "", ""],
        ["France 1)", "1204", "45.6"],
        ["Belgique", "310", "—"],
        ["Total", "1514", "45.6"],
    ]
    sc = score_table(pred, gt).summary()
    assert sc["figure_canon_acc"] < 1.0  # missed key '2)' on 310
    assert sc["row_shift_rate"] == 1.0   # every row shifted by +1!
    assert sc["pos_strict_acc"] < sc["cell_canon_acc"]
    assert has_footnote_key("2) 310")
    assert has_footnote_key("^1^ 45")
    assert not has_footnote_key("1 204")
    assert box_iou([0, 0, 10, 10], [5, 0, 15, 10]) == pytest.approx(1.0 / 3.0)
    assert cer("Rotenone", "Roténone") == pytest.approx(1.0 / 8.0)
    ece = expected_calibration_error(np.array([0.9, 0.9, 0.1, 0.1]), np.array([1, 1, 0, 0]))
    assert ece == pytest.approx(0.1)


def test_restore_net_and_quality_assessment():
    clean = _synthetic_page(256, 192)
    q_clean = assess_scan_quality(clean)
    deg, _ = degrade_page(clean, severity="phone_photo", seed=123, allow_geometry=False)
    q_deg = assess_scan_quality(deg)
    assert q_deg.degradation_score > q_clean.degradation_score

    # Verify DigaRestoreNet forward preserves shape & [0,1] bounds
    net = DigaRestoreNet(width=16, enc_blocks=(1, 1, 1, 1), middle_blocks=1, dec_blocks=(1, 1, 1, 1))
    x = torch.rand(1, 3, 130, 170)  # non-multiple of 16 tests automatic reflect padding!
    y = net(x)
    assert y.shape == x.shape
    assert float(y.detach().min()) >= 0.0 and float(y.detach().max()) <= 1.0

    # Verify rectify_page never crashes on clean or phone_photo
    rect, info = rectify_page(clean, q_clean)
    assert rect.size == clean.size
    assert info["applied"] == []


def test_cell_tokenizer_and_net_forward():
    tok = CellTokenizer(DEFAULT_CHARS)
    for sample in ["2) 1 204", "^1^ 45.6", "Côte d'Ivoire", "»", "Idem.", "—", "▣", ""]:
        ids = tok.encode(sample)
        assert tok.decode(ids) == sample

    arr = preprocess_cell_image(_synthetic_page(90, 28), target_h=64, max_w=192)
    assert arr.shape == (64, 192, 3)

    net = DigaCellNet(
        vocab_size=tok.vocab_size,
        backbone_name="convnext_atto",
        d_model=64,
        dec_layers=2,
        nhead=4,
        max_len=32,
        pretrained=False,
        img_h=64,
        img_w=192,
    )
    imgs = torch.rand(2, 3, 64, 192)
    tgt_in = torch.tensor([[1, 5, 6, 0], [1, 7, 2, 0]], dtype=torch.long)
    logits, ctc_logits, cat_logits = net(imgs, tgt_in)
    assert logits.shape == (2, 4, tok.vocab_size)
    assert ctc_logits.shape[0] == 2 and ctc_logits.shape[2] == tok.vocab_size
    assert cat_logits.shape == (2, 6)
    ids_b, probs_b, run_b, cat_p = net.greedy_decode_batch(imgs, max_steps=6)
    assert len(ids_b) == 2 and cat_p.shape == (2, 6)


def test_sum_closure_arbitration():
    rows = [
        ["North", "100"],
        ["South", "240"],  # misread: should be 250!
        ["Total", "350"],
    ]
    roles = ["data", "data", "total"]
    assert _check_sum_closure(rows, roles, col_idx=1, row_idx=1, candidate_val="250")
    assert not _check_sum_closure(rows, roles, col_idx=1, row_idx=1, candidate_val="245")
    # Also works when the total row itself was misread
    rows2 = [
        ["North", "100"],
        ["South", "250"],
        ["Total", "340"],
    ]
    assert _check_sum_closure(rows2, roles, col_idx=1, row_idx=2, candidate_val="350")


def test_snap_cell_box_to_ink_fixes_curve_drift():
    gray = np.full((200, 200), 240, dtype=np.uint8)
    # Place real ink band at y=100..112 (500..560 permille), x=60..140 (300..700 permille)
    gray[100:112, 70:130] = 20
    # Add a thin full-width table rule above at y=88 that must be ignored
    gray[88:89, :] = 15
    # Pass a box drifted upward by 40 permille (y=460..520)
    snapped = snap_cell_box_to_ink(gray, [300.0, 460.0, 700.0, 520.0], search_y_pm=60.0)
    # Snapped box center should pull down toward the true ink center (530)
    assert (snapped[1] + snapped[3]) / 2.0 > 505.0


def test_parse_table_reconciles_noisy_cols_width():
    # Case 1: COLS has 5 entries (including a duplicate) while all R rows have 3 cells
    raw_extra = (
        "COLS: label[10-200] | c01[210-350] | c01[210-350] | c02[360-500] | c03[510-650]\n"
        "R 100-120 | France | 10 | 20\n"
        "R 125-145 | Espagne | 30 | 40\n"
        "R 150-170 {total} | Total | 40 | 60\n"
    )
    p1 = parse_table(raw_extra)
    assert len(p1["columns"]) == 3
    assert p1["columns"] == ["label", "c01", "c02"]
    assert p1["rows"][0] == ["France", "10", "20"]
    assert p1["cell_boxes"][(0, 2)] == [360, 100, 500, 120]

    # Case 2: COLS has only 2 entries while all R rows have 4 cells (must NOT truncate!)
    raw_short = (
        "COLS: label[10-200] | c01[210-350]\n"
        "R 100-120 | France | 10 | 20 | 30\n"
        "R 125-145 | Espagne | 40 | 50 | 60\n"
    )
    p2 = parse_table(raw_short)
    assert len(p2["columns"]) == 4
    assert p2["rows"][0] == ["France", "10", "20", "30"]
    assert p2["rows"][1] == ["Espagne", "40", "50", "60"]


def test_html_table_parser_handles_rowspan_sup_and_unclosed():
    from diga.models.benchmark import _parse_html_or_markdown_tables

    html = (
        "<table><thead><tr><th>Reg</th><th>Prov</th><th>Val</th></tr></thead>"
        "<tbody><tr><td rowspan='2'>4.<sup>a</sup></td><td>Zaragoza</td><td>17.580</td></tr>"
        "<tr><td>Huesca</td><td>5.580</td></tr>"
    )  # intentionally unclosed!
    rows = _parse_html_or_markdown_tables(html)
    assert rows == [["4.^a^", "Zaragoza", "17.580"], ["4.^a^", "Huesca", "5.580"]]


def test_vlm_degeneracy_detector():
    from diga.models.vlm_reader import DigaVLM

    assert DigaVLM._is_degenerate_table({"columns": ["a", "b"], "rows": []})
    assert DigaVLM._is_degenerate_table({"columns": ["k", "v"], "rows": [["page", "23"], ["running_head", "FOO"]]})
    assert DigaVLM._is_degenerate_table({"columns": [f"c{i}" for i in range(40)], "rows": [["x"] * 40]})
    assert DigaVLM._is_degenerate_table(
        {"columns": ["a", "b"], "rows": [["", ""], ["", ""], ["", ""], ["", ""], ["x", "1"]]}
    )
    assert not DigaVLM._is_degenerate_table(
        {"columns": ["label", "c01"], "rows": [["France", "1 204"], ["Espagne", "512"], ["Total", "1 716"]]}
    )


def test_refine_table_boxes_tracks_curve_and_never_crosses_neighbor_row():
    from diga.models.suite import refine_table_cell_boxes

    # 400x400 synthetic 4-row x 4-col table with strong upward curve on the right (-14px = -35pm)
    # Row 1 col 3 has tiny ink ('93'), Row 2 col 3 has heavy ink ('5.029') directly below it.
    img = np.full((400, 400, 3), 240, dtype=np.uint8)
    col_xs = [(40, 110), (130, 200), (220, 290), (310, 380)]
    base_ys = [100, 140, 180, 220]
    rows = [
        ["Hongrie", "1606", "1588", "1619"],
        ["Irlande", "10", "20", "93"],
        ["Italie", "4860", "5094", "5.029"],
        ["Lettonie", "78", "125", "141"],
    ]
    raw_boxes = {}
    gt_boxes = {}
    for r, y0 in enumerate(base_ys):
        for c, (x0, x1) in enumerate(col_xs):
            # Curved page: right columns shift upward by up to 16 px
            dy = -int(round(5.0 * c))
            ty = y0 + dy
            # Light ink for '93', heavy ink for '5.029' and others
            w_ink = 14 if (r == 1 and c == 3) else 44
            ix0 = x1 - w_ink - 4
            ix1 = x1 - 4
            img[ty : ty + 14, ix0:ix1] = 25
            gt_boxes[(r, c)] = [ix0 * 1000 / 400, ty * 1000 / 400, ix1 * 1000 / 400, (ty + 14) * 1000 / 400]
            # Deliberately coarse flat VLM box (oversized height + flat y ignoring curve)
            raw_boxes[(r, c)] = [x0 * 1000 / 400, (y0 - 6) * 1000 / 400, x1 * 1000 / 400, (y0 + 24) * 1000 / 400]

    pil_img = Image.fromarray(img)
    refined = refine_table_cell_boxes(pil_img, rows, raw_boxes)

    # 1. Irlande col 3 ('93') must snap onto '93', NOT drop onto Italie's '5.029'!
    b_irl = refined[(1, 3)]
    b_ita = refined[(2, 3)]
    assert b_irl[3] <= b_ita[1] + 5.0, f"Irlande box crossed into Italie: {b_irl} vs {b_ita}"
    assert box_iou(b_irl, gt_boxes[(1, 3)]) >= 0.55, f"Irlande IoU too low: {b_irl} vs {gt_boxes[(1, 3)]}"
    # 2. Mean IoU across entire curved table must be high (tight ink boxes, not coarse grid)
    mean_iou = float(np.mean([box_iou(refined[k], gt_boxes[k]) for k in gt_boxes]))
    assert mean_iou >= 0.65, f"Mean refined IoU too low: {mean_iou:.3f}"


def test_arbitration_blocks_neighbor_row_copy_and_label_overwrites():
    from diga.models.suite import _should_accept_zoom_override

    rows = [
        ["Hongrie", "1619", "21530"],
        ["Irlande", "93", "276"],
        ["Italie", "5.029", "66.414"],
    ]
    # Exact Irlande -> Italie bug: cell+zoom both saw neighbor '5.029' (and '66.414') -> MUST reject!
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=1, vlm_val="93", cand_val="5.029", cell_conf=0.95)
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=2, vlm_val="276", cand_val="66.414", cell_conf=0.95)
    # Non-numeric text/province label must NOT be overwritten by non-LLM cell crop
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=0, vlm_val="Irlande", cand_val="Italie", cell_conf=0.95)
    # Legitimate 1-digit fix (e.g. '127 959' -> '127 059', '387' -> '367') MUST be accepted!
    rows_mx = [
        ["1 036", "127 959", "493"],
        ["1", "146", ""],
    ]
    assert _should_accept_zoom_override(rows_mx, r_idx=0, c_idx=1, vlm_val="127 959", cand_val="127 059", cell_conf=0.82)
    # Filling an empty VLM cell with a non-neighbor high-confidence digit MUST be accepted!
    assert _should_accept_zoom_override(rows_mx, r_idx=1, c_idx=2, vlm_val="", cand_val="14 638", cell_conf=0.85)


def test_rectify_page_never_clips_right_column_under_dark_gutter_shadow():
    from diga.models.restore import rectify_page

    # 600x600 page with dark outer border AND a dark gutter shadow covering the right column ink
    # (reproduces p4 extreme.png where perspective_quad chopped 16% off the right margin)
    arr = np.full((600, 600, 3), 25, dtype=np.uint8)
    # Bright page body in [30:570, 30:570]
    arr[30:570, 30:570] = 215
    # Dark gutter shadow on the right column [30:570, 490:570] dropping to intensity 42
    arr[30:570, 490:570] = 42
    # Place distinct dark ink blocks in rightmost column inside the shadow (x=510..548)
    for y in range(100, 500, 40):
        arr[y : y + 14, 510:548] = 10
        arr[y : y + 14, 80:140] = 20

    out_img, info = rectify_page(Image.fromarray(arr))
    out_arr = np.array(out_img)
    # Rightmost column ink must NOT be clipped out by perspective_quad!
    assert "perspective_quad" not in info["applied"], f"perspective_quad clipped shadowed ink: {info}"
    right_strip = out_arr[100:500, 490:570].mean(axis=2)
    dark_ink_px = int((right_strip < 22).sum())
    assert dark_ink_px >= 4000, f"Right-column ink was lost! info={info}, dark_ink_px={dark_ink_px}"


def test_vlm_defaults_preserve_resolution_and_prevent_syllable_corruption():
    import inspect
    from diga.models.vlm_reader import DigaVLM

    sig_init = inspect.signature(DigaVLM.__init__)
    sig_gen = inspect.signature(DigaVLM.generate)
    assert sig_init.parameters["max_pixels"].default >= 2_000_000
    assert sig_gen.parameters["repetition_penalty"].default == 1.0
    # Degeneracy detector must catch counting/placeholder row loops (like p4's 69-row loop)
    loop_rows = [[f"{i}.ª", f"Prov{i}", "—", "—", "—"] for i in range(1, 25)]
    assert DigaVLM._is_degenerate_table(
        {"columns": ["label", "c01", "c02", "c03", "c04"], "rows": loop_rows}
    )


def _poly_area(pts: list[list[float]]) -> float:
    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def test_parse_table_and_diga_reading_skip_empty_and_section_blank_boxes():
    from diga.models.format import gft_to_diga_reading, parse_table

    gft = "\n".join([
        "COLS: label[40-260] | c01[280-400] | c02[420-540]",
        "R 120-140 {section} | EUROPE. | |",
        "R 150-170 | Espagne | 4) 4.358 |",
        "R 180-200 | France | - | 100",
    ])
    parsed = parse_table(gft)
    # Empty cells on section rows and blank data slots must NOT get fake boxes
    assert (0, 0) in parsed["cell_boxes"]
    assert (0, 1) not in parsed["cell_boxes"]
    assert (0, 2) not in parsed["cell_boxes"]
    assert (1, 0) in parsed["cell_boxes"]
    assert (1, 1) in parsed["cell_boxes"]
    assert (1, 2) not in parsed["cell_boxes"]
    assert (2, 1) in parsed["cell_boxes"]  # '-' is a real printed dash mark

    # Verify gft_to_diga_reading propagates cell_polys into page permille and skips empty cells
    parsed["cell_polys"] = {
        (1, 1): [[280.0, 150.0], [400.0, 146.0], [400.0, 166.0], [280.0, 170.0]],
        (1, 2): [[420.0, 150.0], [540.0, 146.0], [540.0, 166.0], [420.0, 170.0]],  # empty cell -> skipped
    }
    rd = gft_to_diga_reading(parsed, {"reader": "diga-suite"}, region_box=[100.0, 200.0, 900.0, 700.0])
    r1 = rd["rows"][0]
    r2 = rd["rows"][1]
    assert set(r1.get("cell_boxes", {}).keys()) == {"label"}
    assert set(r2.get("cell_boxes", {}).keys()) == {"label", "c01"}
    assert set(r2.get("cell_polys", {}).keys()) == {"c01"}
    p = r2["cell_polys"]["c01"]
    assert len(p) == 4
    # x: 100 + 280 * 0.8 = 324.0; y: 200 + 150 * 0.5 = 275.0
    assert p[0] == [324.0, 275.0]


def test_refine_table_geometry_emits_tilted_polygons_tighter_than_aabb():
    import cv2
    from diga.models.suite import refine_table_cell_geometry

    # 500x400 image with 4 rows tilted at -5.0 degrees (slope dy/dx = -0.0875).
    # Wide col 0 (160 px) rises by 14 px across its width while row pitch is 28 px,
    # so flat AABBs overlap neighbor rows vertically, whereas polygons stay cleanly separated.
    H, W = 400, 500
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    slope = -0.0875
    col_xs = [(35, 195), (220, 290), (315, 385), (410, 475)]
    base_ys = [120, 150, 180, 210]
    rows = [
        ["AMÉRIQUE.", "", "", ""],
        ["Colombie 5)", "93", "584", "1.204"],
        ["Guatemala", "14", "28", "42"],
        ["Mexique", "512", "618", "724"],
    ]
    raw_boxes = {}
    ink_masks = {}
    for r, y0 in enumerate(base_ys):
        for c, (x0, x1) in enumerate(col_xs):
            if not rows[r][c]:
                continue
            # Draw tilted ink bar along y(x) = y0 + slope * (x - 250)
            pts = np.array([
                [x0 + 4, int(round(y0 + slope * (x0 + 4 - 250) - 5))],
                [x1 - 4, int(round(y0 + slope * (x1 - 4 - 250) - 5))],
                [x1 - 4, int(round(y0 + slope * (x1 - 4 - 250) + 5))],
                [x0 + 4, int(round(y0 + slope * (x0 + 4 - 250) + 5))],
            ], dtype=np.int32)
            cv2.fillPoly(img, [pts], (25, 25, 25))
            m = np.zeros((H, W), dtype=np.uint8)
            cv2.fillPoly(m, [pts], 1)
            ink_masks[(r, c)] = m
            # Coarse flat VLM box
            raw_boxes[(r, c)] = [x0 * 1000 / W, (y0 - 8) * 1000 / H, x1 * 1000 / W, (y0 + 8) * 1000 / H]

    # Also deliberately pass fake raw boxes for empty cells on section row 0 to ensure they are dropped
    for c in (1, 2, 3):
        x0, x1 = col_xs[c]
        raw_boxes[(0, c)] = [x0 * 1000 / W, (base_ys[0] - 8) * 1000 / H, x1 * 1000 / W, (base_ys[0] + 8) * 1000 / H]

    boxes, polys = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)

    # Empty section columns must have NO boxes and NO polygons
    for c in (1, 2, 3):
        assert (0, c) not in boxes
        assert (0, c) not in polys

    # Wide tilted label cells must have polygons strictly tighter than their AABB and enclosing their ink
    for r in (1, 2, 3):
        poly = polys[(r, 0)]
        bx = boxes[(r, 0)]
        assert len(poly) >= 4
        aabb_area = (bx[2] - bx[0]) * (bx[3] - bx[1])
        p_area = _poly_area(poly)
        assert p_area < 0.78 * aabb_area, f"Row {r} poly not tighter than AABB: {p_area:.1f} vs {aabb_area:.1f}"
        # Both horizontal edges AND side walls must tilt with the rotated grid (true oriented polygon, not vertical-walled shear)
        assert abs(poly[0][0] - poly[-1][0]) >= 0.4, f"Row {r} left wall stayed strictly vertical: {poly}"
        # Polygon must enclose >= 90% of its own ink and 0% of adjacent row ink
        pm = np.zeros((H, W), dtype=np.uint8)
        p_px = np.array([[int(round(x * W / 1000.0)), int(round(y * H / 1000.0))] for x, y in poly], dtype=np.int32)
        cv2.fillPoly(pm, [p_px], 1)
        own = ink_masks[(r, 0)]
        cov = float((pm & own).sum()) / max(1, int(own.sum()))
        assert cov >= 0.90, f"Row {r} poly clipped own ink: coverage={cov:.3f}"
        if (r + 1, 0) in ink_masks:
            leak = int((pm & ink_masks[(r + 1, 0)]).sum())
            assert leak == 0, f"Row {r} poly leaked {leak} px into row {r + 1}"


def test_viewer_cells_view_hides_empty_agent_boxes_and_exposes_polygons(tmp_path, monkeypatch):
    from diga import lib, pin, viewer
    from diga.element import Element

    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    sdir = tmp_path / "sources" / "poly-test"
    sdir.mkdir(parents=True, exist_ok=True)
    lib.write_json(sdir / "source.json", {"slug": "poly-test", "pdf_pages": 1, "sha256": "0" * 64})

    ref = lib.Ref.parse("poly-test/p1/t01")
    el = Element(ref)
    cols = [{"id": "label", "name": "label"}, {"id": "c01", "name": "c01"}]
    poly = [[280.0, 150.0], [380.0, 145.0], [380.0, 165.0], [280.0, 170.0]]
    rows = [
        {"id": "r001", "cells": {"label": "EUROPE.", "c01": ""}, "cell_boxes": {"label": [40.0, 110.0, 160.0, 130.0]}},
        {
            "id": "r002",
            "cells": {"label": "Espagne", "c01": "4) 4.358"},
            "cell_boxes": {"label": [40.0, 145.0, 160.0, 170.0], "c01": [280.0, 145.0, 380.0, 170.0]},
            "cell_polys": {"c01": poly},
        },
    ]
    res_rd = el.add_reading("table", cols, rows, {"reader": "diga-suite"}, by="test")
    rid = res_rd["id"]
    st = el.state()

    got_polys = pin.reading_cell_polys(el, st, rid)
    assert got_polys == {("r002", "c01"): poly}

    # Record non-empty box WITH polygon, plus a legacy hand box on the empty cell (r001, c01)
    pin.set_agent_box(el, "r001", "label", [40.0, 110.0, 160.0, 130.0], by="test", src=f"reading:{rid}")
    pin.set_agent_box(el, "r001", "c01", [280.0, 110.0, 380.0, 130.0], by="test", src="legacy")
    pin.set_agent_box(el, "r002", "c01", [280.0, 145.0, 380.0, 170.0], by="test", src=f"reading:{rid}", poly=poly)

    cv = viewer.cells_view("poly-test/p1/t01")
    by_rc = {(c["row"], c["col"]): c for c in cv["cells"]}
    assert by_rc[("r001", "c01")]["status"] == "blank"
    assert by_rc[("r001", "label")]["status"] == "agent"
    assert by_rc[("r002", "c01")]["poly"] == poly


def test_vlm_stream_loop_stopper_catches_runaway_patterns():
    from diga.models.vlm_reader import _should_stop_stream

    # Normal table output must NOT be stopped
    good = "COLS: label[40-200] | c01[210-300]\n" + "\n".join(
        f"R {100 + i * 20}-{115 + i * 20} | Row {i} | {100 + i}" for i in range(15)
    )
    assert not _should_stop_stream(good)

    # Counting-column loop on first line
    assert _should_stop_stream("COLS: " + " | ".join(f"c{i:02d}[0-10]" for i in range(42)))

    # 6+ consecutive empty rows
    empty_tail = "COLS: label[40-200] | c01[210-300]\n" + "\n".join(
        f"R {100 + i * 20}-{115 + i * 20} | | " for i in range(10)
    )
    assert _should_stop_stream(empty_tail)

    # 10+ trailing placeholder-dash rows
    dash_loop = "COLS: label[40-200] | c01[210-300] | c02[310-400] | c03[410-500]\n" + "\n".join(
        f"R {100 + i * 20}-{115 + i * 20} | {i}.ª | Prov{i} | — | —" for i in range(14)
    )
    assert _should_stop_stream(dash_loop)


def test_reattach_note_footnote_keys_for_sft_targets():
    from diga.models.dataset import _reattach_note_footnote_keys

    rows = [["Espagne", "4.358"], ["Colombie", "93"]]
    events = [
        {"event": "note", "row": "r001", "col": "c01", "text": "footnote key '4)' printed before the figure"},
        {"event": "note", "row": "r002", "col": "c01", "text": "footnote key '5)' printed before the figure"},
    ]
    _reattach_note_footnote_keys(rows, ["r001", "r002"], ["label", "c01"], events)
    assert rows[0][1] == "4) 4.358"
    assert rows[1][1] == "5) 93"


def test_margin_footnote_key_detector_finds_left_figure_and_right_label_keys():
    from diga.models.suite import detect_margin_footnote_candidates

    # Synthetic 500x200 image with vertical rule at x=190 separating col 0 (label) and col 1 (numeric).
    # Row 0: 'Canada' + tiny leader dots + isolated tall 'a)' near x=170; col 1 has ONLY '1.920' (no left key).
    # Row 1: 'Espagne' (no right key); col 1 has isolated left-margin '4)' at x=204..218 + gap + '4.358' at x=265..320.
    H, W = 200, 500
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    # Full-height vertical divider rule between col 0 and col 1 at x=190..192
    img[:, 190:193] = 25
    # Row 0 (y=40..66): Canada (spaced glyphs), tiny 3px leader dots, tall 'a)' at x=166..180
    for gx in range(30, 96, 12):
        img[44:62, gx : gx + 8] = 25
    for dx in range(112, 158, 12):
        img[58:61, dx : dx + 3] = 25
    img[45:61, 166:174] = 25
    img[44:62, 177:180] = 25
    # Row 0 col 1: normal right-aligned figure '1.920' (spaced digits) at x=265..320
    for gx in range(265, 318, 12):
        img[44:62, gx : gx + 8] = 25
    # Row 1 (y=100..126): Espagne + tiny leader dots ONLY (no right key!)
    for gx in range(30, 102, 12):
        img[104:122, gx : gx + 8] = 25
    for dx in range(116, 178, 12):
        img[118:121, dx : dx + 3] = 25
    # Row 1 col 1: isolated left-margin key '4)' at x=202..218 + 47px gap + '4.358' at x=265..320
    img[105:121, 202:211] = 25
    img[104:122, 214:218] = 25
    for gx in range(265, 318, 12):
        img[104:122, gx : gx + 8] = 25

    rows = [["Canada", "1.920"], ["Espagne", "4.358"]]
    roles = [None, None]
    boxes = {
        (0, 0): [60.0, 210.0, 360.0, 320.0],
        (0, 1): [530.0, 210.0, 640.0, 320.0],
        (1, 0): [60.0, 510.0, 356.0, 620.0],
        (1, 1): [404.0, 510.0, 640.0, 620.0],
    }
    col_x = {0: (50.0, 365.0), 1: (400.0, 650.0)}
    fig_cands, lbl_cands = detect_margin_footnote_candidates(Image.fromarray(img), rows, roles, boxes, col_x)
    assert [(c["row"], c["col"]) for c in fig_cands] == [(1, 1)]
    assert [c["row"] for c in lbl_cands] == [0]


def test_refine_table_geometry_clamps_to_vertical_column_rules():
    from diga.models.suite import refine_table_cell_geometry

    # Synthetic 400x200 image with a crisp vertical rule at x=200 separating col 0 and col 1.
    # Deliberately give coarse VLM raw_boxes whose col 0 extends PAST the vertical rule to x=225 (562.5 pm),
    # right over col 1's leading footnote key '4)' at x=208..220!
    H, W = 200, 400
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    img[:, 200:202] = 25  # vertical rule at x=200 (500 pm)
    rows = [["4.554", "4) 4.358"], ["4.608", "4.520"], ["5.363", "5.206"]]
    raw_boxes = {}
    for r, y in enumerate([40, 95, 150]):
        # Col 0 ink at x=120..185 (300..462.5 pm)
        for gx in range(120, 180, 14):
            img[y : y + 16, gx : gx + 9] = 25
        # Col 1 leading key/digit at x=208..220 (520..550 pm) + main figure at x=255..320 (637.5..800 pm)
        if r == 0:
            img[y : y + 16, 208:218] = 25
        for gx in range(255, 315, 14):
            img[y : y + 16, gx : gx + 9] = 25
        # Drifted VLM raw boxes: col 0 overlaps across x=200 into col 1!
        raw_boxes[(r, 0)] = [290.0, (y - 4) * 1000 / H, 560.0, (y + 20) * 1000 / H]
        raw_boxes[(r, 1)] = [570.0, (y - 4) * 1000 / H, 810.0, (y + 20) * 1000 / H]

    boxes, polys = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)
    # Col 0 row 0 ('4.554') must stay strictly LEFT of the vertical rule at 500 pm (must NOT grab '4)')!
    assert boxes[(0, 0)][2] < 500.0, f"Col 0 crossed vertical rule into col 1: {boxes[(0, 0)]}"
    # Col 1 row 0 ('4) 4.358') must stay strictly RIGHT of the vertical rule at 500 pm and enclose '4)'!
    assert boxes[(0, 1)][0] > 500.0 and boxes[(0, 1)][0] <= 525.0, f"Col 1 box wrong: {boxes[(0, 1)]}"
    assert len(polys[(0, 1)]) >= 4


def test_350dpi_rule_halo_total_rule_tightening_and_dash_slot_preservation():
    from diga.models.suite import (
        _crop_cell_from_image,
        _extract_ink_and_vrules,
        refine_table_cell_geometry,
    )

    # 350-DPI-scale synthetic image (H=2400, W=1800 -> scale_px=1.125, dil=5)
    # 4 rows with row_pitch=24 pm (~58 px), digits 6.5 pm tall (~16 px).
    H, W = 2400, 1800
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    # Vertical rules between cols at x=600, x=1100, and x=1250 (core 4 px + speckled 2-px anti-aliased gray halo!)
    for vx in (600, 1100, 1250):
        img[:, vx : vx + 4] = 25
        # Broken anti-aliased halo slivers 1-2 px beside the rule core
        for y_seg in range(40, H - 40, 18):
            img[y_seg : y_seg + 12, vx - 2 : vx] = 135
            img[y_seg : y_seg + 12, vx + 4 : vx + 6] = 135

    rows = [
        ["France", "17.580", "120"],
        ["Belgique", "-", "45"],
        ["Espagne", "2) 451", ""],
        ["TOTAUX", "18.031", "165"],
    ]
    # Col 2 is narrow (~130 px) so a 72 px column-width total rule is shorter than full-page hl=81
    # and directly exercises in-slot short horizontal total-rule suppression!
    col_px = [(80, 560), (630, 1070), (1112, 1242)]
    row_ys = [400, 460, 520, 580]  # 60 px = 25 pm pitch
    digit_h = 16  # 6.67 pm

    raw_boxes: dict[tuple[int, int], list[float]] = {}
    for r, yc in enumerate(row_ys):
        y0, y1 = yc - digit_h // 2, yc + digit_h // 2
        for c, (cx0, cx1) in enumerate(col_px):
            raw_boxes[(r, c)] = [
                cx0 * 1000.0 / W,
                (yc - 14) * 1000.0 / H,
                cx1 * 1000.0 / W,
                (yc + 14) * 1000.0 / H,
            ]
            if not rows[r][c]:
                continue
            if r == 1 and c == 1:
                # Thin 1.5 pm (~4 px) dash stroke in col 1
                img[yc - 2 : yc + 2, 830:870] = 25
                continue
            # Draw digit/text glyphs spanning [y0, y1]
            if c == 2:
                for gx in range(cx0 + 35, cx0 + 95, 20):
                    img[y0:y1, gx : gx + 12] = 25
            else:
                start_x = cx0 + 40 if c == 0 else cx1 - 140
                for gx in range(start_x, start_x + 110, 20):
                    img[y0:y1, gx : gx + 12] = 25
            if r == 2 and c == 1:
                # Raised footnote key '2)' sitting 2.5 pm (6 px) above digit top, plus a stray speck at -24 px
                img[y0 - 6 : y0 + 6, start_x - 36 : start_x - 16] = 25
                img[yc - 24 : yc - 19, start_x + 20 : start_x + 26] = 25
            if r == 3 and c == 1:
                # Full-column horizontal total rule above total digits
                img[y0 - 11 : y0 - 8, cx0 + 70 : cx0 + 350] = 25
            if r == 3 and c == 2:
                # Short 72-px horizontal total rule (< hl=81, >= 0.45*slot_w) detached 8 px above digits!
                img[y0 - 10 : y0 - 7, cx0 + 28 : cx0 + 100] = 25

    pil_img = Image.fromarray(img)
    ink_vrules = _extract_ink_and_vrules(pil_img)
    # Confirm the short 72-px rule survived _extract_ink_and_vrules so refine_table_cell_geometry must suppress it
    assert ink_vrules[0][row_ys[3] - digit_h // 2 - 10 : row_ys[3] - digit_h // 2 - 7, 1140:1212].sum() > 100
    x_bounds: dict[tuple[int, int], tuple[float, float]] = {}
    boxes, polys, slots = refine_table_cell_geometry(
        pil_img,
        rows,
        raw_boxes,
        ink_and_vrules=ink_vrules,
        return_slots=True,
        out_x_bounds=x_bounds,
    )

    # 1. No 3x box blowup on normal digits or total row (digits are 6.7 pm; box height must stay <= 9.5 pm!)
    for coord in ((0, 1), (3, 1), (0, 2), (3, 2)):
        bh = boxes[coord][3] - boxes[coord][1]
        assert 5.5 <= bh <= 9.5, f"Unexpected box height for {coord}: {bh:.2f} pm ({boxes[coord]})"

    # 2. Raised footnote key in (2, 1) is preserved while the stray top speck (-24 px = -10 pm) is dropped
    b_key = boxes[(2, 1)]
    digit_top_pm = (row_ys[2] - digit_h // 2) * 1000.0 / H
    speck_y_pm = (row_ys[2] - 24) * 1000.0 / H
    assert b_key[1] < digit_top_pm - 1.5, f"Raised footnote key clipped: {b_key} vs digit_top={digit_top_pm:.1f}"
    assert b_key[1] > speck_y_pm + 1.5, f"Stray top speck blew up box: {b_key} vs speck={speck_y_pm:.1f}"

    # 3. Dash cell (1, 1) preserves a centered row-height box >= 11.0 pm (instead of shrinking to 1.5 pm!)
    b_dash = boxes[(1, 1)]
    dash_h = b_dash[3] - b_dash[1]
    dash_yc = 0.5 * (b_dash[1] + b_dash[3])
    expected_dash_yc = row_ys[1] * 1000.0 / H
    assert dash_h >= 11.0, f"Dash box shrank to {dash_h:.2f} pm: {b_dash}"
    assert abs(dash_yc - expected_dash_yc) <= 1.2, f"Dash box not centered: {dash_yc:.1f} vs {expected_dash_yc:.1f}"

    # 4. Single-pass return_slots includes blank (2, 2) in slots ONLY (never in boxes/polys)
    assert (2, 2) in slots
    assert (2, 2) not in boxes and (2, 2) not in polys

    # 5. _crop_cell_from_image respects x_bounds_pm so padding never crosses adjacent vertical rules
    lo_x, hi_x = x_bounds[(0, 1)]
    edge_box = [lo_x + 0.2, boxes[(0, 1)][1], hi_x - 0.2, boxes[(0, 1)][3]]
    crop = _crop_cell_from_image(pil_img, edge_box, x_bounds_pm=(lo_x, hi_x))
    max_w_px = int(np.ceil((hi_x - lo_x) * W / 1000.0)) + 2
    assert crop.width <= max_w_px


def test_european_dot_thousands_and_extended_sum_closure():
    from diga.models.suite import _broken_sum_columns, _check_sum_closure, _parse_float

    assert _parse_float("17.580", dot_thousands=True) == 17580.0
    assert _parse_float("1.234.567") == 1234567.0
    assert _parse_float("451¹") == 451.0
    assert _parse_float("(a) 17.580", dot_thousands=True) == 17580.0
    assert _parse_float("2) 1.234,5", dot_thousands=True) == 1234.5

    # European dot-thousands with untagged 'TOTAUX' row (roles lacks {total})
    rows_eu = [
        ["Zaragoza", "17.580", "10.000"],
        ["Huesca", "5.500", "2.000"],  # misread: should be 5.580!
        ["TOTAUX", "23.160", "12.000"],
    ]
    roles_none: list[str | None] = [None, None, None]
    assert _check_sum_closure(rows_eu, roles_none, col_idx=1, row_idx=1, candidate_val="5.580")
    assert not _check_sum_closure(rows_eu, roles_none, col_idx=1, row_idx=1, candidate_val="5.520")
    assert _broken_sum_columns(rows_eu, roles_none) == {1}

    # Blank / dash cur_num treated as 0.0 so missing figures can close a sum
    rows_dash = [
        ["North", "17.580"],
        ["South", "-"],  # missed figure: should be 5.580!
        ["Total", "23.160"],
    ]
    assert _check_sum_closure(rows_dash, [None, None, None], col_idx=1, row_idx=1, candidate_val="5.580")
    rows_blank = [
        ["North", "100"],
        ["South", ""],
        ["Summe", "350"],
    ]
    assert _check_sum_closure(rows_blank, [None, None, None], col_idx=1, row_idx=1, candidate_val="250")

    # Scaled decimal tolerance catches 0.2 errors on 1-decimal columns (old fixed 0.5 tol missed these!)
    rows_dec = [
        ["A", "45.6"],
        ["B", "12.1"],  # misread: should be 12.3
        ["Total", "57.9"],
    ]
    assert _check_sum_closure(rows_dec, ["data", "data", "total"], col_idx=1, row_idx=1, candidate_val="12.3")
    assert not _check_sum_closure(rows_dec, ["data", "data", "total"], col_idx=1, row_idx=1, candidate_val="12.2")


def test_footnote_keys_rule3_and_zoom_override_extensions():
    from diga.models.metrics import strip_footnote_key
    from diga.models.suite import _same_stripped_body, _should_accept_zoom_override

    # _KEY_RE & strip_footnote_key handle lowercase 'a)', '(a)', superscripts, and '§)'
    assert has_footnote_key("Canada a)")
    assert has_footnote_key("Totaux §)")
    assert has_footnote_key("451¹")
    assert not has_footnote_key("Total (in ha)")
    assert strip_footnote_key("2) 451") == "451"
    assert strip_footnote_key("^1^ 1 204") == "1 204"
    assert strip_footnote_key("Canada a)") == "Canada"
    assert strip_footnote_key("(a) 451") == "451"
    assert strip_footnote_key("451¹") == "451"

    # Rule 3 body matcher recovers numeric keys like '2) 451' vs '451' and rejects mismatched bodies
    assert _same_stripped_body("2) 451", "451")
    assert _same_stripped_body("^1^ 1 204", "1204")
    assert _same_stripped_body("Canada a)", "Canada")
    assert not _same_stripped_body("2) 452", "451")
    assert not _same_stripped_body("Italia a)", "Canada")

    # 1-digit corrections and dash <-> figure overrides (with neighbor protection intact!)
    rows = [
        ["A", "1", "100"],
        ["B", "3", "-"],
        ["C", "7", "451"],
        ["D", "9", "820"],
    ]
    # 1-digit override ('3' -> '8', not a neighbor) must be accepted!
    assert _should_accept_zoom_override(rows, r_idx=1, c_idx=1, vlm_val="3", cand_val="8", cell_conf=0.80)
    # 1-digit override copying neighbor ('3' -> '7') must still be rejected!
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=1, vlm_val="3", cand_val="7", cell_conf=0.95)
    # Dash -> figure override (non-neighbor, conf >= 0.75) accepted; low conf or neighbor rejected!
    assert _should_accept_zoom_override(rows, r_idx=1, c_idx=2, vlm_val="-", cand_val="230", cell_conf=0.80)
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=2, vlm_val="-", cand_val="230", cell_conf=0.70)
    assert not _should_accept_zoom_override(rows, r_idx=1, c_idx=2, vlm_val="-", cand_val="451", cell_conf=0.95)
    # Figure -> dash override (non-neighbor, conf >= 0.75) accepted; neighbor dash rejected!
    assert _should_accept_zoom_override(rows, r_idx=3, c_idx=2, vlm_val="820", cand_val="-", cell_conf=0.82)
    assert not _should_accept_zoom_override(rows, r_idx=2, c_idx=2, vlm_val="451", cand_val="-", cell_conf=0.95)


def test_cellnet_greedy_decode_batch_compaction_matches_single_item():
    from diga.models.cell_ocr import EOS_ID

    torch.manual_seed(42)
    tok = CellTokenizer(DEFAULT_CHARS)
    net = DigaCellNet(
        vocab_size=tok.vocab_size,
        backbone_name="convnext_atto",
        d_model=64,
        dec_layers=2,
        nhead=4,
        max_len=32,
        pretrained=False,
        img_h=64,
        img_w=192,
    ).eval()

    # Create 4 distinct inputs and gently raise EOS_ID bias so rows terminate at mixed step counts
    # (exercising active-row compaction without monkeypatching internals).
    imgs = torch.rand(4, 3, 64, 192)
    with torch.no_grad():
        net.lm_head.bias.zero_()
        net.lm_head.bias[EOS_ID] = 1.65

    b_ids, b_probs, b_run, b_cat = net.greedy_decode_batch(imgs, max_steps=10)
    # Confirm we actually have mixed sequence lengths (compaction occurred!)
    lengths = [len(seq) for seq in b_ids]
    assert len(set(lengths)) >= 2 or min(lengths) < 10

    for i in range(imgs.shape[0]):
        s_ids, s_probs, s_run, s_cat = net.greedy_decode_batch(imgs[i : i + 1], max_steps=10)
        assert b_ids[i] == s_ids[0], f"Row {i} ids mismatch: {b_ids[i]} vs {s_ids[0]}"
        assert b_probs[i] == pytest.approx(s_probs[0], abs=1e-5)
        assert [r[0] for r in b_run[i]] == [r[0] for r in s_run[0]]
        assert [r[1] for r in b_run[i]] == pytest.approx([r[1] for r in s_run[0]], abs=1e-5)
        assert torch.allclose(b_cat[i], s_cat[0], atol=1e-5)


def test_suite_result_reading_slug_keys_disagreement_ids_and_vlm_fixes():
    from diga.models.cell_ocr import CellPrediction
    from diga.models.format import ARBITRATE_PROMPT
    from diga.models.suite import DigaSuite, SuiteResult
    from diga.models.vlm_reader import DigaVLM, _should_stop_stream

    # 1. SuiteResult.to_diga_reading keys confidence/verified_by by slugified column IDs and enriches disagreements
    res = SuiteResult(
        columns=["Pays & Colonies", "Année 1847", "Année 1847"],
        rows=[["France", "17.580", "120"], ["Total", "17.580", "120"]],
        roles=[None, "total"],
        head_texts=["Pays", "1847", "1847"],
        notes="",
        cell_boxes={(0, 0): [10.0, 100.0, 200.0, 120.0], (0, 1): [220.0, 100.0, 350.0, 120.0]},
        cell_confidence={(0, 0): 0.91, (0, 1): 0.97, (0, 2): 0.88},
        verified_by={(0, 0): "vlm_only", (0, 1): "zoom_confirmed_key", (0, 2): "both_families_agree"},
        disagreements=[
            {"row": 0, "col": 1, "vlm": "17.580", "cell": "2) 17.580", "chosen": "2) 17.580", "how": "zoom_confirmed_key", "cell_conf": 0.9},
            {"row": 0, "col": 2, "vlm": "120", "cell": "120", "chosen": "120", "how": "both_families_agree", "cell_conf": 0.88},
        ],
        boxes_reliable=False,
    )
    rd = res.to_diga_reading()
    col_ids = [c["id"] for c in rd["columns"]]
    assert col_ids == ["pays_colonies", "ann_e_1847", "ann_e_1847_2"]
    assert rd["method"]["boxes_reliable"] is False
    assert set(rd["confidence"].keys()) == {"r001/pays_colonies", "r001/ann_e_1847", "r001/ann_e_1847_2"}
    assert set(rd["verified_by"].keys()) == {"r001/pays_colonies", "r001/ann_e_1847", "r001/ann_e_1847_2"}
    assert rd["disagreements"][0]["row_id"] == "r001"
    assert rd["disagreements"][0]["col_id"] == "ann_e_1847"
    assert rd["disagreements"][1]["col_id"] == "ann_e_1847_2"

    # 2. VLM stream stopper & degeneracy detector check all non-label cols (don't falsely trip on 3-col fig+dash!)
    valid_3col_rows = [[f"Pays {i}", f"{100 + i}", "-"] for i in range(15)]
    valid_3col_txt = "COLS: designation[40-200] | c01[210-300] | c02[310-400]\n" + "\n".join(
        f"R {100 + i * 20}-{115 + i * 20} | Pays {i} | {100 + i} | -" for i in range(15)
    )
    assert not _should_stop_stream(valid_3col_txt)
    assert not DigaVLM._is_degenerate_table({"columns": ["designation", "c01", "c02"], "rows": valid_3col_rows})

    # 3. arbitrate_cell uses bare ARBITRATE_PROMPT (no 'Prior readers saw') and upscales small crops to >= 65_536 px
    seen_calls: list[tuple[tuple[int, int], str, str]] = []
    stub_vlm = DigaVLM.__new__(DigaVLM)
    stub_vlm.has_adapter = True
    stub_vlm.server_client = None

    def _fake_generate(img, prompt, **kw):
        seen_calls.append((img.size, prompt, kw.get("assistant_prefix", "")))
        if kw.get("assistant_prefix") == "COLS: label[":
            return "COLS: label[40-200] | c01[210-350]\nR 100-120 | France | 451\nR 130-150 | Total | 451"
        return "2) 451"

    stub_vlm.generate = _fake_generate
    arb_out = stub_vlm.arbitrate_cell(Image.new("RGB", (36, 24), (240, 240, 240)), candidates=["451", "1) 451"])
    assert arb_out == "2) 451"
    arb_size, arb_prompt, _ = seen_calls[-1]
    assert arb_prompt == ARBITRATE_PROMPT
    assert "Prior readers" not in arb_prompt
    assert arb_size[0] * arb_size[1] >= 65_536

    # 4. read_table anchors attempt 1 directly on "COLS: label[" for grounded boxes,
    #    and keeps the deterministic retry fallback if attempt 1 returns ungrounded output.
    parsed_tbl = stub_vlm.read_table(Image.new("RGB", (200, 120), (240, 240, 240)))
    assert seen_calls[-1][2] == "COLS: label["
    assert parsed_tbl["columns"][0] == "label"

    retry_calls: list[tuple[str, float]] = []

    def _ungrounded_then_grounded(img, prompt, **kw):
        pref = kw.get("assistant_prefix", "")
        rep = kw.get("repetition_penalty", 1.0)
        retry_calls.append((pref, rep))
        if len(retry_calls) == 1:
            return "COLS: label | c01\nR | France | 451\nR | Total | 451"
        return "COLS: label[40-200] | c01[210-350]\nR 100-120 | France | 451\nR 130-150 | Total | 451"

    stub_vlm.generate = _ungrounded_then_grounded
    parsed_retry = stub_vlm.read_table(Image.new("RGB", (200, 120), (240, 240, 240)))
    assert retry_calls == [("COLS: label[", 1.0), ("COLS: label[", 1.06)]
    assert parsed_retry["col_boxes"][0] == (40, 200)

    # 4b. _LlamaServerClient.generate sends JPEG bytes and cache_prompt=True
    import base64
    import json
    import urllib.request
    from diga.models.vlm_reader import _LlamaServerClient

    captured_payloads: list[dict] = []

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            yield b'data: {"content": "451", "stop": true}\n'

    orig_urlopen = urllib.request.urlopen
    try:
        def _fake_urlopen(req, timeout=300):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp()

        urllib.request.urlopen = _fake_urlopen
        cli = _LlamaServerClient("http://127.0.0.1:18795", "<__media__>")
        out_txt = cli.generate(Image.new("RGB", (64, 64), (240, 240, 240)), ARBITRATE_PROMPT)
        assert out_txt == "451"
        assert captured_payloads[0]["cache_prompt"] is True
        raw_img_bytes = base64.b64decode(captured_payloads[0]["prompt"]["multimodal_data"][0])
        assert raw_img_bytes[:3] == b"\xff\xd8\xff", "Expected JPEG-encoded image payload!"
    finally:
        urllib.request.urlopen = orig_urlopen

    # 5. End-to-end DigaSuite: lazy restorer stays None on clean page, figure-column boxes_reliable ignores col-0 text
    #    disagreement, concurrent server_client pool runs Stage 4 cleanly, Rule 3 recovers '2) 451', Rule 2b closes sum!
    suite = DigaSuite.__new__(DigaSuite)
    suite.enable_restore = True
    suite.enable_cell = True
    suite.enable_arbitration = True
    suite.enable_box_refine = False
    suite.max_arbitrate_cells = 12
    suite._restore_ckpt = None
    suite._device = "cpu"
    suite.restorer = None

    class _StubVLM:
        server_client = object()  # Exercises concurrent ThreadPoolExecutor dispatch!

        def read_table(self, img, hint=None):
            return {
                "columns": ["Désignation", "Année 1847"],
                "col_boxes": [(40, 260), (300, 460)],
                "row_boxes": [(100, 120), (130, 150), (160, 180), (190, 210), (220, 240), (250, 270), (280, 300)],
                "rows": [
                    ["Pays Alpha", "100"],
                    ["Pays Beta", "200"],
                    ["Pays Gamma", "300"],
                    ["Pays Delta", "400"],
                    ["Pays Epsilon", "451"],  # missing key 2)
                    ["Pays Zeta", "540"],     # misread: should be 549 to close sum 2000!
                    ["TOTAUX", "2000"],
                ],
                "roles": [None, None, None, None, None, None, None],
                "head_texts": ["Désignation", "1847"],
                "notes": "",
                "cell_boxes": {
                    (r, c): [40 if c == 0 else 300, 100 + 30 * r, 260 if c == 0 else 460, 120 + 30 * r]
                    for r in range(7)
                    for c in range(2)
                },
            }

        def arbitrate_cell(self, crop, candidates=None):
            # Distinguish by candidate list passed from Stage 4
            if candidates and candidates[0] == "451":
                return "2) 451"
            if candidates and candidates[0] == "540":
                return "549"
            return candidates[0] if candidates else ""

        def generate(self, img, prompt, **kw):
            return "NONE"

    class _StubCellOCR:
        def predict_batch(self, crops, batch_size=128):
            # Pure non-figure text col 0 is skipped in Stage 3; only the 7 col-1 figure crops are batched!
            assert len(crops) == 7
            fig_preds = [
                ("100", 0.95, 0.01),
                ("200", 0.95, 0.01),
                ("300", 0.95, 0.01),
                ("400", 0.95, 0.01),
                ("1) 451", 0.80, 0.85),  # disagrees with '451' and misread key '1)' vs zoom '2)' -> Rule 3!
                ("548", 0.78, 0.02),     # disagrees with '540', zoom returns '549' which closes sum -> sum_and_zoom!
                ("2000", 0.95, 0.01),
            ]
            return [
                CellPrediction(
                    text=ft,
                    confidence=fc,
                    min_char_conf=fc,
                    char_confs=[fc],
                    runner_ups=[],
                    category="fig",
                    has_key_prob=fk,
                )
                for ft, fc, fk in fig_preds
            ]

    suite.vlm = _StubVLM()
    suite.cell_ocr = _StubCellOCR()

    clean_page = _synthetic_page(400, 300)
    out = suite.extract_table(clean_page)
    assert suite.restorer is None, "Lazy DigaRestorer must not be instantiated on clean pages!"
    assert out.boxes_reliable is True
    assert out.rows[4][1] == "2) 451"
    assert out.verified_by[(4, 1)] == "zoom_confirmed_key"
    assert out.rows[5][1] == "549"
    assert out.verified_by[(5, 1)] == "sum_and_zoom"


def test_same_figure_digits_only_and_zoom_override_threshold():
    from diga.models.suite import _same_figure_digits_only, _should_accept_zoom_override

    # Thousands-separator-only figure equivalences
    assert _same_figure_digits_only("1.391 078", "1.391.078")
    assert _same_figure_digits_only("1 234", "1,234")
    assert _same_figure_digits_only("1 234^*", "1.234^*")
    assert _same_figure_digits_only("1.391.078", "1391078")
    assert _same_figure_digits_only("1 234,5", "1.234,5")
    assert _same_figure_digits_only("-1 234", "-1.234")
    assert _same_figure_digits_only("2) 1 234", "2) 1.234")

    # Decimal-vs-integer, decimal punctuation, sign, and footnote-key mismatches MUST stay False
    assert not _same_figure_digits_only("1.5", "15")
    assert not _same_figure_digits_only("12.34", "1234")
    assert not _same_figure_digits_only("123^*", "123")
    assert not _same_figure_digits_only("12,5", "12.5")
    assert not _same_figure_digits_only("0.123", "0,123")
    assert not _same_figure_digits_only("1.234", "1234")
    assert not _same_figure_digits_only("1.234,567", "1,234.567")
    assert not _same_figure_digits_only("2) 1 234", "3) 1.234")
    assert not _same_figure_digits_only("2) 1 234", "1.234 2)")
    assert not _same_figure_digits_only("-1 234", "1.234")

    # Minimum cell_conf raised from 0.65 to 0.78 on plausible single-digit figure diff
    rows = [
        ["A", "127 959"],
        ["B", "146"],
    ]
    assert not _should_accept_zoom_override(rows, r_idx=0, c_idx=1, vlm_val="127 959", cand_val="127 059", cell_conf=0.65)
    assert not _should_accept_zoom_override(rows, r_idx=0, c_idx=1, vlm_val="127 959", cand_val="127 059", cell_conf=0.77)
    assert _should_accept_zoom_override(rows, r_idx=0, c_idx=1, vlm_val="127 959", cand_val="127 059", cell_conf=0.78)
    assert not _should_accept_zoom_override(rows, r_idx=0, c_idx=1, vlm_val="1.391 078", cand_val="1.391.078", cell_conf=0.95)


def test_breaks_closed_sum_and_stage4_arbitration_guards():
    from diga.models.cell_ocr import CellPrediction
    from diga.models.suite import DigaSuite, _breaks_closed_sum

    # 1. Unit tests for _breaks_closed_sum
    closed_rows = [
        ["North", "100"],
        ["South", "250"],
        ["Total", "350"],
    ]
    roles = ["data", "data", "total"]
    assert _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=1, candidate_val="260")
    assert _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=1, candidate_val="-")
    assert not _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=1, candidate_val="2) 250")
    assert _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=2, candidate_val="360")
    assert _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=2, candidate_val="-")
    assert not _breaks_closed_sum(closed_rows, roles, col_idx=1, row_idx=2, candidate_val="350")

    broken_rows = [
        ["North", "100"],
        ["South", "240"],
        ["Total", "350"],
    ]
    assert not _breaks_closed_sum(broken_rows, roles, col_idx=1, row_idx=1, candidate_val="230")
    assert not _breaks_closed_sum(broken_rows, roles, col_idx=1, row_idx=2, candidate_val="340")

    no_total_rows = [
        ["North", "100"],
        ["South", "250"],
        ["East", "350"],
    ]
    assert not _breaks_closed_sum(no_total_rows, [None, None, None], col_idx=1, row_idx=1, candidate_val="260")

    # Multiple subtotals in one column: closed block protected, broken block untouched
    multi_rows = [
        ["A", "10"],
        ["B", "20"],
        ["Sub 1", "30"],
        ["C", "40"],
        ["D", "55"],
        ["Total 2", "100"],
    ]
    multi_roles: list[str | None] = ["data", "data", "subtotal", "data", "data", "total"]
    assert _breaks_closed_sum(multi_rows, multi_roles, col_idx=1, row_idx=0, candidate_val="15")
    assert _breaks_closed_sum(multi_rows, multi_roles, col_idx=1, row_idx=2, candidate_val="35")
    assert not _breaks_closed_sum(multi_rows, multi_roles, col_idx=1, row_idx=3, candidate_val="45")
    assert not _breaks_closed_sum(multi_rows, multi_roles, col_idx=1, row_idx=5, candidate_val="95")

    # European dot-thousands with untagged TOTAUX row
    eu_rows = [
        ["Zaragoza", "17.580"],
        ["Huesca", "5.580"],
        ["TOTAUX", "23.160"],
    ]
    assert _breaks_closed_sum(eu_rows, [None, None, None], col_idx=1, row_idx=1, candidate_val="5.500")

    # 2. Stage 4 integration test:
    #    - col 1: closed sum (100 + 250 + 500 = 850):
    #      - r0 ('100' vs '105', has_key_prob=0.85 -> wants_key forces zoom; zoom also says '105'):
    #        Rule 2 zoom_confirmed_cell MUST be blocked by _breaks_closed_sum!
    #      - r1 ('250' vs '260', has_key_prob=0.01): skipped from arb_jobs -> 0 zoom calls!
    #    - col 2: non-sum column (no total):
    #      - r0 ('1.391 078' vs '1.391.078'): both_families_agree, keeps '1.391 078', 0 zoom calls!
    #      - r1 ('412' vs '418', conf=0.77): below 0.78 threshold -> skipped from arb_jobs, keeps '412', 0 zoom calls!
    suite = DigaSuite.__new__(DigaSuite)
    suite.enable_restore = False
    suite.enable_cell = True
    suite.enable_arbitration = True
    suite.enable_box_refine = False
    suite.max_arbitrate_cells = 12
    suite._restore_ckpt = None
    suite._device = "cpu"
    suite.restorer = None

    arb_calls: list[list[str]] = []

    class _StubVLM:
        server_client = None

        def read_table(self, img, hint=None):
            return {
                "columns": ["label", "c01", "c02"],
                "col_boxes": [(40, 200), (220, 380), (400, 580)],
                "row_boxes": [(100, 120), (130, 150), (160, 180), (190, 210)],
                "rows": [
                    ["Alpha", "100", "1.391 078"],
                    ["Beta", "250", "412"],
                    ["Gamma", "500", "900"],
                    ["Total", "850", "-"],
                ],
                "roles": ["data", "data", "data", "total"],
                "head_texts": ["Label", "C1", "C2"],
                "notes": "",
                "cell_boxes": {
                    (r, c): [40 + c * 180, 100 + 30 * r, 200 + c * 180, 120 + 30 * r]
                    for r in range(4)
                    for c in range(3)
                },
            }

        def arbitrate_cell(self, crop, candidates=None):
            arb_calls.append(list(candidates or []))
            # Agree with DigaCell's '105' on r0/c1 to prove Rule 2 is blocked by _breaks_closed_sum!
            return candidates[1] if candidates and len(candidates) > 1 else ""

        def generate(self, img, prompt, **kw):
            return "NONE"

    class _StubCellOCR:
        def predict_batch(self, crops, batch_size=128):
            # Pure non-figure text col 0 is skipped in Stage 3; only the 8 figure-column cells (cols 1..2) are batched
            assert len(crops) == 8
            grid = [
                [("105", 0.92, 0.85), ("1.391.078", 0.96, 0.01)],
                [("260", 0.92, 0.01), ("418", 0.77, 0.01)],
                [("500", 0.95, 0.01), ("900", 0.95, 0.01)],
                [("850", 0.95, 0.01), ("-", 0.95, 0.01)],
            ]
            preds = []
            for r in range(4):
                for c in range(2):
                    txt, conf, kp = grid[r][c]
                    preds.append(
                        CellPrediction(
                            text=txt,
                            confidence=conf,
                            min_char_conf=conf,
                            char_confs=[conf],
                            runner_ups=[],
                            category="fig",
                            has_key_prob=kp,
                        )
                    )
            return preds

    suite.vlm = _StubVLM()
    suite.cell_ocr = _StubCellOCR()

    out = suite.extract_table(_synthetic_page(400, 300))
    # Thousands-separator punctuation diff counts as both_families_agree, keeping faithful VLM formatting
    assert out.rows[0][2] == "1.391 078"
    assert out.verified_by[(0, 2)] == "both_families_agree"
    # Closed sum blocks both arb_jobs (r1/c1) and Rule 2 zoom_confirmed_cell even after wants_key zoom (r0/c1)
    assert out.rows[0][1] == "100"
    assert out.verified_by[(0, 1)] == "disputed_kept_vlm"
    assert out.rows[1][1] == "250"
    assert out.verified_by[(1, 1)] == "disputed_kept_vlm"
    # Low-confidence (0.77 < 0.78) cell is not overridden or zoomed
    assert out.rows[1][2] == "412"
    assert out.verified_by[(1, 2)] == "disputed_kept_vlm"
    # Only the wants_key=True cell (r0/c1) triggered a zoom call; 0 calls for thousands-sep, closed-sum, or <0.78!
    assert arb_calls == [["100", "105"]]


def test_parse_float_mixed_dot_space_effective_roles_and_top_sumas():
    from diga.models.suite import (
        _breaks_closed_sum,
        _broken_sum_columns,
        _check_sum_closure,
        _col_sum_tolerance,
        _col_uses_dot_thousands,
        _effective_roles,
        _parse_float,
    )

    # Mixed dot+space thousands parse cleanly even with default dot_thousands=False
    assert _parse_float("4.102 802") == 4102802.0
    assert _parse_float("4.102 802", dot_thousands=True) == 4102802.0
    assert _parse_float("4.102 802,5") == 4102802.5
    assert _parse_float("1.234.567,25") == 1234567.25

    # Majority check in _col_uses_dot_thousands tolerates a single malformed typo like '5.0 0'
    rows_dot = [
        ["A", "17.580", "12.5"],
        ["B", "4.102 802", "8.4"],
        ["C", "9.320", "3.1"],
        ["D", "5.0 0", "1.234"],  # 1 typo in European dot-thousands col 1
        ["E", "12.400", "2.0"],
    ]
    assert _col_uses_dot_thousands(rows_dot, 1) is True
    assert _col_uses_dot_thousands(rows_dot, 2) is False
    assert _col_sum_tolerance(rows_dot, 1, dot_thousands=True) == 0.5

    # _effective_roles checks row[:2] and merges missing total/subtotal labels even when some rows are tagged
    rows_roles = [
        ["1.ª", "Zaragoza", "100"],
        ["", "Sub-total", "100"],
        ["2.ª", "Huesca", "200"],
        ["", "Sumas anteriores", "300"],
        ["", "TOTAL", "300"],
    ]
    eff = _effective_roles(rows_roles, [None, "subtotal", None, None, None])
    assert eff == [None, "subtotal", None, None, "total"]
    eff_sub = _effective_roles(rows_roles, [None, None, None, None, "total"])
    assert eff_sub == [None, "subtotal", None, None, "total"]

    # Top-of-table SUMAS at r==0 summing r1..rN (no bottom total)
    rows_top_broken = [
        ["SUMAS", "350", "500"],
        ["Álava", "100", "200"],
        ["Albacete", "240", "300"],  # misread: should be 250
    ]
    roles_top: list[str | None] = [None, None, None]
    assert _broken_sum_columns(rows_top_broken, roles_top) == {1}
    assert _check_sum_closure(rows_top_broken, roles_top, col_idx=1, row_idx=2, candidate_val="250")
    assert _check_sum_closure(rows_top_broken, roles_top, col_idx=1, row_idx=0, candidate_val="340")
    assert _breaks_closed_sum(rows_top_broken, roles_top, col_idx=2, row_idx=0, candidate_val="510")
    assert _breaks_closed_sum(rows_top_broken, roles_top, col_idx=2, row_idx=1, candidate_val="210")
    assert not _breaks_closed_sum(rows_top_broken, roles_top, col_idx=1, row_idx=2, candidate_val="230")


def test_horizontal_row_relations_rule1h_and_runner_up_double_sum():
    from diga.models.cell_ocr import CellPrediction
    from diga.models.suite import (
        DigaSuite,
        _breaks_closed_row_eq,
        _broken_sum_columns,
        _check_row_eq_closure,
        _discover_row_relations,
    )

    # 1. Discover add3 (a + b = c)
    rows_add3 = [
        ["A", "10", "20", "30"],
        ["B", "15", "25", "40"],
        ["C", "30", "12", "42"],
        ["D", "40", "50", "90"],
        ["E", "10", "15", "26"],  # broken row: 10 + 15 != 26 (should be 25)
    ]
    rels_add3 = _discover_row_relations(rows_add3, [None] * 5)
    assert any(r.kind == "add3" and {c for c, _ in r.terms} == {1, 2, 3} for r in rels_add3)
    assert _check_row_eq_closure(rows_add3, [None] * 5, rels_add3, r_idx=4, c_idx=3, cand_val="25")
    assert not _check_row_eq_closure(rows_add3, [None] * 5, rels_add3, r_idx=4, c_idx=3, cand_val="24")
    assert _breaks_closed_row_eq(rows_add3, [None] * 5, rels_add3, r_idx=0, c_idx=1, cand_val="11")
    assert not _breaks_closed_row_eq(rows_add3, [None] * 5, rels_add3, r_idx=4, c_idx=3, cand_val="27")

    # 2. Discover sum_n (c_tot = sum of 3 other cols)
    rows_sum4 = [
        ["A", "10", "20", "30", "60"],
        ["B", "5", "15", "25", "45"],
        ["C", "12", "8", "10", "30"],
        ["D", "100", "200", "50", "350"],
        ["E", "7", "3", "9", "19"],
    ]
    rels_sum4 = _discover_row_relations(rows_sum4, [None] * 5)
    assert any(r.kind == "sum_n" and {c for c, _ in r.terms} == {1, 2, 3, 4} for r in rels_sum4)

    # 3. Discover diff4 (a - b = c - d) and exclude mutually exclusive +/- net-difference cols from vertical sums
    rows_diff4 = [
        ["A", "100", "80", "20", "-"],
        ["B", "120", "90", "30", "-"],
        ["C", "50", "70", "-", "20"],
        ["D", "60", "85", "-", "25"],
        ["E", "200", "150", "50", "-"],
        ["TOTAL", "530", "475", "55", "-"],  # Net diff total 55 = (20+30+50) - (20+25); cols 3 & 4 don't sum vertically!
    ]
    roles_diff4: list[str | None] = [None, None, None, None, None, "total"]
    rels_diff4 = _discover_row_relations(rows_diff4, roles_diff4)
    assert any(r.kind == "diff4" and {c for c, _ in r.terms} == {1, 2, 3, 4} for r in rels_diff4)
    assert _broken_sum_columns(rows_diff4, roles_diff4, row_rels=rels_diff4) == set()
    # Breaking col 1 vertical sum is STILL detected even though col 1 is in diff4
    rows_diff4_err = [list(r) for r in rows_diff4]
    rows_diff4_err[0][1] = "110"
    assert _broken_sum_columns(rows_diff4_err, roles_diff4, row_rels=rels_diff4) == {1}

    # 4. End-to-end Stage 4: Rule 1h, runner_up_double_sum (accepts p>=0.015, rejects p=0.001 misprint
    #    & closed-sum col), and dash-zoom pruning in broken-sum columns!
    suite = DigaSuite.__new__(DigaSuite)
    suite.enable_restore = False
    suite.enable_cell = True
    suite.enable_arbitration = True
    suite.enable_box_refine = False
    suite.max_arbitrate_cells = 12
    suite._restore_ckpt = None
    suite._device = "cpu"
    suite.restorer = None

    arb_calls: list[list[str]] = []

    # Table satisfies col1 + col2 == col3 across 13/17 rows (76.5% >= 75%) AND vertical totals at last row:
    # - r0: 100 + 50 = 150 (closed)
    # - r1: 200 + 60 = 260 (closed; DigaCell disagrees with 205 -> blocked by _breaks_closed_row_eq!)
    # - r2: 160 + 40 = 220 (VLM & Cell BOTH read '160', true '180'; runner-up ('8', 0.045) closes BOTH row & col1!)
    # - r3: 210 + 90 = 330 (genuine misprint: crisp '210', runner-up ('4', 0.001) < 0.015 -> MUST STAY '210'!)
    # - r4: 300 + 70 = 375 (VLM read '375', Cell read '370' conf=0.85; col3 total is off by 10 so ONLY Rule 1h fires!)
    # - r5:   - + 80 =  80 (dash cell in broken col1; Cell reads '' -> pruned from Stage 4 zoom!)
    # - r6..r15: 10 clean rows (10 + 5 = 15 each)
    # - r16 TOTAL: col1=1090 (closed once r2 160->180), col2=440 (already closed!), col3=1550 (off by 15 -> 10 after r4)
    base_rows = [
        ["Alpha", "100", "50", "150"],
        ["Beta", "200", "60", "260"],
        ["Gamma", "160", "40", "220"],
        ["Delta", "210", "90", "330"],
        ["Epsilon", "300", "70", "375"],
        ["Zeta", "-", "80", "80"],
    ] + [[f"Item{chr(65 + i)}", "10", "5", "15"] for i in range(10)] + [
        ["TOTAL", "1090", "440", "1550"],
    ]
    n_rows_s4 = len(base_rows)

    class _StubVLM:
        server_client = None

        def read_table(self, img, hint=None):
            return {
                "columns": ["label", "c01", "c02", "c03"],
                "col_boxes": [(20, 160), (200, 320), (360, 480), (520, 660)],
                "row_boxes": [(60 + 25 * r, 80 + 25 * r) for r in range(n_rows_s4)],
                "rows": [list(r) for r in base_rows],
                "roles": [None] * (n_rows_s4 - 1) + ["total"],
                "head_texts": ["Label", "A", "B", "A+B"],
                "notes": "",
                "cell_boxes": {
                    (r, c): [20 + c * 170, 60 + 25 * r, 150 + c * 170, 80 + 25 * r]
                    for r in range(n_rows_s4)
                    for c in range(4)
                },
            }

        def arbitrate_cell(self, crop, candidates=None):
            arb_calls.append(list(candidates or []))
            return candidates[0] if candidates else ""

        def generate(self, img, prompt, **kw):
            return "NONE"

    class _StubCellOCR:
        def predict_batch(self, crops, batch_size=128):
            # Pure-text col 0 is skipped -> n_rows_s4 * 3 crops (cols 1, 2, 3)
            assert len(crops) == n_rows_s4 * 3
            grid = [
                [("100", 0.96, []), ("50", 0.96, []), ("150", 0.96, [])],
                [("205", 0.90, []), ("60", 0.96, []), ("260", 0.96, [])],
                [
                    ("160", 0.88, [("7", 0.005), ("8", 0.045), ("6", 0.005)]),
                    ("40", 0.96, [("6", 0.08), ("8", 0.005)]),  # col2 is CLOSED -> '60' MUST NOT break col2!
                    ("220", 0.96, []),
                ],
                [
                    ("210", 0.99, [("7", 0.001), ("4", 0.001), ("8", 0.001)]),  # crisp misprint (p=0.001 < 0.015)!
                    ("90", 0.96, []),
                    ("330", 0.96, []),
                ],
                [("300", 0.96, []), ("70", 0.96, []), ("370", 0.85, [])],  # Rule 1h closes r4 (col3 total stays off)!
                [("", 0.60, []), ("80", 0.96, []), ("80", 0.96, [])],       # dash vs '' in broken col1 -> pruned!
            ] + [
                [("10", 0.96, []), ("5", 0.96, []), ("15", 0.96, [])] for _ in range(10)
            ] + [
                [("1090", 0.96, []), ("440", 0.96, []), ("1550", 0.96, [])],
            ]
            preds = []
            for r in range(n_rows_s4):
                for c in range(3):
                    txt, conf, ru = grid[r][c]
                    preds.append(
                        CellPrediction(
                            text=txt,
                            confidence=conf,
                            min_char_conf=conf,
                            char_confs=[conf] * max(1, len(txt)),
                            runner_ups=ru,
                            category="fig",
                            has_key_prob=0.01,
                        )
                    )
            return preds

    suite.vlm = _StubVLM()
    suite.cell_ocr = _StubCellOCR()

    out = suite.extract_table(_synthetic_page(400, 300))
    # Rule 1h closed r4/c3 to '370' via horizontal equation (not vertical sum)
    assert out.rows[4][3] == "370"
    assert out.verified_by[(4, 3)] == "row_eq_and_cell"
    # runner_up_double_sum fixed r2/c1 '160' -> '180' (p=0.045 >= 0.015, closing both r2 and col1!)
    assert out.rows[2][1] == "180"
    assert out.verified_by[(2, 1)] == "runner_up_double_sum"
    # Closed col2 was NOT broken by r2/c2 runner-up '60'
    assert out.rows[2][2] == "40"
    # Crisp printed misprint r3/c1 ('210', runner-up p=0.001 < 0.015) was faithfully preserved!
    assert out.rows[3][1] == "210"
    assert out.verified_by[(3, 1)] == "both_families_agree"
    # Closed row r1 blocked '200' -> '205' AND dash r5/c1 ('-' vs '') emitted ZERO zoom calls!
    assert out.rows[1][1] == "200"
    assert arb_calls == []


def test_margin_footnote_detector_filters_space_thousands_dates_and_blank_continuation():
    from diga.models.suite import detect_margin_footnote_candidates

    # Synthetic 600x260 image with vertical rule at x=200 separating col 0 (label) and col 1 (figure/date).
    H, W = 260, 600
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    img[:, 200:203] = 25

    def _draw_cluster(y0: int, xs: list[int], gw: int = 8, gh: int = 18) -> None:
        for gx in xs:
            img[y0 : y0 + gh, gx : gx + gw] = 25

    # Row 0 (y=24..42): space-thousands '2 557 381' (3 spaced clusters matching 3 whitespace groups -> MUST REJECT)
    _draw_cluster(24, [30, 42, 54])
    _draw_cluster(24, [240])
    _draw_cluster(24, [272, 284, 296])
    _draw_cluster(24, [328, 340, 352])

    # Row 1 (y=74..92): date cell 'E. 31-12-32' (prefix 'E.' + gap + date -> MUST REJECT)
    _draw_cluster(74, [30, 42, 54])
    _draw_cluster(74, [225])
    _draw_cluster(74, [268, 280, 292, 304, 316, 328])

    # Row 2 (y=124..142): blank col-0 continuation with a vertical brace/glyph near right edge -> MUST REJECT lbl_kc
    #                     and European dot number '4.358' with tiny dot between '4' and '358' -> MUST REJECT fig_kc
    img[120:148, 174:179] = 25  # tall brace stem / ink on blank continuation row 2
    img[128:140, 162:170] = 25  # extra ink on blank continuation row 2
    _draw_cluster(124, [260])
    img[138:141, 276:279] = 25  # tiny baseline dot in gap
    _draw_cluster(124, [286, 298, 310])

    # Row 3 (y=184..202): genuine left-margin key '4)' + wide gap + '4.358' -> MUST DETECT!
    _draw_cluster(184, [30, 42, 54])
    img[185:201, 214:223] = 25
    img[184:202, 226:230] = 25
    _draw_cluster(184, [286, 298, 310, 322])

    rows = [
        ["France", "2 557 381"],
        ["España", "E. 31-12-32"],
        ["", "4.358"],
        ["Italia", "4.358"],
    ]
    roles: list[str | None] = [None, None, None, None]
    boxes = {
        (0, 0): [45.0, 88.0, 320.0, 166.0],
        (0, 1): [395.0, 88.0, 610.0, 166.0],
        (1, 0): [45.0, 280.0, 320.0, 358.0],
        (1, 1): [370.0, 280.0, 580.0, 358.0],
        (2, 1): [425.0, 472.0, 560.0, 550.0],
        (3, 0): [45.0, 704.0, 320.0, 782.0],
        (3, 1): [352.0, 704.0, 560.0, 782.0],
    }
    col_x = {0: (40.0, 325.0), 1: (345.0, 620.0)}
    fig_cands, lbl_cands = detect_margin_footnote_candidates(Image.fromarray(img), rows, roles, boxes, col_x)
    assert [(c["row"], c["col"]) for c in fig_cands] == [(3, 1)]
    assert lbl_cands == []


def test_refine_geometry_tilt_aware_x_ditto_skip_and_unruled_right_expansion():
    import cv2
    from diga.models.suite import refine_table_cell_geometry

    # 500x400 mildly tilted table (-4 deg, dy/dx = -0.07) with:
    # - col 1 dominated (>50%) by ditto marks '»' (skipped during col_ab propagation)
    # - col 2 unruled with digits shifting horizontally with tilt across rows and extending past raw x1
    H, W = 400, 500
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    slope = -0.07
    v_slope_px = -slope  # perpendicular vertical column slant dx_px / dy_px
    col_xs = [(35, 165), (195, 255), (295, 420)]
    base_ys = [60, 110, 160, 210, 260, 310]
    y_mid_px = float(np.mean(base_ys))
    rows = [
        ["Provincia A", "120", "17.580"],
        ["Provincia B", "»", "24.100"],
        ["Provincia C", "»", "31.900"],
        ["Provincia D", "»", "18.450"],
        ["Provincia E", "»", "29.220"],
        ["TOTAL", "-", "121.250"],
    ]
    raw_boxes: dict[tuple[int, int], list[float]] = {}
    ink_right_pm: dict[tuple[int, int], float] = {}
    for r, y0 in enumerate(base_ys):
        dx_row_px = v_slope_px * (y0 - y_mid_px)
        for c, (x0, x1) in enumerate(col_xs):
            ax0 = int(round(x0 + dx_row_px))
            ax1 = int(round((x1 + (10 if c == 2 else 0)) + dx_row_px))
            if c == 1 and rows[r][c] in ("»", "-"):
                # Small ditto/dash stroke in the middle of col 1
                mx = (ax0 + ax1) // 2
                ym = int(round(y0 + slope * (mx - 250)))
                img[ym - 2 : ym + 2, mx - 6 : mx + 6] = 25
            else:
                pts = np.array([
                    [ax0 + 4, int(round(y0 + slope * (ax0 + 4 - 250) - 5))],
                    [ax1 - 2, int(round(y0 + slope * (ax1 - 2 - 250) - 5))],
                    [ax1 - 2, int(round(y0 + slope * (ax1 - 2 - 250) + 5))],
                    [ax0 + 4, int(round(y0 + slope * (ax0 + 4 - 250) + 5))],
                ], dtype=np.int32)
                cv2.fillPoly(img, [pts], (25, 25, 25))
                if c == 2:
                    ink_right_pm[(r, c)] = (ax1 - 2) * 1000.0 / W
            # Coarse vertical-column raw box (no tilt X shift, slightly tight right edge on col 2)
            raw_boxes[(r, c)] = [x0 * 1000.0 / W, (y0 - 10) * 1000.0 / H, x1 * 1000.0 / W, (y0 + 10) * 1000.0 / H]

    boxes, _ = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)
    # Row 0 and Row 5 col 2 must capture the tilt-shifted rightmost ink without clipping!
    assert boxes[(0, 2)][2] >= ink_right_pm[(0, 2)] - 2.0, f"Top row clipped right: {boxes[(0, 2)]} vs {ink_right_pm[(0, 2)]}"
    assert boxes[(5, 2)][2] >= ink_right_pm[(5, 2)] - 2.0, f"Bottom row clipped right: {boxes[(5, 2)]} vs {ink_right_pm[(5, 2)]}"
    # Monotonic row Y centers across dense col 2 (no row-phase slip across ditto col 1)
    ycs = [0.5 * (boxes[(r, 2)][1] + boxes[(r, 2)][3]) for r in range(6)]
    assert all(ycs[i + 1] > ycs[i] + 5.0 for i in range(5)), f"Non-monotonic row centers: {ycs}"


def test_diga_suite_torch_lock_stage5_cache_prompt_and_ink_overlap(monkeypatch):
    import inspect
    import threading
    from diga.models import suite as suite_mod
    from diga.models.cell_ocr import CellPrediction
    from diga.models.suite import DigaSuite, _vlm_generate_no_cache

    class _TrackingLock:
        def __init__(self):
            self.held = False
            self.acquires = 0

        def __enter__(self):
            assert not self.held
            self.held = True
            self.acquires += 1
            return self

        def __exit__(self, *args):
            self.held = False
            return False

    def _run_suite_mode(*, use_server: bool, verify_overlap: bool = False):
        lock = _TrackingLock()
        events: list[tuple[str, bool]] = []
        s5_kwargs: list[dict] = []
        ink_started = threading.Event()
        overlap_ok = {"seen": False}

        if verify_overlap:
            orig_extract = suite_mod._extract_ink_and_vrules

            def _wrapped_extract(im):
                ink_started.set()
                return orig_extract(im)

            monkeypatch.setattr(suite_mod, "_extract_ink_and_vrules", _wrapped_extract)

        # Build an image with a genuine left-margin footnote key on row 0 col 1 so Stage 5 fires!
        H, W = 200, 500
        arr = np.full((H, W, 3), 240, dtype=np.uint8)
        arr[:, 190:193] = 25
        for r, y in enumerate([44, 104]):
            for gx in range(30, 96, 12):
                arr[y : y + 18, gx : gx + 8] = 25
            if r == 0:
                arr[y + 1 : y + 17, 202:211] = 25
                arr[y : y + 18, 214:218] = 25
            for gx in range(265, 318, 12):
                arr[y : y + 18, gx : gx + 8] = 25
        page_img = Image.fromarray(arr)

        suite = DigaSuite.__new__(DigaSuite)
        suite.enable_restore = True
        suite.enable_cell = True
        suite.enable_arbitration = True
        suite.enable_box_refine = False
        suite.max_arbitrate_cells = 8
        suite._restore_ckpt = None
        suite._device = "cpu"
        suite.torch_lock = lock

        class _StubRestorer:
            def restore_image(self, im, force=False, rectify=True):
                events.append(("restore", lock.held))
                return im, {"restored": True, "rectify": {}}

        class _StubVLM:
            server_client = object() if use_server else None

            def read_table(self, im, hint=None):
                events.append(("vlm_read_table", lock.held))
                if verify_overlap:
                    # Must start concurrently on the background worker while read_table is executing
                    overlap_ok["seen"] = ink_started.wait(timeout=2.0)
                return {
                    "columns": ["label", "c01"],
                    "col_boxes": [(50, 365), (400, 650)],
                    "row_boxes": [(210, 320), (510, 620)],
                    "rows": [["Espagne", "4.358"], ["France", "1.920"]],
                    "roles": [None, None],
                    "head_texts": ["Pays", "Val"],
                    "notes": "",
                    "cell_boxes": {
                        (0, 0): [60.0, 210.0, 356.0, 320.0],
                        (0, 1): [404.0, 210.0, 640.0, 320.0],
                        (1, 0): [60.0, 510.0, 356.0, 620.0],
                        (1, 1): [530.0, 510.0, 640.0, 620.0],
                    },
                }

            def arbitrate_cell(self, crop, candidates=None):
                events.append(("vlm_arbitrate", lock.held))
                return candidates[0] if candidates else ""

            def generate(self, im, prompt, **kw):
                events.append(("vlm_s5_generate", lock.held))
                s5_kwargs.append(dict(kw))
                return "4)"

        class _StubCellOCR:
            def predict_batch(self, crops, batch_size=128):
                events.append(("cell_ocr", lock.held))
                # Pure text col 0 is skipped -> only 2 crops for col 1!
                assert len(crops) == 2
                return [
                    CellPrediction("4.358", 0.95, 0.95, [0.95], [], "fig", 0.01),
                    CellPrediction("1.929", 0.85, 0.85, [0.85], [], "fig", 0.01),  # triggers Stage 4 zoom
                ]

        suite.restorer = _StubRestorer()
        suite.vlm = _StubVLM()
        suite.cell_ocr = _StubCellOCR()

        res = suite.extract_table(page_img, force_restore=True)
        return res, events, s5_kwargs, lock, overlap_ok["seen"]

    # 1. Server mode: torch_lock held ONLY on PyTorch stages (restore + cell_ocr), NEVER on HTTP VLM,
    #    and _extract_ink_and_vrules overlaps concurrently during Stage 2 VLM wait!
    res_srv, ev_srv, kw_srv, lock_srv, overlapped = _run_suite_mode(use_server=True, verify_overlap=True)
    assert res_srv.rows[0][1] == "4) 4.358"
    assert overlapped is True, "_extract_ink_and_vrules did not overlap with Stage 2 VLM wait!"
    assert dict(ev_srv) == {
        "restore": True,
        "vlm_read_table": False,
        "cell_ocr": True,
        "vlm_arbitrate": False,
        "vlm_s5_generate": False,
    }
    assert lock_srv.acquires == 2
    assert kw_srv and all(k.get("cache_prompt") is False for k in kw_srv)

    # 2. PyTorch VLM mode (server_client is None): torch_lock held on ALL PyTorch GPU sections!
    res_pt, ev_pt, kw_pt, lock_pt, _ = _run_suite_mode(use_server=False)
    assert res_pt.rows[0][1] == "4) 4.358"
    assert dict(ev_pt) == {
        "restore": True,
        "vlm_read_table": True,
        "cell_ocr": True,
        "vlm_arbitrate": True,
        "vlm_s5_generate": True,
    }
    assert lock_pt.acquires == 5
    assert kw_pt and all(k.get("cache_prompt") is False for k in kw_pt)

    # 3. _vlm_generate_no_cache degrades safely when a VLM callable does not accept cache_prompt
    class _LegacyVLM:
        def __init__(self):
            self.called = False

        def generate(self, img, prompt, max_new_tokens=16, max_pixels=65536):
            self.called = True
            return "NONE"

    leg = _LegacyVLM()
    assert _vlm_generate_no_cache(leg, Image.new("RGB", (32, 32)), "p", max_new_tokens=16, max_pixels=65536) == "NONE"
    assert leg.called is True

    # 4. Verify DigaSuite.__init__ accepts torch_lock keyword argument
    assert "torch_lock" in inspect.signature(DigaSuite.__init__).parameters


def test_sanitize_vlm_hint_and_prompt_forwarding(monkeypatch):
    from diga.models.format import TABLE_PROMPT, TEXT_PROMPT
    from diga.models.vlm_reader import DigaVLM, _sanitize_vlm_hint

    monkeypatch.delenv("DIGA_VLM_RAW_HINT", raising=False)

    # Empty / whitespace-only inputs collapse to ""
    assert _sanitize_vlm_hint(None) == ""
    assert _sanitize_vlm_hint("") == ""
    assert _sanitize_vlm_hint("   \n\t  ") == ""

    # Concise schema hints (<= 320 chars and <= 3 non-empty lines) are kept and whitespace-joined
    assert _sanitize_vlm_hint("Columns: Pays, 1847, 1848.") == "Columns: Pays, 1847, 1848."
    assert (
        _sanitize_vlm_hint("  Cols: label, c01, c02\n\n  Rows: 1847-1856  \n  Units: francs ")
        == "Cols: label, c01, c02 Rows: 1847-1856 Units: francs"
    )

    # Exact length (320 vs 321 chars) and line-count (3 vs 4 non-empty lines) boundaries
    hint_320 = "x" * 320
    hint_321 = "x" * 321
    assert _sanitize_vlm_hint(hint_320) == hint_320
    assert _sanitize_vlm_hint(hint_321) == ""
    assert _sanitize_vlm_hint("Line 1\nLine 2\nLine 3") == "Line 1 Line 2 Line 3"
    assert _sanitize_vlm_hint("Line 1\nLine 2\nLine 3\nLine 4") == ""

    # Multi-paragraph cloud-LLM prose essay is dropped by default and when DIGA_VLM_RAW_HINT is falsy
    essay = (
        "This historical trade table spans two facing columns with sub-headings for imports and exports.\n\n"
        "Pay close attention to ditto marks, archaic French accents, and footnote keys printed before numbers.\n\n"
        "Preserve every printed misprint without correcting totals, keep leader dots out of numeric cells, "
        "and emit all subtotal rows in strict visual reading order from top to bottom.\n\n"
        "When a brace groups several commodities, repeat the shared label on each enclosed row."
    )
    assert len(essay) > 320
    assert _sanitize_vlm_hint(essay) == ""
    for off_val in ("0", "false", "no"):
        monkeypatch.setenv("DIGA_VLM_RAW_HINT", off_val)
        assert _sanitize_vlm_hint(essay) == ""

    # DIGA_VLM_RAW_HINT=1 / true / yes forwards the raw stripped hint verbatim
    for on_val in ("1", "true", "yes", " TRUE "):
        monkeypatch.setenv("DIGA_VLM_RAW_HINT", on_val)
        assert _sanitize_vlm_hint(f"\n  {essay}  \n") == essay

    # End-to-end prompt forwarding in DigaVLM.read_table and DigaVLM.read_text
    seen_prompts: list[str] = []
    stub_vlm = DigaVLM.__new__(DigaVLM)
    stub_vlm.has_adapter = True
    stub_vlm.server_client = None

    def _fake_generate(img, prompt, **kw):
        seen_prompts.append(prompt)
        if kw.get("assistant_prefix") == "COLS: label[":
            return "COLS: label[40-200] | c01[210-350]\nR 100-120 | France | 451"
        return "L 100-120 | Preface line one."

    stub_vlm.generate = _fake_generate
    img = Image.new("RGB", (120, 80), (240, 240, 240))

    monkeypatch.delenv("DIGA_VLM_RAW_HINT", raising=False)
    stub_vlm.read_table(img, hint="Cols: pays, val\nUnits: francs")
    assert seen_prompts[-1] == f"{TABLE_PROMPT}\nHint: Cols: pays, val Units: francs"

    stub_vlm.read_table(img, hint=essay)
    assert seen_prompts[-1] == TABLE_PROMPT

    stub_vlm.read_text(img, hint="Two-column preface.")
    assert seen_prompts[-1] == f"{TEXT_PROMPT}\nHint: Two-column preface."

    stub_vlm.read_text(img, hint=essay)
    assert seen_prompts[-1] == TEXT_PROMPT

    monkeypatch.setenv("DIGA_VLM_RAW_HINT", "1")
    stub_vlm.read_table(img, hint=essay)
    assert seen_prompts[-1] == f"{TABLE_PROMPT}\nHint: {essay}"

    stub_vlm.read_text(img, hint=essay)
    assert seen_prompts[-1] == f"{TEXT_PROMPT}\nHint: {essay}"


def test_refine_geometry_aligns_drifted_columns_on_ruled_tables():
    from diga.models.suite import refine_table_cell_geometry

    # Synthetic 1000x600 ruled 8-column table with 9 crisp vertical rules (mirroring
    # censo-ejidal-mx-1935/p23 horizontal drift where c05..c07 drifted left across rules).
    H, W = 600, 1000
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    rules_x = [52, 198, 342, 440, 537, 634, 731, 828, 925]
    for rx in rules_x:
        img[80:520, rx : rx + 2] = 25

    true_col_ink = [
        (64, 140),
        (286, 325),
        (384, 423),
        (482, 520),
        (580, 617),
        (691, 715),
        (788, 812),
        (885, 909),
    ]
    # Drifted VLM col_boxes: c00..c04 aligned, c05 drifted left (midpoint right_lim=701.5 slices
    # c05's digits [691..715] in half!), c06 landed on empty whitespace, c07 landed in c06's slot!
    drifted_col_boxes = [
        (62, 196),
        (287, 327),
        (398, 425),
        (496, 522),
        (579, 618),
        (652, 673),
        (730, 752),
        (808, 830),
    ]
    row_ys = [120 + r * 36 for r in range(10)]
    rows = [[f"19{20 + r}", "845", "374", "194", "190", "704", "328", "223"] for r in range(10)]
    raw_boxes: dict[tuple[int, int], list[float]] = {}
    gt_boxes: dict[tuple[int, int], list[float]] = {}
    for r, y0 in enumerate(row_ys):
        for c, (ix0, ix1) in enumerate(true_col_ink):
            # Draw 3 distinct digit strokes spanning [ix0, ix1]
            step = max(6, (ix1 - ix0) // 3)
            for gx in range(ix0, ix1 - 3, step):
                img[y0 : y0 + 14, gx : min(ix1, gx + max(4, step - 3))] = 25
            gt_boxes[(r, c)] = [ix0 * 1000.0 / W, y0 * 1000.0 / H, ix1 * 1000.0 / W, (y0 + 14) * 1000.0 / H]
            dx0, dx1 = drifted_col_boxes[c]
            raw_boxes[(r, c)] = [dx0 * 1000.0 / W, (y0 - 4) * 1000.0 / H, dx1 * 1000.0 / W, (y0 + 18) * 1000.0 / H]

    boxes, _ = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)
    for r in range(10):
        for c in (5, 6, 7):
            b = boxes[(r, c)]
            gt = gt_boxes[(r, c)]
            assert (b[2] - b[0]) >= 18.0, f"Collapsed box at ({r},{c}): {b}"
            assert box_iou(b, gt) >= 0.72, f"Low IoU at ({r},{c}): {b} vs {gt}"
            assert b[0] > rules_x[c] and b[2] < rules_x[c + 1], f"Box ({r},{c}) crossed rule: {b}"


def test_refine_geometry_aligns_drifted_columns_on_unruled_tables_and_never_slices_cc():
    from diga.models.suite import refine_table_cell_geometry

    # (a) Unruled 6-column table (ZERO vertical rules) where c03..c05 drifted left across ink columns
    H, W = 500, 1000
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    true_col_ink = [
        (55, 190),
        (250, 295),
        (360, 405),
        (510, 555),
        (650, 695),
        (790, 835),
    ]
    drifted_cols = [
        (52, 192),
        (248, 298),
        (358, 408),
        (460, 495),  # midpoint right_lim=535 slices c03 [510..555] in half!
        (575, 610),  # empty whitespace!
        (670, 705),  # lands on c04's ink leaving c05 [790..835] orphaned!
    ]
    row_ys = [80 + r * 40 for r in range(8)]
    rows = [[f"Zona Norte {r}", "248", "126", "704", "328", "223"] for r in range(8)]
    raw_boxes: dict[tuple[int, int], list[float]] = {}
    gt_boxes: dict[tuple[int, int], list[float]] = {}
    for r, y0 in enumerate(row_ys):
        for c, (ix0, ix1) in enumerate(true_col_ink):
            if c == 0:
                # Two-word label with an internal 14px space (must stay merged as one healthy column)
                for gx in range(ix0, ix0 + 55, 11):
                    img[y0 : y0 + 14, gx : gx + 8] = 25
                for gx in range(ix0 + 70, ix1, 11):
                    img[y0 : y0 + 14, gx : gx + 8] = 25
            else:
                for gx in range(ix0, ix1 - 4, 15):
                    img[y0 : y0 + 14, gx : min(ix1, gx + 11)] = 25
            gt_boxes[(r, c)] = [ix0 * 1000.0 / W, y0 * 1000.0 / H, ix1 * 1000.0 / W, (y0 + 14) * 1000.0 / H]
            dx0, dx1 = drifted_cols[c]
            raw_boxes[(r, c)] = [dx0 * 1000.0 / W, (y0 - 4) * 1000.0 / H, dx1 * 1000.0 / W, (y0 + 18) * 1000.0 / H]

    boxes, _ = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)
    for r in range(8):
        for c in range(6):
            b = boxes[(r, c)]
            gt = gt_boxes[(r, c)]
            assert box_iou(b, gt) >= 0.70, f"Unruled drift failed at ({r},{c}): {b} vs {gt}"

    # (b) Single-cell unruled CC non-clipping: one wide digit in c01 straddles right_lim=(380+500)/2=440
    # while c02 starts at 500 -> box must expand past 440 to finish the digit without touching c02!
    img2 = np.full((300, 800, 3), 240, dtype=np.uint8)
    rows2 = [["Alpha", "120", "45"], ["Beta", "987654", "67"], ["Gamma", "340", "89"], ["Delta", "510", "12"]]
    raw2: dict[tuple[int, int], list[float]] = {}
    for r, y0 in enumerate([50, 110, 170, 230]):
        img2[y0 : y0 + 14, 40:140] = 25
        # Col 1 normal rows span x=240..304 (300..380 pm), row 1 has a solid digit crossing midpoint 440 pm (x=352) to x=364 (455 pm)
        img2[y0 : y0 + 14, 240:304] = 25
        if r == 1:
            img2[y0 : y0 + 14, 304:364] = 25
        # Col 2 sits cleanly at x=420..480 (525..600 pm)
        img2[y0 : y0 + 14, 420:480] = 25
        raw2[(r, 0)] = [50.0, (y0 - 4) * 1000 / 300, 175.0, (y0 + 18) * 1000 / 300]
        raw2[(r, 1)] = [300.0, (y0 - 4) * 1000 / 300, 380.0, (y0 + 18) * 1000 / 300]
        raw2[(r, 2)] = [500.0, (y0 - 4) * 1000 / 300, 600.0, (y0 + 18) * 1000 / 300]

    boxes2, _ = refine_table_cell_geometry(Image.fromarray(img2), rows2, raw2)
    assert boxes2[(1, 1)][2] >= 453.0, f"Wide unruled CC was clipped at midpoint: {boxes2[(1, 1)]}"
    assert boxes2[(1, 1)][2] < 500.0, f"Wide unruled CC invaded neighbor col: {boxes2[(1, 1)]}"


def test_refine_geometry_bounds_vertical_scale_drift_on_tight_multiline_table():
    from diga.models.suite import refine_table_cell_geometry

    # Tight-pitch 12-row x 5-col table (pitch=9 pm = 18 px at H=2000) where col 3 has dense 2-line
    # wrapped text at row 1 & row 7 and VLM row_boxes have a uniform -5 pm global span stretch.
    # Unbounded per-column b-drift used to slip col 3 & col 4 by +1 full row at row 0..5.
    H, W = 2000, 1000
    img = np.full((H, W, 3), 240, dtype=np.uint8)
    col_xs = [(80, 130), (180, 260), (310, 420), (500, 690), (740, 920)]
    true_ys = [600, 618, 652, 670, 688, 706, 724, 742, 776, 794, 812, 830]  # extra gap after 2-line rows 1 & 7
    rows = [
        ["20", "s/n", "1925", "467 583 508", "467 583 503"],
        ["24", "VII", "E.U.M.", "La cantidad correspondiente esta deslineada", ""],
        ["25", "VII", "Ags.", "134", "133"],
        ["32", "V", "Totales", "3 698 469", "3 698 694"],
        ["46", "II", "Col.", "22 709", "22 706"],
        ["62", "IV", "Jal.", "358", "353"],
        ["87", "IX", "Mich.", "", "3"],
        ["113", "X", "Zonas", "Distritos Estadistico-Agricolas y Entidades", "Zonas Estadistico-Agricolas y Entidades"],
        ["151", "XI", "Oax.", "193 444", "13 444"],
        ["187", "XII", "Pue.", "86 840", "86 480"],
        ["250", "XIII", "Ver.", "244", "344"],
        ["281", "XIV", "Yuc.", "5.55", "5.58"],
    ]
    raw_boxes: dict[tuple[int, int], list[float]] = {}
    gt_yc_pm: dict[tuple[int, int], float] = {}
    for r, y0 in enumerate(true_ys):
        # Uniform +1.0 pm/row cumulative VLM row_box stretch (~6 pm total at bottom)
        vlm_y0 = y0 + int(round(1.0 * r))
        for c, (cx0, cx1) in enumerate(col_xs):
            raw_boxes[(r, c)] = [cx0 * 1000.0 / W, (vlm_y0 - 2) * 1000.0 / H, cx1 * 1000.0 / W, (vlm_y0 + 14) * 1000.0 / H]
            if not rows[r][c]:
                continue
            if (r == 1 and c == 3) or (r == 7 and c in (3, 4)):
                # Heavy 2-line wrapped text block
                img[y0 : y0 + 12, cx0 + 4 : cx1 - 4] = 25
                img[y0 + 16 : y0 + 28, cx0 + 4 : cx1 - 24] = 25
            else:
                w_bar = 36 if c >= 3 else 40
                bx0 = cx0 + 10
                img[y0 : y0 + 12, bx0 : min(cx1 - 4, bx0 + w_bar)] = 25
            gt_yc_pm[(r, c)] = (y0 + 6.0) * 1000.0 / H

    boxes, _ = refine_table_cell_geometry(Image.fromarray(img), rows, raw_boxes)
    for r in (0, 2, 3, 4, 5, 8, 9, 10, 11):
        for c in (3, 4):
            if (r, c) in gt_yc_pm:
                b = boxes[(r, c)]
                pred_yc = 0.5 * (b[1] + b[3])
                assert abs(pred_yc - gt_yc_pm[(r, c)]) <= 3.0, (
                    f"Row phase slip at ({r},{c}): pred_yc={pred_yc:.1f} vs gt={gt_yc_pm[(r, c)]:.1f} (box={b})"
                )


def test_crop_cell_from_poly_deskews_tilted_rows_and_falls_back_when_straight(monkeypatch):
    import math
    import cv2
    from diga.models.cell_ocr import CellPrediction
    from diga.models.suite import (
        DigaSuite,
        _build_curved_poly,
        _crop_cell_from_image,
        _crop_cell_from_poly,
    )

    # Synthetic 4-degree tilted 3-row image (1000x800).
    # Row 0 (top, red), Row 1 (middle target, black), Row 2 (bottom, blue)
    # Row pitch = 20 px (25 pm), bar height = 8 px (10 pm), cell width = 180 px (180 pm)
    # Vertical tilt across 180 px at -4 deg is 12.6 px (15.75 pm), so an AABB over the
    # middle bar swallows red & blue corners from neighbor rows, while _crop_cell_from_poly
    # warps the middle bar horizontal with zero neighbor-row ink bleed.
    H, W = 800, 1000
    arr = np.full((H, W, 3), 245, dtype=np.uint8)
    slope_px = -math.tan(math.radians(4.0))  # dy_px / dx_px
    x0_px, x1_px = 310, 490
    xm_px = 0.5 * (x0_px + x1_px)
    row_specs = [
        (380.0, (190, 20, 20)),  # top neighbor row (red)
        (400.0, (20, 20, 20)),   # middle target row (black)
        (420.0, (20, 20, 190)),  # bottom neighbor row (blue)
    ]

    def _tilted_quad_px(y_center: float, half_h: float, xa: float = x0_px, xb: float = x1_px) -> np.ndarray:
        # Orthogonal rotated rectangle along slope_px
        u = np.array([1.0, slope_px], dtype=np.float64)
        u /= np.linalg.norm(u)
        v = np.array([-u[1], u[0]], dtype=np.float64)
        p_l = np.array([xa, y_center + slope_px * (xa - xm_px)], dtype=np.float64)
        p_r = np.array([xb, y_center + slope_px * (xb - xm_px)], dtype=np.float64)
        return np.array(
            [p_l - half_h * v, p_r - half_h * v, p_r + half_h * v, p_l + half_h * v],
            dtype=np.float64,
        )

    for yc, color in row_specs:
        q = _tilted_quad_px(yc, 4.0)
        cv2.fillPoly(arr, [np.round(q).astype(np.int32)], color)

    # Also draw a bright-green neighboring-column ink block just outside x_bounds_pm on the right
    arr[360:440, 496:512] = (20, 180, 20)

    img = Image.fromarray(arr)
    mid_q_px = _tilted_quad_px(400.0, 4.0)
    poly_pm = [[round(float(p[0]) * 1000.0 / W, 1), round(float(p[1]) * 1000.0 / H, 1)] for p in mid_q_px]
    aabb_pm = [
        min(p[0] for p in poly_pm),
        min(p[1] for p in poly_pm),
        max(p[0] for p in poly_pm),
        max(p[1] for p in poly_pm),
    ]

    # 1. Confirm AABB crop DOES suffer neighbor-row red & blue ink bleed
    aabb_crop = np.asarray(_crop_cell_from_image(img, aabb_pm, x_bounds_pm=(305.0, 493.0)))
    aabb_red = int(((aabb_crop[:, :, 0] > 140) & (aabb_crop[:, :, 1] < 80) & (aabb_crop[:, :, 2] < 80)).sum())
    aabb_blue = int(((aabb_crop[:, :, 2] > 140) & (aabb_crop[:, :, 0] < 80) & (aabb_crop[:, :, 1] < 80)).sum())
    assert aabb_red > 100 and aabb_blue > 100, f"Expected AABB neighbor bleed, got red={aabb_red}, blue={aabb_blue}"

    # 2. Polygon-rectified crop excludes top/bottom rows AND neighbor column, and warps middle bar flat!
    poly_crop_img = _crop_cell_from_poly(img, aabb_pm, poly_pm, x_bounds_pm=(305.0, 493.0))
    assert poly_crop_img.mode == "RGB"
    poly_crop = np.asarray(poly_crop_img)
    poly_red = int(((poly_crop[:, :, 0] > 140) & (poly_crop[:, :, 1] < 80) & (poly_crop[:, :, 2] < 80)).sum())
    poly_blue = int(((poly_crop[:, :, 2] > 140) & (poly_crop[:, :, 0] < 80) & (poly_crop[:, :, 1] < 80)).sum())
    poly_green = int(((poly_crop[:, :, 1] > 140) & (poly_crop[:, :, 0] < 80) & (poly_crop[:, :, 2] < 80)).sum())
    assert poly_red == 0, f"Top-row red ink leaked into rectified crop: {poly_red} px"
    assert poly_blue == 0, f"Bottom-row blue ink leaked into rectified crop: {poly_blue} px"
    assert poly_green == 0, f"Right-column green ink crossed x_bounds_pm: {poly_green} px"

    # Middle black bar must be horizontal across left vs right halves (tilt < 0.8 px vs 12.6 px original!)
    black_mask = (poly_crop[:, :, 0] < 80) & (poly_crop[:, :, 1] < 80) & (poly_crop[:, :, 2] < 80)
    ys_b, xs_b = np.where(black_mask)
    assert len(xs_b) >= 1200, f"Middle bar ink clipped: {len(xs_b)} px"
    mid_x = poly_crop.shape[1] // 2
    left_yc = float(ys_b[xs_b < mid_x].mean())
    right_yc = float(ys_b[xs_b >= mid_x].mean())
    assert abs(left_yc - right_yc) <= 0.8, f"Rectified middle bar still tilted: left_yc={left_yc:.2f}, right_yc={right_yc:.2f}"

    # 3. 8-point curved ribbon polygon also rectifies cleanly without neighbor bleed
    slope_pm = slope_px * (W / H)
    v_slope_pm = -slope_pm * ((H / W) ** 2)
    y_curved = lambda x_pm: 500.0 + slope_pm * (x_pm - 400.0) - 0.35 * (1.0 - ((x_pm - 400.0) / 90.0) ** 2)
    rib_aabb, rib_poly = _build_curved_poly(310.0, 490.0, y_curved, -5.0, 5.0, v_slope=v_slope_pm)
    assert len(rib_poly) == 8
    rib_crop = np.asarray(_crop_cell_from_poly(img, rib_aabb, rib_poly, x_bounds_pm=(305.0, 493.0)))
    assert int(((rib_crop[:, :, 0] > 140) & (rib_crop[:, :, 1] < 80) & (rib_crop[:, :, 2] < 80)).sum()) == 0
    assert int(((rib_crop[:, :, 2] > 140) & (rib_crop[:, :, 0] < 80) & (rib_crop[:, :, 1] < 80)).sum()) == 0

    # 4. Straight polygons (< 1.5 pm vertical rise) and None/short polys delegate directly to fast AABB
    #    without invoking cv2.warpPerspective at all!
    def _forbid_warp(*args, **kwargs):
        raise AssertionError("cv2.warpPerspective must not run on straight or missing polygons")

    monkeypatch.setattr(cv2, "warpPerspective", _forbid_warp)
    straight_box = [310.0, 490.0, 490.0, 510.0]
    straight_poly = [[310.0, 490.5], [490.0, 490.0], [490.0, 510.0], [310.0, 510.5]]  # 0.5 pm < 1.5 pm
    expected_aabb = np.asarray(_crop_cell_from_image(img, straight_box, x_bounds_pm=(305.0, 493.0)))
    for p_in in (None, [[310.0, 490.0], [490.0, 490.0]], straight_poly):
        got = np.asarray(_crop_cell_from_poly(img, straight_box, p_in, x_bounds_pm=(305.0, 493.0)))
        assert np.array_equal(got, expected_aabb)

    # 5. End-to-end wiring check: DigaSuite Stage 3 (DigaCellNet) and Stage 4 (arbitrate_cell)
    #    both deliver rectified, bleed-free crops on a 4-deg tilted table.
    monkeypatch.undo()
    seen_stage3: list[np.ndarray] = []
    seen_stage4: list[np.ndarray] = []

    suite = DigaSuite.__new__(DigaSuite)
    suite.enable_restore = False
    suite.enable_cell = True
    suite.enable_arbitration = True
    suite.enable_box_refine = True
    suite.max_arbitrate_cells = 4
    suite._restore_ckpt = None
    suite._device = "cpu"
    suite.torch_lock = None
    suite.restorer = None

    class _StubTiltedVLM:
        server_client = None

        def read_table(self, im, hint=None):
            return {
                "columns": ["label", "c01"],
                "col_boxes": [(60, 220), (310, 490)],
                "row_boxes": [(470, 486), (495, 511), (520, 536)],
                "rows": [["Row0", "1 111 111"], ["Row1", "1 391 078"], ["Row2", "2 222 222"]],
                "roles": [None, None, None],
                "head_texts": ["Label", "Val"],
                "notes": "",
                "cell_boxes": {
                    (0, 0): [60.0, 470.0, 220.0, 486.0],
                    (0, 1): [310.0, 470.0, 490.0, 486.0],
                    (1, 0): [60.0, 495.0, 220.0, 511.0],
                    (1, 1): [310.0, 495.0, 490.0, 511.0],
                    (2, 0): [60.0, 520.0, 220.0, 536.0],
                    (2, 1): [310.0, 520.0, 490.0, 536.0],
                },
            }

        def arbitrate_cell(self, crop, candidates=None):
            seen_stage4.append(np.asarray(crop))
            return "1 391 078"

        def generate(self, im, prompt, **kw):
            return "NONE"

    class _StubTiltedCellOCR:
        def predict_batch(self, crops, batch_size=128):
            seen_stage3.extend(np.asarray(c) for c in crops)
            return [
                CellPrediction("1 111 111", 0.95, 0.95, [0.95], [], "fig", 0.01),
                CellPrediction("1 391 073", 0.88, 0.88, [0.88], [], "fig", 0.01),  # triggers Stage 4 zoom on Row 1!
                CellPrediction("2 222 222", 0.95, 0.95, [0.95], [], "fig", 0.01),
            ]

    # Add tilted col 0 bars so refine_table_cell_geometry sees a complete 2-col tilted table
    arr2 = arr.copy()
    for yc, _ in row_specs:
        q0 = _tilted_quad_px(yc, 4.0, xa=60.0, xb=220.0)
        cv2.fillPoly(arr2, [np.round(q0).astype(np.int32)], (25, 25, 25))
    suite.vlm = _StubTiltedVLM()
    suite.cell_ocr = _StubTiltedCellOCR()

    res = suite.extract_table(Image.fromarray(arr2))
    assert len(seen_stage3) == 3
    assert len(seen_stage4) == 1
    # Middle row (index 1 in Stage 3, and the zoomed cell in Stage 4) must contain ZERO top-red or bottom-blue bleed!
    for label, crop_arr in (("stage3_mid", seen_stage3[1]), ("stage4_zoom", seen_stage4[0])):
        r_leak = int(((crop_arr[:, :, 0] > 140) & (crop_arr[:, :, 1] < 80) & (crop_arr[:, :, 2] < 80)).sum())
        b_leak = int(((crop_arr[:, :, 2] > 140) & (crop_arr[:, :, 0] < 80) & (crop_arr[:, :, 1] < 80)).sum())
        assert r_leak == 0 and b_leak == 0, f"{label} leaked neighbor rows: red={r_leak}, blue={b_leak}"
    assert res.rows[1][1] == "1 391 078"
