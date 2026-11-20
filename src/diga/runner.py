"""dig-a runs the agents (R24, R57): scripts decide who runs, on which model, with which prompt and what it may touch.

`dig-a harness run SLUG [UNIT] [--wave] [--step] [--refresh] [--comments] [--note FILE] [--dry-run]` and `dig-a project run [--task FILE]` launch
headless Claude Code (`claude -p`) with:
- the model, effort and budget of the kind of run, from harness-run.toml (src/diga, overridden key by key by library/harness-run.toml);
- a prompt dig-a builds: fixed rules (appended to the system prompt, with AGENTS.md) and the brief `harness next` would print,
  plus the coordinator's `--note FILE` (book context: purpose, what exists);
- a run folder library/runs/<slug>/<run id>/ (run.json, prompt.md, transcript.jsonl, stderr.log, report.md), a lock per unit,
  the session id, token use and cost, and the outcome read from the harness log (was the unit accepted by this run?);
- a run token: DIGA_RUN=<run id> in the agent's environment. Commands that change a book refuse without a token for that book
  (`gate_check`, called once from cli.main), so a chat session can start runs and read, and nothing else.

Exit codes: 0 accepted (or, for a tool run, the agent says done), 2 refused to start, 3 the agent ended and the unit was not
accepted, 4 the agent failed (no result, an error, the budget or the time limit), 5 the unit is locked by another run.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import tomllib
import uuid
from pathlib import Path

from . import lib

KINDS = ("plan", "unit", "refresh", "step", "project", "tool", "judge", "comments", "triage", "review")
LOOKS_ONLY = ("judge", "triage", "review")      # runs that read and answer: they change no book, no code, no docs
DEFAULT_CONFIG = Path(__file__).with_name("harness-run.toml")
REPO = Path(__file__).resolve().parents[2]

API_CREDENTIALS = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"}       # runs use the subscription, never the API key
KEPT_CLAUDE_VARIABLES = {"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_MAX_OUTPUT_TOKENS"}
UNATTENDED = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",      # CLAUDE.md speaks to the coordinator; a run gets AGENTS.md and its rules instead
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "DISABLE_AUTOUPDATER": "1",
    "BASH_DEFAULT_TIMEOUT_MS": str(10 * 60 * 1000),
    "BASH_MAX_TIMEOUT_MS": str(60 * 60 * 1000),
}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["done", "refused", "stuck"],
                   "description": "done: the finishing command accepted the work; refused: it refused and you could not fix it; stuck: you could not finish"},
        "summary": {"type": "string", "description": "what you did and measured, in a few lines"},
        "harness": {"type": "string", "description": "your report's harness: line"},
        "not_verified": {"type": "string", "description": "what you did not verify"},
    },
    "required": ["status", "summary", "harness", "not_verified"],
}


# R60: a judge run reads a proposed change (to dig-a, or to a book's method, hints, brief or check scripts) and says whether it is useful
# overall or ad hoc, and where it belongs. It changes nothing.
VERDICTS = ("keep-in-dig-a", "keep-in-book", "leave-to-units", "reject")
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS),
                    "description": "keep-in-dig-a: a general tool, or a pattern shown across books; keep-in-book: holds across this book, "
                                   "belongs in its method/hints/brief/checks/source.json; leave-to-units: a page's own matter, each unit's "
                                   "agent works it out on its page; reject: not useful, wrong, or harmful elsewhere"},
        "scope_seen": {"type": "string", "description": "where the pattern was actually seen: pages, units, books (with refs)"},
        "counter_examples": {"type": "string", "description": "pages or books where the change would be wrong or would change results, "
                                                              "found by looking (e.g. a space as thousands separator); 'none found' and where you looked"},
        "evidence": {"type": "string", "description": "what you measured or looked at (commands, counts, pages)"},
        "what_instead": {"type": "string", "description": "if not kept as proposed: what should be done instead, and where"},
        "summary": {"type": "string", "description": "the verdict and why, in a few lines"},
        "not_verified": {"type": "string", "description": "what you did not verify"},
    },
    "required": ["verdict", "scope_seen", "counter_examples", "evidence", "what_instead", "summary", "not_verified"],
}


class Busy(lib.FolioError):
    pass


# ---- config ------------------------------------------------------------------------------------------------------------------

def config() -> dict:
    cfg = tomllib.loads(DEFAULT_CONFIG.read_text())
    over = lib.home() / "harness-run.toml"
    if over.is_file():
        for sect, vals in tomllib.loads(over.read_text()).items():
            if isinstance(vals, dict):
                cfg.setdefault(sect, {}).update(vals)
    return cfg


def settings_for(kind: str, cfg: dict | None = None) -> dict:
    cfg = cfg or config()
    if kind not in KINDS:
        raise lib.FolioError(f"unknown kind of run {kind}: one of {', '.join(KINDS)}")
    # R93: agents served somewhere else (a model server inside a cluster job): one model does every kind of run
    model = os.environ.get("DIGA_AGENT_MODEL") or cfg["model"][kind]
    return {"model": model, "effort": cfg.get("effort", {}).get(kind), "budget": cfg.get("budget_usd", {}).get(kind) or 0,
            "timeout": int(cfg["run"].get("timeout_minutes", 240)) * 60}


# ---- runs on disk ---------------------------------------------------------------------------------------------------------------

def runs_root() -> Path:
    return lib.home() / "runs"


def run_dir(rid: str, slug: str | None) -> Path:
    return runs_root() / (slug or "_project") / rid


def find_run(rid: str) -> dict | None:
    if not rid or "/" in rid or rid.startswith("."):
        return None
    for p in runs_root().glob(f"*/{rid}/run.json"):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return None
    return None


def save_run(run: dict) -> None:
    d = Path(run["dir"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".run.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1))
    tmp.replace(d / "run.json")


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def active_run() -> tuple[dict | None, str | None]:
    """The run this process belongs to ($DIGA_RUN), or (None, why it is not valid)."""
    rid = os.environ.get("DIGA_RUN")
    if not rid:
        return None, None
    run = find_run(rid)
    if not run:
        return None, f"DIGA_RUN={rid} names no run in {runs_root()}"
    if run.get("status") != "running":
        return None, f"run {rid} has ended ({run.get('status')})"
    if not _alive(run.get("pid")):
        return None, f"run {rid} is no longer running (its runner, pid {run.get('pid')}, is gone)"
    return run, None


def agent_name(kind: str, model: str, slug: str | None, unit: str | None, rid: str) -> str:
    what = " ".join(x for x in (slug, unit if unit and kind != "step" else kind if kind in ("step", "project", "tool", "judge", "triage") else None) if x)
    if kind == "review":
        what = f"{slug}, review of {unit}"
    return f"claude subagent ({model}, {what}, run {rid})"


def new_run(kind: str, slug: str | None, unit: str | None, note: str | None = None, cfg: dict | None = None) -> dict:
    s = settings_for(kind, cfg)
    rid = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + "-".join(x for x in (unit if kind not in ("step", "project", "tool", "judge", "triage") else kind,) if x) \
        + "-" + secrets.token_hex(2)
    rid = re.sub(r"[^A-Za-z0-9_.-]+", "_", rid)
    run = {"id": rid, "kind": kind, "slug": slug, "unit": unit, "model": s["model"], "effort": s["effort"], "budget_usd": s["budget"],
           "timeout_s": s["timeout"], "by": agent_name(kind, s["model"], slug, unit, rid), "dir": str(run_dir(rid, slug)),
           "started": lib.now(), "status": "prepared", "pid": os.getpid(), "session_id": str(uuid.uuid4()),
           "note": note, "started_by": os.environ.get("FOLIO_BY") or os.environ.get("DIGA_BY") or os.environ.get("USER")}
    return run


# ---- the lock of a unit ---------------------------------------------------------------------------------------------------------

class unit_lock:
    """One run per unit at a time: an flock held by the runner for the whole run (freed at once if it is killed)."""

    def __init__(self, slug: str | None, unit: str, rid: str):
        self.path = runs_root() / (slug or "_project") / ".locks" / f"{unit}.lock"
        self.rid, self.f = rid, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.seek(0)
            held = self.f.read().strip()
            self.f.close()
            raise Busy(f"{self.path.stem} is being worked by run {held or '?'}: wait for it (dig-a harness runs)")
        self.f.seek(0)
        self.f.truncate()
        self.f.write(self.rid)
        self.f.flush()
        return self

    def __exit__(self, *exc):
        try:
            self.f.seek(0)
            self.f.truncate()
            fcntl.flock(self.f, fcntl.LOCK_UN)
        finally:
            self.f.close()


def locked(slug: str | None, unit: str) -> str | None:
    """The run holding a unit's lock, or None."""
    p = runs_root() / (slug or "_project") / ".locks" / f"{unit}.lock"
    if not p.exists():
        return None
    with open(p, "a+", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
            return None
        except OSError:
            f.seek(0)
            return f.read().strip() or "?"


# ---- what a run is given ------------------------------------------------------------------------------------------------------------

def finish_command(run: dict) -> str:
    rep = f"{run['dir']}/report.md"
    k, slug, unit = run["kind"], run["slug"], run["unit"]
    if k in ("plan", "unit"):
        return f"dig-a harness done {slug} {unit} --report {rep}"
    if k == "refresh":
        return f"dig-a harness done {slug} {unit} --refresh --report {rep}"
    if k == "comments":
        return f"dig-a harness done {slug} comments --report {rep}"
    if k == "step":
        return f"dig-a harness improve {slug} --what \"…\" --result \"…\" (the options it asks for)"
    if k == "project":
        return "dig-a project improve --what \"…\" --result \"…\" --expects \"…\" (--refresh-item KIND | --no-refresh-because \"…\")"
    if k == "judge":
        return "nothing: your final answer is the verdict (write it to " + f"{run['dir']}/verdict.md" + " too)"
    if k == "triage":
        return "nothing: your final answer is the list of actions (write your notes to " + rep + " too)"
    if k == "review":
        return "nothing: your final answer is the list of findings (write your notes to " + rep + " too)"
    return "nothing: your final answer is the report (write it to " + rep + " too)"


READERS_FIRST = (
    "- Read the print through dig-a's readers; your own eyes only in doubt (R108: pictures you open are the largest part of your "
    "context and of a run's cost). The order of evidence: (1) a reader on the whole table (`dig-a read`); (2) the readers again on "
    "a crop of each place in question (`dig-a crossread`); (3) your own eyes only where they still disagree or for what no reader "
    "can say. Never look before the reread on a crop, and never type a table's figures by eye in place of a reading. To check "
    "figures (a doubt, a held digit, a failing sum, cells your list names): `dig-a crossread CELL CELL …` (a row `REF/rNNN`, an element's held and doubted cells `REF --open`, a region `SLUG/pN --box …`): "
    "the vision model describes each cell as printed (characters, marks beside it, doubtful characters, what touches it), the local "
    "OCR reads it, both are compared with the stored value and the table's sums, and it says AGREE or LOOK and why, as text. Open a "
    "picture only for the cells it says LOOK and for what no reader answers (the layout, which column or line a figure belongs to); "
    "then the smallest crop that answers: one contact sheet of those cells (`dig-a view CELL CELL …`), never a ladder of page, "
    "region and box. --seen is always what you saw printed: the readers' agreement is no check against the print and is not "
    "recorded as one. Before you act on a reading you judge wrong, record the diagnosis as fields dig-a checks (R115: `dig-a diagnose REF --kind KIND --rows … --cols …` with `--crop \"DPI: rNNN/col=FIG …\"`, `--sum`, `--from-reading` or `--from-issue`); an adoption or an amend of 3+ cells that changes cells names it (`--answers iNNN`). Lines that slipped: `dig-a check` raises one check:slip doubt per run (`dig-a slips REF`); check the print on a line of it, then move the reader's figures (`dig-a slips REF --move iNNN --crop \"DPI: rNNN/col=FIG\"`), `dig-a reread REF --bands 12`, or confirm the table; never by typing the table.")


FACTS_FIRST = (
    "- What you record about a figure is fields, not a paragraph (R114): the arithmetic as an equation over cells dig-a checks "
    "(`--relation \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\"`; a sum that is off: `\"r001..r010 - r011 = 10\"`), the same figure "
    "elsewhere (`--same pN/PART/ROW/COL`), what a crop showed (`--crop \"700:[2]=9 what you saw\"`: a digit counts as seen only when named so), what readers read (`--read vlm=…`), the "
    "readings left (`--candidates \"6|0\"`), with the codes and claims as before, on decide, hold, confirm, fix and flag. `--use 1??` "
    "with a ? for each digit no evidence gives: a digit you give that no field settles is recorded as guessed (the value a suggestion). The text (`--decision`, `--note`, "
    "`--reason`) is at most 140 characters, for what no field holds; dig-a refuses a longer one and a field that is false.")


def rules(run: dict) -> str:
    k, slug, unit = run["kind"], run["slug"], run["unit"]
    scope = {"plan": f"the book {slug} (its plan unit)", "unit": f"unit {unit} of {slug}: its pages only",
             "refresh": f"the refresh of unit {unit} of {slug}: its pages only", "step": f"the book {slug} (its improvement step)",
             "project": "every book (the project step)", "tool": "every book (a change to dig-a)",
             "judge": "nothing: a judge reads and measures, it changes no book, no code and no docs",
             "review": "nothing: a review looks at what a unit left and says what could still be settled; it changes no book, no code and no docs",
             "triage": "nothing: a triage looks and says who can settle what is left; it changes no book, no code and no docs",
             "comments": f"the reviewers' comments queued for {slug}: the pages they are on only (pdf {', '.join(map(str, run.get('pages') or []))})"}[k]
    code = ("You change nothing: no book, no code, no docs, no tests; read, run read-only commands and tests, and give the verdict."
            if k == "judge" else
            "You change nothing: no book, no code, no docs, no tests; read, look at the print, run read-only commands, and give the actions."
            if k == "triage" else
            "You change nothing: no book, no code, no docs, no tests; read, look at the print, run read-only commands, and give the findings."
            if k == "review" else
            "You may change dig-a itself (src/, docs/, tests/) as the task needs, with a test for every change; run "
            "`.venv/bin/python -m pytest -q -n 12` (the suite on 12 processes; without `-n` where pytest-xdist is not installed) before you finish." if k in ("project", "tool") else
            "Never edit dig-a's code, docs or tests (src/, docs/, tests/, AGENTS.md, CLAUDE.md): a fix only dig-a can make is a "
            "complaint scoped to dig-a in your report.")
    return "\n".join([
        f"You are an agent started by dig-a's harness runner (`dig-a harness run`), not the coordinator and not a chat session. "
        f"Run {run['id']}: " + (f"{k} {unit} of {slug}" if unit and k in ("unit", "refresh", "review") else f"{k} of {slug}" if slug else k)
        + f", on {run['model']}. Work in {run.get('root') or REPO} (the repository); the command is `.venv/bin/dig-a` (`dig-a` below)."
        + (f" This directory is a copy of dig-a's code made for this run alone (other runs are changing their own copies at the same "
           f"time): change the code only here, never under {REPO}. The library it reads is the real one, and this run changes no book: "
           "measure on it with reading commands and scripts." if run.get("root") else ""),
        "",
        "Fixed rules of every run:",
        f"- Your work is the one thing below. Commands that change a book check the run token DIGA_RUN set for you and work only on {scope}. "
        "Do not unset it, do not set DIGA_MAINTAINER, never pass --as-maintainer.",
        f"- Your name in the record is set for you (FOLIO_BY = \"{run['by']}\"); do not pass another --by.",
        f"- Files of your own (report, notes, scratch scripts) go in the run folder {run['dir']}; the book's own files (method/, its brief) "
        "only as the brief says. " + code + " Do not commit, push or reset anything in git.",
        "- A shell command the permission check cannot read is refused (\"Permission to use Bash has been denied\"): typically a loop "
        "with subshells, `$(…)` inside a condition, a here-string. That is not the end of your work: run the commands one by one, or "
        "write them to a script in your run folder and run that. Stop only when a plain command is refused too.",
        "- Do not wait on what can run side by side. Readings of several pages (each takes about a minute, most of it waiting for the "
        "reader) are started together, not in a loop one after another: `dig-a batch SLUG FIRST LAST --as NAME --hint-file F --parallel 6` "
        "for plain table readings of a run of pages, else each `dig-a read …` in the background (`cmd & … ; wait`), each writing to its own "
        "file. The same for anything slow that does not depend on the other: start it, go on with other pages, come back.",
        "- Claims about dig-a: before you write that dig-a lacks something or cannot do something, check it in its code and docs "
        "(`grep -rn … src/diga docs`, `dig-a COMMAND --help`) and say in the same line what you checked. A complaint scoped to dig-a that "
        "says it cannot do something is filed as unverified until someone checks it.",
        f"- Write your report to {run['dir']}/report.md and finish with: {finish_command(run)}. If it refuses, fix what it says and run it "
        "again. If you cannot finish, stop and say why.",
        ("- Your final answer is the JSON verdict the runner asks for (verdict, scope_seen, counter_examples, evidence, what_instead, "
         "summary, not_verified)." if k == "judge" else
         "- Your final answer is the JSON object the runner asks for (actions, summary, not_verified)." if k == "triage" else
         "- Your final answer is the JSON object the runner asks for (findings, summary, not_verified)." if k == "review" else
         "- Your final answer is the JSON object the runner asks for (status, summary, harness, not_verified)."),
    ] + ([
        "- Print elsewhere in the book that would settle a doubt (another table with the same figure, a total, a per-country table, the "
        "same series in another part) you go and get within this run. Find it from the book's structure first (`dig-a map BOOK --for "
        "REF/ROW/COL`, the contents); `dig-a find BOOK \"…\" --whole` only helps, and its silence proves nothing. Read: settle with a claim "
        "(`--settled-by same:pN/PART/ROW/COL | sum:…`) or cite it. Not read: ask first (`dig-a see BOOK/pN --ask \"…\" --box …`, writes "
        "nothing); read a region of it only when a claim needs its cells (`--waits-on pN/PART:what`, then `dig-a read BOOK/pN --as PART --box …`). "
        "At most three such places and about a quarter of the run's time; past that, or for a place that needs a whole table built, "
        "leave the doubt waiting on it: `--waits-on pN[/PART][:what]` on `decide`/`flag`/`hold` (R110).",
        FACTS_FIRST,
    ] if k in ("unit", "refresh", "comments") else []) + ([READERS_FIRST] if k not in ("project", "tool", "judge") else []) + ([] if k in LOOKS_ONLY else [
        "- What a page needs (figures set apart only by space that are really columns, a heading that recurs, a layout quirk) you work "
        "out on that page and apply there. Do not turn it into a rule for the whole book, and never for dig-a, unless you saw it on "
        "several pages and checked pages where it would be wrong; then propose it in your report: proposed changes are judged before "
        "they are kept (docs/requests.md R58, R60).",
    ]))


def _units_left(slug: str) -> bool:
    from . import harness as H
    try:
        return any(u["state"] != "done" for u in H.state(slug)[1].values() if u["unit"].get("kind") != "plan")
    except Exception:          # noqa: BLE001
        return True


def step_brief(slug: str, why: str | None) -> str:
    return "\n".join([
        f"You own the improvement step of the book `{slug}` (docs/harness.md: 'How it improves itself', 'Complaints: filed until fixed', "
        "'Book step: one reading trial', 'Book step: record the printed structure', 'A comment's reach').",
        f"The harness says: {why or 'a step is due'}",
        f"1. `dig-a harness status {slug}`, `dig-a quality {slug}`, the reports in harness-log.jsonl, `dig-a comments {slug}`.",
        f"2. File every report's harness line (`dig-a complaints {slug} --unfiled`, then `--file UNIT --text …` or `--same cNNN`); fix or "
        "reject what was reported 3 times or more; a cause only dig-a can fix is `--scope cNNN dig-a`.",
        "3. Change the book's brief, hints or checks for what the reports show (fold lessons into the brief's sections; keep it short).",
        (f"4. One reading trial (`dig-a reading-trial {slug} --ideas`; start it in the background and go on with the rest), and backfill a few legacy cases"
         if _units_left(slug) else "4. No reading trial: every unit of the book is accepted, so no page is left that a reading change would be used on. Backfill a few legacy cases") + f" (`dig-a harness refresh-list {slug}`, "
        f"`dig-a structure {slug} --backfill`).",
        f"5. `dig-a harness improve {slug} --what \"…\" --result \"…\"` with the options it asks for. It records the step, then rechecks "
        "every accepted unit: let it run to the end.",
    ] + _book_reach_part(slug))


def _book_reach_part(slug: str) -> list[str]:
    """Reviewers' comments whose cause holds across this book: the comments run fixed their own page and left the rest to this step."""
    from . import harness as H
    try:
        lines = H.book_reach_lines(slug)
    except Exception:          # noqa: BLE001  (never stops a brief)
        return []
    if not lines:
        return []
    return ["", "Reviewers' comments that reach the whole book (their own page is fixed; the other pages are this step's work: fix them, "
            f"or the cause, then close the complaint with `dig-a complaints {slug} --fixed cNNN --how \"what changed, for the reviewer\"`):"] \
        + ["  " + x for x in lines]


def project_brief() -> str:
    return "\n".join([
        "You own the project step of dig-a: the tool itself improves from what every book's agents and reviewers reported (docs/harness.md).",
        "1. `dig-a project status`, `dig-a project feedback`: the ranked list is the work. Claims about dig-a marked UNVERIFIED are checked "
        "first, against the code and docs: `dig-a complaints SLUG --claim cNNN --verified \"how\"` or `--refuted \"why\"` (`--in-part`).",
        "2. Change dig-a (src/, docs/, tests/) for what recurs across books, with a test for each change; requests in docs/requests.md must hold.",
        "3. Close the complaints you fixed (`dig-a complaints SLUG --fixed cNNN --how …` or `--awaiting-refresh`).",
        "4. `dig-a project improve --what \"…\" --result \"…\" --expects \"…\"` with `--refresh-item KIND` or `--no-refresh-because \"…\"`: it runs "
        "the tests and rechecks every book.",
    ])


def unit_brief(slug: str, unit: dict, h: dict) -> str:
    from . import harness as H
    out = [H.brief(slug, unit, h)]
    try:
        cs = H.unit_comments(slug, unit)
    except Exception:          # noqa: BLE001  (comments never stop a brief)
        cs = []
    if cs:
        out.append(f"{len(cs)} open reviewer comments on this unit's pages (read each, act on it, answer it before the unit is done):")
        out += [f"  {c['id']} p{c.get('page')} {c.get('ref') or ''}: {str(c.get('text') or '')[:140]}" for c in cs[:20]]
    try:
        out += H.reach_pointers(slug)
    except Exception:          # noqa: BLE001
        pass
    try:                       # R110: doubts elsewhere that wait on these pages: reading them settles those too, at their unit's refresh
        from . import waits as W
        pages = set(unit.get("pages") or [])
        ws = [w for w in W.waiting(slug) if w["page"] in pages and w["unread"]]
        if ws:
            out.append(f"{len(ws)} open doubts elsewhere in the book wait on these pages (they come back to their units when you have read "
                       "them; read what they name carefully):")
            out += [f"  {w['place'].split('/', 1)[1]}" + (f" ({w['what']})" if w.get("what") else "") + f": {w['ref']}/{w['row'] or ''}/{w['col'] or ''} {w['issue']}"
                    for w in ws[:20]]
    except Exception:          # noqa: BLE001
        pass
    return "\n".join(out)


def refresh_brief(slug: str, unit: str) -> str:
    return (f"You own the refresh of the accepted unit {unit} of `{slug}` (docs/harness.md 'Refreshing accepted units'). Start with "
            f"`dig-a harness refresh {slug} {unit}`: it claims the refresh and prints its list and rules. Keep the work done; corrections with "
            f"--seen; answer only open comments. dig-a has already run what needs no judgement on these pages before you started (word boxes, "
            f"layout, pins: mechanical.log in your run folder), so the list is what is left; if a mechanical item is still on it, that "
            f"command failed: run it yourself and say so in the report.")


def prompt_for(run: dict, h: dict | None, note_text: str | None, task_text: str | None = None) -> str:
    k, slug, unit = run["kind"], run["slug"], run["unit"]
    if k in ("plan", "unit"):
        u = trial_unit(run) if run.get("trial") else next(u for u in h["unit"] if u["id"] == unit)
        body = unit_brief(slug, u, h)
        body = body.replace("--report <file> --by <you>", f"--report {run['dir']}/report.md")
    elif k == "refresh":
        body = refresh_brief(slug, unit)
    elif k == "comments":
        body = comments_brief(slug, run, h)
    elif k == "step":
        from . import harness as H
        body = step_brief(slug, H.gate(slug))
    elif k == "project":
        body = project_brief()
    elif k == "judge":
        body = judge_brief(task_text or "", run.get("why") or "", run.get("slug"))
    elif k in ("triage", "review"):
        body = (task_text or "").strip()
    else:
        body = "Your task (a change to dig-a, from the coordinator):\n\n" + (task_text or "").strip()
    parts = [body]
    if note_text:
        parts += ["", "From the coordinator (context for this run; the rules above and the brief come first):", note_text.strip()]
    parts += ["", f"Finish with: {finish_command(run)}"]
    return "\n".join(parts) + "\n"


def system_text(run: dict) -> str:
    root = Path(run.get("root") or REPO)
    agents = (root / "AGENTS.md").read_text() if (root / "AGENTS.md").is_file() else ""
    return rules(run) + ("\n\n" + agents if agents else "")


def writable(run: dict) -> list[str]:
    if run["kind"] in LOOKS_ONLY:
        return [run["dir"], "/tmp"]
    if run.get("root"):             # a run on its own copy of dig-a's code (R89): that copy, and no book
        return [run["root"], run["dir"], "/tmp"]
    if run["kind"] in ("project", "tool"):
        return [str(REPO), str(lib.home()), run["dir"], "/tmp"]
    return [str(lib.source_dir(run["slug"])), run["dir"], "/tmp"]


def _triage_schema(review: bool = False) -> dict:
    from . import settling
    return settling.REVIEW_SCHEMA if review else settling.TRIAGE_SCHEMA


def command(run: dict, cfg: dict | None = None) -> list[str]:
    cfg = cfg or config()
    r = cfg["run"]
    allowed = ["Bash", "Read", "Grep", "Glob"] + [f"Edit(/{p.rstrip('/')}/**)" for p in writable(run)]
    cmd = [os.environ.get("DIGA_CLAUDE") or r.get("claude", "claude"), "-p",
           "--output-format", "stream-json", "--verbose",
           "--model", run["model"],
           "--tools", ",".join(r.get("tools") or []),
           "--allowedTools", " ".join(allowed),
           "--disallowedTools", " ".join(r.get("deny") or []),
           "--permission-mode", "dontAsk", "--permission-prompts", "none",
           "--setting-sources", "project", "--settings", json.dumps({"disableAllHooks": True}),
           "--disable-slash-commands", "--strict-mcp-config",
           "--session-id", run["session_id"], "--name", f"dig-a {run['id']}",
           "--json-schema", json.dumps(JUDGE_SCHEMA if run["kind"] == "judge" else _triage_schema() if run["kind"] == "triage" else _triage_schema(True) if run["kind"] == "review" else RESULT_SCHEMA, separators=(",", ":")),
           "--append-system-prompt-file", str(Path(run["dir"]) / "system.md")]
    if run.get("effort"):
        cmd += ["--effort", run["effort"]]
    if run.get("budget_usd"):
        cmd += ["--max-budget-usd", str(run["budget_usd"])]
    for p in writable(run):
        if p != str(run.get("root") or REPO):
            cmd += ["--add-dir", p]
    return cmd


def child_env(run: dict) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in API_CREDENTIALS and k not in ("DIGA_MAINTAINER", "DIGA_RUN")
           and not ((k == "CLAUDECODE" or k.startswith("CLAUDE_CODE_")) and k not in KEPT_CLAUDE_VARIABLES)}
    env.update(UNATTENDED)
    env.update({"DIGA_RUN": run["id"], "FOLIO_BY": run["by"], "DIGA_BY": run["by"], "FOLIO_HOME": str(lib.home())})
    env["PATH"] = f"{REPO / '.venv' / 'bin'}:{env.get('PATH', '')}"
    ep = os.environ.get("DIGA_AGENT_ENDPOINT")
    if ep:          # R93: the agents' model is served at another endpoint that speaks the Anthropic Messages API (vLLM, SGLang, a gateway)
        env.update({"ANTHROPIC_BASE_URL": ep, "ANTHROPIC_AUTH_TOKEN": os.environ.get("DIGA_AGENT_KEY") or "none",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL": run["model"], "ANTHROPIC_DEFAULT_SONNET_MODEL": run["model"],
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": run["model"], "ANTHROPIC_SMALL_FAST_MODEL": run["model"],
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
    if run.get("root"):             # the copy's code is what `dig-a`, python and the tests load; the process starts there
        env["PYTHONPATH"] = f"{run['root']}/src"
        env["DIGA_ROOT"] = str(run["root"])
    return env


# ---- what needs no judgement is done before the agent starts --------------------------------------------------------------------------

def mechanical_plan(slug: str, unit: str) -> list[list[str]]:
    """The commands dig-a runs itself before a refresh agent starts, for the unit's pages: word boxes where a page has none, the
    page's layout where none is stored, and the pin of every page the refresh list marks mechanical (boxes of tables, lines of
    texts). No model tokens; an agent then gets a list of what does need a look, with the boxes already as today's code finds them."""
    from . import harness as H, refresh, words
    u = next((x for x in H.load(slug)["unit"] if x["id"] == unit), None)
    if not u:
        return []
    pages = sorted(set(u.get("pages") or []))
    cmds: list[list[str]] = []
    no_words = [p for p in pages if words.load_words(slug, p) is None]
    if no_words:
        cmds.append(["dig-a", "ocr", slug, ",".join(map(str, no_words))])
    no_layout = [p for p in pages if words.load_layout(slug, p) is None]
    if no_layout:
        cmds.append(["dig-a", "layout", slug, *map(str, no_layout)])
    try:
        items = refresh.checklist(slug, u)["items"]
    except Exception:          # noqa: BLE001  (the list is made again by the agent's first command; the preparation is best effort)
        items = []
    pin_pages = sorted({int(it["where"].rsplit("/p", 1)[1]) for it in items if it.get("mechanical") and it["kind"] == "pins" and "/p" in it["where"]}
                       | set(no_words))
    for p in pin_pages:
        cmds.append(["dig-a", "pin", f"{slug}/p{p}"])
    return cmds


def run_mechanical(run: dict, say=lambda *a: None) -> list[dict]:
    """Run the mechanical plan under the run's token, logged in the run's folder (mechanical.log). A command that fails is said and
    left to the agent (its item stays on the list)."""
    cmds = mechanical_plan(run["slug"], run["unit"])
    done = []
    if not cmds:
        return done
    env = child_env(run)
    Path(run["dir"]).mkdir(parents=True, exist_ok=True)
    with open(Path(run["dir"]) / "mechanical.log", "w", encoding="utf-8") as log:
        for c in cmds:
            t0 = time.time()
            try:
                r = subprocess.run([str(REPO / ".venv" / "bin" / "dig-a"), *c[1:]], cwd=str(REPO), env=env, capture_output=True, text=True, timeout=3600)
                rc, out = r.returncode, (r.stdout or "") + (r.stderr or "")
            except Exception as e:          # noqa: BLE001
                rc, out = -1, str(e)
            log.write(f"$ {' '.join(c)}\n{out}\n[exit {rc}, {time.time() - t0:.0f} s]\n\n")
            done.append({"cmd": " ".join(c), "exit": rc, "sec": round(time.time() - t0)})
            say(f"  mechanical: {' '.join(c)} -> exit {rc} ({time.time() - t0:.0f} s)")
    return done


# ---- launching ----------------------------------------------------------------------------------------------------------------------

def launch_claude(cmd: list[str], prompt: str, env: dict, folder: Path, timeout: int) -> int:
    """The real launcher: `claude -p`, the prompt on stdin, its stream-json events to transcript.jsonl, stderr to stderr.log."""
    with open(folder / "transcript.jsonl", "w", encoding="utf-8") as out, open(folder / "stderr.log", "w", encoding="utf-8") as err:
        try:
            p = subprocess.Popen(cmd, cwd=env.get("DIGA_ROOT") or str(REPO), env=env, stdin=subprocess.PIPE, stdout=out, stderr=err, text=True,
                                 start_new_session=True)
        except OSError as e:
            err.write(f"could not start {cmd[0]}: {e}\n")
            return 127
        try:
            p.stdin.write(prompt)
            p.stdin.close()
        except BrokenPipeError:
            pass
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            err.write(f"stopped after {timeout} s (timeout_minutes)\n")
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
            return 124


_VIEW = re.compile(r"(?:dig-a|folio|diga)\S*\s+view\b")
_CROSSREAD = re.compile(r"(?:dig-a|folio|diga)\S*\s+crossread\b")


def _count_looks(ev: dict, looks: dict) -> None:
    """R108: what the agent looked at, from one stream-json event: pictures opened (an image in a tool's result: the Read of a crop
    `dig-a view` wrote), `dig-a view` and `dig-a crossread` commands run."""
    m = ev.get("message") or {}
    content = m.get("content") if isinstance(m, dict) else None
    if not isinstance(content, list):
        return
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_use" and b.get("name") == "Bash":
            cmd = str((b.get("input") or {}).get("command") or "")
            looks["views"] += len(_VIEW.findall(cmd))
            looks["crossreads"] += len(_CROSSREAD.findall(cmd))
        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
            looks["pictures"] += sum(1 for x in b["content"] if isinstance(x, dict) and x.get("type") == "image")


def read_transcript(path: Path) -> dict:
    """session id, the result event, token use and cost from a stream-json transcript; `looks` (R108): pictures the agent opened,
    `dig-a view` and `dig-a crossread` commands it ran."""
    out = {"session_id": None, "result": None, "usage": {}, "cost_usd": None, "turns": None, "structured": None,
           "looks": {"pictures": 0, "views": 0, "crossreads": 0}}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("session_id") and not out["session_id"]:
            out["session_id"] = ev["session_id"]
        if ev.get("type") == "result":
            out["result"] = ev
        elif ev.get("type") in ("assistant", "user"):
            _count_looks(ev, out["looks"])
    r = out["result"] or {}
    if r:
        tot = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
        for u in (r.get("modelUsage") or {}).values():
            tot["input"] += int(u.get("inputTokens") or 0)
            tot["cache_read"] += int(u.get("cacheReadInputTokens") or 0)
            tot["cache_write"] += int(u.get("cacheCreationInputTokens") or 0)
            tot["output"] += int(u.get("outputTokens") or 0)
        if not any(tot.values()) and r.get("usage"):
            u = r["usage"]
            tot = {"input": int(u.get("input_tokens") or 0), "cache_read": int(u.get("cache_read_input_tokens") or 0),
                   "cache_write": int(u.get("cache_creation_input_tokens") or 0), "output": int(u.get("output_tokens") or 0)}
        out["usage"] = {**tot, "models": sorted(r.get("modelUsage") or {})}
        out["cost_usd"], out["turns"] = r.get("total_cost_usd"), r.get("num_turns")
        out["duration_ms"] = r.get("duration_ms")
        s = r.get("structured_output")
        if s is None and isinstance(r.get("result"), str):
            try:
                s = json.loads(r["result"])
            except ValueError:
                s = None
        out["structured"] = s if isinstance(s, dict) else None
    return out


def outcome(run: dict, t: dict) -> tuple[int, str]:
    """(exit code, what happened), from the harness log (did this run's finishing command go through?) and the transcript."""
    from . import harness as H
    k, rid = run["kind"], run["id"]
    if k in ("plan", "unit", "refresh", "step", "comments"):
        evs = [e for e in H.events(run["slug"]) if e.get("run") == rid]
        want = "trial_passed" if run.get("trial") else {"plan": "done", "unit": "done", "refresh": "refreshed", "step": "improved",
                                                         "comments": "comments_passed"}[k]
        if any(e["event"] == want for e in evs):
            return 0, f"{want}: accepted by the harness"
        rej = [e for e in evs if e["event"] in ("rejected", "trial_rejected", "comments_rejected")]
        if t["result"] is None or (t["result"] or {}).get("is_error"):
            return 4, "the agent failed: " + str((t["result"] or {}).get("subtype") or "no result (see stderr.log)") + (
                f"; the last refusal: {rej[-1]['why'][:300]}" if rej else "")
        if rej:
            return 3, f"not accepted; the last refusal: {rej[-1]['why'][:500]}"
        s = t.get("structured") or {}
        return 3, f"the agent ended without `{finish_command(run).split(' (')[0]}` going through" + (f" ({s.get('status')}: {s.get('summary', '')[:300]})" if s else "")
    if k == "project":
        if any(e.get("run") == rid and e.get("event") == "project_improved" for e in H.project_events()):
            return 0, "project step recorded"
    if t["result"] is None or t["result"].get("is_error"):
        return 4, "the agent failed: " + str((t["result"] or {}).get("subtype") or "no result (see stderr.log)")
    s = t.get("structured") or {}
    if k == "judge":
        if s.get("verdict") in VERDICTS:
            (Path(run["dir"]) / "verdict.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))
            return 0, f"verdict {s['verdict']}: " + s.get("summary", "")[:400]
        return 3, "the judge gave no verdict"
    if k == "triage":
        if isinstance(s.get("actions"), list):
            return 0, f"{len(s['actions'])} actions: " + ", ".join(f"{w} {sum(1 for a in s['actions'] if a.get('who') == w)}" for w in ("book", "dig-a", "person", "coordinator"))
        return 3, "the triage gave no actions"
    if k == "review":
        if isinstance(s.get("findings"), list):
            return 0, f"{len(s['findings'])} findings: " + ", ".join(f"{w} {sum(1 for a in s['findings'] if a.get('verdict') == w)}" for w in ("settle", "look-again", "person"))
        return 3, "the review gave no findings"
    if k == "tool" and s.get("status") == "done":
        return 0, "the agent says done: " + s.get("summary", "")[:300]
    return 3, f"the agent ended: {s.get('status', '?')}: {s.get('summary', '')[:300]}"


def execute(run: dict, prompt: str, launcher=None, cfg: dict | None = None, claim=None) -> int:
    """Write the run folder, launch (the injected launcher, else claude), record the outcome. `claim()` runs under the lock."""
    folder = Path(run["dir"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prompt.md").write_text(prompt)
    (folder / "system.md").write_text(system_text(run))
    cmd = command(run, cfg)
    run.update(cmd=cmd, status="running", pid=os.getpid())
    save_run(run)
    t0 = time.time()
    try:
        if claim:
            claim()
        if run["kind"] == "refresh" and launcher is None:       # what needs no judgement first, by dig-a itself, under this run's token
            run["mechanical"] = run_mechanical(run)
            save_run(run)
        code = (launcher or launch_claude)(cmd, prompt, child_env(run), folder, run["timeout_s"])
    except BaseException as e:      # noqa: BLE001  (record any end of the run, then let it go on)
        run.update(status="ended", exit=4, why=f"{type(e).__name__}: {e}", ended=lib.now(), seconds=round(time.time() - t0))
        save_run(run)
        raise
    t = read_transcript(folder / "transcript.jsonl")
    rc, why = outcome(run, t)
    run.update(status="ended", claude_exit=code, exit=rc, why=why, ended=lib.now(), seconds=round(time.time() - t0),
               session_id=t["session_id"] or run["session_id"], usage=t["usage"], cost_usd=t["cost_usd"], turns=t["turns"],
               result=t.get("structured"), looks=t.get("looks"))
    save_run(run)
    if rc and run["kind"] in ("plan", "unit"):      # the unit goes back to todo; what was done stays on its pages for the next run
        from . import harness as H
        _, st, _ = H.state(run["slug"])
        if st.get(run["unit"], {}).get("state") == "claimed":
            lib.append_jsonl(H.log_path(run["slug"]), lambda ex: {"event": "released", "unit": run["unit"], "at": lib.now(), "by": run["by"],
                                                                  "run": run["id"], "why": why[:500]})
    return rc


# ---- choosing what to run -------------------------------------------------------------------------------------------------------------

def choose(slug: str, unit: str | None, step: bool = False, refresh: bool = False) -> tuple[str, str | None]:
    """(kind, unit) for `harness run SLUG [UNIT]`, or a FolioError saying why nothing may start."""
    from . import harness as H
    h, st, _ = H.state(slug)
    if refresh:
        if not unit or unit not in st or st[unit]["state"] != "done" or st[unit]["unit"].get("kind") == "plan":
            raise lib.FolioError(f"--refresh needs an accepted unit of {slug} (dig-a harness refresh-list {slug})")
        return "refresh", unit
    pg = H.project_gate()
    if pg:
        raise lib.FolioError(pg.split(". ")[0] + ". Start it with: dig-a project run")
    plan = st.get("plan")
    plan_open = plan and plan["state"] != "done" and h.get("plan", {}).get("status") != "ready"
    if step:
        if plan_open:
            raise lib.FolioError(f"{slug}'s plan is not done: dig-a harness run {slug}")
        return "step", None
    if unit:
        if unit not in st:
            raise lib.FolioError(f"{unit} is not a unit of {slug} (dig-a harness status {slug} --all)")
        if st[unit]["state"] == "done":
            raise lib.FolioError(f"{unit} is accepted; to bring it up to date: dig-a harness run {slug} {unit} --refresh")
        if unit != "plan" and plan_open:
            raise lib.FolioError(f"{slug}'s plan is not done: the plan run comes first (dig-a harness run {slug})")
        g = H.gate(slug) if unit != "plan" else None
        if g:
            raise lib.FolioError(g.split(" Before")[0] + f": the book's improvement step comes first (dig-a harness run {slug} --step)")
        return ("plan" if unit == "plan" else "unit"), unit
    if plan_open:
        return "plan", "plan"
    if H.gate(slug):
        return "step", None
    todo = [u for u in st.values() if u["state"] == "todo" and u["unit"].get("kind") != "plan"]
    if not todo:
        raise lib.FolioError(f"no unit of {slug} left to hand out")
    return "unit", todo[0]["unit"]["id"]


def _claim(slug: str, run: dict):
    from . import harness as H

    def go():
        h = H.load(slug)
        lib.append_jsonl(H.log_path(slug), lambda ex: {"event": "claimed", "unit": run["unit"], "at": lib.now(), "by": run["by"],
                                                       "run": run["id"], "fingerprint": H.fingerprint(slug, h)})
    return go


def _read(path) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        raise lib.FolioError(f"{path} is not a file")
    return p.read_text()


def prepare(slug: str, kind: str, unit: str | None, note_text: str | None, take_over: bool = False, cfg: dict | None = None) -> tuple[dict, str]:
    from . import harness as H
    h, st, _ = H.state(slug)
    if kind in ("plan", "unit") and st[unit]["state"] == "claimed" and not take_over:
        held = locked(slug, unit)
        raise Busy(f"{unit} is claimed by '{st[unit].get('by')}' since {str(st[unit].get('at', ''))[:16]}"
                   + (f" and run {held} is on it" if held else "; no run holds it: `--take-over` starts a run on it anyway"))
    run = new_run(kind, slug, unit, note=note_text and note_text[:2000], cfg=cfg)
    return run, prompt_for(run, h, note_text)


def run_one(slug: str, unit: str | None = None, *, step=False, refresh=False, note=None, dry_run=False, launcher=None, take_over=False,
            say=print, cfg: dict | None = None) -> int:
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        if dry_run:
            run = new_run("plan", slug, "plan", cfg=cfg)
            say(f"dry run: {slug} has no harness: the run would write the draft (as `dig-a harness init {slug}`) and start its plan "
                f"on {run['model']}, effort {run['effort']}, budget ${run['budget_usd']}")
            return 0
        H.path(slug).write_text(H.TEMPLATE.format(slug=slug))
        say(f"wrote {H.path(slug)} (the draft: its only unit is plan)")
    kind, unit = choose(slug, unit, step=step, refresh=refresh)
    note_text = _read(note)
    lock_key = unit or kind
    _no_comments_run(slug)
    if locked(slug, lock_key):
        raise Busy(f"{lock_key} of {slug} is being worked by run {locked(slug, lock_key)}")
    run, prompt = prepare(slug, kind, unit, note_text, take_over=take_over, cfg=cfg)
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: {kind} {slug}" + (f" {unit}" if unit else "") + f" on {run['model']} ({run['dir']})")
    try:
        with unit_lock(slug, lock_key, run["id"]):
            _no_comments_run(slug)          # again, now that this run holds its lock: a comments run that started meanwhile wins
            rc = execute(run, prompt, launcher, cfg, claim=_claim(slug, run) if kind in ("plan", "unit") else None)
    except Busy as e:
        say(str(e))
        return 5
    report(run, say)
    if rc == 0 and kind == "unit":          # R89: a reviewer that did not do the unit looks at what it left
        from . import settling
        settling.review_after(slug, [unit], say, launcher, cfg)
    return rc


def trial_unit(run: dict) -> dict:
    a, b = run["pages"][0], run["pages"][-1]
    return {"id": run["unit"], "title": f"trial on pdf {a}-{b} (a try of the system on a few pages; no unit is marked done)",
            "pages": run["pages"]}


def parse_pages(spec: str) -> list[int]:
    """'1106-1107' or '1106,1110' -> sorted pdf pages (at most 4: a trial is a few pages)."""
    out = set()
    for part in str(spec).split(","):
        a, _, b = part.strip().partition("-")
        out.update(range(int(a), int(b or a) + 1))
    pages = sorted(out)
    if not pages or len(pages) > 4:
        raise lib.FolioError("a trial is one to four pdf pages: --pages 1106-1107")
    return pages


def run_trial(slug: str, pages_spec: str, *, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    """A try of the system on a few pages: one agent, the book's brief and [done] checks on those pages only, no unit marked done.
    It passes when `harness done SLUG trial-A-B` finds nothing to refuse (event trial_passed)."""
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        raise lib.FolioError(f"{slug} has no harness: a trial tries a book's method on a few pages; run its plan first")
    pages = parse_pages(pages_spec)
    unit = f"trial-{pages[0]}-{pages[-1]}" if pages == list(range(pages[0], pages[-1] + 1)) else "trial-" + "_".join(map(str, pages))
    _no_comments_run(slug)
    if locked(slug, unit):
        raise Busy(f"{unit} of {slug} is being worked by run {locked(slug, unit)}")
    h = H.load(slug)
    run = new_run("unit", slug, unit, note=(_read(note) or "")[:2000] or None, cfg=cfg)
    run["trial"], run["pages"] = True, pages
    prompt = prompt_for(run, h, _read(note))
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: trial of {slug} pdf {pages[0]}-{pages[-1]} on {run['model']} ({run['dir']})")
    try:
        with unit_lock(slug, unit, run["id"]):
            rc = execute(run, prompt, launcher, cfg)
    except Busy as e:
        say(str(e))
        return 5
    report(run, say)
    return rc


# ---- a comments run: every comment queued for one book, in one run (R63) ----------------------------------------------------------
# The reviewer's "send to agents" in the viewer queues a comment; `dig-a comments --work` (or the viewer's --agents) starts
# `harness run SLUG --comments` for each book with queued comments and no run going. One agent gets them all, grouped by page, with
# dig-a's own brief; the run is accepted when every comment given is answered and the pages' usual checks pass (like a trial). A run that
# fails or is not accepted marks the comments it left unanswered "needs the coordinator": they are not tried again by themselves.

COMMENTS_LOCK = "comments"


def book_busy(slug: str, but: str | None = None) -> tuple[str, str] | None:
    """(what, run id) of a run going on this book (any lock held under runs/<slug>/.locks but judges'), or None."""
    d = runs_root() / slug / ".locks"
    if not d.is_dir():
        return None
    for p in sorted(d.glob("*.lock")):
        if p.stem.startswith("judge-") or p.stem == but:
            continue
        rid = locked(slug, p.stem)
        if rid:
            return p.stem, rid
    return None


def _no_comments_run(slug: str) -> None:
    """Other runs of a book wait while its comments run goes (one agent on the book's pages at a time)."""
    rid = locked(slug, COMMENTS_LOCK)
    if rid:
        raise Busy(f"the reviewers' comments of {slug} are being worked by run {rid}: wait for it (dig-a harness runs {slug})")


def auto_send(c: dict, cfg: dict | None = None) -> bool:
    """R37: does this comment's last send start an agent by itself? Sends made in the local viewer (or `comments --send`) do; a send
    pulled from the online viewer ('reviewer NAME') only when NAME is in [comments] online_auto (the maintainer's own online name)."""
    by = str(c.get("sent_by") or "")
    if not by.startswith("reviewer "):
        return True
    return by[len("reviewer "):] in ((cfg or config()).get("comments", {}).get("online_auto") or [])


def comments_unit(run: dict) -> dict:
    """The pseudo-unit a comments run is checked as: the comments' pages, with the book's [done] checks (like a trial)."""
    from . import harness as H
    pages = run["pages"]
    tables = True
    try:
        units = [u for u in H.load(run["slug"]).get("unit", []) if u.get("kind") != "plan"]
        for p in pages:
            u = next((u for u in units if p in (u.get("pages") or [])), None)
            if u is None or u.get("tables", True) is False:
                tables = False          # a page of no unit, or of a unit with no table, is not asked for a table
    except Exception:          # noqa: BLE001
        tables = False
    return {"id": COMMENTS_LOCK, "title": f"the reviewers' comments on pdf {', '.join(map(str, pages))} (no unit is marked done)",
            "pages": pages, "tables": tables}


def run_comment_list(run: dict) -> list[dict]:
    from . import viewer
    ids = run.get("comments") or []
    by = {c["id"]: c for c in viewer.comments(run["slug"])}
    return [by[i] for i in ids if i in by]


def comments_brief(slug: str, run: dict, h: dict) -> str:
    from . import harness as H
    cs = run_comment_list(run)
    pages = sorted({c["page"] for c in cs})
    out = [f"You own the reviewers' comments queued for the book `{slug}`: {len(cs)} comment{'s' if len(cs) != 1 else ''} on pdf "
           f"{', '.join(map(str, pages))}. A reviewer pressed \"send to agents\" in the viewer on each; this run answers all of them. "
           "Comments sent while you work wait for the book's next comments run: do only these.", "",
           "THE COMMENTS, by page (each as `dig-a comments --queued` prints it):"]
    for p in pages:
        here = [c for c in cs if c["page"] == p]
        out += ["", f"== pdf {p}: {len(here)} comment{'s' if len(here) != 1 else ''}"]
        for c in here:
            out += ["", f"-- {c['id']}, sent {str(c.get('sent') or '')[:16]} by {c.get('sent_by')}", c["brief"]]
    out += ["", "HOW TO WORK THEM (AGENTS.md on comments; docs/harness.md 'A comment's reach'):",
            "- Read every comment first, then work page by page. Fix what the print shows, with --seen, on these pages only.",
            f"- File each comment's cause before answering it: `dig-a complaints {slug} --file comments --text \"comment cNNN: why no check caught it\"`, "
            "or answer with `--no-error \"why\"` when the page had no error.",
            f"- Answer every comment: `dig-a comments {slug} --answer cNNN --text \"…\" --reach R [--close]`. Close it when it is done; leave it "
            "open, with the answer saying why, when you could not settle it or the reviewer must look again. The run is accepted only when "
            "every comment above is answered.",
            "- Ask how far each one reaches (--reach):",
            "  cell or table: fix it here, in this run.",
            "  book: the same holds on other pages of this book. Fix the comment's own page; count the other pages where it holds (dig-a's "
            "searches: `find`, `show`, `structure`, `pin --list`, …) and give the count: `--reach book --elsewhere N`. Do not fix the other "
            "pages and do not start the book's step: its next improvement step takes the complaint. Say so in the answer.",
            "  project: a fault of dig-a itself, or a gap every book's older work shares: file the complaint scoped to dig-a "
            f"(`dig-a complaints {slug} --file comments --text \"comment cNNN: …\" --scope-new dig-a`); do not change dig-a. The answer says "
            "it waits for a project step.",
            "- Report: per comment what you found, what you changed, its reach; what you did not verify; a `harness:` line.", "",
            "The pages' usual checks apply (the book's brief below, its [done] list).", "",
            H.brief(slug, comments_unit(run), h)]
    return "\n".join(out)


def comments_problems(slug: str, run: dict, h: dict, report: str) -> list[str]:
    """What stops a comments run from being accepted: a comment it was given and did not answer, a book-reach answer with no count of
    the other pages, and the pages' usual checks."""
    from . import harness as H, viewer
    problems = []
    cs = {c["id"]: c for c in viewer.comments(slug)}
    for cid in run.get("comments") or []:
        c = cs.get(cid)
        if c is None:           # withdrawn by its author meanwhile: nothing to answer
            continue
        if not answered_since(c, run["started"]):
            problems.append(f"comment {cid} (pdf {c.get('page')}) is not answered: dig-a comments {slug} --answer {cid} --text \"…\" --reach R [--close]")
            continue
        r = H.comment_reach(slug, cid)
        if r["reach"] == "book" and r.get("elsewhere") is None:
            problems.append(f"comment {cid} reaches the book: say on how many other pages it holds: "
                            f"dig-a comments {slug} --cause-of {cid} --reach book --elsewhere N")
    problems += H.verify(slug, comments_unit(run), h, fresh=True, report=report)
    return problems


def answered_since(c: dict, since: str) -> bool:
    """An answer (or a close with words) after `since`: the comment was answered, closed or left open with a reason."""
    return any(a.get("event") in ("answer", "close") and str(a.get("at") or "") >= since for a in c.get("answers") or [])


def mark_needs_coordinator(slug: str, ids: list[str], run_id: str | None, why: str) -> list[str]:
    """Left for the coordinator, with why: the worker never takes them again until someone sends them again."""
    from . import viewer
    if not ids:
        return []
    with viewer._CLOCK, viewer._comments_file(slug).open("a") as fh:
        for cid in ids:
            fh.write(json.dumps({"event": "needs_coordinator", "id": cid, "run": run_id, "why": str(why)[:600], "at": lib.now(),
                                 "by": "dig-a comments worker"}, ensure_ascii=False) + "\n")
    return ids


def run_comments(slug: str, *, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    """`harness run SLUG --comments`: one agent on every comment queued for the book (exit 0 accepted, 3 not, 4 failed, 5 locked).
    Nothing queued: 0, nothing launched."""
    from . import harness as H, viewer
    slug = lib.source(slug)["slug"]
    cfg = cfg or config()
    cs = [c for c in viewer.queued(slug) if auto_send(c, cfg)]
    if not cs:
        say(f"no comment of {slug} waiting for an agent")
        return 0
    ids = [c["id"] for c in cs]
    try:
        if not H.path(slug).exists():
            raise lib.FolioError(f"{slug} has no harness: its comments wait until its plan has run (dig-a harness run {slug} --note FILE)")
        busy = book_busy(slug)
        if busy:
            raise Busy(f"{slug} has a run going ({busy[0]}, run {busy[1]}): its comments wait for the next run")
        h = H.load(slug)
        run = new_run("comments", slug, COMMENTS_LOCK, note=(_read(note) or "")[:2000] or None, cfg=cfg)
        run["comments"], run["pages"] = ids, sorted({c["page"] for c in cs})
        prompt = prompt_for(run, h, _read(note))
    except Busy:
        raise
    except Exception as e:      # noqa: BLE001  (refused to start: said on the comments, so the worker does not try them forever)
        if not dry_run:
            mark_needs_coordinator(slug, ids, None, f"the run could not start: {e}")
        raise
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: the comments of {slug} ({', '.join(ids)}; pdf {', '.join(map(str, run['pages']))}) on {run['model']} ({run['dir']})")
    try:
        with unit_lock(slug, COMMENTS_LOCK, run["id"]):
            other = book_busy(slug, but=COMMENTS_LOCK)
            if other:
                raise Busy(f"{slug} has a run going ({other[0]}, run {other[1]}): its comments wait for the next run")
            lib.append_jsonl(H.log_path(slug), lambda ex: {"event": "comments_run", "unit": COMMENTS_LOCK, "at": lib.now(), "by": run["by"],
                                                           "run": run["id"], "comments": ids, "pages": run["pages"]})
            try:
                rc = execute(run, prompt, launcher, cfg)
            except Exception as e:      # noqa: BLE001
                rc = 4
                run["why"] = f"{type(e).__name__}: {e}"
    except Busy as e:
        say(str(e))
        return 5
    if rc:
        left = [c["id"] for c in run_comment_list(run) if not answered_since(c, run["started"])]
        mark_needs_coordinator(slug, left, run["id"], f"run {run['id']} ended with exit {rc}: {run.get('why')}")
        if left:
            say(f"needs the coordinator: {', '.join(left)} (not tried again by the worker until sent again)")
    report(run, say)
    return rc


def run_wave(slug: str, n: int | None = None, *, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    """The next N units of a book ([book] wave less the units done since the last step), each its own claude process, in parallel."""
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        return run_one(slug, note=note, dry_run=dry_run, launcher=launcher, say=say, cfg=cfg)
    kind, first = choose(slug, None)
    if kind != "unit":            # the plan or a step is what is due: that one run, not a wave
        say(f"{slug}: a {kind} is due before units; running it")
        return run_one(slug, first if kind == "plan" else None, step=kind == "step", note=note, dry_run=dry_run, launcher=launcher, say=say, cfg=cfg)
    _no_comments_run(slug)
    h, st, since = H.state(slug)
    size = n or max(1, H.wave_of(h) - since)
    todo = [uid for uid, u in st.items() if u["state"] == "todo" and u["unit"].get("kind") != "plan" and not locked(slug, uid)][:size]
    note_text = _read(note)
    prepared = [prepare(slug, "unit", uid, note_text, cfg=cfg) for uid in todo]
    if dry_run:
        say(f"wave of {len(prepared)} units of {slug} (wave = {h['book'].get('wave', 4)}, {since} done since the last step): {', '.join(todo)}")
        if prepared:
            show_dry(*prepared[0], cfg, say)
            say(f"(and {len(prepared) - 1} more runs like it, one per unit)" if len(prepared) > 1 else "")
        return 0
    codes: dict = {}

    def one(run, prompt):
        try:
            with unit_lock(slug, run["unit"], run["id"]):
                codes[run["id"]] = execute(run, prompt, launcher, cfg, claim=_claim(slug, run))
        except Busy as e:
            say(str(e))
            codes[run["id"]] = 5
        except Exception as e:          # noqa: BLE001  (one run failing does not stop the others)
            say(f"run {run['id']} failed: {type(e).__name__}: {e}")
            codes[run["id"]] = 4
    threads = []
    for run, prompt in prepared:
        say(f"run {run['id']}: unit {slug} {run['unit']} on {run['model']} ({run['dir']})")
        th = threading.Thread(target=one, args=(run, prompt))
        th.start()
        threads.append(th)
        time.sleep(0.2)
    for th in threads:
        th.join()
    for run, _ in prepared:
        report(run, say)
    from . import settling
    settling.review_after(slug, [run["unit"] for run, _ in prepared if codes.get(run["id"]) == 0], say, launcher, cfg)
    return max(codes.values(), default=0) if codes else 0


JUDGE_QUESTIONS = """You are the judge of a proposed change (docs/requests.md R58, R60). The maintainer's principle: dig-a's code holds general
tools (reading, boxes, checks that raise doubts, splitting, storing), never a rule seen on one page or one book. What a page needs, the
unit's agent works out on that page. What holds across a book goes in that book (method/, hints, brief, a check script in its folder, an
option in its source.json). dig-a itself changes only to add a missing tool, or for a pattern shown across books.

An example of what NOT to do, from 2026-11-14: "figures set apart by space are separate columns", made a rule for every book from one log
table (Crockett pdf 200). It would have broken the books where a space is the thousands separator ("1 446" in FAO, the French tables).
On that page the agent should have seen it and split the column there; a book where it recurs may say so in its own hint.

Judge it yourself, from the code and the library, not from the proposer's words:
1. What exactly does the change do, and to whom: every book, one book, some pages? Read the diff and the code around it.
2. Where was the problem actually seen (refs)? Search the other books for the same pattern (`dig-a lessons "<topic>"`, `dig-a find`,
   `dig-a show`, `dig-a structure`, the stored pins and readings under library/sources) and count.
3. Look for counter-examples: pages or books where the change would be wrong, or would silently change results. Where it is cheap and
   read-only, measure (tests, `--status`/`--list` outputs, a script over stored data in /tmp). Say where you looked.
4. Is it a general tool (useful whatever the book), a book's matter, a page's matter, or not useful?
5. Does it add or tighten what a unit must have at hand-in (a check in `harness done`, a new thing every page must record)? Then units
   accepted before it must be able to catch up: `dig-a harness refresh-list` lists what they lack (a refresh kind, harness.CATCH_UP), or
   the change says why none is needed. A new requirement with neither is not kept as proposed: say what is missing.
6. Verdict, and what should be done instead if it is not kept as proposed.
Run the tests if the change is code (`.venv/bin/python -m pytest -q -n 12`: about a minute; unless you are told it was just run on this change). Be short and concrete."""


def judge_brief(change: str, why: str, slug: str | None) -> str:
    return "\n".join([JUDGE_QUESTIONS, "",
                      f"The change is proposed for: {'the book ' + slug if slug else 'dig-a (every book)'}.",
                      f"Why the proposer says it is needed: {why.strip() or '(not given: ask yourself what it is for)'}",
                      "", "The change:", "", change.strip() or "(empty)"])


def change_text(paths: list[str], limit: int = 150_000) -> str:
    """The change as a diff of the paths against git HEAD, new files included; beyond `limit` characters, the list of files only."""
    import subprocess
    paths = paths or ["."]
    diff = subprocess.run(["git", "diff", "HEAD", "--", *paths], cwd=REPO, capture_output=True, text=True).stdout
    new = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *paths], cwd=REPO, capture_output=True,
                         text=True).stdout.split()
    parts = [diff]
    for f in new:
        fp = REPO / f
        if fp.is_file() and fp.stat().st_size < 200_000:
            parts.append(f"--- new file {f}\n" + fp.read_text(errors="replace"))
    text = "\n".join(parts)
    if len(text) > limit:
        stat = subprocess.run(["git", "diff", "HEAD", "--stat", "--", *paths], cwd=REPO, capture_output=True, text=True).stdout
        text = (f"(the change is {len(text):,} characters: read it yourself with `git diff HEAD -- {' '.join(paths)}` and the new files)\n"
                + stat + "\nnew files: " + ", ".join(new))
    return text


def run_judge(paths: list[str], why: str, slug: str | None = None, change_file: str | None = None, dry_run=False, launcher=None,
              say=print, cfg: dict | None = None) -> int:
    """R60: an independent agent judges whether a proposed change is useful overall or ad hoc, and where it belongs. Exit 0 with a
    verdict (verdict.json in the run folder), 3 without one, 4 failed."""
    text = (_read(change_file) or "") if change_file else change_text(paths)
    if not text.strip():
        raise lib.FolioError("nothing to judge: no change in those paths (git diff HEAD) and no --change file")
    run = new_run("judge", slug, None, note=why[:2000], cfg=cfg)
    run["why"], run["paths"] = why, paths
    prompt = prompt_for(run, None, None, text)
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: judge on {run['model']} ({run['dir']})")
    try:
        with unit_lock(slug, "judge-" + run["id"], run["id"]):
            rc = execute(run, prompt, launcher, cfg)
    except Busy as e:
        say(str(e))
        return 5
    report(run, say)
    return rc


def last_verdict(rid: str) -> dict | None:
    """The verdict of a judge run, by its id (None when it has none)."""
    r = find_run(rid)
    if not r or r.get("kind") != "judge":
        return None
    p = Path(r["dir"]) / "verdict.json"
    return json.loads(p.read_text()) if p.is_file() else None


def run_project(task=None, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    from . import harness as H
    kind = "tool" if task else "project"
    if kind == "project" and not H.project_gate():
        say("no project step is due (dig-a project status); running it anyway as asked")
    task_text, note_text = _read(task), _read(note)
    run = new_run(kind, None, None, note=note_text and note_text[:2000], cfg=cfg)
    prompt = prompt_for(run, None, note_text, task_text)
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: {kind} on {run['model']} ({run['dir']})")
    try:
        with unit_lock(None, kind, run["id"]):
            rc = execute(run, prompt, launcher, cfg)
    except Busy as e:
        say(str(e))
        return 5
    report(run, say)
    return rc


def show_dry(run: dict, prompt: str, cfg, say) -> int:
    import shlex
    say(f"dry run: nothing launched, nothing claimed. Would run {run['id']} ({run['kind']}" + (f" {run['slug']}" if run['slug'] else "")
        + (f" {run['unit']}" if run.get('unit') else "") + f") on {run['model']}, effort {run['effort']}, budget ${run['budget_usd']}, "
        f"time limit {run['timeout_s'] // 60} min, as \"{run['by']}\", folder {run['dir']}")
    cmd = command(run, cfg)
    say("command: DIGA_RUN=" + run["id"] + " " + " ".join(shlex.quote(c) for c in cmd) + " < prompt.md")
    say("--- system prompt (appended; then AGENTS.md) ---")
    say(rules(run))
    say("--- prompt ---")
    say(prompt.rstrip())
    return 0


def report(run: dict, say=print) -> None:
    if run.get("exit") == 0 and run.get("slug") and run.get("kind") in ("plan", "unit", "refresh", "step", "comments"):
        try:                # an accepted run: the book goes to the shared library by itself (docs/library.md)
            from . import libsync
            libsync.auto_push(run["slug"], say=say)
        except Exception as e:          # noqa: BLE001  (the shared copy never stops a run)
            say(f"{run['slug']}: not pushed to the shared library: {e}")
    u = run.get("usage") or {}
    say(f"run {run['id']} ended: exit {run.get('exit')} — {run.get('why')}")
    say(f"  session {run.get('session_id')}; {run.get('seconds')} s; {run.get('turns')} turns; tokens in {u.get('input', 0)} "
        f"(+{u.get('cache_read', 0)} cache read, +{u.get('cache_write', 0)} cache write), out {u.get('output', 0)}; "
        f"${run.get('cost_usd') if run.get('cost_usd') is not None else '?'}; folder {run['dir']}")
    lk = looks_of(run)
    if lk:
        say(f"  looked (R108): {lk['pictures']} pictures opened, {lk['views']} dig-a view, {lk['crossreads']} dig-a crossread")


def looks_of(run: dict) -> dict | None:
    """R108: the run's looks (pictures opened, views, crossreads): recorded at its end, or counted from its transcript for a run
    that ended before they were recorded. None when there is no transcript."""
    if run.get("looks"):
        return run["looks"]
    p = Path(run.get("dir") or "") / "transcript.jsonl"
    if not run.get("dir") or not p.is_file():
        return None
    return read_transcript(p)["looks"]


def list_runs(slug: str | None = None, limit: int = 20) -> list[dict]:
    root = runs_root()
    pats = [root / (slug or "*") / "*" / "run.json"]
    out = []
    for pat in pats:
        for p in root.glob(str(pat.relative_to(root))):
            try:
                out.append(json.loads(p.read_text()))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda r: r.get("started", ""))[-limit:]


# ---- the gate: commands that change a book need a run token for it -------------------------------------------------------------------

# never gated: they read, or record what is not a book's content (registering a file, a bibliographic fact, the viewer, publishing)
READ_ONLY = {"witness", "see", "blobs", "judge", "over", "add", "fact", "sources", "readers", "status", "map", "skim", "page", "map-check", "find", "readings", "show", "view", "sheet",
             "quality", "diff", "coverage", "trace", "issues", "log", "export", "stale", "render", "lessons", "progress", "cost", "review",
             "viewer", "publish", "reviews", "gazetteer", "crossread", "unsure"}
HARNESS_FREE = {"init", "status", "brief", "refresh-list", "run", "runs", "recheck"}


def _flag(a, *names) -> bool:
    return any(getattr(a, n, None) for n in names)


def changes_book(a) -> bool:
    """Does this command line change a book (its elements, map, units, method, logs of work)?"""
    c = a.cmd
    if c in READ_ONLY:
        return False
    if c == "harness":
        return a.action not in HARNESS_FREE
    if c == "project":
        return a.action == "improve"
    conditional = {
        "notes": lambda: _flag(a, "add"),
        "refs": lambda: _flag(a, "add", "withdraw"),
        "numbers": lambda: getattr(a, "set", None) is not None,
        "name": lambda: not _flag(a, "missing", "coverage", "dry_run"),
        "reasons": lambda: _flag(a, "issue", "backfill") and not _flag(a, "dry_run"),
        "structure": lambda: _flag(a, "apply"),
        "comments": lambda: _flag(a, "answer", "cause_of"),
        "complaints": lambda: _flag(a, "file", "fixed", "rejected", "reopen", "awaiting_refresh", "scope"),
        "explain-sums": lambda: _flag(a, "write"), "pin-fit": lambda: _flag(a, "write"), "pin-noise": lambda: _flag(a, "write"), "pin-widen": lambda: _flag(a, "write"),
        "pin-order": lambda: _flag(a, "write"),
        "pin": lambda: not _flag(a, "faults"),
        "part": lambda: _flag(a, "of", "none", "rows", "rows_from_roles") and not _flag(a, "dry_run"),
        "pictures": lambda: _flag(a, "register_cells"),
        "repin": lambda: _flag(a, "run"),
        "cite": lambda: not _flag(a, "list", "uncited", "dry_run"),
        "check": lambda: not _flag(a, "dry_run"),
        "slips": lambda: _flag(a, "diagnose", "move"),
        "identity": lambda: _flag(a, "flag"),
        "typed": lambda: _flag(a, "crossread", "flag"),          # R111: the listing reads only
        "benchmark": lambda: not _flag(a, "history"),
        "reading-trial": lambda: not _flag(a, "ideas"),
        "lessons": lambda: False,
        "figures": lambda: _flag(a, "shows", "number", "caption"),
        "contents": lambda: _flag(a, "role"),
        "ask": lambda: _flag(a, "answer"),
        "looked": lambda: _flag(a, "item"),
        "blank": lambda: getattr(a, "seen", None) is not None or getattr(a, "withdraw", None) is not None,
        "repeat": lambda: _flag(a, "no", "reset") or getattr(a, "stands_for", None) is not None,
        "waits": lambda: _flag(a, "write"),
        "coverage-note": lambda: _flag(a, "add", "revise", "confirm", "reject") or (_flag(a, "backfill") and not _flag(a, "dry_run")),
    }
    return conditional[c]() if c in conditional else True


def _refs(a) -> list[str]:
    out = []
    for k in ("source", "ref"):
        v = getattr(a, k, None)
        if isinstance(v, list):
            out += [x for x in v if isinstance(x, str)]
        elif isinstance(v, str):
            out.append(v)
    return out


def slugs_of(a) -> list[tuple[str, int | None]]:
    """[(slug, pdf page or None)] the command line names; names that resolve to no source are left to the command to refuse."""
    out = []
    for r in _refs(a):
        if r == "all" and a.cmd == "harness":
            continue
        try:
            ref = lib.Ref.parse(r) if "/" in r else lib.Ref(r)
            slug = lib.source_dir(ref.slug).name
        except lib.FolioError:
            continue
        out.append((slug, ref.page))
    return out


def maintainer_log(a, argv, why: str, slugs) -> None:
    lib.append_jsonl(runs_root() / "maintainer.jsonl", lambda ex: {"event": "maintainer", "at": lib.now(), "why": why, "cmd": a.cmd,
                                                                   "argv": list(argv)[:40], "books": sorted({s for s, _ in slugs}),
                                                                   "by": os.environ.get("FOLIO_BY") or os.environ.get("USER")})


def gate_check(a, argv, as_maintainer: str | None = None) -> None:
    """Refuse a command that changes a book unless a run token covers it (or the maintainer says why). Called once, from cli.main."""
    if os.environ.get("DIGA_RUN") and getattr(a, "action", None) == "run" and a.cmd in ("harness", "project") and not getattr(a, "dry_run", False):
        raise lib.FolioError("a run does not start runs: say in the report what should run next")
    if not changes_book(a):
        return
    slugs = slugs_of(a)
    project_wide = a.cmd == "project" or (a.cmd == "harness" and getattr(a, "source", None) == "all")
    if not slugs and not project_wide:
        return
    why = as_maintainer or os.environ.get("DIGA_MAINTAINER")
    if why and os.environ.get("DIGA_RUN"):
        raise lib.FolioError("a harness run may not act as the maintainer: do the run's own work, and say in the report what needs more")
    if why:
        maintainer_log(a, argv, why if why != "1" else "DIGA_MAINTAINER=1", slugs)
        return
    run, invalid = active_run()
    what = f"`dig-a {a.cmd}{' ' + a.action if getattr(a, 'action', None) and a.cmd in ('harness', 'project') else ''}`"
    if run is None:
        from . import harness as H
        if project_wide:
            raise lib.FolioError(f"{what} changes dig-a's record and needs a run: start it with `dig-a project run` "
                                 "(the maintainer may pass --as-maintainer \"why\")" + (f" [{invalid}]" if invalid else ""))
        s = slugs[0][0]
        if not H.path(s).exists():
            raise lib.FolioError(f"{s} has no harness yet: nothing but `add`, `fact`, `harness init` and reading commands until its plan "
                                 f"runs. Start it with `dig-a harness run {s} --note FILE` (the plan, on Opus; FILE: purpose, what exists). "
                                 "The maintainer may pass --as-maintainer \"why\"." + (f" [{invalid}]" if invalid else ""))
        raise lib.FolioError(f"{what} changes the book {s} and runs only inside a harness run: `dig-a harness run {s}` (the next due "
                             f"unit, plan or step), `dig-a harness run {s} --wave`, or `dig-a harness run {s} UNIT`. The maintainer may pass "
                             "--as-maintainer \"why\"." + (f" [{invalid}]" if invalid else ""))
    k = run["kind"]
    if k == "judge":
        raise lib.FolioError(f"run {run['id']} is a judge: it changes nothing; put what should change in the verdict's what_instead")
    if k == "review":
        raise lib.FolioError(f"run {run['id']} is a review: it changes nothing; put what should be done in a finding's how")
    if k == "triage":
        raise lib.FolioError(f"run {run['id']} is a triage: it changes nothing; put what should be done in an action's task")
    if k in ("project", "tool"):
        if run.get("root"):
            raise lib.FolioError(f"run {run['id']} works on its own copy of dig-a's code and changes no book: measure with reading commands; "
                                 "what a book needs after your change, say in your report (the units are refreshed once it is kept)")
        if a.cmd == "project" and a.action == "improve" and k != "project":
            raise lib.FolioError("`dig-a project improve` records a project step: only a project run does (dig-a project run)")
        return
    if project_wide:
        raise lib.FolioError(f"{what} is not this run's work (run {run['id']}: {k} of {run['slug']})")
    for s, page in slugs:
        if s != run["slug"]:
            raise lib.FolioError(f"run {run['id']} works on {run['slug']}, not {s}")
    if a.cmd == "harness":
        act, unit = a.action, getattr(a, "unit", None)
        if act == "next":
            raise lib.FolioError(f"the runner hands out units: this run's is {run['unit'] or k} (its brief is your prompt; "
                                 f"`dig-a harness brief {run['slug']} {run['unit']}` prints it again)")
        if act == "improve" and k != "step":
            raise lib.FolioError(f"`harness improve` is the book's step: a step run does it (dig-a harness run {run['slug']} --step)")
        if act in ("done", "release", "refresh") and (unit != run["unit"] or (act == "refresh" or getattr(a, "refresh", False)) != (k == "refresh")):
            raise lib.FolioError(f"run {run['id']} is the {k} of {run['unit'] or run['slug']}: `harness {act}` of "
                                 f"{unit}{' --refresh' if getattr(a, 'refresh', False) else ''} is not its work")
        return
    if k in ("unit", "refresh", "comments"):
        from . import harness as H
        pages = set(run.get("pages") or next((u for u in H.load(run["slug"])["unit"] if u["id"] == run["unit"]), {}).get("pages") or [])
        bad = sorted({p for _, p in slugs if p is not None and pages and p not in pages})
        if bad:            # R69: an element outside the unit's pages that a reference printed on them points at (its notes, a key)
            from . import printrefs
            mine = printrefs.outside_targets(run["slug"], pages)
            still = set()
            for r in _refs(a):
                try:
                    ref = lib.Ref.parse(r) if "/" in r else None
                except lib.FolioError:
                    continue
                el_ = ref.element if ref is not None else None
                if ref is not None and not el_ and a.cmd == "read":       # `read BOOK/pM --as PART` makes the element pM/PART
                    el_ = getattr(a, "name", None)
                if ref is not None and ref.page in bad and not (el_ and (ref.page, el_) in mine):
                    still.add(ref.page)
            bad = sorted(still)
        if a.cmd == "batch" and pages:
            bad += [p for p in range(a.first, a.last + 1) if p not in pages][:3]
        if bad:
            raise lib.FolioError(f"pdf {', '.join(map(str, bad))} is not a page of unit {run['unit']} "
                                 f"({min(pages)}-{max(pages)}): a run changes only its own unit's pages, and the elements elsewhere that "
                                 "references printed on them point at (their notes, a key, a header: record the reference first, "
                                 "dig-a refs REF --add --kind KIND --to pN/ELEMENT), or that a doubt on them waits on (the part of "
                                 "another page that settles it: dig-a decide REF --waits-on pN/ELEMENT:what, then read that region "
                                 "as that element); say in the report what else another page needs")


def pop_maintainer(argv: list[str]) -> tuple[list[str], str | None]:
    """`--as-maintainer "why"` anywhere on the command line: taken out before parsing."""
    out, why, i = [], None, 0
    while i < len(argv):
        t = argv[i]
        if t == "--as-maintainer":
            if i + 1 >= len(argv) or not argv[i + 1].strip():
                raise lib.FolioError("--as-maintainer needs a reason: --as-maintainer \"why\"")
            why, i = argv[i + 1], i + 2
            continue
        if t.startswith("--as-maintainer="):
            why = t.split("=", 1)[1]
            i += 1
            continue
        out.append(t)
        i += 1
    if why is not None and len(why.strip()) < 3:
        raise lib.FolioError("--as-maintainer needs a reason (a few words), recorded in library/runs/maintainer.jsonl")
    return out, why
