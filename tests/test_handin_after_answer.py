"""An accepted unit changed outside a unit run (a person's answer in the viewer or pulled from the online site, a review, triage or
comments run) has its hand-in check run again at once; where it fails, the unit is shown as owing a refresh, with what it refuses.

tdc-fr-1867-1876-p1, 30 Nov 2026: a reviewer's answers pulled from the online viewer at 15:10 made imp-066-069, imp-078-081 and
imp-020-023 fail their book check; nothing said so until the next recheck, a day later. The recheck after a project step said which
units fail on its own output only: the book's refresh list and status did not carry it."""
import datetime as dt
import threading
import time

from diga import harness as H, lib, online, refresh as R, runner, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)
from test_refresh_owed import _accepted_with_a_lapsed_claim, _unit
from tests.test_online import _review


def test_a_change_on_accepted_pages_runs_their_hand_in_and_the_book_shows_the_debt(library, tmp_path, clock, capsys):
    el, iid, rep = _accepted_with_a_lapsed_claim(tmp_path)
    assert H.owed("book") == {}
    assert "handin" not in {it["kind"] for c in R.book("book") for it in c["items"]}
    assert H.after_change("book", [2, 9], "nothing of u1") is None          # no accepted unit on those pages: nothing run
    r = H.after_change("book", [1], "a person's answer in the viewer (reviewer anna)", say=lambda *m: None)
    assert r["failed"] == ["u1"]
    rec = H.owed("book")["u1"]
    assert rec["after"] == "a person's answer in the viewer (reviewer anna)"
    assert rec["failed"] == H.verify("book", _unit(), H.load("book"))
    owing = [it for c in R.book("book") for it in c["items"] if it["kind"] == "handin"]       # the book's list, with no hand-in run
    assert owing and f"open issue {iid} on book/p1/t7" in owing[0]["what"]
    assert "after a person's answer in the viewer (reviewer anna)" in owing[0]["what"]
    assert "dig-a harness refresh-list book u1" in owing[0]["what"]
    capsys.readouterr()
    assert run("harness", "status", "book") == 0
    out = capsys.readouterr().out
    assert "hand-in fails now on 1 accepted unit, each owing a refresh: u1" in out and "reviewer anna" in out
    assert run("harness", "refresh-list", "book") == 0
    assert "hand-in is not run here for every unit" in capsys.readouterr().out
    # settled as its line says: the next check clears the debt (and so does an accepted refresh: remember_pass)
    assert run("decide", "book/p1/t7/r003/cassava", "--issue", iid, "--decision", "worn, 4 or 1; left for a person", "--use", "1?") == 0
    assert H.after_change("book", [1], "the agent's decision", say=lambda *m: None)["failed"] == []
    assert H.owed("book") == {}
    assert "handin" not in {it["kind"] for c in R.book("book") for it in c["items"]}


def test_recheck_on_pages_from_the_command_line(library, tmp_path, clock, capsys):
    _accepted_with_a_lapsed_claim(tmp_path)
    capsys.readouterr()
    assert run("harness", "recheck", "book", "--pages", "1", "--after", "a review run") == 0
    out = capsys.readouterr().out
    assert "1 accepted units checked" in out and "1 fail hand-in now (u1: each owes a refresh" in out
    assert H.owed("book")["u1"]["after"] == "a review run"
    assert run("harness", "recheck", "book", "--after", "x") == 1                  # --after names what changed the pages given


def test_a_pull_of_reviewers_answers_checks_the_units_on_their_pages(library, tmp_path, clock, capsys):
    _accepted_with_a_lapsed_claim(tmp_path)
    el = Element(lib.Ref.parse("book/p1/t7"))
    i_ok = el.issue("r001", "rice", "30 or 80?", "test")["id"]
    nc = tmp_path / "nc"
    _review(nc, "20261130T151028000Z-anna-aaaaaa.json", kind="settle", user="anna", page=1, ref="book/p1/t7", wid="w-aaaaaa",
            row="r001", col="rice", action="as_printed", value="30", held="30", issues=[i_ok])
    capsys.readouterr()
    assert run("reviews", "pull", "--from", str(nc)) == 0
    out = capsys.readouterr().out
    assert "book: after these answers hand-in fails on u1: each owes a refresh" in out
    assert H.owed("book")["u1"]["after"] == "reviewers' answers pulled from the online viewer"


def test_a_review_run_checks_the_accepted_units_on_the_pages_it_changed(library, tmp_path, clock):
    _accepted_with_a_lapsed_claim(tmp_path)
    by = "claude subagent (opus, book, review of u1, run R1)"
    started = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)).isoformat(timespec="seconds")
    Element(lib.Ref.parse("book/p1/t7")).issue("r001", "rice", "30 or 80?", by)
    rv = {"id": "R1", "kind": "review", "slug": "book", "by": by, "started": started}
    assert H.touched_by("book", by, started) == [1]
    got = runner.handin_after(rv, say=lambda *m: None)
    assert got["pages"] == [1] and got["failed"] == ["u1"]
    assert H.owed("book")["u1"]["after"] == "run R1 (review)"
    assert runner.handin_after({**rv, "kind": "unit"}) is None                     # a unit run's own hand-in checks it
    assert runner.handin_after({**rv, "by": "someone who changed nothing"})["failed"] == []


def test_the_viewer_checks_after_an_answer_without_holding_the_request(library):
    calls, gate, entered = [], threading.Event(), threading.Event()

    def fake(slug, pages, after):
        entered.set()
        gate.wait(5)
        calls.append((slug, pages, after))
    viewer.after_answer("book", {"ref": "book/p1/t7", "by": "reviewer anna"}, run=fake)
    assert entered.wait(5)
    viewer.after_answer("book", {"page": 2, "line": "x", "by": "reviewer bob"}, run=fake)          # while the first runs: queued
    viewer.after_answer("book", {"ref": "nothing here"}, run=fake)                                  # no page: nothing
    gate.set()
    for _ in range(200):
        if "book" not in viewer._AFTER["busy"]:
            break
        time.sleep(0.02)
    assert calls[0] == ("book", [1], "a person's answer in the viewer (reviewer anna)")
    assert calls[1:] == [("book", [2], "a person's answer in the viewer (reviewer bob)")]
