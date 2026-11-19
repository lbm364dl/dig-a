"""same:CELL/SCALE@SOURCE and ratio:CELL=A÷B*SCALE@SOURCE: a hidden digit settled by the same figure printed at another scale, or by
the quotient of two printed figures (R82).

The figures are those of the IIA yearbook 1938-39: pdf 412 prints laying hens in thousands ('Milliers de têtes. — Thousand head')
with a leading digit cut ('?2.781'); the country chapter, pdf 69, prints the same count whole in units, in parentheses
('(52.780.988)'). Pdf 413 prints eggs per hen ('10?') beside the million eggs (421) they are computed from, over 4.215 thousand
hens. Every figure printed stands for half a unit of its last place either way; a reading of the doubted cell passes when, rounded
or truncated to its own last place, it can meet what the others leave; the claim holds only when exactly one passes."""
import pytest

from diga import cli, lib, numfmt, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)

CROPS = [  # label, eggs (millions), hens (thousands), eggs per hen
    ("Allemagne", "—", "?2.781", "—"),          # r001: p69 prints (52.780.988)
    ("jeunes poules", "—", "?9.948", "—"),      # r002: (29.947.956)
    ("Belgique", "—", "?4.483", "—"),           # r003: (14.483.000) 1)
    ("Boundary", "—", "52.78?", "—"),           # r004: 52.780.988 / 1000 is 52.780 truncated, 52.781 rounded: two readings
    ("Suisse", "421", "4.215", "10?"),          # r005: 421 ÷ 4.215 x 1000 = 99.9 → 100
    ("Other", "402", "4.000", "10?"),           # r006: 402 ÷ 4.000 x 1000 = 100.36..100.64 → 100 and 101 both fit
]
POULTRY = ["(52.780.988)", "(29.947.956)", "(14.483.000) 1)", "52.780.988", "[52.780.200]*", "52.780.98?"]
HEN = "head:Thousand head"


@pytest.fixture
def book(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "decimal": ","}
    lib.write_json(p, src)
    crops = tmp_path / "crops.csv"
    crops.write_text("label,eggs,hens,per_hen\n" + "".join(",".join(r) + "\n" for r in CROPS), encoding="utf-8")
    assert cli.main(["import", "book/p1/crops", str(crops), "--method", "typed by hand"]) == 0
    for line in ("^1 Millions of eggs = eggs..eggs", "^1 Milliers de têtes. — Thousand head = hens..hens",
                 "^1 Average production per hen / Nombre d'oeufs = per_hen..per_hen", "^2 1936 = hens..hens"):
        assert cli.main(["header", "book/p1/crops", "--set", line]) == 0
    poultry = tmp_path / "poultry.csv"
    poultry.write_text("label,count\n" + "".join(f"line {i},\"{v}\"\n" for i, v in enumerate(POULTRY)), encoding="utf-8")
    assert cli.main(["import", "book/p1/poultry", str(poultry), "--method", "typed by hand"]) == 0
    return Element(lib.Ref.parse("book/p1/crops"))


def same(row, scale="1000", src=HEN):
    return f"same:p1/poultry/{row}/count/{scale}@{src}"


def test_a_figure_printed_whole_in_units_settles_the_cut_digit(book):
    st = book.state()
    ok = settles.check(book, st, "r001", "hens", "52.781", same("r001"))
    assert ok["kind"] == "same" and ok["scale"] == "1000" and ok["text"] == "(52.780.988)"
    assert settles.holds(book, st, "r001", "hens", "52.781", ok)
    words = settles.say(ok)
    assert "(52.780.988) = 52.781 thousand" in words and "Thousand head" in words
    assert settles.check(book, st, "r002", "hens", "29.948", same("r002"))
    # 52.780.988 / 1000 truncated is 52.780: the reading is not required to equal it; what the print shows ends in 1
    with pytest.raises(lib.FolioError, match="the reading that fits is 52.781"):
        settles.check(book, st, "r001", "hens", "42.781", same("r001"))
    # the scale stated in figures, and a quotient of two stated scales, count too
    assert settles._stated(1000, [settles._scales_in("Thousand head")])
    assert settles._stated(1000, [settles._scales_in("Millions of eggs"), settles._scales_in("Milliers de têtes")])
    assert settles._scales_in("Unit: 1.000 head") == {1000} and settles._scales_in("in '000") == {1000}
    assert not settles._scales_in("1936") and not settles._scales_in("Laying hens")


def test_parentheses_and_a_footnote_key_are_not_the_figure(book):
    st = book.state()
    ok = settles.check(book, st, "r003", "hens", "14.483", same("r003"))
    assert ok["text"] == "(14.483.000) 1)" and settles.holds(book, st, "r003", "hens", "14.483", ok)
    assert settles.bare("(14.483.000) 1)") == "14.483.000" and settles.bare("[52.780.200]*") == "52.780.200"
    assert settles.bare("(52.780.988)") == "52.780.988" and settles.bare("1.215 *)") == "1.215"


def test_a_hidden_last_digit_at_the_rounding_boundary_is_two_readings(book):
    st = book.state()
    with pytest.raises(lib.FolioError, match=r"2 readings of '52.78\?'.*52.780, 52.781"):
        settles.check(book, st, "r004", "hens", "52.781", same("r004"))
    # below half a unit only one reading is left: 52.780.200 is 52.780, by rounding and by truncation alike
    assert settles.check(book, st, "r004", "hens", "52.780", same("r005"))


def test_a_scale_the_cited_head_does_not_state_is_refused(book):
    st = book.state()
    with pytest.raises(lib.FolioError, match="does not state a scale of 1000"):
        settles.check(book, st, "r001", "hens", "52.781", same("r001", src="head:1936"))
    with pytest.raises(lib.FolioError, match="does not state a scale of 1000000"):
        settles.check(book, st, "r001", "hens", "52.781", same("r001", scale="1000000"))
    with pytest.raises(lib.FolioError, match="name where"):
        settles.check(book, st, "r001", "hens", "52.781", "same:p1/poultry/r001/count/1000")
    with pytest.raises(lib.FolioError, match="stands over no cell"):          # a head over another column states nothing of these
        settles.check(book, st, "r001", "hens", "52.781", same("r001", src="head:Millions of eggs"))
    with pytest.raises(lib.FolioError, match="not a scale"):
        settles.check(book, st, "r001", "hens", "52.781", same("r001", scale="500"))


def test_the_quotient_of_two_printed_figures_settles_the_cell(book):
    st = book.state()
    c = "ratio:r005/per_hen=r005/eggs÷r005/hens*1000@head:Average production per hen&head:Millions of eggs&head:Thousand head"
    ok = settles.check(book, st, "r005", "per_hen", "100", c)
    assert ok["kind"] == "ratio" and ok["unknown"] == "cell" and ok["scale"] == "1000"
    assert settles.holds(book, st, "r005", "per_hen", "100", ok)
    assert "421 ÷ 4.215 x 1000 = 99.88" in settles.say(ok)
    # A/B written with '/' too, each cell in another part
    assert settles.check(book, st, "r005", "per_hen", "100", c.replace("r005/eggs÷r005/hens", "p1/crops/r005/eggs/p1/crops/r005/hens"))
    with pytest.raises(lib.FolioError, match="does not fit"):
        settles.check(book, st, "r005", "per_hen", "99", c)
    with pytest.raises(lib.FolioError, match="the reading that fits is 100"):
        settles.check(book, st, "r005", "per_hen", "101", c)
    with pytest.raises(lib.FolioError, match="do not state a scale"):          # the scale must be printed in the heads cited
        settles.check(book, st, "r005", "per_hen", "100", c.split("&")[0])
    with pytest.raises(lib.FolioError, match="does not stand over r005/per_hen"):   # what the cell is: the head over its column
        settles.check(book, st, "r005", "per_hen", "100", c.split("@")[0] + "@head:Millions of eggs&head:Thousand head")


def test_a_quotient_that_two_readings_fit_is_refused(book):
    st = book.state()
    c = "ratio:r006/per_hen=r006/eggs÷r006/hens*1000@head:Average production per hen&head:Millions of eggs&head:Thousand head"
    with pytest.raises(lib.FolioError, match=r"2 readings of '10\?'.*\(100, 101"):
        settles.check(book, st, "r006", "per_hen", "100", c)


def test_another_cell_of_the_claim_held_or_doubted_settles_nothing(book):
    st = book.state()
    with pytest.raises(lib.FolioError, match="itself not clear or doubted"):    # the divisor is the cut '?2.781'
        settles.check(book, st, "r005", "per_hen", "100",
                      "ratio:r005/per_hen=r005/eggs÷r001/hens*1000@head:Average production per hen&head:Millions of eggs&head:Thousand head")
    poultry = Element(lib.Ref.parse("book/p1/poultry"))
    poultry.issue("r001", "count", "a digit is smudged", "agent")
    with pytest.raises(lib.FolioError, match="itself not clear or doubted"):
        settles.check(book, book.state(), "r001", "hens", "52.781", same("r001"))
    with pytest.raises(lib.FolioError, match="a claim is"):
        settles.check(book, st, "r001", "hens", "52.781", "twice:r001/hens")


def test_a_stored_claim_stops_holding_when_the_other_figure_changes(book):
    st = book.state()
    ok = settles.check(book, st, "r001", "hens", "52.781", same("r001"))
    poultry = Element(lib.Ref.parse("book/p1/poultry"))
    poultry.correct("r001", "count", "(42.780.988)", "agent", "test: the figure changes", seen="as set")
    assert not settles.holds(book, book.state(), "r001", "hens", "52.781", ok)


def test_decide_settled_by_scaled_same_and_ratio_keeps_the_claim(book, capsys):
    i = book.issue("r001", "hens", "first digit cut by a curved line", "agent")
    assert cli.main(["decide", "book/p1/crops/r001/hens", "--issue", i["id"], "--decision", "printed whole in units at p1/poultry",
                     "--use", "52.781", "--why", "binding", "--evidence", "elsewhere", "--settled-by", same("r001")]) == 0
    assert "52.781 thousand" in capsys.readouterr().out
    st = book.state()
    assert st["rows"]["r001"]["hens"] == "?2.781"                 # the cell keeps what is printed
    assert settles.restored(book, st, "r001", "hens") == "52.781"
    j = book.issue("r005", "per_hen", "last digit broken", "agent")
    assert cli.main(["decide", "book/p1/crops/r005/per_hen", "--issue", j["id"], "--decision", "eggs over hens",
                     "--use", "100", "--why", "damaged", "--evidence", "ratio", "--settled-by",
                     "ratio:r005/per_hen=r005/eggs÷r005/hens*1000@head:Average production per hen&head:Millions of eggs&head:Thousand head"]) == 0
    assert settles.restored(book, book.state(), "r005", "per_hen") == "100"


def test_scales_are_powers_of_ten():
    assert settles._scale_of("1000", "same") == 1000 and settles._scale_of("1e6", "same") == 10**6
    assert settles._scale_of("1/1000", "same") == settles._scale_of("0.001", "same")
    assert settles._scale_of("%", "ratio") == 100 and settles._scale_of("1", "ratio", one=True) == 1
    for bad in ("1", "500", "abc", "0"):
        with pytest.raises(lib.FolioError):
            settles._scale_of(bad, "same")


def test_the_coarse_figure_settles_a_hidden_digit_of_the_whole_one(book):
    """The other way (SCALE 1/1000): the table in units, the same count printed elsewhere in thousands, rounded or truncated."""
    fmt = numfmt.of("book")
    assert settles._span("52.781", fmt, computed=True)[1:] == (52780.5, 52782)


def test_the_exact_same_claim_and_its_stored_form_are_unchanged(book):
    """A stored same: of before (no scale) is checked as before: the texts folded and equal, and said as before."""
    poultry = Element(lib.Ref.parse("book/p1/poultry"))
    st = poultry.state()
    stored = {"kind": "same", "cell": "book/p1/poultry/r004/count", "text": "52.780.988"}
    assert settles.check(poultry, st, "r006", "count", "52.780.988", "same:r004/count") == stored
    assert settles.holds(poultry, st, "r006", "count", "52.780.988", stored)
    assert settles.say(stored) == "the same is printed whole at p1/poultry/r004/count (‘52.780.988’)"
    with pytest.raises(lib.FolioError, match="not '52.780.989'"):
        settles.check(poultry, st, "r006", "count", "52.780.989", "same:r004/count")
    with pytest.raises(lib.FolioError, match="give the scale"):
        settles.check(poultry, st, "r006", "count", "52.780.988", "same:r004/count@head:x")

