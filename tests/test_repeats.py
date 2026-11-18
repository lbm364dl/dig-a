"""R94: a repeat mark stays as printed; the value it stands for is known beside it."""
from diga import cli, lib, repeats, viewer
from diga.element import Element


def _book(tmp_path, monkeypatch, text):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text(text)
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    return Element(lib.Ref.parse("book/p1/t"))


def test_marks_take_the_value_above_and_blanks_do_not_break_the_run(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, "country,unit,qty,rate\nFrança,Arrobas,51,7 por %\nBelgica,»,103,\nTotal,,154,»\nPortugal,» »,97,\nItalia,Duzias,5,do.\n")
    r = repeats.of(el)
    assert r[("r002", "unit")] == {"mark": "»", "from": "r001", "value": "Arrobas"}
    assert r[("r004", "unit")]["value"] == "Arrobas" and r[("r003", "rate")]["value"] == "7 por %" and r[("r005", "rate")]["value"] == "7 por %"
    st = el.state()
    assert st["rows"]["r002"]["unit"] == "»"                                           # the cell keeps the print
    assert repeats.with_values(st, el)["rows"]["r002"]["unit"] == "Arrobas"
    v = viewer.element_view("book/p1/t")
    assert v["rows"][1]["cells"]["unit"] == "»" and v["repeats"]["r002|unit"]["value"] == "Arrobas"
    out = tmp_path / "o.csv"
    assert cli.main(["export", "book/p1/t", "--out", str(out)]) == 0
    assert "Belgica,Arrobas,103" in out.read_text()
    assert "repeat mark '»' in the print: the value of r001" in (tmp_path / "o.csv.status.csv").read_text()


def test_a_mark_with_nothing_above_is_not_guessed_and_a_book_can_say_its_marks(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, "country,unit\nFrança,»\nBelgica,Kilos\nItalia,\"\"\"\"\n")
    r = repeats.of(el)
    assert r[("r001", "unit")]["from"] is None and r[("r003", "unit")]["value"] == "Kilos"
    assert repeats.resolve(el.state(), ()) == {}                                       # a book whose » means something else: "repeat_marks": []
    assert repeats.is_mark("» 7", repeats.marks_of("book")) is None                   # part of a cell is not a repeat mark
