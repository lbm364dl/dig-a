"""Tools for looking and claiming (mappas c019, c022, c024, c027, c028):

- a cell view frames the cell's own box on a copy of the crop, says the cell's settled value and row, and whether the box is the
  cell's own or only its row's; the plain crop (--plain) keeps its own file;
- a sum: claim refused for leaving out the page's carried line ('Transporte') names that line;
- an unknown --evidence code is refused with the nearest code named;
- a fit to the ink that kept a speck far smaller than a glyph of the line is refused, and the box is kept as drawn."""
import hashlib

import pytest

from diga import cli, lib, pin, reasons, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def test_a_cell_view_frames_the_cell_on_a_copy_and_leaves_the_plain_crop(library, capsys):
    from PIL import Image
    assert cli.main(["view", "book/p1/t7/r001/maize", "--plain"]) == 0
    out = capsys.readouterr().out
    plain = out.splitlines()[0]
    assert not plain.endswith("_cell.png") and "settled value '120'" in out and "the box is the cell's own" in out
    before = md5(plain)
    assert cli.main(["view", "book/p1/t7/r001/maize"]) == 0
    out = capsys.readouterr().out
    framed = out.splitlines()[0]
    assert framed.endswith("_cell.png") and framed != plain
    assert md5(plain) == before                                     # the plain crop is as it was
    assert "framed in magenta is the cell's own" in out and "Bantam" in out
    img = Image.open(framed).convert("RGB")
    colours = lambda im: {c for _n, c in im.getcolors(maxcolors=1 << 24)}
    assert (255, 0, 160) in colours(img)                            # the frame is drawn
    assert (255, 0, 160) not in colours(Image.open(plain).convert("RGB"))
    # same crop as before the change: the plain one's name (region, dpi) is the framed one's without '_cell'
    assert framed.replace("_cell.png", ".png") == plain


def test_a_cell_with_no_box_of_its_own_says_it_shows_its_row(library, capsys, monkeypatch):
    el = Element(lib.Ref.parse("book/p1/t7"))
    side = {"stale": False, "cells": [{"row": "r002", "col": "region", "box": [100, 200, 160, 215], "how": "token", "status": "traced"},
                                      {"row": "r002", "col": "rice", "box": [300, 200, 330, 215], "how": "token", "status": "traced"},
                                      {"row": "r002", "col": "maize", "box": [200, 200, 230, 215], "how": "grid", "status": "no_token"}]}
    monkeypatch.setattr(pin, "load", lambda e, st=None: side)
    assert cli.main(["view", "book/p1/t7/r002/maize"]) == 0
    out = capsys.readouterr().out
    assert "framed in orange is only its row's [100, 200, 330, 215]" in out
    assert "this cell has no box of its own" in out                 # the crop's own line no longer says 'this cell's word'
    side["cells"][2]["how"] = "token"
    assert cli.main(["view", "book/p1/t7/r002/maize"]) == 0
    out = capsys.readouterr().out
    assert "the cell's own [200, 200, 230, 215]" in out and "(pinned: this cell's word (dig-a pin))" in out


@pytest.fixture
def carried(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}
    lib.write_json(p, src)
    csv = tmp_path / "p58.csv"                          # mappas p58 Manteiga, shortened: the page opens with the carried line
    csv.write_text("label,pais,valor_pais,valor_mercadoria\n"
                   ",Transporte.,23.733$000,\n"
                   "Manteiga,Rio Grande do Sul,18.201$400,\n"
                   ",Santa Catharina,3.731$60?,\n"
                   ",Alagoas,10.000$000,\n"
                   ",,,55.666$000\n", encoding="utf-8")
    assert cli.main(["import", "book/p2/mappa", str(csv), "--method", "typed by hand"]) == 0
    el = Element(lib.Ref.parse("book/p2/mappa"))
    el.set_role("r001", "carried", "test")
    el.set_role("r005", "subtotal", "test")
    return el


def test_a_sum_without_the_carried_line_names_it(carried):
    st = carried.state()
    without = "sum:r005/valor_mercadoria=r002/valor_pais+r003/valor_pais+r004/valor_pais"
    with pytest.raises(lib.FolioError) as e:
        settles.check(carried, st, "r003", "valor_pais", "3.731$600", without)
    msg = str(e.value)
    assert "off by 23733000" in msg and "carried line r001 ('23.733$000', role carried)" in msg and "+r001/valor_pais" in msg
    # a sum off by something else does not name it
    with pytest.raises(lib.FolioError) as e:
        settles.check(carried, st, "r003", "valor_pais", "3.731$601", without)
    assert "carried line" not in str(e.value)
    # with the line, the claim holds as it always did
    ok = settles.check(carried, st, "r003", "valor_pais", "3.731$600", without.replace("=", "=r001/valor_pais+"))
    assert ok["kind"] == "sum" and len(ok["parts"]) == 4


def test_an_unknown_evidence_code_names_the_nearest(library):
    with pytest.raises(lib.FolioError) as e:
        reasons.parse("evidence", "sum")
    assert "'sum' is not a code; nearest: column-sum" in str(e.value)
    with pytest.raises(lib.FolioError) as e:
        reasons.parse("why", "smudged")
    assert "nearest: smudge" in str(e.value)
    assert "sum" not in reasons.codes("evidence")                     # no alias was added


def test_a_dot_sized_fit_is_refused_and_a_glyph_is_not():
    # p70 text b001: 4 x 3 px kept for a page number whose line's glyphs are about 25 px tall
    assert pin.dot_fit(4, 3, 25, "4")
    assert pin.dot_fit(4, 3, 25, ".") is None                       # a printed dot is that small
    assert pin.dot_fit(14, 24, 25, "4") is None                     # a glyph
    assert pin.dot_fit(14, 9, 25, "18") is None                     # a superscript key (fao p45 '18': 0.55 wide, 0.37 high)
    assert pin.dot_fit(60, 3, 25, "—x") is None                     # a short wide stroke is not a speck
    assert pin.dot_fit(4, 3, None, "4") is None                     # the line's glyph height not known: nothing refused


def test_pin_fit_keeps_the_drawn_box_when_the_ink_is_a_speck(library, capsys, monkeypatch):
    import numpy as np
    g = np.full((3300, 2550), 255, dtype=np.uint8)
    g[1000:1004, 1000:1004] = 0                                     # a speck of 4 x 4 px in the drawn box
    g[1000:1025, 1500:1515] = 0                                     # a glyph-sized figure in another
    monkeypatch.setattr(pin, "_page_gray", lambda slug, page, dpi=300: g)
    monkeypatch.setattr(pin, "line_glyph", lambda slug, page, box: 25 / 3300 * 1000)
    drawn = ["380", "290", "420", "320"]
    assert cli.main(["pin", "book/p1/t7/r002/maize", "--box", *drawn, "--fit"]) == 0
    out = capsys.readouterr().out
    assert "refused" in out and "speck" in out
    el = Element(lib.Ref.parse("book/p1/t7"))
    ev = pin.agent_boxes(el, el.state())[("r002", "maize")]
    assert ev["box"] == [380.0, 290.0, 420.0, 320.0] and "fit" not in ev
    assert cli.main(["pin", "book/p1/t7/r003/maize", "--box", "580", "290", "610", "320", "--fit"]) == 0
    ev = pin.agent_boxes(el, el.state())[("r003", "maize")]
    assert ev["fit"]["on"] == "ink" and ev["box"][2] - ev["box"][0] < 10       # fitted as before
