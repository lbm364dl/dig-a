"""R129.5: what the scan has lost is stated once, as a limit of the source (TDC comment c006, complaint c009).

tdc-fr-1867-1876-p1 cuts the column 'Moyenne décennale de 1847 à 1856' at the gutter on every left-hand (even) pdf page: p56 r006
moy_1847_1856 '318,???', p20 r024 holds 2,782,710 where the print shows 2,782,71| (a digit a reader completed). Before, each such cell was
held one at a time and stayed a doubt that first-look refused and no person could answer (8 places on p56). Fixtures are shaped like
those cells on the test book's table (the real library is not needed)."""
import json

import pytest

from diga import cli, firstlook, harness as H, lib, limits as LM, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)


def _t7():
    return Element(lib.Ref.parse("book/p1/t7"))


def test_pages_even_and_odd_and_refusals():
    assert LM.parse_pages("20-30:even") == [20, 22, 24, 26, 28, 30]
    assert LM.parse_pages("21-25:odd, 56") == [21, 23, 25, 56]
    assert LM.say_pages(LM.parse_pages("20-30:even")) == "every even pdf page 20-30"
    with pytest.raises(lib.DigaError):
        LM.parse_pages("20-30:left")
    with pytest.raises(lib.DigaError):
        LM.parse_pages("590", total=578)


def test_held_forms_keep_what_is_printed():
    assert LM.form_fits("2,782,71?", "2,782,710") is None          # p20 r024: the reader's last digit is not printed
    assert LM.form_fits("?,???", "1,063") is None
    assert LM.form_fits("2,782,710", "2,782,710")                  # no '?': a figure printed whole is said with --whole
    assert LM.form_fits("2,783,71?", "2,782,710")                  # shows a digit the cell does not have there
    assert LM.held("318,???") and LM.held("") and not LM.held("318,412")


def test_a_limit_takes_its_cells_out_of_every_queue_and_says_itself(library, tmp_path, capsys):
    el = _t7()
    # a disagreement on a cell the scan cut: before the limit, a place for a first look
    i = el.issue("r002", "cassava", "reading vlm-2 has '3' here", "agent", found_by="disagreement:vlm-2")
    assert ("r002", "cassava") in {(p["row"], p["col"]) for p in firstlook.places(el)}
    # stating the limit asks for its words and a print reason
    assert run("limit", "book", "--pages", "1", "--column", "cassava", "--why", "misread", "--what", "the leading digits",
               "--seen", "the column runs into the gutter") == 1
    assert run("limit", "book", "--pages", "1", "--why", "edge-cut", "--what", "the leading digits", "--seen", "x" * 12) == 1   # no column or region
    assert run("limit", "book", "--pages", "1", "--column", "cassava", "--why", "edge-cut", "--what",
               "the leading digit of each figure; the last is cut", "--seen", "the column runs into the gutter, its last digits cut") == 0
    lim = LM.limits("book")["L001"]
    assert lim["pages"] == [1] and lim["col"] == "cassava"
    # whole figures under it are named (a digit a reader completed?) until given a form or said printed whole
    capsys.readouterr()
    assert run("limit", "book") == 0
    out = capsys.readouterr().out
    assert "whole figure under the limit: book/p1/t7/r001/cassava '7'" in out and "3 hold a whole figure" in out
    from test_progress import HARNESS
    H.path("book").write_text(HARNESS)
    assert run("harness", "next", "book") == 0
    unit = H.state("book")[1]["u1"]["unit"]
    problems = H.verify("book", unit, H.load("book"), fresh=True)
    assert any("under a stated limit of the source hold a whole figure" in p for p in problems)
    # the forms: one call for the table, the cells hold only what is printed
    f = tmp_path / "forms.txt"
    f.write_text("r002 ?\nr003 1?   # the 5 is cut\n", encoding="utf-8")
    bad = tmp_path / "bad.txt"
    bad.write_text("r002 9?\n", encoding="utf-8")
    assert run("limit", "book/p1/t7", "--forms", str(bad)) == 0            # '9?' for '8': length differs, nothing to compare digit by digit
    assert el.state()["rows"]["r002"]["cassava"] == "9?"
    assert run("limit", "book/p1/t7", "--forms", str(f)) == 0
    st = el.state()
    assert st["rows"]["r002"]["cassava"] == "?" and st["rows"]["r003"]["cassava"] == "1?"
    assert run("limit", "book/p1/t7", "--whole", "r001", "--seen", "7 printed whole, clear of the gutter") == 0
    assert not LM.whole_figures(el)
    # the doubt on the cut cell is no place for a first look, waits for no person, and hand-in accepts it
    assert ("r002", "cassava") not in {(p["row"], p["col"]) for p in firstlook.places(el)}
    viewer._ATT_EL.clear()
    att = viewer.attention("book", 1, with_comments=False)
    e = next(x for x in att["decided"] if x.get("id") == i["id"])
    assert e["limit"] == "L001" and "Lost from the scan" in e["what"]
    assert not [x for x in att["entries"] if x.get("row") in ("r002", "r003") and x.get("col") == "cassava"]
    problems = H.verify("book", unit, H.load("book"), fresh=True)
    assert not any(i["id"] in p for p in problems) and not any("whole figure" in p for p in problems)
    review = viewer.element_review(el)
    assert all(x.get("limit") == "L001" and x["weight"] == 0.0 for x in review if x.get("row") in ("r002", "r003") and x.get("col") == "cassava")
    # the viewer's card and banner, and the export
    v = viewer.element_view("book/p1/t7")
    assert v["limits"]["r002|cassava"]["id"] == "L001" and v["limit_list"][0]["what"].startswith("the leading digit")
    out = tmp_path / "t7.csv"
    assert run("export", "book/p1/t7", "--out", str(out)) == 0
    status = (tmp_path / "t7.csv.status.csv").read_text(encoding="utf-8")
    assert "lost from the scan (edge-cut; limit L001 of the source, pdf 1)" in status
    meta = json.loads((tmp_path / "t7.csv.diga.json").read_text(encoding="utf-8"))
    assert meta["limits"][0]["id"] == "L001" and meta["limits"][0]["column"] == "cassava"
    # dropped, the doubt waits for a look again
    assert run("limit", "book", "--drop", "L001", "--reason", "test: the column is whole on a better scan") == 0
    assert ("r002", "cassava") in {(p["row"], p["col"]) for p in firstlook.places(el)}


def test_forms_refuse_a_cell_under_no_limit_and_a_bad_line(library, tmp_path):
    assert run("limit", "book", "--pages", "1", "--column", "rice", "--why", "binding", "--what", "the first digit of each figure",
               "--seen", "the binding hides the right half of the column") == 0
    f = tmp_path / "f.txt"
    f.write_text("r001 ?0\nr009 ??\nnonsense\n", encoding="utf-8")
    assert run("limit", "book/p1/t7", "--forms", str(f)) == 1
    assert _t7().state()["rows"]["r001"]["rice"] == "30"          # nothing written when a line is refused


def test_a_hold_for_a_cut_figure_names_the_limit(library, capsys):
    assert run("hold", "book/p1/t7/r002/cassava", "--to", "?", "--seen", "cut at the gutter", "--use", "8", "--decision", "cut",
               "--why", "edge-cut", "--evidence", "no-support") == 0
    assert "dig-a limit book --pages … --column cassava --why edge-cut" in capsys.readouterr().err


def test_listing_the_limits_changes_no_book_and_accepted_units_catch_up():
    """Judge 74a5: `dig-a limit SLUG` (a listing) was refused under a run token; the new hand-in problem has its catch-up rule."""
    import argparse
    from diga import runner
    ns = lambda **k: argparse.Namespace(cmd="limit", pages=None, forms=None, whole=None, drop=None, **k)
    assert not runner.changes_book(ns())
    assert runner.changes_book(argparse.Namespace(cmd="limit", pages="20-578:even", forms=None, whole=None, drop=None))
    assert "limits" in H.CATCH_UP


def test_a_value_to_use_given_under_a_limit_is_checked_again_at_hand_in(library):
    """The limit accepts a cut cell's doubt as asked of nobody; a value to use put on it by a claim is still checked (tdc pdf 512
    r030 '13,69?' was given 13,690 by a `read:` claim under L446): the claim no longer holds there, and hand-in says so."""
    el = _t7()
    assert run("limit", "book", "--pages", "1", "--column", "cassava", "--why", "edge-cut", "--what", "the leading digit of each figure",
               "--seen", "the column runs into the gutter, its last digits cut") == 0
    el.correct("r003", "cassava", "1?", "agent", "held: cut at the gutter", "1?: the gutter takes the last digit")
    iid = el.issue("r003", "cassava", "held: the print does not show every digit", "agent", why=["edge-cut"])["id"]
    claim = {"kind": "read", "cell": "book/p1/t7/r003/cassava", "use": "15", "at": [1], "digit": "5", "families": "the vision model",
             "readers": {"5": ["the vision model on the table"]}}
    el.decide(iid, "settled 15: read claim checked", "agent", use="15", settles=[claim])
    from test_progress import HARNESS
    H.path("book").write_text(HARNESS.replace("no_open_issues_without_decision = false", "no_open_issues_without_decision = true"))
    assert run("harness", "next", "book") == 0
    problems = H.verify("book", H.state("book")[1]["u1"]["unit"], H.load("book"), fresh=True)
    assert any(f"open issue {iid} on book/p1/t7: the evidence it was settled by no longer holds" in p for p in problems)
