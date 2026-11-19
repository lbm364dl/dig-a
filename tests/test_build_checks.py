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
    p.write_text('text\nThe budget of 1897 was as follows :—\n"Revenue . . . £800,000"\n', encoding="utf-8")     # quoted: unquoted, the comma cut it (c045)
    assert run("import", "book/p1/cL", str(p), "--method", "typed by hand") == 0
    p2 = book / "tx.csv"
    p2.write_text('text\n"The budget of 1897 was as follows :- Revenue £800,000"\n', encoding="utf-8")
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
    hand = pin.agent_boxes(el, el.state(), header=True)
    assert hand[("header", "maize")]["box"] == [300, 100, 380, 110]
    assert ("header", "maize") not in pin.agent_boxes(el, el.state())      # never among the body's cells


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


def test_two_cut_off_answers_say_to_ask_for_less(monkeypatch):
    """censo-ejidal c017, c020: a page of two full tables overran the answer twice and failed with no way forward named."""
    import pytest
    from diga import readers
    def ask(image, prompt, max_tokens):
        raise readers.Unusable("the model did not return JSON (stop: max_tokens): '{'")
    monkeypatch.setattr(readers, "_ask", ask)
    monkeypatch.setattr(readers, "parse_reader", lambda r: ("x",))
    monkeypatch.setattr(readers, "use", lambda *a: __import__("contextlib").nullcontext())
    monkeypatch.setattr(readers.pdf, "jpeg_under", lambda *a, **k: (b"", 100))
    monkeypatch.setattr(readers.lib, "blob", lambda slug: None)
    monkeypatch.setattr(readers.lib, "source_dir", lambda slug: __import__("pathlib").Path("/nonexistent"))
    with pytest.raises(readers.lib.FolioError, match=r"twice.*--box region:N from dig-a layout b 1"):
        readers.ask_page("vlm", "b", 1, "Q {MARKUP}")


def test_header_hand_boxes_never_join_the_body_grid(book):
    """Mulhall 1899 pdf 717 t05 (run 20261117T001543): three header cells boxed by hand made a row 'header' in the grid check and
    `view --cells` / `pin --reviewed` crashed (KeyError: 'header'). The body here is a grid of 12 rows."""
    f = book / "big.csv"
    f.write_text("region,a,b,c\n" + "".join(f"R{i},{10 + i},{20 + i},{30 + i}\n" for i in range(12)), encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--method", "typed by hand") == 0
    assert run("header", "book/p1/t9", "--set", "^1 A = a", "--set", "^1 B = b", "--set", "^1 C = c") == 0
    el = Element(Ref.parse("book/p1/t9"))
    for r, cells in el.state()["rows"].items():
        y = 200 + 20 * int(r[1:])
        for k, x in (("region", 100), ("a", 300), ("b", 400), ("c", 500)):
            pin.set_agent_box(el, r, k, [x, y, x + 40, y + 8], "test")
    for k, x in (("a", 300), ("b", 400), ("c", 500)):
        pin.set_agent_box(el, "header", k, [x, 150, x + 40, 158], "test")
    pl = pin.placement(el)          # no KeyError
    assert not [s for s in pl["suspect"] if s.startswith("header/")]


def test_a_line_of_a_block_on_a_parts_print_is_said(monkeypatch):
    """Mulhall 1899 pdf 744 (rerun of II-p744): 'Debt amounts to 8 millions …' placed from x 361, running into t01 in the left column,
    shares only 11% of its box with t01, under the hulls' 50%; line by line it stands on t01's print."""
    from diga import lines
    monkeypatch.setattr(lines, "view", lambda el, st: {"lines": {"b022": [{"box": [361, 217, 909, 231]}], "b009": [{"box": [96, 412, 485, 465]}]}})
    bl = [{"rows": ["b007"], "part": "m/p744/t01", "boxes": [[97, 223, 468, 306]], "box": [97, 223, 468, 306]},
          {"rows": ["b022"], "box": [361, 217, 909, 231]}, {"rows": ["b009"], "box": [96, 412, 485, 465]}]
    got = blocks.place_faults(object(), {}, bl)
    assert [(x["a"], x["b"], x["line"]) for x in got] == [("b007", "b022", [361, 217, 909, 231])]


def test_a_header_cell_boxed_in_part_is_said_not_refused(book, monkeypatch):
    """Mulhall 1899 pdf 26 t07 'Oats' printed upright, boxed 8 x 7 permille around one letter (Indisch, Tableau the same)."""
    monkeypatch.setattr(pin, "char_size", lambda *a, **k: (6.0, 8.0))
    assert run("header", "book/p1/t7", "--set", "^1 Maize and oats = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    pin.set_agent_box(el, "header", "maize", [759, 158, 767, 165], "test")
    for r in el.state()["rows"]:
        pin.set_agent_box(el, r, "region", [100, 300, 160, 308], "test")
        pin.set_agent_box(el, r, "maize", [300, 300, 330, 308], "test")
    monkeypatch.setattr(pin, "load", lambda e, st=None: {"stale": False, "cells": [], "header": [
        {"cols": ["maize"], "text": "Maize and oats", "box": [759, 158, 767, 165], "how": "agent"}]})
    pl = pin.placement(el)
    assert len(pl["header_small"]) == 1 and "header/maize" in pl["header_small"][0]["said"] and pl["header_small"][0]["key"] == "maize"
    assert not any("header/maize" in s for s in pl["suspect"])


def test_head_cells_over_the_same_columns_are_told_apart_by_level():
    """Tableau 1928 pdf 188 right (judge 20261117T003856): 'DROITS perçus.' and 'mille fr.' both span `droits`; a hand box or a
    'confirmed' on `header/droits` went onto both."""
    head = [{"text": "DROITS perçus.", "cols": ["droits"], "levels": [2, 2]}, {"text": "mille fr.", "cols": ["droits"], "levels": [3, 3]},
            {"text": "Valeurs.", "cols": ["val"], "levels": [2, 2]}]
    assert [pin.header_key(h, head) for h in head] == ["droits@2", "droits@3", "val"]
    assert pin.header_ids({"header": head}) == {"droits@2", "droits@3", "val"}


def test_a_hand_box_on_a_head_cell_is_applied_when_the_trace_left_its_sibling_out(book):
    """Censo ejidal 1935 p93 t01 (c030), p78 t02 (c032): 'Ejidatarios' and the letter 'd' both span column d, so the head cell is
    'd@3'; the trace cannot spell a one-letter head and the pin held 'Ejidatarios' alone, keyed 'd'. The hand box recorded on 'd@3'
    was never applied, the head stayed boxed on the title line, and hand-in took the title for the head typed again."""
    assert run("header", "book/p1/t7", "--set", "^1 Region = region", "--set", "^1 Maize = maize", "--set", "^2 m = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    st = el.state()
    assert pin.header_ids(st) == {"region", "maize@1", "maize@2"}         # one level: the columns alone, as before
    lib.write_json(pin.sidecar_path(el), {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "cells": [],
                                          "header": [{"cols": ["region"], "levels": [1, 1], "text": "Region", "status": "header",
                                                      "how": "token", "box": [100, 150, 140, 158]},
                                                     {"cols": ["maize"], "levels": [1, 1], "text": "Maize", "status": "header",
                                                      "how": "token", "box": [300, 50, 340, 58]}]})        # on the title, its letter untraced
    with pytest.raises(lib.FolioError, match=r"header/maize@1 'Maize'; header/maize@2 'm'"):
        pin.set_agent_box(el, "header", "maize", [300, 150, 340, 158], "test")     # the ambiguous name is told the right ones
    assert "header/maize@1 'Maize'" in cli._pin_entry_problem({"row": "header", "col": "maize", "box": [1, 1, 2, 2]}, st)
    assert cli._pin_entry_problem({"row": "header", "col": "maize@1", "box": [1, 1, 2, 2]}, st) is None
    pin.set_agent_box(el, "header", "maize@1", [300, 150, 340, 158], "test")
    pin.set_agent_box(el, "header", "maize@2", [315, 162, 322, 170], "test")
    pin.set_agent_box(el, "header", "region", [98, 150, 142, 158], "test")
    side = pin.load(el)
    got = {pin.side_header_key(h, el.state(), side): (h["box"], h["how"]) for h in side["header"]}
    assert got == {"region": ([98, 150, 142, 158], "agent"), "maize@1": ([300, 150, 340, 158], "agent"),
                   "maize@2": ([315, 162, 322, 170], "agent")}      # applied, and the untraced letter joins the head with its box
    assert [h["levels"][0] for h in side["header"]] == [1, 1, 2]


def test_a_head_given_by_part_of_its_words_grows_to_its_ink():
    """Mulhall 1899 pdf 26 t07: 'Oats' printed upright, the OCR's word box 8 x 7 permille on one letter; Tableau 1928 pdf 63: 'Droits'
    of 'Droits / perçus.' (the second line misread 'perens.'). The box grows over the marks of the cell's own column, never onto
    another head cell or a rule."""
    import numpy as np
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    for y in range(150, 180, 6):              # 'Oats' upright: five letters stacked in x 758-766
        g[y:y + 4, 758:766] = 0
    g[100:300, 790:791] = 0                   # a rule down the next column's edge
    g[150:158, 800:812] = 0                   # the next head's letters ('Maize')
    head = [{"text": "Oats", "cols": ["oats"], "levels": [2, 2], "how": "token", "box": [759, 158, 767, 165]},
            {"text": "Maize", "cols": ["maize"], "levels": [2, 2], "how": "token", "box": [800, 150, 812, 180]}]
    win = {"oats": (740, 788), "maize": (788, 830)}
    cs = (6.0, 8.0)                          # the page's character: 'Oats' needs 4 x 6 x 8, its box gives 8 x 7 (29%)
    assert pin.fit_head_to_ink(head, win.get, 200.0, 150.0, 10.0, 10.0, g, cs) == 1
    assert head[0]["box"] == [758.0, 150.0, 767, 178.0] and head[1]["box"] == [800, 150, 812, 180]
    assert pin.fit_head_to_ink(head, win.get, 200.0, 150.0, 10.0, 10.0, g, None) == 0      # no character size: nothing grows


def test_a_head_boxed_right_does_not_grow_and_never_past_a_rule():
    """Judge 20261117T012234: the growth changed 3,236 heads, most of them right (Mulhall pdf 22 'Sundries' grew onto the rule,
    Tableau pdf 273 'mille fr.' up to the rule). Only a head placement would flag grows, and a rule across stops it."""
    import numpy as np
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    g[355:361, 347:403] = 0                  # 'Sundries', boxed right
    g[364:366, 300:450] = 0                  # the rule under the head
    g[368:380, 360:380] = 0                  # ink below the rule (a figure)
    head = [{"text": "Sundries", "cols": ["s"], "levels": [2, 2], "how": "token", "box": [347, 355, 403, 361]}]
    assert pin.fit_head_to_ink(head, {"s": (330, 420)}.get, 400.0, 150.0, 10.0, 10.0, g, (6.0, 8.0)) == 0
    g2 = np.full((1000, 1000), 255, dtype=np.uint8)
    g2[350:353, 360:375] = 0                 # 'DROITS' in small capitals, boxed
    g2[354:356, 330:420] = 0                 # a rule
    g2[358:364, 360:380] = 0                 # ink under the rule
    head2 = [{"text": "DROITS perçus.", "cols": ["d"], "levels": [2, 2], "how": "token", "box": [360, 350, 375, 353]}]
    pin.fit_head_to_ink(head2, {"d": (330, 420)}.get, 400.0, 150.0, 10.0, 10.0, g2, (6.0, 8.0))
    assert head2[0]["box"][3] <= 354


def test_the_rest_of_a_head_is_never_taken_across_a_rule():
    """IIA 1938-39 pdf 405: 'RENDEMENT … / Yield in quintals per hectare' took 'YIELD' from the title above the double rule."""
    import numpy as np
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    g[110:112, 300:700] = 0                  # the rule between the title and the head
    ws = [{"text": "RENDEMENT", "box": [390, 121, 450, 127]}]
    title = {"text": "YIELD", "box": [400, 100, 440, 107]}
    under = {"text": "Yeld", "box": [400, 130, 440, 137]}
    text = "RENDEMENT / Yield"
    assert pin._rest_of_head(text, ws, [title], 380, 640, 8.0, g) == []
    assert pin._rest_of_head(text, ws, [under], 380, 640, 8.0, g) == [under]



def test_a_head_named_by_a_column_id_is_not_measured(book, monkeypatch):
    """45 items (judge 20261117T003856) counted the letters of a column id ('cost_millions_gbp') where no head is recorded."""
    monkeypatch.setattr(pin, "char_size", lambda *a, **k: (6.0, 8.0))
    monkeypatch.setattr(pin, "load", lambda e, st=None: {"stale": False, "cells": [], "header": [
        {"cols": ["maize"], "text": "maize", "source": "names", "box": [759, 158, 767, 165], "how": "token"}]})
    assert pin.placement(Element(Ref.parse("book/p1/t7")))["header_small"] == []
