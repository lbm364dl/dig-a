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

import tempfile

from . import filelock
import json
import os
import shutil
import re
import secrets
import signal
import subprocess
import urllib.parse
import sys
import threading
import time
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import agy, direct, lib

KINDS = ("plan", "unit", "refresh", "step", "project", "tool", "judge", "comments", "triage", "review")
LOOKS_ONLY = ("judge", "triage", "review")      # runs that read and answer: no code, no docs, no method, no structure of a book
# R132: who finds it, records it. A triage (the whole book's leftovers) and a review (what a unit left) have the print, the sums and
# the other places of the book in hand: they record the settlements that evidence gives, with the commands and the checked claims a
# unit has, on the pages they answer for (`settle_pages`: a triage the pages of accepted units, a review its own unit's) and where
# no other run is working (`works_on`). Nothing else of the book changes by their hand: a table read again, lines or columns
# moved, the structure, the method, the units' log and the complaints stay tasks.
SETTLERS = ("triage", "review")
# each names its page or element, so that the gate can hold it to those pages (`explain-sums --write` runs over a whole book and is
# not among them: `check REF` records the same attempts on the table it checks)
SETTLES = ("confirm", "fix", "decide", "hold", "flag", "first-look", "looked", "readings", "check", "cite", "key", "pin", "refs")
TRIAGE_LOCK = "triage"          # held on the book while its triage looks and settles: no other run of the book starts meanwhile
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


class Busy(lib.DigaError):
    pass


# ---- config ------------------------------------------------------------------------------------------------------------------

def config() -> dict:
    cfg = tomllib.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    over = lib.home() / "harness-run.toml"
    if over.is_file():
        for sect, vals in tomllib.loads(over.read_text(encoding="utf-8")).items():
            if isinstance(vals, dict):
                cfg.setdefault(sect, {}).update(vals)
    return cfg


def settings_for(kind: str, cfg: dict | None = None, job: str | None = None) -> dict:
    """Model, effort, budget and time limit of a kind of run. `job`: a key of its own in harness-run.toml for runs of this kind
    that do another job (R132: `task`, the settle loop's own tasks to units, which are refresh runs); where the file has no such
    key, the kind's."""
    cfg = cfg or config()
    if kind not in KINDS:
        raise lib.DigaError(f"unknown kind of run {kind}: one of {', '.join(KINDS)}")

    def of(section: str):
        vals = cfg.get(section) or {}
        return vals[job] if job and vals.get(job) is not None else vals.get(kind)
    # R93: agents served somewhere else (a model server inside a cluster job): one model does every kind of run
    o_model, o_effort = agent_override(kind)
    prog, model = split_model(o_model or os.environ.get("DIGA_AGENT_MODEL") or of("model") or cfg["model"][kind])
    gw = gateway_for(kind, cfg)
    if gw and prog not in ("claude", "direct"):
        raise lib.DigaError(f"the gateway serves Claude Code runs only: {kind} is set to run on {prog} ([gateway] kinds or "
                             "DIGA_AGENT_GATEWAY, and [model] or DIGA_AGENT)")
    priced = PROGRAMS[prog].priced and not gw
    return {"model": gw["model"] if gw else model, "program": prog, "effort": o_effort or of("effort"),
            "budget": of("budget_usd") or 0 if priced else 0, "timeout": int(cfg["run"].get("timeout_minutes", 240)) * 60,
            "gateway": gw, "own_vision": own_vision_for(kind, cfg)}


def split_model(spec: str) -> tuple[str, str]:
    prog, sep, model = str(spec).partition(":")
    return (prog, model) if sep and prog in PROGRAMS else ("claude", str(spec))


def agent_override(kind: str) -> tuple[str | None, str | None]:
    found: tuple[str | None, str | None] = (None, None)
    for part in (x.strip() for x in os.environ.get("DIGA_AGENT", "").split(",")):
        k, _, v = part.rpartition("=")
        if not v or k not in ("", kind):
            continue
        model, _, effort = v.partition("@")
        found = (model or None, effort or None)
        if k:
            return found
    return found


def own_vision_for(kind: str, cfg: dict) -> bool:
    on = os.environ.get("DIGA_OWN_VISION", "").strip()
    if on:
        return on in ("1", kind) or kind in on.split(",")
    return kind in ((cfg.get("vision") or {}).get("own") or [])


def gateway_for(kind: str, cfg: dict | None = None) -> dict | None:
    g = (cfg or config()).get("gateway") or {}
    on = os.environ.get("DIGA_AGENT_GATEWAY", "").strip()
    if not (kind in (g.get("kinds") or []) or on in ("1", kind) or kind in on.split(",")):
        return None
    return {"model": g.get("model") or "default/llm", "autocompact": int(g.get("autocompact") or 0),
            "requests_per_minute": int(g.get("requests_per_minute") or 0), "tokens_per_minute": int(g.get("tokens_per_minute") or 0)}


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
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return None


def save_run(run: dict) -> None:
    d = Path(run["dir"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".run.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(d / "run.json")


def _alive(pid) -> bool:
    try:
        return lib._alive(int(pid))
    except (TypeError, ValueError, OverflowError):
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
    if run.get("agent_ended"):          # a project step whose agent has ended while its change is judged and brought in (R137)
        return None, f"run {rid}'s agent has ended ({run['agent_ended'][:19]}): what it handed in is being judged"
    if not _alive(run.get("pid")):
        return None, f"run {rid} is no longer running (its runner, pid {run.get('pid')}, is gone)"
    return run, None


def agent_name(kind: str, model: str, slug: str | None, unit: str | None, rid: str, program: str = "claude") -> str:
    what = " ".join(x for x in (slug, unit if unit and kind != "step" else kind if kind in ("step", "project", "tool", "judge", "triage") else None) if x)
    if kind == "review":
        what = f"{slug}, review of {unit}"
    return f"{program} subagent ({model}, {what}, run {rid})"


def set_run_model(run: dict, model: str) -> None:
    """Update a run's model and keep its provenance `by` name in sync."""
    run["model"] = model
    run["by"] = agent_name(run["kind"], model, run.get("slug"), run.get("unit"), run["id"], run.get("program") or "claude")


def new_run(kind: str, slug: str | None, unit: str | None, note: str | None = None, cfg: dict | None = None, job: str | None = None) -> dict:
    s = settings_for(kind, cfg, job)
    rid = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + "-".join(x for x in (unit if kind not in ("step", "project", "tool", "judge", "triage") else kind,) if x) \
        + "-" + secrets.token_hex(2)
    rid = re.sub(r"[^A-Za-z0-9_.-]+", "_", rid)
    run = {"id": rid, "kind": kind, "slug": slug, "unit": unit, "program": s["program"], "model": s["model"], "effort": s["effort"],
           "budget_usd": s["budget"], "timeout_s": s["timeout"], "by": agent_name(kind, s["model"], slug, unit, rid, s["program"]),
           "dir": str(run_dir(rid, slug)),
           "started": lib.now(), "status": "prepared", "pid": os.getpid(), "session_id": str(uuid.uuid4()),
           "note": note, "started_by": os.environ.get("DIGA_BY") or os.environ.get("USER")}
    if job:
        run["job"] = job
    if s.get("gateway"):
        run["gateway"] = s["gateway"]
    if s.get("own_vision"):
        run["own_vision"] = True
    if kind == "unit":
        run["hooks"] = unit_hooks(cfg)
        run["box_rules"] = unit_box_rules(cfg, slug, unit)
    return run


def unit_hooks(cfg: dict | None = None) -> list[str]:
    from . import unithooks
    spec = os.environ.get("DIGA_UNIT_HOOKS")
    try:
        return unithooks.chosen(spec if spec is not None else ((cfg or config()).get("hooks") or {}).get("unit") or [])
    except ValueError as e:
        raise lib.DigaError(f"{e} (DIGA_UNIT_HOOKS, or [hooks] unit in harness-run.toml)") from None


def unit_box_rules(cfg: dict | None, slug: str | None, unit: str | None) -> bool:
    from . import boxrules
    try:
        return boxrules.arm(boxrules.switch_spec(cfg if cfg is not None else config()), slug, unit)
    except ValueError as e:
        raise lib.DigaError(f"{e} (DIGA_BOX_RULES, or [boxes] rules in harness-run.toml)") from None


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
            filelock.lock(self.f, blocking=False)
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
            filelock.unlock(self.f)
        finally:
            self.f.close()


def locked(slug: str | None, unit: str) -> str | None:
    """The run holding a unit's lock, or None."""
    p = runs_root() / (slug or "_project") / ".locks" / f"{unit}.lock"
    if not p.exists():
        return None
    with open(p, "a+", encoding="utf-8") as f:
        try:
            filelock.lock(f, blocking=False)
            filelock.unlock(f)
            return None
        except OSError:
            f.seek(0)
            return f.read().strip() or "?"


def works_on(slug: str, but: str | None = None) -> list[dict]:
    """The runs working on a book now, each with the pdf pages it may change: [{lock, run, pages}], pages None for any page of the
    book. Read from the locks held under runs/<slug>/.locks, which each run holds for as long as it works (freed at once if it is
    killed): a unit's lock (a unit run, a refresh, a review of it) stands for the unit's pages, a comments run or a trial for the
    pages in its run record, a book step for the pages of the units accepted when it began (step_pages), a plan and a triage for the whole book; a change to dig-a made in the repository itself for
    every book. Left out: judges (they change nothing), the settle loop's own lock (the runs it starts hold theirs), the locks
    run `but` holds itself, and a run on a copy of dig-a's code, which changes no book (R137: a project step is one)."""
    d = runs_root() / slug / ".locks"
    if not d.is_dir():
        return []
    pages_of: dict | None = None
    out = []
    for p in sorted(d.glob("*.lock")):
        name = p.stem
        if name.startswith("judge-") or name == "settle":
            continue
        rid = locked(slug, name)
        if not rid or (but and rid == but):
            continue
        if pages_of is None:
            try:
                from . import harness as H
                pages_of = {u["id"]: list(u.get("pages") or []) for u in H.load(slug).get("unit", []) if u.get("kind") != "plan"}
            except Exception:          # noqa: BLE001  (a harness that cannot be read: every lock stands for the whole book)
                pages_of = {}
        unit = name[len("review-"):] if name.startswith("review-") else name
        pages = pages_of.get(unit)
        if pages is None and name == "step":
            pages = step_pages(slug, rid)
        if pages is None:
            pages = (find_run(rid) or {}).get("pages")
        out.append({"lock": name, "run": rid, "pages": sorted(set(pages)) if isinstance(pages, list) and pages else None})
    for name in ("project", "tool"):          # a change to dig-a made in the repository itself may change any book; one made on
        rid = locked(None, name)                # a copy of the code changes none (a project step, R137; the loop's tool runs
        if rid and rid != but and not (find_run(rid) or {}).get("root"):          # hold another lock altogether)
            out.append({"lock": name, "run": rid, "pages": None})
    return out


def step_pages(slug: str, rid: str) -> list | None:
    from . import harness as H
    began = (find_run(rid) or {}).get("started")
    if not began:
        return None
    try:
        h = H.load(slug)
        acc: dict = {}
        for e in H.events(slug):
            if e.get("event") in ("done", "rejected", "released", "claimed") and str(e.get("at") or "") < began:
                acc[e.get("unit")] = e["event"]
        pages = {p for u in h.get("unit", []) if u.get("kind") != "plan" and (acc.get(u["id"]) == "done" or u.get("settled_by"))
                 for p in u.get("pages") or []}
    except Exception:          # noqa: BLE001
        return None
    return sorted(pages)


def settle_pages(run: dict) -> tuple[set, dict]:
    """The pdf pages a settling run may record on, from the harness's own state (not from the locks: a unit that is todo, or
    claimed by a run that died, holds no lock): (the pages, {a page it may not: why}).
    - a triage: the pages of accepted units, and of those only: a page a unit that is todo or claimed also holds is that unit's
      to work first, whoever else holds it;
    - a review: its own unit's pages, under the same rule: what it finds on another unit's page goes back as a finding (two
      reviews at once could otherwise both record on a third unit's page, each lock covering its own unit only);
    - a page no unit holds, never: nothing on it has been through a hand-in and no leftover of it is listed (the loop does not see
      such pages: a book step gives them units). It may still be read and cited as evidence."""
    from . import harness as H
    _, st, _ = H.state(run["slug"])
    done, open_ = {}, {}
    for uid, u in st.items():
        if u["unit"].get("kind") == "plan":
            continue
        for p in u["unit"].get("pages") or []:
            (done if u["state"] == "done" else open_).setdefault(p, []).append(f"{uid} ({u['state']})" if u["state"] != "done" else uid)
    mine = set((st.get(run.get("unit")) or {}).get("unit", {}).get("pages") or []) if run["kind"] == "review" else None
    ok = {p for p in done if p not in open_ and (mine is None or p in mine)}
    why = {p: f"a page of unit {', '.join(us)}, not accepted yet: its own run works it first" for p, us in open_.items()}
    if mine is not None:
        why.update({p: f"a page of unit {', '.join(done[p])}, not of {run['unit']}, the unit this run reviews" for p in done if p not in mine and p not in why})
    return ok, why


def _no_triage_run(slug: str) -> None:
    """Other runs of a book wait while its triage looks and settles (R132): it records settlements on any accepted unit's pages,
    so no other run starts on the book's pages until it has ended."""
    rid = locked(slug, TRIAGE_LOCK)
    if rid:
        raise Busy(f"the triage of {slug} (run {rid}) is settling what is left on its accepted units' pages: wait for it (dig-a harness runs {slug})")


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
    "region and box. A picture comes in one request, not two: `dig-a view … --out PATH` (a .png in your run folder) and a Read of PATH "
    "in the same message, the Bash call first. --seen is always what you saw printed: the readers' agreement is no check against the print and is not "
    "recorded as one. Before you act on a reading you judge wrong, record the diagnosis as fields dig-a checks (R115: `dig-a diagnose REF --kind KIND --rows … --cols …` with `--crop \"DPI: rNNN/col=FIG …\"`, `--sum`, `--from-reading` or `--from-issue`); an adoption or an amend of 3+ cells that changes cells names it (`--answers iNNN`). Lines that slipped: `dig-a check` raises one check:slip doubt per run (`dig-a slips REF`); check the print on a line of it, then move the reader's figures (`dig-a slips REF --move iNNN --crop \"DPI: rNNN/col=FIG\"`), `dig-a reread REF --bands 12`, or confirm the table; never by typing the table. Figures in another column or line: `dig-a move REF --answers iNNN` (each move recorded per cell, R119), not an import.")


OWN_EYES = (
    "- Read the print through dig-a's readers first: (1) a reader on the whole table (`dig-a read`); never type a table's figures by "
    "eye in place of a reading. In this run your own eyes may come second ([vision] own, a trial of R157): where a figure is in "
    "doubt or the readers disagree, you may look at the smallest crop that answers (one contact sheet of those cells, `dig-a view "
    "CELL CELL …`) before or instead of the readers again on a crop (`dig-a crossread`, still there: it is the evidence a person "
    "can check without your eyes). What you see is a look, never a reading: record it as one (`--crop \"DPI:[k]=d what you saw\"`, "
    "`--seen`), under your own name, which says your model; never as what a reader read (`--read` is for dig-a's readers), and it "
    "counts as no reader's agreement. A look alone does not overrule what two readers read: docs/review.md says when it settles. ")


def readers_first(run: dict, words: dict) -> str:
    text = READERS_FIRST.replace("a Read of PATH", f"a {words['read']} of PATH").replace("the Bash call first", f"the {words['shell']} call first")
    if not run.get("own_vision"):
        return text
    return OWN_EYES + text[text.index("A picture comes in one request"):]


FACTS_FIRST = (
    "- What you record about a figure is fields, not a paragraph (R114): the arithmetic as an equation over cells dig-a checks "
    "(`--relation \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\"`; a sum that is off: `\"r001..r010 - r011 = 10\"`), the same figure "
    "elsewhere (`--same pN/PART/ROW/COL`), what a crop showed (`--crop \"700:[2]=9 what you saw\"`: a digit counts as seen only when named so), what readers read (`--read vlm=…`), the "
    "readings left (`--candidates \"6|0\"`), with the codes and claims as before, on decide, hold, confirm, fix and flag. `--use 1??` "
    "with a ? for each digit no evidence gives: a digit you give that no field settles is recorded as guessed (the value a suggestion). The text (`--decision`, `--note`, "
    "`--reason`) is at most 140 characters, for what no field holds; dig-a refuses a longer one and a field that is false.")


# R132: what a triage and a review may change, in the words they are given (the gate, `gate_check`, holds them to it)
_SETTLES_LIST = ", ".join(f"`{c}`" if c != "readings" else "`readings --apply`" for c in SETTLES)
SETTLES_RULE = (
    f"You record the settlements your evidence gives, yourself, with the commands a unit settles with (`dig-a` {_SETTLES_LIST}: "
    "each `--help` says what it needs, and "
    "dig-a checks every claim; each names its page or element), on {where}, where no other run is working. A refusal says why "
    "(another unit's page, a unit not accepted yet, a run at work there): that place stays a task. Nothing else changes by your "
    "hand: a table read again, lines or columns moved, the structure, the book's method and brief, the units' log and the "
    "complaints, dig-a's code, docs and tests. You write no file of the book, so AGENTS.md 6 (try it, measure, record it in "
    "method/experiments.toml) is not yours to record: a better way you see, and what those need, say")

# what a settlement may claim, in every book (judge 20261126T122504-judge-1725: a triage settled 18 doubts with `same:` on a twin
# column, closed two cells "as printed" calling their blocks' gaps rounding, and nine flags with --seen "table as stored")
TRUE_SETTLEMENTS = (
    "- A settlement says only what is true of the print (AGENTS.md 3, 4). (a) `same:` (`--same`, `--settled-by same:`) is for "
    "one figure the book prints twice (a carried line, a total repeated in a summary, a table continued): never for two "
    "statistics that are usually equal (two columns of one line, this year and last): such a pair says where to look, is named "
    "in the doubt's text, and settles nothing. (b) A sum that does not close is a doubt on its block, on the total, naming the "
    "gap as a relation (`\"r001..r010 - r011 = 3\"`), and stays one until the cell at fault is found. Before you close a "
    "cell's doubt as printed while a sum it is in does not close, see that the block carries such a doubt, or raise it: the "
    "closing must not take away the only record that the block is off. Call a gap rounding only where the book's sums are "
    "shown to be rounded (most sums of that kind off by a unit or two, measured), never because this gap is small. "
    "(c) `--seen` is only what you looked at on the print, at that place: what a command printed is not seen. Where no listed "
    "answer is true (a doubt gone stale that only a tool's output speaks against), look at the print and say what it shows, or "
    "give the true answer with `--propose` or a flag: never fill a field to get a command through. "
    "(d) A digit this copy does not show is no person's question (R138): the cell's evidence and a refusal say what the book's own "
    "digits read there and which claim records it (the sum where they read its digit; `read:` where they read the digit on record; "
    "after a look that cannot tell, `--crop \"DPI:[k]=? …\"`, the digit on record or, where its readers mix up the two digits, the "
    "sum's); a digit nobody can tell and nothing gives is recorded so (`--settled-by untold:` with that look and the cell as it "
    "stands as `--use`), with what was tried: a stated uncertainty that waits on nobody.")

ELSEWHERE_SETTLER = (
    "- Print elsewhere in the book that would settle a doubt (the same figure in another table, a total, the items that add up to "
    "it, a carried line) you go and get. Find it from the book's structure first (`dig-a map BOOK --for REF/ROW/COL`, the contents); "
    "`dig-a find BOOK \"…\" --whole` only helps, and its silence proves nothing. Where it is read: add up what has to be added and "
    "settle with a claim dig-a checks (`--settled-by same:pN/PART/ROW/COL | sum:…`, a `--relation` with cells of other pages), or "
    "cite it. Where it is not read: ask (`dig-a see BOOK/pN --ask \"…\" --box …`, writes nothing), and leave the doubt waiting on it "
    "(`--waits-on pN[/PART][:what]`): reading it as a table is a unit's work, a task (R110).")


def rules(run: dict) -> str:
    k, slug, unit = run["kind"], run["slug"], run["unit"]
    words = program_of(run).words
    scope = {"plan": f"the book {slug} (its plan unit)", "unit": f"unit {unit} of {slug}: its pages only",
             "refresh": f"the refresh of unit {unit} of {slug}: its pages only", "step": f"the book {slug} (its improvement step)",
             "project": ("nothing of a book (the project step works on a copy of dig-a's code): from you they take only your "
                         "hand-in (`dig-a project improve`) and the closing of complaints your change fixes (`dig-a complaints SLUG "
                         "--fixed|--awaiting-refresh|--rejected cNNN --how \"…\"`), and both are written only when your change is kept"
                         if run.get("root") else "every book (the project step)"), "tool": "every book (a change to dig-a)",
             "judge": "nothing: a judge reads and measures, it changes no book, no code and no docs",
             "review": f"the doubts on the pages of unit {unit} of {slug}: settlements only (below)",
             "triage": f"the doubts on the pages of {slug}'s accepted units: settlements only (below)",
             "comments": f"the reviewers' comments queued for {slug}: the pages they are on only (pdf {', '.join(map(str, run.get('pages') or []))})"}[k]
    code = ("You change nothing: no book, no code, no docs, no tests; read, run read-only commands and tests, and give the verdict."
            if k == "judge" else
            SETTLES_RULE.format(where="the pages of the book's accepted units" if k == "triage" else f"the pages of unit {unit}")
            + (" in your actions (a rule for the book's units: `sooner`)." if k == "triage" else " in your findings.")
            if k in SETTLERS else
            "You may change dig-a itself (src/, docs/, tests/) as the task needs, with a test for every change; run "
            "`.venv/bin/python -m pytest -q -n 12` (the suite on 12 processes; without `-n` where pytest-xdist is not installed) before you finish." if k in ("project", "tool") else
            "Never edit dig-a's code, docs or tests (src/, docs/, tests/, AGENTS.md, CLAUDE.md): a fix only dig-a can make is a "
            "complaint scoped to dig-a in your report.")
    return "\n".join([
        f"You are an agent started by dig-a's harness runner (`dig-a harness run`), not the coordinator and not a chat session. "
        f"Run {run['id']}: " + (f"{k} {unit} of {slug}" if unit and k in ("unit", "refresh", "review") else f"{k} of {slug}" if slug else k)
        + f", on {run['model']}{words['via']}. Work in {run.get('root') or REPO} (the repository); the command is `.venv/bin/dig-a` (`dig-a` below)."
        + (f" {words['start']}" if words["start"] else "")
        + (f" This directory is a copy of dig-a's code made for this run alone (other runs are changing their own copies at the same "
           f"time): change the code only here, never under {REPO}. The library it reads is the real one, and this run changes no book: "
           "measure on it with reading commands and scripts." if run.get("root") else ""),
        "",
        "Fixed rules of every run:",
        f"- Your work is the one thing below. Commands that change a book check the run token DIGA_RUN set for you and work only on {scope}. "
        "Do not unset it, do not set DIGA_MAINTAINER, never pass --as-maintainer.",
        f"- Your name in the record is set for you (DIGA_BY = \"{run['by']}\"); do not pass another --by.",
        f"- Files of your own (report, notes, scratch scripts) go in the run folder {run['dir']}; the book's own files (method/, its brief) "
        "only as the brief says. " + code + " Do not commit, push or reset anything in git.",
    ] + ([words["denied"]] if words["denied"] else []) + [
        "- Do not wait on what can run side by side. Readings of several pages (each takes about a minute, most of it waiting for the "
        "reader) are started together, not in a loop one after another: each `dig-a read …` (`--times N` for N readings of one page at "
        "once) in the background (`cmd & … ; wait`), each writing to its own file. The same for anything slow that does not depend on "
        "the other: start it, go on with other pages, come back. Several readings of a table are reconciled by you, all of them: "
        "`dig-a readings REF` aligns them line by line.",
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
    ] if k in ("unit", "refresh", "comments") else [ELSEWHERE_SETTLER, FACTS_FIRST, TRUE_SETTLEMENTS] if k in SETTLERS else [])
        + ([readers_first(run, words)] if k not in ("project", "tool", "judge") else []) + ([] if k in LOOKS_ONLY else [
        "- What a page needs (figures set apart only by space that are really columns, a heading that recurs, a layout quirk) you work "
        "out on that page and apply there. Do not turn it into a rule for the whole book, and never for dig-a, unless you saw it on "
        "several pages and checked pages where it would be wrong; then propose it in your report: proposed changes are judged before "
        "they are kept (docs/requests.md R58, R60).",
    ]) + [
        "- Efficiency: emit no narration between tool calls; read any pre-rendered contact sheets directly in parallel without re-running "
        "`dig-a view`; batch all CLI mutations in one `.venv/bin/dig-a do -q <<'EOF' ... EOF` call (one command per line, no leading `dig-a`; "
        "keep `--decision`/`--note`/`--reason` <= 140 chars); never use `sleep` to wait for commands (run synchronously or use `wait`); "
        "skip `--help` when the usage sheet below answers it.",
    ])


def _units_left(slug: str) -> bool:
    from . import harness as H
    try:
        return any(u["state"] != "done" for u in H.state(slug)[1].values() if u["unit"].get("kind") != "plan")
    except Exception:          # noqa: BLE001
        return True


def step_brief(slug: str, why: str | None, did: str = "") -> str:
    return "\n".join([
        f"You own the improvement step of the book `{slug}` (docs/harness.md: 'How it improves itself', 'Complaints: filed until fixed', "
        "'Book step: one reading trial', 'Book step: record the printed structure', 'A comment's reach').",
        f"The harness says: {why or 'a step is due'}",
        f"1. `dig-a harness status {slug}`, `dig-a quality {slug}`, the reports in harness-log.jsonl, `dig-a comments {slug}`.",
    ] + ([
        "   Read the reports beside what the units did, below: counted by dig-a from their transcripts and guide.jsonl since the last "
        "step, not what they wrote about themselves. Open a unit's transcript where you want to see more.",
    ] + ["   " + x for x in did.splitlines()] if did else []) + [
        f"2. File every report's harness line (`dig-a complaints {slug} --unfiled`, then `--file UNIT --text …`, `--same cNNN` or `--nothing \"why\"`); fix or "
        "reject what was reported 3 times or more; a cause only dig-a can fix is `--scope cNNN dig-a`.",
        "3. Change the book's brief, hints or checks for what the reports show (fold lessons into the brief's sections; keep it short).",
        (f"4. One reading trial (`dig-a reading-trial {slug} --ideas`; start it in the background and go on with the rest), and backfill a few legacy cases"
         if _units_left(slug) else "4. No reading trial: every unit of the book is accepted, so no page is left that a reading change would be used on. Backfill a few legacy cases") + f" (`dig-a harness refresh-list {slug}`, "
        f"`dig-a structure {slug} --backfill`).",
        f"5. A change you keep is judged first: `dig-a judge --book {slug} --why \"…\"` with no paths judges your change to the book's "
        f"files against the copy dig-a took when this step began (`{BOOK_BEFORE}/` in your run folder; give paths of the book to judge "
        "part of it). It takes up to an hour: start it in the background with its output to a file of your run folder and wait on "
        "that file (never on a process name: a `pgrep -f` pattern matches your own shell). Do what its verdict says.",
        f"6. `dig-a harness improve {slug} --what \"…\" --result \"…\" --judged RUN` with the options it asks for. It records the step, then "
        "rechecks every accepted unit: let it run to the end.",
        "Units of this book may be running beside you, each on its own pages (docs/harness.md, 'A book step beside its units'): they "
        "read the method as it stood when they started, and your recheck runs the book's check again on what they hand in meanwhile. "
        "Change the book's method files and the accepted units' pages, not a page a running unit holds; reports handed in after "
        "you began are the next step's to file.",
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
        "3. Close the complaints you fixed (`dig-a complaints SLUG --fixed cNNN --how …` or `--awaiting-refresh`): each is taken down "
        "and written to its book when your change is kept.",
        "4. `dig-a project improve --what \"…\" --result \"…\" --expects \"…\"` with `--refresh-item KIND` or `--no-refresh-because \"…\"`: "
        "your hand-in. It runs the whole suite on your change, in your copy, and refuses while a test fails for it (a few minutes: "
        "give the command a timeout of 40 minutes, or start it in the background and wait for it).",
        "You work on a copy of dig-a's code, and the books are being extracted while you do (R137): nothing waits for you, and "
        "nothing you change is in the repository until you have ended. Then dig-a has exactly your change judged (a judge run: "
        "start none yourself); only if it is kept is it brought into the repository, the step recorded, your complaint closures "
        "written and every book rechecked. A command over every book that your change calls for (a backfill, pins again) is not "
        "yours to run from the copy: name it in your report, with why, for after the change is in.",
    ])


def unit_brief(slug: str, unit: dict, h: dict, box_rules: bool = False) -> str:
    from . import harness as H
    out = [H.brief(slug, unit, h, box_rules) if box_rules else H.brief(slug, unit, h)]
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
            f"layout, pins, and the bulk settle of the cells arithmetic settles: mechanical.log in your run folder), so the list is "
            f"what is left; if a pins item is still on it, that command failed: run it yourself and say so in the report; a settle item "
            f"still on it is one the command left, with why (dig-a readings REF --settle-strong), or one of a table where the command "
            f"would also correct a figure: dig-a applied nothing there (a correction is an agent's): dig-a reconcile REF proposes each "
            f"correction with the readers and the sum it rests on and what speaks against it; accept what you judge right (--accept), "
            f"and look only where it is contested or something seems off.")


def prompt_for(run: dict, h: dict | None, note_text: str | None, task_text: str | None = None) -> str:
    k, slug, unit = run["kind"], run["slug"], run["unit"]
    if k in ("plan", "unit"):
        u = trial_unit(run) if run.get("trial") else next(u for u in h["unit"] if u["id"] == unit)
        body = unit_brief(slug, u, h, box_rules=True) if run.get("box_rules") else unit_brief(slug, u, h)
        body = body.replace("--report <file> --by <you>", f"--report {run['dir']}/report.md")
    elif k == "refresh":
        body = refresh_brief(slug, unit)
    elif k == "comments":
        body = comments_brief(slug, run, h)
    elif k == "step":
        from . import harness as H, reachsteps as RS
        from . import unitsdid
        try:
            did = unitsdid.digest(unitsdid.since_step(slug))
        except Exception as e:
            print(f"dig-a: what the units did is left out of the step's prompt: {type(e).__name__}: {e}", file=sys.stderr)
            did = ""
        body = step_brief(slug, H.gate(slug) or ("comments that reach the whole book are queued for it (R127)" if run.get("queued") else None), did)
        if run.get("queued"):
            its = RS.items(slug, with_reach=False)
            body += "\n".join([""] + RS.step_part(slug, [its[i] for i in run["queued"] if i in its]))
        try:                   # the places units said the book's own check does not fit: answered on the print (misfits.py)
            from . import misfits as MF
            body += "\n".join(MF.step_part(slug, H.state(slug)[1], run.get("started")))
        except Exception as e:     # noqa: BLE001  (never stops a brief)
            print(f"dig-a: the misfit claims are left out of the step's prompt: {type(e).__name__}: {e}", file=sys.stderr)
    elif k == "project":
        from . import reachsteps as RS
        body = project_brief()
        if run.get("queued"):
            its = RS.items(None, with_reach=False)
            body += "\n".join([""] + RS.project_part([its[i] for i in run["queued"] if i in its]))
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


SHEET_FOR = {"unit": "unit", "plan": "unit", "refresh": "refresh", "comments": "review",
             "review": "review", "triage": "review", "step": "step", "judge": "judge"}


def sheet_for(run: dict, cfg: dict | None = None) -> str | None:
    kinds = ((cfg or config()).get("usage") or {}).get("sheet") or []
    return SHEET_FOR.get(run.get("kind")) if run.get("kind") in kinds else None


def system_text(run: dict, cfg: dict | None = None, agents_md: bool = True) -> str:
    root = Path(run.get("root") or REPO)
    agents = (root / "AGENTS.md").read_text(encoding="utf-8") if agents_md and (root / "AGENTS.md").is_file() else ""
    which = sheet_for(run, cfg)
    run["usage_sheet"] = which
    sheet = ""
    if which:
        from . import cli, needs
        sheet = needs.sheet(cli.parser(), which)
    return rules(run) + ("\n\n" + agents if agents else "") + ("\n\n" + sheet if sheet else "")


def _tmp() -> str:
    """The scratch folder agents may write in: /tmp on POSIX, as always (a TMPDIR set in the environment does not move it); Windows has
    no /tmp, so there the system's temporary folder."""
    return "/tmp" if os.name != "nt" else tempfile.gettempdir()


def writable(run: dict) -> list[str]:
    if run["kind"] in LOOKS_ONLY:
        return [run["dir"], _tmp()]
    if run.get("root"):             # a run on its own copy of dig-a's code (R89): that copy, and no book
        return [run["root"], run["dir"], _tmp()]
    if run["kind"] in ("project", "tool"):
        return [str(REPO), str(lib.home()), run["dir"], _tmp()]
    return [str(lib.source_dir(run["slug"])), run["dir"], _tmp()]


def _triage_schema(review: bool = False) -> dict:
    from . import settling
    return settling.REVIEW_SCHEMA if review else settling.TRIAGE_SCHEMA


def schema_for(run: dict) -> dict:
    k = run["kind"]
    return JUDGE_SCHEMA if k == "judge" else _triage_schema() if k == "triage" else _triage_schema(True) if k == "review" else RESULT_SCHEMA


def command(run: dict, cfg: dict | None = None) -> list[str]:
    return program_of(run).command(run, cfg or config())


def claude_command(run: dict, cfg: dict) -> list[str]:
    r = cfg["run"]
    allowed = ["Bash", "Read", "Grep", "Glob"] + [f"Edit(/{p.rstrip('/')}/**)" for p in writable(run)]
    exe = os.environ.get("DIGA_CLAUDE") or r.get("claude", "claude")
    exe = shutil.which(exe) or exe          # Windows: `claude` is claude.cmd on the PATH, which Popen finds only by its full path
    cmd = [exe, "-p",
           "--output-format", "stream-json", "--verbose",
           "--model", run["model"],
           "--tools", ",".join(r.get("tools") or []),
           "--allowedTools", " ".join(allowed),
           "--disallowedTools", " ".join(r.get("deny") or []),
           "--permission-mode", "dontAsk", "--permission-prompts", "none",
           "--setting-sources", "project", "--settings", json.dumps(hook_settings(run)),
           "--disable-slash-commands", "--strict-mcp-config",
           "--session-id", run["session_id"], "--name", f"dig-a {run['id']}",
           "--json-schema", json.dumps(schema_for(run), separators=(",", ":")),
           "--append-system-prompt-file", str(Path(run["dir"]) / "system.md")]
    if run.get("effort"):
        cmd += ["--effort", run["effort"]]
    if run.get("budget_usd"):
        cmd += ["--max-budget-usd", str(run["budget_usd"])]
    if (run.get("gateway") or {}).get("autocompact"):
        cmd += ["--autocompact", str(run["gateway"]["autocompact"])]
    for p in writable(run):
        if p != str(run.get("root") or REPO):
            cmd += ["--add-dir", p]
    return _only_known_options(exe, cmd)


def hook_settings(run: dict) -> dict:
    if not run.get("hooks"):
        return {"disableAllHooks": True}
    from . import unithooks
    return unithooks.settings(run["hooks"], run["dir"])


_HELP: dict = {}


def _only_known_options(exe: str, cmd: list[str]) -> list[str]:
    """Drop the options this `claude` does not know (an older or newer Claude Code: `--permission-prompts` arrived after 2.1.220),
    each with its value; `claude --help` is read once per executable. Unknown help (no claude, a timeout) leaves the command as it is."""
    if exe not in _HELP:
        try:
            out = subprocess.run([exe, "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            _HELP[exe] = (out.stdout or "") + (out.stderr or "")
        except (OSError, subprocess.SubprocessError):
            _HELP[exe] = ""
    text = _HELP[exe]
    if not text:
        return cmd
    optional = {"--permission-prompts": 1, "--autocompact": 1}       # option -> how many values follow it
    out, i = [], 0
    while i < len(cmd):
        tok = cmd[i]
        if tok in optional and tok not in text:
            i += 1 + optional[tok]
            continue
        out.append(tok); i += 1
    return out


def child_env(run: dict) -> dict:
    from . import relay
    env = {k: v for k, v in os.environ.items()
           if k not in relay.key_names() and k not in API_CREDENTIALS and k not in ("DIGA_MAINTAINER", "DIGA_RUN")}
    env = program_of(run).env(run, env)
    env.update({"DIGA_RUN": run["id"], "DIGA_BY": run["by"], "DIGA_HOME": str(lib.home())})
    env["PATH"] = os.pathsep.join([str(REPO / ".venv" / "bin"), str(REPO / ".venv" / "Scripts"), env.get("PATH", "")])   # Scripts/: the venv's layout on Windows
    if run.get("root"):             # the copy's code is what `dig-a`, python and the tests load; the process starts there
        env["PYTHONPATH"] = f"{run['root']}/src"
        env["DIGA_ROOT"] = str(run["root"])
    return env


def claude_env(run: dict, base: dict) -> dict:
    from . import relay
    env = {k: v for k, v in base.items() if not ((k == "CLAUDECODE" or k.startswith("CLAUDE_CODE_")) and k not in KEPT_CLAUDE_VARIABLES)}
    env.update(UNATTENDED)
    ep = os.environ.get("DIGA_AGENT_ENDPOINT")
    if ep and urllib.parse.urlparse(ep).hostname in relay.gateway_hosts():
        raise lib.DigaError(f"DIGA_AGENT_ENDPOINT={ep} is the gateway itself: agents reach it only through the relay "
                             "(harness-run.toml [gateway] kinds, or DIGA_AGENT_GATEWAY=KIND for one run; docs/harness.md)")
    gw = run.get("gateway")
    if gw:
        ep = relay.url()
        env["DIGA_AGENT_KEY"] = "run:" + run["id"]
        cap = "; ".join(f"{k}={gw[k]}" for k in ("requests_per_minute", "tokens_per_minute") if gw.get(k))
        env["ANTHROPIC_CUSTOM_HEADERS"] = f"{relay.RUN_HEADER}: {run['id']}" + (f"\n{relay.CAP_HEADER}: {cap}" if cap else "")
    if ep:          # R93: the agents' model is served at another endpoint that speaks the Anthropic Messages API (vLLM, SGLang, a gateway)
        env.update({"ANTHROPIC_BASE_URL": ep, "ANTHROPIC_AUTH_TOKEN": env.get("DIGA_AGENT_KEY") or "none",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL": run["model"], "ANTHROPIC_DEFAULT_SONNET_MODEL": run["model"],
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": run["model"], "ANTHROPIC_SMALL_FAST_MODEL": run["model"],
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
    return env


# ---- what needs no judgement is done before the agent starts --------------------------------------------------------------------------

ARITHMETIC_BY = "dig-a bulk settle (arithmetic, before "          # how every such name begins


def arithmetic_by(run: dict) -> str:
    """The name dig-a's own bulk settle is recorded under when dig-a runs it before a run's agent starts: dig-a's, not the agent's
    (nobody looked: a sum is what each settlement rests on, and each carries its relation)."""
    return f"{ARITHMETIC_BY}{run['kind']} {run['id']})"


def settle_command(ref: str, run: dict | None = None) -> list[str]:
    """The bulk settle of one table (R131, R132): every cell a believed sum settles, by arithmetic alone."""
    return ["dig-a", "readings", ref, "--settle-strong", "--apply"] + (["--by", arithmetic_by(run)] if run else [])


CORRECTED = re.compile(r"done: (\d+) corrected, (\d+) settled, (\d+) restored")          # the bulk settle's own last line
PLANNED = re.compile(r"(\d+) to correct, (\d+) whose value stands with open doubts to close, (\d+) held")          # and its count of what it would do
NO_LOOK = ("not applied on this table: it would also correct {n} figure{s} to the value a sum and a reading give, and with no agent "
           "nobody judged them (a sum says which figure is true, not which is printed: dig-a reconcile proposes each with the readers "
           "it rests on and what speaks against it, and an agent accepts them)")


def bulk_settle(run: dict, ref: str) -> dict:
    """dig-a's own bulk settle of one table, with no agent: applied only where it changes no figure. The dry run first (`dig-a
    readings REF --settle-strong`); where its plan corrects a figure nothing is applied on the table and the plan is kept for the
    agent, who looks first. Why: the command's correction rests on a sum and a reading, and a reader that sees the total can
    give the figure that adds up where the print has another (TDC p20 r042/1871 prints 186 under 181 + 7; on 2026-11-26 the plan
    held 127 corrections over tdc-fr-1867-1876-p1 and none over seven other books). An agent that runs the command has read its
    dry run and may record a kept misprint first; dig-a alone has not.
    {cmd, exit, sec, out, corrected, settled, restored, would_correct, failed}."""
    dry = dig_a(run, ["readings", ref, "--settle-strong"])
    m = PLANNED.search(dry["out"])
    res = {**dry, "corrected": 0, "settled": 0, "restored": 0, "would_correct": 0, "failed": bool(dry["exit"] or not m)}
    if res["failed"]:
        return res
    fix, close, restore = map(int, m.groups())
    if fix:
        res.update(would_correct=fix, out=dry["out"].rstrip("\n") + "\n[" + NO_LOOK.format(n=fix, s="" if fix == 1 else "s") + "]\n")
        return res
    if not close + restore:          # nothing arithmetic settles here
        return res
    r = dig_a(run, settle_command(ref, run)[1:])
    d = CORRECTED.search(r["out"])
    res.update(cmd=r["cmd"], exit=r["exit"], sec=dry["sec"] + r["sec"], out=r["out"], failed=bool(r["exit"] or not d))
    if d:
        res.update(zip(("corrected", "settled", "restored"), map(int, d.groups())))
    return res


def mechanical_plan(slug: str, unit: str, run: dict | None = None) -> list[list[str]]:
    """The commands dig-a runs itself before a refresh agent starts, for the unit's pages: word boxes where a page has none, the
    page's layout where none is stored, the pin of every page the refresh list marks mechanical (boxes of tables, lines of
    texts), and the bulk settle of every table with cells arithmetic settles (the refresh kind `settle`, R132: no agent is needed
    for arithmetic; applied only where it changes no figure: bulk_settle). No model tokens; an agent then gets a list of what does
    need a look, with the boxes already as today's code finds them."""
    from . import harness as H, refresh, words
    u = next((x for x in H.load(slug)["unit"] if x["id"] == unit), None)
    if not u:
        return []
    pages = sorted(set(u.get("pages") or []))
    cmds: list[list[str]] = []
    no_words = [p for p in pages if words.load_words(slug, p) is None]
    if no_words:
        cmds.append(["dig-a", "ocr", slug, ",".join(map(str, no_words))])
    if not (run and run.get("job") == "task"):
        no_layout = [p for p in pages if words.load_layout(slug, p) is None]
        if no_layout:
            cmds.append(["dig-a", "layout", slug, *map(str, no_layout)])
    try:
        items = refresh.checklist(slug, u, handin=False)["items"]
    except Exception:          # noqa: BLE001  (the list is made again by the agent's first command; the preparation is best effort)
        items = []
    pin_pages = sorted({int(it["where"].rsplit("/p", 1)[1]) for it in items if it.get("mechanical") and it["kind"] == "pins" and "/p" in it["where"]}
                       | set(no_words))
    for p in pin_pages:
        cmds.append(["dig-a", "pin", f"{slug}/p{p}"])
    for it in items:
        if it.get("mechanical") and it["kind"] == "settle":
            cmds.append(settle_command(it["where"], run))
    return cmds


def dig_a(run: dict, args: list[str], timeout: int = 3600, extra_env: dict[str, str] | None = None) -> dict:
    """One of dig-a's own commands under a run's token, in a new process (the code as it stands on disk): {cmd, exit, sec, out}."""
    exe = REPO / ".venv" / "bin" / "dig-a"
    env = child_env(run)
    if extra_env:
        env.update(extra_env)
    if exe.exists():
        cmd = [str(exe), *args]
    else:          # a checkout with no environment of its own (a test, a worktree): this interpreter, and the package it runs
        cmd = [sys.executable, "-m", "diga", *args]
        env["PYTHONPATH"] = os.pathsep.join(x for x in (str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH")) if x)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True, timeout=timeout)
        rc, out = r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:          # noqa: BLE001
        rc, out = -1, str(e)
    return {"cmd": "dig-a " + " ".join(args), "exit": rc, "sec": round(time.time() - t0), "out": out}


def run_mechanical(run: dict, say=lambda *a: None) -> list[dict]:
    """Run the mechanical plan under the run's token, logged in the run's folder (mechanical.log). A command that fails is said and
    left to the agent (its item stays on the list). A bulk settle is applied only where it changes no figure (bulk_settle): a
    table where it would correct one is left whole to the agent, with the plan in the log."""
    cmds = mechanical_plan(run["slug"], run["unit"], run)
    done = []
    Path(run["dir"]).mkdir(parents=True, exist_ok=True)
    if not cmds:        # the brief names the log: it is there, and says why nothing ran
        (Path(run["dir"]) / "mechanical.log").write_text(
            "dig-a ran nothing before you on this unit's pages: every page has its word boxes and its layout, and no item of the refresh "
            "list is one dig-a runs by itself (a pins item marked mechanical, a settle item). Every item on the list is yours; a pins "
            "item there is a page's pin to run and look at.\n", encoding="utf-8")
        return done
    with open(Path(run["dir"]) / "mechanical.log", "w", encoding="utf-8") as log:
        for c in cmds:
            settle = c[1] == "readings" and "--settle-strong" in c
            r = bulk_settle(run, c[2]) if settle else dig_a(run, c[1:])
            log.write(f"$ {r['cmd'] if settle else ' '.join(c)}\n{r['out']}\n[exit {r['exit']}, {r['sec']} s]\n\n")
            done.append({"cmd": " ".join(c), "exit": r["exit"], "sec": r["sec"], **({"would_correct": r["would_correct"]} if settle else {})})
            say(f"  mechanical: {' '.join(c)} -> exit {r['exit']} ({r['sec']} s)" + (
                f": not applied, it would correct {r['would_correct']} figures with no look: left to the agent" if settle and r["would_correct"] else ""))
    return done


# ---- launching ----------------------------------------------------------------------------------------------------------------------

def _stop(p: subprocess.Popen, *, hard: bool) -> None:
    """End a run that overstayed: on POSIX the whole process group it was started in (SIGTERM, then SIGKILL when `hard`);
    on Windows, which has no such groups, its process tree through taskkill, and the process itself as a fallback."""
    if hasattr(os, "killpg"):
        os.killpg(p.pid, signal.SIGKILL if hard else signal.SIGTERM)
        return
    try:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, check=False)
    except OSError:
        pass
    if p.poll() is None:
        p.kill() if hard else p.terminate()


def launch_claude(cmd: list[str], prompt: str, env: dict, folder: Path, timeout: int) -> int:
    """The real launcher: `claude -p`, the prompt on stdin, its stream-json events to transcript.jsonl, stderr to stderr.log."""
    feed = folder / "prompt.md"
    if not feed.is_file() or feed.read_text(encoding="utf-8") != prompt:
        feed = folder / "stdin.txt"
        feed.write_text(prompt, encoding="utf-8")
    with open(folder / "transcript.jsonl", "w", encoding="utf-8") as out, open(folder / "stderr.log", "w", encoding="utf-8") as err, \
            open(feed, encoding="utf-8") as stdin:
        try:
            p = subprocess.Popen(cmd, cwd=env.get("DIGA_ROOT") or str(REPO), env=env, stdin=stdin, stdout=out, stderr=err, text=True,
                                 start_new_session=True)
        except OSError as e:
            err.write(f"could not start {cmd[0]}: {e}\n")
            return 127
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            err.write(f"stopped after {timeout} s (timeout_minutes)\n")
            _stop(p, hard=False)
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                _stop(p, hard=True)
            return 124


_VIEW = re.compile(r"(?:dig-a|diga)\S*\s+view\b")
_CROSSREAD = re.compile(r"(?:dig-a|diga)\S*\s+crossread\b")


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


def failure(result: dict | None) -> str:
    """Why an agent's run ended in error, from its result event: what Claude Code says ended it (the service's error and its own
    words: 'usage_limit_reached: You've hit your 5-hour limit · resets 4:30pm'), not only the event's subtype, which says
    'success' for a run the service cut off (the triage 20261126T112613-triage-1617 read 'the agent failed: success')."""
    r = result or {}
    if not r:
        return "no result (see stderr.log)"
    said = " ".join(str(r.get("result") or "").split())[:200]
    parts = [str(x) for x in (r.get("api_error") or r.get("api_error_type") or r.get("terminal_reason"), said) if x]
    sub = str(r.get("subtype") or "")
    return ": ".join(parts) if parts else (sub or "an error with no word on it (see transcript.jsonl)")


def outcome(run: dict, t: dict) -> tuple[int, str]:
    """(exit code, what happened), from the harness log (did this run's finishing command go through?) and the transcript."""
    from . import harness as H
    k, rid = run["kind"], run["id"]
    outside = (t.get("result") or {}).get("tools_outside")
    if outside:
        return 4, (f"the agent used tools outside its list ({', '.join(outside)}): {run.get('program')} did not hold to the tools "
                   "dig-a gave it, so nothing it did is taken as a run of the harness's rules")
    if k in ("plan", "unit", "refresh", "step", "comments"):
        evs = [e for e in H.events(run["slug"]) if e.get("run") == rid]
        want = "trial_passed" if run.get("trial") else {"plan": "done", "unit": "done", "refresh": "refreshed", "step": "improved",
                                                         "comments": "comments_passed"}[k]
        if any(e["event"] == want for e in evs):
            return 0, f"{want}: accepted by the harness"
        rej = [e for e in evs if e["event"] in ("rejected", "trial_rejected", "comments_rejected")]
        if t["result"] is None or (t["result"] or {}).get("is_error"):
            return 4, "the agent failed: " + failure(t["result"]) + (
                f"; the last refusal: {rej[-1]['why'][:300]}" if rej else "")
        if rej:
            return 3, f"not accepted; the last refusal: {rej[-1]['why'][:500]}"
        s = t.get("structured") or {}
        return 3, f"the agent ended without `{finish_command(run).split(' (')[0]}` going through" + (f" ({s.get('status')}: {s.get('summary', '')[:300]})" if s else "")
    if k == "project":
        if run.get("root"):          # R137: on its copy the agent hands the step in; what follows decides the run (project_ends)
            if (Path(run["dir"]) / HANDED_IN).is_file():
                return 0, "handed in"
        elif any(e.get("run") == rid and e.get("event") == "project_improved" for e in H.project_events()):
            return 0, "project step recorded"
    if t["result"] is None or t["result"].get("is_error"):
        return 4, "the agent failed: " + failure(t["result"])
    s = t.get("structured") or {}
    if k == "project":
        return 3, "the agent ended without `dig-a project improve` going through" + (f" ({s.get('status')}: {s.get('summary', '')[:300]})" if s else "")
    if k == "judge":
        if s.get("verdict") in VERDICTS:
            (Path(run["dir"]) / "verdict.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
            return 0, f"verdict {s['verdict']}: " + s.get("summary", "")[:400]
        return 3, "the judge gave no verdict"
    if k == "triage":
        if isinstance(s.get("actions"), list):
            return 0, f"{len(s['actions'])} actions: " + ", ".join(f"{w} {sum(1 for a in s['actions'] if a.get('who') == w)}" for w in ("book", "dig-a", "person", "coordinator"))
        return 3, "the triage gave no actions"
    if k == "review":
        if isinstance(s.get("findings"), list):
            return 0, f"{len(s['findings'])} findings: " + ", ".join(f"{w} {sum(1 for a in s['findings'] if a.get('verdict') == w)}" for w in ("settled", "unit", "person"))
        return 3, "the review gave no findings"
    if k == "tool" and s.get("status") == "done":
        return 0, "the agent says done: " + s.get("summary", "")[:300]
    return 3, f"the agent ended: {s.get('status', '?')}: {s.get('summary', '')[:300]}"


@dataclass(frozen=True)
class Program:
    name: str
    priced: bool
    command: Callable[[dict, dict], list]
    prepare: Callable[[dict, dict, Path], None]
    env: Callable[[dict, dict], dict]
    launch: Callable[[list, str, dict, Path, int], int]
    quota: Callable[[dict], dict | None]
    reads_agents_md: Callable[[dict], bool]
    words: dict


CLAUDE_WORDS = {"shell": "Bash", "read": "Read", "via": "", "start": "", "denied": (
    "- A shell command the permission check cannot read is refused (\"Permission to use Bash has been denied\"): typically a loop "
    "with subshells, `$(…)` inside a condition, a here-string. That is not the end of your work: run the commands one by one, or "
    "write them to a script in your run folder and run that. Stop only when a plain command is refused too.")}

def _direct_command(run: dict, cfg: dict) -> list[str]:
    spec = {
        "model": run["model"],
        "effort": run.get("effort"),
        "tools": list((cfg.get("run") or {}).get("tools") or ["Bash", "Read"]),
        "schema": schema_for(run),
        "writable": writable(run),
        "system_file": str(Path(run["dir"]) / "system.md"),
        "deny": list((cfg.get("run") or {}).get("deny") or []),
        "direct": dict(cfg.get("direct") or {}),
    }
    return ["direct", json.dumps(spec, separators=(",", ":"))]


def _launch_direct(cmd: list[str], prompt: str, env: dict, folder: Path, timeout_s: int) -> int:
    spec = json.loads(cmd[1])
    sys_file = Path(spec["system_file"])
    sys_txt = sys_file.read_text(encoding="utf-8") if sys_file.is_file() else ""
    return direct.run_loop(sys_txt, prompt, spec["schema"], spec["model"], spec.get("effort"),
                           spec["tools"], {"run": {"deny": spec.get("deny") or []}, "direct": spec.get("direct") or {}},
                           spec["writable"], env, folder, timeout_s)


PROGRAMS = {
    "claude": Program("claude", True, lambda run, cfg: claude_command(run, cfg), lambda run, cfg, folder: None,
                      lambda run, env: claude_env(run, env), lambda *a: launch_claude(*a), lambda cfg: None,
                      lambda run: False, CLAUDE_WORDS),
    "direct": Program("direct", False, _direct_command, lambda run, cfg, folder: None,
                      direct.env, _launch_direct, lambda cfg: None,
                      lambda run: False, direct.WORDS),
    "agy": Program("agy", False, lambda run, cfg: agy.command(run, cfg, schema_for(run), writable(run)),
                   lambda run, cfg, folder: agy.prepare(run, cfg, folder, (folder / "system.md").read_text(encoding="utf-8")),
                   agy.env, lambda *a: agy.launch(*a), agy.quota,
                   lambda run: agy.reads_agents_md(run, Path(run.get("root") or REPO)), {**agy.WORDS, "via": " (agy)"}),
}


def program_of(run: dict) -> Program:
    return PROGRAMS[run.get("program") or "claude"]


def quota_used(before: dict | None, after: dict | None) -> dict:
    if not before or not after:
        return {}
    return {k: round(before[k] - after[k], 6) for k in before if k in after and before[k] >= after[k]}


TEACH_BEFORE = ("unit", "refresh", "triage", "comments", "review")      # runs that work on a book's tables: its reader is taught first when due


def _subworker_command(run: dict, cfg: dict, system_file: Path, session_id: str, tools: list[str] | None = None,
                       disable_hooks: bool = False, model: str | None = None, effort: str | None = None) -> list[str]:
    r = cfg["run"]
    use_tools = tools if tools is not None else list(r.get("tools") or [])
    allowed = [t for t in use_tools if t != "Edit"] + ([f"Edit(/{p.rstrip('/')}/**)" for p in writable(run)] if "Edit" in use_tools else [])
    exe = os.environ.get("DIGA_CLAUDE") or r.get("claude", "claude")
    exe = shutil.which(exe) or exe
    use_model = model or run["model"]
    use_effort = effort if effort is not None else run.get("effort")
    cmd = [exe, "-p",
           "--output-format", "stream-json", "--verbose",
           "--model", use_model,
           "--tools", ",".join(use_tools),
           "--allowedTools", " ".join(allowed),
           "--disallowedTools", " ".join(r.get("deny") or []),
           "--permission-mode", "dontAsk", "--permission-prompts", "none",
           "--setting-sources", "", "--settings", json.dumps({"disableAllHooks": True} if disable_hooks else hook_settings(run)),
           "--disable-slash-commands", "--strict-mcp-config",
           "--session-id", session_id, "--name", f"dig-a {run['id']}",
           "--json-schema", json.dumps(schema_for(run), separators=(",", ":")),
           "--system-prompt-file", str(system_file)]
    if use_effort:
        cmd += ["--effort", use_effort]
    if run.get("budget_usd"):
        cmd += ["--max-budget-usd", str(run["budget_usd"])]
    if (run.get("gateway") or {}).get("autocompact"):
        cmd += ["--autocompact", str(run["gateway"]["autocompact"])]
    for p in writable(run):
        if p != str(run.get("root") or REPO):
            cmd += ["--add-dir", p]
    return _only_known_options(exe, cmd)


def _wait_cache_warm(transcript_path: Path, timeout_s: float = 8.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if transcript_path.is_file():
            try:
                if '"type":"assistant"' in transcript_path.read_text(encoding="utf-8", errors="replace"):
                    return
            except OSError:
                pass
        time.sleep(0.2)


def _merge_subruns(folder: Path, subruns: list[dict]) -> dict:
    tot = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
    by_model: dict[str, dict] = {}
    looks = {"pictures": 0, "views": 0, "crossreads": 0}
    cost_usd = 0.0
    turns = 0
    dur_ms = 0
    all_lines: list[str] = []
    any_err = False
    for sr in subruns:
        tp = Path(sr["transcript"])
        if tp.is_file():
            for line in tp.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.startswith("{"):
                    continue
                if '"type":"result"' in line or '"type": "result"' in line:
                    try:
                        if json.loads(line).get("type") == "result":
                            continue
                    except Exception:          # noqa: BLE001
                        pass
                all_lines.append(line)
        t = sr["parsed"]
        if sr.get("exit", 0) != 0 or t.get("is_error"):
            any_err = True
        u = t.get("usage") or {}
        for k in tot:
            tot[k] += int(u.get(k) or 0)
        ms = list(u.get("models") or [])
        mkey = ms[0] if ms else str(sr.get("model") or "unknown")
        slot = by_model.setdefault(mkey, {"inputTokens": 0, "cacheCreationInputTokens": 0, "cacheReadInputTokens": 0,
                                          "outputTokens": 0, "costUSD": 0.0})
        slot["inputTokens"] += int(u.get("input") or 0)
        slot["cacheCreationInputTokens"] += int(u.get("cache_write") or 0)
        slot["cacheReadInputTokens"] += int(u.get("cache_read") or 0)
        slot["outputTokens"] += int(u.get("output") or 0)
        if t.get("cost_usd") is not None:
            c = float(t["cost_usd"])
            cost_usd += c
            slot["costUSD"] = round(slot["costUSD"] + c, 6)
        lk = t.get("looks") or {}
        for k in looks:
            looks[k] += int(lk.get(k) or 0)
        if t.get("turns") is not None:
            turns += int(t["turns"])
        if t.get("duration_ms") is not None:
            dur_ms = max(dur_ms, int(t["duration_ms"]))
    merged_result = {
        "type": "result",
        "subtype": "error" if any_err else "success",
        "is_error": any_err,
        "num_turns": turns,
        "duration_ms": dur_ms,
        "total_cost_usd": round(cost_usd, 6),
        "usage": {
            "input_tokens": tot["input"],
            "cache_creation_input_tokens": tot["cache_write"],
            "cache_read_input_tokens": tot["cache_read"],
            "output_tokens": tot["output"],
        },
        "modelUsage": by_model,
        "structured_output": subruns[-1]["parsed"].get("structured") if subruns else None,
    }
    all_lines.append(json.dumps(merged_result, ensure_ascii=False))
    (folder / "transcript.jsonl").write_text("\n".join(all_lines) + "\n", encoding="utf-8")
    return {"usage": {**tot, "models": sorted(by_model)}, "cost_usd": round(cost_usd, 6), "turns": turns,
            "looks": looks, "duration_ms": dur_ms}


def _worker_model_spec(run: dict, cfg: dict) -> tuple[str, str | None]:
    if program_of(run).name != "claude":
        return run["model"], run.get("effort")
    ucfg = cfg.get("unit_prep") or {}
    env_spec = os.environ.get("DIGA_WORKER_MODEL", "").strip()
    if env_spec:
        m, _, eff = env_spec.partition("@")
        return m.strip() or run["model"], (eff.strip() or run.get("effort"))
    w_model = str(ucfg.get("worker_model") or "").strip() or run["model"]
    w_eff = ucfg.get("worker_effort")
    if w_eff is None:
        w_eff = run.get("effort")
    return w_model, (str(w_eff).strip() or None) if w_eff else None


def _worker_rules(run: dict) -> str:
    """Compact fixed rules for parallel per-page unit workers."""
    slug, unit = run["slug"], run["unit"]
    words = program_of(run).words
    return "\n".join([
        f"You are a focused CLI page worker for unit {unit} of `{slug}` (run {run['id']}, {run['model']}{words['via']}). "
        f"Work in {run.get('root') or REPO} using `.venv/bin/dig-a` (`dig-a`) with ONLY Bash and Read.",
        "Rules:",
        f"- DIGA_RUN and DIGA_BY (\"{run['by']}\") are set for you: never unset DIGA_RUN, never set DIGA_MAINTAINER or --as-maintainer, never pass another --by.",
        f"- Put scratch files in {run['dir']}. Never edit dig-a code/docs/tests, events.jsonl, readings, or exports by hand; never commit/push/reset git.",
        "- Faithful: record what is printed as structured (titles, heads, units, notes, marks; misprints stay with a note; ditto marks as printed; drawings/seals stay a picture box, never a look-alike character; leave nothing printed out without a reason).",
        "- Readers first, your eyes in doubt: use `dig-a crossread` before opening new crops; open one contact sheet (`dig-a view CELL ... --out PATH`) per question (and Read PATH in the same message, Bash first). Never type a table's figures by eye.",
        "- True fields, never fitted: `--seen` is only what you visually saw on print; propose or flag (`--propose` / `--why other`) if no listed code fits; record misfits (`misfit` / `flag --why other`) instead of working around checks; a footnote explaining a sum is `--why false-alarm --evidence footnote --cites fn:N`, not a misprint.",
        "- Record arithmetic with `--relation`, same printed figure elsewhere with `--same pN/PART/ROW/COL` (only one figure printed twice, never twin columns), crop looks with `--crop \"DPI:[k]=d ...\"`, unsettled digits with `--use 1??`, and an illegible digit with `--settled-by untold:` after a high-dpi crop (`--decision`/`--note`/`--reason` <= 140 chars). A sum that does not close keeps a doubt on its block until the wrong cell is found.",
        "- Emit NO narration between tool calls. Batch ALL mutations via `.venv/bin/dig-a do -q <<'EOF'` (one command per line, no leading `dig-a`; header refs are comma-separated `header/c1,c2`; generate repetitive command lines via a shell/python loop piped into `dig-a do -q` rather than spawning per-cell `dig-a` subprocesses). Never run background jobs with `sleep`; run commands synchronously. Skip `--help`; check the usage sheet below.",
        "- End with StructuredOutput (including any unverified items and a `harness:` note) as soon as `--dry-run --pages P` prints `would accept it now`.",
    ])


def _worker_brief(slug: str, unit: dict, h: dict) -> str:
    """Compact unit brief for parallel per-page workers: keeps the book's own brief and open context, omits boilerplate already in prep packets."""
    from . import harness as H
    src = lib.source_dir(slug)
    b = src / h["method"].get("brief", "")
    pages = unit["pages"]
    lines = [
        f"Unit {unit['id']} of `{slug}`: {unit.get('title', '')}; pdf pages {pages[0]}-{pages[-1]}; "
        + (f"element `{unit['element']}`." if unit.get("element") else "element names per brief."),
    ]
    if h["method"].get("summary"):
        lines.append(f"Method summary: {h['method']['summary']}")
    if b.is_file():
        lines += ["", f"The book's brief ({b.name}):", b.read_text(encoding="utf-8").strip()]
    try:
        cs = H.unit_comments(slug, unit)
        if cs:
            lines.append(f"\n{len(cs)} open reviewer comments on this unit's pages:")
            lines += [f"  {c['id']} p{c.get('page')} {c.get('ref') or ''}: {str(c.get('text') or '')[:140]}" for c in cs[:20]]
    except Exception:          # noqa: BLE001
        pass
    try:
        from . import waits as W
        pset = set(pages)
        ws = [w for w in W.waiting(slug) if w["page"] in pset and w["unread"]]
        if ws:
            lines.append(f"\n{len(ws)} open doubts elsewhere wait on these pages:")
            lines += [f"  {w['place'].split('/', 1)[1]}" + (f" ({w['what']})" if w.get("what") else "")
                      + f": {w['ref']}/{w['row'] or ''}/{w['col'] or ''} {w['issue']}" for w in ws[:20]]
    except Exception:          # noqa: BLE001
        pass
    return "\n".join(lines)


def _worker_system_text(run: dict, cfg: dict, slug: str, unit: dict, h: dict) -> str:
    from . import cli, needs
    sheet = needs.sheet(cli.parser(), "worker") if sheet_for(run, cfg) else ""
    brief_txt = _worker_brief(slug, unit, h)
    parts = [_worker_rules(run)]
    if sheet:
        parts.append(sheet)
    parts.append("## Unit brief (shared across pages)\n\n" + brief_txt)
    return "\n\n".join(parts)


def _page_worker_effort(slug: str, page: int, prep_page: dict | None, base_effort: str | None, cfg: dict) -> str | None:
    """Select adaptive worker effort for one page: clean_effort (default 'low') on ultra-clean reliable diga-suite pages."""
    ucfg = (cfg or {}).get("unit_prep") or {}
    env_ce = os.environ.get("DIGA_CLEAN_EFFORT")
    raw = env_ce if env_ce is not None else ucfg.get("clean_effort", "low")
    if raw is False or str(raw or "").strip().lower() in ("", "0", "false", "off", "no", "none"):
        return base_effort
    target_eff = str(raw).strip()
    if not prep_page:
        return base_effort
    if int(prep_page.get("failing_sums") or 0) != 0:
        return base_effort
    rem = prep_page.get("problems") if "problems" in prep_page else prep_page.get("remaining_problems")
    if rem is None or int(rem) > 3:
        return base_effort
    if "diga_suite" in prep_page and "boxes_reliable" in prep_page:
        is_suite = bool(prep_page["diga_suite"])
        is_reliable = bool(prep_page["boxes_reliable"])
    else:
        from . import element, pin
        tbls = [
            e for e in element.all_elements(slug, pages={page})
            if not e.state().get("retired")
            and e.state().get("base")
            and e.state().get("kind") == "table"
            and e.ref.element not in ("head", "footnotes", "contents")
        ]
        if not tbls:
            return base_effort
        is_suite = True
        is_reliable = True
        for el in tbls:
            ev = pin.reading_evidence(el, el.state())
            if not str(ev.get("reader") or "").startswith("diga-suite"):
                is_suite = False
            if not ev.get("boxes_reliable"):
                is_reliable = False
    if not (is_suite and is_reliable):
        return base_effort
    return target_eff


def _execute_parallel_unit(run: dict, prompt: str, cfg: dict, folder: Path, prep: dict) -> int:
    import concurrent.futures as _cf
    from . import harness as H
    slug, uid = run["slug"], run["unit"]
    h = H.load(slug)
    unit = trial_unit(run) if run.get("trial") else next(u for u in h["unit"] if u["id"] == uid)
    pages = sorted(set(unit.get("pages") or []))
    ucfg = cfg.get("unit_prep") or {}
    worker_tools = list(ucfg.get("worker_tools") or ["Bash", "Read"])
    max_w = max(1, min(int(ucfg.get("max_workers") or 4), len(pages)))
    w_model, w_effort = _worker_model_spec(run, cfg)
    prep_by_page = {
        int(x["page"]): x
        for x in (prep or {}).get("pages") or []
        if isinstance(x, dict) and x.get("page") is not None
    }

    shared_sys = folder / "system_shared.md"
    shared_sys_text = _worker_system_text(run, cfg, slug, unit, h)
    shared_sys.write_text(shared_sys_text, encoding="utf-8")
    use_direct = program_of(run).name == "direct"

    def _run_subagent(prompt_txt: str, wenv: dict, pdir: Path, model_: str, effort_: str | None,
                      disable_hooks_: bool = True) -> int:
        if use_direct:
            return direct.run_loop(shared_sys_text, prompt_txt, schema_for(run), model_, effort_, worker_tools,
                                   cfg, writable(run), wenv, pdir, run["timeout_s"])
        cmd_ = _subworker_command(run, cfg, shared_sys, str(uuid.uuid4()), tools=worker_tools,
                                  disable_hooks=disable_hooks_, model=model_, effort=effort_)
        return launch_claude(cmd_, prompt_txt, wenv, pdir, run["timeout_s"])

    def _run_page_worker(p: int) -> dict:
        pdir = folder / f"p{p}"
        pdir.mkdir(parents=True, exist_ok=True)
        pkt_path = folder / "prep" / f"p{p}.md"
        pkt = pkt_path.read_text(encoding="utf-8") if pkt_path.is_file() else ""
        wprompt = "\n".join([
            f"Page worker for ONLY pdf {p} of unit {uid} in `{slug}`. Do NOT touch any other page; do NOT run final `harness done` without `--dry-run`.",
            f"Goal: fulfill every verification requirement in the book's brief (including checking raised footnote keys/asterisks on any `p{p}_keys*.png` sheet!) AND achieve 0 problems from `.venv/bin/dig-a harness done {slug} {uid} --dry-run --pages {p}`.",
            "Workflow (stay concise, emit no narration, batch ALL mutations via `dig-a do -q`):",
            "1. Read ALL pre-rendered PNGs listed below (`cells` or `head`, `crops`, and `keys`) in ONE parallel turn (do NOT run `dig-a view`, `--help`, or a bare `--dry-run` first; the packet already ran dry-run).",
            f"2. Run ONE Bash call that batches ALL fixes, confirms, decisions, key corrections/flags, roles, structure `--apply`, coverage `looked`, plus `check REF`, `first-look REF` (if any figures changed), and `pin REF --reviewed` (only for elements whose checks ask for it and whose boxes you did NOT edit; if you edit boxes on an element that needs review, append `view EL --cells --out ...`) via `dig-a do -q`, chained with `; .venv/bin/dig-a harness done {slug} {uid} --dry-run --pages {p}`.",
            "3. NEVER call StructuredOutput while `--dry-run --pages` still reports any problem (only return status='stuck' for a genuine scan/tool blocker). Fix all remaining items in ONE follow-up `dig-a do -q` + `; --dry-run` call until it prints `would accept it now`, then return StructuredOutput immediately.",
            "",
            pkt,
        ])
        (pdir / "prompt.md").write_text(wprompt, encoding="utf-8")
        w_by = agent_name(run["kind"], w_model, slug, uid, run["id"], run.get("program") or "claude")
        wenv = {**child_env(run), "DIGA_PAGE_SCOPE": str(p), "DIGA_BY": w_by}
        p_effort = _page_worker_effort(slug, p, prep_by_page.get(p), w_effort, cfg)
        t_start = time.time()
        rc_w = _run_subagent(wprompt, wenv, pdir, w_model, p_effort, disable_hooks_=True)
        parsed = read_transcript(pdir / "transcript.jsonl")
        return {"page": p, "model": w_model, "effort": p_effort, "exit": rc_w, "sec": round(time.time() - t_start, 1), "dir": str(pdir),
                "transcript": str(pdir / "transcript.jsonl"), "parsed": parsed}

    subruns: list[dict] = []
    with _cf.ThreadPoolExecutor(max_workers=max_w) as ex:
        f0 = ex.submit(_run_page_worker, pages[0])
        if len(pages) > 1 and not use_direct:
            _wait_cache_warm(folder / f"p{pages[0]}" / "transcript.jsonl", timeout_s=20.0)
        rest = [ex.submit(_run_page_worker, p) for p in pages[1:]]
        for f in [f0, *rest]:
            subruns.append(f.result())

    # Retry only pages that still have problems on their own page in parallel (cross-page target issues belong to their own page or finisher).
    page_ref_rx = re.compile(r"\b" + re.escape(slug) + r"/p(\d+)/|\bpdf\s+(\d+)\b")

    def _belongs_to_page(prob: str, page_num: int) -> bool:
        hits = {int(m.group(1) or m.group(2)) for m in page_ref_rx.finditer(prob)}
        return not hits or page_num in hits

    def _untold_keys_on_page(page_num: int) -> list[str]:
        from . import looked as _LK
        where = f"{slug}/p{page_num}"
        by_s = {run.get("by") or "", agent_name(run["kind"], w_model, slug, uid, run["id"], run.get("program") or "claude")}
        return sorted(k for (w, k), rec in _LK.answers(slug).items()
                      if w == where and rec.get("untold") and rec.get("by") in by_s)

    retry_pages: list[tuple[int, list[str]]] = []
    for p in pages:
        left_p = [pr for pr in H.verify(slug, {**unit, "pages": [p]}, h, fresh=True) if _belongs_to_page(pr, p)]
        if w_model != run["model"]:
            untold_ks = _untold_keys_on_page(p)
            if len(untold_ks) >= 6:
                sample = ", ".join(untold_ks[:8])
                left_p.append(f"quality escalation: {len(untold_ks)} printed lines on pdf {p} were marked untold ({sample} ...); "
                              f"do NOT accept them as untold just because dry-run passes: withdraw those untold entries "
                              f"(`dig-a looked {slug}/p{p} --withdraw --item KEY`) and extract or properly hold the printed definition/note lines.")
        if left_p:
            retry_pages.append((p, left_p))

    def _retry_page_worker(p: int, left_p: list[str]) -> dict:
        pdir = folder / f"p{p}_retry"
        pdir.mkdir(parents=True, exist_ok=True)
        rprompt = "\n".join([
            f"Follow-up worker for ONLY pdf {p} of unit {uid} in `{slug}`. Do NOT touch any other page; do NOT run final `harness done` without `--dry-run`.",
            f"Only these {len(left_p)} page-level items remain on pdf {p}:",
            *(f"- {x}" for x in left_p),
            "",
            f"Fix every item above (batch commands via `.venv/bin/dig-a do -q <<'EOF'`), check `.venv/bin/dig-a harness done {slug} {uid} --dry-run --pages {p}` until it says `would accept it now`, then return StructuredOutput.",
        ])
        (pdir / "prompt.md").write_text(rprompt, encoding="utf-8")
        renv = {**child_env(run), "DIGA_PAGE_SCOPE": str(p)}
        retry_effort = w_effort or run.get("effort") or "medium"
        t_start = time.time()
        rc_r = _run_subagent(rprompt, renv, pdir, run["model"], retry_effort, disable_hooks_=True)
        parsed = read_transcript(pdir / "transcript.jsonl")
        return {"page": f"{p}_retry", "model": run["model"], "effort": retry_effort, "exit": rc_r, "sec": round(time.time() - t_start, 1),
                "dir": str(pdir), "transcript": str(pdir / "transcript.jsonl"), "parsed": parsed}

    if retry_pages:
        with _cf.ThreadPoolExecutor(max_workers=min(max_w, len(retry_pages))) as ex:
            for f in [ex.submit(_retry_page_worker, p, lp) for p, lp in retry_pages]:
                subruns.append(f.result())

    # Assemble combined report from page workers
    rep_lines = [f"# Unit {uid} ({slug}, pdf {pages[0]}-{pages[-1]})", ""]
    harness_notes = []
    not_verified = []
    for sr in sorted(subruns, key=lambda x: str(x["page"])):
        st_out = sr["parsed"].get("structured") or {}
        rep_lines.append(f"## pdf {sr['page']} ({sr['sec']}s, {sr['parsed'].get('turns') or 0} turns)")
        rep_lines.append(str(st_out.get("summary") or "completed"))
        if st_out.get("not_verified"):
            not_verified.append(f"p{sr['page']}: {st_out['not_verified']}")
        if st_out.get("harness") and str(st_out["harness"]).strip().lower() not in ("nothing", "none", "harness: nothing"):
            harness_notes.append(f"p{sr['page']}: {st_out['harness']}")
        rep_lines.append("")
    if not_verified:
        rep_lines += ["## Not verified", *("- " + x for x in not_verified), ""]
    rep_lines.append("harness: " + ("; ".join(harness_notes) if harness_notes else "nothing"))
    rep_path = folder / "report.md"
    rep_path.write_text("\n".join(rep_lines) + "\n", encoding="utf-8")

    # Whole-unit verify; hand in directly if clean, else run one small finisher
    left = H.verify(slug, unit, h, fresh=True, report=rep_path.read_text(encoding="utf-8"))
    code = 0
    if not left:
        done_res = dig_a(run, ["harness", "done", slug, uid, "--report", str(rep_path)])
        code = int(done_res.get("exit", 1))
    else:
        fdir = folder / "finisher"
        fdir.mkdir(parents=True, exist_ok=True)
        fprompt = "\n".join([
            f"You are finishing unit {uid} of `{slug}` after parallel per-page workers completed the individual pages.",
            f"The draft report is at `{rep_path}`. Only these {len(left)} whole-unit hand-in items remain:",
            *(f"- {x}" for x in left),
            "",
            f"Fix only what is listed above (batch commands via `.venv/bin/dig-a do`), update `{rep_path}` if needed, and finish with: {finish_command(run)}",
        ])
        (fdir / "prompt.md").write_text(fprompt, encoding="utf-8")
        t_f = time.time()
        code = _run_subagent(fprompt, child_env(run), fdir, run["model"], run.get("effort"), disable_hooks_=False)
        subruns.append({"page": "finisher", "model": run["model"], "effort": run.get("effort"), "exit": code, "sec": round(time.time() - t_f, 1), "dir": str(fdir),
                        "transcript": str(fdir / "transcript.jsonl"), "parsed": read_transcript(fdir / "transcript.jsonl")})

    merged = _merge_subruns(folder, subruns)
    run["subruns"] = [{"page": s["page"], "model": s.get("model"), "effort": s.get("effort"), "exit": s["exit"], "sec": s["sec"],
                       "cost_usd": s["parsed"].get("cost_usd"), "turns": s["parsed"].get("turns")} for s in subruns]
    run["parallel_merged"] = merged
    return code


def execute(run: dict, prompt: str, launcher=None, cfg: dict | None = None, claim=None, then=None) -> int:
    """Write the run folder, launch (the injected launcher, else claude), record the outcome. `claim()` runs under the lock.
    `then(exit, why) -> (exit, why)`: what follows the agent before the run is over and decides it (a project step: its change
    judged and brought in, R137). The run stays 'running' meanwhile, with its agent's own end on record; its token is over."""
    folder = Path(run["dir"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prompt.md").write_text(prompt, encoding="utf-8")
    cfg = cfg or config()
    prog = program_of(run)
    (folder / "system.md").write_text(system_text(run, cfg, agents_md=not prog.reads_agents_md(run)), encoding="utf-8")
    prog.prepare(run, cfg, folder)
    cmd = command(run, cfg)
    run.update(cmd=cmd, status="running", pid=os.getpid(), writable=writable(run))
    save_run(run)
    t0 = time.time()
    try:
        if claim:
            claim()
        if run.get("slug") and run["kind"] in TEACH_BEFORE and launcher is None:
            # R135: the book's own digits are taught by dig-a itself, once a book and again when its tables have grown (glyphs.due):
            # nobody has to remember. One process a book at a time; a run that finds nothing due pays the start of one command. The
            # book is not read whole here (minutes on a large one): each table is read when its evidence is first asked
            run["glyphs"] = {k: v for k, v in dig_a(run, ["glyphs", run["slug"], "--teach", "--if-due", "--no-read"]).items() if k != "out"}
            save_run(run)
        if run["kind"] == "refresh" and launcher is None:       # what needs no judgement first, by dig-a itself, under this run's token
            run["mechanical"] = run_mechanical(run)
            save_run(run)
        prep = None
        step_prep = None
        if run["kind"] == "unit" and launcher is None:
            from . import unitprep as UP
            pcfg = UP.config(cfg)
            if pcfg["enabled"]:
                prep = UP.run_unit_prep(run, cfg)
                run["unit_prep"] = prep
                save_run(run)
        elif run["kind"] in ("refresh", "step", "plan") and launcher is None:
            from . import stepprep as SP
            if SP.enabled(cfg):
                if run["kind"] == "refresh":
                    step_prep = SP.prep_refresh(run, run["slug"], run["unit"], note_text=run.get("note"), cfg=cfg)
                elif run["kind"] == "step":
                    step_prep = SP.prep_step(run, run["slug"], cfg=cfg)
                elif run["kind"] == "plan":
                    step_prep = SP.prep_plan(run, run["slug"], cfg=cfg)
                if step_prep and step_prep.get("enabled"):
                    run["step_prep"] = {k: v for k, v in step_prep.items() if k != "text"}
                    if (run["kind"] == "refresh" and not step_prep.get("auto_done") and prog.name == "claude"
                            and not (run.get("note") or "").strip() and 0 < int(step_prep.get("items") or 0) <= 4):
                        light_m = (cfg.get("model") or {}).get("refresh_light")
                        if light_m and run["model"] == (cfg.get("model") or {}).get("refresh"):
                            set_run_model(run, light_m)
                            (folder / "system.md").write_text(system_text(run, cfg, agents_md=not prog.reads_agents_md(run)), encoding="utf-8")
                            cmd = command(run, cfg)
                            run["cmd"] = cmd
                    save_run(run)
        before = prog.quota(cfg) if launcher is None else None
        use_parallel = False
        if prep and prep.get("enabled") and launcher is None and prog.name in ("claude", "direct"):
            from . import unitprep as UP
            if UP.config(cfg)["parallel_pages"] and len(prep.get("pages") or []) >= 1:
                use_parallel = True
        if step_prep and step_prep.get("auto_done"):
            (folder / "transcript.jsonl").write_text(json.dumps({
                "type": "result", "subtype": "success", "is_error": False, "num_turns": 0,
                "duration_ms": int((time.time() - t0) * 1000), "total_cost_usd": 0.0,
                "usage": {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0},
                "structured_output": {"status": "done", "summary": "mechanical refresh completed with zero agent tokens",
                                      "harness": "nothing", "not_verified": ""},
            }, ensure_ascii=False) + "\n", encoding="utf-8")
            code = 0
        elif use_parallel:
            code = _execute_parallel_unit(run, prompt, cfg, folder, prep)
        else:
            run_prompt = prompt
            if prep and prep.get("pages"):
                pkts = [Path(x["packet"]).read_text(encoding="utf-8") for x in prep["pages"] if x.get("packet") and Path(x["packet"]).is_file()]
                if pkts:
                    run_prompt = prompt + "\n\n" + "\n\n".join(pkts)
                    (folder / "prompt.md").write_text(run_prompt, encoding="utf-8")
            elif step_prep and step_prep.get("text"):
                run_prompt = prompt + "\n\n" + step_prep["text"]
                (folder / "prompt.md").write_text(run_prompt, encoding="utf-8")
            code = (launcher or prog.launch)(cmd, run_prompt, child_env(run), folder, run["timeout_s"])
        after = prog.quota(cfg) if before else None
    except BaseException as e:      # noqa: BLE001  (record any end of the run, then let it go on)
        run.update(status="ended", exit=4, why=f"{type(e).__name__}: {e}", ended=lib.now(), seconds=round(time.time() - t0))
        save_run(run)
        raise
    t = read_transcript(folder / "transcript.jsonl")
    rc, why = outcome(run, t)
    of_agent = dict(program_exit=code, session_id=t["session_id"] or run["session_id"], usage=t["usage"], cost_usd=t["cost_usd"],
                    turns=t["turns"], result=t.get("structured"), looks=t.get("looks"))
    if before:
        of_agent["quota"] = {"before": before, "after": after, "used": quota_used(before, after)}
    if run.get("hooks") or (folder / "hooks.jsonl").is_file():
        from . import unithooks
        of_agent["hooks_did"] = unithooks.summary(folder)
    if then:
        run.update(of_agent, agent_ended=lib.now(), agent_exit=rc, agent_why=why, agent_seconds=round(time.time() - t0))
        save_run(run)
        try:
            rc, why = then(rc, why)
        except BaseException as e:      # noqa: BLE001  (as above: the run's end is on record whatever ends it)
            run.update(status="ended", exit=4, why=f"after the agent ended ({why}): {type(e).__name__}: {e}", ended=lib.now(),
                       seconds=round(time.time() - t0))
            save_run(run)
            raise
    run.update(of_agent, status="ended", exit=rc, why=why, ended=lib.now(), seconds=round(time.time() - t0))
    save_run(run)
    owing = handin_after(run)
    if owing is not None:
        run["handin_after"] = owing
        save_run(run)
    if rc and run["kind"] in ("plan", "unit"):      # the unit goes back to todo; what was done stays on its pages for the next run
        from . import harness as H
        _, st, _ = H.state(run["slug"])
        if st.get(run["unit"], {}).get("state") == "claimed":
            lib.append_jsonl(H.log_path(run["slug"]), lambda ex: {"event": "released", "unit": run["unit"], "at": lib.now(), "by": run["by"],
                                                                  "run": run["id"], "why": why[:500]})
    return rc


AFTER_ACCEPTED = ("review", "triage", "comments")


def handin_after(run: dict, say=print) -> dict | None:
    if run.get("kind") not in AFTER_ACCEPTED or not run.get("slug"):
        return None
    from . import harness as H
    try:
        pages = H.touched_by(run["slug"], run["by"], run.get("started"))
        r = H.after_change(run["slug"], pages, f"run {run['id']} ({run['kind']})", say=say, but=run["id"]) if pages else None
    except Exception as e:          # noqa: BLE001
        say(f"dig-a: the hand-in check of the units run {run['id']} changed could not run ({type(e).__name__}: {e}): dig-a harness "
            f"recheck {run['slug']}")
        return {"error": f"{type(e).__name__}: {e}"}
    if r is None:
        return {"pages": pages, "units": 0, "failed": []}
    return {"pages": pages, "units": r["units"], "failed": r["failed"], "held": sorted(r.get("held") or [])}


# ---- choosing what to run -------------------------------------------------------------------------------------------------------------

def choose(slug: str, unit: str | None, step: bool = False, refresh: bool = False) -> tuple[str, str | None]:
    """(kind, unit) for `harness run SLUG [UNIT]`, or a DigaError saying why nothing may start."""
    from . import harness as H
    h, st, _ = H.state(slug)
    if refresh:
        if not unit or unit not in st or st[unit]["state"] != "done" or st[unit]["unit"].get("kind") == "plan":
            raise lib.DigaError(f"--refresh needs an accepted unit of {slug} (dig-a harness refresh-list {slug})")
        return "refresh", unit
    pg = H.project_gate()          # R137: only until a project step is under way; its words say what was started and how it ended
    if pg:
        raise lib.DigaError(pg)
    plan = st.get("plan")
    plan_open = plan and plan["state"] != "done" and h.get("plan", {}).get("status") != "ready"
    if step:
        if plan_open:
            raise lib.DigaError(f"{slug}'s plan is not done: dig-a harness run {slug}")
        return "step", None
    if unit:
        if unit not in st:
            raise lib.DigaError(f"{unit} is not a unit of {slug} (dig-a harness status {slug} --all)")
        if st[unit]["state"] == "done":
            raise lib.DigaError(f"{unit} is accepted; to bring it up to date: dig-a harness run {slug} {unit} --refresh")
        if unit != "plan" and plan_open:
            raise lib.DigaError(f"{slug}'s plan is not done: the plan run comes first (dig-a harness run {slug})")
        g = H.gate(slug) if unit != "plan" else None
        if g and H.units_beside_step(h) and H.step_under_way(slug):
            raise lib.DigaError(g)
        if g:
            raise lib.DigaError(g.split(" Before")[0] + f": the book's improvement step comes first (dig-a harness run {slug} --step; "
                                 f"once it is under way, units go on beside it: `dig-a harness run {slug} --wave` starts both)")
        return ("plan" if unit == "plan" else "unit"), unit
    if plan_open:
        return "plan", "plan"
    g = H.gate(slug)
    if g and H.units_beside_step(h) and H.step_under_way(slug):
        raise lib.DigaError(g)
    if g:
        return "step", None
    todo = [u for u in st.values() if u["state"] == "todo" and u["unit"].get("kind") != "plan"]
    if not todo:
        raise lib.DigaError(f"no unit of {slug} left to hand out")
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
        raise lib.DigaError(f"{path} is not a file")
    return p.read_text(encoding="utf-8")


def prepare(slug: str, kind: str, unit: str | None, note_text: str | None, take_over: bool = False, cfg: dict | None = None,
            queued: list[str] | None = None, job: str | None = None) -> tuple[dict, str]:
    from . import harness as H
    h, st, _ = H.state(slug)
    if kind in ("plan", "unit") and st[unit]["state"] == "claimed" and not take_over:
        held = locked(slug, unit)
        raise Busy(f"{unit} is claimed by '{st[unit].get('by')}' since {str(st[unit].get('at', ''))[:16]}"
                   + (f" and run {held} is on it" if held else "; no run holds it: `--take-over` starts a run on it anyway"))
    run = new_run(kind, slug, unit, note=note_text and note_text[:2000], cfg=cfg, job=job)
    if queued:                  # R127: the items queued for the book's step by comments that reach the whole book
        run["queued"] = list(queued)
    return run, prompt_for(run, h, note_text)


def run_one(slug: str, unit: str | None = None, *, step=False, refresh=False, note=None, dry_run=False, launcher=None, take_over=False,
            say=print, cfg: dict | None = None, job: str | None = None) -> int:
    """`job`: the settings key of the run when it does another job than its kind's usual one (R132: `task`, a refresh that does a
    task the settle loop or a review gives a unit)."""
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        if dry_run:
            run = new_run("plan", slug, "plan", cfg=cfg)
            say(f"dry run: {slug} has no harness: the run would write the draft (as `dig-a harness init {slug}`) and start its plan "
                f"on {run['model']}, effort {run['effort']}, budget ${run['budget_usd']}")
            return 0
        H.path(slug).write_text(H.TEMPLATE.format(slug=slug), encoding="utf-8")
        say(f"wrote {H.path(slug)} (the draft: its only unit is plan)")
    kind, unit = choose(slug, unit, step=step, refresh=refresh)
    note_text = _read(note)
    lock_key = unit or kind
    _no_comments_run(slug)
    _no_triage_run(slug)
    if locked(slug, lock_key):
        raise Busy(f"{lock_key} of {slug} is being worked by run {locked(slug, lock_key)}")
    from . import reachsteps as RS
    queued = [it["item"] for it in RS.pending(slug)] if kind == "step" else []
    run, prompt = prepare(slug, kind, unit, note_text, take_over=take_over, cfg=cfg, queued=queued, job=job if kind == "refresh" else None)
    if dry_run:
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: {kind} {slug}" + (f" {unit}" if unit else "") + f" on {run['model']} ({run['dir']})"
        + (f"; it takes the step queued by comment{'s' if len(queued) > 1 else ''} {', '.join(queued)}" if queued else ""))
    try:
        with unit_lock(slug, lock_key, run["id"]):
            _no_comments_run(slug)          # again, now that this run holds its lock: a comments run that started meanwhile wins
            _no_triage_run(slug)            # and a triage (R132): it settles on any accepted unit's pages
            RS.take(slug, queued, run["id"])        # R127: taken under the lock, so no second step takes them
            if kind == "step":
                run["book_before"] = snapshot_book(slug, run)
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
        raise lib.DigaError("a trial is one to four pdf pages: --pages 1106-1107")
    return pages


def run_trial(slug: str, pages_spec: str, *, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    """A try of the system on a few pages: one agent, the book's brief and [done] checks on those pages only, no unit marked done.
    It passes when `harness done SLUG trial-A-B` finds nothing to refuse (event trial_passed)."""
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        raise lib.DigaError(f"{slug} has no harness: a trial tries a book's method on a few pages; run its plan first")
    pages = parse_pages(pages_spec)
    unit = f"trial-{pages[0]}-{pages[-1]}" if pages == list(range(pages[0], pages[-1] + 1)) else "trial-" + "_".join(map(str, pages))
    _no_comments_run(slug)
    _no_triage_run(slug)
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
            "pages: the answer queues the book's step by itself (R127), which starts when this run has ended, with your answer and your "
            "report as its note; so say in the report what you found where. Say so in the answer.",
            "  project: a fault of dig-a itself, or a gap every book's older work shares: file the complaint scoped to dig-a "
            f"(`dig-a complaints {slug} --file comments --text \"comment cNNN: …\" --scope-new dig-a`); do not change dig-a. The answer "
            "queues a project step by itself (R127); the answer says it waits for that step.",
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
    with viewer._CLOCK, viewer._comments_file(slug).open("a", encoding="utf-8") as fh:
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
            raise lib.DigaError(f"{slug} has no harness: its comments wait until its plan has run (dig-a harness run {slug} --note FILE)")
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
    from . import reachsteps as RS          # R127: what the answers left to the whole book (or to dig-a) is queued as a step
    RS.sweep(slug, [c["id"] for c in run_comment_list(run) if answered_since(c, run["started"])], run["id"])
    for it in [x for x in RS.pending(slug) + RS.pending(None) if x["slug"] == slug and x.get("from_run") == run["id"]]:
        say(f"{it['comment']}: reach {it['reach']}: " + RS._state_text(it, slug))
    report(run, say)
    return rc


def held_pages(slug: str) -> dict:
    out: dict = {}
    for o in works_on(slug):
        if o["lock"] == H_STEP or o["pages"] is None:
            continue
        for p in o["pages"]:
            out.setdefault(p, f"run {o['run']} ({o['lock']})")
    return out


H_STEP = "step"


def wave_units(slug: str, st: dict, size: int) -> tuple[list[str], list[str]]:
    held = held_pages(slug)
    take, left = [], []
    for uid, u in st.items():
        if u["state"] != "todo" or u["unit"].get("kind") == "plan":
            continue
        rid = locked(slug, uid)
        hit = sorted(p for p in u["unit"].get("pages") or [] if p in held)
        if rid:
            left.append(f"{uid}: run {rid} is on it")
        elif hit:
            left.append(f"{uid}: pdf {', '.join(map(str, hit))} worked now by {held[hit[0]]}")
        elif len(take) < size:
            take.append(uid)
    return take, left


def run_wave(slug: str, n: int | None = None, *, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    from . import harness as H
    slug = lib.source(slug)["slug"]
    if not H.path(slug).exists():
        return run_one(slug, note=note, dry_run=dry_run, launcher=launcher, say=say, cfg=cfg)
    kind, first = choose(slug, None)
    step_thread, step_code = None, {}
    if kind == "plan":
        say(f"{slug}: its plan is due before units; running it")
        return run_one(slug, first, note=note, dry_run=dry_run, launcher=launcher, say=say, cfg=cfg)
    _no_comments_run(slug)
    _no_triage_run(slug)
    h0 = H.load(slug)
    why = H.gate(slug, under_way=False)
    if kind == "step" and not H.units_beside_step(h0):
        say(f"{slug}: a book step is due and runs alone, its units after it (units_beside_step = false under [book]): {why.split(' Before')[0]}")
        return run_one(slug, None, step=True, note=note, dry_run=dry_run, launcher=launcher, say=say, cfg=cfg)
    if kind == "step":
        say(f"{slug}: a book step is due ({why.split(' Before')[0]}): starting it, and the wave's units beside it once it is under way. "
            "They read the method as it stands when they start; the step's change applies to units started after it, and its recheck "
            "runs the book's check again on every unit accepted meanwhile.")
        if dry_run:
            run_one(slug, None, step=True, note=note, dry_run=True, launcher=launcher, say=say, cfg=cfg)
        else:
            def _step():
                try:
                    step_code["rc"] = run_one(slug, None, step=True, note=note, launcher=launcher, say=say, cfg=cfg)
                except Exception as e:          # noqa: BLE001
                    say(f"the book step did not start: {type(e).__name__}: {e}")
                    step_code["rc"] = 5 if isinstance(e, Busy) else 4
            step_thread = threading.Thread(target=_step, name="book-step")
            step_thread.start()
            while step_thread.is_alive() and not H.step_under_way(slug):
                time.sleep(0.2)
            if not H.step_under_way(slug):
                step_thread.join()
                say(f"{slug}: the book step ended before units could start beside it (exit {step_code.get('rc')}); no units started")
                return step_code.get("rc", 4)
    else:
        sl = H.step_line(slug)
        if sl:
            say(sl)
    h, st, _ = H.state(slug)
    ln = H.learned(slug)
    room = H.beside_room(slug, h) if H.units_beside_step(h) else None
    size = n or max(1, H.effective_wave(slug, h) - ln["n"]) if room is None else min(n or room, room)
    if room == 0:
        say(f"{slug}: a wave of units has already started beside the book step under way: no more units until it records")
    todo, left = wave_units(slug, st, size) if size else ([], [])
    if left:
        say(f"not in this wave, another run works there: {'; '.join(left[:8])}{' …' if len(left) > 8 else ''}")
    note_text = _read(note)
    prepared = [prepare(slug, "unit", uid, note_text, cfg=cfg) for uid in todo]
    if dry_run:
        say(f"wave of {len(prepared)} units of {slug} (wave = {H.effective_wave(slug, h)}; {H.learned_text(ln)}): {', '.join(todo)}")
        if prepared:
            show_dry(*prepared[0], cfg, say)
            say(f"(and {len(prepared) - 1} more runs like it, one per unit)" if len(prepared) > 1 else "")
        return 0
    if not prepared:
        say(f"{slug}: no unit to start: every unit left is accepted, being worked, or on pages another run works now")
    codes: dict = {}
    tag = prepared[0][0]["id"].split("-")[0] if prepared else None
    for run, _ in prepared:
        run["wave"] = tag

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
            return
        if codes.get(run["id"]) == 0:
            from . import settling
            try:
                settling.review_after(slug, [run["unit"]], say, launcher, cfg)
            except Exception as e:      # noqa: BLE001
                say(f"review of {run['unit']} failed: {type(e).__name__}: {e}")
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
    if prepared:
        say(f"where each unit's minutes and dollars went, and what its agent was doing: dig-a harness runs {slug} --time {tag}")
    if step_thread is not None:
        if step_thread.is_alive():
            say(f"{slug}: the wave's units have ended; waiting for the book step started with them")
        step_thread.join()
        codes["step"] = step_code.get("rc", 4)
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


BOOK_PROSE_JUDGE_QUESTIONS = """You are the judge of a proposed edit to one book's brief, reading hints, or experiment notes (docs/requests.md R58, R60).
This diff touches no Python code, no check script, and no harness.toml gate: do NOT run `pytest` and do not sweep `src/diga/` unless the diff makes a claim about tool behavior you need to verify.

Judge it yourself from the diff, the book's brief/pages, and (where relevant) lessons from other books:
1. Does the guidance stay faithful to the print (no rule that resolves ambiguity against the print, R1) and hold up on real pages of this book? Look for counter-examples where the proposed wording would mislead or be wrong.
2. Is it specific to several pages of this book (`keep-in-book`), only one page's quirk (`leave-to-units`), a general tool gap across books (`keep-in-dig-a`), or harmful/duplicate bloat (`reject`)?
3. Inspect only the pages, brief lines, or cross-book lessons needed to verify your judgment, then emit `StructuredOutput` concisely."""


def judge_brief(change: str, why: str, slug: str | None) -> str:
    prose_only = bool(slug) and _is_book_prose_only_diff(change or "")
    q = BOOK_PROSE_JUDGE_QUESTIONS if prose_only else JUDGE_QUESTIONS
    return "\n".join([q, "",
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
            parts.append(f"--- new file {f}\n" + fp.read_text(errors="replace", encoding="utf-8"))
    text = "\n".join(parts)
    if len(text) > limit:
        stat = subprocess.run(["git", "diff", "HEAD", "--stat", "--", *paths], cwd=REPO, capture_output=True, text=True).stdout
        text = (f"(the change is {len(text):,} characters: read it yourself with `git diff HEAD -- {' '.join(paths)}` and the new files)\n"
                + stat + "\nnew files: " + ", ".join(new))
    return text


BOOK_BEFORE = "book-before"
BOOK_SUFFIXES = {".py", ".txt", ".md", ".toml", ".json", ".yaml", ".yml", ".csv", ".tsv", ".sh", ".r", ".R"}
BOOK_FILE_LIMIT = 512_000


def book_files(slug: str) -> dict:
    from . import harness as H
    src = lib.source_dir(slug)
    out = {}
    for root, dirs, files in os.walk(src):
        rel_root = Path(root).relative_to(src)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__"
                         and not (rel_root == Path(".") and d in ("pages", "brief-history")))
        for f in sorted(files):
            p = Path(root) / f
            if f.startswith(".") or p.suffix not in BOOK_SUFFIXES or (rel_root == Path(".") and f in H._LOGS):
                continue
            try:
                if p.stat().st_size > BOOK_FILE_LIMIT:
                    continue
            except OSError:
                continue
            out[str(rel_root / f) if rel_root != Path(".") else f] = p
    return out


def snapshot_book(slug: str, run: dict) -> int:
    dest = Path(run["dir"]) / BOOK_BEFORE
    n = 0
    for rel, p in book_files(slug).items():
        q = dest / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(p, q)
            n += 1
        except OSError:
            pass
    return n


def book_change(run: dict, paths: list[str] | None = None) -> str:
    import difflib
    slug = run["slug"]
    src = lib.source_dir(slug)
    before_dir = Path(run["dir"]) / BOOK_BEFORE
    before = {str(p.relative_to(before_dir)): p for p in before_dir.rglob("*") if p.is_file()}
    now = book_files(slug)
    wanted = None
    if paths:
        wanted = []
        for x in paths:
            px = Path(x)
            px = (px if px.is_absolute() else (Path.cwd() / px)).resolve()
            try:
                wanted.append(str(px.relative_to(src.resolve())))
            except ValueError:
                continue
    out = []
    for rel in sorted(set(before) | set(now)):
        if wanted is not None and not any(w in (".", "") or rel == w or rel.startswith(w.rstrip("/") + "/") for w in wanted):
            continue
        a = before[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if rel in before else []
        b = now[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if rel in now else []
        if a == b:
            continue
        name = f"library/sources/{src.name}/{rel}"
        out += difflib.unified_diff(a, b, fromfile=("a/" + name) if rel in before else "/dev/null",
                                    tofile=("b/" + name) if rel in now else "/dev/null")
    text = "".join(l if l.endswith("\n") else l + "\n" for l in out)
    return (f"# the book step {run['id']}'s change to {slug}: its files against the copy dig-a took when the step began "
            f"({before_dir})\n" + text) if text else ""


def _abs(x: str) -> Path:
    px = Path(x)
    return (px if px.is_absolute() else (Path.cwd() / px)).resolve()


def in_library(x: str) -> bool:
    root = lib.home().resolve()
    px = _abs(x)
    return px == root or root in px.parents


def library_change(paths: list[str], step: dict | None) -> str:
    sources = (lib.home() / "sources").resolve()
    folder = Path(step["dir"]) if step else None
    out = []
    for x in paths:
        px = _abs(x)
        rel = px.relative_to(sources) if sources in px.parents else None
        book = rel.parts[0] if rel is not None and len(rel.parts) > 1 else "SLUG"
        copies = []
        if folder is not None:
            if book != "SLUG":
                copies.append(folder / BOOK_BEFORE / Path(*rel.parts[1:]))
            if px.suffix:
                copies.append(folder / f"{px.stem}.before{px.suffix}")
            copies.append(folder / f"{px.name}.before")
        copy = next((c for c in copies if c.is_file()), None)
        if copy is None or not px.is_file():
            where = str(folder) if folder is not None else "your run folder"
            raise lib.DigaError(
                f"the library is not in git: dig-a has no earlier copy of {x} to diff against"
                + (f" (looked for {', '.join(map(str, copies))})" if copies else " (not inside a step run)")
                + f". Judge it as a diff file: `diff -u BEFORE {x} > {where}/change.diff`, then "
                f"`dig-a judge --change {where}/change.diff --book {book} --why \"…\"`.")
        import difflib
        a = copy.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        b = px.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        name = f"library/{px.relative_to(lib.home().resolve())}"
        out += difflib.unified_diff(a, b, fromfile=f"a/{name} ({copy})", tofile=f"b/{name}")
    text = "".join(l if l.endswith("\n") else l + "\n" for l in out)
    if not text:
        raise lib.DigaError(f"no change in {', '.join(paths)} against the copies kept before it")
    return text


def in_book(paths: list[str], slug: str) -> bool:
    src = lib.source_dir(slug).resolve()
    for x in paths or []:
        px = Path(x)
        px = (px if px.is_absolute() else (Path.cwd() / px)).resolve()
        if px != src and src not in px.parents:
            return False
    return True


def _is_book_prose_only_diff(text: str) -> bool:
    files = re.findall(r"^\+\+\+ (?:b/)?(\S+)", text, re.M)
    if not files:
        return False
    for f in files:
        if f == "/dev/null":
            return False
        p = Path(f)
        name = p.name
        parts = p.parts
        if "src" in parts or p.suffix in (".py", ".sh", ".json", ".jsonl"):
            return False
        if name.startswith("brief") and p.suffix in (".txt", ".md"):
            continue
        if "hints" in parts and p.suffix in (".txt", ".md"):
            continue
        if name == "notes.md" or (name == "experiments.toml" and "method" in parts):
            continue
        return False
    return True


def run_judge(paths: list[str], why: str, slug: str | None = None, change_file: str | None = None, dry_run=False, launcher=None,
              say=print, cfg: dict | None = None) -> int:
    """R60: an independent agent judges whether a proposed change is useful overall or ad hoc, and where it belongs. Exit 0 with a
    verdict (verdict.json in the run folder), 3 without one, 4 failed."""
    step, _ = active_run()
    if step and step.get("kind") == "step" and (Path(step["dir"]) / BOOK_BEFORE).is_dir() and not change_file \
            and (slug in (None, step["slug"])) and in_book(paths, step["slug"]):
        slug = step["slug"]
        text = book_change(step, paths or None)
        if not text.strip():
            raise lib.DigaError(f"nothing to judge: no file of {slug} changed since this step began (its copy: "
                                 f"{Path(step['dir']) / BOOK_BEFORE})" + (f" among {', '.join(paths)}" if paths else ""))
        say(f"judging the step's change to {slug}: {text.count(chr(10) + '+++ ')} file(s), against the copy taken when the step began")
    elif not change_file and any(in_library(x) for x in paths or []):
        here = [x for x in paths if in_library(x)]
        rest = [x for x in paths if not in_library(x)]
        text = (change_text(rest) if rest else "") + library_change(here, step if step and step.get("kind") == "step" else None)
    else:
        text = (_read(change_file) or "") if change_file else change_text(paths)
    if not text.strip():
        raise lib.DigaError("nothing to judge: no change in those paths (git diff HEAD) and no --change file")
    cfg_eff = cfg or config()
    run = new_run("judge", slug, None, note=why[:2000], cfg=cfg_eff)
    prose_effort = (cfg_eff.get("effort") or {}).get("judge_prose")
    prose_model = (cfg_eff.get("model") or {}).get("judge_prose")
    if slug and _is_book_prose_only_diff(text):
        if prose_effort:
            run["effort"] = prose_effort
        if prose_model and program_of(run).name == "claude" and run["model"] == (cfg_eff.get("model") or {}).get("judge"):
            set_run_model(run, prose_model)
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
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


# ---- the project step: on a copy of dig-a's code of its own, judged, then brought in (R137) ----------------------------------------
# Before, a project step edited the repository in place (13 files over 81 minutes on 2026-11-27, every `dig-a` command meanwhile
# running half-edited code) and no unit of any book started until it had ended. Now it is made as the settle loop's changes to
# dig-a are (settling.py): in a git worktree of its own, tested there, judged on exactly what it changed, and brought into the
# repository only if kept. Books wait only until one is under way (harness.project_gate).

HANDED_IN = "step.json"          # in a project run's folder: the step as its agent handed it in (`dig-a project improve`, in its copy)
WHEN_KEPT = "when-kept.jsonl"    # and what it said of the books' complaints meanwhile: written to them when its change is brought in


def on_copy(run: dict | None) -> bool:
    """A project step at work on its own copy of dig-a's code."""
    return bool(run and run.get("kind") == "project" and run.get("root"))


def change_id(change: str) -> str:
    import hashlib
    return hashlib.sha1(change.encode("utf-8")).hexdigest()[:16]


def say_later(run: dict, slug: str, event: dict) -> None:
    """What a project step says of a book's complaints from its copy (fixed, awaiting refresh, rejected) is true only once its
    change is in dig-a: taken down in its run folder, and written to the book then (write_later)."""
    lib.append_jsonl(Path(run["dir"]) / WHEN_KEPT, lambda ex: {"slug": slug, **event})


def write_later(run: dict) -> int:
    """Write what the step said of the books' complaints, now that its change is in dig-a: how many. Once: the file is set aside."""
    from . import harness as H
    p = Path(run["dir"]) / WHEN_KEPT
    evs = lib.read_jsonl(p)
    for e in evs:
        slug = e.pop("slug")
        lib.append_jsonl(H.complaints_path(slug), lambda ex, e=e: {**e, "at": lib.now()})
    if evs:
        p.replace(p.with_name("when-kept.written.jsonl"))
    return len(evs)


def start_recheck(run: dict):
    """The books' recheck after a project step (`dig-a project recheck`), in a process of its own that outlives this one and gives
    way to other work (nice): it holds no unit, no book and no gate, reads the books with the code now in the repository, and
    writes each book's cache and one line of the project's log. Its output: recheck.log in the run's folder. The Popen."""
    log = Path(run["dir"]) / "recheck.log"
    out = open(log, "a", encoding="utf-8")
    out.write(f"\n== {lib.now()} dig-a project recheck (after run {run['id']})\n")
    out.flush()
    env = {k: v for k, v in os.environ.items() if k not in ("DIGA_RUN", "DIGA_MAINTAINER")}
    env.update(DIGA_HOME=str(lib.home()), DIGA_BY=f"dig-a (the books' recheck after project step {run['id']})")
    nice = shutil.which("nice")
    return subprocess.Popen([*([nice, "-n", "10"] if nice else []), sys.executable, "-m", "diga", "project", "recheck"], stdout=out,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, cwd=str(REPO), start_new_session=True)


def project_recorded(run: dict, step: dict, judge: str | None, say=print) -> tuple[int, str]:
    """The step is recorded (`project_improved`: the count toward the next one restarts at this run's start, and the harness
    lines it was given are those the books' steps had said by then), what it said of the books' complaints is written, and,
    when dig-a changed, the books' recheck starts in the background."""
    from . import harness as H
    lines = H.project_since(until=run["started"])[1]
    rec = H.project_record(step, lines, H.project_fingerprint(), run=run["id"], since=run["started"], **({"judge": judge} if judge else {}))
    n = write_later(run)
    run["recorded"] = rec["at"]
    if judge:
        run["landed"] = True
        try:
            run["recheck"] = {"pid": start_recheck(run).pid, "log": str(Path(run["dir"]) / "recheck.log")}
        except Exception as e:          # noqa: BLE001  (the step stands; the recheck can be started by hand)
            say(f"  the books' recheck did not start ({type(e).__name__}: {e}): dig-a project recheck")
    return 0, ((f"project step recorded: its change is in {REPO}, not committed; {run.get('judged') or 'kept by judge ' + judge}" if judge else
                f"project step recorded: nothing changed in dig-a ({str(step.get('unchanged_because') or 'no change was needed')[:200]})")
               + (f"; {n} complaint closure{'s' if n > 1 else ''} written to the books" if n else ""))


def bring_in(run: dict, step: dict, say=print, launcher=None) -> tuple[int, str]:
    """A project step's change that its judge kept is brought into the repository as the loop's kept changes are (settling.land:
    one landing at a time, the suite once more on the whole, the change taken back if a test fails for it), then recorded."""
    from . import settling
    folder = Path(run["dir"])
    res = {"kept": True, "diff": folder / "change.diff", "out": f"kept by judge {run.get('judge')}"}
    say(f"  kept by judge {run.get('judge')}: bringing the change into {REPO}; the suite once more on the whole")
    settling.land([res], folder, say, launcher)
    if not res["kept"]:          # (what the coordinator does then, `dig-a project land RUN`, is said by project_next and by the gate)
        return 3, f"{res['out']}. Nothing is changed in {REPO}."
    return project_recorded(run, step, run.get("judge"), say)


def project_ends(run: dict, rc: int, why: str, say=print, launcher=None) -> tuple[int, str]:
    """What follows a project step's agent and decides its run: (exit, why). As for any change to dig-a made on a copy
    (settling.judged): what it changed is tested there and judged on exactly that; kept, it is brought into the repository and
    recorded (bring_in). Anything else (the agent failed or did not hand in, a test fails for the change, the judge does not
    keep it) leaves the repository as it was and the change as a patch in the run folder, and no step is recorded: one that
    was due stays due, and the books wait again until another is under way."""
    from . import settling
    folder, root = Path(run["dir"]), Path(run["root"])
    gone = not settling.whole(root)
    diff = settling.keep_change(root, folder, run.get("base"))
    nothing = f" Nothing was brought into {REPO}."
    step = lib.read_json(folder / HANDED_IN)
    if rc or not step or gone:
        return rc or 3, (why.rstrip(".") + (f" ({settling.GONE})" if gone else "") + "." + nothing
                         + (f" What it had changed is kept: {diff}." if diff else ""))
    if not diff:          # dig-a as it was, and the step said why (`project improve` asks for it): nothing to judge or bring in
        if step.get("change"):
            return 3, "the agent handed in a change, and its copy held none when it ended." + nothing
        return project_recorded(run, step, None, say)
    change = diff.read_text(encoding="utf-8")
    say(f"  handed in: {diff} ({len(change):,} characters); a judge run on exactly it, in its copy")
    res = settling.judged(root, change, diff, f"A project step of dig-a (run {run['id']}). What it changed, in its own words: {step['what']}\n\n"
                          f"What it measured: {step['result']}\n\nHow accepted units catch up, as it says: "
                          + (f"the refresh items {', '.join(step.get('refresh_items') or [])}" if step.get("refresh_items") else
                             f"no refresh, because: {step.get('no_refresh_because')}"),
                          say, launcher, tests_out=folder / "tests.out",
                          tested=step.get("tests") if step.get("change") == change_id(change) else None)
    run["judge"] = res.get("judge")
    if not res["kept"]:
        return 3, res["out"] + "." + nothing
    run.update(kept=True, judged=res["out"])          # (the judge's summary, and what it says is left to do)
    settling.drop_copy(root)          # as in the loop: the copy goes before its change is brought in
    return bring_in(run, step, say, launcher)


def change_files(diff: Path) -> list[str]:
    """The files a patch changes, adds or removes, as git reads it (`git apply --numstat`), with the old name of each file it
    renames: git lists a renamed file under its new name only, and its removal under the old one is part of the change."""
    text = diff.read_text(encoding="utf-8", errors="replace") if diff.is_file() else ""
    r = subprocess.run(["git", "apply", "--numstat", "-z", str(diff)], cwd=REPO, capture_output=True, text=True)
    names = [p.split("\t", 2)[2] for p in r.stdout.split("\0") if p.count("\t") >= 2] if r.returncode == 0 else []
    if not names:          # (git could not read it: the names in the patch's own headers)
        names = [m.group(1) for m in re.finditer(r"^diff --git a/(.+?) b/", text, re.M)]
    names += [m.group(1).strip('"') for m in re.finditer(r"^rename from (.+)$", text, re.M)]
    return sorted(dict.fromkeys(n for n in names if n))


def project_next(run: dict) -> list[str]:
    """What the coordinator does after a project run: said at its end, and by `dig-a project status`."""
    import shlex
    from . import harness as H
    rid, folder = run["id"], Path(run["dir"])
    if run.get("exit") == 0 and run.get("landed"):
        j = run.get("judge")
        files = change_files(folder / "change.diff")          # its own files only: other uncommitted work may stand in the checkout
        return [f"NEXT (coordinator): the change is in {REPO}, not committed. Relay the judge's verdict ({run_dir(j, None)}/verdict.json) and "
                f"the report ({folder}/report.md), then commit the {len(files)} file{'s' if len(files) != 1 else ''} of its change "
                f"({folder}/change.diff), and only those: git add -A -- {' '.join(shlex.quote(f) for f in files)} && git commit -m "
                f"\"Project step {rid} (judge {j}: keep-in-dig-a)\"",
                f"The books' recheck goes on in the background and holds nothing ({folder}/recheck.log): `dig-a project status` says "
                "when it has ended and which units no longer pass."]
    if run.get("exit") == 0:
        return [f"NEXT (coordinator): nothing to commit, the step changed nothing in dig-a. Relay its report ({folder}/report.md)."]
    out = f"NEXT (coordinator): nothing is changed in {REPO}"
    if (folder / "change.diff").is_file():
        out += f" (what the run had changed: {folder}/change.diff)"
    out += ". "
    if run.get("kept"):
        out += f"Its judge kept the change: when what stood in the way is gone, bring it in with dig-a project land {rid}. Or another step: "
    else:
        out += ("The step is still due, so the books wait again until one is under way: " if H.project_gate() else
                "No project step is due, so no book waits. Another, when wanted: ")
    return [out + "dig-a project run --note FILE (FILE: what to do differently: what the judge said instead, the patch to start from)."]


def _project_on_copy(run: dict, prompt: str, launcher, cfg, say) -> int:
    """The project run itself, under its lock: the copy is made (copies of runs that stopped are cleared first, as a loop does at
    its start), the agent works in it, and what follows its end decides the run (project_ends). The copy never outlives it."""
    from . import harness as H, settling
    settling.clear_copies()
    root, run["base"] = settling.copy_of_code(Path(run["root"]), {"run": run["id"]})
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_started", "at": lib.now(), "run": run["id"], "by": run["by"], "copy": str(root)})
    say(f"  it works on its own copy of dig-a's code, {root}: nothing changes in {REPO} until a judge has kept its change, and no "
        "book waits for it")
    try:
        return execute(run, prompt, launcher, cfg, then=lambda rc, why: project_ends(run, rc, why, say, launcher))
    finally:          # (stopped before its end: what it had changed stays, as a patch in the run folder)
        settling.keep_change(root, Path(run["dir"]), run["base"])
        settling.drop_copy(root)
        shutil.rmtree(root, ignore_errors=True)


def run_project(task=None, note=None, dry_run=False, launcher=None, say=print, cfg: dict | None = None) -> int:
    from . import harness as H
    kind = "tool" if task else "project"
    if kind == "project" and H.project_since()[0] < H.PROJECT_EVERY:
        say("no project step is due (dig-a project status); running it anyway as asked")
    task_text, note_text = _read(task), _read(note)
    run = new_run(kind, None, None, note=note_text and note_text[:2000], cfg=cfg)
    from . import reachsteps as RS
    queued = [it["item"] for it in RS.pending(None)] if kind == "project" else []
    if queued:                  # R127: comments whose cause is dig-a itself, queued for a project step
        run["queued"] = queued
    if kind == "project":       # R137: on a copy of dig-a's code of its own, made when the run starts
        from . import settling
        run["root"] = str(settling.copies_dir() / run["id"])
    prompt = prompt_for(run, None, note_text, task_text)
    if dry_run:
        if kind == "project":
            say(f"it would work on a copy of dig-a's code of its own: {run['root']} (a git worktree of {REPO} as it stands, uncommitted "
                f"work included, without the library), never in {REPO}; books wait only until it is under way. After its agent's "
                "hand-in (`dig-a project improve`, in the copy): a judge run on exactly its change, there; kept, the change is brought "
                f"into {REPO} (the suite once more on the whole, else taken back), the step recorded, and every book rechecked in the "
                "background; the coordinator commits. Not kept: nothing changes there, the patch stays in the run folder, and a "
                "step that was due is due again.")
        return show_dry(run, prompt, cfg, say)
    say(f"run {run['id']}: {kind} on {run['model']} ({run['dir']})" + (f"; it takes the step queued by {', '.join(queued)}" if queued else ""))
    try:
        with unit_lock(None, kind, run["id"]):
            RS.take(None, queued, run["id"])
            rc = _project_on_copy(run, prompt, launcher, cfg, say) if kind == "project" else execute(run, prompt, launcher, cfg)
    except Busy as e:
        say(str(e))
        return 5
    report(run, say)
    if kind == "project":
        say(*project_next(run))
    return rc


def land_project(rid: str, say=print, launcher=None) -> int:
    """`dig-a project land RUN`: a project step's change that its judge kept and that could not be brought in when its run ended
    (the suite failed on the whole for another reason, the code had moved under it) is brought in now, and the step recorded."""
    from . import harness as H
    run = find_run(rid or "")
    if not on_copy(run):
        raise lib.DigaError(f"{rid or 'no run named'}: not a project step's run (dig-a project status names the one that waits, if any)")
    if run.get("status") != "ended":
        raise lib.DigaError(f"run {rid} is still going: it brings its change in itself when its judge keeps it")
    if run.get("recorded") or any(e.get("run") == rid and e["event"] == "project_improved" for e in H.project_events()):
        raise lib.DigaError(f"run {rid}'s step is recorded already: its change is in {REPO}")
    step, v = lib.read_json(Path(run["dir"]) / HANDED_IN), last_verdict(run.get("judge") or "")
    if not (step and v and v.get("verdict") == "keep-in-dig-a" and (Path(run["dir"]) / "change.diff").is_file()):
        raise lib.DigaError(f"run {rid} left no change a judge kept ({str(run.get('why'))[:300]}): nothing to bring in. Another step: dig-a project run")
    try:
        with unit_lock(None, "project", rid):
            rc, why = bring_in(run, step, say, launcher)
            run.update(exit=rc, why=why)
            save_run(run)
    except Busy as e:
        say(str(e))
        return 5
    say(f"run {rid}: exit {rc} — {why}", *project_next(run))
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
        f"{money_of(run)}; folder {run['dir']}")
    lk = looks_of(run)
    if lk:
        say(f"  looked (R108): {lk['pictures']} pictures opened, {lk['views']} dig-a view, {lk['crossreads']} dig-a crossread")
    if run.get("hooks"):
        did = run.get("hooks_did") or {}
        say(f"  hooks: {', '.join(run['hooks'])}" + (": " + ", ".join(f"{k} {v}" for k, v in sorted(did.items())) if did else ""))


def money_of(run: dict) -> str:
    if run.get("cost_usd") is not None:
        return f"${run['cost_usd']}"
    prog = run.get("program") or "claude"
    if PROGRAMS[prog].priced:
        return "$?"
    used = {k: v for k, v in ((run.get("quota") or {}).get("used") or {}).items() if v}
    return f"{prog} subscription, no dollar price" + (": quota used " + ", ".join(f"{k} {v * 100:.2f}%" for k, v in used.items())
                                                      if used else "")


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
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda r: r.get("started", ""))[-limit:]


# ---- the gate: commands that change a book need a run token for it -------------------------------------------------------------------

# never gated: they read, or record what is not a book's content (registering a file, a bibliographic fact, the viewer, publishing)
READ_ONLY = {"do", "proposals", "witness", "see", "blobs", "judge", "over", "add", "fact", "sources", "readers", "models", "status", "map", "skim", "page", "map-check", "find", "show", "view", "sheet",
             "quality", "diff", "coverage", "trace", "issues", "log", "export", "stale", "render", "lessons", "progress", "cost", "review",
             "viewer", "publish", "reviews", "gazetteer", "crossread", "unsure", "agree", "series", "glyphs", "box-trial"}
HARNESS_FREE = {"init", "status", "brief", "refresh-list", "run", "runs", "recheck"}


def _flag(a, *names) -> bool:
    return any(getattr(a, n, None) for n in names)


def changes_book(a) -> bool:
    """Does this command line change a book (its elements, map, units, method, logs of work)?"""
    c = a.cmd
    if c in READ_ONLY:
        return False
    if c == "harness":
        return a.action not in HARNESS_FREE and not (a.action == "done" and getattr(a, "dry_run", False)
                                                     and not (getattr(a, "unit", None) == "comments" or str(getattr(a, "unit", "")).startswith("trial-")))
    if c == "project":
        return a.action == "improve"
    conditional = {
        "notes": lambda: _flag(a, "add"),
        "refs": lambda: _flag(a, "add", "withdraw"),
        "numbers": lambda: getattr(a, "set", None) is not None,
        "name": lambda: not _flag(a, "missing", "coverage", "dry_run"),
        "reasons": lambda: _flag(a, "issue", "backfill") and not _flag(a, "dry_run"),
        "structure": lambda: _flag(a, "apply"),
        # `header REF` alone prints the recorded head: a book's own check script reads it, also inside a run that only looks (the
        # triage 20261126T112613-triage-1617 was refused 200 times running check_tabgencom.py)
        "header": lambda: _flag(a, "set", "remove", "none"),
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
        "first-look": lambda: not _flag(a, "list"),          # R124: the listing reads only
        "readings": lambda: _flag(a, "apply"),          # R131: --settle-strong --apply settles cells; the view reads only
        "reconcile": lambda: _flag(a, "accept"),         # the listing reads only
        "applies": lambda: _flag(a, "gather", "accept"),
        "legend": lambda: _flag(a, "add", "nowhere", "drop", "shown", "remeasure"),
        "limit": lambda: _flag(a, "pages", "forms", "whole", "drop"),          # R129.5: `limit SLUG` lists only (judge 74a5)
        "benchmark": lambda: not _flag(a, "history"),
        "reading-trial": lambda: not _flag(a, "ideas"),
        "lessons": lambda: False,
        "figures": lambda: _flag(a, "shows", "number", "caption"),
        "contents": lambda: _flag(a, "role"),
        "ask": lambda: _flag(a, "answer"),
        "looked": lambda: _flag(a, "item"),
        "stream": lambda: not _flag(a, "dry_run"),          # R133: the dry run lists only; the reads it starts are gated each
        "blank": lambda: getattr(a, "seen", None) is not None or getattr(a, "withdraw", None) is not None,
        "repeat": lambda: _flag(a, "no", "reset") or getattr(a, "stands_for", None) is not None,
        "waits": lambda: _flag(a, "write"),
        "misfit": lambda: _flag(a, "withdraw", "taught", "refused") or str(getattr(a, "ref", "") or "").strip("/").count("/") >= 3,   # `misfit SLUG` lists only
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
        except lib.DigaError:
            continue
        out.append((slug, ref.page))
    return out


def maintainer_log(a, argv, why: str, slugs) -> None:
    lib.append_jsonl(runs_root() / "maintainer.jsonl", lambda ex: {"event": "maintainer", "at": lib.now(), "why": why, "cmd": a.cmd,
                                                                   "argv": list(argv)[:40], "books": sorted({s for s, _ in slugs}),
                                                                   "by": os.environ.get("DIGA_BY") or os.environ.get("USER")})


def _settler() -> bool:
    """Is the run this process belongs to a triage or a review (whatever its state)?"""
    run = find_run(os.environ.get("DIGA_RUN") or "")
    return bool(run and run.get("kind") in SETTLERS)


def gate_check(a, argv, as_maintainer: str | None = None) -> None:
    """Refuse a command that changes a book unless a run token covers it (or the maintainer says why). Called once, from cli.main."""
    if os.environ.get("DIGA_RUN") and getattr(a, "action", None) == "run" and a.cmd in ("harness", "project") and not getattr(a, "dry_run", False):
        raise lib.DigaError("a run does not start runs: say in the report what should run next")
    if os.environ.get("DIGA_RUN") and a.cmd == "project" and getattr(a, "action", None) == "land":
        raise lib.DigaError("a run brings no project step's change into the repository: that is the coordinator's (dig-a project land RUN)")
    if not changes_book(a):
        return
    slugs = slugs_of(a)
    # a command whose book is optional and left out works on every book (`explain-sums --write`, `repin --run`, `pin-noise --write`,
    # `cite --backfill` …): that is a project step's work, as `harness … all` is. (Before, it passed with no run at all.)
    no_book = not slugs and not _refs(a) and any(hasattr(a, k) for k in ("source", "ref"))
    project_wide = a.cmd == "project" or (a.cmd == "harness" and getattr(a, "source", None) == "all") or no_book
    if not slugs and not project_wide and not _settler():       # (a settling run is held to its pages: a command that names none is refused below)
        return
    why = as_maintainer or os.environ.get("DIGA_MAINTAINER")
    if why and os.environ.get("DIGA_RUN"):
        raise lib.DigaError("a harness run may not act as the maintainer: do the run's own work, and say in the report what needs more")
    if why:
        maintainer_log(a, argv, why if why != "1" else "DIGA_MAINTAINER=1", slugs)
        return
    run, invalid = active_run()
    what = f"`dig-a {a.cmd}{' ' + a.action if getattr(a, 'action', None) and a.cmd in ('harness', 'project') else ''}`"
    if run is None:
        from . import harness as H
        if project_wide:
            raise lib.DigaError((f"{what} with no book named works on every book: name the book (it then runs inside that book's run), "
                                  "or it is a project step's work: `dig-a project run`" if no_book else
                                  f"{what} changes dig-a's record and needs a run: start it with `dig-a project run`")
                                 + " (the maintainer may pass --as-maintainer \"why\")" + (f" [{invalid}]" if invalid else ""))
        s = slugs[0][0]
        if not H.path(s).exists():
            raise lib.DigaError(f"{s} has no harness yet: nothing but `add`, `fact`, `harness init` and reading commands until its plan "
                                 f"runs. Start it with `dig-a harness run {s} --note FILE` (the plan, on Opus; FILE: purpose, what exists). "
                                 "The maintainer may pass --as-maintainer \"why\"." + (f" [{invalid}]" if invalid else ""))
        raise lib.DigaError(f"{what} changes the book {s} and runs only inside a harness run: `dig-a harness run {s}` (the next due "
                             f"unit, plan or step), `dig-a harness run {s} --wave`, or `dig-a harness run {s} UNIT`. The maintainer may pass "
                             "--as-maintainer \"why\"." + (f" [{invalid}]" if invalid else ""))
    k = run["kind"]
    if k == "unit" and os.environ.get("DIGA_PAGE_SCOPE"):
        scope_pages = {int(x) for x in re.findall(r"\d+", os.environ["DIGA_PAGE_SCOPE"])}
        wrong_p = sorted({p for s_, p in slugs if s_ == run["slug"] and p is not None and p not in scope_pages})
        if wrong_p:
            raise lib.DigaError(f"this page worker owns pdf {', '.join(map(str, sorted(scope_pages)))} only: "
                                 f"do not modify pdf {', '.join(map(str, wrong_p))}")
    if k == "judge":
        raise lib.DigaError(f"run {run['id']} is a judge: it changes nothing; put what should change in the verdict's what_instead")
    if k in SETTLERS:           # R132: settlements of doubts, on the pages the run answers for, where no other run is working
        where = "an action's task" if k == "triage" else "a finding's how"
        if a.cmd not in SETTLES:
            raise lib.DigaError(f"run {run['id']} is a {k}: it records settlements of doubts ({', '.join(SETTLES)}) and changes nothing "
                                 f"else of the book. {what} (a table read again, its structure, the book's method, the units' log) "
                                 f"stays a task: put what is to be done, and the evidence you found, in {where}")
        if project_wide or any(s_ != run["slug"] for s_, _ in slugs):
            raise lib.DigaError(f"run {run['id']} works on {run['slug']}: {what} elsewhere is not its work")
        named = {p for _, p in slugs}
        whose = "the pages of accepted units" if k == "triage" else f"the pages of unit {run['unit']}"
        if not named or None in named:
            raise lib.DigaError(f"{what} names no page: a {k} settles on {whose} only, so each command names its page or "
                                 f"element ({run['slug']}/pN/PART[/ROW/COL]); one that runs over the whole book is not its work")
        ok, why_not = settle_pages(run)         # from the harness's state: a unit that is todo, or claimed by a dead run, holds no lock
        bad = sorted(p for p in named if p not in ok)
        if bad:
            raise lib.DigaError(f"a {k} settles on {whose} only: " + "; ".join(
                f"pdf {p} is {why_not.get(p, 'a page no unit holds (nothing on it has been through a hand-in; a book step gives it a unit)')}"
                for p in bad) + f". Read it and cite it as evidence if it is; what is to be settled there, with what you found, goes in {where}")
        for o in works_on(run["slug"], but=run["id"]):          # and from the locks held now: true at this command, not assumed
            hit = sorted(p for p in named if o["pages"] is None or p in o["pages"])
            if hit:
                raise lib.DigaError(f"run {o['run']} ({o['lock']}) is working on pdf {', '.join(map(str, hit))} now: a {k} settles "
                                     f"only where no other run works. Leave it, and put what is to be settled there, with the "
                                     f"evidence you found, in {where}")
        return
    if k in ("project", "tool"):
        if on_copy(run) and ((a.cmd == "project" and a.action == "improve") or (a.cmd == "complaints" and not getattr(a, "file", None))):
            return          # R137: its hand-in, and what it says of the books' complaints (fixed, awaiting refresh, rejected; not a new
            #                 one filed: its number is given when it is written): neither changes a book now. Both are taken down in
            #                 its run folder and written when its change is kept (cli: _project_hand_in, cmd_complaints)
        if run.get("root"):
            raise lib.DigaError(f"run {run['id']} works on its own copy of dig-a's code and changes no book: measure with reading commands; "
                                 "what a book needs after your change, say in your report (the units are refreshed once it is kept)")
        if a.cmd == "project" and a.action == "improve" and k != "project":
            raise lib.DigaError("`dig-a project improve` records a project step: only a project run does (dig-a project run)")
        return
    if project_wide:
        raise lib.DigaError(f"{what} is not this run's work (run {run['id']}: {k} of {run['slug']})"
                             + (f": with no book named it works on every book; name {run['slug']}" if no_book else ""))
    for s, page in slugs:
        if s != run["slug"]:
            raise lib.DigaError(f"run {run['id']} works on {run['slug']}, not {s}")
    if a.cmd == "harness":
        act, unit = a.action, getattr(a, "unit", None)
        if act == "next":
            raise lib.DigaError(f"the runner hands out units: this run's is {run['unit'] or k} (its brief is your prompt; "
                                 f"`dig-a harness brief {run['slug']} {run['unit']}` prints it again)")
        if act == "improve" and k != "step":
            raise lib.DigaError(f"`harness improve` is the book's step: a step run does it (dig-a harness run {run['slug']} --step)")
        if act in ("done", "release", "refresh") and (unit != run["unit"] or (act == "refresh" or getattr(a, "refresh", False)) != (k == "refresh")):
            raise lib.DigaError(f"run {run['id']} is the {k} of {run['unit'] or run['slug']}: `harness {act}` of "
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
                except lib.DigaError:
                    continue
                el_ = ref.element if ref is not None else None
                if ref is not None and not el_ and a.cmd == "read":       # `read BOOK/pM --as PART` makes the element pM/PART
                    el_ = getattr(a, "name", None)
                if ref is not None and ref.page in bad and not (el_ and (ref.page, el_) in mine):
                    still.add(ref.page)
            bad = sorted(still)
        if bad:
            raise lib.DigaError(f"pdf {', '.join(map(str, bad))} is not a page of unit {run['unit']} "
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
                raise lib.DigaError("--as-maintainer needs a reason: --as-maintainer \"why\"")
            why, i = argv[i + 1], i + 2
            continue
        if t.startswith("--as-maintainer="):
            why = t.split("=", 1)[1]
            i += 1
            continue
        out.append(t)
        i += 1
    if why is not None and len(why.strip()) < 3:
        raise lib.DigaError("--as-maintainer needs a reason (a few words), recorded in library/runs/maintainer.jsonl")
    return out, why
