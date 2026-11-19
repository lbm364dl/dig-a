"""A footnote key printed in combined form ('3) *', '6,7)', '12) 13)') is read as all of its marks, by one parser, everywhere a key
is read: footnote_links, a notes element's key cell, mixed marks and the `[key]` of show/import --lines (fao-crops-1952: 161 keys
such as '14) *' gave no mark; '269[4) *]' stayed text in the cell). show --lines gives back every table whole; a cell that holds its
key twice is named at hand-in and in the refresh; printed notes no mark reaches are listed by refs --unexplained."""
import pytest

from diga import cite, lib, marks, printrefs, viewer
from diga.element import Element, from_lines

from test_folio import library, run  # noqa: F401  (the fixture)


@pytest.mark.parametrize("key, want", [
    # simple forms, as before
    ("3)", ["3"]), ("(1)", ["1"]), ("*", ["*"]), ("*)", ["*"]), ("¹", ["1"]), ("7)", ["7"]), ("10,13)", ["10", "13"]), ("a)", ["a"]),
    ("(b)", ["b"]), ("1;2", ["1", "2"]), ("†", ["†"]), ("§)", ["§"]),
    # combined forms: every mark
    ("3) *", ["3", "*"]), ("6,7)", ["6", "7"]), ("12) 13)", ["12", "13"]), ("3,4) *", ["3", "4", "*"]), ("1) 2)", ["1", "2"]),
    ("b *)", ["b", "*"]), ("(7) (1)", ["7", "1"]), ("⁵", ["5"]), ("¹²", ["12"]),
    # a doubled symbol is a mark of its own; the same mark printed twice is given twice, as printed
    ("**", ["**"]), ("**)", ["**"]), ("††", ["††"]), ("† †", ["†", "†"]), ("†† †", ["††", "†"]),
    # no key of marks: a word, three digits, a full stop, a sign of the table's own, nothing
    ("NOTE", []), ("Note 1", []), ("(100)", []), ("1.", []), ("±", []), ("sic", []), ("", []), (None, []), ("France", []),
])
def test_a_key_gives_every_mark_it_prints(key, want):
    assert marks.tokens(key) == want
    assert viewer._mark_tokens(key) == want            # the viewer's name is the same parser
    assert cite.key_marks(key) == (want, None)         # a notes element's key cell too


def test_a_scoped_key_keeps_its_table():
    assert cite.key_marks("12C (1)") == (["1"], "12C")


@pytest.mark.parametrize("cell, key", [
    ("4", "3) *"), ("5", "6,7)"), ("9", "12) 13)"), ("", "4)"), ("269[4) *]", "4) *"), ("95[(39)]", None), ("66[±]", None),
    ("(8.852)[*)]", None), ("_", None), ("x[]", None), ("12[sic]", None), ("20.217", "2)"), ("1 446", None), ("95[(39)]", "3)"),
])
def test_a_cell_written_for_lines_comes_back_whole(cell, key):
    assert marks.from_lines_cell(marks.for_lines(cell, key)) == (cell, key)


def _keyed(tmp_path, text, name="kk", cols="label,maize,rice", extra=()):
    f = tmp_path / f"{name}.txt"
    f.write_text(text, encoding="utf-8")
    assert run("import", f"book/p1/{name}", str(f), "--lines", "--columns", cols, "--method", "typed", *extra) == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def _notes(tmp_path, lines):
    f = tmp_path / "fn.txt"
    f.write_text("text\n" + "\n".join(f'"{x}"' for x in lines) + "\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--method", "typed by hand", "--kind", "text") == 0


def test_show_lines_and_import_lines_round_trip_every_key_and_cell(library, tmp_path, capsys):
    text = ("Bolivia | 4[3) *] | 5[6,7)]\n"
          "Brazil | 6[9,10)] | 7[1)]\n"
          "Chile[2)] | 8[*] | _[4)]\n"
          "Peru | 9[12) 13)] | 10[(7) (1)]\n"
          "Cuba | 11[c] | 12[sic]\n"
          "Java | 95[(39)][] | 269[4) *][4) *]\n"
          "# Asia[1)]\n"
          "Two\\nlines | _[] | 66[±]\n")
    el = _keyed(tmp_path, text)
    st = el.state()
    want = {("r001", "maize"): "3) *", ("r001", "rice"): "6,7)", ("r002", "maize"): "9,10)", ("r002", "rice"): "1)",
            ("r003", "label"): "2)", ("r003", "maize"): "*", ("r003", "rice"): "4)", ("r004", "maize"): "12) 13)",
            ("r004", "rice"): "(7) (1)", ("r005", "maize"): "c", ("r006", "rice"): "4) *", ("r007", "label"): "1)"}
    assert el.keys(st) == want
    rows = st["rows"]
    assert rows["r001"]["maize"] == "4" and rows["r003"]["label"] == "Chile" and rows["r003"]["rice"] == ""
    assert rows["r005"]["rice"] == "12[sic]" and rows["r006"]["maize"] == "95[(39)]" and rows["r006"]["rice"] == "269[4) *]"
    assert rows["r007"]["label"] == "Asia" and rows["r008"]["label"] == "Two\nlines" and rows["r008"]["maize"] == "_"
    capsys.readouterr()
    run("show", "book/p1/kk", "--lines")
    out = capsys.readouterr().out
    assert "Bolivia | 4[3) *] | 5[6,7)]" in out and "Chile[2)] | 8[*] | _[4)]" in out and "Java | 95[(39)][] | 269[4) *][4) *]" in out
    el2 = _keyed(tmp_path, out, name="kk2")
    assert el2.keys() == want and el2.state()["rows"] == rows


def test_one_value_column_keeps_a_bar_in_its_cell():
    _c, rows, _n = from_lines("printed page numbers | 294 | 295 (two-page spread)\n", ["label", "value"], {})
    assert rows[0]["cells"] == {"label": "printed page numbers", "value": "294 | 295 (two-page spread)"}


def test_brackets_value_keeps_a_bracketed_count_in_the_cell(library, tmp_path):
    el = _keyed(tmp_path, "Java | 95[(39)] | 5[3) *]\n", name="bv", extra=("--brackets", "value"))
    st = el.state()
    assert st["rows"]["r001"]["maize"] == "95[(39)]" and el.keys(st) == {("r001", "rice"): "3) *"}


def test_a_combined_key_links_every_mark_once_and_simple_keys_as_before(library, tmp_path):
    _notes(tmp_path, ["(3) Planned area.", "* Unofficial estimate.", "(5) 1935-39.", "† Provisional.", "NOTE: Figures refer to the crop year."])
    el = _keyed(tmp_path, "Bolivia | 4[3) *] | 5[5)]\nBrazil | 6 | 7[† †]\n")
    links = viewer.footnote_links(el, el.state(), el.keys())
    assert [L["mark"] for L in links["r001|maize"]] == ["3", "*"]
    assert [L["row"] for L in links["r001|maize"]] == ["r001", "r002"]
    assert [L["mark"] for L in links["r001|rice"]] == ["5"] and links["r001|rice"][0]["row"] == "r003"     # a simple key, as before
    assert [L["mark"] for L in links["r002|rice"]] == ["†"]            # printed twice, one note: linked once


def test_a_figure_in_brackets_among_figures_is_still_no_mark(library, tmp_path):
    _notes(tmp_path, ["(11) A note."])
    el = _keyed(tmp_path, "Java | 5 | (11)\n", name="br")
    assert viewer.footnote_links(el, el.state(), el.keys()) == {}


def test_mixed_marks_reads_a_combined_key(library, tmp_path):
    el = _keyed(tmp_path, "Bolivia | 4[3) *] | *5\nBrazil | 6[*] | 7\n", name="mx")
    out = printrefs.mixed_marks(el)
    assert len(out) == 1 and "the mark '*' is set aside from the figure in 2 cells and written into the value in 1" in out[0]


def test_a_key_held_twice_is_named_at_hand_in_and_in_the_refresh(library, tmp_path):
    from diga import refresh as R
    el = _keyed(tmp_path, "Bolivia | 269[4) *][4) *] | 5\nBrazil | 24[17,18)][17)] | 66[±]\nChile | 95[(39)][] | 7[2)]\n", name="tw")
    got = printrefs.key_in_text(el)
    assert [(g["row"], g["col"], g["figure"]) for g in got] == [("r001", "maize", "269"), ("r002", "maize", "24")]
    msg = [m for m in printrefs.problems([el]) if "twice" in m]
    assert len(msg) == 1 and "2 cells hold their footnote key twice" in msg[0] and "dig-a fix book/p1/tw/r001/maize --to \"269\"" in msg[0]
    assert not [m for m in printrefs.problems([el], key_text=False) if "twice" in m]
    c = R.checklist("book", {"id": "u1", "pages": [1]})
    it = [i for i in c["items"] if i["kind"] == "refs" and i["where"] == "book/p1/tw" and "twice" in i["what"]]
    assert len(it) == 1 and it[0]["cells"] == ["r001/maize '269[4) *]' key '4) *'", "r002/maize '24[17,18)]' key '17)'"]
    assert R.ITEM_SINCE["refs"] == 16 <= R.CHECKLIST


def test_refs_unexplained_lists_printed_notes_no_mark_reaches(library, tmp_path, capsys):
    _notes(tmp_path, ["(3) Planned area.", "* Unofficial estimate.", "(5) 1935-39.", "NOTE: Figures refer to the crop year."])
    _keyed(tmp_path, "Bolivia | 4[3) *] | 5\n")
    un = cite.unreached_notes("book", pages=[1])
    assert [(n["mark"], n["row"]) for n in un] == [("5", "r003")]       # 3 and * are reached by '3) *'; the NOTE line is general
    assert [(n["mark"], n["row"]) for n in cite.unreached_notes("book")] == [("5", "r003")]
    capsys.readouterr()
    assert run("refs", "book", "--unexplained") == 0
    out = capsys.readouterr().out
    assert "1 printed notes no mark leads to" in out and "p1/footnotes/r003 (5) 1935-39." in out


@pytest.mark.parametrize("label, want", [
    ("AGAVES 5) (concluded)", ["5"]),                                     # a key before a remark in brackets
    ("AUTRICHE 2) *", ["2", "*"]),                                        # followed by a mark: both
    ("Afrique occidentale française 3).", ["3"]), ("Belgique 2) .", ["2"]),  # followed by punctuation
    ("Kenya 6))", ["6"]),                                                 # followed by a closing bracket
    ("Angola 5). . . . a)", ["5", "a"]), ("General totals 5) §):", ["5", "§"]), ("France 3,4) *", ["3", "4", "*"]),
    # not a key: in the middle of running words, no word before it, a figure in a label, a symbol glued to the bracket (as before)
    ("Zone 2) north", []), ("Indochine 2): Annam a)", []), ("(1950 2)", []), ("Zone 2 north", []), ("Hawaii 1)*", []),
])
def test_a_key_after_a_word_in_a_label_is_read_wherever_it_stands(label, want):
    assert viewer.label_key(label) == want


def test_footnote_links_reads_a_key_inside_a_label_and_leaves_the_rest_as_before(library, tmp_path):
    _notes(tmp_path, ["(2) Two.", "(3) Three.", "(5) Five.", "(6) Six.", "(1) One.", "* Star."])
    el = _keyed(tmp_path, "AGAVES 5) (concluded) | 4 | 5\nAUTRICHE 2) * | 6 | 7\nBelgique 3). | 8 | 9\nKenya 6)) | 1 | 2\n"
                          "Zone 2 north | 3 | 4\nHawaii 1)* | 5 | 6\nHawaii 1) | 7 | 8\nZone 2) north | 9 | 10\n", name="lk")
    links = viewer.footnote_links(el, el.state(), el.keys())
    got = {k: [L["mark"] for L in v] for k, v in links.items()}
    assert got == {"r001|label": ["5"], "r002|label": ["2", "*"], "r003|label": ["3"], "r004|label": ["6"],
                   "r006|label": ["*"], "r007|label": ["1"]}            # 'Hawaii 1)*' and 'Hawaii 1)' as before; no figure read
    assert links["r001|label"][0]["row"] == "r003" and links["r002|label"][1]["row"] == "r006"
    # the notes they lead to are reached; the '(1)' note by 'Hawaii 1)'; nothing unreached
    assert cite.unreached_notes("book", pages=[1]) == []


def test_a_key_inside_a_head_held_as_a_table_is_not_read(library, tmp_path):
    _notes(tmp_path, ["(8) Eight."])
    el = _keyed(tmp_path, "x | Spread: no footnote is printed here (not looked for on pdf 88). | \n", name="head")
    assert viewer.footnote_links(el, el.state(), el.keys()) == {}
