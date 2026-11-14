"""R61: items (entries, articles, tables, page furniture) made of elements, possibly over pages and inside other items; the viewer opens a
page on its items; a book can require every element to be part of one."""
from diga import cli, harness as H, items as I, viewer
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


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


def test_a_book_can_require_every_element_to_be_part_of_an_item(book, tmp_path):
    H.path("book").write_text("""
[book]
slug = "book"
[plan]
status = "ready"
[method]
summary = "typed"
[done]
coverage_no_unheld_lines = false
items = true
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t7"
pages = [1]
""")
    r = tmp_path / "r.md"
    r.write_text("did it\\nharness: nothing")
    assert run("harness", "done", "book", "t7", "--report", str(r)) == 1
    assert run("map-add", "book", "--kind", "entry", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "text") == 0
    assert run("harness", "done", "book", "t7", "--report", str(r)) == 0


def test_an_entry_already_in_the_map_can_be_put_in_its_section(book, capsys):
    assert run("map-add", "book", "--kind", "entry", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("map-add", "book", "--kind", "section", "--title", "Cereals", "--pdf-pages", "1", "--basis", "heading on pdf 1") == 0
    assert run("map-set", "book", "m001", "--parent", "m002") == 0
    assert run("map-set", "book", "m002", "--add-pages", "2") == 0
    m = I.items("book")
    assert m["m001"]["parent"] == "m002" and m["m002"]["pdf_pages"] == [1, 2]
    assert run("map-set", "book", "m002", "--parent", "m001") == 1                 # no cycle
    assert "cannot be its parent" in capsys.readouterr().err
