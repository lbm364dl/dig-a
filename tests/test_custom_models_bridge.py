"""Non-torch contract tests for custom-model bridge, tilted polygon pinning, and CLI listing.

Runs directly inside the lean dig-a virtualenv (no torch/transformers/timm required).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys

import pytest

from diga import cli, lib, pin, viewer
from diga.element import Element
from diga.models import diga_bridge


def test_available_readers_runs_without_importing_torch(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    monkeypatch.delenv("DIGA_MODELS_PYTHON", raising=False)
    monkeypatch.setattr(diga_bridge, "_has_inproc_torch", lambda: False)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: None)

    info = diga_bridge.available_readers()
    assert set(info.keys()) == {"diga-suite", "diga-suite:4bit", "diga-vlm", "diga-vlm:4bit"}
    for meta in info.values():
        assert meta["available"] is False
        assert meta["mode"] == "unavailable"
        assert meta["reason"]

    # With ML python + merged VLM weights present, all four become available in ml-venv mode
    fake_py = tmp_path / "fake_ml_python"
    fake_py.write_text("#!/bin/sh\nexit 0\n")
    fake_py.chmod(fake_py.stat().st_mode | stat.S_IXUSR)
    merged_cfg = tmp_path / "weights" / "diga_vlm" / "merged" / "config.json"
    merged_cfg.parent.mkdir(parents=True, exist_ok=True)
    merged_cfg.write_text("{}")

    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: fake_py)
    info2 = diga_bridge.available_readers()
    assert all(m["available"] and m["mode"] == "ml-venv" for m in info2.values())
    assert info2["diga-suite"]["family"] == "diga-multi-family"
    assert info2["diga-vlm"]["family"] == "diga-vlm"


def test_subprocess_boundary_roundtrip_tolerates_noisy_stdout_and_stderr(monkeypatch, tmp_path):
    """Child process warnings on stdout/stderr must never corrupt structured JSON handoff."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")

    stub_py = tmp_path / "stub_ml_python.py"
    stub_py.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "assert '--internal-read' in sys.argv\n"
        "out_idx = sys.argv.index('--out') + 1\n"
        "out_path = pathlib.Path(sys.argv[out_idx])\n"
        "req = json.loads(sys.stdin.read())\n"
        "# Emit realistic noisy logs to both stdout and stderr\n"
        "print('WARNING: noisy torch/timm banner on stdout')\n"
        "print('UserWarning: bitsandbytes init noise', file=sys.stderr)\n"
        "payload = {\n"
        "    'cols': [{'id': 'label', 'name': 'Country'}, {'id': 'c01', 'name': '1850'}],\n"
        "    'rows': [{\n"
        "        'id': 'r001',\n"
        "        'cells': {'label': 'France', 'c01': '1 234'},\n"
        "        'cell_boxes': {'label': [50.0, 100.0, 260.0, 130.0], 'c01': [300.0, 102.0, 420.0, 132.0]},\n"
        "        'cell_polys': {'c01': [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]},\n"
        "    }],\n"
        "    'method': {'reader': req['reader'], 'family': 'diga-multi-family', 'model': 'stub-v1'},\n"
        "    'note': '1) provisional',\n"
        "}\n"
        "out_path.write_text(json.dumps(payload), encoding='utf-8')\n",
        encoding="utf-8",
    )
    stub_py.chmod(stub_py.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: stub_py)

    cols, rows, method, note = diga_bridge.read_element(
        "diga-suite:4bit", "demo-book", 3, "table", box=[10.0, 20.0, 990.0, 980.0], hint="keep keys"
    )
    assert [c["id"] for c in cols] == ["label", "c01"]
    assert rows[0]["cells"]["c01"] == "1 234"
    assert rows[0]["cell_polys"]["c01"] == [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]
    assert method["reader"] == "diga-suite:4bit"
    assert note == "1) provisional"


def test_pin_and_viewer_preserve_tilted_polygons(monkeypatch, tmp_path):
    """reading_cell_polys -> set_agent_box(poly=...) -> pin.load -> viewer.cells_view roundtrip."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    # Create a minimal 1-page PDF in the isolated library
    import pymupdf

    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=600)
    pg.insert_text((50, 80), "France  1234")
    doc.save(str(pdf_path))
    doc.close()

    assert cli.main(["add", str(pdf_path), "--slug", "poly-book", "--from", "test"]) == 0
    ref = lib.Ref("poly-book", 1, "t1")
    el = Element(ref)
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "Value"}]
    tilted_poly = [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [50.0, 100.0, 260.0, 130.0], "c01": [300.0, 100.0, 422.0, 132.0]},
            "cell_polys": {"c01": tilted_poly},
        },
        {
            "id": "r002",
            "cells": {"label": "Empty", "c01": ""},
            "cell_boxes": {"label": [50.0, 140.0, 260.0, 170.0], "c01": [300.0, 140.0, 420.0, 170.0]},
            "cell_polys": {"c01": [[300.0, 140.0], [420.0, 140.0], [420.0, 170.0], [300.0, 170.0]]},
        },
    ]
    ev = el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit", "family": "diga-multi-family"}, "tester")
    rid = ev["id"]
    el.adopt(rid, "test adopt", "tester")
    st = el.state()

    # Empty cell box/poly must be filtered out
    boxes = pin.reading_cell_boxes(el, st, rid)
    polys = pin.reading_cell_polys(el, st, rid)
    assert ("r001", "c01") in boxes
    assert ("r002", "c01") not in boxes
    assert polys == {("r001", "c01"): tilted_poly}

    # Pin with poly and verify pin.agent_boxes() + viewer.cells_view() preserve it
    pin.set_agent_box(el, "r001", "c01", boxes[("r001", "c01")], "tester", src="reading", poly=tilted_poly)
    ab = pin.agent_boxes(el, st)
    assert ab[("r001", "c01")]["poly"] == tilted_poly

    cv = viewer.cells_view(str(ref))
    by_key = {(c["row"], c["col"]): c for c in cv["cells"]}
    assert by_key[("r001", "c01")]["poly"] == tilted_poly
    assert by_key[("r001", "c01")]["status"] == "agent"
    assert ("r002", "c01") not in by_key


def test_cmd_readers_lists_custom_models(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setattr(
        diga_bridge,
        "available_readers",
        lambda: {
            "diga-suite:4bit": {
                "available": True,
                "mode": "ml-venv",
                "server_live": True,
                "family": "diga-multi-family",
                "model": "DigaSuite 4-bit",
                "note": "fast local",
                "reason": None,
            }
        },
    )
    cli.cmd_readers(argparse.Namespace())
    out = capsys.readouterr().out
    assert "diga-suite:4bit" in out
    assert "available (llama-server up) [DEFAULT]" in out
    assert "default    diga-suite:4bit" in out


def test_default_reader_prefers_diga_suite_when_available(monkeypatch):
    from diga import readers

    monkeypatch.delenv("DIGA_DEFAULT_READER", raising=False)
    monkeypatch.setattr(diga_bridge, "is_available", lambda r="diga-suite:4bit": True)
    assert readers.default_reader("table") == "diga-suite:4bit"
    assert readers.default_reader("text") == "diga-suite:4bit"

    monkeypatch.setattr(diga_bridge, "is_available", lambda r="diga-suite:4bit": False)
    assert readers.default_reader("table") == "vlm"

    monkeypatch.setenv("DIGA_DEFAULT_READER", "diga-vlm:4bit")
    assert readers.default_reader("table") == "diga-vlm:4bit"


def test_cmd_models_status_runs_without_torch(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    assert cli.main(["models", "status"]) == 0
    out = capsys.readouterr().out
    assert "default reader" in out
    assert "DigaCellNet" in out


def _init_pdf_book(tmp_path, monkeypatch, slug: str = "suite-book"):
    import pymupdf

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    pdf_path = tmp_path / f"{slug}.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=400, height=600)
    pg.insert_text((50, 80), "France  1234  5678")
    doc.save(str(pdf_path))
    doc.close()
    assert cli.main(["add", str(pdf_path), "--slug", slug, "--from", "test"]) == 0
    return slug


def test_reading_evidence_pin_from_reading_and_char_size_without_ocr(monkeypatch, tmp_path):
    """pin_from_reading writes a first-class pin.json with zero event bloat, preserves polys,
    sets traced vs near from multi-family verification, and lets char_size measure without OCR words."""
    slug = _init_pdf_book(tmp_path, monkeypatch, "ev-book")
    ref = lib.Ref(slug, 1, "t1")
    el = Element(ref)
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}, {"id": "c02", "name": "1851"}]
    tilted_poly = [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234", "c02": "5678"},
            "cell_boxes": {
                "label": [50.0, 100.0, 220.0, 128.0],
                "c01": [300.0, 100.0, 422.0, 132.0],
                "c02": [500.0, 100.0, 620.0, 128.0],
            },
            "cell_polys": {"c01": tilted_poly},
        },
        {
            "id": "r002",
            "cells": {"label": "Belgium", "c01": "9012", "c02": ""},
            "cell_boxes": {
                "label": [50.0, 140.0, 220.0, 168.0],
                "c01": [300.0, 140.0, 420.0, 168.0],
                "c02": [500.0, 140.0, 620.0, 168.0],
            },
        },
    ]
    method = {
        "reader": "diga-suite:4bit",
        "family": "diga-multi-family",
        # Test raw column name normalization ("1850" -> "c01", "1851" -> "c02")
        "verified_by": {
            "r001/1850": "both_families_agree",
            "r001/1851": "disputed_kept_vlm",
            "r002/c01": "zoom_confirmed_cell",
        },
        "confidence": {
            "r001/1850": 0.96,
            "r001/1851": 0.62,
            "r002/c01": 0.94,
        },
        "disagreements": [
            {
                "row": 0,
                "col": 2,
                "vlm": "5678",
                "cell": "5679",
                "chosen": "5678",
                "how": "disputed_kept_vlm",
                "cell_conf": 0.84,
            }
        ],
    }
    ev_add = el.add_reading("table", cols, rows, method, "tester")
    el.adopt(ev_add["id"], "adopt suite", "tester")
    st = el.state()

    ev = pin.reading_evidence(el, st)
    assert ev["reader"] == "diga-suite:4bit"
    assert ev["has_cell_boxes"] is True
    assert ev["boxes_reliable"] is True
    assert ev["verified_by"][("r001", "c01")] == "both_families_agree"
    assert ev["verified_by"][("r001", "c02")] == "disputed_kept_vlm"
    assert ev["confidence"][("r001", "c01")] == pytest.approx(0.96)
    assert ev["disagreements"][0]["row_id"] == "r001"
    assert ev["disagreements"][0]["col_id"] == "c02"
    assert ev["base_cells"][("r001", "c01")] == "1234"

    events_before = len(el.events())
    side = pin.pin_from_reading(el, by="tester")
    assert side is not None
    assert len(el.events()) == events_before  # zero events.jsonl bloat
    assert pin.sidecar_path(el).is_file()

    loaded = pin.load(el)
    assert loaded is not None and not loaded["stale"]
    by_rc = {(c["row"], c["col"]): c for c in loaded["cells"]}
    assert by_rc[("r002", "c02")]["status"] == "blank"  # interpolated blank grid slot for crossread/viewer
    assert by_rc[("r002", "c02")]["how"] == "grid"
    assert "poly" not in by_rc[("r002", "c02")]
    assert by_rc[("r001", "c01")]["status"] == "traced"
    assert by_rc[("r001", "c01")]["poly"] == tilted_poly
    assert by_rc[("r001", "c01")]["engines"] == ["diga-vlm", "diga-cell"]
    assert by_rc[("r001", "c02")]["status"] == "near"
    assert by_rc[("r001", "c02")]["token"] == "5679"
    assert by_rc[("r001", "c02")]["engines"] == ["diga-cell"]
    assert by_rc[("r002", "c01")]["status"] == "traced"
    assert by_rc[("r001", "label")]["status"] == "text"
    assert loaded["rows_placed"] == 2
    assert loaded["pitch"] > 0

    # Zero OCR words on the page, yet char_size & placement.measured stay valid
    cs = pin.char_size(slug, 1)
    assert cs is not None and cs[0] > 0 and cs[1] > 0
    pl = pin.placement(el)
    assert pl["measured"] is True
    assert pl["missing"] == []

    # Legacy vlm-only element returns clean empty evidence and pin_from_reading returns None
    el_vlm = Element(lib.Ref(slug, 1, "t_vlm"))
    el_vlm.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}],
        [{"id": "r001", "cells": {"label": "France", "c01": "1234"}}],
        {"reader": "vlm", "model": "cloud"},
        "tester",
    )
    ev_vlm = pin.reading_evidence(el_vlm)
    assert ev_vlm["has_cell_boxes"] is False
    assert ev_vlm["boxes_reliable"] is False
    assert ev_vlm["verified_by"] == {}
    assert pin.pin_from_reading(el_vlm, by="tester") is None


def test_number_columns_remaps_boxes_polys_and_suite_evidence():
    cols = [
        {"id": "pays", "name": "Pays"},
        {"id": "1850_val", "name": "1850"},
        {"id": "1851_val", "name": "1851"},
    ]
    poly = [[300.0, 100.0], [400.0, 102.0], [400.0, 122.0], [300.0, 120.0]]
    rows = [
        {
            "id": "r001",
            "cells": {"pays": "France", "1850_val": "120", "1851_val": "240"},
            "cell_boxes": {"pays": [40, 100, 180, 120], "1850_val": [300, 100, 400, 122], "1851_val": [450, 100, 550, 122]},
            "cell_polys": {"1850_val": poly},
        }
    ]
    method = {
        "reader": "diga-suite:4bit",
        "confidence": {"r001/1850_val": 0.97, "r001/1851": 0.65},
        "verified_by": {"r001/1850_val": "both_families_agree", "r001/1851": "disputed_kept_vlm"},
        "disagreements": [
            {"row_id": "r001", "col_id": "1851_val", "vlm": "240", "cell": "249", "chosen": "240", "how": "disputed_kept_vlm", "cell_conf": 0.81},
            {"row": "r001", "col": "1850", "vlm": "120", "cell": "121", "chosen": "120", "how": "zoom_confirmed_vlm", "cell_conf": 0.72},
        ],
    }

    cli.number_columns(cols, rows, method)

    assert [c["id"] for c in cols] == ["label", "c01", "c02"]
    assert set(rows[0]["cell_boxes"].keys()) == {"label", "c01", "c02"}
    assert rows[0]["cell_polys"] == {"c01": poly}
    assert method["confidence"] == {"r001/c01": 0.97, "r001/c02": 0.65}
    assert method["verified_by"] == {"r001/c01": "both_families_agree", "r001/c02": "disputed_kept_vlm"}
    assert method["disagreements"][0]["col_id"] == "c02"
    assert method["disagreements"][1]["col"] == "c01"
    assert method["disagreements"][1]["col_id"] == "c01"


def test_firstlook_short_circuits_verified_suite_cells_and_queues_edited_or_disputed(monkeypatch, tmp_path):
    from diga import firstlook

    slug = _init_pdf_book(tmp_path, monkeypatch, "fl-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}, {"id": "c02", "name": "1851"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234", "c02": "5678"},
            "cell_boxes": {
                "label": [50.0, 100.0, 200.0, 120.0],
                "c01": [300.0, 100.0, 380.0, 120.0],
                "c02": [420.0, 100.0, 500.0, 120.0],
            },
        },
        {
            "id": "r002",
            "cells": {"label": "Spain", "c01": "9012", "c02": "3456"},
            "cell_boxes": {
                "label": [50.0, 130.0, 200.0, 150.0],
                "c01": [300.0, 130.0, 380.0, 150.0],
                "c02": [420.0, 130.0, 500.0, 150.0],
            },
        },
    ]
    method = {
        "reader": "diga-suite:4bit",
        "boxes_reliable": True,
        "verified_by": {
            "r001/c01": "both_families_agree",  # unchanged, conf >= 0.90 -> short-circuit!
            "r001/c02": "disputed_kept_vlm",    # disputed -> MUST still queue!
            "r002/c01": "both_families_agree",  # will be edited -> MUST still queue!
            "r002/c02": "both_families_agree",  # low conf 0.82 -> MUST still queue!
        },
        "confidence": {
            "r001/c01": 0.95,
            "r001/c02": 0.62,
            "r002/c01": 0.96,
            "r002/c02": 0.82,
        },
    }
    el.add_reading("table", cols, rows, method, "tester")
    # Edit r002/c01 so it differs from the base reading's verified value
    el.correct("r002", "c01", "9019", "tester", "manual edit", seen="9019")

    # Raise check:pin disagreement doubts on all 4 figure cells so firstlook evaluates all 4
    i1 = el.issue("r001", "c01", "ocr read 1239", "tester", found_by="check:pin")
    el.issue("r001", "c02", "ocr read 5679", "tester", found_by="check:pin")
    el.issue("r002", "c01", "ocr read 9012", "tester", found_by="check:pin")
    el.issue("r002", "c02", "ocr read 3459", "tester", found_by="check:pin")

    asked: list[tuple[str, str]] = []

    class FakeCrossread:
        def crossread(self, cells, provider=None):
            out = []
            for _el, r, c in cells:
                asked.append((r, c))
                v = _el.state()["rows"][r][c]
                out.append({"row": r, "col": c, "vlm": {"text": v}, "ocr": {"rapid": v}, "verdict": "agree", "why": ""})
            return out

    monkeypatch.setattr(firstlook, "crossread_available", lambda: FakeCrossread())
    res = firstlook.run(el, "tester")

    assert res["agree"] == 4
    # r001/c01 short-circuited locally without calling crossread; the other 3 were queued
    assert ("r001", "c01") not in asked
    assert set(asked) == {("r001", "c02"), ("r002", "c01"), ("r002", "c02")}
    st = el.state()
    assert not st["issues"][i1["id"]]["open"]
    fl_1 = st["first_looks"][("r001", "c01")]
    assert fl_1["verdict"] == "agree"
    assert fl_1["tried"] == ["DigaSuite (DigaVLM + DigaCellNet)"]


def test_aligned_family_of_normalizes_diga_models():
    from diga import aligned

    assert aligned.family_of("diga-suite") == "diga-multi-family"
    assert aligned.family_of("diga-suite:4bit") == "diga-multi-family"
    assert aligned.family_of("diga-suite") == aligned.family_of("diga-suite:4bit")
    assert aligned.family_of("diga-vlm") == "diga-vlm"
    assert aligned.family_of("diga-vlm:4bit") == "diga-vlm"
    assert aligned.family_of("diga-vlm") == aligned.family_of("diga-vlm:4bit")
    assert aligned.family_of("diga-cell") == "diga-cell"


def test_unitprep_uses_pin_from_reading_and_surfaces_suite_disagreements(monkeypatch, tmp_path):
    from diga import unitprep

    slug = _init_pdf_book(tmp_path, monkeypatch, "up-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [50.0, 100.0, 200.0, 120.0], "c01": [300.0, 100.0, 380.0, 120.0]},
        },
        {
            "id": "r002",
            "cells": {"label": "Italy", "c01": "5678"},
            "cell_boxes": {"label": [50.0, 130.0, 200.0, 150.0], "c01": [300.0, 130.0, 380.0, 150.0]},
        },
    ]
    method = {
        "reader": "diga-suite:4bit",
        "boxes_reliable": True,
        "verified_by": {"r001/c01": "both_families_agree", "r002/c01": "disputed_kept_vlm"},
        "confidence": {"r001/c01": 0.96, "r002/c01": 0.58},
        "disagreements": [
            {"row_id": "r002", "col_id": "c01", "vlm": "5678", "cell": "5679", "chosen": "5678", "how": "disputed_kept_vlm", "cell_conf": 0.85}
        ],
    }
    el.add_reading("table", cols, rows, method, "tester")

    # Ensure pin_element is NOT called when reading has cell_boxes
    called_pin_el = []
    monkeypatch.setattr(pin, "pin_element", lambda *a, **k: called_pin_el.append(1))
    stats = unitprep._pin_and_meta_pages(slug, [1], [], "tester")
    assert stats[1]["pinned"] == 1
    assert called_pin_el == []
    assert pin.load(el) is not None

    # Disputed figure cell appears in _collect_eye_cells
    eye = unitprep._collect_eye_cells(slug, 1, [el], [])
    assert f"{slug}/p1/t1/r002/c01" in eye
    assert f"{slug}/p1/t1/r001/c01" not in eye

    # CLI `pin REF --from-reading` (without --fit) writes pin.json directly with zero pinbox event bloat
    el2 = Element(lib.Ref(slug, 1, "t2"))
    el2.add_reading("table", cols, rows, method, "tester")
    assert not pin.sidecar_path(el2).exists()
    ev_before = len(el2.events())
    assert cli.main(["pin", f"{slug}/p1/t2", "--from-reading"]) == 0
    assert len(el2.events()) == ev_before
    assert pin.sidecar_path(el2).is_file()
    side2 = pin.load(el2)
    assert side2 is not None and not side2["stale"]
    by_rc2 = {(c["row"], c["col"]): c for c in side2["cells"]}
    assert by_rc2[("r001", "c01")]["status"] == "traced"
    assert by_rc2[("r002", "c01")]["status"] == "near"
    assert by_rc2[("r002", "c01")]["engines"] == ["diga-cell"]


def test_refresh_header_succeeds_with_diga_suite_engines_and_rapid_words(monkeypatch, tmp_path):
    """pin.refresh_header must filter non-OCR engines (e.g. 'diga-suite') so RapidOCR words trace headers."""
    from diga import words

    slug = _init_pdf_book(tmp_path, monkeypatch, "hdr-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [60.0, 200.0, 180.0, 214.0], "c01": [280.0, 200.0, 340.0, 214.0]},
        },
        {
            "id": "r002",
            "cells": {"label": "Spain", "c01": "5678"},
            "cell_boxes": {"label": [60.0, 220.0, 180.0, 234.0], "c01": [280.0, 220.0, 340.0, 234.0]},
        },
    ]
    el.add_reading(
        "table",
        cols,
        rows,
        {"reader": "diga-suite:4bit", "boxes_reliable": True, "verified_by": {"r001/c01": "both_families_agree", "r002/c01": "both_families_agree"}},
        "tester",
    )
    el.set_header(
        [{"cols": ["label"], "levels": [1, 1], "text": "Country"}, {"cols": ["c01"], "levels": [1, 1], "text": "1850"}],
        "tester",
        reason="record printed header",
    )
    # Write a real rapid-only words.json on disk so words.tokens() exercises its exact engine filter
    wdir = lib.cache_dir(slug) / "words"
    wdir.mkdir(parents=True, exist_ok=True)
    lib.write_json(
        wdir / "p0001.json",
        {
            "dpi": 300,
            "engines": {
                "rapid": {
                    "tokens": [
                        ["Country", 60.0, 170.0, 150.0, 182.0, 0.96],
                        ["1850", 285.0, 170.0, 335.0, 182.0, 0.96],
                        ["France", 60.0, 200.0, 140.0, 212.0, 0.96],
                        ["1234", 285.0, 200.0, 335.0, 212.0, 0.96],
                        ["Spain", 60.0, 220.0, 130.0, 232.0, 0.96],
                        ["5678", 285.0, 220.0, 335.0, 232.0, 0.96],
                    ]
                }
            },
        },
    )
    words._TOKENS.clear()
    side = pin.pin_from_reading(el, by="tester")
    assert side["engines"] == ["diga-suite"]
    # Clear header in sidecar and confirm refresh_header re-traces it using rapid words despite engines=['diga-suite']
    raw = lib.read_json(pin.sidecar_path(el))
    raw["header"] = []
    lib.write_json(pin.sidecar_path(el), raw)
    head = pin.refresh_header(el)
    assert len(head) == 2
    assert {h["text"] for h in head} == {"Country", "1850"}
    reloaded = pin.load(el)
    assert len(reloaded["header"]) == 2


def test_plain_cmd_pin_uses_pin_from_reading_when_has_cell_boxes(monkeypatch, tmp_path):
    """Plain `dig-a pin REF` uses pin_from_reading (no OCR, no pin_element) when reading has cell_boxes."""
    slug = _init_pdf_book(tmp_path, monkeypatch, "plain-pin-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]
    tilted_poly = [[300.0, 102.0], [380.0, 100.0], [382.0, 120.0], [302.0, 122.0]]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [50.0, 100.0, 200.0, 120.0], "c01": [300.0, 100.0, 382.0, 122.0]},
            "cell_polys": {"c01": tilted_poly},
        },
        {
            "id": "r002",
            "cells": {"label": "Italy", "c01": "5678"},
            "cell_boxes": {"label": [50.0, 130.0, 200.0, 150.0], "c01": [300.0, 130.0, 380.0, 150.0]},
        },
    ]
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "boxes_reliable": True,
            "verified_by": {"r001/c01": "both_families_agree", "r002/c01": "both_families_agree"},
        },
        "tester",
    )

    ocr_called = []
    pin_el_called = []
    monkeypatch.setattr(cli, "cmd_ocr", lambda *a, **k: ocr_called.append(1))
    monkeypatch.setattr(pin, "pin_element", lambda *a, **k: pin_el_called.append(1))

    assert cli.main(["pin", f"{slug}/p1/t1"]) == 0
    assert ocr_called == []
    assert pin_el_called == []
    side = pin.load(el)
    assert side is not None and not side["stale"]
    by_rc = {(c["row"], c["col"]): c for c in side["cells"]}
    assert by_rc[("r001", "c01")]["how"] == "reading"
    assert by_rc[("r001", "c01")]["poly"] == tilted_poly
    assert by_rc[("r001", "c01")]["status"] == "traced"


def test_pin_from_reading_unverified_carry_placement_and_guards(monkeypatch, tmp_path):
    """Verify P0-3, P0-5, P1-4, P1-5, P1-8, P1-9, P2-2 contracts end-to-end."""
    from diga import crossread, unitprep, words

    assert "zoom_confirmed_vlm" not in pin.VERIFIED_BY_FIRSTLOOK
    assert {"both_families_agree", "sum_and_cell", "zoom_confirmed_cell"} == pin.VERIFIED_BY_FIRSTLOOK
    assert "sum_and_zoom" in pin.VERIFIED_BY_TRACED
    assert "zoom_confirmed_key" in pin.VERIFIED_BY_TRACED

    slug = _init_pdf_book(tmp_path, monkeypatch, "guard-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}, {"id": "c02", "name": "1851"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234", "c02": ""},
            "cell_boxes": {"label": [50.0, 100.0, 180.0, 120.0], "c01": [280.0, 100.0, 350.0, 120.0]},
        },
        {
            "id": "r002",
            "cells": {"label": "Spain", "c01": "5678", "c02": "9012"},
            "cell_boxes": {
                "label": [50.0, 130.0, 180.0, 150.0],
                "c01": [280.0, 130.0, 350.0, 150.0],
                "c02": [420.0, 130.0, 490.0, 150.0],
            },
        },
    ]
    # Unverified diga-vlm reading (boxes_reliable=False, no disagreements): must NOT emit status="near" with token=None
    el.add_reading(
        "table",
        cols,
        rows,
        {"reader": "diga-vlm:4bit", "boxes_reliable": False, "verified_by": {"r001/c01": "vlm_only"}},
        "tester",
    )
    side = pin.pin_from_reading(el, by="tester")
    by_rc = {(c["row"], c["col"]): c for c in side["cells"]}
    assert by_rc[("r001", "c01")]["status"] == "traced"
    assert by_rc[("r001", "c01")].get("token") is None
    assert by_rc[("r001", "c02")]["status"] == "blank"
    assert by_rc[("r001", "c02")]["how"] == "grid"

    # crossread.cell_box resolves interpolated blank grid slot cleanly
    bx, how_s = crossread.cell_box(el, el.state(), "r001", "c02")
    assert bx is not None and bx[2] > bx[0] and bx[3] > bx[1]
    assert "grid" in how_s

    # auto_box works on how="reading" tables
    abox = pin.auto_box(side, "r001", "c02", el.state())
    assert len(abox) == 4 and abox[2] > abox[0]

    # _carry() must NOT clobber status to "no_token" when no OCR words exist on the page
    el.correct("r001", "c01", "1235", "tester", "fix digit", seen="1235")
    carried = pin.load(el)
    assert carried is not None and not carried["stale"]
    c_rc = {(c["row"], c["col"]): c for c in carried["cells"]}
    assert c_rc[("r001", "c01")]["status"] == "traced"

    # placement() still counts how="reading" as boxed even if status=="no_token"
    raw = lib.read_json(pin.sidecar_path(el))
    for cell in raw["cells"]:
        if cell["row"] == "r001" and cell["col"] == "c01":
            cell["status"] = "no_token"
    lib.write_json(pin.sidecar_path(el), raw)
    pl = pin.placement(el)
    assert "r001/c01" not in pl["missing"]

    # unitprep falls back to pin_element when boxes_reliable=False and OCR words exist
    pin.sidecar_path(el).unlink()
    called_pin_el = []
    monkeypatch.setattr(words, "load_words", lambda s, p: {"engines": {"rapid": {"tokens": []}}})
    monkeypatch.setattr(pin, "pin_element", lambda *a, **k: called_pin_el.append(1))
    unitprep._pin_and_meta_pages(slug, [1], [], "tester")
    assert called_pin_el == [1]

    # P2-2: number_columns remaps both col_id and non-int col independently
    nc_cols = [{"id": "pays", "name": "Pays"}, {"id": "y1850", "name": "1850"}]
    nc_rows = [{"id": "r001", "cells": {"pays": "France", "y1850": "100"}}]
    nc_method = {"disagreements": [{"row": 0, "col": "y1850", "col_id": "y1850", "vlm": "100", "cell": "101"}]}
    cli.number_columns(nc_cols, nc_rows, nc_method)
    assert nc_method["disagreements"][0]["col"] == "c01"
    assert nc_method["disagreements"][0]["col_id"] == "c01"

    # P1-9: _reread_bands --second blocks diga-suite against diga-suite:4bit (same family)
    with pytest.raises(lib.DigaError, match="same family"):
        cli._reread_bands(el, "diga-suite:4bit", None, "tester", None, [0, 0, 1000, 1000], 5, 1, second="diga-suite")


def test_unitprep_custom_reader_times_cap_timeout_and_paddle_guard(monkeypatch, tmp_path):
    """unitprep caps times=1, increases custom table timeout to 420s, and guards paddle skipping."""
    from diga import readers, unitprep, words

    slug = _init_pdf_book(tmp_path, monkeypatch, "up-guard-book")
    sdir = lib.source_dir(slug)
    (sdir / "hint.txt").write_text("Return columns label, c01.\n", encoding="utf-8")
    (sdir / "harness.toml").write_text(
        '[method]\nreadings = 2\n\n[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n',
        encoding="utf-8",
    )

    # 1. _pre_read_one timeout: 420s for custom local table, 210s for cloud vlm table
    seen_timeouts: list[tuple[list[str], int]] = []

    def _fake_run_diga(run, argv, by=None, timeout=600, extra_env=None):
        seen_timeouts.append((list(argv), int(timeout)))
        return 0, "ok"

    monkeypatch.setattr(unitprep, "_run_diga", _fake_run_diga)
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    unitprep._pre_read_one({"id": "r1"}, slug, 1, "t1", "table", sdir / "hint.txt", 1, False, False, None, "prep")
    assert seen_timeouts[-1][1] == 420

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "vlm")
    unitprep._pre_read_one({"id": "r1"}, slug, 1, "t1", "table", sdir / "hint.txt", 1, False, False, None, "prep")
    assert seen_timeouts[-1][1] == 210

    # 2. run_unit_prep caps times=1 for custom_default even when [method] readings = 2,
    #    and never drops paddle when paddle is the book's only configured OCR engine.
    paddle_runs: list[list[int]] = []
    rapid_runs: list[list[int]] = []
    pre_read_calls: list[tuple] = []

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(words, "book_engines", lambda s: ["paddle"])
    monkeypatch.setattr(words, "engine_missing", lambda en, s: False)
    monkeypatch.setattr(words, "run_paddle_words", lambda s, ps, dpi: paddle_runs.append(list(ps)) or list(ps))
    monkeypatch.setattr(words, "run_rapid_words", lambda s, ps, dpi, w: rapid_runs.append(list(ps)) or list(ps))
    monkeypatch.setattr(words, "refit_page", lambda s, p: None)
    monkeypatch.setattr(
        unitprep,
        "_pre_read_one",
        lambda run, s, p, nm, kind, hint, times, *a, **k: pre_read_calls.append((p, nm, times)) or {"ref": f"{s}/p{p}/{nm}", "rc": 0},
    )
    monkeypatch.setattr(unitprep, "_pin_and_meta_pages", lambda s, ps, mp, by: {p: {"pinned": 0, "named": [], "parted": []} for p in ps})
    monkeypatch.setattr(unitprep, "_check_and_settle_page", lambda s, p, by, run: ({"checked": 0, "settled": 0, "first_looked": 0, "sec": 0.0}, [], []))
    monkeypatch.setattr(unitprep, "_packet_for_page", lambda *a, **k: {"page": 1, "problems": 0, "failing_sums": 0, "packet": "", "images": [], "errors": [], "sec": 0.0})

    rdir = tmp_path / "run1"
    rdir.mkdir()
    unitprep.run_unit_prep(
        {"id": "r1", "slug": slug, "unit": "u1", "dir": str(rdir)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert paddle_runs == [[1]], "Must never drop paddle when it is the book's only configured OCR engine!"
    assert pre_read_calls == [(1, "t1", 1)], "custom_default must cap pre-read times to 1 unless [prep] overrides!"

    # 3. With both paddle and rapid configured and all unit tables pre-read via custom reader, paddle IS skipped
    paddle_runs.clear()
    rapid_runs.clear()
    pre_read_calls.clear()
    monkeypatch.setattr(words, "book_engines", lambda s: ["paddle", "rapid"])
    (sdir / "harness.toml").write_text(
        '[method]\nreadings = 2\n\n[prep]\nreadings = 2\n\n[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n',
        encoding="utf-8",
    )
    unitprep.run_unit_prep(
        {"id": "r2", "slug": slug, "unit": "u1", "dir": str(rdir)},
        cfg={"unit_prep": {"enabled": True, "pre_read": True, "pre_first_look": False, "pre_sheets": False}},
    )
    assert paddle_runs == [], "Paddle must be skipped when rapid remains and all unit tables use custom reader!"
    assert rapid_runs == [[1]]
    assert pre_read_calls == [(1, "t1", 2)], "Explicit [prep] readings override must be respected!"


def test_cmd_stream_checks_relay_for_explicit_cloud_vlm_witness_when_default_is_custom(monkeypatch, tmp_path):
    """cmd_stream must pass explicit reader=r to relay.need_up for cloud vlm tasks even when default_reader is custom."""
    from diga import readers, relay, stream as S

    slug = _init_pdf_book(tmp_path, monkeypatch, "stream-book")
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(S, "load", lambda sl, sp=None: [{"pages": [1], "reader": "diga-suite:4bit"}])
    monkeypatch.setattr(
        S,
        "todo",
        lambda sl, entries, pages=None: [
            {"page": 1, "reader": "diga-suite:4bit", "need": 1, "role": "base", "doubts": True},
            {"page": 1, "reader": "vlm:csic", "need": 1, "role": "witness", "doubts": True},
            {"page": 2, "reader": "vlm", "need": 1, "role": "witness", "doubts": True},
            {"page": 3, "reader": "vlm", "need": 1, "role": "witness", "doubts": True},
        ],
    )
    monkeypatch.setattr(S, "run", lambda *a, **k: {"done": 0, "secs": 0, "failed": 0})

    # 1. Verify relay.need_up is called with each unique cloud vlm reader explicitly (never reader=None)
    seen_need_up: list[tuple[str, str | None]] = []
    monkeypatch.setattr(relay, "need_up", lambda what, *, reader=None: seen_need_up.append((what, reader)))
    ns = cli._parse(["stream", slug])
    cli.cmd_stream(ns)
    assert seen_need_up == [(f"dig-a stream {slug}", "vlm"), (f"dig-a stream {slug}", "vlm:csic")]

    # 2. With real relay.need_up and relay down, cmd_stream MUST refuse despite default_reader == diga-suite:4bit
    monkeypatch.undo()
    run2_dir = tmp_path / "run2"
    run2_dir.mkdir()
    slug2 = _init_pdf_book(run2_dir, monkeypatch, "stream-book-down")
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(S, "load", lambda sl, sp=None: [{"pages": [1], "reader": "diga-suite:4bit"}])
    monkeypatch.setattr(
        S,
        "todo",
        lambda sl, entries, pages=None: [
            {"page": 1, "reader": "diga-suite:4bit", "need": 1, "role": "base", "doubts": True},
            {"page": 1, "reader": "vlm", "need": 1, "role": "witness", "doubts": True},
        ],
    )
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: None)
    with pytest.raises(lib.DigaError, match="relay is not running"):
        cli.cmd_stream(cli._parse(["stream", slug2]))

    # 3. With only custom local tasks (no cloud vlm), relay.need_up is not called and stream proceeds even with relay down
    called_run = []
    monkeypatch.setattr(
        S,
        "todo",
        lambda sl, entries, pages=None: [{"page": 1, "reader": "diga-suite:4bit", "need": 1, "role": "base", "doubts": True}],
    )
    monkeypatch.setattr(S, "run", lambda *a, **k: called_run.append(1) or {"done": 1, "secs": 1, "failed": 0})
    cli.cmd_stream(cli._parse(["stream", slug2]))
    assert called_run == [1]


def test_blocks_make_tables_and_adopt_fall_back_to_default_reader(monkeypatch, tmp_path):
    """_read_blocks and cmd_adopt pass readers.default_reader('table') to blocks.make_tables when reader is not explicit."""
    from diga import blocks, readers
    from diga.models import diga_bridge

    slug = _init_pdf_book(tmp_path, monkeypatch, "blk-book")
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(
        diga_bridge,
        "read_element",
        lambda reader, sl, pg, kind, box=None, hint=None, **kw: (
            [{"id": "text", "name": "text"}],
            [{"id": "r001", "cells": {"text": "Intro text."}, "box": [50.0, 50.0, 900.0, 120.0]}],
            {"reader": reader, "family": "diga-vlm", "model": f"{reader}-v1"},
            "",
        ),
    )
    monkeypatch.setattr(
        readers,
        "_ask",
        lambda image, prompt, max_tokens=16000: (
            {
                "blocks": [
                    {"role": "paragraph", "text": "Intro text.", "box_2d": [50, 50, 120, 900]},
                    {"role": "table", "text": "Table 1", "box_2d": [200, 50, 500, 900]},
                ],
                "figures": [],
                "notes": "",
            },
            {"model": "fake-vlm", "usage": None},
        ),
    )

    make_calls: list[str] = []
    monkeypatch.setattr(blocks, "make_tables", lambda el, rdr, by, say=print: make_calls.append(rdr) or [])

    # 1. No --reader -> blocks.make_tables gets default_reader("table") ("diga-suite:4bit")
    assert cli.main(["read", f"{slug}/p1", "--as", "text", "--blocks"]) == 0
    assert make_calls == ["diga-suite:4bit"]

    # 2. Explicit --reader vlm -> blocks.make_tables respects explicit "vlm"
    assert cli.main(["read", f"{slug}/p1", "--as", "text2", "--blocks", "--reader", "vlm"]) == 0
    assert make_calls == ["diga-suite:4bit", "vlm"]

    # 3. cmd_adopt on a blocks reading without reader_spec -> falls back to default_reader("table")
    assert cli.main(["reread", f"{slug}/p1/text", "--blocks"]) == 0
    el = Element(lib.Ref(slug, 1, "text"))
    latest_rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    make_calls.clear()
    assert cli.main(["adopt", f"{slug}/p1/text", latest_rid, "--reason", "second look"]) == 0
    assert make_calls == ["diga-suite:4bit"]


def test_benchmark_and_reading_trial_custom_default_and_reader_flag(monkeypatch, tmp_path):
    """_bench_read, benchmark_signature, _bench_baseline_sig, and reading-trial --reader support custom readers cleanly."""
    from diga import readers

    slug = _init_pdf_book(tmp_path, monkeypatch, "bench-book")
    el = Element(lib.Ref(slug, 1, "t1"))
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]
    rows = [{"id": "r001", "cells": {"label": "France", "c01": "1234"}}, {"id": "r002", "cells": {"label": "Spain", "c01": "5678"}}]
    el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit", "model": "DigaSuite 4-bit"}, "tester")

    sdir = lib.source_dir(slug)
    (sdir / "harness.toml").write_text(
        '[benchmark]\nelements = ["p1/t1"]\nrepeat = 1\n\n[[unit]]\nid = "u1"\nelement = "t1"\npages = [1]\n',
        encoding="utf-8",
    )

    # 1. Signatures distinguish vlm vs diga-suite:4bit vs diga-vlm:4bit
    cfg = {"elements": ["p1/t1"], "repeat": 1}
    st = el.state()
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "vlm")
    sig_vlm = cli.benchmark_signature(slug, cfg)
    bsig_vlm = cli._bench_baseline_sig(slug, "p1/t1", st, None, None)

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    sig_suite = cli.benchmark_signature(slug, cfg)
    bsig_suite = cli._bench_baseline_sig(slug, "p1/t1", st, None, None)

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-vlm:4bit")
    sig_dvlm = cli.benchmark_signature(slug, cfg)
    bsig_dvlm = cli._bench_baseline_sig(slug, "p1/t1", st, None, None)

    assert len({sig_vlm, sig_suite, sig_dvlm}) == 3
    assert len({bsig_vlm, bsig_suite, bsig_dvlm}) == 3

    # 2. reading-trial --reader compares baseline (default_reader) vs explicit trial reader
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    called_readers: list[str] = []

    def _fake_read(reader, sl, page, kind, box=None, hint=None, rotate=0):
        called_readers.append(reader)
        val1 = "1234" if reader == "diga-vlm:4bit" else "1239"
        return (
            cols,
            [{"id": "r001", "cells": {"label": "France", "c01": val1}}, {"id": "r002", "cells": {"label": "Spain", "c01": "5678"}}],
            {"reader": reader},
            None,
        )

    monkeypatch.setattr(readers, "read", _fake_read)
    assert cli.main(["reading-trial", slug, "--change", "compare diga-vlm", "--reader", "diga-vlm:4bit"]) == 0
    assert "diga-suite:4bit" in called_readers
    assert "diga-vlm:4bit" in called_readers
    rec = lib.read_jsonl(sdir / "benchmark.jsonl")[-1]
    assert rec["trial"] is True
    assert rec["options"]["reader"] == "diga-vlm:4bit"

    # 3. READER help text mentions custom models
    text_sp = cli.parser()._subparsers._group_actions[0].choices["text"]
    reader_help = next(act.help for act in text_sp._actions if act.dest == "reader")
    assert "diga-suite:4bit" in reader_help and "diga-vlm:4bit" in reader_help


def test_viewer_js_handles_custom_readers_paint_and_labels():
    """Viewer JS recognizes diga-suite[:4bit] and diga-vlm[:4bit] for paint, timeline, history cards, and labels."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node is required to execute viewer JS checks"
    page_root = Path(__file__).resolve().parents[1] / "src" / "diga" / "viewer_page"

    script = r"""
const fs = require('fs'), vm = require('vm'), path = require('path');
const root = process.argv[1];
const parts = fs.readFileSync(path.join(root, 'parts.txt'), 'utf8').split('\n').map(s => s.trim()).filter(s => s.endsWith('.js'));
const stub = () => new Proxy(function(){}, {
  get: (t, k) => k === Symbol.toPrimitive ? (() => '') : k === 'length' ? 0 : k === Symbol.iterator ? function*(){} : stub(),
  apply: () => stub(), construct: () => stub(), set: () => true
});
const ctx = {
  console, setTimeout: () => 0, setInterval: () => 0, clearTimeout: () => 0, requestAnimationFrame: () => 0,
  fetch: () => new Promise(() => {}), document: stub(), window: stub(), navigator: stub(),
  localStorage: { getItem: () => null, setItem: () => {} }, sessionStorage: { getItem: () => null, setItem: () => {} },
  location: { hash: '', search: '', pathname: '/' }, history: stub(),
  matchMedia: () => ({ matches: false, addEventListener(){}, addListener(){} }),
  ResizeObserver: function(){ return stub(); }, MutationObserver: function(){ return stub(); },
  IntersectionObserver: function(){ return stub(); }, getComputedStyle: () => stub(),
  innerWidth: 1400, innerHeight: 900, addEventListener(){}, EventSource: function(){ return stub(); },
  Image: function(){ return stub(); }, URL, URLSearchParams, performance: { now: () => 0 }
};
ctx.globalThis = ctx;
vm.createContext(ctx);
const src = parts.map(p => fs.readFileSync(path.join(root, p), 'utf8')).join('\n');
vm.runInContext(src, ctx, { filename: 'viewer.js' });

const check = vm.runInContext(`(() => {
  // 1. Helpers
  const helpers = {
    vlm: [isVlmReader('vlm'), vlmLabel('vlm')],
    suite4: [isVlmReader('diga-suite:4bit'), vlmLabel('diga-suite:4bit')],
    suite: [isVlmReader('diga-suite'), vlmLabel('diga-suite')],
    dvlm4: [isVlmReader('diga-vlm:4bit'), vlmLabel('diga-vlm:4bit')],
    dvlm: [isVlmReader('diga-vlm'), vlmLabel('diga-vlm')],
    imp: [isVlmReader('import'), vlmLabel('import')],
  };

  // 2. 16-timeline.js: tlPaintOf and tlOther
  const elSuite = {
    base: { id: 'diga-suite-4bit-11223344', reader: 'diga-suite:4bit' },
    columns: [{ id: 'label', name: 'Country' }, { id: 'c01', name: '1850' }],
    rows: [{ id: 'r001', cells: { label: 'France', c01: '1234' } }],
    readings: [{ id: 'diga-suite-4bit-11223344', reader: 'diga-suite:4bit', is_base: true }],
    corrected: {},
  };
  const paintSuite = Object.fromEntries(tlPaintOf(elSuite));

  const elImpWithSuite = {
    base: { id: 'import-aaaa1111', reader: 'import' },
    columns: [{ id: 'label', name: 'Country' }, { id: 'c01', name: '1850' }, { id: 'c02', name: '1851' }],
    rows: [{ id: 'r001', cells: { label: 'France', c01: '1234', c02: '5678' } }],
    readings: [
      { id: 'import-aaaa1111', reader: 'import', is_base: true },
      { id: 'diga-vlm-4bit-bbbb2222', reader: 'diga-vlm:4bit', is_base: false, distance: { rows_in: ['r001'], cols_in: ['c01', 'c02'], differ: { 'r001|c02': '5679' } } }
    ],
    corrected: {},
  };
  const paintImp = Object.fromEntries(tlPaintOf(elImpWithSuite));
  const otherSuite = tlOther({ kind: 'issue', text: 'reading diga-suite-4bit-11223344 differs' });
  const otherDvlm = tlOther({ kind: 'issue', text: 'reading diga-vlm-4bit-bbbb2222 differs' });

  // 3. 23-history.js: readerOf & readingCard
  const rSuite = readerOf({ reader: 'diga-suite:4bit', model: 'DigaSuite 4-bit' });
  const rDvlm = readerOf({ reader: 'diga-vlm:4bit', model: 'DigaVLM 4-bit' });
  const rSuitePlain = readerOf({ reader: 'diga-suite', model: '' });
  const cardSuite = readingCard(elSuite, { id: 'diga-suite-4bit-11223344', reader: 'diga-suite:4bit', model: 'DigaSuite 4-bit', is_base: true, by: 'agent', made: '2026-12-13 10:00', rows: 1, cols: 2, distance: { cells: 0, dropped: 0, added: 0, filled: 1, rows: 1 } }, { adopted: new Set() });

  // 4. 15-ocr-figures.js: settledShort & settledSay
  const sShortSuite = settledShort({ settled: { how: 'reading', reader: 'diga-suite:4bit' } });
  const sShortDvlm = settledShort({ settled: { how: 'reading', reader: 'diga-vlm:4bit' } });
  const sSaySuite = settledSay({ settled: { how: 'reading', reader: 'diga-suite:4bit', model: 'DigaSuite 4-bit' } });
  const sSayDvlm = settledSay({ settled: { how: 'reading', reader: 'diga-vlm:4bit', model: '' } });

  // 5. 31-history-modal.js: hxReadTitle, hxBase, hxExplain, hxReadingWord, hxStages, hxCellStory
  HX.steps = [{ kind: 'reading', reading: 'diga-suite-4bit-11223344', reader: 'diga-suite:4bit', read: { nth: 1, role: 'table', rows: 1, cols: 2 } }];
  HX.now = elSuite;
  HX.el = elSuite;
  const hTitle = hxReadTitle(HX.steps[0]);
  const hBase = hxBase(elSuite);
  const hExplain = hxExplain(HX.steps[0], { steps: HX.steps }, new Map());
  const hWord = hxReadingWord(elSuite, 'diga-suite-4bit-11223344');
  hxStages(elSuite);
  const hFirstWho = HX.firstWho;
  const hStory = hxCellStory({ ...elSuite, readings: [{ id: 'diga-suite-4bit-11223344', reader: 'diga-suite:4bit', is_base: true, distance: { rows_in: ['r001'], cols_in: ['c01'], differ: {} } }] }, 'r001|c01');

  // 6. 03-cell-card.js: slidSays
  const slidHtml = slidSays([], [{ reading: 'diga-suite-4bit-11223344', shift: 1, text: '1234' }], '1234', r => vlmLabel(r.reader));

  return { helpers, paintSuite, paintImp, otherSuite, otherDvlm, rSuite, rDvlm, rSuitePlain, cardSuite, sShortSuite, sShortDvlm, sSaySuite, sSayDvlm, hTitle, hBase, hExplain, hWord, hFirstWho, hStory, slidHtml };
})()`, ctx);

console.log(JSON.stringify(check));
"""
    res = subprocess.run([node, "-e", script, str(page_root)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"node failed:\nstdout={res.stdout}\nstderr={res.stderr}"
    data = json.loads(res.stdout)

    assert data["helpers"]["vlm"] == [True, "the vision model"]
    assert data["helpers"]["suite4"] == [True, "dig-a suite"]
    assert data["helpers"]["suite"] == [True, "dig-a suite"]
    assert data["helpers"]["dvlm4"] == [True, "dig-a VLM"]
    assert data["helpers"]["dvlm"] == [True, "dig-a VLM"]
    assert data["helpers"]["imp"] == [False, ""]

    assert data["paintSuite"]["r001|c01"] == "vlm"
    assert data["paintImp"]["r001|c01"] == "agree"
    assert data["paintImp"]["r001|c02"] == "over"
    assert data["otherSuite"] == {"id": "diga-suite-4bit-11223344", "show": "side"}
    assert data["otherDvlm"] == {"id": "diga-vlm-4bit-bbbb2222", "show": "side"}

    assert data["rSuite"] == {"i": "eye", "t": "dig-a suite", "c": "var(--k-read)", "w": "Read by dig-a suite (DigaSuite 4-bit)"}
    assert data["rDvlm"] == {"i": "eye", "t": "dig-a VLM", "c": "var(--k-read)", "w": "Read by dig-a VLM (DigaVLM 4-bit)"}
    assert data["rSuitePlain"] == {"i": "eye", "t": "dig-a suite", "c": "var(--k-read)", "w": "Read by dig-a suite"}
    assert "var(--k-read)" in data["cardSuite"] and "dig-a suite" in data["cardSuite"]

    assert data["sShortSuite"] == "dig-a suite"
    assert data["sShortDvlm"] == "dig-a VLM"
    assert data["sSaySuite"] == "read by dig-a suite DigaSuite 4-bit"
    assert data["sSayDvlm"] == "read by dig-a VLM"

    assert "by dig-a suite" in data["hTitle"]
    assert "dig-a suite&#39;s reading" in data["hBase"] or "dig-a suite's reading" in data["hBase"]
    assert "dig-a suite read" in data["hExplain"]
    assert "dig-a suite's reading" in data["hWord"]
    assert data["hFirstWho"] == "dig-a suite"
    assert "dig-a suite" in data["hStory"]
    assert "Dig-a suite set this line" in data["slidHtml"]




