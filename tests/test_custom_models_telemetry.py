"""Telemetry, cost, progress, and timeline coverage for local neural readers
(`diga-suite`, `diga-suite:4bit`, `diga-vlm`, `diga-vlm:4bit`). Pure non-torch tests."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import pytest

from diga import cost, lib, progress as P, timeline
from diga.element import Element

SESSION = "sess-local"


def _jsonl_line(**data) -> str:
    return json.dumps(data, separators=(",", ":")) + "\n"


def _assistant_msg(mid: str, timestamp: str, model: str = "claude-sonnet-5-5",
                   inp: int = 10, w5: int = 1000, cr: int = 0, out: int = 100,
                   tool: str | None = None, agent: str = "a1") -> str:
    content = ([{"type": "tool_use", "id": f"tu-{mid}", "name": "Bash", "input": {"command": tool}}]
               if tool else [{"type": "text", "text": "ok"}])
    return _jsonl_line(
        type="assistant",
        sessionId=SESSION,
        agentId=agent,
        timestamp=timestamp,
        message={
            "id": mid,
            "model": model,
            "content": content,
            "usage": {
                "input_tokens": inp,
                "cache_creation_input_tokens": w5,
                "cache_read_input_tokens": cr,
                "output_tokens": out,
                "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": 0},
            },
        },
    )


def _make_cost_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    lib_dir = tmp_path / "library"
    book = lib_dir / "sources" / "bk"
    book.mkdir(parents=True)
    (book / "harness.toml").write_text(
        '[[unit]]\nid = "u1"\npages = [5, 6]\n\n[[unit]]\nid = "u2"\npages = [7]\n',
        encoding="utf-8",
    )
    by = "claude subagent (sonnet, bk wave1 A) for tester"
    events = [
        ("claimed", "u1", "2026-11-12T10:10:00+00:00"),
        ("done", "u1", "2026-11-12T10:20:00+00:00"),
        ("claimed", "u2", "2026-11-12T10:20:30+00:00"),
        ("done", "u2", "2026-11-12T10:30:00+00:00"),
    ]
    with (book / "harness-log.jsonl").open("w", encoding="utf-8") as fh:
        for ev, uid, at in events:
            fh.write(json.dumps({"event": ev, "unit": uid, "at": at, "by": by.removesuffix(" for tester")}) + "\n")

    root = tmp_path / "projects" / "-home"
    sub = root / SESSION / "subagents"
    sub.mkdir(parents=True)
    prompt = f'Work in {tmp_path}. export DIGA_BY="{by}"'
    with (sub / "agent-a1.jsonl").open("w", encoding="utf-8") as fh:
        fh.write(_jsonl_line(type="user", sessionId=SESSION, agentId="a1", timestamp="2026-11-12T10:00:00Z",
                             cwd=str(tmp_path), message={"role": "user", "content": prompt}))
        fh.write(_assistant_msg("m1", "2026-11-12T10:05:00Z", tool="dig-a harness next bk"))
        fh.write(_assistant_msg("m2", "2026-11-12T10:15:00Z", tool="dig-a read bk/p5/t1"))
        fh.write(_assistant_msg("m3", "2026-11-12T10:25:00Z", tool="dig-a read bk/p7/t1"))
    (sub / "agent-a1.meta.json").write_text(json.dumps({"description": "bk wave 1", "model": "sonnet"}), encoding="utf-8")

    monkeypatch.setenv("DIGA_HOME", str(lib_dir))
    monkeypatch.setenv("DIGA_TRANSCRIPTS", str(tmp_path / "projects"))
    return book, by


def _write_reading(book: Path, page: str, elem: str, name: str, payload: dict) -> Path:
    rd = book / "pages" / page / elem / "readings"
    rd.mkdir(parents=True, exist_ok=True)
    p = rd / f"{name}.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


# ---- cost.py ---------------------------------------------------------------------------------------------------------------------


def test_cost_tracks_local_models_in_local_sec_with_zero_api_cost(tmp_path, monkeypatch, capsys):
    book, by = _make_cost_world(tmp_path, monkeypatch)

    # u1: one cloud VLM call + two local neural readings (diga-suite:4bit and diga-vlm:4bit)
    _write_reading(book, "0005", "t1", "vlm-1", {
        "pdf_pages": [5],
        "made": "2026-11-12T10:12:00+00:00",
        "by": by,
        "method": {"reader": "vlm", "provider": "gemini", "model": "gemini-3.8-flash",
                   "usage": {"input_tokens": 900, "output_tokens": 50}},
    })
    _write_reading(book, "0005", "t1", "suite-1", {
        "pdf_pages": [5],
        "made": "2026-11-12T10:13:00+00:00",
        "by": by,
        "method": {
            "reader": "diga-suite:4bit",
            "family": "diga-multi-family",
            "model": "diga-suite:4bit-v1",
            "timings": {"restore_s": 0.4, "vlm_s": 8.2, "cell_ocr_s": 1.1, "arbitrate_s": 0.3, "total_s": 10.0},
        },
    })
    _write_reading(book, "0006", "t2", "dvlm-1", {
        "pdf_pages": [6],
        "made": "2026-11-12T10:14:00+00:00",
        "by": by,
        "method": {
            "reader": "diga-vlm:4bit",
            "family": "diga-vlm",
            "model": "diga-vlm:4bit-v1",
            "timings": {"vlm_s": 4.2, "total_s": 4.2},
        },
    })

    # u2: local-only readings (stage-sum fallback without total_s, plus text reading with no timings)
    _write_reading(book, "0007", "t1", "suite-full", {
        "pdf_pages": [7],
        "made": "2026-11-12T10:22:00+00:00",
        "by": by,
        "method": {
            "reader": "diga-suite",
            "family": "diga-multi-family",
            "model": "diga-suite-v1",
            "timings": {"vlm_s": 6.5, "cell_ocr_s": 1.5},
        },
    })
    _write_reading(book, "0007", "txt1", "dvlm-full", {
        "pdf_pages": [7],
        "made": "2026-11-12T10:23:00+00:00",
        "by": by,
        "method": {
            "reader": "diga-vlm",
            "family": "diga-vlm",
            "model": "diga-vlm-v1",
        },
    })

    # Unattributed local reading outside any unit window (e.g. benchmark/standalone)
    _write_reading(book, "p0009", "t9", "suite-outside", {
        "pdf_pages": [],
        "made": "2026-11-12T11:30:00+00:00",
        "by": "standalone",
        "method": {
            "reader": "diga-suite:4bit",
            "model": "diga-suite:4bit-v1",
            "timings": {"total_s": 12.5},
        },
    })

    B = cost.build(None)
    A = cost.attribute(B)
    units = {u["unit"]: u for u in A["units"]}
    one_msg = cost.price_of("claude-sonnet-5-5", {"input": 10, "cache_write_5m": 1000, "cache_write_1h": 0, "cache_read": 0, "output": 100})

    # Local readings do not add remote API cost and are never counted as missing-usage cloud VLM calls
    assert units["u1"]["usd"] == pytest.approx(one_msg)
    assert units["u1"]["vlm"] == {
        "calls": 1, "input_tokens": 900, "output_tokens": 50,
        "skims": 0, "without_usage": 0, "models": {"gemini-3.8-flash": 1},
    }
    assert units["u1"]["local_sec"]["diga-suite:4bit_gpu"] == pytest.approx(10.0)
    assert units["u1"]["local_sec"]["diga-vlm:4bit_gpu"] == pytest.approx(4.2)
    assert units["u1"]["local_models"] == {"diga-suite:4bit-v1": 1, "diga-vlm:4bit-v1": 1}

    assert units["u2"]["usd"] == pytest.approx(one_msg)
    assert units["u2"]["vlm"] == {
        "calls": 0, "input_tokens": 0, "output_tokens": 0,
        "skims": 0, "without_usage": 0, "models": {},
    }
    assert units["u2"]["local_sec"]["diga-suite_gpu"] == pytest.approx(8.0)
    assert units["u2"]["local_sec"]["diga-vlm_gpu"] == pytest.approx(0.0)
    assert units["u2"]["local_models"] == {"diga-suite-v1": 1, "diga-vlm-v1": 1}

    # Outside-window local reading goes to local_unattributed, never vlm_unattributed
    assert A["local_unattributed"]["bk"]["diga-suite:4bit_gpu"] == pytest.approx(12.5)
    assert "bk" not in A["vlm_unattributed"]

    # Every local neural model key matches the viewer GPU regex (/gpu|layout|pin/)
    for uid in ("u1", "u2"):
        for kind in units[uid]["local_sec"]:
            assert re.search(r"gpu|layout|pin", kind), kind

    # Book totals aggregate local_sec cleanly without inflating cloud vlm_calls
    totals = cost.book_totals(B, A, (None, None))["bk"]
    assert totals["vlm_calls"] == 1
    assert totals["local_sec"]["diga-suite:4bit_gpu"] == pytest.approx(10.0)
    assert totals["local_sec"]["diga-vlm:4bit_gpu"] == pytest.approx(4.2)
    assert totals["local_sec"]["diga-suite_gpu"] == pytest.approx(8.0)

    # CLI units report writes costs.jsonl and surfaces GPU seconds & local models
    assert cost.main(["units", "bk", "--days", "3650"]) == 0
    out = capsys.readouterr().out
    assert "diga-suite:4bit-v1 x1" in out
    assert "diga-suite-v1 x1" in out
    rows = {r["unit"]: r for r in cost.stored("bk")}
    assert rows["u1"]["local_sec"]["diga-suite:4bit_gpu"] == 10.0
    assert rows["u2"]["local_models"] == {"diga-suite-v1": 1, "diga-vlm-v1": 1}


def test_cost_preserves_cloud_vlm_without_usage_tracking(tmp_path, monkeypatch):
    book, by = _make_cost_world(tmp_path, monkeypatch)
    _write_reading(book, "0005", "t1", "vlm-no-usage", {
        "pdf_pages": [5],
        "made": "2026-11-12T10:12:00+00:00",
        "by": by,
        "method": {"reader": "vlm", "provider": "csic", "model": "default/llm"},
    })
    _write_reading(book, "0005", "t1", "local-no-usage", {
        "pdf_pages": [5],
        "made": "2026-11-12T10:13:00+00:00",
        "by": by,
        "method": {"reader": "diga-suite:4bit", "model": "diga-suite:4bit-v1", "timings": {"total_s": 7.5}},
    })
    A = cost.attribute(cost.build(None))
    u1 = next(u for u in A["units"] if u["unit"] == "u1")
    assert u1["vlm"]["calls"] == 1
    assert u1["vlm"]["without_usage"] == 1
    assert u1["local_sec"]["diga-suite:4bit_gpu"] == pytest.approx(7.5)


# ---- progress.py -----------------------------------------------------------------------------------------------------------------


def _setup_book(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    lib_dir = tmp_path / "library"
    src_dir = lib_dir / "sources" / "bk"
    src_dir.mkdir(parents=True)
    (src_dir / "source.json").write_text(json.dumps({
        "slug": "bk", "title": "Book", "sha256": "abc123", "pdf_pages": 5,
    }), encoding="utf-8")
    monkeypatch.setenv("DIGA_HOME", str(lib_dir))
    return lib_dir


def _add_table_element(slug: str, page: int, elem_name: str, method: dict, wrong_val: str = "999") -> Element:
    el = Element(lib.Ref.parse(f"{slug}/p{page}/{elem_name}"))
    cols = [{"id": "label", "name": "Region"}, {"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    rows = [
        {"id": "r001", "cells": {"label": "North", "a": wrong_val, "b": "20"}},
        {"id": "r002", "cells": {"label": "South", "a": "30", "b": "40"}},
    ]
    el.add_reading("table", cols, rows, method, by="tester")
    el.correct("r001", "a", "10", reason="misread", by="tester", seen="10")
    return el


def test_progress_counts_local_models_as_vision_first_readings(tmp_path, monkeypatch):
    _setup_book(tmp_path, monkeypatch)
    t = [dt.datetime(2027, 2, 1, 10, 0, tzinfo=dt.timezone.utc)]

    def tick() -> str:
        t[0] += dt.timedelta(minutes=1)
        return t[0].isoformat(timespec="seconds")

    monkeypatch.setattr(lib, "now", tick)

    _add_table_element("bk", 1, "t_suite4", {"reader": "diga-suite:4bit", "model": "diga-suite:4bit-v1"})
    _add_table_element("bk", 1, "t_vlm4", {"reader": "diga-vlm:4bit", "model": "diga-vlm:4bit-v1"})
    _add_table_element("bk", 1, "t_suite", {"reader": "diga-suite", "model": "diga-suite-v1"})
    _add_table_element("bk", 1, "t_vlm_local", {"reader": "diga-vlm", "model": "diga-vlm-v1"})
    _add_table_element("bk", 1, "t_cloud", {"reader": "vlm", "prompt_version": "2026-11-24a"})
    _add_table_element("bk", 1, "t_typed", {"reader": "import"})

    F = P.facts("bk")
    by_ref = {f["ref"]: f for f in F["first"]}
    assert by_ref["bk/p1/t_suite4"]["vlm"] is True
    assert by_ref["bk/p1/t_vlm4"]["vlm"] is True
    assert by_ref["bk/p1/t_suite"]["vlm"] is True
    assert by_ref["bk/p1/t_vlm_local"]["vlm"] is True
    assert by_ref["bk/p1/t_cloud"]["vlm"] is True
    assert by_ref["bk/p1/t_typed"]["vlm"] is False

    w = P.window(F, 0, float("inf"))
    # 5 vision-model tables x 4 figures each = 20 figures, 5 wrong -> 0.25
    assert w["first_vlm"] == [5, 20, 5]
    assert w["first_error_vlm"] == pytest.approx(0.25)
    # 6 total tables x 4 figures each = 24 figures, 6 wrong -> 0.25
    assert w["first_all"] == [6, 24, 6]
    assert w["first_error_all"] == pytest.approx(0.25)


def test_progress_ranked_includes_local_model_first_readings_as_drivers(tmp_path, monkeypatch):
    _setup_book(tmp_path, monkeypatch)
    from diga import harness as H

    def wave(start: str, end: str, wrong: int, total: int) -> dict:
        return {"units": 3, "from": start, "to": end, "first_error_vlm": wrong / total,
                "first_vlm": [wrong, total, 1], "after_reviewer": 0}

    ws = [
        wave("2027-02-01T00:00+00:00", "2027-02-02T00:00+00:00", 5, 500),
        wave("2027-02-02T00:00+00:00", "2027-02-03T00:00+00:00", 40, 500),
    ]
    monkeypatch.setattr(P, "book_progress", lambda slug, by, F=None: ws)
    monkeypatch.setattr(P, "open_requests", lambda: [])
    monkeypatch.setattr(H, "project_reach_causes", lambda: [])
    monkeypatch.setattr(P, "legacy_gaps", lambda slug, F=None: {"no_structure": 0, "not_pinned": 0})
    monkeypatch.setattr(H, "books", lambda: ["bk"])

    F = {
        "slug": "bk",
        "first": [
            {"at": P.ts("2027-02-02T12:00:00+00:00"), "vlm": P.is_vision_reader("diga-suite:4bit"),
             "total": 500, "wrong": 40, "ref": "bk/p12/tab1"},
        ],
    }
    item = next(x for x in P.ranked([F]) if x["id"] == "bk first_error_vlm")
    assert "1.0% → 8.0%" in item["text"]
    assert "p12/tab1 40/500" in item["text"]


# ---- timeline.py -----------------------------------------------------------------------------------------------------------------


def test_timeline_formats_local_readers_with_model_and_timings(tmp_path, monkeypatch):
    _setup_book(tmp_path, monkeypatch)
    cols = [{"id": "label", "name": "Region"}, {"id": "a", "name": "A"}]

    def rows_with(val: str) -> list[dict]:
        return [{"id": "r001", "cells": {"label": "North", "a": val}},
                {"id": "r002", "cells": {"label": "South", "a": "20"}}]

    el = Element(lib.Ref.parse("bk/p1/t1"))
    el.add_reading("table", cols, rows_with("10"), {
        "reader": "diga-suite:4bit",
        "model": "diga-suite:4bit-v1",
        "timings": {"restore_s": 0.4, "vlm_s": 8.2, "cell_ocr_s": 1.1, "arbitrate_s": 0.3, "total_s": 10.0},
    }, by="agent")
    el.add_reading("table", cols, rows_with("11"), {
        "reader": "diga-vlm:4bit",
        "model": "diga-vlm:4bit-v1",
        "timings": {"vlm_s": 4.2, "total_s": 4.2},
    }, by="agent")
    el.add_reading("table", cols, rows_with("12"), {
        "reader": "diga-suite",
        "model": "diga-suite-v1",
    }, by="agent")
    el.add_reading("table", cols, rows_with("13"), {
        "reader": "diga-vlm",
        "timings": {"total_s": 3.5},
    }, by="agent")
    el.add_reading("table", cols, rows_with("14"), {
        "reader": "vlm",
        "model": "gemini-3.8-flash",
    }, by="agent")

    res = timeline.steps("bk/p1/t1")
    read_steps = [s for s in res["steps"] if s["kind"] == "reading"]
    assert len(read_steps) == 5

    # 1. diga-suite:4bit with full timings breakdown
    s0 = read_steps[0]
    assert "Reading 1 by dig-a suite (4-bit) [diga-suite:4bit-v1, 10.0s (restore 0.4s, vlm 8.2s, cell 1.1s, arbitrate 0.3s)]" in s0["text"]
    assert s0["read"]["model"] == "diga-suite:4bit-v1"
    assert s0["read"]["timings"]["total_s"] == 10.0

    # 2. diga-vlm:4bit with single-stage timing
    s1 = read_steps[1]
    assert "Reading 2 by dig-a VLM (4-bit) [diga-vlm:4bit-v1, 4.2s]" in s1["text"]

    # 3. diga-suite with model only (no timings)
    s2 = read_steps[2]
    assert "Reading 3 by dig-a suite [diga-suite-v1]" in s2["text"]

    # 4. diga-vlm with timings only (no model)
    s3 = read_steps[3]
    assert "Reading 4 by dig-a VLM [3.5s]" in s3["text"]

    # 5. Existing cloud vlm wording preserved unchanged
    s4 = read_steps[4]
    assert s4["text"] == "Reading 5 by the vision model, the whole table (2 lines): compared with the table cell by cell, not taken as it"

    # Fallback when no model or timings are recorded, and stage-sum fallback without total_s
    el2 = Element(lib.Ref.parse("bk/p1/t2"))
    el2.add_reading("table", cols, rows_with("1"), {"reader": "diga-suite:4bit"}, by="agent")
    el2.add_reading("table", cols, rows_with("2"), {
        "reader": "diga-suite:4bit",
        "model": "diga-suite:4bit-v1",
        "timings": {"restore_s": 0.5, "vlm_s": 3.5},
    }, by="agent")
    steps2 = [s for s in timeline.steps("bk/p1/t2")["steps"] if s["kind"] == "reading"]
    assert steps2[0]["text"] == "Reading 1 by dig-a suite (4-bit), the whole table (2 lines): the table stands on it"
    assert "dig-a suite (4-bit) [diga-suite:4bit-v1, 4.0s (restore 0.5s, vlm 3.5s)]" in steps2[1]["text"]


def test_progress_vision_reader_classification_edge_cases():
    for r in ("vlm", "vlm (2026-11-24a)", "vlm:gemini", "diga-suite", "diga-suite:4bit", "diga-vlm", "diga-vlm:4bit"):
        assert P.is_vision_reader(r) is True, r
    for r in ("import", "typed", "agent", "ocr", "textlayer", "diga-cell", "", None):
        assert P.is_vision_reader(r) is False, r
