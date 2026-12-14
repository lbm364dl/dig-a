"""R132: one evidence for a cell, wherever a doubt on a figure is raised, worded, listed, held or closed; sums over pages; the other
places of the book at the doubt.

Regression cases are real rows of tabgencom-fr-1928-p1 (tests/data/r132/tabgencom_rows.json, cut from the library on 2026-11-26):

- p208/left r037..r039: 'Colonies' 1.494 typed where the vision model read 1.491 and the readers on a crop 1.191; the unit held it
  "1.49?, last digit smudged" although 96 + 1.494 = 1.590 in both quantity columns. Nothing counted the typed value.
- p163/left r001..r011: the Total '181.73?' (last digit cut), 161.878 + 19.858 = 181.736; restored by a claim, then closed "as printed"
  by a later run and left held for a person.
- p64/imp r021..r056 and p65/imp: 'NORVÈGE', 36 lines, then 'NORVÈGE (Suite)', 5 lines and TOTAUX: a sum no tool could try or record
  (`--relation` refused a range on another part). It closes to the unit in the special trade's values and in the duties.
- p95/imp 'JAPON' / 'Poils de Messine' 360 against three readers' 300, and p157/left '29. — POIL DE MESSINE' / 'Japon' 360: the same
  figure printed elsewhere, which nobody went to; p64/imp r031 'Peaux de phoque et de chien de mer brutes' and its two tariff items
  on p164/left (1.664 + 100 = 1.764)."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import across, aligned, cli, explain, facts, lib, settles, typed, waits
from diga.element import Element

DATA = json.loads((Path(__file__).parent / "data" / "r132" / "tabgencom_rows.json").read_text(encoding="utf-8"))


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(210):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"decimal": ","}
    src.write_text(json.dumps(s), encoding="utf-8")
    for part, d in DATA.items():
        el = Element(lib.Ref.parse(f"book/{part}"))
        el.add_reading("table", d["columns"], d["rows"], {"reader": "import"}, "typist", header=d["header"] or None)
        for r, role in d["roles"].items():
            el.set_role(r, role, "typist")
        if d.get("model"):
            el.add_reading("table", d["columns"], d["model"], {"reader": "vlm", "model": "test"}, "reader")
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, across._WEIGHTS, across._RESTING, aligned._CELLS, aligned._ALIGNED):
        m.clear()
    return lambda part: Element(lib.Ref.parse(f"book/{part}"))


def _typed_doubt(el, col):
    """The doubt as `dig-a typed --crossread` left it on p208/left r038, and the unit's decision 55 seconds later."""
    d = next(i for i in DATA["p208/left"]["issues"] if i["col"] == col)
    iss = el.issue(d["row"], d["col"], d["reason"], "unit", found_by=d["found_by"], detail=d["detail"], why=d["why"], evidence=d["evidence"])
    fact = facts.build(el, el.state(), d["row"], d["col"], "held", "1.49?", {"candidates": ["1.494", "1.491"], "read": {"vlm": "1.491"}}, uses=True)
    el.decide(iss["id"], d["decision"], "unit", use=d["use"], fact=fact)
    return iss["id"]


# ---- 1. one evidence, whoever gave the value ------------------------------------------------------------------------------------

def test_a_typed_figure_a_sum_closes_with_is_settled_whoever_typed_it(book, capsys):
    el = book("p208/left")
    st = el.state()
    assert st["rows"]["r038"]["cg_brut"] == "1.494" and {(x["row"], x["col"]) for x in typed.disagreements(el)["cells"]} >= {("r038", "cg_brut"), ("r038", "cs_brut")}
    ev = aligned.evidence(el).cell("r038", "cg_brut")
    assert ev["stands"] and ev["settled"]["how"] == "sum" and "1.491" in ev["said"].values()
    assert not ev["strong"]                                   # no reading gave 1.494: nothing a bulk correction could rest on (R131)
    assert typed.status(el, st, ("r038", "cg_brut")) == "sum" and not typed.unanswered(el)       # nothing is asked of a reader or an eye

    class NoReaders:
        def crossread(self, cells, provider=None):
            raise AssertionError(f"the readers were asked about cells a sum settles: {cells}")
    import diga.typed as T
    orig = T.crossread_available
    T.crossread_available = lambda: NoReaders()
    try:
        res = typed.catch_up(el, "agent")
    finally:
        T.crossread_available = orig
    assert res["look"] == 0 and not el.open_issues()


def test_a_doubt_left_open_on_such_a_figure_is_told_and_the_bulk_settle_closes_it(book, capsys):
    el = book("p208/left")
    ids = [_typed_doubt(el, "cg_brut"), _typed_doubt(el, "cs_brut")]
    ev = aligned.evidence(el).cell("r038", "cg_brut")
    assert {"1.191", "1.491"} <= set(ev["read"]) and ev["stands"]            # the crop readers' and the candidates named on the doubt
    said = "\n".join(aligned.tell(el, "r038", "cg_brut", ids[0]))
    assert "closes with 1.494 (the table's)" in said and "1.491 leaves it off by 3" in said and "1.191 leaves it off by 303" in said
    assert "arithmetic settles it" in said and "--settled-by sum:r039/cg_brut=r037/cg_brut+r038/cg_brut" in said
    # the catch-up of the typed figures closes the open check:typed doubts with the relation, asking no reader
    assert cli.main(["readings", str(el.ref), "--settle-strong"]) == 0
    out = capsys.readouterr().out
    assert f"1.494 stands; closes {ids[0]}" in out and "dry run" in out and all(el.state()["issues"][i]["open"] for i in ids)
    assert cli.main(["readings", str(el.ref), "--settle-strong", "--apply", "--by", "agent"]) == 0
    st = el.state()
    for i in ids:
        assert not st["issues"][i]["open"] and st["issues"][i]["outcome"] == "closes now"
        assert st["issues"][i]["fact"]["evidence"][0]["kind"] == "relation" and st["issues"][i]["fact"]["evidence"][0]["holds"]
    assert st["rows"]["r038"]["cg_brut"] == "1.494"


def test_decide_says_the_evidence_at_once_when_it_leaves_a_figure_for_a_person(book, capsys):
    el = book("p208/left")
    iid = _typed_doubt(el, "cg_brut")
    capsys.readouterr()
    assert cli.main(["decide", f"{el.ref}/r038/cg_brut", "--issue", iid, "--decision", "last digit smudged", "--use", "1.49?",
                     "--why", "smudge", "--evidence", "no-support", "--by", "agent"]) == 0
    err = capsys.readouterr().err
    assert "the evidence at book/p208/left/r038/cg_brut" in err and "arithmetic settles it" in err and "--settled-by sum:" in err


def test_a_held_digit_a_sum_gives_is_restored_and_keeps_what_is_printed(book, capsys):
    el = book("p163/left")
    ev = aligned.evidence(el).cell("r011", "cg_brut")
    assert ev["now"] == "181.73?" and ev["given"]["value"] == "181.736" and not ev["settled"]
    assert cli.main(["readings", str(el.ref), "--settle-strong"]) == 0
    assert "181.73? keeps what is printed; to use 181.736, restored from evidence" in capsys.readouterr().out
    assert cli.main(["readings", str(el.ref), "--settle-strong", "--apply", "--by", "agent"]) == 0
    st = el.state()
    assert st["rows"]["r011"]["cg_brut"] == "181.73?" and settles.restored(el, st, "r011", "cg_brut") == "181.736"
    plan = {(x["row"], x["col"]): x["act"] for x in aligned.settle_plan(el)}
    assert plan[("r011", "cg_brut")] == "none"                # nothing left to do: it is restored
    # closing the doubt that carries the restoration is told at once: the cell goes back to a person
    iid = next(i["id"] for i in el.open_issues("r011", "cg_brut"))
    capsys.readouterr()
    assert cli.main(["confirm", f"{el.ref}/r011/cg_brut", "--issue", iid, "--outcome", "as printed", "--seen", "last digit cut", "--by", "agent"]) == 0
    err = capsys.readouterr().err
    assert "carried the value to use 181.736" in err and "arithmetic gives what the print does not show: 181.736" in err


def test_which_doubts_ask_for_the_figure():
    ask = lambda **k: aligned.about_figure({"row": "r1", "col": "c", **k})      # noqa: E731
    assert ask(found_by="check:typed") and ask(found_by="check:pin", why=["ocr-differs", "other"]) and ask(found_by="reader", why=["smudge", "look-alike"])
    assert not ask(found_by="check:sum", why=["sum-off"]) and not ask(found_by="reader", why=["misprint"]) and not ask(found_by="reader", why=["faint", "other"])
    assert not ask(found_by="reader", why=["sum-off"]) and ask(found_by="reader", why=["sum-off"]) is False
    assert aligned.about_figure({"row": "r1", "col": "c", "found_by": "reader", "why": ["sum-off"]}, held=True)
    assert not ask(found_by="person", why=["faint"]) and not ask(found_by="check:typed", settles=[{"kind": "person", "by": "j", "use": "1"}])


def test_a_doubt_on_a_cell_not_fully_read_does_not_mark_the_prints_sum_as_off():
    rows = {"r001": {"label": "a", "val": "4?"}, "r002": {"label": "b", "val": "10"}, "r003": {"label": "Total", "val": "52"}}
    held = {"id": "i1", "row": "r001", "col": "val", "value": "4?", "open": True, "decision": "the sum gives it", "why": ["sum-off"], "found_by": "reader"}
    gap = {"id": "i2", "row": "r003", "col": "val", "value": "52", "open": False, "outcome": "not an error", "found_by": "check:sum",
           "detail": {"axis": "rows", "members": ["r001", "r002"]}}
    sp = {"columns": [{"id": "label"}, {"id": "val"}], "rows": rows, "issues": {"i1": held, "i2": gap}, "notes": [], "spans": {}}
    assert aligned.print_off(sp) == {}
    rels = [{"total": "r003", "members": ["r001", "r002"], "axis": "rows", "of": "lines", "matches": 6, "comparable": 6}]
    got = aligned.sum_says(rels, sp, "r001", "val", ["40", "41", "42"], None, off=aligned.print_off(sp))
    assert got[0]["closes"] == ["42"]


# ---- 2. sums and relations over pages ------------------------------------------------------------------------------------------

def test_a_block_that_goes_on_over_pages_is_found_from_the_print(book):
    a, b = book("p64/imp"), book("p65/imp")
    assert [str(e.ref) for e, _s, _how in across.before(b)] == ["book/p64/imp"]
    rels = {r["at"]: r for r in across.continued(b) if r["total"] == "r007"}
    assert set(rels) == {"c03", "c05", "c06"}                 # the columns its TOTAUX prints a figure in, by their place: cg_val is c03 there
    r = rels["c05"]
    assert r["over"] == ["p64/imp", "p65/imp"] and r["named"] and r["believed"] and "NORVÈGE" in r["start"]
    assert r["members"][0] == "p64/imp/r022" and r["members"][-1] == "r006" and r["matches"] == 1 and not r["tol"]
    assert ["p64/imp/r022", "cs_val", 1] in r["terms"]["members"]            # the far part's own column id
    assert rels["c03"]["bad"] == [{"row": "r007", "col": "c03", "printed": 219563, "sum": 220557}]
    assert across.exact_kind(b, b.state(), None) or True     # (said below, with its own figures)
    # the table's own sums do not take the lines of this page alone for that total
    assert not [x for x in aligned.sums_of(b.state(), None, b) if x.get("terms") and not x.get("over") and x["total"] == "r007"]
    # from the page the block starts on, the total a page on is found too
    fwd = [x for x in across.continuing(a) if x["at"] == "c05"]
    assert fwd and fwd[0]["total"] == "p65/imp/r007" and "r031" in fwd[0]["members"] and "p65/imp/r002" in fwd[0]["members"]


def test_figures_in_thousands_add_exactly_where_the_books_own_sums_do(book):
    b = book("p65/imp")
    st = b.state()
    assert across.rounded_column(st, "c05") and not across.rounded_column(st, "c02")          # 'mille fr.' over the values, not the quantities
    gaps = across.gaps_of(b, st, None)
    assert gaps.count(0.0) >= 3 and across.exact_kind(b, st, None)            # its blocks close to the unit: no rounding to allow for
    assert across._tolerance(st, "c05", 40, None, {"exact": False}) == 20.5   # else half a unit a figure, the total's with them
    assert across._tolerance(st, "c05", 40, None, {"exact": True}) == 0.0


def test_a_cell_of_a_block_over_pages_has_its_sum_at_the_doubt(book):
    a = book("p64/imp")
    C = aligned.evidence(a)
    ev = C.cell("r031", "cs_val")
    assert ev["stands"] and "p65/imp/r007/c05" in ev["stands"]["relation"] and "r022/cs_val..r056" in ev["stands"]["relation"]
    claim = aligned.claim_of(ev["stands"]["relation"])
    assert claim.startswith("sum:p65/imp/r007/c05=r022/cs_val..r056+p65/imp/r002/c05..r006")
    assert settles.check(a, a.state(), "r031", "cs_val", "2.958", claim)["total"] == "book/p65/imp/r007/c05"
    lines = "\n".join(C.lines(C.cell("r031", "cg_val", ["2.958"])))
    assert "the block over p64/imp and p65/imp from the heading 'NORVÈGE'" in lines and "3.958 leaves it off by 994" in lines


def test_a_relation_and_a_claim_take_ranges_on_another_part(book):
    b = book("p65/imp")
    st = b.state()
    got = facts.relation(b, st, "p64/imp/r022/cs_val..r056 + r002/c05..r006 = r007/c05")
    assert got["holds"] and got["left"][0]["cell"] == "p64/imp/r022/cs_val" and len(got["left"]) == 40
    with pytest.raises(lib.DigaError, match="off|does not hold"):
        facts.relation(b, st, "p64/imp/r022/cg_val..r056 + r002/c03..r006 = r007/c03")
    with pytest.raises(lib.DigaError, match="name the column.*c05"):       # the far part names its columns otherwise: said, with the one in that place
        facts.relation(b, st, "p64/imp/r022..r056 + r002..r006 = r007", ("r007", "c05"))
    assert facts.relation(b, st, "p64/imp/r022/cg_val..r056 + r002/c03..r006 = r007/c03 + 994")["holds"]       # a sum that is off, by how much
    c = settles.check(b, st, "r007", "c05", st["rows"]["r007"]["c05"], "sum:r007/c05=p64/imp/r022/cs_val..r056+r002/c05..r006")
    assert len(c["parts"]) == 40 and settles.holds(b, st, "r007", "c05", st["rows"]["r007"]["c05"], c)
    # ±N is dig-a's to bound (judge 0338): here the blocks close to the unit, so the figures add exactly and no ±N is taken
    with pytest.raises(lib.DigaError, match="is for a sum of rounded figures, and the sums of this part of the book close to the unit"):
        settles.check(b, st, "r007", "c03", st["rows"]["r007"]["c03"], "sum:r007/c03=p64/imp/r022/cg_val..r056+r002/c03..r006±1000")
    with pytest.raises(lib.DigaError, match="more than rounding can make here: at most ±0"):
        facts.relation(b, st, "p64/imp/r022/cg_val..r056 + r002/c03..r006 = r007/c03 ±1000")


def test_a_sum_doubt_on_a_total_whose_lines_began_a_page_before_is_tried_on_them(book, capsys):
    b = book("p65/imp")
    iss = b.issue("r007", "c03", "rows add to 220557, TOTAUX 219563", "book script", found_by="check_book", why=["sum-off"])
    (i, att), = [x for x in explain.attempts(b) if x[0]["id"] == iss["id"]]
    assert not att.get("norel") and att["said"].startswith("taken as the block over p64/imp and p65/imp from the heading 'NORVÈGE'")
    assert att["printed"] == 219563 and att["sum"] == 220557 and "p64/imp/r022" in att["members"]
    assert cli.main(["explain-sums", "book", "--list"]) == 0
    assert "not tried: dig-a finds no sum on this page" not in capsys.readouterr().out
    # a far addend changed is seen from its own end: the claim recorded on the other part names this line
    a = book("p64/imp")
    b.decide(iss["id"], "kept", "agent", use="219.563",
             fact=facts.build(b, b.state(), "r007", "c03", "kept", "219.563", {"relation": ["p64/imp/r022/cg_val..r056 + r002/c03..r006 = r007/c03 + 994"]}))
    across._RESTING.clear()
    recs = across.resting("book")["p64/imp"]
    assert recs[0]["ref"] == "book/p65/imp" and "r031" in recs[0]["rows"] and recs[0]["kind"] == "relation"
    capsys.readouterr()
    assert cli.main(["fix", f"{a.ref}/r031/cg_val", "--to", "2.958", "--expect", "3.958", "--seen", "2.958", "--reason", "first digit a 2", "--by", "agent"]) == 0
    out = capsys.readouterr().out
    assert "book/p65/imp/r007/c03" in out and "rests on this line" in out and "NO LONGER HOLDS" in out          # 994 off no more


# ---- 3. the other places of the book ----------------------------------------------------------------------------------------------

def test_the_same_figure_printed_elsewhere_is_at_the_doubt(book):
    el = book("p95/imp")
    st = el.state()
    assert across.heading_above(el, st, "r014") == "JAPON"
    got = across.elsewhere(el, st, "r014", ["360", "300"])
    assert got["lines"] and (got["lines"][0]["ref"], got["lines"][0]["row"], got["lines"][0]["holds"]) == ("p157/left", "r039", ["360"])
    iss = el.issue("r014", "cs_qty", "typed '360' where the vision model read '300'", "unit", found_by="check:typed",
                   detail={"typed": "360", "model": [{"reading": "vlm-x", "value": "300"}]})
    said = "\n".join(aligned.tell(el, "r014", "cs_qty", iss["id"]))
    assert "elsewhere in the book: p157/left/r039 'Japon' under '29. — POIL DE MESSINE" in said and "[prints 360]" in said
    assert "--settled-by same:" in said
    assert settles.check(el, st, "r014", "cs_qty", "360", "same:p157/left/r039/cs_net")["text"] == "360"


def test_map_for_names_the_heading_above_the_row_and_lists_the_lines(book, capsys):
    got = waits.map_for("book", lib.Ref.parse("book/p64/imp/r031/cg_val"))
    assert got["head"] == "NORVÈGE"                             # not the table's first heading, nor its name
    assert {(x["ref"], x["row"]) for x in got["lines"]} == {("p164/left", "r019"), ("p164/left", "r024")}       # the two tariff items of the line
    assert cli.main(["map", "book", "--for", "p64/imp/r031/cg_val"]) == 0
    out = capsys.readouterr().out
    assert "under the heading 'NORVÈGE'" in out and "p164/left/r019 'Norvège' under '55. — PEAUX DE PHOQUE BRUTES" in out and "cs_brut 1.664" in out
    # and from the item's page, the country's line that adds the two items
    back = across.elsewhere(book("p164/left"), book("p164/left").state(), "r019", ["1.164", "1.664"])
    assert ("p64/imp", "r031") in {(x["ref"], x["row"]) for x in back["lines"]}


# ---- sums of rounded figures: what they can and cannot tell ---------------------------------------------------------------------

def _ev(now, cands, closes, tol):
    s = {"sum": "the block", "closes": closes, "joint": list(closes), "relation": "r001/v..r030 = r031/v ±15.5", "tol": tol}
    return {"now": now, "sums": [s], "held": "?" in now}


def test_a_sum_of_rounded_figures_settles_only_what_its_rounding_cannot_reach():
    assert aligned._apart("3.958", "2.958") == 1000 and aligned._apart("1.494", "1.491") == 1 and aligned._apart("731", "1.731") == 1
    ev = _ev("2.958", ["2.958", "3.958"], ["2.958"], 15.5)
    assert aligned._alone(ev, ["2.958", "3.958"], "2.958", None)["tol"] == 15.5          # they differ in the thousands: the sum tells
    ev = _ev("2.958", ["2.958", "2.968"], ["2.958"], 15.5)
    assert aligned._alone(ev, ["2.958", "2.968"], "2.958", None) is None and ev["loose"]["near"] == ["2.968"]      # in the tens: it cannot
    ev = _ev("2.958", ["2.958"], ["2.958"], 15.5)
    assert aligned._alone(ev, ["2.958"], "2.958", None) is None                          # and alone it only says the figure is near


def test_a_restoration_every_reading_reads_otherwise_is_a_look_not_a_bulk_act(book, capsys):
    """tabgencom p311/left r046 cs_net: '9?1', both readings 931, the block sum 971; on the scan the digit looks like a 3. What the
    sum would give is told with who reads what at that digit and the next steps; nothing is given, and the bulk settle leaves it
    (the rule is the checker's own since the triage of 2026-11-26: tests/test_r132_print.py has the real rows)."""
    el = book("p163/left")
    d = DATA["p163/left"]
    model = [{"id": r["id"], "cells": dict(r["cells"], **({"cg_brut": "181.735"} if r["id"] == "r011" else {}))} for r in d["rows"]]
    el.add_reading("table", d["columns"], model, {"reader": "vlm", "model": "test"}, "reader")
    aligned._CELLS.clear()
    plan = {(x["row"], x["col"]): x for x in aligned.settle_plan(el)}
    x = plan[("r011", "cg_brut")]
    assert x["act"] == "skip" and x["print"] == "otherwise"
    assert "the sum would give 181.736, and at that digit every reading of the cell reads otherwise (5: the vision model on the table)" in x["why"]
    said = "\n".join(aligned.tell(el, "r011", "cg_brut"))
    assert "arithmetic would give 181.736 where the cell shows no digit, and at that digit every reading of the cell reads otherwise" in said
    assert "arithmetic gives what the print does not show" not in said and '--crop "DPI:[5]=6 what the crop shows"' in said


def test_the_first_look_settles_by_a_sum_over_pages_and_asks_no_reader(book, monkeypatch):
    from diga import firstlook
    el = book("p64/imp")
    iss = el.issue("r031", "cs_val", "reading x has '2.953' here", "test", found_by="disagreement:vlm-x", detail={"other": "2.953", "reading": "vlm-x"})
    assert [(p["row"], p["col"], p["kind"]) for p in firstlook.places(el)] == [("r031", "cs_val", "disagreement")]

    class NoReaders:
        def crossread(self, cells, provider=None):
            raise AssertionError("the readers were asked about a cell a sum over pages settles")
    monkeypatch.setattr(firstlook, "crossread_available", lambda: NoReaders())
    res = firstlook.run(el, "agent")
    assert res["sum"] == 1 and res["look"] == 0
    st = el.state()
    closed = st["issues"][iss["id"]]
    assert not closed["open"] and closed["outcome"] == "closes now" and "p65/imp/r007/c05" in closed["fact"]["evidence"][0]["expr"]
    assert st["first_looks"][("r031", "cs_val")]["verdict"] == "sum" and not firstlook.places(el)


def test_a_totals_doubt_names_the_line_that_would_close_it(book, capsys):
    """Run ratio-62-110 (tabgencom p70/exp r056): `decide --candidates` refused candidates for another cell than the doubt's, so a
    total's doubt could not name the line. Here: the Norway total's doubt names the readings of r031 on the page before."""
    b, a = book("p65/imp"), book("p64/imp")
    iss = b.issue("r007", "c03", "rows add to 220557, TOTAUX 219563", "book script", found_by="check_book", why=["sum-off"])
    assert cli.main(["decide", f"{b.ref}/r007/c03", "--issue", iss["id"], "--decision", "the lines exceed the total", "--use", "219.563",
                     "--evidence", "no-support", "--candidates", "p64/imp/r031/cg_val=3.958|2.958", "--by", "agent"]) == 0
    e = b.state()["issues"][iss["id"]]["fact"]["evidence"][-1]
    assert e["kind"] == "candidates" and e["cell"] == "p64/imp/r031/cg_val" and e["values"] == ["3.958", "2.958"]
    with pytest.raises(lib.DigaError, match="not a reading of what p64/imp/r031/cg_val shows"):
        facts.build(b, b.state(), "r007", "c03", "kept", "219.563", {"candidates": ["p64/imp/r031/cg_val=3.958", "395"]})
    # on its own table a doubt's candidates for another cell are values named for that cell
    t = a.issue("r056", "cs_val", "x", "agent", found_by="reader", why=["faint"])
    a.decide(t["id"], "see r031", "agent", fact=facts.build(a, a.state(), "r056", "cs_val", "kept", a.state()["rows"]["r056"]["cs_val"],
                                                             {"candidates": ["r031/cs_val=2.958", "3.958"]}))
    aligned._CELLS.clear()
    assert "3.958" in aligned.named_values(a, a.state(), "r031", "cs_val")


def test_the_catch_up_lists_what_the_bulk_settle_would_do(book):
    """R64: accepted units get the benefit through a refresh kind that lists, per table, the cells the bulk settle closes or restores."""
    el = book("p208/left")
    ids = [_typed_doubt(el, "cg_brut"), _typed_doubt(el, "cs_brut")]
    aligned._CELLS.clear()
    items = {x["where"]: x for x in aligned.settle_items("book", pages=[163, 208])}
    assert set(items) == {"book/p163/left", "book/p208/left"}
    assert items["book/p208/left"]["cells"] == ["r038/cg_brut", "r038/cs_brut"] and "--settle-strong" in items["book/p208/left"]["fix"]
    assert "181.73? (to use 181.736)" in items["book/p163/left"]["what"] and all(i in items["book/p208/left"]["what"] for i in ids)
    assert cli.main(["readings", "book/p208/left", "--settle-strong", "--apply", "--by", "agent"]) == 0
    assert cli.main(["readings", "book/p163/left", "--settle-strong", "--apply", "--by", "agent"]) == 0
    aligned._CELLS.clear()
    assert aligned.settle_items("book", pages=[163, 208]) == []


def _small(book, rows, name="p5/t"):
    el = book(name)
    cols = [{"id": "label", "name": "label"}, {"id": "val", "name": "val"}]
    el.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": {"label": a, "val": b}} for k, (a, b) in enumerate(rows)],
                   {"reader": "vlm", "model": "test"}, "reader")
    el.set_role(f"r{len(rows):03d}", "total", "typist")
    aligned._CELLS.clear()
    return el


def test_two_doubted_cells_of_one_sum_do_not_each_stand_on_the_other(book):
    """Seen in the print sample (tabgencom p312/right: a line 7.685 and its total 8.933 both doubted, one sum): each closed the sum
    with the other as the table holds it. What is named on the other cell's own open doubt is in question too."""
    el = _small(book, [("a", "10"), ("b", "20"), ("c", "5"), ("Total", "35")])
    d1 = el.issue("r001", "val", "10 or 13", "agent", found_by="reader", why=["look-alike"])
    el.decide(d1["id"], "?", "agent", fact=facts.build(el, el.state(), "r001", "val", "kept", "10", {"candidates": ["10", "13"]}))
    aligned._CELLS.clear()
    assert aligned.evidence(el).cell("r001", "val")["stands"]                 # one doubted cell: 10 closes, 13 does not
    d2 = el.issue("r004", "val", "35 or 38", "agent", found_by="reader", why=["look-alike"])
    el.decide(d2["id"], "?", "agent", fact=facts.build(el, el.state(), "r004", "val", "kept", "35", {"candidates": ["35", "38"]}))
    aligned._CELLS.clear()
    C = aligned.evidence(el)
    a, t = C.cell("r001", "val"), C.cell("r004", "val")
    # R82 (judge 0338): two unknowns in one sum settle neither; what the named values leave together is said, as evidence
    assert not a["stands"] and not a["settled"] and not t["stands"] and a["sums"][0]["unknown"] == [f"r004/val is doubted too ({d2['id']})"]
    assert a["sums"][0]["pairs"] == [{"r001/val": "10", "r004/val": "35"}, {"r001/val": "13", "r004/val": "38"}]      # 13 + 20 + 5 = 38 closes too
    said = "\n".join(C.lines(a))
    assert "two unknowns, it settles neither" in said and "2 combinations of the values named for them close it" in said
    assert "--settled-by" not in said and "arithmetic settles it" not in said
    assert [x for x in aligned.settle_plan(el) if x["act"] in ("close", "restore", "fix")] == []


def test_a_cell_that_shows_no_digit_and_adds_nothing_is_typed_not_restored(book):
    """Seen in the print sample (anuario-es-1923 p26): '?' typed for a broken mark for nothing; the sum leaves 0 for it."""
    el = _small(book, [("a", "10"), ("b", "?"), ("c", "5"), ("Total", "15")], "p6/t")
    x, = [x for x in aligned.settle_plan(el) if (x["row"], x["col"]) == ("r002", "val")]
    assert x["act"] == "skip" and "type what is printed" in x["why"]
    el2 = _small(book, [("a", "10"), ("b", "?"), ("c", "5"), ("Total", "19")], "p7/t")
    y, = [x for x in aligned.settle_plan(el2) if (x["row"], x["col"]) == ("r002", "val")]
    assert y["act"] == "restore" and y["value"] == "4"


def test_a_block_under_a_total_no_role_is_recorded_on(book, capsys):
    """tabgencom p70/exp: 'POLOGNE' … 'TOTAUX' on one page, the TOTAUX line with no recorded role, so in no sum of the check; the
    special trade's values 9.008 short of the total, 'not tried: dig-a finds no sum on this page'. One line's 20.375 for the 29.375
    its general trade column prints explains it."""
    el = book("p70/exp")
    cols = [{"id": "label", "name": "label"}, {"id": "cg_val", "name": "cg_val"}, {"id": "cs_val", "name": "cs_val"}]
    rows = [("POLOGNE", "", ""), ("Vins", "1.204", "1.204"), ("Voitures automobiles", "29.375", "20.375"), ("Soieries", "3.310", "3.310"),
            ("Autres articles", "512", "498"), ("TOTAUX", "34.401", "34.387")]
    el.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": dict(zip(["label", "cg_val", "cs_val"], r))} for k, r in enumerate(rows)],
                   {"reader": "vlm", "model": "test"}, "reader")
    el.set_role("r001", "section", "typist")
    aligned._CELLS.clear()
    from diga import checks
    assert not [r for r in checks.table_sums(el.state(), None) if r.get("total") == "r006"]          # the check has no sum for it
    assert across.continued(el) == []                                                                # and it is no block over pages
    rels = {r["at"]: r for r in across.continued(el, local=True)}
    assert rels["cg_val"]["matches"] == 1 and rels["cg_val"]["local"] and rels["cs_val"]["bad"][0]["sum"] == 25387
    ev = aligned.evidence(el).cell("r003", "cs_val", ["29.375"])
    said = "\n".join(aligned.lines(ev, aligned.evidence(el)))
    assert "the block from the heading 'POLOGNE'" in said and "closes with 29.375" in said and "arithmetic points away from the table" in said
    iss = el.issue("r006", "cs_val", "rows add 25.387, TOTAUX 34.387", "book script", found_by="check_book", why=["sum-off"])
    (_i, att), = [x for x in explain.attempts(el) if x[0]["id"] == iss["id"]]
    assert att["explain"] and (att["explain"]["row"], att["explain"]["value"]) == ("r003", "29.375")


# ---- after judge 20261126T122108-judge-0338 and judge 20261126T122504-judge-1725 ----------------------------------------------------

def _fixture_doubts(el, part):
    """The open doubts of the real table as the library held them (with what the readers read on a crop), and their decisions."""
    ids = {}
    for d in DATA[part]["issues"]:
        iss = el.issue(d["row"], d["col"], d["reason"], "unit", found_by=d["found_by"], detail=d["detail"], why=d["why"], evidence=d["evidence"])
        if d.get("decision"):
            el.decide(iss["id"], d["decision"], "unit", use=d.get("use"))
        ids[(d["row"], d["col"])] = iss["id"]
    aligned._CELLS.clear()
    return ids


def test_two_doubted_cells_of_one_sum_settle_neither_on_the_real_rows(book, capsys):
    """judge 0338, tabgencom p312/right, special-trade net quantity: the line 7.685 and its total 8.933 both doubted; each "stood" on
    the other. 7.085 with 8.333 closes too and fits the crop readers (a 0 in the line's second place, a 1/3 look-alike in the
    total's). R82: two unknowns, the sum settles neither; the one pair of named values that closes is said as evidence."""
    el = book("p312/right")
    ids = _fixture_doubts(el, "p312/right")
    C = aligned.evidence(el)
    a, t = C.cell("r003", "cs_net"), C.cell("r008", "cs_net")
    assert not a["stands"] and not t["stands"] and not a["settled"] and not t["settled"] and not a["strong"]
    sm = a["sums"][0]
    assert sm["unknown"] == [f"r008/cs_net is doubted too ({ids[('r008', 'cs_net')]})"] and sm["claim"] is None
    assert sm["pairs"] == [{"r003/cs_net": "7.685", "r008/cs_net": "8.933"}]
    val = lambda r: int(next(x for x in DATA["p312/right"]["rows"] if x["id"] == r)["cells"]["cs_net"].replace(".", ""))      # noqa: E731
    assert sum(val(r) for r in ("r002", "r004", "r005", "r006", "r007")) + 7085 == 8333          # the pair nobody named closes too
    said = "\n".join(C.lines(a, ids[("r003", "cs_net")]))
    assert "two unknowns, it settles neither: r008/cs_net is doubted too" in said
    assert "only one combination closes it: 7.685 with r008/cs_net 8.933" in said and "A value nobody named may close it too" in said
    assert "--settled-by" not in said and "arithmetic settles it" not in said
    assert typed.status(el, el.state(), ("r003", "cs_net")) == "doubt"
    assert [x for x in aligned.settle_plan(el) if x["act"] in ("close", "restore", "fix")] == []
    assert aligned.settle_items("book", pages=[312]) == []                                       # the catch-up lists no such close
    # one of them settled on the print: the sum then gives the other, with a claim the checker takes
    assert cli.main(["confirm", f"{el.ref}/r008/cs_net", "--issue", ids[("r008", "cs_net")], "--outcome", "as printed",
                     "--seen", "8.933, the second digit a 9 closed at the top", "--by", "agent"]) == 0
    aligned._CELLS.clear()
    x = {(x["row"], x["col"]): x for x in aligned.settle_plan(el)}[("r003", "cs_net")]
    assert x["act"] == "close" and x["claims"] == ["sum:r008/cs_net=r002/cs_net+r003/cs_net+r004/cs_net+r005/cs_net+r006/cs_net+r007/cs_net"]
    assert settles.check(el, el.state(), "r003", "cs_net", "7.685", x["claims"][0])


def test_a_claim_leaves_out_the_lines_that_print_nothing(book):
    """judge 0338: tabgencom p318/right r014 droits (166 = 166 + a dash): the claim told named the dash, and the checker refused it."""
    el = book("p318/right")
    _fixture_doubts(el, "p318/right")
    st = el.state()
    assert st["rows"]["r013"]["droits"].strip() in ("-", "—", "–")
    ev = aligned.evidence(el).cell("r014", "droits")
    cl = ev["stands"]["sums"][0]["claim"]
    assert cl == "sum:r014/droits=r012/droits" and "r013/droits" in ev["stands"]["relation"]      # the relation keeps the line, as check counts it
    assert settles.check(el, st, "r014", "droits", st["rows"]["r014"]["droits"], cl)
    with pytest.raises(lib.DigaError, match="not a figure in this book's format"):
        settles.check(el, st, "r014", "droits", st["rows"]["r014"]["droits"], "sum:r014/droits=r012/droits+r013/droits")
    x = {(x["row"], x["col"]): x for x in aligned.settle_plan(el)}[("r014", "droits")]
    assert x["act"] == "close" and x["claims"] == [cl]
    assert "--settled-by sum:r014/droits=r012/droits;" in "\n".join(aligned.evidence(el).lines(ev))


def _thousands(book, name="p9/t"):
    t = book(name)
    cols = [{"id": "label", "name": "label"}, {"id": "v", "name": "Valeurs. mille fr."}]
    rows = [("ITALIE", ""), ("Vins", "1.200"), ("Soies", "300"), ("Fruits", "250"), ("Autres articles", "249"), ("TOTAUX", "2.000")]
    t.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": {"label": a, "v": b}} for k, (a, b) in enumerate(rows)],
                  {"reader": "vlm", "model": "test"}, "reader")
    t.set_role("r001", "section", "typist")
    t.set_role("r006", "total", "typist")
    aligned._CELLS.clear()
    return t


def test_plus_minus_n_is_dig_as_to_bound(book):
    """judge 0338: `sum:r039/cg_brut=r037/cg_brut+r038/cg_brut±1000` was accepted on tabgencom p208/left, an exact column."""
    el = book("p208/left")
    st = el.state()
    with pytest.raises(lib.DigaError, match="is for a sum of rounded figures, and the head over cg_brut states no multiple unit"):
        settles.check(el, st, "r038", "cg_brut", "1.494", "sum:r039/cg_brut=r037/cg_brut+r038/cg_brut±1000")
    with pytest.raises(lib.DigaError, match="more than rounding can make here: at most ±0"):
        facts.relation(el, st, "r037/cg_brut + r038/cg_brut = r039/cg_brut ±1000")
    # a column in thousands whose block misses its total by one: half a unit for each figure and the total, no more
    t = _thousands(book)
    st = t.state()
    claim = "sum:r006/v=r002/v+r003/v+r004/v+r005/v"
    with pytest.raises(lib.DigaError, match="settles nothing by itself"):          # a whole figure, no other value named for it
        settles.check(t, st, "r003", "v", "300", claim + "±2.5")
    assert facts.relation(t, st, "r002/v..r005 = r006/v ±2.5")["holds"]
    with pytest.raises(lib.DigaError, match="at most ±2.5"):
        facts.relation(t, st, "r002/v..r005 = r006/v ±3")
    d = t.issue("r002", "v", "1.200 or 4.200", "agent", found_by="reader", why=["look-alike"])
    t.decide(d["id"], "?", "agent", fact=facts.build(t, t.state(), "r002", "v", "kept", "1.200", {"candidates": ["1.200", "4.200"]}))
    aligned._CELLS.clear()
    st = t.state()
    ev = aligned.evidence(t).cell("r002", "v")
    assert ev["stands"]["tol"] == 2.5 and ev["stands"]["sums"][0]["claim"] == claim + "±2.5"
    assert settles.check(t, st, "r002", "v", "1.200", claim + "±2.5")["within"] == "2.5"          # 4.200 leaves it 2.999 off
    with pytest.raises(lib.DigaError, match="more than rounding can make of 4 figures and their total"):
        settles.check(t, st, "r002", "v", "1.200", claim + "±3")
    t.decide(d["id"], "?", "agent", fact=facts.build(t, t.state(), "r002", "v", "kept", "1.200", {"candidates": ["1.200", "1.202"]}))
    aligned._CELLS.clear()
    with pytest.raises(lib.DigaError, match="the sum closes with 1.202 too"):
        settles.check(t, t.state(), "r002", "v", "1.200", claim + "±2.5")
    assert not aligned.evidence(t).cell("r002", "v")["stands"]


def test_same_between_two_columns_of_one_line_is_measured(book):
    """judge 1725: a triage settled 18 doubts of the French book with `same:` naming the other trade column of the line (general and
    special trade: two statistics, equal on most lines). tabgencom p95/imp r014 cs_qty 360 against cg_qty; p94/exp r084 cg_qty."""
    el = book("p95/imp")
    st = el.state()
    with pytest.raises(lib.DigaError, match=r"cg_qty and cs_qty differ on \d+ of \d+ lines of this table .*not one figure printed twice; what it shows is where to look"):
        settles.check(el, st, "r014", "cs_qty", "360", "same:r014/cg_qty")
    assert settles.check(el, st, "r014", "cs_qty", "360", "same:p157/left/r039/cs_net")["text"] == "360"       # the true one: another table
    e2 = book("p94/exp")
    s2 = e2.state()
    assert s2["rows"]["r084"]["cg_qty"] == s2["rows"]["r084"]["cs_qty"]
    with pytest.raises(lib.DigaError, match=r"cs_qty and cg_qty differ on \d+ of \d+ lines"):
        settles.check(e2, s2, "r084", "cg_qty", s2["rows"]["r084"]["cg_qty"], "same:r084/cs_qty")
    tw = settles.twin_columns(e2, s2, "cg_qty", "cs_qty", skip="r084")
    assert tw["differ"] >= 10 and tw["lines"] >= 60 and tw["equal"] > 3 * tw["differ"]
    # the other column is still shown at the doubt, as a witness and worded so
    iss = e2.issue("r084", "cg_qty", "111 or 411", "agent", found_by="reader", why=["look-alike"])
    aligned._CELLS.clear()
    said = "\n".join(aligned.tell(e2, "r084", "cg_qty", iss["id"]) or aligned.evidence(e2).lines(aligned.evidence(e2).cell("r084", "cg_qty")))
    assert "the line's cs_qty prints " in said and "a witness, not proof" in said and "same:r084" not in said
    # judge 35f2: no count of equal lines makes two columns one figure printed twice (60 equal lines took tabgencom p146/right's
    # general and special trade values, which differ on 4,474 of 10,414 lines of the book): refused whatever the count
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}]

    def twice(name, n):
        t = book(name)
        t.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": {"label": f"line {k}", "a": str(100 + 7 * k), "b": str(100 + 7 * k)}}
                                      for k in range(n)], {"reader": "vlm", "model": "test"}, "reader")
        return t
    t = twice("p10/t", 70)
    with pytest.raises(lib.DigaError, match=r"a and b are two columns of one line, and no sum of the line dig-a believes makes one the total of "
                                             r"the other: they are equal on all 69 lines of this table dig-a can compare, which two statistics "
                                             r"that agree here are too.*where to look, not one figure printed twice"):
        settles.check(t, t.state(), "r005", "b", "128", "same:r005/a")
    few = twice("p12/t", 12)          # the parts the table goes on from are counted too, and the count says so
    with pytest.raises(lib.DigaError, match=r"equal on all 81 lines of this table and the parts beside it dig-a can compare"):
        settles.check(few, few.state(), "r005", "b", "128", "same:r005/a")
    assert settles.twin_columns(few, few.state(), "a", "b", skip="r005")["parts"] == ["p12/t", "p10/t"]
    # the witness line at the doubt says the same of a column equal on every line: where to look, never a claim
    iss2 = t.issue("r005", "b", "128 or 123", "agent", found_by="reader", why=["look-alike"])
    aligned._CELLS.clear()
    said = "\n".join(aligned.tell(t, "r005", "b", iss2["id"]) or [])
    assert "same:r005" not in said and ("a witness, not proof" in said or "the line's a prints" not in said)


def test_cells_restored_together_are_each_said_by_their_own_value(book, capsys):
    """judge 1725: tabgencom p119/imp r003 droits was decided `use 4` with the words "settled 47", the other cell of the joint sum."""
    el = _small(book, [("a", "1?"), ("b", "?0"), ("c", "5"), ("Total", "48")], "p8/t")
    assert cli.main(["decide", f"{el.ref}/r001/val", "--use", "13", "--settled-by", "sum:r004/val=r001/val+r002/val+r003/val",
                     "--with", "r002/val=30", "--why", "faint", "--evidence", "column-sum", "--by", "agent"]) == 0
    st = el.state()
    by_cell = {(i["row"], i["col"]): i for i in st["issues"].values() if i["open"]}
    assert by_cell[("r001", "val")]["decision"].startswith("settled 13") and by_cell[("r001", "val")]["use"] == "13"
    assert by_cell[("r002", "val")]["decision"].startswith("settled 30") and "13" not in by_cell[("r002", "val")]["decision"].split(":")[0]


def test_same_on_the_lines_other_column_holds_as_the_lines_own_sum(book):
    """After judge 1725: of the 28 restorations in the library that rest on `same:` naming another column of their own line, 22 are a
    total and the one part printed on that line (anuario-es-1943 pdf 173: 19; Mappas pdf 16, 23). mappas-brasil-1841-42 p23/navegacao
    r002 (Cabotagem): national ships '4.?95', total 4.095, the foreign column blank. The value is right and arithmetic proves it: the
    claim holds as the line's sum, and is recorded and said so; an accepted unit is not failed for it."""
    d = json.loads((Path(__file__).parent / "data" / "r132" / "mappas_p23.json").read_text(encoding="utf-8"))
    el = book("p23/navegacao")
    el.add_reading("table", d["columns"], d["rows"], {"reader": "import"}, "typist")
    for r, role in d["roles"].items():
        el.set_role(r, role, "typist")
    st = el.state()
    assert st["rows"]["r002"]["estrangeiras_navios"] == "" and st["rows"]["r002"]["nacionaes_navios"] == "4.?95"
    got = settles.check(el, st, "r002", "nacionaes_navios", "4.095", "same:r002/total_navios")
    assert got["kind"] == "sum" and got["total"] == "book/p23/navegacao/r002/total_navios" and got["parts"] == ["book/p23/navegacao/r002/nacionaes_navios"]
    assert got["line"]["given_as"] == "same:r002/total_navios" and got["line"]["nothing"] == ["estrangeiras_navios"] and got["line"]["holds"][0] >= 3
    said = settles.say(got)
    assert "is the sum of the line's estrangeiras_navios, nacionaes_navios" in said and "the only one of them printed on this line" in said
    assert "printed whole" not in said
    # what the library holds (the claim as it was recorded), and the claim as it is recorded now: both still hold
    old = {"kind": "same", "cell": "book/p23/navegacao/r002/total_navios", "text": "4.095"}
    assert settles.holds(el, st, "r002", "nacionaes_navios", "4.095", old) and settles.holds(el, st, "r002", "nacionaes_navios", "4.095", got)
    iss = el.issue("r002", "nacionaes_navios", "second digit under a blot", "unit", found_by="reader", why=["smudge"])
    el.decide(iss["id"], "the total of the line", "unit", use="4.095", settles=[old])
    assert settles.restored(el, el.state(), "r002", "nacionaes_navios") == "4.095" and settles.same_items("book", pages=[23]) == []
    # a line whose other part prints a figure is no such sum: the two columns are then measured, and differ
    with pytest.raises(lib.DigaError, match="prints '1.724', not '168'"):
        settles.check(el, st, "r001", "nacionaes_navios", "168", "same:r001/total_navios")
    with pytest.raises(lib.DigaError, match="differ on"):          # no sum of the line backs it, and the columns differ elsewhere
        settles.check(book("p95/imp"), book("p95/imp").state(), "r014", "cs_qty", "360", "same:r014/cg_qty")
    # the catch-up lists what still rests on a `same:` the check does not take, with what to record instead
    e2 = book("p95/imp")
    i2 = e2.issue("r014", "cs_qty", "360 or 300", "unit", found_by="reader", why=["look-alike"])
    e2.decide(i2["id"], "the general trade prints 360", "triage", use="360", settles=[{"kind": "same", "cell": "book/p95/imp/r014/cg_qty", "text": "360"}])
    assert settles.restored(e2, e2.state(), "r014", "cs_qty") is None
    item, = settles.same_items("book", pages=[95])
    assert item["kind"] == "same" and item["where"] == "book/p95/imp" and item["cells"] == [i2["id"]]
    assert "the two columns differ on other lines" in item["what"] and "same:pN/PART/ROW/COL" in item["fix"]
    assert "sum:ROW/TOTAL=ROW/PART" not in item["fix"]


def test_a_sum_of_one_part_across_two_columns_of_a_line_goes_through_the_same_gate(book):
    """Judge 22f2: `sum:r014/cs_qty=r014/cg_qty` (tabgencom pdf 95, the special and the general trade's quantity) was taken where
    `same:r014/cg_qty` was refused: the same claim in other words. It holds as the line's own sum or not at all."""
    el = book("p95/imp")
    st = el.state()
    with pytest.raises(lib.DigaError, match=r"sum:r014/cs_qty=r014/cg_qty: cg_qty and cs_qty differ on \d+ of \d+ lines of this table .*"
                                             r"`same:` and a `sum:` of the two are refused alike"):
        settles.check(el, st, "r014", "cs_qty", "360", "sum:r014/cs_qty=r014/cg_qty")
    with pytest.raises(lib.DigaError, match="differ on"):                  # whichever of the two is written as the total
        settles.check(el, st, "r014", "cs_qty", "360", "sum:r014/cg_qty=r014/cs_qty")
    assert settles.check(el, st, "r014", "cs_qty", "360", "same:p157/left/r039/cs_net")["text"] == "360"       # the true one stands
    # where the line's own sum backs it (Mappas pdf 23: the total and its one printed part), it holds, as that sum, however given
    d = json.loads((Path(__file__).parent / "data" / "r132" / "mappas_p23.json").read_text(encoding="utf-8"))
    m = book("p23/navegacao")
    m.add_reading("table", d["columns"], d["rows"], {"reader": "import"}, "typist")
    for r, role in d["roles"].items():
        m.set_role(r, role, "typist")
    got = settles.check(m, m.state(), "r002", "nacionaes_navios", "4.095", "sum:r002/total_navios=r002/nacionaes_navios")
    assert got["kind"] == "sum" and got["line"]["given_as"] == "sum:r002/total_navios=r002/nacionaes_navios"
    assert got["line"]["nothing"] == ["estrangeiras_navios"] and settles.holds(m, m.state(), "r002", "nacionaes_navios", "4.095", got)
    # a sum of one part down a column (a total over lines that print nothing but one) is another matter and stands
    e3 = book("p318/right")
    s3 = e3.state()
    assert settles.check(e3, s3, "r014", "droits", s3["rows"]["r014"]["droits"], "sum:r014/droits=r012/droits")["kind"] == "sum"
    # the catch-up lists a restoration recorded on such a sum, and names the claim dig-a's check takes where the table prints the
    # figure whole on another line (Mappas pdf 8 r050: the recapitulation, same:r056/valores)
    i2 = el.issue("r014", "cs_qty", "360 or 300", "unit", found_by="reader", why=["look-alike"])
    el.decide(i2["id"], "the general trade prints 360", "triage", use="360",
              settles=[{"kind": "sum", "total": "book/p95/imp/r014/cs_qty", "parts": ["book/p95/imp/r014/cg_qty"]}])
    assert settles.restored(el, el.state(), "r014", "cs_qty") is None
    item, = settles.same_items("book", pages=[95])
    assert item["cells"] == [i2["id"]] and "sum:r014/cs_qty=r014/cg_qty: the two columns differ on other lines" in item["every"][0]
    t = book("p30/t")
    cols = [{"id": "label", "name": "label"}, {"id": "valores", "name": "valores"}, {"id": "somma", "name": "somma"}]
    rows = [("Assucar", "10.200", ""), ("Dito mascavo", "4.507", "14.707"), ("Diversos", "114.189", "114.1??"), ("Recapitulação", "", ""),
            ("Assucar", "14.707", ""), ("Ditos diversos", "114.189", ""), ("Somma", "128.896", "")]
    t.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": dict(zip(("label", "valores", "somma"), r))} for k, r in enumerate(rows)],
                  {"reader": "import"}, "typist")
    i3 = t.issue("r003", "somma", "the last digits are cut", "unit", found_by="reader", why=["edge-cut"])
    t.decide(i3["id"], "its only item", "unit", use="114.189", settles=[{"kind": "same", "cell": "book/p30/t/r003/valores", "text": "114.189"}])
    item, = settles.same_items("book", pages=[30])
    assert "dig-a's check takes --settled-by same:r006/valores" in item["every"][0]
