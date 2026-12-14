"""An element: one thing on a page (a table, the page's text) and its history.

An element is an append-only log of events. Its content at any moment is
derived by replaying them (state()), so nothing is ever overwritten and every
value can say how it came to be. The events, by what they touch:

  content   reading (a method read the page: rows x columns, kept immutable), adopt (a reading becomes the base),
            correct (one cell, bound to the value it replaces and to what was seen), rename, split_column and keep_column
            (a column misnamed, printed as several, or accepted as one), drop (a row not printed as a row), block_add and
            block (a block added to the page's build; the part and group a block stands in), key (a set-aside footnote
            key corrected), retire / unretire (the element), retire_reading / unretire_reading
  doubts    issue (a cell, a row or the element doubted, and why), resolve (settled: corrected, or the value stands),
            resettle (settled again, the earlier settlement kept), decide (what to use meanwhile; `settles`: claims dig-a
            checked), suggestion (a verdict on a decision), reasons and cite (codes and what an explanation rests on,
            added afterwards), waits (places of the book it waits on), first_look, explain (dig-a's try at a failing sum),
            checked (a figure checked against the print with no doubt open)
  faithful  header, header_cell, header_none (the printed column head, structure.py), role (what a row is: section, item,
            data, subtotal, total, carried, note, units, head; and whether its label spans the width), span (one printed
            value across columns or down rows; `clear` takes it back), brace and gather (lines a printed mark gathers: the mark,
            the side it opens to, what stands at its point; `clear` takes it back), applies (the lines a gather's label applies
            to, its own and those printed for it after them, said after a look), wrap (a name printed over several lines that
            hold one line of figures), repeat
            (what repeat marks stand for), indent (how far a label is set in, said after a look), reach (the lines a line
            stands over, said after a look)
  about it  note (a remark on a cell, changing nothing; `withdraws` takes one back), name, figure (its number, caption,
            description), xref (printrefs.py), part_of and rows_part_of (items.py), entry (contents.py)
  placement pinbox, pinunplaced, pinned, placement_reviewed, box_confirmed, lines (pin.py, lines.py, boxrules.py: where things are on the scan)

state() replays them all but reading, retire_reading and unretire_reading (reading(), retired_readings()), checked, and the about-it
and placement events other than note, name and figure, which are read where they are named.
Header, roles and spans are the faithful layer (docs/faithful.md): they change no cell and no version.

The version of an element is the number of adopt, correct, split_column and drop events so far.
Content is always rows x columns of strings: a table has its columns, a text
has one column, `text`, and a row per line.
"""
from __future__ import annotations

import re
import csv
import io
from pathlib import Path

from . import lib

CHANGING = ("adopt", "correct", "drop", "split_column")


def _codes(why, evidence) -> dict:
    """The R45 code fields of an event, only when given."""
    return {k: list(v) for k, v in (("why", why), ("evidence", evidence)) if v}


def _blank(v) -> bool:
    return not str(v or "").strip()


def structure_kept(st: dict, rd: dict, rowmap: dict) -> tuple[dict, list[str]]:
    """c048: the structure recorded by events on the current base (spans: a value printed once over several lines or columns, a
    brace; line roles) that still describes a table typed afresh (`rd`, adopted without carrying corrections), so the fresh adopt
    keeps it instead of dropping it unsaid. A span stands where its line pairs with a line of `rd`, the anchor holds the same text
    there and every other cell it covers is empty in `rd`; a role where its line pairs and keeps its label. What `rd` records
    itself (its own span over those columns, its own role on that line) comes first, and a kind of role it marks on lines of its
    own (total, subtotal) restates where such lines are: no role of that kind is kept from the old base (judge 9eca: mappas-brasil
    pdf 87, a group total moved to a line of its own at the retype; the old 'subtotal' would have stayed on a data line whose
    label had not changed). Returns ({"spans": [...], "roles": [...]}, [what was dropped and why])."""
    new_rows = {r["id"]: r for r in rd["rows"]}
    ids = {c["id"] for c in rd["columns"]}
    own_sp = {(r["id"], c) for r in rd["rows"] for sp in r.get("spans") or [] for c in sp["cols"]}
    own_role = {r["id"] for r in rd["rows"] if r.get("role")}
    own_kinds = {r["role"] for r in rd["rows"] if r.get("role")}
    kept: dict = {"spans": [], "roles": []}
    dropped = []
    for rid, ss in st.get("spans", {}).items():
        for sp in ss:
            if sp.get("from") != "event":
                continue
            nr = rowmap.get(rid)
            down = [rowmap.get(x) for x in sp.get("down") or []]
            cells = (new_rows.get(nr) or {}).get("cells") or {}
            what = f"the span on {rid} over {', '.join(sp['cols'])}" + (f" down to {sp['down'][-1]}" if sp.get("down") else "")
            why = None
            if nr is None or not all(down):
                why = "a line it covers has no counterpart in the new table"
            elif not set(sp["cols"]) <= ids:
                why = "a column it covers is not in the new table"
            elif any((nr, c) in own_sp for c in sp["cols"]):
                continue                        # the new table records its own span there
            elif _norm(cells.get(sp["anchor"]) or "") != _norm((st["rows"].get(rid) or {}).get(sp["anchor"]) or "") or _blank(cells.get(sp["anchor"])):
                why = f"its value '{str((st['rows'].get(rid) or {}).get(sp['anchor']) or '')[:30]}' is not in the new table's cell"
            elif any(not _blank(((new_rows.get(r) or {}).get("cells") or {}).get(c)) for r in [nr] + down for c in sp["cols"]
                     if (r, c) != (nr, sp["anchor"])):
                why = "the new table has a value in a cell it covers"
            if why:
                dropped.append(f"{what}: {why}")
                continue
            kept["spans"].append({"row": nr, "cols": list(sp["cols"]), "anchor": sp["anchor"], "align": sp.get("align"),
                                  **({"down": down} if down else {}), **({"n": sp["n"]} if sp.get("n") else {})})
    for rid, v in st.get("roles", {}).items():
        if v.get("from") != "event":
            continue
        nr = rowmap.get(rid)
        if nr is None or nr in own_role:
            if nr is None:
                dropped.append(f"the role {v['role']} of {rid}: its line has no counterpart in the new table")
            continue
        if v["role"] in own_kinds:
            dropped.append(f"the role {v['role']} of {rid}: the new table marks its own {v['role']} lines")
            continue
        if _norm(label_of(rd["columns"], new_rows[nr]["cells"])) != _norm(label_of(st["columns"], st["rows"].get(rid) or {})):
            dropped.append(f"the role {v['role']} of {rid}: its line's label is not the new line's")
            continue
        of = [rowmap.get(x) for x in v.get("of") or []]
        if None in of:
            dropped.append(f"the lines {rid} is the mean of: one has no counterpart in the new table")
            of = []
        kept["roles"].append({"row": nr, "role": v["role"], "wide": bool(v.get("wide")), **({"n": v["n"]} if v.get("n") else {}),
                              **({"of": of} if of else {})})
    return {k: x for k, x in kept.items() if x}, dropped


def dropped_unsaid(el: "Element", st: dict) -> dict:
    """c048, for tables adopted fresh before the adopt kept structure: the spans and roles recorded by events that the table's last
    adopt (fresh, with no kept_structure or dropped_structure of its own) dropped and that still fit the table now (structure_kept
    on the state just before it), less what was recorded again since. Each span with the `seen` of the event that recorded it.
    Returns {"adopt": n, "spans": [...], "roles": [...]} or {}."""
    evs = el.events()
    i = max((k for k, e in enumerate(evs) if e.get("event") == "adopt"), default=None)
    if i is None:
        return {}
    ev = evs[i]
    if ev.get("carry", True) or "kept_structure" in ev or "dropped_structure" in ev or ev.get("reading") != st.get("base"):
        return {}
    if not any(e.get("event") in ("span", "role") for e in evs[:i]):
        return {}
    before = el.state(events=evs[:i])
    new = el.reading(ev["reading"])
    kept, _ = structure_kept(before, new, match_rows(before, new))
    seen = {e["n"]: e.get("seen") for e in evs[:i] if e.get("event") == "span"}
    spans = [dict(s, seen=seen.get(s.get("n"))) for s in kept.get("spans") or []
             if not any(set(x["cols"]) & set(s["cols"]) for x in st["spans"].get(s["row"], []))]
    roles = [r for r in kept.get("roles") or [] if r["row"] not in st["roles"]]
    return {"adopt": ev["n"], "spans": spans, "roles": roles} if spans or roles else {}


def _adopt_structure(st: dict, rd: dict, rowmap: dict, carry: bool, kept: dict | None = None) -> None:
    """Roles and spans of a newly adopted base: those its reading records (a typed table), and, when corrections are carried,
    those recorded by events on the old base, moved to their rows; a fresh adopt keeps those its event lists as still fitting
    (`kept`, structure_kept: c048). The printed header is kept unless the reading has one."""
    ids = {c["id"] for c in st["columns"]}
    if rd.get("header"):
        st["header"] = [dict(h, cols=list(h["cols"]), levels=list(h["levels"])) for h in rd["header"]]
    roles = {r["id"]: {"role": r["role"], "wide": bool(r.get("wide")), "from": "reading"} for r in rd["rows"] if r.get("role")}
    spans: dict = {}
    for r in rd["rows"]:
        for sp in r.get("spans") or []:
            spans.setdefault(r["id"], []).append({"cols": list(sp["cols"]), "anchor": sp["anchor"], "align": sp.get("align"), "from": "reading",
                                                  **({"down": list(sp["down"])} if sp.get("down") else {})})
    if carry:
        for rid, v in st["roles"].items():
            nr = rowmap.get(rid, rid)
            if v.get("from") == "event" and nr in st["rows"]:
                of = [rowmap.get(x, x) for x in v.get("of") or []]
                roles[nr] = {k: x for k, x in v.items() if k != "of"} | ({"of": of} if of and all(x in st["rows"] for x in of) else {})
        for rid, ss in st["spans"].items():
            nr = rowmap.get(rid, rid)
            for sp in ss:
                if sp.get("from") == "event" and nr in st["rows"] and set(sp["cols"]) <= ids:
                    if sp.get("down"):
                        down = [rowmap.get(x, x) for x in sp["down"]]
                        if not all(x in st["rows"] for x in down):
                            continue        # a line it was printed over is gone: the span no longer stands
                        sp = dict(sp, down=down)
                    spans[nr] = [x for x in spans.get(nr, []) if not set(x["cols"]) & set(sp["cols"])] + [sp]
    elif kept:
        for k in kept.get("roles") or []:
            if k["row"] in st["rows"] and k["row"] not in roles:
                roles[k["row"]] = {"role": k["role"], "wide": bool(k.get("wide")), "from": "event", **({"n": k["n"]} if k.get("n") else {}),
                                   **({"of": list(k["of"])} if k.get("of") and all(x in st["rows"] for x in k["of"]) else {})}
        for k in kept.get("spans") or []:
            if k["row"] in st["rows"] and set(k["cols"]) <= ids and not any(set(x["cols"]) & set(k["cols"]) for x in spans.get(k["row"], [])):
                spans.setdefault(k["row"], []).append({"cols": list(k["cols"]), "anchor": k["anchor"], "align": k.get("align"), "from": "event",
                                                       **({"n": k["n"]} if k.get("n") else {}), **({"down": list(k["down"])} if k.get("down") else {})})
    st["roles"], st["spans"] = roles, spans
    got: dict = {}
    for r in rd["rows"]:
        for g in r.get("gathers") or []:
            got[f"{g['rows'][0]}..{g['rows'][-1]}"] = {"first": g["rows"][0], "rows": list(g["rows"]), "from": "reading",
                                                         "label": dict(g["label"]) if g.get("label") else None,
                                                         "marks": None if g.get("marks") is None else [dict(m) for m in g["marks"]]}
        for sp in r.get("spans") or []:
            if sp.get("down") and sp.get("marks") is not None:
                rows = [r["id"]] + list(sp["down"])
                g = got.setdefault(f"{rows[0]}..{rows[-1]}", {"first": rows[0], "rows": rows, "from": "reading", "label": None, "marks": None})
                g["marks"] = (g["marks"] or []) + [dict(m) for m in sp["marks"]]
    if got:
        st["gathers"] = {**{k: v for k, v in st["gathers"].items() if carry and k not in got}, **got}


def _moved_applies(applies: dict, move) -> dict:
    out = {}
    for v in applies.values():
        printed = [x for x in (move(r) for r in v["printed"]) if x]
        rows = [x for x in (move(r) for r in v["rows"]) if x]
        if printed and rows:
            out[f"{printed[0]}..{printed[-1]}"] = dict(v, printed=printed, rows=rows)
    return out


def _moved_holds(holds: dict, rowmap: dict) -> dict:
    """The held figures after a reading was adopted: each follows its lines (rowmap: old id -> new where it changed); a line the new
    reading lacks is left out where the holds are read (structure.holds)."""
    out = {}
    for h in holds.values():
        row = rowmap.get(h["row"], h["row"])
        out[f"{row}/{h['col']}"] = dict(h, row=row, rows=[rowmap.get(r, r) for r in h["rows"]],
                                        of=[rowmap.get(r, r) for r in h["of"]] if h.get("of") else None)
    return out


PERSON_TAKES = re.compile(r"a reviewer takes .+ \(the suggested value\) in the viewer", re.S)
UNNAMED = ("viewer", "")          # the local viewer's default `by` when no name was given (DIGA_BY unset): nobody known
LOW = "low"                       # R123.4: a reviewer's answer they are not sure of (`confidence: "low"`)


def reviewer_words(by) -> str:
    """Who a reviewer is, in a status: their name, or 'an unnamed reviewer' for the local viewer's anonymous default (judge cfaa)."""
    b = str(by or "").strip()
    return "an unnamed reviewer" if b in UNNAMED else b


def is_low(x) -> bool:
    """R123.4: an answer (an event, a doubt, a request) the reviewer marked as not sure: a candidate, never evidence."""
    return isinstance(x, dict) and str(x.get("confidence") or "").lower() == LOW


def checked_first(claims):
    """The claims a restoration rests on, the ones dig-a checked first and a person's reading after (judge cfaa: the stronger,
    checked evidence is named first where both exist)."""
    if not claims:
        return claims
    return [s for s in claims if not (isinstance(s, dict) and s.get("kind") == "person")] + \
           [s for s in claims if isinstance(s, dict) and s.get("kind") == "person"]


def person_claim(by: str, held: str, use: str, at: str | None = None, n: int | None = None) -> dict:
    """R122: a person read the print and chose the value of a held cell (the viewer's 'take the suggested value'). A kind of settle
    evidence beside the claims dig-a checks (settles.py): what it rests on is who looked and when, not arithmetic. It holds while the
    cell still shows a form the value fits (settles.holds)."""
    return {"kind": "person", "by": by, "at": at or lib.now(), "held": held, "use": str(use), "evidence": "close-look",
            **({"n": n} if n else {})}


def person_untold(by: str, held: str, form: str, note: str | None = None, proposal: dict | None = None) -> dict:
    return {**person_claim(by, held, form), "untold": True, **({"note": note} if note else {}), **({"proposal": proposal} if proposal else {})}


def is_person(claims) -> bool:
    """Does a restoration rest on a person's reading of the print (R122), rather than only on claims dig-a checks?"""
    return any(isinstance(s, dict) and s.get("kind") == "person" for s in claims or [])


def is_untold_person(claims) -> bool:
    return any(isinstance(s, dict) and s.get("kind") == "person" and s.get("untold") for s in claims or [])


def held_form_error(now, form, count_differs: bool = False) -> str | None:
    now, form = str(now or "").strip(), str(form or "").strip()
    if "?" not in form:
        return ("say what the print shows with a ? for each digit nobody can read ('3?8'); a figure read in full is as_printed "
                "or fix")
    if len(form) > 60 or re.search(r"[^\W\d_]", form):
        return "the held form is the figure as printed: its digits, a ? for each digit nobody can read, its separators"
    if now and not re.search(r"[\d?]", now):
        return f"the cell holds '{now}', no figure: 'not told' is said of a figure"
    if form == "?":
        return None
    if count_differs:
        cell = iter(ch for ch in now if ch.isdigit())
        if not all(d in cell for d in (ch for ch in form if ch.isdigit())):
            return (f"'{form}' keeps a digit '{now}' does not hold in that order: a digit read that the cell does not hold is a fix, "
                    "then 'not told' on what is left")
        return None
    if len(form) != len(now):
        return (f"'{form}' has {len(form)} characters where the cell holds '{now}' ({len(now)}): keep its digits and separators as "
                "printed, a ? for each digit nobody can read; where the print shows another number of digits, say so "
                "(count_differs), or a single ? where they cannot be counted")
    for k, (a, b) in enumerate(zip(now, form), 1):
        if a == b or (b == "?" and a.isdigit()):
            continue
        if a == "?" and b.isdigit():
            return f"place {k}: the cell holds ? where this reads {b}: a digit read there is a fix, not 'not told'"
        if a.isdigit() and b.isdigit():
            return f"place {k}: the cell holds {a} where this says {b}: changing a readable digit is a fix, not 'not told'"
        return f"place {k}: the cell holds '{a}' where this says '{b}': the separators stay as printed"
    return None


def _person_settles(st: dict, iss: dict, ev: dict) -> list | None:
    """The settle evidence of a decide event as the record is read (R122). A reviewer's 'take the suggested value' in the viewer
    recorded before R122 carries no `settles`: it is read as the person's reading it was (a read rule, no event is written). A later
    decision with the same value to use keeps the person's reading beside its own claims; one with another value was refused when
    it was made (Element.decide), so a person's reading is never overridden in silence."""
    new = list(ev.get("settles") or [])
    if is_low(ev):          # R123.4: a reviewer not sure of the value gives a candidate, not a reading that settles
        return [s for s in new if s.get("kind") != "person"] or None
    if not new and ev.get("use") is not None and PERSON_TAKES.fullmatch(str(ev.get("decision") or "").strip()) \
            and "close-look" in (ev.get("evidence") or []):
        held = str((st["rows"].get(iss.get("row")) or {}).get(iss.get("col")) or "")
        new = [person_claim(ev["by"], held, str(ev["use"]), at=ev.get("at"), n=ev.get("n"))]
    if not is_person(new) and ev.get("use") is not None and str(ev.get("use")) == str(iss.get("use")):
        new = [s for s in iss.get("settles") or [] if s.get("kind") == "person"] + new
    return checked_first(new) or None


def refuse_over_person(el, st: dict, iss: dict, use, claims=None, by_claim: bool = False) -> None:
    """R122: a value a person read at the print is not replaced in silence. A decision (or a claim) that gives this doubt another
    value to use, or none, while it rests on a person's reading that still holds, is refused: the disagreement is raised for a person."""
    if not iss.get("open") or is_person(claims) or not is_person(iss.get("settles")):
        return
    if (claims or by_claim) and is_untold_person(iss.get("settles")):
        return
    if use is not None and str(use) == str(iss.get("use")):
        return
    from . import settles
    r, c = iss.get("row"), iss.get("col")
    p = next(s for s in iss["settles"] if s.get("kind") == "person")
    try:
        if not (r and c and settles.holds(el, st, r, c, str(iss.get("use")), p)):
            return
    except Exception:          # noqa: BLE001  (a reading that cannot be checked holds nothing)
        return
    raise lib.DigaError(
        f"R122: {p.get('by')} read '{iss.get('use')}' at the print for {r}/{c} ({str(p.get('at') or '')[:10]}); this gives "
        f"{repr(str(use)) if use is not None else 'no value'}. A person's reading is not overridden: if the print or its arithmetic "
        f"says otherwise, raise it for a person (dig-a flag {el.ref}/{r}/{c} --why other --reason \"…what disagrees, with the numbers\")")


def held_by_restoring(st: dict, i: dict) -> bool:
    """Does this doubt carry a value to use with a claim dig-a checked (R82) while its cell still shows its held form (a ? the value
    to use fills)? Then a sum that holds holds only because of that value: the doubt is what makes the cell restored, and the
    arithmetic closing does not close it."""
    r, c = i.get("row"), i.get("col")
    if not (i.get("settles") and i.get("use") is not None and r in st["rows"] and c in (st["rows"].get(r) or {})):
        return False
    text = str(st["rows"][r][c] or "")
    return "?" in text and text.strip() != str(i["use"]).strip()


def last_doubt_of_held(el, i: dict) -> bool:
    """Is this the last open doubt on its one figure while that figure still shows a ? (a digit held)? Then an arithmetic that
    'holds' does not close it, in `dig-a check` or after a figure corrected in the viewer: the held figure would be left with no
    doubt and no value to use, and a person's answer to that doubt, brought in later, would find it settled and be set aside."""
    r, c = i.get("row"), i.get("col")
    if not (r and c):
        return False
    st = el.state()
    if "?" not in str((st["rows"].get(r) or {}).get(c) or ""):
        return False
    return not [o for o in el.open_issues(r, c) if o["id"] != i["id"] and o.get("col") == c]


def kept_by_sum(iss: dict, st: dict, value) -> bool:
    """A doubt closed 'closes now' with the value kept and a sum it closes as what that rests on (`readings --settle-strong`):
    settled while the cell still holds that value and every figure of the sum still reads as it did then. A check that finds the same
    question again (an OCR token that still differs) does not ask it again. A figure of the sum changed since, or one in another
    table: no longer known to hold."""
    fact = iss.get("fact") or {}
    if iss.get("outcome") != "closes now" or fact.get("act") != "kept" or str(fact.get("value")) != str(value):
        return False
    rels = [e for e in fact.get("evidence") or [] if e.get("kind") == "relation"]
    if not rels:
        return False
    for e in rels:
        if not e.get("holds"):
            return False
        for t in (e.get("left") or []) + (e.get("right") or []):
            r, _, c = str(t.get("cell") or "").partition("/")
            if not (r in st["rows"] and c in st["rows"][r]) or str(st["rows"][r][c]) != str(t.get("printed")):
                return False
    return True


def _undo_closed_by_restoring(st: dict) -> None:
    """A read rule (no event is written): a doubt a check closed 'closes now' while it carried a value to use with a checked claim
    and its cell still shows the held form stays open in the state. The check added the sum with that very value (with_restored),
    so the closing said nothing of the print; the doubt is the restoration (counted by _restored, settles.restored, the review
    list, hand-in and exports, each checking the claim again). `check_closed` keeps the event that closed it."""
    for i in st["issues"].values():
        if not i["open"] and i.get("outcome") == "closes now" and held_by_restoring(st, i):
            i.update(open=True, check_closed=i.get("resolved_n"))
            i.pop("outcome", None)


def _restored(st: dict) -> dict:
    """{(row, col): {use, issue, settles}}: the cells whose value other print settles, by a claim dig-a checked when the decision
    was made (R82, R92), or that a person read at the print and chose (R122: settles of kind person). The cell's text keeps what the
    print shows (`14.081$26?`); the cell's value is the restored one."""
    out = {}
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if i.get("open") and i.get("settles") and i.get("use") is not None and r in st["rows"] and c in (st["rows"].get(r) or {}):
            out[(r, c)] = {"use": str(i["use"]), "issue": i["id"], "settles": i["settles"]}
    return out


def with_restored(st: dict, el=None) -> dict:
    """The state with every restored cell holding its value (R92): what a table shown to a reader, a count or an export works with.
    `printed` keeps what the print shows in those cells, {(row, col): text}, and `restored` the cells it holds for. With the
    element given, a cell counts only while its claims still hold against the cells as they are now and every open doubt on it
    carries that one value (settles.restored: the test of the review list and of hand-in), so a restoration that went stale shows
    its ? again. The state itself is not changed; a state that already went through here comes back as it is."""
    if st.get("printed") is not None:
        return st
    res = st.get("restored") or {}
    if el is not None and res:
        from . import settles
        ok = {}
        for (r, c), x in res.items():
            try:
                if settles.restored(el, st, r, c) is not None:
                    ok[(r, c)] = x
            except Exception:          # noqa: BLE001  (a claim that cannot be checked restores nothing)
                pass
        res = ok
    rows = st["rows"]
    if res:
        rows = dict(rows)
        for (r, c), x in res.items():
            rows[r] = {**rows[r], c: x["use"]}
    return {**st, "rows": rows, "restored": res, "printed": {k: st["rows"][k[0]][k[1]] for k in res}}


_STATES: dict = {}


class Element:
    def __init__(self, ref: lib.Ref):
        ref.need("page", "element")
        self.ref = lib.Ref(ref.slug, ref.page, ref.element)
        self.dir = lib.source_dir(ref.slug) / "pages" / f"{ref.page:04d}" / ref.element
        self.log = self.dir / "events.jsonl"

    def exists(self) -> bool:
        return self.log.exists()

    def must_exist(self) -> "Element":
        if not self.exists():
            raise lib.DigaError(f"nothing has been read at {self.ref} yet (try: dig-a read {self.ref.slug}/p{self.ref.page} --as {self.ref.element})")
        return self

    def events(self) -> list[dict]:
        return lib.read_jsonl(self.log)

    def reading(self, rid: str) -> dict:
        r = lib.read_json(self.dir / "readings" / f"{rid}.json")
        if r is None:
            raise lib.DigaError(f"{self.ref} has no reading '{rid}'")
        return r

    def region(self, st: dict | None = None) -> tuple[list[float] | None, str | None]:
        """Where the element is printed on its page (permille) and what says so, whatever made its base (R117): the base reading's
        box; else, for a base that carries none (a table rebuilt by an import from the readers' figures, typed from the print), the box
        of the latest reading of it that has one, the readings whose figures it rebuilds. (None, None) when no reading of it has a box.
        tabgencom-fr-1928-p1 pdf 329: both tables' bases were imports, so neither knew where it stood, and the left took the right's
        'mille fr.' for one of its cells."""
        st = st or self.state()
        if not st.get("base"):
            return None, None
        try:
            b = self.reading(st["base"]).get("box")
        except lib.DigaError:
            b = None
        if b and len(b) == 4:
            return [float(v) for v in b], "base reading"
        for e in reversed(self.events()):
            if e["event"] != "reading" or e.get("reading") == st["base"]:
                continue
            try:
                b = self.reading(e["reading"]).get("box")
            except lib.DigaError:
                continue
            if b and len(b) == 4:
                return [float(v) for v in b], f"reading {e['reading']} (the base has no box)"
        return None, None

    def _append(self, kind: str, by: str, build=None, **fields) -> dict:
        """Append an event. `build(existing)` may compute fields from the log as
        it stands under the lock, and refuse by raising."""
        def make(existing):
            extra = build(existing) if build else {}
            return {"n": len(existing) + 1, "event": kind, "at": lib.now(), "by": by, **fields, **extra}
        return lib.append_jsonl(self.log, make)

    # ---- state ------------------------------------------------------------

    def state(self, version: int | None = None, events: list[dict] | None = None) -> dict:
        """Content as it stands (or stood at `version`), with what explains it."""
        if version is not None or events is not None:
            return self._state(version, events)
        import os
        import pickle
        try:
            s = os.stat(self.log)
        except OSError:
            return self._state(None, None)
        key = (str(self.log), s.st_ino, s.st_size, s.st_mtime_ns, (self.dir / "pin.json").exists())
        hit = _STATES.get(str(self.log))
        if hit is not None and hit[0] == key:
            return pickle.loads(hit[1])
        st = self._state(None, None)
        try:
            s2 = os.stat(self.log)
            if (s2.st_ino, s2.st_size, s2.st_mtime_ns) == key[1:4]:
                if len(_STATES) > 2000:
                    _STATES.clear()
                _STATES[str(self.log)] = (key, pickle.dumps(st, protocol=pickle.HIGHEST_PROTOCOL))
        except Exception:
            pass
        return st

    def _state(self, version: int | None, events: list[dict] | None) -> dict:
        events = self.events() if events is None else events
        st = {"version": 0, "base": None, "kind": None, "columns": [], "rows": {}, "labels": {},
              "boxes": {}, "touched": {}, "issues": {}, "notes": [], "suggestions": {}, "key_edits": {}, "repeat_says": {},
              "header": [], "roles": {}, "spans": {}, "first_looks": {}, "gathers": {}, "wraps": {}, "indents": {}, "reaches": {},
              "holds": {}, "applies": {}}
        corrected: dict[tuple, str] = {}
        cmarked: dict[tuple, str | None] = {}       # R53: marked text given with a correction ({(row, col): marked or None})
        base_marked: dict[str, dict] = {}           # R53: the base reading's marked cells {row: {col: marked}}
        for ev in events:
            k = ev["event"]
            if k in CHANGING and version is not None and st["version"] >= version:
                break
            if k == "adopt":
                st["key_edits"] = {}          # edits were to the old base's keys
                rd = self.reading(ev["reading"])
                rowmap = ev.get("rowmap") or {}
                # a table typed from the page (an import) is itself a full look: earlier corrections are not carried onto it
                carried = {(rowmap.get(r, r), c): v for (r, c), v in corrected.items()} if ev.get("carry", True) else {}
                cmarked = {(rowmap.get(r, r), c): m for (r, c), m in cmarked.items()} if ev.get("carry", True) else {}     # R53
                base_marked = {r["id"]: dict(r["marked"]) for r in rd["rows"] if r.get("marked")}                           # R53
                st["renamed"] = {}
                # each base column's id now, renames applied in order (a -> label, b -> a: b is a now, not label); judge 0aec
                st["col_now"] = {c["id"]: c["id"] for c in rd["columns"]}
                st.update(base=ev["reading"], kind=rd["kind"], columns=[dict(c) for c in rd["columns"]],
                          rows={r["id"]: dict(r["cells"]) for r in rd["rows"]},
                          boxes={r["id"]: r["box"] for r in rd["rows"] if r.get("box")},
                          figure=dict(rd["figure"]) if rd.get("figure") else None)     # R56: a figure's number, caption, box, what it shows
                # a correction rests on someone having looked at the page: it outlives a new machine reading
                corrected = {}
                for (r, c), v in carried.items():
                    if r in st["rows"] and c in st["rows"][r]:
                        st["rows"][r][c] = v
                        corrected[(r, c)] = v
                st["touched"] = {(rowmap.get(r, r), c): evs for (r, c), evs in st["touched"].items()}
                if ev.get("issues_follow") and rowmap:      # c011: doubts, suggestions and first looks follow their lines
                    for i in st["issues"].values():
                        if i.get("row") in rowmap:
                            i["row"] = rowmap[i["row"]]
                    st["suggestions"] = {(rowmap.get(r, r), c): v for (r, c), v in st["suggestions"].items()}
                    st["first_looks"] = {(rowmap.get(r, r), c): v for (r, c), v in st["first_looks"].items()}
                moved = [dict(g, rows=[rowmap.get(r, r) for r in g["rows"]]) for g in st["gathers"].values() if g["rows"]]
                st["gathers"] = {f"{g['rows'][0]}..{g['rows'][-1]}": dict(g, first=g["rows"][0]) for g in moved}
                st["wraps"] = {rowmap.get(k, k): dict(w, rows=[rowmap.get(r, r) for r in w["rows"]]) for k, w in st["wraps"].items()}
                st["holds"] = _moved_holds(st["holds"], rowmap)
                st["applies"] = _moved_applies(st["applies"], lambda r: rowmap.get(r, r))
                _adopt_structure(st, rd, rowmap, ev.get("carry", True), ev.get("kept_structure"))
                st["version"] += 1
            elif k == "correct":
                st["rows"][ev["row"]][ev["col"]] = ev["after"]
                corrected[(ev["row"], ev["col"])] = ev["after"]
                cmarked[(ev["row"], ev["col"])] = ev.get("marked")          # R53: what the corrector saw, with its formatting
                st["touched"].setdefault((ev["row"], ev["col"]), []).append(ev["n"])
                st["version"] += 1
            elif k == "rename":            # a column named wrongly (hectares under prod_*): its id changes from here on
                o, nw = ev["old"], ev["new"]
                for c in st["columns"]:
                    if c["id"] == o:
                        c.update(id=nw, name=ev.get("name") or nw)
                for cells in st["rows"].values():
                    if o in cells:
                        cells[nw] = cells.pop(o)
                ren = lambda d: {((r, nw) if c == o else (r, c)): v for (r, c), v in d.items()}
                corrected, st["touched"], st["key_edits"] = ren(corrected), ren(st["touched"]), ren(st["key_edits"])
                st["repeat_says"] = ren(st["repeat_says"])
                cmarked = ren(cmarked)
                for i in st["issues"].values():
                    if i.get("col") == o:
                        i["col"] = nw
                for h in st["header"]:
                    h["cols"] = [nw if x == o else x for x in h["cols"]]
                for spans in st["spans"].values():
                    for sp in spans:
                        sp["cols"] = [nw if x == o else x for x in sp["cols"]]
                        sp["anchor"] = nw if sp["anchor"] == o else sp["anchor"]
                for g in st["gathers"].values():
                    if (g.get("label") or {}).get("col") == o:
                        g["label"]["col"] = nw
                    for m in g.get("marks") or []:
                        m["col"] = nw if m.get("col") == o else m.get("col")
                st["holds"] = {f"{h['row']}/{nw if h['col'] == o else h['col']}": dict(h, col=nw if h["col"] == o else h["col"])
                               for h in st["holds"].values()}
                st.setdefault("renamed", {})[o] = nw
                now_ = st.setdefault("col_now", {})
                moved = [b for b, c in now_.items() if c == o]
                for b in moved:
                    now_[b] = nw
                if not moved and o not in now_:
                    now_[o] = nw            # a column the base reading did not have (a split's part) renamed
            elif k == "split_column":      # a column printed without rules read as one: its figures set out in the columns they are printed in
                o, new = ev["col"], list(ev["into"])
                at = next((i for i, c in enumerate(st["columns"]) if c["id"] == o), None)
                if at is not None:
                    names = list(ev.get("names") or new)
                    st["columns"][at:at + 1] = [{"id": n, "name": nm} for n, nm in zip(new, names)]
                    for rid, cells in st["rows"].items():
                        parts = (ev.get("cells") or {}).get(rid)
                        old = cells.pop(o, "")
                        if parts is None:
                            parts = [old] + [""] * (len(new) - 1) if old else [""] * len(new)
                        for n, v in zip(new, parts):
                            cells[n] = v
                            if v:
                                st["touched"].setdefault((rid, n), []).append(ev["n"])
                    corrected = {rc: v for rc, v in corrected.items() if rc[1] != o}
                    cmarked = {rc: m for rc, m in cmarked.items() if rc[1] != o}
                    for i in st["issues"].values():
                        if i.get("col") == o:          # a doubt on the merged cell stays with its line, on the first of the new columns
                            i["col"], i["split_from"] = (new[0] if new else None), o
                    for h in st["header"]:
                        if o in h["cols"]:
                            j = h["cols"].index(o)
                            h["cols"][j:j + 1] = new
                    st["header"] = [h for h in st["header"] if h["cols"]]       # a column moved to its own element takes its head along
                    for rid in list(st["spans"]):
                        for sp in st["spans"][rid]:
                            if o in sp["cols"]:
                                j = sp["cols"].index(o)
                                sp["cols"][j:j + 1] = new
                                if sp["anchor"] == o:
                                    sp["anchor"] = new[0] if new else (sp["cols"][0] if sp["cols"] else None)
                        st["spans"][rid] = [sp for sp in st["spans"][rid] if len(sp["cols"]) > 1 or sp.get("down")]
                        if not st["spans"][rid]:
                            st["spans"].pop(rid)
                    for g in st["gathers"].values():
                        if (g.get("label") or {}).get("col") == o:
                            g["label"]["col"] = new[0] if new else None
                        for m in g.get("marks") or []:
                            m["col"] = (new[0] if new else None) if m.get("col") == o else m.get("col")
                    st["holds"] = {f"{h['row']}/{new[0] if h['col'] == o else h['col']}": dict(h, col=new[0] if h["col"] == o else h["col"])
                                   for h in st["holds"].values() if h["col"] != o or new}
                    if ev.get("moved_to"):
                        st.setdefault("moved_columns", {})[o] = ev["moved_to"]
                    st.setdefault("split", {})[o] = new
                    (st.get("kept_columns") or {}).pop(o, None)
                st["version"] += 1
            elif k == "keep_column":       # a column whose cells hold several figures, accepted as one printed column, with the reason
                if ev.get("undo"):
                    (st.get("kept_columns") or {}).pop(ev["col"], None)
                else:
                    st.setdefault("kept_columns", {})[ev["col"]] = ev.get("reason") or ""
            elif k == "drop":              # a row the reading invented or split off (a footnote line kept as a row): not printed as a row
                st["rows"].pop(ev["row"], None)
                st["roles"].pop(ev["row"], None)
                st["spans"].pop(ev["row"], None)
                for ss in st["spans"].values():          # a span down rows no longer covers a dropped line
                    for sp in ss:
                        if ev["row"] in (sp.get("down") or []):
                            sp["down"] = [x for x in sp["down"] if x != ev["row"]]
                for g in list(st["gathers"].values()) + list(st["wraps"].values()):
                    g["rows"] = [x for x in g["rows"] if x != ev["row"]]
                st["applies"] = _moved_applies(st["applies"], lambda r: None if r == ev["row"] else r)
                st["holds"] = {k: dict(h, rows=[x for x in h["rows"] if x != ev["row"]],
                                       **({"of": [x for x in h["of"] if x != ev["row"]]} if h.get("of") else {}))
                               for k, h in st["holds"].items() if h["row"] != ev["row"]}
                corrected = {rc: v for rc, v in corrected.items() if rc[0] != ev["row"]}
                st["version"] += 1
            elif k == "issue":
                st["issues"][ev["id"]] = {**ev, "open": True, **({"cites": list(ev["cites"])} if ev.get("cites") else {})}
            elif k == "resolve":
                if ev["issue"] in st["issues"]:
                    iss = st["issues"][ev["issue"]]
                    iss.update(open=False, outcome=ev["outcome"], resolved_n=ev["n"])
                    if ev.get("fact"):          # R114: what the settlement rests on, as fields; one with none keeps the decision's
                        iss["fact"] = ev["fact"]
                    _add_codes(iss, ev)
                    _add_cites(iss, ev)
                    iss.setdefault("settlements", []).append(_settlement(ev))
            elif k == "resettle":          # R52: a closed doubt settled again when the understanding changed; the history is kept
                if ev["issue"] in st["issues"]:
                    iss = st["issues"][ev["issue"]]
                    iss.update(open=False, outcome=ev["outcome"], resolved_n=ev["n"], resettled=True)
                    if ev.get("fact"):          # R114
                        iss["fact"] = ev["fact"]
                    for axis in ("why", "evidence"):     # the new understanding replaces the codes it gives (misprint -> false-alarm)
                        if ev.get(axis):
                            iss[axis] = list(ev[axis])
                    _add_cites(iss, ev)
                    iss.setdefault("settlements", []).append(_settlement(ev))
            elif k == "cite":              # R52: citations added afterwards (a backfill, or an agent linking an explanation to the print)
                if ev.get("issue") in st["issues"]:
                    _add_cites(st["issues"][ev["issue"]], ev)
                elif ev.get("note"):
                    for nt in st["notes"]:
                        if nt["n"] == ev["note"]:
                            _add_cites(nt, ev)
            elif k == "reasons":           # R45: codes recorded on a doubt afterwards (a backfill, a recode): they replace that axis
                if ev["issue"] in st["issues"]:
                    iss = st["issues"][ev["issue"]]
                    _add_cites(iss, ev)
                    for axis in ("why", "evidence"):
                        if ev.get(axis) is not None:
                            iss[axis] = list(ev[axis])
                    if ev.get("text"):
                        iss["other_text"] = ev["text"]
            elif k == "decide":
                # a working decision on a doubt nobody has settled: what to use meanwhile, and why. The content is not changed.
                # Two separate questions: what is printed (the doubt), and what someone using the data might do
                # about it (the suggestion). Settling one does not settle the other.
                if ev["issue"] in st["issues"]:
                    iss = st["issues"][ev["issue"]]
                    claims = _person_settles(st, iss, ev)          # R122: a person's reading of the print is settle evidence too
                    iss.update(decision=ev["decision"], use=ev.get("use"), decided_by=ev["by"], settles=claims)
                    iss["confidence"] = ev.get("confidence")      # R123.4: the latest decision says how sure it is (None: no mark)
                    iss["fact"] = ev.get("fact")        # R114: the decision's fields; a decision in words alone replaces what was said before
                    iss["decided_at"] = ev.get("at")
                    _add_codes(iss, ev)
                    _add_cites(iss, ev)
                    st["suggestions"][(iss.get("row"), iss.get("col"))] = {
                        "text": ev["decision"], "value": ev.get("use"), "by": ev["by"], "issue": ev["issue"], "status": "not reviewed",
                        **({"confidence": ev["confidence"]} if ev.get("confidence") else {}),
                        **({"settles": claims} if claims else {}), **({"fact": ev["fact"]} if ev.get("fact") else {})}
            elif k == "waits":             # R110: the places of the book a doubt waits on (the latest record stands; [] withdraws)
                if ev.get("issue") in st["issues"]:
                    st["issues"][ev["issue"]]["waits_on"] = [{**w, "since": w.get("since") or ev.get("at")}
                                                                for w in ev.get("waits_on") or []]     # a backfill dates it from the words
            elif k == "first_look":        # R124: an agent's first look at a place (the readers on a close crop, the sums); no value changes
                st["first_looks"][(ev.get("row"), ev.get("col"))] = ev
                if ev.get("issue") in st["issues"]:
                    st["issues"][ev["issue"]]["first_look"] = ev
            elif k == "explain":           # R50: dig-a's attempt to explain a failing sum, joined to the doubt's detail; no value changes
                if ev["issue"] in st["issues"]:
                    iss = st["issues"][ev["issue"]]
                    iss["detail"] = {**(iss.get("detail") or {}), **ev["attempt"]}
            elif k == "suggestion":
                key = (ev.get("row"), ev.get("col"))
                if key in st["suggestions"]:
                    st["suggestions"][key].update(status=f"{ev['verdict']} by {ev['by']}", verdict=ev["verdict"])
            elif k == "figure":            # R56: a figure's description, number or caption set by an agent (`dig-a figures REF --shows …`)
                if st.get("figure") is not None:
                    st["figure"] = {**st["figure"], **{f: ev[f] for f in ("number", "caption", "shows") if f in ev},
                                    **({"shows_src": "ours", "shows_by": ev["by"]} if "shows" in ev else {})}
            elif k == "name":              # R46: the element's name for a reader: printed (number and title) or our own words
                st["name"], st["name_src"] = ev["name"], ev["src"]
            elif k == "retire":
                st["retired"] = ev.get("reason") or True
            elif k == "unretire":
                st.pop("retired", None)
            elif k == "repeat":                # R94: what an agent or a person says of repeat marks here (a cell, a column, the table)
                where = (ev.get("row"), ev.get("col"))
                if ev.get("says") is None:
                    st["repeat_says"].pop(where, None)          # back to dig-a's own reading
                else:
                    st["repeat_says"][where] = {"says": ev["says"], "value": ev.get("value"), "seen": ev.get("seen"), "by": ev.get("by"), "n": ev.get("n")}
            elif k == "key":                   # a set-aside footnote key corrected by a person or agent: None removes it
                st["key_edits"][(ev["row"], ev["col"])] = ev.get("key")
            elif k == "header":
                st["header"] = [dict(h, cols=list(h["cols"]), levels=list(h["levels"])) for h in ev["cells"]]
            elif k == "header_cell":
                c = ev["cell"]
                st["header"] = [h for h in st["header"] if not (h["levels"] == c["levels"] and h["cols"] == c["cols"])]
                if ev.get("op") != "remove":
                    st["header"].append(dict(c, cols=list(c["cols"]), levels=list(c["levels"])))
            elif k == "header_none":       # the print has no column head (`dig-a header REF --none`): a head recorded before is cleared;
                st["header"] = []          # a later header or header_cell event sets one again, in event order
            elif k == "block_add":       # a block the agent adds to the page's build where the reading gave none
                if ev["row"] not in st["rows"] and st["columns"]:
                    col = st["columns"][-1]["id"]
                    new, put = {}, ev.get("after") is None
                    if put:
                        new[ev["row"]] = {col: ev.get("text") or "▦"}
                    for rid, cells in st["rows"].items():
                        new[rid] = cells
                        if rid == ev.get("after"):
                            new[ev["row"]] = {col: ev.get("text") or "▦"}
                            put = True
                    if not put:
                        new[ev["row"]] = {col: ev.get("text") or "▦"}
                    st["rows"] = new
                    cur = st.setdefault("struct", {}).setdefault(ev["row"], {})
                    for key in ("part", "path", "part_rows"):
                        if ev.get(key) is not None:
                            cur[key] = ev[key]
                    if ev.get("role"):
                        st["roles"][ev["row"]] = {"role": ev["role"], "wide": False, "from": "event", "n": ev["n"],
                                                  **({"of": list(ev["of"])} if ev.get("of") else {})}
            elif k == "block":           # what the agent says of a block of the page: which part it is, which group it stands in
                if ev["row"] in st["rows"]:
                    cur = st.setdefault("struct", {}).setdefault(ev["row"], {})
                    for key in ("part", "path", "part_rows"):
                        if key in ev:
                            cur[key] = ev[key]
            elif k == "role":
                if ev["row"] in st["rows"]:
                    if ev.get("role"):
                        st["roles"][ev["row"]] = {"role": ev["role"], "wide": bool(ev.get("wide")), "from": "event", "n": ev["n"],
                                                  **({"of": list(ev["of"])} if ev.get("of") else {})}
                    else:
                        st["roles"].pop(ev["row"], None)
            elif k == "span":
                if ev["row"] in st["rows"]:
                    keep = [x for x in st["spans"].get(ev["row"], []) if not set(x["cols"]) & set(ev["cols"])]
                    if not ev.get("clear"):
                        keep.append({"cols": list(ev["cols"]), "anchor": ev["anchor"], "align": ev.get("align"), "from": "event", "n": ev["n"],
                                     **({"down": list(ev["down"])} if ev.get("down") else {})})
                    if keep:
                        st["spans"][ev["row"]] = keep
                    else:
                        st["spans"].pop(ev["row"], None)
            elif k == "brace":
                if ev.get("clear"):
                    for gid in [g for g, v in st["gathers"].items() if v["rows"][:1] == [ev["row"]] and v.get("label")]:
                        st["gathers"].pop(gid)
                elif ev["row"] in st["rows"]:
                    rows = list(ev["rows"])
                    st["gathers"][f"{rows[0]}..{rows[-1]}"] = {
                        "first": rows[0], "rows": rows, "marks": [{"kind": "brace", "col": None, "opens": None}],
                        "label": {"text": ev["label"], "col": None if ev.get("margin") else ev["col"],
                                  "place": "margin" if ev.get("margin") else "each"},
                        "n": ev["n"], "by": ev.get("by"), "seen": ev.get("seen")}
            elif k == "gather":
                if ev.get("clear"):
                    st["gathers"].pop(ev["id"], None)
                elif ev["row"] in st["rows"]:
                    rows = list(ev["rows"])
                    st["gathers"][f"{rows[0]}..{rows[-1]}"] = {
                        "first": rows[0], "rows": rows, "marks": None if ev.get("marks") is None else [dict(m) for m in ev["marks"]],
                        "label": dict(ev["label"]) if ev.get("label") else None, "n": ev["n"], "by": ev.get("by"), "seen": ev.get("seen")}
            elif k == "hold":            # a figure printed once for several lines (at a brace's point, between two lines): kept in its cell
                key = f"{ev['row']}/{ev['col']}"
                if ev.get("clear"):
                    st["holds"].pop(key, None)
                elif ev["row"] in st["rows"]:
                    st["holds"][key] = {"row": ev["row"], "col": ev["col"], "rows": list(ev["rows"]),
                                        "of": list(ev["of"]) if ev.get("of") else None, "n": ev["n"], "by": ev.get("by"), "seen": ev.get("seen")}
            elif k == "applies":
                if ev.get("clear"):
                    st["applies"].pop(ev["gather"], None)
                else:
                    st["applies"][ev["gather"]] = {"printed": list(ev["printed"]), "rows": list(ev["rows"]), "n": ev["n"], "by": ev.get("by"),
                                                   "seen": ev.get("seen"), "rule": ev.get("rule")}
            elif k == "wrap":
                if ev.get("clear"):
                    st["wraps"].pop(ev["row"], None)
                elif ev["row"] in st["rows"]:
                    st["wraps"][ev["row"]] = {"rows": list(ev["rows"]), "reads": ev.get("reads"), "n": ev["n"], "by": ev.get("by"),
                                              "seen": ev.get("seen")}
            elif k == "indent":
                cur = st["indents"].setdefault(ev["row"], {})
                if ev.get("level") is None:
                    cur.pop(ev["col"], None)
                else:
                    cur[ev["col"]] = {"level": int(ev["level"]), "by": ev.get("by"), "seen": ev.get("seen"), "n": ev["n"]}
                if not cur:
                    st["indents"].pop(ev["row"], None)
            elif k == "reach":
                if ev.get("clear"):
                    st["reaches"].pop(ev["row"], None)
                else:
                    st["reaches"][ev["row"]] = {"rows": list(ev["rows"]), "by": ev.get("by"), "seen": ev.get("seen"), "n": ev["n"]}
            elif k == "note" and ev.get("withdraws"):
                st["notes"] = [n for n in st["notes"] if n["n"] != ev["withdraws"]]     # kept in the log, no longer in force
            elif k == "note":
                st["notes"].append({**ev, **({"cites": list(ev["cites"])} if ev.get("cites") else {})})
        st["corrected"] = corrected
        st["indents"] = {r: v for r, v in st["indents"].items() if r in st["rows"]}
        st["reaches"] = {r: {**v, "rows": [x for x in v["rows"] if x in st["rows"]]} for r, v in st["reaches"].items() if r in st["rows"]}
        st["applies"] = _moved_applies(st["applies"], lambda r: r if r in st["rows"] else None)
        if version is None and st["kind"] == "table":
            from . import indent
            st["pin_at"] = indent.pointer(self, events)
        st["marked"] = _marked(st, base_marked, cmarked)
        _undo_closed_by_restoring(st)
        st["restored"] = _restored(st)
        return st

    def version(self) -> int:
        return sum(1 for e in self.events() if e["event"] in CHANGING)

    # ---- writing ----------------------------------------------------------

    def add_reading(self, kind: str, columns: list[dict], rows: list[dict], method: dict, by: str,
                    pdf_pages: list[int] | None = None, box=None, notes: str | None = None, header: list[dict] | None = None,
                    extra: dict | None = None) -> dict:
        """Keep a reading. The first one becomes the base; later ones wait to be
        compared and, if someone decides so, adopted. Rows may carry `role`, `wide` and `spans` and the reading a printed
        `header` (a typed table that records its structure: structure.py)."""
        src = lib.source(self.ref.slug)
        body = {"kind": kind, "columns": columns, "rows": rows, **({"header": header} if header else {}), **(extra or {})}
        rid = f"{lib.slugify(method.get('reader', 'r'), limit=16)}-{lib.sha256_bytes(repr(body).encode())[:8]}"
        path = self.dir / "readings" / f"{rid}.json"
        if not path.exists():
            lib.write_json(path, {"id": rid, "element": str(self.ref), "source_sha256": src["sha256"],
                                  "pdf_pages": pdf_pages or [self.ref.page], "box": box, "method": method,
                                  "made": lib.now(), "by": by, "notes": notes, **body})
        first = not any(e["event"] == "adopt" for e in self.events())
        self._append("reading", by, reading=rid, reader=method.get("reader"), model=method.get("model"))
        if first:
            self._append("adopt", by, reading=rid, reason="first reading")
        return self.reading(rid)

    def adopt(self, rid: str, reason: str, by: str, carry: bool | None = None, answers: list[str] | None = None) -> dict:
        """`answers`: the diagnoses (check:slip or agent:slip doubts) this adoption answers (R115); recorded with it, and only the
        differing cells they cover have their doubts closed as adopted: every other differing cell's doubt stays open."""
        new = self.reading(rid)
        st = self.state()
        rowmap = match_rows(st, new)
        if carry is None:       # by default a typed (imported) table is a fresh look and a machine reading inherits corrections
            carry = new["method"].get("reader") != "import"
        from . import slips
        covers = slips.covered([st["issues"][a] for a in answers or [] if a in st["issues"]], st)
        # c011: a doubt stays with its line, whatever its number in the adopted reading (issues_follow); a line the adopted reading
        # has no counterpart for takes nothing along: its own doubts are closed as superseded, saying so
        unmatched = [r for r in st["rows"] if r not in rowmap]
        on_gone = {i["id"]: i["row"] for i in st["issues"].values() if i["open"] and i.get("row") in unmatched}   # before any line moves
        # c048: a table typed afresh keeps the spans and roles recorded on the old base that still describe it (said, not silent)
        kept, dropped = ({}, []) if carry else structure_kept(st, new, rowmap)
        ev = self._append("adopt", by, reading=rid, reason=reason, replaces=st["base"],
                          rowmap={a: b for a, b in rowmap.items() if a != b} or None, **({} if carry else {"carry": False}),
                          **({"kept_structure": kept} if kept else {}), **({"dropped_structure": dropped} if dropped else {}),
                          **({"answers": list(answers)} if answers else {}), issues_follow=True,
                          **({"unmatched": unmatched} if unmatched else {}))
        for iss in self.open_issues():
            fb = iss.get("found_by", "")
            if fb == f"disagreement:{rid}":
                # the cell where the adopted reading differs: closed only where a diagnosis it answers covers it (R115: 8,167 such
                # doubts were closed 'adopted' in bulk before); the others stay open until evidence covers them
                if (iss.get("row"), iss.get("col")) in covers:
                    self.resolve(iss["id"], "adopted", by, note=f"n{ev['n']}: answers {', '.join(answers or [])}: {reason}")
                continue
            if iss["id"] in (answers or []):
                self.resolve(iss["id"], "corrected", by, note=f"n{ev['n']}: answered by adopting {rid}: {reason}")
                continue
            # doubts raised by comparing with, or checking, the old base no longer describe the content: they are raised afresh
            if fb.startswith(("disagreement:", "check:", "batch:")):
                self.resolve(iss["id"], "superseded", by, note=f"n{ev['n']}: {reason}")
            elif iss["id"] in on_gone:
                was = on_gone[iss["id"]]
                lab = label_of(st["columns"], st["rows"].get(was) or {})
                self.resolve(iss["id"], "superseded", by, note=f"n{ev['n']}: its line ({was} '{lab[:60]}') has no counterpart in the "
                             f"adopted reading {rid}: raise it again on the line it belongs to if it still holds")

        # where the new base and an earlier correction disagree, the correction is kept and the doubt recorded
        for (r, c), v in (st["corrected"].items() if carry else []):
            nr = rowmap.get(r)
            cell = next((x["cells"].get(c) for x in new["rows"] if x["id"] == nr), None)
            if cell is not None and cell != v:
                self.issue(nr, c, f"the newly adopted reading {rid} has '{cell}' where an earlier correction says '{v}'; the correction was kept",
                           by, found_by=f"adopt:{rid}", detail={"reading": cell, "correction": v})
        return ev

    def keys(self, st: dict | None = None) -> dict[tuple, str]:
        """Footnote keys the base reading set aside, {(row, col): key}, with later key edits applied."""
        st = st or self.state()
        out = {}
        col_now = st.get("col_now") or {}

        def now(c):         # a column renamed twice (a -> b -> c): its key is under c (iia c050: one step left it under b, a column gone)
            return col_now.get(c, c)
        base = self.reading(st["base"])
        # a reading whose columns were numbered after the reader keyed them (--number-columns before c050): a key under the slug of a
        # column's name ('1928_29_1932_33') is that column's (c01)
        by_name = {}
        for limit in (24, 48):          # the id `table` gave each name, duplicates suffixed _2, _3 (names were cut at 24 before)
            seen = set()
            for i, c in enumerate(base.get("columns") or []):
                cid = stem = lib.slugify(c.get("name") or "", f"c{i + 1:02d}", limit)
                k = 2
                while cid in seen:
                    cid, k = f"{stem}_{k}", k + 1
                seen.add(cid)
                by_name.setdefault(cid, c["id"])
        have = {c["id"] for c in base.get("columns") or []}
        for rid, marks in (base["method"].get("footnote_keys_moved_out") or {}).items():
            for col, key in marks.items():
                out[(rid, now(col if col in have else by_name.get(col, col)))] = key
        for cell, key in st.get("key_edits", {}).items():
            if key:
                out[cell] = key
            else:
                out.pop(cell, None)
        return out

    def retired_readings(self) -> dict[str, str]:
        """Readings taken out of use (a failed trial): {reading id: reason}. Kept, never deleted."""
        out = {}
        for e in self.events():
            if e["event"] == "retire_reading":
                out[e["reading"]] = e.get("reason") or "retired"
            elif e["event"] == "unretire_reading":
                out.pop(e["reading"], None)
        return out

    def reading_role(self, rid: str, st: dict | None = None, retired: set | None = None, rd: dict | None = None) -> str:
        """What a reading is to the current content: 'table' (the reading the table stands on), 'compared' (kept: aligned to the
        table line by line by content, it has a say on every cell it read there, readings_of_cell; R130: whatever its line or column
        count), 'set aside' (retired) or 'not aligned' (no line of it pairs with a line of the table: it has no say on a cell). One
        rule, for the comparison and for whoever shows it."""
        st = st or self.state()
        if rid == st["base"]:
            return "table"
        if rid in (self.retired_readings() if retired is None else retired):
            return "set aside"
        if st.get("kind", "table") != "table" or not st.get("rows"):
            return "compared"
        from . import aligned
        g = aligned.align(self, st, retired=set(retired) if retired is not None else None)["readings"].get(rid)
        return "compared" if g is None or g["values"] else "not aligned"

    def readings_of_cell(self, row: str, col: str, st: dict | None = None) -> dict[str, str]:
        """What every kept reading (not retired) says for a cell of the current content: {reading id: value}. R130: every reading has
        a say on the cells it read, found by aligning it to the table by content (aligned.py: lines by the figures they share, columns
        by the figures they hold, a line whose figures slid read under its shift), not only readings of the table's shape."""
        st = st or self.state()
        if row not in st["rows"]:
            return {}
        from . import aligned
        al = aligned.align(self, st)
        i = al["spine"]["rows"].index(row)
        if col not in al["spine"]["cols"]:
            return {}
        return aligned.said(al, i, al["spine"]["cols"].index(col))

    def correct(self, row: str, col: str, after: str, by: str, reason: str, seen: str | None,
                evidence: dict | None = None, expect: str | None = None, fact: dict | None = None, confidence: str | None = None) -> dict:
        from . import structure

        def build(existing):
            st = self.state(events=existing)
            if row not in st["rows"] or col not in st["rows"][row]:
                raise lib.DigaError(f"{self.ref} has no cell {row}/{col}")
            before = st["rows"][row][col]
            sp = next((x for x in st["spans"].get(row, []) if col in x["cols"] and col != x["anchor"]), None)
            if sp:
                raise lib.DigaError(f"{self.ref}/{row}/{col} is covered by the span {sp['cols'][0]}..{sp['cols'][-1]}, whose value is held in "
                                     f"{sp['anchor']}: fix that cell, or clear the span first (dig-a span {self.ref}/{row}/{sp['anchor']} --clear --seen …)")
            up = structure.below(st).get((row, col))
            if up:
                raise lib.DigaError(f"{self.ref}/{row}/{col} is covered by a value printed once on {up[0]} over the lines down to "
                                     f"{up[1]['down'][-1]}, held in {up[0]}/{up[1]['anchor']}: fix that cell, or clear the span first "
                                     f"(dig-a span {self.ref}/{up[0]}/{up[1]['anchor']} --clear --seen …)")
            if expect is not None and before != expect:
                raise lib.DigaError(f"{self.ref}/{row}/{col} is now '{before}', not '{expect}': someone changed it first; look again")
            if before == after:
                # c053 (docs/markup.md): --seen written with markup that differs from the cell's recorded marking changes the marking
                # only (an italic the reading missed, a superscript it read as plain); refused as before when that is the same too
                now = st.get("marked", {}).get((row, col))
                if not mk and now and seen is not None and seen.strip() == after:
                    # iia c053: --seen written plain, the very value, on a marked cell: the print shows no formatting, so the marking goes
                    return {"before": before, "marking_only": True, "marked_before": now}
                if not mk or mk == now:
                    raise lib.DigaError(f"{self.ref}/{row}/{col} already reads '{after}'"
                                         + (f", marked '{now}'" if now else "")
                                         + ("" if mk else f" (--seen '{seen}' with markup does not stand for '{after}')" if seen and markup_of(seen)
                                            else " (a change of formatting only is written in --seen with markup: docs/markup.md)"))
                return {"before": before, "marking_only": True, "marked_before": now}
            return {"before": before}
        mk = marked_of(seen, after).get("marked")
        ev = self._append("correct", by, build=build, row=row, col=col, after=after, reason=reason, seen=seen, evidence=evidence,
                          **({"marked": mk} if mk else {}), **_fact(fact), **({"confidence": confidence} if confidence else {}))
        if ev.get("marking_only"):        # the value stands: its doubts are about the value, not the formatting
            return ev
        for iss in self.open_issues(row, col):
            if "?" in after:        # held as illegible: the doubt and its decision stay open (French wave 3 H)
                continue
            if spans_beyond(iss, row, col):
                continue
            self.resolve(iss["id"], "corrected", by, note=f"n{ev['n']}: '{ev['before']}' -> '{after}'")
        return ev

    def issue(self, row: str | None, col: str | None, reason: str, by: str, found_by: str = "reader",
              detail: dict | None = None, why: list | None = None, evidence: list | None = None, cites: list | None = None,
              fact: dict | None = None, confidence: str | None = None, again: bool = False) -> dict | None:
        st = self.state()
        if row and row not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if col and col not in {c["id"] for c in st["columns"]}:
            raise lib.DigaError(f"{self.ref} has no column '{col}'")
        if self.same_doubt(row, col, found_by, detail, st, open_only=again):
            return None
        value = st["rows"][row].get(col) if row and col else None
        from . import reasons
        iid = f"i{sum(1 for e in self.events() if e['event'] == 'issue') + 1:03d}"
        why = reasons.union(why, reasons.why_of_check(found_by))      # R45: a check's doubt carries its code by itself
        return self._append("issue", by, id=iid, row=row, col=col, reason=reason, found_by=found_by,
                            value=value, at_version=st["version"], detail=detail, **_codes(why, evidence), **_cites(cites), **_fact(fact),
                            **({"confidence": confidence} if confidence else {}))

    def same_doubt(self, row: str | None, col: str | None, found_by: str = "reader", detail: dict | None = None,
                   st: dict | None = None, open_only: bool = False) -> dict | None:
        st = st or self.state()
        def same_line(iss):      # check:unclaimed raises one doubt per printed line, check:slip one per run: they differ by its key
            return found_by not in ("check:unclaimed", "check:slip") or (iss.get("detail") or {}).get("key") == (detail or {}).get("key")
        for iss in st["issues"].values():
            if iss["open"] and iss.get("row") == row and iss.get("col") == col and iss.get("found_by") == found_by and same_line(iss) \
                    and not is_person(iss.get("settles")):        # R122: a doubt a person's reading settled is no open question now
                return iss  # already raised by the same means
        if open_only:
            return None
        value = st["rows"][row].get(col) if row and col else None
        from . import reasons
        asks = set(reasons.why_of_check(found_by))      # what this means of finding asks about (check:sum: a sum that is off)
        gap = lambda d: round(d["printed"] - d["sum"], 6) if isinstance(d, dict) and isinstance(d.get("printed"), (int, float)) and isinstance(d.get("sum"), (int, float)) else None
        def same_gap(iss):       # where both say by how much the sum is off, it is the same question only when that is the same
            a, b = gap(iss.get("detail")), gap(detail)
            return a is None or b is None or a == b
        for iss in st["issues"].values():
            # someone already looked at this very doubt and let the value stand: do not raise it again while the value is the same.
            # The same question raised by another means counts (a sum that is off, found by the book's script or by an agent's own
            # adding and kept as a misprint, is not asked again when dig-a's check finds the same sum: Mappas pdf 28, 187)
            if (not iss["open"] and iss.get("row") == row and iss.get("col") == col and same_line(iss)
                    and (iss.get("found_by") == found_by or (asks and asks & set(iss.get("why") or []))) and same_gap(iss)
                    and (iss.get("outcome") in ("as printed", "not an error", "misprint kept") or kept_by_sum(iss, st, value))
                    and iss.get("value") == value):
                return iss
        return None

    def resolve(self, issue_id: str, outcome: str, by: str, note: str | None = None, seen: str | None = None,
                why: list | None = None, evidence: list | None = None, cites: list | None = None, fact: dict | None = None,
                proposed: dict | None = None) -> dict:
        st = self.state()
        if issue_id not in st["issues"] or not st["issues"][issue_id]["open"]:
            raise lib.DigaError(f"{self.ref} has no open issue '{issue_id}'")
        return self._append("resolve", by, issue=issue_id, outcome=outcome, note=note, seen=seen, **_codes(why, evidence), **_cites(cites),
                            **_fact(fact), **({"proposed": proposed} if proposed else {}))

    def check_cell(self, row: str, col: str, by: str, seen: str, note: str | None = None,
                   why: list | None = None, evidence: list | None = None, cites: list | None = None, fact: dict | None = None) -> dict:
        """A figure with no doubt on it, checked against the print and found as printed (c010: a second look at a figure the OCR reads
        otherwise left no mark without raising a doubt to settle it). The value checked is kept: the check holds while the cell holds it."""
        if not (seen or "").strip():
            raise lib.DigaError("a check against the print says what is printed (--seen)")
        def build(existing):
            st = self.state(events=existing)
            if row not in st["rows"] or col not in st["rows"][row]:
                raise lib.DigaError(f"{self.ref} has no cell {row}/{col}")
            return {"value": st["rows"][row][col]}
        return self._append("checked", by, build=build, row=row, col=col, outcome="as printed", seen=seen, note=note,
                            **_codes(why, evidence), **_cites(cites), **_fact(fact))

    def resettle(self, issue_id: str, outcome: str, by: str, note: str, seen: str | None = None,
                 why: list | None = None, evidence: list | None = None, cites: list | None = None, fact: dict | None = None) -> dict:
        """R52: settle a closed doubt again, with a new outcome and the reason the understanding changed (a 'misprint kept' that a
        footnote explains: 'not an error'). The earlier settlement stays in the log and in the doubt's `settlements`; the latest counts."""
        if not (note or "").strip():
            raise lib.DigaError("a resettlement says why the understanding changed (--note)")
        def build(existing):
            iss = self.state(events=existing)["issues"].get(issue_id)
            if iss is None:
                raise lib.DigaError(f"{self.ref} has no issue '{issue_id}'")
            if iss["open"]:
                raise lib.DigaError(f"{self.ref} {issue_id} is still open: settle it (dig-a confirm … --issue {issue_id}), not resettle it")
            if iss.get("outcome") in ("superseded", "adopted", "closes now", "corrected"):
                raise lib.DigaError(f"{self.ref} {issue_id} was closed as '{iss['outcome']}' (the value or the table changed): raise a new doubt instead")
            if iss.get("outcome") == outcome and not why and not evidence and not cites and not fact:
                raise lib.DigaError(f"{self.ref} {issue_id} is already settled as '{outcome}': give a new outcome, codes or --cites")
            return {"before": {"outcome": iss.get("outcome"), "why": iss.get("why"), "evidence": iss.get("evidence"), "n": iss.get("resolved_n")}}
        return self._append("resettle", by, build=build, issue=issue_id, outcome=outcome, note=note, seen=seen,
                            **_codes(why, evidence), **_cites(cites), **_fact(fact))

    def cite(self, cites: list, by: str, issue: str | None = None, note: int | None = None, source: str | None = None,
             auto: bool = False) -> dict | None:
        """R52: link a doubt (any state) or a note to what its explanation rests on, afterwards. Only citations not there yet are written."""
        st = self.state()
        if issue:
            if issue not in st["issues"]:
                raise lib.DigaError(f"{self.ref} has no issue '{issue}'")
            have = st["issues"][issue].get("cites") or []
        elif note:
            nt = next((x for x in st["notes"] if x["n"] == note), None)
            if nt is None:
                raise lib.DigaError(f"{self.ref} has no note n{note} in force")
            have = nt.get("cites") or []
        else:
            raise lib.DigaError("a citation is added to a doubt (--issue) or a note (--note-n)")
        new = [c for c in cites if cite_key(c) not in {cite_key(h) for h in have}]
        if not new:
            return None
        return self._append("cite", by, **({"issue": issue} if issue else {"note": note}), cites=new,
                            **({"source": source} if source else {}), **({"auto": True} if auto else {}))

    def decide(self, issue_id: str, decision: str, by: str, use: str | None = None, why: list | None = None, evidence: list | None = None,
               cites: list | None = None, settles: list | None = None, fact: dict | None = None, confidence: str | None = None) -> dict:
        # `settles` (R82): claims dig-a checked (settles.check) that leave one reading only: the doubt is not a question for a person
        # a suggestion may follow a settled doubt too: a misprint is settled as printed and still needs a value to use
        st = self.state()
        if issue_id not in st["issues"]:
            raise lib.DigaError(f"{self.ref} has no issue '{issue_id}'")
        refuse_over_person(self, st, st["issues"][issue_id], use, settles)
        return self._append("decide", by, issue=issue_id, decision=decision, use=use, **_codes(why, evidence), **_cites(cites),
                            **({"settles": settles} if settles else {}), **_fact(fact), **({"confidence": confidence} if confidence else {}))

    def waits(self, issue_id: str, waits_on: list, by: str, source: str | None = None) -> dict:
        """R110: the places of the book this doubt waits on (waits.parse): when one is read, the doubt goes back on its unit's refresh
        list. Replaces what the doubt waited on before; [] withdraws it."""
        if issue_id not in self.state()["issues"]:
            raise lib.DigaError(f"{self.ref} has no issue '{issue_id}'")
        return self._append("waits", by, issue=issue_id, waits_on=[dict(w) for w in waits_on], **({"source": source} if source else {}))

    def explain(self, issue_id: str, attempt: dict, by: str) -> dict | None:
        """R50: record dig-a's attempt to explain a sum doubt (what was tried, the one explanation found or none). It joins the
        doubt's detail; the content is not changed. Not written again when the same attempt is already there."""
        iss = self.state()["issues"].get(issue_id)
        if iss is None:
            raise lib.DigaError(f"{self.ref} has no issue '{issue_id}'")
        d = iss.get("detail") or {}
        if all(d.get(k) == attempt.get(k) for k in attempt):
            return None
        return self._append("explain", by, issue=issue_id, attempt=attempt, auto=True)

    def set_name(self, name: str, src: str, by: str, source: str | None = None, auto: bool = False) -> dict:
        """R46: a name a reader understands. `src` 'printed' (the table number and title as printed, may be shortened) or 'ours'
        (a short description in the agent's words)."""
        from . import names
        name = names.check(name, src)
        return self._append("name", by, name=name, src=src, **({"source": source} if source else {}), **({"auto": True} if auto else {}))

    def reason(self, issue_id: str, by: str, why: list | None = None, evidence: list | None = None, text: str | None = None,
               source: str | None = None, auto: bool = False, cites: list | None = None) -> dict:
        """R45: record (replace) the codes of a doubt afterwards: a backfill of the texts written before the codes, or a recode."""
        if issue_id not in self.state()["issues"]:
            raise lib.DigaError(f"{self.ref} has no issue '{issue_id}'")
        if why is None and evidence is None:
            raise lib.DigaError("give --why and/or --evidence")
        extra = {k: v for k, v in (("why", why), ("evidence", evidence), ("text", text), ("source", source)) if v is not None}
        return self._append("reasons", by, issue=issue_id, **extra, **_cites(cites), **({"auto": True} if auto else {}))

    def review_suggestion(self, row, col, verdict: str, by: str) -> dict:
        """A person's answer to a suggestion: 'accepted' or 'rejected'. Says nothing about what is printed."""
        if (row, col) not in self.state()["suggestions"]:
            raise lib.DigaError(f"{self.ref} has no suggestion on {row}/{col}")
        return self._append("suggestion", by, row=row, col=col, verdict=verdict)

    # ---- the faithful layer: header, roles, spans (structure.py) ------------------------------------------

    def set_header(self, cells: list[dict], by: str, reason: str | None = None) -> dict:
        from . import structure
        st = self.state()
        bad = structure.check_header(cells, st["columns"])
        if bad:
            raise lib.DigaError(f"{self.ref}: " + "; ".join(bad))
        return self._append("header", by, cells=cells, reason=reason)

    def header_cell(self, cell: dict, by: str, remove: bool = False, reason: str | None = None) -> dict:
        from . import structure
        st = self.state()
        if remove:
            if not any(h["levels"] == cell["levels"] and h["cols"] == cell["cols"] for h in st["header"]):
                raise lib.DigaError(f"{self.ref} has no header cell on line {cell['levels'][0]} over {structure.span_text(cell['cols'])}")
        else:
            rest = [h for h in st["header"] if not (h["levels"] == cell["levels"] and h["cols"] == cell["cols"])]
            bad = structure.check_header(rest + [cell], st["columns"])
            if bad:
                raise lib.DigaError(f"{self.ref}: " + "; ".join(bad))
        return self._append("header_cell", by, op="remove" if remove else "set", cell=cell, reason=reason)

    def set_block(self, row: str, by: str, reason: str | None = None, **what) -> dict:
        """Say of a block (a row of a text read as blocks) which part of the page it is (`part`: an element ref, None for none) and
        where it stands in the page's build (`path`: the groups it is inside, outermost first, [] for none). The agent's word stands
        over the reading's."""
        if row not in self.state()["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        return self._append("block", by, row=row, reason=reason, **{k: v for k, v in what.items() if k in ("part", "path", "part_rows")})

    def add_block(self, by: str, after: str | None, reason: str | None = None, **what) -> dict:
        """A block added to the page's build by the agent (the reading gave none there): after block `after` (None: first). `what`:
        part, part_rows, path, role, text."""
        st = self.state()
        if after is not None and after not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no block '{after}'")
        n = 1 + max([int(r[1:]) for r in st["rows"] if r[:1] == "a" and r[1:].isdigit()] or [0])
        return self._append("block_add", by, row=f"a{n:03d}", after=after, reason=reason,
                            **{k: v for k, v in what.items() if k in ("part", "part_rows", "path", "role", "text") and v is not None})

    def set_role(self, row: str, role: str | None, by: str, wide: bool = False, reason: str | None = None, of: list | None = None) -> dict:
        from . import structure
        rows = self.state()["rows"]
        if row not in rows:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if role is not None and role not in structure.ROLES:
            raise lib.DigaError(f"a role is one of {', '.join(structure.ROLES)}, not '{role}'")
        if of and role != "mean":
            raise lib.DigaError("--of names the lines a mean is taken over: only with --as mean")
        bad = [x for x in of or [] if x not in rows or x == row]
        if bad or (of is not None and len(of) < 2):
            raise lib.DigaError(f"--of {', '.join(bad) or ','.join(of or [])}: two or more other lines of {self.ref} (r001..r005, or r001,r003)")
        return self._append("role", by, row=row, role=role, wide=bool(wide) if role else None, reason=reason, **({"of": list(of)} if of else {}))

    def set_span(self, row: str, cols: list[str], by: str, seen: str | None, align: str | None = None, anchor: str | None = None,
                 reason: str | None = None, down: list[str] | None = None) -> dict:
        """One printed value across `cols` and, with `down`, over the lines below `row` too (a brace, a figure printed once
        for several lines). Held once, at row/anchor."""
        from . import structure
        def build(existing):
            st = self.state(events=existing)
            if row not in st["rows"]:
                raise lib.DigaError(f"{self.ref} has no row '{row}'")
            if len(cols) < 2 and not down:
                raise lib.DigaError("a span covers two or more columns side by side, or two or more lines (--down)")
            missing = [r for r in down or [] if r not in st["rows"]]
            if missing:
                raise lib.DigaError(f"{self.ref} has no row {', '.join(missing)}")
            taken = structure.covered(st)
            for r in down or []:
                for c in cols:
                    if (r, c) in taken:
                        raise lib.DigaError(f"{r}/{c} is already covered by another span: clear it first")
            return {"anchor": structure.span_anchor(st, row, cols, anchor, down)}
        return self._append("span", by, build=build, row=row, cols=cols, align=align, seen=seen, reason=reason,
                            **({"down": list(down)} if down else {}))

    def set_gather(self, row: str, last: str | None, by: str, seen: str | None, label: str | None = None, col: str | None = None,
                   place: str | None = None, marks: list | None = None, reason: str | None = None, clear: bool = False) -> dict:
        from . import structure
        st = self.state()
        if row not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if clear:
            ids = [g for g, v in st["gathers"].items() if v["rows"][:1] == [row] and (not last or v["rows"][-1] == last)]
            if not ids:
                raise lib.DigaError(f"{self.ref}/{row} begins no recorded mark or label over lines (dig-a structure {self.ref} lists them)")
            if len(ids) > 1:
                raise lib.DigaError(f"{self.ref}/{row} begins {len(ids)} ({', '.join(ids)}): --through the last line of the one to clear")
            return self._append("gather", by, id=ids[0], clear=True, seen=seen, reason=reason)
        if not last:
            raise lib.DigaError("--through rMMM: the last line the mark encloses (a mark gathers two lines or more)")
        rows = [row] + structure.rows_down(st, row, last)
        ids = [c["id"] for c in st["columns"]]
        lab = None
        if (label or "").strip():
            place = place or ("margin" if col is None else "in")
            if place not in structure.PLACES:
                raise lib.DigaError(f"where the label is printed: one of {', '.join(structure.PLACES)}, not '{place}'")
            if place == "margin":
                col = None
            elif col not in ids:
                raise lib.DigaError(f"the label '{label.strip()}' is printed in a column: name it (one of {', '.join(ids)}), or say --margin "
                                     "where it stands outside every column of the table")
            lab = {"text": label.strip(), "col": col, "place": place}
        elif place:
            raise lib.DigaError("--label: the words printed at the mark's point, where they are not a cell of the table")
        if marks is not None:
            marks = [structure.check_mark(m, ids) for m in marks]
        if lab is None and marks is None:
            raise lib.DigaError("say what is printed: the mark (--mark brace:COLUMN:right, or --mark none where the label is set beside its "
                                 "lines with no mark) and/or the label at its point (--label TEXT, in a column or --margin)")
        return self._append("gather", by, row=row, rows=rows, label=lab, marks=marks, seen=seen, reason=reason)

    def set_hold(self, row: str, col: str, rows: list[str] | None, by: str, seen: str | None, of: list[str] | None = None,
                 reason: str | None = None, clear: bool = False) -> dict:
        """A figure printed once for several lines (at a brace's point, between two lines, over several blocks): it stays in the cell
        (row, col) it is stored in, held for `rows`; `of` the lines it is taken over where they are not those (docs/faithful.md)."""
        st = self.state()
        if row not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if col not in [c["id"] for c in st["columns"]]:
            raise lib.DigaError(f"{self.ref} has no column '{col}' ({', '.join(c['id'] for c in st['columns'])})")
        if clear:
            if f"{row}/{col}" not in st["holds"]:
                raise lib.DigaError(f"{self.ref}/{row}/{col} is held for no lines (dig-a structure {self.ref} lists what is)")
            return self._append("hold", by, row=row, col=col, clear=True, seen=seen, reason=reason)
        rows = [r for r in rows or []]
        bad = [r for r in rows + list(of or []) if r not in st["rows"]]
        if bad:
            raise lib.DigaError(f"{self.ref} has no row '{bad[0]}'")
        if len(rows) < 2:
            raise lib.DigaError("a figure held for lines is printed once for two lines or more: give the lines it stands beside")
        if row not in rows:
            raise lib.DigaError(f"{row}/{col} is stored on a line the figure is not printed beside ({rows[0]}..{rows[-1]}): store it on the "
                                 f"line it stands level with, or the one above where it stands between two (dig-a move), then hold it")
        if not str(st["rows"][row].get(col) or "").strip():
            raise lib.DigaError(f"{row}/{col} is blank: the figure is held in the cell it is stored in (dig-a move it there first)")
        clash = [h for h in st["holds"].values() if h["col"] == col and h["row"] != row and set(h["rows"]) & set(rows)
                 and (h.get("of") or h["rows"]) == (of or rows)]
        if clash:
            h = clash[0]
            raise lib.DigaError(f"{h['row']}/{col} is already held for {h['rows'][0]}..{h['rows'][-1]} over the same lines: one figure is "
                                 "printed once for them (--of says which lines each of two figures is taken over)")
        return self._append("hold", by, row=row, col=col, rows=rows, of=list(of) if of else None, seen=seen, reason=reason)

    def set_applies(self, gid: str, last: str | None, by: str, seen: str | None, clear: bool = False) -> dict:
        from . import numfmt, structure
        st = self.state()
        if clear:
            if gid not in st["applies"]:
                raise lib.DigaError(f"{self.ref}: nothing is recorded of the lines {gid} applies to")
            return self._append("applies", by, gather=gid, clear=True, seen=seen)
        g = structure.group_of(st, gid)
        if last not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{last}'")
        order = list(st["rows"])
        if order.index(last) < order.index(g["rows"][-1]):
            raise lib.DigaError(f"--through {last}: the lines a label applies to take in all the lines it is printed beside, through {g['rows'][-1]} at least")
        rows = [g["rows"][0]] + structure.rows_down(st, g["rows"][0], last)
        why = structure.applies_problem(st, gid, rows, numfmt.of(self.ref.slug))
        if why:
            raise lib.DigaError(f"{gid} through {last}: {why}")
        return self._append("applies", by, gather=gid, printed=list(g["rows"]), rows=rows, seen=seen, rule=structure.APPLIES_RULE)

    def set_wrap(self, row: str, last: str | None, by: str, seen: str | None, reads: str | None = None, clear: bool = False) -> dict:
        from . import structure
        st = self.state()
        if row not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if clear:
            if row not in st["wraps"]:
                raise lib.DigaError(f"{self.ref}/{row} begins no name printed over several lines")
            return self._append("wrap", by, row=row, clear=True, seen=seen)
        if reads not in (None,) + structure.WRAP_READS:
            raise lib.DigaError(f"--reads: {' or '.join(structure.WRAP_READS)} (said after a look at the book's legend or other editions), not '{reads}'")
        if not last:
            raise lib.DigaError("--through rMMM: the last printed line of the name (a name over two lines or more)")
        rows = [row] + structure.rows_down(st, row, last)
        held = structure.figure_rows(st, rows)
        if len(held) != 1:
            raise lib.DigaError(f"a name printed over several lines holds one line of figures: {', '.join(rows)} hold figures on "
                                 + (", ".join(held) if held else "none") + " (a label printed once for several lines of figures is "
                                 f"dig-a brace {self.ref}/{row} --through {last} … instead)")
        return self._append("wrap", by, row=row, rows=rows, reads=reads, seen=seen)

    def set_indent(self, row: str, col: str, level: int | None, by: str, seen: str | None) -> dict:
        st = self.state()
        if row not in st["rows"]:
            raise lib.DigaError(f"{self.ref} has no row '{row}'")
        if col not in [c["id"] for c in st["columns"]]:
            raise lib.DigaError(f"{self.ref} has no column '{col}'")
        return self._append("indent", by, row=row, col=col, level=level, seen=seen)

    def set_reach(self, row: str, rows: list[str] | None, by: str, seen: str | None) -> dict:
        st = self.state()
        bad = [r for r in [row] + list(rows or []) if r not in st["rows"]]
        if bad:
            raise lib.DigaError(f"{self.ref} has no row {', '.join(bad)}")
        if rows is None:
            return self._append("reach", by, row=row, clear=True, seen=seen)
        return self._append("reach", by, row=row, rows=list(rows), seen=seen)

    def clear_span(self, row: str, col: str, by: str, seen: str | None, reason: str | None = None) -> dict:
        from . import structure
        st = self.state()
        sp = next((x for x in st["spans"].get(row, []) if col in x["cols"]), None)
        if not sp:
            up = structure.below(st).get((row, col))
            if up:
                row, sp = up
        if not sp:
            raise lib.DigaError(f"{self.ref}/{row}/{col} is not covered by a span")
        return self._append("span", by, row=row, cols=sp["cols"], clear=True, seen=seen, reason=reason)

    def note(self, row: str | None, col: str | None, text: str, by: str, cites: list | None = None, about: str | None = None,
             issue: str | None = None) -> dict:
        """A note on a cell, a line (col None) or the whole table (row None). `about="print"` (R83): a note on what the print itself
        shows where it does not agree with itself (a total that is not the sum of its lines, two figures that cannot both be right);
        `cites` name the other cells it involves, so the one note is found from each of them. `issue`: the doubt it records the answer
        to (R124: a sum gap no line explains, noted as the print's own)."""
        return self._append("note", by, row=row, col=col, text=text, **_cites(cites), **({"about": about} if about else {}),
                            **({"issue": issue} if issue else {}))

    def first_look(self, row: str | None, col: str | None, by: str, verdict: str, said: str, issue: str | None = None,
                   tried: list | None = None, read: dict | None = None) -> dict:
        """R124: what an agent's first look at a place found (`dig-a first-look`): the readers on a close crop of the cell, the sums it is
        in. `verdict`: agree (the readers read the value the table holds), sum (a sum closes with it), look (nothing settled it: the
        agent's eye, then a person), print (a sum gap no line explains: the print's own). No value changes; it holds while the cell
        holds the value it was made on."""
        st = self.state()
        value = st["rows"].get(row, {}).get(col) if row and col and row in st["rows"] else None
        return self._append("first_look", by, row=row, col=col, value=value, verdict=verdict, said=said,
                            **({"issue": issue} if issue else {}), **({"tried": list(tried)} if tried else {}),
                            **({"read": dict(read)} if read else {}))

    def open_issues(self, row=None, col=None) -> list[dict]:
        out = [i for i in self.state()["issues"].values() if i["open"]]
        if row:
            out = [i for i in out if i.get("row") == row and (col is None or i.get("col") in (col, None))]
        return out


def spans_beyond(iss: dict, row: str, col: str) -> bool:
    d = iss.get("detail") or {}
    if iss.get("col") is not None or not isinstance(d, dict):
        return False
    rows, cols = set(d.get("rows") or []), set(d.get("cols") or [])
    return bool(rows - {row}) or bool(cols - {col})


# ---- comparing and presenting ---------------------------------------------

def markup_of(seen: str | None) -> bool:
    """Whether a --seen holds markup (docs/markup.md)."""
    from . import markup
    return markup.has_markup(seen)


def marked_of(seen: str | None, after: str) -> dict:
    """R53: a correction's --seen written with markup ('*1 251*') that stands for the new value records it as the cell's `marked`
    text: {"marked": seen}, else {}."""
    from . import markup
    if seen and markup.has_markup(seen) and markup.agrees(seen, after):
        return {"marked": seen.strip()}
    return {}


def _marked(st: dict, base_marked: dict, cmarked: dict) -> dict[tuple, str]:
    """R53 (docs/markup.md): the printed formatting of the current cells, {(row, col): marked}, only where the print is formatted. From
    the base reading, renamed columns followed; a corrected cell takes the marked text its correction gave, else none (its old marking
    described the old value). Kept only while it still stands for the cell's value (markup.agrees). Columns whose name changed lose
    their `marked` name."""
    from . import markup
    col_now = st.get("col_now") or {}

    def col(c):         # the base column's id now, renames applied in order (judge 0aec: chaining took b -> a -> label wrongly)
        return col_now.get(c, c)
    out = {}
    for r, cells in base_marked.items():
        for c, m in cells.items():
            out[(r, col(c))] = m
    for rc in st["corrected"]:
        out.pop(rc, None)
        if cmarked.get(rc):
            out[rc] = cmarked[rc]
    for c in st["columns"]:
        if c.get("marked") and markup.plain(c["marked"]).strip() != (c.get("name") or "").strip():
            c.pop("marked")
    return {(r, c): m for (r, c), m in out.items() if c in st["rows"].get(r, {}) and markup.agrees(m, st["rows"][r][c])}


def _cites(cites) -> dict:
    """R52: the citation field of an event, only when given."""
    return {"cites": [dict(c) for c in cites]} if cites else {}


def cite_key(c: dict) -> tuple:
    return (c.get("kind"), c.get("ref"), c.get("row"), c.get("col"), c.get("mark"), tuple(c.get("cols") or ()), tuple(c.get("levels") or ()))


def _add_cites(target: dict, ev: dict) -> None:
    """R52: an event's citations join the doubt's (or note's), each once."""
    if not ev.get("cites"):
        return
    have = list(target.get("cites") or [])
    keys = {cite_key(c) for c in have}
    for c in ev["cites"]:
        if cite_key(c) not in keys:
            have.append(dict(c))
            keys.add(cite_key(c))
    target["cites"] = have


def _settlement(ev: dict) -> dict:
    """One settlement of a doubt (a resolve, or a later resettle), for its history."""
    return {k: ev.get(k) for k in ("n", "event", "outcome", "by", "at", "note", "seen", "why", "evidence", "cites", "before", "fact")
            if ev.get(k) is not None}


def _fact(fact: dict | None) -> dict:
    """R114: the fields of what an agent records about a figure (facts.py), on its event."""
    return {"fact": fact} if fact else {}


def _add_codes(iss: dict, ev: dict) -> None:
    """R45: a decide or resolve event's codes join the doubt's (a doubt raised as faint, decided from the row identity)."""
    for axis in ("why", "evidence"):
        if ev.get(axis):
            iss[axis] = list(dict.fromkeys(list(iss.get(axis) or []) + list(ev[axis])))


def label_of(cols: list[dict], cells: dict, fmt=None) -> str:
    """A row's printed label: its first cell (a name, or a year), and any
    further words before the figures begin. It is how two readings of one
    table recognise each other's rows."""
    from .checks import number
    parts = []
    for i, c in enumerate(cols):
        v = (cells.get(c["id"]) or "").strip()
        if i == 0 or (v and number(v, fmt) is None and v != "-"):
            parts.append(v)
        elif v:
            break
    return " ".join(p for p in parts if p)[:80]


def _norm(s: str) -> str:
    """A label reduced to what identifies the line: no accents, no footnote
    keys or marks, no dot leaders or punctuation."""
    import re
    import unicodedata
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\(?\b[0-9a-z]\)|[*§$†{}]", " ", s.lower())
    return "".join(ch for ch in s if ch.isalnum())


def match_rows(st: dict, other: dict, fmt=None) -> dict[str, str]:
    """Which row of another reading is each current row: by position when the
    shapes agree, else by aligning the two sequences of printed labels (so a
    repeated label, like a year, pairs with its counterpart in order, and a
    label read slightly differently still pairs with the row in its place)."""
    import difflib
    mine = list(st["rows"])
    theirs = [r["id"] for r in other["rows"]]
    a = [_norm(label_of(st["columns"], st["rows"][r], fmt)) for r in mine]
    b = [_norm(label_of(other["columns"], r["cells"], fmt)) for r in other["rows"]]
    if len(mine) == len(theirs):
        # same count is not same rows: a reading that dropped one line and invented another pairs every line after the drop
        # wrongly by position (French p227 right scored 97% wrong; paired by label, 10 cells). Keep position unless the
        # labels align better.
        by_labels = _align_labels(mine, theirs, a, b)
        same_pos = sum(1 for x, y in zip(a, b) if x and x == y)
        ia, ib = {m: i for i, m in enumerate(mine)}, {t: i for i, t in enumerate(theirs)}
        same_lab = sum(1 for m, t in by_labels.items() if a[ia[m]] and a[ia[m]] == b[ib[t]])
        return by_labels if same_lab > same_pos + 1 else dict(zip(mine, theirs))
    return _align_labels(mine, theirs, a, b)


def _align_labels(mine: list, theirs: list, a: list, b: list) -> dict[str, str]:
    import difflib
    out = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.update(zip(mine[i1:i2], theirs[j1:j2]))
        elif tag == "replace" and i2 - i1 == j2 - j1:   # same place, label read a little differently
            out.update((mine[i1 + k], theirs[j1 + k]) for k in range(i2 - i1)
                       if difflib.SequenceMatcher(None, a[i1 + k], b[j1 + k]).ratio() >= 0.6)
    return out


def match_cols(st: dict, other: dict) -> dict[str, str]:
    theirs = [c["id"] for c in other["columns"]]
    mine = [c["id"] for c in st["columns"]]
    if len(mine) == len(theirs):
        return dict(zip(mine, theirs))
    named = {c: c for c in mine if c in theirs}
    if len(named) * 2 < min(len(mine), len(theirs)):
        # the readers named the columns differently (a typed table, a column renamed to what the page prints, a strip box): compare by
        # position, label column first, as `quality` compares figures in line order (Indisch c029: '0/44 columns matched')
        return dict(zip(mine, theirs))
    return named


def slid_lines(st: dict, other: dict, rowmap: dict, colmap: dict, fmt=None) -> dict[str, dict]:
    """The lines another reading set a column or two over against the column map, as `dig-a readings` finds them (aligned._line_shift:
    under that shift most of the line's figures stand in their cells): {row: {"shift": k, "row": their line, "cols": {col: their col, or None where the
    shift leaves the reading no figure}}}, the figure columns only (labels do not slide; k > 0: the reading has the line k columns to
    the right of the table). Either may be the one that slid it: the reading (each figure set under its neighbour's heading) or the
    table, from a first reading a later one reads right."""
    from . import aligned, typed as T
    mcols = [c["id"] for c in st["columns"]]
    tcols = [c["id"] for c in other["columns"]]
    cm = {a: tcols.index(colmap[c]) for a, c in enumerate(mcols) if colmap.get(c) in tcols}
    theirs = {r["id"]: r["cells"] for r in other["rows"]}
    mine = {r: [str((st["rows"][r] or {}).get(c) or "") for c in mcols] for r in rowmap}
    figcols = {a for a in cm if any(T.figure_cell(line[a], a, fmt) for line in mine.values())}
    tfig = {cm[a] for a in figcols}          # a figure column never slides into a label column
    out = {}
    for r, orow in rowmap.items():
        their = [str(theirs[orow].get(c) or "") for c in tcols]
        k = aligned._line_shift(mine[r], their, cm, fmt)
        if k:
            out[r] = {"shift": k, "row": orow, "cols": {mcols[a]: (tcols[cm[a] + k] if cm[a] + k in tfig else None) for a in figcols}}
    return out


def differences(st: dict, other: dict, fmt=None, keys: dict | None = None, looked=None, find_slid: bool = False) -> dict:
    """Cells where another reading says something else than the current content, every line compared in place (by the one column
    map). `find_slid`: also the lines the reading slid a column or two against that map ("slid", slid_lines). The comparison stays in
    place even there: which of the two slid the line, the table or the reading, the shift does not say, so a caller says the slide
    (one doubt for the line, a mark on the card) and never lets it hide a figure that differs."""
    from . import printed
    rowmap, colmap = match_rows(st, other, fmt), match_cols(st, other)
    theirs = {r["id"]: r["cells"] for r in other["rows"]}
    moved = (other.get("method") or {}).get("footnote_keys_moved_out") or {}
    keys, looked = keys or {}, looked or ()
    try:
        slid = slid_lines(st, other, rowmap, colmap, fmt) if find_slid else {}
    except Exception:          # noqa: BLE001  (a line that cannot be measured is not said slid)
        slid = {}
    diffs = []
    for r, orow in rowmap.items():
        for c, oc in colmap.items():
            a, b = (st["rows"][r].get(c) or "").strip(), (theirs[orow].get(oc) or "").strip()
            pa = printed.read(a, keys.get((r, c)), fmt=fmt, looked=(r, c) in looked)
            pb = printed.read(b, (moved.get(orow) or {}).get(oc), fmt=fmt)
            parts = printed.differ(pa, pb)
            if parts:
                diffs.append({"row": r, "col": c, "current": a, "other": b, "parts": list(parts), "doubt": list(printed.doubt(pa, pb))})
    # a line with a label and no figures (a heading one reader kept and another left out) is not a difference worth a doubt
    def has_figures(cols, cells):
        import re
        vals = [(cells.get(c["id"]) or "").strip() for c in cols[1:]]
        years = re.compile(r"(1[6-9]|20)\d\d([-/ ]+\d{2,4})*")       # a line of years heads columns: it is not data
        return any(any(ch.isdigit() for ch in v) and not years.fullmatch(v) for v in vals)
    lonely = [f"{r['id']} '{label_of(other['columns'], r['cells'], fmt)}'" for r in other["rows"]
              if r["id"] not in rowmap.values() and has_figures(other["columns"], r["cells"])]
    missing = [f"{r} '{label_of(st['columns'], st['rows'][r], fmt)}'" for r in st["rows"]
               if r not in rowmap and has_figures(st["columns"], st["rows"][r])]
    return {"diffs": diffs, "only_other": lonely, "only_current": missing, "rows_matched": len(rowmap), "rows_current": len(st["rows"]), "rows_other": len(other["rows"]),
            "cols_matched": len(colmap), "cols_current": len(st["columns"]), "cols_other": len(other["columns"]), "slid": slid}


def differences_in_figures(st: dict, other: dict, fmt=None, keys: dict | None = None, looked=None) -> dict:
    """Compare two readings by their rows of figures alone, in order, ignoring
    labels: for a second reader whose digits are good but whose labels are not."""
    import difflib
    from . import printed
    keys, looked = keys or {}, looked or ()
    moved = (other.get("method") or {}).get("footnote_keys_moved_out") or {}

    def figures(cols, cells, rid, held):
        return [printed.read(cells.get(c["id"]) or "", held.get((rid, c["id"])), fmt=fmt, looked=(rid, c["id"]) in looked)
                for c in cols[1:]]

    def theirs_held(rid):
        return {(rid, c): k for c, k in (moved.get(rid) or {}).items()}
    mine = [(r, figures(st["columns"], c, r, keys)) for r, c in st["rows"].items()]
    mine = [(r, f) for r, f in mine if any(p.digits for p in f)]
    theirs = [(r["id"], figures(other["columns"], r["cells"], r["id"], theirs_held(r["id"]))) for r in other["rows"]]
    theirs = [(r, f) for r, f in theirs if any(p.digits for p in f)]
    a, b = ["|".join(p.digits for p in f) for _, f in mine], ["|".join(p.digits for p in f) for _, f in theirs]
    vcols = [c["id"] for c in st["columns"][1:]]
    diffs, only_current, only_other = [], [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                (rid, f), (_, g) = mine[i1 + k], theirs[j1 + k]
                for n, (x, y) in enumerate(zip(f, g)):
                    parts = [p for p in printed.differ(x, y) if p in printed.FIGURE_PARTS]
                    if parts:
                        diffs.append({"row": rid, "col": vcols[n], "current": x.text, "other": y.text, "parts": parts, "doubt": parts})
        else:
            only_current += [f"{r} {' '.join(x.digits or '∅' for x in f)}" for r, f in mine[i1:i2]]
            only_other += [f"{r} {' '.join(x.digits or '∅' for x in f)}" for r, f in theirs[j1:j2]]
    return {"diffs": diffs, "only_other": only_other, "only_current": only_current, "rows_matched": len(mine) - len(only_current),
            "rows_current": len(mine), "rows_other": len(theirs), "cols_matched": len(vcols), "cols_current": len(vcols),
            "cols_other": len(other["columns"]) - 1}


def to_csv(st: dict, ref_prefix: str | None = None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    cols = [c["id"] for c in st["columns"]]
    w.writerow((["_ref"] if ref_prefix else ["row"]) + cols)
    for rid, cells in st["rows"].items():
        w.writerow([f"{ref_prefix}/{rid}" if ref_prefix else rid] + [cells.get(c, "") for c in cols])
    return buf.getvalue()


def from_csv(path: Path) -> tuple[list[dict], list[dict]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.reader(f)
        rows, lines = [], []
        for r in rd:
            rows.append(r)
            lines.append(rd.line_num)          # the file's line where the record ends (a quoted field may span lines)
    if not rows:
        raise lib.DigaError(f"{path} is empty")
    if rows[0] and rows[0][0] in ("row", "_ref"):      # a CSV written by dig-a show or export: its first column is the row address, not data
        rows = [r[1:] for r in rows]
    # c045 (iia-1938-39 pdf 312-317): a row with more fields than the header was cut to the header's width without a word, and 8 titles
    # lost what followed a comma. Refused, every such row named with its line and what would be lost
    n = len(rows[0])
    over = [(ln, r[n:]) for ln, r in zip(lines[1:], rows[1:]) if len(r) > n]
    if over:
        raise lib.DigaError(
            f"{path}: {len(over)} row{'s' if len(over) != 1 else ''} with more fields than the header's {n}, nothing recorded: "
            + "; ".join(f"line {ln}: extra {', '.join(repr(x) for x in extra)}" for ln, extra in over[:8]) + (" …" if len(over) > 8 else "")
            + " (a comma inside a value needs the value in double quotes; a column missing from the header goes in it)")
    return table(rows[0], rows[1:])


def table(header: list[str], body: list[list[str]], prefix: str = "r") -> tuple[list[dict], list[dict]]:
    """Columns and rows in the stored shape, with safe unique column ids."""
    cols, seen = [], set()
    for i, name in enumerate(header):
        cid = base = lib.slugify(name, f"c{i + 1:02d}", 48)      # 48: a name cut at 24 made refs hard to guess (French --columns); columns of older elements keep their ids
        k = 2
        while cid in seen:
            cid, k = f"{base}_{k}", k + 1
        seen.add(cid)
        cols.append({"id": cid, "name": str(name)})
    rows = []
    for i, r in enumerate(body):
        r = ["" if v is None else str(v).strip() for v in r] + [""] * (len(cols) - len(r))
        rows.append({"id": f"{prefix}{i + 1:03d}", "cells": {c["id"]: r[j] for j, c in enumerate(cols)}})
    return cols, rows




def _note_column(token: str, ids: list[str], header: list[str]) -> str | None:
    """The column a `// @token note` means: its id; else the printed name (any case); else `cNN`, the NNth column counting the
    label as c01 (what the draft's ids look like when the typed header names its columns differently)."""
    if token in ids:
        return token
    low = [str(h).strip().lower() for h in header]
    if token.lower() in low:
        return ids[low.index(token.lower())]
    m = re.fullmatch(r"c(\d+)", token)
    if m and 1 <= int(m.group(1)) <= len(ids):
        return ids[int(m.group(1)) - 1]
    return None


def from_lines(text: str, header: list[str], extras: dict | None = None, brackets: str = "key") -> tuple[list[dict], list[dict], dict[str, str]]:
    """A table typed as compact lines. `label | v v v` (or tab-separated; without a bar the label is the words before
    the first figure); `_` is a blank cell, `...` and `-` are kept as printed; `# Heading` is a line with a label and no cells;
    `// text` ends a line with a note on it. Every cell line must have exactly len(header)-1 cells, so a dropped column is an error here.
    Returns columns, rows and {row id: note}.

    What `dig-a show --lines` prints comes back whole (a round trip loses nothing): a cell `20.217[2)]` is the figure 20.217 with
    the footnote key `2)` set aside beside it (any key of marks, marks.tokens: `4[3) *]`, `5[6,7)]`, `9[12) 13)]`; a label
    `Chile[2)]`, a heading `# Asia[1)]`, an empty cell `_[4)]`; `12[sic]` and `66[±]` are no keys and stay as typed; a cell whose own
    text ends in what reads as a key is closed with `[]`: `95[(39)][]` is the cell `95[(39)]`; `\\n` is a newline in a cell), and a note after `//` that starts `@column ` is a note on that cell, not on the
    row (several notes: `// note // @c02 note`). Pass a dict as `extras` to receive {"keys": {row: {column: key}},
    "cell_notes": [(row, column, text)], "header": [cells]}; without it the key stays in the cell and a cell note becomes a row note.

    The faithful layer (structure.py, docs/faithful.md): `^1 TEXT = first..last` lines are the printed header; `{total} …` at the
    start of a line records the row's role (`{item wide}`: its label spans the width); `# text` is a heading across the table
    (role section, full width) and `#{item} text` an item heading; a cell `50{span=2,centre}` is one value printed across
    2 columns and counts as 2 cells (`{span=2,centre,@2}`: held in the 2nd). A row with no figures typed `label | _ | _` has no
    role recorded (a row of dots the reader left blank is not a heading: Mulhall c029). Roles and spans go on the rows (row["role"], row["wide"], row["spans"]).

    Project step 14: `brackets="value"` (import --brackets value, or source.json "brackets": "value") keeps a bracketed number after a
    figure, `95[(39)]`, in the cell as printed (Indisch: the page's own footnote says bracketed figures are counts; 302 cells had to be
    fixed back by hand); other keys (`2)`, `*`, `a)`) are still set aside. A label `Java{down=3}` is one label printed for 3 lines (a
    brace); `_` as a label is a blank one. With one value column the whole rest of the line is the cell (`Java | 1 446`)."""
    from . import marks as MK, structure
    body, notes = [], {}
    keys, cell_notes = {}, []
    meta: list[dict] = []           # per row: role, wide, spans
    cols0 = table(header, [])[0]
    ids = [c["id"] for c in cols0]
    head_cells = []
    n = len(header) - 1
    for k, line in enumerate(text.splitlines(), 1):
        line, _, note = line.partition("//")
        line = line.strip()
        if not line:
            continue
        if line.startswith("^"):
            head_cells.append(structure.parse_header_line(line, cols0))
            continue
        info: dict = {}
        if line.startswith("#"):
            rest_line = line.lstrip("#").strip()
            m = structure.ROLE_PREFIX.match(rest_line)
            info = {"role": m.group("role") if m else "section", "wide": True}      # a heading line: its label spans the width
            if m:
                rest_line = rest_line[m.end():]
            cells = [rest_line.strip()] + [""] * n
            if extras is not None:                    # a heading with its key ('# Asia[1)]'), a newline in it written '\\n'
                cells[0], hk = MK.from_lines_cell(cells[0].replace("\\n", "\n"))
                if hk:
                    keys.setdefault(f"r{len(body) + 1:03d}", {})[ids[0]] = hk
        else:
            m = structure.ROLE_PREFIX.match(line)
            if m:
                info = {"role": m.group("role"), "wide": bool(m.group("wide"))}
                line = line[m.end():]
            if "|" in line or "\t" in line:
                parts = [x.strip() for x in re.split(r"\||\t", line)]
                label, rest = parts[0], (parts[1:] if len(parts) > 2 else ([parts[1]] if n == 1 else parts[1].split())) if len(parts) > 1 else []
                if n == 1 and len(parts) > 2:         # one value column: the rest of the line is the cell, a bar in it as printed
                    rest = [re.split(r"\||\t", line, maxsplit=1)[1].strip()]
            else:
                toks = line.split()
                i = next((i for i, t in enumerate(toks) if t in ("_", "-", "...") or re.search(r"\d", t)), len(toks))
                label, rest = " ".join(toks[:i]), toks[i:]
                if n == 1 and len(rest) > 1:          # one value column: '1 446' is one figure, not two cells
                    rest = [" ".join(rest)]
            flat, spans, gath = [], [], []
            pre, label = structure.gather_prefixes(label)
            gath += [dict(g, col=ids[0], line=k) for g in pre]
            lsm = structure.span_suffix(label)
            if lsm:                                   # a label printed once for several lines: 'Java{down=3}'
                if lsm["n"] > 1 or lsm["down"] < 2:
                    raise lib.DigaError(f"line {k}: a label takes only {{down=N}} with N >= 2 ('{label}')")
                spans.append((0, 1, lsm["align"], 1, lsm["down"], lsm.get("marks")))
                label = label[:lsm["start"]].strip()
            if label == "_":
                label = ""
            for t in rest:
                pre, t = structure.gather_prefixes(t)
                gath += [dict(g, col=ids[min(len(flat) + 1, len(ids) - 1)], line=k) for g in pre]
                sm = structure.span_suffix(t)
                if sm:
                    w, dn = sm["n"], sm["down"]
                    if w < 2 and dn < 2:
                        raise lib.DigaError(f"line {k}: a span covers 2 or more columns or 2 or more lines ('{t}')")
                    j = len(flat) + 1                          # the column index (label = 0)
                    at = sm["at"]
                    if not 1 <= at <= w:
                        raise lib.DigaError(f"line {k}: '@{at}' in '{t}' names no column of the span (1..{w})")
                    spans.append((j, w, sm["align"], at, dn, sm.get("marks")))
                    flat += [""] * (at - 1) + [t[:sm["start"]].strip()] + [""] * (w - at)
                else:
                    flat.append(t)
            rest = ["" if t == "_" else t for t in flat]
            if len(rest) != n:
                raise lib.DigaError(f"line {k} ('{line[:50]}') has {len(rest)} cells, the columns have {n}: write _ for a blank cell"
                                     + (" (a {span=N} cell counts as N)" if spans else ""))
            if extras is not None:
                # every key show --lines writes comes back (marks.from_lines_cell): `4[3) *]`, `5[6,7)]`, `_[4)]` (an empty cell),
                # `Chile[2)]` (a label); `95[(39)][]` is a cell whose own text ends in brackets, kept as typed; `\\n` a newline in a cell
                for j, v in enumerate([label] + rest):
                    v = v.replace("\\n", "\n")
                    m2 = MK.key_after(v)
                    if j and m2 and brackets == "value" and re.fullmatch(r"\(\d+\)", m2[1]):
                        text, key = v, None            # a bracketed count printed after the figure: the cell as printed
                    else:
                        text, key = MK.from_lines_cell(v)
                    if j:
                        rest[j - 1] = text
                    else:
                        label = text
                    if key:
                        keys.setdefault(f"r{len(body) + 1:03d}", {})[ids[j]] = key
            if spans:
                info["spans"] = [{"cols": ids[j:j + w], "anchor": ids[j + at - 1], "align": al, "line": k,
                                  **({"down": [f"r{len(body) + 1 + d:03d}" for d in range(1, dn)]} if dn > 1 else {}),
                                  **({"marks": [structure.check_mark(x, ids) for x in mk]} if mk is not None else {})}
                                 for j, w, al, at, dn, mk in spans if j + w <= len(ids)]
                for sp in info["spans"]:
                    if "marks" in sp and not sp.get("down"):
                        raise lib.DigaError(f"line {k}: a mark encloses lines: give it with {{down=N}} on the value at its point")
            if gath:
                for g in gath:
                    if g["n"] < 2:
                        raise lib.DigaError(f"line {k}: a mark or label gathers 2 lines or more ({{gather=N}}, N >= 2)")
                    if g["marks"] is not None:
                        g["marks"] = [structure.check_mark(x, ids) for x in g["marks"]]
                    if g["label"] is None and g["marks"] is None:
                        raise lib.DigaError(f"line {k}: {{gather={g['n']}}} says nothing: give the label before it, a mark (mark=brace:COL:right) or nomark")
                    if g["label"] is None and g["place"] != "in":
                        raise lib.DigaError(f"line {k}: '{g['place']}' places a label: write the label's words before {{gather=…}}")
                info["gathers"] = [{"rows": [f"r{len(body) + 1 + d:03d}" for d in range(g["n"])], "line": g["line"], "marks": g["marks"],
                                    "label": {"text": g["label"], "col": None if g["place"] == "margin" else g["col"], "place": g["place"]}
                                    if g["label"] else None} for g in gath]
            cells = [label] + rest
        body.append(cells)
        meta.append(info)
        rid = f"r{len(body):03d}"
        for piece in (x.strip() for x in note.split("//")):
            if not piece:
                continue
            m = re.match(r"@(\S+)\s+(.*)$", piece, re.S) if extras is not None else None
            col = _note_column(m.group(1), ids, header) if m else None
            if col:
                cell_notes.append((rid, col, m.group(2).strip()))
            else:
                notes[rid] = (notes[rid] + " // " + piece) if rid in notes else piece
    cols, rows = table(header, body)
    by_id = {r["id"]: r for r in rows}
    for r, info in zip(rows, meta):
        if info.get("role"):
            r["role"], r["wide"] = info["role"], info["wide"]
        if info.get("spans"):
            for sp in info["spans"]:
                line = sp.pop("line")
                for d in sp.get("down") or []:
                    if d not in by_id:
                        raise lib.DigaError(f"line {line}: '{{down={len(sp['down']) + 1}}}' runs past the last line of the table")
                    held = [c for c in sp["cols"] if (by_id[d]["cells"].get(c) or "").strip()]
                    if held:
                        raise lib.DigaError(f"line {line}: the value is printed once down to {sp['down'][-1]}, so the lines below write _ "
                                             f"in its column{'s' if len(sp['cols']) > 1 else ''}; {d} holds "
                                             + ", ".join(repr(by_id[d]["cells"][c]) for c in held))
            r["spans"] = info["spans"]
        for g in info.get("gathers") or []:
            if g["rows"][-1] not in by_id:
                raise lib.DigaError(f"line {g['line']}: '{{gather={len(g['rows'])}}}' runs past the last line of the table")
            r.setdefault("gathers", []).append({k: v for k, v in g.items() if k != "line"})
    bad = structure.check_header(head_cells, cols)
    if bad:
        raise lib.DigaError("header lines: " + "; ".join(bad))
    if extras is not None:
        extras.update(keys=keys, cell_notes=cell_notes, header=head_cells)
    return cols, rows, notes


def from_text_lines(text: str) -> tuple[list[dict], list[dict], dict[str, str]]:
    """Printed text typed as plain lines, one row per line in a single `text` column: no header, no bars, no figures to count.
    A leading `# ` is dropped (it is what table lines use for a heading) and `// note` ends a line with a note on it."""
    body, notes = [], {}
    for line in text.splitlines():
        line, _, note = line.partition("//")
        line = re.sub(r"^#+\s*", "", line.strip())
        if not line:
            continue
        body.append([line])
        if note.strip():
            notes[f"r{len(body):03d}"] = note.strip()
    cols, rows = table(["text"], body)
    return cols, rows, notes


def all_elements(slug: str, retired: bool = False, pages=None) -> list[Element]:
    """The elements of a source; a retired one (a trial, a mistake) is left out unless asked for: it is kept, never deleted.
    `pages`: only the elements of these pdf pages (a unit's recheck read the whole book four times per unit: 1.4 s each on Mulhall)."""
    root = lib.source_dir(slug) / "pages"
    name = lib.source(slug)["slug"]
    out = []
    logs = sorted(root.glob("*/*/events.jsonl")) if pages is None else sorted(l for p in set(pages) for l in root.glob(f"{int(p):04d}/*/events.jsonl"))
    for log in logs:
        el = Element(lib.Ref(name, int(log.parent.parent.name), log.parent.name))
        if retired or not el.state().get("retired"):
            out.append(el)
    return out
