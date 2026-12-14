"""Non-torch tests for DigaCellNet integration in reconcile.py and charconf.py."""
from __future__ import annotations

import json
import sys

import pymupdf
import pytest

from diga import aligned, boxrules, charconf, cli, crossread, firstlook, glyphs, lib, pin, reconcile, viewer
from diga.element import Element
from diga.models import diga_bridge

COLS = [
    {"id": "pays", "name": "PAYS DE PROVENANCE"},
    {"id": "1867", "name": "1867"},
    {"id": "1868", "name": "1868"},
    {"id": "1869", "name": "1869"},
]
PRINT = [
    ("Portugal", "57,353", "79,125", "58,071"),
    ("Espagne", "10,340", "28,811", "3,823"),
    ("Saint-Pierre et pêche", "52,974", "60,645", "72,885"),
    ("Autres pays", "11,004", "25,571", "10,236"),
    ("Quantités", "131,671", "194,152", "145,015"),
]
MISREAD = {(1, "1867"): "10,310"}


def _rows(misread: dict) -> list[dict]:
    return [
        {
            "id": f"r{k + 1:03d}",
            "cells": {
                "pays": p,
                "1867": misread.get((k, "1867"), a),
                "1868": misread.get((k, "1868"), b),
                "1869": misread.get((k, "1869"), c),
            },
        }
        for k, (p, a, b, c) in enumerate(PRINT)
    ]


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: {})
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    def make(misread=MISREAD, reader: str = "vlm", n_readings: int = 3, extra_method: dict | None = None):
        el = Element(lib.Ref("book", 1, "table"))
        for k in range(n_readings):
            rows = _rows(misread)
            rows[3]["cells"]["pays"] += "." * k
            method = {"reader": reader, "model": "test"}
            if extra_method and k == 0:
                method.update(extra_method)
            el.add_reading("table", COLS, rows, method, "reader")
        el.set_role("r005", "total", "test")
        aligned._CELLS.clear()
        aligned._ALIGNED.clear()
        return el

    return make


def _write_diga_cell_cache(el: Element, version: int | None, cells: dict) -> None:
    path = lib.cache_dir(el.ref.slug) / "diga_cell" / f"p{el.ref.page:04d}_{el.ref.element}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    key = {"pin_mtime": 0, "boxes_hash": "0" * 16, "dpi": 300, "min_flag_conf": 0.78}
    if version is not None:
        key["version"] = version
    payload = {
        "schema": 1,
        "key": key,
        "result": {
            "ref": str(el.ref),
            "n_checked": len(cells),
            "cells": cells,
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_reconcile_loads_cached_diga_cell_sidecar_as_independent_family(book):
    el = book()
    st = el.state()
    assert reconcile.plan(el)["proposals"] == []

    _write_diga_cell_cache(
        el,
        st["version"],
        {
            "r001/pays": {"row": "r001", "col": "pays", "diga_cell": "Portugal", "confidence": 0.99},
            "r002/1867": {"row": "r002", "col": "1867", "diga_cell": "10,340", "confidence": 0.94},
            "r003/1867": {"row": "r003", "col": "1867", "diga_cell": "52,979", "confidence": 0.61},
        },
    )

    P = reconcile.plan(el)
    srcs = P["sources"]
    assert ("diga-cell", "DigaCellNet on the cell crop", "10,340") in srcs[("r002", "1867")]
    assert ("r001", "pays") not in srcs
    assert not any(f == "diga-cell" for f, _w, _v in srcs.get(("r003", "1867"), []))

    fix = P["proposals"]
    assert [(x["row"], x["col"], x["now"], x["value"], x["grade"]) for x in fix] == [
        ("r002", "1867", "10,310", "10,340", "plain")
    ]
    assert fix[0]["families"] == ["diga-cell"]
    assert "diga-vlm" not in fix[0]["families"] and aligned.VISION not in fix[0]["families"]
    assert el.state()["rows"]["r002"]["1867"] == "10,310"  # read-only evidence: never auto-mutates

    done, _ = reconcile.accept(el, "plain", by="test")
    assert len(done) == 1
    assert el.state()["rows"]["r002"]["1867"] == "10,340"
    ev = [e for e in el.events() if e["event"] == "correct"][-1]
    assert ev["evidence"]["basis"] == "reconciled"
    assert ev["evidence"]["families"] == ["diga-cell"]
    assert "torch" not in sys.modules


def test_reconcile_ignores_stale_diga_cell_cache_version(book):
    el = book()
    st = el.state()
    cells = {"r002/1867": {"row": "r002", "col": "1867", "diga_cell": "10,340", "confidence": 0.96}}

    for bad_ver in (st["version"] - 1, st["version"] + 1, None):
        _write_diga_cell_cache(el, bad_ver, cells)
        P = reconcile.plan(el)
        assert not any(f == "diga-cell" for xs in P["sources"].values() for f, _w, _v in xs)
        assert P["proposals"] == []


def test_reconcile_diga_cell_is_evidence_only_without_sum_closure(book):
    el = book()
    st = el.state()
    _write_diga_cell_cache(
        el,
        st["version"],
        {"r002/1867": {"row": "r002", "col": "1867", "diga_cell": "10,399", "confidence": 0.95}},
    )
    P = reconcile.plan(el)
    assert P["proposals"] == []
    assert "10,399" in P["differs"][("r002", "1867")]
    assert el.state()["rows"]["r002"]["1867"] == "10,310"


def test_reconcile_reads_diga_suite_embedded_disagreements(book):
    disagreements = [
        {
            "row": 1,
            "col": 1,
            "row_id": "r002",
            "col_id": "1867",
            "vlm": "10,310",
            "cell": "10,340",
            "chosen": "10,310",
            "how": "disputed_kept_vlm",
            "cell_conf": 0.91,
        },
        {
            "row": 2,
            "col": 1,
            "row_id": "r003",
            "col_id": "1867",
            "vlm": "52,974",
            "cell": "52,979",
            "chosen": "52,974",
            "how": "disputed_kept_vlm",
            "cell_conf": 0.72,
        },
    ]
    el = book(
        reader="diga-suite:4bit",
        n_readings=1,
        extra_method={"disagreements": disagreements, "boxes_reliable": True},
    )
    P = reconcile.plan(el)
    srcs = P["sources"]
    assert any(f == "diga-cell" and v == "10,340" for f, _w, v in srcs.get(("r002", "1867"), []))
    assert not any(f == "diga-multi-family" for xs in srcs.values() for f, _w, _v in xs)
    assert not any(f == "diga-cell" for f, _w, _v in srcs.get(("r003", "1867"), []))
    assert P["families"][aligned.VISION] == 1
    assert len(P["proposals"]) == 1
    prop = P["proposals"][0]
    assert (prop["row"], prop["col"], prop["value"], prop["grade"]) == ("r002", "1867", "10,340", "plain")
    assert prop["against"] == []
    assert prop["families"] == ["diga-cell"]
    assert el.state()["rows"]["r002"]["1867"] == "10,310"

    done, _ = reconcile.accept(el, "plain", by="test")
    assert len(done) == 1
    assert el.state()["rows"]["r002"]["1867"] == "10,340"
    assert reconcile.unheld(el) == []


def test_reconcile_reads_diga_suite_embedded_disagreements_with_int_indices(book):
    disagreements = [
        {
            "row": 1,
            "col": 1,
            "vlm": "10,310",
            "cell": "10,340",
            "chosen": "10,310",
            "how": "disputed_kept_vlm",
            "cell_conf": 0.78,
        }
    ]
    el = book(
        reader="diga-suite:4bit",
        n_readings=1,
        extra_method={"disagreements": disagreements},
    )
    P = reconcile.plan(el)
    assert any(f == "diga-cell" and v == "10,340" for f, _w, v in P["sources"].get(("r002", "1867"), []))
    assert [(x["row"], x["col"], x["value"], x["grade"]) for x in P["proposals"]] == [("r002", "1867", "10,340", "plain")]


def test_reconcile_ignores_diga_suite_disagreements_when_boxes_unreliable(book):
    disagreements = [
        {
            "row_id": "r002",
            "col_id": "1867",
            "vlm": "10,310",
            "cell": "10,340",
            "chosen": "10,310",
            "how": "disputed_kept_vlm",
            "cell_conf": 0.95,
        }
    ]
    el = book(
        reader="diga-suite:4bit",
        n_readings=1,
        extra_method={"disagreements": disagreements, "boxes_reliable": False},
    )
    P = reconcile.plan(el)
    assert not any(f == "diga-cell" for xs in P["sources"].values() for f, _w, _v in xs)
    assert P["proposals"] == []


def test_charconf_maps_mocked_verify_cells_without_torch(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    monkeypatch.delenv("DIGA_CHARCONF_BACKEND", raising=False)
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0

    el = Element(lib.Ref("book", 1, "t7"))
    cols = [{"id": "item", "name": "item"}, {"id": "maize", "name": "maize"}]
    rows = [
        {"id": "r001", "cells": {"item": "North", "maize": "120"}},
        {"id": "r002", "cells": {"item": "South", "maize": "260"}},
        {"id": "r003", "cells": {"item": "East", "maize": "4021"}},
    ]
    el.add_reading("table", cols, rows, {"reader": "vlm", "model": "test"}, "reader")

    side = {
        "stale": False,
        "cells": [
            {"row": "r001", "col": "maize", "box": [100, 100, 140, 112], "token": "120", "conf": 0.99, "engines": ["paddle"]},
            {"row": "r002", "col": "maize", "box": [100, 120, 140, 132], "token": "260", "conf": 0.71, "engines": ["paddle"]},
            {"row": "r003", "col": "maize", "box": [100, 140, 140, 152], "token": "4021", "conf": 0.98, "engines": ["paddle"]},
        ],
    }
    monkeypatch.setattr(pin, "load", lambda el_, st_=None: json.loads(json.dumps(side)))

    mock_verify_result = {
        "ref": "book/p1/t7",
        "n_checked": 3,
        "n_agree": 3,
        "agreement_rate": 1.0,
        "n_flagged": 0,
        "disagreements": [],
        "low_confidence": [],
        "cells": {
            "r001/maize": {
                "row": "r001",
                "col": "maize",
                "table_value": "120",
                "diga_cell": "120",
                "agree": True,
                "confidence": 0.997,
                "min_char_conf": 0.995,
                "char_confs": [0.998, 0.995, 0.999],
                "runner_ups": [["7", 0.001], ["3", 0.002], ["8", 0.001]],
            },
            "r002/maize": {
                "row": "r002",
                "col": "maize",
                "table_value": "260",
                "diga_cell": "260",
                "agree": True,
                "confidence": 0.8185,
                "min_char_conf": 0.55,
                "char_confs": [0.99, 0.55, 0.99],
                "runner_ups": [["8", 0.004], ["0", 0.44], ["6", 0.002]],
            },
            "r003/maize": {
                "row": "r003",
                "col": "maize",
                "table_value": "4021",
                "diga_cell": "4021",
                "agree": True,
                "confidence": 0.92,
                "min_char_conf": 0.75,
                "char_confs": [0.99, 0.99, 0.99, 0.75],
                "runner_ups": [["1", 0.002], ["8", 0.003], ["7", 0.002], ["<EOS>", 0.24]],
            },
        },
    }
    calls = []

    def fake_verify(slug, page, element_name, **kwargs):
        calls.append((slug, page, element_name, kwargs))
        return mock_verify_result

    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": reader == "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "verify_cells", fake_verify)
    monkeypatch.setattr(charconf, "python", lambda: None)  # PaddleOCR-VL unavailable

    assert charconf.missing() is None

    got = charconf.cells(el)
    assert len(calls) == 1 and calls[0][:3] == ("book", 1, "t7")
    assert len(got) == 3
    by_row = {x["row"]: x for x in got}

    expected_keys = {"ref", "row", "col", "stored", "box", "word", "vl", "places", "says", "unsure"}
    for x in got:
        assert set(x.keys()) == expected_keys
        assert json.dumps(x)  # fully JSON-serializable

    r1 = by_row["r001"]
    assert r1["unsure"] is False
    assert r1["places"] == []
    assert r1["vl"]["text"] == "120"
    assert r1["vl"]["diga_cell"] == "120"
    assert r1["vl"]["min_char_conf"] == 0.995
    assert r1["vl"]["char_confs"] == [0.998, 0.995, 0.999]
    assert r1["vl"]["reader"] == "DigaCellNet"

    r2 = by_row["r002"]
    assert r2["unsure"] is True
    assert len(r2["places"]) == 1
    assert r2["places"][0]["digit"] == 2
    assert r2["places"][0]["char"] == "6"
    assert r2["places"][0]["alts"] == [("0", 0.44)]
    assert r2["vl"]["min_char_conf"] == 0.55
    assert "DigaCellNet read '260': the second digit 6 at 55%, 0 at 44%" in r2["says"]
    assert "the page OCR (paddle) read '260' at 71%" in r2["says"]

    r3 = by_row["r003"]
    assert r3["unsure"] is True
    assert r3["places"][0]["digit"] == 4
    assert r3["places"][0]["alts"] == [("</s>", 0.24)]
    assert "DigaCellNet read '4021': the last digit 1 at 75%, nothing more at 24%" in r3["says"]

    # Direct score_with_diga_cell call produces identical schema
    direct = charconf.score_with_diga_cell(el, which=[("r002", "maize")])
    assert len(direct) == 1 and direct[0]["row"] == "r002" and direct[0]["unsure"] is True

    # Space-gap hesitation from DigaCellNet does not flag a figure as unsure
    gap_reading = charconf._diga_cell_reading(
        {
            "diga_cell": "2.111 748",
            "char_confs": [1.0, 0.999, 0.995, 0.999, 0.999, 0.5263, 1.0, 0.999, 1.0],
            "runner_ups": [
                ["3", 0.0],
                [",", 0.001],
                [" ", 0.005],
                ["7", 0.001],
                ["7", 0.001],
                ["7", 0.4644],
                ["1", 0.0],
                ["9", 0.001],
                ["0", 0.0],
            ],
        }
    )
    assert charconf.places(gap_reading["tokens"]) == []
    assert "torch" not in sys.modules


def test_charconf_respects_paddle_override_and_unavailable_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0

    el = Element(lib.Ref("book", 1, "t7"))
    el.add_reading(
        "table",
        [{"id": "item", "name": "item"}, {"id": "maize", "name": "maize"}],
        [{"id": "r001", "cells": {"item": "North", "maize": "260"}}],
        {"reader": "vlm", "model": "test"},
        "reader",
    )
    side = {
        "stale": False,
        "cells": [{"row": "r001", "col": "maize", "box": [100, 100, 140, 112], "token": "260", "conf": 0.95, "engines": ["paddle"]}],
    }
    monkeypatch.setattr(pin, "load", lambda el_, st_=None: json.loads(json.dumps(side)))

    verify_called = []
    paddle_called = []
    monkeypatch.setattr(diga_bridge, "verify_cells", lambda *a, **kw: verify_called.append(a) or {})

    # First check backend selection BEFORE monkeypatching charconf.read
    monkeypatch.delenv("DIGA_CHARCONF_BACKEND", raising=False)
    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": True)
    assert charconf._diga_cell_available() is True
    assert charconf._use_diga_cell() is True

    monkeypatch.setenv("DIGA_CHARCONF_BACKEND", "paddle")
    assert charconf._diga_cell_available() is False
    assert charconf._use_diga_cell() is False

    monkeypatch.delenv("DIGA_CHARCONF_BACKEND", raising=False)
    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": False)
    assert charconf._diga_cell_available() is False
    assert charconf._use_diga_cell() is False

    def fake_paddle(slug, page, crops, say=None):
        paddle_called.extend(crops)
        return [{"text": "260", "tokens": [["2", 0.99, []], ["6", 0.55, [["0", 0.44]]], ["0", 0.99, []]]}]

    # Case 1: DIGA_CHARCONF_BACKEND=paddle forces PaddleOCR-VL even when diga-suite:4bit is available
    monkeypatch.setenv("DIGA_CHARCONF_BACKEND", "paddle")
    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": True)
    monkeypatch.setattr(charconf, "read", fake_paddle)
    got = charconf.cells(el)
    assert not verify_called and len(paddle_called) == 1
    assert "PaddleOCR-VL read '260': the second digit 6 at 55%, 0 at 44%" in got[0]["says"]

    # Case 2: diga-suite:4bit unavailable falls back cleanly to PaddleOCR-VL
    monkeypatch.delenv("DIGA_CHARCONF_BACKEND", raising=False)
    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": False)
    paddle_called.clear()
    got2 = charconf.cells(el)
    assert not verify_called and len(paddle_called) == 1
    assert "PaddleOCR-VL read '260': the second digit 6 at 55%, 0 at 44%" in got2[0]["says"]
    assert "torch" not in sys.modules


def _make_fake_crossread(asked: list[tuple[str, str]]):
    class FakeCrossread:
        def crossread(self, cells, provider=None):
            out = []
            for _el, r, c in cells:
                asked.append((r, c))
                v = _el.state()["rows"][r][c]
                out.append({"row": r, "col": c, "vlm": {"text": v}, "ocr": {"rapid": v}, "verdict": "agree", "why": ""})
            return out

    return FakeCrossread()


def _write_pin_sidecar(el: Element, st: dict, cells: list[dict]) -> None:
    side = {
        "ref": str(el.ref),
        "version": st["version"],
        "fp": pin.fingerprint(st),
        "code": pin.PIN_CODE,
        "noise": pin.NOISE_CODE,
        "pitch": 12.0,
        "counts": {"share": 1.0},
        "cells": cells,
    }
    lib.write_json(pin.sidecar_path(el), side)
    viewer._ATT_EL.clear()


def test_firstlook_refuses_diga_suite_shortcircuit_on_failing_sum(book, monkeypatch):
    # Column 1867 fails its sum because r002/1867 is 10,310 instead of 10,340 (total 131,671).
    monkeypatch.setattr(crossread, "lookalikes", lambda slug: {})

    # Case A: check:pin doubt whose OCR token closes the failing sum
    el_a = book(
        reader="diga-suite:4bit",
        n_readings=1,
        extra_method={
            "boxes_reliable": True,
            "verified_by": {"r002/1867": "both_families_agree"},
            "confidence": {"r002/1867": 0.98},
        },
    )
    el_a.issue("r002", "1867", "OCR read 10,340", "test", found_by="check:pin", detail={"token": "10,340"})
    asked_a: list[tuple[str, str]] = []
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _make_fake_crossread(asked_a))
    viewer._ATT_EL.clear()
    firstlook.run(el_a, "test")
    assert ("r002", "1867") in asked_a

    # Case B: check:pin doubt where OCR token does NOT close the sum, yet sum through r002/1867 still fails
    el_b = Element(lib.Ref("book", 1, "table_b"))
    el_b.add_reading(
        "table",
        COLS,
        _rows(MISREAD),
        {
            "reader": "diga-suite:4bit",
            "model": "test",
            "boxes_reliable": True,
            "verified_by": {"r002/1867": "both_families_agree"},
            "confidence": {"r002/1867": 0.98},
        },
        "reader",
    )
    el_b.set_role("r005", "total", "test")
    el_b.issue("r002", "1867", "OCR read 10,399", "test", found_by="check:pin", detail={"token": "10,399"})
    asked_b: list[tuple[str, str]] = []
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _make_fake_crossread(asked_b))
    viewer._ATT_EL.clear()
    firstlook.run(el_b, "test")
    assert ("r002", "1867") in asked_b

    # Case C: OCR-only figure (p["kind"] == "figure") sitting in a failing sum
    el_c = Element(lib.Ref("book", 1, "table_c"))
    el_c.add_reading(
        "table",
        COLS,
        _rows(MISREAD),
        {
            "reader": "diga-suite:4bit",
            "model": "test",
            "boxes_reliable": True,
            "verified_by": {"r002/1867": "both_families_agree"},
            "confidence": {"r002/1867": 0.98},
        },
        "reader",
    )
    el_c.set_role("r005", "total", "test")
    _write_pin_sidecar(
        el_c,
        el_c.state(),
        [{"row": "r002", "col": "1867", "box": [200, 120, 260, 132], "how": "token", "status": "differs", "token": "10,340"}],
    )
    asked_c: list[tuple[str, str]] = []
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _make_fake_crossread(asked_c))
    firstlook.run(el_c, "test")
    assert ("r002", "1867") in asked_c


def test_firstlook_refuses_diga_suite_shortcircuit_on_lookalike_digit(book, monkeypatch):
    # Table with no total row (no sums) so only lookalikes gate the short-circuit.
    book()  # initialize book fixture
    el = Element(lib.Ref("book", 1, "lookalike_tbl"))
    cols = [{"id": "pays", "name": "PAYS"}, {"id": "1867", "name": "1867"}]
    rows = [
        {"id": "r001", "cells": {"pays": "A", "1867": "12,340"}},
        {"id": "r002", "cells": {"pays": "B", "1867": "12,840"}},
        {"id": "r003", "cells": {"pays": "C", "1867": "12,450"}},
    ]
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "model": "test",
            "boxes_reliable": True,
            "verified_by": {
                "r001/1867": "both_families_agree",
                "r002/1867": "both_families_agree",
                "r003/1867": "both_families_agree",
            },
            "confidence": {"r001/1867": 0.97, "r002/1867": 0.97, "r003/1867": 0.97},
        },
        "reader",
    )
    # r001: stored has lookalike '3'; r002: disagreeing OCR token has lookalike '3'; r003: neither has '3'.
    el.issue("r001", "1867", "OCR read 12,840", "test", found_by="check:pin", detail={"token": "12,840"})
    el.issue("r002", "1867", "OCR read 12,340", "test", found_by="check:pin", detail={"token": "12,340"})
    el.issue("r003", "1867", "OCR read 12,459", "test", found_by="check:pin", detail={"token": "12,459"})

    monkeypatch.setattr(crossread, "lookalikes", lambda slug: {"3": [("8", 25)]})
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _make_fake_crossread(asked))
    viewer._ATT_EL.clear()
    res = firstlook.run(el, "test")

    assert res["agree"] == 3
    assert set(asked) == {("r001", "1867"), ("r002", "1867")}
    assert ("r003", "1867") not in asked


def test_firstlook_refuses_diga_suite_shortcircuit_on_disagreement_typed_and_zoom_vlm(book, monkeypatch):
    book()  # initialize book fixture
    el = Element(lib.Ref("book", 1, "gate_tbl"))
    cols = [{"id": "pays", "name": "PAYS"}, {"id": "1867", "name": "1867"}, {"id": "1868", "name": "1868"}]
    rows = [
        {"id": "r001", "cells": {"pays": "A", "1867": "1,240", "1868": "2,450"}},
        {"id": "r002", "cells": {"pays": "B", "1867": "5,410", "1868": "6,410"}},
        {"id": "r003", "cells": {"pays": "C", "1867": "7,410", "1868": "8,410"}},
        {"id": "r004", "cells": {"pays": "D", "1867": "9,410", "1868": "4,410"}},
    ]
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "model": "test",
            "boxes_reliable": True,
            "verified_by": {
                "r001/1867": "both_families_agree",
                "r002/1867": "both_families_agree",
                "r003/1867": "zoom_confirmed_vlm",     # single-family (DigaCellNet disagreed) -> MUST NOT short-circuit
                "r004/1867": "zoom_confirmed_cell",    # true two-family -> MAY short-circuit
                "r001/1868": "sum_and_cell",           # true two-family -> MAY short-circuit
            },
            "confidence": {
                "r001/1867": 0.97,
                "r002/1867": 0.97,
                "r003/1867": 0.97,
                "r004/1867": 0.97,
                "r001/1868": 0.97,
            },
        },
        "reader",
    )
    el.issue("r001", "1867", "other model read 1,290", "test", found_by="disagreement:vlm-1")
    el.issue("r002", "1867", "typed differs from VLM", "test", found_by="check:typed")
    el.issue("r003", "1867", "OCR read 7,490", "test", found_by="check:pin", detail={"token": "7,490"})
    el.issue("r004", "1867", "OCR read 9,490", "test", found_by="check:pin", detail={"token": "9,490"})
    el.issue("r001", "1868", "OCR read 2,490", "test", found_by="check:pin", detail={"token": "2,490"})

    monkeypatch.setattr(crossread, "lookalikes", lambda slug: {})
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _make_fake_crossread(asked))
    viewer._ATT_EL.clear()
    res = firstlook.run(el, "test")

    assert res["agree"] == 5
    assert set(asked) == {("r001", "1867"), ("r002", "1867"), ("r003", "1867")}
    assert ("r004", "1867") not in asked
    assert ("r001", "1868") not in asked


def test_aligned_family_of_and_readings_of_do_not_classify_diga_first_look_as_ocr(book):
    assert aligned.family_of("DigaVLM") == "diga-vlm"
    assert aligned.family_of("digavlm") == "diga-vlm"
    assert aligned.family_of("diga-vlm") == "diga-vlm"
    assert aligned.family_of("diga-vlm:4bit") == "diga-vlm"
    assert aligned.family_of("DigaCellNet") == "diga-cell"
    assert aligned.family_of("digacellnet") == "diga-cell"
    assert aligned.family_of("digacell") == "diga-cell"
    assert aligned.family_of("DigaCell") == "diga-cell"
    assert aligned.family_of("diga-cell") == "diga-cell"
    assert aligned.family_of("vision model") == aligned.VISION
    assert aligned.family_of("vlm:gemini") == aligned.VISION
    assert aligned.family_of("paddle") == aligned.OCR
    assert aligned.family_of("rapid") == aligned.OCR

    el = book()
    iss = el.issue("r002", "1867", "OCR read 10,340", "test", found_by="check:pin", detail={"token": "10,340"})
    el.first_look(
        "r002",
        "1867",
        "test",
        "look",
        "first look read",
        issue=iss["id"],
        read={"DigaVLM": "10,310", "DigaCellNet": "10,340", "vision model": "10,310", "paddle": "10,340"},
    )
    st = el.state()
    fam: dict = {}
    rds = aligned.readings_of(el, st, "r002", "1867", families=fam)

    assert ("DigaVLM on a crop", "10,310") in rds
    assert ("DigaCellNet on a crop", "10,340") in rds
    assert fam[("DigaVLM on a crop", "10,310")] == "diga-vlm"
    assert fam[("DigaCellNet on a crop", "10,340")] == "diga-cell"
    assert fam[("DigaVLM on a crop", "10,310")] != aligned.OCR
    assert fam[("DigaCellNet on a crop", "10,340")] != aligned.OCR
    assert fam[("vision model on a crop", "10,310")] == aligned.VISION
    assert fam[("paddle on a crop", "10,340")] == aligned.OCR

    srcs = reconcile.sources(aligned.evidence(el, st)).get(("r002", "1867"), [])
    assert ("diga-vlm", "DigaVLM on a crop", "10,310") in srcs
    assert ("diga-cell", "DigaCellNet on a crop", "10,340") in srcs
    assert (aligned.OCR, "paddle on a crop", "10,340") in srcs
    assert not any(f == aligned.OCR and ("DigaVLM" in w or "DigaCellNet" in w) for f, w, _v in srcs)


def test_boxrules_and_viewer_placed_cols_accept_reading_boxes(book):
    el = book()
    st = el.state()
    _write_pin_sidecar(
        el,
        st,
        [
            {"row": "r001", "col": "1867", "box": [200.0, 100.0, 260.0, 115.0], "how": "reading", "status": "no_token"},
            {"row": "r002", "col": "1868", "box": [300.0, 120.0, 360.0, 135.0], "how": "reading", "status": "traced"},
            {"row": "r003", "col": "1869", "box": [400.0, 140.0, 460.0, 155.0], "how": "grid", "status": "no_token"},
            {"row": "r004", "col": "1867", "box": None, "how": "reading", "status": "no_token"},
        ],
    )
    cx = boxrules.Cells(el, st)
    assert ("r001", "1867") in cx.cells
    assert ("r002", "1868") in cx.cells
    assert ("r003", "1869") not in cx.cells
    assert ("r004", "1867") not in cx.cells

    assert viewer._placed_cols(el, st) == ["1867", "1868"]


def _ocr_line_witness(swap: dict | None = None) -> dict:
    lines = []
    for k, row in enumerate(PRINT):
        ds = set()
        for j, v in enumerate(row[1:]):
            val = (swap or {}).get((k, COLS[j + 1]["id"]), v)
            ds.add(val.replace(",", ""))
        lines.append({"y": 100.0 + 20 * k, "digits": ds, "h": 10.0})
    return {"OCR (paddle)": lines}


@pytest.mark.parametrize("reader,primary_fam", [("diga-suite:4bit", "diga-multi-family"), ("diga-vlm:4bit", "diga-vlm")])
def test_reconcile_custom_primary_model_does_not_self_contest_with_ocr_and_reports_model_count(
    book, monkeypatch, capsys, reader, primary_fam
):
    el = book(reader=reader, n_readings=1)
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: _ocr_line_witness())
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    P = reconcile.plan(el)
    assert not any(f == primary_fam for xs in P["sources"].values() for f, _w, _v in xs)
    assert P["families"][aligned.VISION] == 1
    assert [(x["row"], x["col"], x["value"], x["grade"]) for x in P["proposals"]] == [
        ("r002", "1867", "10,340", "plain")
    ]
    assert P["proposals"][0]["against"] == []
    assert P["proposals"][0]["families"] == [aligned.OCR]

    # Trigger the strip suggestion path to verify CLI never prints "0 of one model".
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: _ocr_line_witness({(1, "1867"): "10,310"}))
    monkeypatch.setattr(reconcile, "STRIPS_OPEN", 0.02)
    monkeypatch.setattr(reconcile, "STRIPS_LINES", 4)
    aligned._CELLS.clear()
    assert cli.main(["reconcile", "book/p1/table"]) == 0
    out = capsys.readouterr().out
    assert "0 of one model" not in out
    assert "1 of one model" in out

    # Restore corroborating OCR and accept plain.
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: _ocr_line_witness())
    aligned._CELLS.clear()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert el.state()["rows"]["r002"]["1867"] == "10,340"
    assert reconcile.unheld(el) == []


def test_reconcile_independent_vlm_reading_corroborates_and_contests_diga_suite_table(book):
    # Case 1: diga-suite:4bit base misread 10,310; independent vlm:gemini reading gives 10,340 -> plain proposal!
    el = book(reader="diga-suite:4bit", n_readings=1)
    el.add_reading("table", COLS, _rows({}), {"reader": "vlm:gemini", "model": "gemini-test"}, "reader")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    P = reconcile.plan(el)
    srcs = P["sources"].get(("r002", "1867"), [])
    assert any(f == aligned.VISION and v == "10,340" for f, _w, v in srcs)
    assert not any(f == "diga-multi-family" for f, _w, _v in srcs)
    assert len(P["proposals"]) == 1
    prop = P["proposals"][0]
    assert (prop["row"], prop["col"], prop["value"], prop["grade"]) == ("r002", "1867", "10,340", "plain")
    assert prop["families"] == [aligned.VISION]
    assert prop["against"] == []

    done, _ = reconcile.accept(el, "plain", by="test")
    assert len(done) == 1
    assert el.state()["rows"]["r002"]["1867"] == "10,340"
    assert reconcile.unheld(el) == []

    # Case 2: diga-suite:4bit base + vlm:gemini BOTH read 10,310, while DigaCellNet reads 10,340 -> contested by vlm:gemini!
    el2 = Element(lib.Ref("book", 1, "table_contested"))
    el2.add_reading(
        "table",
        COLS,
        _rows(MISREAD),
        {
            "reader": "diga-suite:4bit",
            "model": "test",
            "boxes_reliable": True,
            "disagreements": [
                {"row_id": "r002", "col_id": "1867", "vlm": "10,310", "cell": "10,340", "cell_conf": 0.93}
            ],
        },
        "reader",
    )
    el2.add_reading("table", COLS, _rows(MISREAD), {"reader": "vlm:gemini", "model": "gemini-test"}, "reader")
    el2.set_role("r005", "total", "test")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    P2 = reconcile.plan(el2)
    assert len(P2["proposals"]) == 1
    prop2 = P2["proposals"][0]
    assert (prop2["row"], prop2["col"], prop2["value"], prop2["grade"]) == ("r002", "1867", "10,340", "contested")
    assert prop2["families"] == ["diga-cell"]
    assert prop2["shared"] == [aligned.VISION]


def test_reconcile_same_family_diga_suite_rereads_obey_primary_guards_and_unheld(book):
    # A single diga-suite:4bit reread against the diga-suite:4bit base reading is contested (not an independent family).
    el = book(reader="diga-suite:4bit", n_readings=1)
    r2_rows = _rows({})
    r2_rows[3]["cells"]["pays"] += "."
    el.add_reading("table", COLS, r2_rows, {"reader": "diga-suite:4bit", "model": "test"}, "reader")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    P = reconcile.plan(el)
    assert P["families"][aligned.VISION] == 2
    assert not any(f == "diga-multi-family" for xs in P["sources"].values() for f, _w, _v in xs)
    assert len(P["proposals"]) == 1
    assert P["proposals"][0]["grade"] == "contested"
    assert any("alone gives 10,340" in a for a in P["proposals"][0]["against"])

    # A second plain diga-suite:4bit reread agreeing on 10,340 makes it plain and claim-verified by unheld().
    r3_rows = _rows({})
    r3_rows[3]["cells"]["pays"] += ".."
    el.add_reading("table", COLS, r3_rows, {"reader": "diga-suite:4bit", "model": "test"}, "reader")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    P2 = reconcile.plan(el)
    assert P2["families"][aligned.VISION] == 3
    assert len(P2["proposals"]) == 1
    prop = P2["proposals"][0]
    assert (prop["row"], prop["col"], prop["value"], prop["grade"]) == ("r002", "1867", "10,340", "plain")
    assert prop["families"] == ["diga-multi-family"]
    done, _ = reconcile.accept(el, "plain", by="test")
    assert len(done) == 1
    assert el.state()["rows"]["r002"]["1867"] == "10,340"
    assert reconcile.unheld(el) == []

    # Slid diga-suite:4bit reread (row 2 shifted right by 1 column) is caught by plain_readers -> contested.
    el_slid = Element(lib.Ref("book", 1, "table_slid"))
    el_slid.add_reading("table", COLS, _rows(MISREAD), {"reader": "diga-suite:4bit", "model": "test"}, "reader")
    slid_cols = COLS + [{"id": "extra", "name": "extra"}]
    slid_rows = []
    for k, row in enumerate(_rows({})):
        cells = dict(row["cells"], extra="")
        if k == 1:
            cells = {"pays": "", "1867": "Espagne", "1868": "10,340", "1869": "28,811", "extra": "3,823"}
        slid_rows.append({"id": row["id"], "cells": cells})
    r_slid = el_slid.add_reading("table", slid_cols, slid_rows, {"reader": "diga-suite:4bit", "model": "test"}, "reader")
    el_slid.set_role("r005", "total", "test")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    al_slid = aligned.align(el_slid)
    assert al_slid["readings"][r_slid["id"]]["shift"].get(1) == 1
    assert r_slid["id"] not in aligned.plain_readers(al_slid, 1)
    P_slid = reconcile.plan(el_slid)
    assert len(P_slid["proposals"]) == 1
    assert P_slid["proposals"][0]["grade"] == "contested"
    assert any("slid or merged" in a for a in P_slid["proposals"][0]["against"])


def test_aligned_settle_plan_attributes_diga_suite_family(book):
    el = book(reader="diga-suite:4bit", n_readings=1)
    for k in (1, 2):
        rows = _rows({})
        rows[3]["cells"]["pays"] += "." * k
        el.add_reading("table", COLS, rows, {"reader": "diga-suite:4bit", "model": "test"}, "reader")
    aligned._CELLS.clear()
    aligned._ALIGNED.clear()

    sp = aligned.settle_plan(el)
    fix = next(x for x in sp if (x["row"], x["col"]) == ("r002", "1867"))
    assert fix["act"] == "fix"
    assert fix["value"] == "10,340"
    assert fix["families"] == ["diga-multi-family"]


def test_reconcile_count_and_glyphs_confusion_support_custom_vision_families():
    O = aligned.OCR
    for custom_fam in ("diga-multi-family", "diga-vlm"):
        obs = (
            [{"truth": "1450", "primary": custom_fam, "read": {custom_fam: ["1150"], O: ["1150"], "diga-cell": ["1450"]}}] * 10
            + [{"truth": "1150", "read": {custom_fam: ["1150"], O: ["1150"], "diga-cell": ["1450"]}}] * 2
        )
        st = reconcile.count(obs)
        assert st[(O, None)] == 12
        assert st[(O, None, "wrong")] == 10
        assert st[(O, ("1", "4"))] == 12

        both = {"n": [17000] * 10, "pairs": {"4>1": 185}}
        meta = {"confused": {"vision": both, "ocr": both, "both": both}}
        assert glyphs.confusion(meta, "4", "1", [custom_fam, O])["by"] == "both"
        assert glyphs.confusion(meta, "4", "1", [custom_fam])["by"] == "vision"
        assert glyphs.confusion(meta, "4", "1", [O])["by"] == "ocr"
