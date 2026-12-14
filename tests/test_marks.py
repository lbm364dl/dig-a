"""A footnote key printed in combined form ('3) *', '6,7)', '12) 13)') is read as all of its marks, by one parser, everywhere a key
is read: footnote_links, a notes element's key cell, mixed marks and the `[key]` of show/import --lines (fao-crops-1952: 161 keys
such as '14) *' gave no mark; '269[4) *]' stayed text in the cell). show --lines gives back every table whole; a cell that holds its
key twice is named at hand-in and in the refresh; printed notes no mark reaches are listed by refs --unexplained."""
import pytest

from diga import cite, lib, marks, printrefs, viewer
from diga.element import Element, from_lines

from test_diga import library, run  # noqa: F401  (the fixture)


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
                   "r006|label": ["*", "1"], "r007|label": ["1"]}       # no figure read; R103: 'Hawaii 1)*' prints two marks, both read
    assert links["r001|label"][0]["row"] == "r003" and links["r002|label"][1]["row"] == "r006"
    # the notes they lead to are reached; the '(1)' note by 'Hawaii 1)'; nothing unreached
    assert cite.unreached_notes("book", pages=[1]) == []


def test_a_key_inside_a_head_held_as_a_table_is_not_read(library, tmp_path):
    _notes(tmp_path, ["(8) Eight."])
    el = _keyed(tmp_path, "x | Spread: no footnote is printed here (not looked for on pdf 88). | \n", name="head")
    assert viewer.footnote_links(el, el.state(), el.keys()) == {}


# ---- the notes no mark reaches: recorded links, a '1)' key in running text, lines of a notes element that are no notes ---------------

def _title(tmp_path, lines, name="head"):
    f = tmp_path / f"{name}.txt"
    f.write_text("text\n" + "\n".join(f'"{x}"' for x in lines) + "\n")
    assert run("import", f"book/p1/{name}", str(f), "--method", "typed by hand", "--kind", "text") == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def test_a_key_closed_by_a_bracket_after_a_word_in_a_title_reaches_its_note(library, tmp_path):
    # FAO 1952 pdf 69: 'TABLE 30. - DATES AND FIGS 1)' and its note 1 of the page
    _notes(tmp_path, ["1. Total production, dried basis.", "2. 1936-39."])
    el = _title(tmp_path, ["TABLE 30. - DATES AND FIGS 1)", "TABLEAU 26. - VIGNE (ENSEMBLE DU VIGNOBLE) 2)."])
    got = {k: [L["mark"] for L in v] for k, v in cite.marks_in_text(el, el.state()).items()}
    assert got == {"r001|text": ["1"], "r002|text": ["2"]}
    assert cite.unreached_notes("book", pages=[1]) == []


@pytest.mark.parametrize("line, want", [
    ("TABLE 30. - DATES AND FIGS 1)", ["1"]), ("VIGNE (ENSEMBLE DU VIGNOBLE) 1).", ["1"]), ("JUTE 1) — fibres", ["1"]),
    ("ARABIE (ETATS AUTONOMES) 2)", ["2"]), ("FIGS 1)\nFIGUES", ["1"]),
    # not a key: a list item, a figure in brackets, a bracket that closes one opened before, running words after it
    ("(a) an item", []), ("a) an item", []), ("(1950 2)", []), ("see (Table 2).", []), ("Zone 2) north", []), ("1950 2)", []),
])
def test_a_key_in_running_text_is_read_after_a_word_only(line, want):
    assert cite._keys_in_text(line) == want


def test_a_key_in_a_title_is_read_only_where_the_page_prints_its_note(library, tmp_path):
    _notes(tmp_path, ["1. Total production, dried basis."])
    el = _title(tmp_path, ["TABLE 30. - DATES AND FIGS 3)"])
    assert cite.marks_in_text(el, el.state()) == {}


def test_a_recorded_note_link_reaches_its_note_with_or_without_a_line(library, tmp_path):
    _notes(tmp_path, ["(1) One.", "(2) Two.", "(3) Three."])
    el = _keyed(tmp_path, "Bolivia | 4 | 5\n")                    # no mark read in the table: nothing reaches the notes
    assert [n["mark"] for n in cite.unreached_notes("book", pages=[1])] == ["1", "2", "3"]
    # a link to a line: that line, whatever mark was typed
    assert run("refs", "book/p1/kk/r001/label", "--add", "--kind", "note", "--mark", "1", "--to", "p1/footnotes/r001") == 0
    # a link to the notes with a mark: the note with that mark there
    assert run("refs", "book/p1/kk", "--add", "--kind", "note", "--mark", "2", "--to", "p1/footnotes") == 0
    assert cite._recorded_reach(el) == {("book/p1/footnotes", "r001", "1"), ("book/p1/footnotes", "r002", "2")}
    assert [n["mark"] for n in cite.unreached_notes("book", pages=[1])] == ["3"]
    # a link with neither a line nor a mark says where the marks are, not which note they reach
    assert run("refs", "book/p1/kk/r001/maize", "--add", "--kind", "note", "--to", "p1/footnotes") == 0
    assert [n["mark"] for n in cite.unreached_notes("book", pages=[1])] == ["3"]


def test_a_decimal_figure_leading_a_line_of_notes_is_no_note(library, tmp_path):
    # FAO 1952 pdf 187: the factors 'Kg. per bunch' listed among the notes on the tables
    _notes(tmp_path, ["1. Area planted.", "Kg. per bunch", "15.9 Jamaica", "20.0 Nicaragua", "2 Second note."])
    got = [(n["mark"], n["row"]) for n in cite.page_footnotes("book", 1)]
    assert got == [("1", "r001"), ("2", "r005")]
    assert viewer._FN_LEAD.match("1.—No se incluye") and viewer._FN_LEAD.match("(1) Incl. x") and not viewer._FN_LEAD.match("15.9 Jamaica")


def test_a_table_printed_among_the_notes_gives_no_notes(library, tmp_path):
    # FAO 1952 pdf 186: 'Pulses by country' typed whole in a block of the notes; its '(1) Vetch' lines are rows, not notes
    nt = Element(lib.Ref.parse("book/p1/notes"))
    rows = [{"id": "b001", "cells": {"text": "(1) A real note."}, "role": "footnote"},
            {"id": "b002", "cells": {"text": "Pulses | 1950 | 1951\n(1) Vetch | |\nIndia | 2 533 | 2 143\n(2) Pigeon peas | |\nIndia | 1 000 | 959"},
             "role": "table"},
            {"id": "b003", "cells": {"text": "(3) | Incl. Madura."}, "role": "footnote"}]     # a key in a cell of its own: a note
    nt.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "prompt_version": "2026-11-14a"}, "test")
    got = [(n["mark"], n["row"]) for n in cite.page_footnotes("book", 1)]
    assert got == [("1", "b001"), ("3", "b003")]


# ---- R103: every footnote mark is linked, whatever its form: the notes' own keys decide ----------------------------------------

IIA = {"a", "b", "§", "*", "**", "1", "2", "3", "4", "5", "6"}       # the keys of the notes of IIA 1938-39 pdf 302


@pytest.mark.parametrize("label, want", [
    ("Canada a)", ["a"]), ("États-Unis ** a)", ["**", "a"]), ("b)", ["b"]), ("Totaux §)", ["§"]), ("Totaux§)", ["§"]),
    ("Belgique 2)", ["2"]), ("Belgique 2) . . . .", ["2"]), ("Canada (a)", ["a"]), ("Canada a) . . . .", ["a"]),
    ("États-Unis * )", ["*"]), ("Totaux *", ["*"]), ("Hawaii*", ["*"]), ("AGAVES b) (concluded)", ["b"]),
    ("a) 1.234", ["a"]), ("§) ...", ["§"]), ("1.234 a)", ["a"]),
    # before the words, as a stub printed on the right sets them (IIA English pages): with a symbol among them only
    ("**a) United States", ["**", "a"]), ("**) Chine", ["**"]), ("** ) Bolivia", ["**"]), ("a) Canada", []), ("* Wheat", []),
    # not a mark: a key the notes do not print, glued to a word or a figure, an item of a list, a bracket opened before,
    # a mark in the middle of the words, an ornament
    ("Canada c)", []), ("person(s)", []), ("Canada(a)", []), ("12a)", []), ("a) Wheat", []), ("(Annam a)", []),
    ("Zone a) north", []), ("* * *", []), ("*", []), ("Vitamin A)", []), ("Allemagne", []), ("(1950 2)", []),
])
def test_a_mark_in_a_label_is_any_key_the_notes_print(label, want):
    assert marks.printed(label, IIA, "label") == want


@pytest.mark.parametrize("line, want", [
    ("Froment. — SUPERFICIE *), PRODUCTION ET RENDEMENT PAR HA.", ["*"]), ("SUPERFICIE *) PRODUCTION", ["*"]),
    ("Area a), production", ["a"]), ("Area sown a)", ["a"]), ("TOTAL §).", ["§"]), ("Superficie ** a)", ["**", "a"]),
    # an item of a list ('a) le blé'), a symbol set apart before a word, a key that closes a bracket
    ("Superficie: a) ensemencée; b) récoltée.", []), ("Area * production", []), ("(see note a)", []), ("Area c)", []),
])
def test_a_mark_in_a_heading_line_is_any_key_the_notes_print(line, want):
    assert marks.printed(line, IIA, "text") == want


def test_a_doubled_symbol_opens_a_note_of_its_own():
    assert viewer._FN_LEAD.match("**) Données dont il n'est pas tenu compte").group(1) == "**"
    assert viewer._FN_LEAD.match("* ) Les chiffres").group(1) == "*"
    assert viewer._FN_LEAD.match("†† Second dagger").group(2) == "††"


def test_marks_of_every_form_lead_to_the_notes_with_those_keys(library, tmp_path):
    # IIA 1938-39 pdf 302: only the numbered marks were linked; 'Canada a)', 'États-Unis ** a)', a row labelled 'b)', 'Totaux §)'
    # and 'SUPERFICIE *)' in the page's head led nowhere
    _keyed(tmp_path, "a) | Superficie ensemencée.\nb) | Superficie récoltée.\n§) | Voir page 263.\n* ) | Superficies moissonnées.\n"
                     "**) | Non compris dans les totaux.\n1) | Y compris la Sarre.\n2) | Méthode modifiée.\n",
           name="footnotes", cols="key,text")
    el = _keyed(tmp_path, "Allemagne | 1920 | 2326\nBelgique 2) | 157 | 151\nCanada a) | 10344 | 10518\n"
                          "États-Unis ** a) | 27280 | 27715\nb) | 24337 | 20007\nTotaux §) | 35300 | 31120\nCanada c) | 1 | 2\n", name="crops")
    links = viewer.footnote_links(el, el.state(), el.keys())
    got = {k: [(L["mark"], L.get("row")) for L in v] for k, v in links.items()}
    assert got == {"r002|label": [("2", "r007")], "r003|label": [("a", "r001")], "r004|label": [("**", "r005"), ("a", "r001")],
                   "r005|label": [("b", "r002")], "r006|label": [("§", "r003")]}          # 'c)': no note keyed c, no mark
    head = _keyed(tmp_path, "page | 264\ntitle | Froment. — SUPERFICIE *), PRODUCTION ET RENDEMENT PAR HA.\n", name="head",
                  cols="item,text")
    got = {k: [(L["mark"], L.get("row")) for L in v] for k, v in viewer.footnote_links(head, head.state(), head.keys()).items()}
    assert got == {"r002|text": [("*", "r004")]}
    # the notes themselves are not marks of their own; the note 1 ('Allemagne' prints no mark) is the only one no mark reaches
    notes = Element(lib.Ref.parse("book/p1/footnotes"))
    assert viewer.footnote_links(notes, notes.state(), notes.keys()) == {}
    assert [(n["mark"], n["row"]) for n in cite.unreached_notes("book", pages=[1])] == [("1", "r006")]
    # refs lists them, the head's mark too
    refs = {(r["row"], r["mark"]) for r in printrefs.references(head) if r["source"] == "mark"}
    assert refs == {("r002", "*")}


def test_a_mark_in_a_header_cell_in_the_form_the_notes_print(library, tmp_path):
    _keyed(tmp_path, "a) | Sown.\n* ) | Harvested.\n", name="footnotes", cols="key,text")
    el = _keyed(tmp_path, "^1 PAYS = label\n^1 SUPERFICIE *) = maize\n^1 Area a) = rice\nCanada | 1 | 2\n", name="crops")
    hdr = cite.table_marks(el, el.state())["header"]
    assert sorted((h["text"], [L["mark"] for L in h["marks"]]) for h in hdr) == [("Area a)", ["a"]), ("SUPERFICIE *)", ["*"])]


def test_a_letter_is_a_mark_only_where_the_notes_print_it(library, tmp_path):
    _keyed(tmp_path, "1) | One.\n", name="footnotes", cols="key,text")
    el = _keyed(tmp_path, "Canada a) | 1 | 2\nb) | 3 | 4\n", name="crops")
    assert viewer.footnote_links(el, el.state(), el.keys()) == {}
    # an agent who records the mark's note link makes it a key of the table: then it is read as one
    assert run("refs", "book/p1/crops", "--add", "--kind", "note", "--mark", "a", "--none", "not-printed", "--looked",
               "pdf 1 and 2", "--why", "the book prints no note a") == 0
    got = viewer.footnote_links(el, el.state(), el.keys())
    assert [L["mark"] for L in got["r001|label"]] == ["a"] and got["r001|label"][0].get("none")
