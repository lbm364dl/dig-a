"""Integration tests for DigaLayoutNet across diga_bridge, words, unitprep, and cli.

Runs directly inside the lean dig-a virtualenv (no torch/timm required).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import types

import numpy as np
from PIL import Image
import pymupdf
import pytest

from diga import cli, coverage, element, lib, pin, readers, unitprep, words
from diga.models import diga_bridge


def _init_pdf_book(tmp_path: Path, monkeypatch, slug: str = "layout-book", pages: int = 2) -> str:
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    pdf_path = tmp_path / f"{slug}.pdf"
    doc = pymupdf.open()
    for i in range(1, pages + 1):
        pg = doc.new_page(width=400, height=600)
        pg.insert_text((50, 80), f"Page {i} Table A 100 200")
        pg.insert_text((50, 360), f"Page {i} Table B 300 400")
    doc.save(str(pdf_path))
    doc.close()
    assert cli.main(["add", str(pdf_path), "--slug", slug, "--from", "test"]) == 0
    return slug


def _make_fake_ml_python(path: Path) -> Path:
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


# ---------------------------------------------------------------------------
# 1. diga_bridge: path resolution, caching/auto-reload, worker op, subprocess
# ---------------------------------------------------------------------------


def test_bridge_layout_path_availability_and_shared_detector_autoreload(monkeypatch, tmp_path):
    wdir = tmp_path / "weights"
    monkeypatch.setenv("DIGA_MODELS_DIR", str(wdir))
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)
    monkeypatch.setattr(diga_bridge, "_has_inproc_torch", lambda: False)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: None)

    assert diga_bridge.layout_model_path() is None
    assert diga_bridge.layout_available() is False

    # Create default checkpoint file without ML runtime -> path exists, available still False
    default_ckpt = wdir / "diga_layout" / "best.pt"
    default_ckpt.parent.mkdir(parents=True, exist_ok=True)
    default_ckpt.write_bytes(b"ckpt-v1")
    assert diga_bridge.layout_model_path() == default_ckpt
    assert diga_bridge.layout_available() is False

    # With ML runtime present -> available becomes True
    fake_py = _make_fake_ml_python(tmp_path / "fake_ml_py")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: fake_py)
    assert diga_bridge.layout_available() is True

    # DIGA_LAYOUT_WEIGHTS override and disable flags
    custom_ckpt = tmp_path / "custom_layout.pt"
    custom_ckpt.write_bytes(b"custom-v1")
    monkeypatch.setenv("DIGA_LAYOUT_WEIGHTS", str(custom_ckpt))
    assert diga_bridge.layout_model_path() == custom_ckpt
    assert diga_bridge.layout_available() is True

    monkeypatch.setenv("DIGA_LAYOUT_WEIGHTS", "0")
    assert diga_bridge.layout_model_path() is None
    assert diga_bridge.layout_available() is False
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)

    # _get_shared_layout_detector caches and reloads when mtime_ns or size changes
    loads: list[tuple[str, str | None]] = []

    class FakeDetector:
        def __init__(self, checkpoint=None, device=None):
            loads.append((str(checkpoint), device))
            self.checkpoint = checkpoint
            self.device = device

    fake_layout_mod = types.ModuleType("diga.models.layout")
    fake_layout_mod.DigaLayoutDetector = FakeDetector  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "diga.models.layout", fake_layout_mod)
    monkeypatch.setattr(diga_bridge, "_CACHED_LAYOUT_DETECTOR", None)
    monkeypatch.setattr(diga_bridge, "_CACHED_LAYOUT_CKPT", None)

    d1 = diga_bridge._get_shared_layout_detector(default_ckpt, device="cpu")
    d2 = diga_bridge._get_shared_layout_detector(default_ckpt, device="cpu")
    assert d1 is d2
    assert len(loads) == 1

    # Bump mtime_ns -> triggers reload
    st0 = default_ckpt.stat()
    os.utime(default_ckpt, ns=(st0.st_atime_ns, st0.st_mtime_ns + 2_000_000_000))
    d3 = diga_bridge._get_shared_layout_detector(default_ckpt, device="cpu")
    assert d3 is not d1
    assert len(loads) == 2

    # Change size at identical mtime_ns -> triggers reload
    st1 = default_ckpt.stat()
    default_ckpt.write_bytes(b"ckpt-v2-bigger-payload")
    os.utime(default_ckpt, ns=(st1.st_atime_ns, st1.st_mtime_ns))
    d4 = diga_bridge._get_shared_layout_detector(default_ckpt, device="cpu")
    assert d4 is not d3
    assert len(loads) == 3


def test_bridge_worker_layout_op_and_subprocess_roundtrip(monkeypatch, tmp_path):
    slug = _init_pdf_book(tmp_path, monkeypatch, "bridge-lay-book", pages=1)
    ckpt = tmp_path / "weights" / "diga_layout" / "best.pt"
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    ckpt.write_bytes(b"weights")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)

    # 1. Worker daemon "layout" op runs under _TORCH_GPU_LOCK, returns exact schema, and restores lib.home()
    fake_res = types.SimpleNamespace(
        regions=[
            types.SimpleNamespace(
                label="table",
                score=0.93,
                box=[40.0, 80.0, 960.0, 460.0],
                poly=[[40.0, 82.0], [960.0, 80.0], [958.0, 458.0], [42.0, 460.0]],
            )
        ],
        lines=[
            types.SimpleNamespace(
                box=[50.0, 90.0, 400.0, 112.0],
                poly=[[50.0, 91.0], [400.0, 90.0], [400.0, 111.0], [50.0, 112.0]],
                score=0.89,
            )
        ],
        sec=0.048,
    )

    class StubDet:
        def detect(self, img):
            assert isinstance(img, Image.Image)
            return fake_res

    monkeypatch.setattr(diga_bridge, "_get_shared_layout_detector", lambda ckpt=None, device=None: StubDet())

    orig_home = str(lib.home())
    resp = diga_bridge._handle_worker_request(
        json.dumps({"op": "layout", "diga_home": orig_home, "slug": slug, "page": 1, "dpi": 150})
    )
    assert resp["ok"] is True
    out = resp["result"]
    assert out["model"] == "diga-layout"
    assert out["sec"] == pytest.approx(0.048)
    assert out["regions"][0]["label"] == "table"
    assert out["regions"][0]["poly"] == [[40.0, 82.0], [960.0, 80.0], [958.0, 458.0], [42.0, 460.0]]
    assert out["lines"][0]["score"] == pytest.approx(0.89)
    assert str(lib.home()) == orig_home

    # 2. One-shot subprocess fallback (--internal-layout) tolerates noisy stdout/stderr
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "0")
    stub_py = tmp_path / "stub_layout_py.py"
    stub_py.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "assert '--internal-layout' in sys.argv\n"
        "out_path = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\n"
        "req = json.loads(sys.stdin.read())\n"
        "print('noisy stdout banner')\n"
        "print('noisy stderr warning', file=sys.stderr)\n"
        "out_path.write_text(json.dumps({\n"
        "    'regions': [{'label': 'table', 'score': 0.91, 'box': [50.0, 100.0, 950.0, 500.0], 'poly': [[50.0, 100.0], [950.0, 100.0], [950.0, 500.0], [50.0, 500.0]]}],\n"
        "    'lines': [{'box': [60.0, 110.0, 300.0, 128.0], 'poly': [[60.0, 110.0], [300.0, 110.0], [300.0, 128.0], [60.0, 128.0]], 'score': 0.88}],\n"
        "    'sec': 0.05,\n"
        "    'model': 'diga-layout',\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    stub_py.chmod(stub_py.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: stub_py)

    sub_res = diga_bridge.detect_layout(slug, 1, dpi=150)
    assert sub_res["model"] == "diga-layout"
    assert len(sub_res["regions"]) == 1
    assert len(sub_res["lines"]) == 1

    # 3. Clear DigaError when weights are missing
    monkeypatch.setenv("DIGA_LAYOUT_WEIGHTS", "off")
    with pytest.raises(lib.DigaError, match="DigaLayoutNet weights are not installed"):
        diga_bridge.detect_layout(slug, 1)


# ---------------------------------------------------------------------------
# 2. words.run_layout: diga-layout schema (polys + lines), view --layout, Paddle fallback
# ---------------------------------------------------------------------------


def test_words_run_layout_diga_layout_preserves_polys_lines_and_paddle_fallback(monkeypatch, tmp_path):
    slug = _init_pdf_book(tmp_path, monkeypatch, "words-lay-book", pages=4)
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)

    tilted_poly = [[100.0, 200.0], [500.0, 300.0], [480.0, 380.0], [80.0, 280.0]]
    tilted_box = [80.0, 200.0, 500.0, 380.0]
    line_poly = [[110.0, 215.0], [460.0, 295.0], [456.0, 315.0], [106.0, 235.0]]

    diga_calls: list[tuple[str, int, int]] = []
    paddle_calls: list[tuple[str, list[int], list[str]]] = []

    def fake_detect_layout(sl: str, p: int, *, dpi: int = 150) -> dict:
        diga_calls.append((sl, p, dpi))
        return {
            "regions": [
                {"label": "table", "score": 0.94, "box": tilted_box, "poly": tilted_poly},
                {"label": "heading", "score": 0.88, "box": [100.0, 40.0, 900.0, 90.0], "poly": [[100.0, 40.0], [900.0, 40.0], [900.0, 90.0], [100.0, 90.0]]},
            ],
            "lines": [
                {"box": [106.0, 215.0, 460.0, 315.0], "poly": line_poly, "score": 0.91},
            ],
            "sec": 0.047,
            "model": "diga-layout",
        }

    def fake_paddle_batch(sl, pages, mode, args, dpi, on_result, say=None, gray=False):
        paddle_calls.append((sl, list(pages), list(args)))
        for p in pages:
            on_result(p, {"regions": [{"label": "table", "score": 0.85, "box": [50.0, 100.0, 950.0, 900.0]}], "sec": 0.6})

    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(diga_bridge, "detect_layout", fake_detect_layout)
    monkeypatch.setattr(words, "_paddle_batch", fake_paddle_batch)
    monkeypatch.setattr(words, "paddle_python", lambda: "/fake/paddle/python")
    monkeypatch.setattr(words, "paddle_device", lambda: "gpu")

    # 1. Auto-default uses diga-layout and writes regions WITH poly + lines + sec + model="diga-layout"
    got = words.run_layout(slug, [1])
    assert got == {1: 2}
    assert diga_calls == [(slug, 1, 150)]
    assert paddle_calls == []

    stored = words.load_layout(slug, 1)
    assert stored is not None
    assert stored["model"] == "diga-layout"
    assert stored["sec"] == pytest.approx(0.047)
    assert len(stored["regions"]) == 2
    assert len(stored["lines"]) == 1
    assert stored["lines"][0]["poly"] == line_poly
    assert stored["lines"][0]["score"] == pytest.approx(0.91)

    # Regions sorted top-to-bottom: heading (n=1) then table (n=2) with preserved tilted poly
    regs = words.regions(slug, 1)
    assert [r["label"] for r in regs] == ["heading", "table"]
    assert regs[1]["poly"] == tilted_poly
    assert words.layout_lines(slug, 1)[0]["poly"] == line_poly

    # dig-a view --layout draws the true diagonal region polygon via pin.draw_box_or_poly
    base_png = tmp_path / "p1_layout.png"
    Image.new("RGB", (400, 400), (255, 255, 255)).save(base_png)
    out_png = cli._draw_overlays(base_png, None, lib.Ref(slug, 1), types.SimpleNamespace(layout=True, cells=False))
    arr = np.array(Image.open(out_png).convert("RGB"))
    # Top diagonal edge midpoint of tilted_poly: permille (300, 250) -> px (120, 100) is blue (0, 120, 255)
    assert tuple(arr[100, 120]) == (0, 120, 255)
    # AABB top-right corner (500, 200) -> px (200, 80) stays white
    assert tuple(arr[80, 200]) == (255, 255, 255)

    # 2. Explicit Paddle model bypasses diga-layout even when weights are installed
    got_p = words.run_layout(slug, [2], model="PP-DocLayoutV3")
    assert got_p == {2: 1}
    assert paddle_calls == [(slug, [2], ["PP-DocLayoutV3"])]
    assert words.load_layout(slug, 2)["model"] == "PP-DocLayoutV3"

    # 3. DIGA_LAYOUT_BACKEND=paddle forces Paddle on auto-default
    paddle_calls.clear()
    monkeypatch.setenv("DIGA_LAYOUT_BACKEND", "paddle")
    assert words.run_layout(slug, [2]) == {2: 1}
    assert paddle_calls == [(slug, [2], ["PP-DocLayoutV3"])]
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)

    # 4. Fallback to Paddle when layout_available() is False
    paddle_calls.clear()
    diga_calls.clear()
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)
    assert words.run_layout(slug, [3]) == {3: 1}
    assert diga_calls == []
    assert paddle_calls == [(slug, [3], ["PP-DocLayoutV3"])]
    assert words.load_layout(slug, 3)["model"] == "PP-DocLayoutV3"

    # 5. DIGA_LAYOUT_BACKEND=diga-layout overrides even explicit model alias when available
    diga_calls.clear()
    paddle_calls.clear()
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setenv("DIGA_LAYOUT_BACKEND", "diga-layout")
    assert words.run_layout(slug, [4], model="v3") == {4: 2}
    assert diga_calls == [(slug, 4, 150)]
    assert paddle_calls == []
    assert words.load_layout(slug, 4)["model"] == "diga-layout"


# ---------------------------------------------------------------------------
# 3. unitprep: Stage 1a multi-table auto-discovery, 1-table blocks signal, fallback
# ---------------------------------------------------------------------------


def _patch_unitprep_stubs(monkeypatch, pre_read_calls: list[tuple]) -> None:
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    monkeypatch.setattr(words, "book_engines", lambda s: ["rapid"])
    monkeypatch.setattr(words, "engine_missing", lambda en, s=None: False)
    monkeypatch.setattr(words, "run_rapid_words", lambda s, ps, dpi, w: {p: 10 for p in ps})
    monkeypatch.setattr(words, "refit_page", lambda s, p: 0)

    def fake_pre_read_one(run, s, p, nm, kind, hint, times, blocks, no_tables, box, by, extra_env=None, reader=None):
        pre_read_calls.append((p, nm, kind, list(box) if box is not None else None, bool(blocks)))
        return {"ref": f"{s}/p{p}/{nm}", "rc": 0, "sec": 0.1, "out": "ok"}

    monkeypatch.setattr(unitprep, "_pre_read_one", fake_pre_read_one)
    monkeypatch.setattr(
        unitprep,
        "_pin_and_meta_pages",
        lambda s, ps, mp, by: {p: {"pinned": 0, "named": [], "parted": []} for p in ps},
    )
    monkeypatch.setattr(
        unitprep,
        "_check_and_settle_page",
        lambda s, p, by, run: ({"checked": 0, "settled": 0, "first_looked": 0, "sec": 0.0}, [], []),
    )
    monkeypatch.setattr(
        unitprep,
        "_packet_for_page",
        lambda s, p, *a, **k: {"page": p, "problems": 0, "failing_sums": 0, "packet": "", "images": {}, "errors": [], "sec": 0.0},
    )


def test_unitprep_multitable_autodiscovery_stacked_and_side_by_side(monkeypatch, tmp_path):
    slug = _init_pdf_book(tmp_path, monkeypatch, "multi-tbl-book", pages=3)
    sdir = lib.source_dir(slug)
    (sdir / "hint.txt").write_text("Return columns label, c01.\n", encoding="utf-8")
    (sdir / "harness.toml").write_text(
        '[[unit]]\nid = "u1"\npages = [1]\n\n[[unit]]\nid = "u2"\nelement = "t1"\npages = [2]\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("DIGA_UNITPREP_LAYOUT", raising=False)

    # Stacked 2-table page (plus low-score noise and tiny <2% sliver that must be filtered out)
    def fake_detect(sl: str, p: int, *, dpi: int = 150) -> dict:
        if p == 1:
            return {
                "regions": [
                    {"label": "table", "score": 0.91, "box": [40.0, 520.0, 960.0, 910.0], "poly": [[40.0, 520.0], [960.0, 520.0], [960.0, 910.0], [40.0, 910.0]]},
                    {"label": "table", "score": 0.95, "box": [40.0, 80.0, 960.0, 460.0], "poly": [[40.0, 80.0], [960.0, 80.0], [960.0, 460.0], [40.0, 460.0]]},
                    {"label": "table", "score": 0.25, "box": [40.0, 470.0, 960.0, 510.0], "poly": [[40.0, 470.0], [960.0, 470.0], [960.0, 510.0], [40.0, 510.0]]},
                    {"label": "table", "score": 0.90, "box": [10.0, 10.0, 90.0, 60.0], "poly": [[10.0, 10.0], [90.0, 10.0], [90.0, 60.0], [10.0, 60.0]]},
                    {"label": "heading", "score": 0.89, "box": [100.0, 20.0, 900.0, 65.0], "poly": [[100.0, 20.0], [900.0, 20.0], [900.0, 65.0], [100.0, 65.0]]},
                ],
                "lines": [],
                "sec": 0.046,
                "model": "diga-layout",
            }
        # Side-by-side 2-column page (right has slightly smaller y0 due to tilt; must sort left then right)
        return {
            "regions": [
                {"label": "table", "score": 0.92, "box": [520.0, 95.0, 960.0, 895.0], "poly": [[520.0, 95.0], [960.0, 95.0], [960.0, 895.0], [520.0, 895.0]]},
                {"label": "table", "score": 0.93, "box": [40.0, 100.0, 480.0, 900.0], "poly": [[40.0, 100.0], [480.0, 100.0], [480.0, 900.0], [40.0, 900.0]]},
            ],
            "lines": [],
            "sec": 0.049,
            "model": "diga-layout",
        }

    pre_read_calls: list[tuple] = []
    _patch_unitprep_stubs(monkeypatch, pre_read_calls)
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(diga_bridge, "detect_layout", fake_detect)

    rdir1 = tmp_path / "run_u1"
    rdir1.mkdir()
    summary = unitprep.run_unit_prep(
        {"id": "r1", "slug": slug, "unit": "u1", "dir": str(rdir1)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )

    # Both stacked tables discovered in top-to-bottom order as t01 and t02 with full-width y-padded boxes
    tbl_calls = sorted([c for c in pre_read_calls if c[2] == "table"], key=lambda x: x[1])
    assert tbl_calls == [
        (1, "t01", "table", [0, 65, 1000, 475], False),
        (1, "t02", "table", [0, 505, 1000, 925], False),
    ]
    assert "1a_layout" in summary["stages"]
    assert [d["element"] for d in summary["layout"]["1"]["discovered_tables"]] == ["t01", "t02"]
    assert words.load_layout(slug, 1)["model"] == "diga-layout"

    # Side-by-side page: when prior page 3 uses left/right convention, auto-names left & right in left-to-right order
    for nm in ("left", "right"):
        el_prev = element.Element(lib.Ref(slug, 3, nm))
        el_prev.add_reading("table", [{"id": "c01", "name": "V"}], [{"id": "r001", "cells": {"c01": "1"}}], {"reader": "vlm"}, "tester")

    pre_read_calls.clear()
    rdir2 = tmp_path / "run_u2"
    rdir2.mkdir()
    unitprep.run_unit_prep(
        {"id": "r2", "slug": slug, "unit": "u2", "dir": str(rdir2)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    by_name = {c[1]: c[3] for c in pre_read_calls if c[2] == "table"}
    assert set(by_name.keys()) == {"left", "right"}
    assert by_name["left"] == [25, 85, 495, 915]
    assert by_name["right"] == [505, 80, 975, 910]


def test_unitprep_single_table_exposes_layout_to_2d_local_blocks_and_graceful_fallback(monkeypatch, tmp_path):
    slug = _init_pdf_book(tmp_path, monkeypatch, "fallback-book", pages=2)
    sdir = lib.source_dir(slug)
    (sdir / "hint.txt").write_text("Return columns label, c01.\n", encoding="utf-8")
    (sdir / "harness.toml").write_text(
        '[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("DIGA_UNITPREP_LAYOUT", raising=False)

    # 1. Single table + heading/footnote -> layout summary triggers _should_pre_read_local_blocks immediately
    el_t1 = element.Element(lib.Ref(slug, 1, "t1"))
    el_t1.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}],
        [{"id": "r001", "cells": {"label": "France", "c01": "1234"}, "cell_boxes": {"label": [50, 200, 180, 220], "c01": [300, 200, 380, 220]}}],
        {"reader": "diga-suite:4bit", "boxes_reliable": True, "verified_by": {"r001/c01": "both_families_agree"}},
        "tester",
    )
    pin.pin_from_reading(el_t1, by="tester")
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {"available": True, "unheld": []})
    monkeypatch.setattr(coverage, "answered", lambda s, cov: ([], []))

    # Without layout_summary -> False (0 unheld lines)
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": True}) is False
    # With 1-table layout summary containing heading/footnote -> True
    lay_sum = unitprep._layout_summary({
        "model": "diga-layout",
        "regions": [
            {"label": "table", "score": 0.95, "box": [40, 150, 960, 820]},
            {"label": "heading", "score": 0.90, "box": [100, 40, 900, 110]},
            {"label": "footnote", "score": 0.85, "box": [40, 850, 900, 940]},
        ],
        "lines": [],
    })
    assert lay_sum["tables"] == 1 and lay_sum["headings"] == 1 and lay_sum["footnotes"] == 1
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": True}, layout_summary=lay_sum) is True

    # 2. Existing single whole-page table covering top region only -> discovers missing bottom table as t02
    el_p2_top = element.Element(lib.Ref(slug, 2, "t01"))
    el_p2_top.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}],
        [{"id": "r001", "cells": {"label": "A", "c01": "10"}, "cell_boxes": {"label": [60, 100, 200, 420], "c01": [300, 100, 900, 420]}}],
        {"reader": "diga-suite:4bit", "boxes_reliable": True},
        "tester",
    )
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(
        diga_bridge,
        "detect_layout",
        lambda sl, p, dpi=150: {
            "regions": [
                {"label": "table", "score": 0.94, "box": [40.0, 80.0, 960.0, 460.0]},
                {"label": "table", "score": 0.92, "box": [40.0, 520.0, 960.0, 910.0]},
            ],
            "lines": [],
            "sec": 0.04,
            "model": "diga-layout",
        },
    )
    _lays, jobs = unitprep._discover_page_layouts(slug, [2], {"id": "u2", "pages": [2]}, {}, 1)
    assert [(j[0], j[1], j[5]) for j in jobs] == [(2, "t02", [0, 505, 1000, 925])]

    # 3. Graceful no-op fallback when layout_available() is False -> existing single-table behavior untouched
    slug_fb = _init_pdf_book(tmp_path / "fb", monkeypatch, "fb-book", pages=1)
    sdir_fb = lib.source_dir(slug_fb)
    (sdir_fb / "hint.txt").write_text("Return columns label, c01.\n", encoding="utf-8")
    (sdir_fb / "harness.toml").write_text('[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n', encoding="utf-8")

    pre_read_calls: list[tuple] = []
    _patch_unitprep_stubs(monkeypatch, pre_read_calls)
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)
    called_detect = []
    monkeypatch.setattr(diga_bridge, "detect_layout", lambda *a, **k: called_detect.append(1))

    rdir_fb = tmp_path / "run_fb"
    rdir_fb.mkdir()
    summary_fb = unitprep.run_unit_prep(
        {"id": "r_fb", "slug": slug_fb, "unit": "u1", "dir": str(rdir_fb)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert called_detect == []
    assert "layout" not in summary_fb
    assert pre_read_calls == [(1, "t1", "table", None, False)]

    # 4. Graceful fallback when detect_layout raises -> falls back silently to normal single-table read
    pre_read_calls.clear()
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(diga_bridge, "detect_layout", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("gpu oops")))
    rdir_err = tmp_path / "run_err"
    rdir_err.mkdir()
    unitprep.run_unit_prep(
        {"id": "r_err", "slug": slug_fb, "unit": "u1", "dir": str(rdir_err)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert pre_read_calls == [(1, "t1", "table", None, False)]

    # 5. DIGA_UNITPREP_LAYOUT=0 opts out even when weights are available
    pre_read_calls.clear()
    called_detect.clear()
    monkeypatch.setenv("DIGA_UNITPREP_LAYOUT", "0")
    monkeypatch.setattr(diga_bridge, "detect_layout", lambda *a, **k: called_detect.append(1))
    rdir_off = tmp_path / "run_off"
    rdir_off.mkdir()
    unitprep.run_unit_prep(
        {"id": "r_off", "slug": slug_fb, "unit": "u1", "dir": str(rdir_off)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert called_detect == []
    assert pre_read_calls == [(1, "t1", "table", None, False)]
    monkeypatch.delenv("DIGA_UNITPREP_LAYOUT", raising=False)

    # 6. End-to-end Stage 1a (1 table + heading) feeds Stage 2d_local_blocks inside run_unit_prep
    slug_1t = _init_pdf_book(tmp_path / "one_tbl", monkeypatch, "one-tbl-book", pages=1)
    sdir_1t = lib.source_dir(slug_1t)
    (sdir_1t / "hint.txt").write_text("Return columns label, c01.\n", encoding="utf-8")
    (sdir_1t / "harness.toml").write_text('[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n', encoding="utf-8")
    el_existing = element.Element(lib.Ref(slug_1t, 1, "t1"))
    el_existing.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}],
        [{"id": "r001", "cells": {"label": "France", "c01": "1234"}, "cell_boxes": {"label": [50, 200, 180, 220], "c01": [300, 200, 380, 220]}}],
        {"reader": "diga-suite:4bit", "boxes_reliable": True, "verified_by": {"r001/c01": "both_families_agree"}},
        "tester",
    )
    pin.pin_from_reading(el_existing, by="tester")

    pre_read_calls.clear()
    _patch_unitprep_stubs(monkeypatch, pre_read_calls)
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {"available": True, "unheld": []})
    monkeypatch.setattr(coverage, "answered", lambda s, cov: ([], []))
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(
        diga_bridge,
        "detect_layout",
        lambda sl, p, dpi=150: {
            "regions": [
                {"label": "table", "score": 0.95, "box": [40.0, 180.0, 960.0, 820.0]},
                {"label": "heading", "score": 0.91, "box": [100.0, 40.0, 900.0, 120.0]},
            ],
            "lines": [],
            "sec": 0.04,
            "model": "diga-layout",
        },
    )
    rdir_1t = tmp_path / "run_1t"
    rdir_1t.mkdir()
    sum_1t = unitprep.run_unit_prep(
        {"id": "r_1t", "slug": slug_1t, "unit": "u1", "dir": str(rdir_1t)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_blocks": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert sum_1t["layout"]["1"]["tables"] == 1
    assert sum_1t["layout"]["1"]["headings"] == 1
    assert (1, "text", "text", None, True) in pre_read_calls


# ---------------------------------------------------------------------------
# 4. cli: `dig-a models status` & `dig-a layout`
# ---------------------------------------------------------------------------


def test_cli_models_status_displays_diga_layout_present_and_absent(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    wdir = tmp_path / "weights"
    monkeypatch.setenv("DIGA_MODELS_DIR", str(wdir))
    monkeypatch.delenv("DIGA_LAYOUT_WEIGHTS", raising=False)
    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    fake_py = _make_fake_ml_python(tmp_path / "ml_py")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: fake_py)
    monkeypatch.setattr(diga_bridge, "_has_inproc_torch", lambda: False)

    # Absent
    assert cli.main(["models", "status", "--json"]) == 0
    out_absent = capsys.readouterr().out
    assert "diga-layout" in out_absent
    assert "missing" in out_absent
    json_blob = out_absent[out_absent.index("{") :]
    data_absent = json.loads(json_blob)
    assert data_absent["diga_layout"]["available"] is False
    assert data_absent["diga_layout"]["status"] == "missing"
    assert data_absent["diga_layout"]["size_bytes"] is None

    # Present -> shows active + size + checkpoint path
    ckpt = wdir / "diga_layout" / "best.pt"
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    ckpt.write_bytes(b"x" * 2048)
    assert cli.main(["models", "status", "--json"]) == 0
    out_present = capsys.readouterr().out
    assert "diga-layout" in out_present
    assert "active" in out_present
    assert "2.0 KB" in out_present
    assert str(ckpt) in out_present
    data_present = json.loads(out_present[out_present.index("{") :])
    assert data_present["diga_layout"]["available"] is True
    assert data_present["diga_layout"]["status"] == "active"
    assert data_present["diga_layout"]["size_bytes"] == 2048


def test_cli_layout_defaults_to_diga_layout_and_accepts_explicit_models(monkeypatch, tmp_path, capsys):
    slug = _init_pdf_book(tmp_path, monkeypatch, "cli-lay-book", pages=2)
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)

    diga_pages: list[int] = []
    paddle_calls: list[tuple[list[int], list[str]]] = []

    def fake_detect(sl: str, p: int, *, dpi: int = 150) -> dict:
        diga_pages.append(p)
        return {
            "regions": [{"label": "table", "score": 0.95, "box": [40.0, 80.0, 960.0, 900.0], "poly": [[40.0, 80.0], [960.0, 80.0], [960.0, 900.0], [40.0, 900.0]]}],
            "lines": [],
            "sec": 0.04,
            "model": "diga-layout",
        }

    def fake_paddle_batch(sl, pages, mode, args, dpi, on_result, say=None, gray=False):
        paddle_calls.append((list(pages), list(args)))
        for p in pages:
            on_result(p, {"regions": [{"label": "table", "score": 0.88, "box": [50.0, 90.0, 950.0, 900.0]}], "sec": 0.5})

    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(diga_bridge, "detect_layout", fake_detect)
    monkeypatch.setattr(words, "_paddle_batch", fake_paddle_batch)
    monkeypatch.setattr(words, "paddle_python", lambda: "/fake/paddle")
    monkeypatch.setattr(words, "paddle_device", lambda: "gpu")

    # Default `dig-a layout` chooses diga-layout when weights are installed
    assert cli.main(["layout", slug, "1"]) == 0
    out1 = capsys.readouterr().out
    assert "layout diga-layout: 1 pages" in out1
    assert "pdf 1 (diga-layout):" in out1
    assert diga_pages == [1]
    assert paddle_calls == []

    # Explicit `--model diga-layout --force` runs diga-layout
    assert cli.main(["layout", slug, "1", "--model", "diga-layout", "--force"]) == 0
    assert diga_pages == [1, 1]

    # Explicit `--model PP-DocLayoutV3` runs Paddle cleanly
    assert cli.main(["layout", slug, "2", "--model", "PP-DocLayoutV3"]) == 0
    out2 = capsys.readouterr().out
    assert "pdf 2 (PP-DocLayoutV3):" in out2
    assert paddle_calls == [([2], ["PP-DocLayoutV3"])]

    # When DIGA_LAYOUT_BACKEND=paddle, default `dig-a layout` falls back to PP-DocLayoutV3
    paddle_calls.clear()
    monkeypatch.setenv("DIGA_LAYOUT_BACKEND", "paddle")
    assert cli.main(["layout", slug, "1", "--force"]) == 0
    assert paddle_calls == [([1], ["PP-DocLayoutV3"])]
    assert words.load_layout(slug, 1)["model"] == "PP-DocLayoutV3"

    # When layout_available() is False, default `dig-a layout` falls back to PP-DocLayoutV3
    paddle_calls.clear()
    monkeypatch.delenv("DIGA_LAYOUT_BACKEND", raising=False)
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)
    assert cli.main(["layout", slug, "2", "--force"]) == 0
    assert paddle_calls == [([2], ["PP-DocLayoutV3"])]
