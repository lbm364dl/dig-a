"""The whole loop on a small made-up page: no model is called."""
import argparse
import csv

import pymupdf
import pytest

from diga import cli, lib
from diga.element import Element


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(["Table 7 Production of maize", "Bantam 120 30", "Batavia 200 45", "West-Java 320 75"] + ["filler words here"] * 8):
        page.insert_text((72, 100 + 20 * i), line)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    table = tmp_path / "t7.csv"   # an extraction that misread 200 as 260
    table.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,45,8\nWest-Java,320,75,15\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t7", str(table), "--method", "typed by hand"]) == 0
    assert cli.main(["name", "book/p1/t7", "--printed", "Table 7 · Production of maize"]) == 0     # R46: harness done wants names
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
    assert next(csv.DictReader(open(out, encoding="utf-8")))["_ref"] == "book/p1/t7@1/r001"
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
    other.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,48,8\nWest-Java,320,75,15\n", encoding="utf-8")
    run("import", "book/p1/t7", str(other), "--method", "another typist")
    doubted = {(i["row"], i["col"]) for i in el.open_issues()}
    # R131: maize was fixed after a look at the print (seen 200): the new reading's 260 is evidence, not a doubt; rice is a doubt
    assert doubted == {("r002", "rice")}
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
    other.write_text("region,maize,rice,cassava\nBantam,120,...,7\nBatavia,260,45,8\nWest-Java,320,75,15\n", encoding="utf-8")
    run("import", "book/p1/t7", str(other), "--method", "typist who keeps the dots")
    assert ("r001", "rice") in {(i["row"], i["col"]) for i in el.open_issues()}


def test_amend_applies_an_edited_csv(library, tmp_path, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    capsys.readouterr()
    run("show", "book/p1/t7", "--csv")
    edited = tmp_path / "edited.csv"
    edited.write_text(capsys.readouterr().out.replace("Batavia,260", "Batavia,200").replace("Bantam,120,30", "Bantam,120,31"), encoding="utf-8")
    assert run("amend", "book/p1/t7", str(edited), "--seen", "Batavia 200; Bantam 31", "--reason", "one look") == 0
    st = el.state()
    assert (st["rows"]["r002"]["maize"], st["rows"]["r001"]["rice"], st["version"]) == ("200", "31", 3)


def test_what_is_printed_and_what_to_do_are_separate_questions(library):
    from diga import review
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("check", "book/p1/t7")
    run("decide", "book/p1/t7/r003/maize", "--decision", "use the sum", "--use", "380", "--evidence", "column-sum")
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
    from diga import harness as H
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
""", encoding="utf-8")
    capsys.readouterr()
    run("harness", "release", "book", "plan")
    run("harness", "next", "book")
    assert "Unit t7" in capsys.readouterr().out
    report = tmp_path / "r.txt"
    report.write_text("done\nharness: the brief does not say which element name to use", encoding="utf-8")
    run("check", "book/p1/t7")                      # raises a sum doubt: the unit must not be accepted
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "x")
    run("check", "book/p1/t7")
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    assert run("harness", "next", "book") == 1       # wave of 1 done: the gate is shut
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "tried x", "--result", "y") == 1   # the complaint is not filed yet
    assert run("complaints", "book", "--file", "t7", "--text", "the brief does not say which element name to use") == 0
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "tried x", "--result", "y") == 1   # feedback on the harness, harness unchanged
    run("harness", "improve", "book", "--not-judged-because", "test", "--what", "tried x", "--result", "y", "--harness-unchanged-because", "the element name is in the unit",
        "--no-reading-trial-because", "test book")
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "x", "--result", "y", "--harness-unchanged-because", "z") == 1   # no reading trial named
    capsys.readouterr()
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "x", "--result", "y", "--harness-unchanged-because", "z",
               "--dry-run") == 1       # --dry-run always recorded the step for real (c014): refused outright, not run
    assert "--dry-run is not supported for improve" in capsys.readouterr().err
    assert run("harness", "next", "book") == 0 and "Unit t8" in capsys.readouterr().out


def test_read_on_a_read_page_says_who_and_confirm_lists_what_is_open(library, capsys):
    assert run("read", "book/p1/t7", "--as", "t7") == 1
    err = capsys.readouterr().err
    assert "read already" in err and "by test" in err and "3 rows" in err
    run("check", "book/p1/t7")
    capsys.readouterr()
    assert run("confirm", "book/p1/t7/r001/maize", "--seen", "x", "--outcome", "not an error") == 1
    err = capsys.readouterr().err
    assert "--issue" in err and "r003" in err
    # c010: 'as printed' on a cell with no doubt records the check; the doubts open elsewhere are named, as row ids move
    assert run("confirm", "book/p1/t7/r001/maize", "--seen", "x") == 1          # said outright only: the doubt meant may be on a moved row
    err = capsys.readouterr().err
    assert "--no-doubt" in err and "r003" in err
    assert run("confirm", "book/p1/t7/r001/maize", "--seen", "x", "--no-doubt") == 0
    out = capsys.readouterr().out
    assert "checked book/p1/t7/r001/maize" in out and "--issue" in out and "r003" in out
    # fao-crops-1953 c122: --no-doubt with another outcome says what --no-doubt is for, not only that no doubt is open
    assert run("confirm", "book/p1/t7/r001/maize", "--seen", "x", "--no-doubt", "--outcome", "not an error") == 1
    err = capsys.readouterr().err
    assert "--no-doubt records that a figure with no doubt was checked" in err and "drop --outcome" in err


def test_no_doubt_never_settles_a_doubt_open_on_the_cell(library, capsys):
    """TDC imp-134-137 (2026-11-29, pdf 137 i099): `confirm --no-doubt` on a cell that carried the agent's own flag, left open for a
    person, settled the flag. --no-doubt records a look where no doubt is open: with one open it is refused and the flag stays."""
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "a mark like a 4 in a column of dashes", "--why", "faint") == 0
    capsys.readouterr()
    assert run("confirm", "book/p1/t7/r002/maize", "--seen", "a faint mark", "--no-doubt") == 1
    err = capsys.readouterr().err
    assert "--no-doubt records a look at a figure no doubt is open on" in err and "--issue" in err
    assert [i["found_by"] for i in Element(lib.Ref.parse("book/p1/t7")).open_issues("r002", "maize")]


def test_shape_check_finds_a_line_with_a_dropped_column(library, tmp_path):
    f = tmp_path / "s.csv"
    rows = ["a,1,2,3", "b,4,5,6", "c,7,8,9", "d,1,2,3", "e,4,5,", "f,7,8,9"]
    f.write_text("name,x,y,z\n" + "\n".join(rows) + "\n", encoding="utf-8")
    run("import", "book/p1/shape", str(f), "--method", "typed")
    run("check", "book/p1/shape")
    odd = [i for i in Element(lib.Ref.parse("book/p1/shape")).open_issues() if i["found_by"] == "check:shape"]
    assert [i["row"] for i in odd] == ["r005"]


def test_import_compact_lines_with_blanks_headings_and_notes(library, tmp_path):
    f = tmp_path / "c.txt"
    f.write_text("# Java\nBantam 120 _ 7 // key a) on the label\nWest Java | 5 6 ...\n", encoding="utf-8")
    assert run("import", "book/p1/typed", str(f), "--lines", "--columns", "name,a,b,c", "--method", "typed") == 0
    st = Element(lib.Ref.parse("book/p1/typed")).state()
    assert st["rows"]["r002"] == {"name": "Bantam", "a": "120", "b": "", "c": "7"}
    assert st["rows"]["r003"]["name"] == "West Java" and st["rows"]["r003"]["c"] == "..."
    assert run("import", "book/p1/short", str(f), "--lines", "--columns", "name,a,b,c,d", "--method", "typed") == 1   # a dropped column is refused


def test_next_names_pages_that_already_hold_an_element(library):
    from diga import harness as H
    out = H.already_held("book", [1])
    assert len(out) == 1 and "pdf 1 t7: 3 rows, v1, read by test" in out[0]


def test_record_accepts_the_repo_path_of_a_method_file(library):
    for given in ("method/x.toml", f"library/sources/book/method/x.toml", f"{library}/library/sources/book/method/x.toml"):
        assert run("record", "book", given, "--text", f"[t{abs(hash(given))}]\na = 1") == 0
    d = lib.source_dir("book")
    assert (d / "method" / "x.toml").read_text(encoding="utf-8").count("a = 1") == 3 and not (d / "library").exists()


def test_values_starting_with_a_dash_need_no_equals_sign(library):
    run("fix", "book/p1/t7/r001/rice", "--to", "-", "--expect", "30", "--seen", "-", "--reason", "x")
    assert run("fix", "book/p1/t7/r001/rice", "--to", "-12,5", "--expect", "-", "--seen", "30", "--reason", "y") == 0
    assert run("fix", "book/p1/t7/r001/rice", "--to", "-1 234,5", "--expect", "-12,5", "--seen", "-1 234,5", "--reason", "z") == 0


def test_check_finds_a_column_empty_in_every_line(library, tmp_path):
    f = tmp_path / "e.csv"
    f.write_text("name,x,y,z\n" + "\n".join(f"n{i},{i},{i + 1}," for i in range(6)) + "\n", encoding="utf-8")
    run("import", "book/p1/empty", str(f), "--method", "typed")
    run("check", "book/p1/empty")
    odd = [(i["row"], i["col"]) for i in Element(lib.Ref.parse("book/p1/empty")).open_issues() if i["found_by"] == "check:shape"]
    assert odd == [(None, "z")]


def test_import_lines_keeps_notes_on_an_element_that_has_a_reading(library, tmp_path):
    f = tmp_path / "n.txt"
    f.write_text("Bantam 120 30 7\nBatavia 260 45 8 // printed so\nWest-Java 320 75 15\n", encoding="utf-8")
    assert run("import", "book/p1/t7", str(f), "--lines", "--columns", "region,maize,rice,cassava", "--method", "typed") == 0
    notes = Element(lib.Ref.parse("book/p1/t7")).state()["notes"]
    assert [(n["row"], n["text"]) for n in notes] == [("r002", "printed so")]


def test_trial_reread_prints_differences_and_raises_no_doubt(library, tmp_path, capsys, monkeypatch):
    from diga import readers
    cols = [{"id": "region", "name": "region"}, {"id": "maize", "name": "maize"}]
    rows = [{"id": "r001", "cells": {"region": "Bantam", "maize": "999"}}]
    monkeypatch.setattr(readers, "read", lambda *a, **k: (cols, rows, {"reader": "fake", "model": None}, None))
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("reread", "book/p1/t7", "--trial") == 0
    out = capsys.readouterr().out
    assert "TRIAL" in out and "'120', trial '999'" in out
    assert not el.open_issues()


def test_quality_counts_missing_rows_apart(library, tmp_path, capsys):
    short = tmp_path / "short.csv"
    short.write_text("region,maize,rice,cassava\nBantam,120,30,7\nWest-Java,320,75,15\n", encoding="utf-8")
    run("import", "book/p1/t8", str(short), "--method", "typed")
    full = tmp_path / "full.csv"
    full.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,45,8\nWest-Java,320,75,15\n", encoding="utf-8")
    run("import", "book/p1/t8", str(full), "--method", "typed again")
    rid = [e["reading"] for e in Element(lib.Ref.parse("book/p1/t8")).events() if e["event"] == "reading"][-1]
    run("adopt", "book/p1/t8", rid, "--reason", "a row was missing")
    capsys.readouterr()
    run("quality", "book/p1/t8")
    out = capsys.readouterr().out
    assert "0 of     9 figure cells differ in rows it has" in out and "rows missing 1, added 0" in out


def test_note_prints_its_number_and_can_be_withdrawn(library, capsys):
    run("note", "book/p1/t7/r002", "--text", "oops")
    out = capsys.readouterr().out
    assert "as n" in out
    n = out.split(" as n")[1].split()[0]
    assert run("note", "book/p1/t7/r002", "--withdraw", f"n{n}", "--text", "wrong row") == 0


def test_hold_fixes_flags_and_decides_in_one_call(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("hold", "book/p1/t7/r002/maize", "--to", "2?0", "--seen", "2?0 (blurred)", "--use", "260", "--decision", "middle digit illegible", "--expect", "260", "--why", "faint", "--evidence", "column-sum") == 0
    assert el.state()["rows"]["r002"]["maize"] == "2?0"
    [i] = el.open_issues("r002", "maize")
    assert i.get("decision") or i.get("decided") or "decision" in str(i)


def test_adopt_latest_refuses_when_nothing_is_newer_than_the_base(library):
    assert run("adopt", "book/p1/t7", "latest", "--reason", "x") == 1


def test_check_fail_line_never_breaks_and_names_the_cell(library, capsys):
    capsys.readouterr()
    run("check", "book/p1/t7")
    assert "does not close at book/p1/t7/r003/maize" in capsys.readouterr().out


def test_hold_on_a_cell_already_typed_with_a_question_mark(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("fix", "book/p1/t7/r002/maize", "--to", "2?0", "--seen", "2?0", "--reason", "blurred", "--expect", "260") == 0
    assert run("hold", "book/p1/t7/r002/maize", "--seen", "2?0", "--use", "260", "--decision", "middle digit illegible", "--why", "faint", "--evidence", "no-support") == 0
    assert el.state()["rows"]["r002"]["maize"] == "2?0"
    assert el.open_issues("r002", "maize")
    assert run("hold", "book/p1/t7/r003/maize", "--seen", "x", "--use", "1", "--decision", "y", "--why", "faint", "--evidence", "no-support") == 1      # no '?' and no --to: nothing to hold


def test_note_withdraw_takes_the_element_and_rename_column_takes_a_map(library, capsys):
    capsys.readouterr()
    run("note", "book/p1/t7/r002", "--text", "oops")
    n = capsys.readouterr().out.split(" as n")[1].split()[0]
    assert run("note", "book/p1/t7", "--withdraw", f"n{n}", "--text", "wrong row") == 0
    assert run("rename-column", "book/p1/t7", "--map", "maize=maize_q,rice=rice_q", "--reason", "units") == 0
    assert [c["id"] for c in Element(lib.Ref.parse("book/p1/t7")).state()["columns"]][:3] == ["region", "maize_q", "rice_q"]
    assert run("rename-column", "book/p1/t7", "--map", "cassava=maize_q,region=zone", "--reason", "x") == 1     # refused whole
    assert Element(lib.Ref.parse("book/p1/t7")).state()["columns"][0]["id"] == "region"


def test_import_text_from_a_plain_headerless_file(library, tmp_path):
    f = tmp_path / "plain.txt"
    f.write_text("Table 7, Production of maize 1938\n# Source: Dept. 1939 // printed small\n\nBantam is 120 tons\n", encoding="utf-8")
    assert run("import", "book/p1/words", str(f), "--kind", "text", "--method", "typed") == 0
    rows = Element(lib.Ref.parse("book/p1/words")).state()["rows"]
    assert [r["text"] for r in rows.values()] == ["Table 7, Production of maize 1938", "Source: Dept. 1939", "Bantam is 120 tons"]
    assert run("import", "book/p1/words2", str(f), "--kind", "text", "--lines", "--method", "typed") == 0


def test_sums_with_the_total_above_its_parts_and_a_sparse_column():
    from diga import checks
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "tot"}]
    rows = {"r001": {"label": "8. Tapioca 239/244", "a": "30", "b": "3", "c": "", "tot": "33"},
            "r002": {"label": "roots 239", "a": "10", "b": "1", "c": "", "tot": "11"},
            "r003": {"label": "meal 241", "a": "20", "b": "-", "c": "", "tot": "20"},
            "r004": {"label": "flake 242", "a": "", "b": "2", "c": "", "tot": "2"},
            "r005": {"label": "Heading no figures", "a": "", "b": "", "c": "", "tot": ""},
            "r006": {"label": "9. Tea", "a": "7", "b": "4", "c": "-", "tot": "11"}}
    got = checks.table_sums({"columns": cols, "rows": rows})
    assert any(r["axis"] == "rows" and r["total"] == "r001" and r["members"] == ["r002", "r003", "r004"] and not r["bad"] for r in got)
    # column b is mostly dashes: it still counts as a column of figures and stays in the row sums
    cols2 = [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "tot"}]
    rows2 = {f"r{i:03d}": {"label": f"x{i}", "a": str(10 + i), "b": str(i) if i % 5 == 0 else "-", "tot": str(10 + i + (i if i % 5 == 0 else 0))} for i in range(1, 16)}
    got2 = checks.table_sums({"columns": cols2, "rows": rows2})
    assert any(r["axis"] == "columns" and r["total"] == "tot" and r["members"] == ["a", "b"] for r in got2)


def test_sum_skips_a_column_the_recorded_header_calls_an_average():
    from diga import checks
    cols = [{"id": "label"}, {"id": "n"}, {"id": "avg"}]
    rows = {"r001": {"label": "a", "n": "10", "avg": "5"}, "r002": {"label": "b", "n": "20", "avg": "6"},
            "r003": {"label": "c", "n": "30", "avg": "7"}, "r004": {"label": "tot", "n": "60", "avg": "6"}}
    hdr = [{"text": "Gem. p. leener / Average per borrower", "cols": ["avg"], "levels": [1, 1]}]
    got = checks.table_sums({"columns": cols, "rows": rows, "header": hdr})
    assert all(not r["bad"] for r in got) and not any(b["col"] == "avg" for r in got for b in r["bad"])


def test_placement_accepts_a_figure_on_a_middle_line_of_a_wrapped_label(monkeypatch):
    from diga import pdf

    def words():
        out = []
        for k in range(6):          # six rows of 3 printed lines each; label on lines 1 and 3, the figures on line 2
            y = 100 + k * 40
            for dy, text in ((0, f"Label{k}x"), (10, f"code{k}"), (20, f"tail{k}xx")):
                out.append({"text": text, "box": [10, y + dy - 2, 90, y + dy + 2], "y": y + dy, "line": (k, dy)})
            out.append({"text": f"{1000 + k * 7}", "box": [300, y + 8, 340, y + 12], "y": y + 10, "line": (k, 10)})
        return out
    monkeypatch.setattr(pdf, "page_words", lambda slug, page: words())
    rows = [(f"r{k:03d}", f"Label{k}x code{k} tail{k}xx", {"v": str(1000 + k * 7)}) for k in range(6)]
    m = pdf.offsets("s", 1, rows)
    assert m and all(abs(x["alt"]) < 0.3 for x in m)


def test_sum_tolerance_lists_rounding_but_still_finds_slips():
    from diga import checks
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "c"}]
    vals = [1000, 2000, 3000, 4000, 5000]
    rows = {f"r{i}": {"label": f"x{i}", "a": str(v), "b": str(v), "c": str(v)} for i, v in enumerate(vals)}
    rows["rt"] = {"label": "Total", "a": "15000", "b": "15000", "c": "15001"}          # c: rounding, off by one
    strict = checks.table_sums({"columns": cols, "rows": rows})
    assert any(r["bad"] for r in strict)
    tol = checks.table_sums({"columns": cols, "rows": rows}, False, "0.1%")
    assert not any(r["bad"] for r in tol) and any(r["near"] for r in tol)
    rows["rt"]["c"] = "15600"                                # a real slip stays
    assert any(r["bad"] for r in checks.table_sums({"columns": cols, "rows": rows}, False, "0.1%"))


def test_quality_treats_dash_glyphs_as_the_same():
    from diga import printed
    assert printed.same_figure("_", "-") and printed.same_figure("—", "-") and printed.same_figure("−", "–")
    assert not printed.same_figure("-", "0")


def test_harness_load_retries_a_half_written_file(library, monkeypatch):
    from diga import harness
    p = harness.path("book")
    p.write_text("[plan\n", encoding="utf-8")
    import threading, time
    threading.Timer(0.5, lambda: p.write_text('[plan]\ntried = []\n', encoding="utf-8")).start()
    assert "plan" in harness.load("book")


def test_flag_names_the_column(library, capsys):
    capsys.readouterr()
    run("flag", "book/p1/t7/r002/maize", "--reason", "looks off", "--why", "faint")
    out = capsys.readouterr().out
    assert "column 'maize'" in out and "260" in out


def test_identity_lists_failing_lines_and_flags_only_when_asked(library, tmp_path, capsys):
    f = tmp_path / "id.csv"
    f.write_text("region,m,vf,unknown,tot,share_a,share_b\n"
                 "Bantam,10,12,1,23,40,60\nBatavia,20,25,0,46,55,45\nWest-Java,30,37,1,68,95,5\nJava,60,74,2,136,50,50\nOost,5,?,0,9,-,100\n", encoding="utf-8")
    run("import", "book/p1/id", str(f), "--method", "typed")
    el = Element(lib.Ref.parse("book/p1/id"))
    capsys.readouterr()
    assert run("identity", "book/p1/id", "tot = m + vf + unknown") == 1
    out = capsys.readouterr().out
    assert "book/p1/id/r002 'Batavia'" in out and "differ by 1" in out and "4 lines checked, 1 fail" in out and "1 with '?'" in out
    assert not el.open_issues()                                       # no doubt unless --flag
    assert run("identity", "book/p1/id", "tot >= m + vf", "share_a + share_b = 100", "tot = m ... unknown") == 1
    out = capsys.readouterr().out
    assert "'tot >= m + vf': 4 lines checked, 0 fail" in out and "'share_a + share_b = 100': 5 lines checked, 0 fail" in out
    assert run("identity", "book/p1/id", "r004 = r001 + ... + r003", "--cols", "m:tot") == 1      # group line, in every column
    out = capsys.readouterr().out
    assert "book/p1/id/r004/tot" in out and "4 columns checked, 1 fail" in out
    assert run("identity", "book/p1/id", "m <= tot", "mean(share_a, share_b) = 50", "tot = 2 * (m + vf) / 2 + unknown", "--tol", "1", "--rows", "r001:r004") == 0
    capsys.readouterr()
    assert run("identity", "book/p1/id", "mean(share_a, share_b) = 50", "--rows", "r005:r005") == 1     # a dash is left out of a mean
    assert "mean(share_a, share_b) = 100" in capsys.readouterr().out
    run("identity", "book/p1/id", "tot = m + vf + unknown", "--flag")
    iss = el.open_issues()
    assert [(i["row"], i["col"], i["found_by"]) for i in iss] == [("r002", "tot", "identity:tot = m + vf + unknown")]
    run("fix", "book/p1/id/r002/tot", "--to", "45", "--expect", "46", "--seen", "45", "--reason", "misread")
    run("identity", "book/p1/id", "tot = m + vf + unknown", "--flag")
    assert not el.open_issues()                                       # the rerun settles what holds now
    assert run("identity", "book/p1/id", "tot = m + nope") == 1       # a name the table lacks is refused with the columns


def test_retire_a_trial_reading_by_its_id(library, capsys, monkeypatch):
    from diga import readers
    cols = [{"id": "region", "name": "region"}, {"id": "maize", "name": "maize"}, {"id": "rice", "name": "rice"}, {"id": "cassava", "name": "cassava"}]
    rows = [{"id": "r001", "cells": {"region": "Bantam", "maize": "999", "rice": "30", "cassava": "7"}}]
    monkeypatch.setattr(readers, "read", lambda *a, **k: (cols, rows, {"reader": "fake", "model": None}, None))
    run("reread", "book/p1/t7", "--trial")
    el = Element(lib.Ref.parse("book/p1/t7"))
    trial = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    assert trial in el.readings_of_cell("r001", "maize")
    capsys.readouterr()
    assert run("retire", f"book/p1/{trial}", "--reason", "failed trial") == 1        # a reading id given as an element
    assert f"dig-a retire book/p1/t7 --reading {trial}" in capsys.readouterr().err
    assert run("retire", "book/p1/t7", "--reading", trial, "--reason", "failed trial") == 0
    assert trial not in el.readings_of_cell("r001", "maize") and trial in el.retired_readings()
    assert run("retire", "book/p1/t7", "--reading", el.state()["base"], "--reason", "x") == 1   # never the base


def test_model_service_busy_is_retried(monkeypatch):
    import io
    import urllib.error
    from diga import readers
    calls = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        calls.append(1)
        if len(calls) < 3:
            raise urllib.error.HTTPError("u", 429 if len(calls) == 1 else 503, "busy", {}, io.BytesIO(b"busy"))
        return Resp(b'{"content": [{"type": "text", "text": "{\\"kind\\": \\"table\\"}"}]}')
    monkeypatch.setattr(readers.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(readers, "RETRY_WAITS", (0, 0, 0))
    monkeypatch.setenv("DIGA_VLM_KEY", "x")
    monkeypatch.setattr(readers, "_key", lambda: "x")
    got, _ = readers._ask(b"img", "p")
    assert got == {"kind": "table"} and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(readers, "RETRY_WAITS", (0,))
    def always(req, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError("u", 429, "busy", {}, io.BytesIO(b"busy"))
    monkeypatch.setattr(readers.urllib.request, "urlopen", always)
    with pytest.raises(lib.DigaError, match="429 after 1 retries"):
        readers._ask(b"img", "p")
    assert len(calls) == 2


def test_complaints_are_filed_counted_and_must_be_closed(library, tmp_path, capsys):
    """A complaint reported three times blocks the improvement step until it is fixed or rejected with a reason."""
    from diga import harness as H
    import json
    slug = "book"
    for u in ("u1", "u2", "u3"):
        H.lib.append_jsonl(H.complaints_path(slug), lambda ex, u=u: {"event": "new" if u == "u1" else "seen", "id": "c001", "unit": u,
                                                                   "text": "the box cuts the last column", "at": "x", "by": "t"})
    assert any("c001 reported 3 times" in p for p in H.complaint_gate(slug))
    assert run("complaints", slug, "--fixed", "c001") == 1                         # a fix must say how
    assert run("complaints", slug, "--fixed", "c001", "--how", "brief: box 0..507") == 0
    assert not any("c001" in p for p in H.complaint_gate(slug))


# ---- project step 6 (2026-11-12): complaints that only dig-a could fix ----------------------------------------------

def test_sums_see_through_a_percent_line_glued_into_a_total_cell(library):
    from diga import checks
    cols = [{"id": "label"}, {"id": "y1939"}, {"id": "y1938"}]
    rows = {"r001": {"label": "Nederland", "y1939": "100", "y1938": "10"},
            "r002": {"label": "Duitschland", "y1939": "50", "y1938": "20"},
            "r003": {"label": "Belgie", "y1939": "25", "y1938": "5"},
            "r004": {"label": "Europa", "y1939": "175 31,86%", "y1938": "35 32,16%"},        # the italic percent line fused into the cell
            "r005": {"label": "Canada", "y1939": "7", "y1938": "2"},
            "r006": {"label": "Brazilie", "y1939": "3", "y1938": "1"},
            "r007": {"label": "Amerika", "y1939": "10 4,00%", "y1938": "3 3,00%"}}
    got = checks.table_sums({"columns": cols, "rows": rows})
    assert any(r["total"] == "r004" and r["axis"] == "rows" and r["matches"] == 2 for r in got)
    assert checks.unglue_percent("657 524 31,86%") == "657 524" and checks.unglue_percent("31,86%") == "31,86%"
    # a label column of codes never adds, so it cannot spoil the row sums
    rows["r001"]["label"], rows["r002"]["label"], rows["r003"]["label"] = "27", "28", "29"
    assert any(r["total"] == "r004" for r in checks.table_sums({"columns": cols, "rows": rows}))


def test_a_column_empty_in_every_third_line_is_seen():
    from diga import checks
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "tot"}]
    rows = {}
    for k in range(12):             # blocks of h / e / Tot lines; the h lines lost their last cell
        rows[f"r{k + 1:03d}"] = {"label": "h e Tot".split()[k % 3], "a": "10", "b": "5", "tot": "" if k % 3 == 0 else "15"}
    st = {"columns": cols, "rows": rows}
    assert checks.shape_odd(st) == []          # a third of the lines differ: the block rule wants 80% to agree
    got = checks.periodic_gaps(st)
    assert len(got) == 1 and got[0]["col"] == "tot" and got[0]["every"] == 3 and len(got[0]["rows"]) == 4
    for r in rows.values():
        r["tot"] = r["tot"] or "15"
    assert checks.periodic_gaps(st) == []


def test_lines_round_trip_keeps_keys_and_cell_notes_and_import_can_adopt(library, tmp_path, capsys):
    f = tmp_path / "keyed.txt"
    f.write_text("# Heading // a note on the heading\nBantam | 20.217[2)] | 3 // row note // @rice the rice is a misprint\nBatavia | 5 | _\n", encoding="utf-8")
    assert run("import", "book/p1/kt", str(f), "--lines", "--columns", "label,maize,rice", "--method", "typed") == 0
    el = Element(lib.Ref.parse("book/p1/kt"))
    st = el.state()
    assert st["rows"]["r002"]["maize"] == "20.217" and el.keys(st) == {("r002", "maize"): "2)"}
    assert sorted((n["row"], n.get("col") or "", n["text"]) for n in st["notes"]) == [
        ("r001", "", "a note on the heading"), ("r002", "", "row note"), ("r002", "rice", "the rice is a misprint")]
    capsys.readouterr()
    run("show", "book/p1/kt", "--lines")
    out = capsys.readouterr().out
    assert "Bantam | 20.217[2)] | 3 // row note // @rice the rice is a misprint" in out and "# Heading // a note on the heading" in out
    # the printed form is what was typed: importing it back over the element with --adopt makes it the base; the one cell it
    # changes keeps a doubt, as when imported first and adopted after (R115, judge c355: no bulk closing on the one-step path)
    g = tmp_path / "again.txt"
    g.write_text(out.replace("20.217", "20.218"), encoding="utf-8")
    assert run("import", "book/p1/kt", str(g), "--lines", "--columns", "label,maize,rice", "--method", "typed again", "--adopt", "corrected") == 0
    assert el.state()["rows"]["r002"]["maize"] == "20.218" and el.keys() == {("r002", "maize"): "2)"}
    assert [(i["row"], i["col"]) for i in el.open_issues()] == [("r002", "maize")]
    assert "stay doubted unless what it answers covers them" in capsys.readouterr().out


def test_import_over_a_base_says_what_the_doubts_are(library, tmp_path, capsys):
    other = tmp_path / "other2.csv"
    other.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,48,8\nWest-Java,320,75,15\n", encoding="utf-8")
    run("import", "book/p1/t7", str(other), "--method", "another typist")
    out = capsys.readouterr().out
    assert "dig-a adopt book/p1/t7 latest" in out and "Two readings disagreeing" not in out


def test_quality_counts_slides_apart_and_leaves_out_what_nobody_looked_at(library, capsys):
    run("quality", "book")
    out = capsys.readouterr().out
    assert "NOT JUDGED" in out and "left out of the figure above" in out        # the typed t7 was never corrected or confirmed
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "misread")
    capsys.readouterr()
    run("quality", "book")
    out = capsys.readouterr().out
    assert "NOT JUDGED" not in out and "1 of" in out
    el = Element(lib.Ref.parse("book/p1/t7"))
    # a first reading whose figure sits in the next column is a slide, not a wrong figure
    cols, rows = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}], \
        [{"id": "r001", "cells": {"label": "x", "a": "", "b": "1234"}}, {"id": "r002", "cells": {"label": "y", "a": "55", "b": "66"}},
         {"id": "r003", "cells": {"label": "z", "a": "77", "b": "88"}}]
    el2 = Element(lib.Ref("book", 1, "slid"))
    el2.add_reading("table", cols, rows, {"reader": "vlm", "model": "m"}, "test")
    el2.correct("r001", "a", "1234", "test", "slid", "1234")
    el2.correct("r001", "b", "99", "test", "slid", "99")
    capsys.readouterr()
    run("quality", "book/p1/slid")
    out = capsys.readouterr().out
    assert "1 figures in the wrong column" in out and "1 of     6 figure cells differ" in out      # the slid 1234 is apart; the 99 is wrong


def test_a_box_outside_the_page_is_said_plainly(library, capsys):
    assert run("view", "book/p1", "--box", "0", "0", "1200", "500") == 1
    assert "permille of the page, 0 to 1000" in capsys.readouterr().err
    assert run("view", "book/p1", "--box", "500", "0", "100", "500") == 1
    assert "x0 < x1" in capsys.readouterr().err


def test_box_is_one_region_and_its_help_says_so(library, capsys):
    # Indisch 1940 XII-1-a (run 20261123T154511): `read p360 --as t265-w2 --box 40 290 200 870 540 290 960 870`, from a help that
    # showed '--box X0 Y0 X1 Y1 [X0 Y0 X1 Y1 ...]'; no command takes several boxes
    usage = cli.parser()._subparsers._group_actions[0].choices["read"].format_usage()
    assert "--box X0 Y0 X1 Y1|region:N" in usage and "..." not in usage.split("--box")[1].split("]")[0]
    assert run("read", "book/p1", "--as", "t", "--box", "40", "290", "200", "870", "540", "290", "960", "870") == 1
    err = capsys.readouterr().err
    assert "2 boxes given" in err and "the rule: --box is one region" in err
    assert "next: one box that covers them all: --box 40 290 960 870" in err
    # XII-1-c wrote `--box 40,100,960,420`: the same four numbers
    assert cli._box(argparse.Namespace(ref="book/p1", box=["40,100,960,420"])) == [40.0, 100.0, 960.0, 420.0]
    assert run("view", "book/p1", "--box", "40", "100", "960") == 1
    assert "3 values given" in capsys.readouterr().err


def test_rows_are_placed_in_a_chain_down_the_page(monkeypatch):
    from diga import pdf
    words = []
    for k in range(10):          # two halves of a page: every label appears twice, at about the same height
        y = 100 + k * 20
        for x in (50, 550):
            words.append({"text": f"Libelle{k}", "box": [x, y - 2, x + 80, y + 2], "y": y, "line": (k, x)})
    words.append({"text": "Libelle3", "box": [50, 900, 130, 904], "y": 902, "line": (99, 0)})     # the same word in a footnote, far below
    words.append({"text": "Libelle5", "box": [50, 20, 130, 24], "y": 22, "line": (98, 0)})         # and one in the running head
    monkeypatch.setattr(pdf, "page_words", lambda slug, page: words)
    rows = [(f"r{k:03d}", f"Libellé{k}" if k not in (4, 7) else "", {"v": "1000"}) for k in range(10)]      # accents folded; two rows without a label
    got = pdf.place_rows("s", 1, rows)
    assert all(abs(got[f"r{k:03d}"]["y"] - (100 + k * 20)) < 3 for k in range(10))
    assert "between" in got["r004"]["how"]


def test_coverage_counts_a_column_name_as_holding_the_head_line(library, tmp_path, monkeypatch, capsys):
    from diga import pdf
    words = [{"text": t, "box": [10 + 60 * i, 100, 60 + 60 * i, 110], "y": 105, "line": 0} for i, t in enumerate(["Maize", "Rice", "Cassava"])]
    monkeypatch.setattr(pdf, "page_words", lambda slug, page: words)
    el = Element(lib.Ref.parse("book/p1/t7"))
    run("coverage", "book/p1")
    assert "not held" not in capsys.readouterr().out         # the head words are the column names of t7 already
    words[:] = [{"text": t, "box": [10 + 60 * i, 100, 60 + 60 * i, 110], "y": 105, "line": 0} for i, t in enumerate(["Number thousands omitted"])]
    run("coverage", "book/p1")
    assert "not held" in capsys.readouterr().out


def test_map_from_takes_alternative_columns_and_several_pages_and_map_check_compares(library, tmp_path, capsys):
    for name, header in (("c1", "nr,title,page"), ("c2", "label,onderwerp,blz")):
        f = tmp_path / f"{name}.csv"
        f.write_text(header + "\n1,Area of provinces,1\n2,Population,5\n", encoding="utf-8")
        run("import", f"book/p1/{name}", str(f), "--method", "typed")
    capsys.readouterr()
    assert run("map-from", "book/p1/c1", "book/p1/c2", "--title", "title|onderwerp", "--page", "page|blz", "--label", "nr|label") == 0
    out = capsys.readouterr().out
    assert "2 entries mapped" in out and "4 entries mapped" in out
    labels = [m["label"] for m in lib.read_map("book")]
    assert labels == ["1", "2", "1", "2"]
    assert run("map-from", "book/p1/c1", "--title", "nope") == 1
    assert run("map-from", "book/p1/c1", "--label", "nope?") == 0           # an optional column that is not there is left out
    run("map-add", "book", "--title", "Population of the world", "--printed", "5", "--basis", "x", "--pdf-pages", "1")
    capsys.readouterr()
    run("map-check", "book/p1/c1", "--title", "title")
    out = capsys.readouterr().out
    assert "book/p1/c1: 2 lines confirmed by other map entries, 0 on a page the map names differently, 0 on a page no other entry names" in out   # c2's entries
    f = tmp_path / "c3.csv"
    f.write_text("nr,title,page\n1,Area of provinces,1\n2,Something else entirely,9\n", encoding="utf-8")
    run("import", "book/p1/c3", str(f), "--method", "typed")
    capsys.readouterr()
    run("map-check", "book/p1/c3", "--title", "title")
    assert "no other map entry is on this printed page" in capsys.readouterr().out


def test_map_from_takes_the_columns_named_title_page_label_and_maps_dropped_lines_again(library, tmp_path, capsys):
    """fao-crops-1952 c001: columns label, title, page gave 121 entries titled '1', '2' … (the first column), and lines whose
    entries were dropped could not be mapped again."""
    f = tmp_path / "c.csv"
    f.write_text("label,title,page,note\n1,Area of provinces,1,x\n2,Population,5,y\n", encoding="utf-8")
    run("import", "book/p1/c", str(f), "--method", "typed")
    assert run("map-from", "book/p1/c") == 0
    got = lib.read_map("book")
    assert [(m["title"], m["label"], m["printed_page"]) for m in got] == [("Area of provinces", "1", "1"), ("Population", "2", "5")]
    for m in got:
        assert run("map-set", "book", m["id"], "--drop", "made again") == 0
    assert run("map-from", "book/p1/c") == 0 and lib.read_map("book") == []         # a dropped line is not mapped again
    assert run("map-from", "book/p1/c", "--again") == 0
    assert [m["title"] for m in lib.read_map("book")] == ["Area of provinces", "Population"]


def test_a_short_row_from_the_reader_is_not_lost_in_the_padding(library, monkeypatch, capsys):
    from diga import readers
    monkeypatch.setattr(readers.pdf, "jpeg_under", lambda *a, **k: (b"x", 100))
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (
        {"columns": ["label", "h", "tot"], "rows": [["a", "1", "2"], ["b", "3"], ["c", "4", "5"], ["d", "6"], ["e", "7", "8"]], "notes": None}, {"model": "m"}))
    assert run("read", "book/p1", "--as", "short", "--hint", "x") == 0
    out = capsys.readouterr().out
    assert "2 rows came back with a different number of cells" in out and "r002 (2 of 3)" in out
    run("check", "book/p1/short")
    el = Element(lib.Ref.parse("book/p1/short"))
    assert {i["row"] for i in el.open_issues() if i["found_by"] == "check:shape"} == {"r002", "r004"}


def test_model_service_that_does_not_answer_is_retried_and_then_named(monkeypatch):
    import urllib.error
    from diga import readers
    calls = []

    def urlopen(req, timeout=None):
        calls.append(1)
        raise urllib.error.URLError(TimeoutError("timed out"))
    monkeypatch.setattr(readers.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(readers, "RETRY_WAITS", (0, 0))
    monkeypatch.setattr(readers, "_key", lambda: "x")
    with pytest.raises(lib.DigaError, match="did not answer after 2 retries"):
        readers._ask(b"img", "p")
    assert len(calls) == 3


def test_show_wide_does_not_cut_labels(library, capsys):
    run("fix", "book/p1/t7/r001/region", "--to", "A very long label that the default view cuts at twenty-eight", "--seen", "x", "--reason", "t")
    capsys.readouterr()
    run("show", "book/p1/t7")
    assert "twenty-eight" not in capsys.readouterr().out
    run("show", "book/p1/t7", "--wide")
    assert "twenty-eight" in capsys.readouterr().out


# ---- project step 7 -------------------------------------------------------------------------------------

def test_trial_compares_columns_by_position_when_the_names_differ(library, tmp_path, capsys):
    other = tmp_path / "typed.csv"
    other.write_text("area,a,b,c,d\nBantam,120,30,7,1\nBatavia,200,45,8,1\nWest-Java,320,75,15,1\n", encoding="utf-8")
    from diga.element import match_cols
    st = Element(lib.Ref.parse("book/p1/t7")).state()
    rd = {"columns": [{"id": "area"}, {"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}], "rows": []}
    assert match_cols(st, rd) == {"region": "area", "maize": "a", "rice": "b", "cassava": "c"}      # 4 columns against 5, no name in common
    assert match_cols(st, {"columns": [{"id": "region"}, {"id": "maize"}, {"id": "x"}]}) == {"region": "region", "maize": "maize"}   # names still win when most agree


def test_column_names_are_not_cut_at_24_characters(library, tmp_path):
    from diga.element import table
    cols, _ = table(["label", "A very long printed column name, thousands of tonnes"], [["x", "1"]])
    assert cols[1]["id"] == "a_very_long_printed_column_name_thousands_of_tonnes"[:48].strip("_")


def test_sum_total_column_that_adds_every_second_column(library):
    from diga import checks
    cols = [{"id": "label", "name": "label"}] + [{"id": c, "name": c} for c in ("a_ok", "a_no", "b_ok", "b_no", "tot_ok", "tot_no")]
    data = [("x", 5, 1, 7, 0, 12, 1), ("y", 3, 0, 4, 2, 7, 2), ("z", 9, 1, 1, 1, 10, 2), ("w", 2, 0, 8, 1, 10, 1)]
    rows = {f"r{i}": dict(zip([c["id"] for c in cols], map(str, d))) for i, d in enumerate(data)}
    rels = checks.table_sums({"columns": cols, "rows": rows})
    assert any(r["axis"] == "columns" and r["total"] == "tot_ok" and r["members"] == ["a_ok", "b_ok"] and not r["bad"] for r in rels)


def test_a_coincidental_small_block_does_not_hide_lines_from_the_grand_total_and_rates_do_not_add(library):
    from diga import checks
    cols = [{"id": "label", "name": "label"}, {"id": "n", "name": "n"}, {"id": "m", "name": "m"}, {"id": "tot", "name": "tot"}]
    vals = [(1, 0), (2, 1), (0, 1), (1, 2), (4, 2), (3, 3), (5, 1), (2, 2)]      # r4 = r1 + r2 + r3 in 2 of 3 positions by chance
    body = [("a", *vals[0]), ("b", *vals[1]), ("c", *vals[2]), ("d", *vals[3]), ("e", *vals[4]), ("f", *vals[5])]
    total = ("Totaal", sum(v[0] for v in vals[:6]), sum(v[1] for v in vals[:6]))
    lines = body + [total, ("Per 1000 inwoners", 53, 39)]
    rows = {f"r{i}": {"label": l, "n": str(a), "m": str(b), "tot": str(a + b)} for i, (l, a, b) in enumerate(lines)}
    rels = checks.table_sums({"columns": cols, "rows": rows})
    assert not any(r["bad"] for r in rels if r["axis"] == "columns")        # the per-1000 line is not added across
    grand = [r for r in rels if r["total"] == "r6"]
    assert grand and not grand[0]["bad"] and len(grand[0]["members"]) == 6      # all six lines, none hidden in a chance block


def test_degenerate_readings_are_refused_but_a_dense_one_is_not():
    from diga import readers
    from diga.element import table
    cols, rows = table(["label"] + [f"c{i}" for i in range(9)], [["x"] + list("123456789")] * 60)
    assert "one character" in readers.degenerate(cols, rows)
    cols, rows = table(["label", "a"], [[f"line {i}", "12"] for i in range(400)])
    assert "400 rows" in readers.degenerate(cols, rows, 60)
    assert readers.degenerate(cols, rows, None) is None and readers.degenerate(cols, rows[:100], 60) is None       # no text layer: not judged by rows
    cols, rows = table(["label", "a", "b"], [[f"line {i}", "1 234", "5"] for i in range(90)])
    assert readers.degenerate(cols, rows, 87) is None


def test_left_out_is_recorded_without_editing_book_toml(library, capsys):
    assert run("left-out", "book", "1", "--why", "a printer's signature at the foot, held nowhere on purpose") == 0
    assert run("left-out", "book", "1", "--why", "a second note about the same page for the test") == 0
    import tomllib
    got = tomllib.loads((lib.source_dir("book") / "method" / "left-out.toml").read_text(encoding="utf-8"))
    assert len(got) == 2 and all(v["left_out"][0].startswith("pdf 1: ") for v in got.values())
    with pytest.raises(lib.DigaError):
        cli.cmd_left_out(type("A", (), {"source": "book", "pages": "9", "why": "outside the book entirely, nothing there"})())
    # Censo c002: the why names the scan that is read instead (pdf 2-3); only the page given is left out
    assert run("left-out", "book", "1", "--why", "a second scan of the page (the first scan, pdf 2-3, is the one read)") == 0
    from diga import harness
    assert harness.left_out_pages("book") == {1}
    (lib.source_dir("book") / "method" / "hand.toml").write_text('left_out = ["the plates on pdf 2 and the binding on pdf 3"]\n', encoding="utf-8")
    assert harness.left_out_pages("book") == {1, 2, 3}          # an entry written by hand still names its pages anywhere


def test_cell_note_follows_the_column_by_position_when_the_names_differ(library, tmp_path, capsys):
    # the base has maize, rice, cassava; the file names its columns otherwise: a note @c03 (third column = the file's 'rice2') and
    # @Total-style names must land on the column in that place, never on a neighbour that happens to carry the same id
    f = tmp_path / "swap.txt"
    f.write_text("Bantam 120 30 7\nBatavia 260 45 8 // @rice note on the rice column\nWest-Java 320 75 15\n", encoding="utf-8")
    assert run("import", "book/p1/t7", str(f), "--lines", "--columns", "region,rice,maize,cassava", "--method", "typed") == 0
    notes = Element(lib.Ref.parse("book/p1/t7")).state()["notes"]
    # the file's second column (rice) is the base's second column (maize) by position: the note stays on that position
    assert [(n["row"], n["col"]) for n in notes if n.get("col")] == [("r002", "maize")]
    g = tmp_path / "pos.txt"
    g.write_text("# H\nA 1 2 3 // @c03 second figure column // @Cassava third\n", encoding="utf-8")
    assert run("import", "book/p1/pos", str(g), "--lines", "--columns", "region,maize,rice,cassava", "--method", "typed") == 0
    cn = sorted((n["col"], n["text"]) for n in Element(lib.Ref.parse("book/p1/pos")).state()["notes"] if n.get("col"))
    assert cn == [("cassava", "third"), ("rice", "second figure column")]
    assert run("import", "book/p1/pos2", str(g), "--lines", "--columns", "region,maize,rice,cassava", "--method", "typed") == 0


def test_import_message_about_bracketed_parts_says_they_are_held_beside_the_figure(library, tmp_path, capsys):
    f = tmp_path / "b.txt"
    f.write_text("Bantam 95[(39)] 3[2)] 7\n", encoding="utf-8")
    capsys.readouterr()
    assert run("import", "book/p1/bk", str(f), "--lines", "--columns", "region,maize,rice,cassava", "--method", "typed") == 0
    out = capsys.readouterr().out
    assert "2 bracketed parts" in out and "1 of the form [(n)]" in out and "not lost" in out


def test_a_total_and_the_first_line_of_the_next_block_are_not_summed_to_the_next_line():
    from diga.checks import mine_sums
    # blocks of M., V.F., Tot.: the V.F. line (9 vs 8+... ) must not be read as 'Tot. of the block above + M. of this block'
    vec = {"r1": [5, 3, None], "r2": [4, 6, 2], "r3": [9, 9, 2],
           "r4": [4, 1, 1], "r5": [13, 10, 9], "r6": [17, 11, 10]}
    ids = list(vec)
    found = {(f["total"], tuple(f["members"])) for f in mine_sums(ids, vec)}
    assert ("r3", ("r1", "r2")) in found
    assert not any(t == "r5" and "r3" in m for t, m in found)


def test_brief_size_note_warns_only_past_the_limit(library, tmp_path, monkeypatch):
    from diga import harness as H
    src = lib.source_dir("book")
    (src / "brief.txt").write_text("rules\n" + "Lessons of wave 1 (t1):\n" + "x" * 100 + "\n", encoding="utf-8")
    h = {"method": {"brief": "brief.txt"}}
    assert H.brief_size_note("book", h) is None
    (src / "brief.txt").write_text("rules\n" + "Lessons of wave 1 (t1):\nLessons of wave 2 (t2):\n" + "x" * 17000, encoding="utf-8")
    note = H.brief_size_note("book", h)
    assert note and "2 'Lessons of wave' blocks" in note and "fold" in note


# ---- project step 9 --------------------------------------------------------------------------------------

def _two_improve_records(library, tmp_path):
    from diga import harness as H
    run("harness", "init", "book")
    H.path("book").write_text('[book]\nslug = "book"\nwave = 1\n[plan]\nstatus = "ready"\n[method]\nsummary = "by hand"\n'
                              '[done]\ncoverage_no_unheld_lines = false\n[[unit]]\nid = "t7"\ntitle = "T"\npages = [1]\nelement = "t7"\n', encoding="utf-8")
    run("harness", "next", "book")
    report = tmp_path / "r.txt"
    report.write_text("done\nharness: nothing", encoding="utf-8")
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--seen", "200", "--reason", "x")
    run("check", "book/p1/t7")
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    args = ["harness", "improve", "book", "--not-judged-because", "test", "--what", "x", "--result", "y", "--no-reading-trial-because", "test"]
    assert run(*args) == 0
    return H, args


def test_a_second_improve_record_with_no_unit_done_between_is_refused(library, tmp_path, capsys):
    H, args = _two_improve_records(library, tmp_path)
    capsys.readouterr()
    assert run(*args) == 1 and "no unit has been done since" in capsys.readouterr().err
    assert len([e for e in H.events("book") if e["event"] == "improved"]) == 1


def test_duplicates_already_in_a_log_count_as_one_step(library, tmp_path):
    H, args = _two_improve_records(library, tmp_path)
    ev = [e for e in H.events("book") if e["event"] == "improved"][0]
    lib.append_jsonl(H.log_path("book") if hasattr(H, "log_path") else lib.source_dir("book") / "harness-log.jsonl", lambda ex: dict(ev))
    assert len([e for e in H.events("book") if e["event"] == "improved"]) == 2
    assert len(H.counted_improvements("book")) == 1


def test_guilders_and_dash_is_a_whole_number():
    """Indisch t106: '27,—' is 27 where the book declares the dash for no cents (source.json "numbers", R80); not in every book."""
    from diga import checks, numfmt
    F = numfmt.declared({"numbers": {"decimal": ",", "none": ["—", "-"]}})
    assert checks.number("27,—", F) == 27 and checks.number("263 862,—", F) == 263862 and checks.number("5,-", F) == 5
    assert checks.number("27,50", F) == 27.5 and checks.number("—", F) is None and checks.number("27,—") is None


def test_drop_a_run_of_rows_and_rename_to_itself_is_refused(library, capsys):
    assert run("rename-column", "book/p1/t7", "--map", "maize=maize", "--reason", "x") == 1
    assert run("drop", "book/p1/t7/r002", "--through", "r003", "--reason", "fragment", "--seen", "none") == 0
    assert list(Element(lib.Ref.parse("book/p1/t7")).state()["rows"]) == ["r001"]
    assert run("drop", "book/p1/t7/r001", "--through", "r009", "--reason", "x", "--seen", "x") == 1


def test_retire_an_element_with_no_rows(library):
    run("drop", "book/p1/t7/r001", "--through", "r003", "--reason", "all", "--seen", "none")
    assert run("retire", "book/p1/t7", "--reason", "emptied scratch band") == 0
    assert not any(e.ref.element == "t7" for e in __import__("diga.element", fromlist=["all_elements"]).all_elements("book"))


def test_retire_undo_dry_run_does_nothing(library, capsys):
    # Mulhall c124: `retire --undo --dry-run` unretired the part
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("retire", "book/p1/t7", "--reason", "a duplicate of the page text") == 0 and el.state().get("retired")
    n = len(el.events())
    assert run("retire", "book/p1/t7", "--undo", "--dry-run") == 0
    assert len(el.events()) == n and el.state().get("retired") and "Nothing done" in capsys.readouterr().out
    assert run("retire", "book/p1/t7", "--undo", "--reason", "needed after all") == 0 and not el.state().get("retired")


def test_benchmark_stops_when_the_service_is_busy_or_failing(library, tmp_path, monkeypatch, capsys):
    from diga import harness as H, readers
    H.path("book").write_text('[book]\nslug = "book"\n[benchmark]\nelements = ["p1/t7"]\nmax_minutes = 1\n', encoding="utf-8")
    h = H.load("book")
    for exc in (readers.ServiceBusy("slow"), readers.ServiceFailing("500")):
        def boom(*a, **k):
            raise exc
        monkeypatch.setattr(readers, "read", boom)
        r = cli.run_benchmark("book", h, "test")
        assert r["busy"] and r["note"].startswith("benchmark not run: service") and not r["figures"]
    assert readers.DEADLINE is None
    assert not lib.read_jsonl(lib.source_dir("book") / "benchmark.jsonl")        # no score recorded


def test_match_rows_same_count_but_shifted_pairs_by_label():
    """A reading that dropped one line and invented another has as many rows; position would pair every later line wrongly."""
    from diga.element import match_rows
    cols = [{"id": "label"}, {"id": "v"}]
    names = ["Allemagne", "Belgique", "Espagne", "France", "Italie", "Suisse", "Total"]
    st = {"columns": cols, "rows": {f"r{i:03d}": {"label": n, "v": str(i)} for i, n in enumerate(names)}}
    shifted = names[:2] + names[3:] + ["Autres pays"]          # Espagne dropped, a line invented at the end
    other = {"columns": cols, "rows": [{"id": f"x{i:03d}", "cells": {"label": n, "v": "1"}} for i, n in enumerate(shifted)]}
    m = match_rows(st, other)
    assert m["r003"] == "x002" and m["r006"] == "x005" and "r002" not in m
    same = {"columns": cols, "rows": [{"id": f"x{i:03d}", "cells": {"label": n, "v": "1"}} for i, n in enumerate(names)]}
    assert match_rows(st, same)["r002"] == "x002"


def test_quality_does_not_count_a_failed_first_try_as_skipped_rows(library, tmp_path, capsys):
    """R26: a blank first try that was replaced is said once as a failed try; the first real reading is judged."""
    f1, f2 = tmp_path / "a.txt", tmp_path / "b.txt"
    f1.write_text("x | _ | _\n", encoding="utf-8")
    f2.write_text("\n".join(f"Row{i} | {i}1 | {i}2" for i in range(1, 7)) + "\n", encoding="utf-8")
    assert run("import", "book/p1/t5", str(f1), "--lines", "--columns", "label,a,b", "--method", "vlm try") == 0
    assert run("import", "book/p1/t5", str(f2), "--lines", "--columns", "label,a,b", "--method", "typed", "--adopt", "the try was blank") == 0
    capsys.readouterr()
    run("quality", "book")
    out = capsys.readouterr().out
    assert "first try failed" in out and "rows missing" not in out


# ---- project step 14: long improve runs ------------------------------------------------------------------

def test_improve_records_first_is_locked_and_rechecks_only_what_changed(library, tmp_path, capsys):
    H, args = _two_improve_records(library, tmp_path)
    ev = H.events("book")
    imp = [e for e in ev if e["event"] == "improved"]
    res = [e for e in ev if e["event"] == "improved_result"]
    assert len(imp) == 1 and imp[0]["recheck"] == {"pending": True}           # recorded before the long part
    assert len(res) == 1 and res[0]["step_at"] == imp[0]["at"] and res[0]["recheck"]["units"] == 1
    # the unit passed at `done`: the recheck does not run it again while nothing on its pages changed
    assert res[0]["recheck"]["skipped"] == 1 and res[0]["recheck"]["run"] == 0
    capsys.readouterr()
    run("harness", "recheck", "book")
    assert "unchanged since it passed" in capsys.readouterr().out
    run("note", "book/p1/t7/r001/maize", "--text", "a change on the page")
    run("harness", "recheck", "book")
    assert "unit t7 passes" in capsys.readouterr().out                       # its page changed: run again
    run("harness", "recheck", "book", "--full")
    assert "unit t7 passes" in capsys.readouterr().out
    # a second copy while one runs is refused
    with H.improve_lock("book"):
        with pytest.raises(H.Busy):
            with H.improve_lock("book"):
                pass
        assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "x", "--result", "y", "--no-reading-trial-because", "t") == 1
        assert "already running" in capsys.readouterr().err
    with H.improve_lock("book"):           # freed when the holder ends
        pass


def test_identity_counts_dots_as_nothing_and_a_failing_line_with_dots_as_unknown():
    from diga import checks
    st = {"columns": [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "t"}],
          "rows": {"r001": {"label": "x", "a": "1", "b": "...", "t": "1"}, "r002": {"label": "y", "a": "2", "b": "3", "t": "5"},
                   "r003": {"label": "z", "a": "2", "b": "...", "t": "7"}}}
    r = checks.check_identity(st, "t = a + b")
    assert r["checked"] == 2 and r["unknown"] == 1 and not r["bad"]
    st["rows"]["r002"]["t"] = "6"
    assert [b["row"] for b in checks.check_identity(st, "t = a + b")["bad"]] == ["r002"]


def test_check_recomputes_a_printed_percentage_and_leaves_out_a_year_column(library, tmp_path, capsys):
    f = tmp_path / "p.txt"
    f.write_text("^1 Jaar / Year = year\n^1 Procentsgewijze toe- of afneming / Percentage of increase = pct\n"
                 "A | 1939 | 110 | 100 | +10,00\nB | 1938 | 220 | 200 | +10,00\nC | 1937 | 330 | 300 | +12,00\nD | 1936 | 105 | 100 | +5,00\n"
                 "{total} T | 1939 | 765 | 700 | +9,29\n", encoding="utf-8")
    run("import", "book/p1/pc", str(f), "--lines", "--columns", "label,year,v1939,v1938,pct", "--method", "typed")
    capsys.readouterr()
    run("check", "book/p1/pc")
    out = capsys.readouterr().out
    assert "column pct = 100 x (v1939 - v1938) / v1938" in out and "pc/r003/pct: printed 12.0, computed 10.0" in out
    assert "year" not in out.split("placement")[0].replace("Year", "")      # the year column is never summed


def test_a_dash_table_is_not_warned_as_single_characters(capsys):
    from diga import cli
    cols = [{"id": "label"}] + [{"id": f"c{i}"} for i in range(5)]
    rows = [{"id": f"r{k}", "cells": {"label": "x", **{f"c{i}": ("—" if i else "12") for i in range(5)}}} for k in range(20)]
    cli._warn_shape(cols, rows)
    assert "single character" not in capsys.readouterr().out
    rows = [{"id": f"r{k}", "cells": {"label": "x", **{f"c{i}": "7" for i in range(5)}}} for k in range(20)]
    cli._warn_shape(cols, rows)
    assert "single character" in capsys.readouterr().out


def test_structure_backfill_lists_done_tables_with_no_header(library, tmp_path, capsys):
    H, args = _two_improve_records(library, tmp_path)
    capsys.readouterr()
    assert run("structure", "book", "--backfill") == 0
    out = capsys.readouterr().out
    assert "1 tables of done units: 0 recorded, 0 said to have no head; 1 to backfill" in out and "book/p1/t7" in out
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    capsys.readouterr()
    run("structure", "book")
    assert "1 recorded, 0 said to have no head; 0 to backfill" in capsys.readouterr().out


def test_structure_backfill_counts_a_table_said_to_have_no_head_as_settled(library, tmp_path, capsys):
    """A table whose print was said to have no head (`header --none`) is settled, as hand-in's faithful check has it: counted, not
    listed. A head recorded before the statement is cleared; one recorded after it stands (event order)."""
    from diga.element import Element
    H, _ = _two_improve_records(library, tmp_path)
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    assert el.state()["header"]
    assert run("header", "book/p1/t7", "--none", "a list of lines, no head printed") == 0
    assert el.state()["header"] == []
    b = H.structure_backfill("book")
    assert (b["tables"], b["recorded"], b["said_none"], b["todo"]) == (1, 0, 1, [])
    capsys.readouterr()
    run("structure", "book", "--backfill")
    assert "0 recorded, 1 said to have no head; 0 to backfill" in capsys.readouterr().out
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0     # header_none, then header_cell: the cell is the head
    assert [h["text"] for h in el.state()["header"]] == ["Maize"]
    b = H.structure_backfill("book")
    assert (b["recorded"], b["said_none"], b["todo"]) == (1, 0, [])


def test_header_none_clears_a_whole_header_and_a_later_header_sets_it_again(library):
    """In event order: header, header_none (the head is cleared), header (set again); no header_none: the head stands as recorded."""
    el = Element(lib.Ref.parse("book/p1/t7"))
    cell = {"text": "Maize", "cols": ["maize"], "levels": [1, 1]}
    el.set_header([cell], "test")
    assert el.state()["header"] == [cell]
    el._append("header_none", "test", reason="no head printed")
    assert el.state()["header"] == []
    el.set_header([cell], "test")
    assert el.state()["header"] == [cell]


def test_a_harness_section_written_under_its_line_is_read_and_each_report_is_filed(library, capsys, monkeypatch):
    """c035 (TDC imp-038-041, imp-042-045), fao-crops-1953 c003: 'harness:' alone on its line with bullets and a table under it was
    read as saying nothing; c059: a unit that had filed once never had a later report listed, and a refresh run's own complaint
    counted the unit's accepted report as filed."""
    from diga import harness as H
    rep = "# Report\nwork\n\nharness:\n- **Time.** 49 min\n\n| Part | Min |\n|---|---|\n| pins | 3 |\n- In the way: pin boxed names off\n\n## After\nnot this\n"
    assert H.report_harness(rep) == ["- **Time.** 49 min\n| Part | Min |\n|---|---|\n| pins | 3 |\n- In the way: pin boxed names off"]
    assert H.report_harness("harness: nothing\n") == [] and H.report_harness("harness: one line\nmore") == ["one line\nmore"]
    done = lambda at, run, text: H.lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "u1", "at": at, "by": "t",
                                                                                    "run": run, "report": f"x\nharness: {text}\n"})
    done("2026-11-28T01:00:00+00:00", "20261128T000000-u1-aaaa", "first")
    assert [r["text"] for r in H.unfiled_reports("book")] == ["first"]
    monkeypatch.setenv("DIGA_RUN", "20261128T020000-step-bbbb")          # the book step files it
    monkeypatch.setattr("diga.runner.active_run", lambda: (None, None))
    monkeypatch.setattr("diga.runner.gate_check", lambda *a, **k: None)       # the run's token is not what this tests
    assert run("complaints", "book", "--file", "u1", "--text", "pin boxed names off the print") == 0
    assert run("complaints", "book", "--file", "u1", "--text", "a second cause from the same report") == 0
    assert H.unfiled_reports("book") == []
    # a refresh run of the unit files its own complaint before its report: the next report of the unit is still unfiled
    monkeypatch.setenv("DIGA_RUN", "20261128T030000-u1-cccc")
    done("2026-11-28T03:30:00+00:00", "20261128T030000-u1-cccc", "refresh: something")
    done("2026-11-28T04:00:00+00:00", "20261128T040000-u1-dddd", "second report")
    assert run("complaints", "book", "--file", "u1", "--text", "the refresh run's own") == 0
    assert [r["text"] for r in H.unfiled_reports("book")] == ["second report"]
    capsys.readouterr()
    assert run("complaints", "book", "--unfiled") == 0
    assert "u1 (report of 2026-11-28T04:00): second report" in capsys.readouterr().out
    # a report from before per-report filing stays counted by its unit, as it was
    H.lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "u2", "at": "2026-11-20T00:00:00+00:00", "by": "t",
                                                       "report": "harness: old"})
    H.lib.append_jsonl(H.complaints_path("book"), lambda ex: {"event": "new", "id": "c099", "unit": "u2", "text": "x", "at": "2026-11-19T00:00:00+00:00",
                                                             "by": "t", "run": "20261119T000000-u2-eeee"})
    assert [r["unit"] for r in H.unfiled_reports("book")] == ["u1"]


def test_complaints_file_with_nothing_says_why(library, capsys):
    """TDC step: `complaints --file UNIT` with its --text left out recorded 'nothing to file' in silence. Nothing to file is said
    with --nothing and a why; neither is refused, and nothing is recorded."""
    from diga import harness as H
    assert run("complaints", "book", "--file", "t7") == 1
    assert run("complaints", "book", "--file", "t7", "--nothing", "ok") == 1
    assert not [e for e in lib.read_jsonl(H.complaints_path("book")) if e["event"] == "nothing"]
    assert run("complaints", "book", "--file", "t7", "--nothing", "its harness line names no gap: the run went as briefed") == 0
    e = [e for e in lib.read_jsonl(H.complaints_path("book")) if e["event"] == "nothing"][-1]
    assert e["unit"] == "t7" and e["why"].startswith("its harness line")


def test_decide_help_names_every_claim_an_agent_can_give(capsys):
    """c046 (TDC): the refusals and docs/review.md send agents to --settled-by untold:, which decide --help did not name."""
    with pytest.raises(SystemExit):
        cli.main(["decide", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    for claim in ("sum:", "same:", "rate:", "ratio:", "read:", "untold:"):
        assert claim in out, claim


def test_check_leaves_the_last_doubt_of_a_held_cell_open(library):
    # tdc-fr-1867-1876-p1 c028: pdf 21 r032/1873 held '1,?72' kept no open doubt once check closed its check:pin doubt
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("fix", "book/p1/t7/r001/cassava", "--to", "?", "--seen", "? (blot)", "--reason", "blotted") == 0
    for i in el.open_issues("r001", "cassava"):
        el.resolve(i["id"], "closes now", "test")
    held = el.issue("r001", "cassava", "a doubt a check raised", "test", found_by="check:sum")
    plain = el.issue("r001", "rice", "a doubt a check raised", "test", found_by="check:sum")
    run("check", "book/p1/t7")
    st = el.state()
    assert st["issues"][held["id"]]["open"] and not st["issues"][plain["id"]]["open"]
