"""R45: reason codes on doubts, held digits and misprints: refused when unknown, stored, served, backfilled, 'other' counted."""
import pytest

from diga import lib, reasons
from diga.element import Element
from test_diga import library, run  # noqa: F401  (the fixture)


def issues():
    return Element(lib.Ref.parse("book/p1/t7")).state()["issues"]


def test_unknown_code_is_refused_with_the_list(library, capsys):
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "odd", "--why", "smudgy") == 1
    err = capsys.readouterr().err
    assert "unknown --why code smudgy" in err and "smudge (Smudge" in err and "other" in err
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "odd") == 1          # an agent's doubt needs a why
    assert "--why" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run("hold", "book/p1/t7/r002/maize", "--to", "2?0", "--seen", "2?0", "--use", "200", "--decision", "x", "--why", "faint")
    assert "missing: --evidence" in capsys.readouterr().err                            # a held digit says what --use rests on
    assert not issues()                                                       # nothing was written by the refused calls
    with pytest.raises(lib.DigaError):
        reasons.parse("evidence", "row-identity,nope")


def test_codes_are_stored_joined_and_checks_code_themselves(library):
    assert run("check", "book/p1/t7") == 0
    assert run("hold", "book/p1/t7/r002/rice", "--to", "4?", "--seen", "4?", "--use", "45", "--decision", "last digit in the gutter",
               "--why", "binding", "--evidence", "column-sum,close-look", "--expect", "45") == 0
    i = next(i for i in issues().values() if i.get("col") == "rice")
    assert i["why"] == ["binding"] and i["evidence"] == ["column-sum", "close-look"]
    ev = [e for e in Element(lib.Ref.parse("book/p1/t7")).events() if e["event"] in ("issue", "decide") and e.get("issue", e.get("id")) == i["id"]]
    assert len(ev) == 2 and all(e["why"] == ["binding"] for e in ev)          # stored in the issue and the decide events
    s = next(i for i in issues().values() if i["found_by"] == "check:sum")
    assert s["why"] == ["sum-off"]                                             # a check's doubt carries its code by itself
    assert run("confirm", "book/p1/t7", "--issue", s["id"], "--seen", "320", "--outcome", "misprint kept", "--evidence", "row-identity") == 0
    s = issues()[s["id"]]
    assert s["why"] == ["sum-off"] and s["evidence"] == ["row-identity"]       # the settling event's codes join the doubt's
    v = reasons.view(s)
    assert v["check"] == "sum" and [c["code"] for c in v["chips"]] == ["sum", "sum-off", "row-identity"]


def test_other_is_counted_and_recode_replaces(library, capsys):
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "a pencil mark over the figure", "--why", "other") == 0
    iid = next(iter(issues()))
    assert run("reasons", "--other") == 0
    out = capsys.readouterr().out
    assert "1 doubts coded 'other'" in out and "pencil mark" in out
    assert reasons.coverage(["book"])["book"]["doubt"]["other"] == 1
    assert run("reasons", "book/p1/t7", "--issue", iid, "--why", "other") == 1  # 'other' needs its text
    assert run("reasons", "book/p1/t7", "--issue", iid, "--why", "smudge", "--evidence", "close-look") == 0
    assert issues()[iid]["why"] == ["smudge"] and issues()[iid]["evidence"] == ["close-look"]
    assert reasons.others(["book"]) == []


@pytest.mark.parametrize("found_by, reason, decision, note, held, why, evidence", [
    ("reader", "last digit not printed in the scan; the row identity c_vp39 = t_vp39 - n - e - a - i gives 2 760 and its visible digits agree",
     None, None, True, ["not-printed"], ["row-identity", "glyph-trace"]),
    ("reader", "lead digit of the taux cut by the page edge / binding rule (450-900 dpi crop); no digit guessed, use the held form",
     None, None, True, ["binding", "edge-cut"], ["close-look", "no-support"]),
    ("check:sum", "states 126, but the sum of r007..r011 is 128 (off by -2); the slip may be here or in any line of the sum",
     None, "printed 126 (250 dpi); the five residency lines sum to 128", False, ["sum-off"], ["column-sum", "close-look"]),
    ("check:place", "the rough layer finds '93' printed about 2 lines below this row's label, unlike its neighbours: it may belong to another row",
     "not an error: label runs over two lines or the line is a total with a rule above; figure stands on the printed line (checked at 210 dpi)",
     None, False, ["false-alarm"], ["close-look"]),
    ("reader", "Pierres gemmes CS value 107.661 or 107.651; CG 107.661", "use 107.661 (equal to CG)", None, True, ["look-alike"], ["elsewhere"]),
    ("check:place", "the rough layer finds '5' printed about 3 lines above this row's label", None, None, False, ["misplaced"], []),
    ("reader", "not summed; Résultats of the previous year; 49.790 is the legible reading", None, None, True, [], []),   # nothing sure: left uncoded
])
def test_backfill_rules(found_by, reason, decision, note, held, why, evidence):
    got = reasons.classify({"found_by": found_by, "reason": reason, "decision": decision}, note, held=held)
    assert set(got["why"]) == set(why) and set(got["evidence"]) == set(evidence)


def test_backfill_records_codes_through_events(library, capsys):
    e = Element(lib.Ref.parse("book/p1/t7"))
    e.issue("r002", "maize", "last digit blurred in binding shadow", "old agent")          # written before the codes
    assert not next(iter(issues().values())).get("why")
    assert run("reasons", "book", "--backfill") == 0
    i = next(iter(issues().values()))
    assert i["why"] == ["binding", "faint"]
    last = e.events()[-1]
    assert last["event"] == "reasons" and last["source"] == reasons.BACKFILL and last.get("auto")
    assert run("reasons", "book", "--backfill") == 0                           # once only: nothing new to code
    assert sum(1 for x in e.events() if x["event"] == "reasons") == 1
