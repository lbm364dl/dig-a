"""R114: what an agent records about a figure is data with fields, checked by dig-a, with a short text beside.

The cases are records from the library:
- Mappas 1841-42 pdf 87 (mg-nav-87-92, 18 Nov): Ditas Portuguezas idem, Lotação: r016 '?', r017 '3.67?', r018 '?.38?' under the block
  total 12.582 (r025) with seven clear lines (7.338). The decision was a paragraph: 'first digit settled as 1: r016 = 194 - x - y with x,
  y the held last digits of r017 and r018, so 176 to 194; other digits held. shared constraint: …'.
- tabgencom-fr-1928-p1 (347 bis A autres CG net): Allemagne prints 698, the lines add 1.358 against the printed total 1.353: a misprint
  kept, the sum off by 5.
- tabgencom-fr-1928-p1 (Portugal imp, prior year): 'second digit 9 or 0 (700 dpi): 139.381 or 130.381; prior-year figure, no sum covers it'.
- Mappas pdf 190: '79' against the '70' of one reading; the quantities add to the printed total only with 79.
"""
import json

import pytest

from diga import cli, facts, lib, timeline, viewer
from diga.element import Element
from tests.test_diga import library  # noqa: F401  (the fixture)

P87 = [("Brasileiras", "478"), ("Ingleza", "?"), ("Americanas", "3.67?"), ("Portuguezas", "?.38?"), ("Sueca", "422"),
       ("Dinamarquezas", "4.596"), ("Hamburguezas", "1.016"), ("Bremense", "229"), ("Oldemburgueza", "247"), ("Hollandeza", "350"),
       ("", "12.582")]                                                              # r001..r011: r002 is pdf 87's r016, r011 its r025
REL = "r002 + r003 + r004 = r011 - r001 - r005..r010"
MISPRINT = [("a", "698"), ("b", "410"), ("c", "250"), ("", "1.353")]               # r012..r015: the lines add 1.358
PRIOR = [("Portugal", "13?.381")]                                                  # r016
P190 = [("x", "79"), ("y", "3.476½"), ("", "3.555½")]                              # r017..r019
CHAIN = [("a", "1?0"), ("b", "200"), ("", "320")]                                 # r020..r022


def run(*argv):
    return cli.main(list(argv))


@pytest.fixture
def mappa(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."]}
    lib.write_json(p, src)
    csv = tmp_path / "mappa.csv"
    csv.write_text("nacionalidade,lotacao\n" + "".join(f"{a},{b}\n" for a, b in P87 + MISPRINT + PRIOR + P190 + CHAIN))
    assert run("import", "book/p1/mappa", str(csv), "--method", "typed by hand") == 0
    return Element(lib.Ref.parse("book/p1/mappa"))


def held(el, row):
    return el.issue(row, "lotacao", "under a blot", "agent", why=["smudge"])["id"]


def test_p87_the_relation_is_checked_and_says_which_digits_it_settles(mappa):
    st = mappa.state()
    r = facts.relation(mappa, st, REL, ("r002", "lotacao"))
    assert r["holds"] and r["solutions"] == 100                     # x, y the two held last digits: r002 = 194 - x - y
    assert r["reduced"] == "r002 + r003[-1] + r004[-1] = 194"
    assert r["pins"] == {"r002/lotacao[0]": "1", "r004/lotacao[0]": "1"}
    u = r["unknowns"]["r002/lotacao"]
    assert (u["from"], u["to"], u["digits"]) == ("176", "194", ["1", "789", "0123456789"])
    assert [t["cell"] for t in r["left"]] == ["r002/lotacao", "r003/lotacao", "r004/lotacao"]
    assert {t["state"] for t in r["left"]} == {"free", "held"} and r["right"][0]["printed"] == "12.582"
    assert len(r["right"]) == 8 and all(t["sign"] == -1 for t in r["right"][1:])     # r005..r010 expanded, each with its sign
    # the reduced form, written by an agent, is checked too
    assert facts.relation(mappa, st, "r002 + r003[-1] + r004[-1] = 194", ("r002", "lotacao"))["holds"]
    with pytest.raises(lib.DigaError, match="does not hold"):
        facts.relation(mappa, st, "r001 + r005 = r011", ("r001", "lotacao"))
    with pytest.raises(lib.DigaError, match="left side is 900 and the right side 12.582"):
        facts.relation(mappa, st, "r001 + r005 = r011", ("r001", "lotacao"))
    with pytest.raises(lib.DigaError, match="cannot read"):
        facts.relation(mappa, st, "r002 + r003 = r011 & r001", ("r002", "lotacao"))


def test_p87_decide_records_the_fact_not_a_paragraph(mappa, capsys):
    i = held(mappa, "r002")
    assert run("decide", "book/p1/mappa/r002/lotacao", "--issue", i, "--use", "1??", "--evidence", "column-sum", "--relation", REL) == 0
    iss = mappa.state()["issues"][i]
    f = iss["fact"]
    assert f["act"] == "held" and f["value"] == "1??" and f["printed"] == "?"
    assert f["digits"] == [{"at": 0, "char": "1", "status": "settled", "by": ["e1"]},
                           {"at": 1, "char": "?", "status": "held", "can": "789"},
                           {"at": 2, "char": "?", "status": "held", "can": "0123456789"}]
    assert f["evidence"][0]["kind"] == "relation" and f["evidence"][0]["id"] == "e1"
    assert iss["decision"].startswith("held 1?? (1 digit settled, 2 held): r002 + r003[-1] + r004[-1] = 194")
    assert len(iss["decision"]) < 140
    # r004 '?.38?': its first digit is settled by the same relation
    j = held(mappa, "r004")
    assert run("decide", "book/p1/mappa/r004/lotacao", "--issue", j, "--use", "1.38?", "--evidence", "column-sum", "--relation", REL,
               "--decision", "last digit under a blot") == 0
    g = mappa.state()["issues"][j]["fact"]
    assert [d["status"] for d in g["digits"]] == ["settled", "sure", "sure", "held"] and g["text"] is None
    assert mappa.state()["issues"][j]["decision"] == "last digit under a blot"


def test_a_false_or_unsupported_fact_is_refused_with_what_to_do(mappa, capsys):
    i = held(mappa, "r002")
    base = ["decide", "book/p1/mappa/r002/lotacao", "--issue", i, "--evidence", "column-sum"]
    assert run(*base, "--use", "2??", "--relation", REL) != 0
    assert "leaves 1 there" in capsys.readouterr().err
    assert run(*base, "--use", "1??") != 0                                  # neither words nor fields: say what was decided
    long = ("first digit settled as 1: r016 = 194 - x - y with x, y the held last digits of r017 and r018, so 176 to 194; other digits "
            "held. shared constraint: r016 + last digit of r017 + last digit of r018 = 194")
    assert run(*base, "--use", "1??", "--decision", long) != 0
    err = capsys.readouterr().err
    assert "at most 140" in err and "--relation" in err and "--crop" in err
    assert run(*base, "--use", "1??", "--relation", "r001 + r005 = r011") != 0
    assert "does not hold" in capsys.readouterr().err
    assert mappa.state()["issues"][i].get("use") is None          # nothing written by any refused call


def test_misprint_kept_with_the_sum_off_by_its_amount(mappa):
    i = mappa.issue("r012", "lotacao", "the lines add 1.358 against 1.353", "agent", why=["sum-off"])["id"]
    assert run("confirm", "book/p1/mappa/r012/lotacao", "--issue", i, "--outcome", "misprint kept", "--why", "misprint",
               "--seen", "698", "--relation", "r012..r014 - r015 = 5", "--crop", "700:698 legible, the 9 closed",
               "--note", "the CS twin prints 693") == 0
    f = mappa.state()["issues"][i]["fact"]
    assert f["act"] == "kept" and f["value"] == "698" and "digits" not in f
    assert [e["kind"] for e in f["evidence"]] == ["relation", "crop"] and f["evidence"][1] == {"id": "e2", "kind": "crop", "dpi": 700,
                                                                                               "saw": "698 legible, the 9 closed"}
    # 'the sum is off by 4' is false: refused
    j = mappa.issue("r013", "lotacao", "?", "agent", why=["sum-off"])["id"]
    assert run("confirm", "book/p1/mappa/r013/lotacao", "--issue", j, "--seen", "410", "--relation", "r012..r014 - r015 = 4") != 0
    assert mappa.state()["issues"][j]["open"]


def test_a_doubt_between_two_readings_and_what_a_crop_showed(mappa, tmp_path):
    ff = tmp_path / "fact.json"
    ff.write_text(json.dumps({"candidates": ["139.381", "130.381"], "crop": [{"dpi": 700, "saw": "second digit open at the top: 9 or 0"}],
                              "text": "prior-year figure, no sum covers it"}))
    assert run("flag", "book/p1/mappa/r016/lotacao", "--reason", "second digit 9 or 0", "--why", "look-alike", "--fact-file", str(ff)) == 0
    iss = next(i for i in mappa.state()["issues"].values() if i["row"] == "r016")
    f = iss["fact"]
    assert f["act"] == "doubted" and f["text"] == "prior-year figure, no sum covers it"
    assert f["digits"][2] == {"at": 2, "char": "?", "status": "held", "can": "09"}
    assert {e["kind"]: e for e in f["evidence"]}["crop"]["dpi"] == 700 and {e["kind"] for e in f["evidence"]} == {"crop", "candidates"}
    # a candidate that is no reading of what the cell shows is refused
    assert run("flag", "book/p1/mappa/r016/lotacao", "--reason", "x", "--why", "look-alike", "--candidates", "139.381|1.300.381") != 0


def test_a_digit_given_where_the_print_shows_none_is_a_guess_unless_something_gives_it(mappa):
    """Judge cfee: the rule is the same with words alone and with fields, and a meanwhile value nothing settles passes as a suggestion
    with its digit marked guessed; only a crop that names the digit marks it seen."""
    i = mappa.issue("r016", "lotacao", "second digit", "agent", why=["look-alike"])["id"]
    words = ["decide", "book/p1/mappa/r016/lotacao", "--issue", i, "--use", "139.381", "--evidence", "glyph-trace"]
    assert run(*words, "--decision", "the bowl looks closed") == 0                # words alone: the digit is recorded as guessed
    f = mappa.state()["issues"][i]["fact"]
    assert f["act"] == "suggested" and f["evidence"] == [] and f["digits"][2] == {"at": 2, "char": "9", "status": "guessed"}
    assert run(*words, "--read", "vlm=139.381") == 0                              # a reader's word settles nothing either
    assert mappa.state()["issues"][i]["fact"]["digits"][2]["status"] == "guessed"
    assert run(*words, "--crop", "300:cannot make it out") == 0                   # a crop that names no digit marks none as seen
    assert mappa.state()["issues"][i]["fact"]["digits"][2]["status"] == "guessed"
    assert run(*words, "--crop", "1200:[2]=8 a closed bowl") != 0                 # a crop that saw another digit: refused
    assert run(*words, "--crop", "1200:[2]=9 the bowl of a 9, closed") == 0
    f = mappa.state()["issues"][i]["fact"]
    assert f["act"] == "seen" and f["digits"][2] == {"at": 2, "char": "9", "status": "seen", "by": ["e1"]}    # the agent's eyes (R112)
    assert mappa.state()["issues"][i]["open"]                                       # the doubt stays open for a person
    assert f["evidence"][0] == {"id": "e1", "kind": "crop", "dpi": 1200, "saw": "the bowl of a 9, closed", "digits": [{"at": 2, "char": "9"}]}
    # a relation that leaves several digits there: the one given is a guess among them, not refused
    j = held(mappa, "r002")
    assert run("decide", "book/p1/mappa/r002/lotacao", "--issue", j, "--use", "18?", "--evidence", "column-sum", "--relation", REL) == 0
    g = mappa.state()["issues"][j]["fact"]
    assert g["act"] == "suggested" and g["digits"][1] == {"at": 1, "char": "8", "status": "guessed", "can": "789"}


def test_totals_in_messages_are_grouped_as_the_book_prints_them():
    from fractions import Fraction
    from diga import numfmt
    assert facts._show(Fraction(12582), numfmt.Format(thousands=(" ",))) == "12 582"
    assert facts._show(Fraction(-7338), numfmt.Format(thousands=(".",))) == "-7.338"
    assert facts._show(Fraction(7338), numfmt.Format(thousands=(",",))) == "7,338"
    assert facts._show(Fraction(194), numfmt.Format(thousands=(" ",))) == "194"


def test_p190_a_correction_backed_by_the_sum_and_the_readers(mappa):
    assert run("fix", "book/p1/mappa/r017/lotacao", "--to", "70", "--seen", "70", "--reason", "x", "--relation", "r017 + r018 = r019") != 0
    assert run("confirm", "book/p1/mappa/r017/lotacao", "--outcome", "as printed", "--no-doubt", "--seen", "79",
               "--relation", "r017 + r018 = r019", "--read", "vlm=70", "--read", "ocr=79") == 0
    ev = [e for e in mappa.events() if e["event"] == "checked"][-1]
    assert ev["fact"]["act"] == "checked" and [e["kind"] for e in ev["fact"]["evidence"]] == ["relation", "read", "read"]


def test_the_viewer_and_the_timeline_carry_the_fields(mappa):
    i = held(mappa, "r002")
    assert run("decide", "book/p1/mappa/r002/lotacao", "--issue", i, "--use", "1??", "--evidence", "column-sum", "--relation", REL) == 0
    v = viewer.element_view("book/p1/mappa")
    d = v["doubts"]["r002|lotacao"][0]
    assert d["fact"]["digits"][0]["status"] == "settled" and d["fact"]["evidence"][0]["holds_now"] is True
    assert v["suggestions"]["r002|lotacao"]["fact"]["value"] == "1??"
    steps = timeline.steps("book/p1/mappa")["steps"]
    s = next(x for x in steps if x["kind"] == "decide")
    assert s["fact"]["evidence"][0]["reduced"] == "r002 + r003[-1] + r004[-1] = 194"
    assert "r002 + r003[-1] + r004[-1] = 194" in s["text"]
    # a cell of the relation changes: the relation is shown as no longer holding
    mappa.correct("r011", "lotacao", "4.582", "test", "x", "4.582")
    d = viewer.element_view("book/p1/mappa")["doubts"]["r002|lotacao"][0]
    assert d["fact"]["evidence"][0]["holds_now"] is False


def test_hold_and_a_decision_on_a_cell_with_no_doubt_take_the_fields(mappa):
    # hold: no words needed, the fields say it (r004 '?.38?' is already held: nothing to change but the doubt and the decision)
    assert run("hold", "book/p1/mappa/r004/lotacao", "--seen", "?.38?", "--use", "1.38?", "--why", "smudge", "--evidence", "column-sum",
               "--relation", REL) == 0
    iss = next(i for i in mappa.state()["issues"].values() if i["row"] == "r004")
    assert iss["fact"]["act"] == "held" and iss["fact"]["digits"][0]["status"] == "settled"
    assert iss["decision"].startswith("held 1.38?")
    # a decision on r003 with no doubt yet raises the cell's own doubt, its words from the fields
    assert run("decide", "book/p1/mappa/r003/lotacao", "--use", "3.67?", "--why", "smudge", "--evidence", "column-sum", "--relation", REL) == 0
    j = next(i for i in mappa.state()["issues"].values() if i["row"] == "r003")
    assert j["found_by"] == "decide" and j["reason"].startswith("held 3.67?") and j["fact"]["digits"][-1]["can"] == "0123456789"


def test_a_resettlement_may_restructure_a_settled_doubt(mappa):
    i = mappa.issue("r012", "lotacao", "lines add 1.358 against 1.353", "agent", why=["sum-off"])["id"]
    mappa.resolve(i, "misprint kept", "agent", note="Allemagne prints 698 (CS twin 693), lines add 1.358, total 1.353 both; legible at 700 "
                                                    "dpi; kept as printed; misprint kept; use printed total 1.353 — said in words")
    assert run("confirm", "book/p1/mappa/r012/lotacao", "--issue", i, "--resettle", "--outcome", "misprint kept", "--seen", "698",
               "--note", "said again as fields", "--relation", "r012..r014 - r015 = 5", "--crop", "700:698 legible") == 0
    iss = mappa.state()["issues"][i]
    assert iss["fact"]["act"] == "kept" and iss["settlements"][-1]["fact"]["evidence"][0]["expr"] == "r012..r014 - r015 = 5"


def test_accepted_units_list_their_paragraphs_for_the_refresh(mappa):
    from diga import refresh as R
    i = held(mappa, "r002")
    mappa.decide(i, "first digit settled as 1: r016 = 194 - x - y with x, y the held last digits of r017 and r018, so 176 to 194; other "
                    "digits held. shared constraint: r016 + last digit of r017 + last digit of r018 = 194", "claude subagent", use="1??")
    got = R.long_decisions("book", {1})
    assert [(d["issue"], d["row"]) for d in got] == [(i, "r002")]
    it = R.facts_items("book", {1})[0]
    assert it["kind"] == "facts" and "--relation" in it["fix"] and it["ask"] == "long-decision"
    assert "facts" in R.KINDS and R.ITEM_SINCE["facts"] == 21 <= R.CHECKLIST
    # said again as fields: off the list
    assert run("decide", "book/p1/mappa/r002/lotacao", "--issue", i, "--use", "1??", "--evidence", "column-sum", "--relation", REL) == 0
    assert R.long_decisions("book", {1}) == []


def test_a_checked_claim_joins_the_evidence_and_settles_its_digit(mappa):
    i = held(mappa, "r020")
    assert run("decide", "book/p1/mappa/r020/lotacao", "--issue", i, "--use", "120", "--evidence", "column-sum",
               "--settled-by", "sum:r022/lotacao=r020/lotacao+r021/lotacao") == 0
    f = mappa.state()["issues"][i]["fact"]
    assert f["act"] == "settled" and f["evidence"][0]["kind"] == "claim" and f["evidence"][0]["claim"]["kind"] == "sum"
    assert f["digits"][1] == {"at": 1, "char": "2", "status": "settled", "by": ["e1"]}


def test_a_blank_cell_in_a_relation_is_named(mappa):
    with pytest.raises(lib.DigaError, match="counting r011/nacionalidade as nothing"):
        facts.relation(mappa, mappa.state(), "r001 = r011/nacionalidade", ("r001", "lotacao"))


def test_a_fix_relation_says_it_used_the_proposed_figure_and_what_the_stored_one_gives(library, tmp_path, capsys):
    # Indisch 1940 pdf 363 t269a r011 (run 20261123T154523-XII-1-b): notes counted by denomination against the value in 1000 gld;
    # `fix r011/200_g --to "73 080" --expect "78 080" --relation …` was refused "with the cells as stored", though it counted 73 080
    denoms = [1000, 500, 300, 200, 100, 50, 40, 30, 25, 20, 10, 5]
    counts = ["31 635", "28 625", "6 710", "78 080", "616 652", "293 021", "297 254", "388 188", "1 389 840", "138 652", "4 819 155",
              "6 460 977"]
    csv = tmp_path / "t269a.csv"
    csv.write_text("jaar," + ",".join(f"g{d}" for d in denoms) + ",waarde\n1930," + ",".join(f'"{c}"' for c in counts) + ',"280 444"\n')
    assert run("import", "book/p1/t269a", str(csv), "--method", "typed by hand") == 0
    rel = " + ".join(f"{d}*r001/g{d}" for d in denoms) + " = 1000*r001/waarde"
    capsys.readouterr()
    assert run("fix", "book/p1/t269a/r001/g200", "--to", "73 080", "--seen", "73 080", "--reason", "crop", "--expect", "78 080",
               "--relation", rel) != 0
    err = capsys.readouterr().err
    assert "r001/g200 as proposed ('73 080'; stored '78 080') and the other cells as stored" in err
    assert "left side is 280.444.025 and the right side 280.444.000 (left - right = 25)" in err
    assert "with the stored figure it is 281.444.025 and 280.444.000 (left - right = 1.000.025)" in err
    assert "the rule: a relation is checked over the cells as they will stand" in err
    assert "next: a sum that is off is a relation too" in err and "= 1000*r001/waarde + 25\"" in err
    assert "next: or look again at the cells it takes: dig-a crossread book/p1/t269a/r001/g200 r001/g1000" in err
    assert Element(lib.Ref.parse("book/p1/t269a")).state()["rows"]["r001"]["g200"] == "78 080"       # nothing written
    # the relation as it said, off by 25, is taken
    assert run("fix", "book/p1/t269a/r001/g200", "--to", "73 080", "--seen", "73 080", "--reason", "crop", "--expect", "78 080",
               "--relation", rel + " + 25") == 0
    # without a proposed figure (decide, confirm) the message still says "as stored"
    with pytest.raises(lib.DigaError, match="does not hold with the cells as stored"):
        facts.relation(Element(lib.Ref.parse("book/p1/t269a")), Element(lib.Ref.parse("book/p1/t269a")).state(), "r001/g5 = r001/g10")


def test_c006_two_coupled_slips_and_their_total_in_one_fix(library, tmp_path):
    """tdc-fr-1867-1876-p1 c006: two cells misread together (a digit carried from one to the other) and the total they break: each fix
    alone breaks the sum, so `fix --relation` refused the first; `--with` corrects both in one look, the relation checked with both in
    place, and records the fact on each."""
    csv = tmp_path / "t.csv"
    csv.write_text("lieu,q\nA,12\nB,18\nTotal,30\n")
    assert run("import", "book/p1/tc", str(csv), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/tc"))
    el.correct("r001", "q", "17", "agent", "test: the slip", None)
    el.correct("r002", "q", "23", "agent", "test: the slip", None)          # 17 + 23 = 40, the total reads 30
    assert run("fix", "book/p1/tc/r001/q", "--to", "12", "--seen", "12", "--reason", "misread", "--relation", "r001 + r002 = r003") != 0
    assert run("fix", "book/p1/tc/r001/q", "--to", "12", "--seen", "12 and 19", "--reason", "misread", "--relation", "r001 + r002 = r003",
               "--with", "r002/q=19") != 0                                 # 12 + 19 is not 30: refused
    assert el.state()["rows"]["r001"]["q"] == "17" and el.state()["rows"]["r002"]["q"] == "23"          # nothing written
    # c027: --seen is the named cell's; each other cell of the look says what is printed there
    assert run("fix", "book/p1/tc/r001/q", "--to", "12", "--seen", "12", "--reason", "misread", "--relation", "r001 + r002 = r003",
               "--with", "r002/q=18") != 0
    assert run("fix", "book/p1/tc/r001/q", "--to", "12", "--seen", "12", "--reason", "misread", "--relation", "r001 + r002 = r003",
               "--with", "r002/q=18", "--seen-with", "r003/q=30") != 0                          # not a --with cell
    assert el.state()["rows"]["r001"]["q"] == "17"
    assert run("fix", "book/p1/tc/r001/q", "--to", "12", "--seen", "12", "--reason", "misread", "--relation", "r001 + r002 = r003",
               "--with", "r002/q=18", "--seen-with", "r002/q=18, the 8 closed") == 0
    st = el.state()
    assert st["rows"]["r001"]["q"] == "12" and st["rows"]["r002"]["q"] == "18"
    cs = [e for e in el.events() if e["event"] == "correct" and e.get("fact")]
    assert {(e["row"], e["fact"]["evidence"][0]["kind"]) for e in cs[-2:]} == {("r001", "relation"), ("r002", "relation")}
    assert {e["row"]: e["fact"]["printed"] for e in cs[-2:]} == {"r001": "12", "r002": "18, the 8 closed"}
    assert run("fix", "book/p1/tc/r001/q", "--to", "13", "--seen", "x", "--reason", "x", "--with", "r009/q=1") != 0


def test_c012_a_rounded_mean_is_a_relation_within_its_rounding(library, tmp_path):
    """tdc-fr-1867-1876-p1 c012: a printed decade mean is the years' sum over the years, rounded (half-up on 32 of 57 lines measured);
    a relation had to close exactly, so 10 x mean never equalled the sum and the mean could not be recorded as what backs it.
    '±N' says how far the sides may be apart; it backs a given value, never finds one."""
    csv = tmp_path / "m.csv"
    csv.write_text("pays,y1,y2,y3,moy\nBelgique,10,11,12,11\nItalie,10,10,11,10\n")       # 31/3 = 10.33 -> 10
    assert run("import", "book/p1/tm", str(csv), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/tm"))
    st = el.state()
    with pytest.raises(lib.DigaError):
        facts.relation(el, st, "r002/y1 + r002/y2 + r002/y3 = 3*r002/moy", ("r002", "moy"))
    r = facts.relation(el, st, "r002/y1 + r002/y2 + r002/y3 = 3*r002/moy ±1.5", ("r002", "moy"))
    assert r["holds"] and r["within"] == 1.5 and r["expr"].endswith("±1.5")
    with pytest.raises(lib.DigaError):          # 31 vs 3 x 12 = 36: too far even so
        facts.relation(el, st, "r002/y1 + r002/y2 + r002/y3 = 3*r001/y3 ±1.5", ("r002", "moy"))
    el.correct("r002", "moy", "1?", "agent", "test: held", None)          # its held digit is tried: only 10 is within 1.5
    assert facts.relation(el, el.state(), "r002/y1 + r002/y2 + r002/y3 = 3*r002/moy ±1.5", ("r002", "moy"))["unknowns"]["r002/moy"]["values"] == ["10"]
    el.correct("r002", "moy", "?", "agent", "test: lost", None)           # a cell wholly unknown: a range, not a value
    with pytest.raises(lib.DigaError, match="does not fix"):
        facts.relation(el, el.state(), "r002/y1 + r002/y2 + r002/y3 = 3*r002/moy ±1.5", ("r002", "moy"))
    assert run("confirm", "book/p1/tm/r001/moy", "--outcome", "as printed", "--no-doubt", "--seen", "11",
               "--relation", "r001/y1 + r001/y2 + r001/y3 = 3*r001/moy ±1.5") == 0
