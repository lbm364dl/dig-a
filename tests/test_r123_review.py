"""R123 (a reviewer's feedback on the viewer, relayed by the maintainer) and the R122 follow-ups of judge 20261124T145103-judge-cfaa.

R123.4 a reviewer's answer can be marked low confidence: recorded with it, shown wherever it is, and it settles nothing (the reviewer's
       value is a candidate, not evidence). Real case: tabgencom-fr-1928-p1 p90/exp r034 cs_val printed `1.3?0`, which reviewer justin
       took as 1.300 online (sure; R122): the same take, not sure, leaves the doubt open.
R123.5 every open doubt is weighed (how much the figure could change), so lists put the gravest first.
R123.2 a printed line the page's coverage says no part holds can be answered by a reviewer by its key; and a region from an earlier
       reading of a piece of a table no longer bounds the rest of it (tabgencom-fr-1928-p1 pdf 71 imp r002 'Céréales … y compris le
       malt.', its label's box cut short, the OCR running 'le malt.' into 'Qˡ mét.').
R122 follow-ups (mappas-brasil-1841-42 p9/resumo r005 total: a take by the anonymous local default "viewer", and a checked sum on the
       same cell): the status names an unnamed reviewer, the checked claim first, both; `hold --use OTHER` is refused before it writes.
"""
import json

import pytest

from diga import cli, coverage, lib, online, settles, viewer, weight
from diga.element import Element, with_restored
from tests.test_coverage import _store_words
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_online_settle import _el, _settle
from tests.test_reviewer_restores import TAKES, restored, table  # noqa: F401  (the fixture)


def _take(el, **kw):
    return viewer.settle_cell("book", {"ref": "book/p1/exp", "row": "r001", "col": "cs_val", **kw})


# ---- R123.4: low confidence --------------------------------------------------------------------------------------------

def test_a_low_confidence_take_is_a_candidate_not_evidence(table, capsys, tmp_path):
    el, iid = table
    res = _take(el, action="use", value="1.300", by="reviewer justin", confidence="low")
    assert res["low"] and res["open"] == [iid]
    ev = [e for e in el.events() if e["event"] == "decide"][-1]
    assert ev["confidence"] == "low" and not ev.get("settles") and ev["use"] == "1.300" and ev["by"] == "reviewer justin"
    st = el.state()
    assert st["issues"][iid]["open"] and st["issues"][iid]["confidence"] == "low" and not st["issues"][iid].get("settles")
    assert ("r001", "cs_val") not in restored(el) and st["rows"]["r001"]["cs_val"] == "1.3?0"
    # still asked: not "taken by a person", not accepted
    att = viewer.attention("book", 1, with_comments=False)
    e = next(e for e in att["entries"] if e.get("id") == iid)
    assert not e.get("done") and e["confidence"] == "low" and e["candidate"] == "1.300" and e["low_by"] == "reviewer justin"
    assert not [x for x in att["decided"] if x.get("id") == iid]
    v = viewer.element_view("book/p1/exp")
    assert "r001|cs_val" not in v["restored"]
    it = next(x for x in viewer.element_review(el) if x.get("id") == iid)
    assert it["kind"] == "doubt" and it["confidence"] == "low"
    # the agent's views and the export say it
    capsys.readouterr()
    assert cli.main(["issues", "book/p1"]) == 0
    out = capsys.readouterr().out
    assert " open " in out and "[low confidence: a candidate, not evidence]" in out
    assert cli.main(["show", "book/p1/exp"]) == 0
    assert "# low confidence (1: r001/cs_val 1.300 by reviewer justin)" in capsys.readouterr().out
    x = tmp_path / "x.csv"
    assert cli.main(["export", "book/p1/exp", "--out", str(x)]) == 0
    assert "a reviewer's low-confidence reading, reviewer justin: a candidate, not evidence" in (tmp_path / "x.csv.status.csv").read_text()
    # a sure take afterwards restores it (R122)
    _take(el, action="use", value="1.300", by="reviewer justin")
    assert restored(el)[("r001", "cs_val")]["use"] == "1.300" and el.state()["issues"][iid].get("confidence") is None


def test_a_take_written_low_is_never_read_as_a_persons_reading(table):
    """The read rule for takes recorded before R122 (their decision's words) leaves a low-confidence one alone."""
    el, iid = table
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"], confidence="low")
    assert ("r001", "cs_val") not in restored(el)


def test_a_low_confidence_fix_is_written_and_the_cell_stays_doubted(table):
    el, iid = table
    res = viewer.settle_cell("book", {"ref": "book/p1/exp", "row": "r002", "col": "cs_val", "action": "fix", "value": "559",
                                      "by": "reviewer anna", "confidence": "low"})
    assert res["low"] and res["before"] == "554" and res["value"] == "559"
    st = el.state()
    assert st["rows"]["r002"]["cs_val"] == "559"
    fix = [e for e in el.events() if e["event"] == "correct"][-1]
    assert fix["confidence"] == "low" and fix["seen"] is None
    doubt = st["issues"][res["open"][0]]
    assert doubt["open"] and doubt["found_by"] == "person" and doubt["confidence"] == "low" and doubt["detail"]["held_before"] == "554"
    # not counted as checked against the print
    att = viewer.attention("book", 1, with_comments=False)
    assert not [x for x in att["decided"] if x.get("kind") == "figure" and x.get("row") == "r002"]
    assert [x for x in att["entries"] if x.get("row") == "r002" and x.get("confidence") == "low"]


def test_a_low_confidence_as_printed_leaves_the_doubt_open(table):
    el, iid = table
    viewer.settle_cell("book", {"ref": "book/p1/exp", "row": "r002", "col": "cs_qty", "action": "as_printed", "value": "24",
                                "by": "reviewer anna", "confidence": "low"})
    iss = [i for i in el.state()["issues"].values() if i.get("row") == "r002" and i.get("col") == "cs_qty"]
    assert len(iss) == 1 and iss[0]["open"] and iss[0]["confidence"] == "low"
    with pytest.raises(viewer.Bad, match="confidence"):
        _take(el, action="use", value="1.300", confidence="high")


def test_an_online_low_confidence_take_comes_in_open(library, tmp_path):
    el = _el()
    el.correct("r002", "maize", "2?0", "an agent", "middle digit damaged", seen="2?0")
    iid = el.issue("r002", "maize", "middle digit damaged", "test")["id"]
    el.decide(iid, "the column total suggests 200, unverified", "test", use="200")
    nc = tmp_path / "nc"
    _settle(nc, "20261124T190359000Z-anna-eeeeee.json", row="r002", col="maize", action="use", value="200", held="2?0", issues=[iid],
            confidence="low")
    _settle(nc, "20261124T190400000Z-anna-ffffff.json", row="r001", col="rice", action="as_printed", value="30", held="30", issues=[],
            confidence="sure")
    assert run("reviews", "pull", "--from", str(nc)) == 0
    st = _el().state()
    assert st["issues"][iid]["open"] and st["issues"][iid]["confidence"] == "low" and ("r002", "maize") not in with_restored(st, _el())["restored"]
    led = {r["file"]: r for r in online.ledger("book")}
    assert led["20261124T190359000Z-anna-eeeeee.json"]["settle"]["confidence"] == "low"
    assert "confidence" in json.dumps(led["20261124T190400000Z-anna-ffffff.json"]["became"])     # refused: 'low', or none


# ---- R123.5: how much a doubt matters ------------------------------------------------------------------------------------

def _w(rows, cell, **i):
    st = {"rows": rows, "kind": "text", "issues": {}}
    ctx = {"fmt": __import__("diga").numfmt.coerce(None), "scale": {}, "roles": {}}
    for cs in rows.values():
        for c, v in cs.items():
            x = weight._n(v.replace("?", "0"), ctx["fmt"])
            if x is not None:
                ctx["scale"][c] = max(ctx["scale"].get(c, 0), abs(x))
    return weight.weigh(st, {"row": cell[0], "col": cell[1], **i}, ctx)


def test_a_lost_first_digit_weighs_more_than_a_last_digit_of_a_large_total():
    rows = {"r1": {"label": "Céréales", "v": "?58"}, "r2": {"label": "Total", "v": "534.00?"}, "r3": {"label": "Fèves", "v": "1200"}}
    first, last = _w(rows, ("r1", "v")), _w(rows, ("r2", "v"))
    assert first["weight"] > 0.6 > 0.3 > last["weight"]
    assert first["why"] == "could change the value by up to 900 of 958 (its column reaches 534 000)"
    assert last["why"] == "could change the value by up to 9 of 534 009"
    assert _w(rows, ("r1", "label"))["weight"] == weight.LABEL          # a label: low
    # a sum off by a tiny share of its total (a source's own small misprint) weighs little
    gap = _w({**rows, "r2": {"label": "Total", "v": "534.000"}}, ("r2", "v"), detail={"printed": 534000, "sum": 533998})
    assert gap["weight"] < 0.3 and gap["why"].startswith("a sum off by 2 of 534 000")
    # a value the doubt names that fits the print (the OCR's other reading) measures it; one of another size does not
    assert _w(rows, ("r3", "v"), reason="OCR reads 1700")["why"].startswith("could change the value by up to 500")
    assert "no other reading" in _w(rows, ("r3", "v"), use="534000")["why"]


def test_issues_by_weight_puts_the_gravest_first_and_keeps_the_lines(table, capsys):
    el, iid = table
    big = el.issue("r002", "cs_val", "first digit lost", "agent", found_by="reader")["id"]
    el.correct("r002", "cs_val", "?54", "agent", "first digit lost", seen="?54")
    capsys.readouterr()
    assert cli.main(["issues", "book/p1", "--by-weight"]) == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if " open " in l and l.startswith("i")]
    assert [l.split()[0] for l in lines] == [big, iid]
    assert "[weight " in lines[0] and "could change the value by up to 900 of 954" in lines[0]
    v = viewer.attention("book", 1, with_comments=False)
    ws = {e["id"]: e["weight"] for e in v["entries"] if e.get("kind") == "doubt"}
    assert ws[big] > ws[iid] and all(isinstance(e.get("weight_why"), str) for e in v["entries"] if e.get("kind") == "doubt")


# ---- R122 follow-ups (judge cfaa) ------------------------------------------------------------------------------------

def test_an_unnamed_reviewer_and_both_kinds_of_evidence_are_named(table, tmp_path):
    """mappas-brasil-1841-42 p9/resumo r005 total: a take by "viewer" (2026-11-17) and, later, a sum that closes on the same value."""
    el, iid = table
    el.decide(iid, TAKES, "viewer", use="1.300", evidence=["close-look"])
    from test_reviewer_restores import _printed_again
    el.decide(iid, "the same is printed in the recapitulation", "agent", use="1.300",
              settles=[settles.check(el, el.state(), "r001", "cs_val", "1.300", _printed_again())])
    cl = restored(el)[("r001", "cs_val")]["settles"]
    assert [s["kind"] for s in cl] == ["same", "person"]
    assert "read at the print by a person (an unnamed reviewer" in settles.say(cl[1])
    out = tmp_path / "x.csv"
    assert cli.main(["export", "book/p1/exp", "--out", str(out)]) == 0
    assert "restored from evidence dig-a checked and by a person who read the print" in (tmp_path / "x.csv.status.csv").read_text()
    p = viewer.element_view("book/p1/exp")["restored"]["r001|cs_val"]["person"]
    assert p["who"] == "an unnamed reviewer" and p["checked_too"] is True


def test_hold_use_other_on_a_persons_reading_is_refused_before_writing(table):
    el, iid = table
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"])
    n = len(el.events())
    assert cli.main(["hold", "book/p1/exp/r001/cs_val", "--to", "1.??0", "--use", "1.390", "--decision", "the sum wants 1.390",
                     "--why", "faint", "--evidence", "column-sum", "--seen", "1.3?0"]) == 1
    assert len(el.events()) == n


# ---- R123.2: a printed line no part holds ---------------------------------------------------------------------------------

def _p71(tmp_path, monkeypatch):
    """pdf 71 imp r002 as on the page: the label's box ends at 'compris'; the OCR reads 'fe' and 'malt..Qmet.' after it, the second
    running into the unit cell 'Qˡ mét.'; the table's region is that of an earlier reading of a piece of it (y 580-960)."""
    _store_words("book", 1, [["Cereales", 32, 227, 65, 233, .82], ["compris", 161, 228, 194, 232, .82], ["fe", 198, 228, 205, 232, .82],
                             ["malt..Qmet.", 209, 226, 266, 233, .82], ["309.990", 278, 226, 308, 231, .99]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    f = tmp_path / "imp.csv"
    f.write_text('label,c01,c02\n"Céréales y compris le malt.","Qˡ mét.","309.990"\n')
    assert run("import", "book/p1/imp", str(f), "--method", "typed by hand") == 0
    for c, b in (("label", (32, 226.8, 193.7, 232.6)), ("c01", (240.3, 221.3, 265.3, 235.4)), ("c02", (278, 225.8, 308, 231))):
        assert run("pin", f"book/p1/imp/r001/{c}", "--box", *map(str, b)) == 0
    real = coverage._region
    monkeypatch.setattr(coverage, "_region", lambda el, st: [0.0, 580.0, 500.0, 960.0] if el.ref.element == "imp" else real(el, st))


def test_a_region_read_from_a_piece_does_not_bound_the_rest_of_the_table(library, tmp_path, monkeypatch):
    _p71(tmp_path, monkeypatch)
    r = coverage.page("book", 1)
    assert coverage.refused(r) == []
    assert [t["by"] for t in r["text_only"]] == ["book/p1/imp/r001/label"]


def test_a_reviewer_answers_a_printed_line_by_its_key(library, tmp_path, monkeypatch):
    _store_words("book", 1, [["Printed", 100, 600, 200, 610, .95], ["heading", 210, 600, 300, 610, .95]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    with pytest.raises(viewer.Bad, match="answer"):
        viewer.settle_cell("book", {"page": 1, "line": key, "answer": "maybe"})
    res = viewer.settle_cell("book", {"page": 1, "line": key, "answer": "not_table", "by": "reviewer anna", "text": "a running head"})
    assert res == {"ok": True, "line": key, "answer": "not_table"}
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert stand == [] and done[0][1]["by"] == "reviewer anna" and done[0][1]["person"] == "not_table"
    assert not [e for e in viewer.attention("book", 1, with_comments=False)["entries"] if e["kind"] == "line"]
    with pytest.raises(viewer.Bad, match="no printed line"):          # answered: nothing waits under that key
        viewer.settle_cell("book", {"page": 1, "line": key, "answer": "held"})


def test_an_online_answer_to_a_printed_line_comes_in(library, tmp_path):
    from tests.test_online import _review
    _store_words("book", 1, [["Printed", 100, 600, 200, 610, .95], ["heading", 210, 600, 300, 610, .95]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    nc = tmp_path / "nc"
    _review(nc, "20261124T200000000Z-anna-gggggg.json", kind="settle", user="anna", page=1, line=key, answer="held", wid="w-gggggg")
    assert run("reviews", "pull", "--from", str(nc)) == 0
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert stand == [] and done[0][1]["by"] == "reviewer anna" and done[0][1]["person"] == "held"
