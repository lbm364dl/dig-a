"""R57: dig-a runs the agents. No real agent is launched here: the launcher is injected."""
import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pymupdf
import pytest

from diga import cli, harness as H, lib, pin, runner

READY = """
[book]
slug = "book"
wave = {wave}
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t7"
title = "Table 7"
pages = [1]
[[unit]]
id = "t8"
title = "Table 8"
pages = [2]
"""


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for n in range(3):
        doc.new_page().insert_text((72, 100), f"Table {7 + n} page {n + 1}")
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    for p, name in ((1, "t7"), (2, "t8")):
        f = tmp_path / f"{name}.csv"
        f.write_text("region,maize\nBantam,120\nBatavia,200\n", encoding="utf-8")
        assert cli.main(["import", f"book/p{p}/{name}", str(f), "--method", "typed by hand"]) == 0
        assert cli.main(["name", f"book/p{p}/{name}", "--ours", f"table {name}"]) == 0
    return tmp_path


def ready(wave=4):
    H.path("book").write_text(READY.format(wave=wave), encoding="utf-8")


_ONE_AGENT = threading.RLock()


@contextmanager
def as_agent(env):
    """Run cli commands in this process as the launched agent would: its DIGA_RUN and name, no maintainer escape. One agent at a
    time: the environment is the process's, and the fake agents of a wave or of several refreshes run in threads side by side
    (one's token replaced the other's: test_rounds_run_what_agents_can_settle… failed once in three whole runs, 2026-11-26)."""
    with _ONE_AGENT:
        keep = {k: os.environ.get(k) for k in ("DIGA_RUN", "DIGA_BY", "DIGA_MAINTAINER")}
        os.environ.pop("DIGA_MAINTAINER", None)
        os.environ["DIGA_RUN"], os.environ["DIGA_BY"] = env["DIGA_RUN"], env["DIGA_BY"]
        try:
            yield
        finally:
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def result_line(cost=0.12):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1", "num_turns": 3, "total_cost_usd": cost,
                       "duration_ms": 900, "modelUsage": {"claude-sonnet": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 5}},
                       "structured_output": {"status": "done", "summary": "ok", "harness": "harness: nothing", "not_verified": "-"}})


def test_gate_refuses_book_changes_outside_a_run(book, monkeypatch, capsys):
    monkeypatch.delenv("DIGA_MAINTAINER")
    assert cli.main(["show", "book/p1/t7"]) == 0                       # reading is free
    assert cli.main(["fact", "book", "title", "X", "--basis", "seen"]) == 0
    capsys.readouterr()
    assert cli.main(["fix", "book/p1/t7/r002/maize", "--to", "201", "--seen", "201", "--reason", "x"]) == 1
    err = capsys.readouterr().err
    assert "no harness yet" in err and "dig-a harness run book" in err
    assert cli.main(["harness", "init", "book"]) == 0
    capsys.readouterr()
    assert cli.main(["fix", "book/p1/t7/r002/maize", "--to", "201", "--seen", "201", "--reason", "x"]) == 1
    assert "runs only inside a harness run" in capsys.readouterr().err
    assert cli.main(["harness", "next", "book"]) == 1
    assert cli.main(["complaints", "book", "--file", "plan", "--text", "x"]) == 1
    # the maintainer's escape works and is recorded
    assert cli.main(["fix", "book/p1/t7/r002/maize", "--to", "201", "--seen", "201", "--reason", "x", "--as-maintainer", "typo seen on the scan"]) == 0
    log = lib.read_jsonl(runner.runs_root() / "maintainer.jsonl")
    assert log[-1]["why"] == "typo seen on the scan" and log[-1]["books"] == ["book"] and log[-1]["cmd"] == "fix"
    assert cli.main(["--as-maintainer", "", "fix", "book/p1/t7"]) == 1   # a reason is required
    # a token that names no running run is refused
    monkeypatch.setenv("DIGA_RUN", "nope")
    capsys.readouterr()
    assert cli.main(["note", "book/p1/t7/r001", "--text", "x"]) == 1
    assert "names no run" in capsys.readouterr().err


def test_dry_run_prints_command_and_prompt_and_launches_nothing(book, capsys):
    cli.main(["harness", "init", "book"])
    capsys.readouterr()
    assert cli.main(["harness", "run", "book", "--dry-run", "--note", __file__]) == 0
    out = capsys.readouterr().out
    assert "--model opus" in out and "plan unit" in out and "From the coordinator" in out and "nothing launched" in out
    assert not any(e["event"] == "claimed" for e in H.events("book"))
    ready()
    assert cli.main(["harness", "run", "book", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--model sonnet" in out and "Unit t7" in out and "--permission-mode dontAsk" in out and "DIGA_RUN=" in out
    assert "report.md" in out and "--by <you>" not in out


def test_a_run_claims_its_unit_and_the_agent_finishes_it_with_the_token(book, tmp_path, capsys):
    ready()
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        seen.update(cmd=cmd, prompt=prompt, env=env)
        assert "DIGA_MAINTAINER" not in env and env["DIGA_RUN"] and "ANTHROPIC_API_KEY" not in env
        with as_agent(env):
            assert cli.main(["note", "book/p1/t7/r001", "--text", "looked at it"]) == 0           # its own page
            assert cli.main(["note", "book/p2/t8/r001", "--text", "not mine"]) == 1               # another unit's page
            assert cli.main(["harness", "next", "book"]) == 1                                      # the runner hands out units
            assert cli.main(["harness", "run", "book", "t8"]) == 1                                 # a run does not start runs
            assert cli.main(["harness", "done", "book", "t8", "--report", __file__]) == 1          # not its unit
            assert cli.main(["harness", "improve", "book", "--what", "x", "--result", "y"]) == 1   # not a step run
            assert cli.main(["fix", "book/p1/t7/r001/maize", "--to", "1", "--seen", "1", "--reason", "x", "--as-maintainer", "no"]) == 1
            (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 0
        (folder / "transcript.jsonl").write_text(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}) + "\n" + result_line() + "\n", encoding="utf-8")
        return 0
    rc = runner.run_one("book", "t7", launcher=agent, say=lambda *a: None)
    assert rc == 0
    assert "--model" in seen["cmd"] and seen["cmd"][seen["cmd"].index("--model") + 1] == "sonnet"
    assert "Unit t7" in seen["prompt"]
    done = [e for e in H.events("book") if e["event"] == "done"]
    run = runner.find_run(done[-1]["run"])
    assert done[-1]["by"] == run["by"] and run["exit"] == 0 and run["status"] == "ended"
    assert run["usage"]["output"] == 20 and run["cost_usd"] == 0.12 and run["session_id"] == "s-1"
    assert Path(run["dir"], "prompt.md").is_file() and Path(run["dir"], "system.md").read_text(encoding="utf-8").startswith("You are an agent started")
    # after the run its token is no longer valid
    with as_agent({"DIGA_RUN": run["id"], "DIGA_BY": "x"}):
        assert cli.main(["note", "book/p1/t7/r001", "--text", "late"]) == 1


def test_pin_noise_write_under_a_run_is_scoped_to_its_own_unit_pages(book, tmp_path, monkeypatch):
    """dig-a pin-noise BOOK --write ignored the run's unit-page scope and rewrote every pin.json of the book (anuario-es-1932 c001):
    cmd_pin_noise now asks renoise_all for the run's own unit pages alone, like every other write command under DIGA_RUN."""
    ready()
    calls = []
    monkeypatch.setattr(pin, "renoise_all", lambda slug, write=False, pages=None: (calls.append((slug, write, pages)), {})[1])

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            assert cli.main(["pin-noise", "book", "--write"]) == 0
            (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 0
        (folder / "transcript.jsonl").write_text(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}) + "\n" + result_line() + "\n",
                                                  encoding="utf-8")
        return 0
    rc = runner.run_one("book", "t7", launcher=agent, say=lambda *a: None)
    assert rc == 0
    assert calls == [("book", True, {1})]           # t7 is pages [1]: t8's page 2 is left out


def test_a_run_that_does_not_finish_gives_the_unit_back(book):
    ready()
    rc = runner.run_one("book", "t7", launcher=lambda *a: 1, say=lambda *a: None)
    assert rc == 4
    _, st, _ = H.state("book")
    assert st["t7"]["state"] == "todo"
    ev = [e for e in H.events("book") if e["event"] == "released"][-1]
    assert ev["run"] and "failed" in ev["why"]


def test_a_locked_unit_is_not_run_twice(book):
    ready()
    with runner.unit_lock("book", "t7", "other-run"):
        with pytest.raises(runner.Busy):
            runner.run_one("book", "t7", launcher=lambda *a: 0, say=lambda *a: None)


def test_a_wave_runs_units_in_parallel_processes(book):
    ready(wave=2)
    root = Path(__file__).resolve().parents[1]
    for p, name in ((1, "t7"), (2, "t8")):        # the structure (R61) is checked in the child's hand-in, as in dig-a
        assert cli.main(["map-add", "book", "--kind", "table", "--title", name, "--pdf-pages", str(p), "--basis", "test"]) == 0
        assert cli.main(["part", f"book/p{p}/{name}", "--of", f"m00{p}", "--as", "table"]) == 0

    def agent(cmd, prompt, env, folder, timeout):      # a real child process with the run's environment, as claude would be
        unit = json.loads((folder / "run.json").read_text(encoding="utf-8"))["unit"]
        (folder / "report.md").write_text("done\nharness: nothing", encoding="utf-8")
        env = {**env, "PYTHONPATH": str(root / "src")}
        # placement (R24) is tested in tests/test_placement.py: this fixture has no boxes, so the child leaves it out as conftest does
        code = ("import sys; from diga import cli, harness; harness.placement_bound = harness.faithful_bound = harness.build_bound = lambda *a: False; "
                "sys.exit(cli.main(sys.argv[1:]))")
        p = subprocess.run([sys.executable, "-c", code, "harness", "done", "book", unit, "--report", str(folder / "report.md")],
                           env=env, capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
        return 0
    said = []
    assert runner.run_wave("book", launcher=agent, say=lambda *a: said.extend(a)) == 0
    runs = [r for r in runner.list_runs("book") if r["kind"] == "unit"]
    assert len({r["wave"] for r in runs}) == 1
    assert f"where each unit's minutes and dollars went, and what its agent was doing: dig-a harness runs book --time {runs[0]['wave']}" in said
    _, st, _ = H.state("book")
    assert st["t7"]["state"] == st["t8"]["state"] == "done"
    assert len({e["run"] for e in H.events("book") if e["event"] == "done"}) == 2
    # the wave is spent: the next thing due is the book's step, on its own
    assert runner.choose("book", None) == ("step", None)


def test_models_come_from_the_config_and_a_library_override(book):
    assert runner.settings_for("plan")["model"] == "opus" and runner.settings_for("unit")["model"] == "sonnet"
    assert runner.settings_for("project")["model"] == "opus" and runner.settings_for("step")["model"] == "sonnet"
    (lib.home() / "harness-run.toml").write_text('[model]\nunit = "haiku"\n', encoding="utf-8")
    assert runner.settings_for("unit")["model"] == "haiku" and runner.settings_for("plan")["model"] == "opus"


def _plan_book(tmp_path, report_lessons=True):
    cli.main(["harness", "init", "book"])
    src = lib.source_dir("book")
    (src / "method").mkdir(exist_ok=True)
    (src / "brief.txt").write_text("brief", encoding="utf-8")
    (src / "method" / "experiments.toml").write_text(
        '[typed]\ntest = "pdf 1 typed"\nresult = "2 errors (digits)"\ntime = "3 min"\n'
        '[vlm]\ntest = "no pages named"\nresult = "better"\n', encoding="utf-8")
    lib.append_jsonl(src / "map.jsonl", lambda ex: {"id": "m001", "kind": "volume", "title": "Vol I", "pdf_pages": [1, 2, 3]})
    H.path("book").write_text(READY.format(wave=4).replace('status = "ready"', 'status = "ready"\ntried = ["typed", "vlm"]')
                              .replace('summary = "typed by hand"', 'summary = "typed by hand"\nbrief = "brief.txt"'), encoding="utf-8")
    r = tmp_path / "plan-report.md"
    r.write_text("survey\nlessons: adopted none, tested p49 boxes, rejected spreads\nharness: nothing" if report_lessons else "survey", encoding="utf-8")
    return r


def test_plan_acceptance_asks_for_substance(book, tmp_path, capsys):
    report = _plan_book(tmp_path, report_lessons=False)
    h = H.load("book")
    problems = H.verify_plan("book", h, fresh=True, report=report.read_text(encoding="utf-8"))
    text = "\n".join(problems)
    assert "experiment vlm: no pages" in text and "no numbers in result" in text and "no cost" in text
    assert "pdf 3 (1 pages) in no unit" in text
    assert "map m001" in text and "has no anchor" in text
    assert "lessons" in text
    assert H.verify_plan("book", h) == []                       # not retroactive: a recheck of an accepted plan asks only what it did
    # fixed: the experiment measured, page 3 left out, an anchor, the lessons said
    src = lib.source_dir("book")
    (src / "method" / "experiments.toml").write_text(
        '[typed]\ntest = "pdf 1 typed"\nresult = "2 errors (digits)"\ntime = "3 min"\n'
        '[vlm]\npages = [1]\nresult = "1 error of 12 cells"\ncalls = 2\n', encoding="utf-8")
    assert cli.main(["left-out", "book", "3", "--why", "a blank page at the end of the book, nothing printed"]) == 0
    assert cli.main(["anchor", "book", "--pdf-page", "1", "--printed", "1", "--seen", "1 at foot"]) == 0
    report.write_text("survey\nlessons: adopted none, tested p49 boxes, rejected spreads\nharness: nothing", encoding="utf-8")
    assert H.verify_plan("book", H.load("book"), fresh=True, report=report.read_text(encoding="utf-8")) == []


def test_trial_pages_must_be_settled(book, tmp_path):
    _plan_book(tmp_path)
    cli.main(["check", "book/p1/t7"])
    assert cli.main(["flag", "book/p1/t7/r001/maize", "--reason", "smudged", "--why", "smudge"]) == 0
    problems = H.plan_substance("book", H.load("book"), None)
    assert any("open issue" in p and "book/p1/t7" in p for p in problems)


def test_claims_about_diga_are_unverified_until_checked(book, capsys):
    cli.main(["harness", "init", "book"])
    assert cli.main(["complaints", "book", "--file", "plan", "--text", "dig-a cannot box anything that is not a number", "--scope-new", "dig-a"]) == 0
    assert cli.main(["complaints", "book", "--file", "plan", "--text", "the brief is long"]) == 0
    cs = H.complaints("book")
    assert cs["c001"]["claim"] == "unverified" and not cs["c002"].get("claim")
    capsys.readouterr()
    cli.main(["complaints", "book"])
    assert "[UNVERIFIED claim about dig-a] dig-a cannot box" in capsys.readouterr().out
    assert cli.main(["complaints", "book", "--claim", "c001", "--verified", "x", "--refuted", "y"]) == 1
    assert cli.main(["complaints", "book", "--claim", "c001", "--refuted", "pin REF/row/col --box boxes any cell", "--in-part"]) == 0
    c = H.complaints("book")["c001"]
    assert c["claim"] == "refuted in part" and c["status"] == "open"
    assert H.claim_mark(c).startswith("[REFUTED IN PART: pin REF")


def test_checking_a_claim_needs_no_run(book, monkeypatch):
    cli.main(["harness", "init", "book"])
    cli.main(["complaints", "book", "--file", "plan", "--text", "dig-a has no image cell", "--scope-new", "dig-a"])
    monkeypatch.delenv("DIGA_MAINTAINER")
    assert cli.main(["complaints", "book", "--claim", "c001", "--verified", "grep: no image kind in element.py"]) == 0
    assert cli.main(["complaints", "book", "--fixed", "c001", "--how", "x"]) == 1        # closing it is a run's work


def test_a_trial_works_on_its_few_pages_and_marks_no_unit_done(book, tmp_path):
    ready()
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        seen["prompt"] = prompt
        with as_agent(env):
            assert cli.main(["note", "book/p1/t7/r001", "--text", "looked"]) == 0               # its page
            assert cli.main(["note", "book/p2/t8/r001", "--text", "not mine"]) == 1             # not a page of the trial
            (folder / "report.md").write_text("tried it\nharness: nothing", encoding="utf-8")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 1   # not its unit
            assert cli.main(["harness", "done", "book", "trial-1-1", "--report", str(folder / "report.md")]) == 0
        (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
        return 0
    assert runner.run_trial("book", "1", launcher=agent, say=lambda *a: None) == 0
    assert "trial on pdf 1-1" in seen["prompt"]
    evs = H.events("book")
    assert any(e["event"] == "trial_passed" and e["unit"] == "trial-1-1" for e in evs)
    assert not any(e["event"] == "done" and e["unit"] != "plan" for e in evs)                     # no unit marked done
    with pytest.raises(lib.DigaError, match="one to four"):
        runner.parse_pages("1-9")


TODAYS_SETTINGS = '{"disableAllHooks": true}'


def _unit_command(monkeypatch, **env):
    monkeypatch.setenv("DIGA_CLAUDE", "/nonexistent/claude")
    for k in ("DIGA_UNIT_HOOKS", "DIGA_UNIT_HOOKS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    run = runner.new_run("unit", "book", "t7")
    return run, runner.command(run)


def test_unit_hooks_are_off_by_default_and_the_command_is_todays(book, monkeypatch):
    run, cmd = _unit_command(monkeypatch)
    assert run["hooks"] == []
    assert cmd[cmd.index("--settings") + 1] == TODAYS_SETTINGS and cmd[cmd.index("--setting-sources") + 1] == "project"
    assert runner.command({k: v for k, v in run.items() if k != "hooks"}) == cmd
    run2, cmd2 = _unit_command(monkeypatch, DIGA_UNIT_HOOKS="none")
    assert run2["hooks"] == [] and runner.command({**run2, **{k: run[k] for k in ("id", "session_id", "dir")}}) == cmd


def test_unit_hooks_switched_on_for_one_invocation(book, monkeypatch):
    run, cmd = _unit_command(monkeypatch, DIGA_UNIT_HOOKS="stop,looks")
    assert run["hooks"] == ["stop", "looks"]
    s = json.loads(cmd[cmd.index("--settings") + 1])
    assert "disableAllHooks" not in s and set(s["hooks"]) == {"PreToolUse", "Stop"}
    assert f"-m diga.unithooks stop {run['dir']}" in s["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert cmd[cmd.index("--setting-sources") + 1] == "project"
    off = runner.command({**run, "hooks": []})
    assert [c for c in cmd if not c.startswith('{"hooks"')] == [c for c in off if c != TODAYS_SETTINGS]
    plan = runner.new_run("plan", "book", "plan")
    assert "hooks" not in plan and TODAYS_SETTINGS in runner.command(plan)


def test_unit_hooks_from_the_config_and_the_environment_over_it(book, monkeypatch):
    (lib.home() / "harness-run.toml").write_text('[hooks]\nunit = ["looks"]\n', encoding="utf-8")
    assert _unit_command(monkeypatch)[0]["hooks"] == ["looks"]
    assert _unit_command(monkeypatch, DIGA_UNIT_HOOKS="")[0]["hooks"] == []
    assert _unit_command(monkeypatch, DIGA_UNIT_HOOKS="stop")[0]["hooks"] == ["stop"]
    with pytest.raises(lib.DigaError, match="DIGA_UNIT_HOOKS"):
        _unit_command(monkeypatch, DIGA_UNIT_HOOKS="stop,eyes")


def test_a_run_with_the_stop_hook_records_what_it_had_and_what_the_hooks_did(book, monkeypatch):
    import io
    from diga import unithooks
    ready()
    monkeypatch.setenv("DIGA_CLAUDE", "/nonexistent/claude")
    monkeypatch.setenv("DIGA_UNIT_HOOKS", "stop")
    said = []

    def stop_hook(folder):
        out = io.StringIO()
        unithooks.main(["stop", str(folder)], io.StringIO('{"hook_event_name": "Stop", "stop_hook_active": false}'), out)
        return json.loads(out.getvalue()) if out.getvalue() else None

    def agent(cmd, prompt, env, folder, timeout):
        assert '"Stop"' in cmd[cmd.index("--settings") + 1]
        said.append(stop_hook(folder))
        with as_agent(env):
            (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 0
        said.append(stop_hook(folder))
        (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
        return 0
    lines = []
    assert runner.run_one("book", "t7", launcher=agent, say=lambda *a: lines.extend(a)) == 0
    assert said[0]["decision"] == "block" and "dig-a harness done book t7" in said[0]["reason"] and said[1] is None
    run = runner.find_run([e for e in H.events("book") if e["event"] == "done"][-1]["run"])
    assert run["hooks"] == ["stop"] and run["hooks_did"] == {"stop refused": 1}
    assert any("hooks: stop: stop refused 1" in str(x) for x in lines)


def test_a_hand_ins_dry_run_is_reading_and_any_run_may_ask_it():
    # a book step that fixed a book check could not see what else a unit's hand-in needs (fao-crops-1953 t01b, tdc imp-064-065)
    import argparse
    dry = argparse.Namespace(cmd="harness", action="done", unit="t7", dry_run=True, source="book")
    real = argparse.Namespace(cmd="harness", action="done", unit="t7", dry_run=False, source="book")
    assert not runner.changes_book(dry) and runner.changes_book(real)
    for unit in ("comments", "trial-p5"):         # these hand-ins record what they pass, dry run or not
        assert runner.changes_book(argparse.Namespace(cmd="harness", action="done", unit=unit, dry_run=True, source="book"))


def test_a_child_that_exits_before_reading_its_prompt_does_not_kill_the_runner(tmp_path):
    # the prompt went through a pipe; with SIGPIPE at its default (cli.main sets it) a child gone before reading killed the runner
    import signal
    old = signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        rc = runner.launch_claude([sys.executable, "-c", "import sys; sys.exit(3)"], "x" * 2_000_000, dict(os.environ), tmp_path, 30)
    finally:
        signal.signal(signal.SIGPIPE, old)
    assert rc == 3
    rc = runner.launch_claude([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], "abc", dict(os.environ), tmp_path, 30)
    assert rc == 0 and (tmp_path / "transcript.jsonl").read_text().strip() == "3"
