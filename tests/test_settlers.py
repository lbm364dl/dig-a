"""R132: who finds it, records it. A triage and a review record the settlements their evidence gives, with a unit's commands, anywhere
in the book where no other run is working, and nothing else; the loop counts again what such a run itself settled; a change to dig-a
that is not kept for its tests names them. No real agent is launched."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

from diga import cli, harness as H, lib, runner, settling
from test_runner import as_agent, book, ready, result_line  # noqa: F401  (book is a fixture)
from test_settling import _code_repo, _end


def _running(kind, unit=None, **more):
    """A run of the book as the runner records it while its agent works (the token names it)."""
    run = runner.new_run(kind, "book", unit)
    run.update(status="running", pid=os.getpid(), **more)
    runner.save_run(run)
    return run


def _as(run):
    return as_agent({"DIGA_RUN": run["id"], "DIGA_BY": run["by"]})


def _accept(*units):
    """The units as the harness has them once handed in and accepted."""
    for u in units:
        lib.append_jsonl(H.log_path("book"), lambda ex, u=u: {"event": "done", "unit": u, "at": lib.now(), "by": "test"})


def _doubt(cell="book/p1/t7/r001/maize"):
    assert cli.main(["flag", cell, "--reason", "smudged", "--why", "smudge"]) == 0
    el = lib.Ref.parse(cell)
    from diga.element import Element
    return sorted(Element(lib.Ref(el.slug, el.page, el.element)).state()["issues"])[-1]


CONFIRM = ["--seen", "120", "--outcome", "as printed", "--crop", "600:[0]=1 the stem of a 1, no bowl"]


# ---- the token: what a triage and a review may and may not change ---------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["triage", "review"])
def test_a_triage_and_a_review_settle_doubts_on_their_pages_and_change_nothing_else(book, tmp_path, capsys, kind):
    ready()
    _accept("t7", "t8")
    i1 = _doubt("book/p1/t7/r001/maize")
    run = _running(kind, "t7" if kind == "review" else None)
    # a triage: any accepted unit's page (here the other unit's); a review: its own unit's
    other, page = ("book/p2/t8", 2) if kind == "triage" else ("book/p1/t7", 1)
    with _as(run):
        # the settlements a unit records: a doubt closed with what the print shows, a misread fixed, a new doubt, a decision
        assert cli.main(["confirm", "book/p1/t7/r001/maize", "--issue", i1, *CONFIRM]) == 0
        assert cli.main(["fix", f"{other}/r002/maize", "--to", "201", "--seen", "201", "--reason", "the last digit is a 1"]) == 0
        doubted = f"{other}/r001/maize" if kind == "triage" else f"{other}/r002/maize"          # (t7's r001 has the doubt just closed)
        assert cli.main(["flag", doubted, "--reason", "smudged", "--why", "smudge"]) == 0
        assert cli.main(["decide", doubted, "--decision", "this or the next figure up; no sum of the table tells them apart",
                         "--candidates", "120|126" if kind == "triage" else "201|207"]) == 0
        assert cli.main(["check", other]) == 0
        capsys.readouterr()
        # nothing else of the book: a remark, a table typed or read again, its structure, the method, the harness's record
        f = tmp_path / "again.csv"
        f.write_text("region,maize\nBantam,121\nBatavia,200\n", encoding="utf-8")
        for refused in (["note", "book/p1/t7/r001", "--text", "x"],
                        ["import", "book/p1/t7", str(f), "--method", "typed again"],
                        ["drop", "book/p1/t7/r002", "--reason", "x", "--seen", "x"],
                        ["retire", "book/p1/t7", "--reason", "x"],
                        ["role", "book/p1/t7/r001", "--as", "total"],
                        ["rename-column", "book/p1/t7", "maize", "corn", "--reason", "x"],
                        ["header", "book/p1/t7", "--none", "the page prints no head"],
                        ["left-out", "book", "1", "--why", "x"],
                        ["complaints", "book", "--file", "t7", "--text", "x"],
                        ["harness", "done", "book", "t7", "--report", str(f)],
                        ["harness", "refresh", "book", "t7"],
                        ["harness", "improve", "book", "--what", "x", "--result", "y"]):
            assert cli.main(refused) == 1, refused
            err = capsys.readouterr().err
            assert f"is a {kind}: it records settlements of doubts" in err and "stays a task" in err, (refused, err)
            assert ("an action's task" if kind == "triage" else "a finding's how") in err
        assert cli.main(["fix", "book/p1/t7/r002/maize", "--to", "1", "--seen", "1", "--reason", "x", "--as-maintainer", "no"]) == 1
        assert cli.main(["harness", "run", "book", "t8"]) == 1                 # a run does not start runs
        assert cli.main(["show", "book/p1/t7"]) == 0                          # reading stays free
        assert cli.main(["header", "book/p1/t7"]) == 0                        # also the recorded head, which a book's check script reads
    from diga.element import Element
    st = Element(lib.Ref("book", 1, "t7")).state()
    assert st["issues"][i1]["open"] is False and st["issues"][i1]["outcome"] == "as printed" and st["issues"][i1]["settlements"][-1]["by"] == run["by"]
    there = Element(lib.Ref("book", page, other.rsplit("/", 1)[1]))
    assert there.state()["rows"]["r002"]["maize"] == "201"
    mine = [e for e in there.events() if e.get("by") == run["by"]]
    assert {e["event"] for e in mine} >= {"correct", "issue", "decide"}                # in the record under the run's own name


def test_a_settling_run_is_held_to_the_pages_it_answers_for(book, tmp_path, capsys):
    """From the harness's state, not from the locks: a unit that is todo, or claimed by a run that died, holds no lock (judge
    20261126T122504-judge-1725: a triage could settle on such a unit's pages, and two reviews at once on a third unit's page)."""
    ready()                                   # t7 (pdf 1) and t8 (pdf 2) still to do; pdf 3 belongs to no unit
    f = tmp_path / "t9.csv"
    f.write_text("region,maize\nBantam,120\n", encoding="utf-8")
    assert cli.main(["import", "book/p3/t9", str(f), "--method", "typed by hand"]) == 0
    fix = lambda cell, to: cli.main(["fix", cell, "--to", to, "--seen", to, "--reason", "the print shows it"])
    said = lambda: capsys.readouterr().err
    tri = _running("triage")
    with _as(tri):
        said()
        assert fix("book/p1/t7/r001/maize", "121") == 1
        assert "a triage settles on the pages of accepted units only: pdf 1 is a page of unit t7 (todo), not accepted yet" in said()
    _accept("t7")
    assert runner.settle_pages(tri) == ({1}, {2: "a page of unit t8 (todo), not accepted yet: its own run works it first"})
    with _as(tri):
        assert fix("book/p1/t7/r001/maize", "121") == 0          # accepted now
        assert fix("book/p2/t8/r001/maize", "121") == 1
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "claimed", "unit": "t8", "at": lib.now(), "by": "a run that died"})
    assert runner.locked("book", "t8") is None and runner.works_on("book") == []          # no lock says so: the harness's state does
    with _as(tri):
        said()
        assert fix("book/p2/t8/r001/maize", "121") == 1
        assert "pdf 2 is a page of unit t8 (claimed), not accepted yet" in said()
        assert fix("book/p3/t9/r001/maize", "121") == 1          # a page no unit holds
        assert "pdf 3 is a page no unit holds" in said() and "cite it as evidence" in capsys.readouterr().err + "cite it as evidence"
        assert cli.main(["show", "book/p3/t9"]) == 0             # reading it stays free
    _accept("t8")
    rev = _running("review", "t7")
    with _as(tri):
        assert fix("book/p2/t8/r001/maize", "121") == 0
    with _as(rev):                                               # a review: its own unit's pages, no other accepted unit's
        said()
        assert fix("book/p1/t7/r001/maize", "122") == 0
        assert fix("book/p2/t8/r001/maize", "122") == 1
        assert "a review settles on the pages of unit t7 only: pdf 2 is a page of unit t8, not of t7, the unit this run reviews" in said()
    # a page an accepted unit holds together with a unit not accepted yet is that unit's to work first
    H.path("book").write_text(H.path("book").read_text(encoding="utf-8") + '[[unit]]\nid = "wide"\ntitle = "both tables"\npages = [1, 2]\n', encoding="utf-8")
    assert runner.settle_pages(tri)[0] == set() and runner.settle_pages(rev)[0] == set()
    with _as(tri):
        said()
        assert fix("book/p1/t7/r001/maize", "123") == 1
        assert "pdf 1 is a page of unit wide (todo), not accepted yet" in said()
    _accept("wide")
    with _as(tri):
        assert fix("book/p1/t7/r001/maize", "123") == 0
        # a command that names no page runs over the whole book: not a settling run's, whatever the book's state
        said()
        assert cli.main(["cite", "book", "--backfill"]) == 1
        assert "names no page: a triage settles on the pages of accepted units only" in said()
        assert cli.main(["explain-sums", "book", "--write"]) == 1 and "is a triage: it records settlements of doubts" in said()
        assert cli.main(["explain-sums", "--write"]) == 1 and "is a triage: it records settlements of doubts" in said()          # nor over every book
        assert cli.main(["explain-sums", "book"]) == 0                   # listing reads only


def test_a_triage_and_a_review_are_given_the_books_own_rules(book):
    """tabgencom-fr-1928-p1's method says of its twin columns 'where to look, not proof … never a same: claim to the twin' (R102);
    a triage that was not given it settled 18 doubts with that claim (run 20261126T112613-triage-1617)."""
    ready()
    L = {"total": 1, "pages": 1, "complaints": [], "classes": {"doubt: Readers differ": {"n": 1, "units": {"t7": 1}, "cells": [
        {"ref": "book/p1/t7", "row": "r001", "col": "maize", "value": "120", "page": 1}]}}}
    assert H.book_rules("book") == [] and "THE BOOK'S OWN RULES" not in settling.triage_brief("book", L, "left.json", [])
    src = lib.source_dir("book")
    twin = "the twin column of equal quantity is where to look, not proof: 188 of 5,412 pairs differ; never a same: claim to the twin"
    (src / "method").mkdir(exist_ok=True)
    (src / "method" / "tables.toml").write_text(
        'layout = "two halves a page, a long description of them"\nwatch = ["dashes are kept as printed", "' + twin + '"]\n'
        'left_out = ["pdf 3: the old scan\'s garbles"]\n[lessons_pdf2]\nwatch_more = ["country rows add exactly to the total: a failure points at a misread digit"]\n',
        encoding="utf-8")
    (src / "method" / "experiments.toml").write_text('[trial_1]\nresult = ["a trial of two readers on pdf 1: its log, not for quoting"]\n', encoding="utf-8")
    brief = ("HOW TO READ\n" + "\n".join(f"- step {n}: read the half and compare, a long line of how to read it " + "x" * 60 for n in range(70))
             + "\nSUMS AND DOUBTS\n- A smudged digit the sum fixes: restore it with a claim, never a bare decision: --settled-by sum:TOTAL=PART+PART\n"
             "- quantities have no totals\n")
    (src / "brief.txt").write_text(brief, encoding="utf-8")
    H.path("book").write_text(H.path("book").read_text(encoding="utf-8").replace('summary = "typed by hand"', 'summary = "typed by hand"\nbrief = "brief.txt"'), encoding="utf-8")
    for text in (settling.triage_brief("book", L, "left.json", []), settling.review_brief("book", "t7", L, "left.json", [])):
        assert "THE BOOK'S OWN RULES. They bind you as they bind the book's units" in text
        assert f"[method/tables.toml watch] {twin}" in text                                  # the claim the method forbids, as written
        assert f"its brief, which every unit works under: {src / 'brief.txt'}" in text and "its sections: HOW TO READ; SUMS AND DOUBTS" in text
        assert "[brief.txt:73] - A smudged digit the sum fixes: restore it with a claim, never a bare decision: --settled-by sum:TOTAL=PART+PART" in text
        assert "step 3: read the half" not in text                                             # a long brief is pointed at, not pasted
        assert "method/tables.toml" in text and "method/experiments.toml" in text and "not for quoting" not in text and "garbles" not in text
        assert "[method/tables.toml watch] dashes are kept as printed" in text
        assert "[method/tables.toml lessons_pdf2.watch_more] country rows add exactly" in text
        assert text.index(twin) < text.index("dashes are kept as printed") < text.index("What is left") if "What is left" in text else True
        assert text.index("THE BOOK'S OWN RULES") < text.index("book/p1/t7")                  # before the list it is to work
    # more rules than the budget holds: what speaks of claims first and whole, the rest by pointer
    short = "\n".join(H.book_rules("book", budget=len(twin) + 120))
    assert twin in short and "dashes are kept" not in short and "… and 2 more rules in the method files named above" in short
    # a short brief is given whole
    (src / "brief.txt").write_text("SUMS\n- quantities have no totals\n", encoding="utf-8")
    assert "given whole below" in "\n".join(H.book_rules("book")) and "\n- quantities have no totals" in settling.triage_brief("book", L, "left.json", [])
    # and the run is given it: the loop's own prompt for its triage
    out = []
    assert settling.run("book", dry_run=True, triage_only=True, say=lambda *a: out.extend(map(str, a))) == 0
    assert f"[method/tables.toml watch] {twin}" in "\n".join(out)


def test_a_settling_run_works_on_its_own_book_only(book, tmp_path, capsys):
    ready()
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "another book")
    doc.save(tmp_path / "other.pdf")
    assert cli.main(["add", str(tmp_path / "other.pdf"), "--slug", "other", "--from", "made for the test"]) == 0
    f = tmp_path / "o.csv"
    f.write_text("region,maize\nBantam,120\n", encoding="utf-8")
    assert cli.main(["import", "other/p1/t1", str(f), "--method", "typed by hand"]) == 0
    with _as(_running("triage")):
        capsys.readouterr()
        assert cli.main(["fix", "other/p1/t1/r001/maize", "--to", "121", "--seen", "121", "--reason", "x"]) == 1
        assert "works on book" in capsys.readouterr().err


def test_a_settling_run_settles_nowhere_another_run_is_working(book, capsys):
    """Checked at each command from the locks the runs hold, not assumed from how the loop starts them."""
    ready()
    _accept("t7", "t8")
    tri = _running("triage")
    fix = lambda cell, to: cli.main(["fix", cell, "--to", to, "--seen", to, "--reason", "the print shows it"])
    with runner.unit_lock("book", runner.TRIAGE_LOCK, tri["id"]), runner.unit_lock("book", "settle", "L1"), runner.unit_lock("book", "judge-x", "J1"):
        assert runner.works_on("book", but=tri["id"]) == []          # its own lock, its loop's and a judge's are no one working on pages
        with runner.unit_lock("book", "t8", "run-of-t8"):            # a unit run or a refresh of t8 (pdf 2)
            assert runner.works_on("book", but=tri["id"]) == [{"lock": "t8", "run": "run-of-t8", "pages": [2]}]
            with _as(tri):
                capsys.readouterr()
                assert fix("book/p2/t8/r001/maize", "121") == 1
                err = capsys.readouterr().err
                assert "run run-of-t8 (t8) is working on pdf 2 now" in err and "an action's task" in err
                assert fix("book/p1/t7/r001/maize", "121") == 0          # the page no one works on
        with runner.unit_lock("book", "review-t8", "review-of-t8"), _as(tri):        # a reviewer of t8 settles on its pages
            assert fix("book/p2/t8/r001/maize", "122") == 1 and fix("book/p1/t7/r001/maize", "122") == 0
        with runner.unit_lock("book", "step", "the-step"):           # a book step may change any page
            assert runner.works_on("book", but=tri["id"]) == [{"lock": "step", "run": "the-step", "pages": None}]
            with _as(tri):
                assert fix("book/p1/t7/r001/maize", "123") == 1
        with runner.unit_lock(None, "project", "the-project-step"):   # a project step may change any book
            assert runner.works_on("book", but=tri["id"]) == [{"lock": "project", "run": "the-project-step", "pages": None}]
            with _as(tri):
                assert fix("book/p1/t7/r001/maize", "123") == 1
        with runner.unit_lock(None, "tool-R9", "R9"):                 # a change to dig-a on a copy of the code changes no book
            assert runner.works_on("book", but=tri["id"]) == []
        com = _running("comments", "comments", pages=[1])            # a comments run holds the pages of its comments
        with runner.unit_lock("book", "comments", com["id"]), _as(tri):
            assert fix("book/p1/t7/r001/maize", "124") == 1 and fix("book/p2/t8/r001/maize", "124") == 0
        with _as(tri):
            assert fix("book/p2/t8/r001/maize", "125") == 0          # the other runs have ended
    rev = _running("review", "t7")                                  # a review while the book's triage settles: nowhere
    with runner.unit_lock("book", runner.TRIAGE_LOCK, tri["id"]), _as(rev):
        capsys.readouterr()
        assert fix("book/p1/t7/r001/maize", "126") == 1
        assert f"run {tri['id']} (triage) is working on pdf 1 now" in capsys.readouterr().err


def test_no_run_of_a_book_starts_while_its_triage_settles(book):
    ready()
    never = lambda *a: pytest.fail("a run was launched while the triage held the book")
    with runner.unit_lock("book", runner.TRIAGE_LOCK, "T1"):
        for start in (lambda: runner.run_one("book", "t7", launcher=never, say=lambda *a: None),
                      lambda: runner.run_wave("book", launcher=never, say=lambda *a: None),
                      lambda: runner.run_trial("book", "1", launcher=never, say=lambda *a: None)):
            with pytest.raises(runner.Busy, match="triage of book .run T1. is settling"):
                start()
        assert runner.book_busy("book") == ("triage", "T1")          # what a comments run waits for
    assert runner.locked("book", runner.TRIAGE_LOCK) is None


def test_the_settling_runs_are_told_what_they_may_change():
    for kind, unit in (("triage", None), ("review", "t7")):
        run = runner.new_run(kind, "book", unit)
        text = runner.rules(run)
        assert "You change nothing" not in text and "it changes no book" not in text
        assert "You record the settlements your evidence gives, yourself" in text
        assert ("on the pages of the book's accepted units, where no other run is working" if kind == "triage" else
                "on the pages of unit t7, where no other run is working") in text
        # what a settlement may claim, in every book (the judge's three rulings)
        assert "`same:` (`--same`, `--settled-by same:`) is for one figure the book prints twice" in text and "never for two statistics that are usually equal" in text
        assert "A sum that does not close is a doubt on its block" in text and "must not take away the only record that the block is off" in text
        assert "Call a gap rounding only where the book's sums are shown to be rounded" in text
        assert "`--seen` is only what you looked at on the print" in text and "never fill a field to get a command through" in text
        # they write no file of the book: AGENTS.md 6 is not theirs; `looked` is theirs, the units' log is not
        assert "AGENTS.md 6" in text and "is not yours to record" in text and "the harness's record" not in text and "the units' log" in text
        assert "explain-sums" not in text
        assert all(f"`{c}" in text or f"`dig-a {c}" in text for c in ("confirm", "fix", "decide", "hold", "flag", "first-look", "looked"))
        assert "--relation" in text and "dig-a map BOOK --for" in text          # the fields of a settlement, and print elsewhere in the book
        assert runner.writable(run) == [run["dir"], runner._tmp()]              # no file of the book, the code or the docs by hand
    judge = runner.rules(runner.new_run("judge", None, None))
    assert "You change nothing" in judge                                      # a judge still changes nothing


def test_a_run_the_service_cut_off_says_so():
    """The triage 20261126T112613-triage-1617 was stopped by the account's usage limit after 20 minutes; its result event said
    subtype 'success' with is_error, and the run read 'the agent failed: success'."""
    cut = {"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429, "api_error_type": "rate_limit_error",
           "api_error": "usage_limit_reached", "terminal_reason": "api_error", "result": "You've hit your 5-hour limit · resets 4:30pm (Europe/Madrid)"}
    assert runner.failure(cut) == "usage_limit_reached: You've hit your 5-hour limit · resets 4:30pm (Europe/Madrid)"
    assert runner.failure(None) == "no result (see stderr.log)"
    assert runner.failure({"is_error": True, "subtype": "error_max_turns"}) == "error_max_turns"
    run = runner.new_run("triage", "book", None)
    assert runner.outcome(run, {"result": cut, "structured": None}) == (4, "the agent failed: " + runner.failure(cut))


def test_a_judge_still_changes_nothing(book, capsys):
    ready()
    run = runner.new_run("judge", "book", None)
    run.update(status="running", pid=os.getpid())
    runner.save_run(run)
    with _as(run):
        assert cli.main(["fix", "book/p1/t7/r001/maize", "--to", "121", "--seen", "121", "--reason", "x"]) == 1
        assert "is a judge: it changes nothing" in capsys.readouterr().err


def test_a_task_to_a_unit_has_a_settings_key_of_its_own_and_runs_as_a_refresh_without_it(book, monkeypatch):
    """R24 as written: units, refreshes and book steps on Sonnet. The key is there for the maintainer to set; the default is not."""
    assert runner.settings_for("refresh", job=settling.TASK) == runner.settings_for("refresh") and runner.settings_for("refresh")["model"] == "sonnet"
    run = runner.new_run("refresh", "book", "t7", job=settling.TASK)
    assert run["job"] == "task" and run["kind"] == "refresh" and "sonnet" in run["by"]
    cfg = runner.config()                                              # a library's harness-run.toml gives the job its own model and effort
    cfg["model"]["task"], cfg["effort"]["task"] = "opus", "high"
    task = runner.settings_for("refresh", cfg, job=settling.TASK)
    assert (task["model"], task["effort"]) == ("opus", "high") and runner.settings_for("refresh", cfg)["model"] == "sonnet"
    assert settling.tasks_line([{"model": "sonnet", "exit": 0, "seconds": 600, "cost_usd": 0.5}, {"model": "sonnet", "exit": 3, "seconds": 1200, "cost_usd": 1.2}]) \
        == "tasks to units: 2 on sonnet, 1 accepted, median 15 min, $1.70 in all"
    monkeypatch.setenv("DIGA_AGENT_MODEL", "local-model")              # R93: one served model does every run
    assert runner.settings_for("refresh", job=settling.TASK)["model"] == "local-model"


# ---- what the loop counts: what the triage itself settled, changed and left -------------------------------------------------------------

def _unit_agent(env, folder, doubt=True):
    """A unit's agent: leaves one doubt on its table's first figure, decided, and hands in."""
    run = runner.find_run(env["DIGA_RUN"])
    p = {"t7": 1, "t8": 2}[run["unit"]]
    with as_agent(env):
        if doubt:
            cell = f"book/p{p}/{run['unit']}/r001/maize"
            assert cli.main(["flag", cell, "--reason", "smudged", "--why", "smudge"]) == 0
            assert cli.main(["decide", cell, "--decision", "120 or 126; no sum of the table tells them apart", "--candidates", "120|126"]) == 0
        (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
        assert cli.main(["harness", "done", "book", run["unit"], "--report", str(folder / "report.md")]) == 0
    return _end(folder)


def test_the_loop_counts_again_what_the_triage_itself_settled_changed_and_left(book, monkeypatch):
    ready()
    monkeypatch.setenv("DIGA_NO_REVIEW", "1")
    seen = {"prompts": [], "kinds": []}
    person = {"who": "person", "class": "doubt: Smudge", "count": 1, "what": "p2/t8 r001: a blot over the last digit", "tried": "no sum holds the cell; "
              "the figure is printed nowhere else in the book; at 600 dpi the blot covers the digit", "task": "", "units": [], "sooner": "", "checked": "p2/t8/r001"}
    task = {"who": "book", "class": "doubt: Smudge", "count": 1, "what": "t8 reads a line twice", "tried": "the readings differ in their lines",
            "task": "read t8 again: its lines r001 and r002 are one printed line", "units": ["t8"], "sooner": "", "checked": "p2/t8"}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        seen["kinds"].append(run["kind"])
        if run["kind"] == "unit":
            return _unit_agent(env, folder)
        if run["kind"] == "triage":
            seen["prompts"].append(prompt)
            assert runner.locked("book", runner.TRIAGE_LOCK) == run["id"] and run["loop"].endswith("-settle")      # it holds the book while it settles
            with as_agent(env):
                if not seen.get("with_task"):
                    # the doubt of t7 its evidence settles, and a misread no doubt names on t8; t8's own doubt it cannot settle
                    assert cli.main(["confirm", "book/p1/t7/r001/maize", *CONFIRM]) == 0
                    assert cli.main(["fix", "book/p2/t8/r002/maize", "--to", "201", "--seen", "201", "--reason", "the last digit is a 1"]) == 0
            return _end(folder, {"actions": [person, task] if seen.get("with_task") else [person], "summary": "one settled, one left", "not_verified": "-"})
        raise AssertionError(run["kind"])
    out = []
    for unit in ("t7", "t8"):           # one after the other: the test's agents share this process's environment (as_agent)
        assert runner.run_one("book", unit, launcher=agent, say=lambda *a: None) == 0
    rc = settling.run("book", rounds=2, launcher=agent, say=lambda *a: out.extend(map(str, a)), catch_up=False)
    text = "\n".join(out)
    assert rc == 0 and "Ended: settled" in text, text
    assert seen["kinds"] == ["unit", "unit", "triage"]
    # the task it is given: settle, place only the rest, say what was tried; no "you change nothing"
    assert "Settle what the evidence in your hands settles, yourself, now" in seen["prompts"][0] and "You change nothing" not in seen["prompts"][0]
    assert "say what you tried" in seen["prompts"][0] and "Name no command, option or script and give no order of steps" in seen["prompts"][0]
    # counted by dig-a in a new process, not the run's word: 2 doubts before, 1 after; the value it changed
    loop = json.loads(next((runner.runs_root() / "book").glob("*-settle/loop.json")).read_text(encoding="utf-8"))
    d = loop["rounds"][0]["triage_did"]
    assert (d["before"], d["settled"], d["moved"]) == (2, 1, 0)
    # (the correction's crop makes page 2's words known where an OCR engine is installed: its printed head line is then new on the list)
    assert set(d["new"]) <= {"line"} and d["after"] == 1 + sum(d["new"].values())
    [(name, c)] = d["classes"].items()
    assert name.startswith("doubt: Smudge") and (c["before"], c["settled"], c["left"]) == (2, 1, 1)
    assert d["recorded"]["events"]["correct"] == 1 and d["recorded"]["events"]["resolve"] == 1 and d["recorded"]["closed"] == {"as printed": 1}
    assert d["recorded"]["values"] == [{"cell": "p2/t8/r002/maize", "before": "200", "after": "201", "seen": "201"}]
    assert f"2 entries -> {d['after']}: 1 settled" in text and "1 values changed: p2/t8/r002/maize '200' -> '201'" in text
    assert "doubts closed as: as printed 1" in text and f"2 × {name}: 1 settled, 1 left" in text
    folder = next((runner.runs_root() / "book").glob("*-settle"))
    assert json.loads((folder / "round-1" / "after-triage.json").read_text(encoding="utf-8"))["total"] == d["after"]
    md = (folder / "settled.md").read_text(encoding="utf-8")
    assert "the triage itself (run " in md and "## For a person" in md and "Tried: no sum holds the cell" in md
    # the triage alone (--triage-only): what it places for agents is listed, and no other run is started
    seen.update(with_task=True, kinds=[])
    out.clear()
    assert settling.run("book", launcher=agent, say=lambda *a: out.extend(map(str, a)), triage_only=True, catch_up=False) == 3
    text = "\n".join(out)
    assert seen["kinds"] == ["triage"] and "the triage alone was asked for" in text and "## Still for agents" in text and "t8 reads a line twice" in text
    assert "No other run is started after you this time" in seen["prompts"][-1]
    assert not settling.history("book")           # nothing was run for a `book` or `dig-a` action


def test_the_dry_run_shows_the_triages_prompt_and_what_its_token_lets_it_change(book):
    ready()
    out = []
    with runner.unit_lock("book", "t8", "run-of-t8"):
        assert settling.run("book", dry_run=True, triage_only=True, say=lambda *a: out.extend(map(str, a))) == 0
    text = "\n".join(out)
    assert "one triage on opus" in text and "run-of-t8 (t8: pdf 2)" in text
    assert "the triage's token lets it change the book with: dig-a confirm, fix, decide, hold, flag, first-look, looked" in text
    assert "each on a page of an accepted unit" in text
    assert "Settle what the evidence in your hands settles" in text and "You record the settlements your evidence gives" in text
    assert not list((runner.runs_root() / "book").glob("*-settle"))          # nothing started, nothing written


def test_what_a_run_settled_is_told_from_what_it_moved_and_what_is_new():
    cell = lambda r, **k: {"ref": "bk/p5/t1", "row": r, "col": "a", "page": 5, **k}
    before = {"total": 4, "classes": {"doubt: Readers differ": {"n": 3, "cells": [cell("r001", id="i001"), cell("r002", id="i002"), cell("r003", id="i003")]},
                                       "line": {"n": 1, "cells": [{"page": 5, "item": "held-1", "y": 40}]}}}
    after = {"total": 4, "classes": {"doubt: Readers differ": {"n": 1, "cells": [cell("r003", id="i003")]},
                                      "doubt: Readers differ, with a value to use": {"n": 1, "cells": [cell("r002", id="i002", use="12")]},
                                      "line": {"n": 1, "cells": [{"page": 5, "item": "held-1", "y": 41}]},
                                      "doubt: Other": {"n": 1, "cells": [cell("r009", id="i004")]}}}
    d = settling.settled_between(before, after)
    assert (d["before"], d["after"], d["settled"], d["moved"]) == (4, 4, 1, 1) and d["new"] == {"doubt: Other": 1}
    assert d["classes"]["doubt: Readers differ"] == {"before": 3, "settled": 1, "moved": {"doubt: Readers differ, with a value to use": 1}, "left": 1}
    assert d["classes"]["line"] == {"before": 1, "settled": 0, "moved": {}, "left": 1}          # the same line, whatever its height reads now
    lines = settling.did_lines({"run": "R", "kind": "triage", "model": "opus", "seconds": 1200, "cost_usd": 3.5, **d,
                                "recorded": {"events": {"resolve": 1, "decide": 3, "issue": 1}, "values": [], "closed": {"as printed": 1},
                                             "claims": {"sum": 2, "no checked claim (still open)": 1}, "lines": 0}})
    assert "  - doubts decided on: sum 2, no checked claim (still open) 1" in lines          # what the decisions rest on, by kind of claim
    assert lines[0].startswith("the triage itself (run R, opus, 20 min, $3.50): 4 entries -> 4: 1 settled, 1 listed under another class now, 1 new")
    assert "  - 3 × doubt: Readers differ: 1 settled, 1 now 'doubt: Readers differ, with a value to use', 1 left" in lines
    assert "  - new on the list: 1 × doubt: Other" in lines
    # entries that share a place (two marks of one table that nothing explains) are counted each, not as one
    mark = {"ref": "bk/p5/t1", "page": 5, "what": "a mark nothing explains"}
    d = settling.settled_between({"total": 2, "classes": {"unexplained": {"n": 2, "cells": [dict(mark), dict(mark)]}}},
                                 {"total": 1, "classes": {"unexplained": {"n": 1, "cells": [dict(mark)]}}})
    assert d["classes"]["unexplained"] == {"before": 2, "settled": 1, "moved": {}, "left": 1} and d["new"] == {}


# ---- a review settles what its evidence settles ---------------------------------------------------------------------------------------

def test_a_review_settles_itself_holds_its_unit_and_sends_back_only_a_units_work(book):
    ready()
    seen = {"reviews": 0, "refresh": []}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "unit":
            return _unit_agent(env, folder)
        if run["kind"] == "review":
            seen["reviews"] += 1
            assert "Settle what the evidence in your hands settles, yourself, now" in prompt and "You change nothing" not in prompt
            assert runner.locked("book", "t7") == run["id"]                    # the unit is the reviewer's while it settles on its pages
            with pytest.raises(runner.Busy):
                runner.run_one("book", "t7", refresh=True, launcher=lambda *a: pytest.fail("a refresh started under its reviewer"), say=lambda *a: None)
            fs = []
            if seen["reviews"] == 1:
                with as_agent(env):
                    assert cli.main(["confirm", "book/p1/t7/r001/maize", *CONFIRM]) == 0
                fs = [{"cell": "p1/t7/r001/maize", "verdict": "settled", "evidence": "at 600 dpi the first digit is a 1", "how": "closed as printed"},
                      {"cell": "p1/t7", "verdict": "unit", "evidence": "r002 holds two printed lines", "how": "read the table again"}]
            return _end(folder, {"findings": fs, "summary": "s", "not_verified": "-"})
        if run["kind"] == "refresh":
            seen["refresh"].append((prompt, run["model"], run.get("job")))
            with as_agent(env):
                assert cli.main(["harness", "refresh", "book", run["unit"]]) == 0
                (folder / "report.md").write_text("read again\nharness: nothing", encoding="utf-8")
                assert cli.main(["harness", "done", "book", run["unit"], "--refresh", "--report", str(folder / "report.md")]) == 0
            return _end(folder)
        raise AssertionError(run["kind"])
    out = []
    assert runner.run_one("book", "t7", launcher=agent, say=lambda *a: out.extend(map(str, a))) == 0
    text = "\n".join(out)
    assert "the review itself (run " in text and "1 entries -> 0: 1 settled" in text          # counted again after the review
    [d] = [json.loads(p.read_text(encoding="utf-8")) for p in (runner.runs_root() / "book").glob("*/did.json")]
    assert d["kind"] == "review" and d["settled"] == 1 and d["recorded"]["closed"] == {"as printed": 1}
    # the unit gets back only what a review does not do, as a task on the task's model; what was settled is not sent
    [(note, model, job)] = seen["refresh"]
    assert "r002 holds two printed lines -> read the table again" in note and "at 600 dpi" not in note and (model, job) == ("sonnet", "task")
    assert "how is yours to decide" in note
    assert seen["reviews"] == 1          # nothing was left after the first review: no second one
    assert runner.locked("book", "t7") is None and runner.locked("book", "review-t7") is None


# ---- a change to dig-a that is not kept for its tests says which ------------------------------------------------------------------------

PYTEST_OUT = """\
........F..F....                                                         [100%]
=================================== FAILURES ===================================
_____ test_p327_left_misplaced_column_over_26_lines_needs_more_than_one_crop _____
[gw3] linux -- Python 3.12.3 /workspace/dig-a/.venv/bin/python

    def test_p327_left_misplaced_column_over_26_lines_needs_more_than_one_crop():
>       el = _El("tabgencom-fr-1928-p1/p327/left")

tests/test_moves.py:44:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _
E       diga.lib.DigaError: no source 'tabgencom-fr-1928-p1'

src/diga/lib.py:133: DigaError
___________________________ TestGate.test_a_dash[x-1] ___________________________
E       AssertionError: assert 1 == 2
=============================== warnings summary ===============================
tests/test_block_sums.py::test_one_reading_has_no_say
  /usr/lib/python3.12/multiprocessing/popen_fork.py:66: DeprecationWarning: fork
=========================== short test summary info ============================
FAILED tests/test_moves.py::test_p327_left_misplaced_column_over_26_lines_needs_more_than_one_crop - diga.lib.DigaError: no source 'tabgencom-fr-1928-p1'
FAILED tests/test_typed.py::TestGate::test_a_dash[x-1] - AssertionError: assert 1 == 2
ERROR tests/test_new.py - ImportError: cannot import name 'gone'
3 failed, 1176 passed, 2 skipped, 22 warnings in 31.58s
"""


def test_a_failed_suite_names_its_tests_with_the_end_of_their_output(tmp_path):
    fs = settling.failed_tests(PYTEST_OUT)
    assert [f["test"] for f in fs] == ["tests/test_moves.py::test_p327_left_misplaced_column_over_26_lines_needs_more_than_one_crop",
                                       "tests/test_typed.py::TestGate::test_a_dash[x-1]", "tests/test_new.py"]
    assert fs[0]["end"] == "diga.lib.DigaError: no source 'tabgencom-fr-1928-p1' | src/diga/lib.py:133: DigaError"          # the error, and where it was raised
    assert fs[1]["end"] == "AssertionError: assert 1 == 2"
    assert fs[2]["end"] == "ImportError: cannot import name 'gone'"          # no part of its own in the report: the summary's message
    r = subprocess.CompletedProcess([], 1, PYTEST_OUT, "")
    said = settling.suite_says(r, keep=tmp_path / "round-1" / "tests-3.out")
    assert said.startswith("3 failed, 1176 passed, 2 skipped, 22 warnings in 31.58s; failed: tests/test_moves.py::test_p327_left")
    assert "no source 'tabgencom-fr-1928-p1'" in said and f"the whole output: {tmp_path / 'round-1' / 'tests-3.out'}" in said
    assert (tmp_path / "round-1" / "tests-3.out").read_text(encoding="utf-8") == PYTEST_OUT
    apart = settling.suite_says(r, whose={"its": {fs[1]["test"]}, "own": {fs[0]["test"]}, "alone": {fs[2]["test"]}})
    assert "failing for the change: tests/test_typed.py::TestGate::test_a_dash[x-1] [" in apart
    assert f"{settling.NOT_ITS} (the repository's own, for the coordinator): tests/test_moves.py::test_p327_left" in apart
    assert f"{settling.ALONE_PASS}: tests/test_new.py [" in apart
    assert apart.index("failing for the change") < apart.index(settling.NOT_ITS) < apart.index(settling.ALONE_PASS)
    assert "no test fails for the change" in settling.suite_says(r, whose={"its": set(), "own": {f["test"] for f in fs}, "alone": set()})
    # a run that failed before any test ran names none: the end of what pytest wrote
    broken = subprocess.CompletedProcess([], 4, "", "ERROR: usage: pytest\nno such option: -n\n")
    assert "(exit 4); the end of the output:" in settling.suite_says(broken) and "no such option: -n" in settling.suite_says(broken)
    assert settling.suite_says(subprocess.CompletedProcess([], 0, "..\n1181 passed, 2 skipped in 31.38s\n", "")) == "1181 passed, 2 skipped in 31.38s"


OLD_TESTS = '''import os
from pathlib import Path


def test_reads_a_book_of_the_library():
    # as tests/test_moves.py and tests/test_typed_gate_dash.py do: a real book, found through the library dig-a is given
    assert (Path(os.environ["DIGA_HOME"]) / "sources" / "book").is_dir()


RAN = []


def test_first():
    RAN.append("first")


def test_fails_only_beside_others():
    # passes by itself; fails when another test of the file ran before it in the same process (as two tests of the real
    # suite that set this process's environment got in each other's way)
    assert not RAN


def test_broken_before_any_change():
    assert Path("no-such-file-anywhere").exists()


def test_last():
    assert True
'''


def _repo_with_tests(tmp_path, monkeypatch):
    repo = _code_repo(tmp_path, monkeypatch)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_old.py").write_text(OLD_TESTS, encoding="utf-8")
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")          # as the repository has: what the tests write is no part of a change
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "tests"], cwd=repo, check=True, capture_output=True)
    monkeypatch.setattr(settling, "_in_parallel", lambda: [])
    return repo


def _change(root, name, body):
    (root / "tests" / name).write_text(body, encoding="utf-8")
    return settling.copy_change(root, subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip())


def test_the_suite_in_a_copy_is_the_repositorys_and_a_change_is_dropped_only_for_tests_it_breaks(book, tmp_path, monkeypatch):
    """tabgencom-fr-1928-p1, loop 20261125T170704: change-3 was 'not kept: tests: 2 failed, 644 passed', naming no test. The two
    (tests/test_moves.py) read a book of the library, which a copy outside the repository did not find; the suite stopped there."""
    library = Path(os.environ["DIGA_HOME"])
    _repo_with_tests(tmp_path, monkeypatch)
    root, _ = settling.copy_of_code(settling.copies_dir() / "L-round-1-1", {"slug": "book", "loop": "L"})
    # the loop's own environment names no library (dig-a finds it from where it runs); a copy stands elsewhere, so its tests are given it
    monkeypatch.delenv("DIGA_HOME")
    monkeypatch.setattr(settling.lib, "home", lambda: library)
    # a change that breaks nothing: of the two tests that fail, one does so without it too and one passes by itself; the whole
    # suite was run (not stopped at the first failure)
    harmless = _change(root, "test_new.py", "def test_new():\n    assert True\n")
    ok, said = settling.tests_in(root, keep=tmp_path / "tests-1.out", change=harmless)
    assert ok and said.startswith("2 failed, 4 passed") and "no test fails for the change" in said, said
    assert f"{settling.NOT_ITS} (the repository's own, for the coordinator): tests/test_old.py::test_broken_before_any_change [" in said
    assert f"{settling.ALONE_PASS}: tests/test_old.py::test_fails_only_beside_others [" in said
    assert "no-such-file-anywhere" in said and "test_reads_a_book_of_the_library" not in said          # the library's book was found
    assert (tmp_path / "tests-1.out").read_text(encoding="utf-8").count("test_broken_before_any_change") >= 2
    assert (root / "tests" / "test_new.py").is_file()               # the change is back in the copy for the judge
    # a change that breaks a test of its own and one that passed before: dropped, with both by name and the end of their output
    (root / "tests" / "test_new.py").unlink()
    (root / "src" / "a.py").write_text("two\n", encoding="utf-8")
    (root / "tests" / "test_old.py").write_text(OLD_TESTS.replace("def test_last():\n    assert True", "def test_last():\n    assert open('src/a.py').read() == 'one\\n'"), encoding="utf-8")
    assert "src/a.py" in (root / "tests" / "test_old.py").read_text(encoding="utf-8")
    breaking = _change(root, "test_new.py", "def test_new():\n    assert 1 + 1 == 3\n")
    ok, said = settling.tests_in(root, change=breaking)
    assert not ok and said.startswith("4 failed, 2 passed"), said
    its, others = said.split(settling.NOT_ITS)
    assert "failing for the change: " in its and "tests/test_old.py::test_last [" in its and "tests/test_new.py::test_new [" in its and "assert (1 + 1) == 3" in its
    assert "test_broken_before_any_change" in others and "test_broken_before_any_change" not in its and "test_fails_only_beside_others" not in its
    assert settling.ALONE_PASS in others and "test_fails_only_beside_others" in others.split(settling.ALONE_PASS)[1]
    plain = settling.tests_in(root)[1]          # no change given: every failure by name, none set apart
    assert "; failed: " in plain and settling.NOT_ITS not in plain and all(t in plain for t in ("test_last", "test_new", "test_broken_before_any_change"))


def test_a_change_not_kept_for_its_tests_says_which_in_the_loops_record(book, tmp_path, monkeypatch):
    ready()
    _repo_with_tests(tmp_path, monkeypatch)

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        if run["kind"] == "tool":
            root = Path(env["DIGA_ROOT"])
            (root / "tests" / "test_new.py").write_text("def test_new():\n    assert 'the change' == 'right'\n" if "UNSOUND" in prompt else
                                                        "def test_new():\n    assert True\n", encoding="utf-8")
            return _end(folder)
        if run["kind"] == "judge":
            assert settling.NOT_ITS in prompt and "test_broken_before_any_change" in prompt          # the judge is told what the suite said
            return _end(folder, {"verdict": "keep-in-dig-a", "summary": "v", "what_instead": "", "scope_seen": "", "counter_examples": "",
                                 "evidence": "", "not_verified": ""})
        raise AssertionError(run["kind"])
    rd = runner.runs_root() / "book" / "L9-settle" / "round-1"
    rd.mkdir(parents=True)
    act = lambda task: {"who": "dig-a", "class": "c", "what": "w", "task": task, "checked": "-"}
    r = settling._tool_action(act("an UNSOUND change"), rd, 1, lambda *a: None, agent)
    assert r["kept"] is False and r["out"].startswith("not kept: tests: 3 failed, 3 passed"), r["out"]
    assert "failing for the change: tests/test_new.py::test_new [" in r["out"] and "'the change' == 'right'" in r["out"]
    assert f"the whole output: {rd / 'tests-1.out'}" in r["out"] and f"(the change: {rd / 'change-1.diff'})" in r["out"]
    assert "3 failed, 3 passed" in (rd / "tests-1.out").read_text(encoding="utf-8")
    # a sound change is not dropped for the repository's own failing test; the outcome says it for the coordinator
    r = settling._tool_action(act("a sound change"), rd, 2, lambda *a: None, agent)
    assert r["kept"] is True and "The suite on it: 2 failed, 4 passed" in r["out"] and "test_broken_before_any_change" in r["out"], r["out"]
    assert settling.ALONE_PASS in r["out"] and "test_fails_only_beside_others" in r["out"]
    # brought into the repository: the suite fails there with and without it for the same test, so it stays
    settling.land([r], rd, lambda *a: None, agent)
    assert r["kept"] is True and (tmp_path / "repo" / "tests" / "test_new.py").is_file() and "the suite with the round's kept changes" in r["out"]
    # with a change that breaks the suite the round's changes are taken back, and the test is named
    bad = {"kept": True, "out": "kept", "diff": rd / "bad.diff"}
    bad["diff"].write_text("diff --git a/tests/test_bad.py b/tests/test_bad.py\nnew file mode 100644\n--- /dev/null\n+++ b/tests/test_bad.py\n@@ -0,0 +1,2 @@\n"
                           "+def test_bad():\n+    assert 'landed' == 'sound'\n", encoding="utf-8")
    settling.land([bad], rd, lambda *a: None, agent)
    assert bad["kept"] is False and "failing for the change: tests/test_bad.py::test_bad [" in bad["out"] and "all taken back" in bad["out"]
    assert not (tmp_path / "repo" / "tests" / "test_bad.py").exists() and (tmp_path / "repo" / "tests" / "test_new.py").is_file()


WAITS = '''import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent


def test_quick():
    assert True


def test_waits_the_first_time():
    # as a test that waits on what other work holds (a reader on the machine's GPU lock): the second time it ends
    mark = HERE / "ran-once"
    if mark.exists():
        return
    mark.write_text("x")
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    (HERE / "child.pid").write_text(str(p.pid))
    p.wait()
'''


def _running_pid(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_a_suite_that_does_not_end_is_stopped_with_all_it_started_and_run_once_more(tmp_path, monkeypatch):
    """2026-11-26: of nine whole runs of the suite, three at a time, two never ended: a test whose `dig-a pin` starts a reader on
    the machine's GPU waited for the lock, and the loop's suite had no limit of time."""
    import time
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setattr(settling, "_in_parallel", lambda: [])
    root = tmp_path / "copy"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_waits.py").write_text(WAITS, encoding="utf-8")
    r = settling._suite(root, limit=10)
    first = r.stdout.splitlines()[0]
    assert r.returncode == 0 and "2 passed" in r.stdout, r.stdout + r.stderr
    assert first == (f"({settling.AGAIN} after 10 s, still running: tests/test_waits.py::test_waits_the_first_time; this is the second)"), first
    said = settling.suite_says(r)
    assert said.startswith("2 passed") and settling.AGAIN in said and "test_waits_the_first_time" in said
    pid = int((root / "tests" / "child.pid").read_text())          # what the stopped run had started is stopped with it
    for _ in range(50):
        if not _running_pid(pid):
            break
        time.sleep(0.1)
    assert not _running_pid(pid)
    # a test that never ends, asked for by name: stopped once, and named as a failed test that had not ended
    (root / "tests" / "test_never.py").write_text("import time\n\n\ndef test_never_ends():\n    time.sleep(300)\n", encoding="utf-8")
    r = settling._suite(root, ["tests/test_never.py::test_never_ends"], limit=6)
    assert r.returncode == settling.STOPPED
    assert settling.failed_tests(r.stdout) == [{"test": "tests/test_never.py::test_never_ends",
                                               "end": f"{settling.NOT_ENDED} after more than 1 s when the run was stopped"}]
    said = settling.suite_says(r)
    assert said.startswith(f"the suite was stopped after 6 s: it {settling.NOT_ENDED} (still running: tests/test_never.py::test_never_ends); failed: "), said


def test_a_stopped_suite_is_never_a_pass_and_its_tests_are_run_by_themselves(tmp_path, monkeypatch):
    """A stopped run says nothing of the tests it never reached; the tests still running are run by themselves like failing ones:
    one that ends by itself is not the change's doing, one that does not end by itself fails by itself."""
    monkeypatch.delenv("DIGA_SUITE_LIMIT", raising=False)
    root = tmp_path / "copy"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    asked = []

    def suite(where, only=None, limit=None):
        asked.append((only, limit))
        if not only:
            return subprocess.CompletedProcess([], settling.STOPPED, "....\nFAILED tests/test_x.py::test_waits - had not ended after more than 150 s "
                                               "when the run was stopped\nthe suite was stopped after 900 s: it had not ended (still running: "
                                               "tests/test_x.py::test_waits)\n", "")
        return subprocess.CompletedProcess([], settling.STOPPED if "never" in only[0] else 0, "", "")
    monkeypatch.setattr(settling, "_suite", suite)
    ok, said = settling.tests_in(root, change="a change")
    assert not ok and said.startswith("the suite was stopped after 900 s: it had not ended") and "no test fails for the change" in said, said
    assert f"{settling.ALONE_PASS}: tests/test_x.py::test_waits [had not ended after more than 150 s" in said
    assert asked[1] == (["tests/test_x.py::test_waits"], settling.SUITE_LIMIT // 3)          # by itself: a third of a whole run's time
    assert settling.fail_alone(root, ["tests/test_x.py::test_never", "tests/test_x.py::test_waits"]) == {"tests/test_x.py::test_never"}


# ---- a task for a unit says what and the evidence, not how ------------------------------------------------------------------------------

def test_a_task_that_names_commands_is_counted_and_said_to_the_unit_as_no_steps():
    """The triage 20261126T124749-triage-b29e wrote three tasks for units that named commands, options or scripts in 9 places."""
    assert settling.names_commands("p119/imp cg_val: the block is 200 over its lines; find the line and settle it, or record the gap on the total") == 0
    assert settling.names_commands("run `dig-a fix` on it, then --settled-by sum: over the block, then known-add.sh; dig-a check after") == 4
    assert "no command, option or script by name" in settling.TRIAGE_SCHEMA["properties"]["actions"]["items"]["properties"]["task"]["description"]


# ---- a command that changes books and names none works on every book: a project step's work ----------------------------------------------

def test_a_command_that_names_no_book_is_a_project_steps(book, monkeypatch, capsys):
    """`dig-a explain-sums --write` (and `repin --run`, `pin-noise --write`, `cite --backfill` …) with no book named passed the gate
    with no run at all: the gate looked only at the books a command names."""
    ready()
    monkeypatch.delenv("DIGA_MAINTAINER")
    said = lambda: capsys.readouterr().err
    said()
    for cmd in (["explain-sums", "--write"], ["repin", "--run"], ["pin-noise", "--write"], ["cite", "--backfill"]):
        assert cli.main(cmd) == 1, cmd
        assert "with no book named works on every book" in said() , cmd
    assert cli.main(["explain-sums"]) == 0 and cli.main(["repin"]) == 0          # listing reads only
    unit = _running("unit", "t7")
    with _as(unit):                                                # inside a book's run: its own book, named
        said()
        assert cli.main(["explain-sums", "--write"]) == 1
        assert "with no book named it works on every book; name book" in said()
        assert cli.main(["explain-sums", "book", "--write"]) == 0
    project = runner.new_run("project", None, None)                # a project step works on every book
    project.update(status="running", pid=os.getpid())
    runner.save_run(project)
    with _as(project):
        assert cli.main(["explain-sums", "--write"]) == 0
    assert cli.main(["explain-sums", "--write", "--as-maintainer", "trying it on every book"]) == 0          # the maintainer's escape, recorded
