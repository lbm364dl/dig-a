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
                                             + (_line(structured) if structured else result_line()) + "\n")
    return 0


def test_rounds_run_what_agents_can_settle_and_stop_when_only_a_person_is_left(book, monkeypatch):
    ready()
    seen = {"triage": 0, "notes": [], "prompts": []}
    person = {"who": "person", "class": "doubt: Look-alike", "count": 2, "what": "the scan shows a blot; look at the page", "task": "", "units": [], "checked": "p1"}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "unit":
            with as_agent(env):
                (folder / "report.md").write_text("did it\nharness: nothing")
                assert cli.main(["harness", "done", "book", run["unit"], "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        if run["kind"] == "step":
            with as_agent(env):
                cli.main(["harness", "improve", "book", "--what", "x", "--result", "y", "--harness-unchanged-because", "nothing said"])
            return _end(folder)
        if run["kind"] == "triage":
            seen["triage"] += 1
            seen["prompts"].append(prompt)
            with as_agent(env):
                assert cli.main(["note", "book/p1/t7/r001", "--text", "a triage changes nothing"]) == 1
            first = {"who": "book", "class": "doubt: Sum off", "count": 3, "what": "the sum closes one way", "task": "settle r001 by its sum",
                     "units": ["t7", "nope"], "checked": "p1/t7/r001"}
            return _end(folder, {"actions": [first, person] if seen["triage"] == 1 else [person], "summary": "s", "not_verified": "-"})
        if run["kind"] == "refresh":
            seen["notes"].append(prompt)
            with as_agent(env):
                assert cli.main(["harness", "refresh", "book", run["unit"]]) == 0
                (folder / "report.md").write_text("settled what the note asked\nharness: nothing")
                assert cli.main(["harness", "done", "book", run["unit"], "--refresh", "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        raise AssertionError(run["kind"])
    out = []
    rc = settling.run("book", units=2, rounds=3, launcher=agent, say=lambda *a: out.extend(map(str, a)))
    assert rc == 0, out
    assert {u for u, x in H.state("book")[1].items() if x["state"] == "done"} >= {"t7", "t8"}
    assert seen["triage"] == 2 and len(seen["notes"]) == 1 and "settle r001 by its sum" in seen["notes"][0]
    hist = settling.history("book")
    assert len(hist) == 1 and hist[0]["who"] == "book" and "t7 accepted" in hist[0]["outcome"]
    assert "the sum closes one way" in seen["prompts"][1]            # the second triage is told what was tried
    text = "\n".join(out)
    assert "Ended: settled" in text and "For a person" in text and "2 × doubt: Look-alike" in text


def test_a_change_to_diga_is_taken_back_exactly(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("one\n")
    (repo / "other.txt").write_text("mine\n")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    g("init", "-q"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    monkeypatch.setattr(runner, "REPO", repo)
    (repo / "src" / "a.py").write_text("one\nmine, not committed\n")          # the coordinator's own uncommitted work stays
    before = settling.code_tree()
    (repo / "src" / "a.py").write_text("one\nmine, not committed\nthe run's line\n")
    (repo / "src" / "b.py").write_text("new\n")
    (repo / "other.txt").write_text("outside the code\n")
    after = settling.code_tree()
    assert "the run's line" in settling.code_diff(before, after) and "other.txt" not in settling.code_diff(before, after)
    settling.take_back(before, after)
    assert (repo / "src" / "a.py").read_text() == "one\nmine, not committed\n" and not (repo / "src" / "b.py").exists()
    assert (repo / "other.txt").read_text() == "outside the code\n"
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout.count("\n") == 2   # the index was not touched
