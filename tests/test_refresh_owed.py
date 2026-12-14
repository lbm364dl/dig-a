"""R64: when a rule change makes an accepted unit owe something, its refresh list names it up front, from the check hand-in runs.

tdc-fr-1867-1876-p1, 2026-12-01: "read: claims need two families of readers" made 169 settled cells in 83 accepted units lapse. Their
refresh lists said "(nothing: the unit is up to date; finish at once)"; hand-in then refused "the evidence it was settled by no
longer holds … decide it again, or leave it for a person", with no command. 18 of 83 refresh agents re-held the cell (`hold`: "already
held"), flagged it (a new doubt) or gave single digits as candidates, were refused twice and stopped. Cases:
imp-050-051 pdf 50 r039 moy_1857_1866 '171,39?' (read: claim on the table's own figure and the vision model, 4 or 1);
imp-104-107 pdf 104 r003 moy_1857_1866 '6,596,9?0' (--candidates "4|1"); imp-066-069 pdf 68 r004 moy_1867_1876, the book's check
saying how to answer a failing mean in words its refusal cut off at 200 characters."""
import re

from diga import harness as H, misfits, refresh as R
from diga.element import Element
from diga import lib

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)

CLAIM = {"kind": "read", "cell": "book/p1/t7/r003/cassava", "use": "14", "at": [1], "digit": "4",
         "families": "the table's own figure and the vision model",
         "readers": {"4": ["the vision model on the table", "the table as it was imported"]}}


def _accepted_with_a_lapsed_claim(tmp_path):
    H.path("book").write_text(HARNESS.replace("no_open_issues_without_decision = false", "no_open_issues_without_decision = true"),
                              encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.correct("r003", "cassava", "1?", "agent", "held: the print does not show every digit", "1?: last digit worn, 4 or 1")
    iid = el.issue("r003", "cassava", "held: the print does not show every digit", "agent", why=["look-alike"],
                   evidence=["glyph-trace"])["id"]
    el.decide(iid, "settled 14 (1 digit settled): read claim checked", "agent", use="14", settles=[CLAIM])
    return el, iid, rep


def _unit():
    return H.state("book")[1]["u1"]["unit"]


def test_the_refresh_list_names_what_hand_in_refuses_with_the_command_that_settles_it(library, tmp_path, clock, capsys):
    el, iid, rep = _accepted_with_a_lapsed_claim(tmp_path)
    c = R.checklist("book", _unit())
    owed = [it for it in c["items"] if it["kind"] == "handin"]
    assert [it["what"] for it in owed] == H.verify("book", _unit(), H.load("book"), fresh=True)        # one source: hand-in's own check
    assert c["items"][0]["kind"] == "handin" and owed[0]["where"] == "book/p1/t7"
    what = owed[0]["what"]
    assert f"open issue {iid} on book/p1/t7: the evidence it was settled by no longer holds" in what
    assert "read: no one digit is on record at [1] of '1?'" in what                     # why it lapsed, from the claim's own check
    assert f"dig-a decide book/p1/t7/r003/cassava --issue {iid} " in what and "--use '1?' and no claim" in what
    brief = R.brief("book", c)
    assert what in brief and "(nothing: the unit is up to date" not in brief
    assert "handin" not in {it["kind"] for b in R.book("book") for it in b["items"]}         # the book's list does not run every hand-in
    assert run("harness", "refresh", "book", "u1", "--by", "agent") == 0
    assert f"[handin] book/p1/t7: open issue {iid}" in capsys.readouterr().out
    # a flag (what several of the 18 did) opens a new doubt and leaves the lapsed claim as it is
    assert run("flag", "book/p1/t7/r003/cassava", "--why", "other", "--reason", "last digit worn, 4 or 1; for a person") == 0
    assert any(it["kind"] == "handin" and iid in it["what"] for it in R.checklist("book", _unit())["items"])
    # the command the line names is accepted, and the refresh with it
    use = re.search(r"--use ('[^']*') and no claim", what).group(1)[1:-1]
    assert run("decide", f"book/p1/t7/r003/cassava", "--issue", iid, "--decision", "worn, 4 or 1; left for a person", "--use", use) == 0
    assert not [it for it in R.checklist("book", _unit())["items"] if it["kind"] == "handin"]
    assert run("harness", "done", "book", "u1", "--refresh", "--report", str(rep), "--by", "agent") == 0


def test_candidates_given_as_digits_are_answered_with_the_whole_figures(library, tmp_path, clock, capsys):
    """imp-104-107 pdf 104 r003 '6,596,9?0' --candidates "4|1", imp-050-051 '171,39?' "4|1": refused, saying only 'not a reading'."""
    el, iid, _ = _accepted_with_a_lapsed_claim(tmp_path)
    capsys.readouterr()
    assert run("decide", "book/p1/t7/r003/cassava", "--issue", iid, "--decision", "worn", "--use", "1?", "--candidates", "4|1") == 1
    assert "each the whole figure: --candidates \"14|11\"" in capsys.readouterr().err
    assert run("decide", "book/p1/t7/r003/cassava", "--issue", iid, "--decision", "worn", "--use", "1?", "--candidates", "14|11") == 0


TDC_P68 = """p66/table: 11 decade means hold, 1 answered by what is recorded, 0 fail
  near  p66/table/r044/moy_1867_1876 printed mean 890,688 (held for r043..r044, taken over r045): its terms give 890,687: within 1
p68/table: 6 decade means hold, 3 answered by what is recorded, 1 fail
  answered p68/table/r002/moy_1867_1876 (held for r001..r002, taken over r003): its terms give 3,265,352 with the mean r002/moy_1867_1876 [i042 misprint kept, the gap its relation records (the line's own arithmetic only)]
  FAIL  p68/table/r004/moy_1867_1876 printed mean 2,814,054; nothing recorded on the block answers it. Nearest lines: r004=2,805,054 (10 x mean - sum = +90,004), r003=3,265,352 (10 x mean - sum = -4,512,975)
decade means: 49 hold, 5 answered by what is recorded, 1 fail
To answer a failing mean, run dig-a reconcile REF first; find the cell in what it leaves and record on it what the print shows (never change a figure to fit): a misprint, dig-a confirm REF --outcome 'misprint kept' --why misprint --seen … --relation 'YEARS - 10*MEANCELL = SUM_MINUS_10_MEAN' (or decide --use VALUE first); a digit that cannot be told, dig-a hold with --candidates A|B. Failing:
  FAIL  p68/table/r004/moy_1867_1876 printed mean 2,814,054; nothing recorded on the block a
"""


def test_a_book_checks_refusal_keeps_its_own_answer_whole():
    """imp-066-069: the refusal began mid-word ("EAN' (or decide --use VALUE first) …"), the check's answer (confirm 'misprint
    kept' with its relation) cut off; the agents recorded a misfit claim, which this check does not read, and stopped."""
    said = misfits.failed("tdc", ".venv/bin/python check_tdc.py 66 67 68 69", [], TDC_P68)
    assert "To answer a failing mean, run dig-a reconcile REF first" in said and "--outcome 'misprint kept'" in said
    assert said.index("To answer a failing mean") < said.rindex("FAIL  p68/table/r004") and "p66/table" not in said
    assert misfits.last_lines("x" * 900, 700) == "x" * 700
