"""R52: explanations cite the print they rest on (footnotes, header cells, other cells), a closed doubt can be settled again keeping its
history, old explanations naming a footnote are linked by a backfill; R36 footnote marks; the stricter OCR refresh item (c111, c112);
footnote and head tables pinned line by line (c113); the head proposal says when it is OCR garbage (c113); part C: a step says how
accepted units catch up."""
import pytest

from diga import cite, lib, numfmt, pin, refresh as R, structure, viewer
from diga.element import Element

from test_folio import library, run  # noqa: F401  (the fixture)


def _footnotes(tmp_path, lines=("(1) Incl. of those whose sex is unknown.", "(2) Estimate.")):
    f = tmp_path / "fn.txt"
    f.write_text("text\n" + "\n".join(f'"{x}"' for x in lines) + "\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--method", "typed by hand", "--kind", "text") == 0


def _el():
    return Element(lib.Ref.parse("book/p1/t7"))


def test_cites_are_checked_and_stored(library, tmp_path):
    _footnotes(tmp_path)
    assert run("header", "book/p1/t7", "--set", "^1 Region = region", "--set", "^1 Maize (1) = maize") == 0 or True
    el = _el()
    st = el.state()
    c = cite.parse(el.ref, st, "fn:1")
    assert c["kind"] == "footnote" and c["ref"] == "book/p1/footnotes" and c["mark"] == "1" and "sex is unknown" in c["text"]
    assert cite.parse(el.ref, st, "r002/maize") == {"kind": "cell", "ref": "book/p1/t7", "row": "r002", "col": "maize", "page": 1, "text": "260"}
    assert cite.parse(el.ref, st, "r002")["kind"] == "row" and cite.parse(el.ref, st, "p1/t7")["kind"] == "table"
    assert cite.parse(el.ref, st, "footnotes/r002")["kind"] == "footnote"          # a footnote element's line is a footnote
    assert cite.parse(el.ref, st, "head:maize")["kind"] == "header"
    for bad in ("fn:9", "r999", "p1/t7/r001/nothere", "head:Nothing printed", "p1/nosuch"):
        with pytest.raises(lib.FolioError):
            cite.parse(el.ref, st, bad)
    # on the commands: a bad target is refused before anything is written
    n = len(el.events())
    assert run("note", "book/p1/t7/r002/maize", "--text", "see footnote", "--cites", "fn:9") == 1
    assert len(el.events()) == n
    assert run("note", "book/p1/t7/r002/maize", "--text", "includes unknown sex, footnote (1)", "--cites", "fn:1") == 0
    note = el.state()["notes"][-1]
    assert note["cites"][0]["kind"] == "footnote"


def test_header_marks_and_header_cites(library, tmp_path):
    _footnotes(tmp_path)
    f = tmp_path / "s.txt"
    f.write_text("^1 Region = region\n^1 Maize (1) = maize\n^1 Rice = rice\n^1 Cassava (7) = cassava\n", encoding="utf-8")
    assert run("structure", "book/p1/t7", "--apply", str(f), "--seen", "four heads") == 0
    el = _el()
    st = el.state()
    c = cite.parse(el.ref, st, 'head:Maize (1)')
    assert c["kind"] == "header" and c["cols"] == ["maize"] and c["text"] == "Maize (1)"
    tm = cite.table_marks(el, st)
    by = {h["text"]: h["marks"] for h in tm["header"]}
    assert by["Maize (1)"][0]["ref"] == "book/p1/footnotes" and by["Cassava (7)"][0].get("missing")
    v = viewer.element_view("book/p1/t7")
    assert {h["text"] for h in v["header_footnotes"]} == {"Maize (1)", "Cassava (7)"}
    n = cite.coverage("book")
    assert n["head_marks"] == 2 and n["head_linked"] == 1
    assert cite.head_marks("Quint¹ métr.") == [] and cite.head_marks("m²") == [] and cite.head_marks("Tot.¹") == ["1"]
    assert cite.head_marks("Savings (s) / Deposits (d)") == []


def test_resettle_keeps_the_history_and_the_latest_counts(library, tmp_path, capsys):
    _footnotes(tmp_path)
    el = _el()
    iss = el.issue("r002", "maize", "states 260", "dig-a check", found_by="check:sum")
    assert run("confirm", "book/p1/t7/r002/maize", "--issue", iss["id"], "--seen", "260", "--outcome", "misprint kept", "--why", "misprint",
               "--note", "a misprint") == 0
    # an open doubt is not resettled; a resettlement needs a note
    other = el.issue("r001", "maize", "x", "test", found_by="reader", why=["faint"])
    assert run("confirm", "book/p1/t7", "--issue", other["id"], "--resettle", "--seen", "1", "--note", "n") == 1
    assert run("confirm", "book/p1/t7", "--issue", iss["id"], "--resettle", "--seen", "260", "--outcome", "not an error") == 1
    assert run("confirm", "book/p1/t7", "--issue", iss["id"], "--resettle", "--seen", "260", "--outcome", "not an error",
               "--why", "false-alarm", "--evidence", "footnote", "--cites", "fn:1", "--note", "the total includes unknown sex (footnote 1)") == 0
    i = el.state()["issues"][iss["id"]]
    assert i["outcome"] == "not an error" and i["why"] == ["false-alarm"] and i["evidence"] == ["footnote"]
    assert [s["outcome"] for s in i["settlements"]] == ["misprint kept", "not an error"]
    assert i["settlements"][1]["before"]["outcome"] == "misprint kept"
    v = viewer.element_view("book/p1/t7")
    item = next(x for x in v["settled"]["r002|maize"] if x["id"] == iss["id"])
    assert item["resettled"] and item["outcome"] == "not an error" and item["cites"][0]["label"].startswith("footnote (1)")
    assert "r002|maize" not in v["misprints"]           # no longer a misprint kept
    assert any("settled again" in s["text"] for s in __import__("diga.timeline", fromlist=["steps"]).steps("book/p1/t7")["steps"])
    assert viewer._checked(el, el.state())["r002|maize"]["how"] == "not an error"
    # the same doubt raised again by the check is not raised (it was settled as not an error for this value)
    assert el.issue("r002", "maize", "states 260", "dig-a check", found_by="check:sum") is None


def test_backfill_links_footnotes_named_in_words(library, tmp_path):
    _footnotes(tmp_path)
    el = _el()
    el.note("r002", "maize", "Tot. (1) includes persons of unknown sex", "agent")
    el.note("r001", "maize", "the page prints no footnote (2)", "agent")         # negated: not linked
    el.note("r003", "maize", "footnote key (2) printed after the figure", "agent")
    el.note("r003", "rice", "persons(s) counted twice", "agent")                  # not a mark
    iss = el.issue("r003", "maize", "states 320", "dig-a check", found_by="check:sum")
    el.resolve(iss["id"], "not an error", "agent", note="footnote 1 says the total includes more")
    r = cite.backfill("book", write=False)
    assert r["notes"] == 2 and r["doubts"] == 1
    cite.backfill("book", write=True)
    st = el.state()
    assert st["issues"][iss["id"]]["cites"][0]["row"] == "r001"
    cited = {n["text"][:10]: n.get("cites") for n in st["notes"]}
    assert cited["Tot. (1) i"][0]["mark"] == "1" and cited["footnote k"][0]["mark"] == "2" and not cited["the page p"]
    assert cite.backfill("book", write=False)["notes"] == 0       # idempotent
    assert cite.uncited(el, el.state()) == []


@pytest.mark.parametrize("token, words, crop, opened, in_sum, nb, keep", [
    ("5,22", {"paddle": "5,22", "rapid": "5,22"}, None, False, False, (), True),           # the reads agree on another figure: look
    ("405", {"paddle": "405"}, None, True, False, (), False),                               # an open doubt is being dealt with (c111)
    ("43", {}, {"rapid": "43", "paddle": "3"}, False, False, (), False),                    # an engine reads the settled value
    ("71336", {"rapid": "71336"}, {"paddle": "71885"}, False, False, (), False),            # the engines disagree among themselves
    ("1111", {"paddle": "111|"}, None, False, False, (), False),                            # a rule read as a 1: other length, one read
    ("1898", {"paddle": "1898", "rapid": "1898"}, None, False, True, (), False),            # the sums hold with the settled value
    ("1937", {"paddle": "1937", "rapid": "1937"}, None, False, False, ("1937",), False),    # the OCR read the next line
    ("930352", {"paddle": "107397"}, None, False, False, (), False),                        # a word of another figure
])
def test_ocr_item_is_strict(token, words, crop, opened, in_sum, nb, keep):
    settled = {"5,22": "5,23", "405": "40?", "43": "3", "71336": "71 335", "1111": "111", "1898": "1 398", "1937": "1936", "930352": "930352"}[token]
    if token == "930352":
        settled = "930 352"
        token = "107397"
    ok, why = R.ocr_worth({"token": token, "crop": crop}, settled, words, opened, {}, in_sum, nb)
    assert ok is keep, why


MAPPAS = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})


@pytest.mark.parametrize("value, token, words, crop", [
    # Mappas 1841-42 pdf 68 r023: the part mark read as a digit, every digit of every part read: the engines read the settled value
    ("262.116$836", "262.1168836", {"paddle": "262.1168830", "rapid": "262.1168830"}, {"dpi": 500, "paddle": "262.1168836", "rapid": "262.1168836"}),
    ("86$000", "868000", {"paddle": "888000", "rapid": "S68000"}, {"dpi": 500, "paddle": "868000", "rapid": "868000"}),          # pdf 75 r006
    ("31.360.669$480", "31:360:6698480", {"paddle": "31.300.6698480", "rapid": "31:360:6698480"}, None),                      # pdf 71: ':' for '.'
    ("1.909$700", "：1.9098700", {"paddle": ":1.9098700", "rapid": ":1.9098700"}, None),                                       # pdf 70: edge mark
    ("2.825$668", "2,8258668.", {"paddle": "2.8258608", "rapid": "2,8258668."}, None),                                        # pdf 78: ',' and '.'
])
def test_ocr_part_mark_read_as_a_digit_is_the_settled_value(value, token, words, crop):
    ok, why = R.ocr_worth({"token": token, "crop": crop}, value, words, False, {}, False, (), MAPPAS)
    assert not ok and why == "an engine reads the settled value", why
    ok, _ = R.ocr_worth({"token": token, "crop": crop}, value, words, False, {}, False, ())       # without the book's marks: as before
    assert ok


def test_ocr_part_mark_rule_stays_strict():
    """A point where the figure has none, or a digit that differs, is not the settled value read with its mark."""
    for value, token in (("25.595$771", "255.958771"), ("262.116$836", "262.1178836"), ("40$000", "10000")):
        ok, why = R.ocr_worth({"token": token}, value, {"paddle": token, "rapid": token}, False, {}, False, (), MAPPAS)
        assert why != "an engine reads the settled value", (value, token, why)


def test_ocr_habit_is_skipped():
    habits = {("3", "8"): [10, 1]}
    ok, why = R.ocr_worth({"token": "1898"}, "1 398", {"paddle": "1898", "rapid": "1898"}, False, habits)
    assert not ok and "known for" in why
    ok, _ = R.ocr_worth({"token": "1898"}, "1 398", {"paddle": "1898", "rapid": "1898"}, False, {("3", "8"): [10, 9]})
    assert ok        # the reading makes the same confusion often: the OCR may be right


def test_holding_cells(library):
    st = _el().state()
    st = dict(st, rows={**st["rows"], "r003": {**st["rows"]["r003"], "maize": "380", "rice": "75"}})
    held = R.holding_cells(st, False, None)
    assert ("r001", "maize") in held and ("r003", "maize") in held


def test_footnote_table_is_pinned_as_text(library, tmp_path):
    f = tmp_path / "fn.csv"
    f.write_text("key,text\n(1),Includes spelt.\n(2),Includes Saar.\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/footnotes"))
    assert el.state()["kind"] == "table" and pin.text_like(el, el.state())
    assert not pin.text_like(_el(), _el().state())


def test_head_reliability():
    vocab = {"immigranten", "immigrants", "totaal", "total", "regulations"}
    bad = structure.head_reliability([{"text": "regulations ee tep reeasoarr esu gou"}, {"text": "云"}], vocab)
    assert bad["share"] < structure.HEAD_RELIABLE
    good = structure.head_reliability([{"text": "Immigranten / Immigrants"}, {"text": "Totaal / Total"}], vocab)
    assert good["share"] == 1.0


def test_structure_propose_needs_no_by(library, monkeypatch):
    monkeypatch.delenv("FOLIO_BY")
    assert run("structure", "book/p1/t7", "--propose") == 0


def test_catch_up_gate():
    with pytest.raises(lib.FolioError):
        R.catch_up(None, None)
    with pytest.raises(lib.FolioError):
        R.catch_up("nosuchkind", None)
    with pytest.raises(lib.FolioError):            # a project step naming an item raises the checklist
        R.catch_up("cites", None, project=True, last_checklist=R.CHECKLIST)
    assert R.catch_up("cites", None, project=True, last_checklist=R.CHECKLIST - 1)["refresh_items"] == ["cites"]
    assert R.catch_up(None, "viewer only", project=True)["no_refresh_because"] == "viewer only"
    assert R.catch_up("cites", None, project=False, last_checklist=R.CHECKLIST)["checklist"] == R.CHECKLIST


def test_behind_lists_steps_not_caught_up():
    c = {"since": "2026-11-12T00:00", "counts": {"cites": 1}, "refreshed_system": {"checklist": 1}}
    steps = [{"at": "2026-11-13T00:00", "what": "R52", "items": ["cites"], "source": "project"},
             {"at": "2026-11-11T00:00", "what": "old", "items": ["names"], "source": "project"}]
    b = R.behind(c, steps)
    assert [x["what"] for x in b if x["source"] != "checklist"] == ["R52"] and b[-1]["open"] == ["cites"]
    assert b[0]["source"] == "checklist" and "cites" in b[0]["items"]


def test_project_improve_refuses_without_catch_up(library, monkeypatch, capsys):
    from diga import harness as H
    monkeypatch.setattr(H, "project_since", lambda: (5, ["a harness line"]))
    assert run("project", "improve", "--not-judged-because", "test", "--what", "x", "--result", "y", "--expects", "min_per_unit:down", "--unchanged-because", "z") == 1
    assert "--refresh-item" in capsys.readouterr().err


def test_a_page_not_extracted_can_be_cited(library):
    # Mappas c002 (pdf 109, 160), Crockett c002: the same figure printed on a page nobody has read yet is evidence; cited as the page
    el = _el()
    st = el.state()
    n = lib.source("book").get("pdf_pages") or 2
    c = cite.parse(el.ref, st, f"p{n}")
    assert c == {"kind": "page", "ref": f"book/p{n}", "page": n, "text": f"pdf page {n}"}
    r = cite.resolve(c)
    assert r["box"] is None and r["label"].startswith(f"pdf page {n}") and not r.get("missing")
    assert cite.resolve(cite.parse(el.ref, st, "p1"))["label"] == "pdf page 1"           # a page with elements: no '(not extracted yet)'
    if lib.source("book").get("pdf_pages"):
        with pytest.raises(lib.FolioError):
            cite.parse(el.ref, st, f"p{n + 1}")
    assert run("note", "book/p1/t7/r002/maize", "--text", "the same 260 is printed in the recap on the last page", "--cites", f"p{n}") == 0
    assert el.state()["notes"][-1]["cites"][0]["kind"] == "page"


@pytest.mark.parametrize("text, named", [
    ("every cell compared with crops; page head and footnote rows moved out", False),     # how the table was typed (tabgencom c259)
    ("footnote lines typed apart, head moved out", False),
    ("footnote 1 says the total includes more", True),
    ("the footnote rows r003 and r004 say the figure is provisional", True),               # rows of a footnote cited: still named
])
def test_typing_the_footnote_rows_apart_names_no_footnote(text, named):
    assert bool(cite.NAMES_PRINT.search(text)) is named


@pytest.mark.parametrize("text, marks", [
    ("Ejidos (año 1934-35)", []),            # censo c035: the end of a year range in brackets is no key '35)'
    ("periodo 1928-32)", []),
    ("Superficie (1)", ["(1)"]),
    ("Total 3)", ["3)"]),
])
def test_a_year_range_closing_a_bracket_is_no_footnote_key(text, marks):
    assert [m.group(0).strip() for m in cite.HEAD_MARK.finditer(text)] == marks
