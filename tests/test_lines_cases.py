"""Cases of lines.py that only a comment held, as tests.

The notes tables below are cut from the library (tests/data/lines_cases): each element's rows, its notes region (the reading's box,
or the layout's footnote region), the figures and table cells of its page, the page's words in that region and, where the ink is
looked at, the grey page's rows that hold the notes (300 dpi; on the fao pages every pixel lighter than 200 made white and the rest
kept in steps of 32, to keep the file small). No box drawn by hand is given: each case is placed as the words and the ink show it.

- iia_p359: iia-1938-39 pdf 359 footnotes, the rows only. A column 'table' names the table each note belongs to (90, 91).
- iia_p319: iia-1938-39 pdf 319 footnotes. Notes run in one after another along a line ('a) Main crop. b) In gardens. …').
- fao49_p33: fao-crops-1949 pdf 33 footnotes, English and French side by side, a key printed before each; a mark at the page's
  right edge and the scan's dark border.
- fao52_p39: fao-crops-1952 pdf 39 footnotes, the grey page cut to 820..930 permille down (the notes; the reading's box is the page).
- crockett_p69_line: crockett-trig-1896 pdf 69, block b005, its second printed line ('wall is α, and the angle of depression')."""
import json
from pathlib import Path

import numpy as np
import pytest

from diga import contents, lib, lines, pin, viewer
from tests.test_notes_cells import NOTES, _El, _page, _quiet, _state

D = Path(__file__).parent / "data" / "lines_cases"


def _case(name):
    return json.loads((D / f"{name}.json").read_text(encoding="utf-8"))


class _Ref:
    slug, page, element = "book", 1, "footnotes"


@pytest.fixture
def notes(monkeypatch):
    """A notes table of the library, set up as cut: (element, state, words, grey page)."""
    def load(name):
        d = _case(name)
        slug, page, element = d["ref"].split("/")

        class Ref:
            pass
        Ref.slug, Ref.page, Ref.element = slug, int(page[1:]), element

        class El:
            ref = Ref

            def reading(self, rid):
                return {"box": d["rbox"]} if d["rbox"] else {}
        monkeypatch.setattr(lines, "_figure_boxes", lambda el: d["figures"])
        monkeypatch.setattr(lines, "_table_cells", lambda el: d["table_cells"])
        monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": d["region"]}])
        monkeypatch.setattr(pin, "agent_boxes", lambda el, st, **k: {})
        st = {"kind": "table", "columns": [{"id": c} for c in d["columns"]], "rows": d["rows"], "base": "reading" if d["rbox"] else None}
        g = None
        if d.get("gray"):
            g = np.full(d["gray"]["shape"], 255, dtype=np.uint8)
            y0, y1 = d["gray"]["rows"]
            g[y0:y1] = np.load(D / f"{name}.npz")["g"]
        return El(), st, [dict(t) for t in d["tokens"]], g
    return load


# ---- the notes of a notes table, on real pages --------------------------------------------------------------------------------

def test_a_column_of_short_figures_off_the_notes_line_is_no_text_column():
    """iia-1938-39 pdf 359: the column 'table' holds the number of the table each note belongs to (90, 91), not printed on the
    note's line. It is neither the key nor a text column, and is not placed."""
    d = _case("iia_p359")
    st = {"columns": [{"id": c} for c in d["columns"]], "rows": d["rows"]}
    assert lines.note_columns(st) == ("key", ["text"])


def test_a_note_goes_on_to_the_next_line_only_from_the_end_of_a_line_to_the_start_of_the_next(notes):
    """iia-1938-39 pdf 319: the notes run in one after another along the lines. A note's words found on the next line too, where
    they do not continue it from the end of its line to the start of the next, are another note's: '1) The method of collecting
    statistics … preceding years.' ends on its own line, and '§) See on page 263 …' starts after its key."""
    el, st, toks, g = notes("iia_p319")
    got = lines.place_cells(el, st, toks=toks, g=None)
    assert got[("r010", "text")]["box"][3] < 900                 # not on to 'years.- 5) Average of' on the line below
    assert got[("r007", "text")]["box"][0] > 85                  # not from the start of the line below
    assert got[("r007", "text")]["box"][3] < 866


def test_a_note_printed_beside_others_on_its_line_is_carried_over_the_ink_only_up_to_the_next_notes_words(notes):
    """iia-1938-39 pdf 319: several notes on one printed line ('a) Main crop. b) In gardens. c) Unmixed crop. …'): a note's line
    goes over the ink only as far as the next note's words."""
    el, st, toks, g = notes("iia_p319")
    got = lines.place_cells(el, st, toks=toks, g=g)
    assert got[("r003", "text")]["box"][2] < 380                 # 'Unmixed crop.', not on into 'd) Mixed crop.'
    assert got[("r018", "text")]["box"][0] > 650                 # 'See notes at the end of the volume.' not back over '1927.-'


def test_a_key_whose_ink_runs_on_over_its_line_is_not_taken(notes):
    """fao-crops-1949 pdf 33 note 22 ('1934-35.') and fao-crops-1952 pdf 39 note 9 ('Planted area.'): the ink at the start of the
    line runs on above the line's box (the next line's ink, or a key raised over the line): it is not the key."""
    for name, r in (("fao49_p33", "r022"), ("fao52_p39", "r009")):
        el, st, toks, g = notes(name)
        got = lines.place_cells(el, st, toks=toks, g=g)
        assert (r, "key") not in got and (r, "text") in got


def test_a_key_higher_than_its_line_is_not_taken(notes):
    """fao-crops-1952 pdf 39 notes 3 and 8: the ink found at the start of the line runs down into the next note's key: higher than
    a line, so no key; the note's text keeps its start."""
    el, st, toks, g = notes("fao52_p39")
    got = lines.place_cells(el, st, toks=toks, g=g)
    for r in ("r003", "r008"):
        assert (r, "key") not in got and got[(r, "text")]["box"][0] < 61


def test_ink_past_a_wide_gap_on_a_notes_line_is_not_the_notes(notes):
    """fao-crops-1949 pdf 33: the French notes placed on the ink stop where their line stops; the mark at the page's right edge on
    the same height is not theirs."""
    el, st, toks, g = notes("fao49_p33")
    got = lines.place_cells(el, st, toks=toks, g=g)
    ink = {r: x for (r, c), x in got.items() if c == "text_fr" and x["how"] == "ink"}
    assert len(ink) >= 8 and all(x["box"][2] < 700 for x in ink.values())
    assert got[("r001", "text_fr")]["box"][2] < 600 and got[("r002", "text_fr")]["box"][2] < 600


def test_the_scans_dark_border_is_a_rule_and_not_a_notes_ink(notes):
    """fao-crops-1949 pdf 33: the scan's dark border down the French side is cleared as a rule (higher than three lines, narrower than
    one): the French notes placed on the ink begin at their own key."""
    el, st, toks, g = notes("fao49_p33")
    got = lines.place_cells(el, st, toks=toks, g=g)
    assert got[("r004", "text_fr")]["box"][0] > 545 and got[("r005", "text_fr")]["box"][0] > 545


def test_a_note_found_on_lines_far_apart_keeps_the_lines_that_hold_most_of_it(monkeypatch):
    """Rebuilt from iia-1938-39 pdf 359 (the page's words now place it otherwise): the note '§) Totals roughly approximate … See
    general observations on p. 263 and notes at the end of the volume.' whose last sentence the OCR did not read on its own line,
    while another note printed further down is that sentence alone. The sentence is found there too; a note is printed on lines
    that follow each other, so the stretch far from the rest is let go and the lines holding most of the text are kept."""
    monkeypatch.setattr(lines, "_figure_boxes", lambda el: [])
    monkeypatch.setattr(lines, "_table_cells", lambda el: [])
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 765.0, 420.0, 806.0]}])
    monkeypatch.setattr(pin, "agent_boxes", lambda el, st, **k: {})

    class El:
        ref = _Ref()

        def reading(self, rid):
            return {}
    a = ("Totals roughly approximate and also rather incomplete for the wine grapes consumed fresh in the country itself and also in "
         "towns. See general observations on p. 263 and notes at the end of the volume.")
    b = "See general observations on p. 263 and notes at the end of the volume."
    toks = _words("Totals roughly approximate and also rather incomplete for the", 72, 770) \
        + _words("wine grapes consumed fresh in the country itself and also in", 72, 779) + _words("Approximated figure.", 72, 788) + _words(b, 72, 797)
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}],
          "rows": {"r001": {"key": "§)", "text": a}, "r002": {"key": "*)", "text": "Approximated figure."}, "r003": {"key": "1)", "text": b}}}
    got = lines.place_cells(El(), st, toks=toks, g=None)
    assert [ln[1] for ln in got[("r001", "text")]["lines"]] == [770.0, 779.0]


def test_type_size_is_the_ascender_height_over_its_share_of_the_size():
    """crockett-trig-1896 pdf 69: a line of the body type measures 6.0 pt from baseline to ascender top: 8.3 pt type."""
    d = _case("crockett_p69_line")
    g = np.full(d["page_px"], 255, dtype=np.uint8)
    y0, y1, x0, x1 = d["crop_px"]
    g[y0:y1, x0:x1] = np.load(D / "crockett_p69_line.npz")["g"]
    got = lines.measure(g, d["box"], d["height_pt"], d["text"])
    assert got["asc_pt"] == 6.0 and got["size_pt"] == 8.3 and got["type_how"] == "ink: ascender height"


# ---- words: what spells a text ------------------------------------------------------------------------------------------------

def _tok(text, x0, y0, x1, y1, engines=("paddle", "rapid")):
    return {"text": text, "box": [x0, y0, x1, y1], "conf": 0.9, "engines": list(engines)}


def _words(text, x, y, w=2.2, h=5.0, **kw):
    out = []
    for t in text.split():
        out.append(dict(_tok(t, x, y, x + w * len(t), y + h, **kw)))
        x += w * len(t) + 3.0
    return out


def _texts(got, rid):
    return [t["text"] for t, _, _ in sorted(got[rid], key=lambda w: w[0]["box"][0])]


def test_a_word_only_the_other_engine_read_stands_in_its_place_on_the_line():
    """Each engine left a word out of 'an old map': Paddle read 'an … map', RapidOCR 'old rnap'. Read with the word only RapidOCR
    has, Paddle's line spells the whole text."""
    toks = [_tok("an", 100, 100, 112, 108, ("paddle",)), _tok("map", 150, 100, 168, 108, ("paddle",)),
            _tok("old", 120, 100, 138, 108, ("rapid",)), _tok("rnap", 150, 100, 170, 108, ("rapid",))]
    got = lines.locate([("r", "an old map")], toks, 8.0)
    assert _texts(got, "r") == ["an", "old", "map"]


def test_the_next_word_with_a_letter_misread_is_taken():
    """'NorE' for 'NOTE' between two runs of the text that spell it: taken where the text goes on."""
    toks = _words("At a point the NorE angle of elevation", 100, 100, w=6, h=8)
    got = lines.locate([("r", "At a point the NOTE angle of elevation")], toks, 8.0)
    assert "NorE" in _texts(got, "r")


def test_a_word_misread_a_little_further_on_is_found_where_it_fits_best():
    """The OCR missed 'the' and read 'tan a' as 'tanα': the word is found a few letters on, where it fits best."""
    toks = _words("the value of tanα for the arc", 100, 100, w=6, h=8)
    got = lines.locate([("r", "the value of the tan a for the arc")], toks, 8.0)
    assert "tanα" in _texts(got, "r")


def test_a_short_last_word_alone_on_the_next_line_is_the_texts_when_it_is_all_the_text_lacks():
    toks = _words("Let x be the angle", 100, 100, w=6, h=8) + _words("where", 100, 112, w=6, h=8)
    got = lines.locate([("r", "Let x be the angle where")], toks, 8.0)
    assert _texts(got, "r")[-1] == "where" or "where" in _texts(got, "r")


def test_the_words_before_a_text_on_the_line_above_are_read_back_from_its_start():
    toks = _words("In the", 300, 100, w=6, h=8) + _words("triangle ABC the angle", 100, 112, w=6, h=8)
    got = lines.locate([("r", "In the triangle ABC the angle")], toks, 8.0)
    assert {"In", "the"} <= set(_texts(got, "r"))


def test_a_stretch_of_a_text_that_nothing_continues_is_let_go():
    """'was large' printed in another text far down the page: a small part of the row, next to nothing found of it there."""
    toks = _words("Population of the town in 1880", 100, 100, w=6, h=8) + _words("A heading", 100, 200, w=6, h=8) \
        + _words("it was large", 100, 400, w=6, h=8)
    got = lines.locate([("r", "Population of the town in 1880 was large")], toks, 8.0)
    assert got["r"] and all(t["box"][1] == 100 for t, _, _ in got["r"])


def test_words_beside_a_rows_words_join_it_and_none_across_a_gutter():
    """A lone mark the OCR read beside the row's words ('x,') joins the row; a word across a gutter is another text's. A display
    takes its printed number at the line's end however far it stands."""
    toks = _words("Let the angle be", 100, 100, w=6, h=8) + [_tok("x,", 190, 100, 200, 108), _tok("Next", 600, 100, 630, 108)]
    got = lines.locate([("r", "Let the angle be")], toks, 8.0)
    lines._extend(got, toks, 8.0, {"r": "Let the angle be"}, {})
    assert "x," in _texts(got, "r") and "Next" not in _texts(got, "r")
    toks = _words("sin a + cos b", 200, 200, w=6, h=8) + [_tok("(4)", 800, 200, 820, 208)]
    got = lines.locate([("d", "sin a + cos b (4)")], toks[:-1], 8.0)
    lines._extend(got, toks, 8.0, {"d": "sin a + cos b (4)"}, {"d": "display"})
    assert "(4)" in _texts(got, "d")


# ---- the ink beside a line's words -----------------------------------------------------------------------------------------------

def _page_px(*inks, size=1000):
    g = np.full((size, size), 255, dtype=np.uint8)
    for x0, x1 in inks:
        g[100:112, x0:x1] = 0
    return g


def test_a_word_that_overlaps_the_lines_end_stops_it_by_its_middle():
    """Another row's word whose box overlaps the end of the line's words by a mark (a dash both engines read): the line stops at
    the line's end, not over that word's ink."""
    g = _page_px((100, 400), (404, 470))
    box, _ = lines.ink_extend(g, [100, 100, 400, 112], 12, None, [[395, 95, 470, 115]])
    assert box[2] == 400


def test_a_figure_before_the_line_stops_it():
    g = _page_px((50, 92), (96, 400))
    box, _ = lines.ink_extend(g, [100, 100, 400, 112], 12, None, [[20, 95, 90, 115]])
    assert box[0] >= 90


# ---- a text element placed ---------------------------------------------------------------------------------------------------

@pytest.fixture
def text_page(monkeypatch, tmp_path):
    """place() on a text element made up here: rows, words, layout regions, hand boxes, figures, a grey page."""
    def make(rows, toks, *, roles=None, boxes=None, struct=None, kind="text", columns=None, regions=(), hand=None, g=None,
             figures=(), table_cells=(), marked=None):
        monkeypatch.setattr(viewer, "page_size", lambda slug, page: (600.0, 1000.0))
        monkeypatch.setattr(lines, "gray", lambda slug, page: g)
        monkeypatch.setattr(pin, "agent_boxes", lambda el, st, **k: {(r, "text"): {"box": b, "n": 1} for r, b in (hand or {}).items()})
        monkeypatch.setattr(lines, "_figure_boxes", lambda el: list(figures))
        monkeypatch.setattr(lines, "_table_cells", lambda el: list(table_cells))
        monkeypatch.setattr(lines.words, "regions", lambda slug, page: list(regions))

        class El:
            ref = _Ref()
            dir = tmp_path

            def reading(self, rid):
                return {}
        cols = columns or [{"id": "text"}]
        st = {"kind": kind, "columns": cols, "version": 1,
              "rows": {r: (t if isinstance(t, dict) else {"text": t}) for r, t in rows},
              "roles": {r: {"role": v} for r, v in (roles or {}).items()}, "boxes": boxes or {}, "struct": struct or {}, "marked": marked or {}}
        return El(), st, lines.place(El(), st, toks=toks, measure_type=g is not None)
    return make


def test_a_hand_box_stands_and_says_where_the_words_spell_the_whole_text(text_page):
    toks = _words("Sine of two angles", 300, 100, w=6, h=12)
    _, _, got = text_page([("b1", "Sine of two angles")], toks, hand={"b1": [100.0, 400.0, 300.0, 420.0]})
    b = got["blocks"]["b1"]
    assert b["how"] == "hand" and b["box"] == [100.0, 400.0, 300.0, 420.0] and b["by_words"][1] == 100.0


def test_a_heading_run_into_its_paragraph_keeps_its_line_off_the_paragraphs_words(text_page):
    """'62. Sine of Two Angles.' ends where '— Let x and y …' begins on the same printed line: the heading's line is carried over
    the ink only up to the paragraph's words."""
    toks = _words("62. Sine of Two Angles.", 100, 100, w=6, h=12) + _words("Let x and y be the angles", 255, 100, w=6, h=12)
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    for t in toks:
        g[100:112, int(t["box"][0]):int(t["box"][2])] = 0
    g[105:107, 232:250] = 0                                       # the dash, read by no engine
    _, _, got = text_page([("b1", "62. Sine of Two Angles."), ("b2", "Let x and y be the angles")], toks, g=g)
    assert got["lines"]["b1"][0]["box"][2] <= 256 and got["lines"]["b2"][0]["box"][0] >= 226


def test_two_rows_words_that_overlap_on_one_line_are_cut_halfway(text_page):
    toks = _words("Sine of two angles", 100, 100, w=6, h=12)
    toks[-1]["box"][2] = 225.0
    toks += [_tok("Let", 215, 100, 240, 112), _tok("the", 246, 100, 264, 112), _tok("angles", 270, 100, 306, 112)]
    _, _, got = text_page([("b1", "Sine of two angles"), ("b2", "Let the angles")], toks, g=np.full((1000, 1000), 255, dtype=np.uint8))
    assert got["lines"]["b1"][0]["box"][2] == 220.0


def test_a_word_broken_at_the_lines_end_is_marked_and_a_wrong_join_is_said(text_page):
    """The print breaks 'follows' at the line's end ('fol-' / 'lows'). Typed as one word, the line is marked as ending in a hyphen;
    typed 'fol- lows' (a hyphen and a space), the join is said, for someone to look at."""
    toks = _words("The rule fol-", 100, 100, w=6, h=12) + _words("lows from it", 100, 120, w=6, h=12)
    _, _, got = text_page([("b1", "The rule follows from it")], toks)
    assert got["lines"]["b1"][0].get("hyphen") is True and "join" not in got["lines"]["b1"][0]
    _, _, got = text_page([("b1", "The rule fol- lows from it")], toks)
    assert got["lines"]["b1"][0]["join"] == {"printed": "fol-", "text": "fol- lows", "how": "hyphen and space"}


def test_a_reading_box_off_the_page_is_cut_at_the_pages_edge(text_page):
    _, _, got = text_page([("b1", "Sine")], [], boxes={"b1": [-5, 100, 1010, 120]})
    assert got["blocks"]["b1"]["how"] == "reading" and got["blocks"]["b1"]["box"] == [0.0, 100.0, 1000.0, 120.0]


def test_a_block_that_is_a_part_of_the_page_stands_where_that_part_does(text_page):
    _, _, got = text_page([("b1", "Sine")], [], struct={"b1": {"part": "t01"}})
    assert got["blocks"]["b1"]["how"] == "unplaced" and got["blocks"]["b1"]["part"] == "t01"


def test_a_contents_line_is_its_label_title_and_page_together(text_page, monkeypatch):
    monkeypatch.setattr(contents, "is_contents", lambda el, st: True)
    _, _, got = text_page([("r1", {"label": "I.", "title": "Wheat", "page": "12"})], [], kind="table",
                          columns=[{"id": "label"}, {"id": "title"}, {"id": "page"}])
    assert got["blocks"]["r1"]["text"] == "I. Wheat 12"


def test_a_text_printed_alike_in_two_places_is_said_so(text_page):
    toks = _words("AGRICULTURE", 120, 60, w=6, h=8) + _words("AGRICULTURE", 600, 60, w=6, h=8)
    _, _, got = text_page([("h", "AGRICULTURE")], toks)
    assert got["blocks"]["h"]["why"].startswith("'agriculture' is printed alike in 2 places")


def test_what_the_words_do_not_reach_at_a_rows_end_is_said_missing(text_page):
    toks = _words("The angle of elevation", 100, 100, w=6, h=12)
    _, _, got = text_page([("b1", "The angle of elevation is small")], toks)
    assert [m["text"].strip() for m in got["blocks"]["b1"]["missing"]] == ["is small"]


def test_a_display_is_not_measured_for_type(text_page):
    toks = _words("a = b + c", 200, 200, w=6, h=12)
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    g[200:212, 200:260] = 0
    _, _, got = text_page([("d", "a = b + c")], toks, roles={"d": "display"}, g=g)
    assert got["lines"]["d"][0]["type_how"] == "unmeasured"


def test_a_tables_words_are_not_a_texts(text_page):
    """A page number '38' also printed as a figure in a table's cell: the cell's word is the table's."""
    toks = [_tok("38", 500, 900, 520, 910)]
    _, _, got = text_page([("n", "38")], toks, table_cells=[[495, 895, 525, 915]])
    assert got["blocks"]["n"]["how"] == "unplaced"


def test_a_formula_on_a_line_of_its_own_takes_the_layouts_formula_region(text_page):
    _, _, got = text_page([("d", "a = b")], [], roles={"d": "display"}, boxes={"d": [200, 300, 500, 320]},
                          regions=[{"n": 1, "label": "display_formula", "box": [190, 295, 520, 330]}])
    assert got["blocks"]["d"]["box"] == [190.0, 295.0, 520.0, 330.0] and got["blocks"]["d"]["seen_whole_by"] == "layout"


def test_a_row_the_words_did_not_place_takes_the_layout_region_or_the_ink_between_its_neighbours(text_page):
    toks = _words("The first paragraph here", 100, 100, w=6, h=12) + _words("The last paragraph here", 100, 300, w=6, h=12)
    rows = [("b1", "The first paragraph here"), ("b2", "∫ f(x) dx"), ("b3", "The last paragraph here")]
    _, _, got = text_page(rows, toks, regions=[{"n": 2, "label": "text", "box": [150, 180, 400, 220]}])
    assert got["blocks"]["b2"]["how"] == "layout" and got["blocks"]["b2"]["box"] == [150, 180, 400, 220]
    g = np.full((1000, 1000), 255, dtype=np.uint8)
    g[190:210, 150:400] = 0
    _, _, got = text_page(rows, toks, g=g)
    assert got["blocks"]["b2"]["how"] == "ink" and 185 <= got["blocks"]["b2"]["box"][1] <= 192
    rows2 = rows[:2] + [("b2b", "∑ y")] + rows[2:]
    _, _, got = text_page(rows2, toks, regions=[{"n": 2, "label": "text", "box": [150, 180, 400, 220]}])
    assert got["blocks"]["b2"]["how"] == "unplaced" and "not paired" in got["blocks"]["b2"]["why"]


def test_a_stored_placement_of_older_code_is_placed_again_and_a_failure_still_shows_the_text(text_page, monkeypatch):
    el, st, got = text_page([("b1", "Sine")], [])
    monkeypatch.setattr(lines, "page_tokens", lambda slug, page: [])
    lib.write_json(lines.path(el), {"version": 1, "fp": pin.fingerprint(st), "hand": lines._hand_sig(el, st), "code": lines.CODE - 1,
                                    **got, "lines": {}, "blocks": {}})
    v = lines.view(el, st)
    assert v["lines_info"]["outdated"] is True and v["lines_info"]["live"] is True and "b1" in v["blocks"]

    def fail(el, st=None, toks=None, measure_type=True):
        raise ValueError("no page")
    monkeypatch.setattr(lines, "place", fail)
    v = lines.view(el, st)
    assert v["lines_info"]["why"] == "placing failed: no page" and v["blocks"] == {}


# ---- type -------------------------------------------------------------------------------------------------------------------

def _block(*line_boxes):
    return [{"box": list(b), "text": "x"} for b in line_boxes]


def test_lines_set_short_beside_a_figure_and_ending_together_are_justified():
    ls = _block([100, 100, 600, 110], [100, 112, 600, 122], [100, 124, 900, 134], [100, 136, 400, 146])
    blocks = {"p": {"box": [100, 100, 900, 146]}}
    lines._types([("p", "x")], {}, blocks, {"p": ls}, {}, "text", 600.0, 1000.0)
    assert blocks["p"]["type"]["align"] == "justified"


def test_a_paragraph_run_in_after_a_heading_on_its_line_has_no_indent_of_its_own():
    blocks = {"h": {"box": [100, 100, 300, 110]}, "p": {"box": [100, 100, 900, 122]}}
    ls = {"h": _block([100, 100, 300, 110]), "p": _block([310, 100, 900, 110], [100, 112, 900, 122])}
    lines._types([("h", "x"), ("p", "x")], {}, blocks, ls, {}, "text", 600.0, 1000.0)
    t = blocks["p"]["type"]
    assert t["indent_em"] is None and t["run_in_after"] == "h"


# ---- a notes table's key and sides, made up -----------------------------------------------------------------------------------

def _key_line(*runs, y0=100, h=10, width=400):
    g = np.full((1000, width), 255, dtype=np.uint8)
    for x0, x1 in runs:
        g[y0:y0 + h, x0:x1] = 0
    return g


def test_a_two_figure_key_is_cut_from_its_text_at_the_widest_gap_inside_the_keys_width():
    """'12' printed with a narrow '1' that stands apart from the '2' by more than the letters of a word do: the key is both."""
    g = _key_line((100, 102), (106, 111), (117, 140), (142, 160), (163, 190), (193, 230))
    kr = lines.key_run(g, [250.0, 100.0, 575.0, 110.0], "12")
    assert kr and kr[0][2] == pytest.approx(111 / 400 * 1000, abs=0.2)


def test_a_typescripts_letters_standing_apart_give_no_key():
    g = _key_line((100, 104), *[(110 + 9 * i, 115 + 9 * i) for i in range(10)])
    assert lines.key_run(g, [250.0, 100.0, 575.0, 110.0], "1") is None


def test_a_speck_before_a_key_is_not_the_key_and_ink_far_from_its_text_is_no_key():
    g = _key_line((100, 104), (110, 140), (143, 170), (173, 200))
    g[104, 94] = 0                                                # a speck
    kr = lines.key_run(g, [250.0, 100.0, 500.0, 110.0], "1")
    assert kr and kr[0][0] == pytest.approx(100 / 400 * 1000, abs=0.2)
    g = _key_line((100, 104), (150, 180), (183, 200))
    assert lines.key_run(g, [250.0, 100.0, 500.0, 110.0], "1") is None


def test_one_note_placed_too_far_left_does_not_move_where_the_keys_are_looked_for(monkeypatch):
    """The notes begin their lines at the lower quartile of their starts: one note whose words begin far left of the others (a
    word box drawn too wide) does not make the others' starts look run in."""
    _quiet(monkeypatch)
    toks = []
    for i, (en, _) in enumerate(NOTES):
        x = 72.0
        for w in en.split():
            toks.append({"text": w, "box": [x, 770.0 + 9 * i, x + 2.2 * len(w), 775.0 + 9 * i], "conf": 0.9})
            x += 2.2 * len(w) + 3.0
    toks[0]["box"][0] = 40.0
    got = lines.place_cells(_El(), _state(), toks=toks, g=_page(NOTES))
    assert all((r, "key") in got for r in ("r002", "r003", "r004"))


def test_two_languages_printed_one_under_the_other_share_the_width():
    got = lines._sides(["text", "text_fr"], {"text": [[60.0, 770.0, 300.0, 775.0]], "text_fr": [[62.0, 780.0, 310.0, 785.0]]},
                       [55.0, 765.0, 700.0, 806.0], None)
    assert got == {"text": [55.0, 700.0], "text_fr": [55.0, 700.0]}


def test_a_band_of_ink_far_right_of_the_notes_left_edge_is_not_a_notes_line(monkeypatch):
    """A mark printed on its own line in the notes' region, far right of where the notes begin their lines: no note takes it."""
    _quiet(monkeypatch)
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 768.0, 700.0, 830.0]}])
    g = _page(NOTES)
    g[806:811, int(300 * 0.8):int(340 * 0.8)] = 0
    got = lines.place_cells(_El(), _state(), toks=[], g=g)
    assert len([k for k in got if k[1] == "text"]) == 4 and all(x["box"][3] < 805 for (r, c), x in got.items() if c == "text")


def test_a_notes_line_over_two_printed_lines_gets_no_key(monkeypatch):
    """Words of two printed lines run together into one box: the box has no start of a line to look for the key at."""
    _quiet(monkeypatch)
    toks = [{"text": w, "box": [x, 770.0, x + 2.2 * len(w), 784.0], "conf": 0.9}
            for w, x in (("Average", 72.0), ("of", 90.4), ("four", 97.8), ("years.", 109.6))]
    toks += [{"text": w, "box": [x, 797.0, x + 2.2 * len(w), 802.0], "conf": 0.9}
             for w, x in (("Figures", 72.0), ("collected", 90.4), ("for", 113.2), ("taxation", 122.8), ("purposes.", 143.4))]
    g = _page(NOTES)
    g[779:784, int(60 * 0.8):int(60 * 0.8) + 3] = 255            # the second line shows no key: the first line's is the only one
    got = lines.place_cells(_El(), _state(), toks=toks, g=g)
    assert got[("r001", "text")]["box"][3] == 784.0 and ("r001", "key") not in got


def test_a_note_without_a_printed_key_beginning_with_a_short_word_gets_no_key(monkeypatch):
    """No key printed before 'A. Wheat': its short first word could pass for a key; it is taken only where the other notes' keys
    end, and it does not end there."""
    _quiet(monkeypatch)
    notes = [("Average of four years.", "x"), ("A. Wheat and rye.", "x"), ("Figures collected for taxation purposes.", "x"), ("Partly estimated.", "x")]
    g = _page(notes)
    g[779:784, int(60 * 0.8):int(60 * 0.8) + 3] = 255            # note 2's key not printed
    g[:, int(500 * 0.8):] = 255                                  # one language
    toks = []
    for i, (en, _) in enumerate(notes):
        x = 72.0
        for w in en.split():
            toks.append({"text": w, "box": [x, 770.0 + 9 * i, x + 2.2 * len(w), 775.0 + 9 * i], "conf": 0.9})
            x += 2.2 * len(w) + 3.0
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}],
          "rows": {f"r{i + 1:03d}": {"key": str(i + 1), "text": en} for i, (en, _) in enumerate(notes)}}
    got = lines.place_cells(_El(), st, toks=toks, g=g)
    assert ("r001", "key") in got and ("r003", "key") in got and ("r002", "key") not in got


def test_a_rule_across_the_notes_region_does_not_join_the_line_under_it():
    """A printed rule that ends where the line under it begins, close above it: the rule is no part of the line."""
    g = np.full((1000, 800), 255, dtype=np.uint8)
    g[100:103, 50:400] = 0                                        # the rule
    for x in range(410, 700, 30):
        g[103:113, x:x + 22] = 0                                  # the line of text right under it, from where the rule ends
    got = lines.line_bands(g, [0.0, 90.0, 1000.0, 130.0], [], 10.0)
    assert len(got) == 1 and got[0][1] >= 103.0


# ---- branches the judge found held by nothing ---------------------------------------------------------------------------------

def test_a_hand_box_on_a_key_cell_wins_over_the_key_found_on_the_ink(monkeypatch):
    hand = {("r001", "key"): {"box": [58.0, 769.0, 66.0, 776.0]}}
    _quiet(monkeypatch, hand)
    got = lines.place_cells(_El(), _state(), toks=[], g=_page(NOTES))
    assert got[("r001", "key")] == {"box": [58.0, 769.0, 66.0, 776.0], "how": "agent", "lines": [[58.0, 769.0, 66.0, 776.0]]}
    assert got[("r002", "key")]["how"] == "ink"


def test_a_note_over_two_lines_under_a_hanging_indent_takes_both_lines(monkeypatch):
    """More lines of ink than notes: a line that begins at the key's place starts a note, a line that begins further right (at the
    text, under a hanging indent) goes on with the note before it."""
    _quiet(monkeypatch)
    g = _page([(en, "") for en, _ in NOTES[:2]])
    px = lambda x: int(x / 1000 * 800)
    g[788:793, px(68):px(140)] = 0                                # note 2 goes on on a line of its own, indented past its key
    for i, en in enumerate(("1937-39.", "Figures collected for taxation purposes.")):
        y = 797 + 9 * i
        g[y + 1:y + 4, px(60):px(60) + 3] = 0
        x = 72.0
        for w in en.split():
            g[y:y + 5, px(x):px(x + 2.2 * len(w))] = 0
            x += 2.2 * len(w) + 3.0
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 768.0, 400.0, 815.0]}])
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}],
          "rows": {f"r{i + 1:03d}": {"key": str(i + 8), "text": en} for i, (en, _) in enumerate(NOTES)}}
    got = lines.place_cells(_El(), st, toks=[], g=g)
    assert [len(got[(r, "text")]["lines"]) for r in st["rows"]] == [1, 2, 1, 1]
    assert got[("r003", "text")]["box"][1] == 797.0


def test_unfitted_word_boxes_do_not_give_the_height_of_a_notes_ink(monkeypatch):
    """The words' boxes, as an engine gives them unfitted, are far higher than the ink they hold: the lines of ink between them are
    measured on their own height, not the boxes', and each note no word spells still gets its line."""
    _quiet(monkeypatch)
    g = _page(NOTES)
    toks = []
    for i in (0, 3):
        x = 72.0
        for w in NOTES[i][0].split():
            toks.append({"text": w, "box": [x, 766.0 + 9 * i, x + 2.2 * len(w), 779.0 + 9 * i], "conf": 0.9})
            x += 2.2 * len(w) + 3.0
    got = lines.place_cells(_El(), _state(), toks=toks, g=g)
    assert got[("r002", "text")]["how"] == "ink" and got[("r003", "text")]["how"] == "ink"


def test_a_word_read_over_two_rows_is_cut_before_the_rows_are_placed(text_page):
    """One engine read 'Angles.—Let' where the heading ends and its paragraph begins: each row's line ends or begins at the cut."""
    toks = _words("62. Sine of Two", 100, 100, w=6, h=12) + [_tok("Angles.—Let", 172, 100, 238, 112)] + _words("x and y be the angles", 244, 100, w=6, h=12)
    _, _, got = text_page([("b1", "62. Sine of Two Angles."), ("b2", "Let x and y be the angles")], toks)
    assert got["lines"]["b1"][0]["box"][2] == got["lines"]["b2"][0]["box"][0]
    assert 205 < got["lines"]["b1"][0]["box"][2] < 225


def test_a_word_misread_with_a_letter_of_the_line_before_still_goes_on_with_its_text():
    """'perpend-' / 'dicular': the second line's first word shares a letter with the end of the first line's."""
    toks = _words("the line is perpend-", 100, 100, w=6, h=8) + _words("dicular to the base", 100, 112, w=6, h=8)
    got = lines.locate([("r", "the line is perpendicular to the base")], toks, 8.0)
    assert "dicular" in _texts(got, "r")


def test_a_word_read_by_both_engines_is_given_once():
    """A note printed twice alike; RapidOCR cut the first printing into other words ('Averageof fouryears.'). Its reading is that
    printing again, already given to the first note, not a place of the second note's."""
    a = _words("Average of four years.", 100, 100, w=6, h=8, engines=("paddle",)) + \
        [_tok("Averageof", 101, 100, 161, 108, ("rapid",)), _tok("fouryears.", 161, 100, 224, 108, ("rapid",))]
    b = _words("Average of four years.", 100, 200, w=6, h=8)
    got = lines.locate([("r1", "Average of four years."), ("r2", "Average of four years.")], a + b, 8.0)
    assert {t["box"][1] for t, _, _ in got["r1"]} == {100} and {t["box"][1] for t, _, _ in got["r2"]} == {200}


def test_two_languages_side_by_side_are_cut_halfway_between_them():
    got = lines._sides(["text", "text_fr"], {"text": [[60.0, 770.0, 300.0, 775.0]], "text_fr": [[510.0, 770.0, 800.0, 775.0]]},
                       [55.0, 765.0, 900.0, 806.0], None)
    assert got == {"text": [55.0, 405.0], "text_fr": [405.0, 900.0]}
