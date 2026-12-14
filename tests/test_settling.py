"""R89: after the units, rounds of triage and runs until nothing is left that an agent could settle. No real agent is launched."""
import json
import subprocess

from diga import cli, harness as H, runner, settling
from test_runner import as_agent, book, ready, result_line  # noqa: F401  (book is a fixture)


def _line(structured):
    d = json.loads(result_line())
    d["structured_output"] = structured
    return json.dumps(d)


def _end(folder, structured=None):
    (folder / "transcript.jsonl").write_text(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}) + "\n"
                                             + (_line(structured) if structured else result_line()) + "\n", encoding="utf-8")
    return 0


def test_rounds_run_what_agents_can_settle_and_stop_when_only_a_person_is_left(book, monkeypatch):
    ready()
    seen = {"triage": 0, "notes": [], "prompts": []}
    person = {"who": "person", "class": "doubt: Look-alike", "count": 2, "what": "the scan shows a blot; look at the page", "task": "", "units": [], "sooner": "", "checked": "p1"}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "unit":
            with as_agent(env):
                (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
                assert cli.main(["harness", "done", "book", run["unit"], "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        if run["kind"] == "step":
            seen.setdefault("steps", []).append(prompt)
            with as_agent(env):
                cli.main(["harness", "improve", "book", "--what", "x", "--result", "y", "--harness-unchanged-because", "nothing said"])
            return _end(folder)
        if run["kind"] == "triage":
            seen["triage"] += 1
            seen["prompts"].append(prompt)
            with as_agent(env):
                assert cli.main(["note", "book/p1/t7/r001", "--text", "a triage records settlements, nothing else"]) == 1
            first = {"who": "book", "class": "doubt: Sum off", "count": 3, "what": "the sum closes one way", "task": "settle r001 by its sum",
                     "units": ["t7", "nope"], "sooner": "Try the block sum before a doubt: one unknown in a sum has one answer.", "checked": "p1/t7/r001"}
            return _end(folder, {"actions": [first, person] if seen["triage"] == 1 else [person], "summary": "s", "not_verified": "-"})
        if run["kind"] == "refresh":
            seen["notes"].append(prompt)
            seen.setdefault("models", []).append((run["model"], run.get("job")))
            with as_agent(env):
                assert cli.main(["harness", "refresh", "book", run["unit"]]) == 0
                (folder / "report.md").write_text("settled what the note asked\nharness: nothing", encoding="utf-8")
                assert cli.main(["harness", "done", "book", run["unit"], "--refresh", "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        raise AssertionError(run["kind"])
    out = []
    rc = settling.run("book", units=2, rounds=3, launcher=agent, say=lambda *a: out.extend(map(str, a)))
    assert rc == 0, out
    assert {u for u, x in H.state("book")[1].items() if x["state"] == "done"} >= {"t7", "t8"}
    caught = [n for n in seen["notes"] if "Bring the unit up to date with dig-a as it is now" in n]
    asked = [n for n in seen["notes"] if "settle r001 by its sum" in n]
    assert seen["triage"] == 2 and len(caught) == 2 and len(asked) == 1 and seen["notes"].index(asked[0]) == 2      # up to date first, then the triage's work
    # R132: a catch-up is an ordinary refresh; the loop's own task to a unit is the `task` job (harness-run.toml: a refresh's
    # settings unless a library gives the key its own; R24 stands)
    assert seen["models"] == [("sonnet", None), ("sonnet", None), ("sonnet", "task")]
    assert "tasks to units: 1 on sonnet, 1 accepted" in "\n".join(out)          # what the loop's tasks cost and how many were accepted
    assert any("Try the block sum before a doubt" in p for p in seen["steps"])          # the rule goes to a book step
    hist = settling.history("book")
    assert len(hist) == 1 and hist[0]["who"] == "book" and "t7 accepted" in hist[0]["outcome"]
    assert "the sum closes one way" in seen["prompts"][1]            # the second triage is told what was tried
    text = "\n".join(out)
    assert "Ended: settled" in text and "For a person" in text and "2 × doubt: Look-alike" in text


def test_a_change_to_diga_is_taken_back_exactly(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("one\n", encoding="utf-8")
    (repo / "other.txt").write_text("mine\n", encoding="utf-8")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    monkeypatch.setattr(runner, "REPO", repo)
    (repo / "src" / "a.py").write_text("one\nmine, not committed\n", encoding="utf-8")          # the coordinator's own uncommitted work stays
    before = settling.code_tree()
    (repo / "src" / "a.py").write_text("one\nmine, not committed\nthe run's line\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("new\n", encoding="utf-8")
    (repo / "other.txt").write_text("outside the code\n", encoding="utf-8")
    after = settling.code_tree()
    assert "the run's line" in settling.code_diff(before, after) and "other.txt" not in settling.code_diff(before, after)
    settling.take_back(before, after)
    assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "one\nmine, not committed\n" and not (repo / "src" / "b.py").exists()
    assert (repo / "other.txt").read_text(encoding="utf-8") == "outside the code\n"
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout.count("\n") == 2   # the index was not touched


def test_changes_to_diga_run_each_in_a_copy_and_only_kept_ones_land(book, tmp_path, monkeypatch):
    ready()
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("one\n", encoding="utf-8")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    (repo / "src" / "a.py").write_text("one\nthe coordinator's uncommitted line\n", encoding="utf-8")
    monkeypatch.setattr(runner, "REPO", repo)
    monkeypatch.setenv("DIGA_COPIES", str(tmp_path / "copies"))
    monkeypatch.setattr(settling, "tests_in", lambda root, **k: (True, "ok"))
    monkeypatch.setattr(settling, "tests_pass", lambda **k: (True, "ok"))
    seen = {"triage": 0, "roots": []}
    act = lambda name: {"who": "dig-a", "class": name, "count": 1, "what": name, "task": f"make {name}", "units": [], "sooner": "", "checked": "-"}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "triage":
            seen["triage"] += 1
            return _end(folder, {"actions": [act("good"), act("bad"), act("also-good")] if seen["triage"] == 1 else [], "summary": "s", "not_verified": "-"})
        if run["kind"] == "tool":
            from pathlib import Path
            root = Path(env["DIGA_ROOT"])
            seen["roots"].append(root)
            assert root != repo and (root / "src" / "a.py").read_text(encoding="utf-8").endswith("uncommitted line\n") and env["PYTHONPATH"] == f"{root}/src"
            with as_agent(env):
                assert cli.main(["note", "book/p1/t7/r001", "--text", "a run on a copy changes no book"]) == 1
            name = prompt.split("make ")[1].split()[0]
            (root / "src" / f"{name}.py").write_text(name + "\n", encoding="utf-8")
            return _end(folder)
        if run["kind"] == "judge":
            bad = "bad.py" in prompt
            return _end(folder, {"verdict": "reject" if bad else "keep-in-dig-a", "summary": "v", "what_instead": "", "scope_seen": "", "counter_examples": "",
                                 "evidence": "", "not_verified": ""})
        raise AssertionError(run["kind"])
    out = []
    rc = settling.run("book", rounds=2, launcher=agent, say=lambda *a: out.extend(map(str, a)))
    assert rc == 0, out
    assert (repo / "src" / "good.py").exists() and (repo / "src" / "also-good.py").exists() and not (repo / "src" / "bad.py").exists()
    assert (repo / "src" / "a.py").read_text(encoding="utf-8") == "one\nthe coordinator's uncommitted line\n"
    assert len(set(seen["roots"])) == 3 and not any(r.exists() for r in seen["roots"])          # three copies, all removed
    hist = {h["class"]: h["outcome"] for h in settling.history("book")}
    assert hist["good"].startswith("kept") and hist["bad"].startswith("not kept: judge") and "reject" in hist["bad"]


def test_an_accepted_unit_is_reviewed_and_findings_go_back_to_it(book, monkeypatch):
    ready()
    seen = {"reviews": [], "refresh": []}
    left = {"slug": "book", "pages": 1, "total": 1, "complaints": [], "classes": {"doubt: Smudge, with a value to use": {
        "n": 1, "units": {"t7": 1}, "cells": [{"ref": "book/p1/t7", "row": "r001", "col": "maize", "value": "1?0", "use": "120"}]}}}
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: left)

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "unit":
            with as_agent(env):
                (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
                assert cli.main(["harness", "done", "book", run["unit"], "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        if run["kind"] == "review":
            seen["reviews"].append(prompt)
            with as_agent(env):
                assert cli.main(["note", "book/p1/t7/r001", "--text", "a review records settlements, nothing else"]) == 1
            f = {"cell": "p1/t7", "verdict": "unit", "evidence": "the lines of r001..r002 stand one line low against their labels", "how": "read the table again"}
            s = {"cell": "p1/t7/r001/maize", "verdict": "settled", "evidence": "120 + 200 = 320, the printed total", "how": "decided with the sum"}
            p = {"cell": "p1/t7/r002/maize", "verdict": "person", "evidence": "a blot", "how": "a better copy"}
            return _end(folder, {"findings": [f, s, p] if len(seen["reviews"]) == 1 else [p], "summary": "s", "not_verified": "-"})
        if run["kind"] == "refresh":
            seen["refresh"].append(prompt)
            assert (run["model"], run.get("job")) == ("sonnet", "task")          # what a review sends back is a task
            with as_agent(env):
                assert cli.main(["harness", "refresh", "book", run["unit"]]) == 0
                (folder / "report.md").write_text("settled it\nharness: nothing", encoding="utf-8")
                assert cli.main(["harness", "done", "book", run["unit"], "--refresh", "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        raise AssertionError(run["kind"])
    cfg2 = runner.config()
    cfg2["review"] = {**(cfg2.get("review") or {}), "passes": 2}
    assert runner.run_one("book", "t7", launcher=agent, say=lambda *a: None, cfg=cfg2) == 0
    assert len(seen["reviews"]) == 2 and len(seen["refresh"]) == 1
    # only work a review does not do goes back: what it settled itself and what is a person's do not
    assert "stand one line low" in seen["refresh"][0] and "120 + 200 = 320" not in seen["refresh"][0] and "a blot" not in seen["refresh"][0]
    assert "An earlier review of this unit sent these back" in seen["reviews"][1]


def _code_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("one\n", encoding="utf-8")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    monkeypatch.setattr(runner, "REPO", repo)
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_COPIES", str(tmp_path / "copies"))
    return repo


def _gone_pid():
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def test_a_loop_starting_clears_only_the_copies_of_loops_that_stopped(tmp_path, monkeypatch):
    """fao-crops-1952's loop started and removed the copies censo-ejidal-mx-1935's running loop had its tool runs working in."""
    repo = _code_repo(tmp_path, monkeypatch)
    d = settling.copies_dir()
    with runner.unit_lock("censo", "settle", "L1"):
        live, _ = settling.copy_of_code(d / "L1-round-1-1", {"slug": "censo", "loop": "L1"})
        stopped, _ = settling.copy_of_code(d / "L0-round-1-1", {"slug": "old", "loop": "L0"})          # its loop's lock is free
        dead, _ = settling.copy_of_code(d / "L1-round-1-2", {"slug": "censo", "loop": "L1"})
        settling.owner_mark(dead).write_text(json.dumps({"slug": "censo", "loop": "L1", "pid": _gone_pid()}), encoding="utf-8")   # its process is gone
        unmarked, _ = settling.copy_of_code(d / "older-round-1-1")                                         # made before copies had a mark
        before = sorted(p.name for p in d.iterdir())
        with runner.unit_lock("fao", "settle", "L2"):
            settling.clear_copies(own="fao")
        after = sorted(p.name for p in d.iterdir())
        assert live.is_dir() and (live / "src" / "a.py").exists() and settling.owner_mark(live).exists()
        assert unmarked.is_dir()                       # no mark, and a loop is running: left
        assert not stopped.exists() and not settling.owner_mark(stopped).exists() and not dead.exists()
        assert len(before) == 7 and after == ["L1-round-1-1", "L1-round-1-1.owner.json", "older-round-1-1"]
        listed = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout
        assert str(live) in listed and str(stopped) not in listed
    with runner.unit_lock("fao", "settle", "L3"):           # censo's loop has stopped: its copies go at the next start
        settling.clear_copies(own="fao")
    assert list(d.iterdir()) == []


def test_tests_on_a_removed_copy_say_so(tmp_path, monkeypatch):
    _code_repo(tmp_path, monkeypatch)
    assert settling.tests_in(tmp_path / "nowhere") == (False, settling.GONE)
    root, _ = settling.copy_of_code(settling.copies_dir() / "L-round-1-1", {"slug": "b", "loop": "L"})
    import shutil

    def removed_meanwhile(cmd, cwd, env, limit):          # the suite's process (settling._bounded)
        shutil.rmtree(cwd)
        return subprocess.CompletedProcess(cmd, 3, "INTERNALERROR> FileNotFoundError: [Errno 2]\n", "")
    monkeypatch.setattr(settling, "_bounded", removed_meanwhile)
    assert settling.tests_in(root) == (False, settling.GONE)


def test_a_change_whose_copy_went_while_its_run_worked_ends_clearly_or_uses_the_patch_left(book, tmp_path, monkeypatch):
    ready()
    _code_repo(tmp_path, monkeypatch)
    import shutil
    from pathlib import Path
    monkeypatch.setattr(settling, "tests_in", lambda root, **k: (settling.whole(root), "ok" if settling.whole(root) else settling.GONE))
    patch = ("diff --git a/src/new.py b/src/new.py\nnew file mode 100644\n--- /dev/null\n+++ b/src/new.py\n@@ -0,0 +1 @@\n+made by the run\n")
    leave = {"patch": False}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "tool":
            root = Path(env["DIGA_ROOT"])
            (root / "src" / "new.py").write_text("made by the run\n", encoding="utf-8")
            if leave["patch"]:
                (folder / "change.diff").write_text(patch, encoding="utf-8")
            shutil.rmtree(root)                       # another loop's start removed it
            return _end(folder)
        if run["kind"] == "judge":
            assert "made by the run" in prompt
            return _end(folder, {"verdict": "keep-in-dig-a", "summary": "v", "what_instead": "", "scope_seen": "", "counter_examples": "",
                                 "evidence": "", "not_verified": ""})
        raise AssertionError(run["kind"])
    rd = runner.runs_root() / "book" / "L9-settle" / "round-1"
    rd.mkdir(parents=True)
    act = {"who": "dig-a", "class": "c", "what": "w", "task": "make it", "checked": "-"}
    r = settling._tool_action(act, rd, 1, lambda *a: None, agent)
    assert r["kept"] is False and settling.GONE in r["out"] and "left no patch" in r["out"]
    leave["patch"] = True
    r = settling._tool_action(act, rd, 2, lambda *a: None, agent)
    assert r["kept"] is True and "made by the run" in Path(r["diff"]).read_text(encoding="utf-8")
    assert list(settling.copies_dir().iterdir()) == []          # the fresh copy is dropped too, with its mark


def _pages(monkeypatch, units: dict, att: dict):
    """A harness state of done units ({uid: pages}) and each page's attention entries, with no complaints."""
    from diga import viewer
    st = {u: {"state": "done", "unit": {"pages": ps}} for u, ps in units.items()}
    monkeypatch.setattr(H, "state", lambda slug: ({}, st, None))
    monkeypatch.setattr(H, "complaints", lambda slug: {})
    monkeypatch.setattr(H, "unfiled", lambda slug: [])
    monkeypatch.setattr(viewer, "attention", lambda slug, p: {"entries": [dict(e) for e in att.get(p, [])]})
    monkeypatch.setattr(settling.lib, "source", lambda slug: {"slug": slug})


DOUBT = {"kind": "doubt", "why": ["smudge"], "ref": "bk/p5/t1", "row": "r001", "col": "a", "value": "1?"}
LINE = {"kind": "line", "ref": None, "y": 412, "text": "Total général", "what": "a line no element holds"}            # what coverage lists for the page: no ref


def test_a_page_two_units_own_is_listed_once_and_given_to_both(monkeypatch):
    _pages(monkeypatch, {"pays-a": [5], "ratio": [5, 6]}, {5: [DOUBT, LINE], 6: [{**DOUBT, "ref": "bk/p6/t1"}]})
    L = settling.leftovers("bk")
    assert L["pages"] == 2 and L["total"] == 3 and L["counted"] == settling.COUNTED
    d = L["classes"]["doubt: smudge"]
    assert d["n"] == 2 and d["units"] == {"pays-a": 1, "ratio": 2} and d["shared"] == 1
    assert [(x["ref"], x["page"], x.get("units")) for x in d["cells"]] == [("bk/p5/t1", 5, ["pays-a", "ratio"]), ("bk/p6/t1", 6, None)]
    line = L["classes"]["line"]
    assert line["n"] == 1 and line["cells"] == [{"what": "a line no element holds", "page": 5, "y": 412, "text": "Total général", "units": ["pays-a", "ratio"]}]
    text = "\n".join(settling.left_lines(L))
    assert "2 × doubt: smudge (units: pays-a 1, ratio 2; 1 of them on pages several units own, given to each)" in text
    assert "    p5 at 412‰: text 'Total général'; what 'a line no element holds'" in text           # a line with no element says where it is
    assert settling.by_unit(L) == 5            # as it was counted before: once per unit that owns the page


def test_a_book_without_shared_pages_lists_as_before(monkeypatch):
    _pages(monkeypatch, {"t1": [5], "t2": [6]}, {5: [DOUBT, {"kind": "misprint", "ref": "bk/p5/t1"}], 6: [{**DOUBT, "ref": "bk/p6/t1"}, LINE]})
    L = settling.leftovers("bk")
    assert L["pages"] == 2 and L["total"] == 3
    assert L["classes"] == {
        "doubt: smudge": {"n": 2, "units": {"t1": 1, "t2": 1}, "cells": [
            {"ref": "bk/p5/t1", "row": "r001", "col": "a", "value": "1?", "page": 5},
            {"ref": "bk/p6/t1", "row": "r001", "col": "a", "value": "1?", "page": 6}]},
        "line": {"n": 1, "units": {"t2": 1}, "cells": [{"what": "a line no element holds", "page": 6, "y": 412, "text": "Total général"}]}}
    assert "several units" not in "\n".join(settling.left_lines(L))
    assert settling.by_unit(L) == L["total"]


def test_the_stop_rule_compares_counts_made_the_same_way(monkeypatch):
    _pages(monkeypatch, {"pays-a": [5], "ratio": [5]}, {5: [DOUBT, LINE]})
    now = settling.leftovers("bk")
    old = {"total": 4, "classes": {"doubt: smudge": {"n": 2, "units": {"pays-a": 1, "ratio": 1}}, "line": {"n": 2, "units": {"pays-a": 1, "ratio": 1}}}}
    assert now["total"] == 2 and settling.like_totals(old, now) == (4, 4)          # the fall from counting each page once is not progress
    assert settling.like_totals(now, now) == (2, 2)


def test_a_round_whose_first_count_was_made_the_old_way_is_not_read_as_progress(book, monkeypatch):
    """The loop's own record: a round counted once per unit before and once a page after holds, and its history says so."""
    ready()
    old = {"total": 4, "pages": 1, "complaints": [], "classes": {"doubt: smudge": {"n": 4, "units": {"t7": 2, "t8": 2}, "cells": []}}}
    new = {"total": 2, "pages": 1, "complaints": [], "counted": settling.COUNTED, "classes": {"doubt: smudge": {"n": 2, "units": {"t7": 2, "t8": 2}, "cells": []}}}
    counts = iter([old, old, new, new, new, new, new])          # each round: before its triage, after it (R132), after its runs; then the end
    monkeypatch.setattr(settling, "leftovers_now", lambda slug, only=None: next(counts))
    monkeypatch.setattr(settling, "behind_now", lambda slug: {})
    act = {"who": "book", "class": "doubt: smudge", "count": 2, "what": "w", "task": "settle it", "units": ["t7"], "sooner": "", "checked": "p1"}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "triage":
            return _end(folder, {"actions": [act], "summary": "s", "not_verified": "-"})
        return _end(folder)
    out = []
    assert settling.run("book", rounds=3, launcher=agent, say=lambda *a: out.extend(map(str, a))) == 3
    assert "Ended: two rounds in a row left as much as they found" in "\n".join(out)
    hist = settling.history("book")
    assert len(hist) == 2 and "4 -> 4 counted alike" in hist[0]["outcome"] and "counted alike" not in hist[1]["outcome"]


def test_a_line_in_the_leftovers_carries_its_page_and_coverage_key(monkeypatch):
    _pages(monkeypatch, {"t1": [5]}, {5: [{**LINE, "item": "held-6571cc8e"}]})
    L = settling.leftovers("bk")
    cell = L["classes"]["line"]["cells"][0]
    assert cell["page"] == 5 and cell["item"] == "held-6571cc8e" and "dig-a looked bk/p5 --item held-6571cc8e" in cell["answer"]
    assert "item 'held-6571cc8e'" in "\n".join(settling.left_lines(L))
