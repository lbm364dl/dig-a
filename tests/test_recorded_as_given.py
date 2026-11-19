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
    return [json.loads(l) for l in (lib.source_dir("book") / "map.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def _write_map(lines):
    (lib.source_dir("book") / "map.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines), encoding="utf-8")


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
    t.write_text("title,page\nWheat,3\nRye,4\nBarley,5\n", encoding="utf-8")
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
    t.write_text('title,page\nWheat,3\nOils, fats and waxes,12\n"Rye,\nand spelt",4\nOats,5,\n', encoding="utf-8")
    capsys.readouterr()
    assert run("import", "book/p1/list", str(t), "--method", "typed") == 1
    err = capsys.readouterr().err
    assert "2 rows with more fields than the header's 2, nothing recorded" in err
    assert "line 3: extra '12'" in err                 # the title cut at its comma would have lost ' fats and waxes' and moved 12
    assert "line 6: extra ''" in err                   # after a quoted value over two lines (4, 5) the file's own line is named
    assert not Element(lib.Ref.parse("book/p1/list")).exists()
    t.write_text('title,page\nWheat,3\n"Oils, fats and waxes",12\n', encoding="utf-8")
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
    f.write_text(json.dumps([{"row": "r001", "col": "rice", "box": [200, 100, 240, 112]}]), encoding="utf-8")
    assert run("pin", "book/p1/t7", "--from-file", str(f)) == 0
    assert ("r001", "rice") in pin.agent_boxes(el, el.state())
    f.write_text(json.dumps([{"row": "r001", "col": "rice", "box": None, "why": "the earlier box held the row below"}]), encoding="utf-8")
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


def test_a_plain_seen_on_a_marked_cell_drops_the_marking(library, capsys):
    # iia c053: markup a reading put on a cell the print shows plain could not be taken off (fix refused the unchanged value)
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "**120**", "--reason", "bold") == 0
    capsys.readouterr()
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "120", "--reason", "printed plain") == 0
    assert "marked '**120**' -> '(none: printed plain)'" in capsys.readouterr().out
    st = el.state()
    assert st["rows"]["r001"]["maize"] == "120" and ("r001", "maize") not in st["marked"]
    # plain again on a plain cell: nothing changes, refused as before
    assert run("fix", "book/p1/t7/r001/maize", "--to", "120", "--seen", "120", "--reason", "x") == 1
    assert "already reads '120'" in capsys.readouterr().err


# ---- iia c050: a key set aside by the reading follows its column through every rename ------------------------------------------------

def test_a_set_aside_key_follows_a_column_renamed_twice(library):
    el = Element(lib.Ref.parse("book/p1/keys"))
    el.add_reading("table", [{"id": "region"}, {"id": "y1928"}], [{"id": "r001", "cells": {"region": "Bantam", "y1928": "120"}}],
                   {"reader": "test", "footnote_keys_moved_out": {"r001": {"y1928": "(4)"}}}, "test")
    assert el.keys() == {("r001", "y1928"): "(4)"}
    assert run("rename-column", "book/p1/keys", "y1928", "p1928_29", "--reason", "printed 1928-29") == 0
    assert run("rename-column", "book/p1/keys", "p1928_29", "p1928_29_1932_33", "--reason", "printed 1928-29/1932-33") == 0
    assert el.keys() == {("r001", "p1928_29_1932_33"): "(4)"}          # one step left it under p1928_29, a column gone
    assert run("key", "book/p1/keys/r001/p1928_29_1932_33", "--set", "4)", "--seen", "4) 120") == 0
    assert el.keys() == {("r001", "p1928_29_1932_33"): "4)"}


def test_name_help_says_the_length_limit(capsys):
    # iia c055: the 64-character limit was learned only by failing
    from diga import cli, names
    try:
        cli.main(["name", "--help"])
    except SystemExit:
        pass
    assert f"at most {names.MAX} characters" in " ".join(capsys.readouterr().out.split())


def test_number_columns_moves_the_keys_set_aside_with_the_columns():
    # iia c050 (p345 t86): --number-columns made the column c01 but its keys stayed under '1928_29_1932_33'
    from diga import cli
    cols = [{"id": "pays", "name": "Pays"}, {"id": "1928_29_1932_33", "name": "1928-29/1932-33"}, {"id": "1933_34", "name": "1933-34"}]
    rows = [{"id": "r001", "cells": {"pays": "Corée", "1928_29_1932_33": "9", "1933_34": "—"}, "marked": {"pays": "*Corée*"}}]
    method = {"footnote_keys_moved_out": {"r001": {"1928_29_1932_33": "1)"}}}
    cli.number_columns(cols, rows, method)
    assert [c["id"] for c in cols] == ["label", "c01", "c02"] and cols[1]["name"] == "1928-29/1932-33"
    assert rows[0]["cells"] == {"label": "Corée", "c01": "9", "c02": "—"} and rows[0]["marked"] == {"label": "*Corée*"}
    assert method["footnote_keys_moved_out"] == {"r001": {"c01": "1)"}}


def test_keys_of_a_reading_numbered_after_it_was_keyed_find_their_columns(library):
    # legacy of c050: readings stored with the keys under the ids their names gave (cut at 24, duplicates _2), columns numbered c01…
    el = Element(lib.Ref.parse("book/p1/legacy"))
    el.add_reading("table", [{"id": "label", "name": "label"}, {"id": "c01", "name": "1928-1932"}, {"id": "c02", "name": "1928-1932"},
                             {"id": "c03", "name": "SUPERFICIE TOTALE 1928-1932"}],
                   [{"id": "r001", "cells": {"label": "Corée", "c01": "9", "c02": "12", "c03": "40"}}],
                   {"reader": "test", "footnote_keys_moved_out": {"r001": {"1928_1932_2": "1)", "superficie_totale_1928_1": "2)",
                                                                           "1928_1932": "3)"}}}, "test")
    assert el.keys() == {("r001", "c02"): "1)", ("r001", "c03"): "2)", ("r001", "c01"): "3)"}


def test_keys_follow_renames_that_shift_ids_along(library):
    # judge 0aec (Mulhall p27 t03: wheat -> label, rye -> wheat, …): chaining the renames sent rye's key to 'label'
    el = Element(lib.Ref.parse("book/p1/shift"))
    el.add_reading("table", [{"id": "a"}, {"id": "b"}, {"id": "c"}],
                   [{"id": "r001", "cells": {"a": "Bantam", "b": "120", "c": "30"}, "marked": {"b": "*120*"}}],
                   {"reader": "test", "footnote_keys_moved_out": {"r001": {"b": "1)", "c": "2)"}}}, "test")
    assert run("rename-column", "book/p1/shift", "a", "label", "--reason", "x") == 0
    assert run("rename-column", "book/p1/shift", "b", "a", "--reason", "x") == 0
    assert run("rename-column", "book/p1/shift", "c", "b", "--reason", "x") == 0
    st = el.state()
    assert [c["id"] for c in st["columns"]] == ["label", "a", "b"]
    assert el.keys() == {("r001", "a"): "1)", ("r001", "b"): "2)"}
    assert st["marked"] == {("r001", "a"): "*120*"}
