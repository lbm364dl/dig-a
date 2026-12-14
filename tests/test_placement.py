"""Placement is a unit's outcome, not a global algorithm: every non-empty cell is boxed on the page (however the agent got there) or said
why not, and the agent looked at the boxes. `pin --from-file`, `pin --reviewed`, harness.toml [done] placed = true."""
import json

import pytest

from diga import cli, harness as H, lib, pin
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture)

PLACED = """
[book]
slug = "book"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
coverage_no_unheld_lines = false
placed = true
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t7"
title = "Table 7"
pages = [1]
"""


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of the unit's placement"])


def test_a_unit_is_done_only_when_its_cells_are_placed_and_looked_at(book, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))           # the page's character, as the OCR words would give it
    H.path("book").write_text(PLACED, encoding="utf-8")
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    assert len(cells) == 4                                  # Bantam 120, Batavia 200: labels and figures

    report = tmp_path / "report.md"
    report.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    assert "cells with neither a box nor a reason" in capsys.readouterr().err

    # the agent's own result, from whatever it did: three boxes and one cell it could not place, with the reason
    boxes = [{"row": r, "col": c, "box": [100 + 60 * i, 200, 160 + 60 * i, 215], "how": "my script over the word boxes"}
             for i, (r, c) in enumerate(cells[:3])]
    boxes.append({"row": cells[3][0], "col": cells[3][1], "box": None, "why": "the figure is under a stain on the scan"})
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps(boxes), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert "3 boxes recorded" in capsys.readouterr().out
    pl = pin.placement(el)
    assert pl["boxed"] == 3 and pl["unplaced"] == 1 and not pl["missing"] and not pl["reviewed"]

    # placed, but nobody looked: refused
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 1
    assert "nobody looked at its boxes" in capsys.readouterr().err
    # a review without looking is refused: the boxes must have been drawn on the scan since their last change
    assert run("pin", "book/p1/t7", "--reviewed", "looked") == 1
    assert "were not drawn on the scan" in capsys.readouterr().err
    assert run("view", "book/p1/t7", "--cells") == 0
    assert run("pin", "book/p1/t7", "--reviewed", "looked at the four cells on the page: boxes on their figures") == 0
    assert pin.placement(el)["reviewed"]
    assert run("harness", "done", "book", "t7", "--report", str(report)) == 0

    # a box changed after the review needs another look
    f.write_text(json.dumps([{"row": cells[0][0], "col": cells[0][1], "box": [10, 10, 30, 20]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert not pin.placement(el)["reviewed"]


def test_bad_boxes_and_reasonless_cells_are_refused(book, tmp_path, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    r, c = next((r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v)
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps([{"row": r, "col": c, "box": [50, 10, 20, 30]}, {"row": r, "col": c, "box": None},
                             {"row": "r999", "col": c, "box": [1, 1, 2, 2]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    out = capsys.readouterr().out
    assert "0 boxes recorded" in out and "refused 3" in out
    assert run("pin", "book/p1/t7", "--reviewed", "x") == 1                       # cells with neither: no review yet
    assert "neither a box nor a reason" in capsys.readouterr().err


def test_a_malformed_entry_in_a_file_of_boxes_is_named_and_the_others_still_go_through(book, tmp_path, capsys):
    """c012 (fao-crops-1949): a dict key without '/' raised a bare IndexError, a list item that is not an object an AttributeError, and
    nothing was recorded. Every entry is checked first; the bad ones are named by index or key with what is expected."""
    el = Element(Ref.parse("book/p1/t7"))
    rows = el.state()["rows"]
    r, c = next((r, c) for r, cs in rows.items() for c, v in cs.items() if v)
    f = tmp_path / "b.json"
    f.write_text(json.dumps({f"{r}/{c}": [100, 100, 160, 113], "nokey": [1, 1, 2, 2]}), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    out = capsys.readouterr().out
    assert "1 boxes recorded" in out and "refused 1: #1 key 'nokey': expected a ROW/COL key" in out
    assert pin.agent_boxes(el, el.state())[(r, c)]["box"] == [100, 100, 160, 113]

    f.write_text(json.dumps([[100, 100, 160, 113], "r001/c01", {"row": r, "col": c, "box": [100, 100, 161, 113]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f), "--fit") == 0
    out = capsys.readouterr().out
    assert "1 boxes recorded" in out and "refused 2" in out
    assert "#0 list [100, 100, 160, 113]: expected an object with row, col, box|boxes|why|figures" in out and "#1 str" in out

    f.write_text(json.dumps([{"row": "r999", "col": c, "box": [1, 1, 2, 2]}, {"row": r, "col": "nocol", "box": None, "why": "x"},
                             {"row": r, "col": c}, {"row": r, "col": c, "box": [100, 100, 162, 113]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    out = capsys.readouterr().out
    assert "1 boxes recorded, 0 cells said unplaced" in out and "refused 3" in out
    assert f"#0 r999/{c}: no row r999" in out and f"#1 {r}/nocol: row {r} has no column nocol" in out and "#2 " in out
    assert pin.agent_boxes(el, el.state())[(r, c)]["box"] == [100, 100, 162, 113]

    f.write_text("42", encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 1
    assert "a JSON list of entries" in capsys.readouterr().err


def test_a_well_formed_file_of_boxes_records_what_it_did(book, tmp_path, capsys):
    """The entry check changes nothing for a well-formed file: the same events as before, in the same order."""
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": cells[0][0], "col": cells[0][1], "box": [100, 200, 160, 215], "how": "script"},
                             {"row": cells[1][0], "col": cells[1][1], "boxes": [[100, 220, 130, 230], [140, 220, 170, 230]]},
                             {"row": cells[2][0], "col": cells[2][1], "box": None, "why": "under a stain"}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    out = capsys.readouterr().out
    assert "2 boxes recorded, 1 cells said unplaced with a reason" in out and "refused" not in out
    ev = [{k: e.get(k) for k in ("event", "row", "col", "box", "note", "parts", "why", "src")} for e in el.events()
          if e["event"] in ("pinbox", "pinunplaced")]
    assert ev == [{"event": "pinbox", "row": cells[0][0], "col": cells[0][1], "box": [100.0, 200.0, 160.0, 215.0], "note": "script",
                   "parts": None, "why": None, "src": "agent-file"},
                  {"event": "pinbox", "row": cells[1][0], "col": cells[1][1], "box": [100.0, 220.0, 170.0, 230.0], "note": None,
                   "parts": [[100.0, 220.0, 130.0, 230.0], [140.0, 220.0, 170.0, 230.0]], "why": None, "src": "agent-file"},
                  {"event": "pinunplaced", "row": cells[2][0], "col": cells[2][1], "box": None, "note": None, "parts": None,
                   "why": "under a stain", "src": None}]


def test_the_brief_gives_the_method_as_a_default_and_placement_as_the_agents_work(book):
    H.path("book").write_text(PLACED, encoding="utf-8")
    h = H.load("book")
    b = H.brief("book", next(u for u in h["unit"] if u["id"] == "t7"), h)
    assert "a default that worked on earlier pages, not a rule" in b
    assert "--from-file" in b and "--reviewed" in b and "do not change dig-a for it" in b


def test_a_box_far_too_small_for_its_text_is_suspect_until_fixed_or_confirmed(book, tmp_path, monkeypatch, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))          # the page's character: 8 x 12 permille
    r, c = next((r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if len(str(v)) >= 4)   # 'Bantam', 'Batavia'
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": r, "col": c, "box": [100, 100, 104, 104]}]), encoding="utf-8")       # a corner of the word
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert any(x.startswith(f"{r}/{c}") for x in pin.placement(el)["suspect"])
    # the refusal names the boxes as not fitting their text (a box far too large was called 'far too small' too: Mappas c040)
    pl = {**pin.placement(el), "missing": [], "pictures_off": [], "pictures_missing": [], "viewed": True, "measured": True,
          "suspect": ["r001/label (40 characters in 9 times the area they need, 15 lines high)"]}
    real = pin.placement
    monkeypatch.setattr(pin, "placement", lambda e: pl)
    with pytest.raises(lib.DigaError, match="boxes that do not fit their text"):
        pin.review_placement(el, "looked at the boxes on the page", "agent")
    monkeypatch.setattr(pin, "placement", real)
    f.write_text(json.dumps([{"row": r, "col": c, "box": [100, 100, 160, 113]}]), encoding="utf-8")       # the whole word
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert not pin.placement(el)["suspect"]
    f.write_text(json.dumps([{"row": r, "col": c, "box": [100, 100, 104, 104], "confirmed": "printed tiny in a margin"}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert not pin.placement(el)["suspect"]


def test_boxes_from_a_file_can_be_seen_and_counted_before_any_pin(book, tmp_path, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    r, c = next((r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v)
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": r, "col": c, "box": [100, 100, 160, 113]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    capsys.readouterr()
    assert run("pin", "book/p1/t7", "--status") == 0
    assert "placement: 1 boxed" in capsys.readouterr().out
    assert run("view", "book/p1/t7", "--cells") == 0 and pin.placement(el)["viewed"]


def test_a_text_printed_in_pieces_is_placed_piece_by_piece(book, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    el = Element(Ref.parse("book/p1/t7"))
    r, c = next((r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if len(str(v)) >= 6)
    f = tmp_path / "b.json"
    # the end of the text goes on at the top of the next column: two pieces, each small, together the size the text needs
    f.write_text(json.dumps([{"row": r, "col": c, "boxes": [[440, 900, 470, 913], [520, 80, 560, 93]]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    h = pin.agent_boxes(el, el.state())[(r, c)]
    assert h["parts"] == [[440, 900, 470, 913], [520, 80, 560, 93]] and h["box"] == [440, 80, 560, 913]
    assert not pin.placement(el)["suspect"]


def test_the_size_rule_on_the_real_page_and_its_limits():
    """字源 pdf 1106 e1 (R58: the real case; only character counts and boxes, no text of the book). The page's character is 14.66 x 11.6
    permille. Round 1 boxed the headword on a corner of it and the pronunciation line on its pinyin only; round 2 boxed them whole."""
    cs = (14.66, 11.6)
    assert pin.too_small(1, [[103.2, 365.4, 104.6, 366.9]], cs) is not None            # a corner of the headword (one character)
    assert pin.too_small(17, [[130.4, 370.1, 143.0, 377.9]], cs) is not None           # one word of the pronunciation line
    assert pin.too_small(17, [[127.0, 369.0, 461.0, 395.0]], cs) is None              # the whole line
    assert pin.too_small(2, [[300, 300, 315, 306]], cs) is None                        # a footnote mark "4)" at half size: two half characters
    assert pin.text_chars("Horses . . . . . . . . . .") == 6                           # dot leaders are not characters to hold


def test_a_text_in_pieces_reaches_the_scan_as_its_pieces(book, tmp_path, monkeypatch):
    """The scan draws a cell's `boxes` as one outline (a paragraph round a figure keeps its notch): the cells API sends them, also for
    an element whose boxes were only recorded from a file (never pinned)."""
    from diga import viewer
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    el = Element(Ref.parse("book/p1/t7"))
    assert pin.load(el) is None                                          # never pinned: only the agent's boxes
    r, c = next((r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if len(str(v)) >= 6)
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": r, "col": c, "boxes": [[100, 400, 900, 412], [100, 414, 500, 426]]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    v = viewer.cells_view("book/p1/t7")
    assert v["pinned"]
    cell = next(x for x in v["cells"] if (x["row"], x["col"]) == (r, c))
    assert cell["box"] == [100, 400, 900, 426] and cell["boxes"] == [[100, 400, 900, 412], [100, 414, 500, 426]]


def test_a_line_box_reaches_the_marks_the_ocr_left_out_and_no_further():
    """Crockett pdf 69: RapidOCR dropped a leading italic 'x' and the '=' before formulae, so word-matched line boxes stopped short.
    The line is carried over its own ink across word-sized gaps, never across a column gutter, into another row's words or a figure."""
    import numpy as np
    from diga import lines as L
    g = np.full((1000, 1000), 255, dtype=np.uint8)          # a page 1000 px wide: 1 px = 1 permille
    def ink(x0, x1, y0=100, y1=112):
        g[y0:y1, x0:x1] = 0
    ink(84, 92)          # the 'x' the OCR missed, a word space before the matched words
    ink(100, 400)        # the matched words
    ink(408, 414)        # ', x' after them
    ink(520, 600)        # the next column, across a gutter
    box, added = L.ink_extend(g, [100, 100, 400, 112], 12, None, [])
    assert box[0] == 84 and box[2] == 414 and added[0] == 16 and added[1] == 14
    box, _ = L.ink_extend(g, [100, 100, 400, 112], 12, None, [[400, 95, 450, 115]])     # another row's words right after
    assert box[2] == 400
    box, _ = L.ink_extend(g, [100, 100, 400, 112], 12, [95, 0, 1000, 1000], [])        # bounded by the block's region
    assert box[0] >= 95


def test_a_picture_inside_a_text_is_kept_as_a_picture_with_its_box(book, tmp_path, monkeypatch, capsys):
    """A drawn character form or symbol printed among the text is ▣ where it stands, with its own box; never a look-alike character."""
    from diga import viewer, readers
    from diga.element import Element as E
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    f = tmp_path / "t.txt"
    f.write_text("text\nthe form ▣ and the seal ▣ are drawn\n", encoding="utf-8")
    assert run("import", "book/p1/x1", str(f), "--kind", "text", "--method", "typed") == 0
    el = E(Ref.parse("book/p1/x1"))
    r = next(iter(el.state()["rows"]))
    b = tmp_path / "b.json"
    b.write_text(json.dumps([{"row": r, "col": "text", "box": [100, 100, 600, 113]}]), encoding="utf-8")
    assert run("pin", "book/p1/x1", "--from-file", str(b)) == 0
    assert pin.placement(el)["pictures_missing"]                                     # two ▣ in the text, no box for them
    b.write_text(json.dumps([{"row": r, "col": "text", "figures": [[200, 100, 212, 113]]}]), encoding="utf-8")
    assert run("pin", "book/p1/x1", "--from-file", str(b)) == 0
    assert "holds 2 pictures" in capsys.readouterr().out                             # one box for two pictures: refused
    b.write_text(json.dumps([{"row": r, "col": "text", "figures": [[200, 100, 212, 113], [400, 100, 412, 113]]}]), encoding="utf-8")
    assert run("pin", "book/p1/x1", "--from-file", str(b)) == 0
    pl = pin.placement(el)
    assert not pl["pictures_missing"] and pl["boxed"] == 1
    got = viewer.element_view("book/p1/x1")["pictures"][r]["text"]
    assert [g["box"] for g in got] == [[200, 100, 212, 113], [400, 100, 412, 113]] and [g["id"] for g in got] == ["p0001-1", "p0001-2"]
    assert "never write a look-alike character" in readers.RULES and "▣" in readers.RULES


def test_a_picture_keeps_its_id_when_the_text_around_it_changes(book, tmp_path, monkeypatch):
    """R62: ids are stable. A ▣ added before a picture does not move its id to another ▣: the record finds its place by its context."""
    from diga import pictures as PX
    from diga.element import Element as E
    monkeypatch.setattr(PX, "crop_sha", lambda slug, page, box: "same")
    f = tmp_path / "t.txt"
    f.write_text("text\nthe form ▣ and the seal ▣ are drawn\n", encoding="utf-8")
    assert run("import", "book/p1/x2", str(f), "--kind", "text", "--method", "typed") == 0
    el = E(Ref.parse("book/p1/x2"))
    r = next(iter(el.state()["rows"]))
    recs = pin.set_pictures(el, r, "text", [{"box": [200, 100, 212, 113], "shows": "a drawn form"},
                                            {"box": [400, 100, 412, 113], "corresponds": "f1/r004"}], "test")
    seal = recs[1]["id"]
    # a correction adds a picture at the start of the text: the seal keeps its id, the new ▣ has none yet
    assert run("fix", f"book/p1/x2/{r}/text", "--to", "▣ the form ▣ and the seal ▣ are drawn",
               "--seen", "a small drawing before 'the form'", "--reason", "missed at first") == 0
    idx = PX.index(el)
    slots = idx[(r, "text")]
    assert slots[0] is None and slots[2]["id"] == seal and slots[2]["corresponds"] == "f1/r004"
    assert PX.missing(el) and "2 of 3 pictures" in PX.missing(el)[0]
    assert run("pictures", "book", "--check") == 1                      # the new ▣ has no id yet: said


def test_a_picture_box_is_judged_at_its_edges():
    """A picture's box cuts its ink (a stroke crosses an edge) or takes in a neighbour's (ink set apart by a gap near an edge); a box
    round its glyph, with neighbours close by as in dense text, is fine. Seen on 字源: 24 of 179 boxes, all checked ones really off."""
    import numpy as np
    from diga import pictures as PX
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    g[100:130, 100:130] = 0                     # the glyph
    g[100:130, 135:160] = 0                     # the next character, a small gap away (dense text)
    g[100:130, 85:97] = 0                       # the previous character's last stroke
    assert PX.ink_fit(g, [99, 98, 131, 132]) == (None, [])                              # round the glyph: fine
    why, where = PX.ink_fit(g, [99, 98, 120, 132])                                       # stops inside the glyph
    assert why == "cuts" and "cuts at the right" in where
    why, where = PX.ink_fit(g, [84, 98, 131, 132])                                       # takes in the previous stroke
    assert why == "neighbour" and "takes in at the left" in where
    why, where = PX.ink_fit(g, [99, 110, 131, 132])                                      # too low: the glyph goes on above
    assert why == "cuts" and "cuts at the top" in where


def test_a_line_sized_text_boxed_over_the_page_is_suspect_but_big_type_is_not():
    cs = (14.66, 11.6)
    assert pin.too_large(11, [[112, 25, 947, 494]], cs) is not None                     # 字源 pdf 1106: a page's head boxed over half the page
    assert pin.too_large(1, [[95, 750, 125, 795]], cs) is None                          # a headword printed four lines high
    assert pin.too_large(1, [[100, 100, 136, 130]], cs, "▣") is None                     # a drawn form is a picture, not text


def _too_large(el):
    return [s for s in pin.placement(el)["suspect"] if "times the area" in s]


@pytest.mark.parametrize("narrow", [False, True])
def test_one_cell_boxed_far_too_large_is_said_once_for_that_cell(book, tmp_path, monkeypatch, capsys, narrow):
    """The too-large check is made for every boxed cell, with that cell's text and box: it once ran inside the loop over narrow --fit
    boxes, once per narrow box and with the last boxed cell's text and box (so never without a narrow box, and then for a wrong cell)."""
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    (rb, cb), (rn, cn) = cells[0], cells[-1]
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": rb, "col": cb, "box": [50, 50, 900, 900]},          # a word boxed over most of the page
                             {"row": rn, "col": cn, "box": [100, 300, 124, 313]}]))       # '200' boxed on its print
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    if narrow:
        monkeypatch.setattr(pin, "narrow_fits", lambda el, st, side: {(rn, cn): "narrower than its digits"})
    got = _too_large(el)
    assert len(got) == 1 and got[0].startswith(f"{rb}/{cb} (")
    assert any("fitted with --fit" in s and s.startswith(f"{rn}/{cn} ") for s in pin.placement(el)["suspect"]) == narrow
    f.write_text(json.dumps([{"row": rb, "col": cb, "box": [50, 50, 900, 900], "confirmed": "the word is printed that large"}]))
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert _too_large(el) == []                                                              # confirmed: quiet


def test_a_block_that_stands_for_a_table_is_boxed_as_the_table_not_as_text_too_large(book, tmp_path, monkeypatch):
    """fao-crops-1952 notes p188: the tung table printed in the notes is a block of the text whose words are the table's head, boxed
    over the table (held as t01). Its box is the table's extent, as for '▦'. A text boxed over as much without a table there is
    still suspect."""
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    f = tmp_path / "notes.csv"
    f.write_text("text\nNOTES ON THE TABLES\nCountry | Tung nuts | Tung oil\nFibers\n")
    assert cli.main(["import", "book/p1/notes", str(f), "--method", "typed by hand", "--kind", "text"]) == 0
    el = Element(Ref.parse("book/p1/notes"))
    r1, r2, r3 = list(el.state()["rows"])
    b = tmp_path / "b.json"
    b.write_text(json.dumps([{"row": r1, "col": "text", "box": [100, 60, 300, 72]},
                             {"row": r2, "col": "text", "box": [100, 100, 600, 500]},           # the table's place
                             {"row": r3, "col": "text", "box": [100, 520, 600, 900]}]))         # a one-word head boxed over a third of the page
    assert run("pin", "book/p1/notes", "--from-file", str(b)) == 0
    assert sorted(s.split(" ")[0] for s in _too_large(el)) == [f"{r2}/text", f"{r3}/text"]     # nothing says the block is a table yet
    # the reading's role (or an agent's `block --part`): the block is the table t7 of the page
    monkeypatch.setattr("diga.blocks.build_said", lambda st, base: {r2: {"role": "table", "part": "book/p1/t7"}})
    assert [s.split(" ")[0] for s in _too_large(el)] == [f"{r3}/text"]
    monkeypatch.setattr("diga.blocks.build_said", lambda st, base: {r2: {"role": "paragraph", "part": "book/p1/t7"}})
    assert [s.split(" ")[0] for s in _too_large(el)] == [f"{r3}/text"]
    # a text that says it ('→ table: part t7' and the lines of its cells)
    monkeypatch.setattr("diga.blocks.build_said", lambda st, base: {})
    st = el.state()
    assert pin.table_blocks(el, {**st, "rows": {**st["rows"], r2: {"text": "→ table: part t7\nBantam | 120"}}},
                            {(r2, "text"): {"parts": [[100, 100, 600, 500]]}}) == {r2}
    # or, in a text read as the page's blocks, a table of the page whose place the block covers and which fills most of it
    monkeypatch.setattr(pin, "hull", lambda side: [110, 110, 590, 480])
    monkeypatch.setattr(pin, "load", lambda o, st: {"cells": [{"box": [110, 110, 590, 480]}]} if o.ref.element == "t7" else None)
    assert sorted(s.split(" ")[0] for s in _too_large(el)) == [f"{r2}/text", f"{r3}/text"]   # read line by line: a line over a
    monkeypatch.setattr("diga.blocks.is_blocks_reading", lambda rd: True)                    # table is the fault (tabgencom pdf 358)
    assert [s.split(" ")[0] for s in _too_large(el)] == [f"{r3}/text"]
    monkeypatch.setattr(pin, "hull", lambda side: [110, 110, 200, 150])                      # a small table: the box is not the table
    assert sorted(s.split(" ")[0] for s in _too_large(el)) == [f"{r2}/text", f"{r3}/text"]
    # never from the words alone: '|' between words does not make a table
    monkeypatch.setattr(pin, "load", lambda o, st: None)
    assert sorted(s.split(" ")[0] for s in _too_large(el)) == [f"{r2}/text", f"{r3}/text"]


def _grid(n=12):
    """A table of n rows: a label column at x 41-267, two figure columns at 300-360 and 400-460, rows 10 permille apart."""
    rows = {f"r{i:03d}": {"label": f"Country {i}", "a": "1.234", "b": "5.678"} for i in range(1, n + 1)}
    boxed = {}
    for i, r in enumerate(rows):
        y = 100 + 10 * i
        boxed[(r, "label")] = {"parts": [[41, y, 150 + 5 * (i % 3), y + 8]]}
        boxed[(r, "a")] = {"parts": [[320, y, 360, y + 8]]}
        boxed[(r, "b")] = {"parts": [[420, y, 460, y + 8]]}
    return {"kind": "table", "rows": rows, "roles": {}, "spans": {}}, boxed


def test_a_cell_boxed_on_the_same_words_elsewhere_is_off_its_tables_grid():
    """Two tables side by side with the same country names: a name matched to the table beside it stands outside its column. Seen on
    tabgencom pdf 250 left r007 ('Grande-Bretagne' boxed at x 526-634, its column at 41-267) and pdf 359 right r014 (the unit 'Pièce.'
    of the first quantity boxed on the second quantity's). A cell is suspect only where it stands in another column's or another row's
    place, or outside its table: an indented Total, a heading row above its table, two levels of label, a tree drawn as a table are not
    (the judge's counter-examples, run 20261115T111023: about 70 false alarms of a first rule on old pages of four books)."""
    st, boxed = _grid()
    assert pin.off_grid(st, boxed, (6.0, 8.0)) == []
    boxed[("r007", "label")] = {"parts": [[526, 160, 634, 168]]}                 # the same name, in the table beside
    boxed[("r003", "a")] = {"parts": [[420, 120, 460, 128]]}                     # the first figure boxed on the second column's
    boxed[("r009", "b")] = {"parts": [[420, 210, 460, 218]]}                     # a figure matched three rows down
    boxed[("r011", "label")] = {"parts": [[170, 200, 230, 208]]}                 # an indented total: set apart, in no other cell's place
    beside = [[500, 90, 900, 230]]                                               # the table printed beside this one
    got = {(r, c): w for r, c, w in pin.off_grid(st, boxed, (6.0, 8.0), beside)}
    assert set(got) == {("r007", "label"), ("r003", "a"), ("r009", "b")}
    assert "inside another table" in got[("r007", "label")] and "where column b stands" in got[("r003", "a")] and "where row r012 stands" in got[("r009", "b")]
    boxed[("r002", "label")] = {"parts": [[530, 110, 640, 118]]}                 # two names in the table beside: both listed (109 such in tabgencom)
    assert {("r007", "label"), ("r002", "label")} <= {(r, c) for r, c, _ in pin.off_grid(st, boxed, (6.0, 8.0), beside)}
    assert pin.table_extent(st, boxed, (6.0, 8.0))[2] < 500                      # wrong boxes do not stretch the table's own extent


def test_lines_printed_across_a_table_and_spanning_cells_are_not_off_the_grid():
    st, boxed = _grid()
    st["rows"]["r004"] = {"label": "648. — ALLUMETTES CHIMIQUES", "a": "", "b": ""}       # a heading printed across: one cell in its row
    boxed[("r004", "label")] = {"parts": [[120, 130, 470, 138]]}
    boxed.pop(("r004", "a")), boxed.pop(("r004", "b"))
    st["roles"]["r005"] = {"role": "item", "wide": True}                                  # a row whose role says it is printed across
    boxed[("r005", "label")] = {"parts": [[300, 140, 470, 148]]}
    st["rows"]["r006"]["b"] = ""                                                          # a unit centred over both figure columns
    st["spans"]["r006"] = [{"cols": ["a", "b"], "anchor": "a", "align": "centre"}]
    boxed[("r006", "a")] = {"parts": [[370, 150, 410, 158]]}
    boxed.pop(("r006", "b"))
    assert pin.off_grid(st, boxed, (6.0, 8.0)) == []
    assert pin.off_grid({**st, "kind": "text"}, boxed, (6.0, 8.0)) == []                  # a text has no grid


import pytest  # noqa: E402


@pytest.mark.placement
def test_placement_is_asked_of_every_unit_handed_in_and_of_no_unit_accepted_before(book):
    """R65: no [done] placed key is needed; a unit accepted before placement was asked is not failed by a recheck."""
    H.path("book").write_text(PLACED.replace("placed = true\n", ""), encoding="utf-8")
    h = H.load("book")
    unit = next(u for u in h["unit"] if u["id"] == "t7")
    assert H.placement_bound("book", unit, fresh=True) and not H.placement_bound("book", unit, fresh=False)
    assert any("neither a box nor a reason" in p or "nobody looked" in p or "character size" in p for p in H.verify("book", unit, h, fresh=True))
    assert not any("neither a box nor a reason" in p or "nobody looked" in p for p in H.verify("book", unit, h, fresh=False))
    H.path("book").write_text(PLACED.replace("placed = true", "placed = false"), encoding="utf-8")
    assert "no longer a setting" in (H.gate("book") or "")


def test_a_title_page_the_ocr_found_two_words_on_can_be_reviewed(book, tmp_path, capsys, monkeypatch):
    """Anuario 1943 p60 is a chapter cover (CUADROS COMPARATIVOS): the OCR ran and found 2 words, a character size needs 10, so the unit was refused
    for ever ('the page's character size is unknown') and `--reviewed` was refused too. Where the OCR ran and found next to nothing there is nothing
    to measure box sizes by; where it did not run, `dig-a ocr` is still asked for."""
    from diga import words
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    boxes = [{"row": r, "col": c, "box": [100 + 60 * i, 200, 160 + 60 * i, 215], "how": "my script over the word boxes"} for i, (r, c) in enumerate(cells)]
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps(boxes), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    tok = lambda t: {"text": t, "box": [100.0, 50.0, 400.0, 80.0], "conf": 0.9, "engines": ["rapid"]}
    monkeypatch.setattr(words, "tokens", lambda slug, page, engines=None: None)                    # the OCR was not run
    assert pin.placement(el)["measured"] is False
    monkeypatch.setattr(words, "tokens", lambda slug, page, engines=None: [tok("CUADROS"), tok("COMPARATIVOS")])      # ran: two words
    assert pin.ocr_found_too_few("book", 1) and pin.placement(el)["measured"] is True
    monkeypatch.setattr(words, "tokens", lambda slug, page, engines=None: [tok(f"word{i}") for i in range(12)])      # ran: a page with words is measured
    assert not pin.ocr_found_too_few("book", 1)
    monkeypatch.setattr(words, "tokens", lambda slug, page, engines=None: [tok("CUADROS"), tok("COMPARATIVOS")])
    assert run("view", "book/p1/t7", "--cells") == 0
    capsys.readouterr()
    assert run("pin", "book/p1/t7", "--reviewed", "chapter cover, nothing to measure") == 0


def test_a_correction_that_moves_no_box_lapses_no_review_a_box_moved_does(book, tmp_path, capsys, monkeypatch):
    """tdc-fr-1867-1876-p1 exp-338-341 (run 20261130T200252): 'every pin or label change lapses review'. A review was held to the
    element's version, and every correction (a label or a figure typed again) moves the version; on 2026-11-30 31 of 101 re-reviews
    were asked with the boxes unchanged and only corrections between. The boxes looked at stand across corrections; a box moved,
    or another change of the element (a row dropped, a reading adopted), asks again."""
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    H.path("book").write_text(PLACED, encoding="utf-8")
    el = Element(Ref.parse("book/p1/t7"))
    cells = [(r, c) for r, cs in el.state()["rows"].items() for c, v in cs.items() if v]
    f = tmp_path / "boxes.json"
    f.write_text(json.dumps([{"row": r, "col": c, "box": [100 + 60 * i, 200, 160 + 60 * i, 215]} for i, (r, c) in enumerate(cells)]),
                 encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert run("view", "book/p1/t7", "--cells") == 0
    assert run("pin", "book/p1/t7", "--reviewed", "looked at the four cells: boxes on their print") == 0
    assert pin.placement(el)["reviewed"]
    label = next((r, c) for r, c in cells if not any(ch.isdigit() for ch in el.state()["rows"][r][c]))
    v0 = el.state()["version"]
    el.correct(label[0], label[1], el.state()["rows"][label[0]][label[1]] + ".", "test", "the label prints a stop", "with its stop")
    assert el.state()["version"] == v0 + 1
    assert pin.placement(el)["reviewed"]                      # a label typed again is printed where it was: the review stands
    f.write_text(json.dumps([{"row": label[0], "col": label[1], "box": [100, 300, 160, 315]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert not pin.placement(el)["reviewed"]                  # a box moved: look again
    assert run("view", "book/p1/t7", "--cells") == 0
    assert run("pin", "book/p1/t7", "--reviewed", "looked again: the moved box on its label") == 0
    assert pin.placement(el)["reviewed"]
    el._append("drop", "test", row=cells[-1][0], reason="a line read twice")
    assert not pin.placement(el)["reviewed"]                  # another change of the element: looked at again
