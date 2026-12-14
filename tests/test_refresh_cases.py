"""Cases of refresh.py that only a comment held, as tests.

Real rows (tests/data/refresh_cases, cut from the library):

- fao_p22: fao-crops-1949 pdf 22 crops r011..r013. 'Israel' prod_1934_38 '(11)', its footnote key '10)' printed before it and set
  aside; the OCR read '10', the key alone.

Real words: tabgencom-fr-1928-p1 c003 (pdf 227), a remark on a table's box that names the headers.

The other cases are built: the figures '0,945' read '0.94' and '90' read '908' (no page recorded with them), a slipped machine
reading replaced with no diagnosis (the slips fixture's page), a notes table and the rest on the suite's own book."""
import csv
import json
from pathlib import Path

from diga import lib, pin, refresh as R, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS
from test_slips import slipped_book  # noqa: F401  (the fixture)
from test_viewer import _pin_by_hand

D = Path(__file__).parent / "data" / "refresh_cases"


def test_an_ocr_word_that_is_the_key_the_reading_set_aside_is_said_as_the_raised_key(library, tmp_path):
    case = json.loads((D / "fao_p22.json").read_text(encoding="utf-8"))
    f = tmp_path / "crops.csv"
    with f.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([case["columns"]] + case["rows"])
    assert run("import", "book/p1/crops", str(f), "--method", "cut from fao-crops-1949 p22") == 0
    k = case["key"]
    assert run("key", f"book/p1/crops/{k['row']}/{k['col']}", "--set", k["key"], "--seen", k["seen"]) == 0
    el = Element(lib.Ref.parse("book/p1/crops"))
    st = el.state()
    assert st["rows"][k["row"]][k["col"]] == "(11)" and el.keys(st)[(k["row"], k["col"])] == "10)"
    p = case["pin"]
    _pin_by_hand(el, [(p["row"], p["col"], p["status"], p["token"])])
    viewer._ATT_EL.clear()
    got = {(c["row"], c["col"]): why for c, why in R.ocr_cells(el, el.state(), habits={})}
    assert got[(p["row"], p["col"])] == R.RAISED_KEY


def test_hand_in_says_every_figure_the_ocr_item_holds_not_the_first_few(library, tmp_path):
    f = tmp_path / "many.csv"
    f.write_text("place,count\n" + "".join(f"P{i},{v}\n" for i, v in enumerate((41, 73, 12, 95, 38, 67, 24, 89, 56, 17))), encoding="utf-8")
    assert run("import", "book/p1/many", str(f), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/many"))
    cells = [(r, "count", "differs", "1") for r in el.state()["rows"]]
    _pin_by_hand(el, cells)
    viewer._ATT_EL.clear()
    out = R.ocr_lines("book", {"id": "u1", "pages": [1]})
    assert len(cells) == 10 and "… and 2 more" in out[0]
    assert sorted(x.split()[0] for x in out[1:]) == sorted(f"{r}/{c}" for r, c, _, _ in cells)


def test_the_brief_leaves_out_the_title_written_for_the_first_read(library):
    unit = {"id": "u1", "pages": [1], "title": "type it from crops: table 7"}
    c = R.checklist("book", unit, times={}, all_lessons=[], steps=[])
    assert c["title"] == unit["title"] and unit["title"] not in R.brief("book", c)


def test_a_comment_in_words_of_no_kind_is_taken_by_its_causes_words(library):
    from diga import harness as H
    H.path("book").write_text(HARNESS, encoding="utf-8")
    cm =viewer.add_comment("book", {"text": "look at this one", "page": 1, "by": "maintainer"})
    assert R.lesson_kinds(cm["text"]) == []
    assert run("complaints", "book", "--file", "u1", "--text", f"comment {cm['id']}: the boxes are off on this line") == 0
    L = next(x for x in R.lessons() if x.get("comment") == cm["id"])
    assert L["kinds"] == ["pins"]


def test_a_remark_on_a_box_that_names_the_headers_is_about_the_box():
    words = "the box doesnt include the headers on top. same happening with right table"       # tabgencom c003
    assert R.lesson_kinds(words) == ["pins"]
    assert "structure" in R.lesson_kinds("the box cuts the year lines spanning the table")


def test_a_lesson_reaches_by_its_recorded_reach():
    def L(reach, slug="a", page=5, at="2026-11-20"):
        return {"reach": reach, "slug": slug, "page": page, "at": at}
    assert R.reaches(L("project", slug="b"), "a", {1}, "2026-11-10")
    for reach in ("book", None):
        assert R.reaches(L(reach, page=9), "a", {1}, "2026-11-10") and not R.reaches(L(reach, slug="b"), "a", {5}, "2026-11-10")
    for reach in ("table", "cell"):
        assert R.reaches(L(reach), "a", {5}, "2026-11-10") and not R.reaches(L(reach), "a", {6}, "2026-11-10")
    assert not R.reaches(L("project"), "a", {5}, "2026-11-20") and not R.reaches(L("project", at=None), "a", {5}, None)


def test_a_digit_lost_or_gained_at_a_figures_edge_is_the_box_not_another_figure():
    reads = lambda w: {"paddle": w, "rapid": w}
    for value, word in (("0,945", "0.94"), ("90", "908")):
        assert R.ocr_worth({"token": word}, value, reads(word), False, {}) == (False, "no read of the same length")
    assert R.ocr_worth({"token": "1235"}, "12345", reads("1235"), False, {}) == (True, "two reads agree on 1235 (a digit more or less)")


def test_a_confusion_is_the_ocrs_habit_only_once_checked_cells_show_it_three_times():
    def keep(n_ocr, n_reading):
        return R.ocr_worth({"token": "1898"}, "1 398", {"paddle": "1898", "rapid": "1898"}, False, {("3", "8"): [n_ocr, n_reading]})[0]
    assert keep(2, 0) and not keep(3, 0) and not keep(3, 1) and keep(3, 2)


def test_a_project_step_recorded_twice_within_ten_minutes_counts_once(monkeypatch):
    from diga import harness as H
    at = ["2026-11-20T10:00:00+00:00", "2026-11-20T10:09:00+00:00", "2026-11-20T10:20:00+00:00"]
    monkeypatch.setattr(H, "project_events", lambda: [{"event": "project_improved", "at": a} for a in at] + [{"event": "other", "at": at[2]}])
    assert R.project_steps() == at[1:]
    assert R.version_at("2026-11-20T10:10:00+00:00") == 1 and R.version_at(None) == 0


def test_a_notes_tables_own_leading_mark_is_no_reference_to_guess(library, tmp_path):
    from test_marks import _keyed, _notes
    _notes(tmp_path, ["(3) Planned area.", "(5) 1935-39."])
    _keyed(tmp_path, "Bolivia | 4[3)] | 5\n")
    _keyed(tmp_path, "Planned area[3)] | 1 | 2\n1935-39[5)] | 3 | 4\n", name="fn_t")
    c = R.checklist("book", {"id": "u1", "pages": [1]})
    guessed = {it["where"] for it in c["items"] if it["kind"] == "refs" and "by the tool's guess" in it["what"]}
    assert guessed == {"book/p1/kk"}


def test_a_machine_reading_replaced_with_no_diagnosis_where_the_page_shows_it_slipped_is_listed(slipped_book):
    from diga.element import table
    el = Element(lib.Ref.parse("book/p1/t1"))
    slipped = [list(r["cells"].values()) for r in el.reading(el.state()["base"])["rows"]]       # imported: a typed table, never listed
    vlm = el.add_reading("table", *table(["label", "a", "b", "c"], slipped), {"reader": "vlm", "model": "fake"}, "test")["id"]
    el.adopt(vlm, "the vision model's reading", "test")
    el.adopt(el.add_reading("table", *table(["label", "a", "b", "c"], [list(t) for t in slipped_book]), {"reader": "typed"}, "test")["id"],
             "typed by hand", "test")

    def late():
        items, _ = R._unit_items("book", {"id": "u1", "pages": [1]})
        return [it["what"] for it in items if it["kind"] == "slips" and "no diagnosis recorded" in it["what"]]
    assert late() == [f"the reading was replaced with no diagnosis recorded, and the page shows the replaced reading slipped: {vlm} (r004..r007 +1)"]
    el.issue("r004", "a", "the reader put a and b one line up", "test", found_by="agent:slip")
    assert late() == []


def test_a_fixed_tool_complaint_marks_the_items_it_is_about_and_makes_none(library):
    items = [{"kind": "pins", "where": "book/p1", "what": "t7 never pinned"},
             {"kind": "names", "where": "book/p1/t7", "what": "1 elements with no name"}]
    lessons = [{"id": "book/c001", "slug": "book", "source": "complaint", "complaint": "c001", "at": "2026-11-20", "page": None,
                "ref": None, "reach": "project", "words": "pin boxes off", "kinds": ["pins", "names"], "no_error": False,
                "open": False, "status": "fixed"},
               {"id": "book/c002", "slug": "book", "source": "complaint", "complaint": "c002", "at": "2026-11-20", "page": None,
                "ref": None, "reach": "project", "words": "a pin box filed", "kinds": ["pins"], "no_error": False,
                "open": True, "status": "open"}]
    c = R.checklist("book", {"id": "u1", "pages": [1]}, times={}, all_lessons=lessons, steps=[], pre=(items, []))
    pins, names = (next(it for it in c["items"] if it["kind"] == k) for k in ("pins", "names"))
    assert pins["tool_fixes"] == ["book/c001"] and "tool_fixes" not in names
    assert c["tool_fixes"] == ["book/c001"] and not c["lessons_applied"] and not c["lessons_not_applying"]
    assert [it["kind"] for it in c["items"]] == ["pins", "names"] and not any(it.get("lessons") for it in c["items"])


def test_a_figure_in_a_sum_that_holds_is_backed_by_the_sum_before_any_reason_resting_on_the_reads(library):
    reads = {"paddle": "48", "rapid": "46"}
    assert R.ocr_worth({"token": "48"}, "45", reads, False, {}, in_sum=True) == (False, "the sums hold with the settled value")
    assert R.ocr_worth({"token": "7"}, "75", {"paddle": "7"}, False, {}, in_sum=True) == (False, "the sums hold with the settled value")
    assert R.ocr_worth({"token": "48"}, "45", reads, False, {})[1] == "the engines disagree among themselves"
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert {("r002", "rice"), ("r003", "rice")} <= R.holding_cells(el.state(), False, None)          # 30 + 45 = 75
    _pin_by_hand(el, [("r002", "rice", "near", "48"), ("r003", "rice", "differs", "7")])
    side = lib.read_json(pin.sidecar_path(el))
    side["cells"][0]["crop"] = {"dpi": 400, "paddle": "46"}
    lib.write_json(pin.sidecar_path(el), side)
    viewer._ATT_EL.clear()
    att = viewer.attention("book", 1, with_comments=False)
    info = {(e["row"], e["col"]): e for e in att["for_information"]}
    for cell in (("r002", "rice"), ("r003", "rice")):
        assert info[cell]["skip"] == "the sums hold with the settled value" and not info[cell].get("for_agent"), info[cell]
    assert not [e for e in att["entries"] if e["kind"] == "figure"]


def _grid(rows):
    cols = ["label", "x", "y", "total"]
    return {"columns": [{"id": c} for c in cols], "rows": {f"r{i + 1:03d}": dict(zip(cols, r)) for i, r in enumerate(rows)},
            "roles": {}, "spans": {}}


def test_a_cell_is_shown_the_first_sum_that_holds_over_one_that_does_not():
    lines = [["a", "1", "4", "6"], ["b", "2", "5", "7"], ["c", "4", "3", "7"], ["d", "3", "3", "6"], ["Total", "10", "15", "25"]]
    got = R.holding_sums(_grid(lines), False, None, every=True)
    assert got[("r002", "total")] == {"total": ["r002", "total"], "members": [["r002", "x"], ["r002", "y"]], "holds": True}
    assert got[("r001", "total")]["holds"] is False
    lines[0][3] = "5"
    got = R.holding_sums(_grid(lines), False, None, every=True)
    assert got[("r002", "total")]["total"] == ["r005", "total"] and got[("r002", "total")]["holds"]


def test_a_page_said_to_print_nothing_is_not_read_for_its_lines(library, monkeypatch):
    from diga import blank, coverage
    monkeypatch.setattr(blank, "statements", lambda slug: {1: {"seen": "an empty leaf"}})
    monkeypatch.setattr(blank, "holds", lambda slug, p: True)
    seen = []
    monkeypatch.setattr(coverage, "page", lambda slug, p, *a, **k: seen.append(p) or {"available": False})
    assert R.held_items("book", [1], answered={}) == [] and seen == []


# ---- what cannot be read leaves the rest of the list, or the hand-in, as it is ------------------------------------------------

def _fails(*a, **k):
    raise RuntimeError("cannot be read")


def test_a_book_whose_comments_cannot_be_read_teaches_nothing_and_stops_nothing(library, monkeypatch):
    from diga import harness as H
    H.path("book").write_text(HARNESS, encoding="utf-8")
    viewer.add_comment("book", {"text": "the boxes are off", "page": 1, "by": "maintainer"})
    assert [x["kinds"] for x in R.lessons()] == [["pins"]]
    monkeypatch.setattr(viewer, "comments", _fails)
    assert R.lessons() == []


def test_a_table_that_cannot_be_read_stops_no_hand_in_line(library, monkeypatch):
    unit = {"id": "u1", "pages": [1]}
    for name in ("left_items", "ocr_item"):
        monkeypatch.setattr(R, name, _fails)
    assert R.left_lines("book", unit) == [] and R.ocr_lines("book", unit) == []


def test_a_listing_that_fails_gives_no_items_and_stops_no_list(library, monkeypatch):
    from diga import aligned, glyphs, settles
    monkeypatch.setattr(aligned, "settle_items", _fails)
    monkeypatch.setattr(settles, "print_items", _fails)
    monkeypatch.setattr(glyphs, "items", _fails)
    assert R.settle_items("book", {1}) == [] and R.print_items("book", {1}) == [] and R.glyph_items("book", {1}) == []


def test_a_page_coverage_cannot_read_is_left_to_the_hand_in(library, monkeypatch):
    from diga import coverage
    monkeypatch.setattr(coverage, "page", _fails)
    assert R.held_items("book", [1], answered={}) == []


def test_no_pool_computes_nothing_here_and_leaves_the_units_to_be_read_one_at_a_time(library, monkeypatch):
    import concurrent.futures
    monkeypatch.setenv("DIGA_RECHECK_WORKERS", "2")
    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", _fails)
    assert R.unit_items_all("book", [{"id": "u1", "pages": [1]}, {"id": "u2", "pages": [1, 2]}]) == {}


def test_a_picture_box_judged_where_there_is_no_scan_says_nothing(library, monkeypatch):
    from diga import pictures
    monkeypatch.setattr(pictures, "index", lambda el, st=None, **k: {("figure", "p1"): ["r001"]})
    monkeypatch.setattr(pictures, "missing", lambda el, st=None: [])
    monkeypatch.setattr(pictures, "box_problems", _fails)
    assert R.picture_items("book", [1]) == []


def test_sums_that_cannot_be_read_back_nothing_and_a_cache_that_cannot_be_written_is_only_slower(library, monkeypatch):
    el = Element(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    monkeypatch.setattr(lib, "write_json", _fails)
    assert ("r002", "rice") in R.cell_sums(el, st, False, None)
    monkeypatch.setattr(lib, "read_json_shared", lambda p: {})
    monkeypatch.setattr(R, "holding_sums", _fails)
    assert R.cell_sums(el, st, False, None) == {}


def test_a_rule_that_cannot_run_hides_no_figure(library, monkeypatch):
    el = Element(lib.Ref.parse("book/p1/t7"))
    _pin_by_hand(el, [("r001", "maize", "differs", "20")])
    viewer._ATT_EL.clear()
    monkeypatch.setattr(R, "ocr_filter", _fails)
    got = [((c["row"], c["col"]), why) for c, why in R.ocr_cells(el, el.state(), habits={})]
    assert got == [(("r001", "maize"), "the OCR reads another figure")]


def test_a_page_with_no_rough_layer_or_a_reading_gone_says_nothing_of_slips(slipped_book, monkeypatch):
    from diga import slips
    from diga.element import table
    el = Element(lib.Ref.parse("book/p1/t1"))
    slipped = [list(r["cells"].values()) for r in el.reading(el.state()["base"])["rows"]]
    el.adopt(el.add_reading("table", *table(["label", "a", "b", "c"], slipped), {"reader": "vlm", "model": "fake"}, "test")["id"], "vlm", "test")
    el.adopt(el.add_reading("table", *table(["label", "a", "b", "c"], [list(t) for t in slipped_book]), {"reader": "typed"}, "test")["id"],
             "typed", "test")
    real = slips.of_element
    monkeypatch.setattr(slips, "of_element", lambda el, st=None, reading=None, others=True: _fails() if reading else real(el, st, others=others))
    items, _ = R._unit_items("book", {"id": "u1", "pages": [1]})
    assert not [it for it in items if it["kind"] == "slips"]
    monkeypatch.setattr(slips, "of_element", _fails)
    items, _ = R._unit_items("book", {"id": "u1", "pages": [1]})
    assert not [it for it in items if it["kind"] == "slips"]


def test_only_text_read_under_a_prompt_older_than_the_one_that_keeps_the_prints_characters_is_listed(library):
    from diga import readers
    words = "la superficie se répartit en trois catégories de terres, - terres"
    for page, version in ((1, "2026-11-11b"), (2, readers.PROMPT_VERSION)):
        el = Element(lib.Ref.parse(f"book/p{page}/text"))
        el.add_reading("text", [{"id": "text", "name": "text"}], [{"id": "l001", "cells": {"text": words}}],
                       {"reader": "vlm", "prompt_version": version}, "test")
    assert "2026-11-11b" < R.TEXT_AS_PRINTED <= readers.PROMPT_VERSION
    listed = {p: [it for it in R._unit_items("book", {"id": "u1", "pages": [p]})[0] if it.get("ask") == "dash-as-hyphen"
                  or "read before running text" in it["what"]] for p in (1, 2)}
    assert len(listed[1]) == 1 and "2026-11-11b" in listed[1][0]["what"] and listed[2] == []


def test_a_step_made_before_a_refresh_is_still_behind_when_its_item_is_newer_than_the_refresh_checklist():
    c = {"since": "2026-11-20T00:00:00+00:00", "refreshed_system": {"checklist": 21}, "counts": {"slips": 1}}
    steps = [{"at": "2026-11-10T00:00:00+00:00", "what": "slips found on the page", "items": ["slips"], "source": "project"},
             {"at": "2026-11-10T00:00:00+00:00", "what": "cites", "items": ["cites"], "source": "project"}]
    got = R.behind(c, steps)
    assert [s["what"] for s in got] == [f"checklist 21 -> {R.CHECKLIST}", "slips found on the page"]
    assert got[1]["open"] == ["slips"] and R.ITEM_SINCE["slips"] > 21 >= R.ITEM_SINCE["cites"]


# ---- the reasons of the branches, one by one -----------------------------------------------------------------------------------

def test_the_viewers_target_prefix_is_not_the_comments_words():
    assert R.lesson_kinds("[column header: ‘TAUX’] is this right?") == []


def test_a_complaint_a_comment_names_as_its_cause_is_that_comments_lesson_not_a_second_one(library):
    from diga import harness as H
    H.path("book").write_text(HARNESS, encoding="utf-8")
    cm = viewer.add_comment("book", {"text": "look at this one", "page": 1, "by": "maintainer"})
    assert run("complaints", "book", "--file", "u1", "--text", f"comment {cm['id']}: the boxes are off", "--scope-new", "diga") == 0
    assert run("complaints", "book", "--file", "u1", "--text", "the sums are off", "--scope-new", "diga") == 0
    got = R.lessons()
    assert [x["source"] for x in got] == ["comment", "complaint"] and "sums" in got[1]["words"]


def test_a_sum_doubt_dig_a_explained_and_someone_decided_on_after_needs_nothing():
    i = {"id": "i001", "detail": {}}
    explained = [{"event": "explain", "issue": "i001", "n": 3}]
    assert R._sum_state(None, i, explained) == "untried"
    assert R._sum_state(None, i, explained + [{"event": "decide", "issue": "i001", "n": 4}]) is None


def test_a_doubt_the_unclaimed_check_raised_is_not_left_for_a_person():
    el = type("El", (), {"ref": "book/p1/t7"})()
    issue = {"id": "i001", "row": "r001", "col": "maize", "open": True, "use": "120", "why": ["misprint"]}
    st = {"issues": {"i001": issue}, "rows": {"r001": {"maize": "120"}}, "suggestions": {}}
    assert [x["kind"] for x in R.left_items(el, st)] == ["slip"]
    issue["found_by"] = "check:unclaimed"
    assert R.left_items(el, st) == []


class _Fake:
    def __init__(self, ref, issues=None, events=()):
        self.ref, self._issues, self._events = lib.Ref.parse(ref), issues or {}, list(events)

    def state(self, events=None):
        return {"issues": self._issues}

    def events(self):
        return self._events


def test_a_long_decision_in_dig_as_own_words_is_not_an_agents_paragraph(library, monkeypatch):
    from diga import element, facts
    long = "x " * (facts.MAX_TEXT + 10)
    issues = {"i1": {"id": "i1", "open": True, "decision": long, "decided_by": "agent"},
              "i2": {"id": "i2", "open": True, "decision": long, "decided_by": "dig-a check"},
              "i3": {"id": "i3", "open": True, "decision": long, "decided_by": "dig-a fix"}}
    monkeypatch.setattr(element, "all_elements", lambda slug, pages=None, **k: [_Fake("book/p1/t7", issues)])
    assert [d["issue"] for d in R.long_decisions("book")] == ["i1"]


def test_a_refresh_asks_for_seen_only_where_no_checked_relation_backs_the_correction_and_lists_only_adopts_over_older_ones(library, monkeypatch):
    from diga import element
    at = "2026-11-20T00:00:00+00:00"
    rel = {"evidence": [{"kind": "relation", "holds": True}]}
    a = _Fake("book/p1/t7", events=[{"event": "correct", "at": "2026-11-21", "row": "r001", "col": "maize", "before": "1", "after": "2", "fact": rel},
                                    {"event": "correct", "at": "2026-11-21", "row": "r002", "col": "maize", "before": "1", "after": "2"}])
    b = _Fake("book/p1/t8", events=[{"event": "adopt", "at": "2026-11-21"}])
    c = _Fake("book/p1/t9", events=[{"event": "adopt", "at": "2026-11-01"}, {"event": "adopt", "at": "2026-11-21"}])
    monkeypatch.setattr(element, "all_elements", lambda slug, pages=None, **k: [a, b, c])
    ch = R.changes_since("book", {"pages": [1]}, at)
    assert ch["unseen"] == ["book/p1/t7/r002/maize '1' -> '2'"] and len(ch["corrections"]) == 2
    assert ch["adopted"] == ["book/p1/t9"]


def test_a_misplaced_line_answered_stands_and_is_not_asked_again(monkeypatch):
    from diga import blank, coverage, harness as H
    unheld = [{"how": "misplaced", "key": "held-1", "text": "Maize", "y": 100, "by": "book/p1/t7/r001", "with": "book/p1/text/b001"}]
    monkeypatch.setattr(blank, "statements", lambda slug: {})
    monkeypatch.setattr(H, "left_out_pages", lambda slug: set())
    monkeypatch.setattr(coverage, "page", lambda slug, p: {"available": True, "slug": "book", "unheld": unheld})
    monkeypatch.setattr(coverage, "answered", lambda slug, r: ([], []))
    monkeypatch.setattr(R, "twin_record", lambda slug, p, twin: "")
    assert [it["kind"] for it in R.held_items("book", [1], answered={})] == ["held"]
    stays: list = []
    assert R.held_items("book", [1], answered={("book/p1", "held-1"): {"by": "agent", "because": "both"}}, stays=stays) == []
    assert [s["key"] for s in stays] == ["held-1"]


def test_an_answer_whose_claim_no_longer_holds_is_asked_again():
    from diga import looked
    where, fact = "book/p1/t7", ["r001:Maize"]
    key = looked.key_of("head-row", where, fact)
    answered = {(where, key): {"by": "agent", "because": "printed again below"}}
    for check, listed in ((lambda: None, False), (lambda: "r001 stands on the table's printed head", True)):
        items, stays = [], []
        R._adder("book", "u1", items, stays, answered)("structure", where, "the head typed again", "fix", ask="head-row",
                                                         check=check, fact=fact, cells=["r001"])
        assert bool(items) is listed and bool(stays) is not listed
    assert "asked again: r001 stands on the table's printed head" in items[0]["what"]


def test_hand_in_lists_the_ocr_places_of_a_text_too(library, monkeypatch, tmp_path):
    f = tmp_path / "text.csv"
    f.write_text("text\nThe crop of 1938 was 120 tons.\n", encoding="utf-8")
    assert run("import", "book/p1/text", str(f), "--method", "typed by hand", "--kind", "text") == 0
    monkeypatch.setattr(R, "ocr_item", lambda el, st, habits=None: {"what": "1 places", "every": [], "fix": "", "cells": []})
    assert {x.split()[1].rstrip(":") for x in R.ocr_lines("book", {"pages": [1]})} == {"book/p1/t7", "book/p1/text"}


def test_a_figure_an_agent_boxed_by_hand_is_not_one_with_no_box(library):
    from test_refresh import _pin_sidecar
    _pin_sidecar("book/p1/t7", [{"row": "r001", "col": "maize", "status": pin.FIT_STATUSES[0], "how": "agent", "box": [1, 1, 2, 2]},
                                {"row": "r002", "col": "maize", "status": pin.FIT_STATUSES[0], "how": "token", "box": [1, 1, 2, 2]}])
    items, _ = R._unit_items("book", {"id": "u1", "pages": [1]})
    nobox = [it for it in items if it["kind"] == "pins" and "no box of their own" in it["what"]]
    assert [it["cells"] for it in nobox] == [["r002/maize"]]


def test_a_cached_sum_of_an_older_shape_is_mined_again(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    key = f"{el.ref}|{pin.fingerprint(st)}|False|None"
    lib.write_json(lib.cache_dir("book") / "holding.json", {key: {"r002|rice": {"total": ["r003", "rice"], "members": []}}})
    got = R.cell_sums(el, st, False, None)
    assert got[("r002", "rice")]["holds"] is True and got[("r002", "rice")]["members"]


def _items(page=1):
    return R._unit_items("book", {"id": "u1", "pages": [page]})[0]


def _blocks_page(prompt="2026-11-14a"):
    tx = Element(lib.Ref.parse("book/p1/text"))
    rows = [{"id": "b001", "cells": {"text": "TABLE 7"}, "role": "heading"},
            {"id": "b002", "cells": {"text": "The crops grew as follows:- and so on"}, "role": "paragraph"},
            {"id": "b003", "cells": {"text": "region | maize"}, "role": "table", "box": [100, 300, 900, 600]},
            {"id": "b004", "cells": {"text": "Source: the census."}, "role": "paragraph"}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "prompt_version": prompt}, "test")
    return tx


def test_a_page_read_whole_as_blocks_says_what_its_build_lacks_and_never_that_it_is_unread(library):
    assert any("has not been read" in it["what"] for it in _items())
    _blocks_page()
    got = [it["what"] for it in _items() if it["kind"] == "build"]
    assert not any("has not been read" in w for w in got)
    assert any(w.startswith("1 table the page prints that no part holds: b003") for w in got)
    assert any("read before running text was written with the print's own characters" in w for w in got)
    assert any(w.startswith("is this page really one flat run? Its reading gives 4 blocks") for w in got)
    assert any("does not say where 1 of its tables or figures stand (t7)" in w for w in got)


def test_the_build_items_say_what_the_page_tools_find(library, monkeypatch):
    from diga import blocks, lines, paras, viewer as V, witness
    _blocks_page()
    monkeypatch.setattr(lines, "view", lambda el, st: {"lines": {"b002": [{"join": {"text": "fol lows", "printed": "fol-"}}]}})
    monkeypatch.setattr(blocks, "unplaced_lines", lambda st, rd: [{"part": "book/p1/t7", "rows": ["r002"], "after": "b001"}])
    monkeypatch.setattr(blocks, "place_faults", lambda el, st, bl=None: [{"a": "b001", "a_part": None, "a_box": [0, 0, 9, 9], "b": "b002",
                                                                        "b_part": None, "b_box": [0, 0, 9, 9], "share": 0.5}])
    monkeypatch.setattr(paras, "part_disagrees", lambda bl: [{"block": "b002", "part": "book/p1/t7", "rows": ["r001"], "read": "120",
                                                              "part_says": "121", "read_all": "120", "part_all": "121"}])
    monkeypatch.setattr(paras, "lines_set_apart", lambda el, st, bl=None: [{"block": "b002", "part": None, "row": "r001", "text": "TITLE"}])
    monkeypatch.setattr(paras, "blocks", lambda el, st, **k: [{"part": "book/p1/text"}])
    monkeypatch.setattr(witness, "_units", lambda el, st: [{"row": "b001", "boxes": [[0, 100, 100, 110]]}, {"row": "b004", "boxes": [[0, 800, 100, 810]]}])
    monkeypatch.setattr(V, "regions", lambda boxes, gap=None: [[0, 100, 100, 110], [0, 800, 100, 810]])
    got = [it["what"] for it in _items() if it["kind"] in ("build", "structure")]
    for said in ("1 place where the print ends a line on a hyphen", "1 line of t7 (r002) stand nowhere in the page's build",
                 "1 pair of blocks of the build stand on the same print", "1 block of the build and the part's lines it names read otherwise",
                 "1 line the print sets apart", "text is printed in 2 separate places"):
        assert any(said in w for w in got), said


def test_a_page_said_to_print_nothing_has_no_build_to_read(library, monkeypatch):
    from diga import blank
    assert any("has not been read" in it["what"] for it in _items())
    monkeypatch.setattr(blank, "said", lambda slug, pg: {"seen": "an empty leaf"})
    monkeypatch.setattr(blank, "holds", lambda slug, pg: True)
    assert not any("has not been read" in it["what"] for it in _items())


def test_each_table_item_says_what_its_tool_finds(library, monkeypatch):
    from diga import checks, covnotes, element, items as I, slips, typed
    monkeypatch.setattr(I, "repeats_table", lambda el, st=None: {"r001": "book/p1/t8"} if el.ref.element == "t7" else {})
    monkeypatch.setattr(I, "head_lines_outside", lambda el, st=None: {"r002": "book/p1/t8"} if el.ref.element == "t7" else {})
    monkeypatch.setattr(I, "rows_that_are_the_head", lambda st: ["r003"])
    monkeypatch.setattr(I, "head_row_place", lambda el, st, r: {"where": "head", "row_y": [10, 12], "head_y": [8, 9], "why": "its boxes"})
    monkeypatch.setattr(element, "dropped_unsaid", lambda el, st: {"spans": [{"row": "r001", "cols": ["maize"], "anchor": "maize", "seen": "x"}],
                                                                   "roles": [], "adopt": 3})
    monkeypatch.setattr(slips, "of_element", lambda el, st=None, reading=None, others=True: [] if reading else [
        {"rows": ["r001", "r002"], "cols": ["maize"], "shift": 1, "n": 2, "key": "k1"}, {"rows": ["r002", "r003"], "cols": ["rice"], "shift": 1, "n": 2, "key": "k2"}])
    monkeypatch.setattr(checks, "brace_cells", lambda st, fmt=None: [{"row": "r001", "col": "region", "text": "{ Bantam", "kind": "brace"},
                                                                    {"row": "r002", "col": "region", "text": "{ Batavia", "kind": "brace"}])
    monkeypatch.setattr(typed, "unanswered", lambda el, st=None: [{"row": "r001", "col": "maize"}])
    monkeypatch.setattr(typed, "say", lambda x: "r001/maize typed 120, the vision model read 126")
    monkeypatch.setattr(covnotes, "unstructured", lambda slug, pages: [{"ref": "book/p1/footnotes", "row": "r001", "page": 1, "mark": "1",
                                                                        "text": "includes the islands"}])
    monkeypatch.setattr(R, "header_part_items", lambda slug, pages: [("book/p1/t7", [{"said": "Maize (cut)", "key": "k", "text": "Maize"}])])
    monkeypatch.setattr(R, "facts_items", lambda slug, pages: [dict(kind="facts", where="book/p1/t7", what="1 open doubts whose decision is a paragraph", fix="f")])
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.issue("r001", "maize", "a run one line off", "test", found_by="check:slip", detail={"key": "k1"})
    el.issue("r002", "region", "a brace", "test", found_by="check:brace")
    got = {(it["kind"], it["what"].split(":")[0]) for it in _items()}
    for want in (("structure", "1 lines are printed inside the table book/p1/t8 (its column heads typed here again as text)"),
                 ("structure", "1 lines stand inside the table book/p1/t8 as the page's layout sees it, above the head the table records, and its head does not hold them"),
                 ("slips", "1 runs of figures printed a line or more off the lines the table has them on"),
                 ("braces", "1 cells a brace was read into, or lines that lost the label beside their brace"),
                 ("typed", "1 figures typed by an agent where the vision model read another, nothing recorded of what is printed"),
                 ("coverage", "1 footnotes define an area or a date of change and have no coverage note"),
                 ("placement", "1 head cell boxed on part of their print"),
                 ("facts", "1 open doubts whose decision is a paragraph")):
        assert want in got, want
    whats = [it["what"] for it in _items()]
    assert any("ON the table's printed head (its boxes" in w for w in whats)
    assert any("1 spans and 0 line roles recorded on this table were dropped unsaid" in w for w in whats)


def test_hand_in_refuses_a_tables_head_typed_again_as_text(library, monkeypatch):
    from diga import items as I
    monkeypatch.setattr(I, "repeats_table", lambda el, st=None: {"r001": "book/p1/t8"} if el.ref.element == "t7" else {})
    assert any("1 lines are printed inside the table book/p1/t8" in x for x in R.faithful_items("book", [1]))


def test_a_mark_the_tool_led_to_a_note_by_a_guess_is_said_for_the_agent(library, monkeypatch):
    from diga import viewer as V
    links = {"r001|maize": [{"mark": "3", "among": 2, "ref": "book/p1/footnotes", "row": "r001"}],
             "r002|maize": [{"mark": "4", "via": "near", "ref": "book/p2/footnotes", "row": "r005", "page": 2}],
             "r003|maize": [{"mark": "5", "ref": "book/p1/footnotes", "row": "r002"}]}
    monkeypatch.setattr(V, "_marks_view", lambda el, st, keys: {"footnotes": links} if el.ref.element == "t7" else {})
    [it] = [it for it in _items() if it["kind"] == "refs" and "by the tool's guess" in it["what"]]
    assert it["cells"] == ["r001/maize", "r002/maize"]
    assert "(3) is printed 2 times among the notes at p1/footnotes; the first (r001) was taken" in it["what"]
    assert "(4) was taken to be the nearest note with that mark (p2/footnotes/r005, pdf 2)" in it["what"]
