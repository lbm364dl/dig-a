"""An element's history as steps a reviewer can follow: what happened, who did it, why, and which cells it changed.

Built from the element's own event log (nothing new is stored). Box placement and bookkeeping events are left out;
runs of the same kind of step by the same hand are grouped (fifteen row roles marked in one go are one step).
"""
from __future__ import annotations

import re

from . import lib, numfmt
from .element import CHANGING, Element, differences, label_of, match_cols, match_rows

SKIP = {"pinned", "pinbox", "reasons", "name", "suggestion", "explain", "first_look", "placement_reviewed", "box_confirmed", "part_of"}
STRUCT = {"role", "span", "header", "header_cell", "key", "rename"}
GROUPABLE = {"issue", "resolve", "role", "span", "key", "note", "decide", "correct", "rename", "header_cell", "checked"}


LOCAL_READER_WORDS = {
    "diga-suite": "dig-a suite",
    "diga-suite:4bit": "dig-a suite (4-bit)",
    "diga-vlm": "dig-a VLM",
    "diga-vlm:4bit": "dig-a VLM (4-bit)",
}
_TIMING_STAGES = (
    ("restore_s", "restore"),
    ("vlm_s", "vlm"),
    ("cell_ocr_s", "cell"),
    ("arbitrate_s", "arbitrate"),
    ("footnote_key_s", "keys"),
)


def _is_local_reader(reader: str | None) -> bool:
    r = (reader or "").strip().lower()
    return r in LOCAL_READER_WORDS or r.startswith(("diga-suite:", "diga-vlm:"))


def _reader_word(reader: str | None) -> str:
    r = (reader or "").strip().lower()
    if r == "vlm" or r.startswith("vlm:"):
        return "the vision model"
    if r in LOCAL_READER_WORDS:
        return LOCAL_READER_WORDS[r]
    if r.startswith("diga-suite:"):
        return f"dig-a suite ({r.split(':', 1)[1]})"
    if r.startswith("diga-vlm:"):
        return f"dig-a VLM ({r.split(':', 1)[1]})"
    if r in ("import", "agent", "typed"):
        return "an agent"
    if "paddle" in r or "rapid" in r or r == "ocr":
        return "the OCR"
    return r or "a reader"


def _format_timings(timings: dict | None) -> str:
    if not isinstance(timings, dict) or not timings:
        return ""
    stages = []
    for key, label in _TIMING_STAGES:
        val = timings.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            stages.append(f"{label} {val:.1f}s")
    total = timings.get("total_s")
    if isinstance(total, (int, float)) and not isinstance(total, bool):
        total_s = max(0.0, float(total))
    else:
        vals = [float(v) for k, v in timings.items()
                if k.endswith("_s") and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0]
        if not vals:
            return ""
        total_s = sum(vals)
    if len(stages) > 1:
        return f"{total_s:.1f}s ({', '.join(stages)})"
    return f"{total_s:.1f}s"


def _reader_label(e: dict, r: dict | None = None) -> str:
    reader = e.get("reader")
    word = _reader_word(reader)
    if not _is_local_reader(reader):
        return word
    r = r or {}
    model = r.get("model") or e.get("model")
    timing = _format_timings(r.get("timings") or e.get("timings"))
    bits = [b for b in (str(model).strip() if model else "", timing) if b]
    return f"{word} [{', '.join(bits)}]" if bits else word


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
    F = numfmt.of(el.ref.slug, el.ref)
    if k == "reading":
        return f"Read by {_reader_label(e)}"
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


def _reading_say(e: dict, r: dict) -> str:
    """A reading in words: which one it is, who read what part of the page, and what became of it (the table, or a witness the
    others are compared with), so several readings of one page read as what they are, not as the same step again."""
    part = (f"the whole table in {r['strips']} strips" if r.get("strips") else "a part of the table" if r.get("part") else "the whole table")
    role = ROLE_SAY.get(r.get("role"), "")
    return f"Reading {r.get('nth') or '?'} by {_reader_label(e, r)}, {part} ({r.get('rows', 0)} line{'' if r.get('rows', 0) == 1 else 's'}){': ' + role if role else ''}"


ROLE_SAY = {"table": "the table stands on it", "was the table": "the table stood on it before; another reading replaced it",
            "compared": "compared with the table cell by cell, not taken as it",
            "set aside": "set aside: it has no say on the table",
            "not aligned": "no line of it pairs with a line of the table, so it has no say on a cell"}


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
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        return [{"row": e.get("row"), "col": e.get("col"), "kind": k, "text": (e.get("reason") or e.get("text") or e.get("note") or "").strip(),
                 "seen": e.get("seen"), "outcome": e.get("outcome"), "by_check": e.get("found_by"),
                 **({"other": d["other"], "other_reading": d.get("reading")} if k == "issue" and "other" in d else {})}]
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


DIAG = "agent:diagnosis"


def _is_diag(e: dict) -> bool:
    return e.get("event") == "issue" and str(e.get("found_by") or "").startswith(DIAG)


def _diag_say(e: dict) -> str:
    d = e.get("detail") or {}
    rows, cols = d.get("rows") or [], d.get("cols") or []
    where = (f"lines {rows[0]}–{rows[-1]}" if len(rows) > 1 else f"line {rows[0]}" if rows else "") + \
            ((", " if rows else "") + "column" + ("s " if len(cols) > 1 else " ") + ", ".join(cols) if cols else "")
    return f"Diagnosed: {d.get('says') or d.get('kind') or 'a fault'}{' (' + where + ')' if where else ''}"


def _diag_what(e: dict, st: dict | None) -> list[dict]:
    """The cells a diagnosis names: its lines × columns on the table as it stood, and the cells it showed (evidence)."""
    d = e.get("detail") or {}
    rows, cols = d.get("rows") or [], d.get("cols") or []
    if st and not rows and cols:
        rows = list(st["rows"])
    if st and rows and not cols:
        cols = [c["id"] for c in st["columns"]]
    shown = {x for x in d.get("shows") or []}
    ev = d.get("evidence") or {}
    out = [{"row": r, "col": c, "kind": "diag", "text": d.get("says") or d.get("kind"), "shown": f"{r}/{c}" in shown}
           for r in rows for c in cols if not st or (r in st["rows"])]
    return out[:400] + [{"kind": "diag-evidence", "evidence": ev}] if ev else out[:400]


def _norm_fig(v) -> str:
    v = re.sub(r"\s+", "", str(v or ""))
    return v if re.search(r"\d", v) else ""


def _fig_core(v) -> str:
    """A cell's figure without the marks read with it: "3.580 -" (a rate and the dash after it) is 3.580. Tokens with a digit are
    kept and joined, so a figure grouped with spaces ("31 150") stays one."""
    return "".join(t for t in str(v or "").split() if re.search(r"\d", t))


def _is_figure(v, fmt) -> bool:
    """A cell that holds a figure: one the book's number format reads, or a digit with no word around it ('5.6[3) *]', '7 por %',
    '3.580 -'), not a label that holds a digit ('Congo belge 2)', '45. — HARENGS *.') (judge 20261123T185609-judge-039a)."""
    from .checks import number
    s = str(v or "")
    if not re.search(r"\d", s):
        return False
    return number(s, fmt) is not None or not re.search(r"[A-Za-z\u00c0-\u024f]{2}", re.sub(r"\bpor\b|\bp\.?\s*%", "", s))


def provenance(after: dict, before: dict | None, earlier: list[tuple[str, dict]], fmt=None) -> list[dict]:
    """Where each figure of a new table came from: kept where the table had it (`kept`), from another reading at the same place
    (`reread`), from a reading at another place (`moved`, with where), or from no reading at all (`typed`). `earlier`: the readings
    made before, [(id, reading)], newest first. Places are said in the new table's rows and columns where the reading pairs with it."""
    from .checks import number
    maps = []
    for rid, rd in ([("table", {"columns": before["columns"], "rows": [{"id": r, "cells": c} for r, c in before["rows"].items()]})] if before else []) + earlier:
        try:
            rm, cm = match_rows(after, rd, fmt), match_cols(after, rd)
        except Exception:          # noqa: BLE001  (a reading that cannot be paired says nothing of places)
            continue
        cells = {r["id"]: r.get("cells") or {} for r in rd.get("rows") or []}
        inv_r, inv_c = {v: k for k, v in rm.items()}, {v: k for k, v in cm.items()}
        idx: dict = {}
        for orow, oc in cells.items():
            for ocol, v in oc.items():
                n = _fig_core(v)
                if n:
                    idx.setdefault(n, []).append((orow, ocol))
        cols_of = rd.get("columns") or []
        labs = {orow: re.sub(r"(\s*[—–\-.·…_]\s*){3,}", " ", label_of(cols_of, oc, fmt) or "").strip()[:50] for orow, oc in cells.items()} if cols_of else {}
        names = {c["id"]: c.get("name") or c["id"] for c in cols_of}
        maps.append((rid, rm, cm, cells, inv_r, inv_c, idx, labs, names))
    out = []
    for r, cells in after["rows"].items():
        for c, v in cells.items():
            n = _fig_core(v)
            if not _is_figure(v, fmt):          # a figure, in whatever column (a table's first column can be figures: tabgencom's rates)
                continue
            got = None
            for j, (rid, rm, cm, oc, inv_r, inv_c, idx, labs, names) in enumerate(maps):
                if r in rm and c in cm and _fig_core((oc.get(rm[r]) or {}).get(cm[c])) == n:
                    got = {"kind": "kept" if rid == "table" else "reread", "reading": rid}
                    break
            if not got:
                for rid, rm, cm, oc, inv_r, inv_c, idx, labs, names in maps:
                    hits = idx.get(n) or []
                    if not hits:
                        continue
                    me_r, me_c = rm.get(r), cm.get(c)
                    hits = sorted(hits, key=lambda h: (h[1] != me_c and h[0] != me_r, h[1] != me_c))   # same column, then same line, then anywhere
                    orow, ocol = hits[0]
                    got = {"kind": "moved", "reading": rid, "from": {"row": inv_r.get(orow), "col": inv_c.get(ocol), "orow": orow, "ocol": ocol,
                                                                     "label": labs.get(orow), "colname": names.get(ocol)}}
                    break
            out.append({"row": r, "col": c, "value": v, **(got or {"kind": "typed"})})
    return out


def steps(ref_text: str) -> dict:
    ref = lib.Ref.parse(ref_text).need("page", "element")
    el = Element(ref).must_exist()
    evs = el.events()
    issues: dict = {}
    # each reading's place among the element's readings and what became of it: the table, or a witness compared with it
    adopted = {e.get("reading") for e in evs if e["event"] == "adopt"}
    try:
        now = el.state()
        retired = el.retired_readings()
    except Exception:          # noqa: BLE001  (without the content now, a reading's role is not said)
        now, retired = None, set()
    nth: dict = {}          # numbered by the first event of each reading (an id recorded twice keeps its first number)
    for x in evs:
        if x["event"] == "reading" and x.get("reading") and x["reading"] not in nth and str(x.get("reader") or "") not in ("import", "agent", "typed"):
            nth[x["reading"]] = len(nth) + 1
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
                d = differences(after, _as_reading(st), numfmt.of(el.ref.slug, el.ref))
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
        extra: dict = {}
        what = _changes(e, issues)
        if _is_diag(e):                # R119: a diagnosis is a step of its own: what is wrong, where, and what showed it
            k = "diagnose"
            text = _diag_say(e)
            what = _diag_what(e, st)
            cells = [f"{w['row']}|{w['col']}" for w in what if w.get("row")]
            d_ = e.get("detail") or {}
            extra["diagnosis"] = {"id": e.get("id"), **{x: d_.get(x) for x in ("kind", "says", "rows", "cols", "shows", "evidence", "seen", "checked")},
                                  "has": {k_: v_ for k_, v_ in (d_.get("has") or {}).items() if k_ in set(d_.get("shows") or [])}}
        if (k == "adopt" and e.get("replaces") and st and after) or (k == "reading" and str(e.get("reader") or "") in ("import", "agent", "typed")):
            # R119: where each figure came from (kept, another reading, moved, typed); an import of readers' figures is no typing
            seen_ids = [x["reading"] for x in evs[:i] if x["event"] == "reading" and x.get("reading") and x.get("reading") != e.get("reading")]
            earlier = []
            for rid in reversed(seen_ids):
                try:
                    earlier.append((rid, el.reading(rid)))
                except Exception:          # noqa: BLE001
                    pass
            try:
                new = after if k == "adopt" else {"columns": el.reading(e["reading"])["columns"],
                                                  "rows": {r["id"]: r.get("cells") or {} for r in el.reading(e["reading"])["rows"]}}
                pv = provenance(new, st if k == "adopt" else None, earlier, numfmt.of(el.ref.slug, el.ref))
            except Exception:          # noqa: BLE001  (a reading that cannot be read says nothing of where figures came from)
                pv = []
            if pv:
                n = {x: sum(1 for p_ in pv if p_["kind"] == x) for x in ("kept", "reread", "moved", "typed")}
                extra["came"] = n
                # which reading gave the figures, and in which columns: a table put together from two readings says which part came from which
                src: dict = {}
                for p_ in pv:
                    if p_["kind"] in ("reread", "moved") and p_.get("reading"):
                        d_ = src.setdefault(p_["reading"], {"n": 0, "cols": {}})
                        d_["n"] += 1
                        d_["cols"][p_["col"]] = d_["cols"].get(p_["col"], 0) + 1
                extra["sources"] = [{"reading": r_, **d_} for r_, d_ in sorted(src.items(), key=lambda x: -x[1]["n"])]
                if k == "reading":
                    text = ("Rebuilt by an agent from the readers' figures" if not n["typed"]
                            else f"Typed by an agent: {n['typed']} figure{'s' if n['typed'] != 1 else ''} no reader gave")
                    what = [{"row": p_["row"], "col": p_["col"], "kind": p_["kind"], "after": p_["value"], "reading": p_.get("reading"),
                             "from": p_.get("from")} for p_ in pv if p_["kind"] in ("moved", "typed")]
                else:
                    what = [{"row": p_["row"], "col": p_["col"], "kind": p_["kind"], "after": p_["value"], "reading": p_.get("reading"),
                             "from": p_.get("from")} for p_ in pv if p_["kind"] != "kept"]
                    cells = [f"{w['row']}|{w['col']}" for w in what]
        if k == "reading" and e.get("reading"):
            try:
                rd_ = el.reading(e["reading"])
                m_ = rd_.get("method") or {}
                bands = m_.get("bands") or {}
                extra["read"] = {"rows": len(rd_.get("rows") or []), "cols": len(rd_.get("columns") or []), "box": rd_.get("box"),
                                 "how": str(m_.get("how") or "")[:300],
                                 "notes": str(rd_.get("notes") or "")[:400] if isinstance(rd_.get("notes"), str) else "",
                                 "strips": len(bands.get("strips") or []) if isinstance(bands, dict) else 0,
                                 "nth": nth.get(e["reading"])}
                if m_.get("model"):
                    extra["read"]["model"] = str(m_["model"])
                if isinstance(m_.get("timings"), dict) and m_["timings"]:
                    extra["read"]["timings"] = m_["timings"]
                if now is not None:
                    role = el.reading_role(e["reading"], now, retired, rd_)
                    if role != "table" and e["reading"] in adopted:
                        role = "was the table"
                    extra["read"]["role"] = role
                    # a part of the table: fewer than half the lines of the table now (a box alone says nothing: most boxes are the table's)
                    extra["read"]["part"] = (extra["read"]["strips"] == 0 and len(now["rows"]) >= 4
                                             and extra["read"]["rows"] < 0.5 * len(now["rows"]))
                if str(e.get("reader") or "") not in ("import", "agent", "typed"):
                    text = _reading_say(e, extra["read"])
            except Exception:          # noqa: BLE001
                pass
        if k == "adopt" and e.get("answers"):
            extra["answers"] = [{"id": a, "text": (_diag_say(issues[a]) if _is_diag(issues.get(a) or {}) else (issues.get(a) or {}).get("reason") or "")[:200]}
                                for a in e["answers"]]
        step = {"n": e["n"], "kind": k, "at": e.get("at"), "by": e.get("by"), "text": text[:300], "cells": cells,
                **({"reader": rdr} if rdr else {}), **({"outcome": e["outcome"]} if e.get("outcome") else {}),
                "what": what, **extra, **({"reading": e["reading"]} if e.get("reading") and k in ("reading", "adopt", "retire_reading") else {}),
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
    # R119: what each run's agent wrote about this page in its report, beside its steps: the reasons it gave in words
    reports: dict = {}
    for stp in out:
        m = RUN_ID.search(str(stp.get("by") or ""))
        if not m:
            continue
        stp["run"] = m.group(1)
        if m.group(1) not in reports:
            reports[m.group(1)] = _report_lines(ref, m.group(1))
    return {"ref": str(ref), "steps": out, "last": evs[-1]["n"] if evs else 0, "reports": {k: v for k, v in reports.items() if v}}


RUN_ID = re.compile(r"\brun (\d{8}T\d{6}-[\w-]+)")


def _report_lines(ref, run: str) -> list[str]:
    """The lines of a run's report.md that speak of this page (its pdf page number, or the element's name), at most a few."""
    f = lib.home() / "runs" / ref.slug / run / "report.md"
    if not f.exists():
        return []
    pg = str(ref.page)
    pat = re.compile(rf"(?<![\d.,]){pg}(?![\d.,])")
    out = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        t = line.strip().lstrip("-*• ").strip()
        if t and not t.startswith("#") and pat.search(t):
            out.append(t[:600])
    return out[:6]
