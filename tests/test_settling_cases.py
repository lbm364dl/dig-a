"""Cases of settling.py that only a comment held, as tests. No real agent is launched; no book of the library is read."""
import json
import subprocess
import sys
import threading
import time

import pytest

from diga import harness as H, lib, runner, settling, viewer
from diga.element import Element
from test_runner import book, ready  # noqa: F401  (book is a fixture)
from test_settlers import _unit_agent
from test_settling import DOUBT, _code_repo, _end, _pages

quiet = lambda *a: None       # noqa: E731


# ---- what is left ---------------------------------------------------------------------------------------------------------------------

def test_a_page_whose_list_cannot_be_made_is_itself_a_leftover(monkeypatch):
    _pages(monkeypatch, {"t1": [5, 6]}, {6: [{**DOUBT, "ref": "bk/p6/t1"}]})

    def attention(slug, p):
        if p == 5:
            raise OSError("unreadable")
        return {"entries": [{**DOUBT, "ref": "bk/p6/t1"}]}
    monkeypatch.setattr(viewer, "attention", attention)
    L = settling.leftovers("bk")
    assert L["total"] == 2
    assert L["classes"]["page not listable (OSError)"] == {"n": 1, "units": {"t1": 1}, "cells": [{"ref": "bk/p5", "page": 5}]}


def test_a_figure_only_the_ocr_reads_otherwise_waits_while_no_agent_has_looked(monkeypatch):
    _pages(monkeypatch, {"t1": [5]}, {})
    seen = {"kind": "figure", "status": "differs", "ref": "bk/p5/t1", "row": "r002", "col": "a", "value": "120", "ocr": "126"}
    monkeypatch.setattr(viewer, "attention", lambda slug, p: {"entries": [], "for_information": [
        {**seen, "for_agent": True}, {**seen, "row": "r003"}]})
    L = settling.leftovers("bk")
    assert L["total"] == 1
    [(name, c)] = L["classes"].items()
    assert name == "the OCR reads another figure (differs), waiting for an agent's first look (dig-a first-look)"
    assert [x["row"] for x in c["cells"]] == ["r002"]


# ---- what a run wrote in the record ---------------------------------------------------------------------------------------------------

def test_dig_as_own_arithmetic_under_a_runs_token_is_not_the_runs(tmp_path, monkeypatch):
    run = {"id": "20260101T000000-triage-ab12", "kind": "triage", "by": "triage (opus, run 20260101T000000-triage-ab12)",
           "started": "2026-01-01T00:00:00", "ended": "2026-01-01T01:00:00"}
    log = tmp_path / "pages" / "005" / "t1" / "events.jsonl"
    log.parent.mkdir(parents=True)
    at = "2026-01-01T00:30:00"
    log.write_text("".join(json.dumps(e) + "\n" for e in (
        {"event": "resolve", "by": runner.arithmetic_by(run), "at": at, "outcome": "closes now"},
        {"event": "resolve", "by": run["by"], "at": at, "outcome": "as printed"},
        {"event": "resolve", "by": "dig-a check", "at": at, "outcome": "closes now"})), encoding="utf-8")
    monkeypatch.setattr(settling.lib, "source_dir", lambda slug: tmp_path)
    rec = settling.recorded_by("bk", run)
    assert rec["events"] == {"resolve": 2} and rec["closed"] == {"as printed": 1, "closes now": 1}


# ---- a step that cannot be done stops nothing else ------------------------------------------------------------------------------------

def test_with_no_harness_state_no_table_is_tried_and_no_page_is_closed(monkeypatch):
    def broken(run):
        raise lib.DigaError("no harness")
    monkeypatch.setattr(runner, "settle_pages", broken)
    L = {"classes": {"doubt: smudge": {"n": 1, "units": {"t1": 1}, "cells": [{"ref": "bk/p5/t1", "page": 5}]}}}
    assert settling.leftover_tables("bk", {"id": "T"}, L) == []
    assert settling._closed_pages({"id": "T"}, L) == {}


def test_a_table_that_cannot_be_read_is_left_to_the_triage(book, monkeypatch):
    monkeypatch.setattr(runner, "settle_pages", lambda run: ({1}, {}))
    log = lib.source_dir("book") / "pages" / "0001" / "tb" / "events.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("{not json\n", encoding="utf-8")
    L = {"classes": {"doubt: smudge": {"n": 2, "units": {"t7": 2}, "cells": [{"ref": "book/p1/t7", "page": 1}, {"ref": "book/p1/tb", "page": 1}]}}}
    assert settling.leftover_tables("book", {"id": "T"}, L) == ["book/p1/t7"]


def test_a_book_whose_rules_cannot_be_read_still_gets_its_brief(monkeypatch):
    def broken(slug):
        raise OSError("unreadable")
    monkeypatch.setattr(H, "book_rules", broken)
    L = {"total": 0, "pages": 0, "classes": {}, "complaints": []}
    assert settling._rules_of("bk") == []
    assert "You are the triage of what is left on the book `bk`" in settling.triage_brief("bk", L, "left.json", [])


def test_one_refresh_that_fails_leaves_the_others_running(tmp_path, monkeypatch):
    def run_one(slug, uid, **k):
        if uid == "t7":
            raise RuntimeError("boom")
        return 0
    monkeypatch.setattr(runner, "run_one", run_one)
    said = []
    codes = settling._refresh("bk", {"t7": "a", "t8": "b"}, tmp_path, lambda *a: said.extend(map(str, a)))
    assert codes == {"t7": 4, "t8": 0}
    assert "refresh of t7 failed: RuntimeError: boom" in said


LEFT = {"slug": "book", "pages": 1, "total": 1, "complaints": [], "counted": settling.COUNTED, "classes": {"doubt: Smudge": {
    "n": 1, "units": {"t7": 1}, "cells": [{"ref": "book/p1/t7", "row": "r001", "col": "maize", "value": "1?0", "page": 1}]}}}


def test_a_review_whose_count_fails_still_sends_its_findings_back(book, monkeypatch):
    ready()
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: LEFT)

    def broken(*a, **k):
        raise RuntimeError("count")
    monkeypatch.setattr(settling, "did", broken)
    notes = {}
    monkeypatch.setattr(settling, "_refresh", lambda slug, tasks, *a, **k: notes.update(tasks) or {u: 3 for u in tasks})

    def agent(cmd, prompt, env, folder, timeout):
        f = {"cell": "p1/t7", "verdict": "unit", "evidence": "r001 holds two printed lines", "how": "read the table again"}
        return _end(folder, {"findings": [f], "summary": "s", "not_verified": "-"})
    said = []
    assert settling.review_after("book", ["t7"], lambda *a: said.extend(map(str, a)), agent) == {"t7": 1}     # one finding, counted once
    assert "r001 holds two printed lines -> read the table again" in notes["t7"]
    assert "what the review of t7 settled could not be counted: RuntimeError: count" in said


def _loop(monkeypatch, triage):
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: LEFT)
    monkeypatch.setattr(settling, "behind_now", lambda slug: {})
    seen = []

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        assert run["kind"] == "triage"
        seen.append(prompt)
        return _end(folder, {"actions": triage(len(seen)), "summary": "s", "not_verified": "-"})
    return agent, seen


def test_a_round_goes_on_to_its_triage_when_the_arithmetic_fails(book, monkeypatch):
    ready()

    def broken(*a, **k):
        raise RuntimeError("no arithmetic")
    monkeypatch.setattr(settling, "arithmetic", broken)
    agent, seen = _loop(monkeypatch, lambda n: [])
    out = []
    assert settling.run("book", rounds=1, launcher=agent, say=lambda *a: out.extend(map(str, a))) == 0
    assert len(seen) == 1 and "Arithmetic is done" not in seen[0]
    assert "  dig-a's own arithmetic was not done: RuntimeError: no arithmetic" in out


def test_one_change_to_dig_a_that_fails_leaves_the_others_of_its_round(book, monkeypatch):
    ready()
    act = lambda name: {"who": "dig-a", "class": name, "count": 1, "what": name, "task": f"make {name}", "units": [], "sooner": "", "checked": "-"}
    agent, _ = _loop(monkeypatch, lambda n: [act("first"), act("second")] if n == 1 else [])

    def tool_action(a, folder, n, say, launcher=None):
        if a["class"] == "first":
            raise RuntimeError("boom")
        return {"kept": False, "out": "the run changed nothing in dig-a"}
    monkeypatch.setattr(settling, "_tool_action", tool_action)
    assert settling.run("book", rounds=2, launcher=agent, say=quiet) == 0
    hist = {h["class"]: h["outcome"] for h in settling.history("book")}
    assert hist["first"].startswith("the run failed: RuntimeError: boom") and hist["second"].startswith("the run changed nothing in dig-a")


# ---- changes to dig-a ------------------------------------------------------------------------------------------------------------------

def test_two_loops_bring_their_changes_in_one_after_the_other(tmp_path, monkeypatch):
    repo = _code_repo(tmp_path, monkeypatch)
    runner.runs_root().mkdir(parents=True, exist_ok=True)
    spans = []

    def tests_pass(keep=None, start=None):
        t0 = time.time()
        time.sleep(0.6)
        spans.append((t0, time.time()))
        return True, "1 passed"
    monkeypatch.setattr(settling, "tests_pass", tests_pass)

    def kept(name):
        d = tmp_path / f"{name}.diff"
        d.write_text(f"diff --git a/src/{name}.py b/src/{name}.py\nnew file mode 100644\n--- /dev/null\n+++ b/src/{name}.py\n@@ -0,0 +1 @@\n+{name}\n",
                     encoding="utf-8")
        return {"kept": True, "out": "kept", "diff": d}
    rs = [kept("one"), kept("two")]
    ths = [threading.Thread(target=settling.land, args=([r], tmp_path, quiet)) for r in rs]
    for t in ths:
        t.start()
    for t in ths:
        t.join(30)
    (a0, a1), (b0, b1) = sorted(spans)
    assert a1 <= b0
    assert all(r["kept"] for r in rs) and (repo / "src" / "one.py").is_file() and (repo / "src" / "two.py").is_file()


def test_a_copy_that_no_longer_holds_its_change_says_what_the_suite_said(tmp_path, monkeypatch):
    _code_repo(tmp_path, monkeypatch)
    root, _ = settling.copy_of_code(settling.copies_dir() / "L-round-1-1")
    failing = "F\nFAILED tests/test_x.py::test_y - AssertionError: no\n1 failed in 0.1s\n"
    monkeypatch.setattr(settling, "_suite", lambda where, only=None, limit=None: __import__("subprocess").CompletedProcess([], 1, failing, ""))
    gone = "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-not what the copy holds\n+two\n"
    ok, said = settling.tests_in(root, change=gone)
    assert not ok and said.startswith("1 failed in 0.1s; failed: tests/test_x.py::test_y")
    settling.drop_copy(root)


# ---- a loop and the project step -----------------------------------------------------------------------------------------------------

def test_a_loop_that_started_a_project_step_starts_no_second_one(monkeypatch):
    calls = {"gate": 0, "started": 0}

    def gate(s=None):
        calls["gate"] += 1
        return "a project step is due" if calls["gate"] <= 3 else None

    def run_project(say=None, launcher=None):
        calls["started"] += 1
    monkeypatch.setattr(H, "state", lambda slug: ({}, {}, 0))
    monkeypatch.setattr(H, "events", lambda slug: [])
    monkeypatch.setattr(H, "project_step", lambda: {"state": "kept", "due": True})
    monkeypatch.setattr(H, "project_gate", gate)
    monkeypatch.setattr(H, "gate", lambda slug: None)
    monkeypatch.setattr(runner, "run_project", run_project)

    def choose(slug, unit):
        raise lib.DigaError("no unit can start")
    monkeypatch.setattr(runner, "choose", choose)
    said = []
    assert settling._units_phase("bk", 1, None, lambda *a: said.extend(map(str, a))) == 0
    time.sleep(0.2)
    assert calls["started"] == 1
    assert any(s.startswith("a loop starts no project step after one that ended with nothing brought in") for s in said)


# ---- the wait after the arithmetic, a line told by its height, a message said whole ---------------------------------------------------

def test_dig_as_events_in_the_arithmetics_last_second_are_not_the_triages(book, monkeypatch):
    ready()
    log = Element(lib.Ref.parse("book/p1/t7")).log

    def arithmetic(slug, run, L, folder, say=print):
        while time.time() % 1 > 0.2:
            time.sleep(0.02)
        at = lib.now()
        with log.open("a", encoding="utf-8") as f:
            for by in (runner.arithmetic_by(run), "dig-a check"):
                f.write(json.dumps({"event": "resolve", "by": by, "at": at, "row": "r001", "col": "maize", "outcome": "closes now"}) + "\n")
        return {"tables": 1, "corrected": 0, "settled": 0, "restored": 0, "touched": [], "failed": [], "would_correct": 0, "left": [],
                "by": runner.arithmetic_by(run), "seconds": 0, "started": at, "ended": at}
    monkeypatch.setattr(settling, "arithmetic", arithmetic)
    agent, _ = _loop(monkeypatch, lambda n: [])
    assert settling.run("book", rounds=1, launcher=agent, say=quiet) == 0
    loop = json.loads(next((runner.runs_root() / "book").glob("*-settle/loop.json")).read_text(encoding="utf-8"))
    assert loop["rounds"][0]["triage_did"]["recorded"]["events"] == {}


def test_a_printed_line_with_no_element_and_no_key_is_told_by_its_height():
    line = lambda y: {"what": "a line no element holds", "page": 5, "y": y, "text": "Total"}       # noqa: E731
    before = {"total": 1, "classes": {"line": {"n": 1, "cells": [line(100)]}}}
    same = settling.settled_between(before, {"total": 1, "classes": {"line": {"n": 1, "cells": [line(100)]}}})
    other = settling.settled_between(before, {"total": 1, "classes": {"line": {"n": 1, "cells": [line(300)]}}})
    assert (same["settled"], same["classes"]["line"]["left"], same["new"]) == (0, 1, {})
    assert (other["settled"], other["classes"]["line"]["left"], other["new"]) == (1, 0, {"line": 1})


CRASH = "import os\n\n\ndef test_a_worker_that_dies():\n    os._exit(3)\n\n\ndef test_ok():\n    pass\n"


def test_a_failing_tests_message_reaches_what_the_suite_says_uncut(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setattr(settling, "_in_parallel", lambda: ["-n", "2"])
    root = tmp_path / "copy"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_crash.py").write_text(CRASH, encoding="utf-8")
    said = settling.suite_says(settling._suite(root, limit=120))
    assert "failed: tests/test_crash.py::test_a_worker_that_dies [worker 'gw" in said, said
    assert "crashed while running 'tests/test_crash.py::test_a_worker_that_dies']" in said, said


# ---- reasons for a branch or a constant that only a comment gave ---------------------------------------------------------------------

def test_what_is_left_and_who_is_behind_are_counted_by_the_code_on_disk_now(tmp_path, monkeypatch):
    later = tmp_path / "later" / "diga"
    later.mkdir(parents=True)
    (later / "__init__.py").write_text("", encoding="utf-8")
    (later / "settling.py").write_text("def leftovers(slug, only=None):\n    return {'slug': slug, 'only': only, 'by': 'the code on disk'}\n", encoding="utf-8")
    (later / "refresh.py").write_text("def book(slug):\n    return [{'unit': 't7', 'counts': {'names': 1}, 'items': [1]}, {'unit': 't8', 'counts': {}, 'items': []}]\n",
                                      encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(later.parent))
    assert settling.leftovers_now("bk", ["t7"]) == {"slug": "bk", "only": ["t7"], "by": "the code on disk"}
    assert settling.behind_now("bk") == {"t7": {"names": 1}}


def test_a_decision_with_no_checked_claim_is_said_so(tmp_path, monkeypatch):
    run = {"id": "20260101T000000-triage-ab12", "kind": "triage", "by": "triage (opus, run 20260101T000000-triage-ab12)",
           "started": "2026-01-01T00:00:00", "ended": "2026-01-01T01:00:00"}
    log = tmp_path / "pages" / "005" / "t1" / "events.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("".join(json.dumps({"event": "decide", "by": run["by"], "at": "2026-01-01T00:30:00", **x}) + "\n"
                           for x in ({"settles": [{"kind": "sum"}]}, {})), encoding="utf-8")
    monkeypatch.setattr(settling.lib, "source_dir", lambda slug: tmp_path)
    assert settling.recorded_by("bk", run)["claims"] == {"sum": 1, "no checked claim (still open)": 1}


def test_a_copy_of_the_code_leaves_the_library_out_and_shares_the_venv(tmp_path, monkeypatch):
    repo = _code_repo(tmp_path, monkeypatch)
    (repo / "library").mkdir()
    (repo / "library" / "book.txt").write_text("a book\n", encoding="utf-8")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)       # noqa: E731
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "library")
    (repo / ".venv").mkdir()
    root, _ = settling.copy_of_code(settling.copies_dir() / "L-round-1-1")
    try:
        assert (root / "src" / "a.py").is_file() and not (root / "library").exists()
        assert (root / ".venv").is_symlink() and (root / ".venv").resolve() == (repo / ".venv").resolve()
    finally:
        settling.drop_copy(root)


CHAINED = '''def test_two_errors():
    try:
        int("x")
    except ValueError:
        raise RuntimeError("the one that ended it")
'''


def test_a_failing_test_is_said_by_the_error_that_ended_it(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_two.py").write_text(CHAINED, encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "tests"], cwd=tmp_path, capture_output=True, text=True)
    assert "During handling of the above exception" in r.stdout
    [f] = settling.failed_tests(r.stdout)
    assert f["test"] == "tests/test_two.py::test_two_errors" and f["end"].startswith("RuntimeError: the one that ended it | "), f


ESCAPES = '''import subprocess, sys
from pathlib import Path


def test_leaves_a_process_behind():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"], start_new_session=True)
    (Path(__file__).parent / "behind.pid").write_text(str(p.pid))
'''


def test_a_process_a_test_leaves_behind_does_not_hold_the_suites_output(tmp_path, monkeypatch):
    import os
    import signal
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    root = tmp_path / "copy"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_escape.py").write_text(ESCAPES, encoding="utf-8")
    t0 = time.time()
    try:
        r = settling._suite(root, ["tests/test_escape.py::test_leaves_a_process_behind"], limit=60)
        assert r.returncode == 0 and "1 passed" in r.stdout and time.time() - t0 < 15
    finally:
        try:
            os.kill(int((root / "tests" / "behind.pid").read_text()), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def _accept_t7(monkeypatch):
    monkeypatch.setenv("DIGA_NO_REVIEW", "1")
    assert runner.run_one("book", "t7", launcher=lambda cmd, prompt, env, folder, timeout: _unit_agent(env, folder, doubt=False), say=quiet) == 0


@pytest.mark.parametrize("task_exit", [3, 0])
def test_a_book_task_goes_to_its_unit_with_the_commands_it_names_set_apart(book, monkeypatch, task_exit):
    ready()
    _accept_t7(monkeypatch)
    act = {"who": "book", "class": "doubt: Sum off", "count": 1, "what": "r001 closes by its sum", "task": "run `dig-a fix` on r001, then --settled-by sum",
           "units": ["t7"], "sooner": "Try the block sum first: one unknown in a sum has one answer.", "checked": "-"}
    n = settling.names_commands(act["task"])
    agent, _ = _loop(monkeypatch, lambda k: [act])
    tasks, steps = {}, []
    monkeypatch.setattr(settling, "_refresh", lambda slug, t, *a, **k: tasks.update(t) or {u: task_exit for u in t})
    monkeypatch.setattr(runner, "run_one", lambda *a, **k: steps.append(k) or 0)
    assert settling.run("book", rounds=1, launcher=agent, say=quiet) == 3
    assert n and f"(The triage's words name commands, options or scripts in {n} places." in tasks["t7"]
    [h] = settling.history("book")
    assert h["names_commands"] == n
    md = next((runner.runs_root() / "book").glob("*-settle/settled.md")).read_text(encoding="utf-8")
    assert f"the tasks written for units name commands, options or scripts in {n} places" in md
    assert [k.get("step") for k in steps] == ([] if task_exit else [True])          # the rules go to a book step only once a task was accepted


def test_a_triage_that_gives_no_answer_is_still_counted(book, monkeypatch):
    ready()
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: LEFT)
    monkeypatch.setattr(settling, "behind_now", lambda slug: {})
    assert settling.run("book", rounds=1, launcher=lambda cmd, prompt, env, folder, timeout: _end(folder), say=quiet) == 3
    loop = json.loads(next((runner.runs_root() / "book").glob("*-settle/loop.json")).read_text(encoding="utf-8"))
    assert "gave no answer" in loop["why"] and loop["rounds"][0]["triage_did"]["before"] == 1


def test_arithmetic_that_settled_nothing_and_left_tables_is_in_the_loops_report(book, monkeypatch):
    ready()
    monkeypatch.setattr(settling, "arithmetic", lambda slug, run, L, folder, say=print: {
        "tables": 1, "corrected": 0, "settled": 0, "restored": 0, "touched": [], "failed": [], "would_correct": 2, "left": ["book/p1/t7"],
        "by": runner.arithmetic_by(run), "seconds": 0, "started": lib.now(), "ended": lib.now()})
    agent, _ = _loop(monkeypatch, lambda n: [])
    assert settling.run("book", rounds=1, launcher=agent, say=quiet) == 0
    md = next((runner.runs_root() / "book").glob("*-settle/settled.md")).read_text(encoding="utf-8")
    assert "dig-a's own arithmetic before the triage settled nothing" in md and "nothing applied on 1 tables" in md


def test_a_round_runs_only_the_actions_its_triage_ranks_first(book, monkeypatch):
    ready()
    act = lambda name: {"who": "dig-a", "class": name, "count": 1, "what": name, "task": f"make {name}", "units": [], "sooner": "", "checked": "-"}   # noqa: E731
    names = [f"change-{i}" for i in range(settling.PER_ROUND + 2)]
    agent, _ = _loop(monkeypatch, lambda n: [act(x) for x in names] if n == 1 else [])
    ran = []
    monkeypatch.setattr(settling, "_tool_action", lambda a, folder, n, say, launcher=None: ran.append(a["class"]) or {"kept": False, "out": "x"})
    assert settling.run("book", rounds=2, launcher=agent, say=quiet) == 0
    assert sorted(ran) == names[:settling.PER_ROUND]


def test_refreshes_run_no_more_at_a_time_than_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_PARALLEL", "2")
    now, most, lock = [0], [0], threading.Lock()

    def run_one(slug, uid, **k):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(2)
        with lock:
            now[0] -= 1
        return 0
    monkeypatch.setattr(runner, "run_one", run_one)
    assert settling._refresh("bk", {f"t{i}": "x" for i in range(5)}, tmp_path, quiet) == {f"t{i}": 0 for i in range(5)}
    assert most[0] == 2


def test_a_unit_that_names_its_page_twice_owns_it_once(monkeypatch):
    _pages(monkeypatch, {"t1": [5, 5]}, {5: [DOUBT]})
    L = settling.leftovers("bk")
    assert L["total"] == 1 and L["classes"]["doubt: smudge"]["units"] == {"t1": 1} and "shared" not in L["classes"]["doubt: smudge"]


def test_an_entry_still_under_its_class_is_matched_before_one_that_moved_to_it():
    place = {"ref": "bk/p5/t1", "row": "r001", "col": "a", "page": 5}
    before = {"total": 2, "classes": {"doubt: smudge": {"n": 1, "cells": [dict(place)]}, "doubt: sum off": {"n": 1, "cells": [dict(place)]}}}
    after = {"total": 1, "classes": {"doubt: sum off": {"n": 1, "cells": [dict(place)]}}}
    d = settling.settled_between(before, after)
    assert d["classes"]["doubt: sum off"] == {"before": 1, "settled": 0, "moved": {}, "left": 1}
    assert d["classes"]["doubt: smudge"] == {"before": 1, "settled": 1, "moved": {}, "left": 0}


XPASS = '''import pytest


@pytest.mark.xfail(strict=True, reason="a fault said to be there")
def test_fixed_meanwhile():
    pass
'''


def test_the_worker_line_of_a_parallel_run_is_no_part_of_a_tests_end(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(XPASS, encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "-n", "2", "tests"], cwd=tmp_path, capture_output=True, text=True)
    assert "[gw" in r.stdout
    assert settling.failed_tests(r.stdout) == [{"test": "tests/test_x.py::test_fixed_meanwhile", "end": "[XPASS(strict)] a fault said to be there"}]


def test_a_change_whose_suite_was_just_run_is_judged_on_what_it_said_and_cut_to_a_readable_size(tmp_path, monkeypatch):
    _code_repo(tmp_path, monkeypatch)

    def again(*a, **k):
        raise AssertionError("the suite was run again")
    monkeypatch.setattr(settling, "tests_in", again)
    prompts = []

    def judge(cmd, prompt, env, folder, timeout):
        prompts.append(prompt)
        return _end(folder, {"verdict": "keep-in-dig-a", "summary": "v", "what_instead": "", "scope_seen": "", "counter_examples": "",
                             "evidence": "", "not_verified": ""})
    big = "+" + "x" * 200_000 + "\n"
    r = settling.judged(tmp_path, big, tmp_path / "change.diff", "why", quiet, judge, tested="7 passed in 1.0s")
    assert r["kept"] and "7 passed in 1.0s" in prompts[0]
    assert "its first 150,000 follow" in prompts[0] and "+" + "x" * 149_999 in prompts[0] and "x" * 150_000 not in prompts[0]


def test_the_suite_runs_on_the_repositorys_own_interpreter(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "REPO", tmp_path)
    assert settling._python() == sys.executable
    venv = tmp_path / ".venv" / "bin" / "python"
    venv.parent.mkdir(parents=True)
    venv.write_text("", encoding="utf-8")
    assert settling._python() == str(venv)
