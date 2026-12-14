"""R51: accepted units brought up to the current system: the checklist (each gap with and without it, a comment's lesson after
acceptance), the refresh brief and `harness done --refresh` (keeps the work, records the system), and the refresh counted."""
import pytest

from diga import harness as H, lib, pin, refresh as R, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)


def _accept(tmp_path):
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0


def _list():
    _, st, _ = H.state("book")
    return R.checklist("book", st["u1"]["unit"])


def _kinds(c):
    return {it["kind"] for it in c["items"]}


def _item(c, kind):
    return next(it for it in c["items"] if it["kind"] == kind)


def _pin_sidecar(ref, cells):
    el = Element(lib.Ref.parse(ref))
    st = el.state()
    side = {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "noise": pin.NOISE_CODE, "cells": cells, "at": lib.now()}
    lib.write_json(pin.sidecar_path(el), {**side, "counts": pin.counts(side)})


def test_each_gap_is_listed_and_goes_when_it_is_filled(library, tmp_path, clock):
    _accept(tmp_path)
    c = _list()
    # structure: no printed header; pins: never pinned; t7 has a name and no label-only line
    assert {"structure", "pins"} <= _kinds(c) and not {"names", "roles", "ocr", "sums", "reasons"} & _kinds(c)
    assert "dig-a structure book/p1/t7 --propose" in _item(c, "structure")["fix"]
    assert _item(c, "pins")["mechanical"] and "dig-a pin book/p1" in _item(c, "pins")["fix"]
    # a header recorded, the table pinned with today's code: both gone
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    _pin_sidecar("book/p1/t7", [{"row": "r001", "col": "maize", "status": "traced", "how": "token", "box": [1, 1, 2, 2]}])
    assert not {"structure", "pins"} & _kinds(_list())
    # pinned by older code: listed again
    side = lib.read_json(pin.sidecar_path(Element(lib.Ref.parse("book/p1/t7"))))
    lib.write_json(pin.sidecar_path(Element(lib.Ref.parse("book/p1/t7"))), {**side, "code": pin.PIN_CODE - 1})
    assert "older code" in _item(_list(), "pins")["what"]
    _pin_sidecar("book/p1/t7", [{"row": "r002", "col": "maize", "status": "differs", "token": "200", "how": "grid", "box": [1, 1, 2, 2]}])
    # ocr: a cell the OCR reads otherwise, never checked
    c = _list()
    assert "r002/maize" in _item(c, "ocr")["what"] and "OCR '200'" in _item(c, "ocr")["what"]
    # reasons: an agent's doubt with no code
    el = Element(lib.Ref.parse("book/p1/t7"))
    iss = el.issue("r001", "rice", "looks odd", "test", found_by="reader")
    assert iss["id"] in _item(_list(), "reasons")["what"]
    assert run("reasons", "book/p1/t7", "--issue", iss["id"], "--why", "faint", "--evidence", "close-look") == 0
    assert "reasons" not in _kinds(_list())
    # sums: a sum doubt (the total misread) is listed until it is looked at
    run("check", "book/p1/t7")
    assert "sums" in _kinds(_list())
    # the OCR cell checked against the print (the fix is a correction with --seen): ocr gone
    assert run("fix", "book/p1/t7/r002/maize", "--to", "200", "--expect", "260", "--seen", "200", "--reason", "misread") == 0
    _pin_sidecar("book/p1/t7", [{"row": "r002", "col": "maize", "status": "differs", "token": "201", "how": "grid", "box": [1, 1, 2, 2]}])
    run("check", "book/p1/t7")
    c = _list()
    assert "ocr" not in _kinds(c) and "sums" not in _kinds(c)
    # names and roles: a table added later, unnamed, with a year printed across it stored as a first-column value
    t8 = tmp_path / "t8.csv"
    t8.write_text("region,maize,rice\n1938,,\nBantam,120,30\n", encoding="utf-8")
    assert run("import", "book/p1/t8", str(t8), "--method", "typed by hand") == 0
    c = _list()
    assert "book/p1/t8" in _item(c, "names")["where"] and "r001" in _item(c, "roles")["what"]
    assert run("name", "book/p1/t8", "--ours", "Maize and rice by region, 1938") == 0
    assert run("role", "book/p1/t8/r001", "--as", "section", "--wide") == 0
    assert not {"names", "roles"} & _kinds(_list())


def test_a_comment_after_acceptance_teaches_the_units_with_the_same_gap(library, tmp_path, clock):
    before = viewer.add_comment("book", {"text": "the years appear as a single cell spanning the whole row", "page": 1, "by": "maintainer"})
    _accept(tmp_path)
    c = _list()
    assert not any(it.get("lessons") for it in c["items"])           # made before the unit was accepted: the unit already knew it
    after = viewer.add_comment("book", {"text": "is this run before the changes? i only see the table, no header", "page": 1, "by": "maintainer"})
    c = _list()
    st = _item(c, "structure")
    assert any(L["id"] == f"book/{after['id']}" for L in st["lessons"]) and f"book/{after['id']}" in c["lessons_applied"]
    assert f"book/{before['id']}" not in c["lessons_applied"]
    # once the gap is filled the lesson no longer applies here: decided by dig-a
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    c = _list()
    assert f"book/{after['id']}" in c["lessons_not_applying"] and "structure" not in _kinds(c)
    # a lesson dig-a cannot decide: "check whether this applies", with the comment's words; a question answered "no error" is no lesson
    odd = viewer.add_comment("book", {"text": "the dotted leaders were read as a decimal point", "page": 1, "by": "maintainer"})
    assert run("complaints", "book", "--file", "u1", "--text", f"comment {odd['id']}: dotted leaders read as decimals") == 0
    q = viewer.add_comment("book", {"text": "what does this mean?", "page": 1, "by": "maintainer"})
    assert run("comments", "book", "--answer", q["id"], "--text", "A question.", "--no-error", "a question", "--close") == 0
    c = _list()
    les = [it for it in c["items"] if it["kind"] == "lesson"]
    assert len(les) == 0       # the comment is still open on the unit's own pages: it is a `comments` item, not a lesson
    assert any(odd["id"] in it["what"] for it in c["items"] if it["kind"] == "comments")
    assert run("comments", "book", "--answer", odd["id"], "--text", "Fixed.", "--close") == 0
    c = _list()
    les = [it for it in c["items"] if it["kind"] == "lesson"]
    assert len(les) == 1 and "dotted leaders" in les[0]["what"] and "check whether this applies" in les[0]["what"]
    assert not any(q["id"] in it["what"] for it in c["items"])


def test_refresh_keeps_the_work_and_records_the_system(library, tmp_path, clock, capsys):
    _accept(tmp_path)
    assert run("harness", "refresh", "book", "u1", "--by", "agent") == 0
    out = capsys.readouterr().out
    assert "[structure] book/p1/t7" in out and "harness done book u1 --refresh" in out and "Keep what is right; read again what is not" in out
    assert run("harness", "refresh", "book", "u1", "--by", "other") == 1         # held by someone
    rep = tmp_path / "r.txt"
    rep.write_text("1. header recorded\nharness: nothing", encoding="utf-8")
    # a correction without what is printed is refused
    Element(lib.Ref.parse("book/p1/t7")).correct("r002", "maize", "200", "agent", "misread", None)
    assert run("harness", "done", "book", "u1", "--refresh", "--report", str(rep), "--by", "agent") == 1
    assert any(e["event"] == "refresh_rejected" for e in H.events("book"))
    # start again cleanly (the unseen correction stays in the log, so give the refresh back and claim anew)
    assert run("harness", "release", "book", "u1", "--refresh", "--by", "agent") == 0
    assert run("harness", "refresh", "book", "u1", "--by", "agent") == 0
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    assert run("fix", "book/p1/t7/r001/rice", "--to", "31", "--expect", "30", "--seen", "31", "--reason", "misread") == 0
    capsys.readouterr()
    # --dry-run says what the hand-in would do and records nothing (TDC imp-034-037: it recorded the refresh)
    assert run("harness", "done", "book", "u1", "--refresh", "--dry-run", "--report", str(rep), "--by", "agent") == 0
    assert "would accept it now" in capsys.readouterr().out and not any(e["event"] == "refreshed" for e in H.events("book"))
    assert run("harness", "done", "book", "u1", "--refresh", "--report", str(rep), "--by", "agent") == 0
    out = capsys.readouterr().out
    assert "u1 refreshed: up to date with step" in out
    ev = [e for e in H.events("book") if e["event"] == "refreshed"][-1]
    assert ev["system"]["checklist"] == R.CHECKLIST and ev["n_before"] > ev["n_after"] and "structure" not in ev["items_after"]
    t = R.unit_times("book")["u1"]
    assert t["refreshes"] == 1 and t["since"] == ev["at"] and t["claimed"] is None
    assert R.costs("book")["refreshes"] == 1
    from diga import progress as P
    F = P.facts("book")
    assert [c["kind"] for c in F["corrections"]].count("after_refresh") == 2 and len(F["refreshes"]) == 1   # one in the refresh given back
    w = P.window(F, 0, float("inf"))
    assert w["after_refresh"] == 2 and w["refreshes"] == 1 and ev["corrections"] == 1
    # a refresh is not a new unit: the wave count stays
    assert H.state("book")[2] == 1
    # R74: a refresh is a unit run that starts from the work done: a new reading adopted over the old one is not refused as such
    assert run("harness", "refresh", "book", "u1", "--by", "agent") == 0
    t7 = tmp_path / "t7b.csv"
    t7.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,45,8\nWest-Java,320,75,15\n", encoding="utf-8")
    assert run("import", "book/p1/t7", str(t7), "--method", "typed again", "--adopt", "retyped") == 0
    capsys.readouterr()
    run("harness", "done", "book", "u1", "--refresh", "--report", str(rep), "--by", "agent")
    o = capsys.readouterr()
    assert "new reading was adopted" not in o.out + o.err


def test_refresh_list_orders_and_counts(library, tmp_path, clock, capsys):
    _accept(tmp_path)
    assert run("harness", "refresh-list", "book") == 0
    out = capsys.readouterr().out
    assert "1 accepted units" in out and "1 stale" in out and "u1" in out
    assert run("harness", "refresh-list", "book", "u1") == 0
    assert "fix: dig-a structure" in capsys.readouterr().out
    assert run("harness", "refresh-list", "all") == 0
    assert "all books: 1 accepted units, 1 stale" in capsys.readouterr().out
    n = R.summary(R.book("book"))
    assert n["units"] == 1 and n["stale"] == 1 and n["up_to_date"] == 0


@pytest.mark.parametrize("text, kinds", [
    ("[column header: ‘TAUX’] this box is off and i dont understand why", ["pins"]),
    ("the years appear as a single cell spanning the whole row", ["structure", "roles"]),
    ("i see the difference between computed sum and printed is huge", ["sums"]),
    ("this kind of disagreement with what ocr reads is artificial", ["ocr"]),
    ("is this run before the changes?", ["structure", "pins"]),
    ("this looks like footnote 1", ["cites"]),         # R52: a remark on footnotes is about citing them
    ("is the year right here", []),
])
def test_lesson_kinds(text, kinds):
    assert R.lesson_kinds(text) == kinds


def test_a_figure_with_no_box_of_its_own_is_a_pins_item_until_it_is_boxed(library, tmp_path, clock):
    """c009: after pin's own fit, a figure still with no box (no word, or only OCR noise) is listed for the agent to box from a crop."""
    _accept(tmp_path)
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    _pin_sidecar("book/p1/t7", [{"row": "r001", "col": "maize", "status": "traced", "how": "token", "box": [1, 1, 2, 2]},
                                {"row": "r002", "col": "maize", "status": "ocr_noise", "how": "token", "token": "88888888", "box": [1, 1, 2, 9]}])
    it = _item(_list(), "pins")
    assert "1 figures with no box of their own" in it["what"] and it["cells"] == ["r002/maize"] and "--fit" in it["fix"]
    assert not it.get("mechanical")
    assert R.CHECKLIST >= 39 and R.ITEM_SINCE["pins"] == 39     # checklist 3 made the pins rule; 39: pin code 8 (keyed figures)


def test_a_complaint_whose_cause_was_fixed_before_is_marked_as_recurring(library, capsys):
    assert run("complaints", "book", "--file", "u1", "--text", "comment c006: a one-digit figure had no box: the close-up look missed it") == 0
    assert run("complaints", "book", "--fixed", "c001", "--how", "pin: close-up look of unread figures") == 0
    assert run("complaints", "book", "--file", "u2", "--text", "comment c009: again a figure with no box, the close-up look skipped it") == 0
    assert "RECURS" in capsys.readouterr().out and H.complaints("book")["c002"]["recurs"] == ["book:c001"]
    assert run("complaints", "book", "--file", "u3", "--text", "names of the columns are wrong") == 0
    assert not H.complaints("book")["c003"]["recurs"]
    assert run("complaints", "book", "--file", "u4", "--text", "same as before", "--recurs", "c001") == 0
    assert H.complaints("book")["c004"]["recurs"] == ["book:c001"]


@pytest.mark.structure
def test_an_old_unit_with_elements_in_no_item_lists_items_until_they_are_in_one(library, tmp_path, clock, capsys):
    """R61: units accepted before the structure was required are not reopened or failed; the refresh list carries their structure."""
    from diga.element import all_elements
    H.path("book").write_text(HARNESS, encoding="utf-8")
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "u1", "at": lib.now(), "by": "old", "report": "x"})
    _, st, _ = H.state("book")
    assert H.verify("book", st["u1"]["unit"], H.load("book")) == []          # a recheck: not failed by the check
    it = _item(_list(), "items")
    assert "book/p1/t7" in it["cells"] and "part of no item" in it["what"] and "dig-a part" in it["fix"] and not it.get("mechanical")
    assert R.ITEM_SINCE["items"] == 5 <= R.CHECKLIST
    assert run("harness", "refresh-list", "book") == 0
    assert "items:1" in capsys.readouterr().out                         # the kind counted on the unit's line
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    for el in all_elements("book", pages=[1]):
        assert run("part", str(el.ref), "--of", "m001", "--as", "table") == 0
    assert "items" not in _kinds(_list())


def test_an_item_that_asks_is_answered_once_and_asked_again_only_when_the_fact_changes(library, tmp_path, clock):
    """R58: a fact with a question (here: a row that says what the header says) is the agent's to answer. Seen on the Tableau, where
    17 of 21 such rows were unit lines the print really repeats and the items could never leave the units' lists."""
    from diga import looked
    _accept(tmp_path)
    t9 = tmp_path / "t9.csv"
    t9.write_text("region,maize,rice\nBantam,120,30\nRegion,Maize,Rice\nBatavia,200,45\n", encoding="utf-8")
    assert run("import", "book/p1/t9", str(t9), "--method", "typed by hand") == 0
    assert run("name", "book/p1/t9", "--ours", "Maize and rice by region") == 0
    for h in ("^1 Region = region", "^1 Maize = maize", "^1 Rice = rice"):
        assert run("header", "book/p1/t9", "--set", h) == 0
    asks = lambda: [it for it in _list()["items"] if str(it.get("key", "")).startswith("head-row-")]
    it = asks()[0]
    assert it["where"] == "book/p1/t9" and it["cells"] == ["r002"] and f"dig-a looked book/p1/t9 --item {it['key']}" in it["fix"]
    assert run("looked", "book/p1/t9", "--item", "head-row-00000000", "--seen", "x", "--because", "y") != 0      # not an item that asks now
    assert run("looked", "book/p1/t9", "--item", it["key"], "--because", "y") != 0                                  # what was seen is said
    assert run("looked", "book/p1/t9", "--item", it["key"], "--seen", "Region Maize Rice, printed again under Bantam",
               "--because", "the print repeats the head inside the table") == 0
    c = _list()
    assert not asks() and [s["key"] for s in c["stays"]] == [it["key"]]
    assert run("looked", "book/p1/t9", "--item", it["key"], "--withdraw") == 0
    assert asks()
    # the key is made of what the line says: the same row holding other words is another fact
    assert run("looked", "book/p1/t9", "--item", it["key"], "--seen", "Region Maize Rice", "--because", "printed twice") == 0
    assert not asks() and "stays because: printed twice" in R.brief("book", _list())
    assert looked.key_of("head-row", "book/p1/t9", ["r002:REGION MAIZE RICE"]) != it["key"]


def test_the_mechanical_log_is_written_when_dig_a_had_nothing_to_run(tmp_path, monkeypatch):
    """The refresh brief says dig-a ran what needs no judgement and names mechanical.log in the run folder; four TDC refreshes of
    2026-11-27 found no such file (the plan was empty and nothing was written). Now the log is there and says why nothing ran."""
    from diga import runner
    monkeypatch.setattr(runner, "mechanical_plan", lambda slug, unit, run=None: [])
    run = {"slug": "book", "unit": "t7", "dir": str(tmp_path / "run")}
    assert runner.run_mechanical(run) == []
    log = (tmp_path / "run" / "mechanical.log").read_text(encoding="utf-8")
    assert "dig-a ran nothing before you" in log and "Every item on the list is yours" in log
    assert "mechanical.log in your run folder" in runner.refresh_brief("book", "t7")
