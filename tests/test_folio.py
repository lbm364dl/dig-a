"""The whole loop on a small made-up page: no model is called."""
import csv

import pymupdf
import pytest

from folio import cli, lib
from folio.element import Element


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(["Table 7 Production of maize", "Bantam 120 30", "Batavia 200 45", "West-Java 320 75"] + ["filler words here"] * 8):
        page.insert_text((72, 100 + 20 * i), line)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    table = tmp_path / "t7.csv"   # an extraction that misread 200 as 260
    table.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,45,8\nWest-Java,320,75,15\n")
    assert cli.main(["import", "book/p1/t7", str(table), "--method", "typed by hand"]) == 0
    return tmp_path


def run(*argv):
    return cli.main(list(argv))


def test_find_and_lazy_text(library, capsys):
    run("find", "book", "maize")
    assert "book/p1" in capsys.readouterr().out
    assert not Element(lib.Ref.parse("book/p1/text")).exists()
    run("text", "book/p1")
    assert Element(lib.Ref.parse("book/p1/text")).state()["rows"]["l001"]["text"].startswith("Table 7")


def test_check_flags_then_fix_and_trace(library, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("check", "book/p1/t7")
    issue = el.open_issues()[0]
    assert (issue["row"], issue["col"], issue["found_by"]) == ("r003", "maize", "check:sum")
    assert run("fix", "book/p1/t7/r002/maize", "--to", "200", "--expect", "999", "--seen", "200", "--reason", "x") == 1  # stale
    assert run("fix", "book/p1/t7/r002/maize", "--to", "200", "--expect", "260", "--seen", "200", "--reason", "misread") == 0
    st = el.state()
    assert st["version"] == 2 and st["rows"]["r002"]["maize"] == "200"
    assert el.state(1)["rows"]["r002"]["maize"] == "260"          # the past is still there
    assert (el.dir / [e for e in el.events() if e["event"] == "correct"][0]["evidence"]["crop"]).exists()
    run("check", "book/p1/t7")
    assert not el.open_issues()
    capsys.readouterr()
    run("trace", "book/p1/t7@1/r002/maize")
    out = capsys.readouterr().out
    assert "CHANGED: was '260' at v1" in out and "typed by hand" in out


def test_export_goes_stale(library, tmp_path):
    out = tmp_path / "t7_out.csv"
    run("export", "book/p1/t7", "--out", str(out))
    assert next(csv.DictReader(open(out)))["_ref"] == "book/p1/t7@1/r001"
    with pytest.raises(SystemExit) as e:
        run("stale", str(out))
    assert e.value.code == 0
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "misread")
    with pytest.raises(SystemExit) as e:
        run("stale", str(out))
    assert e.value.code == 1


def test_second_reading_raises_doubts_and_corrections_survive_adoption(library, tmp_path):
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "misread")
    other = tmp_path / "other.csv"   # agrees on maize now, disagrees on rice; misreads maize again
    other.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,48,8\nWest-Java,320,75,15\n")
    run("import", "book/p1/t7", str(other), "--method", "another typist")
    doubted = {(i["row"], i["col"]) for i in el.open_issues()}
    assert doubted == {("r002", "maize"), ("r002", "rice")}
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    run("adopt", "book/p1/t7", rid, "--reason", "test", "--carry")
    st = el.state()
    assert st["rows"]["r002"]["maize"] == "200" and st["rows"]["r002"]["rice"] == "48"


def test_a_settled_doubt_is_not_raised_again(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("check", "book/p1/t7")
    run("confirm", "book/p1/t7/r003/maize", "--seen", "320", "--outcome", "misprint kept")
    run("check", "book/p1/t7")
    assert not el.open_issues()


def test_blank_against_printed_dots_is_a_difference(library, tmp_path):
    el = Element(lib.Ref.parse("book/p1/t7"))
    other = tmp_path / "dots.csv"
    other.write_text("region,maize,rice,cassava\nBantam,120,...,7\nBatavia,260,45,8\nWest-Java,320,75,15\n")
    run("import", "book/p1/t7", str(other), "--method", "typist who keeps the dots")
    assert ("r001", "rice") in {(i["row"], i["col"]) for i in el.open_issues()}


def test_amend_applies_an_edited_csv(library, tmp_path, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    capsys.readouterr()
    run("show", "book/p1/t7", "--csv")
    edited = tmp_path / "edited.csv"
    edited.write_text(capsys.readouterr().out.replace("Batavia,260", "Batavia,200").replace("Bantam,120,30", "Bantam,120,31"))
    assert run("amend", "book/p1/t7", str(edited), "--seen", "Batavia 200; Bantam 31", "--reason", "one look") == 0
    st = el.state()
    assert (st["rows"]["r002"]["maize"], st["rows"]["r001"]["rice"], st["version"]) == ("200", "31", 3)


def test_what_is_printed_and_what_to_do_are_separate_questions(library):
    from folio import review
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("check", "book/p1/t7")
    run("decide", "book/p1/t7/r003/maize", "--decision", "use the sum", "--use", "380")
    assert "use the sum" in review.page(["book"])
    # a person says what is printed: the doubt closes, the suggestion stands and still awaits review
    assert review.settle({"ref": "book/p1/t7/r003/maize", "action": "printed_ok"}, "a person") == "recorded: printed as recorded"
    st = el.state()
    assert not el.open_issues() and el.events()[-1]["by"] == "a person"
    assert st["suggestions"][("r003", "maize")]["value"] == "380" and st["suggestions"][("r003", "maize")]["status"] == "not reviewed"
    assert "use the sum" in review.page(["book"])
    # then answers the other question
    review.settle({"ref": "book/p1/t7/r003/maize", "action": "accept"}, "a person")
    assert el.state()["suggestions"][("r003", "maize")]["status"] == "accepted by a person"
    assert "Nothing is waiting" in review.page(["book"])


def test_harness_hands_out_units_checks_them_and_forces_an_improvement_step(library, tmp_path, capsys):
    from folio import harness as H
    run("harness", "init", "book")
    capsys.readouterr()
    run("harness", "next", "book")
    assert "plan unit" in capsys.readouterr().out          # a new book starts with the survey
    assert run("harness", "done", "book", "plan", "--report", __file__) == 1   # refused: nothing surveyed
    H.path("book").write_text("""
[book]
slug = "book"
wave = 1
[plan]
status = "ready"
[method]
summary = "import by hand"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "t7"
title = "Table 7"
pages = [1]
element = "t7"
[[unit]]
id = "t8"
title = "Table 8"
pages = [1]
element = "t7"
""")
    capsys.readouterr()
    run("harness", "release", "book", "plan")
    run("harness", "next", "book")
    assert "Unit t7" in capsys.readouterr().out
    report = tmp_path / "r.txt"
    report.write_text("done\nharness: the brief does not say which element name to use")
    run("check", "book/p1/t7")                      # raises a sum doubt: the unit must not be accepted
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "x")
    run("check", "book/p1/t7")
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    assert run("harness", "next", "book") == 1       # wave of 1 done: the gate is shut
    assert run("harness", "improve", "book", "--what", "tried x", "--result", "y") == 1   # feedback on the harness, harness unchanged
    run("harness", "improve", "book", "--what", "tried x", "--result", "y", "--harness-unchanged-because", "the element name is in the unit",
        "--no-reading-trial-because", "test book")
    assert run("harness", "improve", "book", "--what", "x", "--result", "y", "--harness-unchanged-because", "z") == 1   # no reading trial named
    capsys.readouterr()
    assert run("harness", "next", "book") == 0 and "Unit t8" in capsys.readouterr().out
