"""Offline unit tests for diga.models.format and diga.models.degrade (no torch required)."""
from __future__ import annotations

import numpy as np
from PIL import Image
import pytest

from diga.models.degrade import (
    degrade_cell,
    degrade_page,
    map_box_permille,
    map_poly_permille,
)
from diga.models.format import (
    gft_to_diga_reading,
    parse_table,
    parse_text,
    serialize_table,
    serialize_text,
)


def _synthetic_page(w: int = 320, h: int = 240) -> Image.Image:
    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    for y in range(40, h - 20, 24):
        arr[y : y + 2, 20 : w - 20] = 35
        arr[y + 6 : y + 14, 30:110] = 25
        arr[y + 6 : y + 14, 150:195] = 25
        arr[y + 6 : y + 14, 220:270] = 25
    return Image.fromarray(arr)


def test_parse_table_ungrounded_and_partially_grounded_cols():
    # All columns ungrounded (no [x0-x1] brackets)
    raw_all = "\n".join(
        [
            "COLS: Country | 1934 | 1935",
            "HEAD: PAYS | 1934 | 1935",
            "R 100-120 | France | 1 204 | 1 310",
            "R 125-145 | Espagne | 450 | -",
        ]
    )
    p = parse_table(raw_all)
    assert p["columns"] == ["Country", "1934", "1935"]
    assert p["col_boxes"] == [None, None, None]
    assert p["head_texts"] == ["PAYS", "1934", "1935"]
    assert p["rows"] == [["France", "1 204", "1 310"], ["Espagne", "450", "-"]]
    assert p["cell_boxes"] == {}

    # Partially grounded COLS + year range > 1050 + empty brackets + invalid inverted box
    raw_mixed = "\n".join(
        [
            "COLS: label[40-260] | Année [1847-1856] | c02[] | c03[500-400] | c04[520-660]",
            "R 100-120 | France | 10 | 20 | 30 | 40",
        ]
    )
    pm = parse_table(raw_mixed)
    assert pm["columns"] == ["label", "Année [1847-1856]", "c02", "c03", "c04"]
    assert pm["col_boxes"] == [(40, 260), None, None, None, (520, 660)]
    assert pm["rows"] == [["France", "10", "20", "30", "40"]]
    assert set(pm["cell_boxes"].keys()) == {(0, 0), (0, 4)}
    assert pm["cell_boxes"][(0, 0)] == [40, 100, 260, 120]
    assert pm["cell_boxes"][(0, 4)] == [520, 100, 660, 120]


def test_parse_table_escaped_pipes_and_backslashes_roundtrip():
    cols = ["Region | Area", "1934", "Notes \\ ref"]
    rows = [
        ["Indes | brit. 1)", "2) 1 204", "a \\| b"],
        ["Côte d'Ivoire\\", "»", "line1\nline2"],
        ["Total", "1 204", "-"],
    ]
    cboxes = [(40.0, 290.0), (300.0, 420.0), (430.0, 620.0)]
    rboxes = [(100.0, 120.0), (130.0, 150.0), (160.0, 180.0)]
    roles = ["data", "data", "total"]
    head = ["PAYS | ZONE", "1934", "OBS"]

    gft = serialize_table(
        cols,
        rows,
        col_boxes=cboxes,
        row_boxes=rboxes,
        roles=roles,
        head_texts=head,
        notes="1) Sans les États princiers.\n2) Estimation | prov.",
    )
    parsed = parse_table(gft)
    assert parsed["columns"] == cols
    assert parsed["col_boxes"] == [(40, 290), (300, 420), (430, 620)]
    assert parsed["head_texts"] == head
    assert parsed["rows"] == rows
    assert parsed["roles"] == [None, None, "total"]
    assert parsed["notes"] == "1) Sans les États princiers.\n2) Estimation | prov."
    assert parsed["cell_boxes"][(0, 0)] == [40, 100, 290, 120]
    assert parsed["cell_boxes"][(1, 2)] == [430, 130, 620, 150]

    # Direct unescaped/escaped pipe check without roundtrip helper
    raw = (
        "COLS: A \\| B | C\n"
        "R 100-120 | left \\| right | 42\n"
        "R 130-150 | trail\\\\ | 99\n"
    )
    p2 = parse_table(raw)
    assert p2["columns"] == ["A | B", "C"]
    assert p2["rows"] == [["left | right", "42"], ["trail\\", "99"]]


def test_parse_table_ragged_rows_section_protection_and_compact_prefixes():
    # Majority short {section} rows must NEVER shrink declared data columns
    raw_sections = "\n".join(
        [
            "COLS: label[40-240] | c01[260-380] | c02[400-520]",
            "R 100-115 {section} | EUROPE.",
            "R 120-135 {section} | OUEST.",
            "R140-155 | France | 10 | 20",
            "R 160-175 {section} | SUD.",
            "R 180-195 | Espagne | 30",
            "R 200-215 | Italie | 40 | 50 | ",
            "R 220-235 | Belgique | 60 | 70 | 1)",
            "R{total} | Total | 140 | 140",
        ]
    )
    p = parse_table(raw_sections)
    assert p["columns"] == ["label", "c01", "c02"]
    assert len(p["rows"]) == 8
    assert all(len(r) == 3 for r in p["rows"])
    assert p["rows"][0] == ["EUROPE.", "", ""]
    assert p["rows"][2] == ["France", "10", "20"]
    assert p["rows"][4] == ["Espagne", "30", ""]
    assert p["rows"][5] == ["Italie", "40", "50"]
    assert p["rows"][6] == ["Belgique", "60", "70 1)"]
    assert p["rows"][7] == ["Total", "140", "140"]
    assert p["roles"][0] == "section"
    assert p["roles"][7] == "total"
    assert p["row_boxes"][2] == (140, 155)
    # Padded blank cells must not receive boxes
    assert (0, 0) in p["cell_boxes"]
    assert (0, 1) not in p["cell_boxes"]
    assert (4, 2) not in p["cell_boxes"]
    assert (6, 2) in p["cell_boxes"]

    # Empty / fenced / duplicate COLS inputs must never throw
    assert parse_table("")["rows"] == []
    assert parse_table("```gft\nCOLS:\n```")["rows"] == []
    dup_cols = (
        "COLS: label[10-100] | c01[110-200]\n"
        "COLS: label[10-100] | c01[110-200]\n"
        "R 100-120 | France | 12\n"
    )
    pd = parse_table(dup_cols)
    assert pd["columns"] == ["label", "c01"]
    assert pd["rows"] == [["France", "12"]]


def test_gft_to_diga_reading_dedups_column_ids_and_aligns_boxes_and_polys():
    raw = "\n".join(
        [
            "COLS: label[10-150] | c01[160-260] | c01[270-370] | c01_2[380-480] | c01[490-590] | Total.[600-700] | TOTAL![710-810]",
            "R 100-120 | France | 10 | 20 | 30 | 40 | 50 | 60",
            "R 130-150 | Espagne | 11 | | 31 | 41 | 51 | 61",
        ]
    )
    parsed = parse_table(raw)
    # Attach distinct cell polygons for every non-empty cell in row 0
    parsed["cell_polys"] = {
        (0, c): [
            [float(parsed["cell_boxes"][(0, c)][0]), 100.0],
            [float(parsed["cell_boxes"][(0, c)][2]), 98.0],
            [float(parsed["cell_boxes"][(0, c)][2]), 118.0],
            [float(parsed["cell_boxes"][(0, c)][0]), 120.0],
        ]
        for c in range(len(parsed["columns"]))
    }
    # Also attach a polygon on an empty cell (1, 2) which must be ignored
    parsed["cell_polys"][(1, 2)] = [[270.0, 130.0], [370.0, 130.0], [370.0, 150.0], [270.0, 150.0]]

    rd = gft_to_diga_reading(parsed, {"reader": "diga-vlm"}, region_box=[100.0, 200.0, 900.0, 700.0])
    col_ids = [c["id"] for c in rd["columns"]]
    assert col_ids == ["label", "c01", "c01_2", "c01_2_2", "c01_3", "total", "total_2"]
    assert len(set(col_ids)) == len(col_ids)

    r0 = rd["rows"][0]
    r1 = rd["rows"][1]
    assert list(r0["cells"].keys()) == col_ids
    assert [r0["cells"][cid] for cid in col_ids] == ["France", "10", "20", "30", "40", "50", "60"]
    # 1-to-1 alignment between columns[i]["id"], cell_boxes, cell_polys, boxes, and polys
    assert list(r0["cell_boxes"].keys()) == col_ids
    assert list(r0["cell_polys"].keys()) == col_ids
    assert list(rd["boxes"]["r001"].keys()) == col_ids
    assert list(rd["polys"]["r001"].keys()) == col_ids

    # Verify each deduplicated column retained its OWN horizontal coordinate (strictly increasing x0)
    x0s = [r0["cell_boxes"][cid][0] for cid in col_ids]
    assert x0s == sorted(x0s) and len(set(x0s)) == len(col_ids)
    poly_x0s = [r0["cell_polys"][cid][0][0] for cid in col_ids]
    assert poly_x0s == x0s

    # Empty cell in row 1 col 2 ("c01_2") must not appear in cell_boxes or cell_polys
    assert r1["cells"]["c01_2"] == ""
    assert "c01_2" not in r1["cell_boxes"]
    assert "c01_2" not in r1.get("cell_polys", {})


def test_parse_text_roundtrip_and_invalid_ybox():
    lines = ["Row one | with pipe", "Row two \\ backslash"]
    yboxes = [(90.0, 105.0), (110.0, 125.0)]
    s = serialize_text(lines, yboxes)
    p = parse_text(s)
    assert p["lines"] == lines
    assert p["line_boxes"] == [(90, 105), (110, 125)]

    # Degenerate >1000 ybox clamps to (1000, 1000) and becomes None
    p_bad = parse_text("L 1200-1300 | Out of range")
    assert p_bad["lines"] == ["Out of range"]
    assert p_bad["line_boxes"] == [None]


@pytest.mark.parametrize("severity", ["clean", "mild", "moderate", "phone_photo", "extreme"])
def test_degrade_cell_determinism_shapes_and_bounds(severity: str):
    base = np.full((36, 120, 3), 242, dtype=np.uint8)
    base[10:26, 35:85] = 25
    crop = Image.fromarray(base)

    out1 = degrade_cell(crop, severity=severity, seed=42)
    out2 = degrade_cell(crop, severity=severity, seed=42)
    assert isinstance(out1, Image.Image)
    assert out1.mode == "RGB"
    assert out1.size == (120, 36)
    arr1 = np.array(out1)
    arr2 = np.array(out2)
    assert arr1.shape == (36, 120, 3)
    assert arr1.dtype == np.uint8
    assert np.array_equal(arr1, arr2)
    if severity == "clean":
        assert np.array_equal(arr1, base)

    # Works cleanly on grayscale, RGBA, and tiny edge-case crops
    for tiny in (
        np.full((3, 3), 200, dtype=np.uint8),
        np.full((6, 6, 4), 220, dtype=np.uint8),
    ):
        res = degrade_cell(tiny, severity=severity, seed=7)
        assert res.mode == "RGB"
        assert res.size == (tiny.shape[1], tiny.shape[0])


def test_degrade_cell_injects_realistic_edge_rule_slivers_on_nonzero_subset():
    # Uniform bright paper crop makes border rule slivers directly observable
    paper = Image.fromarray(np.full((40, 120, 3), 245, dtype=np.uint8))

    for severity in ("mild", "moderate", "phone_photo"):
        v_hits = 0
        h_hits = 0
        n_trials = 80
        for seed in range(n_trials):
            arr = np.array(degrade_cell(paper, severity=severity, seed=seed)).mean(axis=2)
            # Compare outer 5 px left/right border columns against neighboring interior column
            left_drop = float(arr[:, 10].mean() - arr[:, :5].mean(axis=0).min())
            right_drop = float(arr[:, -11].mean() - arr[:, -5:].mean(axis=0).min())
            if max(left_drop, right_drop) >= 18.0:
                v_hits += 1
            # Compare outer 3 px top/bottom border rows against neighboring interior row
            top_drop = float(arr[8, :].mean() - arr[:3, :].mean(axis=1).min())
            bot_drop = float(arr[-9, :].mean() - arr[-3:, :].mean(axis=1).min())
            if max(top_drop, bot_drop) >= 15.0:
                h_hits += 1

        # Present with realistic non-trivial probability, never corrupting 100% of crops
        assert 1 <= v_hits < n_trials, f"{severity}: unexpected vertical sliver count {v_hits}/{n_trials}"
        assert 1 <= h_hits < n_trials, f"{severity}: unexpected horizontal sliver count {h_hits}/{n_trials}"


@pytest.mark.parametrize("severity", ["clean", "mild", "moderate", "phone_photo", "extreme"])
@pytest.mark.parametrize("allow_geometry", [False, True])
def test_degrade_page_determinism_and_box_poly_bounds(severity: str, allow_geometry: bool):
    page = _synthetic_page(320, 240)
    donor = _synthetic_page(320, 240)

    d1, m1 = degrade_page(page, severity=severity, seed=123, bleed_img=donor, allow_geometry=allow_geometry)
    d2, m2 = degrade_page(page, severity=severity, seed=123, bleed_img=donor, allow_geometry=allow_geometry)
    assert isinstance(d1, Image.Image)
    assert d1.mode == "RGB"
    assert d1.size == page.size
    assert np.array_equal(np.array(d1), np.array(d2))
    assert m1.ops == m2.ops
    assert m1.severity == severity
    assert m1.seed == 123

    if severity == "clean":
        assert np.array_equal(np.array(d1), np.array(page))
        assert m1.ops == []
        assert m1.homography is None
    elif not allow_geometry:
        assert m1.homography is None
        assert m1.rotation_deg == 0.0

    mapped_box = map_box_permille([100.0, 200.0, 400.0, 260.0], m1.homography, page.width, page.height)
    assert len(mapped_box) == 4
    assert 0.0 <= mapped_box[0] < mapped_box[2] <= 1000.0
    assert 0.0 <= mapped_box[1] < mapped_box[3] <= 1000.0

    poly = [[100.0, 200.0], [400.0, 200.0], [400.0, 260.0], [100.0, 260.0]]
    mapped_poly = map_poly_permille(poly, m1.homography, page.width, page.height)
    assert len(mapped_poly) == 4
    for x, y in mapped_poly:
        assert 0.0 <= x <= 1000.0
        assert 0.0 <= y <= 1000.0
