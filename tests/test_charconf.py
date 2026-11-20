"""R113: where a reader could not make out a character. Token lists are PaddleOCR-VL 1.6's own (token, p, alternatives), read on the
crops of real cells of the library (alternatives under 0.5% left out)."""
import json

from diga import charconf, lib, pin
from diga.element import Element
from test_folio import library, run  # noqa: F401  (the fixture)

# censo-ejidal-mx-1935 p110 t01 r002/l: printed 1 945 139, stored 1 945 159 by the first reading; PaddleOCR-VL also wrote 5 but weighed 3
CENSO = [["1", 0.9996, []], [" ", 0.878, [["9", 0.1188]]], ["9", 0.9998, []], ["4", 0.9991, []], ["5", 0.9968, []], [" ", 0.9995, []],
         ["1", 1.0, []], ["5", 0.8343, [["3", 0.1643]]], ["9", 1.0, []]]
# anuario-es-1908: printed 2.111 748, read right; the model only hesitated over the gap (7 = the next digit without the gap)
ANUARIO = [["2", 1.0, []], [".", 0.9989, []], ["1", 0.9933, [[" ", 0.0067]]], ["1", 0.9998, []], ["1", 0.9999, []],
           [" ", 0.5263, [["7", 0.4644]]], ["7", 1.0, []], ["4", 0.9997, []], ["8", 1.0, []]]
# mappas-brasil-1841-42 p190 r027/qty: printed 79, stored 70 by the first reading; the model wrote 0, weighed 9
MAPPAS = [["7", 0.9992, []], ["0", 0.8931, [["9", 0.1067]]], [".", 0.4542, [["</s>", 0.2932], [" .", 0.2145], [",", 0.0057]]]]
# tabgencom-fr-1928-p1: printed 12.060, the model wrote 12.960, weighed G and 0 for the 6
TABGEN = [["1", 0.999, []], ["2", 1.0, []], [".", 0.9956, []], ["9", 0.9221, [["0", 0.0757]]],
          ["6", 0.7163, [["G", 0.1701], ["0", 0.0666], ["GO", 0.0149], ["9", 0.0085]]], ["0", 0.9994, []]]


def test_the_digit_the_model_doubted_is_named_with_what_else_it_could_be():
    pl = charconf.places(CENSO)
    assert len(pl) == 1 and pl[0]["digit"] == 6 and pl[0]["char"] == "5" and pl[0]["alts"] == [("3", 0.1643)]
    assert charconf.say("1 945 159", pl) == "PaddleOCR-VL read '1 945 159': the 6th digit 5 at 83%, 3 at 16%"
    pl = charconf.places(MAPPAS)
    assert [p["digit"] for p in pl] == [2]           # the point after it is a mark, not a digit: no doubt of the figure
    assert charconf.say("70.", pl) == "PaddleOCR-VL read '70.': the last digit 0 at 89%, 9 at 11%"


def test_a_thousands_gap_is_no_doubt_of_the_figure():
    # most of the model's hesitation on right cells: write the gap or not; either way the digits are 2111748
    assert charconf.places(ANUARIO) == []
    assert charconf.places(ANUARIO, at_least=0.001) == []
    # the space before 9 in censo weighed '9' = the next digit: a gap, not a doubt
    assert all(p["char"] != " " for p in charconf.places(CENSO, at_least=0.01))


def test_a_letter_for_a_digit_counts_and_the_threshold_holds():
    pl = charconf.places(TABGEN)
    assert [p["digit"] for p in pl] == [4] and round(pl[0]["doubt"], 2) == 0.26       # G, 0, GO, 9 all change the figure
    assert charconf.places(TABGEN, at_least=0.3) == []
    assert "the 4th digit 6 at 72%, 'G' at 17%, 0 at 7%" in charconf.say("12.960", pl)
    assert [p["digit"] for p in charconf.places(TABGEN, at_least=0.07)] == [4, 3]      # least sure first


def test_ending_the_figure_early_is_said_as_nothing_more():
    toks = [["4", 0.99, []], ["0", 0.99, []], ["2", 0.99, []], ["1", 0.75, [["</s>", 0.24]]]]
    assert charconf.say("4021", charconf.places(toks)) == "PaddleOCR-VL read '4021': the last digit 1 at 75%, nothing more at 24%"


def test_the_page_ocr_word_counts_only_when_unsure():
    assert charconf.word_says({"token": "79", "conf": 0.87, "engines": ["paddle", "rapid"]}) is None          # default: under 0.80
    assert charconf.word_says({"token": "79", "conf": 0.87, "engines": ["paddle", "rapid"]}, below=0.9) == \
        "the page OCR (paddle/rapid) read '79' at 87%"
    assert charconf.word_says({"token": None, "conf": None}) is None


def test_unsure_command_lists_the_doubted_cells_and_writes_nothing(library, monkeypatch, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    boxes = {("r001", "maize"): 0.99, ("r002", "maize"): 0.71, ("r003", "maize"): 0.99}
    side = {"stale": False, "cells": [{"row": r, "col": c, "box": [100, 100 + 20 * i, 140, 112 + 20 * i], "token": st["rows"][r][c],
                                       "conf": conf, "engines": ["paddle"]} for i, ((r, c), conf) in enumerate(boxes.items())]}
    monkeypatch.setattr(pin, "load", lambda el_, st_=None: json.loads(json.dumps(side)))
    sure = [["1", 0.999, []], ["2", 0.999, []], ["0", 0.999, []]]
    asked = []

    def fake_read(slug, page, crops, say=None):
        asked.extend(crops)
        return [{"text": "120", "tokens": sure}, {"text": "260", "tokens": [["2", 0.99, []], ["6", 0.55, [["0", 0.44]]], ["0", 0.99, []]]},
                {"text": "320", "tokens": sure}]
    monkeypatch.setattr(charconf, "read", fake_read)
    monkeypatch.setattr(charconf, "missing", lambda: None)
    v = el.state()["version"]
    assert run("unsure", "book/p1/t7") == 0
    out = capsys.readouterr().out
    assert "UNSURE book/p1/t7/r002/maize  stored '260'" in out
    assert "PaddleOCR-VL read '260': the second digit 6 at 55%, 0 at 44%" in out
    assert "the page OCR (paddle) read '260' at 71%" in out
    assert "r001" not in out and "1 of 3 cells with a box" in out
    assert len(asked) == 3 and all(c[1] < b[1] for c, b in zip(asked, [x["box"] for x in side["cells"]]))     # crops round the boxes
    assert el.state()["version"] == v                                                                       # nothing written
    assert run("unsure", "book/p1/t7/r003/maize", "--words-only") == 0
    assert "0 of 1 cells" in capsys.readouterr().out


def test_the_code_for_a_doubt_from_it_exists():
    from diga import reasons
    assert reasons.parse("why", "reader-unsure") == ["reader-unsure"]
