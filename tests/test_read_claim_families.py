"""A `read:` claim gives a value to use for a digit the print does not show only on two families of readers, and never under a
stated limit of the source (the maintainer on tdc-fr-1867-1876-p1 pdf 79, 2026-12-01: "why it was settled that the last digit is
a 7").

Real cells of tdc-fr-1867-1876-p1, cut from the library on 2026-12-01:
- pdf 79 r055 moy_1847_1856 (Droits perçus) '20,69?': the import took its figures verbatim from the vision model's first reading
  (20,697); the model's other two runs read 20,607 and 20,097; the OCR engines read '206' (cut), which lines up with nothing. A
  look at 1000 dpi could not tell the last digit. Settled 20,697 "read:", on the table's own figure and the vision model: one
  family twice.
- pdf 512 r030 moy_1857_1866 (Quantités) '13,69?': imported 13,636; the vision model and paddle on a crop 13,690. Two families,
  but the column is under the book's limit L446 (edge-cut: the gutter takes the ends of the widest means)."""
import json

import pymupdf
import pytest

from diga import aligned, cli, facts, lib, settles
from diga.element import Element, with_restored

COLS = ["designation", "unites", "pays", "1867", "1868", "1869", "1870", "1871", "1872", "1873", "1874", "1875", "1876",
        "moy_1867_1876", "moy_1857_1866", "moy_1847_1856"]
P79 = {
    "r053": ["de girofle, muscade, macis, cannelle", "Idem.", "Quantités", "12,224", "14,534", "16,065", "7,270", "16,443", "15,136",
             "10,811", "15,201", "21,713", "14,459", "14,386", "7,165", "3,640"],
    "r054": ["", "", "Valeurs", "244,480", "363,350", "401,625", "181,750", "411,075", "378,400", "270,275", "380,025", "542,825",
             "361,475", "353,528", "156,532", "78,06?"],
    "r055": ["", "", "Droits perçus", "14,307", "18,577", "16,867", "10,477", "25,024", "23,006", "18,491", "31,827", "33,350",
             "34,126", "22,606", "31,503", "20,697"],
}
P512 = {
    "r029": ["", "", "Valeurs", "52,109,524", "50,278,564", "62,302,225", "55,448,285", "54,093,865", "68,025,796", "69,425,081",
             "69,896,703", "61,180,851", "55,361,750", "59,812,264", "33,073,115", ""],
    "r030": ["hongroyées.", "Idem.", "Quantités", "918", "1,106", "2,032", "1,146", "387", "13,195", "3,234", "2,445", "4,060", "290",
             "2,887", "13,636", ""],
}
LOOK = "1000:[4]=? a mark where the last digit would stand"


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(520):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")

    def table(page, rows):
        el = Element(lib.Ref.parse(f"book/p{page}/table"))
        el.add_reading("table", [{"id": c, "name": c} for c in COLS], _rows(rows), {"reader": "import"}, "typist")
        return el
    return table


def _rows(rows, at=None, value=None):
    return [{"id": r, "cells": {c: (value if (r, c) == at else v) for c, v in zip(COLS, vs)}} for r, vs in rows.items()]


def _reads(el, rows, reader, at, value):
    el.add_reading("table", [{"id": c, "name": c} for c in COLS], _rows(rows, at, value), {"reader": reader, "model": "test"}, "reader")
    aligned._CELLS.clear()


def _p79(book, runs=("20,697", "20,607", "20,097")):
    el = book(79, P79)
    for v in runs:
        _reads(el, P79, "vlm", ("r055", "moy_1847_1856"), v)
    el.correct("r055", "moy_1847_1856", "20,69?", "unit", "held: the print does not show every digit", "20,69?: the scan cuts the last digit")
    iid = el.issue("r055", "moy_1847_1856", "held: the print does not show every digit", "unit", why=["not-printed"])["id"]
    aligned._CELLS.clear()
    return el, iid


def test_the_tables_figure_copied_from_one_model_is_that_model_not_a_second_witness(book):
    """pdf 79 r055: the table's 20,697 and the model's first run are one reading; nothing else reads a 7 there."""
    el, iid = _p79(book)
    st = el.state()
    ps = settles.print_says(el, st, "r055", "moy_1847_1856", None)
    assert {d: sorted(w) for d, w in ps["other"].items()} == {"7": ["the table as it was imported", "the vision model on the table"]}
    assert ps["on_record"] is None and ps["families"] == {"7": "the vision model"}
    with pytest.raises(lib.DigaError, match=r"read: no one digit is on record at \[4\] of '20,69\?'.*one model's readings are one family"):
        settles.check(el, st, "r055", "moy_1847_1856", "20,697", "read:", seen=[facts._crop(LOOK, 1)])
    assert cli.main(["decide", "book/p79/table/r055/moy_1847_1856", "--issue", iid, "--use", "20,697", "--settled-by", "read:",
                     "--evidence", "readings", "--crop", LOOK]) != 0
    assert settles.restored(el, el.state(), "r055", "moy_1847_1856") is None
    # the decision the library holds (made under the old rule) no longer holds: the cell shows its ? again everywhere
    stored = {"kind": "read", "cell": "book/p79/table/r055/moy_1847_1856", "use": "20,697", "at": [4], "digit": "7",
              "families": "the table's own figure and the vision model",
              "readers": {"7": ["the vision model on the table", "the table as it was imported"]},
              "untold": {"at": [4], "dpi": 1000, "by": ["a decision, on a crop at 1000 dpi"]}}
    el.decide(iid, "settled 20,697 (1 digit settled): read claim checked", "unit", use="20,697", settles=[stored],
              fact=facts.build(el, st, "r055", "moy_1847_1856", "settled", "20,697", {"crop": [LOOK]}, claims=[stored], uses=True))
    st = el.state()
    assert not settles.holds(el, st, "r055", "moy_1847_1856", "20,697", stored)
    assert with_restored(st, el)["rows"]["r055"]["moy_1847_1856"] == "20,69?"


def test_three_runs_of_one_model_agreeing_are_still_one_family(book):
    el, _ = _p79(book, runs=("20,697", "20,697", "20,697"))
    with pytest.raises(lib.DigaError, match="read: no one digit is on record"):
        settles.check(el, el.state(), "r055", "moy_1847_1856", "20,697", "read:", seen=[facts._crop(LOOK, 1)])


def test_a_second_family_reading_the_digit_still_settles_it_and_the_words_name_the_families(book):
    el, iid = _p79(book)
    _reads(el, P79, "paddle", ("r055", "moy_1847_1856"), "20,697")
    got = settles.check(el, el.state(), "r055", "moy_1847_1856", "20,697", "read:", seen=[facts._crop(LOOK, 1)])
    assert got["digit"] == "7" and got["families"] == "the OCR engines and the vision model"
    said = settles.say(got)
    assert "the OCR engines and the vision model read 7 at the place" in said and "the readings of the place" not in said


def _p512(book):
    el = book(512, P512)
    _reads(el, P512, "vlm", ("r030", "moy_1857_1866"), "13,690")
    _reads(el, P512, "paddle", ("r030", "moy_1857_1866"), "13,690")
    el.correct("r030", "moy_1857_1866", "13,69?", "unit", "held: the gutter takes the last digit", "13,69?: cut by the gutter rule")
    iid = el.issue("r030", "moy_1857_1866", "held: the print does not show every digit", "unit", why=["edge-cut"])["id"]
    aligned._CELLS.clear()
    return el, iid


def test_no_reading_supplies_a_digit_under_a_stated_limit_of_the_source(book):
    """pdf 512 r030: two families read 0, which settles it elsewhere; under the book's limit L446 the cell keeps '13,69?' with no
    value to use, and a decision made before the limit was stated stops holding once it is."""
    el, iid = _p512(book)
    crop = "900:[4]=? cut by the gutter rule, a sliver of a round left side"
    look = facts._crop(crop, 1)
    got = settles.check(el, el.state(), "r030", "moy_1857_1866", "13,690", "read:", seen=[look])
    assert got["families"] == "the OCR engines and the vision model"
    el.decide(iid, "settled 13,690: read claim checked", "unit", use="13,690", settles=[got],
              fact=facts.build(el, el.state(), "r030", "moy_1857_1866", "settled", "13,690", {"crop": [crop]}, claims=[got], uses=True))
    assert settles.restored(el, el.state(), "r030", "moy_1857_1866") == "13,690"
    assert cli.main(["limit", "book", "--pages", "512", "--column", "moy_1857_1866", "--why", "edge-cut", "--what",
                     "the gutter takes the ends of the widest 1857-1866 means", "--seen", "the last digits run into the black gutter band"]) == 0
    aligned._CELLS.clear()
    st = el.state()
    with pytest.raises(lib.DigaError, match=r"read: book/p512/table/r030/moy_1857_1866 is under a stated limit of the source \(L001 .*"
                                             r"no reading supplies a digit the scan lost.*keeps what is printed \('13,69\?'\) and has no value to use"):
        settles.check(el, st, "r030", "moy_1857_1866", "13,690", "read:", seen=[look])
    assert settles.restored(el, st, "r030", "moy_1857_1866") is None
    assert with_restored(st, el)["rows"]["r030"]["moy_1857_1866"] == "13,69?"
