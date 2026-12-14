"""A book's own check that does not fit the page: the unit says where, the check sets those places aside, the book's step decides.

A book's check script (harness.toml [done] checks) is written for the shapes its book has shown so far; a page of a shape it has not
seen fails it although the record is true to the print. The unit records the misfit instead of working around it, and hand-in counts
the record.

The unit records a CLAIM on a cell or a line: what the print shows there, a look at a crop, and why the check is wrong about it
(`dig-a misfit REF/ROW[/COL] --seen … --crop DPI:WHAT --because …`). At hand-in and recheck dig-a gives every book check the open
claims on the unit's pages, as a JSON file named by $DIGA_MISFITS; a check that knows them sets a failure on a claimed place aside and
says so on a line `MISFIT REF what it would have failed` instead of failing (`misfits.aside` does both, for a Python check). dig-a
reads those lines and nothing else of the check's words:
  - the check exits 0 and every MISFIT line names a claimed place: the unit is accepted, its check PENDING on those claims;
  - a MISFIT line on a place no claim names, a claim no check set aside while every check passes (at hand-in: take it back), a
    check that fails: refused. While a check fails (one that does not read claims yet fails on every claimed place) the claims
    stand, for the book's step: hand-in never tells a unit to take back a claim on a place a check may still fail;
  - dig-a's own checks (sums, boxes, coverage, structure …) never read a claim: only the book's scripts do.
The book's step answers every claim of an accepted unit on the print (`--taught` once its check reads the shape, `--refused` where the
check was right; its hand-in waits for them). Then the claim is no longer given to the check, the recheck runs the script as it is:
a unit that passes is plainly accepted, one that fails is refused again, and its refresh list says why (refresh kind `misfit`).
A claim waits on an agent, never on a person: it is no doubt, and nothing of it is in "To check".

Records (appended, never edited by hand), the book's misfits.jsonl:
  {"event": "misfit", "id": "m001", "ref": "pN/EL/ROW[/COL]", "seen", "because", "crop": [{dpi, saw}], "run", "by", "at"}
  {"event": "misfit_answered", "id": "m001", "answer": "withdrawn" | "taught" | "refused", "how", "run", "by", "at"}
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from . import lib

ENV = "DIGA_MISFITS"
ANSWERS = ("withdrawn", "taught", "refused")
LINE = re.compile(r"^\s*MISFIT\s+(\S+)")


def path(slug: str):
    return lib.source_dir(slug) / "misfits.jsonl"


def place(ref: str) -> str:
    """'pN/EL/ROW[/COL]' of a reference given with or without its book ('slug/p201/table/r031/moy' -> 'p201/table/r031/moy')."""
    parts = str(ref).strip().strip("/").split("/")
    i = next((k for k, x in enumerate(parts) if re.fullmatch(r"p0*\d+", x)), None)
    if i is None:
        return str(ref).strip()
    parts = parts[i:]
    parts[0] = "p" + str(int(parts[0][1:]))
    return "/".join(parts)


def covers(claim: str, at: str) -> bool:
    """A claim on a line covers each cell of it; a claim on a cell covers that cell only."""
    c, a = place(claim), place(at)
    return a == c or (c.count("/") == 2 and a.startswith(c + "/"))


def page_of(ref: str) -> int | None:
    m = re.match(r"p(\d+)/", place(ref) + "/")
    return int(m.group(1)) if m else None


def claims(slug: str) -> dict:
    """{id: claim} with its state: 'open', or the answer ('withdrawn', 'taught', 'refused') with how and when."""
    out: dict = {}
    for e in lib.read_jsonl(path(slug)):
        if e.get("event") == "misfit":
            out[e["id"]] = {**e, "state": "open"}
        elif e.get("event") == "misfit_answered" and e.get("id") in out:
            out[e["id"]].update(state=e["answer"], how=e.get("how"), answered_by=e.get("by"), answered_at=e.get("at"),
                                answered_run=e.get("run"))
    return out


def open_on(slug: str, pages) -> list[dict]:
    pages = set(pages or [])
    return [c for c in claims(slug).values() if c["state"] == "open" and page_of(c["ref"]) in pages]


def record(slug: str, ref: str, seen: str, because: str, crop: list[dict], by: str, run: str | None) -> dict:
    where = place(ref)
    same = [c for c in claims(slug).values() if c["state"] == "open" and place(c["ref"]) == where]
    if same:
        raise lib.DigaError(f"{where} has an open claim already ({same[0]['id']}: {same[0]['because'][:80]}); take it back first "
                             f"(dig-a misfit {slug} --withdraw {same[0]['id']} --how \"…\") to say it again")

    def make(existing):
        n = 1 + max((int(e["id"][1:]) for e in existing if e.get("event") == "misfit"), default=0)
        return {"event": "misfit", "id": f"m{n:03d}", "ref": where, "seen": seen, "because": because, "crop": crop,
                "run": run, "by": by, "at": lib.now()}
    return lib.append_jsonl(path(slug), make)


def answer(slug: str, cid: str, answer_: str, how: str, by: str, run: str | None) -> dict:
    c = claims(slug).get(cid)
    if not c:
        raise lib.DigaError(f"{slug} has no misfit claim '{cid}' (dig-a misfit {slug} lists them)")
    if c["state"] != "open":
        raise lib.DigaError(f"{cid} is answered already ({c['state']}: {str(c.get('how') or '')[:100]})")
    return lib.append_jsonl(path(slug), lambda existing: {"event": "misfit_answered", "id": cid, "answer": answer_, "how": how,
                                                          "run": run, "by": by, "at": lib.now()})


# ---- what the book's check is given, and what it says back --------------------------------------------------------------------

def env_file(cs: list[dict]) -> str | None:
    """A JSON file of the claims for a check's $DIGA_MISFITS (None: no claim). The caller removes it."""
    if not cs:
        return None
    fd, p = tempfile.mkstemp(prefix="diga-misfits-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump([{"id": c["id"], "ref": c["ref"], "seen": c.get("seen"), "because": c.get("because")} for c in cs], f, ensure_ascii=False)
    return p


def set_aside(output: str) -> list[tuple[str, str]]:
    """The places a check's words say it set aside: [(pN/EL/ROW[/COL], the line)]."""
    return [(place(m.group(1)), l.strip()) for l in str(output).splitlines() if (m := LINE.match(l))]


def reads_claims(cmd: str) -> bool:
    """Whether the check's own script reads the claims ($DIGA_MISFITS or this module): its Python files named in the command."""
    root = lib.home().parent
    for w in str(cmd).split():
        if w.endswith(".py"):
            p = Path(w) if os.path.isabs(w) else root / w
            try:
                t = p.read_text(encoding="utf-8")
            except OSError:
                continue
            if ENV in t or "misfits" in t:
                return True
    return False


# ---- for a book's check script ------------------------------------------------------------------------------------------------

_GIVEN: list | None = None


def given() -> list[dict]:
    """The claims dig-a gave this check ($DIGA_MISFITS), [] when none."""
    global _GIVEN
    if _GIVEN is None:
        p = os.environ.get(ENV)
        try:
            _GIVEN = json.loads(open(p, encoding="utf-8").read()) if p else []
        except (OSError, ValueError):
            _GIVEN = []
    return _GIVEN


def aside(at: str, what: str) -> bool:
    """For a book's check, at a failure on `at` (pN/EL/ROW[/COL]): True when a claim dig-a gave covers it, having printed the line
    `MISFIT at (mNNN): what` (the failure is then not counted); False when none does (fail it as before)."""
    c = next((c for c in given() if covers(c["ref"], at)), None)
    if not c:
        return False
    print(f"MISFIT {place(at)} ({c['id']}): {what}")
    return True


# ---- hand-in and recheck ------------------------------------------------------------------------------------------------------

def problems(slug: str, cs: list[dict], outs: list[tuple[str, int, str]], fresh: bool) -> list[str]:
    """What the claims and the book's checks' words leave wrong. `outs`: [(command, exit code, output)] of every book check run
    with the claims `cs` given. A failing check is said by the caller, as before; here: a place set aside that no claim names,
    and (at hand-in) a claim no check set aside."""
    out, used = [], set()
    for cmd, _code, text in outs:
        for at, line in set_aside(text):
            hit = [c for c in cs if covers(c["ref"], at)]
            if not hit:
                out.append(f"the book's check set aside {at}, which no open claim names ({line[:120]}): only a claim recorded "
                           f"with what the print shows lets it (dig-a misfit {slug}/{at} --seen … --crop DPI:WHAT --because …)")
            used |= {c["id"] for c in hit}
    # a claim is idle only where every book check ran through (exit 0) and none set it aside: then nothing fails at its place. While
    # a check fails, a claim it did not set aside is no sign the place passes (a check that does not read claims sets nothing aside,
    # one that stops early never reached it): the claim stands for the book's step, never "take it back"
    if fresh and outs and all(code == 0 for _cmd, code, _t in outs):
        for c in cs:
            if c["id"] not in used:
                out.append(f"misfit claim {c['id']} on {c['ref']}: no book check failed there, so nothing waits on it: take it back "
                           f"(dig-a misfit {slug} --withdraw {c['id']} --how \"the check passes there\")")
    return out


def failed_hint(slug: str, cmd: str, cs: list[dict], text: str) -> str:
    """What a refusal by a book's check adds: how to record a misfit, and whether this check reads claims."""
    if reads_claims(cmd):
        if cs and not set_aside(text):
            return f" [{len(cs)} misfit claim{'s' if len(cs) > 1 else ''} on these pages; the check set none aside]"
        return (f" [if the check is wrong about a place the print shows right (a shape it does not know), record that instead of "
                f"changing the record: dig-a misfit {slug}/pN/EL/ROW[/COL] --seen … --crop DPI:WHAT --because …; the unit is then accepted "
                "with this check pending for the book's step]")
    first = (" [first do what this check asks: its own answers (the note, confirm, hold or decide its words above name) settle a "
             "place it is right about; never change the record to please it")
    if cs and not set_aside(text):
        n = len(cs)
        return (first + f". {n} misfit claim{'s' if n > 1 else ''} on these pages ({', '.join(c['id'] for c in cs[:8])}"
                f"{' …' if n > 8 else ''}): this check does not read them yet ($DIGA_MISFITS, docs/harness.md 'A book's check that "
                "does not fit'), so it fails there still and the unit cannot be accepted by it now. Keep each claim whose place the print "
                "shows right (never take back a claim on a line that still fails): the book's step is given them, teaches the check, "
                "and the unit is run again. Settle everything else, then end with your report saying the unit waits on those claims]")
    return (first + ". Only where the print shows the record right and none of its own answers fits, record a misfit "
            f"(dig-a misfit {slug}/pN/EL/ROW[/COL] --seen … --crop DPI:WHAT --because …): this check does not read claims yet "
            "($DIGA_MISFITS, docs/harness.md 'A book's check that does not fit'), the book's step is given the claim]")


def failed(slug: str, cmd: str, cs: list[dict], said: str) -> str:
    return f"check failed: {cmd}: " + last_lines(said, 1000).replace("\n", "\n    ") + failed_hint(slug, cmd, cs, said)


def last_lines(text: str, n: int) -> str:
    lines = text.strip().splitlines()
    out = [lines[-1][-n:]] if lines else []
    for line in reversed(lines[:-1]):
        if sum(len(x) + 1 for x in out) + len(line) > n:
            break
        out.insert(0, line)
    return "\n".join(out)


def pending(slug: str, unit: dict) -> list[dict]:
    """The open claims an accepted unit's check waits on (its pages')."""
    return open_on(slug, unit.get("pages") or [])


def book_pending(slug: str, st: dict) -> dict:
    """{unit id: [open claims]} of the accepted units."""
    out = {}
    for uid, u in st.items():
        if u.get("state") == "done" and u["unit"].get("kind") != "plan":
            cs = pending(slug, u["unit"])
            if cs:
                out[uid] = cs
    return out


def say(c: dict) -> str:
    crop = "; ".join(f"{x.get('dpi')} dpi: {x.get('saw')}" for x in c.get("crop") or [])
    return f"{c['id']} {c['ref']}: prints {c.get('seen')!r}; {c.get('because')}" + (f" (looked: {crop})" if crop else "")


def status_line(slug: str, st: dict) -> str | None:
    bp = book_pending(slug, st)
    if not bp:
        return None
    n = sum(len(v) for v in bp.values())
    return (f"accepted, check pending: {len(bp)} unit{'s' if len(bp) > 1 else ''} ({', '.join(sorted(bp))}) on {n} place"
            f"{'s' if n > 1 else ''} the book's own check does not fit; they wait on the book's step, not on a person (dig-a misfit {slug})")


def unit_of(st: dict, ref: str) -> str | None:
    p = page_of(ref)
    return next((uid for uid, u in st.items() if u["unit"].get("kind") != "plan" and p in (u["unit"].get("pages") or [])), None)


def for_step(slug: str, st: dict, since: str | None = None) -> list[dict]:
    """The open claims a book step answers: every one recorded before it started (`since`; all without one), whether its unit was
    accepted with the check pending or refused (it is run again once the check reads the shape)."""
    return [c for c in claims(slug).values() if c["state"] == "open" and (not since or str(c.get("at") or "") < since)]


def step_part(slug: str, st: dict, since: str | None = None) -> list[str]:
    """For the book step's brief: the claims to answer on the print."""
    cs = for_step(slug, st, since)
    if not cs:
        return []
    out = ["", "Units said the book's own check does not fit these places (the record true to the print, the check wrong about it). Look "
           "at each on the print; where the unit is right, teach the check the shape (on every page that prints it, not this place "
           f"alone) and answer `dig-a misfit {slug} --taught mNNN --how \"what the check now reads\"`; where the check was right, "
           f"`--refused mNNN --how \"what the print shows, for the unit\"` (its unit is refused again and refreshed). Your hand-in "
           "waits for every one. A check that reads the claims ($DIGA_MISFITS, docs/harness.md) lets the next unit be accepted with "
           "the check pending instead of refused:"]
    for c in cs:
        uid = unit_of(st, c["ref"])
        state = (st.get(uid) or {}).get("state")
        out.append(f"  {uid or '?'} ({'accepted, check pending' if state == 'done' else 'not accepted: waits on this'}): {say(c)}")
    return out


def refused_since(slug: str, pages, since: str | None) -> list[dict]:
    """Claims on these pages the step refused after `since` (the unit's last hand-in or refresh): its refresh item."""
    pages = set(pages or [])
    return [c for c in claims(slug).values() if c["state"] == "refused" and page_of(c["ref"]) in pages
            and (not since or str(c.get("answered_at") or "") > since)]
