"""Coverage by place (coverage.py): a printed line is held by the part that stands where it is printed, not by the same words printed
elsewhere on the page. Regression: Mulhall 1899 pdf 665 and 658, an unruled table whose rows ('Rice 730,000', 'Total 16,200,000')
repeat words another table of the page holds lost its part when an old column text was retired, and the bag-of-words check said
nothing."""
from diga import coverage, harness, lib, words
from diga.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture)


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
    f.write_text("label,value\n" + "".join(f'{a},"{b}"\n' for a, b in rows))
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
    (lib.source_dir("book") / "method" / "left.toml").write_text('left_out = ["pdf 1: a made-up repeat of the table above"]\n')
    assert not any("no part holds" in p for p in harness.verify("book", unit, h))      # a left_out entry naming the page waives it


def test_a_part_with_no_place_holds_by_its_text_only(library, tmp_path):
    _store_words("book", 1, LOW)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    f = tmp_path / "t10.csv"
    f.write_text('label,value\nRice,"730,000"\nTotal,"16,200,000"\n')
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
    harness.path("book").write_text(HARNESS)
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
               "--because", "a made-up repeat for the test") == 0
    stand, done = coverage.answered("book", coverage.page("book", 1))
    assert [u["y"] for u in stand] == [525] and [u["y"] for u, _ in done] == [505]
    capsys.readouterr()
    probs = [p for p in harness.verify("book", unit, h) if "no part holds" in p]
    assert len(probs) == 1 and "1 line answered by test" in probs[0] and "answered by test" in capsys.readouterr().out
    left = [i for i in refresh.held_items("book", [1]) if i["kind"] == "held"]
    assert list(left[0]["keys"]) == [second]
    assert run("looked", "book/p1", "--item", second, "--seen", "Total 16,200,000", "--because", "the same") == 0
    assert not any("no part holds" in p for p in harness.verify("book", unit, h))
    assert refresh.held_items("book", [1]) == []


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
