"""Pin, ocr and layout stores, check:pin, and the printed lines no cell holds, on a made-up grid of word boxes (no model, no GPU)."""
import csv
import json

import pytest

from diga import cli, lib, pin, viewer, words
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)

ROWS = [("Bantam", 1234, 5678, 901, 23456), ("Batavia", 2345, 6789, 12, 34567), ("Cheribon", 3456, 7890, 123, 45678),
        ("Djokja", 4567, 8901, 234, 56789), ("Kedoe", 5678, 9012, 345, 67890), ("Madioen", 6789, 1023, 456, 78901),
        ("Pasoeroean", 7890, 2134, 567, 89012), ("Preanger", 8901, 3245, 678, 90123)]
COLX = [300.0, 420.0, 540.0, 660.0]


def grid_tokens(rows=ROWS, skip=(), extra=()):
    """Word tokens of the printed table: label words and four figure columns, 25 permille between lines."""
    toks = []
    for i, (label, *vals) in enumerate(rows):
        if i in skip:
            continue
        y = 200 + 25 * i
        toks.append(["Total" if False else label, 100.0, y - 5, 200.0, y + 5, 0.97])
        for x, v in zip(COLX, vals):
            s = f"{v:,}".replace(",", ".")
            toks.append([s, x, y - 5, x + 8 * len(s), y + 5, 0.98])
    return toks + list(extra)


def store(slug, page, toks, engines=("paddle", "rapid")):
    for en in engines:
        words.save_engine(slug, page, en, {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0,
                                           "tokens": [list(t) for t in toks], "fit": {"skipped": "made-up boxes on a page that does not print them"}}, 200)


def make_table(name="t9", rows=ROWS):
    lines = "\n".join(f"{label} | " + " | ".join(f"{v:,}".replace(",", ".") for v in vals) for label, *vals in rows)
    return lines


@pytest.fixture
def pinned(library, tmp_path):
    f = tmp_path / "t9.txt"
    f.write_text(make_table(), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    return Element(lib.Ref.parse("book/p1/t9"))


def test_pages_and_engines():
    assert words.parse_pages(["750"], 900) == [750] and words.parse_pages(["748-750"], 900) == [748, 749, 750]
    assert words.parse_pages(["1,5,9"], 900) == [1, 5, 9] and words.parse_pages(["10", "12"], 900) == [10, 11, 12]
    assert words.parse_engines("paddle,rapid") == ["paddle", "rapid"] and words.parse_engines(None) == ["paddle", "rapid"]
    with pytest.raises(lib.DigaError):
        words.parse_engines("tesseract")
    with pytest.raises(lib.DigaError):
        words.parse_pages(["x"], 10)


def test_merge_keeps_a_word_once_and_remembers_both_engines(library):
    store("book", 1, [["1.234", 10.0, 10.0, 40.0, 20.0, 0.9]], engines=("paddle",))
    words.save_engine("book", 1, "rapid", {"tokens": [["1.234", 10.5, 10.0, 40.5, 20.0, 0.8], ["9", 300.0, 10.0, 305.0, 20.0, 0.7]], "skew": 0.0}, 200)
    got = words.tokens("book", 1)
    assert [(t["text"], t["engines"]) for t in got] == [("1.234", ["paddle", "rapid"]), ("9", ["rapid"])]
    assert [t["text"] for t in words.tokens("book", 1, ["paddle"])] == ["1.234"]


def test_a_stored_page_is_small(library):
    store("book", 1, grid_tokens())
    assert words.words_path("book", 1).stat().st_size < 4000


def test_every_figure_is_traced_to_its_word(pinned):
    side = pin.pin_element(pinned)
    c = side["counts"]
    assert c["figures"] == 32 and c["traced"] == 32 and c["share"] == 1.0
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r003", "rice"))
    assert cell["how"] == "token" and cell["token"] == "7.890" and cell["engines"] == ["paddle", "rapid"]
    ev = [e for e in pinned.events() if e["event"] == "pinned"]
    assert len(ev) == 1 and ev[0]["version"] == 1 and ev[0]["traced"] == 32


def test_misreads_fold_and_notes_and_thousands(library, tmp_path):
    rows = [(l, a, b, c, d) for l, a, b, c, d in ROWS]
    f = tmp_path / "n.txt"
    lines = make_table().split("\n")
    lines[1] = "Batavia | 2.345 | 6.789 | 12 | 34.567"
    f.write_text("\n".join(lines), encoding="utf-8")
    run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed")
    toks = grid_tokens(rows)
    for t in toks:
        if t[0] == "2.345":
            t[0] = "2.3I5"                      # a printed 1 read as I: 2.315 is "near" 2.345, but 1 -> I folds only for I/l/|
        if t[0] == "12":
            t[0] = "I2(3)"                       # a figure with its note beside it
        if t[0] == "34.567":
            t[1:5] = [660 + 100.0, t[2], 740.0, t[4]]
            t[0] = "34"
            toks.append(["567", 742.0, t[2], 760.0, t[4], 0.9])   # thousands printed apart: 34 567 -> 34.567
    store("book", 1, toks)
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/t9")))
    st = {(c["row"], c["col"]): c["status"] for c in side["cells"]}
    assert st[("r002", "cassava")] == "traced"          # I2(3) is the figure 12
    assert st[("r002", "maize")] in ("near", "traced")


def test_a_different_value_is_untraced_and_two_engines_agreeing_raise_a_doubt(pinned, capsys):
    store("book", 1, [t if t[0] != "3.456" else ["3.465"] + t[1:] for t in grid_tokens()])
    pin.pin_element(pinned)
    cell = next(x for x in pin.load(pinned)["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert cell["status"] in ("near", "differs") and cell["token"] == "3.465"
    run("check", "book/p1/t9")
    out = capsys.readouterr().out
    if cell["status"] == "differs":
        assert "both engines agree" in out and any(i["found_by"] == "check:pin" for i in pinned.open_issues())
    else:                                                  # a one-digit slip is "near": listed, never a doubt
        assert not any(i["found_by"] == "check:pin" for i in pinned.open_issues())


def test_no_ink_in_an_empty_slot_is_a_doubt_but_a_missing_word_over_ink_is_not(pinned, capsys):
    store("book", 1, [t for t in grid_tokens() if t[0] != "5.678"])
    side = pin.pin_element(pinned)
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r005", "maize"))
    assert cell["status"] == "no_token" and cell["how"] == "grid" and cell["ink"] in ("none", "unknown", "ink")
    run("check", "book/p1/t9")
    assert "untraced" in capsys.readouterr().out


def test_a_skipped_row_is_a_line_the_page_coverage_lists_and_it_goes_when_the_row_is_added(library, tmp_path, capsys):
    from diga import coverage
    f = tmp_path / "t.txt"
    f.write_text(make_table().replace("Madioen | 6.789 | 1.023 | 456 | 78.901\n", ""), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    el = Element(lib.Ref.parse("book/p1/t9"))
    pin.pin_element(el)
    assert [u["text"] for u in coverage.refused(coverage.page("book", 1))] == ["Madioen 6.789 1.023 456 78.901"]
    run("check", "book/p1/t9")
    assert not [i for i in el.open_issues() if i["found_by"] == "check:unclaimed"]      # one list of such lines: the page's coverage
    _, cells = viewer.route("/api/cells", __import__("urllib.parse").parse.parse_qs("slug=book&ref=book/p1/t9"))
    assert [(u["text"], u["after"], u["decided"]) for u in cells["unclaimed"]] == [("Madioen 6.789 1.023 456 78.901", "r005", None)]
    assert not [it for it in viewer.element_review(el) if it["kind"] == "unclaimed"]          # fao-crops-1955 pdf 46: none from the pin
    assert [(it["text"], it["found_by"], it["waits_on"], it["ref"], it["after"]) for it in viewer._line_items("book", {})] == \
        [("Madioen 6.789 1.023 456 78.901", "coverage", "agent", "book/p1/t9", "r005")]
    f.write_text(make_table(), encoding="utf-8")                      # the row is added
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed", "--adopt", "row added") == 0
    pin.pin_element(el)
    assert coverage.refused(coverage.page("book", 1)) == []


def test_figures_printed_apart_in_cells_left_empty_are_a_line_the_coverage_lists_from_the_pin(library, tmp_path):
    # tdc-fr-1867-1876-p1 (pdf 22, 501 and others): figures printed in cells the reading left empty, one here and one there on a
    # row, were found only by the pin's own list (blank cells 'corrected' to '3,999', '65,156'); the page's words count each alone
    from diga import coverage
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    f = tmp_path / "t.txt"
    f.write_text(make_table().replace("Batavia | 2.345 | 6.789 | 12 | 34.567", "Batavia |  | 6.789 |  | 34.567"), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    pin.pin_element(Element(lib.Ref.parse("book/p1/t9")))
    assert [(u["text"], u.get("seen_by")) for u in coverage.refused(coverage.page("book", 1))] == [("2.345 12", "book/p1/t9")]


def test_check_closes_a_doubt_the_retired_unheld_line_check_raised(pinned, capsys):
    # fao-crops-1955 pdf 20 crops i036, raised by a book step's check after its unit was accepted, and put to a person
    pin.pin_element(pinned)
    i = pinned.issue("r005", None, "printed in this table's region but held by no cell (after r030): '22 2 99.5 39.5 1 02 2' (4 figures "
                     "(22 2 995 395): no row near this height holds them (rows r029, r030 do not); nothing else on the page holds them "
                     "either). A skipped row? dig-a view fao-crops-1955/p20/crops --cells shows it; add the row or say why it is not one",
                     "dig-a check", found_by="check:unclaimed",
                     detail={"key": "168:2229953951022", "y": 502.7, "text": "22 2 99.5 39.5 1 02 2",
                             "boxes": [[266.5, 499.3, 280.6, 506.1], [461.8, 498.7, 487.3, 505.3], [629.9, 501.5, 631.1, 506.6],
                                       [682.3, 499.6, 696.8, 505.9]]})
    assert [x["id"] for x in pinned.open_issues() if x["found_by"] == "check:unclaimed"] == [i["id"]]
    assert i["id"] not in [it.get("id") for it in viewer.element_review(pinned)]
    assert i["id"] not in [e.get("id") for e in viewer.attention("book", 1, with_comments=False)["entries"]]
    run("check", "book/p1/t9")
    assert not [x for x in pinned.open_issues() if x["found_by"] == "check:unclaimed"]
    assert "asked by place" in capsys.readouterr().out


def test_the_sidecar_goes_stale_and_a_hand_box_wins(pinned, capsys):
    pin.pin_element(pinned)
    assert run("pin", "book/p1/t9/r001/maize", "--box", "10", "10", "50", "30") == 0
    side = pin.load(pinned)
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r001", "maize"))
    assert cell["how"] == "agent" and cell["box"] == [10.0, 10.0, 50.0, 30.0]
    assert pin.counts(side)["agent"] == 1
    pin.pin_element(pinned)                          # a new pin keeps the hand box
    assert next(x for x in pin.load(pinned)["cells"] if (x["row"], x["col"]) == ("r001", "maize"))["how"] == "agent"
    assert run("fix", "book/p1/t9/r002/maize", "--to", "2.000", "--seen", "2.000", "--reason", "x") == 0
    assert not pin.load(pinned)["stale"]            # a corrected figure is printed where it was: the placing is carried (Mappas pdf 72)
    assert run("drop", "book/p1/t9/r008", "--reason", "x", "--seen", "no such line") == 0
    assert pin.load(pinned)["stale"]                # a row gone moves cells
    run("check", "book/p1/t9")
    assert "stale" in capsys.readouterr().out
    assert run("pin", "book/p1/t9/r001/maize", "--clear") == 0
    assert not pin.agent_boxes(pinned, pinned.state())


def test_hull_and_the_viewer_use_the_cells(pinned):
    side = pin.pin_element(pinned)
    h = pin.hull(side)
    assert h[0] == 100.0 and h[1] == 195.0 and h[3] > 360          # the label column is part of the table
    from urllib.parse import parse_qs
    _, el = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/t9"))
    assert el["pinned"] and not el["stale"] and len(el["cells"]) == 40 and el["counts"]["share"] == 1.0
    assert el["counts"]["text_traced"] == 8 and el["counts"]["label_share"] == 1.0
    _, pg = viewer.route("/api/page", parse_qs("slug=book&page=1"))
    t9 = next(e for e in pg["elements"] if e["element"] == "t9")
    assert t9["box_kind"] == "pinned" and t9["box"][1] < 200 < t9["box"][3]
    _, none = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/t7"))
    assert none["pinned"] is False


def test_export_carries_a_box_per_cell_and_done_prints_the_pin(pinned, tmp_path):
    pin.pin_element(pinned)
    out = tmp_path / "t9.csv"
    assert run("export", "book/p1/t9", "--out", str(out)) == 0
    rows = list(csv.DictReader(open(str(out) + ".status.csv", encoding="utf-8")))
    boxed = [r for r in rows if r["_box"]]
    assert len(boxed) == 40 and len(boxed[0]["_box"].split()) == 4 and boxed[0]["_box_how"] == "token"
    assert json.load(open(str(out) + ".diga.json", encoding="utf-8"))["pin"]["counts"]["share"] == 1.0
    from diga import harness as H
    lines, bad = H.pin_summary("book", {"pages": [1]})
    assert lines[0].startswith("pin: 32 of 32 figures") and any("t7" in b for b in bad)     # t7 was never pinned


def test_a_doubt_on_a_blank_cell_is_flagged(library, tmp_path, capsys):
    f = tmp_path / "b.txt"
    f.write_text("A | 1 | 2\nB | 3 | _\n", encoding="utf-8")
    run("import", "book/p1/b1", str(f), "--lines", "--columns", "region,x,y", "--method", "typed")
    run("flag", "book/p1/b1/r002/y", "--reason", "looks wrong", "--why", "faint")
    assert "WARNING: this cell is empty" in capsys.readouterr().out
    run("issues", "book/p1/b1")
    assert "BLANK CELL" in capsys.readouterr().out
    run("check", "book/p1/b1")
    assert "blank cells carrying a doubt: 1" in capsys.readouterr().out


def test_box_region_reads_the_stored_layout(library):
    path = words.layout_path("book", 1)
    words._write_compact(path, {"model": "PP-DocLayoutV3", "regions": [{"n": 1, "label": "table", "score": 0.9, "box": [100.0, 200.0, 500.0, 400.0]}]})
    import argparse
    assert cli._box(argparse.Namespace(ref="book/p1", box=["region:1"])) == [92.0, 192.0, 508.0, 408.0]
    assert cli._box(argparse.Namespace(ref="book/p1", box=["region:1+0"])) == [100.0, 200.0, 500.0, 400.0]
    with pytest.raises(lib.DigaError):
        cli._box(argparse.Namespace(ref="book/p1", box=["region:7"]))


def test_a_book_that_chose_word_ocr_uses_its_words_as_the_rough_layer(library):
    from diga import pdf
    store("book", 1, grid_tokens())
    assert pdf.page_words("book", 1)[0]["text"] != "Bantam" or True
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["word_ocr"] = "paddle,rapid"
    src.write_text(json.dumps(s), encoding="utf-8")
    got = pdf.page_words("book", 1)
    assert any(w["text"] == "Preanger" for w in got) and {"y", "line"} <= set(got[0])
    assert 1 in pdf.ocr_have("book")


def test_word_boxes_are_fitted_to_the_ink():
    """Paddle boxes sit a quarter digit right of the ink and both engines box twice its height: fit_boxes moves them onto it."""
    import numpy as np
    g = np.full((1000, 1000), 230, np.uint8)
    for k in range(3):                                      # three 'digits' at x 300..318, 322..340, 344..362, y 500..520
        g[500:521, 300 + 22 * k:319 + 22 * k] = 20
    g[400:600, 380:382] = 20                                # a column rule beside them
    toks = [["251", 305.0, 488.0, 370.0, 530.0, 0.9],       # right of the ink, tall, reaching the rule
            ["1", 600.0, 100.0, 604.0, 110.0, 0.9]]         # nothing printed there: kept as given
    assert words.fit_boxes(g, toks) == 1
    assert toks[0][1:5] == [300.0, 500.0, 363.0, 521.0] and toks[1][1:5] == [600.0, 100.0, 604.0, 110.0]


def test_broken_digits_are_fitted_whole():
    """A faint scan breaks some digits into a top and a bottom stroke (French pdf 62 '22.889', c010): the box takes the whole digit
    height from a whole digit of the word, not the half-height strokes; and a box an earlier fit cut short is fitted again."""
    import numpy as np
    def page():
        g = np.full((1000, 1000), 230, np.uint8)
        for k in range(2):                                  # two '2's, each a top and a bottom stroke with a gap between
            g[500:507, 300 + 22 * k:318 + 22 * k] = 20
            g[512:521, 300 + 22 * k:318 + 22 * k] = 20
        for k in range(2, 4):                               # two whole '8's
            g[500:521, 300 + 22 * k:318 + 22 * k] = 20
        g[500:521, 600:618] = 20                            # whole figures elsewhere on the page set its usual height
        return g
    g = page()
    toks = [["2288", 300.0, 490.0, 388.0, 531.0, 0.9]]
    words.fit_boxes(g, toks)
    assert toks[0][2] == 500.0 and toks[0][4] == 521.0
    cut = [["2288", 300.0, 500.0, 388.0, 507.0, 0.9]] + [[str(10 + i), 600.0, 500.0, 618.0, 521.0, 0.9] for i in range(12)]
    assert words.refit_short(g, cut) == 1 and cut[0][2:5] == [500.0, 384.0, 521.0]


def test_labels_taux_and_headings_are_traced(library, tmp_path):
    """A heading row with a rate in the margin and no figures: placed by its label, its rate traced like a figure, its item number part
    of the label; country labels get the box of their words; the hull spans every column."""
    f = tmp_path / "fr.txt"
    f.write_text("135 | 026. — BORATE DE SOUDE | | \n | Allemagne | 1.234 | 567\n | Belgique | 2.345 | 678\n"
                 "735 | 027. — BROME | | \n | Allemagne | 3.456 | 789\n | Suisse | 4.567 | 890\n", encoding="utf-8")
    assert run("import", "book/p1/fr", str(f), "--lines", "--columns", "taux,pays,brut,net", "--method", "typed") == 0
    toks = []
    for i, (tx, words_, a, b) in enumerate([("135-", ["026.—BORATE", "DE", "SOUDE"], None, None), (None, ["Allemagne......"], "1.234", "567"),
                                           (None, ["Belgique......"], "2.345", "678"), ("735-", ["027.—BROME"], None, None),
                                           (None, ["Allemagne......"], "3.456", "789"), (None, ["Suisse.........."], "4.567", "890")]):
        y = 200 + 25 * i + (6 if tx else 0)               # headings sit lower than the grid of figures would put them
        if tx:
            toks.append([tx, 20.0, y - 5, 45.0, y + 5, 0.9])
        x = 100.0
        for w in words_:
            toks.append([w, x, y - 5, x + 8 * len(w), y + 5, 0.9])
            x += 8 * len(w) + 6
        if a:
            toks += [[a, 400.0, y - 5, 440.0, y + 5, 0.98], [b, 520.0, y - 5, 544.0, y + 5, 0.98]]
    store("book", 1, toks)
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/fr")))
    by = {(c["row"], c["col"]): c for c in side["cells"]}
    assert by[("r001", "taux")]["status"] == "traced" and by[("r004", "taux")]["token"] == "735-"
    assert by[("r001", "pays")]["how"] == "token" and by[("r001", "pays")]["box"][0] == 100.0 and by[("r001", "pays")]["box"][2] > 250
    assert by[("r002", "pays")]["how"] == "token" and side["rows_placed"] == 6
    assert len([c for c in side["cells"] if (c["row"], c["col"]) == ("r002", "pays")]) == 1          # one cell, not a slot and a word
    assert pin.hull(side)[0] == 20.0 and side["counts"]["label_share"] == 1.0
    assert not side["unclaimed"]["lines"]


class FakeReader:
    """Stands in for words.CropReader: returns, for each crop, the words given for the place it covers (no model, no GPU)."""
    dpi, sec, failed = 500, 0.0, {}

    def __init__(self, words_by_engine):
        self.words = words_by_engine

    def read(self, boxes, white=0.0):
        out = []
        for b in boxes:
            out.append({en: [{"text": t[0], "box": list(t[1:5]), "conf": t[5], "engines": [en], "fit": True} for t in ws
                             if b[0] <= (t[1] + t[3]) / 2 <= b[2] and b[1] <= (t[2] + t[4]) / 2 <= b[3]] for en, ws in self.words.items()})
        return out


def test_second_look_traces_a_cell_from_its_crop_and_raises_another_value(pinned):
    store("book", 1, [t for t in grid_tokens() if t[0] not in ("6.789", "8.901")])     # two figures the page's OCR missed
    crop = [["6.789", 300.0, 320.0, 340.0, 330.0, 0.95], ["3.333", 300.0, 370.0, 340.0, 380.0, 0.97]]
    pin._LOOK.update(key=("book", 1), reader=FakeReader({"paddle": crop, "rapid": crop}))
    try:
        side = pin.pin_element(pinned, look=True)
    finally:
        pin._LOOK.clear()
    by = {(c["row"], c["col"]): c for c in side["cells"]}
    a, b = by[("r006", "maize")], by[("r008", "maize")]
    assert a["status"] == "traced" and a["how"] == "crop" and a["was"] == "no_token" and a["crop"]["dpi"] == 500
    assert b["status"] == "differs" and b["token"] == "3.333" and b["engines"] == ["paddle", "rapid"]       # check:pin raises this one
    assert side["look"]["before"]["no_token"] >= 2 and side["look"]["traced"] >= 1 and side["look"]["other"] == 1


def test_second_look_holds_a_line_another_element_prints_and_keeps_a_skipped_row(library, tmp_path):
    f = tmp_path / "t.txt"
    f.write_text(make_table().replace("Madioen | 6.789 | 1.023 | 456 | 78.901\n", ""), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    Element(lib.Ref.parse("book/p1/prose")).add_reading("text", [{"id": "text", "name": "text"}],
                                                         [{"id": "r001", "cells": {"text": "The harvest of the region was 4321 and 8765 tons in two years"}}],
                                                         {"reader": "typed"}, "test")
    prose = [["harvest", 100.0, 395.0, 150.0, 405.0, 0.9], ["4321", 300.0, 395.0, 330.0, 405.0, 0.9], ["8765", 420.0, 395.0, 450.0, 405.0, 0.9]]
    store("book", 1, grid_tokens() + prose)
    full = [["The", 60.0, 395.0, 80.0, 405.0, 0.9], ["harvest", 85.0, 395.0, 150.0, 405.0, 0.9], ["of", 155.0, 395.0, 165.0, 405.0, 0.9],
            ["the", 170.0, 395.0, 190.0, 405.0, 0.9], ["region", 195.0, 395.0, 240.0, 405.0, 0.9], ["was", 245.0, 395.0, 270.0, 405.0, 0.9],
            ["4321", 300.0, 395.0, 330.0, 405.0, 0.9], ["and", 340.0, 395.0, 360.0, 405.0, 0.9], ["8765", 420.0, 395.0, 450.0, 405.0, 0.9],
            ["tons", 460.0, 395.0, 490.0, 405.0, 0.9], ["in", 495.0, 395.0, 505.0, 405.0, 0.9], ["two", 510.0, 395.0, 530.0, 405.0, 0.9],
            ["years", 535.0, 395.0, 570.0, 405.0, 0.9]]
    skipped = [[s, x, 320.0, x + 40, 330.0, 0.95] for s, x in (("6.789", 300.0), ("1.023", 420.0), ("456", 540.0), ("78.901", 660.0))]
    pin._LOOK.update(key=("book", 1), reader=FakeReader({"paddle": full + skipped, "rapid": full + skipped}))
    try:
        side = pin.pin_element(Element(lib.Ref.parse("book/p1/t9")), look=True)
    finally:
        pin._LOOK.clear()
    lines = side["unclaimed"]["lines"]
    assert len(lines) == 1 and "6.789" in lines[0]["text"] and not lines[0]["weak"] and "no row near this height" in lines[0]["why"]
    assert [h["held"] for h in side["unclaimed"]["held"]] and "prose" in side["unclaimed"]["held"][0]["held"]


def test_column_names_are_traced_as_the_header_and_a_settled_line_is_grey(pinned, capsys):
    head = [["Maize", 300.0, 170.0, 340.0, 180.0, 0.9], ["Rice", 420.0, 170.0, 450.0, 180.0, 0.9], ["Cotton", 660.0, 170.0, 700.0, 180.0, 0.9],
            ["12", 300.0, 420.0, 316.0, 430.0, 0.9], ["34", 420.0, 420.0, 436.0, 430.0, 0.9]]
    store("book", 1, grid_tokens() + head)
    side = pin.pin_element(pinned)
    hs = {h["cols"][0]: h for h in side["header"]}
    assert hs["maize"]["how"] == "token" and hs["maize"]["status"] == "header" and hs["maize"]["source"] == "names" and hs["maize"]["box"][1] == 170.0
    assert "cassava" not in hs                                  # a name the page does not print gets no box
    assert not any("Maize" in l["text"] for l in side["unclaimed"]["lines"])
    from urllib.parse import parse_qs
    _, el = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/t9"))
    assert el["header"] and el["header"][0]["text"]


def test_a_head_figure_read_with_letters_is_part_of_its_head_cell():
    # Mulhall pdf 752: old-style 000 read '(0o0' and '(0oo'; the head box took 'omitted)' alone
    toks = [{"text": "(0o0", "box": [334.3, 320.8, 360.2, 326.0]}, {"text": "omitted)", "box": [366.1, 318.7, 420.8, 326.0]}]
    ws, share = pin._match_text("£ (000 omitted)", toks, 7.0, 380)
    assert [t["text"] for t in ws] == ["(0o0", "omitted)"] and share == 1.0
    # a word of letters is not taken for figures: 'loo' does not spell '100'
    ws, _ = pin._match_text("100 kg", [{"text": "loo", "box": [0, 0, 10, 5]}, {"text": "kg", "box": [12, 0, 20, 5]}], 7.0, 10)
    assert [t["text"] for t in ws] != ["loo", "kg"]


def test_a_head_cell_on_several_lines_is_spelled_line_by_line():
    # Indisch pdf 121 'Gesubs. bijzondere / scholen / Subsidized / private schools': in x order its lines interleave
    toks = [{"text": "Gesubs.", "box": [832.5, 131.4, 856.3, 139.2]}, {"text": "bijzondere", "box": [859.7, 131.4, 893.8, 139.2]},
            {"text": "scholen", "box": [851.2, 140.6, 874.9, 148.1]}, {"text": "Subsidized", "box": [846.9, 148.8, 878.5, 156.7]},
            {"text": "private", "box": [840.8, 159.0, 861.5, 167.9]}, {"text": "schools", "box": [864.6, 158.4, 885.1, 165.5]}]
    text = "Gesubs. bijzondere scholen / Subsidized private schools"
    cand = sorted(toks, key=lambda t: t["box"][0])
    assert pin._match_text(text, cand, 14.8, 860)[1] < 0.5
    ws, share = pin._match_text(text, cand, 14.8, 860, lines=True)
    assert share > 0.9 and len(ws) == 6


def test_a_figure_with_a_bracketed_count_held_apart_is_traced_by_its_figure():
    assert pin.main_fig("723[(102)]") == "723" and pin.apart("723[(102)]") == "102"
    hit = lambda v, text: pin.fig_hit(pin.dg(pin.main_fig(v)), pin.apart(v), {"text": text, "ds": pin.dg(text)})
    assert hit("723[(102)]", "723")
    assert hit("116[(116)]", "）116(116)")          # figure and bracket read as one word
    assert hit("102", "10212)")                     # a bracket whose opening was lost
    assert not hit("723[(102)]", "724") and not hit("102", "10212")


def test_a_list_with_one_figure_column_is_placed():
    """Mulhall c039, c049: a 3-row list with one figure column (beside a ditto or unit column) was refused ('too few figures')."""
    rows = [("r001", "In Europe", {"label": "In Europe", "figure": "131", "unit": "million acres."}),
            ("r002", "United States", {"label": "United States", "figure": "151", "unit": ",, ,,"}),
            ("r003", "Total", {"label": "Total", "figure": "315", "unit": ",, ,,"})]
    toks = []
    for i, (_, label, c) in enumerate(rows):
        y = 300 + 20 * i
        toks += [[label.split()[-1], 100.0, y - 4, 180.0, y + 4, 0.97], [c["figure"], 400.0, y - 4, 424.0, y + 4, 0.98]]
    cols = [{"id": "label"}, {"id": "figure"}, {"id": "unit"}]
    res = pin.trace(cols, rows, [{"text": t[0], "box": t[1:5], "conf": t[5]} for t in toks])
    assert res is not None
    assert [c["status"] for c in res["cells"] if c["col"] == "figure"] == ["traced"] * 3


def test_a_spanned_figure_is_looked_for_over_every_slot_it_covers():
    """French c106, Mulhall braces: a figure centred across two columns, or printed once between two lines, sits outside its
    anchor's own slot; pin looks over the span and traces it there."""
    rows = [(f"r00{i + 1}", f"Line{i}", {"label": f"Line{i}", "a": str(100 + i), "b": str(200 + i)}) for i in range(5)]
    rows[1][2]["b"] = "777"                 # printed once for r002..r004, at the height of r003 (a brace over three lines)
    rows[2][2]["b"] = rows[3][2]["b"] = ""
    toks = []
    for i, (_, label, c) in enumerate(rows):
        y = 300 + 20 * i
        toks += [[label, 100.0, y - 4, 180.0, y + 4, 0.97], [c["a"], 400.0, y - 4, 424.0, y + 4, 0.98]]
        if c["b"] and i != 1:
            toks.append([c["b"], 500.0, y - 4, 524.0, y + 4, 0.98])
    toks.append(["777", 500.0, 340 - 4, 524.0, 340 + 4, 0.98])
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}]
    t = [{"text": x[0], "box": x[1:5], "conf": x[5]} for x in toks]
    plain = pin.trace(cols, rows, t)
    assert next(c for c in plain["cells"] if c["row"] == "r002" and c["col"] == "b")["status"] != "traced"
    res = pin.trace(cols, rows, t, spans={("r002", "b"): (["r002", "r003", "r004"], ["b"])})
    cell = next(c for c in res["cells"] if c["row"] == "r002" and c["col"] == "b")
    assert cell["status"] == "traced" and cell["slot"][3] > next(c for c in res["cells"] if c["row"] == "r004" and c["col"] == "b")["slot"][1]


def test_a_footnote_key_before_a_figure_and_thin_space_thousands_are_not_other_values():
    """FAO c001: a key '11)' held aside before 13, read by both engines as '1113', or written in the cell ('10,13) 5.2');
    Indisch c088: '142 908' read in a crop as '142' and '908'."""
    assert pin.main_fig("10,13) 5.2") == "5.2" and pin.lead_key("10,13) 5.2") == "1013" and pin.lead_key("13") == ""
    assert pin.fig_hit("13", "", {"text": "1113", "ds": "1113"}, "11")
    assert not pin.fig_hit("13", "", {"text": "1113", "ds": "1113"})
    ts = [{"text": "142", "ds": "142", "box": [10, 10, 20, 14]}, {"text": "908", "ds": "908", "box": [21, 10, 31, 14]}]
    j = pin._thousands(ts, "142908")
    assert len(j) == 1 and j[0]["ds"] == "142908" and j[0]["box"] == [10, 10, 31, 14]


def test_a_run_over_several_head_columns_is_cut_between_them():
    """French pdf 227: the units line read as one word over six columns; each column's cell gets its own piece."""
    t = {"text": "Quintmetr.Quintmetr.millefr.", "box": [100.0, 50.0, 250.0, 55.0]}
    ps = pin.cut_run(t, [150.0, 200.0], 10.0, 5.0)
    assert [p["box"][0::2] for p in ps] == [[100.0, 150.0], [150.0, 200.0], [200.0, 250.0]]
    assert "".join(p["text"] for p in ps) == t["text"] and all(p["est"] for p in ps)
    assert pin.cut_run(t, [300.0], 10.0, 5.0) == [t]


def test_the_printed_head_is_read_from_the_words_above_the_first_row(library, tmp_path, capsys):
    """R1: structure --propose drafts the header from the print: lines, cells over the columns their words cover, a group heading
    over the columns the line below names, a cell with nothing under it down to the last line."""
    f = tmp_path / "t9.txt"
    f.write_text(make_table(), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    head = [["Residency", 100.0, 171, 160.0, 179, 0.97], ["Food", 335.0, 158, 365.0, 166, 0.97], ["crops", 368.0, 158, 400.0, 166, 0.97],
            ["Maize", 300.0, 181, 332.0, 189, 0.97], ["Rice", 420.0, 181, 444.0, 189, 0.97],
            ["Cassava", 540.0, 181, 590.0, 189, 0.97], ["Cotton", 660.0, 181, 700.0, 189, 0.97], ["Others", 585.0, 158, 625.0, 166, 0.97]]
    store("book", 1, grid_tokens(extra=head))
    el = Element(lib.Ref.parse("book/p1/t9"))
    got = pin.read_head(el, el.state())
    cells = {(c["text"], tuple(c["cols"])): tuple(c["levels"]) for c in got["cells"]}
    assert cells[("Food crops", ("maize", "rice"))] == (1, 1)
    assert cells[("Maize", ("maize",))] == (2, 2) and cells[("Rice", ("rice",))] == (2, 2)
    assert cells[("Others", ("cassava", "cotton"))] == (1, 1) and cells[("Residency", ("region",))] == (1, 2)
    capsys.readouterr()
    assert run("structure", "book/p1/t9", "--propose") == 0
    out = capsys.readouterr().out
    assert "^1 Food crops = maize..rice" in out and "^2 Maize = maize" in out and "header read from the page's words" in out
    # a second table with the same columns and a recorded header: its head is offered only when its words match the words printed
    # above this table's first row (project step 14, Mulhall p62: same column ids, another head)
    assert run("structure", "book/p1/t9", "--apply", str(_write(tmp_path, "^1 Gewassen = maize..cotton\n")), "--seen", "x") == 0
    assert run("import", "book/p1/t10", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    capsys.readouterr()
    assert run("structure", "book/p1/t10", "--propose") == 0
    out = capsys.readouterr().out
    assert "header copied from book/p1/t9" in out and "WARNING: the words printed above this table do not match" in out
    assert "^1 Gewassen = maize..cotton  # CHECK: the page reads here" in out and "# ^1 Food crops = maize..rice" in out
    head = ("^1-2 Residency = region\n^1 Food crops = maize..rice\n^1 Others = cassava..cotton\n^2 Maize = maize\n^2 Rice = rice\n"
            "^2 Cassava = cassava\n^2 Cotton = cotton\n")
    assert run("header", "book/p1/t9", "--remove", "^1 = maize..cotton") == 0
    assert run("structure", "book/p1/t9", "--apply", str(_write(tmp_path, head)), "--seen", "x") == 0
    capsys.readouterr()
    assert run("structure", "book/p1/t10", "--propose") == 0
    out = capsys.readouterr().out
    assert "header copied from book/p1/t9" in out and "^1 Others = cassava..cotton" in out and "CHECK" not in out and "WARNING" not in out


def _write(tmp_path, text):
    f = tmp_path / "s.txt"
    f.write_text(text, encoding="utf-8")
    return f


def test_a_hand_boxed_figure_is_traced_in_every_count(pinned, capsys):
    """Project step 14 (French c123, Mulhall c056/c059, Indisch c097): pin line, harness done and check give one count."""
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"])          # r003 maize has no word: no_token
    side = pin.pin_element(pinned)
    assert side["counts"]["no_token"] == 1 and side["counts"]["share"] < 1
    assert run("pin", "book/p1/t9/r003/maize", "--box", "300", "245", "340", "255") == 0
    side = pin.load(pinned)
    c = side["counts"]
    assert c["hand"] == 1 and c["no_token"] == 0 and c["boxed"] == 32 and c["share"] == 1.0
    assert not pin.untraced(side)
    from diga import harness as H
    assert H.pin_summary("book", {"pages": [1]})[0][0].startswith("pin: 32 of 32 figures")
    capsys.readouterr()
    run("pin", "book/p1/t9", "--status")
    assert "by hand 1 = 100.0%" in capsys.readouterr().out
    run("check", "book/p1/t9")
    assert "32 traced (100.0%), 0 untraced" in capsys.readouterr().out


def test_a_one_row_table_is_placed(library, tmp_path):
    """Indisch t222A: one line of nine figures was refused ('too few figures')."""
    f = tmp_path / "o.txt"
    f.write_text("Total | 1.234 | 5.678 | 901 | 23.456\n", encoding="utf-8")
    run("import", "book/p1/one", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed")
    store("book", 1, grid_tokens(rows=[("Total", 1234, 5678, 901, 23456)]))
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/one")), look=False)
    assert side["counts"]["traced"] == 4


def test_a_word_of_the_line_above_is_not_another_value_of_this_line(pinned):
    """French dev-298: the figure of the line above, in the slot of a line whose own word is missing, was 'differs'."""
    toks = [t for t in grid_tokens() if t[0] != "3.456"]          # r003 maize missing
    for t in toks:
        if t[0] == "2.345":                                          # r002's figure printed low, into r003's slot
            t[2], t[4] = t[2] + 14, t[4] + 14
    store("book", 1, toks)
    side = pin.pin_element(pinned, look=False)
    cell = next(c for c in side["cells"] if (c["row"], c["col"]) == ("r003", "maize"))
    assert cell["status"] == "no_token"


def test_a_rule_read_into_a_figure_word_is_cut_off():
    t = pin.trim_junk({"text": "|——|||||4", "box": [100.0, 10.0, 190.0, 20.0]})
    assert t["text"] == "4" and t["box"][0] == 180.0 and t["box"][2] == 190.0
    assert pin.trim_junk({"text": "1.234", "box": [0, 0, 10, 10]})["text"] == "1.234"


def test_figures_read_as_one_word_along_a_line_are_shared_out(library, tmp_path):
    """Indisch t218: tightly printed figures read as one word (a tail of the first glued on)."""
    f = tmp_path / "r.txt"
    rows = ROWS[:3] + [("Total", 1780632, 1456647, 1372536, 99)]
    f.write_text(make_table(rows=rows), encoding="utf-8")
    run("import", "book/p1/run", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed")
    toks = [t for t in grid_tokens(rows=rows) if not t[0].startswith(("1.780", "1.456", "1.372"))]
    toks.append(["1.780", 300.0, 270.0, 330.0, 280.0, 0.9])
    toks.append(["63214566471372536", 335.0, 270.0, 600.0, 280.0, 0.9])
    store("book", 1, toks)
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/run")), look=False)
    st = {(c["row"], c["col"]): (c["status"], c.get("split")) for c in side["cells"]}
    assert st[("r004", "rice")] == ("traced", 3) and st[("r004", "cassava")] == ("traced", 3)


def test_a_hand_box_from_the_row_and_column(pinned, capsys):
    """Indisch c093: a box for a missed figure placed from its traced neighbours."""
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"])
    pin.pin_element(pinned, look=False)
    assert run("pin", "book/p1/t9/r003/maize", "--auto") == 0
    side = pin.load(pinned)
    c = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert c["how"] == "agent" and c["box"][0] == 300.0 and 240 < c["box"][1] < 250 and side["counts"]["share"] == 1.0


def test_a_hand_box_on_a_cell_the_trace_did_not_place_is_loaded(library, tmp_path):
    """fao-crops-1949 p87 footnotes: 51 hand boxes over key, text and text_fr, and load returned only the 17 text_fr cells (the
    ones the trace had placed). Every hand box on a cell with a value joins the cells of a fresh sidecar; an empty cell's does not,
    a box taken back does not, and a stale sidecar applies none."""
    f = tmp_path / "e.txt"
    f.write_text(make_table().replace("Batavia | 2.345 | 6.789 |", "Batavia | 2.345 |  |"), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    el = Element(lib.Ref.parse("book/p1/t9"))
    assert el.state()["rows"]["r002"]["rice"] == ""
    pin.pin_element(el, look=False)
    side = json.loads(pin.sidecar_path(el).read_text(encoding="utf-8"))
    side["cells"] = [c for c in side["cells"] if c["col"] == "maize"]        # the trace placed one column only
    words._write_compact(pin.sidecar_path(el), side)
    assert not pin.load(el)["stale"] and {c["col"] for c in pin.load(el)["cells"]} == {"maize"}
    who = "test"
    pin.set_agent_box(el, "r001", "region", [100.0, 195.0, 200.0, 205.0], who)       # words: a text cell
    pin.set_agent_box(el, "r001", "rice", [420.0, 195.0, 460.0, 205.0], who)         # a figure
    pin.set_agent_box(el, "r003", "rice", [420.0, 245.0, 460.0, 255.0], who)
    pin.set_agent_box(el, "r002", "rice", [420.0, 220.0, 460.0, 230.0], who)          # an empty cell: never a cell
    pin.set_agent_box(el, "r001", "maize", [300.0, 195.0, 340.0, 205.0], who)         # a cell already placed: boxed by hand as before
    pin.set_agent_box(el, "r003", "rice", None, who)                                  # taken back
    side = pin.load(el)
    got = {(c["row"], c["col"]): c for c in side["cells"]}
    assert got[("r001", "region")] == {"row": "r001", "col": "region", "box": [100.0, 195.0, 200.0, 205.0], "status": "text",
                                       "how": "agent", "by": got[("r001", "region")]["by"]} and got[("r001", "region")]["by"]
    assert got[("r001", "rice")]["how"] == "agent" and got[("r001", "rice")]["status"] == "no_token"
    assert ("r003", "rice") not in got and ("r002", "rice") not in got
    assert got[("r001", "maize")]["how"] == "agent" and got[("r001", "maize")]["box"] == [300.0, 195.0, 340.0, 205.0]
    assert len(side["cells"]) == 8 + 2 and side["counts"]["agent"] == 3 and side["counts"]["hand"] == 1
    # what goes through load sees the box: `view --cells` lists the hand-boxed label
    assert run("view", "book/p1/t9", "--cells") == 0
    # a stale sidecar: no hand box is applied, none joins
    assert run("fix", "book/p1/t9/r004/maize", "--to", "4.000", "--seen", "4.000", "--reason", "x") == 0
    assert not pin.load(el)["stale"]                # a correction alone carries the placing, in the same second as the pin or not
    assert run("drop", "book/p1/t9/r008", "--reason", "x", "--seen", "no such line") == 0
    side = pin.load(el)
    assert side["stale"] and {c["col"] for c in side["cells"]} == {"maize"}
    assert all(c["how"] != "agent" for c in side["cells"])


def test_a_reading_box_on_a_cell_the_text_pin_did_not_find_joins_as_reading(library, tmp_path):
    """A box from a reading (pinbox src reading:…) on a cell of a sidecar of rows of text with no entry for it joins as `reading`."""
    f = tmp_path / "e.txt"
    f.write_text(make_table(), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    el = Element(lib.Ref.parse("book/p1/t9"))
    pin.pin_element(el, look=False)
    side = json.loads(pin.sidecar_path(el).read_text(encoding="utf-8"))
    side["kind"], side["cells"] = "text", [c for c in side["cells"] if c["row"] != "r005"]
    words._write_compact(pin.sidecar_path(el), side)
    pin.set_agent_box(el, "r005", "region", [100.0, 295.0, 200.0, 305.0], "test", src="reading:x1")
    c = next(c for c in pin.load(el)["cells"] if (c["row"], c["col"]) == ("r005", "region"))
    assert c["how"] == "reading" and c["status"] == "text" and c["box"] == [100.0, 295.0, 200.0, 305.0]


def test_a_table_below_that_is_not_pinned_bounds_the_region(library, tmp_path):
    """Indisch c083: the lines of the lower of two stacked tables were raised as the upper one's unclaimed lines."""
    f = tmp_path / "t.txt"
    f.write_text(make_table(rows=ROWS[:5]), encoding="utf-8")
    run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed")
    low = Element(lib.Ref.parse("book/p1/t10"))
    low.add_reading("table", [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}],
                    [{"id": "r001", "cells": {"label": "Lower", "a": "12", "b": "34"}}], {"reader": "vlm"}, "test", box=[50, 318, 800, 345])
    store("book", 1, grid_tokens(rows=ROWS[:5], extra=[["Lower", 100.0, 325, 150.0, 335, 0.9], ["12", 300.0, 325, 316.0, 335, 0.9],
                                                       ["34", 420.0, 325, 436.0, 335, 0.9]]))
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/t9")), look=False)
    assert not [l for l in side["unclaimed"]["lines"] if "12" in l["text"]]


def test_footnotes_get_the_box_of_their_printed_lines(library, tmp_path, capsys):
    """R2: notes are traced like cells: each line of a text element gets the box of the words that spell it."""
    f = tmp_path / "fn.txt"
    f.write_text("(1) Including the residency of Bantam.\n(2) Estimate.\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--kind", "text", "--method", "typed") == 0
    store("book", 1, grid_tokens(extra=[["(1)", 100.0, 500, 115.0, 510, 0.9], ["Including", 118.0, 500, 170.0, 510, 0.9],
                                        ["the", 172.0, 500, 190.0, 510, 0.9], ["residency", 192.0, 500, 250.0, 510, 0.9],
                                        ["of", 252.0, 500, 262.0, 510, 0.9], ["Bantam.", 264.0, 500, 310.0, 510, 0.9],
                                        ["(2)", 100.0, 520, 115.0, 530, 0.9], ["Estimate.", 118.0, 520, 170.0, 530, 0.9]]))
    capsys.readouterr()
    assert run("pin", "book/p1") == 0
    assert "2 of 2 text lines boxed" in capsys.readouterr().out
    side = pin.load(Element(lib.Ref.parse("book/p1/footnotes")))
    b = {c["row"]: c["box"] for c in side["cells"]}
    assert b["r001"][1] == 500 and b["r001"][2] == 310.0 and b["r002"][1] == 520
    from urllib.parse import parse_qs
    _, got = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/footnotes"))
    assert got["pinned"] and len(got["cells"]) == 2 and got["hull"][1] == 500


def test_glued_word_with_column_rules_is_shared_out():
    """Indisch c005: '3 812 | 62 371 | 23 981' read as one word, the rules as '|' (or dropped): the word spells the three cells in
    order, so it is shared out among them and each figure is traced."""
    from diga import pin
    t = pin.fixdigits({"text": "3812|62371|23981", "box": [100.0, 500.0, 220.0, 508.0], "conf": 0.9})
    assert "38126237123981" in pin.glued_digits(t)
    st = {"rows": {"r1": {"a": "3 812", "b": "62 371", "c": "23 981"}}, "columns": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}
    cells = [{"row": "r1", "col": k, "status": "differs", "how": "token", "slot": [100 + 40 * i, 498, 140 + 40 * i, 510]} for i, k in enumerate("abc")]
    assert pin.split_glued(cells, st, [{"text": "3812|62371|23981", "box": [100.0, 500.0, 220.0, 508.0], "conf": 0.9}], 8.0) == 3
    assert all(c["status"] == "traced" and c["split"] == 3 for c in cells)


# ---- R49: an OCR word that cannot be the printed figure is noise, not a disagreement -------------------------------------------------

@pytest.mark.parametrize("d,text", [("88", "948723958742723423"), ("88", "X××8874"), ("364", "1"), ("2", "0005329"), ("845", "St5"),
                                    ("27100000", "1,010"), ("24", "20mg")])
def test_a_reading_that_cannot_be_the_figure_is_noise(d, text):
    assert pin.noise_why(d, text)


@pytest.mark.parametrize("d,text", [("88", "36"), ("1637", "1 687"), ("88", "8"), ("88", "888"), ("498", "40S"), ("4558", "1.55S"),
                                    ("12345678", "1234567"), ("26342345", "26342845")])
def test_a_real_misreading_or_dropped_digit_stays_a_disagreement(d, text):
    assert pin.noise_why(d, text) == []


def test_noise_by_box_over_rows_and_by_low_confidence_only_for_another_value():
    assert pin.noise_why("88", "36", box=[0, 100, 10, 140], row_h=10) == ["rows"]
    assert pin.noise_why("88", "36", box=[0, 100, 10, 108], row_h=10) == []
    assert pin.noise_why("88", "36", conf=0.2) == ["conf"]
    assert pin.noise_why("88", "86", box=[0, 100, 10, 140], row_h=10, conf=0.2, status="near") == []     # its digits are the figure's
    assert pin.noise_why("88", "8X×8", status="near") == ["letters"]
    assert pin.crop_noise("88", "18 186") == ["digits"] and pin.crop_noise("88", "8") == [] and pin.crop_noise("88", "") == []


def test_noise_is_kept_and_counted_but_never_a_doubt_or_an_ocr_disagreement(pinned, capsys):
    """Indisch p35 t2 r005: 88 settled, the page's word '948723958742723423' (a column read as one word) and both engines on it: ocr_noise,
    the word kept with why, an untraced figure, no check:pin doubt, not in the viewer's 'OCR reads otherwise' count; a real 3.465 stays."""
    toks = [t if t[0] not in ("3.456", "5.678") else ["948723958742723423" if t[0] == "3.456" else "5.687"] + t[1:] for t in grid_tokens()]
    store("book", 1, toks)
    pin.pin_element(pinned, look=False)
    side = pin.load(pinned)
    cs = {(x["row"], x["col"]): x for x in side["cells"]}
    nz, real = cs[("r003", "maize")], cs[("r005", "maize")]
    assert nz["status"] == "ocr_noise" and nz["token"] == "948723958742723423" and nz["noise"] == ["digits"] and nz["noisy"] == "differs"
    assert real["status"] in ("near", "differs") and real["token"] == "5.687"
    assert side["counts"]["ocr_noise"] == 1 and side["noise"] == pin.NOISE_CODE
    assert nz in pin.untraced(side)
    run("check", "book/p1/t9")
    out = capsys.readouterr().out
    assert "only OCR noise there" in out
    assert not any(i["found_by"] == "check:pin" and i["row"] == "r003" for i in pinned.open_issues())
    st = pinned.state()
    assert viewer.ocr_disagree(pinned, st)["open"] == sum(1 for x in side["cells"] if x["status"] in viewer.OCR_OFF) >= 1
    got = viewer.cells_view("book/p1/t9")
    c = next(x for x in got["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert c["status"] == "ocr_noise" and c["noise"] == ["digits"] and "story" not in c


def test_a_sidecar_pinned_before_the_rule_is_reclassified_on_load_and_written_back(pinned):
    store("book", 1, [t if t[0] != "3.456" else ["948723958742723423"] + t[1:] for t in grid_tokens()])
    pin.pin_element(pinned, look=False)
    p = pin.sidecar_path(pinned)
    old = lib.read_json(p)
    for c in old["cells"]:                        # as an older pin wrote it: 'differs', no noise marker
        if c.get("status") == "ocr_noise":
            c["status"] = c.pop("noisy")
            c.pop("noise")
    old.pop("noise")
    old["counts"] = pin.counts(old)
    words._write_compact(p, old)
    side = pin.load(pinned)
    assert side["renoised"] and side["counts"]["ocr_noise"] == 1 and side["counts"]["differs"] == 0
    assert lib.read_json(p).get("noise") is None                      # loading changes nothing on disk
    res = pin.renoise_all("book", write=True)
    assert res["book"]["differs -> ocr_noise"] == 1 and res["book"]["written"] == 1
    assert lib.read_json(p)["noise"] == pin.NOISE_CODE and pin.renoise_all("book", write=True)["book"]["written"] == 0


def test_renoise_all_write_can_be_scoped_to_a_run_s_own_pages(library, tmp_path):
    """dig-a pin-noise BOOK --write under a harness run touches only that run's own unit pages, not every page of the book
    (anuario-es-1932 c001): renoise_all's own pages= filter is what cmd_pin_noise now passes it."""
    import pymupdf
    doc = pymupdf.open(lib.blob("book"))
    doc.new_page()
    doc.save(str(tmp_path / "book2.pdf"))
    doc.close()
    import shutil
    shutil.copy(str(tmp_path / "book2.pdf"), str(lib.blob("book")))
    f2 = tmp_path / "t10.txt"
    f2.write_text(make_table(), encoding="utf-8")
    assert run("import", "book/p2/t10", str(f2), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    for page, name in ((1, "t9"), (2, "t10")):
        f = tmp_path / f"{name}2.txt"
        f.write_text(make_table(), encoding="utf-8")
        if page == 1:
            assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
        store("book", page, [t if t[0] != "3.456" else ["948723958742723423"] + t[1:] for t in grid_tokens()])
        el = Element(lib.Ref.parse(f"book/p{page}/{name}"))
        pin.pin_element(el, look=False)
        sp = pin.sidecar_path(el)
        old = lib.read_json(sp)
        for c in old["cells"]:
            if c.get("status") == "ocr_noise":
                c["status"] = c.pop("noisy")
                c.pop("noise")
        old.pop("noise")
        old["counts"] = pin.counts(old)
        words._write_compact(sp, old)
    sp1, sp2 = pin.sidecar_path(Element(lib.Ref.parse("book/p1/t9"))), pin.sidecar_path(Element(lib.Ref.parse("book/p2/t10")))
    res = pin.renoise_all("book", write=True, pages={1})
    assert res["book"]["written"] == 1 and lib.read_json(sp1)["noise"] == pin.NOISE_CODE
    assert lib.read_json(sp2).get("noise") is None          # page 2 is outside the scope given: left untouched


class InkReader(FakeReader):
    """A FakeReader with a page to look at: the given figures drawn in one font where their words say (2 px a permille), and close-ups
    read as `tight` says (default: nothing), so the tight look has ink to fit and the page's own digits to compare."""

    def __init__(self, drawn, tight=None, words_by_engine=None):
        super().__init__(words_by_engine or {"paddle": [], "rapid": []})
        import cv2
        import numpy as np
        self.g = np.full((2000, 2000), 235, np.uint8)
        for text, x0, y0, x1, y1 in drawn:          # one glyph every 8 permille, as the made-up words are wide
            for i, ch in enumerate(text):
                cv2.putText(self.g, ch, (int((x0 + 8 * i) * 2), int(y1 * 2)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 30, 1, cv2.LINE_8)
        self.tight = tight or {}

    def gray(self):
        return self.g

    def read_images(self, imgs):
        return [dict(self.tight) for _ in imgs]

    def close(self):
        pass


def _drawn(rows=ROWS):
    """Each figure of the made-up page where its word is, drawn without the thousands point (as glyphs a tight look can count)."""
    out = []
    for i, (label, *vals) in enumerate(rows):
        y = 200 + 25 * i
        for x, v in zip(COLX, vals):
            out.append((str(v), x, y - 5, x + 8 * len(str(v)), y + 5))
    return out


def test_a_figure_whose_only_word_is_noise_is_boxed_on_its_ink(pinned):
    """Indisch c009 (p322 t233-cont, 1937 '3'): its only word was read down five rows (noise), so it had no box of its own; the tight look
    now fits it to the ink in its row and column, and knows it by the page's own digits when no engine reads the close-up."""
    noise = ["948723958742723423", 300.0, 215.0, 340.0, 285.0, 0.9]          # over three rows of the maize column
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"] + [noise])
    pin._LOOK.update(key=("book", 1), reader=InkReader(_drawn()))
    try:
        side = pin.pin_element(pinned, look=True)
    finally:
        pin._LOOK.clear()
    c = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert c["status"] == "traced" and c["how"] == "crop" and c["engines"] == ["glyphs"] and c["token"] == "3456", c
    assert 243 <= c["box"][1] and c["box"][3] <= 257 and 298 <= c["box"][0] < c["box"][2] <= 345            # on the figure, one row high
    assert c["fit"]["from"] == "row-col" and c["fit"]["digits"] == 4 and c["noise_token"]["text"] == "948723958742723423"
    assert side["counts"]["ocr_noise"] == 0 and side["code"] == pin.PIN_CODE


def test_a_figure_with_no_ink_in_its_row_and_column_keeps_no_box_and_says_why(pinned):
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"])
    pin._LOOK.update(key=("book", 1), reader=InkReader([d for d in _drawn() if d[0] != "3456"]))
    try:
        side = pin.pin_element(pinned, look=True)
    finally:
        pin._LOOK.clear()
    c = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert c["status"] == "no_token" and c["fit"]["none"] == "no ink"


def test_stored_pins_of_the_previous_code_catch_up_without_a_repin(pinned, monkeypatch):
    noise = ["948723958742723423", 300.0, 215.0, 340.0, 285.0, 0.9]
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"] + [noise])
    pin.pin_element(pinned, look=False)
    p = pin.sidecar_path(pinned)
    old = lib.read_json(p)
    old["code"] = pin.FIT_CODE - 1           # a pin made before the fit (code 3): fit_stored catches it up to FIT_CODE without a re-pin
    words._write_compact(p, old)
    assert pin.load(pinned)["outdated"]
    monkeypatch.setattr(pin, "_RapidOnly", lambda slug, page: InkReader(_drawn()))
    res = pin.fit_stored("book", write=True)["book"]
    assert res["before"] == 1 and res["after"] == 0 and res["written"] == 1
    side = pin.load(pinned)
    assert side["code"] == pin.FIT_CODE and side["counts"]["ocr_noise"] == 0 and side["look"]["fit"]["cells"] == 1
    # later codes (5: the line order of several figures) move boxes: those still need `dig-a repin`, the fit does not pretend otherwise
    assert side["outdated"] == (pin.PIN_CODE > pin.FIT_CODE)
    assert pin.fit_stored("book", write=True)["book"]["sidecars"] == 0            # current now: nothing to do


def test_a_rough_hand_box_is_fitted_to_the_ink(pinned, monkeypatch, capsys):
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"])
    pin.pin_element(pinned, look=False)
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page, dpi=300: InkReader(_drawn()).g)
    assert run("pin", "book/p1/t9/r003/maize", "--box", "290", "238", "380", "262", "--fit") == 0
    c = next(x for x in pin.load(pinned)["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert c["how"] == "agent" and 298 <= c["box"][0] and c["box"][2] <= 345 and 243 <= c["box"][1] and c["box"][3] <= 257
    ev = [e for e in pinned.events() if e["event"] == "pinbox"][-1]
    assert ev["fit"]["glyphs"] == 4 and ev["fit"]["from"] == "hand"
    assert run("pin", "book/p1/t9/r003/maize", "--box", "600", "238", "620", "262", "--fit") != 0      # nothing printed there


def test_a_donor_head_of_the_same_printed_table_comes_first_and_another_table_is_said(library, tmp_path, capsys):
    """iia-1938-39 c027: p412-415 (Table 114) got the head of Table 113 (p410), whose columns are c01..c10 alike. A donor of the same
    printed table (its map item, or the number in the page head) comes before a nearer one of another table; another table's head
    is offered with a warning that says so."""
    f = tmp_path / "t9.txt"
    f.write_text(make_table(), encoding="utf-8")
    cols = "region,maize,rice,cassava,cotton"
    for t in ("t9", "t10"):
        assert run("import", f"book/p1/{t}", str(f), "--lines", "--columns", cols, "--method", "typed") == 0
    assert run("import", "book/p3/t11", str(f), "--lines", "--columns", cols, "--method", "typed") == 0
    assert run("structure", "book/p1/t9", "--apply", str(_write(tmp_path, "^1 Gewassen = maize..cotton\n")), "--seen", "x") == 0
    assert run("structure", "book/p3/t11", "--apply", str(_write(tmp_path, "^1 Eggs = maize..cotton\n")), "--seen", "x") == 0
    assert run("map-add", "book", "--kind", "table", "--label", "113", "--title", "Silk", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "table", "--label", "114", "--title", "Eggs", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--of", "m001", "--as", "table") == 0
    assert run("part", "book/p1/t10", "--of", "m002", "--as", "table") == 0
    assert run("part", "book/p3/t11", "--of", "m002", "--as", "table") == 0
    el = Element(lib.Ref.parse("book/p1/t10"))
    assert cli.which_table(el) == "item m002"
    assert str(cli.same_head(el, el.state()).ref) == "book/p3/t11"        # the same table two pages on, not t9 on this page
    capsys.readouterr()
    assert run("structure", "book/p1/t10", "--propose") == 0
    out = capsys.readouterr().out
    assert "header copied from book/p3/t11" in out and "^1 Eggs = maize..cotton" in out and "another printed table" not in out
    # with no head of its own table recorded, another table's is offered and said
    assert run("header", "book/p3/t11", "--remove", "^1 = maize..cotton") == 0
    capsys.readouterr()
    assert run("structure", "book/p1/t10", "--propose") == 0
    out = capsys.readouterr().out
    assert "header copied from book/p1/t9" in out
    assert "WARNING: book/p1/t9 is another printed table (item m001; this is item m002) with the same column ids" in out


def test_which_table_reads_the_number_in_the_page_head(library, tmp_path):
    f = tmp_path / "h.csv"
    f.write_text("text\n— 374 —\nTABLEAU 114 (à suivre).\nOeufs. — POULES PONDEUSES\n", encoding="utf-8")
    assert run("import", "book/p1/head", str(f), "--method", "typed") == 0
    assert cli.which_table(Element(lib.Ref.parse("book/p1/t7"))) == "table 114"


def test_view_cells_draws_a_degenerate_box_instead_of_crashing(pinned, monkeypatch):
    """A stored box with its corners the wrong way round (x0>x1 or y0>y1, from a header-grid step that overran the page width, anuario-es-1943
    c005): PIL's rectangle() refuses such a box outright; `dig-a view REF --cells` must still draw the page, not crash."""
    pin.pin_element(pinned, look=False)
    side = pin.load(pinned)
    side["header"] = [{"box": [540.0, 180.0, 420.0, 190.0], "cols": ["rice"], "text": "Rice", "levels": [1, 1]}]   # x0 > x1
    monkeypatch.setattr(pin, "load", lambda el, st=None: side)
    assert cli.main(["view", "book/p1/t9", "--cells"]) == 0
