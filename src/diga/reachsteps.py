"""R127: what a comment's reach leaves to the whole book (or to dig-a) is queued as a step, and the step starts by itself.

Before, a comments run that answered a comment with reach "book" (or "project", R44) only recorded it: `harness status` showed BOOK
REACH and someone had to remember to start the book's step (tabgencom-fr-1928-p1 c018, run 20261124T145006-comments-496b: braces,
reach book, "not fixed, for the book's step"; no step followed). Now an answered comment whose reach is the book queues the book's
step, and one whose reach is the project queues a project step. The comments worker (`dig-a comments --work`, `dig-a viewer --agents`)
starts it when the book is free (no run on it, no comments waiting for it, its plan done, no project step due first); one step takes
every item queued for its book (a project step every project item). A step started by hand (`harness run SLUG --step`,
`project run`) takes them too.

Records (appended, never edited by hand; a book's in its harness-log.jsonl, the project's in project-log.jsonl):
  {"event": "step_queued", "item": "cNNN" (book) | "SLUG/cNNN" (project), "slug", "comment", "reach", "elsewhere", "from_run", "at", "by"}
  {"event": "step_taken", "items": [...], "run": RID, "at"}          the run that took them, written under its lock
  {"event": "step_unstarted", "items": [...], "why", "at", "by"}     the worker could not start a run for them
  {"event": "step_requeued", "items": [...], "at", "by"}             queued again (`dig-a comments SLUG --queue-step cNNN`)
One item per comment: answering it again (the step's own agent does) never queues it twice; after a failed step only a person queues
it again.

An item's state is derived, never stored: queued | running (its run) | done (its run accepted) | failed (its run's why: needs the
coordinator, not started again by itself) | dropped (the comment's reach is no longer the book or the project).

Turning the automatic start off (the items are still queued, shown and taken by a step started by hand): library/harness-run.toml
  [comments]
  auto_steps = []            # or ["book"]: book steps only (a project step runs on Opus)
"""
from __future__ import annotations

from pathlib import Path

from . import lib

REACHES = ("book", "project")
EVENTS = ("step_queued", "step_taken", "step_unstarted", "step_requeued")
NOTE_REPORT = 1500         # how much of the comments run's report goes into the step's note


class _Dup(Exception):
    pass


def _log(slug: str | None) -> Path:
    from . import harness as H
    return H.log_path(slug) if slug else H.project_log()


_CACHE: dict = {}


def _events(slug: str | None) -> list[dict]:
    """The queue's events of a book (or of the project), read again only when the log changed (the worker looks every few seconds)."""
    p = _log(slug)
    try:
        s = p.stat()
    except OSError:
        return []
    key = str(p)
    sig = (s.st_mtime_ns, s.st_size)
    hit = _CACHE.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    evs = [e for e in lib.read_jsonl(p) if e.get("event") in EVENTS]
    _CACHE[key] = (sig, evs)
    return evs


def item_id(slug: str, cid: str, reach: str) -> str:
    return cid if reach == "book" else f"{slug}/{cid}"


def auto_steps(cfg: dict | None = None) -> list[str]:
    """Which queued steps the comments worker starts by itself: [comments] auto_steps, both by default."""
    from . import runner
    v = (cfg or runner.config()).get("comments", {}).get("auto_steps", list(REACHES))
    return [x for x in (v or []) if x in REACHES]


# ---- queueing ---------------------------------------------------------------------------------------------------------------------

def wants_step(slug: str, cid: str) -> dict | None:
    """The comment's reach when it leaves work to a step ({"reach", "elsewhere"}), else None. A book reach counted as holding on no
    other page leaves nothing."""
    from . import harness as H
    r = H.comment_reach(slug, cid)
    if r.get("reach") not in REACHES:
        return None
    if r["reach"] == "book" and r.get("elsewhere") == 0:
        return None
    return {"reach": r["reach"], "elsewhere": r.get("elsewhere")}


def queue(slug: str, cid: str, reach: str, *, elsewhere: int | None = None, from_run: str | None = None, by: str | None = None,
          again: bool = False) -> dict | None:
    """Queue the step a comment's reach leaves; None when the comment has an item already (`again`: queue a failed or dropped one
    again; one still queued or running is never doubled)."""
    if reach not in REACHES:
        raise lib.DigaError(f"a step is queued for a reach of book or project, not {reach}")
    iid = item_id(slug, cid, reach)
    where = None if reach == "project" else slug
    cur = items(where, with_reach=again).get(iid)
    if cur and (not again or cur["state"] in ("queued", "running")):
        return None
    if cur:
        rec = {"event": "step_requeued", "items": [iid], "at": lib.now(), "by": by or "dig-a"}
    else:
        rec = {"event": "step_queued", "item": iid, "slug": slug, "comment": cid, "reach": reach,
               **({"elsewhere": elsewhere} if elsewhere is not None else {}), **({"from_run": from_run} if from_run else {}),
               "at": lib.now(), "by": by or "dig-a"}

    def make(existing):
        if not cur and any(e.get("event") == "step_queued" and e.get("item") == iid for e in existing):
            raise _Dup()
        return rec
    try:
        return lib.append_jsonl(_log(where), make)
    except _Dup:
        return None


def after_answer(slug: str, cid: str, by: str | None = None) -> dict | None:
    """An answer or a cause just recorded: queue the step its reach leaves, if any and not queued yet. Never raises."""
    import os
    try:
        w = wants_step(slug, cid)
        if not w:
            return None
        return queue(slug, cid, w["reach"], elsewhere=w.get("elsewhere"), from_run=os.environ.get("DIGA_RUN"), by=by)
    except Exception:          # noqa: BLE001  (queueing never fails an answer; the run's end sweeps again)
        return None


def sweep(slug: str, cids: list[str], run_id: str | None = None) -> list[dict]:
    """At the end of a comments run: queue the step each of its comments' reach leaves (also a project reach inferred from a complaint
    scoped to dig-a, which records no reach of its own)."""
    out = []
    for cid in cids:
        try:
            w = wants_step(slug, cid)
            if w:
                q = queue(slug, cid, w["reach"], elsewhere=w.get("elsewhere"), from_run=run_id, by="dig-a (end of the comments run)")
                if q:
                    out.append(q)
        except Exception:          # noqa: BLE001
            continue
    return out


# ---- where the items stand ----------------------------------------------------------------------------------------------------------

def _run_state(rid: str) -> tuple[str, str | None]:
    from . import runner
    r = runner.find_run(rid)
    if not r:
        return "failed", f"run {rid} left no record"
    if r.get("status") == "running":
        return ("running", None) if runner._alive(r.get("pid")) else ("failed", f"run {rid} stopped without ending (its runner is gone)")
    if r.get("status") == "prepared":
        return "running", None
    if r.get("exit") == 0:
        return "done", r.get("why")
    return "failed", f"run {rid} ended with exit {r.get('exit')}: {r.get('why')}"


def items(slug: str | None, with_reach: bool = True) -> dict:
    """{item id: {item, slug, comment, reach, elsewhere, from_run, at, state, run, why}} of a book (or, slug None, of the project)."""
    out: dict = {}
    for e in _events(slug):
        k = e["event"]
        if k == "step_queued":
            out[e["item"]] = {**{x: e.get(x) for x in ("item", "slug", "comment", "reach", "elsewhere", "from_run", "at", "by")},
                              "state": "queued", "run": None, "why": None}
        elif k == "step_taken":
            for i in e.get("items") or []:
                if i in out:
                    out[i].update(state="taken", run=e.get("run"), taken_at=e.get("at"))
        elif k == "step_unstarted":
            for i in e.get("items") or []:
                if i in out:
                    out[i].update(state="failed", run=None, why=e.get("why"))
        elif k == "step_requeued":
            for i in e.get("items") or []:
                if i in out:
                    out[i].update(state="queued", run=None, why=None, at=e.get("at"))
    for it in out.values():
        if it["state"] == "taken":
            it["state"], it["why"] = _run_state(it["run"])
    if with_reach:
        from . import harness as H
        for it in out.values():
            if it["state"] == "queued":
                try:
                    r = H.comment_reach(it["slug"], it["comment"])
                except Exception:          # noqa: BLE001
                    continue
                if r.get("reach") != it["reach"]:
                    it.update(state="dropped", why=f"the comment's reach is {r.get('reach') or 'not given'} now")
                elif r.get("elsewhere") is not None:
                    it["elsewhere"] = r["elsewhere"]          # counted since it was queued
                    if it["reach"] == "book" and r["elsewhere"] == 0:
                        it.update(state="dropped", why="the same holds on no other page of the book")
    return out


def item_of(slug: str, cid: str) -> dict | None:
    """The step item of a comment (its book's, else the project's), or None."""
    for where in (slug, None):
        it = items(where).get(item_id(slug, cid, "book" if where else "project"))
        if it:
            return it
    return None


def pending(slug: str | None) -> list[dict]:
    """The items a step of this book (slug None: a project step) takes now."""
    return [it for it in items(slug).values() if it["state"] == "queued"]


def books_pending() -> list[str]:
    from . import harness as H
    return [s for s in H.books() if any(e["event"] == "step_queued" for e in _events(s)) and pending(s)]


def take(slug: str | None, ids: list[str], run_id: str) -> None:
    if ids:
        lib.append_jsonl(_log(slug), lambda ex: {"event": "step_taken", "items": list(ids), "run": run_id, "at": lib.now()})


def unstarted(slug: str | None, ids: list[str], why: str, by: str = "dig-a comments worker") -> None:
    if ids:
        lib.append_jsonl(_log(slug), lambda ex: {"event": "step_unstarted", "items": list(ids), "why": str(why)[:600], "at": lib.now(), "by": by})


def blocked(slug: str) -> str | None:
    """Why the book's step cannot start now (its plan is not done, a project step is due first), or None."""
    from . import runner
    try:
        runner.choose(slug, None, step=True)
    except lib.DigaError as e:
        return str(e)
    return None


# ---- what the step is given ---------------------------------------------------------------------------------------------------------

def _report(rid: str | None) -> str | None:
    from . import runner
    r = runner.find_run(rid) if rid else None
    if not r:
        return None
    p = Path(r["dir"]) / "report.md"
    try:
        t = p.read_text().strip()
    except OSError:
        return None
    return t[:NOTE_REPORT] + (" …" if len(t) > NOTE_REPORT else "")


def note_lines(its: list[dict]) -> list[str]:
    """Each item as the step reads it: the reviewer's words, the answer, the reach, and what the run that answered it found."""
    from . import viewer
    out = []
    by_slug: dict = {}
    for it in its:
        if it["slug"] not in by_slug:
            try:
                by_slug[it["slug"]] = {c["id"]: c for c in viewer.comments(it["slug"])}
            except Exception:          # noqa: BLE001
                by_slug[it["slug"]] = {}
        c = by_slug[it["slug"]].get(it["comment"]) or {}
        ans = [a for a in c.get("answers") or [] if a.get("event") in ("answer", "close") and a.get("text")]
        where = f"{it['slug']} " if it["reach"] == "project" else ""
        out += [f"- {where}comment {it['comment']} (pdf {c.get('page')}, {c.get('ref') or c.get('target') or ''}), reach {it['reach']}"
                + (f", the same on {it['elsewhere']} other pages" if it.get("elsewhere") is not None else "") + ":",
                "  the reviewer: " + " ".join(str(c.get("text") or "").split())[:600]]
        if ans:
            out.append("  answered: " + " ".join(str(ans[-1]["text"]).split())[:600])
        rep = _report(it.get("from_run"))
        if rep:
            out.append(f"  what run {it['from_run']} found (its report):")
            out += ["    " + l for l in rep.splitlines() if l.strip()]
    return out


def step_part(slug: str, its: list[dict]) -> list[str]:
    """The step brief's part for the items it takes."""
    if not its:
        return []
    return ["", f"QUEUED FOR THIS STEP (R127): {len(its)} reviewer comment{'s' if len(its) != 1 else ''} whose cause holds across the book. "
            "The comments run fixed the comment's own page and left the rest of the book to this step. Find every other case "
            f"in the book (dig-a's searches; the count below is the answering run's, by text only), fix them or their cause (a rule in the "
            f"brief, a check), close each complaint (`dig-a complaints {slug} --fixed cNNN --how \"…\"`), and say per comment in your report "
            "what you changed and where. When the book's step was not otherwise due, this is the whole step: no reading trial is needed "
            "(`--no-reading-trial-because \"a step queued for comments that reach the book\"`)."] + note_lines(its)


def project_part(its: list[dict]) -> list[str]:
    if not its:
        return []
    return ["", f"QUEUED FOR THIS STEP (R127): {len(its)} reviewer comment{'s' if len(its) != 1 else ''} whose cause is dig-a itself "
            "(or a gap every book's older work shares). Take each with the ranked feedback: verify it, change dig-a with a test, close its "
            "complaint, and say per comment what changed."] + note_lines(its)


# ---- what is shown --------------------------------------------------------------------------------------------------------------------

def _state_text(it: dict, slug: str | None, blocked_why: str | None = None, cfg: dict | None = None) -> str:
    who = "the book's step" if it["reach"] == "book" else "a project step"
    st = it["state"]
    if st == "queued":
        auto = it["reach"] in auto_steps(cfg)
        if not auto:
            how = f"dig-a harness run {slug} --step" if it["reach"] == "book" else "dig-a project run"
            return f"queued for {who}; starting by itself is off ([comments] auto_steps): start it with `{how}`"
        try:
            from . import commentwork
            alive = commentwork.worker_status().get("alive")
        except Exception:          # noqa: BLE001
            alive = None
        when = "when the book is free" if it["reach"] == "book" else "when no project step is going"
        return (f"queued for {who}: it starts by itself {when}" + (f" (now: {blocked_why.split('. ')[0]})" if blocked_why else "")
                + ("" if alive else "; no comments worker is running, so nothing starts it yet (dig-a comments --work)"))
    if st == "running":
        return f"{who} is running (run {it['run']})"
    if st == "done":
        return f"taken by {who}: run {it['run']}"
    if st == "failed":
        again = f"dig-a comments {it['slug']} --queue-step {it['comment']}"
        return f"NEEDS THE COORDINATOR: {who} did not go through: {it.get('why')}; look at the run, then queue it again ({again})"
    return f"dropped: {it.get('why')}"


def status_lines(slug: str, done: int = 3) -> list[str]:
    """`harness status`: the book's queued steps, and the project items that came from this book. Done ones: the last `done`."""
    out = []
    bk = list(items(slug).values())
    pj = [it for it in items(None).values() if it["slug"] == slug]
    why = blocked(slug) if any(it["state"] == "queued" for it in bk) else None
    shown = [it for it in bk + pj if it["state"] != "done"] + [it for it in bk + pj if it["state"] == "done"][-done:]
    for it in shown:
        out.append(f"STEP {'QUEUED' if it['state'] == 'queued' else it['state'].upper()}: comment {it['comment']} (reach {it['reach']}, "
                   f"queued {str(it.get('at') or '')[:16]}" + (f" by run {it['from_run']}" if it.get("from_run") else "") + "): "
                   + _state_text(it, slug, why if it["reach"] == "book" else None))
    return out


def project_lines(done: int = 3) -> list[str]:
    its = list(items(None).values())
    shown = [it for it in its if it["state"] != "done"] + [it for it in its if it["state"] == "done"][-done:]
    return [f"STEP {'QUEUED' if it['state'] == 'queued' else it['state'].upper()}: {it['slug']} comment {it['comment']} (reach project, "
            f"queued {str(it.get('at') or '')[:16]}): " + _state_text(it, None) for it in shown]
