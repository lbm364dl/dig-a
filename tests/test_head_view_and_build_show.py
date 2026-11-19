"""Inspection of a table's printed head and of a page's build (run 20261119T003519-tool-8834).
`view REF/header/KEY` failed with KeyError 'header' on every book (31 237 head keys), though the unit's list asks agents to look at a
head cell and box it; `pin REF/header/KEY` must take the key as the list prints it (c241); `show` of a text read as blocks printed only
▦ for a block that is another part of the page, and `show --reading ID`, which the read command's hint names, did not exist (c247)."""
from pathlib import Path

import pytest

from diga import cli, lib, pin
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of head view"])


def _side(el, header, cells=None):
    st = el.state()
    lib.write_json(pin.sidecar_path(el), {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE,
                                          "cells": cells or [], "header": header})


def _head(cols, text, box, levels=(1, 1), source="recorded"):
    return {"cols": cols, "levels": list(levels), "text": text, "status": "header", "how": "token", "box": box, "source": source}


def _printed(capsys):
    return capsys.readouterr().out


def test_view_of_a_head_cell_crops_its_own_box_or_the_head_band(book, capsys):
    assert run("header", "book/p1/t7", "--set", "^1 Region = region", "--set", "^1 Maize = maize", "--set", "^2 tons = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    _side(el, [_head(["region"], "Region", [100, 150, 140, 158]), _head(["maize"], "Maize", [300, 150, 340, 158])],
          cells=[{"row": "r001", "col": "maize", "box": [300, 200, 330, 208], "how": "token", "status": "traced"}])
    st = el.state()
    w = cli._where(el, st, "header", "maize@1")
    assert w["head_own"] and w["cell_box"] == [300, 150, 340, 158] and "own box" in w["how"]
    capsys.readouterr()
    for extra in ([], ["--plain"], ["--cells"]):
        assert run("view", "book/p1/t7/header/maize@1", *extra) == 0
        out = _printed(capsys)
        crop = Path(next(ln for ln in out.splitlines() if ln.endswith(".png")))
        assert crop.is_file() and crop.suffix == ".png"
        assert "head cell header/maize@1 'Maize'" in out and "the cell's own [300, 150, 340, 158]" in out
    assert "head cells: 2 boxes drawn in purple, header/maize@1 thick" in out
    # 'tons' (maize@2) has no box of its own: the head band, said so
    w = cli._where(el, st, "header", "maize@2")
    assert not w["head_own"] and w["box"] == [92, 144, 348, 164] and "head band" in w["how"]
    assert run("view", "book/p1/t7/header/maize@2") == 0
    assert "has no pinned box of its own: the crop is the table's head band" in _printed(capsys)
    # the level left out: the cells over the column shown together, each named; a key of no cell is refused with the head's keys
    w = cli._where(el, st, "header", "maize")
    assert "header/maize@1 'Maize'" in w["how"] and "header/maize@2 'tons'" in w["how"]
    with pytest.raises(lib.FolioError, match="header/region"):
        cli._where(el, st, "header", "wheat")


def test_view_of_a_head_cell_with_no_pin_is_the_region_above_the_first_row(book):
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    st = el.state()
    st["boxes"] = {"r001": [100, 300, 400, 310]}
    el.reading = (lambda orig: lambda rid: {**orig(rid), "box": [80, 200, 420, 600]})(el.reading)
    w = cli._where(el, st, "header", "maize")
    assert w["box"] == [80, 194, 420, 306] and "above its first row" in w["how"] and w["head_own"] is False


def test_a_body_cell_is_placed_as_before(book):
    el = Element(Ref.parse("book/p1/t7"))
    _side(el, [], cells=[{"row": "r001", "col": "maize", "box": [300, 200, 330, 208], "how": "token", "status": "traced"}])
    w = cli._where(el, el.state(), "r001", "maize")
    assert w == {"box": [297, 197, 333, 211], "how": "pinned: this cell's word (dig-a pin)"}


def test_pin_takes_the_head_key_as_the_list_prints_it(book):
    """The unit's list names a head cell by side_header_key; pin, pin --from-file and the pin's load take that key (c241)."""
    assert run("header", "book/p1/t7", "--set", "^1 Maize = maize", "--set", "^2 tons = maize") == 0
    el = Element(Ref.parse("book/p1/t7"))
    _side(el, [_head(["maize"], "Maize", [300, 150, 340, 152], levels=(1, 1))])
    st = el.state()
    side = pin.load(el, st)
    keys = [pin.side_header_key(h, st, side) for h in side["header"]]
    assert keys == ["maize@1"]
    for k in keys:
        assert run("pin", f"book/p1/t7/header/{k}", "--box", "300", "150", "340", "158") == 0
    assert pin.load(el)["header"][0]["box"] == [300.0, 150.0, 340.0, 158.0]
    # no head recorded: the list keys the pin's traced head (from the column names); pin took none of them before
    el8 = Element(Ref.parse("book/p2/t8"))
    _side(el8, [_head(["maize"], "MAIZE (tons)", [300, 150, 310, 152], source="names")])
    st8 = el8.state()
    side8 = pin.load(el8, st8)
    k = pin.side_header_key(side8["header"][0], st8, side8)
    assert k == "maize" and pin.header_ids(st8) == set()
    assert pin.header_refused(el8, st8, k) is None
    assert cli._pin_entry_problem({"row": "header", "col": k, "box": [1, 1, 2, 2]}, st8, el8) is None
    assert run("pin", f"book/p2/t8/header/{k}", "--box", "300", "150", "345", "158") == 0
    assert pin.load(el8)["header"][0]["box"] == [300.0, 150.0, 345.0, 158.0] and pin.load(el8)["header"][0]["how"] == "agent"
    assert "header/maize" in pin.header_refused(el8, st8, "wheat")


def _blocks_page(book):
    tx = Element(Ref.parse("book/p1/text"))
    rows = [{"id": "b001", "cells": {"text": "▦"}, "role": "running-head", "part": "book/p1/head", "part_rows": ["r001"]},
            {"id": "b002", "cells": {"text": "Some words of the page."}, "role": "paragraph"},
            {"id": "b003", "cells": {"text": "▦"}, "role": "table", "part": "book/p1/t7"},
            {"id": "b004", "cells": {"text": "Year | Rice\n1930 | 12"}, "role": "table", "part": "book/p1/notes", "part_rows": ["r002", "r003", "r004", "r007"]},
            {"id": "b005", "cells": {"text": "Year | Wheat\n1930 | 9"}, "role": "table"}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "prompt_version": "2026-11-14a"}, "test")
    return tx


def test_show_of_a_page_read_as_blocks_names_each_part_block(book, capsys):
    tx = _blocks_page(book)
    capsys.readouterr()
    assert cli.main(["show", "book/p1/text"]) == 0
    out = _printed(capsys).splitlines()
    assert "b001  ▦  → running-head: part head/r001" in out
    assert "b002  Some words of the page." in out                 # a block of its own text: as before
    assert "b003  ▦  → table: part t7" in out
    # a table typed whole: said on its first line, its rows as `block --part` takes them; a table no part holds is said too
    assert "b004  Year | Rice  → table: part notes/r002-r004,r007" in out and "1930 | 12" in out
    assert "b005  Year | Wheat  → table: no part of the page holds it yet (dig-a block REF/ROW --part …)" in out
    # what an agent said of a block stands over what the reading gave
    assert run("block", "book/p1/text/b003", "--in", "left column", "--reason", "test") == 0
    capsys.readouterr()
    assert cli.main(["show", "book/p1/text"]) == 0
    assert "b003  ▦  → table: part t7 (in left column)" in _printed(capsys).splitlines()


def test_show_reading_prints_one_reading_as_read(book, capsys):
    tx = _blocks_page(book)
    rid = tx.state()["base"]
    capsys.readouterr()
    assert cli.main(["show", "book/p1/text", "--reading", rid]) == 0
    out = _printed(capsys)
    assert f"reading {rid} (the base)" in out
    assert "b002  Some words of the page.  → paragraph" in out and "b001  ▦  → running-head: part head/r001" in out
    assert cli.main(["show", "book/p1/text", "--reading", "vlm-nothing"]) != 0
    assert cli.main(["show", "book/p1/t7", "--reading", Element(Ref.parse("book/p1/t7")).state()["base"]]) == 0
    assert "Bantam" in _printed(capsys)


def test_rows_spec_is_read_back_by_part_spec():
    from diga.blocks import part_spec, rows_spec
    for rows in (["r001"], ["r003", "r004", "r005"], ["r001", "r003", "r004", "x1"], ["r009", "r010", "r011"]):
        assert part_spec("t/" + rows_spec(rows))[1] == rows
    assert rows_spec(["r003", "r004", "r005", "r009"]) == "r003-r005,r009"
