"""The unit hooks (DIGA_UNIT_HOOKS): each hook fed the JSON Claude Code gives it on stdin (shapes as Claude Code 2.1.332 sent them to a
probe hook: tool_name, tool_input, cwd, hook_event_name; Stop with stop_hook_active), for the refuse and the let-through cases."""
import io
import json
from pathlib import Path

import pytest

from diga import unithooks as U

PROBE = {"session_id": "s", "transcript_path": "/x.jsonl", "prompt_id": "p", "permission_mode": "dontAsk", "effort": {"level": "medium"}}


@pytest.fixture
def run(tmp_path):
    home = tmp_path / "library"
    d = home / "runs" / "book" / "R1"
    d.mkdir(parents=True)
    (home / "sources" / "book").mkdir(parents=True)
    (d / "run.json").write_text(json.dumps({"id": "R1", "kind": "unit", "slug": "book", "unit": "t7", "dir": str(d)}), encoding="utf-8")
    return d


def harness_event(folder, **e):
    p = folder.parents[2] / "sources" / "book" / "harness-log.jsonl"
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"unit": "t7", "run": "R1", **e}) + "\n")


def guide(run, **e):
    with (run / "guide.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(e) + "\n")


def call(name, run, event):
    out = io.StringIO()
    assert U.main([name, str(run)], io.StringIO(json.dumps(event)), out) == 0
    return json.loads(out.getvalue()) if out.getvalue() else None


def stop_event(active=False):
    return {**PROBE, "cwd": "/w", "hook_event_name": "Stop", "stop_hook_active": active, "background_tasks": [], "session_crons": []}


def answer_event(status, summary="probe"):
    return {**PROBE, "cwd": "/w", "hook_event_name": "PreToolUse", "tool_name": "StructuredOutput",
            "tool_input": {"status": status, "summary": summary, "harness": "harness: -", "not_verified": "-"}, "tool_use_id": "t"}


def tool_event(tool, cwd="/w", **inp):
    return {**PROBE, "cwd": str(cwd), "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "tool_use_id": "t"}


def notes(run):
    return [json.loads(x) for x in (run / U.LOG).read_text(encoding="utf-8").splitlines()] if (run / U.LOG).exists() else []


def test_stop_is_refused_until_the_unit_is_handed_in(run):
    got = call("stop", run, stop_event())
    assert got["decision"] == "block"
    assert f"dig-a harness done book t7 --report {run}/report.md" in got["reason"] and "stuck" in got["reason"]
    harness_event(run, event="rejected", why="2 open doubts")
    got = call("stop", run, stop_event(True))
    assert "2 open doubts" in got["reason"]
    harness_event(run, event="done")
    assert call("stop", run, stop_event(True)) is None


def test_a_trial_handed_in_may_stop(run):
    harness_event(run, event="trial_passed")
    assert call("stop", run, stop_event()) is None


def test_another_runs_hand_in_does_not_count(run):
    harness_event(run, event="done", run="R2")
    assert call("stop", run, stop_event())["decision"] == "block"


def test_a_unit_given_back_with_its_reason_may_stop(run):
    assert call("answer", run, answer_event("stuck", "page 3 is cut at the gutter; t7 left with 4 open doubts")) is None
    assert call("stop", run, stop_event()) is None
    assert [n["did"] for n in notes(run)] == ["given back"]


def test_giving_back_needs_a_reason(run):
    got = call("answer", run, answer_event("stuck", " "))
    assert got["hookSpecificOutput"]["permissionDecision"] == "deny" and "summary" in got["hookSpecificOutput"]["permissionDecisionReason"]


def test_status_done_without_hand_in_is_refused(run):
    got = call("answer", run, answer_event("done"))
    reason = got["hookSpecificOutput"]["permissionDecisionReason"]
    assert got["hookSpecificOutput"]["hookEventName"] == "PreToolUse" and "has not gone through" in reason
    assert "dig-a harness done book t7" in reason
    harness_event(run, event="done")
    assert call("answer", run, answer_event("done")) is None


def test_a_released_unit_may_stop(run):
    harness_event(run, event="released")
    assert call("stop", run, stop_event()) is None


def test_stop_lets_the_run_end_after_refusals_in_a_row_and_records_it(run):
    for _ in range(U.REFUSALS_IN_A_ROW):
        assert call("stop", run, stop_event())["decision"] == "block"
    assert call("stop", run, stop_event(True)) is None
    assert notes(run)[-1]["did"] == "let go" and notes(run)[-1]["in_a_row"] == U.REFUSALS_IN_A_ROW


def test_a_hand_in_try_starts_a_new_row_but_the_run_has_a_ceiling(run):
    for i in range(U.REFUSALS_IN_RUN):
        harness_event(run, event="rejected", why=f"try {i}")
        assert call("stop", run, stop_event())["decision"] == "block"
    harness_event(run, event="rejected", why="again")
    assert call("stop", run, stop_event()) is None


def test_runs_of_other_kinds_are_not_held(run):
    r = json.loads((run / "run.json").read_text(encoding="utf-8"))
    (run / "run.json").write_text(json.dumps({**r, "kind": "refresh"}), encoding="utf-8")
    assert call("stop", run, stop_event()) is None


def test_a_hook_that_crashes_lets_the_call_through_and_says_so(tmp_path):
    d = tmp_path / "library" / "runs" / "book" / "R9"
    d.mkdir(parents=True)
    out = io.StringIO()
    assert U.main(["stop", str(d)], io.StringIO(json.dumps(stop_event())), out) == 0
    assert out.getvalue() == ""
    line = json.loads((d / U.LOG).read_text(encoding="utf-8"))
    assert line["did"] == "crashed" and line["hook"] == "stop" and "run.json" in line["error"]
    assert U.main(["looks", str(d)], io.StringIO("not json"), io.StringIO()) == 0


CROP = "/lib/cache/book/p0153@200_0-855-1000-962.png"


def test_a_region_picture_before_any_reader_asked_there_is_refused(run):
    got = call("looks", run, tool_event("Read", file_path=CROP))
    reason = got["hookSpecificOutput"]["permissionDecisionReason"]
    assert got["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "dig-a crossread book/p153 --box 0 855 1000 962" in reason


def test_a_region_picture_where_the_readers_were_asked_goes_through(run):
    guide(run, kind="crossread", cell="book/p153/table/r010/c1", ref="book/p153/table/r010/c1", verdict="look", box=[100, 900, 140, 910])
    assert call("looks", run, tool_event("Read", file_path=CROP)) is None
    guide(run, kind="crossread", cell="book/p154/table/r010/c1", verdict="look", box=[100, 900, 140, 910])
    assert call("looks", run, tool_event("Read", file_path=CROP.replace("0153", "0154").replace("855", "100").replace("962", "200")))


def test_a_region_crossread_counts_and_a_cell_without_a_box_counts_for_its_page(run):
    guide(run, kind="crossread", ref="book/p153", box=[0, 850, 1000, 1000])
    assert call("looks", run, tool_event("Read", file_path=CROP)) is None
    guide(run, kind="crossread", cell="book/p160/t/r001/c", verdict="agree", box=None)
    assert call("looks", run, tool_event("Read", file_path="/c/book/p0160@300_0-0-500-500.png")) is None


@pytest.mark.parametrize("name, kind", [("p0153@110.png", "page"), ("p0155@300_42-187-949-854_pins.png", "boxes"),
                                         ("cells_c879a8b2b8cf.png", "cells"), ("p0153@500_10-10-40-20_cell.png", "cell"),
                                         ("scan.jpg", "other")])
def test_pictures_the_rule_cannot_tie_to_a_question_go_through_and_are_counted(run, name, kind):
    assert call("looks", run, tool_event("Read", file_path=f"/lib/cache/book/{name}")) is None
    assert notes(run)[-1] == {**notes(run)[-1], "hook": "looks", "did": "let", "kind": kind}


def test_viewing_cells_not_crossread_is_refused_with_the_crossread_to_run(run):
    cmd = ".venv/bin/dig-a view book/p153/table/r010/c1 r011/c1 --cols 3"
    got = call("looks", run, tool_event("Bash", command=cmd, description="view"))
    reason = got["hookSpecificOutput"]["permissionDecisionReason"]
    assert "2 of the 2 cells" in reason and "dig-a crossread book/p153/table/r010/c1 book/p153/table/r011/c1" in reason
    guide(run, kind="crossread", cell="book/p153/table/r010/c1", verdict="look", box=[1, 1, 2, 2])
    guide(run, kind="crossread", cell="book/p153/table/r011/c1", verdict="agree", box=[1, 1, 2, 2])
    assert call("looks", run, tool_event("Bash", command=cmd)) is None


def test_a_crossread_earlier_in_the_same_command_counts(run):
    cmd = "D=.venv/bin/dig-a; $D crossread book/p153/table --open; $D view book/p153/table/r010/c1"
    assert call("looks", run, tool_event("Bash", command=cmd)) is None


def test_viewing_cells_from_a_list_file(run, tmp_path):
    (tmp_path / "cells.txt").write_text("book/p153/table/r010/c1  # the total\nr011/c1\n", encoding="utf-8")
    guide(run, kind="crossread", cell="book/p153/table/r010/c1", verdict="look", box=[1, 1, 2, 2])
    got = call("looks", run, tool_event("Bash", cwd=tmp_path, command="dig-a view --list cells.txt"))
    assert "1 of the 2 cells" in got["hookSpecificOutput"]["permissionDecisionReason"]


def test_views_of_pages_and_tables_and_other_commands_go_through(run):
    for cmd in ("dig-a view book/p153", "dig-a view book/p153/table --cells", "dig-a view book/p153 --box 0 0 1000 300",
                "dig-a crossread book/p153/table/r010/c1", "ls -la", "grep -c view notes.txt"):
        assert call("looks", run, tool_event("Bash", command=cmd)) is None, cmd


def big(tmp_path, rel, size=U.WHOLE_FILE_BYTES + 1):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x" * size, encoding="utf-8")
    return p


@pytest.mark.parametrize("cmd, wants", [
    ("cat library/sources/book/pages/0153/table/events.jsonl", "dig-a show book/p153/table"),
    ("less library/sources/book/pages/0153/table/events.jsonl", "dig-a log book/p153/table"),
    ("head -n 500 library/sources/book/harness-log.jsonl", "dig-a harness status book"),
    ("tail -n +1 library/sources/book/harness-log.jsonl", "dig-a harness runs book"),
    ("cat library/sources/book/pages/0153/table/readings/vlm-1.json", "dig-a readings book/p153/table"),
    ("cat library/sources/book/pages/*/table/events.jsonl", "dig-a show"),
])
def test_printing_a_whole_stored_file_is_refused_with_the_command_for_the_part(run, tmp_path, cmd, wants):
    big(tmp_path, "library/sources/book/pages/0153/table/events.jsonl")
    big(tmp_path, "library/sources/book/harness-log.jsonl")
    big(tmp_path, "library/sources/book/pages/0153/table/readings/vlm-1.json")
    got = call("looks", run, tool_event("Bash", cwd=tmp_path, command=cmd))
    reason = got["hookSpecificOutput"]["permissionDecisionReason"]
    assert wants in reason and "grep PATTERN FILE" in reason


@pytest.mark.parametrize("cmd", [
    "cat library/sources/book/pages/0153/table/events.jsonl | grep adopt",
    "cat library/sources/book/pages/0153/table/events.jsonl > /tmp/x",
    "head -n 40 library/sources/book/pages/0153/table/events.jsonl",
    "tail library/sources/book/harness-log.jsonl",
    "grep '\"done\"' library/sources/book/harness-log.jsonl",
    "wc -l library/sources/book/pages/0153/table/events.jsonl",
    "cat library/sources/book/small/events.jsonl",
    "cat report.md",
])
def test_the_part_of_a_stored_file_or_a_small_one_goes_through(run, tmp_path, cmd):
    big(tmp_path, "library/sources/book/pages/0153/table/events.jsonl")
    big(tmp_path, "library/sources/book/harness-log.jsonl")
    big(tmp_path, "library/sources/book/small/events.jsonl", size=500)
    assert call("looks", run, tool_event("Bash", cwd=tmp_path, command=cmd)) is None


def test_the_read_tool_on_a_whole_stored_file_is_refused_but_a_window_of_it_is_not(run, tmp_path):
    p = big(tmp_path, "library/sources/book/pages/0153/table/events.jsonl")
    got = call("looks", run, tool_event("Read", file_path=str(p)))
    assert "dig-a issues book/p153/table" in got["hookSpecificOutput"]["permissionDecisionReason"]
    assert call("looks", run, tool_event("Read", file_path=str(p), offset=10, limit=40)) is None
    assert call("looks", run, tool_event("Read", file_path=str(tmp_path / "report.md"))) is None


def test_the_hook_never_writes_outside_its_run_folder(run, tmp_path):
    before = {p for p in tmp_path.rglob("*") if p.is_file() and run not in p.parents}
    call("looks", run, tool_event("Read", file_path=CROP))
    call("stop", run, stop_event())
    assert {p for p in tmp_path.rglob("*") if p.is_file() and run not in p.parents} == before


def test_settings_declare_each_hook_chosen(run):
    s = U.settings(["stop", "looks"], run, python="/v/bin/python")
    pre = {g["matcher"]: g["hooks"][0]["command"] for g in s["hooks"]["PreToolUse"]}
    assert pre == {"StructuredOutput": f"/v/bin/python -m diga.unithooks answer {run}", "Read|Bash": f"/v/bin/python -m diga.unithooks looks {run}"}
    assert s["hooks"]["Stop"][0]["hooks"][0]["command"] == f"/v/bin/python -m diga.unithooks stop {run}"
    assert "disableAllHooks" not in s
    assert list(U.settings(["looks"], run)["hooks"]) == ["PreToolUse"]
    assert U.chosen("stop,looks") == U.chosen(" looks stop ") == ["stop", "looks"] and U.chosen("none") == U.chosen("") == []
    with pytest.raises(ValueError, match="the hooks are stop, looks"):
        U.chosen("stop,eyes")
    assert Path(U.__file__).parent.name == "diga"
