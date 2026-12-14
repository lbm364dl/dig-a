from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

DIGA = re.compile(r"(?:\bdig-a|\$\{?\w+\}?)\s+([a-z][a-z-]*)(?:\s+([a-z][a-z-]*))?|dig-a['\"],\s*['\"]([a-z][a-z-]*)")
HANDIN = re.compile(r"\bharness\s+done\b[^;&|\n]*")
DRY_REFUSED = re.compile(r"^\S+: hand-in would refuse it \(\d+\):$")
DRY_PASSED = re.compile(r"^\S+: hand-in would accept it now$")
REAL_REFUSED = re.compile(r"^dig-a: \S+ not accepted:$")
REAL_PASSED = re.compile(r"^\S+ accepted$")
HEREDOC = re.compile(r"cat\s*>\s*(\S+\.(?:py|sh))\s*<<-?\s*['\"]?(\w+)['\"]?\n(.*?)\n\2\b", re.S)
SCRIPT = re.compile(r"\.(?:py|sh)$")
LEADING_REF = re.compile(r"^(?:[\w.#-]+/p[\d#]+[^\s:]*|pdf [\d, -]+):?\s+")
UNIT_LINE = 240
KEY_TARGET = re.compile(r"^[^\s:]+/p\d+/[^\s:]+:")


def ranked(c: Counter) -> list[tuple[str, int]]:
    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))


def _commands() -> set[str]:
    import argparse
    from . import cli
    act = next(a for a in cli.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return set(act.choices)


def calls(text: str, commands: set[str]) -> Counter:
    out = Counter()
    for m in DIGA.finditer(text):
        name = m.group(1) or m.group(3)
        if name in commands:
            out[name + (" " + m.group(2) if name == "harness" and m.group(2) else "")] += 1
    return out


def check_of(text: str) -> str:
    s = LEADING_REF.sub("", text.strip(), count=1).split(" (", 1)[0]
    head, sep, _ = s.partition(": ")
    s = head if sep and len(re.findall(r"[A-Za-z]\w*", head)) >= 2 else s
    return re.sub(r"\d+", "#", s).strip(" #.")[:60]


def refusal_check(key: str) -> str:
    cmd, _, rest = key.partition(":")
    return cmd + ": " + check_of(KEY_TARGET.sub("", rest, count=1))


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(x.get("text", "") for x in content or [] if isinstance(x, dict) and x.get("type") == "text")


def _short(cmd: str) -> str:
    s = re.sub(r"^(?:\s*(?:cd \S+|[A-Z]\w*=\S+)\s*(?:;|&&)\s*)+", "", cmd)
    return " ".join(s.split())[:45]


def _picture(path: str) -> str:
    name = Path(path).name
    if name.startswith("cells_"):
        return "cells"
    if re.search(r"@\d+_0-0-1000-1000\.", name):
        return "page"
    return "crop" if re.match(r"p\d+@", name) else "other"


def _first_line(content: str) -> str:
    for line in content.splitlines():
        s = line.strip()
        if s and not s.startswith("#!") and not re.match(r"(?:import|from \S+ import|set -)\b", s):
            return s[:40]
    return ""


def handin_lists(text: str) -> list[list[str] | None]:
    out, cur, in_book_check = [], None, False
    for line in text.splitlines():
        s = line.rstrip()
        if DRY_PASSED.match(s) or REAL_PASSED.match(s):
            out.append(None)
            cur = None
        elif DRY_REFUSED.match(s) or REAL_REFUSED.match(s):
            cur, in_book_check = [], False
            out.append(cur)
        elif cur is not None and re.match(r"^  \S", s):
            check = check_of(s)
            if check == "check failed" or not in_book_check:
                cur.append(check)
            in_book_check = in_book_check or check == "check failed"
        elif cur is not None and in_book_check:
            continue
        else:
            cur = None
    return out


def _events(path: Path):
    if not path.is_file():
        return
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def facts(run: dict, commands: set[str]) -> dict:
    folder = Path(run.get("dir") or "")
    f = {"run": run.get("id"), "unit": run.get("unit"), "why": str(run.get("why") or run.get("status") or "?"),
         "cost": run.get("cost_usd") or 0, "minutes": round((run.get("seconds") or 0) / 60), "turns": run.get("turns") or 0,
         "hooks": run.get("hooks"), "hooks_did": run.get("hooks_did"), "pictures": Counter(), "dry": 0, "real": 0,
         "handin_checks": Counter(), "handin_refused": 0, "commands": Counter(), "scripts": {}, "outputs": [], "text_read": 0,
         "refusals": Counter(), "refusal_calls": defaultdict(set)}
    uses = {}
    for ev in _events(folder / "transcript.jsonl"):
        content = (ev.get("message") or {}).get("content") if isinstance(ev.get("message"), dict) else None
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            inp = b.get("input") or {}
            if b.get("type") == "tool_use":
                uses[b.get("id")] = b
                if b.get("name") == "Bash":
                    cmd = str(inp.get("command") or "")
                    f["commands"] += calls(cmd, commands)
                    for m in HANDIN.finditer(cmd):
                        if not re.search(r"\s(?:--help|-h)\b", m.group(0)):
                            f["dry" if "--dry-run" in m.group(0) else "real"] += 1
                    f["scripts"].update({Path(m.group(1)).name: m.group(3) for m in HEREDOC.finditer(cmd)})
                elif b.get("name") == "Write" and SCRIPT.search(str(inp.get("file_path") or "")):
                    f["scripts"][Path(inp["file_path"]).name] = str(inp.get("content") or "")
            elif b.get("type") == "tool_result":
                use = uses.get(b.get("tool_use_id")) or {}
                inp = use.get("input") or {}
                for x in b.get("content") if isinstance(b.get("content"), list) else []:
                    if isinstance(x, dict) and x.get("type") == "image":
                        f["pictures"][_picture(str(inp.get("file_path") or ""))] += 1
                text = _text(b.get("content"))
                f["text_read"] += len(text)
                bash = str(inp.get("command") or "") if use.get("name") == "Bash" else ""
                f["outputs"].append((len(text), _short(bash) if bash else f"{use.get('name')} {Path(str(inp.get('file_path') or '')).name}"))
                if HANDIN.search(bash):
                    for checks in handin_lists(text):
                        if checks is not None:
                            f["handin_refused"] += 1
                            f["handin_checks"].update(set(checks))
    f["outputs"] = sorted(f["outputs"], reverse=True)[:3]
    for e in _events(folder / "guide.jsonl"):
        if e.get("kind") == "refused" and e.get("key"):
            check = refusal_check(e["key"])
            f["refusals"][check] += 1
            f["refusal_calls"][check].add(e.get("sh"))
    return f


def _unit_line(f: dict) -> str:
    pics = f["pictures"]
    why = "accepted" if f["why"].startswith(("done", "refreshed")) else f["why"][:70]
    out = (f"{f['run']}: {why}; ${f['cost']:.1f}, {f['minutes']} min, {f['turns']} turns, {sum(pics.values())} pictures "
           f"({'/'.join(f'{v} {k}' for k, v in ranked(pics))}), "
           f"{sum(f['refusals'].values())} refusals; hand-in {f['dry']} dry/{f['real']} real")
    if f["handin_checks"]:
        k, n = ranked(f["handin_checks"])[0]
        out += f" ({f['handin_refused']} refused, {n}× {k[:35]})"
    if f["hooks"]:
        did = f["hooks_did"] or {}
        out += f"; hooks {','.join(f['hooks'])}: " + (", ".join(f"{k} {v}" for k, v in sorted(did.items())) or "did nothing")
    return out[:UNIT_LINE]


def _met(fs: list[dict], field: str, top: int) -> list[str]:
    units, total, shells = defaultdict(list), Counter(), Counter()
    for f in fs:
        for k, n in f[field].items():
            units[k].append(f["unit"])
            total[k] += n
            shells[k] += len(f["refusal_calls"].get(k) or ()) if field == "refusals" else n
    rows = sorted(units, key=lambda k: (-len(units[k]), -total[k], k))[:top]
    return [f"  {k}: {len(units[k])} units, {total[k]}×" + (f" in {shells[k]} calls" if shells[k] < total[k] else "") + " ("
            + "e.g. " + units[k][0] + ")" for k in rows]


def _scripts(fs: list[dict], commands: set[str], top: int) -> list[str]:
    groups = defaultdict(list)
    for f in fs:
        for name, content in f["scripts"].items():
            c = calls(content, commands)
            key = "calls " + ranked(c)[0][0] if c else re.sub(r"\d+[a-z]?(?=\.)", "#", name)
            groups[key].append((f["unit"], name, _first_line(content)))
    out = []
    for g in sorted(groups, key=lambda g: (-len({u for u, _, _ in groups[g]}), -len(groups[g]), g))[:top]:
        u, name, line = groups[g][0]
        out.append(f"  {g}: {len(groups[g])} in {len({x for x, _, _ in groups[g]})} units, e.g. {u} {name}: {line!r}")
    return out


def digest(runs: list[dict]) -> str:
    if not runs:
        return ""
    commands = _commands()
    fs = [facts(r, commands) for r in runs]
    cmds = sum((f["commands"] for f in fs), Counter())
    outs = sorted(((n, f["unit"], c) for f in fs for n, c in f["outputs"]), reverse=True)[:3]
    scripts = sum(len(f["scripts"]) for f in fs)
    return "\n".join([
        f"{len(fs)} unit runs, ${sum(f['cost'] for f in fs):.0f}, {sum(f['turns'] for f in fs)} turns, "
        f"{sum(sum(f['pictures'].values()) for f in fs)} pictures, {sum(f['text_read'] for f in fs) // 1000}k chars of tool output read, "
        f"{sum(f['dry'] for f in fs)} hand-in dry runs, {scripts} scripts "
        f"written; {sum(1 for f in fs if f['why'].startswith('done'))} accepted. Transcripts: library/runs/SLUG/RUN/transcript.jsonl.",
        "Refusals most units met (each run's guide.jsonl: command and the refusal's first line):"] + _met(fs, "refusals", 4) + [
        "Hand-in refused for (its lists in the transcripts, dry and real):"] + _met(fs, "handin_checks", 3) + [
        "dig-a commands run most: " + ", ".join(f"{k} {n}" for k, n in ranked(cmds)[:8]),
        "Scripts units wrote, by the dig-a command they call most, else by name:"] + _scripts(fs, commands, 4) + [
        "Largest outputs read: " + "; ".join(f"{n // 1000}k chars, {u}: {c}" for n, u, c in outs),
        "Per unit:"] + ["  " + _unit_line(f) for f in fs])


def since_step(slug: str) -> list[dict]:
    from . import harness as H, runner
    at = H.step_cut(slug)[0]
    return [r for r in runner.list_runs(slug, limit=10 ** 6) if r.get("kind") == "unit"
            and (r.get("started", "") > at or str(r.get("ended") or "") > at)]
