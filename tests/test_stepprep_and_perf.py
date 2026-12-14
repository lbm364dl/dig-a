"""Tests for extraction pipeline speed & cost optimizations (unitprep, stepprep, reading-trial, book_signature, direct, review, refresh)."""
from __future__ import annotations

import io
import json
import os
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from diga import cli, direct, element, harness as H, lib, needs, readers, refresh as R, runner, settling, stepprep
from test_runner import as_agent, book, ready  # noqa: F401
from test_settling_cases import _end


def test_remind_to_measure_skips_unit_prep_and_env(monkeypatch, capsys):
    called = {"n": 0}
    monkeypatch.setattr(cli, "cmd_quality", lambda *a, **k: called.__setitem__("n", called["n"] + 1))
    cli._remind_to_measure("book", "dig-a unit prep (before unit r1)")
    assert called["n"] == 0 and capsys.readouterr().out == ""
    monkeypatch.setenv("DIGA_NO_REMIND", "1")
    cli._remind_to_measure("book", "some agent")
    assert called["n"] == 0


def test_book_signature_ignores_brief_and_hints_but_tracks_harness_and_scripts(book):
    ready()
    src = lib.source_dir("book")
    (src / "brief.txt").write_text("v1", encoding="utf-8")
    (src / "hints").mkdir(exist_ok=True)
    (src / "hints" / "t.txt").write_text("h1", encoding="utf-8")
    (src / "method").mkdir(exist_ok=True)
    (src / "method" / "experiments.toml").write_text("# e1\n", encoding="utf-8")
    s0 = H.book_signature("book")
    (src / "brief.txt").write_text("v2 longer brief", encoding="utf-8")
    (src / "hints" / "t.txt").write_text("h2 updated hint", encoding="utf-8")
    (src / "method" / "experiments.toml").write_text("# e2\n", encoding="utf-8")
    assert H.book_signature("book") == s0
    (src / "check_book.py").write_text("print('ok')\n", encoding="utf-8")
    s1 = H.book_signature("book")
    assert s1 != s0
    H.path("book").write_text(H.path("book").read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert H.book_signature("book") != s1


def test_iter_read_times_keeps_completed_reading_when_sibling_fails(monkeypatch):
    def fake_read(reader, slug, page, kind, box=None, hint=None, rotate=0.0):
        if threading.current_thread().name.endswith("0"):
            return ([{"id": "a"}], [{"id": "r001", "cells": {"a": "1"}}], {"reader": "vlm"}, None)
        raise lib.DigaError("boom")

    calls = {"n": 0}

    def flakey(reader, slug, page, kind, box=None, hint=None, rotate=0.0):
        calls["n"] += 1
        if calls["n"] == 1:
            return ([{"id": "a"}], [{"id": "r001", "cells": {"a": "1"}}], {"reader": "vlm"}, None)
        raise lib.DigaError("timeout")

    monkeypatch.setattr(readers, "read", flakey)
    got = list(cli._iter_read_times("vlm", "book", 1, "table", None, None, 0.0, 2))
    oks = [x for x in got if not isinstance(x, Exception)]
    errs = [x for x in got if isinstance(x, Exception)]
    assert len(oks) == 1 and len(errs) == 1


def test_reading_trial_validates_box_before_calling_reader_and_caches_baseline(book, monkeypatch):
    from test_progress import _accept_u1, _fake_reader
    _accept_u1(lib.home().parent)
    calls = _fake_reader(monkeypatch)
    # Invalid --box fails immediately before making ANY reader call
    ns_bad = cli._parse(["reading-trial", "book", "--change", "bad box", "--box", "pad:15", "--by", "t"])
    with pytest.raises(lib.DigaError, match="no box of its own"):
        cli.cmd_reading_trial(ns_bad)
    assert calls["n"] == 0

    # First trial reads baseline + trial
    ns1 = cli._parse(["reading-trial", "book", "--change", "note 1", "--prompt-note", "be careful", "--by", "t"])
    with redirect_stdout(io.StringIO()):
        cli.cmd_reading_trial(ns1)
    n1 = calls["n"]
    assert n1 >= 4

    # Second trial with unchanged baseline reuses cached baseline: half as many calls (trial arm only)!
    ns2 = cli._parse(["reading-trial", "book", "--change", "note 2", "--prompt-note", "another note", "--by", "t"])
    with redirect_stdout(io.StringIO()):
        cli.cmd_reading_trial(ns2)
    n2 = calls["n"]
    assert n2 - n1 < n1

    # --fresh-baseline forces re-reading baseline + trial
    ns3 = cli._parse(["reading-trial", "book", "--change", "note 3", "--prompt-note", "fresh", "--fresh-baseline", "--by", "t"])
    with redirect_stdout(io.StringIO()):
        cli.cmd_reading_trial(ns3)
    assert calls["n"] - n2 == n1


def test_mechanical_plan_skips_layout_on_task_refresh(book):
    ready()
    run_catchup = runner.new_run("refresh", "book", "t7")
    run_task = runner.new_run("refresh", "book", "t7", job="task")
    cmds_catchup = runner.mechanical_plan("book", "t7", run_catchup)
    cmds_task = runner.mechanical_plan("book", "t7", run_task)
    assert any(c[:2] == ["dig-a", "layout"] for c in cmds_catchup)
    assert not any(c[:2] == ["dig-a", "layout"] for c in cmds_task)


def test_judge_lowers_effort_for_book_prose_diff_and_keeps_high_for_py(book, monkeypatch):
    seen = []

    def fake_exec(run, prompt, launcher, cfg):
        seen.append((run["slug"], run["effort"]))
        return 0

    monkeypatch.setattr(runner, "execute", fake_exec)
    monkeypatch.setattr(runner, "report", lambda *a, **k: None)
    f_prose = lib.home() / "prose.diff"
    f_prose.write_text("--- a/brief.txt\n+++ b/brief.txt\n@@ -1 +1 @@\n-old\n+new\n", encoding="utf-8")
    f_toml = lib.home() / "toml.diff"
    f_toml.write_text("--- a/harness.toml\n+++ b/harness.toml\n@@ -1 +1 @@\n-wave = 4\n+wave = 8\n", encoding="utf-8")
    f_py = lib.home() / "code.diff"
    f_py.write_text("--- a/check.py\n+++ b/check.py\n@@ -1 +1 @@\n-x=1\n+x=2\n", encoding="utf-8")
    runner.run_judge([], "brief edit", slug="book", change_file=str(f_prose), say=lambda *a: None)
    runner.run_judge([], "harness edit", slug="book", change_file=str(f_toml), say=lambda *a: None)
    runner.run_judge([], "check script", slug="book", change_file=str(f_py), say=lambda *a: None)
    runner.run_judge([], "dig-a prose", slug=None, change_file=str(f_prose), say=lambda *a: None)
    assert seen == [("book", "medium"), ("book", "high"), ("book", "high"), (None, "high")]


def test_review_after_pre_review_arithmetic_runs_and_skips_agent_when_settled(book, monkeypatch):
    ready()
    left1 = {"total": 1, "pages": 1, "complaints": [], "classes": {"doubt: Sum": {
        "n": 1, "units": {"t7": 1}, "cells": [{"ref": "book/p1/t7", "row": "r001", "col": "maize", "value": "1?0", "page": 1}]}}}
    left0 = {"total": 0, "pages": 0, "complaints": [], "classes": {}}
    seq = iter([left1, left0])
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: next(seq))
    monkeypatch.setattr(settling, "_reconciled_lines", lambda slug, uid: [])
    ar_calls = []

    def fake_ar(slug, run, L, folder, say=print):
        ar_calls.append((slug, isinstance(run, dict), isinstance(folder, Path), L["total"]))
        return {"settled": 1, "restored": 0}

    monkeypatch.setattr(settling, "arithmetic", fake_ar)
    exec_calls = []
    monkeypatch.setattr(runner, "execute", lambda *a, **k: exec_calls.append(1) or 0)
    said = []
    got = settling.review_after("book", ["t7"], lambda *a: said.extend(map(str, a)), launcher=None)
    assert got == {}
    assert ar_calls == [("book", True, True, 1)]
    assert exec_calls == []
    assert any("review of t7 skipped" in s for s in said)


def test_review_after_deduplicates_pass2_identical_findings(book, monkeypatch):
    ready()
    left = {"total": 1, "pages": 1, "complaints": [], "classes": {"doubt: Look-alike": {
        "n": 1, "units": {"t7": 1}, "cells": [{"ref": "book/p1/t7", "row": "r001", "col": "maize", "value": "1?0", "page": 1}]}}}
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: left)
    monkeypatch.setattr(settling, "did", lambda *a, **k: {"settled": 0, "left": 1})
    ref_calls = []
    monkeypatch.setattr(settling, "_refresh", lambda slug, tasks, *a, **k: ref_calls.append(dict(tasks)) or {u: 0 for u in tasks})

    def agent(cmd, prompt, env, folder, timeout):
        f = {"cell": "p1/t7/r001/maize", "verdict": "unit", "evidence": "same issue", "how": "redo"}
        return _end(folder, {"findings": [f], "summary": "s", "not_verified": "-"})

    got = settling.review_after("book", ["t7"], lambda *a: None, agent)
    assert got == {"t7": 1}
    assert len(ref_calls) == 1  # pass 2 repeated identical (cell, verdict), so no second redundant refresh!


def test_direct_prunes_images_and_compacts_old_text_and_jpegs_png(tmp_path):
    import os
    from PIL import Image
    p = tmp_path / "sheet.png"
    Image.new("RGB", (400, 300), color=(240, 240, 240)).save(p, format="PNG")
    res, err = direct._exec_read({"file_path": str(p)}, tmp_path)
    assert not err and isinstance(res, list) and res[0]["source"]["media_type"] == "image/png"
    big = tmp_path / "big.png"
    Image.frombytes("RGB", (1400, 1400), os.urandom(1400 * 1400 * 3)).save(big, format="PNG")
    res_big, err_big = direct._exec_read({"file_path": str(big)}, tmp_path)
    assert not err_big and isinstance(res_big, list) and res_big[0]["source"]["media_type"] == "image/jpeg"

    # Build 16 messages with an old image and an old verbose text tool_result
    big_txt = "A" * 3000 + "MIDDLE" + "Z" * 3000
    msgs = [
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1",
                                      "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "abc"}}]}]},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "2", "content": big_txt}]},
    ] + [{"role": "assistant" if i % 2 == 0 else "user", "content": [{"type": "text", "text": f"m{i}"}]} for i in range(13)]
    pruned = direct._prune_old_images(msgs)
    assert "[image already viewed" in pruned[0]["content"][0]["content"]
    assert "compacted from" in pruned[2]["content"][0]["content"]
    assert len(pruned[2]["content"][0]["content"]) < 1600
    assert "key" in needs.UNIT and "key" in needs.WORKER and "key" in needs.REVIEW and "refs" in needs.REVIEW


def test_stepprep_zero_agent_refresh_fast_path(book, monkeypatch):
    ready()
    run = runner.new_run("refresh", "book", "t7")
    monkeypatch.setattr(R, "unit_times", lambda slug: {"t7": {"claimed": {"by": lib.who(run["by"]), "at": "2026-12-11T00:00:00Z"}}})
    monkeypatch.setattr(R, "checklist", lambda *a, **k: {"items": [], "counts": {}, "lessons_applied": [], "step_since": 0})
    monkeypatch.setattr(H, "verify", lambda *a, **k: [])
    monkeypatch.setattr(stepprep.UP, "_run_diga", lambda run, argv, **k: (0, "ok"))
    res = stepprep.prep_refresh(run, "book", "t7", note_text=None)
    assert res["enabled"] and res["auto_done"] is True and res["items"] == 0

    # Competing holder or failed claim must abort without auto_done
    monkeypatch.setattr(R, "unit_times", lambda slug: {"t7": {"claimed": {"by": "someone-else", "at": "2026-12-11T00:00:00Z"}}})
    res2 = stepprep.prep_refresh(run, "book", "t7", note_text=None)
    assert res2["enabled"] is False and res2["auto_done"] is False


def test_needs_has_step_and_judge_sheets():
    p = cli.parser()
    for which in ("review", "step", "judge"):
        txt = needs.sheet(p, which)
        assert f"dig-a usage --for {which}" in txt and len(txt) < 7000


def test_readers_degenerate_rejects_column_echo_tables():
    cols = [{"id": "key", "name": "key"}, {"id": "text", "name": "text"}, {"id": "text_fr", "name": "text_fr"}]
    bad_rows = [{"id": f"r{i:03d}", "cells": {"key": "key", "text": "text", "text_fr": "text_fr"}} for i in range(1, 6)]
    good_rows = [{"id": "r001", "cells": {"key": "1", "text": "Crop year", "text_fr": "Campagne agricole"}},
                 {"id": "r002", "cells": {"key": "2", "text": "Wholesale price", "text_fr": "Prix de gros"}}]
    why = readers.degenerate(cols, bad_rows)
    assert why and "repeat column names" in why
    assert readers.degenerate(cols, good_rows) is None


def test_run_wave_pipelines_review_per_unit(book, monkeypatch):
    import threading
    ready()
    hp = H.path("book")
    hp.write_text(hp.read_text(encoding="utf-8") + '\n[[unit]]\nid = "t8"\npages = [2]\n', encoding="utf-8")

    u1_review_started = threading.Event()
    overlap_seen = {"yes": False}
    reviewed = []

    def fake_execute(run, prompt, launcher, cfg, claim=None):
        if run["unit"] == "t8":
            if u1_review_started.wait(timeout=3.0):
                overlap_seen["yes"] = True
        return 0

    def fake_review(slug, uids, say, launcher, cfg):
        reviewed.extend(uids)
        if "t7" in uids:
            u1_review_started.set()
        return {u: 0 for u in uids}

    monkeypatch.setattr(runner, "execute", fake_execute)
    monkeypatch.setattr(runner, "report", lambda *a, **k: None)
    monkeypatch.setattr(settling, "review_after", fake_review)
    rc = runner.run_wave("book", n=2, say=lambda *a: None)
    assert rc == 0
    assert sorted(reviewed) == ["t7", "t8"]
    assert overlap_seen["yes"]


def test_audit_fixes_direct_deny_prose_diff_and_coverage_tls(tmp_path, monkeypatch):
    import threading
    from diga import coverage

    # Multiline deny and git -C bypass blocked
    deny = direct._deny_patterns({"run": {"deny": ["Bash(git commit:*)", "Bash(rm -rf:*)"]}})
    _, err1 = direct._exec_bash({"command": "echo ok\ngit commit -m x"}, tmp_path, {}, deny)
    _, err2 = direct._exec_bash({"command": "git -C /tmp commit -m x"}, tmp_path, {}, deny)
    assert err1 and err2
    assert direct._safe_int("bad", 180) == 180

    # Prose-only diff rejects code files inside hints/ or src/
    assert runner._is_book_prose_only_diff("+++ b/library/sources/b/brief.txt\n+++ b/library/sources/b/hints/a.txt\n")
    assert not runner._is_book_prose_only_diff("+++ b/library/sources/b/hints/check.py\n")
    assert not runner._is_book_prose_only_diff("+++ b/src/diga/notes.md\n")

    # coverage._slots() is thread-local
    seen = {}
    def worker(tag):
        coverage._slots()["k"] = tag
        seen[tag] = coverage._slots()["k"]
    t1 = threading.Thread(target=worker, args=("a",))
    t2 = threading.Thread(target=worker, args=("b",))
    t1.start(); t2.start(); t1.join(); t2.join()
    assert seen == {"a": "a", "b": "b"}

    # direct.run_loop asks once on plain-text end_turn and keeps role alternation on max_tokens
    calls = []
    resps = [
        {"content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens", "usage": {"input_tokens": 10, "output_tokens": 5}},
        {"content": [{"type": "text", "text": "plain"}], "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5}},
        {"content": [{"type": "tool_use", "id": "t1", "name": "StructuredOutput", "input": {"status": "done", "summary": "ok"}}],
         "stop_reason": "tool_use", "usage": {"input_tokens": 10, "output_tokens": 5}},
    ]
    def fake_post(ep, key, hdrs, payload, timeout_s):
        roles = [m["role"] for m in payload["messages"]]
        for a, b in zip(roles, roles[1:]):
            assert a != b, f"broken role alternation: {roles}"
        calls.append(len(roles))
        return resps[len(calls) - 1]
    monkeypatch.setattr(direct, "_post_messages", fake_post)
    rc = direct.run_loop("sys", "hi", {"type": "object"}, "default/llm", "low", ["Bash"], {}, [str(tmp_path)], {}, tmp_path, 60)
    assert rc == 0 and len(calls) == 3


def test_architecture_routing_steady_wave_and_unified_review(book, monkeypatch):
    ready()
    cfg = runner.config()
    assert cfg["model"]["unit"] == "sonnet"
    assert cfg["model"]["review"] == "sonnet"
    assert cfg["review"]["passes"] == 1
    assert cfg["model"]["judge"] == "opus"
    assert cfg["effort"]["judge_prose"] == "medium"
    assert {"key", "pin", "refs"} <= set(runner.SETTLES)

    # Steady-state cadence stays at base (4) when <3 counted steps, widens to steady_wave (20) once stable, snaps back on >=2 unit refusals
    h = H.load("book")
    assert H.effective_wave("book", h) == 4
    lp = H.log_path("book")
    with lp.open("a", encoding="utf-8") as f:
        for i, uid_s in enumerate(("u1", "u2", "u3"), 1):
            f.write(json.dumps({"event": "done", "unit": uid_s, "at": f"2026-12-0{i}T00:00:00+00:00", "by": "t"}) + "\n")
            f.write(json.dumps({"event": "improved", "at": f"2026-12-0{i}T01:00:00+00:00", "by": "t", "what": "a", "result": "b"}) + "\n")
    assert H.effective_wave("book", h) == 20
    with lp.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"event": "rejected", "unit": "t7", "at": "2026-12-04T00:00:00+00:00", "by": "t", "why": "x"}) + "\n")
        f.write(json.dumps({"event": "rejected", "unit": "t8", "at": "2026-12-04T00:01:00+00:00", "by": "t", "why": "y"}) + "\n")
    assert H.effective_wave("book", h) == 4

    # set_run_model keeps provenance `by` in sync; looked.answers tracks untold + withdraw accurately
    from diga import looked as _LK
    r_demo = runner.new_run("review", "book", "t7")
    runner.set_run_model(r_demo, "sonnet")
    assert r_demo["model"] == "sonnet" and "(sonnet," in r_demo["by"]
    _LK.add("book", "book/p1", "held-aaa", "line", "why", r_demo["by"], untold="left for a person")
    assert any(rec.get("untold") for (w, _), rec in _LK.answers("book").items() if w == "book/p1")
    _LK.withdraw("book", "book/p1", "held-aaa", r_demo["by"], "fixed")
    assert not any(rec.get("untold") for (w, _), rec in _LK.answers("book").items() if w == "book/p1")
    assert {"check", "first-look", "key", "pin", "refs"} <= set(needs.REVIEW)
    assert "key" in runner.SETTLES_RULE and "refs" in runner.SETTLES_RULE

    # Prose-only judge stays on Opus (R60) with effort=medium, keeping effort=high for code diffs
    seen_models = []
    def fake_exec(run, prompt, launcher, cfg_, **k):
        seen_models.append((run["model"], run["effort"]))
        return 0
    monkeypatch.setattr(runner, "execute", fake_exec)
    monkeypatch.setattr(runner, "report", lambda *a, **k: None)
    df1 = lib.source_dir("book") / "d1.diff"
    df1.write_text("+++ b/library/sources/book/brief.txt\n+hi\n", encoding="utf-8")
    df2 = lib.source_dir("book") / "d2.diff"
    df2.write_text("+++ b/src/diga/cli.py\n+x=1\n", encoding="utf-8")
    runner.run_judge([], "prose", slug="book", change_file=str(df1), say=lambda *a: None)
    runner.run_judge([], "code", slug="book", change_file=str(df2), say=lambda *a: None)
    assert seen_models == [("opus", "medium"), ("opus", "high")]


def test_unitprep_footnote_warnings_and_crop(tmp_path, monkeypatch):
    from diga import unitprep

    class _FakeRef:
        def __init__(self, element):
            self.element = element
        def __str__(self):
            return f"book/p1/{self.element}"

    class _FakeEl:
        def __init__(self, element, rows):
            self.ref = _FakeRef(element)
            self._st = {"retired": False, "base": "r1", "rows": rows}
        def state(self):
            return self._st

    # Valid gapped continuation footnotes produce no false alarm
    ok_fn = _FakeEl("footnotes", {
        "r001": {"key": "^1^", "text": "Average."},
        "r002": {"key": "^3^", "text": "Eritrea."},
        "r003": {"key": "^9^", "text": "Estimate."},
    })
    assert unitprep._footnote_warnings([ok_fn], [("book/p1/t/r001/c1", "^3^", "10")]) == []

    # Out-of-order key, template placeholder, and table key absent from page footnotes all warn
    bad_fn = _FakeEl("footnotes", {
        "r001": {"key": "key", "text": "text"},
        "r002": {"key": "^1^", "text": "One."},
        "r003": {"key": "^8^", "text": "Eight."},
        "r004": {"key": "^4^", "text": "Four."},
    })
    warns = unitprep._footnote_warnings([bad_fn], [("book/p1/t/r001/c1", "^5^", "42")])
    assert any("placeholder" in w for w in warns)
    assert any("out of order or duplicated" in w for w in warns)
    assert any("5" in w and "not present" in w for w in warns)

    # _render_page_images passes footnotes_ref at 300 dpi with padding
    seen_cmds = []
    def fake_run(run, argv, **kw):
        seen_cmds.append(argv)
        for idx, tok in enumerate(argv):
            if tok == "-c":
                parts = argv[idx + 1].split()
                if "--out" in parts:
                    Path(parts[parts.index("--out") + 1]).write_bytes(b"PNG")
        return 0, ""
    monkeypatch.setattr(unitprep, "_run_diga", fake_run)
    imgs = unitprep._render_page_images("book", 1, [], tmp_path, {}, footnotes_ref="book/p1/footnotes")
    assert imgs.get("footnotes_png", "").endswith("p1_footnotes.png")
    assert any("book/p1/footnotes --dpi 300 --pad 25" in " ".join(c) for c in seen_cmds)


def test_lookalikes_ignores_labels_and_footnotes_and_glyphs_threshold_avoids_2bin_cliff(tmp_path, monkeypatch):
    import numpy as np
    from diga import crossread, glyphs, element, lib

    # 1. glyphs._threshold on ~9,500 digits at right=0.999 must not collapse to a 50% cliff
    rng = np.random.default_rng(7)
    conf = rng.random(9500).astype(np.float32)
    ok = (rng.random(9500) > np.where(conf < 0.15, 0.04, 0.0002)).astype(float)
    got = glyphs._threshold(conf, ok, glyphs.SURE_STRICT)
    assert got is not None
    thr, share, right = got
    assert thr < 0.35 and share > 0.70 and right >= 0.999

    # 2. crossread._lookalikes_raw ignores label/footnote-key corrections and keeps pure figure digits
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    src = tmp_path / "library" / "sources" / "book"
    src.mkdir(parents=True)
    (src / "source.json").write_text('{"slug":"book","pdf_pages":1,"facts":{}}', encoding="utf-8")
    for el_name, evs in [
        ("footnotes", [{"n": 1, "event": "reading", "reading": "r1"}, {"n": 2, "event": "adopt", "reading": "r1"},
                       {"n": 3, "event": "correct", "row": "r001", "col": "a", "before": "1", "after": "2"}]),
        ("crops", [{"n": 1, "event": "reading", "reading": "r1"}, {"n": 2, "event": "adopt", "reading": "r1"},
                   {"n": 3, "event": "correct", "row": "r001", "col": "a", "before": "Turkey ^11^", "after": "Turkey ^21^"},
                   {"n": 4, "event": "correct", "row": "r001", "col": "a", "before": "16,901", "after": "16,904"}]),
    ]:
        ed = src / "pages" / "0001" / el_name
        (ed / "readings").mkdir(parents=True)
        (ed / "readings" / "r1.json").write_text('{"kind":"table","columns":[{"id":"a"}],"rows":[{"id":"r001","cells":{"a":"1"}}]}', encoding="utf-8")
        (ed / "events.jsonl").write_text("\n".join(json.dumps(e) for e in evs) + "\n", encoding="utf-8")
    subs, total = crossread._lookalikes_raw("book")
    assert total == 1
    assert subs == {"1": [("4", 1)]}
