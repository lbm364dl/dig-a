"""Tests for zero-cloud whole-book deterministic extraction and quality triage (`dig-a book-extract`)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from diga import blocks, book_extract as BE, cli, element, lib, pin, readers
from diga.models import diga_bridge


def _make_book(tmp_path: Path, monkeypatch, slug: str = "demo", pdf_pages: int = 12) -> Path:
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    monkeypatch.setenv("DIGA_BY", "tester")
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    monkeypatch.delenv("DIGA_RUN", raising=False)
    sdir = tmp_path / "sources" / slug
    (sdir / "pages").mkdir(parents=True, exist_ok=True)
    lib.write_json(
        sdir / "source.json",
        {
            "slug": slug,
            "title": "Demo Book",
            "pdf_pages": pdf_pages,
            "text_layer": False,
            "blob": "none",
            "sha256": "0" * 64,
        },
    )
    return sdir


def _make_table_reading(
    n_cols: int = 4,
    *,
    n_rows: int = 3,
    with_sum: bool = True,
    bad_sum: bool = False,
    verified_by: dict[str, str] | None = None,
    confidence: dict[str, float] | None = None,
    disagreements: list[dict[str, Any]] | None = None,
    with_boxes: bool = True,
) -> tuple[list[dict], list[dict], dict[str, Any], None]:
    cols = [{"id": "label", "name": "Item"}] + [
        {"id": f"c{i:02d}", "name": f"Col{i}"} for i in range(1, n_cols)
    ]
    rows: list[dict[str, Any]] = []
    data_rows = max(1, n_rows - (1 if with_sum else 0))
    for r_i in range(1, data_rows + 1):
        rid = f"r{r_i:03d}"
        cells = {"label": f"Row {r_i}"}
        for c_i in range(1, n_cols):
            cells[f"c{c_i:02d}"] = str(10 * r_i + c_i)
        row_d: dict[str, Any] = {"id": rid, "cells": cells}
        if with_boxes:
            y0 = 100.0 + r_i * 40.0
            row_d["cell_boxes"] = {
                c["id"]: [50.0 + j * 120.0, y0, 150.0 + j * 120.0, y0 + 25.0]
                for j, c in enumerate(cols)
            }
        rows.append(row_d)
    if with_sum:
        rid = f"r{data_rows + 1:03d}"
        cells = {"label": "Total"}
        for c_i in range(1, n_cols):
            tot = sum(10 * r_i + c_i for r_i in range(1, data_rows + 1))
            if bad_sum and c_i == 1:
                tot += 7
            cells[f"c{c_i:02d}"] = str(tot)
        row_d = {"id": rid, "cells": cells}
        if with_boxes:
            y0 = 100.0 + (data_rows + 1) * 40.0
            row_d["cell_boxes"] = {
                c["id"]: [50.0 + j * 120.0, y0, 150.0 + j * 120.0, y0 + 25.0]
                for j, c in enumerate(cols)
            }
        rows.append(row_d)

    vb = dict(verified_by or {})
    conf = dict(confidence or {})
    if not vb:
        for row in rows:
            for c in cols[1:]:
                key = f"{row['id']}/{c['id']}"
                vb[key] = "both_families_agree"
                conf.setdefault(key, 0.98)
    method: dict[str, Any] = {
        "reader": "diga-suite:4bit",
        "family": "diga-multi-family",
        "model": "diga-suite:4bit-v1",
        "boxes_reliable": True,
        "verified_by": vb,
        "confidence": conf,
        "disagreements": list(disagreements or []),
    }
    return cols, rows, method, None


def _add_table(slug: str, page: int, name: str, **kwargs) -> element.Element:
    cols, rows, method, note = _make_table_reading(**kwargs)
    el = element.Element(lib.Ref(slug, page, name))
    el.add_reading("table", cols, rows, method, "tester", notes=note)
    return el


def test_select_pages_canary_pages_and_validation(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch, slug="big", pdf_pages=200)
    c1 = BE.select_pages("big", canary=12)
    c2 = BE.select_pages("big", canary=12)
    assert c1 == c2
    assert len(c1) == 12
    assert len(set(c1)) == 12
    assert c1 == sorted(c1)
    assert c1[0] >= 10 and c1[-1] <= 190

    assert BE.select_pages("big", canary=1) == [100]
    assert BE.select_pages("big", pages_spec="1-4,8,10..12") == [1, 2, 3, 4, 8, 10, 11, 12]
    assert len(BE.select_pages("big")) == 200

    with pytest.raises(lib.DigaError, match="not both"):
        BE.select_pages("big", pages_spec="1-3", canary=2)
    with pytest.raises(lib.DigaError, match="at least 1"):
        BE.select_pages("big", canary=0)
    with pytest.raises(lib.DigaError, match="1..200"):
        BE.select_pages("big", pages_spec="500")

    _make_book(tmp_path, monkeypatch, slug="tiny", pdf_pages=5)
    assert BE.select_pages("tiny", canary=12) == [1, 2, 3, 4, 5]


def test_default_workers_and_zero_cloud_enforcement(monkeypatch):
    assert BE.default_workers("cuda") == 4
    assert BE.default_workers("cuda:0") == 4
    assert BE.default_workers("cpu") == 1

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "vlm")
    monkeypatch.setattr(diga_bridge, "is_available", lambda reader="diga-suite:4bit": False)
    with pytest.raises(lib.DigaError, match="never falls back to cloud"):
        BE.resolve_local_table_reader()


def test_scan_book_layout_modes_and_fallback(tmp_path, monkeypatch):
    sdir = _make_book(tmp_path, monkeypatch, slug="lay", pdf_pages=8)
    # Seed a neighbour page with left/right tables so side-by-side layout reuses left/right naming
    _add_table("lay", 7, "left", n_cols=3)
    _add_table("lay", 7, "right", n_cols=3)

    layout_map = {
        1: {
            "model": "diga-layout",
            "regions": [
                {"label": "heading", "score": 0.92, "box": [40, 20, 960, 80], "poly": []},
                {"label": "table", "score": 0.95, "box": [40, 100, 960, 450], "poly": []},
                {"label": "table", "score": 0.91, "box": [40, 500, 960, 900], "poly": []},
            ],
            "lines": [],
        },
        2: {
            "model": "diga-layout",
            "regions": [
                {"label": "table", "score": 0.93, "box": [30, 100, 470, 900], "poly": []},
                {"label": "table", "score": 0.94, "box": [520, 100, 970, 900], "poly": []},
            ],
            "lines": [],
        },
        3: {
            "model": "diga-layout",
            "regions": [
                {"label": "table", "score": 0.89, "box": [50, 120, 950, 880], "poly": []},
            ],
            "lines": [],
        },
        4: {
            "model": "diga-layout",
            "regions": [
                {"label": "heading", "score": 0.88, "box": [50, 40, 900, 90], "poly": []},
                {"label": "paragraph", "score": 0.90, "box": [50, 110, 940, 800], "poly": []},
            ],
            "lines": [],
        },
        5: {
            "model": "diga-layout",
            "regions": [],
            "lines": [],
        },
    }
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: True)
    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cpu")
    monkeypatch.setattr(diga_bridge, "detect_layout", lambda slug, p, dpi=150: layout_map[p])

    dry_plans = BE.scan_book_layout("lay", [1, 2, 3, 4, 5], dry_run=True)
    assert not (sdir / "method" / "book-layout.json").exists()
    assert dry_plans[1].page_kind == "multi_table"
    assert [t["element"] for t in dry_plans[1].tables] == ["t01", "t02"]
    assert dry_plans[1].tables[0]["box"][0] == 0 and dry_plans[1].tables[0]["box"][2] == 1000
    assert dry_plans[1].has_blocks is True

    assert dry_plans[2].page_kind == "multi_table"
    assert [t["element"] for t in dry_plans[2].tables] == ["left", "right"]
    assert dry_plans[2].tables[0]["box"][2] < 520 and dry_plans[2].tables[1]["box"][0] > 470
    assert dry_plans[2].has_blocks is False

    assert dry_plans[3].page_kind == "single_table"
    assert [t["element"] for t in dry_plans[3].tables] == ["table"]
    assert dry_plans[3].tables[0]["box"] is None
    assert dry_plans[3].tables[0]["layout_box"] is not None

    assert dry_plans[4].page_kind == "prose_only"
    assert dry_plans[4].tables == []
    assert dry_plans[4].has_blocks is True

    assert dry_plans[5].page_kind == "empty"
    assert dry_plans[5].tables == []
    assert dry_plans[5].has_blocks is False

    plans = BE.scan_book_layout("lay", [1, 2, 3, 4, 5], dry_run=False)
    lfile = sdir / "method" / "book-layout.json"
    assert lfile.is_file()
    saved = json.loads(lfile.read_text(encoding="utf-8"))
    assert saved["model"] == "diga-layout"
    assert set(saved["pages"].keys()) == {"1", "2", "3", "4", "5"}
    assert plans[1].regions_count == {"heading": 1, "table": 2}

    # Re-scanning a page that already has live t01/t02 reuses t01/t02 instead of spawning t03/t04
    _add_table("lay", 1, "t01", n_cols=3)
    _add_table("lay", 1, "t02", n_cols=3)
    rescan = BE.scan_book_layout("lay", [1], dry_run=True)
    assert [t["element"] for t in rescan[1].tables] == ["t01", "t02"]

    # Graceful fallback when DigaLayoutNet weights are unavailable
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)
    fb = BE.scan_book_layout("lay", [1, 4], dry_run=True)
    for p in (1, 4):
        assert fb[p].page_kind == "single_table"
        assert fb[p].tables == [{"element": "table", "box": None, "score": None}]
        assert fb[p].has_blocks is False


def test_extract_pages_deterministic_end_to_end_zero_cloud_and_resilience(tmp_path, monkeypatch):
    sdir = _make_book(tmp_path, monkeypatch, slug="synth", pdf_pages=5)

    # Pre-existing page 1 to verify idempotent resume skipping
    _add_table("synth", 1, "table", n_cols=4)

    # Book check script that fails only on page 4
    chk_script = sdir / "check_synth.py"
    chk_script.write_text(
        "import sys\n"
        "page = int(sys.argv[1])\n"
        "sys.exit(1 if page == 4 else 0)\n",
        encoding="utf-8",
    )

    # Hard guard: any cloud vision call fails the test immediately
    def _forbid_cloud(*args, **kwargs):
        raise AssertionError("cloud vision call is strictly forbidden in book-extract")

    monkeypatch.setattr(readers, "vlm", _forbid_cloud)
    monkeypatch.setattr(readers, "_ask", _forbid_cloud)
    monkeypatch.setattr(readers, "_ask_many", _forbid_cloud)
    monkeypatch.setattr(readers, "ask_page", _forbid_cloud)

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cuda")
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: True)

    read_calls: list[tuple[int, list[float] | None, str]] = []

    def _fake_read_element(reader, slug, page, kind, *, box=None, hint=None, rotate=0.0, head=None):
        assert readers.is_custom(reader)
        read_calls.append((page, box, reader))
        if page == 3:
            raise RuntimeError("simulated corrupt scan")
        return _make_table_reading(n_cols=4, with_sum=True, with_boxes=True)

    block_calls: list[tuple[int, str]] = []

    def _fake_blocks_read(reader, slug, page, box=None, hint=None, own=None, expected_parts=None):
        assert readers.is_custom(reader)
        block_calls.append((page, reader))
        cols = [{"id": "text", "name": "text"}]
        rows = [{"id": "b001", "cells": {"text": "Chapter I"}, "role": "heading", "box": [50.0, 50.0, 500.0, 90.0]}]
        method = {"reader": reader, "family": "diga-vlm", "model": f"{reader}-v1", "blocks": True}
        return {"text": (cols, rows, method, None), "figures": [], "method": method}

    monkeypatch.setattr(diga_bridge, "read_element", _fake_read_element)
    monkeypatch.setattr(blocks, "read", _fake_blocks_read)

    plans = {
        1: BE.PageLayoutPlan(1, "single_table", [{"element": "table", "box": None, "score": None}], False, {"table": 1}),
        2: BE.PageLayoutPlan(
            2,
            "multi_table",
            [
                {"element": "t01", "box": [20, 50, 980, 450], "score": 0.95},
                {"element": "t02", "box": [20, 500, 980, 950], "score": 0.93},
            ],
            False,
            {"table": 2},
        ),
        3: BE.PageLayoutPlan(3, "single_table", [{"element": "table", "box": [20, 50, 980, 950], "score": 0.88}], False, {"table": 1}),
        4: BE.PageLayoutPlan(4, "single_table", [{"element": "table", "box": [20, 50, 980, 950], "score": 0.91}], False, {"table": 1}),
        5: BE.PageLayoutPlan(5, "prose_only", [], True, {"heading": 1, "paragraph": 2}),
    }

    meta = BE.extract_pages_deterministic("synth", [1, 2, 3, 4, 5], plans, workers=2, force=False, by="tester")

    # Page 1 skipped idempotently
    assert meta[1]["skipped_existing"] is True
    assert meta[1]["extracted"] is False
    assert all(p != 1 for p, _, _ in read_calls)

    # Page 2 multi-table extracted, pinned from reading boxes, and structure proposal cached
    assert meta[2]["extracted"] is True
    assert not meta[2]["anomalies"]
    el_t01 = element.Element(lib.Ref("synth", 2, "t01"))
    el_t02 = element.Element(lib.Ref("synth", 2, "t02"))
    assert el_t01.exists() and el_t02.exists()
    assert pin.load(el_t01) is not None
    assert pin.load(el_t02) is not None
    assert len(meta[2]["structure_proposals"]) == 2
    assert all(Path(p).is_file() for p in meta[2]["structure_proposals"])

    # Page 3 failed cleanly without aborting pages 4 and 5
    assert any(a.startswith("read_error:table:") for a in meta[3]["anomalies"])

    # Page 4 extracted despite page 3 error, and book check script failure captured
    assert element.Element(lib.Ref("synth", 4, "table")).exists()
    assert "book_check_failed:check_synth.py" in meta[4]["anomalies"]

    # Page 5 extracted local blocks with custom reader
    assert block_calls == [(5, "diga-vlm:4bit")]
    assert element.Element(lib.Ref("synth", 5, "text")).exists()

    # Force re-extraction on page 1 invokes local reader again
    read_calls.clear()
    meta_force = BE.extract_pages_deterministic("synth", [1], plans, workers=1, force=True, skip_structure=True, by="tester")
    assert meta_force[1]["extracted"] is True
    assert meta_force[1]["skipped_existing"] is False
    assert len(read_calls) == 1 and read_calls[0][0] == 1


def test_build_book_report_tiers_and_schema_col_drift(tmp_path, monkeypatch):
    sdir = _make_book(tmp_path, monkeypatch, slug="triage", pdf_pages=8)
    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cuda")

    # p1: clean 7-col table
    _add_table("triage", 1, "table", n_cols=7)
    # p2: clean-looking 5-col table between two 7-col neighbors -> triggers schema_col_drift -> tier_structural
    _add_table("triage", 2, "table", n_cols=5)
    # p3: 7-col table with 2 disputed cells and agreement >= 0.70 -> tier_cells_only
    vb_p3 = {
        "r001/c01": "both_families_agree",
        "r001/c02": "both_families_agree",
        "r001/c03": "both_families_agree",
        "r001/c04": "both_families_agree",
        "r001/c05": "both_families_agree",
        "r001/c06": "both_families_agree",
        "r002/c01": "both_families_agree",
        "r002/c02": "both_families_agree",
        "r002/c03": "disputed_kept_vlm",
        "r002/c04": "disputed_kept_vlm",
    }
    dis_p3 = [
        {"row_id": "r002", "col_id": "c03", "vlm": "23", "cell": "28", "how": "disputed_kept_vlm", "cell_conf": 0.88},
        {"row_id": "r002", "col_id": "c04", "vlm": "24", "cell": "29", "how": "disputed_kept_vlm", "cell_conf": 0.85},
    ]
    _add_table("triage", 3, "table", n_cols=7, verified_by=vb_p3, disagreements=dis_p3)
    # p4: 7-col table with low agreement (< 0.70) -> tier_structural
    vb_p4 = {
        "r001/c01": "both_families_agree",
        "r001/c02": "both_families_agree",
        "r001/c03": "disputed_kept_vlm",
        "r001/c04": "disputed_kept_vlm",
        "r001/c05": "disputed_kept_vlm",
    }
    dis_p4 = [
        {"row_id": "r001", "col_id": "c03", "vlm": "13", "cell": "18", "how": "disputed_kept_vlm", "cell_conf": 0.90},
        {"row_id": "r001", "col_id": "c04", "vlm": "14", "cell": "19", "how": "disputed_kept_vlm", "cell_conf": 0.90},
        {"row_id": "r001", "col_id": "c05", "vlm": "15", "cell": "16", "how": "disputed_kept_vlm", "cell_conf": 0.90},
    ]
    _add_table("triage", 4, "table", n_cols=7, verified_by=vb_p4, disagreements=dis_p4)
    # p5: 7-col table with > 12 flagged cells (14 low-confidence cells) -> tier_structural
    vb_p5 = {f"r{r:03d}/c{c:02d}": "both_families_agree" for r in range(1, 4) for c in range(1, 7)}
    conf_p5 = {f"r{r:03d}/c{c:02d}": 0.60 for r in range(1, 4) for c in range(1, 6)}  # 15 low-conf cells
    _add_table("triage", 5, "table", n_cols=7, verified_by=vb_p5, confidence=conf_p5)
    # p6: prose_only page (text element, no table) -> tier_structural
    txt_el = element.Element(lib.Ref("triage", 6, "text"))
    txt_el.add_reading(
        "text",
        [{"id": "text", "name": "text"}],
        [{"id": "b001", "cells": {"text": "Introductory commentary."}}],
        {"reader": "diga-vlm:4bit", "blocks": True},
        "tester",
    )
    # p7: unextracted page with no layout -> missing_expected_table -> tier_structural
    # p8: empty page confirmed by layout -> tier_clean
    plans = {
        6: BE.PageLayoutPlan(6, "prose_only", [], True, {"paragraph": 1}),
        8: BE.PageLayoutPlan(8, "empty", [], False, {}),
    }

    report = BE.build_book_report(
        "triage",
        [1, 2, 3, 4, 5, 6, 7, 8],
        layout_plans=plans,
        total_wall_s=4.0,
        device="cuda",
        write_report=True,
    )
    by_p = {s.page: s for s in report.pages}

    assert by_p[1].tier == "tier_clean"
    assert by_p[2].tier == "tier_structural"
    assert "schema_col_drift" in by_p[2].anomalies
    assert len(report.cross_page_anomalies) == 1
    assert report.cross_page_anomalies[0]["kind"] == "schema_col_drift"
    assert report.cross_page_anomalies[0]["page"] == 2
    assert report.cross_page_anomalies[0]["col_counts"] == [5]
    assert report.cross_page_anomalies[0]["neighbor_col_counts"] == [7]

    assert by_p[3].tier == "tier_cells_only"
    assert by_p[3].agreement_rate == pytest.approx(0.80)
    assert by_p[3].n_flagged_cells == 2

    assert by_p[4].tier == "tier_structural"
    assert by_p[4].agreement_rate == pytest.approx(0.40)

    assert by_p[5].tier == "tier_structural"
    assert by_p[5].n_flagged_cells == 15

    assert by_p[6].tier == "tier_structural"
    assert "prose_only" in by_p[6].anomalies

    assert by_p[7].tier == "tier_structural"
    assert "missing_expected_table" in by_p[7].anomalies

    assert by_p[8].tier == "tier_clean"

    assert report.tiers["tier_clean"] == [1, 8]
    assert report.tiers["tier_cells_only"] == [3]
    assert report.tiers["tier_structural"] == [2, 4, 5, 6, 7]

    rfile = sdir / "method" / "book-extract-report.json"
    assert rfile.is_file()
    persisted = json.loads(rfile.read_text(encoding="utf-8"))
    assert persisted["zero_cloud"] is True
    assert persisted["tiers"] == report.tiers
    assert len(persisted["cross_page_anomalies"]) == 1

    human = BE.format_report(report)
    assert "tier_clean" in human
    assert "tier_cells_only" in human
    assert "tier_structural" in human
    assert "schema_col_drift" in human
    assert "$0.00" in human
    assert "ms/page" in human


def test_cli_report_only_json_and_dry_run(tmp_path, monkeypatch, capsys):
    sdir = _make_book(tmp_path, monkeypatch, slug="clitest", pdf_pages=6)
    _add_table("clitest", 1, "table", n_cols=6)
    _add_table("clitest", 2, "table", n_cols=4)
    _add_table("clitest", 3, "table", n_cols=6)

    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cpu")
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)

    def _forbid_read(*args, **kwargs):
        raise AssertionError("read_element must not run in --report-only or --dry-run")

    monkeypatch.setattr(diga_bridge, "read_element", _forbid_read)

    # 1. --report-only --json
    rc = cli.main(["book-extract", "clitest", "--pages", "1-3", "--report-only", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["slug"] == "clitest"
    assert payload["zero_cloud"] is True
    assert payload["pages_extracted"] == 0
    assert payload["pages_skipped"] == 3
    assert payload["tiers"]["tier_clean"] == [1, 3]
    assert payload["tiers"]["tier_structural"] == [2]
    assert payload["cross_page_anomalies"][0]["kind"] == "schema_col_drift"
    assert (sdir / "method" / "book-extract-report.json").is_file()

    # Remove report to verify --dry-run writes nothing
    (sdir / "method" / "book-extract-report.json").unlink()

    # 2. --dry-run --canary 3 --json
    rc_dry = cli.main(["book-extract", "clitest", "--dry-run", "--canary", "3", "--json"])
    assert rc_dry == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["dry_run"] is True
    assert dry_out["zero_cloud"] is True
    assert dry_out["workers"] == 1
    assert len(dry_out["pages_requested"]) == 3
    assert not (sdir / "method" / "book-layout.json").exists()
    assert not (sdir / "method" / "book-extract-report.json").exists()

    # 3. --dry-run human output
    rc_txt = cli.main(["book-extract", "clitest", "--dry-run", "--pages", "1-4"])
    assert rc_txt == 0
    txt = capsys.readouterr().out
    assert "dry-run" in txt
    assert "zero cloud" in txt
    assert "pages_skipped   : 1-3" in txt
    assert "pages_to_extract: 4" in txt


def test_failing_sum_tier_and_blocks_skip_modes(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch, slug="edge", pdf_pages=4)
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cpu")

    # Page 1 has a table with a failing column sum -> tier_cells_only
    _add_table("edge", 1, "table", n_cols=4, with_sum=True, bad_sum=True)
    rep = BE.build_book_report("edge", [1], write_report=False)
    assert rep.pages[0].n_failing_sums == 1
    assert rep.pages[0].tier == "tier_cells_only"

    # Blocks must be skipped when --skip-blocks is set OR local VLM server is offline
    called_blocks: list[int] = []
    monkeypatch.setattr(blocks, "read", lambda *a, **k: called_blocks.append(1))
    plans = {
        2: BE.PageLayoutPlan(2, "prose_only", [], True, {"paragraph": 2}),
        3: BE.PageLayoutPlan(3, "prose_only", [], True, {"paragraph": 2}),
    }
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: True)
    BE.extract_pages_deterministic("edge", [2], plans, workers=1, skip_blocks=True, by="tester")
    assert called_blocks == []

    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: False)
    BE.extract_pages_deterministic("edge", [3], plans, workers=1, skip_blocks=False, by="tester")
    assert called_blocks == []


def test_cli_full_extract_and_idempotent_resume(tmp_path, monkeypatch, capsys):
    _make_book(tmp_path, monkeypatch, slug="fullcli", pdf_pages=3)
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "resolve_device", lambda device=None: "cpu")
    monkeypatch.setattr(diga_bridge, "layout_available", lambda: False)
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: False)

    calls: list[int] = []

    def _fake_read(reader, slug, page, kind, *, box=None, hint=None, rotate=0.0, head=None):
        calls.append(page)
        return _make_table_reading(n_cols=4, with_sum=True, with_boxes=True)

    monkeypatch.setattr(diga_bridge, "read_element", _fake_read)

    rc1 = cli.main(["book-extract", "fullcli", "--pages", "1-3", "--json"])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["pages_extracted"] == 3
    assert out1["pages_skipped"] == 0
    assert out1["tiers"]["tier_clean"] == [1, 2, 3]
    assert sorted(calls) == [1, 2, 3]

    # Second run without --force skips all 3 existing pages with zero model calls
    calls.clear()
    rc2 = cli.main(["book-extract", "fullcli", "--pages", "1-3", "--json"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["pages_extracted"] == 0
    assert out2["pages_skipped"] == 3
    assert out2["tiers"]["tier_clean"] == [1, 2, 3]
    assert calls == []

