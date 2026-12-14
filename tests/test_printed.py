"""What a printed cell is (its figure, footnote keys, marks, brackets, a count held apart, markup) and which part differs between two
readings of it.

The spellings are those the readers write in the library (fao-crops-1949, 1952, 1953; iia-1938-39; indisch-verslag-1940;
mappas-brasil-1841-42). tests/data/printed/doubted_cells.json holds real cells on which a doubt was raised because two readings differed,
with the part that differs. The maintainer's cell: fao-crops-1953 pdf 158, Bulgaria, cow milk, 1948-50 (r007/prod_1948_50), printed
with the key 2 and the asterisk raised before 750; an agent looked and set the key '2) *' apart."""
import json
from pathlib import Path

import pytest

from diga import printed as P
from diga.numfmt import Format

DATA = Path(__file__).parent / "data" / "printed"


def parts(text, key=None, **kw):
    p = P.read(text, key, **kw)
    return p.figure, p.keys, p.marks, p.bracket, p.apart


@pytest.mark.parametrize("text, want", [
    ("750", ("750", (), (), "", "")),
    ("2) *750", ("750", ("2",), ("*",), "", "")),
    ("(1) 125", ("125", ("1",), (), "", "")),
    ("2,4) 866", ("866", ("2", "4"), (), "", "")),
    ("2, 3) 1044", ("1044", ("2", "3"), (), "", "")),
    ("12) 13) 341", ("341", ("12", "13"), (), "", "")),
    ("1)8.9", ("8.9", ("1",), (), "", "")),
    ("a) 3", ("3", ("a",), (), "", "")),
    ("²*750", ("750", ("2",), ("*",), "", "")),
    ("²˒⁴866", ("866", ("2", "4"), (), "", "")),
    ("¹⁾125", ("125", ("1",), (), "", "")),
    ("8 *15.0", ("15.0", ("8",), ("*",), "", "")),
    ("6*4", ("4", ("6",), ("*",), "", "")),
    ("*125", ("125", (), ("*",), "", "")),
    ("125*", ("125", (), ("*",), "", "")),
    ("* 2", ("2", (), ("*",), "", "")),
    ("$ ^{{*}}2 750 $", ("2750", (), ("*",), "", "")),
    ("^1)^ 125", ("125", ("1",), (), "", "")),
    ("125 1)", ("125", ("1",), (), "", "")),
    ("20.217 2)", ("20.217", ("2",), (), "", "")),
    ("20.217[2)]", ("20.217", ("2",), (), "", "")),
    ("504 [(b)]", ("504", ("b",), (), "", "")),
    ("(1 182)", ("1182", (), (), "( )", "")),
    ("[45]", ("45", (), (), "[ ]", "")),
    ("723[(102)]", ("723", (), (), "", "102")),
    ("2 496", ("2496", (), (), "", "")),
    ("1 98", ("1 98", (), (), "", "")),
    ("8.37", ("8.37", (), (), "", "")),
    ("7?6", ("7?6", (), (), "", "")),
    ("-5", ("-5", (), (), "", "")),
    ("−5", ("-5", (), (), "", "")),
    ("-", ("—", (), (), "", "")),
    ("_", ("—", (), (), "", "")),
    ("…", ("...", (), (), "", "")),
    (". . . .", ("...", (), (), "", "")),
    ("···", ("...", (), (), "", "")),
    ("»", ("〃", (), (), "", "")),
    ("do.", ("〃", (), (), "", "")),
    ("", ("", (), (), "", "")),
    ("Belgique 2)", ("", ("2",), (), "", "")),
])
def test_a_cell_is_read_into_its_parts(text, want):
    assert parts(text) == want


def test_reading_never_rewrites_the_text():
    for t in ("2) *750", "$ ^{{*}}2 750 $", "723[(102)]", "  1 98 "):
        assert P.read(t).text == t


def test_a_key_set_aside_is_part_of_the_cell():
    assert parts("750", "2) *") == ("750", ("2",), ("*",), "", "")
    assert P.read("750", "2) *").where == ("set aside",)


def test_markup_and_type_are_how_it_is_written():
    assert P.read("$750$").markup == ("math",)
    assert P.read("²*750").markup == ("superscript",)
    assert P.read("^1)^ 125").markup == ("raised",) and P.read("^1)^ 125").rest == ""
    assert P.differ(P.read("^*^750"), P.read("*750")) == ()
    assert P.read("*750*").type == "italic" and P.read("*750*").figure == "750"
    assert P.read("76 800", marked="*76 800*").type == "italic"
    assert P.read("12 000", marked="**12 000**").type == "bold"


def test_a_figure_mark_of_the_book_is_part_of_the_figure():
    reis = Format(parts=(("$", 1000),))
    assert P.read("14.081$260", fmt=reis).figure == "14.081$260"
    assert P.read("14.081$260", fmt=reis).markup == ()
    assert P.differ(P.read("476$868", fmt=reis), P.read("476868", fmt=reis)) == ("separators",)
    assert P.differ(P.read("476$868"), P.read("476868")) == ("text",)
    assert P.differ(P.read("476.003$868", fmt=reis), P.read("476.0038868", fmt=reis)) == ("separators",)
    assert P.differ(P.read("1?4$000", fmt=reis), P.read("174$000", fmt=reis)) == ("figure",)


def d(a, b, ak=None, bk=None, **kw):
    return P.differ(P.read(a, ak, **kw), P.read(b, bk))


@pytest.mark.parametrize("a, b, want", [
    ("2) *750", "²*750", ()),
    ("2,4) 866", "²˒⁴866", ()),
    ("2,4) 866", "²,⁴866", ()),
    ("20.217[2)]", "2) 20.217", ()),
    ("6*4", "6) * 4", ()),
    ("2 496", "2496", ()),
    ("750", "*750*", ()),
    ("750", "$750$", ()),
    ("—", "-", ()),
    ("…", ". . .", ()),
    ("”", '"', ()),
    ("125", "125*", ("mark",)),
    ("125", "*125", ("mark",)),
    ("125", "125 1)", ("key",)),
    ("3", "a) 3", ("key",)),
    ("Northern Rhodesia 6)", "Northern Rhodesia", ("key",)),
    ("(1 182)", "1 182", ("bracket",)),
    ("723[(102)]", "723", ("apart",)),
    ("8.37", "837", ("separators",)),
    ("1.050", "1,050", ("separators",)),
    ("1 98", "198", ("separators",)),
    ("750", "7 50", ("separators",)),
    ("13,0", "130", ("separators",)),
    ("-5", "5", ("figure",)),
    ("919", "909", ("figure",)),
    ("7?6", "736", ("figure",)),
    ("", "...", ("figure",)),
    ("", "—", ("figure",)),
    ("···", "", ("figure",)),
    ("12%", "12", ("text",)),
    ("Pays-Bas", "Pays Bas", ()),
    ("Côte", "COTE", ()),
    ("Belgique", "Belgica", ("text",)),
    ("1934-38", "1934–38", ()),
    ("461. —— —— : PESANT 35 GRAMMES", "461. : PESANT 35 GRAMMES", ()),
    ("1½ »", "1 1/2 »", ()),
    ("16 ½", "16½", ()),
    ("+2", "+ 2", ()),
    ("Idem...", "Idem.", ()),
    ("„ „ „ „ (Timor, etc.)", '" " " " (Timor, etc.)', ()),
    ("» » b)", "b)", ("text",)),
    ("Jodiumwinningen. Iodine works", "Jodiumwinningen. *Iodine works*", ()),
    ("(5 550)", "1) (*5 550)", ("key", "mark")),
    ("(500)", "(*). (500)", ("mark",)),
    ("4) *2 400", "^4) *2400", ()),
    ("(25.0)[12) *]", "(12*25.0)", ()),
    ("Viet-nam 11)", "Viet-nam 11", ()),
    ("Ecuador 22)", "Ecuador 22", ()),
    ("Ecuador 22)", "Ecuador 23", ("figure", "key")),
    ("1 183", "*¹183", ("key-or-digit", "mark")),
])
def test_which_part_differs(a, b, want):
    assert d(a, b) == want
    assert d(b, a) == want


def test_a_key_or_a_digit_stays_ambiguous_until_someone_looks():
    assert d("750", "2 750", "2)") == ("key-or-digit",)
    assert d("750", "2750", "2)") == ("key-or-digit",)
    assert d("1 125", "1) 125") == ("key-or-digit",)
    assert d("2", "02", "6)") == ("key-or-digit",)
    assert d("750", "2 750", "2)", looked=True) == ()
    assert d("750", "7750", "2)", looked=True) == ("key",)
    assert d("750", "2 750") == ("figure",)


def test_the_maintainers_cell_has_one_print():
    settled = P.read("750", "2) *", looked=True)
    for other in ("750[2) *]", "2) *750", "²*750", "$ ^{{*}}2 750 $"):
        assert P.differ(settled, P.read(other)) == (), other
    assert P.differ(P.read("750", "2) *"), P.read("$ ^{{*}}2 750 $")) == ("key-or-digit",)
    assert P.differ(P.read("2) *750"), P.read("²*750")) == ()


def test_a_figures_only_comparison_takes_the_figure_parts():
    assert set(P.FIGURE_PARTS) == {"figure", "separators", "key-or-digit"}
    assert set(P.FIGURE_PARTS) <= set(P.PARTS)


@pytest.mark.parametrize("case", json.loads((DATA / "doubted_cells.json").read_text()), ids=lambda c: c["at"])
def test_real_doubted_cells(case):
    a, b = P.read(case["a"], case["a_key"]), P.read(case["b"], case["b_key"])
    assert list(P.differ(a, b)) == case["parts"]


def test_same_is_no_part_differing():
    assert P.same("2) *750", "²*750")
    assert not P.same("8.37", "837")
    assert P.same("2 496", "2496")


def test_a_reading_silent_on_keys_raises_no_doubt_on_them():
    table = P.read("515", "1)")
    assert P.differ(table, P.read("515")) == ("key",)
    assert P.doubt(table, P.read("515")) == ()
    assert P.doubt(P.read("515"), P.read("515", "1)")) == ("key",)
    assert P.doubt(P.read("620", "*"), P.read("620")) == ()
    assert P.doubt(P.read("24.769"), P.read("24.769 **)")) == ("mark",)
    assert P.doubt(P.read("750", "2)"), P.read("2750")) == ("key-or-digit",)


def test_a_figure_held_with_question_marks_is_no_doubt_where_the_other_digits_fit():
    assert P.doubt(P.read("906,6??"), P.read("906,6")) == ()
    assert P.doubt(P.read("7?6"), P.read("736")) == ()
    assert P.doubt(P.read("906,6??"), P.read("907,6")) == ("figure",)
    assert P.differ(P.read("7?6"), P.read("736")) == ("figure",)
    assert P.doubt(P.read("736"), P.read("7?6")) == ("figure",)


def test_a_number_is_compared_as_text_where_a_side_has_no_figure():
    assert not P.same_number("Bulgaria", "Hungary") and not P.same_number("", "Tête.") and not P.same_number("a", "b")
    assert P.same_number("....", "...") and P.same_number("—", "-") and P.same_number("Côte", "COTE")
    assert P.same_number("3.693", "3693") and not P.same_number("8.37", "837") and not P.same_number("12%", "12")


def test_readings_agree_when_neither_raises_a_doubt_on_the_other():
    assert P.agree(P.read("260", "1)"), P.read("260"))
    assert P.agree(P.read("260"), P.read("260", "1)"))
    assert not P.agree(P.read("260", "1)"), P.read("260", "2)"))
