"""R78: the build's boxes, roles and answers are checked against what the parts already hold (from the review of the 40-unit trial,
2026-11-16). Regression cases from the real pages where each was seen."""
import pytest

from diga import blocks, cli, items as I, lib, paras, pin, printrefs, witness
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of R78"])


# ---- A: two blocks of the build that stand on one printing -------------------------------------------------------------------

def test_blocks_on_the_same_print_are_a_fact_and_notes_of_one_part_are_not():
    """Mulhall 1899 pdf 744: t02's head was traced onto t01 (t02 at 96-481 x 246-399, t01 at 97-468 x 223-306), and the lead-in line
    a001 stands inside t02's place. IIA 1938-39 pdf 396: the notes of one table printed several to a line (two blocks of `footnotes`)
    overlap and are no fault."""
    bl = [{"rows": ["b007"], "part": "m/p744/t01", "boxes": [[97, 223, 468, 306]], "box": [97, 223, 468, 306]},
          {"rows": ["a001"], "box": [112, 316, 398, 327]},
          {"rows": ["b008"], "part": "m/p744/t02", "boxes": [[96, 246, 481, 399]], "box": [96, 246, 481, 399]},
          {"rows": ["b005"], "part": "i/p396/footnotes", "boxes": [[154, 420, 817, 440]], "box": [154, 420, 817, 440]},
          {"rows": ["b007x"], "part": "i/p396/footnotes", "boxes": [[98, 438, 947, 470]], "box": [98, 438, 947, 470]}]
    got = blocks.place_faults(None, {}, bl)
    assert [(x["a"], x["b"]) for x in got] == [("b007", "b008"), ("a001", "b008")]
    assert got[1]["share"] == 1.0
    # a heading run into its paragraph, split by dig-a: both halves share the reading's one box, and that is no fault
    assert blocks.place_faults(None, {}, [{"rows": ["b1"], "box": [1, 1, 9, 9]}, {"rows": ["b2"], "box": [1, 1, 9, 9]}]) == []


def test_a_block_of_a_part_takes_its_place_from_the_part(monkeypatch):
    """IIA 1938-39 pdf 396: the reading boxed t105 at [94, 87, 420, 958] (x and y swapped); the table's own cells stand at
    [88, 86, 959, 417]. The block is drawn and checked where the part is."""
    monkeypatch.setattr(blocks, "part_boxes", lambda ref, rows=None: [[88, 86, 959, 417]] if ref.endswith("t105") else None)

    class El:
        class ref:
            slug, page, element = "iia", 396, "text"

        def reading(self, rid):
            return {"method": {"blocks": True}, "rows": [{"id": "b004", "role": "table", "part": "iia/p396/t105", "box": [94, 87, 420, 958]}]}
    st = {"kind": "text", "columns": [{"id": "text"}], "base": "x", "roles": {}, "boxes": {"b004": [94, 87, 420, 958]},
          "rows": {"b004": {"text": "▦"}}}
    bl = paras.blocks(El(), st, {"blocks": {}})
    assert bl[0]["box"] == [88, 86, 959, 417] and bl[0]["box_read"] == [94, 87, 420, 958] and bl[0]["box_how"] == "part"


# ---- C: a line the print sets apart inside a paragraph -----------------------------------------------------------------------

def test_a_centred_heading_inside_a_paragraph_block_is_said():
    """Mulhall 1899 pdf 716, block a006 (cR r006-r009): 'JAMAICA' is a centred heading the build put inside a paragraph."""
    ls = [("r006", [518, 314, 909, 322], "Under the head of offences are included"), ("r007", [515, 327, 592, 334], "court cases."),
          ("r008", [681, 338, 744, 344], "JAMAICA"), ("r009", [532, 350, 848, 361], "Returns for 1887 and 1897 were as follows")]
    assert paras.set_apart(ls) == [("r008", "JAMAICA")]


def test_a_short_last_line_is_not_set_apart_when_one_line_is_placed_off():
    """Mulhall 1899 pdf 648, block b020: one line placed half a column to the left (x 384) made the paragraph's short last line look
    centred."""
    ls = [("1", [532, 501, 909, 510], "One hundred acres"), ("2", [517, 513, 909, 523], "200 sheep"), ("3", [516, 524, 911, 535], "grasses"),
          ("4", [517, 536, 909, 544], "cattle."), ("5", [517, 546, 909, 558], "poor that"), ("6", [384, 556, 909, 568], "cattle; in"),
          ("7", [517, 568, 768, 579], "300 sheep or 50 cattle per 100 acres.")]
    assert paras.set_apart(ls) == []
    assert paras.set_apart(ls[:2]) == []           # two lines: nothing to measure against


# ---- B: what retiring a line-faithful part would lose ------------------------------------------------------------------------

def test_retiring_says_what_would_go_and_dry_run_does_nothing(book, capsys):
    """Mulhall 1899 pdf 746: cL was retired as a 'duplicate' of the blocks reading, which wrote ':-' where the print has ':—'."""
    p = book / "cl.csv"
    p.write_text("text\nThe budget of 1897 was as follows :—\nRevenue . . . £800,000\n")
    assert run("import", "book/p1/cL", str(p), "--method", "typed by hand") == 0
    p2 = book / "tx.csv"
    p2.write_text("text\nThe budget of 1897 was as follows :- Revenue £800,000\n")
    assert run("import", "book/p1/tx", str(p2), "--method", "typed by hand") == 0
    got = witness.would_lose(Element(Ref.parse("book/p1/cL")))
    assert got["rows"] == 2 and ":—" in got["forms"] and "." in got["forms"] and "£800,000" not in got["forms"]
    capsys.readouterr()
    assert run("retire", "book/p1/cL", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would take out of the page's record" in out and "':—'" in out and "Nothing done" in out
    assert not Element(Ref.parse("book/p1/cL")).state().get("retired")
    assert run("retire", "book/p1/cL") == 1                  # a real retire still says why
    assert run("retire", "book/p1/cL", "--reason", "trial") == 0 and Element(Ref.parse("book/p1/cL")).state().get("retired")


# ---- D: a row that says what the header says, and where it is printed ---------------------------------------------------------

def _pinned(monkeypatch, row_y, head_y, head_how="token"):
    side = {"stale": False, "header": [{"cols": ["c1"], "levels": [2, 2], "box": [100, head_y[0], 200, head_y[1]], "how": head_how},
                                       {"cols": ["c2"], "levels": [2, 2], "box": [200, head_y[0], 300, head_y[1]], "how": head_how}],
            "cells": [{"row": "r001", "col": "c1", "box": [100, row_y[0], 200, row_y[1]], "how": "token"},
                      {"row": "r001", "col": "c2", "box": [200, row_y[0], 300, row_y[1]], "how": "token"}]}
    monkeypatch.setattr(pin, "load", lambda el, st=None: side)


def test_a_row_on_the_head_is_the_head_and_one_below_is_printed_again(monkeypatch):
    """IIA 1938-39 pdf 390: r001 '1928-1932 1933 …' stands on the head's year line (y 153-179 against 157-168); pdf 389: right under a
    year line that has no word of its own (its words were taken by the row). Tableau 1928 pdf 284: a unit line printed again in the
    body, 170‰ below the head."""
    st = {"rows": {"r001": {}, "r002": {}}}
    _pinned(monkeypatch, (153, 179), (157, 168))
    assert I.head_row_place(None, st, "r001")["where"] == "head"
    _pinned(monkeypatch, (148, 166), (139, 147), head_how="grid")
    assert I.head_row_place(None, st, "r001")["where"] == "head"
    _pinned(monkeypatch, (322, 334), (146, 151))
    p = I.head_row_place(None, st, "r001")
    assert p["where"] == "below" and p["row_y"] == [322, 334]


# ---- F: complaints c118/c119 (header boxes), c046 (marks), c122 (row items), c035 (blank page) --------------------------------

def test_a_header_cell_is_boxed_by_hand(book):
    """Mulhall 1899 pdf 752 t08: the head 'Value, £' was traced onto the table above and no command could put it right."""
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    ids = pin.header_ids(el.state())
    assert "maize" in ids
    with pytest.raises(lib.FolioError):
        pin.set_agent_box(el, "header", "nothing", [1, 1, 2, 2], "test")
    pin.set_agent_box(el, "header", "maize", [300, 100, 380, 110], "test", confirmed="printed there")
    hand = pin.agent_boxes(el, el.state())
    assert hand[("header", "maize")]["box"] == [300, 100, 380, 110]


def test_a_mark_typed_in_brackets_matches_the_mark():
    """Fao 1949 c046: `refs --add --mark '(1)'` never matched the table's mark '1' (the item prints marks as '(1)')."""
    recs = [{"kind": "note", "mark": "(1)", "target": {}}]
    assert printrefs.note_record(recs, "1", None, None) is recs[0]
    assert printrefs.note_record([{"kind": "note", "mark": "1"}], "(1)", None, None)
    assert printrefs.note_record(recs, "2", None, None) is None
    assert printrefs.mark_key(" [a] ") == "a" and printrefs.mark_key("()") == "()"


@pytest.mark.structure
def test_an_element_whose_rows_are_all_in_row_items_is_placed(book):
    """Mulhall 1899 pdf 687 cL: every row in the row items CAPITAL and CATTLE, and still 'part of no item'."""
    assert run("map-add", "book", "--kind", "entry", "--title", "A", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "entry", "--title", "B", "--pdf-pages", "1", "--basis", "seen") == 0
    el = Element(Ref.parse("book/p1/t7"))
    rows = list(el.state()["rows"])
    assert run("part", "book/p1/t7", "--rows", rows[0], "--of", "m001", "--as", "rows") == 0
    got = I.problems([el])
    assert len(got) == 1 and "in no row item" in got[0] and rows[1] in got[0]
    assert run("part", "book/p1/t7", "--rows", rows[1], "--of", "m002", "--as", "rows") == 0
    assert I.problems([el]) == []


def test_a_blank_page_with_nothing_boxed_needs_no_character_size(book, monkeypatch):
    """IIA 1938-39 pdf 416 (c035): a blank page's head says why nothing is boxed; with no OCR words the review was refused for ever."""
    monkeypatch.setattr(pin, "char_size", lambda *a, **k: None)
    el = Element(Ref.parse("book/p1/t7"))
    for r, cells in el.state()["rows"].items():
        for c in cells:
            pin.set_unplaced(el, r, c, "nothing printed", "test")
    assert pin.placement(el)["measured"] is True


# ---- E: what a refresh makes is new work --------------------------------------------------------------------------------------

def test_elements_made_since_a_claim_are_new_work(book):
    from diga import harness as H
    unit = {"id": "u", "pages": [1, 2]}
    assert {str(e.ref) for e in H.made_since("book", unit, "2000-01-01")} == {"book/p1/t7", "book/p2/t8"}
    assert H.made_since("book", unit, "2999-01-01") == [] and H.made_since("book", unit, "") == []


def test_a_heading_run_in_on_its_paragraph_line_is_no_fault(monkeypatch):
    """Crockett 1896 pdf 69 (judge 20261116T235523): '62. Sine and Cosine … Angles.' and '— Let x and y …' share one printed line side
    by side; the paragraph's hull covers the heading, but they are one line each, not one print. Mulhall pdf 744: CHILE (b010) under
    b030, a paragraph of the other column boxed across both, is still said (not the next block, not on its line's end)."""
    from diga import lines
    lv = {"b012": [{"box": [130, 439, 876, 455]}], "b013": [{"box": [853, 439, 919, 452]}, {"box": [84, 459, 919, 476]}, {"box": [84, 480, 559, 497]}],
          "b010": [{"box": [267, 480, 312, 487]}], "b030": [{"box": [528, 479, 906, 491]}, {"box": [94, 506, 244, 512]}]}
    monkeypatch.setattr(lines, "view", lambda el, st: {"lines": lv})
    crockett = [{"rows": ["b012"], "box": [130, 439, 876, 455]}, {"rows": ["b013"], "box": [84, 439, 919, 497]}]
    assert blocks.place_faults(object(), {}, crockett) == []
    mulhall = [{"rows": ["b010"], "box": [267, 480, 312, 487]}, {"rows": ["b030"], "box": [94, 479, 906, 512]}]
    assert [(x["a"], x["b"]) for x in blocks.place_faults(object(), {}, mulhall)] == [("b010", "b030")]


def test_the_compact_retry_speaks_of_parts_only_for_a_blocks_reading(monkeypatch):
    """Judge 20261116T235523: the retry after a cut-off answer added the blocks prompt's words about recorded parts to every caller."""
    from diga import readers
    asked = []

    def ask(image, prompt, max_tokens):
        asked.append(prompt)
        if len(asked) % 2:
            raise readers.Unusable("the model did not return JSON (stop: max_tokens): '{'")
        return {"answer": "ok"}, {}
    monkeypatch.setattr(readers, "_ask", ask)
    monkeypatch.setattr(readers, "parse_reader", lambda r: ("x",))
    monkeypatch.setattr(readers, "use", lambda *a: __import__("contextlib").nullcontext())
    monkeypatch.setattr(readers.pdf, "jpeg_under", lambda *a, **k: (b"", 100))
    monkeypatch.setattr(readers.lib, "blob", lambda slug: None)
    monkeypatch.setattr(readers.lib, "source_dir", lambda slug: __import__("pathlib").Path("/nonexistent"))
    readers.ask_page("vlm", "b", 1, "Q {MARKUP}")
    assert "compact JSON" in asked[1] and "recorded parts" not in asked[1]
    readers.ask_page("vlm", "b", 1, "Q {MARKUP}", retry_note=" A block that is one of the recorded parts gets a few words of text only.")
    assert "recorded parts" in asked[3]
