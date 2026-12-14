"""An item of the map that duplicates another is dropped, keeping its history (`map-set mNNN --same-as mMMM --reason …`, `--drop "why"`):
the map and the commands that read it skip it, and what was part of it or sat in it is shown in mMMM."""
import json

import pytest

from diga import cli, items as I, lib, viewer
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of dropping map items"])


@pytest.fixture
def mapped(book):
    """m001 section; m002 and m003 the same table (m003 the complete one, on both pages), m004 a block of rows inside m002;
    book/p1/t7 is part of m002, its first row part of m004, book/p2/t8 part of m003."""
    assert run("map-add", "book", "--kind", "section", "--title", "Part I", "--pdf-pages", "1", "2", "--basis", "contents") == 0
    assert run("map-add", "book", "--kind", "table", "--title", "Tobacco", "--pdf-pages", "1", "--parent", "m001", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "table", "--title", "Tobacco", "--pdf-pages", "1", "2", "--parent", "m001", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "country", "--title", "Cuba", "--pdf-pages", "1", "--parent", "m002", "--basis", "rows") == 0
    assert run("part", "book/p1/t7", "--of", "m002", "--as", "table") == 0
    el = Element(Ref.parse("book/p1/t7"))
    first = next(iter(el.state()["rows"]))
    assert run("part", "book/p1/t7", "--rows", first, "--of", "m004", "--as", "rows") == 0
    assert run("part", "book/p2/t8", "--of", "m003", "--as", "table") == 0
    return first


def lines():
    return [json.loads(l) for l in (lib.source_dir("book") / "map.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def test_a_dropped_item_leaves_the_map_and_what_was_in_it_is_shown_in_the_other(mapped, capsys):
    capsys.readouterr()
    assert run("find", "book", "Tobacco") == 0
    assert capsys.readouterr().out.count("— Tobacco") == 2           # both, before the drop
    before = len(lines())
    assert run("map-set", "book", "m002", "--same-as", "m003", "--reason", "the same Table 45; m003 has all its pages") == 0
    out = capsys.readouterr().out
    assert "m002 dropped" in out and "m004 now shown in m003" in out
    # the history stays: the old line and a new version marked dropped
    ls = lines()
    assert len(ls) == before + 1
    assert [l for l in ls if l["id"] == "m002"][0].get("dropped") is None
    assert ls[-1]["id"] == "m002" and ls[-1]["dropped"] is True and ls[-1]["same_as"] == "m003" and "Table 45" in ls[-1]["drop_reason"]
    # read_map / items(): gone; everything=True still holds it
    assert "m002" not in {m["id"] for m in lib.read_map("book")} and "m002" not in I.items("book")
    assert any(m["id"] == "m002" and m["dropped"] for m in lib.read_map("book", everything=True))
    # the child sits in m003 now, as shown; its own record is unchanged
    kid = I.items("book")["m004"]
    assert kid["parent"] == "m003" and kid["parent_dropped"] == "m002"
    assert [l for l in lines() if l["id"] == "m004"][-1]["parent"] == "m002"
    # the element and the rows that were part of m002 are read as parts of m003
    el = Element(Ref.parse("book/p1/t7"))
    p = I.part_of(el)
    assert p["item"] == "m003" and p["item_dropped"] == "m002"
    assert I.row_parts(el)[mapped]["item"] == "m004"
    its = {i["id"]: i for i in I.on_page("book", 1, {"book/p1/t7": [[100, 100, 400, 300]]})}
    assert "m002" not in its and "book/p1/t7" in [x["ref"] for x in its["m003"]["parts"]]
    assert [q["id"] for q in its["m004"]["parents"]] == ["m003", "m001"]
    pv = viewer.page_view("book", 1)
    assert "m002" not in {i["id"] for i in pv["items"]}
    assert next(e for e in pv["elements"] if e["ref"] == "book/p1/t7")["item"]["id"] == "m003"
    # `dig-a map` and `dig-a find` skip it; the map says it was dropped
    assert run("map", "book") == 0
    out = capsys.readouterr().out
    assert not any(l.startswith("m002 ") for l in out.splitlines()) and "m003 " in out
    assert "1 item dropped, not shown: m002 (the same as m003)" in out
    assert run("find", "book", "Tobacco") == 0
    out = capsys.readouterr().out
    assert out.count("— Tobacco") == 1, out          # one map line: m003 (m002 dropped)
    # the hand-in check: the element is still part of an item
    assert not I.problems([el])
    # a dropped item takes no new part and no change, and says which item stands for it
    assert run("part", "book/p1/t7", "--of", "m002", "--as", "table") == 1
    assert "as the same as m003: use m003" in capsys.readouterr().err
    assert run("map-set", "book", "m002", "--title", "x") == 1
    assert run("map-set", "book", "m002", "--same-as", "m003", "--reason", "again") == 1


def test_new_items_are_numbered_as_before_and_other_items_are_untouched(mapped, capsys):
    untouched = {m["id"]: m for m in lib.read_map("book") if m["id"] in ("m001", "m003")}
    assert run("map-set", "book", "m002", "--same-as", "m003", "--reason", "same table") == 0
    assert {m["id"]: m for m in lib.read_map("book") if m["id"] in ("m001", "m003")} == untouched
    assert run("map-add", "book", "--kind", "table", "--title", "Hops", "--pdf-pages", "2", "--basis", "seen") == 0
    assert lines()[-1]["id"] == "m005"         # the highest id + 1 (c056), the dropped m002 and its update line taking no number


def test_refusals(mapped, capsys):
    assert run("map-set", "book", "m002", "--same-as", "m099", "--reason", "x") == 1
    assert "no item m099" in capsys.readouterr().err
    assert run("map-set", "book", "m002", "--same-as", "m002", "--reason", "x") == 1
    assert "same as itself" in capsys.readouterr().err
    assert run("map-set", "book", "m002", "--same-as", "m003") == 1           # a reason is needed
    assert "missing: --reason" in capsys.readouterr().err
    assert run("map-set", "book", "m002", "--drop", "a duplicate") == 1       # m004 sits in it: where does it go?
    assert "has items in it (m004)" in capsys.readouterr().err
    assert run("map-set", "book", "m001", "--same-as", "m002", "--reason", "x") == 1     # m002 sits in m001
    assert "sits in m001" in capsys.readouterr().err
    assert run("map-set", "book", "m003", "--same-as", "m002", "--reason", "x") == 1     # m003 is on pdf 2, m002 is not
    assert "on pdf 2, m002 is not" in capsys.readouterr().err
    assert run("map-set", "book", "m002", "--same-as", "m003", "--reason", "x", "--title", "y") == 1
    assert len([l for l in lines() if l.get("dropped")]) == 0


def test_drop_without_another_item(mapped, capsys):
    assert run("map-set", "book", "m003", "--drop", "a mistake") == 1         # book/p2/t8 is part of it
    assert "book/p2/t8 is part of m003" in capsys.readouterr().err
    assert run("map-add", "book", "--kind", "table", "--title", "Stray", "--pdf-pages", "2", "--basis", "seen") == 0
    stray = lines()[-1]["id"]
    assert run("map-set", "book", stray, "--drop", "mapped by mistake: no such table is printed") == 0
    assert stray not in I.items("book") and lines()[-1].get("same_as") is None
