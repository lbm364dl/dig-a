from __future__ import annotations

import bisect
import contextlib
import datetime as dt
import io
import json
import os
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import cost, purpose
from .shellwords import simple_commands

THINK, WRITE = "model thinking", "model writing, or the service's latency"
READERS, FIND, SETTLE, STRUCT, ITEMS = "readers", "finding wrong cells", "settling cells", "structure", "items and names"
BOXES, MAKE_PICS, OPEN_PICS, CHECKS = "boxes and printed lines", "making pictures", "opening pictures", "checks and hand-in"
LISTS, HELP, BOOK, OWN = "listings and status", "help and docs", "the book's own scripts", "own scripts and files"
WAIT, SHELL, UNKNOWN, IDLE, NO_CMD = "waiting", "shell", "unknown", "nothing running", "requests with no command"
PLUMB, READS = "plumbing", "reads"

KINDS = [THINK, WRITE, READERS, FIND, SETTLE, STRUCT, ITEMS, BOXES, MAKE_PICS, OPEN_PICS, CHECKS, LISTS, HELP, BOOK, OWN, WAIT,
         SHELL, UNKNOWN, NO_CMD, IDLE]

FOR = {
    purpose.READ: READERS, purpose.DOUBT: FIND, purpose.SETTLE: SETTLE, purpose.STRUCTURE: STRUCT, purpose.MAP: ITEMS,
    purpose.PLACE: BOXES, purpose.SEE: LISTS, purpose.BOOK: LISTS, purpose.HAND_IN: CHECKS, purpose.PEOPLE: LISTS,
    purpose.RESULTS: LISTS, purpose.TOOL: LISTS, purpose.RETIRED: LISTS,
    "dig-a view": MAKE_PICS, "dig-a sheet": MAKE_PICS, "dig-a skim": MAKE_PICS, "dig-a check": CHECKS,
    "dig-a harness status": LISTS, "dig-a harness runs": LISTS, "dig-a harness refresh-list": LISTS, "dig-a harness next": LISTS,
    "dig-a harness brief": HELP,
    "--help": HELP,
    "book script": BOOK, "own script": OWN,
    ("read", "picture"): OPEN_PICS, ("read", "docs"): HELP, ("read", "run folder"): OWN, ("read", "spilled output"): LISTS,
    ("read", "book"): LISTS, ("read", "elsewhere"): OWN,
    "Write": OWN, "Edit": OWN, "MultiEdit": OWN, "NotebookEdit": OWN, "TodoWrite": OWN, "ToolSearch": HELP, "StructuredOutput": CHECKS, "manage_task": WAIT,
    "sleep": WAIT, "wait": PLUMB, "wait alone": WAIT, "pgrep": WAIT, "ps": WAIT, "watch": WAIT,
    **{p: READS for p in "cat head tail sed awk less more wc grep egrep rg ls find tree stat file du diff cmp jq nl column md5sum "
                         "sha1sum identify pdfinfo pdftotext strings od xxd sort uniq".split()},
    **{p: PLUMB for p in "cd echo printf true false : set unset source . shift return exit test [ [[ read trap pwd date basename "
                         "dirname mkdir touch rm cp mv chmod ln tee cut tr paste fold rev export local declare seq printenv "
                         "realpath readlink which type hash kill sync clear expr bc let break continue mktemp split".split()},
    "git": SHELL, "tar": SHELL, "gzip": SHELL, "zcat": SHELL, "convert": MAKE_PICS, "magick": MAKE_PICS, "pdftoppm": MAKE_PICS,
}

IMAGE = re.compile(r"\.(png|jpe?g|webp|gif|tiff?)$", re.I)
DOCS = re.compile(r"(^|/)(docs|src)/|AGENTS\.md|CLAUDE\.md|README|brief|prompt\.md|system\.md|harness\.toml|/method/|hint|\.py$")
BOOK_SCRIPT = re.compile(r"(?:^|/)sources/[^/\s]+/[^/\s]+\.py$")
REFUSED = re.compile(r"would refuse it|not accepted")
REFUSAL_LINE = re.compile(r"^dig-a(?: ([a-z][\w-]*))?: (?:error: )?(.+)$", re.M)
NOT_REFUSAL = re.compile(r"^none of the listed values fits\?|^what the units did is left out")
REFUSAL_KINDS = (
    ("missing flag", re.compile(r"^missing: |the following arguments are required|expected one argument|is required|needs --|^say what|^give ")),
    ("flag it does not have", re.compile(r"unrecognized arguments: .*--|has no --")),
    ("argument form", re.compile(r"unrecognized arguments|invalid (int|float) value|^argument [^:]+: '|in words|not a reading of|form")),
    ("closed list", re.compile(r"invalid choice|^unknown --[\w-]+ code")),
    ("no such thing", re.compile(r"no line |names no |has no (row|column|reading)|no column|no open issue|no doubt|no such|not a page of")),
)


def refusal_kind(msg: str) -> str:
    for k, rx in REFUSAL_KINDS:
        if rx.search(msg):
            return k
    return "a rule"


def refusal_counts(calls: list[dict], run_dir: str | None = None) -> Counter:
    logged = Counter()
    p = Path(run_dir) / "guide.jsonl" if run_dir else None
    if p and p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("kind") == "refusal":
                logged[refusal_kind(str(e.get("msg") or ""))] += 1
    seen = Counter()
    for c in calls:
        if c.get("tool") != "Bash":
            continue
        for m in REFUSAL_LINE.finditer(c.get("text") or ""):
            if not NOT_REFUSAL.search(m.group(2)):
                seen[refusal_kind(m.group(2))] += 1
    return logged if sum(logged.values()) >= sum(seen.values()) else seen
REF = re.compile(r"[a-z0-9-]+/p\d+(?:/\w+)?")
DIGA = re.compile(r"^(dig-a|diga)$")
PYTHON = re.compile(r"^python[\d.]*$")
PLACE_ORDER = ("docs", "run folder", "book", "spilled output", "picture", "elsewhere")


@dataclass
class Part:
    key: str
    kind: str
    changes: bool = False
    words: tuple = ()
    times: int = 1
    dig_a: bool = False
    background: bool = False
    quick: bool = False


_PARSER = None


def _parser():
    global _PARSER
    if _PARSER is None:
        from . import cli
        p = cli.parser()
        sub = next(a for a in p._actions if a.__class__.__name__ == "_SubParsersAction")
        _PARSER = (p, sub.choices)
    return _PARSER


def _place(path: str, run_id: str, run_dir: str) -> str:
    if IMAGE.search(path):
        return "picture"
    if "/tool-results/" in path:
        return "spilled output"
    if run_id and (run_id in path or (run_dir and path.startswith(run_dir))):
        return "run folder"
    if DOCS.search(path):
        return "docs"
    if "sources/" in path:
        return "book"
    return "elsewhere"


def _dig_a(args: list, times: int) -> Part:
    from . import runner
    p, choices = _parser()
    if any(a in ("--help", "-h") for a in args):
        return Part("--help", HELP, False, tuple(args), times, True)
    name = args[0] if args else ""
    if name not in choices:
        return Part(f"unknown: dig-a {name}".strip(), UNKNOWN, True, tuple(args), times)
    action = args[1] if name in ("harness", "project") and len(args) > 1 else None
    full = f"{name} {action}" if action else name
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            parsed = p.parse_args(args)
        changes = bool(runner.changes_book(parsed))
    except (SystemExit, Exception):
        parsed, changes = None, False
    could = name not in runner.READ_ONLY and not (name == "harness" and action in runner.HARNESS_FREE)
    key = full
    if could and not changes and parsed is not None:
        key += " --dry-run" if "--dry-run" in args else " (look only)"
    kind = FOR.get(f"dig-a {full}") or FOR.get(f"dig-a {name}") or FOR[purpose.group_of(choices[name].purpose)]
    return Part(key, kind, changes, tuple(args), times, True)


def _script(path: str, times: int, words) -> Part:
    if BOOK_SCRIPT.search(path):
        return Part("book " + os.path.basename(path), BOOK, True, tuple(words), times)
    return Part("own script", OWN, True, tuple(words), times)


def _reading(prog: str, args: list, times: int, run_id: str, run_dir: str) -> Part:
    places = {_place(a, run_id, run_dir) for a in args if not a.startswith("-") and ("/" in a or "." in a)}
    place = next((p for p in PLACE_ORDER if p in places), None)
    kind = FOR[("read", place)] if place else SHELL
    return Part(prog, SHELL if kind == OPEN_PICS else kind, False, (prog, *args), times, quick=True)


def _simple(cmd, run_id: str, run_dir: str) -> Part | None:
    part = _program(cmd, run_id, run_dir)
    if part is not None:
        part.background = cmd.background
    return part


def _program(cmd, run_id: str, run_dir: str) -> Part | None:
    w = cmd.words
    prog = os.path.basename(w[0])
    if DIGA.match(prog):
        return _dig_a(w[1:], cmd.times)
    if PYTHON.match(prog):
        rest = list(w[1:])
        while rest and rest[0] in ("-u", "-I", "-B", "-E", "-s", "-S", "-O", "-X", "-W"):
            rest = rest[2:] if rest[0] in ("-X", "-W") else rest[1:]
        if rest[:2] == ["-m", "diga"] or rest[:2] == ["-m", "diga.cli"]:
            return _dig_a(rest[2:], cmd.times)
        if rest and rest[0].endswith(".py"):
            return _script(rest[0], cmd.times, w)
        return Part("own script", OWN, True, tuple(w), cmd.times)
    if prog.endswith(".py"):
        return _script(w[0], cmd.times, w)
    if prog in ("bash", "sh", "zsh") or prog.endswith(".sh"):
        return Part("own script", OWN, True, tuple(w), cmd.times)
    kind = FOR.get(prog)
    if cmd.piped and kind in (READS, PLUMB, SHELL):
        return None
    if kind == PLUMB:
        return Part(prog, PLUMB, False, tuple(w), cmd.times)
    if kind == READS:
        return _reading(prog, w[1:], cmd.times, run_id, run_dir)
    if kind:
        return Part(prog, kind, False, tuple(w), cmd.times)
    return Part(f"unknown: {prog}", UNKNOWN, True, tuple(w), cmd.times)


def parts_of(tool: str, inp: dict, run_id: str = "", run_dir: str = "") -> list[Part]:
    if tool == "Bash":
        parts = [p for p in (_simple(c, run_id, run_dir) for c in simple_commands(inp.get("command", ""))) if p]
        real = [p for p in parts if p.kind != PLUMB]
        if real:
            return real
        key = parts[0].key if parts else "shell"
        return [Part(key, FOR.get(f"{key} alone", SHELL), False, parts[0].words if parts else ())]
    if tool == "Read":
        place = _place(inp.get("file_path", ""), run_id, run_dir)
        return [Part("opening a picture" if place == "picture" else f"Read ({place})", FOR[("read", place)])]
    if tool in ("Grep", "Glob"):
        place = _place(str(inp.get("path") or inp.get("pattern") or ""), run_id, run_dir)
        return [Part(tool, HELP if place == "docs" else SHELL)]
    kind = FOR.get(tool)
    if kind:
        return [Part(tool, kind, kind == OWN)]
    return [Part(f"unknown: {tool}", UNKNOWN, True)]


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _merge(iv):
    out = []
    for a, b in sorted(iv):
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _inside(merged, starts, a, b) -> float:
    if b <= a:
        return 0.0
    i = max(bisect.bisect_right(starts, a) - 1, 0)
    tot = 0.0
    while i < len(merged) and merged[i][0] < b:
        tot += max(0.0, min(b, merged[i][1]) - max(a, merged[i][0]))
        i += 1
    return tot


def _edge(src: dict) -> int:
    import base64
    import io
    try:
        from PIL import Image
        return max(Image.open(io.BytesIO(base64.b64decode(src.get("data") or ""))).size)
    except Exception:          # noqa: BLE001
        return 0


def _text(content):
    if isinstance(content, str):
        return content, 0, 0
    txt, imgs, edge = [], 0, 0
    for x in content or []:
        if x.get("type") == "text":
            txt.append(x.get("text", ""))
        elif x.get("type") == "image":
            imgs += 1
            edge = max(edge, _edge(x.get("source") or {}))
    return "\n".join(txt), imgs, edge


def _tokens(u: dict) -> dict:
    cw = int(u.get("cache_creation_input_tokens") or 0)
    split = u.get("cache_creation") or {}
    w1 = int(split.get("ephemeral_1h_input_tokens") or 0)
    w5 = int(split.get("ephemeral_5m_input_tokens") or 0) if split else cw
    return {"input": int(u.get("input_tokens") or 0), "cache_read": int(u.get("cache_read_input_tokens") or 0),
            "cache_write_5m": w5 if (w5 or w1) else cw, "cache_write_1h": w1, "output": 0}


def read_run(d: Path) -> dict:
    d = Path(d)
    run = json.loads((d / "run.json").read_text(encoding="utf-8"))
    rid, rdir = run.get("id", d.name), str(run.get("dir") or d)
    msgs, order, calls = {}, [], {}
    last_user = prev_last = None
    result = {}
    with open(d / "transcript.jsonl", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith('{"type":"system"') or not line.startswith("{"):
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("parent_tool_use_id"):
                continue
            typ = o.get("type")
            if typ == "result":
                result = o
                continue
            m = o.get("message") if isinstance(o.get("message"), dict) else None
            if not m or not o.get("timestamp") or typ not in ("assistant", "user"):
                continue
            t = _ts(o["timestamp"])
            content = m.get("content")
            if typ == "assistant":
                mid = m.get("id") or o.get("uuid")
                if mid not in msgs:
                    start = max([x for x in (last_user, prev_last) if x is not None], default=t)
                    msgs[mid] = {"start": min(start, t), "last": t, "think": 0.0, "model": m.get("model"), "usage": {}, "calls": []}
                    order.append(mid)
                g = msgs[mid]
                g["last"] = prev_last = t
                g["usage"] = m.get("usage") or g["usage"]
                blocks = content if isinstance(content, list) else []
                thought = False
                for b in blocks:
                    if b.get("type") == "thinking":
                        thought = True
                        g["think"] += (b.get("thinking_duration_ms") or o.get("thinking_duration_ms") or 0) / 1000
                    elif b.get("type") == "tool_use":
                        inp = b.get("input") or {}
                        calls[b["id"]] = {"id": b["id"], "tool": b.get("name"), "inp": inp, "msg": mid, "t0": t, "t1": None,
                                          "in_chars": len(json.dumps(inp)), "imgs": 0, "err": False, "text": ""}
                        g["calls"].append(b["id"])
                if not thought and o.get("thinking_duration_ms"):
                    g["think"] += o["thinking_duration_ms"] / 1000
            else:
                last_user = t
                for b in content if isinstance(content, list) else []:
                    if b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                        c = calls[b["tool_use_id"]]
                        txt, imgs, edge = _text(b.get("content"))
                        c.update(t1=t, imgs=imgs, edge=edge, err=bool(b.get("is_error")), text=txt[:20000])
    return {"run": run, "dir": rdir, "id": rid, "msgs": msgs, "order": order, "calls": calls, "result": result}


def measure(raw: dict) -> dict:
    run, msgs, order, calls = raw["run"], raw["msgs"], raw["order"], raw["calls"]
    t_start = _ts(run["started"])
    t_end = _ts(run["ended"]) if run.get("ended") else max([g["last"] for g in msgs.values()] + [t_start])
    model = _merge([(g["start"], g["last"]) for g in msgs.values()])
    think = _merge([(g["start"], min(g["start"] + g["think"], g["last"])) for g in msgs.values()])
    starts = [a for a, _ in model]
    evs = []
    for c in calls.values():
        c["t1"] = c["t1"] if c["t1"] is not None else c["t0"]
        evs += [(c["t0"], 1, c["id"]), (c["t1"], -1, c["id"])]
    evs.sort(key=lambda e: (e[0], -e[1]))
    wall, active, prev = Counter(), set(), t_start
    for t, step, cid in evs + [(t_end, 0, None)]:
        if active and t > prev:
            free = (t - prev) - _inside(model, starts, prev, t)
            for x in active:
                wall[x] += free / len(active)
        prev = max(prev, t)
        if step == 1:
            active.add(cid)
        elif step == -1:
            active.discard(cid)
    busy = _merge([tuple(x) for x in model] + [(c["t0"], c["t1"]) for c in calls.values()])
    model_s = sum(b - a for a, b in model)
    think_s = sum(b - a for a, b in think)
    out = []
    for mid in order:
        for cid in msgs[mid]["calls"]:
            c = calls[cid]
            c["wall"] = wall.get(cid, 0.0)
            c["dt"] = c["t1"] - c["t0"]
            c["parts"] = parts_of(c["tool"], c["inp"], raw["id"], raw["dir"])
            out.append(c)
    return {"total": t_end - t_start, "model": model_s, "thinking": think_s,
            "nothing": (t_end - t_start) - sum(b - a for a, b in busy), "calls": out}


def _load(p: Part) -> int:
    return 1 if p.background else p.times


def _alone(c) -> bool:
    return len(c["parts"]) == 1 and c["parts"][0].times == 1


def solo_runs(recs: list) -> dict:
    solo = defaultdict(list)
    for r in recs:
        for c in r["calls"]:
            if _alone(c):
                solo[c["parts"][0].key].append(c["dt"])
    return solo


def weights(recs: list, rounds: int = 30, prior_weight: float = 0.5) -> dict:
    solo, rows, quick = solo_runs(recs), [], set()
    for r in recs:
        for c in r["calls"]:
            n = Counter()
            for p in c["parts"]:
                n[p.key] += _load(p)
                if p.quick:
                    quick.add(p.key)
            rows.append((c["dt"], n))
    prior = {k: statistics.median(v) if len(v) >= 3 else (0.1 if k in quick else 1.0)
             for k in {k for _, n in rows for k in n} for v in [solo.get(k, [])]}
    W = dict(prior)
    by_key = defaultdict(list)
    for i, (_, n) in enumerate(rows):
        for k in n:
            by_key[k].append(i)
    pred = [sum(W[k] * x for k, x in n.items()) for _, n in rows]
    for _ in range(rounds):
        for k, idx in by_key.items():
            if k in quick or len(solo.get(k, [])) >= 3:
                continue
            num = prior_weight * prior[k]
            den = prior_weight
            for i in idx:
                x = rows[i][1][k]
                num += x * (rows[i][0] - pred[i] + x * W[k])
                den += x * x
            new = max(num / den, 0.02)
            for i in idx:
                pred[i] += rows[i][1][k] * (new - W[k])
            W[k] = new
    return W


def _split(c, W):
    w = [W.get(p.key, 1.0) * _load(p) for p in c["parts"]]
    s = sum(w) or 1.0
    return [(p, x / s) for p, x in zip(c["parts"], w)]


def _handin(c):
    p = next((p for p in c["parts"] if p.key.startswith("harness done")), None)
    if not p:
        return None
    dry = "--dry-run" in p.words
    refused = bool(REFUSED.search(c["text"]))
    items, on = [], False
    for line in c["text"].split("\n"):
        if REFUSED.search(line):
            on, items = True, []
            continue
        if on and re.match(r"^  \S", line):
            items.append(" ".join(line.split()))
    outcome = "refused" if refused else ("failed" if c["err"] else ("would accept" if dry else "accepted"))
    return {"dry": dry, "outcome": outcome, "items": items}


def _pages(slug: str) -> dict:
    from . import harness as H
    try:
        return {u["id"]: len(u.get("pages") or []) or None for u in H.load(slug).get("unit", [])}
    except Exception:
        return {}


def _unit_pages(slug: str, unit: str | None) -> set:
    from . import harness as H
    try:
        return {int(x) for u in H.load(slug).get("unit", []) if u["id"] == unit for x in u.get("pages") or []}
    except Exception:          # noqa: BLE001
        return set()


def figure_pictures(run_dir: str) -> int:
    """The pictures a run made of figures: a cell, a sheet of cells, or a close crop (200 dpi or more), from its guide.jsonl."""
    n = 0
    p = Path(run_dir) / "guide.jsonl"
    if not p.is_file():
        return 0
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("kind") != "picture":
            continue
        ref = str(e.get("ref") or "")
        n += bool(re.search(r"/p\d+/[^/]+/r\d+/", ref + "/") or "cells_" in str(e.get("path") or "") or (e.get("dpi") or 0) >= 200)
    return n


def corrections_of(run: dict) -> dict:
    """The figures a run corrected on its unit's pages, by what each rests on: looked (a --seen), reconciled (no look: another
    family's reading and a sum), other (no look and no reconcile: a vote, an older bulk settle)."""
    from .element import all_elements
    out = Counter()
    pages = _unit_pages(run.get("slug"), run.get("unit"))
    if not pages or not run.get("id"):
        return {}
    try:
        els = list(all_elements(run["slug"], pages=pages))
    except Exception:          # noqa: BLE001
        return {}
    for el in els:
        for e in el.events():
            if e.get("event") != "correct" or run["id"] not in str(e.get("by") or ""):
                continue
            basis = (e.get("evidence") or {}).get("basis") if isinstance(e.get("evidence"), dict) else None
            out["looked" if str(e.get("seen") or "").strip() else "reconciled" if basis == "reconciled" else "other"] += 1
    return dict(out)


def _price(model: str | None):
    return cost.PRICES.get(model or "")


def _short(item: str, slug: str) -> str:
    s = re.sub(rf"(?<![\w/-]){re.escape(slug)}/(?=p\d)", "", item) if slug else item
    return s if len(s) <= 120 else s[:119] + "…"


def summarise(raw: dict, m: dict, W: dict, pages: dict, measured: dict | None = None) -> dict:
    measured = measured or {}
    run = raw["run"]
    msgs = raw["msgs"]
    calls = m["calls"]
    models = Counter(g["model"] for g in msgs.values() if g.get("model") and _price(g["model"]))
    main_model = models.most_common(1)[0][0] if models else None
    gateway = bool(run.get("gateway"))
    priced = bool(main_model) and not gateway and any(_tokens(g["usage"])["cache_read"] or _tokens(g["usage"])["input"]
                                                       for g in msgs.values())
    mcost, ctx = {}, []
    for mid, g in msgs.items():
        tok = _tokens(g["usage"])
        ctx.append(tok["input"] + tok["cache_read"] + tok["cache_write_5m"] + tok["cache_write_1h"])
        mcost[mid] = (cost.price_of(g["model"], tok) or 0.0) if priced else 0.0
    out_usd = ((run.get("usage") or {}).get("output") or 0) * _price(main_model)["output"] / 1e6 if priced else 0.0
    per_call_out = out_usd / max(len(calls), 1)
    by_id = {c["id"]: c for c in calls}
    wall, usd, cmd_wall, cmd_uses, cmd_alone = Counter(), Counter(), Counter(), Counter(), Counter()
    unknown = Counter()
    chained = 0.0
    for c in calls:
        if len({p.key for p in c["parts"]}) == 1:
            cmd_alone[c["parts"][0].key] += c["wall"]
        else:
            chained += c["wall"]
        sib = msgs[c["msg"]]["calls"]
        share = c["in_chars"] / (sum(by_id[x]["in_chars"] for x in sib) or 1)
        for p, s in _split(c, W):
            wall[p.kind] += c["wall"] * s
            usd[p.kind] += (mcost[c["msg"]] * share + per_call_out) * s
            cmd_wall[p.key] += c["wall"] * s
            cmd_uses[p.key] += p.times
            if p.kind == UNKNOWN:
                unknown[p.key] += p.times
    for mid, g in msgs.items():
        if not g["calls"]:
            usd[NO_CMD] += mcost[mid]
    cmd_total = sum(c["wall"] for c in calls)
    wall[THINK] = m["thinking"]
    wall[WRITE] = m["model"] - m["thinking"]
    wall[IDLE] = m["nothing"]
    loose, seen_loose = 0, set()
    for c in sorted(calls, key=lambda c: c["t0"]):
        if any(p.changes and p.dig_a for p in c["parts"]) or c["tool"] in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            seen_loose = set()
            continue
        ks = frozenset(p.key for p in c["parts"] if p.dig_a)
        if c["tool"] != "Bash" or not ks:
            continue
        key = (ks, frozenset(r for p in c["parts"] if p.dig_a for w in p.words for r in REF.findall(w)))
        loose += key in seen_loose
        seen_loose.add(key)
    again, again_s, seen = 0, 0.0, set()
    for c in sorted(calls, key=lambda c: c["t0"]):
        if any(p.changes for p in c["parts"]):
            seen = set()
            continue
        if c["tool"] != "Bash" or not any(p.dig_a for p in c["parts"]):
            continue
        key = tuple(p.words for p in c["parts"])
        if key in seen:
            again += 1
            again_s += c["dt"]
        seen.add(key)
    hand = [h for h in (_handin(c) for c in calls) if h]
    refusals = [h for h in hand if h["outcome"] == "refused"]
    pics = sum(c["imgs"] for c in calls)
    only_pics = sum(1 for g in msgs.values() if g["calls"] and all(by_id[x]["parts"][0].kind == OPEN_PICS for x in g["calls"]))
    with_made = 0
    for g in msgs.values():
        made = False
        for x in g["calls"]:
            if x not in by_id:
                continue
            made = made or any(p.kind == MAKE_PICS for p in by_id[x]["parts"])
            with_made += made and by_id[x]["parts"][0].kind == OPEN_PICS
    n_pages = pages.get(run.get("unit"))
    total = m["total"]
    usd_run = (run.get("cost_usd") or 0.0) if priced else (0.0 if gateway else None)
    api = (raw["result"] or {}).get("duration_api_ms")
    return {
        "id": raw["id"], "unit": run.get("unit"), "kind": run.get("kind"), "model": run.get("model"),
        "program": run.get("program") or "claude", "tokens": run.get("usage"), "quota": (run.get("quota") or {}).get("used"),
        "accepted": run.get("exit") == 0, "why": run.get("why"), "pages": n_pages, "minutes": round(total / 60, 2),
        "usd": usd_run, "gateway": gateway, "priced": priced, "turns": run.get("turns"), "requests": len(msgs),
        "calls": len(calls), "pictures": pics, "largest_picture": max((c.get("edge") or 0 for c in calls), default=0),
        "usd_per_page": round(usd_run / n_pages, 4) if usd_run is not None and n_pages else None,
        "peak_context": max(ctx, default=0) if priced else None,
        "wall_min": {k: round(v / 60, 3) for k, v in wall.items() if v > 0},
        "usd_by": {k: round(v, 4) for k, v in usd.items() if v > 0} if priced else None,
        "commands": [{"key": k, "min": round(v / 60, 3), "alone_min": round(cmd_alone[k] / 60, 3), "uses": cmd_uses[k],
                      "s_per_use": round(W.get(k, 0.0), 1), "measured_from": measured.get(k)}
                     for k, v in cmd_wall.most_common()],
        "chained_share": round(chained / cmd_total, 3) if cmd_total else None,
        "again": again, "again_min": round(again_s / 60, 2), "again_same_pages": loose,
        "dry_runs": sum(h["dry"] for h in hand), "hand_ins": [h["outcome"] for h in hand if not h["dry"]],
        "last_refusal": [_short(x, run.get("slug")) for x in refusals[-1]["items"]] if refusals else None,
        "only_pictures": only_pics, "opened_where_made": with_made, "help": cmd_uses.get("--help", 0), "errors": sum(c["err"] for c in calls),
        "refused": dict(refusal_counts(calls, raw.get("dir"))), "usage_sheet": run.get("usage_sheet"),
        "unknown": dict(unknown), "model_vs_api": round(m["model"] / (api / 1000), 3) if api else None,
        "figure_pictures": figure_pictures(raw.get("dir") or ""), "corrections": corrections_of(run),
    }


def select(slug: str, wanted: list, runs_root: Path) -> list[Path]:
    base = runs_root / slug
    found = []
    for p in sorted(base.glob("*/run.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not r.get("ended") or not (p.parent / "transcript.jsonl").is_file():
            continue
        found.append((r, p.parent))
    if wanted:
        named = lambda r: any(r["id"] == w or (r.get("wave") == w) or (r["id"].startswith(w) and r.get("kind") == "unit")
                              for w in wanted)
        return [d for r, d in found if named(r)]
    units = [(r, d) for r, d in found if r.get("kind") == "unit"]
    if not units:
        return []
    last = max(units, key=lambda x: x[0].get("started", ""))[0]
    if last.get("wave"):
        return [d for r, d in units if r.get("wave") == last["wave"]]
    t = _ts(last["started"])
    return [d for r, d in units if 0 <= t - _ts(r["started"]) <= 600]


def _shown_px():
    try:
        from .runner import config
        return config().get("view", {}).get("shown_px")
    except Exception:          # noqa: BLE001
        return None


def _med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def by_sheet(rows: list) -> dict:
    out = {}
    for k, label in ((True, "with the usage sheet"), (False, "without it")):
        g = [r for r in rows if bool(r.get("usage_sheet")) == k]
        if g:
            out[label] = {"units": len(g), "refused": _med(sum((r.get("refused") or {}).values()) for r in g),
                          "help": _med(r["help"] for r in g)}
    return out


def wave(rows: list, W: dict, measured: dict | None = None) -> dict:
    measured = measured or {}
    n = len(rows)
    acc = [r for r in rows if r["accepted"]]
    priced = [r for r in rows if r["priced"]]
    known = [r for r in rows if r["usd"] is not None]
    acc_pages = sum(r["pages"] or 0 for r in acc)
    tot_usd = sum(r["usd"] for r in known)
    tot_min = sum(r["minutes"] for r in rows)
    kinds = {}
    for k in KINDS:
        v = [r["wall_min"].get(k, 0.0) for r in rows]
        u = [(r["usd_by"] or {}).get(k, 0.0) for r in priced]
        if sum(v) < 0.05 and sum(u) < 0.05:
            continue
        kinds[k] = {"min_per_unit": _med(v), "min_per_page": _med(r["wall_min"].get(k, 0.0) / r["pages"] for r in rows if r["pages"]),
                    "share": sum(v) / tot_min if tot_min else 0, "usd_per_unit": _med(u) if priced and k not in (THINK, WRITE, IDLE) else None}
    cw, cu, ca = Counter(), Counter(), Counter()
    for r in rows:
        for c in r["commands"]:
            cw[c["key"]] += c["min"]
            cu[c["key"]] += c["uses"]
            ca[c["key"]] += c["alone_min"]
    machine = [{"key": k, "min_per_unit": v / n, "alone_per_unit": ca[k] / n, "uses_per_unit": cu[k] / n, "s_per_use": W.get(k),
                "measured_from": measured.get(k)}
               for k, v in cw.most_common() if k not in ("opening a picture",) and not k.startswith("unknown")][:10]
    unknown = Counter()
    for r in rows:
        unknown.update(r["unknown"])
    habits = {"requests": _med(r["requests"] for r in rows), "only_pictures": _med(r["only_pictures"] for r in rows),
              "opened_where_made": _med(r.get("opened_where_made") for r in rows),
              "again": _med(r["again"] for r in rows), "again_same_pages": _med(r["again_same_pages"] for r in rows), "help": _med(r["help"] for r in rows),
              "dry_runs": _med(r["dry_runs"] for r in rows), "errors": _med(r["errors"] for r in rows),
              "refused": _med(sum((r.get("refused") or {}).values()) for r in rows),
              "figure_pictures": _med(r.get("figure_pictures") or 0 for r in rows),
              "fixes_looked": _med((r.get("corrections") or {}).get("looked", 0) for r in rows),
              "fixes_reconciled": _med((r.get("corrections") or {}).get("reconciled", 0) for r in rows),
              "refused_total": sum(sum((r.get("refused") or {}).values()) for r in rows),
              "errors_total": sum(r["errors"] for r in rows),
              "refused_by": dict(sum((Counter(r.get("refused") or {}) for r in rows), Counter()).most_common()),
              "by_sheet": by_sheet(rows)}
    return {"runs": n, "accepted": len(acc), "gateway_runs": sum(r["gateway"] for r in rows), "unpriced": n - len(known),
            "minutes": _med(r["minutes"] for r in rows), "usd": _med(r["usd"] for r in known), "turns": _med(r["turns"] for r in rows),
            "pictures": _med(r["pictures"] for r in rows),
            "largest_picture": max((r.get("largest_picture") or 0 for r in rows), default=0),
            "min_per_page": _med(r["minutes"] / r["pages"] for r in rows if r["pages"]),
            "usd_per_page": _med(r["usd_per_page"] for r in known),
            "usd_total": tot_usd, "usd_per_accepted_page": tot_usd / acc_pages if acc_pages and known else None,
            "min_per_accepted_page": tot_min / acc_pages if acc_pages else None,
            "kinds": kinds, "machine": machine, "habits": habits, "unknown": dict(unknown.most_common()),
            "model_vs_api": _med(r["model_vs_api"] for r in rows),
            "chained_share": (sum(r["chained_share"] * sum(c["min"] for c in r["commands"]) for r in rows if r["chained_share"] is not None)
                              / (sum(sum(c["min"] for c in r["commands"]) for r in rows) or 1))}


def build(dirs: list) -> dict:
    raws = [read_run(d) for d in dirs]
    ms = [measure(r) for r in raws]
    W = weights(ms)
    measured = {k: len(v) for k, v in solo_runs(ms).items() if len(v) >= 3}
    page_cache: dict = {}
    rows = []
    for raw, m in zip(raws, ms):
        slug = raw["run"].get("slug")
        if slug not in page_cache:
            page_cache[slug] = _pages(slug) if slug else {}
        rows.append(summarise(raw, m, W, page_cache[slug], measured))
    return {"runs": rows, "set": wave(rows, W, measured) if rows else None}


def _money(x):
    return "-" if x is None else f"${x:.2f}"


def _num(x, f="{:.1f}"):
    return "-" if x is None else f.format(x)


def _dollars(r) -> str:
    if r["gateway"]:
        return "$0 (gateway)"
    if r.get("program", "claude") != "claude" and r["usd"] is None:
        return f"no dollar price ({r['program']} subscription)"
    return _money(r["usd"]) if r["usd"] is not None else "$ not known"


def _how(c) -> str:
    return f"measured: median of {c['measured_from']} runs alone" if c["measured_from"] else "estimated from chained calls"


def _chained(share) -> str:
    return "" if share is None else (f" ({share * 100:.0f}% of command time is in chained calls, shared out among their parts "
                                     "by an estimate)")


def lines(rep: dict) -> list[str]:
    out = []
    for r in rep["runs"]:
        pg = f"{r['pages']} pages" if r["pages"] else "pages not known"
        head = [pg, "accepted" if r["accepted"] else "NOT accepted", f"{r['minutes']:.0f} min", _dollars(r), f"{r['turns']} turns",
                f"{r['pictures']} pictures"]
        if r["usd_per_page"] is not None and not r["gateway"]:
            head.append(f"{_money(r['usd_per_page'])} a page")
        head.append(f"context up to {r['peak_context'] / 1e3:.0f}k tokens" if r["peak_context"] else "context not recorded")
        out += ["", f"{r['unit']}  (run {r['id']})", "  " + "  ".join(head)]
        wl = sorted(((k, v) for k, v in r["wall_min"].items() if v >= 0.5), key=lambda x: -x[1])
        out.append("  minutes   " + " · ".join(f"{k} {v:.1f}" for k, v in wl) + _chained(r["chained_share"]))
        top = [c for c in r["commands"] if c["min"] >= 0.2][:5]
        out.append("  slowest   " + (" · ".join(f"{c['key']} {c['min']:.1f} min, {c['alone_min']:.1f} of it alone ({c['uses']} uses, "
                                                f"{c['s_per_use']:.0f} s a use, {_how(c)})"
                                                for c in top) or "no command held the clock for long"))
        out.append(f"  repeats   exactly the same look-only command again, nothing changed in between: {r['again']} "
                   f"({r['again_min']:.1f} min); the same look-only command on the same pages, other options allowed: "
                   f"{r['again_same_pages']}")
        cr = r.get("corrections") or {}
        out.append(f"  reconcile {r.get('figure_pictures', 0)} pictures of figures (a cell, a sheet of cells, a crop at 200 dpi or more); "
                   f"corrections: {cr.get('looked', 0)} after a look, {cr.get('reconciled', 0)} reconciled with no look, "
                   f"{cr.get('other', 0)} other with no look")
        hi = ", ".join(r["hand_ins"]) or "none"
        out.append(f"  hand-in   {r['dry_runs']} dry runs; real attempts: {hi}")
        if r["last_refusal"] is not None:
            its = r["last_refusal"]
            out.append("            the last refusal named: " + ("; ".join(its[:3]) + (f"; and {len(its) - 3} more" if len(its) > 3 else "")
                                                                  if its else "nothing listed"))
        if r["gateway"]:
            out.append("  dollars   none: the run was on the gateway, which costs nothing; its transcript records no token use, "
                       "so there is no split of dollars and no context size")
        elif r.get("program", "claude") != "claude" and r["usd"] is None:
            tk, q = r.get("tokens") or {}, r.get("quota") or {}
            out.append(f"  dollars   none: the run was on the {r['program']} subscription, which has no dollar price; tokens in "
                       f"{tk.get('input', 0)} (+{tk.get('cache_read', 0)} cache read), out {tk.get('output', 0)}; quota used: "
                       + (", ".join(f"{k} {v * 100:.2f}%" for k, v in q.items() if v) or "not measured"))
        elif r["usd_by"] is None:
            out.append(f"  dollars   not known: no price for the model {r['model']}")
        else:
            ub = sorted(r["usd_by"].items(), key=lambda x: -x[1])[:6]
            out.append("  dollars   " + " · ".join(f"{k} {v:.2f}" for k, v in ub)
                       + " (estimate: each request's cost is shared among its commands by their size, its writing evenly)")
        if r["unknown"]:
            out.append("  unknown   " + ", ".join(f"{k[9:]} ({n})" for k, n in r["unknown"].items()))
    s = rep["set"]
    if not s:
        return out
    out += ["", f"ALL {s['runs']} RUNS: {s['accepted']} accepted"
            + (f"; {s['gateway_runs']} on the gateway (counted at $0)" if s["gateway_runs"] else "")]
    money = (lambda x: "$0 (gateway)") if s["gateway_runs"] == s["runs"] else _money
    out.append(f"  a unit (median): {_num(s['minutes'], '{:.0f}')} min, {money(s['usd'])}, {_num(s['turns'], '{:.0f}')} turns, "
               f"{_num(s['pictures'], '{:.0f}')} pictures; a page: {_num(s['min_per_page'])} min, {money(s['usd_per_page'])}")
    if s["largest_picture"]:
        out.append(f"  the largest picture an agent received: {s['largest_picture']} px on its long side (dig-a view fits pictures to "
                   f"[view] shown_px = {_shown_px()} in harness-run.toml)")
    out.append(f"  per ACCEPTED page, refused units' cost included: {money(s['usd_per_accepted_page'])}, "
               f"{_num(s['min_per_accepted_page'])} min (total {money(s['usd_total'])})")
    if s["chained_share"]:
        out.append(f"  {s['chained_share'] * 100:.0f}% of command time is in chained calls: how it is shared among their parts is "
                   "an estimate, and so is each request's cost shared among its commands")
    if s["model_vs_api"]:
        out.append(f"  the model's minutes against the service's own timer: {s['model_vs_api']:.2f}")
    out += ["", f"  {'where the minutes went':40}{'min a unit':>11}{'min a page':>11}{'share':>7}{'$ a unit':>10}"]
    for k, v in s["kinds"].items():
        out.append(f"  {k:40}{_num(v['min_per_unit']):>11}{_num(v['min_per_page'], '{:.2f}'):>11}{v['share'] * 100:6.0f}%"
                   f"{_num(v['usd_per_unit'], '{:.2f}'):>10}")
    out += ["", f"  {'commands to make faster':40}{'min a unit':>11}{'of it alone':>12}{'uses a unit':>12}{'s a use':>10}  how known"]
    for c in s["machine"]:
        out.append(f"  {c['key'][:40]:40}{c['min_per_unit']:11.1f}{c['alone_per_unit']:12.1f}{c['uses_per_unit']:12.1f}"
                   f"{_num(c['s_per_use']):>10}  {_how(c)}")
    h = s["habits"]
    out += ["", "  agent habits that cost turns (a unit, median)",
            f"    {_num(h['requests'], '{:.0f}'):>5}  requests to the model",
            f"    {_num(h['only_pictures'], '{:.0f}'):>5}  requests that only open a picture",
            f"    {_num(h['opened_where_made'], '{:.0f}'):>5}  pictures opened in the request that made them (dig-a view --out)",
            f"    {_num(h['again'], '{:.0f}'):>5}  exactly the same look-only command again, nothing changed in between",
            f"    {_num(h['again_same_pages'], '{:.0f}'):>5}  the same look-only command on the same pages, other options allowed",
            f"    {_num(h['help'], '{:.0f}'):>5}  --help",
            f"    {_num(h['dry_runs'], '{:.0f}'):>5}  hand-in dry runs",
            f"    {_num(h.get('figure_pictures'), '{:.0f}'):>5}  pictures of figures (a cell, a sheet of cells, a crop at 200 dpi or more)",
            f"    {_num(h.get('fixes_looked'), '{:.0f}'):>5}  corrections after a look; {_num(h.get('fixes_reconciled'), '{:.0f}')} reconciled "
            "with no look (dig-a reconcile)",
            f"    {_num(h['errors'], '{:.0f}'):>5}  calls that ended in error (the last command of a chain decides it)",
            f"    {_num(h.get('refused'), '{:.0f}'):>5}  refused attempts (every refusal line dig-a printed, or the run's guide.jsonl): "
            f"{h.get('refused_total', 0)} in the set against {h.get('errors_total', 0)} calls in error"
            + ("; " + ", ".join(f"{k} {n}" for k, n in (h.get("refused_by") or {}).items()) if h.get("refused_by") else "")]
    out += [f"    usage sheet (R23, [usage] sheet): {k}: {v['units']} units, refused attempts {_num(v['refused'], '{:.0f}')} a unit, "
            f"--help {_num(v['help'], '{:.0f}')} a unit" for k, v in (h.get("by_sheet") or {}).items()]
    if s["unknown"]:
        out += ["", "  commands not known to this count (classed as unknown): "
                + ", ".join(f"{k[9:]} ({n})" for k, n in list(s["unknown"].items())[:12])]
    return out


def show(slug: str, wanted: list, as_json: bool = False, say=print) -> int:
    from . import runner
    dirs = select(slug, wanted, runner.runs_root())
    if not dirs:
        say(f"no ended unit runs of {slug} match {' '.join(wanted) if wanted else 'the last wave'}")
        return 0
    rep = build(dirs)
    if as_json:
        say(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0
    say(f"{slug}: where the time and the money of {len(dirs)} unit runs went. Minutes: what was running at each moment; the model "
        "comes first, commands running at once share the moment, a chained command is shared among its parts by what each "
        "takes alone where that was measured, and by an estimate fitted from the chained calls where it was not.")
    for line in lines(rep):
        say(line)
    from . import reconcile
    say("")
    say("  reconciled: " + reconcile.audit_words(reconcile.audit(slug)))
    return 0
