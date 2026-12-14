"""Doubts raised and closed by what differs between two readings of a cell (printed.differ).

The maintainer's cell, fao-crops-1953 pdf 158 (Bulgaria, cow milk, 1948-50): the table read '2) *750', paddle-vl read
'$ ^{{*}}2 750 $' (stored by its figures, '2750'); an agent fixed the cell to 750 and set the key '2) *' apart after a look. The
doubts the two readings raised close when the key is set: no part of the print differs. fao-crops-1953 pdf 53 r010 area_1948_50: the
fix '41' -> '1' came before the key 4) was set, and an 'overruled' doubt was raised (317 such in the library)."""
import unittest.mock as um

from diga import explain, lib
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)


def _table(tmp_path, ref, rows):
    f = tmp_path / "t.csv"
    f.write_text("country,prod\n" + "".join(f"{a},{b}\n" for a, b in rows), encoding="utf-8")
    assert run("import", ref, str(f), "--method", "typed by hand") == 0
    return Element(lib.Ref.parse(ref))


def test_setting_the_key_apart_closes_the_doubts_of_its_spelling(library, tmp_path):
    el = _table(tmp_path, "book/p1/milk", [("Bulgaria", "750"), ("Chile", "8.37"), ("Peru", "1")])
    a = el.issue("r001", "prod", "reading p has '2750' here", "test", found_by="disagreement:paddle_vl-x", detail={"other": "$ ^{{*}}2 750 $"})
    b = el.issue("r001", "prod", "reading v has '²*750' here", "test", found_by="disagreement:vlm-x", detail={"other": "²*750"})
    c = el.issue("r001", "prod", "reading w has '2 760' here", "test", found_by="disagreement:vlm-y", detail={"other": "2 760"})
    d = el.issue("r002", "prod", "reading v has '837' here", "test", found_by="disagreement:vlm-x", detail={"other": "837"})
    e = el.issue("r003", "prod", "changed to '1' on one look", "dig-a fix", found_by="disagreement:overruled", detail={"before": "41", "after": "1"})
    assert run("key", "book/p1/milk/r001/prod", "--set", "2) *", "--seen", "2 *750, the first part small and raised") == 0
    st = el.state()["issues"]
    assert not st[a["id"]]["open"] and st[a["id"]]["outcome"] == "closes now"
    assert not st[b["id"]]["open"]
    assert st[c["id"]]["open"]                    # 760 is another figure
    assert run("key", "book/p1/milk/r002/prod", "--set", "*", "--seen", "a star") == 0
    assert el.state()["issues"][d["id"]]["open"]  # a lost decimal point is a doubt
    assert el.state()["issues"][e["id"]]["open"]
    assert run("key", "book/p1/milk/r003/prod", "--set", "4)", "--seen", "a raised 4) before 1") == 0
    assert not el.state()["issues"][e["id"]]["open"]


def _overruled(el, before, after, readings, keys):
    was, now = el.state(), el.state()
    with um.patch.object(Element, "readings_of_cell", lambda self, r, c, s=None: readings), \
         um.patch.object(Element, "keys", lambda self, s=None: keys if s is now else {}):
        return explain.overruled(el, was, now, "r001", "prod", before, after)


def test_a_fix_that_takes_a_key_out_of_the_figure_changes_no_figure(library, tmp_path):
    el = _table(tmp_path, "book/p1/area", [("Peru", "41")])
    assert _overruled(el, "41", "1", {"a": "41", "b": "41"}, {("r001", "prod"): "4)"}) is None
    assert _overruled(el, "2) *750", "750", {"a": "2) *750", "b": "²*750"}, {}) is None
    assert _overruled(el, "41", "1", {"a": "41", "b": "41"}, {}) is not None
    assert _overruled(el, "8.37", "837", {"a": "8.37", "b": "8.37"}, {}) is not None
    assert _overruled(el, "41", "47", {"a": "41", "b": "41"}, {}) is not None


def test_the_card_groups_the_readings_by_their_print(library, tmp_path):
    from diga import viewer
    from diga.element import table
    el = _table(tmp_path, "book/p1/card", [("Bulgaria", "750"), ("Chile", "12")])
    assert run("key", "book/p1/card/r001/prod", "--set", "2) *", "--seen", "2 *750, the first part small and raised") == 0
    for rows in ([["Bulgaria", "2) *750"], ["Chile", "12"]], [["Bulgaria", "²*750"], ["Chile", "12"]],
                 [["Bulgaria", "$ ^{{*}}2 750 $"], ["Chile", "12"]], [["Bulgaria", "760"], ["Chile", "12"]]):
        c, r = table(["country", "prod"], rows)
        el.add_reading("table", c, r, {"reader": "vlm"}, "a unit")
    v = viewer.element_view("book/p1/card")
    card = v["printed"]["r001|prod"]
    assert card["cell"]["figure"] == "750" and card["cell"]["keys"] == ["2"] and card["cell"]["marks"] == ["*"]
    now = [g for g in card["readings"] if g["is_current"]]
    assert len(now) == 1 and sorted(s["text"] for s in now[0]["spellings"]) == ["$ ^{{*}}2 750 $", "2) *750", "²*750"]
    other = [g for g in card["readings"] if not g["is_current"]]
    assert [g["figure"] for g in other] == ["760"] and other[0]["differs"] == ["figure"]
    assert "r002|prod" not in v["printed"]
