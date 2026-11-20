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
    f.write_text(text, encoding="utf-8")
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
    assert "Belgica,Arrobas,103" in out.read_text(encoding="utf-8")
    assert "repeat mark '»' in the print: the value of r001" in (tmp_path / "o.csv.status.csv").read_text(encoding="utf-8")


def test_a_mark_with_nothing_above_is_not_guessed_and_a_book_can_say_its_marks(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, "country,unit\nFrança,»\nBelgica,Kilos\nItalia,\"\"\"\"\n")
    r = repeats.of(el)
    assert r[("r001", "unit")]["from"] is None and r[("r003", "unit")]["value"] == "Kilos"
    assert repeats.resolve(el.state(), ()) == {}                                       # a book whose » means something else: "repeat_marks": []
    assert repeats.is_mark("» 7", repeats.marks_of("book")) is None                   # part of a cell is not a whole repeat mark
    assert repeats._part("dits « road oils » et brais", repeats.marks_of("book")) is None       # a quotation is not a repeat


def test_a_value_with_a_mark_in_it_is_read_against_the_value_above_and_a_mark_under_it_is_not_guessed(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, "good,rate,place\nA,7 por %,Rio Grande do Sul\nB,17 »,Rio Grande do Norte\nC,»,»\nD,20 por %,x\nE,»,x\n")
    r = repeats.of(el)
    assert r[("r002", "rate")] == {"mark": "»", "from": "r001", "value": "17 por %", "part": True}
    assert r[("r003", "rate")]["value"] is None and r[("r003", "rate")]["either"] == ["17 por %", "7 por %"]      # the print uses it both ways
    assert r[("r005", "rate")]["value"] == "20 por %"
    assert ("r001", "place") not in r and ("r002", "place") not in r                  # `do` inside a name is a word, not a mark
    assert r[("r003", "place")]["value"] == "Rio Grande do Norte"
    out = tmp_path / "o.csv"
    assert cli.main(["export", "book/p1/t", "--out", str(out)]) == 0
    text, status = out.read_text(encoding="utf-8"), (tmp_path / "o.csv.status.csv").read_text(encoding="utf-8")
    assert "B,17 por %," in text and "C,»,Rio Grande do Norte" in text and "not settled (it may stand for '17 por %' or '7 por %')" in status


def test_a_part_that_says_the_same_again_leaves_the_mark_under_it_settled(tmp_path, monkeypatch):
    el = _book(tmp_path, monkeypatch, "good,rate\nA,7 por %\nB,7 »\nC,»\n")
    r = repeats.of(el)
    assert r[("r002", "rate")]["value"] == "7 por %" and r[("r003", "rate")] == {"mark": "»", "from": "r001", "value": "7 por %"}


def test_whoever_looks_at_the_print_has_the_last_word(tmp_path, monkeypatch, capsys):
    """dig-a's reading of a mark is a default: a cell, a column or the table can be said not to hold repeat marks, or a mark to
    stand for another value; and it can be taken back."""
    el = _book(tmp_path, monkeypatch, 'board,width,rate\nA,12,7 por %\nB,"""",5 »\nC,"""",»\n')
    ref = "book/p1/t"
    assert repeats.of(el)[("r002", "width")]["value"] == "12"                                   # the default: a repeat of 12
    assert cli.main(["repeat", ref, "--col", "width", "--not"]) == 1                             # not without saying what is printed
    assert cli.main(["repeat", ref, "--col", "width", "--not", "--seen", 'the heading says inches: " is the unit sign']) == 0
    r = repeats.of(el)
    assert ("r002", "width") not in r and ("r003", "width") not in r and ("r002", "rate") in r
    assert r[("r003", "rate")]["value"] is None and r[("r003", "rate")]["either"]               # the both-ways case, not guessed
    assert cli.main(["repeat", f"{ref}/r003/rate", "--stands-for", "20 por %", "--seen", "20% of the value is the duty printed"]) == 0
    r = repeats.of(el)
    assert r[("r003", "rate")]["value"] == "20 por %" and r[("r003", "rate")]["said"] == "test"
    assert repeats.with_values(el.state(), el)["rows"]["r003"]["rate"] == "20 por %" and el.state()["rows"]["r003"]["rate"] == "»"
    capsys.readouterr()
    assert cli.main(["repeat", ref]) == 0
    out = capsys.readouterr().out
    assert "column width: not a repeat mark" in out and "stands for '20 por %'" in out
    assert cli.main(["repeat", ref, "--col", "width", "--reset"]) == 0
    assert repeats.of(el)[("r002", "width")]["value"] == "12"


def _figure_marks_nothing(tmp_path):
    import json
    p = lib.source_dir("book") / "source.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["figure_marks"] = "nothing"
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def test_a_book_can_say_its_mark_means_nothing_in_a_column_of_figures(tmp_path, monkeypatch):
    """1908 Spanish yearbook p2: Salamanca prints `»` for no irrigated area; the Leonesa total is 5.036 + 1.130 + 1.070, not the 1.070 above it twice."""
    text = "prov,unit,area\nLeon,Ha,5036\nPalencia,»,1130\nZamora,»,1070\nSalamanca,»,»\nTotal,,7236\n"
    el = _book(tmp_path, monkeypatch, text)
    assert repeats.of(el)[("r004", "area")]["value"] == "1070"                      # the default stays: the value above
    _figure_marks_nothing(tmp_path)
    r = repeats.of(el)
    assert r[("r004", "area")] == {"mark": "»", "from": None, "value": None, "nothing": True}
    assert r[("r003", "unit")]["value"] == "Ha"                                        # in a text column it is still "the same as above"
    out = tmp_path / "o.csv"
    assert cli.main(["export", "book/p1/t", "--out", str(out)]) == 0
    assert "Salamanca,Ha,»" in out.read_text(encoding="utf-8")                         # as printed, never the 1070 above, never 0
    assert "nothing / not there in this book's figures" in (tmp_path / "o.csv.status.csv").read_text(encoding="utf-8")
    assert cli.main(["repeat", "book/p1/t"]) == 0
