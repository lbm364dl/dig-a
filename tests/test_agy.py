"""R157: a second agent program, Antigravity's CLI (`agy`). A kind of run set to `agy:MODEL` is launched through it with the same
rules, run token, record and hand-in as a Claude Code run; its stream is read into the one transcript form every reader of a run
uses. The program here is tests/fake_agy.py, which replays a stream recorded from agy 1.5.21."""
import dataclasses
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from diga import agy, cli, harness as H, runner, timesplit, unithooks
from test_runner import as_agent, book, ready  # noqa: F401

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent / "src"
STREAM = TESTS / "data" / "agy" / "stream.jsonl"


@pytest.fixture
def fake_agy(tmp_path, monkeypatch):
    exe = tmp_path / "agy"
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {TESTS / 'fake_agy.py'} \"$@\"\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("DIGA_AGY", str(exe))
    monkeypatch.setenv("FAKE_AGY_LOG", str(tmp_path / "agy-log"))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(x for x in (str(SRC), os.environ.get("PYTHONPATH")) if x))
    monkeypatch.setenv("GEMINI_API_KEY", "a reader's key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "never for runs")
    monkeypatch.delenv("DIGA_GEMINI_KEY", raising=False)
    monkeypatch.setattr(agy, "brain", lambda cid: tmp_path / "no-conversation-log")
    for k in ("DIGA_AGENT", "DIGA_AGENT_MODEL", "DIGA_AGENT_GATEWAY", "DIGA_OWN_VISION", "DIGA_UNIT_HOOKS", "DIGA_UNIT_HOOKS"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "agy-log"


def test_a_kind_runs_on_agy_from_the_config_or_one_invocation(monkeypatch):
    for k in ("DIGA_AGENT", "DIGA_AGENT_MODEL", "DIGA_AGENT_GATEWAY", "DIGA_OWN_VISION"):
        monkeypatch.delenv(k, raising=False)
    cfg = runner.config()
    assert runner.settings_for("unit", cfg)["program"] == "claude"
    cfg["model"]["unit"] = "agy:gemini-4-hydrogen"
    cfg["budget_usd"]["unit"] = 5
    s = runner.settings_for("unit", cfg)
    assert (s["program"], s["model"], s["effort"], s["budget"]) == ("agy", "gemini-4-hydrogen", "medium", 0)
    monkeypatch.setenv("DIGA_AGENT", "gemini-4-x@low, review=agy:gemini-4-carbon@high")
    assert (runner.settings_for("review", cfg)["model"], runner.settings_for("review", cfg)["effort"]) == ("gemini-4-carbon", "high")
    assert runner.settings_for("judge", cfg)["program"] == "claude" and runner.settings_for("judge", cfg)["model"] == "gemini-4-x"
    monkeypatch.delenv("DIGA_AGENT")
    monkeypatch.setenv("DIGA_AGENT_MODEL", "qwen3:32b")          # R93: a served model's own name may hold a colon
    assert (runner.settings_for("unit", cfg)["program"], runner.settings_for("unit", cfg)["model"]) == ("claude", "qwen3:32b")
    monkeypatch.delenv("DIGA_AGENT_MODEL")
    monkeypatch.setenv("DIGA_AGENT", "unit=agy:gemini-4-hydrogen")
    monkeypatch.setenv("DIGA_AGENT_GATEWAY", "unit")
    with pytest.raises(runner.lib.DigaError, match="gateway serves Claude Code runs only"):
        runner.settings_for("unit", cfg)


def test_a_unit_on_agy_is_launched_recorded_and_handed_in_as_on_claude(book, fake_agy, monkeypatch):
    ready()
    monkeypatch.setenv("DIGA_AGENT", "unit=agy:gemini-4-hydrogen@low")
    real = runner.PROGRAMS["agy"]

    def launch(cmd, prompt, env, folder, timeout):
        with as_agent(env):         # the agent's hand-in, in this process: the suite's relaxed checks hold here only
            (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 0
        return real.launch(cmd, prompt, env, folder, timeout)
    monkeypatch.setitem(runner.PROGRAMS, "agy", dataclasses.replace(real, launch=launch))
    log = fake_agy.parent / "conversation-log.jsonl"
    log.write_text(STREAM.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    monkeypatch.setattr(agy, "brain", lambda cid: log)
    said = []
    assert runner.run_one("book", "t7", say=said.append) == 0
    run = runner.find_run([e for e in H.events("book") if e["event"] == "done"][-1]["run"])
    folder = Path(run["dir"])
    started = json.loads((fake_agy / "argv.json").read_text())
    argv = started["argv"]
    assert started["cwd"] == str(folder) and started["env"]["DIGA_RUN"] == run["id"] and started["env"]["GEMINI_API_KEY"] is None
    assert started["env"]["DIGA_GEMINI_KEY"] == "a reader's key" and started["env"]["ANTHROPIC_API_KEY"] is None
    assert argv[argv.index("--model") + 1] == "gemini-4-hydrogen" and argv[argv.index("--effort") + 1] == "low"
    assert argv[argv.index("--agent") + 1] == agy.AGENT and "--dangerously-skip-permissions" in argv
    deny = json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]
    assert "command(git commit)" in deny and "read_url(*)" in deny
    assert json.loads(argv[argv.index("--json-schema") + 1]) == runner.RESULT_SCHEMA
    assert json.loads(started["stdin"]) == {"event": "user", "message": {"content": (folder / "prompt.md").read_text(encoding="utf-8")}}
    agent = (folder / ".agents" / "agents" / f"{agy.AGENT}.md").read_text(encoding="utf-8")
    assert "tools: [run_command, command_status, view_file, replace_file_content, multi_replace_file_content, write_to_file, finish]" in agent
    assert agent.endswith((folder / "system.md").read_text(encoding="utf-8")) and "run_command" in agent and "(agy)" in agent
    hooks = json.loads((folder / ".agents" / "hooks.json").read_text(encoding="utf-8"))["diga"]
    assert {"write_file", "sed_file", "notebook_edit"} <= set(hooks["PreToolUse"][0]["matcher"].split("|")) and "Stop" not in hooks
    assert f"PYTHONPATH={agy.SRC}" in hooks["PreToolUse"][0]["hooks"][0]["command"]
    assert run["program"] == "agy" and run["by"].startswith("agy subagent (gemini-4-hydrogen,") and run["cost_usd"] is None
    assert run["turns"] == 2 and run["usage"]["input"] == 7024 and run["usage"]["output"] == 501
    assert run["looks"] == {"pictures": 1, "views": 0, "crossreads": 0} and run["result"]["status"] == "done"
    assert run["quota"]["used"] == {"Gemini Models 5h": 0.01, "Gemini Models weekly": 0.0}
    assert run["writable"] and str(folder) in run["writable"]
    runner.report(run, say=said.append)
    assert "agy subscription, no dollar price: quota used Gemini Models 5h 1.00%" in said[-2]
    assert (folder / agy.FULL).read_text(encoding="utf-8") == log.read_text(encoding="utf-8")
    assert (folder / agy.RAW).is_file() and all("at" in json.loads(x) for x in (folder / agy.RAW).read_text().splitlines())
    rep = timesplit.build([folder])
    r = rep["runs"][0]
    assert r["requests"] == 2 and r["pictures"] == 1 and r["calls"] == 3 and r["errors"] == 1 and r["program"] == "agy"
    assert any("dollars   none: the run was on the agy subscription" in x and "Gemini Models 5h 1.00%" in x for x in timesplit.lines(rep))


def test_the_stream_is_read_into_the_one_transcript_form():
    t = agy.convert(STREAM.read_text(encoding="utf-8").splitlines())
    uses = [b for e in t if e["type"] == "assistant" for b in e["message"]["content"] if b["type"] == "tool_use"]
    assert [(u["name"], sorted(u["input"])) for u in uses] == [("Bash", ["command"]), ("Read", ["file_path"]), ("Bash", ["command"])]
    results = [b for e in t if e["type"] == "user" for b in e["message"]["content"]]
    assert [r["is_error"] for r in results] == [False, False, True] and results[1]["content"][0]["type"] == "image"
    assert "deny rule" in results[2]["content"][0]["text"]
    end = t[-1]
    assert end["type"] == "result" and end["num_turns"] == 2 and end["structured_output"]["status"] == "done"
    assert end["usage"] == {"input_tokens": 7024, "cache_read_input_tokens": 1435, "output_tokens": 501, "thinking_tokens": 214}
    failed = agy.convert(['{"event":"result","result":{"status":"ERROR","error":"You have exhausted your quota on this model.",'
                          '"finished_reason":"error"}}'])[-1]
    assert failed["is_error"] and "exhausted your quota" in runner.failure(failed)


def _run_dir(tmp_path, **extra):
    home = tmp_path / "library"
    d = home / "runs" / "book" / "R1"
    d.mkdir(parents=True)
    (home / "sources" / "book").mkdir(parents=True)
    run = {"id": "R1", "kind": "unit", "slug": "book", "unit": "t7", "dir": str(d), "program": "agy", "writable": [str(d)], **extra}
    (d / "run.json").write_text(json.dumps(run), encoding="utf-8")
    return d


def _hook(d, event):
    out = io.StringIO()
    assert agy.hook_main([str(d)], io.StringIO(json.dumps(event)), out) == 0
    return json.loads(out.getvalue())


def _tool(name, **args):
    return {"hookEventName": "PreToolUse", "cwd": "/w", "toolCall": {"id": "c1", "name": name, "args": args}}


def test_edits_outside_the_run_are_refused_on_agy_as_claude_allows_them_only_inside(tmp_path):
    d = _run_dir(tmp_path)
    assert _hook(d, _tool("write_file", Path=str(d / "notes.md"), Content="x")) == {"decision": "allow"}
    got = _hook(d, _tool("edit_file", Path=str(tmp_path / "src.py"), Target="a", Replacement="b"))
    assert got["decision"] == "deny" and "outside what this run may edit" in got["reason"]
    assert _hook(d, _tool("run_command", CommandLine="ls")) == {"decision": "allow"}
    assert unithooks.summary(d) == {"edits let": 1, "edits refused": 1}


def test_the_unit_hooks_hold_on_agy(tmp_path):
    d = _run_dir(tmp_path, hooks=["stop", "looks"])
    stop = _hook(d, {"hookEventName": "Stop", "terminationReason": "NO_TOOL_CALL"})
    assert stop["decision"] == "continue" and "dig-a harness done book t7" in stop["reason"]
    early = _hook(d, _tool("finish", status="done", summary="all done"))
    assert early["decision"] == "deny" and "has not gone through" in early["reason"]
    crop = str(tmp_path / "book" / "p0007@300_0-0-500-500.png")
    looked = _hook(d, _tool("read_file", Path=crop))
    assert looked["decision"] == "deny" and "readers first" in looked["reason"]
    spec = agy.hooks(json.loads((d / "run.json").read_text()))["diga"]
    assert set(spec) == {"PreToolUse", "Stop"} and "finish" in spec["PreToolUse"][0]["matcher"] and "read_file" in spec["PreToolUse"][0]["matcher"]


def test_own_vision_lets_the_look_come_second_and_keeps_it_a_look(tmp_path, monkeypatch):
    d = _run_dir(tmp_path, hooks=["looks"], own_vision=True)
    crop = str(tmp_path / "book" / "p0007@300_0-0-500-500.png")
    assert _hook(d, _tool("read_file", Path=crop)) == {"decision": "allow"}
    run = {"id": "R1", "kind": "unit", "slug": "book", "unit": "t7", "dir": str(d), "model": "gemini-4-hydrogen", "program": "agy",
           "by": "agy subagent (gemini-4-hydrogen, book t7, run R1)"}
    plain = runner.rules(run)
    own = runner.rules({**run, "own_vision": True})
    assert "(2) the readers again on a crop" in plain and "a Read of PATH" not in plain and "a read_file of PATH" in plain
    assert "your own eyes may come second" in own and "never as what a reader read" in own and "(2) the readers again" not in own
    assert "Permission to use Bash" not in plain and "Your shell starts in your run folder" in plain
    claude = runner.rules({**run, "program": "claude", "model": "sonnet"})
    assert runner.READERS_FIRST in claude and "Permission to use Bash" in claude
    monkeypatch.setenv("DIGA_OWN_VISION", "unit")
    assert runner.own_vision_for("unit", runner.config()) and not runner.own_vision_for("review", runner.config())


def test_agents_md_is_given_once(tmp_path):
    root = tmp_path / "repo"
    (root / "lib" / "runs").mkdir(parents=True)
    (root / "AGENTS.md").write_text("# Rules for agents\n", encoding="utf-8")
    inside = {"dir": str(root / "lib" / "runs" / "R1"), "root": str(root), "program": "agy"}
    outside = {"dir": str(tmp_path / "elsewhere" / "R1"), "root": str(root), "program": "agy"}
    assert runner.program_of(inside).reads_agents_md(inside) and not runner.program_of(outside).reads_agents_md(outside)
    assert not runner.program_of({"program": "claude"}).reads_agents_md(inside)


def test_commands_the_stream_cut_short_are_taken_whole_from_agys_own_log(tmp_path, monkeypatch):
    # agy 1.5.21's stream cuts a long CommandLine with '…' (8 of 29 commands of a unit on 2026-12-01); its conversation log has them whole
    whole = "cd /x && dig-a show book/p1/t7 --lines > lines.txt && dig-a view book/p1/t7/r001/maize --out /x/a.png"
    raw = [{"event": "init", "conversation_id": "c1", "init": {"model": "m"}},
           {"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "usage": {}}},
           {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "run_command",
                                                    "tool_info": {"name": "run_command", "parameters": {"CommandLine": whole[:40] + "…"},
                                                                  "output": "Command exited with code 0."}}},
           {"event": "result", "result": {"status": "SUCCESS"}}]
    (tmp_path / agy.RAW).write_text("\n".join(json.dumps(e) for e in raw) + "\n", encoding="utf-8")
    log = tmp_path / "brain.jsonl"
    log.write_text(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": whole}}]})
                   + "\n", encoding="utf-8")
    monkeypatch.setattr(agy, "brain", lambda cid: log if cid == "c1" else tmp_path / "none")
    assert agy.complete(tmp_path) and (tmp_path / agy.FULL).is_file()
    assert runner.read_transcript(tmp_path / "transcript.jsonl")["looks"]["views"] == 1
    used = [b for line in (tmp_path / "transcript.jsonl").read_text().splitlines() for e in [json.loads(line)] if e["type"] == "assistant"
            for b in e["message"]["content"] if b["type"] == "tool_use"]
    assert used[0]["input"]["command"] == whole


def test_a_run_whose_program_used_a_tool_outside_its_list_fails():
    # agy 1.5.21 holds to the agent file's tool list (search_web, open_browser_url, sed_file, invoke_subagent: "unknown tool");
    # its init event lists every tool it has, so the check is on what ran
    lines = STREAM.read_text(encoding="utf-8").splitlines()
    refused = {"event": "step_update", "step_update": {"step_index": 40, "state": "ERROR", "step_type": "tool", "tool_name": "search_web",
                                                       "tool_info": {"name": "search_web", "error": {"message": "unknown tool"}}}}
    assert "tools_outside" not in agy.convert(lines[:-1] + [json.dumps(refused), lines[-1]])[-1]
    ran = {"event": "step_update", "step_update": {"step_index": 41, "state": "DONE", "step_type": "tool", "tool_name": "search_web",
                                                   "tool_info": {"name": "search_web", "parameters": {"query": "x"}, "output": "results"}}}
    end = agy.convert(lines[:-1] + [json.dumps(ran), lines[-1]])[-1]
    assert end["tools_outside"] == ["search_web"]
    rc, why = runner.outcome({"kind": "judge", "id": "R1", "program": "agy"}, {"result": end, "structured": None})
    assert rc == 4 and "search_web" in why


def test_every_edit_tool_is_held_to_the_run_and_a_failing_check_refuses(tmp_path):
    d = _run_dir(tmp_path)
    assert _hook(d, {**_tool("sed_file", path="notes.md", pattern="a", replacement="b"), "cwd": str(d)}) == {"decision": "allow"}
    assert _hook(d, {**_tool("sed_file", path="../../x.py", pattern="a", replacement="b"), "cwd": str(d)})["decision"] == "deny"
    assert _hook(d, {**_tool("notebook_edit", NewSource="x"), "cwd": str(d)})["decision"] == "deny"
    assert agy.deny_rules({"run": {"deny": ["WebSearch"]}}) == ["read_url(*)", "execute_url(*)", "mcp(*)"]
    assert unithooks.summary(d) == {"edits let": 1, "edits refused": 2}
    broken = tmp_path / "no-run-here"
    broken.mkdir()
    got = _hook(broken, _tool("write_file", Path=str(broken / "a.md")))
    assert got["decision"] == "deny" and "failed" in got["reason"]
    assert _hook(broken, {"hookEventName": "Stop"}) == {}
