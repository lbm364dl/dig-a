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
    r.write_text("did it\nharness: nothing", encoding="utf-8")
    return str(r)


@pytest.mark.parametrize("done", ["", "items = true"])          # the old key is accepted and changes nothing
def test_every_unit_handed_in_has_every_element_part_of_an_item(book, tmp_path, capsys, done):
    H.path("book").write_text(HARNESS.format(done=done), encoding="utf-8")
    h = H.load("book")
    assert "part of an item" in H.brief("book", h["unit"][1], h)          # the brief says so, in every book
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 1
    assert "book/p1/t7 is part of no item" in capsys.readouterr().err
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 0
    assert [e for e in H.events("book") if e["event"] == "done"][-1]["structure"] is True


def test_items_cannot_be_switched_off(book, tmp_path, capsys):
    H.path("book").write_text(HARNESS.format(done="items = false"), encoding="utf-8")
    assert "no longer a setting" in (H.gate("book") or "")                  # no work handed out until the key goes
    assert run("map-add", "book", "--kind", "table", "--title", "maize", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 1
    assert "structure" in capsys.readouterr().err


def test_units_accepted_before_the_structure_check_are_not_failed_by_it(book, tmp_path, capsys):
    H.path("book").write_text(HARNESS.format(done=""), encoding="utf-8")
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
    # c047: accepted now, the unit no longer shows its old rejection in the status
    h, st, _ = H.state("book")
    assert st["t8"]["state"] == "done" and "why" not in st["t8"] and "part of no item" in st["t8"]["rejected_before"]
    capsys.readouterr()
    assert run("harness", "status", "book") == 0
    assert "rejected:" not in capsys.readouterr().out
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
    f.write_text("region,rice\nBantam,1\n", encoding="utf-8")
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


# ---- rows of an element as parts of items (R61: a good's block in a table, a country's block) ----------------------------------

GOODS = "region,maize\n648. Gilt ware,\nGermany,10\nBelgium,5\nTotal,15\n649. Hair,\nFrance,3\nTotal,3\n650. Hats,\nItaly,1\n"


@pytest.fixture
def goods(book):
    """book/p1/t9: three goods, each a heading row (role item) and the rows under it; the table is item m001."""
    f = book / "t9.csv"
    f.write_text(GOODS, encoding="utf-8")
    assert cli.main(["import", "book/p1/t9", str(f), "--method", "typed by hand"]) == 0
    assert cli.main(["name", "book/p1/t9", "--ours", "imports by good"]) == 0
    for r in ("r001", "r005", "r008"):
        assert run("role", f"book/p1/t9/{r}", "--as", "item", "--wide") == 0
    assert run("map-add", "book", "--kind", "table", "--title", "Imports by good", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--of", "m001", "--as", "table") == 0
    return Element(Ref.parse("book/p1/t9"))


def test_rows_of_a_table_are_parts_of_an_item(goods, capsys):
    assert run("map-add", "book", "--kind", "good", "--title", "Hair", "--pdf-pages", "1", "--parent", "m001", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--rows", "r005-r007", "--of", "m002", "--as", "rows") == 0
    rp = I.row_parts(goods)
    assert sorted(rp) == ["r005", "r006", "r007"] and rp["r005"]["item"] == "m002" and rp["r005"]["role"] == "rows"
    assert I.part_of(goods)["item"] == "m001"                         # the element stays part of its table
    ev = goods.events()[-1]
    assert ev["event"] == "rows_part_of" and ev["rows"] == ["r005", "r006", "r007"] and ev["item"] == "m002"
    # several ranges, and a set of rows: in row order
    assert I.parse_rows("r008-r009, r001", list(goods.state()["rows"])) == ["r001", "r008", "r009"]
    # overlapping ranges are refused; the same item may take more rows; taking rows back frees them
    assert run("map-add", "book", "--kind", "good", "--title", "Hats", "--pdf-pages", "1", "--parent", "m001", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--rows", "r007-r009", "--of", "m003", "--as", "rows") == 1
    assert "already part of another item: r007 (m002)" in capsys.readouterr().err
    assert run("part", "book/p1/t9", "--rows", "r007", "--none") == 0
    assert run("part", "book/p1/t9", "--rows", "r007-r009", "--of", "m003", "--as", "rows") == 0
    assert {r: v["item"] for r, v in I.row_parts(goods).items()} == {"r005": "m002", "r006": "m002", "r007": "m003", "r008": "m003",
                                                                      "r009": "m003"}
    assert run("part", "book/p1/t9", "--rows", "r009-r001", "--of", "m003") == 1          # backwards
    assert run("part", "book/p1/t9", "--rows", "r099", "--of", "m003") == 1               # no such row
    assert run("part", "book/p1/t9", "--rows", "r001") == 1                              # neither --of nor --none
    capsys.readouterr()
    assert run("part", "book/p1/t9") == 0
    out = capsys.readouterr().out
    assert "part of m001 as table" in out and "rows r005–r006 (2): part of m002 (Hair)" in out


def test_rows_from_roles_make_one_item_per_block(goods, capsys):
    capsys.readouterr()
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--kind", "good", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "3 blocks" in out and 'would make good "648. Gilt ware": rows r001–r004 (4)' in out and "dry run" in out
    assert len(I.items("book")) == 1 and not I.row_parts(goods)                        # nothing recorded
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--kind", "good") == 0   # inside the element's item by default
    m = I.items("book")
    assert [(x["title"], x["kind"], x.get("parent")) for x in list(m.values())[1:]] == [
        ("648. Gilt ware", "good", "m001"), ("649. Hair", "good", "m001"), ("650. Hats", "good", "m001")]
    rp = I.row_parts(goods)
    assert [r for r, v in rp.items() if v["item"] == "m003"] == ["r005", "r006", "r007"]
    assert [r for r, v in rp.items() if v["item"] == "m004"] == ["r008", "r009"]
    # again: the rows are taken, nothing is made
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--kind", "good") == 1
    assert "already part of m002, m003, m004" in capsys.readouterr().err and len(I.items("book")) == 4
    # a role no row has; no kind; an element in no item and no --parent
    assert run("part", "book/p1/t9", "--rows-from-roles", "section", "--kind", "good", "--dry-run") == 1
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--dry-run") == 1
    assert run("part", "book/p1/t7", "--rows-from-roles", "item", "--kind", "good", "--dry-run") == 1
    assert "part of no item: give --parent" in capsys.readouterr().err


def test_a_block_of_rows_is_shown_inside_its_table(goods):
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--kind", "good", "--title-col", "region") == 0
    rb = {"r00%d" % i: [[100, 100 + 20 * i, 400, 115 + 20 * i]] for i in range(1, 10)}
    its = {i["id"]: i for i in I.on_page("book", 1, {"book/p1/t9": [[90, 90, 410, 300]]}, row_boxes=lambda ref: rb)}
    assert set(its) == {"m001", "m002", "m003", "m004"}
    assert its["m001"]["children"] == ["m002", "m003", "m004"] and "within" not in its["m001"]
    g = its["m003"]
    assert g["within"] == "m001" and g["title"] == "649. Hair" and g["parents"] == [{"id": "m001", "kind": "table", "title": "Imports by good"}]
    assert g["parts"] == [{"ref": "book/p1/t9", "role": "rows", "rows": ["r005", "r006", "r007"]}]
    assert g["box"] == [100, 200, 400, 255] and g["boxes"] == [g["box"]]
    # the viewer: the element is still the table's part, the goods sit inside it
    pv = viewer.page_view("book", 1)
    t9 = next(e for e in pv["elements"] if e["ref"] == "book/p1/t9")
    assert t9["item"]["id"] == "m001"
    got = {i["id"]: i for i in pv["items"]}
    assert got["m002"]["within"] == "m001" and not got["m001"].get("within") and "el:t9" not in got


def test_a_block_of_rows_of_an_element_in_no_item_sits_inside_its_own_entry(book):
    f = book / "t9.csv"
    f.write_text(GOODS, encoding="utf-8")
    assert cli.main(["import", "book/p1/t9", str(f), "--method", "typed by hand"]) == 0
    assert run("map-add", "book", "--kind", "good", "--title", "Hair", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--rows", "r005-r007", "--of", "m001") == 0
    got = {i["id"]: i for i in viewer.page_view("book", 1)["items"]}
    assert got["m001"]["within"] == "el:t9" and got["el:t9"]["children"] == ["m001"]


def test_hand_in_does_not_ask_for_row_items(goods, tmp_path):
    H.path("book").write_text(HARNESS.format(done=""), encoding="utf-8")
    assert run("part", "book/p1/t7", "--of", "m001", "--as", "table") == 0
    assert I.problems([goods, Element(Ref.parse("book/p1/t7"))]) == []                 # whole elements in items: enough
    assert run("part", "book/p1/t9", "--rows-from-roles", "item", "--kind", "good") == 0    # optional structure: changes nothing
    assert I.problems([goods]) == []
    assert run("harness", "done", "book", "t7", "--report", report(tmp_path)) == 0
    assert run("part", "book/p1/t9", "--rows", "r001-r009", "--none") == 0
    assert run("part", "book/p1/t9", "--none") == 0             # rows in an item do not make the element part of one
    assert run("map-add", "book", "--kind", "good", "--title", "Hair", "--pdf-pages", "1", "--basis", "seen") == 0
    assert run("part", "book/p1/t9", "--rows", "r005-r007", "--of", "m002") == 0
    ps = I.problems([goods])
    assert len(ps) == 1 and "book/p1/t9 is part of no item" in ps[0]
    h = H.load("book")
    assert "block of its rows" in H.brief("book", h["unit"][1], h)                     # the brief names row items in general words
