"""A book step beside its units (docs/harness.md, 'A book step beside its units'): a step is due by what there is to learn from,
not by every `done` line; a step under way holds no unit back; `--wave` starts a due step and the units beside it; the step's
judge works on the book's diff against a copy dig-a took when the step began.

The sequence is tdc-fr-1867-1876-p1's night of 2026-11-30 (times from the runs' run.json and the book's harness-log.jsonl)."""
import json
import os
import threading
import time

import pytest

from diga import cli, harness as H, lib, runner

from test_runner import book, ready  # noqa: F401  (the fixture: a three-page book with t7 and t8)

NIGHT_UNITS = ["imp-188-191", "imp-192-195", "imp-196-199", "imp-200-203", "imp-204-207", "imp-208-211", "imp-212-215",
               "imp-216-219", "imp-220-223", "imp-224-227", "imp-228-231", "imp-232-233"]

NIGHT = """
[book]
slug = "book"
wave = 4
{extra}
[plan]
status = "ready"
[method]
summary = "typed by hand"
[[unit]]
id = "plan"
pages = []
kind = "plan"
""" + "".join(f'[[unit]]\nid = "{u}"\npages = [{100 + i}]\n' for i, u in enumerate(NIGHT_UNITS))


def night(extra=""):
    H.path("book").write_text(NIGHT.format(extra=extra), encoding="utf-8")


def ev(event, unit=None, at="", **more):
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": event, **({"unit": unit} if unit else {}), "at": at + "+00:00",
                                                     "by": "test", **more})


def step_run(rid, started):
    """A step's run.json, as the runner writes it (its start is where the count toward the next step begins)."""
    d = runner.run_dir(rid, "book")
    d.mkdir(parents=True, exist_ok=True)
    (d / "run.json").write_text(json.dumps({"id": rid, "kind": "step", "slug": "book", "unit": None, "dir": str(d),
                                            "started": started + "+00:00", "status": "ended"}), encoding="utf-8")


def the_night_until_the_reruns():
    """Step f4d9 (23:42-01:43), the wave of 8 (01:49-04:04: five accepted, two of them with their hand-in written twice, three
    refused by the book's check), step 8d35 (04:54-06:37, recorded 06:14), then the three re-runs it unblocked (06:42-06:51)."""
    step_run("20261129T234251-step-f4d9", "2026-11-29T23:42:51")
    ev("improved", at="2026-11-30T01:24:57", run="20261129T234251-step-f4d9")
    for u in NIGHT_UNITS[:8]:
        ev("claimed", u, "2026-11-30T01:49:04")
    ev("done", "imp-188-191", "2026-11-30T02:31:21")
    ev("done", "imp-196-199", "2026-11-30T02:45:45")
    ev("done", "imp-196-199", "2026-11-30T02:46:15")
    ev("rejected", "imp-192-195", "2026-11-30T02:49:27", why="check failed")
    ev("rejected", "imp-192-195", "2026-11-30T02:49:50", why="check failed")
    ev("rejected", "imp-200-203", "2026-11-30T03:07:46", why="check failed")
    ev("done", "imp-204-207", "2026-11-30T03:14:05")
    ev("done", "imp-208-211", "2026-11-30T03:55:25")
    ev("done", "imp-208-211", "2026-11-30T03:57:12")
    ev("done", "imp-212-215", "2026-11-30T04:03:32")
    ev("rejected", "imp-216-219", "2026-11-30T04:04:20", why="check failed")


def test_the_reruns_a_step_unblocked_do_not_make_the_next_step_due(book):
    night()
    the_night_until_the_reruns()
    ln = H.learned("book")
    assert ln["n"] == 8 and len(ln["accepted"]) == 5 and ln["refused"] == ["imp-192-195", "imp-200-203", "imp-216-219"]
    assert H.gate("book") and "8 units tried" in H.gate("book")          # the wave is spent: step 8d35 is due, as it was
    step_run("20261130T045450-step-8d35", "2026-11-30T04:54:50")
    ev("improved", at="2026-11-30T06:14:21", run="20261130T045450-step-8d35")       # a line written before `since` was: its run's start
    for u in ("imp-216-219", "imp-200-203", "imp-192-195"):
        ev("claimed", u, "2026-11-30T06:42:17")
    ev("done", "imp-192-195", "2026-11-30T06:44:22")
    ev("done", "imp-192-195", "2026-11-30T06:44:44")
    ev("done", "imp-216-219", "2026-11-30T06:49:03")
    ev("done", "imp-200-203", "2026-11-30T06:51:49")
    # the old count: four `done` lines since the step's record, with wave = 4, made step 0420 due at 06:55 (28 minutes of the book)
    assert H.state("book")[2] == 4
    ln = H.learned("book")
    assert ln["cut"] == "2026-11-30T04:54:50+00:00" and ln["n"] == 0
    assert ln["again"] == ["imp-192-195", "imp-200-203", "imp-216-219"]
    assert H.gate("book") is None and runner.choose("book", None) == ("unit", "imp-220-223")
    assert "not counted: 3 re-runs finishing units a step had already seen" in H.learned_text(ln)


def test_units_accepted_while_a_step_worked_count_toward_the_next_one(book):
    night()
    the_night_until_the_reruns()
    for u in NIGHT_UNITS[8:12]:                       # a wave beside step 8d35: claimed after it began, accepted before its record
        ev("claimed", u, "2026-11-30T05:00:00")
        ev("done", u, "2026-11-30T06:00:00")
    ev("improved", at="2026-11-30T06:14:21", run="20261130T045450-step-8d35", since="2026-11-30T04:54:50+00:00")
    assert H.state("book")[2] == 0                    # the old count lost them: they were done before the step's record
    ln = H.learned("book")
    assert ln["n"] == 4 and ln["accepted"] == NIGHT_UNITS[8:12]
    assert H.gate("book")                             # and they make the next step due


def test_a_unit_still_being_worked_is_not_counted_yet(book):
    night()
    ev("improved", at="2026-11-30T01:00:00", since="2026-11-30T00:00:00+00:00")
    ev("claimed", "imp-188-191", "2026-11-30T01:10:00")
    ev("rejected", "imp-188-191", "2026-11-30T01:20:00", why="x")
    ev("claimed", "imp-188-191", "2026-11-30T01:30:00")          # tried again, in a run still going
    assert H.learned("book")["n"] == 0
    ev("released", "imp-188-191", "2026-11-30T01:40:00", why="ended not accepted")
    assert H.learned("book")["refused"] == ["imp-188-191"]


def hold_step(rid="20261130T045450-step-8d35", started="2026-11-30T04:54:50"):
    step_run(rid, started)
    return runner.unit_lock("book", H.STEP_LOCK, rid)


def test_a_due_step_under_way_holds_no_unit_back_unless_the_book_says_so(book):
    night()
    the_night_until_the_reruns()
    assert runner.choose("book", None) == ("step", None)
    with pytest.raises(lib.DigaError, match="--wave` starts both"):
        runner.choose("book", "imp-220-223")
    with hold_step():
        assert H.step_under_way("book") == "20261130T045450-step-8d35"
        assert H.gate("book") is None and H.gate("book", under_way=False)
        assert runner.choose("book", None) == ("unit", "imp-192-195")
        assert runner.choose("book", "imp-220-223") == ("unit", "imp-220-223")
        assert "Units go on beside it" in H.step_line("book")
        night(extra="units_beside_step = false")
        assert H.gate("book") and runner.choose("book", None) == ("step", None)
        assert "wait for it" in H.step_line("book")


def test_a_step_holds_the_accepted_units_pages_not_those_of_units_beside_it(book):
    night()
    the_night_until_the_reruns()
    ev("claimed", "imp-220-223", "2026-11-30T05:00:00")
    with hold_step():
        held = {o["lock"]: o["pages"] for o in runner.works_on("book")}
        accepted = [100 + NIGHT_UNITS.index(u) for u in ("imp-188-191", "imp-196-199", "imp-204-207", "imp-208-211", "imp-212-215")]
        assert held["step"] == sorted(accepted)
        assert 100 + NIGHT_UNITS.index("imp-220-223") not in held["step"]
        # the step's own lock keeps no unit still to do out of a wave
        _, st, _ = H.state("book")
        take, left = runner.wave_units("book", st, 20)
        assert "imp-224-227" in take and "imp-192-195" in take and not left


def test_a_unit_on_a_page_another_run_works_now_is_left_out_of_the_wave(book):
    night(extra="")
    H.path("book").write_text(H.path("book").read_text(encoding="utf-8") + '[[unit]]\nid = "shared"\npages = [100, 150]\n',
                              encoding="utf-8")
    _, st, _ = H.state("book")
    with runner.unit_lock("book", "imp-188-191", "refresh-run"):          # a refresh of the unit that also holds pdf 100
        take, left = runner.wave_units("book", st, 20)
    assert "shared" not in take and any(x.startswith("shared: pdf 100 worked now by run refresh-run") for x in left)
    assert "imp-188-191" not in take and "imp-188-191: run refresh-run is on it" in left


def test_wave_starts_a_due_step_and_the_units_beside_it(book):
    night()
    the_night_until_the_reruns()
    src = lib.source_dir("book")
    (src / "check.py").write_text("print('ok')\n", encoding="utf-8")
    units_started = threading.Event()
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        if run["kind"] == "step":
            seen["before"] = sorted(p.name for p in (folder / runner.BOOK_BEFORE).iterdir())
            seen["units_while_step"] = units_started.wait(10)       # the units start while the step works
        else:
            seen.setdefault("units", []).append(run["unit"])
            seen.setdefault("step_held", []).append(H.step_under_way("book"))
            if len(seen["units"]) >= 4:
                units_started.set()
        (folder / "transcript.jsonl").write_text("", encoding="utf-8")
        return 0
    said = []
    runner.run_wave("book", launcher=agent, say=lambda *a: said.extend(a))
    assert seen["units_while_step"] and len(seen["units"]) == 4 and all(seen["step_held"])
    assert seen["before"] == ["check.py", "harness.toml", "source.json"]
    text = "\n".join(map(str, said))
    assert "a book step is due (8 units tried" in text and "starting it, and the wave's units beside it" in text
    kinds = [r["kind"] for r in runner.list_runs("book") if r["id"] != "20261129T234251-step-f4d9"]      # (the night's own step)
    assert kinds.count("step") == 1 and kinds.count("unit") == 4


def test_wave_runs_a_due_step_alone_where_the_book_says_so(book):
    night(extra="units_beside_step = false")
    the_night_until_the_reruns()
    kinds = []

    def agent(cmd, prompt, env, folder, timeout):
        kinds.append(json.loads((folder / "run.json").read_text(encoding="utf-8"))["kind"])
        (folder / "transcript.jsonl").write_text("", encoding="utf-8")
        return 0
    said = []
    runner.run_wave("book", launcher=agent, say=lambda *a: said.extend(a))
    assert kinds == ["step"] and any("runs alone" in str(s) for s in said)


def as_step(rid):
    d = runner.run_dir(rid, "book")
    run = {"id": rid, "kind": "step", "slug": "book", "unit": None, "dir": str(d), "started": lib.now(), "status": "running",
           "pid": os.getpid()}
    runner.save_run(run)
    return run


def test_judge_in_a_step_judges_the_books_diff_against_its_start(book, monkeypatch, capsys):
    night()
    src = lib.source_dir("book")
    (src / "check.py").write_text("a = 1\n", encoding="utf-8")
    run = as_step("20261130T051157-step-test")
    assert runner.snapshot_book("book", run) == 3          # check.py, harness.toml, source.json
    (src / "check.py").write_text("a = 2\n", encoding="utf-8")
    (src / "method").mkdir(exist_ok=True)
    (src / "method" / "note.txt").write_text("new\n", encoding="utf-8")
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "x"})       # a record dig-a writes is no part of the change
    text = runner.book_change(run)
    assert "-a = 1" in text and "+a = 2" in text and "+++ b/library/sources/book/method/note.txt" in text
    assert "harness-log" not in text
    assert "note.txt" not in runner.book_change(run, [str(src / "check.py")])
    monkeypatch.setenv("DIGA_RUN", run["id"])
    said = []
    assert runner.run_judge([], "why", dry_run=True, say=lambda *a: said.extend(a)) == 0
    out = "\n".join(map(str, said))
    assert "judging the step's change to book: 2 file(s)" in out and "+a = 2" in out
    # nothing changed in the paths named: said plainly, with where the copy is
    with pytest.raises(lib.DigaError, match="no file of book changed since this step began"):
        runner.run_judge([str(src / "harness.toml")], "why", dry_run=True, say=lambda *a: None)


def test_judge_of_library_paths_outside_a_step_says_how(book, monkeypatch):
    monkeypatch.delenv("DIGA_RUN", raising=False)
    night()
    with pytest.raises(lib.DigaError, match="the library is not in git") as e:
        runner.run_judge([str(H.path("book"))], "why", dry_run=True, say=lambda *a: None)
    assert "nothing to judge" not in str(e.value) and "dig-a judge --change your run folder/change.diff --book book" in str(e.value)


def test_reports_handed_in_after_the_step_began_do_not_refuse_it(book):
    night()
    ev("done", "imp-188-191", "2026-11-30T04:00:00", report="did it\nharness: the sheet missed a dash")
    ev("done", "imp-220-223", "2026-11-30T05:30:00", report="did it\nharness: the brief is long")
    assert len(H.complaint_gate("book")) == 1 and "2 reports" in H.complaint_gate("book")[0]
    cg = H.complaint_gate("book", since="2026-11-30T04:54:50+00:00")
    assert len(cg) == 1 and "1 reports" in cg[0]
    assert H.complaint_gate("book", since="2026-11-30T03:00:00+00:00") == []


def test_status_says_what_the_step_would_learn_from(book, capsys):
    night()
    the_night_until_the_reruns()
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    out = capsys.readouterr().out
    assert "8 units tried since the last improvement step began (5 accepted, 3 refused); a step is due at 4" in out
    with hold_step():
        assert cli.main(["harness", "status", "book"]) == 0
        out = capsys.readouterr().out
        assert "book step under way: run 20261130T045450-step-8d35" in out and "GATE" not in out


def test_a_steps_record_says_where_it_began_and_the_count_restarts_there(book, tmp_path):
    from test_runner import as_agent, result_line
    ready()
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "improved", "at": lib.now(), "by": "test", "what": "an earlier step"})
    note = tmp_path / "note.txt"
    note.write_text("plan the new part", encoding="utf-8")
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        seen["prompt"] = prompt
        with as_agent(env):
            seen["rc"] = cli.main(["harness", "improve", "book", "--what", "w", "--result", "r", "--harness-unchanged-because", "x",
                                   "--no-reading-trial-because", "t", "--not-judged-because", "nothing changed"])
        (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
        return 0
    assert runner.run_one("book", step=True, note=str(note), launcher=agent, say=lambda *a: None) == 0
    run = next(r for r in runner.list_runs("book") if r["kind"] == "step")
    rec = [e for e in H.events("book") if e["event"] == "improved"][-1]
    assert seen["rc"] == 0 and rec["since"] == run["started"] and rec["run"] == run["id"]
    assert H.step_cut("book")[0] == run["started"]
    assert "dig-a judge --book book --why" in seen["prompt"] and "Units of this book may be running beside you" in seen["prompt"]


def test_the_next_steps_digest_reads_the_units_run_beside_this_one(monkeypatch):
    from diga import unitsdid as U
    monkeypatch.setattr(H, "events", lambda slug: [{"event": "improved", "at": "2026-11-30T06:14:21+00:00",
                                                    "since": "2026-11-30T04:54:50+00:00"}])
    runs = [{"id": "before", "kind": "unit", "started": "2026-11-30T01:49:00+00:00", "ended": "2026-11-30T04:04:00+00:00"},
            {"id": "across", "kind": "unit", "started": "2026-11-30T04:00:00+00:00", "ended": "2026-11-30T05:30:00+00:00"},
            {"id": "beside", "kind": "unit", "started": "2026-11-30T05:00:00+00:00", "ended": "2026-11-30T06:00:00+00:00"},
            {"id": "after", "kind": "unit", "started": "2026-11-30T06:42:00+00:00"},
            {"id": "a-refresh", "kind": "refresh", "started": "2026-11-30T06:42:00+00:00"}]
    monkeypatch.setattr(runner, "list_runs", lambda slug, limit: runs)
    assert [r["id"] for r in U.since_step("b")] == ["across", "beside", "after"]


NO_RECHECK = {"units": 0, "failing": 0, "skipped": 0, "run": 0, "failed": [], "held": {}, "sec": 0}


def improve_in_a_step(seen, extra=(), times=1, between=None):
    from test_runner import as_agent, result_line

    def agent(cmd, prompt, env, folder, timeout):
        for i in range(times):
            if between:
                between()
            with as_agent(env):
                seen.setdefault("rc", []).append(cli.main(["harness", "improve", "book", "--what", "w", "--result", "r",
                                                       "--harness-unchanged-because", "x", "--no-reading-trial-because", "t",
                                                           "--not-judged-because", "nothing changed", *extra]))
        (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
        return 0
    return agent


def test_the_step_made_due_by_units_beside_the_previous_one_is_recorded_and_counted(book, capsys, monkeypatch):
    monkeypatch.setattr(H, "recheck", lambda *a, **k: dict(NO_RECHECK))
    night()
    the_night_until_the_reruns()
    for u in NIGHT_UNITS[8:12]:
        ev("claimed", u, "2026-11-30T05:00:00")
        ev("done", u, "2026-11-30T06:00:00", report=f"did it\nharness: {u} found the sheet short")
    ev("improved", at="2026-11-30T06:14:21", run="20261130T045450-step-8d35", since="2026-11-30T04:54:50+00:00")
    assert H.learned("book")["n"] == 4 and H.gate("book")
    assert len(H.feedback("book")) == 4
    for u in NIGHT_UNITS[8:12]:
        assert cli.main(["complaints", "book", "--file", u, "--nothing", "seen in the test"]) == 0
    seen = {}
    beside = lambda: ev("done", "imp-224-227", lib.now()[:-6], report="did it\nharness: handed in beside this step")
    runner.run_one("book", step=True, launcher=improve_in_a_step(seen, between=beside), say=lambda *a: None)
    assert seen["rc"] == [0], capsys.readouterr().err[-800:]
    rec = [e for e in H.events("book") if e["event"] == "improved"]
    assert len(rec) == 3 and rec[-1]["rests_on"].startswith("units " + ", ".join(NIGHT_UNITS[8:12]))
    assert len(rec[-1]["feedback"]) == 4
    assert [e["at"] for e in H.counted_improvements("book")] == [e["at"] for e in rec]
    assert H.project_since()[0] == 3


def test_a_run_records_one_step(book, capsys, monkeypatch):
    monkeypatch.setattr(H, "recheck", lambda *a, **k: dict(NO_RECHECK))
    night()
    the_night_until_the_reruns()
    seen = {}
    beside = lambda: ev("done", "imp-224-227", lib.now()[:-6])
    runner.run_one("book", step=True, launcher=improve_in_a_step(seen, times=2, between=beside), say=lambda *a: None)
    assert seen["rc"] == [0, 1] and "no unit has been done since it began" in capsys.readouterr().err
    assert len(H.counted_improvements("book")) == 2


def test_two_records_of_one_step_count_once_toward_the_project_step(book):
    night()
    the_night_until_the_reruns()
    ev("improved", at="2026-11-30T06:14:21", run="20261130T045450-step-8d35", since="2026-11-30T04:54:50+00:00")
    ev("done", "imp-220-223", "2026-11-30T06:16:00")
    ev("improved", at="2026-11-30T06:20:00", run="20261130T045450-step-8d35", since="2026-11-30T04:54:50+00:00")
    assert len(H.counted_improvements("book")) == 2
    ev("improved", at="2026-11-30T06:30:00", run="20261130T062500-step-aaaa", since="2026-11-30T06:25:00+00:00")
    assert len(H.counted_improvements("book")) == 3
    ev("improved", at="2026-11-30T06:50:00", run="20261130T064500-step-bbbb", since="2026-11-30T06:45:00+00:00")
    assert len(H.counted_improvements("book")) == 3


def test_feedback_a_step_answers_ends_where_it_began(book):
    night()
    ev("improved", at="2026-11-30T01:00:00", since="2026-11-30T00:00:00+00:00")
    ev("done", "imp-188-191", "2026-11-30T00:30:00", report="x\nharness: beside the last step")
    ev("done", "imp-192-195", "2026-11-30T05:30:00", report="x\nharness: beside this step")
    assert H.feedback("book") == ["imp-188-191: beside the last step", "imp-192-195: beside this step"]
    assert H.feedback("book", until="2026-11-30T04:54:50+00:00") == ["imp-188-191: beside the last step"]


def test_a_rerun_refused_again_is_counted(book):
    night()
    ev("improved", at="2026-11-30T01:00:00", since="2026-11-30T00:30:00+00:00")
    for u in ("imp-188-191", "imp-192-195"):
        ev("claimed", u, "2026-11-30T00:10:00")
        ev("rejected", u, "2026-11-30T00:20:00", why="x")
        ev("claimed", u, "2026-11-30T01:10:00")
    ev("rejected", "imp-188-191", "2026-11-30T01:20:00", why="the step's fix did not hold")
    ev("done", "imp-192-195", "2026-11-30T01:20:00")
    ln = H.learned("book")
    assert ln["refused"] == ["imp-188-191"] and ln["again"] == ["imp-192-195"] and ln["n"] == 1


def test_one_wave_of_units_starts_beside_one_step(book):
    night()
    the_night_until_the_reruns()
    with hold_step(started="2026-11-30T04:54:50"):
        assert H.beside_room("book") == 4
        for u in NIGHT_UNITS[8:11]:
            ev("claimed", u, "2026-11-30T05:00:00")
        assert H.beside_room("book") == 1 and H.gate("book") is None
        assert "1 more may start beside it" in H.step_line("book")
        ev("claimed", "imp-232-233", "2026-11-30T05:01:00")
        g = H.gate("book")
        assert H.beside_room("book") == 0 and g and "a wave of units (wave = 4) has started beside the book step" in g
        with pytest.raises(lib.DigaError, match="has started beside the book step"):
            runner.choose("book", None)
        with pytest.raises(lib.DigaError, match="has started beside the book step"):
            runner.choose("book", "imp-192-195")
        with pytest.raises(lib.DigaError, match="has started beside the book step"):
            runner.run_wave("book", launcher=lambda *a: 0, say=lambda *a: None)
        assert not [r for r in runner.list_runs("book") if r["kind"] == "unit"]


def test_judge_of_library_paths_in_a_step_diffs_the_copy_the_step_kept(book, monkeypatch):
    night()
    src = lib.source_dir("book")
    (src / "sheet.py").write_text("a = 1\n", encoding="utf-8")
    run = as_step("20261129T234251-step-f4d9")
    (lib.Path(run["dir"]) / "sheet.before.py").write_text("a = 0\n", encoding="utf-8")
    monkeypatch.setenv("DIGA_RUN", run["id"])
    said = []
    assert runner.run_judge([str(src / "sheet.py")], "why", dry_run=True, say=lambda *a: said.extend(a)) == 0
    out = "\n".join(map(str, said))
    assert "-a = 0" in out and "+a = 1" in out
    (src / "brief.md").write_text("b\n", encoding="utf-8")
    with pytest.raises(lib.DigaError) as e:
        runner.run_judge([str(src / "brief.md")], "why", dry_run=True, say=lambda *a: None)
    assert "nothing to judge" not in str(e.value) and f"dig-a judge --change {run['dir']}/change.diff --book book" in str(e.value)


def test_the_room_beside_a_step_reads_its_start_from_its_id_when_its_record_is_not_there_yet(book):
    night()
    the_night_until_the_reruns()
    assert H.beside_room("book", rid="20261130T045450-step-none") == 4
