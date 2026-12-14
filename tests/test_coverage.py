"""Coverage by place (coverage.py): a printed line is held by the part that stands where it is printed, not by the same words printed
elsewhere on the page. Regression: Mulhall 1899 pdf 665 and 658, an unruled table whose rows ('Rice 730,000', 'Total 16,200,000')
repeat words another table of the page holds lost its part when an old column text was retired, and the bag-of-words check said
nothing."""
from diga import coverage, harness, lib, words
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)


def _store_words(slug, page, toks):
    words.save_engine(slug, page, "rapid", {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0,
                                            "tokens": [list(t) for t in toks], "fit": {"skipped": "made-up boxes"}}, 200)


# the page: a ruled table at the top, and the same names and figures printed again lower down as an unruled table of their own
TOP = [["Rice", 100, 100, 150, 110, .99], ["730,000", 300, 100, 380, 110, .99],
       ["Total", 100, 120, 150, 130, .99], ["16,200,000", 300, 120, 400, 130, .99]]
LOW = [["Rice", 100, 500, 150, 510, .99], ["730,000", 300, 500, 380, 510, .99],
       ["Total", 100, 520, 150, 530, .99], ["16,200,000", 300, 520, 400, 530, .99]]


def _table(tmp_path, name, rows, boxes):
    f = tmp_path / f"{name}.csv"
    f.write_text("label,value\n" + "".join(f'{a},"{b}"\n' for a, b in rows), encoding="utf-8")
    assert run("import", f"book/p1/{name}", str(f), "--method", "typed by hand") == 0
    for (r, c), b in boxes.items():
        assert run("pin", f"book/p1/{name}/{r}/{c}", "--box", *map(str, b)) == 0


def _page(tmp_path):
    _store_words("book", 1, TOP + LOW)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _table(tmp_path, "t01", [("Rice", "730,000"), ("Total", "16,200,000")],
           {("r001", "label"): (98, 98, 152, 112), ("r001", "value"): (298, 98, 382, 112),
            ("r002", "label"): (98, 118, 152, 132), ("r002", "value"): (298, 118, 402, 132)})


def test_a_line_whose_words_are_printed_elsewhere_is_not_held_by_them(library, tmp_path):
    _page(tmp_path)
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [(u["y"], u["how"]) for u in lost] == [(505, "elsewhere"), (525, "elsewhere")]     # every word is held by t01, at the top
    assert all("t01" in u["by"] for u in lost) and "Rice 730,000" == lost[0]["text"]
    # the unruled table extracted: each line held where it is printed
    _table(tmp_path, "t10", [("Rice", "730,000"), ("Total", "16,200,000")],
           {("r001", "label"): (98, 498, 152, 512), ("r001", "value"): (298, 498, 382, 512),
            ("r002", "label"): (98, 518, 152, 532), ("r002", "value"): (298, 518, 402, 532)})
    r = coverage.page("book", 1)
    assert coverage.refused(r) == [] and r["held_words"] == r["words"] == 8
    held = {s["by"] for l in r["lines"] for s in l["held"]}
    assert any(b.startswith("book/p1/t10/") for b in held) and all(s["how"] == "place" for l in r["lines"] for s in l["held"])
    # retiring t10 again, asked first: what would be left unheld
    assert [u["y"] for u in coverage.refused(coverage.page("book", 1, ignore=("t10",)))] == [505, 525]


def test_the_command_and_the_gate_say_it(library, tmp_path, capsys):
    _page(tmp_path)
    capsys.readouterr()
    run("coverage", "book/p1")
    out = capsys.readouterr().out
    assert "not held (y≈505‰): Rice 730,000" in out and "held elsewhere on the page" in out
    unit = {"id": "u1", "pages": [1], "tables": False}
    h = {"done": {"no_open_issues_without_decision": False}}
    assert any("printed lines no part holds where they are printed" in p for p in harness.verify("book", unit, h))
    (lib.source_dir("book") / "method").mkdir(exist_ok=True)
    (lib.source_dir("book") / "method" / "left.toml").write_text('left_out = ["pdf 1: a made-up repeat of the table above"]\n', encoding="utf-8")
    assert not any("no part holds" in p for p in harness.verify("book", unit, h))      # a left_out entry naming the page waives it


def test_a_part_with_no_place_holds_by_its_text_only(library, tmp_path):
    _store_words("book", 1, LOW)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    f = tmp_path / "t10.csv"
    f.write_text('label,value\nRice,"730,000"\nTotal,"16,200,000"\n', encoding="utf-8")
    assert run("import", "book/p1/t10", str(f), "--method", "typed by hand") == 0      # no box, no reading box: place unknown
    r = coverage.page("book", 1)
    assert coverage.refused(r) == [] and [u["y"] for u in r["text_only"]] == [505, 525]
    assert all(s["how"] == "text" for l in r["lines"] for s in l["held"])


def test_a_unit_placed_on_the_twin_of_its_line_is_a_place_to_check(library, tmp_path):
    # 'as follows' printed twice; both rows that say it are placed on the first printing, the second has none
    _store_words("book", 1, [["shown", 100, 100, 160, 110, .99], ["as", 165, 100, 185, 110, .99], ["follows", 190, 100, 260, 110, .99],
                             ["as", 100, 300, 120, 310, .99], ["follows", 125, 300, 195, 310, .99]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _table(tmp_path, "t02", [("shown as follows", "x"), ("as follows", "y")],
           {("r001", "label"): (98, 98, 262, 112), ("r002", "label"): (163, 98, 262, 112)})
    r = coverage.page("book", 1)
    assert coverage.refused(r) == []
    assert [(u["y"], u["how"]) for u in r["unheld"]] == [(305, "misplaced")]


def test_what_the_ocr_doubts_or_reads_across_the_grain_says_nothing(library, tmp_path):
    _store_words("book", 1, [["ceeeer", 100, 200, 110, 260, .99], ["seeree", 120, 200, 130, 260, .99],     # a column head set upright
                             ["beenirei3cot", 100, 400, 600, 410, .95], ["xrturte", 610, 400, 900, 410, .95],    # small print summed up
                             ["Somewhere", 100, 600, 200, 610, .4], ["unsure", 210, 600, 300, 610, .4]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    r = coverage.page("book", 1)
    assert r["available"] and r["words"] == 0 and r["unheld"] == []
    _store_words("book", 1, [["Printed", 100, 600, 200, 610, .95], ["heading", 210, 600, 300, 610, .95]])
    assert [u["how"] for u in coverage.refused(coverage.page("book", 1))] == ["nothing"]


HARNESS = """
[book]
slug = "book"
[plan]
status = "ready"
[done]
no_open_issues_without_decision = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "u1"
title = "the page"
pages = [1]
tables = false
"""


def _harness():
    harness.path("book").write_text(HARNESS, encoding="utf-8")
    return harness.load("book")


def test_each_line_is_listed_and_answered_on_its_own(library, tmp_path, capsys):
    from diga import refresh
    _page(tmp_path)
    h = _harness()
    unit = next(u for u in h["unit"] if u["id"] == "u1")
    its = [i for i in refresh.held_items("book", [1]) if i["kind"] == "held"]
    assert len(its) == 1 and len(its[0]["keys"]) == 2 and "dig-a looked book/p1 --item KEY" in its[0]["fix"]
    first, second = sorted(its[0]["keys"], key=lambda k: its[0]["keys"][k])        # 'y≈505‰ …' before 'y≈525‰ …'
    assert any(i["kind"] == "held" for i in refresh.checklist("book", unit)["items"])
    # one line answered: the gate leaves it out and says so; the other line still stands
    assert run("looked", "book/p1", "--item", first, "--seen", "Rice 730,000 printed again under the table",
               "--because", "a made-up repeat for the test") == 1                    # no third way: say what holds it, or that it is no print
    assert run("looked", "book/p1", "--item", first, "--held-by", "t01/r001", "--seen", "Rice 730,000 printed again under the table",
               "--because", "a made-up repeat for the test") == 0
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert [u["y"] for u in stand] == [525] and [u["y"] for u, _ in done] == [505]
    capsys.readouterr()
    probs = [p for p in harness.verify("book", unit, h) if "no part holds" in p]
    assert len(probs) == 1 and "1 line answered by test" in probs[0] and "answered by test" in capsys.readouterr().out
    left = [i for i in refresh.held_items("book", [1]) if i["kind"] == "held"]
    assert list(left[0]["keys"]) == [second]
    assert run("looked", "book/p1", "--item", second, "--not-print", "a made-up line", "--seen", "Total 16,200,000", "--because", "the same") == 0
    assert not any("no part holds" in p for p in harness.verify("book", unit, h))
    assert refresh.held_items("book", [1]) == []


def test_hand_in_takes_a_line_an_agent_could_not_settle_and_says_it_is_left_for_a_person(library, tmp_path, capsys):
    _page(tmp_path)
    h = _harness()
    unit = next(u for u in h["unit"] if u["id"] == "u1")
    for u in coverage.refused(coverage.page("book", 1)):
        assert run("looked", "book/p1", "--item", u["key"], "--untold", "the crop shows the line; no part of the record has it",
                   "--seen", u["text"], "--because", "tried --held-by t01/r001: it is printed twice") == 0
    capsys.readouterr()
    assert not any("no part holds" in p for p in harness.verify("book", unit, h))
    assert capsys.readouterr().out.count("left for a person, says test") == 2


def test_a_line_keeps_its_key_when_its_box_moves(library, tmp_path):
    _page(tmp_path)
    before = {u["text"]: u["key"] for u in coverage.page("book", 1)["unheld"]}
    _store_words("book", 1, TOP + [[t, x0 + 1, y0 + 2, x1 + 1, y1 + 2, c] for t, x0, y0, x1, y1, c in LOW])     # OCR run again: 2‰ lower
    after = {u["text"]: u["key"] for u in coverage.page("book", 1)["unheld"]}
    assert before == after and len(set(after.values())) == 2
    assert coverage.line_key("book/p1", "Rice 730,000") != coverage.line_key("book/p2", "Rice 730,000")
    assert coverage.line_key("book/p1", "Rice 730,000") == coverage.line_key("book/p1", "RICE  730.000")      # case and punctuation fold


def test_misplaced_lines_are_an_item_and_not_refused(library, tmp_path):
    from diga import refresh
    _store_words("book", 1, [["shown", 100, 100, 160, 110, .99], ["as", 165, 100, 185, 110, .99], ["follows", 190, 100, 260, 110, .99],
                             ["as", 100, 300, 120, 310, .99], ["follows", 125, 300, 195, 310, .99]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _table(tmp_path, "t02", [("shown as follows", "x"), ("as follows", "y")],
           {("r001", "label"): (98, 98, 262, 112), ("r002", "label"): (163, 98, 262, 112)})
    its = refresh.held_items("book", [1])
    assert len(its) == 1 and "two parts claim one printing" in its[0]["what"] and "t02/r00" in its[0]["what"]
    assert all(k.startswith("twin-") for k in its[0]["keys"])


def test_a_ligature_is_its_letters():
    assert coverage.fold("34.—ŒUFS") == coverage.fold("34.—OEUFS") and coverage.fold("Cæsar") == coverage.fold("Caesar")


def test_a_ligature_printed_is_held_by_its_letters(library, tmp_path):
    _store_words("book", 1, [["34.—OEUFS", 100, 100, 220, 110, .99], ["frais", 230, 100, 290, 110, .99]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _table(tmp_path, "t03", [("34.—ŒUFS frais", "x")], {("r001", "label"): (98, 98, 292, 112)})
    r = coverage.page("book", 1)
    assert r["unheld"] == [] and r["held_words"] == r["words"] == 2


def test_a_page_the_ocr_is_unsure_of_is_not_checked(library, tmp_path, capsys):
    from diga import refresh
    _store_words("book", 1, [["Somewhere", 100, 600, 200, 610, .5], ["unsure", 210, 600, 300, 610, .5], ["words", 310, 600, 380, 610, .6]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    r = coverage.page("book", 1)
    assert r["unsure"] and r["set_aside"]["unsure"] == 3 and coverage.refused(r) == []
    capsys.readouterr()
    run("coverage", "book/p1")
    out = capsys.readouterr().out
    assert "NOT CHECKED" in out and "3 words set aside" in out and "no whole line" not in out
    its = refresh.held_items("book", [1])
    assert len(its) == 1 and its[0]["what"].startswith("not checked") and its[0]["key"].startswith("held-unsure-")


# Indisch 1940 pdf 280: footnote (1) recorded cut short ('… Zie ook tabellen 194A'); its second printed line held by nobody
NOTE = [["(1)", 100, 600, 120, 610, .99], ["Incl.", 125, 600, 160, 610, .99], ["gogorantja.", 165, 600, 250, 610, .99], ["Zie", 255, 600, 280, 610, .99],
        ["ook", 285, 600, 310, 610, .99], ["tabellen", 315, 600, 380, 610, .99], ["194A,", 385, 600, 430, 610, .99],
        ["194B", 100, 615, 140, 625, .99], ["en", 145, 615, 160, 625, .99], ["194C.", 165, 615, 210, 625, .99], ["See", 215, 615, 245, 625, .99],
        ["also", 250, 615, 285, 625, .99], ["Tables", 290, 615, 340, 625, .99]]


def test_an_answer_naming_a_unit_that_does_not_spell_the_line_is_refused(library, tmp_path, capsys):
    from diga import looked
    _store_words("book", 1, NOTE)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "fn.csv"
    f.write_text("key,text\n(1),Incl. gogorantja. Zie ook tabellen 194A\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--method", "typed by hand") == 0
    for c, b in (("key", (98, 598, 122, 612)), ("text", (123, 598, 432, 627))):     # the text's box covers both printed lines
        assert run("pin", f"book/p1/footnotes/r001/{c}", "--box", *map(str, b)) == 0
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["See also"]       # '194B', '194C.' near '194A', 'en', 'Tables' near 'tabellen': the matcher is tolerant
    key = lost[0]["key"]
    capsys.readouterr()
    # the answer the trial agent gave: 'footnote (1) holds this whole line' — checked, and it does not
    assert run("looked", "book/p1", "--item", key, "--held-by", "footnotes/r001", "--seen", "…en 194C. See also Tables…",
               "--because", "footnote (1) holds this whole line") == 1
    err = capsys.readouterr().err
    assert "do not spell the line" in err and "Incl. gogorantja. Zie ook tabellen 194A" in err and "See also" in err
    assert run("looked", "book/p1", "--item", key, "--held-by", "footnotes", "--seen", "…", "--because", "…") == 1     # a whole part is no answer
    # an answer recorded before answers had to say what holds the line is not honoured: asked again, and said so
    looked.add("book", "book/p1", key, "…en 194C. See also Tables…", "footnote (1) holds this whole line", "an earlier agent")
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert done == [] and "answered before without naming what holds it" in stand[0]["asked_again"]
    run("coverage", "book/p1")
    assert "asked again: answered before without naming what holds it" in capsys.readouterr().out
    # the footnote completed as printed: the line is simply held, at its place
    assert run("fix", "book/p1/footnotes/r001/text", "--to", "Incl. gogorantja. Zie ook tabellen 194A, 194B en 194C. See also Tables",
               "--seen", "Incl. gogorantja. Zie ook tabellen 194A, 194B en 194C. See also Tables", "--reason", "cut short") == 0
    assert coverage.refused(coverage.page("book", 1)) == []


def test_stacked_one_digit_cells_hold_the_line_the_ocr_reads_across_them(library, tmp_path):
    # IIA 1938-39 pdf 402: one digit per row and column; the OCR reads the three rows as one line '860 850 850'
    _store_words("book", 1, [["860", 100, 200, 130, 210, .99], ["850", 160, 200, 190, 210, .99], ["850", 220, 200, 250, 210, .99]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "st.csv"
    f.write_text("c01,c02,c03\n8,8,8\n6,5,5\n0,0,0\n", encoding="utf-8")
    assert run("import", "book/p1/st", str(f), "--method", "typed by hand") == 0
    for i, r in enumerate(("r001", "r002", "r003")):
        for j, c in enumerate(("c01", "c02", "c03")):
            assert run("pin", f"book/p1/st/{r}/{c}", "--box", str(100 + 60 * j), str(500 + 12 * i), str(110 + 60 * j), str(510 + 12 * i)) == 0
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    cells = [f"st/{r}/{c}" for r in ("r001", "r002", "r003") for c in ("c01", "c02", "c03")]       # named row by row: read down the columns
    assert coverage.spelled_by("book", 1, "860 850 850", cells)["ok"]
    assert not coverage.spelled_by("book", 1, "860 850 851", cells)["ok"]                       # a figure is only itself
    args = [x for c in cells for x in ("--held-by", c)]
    assert run("looked", "book/p1", "--item", key, *args, "--seen", "8/6/0, 8/5/0, 8/5/0 stacked", "--because", "one digit per cell") == 0
    assert coverage.answered("book", coverage.page("book", 1))[0] == []


def test_a_line_that_is_no_print_is_answered_as_such(library, tmp_path):
    from diga import looked
    _store_words("book", 1, [["Printed", 100, 600, 200, 610, .95], ["heading", 210, 600, 300, 610, .95]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    h = _harness()
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    assert run("looked", "book/p1", "--item", key, "--not-print", "show-through of the next leaf", "--held-by", "x/r001",
               "--seen", "…", "--because", "…") == 1                                               # one claim, not both
    assert run("looked", "book/p1", "--item", key, "--not-print", "show-through of the next leaf, mirrored",
               "--seen", "faint mirrored letters", "--because", "the next leaf's heading shows through") == 0
    assert looked.answers("book")[("book/p1", key)]["not_print"].startswith("show-through")
    unit = next(u for u in h["unit"] if u["id"] == "u1")
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert not any("no part holds" in p for p in harness.verify("book", unit, h))
    assert "not print, says test: y≈605‰ 'Printed heading' — show-through of the next leaf, mirrored" in buf.getvalue()   # shown, by its text
    from diga import refresh
    stays: list = []
    assert refresh.held_items("book", [1], stays=stays) == [] and "said not print" in stays[0]["what"] and "Printed heading" in stays[0]["what"]


def _ws(text):
    return [coverage.fold(x) for x in coverage.WORD_SPLIT.split(text) if coverage.fold(x)]


def test_the_any_order_claim_counts_each_word_and_keeps_them_close():
    # the judge's cases (run 20261116T211021-judge-43db): one printed copy does not hold a word the line prints twice
    assert not coverage._words_near(_ws("358 358"), _ws("358"))                                   # Indisch pdf 13
    assert not coverage._words_near(_ws("172 172"), _ws("5 172"))                                 # Indisch pdf 87
    assert not coverage._words_near(_ws("Aantal Aantal"), _ws("Aantal bevallingen Number of accouchements"))     # Indisch pdf 110
    assert not coverage._words_near(_ws("Tons Tons Tons"), _ws("TONS IN 1887"))                   # Mulhall 1899 pdf 40
    assert coverage._words_near(_ws("3330"), _ws("3 330")) and not coverage._words_near(_ws("3330 3330"), _ws("3 330"))   # Indisch pdf 234
    # an upright head the OCR read as one line, end before start: every word, each once, close together (Indisch pdf 257)
    head = "In 1939 ontvangen bijdragen van ondernemingen Contributions by estate companies received in 1939 (2) 1 000 gld"
    assert coverage._words_near(_ws("1939 panies"), _ws(head))
    # a short generic line is not held by a long note that says its words far apart, or inside other words (Indisch pdf 290)
    note = ("Voor verdere bijzonderheden zie Mededeeling C. K. S. No. 175 „De Landbouwexportgewassen in 1939”. For particulars see "
            "Bulletin No. 175 of the Central Bureau of Statistics „The Export crops in 1939”.")
    assert not coverage._words_near(_ws("and 1939."), _ws(note))
    assert not coverage._words_near(_ws("see 1939"), _ws("see " + " ".join(f"w{i}" for i in range(20)) + " 1939"))


def test_held_by_names_a_header_cell_whose_id_has_commas(library, tmp_path, monkeypatch):
    # Indisch pdf 264: t181/header/recognised_n,recognised_area was refused, the flag split on its commas
    _store_words("book", 1, [["Printed", 100, 600, 200, 610, .95], ["heading", 210, 600, 300, 610, .95]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    seen = []
    monkeypatch.setattr(coverage, "spelled_by", lambda slug, page, text, refs, units=None: seen.append(refs) or
                        {"ok": True, "why": "", "units": [], "line": "", "unknown": []})
    assert run("looked", "book/p1", "--item", key, "--held-by", "t181/header/recognised_n,recognised_area", "--held-by", "t181/r001",
               "--seen", "…", "--because", "…") == 0
    assert seen[0] == ["t181/header/recognised_n,recognised_area", "t181/r001"]


def _reis():
    """The made-up book prints réis as Mappas does: '334.370$893', the cifrão a part mark (numfmt)."""
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}
    lib.write_json(p, src)


def test_held_by_reads_a_figure_through_the_ocrs_known_misreadings(library, tmp_path, capsys):
    # Mappas pdf 2 and 209 (c059): lines of figures the OCR read with the cifrão as 8, a held '?' read as a digit, an O for a 0, stayed
    # refused. (A line with words in it is spelled loosely as before, its figures with it: these lines are figures only.)
    _reis()
    _store_words("book", 1, [["334.3708893", 300, 300, 380, 310, .9], ["66.8748178", 400, 300, 470, 310, .9]])
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "mp.csv"
    f.write_text('label,valor,importancia\nFeno,"334.370$893","66.874$178"\nMilho,"81.?2?$102","16.?4?$620"\n'
                 'Fructas,"?86.682$6?9","37.336$539"\nTrigo,"?.??1",\n', encoding="utf-8")
    assert run("import", "book/p1/mp", str(f), "--method", "typed by hand") == 0
    ok = lambda text, *refs: coverage.spelled_by("book", 1, text, list(refs))
    got = ok("334.3708893", "mp/r001/valor")                          # the cifrão read as 8
    assert got["ok"] and "'334.3708893' for 334.370$893" in got["why"]
    assert ok("334.370.893 66.874S178", "mp/r001")["ok"]              # a point for it, an S for it
    assert ok("334.37O8893", "mp/r001")["ok"] and ok("334.37O.893", "mp/r001")["ok"]           # an O for a 0
    assert not ok("334.3708803", "mp/r001")["ok"]                     # a digit off: the cell may be the misread
    assert not ok("6828600. 37.3868530", "mp/r003")["ok"]             # Fructas, pdf 2 y816: digits read otherwise
    assert ok("81.0208102 16.04S620", "mp/r002")["ok"]                # each '?' the one character the OCR read there
    assert not ok("81.0208103", "mp/r002")["ok"] and not ok("81.02208102", "mp/r002")["ok"]
    assert not ok("7.451", "mp/r004")["ok"]                           # a figure holding more than it states takes no word
    assert not ok("334.3708893 66.874S178", "mp/r002", "mp/r003")["ok"]       # a line no named unit spells
    # end to end: refused when the named row does not spell it; taken, and said to be read through a misreading, when it does
    for c, b in (("valor", (300, 500, 380, 510)), ("importancia", (400, 500, 470, 510))):      # boxed lower down: the line is held by none
        assert run("pin", f"book/p1/mp/r001/{c}", "--box", *map(str, b)) == 0
    key = coverage.refused(coverage.page("book", 1))[0]["key"]
    assert run("looked", "book/p1", "--item", key, "--held-by", "mp/r002", "--seen", "334.370$893 66.874$178", "--because", "Feno") == 1
    assert run("looked", "book/p1", "--item", key, "--held-by", "mp/r001", "--seen", "334.370$893 66.874$178", "--because", "Feno") == 0
    assert "'334.3708893' for 334.370$893; '66.8748178' for 66.874$178" in capsys.readouterr().out
    assert coverage.answered("book", coverage.page("book", 1))[0] == []


def test_reads_parts_keeps_held_digits_out_unless_asked():
    from diga import numfmt
    F = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    assert not numfmt.reads_parts("81.?2?$102", "81.0208102", F)                 # pin's matching: as before
    assert numfmt.reads_parts("81.?2?$102", "81.0208102", F, held=True)
    assert numfmt.reads_parts("1?3", "173", F, held=True) and not numfmt.reads_parts("123", "123", F, held=True)   # no mark, no '?': not this test's


# ---- a short word one character off the unit at its own place (tabgencom-fr-1928-p1 round 2) --------------------------------------

def _cells(tmp_path, rows):
    """t03: one row of two figures, each pinned at the top of the page."""
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    f = tmp_path / "t03.csv"
    f.write_text("label,a,b\n" + "".join(f"{x},{y},{z}\n" for x, y, z in rows), encoding="utf-8")
    assert run("import", "book/p1/t03", str(f), "--method", "typed by hand") == 0
    for c, b in (("label", (98, 98, 182, 112)), ("a", (298, 98, 342, 112)), ("b", (398, 98, 442, 112))):
        assert run("pin", f"book/p1/t03/r001/{c}", "--box", *map(str, b)) == 0


def _how(r, text):
    return [s["how"] for l in r["lines"] for s in l["held"] if text in s["text"]]


def test_a_figure_one_digit_off_its_cell_is_held_where_it_stands(library, tmp_path):
    # p81 y665 '431 431' is the row Voitures automobiles, Nombre, stored 434 | 434: the pin says the cells differ, coverage says nothing
    _store_words("book", 1, [["Voitures", 100, 100, 180, 110, .99], ["431", 300, 100, 340, 110, .99], ["431", 400, 100, 440, 110, .99]])
    _cells(tmp_path, [("Voitures", "434", "434")])
    r = coverage.page("book", 1)
    assert coverage.refused(r) == [] and r["unheld"] == [] and _how(r, "431") == ["place", "place"]
    assert [(o["text"], o["as"], o["by"]) for o in r["one_off"]] == [("431", "434", "book/p1/t03/r001/a"), ("431", "434", "book/p1/t03/r001/b")]
    assert r["one_off"][0]["box"] == [300.0, 100.0, 340.0, 110.0]


def test_two_characters_off_or_no_unit_at_its_place_stays_unheld(library, tmp_path):
    _store_words("book", 1, [["Voitures", 100, 100, 180, 110, .99], ["421", 300, 100, 340, 110, .99], ["421", 400, 100, 440, 110, .99],
                             ["431", 300, 500, 340, 510, .99], ["431", 400, 500, 440, 510, .99]])        # lower down: no unit stands there
    _cells(tmp_path, [("Voitures", "434", "434")])
    r = coverage.page("book", 1)
    assert [(u["y"], u["how"], u["text"]) for u in r["unheld"]] == [(105, "nothing", "421 421"), (505, "nothing", "431 431")]
    assert r["one_off"] == []


def _units(monkeypatch, units):
    monkeypatch.setattr(coverage, "holders", lambda slug, page, ignore=(): {
        "parts": ["book/p1/t04"], "not_counted": [], "pictures": [], "keys": [],
        "units": [{"ref": "book/p1/t04", "row": r, "col": c, "text": t, "f": coverage.fold(t), "boxes": bs, "bound": None,
                   "kind": "header" if r == "header" else "line" if c == "text" else "cell"} for r, c, t, bs in units]})


def test_a_head_one_letter_off_its_header_cell_is_held_where_it_stands(library, monkeypatch):
    # p216 y134 'au brat. au not.' is the head 'au brut. au net.' of p216/left, its cells boxed
    _store_words("book", 1, [["au", 300, 100, 320, 110, .99], ["brat.", 325, 100, 370, 110, .99],
                             ["au", 400, 100, 420, 110, .99], ["not.", 425, 100, 460, 110, .99]])
    _units(monkeypatch, [("header", "brut", "au brut.", [[298, 98, 372, 112]]), ("header", "net", "au net.", [[398, 98, 462, 112]])])
    r = coverage.page("book", 1)
    assert r["unheld"] == [] and set(_how(r, "au")) == {"place"}
    assert [(o["text"], o["as"]) for o in r["one_off"]] == [("brat.", "brut"), ("not.", "net")]


def test_a_short_word_one_letter_off_a_unit_placed_elsewhere_is_not_held_here(library, monkeypatch):
    # 'Rice paddy 731' printed low on the page; the row that says 'Rice paddy 730' stands at the top: the same words elsewhere
    _store_words("book", 1, [["Rice", 100, 100, 150, 110, .99], ["paddy", 155, 100, 210, 110, .99], ["730", 300, 100, 340, 110, .99],
                             ["Rice", 100, 500, 150, 510, .99], ["paddy", 155, 500, 210, 510, .99], ["731", 300, 500, 340, 510, .99]])
    _units(monkeypatch, [("r001", "label", "Rice paddy", [[98, 98, 212, 112]]), ("r001", "value", "730", [[298, 98, 342, 112]])])
    r = coverage.page("book", 1)
    assert [(u["y"], u["how"], u["text"]) for u in r["unheld"]] == [(505, "elsewhere", "Rice paddy 731")]
    assert _how(r, "731") == ["nothing"] and r["one_off"] == []        # no unit spells it: the run is the row's words, elsewhere


def test_a_text_row_does_not_hold_a_figure_one_digit_off_its_words(library, monkeypatch):
    # indisch-verslag-1940 p87: the head paragraph's block covered the table under it; its '1939' took the printed '1969' and more
    _store_words("book", 1, [["Census", 100, 100, 160, 110, .99], ["1969", 170, 100, 220, 110, .99], ["1214", 230, 100, 280, 110, .99]])
    _units(monkeypatch, [("r001", "text", "Census of 1939 and 1244", [[98, 98, 282, 112]])])
    r = coverage.page("book", 1)
    assert [u["text"] for u in r["unheld"]] == ["1969 1214"] and r["one_off"] == []
    _units(monkeypatch, [("r001", "note", "Census of 1939 and 1244, see the table below for the spread", [[98, 98, 282, 112]])])
    assert coverage.page("book", 1)["one_off"] == []                    # a cell of a long text: no place for one word either


def test_a_figure_another_unit_writes_as_printed_is_not_a_misreading_of_the_cell_it_lies_in(library, monkeypatch):
    # crockett-trig-1896 p200: '10.8' is r024's proportional part, printed under r025's box (its '14.8'); r024 is pinned elsewhere
    _store_words("book", 1, [["11.4", 300, 100, 340, 110, .99], ["10.8", 350, 100, 390, 110, .99]])
    _units(monkeypatch, [("r025", "p_p", "4 15.2 14.8 14.4", [[298, 98, 392, 112]]), ("r024", "p_p", "3 11.4 11.1 10.8", [[298, 498, 392, 512]])])
    r = coverage.page("book", 1)
    assert r["one_off"] == [] and _how(r, "10.8") == ["elsewhere"]


def test_one_off_is_one_character_of_the_same_kind():
    assert coverage.one_off("431", "434") == "434" and coverage.one_off("brat", "au brut.") == "brut"
    assert coverage.one_off("421", "434") is None and coverage.one_off("4310", "434") is None      # two off, another length
    assert coverage.one_off("43a", "434") is None                                                   # a figure: a digit for a digit
    assert coverage.one_off("434", "434") is None                                                   # itself: spells' job
    assert coverage.one_off("18", "19") is None and coverage.one_off("an", "au") is None           # under three characters: never
    assert coverage.one_off("400", "n00") is None and coverage.one_off("m0ten", "MOYEN") == "m0yen"  # a figure only for a figure


# tdc-fr-1867-1876-p1 c005: 'Autres pays' printed, the OCR read 'Astios poy...' (here 'Astios poyrales', words the OCR is sure of, as
# a page's are); the cells hold the line, the coverage cannot see it
GARBLE = [["Belgique", 100, 300, 180, 310, .99], ["1,204", 400, 300, 450, 310, .99],
          ["Astios", 100, 320, 160, 330, .99], ["poyrales", 165, 320, 220, 330, .99], ["2,118", 400, 323, 450, 333, .99]]


def test_c005_a_line_the_ocr_garbled_is_answered_as_such_checked_by_place(library, tmp_path, capsys):
    _store_words("book", 1, GARBLE)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "t.csv"
    f.write_text("pays,q\nBelgique,\"1,204\"\nAutres pays,\"2,118\"\n", encoding="utf-8")
    assert run("import", "book/p1/tp", str(f), "--method", "typed by hand") == 0
    for r, y in (("r001", 300), ("r002", 320)):
        assert run("pin", f"book/p1/tp/{r}/pays", "--box", "98", str(y - 2), "230", str(y + 12)) == 0
        assert run("pin", f"book/p1/tp/{r}/q", "--box", "398", str(y - 2), "452", str(y + 12)) == 0
    lost = coverage.refused(coverage.page("book", 1))
    assert [u["text"] for u in lost] == ["Astios poyrales"]          # the cells hold it; the coverage cannot see it in the garble
    key = lost[0]["key"]
    assert run("looked", "book/p1", "--item", key, "--held-by", "tp/r002", "--seen", "Autres pays", "--because", "x") == 1   # it does not spell it
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/r001", "--seen", "Autres pays", "--because", "x") == 1  # not on that line
    capsys.readouterr()
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/r002", "--seen", "Autres pays",
               "--because", "the OCR's reading of the place name the line holds") == 0
    assert "stands on the line of tp/r002" in capsys.readouterr().out
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert not stand and done[0][1]["garbled_of"] == ["tp/r002"]


def _garbled_page(tmp_path):
    _store_words("book", 1, GARBLE)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "t.csv"
    f.write_text("pays,q\nBelgique,\"1,204\"\nAutres pays,\"2,118\"\n", encoding="utf-8")
    assert run("import", "book/p1/tp", str(f), "--method", "typed by hand") == 0
    for r, y in (("r001", 300), ("r002", 320)):
        assert run("pin", f"book/p1/tp/{r}/pays", "--box", "98", str(y - 2), "230", str(y + 12)) == 0
        assert run("pin", f"book/p1/tp/{r}/q", "--box", "398", str(y - 2), "452", str(y + 12)) == 0
    return coverage.refused(coverage.page("book", 1))[0]["key"]


def _done_units(monkeypatch):
    st = {"u1": {"state": "done", "unit": {"id": "u1", "pages": [1]}}}
    monkeypatch.setattr(harness, "state", lambda slug: ({}, st, None))
    monkeypatch.setattr(harness, "complaints", lambda slug: {})
    monkeypatch.setattr(harness, "unfiled", lambda slug: [])


def test_a_line_no_agent_has_answered_waits_on_an_agent_not_a_person(library, tmp_path, monkeypatch):
    # fao-crops-1955 pdf 20 and 46: lines no agent was asked about were on the people's "To check" list
    from diga import refresh, settling, viewer
    key = _garbled_page(tmp_path)
    _done_units(monkeypatch)
    a = viewer.attention("book", 1)
    assert [(e.get("item"), e["waits_on"]) for e in a["entries"] if e["kind"] == "line"] == [(key, "agent")]
    assert not [e for e in a["for_information"] if e["kind"] == "line"] and viewer._tocheck_count(a) == 0
    assert settling.leftovers("book")["classes"]["line"]["n"] == 1
    assert [len(i["keys"]) for i in refresh.held_items("book", [1]) if i["kind"] == "held"] == [1]
    assert run("looked", "book/p1", "--item", "held-00000000", "--garbled-of", "tp/r002", "--seen", "x", "--because", "x") == 1   # no such item


def test_a_line_an_agent_could_not_settle_reaches_a_person_with_its_finding_on_every_list(library, tmp_path, monkeypatch, capsys):
    from diga import refresh, viewer
    key = _garbled_page(tmp_path)
    _done_units(monkeypatch)
    review = lambda: [(it["id"], it["waits_on"], it.get("untold")) for it in viewer._line_items("book", {})]
    assert review() == [(key, "agent", None)]
    assert run("looked", "book/p1", "--item", key, "--untold", "x", "--held-by", "tp/r002", "--seen", "x", "--because", "x") == 1   # one claim
    found = "the scan is torn across the line; the readers on a close crop read 'Astios' too"
    assert run("looked", "book/p1", "--item", key, "--untold", found, "--seen", "Astios poyrales", "--because", "cannot tell") == 0
    assert review() == [(key, "person", found)]
    a = viewer.attention("book", 1)
    line = next(e for e in a["entries"] if e["kind"] == "line")
    assert line["waits_on"] == "person" and found in line["waits_why"] and viewer._tocheck_count(a) == 1
    assert [u["key"] for u in viewer.coverage("book", 1)["unheld"]] == [key]
    assert not [i for i in refresh.held_items("book", [1]) if i["kind"] == "held"]          # answered for the gate: nothing refused
    stays = []
    refresh.held_items("book", [1], stays=stays)
    assert [x["key"] for x in stays] == [key] and found in stays[0]["what"]


def test_a_line_on_a_left_out_page_is_for_information_and_still_answerable(library, tmp_path, monkeypatch, capsys):
    # tabgencom-fr-1928-p1: 34 lines on pages the method leaves out ('the old OCR's garbles') counted as waiting, asked by no list,
    # and `looked` refused their keys
    from diga import looked, refresh, settling, viewer
    key = _garbled_page(tmp_path)
    _done_units(monkeypatch)
    why = "pdf 1: the old OCR's garbles of the names; agents still hold any whole unheld line"
    (lib.source_dir("book") / "method").mkdir(exist_ok=True)
    (lib.source_dir("book") / "method" / "left.toml").write_text(f'left_out = ["{why}"]\n', encoding="utf-8")
    a = viewer.attention("book", 1)
    assert not [e for e in a["entries"] if e["kind"] == "line"] and a["counts"]["line"] == 0
    info = [e for e in a["for_information"] if e["kind"] == "line"]
    assert [e["item"] for e in info] == [key] and info[0]["left_out"] == [why] and why in info[0]["what"] and not info[0].get("for_agent")
    assert viewer._tocheck_count(a) == 0 and "line" not in settling.leftovers("book")["classes"]
    assert not [i for i in refresh.held_items("book", [1]) if i["kind"] == "held"]          # the list asks nothing there, as before
    # answered all the same, checked as a listed line is
    assert run("looked", "book/p1", "--item", key, "--seen", "Autres pays", "--because", "x") == 1                     # say what it is
    assert run("looked", "book/p1", "--item", key, "--held-by", "tp/r002", "--seen", "Autres pays", "--because", "x") == 1   # does not spell it
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/r001", "--seen", "Autres pays", "--because", "x") == 1  # not on that line
    assert run("looked", "book/p1", "--item", "held-00000000", "--not-print", "a stain", "--seen", "x", "--because", "x") == 1  # no such line
    capsys.readouterr()
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/r002", "--seen", "Autres pays",
               "--because", "the OCR's reading of the place name the line holds") == 0
    assert "stands on the line of tp/r002" in capsys.readouterr().out
    assert looked.answers("book")[("book/p1", key)]["garbled_of"] == ["tp/r002"]
    assert not [e for e in viewer.attention("book", 1)["for_information"] if e["kind"] == "line"]      # answered: off the page's list


# fao-crops-1955 (c10 pdf 28, c12-13 pdf 34, v61 pdf 128): a column head the OCR garbles ('Yiald- Randamant' for 'Yield — Rendement')
# was asked of every unit, and the answer could not name a head cell: agents tried crops/h1, crops/head, crops/r000 and were refused,
# or wrote the printed head as "not print"; a head with no box was refused as "no place on the page", saying nothing of how to place it
HEAD = [["Yiald-", 300, 170, 340, 178, .99], ["Randamant", 345, 170, 420, 178, .99],
        ["Belgique", 100, 200, 180, 210, .99], ["1,204", 400, 200, 450, 210, .99],
        ["Autres", 100, 220, 160, 230, .99], ["pays", 165, 220, 200, 230, .99], ["2,118", 400, 220, 450, 230, .99]]


def _head_table(tmp_path, toks, head="^1 Yield — Rendement = q"):
    _store_words("book", 1, toks)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "t.csv"
    f.write_text("pays,q\nBelgique,\"1,204\"\nAutres pays,\"2,118\"\n", encoding="utf-8")
    assert run("import", "book/p1/tp", str(f), "--method", "typed by hand") == 0
    assert run("header", "book/p1/tp", "--set", head) == 0
    for r, y in (("r001", 200), ("r002", 220)):
        assert run("pin", f"book/p1/tp/{r}/pays", "--box", "98", str(y - 2), "230", str(y + 12)) == 0
        assert run("pin", f"book/p1/tp/{r}/q", "--box", "398", str(y - 2), "452", str(y + 12)) == 0


def test_a_garbled_head_line_names_its_head_cell_once_the_cell_is_boxed_where_printed(library, tmp_path, capsys):
    _head_table(tmp_path, HEAD)
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["Yiald- Randamant"]
    assert coverage.on_the_line("book", r, lost[0]) == [] and coverage.standing_hint("book", r, lost[0]) == ""     # no box: nothing stands there
    unit = {"id": "u1", "pages": [1], "tables": False}
    got = [p for p in harness.verify("book", unit, {"done": {"no_open_issues_without_decision": False}}) if "no part holds" in p]
    assert got and "--garbled-of" in got[0] and "PART/header/COLS" in got[0] and "pin TABLE/header/COLS --box" in got[0]
    key = lost[0]["key"]
    capsys.readouterr()
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/h1", "--seen", "Yield — Rendement", "--because", "x") == 1
    assert "a head cell as part/header/COLS" in capsys.readouterr().err           # a guessed address is told the form
    assert run("looked", "book/p1", "--item", key, "--garbled-of", "tp/header/q", "--seen", "Yield — Rendement", "--because", "x") == 1
    err = " ".join(capsys.readouterr().err.split())
    assert "has no place on the page" in err and "dig-a pin book/p1/tp/header/q --box" in err and "never answered" in err
    assert run("pin", "book/p1/tp") == 0 and run("pin", "book/p1/tp/header/q", "--box", "298", "168", "422", "180") == 0
    assert coverage.refused(coverage.page("book", 1)) == []          # boxed where printed, its words near enough: held, nothing to answer


def test_a_line_the_ocr_garbled_past_spelling_is_answered_by_the_head_cell_boxed_on_it(library, tmp_path, capsys):
    toks = [["Rqxdzmznt", 300, 170, 360, 178, .99], ["Pxvdkcc", 365, 170, 420, 178, .99]] + HEAD[2:]
    _head_table(tmp_path, toks)
    assert run("pin", "book/p1/tp") == 0 and run("pin", "book/p1/tp/header/q", "--box", "298", "168", "422", "180") == 0
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["Rqxdzmznt Pxvdkcc"]
    assert [x["ref"] for x in coverage.on_the_line("book", r, lost[0])] == ["book/p1/tp/header/q"]
    assert "--garbled-of tp/header/q" in coverage.standing_hint("book", r, lost[0])
    capsys.readouterr()
    assert run("looked", "book/p1", "--item", lost[0]["key"], "--garbled-of", "tp/header/q", "--seen", "Yield — Rendement",
               "--because", "the OCR's reading of the column head") == 0
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert not stand and done[0][1]["garbled_of"] == ["tp/header/q"]


def test_a_head_cell_with_no_box_stands_on_no_line_of_its_table(library, tmp_path):
    # judge 4b4a: anuario-es-1943 pdf 100, an unboxed 'Número de orden' passed for the units line 'Qm. Ptas…' over other columns
    toks = HEAD + [["Qm.", 100, 185, 130, 193, .99], ["Ptas.", 135, 185, 170, 193, .99],
                   ["Yiald-", 300, 300, 340, 308, .99], ["Randamant", 345, 300, 420, 308, .99]]
    _head_table(tmp_path, toks)
    r = coverage.page("book", 1)
    for u in coverage.refused(r):
        assert coverage.on_the_line("book", r, u) == []
        assert not coverage.garbled("book", 1, u, ["tp/header/q"])["ok"]


def test_the_units_said_to_stand_on_a_line_are_the_ones_garbled_of_takes(library, tmp_path):
    # anuario-es-1943: 29 of 72 lines were offered a --garbled-of of a unit boxed on the line above, which the check then refused
    toks = [["Rqxdzmznt", 300, 170, 360, 178, .99], ["Pxvdkcc", 365, 170, 420, 178, .99]] + HEAD[2:]
    _head_table(tmp_path, toks)
    assert run("pin", "book/p1/tp") == 0 and run("pin", "book/p1/tp/header/q", "--box", "298", "150", "422", "165") == 0
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["Rqxdzmznt Pxvdkcc"]
    assert coverage.on_the_line("book", r, lost[0]) == [] and not coverage.garbled("book", 1, lost[0], ["tp/header/q"])["ok"]
    assert run("pin", "book/p1/tp/header/q", "--box", "298", "158", "422", "168") == 0       # within the check's reach of the line
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    on = coverage.on_the_line("book", r, lost[0])
    assert [x["ref"] for x in on] == ["book/p1/tp/header/q"] and coverage.garbled("book", 1, lost[0], [x["ref"] for x in on])["ok"]


# fao-crops-1955 v58b-v65a (pdf 116-139): 'Thousands — Milliers' is printed as the head of one column and again as a units line across
# the Oct.-Sept. columns; the record holds the first, and nine answers said the second was "held by" the first (place not checked)
TWICE = [["Thousands", 300, 100, 360, 108, .99], ["Milliors", 300, 112, 360, 120, .99],
         ["Belgique", 100, 200, 180, 210, .99], ["1,204", 300, 200, 350, 210, .99], ["2,118", 400, 200, 450, 210, .99],
         ["Thousands-", 380, 160, 440, 168, .99], ["Milliers.", 445, 160, 500, 168, .99]]


def test_a_line_printed_twice_is_not_held_by_the_cell_that_holds_its_first_printing(library, tmp_path, capsys):
    from diga import looked
    _store_words("book", 1, TWICE)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "t.csv"
    f.write_text("pays,q,n\nBelgique,\"1,204\",\"2,118\"\n", encoding="utf-8")
    assert run("import", "book/p1/tp", str(f), "--method", "typed by hand") == 0
    assert run("header", "book/p1/tp", "--set", "^1 Thousands — Milliers = q") == 0
    assert run("pin", "book/p1/tp") == 0
    assert run("pin", "book/p1/tp/header/q", "--box", "298", "98", "362", "122") == 0
    for c, x in (("pays", 98), ("q", 298), ("n", 398)):
        assert run("pin", f"book/p1/tp/r001/{c}", "--box", str(x), "198", str(x + 54), "212") == 0
    r = coverage.page("book", 1)
    assert "book/p1/tp/header/q" in r["whole"]          # both its words read where it is boxed (one of them a letter off)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["Thousands- Milliers."]
    key = lost[0]["key"]
    assert coverage.spelled_by("book", 1, lost[0]["text"], ["tp/header/q"])["ok"]       # the words alone would pass
    capsys.readouterr()
    assert run("looked", "book/p1", "--item", key, "--held-by", "tp/header/q", "--seen", "units line", "--because", "x") == 1
    assert "another printing" in capsys.readouterr().err
    # an answer recorded before the check lapses: the line is asked again, saying why
    looked.add("book", "book/p1", key, "units line", "held by the head", "someone", held_by=["tp/header/q"])
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert not done and "another printing" in stand[0]["asked_again"]
    unit = {"id": "u1", "pages": [1], "tables": False}
    got = [p for p in harness.verify("book", unit, {"done": {"no_open_issues_without_decision": False}}) if "no part holds" in p]
    assert got and "asked again" in got[0] and "another printing" in got[0]
    # recorded where it is printed, the line is held at its place
    assert run("header", "book/p1/tp", "--set", "^2 Thousands — Milliers = n") == 0
    assert run("pin", "book/p1/tp/header/n", "--box", "378", "158", "502", "170") == 0
    assert coverage.refused(coverage.page("book", 1)) == []


def _two_level(tmp_path, toks, heads, boxes):
    _store_words("book", 1, toks)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    _harness()
    f = tmp_path / "t.csv"
    f.write_text("pays,q,n\nBelgique,\"1,204\",\"2,118\"\n", encoding="utf-8")
    assert run("import", "book/p1/tp", str(f), "--method", "typed by hand") == 0
    for h in heads:
        assert run("header", "book/p1/tp", "--set", h) == 0
    assert run("pin", "book/p1/tp") == 0
    for c, b in boxes.items():
        assert run("pin", f"book/p1/tp/header/{c}", "--box", *map(str, b)) == 0
    for c, x in (("pays", 98), ("q", 298), ("n", 398)):
        assert run("pin", f"book/p1/tp/r001/{c}", "--box", str(x), "198", str(x + 54), "212") == 0
    r = coverage.page("book", 1)
    return r, coverage.refused(r)


def test_a_head_cell_boxed_on_its_units_line_is_boxed_again_over_both_lines_for_its_garbled_head_line(library, tmp_path):
    # fao-crops-1955 pdf 38: 'Area — Superficie (1 000 hectares)' boxed on the units line '1 000 hectares' printed under the years;
    # its head line, read 'Aroa- Suporficio' there ('Aron- Soporficia' on pdf 78), stands over the same columns higher up
    toks = [["Cuadro", 100, 40, 160, 48, .99], ["núm.", 165, 40, 200, 48, .99], ["127.", 205, 40, 240, 48, .99],
            ["Pays", 100, 100, 140, 108, .99], ["Aron-", 300, 100, 340, 108, .99], ["Soporficia", 345, 100, 440, 108, .99],
            ["1", 320, 160, 330, 168, .99], ["000", 335, 160, 360, 168, .99], ["hectares", 365, 160, 430, 168, .99],
            ["Belgique", 100, 200, 180, 210, .99], ["1,204", 300, 200, 350, 210, .99], ["2,118", 400, 200, 450, 210, .99]]
    r, lost = _two_level(tmp_path, toks, ["^1 Pays = pays", "^1 Area — Superficie (1 000 hectares) = q..n"],
                         {"pays": (98, 98, 142, 110), "q,n": (298, 158, 452, 170)})
    assert [u["text"] for u in lost] == ["Cuadro núm. 127.", "Aron- Soporficia"]
    assert coverage.on_the_line("book", r, lost[1]) == []
    got = coverage.garbled("book", 1, lost[1], ["tp/header/q,n"])
    assert not got["ok"] and "box it where it is printed" in got["why"] and "over every line it is printed on" in got["why"]
    assert run("pin", "book/p1/tp/header/q,n", "--box", "298", "98", "452", "170") == 0        # the cell as printed: both its lines
    r = coverage.page("book", 1)
    lost = coverage.refused(r)
    assert [u["text"] for u in lost] == ["Cuadro núm. 127.", "Aron- Soporficia"]
    assert coverage.garbled("book", 1, lost[1], ["tp/header/q,n"])["ok"]
    # anuario-es-1943 pdf 202: a title no part holds, above the head, is no head cell's line
    assert coverage.on_the_line("book", r, lost[0]) == [] and not coverage.garbled("book", 1, lost[0], ["tp/header/q,n"])["ok"]


def test_a_boxed_head_cell_is_no_place_for_a_units_line_under_it_over_its_columns(library, tmp_path):
    # judge 4b4a, fao-crops-1955 pdf 116, 130: 'Oct.-Sept.' is read where it is boxed; the units line under it, 'Thousands — Milliers',
    # is not its garble (nor 'Quintal métrique' under 'au net.' on tabgencom-fr-1928-p1 pdf 148)
    toks = [["Oct.-Sept.", 400, 100, 450, 108, .99], ["Thousands-", 380, 160, 440, 168, .99], ["Milliers.", 445, 160, 500, 168, .99],
            ["Belgique", 100, 200, 180, 210, .99], ["1,204", 300, 200, 350, 210, .99], ["2,118", 400, 200, 450, 210, .99]]
    r, lost = _two_level(tmp_path, toks, ["^1 Oct.-Sept. = n"], {"n": (398, 98, 452, 110)})
    assert [u["text"] for u in lost] == ["Thousands- Milliers."]
    assert coverage.on_the_line("book", r, lost[0]) == []
    assert not coverage.garbled("book", 1, lost[0], ["tp/header/n"])["ok"]


def test_looked_help_names_a_head_cell(capsys):
    # fao-crops-1955 c010: the agent read `looked --help` and found no way to name a head cell
    import pytest
    from diga import cli
    with pytest.raises(SystemExit):
        cli.main(["looked", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("PART/header/COLS") == 3 and "dig-a pin PART/header/COLS --box where it is printed" in out


def test_accepted_units_are_checked_again_for_held_lines():
    from diga import refresh
    assert refresh.ITEM_SINCE["held"] == 38 <= refresh.CHECKLIST
