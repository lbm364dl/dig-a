"""`map-set SLUG mNNN --pages PDF …` sets an item's pdf pages (a page mapped by mistake taken away; refused while a part of the item
sits there) and `--kind KIND` changes its kind (a bookmark mapped as a section that is a table): each a new version in map.jsonl."""
import json

import pytest

from diga import cli, harness as H, items as I, lib, printrefs
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8; the pdf has 3 pages)


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of map-set --pages / --kind"])


def lines():
    return [json.loads(l) for l in (lib.source_dir("book") / "map.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


@pytest.fixture
def mapped(book):
    """m001 'CUADRO XXX' (a section, as bookmarks map it) on pdf 1, 2, 3, printed on 1-2: book/p1/t7 is part of it; m002 on pdf 2,
    whose first row of book/p2/t8 is part of m002's block m003."""
    assert run("map-add", "book", "--kind", "section", "--title", "CUADRO XXX", "--pdf-pages", "1", "2", "3", "--basis", "bookmarks") == 0
    assert run("map-add", "book", "--kind", "section", "--title", "CUADRO XXXI", "--pdf-pages", "2", "--basis", "bookmarks") == 0
    assert run("map-add", "book", "--kind", "country", "--title", "Bantam", "--pdf-pages", "2", "--parent", "m002", "--basis", "rows") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert run("part", "book/p2/t8", "--of", "m002", "--as", "table") == 0
    first = next(iter(Element(Ref.parse("book/p2/t8")).state()["rows"]))
    assert run("part", "book/p2/t8", "--rows", first, "--of", "m003", "--as", "rows") == 0
    return first


def test_pdf_pages_takes_away_a_page_with_nothing_of_the_item_on_it(mapped, capsys):
    before = lines()
    assert run("map-set", "book", "m001", "--pages", "1", "2") == 0
    assert "pdf [1, 2]" in capsys.readouterr().out
    ls = lines()
    assert ls[:len(before)] == before and len(ls) == len(before) + 1          # one new version; the old lines stay
    assert ls[-1]["id"] == "m001" and ls[-1]["pdf_pages"] == [1, 2] and ls[-1]["by"] == "test"
    assert {k: v for k, v in ls[-1].items() if k not in ("pdf_pages", "at")} == {k: v for k, v in before[0].items() if k not in ("pdf_pages", "at")}
    assert I.items("book")["m001"]["pdf_pages"] == [1, 2]
    assert run("map", "book") == 0
    out = capsys.readouterr().out
    assert next(l for l in out.splitlines() if l.startswith("m001 ")).count("pdf 1,2 ") == 1
    # the page taken away: a part can no longer be put there, the notes of the item are looked for on its pages only
    assert run("part", "book/p2/t8", "--of", "m001", "--as", "table") == 0          # pdf 2 still the item's
    assert run("map-set", "book", "m001", "--pdf-pages", "2", "1", "2") == 0     # given in any order, kept once (--pdf-pages as map-add)
    assert lines()[-1]["pdf_pages"] == [1, 2]
    assert printrefs.item_notes(Element(Ref.parse("book/p1/t7"))) == []


def test_pdf_pages_refuses_to_take_a_page_a_part_of_the_item_sits_on(mapped, capsys):
    n = len(lines())
    assert run("map-set", "book", "m001", "--pages", "2", "3") == 1
    err = capsys.readouterr().err
    assert "book/p1/t7 is part of m001 on pdf 1" in err
    # rows part of the item are named too
    assert run("map-set", "book", "m003", "--pages", "1") == 1
    assert f"book/p2/t8 row {mapped} is part of m003 on pdf 2" in capsys.readouterr().err
    # a part recorded in an item dropped as the same as this one counts as this one's
    assert run("map-add", "book", "--kind", "section", "--title", "CUADRO XXX", "--pdf-pages", "1", "--basis", "bookmarks") == 0
    assert run("part", "book/p1/t7", "--of", "m004", "--as", "table") == 0
    assert run("map-set", "book", "m004", "--same-as", "m001", "--reason", "the same cuadro") == 0
    capsys.readouterr()
    assert run("map-set", "book", "m001", "--pages", "2") == 1
    assert "book/p1/t7 is part of m001" in capsys.readouterr().err
    assert len(lines()) == n + 2          # the refusals wrote nothing
    # with --add-pages, with nothing, or with a drop: refused
    assert run("map-set", "book", "m001", "--pages", "1", "--add-pages", "3") == 1
    assert "one or the other" in capsys.readouterr().err
    assert run("map-set", "book", "m001", "--pages", "1", "--same-as", "m002", "--reason", "x") == 1
    assert run("map-set", "book", "m002", "--kind", "table", "--drop", "x") == 1
    assert len(lines()) == n + 2


def test_kind_changes_the_kind_and_what_reads_the_map_reads_it(mapped, capsys):
    assert run("map-set", "book", "m001", "--kind", "table") == 0
    assert "m001: table · CUADRO XXX" in capsys.readouterr().out
    assert lines()[-1]["kind"] == "table" and lines()[-1]["title"] == "CUADRO XXX" and lines()[-1]["pdf_pages"] == [1, 2, 3]
    assert I.items("book")["m001"]["kind"] == "table"
    assert run("map", "book") == 0
    assert next(l for l in capsys.readouterr().out.splitlines() if l.startswith("m001 ")).startswith("m001  table  — CUADRO XXX")
    assert run("find", "book", "CUADRO XXX\\b") == 0
    out = capsys.readouterr().out
    assert "table  — CUADRO XXX" in out and "section  — CUADRO XXX (" not in out
    # the page's items (viewer, refs, hand-in) read it: as 'page' it is the page's furniture
    its = {i["id"]: i for i in I.on_page("book", 1, {"book/p1/t7": [[100, 100, 400, 300]]})}
    assert its["m001"]["kind"] == "table" and not its["m001"]["furniture"]
    assert run("map-set", "book", "m001", "--kind", "page") == 0
    assert I.on_page("book", 1, {})[0]["furniture"]
    assert run("refs", "book/p1/t7") == 0
    assert not I.problems([Element(Ref.parse("book/p1/t7"))])         # the hand-in check: still part of an item
    # the plan check: a part the map names needs an anchor
    assert run("map-set", "book", "m001", "--kind", "part") == 0
    assert any("map m001 (part 'CUADRO XXX'" in p for p in H.plan_substance("book", {}, None))
    assert run("map-set", "book", "m001", "--kind", " ") == 1


def test_old_map_lines_read_as_before(book, capsys):
    """Lines written before these options (no `by`/`at`, a `label`, `printed_page`) read as they did, and the new options write a
    version from them that changes only what was asked."""
    old = [{"id": "m001", "kind": "section", "label": "CUADRO XXX", "title": "EJIDOS", "printed_page": "64", "pdf_pages": [1, 2, 3],
            "basis": "bookmarks"},
           {"id": "m002", "kind": "table", "title": "Hops", "pdf_pages": [2], "basis": "seen", "parent": "m001"}]
    (lib.source_dir("book") / "map.jsonl").write_text("".join(json.dumps(m) + "\n" for m in old), encoding="utf-8")
    assert lib.read_map("book") == old and I.items("book") == {m["id"]: m for m in old}
    assert run("map", "book") == 0
    out = capsys.readouterr().out
    assert "m001  section CUADRO XXX — EJIDOS   printed p.64, pdf 1,2,3" in out and "m002  table  — Hops" in out
    assert run("map-set", "book", "m001", "--pages", "1", "2", "--kind", "table") == 0
    new = lines()[-1]
    assert {k: v for k, v in new.items() if k not in ("by", "at")} == {**old[0], "pdf_pages": [1, 2], "kind": "table"}
    assert I.items("book")["m002"] == old[1]
    # numbering of new items as before: by the lines of the map
    assert run("map-add", "book", "--kind", "table", "--title", "Rye", "--pdf-pages", "3", "--basis", "seen") == 0
    assert lines()[-1]["id"] == "m003"      # the highest id + 1, not the count of lines (an update line is not an id)


def test_pages_outside_the_book_are_refused(mapped, capsys):
    """The fixture's pdf has 3 pages: a page past it, or 0, is refused and nothing is written."""
    n = len(lines())
    assert run("map-set", "book", "m001", "--pages", "1", "4") == 1
    assert "pdf 4 is outside the book (3 pages)" in capsys.readouterr().err
    assert run("map-set", "book", "m001", "--pages", "0", "1", "9") == 1
    assert "pdf 0, 9 are outside the book (3 pages)" in capsys.readouterr().err
    assert len(lines()) == n and I.items("book")["m001"]["pdf_pages"] == [1, 2, 3]


def test_add_pages_same_as_and_drop_unchanged(mapped, capsys):
    """--add-pages, --same-as and --drop do what they did; a page --add-pages gives is not checked against the book (as before)."""
    assert run("map-set", "book", "m002", "--add-pages", "3") == 0
    assert I.items("book")["m002"]["pdf_pages"] == [2, 3]
    assert run("map-add", "book", "--kind", "table", "--title", "dup", "--pdf-pages", "3", "--basis", "seen") == 0
    assert lines()[-1]["id"] == "m004"      # the highest id + 1, the update line of m002 taking no number (c056)
    assert run("map-set", "book", "m004", "--same-as", "m002", "--reason", "the same") == 0
    assert "m004" not in I.items("book")
    assert run("map-add", "book", "--kind", "table", "--title", "gone", "--pdf-pages", "3", "--basis", "seen") == 0
    assert lines()[-1]["id"] == "m005"      # m004 dropped is not given again
    assert run("map-set", "book", "m005", "--drop", "mapped by mistake") == 0
    assert "m005" not in I.items("book")
