"""R121: what dig-a tells an agent at the moment a rule matters, not in a brief read at the start.

An agent learns the rules by using the tools: a refusal names the rule, what in this call broke it, and the command to run next;
a command that changes a table ends with the next step for it; a check refused twice says stop and flag instead of inviting another
try (agents that retry against a check learn to game it: ImpossibleBench 2025). Every closed list has a way out that costs no more
than a listed answer (R120): a kind that does not fit is worse than a new one.

What happened in this run is kept in the run's folder (guide.jsonl): the pictures made, the cells crossread, the `--seen` texts
given, the refusals. Outside a run (the maintainer, tests) nothing is kept and nothing is said.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import lib

LOG = "guide.jsonl"
STOP_AFTER = 2           # the same check refusing this many times: stop and flag, do not try again another way


def _run() -> dict | None:
    try:
        from .runner import active_run
        run, _ = active_run()
        return run
    except Exception:          # noqa: BLE001  (no run, or the runs folder unreadable: say nothing)
        return None


def _path() -> Path | None:
    run = _run()
    return Path(run["dir"]) / LOG if run and run.get("dir") else None


def log(kind: str, **f) -> None:
    """Keep what this run did that a later rule needs (a picture made, cells crossread, a --seen text given)."""
    p = _path()
    if not p:
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"kind": kind, "t": time.time(), "sh": _shell(), **f}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _shell() -> int:
    """The shell command this dig-a runs in (its parent process): commands chained in one shell (`view …; pin …`) share it, an agent's
    separate tool calls do not."""
    return os.getppid()


def entries(kind: str | None = None, since: float | None = None) -> list[dict]:
    p = _path()
    if not p or not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if (kind is None or e.get("kind") == kind) and (since is None or e.get("t", 0) >= since):
            out.append(e)
    return out


def in_run() -> bool:
    return _path() is not None


# ---- refusals that teach, and no retry spirals -------------------------------------------------------------------------------

def teach(rule: str, why: str, next_cmds: list[str] | None = None, escape: str | None = None) -> str:
    """A refusal's text: what this call did, the rule, the command to run next, and the way out when the rule does not fit the page."""
    out = [why.rstrip(".") + "."]
    out.append(f"  the rule: {rule}")
    for c in next_cmds or []:
        out.append(f"  next: {c}")
    out.append("  " + (escape or "if the page really is otherwise, do not work around this: record what is true "
                                  "(`dig-a flag REF --why other --reason \"…\"`) and say so in your report"))
    return "\n".join(out)


# Refusals that are no check of the page (fao-crops-1953 c010, TDC c022): a reading already made or under way (reads started side by
# side), a worker or reader that failed, a reference written wrongly. They are not tries at a check and never count toward a stop.
NOT_A_CHECK = re.compile(r"has been read already|under way|worker died|timed out|is busy|\block(ed)?\b|bad reference|names no element|"
                         r"expected slug/p|no such (file|element|row)|does not exist|^no open issue on|^--rows [^:]*: no line|"
                         r"has no column|^--[\w-]+ (FILE )?is required|^--[\w-]+ needs --|^say what moves|"
                         # an argument written in the wrong form (a mistyped code, a --seen too short) is no check of the page:
                         # the refusal lists what fits
                         r"^unknown --[\w-]+ codes? |^--[\w-]+ \"…\" in words:|^--why says what took it", re.I)


def _target(ref: str | None) -> str:
    """The table a call names (SLUG/pN/ELEMENT), whatever row or cell: the same check refused on another table is not a retry."""
    return "/".join(str(ref).split("/")[:3]) if ref else ""


def _gate_key(cmd: str, msg: str, ref: str | None = None) -> str:
    first = msg.strip().splitlines()[0] if msg.strip() else ""
    return cmd + ":" + (_target(ref) + ":" if ref else "") + re.sub(r"[\d.,]+|i\d{3,}|r\d{3,}|'[^']*'|\"[^\"]*\"", "#", first)[:80]


def _book_check_only(msg: str) -> bool:
    items = [l for l in (msg or "").splitlines()[1:] if re.match(r"  \S", l)]
    return bool(items) and all(l.startswith("  check failed: ") for l in items)


def _dig_a_words(msg: str) -> str:
    lines = (msg or "").splitlines()
    if not any(l.startswith("  check failed: ") for l in lines):
        return msg or ""
    return "\n".join(l for l in lines if not l.startswith(("  check failed: ", "    ")))


def on_refusal(cmd: str, msg: str, ref: str | None = None, counts: bool = True) -> str:
    """Count a refusal in this run; the second time the same check refuses on the same table, say stop instead of inviting a try
    another way. Not counted (fao-crops-1953 c010, TDC c022: 'refused 4 times' before the first refusal was read): a command that
    changes no book (`counts` False: a query that found nothing), a refusal that is no check (NOT_A_CHECK), and the same check on
    other tables (a loop over pages is not four tries)."""
    if not in_run() or not counts or NOT_A_CHECK.search(_dig_a_words(msg)):
        return ""
    key = _gate_key(cmd, msg, ref)
    n = 1 + sum(1 for e in entries("refused") if e.get("key") == key)
    log("refused", key=key, cmd=cmd)
    if n < STOP_AFTER:
        return ""
    if _book_check_only(msg):
        return (f"\n[dig-a: hand-in has now refused you {n} times in this run on the book's own check. Stop trying it another way "
                "(never change the record to please it). First do what it asks (its own answers: the note, confirm, hold or decide its "
                "words name); only where the print shows the record right and none of them fits, claim each place it does not fit: "
                "`dig-a misfit REF/ROW[/COL] --seen \"what the print shows\" --crop DPI:WHAT --because \"why the "
                "check is wrong here\"` (the book's step answers it, no person), and write it in your report's harness: line.]")
    return (f"\n[dig-a: this check has now refused you {n} times in this run on {_target(ref) or 'this call'}. Stop trying it another "
            "way (another flag, a kind that "
            "fits less, another file, a script): that is how checks get gamed. Either do what it asks, or, if the page really is "
            "as you say, record it as it is and hand it to a person: `dig-a flag REF --why other --reason \"what is true and why "
            "the check does not fit\"`, and write it in your report's harness: line. A check that does not fit the page is a "
            "finding, not an obstacle.]")


# ---- --seen is what this cell prints ------------------------------------------------------------------------------------------

SEEN_REPEAT = 3          # the same --seen on this many cells within SEEN_WINDOW seconds is a paste, not a look
SEEN_WINDOW = 120
# print-fact: an asterisk set against a figure ('8 *201', '8* 201') is a mark printed with it; spaced alike on both sides ('3 * 4',
# '3*4') it is a multiplication
_ARITH = re.compile(r"\d\s*[+=×x/]\s*\d|\d\*\d|\d\s+\*\s+\d|\b(sum|total of|adds? up|closes|reader|vlm|ocr|model|reading)\b", re.I)


def check_seen(cmd: str, ref: str | None, seen: str | None) -> list[str]:
    """--seen is what the print shows at this cell. Hints (never refuses: the print repeats itself, a unit on every line, judge
    20261123T124126-judge-fe82) when the same text is given for several cells in a row, or when it holds arithmetic or what a reader
    read."""
    if not seen or not in_run():
        return []
    s = " ".join(str(seen).split())
    now = time.time()
    same = {e.get("ref") for e in entries("seen", since=now - SEEN_WINDOW) if e.get("text") == s and e.get("ref") != ref}
    log("seen", ref=ref, text=s, cmd=cmd)
    hints = []
    if len(same) >= SEEN_REPEAT - 1 and len(s) > 3:
        hints.append(f"[dig-a: the same --seen \"{s[:60]}\" for {len(same) + 1} cells in {SEEN_WINDOW // 60} minutes. Where the print "
                     "really repeats it (a unit on every line, the same head on both halves), fine. Otherwise --seen is what the print "
                     "shows at this one cell, seen on the print: look at each cell, and where readers agree and you did not look, leave "
                     "--seen out and say --read vlm=… (R108).]")
    if _ARITH.search(s) and len(str(ref or "").split("/")) >= 5:
        hints.append("[dig-a: --seen holds arithmetic or what a reader read. --seen is only the characters printed at this cell; "
                     "the sum goes in --relation \"…\", readers' values in --read vlm=…, the rest in --note (R114).]")
    return hints


# ---- pictures: readers first, and a look is a look ------------------------------------------------------------------------------

def page_of(ref: str | None) -> tuple[str, int] | None:
    m = re.match(r"([\w.-]+)/p(\d+)", ref or "")
    return (m.group(1), int(m.group(2))) if m else None


def read_first_hint(ref: str, whole: bool) -> str:
    """A picture of a page or a region before any reader read or crossread it in this run: say readers first (R108)."""
    pg = page_of(ref)
    if not pg or not in_run() or not whole:
        return ""
    done = [e for e in entries() if e.get("kind") in ("read", "crossread") and page_of(e.get("ref")) == pg]
    if done:
        return ""
    return (f"[dig-a: no reader has read pdf {pg[1]} in this run yet. The order of evidence is readers first: `dig-a read` the table, "
            f"`dig-a crossread` the places in question, and a picture only where readers still disagree or for what no reader can say "
            f"(the layout, which line a figure belongs to). Pictures in this run: {len(entries('view'))}.]")




def out_hint(used_out: bool) -> str:
    if used_out or not in_run() or any(e.get("out") for e in entries("view")):
        return ""
    return ("[dig-a: a picture in one request, not two: `dig-a view … --out PATH` (a .png in your run folder) writes it to PATH, so "
            "send the view and a Read of PATH in the same message, the Bash call first. A Read sent before the view finds no file.]")


def check_reviewed(ref: str) -> None:
    """`pin REF --reviewed` claims someone looked at the boxes on the page: refuse it without a picture of them (of the element, or of
    its page with the cells drawn) made in this run by an earlier command. A picture made in the same shell command as the claim was
    never opened (the audit: 172 elements marked reviewed with the picture sent to /dev/null the same second); one made by an earlier
    tool call could be, however soon (XII-1-b, 2026-11-23: viewed, opened, pinned 4 s later, refused by a rule of seconds)."""
    if not in_run():
        return
    page = page_of(ref)
    seen = [e for e in entries("view") if e.get("element") == ref
            or (e.get("cells") and not e.get("element") and page_of(e.get("ref")) == page)]
    rule = "boxes are reviewed by looking at them on the page: the claim is a record that someone did"
    if not seen:
        raise lib.DigaError(teach(rule, f"no picture of {ref}'s boxes (or of its page with the cells drawn) was made in this run",
                                   [f"dig-a view {ref} --cells (open the picture it writes and look at it)",
                                    f"then: dig-a pin {ref} --reviewed \"what you looked at, what you found\""]))
    if all(e.get("sh") == _shell() for e in seen):
        raise lib.DigaError(teach(rule, f"the picture of {ref} was made in this same command, so nobody has opened it yet",
                                   [f"open the picture `dig-a view {ref} --cells` wrote and look at it; then, as its own command, the same --reviewed"]))
    log("reviewed", ref=ref)


# ---- the next step -------------------------------------------------------------------------------------------------------------

def _new_here(el) -> bool:
    """A table first read in this run (a unit's own new table): the bands step is offered there only; a table an earlier unit settled,
    or any table in a refresh, keeps its settled work (iia's brief: do not reread settled pages)."""
    run = _run()
    if not run or run.get("kind") != "unit":
        return False
    first = (el.events() or [{}])[0].get("at") or ""
    started = str(run.get("started") or run.get("created") or "")
    return bool(started) and first >= started[:19]


def next_line(ref: str | None) -> str:
    """After a command that changed a table: where it stands and the next step, from its own record (cheap; the full list is
    `dig-a harness done --dry-run`)."""
    if not ref or not in_run():
        return ""
    try:
        from .element import Element
        r = lib.Ref.parse(ref)
        if not r.element:
            return ""
        el = Element(lib.Ref(r.slug, r.page, r.element))
        if not el.exists():
            return ""
        st = el.state()
    except Exception:          # noqa: BLE001  (a ref of something else: say nothing)
        return ""
    if st["kind"] != "table":
        return ""
    from . import readers
    evs = el.events()
    reads = [e for e in evs if e["event"] == "reading"]
    bands = any("band" in str((el.reading(e["reading"]).get("method") or {}).get("how") or "") for e in reads
                if e.get("reader") == "vlm" or readers.is_custom(e.get("reader")))
    opn = [i for i in st["issues"].values() if i["open"]]
    by = {}
    for i in opn:
        fb = str(i.get("found_by") or "")
        k = ("slip" if "slip" in fb else "diagnosis" if fb == "agent:diagnosis" else "readers differ" if fb.startswith("disagreement")
             else "sum" if "sum" in fb else "other")
        by[k] = by.get(k, 0) + 1
    xr = {e.get("cell") for e in entries("crossread")}
    unx = [i for i in opn if i.get("row") and i.get("col") and f"{el.ref}/{i['row']}/{i['col']}" not in xr and not i.get("decision")]
    parts = [f"{el.ref}: {len(reads)} reading{'s' if len(reads) != 1 else ''}{' (bands ✓)' if bands else ''}",
             f"{len(opn)} open" + (" (" + ", ".join(f"{v} {k}" for k, v in by.items()) + ")" if by else "")]
    if not reads:
        nxt = f"dig-a read {el.ref}"
    elif not bands and _new_here(el) and not any(e.get("ref") == str(el.ref) for e in entries("next-bands")):
        nxt = f"dig-a reread {el.ref} --bands 12 (a whole-table reading slips lines; bands slip fewer)"
        log("next-bands", ref=str(el.ref))      # said once a run: after that the agent has heard it (dev-334-335 heard it on every command)
    elif by.get("diagnosis"):
        d = next(i for i in opn if str(i.get("found_by")) == "agent:diagnosis")
        nxt = (f"act on {d['id']}: figures in another column or line, dig-a move {el.ref} --answers {d['id']} (each move recorded); "
               f"else reread or adopt --answers {d['id']}")
    elif by.get("slip"):
        nxt = f"dig-a slips {el.ref} (each run of slipped lines: check one on the print, then move, reread or confirm)"
    elif not any(e.get("ref") == str(el.ref) for e in entries("reconcile")):
        nxt = (f"dig-a reconcile {el.ref} (what every reading and the sums settle, proposed with what supports and what speaks against "
               "each; accept what you judge right, look only where it is contested or something seems off)")
    elif unx:
        nxt = f"dig-a crossread {el.ref} --open (the readers again on a crop of each open doubt, before your own eyes)"
    elif opn and any(not i.get("decision") for i in opn):
        nxt = "settle what the print and the readers settle; `dig-a decide` the rest with what to use meanwhile"
    else:
        nxt = f"dig-a check {el.ref}; then `dig-a harness done --dry-run` lists what hand-in still needs"
    return "[next] " + " · ".join(parts) + f"\n[next] {nxt}"


# ---- a way out of every closed list (R120) ---------------------------------------------------------------------------------------

def proposal(text: str | None, what: str) -> dict:
    """`--propose "name: what it means"`: a kind the list lacks, given as fields like any other answer. Refused only when it is
    not a name and a meaning (a proposal is read by a person who decides whether the list grows)."""
    t = " ".join(str(text or "").split())
    m = re.match(r"^([^:]{2,40}):\s*(.{10,300})$", t)
    if not m:
        raise lib.DigaError(teach(
            f"a {what} the list lacks is proposed as a short name and what it means, so a person can add it to the list",
            f"--propose \"{t[:60]}\" is not 'name: what it means' (name 2-40 characters, meaning 10-300)",
            [f"--propose \"structure: figures printed across two columns, a units line missing\""]))
    return {"name": m.group(1).strip(), "means": m.group(2).strip(), "list": what}


def proposals(slug: str | None = None) -> list[dict]:
    """Every kind proposed for a closed list, with where and by whom (for a person or a project step to add the good ones)."""
    out = []
    root = lib.home() / "sources"
    for f in sorted(root.glob(f"{slug or '*'}/pages/*/*/events.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"proposed"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            p_ = e.get("proposed")
            if isinstance(p_, dict):
                el = f.parent
                out.append({**p_, "ref": f"{el.parent.parent.parent.name}/p{int(el.parent.name)}/{el.name}", "event": e.get("event"),
                            "issue": e.get("issue") or e.get("id"), "by": e.get("by"), "at": e.get("at")})
    return out


# ---- before a hidden digit goes to a person --------------------------------------------------------------------------------------

ELSEWHERE = ("[dig-a: before a hidden or cut digit stays a question for a person, look for the same figure printed elsewhere, at its own "
             "or another scale (`dig-a find BOOK \"<visible digits>\"`, `--whole` once if pages are unsearched: a table in thousands is "
             "often printed whole in units in a chapter), and compute any printed ratio the cell is part of (a yield, a figure per head, "
             "a share). Found: restore it with the claim dig-a checks: --settled-by same:CELL/SCALE@SOURCE or "
             "ratio:CELL=A÷B*SCALE@SOURCE (docs/review.md). Not found within three places: --waits-on pN:what.]")


def elsewhere_hint(value: str | None, settled_by) -> str:
    """Said by `decide`/`hold` when a held digit ('?') is left for a person with no evidence claim (R82, R110): look elsewhere first."""
    return ELSEWHERE if value and "?" in str(value) and not settled_by else ""
