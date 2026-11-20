"""R110: a doubt that print elsewhere in the book would settle remembers that place, and comes back when it is read.

Shaped like the case that asked for it (tabgencom-fr-1928-p1 pdf 62, imp r032/c02, Bois communs, 'U.R.S.S.' imports): the table holds
104.423, the OCR reads 101.421, a 600 dpi crop does not tell, and the decision said 'the Bois communs product table (by country) is not
yet read here and would settle it'. The book's map has the section Bois communs at pdf 194 (here pdf 3)."""
import argparse

import pytest

from diga import cli, harness as H, lib, refresh as R, runner, timeline, waits as W
from diga.element import Element

from tests.test_progress import clock  # noqa: F401  (the fixture)
from tests.test_runner import as_agent, book  # noqa: F401  (the fixture)

HARNESS = """[book]
slug = "book"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
coverage_no_unheld_lines = false
no_open_issues_without_decision = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "u1"
title = "Imports by country, pdf 1"
pages = [1]
[[unit]]
id = "u2"
title = "pdf 2"
pages = [2]
[[unit]]
id = "u3"
title = "Bois communs by country, pdf 3"
pages = [3]
"""
# R114: what the crop showed is a field; the words keep what no field holds (the 169-character record of pdf 62 is refused now)
DECISION = "not settled from this copy; the Bois communs product table (by country) is not yet read here and would settle it"
CROP = ("--crop", "600:'10?.42?', the 3rd and last digits broken")


def run(*argv):
    return cli.main(list(argv))


@pytest.fixture
def wbook(book, tmp_path):  # noqa: F811
    H.path("book").write_text(HARNESS)
    f = tmp_path / "imp.csv"
    f.write_text("pays,c02\nBois communs T. mét.,104.423\nCafé,2.311\n")
    assert run("import", "book/p1/imp", str(f), "--method", "typed by hand") == 0
    assert run("name", "book/p1/imp", "--ours", "Importations · U.R.S.S.") == 0
    assert run("map-add", "book", "--kind", "section", "--title", "Bois communs", "--pdf-pages", "3", "--basis", "the PDF's bookmarks") == 0
    assert run("map-add", "book", "--kind", "section", "--title", "Cafés", "--pdf-pages", "2", "--basis", "the PDF's bookmarks") == 0
    return tmp_path


def _imp():
    return Element(lib.Ref.parse("book/p1/imp"))


def _accept(unit):
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "at": lib.now(), "by": "test", "unit": unit})


def _read_p3(tmp_path):
    f = tmp_path / "bois.csv"
    f.write_text("pays,cg_brut\nU. R. S. S.,104.423\nTotal,104.423\n")
    assert run("import", "book/p3/bois", str(f), "--method", "typed by hand") == 0


def _items(unit="u1"):
    _, st, _ = H.state("book")
    return [it for it in R.checklist("book", st[unit]["unit"])["items"] if it["kind"] == "waits"]


def test_a_doubt_left_waiting_on_an_unread_page_comes_back_when_it_is_read(wbook, clock, capsys):  # noqa: F811
    assert run("decide", "book/p1/imp/r001/c02", "--decision", DECISION, *CROP, "--use", "104.423", "--why", "look-alike",
               "--evidence", "close-look", "--waits-on", "p3:Bois communs, imports by country (U.R.S.S.)") == 0
    assert "when that place is read, the doubt goes back" in capsys.readouterr().out
    i = next(iter(_imp().state()["issues"].values()))
    assert i["open"] and i["waits_on"][0]["ref"] == "book/p3" and i["waits_on"][0]["what"].startswith("Bois communs")
    ws = W.waiting("book")
    assert len(ws) == 1 and ws[0]["unread"] and not ws[0]["due"]
    line = W.status_line("book")
    assert "1 open doubts wait on 1 places not read yet: p3 (1)" in line and "come back" not in line
    assert not _items()                                    # nothing to do while the place is not read
    _accept("u1")
    brief = runner.unit_brief("book", H.load("book")["unit"][3], H.load("book"))
    assert "wait on these pages" in brief and "p3 (Bois communs" in brief     # the unit that reads p3 is told
    # pdf 3 is read later (another unit, any time after): the doubt comes back to u1's refresh list
    _read_p3(wbook)
    ws = W.waiting("book")
    assert ws[0]["due"] and not ws[0]["unread"]
    its = _items()
    assert len(its) == 1 and "waits on p3" in its[0]["what"] and "--settled-by same:" in its[0]["fix"]
    assert "1 come back" in W.status_line("book")
    lines = R.waits_lines("book", H.load("book")["unit"][1])
    assert lines and "waits on p3" in lines[0]
    # looked again: settled with the place read there, or decided again saying what it shows; then it is off the list
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "pdf 3 prints the U.R.S.S. line as 104.423", "--use", "104.423",
               "--cites", "p3/bois/r001/cg_brut") == 0
    assert not _items() and not W.waiting("book")[0]["due"]
    assert W.status_line("book") is None


def test_accepting_the_unit_that_holds_the_page_brings_it_back_too(wbook, clock):  # noqa: F811
    assert run("flag", "book/p1/imp/r001/c02", "--reason", "10?.42?: broken digits", "--why", "look-alike",
               "--waits-on", "p3") == 0
    assert W.waiting("book")[0]["unread"]
    _accept("u3")                         # a unit holding pdf 3 accepted (its reading may predate the wait)
    assert W.waiting("book")[0]["due"] and _items()


def test_a_place_already_read_is_settled_with_or_cited_not_waited_on(wbook, capsys):
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--why", "look-alike", "--waits-on", "p2/t8") == 1
    err = capsys.readouterr().err
    assert "is read" in err and "--settled-by same:p2/t8" in err and "--cites p2/t8" in err
    _accept("u2")
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--why", "look-alike", "--waits-on", "p2") == 1
    assert "its unit u2 is accepted" in capsys.readouterr().err
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--why", "look-alike", "--waits-on", "p1/imp") == 1
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--why", "look-alike", "--waits-on", "p9") == 1
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--why", "look-alike", "--waits-on", "Bois communs") == 1
    assert not _imp().state()["issues"]                        # nothing written by a refused command
    # a restoration by evidence waits on nothing
    assert run("decide", "book/p1/imp/r001/c02", "--decision", "x", "--use", "104.423", "--why", "look-alike", "--evidence", "elsewhere",
               "--waits-on", "p3", "--settled-by", "same:p2/t8/r001/maize") == 1
    assert "waits on nothing" in capsys.readouterr().err


def test_hold_records_the_place_too(wbook):
    assert run("hold", "book/p1/imp/r001/c02", "--to", "10?.42?", "--seen", "10?.42? broken", "--use", "104.423", "--why", "look-alike",
               "--evidence", "close-look", "--decision", DECISION, *CROP, "--waits-on", "p3/bois:the U.R.S.S. line") == 0
    i = [i for i in _imp().state()["issues"].values() if i["open"]][0]
    assert i["waits_on"][0]["ref"] == "book/p3/bois" and i["waits_on"][0]["element"] == "bois"
    said = [s["text"] if isinstance(s, dict) and "text" in s else str(s) for s in timeline.steps("book/p1/imp")["steps"]]
    assert any("waits on pdf 3 (the U.R.S.S. line)" in t for t in said)


def test_words_that_say_another_place_would_settle_are_listed_and_backfilled(wbook, clock, capsys):  # noqa: F811
    # the case as it was left: a decision in words, no place recorded
    assert run("decide", "book/p1/imp/r001/c02", "--decision", DECISION, *CROP, "--use", "104.423", "--why", "look-alike", "--evidence", "close-look") == 0
    out = capsys.readouterr().out
    assert "your words say print elsewhere would settle this" in out and "dig-a map book --for" in out
    s = W.said("book")
    assert len(s) == 1 and s[0]["pages"] == [] and s[0]["words"] == "product table"
    its = _items()
    assert len(its) == 1 and its[0].get("key") and "dig-a map book --for" in its[0]["fix"]
    assert "the map: m001 'Bois communs' pdf 3" in its[0]["what"] or "m001" in " ".join(its[0]["every"])
    # a doubt whose words name the page: the backfill records it, dated from the words; read since, it comes back at once
    assert run("flag", "book/p1/imp/r002/c02", "--reason", "2.31?: the Cafés table, pdf 2, not yet read, would settle it",
               "--why", "faint") == 0
    assert run("flag", "book/p1/imp/r002/pays", "--reason", "compare with the summary tables (pdf 2-3): not yet read", "--why", "faint") == 0
    res = W.backfill("book")
    assert [x["issue"] for x in res["structured"]] == ["i002"] and res["structured"][0]["place"] == "book/p2"
    assert {x["issue"] for x in res["left"]} == {"i001", "i003"}          # no page named; two pages named (a range)
    assert not res["structured"][0]["due"]
    assert run("waits", "book", "--backfill", "--write") == 0
    i2 = _imp().state()["issues"]["i002"]
    assert i2["waits_on"][0]["since"] == i2["at"] and i2["waits_on"][0]["ref"] == "book/p2"
    assert W.backfill("book")["structured"] == []                     # once
    f = wbook / "cafes.csv"
    f.write_text("pays,cg\nU. R. S. S.,2.311\n")
    assert run("import", "book/p2/cafes", str(f), "--method", "typed by hand") == 0
    assert any(w["due"] and w["issue"] == "i002" for w in W.waiting("book"))


def test_the_map_names_where_to_look(wbook, capsys):
    got = W.map_for("book", lib.Ref.parse("book/p1/imp/r001/c02"))
    assert got["label"].startswith("Bois communs") and got["entries"][0]["title"] == "Bois communs" and got["entries"][0]["pages"] == [3]
    assert got["entries"][0]["read"] == {3: []} and got["entries"][0]["accepted"] == []
    assert run("map", "book", "--for", "p1/imp/r001/c02") == 0
    out = capsys.readouterr().out
    assert "Bois communs   pdf 3   [pdf 3: not read]" in out and "dig-a see" in out
    assert run("map", "book", "--for", "p1/imp/r002") == 0             # Café / Cafés
    assert "Cafés" in capsys.readouterr().out


def test_a_unit_may_read_the_region_its_doubt_waits_on(wbook, tmp_path, monkeypatch):
    """The run gate lets a unit make the element of another page a doubt on its pages waits on (as a printed reference's target),
    and nothing else there."""
    monkeypatch.delenv("DIGA_MAINTAINER")
    f = tmp_path / "bois.csv"
    f.write_text("pays,cg_brut\nU. R. S. S.,104.423\n")
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            seen["before"] = run("import", "book/p3/bois", str(f), "--method", "typed")
            assert run("decide", "book/p1/imp/r001/c02", "--decision", DECISION, *CROP, "--why", "look-alike", "--waits-on", "p3/bois:U.R.S.S.") == 0
            try:
                runner.gate_check(argparse.Namespace(cmd="read", ref="book/p3", name="bois"), [])
                seen["read"] = 0
            except lib.FolioError:
                seen["read"] = 1
            seen["after"] = run("import", "book/p3/bois", str(f), "--method", "typed")
            seen["other"] = run("import", "book/p3/other", str(f), "--method", "typed")
        return 1

    runner.run_one("book", "u1", launcher=agent, say=lambda *a: None)
    assert seen == {"before": 1, "read": 0, "after": 0, "other": 1}
    assert "--waits-on" in runner.rules({"kind": "unit", "slug": "book", "unit": "u1", "id": "r", "model": "m",
                                                                           "by": "b", "dir": "/tmp/x"})
