"""A real `claude -p`, launched by dig-a's runner as a run on the gateway, compacts its context through the relay against the fake
gateway: the fake reports a context past --autocompact, Claude Code asks for its summary over /v1/messages, then counts the tokens
of the file it brings back (count_tokens), which the relay answers itself; the run goes on and hands in. Nothing reaches the fake
gateway but /v1/messages. Skipped where no `claude` is installed."""
import json
import shutil
import uuid
from pathlib import Path

import pytest

from diga import relay, runner
from fake_gateway import Fake, limits, log_lines

pytestmark = pytest.mark.skipif(not shutil.which("claude"), reason="no claude here")


def text_of(m):
    c = m.get("content")
    return c if isinstance(c, str) else " ".join(str(b.get("text") or b.get("content") or "") for b in c or [] if isinstance(b, dict))


def compacting(j):
    last = text_of(j["messages"][-1]).lower() if j.get("messages") else ""
    return "summary" in last and ("create a detailed summary" in last or "<summary>" in last or "summar" in str(j.get("system")).lower())


@pytest.mark.parametrize("with_file", [True, False])
def test_a_compaction_through_the_relay_goes_on_to_hand_in(tmp_path, monkeypatch, with_file):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path / "slots"))
    monkeypatch.setenv("DIGA_AGENT_GATEWAY", "refresh")
    monkeypatch.delenv("DIGA_AGENT_ENDPOINT", raising=False)
    (tmp_path / "library" / "sources" / "book").mkdir(parents=True)
    note, state, seen = str(tmp_path / "note.md"), {"compactions": 0}, []

    def script(j):
        tools = [t.get("name") for t in j.get("tools") or []]
        done = sum(1 for m in j.get("messages", []) if m.get("role") == "assistant")
        tid = "toolu_" + uuid.uuid4().hex[:12]
        seen.append("compact" if compacting(j) else "after" if state["compactions"] else "before")
        if seen[-1] == "compact":
            state["compactions"] += 1
            return {"type": "text", "text": "<analysis>a</analysis>\n<summary>The agent ran steps and wrote note.md; next it hands in.</summary>"}
        if seen[-1] == "after":
            if "StructuredOutput" in tools and done >= 1:
                return {"type": "tool_use", "id": tid, "name": "StructuredOutput",
                        "input": {"status": "stuck", "summary": "compacted", "harness": "none", "not_verified": "all"}}
            return {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": "echo after", "description": "a step"}}
        if with_file and done == 1:
            return {"type": "tool_use", "id": tid, "name": "Write", "input": {"file_path": note, "content": "a line of the report. " * 270}}
        if with_file and done == 2:
            return {"type": "tool_use", "id": tid, "name": "Read", "input": {"file_path": note}}
        return {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": f"echo step {done}", "description": "a step"}}

    def usage_in(j):
        if compacting(j) or state["compactions"]:
            return 3000
        return 20000 if sum(1 for m in j.get("messages", []) if m.get("role") == "assistant") < 3 else 150000

    fake = Fake(window=10.0, script=script)
    fake.usage_in = usage_in
    srv = relay.start(limits(per_minute=30, parallel=2, window_s=10.0), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "rl",
                      shared_minute=False)
    try:
        monkeypatch.setenv("DIGA_RELAY_URL", f"http://127.0.0.1:{srv.server_address[1]}")
        cfg = runner.config()
        cfg["gateway"]["autocompact"] = 100000
        run = runner.new_run("refresh", "book", "u1", cfg=cfg)
        folder = Path(run["dir"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "system.md").write_text("A test agent.", encoding="utf-8")
        code = runner.launch_claude(runner.command(run, cfg), "Run the steps, then hand in.", runner.child_env(run), folder, 120)
        evs = [json.loads(l) for l in (folder / "transcript.jsonl").read_text().splitlines() if l.startswith("{")]
        lines = log_lines(srv)
    finally:
        srv.shutdown()
        fake.close()
    assert code == 0 and state["compactions"] == 1 and "after" in seen
    assert any(e.get("subtype") == "compact_boundary" for e in evs)
    assert runner.read_transcript(folder / "transcript.jsonl")["structured"]["summary"] == "compacted"
    assert {a["path"] for a in fake.sent()} == {"/v1/messages?beta=true"}
    counted = [r for r in lines if "count_tokens" in r["path"]]
    assert all(r["outcome"] == "answered here: count_tokens" for r in counted)
    assert bool(counted) == with_file
