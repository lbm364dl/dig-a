from __future__ import annotations

import json
import re
import shlex
import sys
import time
from pathlib import Path

NAMES = ("stop", "looks")
LOG = "hooks.jsonl"
GUIDE = "guide.jsonl"
REFUSALS_IN_A_ROW = 2
REFUSALS_IN_RUN = 6
WHOLE_FILE_BYTES = 16_000
LINES_SHOWN = 60
HANDED_IN = ("done", "trial_passed")
HAND_IN_TRIES = ("done", "rejected", "trial_passed", "trial_rejected")
GIVEN_BACK = ("stuck", "refused")

IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|bmp|tiff?)$", re.I)
CROP = re.compile(r"^p(\d+)@\d+(?:_(\d+)-(\d+)-(\d+)-(\d+))?(.*)\.png$")
DIGA = re.compile(r"^(?:dig-a|diga)$")
SEPARATORS = {";", "&&", "||", "|", "&", "|&"}
PRINTERS = {"cat", "less", "more", "bat", "batcat", "tac", "nl", "head", "tail"}
PREFIXES = {"sudo", "env", "time", "command", "nice", "nohup"}
VALUED = {"--list": 1, "--cols": 1, "--box": 4, "--dpi": 1, "--pad": 1, "--rotate": 1, "--reader": 1, "--parallel": 1, "--max": 1}


class Context:
    def __init__(self, run_dir):
        self.dir = Path(run_dir)
        self.run = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.home = self.dir.parents[2]

    def harness_log(self) -> Path:
        return self.home / "sources" / self.run["slug"] / "harness-log.jsonl"

    def own_events(self) -> list[dict]:
        return [e for e in _jsonl(self.harness_log()) if e.get("run") == self.run["id"]]

    def guide(self, kind: str) -> list[dict]:
        return [e for e in _jsonl(self.dir / GUIDE) if e.get("kind") == kind]

    def notes(self, hook: str, did: str | None = None) -> list[dict]:
        return [e for e in _jsonl(self.dir / LOG) if e.get("hook") == hook and (did is None or e.get("did") == did)]

    def note(self, **f) -> None:
        with (self.dir / LOG).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": round(time.time(), 3), **f}, ensure_ascii=False) + "\n")


def _jsonl(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def settings(names, run_dir, python: str | None = None) -> dict:
    def hook(name):
        cmd = " ".join(shlex.quote(x) for x in (python or sys.executable, "-m", "diga.unithooks", name, str(run_dir)))
        return [{"type": "command", "command": cmd, "timeout": 30}]
    pre, stop = [], []
    if "stop" in names:
        pre.append({"matcher": "StructuredOutput", "hooks": hook("answer")})
        stop.append({"hooks": hook("stop")})
    if "looks" in names:
        pre.append({"matcher": "Read|Bash", "hooks": hook("looks")})
    return {"hooks": {k: v for k, v in (("PreToolUse", pre), ("Stop", stop)) if v}}


def chosen(spec) -> list[str]:
    asked = [x for x in re.split(r"[,\s]+", spec) if x] if isinstance(spec, str) else list(spec or [])
    asked = [x for x in asked if x not in ("none", "off")]
    bad = [x for x in asked if x not in NAMES]
    if bad:
        raise ValueError(f"no unit hook {', '.join(bad)}: the hooks are {', '.join(NAMES)} (or none)")
    return [n for n in NAMES if n in asked]


def summary(run_dir) -> dict:
    out: dict = {}
    for e in _jsonl(Path(run_dir) / LOG):
        key = f"{e.get('hook')} {e.get('did')}" + (f" {e['kind']}" if e.get("kind") else "")
        out[key] = out.get(key, 0) + 1
    return out


def owed(ctx: Context) -> str | None:
    evs = ctx.own_events()
    if any(e.get("event") in HANDED_IN for e in evs) or any(e.get("event") == "released" for e in evs):
        return None
    if ctx.notes("stop", "given back"):
        return None
    run = ctx.run
    rej = [e for e in evs if e.get("event") in ("rejected", "trial_rejected")]
    return (f"Unit {run['unit']} of {run['slug']} is neither handed in nor given back.\n"
            f"  hand it in: dig-a harness done {run['slug']} {run['unit']} --report {ctx.dir}/report.md "
            f"(with --dry-run first, it lists what hand-in still needs, with the command for each)\n"
            f"  or, if you cannot finish it, give it back: your final answer with status \"stuck\" (\"refused\" when hand-in "
            f"refused you and you could not fix what it said), and in summary what stops you and what is left"
            + (f"\n  hand-in's last refusal in this run: {str(rej[-1].get('why') or '')[:400]}" if rej else ""))


def _refuse_stop(ctx: Context, said: str, text: str) -> str | None:
    tries = sum(1 for e in ctx.own_events() if e.get("event") in HAND_IN_TRIES)
    before = ctx.notes("stop", "refused")
    in_a_row = sum(1 for e in before if e.get("tries") == tries)
    if in_a_row >= REFUSALS_IN_A_ROW or len(before) >= REFUSALS_IN_RUN:
        ctx.note(hook="stop", did="let go", at=said, in_a_row=in_a_row, refusals=len(before), owed=text[:300])
        return None
    ctx.note(hook="stop", did="refused", at=said, tries=tries)
    return text


def answer(event: dict, ctx: Context) -> str | None:
    if ctx.run.get("kind") != "unit":
        return None
    ans = event.get("tool_input") or {}
    status, why = str(ans.get("status") or ""), str(ans.get("summary") or "").strip()
    if status in GIVEN_BACK:
        if why:
            ctx.note(hook="stop", did="given back", status=status, summary=why[:500])
            return None
        return _refuse_stop(ctx, "answer", f"Status \"{status}\" gives the unit back: say in summary what stops you and what is left.")
    if status == "done":
        rest = owed(ctx)
        if rest:
            return _refuse_stop(ctx, "answer", "Status \"done\", but `dig-a harness done` has not gone through in this run.\n" + rest)
    return None


def stop(event: dict, ctx: Context) -> str | None:
    if ctx.run.get("kind") != "unit":
        return None
    rest = owed(ctx)
    return _refuse_stop(ctx, "stop", rest) if rest else None


def looks(event: dict, ctx: Context) -> str | None:
    inp = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or ".")
    if event.get("tool_name") == "Read":
        path = str(inp.get("file_path") or "")
        if IMAGE.search(path):
            return picture(path, ctx)
        limit = inp.get("limit")
        if stored(path) and (not isinstance(limit, int) or limit > LINES_SHOWN):
            return whole_file(cwd / path, ctx)
        return None
    if event.get("tool_name") == "Bash":
        return shell(str(inp.get("command") or ""), cwd, ctx)
    return None


def _kind_of_picture(name: str) -> tuple[str, re.Match | None]:
    m = CROP.match(name)
    if name.startswith("cells_"):
        return "cells", None
    if not m:
        return "other", None
    rest = m.group(6) or ""
    if "_pins" in rest:
        return "boxes", m
    if "_cell" in rest:
        return "cell", m
    return ("region" if m.group(2) else "page"), m


def made_as(path: str, ctx: Context) -> Path:
    try:
        here = Path(path).expanduser().resolve()
    except OSError:
        return Path(path)
    for e in reversed(ctx.guide("picture")):
        if e.get("out") and e.get("path") and Path(e["out"]) == here:
            return Path(e["path"])
    return Path(path)


def picture(path: str, ctx: Context) -> str | None:
    p = made_as(path, ctx)
    kind, m = _kind_of_picture(p.name)
    if kind != "region":
        ctx.note(hook="looks", did="let", kind=kind, path=path)
        return None
    slug, page = p.parent.name, int(m.group(1))
    box = [int(m.group(i)) for i in range(2, 6)]
    if ctx.run.get("own_vision"):
        ctx.note(hook="looks", did="let", kind="own vision", path=path)
        return None
    if any(_overlap(box, b) for b in asked_on(ctx, slug, page)):
        ctx.note(hook="looks", did="let", kind=kind, path=path)
        return None
    ctx.note(hook="looks", did="refused", kind=kind, path=path)
    return (f"This picture is of pdf {page} of {slug}, box {' '.join(map(str, box))}: no reader was asked about any place in it in "
            "this run.\n  the rule: readers first, your eyes last; a picture for what the readers still disagree on\n"
            "  for the layout: the whole page opens as it is (dig-a view of the page); a region opens after one crossread of it\n"
            f"  next: dig-a crossread {slug}/p{page} --box {' '.join(map(str, box))} (the region's lines by both readers, as text), "
            "or dig-a crossread REF/ROW/COL … for the cells in question\n"
            "  then open the picture")


def asked_on(ctx: Context, slug: str, page: int) -> list:
    out = []
    for e in ctx.guide("crossread"):
        r = split_ref(e.get("cell") or e.get("ref"))
        if r and _same_slug(r[0], slug) and r[1] == page:
            out.append(e.get("box") or [0, 0, 1000, 1000])
    return out


def _overlap(a, b) -> bool:
    try:
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
    except (TypeError, IndexError):
        return True


def split_ref(ref) -> tuple | None:
    parts = str(ref or "").strip().strip("/").split("/")
    if len(parts) < 2:
        return None
    m = re.fullmatch(r"p0*(\d+)", parts[1])
    if not m:
        return None
    el = parts[2].split("@")[0] if len(parts) > 2 else None
    return (parts[0], int(m.group(1)), el, parts[3] if len(parts) > 3 else None, parts[4] if len(parts) > 4 else None)


def _same_slug(a: str, b: str) -> bool:
    return a == b or a.startswith(b) or b.startswith(a)


def _covers(asked: tuple, want: tuple) -> bool:
    if not (_same_slug(asked[0], want[0]) and asked[1] == want[1] and asked[2] == want[2]):
        return False
    return asked[3] is None or (asked[3] == want[3] and (asked[4] is None or want[4] is None or asked[4] == want[4]))


def segments(command: str) -> list[dict]:
    out = []
    for line in command.splitlines():
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            toks = list(lex)
        except ValueError:
            continue
        cur: list[str] = []
        for t in toks + [";"]:
            if t in SEPARATORS:
                if cur:
                    out.append({"words": cur, "piped": t in ("|", "|&")})
                cur = []
            else:
                cur.append(t)
    return out


def _program(words: list[str]) -> tuple[str, list[str]]:
    i = 0
    while i < len(words) and (words[i] in PREFIXES or re.fullmatch(r"\w+=\S*", words[i])):
        i += 1
    return (Path(words[i]).name if i < len(words) else ""), words[i + 1:]


def _dig_a(words: list[str], sub: str) -> list[str] | None:
    for i, w in enumerate(words):
        if w != sub or i == 0:
            continue
        before = words[i - 1]
        if DIGA.match(Path(before).name) or before.startswith("$") or (before == "diga" and i > 1 and words[i - 2] == "-m"):
            return words[i + 1:]
    return None


def _refs(args: list[str], cwd: Path) -> tuple[list[tuple], bool]:
    raw, i, unread = [], 0, False
    while i < len(args):
        a = args[i]
        if a in (">", ">>") or a.startswith(">"):
            break
        if a == "--list" and i + 1 < len(args):
            f = args[i + 1]
            try:
                raw += [ln.split("#", 1)[0].strip() for ln in (cwd / f).read_text(encoding="utf-8").splitlines()]
            except (OSError, ValueError):
                unread = True
            i += 2
            continue
        if a.startswith("-"):
            i += 1 + VALUED.get(a.split("=")[0], 0) * ("=" not in a)
            continue
        raw.append(a)
        i += 1
    out, last = [], None
    for r in (x for x in raw if x):
        if last and last[2] and re.fullmatch(r"r\w+/[^/]+", r):
            r = f"{last[0]}/p{last[1]}/{last[2]}/{r}"
        elif last and re.fullmatch(r"p\d+/.+", r):
            r = f"{last[0]}/{r}"
        s = split_ref(r)
        if s:
            out.append(s)
            last = s
    return out, unread


def shell(command: str, cwd: Path, ctx: Context) -> str | None:
    asked_here: list[tuple] = []
    for seg in segments(command):
        words = seg["words"]
        xr = _dig_a(words, "crossread")
        if xr is not None:
            asked_here += _refs(xr, cwd)[0]
            continue
        view = _dig_a(words, "view")
        if view is not None:
            why = cells_not_asked(view, cwd, ctx, asked_here)
            if why:
                return why
            continue
        why = printed_whole(words, seg["piped"], cwd, ctx)
        if why:
            return why
    return None


def cells_not_asked(args: list[str], cwd: Path, ctx: Context, asked_here: list[tuple]) -> str | None:
    refs, _ = _refs(args, cwd)
    want = [r for r in refs if r[3] is not None]
    if not want:
        return None
    if ctx.run.get("own_vision"):
        ctx.note(hook="looks", did="let", kind="own vision", cells=len(want))
        return None
    asked = [s for s in (split_ref(e.get("cell") or e.get("ref")) for e in ctx.guide("crossread")) if s] + asked_here
    missing = ["/".join([r[0], f"p{r[1]}", r[2], r[3]] + ([r[4]] if r[4] else [])) for r in want
               if not any(_covers(a, r) for a in asked)]
    if not missing:
        ctx.note(hook="looks", did="let", kind="view of cells", cells=len(want))
        return None
    ctx.note(hook="looks", did="refused", kind="view of cells", cells=missing[:40])
    return (f"{len(missing)} of the {len(want)} cells you would look at were not asked of the readers in this run: "
            f"{', '.join(missing[:8])}{' …' if len(missing) > 8 else ''}\n"
            "  the rule: readers first, your eyes last; a picture for the cells the readers still disagree on, or for what no "
            "reader can say\n"
            f"  next: dig-a crossread {' '.join(missing[:20])}{' …' if len(missing) > 20 else ''} (each cell described by the vision "
            "model and read by the OCR, as text)\n"
            "  then: dig-a view the cells it says LOOK, or that need what no reader can say")


def stored(path: str) -> str | None:
    p = Path(path)
    if p.name == "events.jsonl":
        return "events"
    if p.name == "harness-log.jsonl":
        return "harness log"
    if p.name == "map.jsonl":
        return "map"
    if p.name == "pin.json":
        return "boxes"
    if p.parent.name == "readings" and p.suffix == ".json":
        return "reading"
    return None


def printed_whole(words: list[str], piped: bool, cwd: Path, ctx: Context) -> str | None:
    prog, args = _program(words)
    if prog not in PRINTERS or piped or any(w in (">", ">>", ">|") for w in args):
        return None
    files, lines, i = [], None, 0
    while i < len(args):
        a = args[i]
        if a in ("-n", "--lines") and i + 1 < len(args):
            lines = args[i + 1]
            i += 2
            continue
        m = re.fullmatch(r"-n?(\+?\d+)|--lines=(\+?\d+)", a)
        if m:
            lines = m.group(1) or m.group(2)
        elif not a.startswith("-"):
            files.append(a)
        i += 1
    if prog in ("head", "tail"):
        n = str(lines or "10")
        if not n.startswith("+") and n.isdigit() and int(n) <= LINES_SHOWN:
            return None
    for f in files:
        if stored(f):
            why = whole_file(cwd / f, ctx)
            if why:
                return why
    return None


def _ref_of(p: Path) -> tuple[str, str]:
    parts = p.parts
    if "sources" in parts:
        k = parts.index("sources")
        slug = parts[k + 1] if k + 1 < len(parts) else "SLUG"
        if k + 4 < len(parts) and parts[k + 2] == "pages" and parts[k + 3].isdigit():
            return slug, f"{slug}/p{int(parts[k + 3])}/{parts[k + 4]}"
        return slug, f"{slug}/pN/PART"
    return "SLUG", "SLUG/pN/PART"


def whole_file(p: Path, ctx: Context) -> str | None:
    kind = stored(str(p))
    try:
        size = p.stat().st_size if not any(c in str(p) for c in "$*?[") else None
    except OSError:
        size = None
    if size is not None and size <= WHOLE_FILE_BYTES:
        return None
    slug, ref = _ref_of(p)
    instead = {
        "events": [f"dig-a show {ref} (its content)", f"dig-a issues {ref} (its open doubts)", f"dig-a log {ref} (what happened to it)",
                   f"dig-a trace {ref}/ROW/COL (one cell's story)"],
        "reading": [f"dig-a readings {ref} (every reading aligned line by line)", f"dig-a show {ref}"],
        "harness log": [f"dig-a harness status {slug}", f"dig-a harness runs {slug}"],
        "map": [f"dig-a map {slug}"],
        "boxes": [f"dig-a view {ref} --cells (the boxes drawn on the page)", f"dig-a show {ref}"],
    }[kind]
    ctx.note(hook="looks", did="refused", kind=f"whole {kind}", path=str(p))
    return (f"{p} is the book's stored {kind} file" + (f" ({size} bytes)" if size else "")
            + ": printed whole, it fills your context with what you do not need.\n"
            "  the part you want: " + "; ".join(instead) + "\n"
            f"  or only the lines you want: grep PATTERN FILE, head -n {LINES_SHOWN} FILE, the Read tool with offset and limit")


HOOKS = {"answer": answer, "stop": stop, "looks": looks}


def reply(name: str, reason: str) -> dict:
    if name == "stop":
        return {"decision": "block", "reason": reason}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def main(argv: list[str], stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    name, run_dir = (argv + ["", ""])[:2]
    try:
        reason = HOOKS[name](json.loads(stdin.read() or "{}"), Context(run_dir))
    except Exception as e:
        try:
            with (Path(run_dir) / LOG).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": round(time.time(), 3), "hook": name, "did": "crashed",
                                     "error": f"{type(e).__name__}: {e}"[:500]}) + "\n")
        except OSError:
            print(f"dig-a hook {name} crashed: {type(e).__name__}: {e}", file=sys.stderr)
        return 0
    if reason:
        stdout.write(json.dumps(reply(name, reason), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
