"""Tests for local custom-model orchestration fixes across harness, runner, guide, relay, and stepprep."""
from __future__ import annotations

from pathlib import Path

import pytest

from diga import cli, guide as G, harness as H, lib, pin, relay, runner, stepprep, words
from diga.element import Element
from diga.models import diga_bridge


def _make_pdf_book(tmp_path: Path, monkeypatch, slug: str = "orch-book", pages: int = 1) -> str:
    import pymupdf

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    pdf_path = tmp_path / f"{slug}.pdf"
    doc = pymupdf.open()
    for i in range(1, pages + 1):
        pg = doc.new_page(width=400, height=600)
        pg.insert_text((50, 80), f"Page {i}  France  1234  5678")
    doc.save(str(pdf_path))
    doc.close()
    assert cli.main(["add", str(pdf_path), "--slug", slug, "--from", "test"]) == 0
    return slug


def test_project_fingerprint_tracks_nested_models_files(tmp_path, monkeypatch):
    fake_root = tmp_path / "repo"
    (fake_root / "src" / "diga" / "models").mkdir(parents=True)
    (fake_root / "docs").mkdir(parents=True)
    (fake_root / "tests").mkdir(parents=True)
    fake_harness = fake_root / "src" / "diga" / "harness.py"
    fake_bridge = fake_root / "src" / "diga" / "models" / "diga_bridge.py"
    fake_harness.write_text("# harness\n", encoding="utf-8")
    fake_bridge.write_text("VERSION = 1\n", encoding="utf-8")
    (fake_root / "docs" / "model.md").write_text("# doc\n", encoding="utf-8")
    (fake_root / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
    (fake_root / "tests" / "test_x.py").write_text("assert True\n", encoding="utf-8")

    monkeypatch.setattr(H, "__file__", str(fake_harness))
    fp1 = H.project_fingerprint()
    assert len(fp1) == 12

    fake_bridge.write_text("VERSION = 2\n", encoding="utf-8")
    fp2 = H.project_fingerprint()
    assert fp2 != fp1

    # Real tree sanity check: recursive glob picks up src/diga/models/diga_bridge.py
    real_root = Path(runner.__file__).resolve().parents[2]
    assert (real_root / "src" / "diga" / "models" / "diga_bridge.py") in set((real_root / "src" / "diga").rglob("*.py"))


def test_pin_summary_recommends_from_reading_when_cell_boxes_exist(tmp_path, monkeypatch):
    slug = _make_pdf_book(tmp_path, monkeypatch, "pin-hint-book")
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]

    el_suite = Element(lib.Ref(slug, 1, "t_suite"))
    rows_suite = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [50.0, 100.0, 220.0, 128.0], "c01": [300.0, 100.0, 420.0, 128.0]},
        }
    ]
    el_suite.add_reading("table", cols, rows_suite, {"reader": "diga-suite:4bit", "family": "diga-multi-family"}, "tester")

    el_vlm = Element(lib.Ref(slug, 1, "t_vlm"))
    rows_vlm = [{"id": "r001", "cells": {"label": "France", "c01": "1234"}}]
    el_vlm.add_reading("table", cols, rows_vlm, {"reader": "vlm", "model": "cloud"}, "tester")

    _lines, bad = H.pin_summary(slug, {"pages": [1]})
    suite_msg = next(m for m in bad if "t_suite" in m)
    vlm_msg = next(m for m in bad if "t_vlm" in m)
    assert f"dig-a pin {el_suite.ref} --from-reading" in suite_msg
    assert "dig-a ocr" not in suite_msg
    assert f"dig-a ocr {slug} 1; dig-a pin {el_vlm.ref}" in vlm_msg

    # Stale pin on a table with reading boxes also recommends --from-reading
    assert pin.pin_from_reading(el_suite, by="tester") is not None
    rows_suite2 = rows_suite + [
        {
            "id": "r002",
            "cells": {"label": "Belgium", "c01": "5678"},
            "cell_boxes": {"label": [50.0, 140.0, 220.0, 168.0], "c01": [300.0, 140.0, 420.0, 168.0]},
        }
    ]
    rd2 = el_suite.add_reading("table", cols, rows_suite2, {"reader": "diga-suite:4bit", "family": "diga-multi-family"}, "tester")
    el_suite.adopt(rd2["id"], "added second row", "tester")
    _lines2, bad2 = H.pin_summary(slug, {"pages": [1]})
    stale_msg = next(m for m in bad2 if "t_suite" in m)
    assert "has changed since" in stale_msg
    assert f"dig-a pin {el_suite.ref} --from-reading" in stale_msg


def test_models_command_is_read_only_and_allowed_in_review_and_triage(tmp_path, monkeypatch):
    assert "models" in runner.READ_ONLY

    ns_status = cli._parse(["models", "status"])
    ns_check = cli._parse(["models", "check", "book/p1/t1"])
    assert runner.changes_book(ns_status) is False
    assert runner.changes_book(ns_check) is False

    # Verify gate_check allows models commands during a review run without DIGA_MAINTAINER
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    (tmp_path / "lib").mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    rev_run = runner.new_run("review", "book", "u1")
    monkeypatch.setenv("DIGA_RUN", rev_run["id"])
    runner.gate_check(ns_status, ["models", "status"])
    runner.gate_check(ns_check, ["models", "check", "book/p1/t1"])


def test_guide_next_line_recognizes_banded_custom_model_readings(tmp_path, monkeypatch):
    slug = _make_pdf_book(tmp_path, monkeypatch, "guide-bands-book")
    monkeypatch.setattr(G, "_path", lambda: tmp_path / "run" / "guide.jsonl")
    monkeypatch.setattr(G, "_new_here", lambda el: True)

    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}]
    rows = [{"id": "r001", "cells": {"label": "France", "c01": "1234"}}]

    el_banded = Element(lib.Ref(slug, 1, "t_banded"))
    el_banded.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "how": "read in 3 strips of 12 printed lines, 2 shared, stitched by the shared lines (dig-a reread --bands)",
        },
        "tester",
    )
    msg_banded = G.next_line(str(el_banded.ref))
    assert "(bands ✓)" in msg_banded
    assert "--bands 12" not in msg_banded

    el_plain = Element(lib.Ref(slug, 1, "t_plain"))
    el_plain.add_reading("table", cols, rows, {"reader": "diga-suite:4bit"}, "tester")
    msg_plain = G.next_line(str(el_plain.ref))
    assert "(bands ✓)" not in msg_plain
    assert "--bands 12" in msg_plain


@pytest.mark.relay_check
def test_relay_need_up_allows_offline_custom_readers_and_enforces_csic_relay(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    (tmp_path / "lib").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: None)
    monkeypatch.delenv("DIGA_VLM_PROVIDER", raising=False)

    # Explicit custom readers and non-relay cloud providers pass without CSIC relay
    relay.need_up("dig-a stream bk", reader="diga-suite:4bit")
    relay.need_up("dig-a stream bk", reader="diga-vlm:4bit")
    relay.need_up("dig-a stream bk", reader="vlm:gemini")
    relay.need_up("dig-a stream bk", reader="ocr")

    # Explicit vlm:csic and vlm (defaulting to csic) refuse when relay is down
    with pytest.raises(lib.DigaError, match="refused before it starts anything"):
        relay.need_up("dig-a stream bk", reader="vlm:csic")
    with pytest.raises(lib.DigaError, match="refused before it starts anything"):
        relay.need_up("dig-a stream bk", reader="vlm")

    # Default reader = diga-suite:4bit lets reader=None proceed offline, while vlm:csic is still refused
    monkeypatch.setattr(diga_bridge, "is_available", lambda r="diga-suite:4bit": True)
    monkeypatch.delenv("DIGA_DEFAULT_READER", raising=False)
    relay.need_up("dig-a harness run bk")
    with pytest.raises(lib.DigaError, match="refused before it starts anything"):
        relay.need_up("dig-a stream bk", reader="vlm:csic")

    # When custom readers are unavailable (default reader = vlm -> csic), reader=None refuses while relay is down
    monkeypatch.setattr(diga_bridge, "is_available", lambda r="diga-suite:4bit": False)
    with pytest.raises(lib.DigaError, match="refused before it starts anything"):
        relay.need_up("dig-a harness run bk")


def test_stepprep_prep_plan_skips_paddle_gpu_ocr_when_custom_reader_is_default(tmp_path, monkeypatch):
    slug = _make_pdf_book(tmp_path, monkeypatch, "plan-ocr-book", pages=2)
    run_dir = tmp_path / "plan_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    run = {"id": "r-plan-1", "dir": str(run_dir), "by": "tester"}

    calls: list[tuple[str, list[int]]] = []
    monkeypatch.setattr(words, "load_words", lambda s, p: None)
    monkeypatch.setattr(words, "engine_missing", lambda en, s=None: False)
    monkeypatch.setattr(words, "run_paddle_words", lambda s, todo, dpi=words.DPI: calls.append(("paddle", list(todo))) or {})
    monkeypatch.setattr(
        words,
        "run_rapid_words",
        lambda s, todo, dpi=words.DPI, workers=1: calls.append(("rapid", list(todo))) or {},
    )

    # Custom default reader -> skips GPU paddle OCR, runs CPU rapid OCR
    monkeypatch.setenv("DIGA_DEFAULT_READER", "diga-suite:4bit")
    res_custom = stepprep.prep_plan(run, slug)
    assert res_custom["enabled"] is True
    assert calls == [("rapid", [1, 2])]

    # Non-custom default reader -> keeps legacy paddle OCR preference
    calls.clear()
    monkeypatch.setenv("DIGA_DEFAULT_READER", "vlm")
    res_vlm = stepprep.prep_plan(run, slug)
    assert res_vlm["enabled"] is True
    assert calls == [("paddle", [1, 2])]


def _build_suite_table(slug: str, page: int, name: str, *, boxes_reliable: bool, verified_count: int, total_rows: int = 4,
                       blank_last_unverified: bool = False, reader: str = "diga-suite:4bit") -> tuple[Element, object]:
    import numpy as np

    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}, {"id": "c02", "name": "1851"}]
    page_gray = np.full((2000, 1500), 240, np.uint8)
    rows = []
    verified_by: dict[str, str] = {}
    confidence: dict[str, float] = {}
    fig_idx = 0
    for r_i in range(1, total_rows + 1):
        rid = f"r{r_i:03d}"
        y0 = 200.0 + (r_i - 1) * 30.0
        y1 = y0 + 14.0
        b_lbl = [60.0, y0, 180.0, y1]
        b_c01 = [300.0, y0, 380.0, y1]
        b_c02 = [440.0, y0, 520.0, y1]
        rows.append({
            "id": rid,
            "cells": {"label": f"Country {r_i}", "c01": str(100 + r_i), "c02": str(200 + r_i)},
            "cell_boxes": {"label": b_lbl, "c01": b_c01, "c02": b_c02},
        })
        # Paint dark ink at label and figure boxes so boxrules.empty passes for ink-backed boxes
        page_gray[int(y0 * 2) + 2:int(y1 * 2) - 2, int(b_lbl[0] * 1.5) + 4:int(b_lbl[2] * 1.5) - 4] = 20
        for cid, box in (("c01", b_c01), ("c02", b_c02)):
            fig_idx += 1
            is_ver = fig_idx <= verified_count
            if is_ver:
                verified_by[f"{rid}/{cid}"] = "both_families_agree"
                confidence[f"{rid}/{cid}"] = 0.96
            else:
                verified_by[f"{rid}/{cid}"] = "vlm_only"
                confidence[f"{rid}/{cid}"] = 0.72
            if not (blank_last_unverified and not is_ver and fig_idx == total_rows * 2):
                page_gray[int(y0 * 2) + 2:int(y1 * 2) - 2, int(box[0] * 1.5) + 4:int(box[2] * 1.5) - 4] = 20

    el = Element(lib.Ref(slug, page, name))
    method: dict = {"reader": reader, "family": "diga-multi-family" if reader.startswith("diga-suite") else "vlm"}
    if reader.startswith("diga-suite"):
        method.update({"boxes_reliable": boxes_reliable, "verified_by": verified_by, "confidence": confidence})
    el.add_reading("table", cols, rows, method, "tester")
    return el, page_gray


def test_diga_suite_box_rules_ready_and_targeted_placement(tmp_path, monkeypatch):
    slug = _make_pdf_book(tmp_path, monkeypatch, "suite-boxrules-book", pages=1)
    monkeypatch.delenv("DIGA_BOX_RULES", raising=False)
    monkeypatch.setattr(pin, "char_size", lambda s, p: (8.0, 12.0))

    # Case 1: >=85% verified (7/8 = 87.5%) and boxes_reliable=True -> targeted boxrules passes without --reviewed
    el_ok, gray_ok = _build_suite_table(slug, 1, "t_ok", boxes_reliable=True, verified_count=7, total_rows=4)
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_ok)
    side_ok = pin.pin_from_reading(el_ok, by="tester")
    assert side_ok is not None
    assert H._diga_suite_box_rules_ready(el_ok, el_ok.state(), side_ok) is True
    probs_ok = H.placement_problems(el_ok)
    assert probs_ok == []

    # Case 2: >=85% verified (7/8) but the 1 unverified cell sits on blank paper -> targeted boxrules flags ONLY that cell
    el_flag, gray_flag = _build_suite_table(
        slug, 1, "t_flag", boxes_reliable=True, verified_count=7, total_rows=4, blank_last_unverified=True,
    )
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_flag)
    side_flag = pin.pin_from_reading(el_flag, by="tester")
    assert H._diga_suite_box_rules_ready(el_flag, el_flag.state(), side_flag) is True
    probs_flag = H.placement_problems(el_flag)
    assert any("boxes the box rules flag" in p and "r004/c02" in p for p in probs_flag)
    assert not any("nobody looked at its boxes" in p for p in probs_flag)

    # Case 3: boxes_reliable=False -> still requires whole-page --reviewed
    el_unrel, gray_unrel = _build_suite_table(slug, 1, "t_unrel", boxes_reliable=False, verified_count=8, total_rows=4)
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_unrel)
    side_unrel = pin.pin_from_reading(el_unrel, by="tester")
    assert H._diga_suite_box_rules_ready(el_unrel, el_unrel.state(), side_unrel) is False
    probs_unrel = H.placement_problems(el_unrel)
    assert any("nobody looked at its boxes" in p for p in probs_unrel)

    # Case 4: <85% verified (6/8 = 75%) -> still requires whole-page --reviewed
    el_low, gray_low = _build_suite_table(slug, 1, "t_low", boxes_reliable=True, verified_count=6, total_rows=4)
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_low)
    side_low = pin.pin_from_reading(el_low, by="tester")
    assert H._diga_suite_box_rules_ready(el_low, el_low.state(), side_low) is False
    probs_low = H.placement_problems(el_low)
    assert any("nobody looked at its boxes" in p for p in probs_low)

    # Case 5: <4 figure cells -> not eligible
    el_small, gray_small = _build_suite_table(slug, 1, "t_small", boxes_reliable=True, verified_count=2, total_rows=1)
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_small)
    side_small = pin.pin_from_reading(el_small, by="tester")
    assert H._diga_suite_box_rules_ready(el_small, el_small.state(), side_small) is False

    # Case 6: legacy vlm table pinned via OCR/hand (not diga-suite) -> not eligible, requires --reviewed
    el_vlm, gray_vlm = _build_suite_table(slug, 1, "t_vlm", boxes_reliable=False, verified_count=0, total_rows=4, reader="vlm")
    monkeypatch.setattr(pin, "_page_gray", lambda s, p, dpi=300: gray_vlm)
    st_vlm = el_vlm.state()
    lib.write_json(pin.sidecar_path(el_vlm), {
        "version": st_vlm["version"], "fp": pin.fingerprint(st_vlm), "code": pin.PIN_CODE, "engines": ["rapid"],
        "cells": [
            {"row": r, "col": c, "box": [100.0 + i * 50, 200.0, 140.0 + i * 50, 214.0], "how": "token", "status": "traced"}
            for r, cs in st_vlm["rows"].items() for i, c in enumerate(cs)
        ],
        "counts": {"figures": 8, "boxed": 8},
    })
    assert H._diga_suite_box_rules_ready(el_vlm) is False
    assert any("nobody looked at its boxes" in p for p in H.placement_problems(el_vlm))


def test_should_pre_read_local_blocks_gating(tmp_path, monkeypatch):
    from diga import coverage, unitprep

    slug = _make_pdf_book(tmp_path, monkeypatch, "local-blocks-book", pages=1)
    monkeypatch.setenv("DIGA_DEFAULT_READER", "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)

    el_t1, _ = _build_suite_table(slug, 1, "t1", boxes_reliable=True, verified_count=8, total_rows=4)
    pin.pin_from_reading(el_t1, by="tester")

    # Single diga-suite table with only header-zone unheld lines -> False (avoid unnecessary text element)
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {
        "available": True,
        "unheld": [{"key": "h1", "y": 100, "text": "Header 1"}, {"key": "h2", "y": 150, "text": "Header 2"}],
    })
    monkeypatch.setattr(coverage, "answered", lambda s, cov: (cov["unheld"], []))
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": True}) is False

    # Single diga-suite table with >=3 body unheld lines -> True
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {
        "available": True,
        "unheld": [
            {"key": "b1", "y": 500, "text": "Note line 1"},
            {"key": "b2", "y": 520, "text": "Note line 2"},
            {"key": "b3", "y": 540, "text": "Note line 3"},
        ],
    })
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": True}) is True

    # Opt-out via pre_blocks=False or DIGA_PRE_BLOCKS=0
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": False}) is False
    monkeypatch.setenv("DIGA_PRE_BLOCKS", "0")
    assert unitprep.config()["pre_blocks"] is False
    monkeypatch.delenv("DIGA_PRE_BLOCKS", raising=False)

    # Server down -> False
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: False)
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1], {"pre_read": True, "pre_blocks": True}) is False
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)

    # Multiple parts (head exists) -> True even with 0 body unheld lines
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {"available": True, "unheld": []})
    el_head = Element(lib.Ref(slug, 1, "head"))
    el_head.add_reading("text", [{"id": "text", "name": "text"}], [{"id": "r001", "cells": {"text": "HEAD"}}], {"reader": "diga-vlm:4bit"}, "tester")
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1, el_head], {"pre_read": True, "pre_blocks": True}) is True

    # Once text element exists -> False
    el_txt = Element(lib.Ref(slug, 1, "text"))
    el_txt.add_reading("text", [{"id": "text", "name": "text"}], [{"id": "b001", "cells": {"text": "HEAD"}}], {"reader": "diga-vlm:4bit", "blocks": True}, "tester")
    assert unitprep._should_pre_read_local_blocks(slug, 1, [el_t1, el_head, el_txt], {"pre_read": True, "pre_blocks": True}) is False


def test_clean_effort_selection_and_retry_escalation(tmp_path, monkeypatch):
    import json

    slug = _make_pdf_book(tmp_path, monkeypatch, "clean-effort-book", pages=2)
    sdir = lib.source_dir(slug)
    (sdir / "harness.toml").write_text(
        '[method]\nbrief = "brief.md"\n[done]\n[[unit]]\nid = "u1"\ntitle = "U1"\npages = [1, 2]\nelement = "t1"\n',
        encoding="utf-8",
    )
    (sdir / "brief.md").write_text("Brief\n", encoding="utf-8")
    monkeypatch.delenv("DIGA_CLEAN_EFFORT", raising=False)

    cfg = runner.config()
    # Direct unit checks of _page_worker_effort
    clean_p = {"page": 1, "problems": 3, "failing_sums": 0, "diga_suite": True, "boxes_reliable": True}
    assert runner._page_worker_effort(slug, 1, clean_p, "medium", cfg) == "low"
    assert runner._page_worker_effort(slug, 1, {**clean_p, "problems": 4}, "medium", cfg) == "medium"
    assert runner._page_worker_effort(slug, 1, {**clean_p, "failing_sums": 1}, "medium", cfg) == "medium"
    assert runner._page_worker_effort(slug, 1, {**clean_p, "boxes_reliable": False}, "medium", cfg) == "medium"
    assert runner._page_worker_effort(slug, 1, {**clean_p, "diga_suite": False}, "medium", cfg) == "medium"
    cfg_off = {**cfg, "unit_prep": {**(cfg.get("unit_prep") or {}), "clean_effort": "off"}}
    assert runner._page_worker_effort(slug, 1, clean_p, "medium", cfg_off) == "medium"

    # End-to-end _execute_parallel_unit: p1 runs sonnet@low then escalates to sonnet@medium on retry; p2 runs sonnet@medium
    rdir = tmp_path / "run_ce"
    (rdir / "prep").mkdir(parents=True, exist_ok=True)
    (rdir / "prep" / "p1.md").write_text("# p1\n", encoding="utf-8")
    (rdir / "prep" / "p2.md").write_text("# p2\n", encoding="utf-8")
    run = {
        "id": "r-ce-1", "kind": "unit", "slug": slug, "unit": "u1", "program": "claude",
        "model": "sonnet", "effort": "medium", "budget_usd": 0, "timeout_s": 60,
        "by": "claude subagent (sonnet, u1)", "dir": str(rdir),
    }
    prep = {
        "enabled": True,
        "pages": [
            {"page": 1, "problems": 2, "failing_sums": 0, "diga_suite": True, "boxes_reliable": True},
            {"page": 2, "problems": 2, "failing_sums": 1, "diga_suite": True, "boxes_reliable": True},
        ],
    }

    launched: list[tuple[str, str, str | None]] = []

    def fake_subworker_cmd(run_, cfg_, sys_f, sid, tools=None, disable_hooks=False, model=None, effort=None):
        return ["fake-claude", "--model", str(model), "--effort", str(effort)]

    def fake_launch(cmd, prompt_txt, env, folder, timeout):
        model_val = cmd[cmd.index("--model") + 1]
        effort_val = cmd[cmd.index("--effort") + 1]
        launched.append((folder.name, model_val, effort_val))
        (folder / "transcript.jsonl").write_text(json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "total_cost_usd": 0.01,
            "usage": {"input_tokens": 10, "output_tokens": 5},
            "structured_output": {"status": "done", "summary": "ok", "harness": "nothing", "not_verified": ""},
        }) + "\n", encoding="utf-8")
        return 0

    verify_calls = {"p1": 0}

    def fake_verify(s, u, h_, fresh=False, report=None):
        ps = u.get("pages") or []
        if ps == [1]:
            verify_calls["p1"] += 1
            return ["p1 needs follow-up"] if verify_calls["p1"] == 1 else []
        return []

    monkeypatch.setattr(runner, "_subworker_command", fake_subworker_cmd)
    monkeypatch.setattr(runner, "launch_claude", fake_launch)
    monkeypatch.setattr(runner, "_wait_cache_warm", lambda *a, **kw: None)
    monkeypatch.setattr(runner, "dig_a", lambda r_, args, **kw: {"exit": 0, "out": "accepted"})
    monkeypatch.setattr(H, "verify", fake_verify)

    rc = runner._execute_parallel_unit(run, "prompt", cfg, rdir, prep)
    assert rc == 0
    by_dir = {name: (m, e) for name, m, e in launched}
    assert by_dir["p1"] == ("sonnet", "low")
    assert by_dir["p2"] == ("sonnet", "medium")
    assert by_dir["p1_retry"] == ("sonnet", "medium")
