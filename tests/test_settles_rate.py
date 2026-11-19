"""rate: a figure computed from another printed figure by a printed rate, as evidence that settles a doubted digit (R82).

The rows are those of Mappas 1841-42 (pdf 56 and 78): a value, the rate printed once in the 'Taxa' column ('7 por %', then '»'),
and the duty. dig-a tries every reading of the doubted cell and accepts the claim only when exactly one is BASE x RATE truncated or
rounded to its last printed place (the book's by_rate says which, else either)."""
import pytest

from diga import cli, lib, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)

ROWS = [  # label, valor, taxa, importancia
    ("Quina", "34$440", "7 por %", "2$?10"),          # p78 r003: 2$410
    ("Rapaduras", "2.825$668", "»", "197$7?6"),       # p78 r004: 197$796 (7% is 197$796.76: printed truncated)
    ("Tabaco em pó", "1$200", "»", "$08?"),           # p78 r054: 7% is $084 exactly: $084 only ($083 and $085 are not the product)
    ("Armas", "27.451$262", "1½ por %", "411$?68"),   # p56 r038: 411$768
    ("Chumbo", "6.443$820", "»", "96$65?"),           # p56 r063: 96$657.3: 96$657 truncated and rounded
    ("Esteiras", "7.314$?80", "20 por %", "1.462$956"),   # p33 r030: the value is the doubted cell, the duty its 20%
    ("Papel", "11.952$600", "»", "2.390$???"),        # p147 r027: 20% is 2.390$520 exactly: not 2.390$519 or 2.390$521
    ("Fumo", "1$100", "1½ por %", "$01?"),            # 1½% is 16.5 réis: $016 truncated, $017 rounded
    ("Cera", "468.003$936", "7 por %", "32.760$27?"), # p68 r016: 7% is 32.760$275.52: 275 truncated, 276 rounded
    ("Vinho", "100$000", "20 por %", ""),             # r010-r012: the total value restored by a sum, its duty under the rate
    ("Vinagre", "200$000", "»", ""),
    ("Somma", "3??$000", "»", "6?$000"),
    ("Cobre", "5.0?0$000", "20 por %", "1.0?0$000"),  # r013: the value held and doubted, no claim: two unknowns
    ("Cravo", "1.000$000", "5 por %", "50$000"),      # r014-r016: clear lines; p196 r009: 7% of 15.282$850 is 1.069$799.5
    ("Canella", "15.282$850", "7 por %", "1.069$799"),
    ("Anil", "2.000$000", "5 por %", "100$000"),
    ("Fitas", "456$800", "7 por %", "??$???"),        # r017, p194 r019: 7% is 31$976; five characters unread, too many to try each
]


@pytest.fixture
def mappa(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}
    lib.write_json(p, src)
    csv = tmp_path / "mappa.csv"
    csv.write_text("label,valor,taxa,importancia\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in ROWS), encoding="utf-8")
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


def test_an_exact_product_leaves_one_reading(mappa):
    st = mappa.state()
    ok = settles.check(mappa, st, "r007", "importancia", "2.390$520", claim("r007", "20%", "r006/taxa"))
    assert ok["rule"] == "rounded or truncated" and ok["is"] == "2.390$520"
    assert "2.390$520" in settles.say(ok) and "rounded or truncated" in settles.say(ok)
    with pytest.raises(lib.FolioError, match="the reading that fits is 2.390\\$520"):    # truncation does not admit one réis less
        settles.check(mappa, st, "r007", "importancia", "2.390$519", claim("r007", "20%", "r006/taxa"))
    assert settles.check(mappa, st, "r003", "importancia", "$084", claim("r003", "7%", "r001/taxa"))
    # 96$657.3 is 96$657 truncated and rounded: one reading
    assert settles.check(mappa, st, "r005", "importancia", "96$657", claim("r005", "1½%", "r004/taxa"))


def test_a_duty_wholly_unread_is_read_from_the_product(mappa):
    st = mappa.state()
    ok = settles.check(mappa, st, "r017", "importancia", "31$976", claim("r017", "7%", "r017/taxa"))
    assert ok["is"] == "31$976"
    with pytest.raises(lib.FolioError, match="the reading that fits is 31\\$976"):
        settles.check(mappa, st, "r017", "importancia", "31$977", claim("r017", "7%", "r017/taxa"))
    with pytest.raises(lib.FolioError, match="too many"):            # the value unread in full: no product to read it from
        settles.check(mappa, st, "r017", "importancia", "31$976", "rate:r017/valor=r017/importancia*7%@r017/taxa")


def test_a_half_leaves_two_readings_unless_the_book_says_how_it_cuts(mappa):
    st = mappa.state()
    with pytest.raises(lib.FolioError, match="2 readings .*\\$016, \\$017"):
        settles.check(mappa, st, "r008", "importancia", "$016", claim("r008", "1½%", "r008/taxa"))
    with pytest.raises(lib.FolioError, match="2 readings .*32.760\\$275, 32.760\\$276"):     # a fraction above the half too
        settles.check(mappa, st, "r009", "importancia", "32.760$275", claim("r009", "7%", "r009/taxa"))
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"]["by_rate"] = "truncated"
    lib.write_json(p, src)
    ok = settles.check(mappa, st, "r008", "importancia", "$016", claim("r008", "1½%", "r008/taxa"))
    assert ok["rule"] == "truncated"
    assert settles.check(mappa, st, "r009", "importancia", "32.760$275", claim("r009", "7%", "r009/taxa"))
    with pytest.raises(lib.FolioError, match="the reading that fits is \\$016"):
        settles.check(mappa, st, "r008", "importancia", "$017", claim("r008", "1½%", "r008/taxa"))
    src["numbers"]["by_rate"] = "rounded"
    lib.write_json(p, src)
    assert settles.check(mappa, st, "r008", "importancia", "$017", claim("r008", "1½%", "r008/taxa"))["rule"] == "rounded"
    assert settles.check(mappa, st, "r009", "importancia", "32.760$276", claim("r009", "7%", "r009/taxa"))
    src["numbers"]["by_rate"] = "halved"
    lib.write_json(p, src)
    with pytest.raises(lib.FolioError, match="by_rate"):
        settles.check(mappa, st, "r008", "importancia", "$017", claim("r008", "1½%", "r008/taxa"))


def test_a_restored_base_counts_and_an_open_doubt_without_a_claim_does_not(mappa):
    st = mappa.state()
    with pytest.raises(lib.FolioError, match="two unknowns"):           # the total value is held, nothing restores it yet
        settles.check(mappa, st, "r012", "importancia", "60$000", claim("r012", "20%", "r010/taxa"))
    iss = mappa.issue("r012", "valor", "two digits under a blot", "agent")
    assert cli.main(["decide", "book/p1/mappa/r012/valor", "--issue", iss["id"], "--decision", "a suggestion, no evidence",
                     "--use", "300$000", "--why", "smudge", "--evidence", "column-sum"]) == 0
    with pytest.raises(lib.FolioError, match="two unknowns"):           # a value to use without a claim is not evidence
        settles.check(mappa, mappa.state(), "r012", "importancia", "60$000", claim("r012", "20%", "r010/taxa"))
    assert cli.main(["decide", "book/p1/mappa/r012/valor", "--issue", iss["id"], "--decision", "the sum of the two values",
                     "--use", "300$000", "--why", "smudge", "--evidence", "column-sum",
                     "--settled-by", "sum:r012/valor=r010/valor+r011/valor"]) == 0
    ok = settles.check(mappa, mappa.state(), "r012", "importancia", "60$000", claim("r012", "20%", "r010/taxa"))
    assert ok["restored"] == {"book/p1/mappa/r012/valor": "300$000"} and "as restored (300$000)" in settles.say(ok)
    assert settles.holds(mappa, mappa.state(), "r012", "importancia", "60$000", ok)
    # a base doubted and held, with no claim: still two unknowns
    mappa.issue("r013", "valor", "a digit under a blot", "agent")
    with pytest.raises(lib.FolioError, match="two unknowns"):
        settles.check(mappa, mappa.state(), "r013", "importancia", "1.010$000", claim("r013", "20%", "r013/taxa"))


def test_a_claim_kept_before_the_rule_is_still_said():
    old = {"kind": "rate", "cell": "book/p1/mappa/r002/importancia", "base": "book/p1/mappa/r002/valor", "rate": "7%",
           "source": "book/p1/mappa/r001/taxa", "source_text": "7 por %", "tolerance": "1"}
    assert "within 1" in settles.say(old)


def test_harness_done_names_the_rate_claim_that_proves_a_suggestion(mappa, capsys):
    st = mappa.state()
    assert settles.rate_tables(mappa, st)[0][:3] == ("taxa", "valor", "importancia")
    assert settles.rate_claim(mappa, st, "r007", "importancia", "2.390$520") == "rate:r007/importancia=r007/valor*20%@r006/taxa"
    assert settles.rate_claim(mappa, st, "r007", "importancia", "2.390$521") is None
    assert settles.rate_claim(mappa, st, "r008", "importancia", "$016") is None          # two readings: nothing to prove
    from diga import harness as H
    from tests.test_items import HARNESS
    H.path("book").write_text(HARNESS.format(done=""), encoding="utf-8")
    h = H.load("book")
    unit = next(u for u in h["unit"] if u["id"] == "t7")
    iss = mappa.issue("r007", "importancia", "three digits under an ink smear", "agent")
    assert cli.main(["decide", "book/p1/mappa/r007/importancia", "--issue", iss["id"], "--decision", "20% of the value",
                     "--use", "2.390$520", "--why", "smudge", "--evidence", "ratio"]) == 0
    said = [p for p in H.verify("book", unit, h) if iss["id"] in p]
    assert len(said) == 1 and "--settled-by rate:r007/importancia=r007/valor*20%@r006/taxa" in said[0], said
    assert cli.main(["decide", "book/p1/mappa/r007/importancia", "--issue", iss["id"], "--decision", "20% of the value",
                     "--use", "2.390$520", "--why", "smudge", "--evidence", "ratio",
                     "--settled-by", "rate:r007/importancia=r007/valor*20%@r006/taxa"]) == 0
    assert not [p for p in H.verify("book", unit, h) if iss["id"] in p]


def test_numbers_rates_measures_how_the_book_cuts(mappa, capsys):
    assert cli.main(["numbers", "book", "--rates", "importancia=valor*taxa"]) == 0
    out = capsys.readouterr().out
    assert "where truncating and rounding differ, 1 are truncated and 0 rounded; 2 where the two agree" in out and '"by_rate": "truncated"' in out
    from diga import numfmt
    reis = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    assert settles.cut("2.390$520", "11.952$600", settles._rate_of("20%")[1], reis) == "both"
    assert settles.cut("1.069$799", "15.282$850", settles._rate_of("7%")[1], reis) == "truncated"
    assert settles.cut("1.069$800", "15.282$850", settles._rate_of("7%")[1], reis) == "rounded"
    assert settles.cut("1.069$801", "15.282$850", settles._rate_of("7%")[1], reis) == "neither"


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
    iss2 = mappa.issue("r008", "importancia", "the last digit is cut", "agent")       # a half: truncated or rounded, two readings
    assert cli.main(["decide", "book/p1/mappa/r008/importancia", "--issue", iss2["id"], "--decision", "1½% of the value",
                     "--use", "$016", "--why", "smudge", "--evidence", "ratio",
                     "--settled-by", claim("r008", "1½%", "r008/taxa")]) != 0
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
