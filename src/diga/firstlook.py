"""R124: doubts reach an agent first, whatever raised them.

A figure the page's OCR reads otherwise (R41) and a doubt raised because two readings differ (the OCR check, the readers, a typed
figure) are places for an agent to look, never a person's question by themselves. A sum dig-a tried to explain and found nothing for
(R50) waits for the agent with the readers' reads of the total and its lines; only the agent, after looking at the print, notes it as
the print disagreeing with itself (R83: `first-look --in-print iNNN --seen`), else it reaches a person with what was tried (judge c948). `dig-a first-look REF` is the agent's first look at each such
place of a table:

  1. the sums: a sum of the table that closes with the figure as printed settles a disagreement (a decision with the claim dig-a
     checks, R82: restored from evidence, asked of nobody); R132: so does any believed sum the cell is in that closes with the
     table's value and with no other value named for it (a block that goes on over pages, a block of rounded figures: the cell's
     one evidence, aligned.evidence), on a figure with no doubt too: the look is recorded, no doubt is raised;
  2. the readers on a close crop of the cell (`dig-a crossread`, both reader families): where they read the figure the table holds,
     the place is recorded as looked at and agreed (no check against the print, R108); a doubt it was raised for closes 'closes now';
  3. what neither settles stays a doubt, with what was tried recorded on it (`first_look`): the agent's eye next, then a person;
  4. a sum gap nothing explains: the readers on a close crop of its total and lines, what they read recorded on the doubt. The R83 note
     ("the print disagrees with itself") is the agent's, written only after looking at the print (`dig-a first-look REF --in-print
     iNNN --seen "…"`); else the agent decides, and a person sees it with what was tried (judge c948).

What reaches a person (viewer: "To check") is what an agent looked at and could not settle; the OCR's list stays in view as
information. `route` is the one rule, used by the viewer, hand-in and the refresh list.
"""
from __future__ import annotations

from . import explain, lib, numfmt, reasons

# check codes (reasons.toml) of a doubt raised because two readings of the place differ: the page's OCR (pin), another reading
# (readers: disagreement:, adopt:, …), a figure an agent typed against the vision model (typed)
AGENT_FIRST = ("pin", "readers", "typed")

WHY = {
    "figure": "the OCR reads it otherwise: an agent looks first (the readers on a close crop, the sums)",
    "disagreement": "raised because two readings differ: an agent looks first (the readers on a close crop, the sums)",
    "sum gap": "a sum nothing dig-a tried explains: an agent looks first (the readers on a close crop of the total and its lines)",
    "sum gap seen": "a sum nothing dig-a tried explains, the readers asked: an agent looks into it on the print (several misreads, a line missing, an error of the print) and records what it finds, or leaves it for a person",
    "decision": "raised by a check; no agent has looked at it yet",
}


def disagreement(i: dict) -> bool:
    """Was this doubt raised because two readings of the place differ (and for nothing else)?"""
    return reasons.check_of(i.get("found_by")) in AGENT_FIRST


def _cell(st: dict, row, col):
    return (st["rows"].get(row) or {}).get(col) if row and col else None


def looked(st: dict, i: dict | None = None, row: str | None = None, col: str | None = None) -> dict | None:
    """The first look in force on a doubt or a cell: the doubt's own (`first_look`, or the readers' crossread a check:typed doubt was
    raised with, R111), else the cell's while it holds the value it was made on. None when no agent has looked yet."""
    if i is not None:
        if i.get("first_look"):
            return i["first_look"]
        if (i.get("detail") or {}).get("crossread"):
            return {"verdict": "look", "said": "the readers on a crop of the cell", "read": (i["detail"]["crossread"] or {}).get("read")}
        row, col = i.get("row"), i.get("col")
    if not (row and col):
        return None
    ev = (st.get("first_looks") or {}).get((row, col))
    if ev and ev.get("value") == _cell(st, row, col):
        return ev
    return None


def noted(st: dict, i: dict) -> dict | None:
    """The note on the print (R83) an agent wrote, having looked at the print (`seen`), that records this doubt's sum gap as the
    print's own, while in force."""
    return next((n for n in st.get("notes") or [] if n.get("about") == "print" and n.get("issue") == i["id"] and n.get("seen")), None)


def sum_gap(st: dict, i: dict) -> bool:
    """A sum doubt on a clear figure that nothing dig-a tried explains (explain.nothing_explains). Not one dig-a could not try (no sum
    of it on the page, R50 norel): nothing was tried there (judge c948: mappas p212 r012 22.070 was a misread)."""
    v = _cell(st, i.get("row"), i.get("col"))
    return v is not None and "?" not in str(v) and explain.nothing_explains(i)


def route(st: dict, i: dict) -> tuple[str, str | None]:
    """Where an open doubt (not restored, not answered by a person) waits: ('person', None), ('agent', why) or ('print', None).
    'print': a sum gap noted as the print's own (shown "In the print"). 'agent': a disagreement no first look has been through, a
    sum gap not noted yet, or a check's doubt no agent decided. 'person': the rest (an agent's own doubt, one a first look left)."""
    if sum_gap(st, i):
        if noted(st, i):
            return "print", None
        if not looked(st, i):
            return "agent", "sum gap"
        # the readers were asked: the agent's eye next (the note, or a decision that leaves it for a person with what was tried)
        fl = looked(st, i)
        decided_after = i.get("decision") and str(i.get("decided_at") or "") >= str(fl.get("at") or "")
        return ("person", None) if decided_after else ("agent", "sum gap seen")
    if disagreement(i) and i.get("col") and i.get("row") in st["rows"] and not looked(st, i):     # a cell's: a whole line's or table's layout is no crop
        return "agent", "disagreement"
    if str(i.get("found_by") or "").startswith("check") and not i.get("decision"):
        return "agent", "decision"
    return "person", None


def places(el, st: dict | None = None) -> list[dict]:
    """The places of an element that wait for an agent's first look, as the viewer lists them: [{kind: figure | disagreement | sum gap
    | sum gap seen (the readers asked, the agent's eye next),
    row, col, issue, value, ocr}]. [] for an element whose pin is missing or stale as far as figures go (the pin kind lists those)."""
    from . import viewer
    att, _ = viewer.element_attention(el)
    out = []
    for e in att:
        k = e.get("first")
        if not k or e.get("done") or e.get("restored"):
            continue
        out.append({"kind": k, "row": e.get("row"), "col": e.get("col"), "issue": e.get("id") if e["kind"] == "doubt" else None,
                    "value": e.get("value"), "ocr": e.get("ocr")})
    return out


def say_place(p: dict) -> str:
    return (f"{p['row']}/{p['col']} {p['value']!r}" if p.get("row") and p.get("col") else (p.get("row") or "the table")) + \
        (f" OCR {p['ocr']!r}" if p.get("ocr") else "") + (f" {p['issue']}" if p.get("issue") else "") + f" ({p['kind']})"


def crossread_available():
    """dig-a's crossread (R108); one place to reach it, so tests can stand in for the readers."""
    from . import crossread
    return crossread


def _read_of(it: dict) -> tuple[dict, str, bool]:
    """What the readers read on the crop ({reader: text}), said in words, and whether both families answered."""
    v = it.get("vlm") or {}
    o = {k: t for k, t in (it.get("ocr") or {}).items() if isinstance(t, str)}
    read = ({"vision model": v["text"]} if "text" in v else {}) | o
    words = "; ".join([f"the vision model '{v['text']}'" if "text" in v else "the vision model gave nothing"]
                      + [f"{k} '{t}'" for k, t in o.items()])
    return read, words, "text" in v and bool(o)


def _sum_cells(i: dict) -> list[tuple[str, str]]:
    """The lines of a sum doubt's sum, as cells (rows down a column, or columns across its line), from dig-a's attempt."""
    d = i.get("detail") or {}
    r, c = i.get("row"), i.get("col")
    if d.get("axis") == "columns":
        return [(r, m) for m in d.get("members") or []]
    # (a sum over pages, R132: the lines on a part before are that part's cells, pN/part/rNNN: not read through this table)
    return [(m, d.get("member_col") or c) for m in d.get("members") or [] if "/" not in str(m)]


def _sum_gap_look(el, by: str, p: dict, i: dict, by_cell: dict, res: dict) -> None:
    """Record what the readers read of a sum gap's total and lines (judge c948): nothing is settled, noted or decided here."""
    st = el.state()
    cells = [(p["row"], p["col"])] + _sum_cells(i)
    items = [by_cell.get(x) or {} for x in cells]
    if not all(_read_of(it)[2] or it.get("verdict") == "agree" for it in items[:1]):
        res["unread"] += 1
        res["items"].append({"place": p, "done": "unread", "said": "the readers could not be asked about the total"})
        return
    differ = []
    for (r, c), it in zip(cells, items):
        read = _read_of(it)[0]
        stored = str(_cell(st, r, c) or "")
        others = sorted({v for v in read.values() if v and v != stored})
        if others:
            differ.append(f"{r}/{c} '{stored}' read {', '.join(repr(v) for v in others)}")
    d = i.get("detail") or {}
    lines = [f"{r}/{c} '{_cell(st, r, c)}'" for r, c in cells[1:]]
    gap = (f"the total {p['row']}/{p['col']} prints {_cell(st, p['row'], p['col'])} where its {len(lines)} lines add to {explain.fmt(d['sum'])}"
           + (f" (a gap of {explain.fmt(d['printed'] - d['sum'])})" if isinstance(d.get("printed"), (int, float)) else "")
           if isinstance(d.get("sum"), (int, float)) else f"the sum at {p['row']}/{p['col']} does not close")
    steps = [t.get("label") or t.get("step") for t in d.get("tried") or []]
    said = (f"{gap}; its lines: {', '.join(lines[:12])}{' …' if len(lines) > 12 else ''}. dig-a tried {'; '.join(steps) or 'nothing'}: "
            "nothing explains it alone. On a close crop the readers read "
            + (("otherwise: " + "; ".join(differ[:6]) + (" …" if len(differ) > 6 else "")) if differ
               else f"the total and its {len(cells) - 1} lines as the table holds them")
            + ". Open: several misreads, a line missing or taken in, an error of the print; what the print shows decides")
    tried = [t.get("label") or t.get("step") for t in d.get("tried") or []] + ["both reader families on a close crop of the total and its lines"]
    el.first_look(p["row"], p["col"], by, "look", said, issue=i["id"], tried=tried, read=_read_of(items[0])[0])
    res["look"] += 1
    res["items"].append({"place": p, "done": "look", "said": said})


def in_print(el, issue_id: str, seen: str, by: str) -> dict:
    """The agent looked at the print of a sum gap the first look went through, and the print itself disagrees: the R83 note (naming
    the total and its parts, what was seen) and the doubt decided so. Refused for any other doubt, without --seen, or before the
    first look."""
    from . import cite
    st = el.state()
    i = st["issues"].get(issue_id)
    if not i or not i["open"]:
        raise lib.DigaError(f"{el.ref} has no open doubt {issue_id}")
    if not sum_gap(st, i):
        raise lib.DigaError(f"{el.ref} {issue_id} is no sum gap nothing explains (an open sum doubt on a clear figure for which dig-a's "
                             "attempt found nothing): settle or decide it as usual")
    if not looked(st, i):
        raise lib.DigaError(f"the readers have not been asked about {issue_id}'s total and lines yet: dig-a first-look {el.ref}")
    if not (seen or "").strip():
        raise lib.DigaError("say what the print shows, total and lines (--seen): the note rests on your look at the print")
    d = i.get("detail") or {}
    text = (f"The print disagrees with itself here: the total prints {_cell(st, i['row'], i['col'])}"
            + (f" where its parts add to {explain.fmt(d['sum'])}" if isinstance(d.get("sum"), (int, float)) else "")
            + f". Nothing dig-a tried explains it; the readers and a look at the print read it so: {seen.strip()}")
    cells = [f"{r}/{c}" for r, c in _sum_cells(i)]
    cites = cite.parse_many(el.ref, st, cells) if cells else None
    ev = el._append("note", by, row=i["row"], col=i["col"], text=text, about="print", issue=issue_id, seen=seen.strip(),
                    **({"cites": [dict(x) for x in cites]} if cites else {}))
    el.decide(issue_id, "the print disagrees with itself: noted on the print after a look at it", by, why=["sum-off"], evidence=["close-look"])
    return ev


# True two-family DigaSuite verification labels (excludes zoom_confirmed_vlm, where DigaCellNet disagreed with DigaVLM).
DIGA_SUITE_TWO_FAMILY = frozenset({
    "both_families_agree",
    "sum_and_cell",
    "zoom_confirmed_cell",
})


def _can_shortcircuit_diga_suite(el, st: dict, fmt, ev: dict, p: dict, i: dict | None, printed: str, cache: dict) -> bool:
    """Whether a place may skip crop crossread on DigaSuite's two-family verification.

    Strictly limited to OCR-only figures or open check:pin doubts (never disagreement:/check:typed doubts),
    true two-family agreement (both_families_agree, sum_and_cell, zoom_confirmed_cell), and no failing sum
    through the cell. Figures holding a book lookalike digit short-circuit only when both_families_agree
    reaches conf >= 0.95 and every non-empty OCR candidate is ocr_noise or canonically agrees with the figure.
    """
    r, c, iid = p["row"], p["col"], p["issue"]
    is_pin_place = (
        p["kind"] == "figure"
        or (i is not None and bool(i.get("open")) and str(i.get("found_by") or "").startswith("check:pin"))
    )
    if not is_pin_place:
        return False
    if any(
        o.get("open")
        and o.get("row") == r
        and o.get("col") == c
        and o.get("id") != iid
        and not str(o.get("found_by") or "").startswith("check:pin")
        for o in (st.get("issues") or {}).values()
    ):
        return False
    vb = ev["verified_by"].get((r, c))
    try:
        conf = float(ev["confidence"].get((r, c)) or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    base_v = ev["base_cells"].get((r, c), "").strip()
    p_strip = printed.strip()
    if not (
        ev["boxes_reliable"]
        and p_strip
        and "?" not in printed
        and base_v == p_strip
        and vb in DIGA_SUITE_TWO_FAMILY
        and conf >= 0.90
    ):
        return False
    from . import crossread, pin
    if "side_cells" not in cache:
        side = pin.load(el, st)
        cache["side_cells"] = {
            (x["row"], x["col"]): x
            for x in (side.get("cells") or [])
            if isinstance(x, dict) and x.get("row") and x.get("col")
        } if side and not side.get("stale") else {}
    sc = cache["side_cells"].get((r, c)) or {}
    sc_is_noise = sc.get("status") == "ocr_noise"
    sc_tok = str(sc.get("token") or "").strip()
    raw_cands: list[tuple[str, bool]] = []
    det = (i.get("detail") or {}) if i is not None else {}
    for tok, from_page_ocr in (
        (p.get("ocr"), True),
        (det.get("token"), True),
        (i.get("use") if i is not None else None, False),
        (sc.get("token"), True),
    ):
        s = str(tok or "").strip()
        if s:
            is_noise = bool(from_page_ocr and sc_is_noise and (not sc_tok or s == sc_tok))
            raw_cands.append((s, is_noise))
    for ck, cv in (sc.get("crop") or {}).items():
        if ck == "dpi":
            continue
        vals = cv.values() if isinstance(cv, dict) else (cv,)
        for v in vals:
            s = str(v or "").strip()
            if s:
                raw_cands.append((s, False))
    cands: list[str] = []
    cand_noise: dict[str, bool] = {}
    for s, is_noise in raw_cands:
        if s == p_strip:
            continue
        if s not in cands:
            cands.append(s)
            cand_noise[s] = is_noise
        else:
            cand_noise[s] = cand_noise[s] and is_noise
    if "lookalikes" not in cache:
        cache["lookalikes"] = crossread.lookalikes(el.ref.slug) or {}
    looks = cache["lookalikes"]
    if looks and any(ch in looks for tok in (printed, *cands) for ch in crossread.key(tok)):
        calibrated = (
            vb == "both_families_agree"
            and conf >= 0.95
            and all(cand_noise.get(tok, False) or crossread.agrees(printed, tok, fmt) for tok in cands)
        )
        if not calibrated:
            return False
    if "tol" not in cache:
        try:
            cache["tol"] = (lib.source(el.ref.slug) or {}).get("sum_tolerance")
        except Exception:          # noqa: BLE001
            cache["tol"] = None
    sums = crossread.arithmetic(st, r, c, [printed, *cands], fmt, cache["tol"])
    if sums:
        tried = {x: n for x, n in sums.items() if x != crossread.HELD}
        if printed in tried:
            best = min(tried.values())
            if tried[printed] > best:
                return False
            if crossread.HELD in sums and tried[printed] > sums[crossread.HELD]:
                return False
        elif tried:
            return False
    return True


def _prep_element(el, by: str) -> tuple[dict, list, list, list[tuple[str, str]]]:
    """Run arithmetic explanations and sum settlement for one element, returning cells needing crop crossread."""
    from . import pin, settles
    res = {"places": 0, "sum": 0, "agree": 0, "look": 0, "eye": 0, "unread": 0, "explained": 0, "items": []}
    for i, att in explain.attempts(el):
        if att is not None and not (i.get("detail") or {}).get("tried"):
            if el.explain(i["id"], att, by):
                res["explained"] += 1
    st = el.state()
    todo = places(el, st)
    res["places"] = len(todo)
    res["eye"] = sum(1 for p in todo if p["kind"] == "sum gap seen")
    if not todo:
        return res, [], [], []
    fmt = numfmt.of(el.ref.slug, el.ref)
    ev = pin.reading_evidence(el, st)
    suite_cache: dict = {}
    rels = None
    cells: dict = {}
    to_read, gaps = [], []
    for p in todo:
        r, c, iid = p["row"], p["col"], p["issue"]
        i = st["issues"].get(iid) if iid else None
        if p["kind"] == "sum gap":
            gaps.append((p, i))
            continue
        if p["kind"] == "sum gap seen":
            res["items"].append({"place": p, "done": "eye", "said": (looked(st, i) or {}).get("said") or ""})
            continue
        printed = str(_cell(st, r, c) or "")
        if i is not None and printed.strip() and "?" not in printed and numfmt.value(printed, fmt) is not None:
            rels = settles.relations(el, st) if rels is None else rels
            claims = settles.sum_claims(el, st, r, c, printed, rels)
            if claims:
                checked = [settles.check(el, st, r, c, printed, cl) for cl in claims]
                said = f"a sum of the table closes with the figure as printed ({'; '.join(claims)})"
                el.decide(iid, f"first look: {said}"[:140], by, use=printed, settles=checked,
                          why=list(i.get("why") or []) or None, evidence=["column-sum"])
                el.first_look(r, c, by, "sum", said, issue=iid, tried=["the sums of the table"])
                res["sum"] += 1
                res["items"].append({"place": p, "done": "sum", "said": said})
                continue
        if r and c and printed.strip() and "?" not in printed:
            sd = _stands(el, st, r, c, p.get("ocr"), cells)
            if sd:
                said = f"{sd['why']} ({sd['relation'][:160]})"
                if i is not None:
                    try:
                        from . import facts
                        fact = facts.build(el, el.state(), r, c, "kept", printed, {"relation": [sd["relation"]]})
                        el.resolve(iid, "closes now", by, note=f"first look, arithmetic: {sd['why']}"[:400], evidence=["column-sum"], fact=fact)
                    except lib.DigaError:
                        sd = None
                if sd:
                    el.first_look(r, c, by, "sum", said[:400], issue=iid, tried=["the sums the cell is in (the table's, and over pages)"])
                    res["sum"] += 1
                    res["items"].append({"place": p, "done": "sum", "said": said})
                    continue
        if r and c:
            if _can_shortcircuit_diga_suite(el, st, fmt, ev, p, i, printed, suite_cache):
                vb = ev["verified_by"].get((r, c))
                conf = ev["confidence"].get((r, c), 0.0)
                said = f"DigaSuite (DigaVLM + DigaCellNet) verified {printed!r} ({vb}, conf={conf:.2f})"
                el.first_look(
                    r, c, by, "agree", said,
                    issue=iid,
                    tried=["DigaSuite (DigaVLM + DigaCellNet)"],
                    read={"DigaVLM": printed, "DigaCellNet": printed},
                )
                if iid and i and i.get("open"):
                    el.resolve(iid, "closes now", by, note=f"first look: {said}"[:400], evidence=["readings"])
                    i["open"] = False
                res["agree"] += 1
                res["items"].append({"place": p, "done": "agree", "said": said})
                continue
            to_read.append(p)
    want = [(p["row"], p["col"]) for p in to_read]
    for p, i in gaps:
        want += [x for x in [(p["row"], p["col"])] + _sum_cells(i) if x not in want]
    return res, to_read, gaps, want


def _precompute_before(el, st_now: dict, to_read: list, by_cell: dict) -> dict[tuple[str, str], str]:
    """Compute `before` evidence strings while events.jsonl is unchanged so book-level caches stay warm across all cells."""
    out: dict[tuple[str, str], str] = {}
    ev_cells = None
    ev_built = False
    for p in to_read:
        r, c, iid = p["row"], p["col"], p["issue"]
        it = by_cell.get((r, c)) or {}
        read, _words, both = _read_of(it)
        if (not both and it.get("verdict") != "agree") or it.get("verdict") == "agree":
            continue
        try:
            from . import aligned
            if not ev_built:
                ev_cells = aligned.evidence(el, st_now)
                ev_built = True
            text, _ev = aligned.at_doubt(el, r, c, [x for x in [p.get("ocr"), *read.values()] if x], iid, st=st_now, cells=ev_cells)
            if text:
                out[(r, c)] = f" Before any look: {text}."
        except Exception:      # noqa: BLE001
            pass
    return out


def _apply_crossread(el, by: str, to_read: list, gaps: list, by_cell: dict, res: dict,
                     pre_before: dict[tuple[str, str], str] | None = None, st_now: dict | None = None) -> None:
    """Record crossread outcomes for one element's sum gaps and cell disagreements."""
    st_now = st_now if st_now is not None else el.state()
    if pre_before is None:
        pre_before = _precompute_before(el, st_now, to_read, by_cell)

    for p, i in gaps:
        _sum_gap_look(el, by, p, i, by_cell, res)
    for p in to_read:
        r, c, iid = p["row"], p["col"], p["issue"]
        it = by_cell.get((r, c)) or {}
        read, words, both = _read_of(it)
        if not both and it.get("verdict") != "agree":
            res["unread"] += 1
            res["items"].append({"place": p, "done": "unread", "said": f"the readers could not both be asked: {words}"})
            continue
        tried = ["the sums of the table", "both reader families on a close crop of the cell"]
        if it.get("verdict") == "agree":
            said = f"both reader families on a close crop read the figure the table holds: {words}"
            el.first_look(r, c, by, "agree", said, issue=iid, tried=tried, read=read)
            if iid and iid in st_now["issues"] and st_now["issues"][iid]["open"]:
                el.resolve(iid, "closes now", by, note=f"first look: {said}"[:400], evidence=["readings"])
                st_now["issues"][iid]["open"] = False
            res["agree"] += 1
            res["items"].append({"place": p, "done": "agree", "said": said})
            continue
        said = f"on a close crop {words}: {it.get('why') or 'not judged'}; the sums do not settle it" + pre_before.get((r, c), "")
        if not iid:
            v = str(_cell(st_now, r, c) or "")
            iss = el.issue(r, c, f"the OCR reads '{p.get('ocr')}' where '{v}' is settled; {said}. The readers do not settle it: look at the "
                           f"print (dig-a view {el.ref}/{r}/{c}); as printed: dig-a confirm {el.ref}/{r}/{c} --issue iNNN --seen \"what is "
                           f"printed\"; otherwise dig-a fix … --seen …; cannot tell: dig-a decide", by, found_by="check:pin",
                           why=["ocr-differs"], evidence=["readings"], detail={"token": p.get("ocr"), "first_look": {"read": read, "why": it.get("why")}})
            iid = iss["id"] if iss else None
        el.first_look(r, c, by, "look", said, issue=iid, tried=tried, read=read)
        res["look"] += 1
        res["items"].append({"place": p, "done": "look", "said": said, "issue": iid})


def run_many(els: list, by: str, provider: str | None = None, readers: bool = True, say=None) -> dict[str, dict]:
    """Run first-look across multiple elements in one shared crossread batch (one OCR worker and shared VLM batches)."""
    prepped = []
    all_want: list[tuple[object, str, str]] = []
    for el in els:
        res, to_read, gaps, want = _prep_element(el, by)
        prepped.append((el, res, to_read, gaps))
        for r, c in want:
            all_want.append((el, r, c))
    if not all_want:
        return {str(el.ref): res for el, res, _, _ in prepped}
    X = crossread_available() if readers else None
    if X is None:
        for el, res, to_read, gaps in prepped:
            res["unread"] += len(to_read) + len(gaps)
            for p in to_read + [g[0] for g in gaps]:
                res["items"].append({"place": p, "done": "unread", "said": "the readers were not asked"})
        return {str(el.ref): res for el, res, _, _ in prepped}
    from . import readers as _readers
    import inspect

    use_local = _readers.is_custom(provider if provider is not None else _readers.default_reader())
    if use_local and "describe" in inspect.signature(X.crossread).parameters:
        got = X.crossread(all_want, provider=provider, describe=False)
    else:
        got = X.crossread(all_want, provider=provider)
    by_el: dict[str, dict] = {}
    fallback_ref = str(els[0].ref) if len(els) == 1 else ""
    for idx, it in enumerate(got):
        if "el" in it:
            er = str(it["el"].ref)
        elif it.get("ref"):
            er = str(it["ref"]).rsplit("/", 2)[0]
        elif idx < len(all_want) and all_want[idx][1] == it.get("row") and all_want[idx][2] == it.get("col"):
            er = str(all_want[idx][0].ref)
        else:
            er = fallback_ref
        by_el.setdefault(er, {})[(it["row"], it["col"])] = it
    # Precompute evidence strings for all elements before mutating any events.jsonl so book-level caches stay warm
    pre_all = []
    for el, res, to_read, gaps in prepped:
        st_now = el.state() if (to_read or gaps) else None
        pb = _precompute_before(el, st_now, to_read, by_el.get(str(el.ref), {})) if to_read else {}
        pre_all.append((el, res, to_read, gaps, st_now, pb))
    for el, res, to_read, gaps, st_now, pb in pre_all:
        if to_read or gaps:
            _apply_crossread(el, by, to_read, gaps, by_el.get(str(el.ref), {}), res, pre_before=pb, st_now=st_now)
    return {str(el.ref): res for el, res, _, _ in prepped}


def run(el, by: str, provider: str | None = None, readers: bool = True, say=None) -> dict:
    """The agent's first look at each place of one element that waits for it (`places`). Returns counts and what was done per place."""
    return run_many([el], by, provider=provider, readers=readers, say=say)[str(el.ref)]


def _stands(el, st: dict, row: str, col: str, ocr, memo: dict) -> dict | None:
    """The evidence's `stands` for a place (aligned.cell_evidence: the table's value closes a believed sum no other value named for
    the cell closes), the OCR's word among the values named; None where arithmetic does not settle it."""
    from . import aligned
    try:
        if "C" not in memo:
            memo["C"] = aligned.Cells(el, st)
        C = memo["C"]
        extra = []
        now = str(_cell(st, row, col) or "")
        d = "".join(ch for ch in str(ocr or "") if ch.isdigit())
        if d and any(ch.isdigit() for ch in now):
            extra.append(numfmt.regroup(d, now, C.fmt))
        ev = C.cell(row, col, extra)
    except Exception:          # noqa: BLE001  (readings that cannot be aligned: no say)
        return None
    return ev.get("stands") if ev and (ev.get("settled") or {}).get("how") == "sum" else None


def unit_places(slug: str, pages) -> list[tuple[object, list[dict]]]:
    """[(element, places)] of the live tables and texts on these pages that still wait for a first look (hand-in, the refresh list)."""
    from .element import all_elements
    from .items import working
    out = []
    for el in all_elements(slug, pages=set(pages)):
        try:
            st = el.state()
            if not st["base"] or st.get("retired") or working(el) or st["kind"] not in ("table", "text") or not st["rows"]:
                continue
            ps = places(el, st)
        except lib.DigaError:
            continue
        if ps:
            out.append((el, ps))
    return out
