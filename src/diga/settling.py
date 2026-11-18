"""Until nothing is left that an agent can settle (R89).

Units are run once and handed in; what they leave (doubts, figures the OCR reads otherwise, misprints kept, complaints about dig-a or
the book) used to wait for whoever read the summary. Here it does not: after the units, a triage run looks at everything left on the
accepted pages and says, class by class, who can settle it:

  book         this book's agents, with what dig-a already has: a refresh run of the units named, with the task as its note
  dig-a        a general tool is missing or wrong: a tool run makes the change, the tests must pass and a judge must keep it
               (else the change is taken back, exactly), then the units named are refreshed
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
                "checked": {"type": "string", "description": "the cases you looked at (refs) and, for dig-a, what you checked in its code and docs"},
            },
            "required": ["who", "class", "count", "what", "task", "units", "checked"]}},
        "summary": {"type": "string"},
        "not_verified": {"type": "string"},
    },
    "required": ["actions", "summary", "not_verified"],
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


def leftovers(slug: str) -> dict:
    """Everything that waits on the pages of the book's accepted units, by class, and the book's open complaints."""
    from . import harness as H, viewer
    h, st, _ = H.state(slug)
    classes: dict = {}
    pages = 0
    for uid, u in st.items():
        if u["state"] != "done" or u["unit"].get("kind") == "plan":
            continue
        for p in u["unit"].get("pages") or []:
            pages += 1
            try:
                att = viewer.attention(slug, p)
            except Exception as ex:          # noqa: BLE001  (a page that cannot be listed is itself a leftover)
                att = {"entries": [{"kind": f"page not listable ({type(ex).__name__})", "ref": f"{slug}/p{p}"}]}
            for e in att["entries"]:
                c = classes.setdefault(class_of(e), {"n": 0, "units": {}, "cells": []})
                c["n"] += 1
                c["units"][uid] = c["units"].get(uid, 0) + 1
                c["cells"].append({k: e[k] for k in ("ref", "row", "col", "value", "ocr", "use", "what", "id", "label") if e.get(k) not in (None, "")})
    comp = [{"id": c["id"], "scope": c.get("scope"), "text": c.get("text"), "claim": H.claim_mark(c).strip()}
            for c in H.complaints(slug).values() if H.is_open(c)]
    return {"slug": slug, "at": lib.now(), "pages": pages, "total": sum(c["n"] for c in classes.values()),
            "classes": dict(sorted(classes.items(), key=lambda kv: -kv[1]["n"])), "complaints": comp,
            "unfiled_harness_lines": len(H.unfiled(slug))}


def leftovers_now(slug: str) -> dict:
    """`leftovers`, computed by dig-a as it stands on disk now: in a new process, because a run of the loop may have changed
    dig-a's code since this process loaded it (what is listed for a person is decided by that code)."""
    import sys
    from .runner import REPO
    r = subprocess.run([sys.executable, "-c", "import json, sys\nfrom diga import settling\nprint(json.dumps(settling.leftovers(sys.argv[1])))", slug],
                       cwd=REPO, capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    if r.returncode:
        raise lib.FolioError(f"what is left on {slug} could not be listed: {r.stderr.strip()[-400:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def left_lines(L: dict, examples: int = 6) -> list[str]:
    out = [f"{L['total']} entries wait on {L['pages']} pages of accepted units; {len(L['complaints'])} complaints are open."]
    for name, c in L["classes"].items():
        out.append(f"- {c['n']} × {name} (units: " + ", ".join(f"{u} {n}" for u, n in sorted(c["units"].items())) + ")")
        for x in c["cells"][:examples]:
            out.append("    " + "/".join(str(x[k]) for k in ("ref", "row", "col") if x.get(k)) + ": "
                       + "; ".join(f"{k} {x[k]!r}" for k in ("value", "ocr", "use", "what") if x.get(k))[:260])
    for c in L["complaints"]:
        out.append(f"- complaint {c['id']} ({c['scope']}) {c['claim']}: {str(c['text'])[:400]}")
    return out


# ---- the triage ---------------------------------------------------------------------------------------------------------------------

def history_path(slug: str) -> Path:
    from . import runner
    return runner.runs_root() / slug / "settle-history.jsonl"


def history(slug: str) -> list[dict]:
    p = history_path(slug)
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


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
        "Not the viewer's page (src/diga/viewer.html): that is `coordinator`. The change is kept only if the tests pass and an "
        "independent judge finds it general; name the units to refresh once it is kept.",
        "- person: no print in the book and no tool could settle it: a person's eyes on the scan, or the maintainer's decision. Say why "
        "in one line a reader understands, and what the person should do.",
        "- coordinator: needs the maintainer's own session (the viewer's page, a rule for every book's hand-in, spending). One line.",
        "",
        f"Rank `book` and `dig-a` actions by entries settled for their cost; the first {PER_ROUND} are run this round. An action that "
        "would settle a handful of cells at the price of a run over every unit is not worth it: leave those cells to a person and say so. "
        "Name no `book` or `dig-a` action when nothing an agent could do is left: that ends the loop, so say it only when it is true.",
        "",
        "What was tried before (do not propose again what was done or judged not useful, unless you say what is different):",
        *([f"- round {x.get('round')}, {x.get('who')}: {x.get('class')}: {str(x.get('what'))[:200]} -> {str(x.get('outcome'))[:400]}" for x in hist[-40:]] or ["- nothing yet"]),
    ])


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


def tests_pass() -> tuple[bool, str]:
    from .runner import REPO
    r = subprocess.run([str(REPO / ".venv" / "bin" / "python"), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], cwd=REPO,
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
            runner.run_wave(slug, min(max(1, h["book"].get("wave", 4) - since), want - got), note=note, say=say, launcher=launcher)
        else:
            runner.run_one(slug, None, step=kind == "step", note=note, say=say, launcher=launcher)
        now = len([1 for x in H.state(slug)[1].values() if x["state"] == "done"])
        idle = 0 if (now > before[0] or kind != "unit") and len(H.events(slug)) > before[1] else idle + 1
    if H.gate(slug) and not H.project_gate():
        runner.run_one(slug, None, step=True, note=note, say=say, launcher=launcher)
    return len({u for u, x in H.state(slug)[1].items() if x["state"] == "done"} - done0)


def _refresh(slug: str, tasks: dict, folder: Path, say, launcher=None) -> dict:
    """One refresh run per unit, its note the tasks named for it; up to four at a time. {unit: exit code}."""
    from . import runner
    codes: dict = {}
    sem = threading.Semaphore(4)

    def one(uid, text):
        note = folder / f"note-{uid}.md"
        note.write_text("Your refresh has this to do besides its list (from the triage of what the book's units left, R89):\n\n" + text
                        + "\n\nEvery cell you could not settle stays as it is, with one line in your report on why.")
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


def _tool_action(act: dict, folder: Path, n: int, say, launcher=None) -> tuple[bool, str]:
    """A change to dig-a: a tool run, the tests, a judge on exactly what it changed. (kept, what happened); not kept: taken back."""
    from . import runner
    task = folder / f"task-{n}.md"
    task.write_text(act["task"].strip() + "\n\nRules of this run: a general change with a test for it; do not edit src/diga/viewer.html; "
                    "measure over every book before and after and put the numbers in your report; if you find the change is not general "
                    "or not needed, change nothing and say so (status done, with why).\n")
    before = code_tree()
    rc = runner.run_project(task=str(task), say=say, launcher=launcher)
    after = code_tree()
    if after == before:
        return False, f"the run changed nothing in dig-a (exit {rc})"
    diff = folder / f"change-{n}.diff"
    diff.write_text(code_diff(before, after))
    ok, tail = tests_pass()
    if rc or not ok:
        take_back(before, after)
        return False, f"taken back: " + (f"the run ended with exit {rc}; " if rc else "") + f"tests: {tail} (the change: {diff})"
    seen: list = []
    jrc = runner.run_judge([], act["what"] + "\n\n" + act.get("checked", ""), change_file=str(diff), launcher=launcher, say=lambda *a: (seen.extend(a), say(*a)))
    rid = next((w.split()[1].rstrip(":") for w in map(str, seen) if w.startswith("run ")), None)
    v = runner.last_verdict(rid) if rid else None
    if jrc == 0 and v and v.get("verdict") == "keep-in-dig-a":
        return True, f"kept (judge {rid}): {v.get('summary', '')[:300]}" + (f" Left to do, says the judge: {v['what_instead'][:400]}" if (v.get("what_instead") or "").strip().lower() not in ("", "none", "nothing", "n/a") else "")
    take_back(before, after)
    return False, (f"taken back: judge {rid} says {v.get('verdict')}: {v.get('summary', '')[:300]} Instead: {v.get('what_instead', '')[:500]}"
                   if v else f"taken back: the judge gave no verdict (exit {jrc})") + f" (the change: {diff})"


def run(slug: str, units: int = 0, rounds: int = 3, note=None, dry_run=False, say=print, launcher=None) -> int:
    """`dig-a harness run SLUG --until-settled`: 0 settled (nothing left an agent could do), 3 stopped before that."""
    from . import harness as H, runner
    slug = lib.source(slug)["slug"]
    lid = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-settle"
    folder = runner.runs_root() / slug / lid
    if dry_run:
        L = leftovers(slug)
        say(f"dry run: up to {units} units first, then up to {rounds} rounds of triage and runs. What is left now:", *left_lines(L, 2))
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    state = {"id": lid, "slug": slug, "started": lib.now(), "rounds": [], "units_asked": units}
    save = lambda: (folder / "loop.json").write_text(json.dumps(state, ensure_ascii=False, indent=1))
    why_end, last = "the rounds ran out", None
    with runner.unit_lock(slug, "settle", lid):
        if units:
            state["units_done"] = _units_phase(slug, units, note, say, launcher)
            save()
        for r in range(1, rounds + 1):
            L = leftovers_now(slug)
            rd = folder / f"round-{r}"
            rd.mkdir(exist_ok=True)
            (rd / "leftovers.json").write_text(json.dumps(L, ensure_ascii=False, indent=1))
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
            (rd / "triage.json").write_text(json.dumps(tr["result"], ensure_ascii=False, indent=1))
            last = tr["result"]
            todo = [a for a in acts if a["who"] in ("book", "dig-a") and a.get("task", "").strip()][:PER_ROUND]
            rec = {"round": r, "left": L["total"], "complaints": len(L["complaints"]), "triage": tr["id"], "actions": []}
            state["rounds"].append(rec)
            if not todo:
                why_end = "settled"
                save()
                break
            refresh: dict = {}
            for n, a in enumerate(todo, 1):
                if a["who"] == "dig-a":
                    kept, out = _tool_action(a, rd, n, say, launcher)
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
            after = leftovers_now(slug)
            rec.update(refreshed=codes, left_after=after["total"], complaints_after=len(after["complaints"]))
            for x in rec["actions"]:
                if x["who"] == "book":
                    x["outcome"] += ", ".join(f"{u} {'accepted' if codes.get(u) == 0 else 'exit ' + str(codes.get(u))}" for u in x["units"]) or "no accepted unit named"
                x["outcome"] += f" (entries left: {L['total']} -> {after['total']})"
                lib.append_jsonl(history_path(slug), lambda ex, x=x: {"at": lib.now(), "loop": lid, "round": r, **x})
            save()
            if after["total"] >= L["total"] and len(after["complaints"]) >= len(L["complaints"]) and r > 1 \
                    and state["rounds"][-2].get("left_after", 0) >= state["rounds"][-2]["left"]:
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
    if last:
        for who, title in (("person", "For a person"), ("coordinator", "For the coordinator's session")):
            mine = [a for a in last["actions"] if a["who"] == who]
            if mine:
                lines += ["", f"## {title}"] + [f"- {a['count']} × {a['class']}: {a['what']}" for a in mine]
        if why_end != "settled":
            mine = [a for a in last["actions"] if a["who"] in ("book", "dig-a")]
            lines += ["", "## Still for agents (the loop stopped before these)"] + [f"- {a['who']}: {a['count']} × {a['class']}: {a['what']}" for a in mine]
        lines += ["", "Triage's summary: " + last.get("summary", ""), "Not verified: " + last.get("not_verified", "")]
    (folder / "settled.md").write_text("\n".join(lines) + "\n")
    say(*lines, f"({folder / 'settled.md'})")
    return 0 if why_end == "settled" else 3
