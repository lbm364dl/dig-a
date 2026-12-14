from __future__ import annotations

import re

PERSON, AGENT, NOBODY = "person", "agent", "nobody"

GROUPS = {
    "open": (PERSON, "a doubt nobody has settled, with no figure to use"),
    "untold": (PERSON, "an agent looked and could not tell the figure: there is no figure to use"),
    "overruled": (PERSON, "an agent changed a figure the readings agreed on and no sum decides between them"),
    "low": (PERSON, "a reviewer answered it but was not sure"),
    "line": (PERSON, "a printed line no table or text holds: an agent looked and could not settle it"),
    "answered": (PERSON, "an agent answered the comment: read the answer, then close it or reply"),
    "saved": (PERSON, "a comment saved and not sent to agents: send it or close it"),
    "approval": (PERSON, "a comment sent, waiting for the maintainer's OK before an agent takes it"),
    "unit": (AGENT, "the page's unit is not accepted yet: its agent works the page first"),
    "first-look": (AGENT, "no agent has looked at it yet"),
    "place": (AGENT, "waits for another place of the book to be read, which would settle it"),
    "agent-settles": (AGENT, "the agent's own decision settles it: an agent records it as settled"),
    "comment-agent": (AGENT, "a comment an agent is to answer"),
    "mark-unlooked": (AGENT, "a mark nobody has looked for the explanation of"),
    "placement": (AGENT, "boxes for the agents who place them"),
    "unproved": (PERSON, "an agent's working value: confirm or change"),
    "misprint-unchecked": (NOBODY, "a misprint an agent states in words: no evidence dig-a checks"),
    "misprint": (NOBODY, "the book prints it wrong, shown by evidence dig-a checked; kept as printed"),
    "print-note": (NOBODY, "a note on where the print disagrees with itself"),
    "in-print": (NOBODY, "a sum the print itself gets wrong, noted on the print"),
    "mark-not-found": (NOBODY, "a mark whose explanation is not in this copy of the book"),
    "restored": (NOBODY, "restored from evidence dig-a checked, or by a reviewer's reading of the print"),
    "limit": (NOBODY, "lost from the scan, stated once as a limit of the source"),
    "decided": (NOBODY, "a person decided it in the viewer"),
    "backed": (NOBODY, "the OCR reads it otherwise and something backs the figure"),
    "left-out": (NOBODY, "the book's method leaves this page's unheld lines out"),
}

AGENT_STATES = ("waiting", "working", "coordinator", "sent")
CONFIRM = ("unproved",)
PERSON_STATES = {"answered": "answered", "saved": "saved", "open": "saved", "approval": "approval"}


def _say(group: str, why: str | None = None) -> dict:
    to, means = GROUPS[group]
    return {"waits_on": to, "group": group, "waits_why": _short(why) if why else means}


def _short(s, n: int = 240) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1].rsplit(" ", 1)[0] + "…"


def no_figure(v) -> bool:
    return v is None or str(v).strip() == "" or "?" in str(v)


def of(kind: str, issue: dict | None = None, *, value=None, use=None, decided: bool | None = None, decision: str | None = None,
       restored: bool = False, limit: bool = False, done: bool = False, in_print: bool = False, route: str | None = None,
       route_why: str | None = None, settles_itself: bool = False, checked: str | None = None, comment_state: str | None = None,
       informed: bool = False, for_agent: bool = False, mark_state: str | None = None, left_out: bool = False,
       done_why: str | None = None, untold: str | None = None) -> dict:
    i = issue or {}
    if restored or kind == "restored":
        return _say("restored")
    if limit:
        return _say("limit")
    if done:
        return _say("decided", done_why)
    if in_print:
        return _say("in-print")
    if kind == "comment":
        if comment_state == "closed":
            return _say("decided", "closed")
        if comment_state in AGENT_STATES:
            return _say("comment-agent", {"coordinator": "a run on it needs the coordinator"}.get(comment_state))
        return _say(PERSON_STATES.get(comment_state or "saved", "saved"))
    if kind == "pnote":
        return _say("print-note")
    if kind == "misprint":
        if checked:
            return _say("misprint", f"the book prints it wrong: {checked}; kept as printed")
        return _say("misprint-unchecked")
    if kind == "unexplained":
        return _say("mark-not-found") if mark_state == "not-found" else _say("mark-unlooked")
    if kind == "placement":
        return _say("placement")
    if kind == "figure":
        if informed and for_agent:
            return _say("first-look", route_why)
        if informed:
            return _say("backed")
        return _say("first-look", route_why)
    if kind in ("line", "unclaimed"):
        if left_out:
            return _say("left-out")
        if untold:
            return _say("line", f"an agent looked at the print and could not settle it: {untold}")
        return _say("first-look", route_why or "an agent answers it first: at hand-in, or in its unit's refresh (dig-a looked)")
    if route == AGENT:
        return _say("first-look", route_why)
    if i.get("waits_on"):
        return _say("place", "waits for " + ", ".join(str(w.get("ref") or "") for w in i["waits_on"]) + " to be read: an agent "
                    "settles it from there")
    if str(i.get("confidence") or "").lower() == "low":
        return _say("low")
    if settles_itself:
        return _say("agent-settles")
    if str(i.get("found_by") or "") == "disagreement:overruled":
        return _say("overruled")
    if decided is None:
        decided = bool(i.get("decision")) or i.get("use") is not None
    if not decided:
        return _say("open")
    working = use if use is not None else i.get("use") if i.get("use") is not None else value
    said = {"working": None if working is None else str(working), "working_why": _short(decision) if decision else None}
    if no_figure(working):
        held = f" (it holds {working})" if working not in (None, "") and str(working).strip() else ""
        return {**_say("untold", f"an agent looked and could not tell the figure{held}: a person who can read the print settles it"), **said}
    return {**_say("unproved", f"an agent's working value {working}, with its reason; the print does not prove it: confirm or change it"),
            **said}


def issue_of(st: dict, e: dict) -> dict:
    k = e["kind"]
    if k in ("doubt", "misprint", "line"):
        return st["issues"].get(e.get("id")) or {}
    if k == "held":
        sg = st["suggestions"].get((e.get("row"), e.get("col"))) or {}
        return {**(st["issues"].get(sg.get("issue")) or {}), "decision": sg.get("text"), "use": sg.get("value")}
    return {}


def of_entry(e: dict, i: dict, *, settles_itself: bool = False, checked: str | None = None) -> dict:
    k = e["kind"]
    held = k == "held"
    return of(k, i, value=e.get("held_now") if k == "doubt" else e.get("value"), use=e.get("use"),
              decided=(i.get("use") is not None or bool(i.get("decision"))) if held else None,
              decision=e.get("decision") if k == "doubt" else (_short(i.get("decision"), 200) if held and i.get("decision") else None),
              restored=bool(e.get("restored")), limit=bool(e.get("limit")), done=bool(e.get("done")),
              route=AGENT if e.get("for_agent") else None, route_why=e.get("waits_why"), settles_itself=settles_itself,
              checked=checked, informed=bool(e.get("informed")), for_agent=bool(e.get("for_agent")),
              comment_state=e.get("state") if k == "comment" else None, done_why=e.get("untold_why"))


def misprint_checked(el, st: dict, i: dict) -> str | None:
    from . import facts, lib, settles
    fb = str(i.get("found_by") or "")
    if fb.startswith("check:") and fb != "check:unclaimed":
        return "dig-a's own check of the table's arithmetic found it"
    r, c = i.get("row"), i.get("col")
    for s in i.get("settles") or []:
        try:
            if r and c and i.get("use") is not None and settles.holds(el, st, r, c, str(i["use"]), s):
                return settles.say(s)
        except (lib.DigaError, KeyError, ValueError, TypeError, ArithmeticError):
            continue
    try:
        fact = facts.recheck(el, st, i.get("fact"), r, c)
    except (lib.DigaError, KeyError, ValueError, TypeError, ArithmeticError):
        fact = None
    for e in (fact or {}).get("evidence") or []:
        if e.get("kind") == "relation" and e.get("holds_now"):
            return f"the relation {e.get('expr')} holds, checked on the cells as they are"
        if e.get("kind") == "same" and e.get("holds"):
            return f"printed so at {e.get('cell')}"
    return None


def work(e: dict) -> bool:
    return e.get("waits_on") == PERSON and e.get("group") not in CONFIRM


def confirm(e: dict) -> bool:
    return e.get("waits_on") == PERSON and e.get("group") in CONFIRM


def count(entries: list[dict]) -> dict:
    out = {PERSON: 0, AGENT: 0, NOBODY: 0}
    for e in entries:
        if e.get("waits_on") in out:
            out[e["waits_on"]] += 1
    return out


def groups(entries: list[dict]) -> dict:
    out: dict = {}
    for e in entries:
        g = e.get("group")
        if not g:
            continue
        to, means = GROUPS[g]
        x = out.setdefault(g, {"waits_on": to, "means": means, "n": 0, "keys": []})
        x["n"] += 1
        if e.get("key"):
            x["keys"].append(e["key"])
    return out


def unworked(e: dict, unit: tuple | None) -> dict:
    if not unit or e.get("waits_on") != PERSON or e.get("kind") == "comment":
        return {}
    uid, state = unit
    how = "is being worked on" if state == "claimed" else "has not been worked yet"
    return _say("unit", f"the page's unit {uid} {how}: its agent works the page first")
