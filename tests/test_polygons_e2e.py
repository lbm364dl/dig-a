"""End-to-end tests for polygon preservation and rendering across pin, cli, words, and lines."""
from __future__ import annotations

import types
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from diga import cli, lib, lines, pin, viewer, words
from diga.element import Element


def _make_library(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "library"
    (home / "sources" / "book").mkdir(parents=True)
    lib.write_json(home / "sources" / "book" / "source.json",
                   {"slug": "book", "title": "Book", "pdf_pages": 5, "text_layer": False, "sha256": "0" * 64})
    monkeypatch.setenv("DIGA_HOME", str(home))
    return home


def _tilted_word_poly(x0: float, x1: float, y_top_0: float, h: float, slope: float) -> list[list[float]]:
    yt0 = round(y_top_0 + slope * x0, 1)
    yt1 = round(y_top_0 + slope * x1, 1)
    yb1 = round(yt1 + h, 1)
    yb0 = round(yt0 + h, 1)
    return [[round(x0, 1), yt0], [round(x1, 1), yt1], [round(x1, 1), yb1], [round(x0, 1), yb0]]


def _aabb(poly: list[list[float]]) -> list[float]:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]


# ---- 1. PNG overlay drawing (pin.draw_box_or_poly + cli._draw_overlays + cli._frame) ------------------------------------------

def test_draw_box_or_poly_draws_diagonal_polygon_and_falls_back_to_rectangle():
    im = Image.new("RGB", (400, 400), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    poly = [[100.0, 200.0], [500.0, 300.0], [480.0, 380.0], [80.0, 280.0]]
    aabb = _aabb(poly)
    colour = (0, 150, 60)

    drew_poly = pin.draw_box_or_poly(dr, None, im.size, aabb, outline=colour, width=2, poly=poly)
    assert drew_poly is True

    arr = np.array(im)
    # Top diagonal midpoint: permille (300, 250) -> px (120, 100)
    assert tuple(arr[100, 120]) == colour
    # Bottom diagonal midpoint: permille (280, 330) -> px (112, 132)
    assert tuple(arr[132, 112]) == colour
    # AABB top-right corner (500, 200) -> px (200, 80) and top midpoint (300, 200) -> px (120, 80) must remain white
    assert tuple(arr[80, 200]) == (255, 255, 255)
    assert tuple(arr[80, 120]) == (255, 255, 255)

    # Fallback to axis-aligned rectangle when poly is absent or malformed (< 3 points)
    im2 = Image.new("RGB", (400, 400), (255, 255, 255))
    dr2 = ImageDraw.Draw(im2)
    bad: list = []
    assert pin.draw_box_or_poly(dr2, None, im2.size, [100.0, 100.0, 300.0, 200.0], outline=colour, width=2, poly=None, bad_boxes=bad) is False
    assert bad == []
    arr2 = np.array(im2)
    # Top edge midpoint (200, 100) -> px (80, 40) and top-right corner (300, 100) -> px (120, 40)
    assert tuple(arr2[40, 80]) == colour
    assert tuple(arr2[40, 120]) == colour

    # Degenerate poly falls back cleanly and inverted box corners are sorted and counted in bad_boxes
    assert pin.draw_box_or_poly(dr2, None, im2.size, [350.0, 300.0, 250.0, 250.0], outline=(200, 0, 0), width=2,
                                poly=[[10, 10], [20, 20]], bad_boxes=bad) is False
    assert len(bad) == 1


def test_view_cells_overlay_and_frame_draw_real_polygons_on_png(tmp_path, monkeypatch):
    _make_library(tmp_path, monkeypatch)
    ref = lib.Ref.parse("book/p1/t1")
    el = Element(ref)
    el.add_reading(
        "table",
        [{"id": "c01", "name": "Val"}],
        [{"id": "r001", "cells": {"c01": "10"}},
         {"id": "r002", "cells": {"c01": "20"}},
         {"id": "r003", "cells": {"c01": "30"}}],
        {"tool": "typed"},
        "test",
        header=[{"cols": ["c01"], "levels": [1, 1], "text": "Val"}],
    )
    st = el.state()

    cell_poly = [[100.0, 200.0], [500.0, 300.0], [480.0, 360.0], [80.0, 260.0]]
    head_poly = [[100.0, 40.0], [500.0, 100.0], [490.0, 150.0], [90.0, 90.0]]
    hand_poly = [[560.0, 500.0], [920.0, 620.0], [900.0, 700.0], [540.0, 580.0]]
    rect_box = [100.0, 760.0, 400.0, 840.0]

    side = {
        "version": st["version"], "fp": pin.fingerprint(st), "base": st["base"], "at": lib.now(), "code": pin.PIN_CODE,
        "engines": ["rapid"], "skew": 0.0, "pitch": 10.0, "colx": [], "rows_placed": 2, "rows": 3, "kind": "table",
        "cells": [
            {"row": "r001", "col": "c01", "box": _aabb(cell_poly), "poly": cell_poly, "how": "token", "status": "traced", "token": "10", "conf": 0.99},
            {"row": "r002", "col": "c01", "box": rect_box, "how": "token", "status": "traced", "token": "20", "conf": 0.99},
        ],
        "header": [{"cols": ["c01"], "levels": [1, 1], "text": "Val", "box": _aabb(head_poly), "poly": head_poly, "how": "token", "status": "header"}],
        "unclaimed": {"lines": [], "region": None},
    }
    side["counts"] = pin.counts(side)
    words._write_compact(pin.sidecar_path(el), side)
    pin.set_agent_box(el, "r003", "c01", _aabb(hand_poly), "test", poly=hand_poly)

    base_png = tmp_path / "page.png"
    Image.new("RGB", (500, 500), (255, 255, 255)).save(base_png)
    out_png = cli._draw_overlays(base_png, None, ref, types.SimpleNamespace(layout=False, cells=True))
    arr = np.array(Image.open(out_png).convert("RGB"))

    # Traced cell r001/c01 (green): diagonal top midpoint (300, 250) -> px (150, 125) drawn; AABB top-right (500, 200) -> px (250, 100) white
    assert tuple(arr[125, 150]) == (0, 150, 60)
    assert tuple(arr[100, 250]) == (255, 255, 255)

    # Traced cell r002/c01 without poly: axis-aligned rectangle top midpoint (250, 760) -> px (125, 380) drawn
    assert tuple(arr[380, 125]) == (0, 150, 60)

    # Header cell with poly (purple): diagonal top midpoint (300, 70) -> px (150, 35) drawn; AABB top-right (500, 40) -> px (250, 20) white
    assert tuple(arr[35, 150]) == (150, 0, 210)
    assert tuple(arr[20, 250]) == (255, 255, 255)

    # Hand box r003/c01 with poly (cyan): diagonal top midpoint (740, 560) -> px (370, 280) drawn; AABB top-right (920, 500) -> px (460, 250) white
    assert tuple(arr[280, 370]) == (0, 170, 200)
    assert tuple(arr[250, 460]) == (255, 255, 255)

    # Single-cell frame (_frame) also draws true polygon when given poly
    framed_png = cli._frame(base_png, [0.0, 0.0, 1000.0, 1000.0], _aabb(cell_poly), (255, 0, 160), poly=cell_poly)
    farr = np.array(Image.open(framed_png).convert("RGB"))
    assert tuple(farr[125, 150]) == (255, 0, 160)
    assert tuple(farr[100, 250]) == (255, 255, 255)


# ---- 2. RapidOCR & PaddleOCR quad polygon preservation (words.py) -------------------------------------------------------------

def test_words_rapidocr_v4_preserves_tilted_quad_poly_and_exact_aabb(tmp_path, monkeypatch):
    _make_library(tmp_path, monkeypatch)

    # Mock RapidOCR v4 engine returning one tilted multi-word line (with char quads) and one straight word
    slope = 0.05
    tilted_line_box = [[100.0, 205.0], [320.0, 216.0], [320.0, 236.0], [100.0, 225.0]]
    text = "HELLO WORLD"
    cb = []
    for i, ch in enumerate(text):
        x0 = 100.0 + i * 20.0
        x1 = x0 + 18.0
        cb.append(_tilted_word_poly(x0, x1, 200.0, 20.0, slope))
    straight_box = [[100.0, 400.0], [200.0, 400.0], [200.0, 420.0], [100.0, 420.0]]
    straight_cb = [[[100.0 + i * 25.0, 400.0], [122.0 + i * 25.0, 400.0], [122.0 + i * 25.0, 420.0], [100.0 + i * 25.0, 420.0]] for i in range(4)]

    class FakeRapidV4:
        def __call__(self, img, return_word_box=True):
            return [
                [tilted_line_box, text, 0.96, cb, list(text)],
                [straight_box, "FLAT", 0.98, straight_cb, list("FLAT")],
                [[[500.0, 300.0], [700.0, 314.0], [700.0, 334.0], [500.0, 320.0]], "FALLBACK WORD", 0.91, [straight_box], ["x", "y"]],
            ], None

    monkeypatch.setattr(words, "_borrow_rapid", lambda models: FakeRapidV4())
    monkeypatch.setattr(words, "_return_rapid", lambda models, eng: None)

    img = np.full((1000, 1000), 255, dtype=np.uint8)
    toks, slopes = words._rapid_tokens(img, models="v4")
    by_txt = {t[0]: t for t in toks}

    # Tilted words have 7th element 4-corner permille poly AND exact AABB in t[1:5]
    for w in ("HELLO", "WORLD", "FALLBACK WORD"):
        row = by_txt[w]
        assert len(row) == 7
        poly = row[6]
        assert len(poly) == 4
        # Top edge slopes down left-to-right
        assert poly[1][1] - poly[0][1] > 4.0
        assert poly[2][1] - poly[3][1] > 4.0
        # AABB matches raw corner extrema
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        assert abs(row[1] - min(xs)) <= 1.0 and abs(row[3] - max(xs)) <= 1.0
        assert abs(row[2] - min(ys)) <= 1.0 and abs(row[4] - max(ys)) <= 1.0

    # Straight word stays compact 6-element list (no poly overhead)
    assert len(by_txt["FLAT"]) == 6

    # Save and reload via words.tokens(); multi-word fallback token splits poly proportionally
    monkeypatch.setattr(words, "fit_record", lambda slug, page, record, g=None: None)
    words.save_engine("book", 1, "rapid", {"tokens": toks, "sec": 0.1, "skew": slopes[0]}, 200)
    loaded = {t["text"]: t for t in words.tokens("book", 1)}
    assert "poly" in loaded["HELLO"] and len(loaded["HELLO"]["poly"]) == 4
    assert "poly" in loaded["WORLD"] and len(loaded["WORLD"]["poly"]) == 4
    assert "poly" not in loaded["FLAT"]
    assert "poly" in loaded["FALLBACK"] and "poly" in loaded["WORD"]
    # Split halves stay ordered left-to-right and tilted downward
    assert loaded["FALLBACK"]["poly"][1][0] < loaded["WORD"]["poly"][0][0]
    assert loaded["FALLBACK"]["poly"][1][1] > loaded["FALLBACK"]["poly"][0][1]


def test_words_rapid3_and_paddle_and_fit_preserve_poly(tmp_path, monkeypatch):
    _make_library(tmp_path, monkeypatch)

    # RapidOCR v3 numpy quad output + word_results fallback path
    q1 = np.array([[100.0, 100.0], [260.0, 112.0], [260.0, 130.0], [100.0, 118.0]], dtype=np.float32)
    q2 = np.array([[300.0, 200.0], [500.0, 215.0], [500.0, 235.0], [300.0, 220.0]], dtype=np.float32)

    class FakeRapidV3:
        def __call__(self, img, return_word_box=True):
            return types.SimpleNamespace(
                boxes=[q1, q2],
                txts=["ALPHA", "BETA"],
                scores=[0.95, 0.92],
                word_results=[[("ALPHA", 0.95, q1)], ()],
            )

    toks3, _ = words._rapid3_tokens(FakeRapidV3(), np.full((1000, 1000), 255, dtype=np.uint8))
    assert len(toks3) == 2
    assert len(toks3[0]) == 7 and toks3[0][1:5] == [100.0, 100.0, 260.0, 130.0]
    assert toks3[0][6] == [[100.0, 100.0], [260.0, 112.0], [260.0, 130.0], [100.0, 118.0]]
    assert len(toks3[1]) == 7 and toks3[1][6] == [[300.0, 200.0], [500.0, 215.0], [500.0, 235.0], [300.0, 220.0]]

    # Paddle words preserves optional 7th-element tilted permille quad and keeps straight 6-element tokens compact
    monkeypatch.setattr(words, "fit_record", lambda slug, page, record, g=None: None)
    p_quad = [[120.0, 300.0], [280.0, 310.0], [280.0, 326.0], [120.0, 316.0]]
    monkeypatch.setattr(
        words, "_paddle_batch",
        lambda slug, pages, mode, args, dpi, on_result, say=None, gray=False: on_result(
            pages[0], {"tokens": [["TILT", 120.0, 300.0, 280.0, 326.0, 0.94, p_quad],
                                  ["FLAT", 120.0, 400.0, 200.0, 420.0, 0.95]], "sec": 0.1, "skew": 0.06}
        ),
    )
    assert words.run_paddle_words("book", [2]) == {2: 2}
    raw_p = words.load_words("book", 2)["engines"]["paddle"]["tokens"]
    assert len(raw_p[0]) == 7 and raw_p[0][6] == p_quad
    assert len(raw_p[1]) == 6

    # fit_boxes updates poly to match refitted AABB while keeping tilt slope
    g = np.full((1000, 1000), 235, dtype=np.uint8)
    for k, x in enumerate(range(200, 360, 22)):
        yt = 500 + int(k * 1.4)
        g[yt:yt + 16, x:x + 14] = 20
    init_poly = [[190.0, 490.0], [370.0, 502.0], [370.0, 536.0], [190.0, 524.0]]
    ftoks = [["1234567", 190.0, 490.0, 370.0, 536.0, 0.95, [list(p) for p in init_poly]]]
    assert words.fit_boxes(g, ftoks) == 1
    assert len(ftoks[0]) == 7
    refit_poly = ftoks[0][6]
    assert _aabb(refit_poly) == ftoks[0][1:5]
    # Top and bottom edges still slope down left-to-right
    assert refit_poly[1][1] > refit_poly[0][1] + 5.0
    assert refit_poly[2][1] > refit_poly[3][1] + 5.0

    # refit_short keeps original poly intact when regrow is rejected
    g_blank = np.full((1000, 1000), 235, dtype=np.uint8)
    short_poly = [[100.0, 200.0], [180.0, 206.0], [180.0, 214.0], [100.0, 208.0]]
    tall_figs = [[str(100 + k), 100.0 + k * 40, 100.0, 130.0 + k * 40, 130.0, 0.95] for k in range(10)]
    short_fig = ["999", 100.0, 200.0, 180.0, 214.0, 0.95, [list(p) for p in short_poly]]
    all_figs = tall_figs + [short_fig]
    assert words.refit_short(g_blank, all_figs) == 0
    assert all_figs[-1][1:5] == [100.0, 200.0, 180.0, 214.0]
    assert all_figs[-1][6] == short_poly


def test_words_rapidocr_live_tilted_scan_emits_poly():
    pytest.importorskip("rapidocr_onnxruntime")
    im = Image.new("L", (440, 140), 255)
    dr = ImageDraw.Draw(im)
    dr.text((40, 55), "POPULATION 1850", fill=0)
    im = im.rotate(-4, expand=False, fillcolor=255)
    toks, _ = words._rapid_tokens(np.array(im), models="v4")
    assert toks, "expected RapidOCR to read synthetic tilted scan"
    with_poly = [t for t in toks if len(t) == 7]
    assert with_poly, f"expected tilted RapidOCR detection to emit 7-element quad poly, got {toks}"
    poly = with_poly[0][6]
    assert len(poly) == 4 and poly[1][1] > poly[0][1] + 2.0


# ---- 3. lines.py text-line polygon propagation + full e2e to pin/viewer/view --cells ------------------------------------------

def test_lines_propagates_poly_from_word_polys_and_baseline_tilt(tmp_path, monkeypatch):
    _make_library(tmp_path, monkeypatch)
    monkeypatch.setattr(viewer, "page_size", lambda slug, page: (600.0, 1000.0))
    monkeypatch.setattr(lines, "gray", lambda slug, page: None)
    monkeypatch.setattr(lines, "_figure_boxes", lambda el: [])
    monkeypatch.setattr(lines, "_table_cells", lambda el: [])
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [])
    monkeypatch.setattr(pin, "agent_boxes", lambda el, st, **k: {})

    class FakeEl:
        ref = lib.Ref.parse("book/p1/text")
        dir = tmp_path

        def reading(self, rid):
            return {}

    # Case A: words carrying RapidOCR 4-point quads on a tilted line (slope = 0.04)
    slope = 0.04
    words_a = []
    x = 100.0
    for w in ["Population", "of", "France", "in", "1850"]:
        wlen = len(w) * 14.0
        p = _tilted_word_poly(x, x + wlen, 200.0, 12.0, slope)
        words_a.append({"text": w, "box": _aabb(p), "poly": p, "conf": 0.95, "engines": ["rapid"]})
        x += wlen + 18.0

    # Case B: box-only words (no word poly) showing measurable left-to-right baseline tilt
    words_b = [
        {"text": "Annual", "box": [100.0, 400.0, 180.0, 412.0], "conf": 0.95, "engines": ["paddle"]},
        {"text": "exports", "box": [200.0, 403.0, 290.0, 415.0], "conf": 0.95, "engines": ["paddle"]},
        {"text": "across", "box": [310.0, 406.5, 390.0, 418.5], "conf": 0.95, "engines": ["paddle"]},
        {"text": "ports", "box": [410.0, 410.0, 480.0, 422.0], "conf": 0.95, "engines": ["paddle"]},
    ]

    # Case C: straight horizontal line with tall cap + lowercase word (must NOT emit false tilt poly)
    words_c = [
        {"text": "THE", "box": [100.0, 600.0, 150.0, 612.0], "conf": 0.95, "engines": ["paddle"]},
        {"text": "area", "box": [165.0, 603.0, 220.0, 612.0], "conf": 0.95, "engines": ["paddle"]},
        {"text": "totals", "box": [235.0, 600.0, 310.0, 612.0], "conf": 0.95, "engines": ["paddle"]},
    ]

    st = {
        "kind": "text", "columns": [{"id": "text"}], "version": 1, "roles": {}, "boxes": {}, "struct": {}, "marked": {},
        "rows": {
            "b001": {"text": "Population of France in 1850"},
            "b002": {"text": "Annual exports across ports"},
            "b003": {"text": "THE area totals"},
        },
    }
    got = lines.place(FakeEl(), st, toks=words_a + words_b + words_c, measure_type=False)

    # Case A: single tilted line keeps exact 4-point slope on both line and block
    assert len(got["lines"]["b001"]) == 1
    poly_a = got["lines"]["b001"][0].get("poly")
    assert poly_a is not None and len(poly_a) == 4
    assert got["blocks"]["b001"].get("poly") == poly_a
    drop_a = poly_a[1][1] - poly_a[0][1]
    assert drop_a > 12.0 and abs((poly_a[2][1] - poly_a[3][1]) - drop_a) <= 0.5

    # Case B: multi-word baseline tilt produces clean 4-point tilted poly without word polys
    assert len(got["lines"]["b002"]) == 1
    poly_b = got["lines"]["b002"][0].get("poly")
    assert poly_b is not None and len(poly_b) == 4
    assert got["blocks"]["b002"].get("poly") == poly_b
    assert poly_b[1][1] - poly_b[0][1] > 8.0
    assert poly_b[2][1] - poly_b[3][1] > 8.0

    # Case C: straight horizontal line stays compact (no poly)
    assert "poly" not in got["lines"]["b003"][0]
    assert "poly" not in got["blocks"]["b003"]


def test_e2e_tilted_text_words_to_lines_pin_viewer_and_png_overlay(tmp_path, monkeypatch):
    _make_library(tmp_path, monkeypatch)
    monkeypatch.setattr(viewer, "page_size", lambda slug, page: (600.0, 1000.0))
    monkeypatch.setattr(lines, "gray", lambda slug, page: None)
    monkeypatch.setattr(words, "fit_record", lambda slug, page, record, g=None: None)

    slope = 0.06
    raw_toks = []
    x = 100.0
    for w in ["Chapter", "One", "General", "Summary"]:
        wlen = len(w) * 18.0
        p = _tilted_word_poly(x, x + wlen, 200.0, 18.0, slope)
        b = _aabb(p)
        raw_toks.append([w, b[0], b[1], b[2], b[3], 0.96, p])
        x += wlen + 20.0
    words.save_engine("book", 1, "rapid", {"tokens": raw_toks, "sec": 0.1, "skew": slope}, 200)

    ref = lib.Ref.parse("book/p1/text")
    el = Element(ref)
    el.add_reading(
        "text",
        [{"id": "text", "name": "text"}],
        [{"id": "b001", "cells": {"text": "Chapter One General Summary"}}],
        {"tool": "typed"},
        "test",
    )

    side = pin.pin_text(el, by="test")
    assert len(side["cells"]) == 1
    poly = side["cells"][0].get("poly")
    assert poly is not None and len(poly) == 4
    assert poly[1][1] - poly[0][1] > 20.0

    # Interactive viewer payload carries poly for clipPath: polygon(...)
    vcells = viewer.cells_view(str(ref))
    assert vcells["pinned"] is True
    assert vcells["cells"][0].get("poly") == poly

    # Static `view --cells` PNG overlay draws the tilted diagonal polygon edge (blue for status='text')
    base_png = tmp_path / "text_page.png"
    Image.new("RGB", (500, 500), (255, 255, 255)).save(base_png)
    out_png = cli._draw_overlays(base_png, None, ref, types.SimpleNamespace(layout=False, cells=True))
    arr = np.array(Image.open(out_png).convert("RGB"))
    mx = int(((poly[0][0] + poly[1][0]) / 2.0) / 1000.0 * 500)
    my = int(((poly[0][1] + poly[1][1]) / 2.0) / 1000.0 * 500)
    # Diagonal top-edge midpoint is blue (0, 90, 200)
    assert tuple(arr[my, mx]) == (0, 90, 200)
    # AABB top-right corner (poly[1][0], poly[0][1]) stays untouched white
    cx = int(poly[1][0] / 1000.0 * 500)
    cy = int(poly[0][1] / 1000.0 * 500)
    assert tuple(arr[cy, cx]) == (255, 255, 255)
