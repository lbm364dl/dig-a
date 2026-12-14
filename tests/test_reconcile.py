"""Reconcile first: a figure every vision-model reading misread, which a reader of another family reads and a sum closes only with,
is proposed plainly; what speaks against a proposal is said beside it; the agent accepts, recorded as reconciled with a claim dig-a
checks; a value only a sum implies, or one the joint test leaves open, is not proposed.

Real rows: TDC pdf 158, lines r005..r009 ('bruts ou raffinés, autres que blancs': Portugal, Espagne, Saint-Pierre et pêche, Autres
pays, Quantités). All three readings of the vision model read Espagne 1867 as 10,310; the PDF's text layer and the book's own digits
read 10,340, which the unit later put in after a look; 57,353 + 10,340 + 52,974 + 11,004 = 131,671 as printed. Measured beside it
(docs/readers.md): on the sixteen units of that book the rule allows 319 corrections and none disagrees with the finished tables."""
import json

import pymupdf
import pytest

from diga import aligned, cli, guide, lib, reconcile, timesplit
from diga.element import Element

COLS = [{"id": "pays", "name": "PAYS DE PROVENANCE"}, {"id": "1867", "name": "1867"}, {"id": "1868", "name": "1868"},
        {"id": "1869", "name": "1869"}]
PRINT = [("Portugal", "57,353", "79,125", "58,071"), ("Espagne", "10,340", "28,811", "3,823"),
         ("Saint-Pierre et pêche", "52,974", "60,645", "72,885"), ("Autres pays", "11,004", "25,571", "10,236"),
         ("Quantités", "131,671", "194,152", "145,015")]
MISREAD = {(1, "1867"): "10,310"}          # what all three readings of the vision model read


def _rows(misread: dict) -> list[dict]:
    return [{"id": f"r{k + 1:03d}", "cells": {"pays": p, "1867": misread.get((k, "1867"), a), "1868": misread.get((k, "1868"), b), "1869": misread.get((k, "1869"), c)}}
            for k, (p, a, b, c) in enumerate(PRINT)]


def _witness(lines_digits):
    return {"PDF text layer": [{"y": 100.0 + 20 * k, "digits": set(d), "h": 10.0} for k, d in enumerate(lines_digits)]}


def _digits_of_print(swap: dict | None = None):
    out = []
    for k, row in enumerate(PRINT):
        ds = set()
        for j, v in enumerate(row[1:]):
            v = (swap or {}).get((k, COLS[j + 1]["id"]), v)
            ds.add(v.replace(",", ""))
        out.append(ds)
    return out


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    aligned._CELLS.clear()

    def make(misread=MISREAD, witness=None, more=None):
        el = Element(lib.Ref("book", 1, "table"))
        for k in range(3):              # three readings of one model, apart only in how they write a label
            rows = _rows(misread)
            rows[3]["cells"]["pays"] += "." * k
            el.add_reading("table", COLS, rows, {"reader": "vlm", "model": "test"}, "reader")
        el.set_role("r005", "total", "test")
        W = _witness(_digits_of_print() if witness is None else witness)
        W.update({k: [{"y": 100.0 + 20 * j, "digits": set(d), "h": 10.0} for j, d in enumerate(v)] for k, v in (more or {}).items()})
        monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: W)
        aligned._CELLS.clear()
        return el
    return make


def test_a_figure_every_model_reading_misread_is_corrected_when_another_family_reads_it_and_the_sum_closes_only_with_it(book):
    el = book()
    P = reconcile.plan(el)
    fix = P["proposals"]
    assert [(x["row"], x["col"], x["now"], x["value"], x["grade"]) for x in fix] == [("r002", "1867", "10,310", "10,340", "plain")]
    assert fix[0]["families"] == [reconcile.TEXT] and not fix[0]["against"] and fix[0]["claims"]
    assert P["families"][aligned.VISION] == 3                 # three readings of one model: counted, and one family
    assert not [x for x in aligned.settle_plan(el) if x["act"] == "fix"]       # the kept readings alone give nothing to correct it to


def test_accept_records_the_correction_as_not_looked_at_with_its_claim(book, capsys, tmp_path):
    el = book()
    assert cli.main(["reconcile", "book/p1/table"]) == 0
    out = capsys.readouterr().out
    assert "plainly supported" in out and "r002/1867" in out and "--accept plain" in out
    assert "The book's record: no correction reconciled with no look on this book yet" in out
    assert el.state()["rows"]["r002"]["1867"] == "10,310"              # the listing writes nothing
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    st = el.state()
    assert st["rows"]["r002"]["1867"] == "10,340"
    e = [e for e in el.events() if e["event"] == "correct"][-1]
    assert not e.get("seen") and e["evidence"]["basis"] == "reconciled" and e["evidence"]["looked"] is False
    assert e["evidence"]["families"] == [reconcile.TEXT] and "r005/1867" in e["evidence"]["relation"]
    assert e["evidence"]["claims"] and e["evidence"]["read"] == {reconcile.TEXT: ["PDF text layer on the line"]}
    assert "recorded as reconciled" in capsys.readouterr().out
    assert reconcile.unheld(el) == []
    assert cli.main(["trace", "book/p1/table/r002/1867"]) == 0
    assert "[not looked at: reconciled: read so by the text layer" in capsys.readouterr().out
    out = tmp_path / "t.csv"
    assert cli.main(["export", "book/p1/table", "--out", str(out)]) == 0
    status = (tmp_path / "t.csv.status.csv").read_text(encoding="utf-8")
    assert "corrected with no look, reconciled: read so by the text layer; the sum" in status
    assert "corrected after a look at the page" not in status


def test_a_value_no_other_family_reads_is_not_written_whatever_the_sum_says(book):
    el = book(witness=_digits_of_print({(1, "1867"): "10,310"}))       # the text layer misreads it as the model does
    P = reconcile.plan(el)
    assert not P["proposals"]
    s = next(s for s in P["sums"] if any(k == ("r002", "1867") for k, _f in s["cells"]))
    assert s["gap"] == 30 and not s["single"]                 # a sum that fails and no value read closes it: the short list
    assert any(any(k == ("r002", "1867") for k, _f in b["cells"]) for b in P["blocks"])        # said once, as the sum


def test_accept_takes_the_cells_named_and_refuses_what_is_not_proposed(book, capsys):
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r003/1867"]) != 0              # no proposal there
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867=10,999"]) != 0       # not the proposal's value
    assert "not 10,999" in capsys.readouterr().err
    assert el.state()["rows"]["r002"]["1867"] == "10,310"
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867=10,340"]) == 0
    assert el.state()["rows"]["r002"]["1867"] == "10,340"


def test_a_misprint_kept_on_the_total_makes_its_lines_proposals_contested(book, capsys):
    """TDC pdf 209 r033..r036 1876: 166,036 + 55,978 + 2,124 prints 224,738 (a misprint the unit kept, seen on the print); the
    text layer misreads 166,036 as 166,636, which closes the sum. With the misprint on record the proposal is contested, and says
    why; accepting it plainly does not take it."""
    el = book()
    iss = el.issue("r005", "1867", "states 131,671, but the sum of r001..r004 is 131,641 (off by 30)", "dig-a check", found_by="check:sum",
                   why=["sum-off"], detail={"axis": "rows", "members": ["r001", "r002", "r003", "r004"]})
    el.resolve(iss["id"], "misprint kept", "test", note="the total is printed so", seen="131,671")
    aligned._CELLS.clear()
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "contested" and "the print's own sum is off" in x["against"][0] and iss["id"] in x["against"][0]
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert el.state()["rows"]["r002"]["1867"] == "10,310"
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867"]) != 0
    assert "--because" in capsys.readouterr().err


def test_two_cells_of_one_sum_read_otherwise_settle_neither_the_joint_test(book):
    """The joint test over the model's own readings: where another line of the sum is read otherwise by one of them, another value
    of this cell would close it too, and nothing is corrected (four such cells in the measurement, all kept as printed by the unit)."""
    el = book()
    el.add_reading("table", COLS, _rows({(1, "1867"): "10,340", (3, "1867"): "11,034"}), {"reader": "vlm", "model": "test"}, "reader")
    aligned._CELLS.clear()
    assert all((x["row"], x["col"]) != ("r004", "1867") for x in reconcile.plan(el)["proposals"])


def test_a_failing_sum_names_the_value_read_that_closes_it(book):
    el = book()
    C = aligned.evidence(el, witnesses=True)
    sums = reconcile.failing_sums(C, reconcile.sources(C))
    s = next(s for s in sums if any(k == ("r002", "1867") for k, _f in s["cells"]))
    assert s["single"] == [(("r002", "1867"), "10340")] or [(k, v.replace(",", "")) for k, v in s["single"]] == [(("r002", "1867"), "10340")]


def test_a_figure_on_the_line_far_from_the_cell_is_no_reading_of_it(book):
    """A witness figure on the line is taken as a reading of a cell only when it is one or two digits away from what the cell holds
    and no other cell of the line holds it."""
    el = book()
    C = aligned.evidence(el, witnesses=True)
    S = reconcile.sources(C)
    assert [w for f, _who, w in S[("r002", "1867")] if f == reconcile.TEXT and w != "10,310"] == ["10,340"]
    assert all(w.replace(",", "") not in ("28811", "3823") for _f, _who, w in S[("r002", "1867")])


def test_next_says_reconcile_after_a_table_is_read_and_check_ends_with_it(book, capsys, monkeypatch):
    el = book()
    monkeypatch.setattr(guide, "in_run", lambda: True)
    monkeypatch.setattr(guide, "entries", lambda kind=None: [])
    monkeypatch.setattr(guide, "_new_here", lambda el: False)
    nxt = guide.next_line("book/p1/table")
    assert "dig-a reconcile book/p1/table" in nxt and "look only where it is contested or something seems off" in nxt
    assert cli.main(["check", "book/p1/table"]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert "Reconcile first: dig-a reconcile book/p1/table proposes" in last and "only where it is contested" in last


def test_the_time_split_counts_corrections_by_what_they_rest_on(book, monkeypatch):
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain", "--by", "agent of run R1"]) == 0
    assert cli.main(["fix", "book/p1/table/r003/1868", "--to", "60,646", "--seen", "60,646", "--reason", "test",
                     "--by", "agent of run R1"]) == 0
    monkeypatch.setattr(timesplit, "_unit_pages", lambda slug, unit: {1})
    assert timesplit.corrections_of({"id": "R1", "slug": "book", "unit": "u"}) == {"reconciled": 1, "looked": 1}


def test_the_viewer_says_reconciled_not_looked_at(book):
    from diga import viewer
    book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    src = (viewer.PAGE / "js" / "15-ocr-figures.js").read_text(encoding="utf-8")
    assert 's.how==="reconciled"?"reconciled, not looked at"' in src
    code = (viewer.PAGE.parent / "viewer.py").read_text(encoding="utf-8")
    assert 'settled.update(how="reconciled"' in code


def test_a_sum_whose_other_lines_print_nothing_corrects_nothing(book, monkeypatch):
    """TDC pdf 177 r019..r024, the oldest decade mean: only Angleterre prints one (5,425), the TOTAL line another (1,023); a reading
    that set the total's figure on Angleterre 'closes' the sum, which says nothing but that the line equals its total."""
    el = Element(lib.Ref("book", 1, "table"))
    for k in range(3):
        rows = _rows({})
        for j in range(4):
            rows[j]["cells"]["1869"] = ""
        rows[1]["cells"]["1869"] = "5,425" if k == 0 else "1,023"
        rows[4]["cells"]["1869"] = "1,023"
        rows[3]["cells"]["pays"] += "." * k
        el.add_reading("table", COLS, rows, {"reader": "vlm", "model": "test"}, "reader")
    el.set_role("r005", "total", "test")
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: _witness(_digits_of_print()))
    aligned._CELLS.clear()
    plan = {(x["row"], x["col"]): x for x in aligned.settle_plan(el)}
    x = plan.get(("r002", "1869"))
    assert x["act"] == "skip" and "print nothing" in x["why"]


def test_a_proposal_resting_on_a_figure_on_the_line_two_digits_off_is_contested(book):
    """indisch p171 r036/tot_m: 342 'corrected' to 292 by an OCR figure on the line, two digits off, which closed the sum.
    Here every model reading has 19,330 where 10,340 is printed and the text layer reads 10,340 on the line: two digits off, the
    proposal is contested and says why (one digit off is plain: the first test)."""
    el = book(misread={(1, "1867"): "19,330"})
    P = reconcile.plan(el)
    x = next(x for x in P["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "contested" and "two digits or more off" in x["against"][0] and not x["families"]
    assert reconcile.supports("PDF text layer on the line", "10,340", "10,310")
    assert not reconcile.supports("OCR (paddle) on the line", "292", "342")             # under 4 digits
    assert not reconcile.supports("OCR (paddle) on the line", "10,340", "19,330")       # two digits off
    assert not reconcile.supports("the book's own digits", "292", "342")                # its box is the cell's word only for 342
    assert reconcile.supports("the book's own digits", "342", "342")


def test_another_family_reading_the_tables_figure_at_the_cell_contests_with_the_measure_beside_it(book, monkeypatch, capsys):
    """tabgencom p64/imp r014, p77/exp r080, p79/imp r006: the book's own digits read a 4 where the table has a 1, a sum closes with
    it, and the OCR's word at the cell reads the table's 1. On TDC the OCR shares the model's misreads (4 as 1). Neither is a rule:
    the proposal is contested, with how often the two families shared a misread on the book's settled cells; the agent decides.
    A figure on the line read alike speaks against it too, measured the same way."""
    ocr = _digits_of_print({(1, "1867"): "10,310"})
    el = book(more={"OCR (paddle)": ocr})
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "contested" and x["against"] == ["the OCR engines (OCR (paddle) on the line) reads the table's 10,310"]
    el = book()
    from diga import glyphs
    orig = reconcile.sources

    def with_own(C):                    # the book's own digits read the table's figure at the cell
        S = orig(C)
        S.setdefault(("r002", "1867"), []).append((glyphs.FAMILY, glyphs.WHO, "10,310"))
        return S
    monkeypatch.setattr(reconcile, "sources", with_own)
    aligned._CELLS.clear()
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "contested" and x["against"] == ["the book's own digits reads the table's 10,310"]
    assert x["shared"] == [glyphs.FAMILY] and x["kind"] == ("1", "4")
    assert cli.main(["reconcile", "book/p1/table"]) == 0
    out = capsys.readouterr().out
    assert "contested" in out and "measured: too few settled cells on this book" in out
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867"]) != 0
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867", "--because", "the sum and the text layer; the "
                     "own digits read 1 for 4 on this face"]) == 0
    e = [e for e in el.events() if e["event"] == "correct"][-1]
    assert e["evidence"]["because"].startswith("the sum") and e["evidence"]["against"] == x["against"]
    assert "accepted against the book's own digits reads the table's 10,310, because the sum" in cli.reconciled_words(e["evidence"])


def test_a_totals_gap_settled_as_printed_contests_the_proposal(book):
    """tabgencom p62/exp r054/c03: the total's gap was settled 'as printed' after every line was compared; the proposal the sum
    would make is contested, with that record as the reason."""
    el = book()
    iss = el.issue("r005", "1867", "states 131,671, but the sum of r001..r004 is 131,641 (off by 30)", "dig-a check", found_by="check:sum",
                   why=["sum-off"], detail={"axis": "rows", "members": ["r001", "r002", "r003", "r004"]})
    el.resolve(iss["id"], "as printed", "test", note="every line compared at 500 dpi", seen="131,671")
    aligned._CELLS.clear()
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "contested" and "as printed" in x["against"][0]


def test_a_gap_settled_on_another_part_stops_a_sum_over_two_parts():
    """The total of a block over two pages stands on the next part (`p63/exp/r033`): its gap settled there stops the sum here."""
    st = {"rows": {"r033": {"cg_val": "5.000"}}, "notes": [],
          "issues": {"i023": {"id": "i023", "row": "r033", "col": "cg_val", "value": "5.000", "open": False, "outcome": "as printed",
                              "why": ["sum-off"], "found_by": "dig-a check"}}}

    class C:
        def _where(self, rk):
            assert rk == "p63/exp/r033"
            return None, st, "r033"
    off = aligned._OffOver({}, C())
    assert off and ("p63/exp/r033", "cg_val") in off and "i023" in off[("p63/exp/r033", "cg_val")]
    assert ("p63/exp/r032", "cg_val") not in off and ("r001", "c03") not in off


def test_a_superscript_in_a_cell_is_no_digit_of_its_figure(book):
    """Judge cceb: the listing crashed on 16 accepted tables of 4 books (tabgencom p234, p288-291, p312; indisch p242, …; mulhall
    p28; fao-1953 p174) where a cell carried a note's call '31¹': str.isdigit counts ¹, the figure's digits ran out."""
    assert reconcile._as_printed("32", "31¹", None) == "32¹"
    assert reconcile._as_printed("57358", "57,353¹", None) == "57,358¹"
    el = book(misread={(0, "1867"): "57,353¹"}, witness=_digits_of_print({(0, "1867"): "57,358"}))
    reconcile.plan(el)                  # no StopIteration


def test_the_listing_suggests_one_strip_reading_where_much_is_open(book, capsys, monkeypatch):
    el = book(witness=_digits_of_print({(1, "1867"): "10,310"}))        # one failing sum no value read closes: 1 of 20 figures
    assert reconcile.plan(el)["strips"] is None                          # 5% < 7%
    monkeypatch.setattr(reconcile, "STRIPS_OPEN", 0.02)
    assert reconcile.plan(el)["strips"] is None                          # 5 lines: one strip would be a whole reading again
    monkeypatch.setattr(reconcile, "STRIPS_LINES", 4)
    sx = reconcile.plan(el)["strips"]
    assert sx and sx["command"] == "dig-a reread book/p1/table --bands 4" and sx["kept"] is None
    assert cli.main(["reconcile", "book/p1/table"]) == 0
    out = capsys.readouterr().out
    assert "dig-a reread book/p1/table --bands 4" in out and "one witness however many agree" in out and "Yours to decide" in out


def test_strips_cover_the_whole_table_not_the_region_of_an_earlier_reread_box(book, monkeypatch):
    """`reread --bands` took the box of the latest reading where the base had none: after a `reread --box` of a few lines, the
    strips covered those lines only, with nothing said."""
    from diga import bands, slips
    el = book()
    el.add_reading("table", COLS, _rows(MISREAD)[:2], {"reader": "vlm", "model": "test"}, "reader", box=[100, 200, 900, 260])
    st = el.state()
    assert slips.table_box(el, st) == [100, 200, 900, 260]               # (what --bands used before)
    box, where = slips.strips_region(el, st)
    assert box is None and "whole page" in where and "100 200 900 260" in where
    seen = {}

    def fake(reader, slug, page, box, names, n, overlap, hint):
        seen["box"] = box
        raise lib.DigaError("stop here")
    monkeypatch.setattr(bands, "read", fake)
    assert cli.main(["reread", "book/p1/table", "--bands", "20"]) != 0
    assert seen["box"] is None
    assert cli.main(["reread", "book/p1/table", "--bands", "20", "--box", "0", "100", "1000", "900"]) != 0
    assert seen["box"] == [0, 100, 1000, 900]


def test_strips_keep_the_table_region_of_a_whole_reading_where_the_base_is_an_import_with_no_box(book, monkeypatch, capsys):
    """Judge c82c: on 911 tables the base is typed (no box) and a vlm reading carries the table's own region; censo-ejidal-mx-1935
    p27 holds t01 and t02. The strips must keep t01's region, not cut the whole page and take t02 in, and say whose box it is."""
    from diga import bands, slips
    book()
    other = Element(lib.Ref("book", 1, "t02"))
    other.add_reading("table", COLS, _rows({}), {"reader": "vlm", "model": "test"}, "reader", box=[60, 700, 919, 919])
    # the vlm reading read first (`dig-a read`, with the table's region), the typed import adopted after it
    t01 = Element(lib.Ref("book", 1, "t01"))
    t01.add_reading("table", COLS, _rows({})[:3], {"reader": "vlm", "model": "test"}, "reader", box=[61, 358, 920, 586])
    imp = t01.add_reading("table", COLS, _rows({}), {"reader": "import"}, "typist")
    t01.adopt(imp["id"], "typed", "test")
    box, where = slips.strips_region(t01, t01.state())
    assert box == [61, 358, 920, 586] and "first reading" in where and "61 358 920 586" in where
    # the import read first; a vlm reread of the whole table (5 of 5 lines) has the region; a later --box over 2 lines is passed over
    t03 = Element(lib.Ref("book", 1, "t03"))
    t03.add_reading("table", COLS, _rows({}), {"reader": "import"}, "typist")
    t03.add_reading("table", COLS, _rows({}), {"reader": "vlm", "model": "test"}, "reader", box=[61, 358, 920, 586])
    t03.add_reading("table", COLS, _rows({})[:2], {"reader": "vlm", "model": "test"}, "reader", box=[61, 500, 920, 540])
    st = t03.state()
    assert slips.table_box(t03, st) == [61, 500, 920, 540]
    box, where = slips.strips_region(t03, st)
    assert box == [61, 358, 920, 586] and "5 of the table's 5 lines" in where
    seen = {}

    def fake(reader, slug, page, box, names, n, overlap, hint):
        seen["box"] = box
        raise lib.DigaError("stop here")
    monkeypatch.setattr(bands, "read", fake)
    assert cli.main(["reread", "book/p1/t03", "--bands", "20"]) != 0
    assert seen["box"] == [61, 358, 920, 586]
    # no reading read it whole from a region: the whole page, said as such, with the tables it takes in
    t04 = Element(lib.Ref("book", 1, "t04"))
    t04.add_reading("table", COLS, _rows({}), {"reader": "import"}, "typist")
    t04.add_reading("table", COLS, _rows({})[:2], {"reader": "vlm", "model": "test"}, "reader", box=[61, 500, 920, 540])
    box, where = slips.strips_region(t04, t04.state())
    assert box is None and "whole page" in where and "61 500 920 540 (2 of 5 lines)" in where
    assert "t02" in where and "t01" in where and "t04)" not in where and "--box" in where


def test_a_failing_sum_dig_a_does_not_hold_counts_as_open_and_settles_nothing(book, monkeypatch):
    """TDC pdf 178 and 184 as the units found them: 54 and 76 figures wrong, and the listing left none open, every column sum
    failing so that too few of their kind closed and dig-a held the print to none. Such sums now count for the strip suggestion."""
    el = book(witness=_digits_of_print({(1, "1867"): "10,310"}))
    C = aligned.evidence(el, witnesses=True)
    orig = C.cell

    def weakened(*a, **k):
        ev = orig(*a, **k)
        return ev and {**ev, "sums": [{**s, "weak": True} for s in ev.get("sums") or []]}
    monkeypatch.setattr(C, "cell", weakened)
    S = reconcile.sources(C)
    assert not reconcile.failing_sums(C, S)
    w = reconcile.failing_sums(C, S, weak_too=True)
    assert w and all(s["weak"] and not s["single"] and not s["pairs"] for s in w)


def test_a_correction_keeps_the_separators_the_cell_writes_its_figure_with(book, monkeypatch):
    """tdc-fr-1867-1876-p1 exp-338-341 (run 20261130T200252): reconcile --apply wrote p338 r011/1875 '11,433,823' as '11438823', the
    OCR's bare word, and nine more cells like it on pdf 338, 339 and 341; the unit then corrected each back by hand, 'with its commas'.
    A correction is written as the cell writes its figure; a reader's value with marks of its own, or a cell with none, is as read."""
    assert reconcile.shaped("11438823", "11,433,823", None) == "11,438,823"
    assert reconcile.shaped("1143882", "11,433,823", None) == "1,143,882"           # a digit fewer: grouped by the book's way
    assert reconcile.shaped("11.438.823", "11,433,823", None) == "11.438.823"       # marks of its own: as read
    assert reconcile.shaped("10340", "10310", None) == "10340"                      # the cell groups nothing
    assert reconcile.shaped("10340", "10 310", None) == "10 340"
    # c270 (pdf 301 r020/1868): the cell misread short with no comma ('282'): written as read: a mark the cell does not print is
    # never guessed from its column (judge 20261130T220031-judge-cfb0: years in body rows, bare 4-digit cells among grouped ones)
    col = ["1,234", "12,345", "999", "4,567"]
    assert reconcile.shaped("2820", "282", None, col) == "2820"
    assert reconcile.shaped("2820", "282", None, ["1234", "12,345", "4,567"]) == "2820"     # the column does not group alike
    assert reconcile.shaped("2820", "282", None, []) == "2820"
    from diga import numfmt
    assert reconcile.shaped("2820", "282", numfmt.DECIMAL_COMMA, ["1,500", "12,250", "4,125"]) == "2820"   # a decimal comma
    assert numfmt.regroup("1143882", "11,433,823") == "1,143,882"
    assert numfmt.regroup("1143882", "11,433", numfmt.DECIMAL_COMMA) == "1143882"   # a decimal comma groups nothing
    el = book()
    real = reconcile.sources

    def bare(C):                            # the other family reads the figure as a bare word, as the OCR does
        return {k: [(f, w, v.replace(",", "")) for f, w, v in xs] for k, xs in real(C).items()}
    monkeypatch.setattr(reconcile, "sources", bare)
    fix = reconcile.plan(el)["proposals"]
    assert [(x["row"], x["col"], x["value"]) for x in fix] == [("r002", "1867", "10,340")]
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert el.state()["rows"]["r002"]["1867"] == "10,340"


def test_a_look_recorded_at_the_cell_makes_the_print_known_and_no_proposal_overwrites_it(book, capsys):
    el = book()
    assert cli.main(["confirm", "book/p1/table/r002/1867", "--no-doubt", "--seen", "10,310"]) == 0
    aligned._CELLS.clear()
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r002", "1867"))
    assert x["grade"] == "known" and "looked at the print and read 10,310" in x["known"]
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r002/1867", "--because", "the sum"]) != 0
    assert "A new look decides" in capsys.readouterr().err
    assert el.state()["rows"]["r002"]["1867"] == "10,310"


def test_a_reconciled_claim_is_checked_again_at_hand_in(book):
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert reconcile.unheld(el) == []
    assert cli.main(["fix", "book/p1/table/r001/1867", "--to", "57,354", "--seen", "57,354", "--reason", "test"]) == 0
    aligned._CELLS.clear()
    gone = reconcile.unheld(el)
    assert [(e["row"], e["col"]) for e, _why in gone] == [("r002", "1867")] and "sum:" in gone[0][1]


def test_shared_misreads_are_counted_from_settled_cells_with_the_count_they_rest_on():
    V, O = aligned.VISION, aligned.OCR
    obs = [{"truth": "1450", "read": {V: ["1150"], O: ["1150"], "the text layer": ["1450"]}}] * 9 + \
          [{"truth": "1150", "read": {V: ["1150"], O: ["1150"], "the text layer": ["1450"]}}] * 3 + \
          [{"truth": "2000", "read": {V: ["2000"], O: ["2000"]}}]           # nobody read otherwise: not counted
    st = reconcile.count(obs)
    assert st[(O, None)] == 12 and st[(O, None, "wrong")] == 9 and st[(O, ("1", "4"))] == 12
    M = {"tables": 2, "stats": st}
    w = reconcile.shared_words(M, O, ("1", "4"))
    assert "were wrong in 9 of 12 settled cells" in w and "reading 1 where another read 4: 9 of 12" in w
    assert "too few" in reconcile.shared_words({"tables": 1, "stats": reconcile.count(obs[:3])}, O, None)


def test_each_listing_measures_its_table_and_the_book_measure_reads_them(book, capsys):
    el = book()
    assert cli.main(["fix", "book/p1/table/r002/1867", "--to", "10,340", "--seen", "10,340", "--reason", "test"]) == 0
    aligned._CELLS.clear()
    reconcile.plan(el)
    M = reconcile.measure("book")
    assert M["tables"] == 1 and M["stats"][(reconcile.TEXT, None)] == 0          # the text layer read it right
    assert cli.main(["reconcile", "book", "--measure"]) == 0
    assert "shared misreads measured on the settled cells of 1 tables" in capsys.readouterr().out


def test_a_review_samples_the_reconciled_corrections_and_the_book_counts_those_found_wrong(book, monkeypatch, capsys):
    from diga import settling
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert reconcile.audit("book") == {"reconciled": 1, "looked": 0, "wrong": 0, "wrong_refs": []}
    monkeypatch.setattr(timesplit, "_unit_pages", lambda slug, unit: {1})
    assert [x["ref"] for x in reconcile.sample("book", {1})] == ["book/p1/table/r002/1867"]
    assert "- book/p1/table/r002/1867 = 10,340" in settling._reconciled_lines("book", "u")
    assert cli.main(["fix", "book/p1/table/r002/1867", "--to", "10,346", "--seen", "10,346", "--reason", "test"]) == 0
    A = reconcile.audit("book")
    assert A["looked"] == 1 and A["wrong"] == 1 and "1 found wrong (100.0%" in reconcile.audit_words(A)
    assert reconcile.sample("book", {1}) == [] and settling._reconciled_lines("book", "u") == []


def test_the_old_apply_is_refused_with_the_new_way(book, capsys):
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--apply"]) != 0
    assert "--accept plain" in capsys.readouterr().err
    assert el.state()["rows"]["r002"]["1867"] == "10,310"


def test_a_proposal_whose_claim_dig_a_refuses_is_contested_and_accept_plain_leaves_it(book, monkeypatch):
    """TDC pdf 198 r020/1870 as its unit found it: the sum's claim was refused by dig-a's own checker (its total doubted: two
    unknowns) while the proposal stood plain, and accepting it stopped half-way. Plain means the claim holds."""
    from diga import settles
    el = book()

    def refuse(*a, **k):
        raise lib.DigaError("a sum with two unknowns settles neither")
    monkeypatch.setattr(settles, "check", refuse)
    x = reconcile.plan(el)["proposals"][0]
    assert x["grade"] == "contested" and "dig-a's claim check refuses it" in x["against"][-1]
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert el.state()["rows"]["r002"]["1867"] == "10,310"


def test_a_look_that_writes_the_same_figure_otherwise_does_not_count_it_wrong(book):
    """TDC pdf 301 r020/1868, 338 r011/1875: units retyped reconciled figures with the commas the print shows; the figure was right."""
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert cli.main(["fix", "book/p1/table/r002/1867", "--to", "10340", "--seen", "10340", "--reason", "marks only"]) == 0
    assert reconcile.audit("book") == {"reconciled": 1, "looked": 1, "wrong": 0, "wrong_refs": []}


def test_hand_in_names_a_reconciled_correction_whose_claim_no_longer_holds(book, monkeypatch):
    from diga import harness as H
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    for name in ("refs_bound", "firstlook_bound", "faithful_bound", "build_bound", "placement_bound", "structure_bound", "legend_bound"):
        monkeypatch.setattr(H, name, lambda *a, **k: False)
    unit, h = {"id": "u", "pages": [1]}, {"done": {"no_open_issues_without_decision": False, "coverage_no_unheld_lines": False}}
    assert not [p for p in H._verify("book", unit, h) if "reconciled to" in p]
    assert cli.main(["fix", "book/p1/table/r001/1867", "--to", "57,354", "--seen", "57,354", "--reason", "test"]) == 0
    aligned._CELLS.clear()
    got = [p for p in H._verify("book", unit, h) if "reconciled to" in p]
    assert len(got) == 1 and got[0].startswith("book/p1/table/r002/1867: reconciled to 10,340") and "no longer holds" in got[0]
    assert "dig-a confirm book/p1/table/r002/1867 --outcome 'as printed' --seen" in got[0]
    assert cli.main(["confirm", "book/p1/table/r002/1867", "--no-doubt", "--seen", "10,340"]) == 0
    aligned._CELLS.clear()
    assert not [p for p in H._verify("book", unit, h) if "reconciled to" in p]


def test_a_look_after_a_reconciled_correction_answers_its_claim(book):
    """exp-550-553, exp-562-563, exp-474-477: units looked at the cells (confirm, as printed) after hand-in refused their claims,
    and hand-in went on refusing. A reconciled correction is checked afterwards by a look; a look that reads its figure answers it."""
    el = book()
    assert cli.main(["reconcile", "book/p1/table", "--accept", "plain"]) == 0
    assert cli.main(["confirm", "book/p1/table/r002/1867", "--no-doubt", "--seen", "10,340"]) == 0
    assert cli.main(["fix", "book/p1/table/r001/1867", "--to", "57,354", "--seen", "57,354", "--reason", "test"]) == 0
    aligned._CELLS.clear()
    assert reconcile.unheld(el) == []


P550 = [("Allemagne", "222,496", "589,618", "886,619"), ("Belgique", "326,179", "730,516", "832,244"),
        ("Angleterre", "4,923,328", "6,504,434", "7,513,431"), ("États-Unis. — Oc. Atl.", "2,572,405", "3,860,424", "3,986,483"),
        ("Autres pays", "1,401,817", "2,363,854", "1,755,152"), ("TOTAL des valeurs", "9,446,225", "14,048,846", "14,973,929")]
COLS550 = [{"id": "pays", "name": "PAYS DE DESTINATION"}, {"id": "1871", "name": "1871"}, {"id": "1872", "name": "1872"},
           {"id": "1873", "name": "1873"}]
OCR_WORD = "3,860,421"


def _p550(tmp_path, monkeypatch, models=("3,860,421", "3,860,424", "3,860,421"), text="3860424"):
    """TDC pdf 550 r044..r049 1872 (exp-550-553): the table, two of three model readings and the OCR read États-Unis 3,860,421; the
    text layer, the third model reading and the book's own digits (sure of every digit) read 3,860,424, which closes the sum. The
    book's own digits read in the box whose OCR word is 3,860,421: the pin calls it the cell's own word while the cell holds
    3,860,421, and one digit off once it holds 3,860,424 (pin._carry reads it again against the corrected figure)."""
    from diga import glyphs
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    doc.save(tmp_path / "book.pdf")
    assert cli.main(["add", str(tmp_path / "book.pdf"), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    el = Element(lib.Ref("book", 1, "table"))
    for us in models:
        el.add_reading("table", COLS550, [{"id": f"r{k + 1:03d}", "cells": {"pays": p, "1871": a, "1872": us if k == 3 else b, "1873": c}}
                                          for k, (p, a, b, c) in enumerate(P550)], {"reader": "vlm", "model": "test"}, "reader")
    el.set_role("r006", "total", "test")
    line = [{v.replace(",", "") for v in vs} for _p, *vs in P550]
    W = {name: [{"y": 100.0 + 20 * k, "digits": d - {"3860424"} | {at} if k == 3 else d, "h": 10.0} for k, d in enumerate(line)]
         for name, at in (("PDF text layer", text), ("OCR (paddle)", "3860421"))}
    monkeypatch.setattr(aligned, "page_witnesses", lambda slug, page: W)

    def reads(el_, st=None):
        now = str(((st or el_.state())["rows"].get("r004") or {}).get("1872") or "")
        box, own = glyphs.box_words({"now": now, "status": "traced" if aligned._digits(now) == aligned._digits(OCR_WORD) else "near",
                                     "token": OCR_WORD, "src": "pin"})
        off = [j for j, (a, b) in enumerate(zip("3860424", aligned._digits(now))) if a != b]
        return {("r004", "1872"): {"now": now, "read": {"box": box, "own": own, "digits": "3860424", "conf": [0.6] * 7,
                                                        "runner": "8309691", "sure": ["sure"] * 7, "off": off, "held": [], "cut": "cc"}}}
    monkeypatch.setattr(glyphs, "reads", reads)
    aligned._CELLS.clear()
    return el


def test_the_book_s_own_digits_reading_against_the_ocr_word_in_their_box_are_not_named_in_a_claim(tmp_path, monkeypatch):
    """exp-550-553 (this cell), exp-562-563 (p562 r009/1872 23,271 -> 23,274, r021/1870 30,120 -> 30,420): a correction accepted
    from reconcile named the book's own digits, and hand-in refused it with the print unchanged: with the claimed figure in the cell
    their box was a digit off it and their reading counted for nothing. They are said beside the proposal, not named in the claim,
    and the claim holds at hand-in."""
    from diga import glyphs
    el = _p550(tmp_path, monkeypatch)
    S = reconcile.sources(aligned.evidence(el, witnesses=True))
    assert (glyphs.FAMILY, glyphs.WHO, "3,860,424") in S[("r004", "1872")]
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r004", "1872"))
    assert x["value"] == "3,860,424" and sorted(x["by_family"]) == sorted([aligned.VISION, reconcile.TEXT])
    assert any(f.startswith(f"{glyphs.WHO} (not in the claim: read in a box") for f in x["for"])
    assert cli.main(["reconcile", "book/p1/table", "--accept", "r004/1872", "--because", "the sum and the text layer"]) == 0
    aligned._CELLS.clear()
    st = el.state()
    assert st["rows"]["r004"]["1872"] == "3,860,424"
    assert glyphs.value(aligned.evidence(el, st, witnesses=True).glyph("r004", "1872")) is None
    assert reconcile.unheld(el) == []


def test_the_book_s_own_digits_alone_against_the_ocr_word_in_their_box_contest_a_proposal(tmp_path, monkeypatch):
    """tabgencom p270/right r053/droits 201 -> 204 was proposed plain on the book's own digits alone (replay of step e3df)."""
    from diga import glyphs
    el = _p550(tmp_path, monkeypatch, models=("3,860,421",) * 3, text="3860421")
    x = next(x for x in reconcile.plan(el)["proposals"] if (x["row"], x["col"]) == ("r004", "1872"))
    assert x["grade"] == "contested" and not x["by_family"]
    assert x["against"][0].startswith(f"only {glyphs.WHO} reads 3,860,424, read in a box that is the cell's own word only while")
