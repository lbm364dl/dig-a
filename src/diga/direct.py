"""Direct Anthropic-Messages agent loop for dig-a (no external CLI harness required).

Talks directly to a Messages-compatible endpoint (such as the local dig-a relay for the CSIC gateway) with
explicit thinking-budget control, parallel tool execution, and exact transcript.jsonl compatibility.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import io
import json
import os
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

from . import lib

WORDS = {"shell": "Bash", "read": "Read", "via": " (direct)", "start": "", "denied": (
    "- Commands matching the run's deny list (git commit/push/reset/checkout/stash/restore/clean, rm -rf) are refused.")}

_THINK_BUDGET = {"low": 1024, "medium": 2048, "high": 4096}
_IMG_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_MAX_OUT_CHARS = 24_000
_MAX_IMG_PX = 2048
_JPEG_MIN_BYTES = 400_000
_MAX_TURNS = 160
_KEEP_IMAGE_MSGS = 12
_KEEP_TEXT_MSGS = 8
_COMPACT_TEXT_LIMIT = 1600
_MUTATION_RX = re.compile(r"\bdig-a\s+(?:do|fix|confirm|decide|key|pin|structure|hold|flag|refs|cite|part|name|role|span|brace|limit|block|drop|adopt|import|map-add|map-set|looked|harness\s+(?:done|improve))\b")


def _safe_int(val, default: int) -> int:
    try:
        return int(val) if val is not None and str(val).strip() != "" else default
    except (TypeError, ValueError):
        return default


def _deny_patterns(cfg: dict) -> list[re.Pattern]:
    pats: list[re.Pattern] = []
    for item in (cfg.get("run") or {}).get("deny") or []:
        m = re.match(r"^Bash\((.+)\)$", str(item).strip())
        if not m:
            continue
        raw = m.group(1).rstrip(":*").strip()
        if raw:
            parts = raw.split()
            if len(parts) >= 2 and parts[0] == "git":
                pat = r"(?:^|[;&|\n`($]\s*)git(?:\s+-\S+(?:\s+\S+)?)*\s+" + r"\s+".join(re.escape(x) for x in parts[1:]) + r"(?:\s|$)"
            else:
                pat = r"(?:^|[;&|\n`($]\s*)" + re.escape(raw) + r"(?:\s|$)"
            pats.append(re.compile(pat))
    return pats


def _tool_defs(tools: list[str], schema: dict) -> list[dict]:
    defs: list[dict] = []
    if "Bash" in tools:
        defs.append({
            "name": "Bash",
            "description": "Execute a bash command in the workspace and return stdout/stderr and exit status.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute."},
                    "timeout": {"type": "integer", "description": "Optional timeout in seconds (default 180, max 3600)."},
                },
                "required": ["command"],
            },
        })
    if "Read" in tools:
        defs.append({
            "name": "Read",
            "description": "Read a local file (UTF-8 text or PNG/JPEG/WEBP image returned as vision input).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Absolute or workspace-relative file path."},
                    "offset": {"type": "integer", "description": "Optional 1-based starting line for text files."},
                    "limit": {"type": "integer", "description": "Optional maximum lines for text files."},
                },
                "required": ["file_path"],
            },
        })
    if "Edit" in tools:
        defs.append({
            "name": "Edit",
            "description": "Replace an exact string in a text file.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                },
                "required": ["file_path", "old_string", "new_string"],
            },
        })
    if "Write" in tools:
        defs.append({
            "name": "Write",
            "description": "Write full text contents to a file, creating parent directories if needed.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["file_path", "content"],
            },
        })
    defs.append({
        "name": "StructuredOutput",
        "description": "Submit the final structured result and finish this run.",
        "input_schema": schema,
    })
    return defs


def _truncate(text: str, limit: int = _MAX_OUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2 - 40
    return text[:half] + f"\n... ({len(text) - limit} chars omitted) ...\n" + text[-half:]


def _exec_bash(inp: dict, cwd: Path, env: dict, deny: list[re.Pattern]) -> tuple[str, bool]:
    cmd = str(inp.get("command") or "").strip()
    if not cmd:
        return "empty command", True
    for pat in deny:
        if pat.search(cmd):
            return f"Permission denied: command matches deny rule ({pat.pattern})", True
    raw_t = _safe_int(inp.get("timeout"), 180)
    timeout = min(3600, max(10, raw_t // 1000 if raw_t > 10000 else raw_t))
    try:
        p = subprocess.run(["bash", "-c", cmd], cwd=str(cwd), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
        out = _truncate(out.strip())
        if p.returncode != 0:
            return (out + f"\n(exit {p.returncode})").strip(), True
        return out or "(no output)", False
    except subprocess.TimeoutExpired:
        return f"command timed out after {timeout}s", True
    except OSError as e:
        return f"failed to run command: {e}", True


def _exec_read(inp: dict, cwd: Path) -> tuple[str | list[dict], bool]:
    raw = str(inp.get("file_path") or "").strip()
    if not raw:
        return "file_path is required", True
    p = Path(raw)
    if not p.is_absolute():
        p = cwd / p
    if not p.is_file():
        return f"file not found: {p}", True
    ext = p.suffix.lower()
    if ext in _IMG_EXTS:
        try:
            from PIL import Image
            raw_bytes = p.read_bytes()
            with Image.open(io.BytesIO(raw_bytes)) as im:
                needs_resize = max(im.size) > _MAX_IMG_PX
                use_jpeg = len(raw_bytes) > _JPEG_MIN_BYTES and max(im.size) > 1200
                if not needs_resize and not use_jpeg and ext == ".png":
                    data_bytes, mt = raw_bytes, "image/png"
                else:
                    im = im.convert("RGB")
                    if needs_resize:
                        scale = _MAX_IMG_PX / max(im.size)
                        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
                    buf = io.BytesIO()
                    if use_jpeg:
                        im.save(buf, format="JPEG", quality=85, optimize=True)
                        mt = "image/jpeg"
                    else:
                        im.save(buf, format="PNG", optimize=True)
                        mt = "image/png"
                    data_bytes = buf.getvalue()
            b64 = base64.b64encode(data_bytes).decode("ascii")
            return [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": b64}}], False
        except Exception as e:          # noqa: BLE001
            return f"could not read image {p}: {e}", True
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        return f"could not read {p}: {e}", True
    off = max(1, _safe_int(inp.get("offset"), 1))
    lim = min(600, max(1, _safe_int(inp.get("limit"), 300)))
    chunk = lines[off - 1:off - 1 + lim]
    numbered = "\n".join(f"{off + i}\t{ln}" for i, ln in enumerate(chunk))
    if off - 1 + lim < len(lines):
        numbered += f"\n... ({len(lines) - (off - 1 + lim)} more lines)"
    return _truncate(numbered), False


def _exec_edit(inp: dict, cwd: Path, writable_roots: list[Path]) -> tuple[str, bool]:
    raw = str(inp.get("file_path") or "").strip()
    p = Path(raw) if Path(raw).is_absolute() else cwd / raw
    rp = p.resolve()
    if not any(rp == r or r in rp.parents for r in writable_roots):
        return f"Permission denied: {p} is outside writable directories", True
    if not p.is_file():
        return f"file not found: {p}", True
    old_s, new_s = str(inp.get("old_string") or ""), str(inp.get("new_string") or "")
    txt = p.read_text(encoding="utf-8", errors="replace")
    if old_s not in txt:
        return "old_string not found in file", True
    p.write_text(txt.replace(old_s, new_s, 1), encoding="utf-8")
    return f"edited {p}", False


def _exec_write(inp: dict, cwd: Path, writable_roots: list[Path]) -> tuple[str, bool]:
    raw = str(inp.get("file_path") or "").strip()
    p = Path(raw) if Path(raw).is_absolute() else cwd / raw
    rp = p.resolve()
    if not any(rp == r or r in rp.parents for r in writable_roots):
        return f"Permission denied: {p} is outside writable directories", True
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(inp.get("content") or ""), encoding="utf-8")
    return f"wrote {p}", False


def _prune_old_images(messages: list[dict]) -> list[dict]:
    """Prune old base64 images and compact stale verbose text tool_results in outbound payloads."""
    img_cutoff = len(messages) - _KEEP_IMAGE_MSGS
    txt_cutoff = len(messages) - _KEEP_TEXT_MSGS
    if img_cutoff <= 0 and txt_cutoff <= 0:
        return messages
    out: list[dict] = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg.get("content"), list):
            out.append(msg)
            continue
        new_c = []
        changed = False
        for blk in msg["content"]:
            if isinstance(blk, dict) and blk.get("type") == "tool_result":
                c = blk.get("content")
                if idx < img_cutoff and isinstance(c, list) and any(isinstance(x, dict) and x.get("type") == "image" for x in c):
                    new_c.append({**blk, "content": "[image already viewed in an earlier turn; call Read again if needed]"})
                    changed = True
                    continue
                if idx < txt_cutoff and isinstance(c, str) and len(c) > _COMPACT_TEXT_LIMIT:
                    compacted = c[:800] + f"\n... (compacted from {len(c)} chars) ...\n" + c[-600:]
                    new_c.append({**blk, "content": compacted})
                    changed = True
                    continue
            new_c.append(blk)
        out.append({**msg, "content": new_c} if changed else msg)
    return out


def _post_messages(endpoint: str, api_key: str, headers_extra: dict[str, str], payload: dict, timeout_s: float) -> dict:
    from . import relay
    return relay.post_messages(endpoint, api_key, headers_extra, payload, timeout_s)


def env(run: dict, base: dict) -> dict:
    from . import relay
    out = dict(base)
    gw = run.get("gateway")
    ep = os.environ.get("DIGA_AGENT_ENDPOINT")
    if ep and urllib.parse.urlparse(ep).hostname in relay.gateway_hosts():
        raise lib.DigaError(f"DIGA_AGENT_ENDPOINT={ep} is the gateway itself: reach it through dig-a relay")
    if gw or (not ep and ("/" in str(run.get("model") or "") or run.get("model") in relay.settings().get("models", []))):
        ep = relay.url()
        out["DIGA_DIRECT_ENDPOINT"] = ep
        out["DIGA_DIRECT_KEY"] = "run:" + run["id"]
        out["DIGA_DIRECT_RUN"] = run["id"]
        if gw:
            cap = "; ".join(f"{k}={gw[k]}" for k in ("requests_per_minute", "tokens_per_minute") if gw.get(k))
            if cap:
                out["DIGA_DIRECT_CAP"] = cap
    elif ep:
        out["DIGA_DIRECT_ENDPOINT"] = ep
        out["DIGA_DIRECT_KEY"] = out.get("DIGA_AGENT_KEY") or out.get("ANTHROPIC_API_KEY") or "none"
    else:
        out["DIGA_DIRECT_ENDPOINT"] = "https://api.anthropic.com"
        out["DIGA_DIRECT_KEY"] = out.get("ANTHROPIC_API_KEY") or ""
    return out


def run_loop(system_text: str, prompt: str, schema: dict, model: str, effort: str | None, tools: list[str],
             cfg: dict, writable_dirs: list[str], child_env: dict, folder: Path, timeout_s: int) -> int:
    """Run the direct Messages agent loop and write a standard transcript.jsonl into `folder`."""
    from . import relay
    folder.mkdir(parents=True, exist_ok=True)
    tp = folder / "transcript.jsonl"
    err_log = folder / "stderr.log"
    cwd = Path(child_env.get("DIGA_ROOT") or Path.cwd())
    deny = _deny_patterns(cfg)
    wroots = [Path(p).resolve() for p in writable_dirs]
    tdefs = _tool_defs(tools, schema)

    endpoint = child_env.get("DIGA_DIRECT_ENDPOINT") or relay.url()
    api_key = child_env.get("DIGA_DIRECT_KEY") or "none"
    extra_hdrs: dict[str, str] = {}
    if child_env.get("DIGA_DIRECT_RUN"):
        extra_hdrs[relay.RUN_HEADER] = child_env["DIGA_DIRECT_RUN"]
    if child_env.get("DIGA_DIRECT_CAP"):
        extra_hdrs[relay.CAP_HEADER] = child_env["DIGA_DIRECT_CAP"]

    think_env = os.environ.get("DIGA_DIRECT_THINKING", "").strip().lower()
    if not think_env:
        cfg_think = str((cfg.get("direct") or {}).get("thinking") or "").strip().lower()
        think_env = cfg_think or "on"
    budget = _THINK_BUDGET.get(str(effort or "low").lower(), 1024)
    if think_env in ("0", "false", "off", "disabled"):
        thinking = {"type": "disabled"}
        max_tokens = 4096
    else:
        if think_env.isdigit():
            budget = int(think_env)
        thinking = {"type": "enabled", "budget_tokens": budget} if budget > 0 else {"type": "disabled"}
        max_tokens = max(12288, budget + 8192) if budget > 0 else 4096

    messages: list[dict] = [{"role": "user", "content": prompt}]
    tot_in = tot_out = tot_cw = tot_cr = 0
    turns = 0
    no_mut_turns = 0
    nudged_at = 0
    wrap_warned = False
    asked_structured = False
    structured = None
    is_error = False
    t0 = time.time()
    deadline = t0 + max(30, int(timeout_s))

    def _emit(obj: dict) -> None:
        with tp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")

    try:
        while turns < _MAX_TURNS and time.time() < deadline:
            turns += 1
            payload = {
                "model": model,
                "max_tokens": max_tokens,
                "system": [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
                "tools": tdefs,
                "thinking": thinking,
                "messages": _prune_old_images(messages),
            }
            resp = _post_messages(endpoint, api_key, extra_hdrs, payload, max(30.0, deadline - time.time()))
            content = resp.get("content") or []
            u = resp.get("usage") or {}
            tot_in += int(u.get("input_tokens") or 0)
            tot_out += int(u.get("output_tokens") or 0)
            tot_cw += int(u.get("cache_creation_input_tokens") or 0)
            tot_cr += int(u.get("cache_read_input_tokens") or 0)
            _emit({"type": "assistant", "message": {"role": "assistant", "model": model, "content": content, "usage": u}})

            # Keep non-thinking blocks in outbound history when signature is absent (some servers omit thinking signatures).
            hist_content = [b for b in content if b.get("type") != "thinking" or b.get("signature")]
            messages.append({"role": "assistant", "content": hist_content or content})

            uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if not uses:
                sr = resp.get("stop_reason")
                if sr == "max_tokens" and turns < _MAX_TURNS:
                    messages.append({"role": "user", "content": "Output was cut off at max_tokens. Continue concisely or call StructuredOutput."})
                    continue
                if sr in ("end_turn", "stop_sequence"):
                    txt = " ".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                    if turns < _MAX_TURNS and structured is None and not asked_structured:
                        asked_structured = True
                        messages.append({"role": "user", "content": "Call StructuredOutput with your final status and summary."})
                        continue
                    structured = {"status": "done", "summary": txt[:1200] or "completed", "harness": "nothing", "not_verified": ""}
                    break
                messages.append({"role": "user", "content": "Continue with your next tool call or call StructuredOutput."})
                continue

            results: list[dict] = []
            done_now = False
            read_idxs = [i for i, tu in enumerate(uses) if tu.get("name") == "Read"]
            read_results: dict[int, tuple[str | list[dict], bool]] = {}
            if len(read_idxs) > 1:
                with cf.ThreadPoolExecutor(max_workers=min(4, len(read_idxs))) as rex:
                    futs = {i: rex.submit(_exec_read, uses[i].get("input") or {}, cwd) for i in read_idxs}
                    for i, fut in futs.items():
                        read_results[i] = fut.result()
            turn_mutated = False
            for idx_tu, tu in enumerate(uses):
                name, tid, inp = tu.get("name"), tu.get("id"), tu.get("input") or {}
                if name == "StructuredOutput":
                    structured = dict(inp) if isinstance(inp, dict) else {"status": "done", "summary": str(inp)}
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": "Structured output recorded."})
                    done_now = True
                    turn_mutated = True
                elif name == "Bash":
                    if _MUTATION_RX.search(str(inp.get("command") or "")):
                        turn_mutated = True
                    res_c, err = _exec_bash(inp, cwd, child_env, deny)
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": res_c, "is_error": err})
                elif name == "Read":
                    res_c, err = read_results[idx_tu] if idx_tu in read_results else _exec_read(inp, cwd)
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": res_c, "is_error": err})
                elif name == "Edit":
                    turn_mutated = True
                    res_c, err = _exec_edit(inp, cwd, wroots)
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": res_c, "is_error": err})
                elif name == "Write":
                    turn_mutated = True
                    res_c, err = _exec_write(inp, cwd, wroots)
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": res_c, "is_error": err})
                else:
                    results.append({"type": "tool_result", "tool_use_id": tid, "content": f"unknown tool: {name}", "is_error": True})

            no_mut_turns = 0 if turn_mutated else no_mut_turns + 1
            if not done_now and not wrap_warned and (turns >= _MAX_TURNS - 4 or deadline - time.time() < 60):
                wrap_warned = True
                results.append({"type": "text", "text": (
                    "Budget limit almost reached: stop inspecting and call StructuredOutput with all findings/status now."
                )})
            elif not done_now and no_mut_turns >= 14 and turns - nudged_at >= 14:
                nudged_at = turns
                results.append({"type": "text", "text": (
                    "Progress check: you have spent many turns inspecting without applying any dig-a mutation or submitting output. "
                    "Stop re-cropping already-viewed sheets; batch all ready changes in one `dig-a do -q <<'EOF' ... EOF` call now "
                    "(or submit StructuredOutput if no changes are needed)."
                )})

            _emit({"type": "user", "message": {"role": "user", "content": results}})
            messages.append({"role": "user", "content": results})
            if done_now:
                break
    except Exception as e:          # noqa: BLE001
        is_error = True
        with err_log.open("a", encoding="utf-8") as fh:
            fh.write(f"direct loop error: {type(e).__name__}: {e}\n")

    dur_ms = int((time.time() - t0) * 1000)
    from . import cost as _cost
    usd = _cost.price_of(model, {"input": tot_in, "cache_write_5m": tot_cw, "cache_write_1h": 0,
                                 "cache_read": tot_cr, "output": tot_out}) or 0.0
    _emit({
        "type": "result",
        "subtype": "error" if is_error else "success",
        "is_error": is_error,
        "num_turns": turns,
        "duration_ms": dur_ms,
        "total_cost_usd": round(usd, 6),
        "usage": {
            "input_tokens": tot_in,
            "cache_creation_input_tokens": tot_cw,
            "cache_read_input_tokens": tot_cr,
            "output_tokens": tot_out,
        },
        "modelUsage": {
            model: {
                "inputTokens": tot_in,
                "cacheCreationInputTokens": tot_cw,
                "cacheReadInputTokens": tot_cr,
                "outputTokens": tot_out,
                "costUSD": round(usd, 6),
            }
        },
        "structured_output": structured,
    })
    return 1 if is_error else 0
