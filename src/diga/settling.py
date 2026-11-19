"""Until nothing is left that an agent can settle (R89).

Units are run once and handed in; what they leave (doubts, figures the OCR reads otherwise, misprints kept, complaints about dig-a or
the book) used to wait for whoever read the summary. Here it does not: after the units, a triage run looks at everything left on the
accepted pages and says, class by class, who can settle it:

  book         this book's agents, with what dig-a already has: a refresh run of the units named, with the task as its note
  dig-a        a general tool is missing or wrong: a tool run makes the change in a copy of the code of its own (the round's
               changes run at the same time), the tests must pass and a judge must keep it; kept changes are brought into the
               repository one after another, then the units named are refreshed
  person       only a person's eyes or the maintainer's decision: listed at the end with why
  coordinator  needs the maintainer's session (the viewer's page, a rule for every book): listed at the end

Rounds repeat (leftovers, triage, runs) until a triage names nothing for `book` or `dig-a`, the rounds run out, or a round leaves
as much as it found. What was tried is kept (library/runs/<slug>/settle-history.jsonl) and shown to every later triage, so a change
judged not useful is not proposed again. Nothing is committed: the coordinator reads `settled.md` in the loop's folder and commits.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import lib

CODE_PATHS = ("src", "docs", "tests", "AGENTS.md")
WHO = ("book", "dig-a", "person", "coordinator")
IN_PRINT = ("misprint", "pnote")      # as the viewer: kept as printed with a note, "nothing to decide" (its tab In the print)
PER_ROUND = 4          # actions for agents taken from one triage: the ones it ranks first

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "who": {"type": "string", "enum": list(WHO)},
                "class": {"type": "string", "description": "the class of leftover (as leftovers.json names it) or the complaint ids it answers"},
                "count": {"type": "integer", "description": "how many leftover entries it is about"},
                "what": {"type": "string", "description": "one or two lines a reader understands: what is left and why this one settles it (person: why only a person, and what they should do)"},
                "task": {"type": "string", "description": "book, dig-a: the whole task for the run that will do it, standing on its own (it sees nothing else of yours); person, coordinator: empty"},
                "units": {"type": "array", "items": {"type": "string"}, "description": "book: the units to refresh with the task; dig-a: the units to refresh once the change is kept (may be empty)"},
                "sooner": {"type": "string", "description": "book, dig-a: what would have made the unit's own agent settle this before handing in, as one rule with a clause of why, for the book's instructions (not a story of what happened); empty when only a look across units could show it, or when your dig-a action already puts it in dig-a (a hint every unit gets, a hand-in check)"},
                "checked": {"type": "string", "description": "the cases you looked at (refs) and, for dig-a, what you checked in its code and docs"},
            },
            "required": ["who", "class", "count", "what", "task", "units", "sooner", "checked"]}},
        "summary": {"type": "string"},
        "not_verified": {"type": "string"},
    },
    "required": ["actions", "summary", "not_verified"],
}


REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "cell": {"type": "string", "description": "pN/part/rNNN/col (or pN/part/rNNN for a line, pN/part for a block of lines)"},
                "verdict": {"type": "string", "enum": ["settle", "look-again", "person"],
                            "description": "settle: evidence in the book settles it, and you name it; look-again: something is wrong or was not looked at, with what the "
                                           "print or the arithmetic shows (never only that you read the crop otherwise); person: only a person's eyes or decision"},
                "evidence": {"type": "string", "description": "what you looked at and what it shows: the sum, the rate, the same figure elsewhere, the carried line, with cells and numbers"},
                "how": {"type": "string", "description": "settle, look-again: what the unit's agent should do, with the command or claim; person: why only a person"},
            },
            "required": ["cell", "verdict", "evidence", "how"]}},
        "summary": {"type": "string"},
        "not_verified": {"type": "string"},
    },
    "required": ["findings", "summary", "not_verified"],
}


# ---- what is left -----------------------------------------------------------------------------------------------------------------

def class_of(e: dict) -> str:
    """The class of one entry of a page's attention list, in a reader's words: entries of one class are settled the same way."""
    k = e.get("kind")
    if k == "figure":
        return f"the OCR reads another figure ({e.get('status') or 'differs'})"
    why = ", ".join(e.get("why") or []) or "no reason code"
    if k == "doubt":
        return (f"doubt: {why}" + (", with a value to use" if e.get("use") not in (None, "") else "")
                + (", raised by a check and looked at by no agent" if e.get("for_agent") else ""))
    if k == "misprint":
        return f"misprint kept: {why}"
    return str(k)


COUNTED = "once a page"      # how `leftovers` counts: each page once, whichever units own it (before: once per unit that owns it)


def leftovers(slug: str, only: list[str] | None = None) -> dict:
    """Everything that waits on the pages of the book's accepted units (`only`: of these units), by class, and the book's open
    complaints. Each page is listed once, however many units own it (a unit across pages beside the units of the pages): an entry
    counts once in `n` and `total`; a class's `units` gives every unit that owns the page the entry, so a triage can choose the unit,
    and `shared` says how many of its entries lie on pages several units own. Every cell keeps its page (a line no element
    holds, its height on the page, its text, its coverage key `item` and the `looked` command that answers it too)."""
    from . import harness as H, viewer
    h, st, _ = H.state(slug)
    owners: dict = {}          # page -> the units that own it, in the order the units come
    for uid, u in st.items():
        if u["state"] != "done" or u["unit"].get("kind") == "plan" or (only and uid not in only):
            continue
        for p in u["unit"].get("pages") or []:
            if uid not in owners.setdefault(p, []):
                owners[p].append(uid)
    classes: dict = {}
    for p, uids in owners.items():
        try:
            att = viewer.attention(slug, p)
        except Exception as ex:          # noqa: BLE001  (a page that cannot be listed is itself a leftover)
            att = {"entries": [{"kind": f"page not listable ({type(ex).__name__})", "ref": f"{slug}/p{p}"}]}
        for e in att["entries"]:
            if e.get("kind") in IN_PRINT:          # the record of where the print disagrees with itself: nothing waits in it
                continue
            c = classes.setdefault(class_of(e), {"n": 0, "units": {}, "cells": []})
            c["n"] += 1
            for uid in uids:
                c["units"][uid] = c["units"].get(uid, 0) + 1
            cell = {k: e[k] for k in ("ref", "row", "col", "value", "ocr", "use", "what", "id", "label") if e.get(k) not in (None, "")}
            cell["page"] = p
            if not e.get("ref"):          # a line no element holds: where on the page, what it prints, its coverage key
                cell.update({k: e[k] for k in ("y", "text", "item") if e.get(k) not in (None, "")})
                if e.get("item"):         # answered as it stands, without looking the line up in coverage page by page
                    cell["answer"] = f"dig-a looked {slug}/p{p} --item {e['item']} (--held-by PART/ROW[/COL] … | --not-print WHAT) --seen … --because …"
            if len(uids) > 1:
                c["shared"] = c.get("shared", 0) + 1
                cell["units"] = list(uids)
            c["cells"].append(cell)
    comp = [{"id": c["id"], "scope": c.get("scope"), "text": c.get("text"), "claim": H.claim_mark(c).strip()}
            for c in H.complaints(slug).values() if H.is_open(c)]
    return {"slug": slug, "at": lib.now(), "counted": COUNTED, "pages": len(owners), "total": sum(c["n"] for c in classes.values()),
            "classes": dict(sorted(classes.items(), key=lambda kv: -kv[1]["n"])), "complaints": comp,
            "unfiled_harness_lines": len(H.unfiled(slug))}


def by_unit(L: dict) -> int:
    """The entries of a `leftovers` counted once per unit that owns their page: how it was counted before COUNTED (a leftovers.json
    without `counted`), from either kind, since a class's `units` gives the entry to every unit that owns its page."""
    return sum(sum(c["units"].values()) for c in L["classes"].values())


def like_totals(before: dict, after: dict) -> tuple[int, int]:
    """The totals of two `leftovers` counted the same way: a loop whose first count was made by the code before COUNTED (dig-a may
    change during a loop) must not read the fall from counting each page once as entries settled."""
    if before.get("counted") == after.get("counted"):
        return before["total"], after["total"]
    return by_unit(before), by_unit(after)


def leftovers_now(slug: str, only: list[str] | None = None) -> dict:
    """`leftovers`, computed by dig-a as it stands on disk now: in a new process, because a run of the loop may have changed
    dig-a's code since this process loaded it (what is listed for a person is decided by that code)."""
    import sys
    from .runner import REPO
    r = subprocess.run([sys.executable, "-c", "import json, sys\nfrom diga import settling\nprint(json.dumps(settling.leftovers(sys.argv[1], sys.argv[2:] or None)))", slug, *(only or [])],
                       cwd=REPO, capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    if r.returncode:
        raise lib.FolioError(f"what is left on {slug} could not be listed: {r.stderr.strip()[-400:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def behind_now(slug: str) -> dict:
    """The accepted units that are behind dig-a as it stands now, with their items by kind ({unit: {kind: n}}): what
    `dig-a harness refresh-list` lists. In a new process, as leftovers_now."""
    import sys
    from .runner import REPO
    code = ("import json, sys\nfrom diga import refresh as R\n"
            "print(json.dumps({c['unit']: c['counts'] for c in R.book(sys.argv[1]) if c['items']}))")
    r = subprocess.run([sys.executable, "-c", code, slug], cwd=REPO, capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    if r.returncode:
        raise lib.FolioError(f"the units of {slug} behind dig-a could not be listed: {r.stderr.strip()[-400:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def left_lines(L: dict, examples: int = 6) -> list[str]:
    out = [f"{L['total']} entries wait on {L['pages']} pages of accepted units; {len(L['complaints'])} complaints are open."]
    for name, c in L["classes"].items():
        out.append(f"- {c['n']} × {name} (units: " + ", ".join(f"{u} {n}" for u, n in sorted(c["units"].items()))
                   + (f"; {c['shared']} of them on pages several units own, given to each" if c.get("shared") else "") + ")")
        for x in c["cells"][:examples]:
            out.append("    " + ("/".join(str(x[k]) for k in ("ref", "row", "col") if x.get(k)) or f"p{x['page']}" + (f" at {x['y']}‰" if x.get("y") is not None else "")) + ": "
                       + "; ".join(f"{k} {x[k]!r}" for k in ("value", "ocr", "use", "text", "item", "what") if x.get(k))[:260])
    for c in L["complaints"]:
        out.append(f"- complaint {c['id']} ({c['scope']}) {c['claim']}: {str(c['text'])[:400]}")
    return out


# ---- the triage ---------------------------------------------------------------------------------------------------------------------

def history_path(slug: str) -> Path:
    from . import runner
    return runner.runs_root() / slug / "settle-history.jsonl"


def history(slug: str) -> list[dict]:
    p = history_path(slug)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def triage_brief(slug: str, L: dict, left_file: str, hist: list[dict]) -> str:
    return "\n".join([
        f"You are the triage of what is left on the book `{slug}` after its units were handed in (docs/harness.md, 'Until nothing is "
        "left for an agent'). The maintainer's aim: a person is asked only what no agent could settle. You change nothing: you look, "
        "and say who can settle each class of what is left. The runs you ask for are started for you, each with your task as its only "
        "word from you.",
        "",
        f"What is left (every cell: {left_file}):",
        *left_lines(L),
        "",
        "Before you place a class, look at real cases of it: at least five cells, in more than one unit, at the print "
        "(`dig-a view REF/ROW/COL`, `dig-a show`, `dig-a check`, `dig-a explain-sums`), and read the complaint against the code and docs. "
        "Then put each class, or a counted part of it, and each complaint, in exactly one of:",
        "- book: this book's agents can settle it with what dig-a already has: evidence on the page or in the book that was not used "
        "(a sum that closes one way, the same figure printed elsewhere, a rate the table states), a command not used, a rule of this "
        "book for its brief or its check script. The task is the note of a refresh run of each unit you name: which cells, what to do "
        "with which commands, and what not to do (a figure is never changed against the print; a suggestion with no evidence stays a "
        "doubt for a person).",
        "- dig-a: a general tool is missing or wrong, and with it the class would be settled, or would not be raised when nothing is "
        "wrong. The task is for a run that changes dig-a: the general change (never a rule for one book or page), where it was seen "
        "with refs and counts, how the run measures it over every book before and after, the test it needs, and what must not change. "
        "Not the viewer's page (src/diga/viewer_page/): that is `coordinator`. The change is kept only if the tests pass and an "
        "independent judge finds it general; name the units to refresh once it is kept.",
        "- person: no print in the book and no tool could settle it: a person's eyes on the scan, or the maintainer's decision. Say why "
        "in one line a reader understands, and what the person should do.",
        "- coordinator: needs the maintainer's own session (the viewer's page, a rule for every book's hand-in, spending). One line.",
        "",
        "Sooner: for every `book` and `dig-a` action also say what would have made the unit's agent settle it itself before handing "
        "in, so that the next units do not leave the same behind. A rule this book's agents need goes in `sooner` (one rule with a "
        "clause of why; it is folded into the book's instructions by a book step after the round). What every book needs is dig-a's: "
        "a hint every unit is handed, or a check at hand-in that refuses a doubt whose own suggestion a claim would prove; make it "
        "part of your dig-a task, or a dig-a action of its own.",
        "",
        f"Rank `book` and `dig-a` actions by entries settled for their cost; the first {PER_ROUND} are run this round. An action that "
        "would settle a handful of cells at the price of a run over every unit is not worth it: leave those cells to a person and say so. "
        "Name no `book` or `dig-a` action when nothing an agent could do is left: that ends the loop, so say it only when it is true.",
        "",
        "What was tried before (do not propose again what was done or judged not useful, unless you say what is different):",
        *([f"- round {x.get('round')}, {x.get('who')}: {x.get('class')}: {str(x.get('what'))[:200]} -> {str(x.get('outcome'))[:400]}" for x in hist[-40:]] or ["- nothing yet"]),
    ])


# ---- the unit's own loop: a reviewer that did not do it ------------------------------------------------------------------------------

def review_brief(slug: str, unit: str, L: dict, left_file: str, before: list[dict]) -> str:
    return "\n".join([
        f"You review unit `{unit}` of the book `{slug}`, which another agent has just handed in and the harness accepted (docs/harness.md, "
        "'Until nothing is left for an agent'). The hand-in check is mechanical: it sees that every doubt has a decision, not whether the "
        "doubt was needed. You did not do the unit, so you owe its decisions nothing. You change nothing; what you find settleable goes "
        "back to an agent of the unit, each finding as you write it.",
        "",
        f"What the unit leaves for a person (every cell: {left_file}):",
        *left_lines({**L, "complaints": []}, examples=40),
        "",
        "For each entry, look at the print (`dig-a view REF/ROW/COL`, higher --dpi where it helps) and at the evidence the book offers: the "
        "sums of its block and page (`dig-a check`, `dig-a explain-sums`), a printed rate, the same figure printed elsewhere (a carried "
        "line on the next page, a summary), the claims dig-a checks (`dig-a decide --help`: sum:, same:, rate:). Then say one of:",
        "- settle: evidence settles it. Name the evidence with cells and numbers, and the command or claim.",
        "- look-again: the stated reason is not what the print shows, the value to use contradicts evidence, or a block near it does not "
        "add up and nobody looked. Say what the print or the arithmetic shows. Your reading of a crop differing from the typed value is "
        "not a finding by itself: in close-up the same model reads these faces unreliably; a finding rests on evidence.",
        "- person: no evidence in the book and no tool settles it. One line a reader understands.",
        "Also look once over each page's sums for a block that does not close and carries no doubt: that is a look-again finding.",
        "An entry you did not get to is left out, and you say so in not_verified; do not guess a verdict.",
    ] + (["", "An earlier review of this unit sent these back, and the unit was worked again; do not send back what was answered then "
          "unless the answer is wrong, and say why:"] + [f"- {f['cell']}: {f['verdict']}: {f['how'][:200]}" for f in before] if before else []))


def review_after(slug: str, units: list[str], say=print, launcher=None, cfg: dict | None = None) -> dict:
    """After units are accepted: each gets a reviewer on what it left; what the reviewer finds settleable goes back to the unit as a
    refresh with the findings as its note; then a second, last review of the units that were worked again. {unit: findings sent back}."""
    from . import runner
    cfg = cfg or runner.config()
    rv = cfg.get("review") or {}
    sent: dict = {}
    if not units or not rv.get("after_unit", True) or os.environ.get("DIGA_NO_REVIEW"):
        return sent
    folder = runner.runs_root() / slug
    earlier: dict = {}
    todo = list(units)
    for n in range(1, int(rv.get("passes", 2)) + 1):
        notes: dict = {}
        lock = threading.Lock()

        def one(uid):
            L = leftovers_now(slug, [uid])
            if not L["total"]:
                return
            run = runner.new_run("review", slug, uid, cfg=cfg)
            Path(run["dir"]).mkdir(parents=True, exist_ok=True)
            left = Path(run["dir"]) / "leftovers.json"
            left.write_text(json.dumps(L, ensure_ascii=False, indent=1), encoding="utf-8")
            prompt = runner.prompt_for(run, None, None, review_brief(slug, uid, L, str(left), earlier.get(uid) or []))
            say(f"run {run['id']}: review of {uid} on {run['model']} ({run['dir']}): {L['total']} entries left")
            with runner.unit_lock(slug, f"review-{uid}", run["id"]):
                rc = runner.execute(run, prompt, launcher, cfg)
            runner.report(run, say)
            fs = [f for f in ((run.get("result") or {}).get("findings") or []) if f.get("verdict") in ("settle", "look-again")] if rc == 0 else []
            with lock:
                earlier[uid] = (earlier.get(uid) or []) + fs
                if fs:
                    notes[uid] = ("A reviewer that did not do this unit looked at what it leaves for a person and found these (run "
                                  f"{run['id']}). Work each: settle it with the evidence named, through dig-a's commands, which check the claim; where "
                                  "the reviewer is wrong, say why in your report in one line. A figure is never changed against the print.\n\n"
                                  + "\n".join(f"- {f['cell']} [{f['verdict']}]: {f['evidence']} -> {f['how']}" for f in fs))
        ths = [threading.Thread(target=one, args=(u,)) for u in todo]
        for t in ths:
            t.start()
            time.sleep(1.1)
        for t in ths:
            t.join()
        if not notes:
            break
        for uid, text in notes.items():
            sent[uid] = sent.get(uid, 0) + text.count("\n- ") + 1
        nd = folder / f"review-notes-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{n}"
        nd.mkdir(parents=True, exist_ok=True)
        codes = _refresh(slug, notes, nd, say, launcher, source="a review of what the unit left, R89")
        todo = [u for u, c in codes.items() if c == 0]
        if not todo:
            break
    return sent


# ---- dig-a's code before and after a run, without touching the checkout's index ------------------------------------------------------

def _git(args: list[str], env=None, inp: str | None = None) -> str:
    from .runner import REPO
    r = subprocess.run(["git", *args], cwd=REPO, env=env, input=inp, capture_output=True, text=True)
    if r.returncode:
        raise lib.FolioError(f"git {' '.join(args[:3])}: {r.stderr.strip()[:400]}")
    return r.stdout


def code_tree() -> str:
    """A git tree of dig-a's code, docs and tests as they stand in the working directory (the real index is not touched)."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        _git(["read-tree", "HEAD"], env)
        from .runner import REPO
        here = [p for p in CODE_PATHS if (REPO / p).exists() or _git(["ls-tree", "HEAD", "--", p]).strip()]
        if here:
            _git(["add", "-A", "--", *here], env)
        return _git(["write-tree"], env).strip()


def code_diff(a: str, b: str) -> str:
    return _git(["diff", "--binary", a, b, "--", *CODE_PATHS])


def take_back(before: str, after: str) -> None:
    """Undo exactly what a run changed in dig-a's code (the patch from `after` back to `before`), in the working directory."""
    patch = code_diff(after, before)
    if patch.strip():
        _git(["apply", "--whitespace=nowarn", "-"], inp=patch)


def _in_parallel() -> list[str]:
    """The suite on several processes where pytest-xdist is installed (about 50 s against 3 min here): each test has its own library."""
    import importlib.util
    return ["-n", str(min(12, os.cpu_count() or 2))] if importlib.util.find_spec("xdist") else []


def tests_pass() -> tuple[bool, str]:
    from .runner import REPO
    r = subprocess.run([str(REPO / ".venv" / "bin" / "python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_in_parallel()], cwd=REPO,
                       capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    return r.returncode == 0, (r.stdout.strip().splitlines() or [""])[-1][:300]


# ---- the loop -----------------------------------------------------------------------------------------------------------------------

def _units_phase(slug: str, want: int, note, say, launcher=None) -> int:
    """Run units (waves, with the steps the harness asks for between them) until `want` more are accepted or nothing can start."""
    from . import harness as H, runner
    done0 = {u for u, x in H.state(slug)[1].items() if x["state"] == "done"}
    idle = 0
    while idle < 2:
        got = len({u for u, x in H.state(slug)[1].items() if x["state"] == "done"} - done0)
        if got >= want:
            break
        if H.project_gate():
            say("a project step is due: running it")
            if runner.run_project(say=say, launcher=launcher):
                break
            continue
        try:
            kind, _ = runner.choose(slug, None)
        except lib.FolioError as e:
            say(f"no more units: {e}")
            break
        before = len([1 for x in H.state(slug)[1].values() if x["state"] == "done"]), len(H.events(slug))
        if kind == "unit":
            h, _, since = H.state(slug)
            runner.run_wave(slug, min(max(1, H.wave_of(h) - since), want - got), note=note, say=say, launcher=launcher)
        else:
            runner.run_one(slug, None, step=kind == "step", note=note, say=say, launcher=launcher)
        now = len([1 for x in H.state(slug)[1].values() if x["state"] == "done"])
        idle = 0 if (now > before[0] or kind != "unit") and len(H.events(slug)) > before[1] else idle + 1
    if H.gate(slug) and not H.project_gate():
        runner.run_one(slug, None, step=True, note=note, say=say, launcher=launcher)
    return len({u for u, x in H.state(slug)[1].items() if x["state"] == "done"} - done0)


def _refresh(slug: str, tasks: dict, folder: Path, say, launcher=None, source: str = "the triage of what the book's units left, R89") -> dict:
    """One refresh run per unit, its note the tasks named for it; up to four at a time. {unit: exit code}."""
    from . import runner
    codes: dict = {}
    sem = threading.Semaphore(max(1, int(os.environ.get("DIGA_PARALLEL") or 4)))          # runs at a time (DIGA_PARALLEL)

    def one(uid, text):
        note = folder / f"note-{uid}.md"
        note.write_text(f"Your refresh has this to do besides its list (from {source}):\n\n" + text
                        + "\n\nEvery cell you could not settle stays as it is, with one line in your report on why.", encoding="utf-8")
        with sem:
            try:
                codes[uid] = runner.run_one(slug, uid, refresh=True, note=str(note), say=say, launcher=launcher)
            except Exception as e:          # noqa: BLE001  (one refresh failing does not stop the others)
                say(f"refresh of {uid} failed: {type(e).__name__}: {e}")
                codes[uid] = 4
    ths = [threading.Thread(target=one, args=kv) for kv in tasks.items()]
    for t in ths:
        t.start()
        time.sleep(0.3)
    for t in ths:
        t.join()
    return codes


def _in(root, args: list[str], env=None, inp: str | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=root, env=env, input=inp, capture_output=True, text=True)
    if r.returncode:
        raise lib.FolioError(f"git {' '.join(args[:3])} in {root}: {r.stderr.strip()[:400]}")
    return r.stdout


def copies_dir() -> Path:
    """Where the copies of dig-a's code stand while their runs work: outside the repository, so that a commit made meanwhile cannot
    pick one up (DIGA_COPIES, else ~/.cache/dig-a/code)."""
    d = Path(os.environ.get("DIGA_COPIES") or Path.home() / ".cache" / "dig-a" / "code")
    d.mkdir(parents=True, exist_ok=True)
    return d


GONE = "the code copy was removed while the run worked"


def owner_mark(root: Path) -> Path:
    """The mark beside a copy saying whose it is ({slug, loop, pid}): beside it, not in it, so that it is never part of the change
    and is written before the copy exists (a loop that starts meanwhile never sees a copy without its owner)."""
    return root.with_name(root.name + ".owner.json")


def _process_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def _loop_running(owner: dict) -> bool:
    """The loop that made a copy is still at work: the process that made it is there and the loop still holds its lock (the pid
    alone could be taken by another process since; the lock alone says nothing of a copy made by a run outside a loop)."""
    from . import runner
    if not _process_alive(owner.get("pid")):
        return False
    if owner.get("slug") and owner.get("loop"):
        return runner.locked(owner["slug"], "settle") == owner["loop"]
    return True


def _any_loop_running(but: str | None = None) -> bool:
    """A settle loop holds its lock on some book (but `but`, the book of the loop that asks)."""
    from . import runner
    root = runner.runs_root()
    if not root.is_dir():
        return False
    return any(runner.locked(p.parent.parent.name, "settle") for p in root.glob("*/.locks/settle.lock") if p.parent.parent.name != but)


def clear_copies(own: str | None = None) -> None:
    """Copies a stopped loop left behind are dropped, with git's record of them. A copy whose loop is still running (another book's
    loop, started earlier) is left alone: its run is working in it. A copy without an owner's mark (made before copies had one)
    is dropped only when no loop is running at all (but the one starting, on book `own`)."""
    import shutil
    d = copies_dir()
    anyone = None
    for p in sorted(d.iterdir()):
        if p.name.endswith(".owner.json"):
            if not p.with_name(p.name[:-len(".owner.json")]).exists():
                try:
                    alive = _loop_running(json.loads(p.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    alive = False
                if not alive:
                    p.unlink(missing_ok=True)
            continue
        mark = owner_mark(p)
        if mark.exists():
            try:
                if _loop_running(json.loads(mark.read_text(encoding="utf-8"))):
                    continue
            except (OSError, ValueError):
                pass
        else:
            if anyone is None:
                anyone = _any_loop_running(own)
            if anyone:
                continue
        drop_copy(p)
        shutil.rmtree(p, ignore_errors=True)
        mark.unlink(missing_ok=True)
    try:
        _git(["worktree", "prune"])
    except lib.FolioError:
        pass


def whole(root: Path) -> bool:
    """The copy is still there to read and test (a loop that started meanwhile, on an older dig-a, may have removed it)."""
    return root.is_dir() and (root / "src").is_dir() and (root / ".git").exists()


def left_patch(run: dict) -> Path | None:
    """The newest non-empty patch a run left in its run folder (*.diff, *.patch), or None."""
    d = Path(run.get("dir") or "")
    if not d.is_dir():
        return None
    found = [p for p in [*d.glob("*.diff"), *d.glob("*.patch")] if p.is_file() and p.read_text(errors="replace", encoding="utf-8").strip()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def copy_of_code(where: Path, owner: dict | None = None) -> tuple[Path, str]:
    """A copy of dig-a's code as it stands now (uncommitted work included) for one run to change: a git worktree without the
    library, at a commit made of the present code. (the copy, that commit). `owner` ({slug, loop}) is marked beside the copy,
    with this process's pid, before the copy is made: another loop's start leaves it while this one runs."""
    from .runner import REPO
    if owner is not None:
        owner_mark(where).write_text(json.dumps({**owner, "pid": os.getpid()}), encoding="utf-8")
    base = _git(["commit-tree", code_tree(), "-p", "HEAD", "-m", "dig-a's code when the run started"],
                {**os.environ, "GIT_AUTHOR_NAME": "dig-a", "GIT_AUTHOR_EMAIL": "dig-a@localhost", "GIT_COMMITTER_NAME": "dig-a", "GIT_COMMITTER_EMAIL": "dig-a@localhost"}).strip()
    _git(["worktree", "add", "--detach", "--no-checkout", str(where), base])
    _in(where, ["sparse-checkout", "set", "--no-cone", "/*", "!/library/"])
    _in(where, ["checkout", "--detach", base])
    if (REPO / ".venv").exists() and not (where / ".venv").exists():
        (where / ".venv").symlink_to(REPO / ".venv")
    return where, base


def copy_change(root: Path, base: str) -> str:
    """What a run changed in its copy, as a patch against the code it started from."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        _in(root, ["read-tree", base], env)
        here = [p for p in CODE_PATHS if (root / p).exists()]
        if here:
            _in(root, ["add", "-A", "--", *here], env)
        tree = _in(root, ["write-tree"], env).strip()
    return _in(root, ["diff", "--binary", base, tree, "--", *CODE_PATHS])


def drop_copy(root: Path) -> None:
    try:
        _git(["worktree", "remove", "--force", str(root)])
    except lib.FolioError:
        pass
    owner_mark(root).unlink(missing_ok=True)


def tests_in(root: Path) -> tuple[bool, str]:
    """The whole suite in a copy: (passed, its last line). A copy removed before or while the tests ran says so (GONE), not
    pytest's INTERNALERROR."""
    from .runner import REPO
    if not whole(root):
        return False, GONE
    try:
        r = subprocess.run([str(REPO / ".venv" / "bin" / "python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_in_parallel()], cwd=root, capture_output=True,
                           text=True, env={**{k: v for k, v in os.environ.items() if k != "DIGA_RUN"}, "PYTHONPATH": f"{root}/src"})
    except FileNotFoundError:
        return False, GONE
    if not whole(root):
        return False, GONE
    return r.returncode == 0, (r.stdout.strip().splitlines() or [""])[-1][:300]


def _one_run(kind: str, root, prompt_text: str, why: str | None, say, launcher) -> dict:
    """A tool or judge run on a copy of the code (or on the repository when root is None), under a lock of its own."""
    from . import runner
    run = runner.new_run(kind, None, None, note=why and why[:2000])
    if root:
        run["root"] = str(root)
    if why:
        run["why"] = why
    prompt = runner.prompt_for(run, None, None, prompt_text)
    say(f"run {run['id']}: {kind} on {run['model']} ({run['dir']})")
    with runner.unit_lock(None, f"{kind}-{run['id']}", run["id"]):
        run["rc"] = runner.execute(run, prompt, launcher)
    runner.report(run, say)
    return run


def _tool_action(act: dict, folder: Path, n: int, say, launcher=None) -> dict:
    """A change to dig-a, made in a copy of the code of its own: a tool run, the tests, a judge on exactly what it changed.
    {kept, out, diff}: kept means the judge keeps it and it waits to be brought into the repository (land)."""
    from . import runner
    where = copies_dir() / f"{folder.parent.name}-{folder.name}-{n}"
    owner = {"slug": folder.parent.parent.name, "loop": folder.parent.name}
    root, base = copy_of_code(where, owner)
    try:
        task = (act["task"].strip() + "\n\nRules of this run: a general change with a test for it; do not edit src/diga/viewer_page/; measure over every "
                "book before and after and put the numbers in your report: write the measurement as each(el, st) and run it with "
                "`dig-a over SCRIPT` (all processors; a loop of your own over the library takes many minutes), in the background while you "
                "write the tests and docs; run the tests of what you touched, not the whole suite: the loop runs the whole suite once on "
                "your change when you finish, and takes the change back if it fails); if you find the change is not general or not needed, "
                "change nothing and say so (status done, with why).\n")
        (folder / f"task-{n}.md").write_text(task, encoding="utf-8")
        tool = _one_run("tool", root, task, None, say, launcher)
        if not whole(root):
            # the copy went while the run worked (a loop on an older dig-a cleared it): the run's patch, if it left one in its run
            # folder, is put on a fresh copy; else the action ends saying so
            p = left_patch(tool)
            if not p:
                return {"kept": False, "out": f"not kept: {GONE} (exit {tool['rc']}), and the run left no patch in its run folder {tool['dir']}"}
            import shutil
            drop_copy(root)
            shutil.rmtree(root, ignore_errors=True)
            root, base = copy_of_code(where, owner)
            try:
                _in(root, ["apply", "--whitespace=nowarn", "-"], inp=p.read_text(encoding="utf-8"))
            except lib.FolioError as e:
                return {"kept": False, "out": f"not kept: {GONE}; the patch it left ({p}) does not apply to the code as it is now: {str(e)[:300]}"}
            say(f"  {GONE}: its patch {p} is put on a fresh copy")
        try:
            change = copy_change(root, base)
        except (lib.FolioError, OSError):
            if whole(root):
                raise
            return {"kept": False, "out": f"not kept: {GONE} (exit {tool['rc']})"}
        if not change.strip():
            return {"kept": False, "out": f"the run changed nothing in dig-a (exit {tool['rc']}: {str(tool.get('why'))[:300]})"}
        diff = folder / f"change-{n}.diff"
        diff.write_text(change, encoding="utf-8")
        ok, tail = tests_in(root)
        if tool["rc"] or not ok:
            return {"kept": False, "out": "not kept: " + (f"the run ended with exit {tool['rc']}; " if tool["rc"] else "") + f"tests: {tail} (the change: {diff})"}
        judge = _one_run("judge", root, change[:150_000], act["what"] + "\n\n" + act.get("checked", "")
                         + f"\n\nThe whole test suite was run on this change a moment ago, in this copy of the code, and passed ({tail}). Do not run "
                         "it again; run single tests only where you want to probe something.", say, launcher)
        v = runner.last_verdict(judge["id"])
        if judge["rc"] == 0 and v and v.get("verdict") == "keep-in-dig-a":
            rest = (v.get("what_instead") or "").strip()
            return {"kept": True, "diff": diff, "out": f"kept (judge {judge['id']}): {v.get('summary', '')[:300]}"
                    + (f" Left to do, says the judge: {rest[:400]}" if rest.lower() not in ("", "none", "nothing", "n/a") else "")}
        return {"kept": False, "out": (f"not kept: judge {judge['id']} says {v.get('verdict')}: {v.get('summary', '')[:300]} Instead: {v.get('what_instead', '')[:500]}"
                                       if v else f"not kept: the judge gave no verdict (exit {judge['rc']})") + f" (the change: {diff})"}
    finally:
        drop_copy(root)


def land(results: list[dict], folder: Path, say, launcher=None) -> None:
    """Bring the kept changes into the repository, one after another. One that no longer applies as it is (another kept change
    touched the same lines) is put in by a short tool run; the tests then run once on the whole. A result that cannot be
    brought in, or breaks the tests, is taken back and says so."""
    kept = [r for r in results if r.get("kept")]
    if not kept:
        return
    # one loop at a time brings changes into the repository: loops on several books run side by side, and two of them applying
    # patches and running the suite at once would take back each other's work
    from . import filelock, runner
    lockf = open(runner.runs_root() / ".landing.lock", "w", encoding="utf-8")
    filelock.lock(lockf)
    try:
        _land(kept, folder, say, launcher)
    finally:
        filelock.unlock(lockf)
        lockf.close()


def _land(kept: list[dict], folder: Path, say, launcher=None) -> None:
    start = code_tree()
    for r in kept:
        patch = Path(r["diff"]).read_text(encoding="utf-8")
        try:
            _git(["apply", "--whitespace=nowarn", "--check", "-"], inp=patch)
            _git(["apply", "--whitespace=nowarn", "-"], inp=patch)
        except lib.FolioError:
            before = code_tree()
            m = _one_run("tool", None, f"A change to dig-a was made on a copy of the code and kept by a judge; meanwhile another kept change touched the same "
                         f"lines, so its patch no longer applies as it is. Put it into the code as it stands now: the patch is {r['diff']} "
                         "(`git apply --3way` may help; you may not commit). Change nothing beyond what the patch does; resolve overlaps so that "
                         "both changes hold; run the tests of the files you touched.", None, say, launcher)
            if m["rc"]:
                take_back(before, code_tree())
                r.update(kept=False, out=r["out"] + f" — but it could not be brought into the repository beside the other changes (run {m['id']}); its patch: {r['diff']}")
    ok, tail = tests_pass()
    if not ok:
        take_back(start, code_tree())
        for r in kept:
            r.update(kept=False, out=r["out"] + f" — but with the round's kept changes together the tests fail ({tail}): all taken back; patches in {folder}")


def run(slug: str, units: int = 0, rounds: int = 3, note=None, dry_run=False, say=print, launcher=None, catch_up: bool = True) -> int:
    """`dig-a harness run SLUG --until-settled`: 0 settled (nothing left an agent could do), 3 stopped before that."""
    from . import harness as H, runner
    slug = lib.source(slug)["slug"]
    lid = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-settle"
    folder = runner.runs_root() / slug / lid
    if dry_run:
        L = leftovers(slug)
        b = behind_now(slug) if catch_up else {}
        say(f"dry run: up to {units} units first, then " + (f"a refresh of the {len(b)} accepted units that are behind dig-a as it is now, then " if b else "")
            + f"up to {rounds} rounds of triage and runs. What is left now:", *left_lines(L, 2))
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    state = {"id": lid, "slug": slug, "started": lib.now(), "rounds": [], "units_asked": units}
    save = lambda: (folder / "loop.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    why_end, last = "the rounds ran out", None
    with runner.unit_lock(slug, "settle", lid):
        clear_copies(own=slug)
        if units:
            state["units_done"] = _units_phase(slug, units, note, say, launcher)
            save()
        # first, every accepted unit that is behind dig-a as it is now is brought up to date (its refresh list): what is left is
        # then judged on pages that have what today's dig-a gives them, and a book done long ago is not triaged as it was then
        if catch_up:
            behind = behind_now(slug)
            if behind:
                say(f"{len(behind)} accepted units are behind dig-a as it is now (" + ", ".join(f"{k} {v}" for k, v in sorted(
                    {k: sum(c.get(k, 0) for c in behind.values()) for c0 in behind.values() for k in c0}.items(), key=lambda kv: -kv[1])) + "): refreshing them")
                (folder / "catch-up").mkdir(exist_ok=True)
                codes = _refresh(slug, {u: "Bring the unit up to date with dig-a as it is now: the list `dig-a harness refresh` prints is the work."
                                        for u in behind}, folder / "catch-up", say, launcher, source="the loop, before its triage: R89")
                state["caught_up"] = {"behind": behind, "refreshed": codes, "still_behind": behind_now(slug)}
                say(f"  {sum(1 for c in codes.values() if c == 0)} of {len(codes)} refreshed; {len(state['caught_up']['still_behind'])} units still have items on their list")
                save()
        _out = H.read_outside_units(slug)
        if _out:
            say(f"{len(_out)} read pages of {slug} belong to no unit (pdf {H._spans(_out)}): this loop does not see them; a book step gives them units")
            state["read_outside_units"] = _out
        for r in range(1, rounds + 1):
            L = leftovers_now(slug)
            rd = folder / f"round-{r}"
            rd.mkdir(exist_ok=True)
            (rd / "leftovers.json").write_text(json.dumps(L, ensure_ascii=False, indent=1), encoding="utf-8")
            say(f"round {r}: {L['total']} entries left, {len(L['complaints'])} complaints open")
            tr = runner.new_run("triage", slug, None)
            prompt = runner.prompt_for(tr, None, runner._read(note), triage_brief(slug, L, str(rd / "leftovers.json"), history(slug)))
            say(f"run {tr['id']}: triage on {tr['model']} ({tr['dir']})")
            rc = runner.execute(tr, prompt, launcher)
            runner.report(tr, say)
            acts = (tr.get("result") or {}).get("actions") if rc == 0 else None
            if acts is None:
                why_end = f"the triage of round {r} gave no answer (run {tr['id']})"
                break
            (rd / "triage.json").write_text(json.dumps(tr["result"], ensure_ascii=False, indent=1), encoding="utf-8")
            last = tr["result"]
            todo = [a for a in acts if a["who"] in ("book", "dig-a") and a.get("task", "").strip()][:PER_ROUND]
            rec = {"round": r, "left": L["total"], "complaints": len(L["complaints"]), "triage": tr["id"], "actions": []}
            state["rounds"].append(rec)
            if not todo:
                why_end = "settled"
                save()
                break
            refresh: dict = {}
            made: dict = {}          # the changes to dig-a of the round, each in its own copy of the code, at the same time
            ths = []
            for n, a in enumerate(todo, 1):
                if a["who"] == "dig-a":
                    def go(n=n, a=a):
                        try:
                            made[n] = _tool_action(a, rd, n, say, launcher)
                        except Exception as e:          # noqa: BLE001  (one change failing does not stop the others)
                            made[n] = {"kept": False, "out": f"the run failed: {type(e).__name__}: {e}"[:400]}
                    ths.append(threading.Thread(target=go))
                    ths[-1].start()
                    time.sleep(1.1)          # run ids are by the second
            for t in ths:
                t.join()
            land([made[n] for n in sorted(made)], rd, say, launcher)
            for n, a in enumerate(todo, 1):
                if a["who"] == "dig-a":
                    kept, out = made[n]["kept"], made[n]["out"]
                    units_ = a.get("units") or [] if kept else []
                    text = (f"dig-a changed for this: {a['what']}\nBring your unit's pages up to date with it, and settle what it now lets you settle "
                            f"(class: {a['class']}).")
                else:
                    out, units_, text = "refresh runs: ", a.get("units") or [], a["task"].strip()
                known = {u for u, x in H.state(slug)[1].items() if x["state"] == "done"}
                for u in units_:
                    if u in known:
                        refresh[u] = (refresh.get(u, "") + "\n\n" + text).strip()
                rec["actions"].append({"who": a["who"], "class": a["class"], "what": a["what"], "count": a.get("count"), "units": units_, "outcome": out})
                say(f"  {a['who']}: {a['class']}: {out}")
                save()
            codes = _refresh(slug, refresh, rd, say, launcher) if refresh else {}
            sooner = [f"- {a['sooner'].strip()} (seen in: {a['class'][:120]})" for a in todo if (a.get("sooner") or "").strip()]
            if sooner and any(c == 0 for c in codes.values()):      # a book step folds the rules into the book's instructions
                (rd / "sooner.md").write_text("The triage of what this book's units left behind (R89) says these rules would have made the units settle it "
                                              "themselves. Fold each into the brief where it belongs (one rule, one place; strengthen a rule that is there "
                                              "rather than add a copy; no story of what happened), or say in your report why it does not belong:\n\n" + "\n".join(sooner) + "\n", encoding="utf-8")
                try:
                    rec["step"] = runner.run_one(slug, None, step=True, note=str(rd / "sooner.md"), say=say, launcher=launcher)
                except lib.FolioError as e:
                    rec["step"] = str(e)[:300]
            after = leftovers_now(slug)
            was, now = like_totals(L, after)          # counted the same way, though dig-a changed in the round
            rec.update(refreshed=codes, left_after=after["total"], complaints_after=len(after["complaints"]), held=now >= was)
            for x in rec["actions"]:
                if x["who"] == "book":
                    x["outcome"] += ", ".join(f"{u} {'accepted' if codes.get(u) == 0 else 'exit ' + str(codes.get(u))}" for u in x["units"]) or "no accepted unit named"
                x["outcome"] += f" (entries left: {L['total']} -> {after['total']}" + (
                    f"; the second counts each page once, the first once per unit: {was} -> {now} counted alike)" if (was, now) != (L["total"], after["total"]) else ")")
                lib.append_jsonl(history_path(slug), lambda ex, x=x: {"at": lib.now(), "loop": lid, "round": r, **x})
            save()
            if rec["held"] and len(after["complaints"]) >= len(L["complaints"]) and r > 1 \
                    and state["rounds"][-2].get("held", state["rounds"][-2].get("left_after", 0) >= state["rounds"][-2]["left"]):
                why_end = "two rounds in a row left as much as they found"
                break
    state.update(ended=lib.now(), why=why_end)
    save()
    final = leftovers_now(slug)
    lines = [f"# {slug}: what is left after the loop {lid}", "", f"Ended: {why_end}. {final['total']} entries wait on {final['pages']} pages; "
             f"{len(final['complaints'])} complaints open.", ""]
    for rec in state["rounds"]:
        lines.append(f"- round {rec['round']}: {rec['left']} entries" + (f" -> {rec['left_after']}" if "left_after" in rec else ""))
        lines += [f"  - {x['who']}: {x['class']}: {x['outcome']}" for x in rec["actions"]]
    cu = state.get("caught_up")
    if cu:
        lines.insert(3, f"- before the rounds: {len(cu['behind'])} units were behind dig-a as it is now; {sum(1 for c in cu['refreshed'].values() if c == 0)} refreshed"
                     + (f"; still with items on their list: {', '.join(cu['still_behind'])}" if cu["still_behind"] else "; all up to date"))
    if last:
        for who, title in (("person", "For a person"), ("coordinator", "For the coordinator's session")):
            mine = [a for a in last["actions"] if a["who"] == who]
            if mine:
                lines += ["", f"## {title}"] + [f"- {a['count']} × {a['class']}: {a['what']}" for a in mine]
        if why_end != "settled":
            mine = [a for a in last["actions"] if a["who"] in ("book", "dig-a")]
            lines += ["", "## Still for agents (the loop stopped before these)"] + [f"- {a['who']}: {a['count']} × {a['class']}: {a['what']}" for a in mine]
        lines += ["", "Triage's summary: " + last.get("summary", ""), "Not verified: " + last.get("not_verified", "")]
    (folder / "settled.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(*lines, f"({folder / 'settled.md'})")
    return 0 if why_end == "settled" else 3
