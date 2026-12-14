"""What the units did, counted for the book's improvement step from their transcripts and guide.jsonl. The data is cut from the real
run 20261127T114601-imp-064-065-66cb of tdc-fr-1867-1876-p1 (a page picture, a refused dry run, a refused hand-in, a script written)
and refusals of the same wave; the pin refusals come from imp-046-049, all three in one shell (a loop: one call)."""
import json
import shutil
from pathlib import Path

import pytest

from diga import runner, unitsdid as U

DATA = Path(__file__).parent / "data" / "unitsdid"


@pytest.fixture
def run(tmp_path):
    d = tmp_path / "20261127T114601-imp-064-065-66cb"
    d.mkdir()
    for f in ("transcript.jsonl", "guide.jsonl"):
        shutil.copy(DATA / f, d / f)
    return {"id": d.name, "kind": "unit", "unit": "imp-064-065", "dir": str(d), "cost_usd": 4.817, "seconds": 2407, "turns": 196,
            "started": "2026-11-27T11:46:01+00:00",
            "why": "not accepted; the last refusal: check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py"}


def test_a_units_transcript_gives_pictures_hand_ins_and_scripts(run):
    f = U.facts(run, U._commands())
    assert f["pictures"] == {"page": 1}
    assert (f["dry"], f["real"], f["handin_refused"]) == (1, 1, 2)
    assert f["handin_checks"]["has no name"] == 1 and f["handin_checks"]["check failed"] == 2
    assert "lab64.py" in f["scripts"] and f["commands"]["harness done"] == 2


def test_refusals_are_grouped_by_the_check_whatever_the_table(run):
    f = U.facts(run, U._commands())
    boxes = "pin: its boxes as they are now were not drawn on the scan"
    assert f["refusals"][boxes] == 3 and len(f["refusal_calls"][boxes]) == 1
    assert sum(1 for k in f["refusals"] if k.startswith("adopt: --answers #: ")) == 2


@pytest.mark.parametrize("line, check", [
    ("  tdc-fr-1867-1876-p1/p64/head has no name: dig-a name tdc-fr-1867-1876-p1/p64/head --printed", "has no name"),
    ("  tdc-fr-1867-1876-p1/p64/table: 5 cells with neither a box nor a reason (r009/1868, r009/1872): box them", "cells with neither a box nor a reason"),
    ("  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py 64 65: MEAN", "check failed"),
    ("  pdf 65: printed lines no part holds: 1 line answered", "printed lines no part holds"),
])
def test_a_hand_in_line_is_named_by_its_check(line, check):
    assert U.check_of(line) == check


def test_the_digest_names_each_run_and_stays_short(run):
    text = U.digest([run] * 12)
    assert run["id"] in text and "not accepted" in text and "1 page" in text
    assert "pin: its boxes as they are now were not drawn on the scan: 12 units, 36× in 12 calls" in text
    lines = text.split("Per unit:\n")[1].splitlines()
    assert len(lines) == 12 and all(len(x) <= U.UNIT_LINE + 2 for x in lines)
    assert U.digest([]) == ""


def test_ties_are_broken_by_name_whatever_the_order_they_came_in():
    from collections import Counter
    a = Counter({"suspect boxes": 3, "nobody looked at its boxes since they last changed": 3, "has no name": 1})
    b = Counter(dict(reversed(list(a.items()))))
    assert U.ranked(a) == U.ranked(b) and U.ranked(a)[0][0] == "nobody looked at its boxes since they last changed"


def test_a_book_checks_own_lines_are_no_hand_in_check():
    text = ("dig-a: imp-064-065 not accepted:\n"
            "  tdc-fr-1867-1876-p1/p64/head has no name: dig-a name tdc-fr-1867-1876-p1/p64/head --printed \"…\"\n"
            "  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py 64 65: MEAN' (or decide --use VALUE "
            "first); a digit that cannot be told, dig-a hold with --candidates A|B. Failing:\n"
            "  FAIL  p65/table/r040/moy_1867_1876 printed mean 11; nothing recorded on the block a\n")
    assert U.handin_lists(text) == [["has no name", "check failed"]]


def test_help_of_hand_in_is_no_attempt(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    use = {"type": "tool_use", "id": "t1", "name": "Bash",
           "input": {"command": "cd /workspace/dig-a; .venv/bin/dig-a harness done --help | head -30"}}
    (d / "transcript.jsonl").write_text(json.dumps({"type": "assistant", "message": {"content": [use]}}) + "\n", encoding="utf-8")
    f = U.facts({"id": "r", "unit": "u", "dir": str(d)}, U._commands())
    assert (f["dry"], f["real"]) == (0, 0) and f["commands"]["harness done"] == 1


def test_a_digest_that_fails_is_said_and_the_step_still_starts(monkeypatch, capsys):
    from diga import harness as H

    def unreadable(slug):
        raise OSError("runs folder unreadable")
    monkeypatch.setattr(U, "since_step", unreadable)
    monkeypatch.setattr(H, "gate", lambda slug: None)
    monkeypatch.setattr(runner, "_units_left", lambda slug: True)
    monkeypatch.setattr(runner, "_book_reach_part", lambda slug: [])
    text = runner.prompt_for({"kind": "step", "slug": "b", "unit": None, "dir": "/x", "id": "r", "model": "m", "by": "x"}, None, None)
    assert "You own the improvement step" in text and "counted by dig-a" not in text
    assert "left out of the step's prompt: OSError: runs folder unreadable" in capsys.readouterr().err


def test_only_unit_runs_since_the_last_step_are_counted(run, monkeypatch):
    from diga import harness as H
    monkeypatch.setattr(H, "events", lambda slug: [{"event": "improved", "at": "2026-11-27T11:40:07+00:00"}])
    older = dict(run, id="old", started="2026-11-27T10:00:00+00:00")
    refresh = dict(run, id="refresh", kind="refresh")
    monkeypatch.setattr(runner, "list_runs", lambda slug, limit: [older, run, refresh])
    assert [r["id"] for r in U.since_step("b")] == [run["id"]]


def test_the_step_is_given_the_digest_beside_the_reports(monkeypatch):
    monkeypatch.setattr(runner, "_units_left", lambda slug: True)
    monkeypatch.setattr(runner, "_book_reach_part", lambda slug: [])
    plain = runner.step_brief("b", None)
    given = runner.step_brief("b", None, "12 unit runs, $70\nPer unit:")
    assert "counted by dig-a from their transcripts" in given and "   12 unit runs, $70\n   Per unit:" in given
    assert "transcripts" not in plain and given.replace(plain.split("\n2. ")[0], "").count("\n") > 0
    assert json.dumps(plain)
