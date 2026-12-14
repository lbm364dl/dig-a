"""`pin --fit` never returns a box over part of a figure: digits printed touching (one piece of ink wider than a glyph) are kept and
counted by their width, a fit far narrower than the figure's digits (or short of glyphs where the width does not hold them) is refused,
and a stored hand box fitted on part of its figure is a placement fault (fao-crops-1952 p201 '8 645' fitted on the '8'; Indisch p158
'3 065' on '30'). Real crops of the scans are in tests/data/fit_*.png with the page's figure height and digit width (fit_*.json)."""
import json
import pathlib

import numpy as np
import pytest

from diga import lib, pin
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_pin import grid_tokens, pinned, store  # noqa: F401  (the fixture)

DATA = pathlib.Path(__file__).parent / "data"
X, Y = 1000, 500            # where a crop is pasted on the made-up page (pixels; 2 px a permille)


def side_with(hd_px: float, wd_px: float, n: int = 12) -> dict:
    """A stored pin's traced figures giving the page's figure height and digit width (pixels on the 2000 px page) as on the scan."""
    h, w = hd_px / 2, wd_px / 2
    return {"cells": [{"row": f"x{i}", "col": "c", "status": "traced", "how": "token", "token": "5678",
                       "box": [700.0, 100.0 + 20 * i, 700.0 + 4 * w, 100.0 + 20 * i + h]} for i in range(n)]}


def crop_page(name: str):
    """The made-up page with the crop `name` pasted at (X, Y), its metadata, and the rough box drawn round it (permille)."""
    import cv2
    g = cv2.imread(str(DATA / f"fit_{name}.png"), cv2.IMREAD_GRAYSCALE)
    meta = json.loads((DATA / f"fit_{name}.json").read_text(encoding="utf-8"))
    page = np.full((2000, 2000), int(np.median(g)), np.uint8)
    page[Y:Y + g.shape[0], X:X + g.shape[1]] = g
    m = meta["margin"]
    rough = [(X + m) / 2, (Y + m) / 2, (X + g.shape[1] - m) / 2, (Y + g.shape[0] - m) / 2]
    return page, meta, rough


def settle(value: str):
    assert run("fix", "book/p1/t9/r001/maize", "--to", value, "--seen", value, "--reason", "test") == 0


def test_touching_digits_are_kept_and_the_figure_fitted_whole(pinned, monkeypatch):
    """fao-crops-1952 p201 '8 645': the '645' is one piece of ink wider than 1.5 figure heights. It was left out and the box kept the
    '8' alone (accepted at 2 glyphs for 4 digits); kept now and counted three digits by its width, the box runs over all four."""
    page, meta, rough = crop_page("fao1952_p201_8645")
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page)
    settle(meta["value"])
    box, fit = pin.fit_box(pinned, side_with(meta["hd_px"], meta["wd_px"]), "r001", "maize", rough)
    want = [(X + v) / 2 if i % 2 == 0 else (Y + v) / 2 for i, v in enumerate(meta["fit"]["box_px"])]
    assert box == pytest.approx(want, abs=0.6) and fit["glyphs"] >= 4
    assert box[2] - box[0] > 30            # the '8' alone is 10 permille wide on this page
    # the trace's looks are not changed: without `wide` the piece is still left out
    px = (int(rough[0] * 2), int(rough[1] * 2), int(rough[2] * 2) + 1, int(rough[3] * 2) + 1)
    assert len(pin._ink_blobs(page, px, meta["hd_px"])) == 1 and len(pin._ink_blobs(page, px, meta["hd_px"], wide=True)) == 2


def page_of(blocks, size=2000):
    g = np.full((size, size), 235, np.uint8)
    for x0, y0, x1, y1 in blocks:
        g[y0:y1, x0:x1] = 25
    return g


def test_a_fit_over_one_digit_of_three_is_refused(pinned, monkeypatch):
    """'346' printed as three glyphs; the rough box drawn round its last digit only. One glyph for three digits passed the old check
    (± 2 glyphs); now the box is far narrower than three digits at the page's width: refused, never stored."""
    glyphs = [(1000 + 18 * k, 500, 1014 + 18 * k, 520) for k in range(3)]
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page_of(glyphs))
    settle("346")
    side = side_with(20.0, 16.0)
    with pytest.raises(lib.DigaError, match="draw it round the whole figure"):
        pin.fit_box(pinned, side, "r001", "maize", [516.0, 245.0, 530.0, 265.0])
    box, fit = pin.fit_box(pinned, side, "r001", "maize", [495.0, 245.0, 530.0, 265.0])       # round the whole figure: fitted
    assert box == [500.0, 250.0, 525.0, 260.0] and fit["glyphs"] == 3
    # three glyphs for four digits, in less than SHORT_FIT of their width (25 of 32): refused too
    settle("3465")
    with pytest.raises(lib.DigaError, match="3 glyphs, 25.0 wide"):
        pin.fit_box(pinned, side, "r001", "maize", [495.0, 245.0, 530.0, 265.0])


@pytest.mark.parametrize("name", ["mulhall_p834_38390", "indisch_p158_5615", "indisch_p158_6006"])
def test_old_style_and_italic_figures_that_fit_still_fit(pinned, monkeypatch, name):
    """Mulhall p834 '38,390' (old-style figures), Indisch p158 '5 615' and the italic '6 006': fitted as before the change (the box
    stored in fit_NAME.json was given by the code before it)."""
    page, meta, rough = crop_page(name)
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page)
    settle(meta["value"])
    box, fit = pin.fit_box(pinned, side_with(meta["hd_px"], meta["wd_px"]), "r001", "maize", rough)
    want = [(X + v) / 2 if i % 2 == 0 else (Y + v) / 2 for i, v in enumerate(meta["fit"]["box_px"])]
    assert box == pytest.approx(want, abs=0.6) and fit["glyphs"] == meta["fit"]["fit"]["glyphs"]


def test_narrow_why_counts_ones_fractions_and_lines():
    """A '1' takes half a digit's width ('111' 7.7 wide at tabgencom p117, a page digit 4.4: right); a fraction's small digits are not
    counted (Mulhall '2 1/2' printed '2½'); a figure on two lines shares the width ('1928 29/1932-33', iia p349)."""
    assert pin.narrow_why([0, 0, 7.7, 5], "111", 4.4, 5.0) is None
    assert pin.narrow_why([0, 0, 2.5, 5], "346", 7.2, 5.0)                       # Indisch p56 '346' boxed on a sliver
    assert pin.narrow_why([0, 0, 7.0, 7], "2 1/2", 8.0, 7.0) is None
    assert pin.narrow_why([0, 0, 48.2, 19.5], "1928 29/1932-33", 7.7, 8.0) is None
    assert pin.narrow_why([0, 0, 20.0, 9.0], "1928 29/1932-33", 7.7, 8.0)              # the same width on one line: far too narrow


def test_a_stored_hand_box_fitted_on_part_is_a_placement_fault(pinned, monkeypatch):
    """A hand box fitted with --fit before the check (its event carries `fit`) that is far narrower than its figure's digits is said as
    a placement fault; the same box given without --fit is not (a hand box is the agent's own), nor a confirmed one; nothing moves."""
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page_of([]))
    pin.pin_element(pinned, look=False)
    st = pinned.state()
    y = {r: next(c for c in pin.load(pinned)["cells"] if c["row"] == r and c["col"] == "maize")["box"] for r in ("r001", "r002", "r003")}
    narrow = lambda r: [300.0, y[r][1], 305.0, y[r][3]]
    pin.set_agent_box(pinned, "r001", "maize", narrow("r001"), "test", fit={"from": "hand", "glyphs": 1, "digits": 4})
    pin.set_agent_box(pinned, "r002", "maize", narrow("r002"), "test")
    pin.set_agent_box(pinned, "r003", "maize", narrow("r003"), "test", fit={"from": "hand", "glyphs": 1, "digits": 4}, confirmed="checked")
    sus = pin.placement(pinned)["suspect"]
    assert any(s.startswith("r001/maize (its hand box fitted with --fit is 5.0 wide") for s in sus)
    assert not any(s.startswith(("r002/maize (its hand", "r003/maize (its hand")) for s in sus)
    assert pin.agent_boxes(pinned, pinned.state())[("r001", "maize")]["box"] == narrow("r001")
    assert pinned.state()["rows"] == st["rows"]


def c051_page():
    """tdc-fr-1867-1876-p1 pdf 30 r042 (c051): '20,744,723 | 17,799,222 | 16,817,936', columns 1868 to 1870, set 0.3 to 0.5 figure heights
    apart. `pin r042/1869 --auto --fit` took the column's median x-range, which starts right of this longer figure: the fit found
    '799,222' and the '1' of the next figure, 8 glyphs for 8 digits, and was accepted."""
    page, meta, _ = crop_page("tdc_p30_r042_1869")
    to_pm = lambda b: [(X + b[0]) / 2, (Y + b[1]) / 2, (X + b[2]) / 2, (Y + b[3]) / 2]
    side = side_with(meta["hd_px"], meta["wd_px"])
    cols = {"1868": ("rice", "20,744,723"), "1870": ("cassava", "16,817,936")}     # the neighbours, in columns of the test's table
    side["cells"] += [{"row": "r001", "col": cols[k][0], "status": "traced", "how": "agent", "box": to_pm(b)} for k, b in meta["others_px"].items()]
    for col, v in cols.values():
        assert run("fix", f"book/p1/t9/r001/{col}", "--to", v, "--seen", v, "--reason", "test") == 0
    return page, meta, side, to_pm


def test_a_fit_that_takes_in_the_next_figure_or_leaves_a_leading_digit_out_is_refused(pinned, monkeypatch):
    page, meta, side, to_pm = c051_page()
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page_, dpi=300: page)
    settle(meta["value"])
    # the box of 1868 as stored on the page reaches over the '1' of 17,799,222 (9 glyphs for its 8 digits): it proves nothing of whose
    # that glyph is; the box of 1870 holds its own figure alone, and the auto box's fit took its first glyph
    with pytest.raises(lib.DigaError, match=r"the box cuts a figure \((the figure found takes in|.*left out|.*goes through)"):
        pin.fit_box(pinned, side, "r001", "maize", to_pm(meta["rough_px"]))
    # the same box with nothing boxed beside it: what stands outside it, close, is said as left out
    alone = {"cells": [c for c in side["cells"] if c["row"] != "r001"]}
    with pytest.raises(lib.DigaError, match=r"the box cuts a figure \(.*(left out|goes through)"):
        pin.fit_box(pinned, alone, "r001", "maize", to_pm(meta["rough_px"]))
    # drawn round the whole figure (as the agent did after looking): fitted on it
    w = meta["whole_px"]
    box, fit = pin.fit_box(pinned, side, "r001", "maize", to_pm([w[0] - 3, w[1] - 3, w[2] + 3, w[3] + 3]))
    assert box == pytest.approx(to_pm(w), abs=2.5) and fit["glyphs"] == 8
    # a box that leaves the '17,' out, nothing boxed there: refused, the leading digits named
    with pytest.raises(lib.DigaError, match=r"left of the figure found|left edge goes through"):
        pin.fit_box(pinned, side, "r001", "maize", to_pm([w[0] + 0.25 * (w[2] - w[0]), w[1] - 3, w[2] + 3, w[3] + 3]))


def test_an_unread_digit_is_a_printed_glyph():
    """c051 pdf 32 r021 '10,991,???': the fit found '991,36' and took it for the five digits; the three unread digits are glyphs too."""
    assert pin.glyphs_of("10,991,???") == 8 and pin.glyphs_of("10,991") == 5


def test_a_glyph_in_a_neighbours_box_is_taken_in_only_where_that_box_holds_its_own_figure_alone():
    """Drawn: '123' and, 0.4 figure heights to its right, '456' boxed as its cell. A run found over '23' and the '4' takes in the
    neighbour's glyph; where the neighbour's box holds more glyphs than its figure prints (a box too wide), nothing is said of whose the
    '4' is, and the '1' left out is said instead."""
    glyph = lambda x: (x, 500, x + 14, 520)
    g = page_of([glyph(x) for x in (1000, 1018, 1036, 1058, 1076, 1094)])
    run_ = [(x, 500, 14, 20) for x in (1018, 1036, 1058)]
    nb = (1056, 497, 1110, 523)
    said = pin.cut_by_box(g, run_, (1015, 495, 1074, 525), 20.0, others=[("r001/next", nb, "456")], wd=16.0)
    assert said == "the figure found takes in a glyph of r001/next's box"
    said = pin.cut_by_box(g, run_, (1015, 495, 1074, 525), 20.0, others=[("r001/next", nb, "45")], wd=16.0)
    assert said and "left of the figure found" in said
    # the whole figure: nothing to say
    assert pin.cut_by_box(g, [(x, 500, 14, 20) for x in (1000, 1018, 1036)], (995, 495, 1052, 525), 20.0,
                          others=[("r001/next", nb, "456")], wd=16.0) is None
