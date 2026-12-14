"""A page with nothing printed can pass the hand-in (iia-1938-39 pdf 416, c025/c035/c039/c041; Mulhall pdf 24; fao-crops-1949 c005,
crockett-trig-1896 c003): one recorded statement, `dig-a blank BOOK/pN --seen "…"`, checked against every machine reading of the
page's words (the word boxes on the scan, the PDF's text layer, the local OCR) and the parts on it, or refused. And a placement review
of an element whose every cell is a null box with a reason, on a page with no OCR words, records (it raised a TypeError: char_size
None)."""
import json

import pymupdf
import pytest

from diga import blank, cli, coverage, harness as H, lib, pin, refresh as R, words
from diga.element import Element
from diga.lib import Ref

UNIT = """
[book]
slug = "book"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
placed = true
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "empty"
title = "the leaf after Table 8"
pages = [3]
tables = false
"""


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of a blank page"])


@pytest.fixture
def book(tmp_path, monkeypatch):
    """Four pages: Table 7 and Table 8 printed on pdf 1 and 2, pdf 3 an empty leaf, pdf 4 a drawing with no word in it (a chart, a
    seal). A scan with no text layer, as the books where this was met (the PDF's words are turned off: a test says when they count)."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for n in range(4):
        pg = doc.new_page()
        if n < 2:
            pg.insert_text((72, 100), f"Table {7 + n} page {n + 1}")
        if n == 3:                 # a chart: rules and bars, no word
            for k in range(12):
                pg.draw_rect(pymupdf.Rect(100 + 30 * k, 600 - 25 * k, 120 + 30 * k, 600), color=(0, 0, 0), fill=(0, 0, 0))
                pg.draw_line((90, 200 + 30 * k), (520, 200 + 30 * k), color=(0, 0, 0), width=1)
    f = tmp_path / "book.pdf"
    doc.save(f)
    assert cli.main(["add", str(f), "--slug", "book", "--from", "made for the test"]) == 0
    s = lib.source("book")
    lib.write_json(lib.source_dir("book") / "source.json", {**s, "text_layer": False})
    for p, name in ((1, "t7"), (2, "t8")):
        f = tmp_path / f"{name}.csv"
        f.write_text("region,maize\nBantam,120\nBatavia,200\n", encoding="utf-8")
        assert cli.main(["import", f"book/p{p}/{name}", str(f), "--method", "typed by hand"]) == 0
        assert cli.main(["name", f"book/p{p}/{name}", "--ours", f"table {name}"]) == 0
    return tmp_path


def _words(by_page):
    """words.tokens as the OCR would give it: {page: [tokens]} (a page not named: OCR never run)."""
    real = words.tokens
    return lambda slug, page, engines=None: by_page[page] if (slug == "book" and page in by_page) else real(slug, page, engines)


def tok(text, conf, x=100):
    return {"text": text, "box": [x, 100, x + 60, 115], "conf": conf, "engines": ["paddle"]}


def test_a_review_of_an_element_boxed_nowhere_on_a_page_with_no_ocr_words_records(book, tmp_path, capsys):
    f = tmp_path / "head.csv"
    f.write_text("text\nNOTES\n", encoding="utf-8")
    assert run("import", "book/p3/head", str(f), "--method", "typed by hand") == 0
    el = Element(Ref.parse("book/p3/head"))
    assert pin.char_size("book", 3) is None                          # no OCR words on the page
    r = next(iter(el.state()["rows"]))
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps([{"row": r, "col": "text", "box": None, "why": "too faint on the scan to box"}]), encoding="utf-8")
    assert run("pin", "book/p3/head", "--from-file", str(f)) == 0
    pl = pin.placement(el)
    assert pl["boxed"] == 0 and pl["measured"] and pl["char_size"] is None
    assert run("view", "book/p3/head", "--cells") == 0
    capsys.readouterr()
    assert run("pin", "book/p3/head", "--reviewed", "one line, no box: too faint to box") == 0, capsys.readouterr().err
    rv = [e for e in el.events() if e["event"] == "placement_reviewed"][-1]
    assert rv["char_size"] is None
    assert pin.placement(el)["reviewed"]
    assert H.placement_problems(el) == []


def test_a_blank_statement_is_accepted_on_a_page_with_no_ocr_words(book, monkeypatch):
    monkeypatch.setattr(words, "tokens", _words({3: []}))                   # the OCR ran and found nothing
    assert run("blank", "book/p3", "--seen", "an empty leaf, show-through of the next page") == 0
    assert blank.holds("book", 3)
    st = blank.said("book", 3)
    assert st["seen"].startswith("an empty leaf") and st["ocr_words"] == []


def test_a_page_with_words_on_it_may_not_be_called_blank(book, monkeypatch, capsys):
    # no OCR yet, and no text layer: nothing checks the statement
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 1
    assert "has not been read by an OCR" in capsys.readouterr().err
    # a text layer alone does not either: it is empty on a page printed as a picture (censo-ejidal-mx-1935 pdf 291, Mulhall 1899 pdf 147)
    s = lib.source("book")
    lib.write_json(lib.source_dir("book") / "source.json", {**s, "text_layer": True})
    assert blank.layers("book", 4) == {"text layer": []}
    assert run("blank", "book/p4", "--seen", "an empty leaf") == 1
    assert "has not been read by an OCR" in capsys.readouterr().err
    lib.write_json(lib.source_dir("book") / "source.json", {**s, "text_layer": False})
    # a drawing the OCR reads no word in is print: its ink says so
    monkeypatch.setattr(words, "tokens", _words({4: []}))
    assert run("blank", "book/p4", "--seen", "an empty leaf") == 1
    err = capsys.readouterr().err
    assert "pieces of ink" in err and blank.ink("book", 4)["pieces"] > blank.MAX_INK
    # a divider page: three words read with confidence (fao-crops-1949 pdf 104)
    monkeypatch.setattr(words, "tokens", _words({3: [tok("LIVESTOCK", 1.0), tok("CHEPTEL", 1.0, 200), tok("GANADERIA", 1.0, 300)]}))
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 1
    err = capsys.readouterr().err
    assert "not blank" in err and "LIVESTOCK" in err
    # one word, read with confidence, is print too
    monkeypatch.setattr(words, "tokens", _words({3: [tok("NOTES", 0.9)]}))
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 1
    assert "NOTES" in capsys.readouterr().err
    assert blank.statements("book") == {}
    # an empty leaf with one speck the OCR is unsure of (Mulhall pdf 24: '0' at 0.21) may be
    monkeypatch.setattr(words, "tokens", _words({3: [tok("0", 0.21)]}))
    assert run("blank", "book/p3", "--seen", "x") == 1                    # say what the page shows
    assert run("blank", "book/p3", "--seen", "an empty leaf, a speck in the margin") == 0
    assert blank.holds("book", 3)
    # words found by a later OCR undo it: the statement stands in the record, and no longer holds
    monkeypatch.setattr(words, "tokens", _words({3: [tok("Table", 0.98), tok("9", 0.9, 200)]}))
    assert not blank.holds("book", 3) and blank.said("book", 3)


def test_the_text_layer_is_read_too(book, monkeypatch, capsys):
    """The scan's word boxes empty, the PDF's text layer printing a title: not blank (each layer is judged alone)."""
    monkeypatch.setattr(words, "tokens", _words({1: [], 3: []}))
    s = lib.source("book")
    lib.write_json(lib.source_dir("book") / "source.json", {**s, "text_layer": True})
    assert run("retire", "book/p1/t7", "--reason", "for the test: the page's title is what is looked at") == 0
    assert run("blank", "book/p1", "--seen", "an empty leaf") == 1
    assert "Table" in capsys.readouterr().err
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 0              # its text layer holds nothing


def test_refused_while_a_part_holds_content_and_undone_by_a_later_part(book, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(words, "tokens", _words({1: [], 3: []}))
    # a page with print and a part on it: the print says it first
    assert run("blank", "book/p1", "--seen", "an empty leaf") == 1
    assert "pieces of ink" in capsys.readouterr().err
    # an empty leaf holding a part with content (iia-1938-39 pdf 416): print, or made up and to be retired first
    f = tmp_path / "text.csv"
    f.write_text("text\n[blank page: nothing printed]\n", encoding="utf-8")
    assert run("import", "book/p3/text", str(f), "--method", "typed by hand") == 0
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 1
    assert "retire it first" in capsys.readouterr().err
    assert blank.statements("book") == {}
    assert run("retire", "book/p3/text", "--reason", "made up: the page prints nothing") == 0
    assert run("blank", "book/p3", "--seen", "an empty leaf, no page number") == 0
    assert blank.holds("book", 3)
    # a part made on the page later undoes it: the page is not said to be blank while something is read there
    f = tmp_path / "head.csv"
    f.write_text("text\nTABLE 9\n", encoding="utf-8")
    assert run("import", "book/p3/head", str(f), "--method", "typed by hand") == 0
    assert blank.said("book", 3) and not blank.holds("book", 3)
    assert "retire it first" in blank.why_not("book", 3)
    assert run("blank", "book/p3") == 0
    assert "NO LONGER HOLDS" in capsys.readouterr().out
    # withdrawn: no statement stands
    assert run("blank", "book/p3", "--withdraw", "the page prints a heading after all") == 0
    assert blank.said("book", 3) is None


def test_a_page_said_blank_passes_the_build_placement_and_coverage_checks(book, tmp_path, monkeypatch, capsys):
    H.path("book").write_text(UNIT, encoding="utf-8")
    monkeypatch.setattr(words, "tokens", _words({3: []}))
    seen = []
    real_page = coverage.page
    monkeypatch.setattr(coverage, "page", lambda slug, p, *a, **k: (seen.append(p), real_page(slug, p, *a, **k))[1])
    report = tmp_path / "report.md"
    report.write_text("the leaf prints nothing\nharness: nothing", encoding="utf-8")

    # what agents did before: a line made up to fill the page, which then asks for a build, boxes and a review
    f = tmp_path / "text.csv"
    f.write_text("text\n[blank page: nothing printed]\n", encoding="utf-8")
    assert run("import", "book/p3/text", str(f), "--method", "typed by hand") == 0
    assert run("name", "book/p3/text", "--ours", "the blank page") == 0
    kinds = {it["kind"] for it in R.checklist("book", H.load("book")["unit"][1], times={}, all_lessons=[], steps=[])["items"]}
    assert {"build", "placement"} <= kinds
    assert run("blank", "book/p3", "--seen", "an empty leaf") == 1          # the made-up part is still there
    assert run("retire", "book/p3/text", "--reason", "made up: the page prints nothing") == 0

    # no element and no statement: refused, and told how to say it
    assert run("harness", "done", "book", "empty", "--report", str(report)) == 1
    assert "dig-a blank book/p3" in capsys.readouterr().err

    assert run("blank", "book/p3", "--seen", "an empty leaf: no print, no page number") == 0
    unit = H.load("book")["unit"][1]
    kinds = {it["kind"] for it in R.checklist("book", unit, times={}, all_lessons=[], steps=[])["items"]}
    assert not kinds & {"build", "placement", "held", "coverage"}
    seen.clear()
    capsys.readouterr()
    assert run("harness", "done", "book", "empty", "--report", str(report)) == 0, capsys.readouterr().err
    assert 3 not in seen                                                    # its coverage is not asked: nothing printed to hold
    assert run("blank", "book/p3") == 0
    assert "an empty leaf" in capsys.readouterr().out


TABLE_AND_LEAF = """
[book]
slug = "book"
[plan]
status = "ready"
[method]
summary = "typed"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t8"
pages = [2, 3]
"""


@pytest.mark.structure
def test_a_unit_whose_only_other_page_is_blank_is_handed_in(book, tmp_path, monkeypatch, capsys):
    """Table 8 on pdf 2 and the empty leaf after it, one unit: the table is extracted and in its item; the leaf holds nothing."""
    H.path("book").write_text(TABLE_AND_LEAF, encoding="utf-8")
    monkeypatch.setattr(words, "tokens", _words({3: []}))
    report = tmp_path / "r.md"
    report.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("map-add", "book", "--kind", "table", "--title", "Table 8", "--pdf-pages", "2", "--basis", "seen") == 0
    assert run("part", "book/p2/t8", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t8", "--report", str(report)) == 1
    err = capsys.readouterr().err
    assert "pdf 3 holds no element" in err and "dig-a read book/p3 --as text" in err      # c013: reading what it prints comes first
    assert run("blank", "book/p3", "--seen", "the back of Table 8: an empty leaf") == 0
    assert run("harness", "done", "book", "t8", "--report", str(report)) == 0, capsys.readouterr().err
    h, st, _ = H.state("book")
    assert H.verify("book", st["t8"]["unit"], h) == []                      # its recheck stands
    # words found there later: the recheck fails it, and says why
    monkeypatch.setattr(words, "tokens", _words({3: [tok("Table", 0.98), tok("9", 0.9, 200)]}))
    assert any("no longer holds" in p for p in H.verify("book", st["t8"]["unit"], h))
