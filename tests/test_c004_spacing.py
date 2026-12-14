"""fao-crops-1953 c004 and c034. Spaces group thousands, so a space before other than three digits is no thousands mark: '1 98' and
'198' are two readings (a raised key run in, or read apart), wherever readings are compared (printed.same_figure: `dig-a readings`;
crossread.agrees). A key set with `dig-a key` is set aside for crossread too, not only the base reading's."""
import pytest

from diga import crossread, lib, numfmt, printed
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)


@pytest.mark.parametrize("a, b, one", [
    ("1 98", "198", False), ("2 2", "22", False), ("1 2345", "12345", False), ("130", "1 30", False),
    ("1 234", "1234", True), ("12 345.6", "12345.6", True), ("3 663 872", "3663872", True), ("1 98", "1 98", True),
    ("16 ½", "16½", True), ("12 3/4", "12 3/4", True), ("-", "—", True),
])
def test_a_space_before_other_than_three_digits_is_no_thousands_mark(a, b, one):
    fmt = numfmt.coerce({"decimal": ".", "thousands": [" ", ","]})
    assert printed.same_figure(a, b, fmt) is one
    assert crossread.agrees(a, b, fmt) is one or not any(ch.isdigit() for ch in a)


def test_two_figures_on_two_lines_are_each_their_own(library):
    assert not numfmt.odd_space_group("1 234\n5 678") and numfmt.odd_space_group("1 234\n5 67")


def test_crossread_sets_aside_a_key_set_with_dig_a_key(library, tmp_path):
    f = tmp_path / "k.csv"
    f.write_text("country,area\nEthiopia,30\nEritrea,1\n", encoding="utf-8")
    assert run("import", "book/p1/kt", str(f), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/kt"))
    assert crossread._moved_out(el, el.state(), "r001", "area") is None
    assert run("key", "book/p1/kt/r001/area", "--set", "1", "--seen", "a raised 1 before 30") == 0
    assert crossread._moved_out(el, el.state(), "r001", "area") == "1"
    # what the vision model describes beside the figure is then held, not "printed beside the figure and not in the stored value"
    desc = {"marks": [{"text": "1", "raised": True, "side": "left"}]}
    assert [w for w in crossread.described("30", desc, False, None) if "not in the stored value" in w]
    assert not [w for w in crossread.described("30", desc, False, "1") if "not in the stored value" in w]


def test_coverage_holds_a_key_set_with_dig_a_key(library, tmp_path):
    """c039: coverage spelled a printed line with its keys only from a reading's keys set aside; one set with `dig-a key` counts too."""
    from diga import coverage
    f = tmp_path / "k2.csv"
    f.write_text("country,area\nEthiopia,30\n", encoding="utf-8")
    assert run("import", "book/p1/kc", str(f), "--method", "typed by hand") == 0
    assert "7" not in {k["f"] for k in coverage.holders("book", 1)["keys"] if k["ref"].endswith("kc")}
    assert run("key", "book/p1/kc/r001/area", "--set", "7)", "--seen", "a raised 7) before 30") == 0
    assert {k["f"] for k in coverage.holders("book", 1)["keys"] if k["ref"].endswith("kc")} == {coverage.fold("7)")}


def test_trace_shows_a_moved_cell(library, capsys):
    """c007: `dig-a move` records what was seen as fields ({dpi, saw}), not a crop file: trace crashed joining it to a path."""
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.correct("r002", "maize", "200", "agent", "moved from the next line", "200",
               {"crop": {"dpi": 400, "saw": {"r002/maize": "200"}}})
    capsys.readouterr()
    assert run("trace", "book/p1/t7/r002/maize") == 0
    assert "looked at 400 dpi: r002/maize=200" in capsys.readouterr().out


def test_show_reading_gives_the_keys_the_reading_set_aside(library, tmp_path, capsys):
    """c048: `show REF --reading` printed no key a reading set aside (they sit in its method), so the reading looked as if it dropped them."""
    f = tmp_path / "kl.txt"
    f.write_text("Bolivia | 4[3) *] | 5\nBrazil | _[2)] | 7\n", encoding="utf-8")
    assert run("import", "book/p1/kl", str(f), "--lines", "--columns", "label,maize,rice", "--method", "typed") == 0
    el = Element(lib.Ref.parse("book/p1/kl"))
    capsys.readouterr()
    assert run("show", "book/p1/kl", "--reading", el.state()["base"]) == 0
    out = capsys.readouterr().out
    assert "4[3) *]" in out and "_[2)]" in out and "figure[key]" in out


def test_a_key_set_apart_is_no_change_against_the_readings(library):
    """c026: the figure '1 30' read by every reading is '30' with the key 1 set apart: no 'overruled' doubt (the key and the figure keep
    every digit read); without the key set it is one."""
    from diga import explain
    from diga.element import Element as E
    el = E(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    import unittest.mock as um
    with um.patch.object(E, "readings_of_cell", lambda self, r, c, s=None: {"a": "1 30", "b": "130"}), \
         um.patch.object(E, "keys", lambda self, s=None: {("r001", "maize"): "1)"}):
        assert explain.overruled(el, st, st, "r001", "maize", "1 30", "30") is None
    with um.patch.object(E, "readings_of_cell", lambda self, r, c, s=None: {"a": "1 30", "b": "1 30"}), \
         um.patch.object(E, "keys", lambda self, s=None: {}):
        assert explain.overruled(el, st, st, "r001", "maize", "1 30", "30") is not None


def test_show_gives_only_the_lines_asked_for(library, capsys):
    """Project step 2026-11-27, item 6: `show --rows` and `--match` give the lines asked for (units piped whole tables through grep)."""
    capsys.readouterr()
    assert run("show", "book/p1/t7", "--rows", "r002-r003") == 0
    out = capsys.readouterr().out
    assert "Batavia" in out and "West-Java" in out and "Bantam" not in out and "2 of 3 lines shown" in out
    assert run("show", "book/p1/t7", "--match", "^bant") == 0
    out = capsys.readouterr().out
    assert "Bantam" in out and "Batavia" not in out
    assert run("show", "book/p1/t7", "--rows", "r009") != 0


def test_show_lines_with_rows_is_refused_not_silently_whole(library, capsys):
    # fao-crops-1953 step: --lines printed the whole table and said nothing of --rows
    capsys.readouterr()
    assert run("show", "book/p1/t7", "--lines", "--rows", "r002-r003") != 0
    err = capsys.readouterr().err
    assert "--lines prints the whole table" in err and "without --lines" in err
    assert run("show", "book/p1/t7", "--lines") == 0
