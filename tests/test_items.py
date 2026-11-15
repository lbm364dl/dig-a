"""R61: items (entries, articles, tables, page furniture) made of elements, possibly over pages and inside other items; the viewer opens a
page on its items, and on an element in no item as a thing of its own; every unit handed in has every element part of one."""
import pytest

from diga import cli, harness as H, items as I, lib, viewer
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)

pytestmark = pytest.mark.structure        # the structure check at hand-in is on here, as in dig-a (tests/conftest.py)


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of items"])


def test_an_item_holds_its_parts_and_the_page_opens_on_it(book, capsys):
    assert run("map-add", "book", "--kind", "section", "--title", "Part I", "--pdf-pages", "1", "2", "--basis", "contents") == 0
    assert run("map-add", "book", "--kind", "entry", "--title", "maize", "--pdf-pages", "1", "2", "--parent", "m001", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m002", "--as", "text", "--continues-on", "2") == 0
    assert run("part", "book/p2/t8", "--of", "m002", "--as", "table", "--continues-from", "1") == 0
    p = I.part_of(Element(Ref.parse("book/p1/t7")))
    assert p == {"item": "m002", "role": "text", "continues_from": None, "continues_on": 2}
    its = I.on_page("book", 1, {"book/p1/t7": [[100, 100, 400, 300]]})
    assert len(its) == 1 and its[0]["title"] == "maize" and its[0]["on"] == 2 and its[0]["box"] == [100, 100, 400, 300]
    assert its[0]["parents"] == [{"id": "m001", "kind": "section", "title": "Part I"}]
    pv = viewer.page_view("book", 1)
    assert pv["items"] and pv["items"][0]["id"] == "m002"
    assert next(e for e in pv["elements"] if e["ref"] == "book/p1/t7")["item"]["id"] == "m002"


def test_an_item_must_exist_and_hold_the_page(book, capsys):
    assert run("part", "book/p1/t7", "--of", "m009", "--as", "text") == 1
    assert "no item m009" in capsys.readouterr().err
    assert run("map-add", "book", "--kind", "entry", "--title", "barley", "--pdf-pages", "2", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "text") == 1
    assert "not 1" in capsys.readouterr().err


HARNESS = """
[book]
slug = "book"
[plan]
status = "ready"
[method]
summary = "typed"
[done]
coverage_no_unheld_lines = false
{done}
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t7"
pages = [1]
[[unit]]
id = "t8"
pages = [2]
"""


def report(tmp_path):
    r = tmp_path / "r.md"
    r.write_text("did it\nharness: nothing")
    return str(r)


@pytest.mark.parametrize("done", ["", "items = true"])          # the old key is accepted and changes nothing
def test_every_unit_handed_in_has_every_element_part_of_an_item(book, tmp_path, capsys, done):
    H.path("book").write_text(HARNESS.format(done=done))
    h = H.load("book")
    assert "part of an item" in H.brief("book", h["unit"][1], h)          # the brief says so, in every book
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 1
    assert "book/p1/t7 is part of no item" in capsys.readouterr().err
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 0
    assert [e for e in H.events("book") if e["event"] == "done"][-1]["structure"] is True


def test_items_cannot_be_switched_off(book, tmp_path, capsys):
    H.path("book").write_text(HARNESS.format(done="items = false"))
    assert "no longer a setting" in (H.gate("book") or "")                  # no work handed out until the key goes
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 1
    assert "structure" in capsys.readouterr().err


def test_units_accepted_before_the_structure_check_are_not_failed_by_it(book, tmp_path, capsys):
    H.path("book").write_text(HARNESS.format(done=""))
    for u in ("t7", "t8"):         # accepted before items were asked for: their done events carry no `structure`
        lib.append_jsonl(H.log_path("book"), lambda ex, u=u: {"event": "done", "unit": u, "at": lib.now(), "by": "old", "report": "x"})
    h, st, _ = H.state("book")
    assert H.verify("book", st["t7"]["unit"], h) == []                          # a recheck
    assert H.verify("book", st["t7"]["unit"], h, fresh=True) == []              # a refresh's hand-in
    assert run("harness", "recheck", "book") == 0
    assert "0 no longer pass" in capsys.readouterr().out
    # a unit handed in again is held to it, and so is its recheck afterwards
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "rejected", "unit": "t8", "at": lib.now(), "by": "x", "why": "redo"})
    assert run("harness", "done", "book", "t8", "--report", report(tmp_path)) == 1
    assert run("map-add", "book", "--kind", "table", "--title", "rice", "--pdf-pages", "2", "--basis", "seen") == 0
    assert run("part", "book/p2/t8", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t8", "--report", report(tmp_path)) == 0
    I.set_part(Element(Ref.parse("book/p2/t8")), None, None, "test")         # taken out of its item: the recheck fails it
    h, st, _ = H.state("book")
    assert any("part of no item" in p for p in H.verify("book", st["t8"]["unit"], h))


def test_a_page_with_no_items_opens_on_its_elements_as_things_of_their_own(book):
    pv = viewer.page_view("book", 1)
    assert [i["id"] for i in pv["items"]] == ["el:t7"]
    it = pv["items"][0]
    assert it["implicit"] and it["kind"] == "table" and it["title"] == "table t7" and it["parts"] == [{"ref": "book/p1/t7", "role": "table"}]
    assert pv["elements"][0]["item"] == {"id": "el:t7", "role": "table", "title": "table t7", "kind": "table", "implicit": True}
    # an element in an item gets no implicit entry; one beside it in no item still does
    f = book / "t9.csv"
    f.write_text("region,rice\nBantam,1\n")
    assert cli.main(["import", "book/p1/t9", str(f), "--method", "typed by hand"]) == 0
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    pv = viewer.page_view("book", 1)
    assert sorted(i["id"] for i in pv["items"]) == ["el:t9", "m001"]
    assert next(i for i in pv["items"] if i["id"] == "m001").get("implicit") is None
    assert {e["element"]: e["item"]["id"] for e in pv["elements"]} == {"t7": "m001", "t9": "el:t9"}


def test_an_entry_already_in_the_map_can_be_put_in_its_section(book, capsys):
    assert run("map-add", "book", "--kind", "entry", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "section", "--title", "Cereals", "--pdf-pages", "1", "--basis", "heading on pdf 1") == 0
    assert run("map-set", "book", "m001", "--parent", "m002") == 0
    assert run("map-set", "book", "m002", "--add-pages", "2") == 0
    m = I.items("book")
    assert m["m001"]["parent"] == "m002" and m["m002"]["pdf_pages"] == [1, 2]
    assert run("map-set", "book", "m002", "--parent", "m001") == 1                 # no cycle
    assert "cannot be its parent" in capsys.readouterr().err
