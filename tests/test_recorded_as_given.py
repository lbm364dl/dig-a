"""dig-a records what the agent gave, or refuses it saying why; it never records something else without a word.

c056: a new map entry takes the highest numeric id + 1 (a gap or a later version of an item gave a live id again); `dig-a map` names an
id that holds entries made from different lines. c045: a CSV row with more fields than its header is refused, not cut. c051: a later
reason why a cell has no box takes back its earlier hand box. c053: a correction whose value is unchanged but whose --seen is marked
otherwise changes the marking only."""
import json

from diga import lib, pin
from diga.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture: book/p1/t7 region,maize,rice,cassava)


def _map_lines():
    return [json.loads(l) for l in (lib.source_dir("book") / "map.jsonl").read_text().splitlines() if l.strip()]


def _write_map(lines):
    (lib.source_dir("book") / "map.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))


# ---- c056: map ids --------------------------------------------------------------------------------------------------------------------

def test_next_map_id_is_the_highest_number_plus_one():
    assert lib.next_map_id([]) == "m001"
    assert lib.next_map_id([{"id": "m001"}, {"id": "m003"}]) == "m004"                 # a gap: m002 not given back, m003 not reused
    assert lib.next_map_id([{"id": "m001"}, {"id": "m002"}, {"id": "m002"}]) == "m003"  # a later version of m002: not m004
    assert lib.next_map_id([{"id": "m999"}, {"id": "odd"}]) == "m1000"


def test_map_from_over_a_gap_gives_every_entry_its_own_new_id(library, tmp_path, capsys):
    # a map with a gap (m002 never written) and a later version of m001: the old count gave m003 to every entry of one call
    _write_map([{"id": "m001", "kind": "section", "title": "Part I", "pdf_pages": [1], "basis": "x"},
                {"id": "m003", "kind": "section", "title": "Part II", "pdf_pages": [1], "basis": "x"},
                {"id": "m001", "kind": "section", "title": "Part I (renamed)", "pdf_pages": [1], "basis": "x"}])
    t = tmp_path / "c.csv"
    t.write_text("title,page\nWheat,3\nRye,4\nBarley,5\n")
    assert run("import", "book/p1/contents", str(t), "--method", "typed") == 0
    assert run("map-from", "book/p1/contents") == 0
    new = [l for l in _map_lines() if l.get("from")]
    assert [l["id"] for l in new] == ["m004", "m005", "m006"]
    assert [l["title"] for l in new] == ["Wheat", "Rye", "Barley"]
    # stored entries keep their ids: nothing renumbered
    assert [l["id"] for l in _map_lines()][:3] == ["m001", "m003", "m001"]
    assert run("map-add", "book", "--kind", "table", "--title", "Oats", "--basis", "seen") == 0
    assert _map_lines()[-1]["id"] == "m007"
    capsys.readouterr()
    assert run("map", "book") == 0
    assert "different lines" not in capsys.readouterr().out          # no clash: nothing named


def test_map_names_an_id_holding_entries_from_different_lines(library, capsys):
    _write_map([{"id": "m001", "kind": "section", "title": "Part I", "pdf_pages": [1], "basis": "bookmark"},
                {"id": "m001", "kind": "section", "title": "Wheat", "printed_page": "3", "pdf_pages": [], "basis": "contents",
                 "from": "book/p1/contents/r001"},
                {"id": "m001", "kind": "section", "title": "Rye", "printed_page": "4", "pdf_pages": [], "basis": "contents",
                 "from": "book/p1/contents/r002"},
                {"id": "m002", "kind": "section", "title": "Part II", "pdf_pages": [1], "basis": "bookmark"},
                {"id": "m002", "kind": "section", "title": "Part II", "pdf_pages": [1, 2], "basis": "bookmark"}])     # an update: no clash
    assert set(lib.map_id_clashes("book")) == {"m001"}
    capsys.readouterr()
    assert run("map", "book") == 0
    out = capsys.readouterr().out
    assert "1 id holds entries made from different lines" in out
    line = next(l for l in out.splitlines() if l.strip().startswith("m001:"))
    assert "3 different `from`" in line and "2 hidden" in line and "book/p1/contents/r001" in line and "none" in line


# ---- c045: CSV rows wider than the header ------------------------------------------------------------------------------------------------

def test_a_csv_row_with_more_fields_than_the_header_is_refused(library, tmp_path, capsys):
    t = tmp_path / "wide.csv"
    t.write_text('title,page\nWheat,3\nOils, fats and waxes,12\n"Rye,\nand spelt",4\nOats,5,\n')
    capsys.readouterr()
    assert run("import", "book/p1/list", str(t), "--method", "typed") == 1
    err = capsys.readouterr().err
    assert "2 rows with more fields than the header's 2, nothing recorded" in err
    assert "line 3: extra '12'" in err                 # the title cut at its comma would have lost ' fats and waxes' and moved 12
    assert "line 6: extra ''" in err                   # after a quoted value over two lines (4, 5) the file's own line is named
    assert not Element(lib.Ref.parse("book/p1/list")).exists()
    t.write_text('title,page\nWheat,3\n"Oils, fats and waxes",12\n')
    assert run("import", "book/p1/list", str(t), "--method", "typed") == 0
    rows = Element(lib.Ref.parse("book/p1/list")).state()["rows"]
    assert rows["r002"] == {"title": "Oils, fats and waxes", "page": "12"}


# ---- c051: a reason after a hand box takes the box back ------------------------------------------------------------------------------

def test_a_later_reason_takes_back_the_earlier_hand_box_and_a_later_box_the_reason(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    pin.set_agent_box(el, "r001", "maize", [100, 100, 150, 112], "test")
    pin.set_agent_box(el, "r002", "maize", [100, 120, 150, 132], "test")
    assert set(pin.agent_boxes(el, el.state())) == {("r001", "maize"), ("r002", "maize")}
    pin.set_unplaced(el, "r001", "maize", "the box was on the next row; the figure is under a stain", "test")
    st = el.state()
    assert set(pin.agent_boxes(el, st)) == {("r002", "maize")}
    assert pin.unplaced_reasons(el, st) == {("r001", "maize"): "the box was on the next row; the figure is under a stain"}
    # the other order, as before: a later box takes back the reason
    pin.set_agent_box(el, "r001", "maize", [100, 140, 150, 152], "test")
    st = el.state()
    assert pin.agent_boxes(el, st)[("r001", "maize")]["box"] == [100, 140, 150, 152] and pin.unplaced_reasons(el, st) == {}
    # a null box still takes a box back
    pin.set_agent_box(el, "r002", "maize", None, "test")
    assert set(pin.agent_boxes(el, el.state())) == {("r001", "maize")}


def test_pin_from_file_with_a_null_box_and_a_reason_leaves_no_old_box(library, tmp_path):
    el = Element(lib.Ref.parse("book/p1/t7"))
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"row": "r001", "col": "rice", "box": [200, 100, 240, 112]}]))
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert ("r001", "rice") in pin.agent_boxes(el, el.state())
    f.write_text(json.dumps([{"row": "r001", "col": "rice", "box": None, "why": "the earlier box held the row below"}]))
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    st = el.state()
    assert ("r001", "rice") not in pin.agent_boxes(el, st) and ("r001", "rice") in pin.unplaced_reasons(el, st)


# ---- c053: a correction of the marking alone ------------------------------------------------------------------------------------------

def test_a_correction_that_changes_only_the_marking_is_recorded_as_such(library, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    iss = el.issue("r001", "maize", "is it 120 or 128?", "test")
    assert el.state()["marked"] == {}
    capsys.readouterr()
    # value and marking both unchanged: refused as before
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "120", "--reason", "x") == 1
    assert "already reads '120'" in capsys.readouterr().err
    # printed in bold, which the reading did not keep: the marking changes, the value stands
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "**120**", "--reason", "bold in the print") == 0
    assert "the value '120' stands; marked '(none)' -> '**120**'" in capsys.readouterr().out
    ev = el.events()[-1]
    assert ev["event"] == "correct" and ev["marking_only"] is True and ev["before"] == ev["after"] == "120"
    assert ev["marked"] == "**120**" and ev["marked_before"] is None
    st = el.state()
    assert st["rows"]["r001"]["maize"] == "120" and st["marked"][("r001", "maize")] == "**120**"
    assert st["issues"][iss["id"]]["open"]               # a doubt about the value is not settled by its formatting
    # the same marking again: nothing changes, refused
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "**120**", "--reason", "x") == 1
    assert "marked '**120**'" in capsys.readouterr().err
    # another marking: accepted
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "*120*", "--reason", "italic, not bold") == 0
    assert el.state()["marked"][("r001", "maize")] == "*120*" and el.events()[-1]["marked_before"] == "**120**"
    # markup that does not stand for the value is not a change of marking
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "*128*", "--reason", "x") == 1
    assert "does not stand for '120'" in capsys.readouterr().err
