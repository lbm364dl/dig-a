"""A figure printed in digit groups set apart by thin spaces ('1 130') is boxed over all its groups: by `pin --fit` (fit_box), by the
trace (widen_short) and by the catch-up of stored pins (widen_stored); a box short of its digits is a placement fault; a raised key
printed before the figure stays out of its box (fao-crops-1952 p43, p54, p81; p24, p25 keys)."""
import numpy as np

from diga import lib, pin, words
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_pin import grid_tokens, pinned, store  # noqa: F401  (the fixture)


def page(blocks, size=2000):
    """A grey page (2 px a permille) with solid glyphs: (x0, y0, x1, y1) in pixels."""
    g = np.full((size, size), 235, np.uint8)
    for x0, y0, x1, y1 in blocks:
        g[y0:y1, x0:x1] = 25
    return g


def side_of(n=12):
    """A stored pin's traced figures that set the page's figure height (10 permille: 20 px) and digit width (8 permille: 16 px)."""
    return {"cells": [{"row": f"x{i}", "col": "c", "status": "traced", "how": "token", "token": "5678", "box": [700.0, 100.0 + 20 * i, 732.0, 110.0 + 20 * i]}
                      for i in range(n)]}


ONE_130 = [(1000, 500, 1004, 520),                                           # a lone 1, narrow
           (1024, 500, 1036, 520), (1040, 500, 1052, 520), (1056, 500, 1068, 520)]  # a thin space (20 px), then a group of three


def test_fit_box_takes_every_digit_group(pinned, monkeypatch):
    """'1 130' (r001/maize settles 1.234: four digits): the rightmost run is the group of three; the lone 1 a thousands gap to its left is
    taken too, so the box runs over all four glyphs (it was the last three)."""
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page(ONE_130))
    box, fit = pin.fit_box(pinned, side_of(), "r001", "maize", [490.0, 245.0, 540.0, 265.0])
    assert box == [500.0, 250.0, 534.0, 260.0] and fit["glyphs"] == 4 and fit["digits"] == 4 and fit["groups"]
    # the group alone, as before, is three glyphs: what the old rule kept
    g, hd = page(ONE_130), 20.0
    bl = pin._ink_blobs(g, (980, 490, 1080, 530), hd)
    assert len(bl) == 4 and pin.glyphs(bl[1:], 16.0) == 3 and pin.grow_left(bl, bl[1:], 4, hd, 16.0) == bl


def test_a_raised_key_before_the_figure_stays_out(pinned, monkeypatch):
    """A footnote key printed before the figure, raised above its line ('²1 234'; FAO '3) 4 557', '12) 3766'): never taken into the
    figure's box, whether it stands a gap away or close against the first digit."""
    key = (975, 500, 986, 514)                     # its bottom 6 px above the line, two thirds of a digit high
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page([key] + ONE_130))
    box, fit = pin.fit_box(pinned, side_of(), "r001", "maize", [480.0, 245.0, 540.0, 265.0])
    assert box[0] == 500.0 and fit["glyphs"] == 4
    close = [(1008, 500, 1018, 514)] + [(1022 + 16 * k, 500, 1034 + 16 * k, 520) for k in range(4)]     # '¹²1234', the key touching
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page(close))
    box, fit = pin.fit_box(pinned, side_of(), "r001", "maize", [495.0, 245.0, 540.0, 265.0])
    assert box[0] == 504.0          # no key set aside on the cell: a glyph standing high is not taken out (an old-style 1 stands so)
    assert run("key", "book/p1/t9/r001/maize", "--set", "12)", "--seen", "12) 1234") == 0
    box, fit = pin.fit_box(pinned, side_of(), "r001", "maize", [495.0, 245.0, 540.0, 265.0])
    assert box[0] == 511.0 and fit["glyphs"] == 4                     # the key set aside: its ink is left out of the figure's box
    # a key of the same height as the digits but standing on the line is a glyph like any other: grow_left stops at the digits' count
    bl = pin._ink_blobs(page([(970, 500, 982, 520)] + ONE_130), (960, 490, 1080, 530), 20.0)
    assert pin.grow_left(bl, bl[2:], 4, 20.0, 16.0)[0] == bl[1]


def test_the_trace_widens_a_short_word_box_or_says_it_is_short(pinned, monkeypatch):
    """The word box of r001/maize ('1 234') holds '234' only (the box one engine gave, kept when the engines' words were united): the
    stored pin's catch-up widens it over the lone 1 in its column. r002/maize ('2345') holds three glyphs and its last digit stands just
    right of the box (iia p303 '2.01|3'): said short, a placement fault. r004/maize ('4567') is counted three glyphs with no figure ink
    beside its box: no fault (a count, not a box, is off). A hand box (r003) is never changed. The pin is brought to the current code
    without a re-pin."""
    # glyphs 11 px high (the made-up words are not fitted to ink: the figure is half the word box), 8 px wide
    ink = [(604, 395, 608, 406)] + [(620 + 12 * k, 395, 628 + 12 * k, 406) for k in range(3)]            # r001: '1 234' at x 302-332 permille
    ink += [(620 + 12 * k, 445, 628 + 12 * k, 456) for k in range(3)] + [(676, 445, 684, 456)]            # r002: '234' and its 5 cut off
    ink += [(620 + 12 * k, 545, 628 + 12 * k, 556) for k in range(3)]                                      # r004: three glyphs, nothing beside
    ink += [(604, 495, 608, 506)] + [(620 + 12 * k, 495, 628 + 12 * k, 506) for k in range(3)]            # r003: '3 456', boxed by hand
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page(ink))
    assert run("pin", "book/p1/t9/r003/maize", "--box", "300", "246", "336", "254") == 0
    pin.pin_element(pinned, look=False)
    p = pin.sidecar_path(pinned)
    side = lib.read_json(p)
    for c in side["cells"]:
        if c["col"] == "maize" and c["row"] in ("r001", "r002", "r003", "r004"):
            c["box"] = [310.0, c["box"][1], 336.0, c["box"][3]]          # short: the last group only
    side["code"] = 4
    words._write_compact(p, side)
    assert pin.load(pinned)["outdated"]
    res = pin.widen_stored("book", write=True)["book"]
    assert res["grown"] == 1 and res["short"] == 1 and res["written"] == 1
    got = {c["row"]: c for c in lib.read_json(p)["cells"] if c["col"] == "maize"}
    assert got["r001"]["box"][0] == 302.0 and got["r001"]["box"][2] == 336.0 and got["r001"]["grown"] == 1
    assert got["r002"]["box"][0] == 310.0 and got["r002"]["short"] == "3 of the 4 glyphs of '2.345'"
    assert got["r003"]["box"] == [310.0, got["r003"]["box"][1], 336.0, got["r003"]["box"][3]] and "grown" not in got["r003"]
    assert got["r004"]["box"][0] == 310.0 and "short" not in got["r004"] and "grown" not in got["r004"]
    side = pin.load(pinned)
    # widened to code 6 without a re-pin; later codes (7: text cells held to their column, R117) need `dig-a repin`
    assert side["code"] == pin.WIDEN_CODE and side["outdated"] == (pin.PIN_CODE > pin.WIDEN_CODE)
    assert next(c for c in side["cells"] if c["row"] == "r003" and c["col"] == "maize")["box"] == [300.0, 246.0, 336.0, 254.0]
    sus = pin.placement(pinned)["suspect"]
    assert any(s.startswith("r002/maize (its word's box holds 3 of the 4 glyphs of '2.345'") for s in sus) and not any(s.startswith("r001/maize") for s in sus)
    assert pin.widen_stored("book", write=True)["book"]["sidecars"] == 0            # current now: nothing to do


def test_widen_short_leaves_a_box_with_all_its_digits():
    """A box that holds its digits (touching ones too, '1000' with its 0s one piece of ink) or a figure of three digits is not touched."""
    g = page([(600, 400, 606, 420), (620, 400, 670, 420)])            # '1' and '000' run together: too wide for one glyph
    cells = [{"row": f"x{i}", "col": "c", "status": "traced", "how": "token", "token": "5678", "box": [500.0, 100.0 + 20 * i, 540.0, 110.0 + 20 * i]}
             for i in range(6)]
    cells.append({"row": "r", "col": "c", "status": "traced", "how": "token", "token": "1000", "box": [300.0, 200.0, 335.0, 210.0], "slot": [250.0, 195.0, 340.0, 215.0]})
    cells.append({"row": "s", "col": "c", "status": "traced", "how": "token", "token": "130", "box": [310.0, 200.0, 326.0, 210.0]})
    st = {"rows": {"r": {"c": "1000"}, "s": {"c": "130"}} | {f"x{i}": {"c": "5678"} for i in range(6)}}
    assert pin.widen_short(cells, st, g) == {} and cells[-2]["box"] == [300.0, 200.0, 335.0, 210.0] and "short" not in cells[-2]
    assert cells[-1]["box"] == [310.0, 200.0, 326.0, 210.0]


def test_marks_count_as_glyphs_and_commas_do_not():
    """A cifrão, a bracket or a pound sign is a glyph of the figure's height, a point or a comma is not (Mappas '78.653$055' nine glyphs);
    a comma between groups that is as tall as an old-style digit (Mulhall p108 '2,800,000') is passed over, not taken for a digit."""
    assert pin.glyphs_of("78.653$055") == 9 and pin.glyphs_of("(1 145)") == 6 and pin.glyphs_of("1,650,000") == 7 and pin.glyphs_of("1 130") == 4
    two = (960, 506, 974, 521)                                        # an old-style 2: x-height, on the line
    comma = (978, 512, 982, 524)                                      # its top well below the digits' tops, as tall as the 2
    eight = [(986 + 16 * k, 500, 999 + 16 * k, 521) for k in range(3)]
    bl = pin._ink_blobs(page([two, comma] + eight), (940, 490, 1040, 530), 20.0)
    assert len(bl) == 5 and pin.on_line(bl) == [b for b in bl if b[0] != 978]
    assert pin.grow_left(bl, bl[2:], 4, 20.0, 16.0) == [bl[0]] + bl[2:]


def test_a_group_run_together_is_counted_by_the_box():
    """'1 830' whose '830' is one piece of ink too wide for a glyph (fao-crops-1952 p82): the word's box, fitted to it, stands for three
    digits by its width, and the lone 1 a thousands gap to its left completes the figure."""
    g = page([(600, 400, 606, 420), (630, 400, 672, 420)])
    cells = [{"row": f"x{i}", "col": "c", "status": "traced", "how": "token", "token": "5678", "box": [500.0, 100.0 + 20 * i, 532.0, 110.0 + 20 * i]}
             for i in range(6)]
    cells.append({"row": "r", "col": "c", "status": "traced", "how": "token", "token": "1830", "box": [315.0, 200.0, 336.0, 210.0], "slot": [250.0, 195.0, 340.0, 215.0]})
    st = {"rows": {"r": {"c": "1 830"}} | {f"x{i}": {"c": "5678"} for i in range(6)}}
    assert pin.widen_short(cells, st, g) == {"grown": 1} and cells[-1]["box"][0] == 300.0 and cells[-1]["grown"] == 1


def test_pieces_of_one_broken_digit_count_once():
    """A digit the scan broke into two pieces one over the other (censo-ejidal p102 '155': its first 5 two pieces) is one glyph, so a box
    over '155' of '1 155' is seen short and the lone 1 is taken in."""
    one, five_a, five_b, five = (600, 400, 606, 420), (620, 400, 632, 410), (621, 412, 631, 420), (636, 400, 648, 420)
    bl = [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in (one, five_a, five_b, five)]           # glyph boxes (x, y, w, h)
    assert pin.glyphs(bl[1:], 16.0) == 2 and pin.glyphs([bl[0], bl[3]], 16.0) == 2
    assert pin.grow_left(bl, bl[1:], 3, 20.0, 16.0)[0] == bl[0]
