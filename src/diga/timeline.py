"""An element's history as steps a reviewer can follow: what happened, who did it, why, and which cells it changed.

Built from the element's own event log (nothing new is stored). Box placement and bookkeeping events are left out;
runs of the same kind of step by the same hand are grouped (fifteen row roles marked in one go are one step).
"""
from __future__ import annotations

import re

from . import lib, numfmt
from .element import CHANGING, Element, differences, label_of

SKIP = {"pinned", "pinbox", "reasons", "name", "suggestion", "explain", "placement_reviewed", "part_of"}
STRUCT = {"role", "span", "header", "header_cell", "key", "rename"}
GROUPABLE = {"issue", "resolve", "role", "span", "key", "note", "decide", "correct", "rename", "header_cell", "checked"}


def _reader_word(reader: str | None) -> str:
    r = (reader or "").lower()
    if r == "vlm":
        return "the vision model"
    if r in ("import", "agent", "typed"):
        return "an agent typing from the scan"
    if "paddle" in r or "rapid" in r or r == "ocr":
        return "the OCR"
    return r or "a reader"


def _as_reading(st: dict) -> dict:
    return {"columns": st["columns"], "rows": [{"id": r, "cells": c} for r, c in st["rows"].items()]}


def _where(st: dict | None, row: str | None, col: str | None, fmt=None) -> str:
    if not st or not row:
        return "the table"
    cells = st["rows"].get(row)
    lab = label_of(st["columns"], cells, fmt) if cells else ""
    lab = re.sub(r"(\s*[—–\-.·…_]\s*){3,}", " ", lab or row).strip()[:40]
    if not col:
        return lab
    hs = sorted((h for h in st.get("header") or [] if col in h.get("cols", [])), key=lambda h: (h.get("levels") or [9])[0])
    def tidy(t):
        t = re.sub(r"\s*/\s*", " ", str(t)).strip().rstrip(".").strip()
        return t[0] + t[1:].lower() if len(t) > 3 and t.isupper() else t
    cname = " › ".join(tidy(h["text"]) for h in hs) if hs else next((c.get("name") or c["id"] for c in st["columns"] if c["id"] == col), col)
    return f"{lab}, {cname}"


def _say(e: dict, st: dict | None, el: Element, issues: dict) -> str:
    k = e["event"]
    F = numfmt.of(el.ref.slug)
    if k == "reading":
        return f"Read by {_reader_word(e.get('reader'))}"
    if k == "adopt":
        why = (e.get("reason") or "").strip()
        lead = "Taken as the table" if not e.get("replaces") else "Replaced the table with a new reading"
        return f"{lead}{': ' + why if why else ''}"
    if k == "correct":
        return f"{_where(st, e.get('row'), e.get('col'), F)}: {e.get('before') or '(blank)'} → {e.get('after') or '(blank)'}"
    if k == "drop":
        return f"Row dropped: {(e.get('before') and label_of(st['columns'], e['before'], F)) or e.get('row')}" if st else "Row dropped"
    if k == "issue":
        return f"Doubt on {_where(st, e.get('row'), e.get('col'), F)}: {(e.get('reason') or '').strip()}"
    if k == "resolve":
        i = issues.get(e.get("issue")) or {}
        out = (e.get("outcome") or "settled").replace("_", " ")
        note = (e.get("note") or e.get("seen") or "").strip()
        return f"Doubt {out} on {_where(st, i.get('row'), i.get('col'), F)}{': ' + note if note else ''}"
    if k == "resettle":            # R52: the understanding changed; the earlier settlement stays above in the timeline
        i = issues.get(e.get("issue")) or {}
        before = (e.get("before") or {}).get("outcome") or "settled"
        note = (e.get("note") or e.get("seen") or "").strip()
        return f"Doubt on {_where(st, i.get('row'), i.get('col'), F)} settled again: {before} → {e.get('outcome')}{': ' + note if note else ''}"
    if k == "checked":             # c010: a figure with no doubt checked against the print
        note = (e.get("seen") or "").strip()
        return f"Checked against the print on {_where(st, e.get('row'), e.get('col'), F)}: {e.get('outcome') or 'as printed'}{': ' + note if note else ''}"
    if k == "cite":
        what = ", ".join(_cite_word(c) for c in e.get("cites") or [])
        return f"{'Doubt ' + e['issue'] if e.get('issue') else 'Note'} linked to {what}"
    if k == "waits":               # R110: the doubt waits on print elsewhere in the book
        ws = e.get("waits_on") or []
        return (f"Doubt {e.get('issue')} waits on " + ", ".join(f"pdf {w.get('page')}" + (f" ({w['what']})" if w.get("what") else "") for w in ws)
                if ws else f"Doubt {e.get('issue')} waits on nothing elsewhere any more")
    if k == "decide":
        if e.get("fact"):          # R114: the fields say it; the agent's own words, if any, follow
            from . import facts
            words = (e.get("decision") or "").strip()
            said = facts.say(e["fact"])
            return f"Decided: {said}" + (f". {words}" if words and words not in said and not said.endswith(words) else "")
        return f"Decided: {(e.get('decision') or '').strip()}{' (use ' + str(e['use']) + ')' if e.get('use') not in (None, '') else ''}"
    if k == "note":
        return f"Note on {_where(st, e.get('row'), e.get('col'), F)}: {(e.get('text') or '').strip()}"
    if k == "role":
        return f"{_where(st, e.get('row'), None, F)} marked as {e.get('role')}"
    if k == "span":
        return f"{_where(st, e.get('row'), None, F)}: a figure printed across columns"
    if k == "header":
        return "The printed header recorded"
    if k == "header_cell":
        return "A header cell adjusted"
    if k == "key":
        mark = e.get("key") or e.get("mark")
        return f"{_where(st, e.get('row'), e.get('col'), F)}: {'footnote mark ' + str(mark) if mark else 'a footnote mark'} set apart"
    if k == "rename":
        return f"Column {e.get('old')} renamed {e.get('new')}"
    if k == "retire":
        return f"Set aside: {(e.get('reason') or '').strip()}"
    if k == "retire_reading":
        return f"A reading set aside: {(e.get('reason') or '').strip()}"
    return k


def _cite_word(c: dict) -> str:
    k = c.get("kind")
    if k == "footnote":
        return f"footnote ({c['mark']})" if c.get("mark") else "a footnote"
    if k == "header":
        return f"heading '{(c.get('text') or '')[:30]}'"
    return f"{k} {(c.get('text') or '')[:30]}".strip()


def _changes(e: dict, issues: dict) -> list[dict]:
    """What the step did to cells, as fields the History draws: {row, col, before, after} for a fix, {row, col, kind, text, seen}
    for a doubt, a settlement, a check or a note on a cell."""
    k = e["event"]
    if k == "correct":
        return [{"row": e.get("row"), "col": e.get("col"), "before": e.get("before"), "after": e.get("after"), "seen": e.get("seen"),
                 "text": (e.get("reason") or "").strip()}]
    if k == "key":
        return [{"row": e.get("row"), "col": e.get("col"), "before": e.get("before"), "after": e.get("after"), "text": "footnote key set apart"}]
    if k in ("issue", "note", "checked") and e.get("row"):
        return [{"row": e.get("row"), "col": e.get("col"), "kind": k, "text": (e.get("reason") or e.get("text") or e.get("note") or "").strip(),
                 "seen": e.get("seen"), "outcome": e.get("outcome")}]
    if k in ("resolve", "resettle", "decide") and e.get("issue"):
        i = issues.get(e.get("issue")) or {}
        if i.get("row"):
            return [{"row": i.get("row"), "col": i.get("col"), "kind": k, "outcome": e.get("outcome"), "use": e.get("use"),
                     "text": (e.get("decision") or e.get("note") or "").strip(), "seen": e.get("seen"), "doubt": (i.get("reason") or "").strip()}]
    if k in ("role", "span", "drop") and e.get("row"):
        return [{"row": e.get("row"), "col": None, "kind": k, "text": e.get("role") or (e.get("reason") or "").strip()}]
    return []


def _reader_of(el: Element, rid: str | None) -> str | None:
    """Which reader made reading `rid` (vlm, import, ocr, textlayer, …), for the history's icons."""
    if not rid:
        return None
    try:
        return el.reading(rid)["method"].get("reader")
    except Exception:          # noqa: BLE001
        return None


def steps(ref_text: str) -> dict:
    ref = lib.Ref.parse(ref_text).need("page", "element")
    el = Element(ref).must_exist()
    evs = el.events()
    issues: dict = {}
    st = None                       # the content just before the current event
    out: list[dict] = []
    for i, e in enumerate(evs):
        k = e["event"]
        if k == "issue":
            issues[e.get("id")] = e
        if k in SKIP or (k == "cite" and e.get("auto")):      # a backfilled citation is shown on its doubt, not as a step
            continue
        cells: list[str] = []
        whole = False
        after = st
        if k in CHANGING or k in STRUCT:
            try:
                after = el.state(events=evs[: i + 1])
            except Exception:
                after = st
            if k == "adopt" and st and after:
                d = differences(after, _as_reading(st), numfmt.of(el.ref.slug))
                cells = [f"{x['row']}|{x['col']}" for x in d["diffs"]]
                total = max(1, sum(len(r) for r in after["rows"].values()))
                if len(cells) > 0.4 * total:           # a new layout: every cell 'differs'; say so instead of marking them all
                    whole = True
                    cells = []
            elif k == "correct":
                cells = [f"{e.get('row')}|{e.get('col')}"]
        elif k in ("issue", "note", "key", "checked") and e.get("row") and e.get("col"):
            cells = [f"{e['row']}|{e['col']}"]
        elif k in ("resolve", "resettle", "cite") and e.get("issue"):
            j = issues.get(e.get("issue")) or {}
            if j.get("row") and j.get("col"):
                cells = [f"{j['row']}|{j['col']}"]
        text = _say(e, st if k != "adopt" else after, el, issues)
        rdr = e.get("reader") if k == "reading" else _reader_of(el, e.get("reading")) if k in ("adopt", "retire_reading") else None
        step = {"n": e["n"], "kind": k, "at": e.get("at"), "by": e.get("by"), "text": text[:300], "cells": cells,
                **({"reader": rdr} if rdr else {}), **({"outcome": e["outcome"]} if e.get("outcome") else {}),
                "what": _changes(e, issues), **({"reading": e["reading"]} if e.get("reading") and k in ("reading", "adopt", "retire_reading") else {}),
                **({"cites": e["cites"]} if e.get("cites") else {}), **({"before": e["before"]} if k == "resettle" and e.get("before") else {}),
                **({"fact": e["fact"]} if e.get("fact") else {}),          # R114: what the agent recorded, as fields the viewer draws
                "changes": k in CHANGING, "whole": whole, "first": k == "adopt" and st is None,
                "size": [len(after["rows"]), len(after["columns"])] if k == "adopt" and after else None}
        prev = out[-1] if out else None
        if prev and k in GROUPABLE and prev["kind"] == k and prev["by"] == step["by"]:
            prev.setdefault("items", [prev["text"]]).append(step["text"])
            if step.get("fact") or prev.get("facts") or prev.get("fact"):      # R114: one fact per grouped item, in order (None where none)
                if "facts" not in prev:
                    prev["facts"] = [prev.pop("fact", None)] + [None] * (len(prev["items"]) - 2)
                prev["facts"].append(step.get("fact"))
            prev["n"] = step["n"]
            prev["at_end"] = step["at"]
            prev["cells"] = prev["cells"] + [c for c in cells if c not in prev["cells"]]
            prev["count"] = prev.get("count", 1) + 1
            prev["what"] = prev["what"] + step["what"]
        else:
            out.append(step)
        if k in CHANGING or k in STRUCT:
            st = after
    return {"ref": str(ref), "steps": out, "last": evs[-1]["n"] if evs else 0}
