"""Project step 15: progress measured over time (R42), project steps rank their own work (R42), a measured reading loop and a
benchmark robust to one broken read (R43). No model is called: readers.read is replaced."""
import datetime as dt
import json

import pytest

from diga import cli, lib, progress as P
from diga.element import Element

from test_folio import library, run  # noqa: F401  (the fixture)


@pytest.fixture
def clock(monkeypatch):
    """lib.now() one minute later at each call, so the order of events is plain."""
    t = [dt.datetime(2027, 1, 10, 8, 0, tzinfo=dt.timezone.utc)]

    def now():
        t[0] += dt.timedelta(minutes=1)
        return t[0].isoformat(timespec="seconds")
    monkeypatch.setattr(lib, "now", now)
    return t


HARNESS = """[book]
slug = "book"
wave = 1
[plan]
status = "ready"
[method]
summary = "typed"
brief = ""
[done]
no_open_issues_without_decision = false
coverage_no_unheld_lines = false
[benchmark]
elements = ["p1/t7"]
max_minutes = 0
[[unit]]
id = "u1"
pages = [1]
[[unit]]
id = "u2"
pages = [2]
"""


def _accept_u1(tmp_path):
    from diga import harness as H
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0


# ---- R42: progress ------------------------------------------------------------------------------------------------------------

def test_progress_sorts_changes_after_acceptance_by_what_found_them(library, tmp_path, clock, capsys):
    _accept_u1(tmp_path)
    # a check run after acceptance (a recheck under a better check) finds 260; the value is corrected
    run("check", "book/p1/t7")
    assert run("fix", "book/p1/t7/r002/maize", "--to", "200", "--expect", "260", "--seen", "200", "--reason", "misread") == 0
    # a reviewer comments on the page; the next correction there is the reviewer's
    c = {"event": "comment", "slug": "book", "page": 1, "by": "maintainer", "text": "cassava of Bantam reads 9", "id": "c001", "at": lib.now()}
    (lib.source_dir("book") / "comments.jsonl").write_text(json.dumps(c) + "\n", encoding="utf-8")
    assert run("fix", "book/p1/t7/r001/cassava", "--to", "9", "--expect", "7", "--seen", "9", "--reason", "reviewer c001") == 0
    F = P.facts("book")
    kinds = sorted(x["kind"] for x in F["corrections"])
    assert kinds == ["after_recheck", "after_reviewer"]
    assert len(F["units"]) == 1 and F["units"][0]["min"] is not None
    rows = P.book_progress("book", "day", F=F)
    assert rows and rows[-1]["after_recheck"] == 1 and rows[-1]["after_reviewer"] == 1 and rows[-1]["units"] == 1
    assert rows[-1]["tables"] == 1 and rows[-1]["structure_share"] == 0.0
    capsys.readouterr()
    assert run("progress") == 0
    out = capsys.readouterr().out
    assert "book" in out and "written to" in out
    recs = lib.read_jsonl(lib.home() / "progress.jsonl")
    assert recs[0]["kind"] == "built" and any(r.get("kind") == "row" and r["bin"] == "wave" for r in recs)
    assert run("progress", "book", "--json") == 0
    assert json.loads(capsys.readouterr().out)["rows"][0]["book"] == "book"
    assert run("harness", "status", "book") == 0
    assert "progress (wave" in capsys.readouterr().out
    v = P.viewer_json("book")
    assert v["rows"] and "first_error_vlm" in v["metrics"]


def test_first_reading_error_comes_from_quality_and_only_judged_tables(library, clock):
    rows = cli.quality_rows("book")
    assert len(rows) == 1 and rows[0]["seen"] is False          # nobody looked: listed, never counted
    run("check", "book/p1/t7")
    run("fix", "book/p1/t7/r002/maize", "--to", "200", "--expect", "260", "--seen", "200", "--reason", "misread")
    r = cli.quality_rows("book")[0]
    assert r["seen"] and r["wrong"] == 1 and r["total"] == 9 and r["first_at"]
    F = P.facts("book")
    assert F["first"] == [{"at": P.ts(r["first_at"]), "vlm": False, "total": 9, "wrong": 1, "ref": "book/p1/t7"}]


def test_moved_and_expects():
    assert P.moved(0.05, 0.03, -1) == "better" and P.moved(0.05, 0.08, -1) == "worse" and P.moved(0.05, 0.051, -1) == "flat"
    assert P.moved(None, 1, 1) == "unknown"
    assert P.parse_expects("first_error_vlm:down, min_per_unit") == [("first_error_vlm", -1), ("min_per_unit", -1)]
    with pytest.raises(lib.FolioError):
        P.parse_expects("happiness:up")


# ---- R42: project steps rank their own work -----------------------------------------------------------------------------------------

def test_project_feedback_ranks_requests_complaints_and_coordinator_items(library, tmp_path, clock, capsys):
    from diga import harness as H
    _accept_u1(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "requests.md").write_text(
        "| # | Request | Status |\n|---|---|---|\n| R7 | Done thing | done: here |\n| R8 | Measure it | open |\n"
        "| R9 | Half thing | partial: some. Open: the rest of it |\n", encoding="utf-8")
    run("complaints", "book", "--file", "u1", "--text", "check:sum misses subtotals", "--scope-new", "folio")
    run("complaints", "book", "--file", "u1", "--same", "c001")
    assert run("project", "feedback", "--add", "look at the pin speed") == 0
    items = P.ranked()
    ids = [x.get("id") for x in items]
    assert "R8" in ids and "R9" in ids and "R7" not in ids
    assert items[0]["id"] == "R8"                                        # an open request first
    assert next(x for x in items if x["id"] == "R9")["text"] == "the rest of it"
    comp = next(x for x in items if x["kind"].startswith("complaint"))
    assert "2 reports" in comp["why"] and "needs dig-a" in comp["why"]
    assert any(x["kind"] == "from the coordinator" and "pin speed" in x["text"] for x in items)
    capsys.readouterr()
    assert run("project", "feedback") == 0
    out = capsys.readouterr().out
    assert "what to work on, ranked" in out and "from the coordinator" in out
    # a project step must say what it expects to move
    assert run("project", "improve", "--not-judged-because", "test", "--what", "x", "--result", "y") == 1
    assert "--expects is required" in capsys.readouterr().err
    assert H.project_events()[-1]["event"] == "coordinator_item"


def test_step_effects_compare_before_and_since(library, tmp_path, clock):
    from diga import harness as H
    _accept_u1(tmp_path)
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": "2027-01-10T07:00:00+00:00", "what": "a"})
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": "2027-01-10T08:01:30+00:00", "what": "b",
                                                    "expects": [["units", 1]]})
    eff = P.step_effects()
    assert eff[0]["metric"] == "units" and eff[0]["before"] == 0 and eff[0]["since"] == 1


# ---- R43: a robust benchmark and a measured reading trial ------------------------------------------------------------------------

def test_bad_run_and_robust_on_the_french_history():
    assert P.bad_run(195, [2], 212) and not P.bad_run(2, [195], 212)
    assert P.bad_run(53, [11], 206) and not P.bad_run(14, [2], 390)
    assert P.bad_run(None, [3], 100) == "no reading"
    assert "shifted" in P.bad_run(80, [], 200, present=0.95)
    assert "empty" in P.bad_run(150, [], 200, present=0.05)
    assert P.robust([5, 9]) == 5 and P.robust([5, 9, 30]) == 9 and P.robust([]) is None
    rec = {"per": {"a": [98, 212], "b": [5, 316]}, "runs": {"a": [195, 2], "b": [5, 5]}}
    assert P.robust_total(rec) == 7


def test_benchmark_noise_from_history(library):
    hist = [{"at": f"2026-11-1{i}T00:00:00+00:00", "figures": 100, "wrong": w, "per": {"t": [w, 100]}, "runs": {"t": [w, w + 1]}}
            for i, w in enumerate([10, 12, 11, 60, 13])]
    p = lib.source_dir("book") / "benchmark.jsonl"
    p.write_text("".join(json.dumps(h) + "\n" for h in hist), encoding="utf-8")
    n = P.benchmark_noise("book")
    assert n["records"] == 5 and n["figures"] == 100 and n["noise"] >= 2


def _fake_reader(monkeypatch, good_hint="GOOD", broken_once=False):
    """A reader that reads t7 right when its hint says GOOD, misreads two figures otherwise; the first call returns garbage when asked."""
    from diga import readers
    calls = {"n": 0}

    def read(reader, slug, page, kind, box=None, hint=None, rotate=0):
        calls["n"] += 1
        cols = [{"id": c, "name": c} for c in ("region", "maize", "rice", "cassava")]
        vals = [["Bantam", "120", "30", "7"], ["Batavia", "260", "45", "8"], ["West-Java", "320", "75", "15"]]
        if not (hint and good_hint in hint):
            vals[0][1], vals[0][2], vals[2][2], vals[2][3] = "126", "36", "76", "16"
        if broken_once and calls["n"] == 1:
            vals = [["x", "", "", ""]]
        rows = [{"id": f"r{i + 1:03d}", "cells": dict(zip([c["id"] for c in cols], v))} for i, v in enumerate(vals)]
        return cols, rows, {"reader": "vlm"}, None
    monkeypatch.setattr(readers, "read", read)
    return calls


def test_benchmark_retries_a_degenerate_read_and_keeps_the_good_ones(library, tmp_path, monkeypatch, clock):
    from diga import harness as H
    H.path("book").write_text(HARNESS, encoding="utf-8")
    calls = _fake_reader(monkeypatch, broken_once=True)
    r = cli.run_benchmark("book", H.load("book"), "test", quiet=True)
    assert calls["n"] == 3                                   # two reads, the empty one retried once
    assert r["runs"]["p1/t7"][0] is not None and r["flags"]["p1/t7"][0]
    assert r["scoring"] == cli.BENCH_SCORING and r["wrong"] == r["robust"] == r["per"]["p1/t7"][0]
    assert lib.read_jsonl(lib.source_dir("book") / "benchmark.jsonl")[-1]["scoring"] == cli.BENCH_SCORING


def test_reading_trial_is_measured_recorded_apart_and_required_at_the_step(library, tmp_path, monkeypatch, clock, capsys):
    import tomllib
    _accept_u1(tmp_path)
    _fake_reader(monkeypatch)
    (lib.source_dir("book") / "hint-good.txt").write_text("GOOD: one printed line per row", encoding="utf-8")
    # the step is refused without a measured trial when the book has a benchmark and pages still to read (u2); a book whose units are
    # all accepted asks for none: a reading change has no page left to be used on
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "w", "--result", "r", "--reading-trial", "said so") == 1
    assert "no reading trial was run" in capsys.readouterr().err
    assert run("reading-trial", "book", "--change", "a hint that names the lines", "--hint", "hint-good.txt") == 0
    out = capsys.readouterr().out
    assert "better" in out and "KEEP" in out
    rec = lib.read_jsonl(lib.source_dir("book") / "benchmark.jsonl")[-1]
    assert rec["trial"] and rec["baseline"] == 4 and rec["trial_wrong"] == 0 and rec["kept"]
    assert not cli._bench_history("book")                    # a trial is never the book's score
    exp = tomllib.loads((lib.source_dir("book") / "method" / "experiments.toml").read_text(encoding="utf-8"))
    assert any(v.get("kept") is True for v in exp.values())
    # a trial with no real change is not kept
    assert run("reading-trial", "book", "--change", "nothing really", "--prompt-note", "be careful") == 0
    assert "no measured difference" in capsys.readouterr().out
    assert run("harness", "improve", "book", "--not-judged-because", "test", "--what", "w", "--result", "r") == 0
    from diga import harness as H
    imp = next(e for e in H.events("book") if e["event"] == "improved")
    assert imp["reading_trial_record"]["change"] == "nothing really"


def test_trial_box_options():
    assert cli._trial_box([100, 100, 500, 500], "pad:10") == [90, 90, 510, 510]
    assert cli._trial_box([100, 100, 500, 500], "page") is None
    with pytest.raises(lib.FolioError):
        cli._trial_box([1, 1, 2, 2], "wide")


# ---- R44: a comment's reach ------------------------------------------------------------------------------------------------------

def test_comment_reach_is_asked_inferred_ranked_and_pointed_at(library, tmp_path, clock, capsys):
    from diga import harness as H
    _accept_u1(tmp_path)
    src = lib.source_dir("book")
    cms = [{"event": "comment", "slug": "book", "page": 1, "by": "maintainer", "id": "c001", "at": lib.now(),
            "text": "older tables are not faithful: year lines stored as a first-column value"},
           {"event": "comment", "slug": "book", "page": 1, "by": "maintainer", "id": "c002", "at": lib.now(), "text": "Bantam reads 9"}]
    (src / "comments.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cms), encoding="utf-8")
    run("complaints", "book", "--file", "u1", "--text", "comment c002: no check reads the cassava column")
    capsys.readouterr()
    # a complaint of book scope with no reach given: taken as cell, and said
    assert run("comments", "book", "--answer", "c002", "--text", "Fixed.") == 0
    assert "reach taken as 'cell'" in capsys.readouterr().out
    assert H.comment_reach("book", "c002") == {"reach": "cell", "how": "taken as cell (none given)"}
    assert run("comments", "book", "--cause-of", "c002", "--reach", "table") == 0
    assert H.comment_reach("book", "c002")["reach"] == "table"
    # a diga-scoped complaint: project reach is inferred
    run("complaints", "book", "--file", "u1", "--text", "comment c001: legacy tables predate the printed structure", "--scope-new", "folio")
    assert run("comments", "book", "--answer", "c001", "--text", "Older tables will be brought up.") == 0
    assert "reach: project" in capsys.readouterr().out
    assert H.comment_reach("book", "c001")["how"].startswith("inferred")
    assert "reach" not in H.complaints("book")              # the reach record is no complaint
    pr = H.project_reach_causes()
    assert [x["comment"] for x in pr] == ["c001"] and pr[0]["legacy"] and pr[0]["open"]
    g = P.legacy_gaps("book")
    assert g["no_structure"] == 1 and g["tables"] == 1
    items = P.ranked()
    top = next(x for x in items if x["kind"] == "comment with project reach")
    assert top["counts"]["book"] >= 1 and items.index(top) < 3
    ptr = H.reach_pointers("book")
    assert ptr and "PROJECT REACH" in ptr[0] and "tables without printed structure here: 1" in ptr[0]
    # --cause-of with only --reach records the reach
    assert run("comments", "book", "--cause-of", "c002", "--reach", "book") == 0
    assert H.comment_reach("book", "c002")["reach"] == "book"
