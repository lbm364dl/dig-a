"""The box rules, each on the real page where it was measured, and hand-in with the box-rules switch on and off.

Each case in tests/data/boxrules is one element as it stood on an accepted page of the library (its rows, every cell's box, the
page's words near the cell) and the scan around the cell at 300 dpi; the scan is pasted back at its place on a blank page."""
import json
import pathlib

import numpy as np
import pytest

from diga import boxrules as B, cli, harness as H, lib, pin, runner
from diga.element import Element
from diga.lib import Ref
from tests.test_placement import PLACED
from tests.test_runner import book  # noqa: F401  (the fixture)

DATA = pathlib.Path(__file__).parent / "data" / "boxrules"


def case(name):
    rec = json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
    from PIL import Image
    crop = np.array(Image.open(DATA / f"{name}.png"))
    page = np.full(rec["page"], rec["ground"], np.uint8)
    x, y = rec["at"]
    page[y:y + crop.shape[0], x:x + crop.shape[1]] = crop
    ref = Ref.parse(rec["ref"])
    return B.Cells.of(rec, page), ref.row, ref.col


def said(name):
    cx, r, k = case(name)
    clean = cx.clean(r, k)
    return {n for n, fn in B.RULES.items() if not (clean and n not in B.CLEAN_TOO) and fn(cx, r, k)}


def test_the_sweden_date_estimated_over_three_lines_is_flagged_estimated_and_taller_than_its_line():
    # fao-crops-1953 pdf 123, Sweden's date 'IV': the grid's estimate, 1.95 lines high over three countries' lines
    assert {"estimated", "taller_than_line"} <= said("fao123_sweden_date")


def test_a_figure_boxed_by_a_clean_ocr_word_is_not_flagged():
    cx, r, k = case("fao123_sweden_1949")
    assert cx.clean(r, k) and not said("fao123_sweden_1949")


def test_a_box_over_several_figures_covers_its_neighbours_and_the_neighbour_inside_it_is_not_flagged():
    assert "overlap" in said("tdc46_wide_token")
    assert "overlap" not in said("tdc41_inside_a_wide_box")
    # indisch-verslag-1940 pdf 27, contents: the table's number read into two cells, both boxed on the one print
    cx, r, k = case("indisch27_number_read_twice")
    assert any(kk != k and cx.parts(r, kk) == cx.parts(r, k) for (rr, kk) in cx.cells if rr == r)
    assert "overlap" not in said("indisch27_number_read_twice")


def test_a_box_on_blank_paper_is_empty_and_a_figure_the_scan_lost_is_not():
    assert "empty" in said("tdc46_idem_on_blank")
    assert "empty" not in said("tdc76_lost_at_the_edge")


def test_a_box_that_leaves_out_the_figures_first_digits_is_cut_and_ink_right_of_a_whole_figure_is_not():
    assert "cut" in said("tdc28_first_digits_out")
    assert "cut" not in said("tdc23_whole_figure")


def test_a_note_box_over_another_notes_words_is_flagged_and_an_ocr_word_run_into_its_own_is_not():
    assert "note_takes_other" in said("fao_note_over_others")
    assert "note_takes_other" not in said("fao_note_glued_word")


def test_a_page_of_figures_read_as_lines_is_measured_by_its_own_line_spacing_and_is_not_a_note():
    # tabgencom-fr-1928-p1 pdf 75, the page's text: its pin's pitch (5.2) is under its printed line spacing, so every figure line
    # boxed one line high read 1.7 'lines' tall; its lines of words are not notes
    cx, r, k = case("tg75_figure_line")
    assert cx.pitch < 0.7 * (cx.cells[(r, k)]["box"][3] - cx.cells[(r, k)]["box"][1])
    assert "taller_than_line" not in said("tg75_figure_line")
    assert "note_takes_other" not in said("tg75_idem_line")


def test_a_figure_off_its_rows_line_is_flagged_and_one_set_against_a_brace_is_not():
    assert "off_line" in said("fao_date_other_line")
    assert "off_line" not in said("tdc26_against_a_brace")


def test_a_date_boxed_on_the_same_word_printed_for_the_next_country_is_flagged_though_its_ocr_word_is_clean():
    # fao-crops-1953 pdf 123, Austria's 'XII 1939' boxed on Belgium's 'XII 1939', one line down
    cx, r, k = case("fao123_austria_date")
    assert cx.clean(r, k) and said("fao123_austria_date") == {"same_word_elsewhere"}


# ---- hand-in ---------------------------------------------------------------------------------------------------------------------

def run(*args):
    return cli.main([*args, "--as-maintainer", "test of the box rules"])


@pytest.fixture
def placed(book, tmp_path, monkeypatch):  # noqa: F811
    """Table 7 of the test book with its four cells boxed by hand: the two labels on ink, the two figures on blank paper."""
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    page = np.full((2000, 1500), 240, np.uint8)
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page)
    H.path("book").write_text(PLACED, encoding="utf-8")
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    boxes = {}
    for i, (r, c) in enumerate(cells):
        b = [100 + 60 * i, 200, 150 + 60 * i, 212]
        boxes[(r, c)] = b
        if not pin.isfig(el.state()["rows"][r][c]):
            page[int(b[1] * 2) + 4:int(b[3] * 2) - 4, int(b[0] * 1.5) + 4:int(b[2] * 1.5) - 4] = 20
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps([{"row": r, "col": c, "box": b} for (r, c), b in boxes.items()]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    blank = [(r, c) for r, c in cells if pin.isfig(el.state()["rows"][r][c])]
    report = tmp_path / "report.md"
    report.write_text("did it\nharness: nothing", encoding="utf-8")
    return el, blank, report


def test_with_the_switch_on_a_flagged_box_is_fixed_or_confirmed_from_a_crop_and_the_table_picture_is_not_asked(placed, capsys, monkeypatch):
    el, blank, report = placed
    assert len(blank) == 2
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    err = capsys.readouterr().err
    assert "dig-a pin book/p1/t7 --sheet" in err and all(f"{r}/{c}" in err for r, c in blank)
    assert "nobody looked at its boxes" not in err

    (r0, c0), (r1, c1) = blank
    assert run("pin", f"book/p1/t7/{r0}/{c0}", "--right", "blank paper, the figure is printed lower") == 1     # no crop yet
    assert "--sheet" in capsys.readouterr().err
    assert run("pin", "book/p1/t7", "--sheet") == 0
    out = capsys.readouterr().out
    sheet = next(w for w in out.split() if w.endswith(".png"))
    assert pathlib.Path(sheet).is_file()
    for r, c in blank:
        assert run("pin", f"book/p1/t7/{r}/{c}", "--right", "the crop shows the figure's ink inside the box") == 0
    ev = [e for e in el.events() if e["event"] == "box_confirmed"]
    assert [(e["row"], e["col"]) for e in ev] == blank and all(e["sheet"] == sheet and e["seen"] and e["by"] for e in ev)
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0


def test_a_box_changed_after_it_was_confirmed_is_asked_again_for_that_cell_only(placed, capsys, monkeypatch):
    el, blank, report = placed
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    assert run("pin", "book/p1/t7", "--sheet") == 0
    for r, c in blank:
        assert run("pin", f"book/p1/t7/{r}/{c}", "--right", "seen on the crop") == 0
    assert not B.asked(el)["flagged"]
    (r0, c0), (r1, c1) = blank
    assert run("pin", f"book/p1/t7/{r0}/{c0}", "--box", "400", "300", "450", "312") == 0
    assert set(B.asked(el)["flagged"]) == {(r0, c0)}
    capsys.readouterr()
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    err = capsys.readouterr().err
    assert f"{r0}/{c0}" in err and f"{r1}/{c1}" not in err


def test_an_estimated_box_is_not_a_box_and_cannot_be_confirmed(book):  # noqa: F811
    rec = {"ref": "book/p1/t7/r001/maize", "rows": {"r001": {"maize": "120"}}, "kind": "table", "pitch": 10,
           "cells": {"r001/maize": {"box": [100, 100, 150, 112], "how": "grid", "status": "text"}}}
    cx = B.Cells.of(rec)
    assert B.estimated(cx, "r001", "maize")
    rec["why_not"] = {"r001/maize": "the figure is under a stain"}
    assert not B.estimated(B.Cells.of(rec), "r001", "maize")


def test_with_the_switch_off_hand_in_asks_what_it_asked_before(placed, capsys, monkeypatch):
    el, blank, report = placed
    monkeypatch.delenv("DIGA_BOX_RULES", raising=False)
    before = H.placement_problems(el)
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    err = capsys.readouterr().err
    assert "nobody looked at its boxes" in err and "--sheet" not in err and "box rules" not in err
    monkeypatch.setenv("DIGA_BOX_RULES", "off")
    assert H.placement_problems(el) == before
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    assert capsys.readouterr().err == err


def test_the_switch_is_recorded_in_the_run_and_half_splits_a_wave_by_unit(book, monkeypatch):  # noqa: F811
    monkeypatch.delenv("DIGA_BOX_RULES", raising=False)
    assert runner.new_run("unit", "book", "t7")["box_rules"] is False
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    assert runner.new_run("unit", "book", "t7")["box_rules"] is True
    monkeypatch.setenv("DIGA_BOX_RULES", "half")
    arms = {u: runner.new_run("unit", "book", u)["box_rules"] for u in (f"t{i}" for i in range(40))}
    assert 10 < sum(arms.values()) < 30
    assert arms == {u: runner.new_run("unit", "book", u)["box_rules"] for u in arms}
    monkeypatch.setenv("DIGA_BOX_RULES", "sometimes")
    with pytest.raises(lib.DigaError):
        runner.new_run("unit", "book", "t7")
    monkeypatch.delenv("DIGA_BOX_RULES")
    cfg = runner.config()
    cfg["boxes"] = {"rules": True}
    assert runner.new_run("unit", "book", "t7", cfg=cfg)["box_rules"] is True
    assert "box_rules" not in runner.new_run("plan", "book", None)


def test_a_unit_accepted_under_the_rules_keeps_its_arm_in_later_refreshes_and_comment_runs(placed, capsys, monkeypatch):
    from diga import refresh
    el, blank, report = placed
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    assert run("pin", "book/p1/t7", "--sheet") == 0
    for r, c in blank:
        assert run("pin", f"book/p1/t7/{r}/{c}", "--right", "seen on the crop") == 0
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    assert [e for e in H.events("book") if e["event"] == "done"][-1]["box_rules"] is True
    monkeypatch.setenv("DIGA_BOX_RULES", "off")
    h, st, _ = H.state("book")
    unit = st["t7"]["unit"]
    for asked in (H.verify("book", unit, h, fresh=True), H.verify("book", runner.comments_unit({"slug": "book", "pages": [1]}), h, fresh=True),
                  refresh.placement_items("book", [1], unit), H.new_work_problems("book", unit, "2000-01-01")):
        assert not [p for p in asked if "nobody looked" in p], asked
    r0, c0 = blank[0]
    assert run("pin", f"book/p1/t7/{r0}/{c0}", "--box", "400", "300", "450", "312") == 0
    assert any("--sheet" in p and f"{r0}/{c0}" in p for p in H.verify("book", unit, h, fresh=True))
    assert any(f"{r0}/{c0}" in p for p in refresh.placement_items("book", [1], unit))


def test_a_unit_accepted_the_old_way_is_still_asked_to_look_at_its_boxes_whatever_the_switch(placed, capsys, monkeypatch):
    from diga import refresh
    el, blank, report = placed
    monkeypatch.delenv("DIGA_BOX_RULES", raising=False)
    assert run("view", "book/p1/t7", "--cells") == 0
    assert run("pin", "book/p1/t7", "--reviewed", "looked at the four boxes on the page") == 0
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    assert "box_rules" not in [e for e in H.events("book") if e["event"] == "done"][-1]
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    h, st, _ = H.state("book")
    f = report.parent / "move.json"
    f.write_text(json.dumps([{"row": blank[0][0], "col": blank[0][1], "box": [400, 300, 450, 312]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert any("nobody looked" in p for p in refresh.placement_items("book", [1], st["t7"]["unit"]))
    assert any("nobody looked" in p for p in H.verify("book", st["t7"]["unit"], h, fresh=True))


def test_the_trial_puts_known_faults_back_in_memory_and_scores_the_rules_arm(placed, capsys, monkeypatch, tmp_path):
    from diga import boxtrial as BT
    el, blank, report = placed
    monkeypatch.setenv("DIGA_BOX_RULES", "on")
    assert run("pin", "book/p1/t7", "--sheet") == 0
    for r, c in blank:
        assert run("pin", f"book/p1/t7/{r}/{c}", "--right", "seen on the crop") == 0
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    before = el.events()
    key = BT.make("book", ["t7"], tmp_path / "trial", faults=2, sample=2, seed=3)
    assert el.events() == before and B.asked(el)["flagged"] == {}
    e = key["units"]["t7"]["elements"]["book/p1/t7"]
    assert key["units"]["t7"]["arm"] == "rules" and len(e["planted"]) == 2
    assert (tmp_path / "trial" / e["shown"]["sheet"]).is_file() and {p["cell"] for p in e["planted"]} <= set(e["flagged"])
    v = tmp_path / "verdicts.json"
    v.write_text(json.dumps({"book/p1/t7": {"wrong": [e["planted"][0]["cell"]], "sample_wrong": []}}), encoding="utf-8")
    assert BT.score(key, json.loads(v.read_text()))["rules"] == {"units": 1, "planted": 2, "caught": 1, "missed": 1, "flagged_by_rules": 2,
                                                                 "sampled": 2, "sampled_wrong": 0}
    assert run("box-trial", "--score", str(tmp_path / "trial" / "key.json"), str(v)) == 0
    assert "rules: 1 units, planted 2, caught 1, missed 1" in capsys.readouterr().out


def test_the_trial_scores_the_whole_table_arm_by_where_the_reviewer_points(placed, capsys, monkeypatch, tmp_path):
    from diga import boxtrial as BT
    el, blank, report = placed
    monkeypatch.delenv("DIGA_BOX_RULES", raising=False)
    assert run("view", "book/p1/t7", "--cells") == 0
    assert run("pin", "book/p1/t7", "--reviewed", "looked at the four boxes on the page") == 0
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0
    key = BT.make("book", ["t7"], tmp_path / "trial", faults=2, seed=3)
    e = key["units"]["t7"]["elements"]["book/p1/t7"]
    sh = e["shown"]
    assert key["units"]["t7"]["arm"] == "whole" and (tmp_path / "trial" / sh["picture"]).is_file()
    p = e["planted"][1]["planted"]
    x0, y0, x1, y1 = sh["region"]
    at = [((p[0] + p[2]) / 2 - x0) / (x1 - x0) * sh["size"][0], ((p[1] + p[3]) / 2 - y0) / (y1 - y0) * sh["size"][1]]
    got = BT.score(key, {"book/p1/t7": {"wrong_px": [at]}})["whole"]
    assert (got["planted"], got["caught"], got["missed"]) == (2, 1, 1)
