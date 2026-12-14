"""Project step 16: `project status` tolerates older log entries; a project step after fix agents' changes is not refused as a duplicate;
`quality` scores figures (dot runs alike, a column left out counted apart); the ranker pools small newest waves and names the tables;
a complaint 'fix ready, awaiting refresh' points at the refresh and closes when its pages are refreshed."""
from diga import cli, harness as H, lib, progress as P, viewer

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)


def _accept(tmp_path):
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0


def test_project_status_tolerates_entries_without_what(library, capsys):
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": "2027-01-10T07:00:00+00:00", "what": "step a"})
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_recheck", "at": "2027-01-10T07:30:00+00:00", "recheck": {}})
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "coordinator_item", "at": "2027-01-10T07:40:00+00:00", "text": "x"})
    capsys.readouterr()
    assert run("project", "status") == 0
    out = capsys.readouterr().out
    assert "step a" in out


def test_a_project_step_is_a_duplicate_only_when_dig_a_is_unchanged(library, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "_project_improve", lambda a, H_, lines, now: called.append(now))
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": "2027-01-10T07:00:00+00:00", "what": "a",
                                                    "fingerprint": H.project_fingerprint()})
    args = ["project", "improve", "--not-judged-because", "test", "--what", "b", "--result", "c", "--expects", "first_error_vlm:down", "--refresh-item", "pins"]
    assert run(*args) == 1 and "not recording it twice" in capsys.readouterr().err
    monkeypatch.setattr(H, "project_fingerprint", lambda: "changed")       # fix agents changed dig-a since, no book step in between
    assert run(*args) == 0 and called == ["changed"]


def test_quality_scores_figures_not_dots_and_counts_a_column_left_out_apart():
    from diga import printed
    assert printed.same_number("....", "...") and not printed.same_number("...", "3") and not printed.same_number("-", "...")
    st = {"columns": [{"id": "label"}, {"id": "a"}, {"id": "b"}, {"id": "c"}],
          "rows": {"r1": {"label": "1930", "a": "156,2", "b": "142,7", "c": "152,1"}, "r2": {"label": "1931", "a": "133,9", "b": "133,3", "c": "102,1"}}}
    first = {"columns": [{"id": "label"}, {"id": "x"}, {"id": "y"}],          # the last column not read
             "rows": [{"cells": {"label": "1930", "x": "156,2", "y": "142,7"}}, {"cells": {"label": "1931", "x": "133,9", "y": "133,8"}}]}
    assert cli._figures_wrong(st, first, ["a", "b", "c"]) == 3                 # the benchmark's way, unchanged
    assert cli._figures_wrong(st, first, ["a", "b", "c"], split=True) == (1, 2)


def test_ranker_pools_a_small_newest_wave_and_names_its_tables(library, monkeypatch):
    def wave(f, t, w, n):
        return {"units": 4, "from": f, "to": t, "first_error_vlm": w / n, "first_vlm": [w, n, 1], "after_reviewer": 0}
    ws = [wave("2027-01-01T00:00+00:00", "2027-01-02T00:00+00:00", 10, 900),
          wave("2027-01-02T00:00+00:00", "2027-01-03T00:00+00:00", 200, 3000),
          wave("2027-01-03T00:00+00:00", "2027-01-04T00:00+00:00", 2, 234)]
    monkeypatch.setattr(P, "book_progress", lambda slug, by, F=None: ws)
    monkeypatch.setattr(P, "open_requests", lambda: [])
    monkeypatch.setattr(H, "project_reach_causes", lambda: [])
    F = {"slug": "book", "first": [{"at": P.ts("2027-01-02T05:00:00+00:00"), "vlm": True, "total": 400, "wrong": 84, "ref": "book/p99/crops"},
                                   {"at": P.ts("2027-01-03T05:00:00+00:00"), "vlm": True, "total": 234, "wrong": 2, "ref": "book/p102/crops"}]}
    monkeypatch.setattr(P, "legacy_gaps", lambda slug, F=None: {"no_structure": 0, "not_pinned": 0})
    it = next(x for x in P.ranked([F]) if x["id"] == "book first_error_vlm")
    assert "1.1% → 6.2%" in it["text"]                         # waves 2 and 3 pooled (202 of 3234), wave 3 not dropped
    assert "p99/crops 84/400" in it["text"] and "2027-01-04" in it["text"]


def test_a_fix_ready_complaint_points_at_the_refresh_and_closes_when_it_ran(library, tmp_path, clock, capsys):
    _accept(tmp_path)
    cm = viewer.add_comment("book", {"text": "is this run before the changes? i only see the table, no header", "page": 1, "by": "maintainer"})
    assert run("complaints", "book", "--file", "u1", "--text", f"comment {cm['id']}: legacy table, no printed header", "--scope-new", "dig-a") == 0
    assert run("comments", "book", "--answer", cm["id"], "--text", "Older work; it will be brought up to date.", "--close") == 0
    assert run("complaints", "book", "--awaiting-refresh", "c001", "--how", "refresh lists the missing header") == 0
    c = H.complaints("book")["c001"]
    assert c["status"] == H.AWAITING and H.is_open(c)
    line = H.refresh_fix_line("book", "c001", cm["id"])
    assert "fix ready, awaiting refresh: refresh u1" in line and "book 1 units (u1)" in line
    H._REFRESH_CACHE.clear()
    items = P.ranked()
    assert any("fix ready" in x["kind"] and "refresh u1" in x["text"] for x in items)
    assert any("fix: refresh units u1" in l for l in H.reach_pointers("book"))
    # the refresh runs on the comment's page: the complaint is closed
    assert run("harness", "refresh", "book", "u1", "--by", "agent") == 0
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    rep = tmp_path / "r.txt"
    rep.write_text("1. header recorded\nharness: nothing", encoding="utf-8")
    capsys.readouterr()
    assert run("harness", "done", "book", "u1", "--refresh", "--report", str(rep), "--by", "agent") == 0
    assert "complaint c001 closed" in capsys.readouterr().out
    assert H.complaints("book")["c001"]["status"] == "fixed"


def test_the_ranked_list_builds_only_the_complaints_own_books_refresh_list(library, tmp_path, clock, monkeypatch):
    """`project feedback` spent 1463 of 2101 s building every book's refresh list (refresh.book, about 80 s a book) to say, of two
    complaints awaiting refresh, which units of the other books carry the same lesson. Its lines name the complaint's own book."""
    _accept(tmp_path)
    cm = viewer.add_comment("book", {"text": "no printed header on this table", "page": 1, "by": "maintainer"})
    assert run("complaints", "book", "--file", "u1", "--text", f"comment {cm['id']}: legacy table, no printed header", "--scope-new", "dig-a") == 0
    assert run("complaints", "book", "--awaiting-refresh", "c001", "--how", "refresh lists the missing header") == 0
    from diga import refresh as R
    built, real = [], R.book
    monkeypatch.setattr(R, "book", lambda slug, only=None: built.append(slug) or real(slug, only))
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "another book")
    doc.save(tmp_path / "other.pdf")
    assert run("add", str(tmp_path / "other.pdf"), "--slug", "other", "--from", "made for the test") == 0
    monkeypatch.setattr(H, "books", lambda: ["book", "other"])
    H._REFRESH_CACHE.clear()
    items = P.ranked([P.facts("book")])
    assert any("fix ready" in x["kind"] and "refresh u1" in x["text"] for x in items)
    assert set(built) == {"book"}
    built.clear()
    H._REFRESH_CACHE.clear()
    assert "book 1 units (u1)" in H.refresh_fix_line("book", "c001", cm["id"], ["book"]) and built == ["book"]
