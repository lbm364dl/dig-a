"""A repeat mark is recognised however the page prints it (a full stop, leaders, another case, an accent, the mark twice), and a
mark at the top of a table reads through the table it goes on from where that is known. Rows cut from real pages
(tests/data/repeats/idem_rows.json)."""
import csv
import io
import json
from pathlib import Path

import pymupdf

from diga import cli, lib, repeats, viewer
from diga.element import Element

ROWS = json.loads((Path(__file__).parent / "data" / "repeats" / "idem_rows.json").read_text(encoding="utf-8"))
MARKS = tuple(repeats._norm(m) for m in repeats.DEFAULT_MARKS)


def _csv(case):
    f = io.StringIO()
    w = csv.writer(f, lineterminator="\n")
    w.writerow(ROWS[case]["columns"])
    w.writerows(ROWS[case]["rows"])
    return f.getvalue()


def _book(tmp_path, monkeypatch, pages):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in pages:
        doc.new_page()
    doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    for p, text in enumerate(pages, 1):
        f = tmp_path / f"t{p}.csv"
        f.write_text(text, encoding="utf-8")
        assert cli.main(["import", f"book/p{p}/t", str(f), "--method", "typed"]) == 0
    return Element(lib.Ref.parse(f"book/p{len(pages)}/t"))


def _export(tmp_path, ref):
    out = tmp_path / "o.csv"
    assert cli.main(["export", ref, "--out", str(out)]) == 0
    return out.read_text(encoding="utf-8"), (tmp_path / "o.csv.status.csv").read_text(encoding="utf-8")


def test_a_mark_with_a_full_stop_leaders_another_case_or_an_accent_is_the_mark_it_is():
    for printed in ("Idem.", "Idem...", "Idem . . .", "IDEM.", "ídem", "Id.", "dº.", "d°.", "Ditto.", "».", "Idem. Idem.", "do. do."):
        assert repeats.is_mark(printed, MARKS), printed
    for printed in ("I. D.", "idem id.", "...", ".", "le même", "Idem Quantités", "Kilog."):
        assert repeats.is_mark(printed, MARKS) is None, printed
    assert repeats._part("17 ».", MARKS) == ["17", "»."] and repeats._fill(["17", "»."], "7 por %", MARKS) == "17 por %"
    assert repeats.is_mark("Idem.", ("»",)) is None
    assert repeats.is_mark("Idem.", ("idem",)) == "idem."
    assert repeats.is_mark("Ídem", ("idem",)) == "ídem"
    assert repeats.is_mark("D°", ("do.",)) == "d°" and repeats.is_mark("dº", ("do.",)) == "dº"


def test_tdc_p70_idem_in_the_units_column_stands_for_kilog(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("tdc_p70_units")])
    st, r = el.state(), repeats.of(el)
    idem = [k for k, v in st["rows"].items() if v["unites"] == "Idem."]
    assert len(idem) == 7
    assert all(r[(k, "unites")] == {"mark": "idem.", "from": "r001", "value": "Kilog."} for k in idem)
    assert viewer.element_view("book/p1/t")["repeats"][f"{idem[0]}|unites"]["value"] == "Kilog."
    text, status = _export(tmp_path, "book/p1/t")
    assert 'Clous.,Kilog.,Quantités,"151,295"' in text and "MACIS. +,Kilog.," in text
    assert "repeat mark 'idem.' in the print: the value of r001" in status
    assert el.state()["rows"][idem[0]]["unites"] == "Idem."


def test_other_books_print_idem_with_a_stop_or_leaders(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("anuario1908_p2_calificacion")])
    r = repeats.of(el)
    assert (r[("r004", "c09")]["value"], r[("r007", "c09")]["value"], r[("r013", "c09")]["value"]) == ("Buena.", "Regular.", "Buena.")


def test_leaders_and_a_total_label_hold_no_value_of_their_column(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("tabgencom_p87_units") + "Perles fines,............,............\nRiz,Idem...,42.405\n"
                                       "TOTAUX.,TOTAUX.,999\nMiel,Idem.,3\n"])
    r = repeats.of(el)
    assert {x["value"] for x in r.values()} == {"Qˡ mét."} and len(r) == 10


def test_a_spaced_abbreviation_is_not_a_mark(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("indisch_p28_abbr")])
    assert repeats.of(el) == {}


def test_a_word_mark_under_a_figure_is_not_read_as_that_figure(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("tdc_p380_unit_in_figures")])
    r = repeats.of(el)
    assert r[("r005", "1867")] == {"mark": "idem.", "from": None, "value": None, "under": "figure"}
    assert r[("r011", "1867")]["under"] == "figure"
    text, status = _export(tmp_path, "book/p1/t")
    assert "TOURTEAUX *,,de lin et de coton..,Idem." in text and "written as a word under a figure" in status


P1 = 'good,unit,country,y1867\nCAFÉ,Kilog.,Belgique,"1,956,945"\n,,Autres pays,"1,986,948"\nMACIS,Idem.,Quantités,"1,451"\n'


def test_a_mark_at_the_top_of_a_table_reads_through_the_table_the_print_says_it_goes_on_from(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [P1, 'good,unit,country,y1867\nMUSCADES (Suite.),Idem.,Quantités,"17,822"\n,,Valeurs,"44,555"\n'
                                           "VANILLE,Idem.,Quantités,85\n"])
    r = repeats.of(el)
    x = r[("r001", "unit")]
    assert (x["value"], x["far"], x["from"]) == ("Kilog.", "p1/t/r001", None) and "(Suite.)" in x["how"]
    assert r[("r003", "unit")]["value"] == "Kilog." and el.state()["rows"]["r001"]["unit"] == "Idem."
    text, status = _export(tmp_path, "book/p2/t")
    assert "MUSCADES (Suite.),Kilog.," in text and "at the top of the table: the value of p1/t/r001" in status


def test_a_mark_at_the_top_with_no_known_continuation_is_not_guessed_until_it_is_declared(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [P1, 'good,unit,country,y1867\nMUSCADES,Idem.,Quantités,"17,822"\n,,Valeurs,"44,555"\n'
                                           "VANILLE (Suite.),Idem.,Quantités,85\n"])
    x = repeats.of(el)[("r001", "unit")]
    assert x["value"] is None and x["top"] and "far" not in x
    _, status = _export(tmp_path, "book/p2/t")
    assert "nor a table it is known to go on from" in status
    who = ["--as-maintainer", "test"]
    assert cli.main(["map-add", "book", "--kind", "entry", "--title", "muscades", "--pdf-pages", "1", "2", "--basis", "seen", *who]) == 0
    assert cli.main(["part", "book/p2/t", "--of", "m001", "--as", "table", "--continues-from", "1", *who]) == 0
    x = repeats.of(el)[("r001", "unit")]
    assert x["value"] == "Kilog." and x["how"].startswith("declared")


def test_a_word_mark_at_the_top_is_not_read_as_a_figure_of_the_page_before(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, ["a,b\nx,1\ny,2\n", "a,b\nz (Suite),Idem.\n"])
    assert repeats.of(el)[("r001", "b")] == {"mark": "idem.", "from": None, "value": None, "under": "figure"}


def test_only_a_final_stop_and_leaders_are_set_aside_so_letters_with_a_stop_between_stay_a_word():
    for printed in ("I.D.", "I.D", "i.d.", "D.I.", "Id.em"):
        assert repeats.is_mark(printed, MARKS) is None, printed
    for printed in ("d.o", "D.O.", "d.o . . .", "Idem . . .", "Id. . . ."):
        assert repeats.is_mark(printed, MARKS), printed
    assert repeats.is_mark("D.O.", ("do.",)) is None and repeats.is_mark("d.o.", ("d.o",)) == "d.o."


def test_tdc_p160_a_label_that_begins_with_a_total_word_is_no_value_of_the_units_column(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("tdc_p160_total_label")])
    r = repeats.of(el)
    assert {k: (x["value"], x["from"]) for k, x in r.items()} == {
        ("r005", "unit_s"): ("Franc.", "r002"), ("r006", "unit_s"): ("Franc.", "r002"), ("r012", "unit_s"): ("Franc.", "r009")}


def test_a_mark_at_the_top_does_not_read_a_total_label_of_the_table_it_goes_on_from(tmp_path, monkeypatch):
    cols = ",".join(ROWS["tdc_p160_total_label"]["columns"])
    el = _book(tmp_path, monkeypatch, [_csv("tdc_p160_total_label"), f'{cols}\nde soude (Suite.),Idem.,Angleterre,"5,915"\n'])
    x = repeats.of(el)[("r001", "unit_s")]
    assert (x["value"], x["far"]) == ("Franc.", "p1/t/r009")


def test_iia_p358_in_the_label_column_a_mark_under_a_total_label_repeats_it(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("iia_p358_total_labels")])
    r = repeats.of(el)
    assert r[("r007", "label")]["value"] == "Totaux §) b)" and r[("r008", "label")]["value"] == "Totaux §) c)"
    assert r[("r022", "label")]["value"] == "Totaux généraux §). b)"


def test_tdc_p161_a_word_mark_in_a_column_of_figures_has_no_value(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, [_csv("tdc_p161_units_in_figures")])
    r = repeats.of(el)
    idem = [k for k, v in el.state()["rows"].items() if v["1867"] == "Idem."]
    assert len(idem) == 6
    assert all(r[(k, "1867")] == {"mark": "idem.", "from": None, "value": None, "under": "figures"} for k in idem)
    text, status = _export(tmp_path, "book/p1/t")
    assert ",de soude...,Idem." in text and "written as a word in a column of figures: no value read" in status
