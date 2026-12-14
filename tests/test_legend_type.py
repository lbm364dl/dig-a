"""Type a reading lost: where the legend gives a type a meaning, a cell a reading asked to keep type sees in another type than the
stored one is a doubt on its type part (check:type). A reading that sees plain is no evidence: readers lose italics.

Rows cut from fao-crops-1953 (tests/data/legend): pdf 179's NOTE 'Figures in italics are estimates by the Economic Commissions …'
and Table 83 (tractors) on pdf 180, as the book's step recorded it after a look at 700 and 1300 dpi (Mexico *32 000*, Argentina
*25 000* … in italics); vlm-24baa6cd, a vision reading of that page asked to keep type, which reads every figure plain; and
Table 22 (dry peas, pdf 57) with vlm-e3650fdf, the one of its four readings asked to keep type that kept the italic Total lines."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import cli, legend as G, markup, refresh
from diga.element import Element
from diga.lib import Ref

DATA = Path(__file__).parent / "data" / "legend"
SLUG = "fao-crops-1953"
REF = f"{SLUG}/p1/table"


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of type in the legend"])


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "page")
    doc.save(tmp_path / "a.pdf")
    assert cli.main(["add", str(tmp_path / "a.pdf"), "--slug", SLUG, "--from", "made for the test"]) == 0
    assert run("import", f"{SLUG}/p1/footnotes", str(DATA / "fao-crops-1953_p179_footnotes.csv"), "--method", "typed") == 0
    return tmp_path


def _entry():
    assert run("legend", SLUG, "--add", "--mark", "italic", "--words", "Figures in italics are estimates", "--kind", "estimate",
               "--at", f"{SLUG}/p1/footnotes/r001") == 0


def _plain(tmp_path):
    f = tmp_path / "plain.csv"
    f.write_text(markup.plain((DATA / "fao-crops-1953_p180_table_marked.csv").read_text(encoding="utf-8")), encoding="utf-8")
    assert run("import", REF, str(f), "--method", "typed") == 0
    return Element(Ref.parse(REF))


def _marked():
    assert run("import", REF, str(DATA / "fao-crops-1953_p180_table_marked.csv"), "--method", "typed", "--markup") == 0
    return Element(Ref.parse(REF))


def _vlm(el):
    d = json.loads((DATA / "fao-crops-1953_p180_table_vlm-24baa6cd.json").read_text(encoding="utf-8"))
    el.add_reading("table", d["columns"], d["rows"], d["method"], "test")


def _items(el):
    got = []
    refresh._legend_items(lambda kind, where, what, fix, **kw: got.append({"what": what, "fix": fix}), el, el.state(), str(el.ref))
    return got


@pytest.mark.legend
def test_no_reading_is_demanded_for_type_at_hand_in(book):
    el = _plain(book)
    _entry()
    assert not [p for p in G.problems([el]) if "type" in p]
    assert not [i for i in _items(el) if "reread" in i["fix"]]


def test_a_reading_that_reads_a_stored_italic_plain_is_no_doubt(book):
    el = _marked()
    _vlm(el)
    _entry()
    assert G.type_parts(el, el.state()) == []
    from diga import viewer
    v = viewer.element_view(REF)
    assert v["type_readings"] == 2 and v["type_doubted"] == {}


def _crops():
    assert run("import", f"{SLUG}/p1/crops", str(DATA / "fao-crops-1953_p57_crops.csv"), "--method", "typed") == 0
    el = Element(Ref.parse(f"{SLUG}/p1/crops"))
    d = json.loads((DATA / "fao-crops-1953_p57_crops_vlm-e3650fdf.json").read_text(encoding="utf-8"))
    el.add_reading("table", d["columns"], d["rows"], d["method"], "test")
    return el


def test_a_reading_that_sees_a_type_the_cell_lacks_is_a_doubt_on_its_type_part(book):
    el = _crops()
    assert G.type_parts(el, el.state()) == []
    _entry()
    parts = G.type_parts(el, el.state())
    assert len(parts) == 46 and all(p["stored"] is None and set(p["readings"].values()) == {"italic"} for p in parts)
    assert run("check", f"{SLUG}/p1/crops") == 0
    found = [i for i in el.state()["issues"].values() if i.get("found_by") == "check:type"]
    assert len(found) == 46 and all(i["detail"]["part"] == "type" and i["open"] for i in found)
    from diga import viewer
    assert len(viewer.element_view(f"{SLUG}/p1/crops")["type_doubted"]) == 46


def test_a_type_doubt_settled_as_printed_is_not_raised_again(book):
    el = _crops()
    _entry()
    assert run("check", f"{SLUG}/p1/crops") == 0
    i = next(i for i in el.state()["issues"].values() if i.get("found_by") == "check:type")
    v = el.state()["rows"][i["row"]][i["col"]]
    assert run("confirm", f"{SLUG}/p1/crops/{i['row']}/{i['col']}", "--issue", i["id"], "--outcome", "as printed", "--seen", v) == 0
    assert run("check", f"{SLUG}/p1/crops") == 0
    assert [x["open"] for x in el.state()["issues"].values() if x.get("found_by") == "check:type" and x["row"] == i["row"]
            and x["col"] == i["col"]] == [False]


def test_type_on_a_line_whose_role_says_why_is_no_doubt_of_meaning(book):
    el = _crops()
    _entry()
    totals = [r for r, c in el.state()["rows"].items() if c.get("label") == "Total"]
    assert len(totals) == 4
    for r in totals:
        assert run("role", f"{SLUG}/p1/crops/{r}", "--as", "subtotal") == 0
    assert G.type_parts(el, el.state()) == []


def test_a_pages_head_is_not_asked_for_type(book):
    assert run("import", f"{SLUG}/p1/head", str(DATA / "fao-crops-1953_p57_crops.csv"), "--method", "typed") == 0
    el = Element(Ref.parse(f"{SLUG}/p1/head"))
    d = json.loads((DATA / "fao-crops-1953_p57_crops_vlm-e3650fdf.json").read_text(encoding="utf-8"))
    el.add_reading("table", d["columns"], d["rows"], d["method"], "test")
    _entry()
    assert G.type_entries(el) == [] and G.type_parts(el, el.state()) == []
