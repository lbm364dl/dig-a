"""A held cell restored by a checked claim (R82) stays restored when dig-a check finds the sum holding: it holds with the value to
use, not with the print (censo-ejidal-mx-1935 p82/t01: decide, check 'closes now', decide again, and the cell back to a person).
A doubt closed that way before stays open in the state (a read rule); decide --settled-by raises the cell's own doubt."""
import json

import pytest

from diga import cli, lib, viewer
from diga.element import Element, with_restored

CSV = "region,a,b,total\nBantam,1?0,30,150\nBatavia,200,40,240\nTotal,320,70,390\n"
CLAIM = "sum:r003/a=r001/a+r002/a"


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text(CSV, encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    return Element(lib.Ref.parse("book/p1/t"))


def restore(el, i, use="120", claim=CLAIM):
    return cli.main(["decide", "book/p1/t/r001/a", "--issue", i, "--decision", "the column total settles it", "--use", use,
                     "--settled-by", claim, "--why", "smudge", "--evidence", "column-sum"])


def restored(el):
    st = el.state()
    return with_restored(st, el)["restored"]


def closes_now(el):
    return [e for e in el.events() if e["event"] == "resolve" and e.get("outcome") == "closes now"]


def held_listed(el):
    """The cells the page's list gives a person as 'held' (viewer.attention's HELD loop)."""
    return [e for e in viewer.attention("book", 1, with_comments=False)["entries"] if e.get("kind") == "held"]


def test_check_keeps_a_check_sum_doubt_that_restores_its_cell(table):
    el = table
    i = el.issue("r001", "a", "the column does not add up", "test", found_by="check:sum")["id"]
    assert restore(el, i) == 0
    for _ in range(2):
        assert cli.main(["check", "book/p1/t"]) == 0
        assert not closes_now(el)
        assert el.state()["issues"][i]["open"]
        assert restored(el)[("r001", "a")]["use"] == "120"
    assert not held_listed(el)


def test_a_doubt_closed_that_way_before_counts_as_restored(table):
    """The old check wrote 'closes now' on such a doubt: the state keeps it open (no event is written), so it is restored again."""
    el = table
    i = el.issue("r001", "a", "the column does not add up", "test", found_by="check:sum")["id"]
    assert restore(el, i) == 0
    el.resolve(i, "closes now", "test", note="the arithmetic that raised this holds")       # what the check did before
    iss = el.state()["issues"][i]
    assert iss["open"] and iss["check_closed"] and "outcome" not in iss
    assert restored(el)[("r001", "a")]["use"] == "120"
    assert not held_listed(el)
    shown = viewer.element_view("book/p1/t")
    assert "r001|a" in shown["restored"] and "r001|a" not in shown["held"]
    assert restore(el, i, use="120") == 0          # a later decision lands on the open doubt
    assert el.state()["issues"][i]["open"]


def test_a_claim_that_stops_holding_sends_the_cell_back_to_a_person(table):
    el = table
    i = el.issue("r001", "a", "the column does not add up", "test", found_by="check:sum")["id"]
    assert restore(el, i) == 0
    assert cli.main(["fix", "book/p1/t/r002/a", "--to", "210", "--seen", "210", "--reason", "misread"]) == 0
    assert not restored(el)
    assert cli.main(["check", "book/p1/t"]) == 0
    assert el.state()["issues"][i]["open"] and not closes_now(el)
    att = viewer.attention("book", 1, with_comments=False)["entries"]
    mine = [e for e in att if e.get("row") == "r001" and e.get("col") == "a"]
    assert mine and not any(e.get("restored") for e in mine)


def test_a_doubt_still_closes_when_the_print_adds_up_by_itself(table):
    el = table
    i = el.issue("r002", "a", "the column does not add up", "test", found_by="check:sum")["id"]
    j = el.issue("r002", "b", "the column does not add up", "test", found_by="check:sum")["id"]
    el.decide(j, "as printed", "test", use="40", settles=[{"kind": "sum"}])      # the value to use is the printed one
    assert cli.main(["check", "book/p1/t"]) == 0
    st = el.state()
    assert st["issues"][i]["outcome"] == "closes now" and st["issues"][j]["outcome"] == "closes now"


def test_decide_settled_by_raises_the_cells_own_doubt_when_only_its_row_has_one(table, capsys):
    el = table
    el.issue("r001", None, "this line has fewer filled cells than its block", "test", found_by="check:shape")
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "the column total settles it", "--use", "120", "--settled-by", CLAIM,
                     "--why", "smudge", "--evidence", "column-sum"]) == 0
    assert "raised by this decision" in capsys.readouterr().out
    st = el.state()
    own = [x for x in st["issues"].values() if x.get("row") == "r001" and x.get("col") == "a"]
    assert len(own) == 1 and own[0]["found_by"] == "decide" and own[0]["open"]
    assert "sum of 2 printed cells" in own[0]["reason"] and own[0]["use"] == "120" and own[0]["settles"]
    assert restored(el)[("r001", "a")]["issue"] == own[0]["id"]
    row = [x for x in st["issues"].values() if x.get("row") == "r001" and x.get("col") is None]
    assert row[0]["open"] and row[0].get("use") is None          # the line's doubt is not decided by it


def test_decide_settled_by_on_a_cell_with_no_doubt_raises_it_and_writes_nothing_when_the_claim_fails(table):
    el = table
    n = len(el.events())
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "x", "--use", "130", "--settled-by", CLAIM,
                     "--why", "smudge", "--evidence", "column-sum"]) != 0
    assert len(el.events()) == n
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "x", "--use", "120", "--settled-by", CLAIM]) != 0     # no --why
    assert len(el.events()) == n
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "the column total settles it", "--use", "120", "--settled-by", CLAIM,
                     "--why", "smudge", "--evidence", "column-sum"]) == 0
    assert restored(el)[("r001", "a")]["use"] == "120"
    assert [json.dumps(e) for e in el.events() if e["event"] == "issue" and e["found_by"] == "decide"]


def test_the_viewers_recheck_after_a_correction_keeps_a_restoring_doubt(table):
    """viewer._sums_after closes the sum doubts a correction closes, as dig-a check does; a doubt restoring its held cell stays."""
    el = table
    i = el.issue("r001", "a", "the column does not add up", "test", found_by="check:sum")["id"]
    j = el.issue("r002", "b", "the line does not add up", "test", found_by="check:sum")["id"]        # the print adds up there
    assert restore(el, i) == 0
    out = viewer._sums_after(el, "test")
    assert [x["id"] for x in out["closed"]] == [j]
    st = el.state()
    assert st["issues"][i]["open"] and not st["issues"][j]["open"]
    assert restored(el)[("r001", "a")]["use"] == "120"


def test_identity_flag_rerun_keeps_a_restoring_doubt(table):
    el = table
    i = el.issue("r001", "a", "'total = a + b' fails here", "test", found_by="identity:total = a + b")["id"]
    assert restore(el, i) == 0
    assert cli.main(["identity", "book/p1/t", "total = a + b", "--flag"]) in (0, 1)
    assert el.state()["issues"][i]["open"] and not closes_now(el)
    assert restored(el)[("r001", "a")]["use"] == "120"


def test_decide_with_a_cell_that_cannot_take_a_doubt_writes_nothing(tmp_path, monkeypatch):
    """Two held cells restored together (--with): when the second had a doubt raised by a decision and settled as it stands,
    no doubt is raised on either and nothing is decided."""
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text("region,a,b,total\nBantam,12?,30,150\nBatavia,?00,40,240\nTotal,320,70,390\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/t"))
    k = el.issue("r002", "a", "x", "test", found_by="decide")["id"]
    el.resolve(k, "not an error", "test", seen="?00")
    n = len(el.events())
    args = ["decide", "book/p1/t/r001/a", "--decision", "the column total settles both", "--use", "120",
            "--settled-by", CLAIM, "--with", "r002/a=200", "--why", "smudge", "--evidence", "column-sum"]
    assert cli.main(args) != 0
    assert len(el.events()) == n
    el.issue("r002", "a", "the first digit is not printed", "test", found_by="look")         # a doubt of its own: decided together
    assert cli.main(args) == 0
    res = restored(el)
    assert res[("r001", "a")]["use"] == "120" and res[("r002", "a")]["use"] == "200"
