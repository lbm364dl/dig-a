from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

NAME = "agy"
AGENT = "diga-run"
RAW = "agy.jsonl"
FULL = "agy-full.jsonl"
STDIN = "stdin.jsonl"
TOOLS = {"Bash": ["run_command", "command_status"], "Read": ["view_file"], "Write": ["write_to_file"],
         "Edit": ["replace_file_content", "multi_replace_file_content"]}
AS_ONE = {"run_command": "Bash", "read_file": "Read", "view_file": "Read", "write_file": "Write", "write_to_file": "Write",
          "edit_file": "Edit", "replace_file_content": "Edit", "multi_replace_file_content": "Edit", "finish": "StructuredOutput"}
EDITS = ("write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content", "sed_file", "notebook_edit")
LOOKED = ("run_command", "read_file", "view_file")
WAITS = ("command_status", "manage_task")
PATH_KEYS = ("Path", "TargetFile", "AbsolutePath", "File", "path", "file_path", "NotebookPath", "notebook_path")
HIDDEN = {"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY", "AGY_ADC_AUTH"}
READER_KEY = "DIGA_GEMINI_KEY"
SRC = Path(__file__).resolve().parents[1]
IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|bmp|tiff?)$", re.I)
EXIT = re.compile(r"Command exited with code (-?\d+)")
WORDS = {"shell": "run_command", "read": "read_file",
         "start": "Your shell starts in your run folder (the program reads its own settings there): cd to the repository or use "
                  "absolute paths.",
         "denied": ""}


def exe(cfg: dict) -> str:
    x = os.environ.get("DIGA_AGY") or (cfg.get("run") or {}).get("agy", "agy")
    return shutil.which(x) or x


def deny_rules(cfg: dict) -> list[str]:
    out = []
    for d in (cfg.get("run") or {}).get("deny") or []:
        m = re.fullmatch(r"Bash\((.+?)(?::\*)?\)", d)
        if m:
            out.append(f"command({m.group(1)})")
        elif d in ("WebFetch", "WebSearch"):
            out += ["read_url(*)", "execute_url(*)"]
    return sorted(set(out), key=out.index) + ["mcp(*)"]


def tools(cfg: dict) -> list[str]:
    return [t for one in (cfg.get("run") or {}).get("tools") or [] for t in TOOLS.get(one, [])] + ["finish"]


def command(run: dict, cfg: dict, schema: dict, writable: list[str]) -> list[str]:
    cmd = [exe(cfg), "--input-format", "stream-json", "--output-format", "stream-json", "--print=",
           "--model", run["model"], "--agent", AGENT, "--dangerously-skip-permissions", "--disable-slash-commands",
           "--settings", json.dumps({"permissions": {"deny": deny_rules(cfg)}}, separators=(",", ":")),
           "--json-schema", json.dumps(schema, separators=(",", ":"))]
    if run.get("effort"):
        cmd += ["--effort", run["effort"]]
    for p in [str(run.get("root") or "")] + writable:
        if p and p != run["dir"]:
            cmd += ["--add-dir", p]
    return cmd


def reads_agents_md(run: dict, root: Path) -> bool:
    try:
        return (root / "AGENTS.md").is_file() and Path(run["dir"]).resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def hook_command(run_dir: str, python: str | None = None) -> str:
    return " ".join(shlex.quote(x) for x in ("env", f"PYTHONPATH={SRC}", python or sys.executable, "-m", "diga.agy", "hook", run_dir))


def hooks(run: dict) -> dict:
    h = [{"command": hook_command(run["dir"]), "timeout": 30}]
    match = list(EDITS) + (["finish"] if "stop" in (run.get("hooks") or []) else []) \
        + (list(LOOKED) if "looks" in (run.get("hooks") or []) else [])
    spec = {"PreToolUse": [{"matcher": "|".join(match), "hooks": h}]}
    if "stop" in (run.get("hooks") or []):
        spec["Stop"] = h
    return {"diga": spec}


def prepare(run: dict, cfg: dict, folder: Path, system: str) -> None:
    d = folder / ".agents"
    (d / "agents").mkdir(parents=True, exist_ok=True)
    head = ["---", f"name: {AGENT}", f"description: the agent of run {run['id']} of dig-a's harness", f"tools: [{', '.join(tools(cfg))}]",
            "mainAgent: true", "subagent: false", "commandExecutionPolicy: auto", "---", ""]
    (d / "agents" / f"{AGENT}.md").write_text("\n".join(head) + system, encoding="utf-8")
    (d / "hooks.json").write_text(json.dumps(hooks(run), indent=1), encoding="utf-8")


def env(run: dict, base: dict) -> dict:
    out = {k: v for k, v in base.items() if k not in HIDDEN}
    key = next((base[k] for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY") if base.get(k)), None)
    if key and not out.get(READER_KEY):
        out[READER_KEY] = key
    return out


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}Z"


def one_input(name: str, args: dict) -> dict:
    args = args or {}
    path = next((str(args[k]) for k in PATH_KEYS if args.get(k)), None)
    if name == "run_command":
        return {"command": args.get("CommandLine") or "", **({"cwd": args["Cwd"]} if args.get("Cwd") else {})}
    if name in ("read_file", "view_file"):
        out = {"file_path": path or ""}
        a, b = args.get("StartLine"), args.get("EndLine")
        if isinstance(a, int):
            out["offset"] = a
            if isinstance(b, int):
                out["limit"] = b - a + 1
        return out
    if name in ("write_file", "write_to_file"):
        return {"file_path": path or "", "content": args.get("Content") or args.get("CodeContent") or ""}
    if name in EDITS:
        return {"file_path": path or "", "old_string": args.get("Target") or "", "new_string": args.get("Replacement") or ""}
    return dict(args)


class Transcript:
    def __init__(self):
        self.session = None
        self.model = None
        self.msg = None
        self.requests = 0
        self.text: dict = {}
        self.open: dict = {}
        self.usage = {"input": 0, "cache_read": 0, "output": 0, "thinking": 0}
        self.outside: list = []

    def feed(self, ev: dict) -> list[dict]:
        at = ev.get("at") or stamp(time.time())
        kind = ev.get("event")
        if kind == "init":
            i = ev.get("init") or {}
            self.session, self.model = ev.get("conversation_id"), i.get("model")
            return [{"type": "system", "subtype": "init", "session_id": self.session, "model": self.model, "cwd": i.get("cwd"),
                     "agent": i.get("agent"), "permission_mode": i.get("permission_mode"), "timestamp": at}]
        if kind == "step_update":
            return self.step(ev.get("step_update") or {}, at)
        if kind == "result":
            return [self.result(ev.get("result") or {}, at)]
        return []

    def step(self, s: dict, at: str) -> list[dict]:
        n, state, typ = s.get("step_index"), s.get("state"), s.get("step_type")
        if typ == "agent_response":
            self.text[n] = self.text.get(n, "") + (s.get("text_delta") or "")
            if state != "DONE":
                return []
            u = s.get("usage") or {}
            self.requests += 1
            for k, src in (("input", "input_tokens"), ("cache_read", "cache_read_tokens"), ("output", "output_tokens"),
                           ("thinking", "thinking_tokens")):
                self.usage[k] += int(u.get(src) or 0)
            self.msg = f"agy-{n}"
            text = self.text.pop(n, "")
            return [self.said([{"type": "text", "text": text}] if text.strip() else [], at, {
                "input_tokens": int(u.get("input_tokens") or 0), "cache_read_input_tokens": int(u.get("cache_read_tokens") or 0),
                "output_tokens": int(u.get("output_tokens") or 0), "thinking_tokens": int(u.get("thinking_tokens") or 0)})]
        if typ not in ("tool", "subagent"):
            return []
        info = s.get("tool_info") or {}
        name = s.get("tool_name") or info.get("name") or "?"
        args = info.get("parameters") or {}
        out = []
        if n not in self.open:
            self.open[n] = f"agy-{(self.session or '')[:8]}-{n}"
            out.append(self.said([{"type": "tool_use", "id": self.open[n], "name": AS_ONE.get(name, name),
                                   "input": one_input(name, args)}], at))
        if state == "DONE" and name not in AS_ONE and name not in WAITS and name not in self.outside:
            self.outside.append(name)
        if state in ("DONE", "ERROR"):
            out.append({"type": "user", "timestamp": at, "session_id": self.session, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": self.open.pop(n), **self.outcome(name, args, info, state)}]}})
        return out

    def said(self, content: list, at: str, usage: dict | None = None) -> dict:
        m = {"id": self.msg or "agy-0", "model": self.model, "role": "assistant", "content": content}
        if usage is not None:
            m["usage"] = usage
        return {"type": "assistant", "timestamp": at, "session_id": self.session, "message": m}

    @staticmethod
    def outcome(name: str, args: dict, info: dict, state: str) -> dict:
        if state == "ERROR":
            e = info.get("error") or {}
            return {"content": [{"type": "text", "text": str(e.get("message") or e or "error")}], "is_error": True}
        text = info.get("output")
        path = one_input(name, args).get("file_path") or ""
        if text is None and name in ("read_file", "view_file") and IMAGE.search(path):
            return {"content": [{"type": "image", "source": {"type": "file", "path": path}}], "is_error": False}
        text = str(text or "")
        m = EXIT.search(text)
        return {"content": [{"type": "text", "text": text}], "is_error": bool(m and m.group(1) != "0")}

    def result(self, r: dict, at: str) -> dict:
        ok = r.get("status") == "SUCCESS"
        u = r.get("usage") or {}
        tot = {"input": int(u.get("input_tokens") or 0) or self.usage["input"],
               "cache_read": int(u.get("cache_read_tokens") or 0) or self.usage["cache_read"],
               "output": int(u.get("output_tokens") or 0) or self.usage["output"],
               "thinking": int(u.get("thinking_tokens") or 0) or self.usage["thinking"]}
        out = {"type": "result", "subtype": "success" if ok else "error", "is_error": not ok, "timestamp": at,
               "result": r.get("response") or r.get("error") or "", "session_id": r.get("conversation_id") or self.session,
               "num_turns": self.requests, "duration_ms": int(float(r.get("duration_seconds") or 0) * 1000),
               "usage": {"input_tokens": tot["input"], "cache_read_input_tokens": tot["cache_read"],
                         "output_tokens": tot["output"], "thinking_tokens": tot["thinking"]},
               "modelUsage": {self.model or "agy": {"inputTokens": tot["input"], "cacheReadInputTokens": tot["cache_read"],
                                                    "cacheCreationInputTokens": 0, "outputTokens": tot["output"]}},
               "total_cost_usd": None}
        if r.get("structured_output") is not None:
            out["structured_output"] = r["structured_output"]
        if not ok:
            out["api_error"] = r.get("error") or r.get("status")
        if r.get("finished_reason"):
            out["terminal_reason"] = r["finished_reason"]
        if self.outside:
            out["tools_outside"] = list(self.outside)
        return out


def convert(raw_lines) -> list[dict]:
    t = Transcript()
    out = []
    for line in raw_lines:
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        out += t.feed(ev)
    return out


def brain(conversation: str) -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "brain" / conversation / ".system_generated" / "logs" / "transcript_full.jsonl"


def full_calls(lines) -> dict:
    out = {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        for k, c in enumerate(e.get("tool_calls") or [], 1):
            if isinstance(e.get("step_index"), int):
                out[e["step_index"] + k] = c.get("args") or {}
    return out


def _cut(v) -> str:
    return str(v or "").rstrip("…")


def completed(ev: dict, calls: dict) -> dict:
    s = ev.get("step_update") or {}
    info = s.get("tool_info") or {}
    full = calls.get(s.get("step_index"))
    args = info.get("parameters")
    if s.get("step_type") != "tool" or not full or not isinstance(args, dict):
        return ev
    if any(isinstance(v, str) and not str(full.get(k, "")).startswith(_cut(v)) for k, v in args.items()):
        return ev
    return {**ev, "step_update": {**s, "tool_info": {**info, "parameters": {**args, **full}}}}


def complete(folder: Path) -> bool:
    raw = (folder / RAW).read_text(encoding="utf-8", errors="replace").splitlines() if (folder / RAW).is_file() else []
    cid = next((json.loads(x).get("conversation_id") for x in raw[:1] if x.startswith("{")), None)
    src = brain(cid) if cid else None
    if not src or not src.is_file():
        return False
    shutil.copyfile(src, folder / FULL)
    calls = full_calls((folder / FULL).read_text(encoding="utf-8", errors="replace").splitlines())
    evs = [completed(json.loads(x), calls) for x in raw if x.startswith("{")]
    with open(folder / "transcript.jsonl", "w", encoding="utf-8") as out:
        for x in convert(json.dumps(e, ensure_ascii=False) for e in evs):
            out.write(json.dumps(x, ensure_ascii=False) + "\n")
    return True


def _stop(p: subprocess.Popen, hard: bool) -> None:
    from .runner import _stop as stop
    stop(p, hard=hard)


def launch(cmd: list[str], prompt: str, env: dict, folder: Path, timeout: int) -> int:
    feed = folder / STDIN
    feed.write_text(json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n", encoding="utf-8")
    t = Transcript()
    with open(folder / RAW, "w", encoding="utf-8") as raw, open(folder / "transcript.jsonl", "w", encoding="utf-8") as out, \
            open(folder / "stderr.log", "w", encoding="utf-8") as err, open(feed, encoding="utf-8") as stdin:
        try:
            p = subprocess.Popen(cmd, cwd=str(folder), env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=err, text=True,
                                 encoding="utf-8", errors="replace", start_new_session=True)
        except OSError as e:
            err.write(f"could not start {cmd[0]}: {e}\n")
            return 127

        def pump():
            for line in p.stdout:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    raw.write(line + "\n")
                    continue
                ev["at"] = stamp(time.time())
                raw.write(json.dumps(ev, ensure_ascii=False) + "\n")
                raw.flush()
                for x in t.feed(ev):
                    out.write(json.dumps(x, ensure_ascii=False) + "\n")
                out.flush()
        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            err.write(f"stopped after {timeout} s (timeout_minutes)\n")
            _stop(p, hard=False)
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                _stop(p, hard=True)
            code = 124
        reader.join(timeout=30)
    complete(folder)
    return code


def quota(cfg: dict) -> dict | None:
    try:
        r = subprocess.run([exe(cfg), "-p=/usage", "--output-format", "json"], capture_output=True, text=True, timeout=90)
        data = json.loads(r.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    out = {}
    for g in ((data.get("command") or {}).get("data") or {}).get("groups") or []:
        for b in g.get("buckets") or []:
            if isinstance(b.get("remaining_fraction"), (int, float)):
                out[f"{g.get('name')} {b.get('window')}"] = round(float(b["remaining_fraction"]), 6)
    return out or None


def within(path: str, dirs: list[str]) -> bool:
    try:
        p = Path(path).expanduser().resolve()
    except OSError:
        return False
    for d in dirs:
        try:
            if p.is_relative_to(Path(d).resolve()):
                return True
        except OSError:
            continue
    return False


def on_hook(ev: dict, run_dir: str) -> dict:
    from . import unithooks
    ctx = unithooks.Context(run_dir)
    run, armed = ctx.run, ctx.run.get("hooks") or []
    if ev.get("hookEventName") == "Stop":
        why = unithooks.stop(ev, ctx) if "stop" in armed else None
        return {"decision": "continue", "reason": why} if why else {}
    call = ev.get("toolCall") or {}
    name, args = call.get("name") or "", call.get("args") or {}
    one = {"tool_name": AS_ONE.get(name, name), "tool_input": one_input(name, args), "cwd": ev.get("cwd")}
    why = None
    if name in EDITS:
        path = one["tool_input"].get("file_path") or ""
        inside = bool(path) and within(path if Path(path).is_absolute() else str(Path(ev.get("cwd") or run["dir"]) / path),
                                      run.get("writable") or [])
        ctx.note(hook="edits", did="let" if inside else "refused", tool=name, path=path)
        if not inside:
            why = (f"{path or 'a file this call does not name'} is outside what this run may edit: "
                   f"{', '.join(run.get('writable') or []) or 'nothing'}. A file of your own goes in your run folder {run['dir']}.")
    elif name == "finish" and "stop" in armed:
        why = unithooks.answer(one, ctx)
    elif name in LOOKED and "looks" in armed:
        why = unithooks.looks(one, ctx)
    return {"decision": "deny", "reason": why} if why else {"decision": "allow"}


def hook_main(argv: list[str], stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    run_dir = (argv + [""])[0]
    ev: dict = {}
    try:
        ev = json.loads(stdin.read() or "{}")
        reply = on_hook(ev, run_dir)
    except Exception as e:
        try:
            with (Path(run_dir) / "hooks.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": round(time.time(), 3), "hook": "agy", "did": "crashed",
                                     "error": f"{type(e).__name__}: {e}"[:500]}) + "\n")
        except OSError:
            print(f"dig-a agy hook crashed: {type(e).__name__}: {e}", file=sys.stderr)
        reply = {} if ev.get("hookEventName") == "Stop" else {
            "decision": "deny", "reason": f"dig-a's check of this call failed ({type(e).__name__}: {e}), so the call is refused. "
                                          "Try once more; if it fails again, say so in your report's harness: line."}
    stdout.write(json.dumps(reply, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    sys.exit(hook_main(args[1:]) if args[:1] == ["hook"] else 2)
