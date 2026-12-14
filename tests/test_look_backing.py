"""A look writes a figure where the readers of a cell disagree: each digit no reader reads at its place is evidence only where the
look names it on a crop that can show a digit of the scan (R112: the agent's eyes last, and with what they saw; docs/review.md "only a
digit named counts as seen"); otherwise the cell keeps what the print shows, held, with the readings as candidates.

tdc-fr-1867-1876-p1 pdf 474 r005 moy_1847_1856, agy trial of 2026-12-01 (Gemini 4 Neon, low effort): the readers read 90,340 and
89,349 (the OCR nothing that lines up); the agent wrote `fix --to 89,350 --seen "89,350 printed whole at 300 dpi"`. The accepted
table holds ?9,3??."""
import json

import pymupdf
import pytest

from diga import aligned, cli, lib
from diga.element import Element

COLS = ["pays", "moy_1847_1856"]
ROWS = {"r004": ["Angleterre", "12,500"], "r005": ["Belgique", "90,340"], "r006": ["Suisse", "7,214"]}
CELL = "book/p474/table/r005/moy_1847_1856"


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(480):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    el = Element(lib.Ref.parse("book/p474/table"))
    el.add_reading("table", [{"id": c, "name": c} for c in COLS], _rows(), {"reader": "import"}, "typist")
    return el


def _rows(value=None):
    return [{"id": r, "cells": {c: (value if value and (r, c) == ("r005", "moy_1847_1856") else v) for c, v in zip(COLS, vs)}}
            for r, vs in ROWS.items()]


def _reads(el, reader, value):
    el.add_reading("table", [{"id": c, "name": c} for c in COLS], _rows(value), {"reader": reader, "model": "test"}, "reader")
    aligned._CELLS.clear()


def _fix(*more):
    return cli.main(["fix", CELL, "--to", "89,350", "--seen", "89,350 printed whole at 300 dpi", "--reason", "misread at gutter", *more])


def test_a_look_that_writes_a_digit_no_reader_read_where_readers_disagree_is_refused(book, capsys):
    _reads(book, "vlm", "90,340")
    _reads(book, "vlm", "89,349")
    assert _fix() == 1
    err = capsys.readouterr().err
    assert "'89,350' puts a digit where the readers of this cell disagree that none of them reads there: digit [3] of '89,350' ([3] 4 by" in err
    assert f"dig-a view {CELL} --dpi 600" in err and '--crop "600:[3]=5 what the crop shows"' in err
    assert f'dig-a hold {CELL} --to "89,3?0" --candidates "89,350|90,340|89,349"' in err
    assert Element(lib.Ref.parse("book/p474/table")).state()["rows"]["r005"]["moy_1847_1856"] == "90,340"      # nothing written
    assert _fix("--crop", "300:[3]=5 a plain 5") == 1                     # a crop that cannot show a digit of this scan
    assert _fix("--crop", "600:[0]=8,[1]=9 the 8 and 9 plain") == 1       # the digit no reader reads, not named
    capsys.readouterr()
    assert _fix("--crop", "600:[3]=5 the bowl and flag of a 5") == 0
    el = Element(lib.Ref.parse("book/p474/table"))
    ev = [e for e in el.events() if e["event"] == "correct"][-1]
    assert ev["after"] == "89,350" and [x["dpi"] for x in ev["fact"]["evidence"] if x["kind"] == "crop"] == [600]


def test_a_look_that_picks_among_the_readers_is_taken(book):
    _reads(book, "vlm", "89,349")
    _reads(book, "vlm", "89,350")
    _reads(book, "paddle", "89,350")
    b = aligned.look_backing(book, book.state(), "r005", "moy_1847_1856", "89,350")
    assert b["open"] == [] and sorted(b["at"]) == [3, 4]
    assert aligned.look_backing(book, book.state(), "r005", "moy_1847_1856", "89,370")["open"] == [3]
    assert aligned.look_backing(book, book.state(), "r005", "moy_1847_1856", "90,350")["open"] == [0, 1]     # the import is no reader
    assert _fix() == 0


def test_where_the_readers_agree_the_look_is_r85s(book):
    _reads(book, "vlm", "90,340")
    assert aligned.look_backing(book, book.state(), "r005", "moy_1847_1856", "89,350") is None
    assert _fix() == 0          # changed against readings that agree: R85's doubt for a person, as before


def test_each_cell_of_a_look_with_several_is_held_to_it(book, capsys):
    _reads(book, "vlm", "12,500")
    _reads(book, "vlm", "90,340")
    book.add_reading("table", [{"id": c, "name": c} for c in COLS],
                     [{"id": r, "cells": dict(zip(COLS, vs if r != "r004" else ["Angleterre", "12,800"]))} for r, vs in ROWS.items()],
                     {"reader": "vlm", "model": "test"}, "reader")
    aligned._CELLS.clear()
    assert cli.main(["fix", "book/p474/table/r006/moy_1847_1856", "--to", "7,215", "--seen", "7,215", "--reason", "misread",
                     "--with", "r004/moy_1847_1856=12,900", "--seen-with", "r004/moy_1847_1856=12,900"]) == 1
    assert "book/p474/table/r004/moy_1847_1856: '12,900' puts a digit" in capsys.readouterr().err


def _look(el, value):
    return aligned.look_backing(el, el.state(), "r005", "moy_1847_1856", value)


def test_a_key_split_off_a_figure_every_reader_read_is_taken(book):
    """fao-crops-1953 p6 r019 meadows: a raised note key 16 before 624; the readers read '18 624', '16 624' and '16624', none with
    the look's three digits. The look '624' is a run of each reader's digits: read, not '???' (judge 20261202T122331-judge-d186)."""
    _reads(book, "vlm", "18 624")
    _reads(book, "vlm", "16 624")
    _reads(book, "paddle", "16624")
    assert _look(book, "624")["open"] == []
    assert cli.main(["fix", CELL, "--to", "624", "--seen", "16 624, the 16 small and raised", "--reason", "key split off"]) == 0


def test_a_figure_no_reader_read_beside_the_key_stays_refused_without_an_all_unknown_hold(book, capsys):
    """fao-crops-1953 p145 r035: key 6 before 3, read '6 3', '83', '63'; the agent wrote '1' (a person later set 3). No reader has
    a 1 there, so the look names it on a crop; the refusal suggests no hold of '?' with no candidates."""
    _reads(book, "vlm", "6 3")
    _reads(book, "vlm", "83")
    _reads(book, "paddle", "63")
    b = _look(book, "1")
    assert b["open"] == [0]
    assert _look(book, "3")["open"] == []
    msg = aligned.look_refusal(book, "r005", "moy_1847_1856", b, "90,340")
    assert '--crop "600:[0]=1 what the crop shows"' in msg and "dig-a hold" not in msg and "'6 3' by" in msg


def test_a_reader_that_missed_a_leading_digit_backs_only_the_digits_it_read(book, capsys):
    """tdc-fr-1867-1876-p1 p310 r010 1872: '686,823', the first 6 and 8 faint, read '68,823' and '6,823': the run 6823 is read, the
    first two digits are the look's own and must be named, both of them, in the crop the refusal shows."""
    _reads(book, "vlm", "68,823")
    _reads(book, "paddle", "6,823")
    b = _look(book, "686,823")
    assert b["open"] == [0, 1]
    assert '--crop "600:[0]=6[1]=8 what the crop shows"' in aligned.look_refusal(book, "r005", "moy_1847_1856", b, "90,340")
    assert cli.main(["fix", CELL, "--to", "686,823", "--seen", "686,823", "--reason", "faint", "--crop", "600:[0]=6 a 6"]) == 1
    capsys.readouterr()
    assert cli.main(["fix", CELL, "--to", "686,823", "--seen", "686,823", "--reason", "faint",
                     "--crop", "600:[0]=6[1]=8 a 6 and an 8"]) == 0


def test_a_reading_found_twice_in_the_look_says_nothing_of_where(book):
    """A reader's '20' sits twice in '2020': it does not tell which, so it backs neither."""
    _reads(book, "vlm", "20")
    _reads(book, "paddle", "2")
    assert _look(book, "2020")["open"] == [0, 1, 2, 3]


def test_a_look_naming_every_digit_on_a_crop_shows_every_one(book):
    """mappas-brasil-1841-42 p226 r016: '22$900' read '228$900' and '2289$002': no reader has the look's run; the crop example names
    all five digits, not the first two."""
    _reads(book, "vlm", "228$900")
    _reads(book, "paddle", "2289$002")
    b = _look(book, "22$900")
    assert b["open"] == [0, 1, 2, 3, 4]
    msg = aligned.look_refusal(book, "r005", "moy_1847_1856", b, "90,340")
    assert '"600:[0]=2[1]=2[2]=9[3]=0[4]=0 what the crop shows"' in msg and "dig-a hold" not in msg


def test_a_reader_that_read_the_key_with_the_figure_backs_it_beside_one_with_the_figure_s_count(book):
    """fao-crops-1953 p38 r004 prod_1948_50: key 10 before 4, read '10 4', '1' and '104'; '1' has the look's one digit and reads
    another, '104' holds the look's 4 whole: the look picks what a reader read."""
    _reads(book, "vlm", "10 4")
    _reads(book, "vlm", "1")
    _reads(book, "paddle", "104")
    assert _look(book, "4")["open"] == []
    assert _look(book, "7")["open"] == [0]


def test_a_cut_short_reading_says_nothing_of_where_its_digits_sit_beside_one_with_the_look_s_count(book):
    """tdc-fr-1867-1876-p1 pdf 474 r010, agy trial: read '573,500', '573,58' and '57,350'; the agent wrote '573,580' at 300 dpi and
    the accepted table holds 573,5??. Whether '573,58' lost its last digit or its first is the question itself: it backs no place
    where a reader has the look's count."""
    _reads(book, "vlm", "573,500")
    _reads(book, "vlm", "573,58")
    _reads(book, "paddle", "57,350")
    assert _look(book, "573,580")["open"] == [4]
