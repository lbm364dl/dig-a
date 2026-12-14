"""R137: a project step works on a copy of dig-a's code of its own, its change reaches the repository only when a judge keeps it, and
the books wait only until one is under way, not until it ends. Before (2026-11-27): the step edited the repository in place, 13 files
over 81 minutes, and no unit of any book started until it had ended; its recheck of every book took another 31 minutes.
No real agent is launched: the launchers are injected, and the repository is one made for the test."""
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from diga import cli, harness as H, lib, runner, settling
from test_runner import as_agent, book, ready  # noqa: F401  (book is a fixture)
from test_settling import _code_repo, _end, _gone_pid

quiet = lambda *a: None       # noqa: E731
RECHECKS: list = []           # the runs after which the books' recheck was started (the fixture starts none)
START_RECHECK = runner.start_recheck          # the real one
KEEP = {"verdict": "keep-in-dig-a", "summary": "a general tool", "what_instead": "", "scope_seen": "", "counter_examples": "",
        "evidence": "", "not_verified": ""}
REJECT = {**KEEP, "verdict": "reject", "summary": "seen on one page only", "what_instead": "leave it to the unit"}
HAND_IN = ["project", "improve", "--what", "a new tool", "--result", "measured on two books", "--expects", "min_per_unit:down",
           "--no-refresh-because", "nothing an accepted unit holds is judged anew"]


@pytest.fixture
def repo(book, tmp_path, monkeypatch):
    """The book of test_runner, ready, with a complaint only dig-a can fix; dig-a's code in a repository of its own; one book step
    makes a project step due; the suite and the books' recheck are not really run."""
    ready()
    r = _code_repo(tmp_path, monkeypatch)
    monkeypatch.setenv("DIGA_NO_REVIEW", "1")
    monkeypatch.setattr(H, "PROJECT_EVERY", 1)
    monkeypatch.setattr(settling, "tests_in", lambda root, **k: (settling.whole(root), "12 passed"))
    monkeypatch.setattr(settling, "tests_pass", lambda **k: (True, "12 passed"))
    RECHECKS.clear()
    monkeypatch.setattr(runner, "start_recheck", lambda run: RECHECKS.append(run["id"]) or SimpleNamespace(pid=1))
    assert cli.main(["complaints", "book", "--file", "t7", "--text", "dig-a has no tool for braces", "--scope-new", "dig-a"]) == 0
    return r


def a_book_step(at=None, line="t7: the brief is long"):
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "x", "at": at or lib.now(), "by": "test"})
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "improved", "at": at or lib.now(), "by": "test", "what": "a book step",
                                                    "feedback": [line]})


def unit_agent(cmd, prompt, env, folder, timeout):
    run = runner.find_run(env["DIGA_RUN"])
    (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
    with as_agent(env):
        assert cli.main(["harness", "done", "book", run["unit"], "--report", str(folder / "report.md")]) == 0
    return _end(folder)


def agents(repo, seen, verdict=KEEP, hand_in=True, meanwhile=None):
    """The project step's agent (it changes two files of its copy, closes a complaint, hands in) and its judge."""
    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        seen.setdefault("runs", []).append(run)
        if run["kind"] == "project":
            root = Path(env["DIGA_ROOT"])
            seen["root"] = root
            assert root != repo and str(root) == run["root"] and env["PYTHONPATH"] == f"{root}/src"
            assert str(root) in (folder / "system.md").read_text(encoding="utf-8") and f"Edit(/{root}/**)" in " ".join(cmd)
            (root / "src" / "new.py").write_text("made by the step\n", encoding="utf-8")
            (root / "src" / "a.py").write_text("one\nchanged by the step\n", encoding="utf-8")
            if meanwhile:
                meanwhile(run)
            with as_agent(env):
                assert cli.main(["note", "book/p2/t8/r001", "--text", "a step on a copy changes no book"]) == 1
                assert cli.main(["complaints", "book", "--file", "t7", "--text", "a new one, from a copy"]) == 1
                assert cli.main(["complaints", "book", "--fixed", "c001", "--how", "dig-a brace does it"]) == 0
                assert cli.main(["project", "land", run["id"]]) == 1
                if hand_in:
                    assert cli.main(HAND_IN) == 0
            return _end(folder)
        if run["kind"] == "judge":
            seen["judge"] = run["id"]
            assert run["root"] == str(seen["root"]) and "made by the step" in prompt and "a new tool" in prompt and "12 passed" in prompt
            assert not (repo / "src" / "new.py").exists()          # judged in the copy: still not in the repository
            return _end(folder, verdict)
        raise AssertionError(run["kind"])
    return agent


def porcelain(repo):
    return subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout.split("\n")


def recorded():
    return [e for e in H.project_events() if e["event"] == "project_improved"]


def test_books_wait_only_until_a_project_step_is_under_way(repo, capsys):
    a_book_step()
    # due, and none under way: no unit, wave or step of any book starts, and the refusal says what does
    with pytest.raises(lib.DigaError, match="due for one.*Books wait until one is under way, not until it ends.*dig-a project run"):
        runner.choose("book", "t7")
    with pytest.raises(lib.DigaError, match="due for one"):
        runner.run_one("book", "t7", launcher=unit_agent, say=quiet)
    assert cli.main(["harness", "next", "book"]) == 1
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    assert "PROJECT GATE: 1 book improvement steps since the last project step" in capsys.readouterr().out
    (repo / "src" / "other.py").write_text("someone else's work, not committed\n", encoding="utf-8")
    seen = {}

    def meanwhile(run):
        # the step's edits are in its copy (which has the checkout's uncommitted work too), not in the repository
        assert not (repo / "src" / "new.py").exists() and (repo / "src" / "a.py").read_text(encoding="utf-8") == "one\n"
        assert porcelain(repo) == ["?? src/other.py", ""] and (seen["root"] / "src" / "other.py").is_file()
        # one is under way: the books go on. A unit starts and is accepted while the step works
        st = H.project_step()
        assert st["due"] and st["state"] == "running" and st["run"] == run["id"] and H.project_gate() is None
        assert runner.works_on("book") == []                      # and it stands in no settling run's way: it changes no book
        assert runner.run_one("book", "t7", launcher=unit_agent, say=quiet) == 0
        assert H.state("book")[1]["t7"]["state"] == "done"
        capsys.readouterr()
        assert cli.main(["harness", "status", "book"]) == 0 and cli.main(["project", "status"]) == 0
        out = capsys.readouterr().out
        assert f"project step under way: run {run['id']}" in out and "no book waits for it" in out and "PROJECT GATE" not in out
        assert "a project step is under way" in out and "No book waits for it" in out
    out = []
    assert runner.run_project(launcher=agents(repo, seen, meanwhile=meanwhile), say=lambda *a: out.extend(map(str, a))) == 0
    run = runner.find_run(seen["runs"][0]["id"])
    # after it ends: the repository holds the change, not committed; the copy is gone; the step is recorded with its run and judge
    assert (repo / "src" / "new.py").read_text(encoding="utf-8") == "made by the step\n"
    assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "one\nchanged by the step\n"
    assert sorted(porcelain(repo)) == ["", " M src/a.py", "?? src/new.py", "?? src/other.py"]
    assert not seen["root"].exists() and list(settling.copies_dir().iterdir()) == []
    assert str(seen["root"]) not in subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout
    rec = recorded()[-1]
    assert rec["run"] == run["id"] and rec["judge"] == seen["judge"] and rec["since"] == run["started"] and rec["what"] == "a new tool"
    assert rec["feedback"] == ["book t7: the brief is long"] and rec["expects"] == [["min_per_unit", -1]] and rec["no_refresh_because"]
    assert run["exit"] == 0 and run["landed"] and run["status"] == "ended" and f"kept (judge {seen['judge']}): a general tool" in run["why"]
    # what it said of the book's complaint was written only now; the books' recheck was started beside the rest
    c = H.complaints("book")["c001"]
    assert c["status"] == "fixed" and c["how"] == "dig-a brace does it"
    assert RECHECKS == [run["id"]]
    # and the run's last lines say what the coordinator does next
    text = "\n".join(out)
    assert "NEXT (coordinator): the change is in" in text and f'git commit -m "Project step {run["id"]} (judge {seen["judge"]}: keep-in-dig-a)"' in text
    assert "verdict.json" in text and "recheck.log" in text
    # the commit it names takes the files of its change, and only those: other uncommitted work stands in the checkout
    add = "git add -A -- src/a.py src/new.py && git commit -m"
    assert f"commit the 2 files of its change ({run['dir']}/change.diff), and only those: {add}" in text
    assert "other.py" not in text and "git add -A -- src docs tests" not in text
    # the count restarted: no step is due
    assert H.project_step()["due"] is False and H.project_gate() is None and runner.choose("book", "t8") == ("unit", "t8")
    capsys.readouterr()
    assert cli.main(["project", "status"]) == 0
    out = capsys.readouterr().out
    assert "no project step due" in out and f"[run {run['id']}, kept by judge {seen['judge']}]" in out
    assert "the books were not rechecked after it" in out and "dig-a project recheck" in out          # (the test starts none)
    assert "NEXT (coordinator): the change is in" in out and add in out          # until it is committed, the status says so again
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)          # noqa: E731
    g("add", "-A", "--", "src/a.py", "src/new.py")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"Project step {run['id']} (judge {seen['judge']}: keep-in-dig-a)")
    assert porcelain(repo) == ["?? src/other.py", ""]          # the other work is as it was, not in the step's commit
    assert cli.main(["project", "status"]) == 0 and "NEXT (coordinator)" not in capsys.readouterr().out


def test_the_complaint_stays_open_until_the_change_is_kept(repo):
    a_book_step()
    seen = {}

    def meanwhile(run):
        with as_agent({"DIGA_RUN": run["id"], "DIGA_BY": run["by"]}):
            assert cli.main(["complaints", "book", "--fixed", "c001", "--how", "said from the copy"]) == 0
        assert H.complaints("book")["c001"]["status"] == "open"
        assert [e["slug"] for e in lib.read_jsonl(Path(run["dir"]) / runner.WHEN_KEPT)] == ["book"]
    assert runner.run_project(launcher=agents(repo, seen, verdict=REJECT, meanwhile=meanwhile), say=quiet) == 3
    assert H.complaints("book")["c001"]["status"] == "open"          # the change was not kept: nothing was said to the book


def test_a_project_step_that_is_not_kept_brings_the_gate_back(repo, capsys):
    a_book_step()
    # the judge does not keep it: nothing reaches the repository, the patch stays, no step is recorded, and the books wait again
    seen, out = {}, []
    assert runner.run_project(launcher=agents(repo, seen, verdict=REJECT), say=lambda *a: out.extend(map(str, a))) == 3
    run = runner.find_run(seen["runs"][0]["id"])
    assert porcelain(repo) == [""] and not (repo / "src" / "new.py").exists() and not seen["root"].exists()
    assert "made by the step" in (Path(run["dir"]) / "change.diff").read_text(encoding="utf-8")
    assert recorded() == [] and RECHECKS == []
    assert f"judge {seen['judge']} says reject" in run["why"] and "Nothing was brought into" in run["why"]
    st = H.project_step()
    assert st["due"] and st["state"] == "failed" and st["run"] == run["id"]
    g = H.project_gate()
    assert f"The one that was started (run {run['id']}" in g and "ended with nothing brought in" in g and "says reject" in g
    assert "Books wait until another is under way" in g and "dig-a project run" in g
    with pytest.raises(lib.DigaError, match="ended with nothing brought in"):
        runner.choose("book", "t7")
    text = "\n".join(out)
    assert "NEXT (coordinator): nothing is changed in" in text and "the books wait again until one is under way" in text
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0 and cli.main(["project", "status"]) == 0
    o = capsys.readouterr().out
    assert "PROJECT GATE:" in o and "ended with nothing brought in" in o and "NEXT (coordinator)" in o and "change.diff" in o
    assert cli.main(["project", "land", run["id"]]) == 1          # nothing a judge kept: nothing to bring in
    assert "left no change a judge kept" in capsys.readouterr().err
    # the agent ends without handing in: the same
    seen2 = {}
    assert runner.run_project(launcher=agents(repo, seen2, hand_in=False), say=quiet) == 3
    run2 = runner.find_run(seen2["runs"][0]["id"])
    assert "without `dig-a project improve` going through" in run2["why"] and "judge" not in seen2
    assert (Path(run2["dir"]) / "change.diff").is_file() and porcelain(repo) == [""]
    assert H.project_step()["run"] == run2["id"] and f"run {run2['id']}" in H.project_gate()
    # the agent fails (no result at all): the same
    assert runner.run_project(launcher=lambda *a: 1, say=quiet) == 4
    assert H.project_step()["state"] == "failed" and "the agent failed" in H.project_gate() and list(settling.copies_dir().iterdir()) == []
    # one that is kept ends it
    seen3 = {}
    assert runner.run_project(launcher=agents(repo, seen3), say=quiet) == 0
    assert H.project_gate() is None and len(recorded()) == 1 and (repo / "src" / "new.py").exists()


def test_a_project_step_that_was_stopped_brings_the_gate_back(repo):
    a_book_step()
    run = runner.new_run("project", None, None)
    run.update(root=str(settling.copies_dir() / run["id"]), status="running", pid=_gone_pid())
    runner.save_run(run)
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_started", "at": lib.now(), "run": run["id"]})
    with runner.unit_lock(None, "project", run["id"]):           # while its runner lives, it holds the lock: under way
        assert H.project_step()["state"] == "running" and H.project_gate() is None
    st = H.project_step()                                        # killed: the lock is free, the run never ended
    assert st["state"] == "failed" and "stopped without ending" in st["why"]
    assert "stopped without ending" in H.project_gate() and "dig-a project run" in H.project_gate()


def test_a_killed_steps_copy_is_cleared_with_its_change_kept(repo):
    run = runner.new_run("project", None, None)
    run.update(root=str(settling.copies_dir() / run["id"]), status="running")
    runner.save_run(run)
    root, _ = settling.copy_of_code(Path(run["root"]), {"run": run["id"]})
    (root / "src" / "half.py").write_text("half done\n", encoding="utf-8")
    settling.clear_copies()                                     # its runner lives (this process): left alone
    assert root.is_dir()
    settling.owner_mark(root).write_text(json.dumps({"run": run["id"], "pid": _gone_pid()}), encoding="utf-8")
    settling.clear_copies()                                     # as the next project step, or a loop, does at its start
    assert not root.exists() and "half done" in (Path(run["dir"]) / "change.diff").read_text(encoding="utf-8")


def test_a_kept_change_that_could_not_be_brought_in_is_landed_by_the_coordinator(repo, monkeypatch, capsys):
    a_book_step()
    monkeypatch.setattr(settling, "tests_pass", lambda **k: (False, "1 failed, 11 passed; failing for the change: tests/test_x.py::test_y [boom]"))
    seen = {}
    assert runner.run_project(launcher=agents(repo, seen), say=quiet) == 3
    run = runner.find_run(seen["runs"][0]["id"])
    assert porcelain(repo) == [""] and recorded() == []                     # taken back: the repository is as it was
    assert run["kept"] and "the tests fail" in run["why"] and "Nothing is changed in" in run["why"]
    assert f"dig-a project land {run['id']}" in H.project_gate()            # due, and nothing brought in: the books wait, and it says how
    assert H.complaints("book")["c001"]["status"] == "open"
    assert f"dig-a project land {run['id']}" in "\n".join(runner.project_next(run))
    monkeypatch.setattr(settling, "tests_pass", lambda **k: (True, "12 passed"))
    capsys.readouterr()
    assert cli.main(["project", "land", run["id"]]) == 0
    out = capsys.readouterr().out
    assert "NEXT (coordinator): the change is in" in out and "git commit" in out
    assert (repo / "src" / "new.py").exists() and recorded()[-1]["run"] == run["id"] and recorded()[-1]["judge"] == seen["judge"]
    assert H.complaints("book")["c001"]["status"] == "fixed" and RECHECKS == [run["id"]]
    assert H.project_gate() is None and runner.find_run(run["id"])["exit"] == 0
    assert cli.main(["project", "land", run["id"]]) == 1 and "recorded already" in capsys.readouterr().err


def test_book_steps_made_while_it_works_count_toward_the_next(repo):
    a_book_step()
    seen = {}

    def meanwhile(run):          # a book took its step while the project step worked: this one was not given its lines
        import datetime
        later = datetime.datetime.fromisoformat(run["started"]) + datetime.timedelta(minutes=40)
        a_book_step(at=later.isoformat(timespec="seconds"), line="t8: said meanwhile")
    assert runner.run_project(launcher=agents(repo, seen, meanwhile=meanwhile), say=quiet) == 0
    rec = recorded()[-1]
    assert rec["feedback"] == ["book t7: the brief is long"] and H.project_cut() == rec["since"] == seen["runs"][0]["started"]
    steps, lines = H.project_since()
    assert steps == 1 and lines == ["book t8: said meanwhile"]
    assert H.project_step()["due"] and H.project_step()["state"] is None and "start it with" in H.project_gate()


def test_a_step_that_changes_nothing_is_recorded_without_a_judge(repo):
    a_book_step()
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        seen["run"] = env["DIGA_RUN"]
        with as_agent(env):
            assert cli.main(HAND_IN) == 1                               # nothing changed, and no word on why
            assert cli.main([*HAND_IN, "--unchanged-because", "what the reports say is each book's own matter"]) == 0
        return _end(folder)
    out = []
    assert runner.run_project(launcher=agent, say=lambda *a: out.extend(map(str, a))) == 0
    rec = recorded()[-1]
    assert rec["run"] == seen["run"] and "judge" not in rec and rec["unchanged_because"] and porcelain(repo) == [""] and RECHECKS == []
    assert "nothing to commit" in "\n".join(out) and H.project_gate() is None


def test_a_dry_run_names_the_copy_and_makes_none(repo, capsys):
    capsys.readouterr()
    assert cli.main(["project", "run", "--dry-run"]) == 0
    out = capsys.readouterr().out
    where = str(settling.copies_dir())
    assert f"it would work on a copy of dig-a's code of its own: {where}/" in out and "books wait only until it is under way" in out
    assert "This directory is a copy of dig-a's code made for this run alone" in out and "nothing of a book" in out
    assert f"--add-dir {lib.home()} " not in out and "start none yourself" in out          # the library is not its to write
    assert list(settling.copies_dir().iterdir()) == [] and H.project_events() == [] and runner.locked(None, "project") is None


def test_a_recheck_leaves_out_the_units_a_run_is_working_on(repo, capsys, monkeypatch):
    for u in ("t7", "t8"):
        assert runner.run_one("book", u, launcher=unit_agent, say=quiet) == 0
    h, st, _ = H.state("book")
    said = []
    with runner.unit_lock("book", "t8", "refresh-of-t8"):
        r = H.recheck("book", h, st, said.append, full=True)
    assert r["held"] == {"t8": "run refresh-of-t8 (t8)"} and r["run"] == 1 and r["units"] == 2 and r["failing"] == 0
    assert any("unit t8 is being worked now by run refresh-of-t8" in s for s in said) and not any("unit t8 passes" in s for s in said)
    with runner.unit_lock("book", "step", "the-step"):          # a step may change any page of the book: none of it is rechecked under it
        assert sorted(H.recheck("book", h, st, quiet, full=True)["held"]) == ["t7", "t8"]
    run = runner.new_run("project", None, None)
    run["root"] = "/somewhere/a-copy"
    runner.save_run(run)
    with runner.unit_lock(None, "project", run["id"]):          # a project step on its copy changes no book: nothing is left out
        assert H.recheck("book", h, st, quiet, full=True)["held"] == {} and runner.works_on("book") == []
    # the books' recheck by itself: it holds nothing, and says what it found on the last step recorded
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": lib.now(), "what": "a step", "judge": "J"})
    assert "the books were not rechecked after it" in H.project_recheck_state()
    capsys.readouterr()
    monkeypatch.delenv("DIGA_BY")          # started in the background by the runner, it is given no one's name (it failed for that)
    with runner.unit_lock("book", "t8", "refresh-of-t8"):          # a refresh of t8 is going on while the books are rechecked
        assert cli.main(["project", "recheck"]) == 0
    ev = H.project_events()[-1]
    assert ev["event"] == "project_recheck" and ev["step_at"] == recorded()[-1]["at"] and "2 accepted units rechecked" in ev["recheck"]["book"]
    assert ev["left_out"] == {"book": {"t8": "run refresh-of-t8 (t8)"}}
    assert "the books were rechecked after it (1 books" in H.project_recheck_state()
    assert runner.book_busy("book") is None and H.project_lock().holder() is None
    # `project status` names each unit the recheck left out, with the run that was on it and the command for afterwards
    left = "left out of the recheck, a run was working on it: book t8 (run refresh-of-t8 (t8)). Once ended: dig-a harness recheck book"
    assert left in capsys.readouterr().out
    assert cli.main(["project", "status"]) == 0 and left in capsys.readouterr().out
    # and as a recorded step starts it: a process of its own, its output in the run's folder
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": lib.now() + "+", "what": "another step"})
    runner.save_run(run)
    assert START_RECHECK(run).wait(120) == 0
    assert "every book rechecked" in (Path(run["dir"]) / "recheck.log").read_text(encoding="utf-8")
    assert H.project_events()[-1]["event"] == "project_recheck" and H.project_events()[-1]["step_at"].endswith("+")


def test_a_loop_starts_no_project_step_after_one_that_was_not_kept(repo):
    """Judge 20261127T012232-judge-55b2's probe: after one loop's step was rejected, a second loop started its own, and so on: an
    Opus step after another with nobody having read why. After a step that ended with nothing brought in, the next one is the
    coordinator's to start; a loop says so, ends its units (the gate refuses them) and goes on without."""
    a_book_step()
    assert runner.run_project(launcher=agents(repo, {}, verdict=REJECT), say=quiet) == 3
    before, said = len(runner.list_runs("_project", 100)), []

    def none(*a):
        raise AssertionError("a loop starts no run here")
    assert settling._units_phase("book", 1, None, lambda *a: said.extend(map(str, a)), none) == 0
    assert len(runner.list_runs("_project", 100)) == before and not any(t.name == "project-step" for t in threading.enumerate())
    assert H.state("book")[1]["t7"]["state"] == "todo" and H.project_step()["state"] == "failed"
    text = "\n".join(said)
    assert "ended with nothing brought in" in text and "a loop starts no project step after one that ended with nothing brought in" in text
    assert "coordinator's to start (dig-a project run" in text
    # the coordinator starts the next one; kept, the loop's units go on
    assert runner.run_project(launcher=agents(repo, {}), say=quiet) == 0
    assert settling._units_phase("book", 1, None, quiet, unit_agent) == 1 and H.state("book")[1]["t7"]["state"] == "done"


def test_a_loops_units_go_on_beside_the_project_step_it_starts(repo):
    a_book_step()
    seen, accepted = {}, threading.Event()

    def meanwhile(run):          # the step ends only after a unit was accepted beside it
        assert accepted.wait(30)

    def both(cmd, prompt, env, folder, timeout):
        if runner.find_run(env["DIGA_RUN"])["kind"] == "unit":
            rc = unit_agent(cmd, prompt, env, folder, timeout)
            accepted.set()
            return rc
        return agents(repo, seen, meanwhile=meanwhile)(cmd, prompt, env, folder, timeout)
    said = []
    try:
        assert settling._units_phase("book", 1, None, lambda *a: said.extend(map(str, a)), both) == 1
    finally:
        accepted.set()
        for t in threading.enumerate():
            if t.name == "project-step":
                t.join(60)
    assert any("a project step is due: starting it; the units go on beside it" in s for s in said)
    assert len(recorded()) == 1 and (repo / "src" / "new.py").exists()
