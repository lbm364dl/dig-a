"""R58, R60: proposed changes are judged before they are kept: useful overall, a book's matter, a page's matter, or ad hoc.
No real agent is launched: the launcher is injected."""
import json
from pathlib import Path

from diga import cli, runner
from tests.test_runner import as_agent, book, ready  # noqa: F401  (the fixture)


def verdict_line(verdict="leave-to-units"):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-j", "num_turns": 4, "total_cost_usd": 0.4,
                       "duration_ms": 900, "modelUsage": {"claude-opus": {"inputTokens": 10, "outputTokens": 20}},
                       "structured_output": {"verdict": verdict, "scope_seen": "book/p1 only",
                                             "counter_examples": "a space as thousands separator in other books",
                                             "evidence": "looked at book p1-p2", "what_instead": "the unit's agent splits the column on its page",
                                             "summary": "a page's matter", "not_verified": "-"}})


def change(tmp_path, text="every cell holding figures set apart by space is split into columns, in every book"):
    f = tmp_path / "change.md"
    f.write_text(text, encoding="utf-8")
    return str(f)


def test_the_judge_reads_the_principle_and_the_change_and_launches_nothing_on_a_dry_run(book, tmp_path, capsys):
    rc = runner.run_judge([], "seen on one log table", change_file=change(tmp_path), dry_run=True, say=print)
    out = capsys.readouterr().out
    assert rc == 0 and "on opus" in out and "nothing launched" in out
    assert "never a rule seen on one page or one book" in out and "thousands separator" in out          # the principle and the bad example
    assert "every cell holding figures set apart by space" in out and "seen on one log table" in out    # the change and its reason
    assert "--json-schema" in out and '"verdict"' in out


def test_a_judge_changes_nothing_and_its_verdict_is_kept(book, tmp_path):
    ready()
    seen = {}

    def judge(cmd, prompt, env, folder, timeout):
        seen.update(cmd=cmd)
        with as_agent(env):
            assert cli.main(["note", "book/p1/t7/r001", "--text", "a judge does not write"]) == 1     # no book change
            assert cli.main(["show", "book/p1/t7"]) == 0                                              # reading is free
        (folder / "transcript.jsonl").write_text(verdict_line() + "\n", encoding="utf-8")
        return 0
    rc = runner.run_judge([], "seen on one log table", change_file=change(tmp_path), launcher=judge, say=lambda *a: None)
    assert rc == 0
    edits = [t for t in seen["cmd"][seen["cmd"].index("--allowedTools") + 1].split() if t.startswith("Edit(")]
    rid = next(p.name for p in runner.runs_root().glob("_project/*judge*"))
    assert sorted(edits) == sorted([f"Edit(/{runner.find_run(rid)['dir']}/**)", "Edit(//tmp/**)"])     # its run folder and /tmp, nothing else
    v = runner.last_verdict(rid)
    assert v and v["verdict"] == "leave-to-units" and "splits the column" in v["what_instead"]


def test_a_step_keeps_a_change_only_once_judged(book, tmp_path, capsys):
    ready()
    # no judge, no reason: refused before anything is recorded
    assert cli.main(["harness", "improve", "book", "--what", "split P.P. into columns everywhere", "--result", "x",
                     "--as-maintainer", "test"]) == 1
    assert "judged useful overall, not ad hoc" in capsys.readouterr().err
    # a rejected change is refused, with what to do instead

    def judge(cmd, prompt, env, folder, timeout):
        (folder / "transcript.jsonl").write_text(verdict_line("reject") + "\n", encoding="utf-8")
        return 0
    assert runner.run_judge([], "x", change_file=change(tmp_path), launcher=judge, say=lambda *a: None) == 0
    rid = next(p.name for p in runner.runs_root().glob("_project/*judge*"))
    assert cli.main(["harness", "improve", "book", "--what", "w", "--result", "r", "--judged", rid, "--as-maintainer", "test"]) == 1
    err = capsys.readouterr().err
    assert "the judge rejected the change" in err and "splits the column on its page" in err
    assert cli.main(["harness", "improve", "book", "--what", "w", "--result", "r", "--judged", "no-such-run", "--as-maintainer", "test"]) == 1
    assert "not a judge run" in capsys.readouterr().err


def test_unit_agents_are_told_page_rules_are_theirs_and_judges_are_not():
    unit = {"kind": "unit", "slug": "book", "unit": "t7", "id": "r1", "model": "sonnet", "by": "x", "dir": "/tmp/r1"}
    judge = {"kind": "judge", "slug": None, "unit": None, "id": "r2", "model": "opus", "by": "y", "dir": "/tmp/r2"}
    assert "you work out on that page and apply there" in runner.rules(unit)
    assert "you work out on that page" not in runner.rules(judge) and "You change nothing" in runner.rules(judge)
    assert Path(runner.writable(judge)[0]) == Path("/tmp/r2")
