"""Tests for unitprep, batch `dig-a do`, single-page dry-run, 1-col pin, and page-scope gating."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from diga import cli, coverage, element, harness as H, items as I, lib, pin, runner, unitprep


def _make_book(tmp_path: Path, monkeypatch, slug: str = "demo"):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    monkeypatch.setenv("DIGA_MAINTAINER", "test")
    monkeypatch.setenv("DIGA_BY", "tester")
    sdir = tmp_path / "sources" / slug
    (sdir / "pages").mkdir(parents=True, exist_ok=True)
    lib.write_json(sdir / "source.json", {
        "slug": slug, "title": "Demo", "pdf_pages": 4, "text_layer": False, "blob": "none", "sha256": "0" * 64,
    })
    lib.append_jsonl(sdir / "map.jsonl", lambda ex: {
        "id": "m001", "kind": "furniture", "title": "Page furniture", "pdf_pages": [1, 2],
    })
    lib.append_jsonl(sdir / "map.jsonl", lambda ex: {
        "id": "m002", "kind": "table", "label": "1", "title": "Wheat", "pdf_pages": [1],
    })
    return sdir


def test_do_runs_batch_and_enforces_errors(tmp_path, monkeypatch, capsys):
    _make_book(tmp_path, monkeypatch)
    el = element.Element(lib.Ref("demo", 1, "t1"))
    el.add_reading("table", [{"id": "label", "name": "Country"}, {"id": "y1", "name": "1950"}],
                   [{"id": "r001", "cells": {"label": "France", "y1": "100"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    batch = tmp_path / "cmds.txt"
    batch.write_text("\n".join([
        "# comment line",
        "dig-a name demo/p1/t1 --printed 'Table 1 · Wheat'",
        "part demo/p1/t1 --of m002 --as table",
        "do -c 'sources'",
    ]) + "\n", encoding="utf-8")
    rc = cli.main(["do", "--file", str(batch)])
    out = capsys.readouterr()
    assert rc == 1
    assert "do: 2 ok, 1 failed" in out.out
    assert "nested do is not allowed" in out.err
    assert el.state()["name"] == "Table 1 · Wheat"
    assert I.part_of(el)["item"] == "m002"


def test_pin_infers_sole_column_on_one_col_element(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch)
    el = element.Element(lib.Ref("demo", 1, "notes"))
    el.add_reading("text", [{"id": "text", "name": "text"}],
                   [{"id": "r001", "cells": {"text": "Footnote 1."}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    rc = cli.main(["pin", "demo/p1/notes/r001", "--box", "10", "800", "400", "820"])
    assert rc == 0
    boxes = pin.agent_boxes(el, el.state())
    assert ("r001", "text") in boxes


def test_unitprep_auto_name_and_part(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch)
    head = element.Element(lib.Ref("demo", 1, "head"))
    head.add_reading("text", [{"id": "text", "name": "text"}],
                     [{"id": "r001", "cells": {"text": "TABLE 1. WHEAT"}}],
                     {"reader": "vlm", "model": "m"}, "tester")
    t1 = element.Element(lib.Ref("demo", 1, "t1"))
    t1.add_reading("table", [{"id": "label", "name": "Country"}, {"id": "v", "name": "V"}],
                   [{"id": "r001", "cells": {"label": "A", "v": "10"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    els = [head, t1]
    mp = lib.read_map("demo")
    named = unitprep.auto_name_page("demo", 1, els, mp, "unit-prep")
    parted = unitprep.auto_part_page("demo", 1, els, mp, "unit-prep")
    assert len(named) == 2
    assert head.state()["name"] == "Page heading"
    assert "Table 1" in t1.state()["name"]
    assert len(parted) == 2
    assert I.part_of(head)["item"] == "m001"
    assert I.part_of(t1)["item"] == "m002"


def test_page_scope_blocks_cross_page_write(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch)
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    rdir = lib.home() / "runs" / "demo" / "20261210T000000-u1-abcd"
    rdir.mkdir(parents=True, exist_ok=True)
    run = {"id": "20261210T000000-u1-abcd", "kind": "unit", "slug": "demo", "unit": "u1",
           "pages": [1, 2], "status": "running", "pid": os.getpid(), "dir": str(rdir)}
    (rdir / "run.json").write_text(json.dumps(run), encoding="utf-8")
    monkeypatch.setenv("DIGA_RUN", run["id"])
    monkeypatch.setenv("DIGA_PAGE_SCOPE", "1")
    a_ok = cli._parse(["name", "demo/p1/t1", "--ours", "Table 1"])
    runner.gate_check(a_ok, ["name", "demo/p1/t1", "--ours", "Table 1"])
    a_bad = cli._parse(["name", "demo/p2/t1", "--ours", "Table 2"])
    with pytest.raises(lib.DigaError, match="owns pdf 1 only"):
        runner.gate_check(a_bad, ["name", "demo/p2/t1", "--ours", "Table 2"])


def test_coverage_once_deduplicates_overlapping_tokens():
    toks = [
        {"text": "123", "f": "123", "box": [100.0, 200.0, 140.0, 212.0], "y": 206.0, "conf": 0.90},
        {"text": "128", "f": "128", "box": [101.0, 200.5, 139.0, 212.5], "y": 206.5, "conf": 0.95},
        {"text": "456", "f": "456", "box": [200.0, 200.0, 240.0, 212.0], "y": 206.0, "conf": 0.92},
    ]
    out, aside = coverage._once(toks)
    assert len(out) == 2
    assert set(out[0]["alts"]) == {"123", "128"}
    assert out[0]["conf"] == 0.95
    assert out[1]["f"] == "456"
    assert aside == {"unsure": 0, "upright": 0, "summed": 0}


def test_auto_unplace_head_parts_marks_nonprinted_metadata(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch)
    hd = element.Element(lib.Ref("demo", 1, "head"))
    hd.add_reading("table", [{"id": "part", "name": "part"}, {"id": "text", "name": "text"}],
                   [{"id": "r001", "cells": {"part": "page", "text": "142"}},
                    {"id": "r002", "cells": {"part": "running_head", "text": "CROPS"}},
                    {"id": "r003", "cells": {"part": "title", "text": "TABLE 1"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    n = unitprep._auto_unplace_head_parts(hd, hd.state(), "demo", 1, "unit-prep")
    assert n == 3
    reasons = pin.unplaced_reasons(hd, hd.state())
    assert ("r001", "part") in reasons and ("r002", "part") in reasons and ("r003", "part") in reasons


def test_viewer_attention_treats_sum_first_look_as_settled(tmp_path, monkeypatch):
    from diga import firstlook, viewer
    _make_book(tmp_path, monkeypatch)
    el = element.Element(lib.Ref("demo", 1, "t1"))
    el.add_reading("table", [{"id": "label", "name": "C"}, {"id": "v", "name": "V"}],
                   [{"id": "r001", "cells": {"label": "A", "v": "100"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    st = el.state()
    lib.write_json(pin.sidecar_path(el), {
        "version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE,
        "cells": [{"row": "r001", "col": "v", "box": [100, 100, 150, 115], "status": "near", "how": "token", "token": "106"}],
        "counts": {"figures": 1, "boxed": 1},
    })
    assert len(firstlook.places(el)) == 1
    el.first_look("r001", "v", "tester", "sum", "sum closes", tried=["the sums"])
    assert firstlook.places(el) == []
    att, _ = viewer.element_attention(el)
    assert all(not e.get("for_agent") for e in att)


def test_firstlook_run_many_batches_across_elements(tmp_path, monkeypatch):
    from diga import firstlook
    _make_book(tmp_path, monkeypatch)
    calls = []

    class FakeX:
        def crossread(self, cells, provider=None):
            calls.append(len(cells))
            return [{"el": el, "ref": f"{el.ref}/{r}/{c}", "row": r, "col": c,
                     "vlm": {"text": "100"}, "ocr": {"paddle": "100"}, "verdict": "agree", "why": "ok"}
                    for el, r, c in cells]

    monkeypatch.setattr(firstlook, "crossread_available", lambda: FakeX())
    els = []
    for p in (1, 2):
        el = element.Element(lib.Ref("demo", p, "t1"))
        el.add_reading("table", [{"id": "label", "name": "C"}, {"id": "v", "name": "V"}],
                       [{"id": "r001", "cells": {"label": "A", "v": "100"}}],
                       {"reader": "vlm", "model": "m"}, "tester")
        st = el.state()
        lib.write_json(pin.sidecar_path(el), {
            "version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE,
            "cells": [{"row": "r001", "col": "v", "box": [100, 100, 150, 115], "status": "near", "how": "token", "token": "106"}],
            "counts": {"figures": 1, "boxed": 1},
        })
        els.append(el)
    res = firstlook.run_many(els, "tester")
    assert calls == [2]
    assert res["demo/p1/t1"]["agree"] == 1 and res["demo/p2/t1"]["agree"] == 1


def test_fuzzy_note_cells_and_token_gutter():
    from diga import lines
    toks = [
        {"text": "1948/49.-Average", "box": [80.0, 900.0, 200.0, 908.0], "conf": 0.9},
        {"text": "of", "box": [205.0, 900.0, 220.0, 908.0], "conf": 0.9},
        {"text": "3", "box": [225.0, 900.0, 232.0, 908.0], "conf": 0.9},
        {"text": "years.-Avarago", "box": [237.0, 900.0, 340.0, 908.0], "conf": 0.9},
        {"text": "of", "box": [345.0, 900.0, 360.0, 908.0], "conf": 0.9},
        {"text": "4", "box": [365.0, 900.0, 372.0, 908.0], "conf": 0.9},
        {"text": "yoars.", "box": [377.0, 900.0, 420.0, 908.0], "conf": 0.9},
        {"text": "1948/49.-Moyonne", "box": [540.0, 900.0, 680.0, 908.0], "conf": 0.9},
        {"text": "de", "box": [685.0, 900.0, 700.0, 908.0], "conf": 0.9},
        {"text": "3", "box": [705.0, 900.0, 712.0, 908.0], "conf": 0.9},
        {"text": "annos.", "box": [717.0, 900.0, 770.0, 908.0], "conf": 0.9},
    ]
    cut = lines._token_gutter(toks)
    assert cut is not None and 420.0 < cut < 540.0
    left = [t for t in toks if (t["box"][0] + t["box"][2]) / 2 < cut]
    dest = {}
    lines._fuzzy_note_cells("text", [("r001", "1948/49."), ("r002", "Average of 3 years."), ("r003", "Average of 4 years.")], left, {}, dest)
    assert set(dest) == {"r001", "r002", "r003"}
    assert dest["r001"]["box"][2] < dest["r002"]["box"][0] + 10.0
    assert dest["r002"]["box"][2] < dest["r003"]["box"][0] + 10.0


def test_refresh_header_updates_sidecar_header(tmp_path, monkeypatch):
    from diga import words
    _make_book(tmp_path, monkeypatch)
    el = element.Element(lib.Ref("demo", 1, "t1"))
    el.add_reading("table", [{"id": "label", "name": "C"}, {"id": "v", "name": "V"}],
                   [{"id": "r001", "cells": {"label": "A", "v": "100"}},
                    {"id": "r002", "cells": {"label": "B", "v": "200"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    st = el.state()
    lib.write_json(pin.sidecar_path(el), {
        "version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE,
        "skew": 0.0, "pitch": 12.0, "colx": [300.0],
        "cells": [
            {"row": "r001", "col": "label", "box": [80.0, 200.0, 140.0, 210.0], "status": "text", "how": "token", "token": "A"},
            {"row": "r001", "col": "v", "box": [280.0, 200.0, 320.0, 210.0], "status": "traced", "how": "token", "token": "100"},
            {"row": "r002", "col": "label", "box": [80.0, 212.0, 140.0, 222.0], "status": "text", "how": "token", "token": "B"},
            {"row": "r002", "col": "v", "box": [280.0, 212.0, 320.0, 222.0], "status": "traced", "how": "token", "token": "200"},
        ],
        "header": [], "unclaimed": {"lines": []}, "counts": {"figures": 2, "boxed": 4, "unclaimed_lines": 0},
    })
    el.set_header([{"cols": ["label"], "levels": [1, 1], "text": "Country"},
                   {"cols": ["v"], "levels": [1, 1], "text": "Output"}], "tester", reason="check")
    toks = [
        {"text": "Country", "box": [80.0, 170.0, 140.0, 180.0], "conf": 0.95},
        {"text": "Output", "box": [280.0, 170.0, 330.0, 180.0], "conf": 0.95},
        {"text": "A", "box": [80.0, 200.0, 140.0, 210.0], "conf": 0.95},
        {"text": "100", "box": [280.0, 200.0, 320.0, 210.0], "conf": 0.95},
    ]
    monkeypatch.setattr(words, "tokens", lambda slug, page, engines=None: toks)
    monkeypatch.setattr(words, "fitted", lambda t: False)
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page: None)
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (5.0, 8.0))
    head = pin.refresh_header(el)
    assert len(head) == 2
    side = pin.load(el)
    assert len(side["header"]) == 2
    assert not side["stale"]


def test_figure_in_text_column_flags_stray_number():
    from diga import checks
    rows = {f"r{i:03d}": {"label": f"Country {i}", "v": str(i * 10), "label_fr": f"Pays {i}"} for i in range(1, 12)}
    rows["r003"]["label_fr"] = "0.9"
    st = {"kind": "table", "columns": [{"id": "label", "name": "Country"}, {"id": "v", "name": "Val"}, {"id": "label_fr", "name": "Pays"}], "rows": rows}
    hits = checks.figure_in_text_column(st)
    assert hits == [{"row": "r003", "col": "label_fr", "val": "0.9"}]


def test_direct_loop_executes_tools_and_writes_transcript(tmp_path, monkeypatch):
    from diga import direct, runner
    calls = []

    def fake_post(endpoint, api_key, headers, payload, timeout_s):
        calls.append(payload)
        if len(calls) == 1:
            return {
                "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "git commit -m nope"}}],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 100, "output_tokens": 20},
            }
        if len(calls) == 2:
            return {
                "content": [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "echo hello"}}],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 110, "output_tokens": 20},
            }
        return {
            "content": [{"type": "tool_use", "id": "t3", "name": "StructuredOutput",
                         "input": {"status": "done", "summary": "ok", "harness": "nothing", "not_verified": ""}}],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 120, "output_tokens": 25},
        }

    monkeypatch.setattr(direct, "_post_messages", fake_post)
    rc = direct.run_loop(
        "sys", "prompt", runner.RESULT_SCHEMA, "default/llm", "low", ["Bash", "Read"],
        {"run": {"deny": ["Bash(git commit:*)"]}}, [str(tmp_path)],
        {"PATH": os.environ.get("PATH", ""), "DIGA_DIRECT_ENDPOINT": "http://127.0.0.1:18790", "DIGA_DIRECT_KEY": "k"},
        tmp_path, 60,
    )
    assert rc == 0
    assert len(calls) == 3
    assert calls[0]["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert calls[1]["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert calls[2]["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    parsed = runner.read_transcript(tmp_path / "transcript.jsonl")
    assert parsed["turns"] == 3
    assert parsed["cost_usd"] == 0.0
    assert parsed["structured"]["status"] == "done"


def test_ask_vlm_batch_reuses_single_page_render(tmp_path, monkeypatch):
    import sys
    import types
    from diga import crossread, element, lib, readers

    class FakePix:
        def __init__(self, w=200, h=300):
            self.width, self.height = w, h
            self.samples = bytes([240] * (w * h))

    pixmap_calls = []

    class FakePage:
        rect = types.SimpleNamespace(height=720.0)

        def get_pixmap(self, dpi=300, clip=None, colorspace=None):
            pixmap_calls.append((dpi, clip))
            return FakePix()

    class FakeDoc:
        def __getitem__(self, idx):
            return FakePage()

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pymupdf", types.SimpleNamespace(open=lambda p: FakeDoc(), csGRAY="GRAY"))
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / f"{slug}.pdf")
    monkeypatch.setattr(readers, "_ask_many", lambda imgs, prompt, max_tok: (
        {"1": {"text": "10", "sure": 1.0}, "2": {"text": "20", "sure": 1.0}},
        {"model": "m", "family": "vlm", "usage": {"input_tokens": 10, "output_tokens": 10}},
    ))
    el = types.SimpleNamespace(ref=lib.Ref("book", 1, "t1"))
    chunk = [
        {"el": el, "crop": [100, 100, 200, 140], "frame": [110, 110, 190, 130]},
        {"el": el, "crop": [300, 100, 400, 140], "frame": [310, 110, 390, 130]},
    ]
    res = crossread.ask_vlm_batch(chunk, describe=False)
    assert len(pixmap_calls) == 1
    assert [r["text"] for r in res] == ["10", "20"]


def test_apply_zero_edit_stands_never_mutates_cells(monkeypatch):
    import types
    from diga import cli, reconcile, unitprep

    applied = []

    class FakeEl:
        ref = types.SimpleNamespace(page=5)

        def state(self):
            return {"kind": "table", "rows": {"r001": {"a": "10"}}}

    monkeypatch.setattr(reconcile, "plan", lambda el, st: {
        "proposals": [{"row": "r001", "col": "a", "value": "99", "grade": "plain"}],
        "stands": [
            {"act": "close", "row": "r001", "col": "a"},
            {"act": "correct", "row": "r001", "col": "a", "value": "99"},
            {"act": "restore", "row": "r001", "col": "a"},
        ],
    })
    monkeypatch.setattr(cli, "_settle_one", lambda el, x, by: applied.append(x["act"]))
    counts = unitprep._apply_zero_edit_stands([FakeEl()], "prep")
    assert counts == {5: 2}
    assert applied == ["close", "restore"]


def test_split_key_handles_unclosed_caret_asterisk():
    from diga import readers
    assert readers.split_key("^*55") == ("55", "*")
    assert readers.split_key("^* 12.3") == ("12.3", "*")


def test_collect_eye_cells_parses_book_check_page_cell_ref(tmp_path, monkeypatch):
    _make_book(tmp_path, monkeypatch)
    hd = element.Element(lib.Ref("demo", 498, "head"))
    hd.add_reading("table", [{"id": "part", "name": "part"}, {"id": "text", "name": "text"}],
                   [{"id": "r001", "cells": {"part": "title", "text": "T"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    t1 = element.Element(lib.Ref("demo", 498, "t1"))
    t1.add_reading("table", [{"id": "label", "name": "Item"}, {"id": "1847", "name": "1847"}],
                   [{"id": "r034", "cells": {"label": "Sucre brut", "1847": "1 234"}}],
                   {"reader": "vlm", "model": "m"}, "tester")

    # Single main table alongside head -> resolves page-level FAIL p498 r034/1847 onto demo/p498/t1/r034/1847
    probs = ["FAIL p498 r034/1847: sum off by 10", "FAIL p499 r001/1847: other page"]
    cells = unitprep._collect_eye_cells("demo", 498, [hd, t1], probs, suite_items=[])
    assert cells == ["demo/p498/t1/r034/1847"]

    # Ambiguous when page has 2 main tables -> does not guess element
    t2 = element.Element(lib.Ref("demo", 498, "t2"))
    t2.add_reading("table", [{"id": "label", "name": "Item"}, {"id": "1847", "name": "1847"}],
                   [{"id": "r034", "cells": {"label": "Cacao", "1847": "50"}}],
                   {"reader": "vlm", "model": "m"}, "tester")
    cells_ambig = unitprep._collect_eye_cells("demo", 498, [hd, t1, t2], probs, suite_items=[])
    assert cells_ambig == []


def test_local_prep_workers_respects_server_backend_and_env(monkeypatch):
    from diga.models import diga_bridge

    monkeypatch.delenv("DIGA_LOCAL_PREP_WORKERS", raising=False)
    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)

    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    assert unitprep._local_prep_workers({"max_workers": 4}) == 4
    assert unitprep._local_prep_workers({"max_workers": 1}) == 2
    assert unitprep._local_prep_workers({"max_workers": 8}) == 4

    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: False)
    assert unitprep._local_prep_workers({"max_workers": 4}) == 1

    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    monkeypatch.setenv("DIGA_VLM_BACKEND", "pytorch")
    assert unitprep._local_prep_workers({"max_workers": 4}) == 1

    monkeypatch.setenv("DIGA_LOCAL_PREP_WORKERS", "3")
    assert unitprep._local_prep_workers({"max_workers": 4}) == 3


def test_auto_part_page_text_blocks_and_row_labels_in_summaries(tmp_path, monkeypatch):
    sdir = _make_book(tmp_path, monkeypatch)
    # Page 3 has a unique `page` map item and no tables
    lib.append_jsonl(sdir / "map.jsonl", lambda ex: {
        "id": "m003", "kind": "page", "title": "Page 3 furniture", "pdf_pages": [3],
    })
    txt = element.Element(lib.Ref("demo", 3, "text"))
    txt.add_reading(
        "text",
        [{"id": "text", "name": "text"}],
        [{"id": "b001", "cells": {"text": "Page 3"}}],
        {"reader": "vlm", "model": "m", "blocks": True},
        "tester",
    )
    parted = unitprep.auto_part_page("demo", 3, [txt], lib.read_map("demo"), "unit-prep")
    assert len(parted) == 1
    assert I.part_of(txt)["item"] == "m003"
    assert I.part_of(txt)["role"] == "build"
    named = unitprep.auto_name_page("demo", 3, [txt], lib.read_map("demo"), "unit-prep")
    assert named == ["demo/p3/text -> Page build"]

    # Inline row labels on open issues and DigaSuite disagreements
    t1 = element.Element(lib.Ref("demo", 1, "t1"))
    long_lbl = "Sucre brut des colonies francaises d'outre-mer extraordinaire"
    t1.add_reading(
        "table",
        [{"id": "label", "name": "Marchandise"}, {"id": "1847", "name": "1847"}],
        [{"id": "r001", "cells": {"label": long_lbl, "1847": "1 234"}}],
        {
            "reader": "diga-suite:4bit",
            "model": "m",
            "disagreements": [
                {"row_id": "r001", "col_id": "1847", "vlm": "1 234", "cell": "1 284", "how": "disputed_kept_vlm", "cell_conf": 0.91}
            ],
            "confidence": {"r001/1847": 0.60},
        },
        "tester",
    )
    t1.issue("r001", "1847", "check figure", "tester", found_by="ocr")
    iss_lines = unitprep._open_issues_summary([t1])
    assert any(f"({long_lbl[:40]})" in ln for ln in iss_lines)
    suite_items = unitprep._suite_disagreements([t1])
    assert len(suite_items) == 1
    assert suite_items[0]["label"] == long_lbl[:40]

    # Multi-label table with blank col0 falls back to col1 text label (never numeric col1)
    t2 = element.Element(lib.Ref("demo", 2, "t2"))
    t2.add_reading(
        "table",
        [{"id": "designation", "name": "Marchandises"}, {"id": "pays", "name": "Pays"}, {"id": "1847", "name": "1847"}],
        [
            {"id": "r001", "cells": {"designation": "Sucre brut", "pays": "Belgique", "1847": "100"}},
            {"id": "r002", "cells": {"designation": "", "pays": "Valeurs officielles.", "1847": "250"}},
        ],
        {"reader": "diga-suite:4bit", "model": "m"},
        "tester",
    )
    t2.issue("r002", "1847", "check value", "tester", found_by="ocr")
    iss2 = unitprep._open_issues_summary([t2])
    assert any("(Valeurs officielles.)" in ln for ln in iss2)


def test_packet_header_zone_coverage_neighbor_context_sum_members_and_compact_head_crop(tmp_path, monkeypatch):
    sdir = _make_book(tmp_path, monkeypatch)
    lib.append_jsonl(sdir / "map.jsonl", lambda ex: {
        "id": "m003", "kind": "table", "label": "2", "title": "Barley", "pdf_pages": [1, 2, 3],
    })
    # Page 1 already has a named, parted table
    p1_t1 = element.Element(lib.Ref("demo", 1, "t1"))
    p1_t1.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "v", "name": "1850"}],
        [{"id": "r001", "cells": {"label": "France", "v": "100"}}],
        {"reader": "diga-suite:4bit", "model": "m"},
        "tester",
    )
    p1_t1.set_name("Table 1 · Wheat", "printed", "tester")
    I.set_part(p1_t1, "m002", "table", "tester")

    # Page 2 has a reliable diga-suite table (first row y0=200), no header recorded yet, plus a check:sum issue
    p2_t1 = element.Element(lib.Ref("demo", 2, "t1"))
    rows_p2 = []
    vb = {}
    conf = {}
    for idx, (lbl, val) in enumerate([("France", "100"), ("Belgium", "100"), ("Spain", "100"), ("Total", "305")], start=1):
        rid = f"r{idx:03d}"
        y0 = 200.0 + (idx - 1) * 25.0
        rows_p2.append({
            "id": rid,
            "cells": {"label": lbl, "v": val},
            "cell_boxes": {"label": [50.0, y0, 200.0, y0 + 14.0], "v": [300.0, y0, 400.0, y0 + 14.0]},
        })
        vb[f"{rid}/v"] = "both_families_agree"
        conf[f"{rid}/v"] = 0.96
    p2_t1.add_reading(
        "table",
        [{"id": "label", "name": "Country"}, {"id": "v", "name": "1850"}],
        rows_p2,
        {"reader": "diga-suite:4bit", "model": "m", "boxes_reliable": True, "verified_by": vb, "confidence": conf},
        "tester",
    )
    assert pin.pin_from_reading(p2_t1, by="tester") is not None
    p2_t1.issue(
        "r004", "v", "sum mismatch", "tester", found_by="check:sum",
        detail={"members": ["r001", "r002", "r003"], "axis": "rows", "printed": 305, "sum": 300},
    )

    unheld_mock = [
        {"key": "hdr1", "y": 110, "text": "TABLEAU 2. ORGE"},
        {"key": "hdr2", "y": 165, "text": "PAYS   1850"},
        {"key": "body1", "y": 350, "text": "Note: chiffres provisoires"},
        {"key": "body2", "y": 890, "text": "Page 2 footer"},
    ]
    monkeypatch.setattr(coverage, "page_cached", lambda s, p: {"available": True, "unheld": unheld_mock})
    monkeypatch.setattr(coverage, "answered", lambda s, cov: (cov["unheld"], []))
    monkeypatch.setattr(coverage, "holders", lambda s, p: {"units": []})
    monkeypatch.setattr(coverage, "standing_hint", lambda s, cov, u, us=None: "suggest note" if u["key"] == "body1" else "")

    view_cmds: list[list[str]] = []

    def fake_run_diga(run, argv, by=None, timeout=600, extra_env=None):
        if argv and argv[0] == "structure":
            return 0, "header 1-1 label: Country\nheader 1-1 v: 1850\n"
        if argv and argv[0] == "do":
            for i, tok in enumerate(argv):
                if tok == "-c" and i + 1 < len(argv):
                    import shlex
                    sub = shlex.split(argv[i + 1])
                    view_cmds.append(sub)
                    if "--out" in sub:
                        Path(sub[sub.index("--out") + 1]).write_bytes(b"PNG")
            return 0, ""
        if argv and argv[0] == "view":
            view_cmds.append(list(argv))
            if "--out" in argv:
                Path(argv[argv.index("--out") + 1]).write_bytes(b"PNG")
            return 0, ""
        return 0, ""

    monkeypatch.setattr(unitprep, "_run_diga", fake_run_diga)
    monkeypatch.setattr(unitprep, "_reconcile_plan", lambda el, errors=None: None)
    monkeypatch.setattr(unitprep, "_box_fix_hints", lambda els, s, p, u: [])

    # Case 1: no placement --reviewed problem -> skips p2_cells.png and renders compact p2_head.png
    monkeypatch.setattr(H, "verify", lambda s, u, h_, fresh=True: [
        "demo/p2/t1: no printed header recorded",
        "pdf 2: 4 printed lines no part holds where they are printed, e.g. y≈110‰ 'TABLEAU 2. ORGE'",
    ])
    prep_dir = tmp_path / "run" / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    run = {"id": "r-pkt-1", "dir": str(prep_dir.parent), "by": "tester"}
    unit = {"id": "u1", "pages": [1, 2], "element": "t1"}
    res = unitprep._packet_for_page("demo", 2, unit, {"done": {}}, run, prep_dir, {"pre_sheets": True}, {"sec": 0.0})

    assert "cells_png" not in res["images"]
    assert "head_png" in res["images"]
    assert res["diga_suite"] is True and res["boxes_reliable"] is True
    head_cmds = [c for c in view_cmds if any(x.endswith("p2_head.png") for x in c)]
    assert len(head_cmds) == 1
    assert "--box" in head_cmds[0] and head_cmds[0][head_cmds[0].index("--box") + 1:head_cmds[0].index("--box") + 5] == ["0", "0", "1000", "225"]
    assert "--dpi" in head_cmds[0] and head_cmds[0][head_cmds[0].index("--dpi") + 1] == "180"
    assert not any("--cells" in c for c in view_cmds)

    pkt = Path(res["packet"]).read_text(encoding="utf-8")
    assert "## Neighbouring page context (pdf 1)" in pkt
    assert "Table 1 · Wheat" in pkt and "m002" in pkt and "m003" in pkt
    assert "p2_head.png" in pkt and "p2_cells.png" not in pkt
    assert "header-zone (y < 200‰" in pkt
    assert "re-check automatically after `structure --apply`; do NOT manually `looked` before applying structure" in pkt
    assert "body/margin lines (y >= 200‰" in pkt
    assert "[body1]" in pkt and "(suggest note)" in pkt
    assert "members=r001..r003" in pkt

    # Case 2: when placement still requires --reviewed, p2_cells.png IS rendered and p2_head.png is not
    view_cmds.clear()
    (prep_dir / "p2_head.png").unlink(missing_ok=True)
    monkeypatch.setattr(H, "verify", lambda s, u, h_, fresh=True: [
        "demo/p2/t1: nobody looked at its boxes since they last changed",
    ])
    res2 = unitprep._packet_for_page("demo", 2, unit, {"done": {}}, run, prep_dir, {"pre_sheets": True}, {"sec": 0.0})
    assert "cells_png" in res2["images"]
    assert "head_png" not in res2["images"]
    assert any("--cells" in c for c in view_cmds)


def test_box_fix_hints_inlines_copy_pasteable_commands(tmp_path, monkeypatch):
    from diga import boxrules as BR

    _make_book(tmp_path, monkeypatch)
    t1 = element.Element(lib.Ref("demo", 1, "t1"))
    t1.add_reading(
        "table",
        [{"id": "label", "name": "C"}, {"id": "v", "name": "V"}],
        [{"id": "r001", "cells": {"label": "A", "v": "100"}}],
        {"reader": "vlm", "model": "m"},
        "tester",
    )
    # Standard mode suspect box hint
    monkeypatch.setattr(H, "box_rules_on", lambda *a, **kw: False)
    monkeypatch.setattr(H, "_diga_suite_box_rules_ready", lambda *a, **kw: False)
    monkeypatch.setattr(pin, "placement", lambda el: {"suspect": ["r001/v (too small for text)"]})
    hints_std = unitprep._box_fix_hints([t1], "demo", 1, {"id": "u1", "pages": [1]})
    assert any("pin demo/p1/t1/r001/v --box X0 Y0 X1 Y1 --fit" in ln for ln in hints_std)

    # Box-rules mode flagged & estimated hints
    monkeypatch.setattr(H, "_diga_suite_box_rules_ready", lambda *a, **kw: True)
    monkeypatch.setattr(BR, "asked", lambda el: {
        "not_a_box": {("r001", "label"): [("estimated", "grid")]},
        "flagged": {("r001", "v"): [("empty", "low ink")]},
    })
    monkeypatch.setattr(BR, "current_parts", lambda el, st=None: {("r001", "v"): []})
    hints_br = unitprep._box_fix_hints([t1], "demo", 1, {"id": "u1", "pages": [1]})
    assert any("pin demo/p1/t1/r001/label --auto --fit" in ln for ln in hints_br)
    assert any("pin demo/p1/t1 --sheet" in ln for ln in hints_br)
    assert any("pin demo/p1/t1/r001/v --right" in ln for ln in hints_br)
