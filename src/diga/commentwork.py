"""The comments worker and what a comment's state is (R63).

A reviewer's "send to agents" in the viewer queues a comment (a `send` event in the book's comments.jsonl). The worker
(`dig-a comments --work`, or the viewer started with `--agents`) looks every few seconds: for each book with queued comments and no
run going, it starts `dig-a harness run SLUG --comments` (runner.run_comments: one agent on every comment queued for that book). Books
run side by side; one run per book at a time. No rate or spend limit. A run that fails or is not accepted marks the comments it left
unanswered "needs the coordinator" (runner.mark_needs_coordinator): the worker never takes them again until someone sends them again.

R127: an answer whose reach is the book (or the project) queues the book's step (or a project step) (reachsteps.py); the same worker
starts it when the book is free, unless [comments] auto_steps in harness-run.toml says otherwise.

The worker writes a heartbeat (library/runs/.comments-worker.json) so the viewer can say whether anything will pick a comment up.

A comment's state, built from the records that exist (comments.jsonl, runs/<slug>/*/run.json, the complaints ledger, harness-log,
project-log), never stored on its own:
  saved        not sent to agents
  approval     sent from the online viewer by a reviewer whose sends wait for the maintainer's OK (R37)
  waiting      queued for an agent (and whether a worker is running)
  working      a comments run has it (run id, since when)
  answered     the answer and who gave it; with its reach, and for a book or project reach the step it waits for, or the one that took it
  coordinator  a comments run failed on it once: why, which run
  closed       closed with no answer
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import lib

HEARTBEAT = ".comments-worker.json"


# ---- the heartbeat ------------------------------------------------------------------------------------------------------------------

def heartbeat_path() -> Path:
    from . import runner
    return runner.runs_root() / HEARTBEAT


def beat(every: float, where: str, running: dict) -> None:
    p = heartbeat_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{HEARTBEAT}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "at": time.time(), "at_iso": lib.now(), "every": every,
                               "where": where, "running": running}), encoding="utf-8")
    tmp.replace(p)


def worker_status() -> dict:
    """{"alive": bool, "since"/"at", "where", "running": {slug: run}}: alive when its last beat is recent and (on this computer) its process lives."""
    try:
        d = json.loads(heartbeat_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"alive": False}
    age = time.time() - float(d.get("at") or 0)
    alive = age < 3 * float(d.get("every") or 5) + 10
    if alive and d.get("host") == socket.gethostname():
        try:
            alive = lib._alive(int(d["pid"]))
        except (TypeError, ValueError, KeyError, OverflowError):
            alive = False
    return {"alive": alive, "at": d.get("at_iso"), "age_s": round(age), "where": d.get("where"), "running": d.get("running") or {}}


def stop_beat() -> None:
    """The worker stopped: no heartbeat left behind (a stale one would also read as not alive, after a few seconds)."""
    try:
        d = json.loads(heartbeat_path().read_text(encoding="utf-8"))
        if d.get("pid") == os.getpid():
            heartbeat_path().unlink()
    except (OSError, ValueError):
        pass


# ---- the worker -----------------------------------------------------------------------------------------------------------------------

def _spawn(args: list[str], folder: str):
    """`dig-a ARGS` in its own process and session, so it outlives a restart of the viewer that started it. Returns the Popen."""
    from . import runner
    log = runner.runs_root() / folder / ".comments-worker.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    out = open(log, "a", encoding="utf-8")
    out.write(f"\n== {lib.now()} dig-a {' '.join(args)}\n")
    out.flush()
    env = {k: v for k, v in os.environ.items() if k not in ("DIGA_RUN", "DIGA_MAINTAINER")}
    return subprocess.Popen([sys.executable, "-m", "diga", *args], stdout=out, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, cwd=str(runner.REPO), start_new_session=True)


def start_subprocess(slug: str):
    """The default way to start a book's comments run: `dig-a harness run SLUG --comments`."""
    return _spawn(["harness", "run", slug, "--comments"], slug)


def start_step(slug: str | None):
    """R127: the default way to start a queued step: the book's (`dig-a harness run SLUG --step`) or, slug None, a project step
    (`dig-a project run`)."""
    return _spawn(["harness", "run", slug, "--step"], slug) if slug else _spawn(["project", "run"], "_project")


class Worker:
    """One loop over every book: start a comments run for each book with comments queued for an agent and no run going; then (R127) the
    steps answered comments queued: a book's step when the book is free, a project step when none is going.

    `starter(slug)` starts a run and returns something with `poll()` (None while it runs), as subprocess.Popen; tests inject one;
    `step_starter(slug | None)` the same for a queued step."""

    def __init__(self, starter=None, every: float | None = None, say=print, where: str = "dig-a comments --work", step_starter=None):
        from . import runner
        cfg = runner.config()
        self.cfg = cfg
        self.every = float(every if every is not None else cfg.get("comments", {}).get("every_seconds", 5))
        self.starter = starter or start_subprocess
        self.step_starter = step_starter or start_step
        self.say, self.where = say, where
        self.running: dict = {}           # slug -> (handle, started)
        self.steps: dict = {}             # slug (None: the project) -> (handle, started, item ids)
        self.stopped = threading.Event()

    def books_waiting(self) -> dict:
        """{slug: [comment ids]} queued for an agent and allowed to start one by themselves (R37)."""
        from . import runner, viewer
        out: dict = {}
        for c in viewer.queued():
            if runner.auto_send(c, self.cfg):
                out.setdefault(c["slug"], []).append(c["id"])
        return out

    def tick(self) -> list[str]:
        """One look: returns the books a run was started for."""
        from . import runner
        for slug, (hd, _, ids) in list(self.running.items()):
            rc = hd.poll()
            if rc is None:
                continue
            del self.running[slug]
            if rc not in (0, 3, 4, 5):     # the run process itself broke (3 and 4 mark their comments; 5: locked, taken next time)
                from . import viewer
                left = [c["id"] for c in viewer.queued(slug) if c["id"] in ids]
                if left:
                    runner.mark_needs_coordinator(slug, left, None, f"the comments run process ended with exit {rc} "
                                                                    f"(library/runs/{slug}/.comments-worker.log)")
                    self.say(f"{slug}: the comments run ended with exit {rc}; {', '.join(left)} need the coordinator")
        started = []
        waiting = self.books_waiting()
        for slug, ids in waiting.items():
            if slug in self.running or runner.book_busy(slug):
                continue                   # one run per book: what is sent meanwhile waits for the next
            try:
                self.running[slug] = (self.starter(slug), lib.now(), ids)
            except Exception as e:      # noqa: BLE001  (could not even start: said on the comments, never tried again by itself)
                runner.mark_needs_coordinator(slug, ids, None, f"the worker could not start a run: {type(e).__name__}: {e}")
                self.say(f"{slug}: could not start a comments run ({e}); {', '.join(ids)} need the coordinator")
                continue
            started.append(slug)
            self.say(f"{lib.now()[:19]} {slug}: comments run started for {', '.join(ids)}")
        try:
            self.tick_steps(waiting)
        except Exception as e:      # noqa: BLE001  (a queued step never stops the comments)
            self.say(f"comments worker, queued steps: {type(e).__name__}: {e}")
        beat(self.every, self.where, {**{s: t for s, (_, t, _i) in self.running.items()},
                                      **{f"{s or '_project'} step": t for s, (_, t, _i) in self.steps.items()}})
        return started

    def tick_steps(self, waiting: dict | None = None) -> list:
        """R127: start the steps answered comments queued. A book's step when the book is free (no run on it, no comments of it waiting
        or being worked, its step not refused: plan not done, a project step due first); a project step when none is going. Returns
        what was started (slugs; None for the project)."""
        from . import reachsteps as RS, runner
        waiting = self.books_waiting() if waiting is None else waiting
        for key, (hd, _, ids) in list(self.steps.items()):
            rc = hd.poll()
            if rc is None:
                continue
            del self.steps[key]
            left = [it["item"] for it in RS.pending(key) if it["item"] in ids]
            if left and rc != 5:        # the process ended and no run took them (it could not start): not started again by itself
                RS.unstarted(key, left, f"the step's process ended with exit {rc} before a run took them "
                                        f"(library/runs/{key or '_project'}/.comments-worker.log)")
                self.say(f"{key or 'project'}: the queued step did not start (exit {rc}); {', '.join(left)} need the coordinator")
        auto = RS.auto_steps(self.cfg)
        started = []
        if "book" in auto:
            for slug in RS.books_pending():
                if slug in self.steps or slug in self.running or slug in waiting or runner.book_busy(slug) or RS.blocked(slug):
                    continue
                ids = [it["item"] for it in RS.pending(slug)]
                started += self._start_step(slug, ids)
        if "project" in auto and None not in self.steps and not runner.locked(None, "project"):
            ids = [it["item"] for it in RS.pending(None)]
            if ids:
                started += self._start_step(None, ids)
        return started

    def _start_step(self, key, ids) -> list:
        from . import reachsteps as RS
        try:
            self.steps[key] = (self.step_starter(key), lib.now(), ids)
        except Exception as e:      # noqa: BLE001  (could not even start: said on the items, never tried again by itself)
            RS.unstarted(key, ids, f"the worker could not start the step: {type(e).__name__}: {e}")
            self.say(f"{key or 'project'}: could not start the queued step ({e}); {', '.join(ids)} need the coordinator")
            return []
        self.say(f"{lib.now()[:19]} {key or 'project'}: {'book' if key else 'project'} step started for {', '.join(ids)} (queued by answered comments)")
        return [key]

    def loop(self, ticks: int | None = None) -> None:
        n = 0
        try:
            while not self.stopped.is_set() and (ticks is None or n < ticks):
                try:
                    self.tick()
                except Exception as e:      # noqa: BLE001  (a bad look never stops the worker)
                    self.say(f"comments worker: {type(e).__name__}: {e}")
                n += 1
                if ticks is None or n < ticks:
                    self.stopped.wait(self.every)
        finally:
            stop_beat()


def start_thread(say=print, where: str = "dig-a viewer --agents") -> Worker:
    """The viewer's --agents: the same loop in a thread of the viewer."""
    w = Worker(say=say, where=where)
    threading.Thread(target=w.loop, name="comments-worker", daemon=True).start()
    return w


# ---- a comment's state ------------------------------------------------------------------------------------------------------------------

def _working(slug: str) -> dict:
    """{comment id: run} for the comments runs of the book going now."""
    from . import runner
    out = {}
    for p in sorted((runner.runs_root() / slug).glob("*/run.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if r.get("kind") != "comments" or r.get("status") != "running" or not runner._alive(r.get("pid")):
            continue
        for cid in r.get("comments") or []:
            out[cid] = r
    return out


def _step_of(slug: str, comp: dict) -> dict | None:
    """The step (or run) that closed a complaint: {kind, run, at, what, how}; None while it is open."""
    from . import harness as H, runner
    if comp.get("status") not in ("fixed", "rejected"):
        return None
    rid = comp.get("closed_run")
    run = runner.find_run(rid) if rid else None
    out = {"status": comp["status"], "at": comp.get("closed_at"), "by": comp.get("closed_by"), "how": comp.get("how"), "run": rid,
           "kind": (run or {}).get("kind")}
    if run and run.get("kind") == "step":
        ev = next((e for e in reversed(H.events(slug)) if e.get("event") == "improved" and e.get("run") == rid), None)
        if ev:
            out["what"] = ev.get("what")
    elif run and run.get("kind") == "project":
        ev = next((e for e in reversed(H.project_events()) if e.get("event") == "project_improved" and e.get("run") == rid), None)
        if ev:
            out["what"] = ev.get("what")
    return out


def chain(slug: str, cid: str, complaints: dict | None = None) -> dict:
    """What an answered comment set off: its reach, its complaints and where each stands, and what it waits for."""
    from . import harness as H
    cause = H.comment_cause(slug, cid) or {}
    r = H.comment_reach(slug, cid, cause)
    cs = complaints if complaints is not None else H.complaints(slug)
    comps = []
    for x in cause.get("complaint") or []:
        c = cs.get(x)
        if c:
            comps.append({"id": x, "status": c["status"], "scope": c.get("scope"),
                          "step": _step_of(slug, c)})
    reach = r.get("reach")
    still = [c for c in comps if c["status"] in ("open", H.AWAITING)]
    out = {"reach": reach, "reach_how": r.get("how"), "elsewhere": r.get("elsewhere"), "complaints": comps,
           "no_error": cause.get("no_error"), "waits_for": None, "taken_by": None}
    try:                       # R127: the step the reach queued, and where it stands
        from . import reachsteps as RS
        it = RS.item_of(slug, cid)
    except Exception:          # noqa: BLE001
        it = None
    if it and it["reach"] == reach and (still or not comps) and (it["state"] != "done" or not comps):
        out["step"] = {k: it.get(k) for k in ("state", "run", "why", "at")}
        out["waits_for"] = None if it["state"] in ("dropped", "done") else f"{reach} step"
        if it["state"] == "done":
            out["taken_by"] = [{"kind": "step" if reach == "book" else "project", "run": it.get("run")}]
        n = r.get("elsewhere")
        where = ("points at dig-a itself" if reach == "project" else
                 f"the same holds on {n} other page{'s' if n != 1 else ''} of this book" if n is not None else "the same holds on other pages of this book")
        out["text"] = f"{where}: " + RS._state_text(it, slug)
        return out
    if reach == "book":
        n = r.get("elsewhere")
        where = f"the same holds on {n} other page{'s' if n != 1 else ''} of this book" if n is not None else "the same holds on other pages of this book"
        if still:
            out["waits_for"] = "book step"
            out["text"] = f"{where}: waiting for the book's next improvement step"
        elif comps:
            out["text"] = f"{where}: " + _taken_text(comps)
            out["taken_by"] = [c["step"] for c in comps if c["step"]]
        else:
            out["text"] = where
    elif reach == "project":
        if any(c["status"] == H.AWAITING for c in comps):
            out["waits_for"] = "refresh"
            out["text"] = "points at dig-a itself: fixed there, waiting for this book's pages to be brought up to date"
        elif still:
            out["waits_for"] = "project step"
            out["text"] = "points at dig-a itself: waiting for a project step"
        elif comps:
            out["text"] = "points at dig-a itself: " + _taken_text(comps)
            out["taken_by"] = [c["step"] for c in comps if c["step"]]
        else:
            out["text"] = "points at dig-a itself"
    elif reach in ("cell", "table"):
        out["text"] = f"done on this {reach}"
    return out


def _taken_text(comps: list[dict]) -> str:
    parts = []
    for c in comps:
        s = c.get("step") or {}
        if c["status"] == "rejected":
            parts.append("judged not a problem" + (f" ({s.get('how')})" if s.get("how") else ""))
            continue
        who = {"step": "taken by the book's improvement step", "project": "taken by a project step"}.get(
            s.get("kind"), f"fixed by run {s['run']}" if s.get("run") else "fixed")
        when = str(s.get("at") or "")[:10]
        what = s.get("how") or s.get("what")
        parts.append(who + (f" on {when}" if when else "") + (f": {what}" if what else ""))
    return "; ".join(parts)


def state(c: dict, working: dict, worker: dict, cfg: dict, slug: str, complaints: dict | None = None) -> dict:
    """One comment's state (module docstring), with the words the viewer shows."""
    from . import runner
    answers = [a for a in c.get("answers") or [] if a.get("event") in ("answer", "close")]
    last = answers[-1] if answers else None
    needs = c.get("needs")
    if needs and c["open"] and not (last and str(last.get("at") or "") >= str(needs.get("at") or "")):
        return {"kind": "coordinator", "run": needs.get("run"), "why": needs.get("why"), "at": needs.get("at"),
                "text": "needs the coordinator: " + (needs.get("why") or "a run on it failed")}
    if c["id"] in working:
        r = working[c["id"]]
        return {"kind": "working", "run": r["id"], "since": r.get("started"),
                "text": f"being worked on by an agent (run {r['id']}, since {str(r.get('started'))[11:16]})"}
    if c.get("queued"):
        if not runner.auto_send(c, cfg):
            return {"kind": "approval", "sent": c.get("sent"), "sent_by": c.get("sent_by"),
                    "text": f"sent by {c.get('sent_by')}: waiting for the maintainer's OK before an agent takes it"}
        st = {"kind": "waiting", "sent": c.get("sent"), "worker": bool(worker.get("alive")),
              "text": "waiting for an agent" + ("" if worker.get("alive") else ": no agent worker is running, so nothing will pick it up yet")}
        return st
    if last:
        out = {"kind": "answered", "by": last.get("by"), "at": last.get("at"), "answer": last.get("text"), "closed": not c["open"]}
        try:
            out["chain"] = chain(slug, c["id"], complaints)
        except Exception:          # noqa: BLE001  (a chain never hides the answer)
            out["chain"] = None
        out["text"] = f"answered by {last.get('by')}" + (f"; {out['chain']['text']}" if out.get("chain") and out["chain"].get("text") else "")
        return out
    if not c["open"]:
        return {"kind": "closed", "text": "closed"}
    return {"kind": "saved", "text": "saved, not sent to agents"}


def with_states(slug: str, cs: list[dict]) -> list[dict]:
    """The comments, each with `state` (the comments API, `comments --queued --json`)."""
    from . import harness as H, runner
    if not cs:
        return cs
    working, worker, cfg = _working(slug), worker_status(), runner.config()
    try:
        comps = H.complaints(slug)
    except Exception:          # noqa: BLE001
        comps = {}
    for c in cs:
        c["state"] = state(c, working, worker, cfg, slug, comps)
    return cs
