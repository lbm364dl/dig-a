"""rate: a figure computed from another printed figure by a printed rate, as evidence that settles a doubted digit (R82).

The rows are those of Mappas 1841-42 (pdf 56 and 78): a value, the rate printed once in the 'Taxa' column ('7 por %', then '»'),
and the duty. dig-a tries every reading of the doubted cell and accepts the claim only when exactly one comes within one unit of
the last printed place of BASE x RATE."""
import pytest

from diga import cli, lib, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)

ROWS = [  # label, valor, taxa, importancia
    ("Quina", "34$440", "7 por %", "2$?10"),          # p78 r003: 2$410
    ("Rapaduras", "2.825$668", "»", "197$7?6"),       # p78 r004: 197$796 (7% is 197$796.76: printed truncated)
    ("Tabaco em pó", "1$200", "»", "$08?"),           # p78 r054: 7% is $084 exactly, $083 and $085 are as near: a cut last digit
    ("Armas", "27.451$262", "1½ por %", "411$?68"),   # p56 r038: 411$768
    ("Chumbo", "6.443$820", "»", "96$65?"),           # p56 r063: 96$657.3: 96$657 and 96$658 both within one réis
    ("Esteiras", "7.314$?80", "20 por %", "1.462$956"),   # p33 r030: the value is the doubted cell, the duty its 20%
]


@pytest.fixture
def mappa(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}
    lib.write_json(p, src)
    csv = tmp_path / "mappa.csv"
    csv.write_text("label,valor,taxa,importancia\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in ROWS))
    assert cli.main(["import", "book/p1/mappa", str(csv), "--method", "typed by hand"]) == 0
    el = Element(lib.Ref.parse("book/p1/mappa"))
    return el


def claim(r, rate, src, cell="importancia", base="valor"):
    return f"rate:{r}/{cell}={r}/{base}*{rate}@{src}"


def test_one_reading_within_the_last_place_is_accepted_and_kept(mappa):
    st = mappa.state()
    ok = settles.check(mappa, st, "r002", "importancia", "197$796", claim("r002", "7%", "r001/taxa"))
    assert ok["kind"] == "rate" and ok["rate"] == "7%" and ok["source"].endswith("r001/taxa") and ok["source_text"] == "7 por %"
    assert settles.holds(mappa, st, "r002", "importancia", "197$796", ok)
    assert "7%" in settles.say(ok)
    assert settles.check(mappa, st, "r001", "importancia", "2$410", claim("r001", "7%", "r001/taxa"))
    assert settles.check(mappa, st, "r004", "importancia", "411$768", claim("r004", "1½%", "r004/taxa"))
    # the doubted cell as BASE: 7.314$?80 x 20% must be the printed duty 1.462$956; 0.2 written as a factor is the same rate
    assert settles.check(mappa, st, "r006", "valor", "7.314$780", claim("r006", "20%", "r006/taxa"))
    assert settles.check(mappa, st, "r006", "valor", "7.314$780", claim("r006", "0.2", "r006/taxa"))


def test_several_readings_within_the_tolerance_are_refused(mappa):
    st = mappa.state()
    with pytest.raises(lib.FolioError, match="2 readings"):
        settles.check(mappa, st, "r005", "importancia", "96$657", claim("r005", "1½%", "r004/taxa"))
    with pytest.raises(lib.FolioError, match="3 readings"):
        settles.check(mappa, st, "r003", "importancia", "$084", claim("r003", "7%", "r001/taxa"))


def test_a_contradicting_use_or_source_is_refused(mappa):
    st = mappa.state()
    with pytest.raises(lib.FolioError, match="does not hold"):          # fits the print, not the rate
        settles.check(mappa, st, "r002", "importancia", "197$786", claim("r002", "7%", "r001/taxa"))
    with pytest.raises(lib.FolioError, match="does not fit"):           # contradicts what the cell shows
        settles.check(mappa, st, "r002", "importancia", "197$797", claim("r002", "7%", "r001/taxa"))
    with pytest.raises(lib.FolioError, match="does not state"):         # the print says 7, not 8
        settles.check(mappa, st, "r002", "importancia", "197$796", claim("r002", "8%", "r001/taxa"))
    with pytest.raises(lib.FolioError, match="does not state"):         # a ditto mark is not the rate: cite where it is printed
        settles.check(mappa, st, "r002", "importancia", "197$796", claim("r002", "7%", "r002/taxa"))
    with pytest.raises(lib.FolioError, match="doubted cell must be"):   # the claim does not run through the doubted cell
        settles.check(mappa, st, "r002", "importancia", "197$796", "rate:r006/importancia=r002/valor*20%@r006/taxa")
    with pytest.raises(lib.FolioError, match="two unknowns"):           # another cell of the claim is itself unread
        settles.check(mappa, st, "r006", "valor", "7.314$780", "rate:r001/importancia=r006/valor*20%@r006/taxa")


def test_the_claim_is_checked_again_when_a_cell_changes(mappa):
    st = mappa.state()
    ok = settles.check(mappa, st, "r002", "importancia", "197$796", claim("r002", "7%", "r001/taxa"))
    mappa.correct("r002", "valor", "2.825$000", "agent", "test: the value changes", seen="as set")
    assert not settles.holds(mappa, mappa.state(), "r002", "importancia", "197$796", ok)


def test_decide_settled_by_rate_keeps_the_claim(mappa, capsys):
    iss = mappa.issue("r002", "importancia", "the tens digit is under a blot", "agent")
    assert cli.main(["decide", "book/p1/mappa/r002/importancia", "--issue", iss["id"], "--decision", "7% of the value",
                     "--use", "197$796", "--why", "smudge", "--evidence", "ratio",
                     "--settled-by", claim("r002", "7%", "r001/taxa")]) == 0
    assert "settled by evidence" in capsys.readouterr().out
    assert mappa.state()["issues"][iss["id"]]["settles"][0]["kind"] == "rate"
    iss2 = mappa.issue("r005", "importancia", "the last digit is cut", "agent")
    assert cli.main(["decide", "book/p1/mappa/r005/importancia", "--issue", iss2["id"], "--decision", "1½% of the value",
                     "--use", "96$657", "--why", "smudge", "--evidence", "ratio",
                     "--settled-by", claim("r005", "1½%", "r004/taxa")]) != 0
    assert not mappa.state()["issues"][iss2["id"]].get("settles")


@pytest.mark.parametrize("printed, rate, states", [
    ("7 por %", "7%", True), ("7 por %", "0.07", True), ("1½ por %", "1½%", True), ("1½ por %", "1.5%", True),
    ("Direitos de 20 por cento", "0.2", True), ("1 1/2 p. c.", "0.015", True), ("Taxa 20", "20%", True),
    ("7 por %", "8%", False), ("»", "7%", False), ("Taxa.", "20%", False),
])
def test_the_source_must_state_the_rate(printed, rate, states):
    number, factor, _ = settles._rate_of(rate)
    assert settles._states(printed, number, factor) is states


def test_every_reading_of_the_doubted_cell_is_tried():
    from diga import numfmt
    reis = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    assert [t for t, _v in settles.readings("$08?", reis)] == [f"$08{d}" for d in range(10)]
    got = {v for _t, v in settles.readings("15?148$000", reis)}
    assert 15148000 in got and all(settles.fits_print("15?148$000", t, reis) for t, _v in settles.readings("15?148$000", reis))
