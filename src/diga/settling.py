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
IN_PRINT = ("misprint", "pnote")
PER_ROUND = 4

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "who": {"type": "string", "enum": list(WHO)},
                "class": {"type": "string", "description": "the class of leftover (as leftovers.json names it) or the complaint ids it answers"},
                "count": {"type": "integer", "description": "how many leftover entries it is about"},
                "what": {"type": "string", "description": "one or two lines a reader understands: what is left and why this one settles it (person: what a person can add that you could not, and what they should do)"},
                "tried": {"type": "string", "description": "what you tried on this class before leaving it, and what it showed: the sums its cells are in, the other places of the book, the crops, with refs and numbers. Never empty: a class is left only after it was tried"},
                "task": {"type": "string", "description": "book, dig-a: the whole task for the run that will do it, standing on its own (it sees nothing else of yours). book: the outcome wanted at each place and the evidence you found for it (cells, values, the sum, the other place); no command, option or script by name and no order of steps: the unit's agent decides how. person, coordinator: empty"},
                "units": {"type": "array", "items": {"type": "string"}, "description": "book: the units to refresh with the task; dig-a: the units to refresh once the change is kept (may be empty)"},
                "sooner": {"type": "string", "description": "book, dig-a: what would have made the unit's own agent settle this before handing in, as one rule with a clause of why, for the book's instructions (not a story of what happened); empty when only a look across units could show it, or when your dig-a action already puts it in dig-a (a hint every unit gets, a hand-in check)"},
                "checked": {"type": "string", "description": "the cases you looked at (refs) and, for dig-a, what you checked in its code and docs"},
            },
            "required": ["who", "class", "count", "what", "tried", "task", "units", "sooner", "checked"]}},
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
                "verdict": {"type": "string", "enum": ["settled", "unit", "person"],
                            "description": "settled: you recorded the settlement the evidence gives (a doubt closed or decided with a checked claim, a misread fixed); "
                                           "unit: work a review does not do (a table read again, lines moved, the structure) or a place another run held: it goes "
                                           "back to the unit; person: what a person can add that you could not"},
                "evidence": {"type": "string", "description": "what you looked at and what it shows: the sum, the rate, the same figure elsewhere, the carried line, the crop, with cells and numbers"},
                "how": {"type": "string", "description": "settled: what you recorded, in a few words; unit: what is to be settled or redone and why, not the commands in order (the agent decides how); person: what you tried and what would settle it"},
            },
            "required": ["cell", "verdict", "evidence", "how"]}},
        "summary": {"type": "string"},
        "not_verified": {"type": "string"},
    },
    "required": ["findings", "summary", "not_verified"],
}


def class_of(e: dict) -> str:
    k = e.get("kind")
    if k == "figure":
        return f"the OCR reads another figure ({e.get('status') or 'differs'})" + (", waiting for an agent's first look (dig-a first-look)" if e.get("for_agent") else "")
    why = ", ".join(e.get("why") or []) or "no reason code"
    if k == "doubt":
        return (f"doubt: {why}" + (", with a value to use" if e.get("use") not in (None, "") else "")
                + (", raised by a check and looked at by no agent" if e.get("for_agent") else ""))
    if k == "misprint":
        return f"misprint kept: {why}"
    return str(k)


COUNTED = "once a page"


def leftovers(slug: str, only: list[str] | None = None) -> dict:
    from . import harness as H, viewer
    h, st, _ = H.state(slug)
    owners: dict = {}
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
        except Exception as ex:
            att = {"entries": [{"kind": f"page not listable ({type(ex).__name__})", "ref": f"{slug}/p{p}"}]}
        for e in att["entries"] + [x for x in att.get("for_information") or [] if x.get("for_agent")]:
            if e.get("kind") in IN_PRINT:
                continue
            c = classes.setdefault(class_of(e), {"n": 0, "units": {}, "cells": []})
            c["n"] += 1
            for uid in uids:
                c["units"][uid] = c["units"].get(uid, 0) + 1
            cell = {k: e[k] for k in ("ref", "row", "col", "value", "ocr", "use", "what", "id", "label") if e.get(k) not in (None, "")}
            cell["page"] = p
            if not e.get("ref"):
                cell.update({k: e[k] for k in ("y", "text", "item") if e.get(k) not in (None, "")})
                if e.get("item"):
                    cell["answer"] = f"dig-a looked {slug}/p{p} --item {e['item']} (--held-by PART/ROW[/COL] … | --garbled-of PART/ROW[/COL] … | --not-print WHAT | --untold \"what you tried and found\") --seen … --because …"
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
    return sum(sum(c["units"].values()) for c in L["classes"].values())


def like_totals(before: dict, after: dict) -> tuple[int, int]:
    if before.get("counted") == after.get("counted"):
        return before["total"], after["total"]
    return by_unit(before), by_unit(after)


def leftovers_now(slug: str, only: list[str] | None = None) -> dict:
    import sys
    from .runner import REPO
    r = subprocess.run([sys.executable, "-c", "import json, sys\nfrom diga import settling\nprint(json.dumps(settling.leftovers(sys.argv[1], sys.argv[2:] or None)))", slug, *(only or [])],
                       cwd=REPO, capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    if r.returncode:
        raise lib.DigaError(f"what is left on {slug} could not be listed: {r.stderr.strip()[-400:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def behind_now(slug: str) -> dict:
    import sys
    from .runner import REPO
    code = ("import json, sys\nfrom diga import refresh as R\n"
            "print(json.dumps({c['unit']: c['counts'] for c in R.book(sys.argv[1]) if c['items']}))")
    r = subprocess.run([sys.executable, "-c", code, slug], cwd=REPO, capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if k != "DIGA_RUN"})
    if r.returncode:
        raise lib.DigaError(f"the units of {slug} behind dig-a could not be listed: {r.stderr.strip()[-400:]}")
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


def _entry(x: dict) -> str:
    return "|".join(str(x.get(k) if x.get(k) is not None else "") for k in ("ref", "row", "col", "id", "page", "item")) + (
        f"|y{x['y']}" if not x.get("ref") and not x.get("item") and x.get("y") is not None else "")


def settled_between(before: dict, after: dict) -> dict:
    now: dict = {}
    for name, c in after["classes"].items():
        for x in c["cells"]:
            now.setdefault(_entry(x), []).append(name)
    classes = {name: {"before": c["n"], "settled": 0, "moved": {}, "left": 0} for name, c in before["classes"].items()}
    rest = []
    for name, c in before["classes"].items():
        for x in c["cells"]:
            k = _entry(x)
            if name in now.get(k, []):
                now[k].remove(name)
                classes[name]["left"] += 1
            else:
                rest.append((name, k))
    for name, k in rest:
        if now.get(k):
            to = now[k].pop(0)
            classes[name]["moved"][to] = classes[name]["moved"].get(to, 0) + 1
        else:
            classes[name]["settled"] += 1
    new: dict = {}
    for names in now.values():
        for name in names:
            new[name] = new.get(name, 0) + 1
    return {"before": before["total"], "after": after["total"], "settled": sum(d["settled"] for d in classes.values()),
            "moved": sum(sum(d["moved"].values()) for d in classes.values()), "classes": classes, "new": new}


RECORDED = {"correct": "values changed", "resolve": "doubts closed", "decide": "doubts decided", "issue": "doubts raised",
            "checked": "figures checked against the print", "first_look": "first looks", "explain": "sums tried", "cite": "citations",
            "suggestion": "values to use", "waits": "left waiting on print elsewhere"}


def recorded_by(slug: str, run: dict, since: str | None = None) -> dict:
    from .runner import ARITHMETIC_BY
    rid, by = run["id"], run.get("by")
    since, until = str(since or run.get("started") or ""), str(run.get("ended") or "9")
    out = {"events": {}, "values": [], "closed": {}, "claims": {}, "lines": 0}
    root = lib.source_dir(slug)
    for log in sorted((root / "pages").glob("*/*/events.jsonl")):
        try:
            text = log.read_text(encoding="utf-8")
        except OSError:
            continue
        if rid not in text:
            continue
        for line in text.splitlines():
            if rid not in line and '"by": "dig-a' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            who, at = str(e.get("by") or ""), str(e.get("at") or "")
            if who != by and who.startswith(ARITHMETIC_BY):
                continue
            if not (who == by or f"run {rid})" in who or (who.startswith("dig-a") and since <= at <= until)):
                continue
            k = e.get("event")
            out["events"][k] = out["events"].get(k, 0) + 1
            if k == "correct":
                out["values"].append({"cell": f"p{int(log.parent.parent.name)}/{log.parent.name}/{e.get('row')}/{e.get('col')}",
                                      "before": e.get("before"), "after": e.get("after"), "seen": e.get("seen")})
            elif k == "resolve":
                o = str(e.get("outcome") or "?")
                out["closed"][o] = out["closed"].get(o, 0) + 1
            elif k == "decide":
                kinds = sorted({str(c.get("kind")) for c in e.get("settles") or [] if isinstance(c, dict)})
                name = " + ".join(kinds) if kinds else "no checked claim (still open)"
                out["claims"][name] = out["claims"].get(name, 0) + 1
    try:
        out["lines"] = sum(1 for a in lib.read_jsonl(root / "looked.jsonl") if rid in str(a.get("by") or "") and a.get("event") == "looked")
    except (OSError, ValueError):
        pass
    return out


def did(slug: str, run: dict, before: dict, after: dict, since: str | None = None) -> dict:
    return {"run": run["id"], "kind": run["kind"], "model": run.get("model"), "seconds": run.get("seconds"), "cost_usd": run.get("cost_usd"),
            **({"tables": run["tables"]} if "tables" in run else {}),
            **settled_between(before, after), "recorded": recorded_by(slug, run, since)}


def left_line(a: dict) -> str:
    return (f"  - nothing applied on {len(a['left'])} tables where the bulk settle would also correct {a.get('would_correct')} figures with no "
            f"look (a correction is an agent's: dig-a reconcile REF proposes them): {', '.join(a['left'][:8])}" + (f" and {len(a['left']) - 8} more" if len(a["left"]) > 8 else ""))


def did_lines(d: dict, values: int = 12) -> list[str]:
    rec = d["recorded"]
    mins = f"{round((d.get('seconds') or 0) / 60)} min" if d.get("seconds") is not None else "? min"
    cost = f"${d['cost_usd']:.2f}" if isinstance(d.get("cost_usd"), (int, float)) else "$?"
    wrote = ", ".join(f"{n} {RECORDED.get(k, k)}" for k, n in sorted(rec["events"].items(), key=lambda kv: -kv[1])) + (
        f", {rec['lines']} printed lines answered" if rec.get("lines") else "")
    who = (f"dig-a's own arithmetic before the triage (the bulk settle on the {d.get('tables', '?')} tables that hold a leftover, no agent, "
           f"{d.get('seconds') or 0} s)" if d["kind"] == ARITHMETIC else f"the {d['kind']} itself (run {d['run']}, {d.get('model')}, {mins}, {cost})")
    out = [f"{who}: {d['before']} entries -> {d['after']}: "
           f"{d['settled']} settled, {d['moved']} listed under another class now"
           + (f", {sum(d['new'].values())} new" if d["new"] else "") + f". In the record: {wrote or 'nothing'}"]
    if d.get("left"):
        out.append(left_line(d))
    for name, c in d["classes"].items():
        if c["settled"] or c["moved"]:
            out.append(f"  - {c['before']} × {name}: {c['settled']} settled"
                       + "".join(f", {n} now '{to}'" for to, n in c["moved"].items()) + f", {c['left']} left")
    if rec["closed"]:
        out.append("  - doubts closed as: " + ", ".join(f"{o} {n}" for o, n in sorted(rec["closed"].items(), key=lambda kv: -kv[1])))
    if rec.get("claims"):
        out.append("  - doubts decided on: " + ", ".join(f"{o} {n}" for o, n in sorted(rec["claims"].items(), key=lambda kv: -kv[1])))
    if rec["values"]:
        out.append(f"  - {len(rec['values'])} values changed: " + "; ".join(f"{v['cell']} '{v['before']}' -> '{v['after']}'" for v in rec["values"][:values])
                   + (f"; and {len(rec['values']) - values} more" if len(rec["values"]) > values else ""))
    if d["new"]:
        out.append("  - new on the list: " + ", ".join(f"{n} × {k}" for k, n in d["new"].items()))
    return out


ARITHMETIC = "arithmetic"


def leftover_tables(slug: str, run: dict, L: dict) -> list[str]:
    from . import runner
    from .element import Element
    try:
        ok, _ = runner.settle_pages(run)
    except Exception:
        return []
    refs = sorted({x["ref"] for c in L["classes"].values() for x in c["cells"] if x.get("ref") and x.get("page") in ok})
    out = []
    for ref in refs:
        try:
            if Element(lib.Ref.parse(ref)).state().get("kind") == "table":
                out.append(ref)
        except Exception:
            continue
    return out


def arithmetic(slug: str, run: dict, L: dict, folder: Path, say=print) -> dict | None:
    from concurrent.futures import ThreadPoolExecutor
    from . import runner
    refs = leftover_tables(slug, run, L)
    if not refs:
        return None
    started, t0 = lib.now(), time.time()
    with ThreadPoolExecutor(max_workers=max(1, int(os.environ.get("DIGA_PARALLEL") or 4))) as ex:
        res = list(ex.map(lambda ref: runner.bulk_settle(run, ref), refs))
    out = {"tables": len(refs), "corrected": 0, "settled": 0, "restored": 0, "touched": [], "failed": [], "would_correct": 0, "left": [],
           "by": runner.arithmetic_by(run)}
    for ref, r in zip(refs, res):
        if r["failed"]:
            out["failed"].append(ref)
            continue
        for k in ("corrected", "settled", "restored", "would_correct"):
            out[k] += r[k]
        if r["corrected"] + r["settled"] + r["restored"]:
            out["touched"].append(ref)
        if r["would_correct"]:
            out["left"].append(ref)
    try:
        (folder / "arithmetic.log").write_text("".join(f"$ {r['cmd']}\n{r['out']}\n[exit {r['exit']}, {r['sec']} s]\n\n" for r in res), encoding="utf-8")
    except OSError:
        pass
    out.update(seconds=round(time.time() - t0), started=started, ended=lib.now())
    say(f"  dig-a's own arithmetic on {len(refs)} tables that hold a leftover ({out['seconds']} s, no agent): {out['corrected']} corrected, "
        f"{out['settled']} settled, {out['restored']} restored from evidence"
        + (f"; nothing applied on {len(out['left'])} tables where it would also correct {out['would_correct']} figures with no look: "
           f"{', '.join(out['left'][:6])}" if out["left"] else "")
        + (f"; not done on {len(out['failed'])}: {', '.join(out['failed'][:6])}" if out["failed"] else ""))
    return out


def history_path(slug: str) -> Path:
    from . import runner
    return runner.runs_root() / slug / "settle-history.jsonl"


def history(slug: str) -> list[dict]:
    p = history_path(slug)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def _rules_of(slug: str) -> list[str]:
    from . import harness as H
    try:
        lines = H.book_rules(slug)
    except Exception:
        lines = []
    return ["", *lines] if lines else []


def triage_brief(slug: str, L: dict, left_file: str, hist: list[dict], busy: list[dict] | None = None, alone: bool = False,
                 closed: dict | None = None, arith: dict | None = None) -> str:
    return "\n".join([
        f"You are the triage of what is left on the book `{slug}` after its units were handed in (docs/harness.md, 'Until nothing is "
        "left for an agent'). The maintainer's aim: a person is asked only what a person can add. A person has the same scan you "
        "have, so \"it needs a person's eyes\" is not a reason to leave anything.",
        "",
        "1. Settle what the evidence in your hands settles, yourself, now, on the pages of the book's accepted units and under "
        "the book's own rules (below). Who finds it, records it: do not write a task for another run to do what you can record. "
        "Evidence is a sum (on the page, or over the pages a block runs on) that closes with one value read and with no other; one "
        "figure the book prints twice, or the items that add up to it, elsewhere in the book; a printed rate; what a crop shows "
        "at twice the scan's resolution or more, recorded as what you saw. A misread you find that no doubt names is flagged and "
        "fixed the same way. A figure is never changed against the print, and a witness alone (the OCR, a majority of readers, "
        "the likelier value, a column that usually agrees) settles nothing: where the evidence leaves two readings, record both "
        "with what you tried.",
        "2. Place only the rest: each class, or a counted part of it, and each complaint, in exactly one of the four below.",
        "3. For each class you leave, say what you tried on it and what that showed (`tried`).",
        *_rules_of(slug),
        "",
        f"What is left (every cell: {left_file}):",
        *left_lines(L),
        *(["", f"Arithmetic is done: before you, dig-a itself ran the bulk settle (`dig-a readings REF --settle-strong --apply`) on the "
           f"{arith['tables']} tables that hold a leftover: {arith['corrected']} corrected, {arith['settled']} settled, {arith['restored']} "
           "restored from evidence. What is listed above is what it left. Do not start with it again; on a table you change, run it "
           "again. Where it left a cell it says why, with the sum and what each value read does to it (`dig-a readings REF "
           "--settle-strong`, no `--apply`: a dry run): those are the places to look first."
           + (f" On {len(arith['left'])} of the tables it would also correct {arith['would_correct']} figures to the value a sum and a "
              f"reading give, and dig-a applied nothing there, because a correction is an agent's ({', '.join(arith['left'][:12])}"
              + (f" and {len(arith['left']) - 12} more: arithmetic.log beside your list" if len(arith['left']) > 12 else "")
              + "): dig-a reconcile REF proposes each with the readers and the sum it rests on and what speaks against it; accept "
                "what you judge right (--accept) and look only where it is contested or something seems off." if arith.get("left") else "")] if arith else []),
        *((["", "Pages listed above on which you do not settle (dig-a refuses): what you find there goes in a `book` task:"]
           + [f"- pdf {p}: {w}" for p, w in sorted(closed.items())]) if closed else []),
        *((["", "Runs working on the book now; you settle nowhere on their pages (dig-a refuses and names the run), so what you find there "
            "goes in a `book` task:"] + [f"- run {b['run']} ({b['lock']}): " + (f"pdf {', '.join(map(str, b['pages']))}" if b["pages"] else "any page of the book")
                                         for b in busy]) if busy else []),
        "",
        "The four places for what you do not settle yourself:",
        "- book: work a triage does not do, for this book's agents: a table read again, lines or columns moved, its structure; a "
        "rule of this book for its brief, hints or check script; a page of a unit not accepted yet, or where another run was "
        "working. The task is the note of a refresh "
        "run of each unit you name: the outcome wanted at each place (\"p119/imp cg_val: the block is 200 over its lines; find the "
        "line and settle it, or record the gap on the total\") and the evidence you found for it (cells, values, the sum, the other "
        "place in the book). Name no command, option or script and give no order of steps: the unit's agent has every command's own "
        "help, the book's brief and its scripts, and decides how.",
        "- dig-a: a general tool is missing or wrong, and with it the class would be settled, or would not be raised when nothing is "
        "wrong. The task is for a run that changes dig-a: the general change (never a rule for one book or page), where it was seen "
        "with refs and counts, how the run measures it over every book before and after, the test it needs, and what must not change. "
        "Not the viewer's page (src/diga/viewer_page/): that is `coordinator`. The change is kept only if the tests pass and an "
        "independent judge finds it general; name the units to refresh once it is kept.",
        "- person: what a person can add and you cannot: a decision that is the maintainer's, a better copy of a page this scan does "
        "not show. Say what you tried and what would settle it.",
        "- coordinator: needs the maintainer's own session (the viewer's page, a rule for every book's hand-in, spending). One line.",
        "",
        "Sooner: for every `book` and `dig-a` action also say what would have made the unit's agent settle it itself before handing "
        "in, so that the next units do not leave the same behind. A rule this book's agents need goes in `sooner` (one rule with a "
        "clause of why; it is folded into the book's instructions by a book step after the round). What every book needs is dig-a's: "
        "a hint every unit is handed, or a check at hand-in that refuses a doubt whose own suggestion a claim would prove; make it "
        "part of your dig-a task, or a dig-a action of its own.",
        "",
        (f"No other run is started after you this time: your `book` and `dig-a` actions are listed for the coordinator, ranked by "
         "entries settled for their cost." if alone else
         f"Rank `book` and `dig-a` actions by entries settled for their cost; the first {PER_ROUND} are run this round.")
        + " A handful of cells is yours to settle, not an action's. Name no `book` or `dig-a` action when nothing an agent could do "
        "is left: that ends the loop, so say it only when it is true.",
        "",
        "What was tried before (do not propose again what was done or judged not useful, unless you say what is different):",
        *([f"- round {x.get('round')}, {x.get('who')}: {x.get('class')}: {str(x.get('what'))[:200]} -> {str(x.get('outcome'))[:400]}" for x in hist[-40:]] or ["- nothing yet"]),
    ])


def review_brief(slug: str, unit: str, L: dict, left_file: str, before: list[dict]) -> str:
    return "\n".join([
        f"You review unit `{unit}` of the book `{slug}`, which another agent has just handed in and the harness accepted (docs/harness.md, "
        "'Until nothing is left for an agent'). The hand-in check is mechanical: it sees that every doubt has a decision, not whether the "
        "doubt was needed. You did not do the unit, so you owe its decisions nothing. A person has the same scan you have, so \"it "
        "needs a person's eyes\" is not a reason to leave anything.",
        "",
        "Settle what the evidence in your hands settles, yourself, now, on this unit's pages and under the book's own rules "
        "(below): who finds it, records it. Evidence is a sum (of its block, its page, or over the pages a block runs on) that "
        "closes with one value read and with no other; a printed rate; one figure the book prints twice, or the items that add up "
        "to it, elsewhere in the book (a carried line, a summary, another table); what a crop shows at twice the scan's "
        "resolution or more, recorded as what you saw. Where the stated reason is not what the print shows, where the value to "
        "use contradicts the evidence, or where a block near it does not add up and carries no doubt, find what happened and "
        "record it: a misread no doubt names is flagged and fixed the same way. A figure is never changed against the print, and "
        "a witness alone (the OCR, a majority of readers, the likelier value, a column that usually agrees) settles nothing: "
        "where the evidence leaves two readings, record both with what you tried.",
        *_rules_of(slug),
        "",
        f"What the unit leaves for a person (every cell: {left_file}):",
        *left_lines({**L, "complaints": []}, examples=40),
        "",
        "Your findings, one for each entry you worked:",
        "- settled: you recorded it directly on this unit's pages (including `confirm`, `fix`, `decide`, `hold`, `flag`, `key`, `pin`, `refs`, `looked`, `cite`). The evidence with cells and numbers, and what you recorded.",
        "- unit: work a review does not do (a table read again, lines or columns moved, its structure), or a place another run was "
        "working. It goes back to the unit's agent as you write it: what is to be settled or redone and the evidence you found, not "
        "the commands in order. What you find on another unit's page is said here too, with the page: you do not record there.",
        "- person: what a person can add and you cannot (a decision that is the maintainer's, a better copy of the page): what you "
        "tried and what would settle it.",
        "An entry you did not get to is left out, and you say so in not_verified; do not guess a verdict.",
        *_reconciled_lines(slug, unit),
    ] + (["", "An earlier review of this unit sent these back, and the unit was worked again; do not send back what was answered then "
          "unless the answer is wrong, and say why:"] + [f"- {f['cell']}: {f['verdict']}: {f['how'][:200]}" for f in before] if before else []))


def _reconciled_lines(slug: str, unit: str) -> list[str]:
    from . import reconcile, timesplit
    pages = timesplit._unit_pages(slug, unit)
    xs = reconcile.sample(slug, pages) if pages else []
    if not xs:
        return []
    return ["", f"Corrections this unit reconciled with no look, to look at ({len(xs)}: every one accepted against something, and a "
            "sample of the rest): each on a crop at twice the scan's resolution or more. The print shows the value: dig-a confirm CELL "
            "--no-doubt --seen \"…\"; it shows another: dig-a fix CELL --to … --seen \"…\". Either is counted for the book (how often "
            "a reconciled correction is found wrong: dig-a harness runs --time)."] + [
            f"- {x['ref']} = {x['value']}" + (" (accepted although contested)" if x["contested"] else "") for x in xs]


SENT_BACK = ("unit", "settle", "look-again")


def review_after(slug: str, units: list[str], say=print, launcher=None, cfg: dict | None = None) -> dict:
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
        found: dict = {}
        lock = threading.Lock()

        def one(uid):
            L = leftovers_now(slug, [uid])
            if not L["total"]:
                return
            run = runner.new_run("review", slug, uid, cfg=cfg)
            left = Path(run["dir"]) / "leftovers.json"
            t_rev = time.time()
            try:
                with runner.unit_lock(slug, f"review-{uid}", run["id"]), runner.unit_lock(slug, uid, run["id"]):
                    if launcher is None and L.get("total"):
                        try:
                            Path(run["dir"]).mkdir(parents=True, exist_ok=True)
                            run["status"] = "running"
                            runner.save_run(run)
                            ar = arithmetic(slug, run, L, Path(run["dir"]), say=lambda *a: None)
                            if ar and (ar.get("settled") or ar.get("restored")):
                                L = leftovers_now(slug, [uid])
                                if not L["total"] and not _reconciled_lines(slug, uid):
                                    run.update(status="ended", exit=0, ended=lib.now(), seconds=round(time.time() - t_rev),
                                               why="settled by arithmetic", outcome="settled by arithmetic")
                                    runner.save_run(run)
                                    say(f"review of {uid} skipped: dig-a arithmetic settled all leftovers ({ar['settled']} settled, {ar['restored']} restored)")
                                    return
                        except Exception as e:          # noqa: BLE001
                            say(f"pre-review arithmetic on {uid} skipped ({type(e).__name__}: {e})")
                    cfg_eff = cfg or runner.config()
                    if launcher is None and runner.program_of(run).name == "claude":
                        mcfg = cfg_eff.get("model") or {}
                        if n > 1 and mcfg.get("review_escalate"):
                            runner.set_run_model(run, mcfg["review_escalate"])
                        elif (n == 1 and int(L.get("total") or 0) <= 6 and not _reconciled_lines(slug, uid)
                              and not any("sum" in str(k).lower() or "reconcil" in str(k).lower() for k in (L.get("classes") or {}))
                              and mcfg.get("review_light") and run["model"] == mcfg.get("review")):
                            runner.set_run_model(run, mcfg["review_light"])
                    Path(run["dir"]).mkdir(parents=True, exist_ok=True)
                    left.write_text(json.dumps(L, ensure_ascii=False, indent=1), encoding="utf-8")
                    brief_txt = review_brief(slug, uid, L, str(left), earlier.get(uid) or [])
                    if launcher is None:
                        from . import stepprep as SP
                        if SP.enabled(cfg):
                            rprep = SP.prep_review(run, slug, uid, L, cfg=cfg)
                            if rprep.get("enabled"):
                                run["step_prep"] = {k: v for k, v in rprep.items() if k != "text"}
                                if rprep.get("text"):
                                    brief_txt = brief_txt + "\n\n" + rprep["text"]
                    prompt = runner.prompt_for(run, None, None, brief_txt)
                    say(f"run {run['id']}: review of {uid} on {run['model']} ({run['dir']}): {L['total']} entries left")
                    rc = runner.execute(run, prompt, launcher, cfg)
            except runner.Busy as e:
                say(f"no review of {uid}: {e}")
                return
            runner.report(run, say)
            try:
                d = did(slug, run, L, leftovers_now(slug, [uid]))
                (Path(run["dir"]) / "did.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
                say(*did_lines(d))
            except Exception as e:
                say(f"what the review of {uid} settled could not be counted: {type(e).__name__}: {e}")
            fs = [f for f in ((run.get("result") or {}).get("findings") or []) if f.get("verdict") in SENT_BACK] if rc == 0 else []
            prev_keys = {(f.get("cell"), f.get("verdict"), f.get("how"), f.get("evidence")) for f in (earlier.get(uid) or [])}
            if n > 1 and prev_keys:
                fs = [f for f in fs if (f.get("cell"), f.get("verdict"), f.get("how"), f.get("evidence")) not in prev_keys]
            with lock:
                earlier[uid] = (earlier.get(uid) or []) + fs
                found[uid] = fs
                if fs:
                    notes[uid] = ("A reviewer that did not do this unit looked at what it leaves, settled what its evidence settled, and found "
                                  f"these for the unit's own agent (run {run['id']}): work a review does not do. Each says what is to be settled "
                                  "or redone and the evidence found; how is yours to decide. Where the reviewer is wrong, say why in your report "
                                  "in one line. A figure is never changed against the print.\n\n"
                                  + "\n".join(f"- {f['cell']}: {f['evidence']} -> {f['how']}" for f in fs))
        ths = [threading.Thread(target=one, args=(u,)) for u in todo]
        for t in ths:
            t.start()
            time.sleep(1.1)
        for t in ths:
            t.join()
        if not notes:
            break
        for uid in notes:
            sent[uid] = sent.get(uid, 0) + len(found[uid])
        nd = folder / f"review-notes-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{n}"
        nd.mkdir(parents=True, exist_ok=True)
        codes = _refresh(slug, notes, nd, say, launcher, source="a review of what the unit left, R89", job=TASK)
        todo = [u for u, c in codes.items() if c == 0]
        if not todo:
            break
    return sent


def _git(args: list[str], env=None, inp: str | None = None) -> str:
    from .runner import REPO
    r = subprocess.run(["git", *args], cwd=REPO, env=env, input=inp, capture_output=True, text=True)
    if r.returncode:
        raise lib.DigaError(f"git {' '.join(args[:3])}: {r.stderr.strip()[:400]}")
    return r.stdout


def code_tree() -> str:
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
    patch = code_diff(after, before)
    if patch.strip():
        _git(["apply", "--whitespace=nowarn", "-"], inp=patch)


def _in_parallel() -> list[str]:
    import importlib.util
    return ["-n", str(min(12, os.cpu_count() or 2))] if importlib.util.find_spec("xdist") else []


def _python() -> str:
    import sys
    from .runner import REPO
    venv = REPO / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


SUITE_LIMIT = 900
STOPPED = 124
NOT_ENDED = "had not ended"
AGAIN = "a first run of the suite was stopped"


def _bounded(cmd: list[str], cwd, env: dict, limit: int) -> subprocess.CompletedProcess:
    import signal
    import tempfile
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fo, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fe:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe, start_new_session=True)
        try:
            code = p.wait(timeout=limit)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as e:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            if isinstance(e, KeyboardInterrupt):
                raise
            code = STOPPED
        fo.seek(0)
        fe.seek(0)
        return subprocess.CompletedProcess(cmd, code, fo.read(), fe.read())


def not_ended(err: str, root) -> list[str]:
    import re
    out = []
    for path, fn in re.findall(r'File "([^"\n]+\.py)", line \d+ in (test\w*)', err or ""):
        try:
            t = f"{Path(path).resolve().relative_to(Path(root).resolve())}::{fn}"
        except ValueError:
            continue
        if t not in out:
            out.append(t)
    return out


def _suite(root, only: list[str] | None = None, limit: int | None = None) -> subprocess.CompletedProcess:
    from .runner import REPO
    env = {k: v for k, v in os.environ.items() if k != "DIGA_RUN"}
    env.setdefault("DIGA_HOME", str(lib.home()))
    env["COLUMNS"] = "250"
    if Path(root) != REPO:
        env["PYTHONPATH"] = f"{root}/src"
    limit = int(limit or os.environ.get("DIGA_SUITE_LIMIT") or SUITE_LIMIT)
    slow = max(1, limit // 6)
    late: list = []

    def once() -> subprocess.CompletedProcess:
        r = _bounded([_python(), "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", "-o", f"faulthandler_timeout={slow}",
                      *(only if only else _in_parallel())], root, env, limit)
        if r.returncode == STOPPED:
            late[:] = not_ended(r.stderr, root)
            r.stdout = (r.stdout.rstrip("\n") + "\n" + "".join(f"FAILED {t} - {NOT_ENDED} after more than {slow} s when the run was stopped\n" for t in late)
                        + f"the suite was stopped after {limit} s: it {NOT_ENDED} (still running: {', '.join(late) or 'no test that had run long enough to be named'})\n")
        return r
    r = once()
    if r.returncode == STOPPED and not only:
        first = ", ".join(late) or "no test had run long enough to be named"
        r = once()
        r.stdout = f"({AGAIN} after {limit} s, still running: {first}; this is the second)\n" + r.stdout
    return r


def fail_alone(root, tests: list[str], most: int = 12) -> set[str] | None:
    tests = list(dict.fromkeys(tests))
    if len(tests) > most:
        return None
    from concurrent.futures import ThreadPoolExecutor
    one = max(1, int(os.environ.get("DIGA_SUITE_LIMIT") or SUITE_LIMIT) // 3)
    with ThreadPoolExecutor(max_workers=min(4, len(tests) or 1)) as ex:
        codes = list(ex.map(lambda t: _suite(root, [t], limit=one).returncode, tests))
    return {t for t, c in zip(tests, codes) if c in (1, 2, STOPPED)}


def failed_tests(out: str, lines: int = 3) -> list[dict]:
    import re
    ends: dict = {}
    name, buf = None, []
    for line in out.splitlines():
        t = line.strip()
        head = re.fullmatch(r"_{3,} (.+?) _{3,}", t)
        if head or re.fullmatch(r"={3,} .+ ={3,}", t):
            if name is not None:
                ends[name] = buf
            name, buf = (head.group(1) if head else None), []
        elif name is not None and t and not re.match(r"\[gw\d+\] ", t):
            buf.append(t[:240])
    if name is not None:
        ends[name] = buf
    found, seen = [], set()
    for line in out.splitlines():
        m = re.match(r"(?:FAILED|ERROR) (\S+)(?: - (.*))?$", line.strip())
        if not m or m.group(1) in seen:
            continue
        test = m.group(1)
        seen.add(test)
        short = test.split("::", 1)[1].replace("::", ".") if "::" in test else test
        part = next((v for k, v in ends.items() if k == short or k.endswith(" " + short) or k.endswith(" " + test)), None)
        if part:
            groups: list = []
            for i, x in enumerate(part):
                if x.startswith("E ") or x == "E":
                    if not groups or i == 0 or not (part[i - 1].startswith("E ") or part[i - 1] == "E"):
                        groups.append([])
                    groups[-1].append(x[1:].strip())
            said = [x for x in (groups[-1] if groups else []) if x][:lines]
            end = " | ".join((said + [part[-1]] if not part[-1].startswith("E") else said) if said else part[-lines:])
        else:
            end = (m.group(2) or "").strip()[:400]
        found.append({"test": test, "end": end})
    return found


def _output(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (("\n" + r.stderr) if r.stderr and r.returncode else "")


def suite_says(r: subprocess.CompletedProcess, keep: Path | None = None, whose: dict | None = None, tests: int = 8) -> str:
    out = _output(r)
    last = (r.stdout.strip().splitlines() or [""])[-1][:300]
    if keep is not None:
        try:
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text(out, encoding="utf-8")
        except OSError:
            keep = None
    if r.returncode == 0:
        return last + "".join(" " + x.strip() for x in out.splitlines()[:1] if x.startswith("(" + AGAIN))
    failed = failed_tests(out)
    where = f"; the whole output: {keep}" if keep is not None else ""
    if not failed:
        return f"{last} (exit {r.returncode}); the end of the output: " + " | ".join(x.strip()[:200] for x in out.strip().splitlines()[-6:]) + where

    def names(group=None):
        fs = [f for f in failed if group is None or f["test"] in group]
        return "; ".join(f"{f['test']} [{f['end']}]" for f in fs[:tests]) + (f"; and {len(fs) - tests} more" if len(fs) > tests else "")
    if whose is None:
        return f"{last}; failed: {names()}{where}"
    return (f"{last}; " + (f"failing for the change: {names(whose['its'])}" if whose["its"] else "no test fails for the change")
            + (f"; {NOT_ITS} (the repository's own, for the coordinator): {names(whose['own'])}" if whose["own"] else "")
            + (f"; {ALONE_PASS}: {names(whose['alone'])}" if whose["alone"] else "") + where)


NOT_ITS = "failing without the change too, so not its doing"
ALONE_PASS = ("failed in the whole run and passing by themselves with the change in place, so not held against it (tests that depend "
              "on what runs beside them, for the coordinator)")


def whose_failures(root, failed: list[str], without_change) -> dict | None:
    here = fail_alone(root, failed)
    if here is None:
        return None
    before: set = set()
    if here:
        with without_change():
            before = fail_alone(root, sorted(here)) or set()
    return {"its": here - before, "own": here & before, "alone": set(failed) - here}


def tests_pass(keep: Path | None = None, start: str | None = None) -> tuple[bool, str]:
    import contextlib
    from .runner import REPO
    r = _suite(REPO)
    if r.returncode == 0:
        return True, suite_says(r, keep)
    failed = [f["test"] for f in failed_tests(_output(r))]
    if not (start and failed):
        return False, suite_says(r, keep)

    @contextlib.contextmanager
    def without_change():
        now = code_tree()
        take_back(start, now)
        try:
            yield
        finally:
            take_back(now, code_tree())
    whose = whose_failures(REPO, failed, without_change)
    return whose is not None and not whose["its"] and r.returncode != STOPPED, suite_says(r, keep, whose)


def _units_phase(slug: str, want: int, note, say, launcher=None) -> int:
    from . import harness as H, runner
    done0 = {u for u, x in H.state(slug)[1].items() if x["state"] == "done"}
    idle, project = 0, None
    while idle < 2:
        got = len({u for u, x in H.state(slug)[1].items() if x["state"] == "done"} - done0)
        if got >= want:
            break
        stands = H.project_step()
        due = H.project_gate(stands)
        if due:
            if project is not None or stands["state"] == "failed":
                say(f"no more units: {due}", "a loop starts no project step after one that ended with nothing brought in: that is the "
                    "coordinator's to start (dig-a project run, with a note on what to do differently); the loop goes on without new units")
                break
            say("a project step is due: starting it; the units go on beside it")
            project = threading.Thread(target=runner.run_project, kwargs={"say": say, "launcher": launcher}, name="project-step")
            project.start()
            while project.is_alive() and not runner.locked(None, "project"):
                time.sleep(0.2)
            continue
        try:
            kind, _ = runner.choose(slug, None)
        except lib.DigaError as e:
            say(f"no more units: {e}")
            break
        before = len([1 for x in H.state(slug)[1].values() if x["state"] == "done"]), len(H.events(slug))
        h = H.load(slug)
        if kind == "unit" or (kind == "step" and H.units_beside_step(h)):
            free = H.effective_wave(slug, h) - (0 if kind == "step" or H.step_under_way(slug) else H.learned(slug)["n"])
            runner.run_wave(slug, min(max(1, free), want - got), note=note, say=say, launcher=launcher)
        else:
            runner.run_one(slug, None, step=kind == "step", note=note, say=say, launcher=launcher)
        now = len([1 for x in H.state(slug)[1].values() if x["state"] == "done"])
        idle = 0 if (now > before[0] or kind != "unit") and len(H.events(slug)) > before[1] else idle + 1
    if H.gate(slug) and not H.project_gate() and not H.step_under_way(slug):
        runner.run_one(slug, None, step=True, note=note, say=say, launcher=launcher)
    return len({u for u, x in H.state(slug)[1].items() if x["state"] == "done"} - done0)


TASK = "task"


def _refresh(slug: str, tasks: dict, folder: Path, say, launcher=None, source: str = "the triage of what the book's units left, R89",
             job: str | None = None) -> dict:
    from . import runner
    codes: dict = {}
    sem = threading.Semaphore(max(1, int(os.environ.get("DIGA_PARALLEL") or 4)))

    def one(uid, text):
        note = folder / f"note-{uid}.md"
        note.write_text(f"Your refresh has this to do besides its list (from {source}):\n\n" + text
                        + "\n\nEvery cell you could not settle stays as it is, with one line in your report on why.", encoding="utf-8")
        with sem:
            try:
                codes[uid] = runner.run_one(slug, uid, refresh=True, note=str(note), say=say, launcher=launcher, job=job)
            except Exception as e:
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
        raise lib.DigaError(f"git {' '.join(args[:3])} in {root}: {r.stderr.strip()[:400]}")
    return r.stdout


def copies_dir() -> Path:
    d = Path(os.environ.get("DIGA_COPIES") or Path.home() / ".cache" / "dig-a" / "code")
    d.mkdir(parents=True, exist_ok=True)
    return d


GONE = "the code copy was removed while the run worked"


def owner_mark(root: Path) -> Path:
    return root.with_name(root.name + ".owner.json")


def _process_alive(pid) -> bool:
    try:
        return lib._alive(int(pid))
    except (TypeError, ValueError, OverflowError):
        return False


def _loop_running(owner: dict) -> bool:
    from . import runner
    if not _process_alive(owner.get("pid")):
        return False
    if owner.get("slug") and owner.get("loop"):
        return runner.locked(owner["slug"], "settle") == owner["loop"]
    return True


def _any_loop_running(but: str | None = None) -> bool:
    from . import runner
    root = runner.runs_root()
    if not root.is_dir():
        return False
    return any(runner.locked(p.parent.parent.name, "settle") for p in root.glob("*/.locks/settle.lock") if p.parent.parent.name != but)


def clear_copies(own: str | None = None) -> None:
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
                owner = json.loads(mark.read_text(encoding="utf-8"))
                if _loop_running(owner):
                    continue
                if owner.get("run"):
                    from . import runner
                    keep_change(p, Path((runner.find_run(owner["run"]) or {}).get("dir") or runner.run_dir(owner["run"], None)))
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
    except lib.DigaError:
        pass


def whole(root: Path) -> bool:
    return root.is_dir() and (root / "src").is_dir() and (root / ".git").exists()


def left_patch(run: dict) -> Path | None:
    d = Path(run.get("dir") or "")
    if not d.is_dir():
        return None
    found = [p for p in [*d.glob("*.diff"), *d.glob("*.patch")] if p.is_file() and p.read_text(errors="replace", encoding="utf-8").strip()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def copy_of_code(where: Path, owner: dict | None = None) -> tuple[Path, str]:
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
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        _in(root, ["read-tree", base], env)
        here = [p for p in CODE_PATHS if (root / p).exists()]
        if here:
            _in(root, ["add", "-A", "--", *here], env)
        tree = _in(root, ["write-tree"], env).strip()
    return _in(root, ["diff", "--binary", base, tree, "--", *CODE_PATHS])


def keep_change(root: Path, folder: Path, base: str | None = None) -> Path | None:
    try:
        if not whole(root):
            return None
        change = copy_change(root, base or _in(root, ["rev-parse", "HEAD"]).strip())
    except (lib.DigaError, OSError):
        return None
    if not change.strip():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "change.diff").write_text(change, encoding="utf-8")
    return folder / "change.diff"


def drop_copy(root: Path) -> None:
    try:
        _git(["worktree", "remove", "--force", str(root)])
    except lib.DigaError:
        pass
    owner_mark(root).unlink(missing_ok=True)


def tests_in(root: Path, keep: Path | None = None, change: str | None = None) -> tuple[bool, str]:
    import contextlib
    if not whole(root):
        return False, GONE
    try:
        r = _suite(root)
    except FileNotFoundError:
        return False, GONE
    if not whole(root):
        return False, GONE
    if r.returncode == 0:
        return True, suite_says(r, keep)
    failed = [f["test"] for f in failed_tests(_output(r))]
    if not (change and change.strip() and failed):
        return False, suite_says(r, keep)

    @contextlib.contextmanager
    def without_change():
        _in(root, ["apply", "-R", "--whitespace=nowarn", "-"], inp=change)
        try:
            yield
        finally:
            _in(root, ["apply", "--whitespace=nowarn", "-"], inp=change)
    try:
        whose = whose_failures(root, failed, without_change)
    except lib.DigaError:
        return False, suite_says(r, keep)
    return whose is not None and not whose["its"] and r.returncode != STOPPED, suite_says(r, keep, whose)


def _one_run(kind: str, root, prompt_text: str, why: str | None, say, launcher) -> dict:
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
            p = left_patch(tool)
            if not p:
                return {"kept": False, "out": f"not kept: {GONE} (exit {tool['rc']}), and the run left no patch in its run folder {tool['dir']}"}
            import shutil
            drop_copy(root)
            shutil.rmtree(root, ignore_errors=True)
            root, base = copy_of_code(where, owner)
            try:
                _in(root, ["apply", "--whitespace=nowarn", "-"], inp=p.read_text(encoding="utf-8"))
            except lib.DigaError as e:
                return {"kept": False, "out": f"not kept: {GONE}; the patch it left ({p}) does not apply to the code as it is now: {str(e)[:300]}"}
            say(f"  {GONE}: its patch {p} is put on a fresh copy")
        try:
            change = copy_change(root, base)
        except (lib.DigaError, OSError):
            if whole(root):
                raise
            return {"kept": False, "out": f"not kept: {GONE} (exit {tool['rc']})"}
        if not change.strip():
            return {"kept": False, "out": f"the run changed nothing in dig-a (exit {tool['rc']}: {str(tool.get('why'))[:300]})"}
        diff = folder / f"change-{n}.diff"
        diff.write_text(change, encoding="utf-8")
        return judged(root, change, diff, act["what"] + "\n\n" + act.get("checked", ""), say, launcher,
                      tests_out=folder / f"tests-{n}.out", rc=tool["rc"])
    finally:
        drop_copy(root)


def judged(root: Path, change: str, diff: Path, why: str, say, launcher=None, tests_out: Path | None = None, rc: int = 0,
           tested: str | None = None) -> dict:
    from . import runner
    if tested is None:
        ok, tail = tests_in(root, keep=tests_out, change=change)
        if rc or not ok:
            return {"kept": False, "out": "not kept: " + (f"the run ended with exit {rc}; " if rc else "") + f"tests: {tail} (the change: {diff})"}
    else:
        tail = tested
    text = change if len(change) <= 150_000 else (
        f"(The change is {len(change):,} characters; its first 150,000 follow. All of it: {diff}; in this copy of the code "
        "`git diff HEAD` and `git status` show it too.)\n\n" + change[:150_000])
    judge = _one_run("judge", root, text, why
                     + f"\n\nThe whole test suite was run on this change a moment ago, in this copy of the code: {tail}. Do not run "
                     "it again; run single tests only where you want to probe something.", say, launcher)
    v = runner.last_verdict(judge["id"])
    if judge["rc"] == 0 and v and v.get("verdict") == "keep-in-dig-a":
        rest = (v.get("what_instead") or "").strip()
        return {"kept": True, "diff": diff, "judge": judge["id"], "out": f"kept (judge {judge['id']}): {v.get('summary', '')[:300]}"
                + (f" Left to do, says the judge: {rest[:400]}" if rest.lower() not in ("", "none", "nothing", "n/a") else "")
                + (f" The suite on it: {tail}" if "failed" in tail.split(";")[0] else "")}
    return {"kept": False, "judge": judge["id"],
            "out": (f"not kept: judge {judge['id']} says {v.get('verdict')}: {v.get('summary', '')[:300]} Instead: {v.get('what_instead', '')[:500]}"
                    if v else f"not kept: the judge gave no verdict (exit {judge['rc']})") + f" (the change: {diff})"}


def land(results: list[dict], folder: Path, say, launcher=None) -> None:
    kept = [r for r in results if r.get("kept")]
    if not kept:
        return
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
        except lib.DigaError:
            before = code_tree()
            m = _one_run("tool", None, f"A change to dig-a was made on a copy of the code and kept by a judge; meanwhile another kept change touched the same "
                         f"lines, so its patch no longer applies as it is. Put it into the code as it stands now: the patch is {r['diff']} "
                         "(`git apply --3way` may help; you may not commit). Change nothing beyond what the patch does; resolve overlaps so that "
                         "both changes hold; run the tests of the files you touched.", None, say, launcher)
            if m["rc"]:
                take_back(before, code_tree())
                r.update(kept=False, out=r["out"] + f" — but it could not be brought into the repository beside the other changes (run {m['id']}); its patch: {r['diff']}")
    ok, tail = tests_pass(keep=folder / "tests-landed.out", start=start)
    if not ok:
        take_back(start, code_tree())
        for r in kept:
            r.update(kept=False, out=r["out"] + f" — but with the round's kept changes together the tests fail ({tail}): all taken back; patches in {folder}")
    elif "failed" in tail.split(";")[0]:
        for r in kept:
            if r.get("kept"):
                r["out"] += f" — the suite with the round's kept changes: {tail}"


def task_runs(slug: str, since: str) -> list[dict]:
    from . import runner
    return [{"run": r["id"], "unit": r.get("unit"), "model": r.get("model"), "exit": r.get("exit"), "seconds": r.get("seconds"),
             "cost_usd": r.get("cost_usd")}
            for r in runner.list_runs(slug, limit=10 ** 6) if r.get("job") == TASK and str(r.get("started") or "") >= since]


def tasks_line(ts: list[dict]) -> str:
    import statistics
    if not ts:
        return "tasks to units: none started"
    secs = [t["seconds"] for t in ts if isinstance(t.get("seconds"), (int, float))]
    cost = [t["cost_usd"] for t in ts if isinstance(t.get("cost_usd"), (int, float))]
    return (f"tasks to units: {len(ts)} on {', '.join(sorted({str(t.get('model')) for t in ts}))}, {sum(1 for t in ts if t.get('exit') == 0)} accepted"
            + (f", median {statistics.median(secs) / 60:.0f} min" if secs else "") + (f", ${sum(cost):.2f} in all" if cost else ""))


def names_commands(text: str) -> int:
    import re
    return len(re.findall(r"\bdig-a [a-z][a-z-]+|(?<![\w-])--[a-z][\w-]+|\b[\w-]+\.(?:py|sh)\b|`[^`\n]+`", text or ""))


def _closed_pages(tr: dict, L: dict) -> dict:
    from . import runner
    try:
        ok, why = runner.settle_pages(tr)
    except Exception:
        return {}
    listed = {x["page"] for c in L["classes"].values() for x in c["cells"] if x.get("page") is not None}
    return {p: why.get(p, "a page no unit holds") for p in sorted(listed) if p not in ok}


def _tried(a: dict) -> str:
    t = str(a.get("tried") or "").strip()
    return f" Tried: {t}" if t else ""


def run(slug: str, units: int = 0, rounds: int = 3, note=None, dry_run=False, say=print, launcher=None, catch_up: bool = True,
        triage_only: bool = False) -> int:
    from . import harness as H, runner
    slug = lib.source(slug)["slug"]
    lid = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-settle"
    folder = runner.runs_root() / slug / lid
    if dry_run:
        L = leftovers(slug)
        b = behind_now(slug) if catch_up else {}
        tr = runner.new_run("triage", slug, None)
        busy = runner.works_on(slug)
        say(f"dry run: up to {units} units first, then " + (f"a refresh of the {len(b)} accepted units that are behind dig-a as it is now, then " if b else "")
            + (f"one triage on {tr['model']}, which settles what its evidence settles and places the rest (no other run after it)" if triage_only else
               f"up to {rounds} rounds of a triage on {tr['model']} (it settles what its evidence settles and places the rest) and the runs it asks for "
               f"(tasks to units on {runner.settings_for('refresh', job=TASK)['model']})")
            + ". Before each triage dig-a itself runs the bulk settle on every table that holds a leftover (arithmetic, no agent). "
              "What is left now:", *left_lines(L, 2))
        say("runs working on the book now (a triage settles nowhere on their pages): " + ("; ".join(
            f"{x['run']} ({x['lock']}: " + (f"pdf {', '.join(map(str, x['pages']))}" if x["pages"] else "any page") + ")" for x in busy) or "none"))
        say(f"the triage's token lets it change the book with: dig-a {', '.join(runner.SETTLES)} (each on a page of an accepted unit "
            "that no unit still to do or claimed holds too, and where no other run is working); every other command that changes a "
            "book, the units' log or dig-a is refused to it")
        say("--- the triage's rules (appended to its system prompt; then AGENTS.md) ---", runner.rules(tr), "--- the triage's task ---",
            triage_brief(slug, L, "round-1/leftovers.json", history(slug), busy, alone=triage_only, closed=_closed_pages(tr, L)))
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    state = {"id": lid, "slug": slug, "started": lib.now(), "rounds": [], "units_asked": units}
    save = lambda: (folder / "loop.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    why_end, last, fresh = "the rounds ran out", None, None
    with runner.unit_lock(slug, "settle", lid):
        clear_copies(own=slug)
        if units:
            state["units_done"] = _units_phase(slug, units, note, say, launcher)
            save()
        if catch_up:
            behind = behind_now(slug)
            sums_only = sorted(u for u, c in behind.items() if c and set(c) <= {"settle"})
            todo_ = {u: c for u, c in behind.items() if u not in sums_only}
            if behind:
                say(f"{len(behind)} accepted units are behind dig-a as it is now (" + ", ".join(f"{k} {v}" for k, v in sorted(
                    {k: sum(c.get(k, 0) for c in behind.values()) for c0 in behind.values() for k in c0}.items(), key=lambda kv: -kv[1])) + ")"
                    + (f": {len(sums_only)} of them only for cells arithmetic settles, which dig-a does itself before the triage (no refresh run)"
                       if sums_only else "") + (f"; refreshing {len(todo_)}" if todo_ else ""))
            if todo_:
                (folder / "catch-up").mkdir(exist_ok=True)
                codes = _refresh(slug, {u: "Bring the unit up to date with dig-a as it is now: the list `dig-a harness refresh` prints is the work."
                                        for u in todo_}, folder / "catch-up", say, launcher, source="the loop, before its triage: R89")
                state["caught_up"] = {"behind": behind, "arithmetic_only": sums_only, "refreshed": codes, "still_behind": behind_now(slug)}
                say(f"  {sum(1 for c in codes.values() if c == 0)} of {len(codes)} refreshed; {len(state['caught_up']['still_behind'])} units still have items on their list")
                save()
            elif behind:
                state["caught_up"] = {"behind": behind, "arithmetic_only": sums_only, "refreshed": {}, "still_behind": behind}
                save()
        _out = H.read_outside_units(slug)
        if _out:
            say(f"{len(_out)} read pages of {slug} belong to no unit (pdf {H._spans(_out)}): this loop does not see them; a book step gives them units")
            state["read_outside_units"] = _out
        for r in range(1, rounds + 1):
            L0 = L = leftovers_now(slug)
            rd = folder / f"round-{r}"
            rd.mkdir(exist_ok=True)
            say(f"round {r}: {L['total']} entries left, {len(L['complaints'])} complaints open")
            tr = runner.new_run("triage", slug, None)
            tr["loop"] = lid
            rec = {"round": r, "left": L0["total"], "complaints": len(L0["complaints"]), "triage": tr["id"], "actions": []}
            with runner.unit_lock(slug, runner.TRIAGE_LOCK, tr["id"]):
                busy = runner.works_on(slug, but=tr["id"])
                if busy:
                    say("  runs working on the book now (the triage settles nowhere on their pages): "
                        + "; ".join(f"{b['run']} ({b['lock']})" for b in busy))
                tr.update(status="running", pid=os.getpid())
                runner.save_run(tr)
                try:
                    ar = arithmetic(slug, tr, L0, rd, say)
                except Exception as e:
                    ar = None
                    say(f"  dig-a's own arithmetic was not done: {type(e).__name__}: {e}")
                if ar and ar["corrected"] + ar["settled"] + ar["restored"]:
                    (rd / "before-arithmetic.json").write_text(json.dumps(L0, ensure_ascii=False, indent=1), encoding="utf-8")
                    L = leftovers_now(slug)
                    rec[ARITHMETIC] = {**{k: v for k, v in ar.items() if k != "touched"}, **did(slug, {
                        "id": tr["id"], "kind": ARITHMETIC, "by": ar["by"], "model": None, "seconds": ar["seconds"], "cost_usd": 0.0,
                        "started": ar["started"], "ended": ar["ended"], "tables": ar["tables"]}, L0, L)}
                    say(*["  " + x for x in did_lines(rec[ARITHMETIC])])
                elif ar:
                    rec[ARITHMETIC] = {k: v for k, v in ar.items() if k != "touched"}
                if ar and lib.now() <= ar["ended"]:
                    time.sleep(1.05)
                agent_from = lib.now()
                (rd / "leftovers.json").write_text(json.dumps(L, ensure_ascii=False, indent=1), encoding="utf-8")
                prompt = runner.prompt_for(tr, None, runner._read(note),
                                           triage_brief(slug, L, str(rd / "leftovers.json"), history(slug), busy, alone=triage_only,
                                                        closed=_closed_pages(tr, L), arith=ar))
                say(f"run {tr['id']}: triage on {tr['model']} ({tr['dir']})")
                rc = runner.execute(tr, prompt, launcher)
            runner.report(tr, say)
            state["rounds"].append(rec)
            mid = fresh = leftovers_now(slug)
            (rd / "after-triage.json").write_text(json.dumps(mid, ensure_ascii=False, indent=1), encoding="utf-8")
            rec["triage_did"] = did(slug, tr, L, mid, since=agent_from)
            say(*["  " + x for x in did_lines(rec["triage_did"])])
            save()
            acts = (tr.get("result") or {}).get("actions") if rc == 0 else None
            if acts is None:
                why_end = f"the triage of round {r} gave no answer (run {tr['id']})"
                rec.update(left_after=mid["total"], complaints_after=len(mid["complaints"]))
                break
            (rd / "triage.json").write_text(json.dumps(tr["result"], ensure_ascii=False, indent=1), encoding="utf-8")
            last = tr["result"]
            todo = [a for a in acts if a["who"] in ("book", "dig-a") and a.get("task", "").strip()][:PER_ROUND]
            if not todo or triage_only:
                why_end = "settled" if not todo else "the triage alone was asked for (--triage-only): what it places for agents is listed, not started"
                rec.update(left_after=mid["total"], complaints_after=len(mid["complaints"]))
                save()
                break
            fresh = None
            refresh: dict = {}
            made: dict = {}
            ths = []
            for n, a in enumerate(todo, 1):
                if a["who"] == "dig-a":
                    def go(n=n, a=a):
                        try:
                            made[n] = _tool_action(a, rd, n, say, launcher)
                        except Exception as e:
                            made[n] = {"kept": False, "out": f"the run failed: {type(e).__name__}: {e}"[:400]}
                    ths.append(threading.Thread(target=go))
                    ths[-1].start()
                    time.sleep(1.1)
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
                    n_cmd = names_commands(text)
                    if n_cmd:
                        text += (f"\n\n(The triage's words name commands, options or scripts in {n_cmd} places. Take them as what it "
                                 "tried or thought of, not as steps: how is yours to decide.)")
                known = {u for u, x in H.state(slug)[1].items() if x["state"] == "done"}
                for u in units_:
                    if u in known:
                        refresh[u] = (refresh.get(u, "") + "\n\n" + text).strip()
                rec["actions"].append({"who": a["who"], "class": a["class"], "what": a["what"], "count": a.get("count"), "units": units_, "outcome": out,
                                       **({"names_commands": names_commands(a["task"])} if a["who"] == "book" else {})})
                say(f"  {a['who']}: {a['class']}: {out}")
                save()
            t_tasks = lib.now()
            codes = _refresh(slug, refresh, rd, say, launcher, job=TASK) if refresh else {}
            if refresh:
                rec["tasks"] = task_runs(slug, t_tasks)
                say("  " + tasks_line(rec["tasks"]))
            sooner = [f"- {a['sooner'].strip()} (seen in: {a['class'][:120]})" for a in todo if (a.get("sooner") or "").strip()]
            if sooner and any(c == 0 for c in codes.values()):
                (rd / "sooner.md").write_text("The triage of what this book's units left behind (R89) says these rules would have made the units settle it "
                                              "themselves. Fold each into the brief where it belongs (one rule, one place; strengthen a rule that is there "
                                              "rather than add a copy; no story of what happened), or say in your report why it does not belong:\n\n" + "\n".join(sooner) + "\n", encoding="utf-8")
                try:
                    rec["step"] = runner.run_one(slug, None, step=True, note=str(rd / "sooner.md"), say=say, launcher=launcher)
                except lib.DigaError as e:
                    rec["step"] = str(e)[:300]
            after = fresh = leftovers_now(slug)
            was, now = like_totals(L0, after)
            rec.update(refreshed=codes, left_after=after["total"], complaints_after=len(after["complaints"]), held=now >= was)
            for x in rec["actions"]:
                if x["who"] == "book":
                    x["outcome"] += ", ".join(f"{u} {'accepted' if codes.get(u) == 0 else 'exit ' + str(codes.get(u))}" for u in x["units"]) or "no accepted unit named"
                x["outcome"] += f" (entries left: {L0['total']} -> {after['total']}" + (
                    f"; the second counts each page once, the first once per unit: {was} -> {now} counted alike)" if (was, now) != (L0["total"], after["total"]) else ")")
                lib.append_jsonl(history_path(slug), lambda ex, x=x: {"at": lib.now(), "loop": lid, "round": r, **x})
            save()
            if rec["held"] and len(after["complaints"]) >= len(L0["complaints"]) and r > 1 \
                    and state["rounds"][-2].get("held", state["rounds"][-2].get("left_after", 0) >= state["rounds"][-2]["left"]):
                why_end = "two rounds in a row left as much as they found"
                break
    state.update(ended=lib.now(), why=why_end)
    save()
    final = fresh if fresh is not None else leftovers_now(slug)
    lines = [f"# {slug}: what is left after the loop {lid}", "", f"Ended: {why_end}. {final['total']} entries wait on {final['pages']} pages; "
             f"{len(final['complaints'])} complaints open.", ""]
    for rec in state["rounds"]:
        lines.append(f"- round {rec['round']}: {rec['left']} entries" + (f" -> {rec['left_after']}" if "left_after" in rec else ""))
        if (rec.get(ARITHMETIC) or {}).get("classes"):
            lines += ["  - " + x if not x.startswith("  ") else "  " + x for x in did_lines(rec[ARITHMETIC])]
        elif (rec.get(ARITHMETIC) or {}).get("left"):
            lines += ["  - dig-a's own arithmetic before the triage settled nothing", "  " + left_line(rec[ARITHMETIC])]
        if rec.get("triage_did"):
            lines += ["  - " + x if not x.startswith("  ") else "  " + x for x in did_lines(rec["triage_did"])]
        lines += [f"  - {x['who']}: {x['class']}: {x['outcome']}" for x in rec["actions"]]
        if rec.get("tasks"):
            lines.append("  - " + tasks_line(rec["tasks"]))
    cu = state.get("caught_up")
    if cu:
        lines.insert(3, f"- before the rounds: {len(cu['behind'])} units were behind dig-a as it is now; {sum(1 for c in cu['refreshed'].values() if c == 0)} refreshed"
                     + (f"; still with items on their list: {', '.join(cu['still_behind'])}" if cu["still_behind"] else "; all up to date"))
    if last:
        for who, title in (("person", "For a person"), ("coordinator", "For the coordinator's session")):
            mine = [a for a in last["actions"] if a["who"] == who]
            if mine:
                lines += ["", f"## {title}"] + [f"- {a['count']} × {a['class']}: {a['what']}" + _tried(a) for a in mine]
        if why_end != "settled":
            mine = [a for a in last["actions"] if a["who"] in ("book", "dig-a")]
            lines += ["", "## Still for agents (the loop stopped before these)"] + [f"- {a['who']}: {a['count']} × {a['class']}: {a['what']}" + _tried(a) for a in mine]
            n_cmd = sum(names_commands(a.get("task") or "") for a in mine if a["who"] == "book")
            if n_cmd:
                lines.append(f"- (the tasks written for units name commands, options or scripts in {n_cmd} places: a task says what and the evidence, not how)")
        lines += ["", "Triage's summary: " + last.get("summary", ""), "Not verified: " + last.get("not_verified", "")]
    (folder / "settled.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(*lines, f"({folder / 'settled.md'})")
    return 0 if why_end == "settled" else 3
