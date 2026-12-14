"""diga.cost on small synthetic transcripts and a one-book library."""
import json
from pathlib import Path

import pytest

from diga import cost

SESSION = "s1"


def line(**d):
    return json.dumps(d, separators=(",", ":")) + "\n"


def asst(mid, t, model="claude-sonnet-5-5", inp=10, w5=1000, cr=0, out=100, tool=None, agent="a1"):
    content = [{"type": "tool_use", "id": f"tu-{mid}-{tool}", "name": "Bash", "input": {"command": tool}}] if tool else [{"type": "text", "text": "x"}]
    return line(type="assistant", sessionId=SESSION, agentId=agent, timestamp=t,
                message={"id": mid, "model": model, "content": content,
                         "usage": {"input_tokens": inp, "cache_creation_input_tokens": w5, "cache_read_input_tokens": cr,
                                   "output_tokens": out, "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": 0}}})


@pytest.fixture
def world(tmp_path, monkeypatch):
    lib_ = tmp_path / "library"
    book = lib_ / "sources" / "bk"
    book.mkdir(parents=True)
    (book / "harness.toml").write_text('[[unit]]\nid = "u1"\npages = [5, 6]\n\n[[unit]]\nid = "u2"\npages = [7]\n', encoding="utf-8")
    by = "claude subagent (sonnet, bk wave1 A) for me"
    ev = [("claimed", "u1", "2026-11-12T10:10:00+00:00"), ("done", "u1", "2026-11-12T10:20:00+00:00"),
          ("claimed", "u2", "2026-11-12T10:20:30+00:00"), ("done", "u2", "2026-11-12T10:30:00+00:00")]
    with open(book / "harness-log.jsonl", "w", encoding="utf-8") as f:
        for e, u, at in ev:
            f.write(json.dumps({"event": e, "unit": u, "at": at, "by": by.removesuffix(" for me")}) + "\n")
        f.write(json.dumps({"event": "improved", "at": "2026-11-12T10:40:00+00:00", "by": by, "what": "w", "result": "r"}) + "\n")
    rd = book / "pages" / "0005" / "t1" / "readings"
    rd.mkdir(parents=True)
    (rd / "vlm-1.json").write_text(json.dumps({"pdf_pages": [5], "made": "2026-11-12T10:12:00+00:00", "by": by,
                                               "method": {"reader": "vlm", "usage": {"input_tokens": 900, "output_tokens": 50}}}), encoding="utf-8")
    root = tmp_path / "projects" / "-home"
    sub = root / SESSION / "subagents"
    sub.mkdir(parents=True)
    prompt = f'Work in {tmp_path}. export DIGA_BY="{by}"'
    with open(sub / "agent-a1.jsonl", "w", encoding="utf-8") as f:
        f.write(line(type="user", sessionId=SESSION, agentId="a1", timestamp="2026-11-12T10:00:00Z", cwd=str(tmp_path),
                     message={"role": "user", "content": prompt}))
        f.write(asst("m1", "2026-11-12T10:01:00Z"))                                       # start-up
        f.write(asst("m2", "2026-11-12T10:09:00Z", tool="dig-a harness next bk"))         # start-up (the call itself)
        f.write(asst("m3", "2026-11-12T10:15:00Z", tool="ls"))                            # u1
        f.write(asst("m3", "2026-11-12T10:15:00Z", tool="cat"))                           # same message, second block
        f.write(asst("m4", "2026-11-12T10:25:00Z", out=1000))                             # u2
        f.write(asst("m5", "2026-11-12T10:35:00Z"))                                       # book step
    (sub / "agent-a1.meta.json").write_text(json.dumps({"description": "bk wave 1", "model": "sonnet"}), encoding="utf-8")
    with open(root / f"{SESSION}.jsonl", "w", encoding="utf-8") as f:
        f.write(line(type="user", sessionId=SESSION, timestamp="2026-11-12T08:00:00Z", cwd="/elsewhere",
                     message={"role": "user", "content": "<system-reminder># userEmail\\nThe user's email address is a@x.org. Use it."}))
        f.write(line(type="system", timestamp="2026-11-12T09:00:00Z", content="<local-command-stdout>Current week (all models): 10% used · resets Nov 15, 10pm (Europe/Madrid)</local-command-stdout>"))
        f.write(asst("c1", "2026-11-12T09:30:00Z", model="claude-opus-5-5", inp=0, w5=0, cr=0, out=50_000, agent=None))  # $1.00
        f.write(line(type="system", timestamp="2026-11-12T11:00:00Z", content="<local-command-stdout>Current week (all models): 12% used · resets Nov 15, 10pm (Europe/Madrid)</local-command-stdout>"))
        f.write(line(type="user", timestamp="2026-11-12T11:30:00Z", message={"role": "user", "content": "<command-name>/login</command-name>"}))
        f.write(line(type="api-request-blob", message={"content": "account changed: # userEmail\\nThe user's email address is b@y.org. Use it."}))
        f.write(asst("c2", "2026-11-12T11:40:00Z", model="claude-opus-5-5", inp=0, w5=0, cr=0, out=50_000, agent=None))
    monkeypatch.setenv("DIGA_HOME", str(lib_))
    monkeypatch.setenv("DIGA_TRANSCRIPTS", str(tmp_path / "projects"))
    return tmp_path


def test_prices():
    tok = {"input": 1_000_000, "cache_write_5m": 1_000_000, "cache_write_1h": 1_000_000, "cache_read": 1_000_000, "output": 1_000_000}
    assert cost.price_of("claude-sonnet-5-5", tok) == pytest.approx(2 + 2.5 + 4 + 0.10 + 10)
    small = {"input": 50_000, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0, "output": 0}
    big = {**small, "input": 200_000}
    assert cost.price_of("claude-haiku-5-5", small) == pytest.approx(0.005)
    assert cost.price_of("claude-haiku-5-5", big) == pytest.approx(0.10)       # the long-prompt rate card
    assert cost.price_of("no-such-model", small) is None


def test_scan_dedupes_and_reads_the_name(world):
    r = cost.scan_file(world / "projects" / "-home" / SESSION / "subagents" / "agent-a1.jsonl")
    assert len(r["msgs"]) == 5
    m3 = next(m for m in r["msgs"] if m[0] == "m3")
    assert m3[-1] == 2                       # two tool calls in one message
    assert "DIGA_BY" in r["prompt"] and r["meta"]["description"] == "bk wave 1"
    assert [k for _, k in r["marks"]] == ["next"]


def test_attribution(world):
    B = cost.build(None)
    A = cost.attribute(B)
    us = {u["unit"]: u for u in A["units"]}
    one = cost.price_of("claude-sonnet-5-5", {"input": 10, "cache_write_5m": 1000, "cache_write_1h": 0, "cache_read": 0, "output": 100})
    assert us["u1"]["usd"] == pytest.approx(one)
    assert us["u2"]["tokens"]["output"] == 1000
    run = next(r for r in B["runs"] if r["id"] == "a1")
    assert run["kind"] == "units"
    assert len(run["buckets"]["startup"]) == 2 and len(run["buckets"]["book_step"]) == 1
    # the overhead is shared by wall time: u1 600 s, u2 570 s
    assert us["u1"]["overhead_usd"]["startup"] == pytest.approx(2 * one * 600 / 1170)
    assert us["u1"]["vlm"]["calls"] == 1 and us["u1"]["vlm"]["input_tokens"] == 900 and us["u2"]["vlm"]["calls"] == 0
    assert us["u1"]["status"] == "done" and us["u1"]["wall_s"] == 600
    cost.write_costs(A["units"])
    rows = [json.loads(l) for l in (Path(world) / "library" / "sources" / "bk" / "costs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["unit"] for r in rows] == ["u1", "u2"]


def test_accounts_and_calibration(world):
    B = cost.build(None)
    accts = [a for _, a in B["timeline"]]
    assert accts == [cost.acct_id("a@x.org"), cost.acct_id("b@y.org")]
    a = cost.acct_id("a@x.org")
    r = B["rates"][a]
    # between 10% and 12% account a spent the coordinator's $1.00 plus the sub-agent's messages
    sub = sum(m["usd"] for m in B["msgs"] if m["model"] == "claude-sonnet-5-5")
    assert r["usd_per_pct"] == pytest.approx((1.0 + sub) / 2)
    assert r["lo"] < r["usd_per_pct"] < r["hi"] and r["points"] == 2
    # account b has no readings: its share is borrowed from a, and said so
    s = cost.share({cost.acct_id("b@y.org"): 1.0}, B["rates"])
    assert s["borrowed"] and s["pct"] == pytest.approx(1.0 / r["usd_per_pct"], rel=1e-3)


def test_calibrate_command_and_plan(world, capsys):
    b = cost.acct_id("b@y.org")
    assert cost.main(["calibrate", "--percent", "3", "--at", "2026-11-12T12:30:00+00:00", "--by", "t"]) == 0
    assert cost.main(["calibrate", "--account", b, "--plan", "max20", "--by", "t"]) == 0
    B = cost.build(None)
    assert B["rates"][b]["points"] == 1 and not B["rates"][b].get("usd_per_pct")
    s = cost.share({b: 11.0}, {})
    assert s and s["hi"] == pytest.approx(1.0) and s["lo"] == pytest.approx(11 / 26, abs=1e-3)


def test_a_refresh_is_its_own_cost_row(world):
    """R51: a refresh of an accepted unit (refresh_claimed -> refreshed) is costed apart from the unit's first read, kind 'refresh'."""
    book = Path(world) / "library" / "sources" / "bk"
    by = "claude subagent (sonnet, bk wave1 A)"
    with open(book / "harness-log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"event": "refresh_claimed", "unit": "u1", "at": "2026-11-12T10:41:00+00:00", "by": by}) + "\n")
        f.write(json.dumps({"event": "refreshed", "unit": "u1", "at": "2026-11-12T10:46:00+00:00", "by": by}) + "\n")
    sub = Path(world) / "projects" / "-home" / SESSION / "subagents" / "agent-a1.jsonl"
    with open(sub, "a", encoding="utf-8") as f:
        f.write(asst("m6", "2026-11-12T10:43:00Z", out=500))
    A = cost.attribute(cost.build(None))
    rows = [u for u in A["units"] if u["unit"] == "u1"]
    first = next(u for u in rows if not u.get("kind"))
    ref = next(u for u in rows if u.get("kind") == "refresh")
    assert first["status"] == "done" and ref["status"] == "refreshed" and ref["wall_s"] == 300 and ref["tokens"]["output"] == 500
    cost.write_costs(A["units"])
    out = [json.loads(l) for l in (book / "costs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted((r["unit"], r.get("kind") or "") for r in out) == [("u1", ""), ("u1", "refresh"), ("u2", "")]


def test_cached_json_hands_the_extractor_forward_slash_paths(tmp_path, monkeypatch):
    """glob gives backslash paths on Windows: `f.split("/sources/")` raised IndexError and `dig-a cost` died with a traceback."""
    f = tmp_path / "sources" / "b1" / "x.json"
    f.parent.mkdir(parents=True)
    f.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cost, "cache_dir", lambda: tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(cost.os.path, "getmtime", lambda p: 1.0)      # a backslash path is no file on POSIX: the test runs everywhere
    seen = []
    cost._cached_json([str(f).replace("/", "\\")], "t", lambda p: seen.append(p) or {"ok": 1})
    assert seen and "\\" not in seen[0] and "/sources/b1/" in seen[0]


def test_cost_help_is_cost_s_own(capsys):
    import pytest as _pytest
    from diga import cli as _cli
    with _pytest.raises(SystemExit) as e:
        _cli.main(["cost", "--help"])
    assert e.value.code == 0 and "usage: dig-a cost" in capsys.readouterr().out
