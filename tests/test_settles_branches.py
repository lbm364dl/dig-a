"""Branches of settles.py and numfmt.py that only the reason in a comment held: each case built small, as a test."""
import pytest

from diga import cli, lib, settles
from diga.element import Element
from tests.test_diga import library  # noqa: F401  (the fixture)

REIS = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}


def _table(tmp_path, rows, cols=("label", "v"), numbers=None, where="book/p1/t"):
    if numbers is not None:
        p = lib.source_dir("book") / "source.json"
        src = lib.read_json(p)
        src["numbers"] = numbers
        lib.write_json(p, src)
    csv = tmp_path / "t.csv"
    csv.write_text(",".join(cols) + "\n" + "".join(",".join(r) + "\n" for r in rows), encoding="utf-8")
    assert cli.main(["import", where, str(csv), "--method", "typed by hand"]) == 0
    return Element(lib.Ref.parse(where))


# ---- restored: a 'no' met on a path through a cell being checked holds only on that path ------------------------------------------

def test_a_cell_refused_on_a_path_through_a_cell_being_checked_still_counts_on_a_clean_path(library, tmp_path):
    """r001 '1?' is restored on the block's sum (r003 = r001 + r002), and r003, printed whole, carries that sum's own doubt,
    decided on the same sum. Checking r004 = r001 + r003: r001 is reached first, and through it r003, whose claim runs back to
    r001 (being checked): there r003 is no restoration, and r001 takes its printed 42 under its sum doubt. Reached again from
    r004's own sum, with nothing in between, r003 holds: the first 'no' was that path's only."""
    el = _table(tmp_path, [("a", "1?"), ("b", "30"), ("Somma", "42"), ("Total", "5?")])
    block = {"kind": "sum", "total": "book/p1/t/r003/v", "parts": ["book/p1/t/r001/v", "book/p1/t/r002/v"]}
    i1 = el.issue("r001", "v", "a digit under a blot", "unit", why=["smudge"], evidence=["column-sum"])
    el.decide(i1["id"], "the block's sum", "unit", use="12", settles=[block])
    i3 = el.issue("r003", "v", "states 42, the sum of r001..r002 cannot be told", "dig-a check", found_by="check:sum",
                  detail={"members": ["r001", "r002"], "axis": "rows"})
    el.decide(i3["id"], "the block closes with r001 restored", "unit", use="42", settles=[block])
    st = el.state()
    assert settles.restored(el, st, "r001", "v") == "12" and settles.restored(el, st, "r003", "v") == "42"
    got = settles.check(el, st, "r004", "v", "54", "sum:r004/v=r001/v+r003/v")
    assert got["restored"] == {"book/p1/t/r001/v": "12", "book/p1/t/r003/v": "42"}


# ---- _near: a computed cell read from the product, written to the cell's length -----------------------------------------------------

def test_a_wholly_unread_duty_shorter_than_its_cell_is_read_with_leading_noughts(library, tmp_path):
    """'??$???': five digits unread, too many to try each, read from the product instead. 20% of 9$880 is 1$976, four digits: the
    cell shows five places, so the reading is '01$976', the same figure written to the cell's length."""
    el = _table(tmp_path, [("Fitas", "9$880", "20 por %", "??$???")], cols=("label", "valor", "taxa", "importancia"), numbers=REIS)
    claim = "rate:r001/importancia=r001/valor*20%@r001/taxa"
    got = settles.check(el, el.state(), "r001", "importancia", "01$976", claim)
    assert got["kind"] == "rate" and got["is"] == "1$976"
    with pytest.raises(lib.DigaError, match="the reading that fits is 01\\$976"):
        settles.check(el, el.state(), "r001", "importancia", "01$977", claim)


# ---- print_says: what the readers say, where nothing can be asked of them ------------------------------------------------------------

def _boom(*a, **k):
    raise RuntimeError("cannot be asked")


def _held_cell(tmp_path):
    el = _table(tmp_path, [("a", "1?0"), ("b", "200"), ("Total", "320")])
    return el, el.state()


def test_where_no_reading_can_be_lined_up_nothing_reads_another_digit(library, tmp_path, monkeypatch):
    from diga import aligned
    el, st = _held_cell(tmp_path)
    monkeypatch.setattr(aligned, "evidence", _boom)
    ps = settles.print_says(el, st, "r001", "v", "120")
    assert ps["verdict"] == "free" and not ps["other"]


def test_where_the_books_own_digits_cannot_be_asked_they_say_nothing(library, tmp_path, monkeypatch):
    from diga import glyphs
    el, st = _held_cell(tmp_path)
    monkeypatch.setattr(glyphs, "usable", _boom)
    assert settles.print_says(el, st, "r001", "v", "120")["own"] == {"state": "none"}


# ---- print_items: the restorations recorded against the readings ---------------------------------------------------------------------

COLS = [{"id": "label", "name": "label"}, {"id": "v", "name": "v"}]


def _restored_against(tmp_path, claim, where="book/p1/t"):
    """'9?1' held where the import and the vision model read 931 (the 3 on record), restored 971 on `claim`."""
    rows = [("a", "931"), ("b", "29"), ("Total", "1000"), ("again", "971")]
    el = _table(tmp_path, rows, where=where)
    el.add_reading("table", COLS, [{"id": f"r{k + 1:03d}", "cells": {"label": l, "v": v}} for k, (l, v) in enumerate(rows)],
                   {"reader": "vlm", "model": "test"}, "reader")
    el.correct("r001", "v", "9?1", "unit", "held", "9?1: the middle digit is faint")
    iid = el.issue("r001", "v", "the middle digit is faint", "unit", why=["smudge"], evidence=["column-sum"])["id"]
    el.decide(iid, "settled 971", "unit", use="971", settles=[claim])
    return el


def test_a_restoration_on_a_plain_same_is_no_arithmetic_and_is_not_listed_against_the_readings(library, tmp_path):
    el = _restored_against(tmp_path, {"kind": "same", "cell": "book/p1/t/r004/v", "text": "971"})
    assert settles.print_says(el, el.state(), "r001", "v", "971")["verdict"] in settles.AGAINST
    assert settles.print_items("book", [1]) == []
    _restored_against(tmp_path, {"kind": "sum", "total": "book/p2/t/r003/v", "parts": ["book/p2/t/r001/v", "book/p2/t/r002/v"]},
                      where="book/p2/t")
    assert [x["where"] for x in settles.print_items("book", [1, 2])] == ["book/p2/t"]       # on a sum it is listed


def test_a_cell_the_print_rule_cannot_read_is_left_out_of_the_list(library, tmp_path, monkeypatch):
    _restored_against(tmp_path, {"kind": "sum", "total": "book/p1/t/r003/v", "parts": ["book/p1/t/r001/v", "book/p1/t/r002/v"]})
    assert settles.print_items("book", [1])
    monkeypatch.setattr(settles, "print_says", _boom)
    assert settles.print_items("book", [1]) == []


# ---- line_sum, _instead, twin_columns: where nothing can be looked for, nothing is found ----------------------------------------------

def _two_columns(tmp_path):
    el = _table(tmp_path, [("x", "10", "10"), ("y", "2?", "25"), ("z", "7", "8")], cols=("label", "a", "b"))
    iid = el.issue("r002", "a", "a blot", "unit", why=["smudge"], evidence=["elsewhere"])["id"]
    el.decide(iid, "the other column", "unit", use="25", settles=[{"kind": "same", "cell": "book/p1/t/r002/b", "text": "25"}])
    return el, el.state()


def test_where_no_sum_of_the_table_can_be_looked_for_none_backs_a_same_on_the_line(library, tmp_path, monkeypatch):
    from diga import checks, numfmt
    el, st = _two_columns(tmp_path)
    monkeypatch.setattr(checks, "table_sums", _boom)
    assert settles.line_sum(el, st, "r002", "a", "b", "25", numfmt.of("book"), (str(el.ref), "r002", "a")) is None


def test_where_no_rate_can_be_looked_for_the_catch_up_names_no_claim(library, tmp_path, monkeypatch):
    el, st = _two_columns(tmp_path)
    monkeypatch.setattr(settles, "rate_claim", _boom)
    assert settles._instead(el, st, "r002", "a", "25") is None
    item, = settles.same_items("book", pages=[1])
    assert "dig-a's check takes" not in item["every"][0]


def test_where_no_part_before_or_after_can_be_read_the_tables_own_lines_are_counted(library, tmp_path, monkeypatch):
    from diga import across
    el = _table(tmp_path, [("x", "10", "10"), ("y", "20", "20")], cols=("label", "a", "b"))
    monkeypatch.setattr(across, "before", _boom)
    tw = settles.twin_columns(el, el.state(), "a", "b")
    assert tw["lines"] == 2 and tw["equal"] == 2 and tw["parts"] == ["p1/t"]


def test_a_same_on_the_line_is_not_backed_by_a_sum_believed_on_other_such_restorations(library, tmp_path):
    """t = a + b holds on four clean lines: too few to believe from the figures (aligned.MIN_HOLDS 5). r006 a '1?' was restored on
    `same:r006/t` (b prints 0): counted by that restoration its line would be a fifth. A restoration on another column of its own
    line is what is in question, never evidence for the line's sum: it is not counted, no sum is believed, and r005's `same:r005/t`
    (b printing nothing there) is refused."""
    el = _table(tmp_path, [("w", "1", "2", "3"), ("x", "4", "5", "9"), ("y", "10", "20", "30"), ("z", "7", "8", "15"),
                           ("v", "1?", "", "12"), ("u", "1?", "0", "18")], cols=("label", "a", "b", "t"))
    for row, use in (("r005", "12"), ("r006", "18")):
        iid = el.issue(row, "a", "a blot", "unit", why=["smudge"], evidence=["elsewhere"])["id"]
        el.decide(iid, "the line's t", "unit", use=use, settles=[{"kind": "same", "cell": f"book/p1/t/{row}/t", "text": use}])
    st = el.state()
    with pytest.raises(lib.DigaError, match="dig-a believes no sum of this table.s columns"):
        settles.check(el, st, "r005", "a", "12", "same:r005/t")


# ---- sum_claims and _claims_of -----------------------------------------------------------------------------------------------------

def _block(tmp_path):
    el = _table(tmp_path, [("a", "10"), ("b", "2?"), ("Total", "35")])
    assert cli.main(["role", "book/p1/t/r003", "--as", "total"]) == 0
    return el, el.state()


BLOCK = {"axis": "rows", "total": "r003", "members": ["r001", "r002"], "at": "v", "of": "lines"}


def test_a_relation_the_check_cannot_take_is_passed_over(library, tmp_path, monkeypatch):
    el, st = _block(tmp_path)
    assert settles.sum_claims(el, st, "r002", "v", "25", [BLOCK]) == ["sum:r003/v=r001/v+r002/v"]
    real = settles.check

    def check(el_, st_, row, col, use, claim, *a, **k):
        if claim == "sum:r003/v=r001/v+r002/v":
            raise KeyError("r009")
        return real(el_, st_, row, col, use, claim, *a, **k)
    monkeypatch.setattr(settles, "check", check)
    assert settles.sum_claims(el, st, "r002", "v", "25", [BLOCK]) == []


# ---- sum ±N, rounded figures (the column taken as rounded here: across.rounding decides that, and is tested apart) -----------------

def _rounded(library, tmp_path, monkeypatch, first):
    from diga import across
    monkeypatch.setattr(across, "rounding", lambda el, st, col, fmt=None: (True, ""))
    el = _table(tmp_path, [("a", first), ("b", "200"), ("c", "178"), ("Total", "500")])
    return el, el.state()


def test_a_held_digit_rounded_figures_leave_several_readings_for_is_refused(library, tmp_path, monkeypatch):
    el, st = _rounded(library, tmp_path, monkeypatch, "12?")
    with pytest.raises(lib.DigaError, match=r"within ±2 5 readings of '12\?' close the sum \(120, 121, 122, 123, 124\)"):
        settles.check(el, st, "r001", "v", "122", "sum:r004/v=r001/v+r002/v+r003/v±2")


def test_a_whole_figure_with_no_reading_that_can_be_lined_up_is_settled_by_nothing_within_n(library, tmp_path, monkeypatch):
    from diga import aligned
    el, st = _rounded(library, tmp_path, monkeypatch, "122")
    monkeypatch.setattr(aligned, "evidence", _boom)
    with pytest.raises(lib.DigaError, match="settles nothing by itself"):
        settles.check(el, st, "r001", "v", "122", "sum:r004/v=r001/v+r002/v+r003/v±2")


# ---- a quantity over two columns (arrobas | lb.) ------------------------------------------------------------------------------------

def _couros(library, tmp_path, changes, name="q"):
    from tests.test_settles_sub_units import LINES, _book, _set
    lines = LINES
    for row, col, text in changes:
        lines = _set(lines, row, col, text)
    return _book(library, tmp_path, lines, name=name)


def test_a_dash_in_the_lb_column_beside_a_figure_is_no_pounds(library, tmp_path):
    from tests.test_settles_sub_units import SUM
    el = _couros(library, tmp_path, [("r002", "qty", "639"), ("r004", "qty_sub", "16"), ("r003", "qty_sub", "—")])
    assert settles.check(el, el.state(), "r003", "qty", "284", SUM)["kind"] == "sum"


def test_a_blank_quantity_restored_by_its_sum_has_no_pounds_where_its_lb_cell_is_blank_too(library, tmp_path):
    from tests.test_settles_sub_units import SUM
    el = _couros(library, tmp_path, [("r002", "qty", "639"), ("r004", "qty_sub", "16"), ("r005", "qty", "")])
    st = el.state()
    assert st["rows"]["r005"]["qty"] == "" and st["rows"]["r005"]["qty_sub"] == ""
    assert settles.check(el, st, "r005", "qty", "275", SUM)["kind"] == "sum"


def test_a_carried_line_left_out_is_named_by_its_large_unit_column_when_the_claim_names_the_lb_one(library, tmp_path):
    from tests.test_settles_sub_units import _book
    lines = [("", "", "lb."), ("Transporte", "1", "1"), ("Gram-Bretanha", "5", "20"), ("França", "3", ""),
             ("", "", ""), ("", "", ""), ("", "", ""), ("", "9", "21")]          # 1/1 + 5/20 + 3 = 9 arrobas 21 lb
    el = _book(library, tmp_path, lines, name="t")
    assert cli.main(["role", "book/p1/t/r002", "--as", "carried"]) == 0
    with pytest.raises(lib.DigaError, match=r"the carried line r002 \('1', role carried\) of column qty is not among the terms.*\(\+r002/qty\)$"):
        settles.check(el, el.state(), "r004", "qty", "3", "sum:r008/qty_sub=r003/qty_sub+r004/qty_sub")


def test_a_held_lb_cell_is_proved_by_its_blocks_sum_named_by_the_large_unit(library, tmp_path):
    el = _couros(library, tmp_path, [("r002", "qty", "639")])
    rel = {"axis": "rows", "total": "r008", "members": [f"r{n:03d}" for n in range(2, 8)], "at": "qty", "of": "lines"}
    from tests.test_settles_sub_units import SUM
    assert settles.sum_claims(el, el.state(), "r004", "qty_sub", "16", [rel]) == [SUM]


def test_an_ocr_word_reads_a_parted_figure_whatever_it_put_at_the_held_digit_and_with_or_without_its_points():
    from diga import numfmt
    reis = numfmt.declared({"numbers": REIS})
    assert numfmt.reads_parts("1.2?4$500", "1.2a48500", reis, held=True)       # the held digit: whatever the OCR read there
    assert numfmt.reads_parts("25.595$771", "25595771", reis)                    # the thousands point dropped
    assert numfmt.reads_parts("25.595$771", "25.5958771", reis)                  # or read


def test_a_letter_for_a_digit_is_said_to_be_a_letter_and_never_dropped_as_a_symbol():
    from diga import numfmt
    es = numfmt.declared({"numbers": {"thousands": ["."], "decimal": ","}})
    for v in ("l23", "I23"):
        x = numfmt.stray_figure(v, es)
        assert x["letters"] and x["edge_letter"] and x["reads"] == ["123"], (v, x)
    x = numfmt.stray_figure("1O5", es)
    assert x["letters"] and not x["edge_letter"]


# ---- rate_tables: a table none of whose lines prints a rate has no rate table ---------------------------------------------------------

def test_marks_whose_rate_an_agent_recorded_make_no_rate_table_where_no_line_prints_a_rate(library, tmp_path):
    """Every rate is a repeat mark an agent said stands for '20 por %'; no cell prints a per cent. rate_tables answers at once that
    there is no rate table, and rate_column takes no rate from a recorded mark (it names no source row to cite) either way."""
    rows = [("A", "»", "100$000", "20$000"), ("B", "»", "200$000", "40$000"), ("C", "»", "300$000", "60$000"),
            ("D", "»", "400$000", "80$000")]
    el = _table(tmp_path, rows, cols=("label", "taxa", "valor", "importancia"), numbers=REIS)
    for r in ("r001", "r002", "r003", "r004"):
        assert cli.main(["repeat", f"book/p1/t/{r}/taxa", "--stands-for", "20 por %", "--seen", "the head prints 20 por %"]) == 0
    st = el.state()
    from diga import repeats
    assert all(x["value"] == "20 por %" and x["said"] for x in repeats.of(el, st).values())
    assert settles.rate_tables(el, st) == [] and settles.rate_column(el, st, "taxa") == {}
