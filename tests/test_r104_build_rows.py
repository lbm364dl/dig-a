"""R104, the cause: a page's build named lines of a table the reader was never shown.

Seen on tabgencom-fr-1928-p1 pdf 62: the build reading (vlm-5d3be4d8, 2026-11-18) gave block b004 as the table `imp` whole (the
column-head strip, group "Importations table header") and b007 as `imp/r001-r056`; the table had had 72 lines since 2026-11-11.
The reader is shown the lines only of a part of a few lines of text (head, footnotes); for a table of figures the run was the
model's guess at the count, and dig-a took it as the record: r057-r072 stood in no block and the viewer drew them as a second table.
Also exp/r001-r045 for a 54-line table on the same page. Across the library 122 parts had such guessed lines (tabgencom 77).
"""
import json

from diga import blocks, lib, pin, readers, viewer
from diga.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture)

P = "book/p1"


def _table(tmp_path, name, n):
    """A table of figures of n lines (as imp on pdf 62: a label, a unit, figures)."""
    f = tmp_path / f"{name}.csv"
    f.write_text("label,unit,qty,val\n" + "".join(f"Marchandise {i},Qx,{1000 + i}.{i:03d},{20 + i}\n" for i in range(1, n + 1)))
    assert run("import", f"{P}/{name}", str(f), "--method", "typed by hand") == 0


def _head(tmp_path, lines):
    f = tmp_path / "head.txt"
    f.write_text("text\n" + "\n".join(lines) + "\n")
    assert run("import", f"{P}/head", str(f), "--kind", "text", "--method", "typed") == 0


def _placed(tx):
    """The build's blocks boxed on the page (as `dig-a pin` leaves them), so the viewer draws the page from it."""
    st = tx.state()
    cells = [{"row": r, "col": "text", "box": [11.0, 40.0 + 20 * i, 488.0, 52.0 + 20 * i], "how": "agent", "status": "traced"}
             for i, r in enumerate(st["rows"])]
    lib.write_json(pin.sidecar_path(tx), {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "cells": cells, "header": []})


PAGE = [{"label": "Page heading", "box": [11.0, 48.0, 975.0, 983.0]}]


def _stored_build_of_p62():
    """The build as it was stored on pdf 62 (its rows, trimmed to imp and the head)."""
    tx = Element(lib.Ref.parse(f"{P}/text"))
    rows = [{"id": "b001", "cells": {"text": "▦"}, "role": "page-number", "part": f"{P}/head", "part_rows": ["r001"]},
            {"id": "b004", "cells": {"text": "▦"}, "role": "table", "part": f"{P}/imp",
             "path": PAGE + [{"label": "Importations table header", "box": [11.0, 75.0, 488.0, 141.0]}]},
            {"id": "b006", "cells": {"text": "▦"}, "role": "heading", "part": f"{P}/head", "part_rows": ["r002"], "path": PAGE},
            {"id": "b007", "cells": {"text": "▦"}, "role": "table", "part": f"{P}/imp",
             "part_rows": [f"r{i:03d}" for i in range(1, 57)], "path": PAGE}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "prompt_version": "2026-11-17a"}, "test")
    _placed(tx)
    return tx


def test_a_stored_build_does_not_take_lines_the_reader_was_never_shown(library, capsys):  # noqa: F811
    _table(library, "imp", 72)
    _head(library, ["74", "COMMERCE DE LA FRANCE AVEC LES PAYS ÉTRANGERS"])
    tx = _stored_build_of_p62()
    st = tx.state()
    said = blocks.build_said(st, tx.reading(st["base"]))
    assert said["b007"]["part_rows"] is None and said["b004"]["part_rows"] is None         # imp whole: its 72 lines, none left out
    assert [g["label"] for g in said["b004"]["path"]] == ["Page heading"]                  # the table stands where both its blocks stand
    assert said["b001"]["part_rows"] == ["r001"] and said["b006"]["part_rows"] == ["r002"]  # the head's lines were listed: they stand
    assert blocks.unplaced_lines(st, tx.reading(st["base"])) == []
    capsys.readouterr()
    assert run("show", f"{P}/text") == 0
    out = capsys.readouterr().out
    assert "b007  ▦  → table: part imp (in Page heading)" in out and "r001-r056" not in out
    # the viewer: imp once, whole, and no group named for its column heads
    pv = viewer.page_view("book", 1)
    assert {e["element"]: e.get("structure_from") for e in pv["elements"]}["text"] == "reading"
    tree = pv["tree"]
    flat = []

    def walk(ns):
        for n in ns:
            flat.append(n)
            walk(n.get("children") or [])
    walk(tree)
    imps = [n for n in flat if n.get("ref") == f"{P}/imp"]
    assert len(imps) == 1 and not imps[0].get("rows")
    assert not [n for n in flat if n["kind"] == "group" and n["label"] == "Importations table header"]


def test_an_agents_lines_stand_and_a_table_named_whole_beside_them_is_the_rest(library):  # noqa: F811
    """tabgencom pdf 79: the agent said the country title ITALIE, held as imp r001, is a block of its own (a001) before the table
    named whole (b004). The table's other 94 lines are b004, at b004's place, not carried to the title's block."""
    _table(library, "imp", 95)
    tx = Element(lib.Ref.parse(f"{P}/text"))
    rows = [{"id": "b004", "cells": {"text": "▦"}, "role": "table", "part": f"{P}/imp"}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True}, "test")
    assert run("block", f"{P}/text", "--add", "--part", "imp/r001", "--text", "ITALIE.", "--as", "heading", "--reason", "the country title") == 0
    st = tx.state()
    said = blocks.build_said(st, tx.reading(st["base"]))
    assert said["a001"]["part_rows"] == ["r001"]                   # the agent's word stands
    _placed(tx)
    pv = viewer.page_view("book", 1)
    assert {e["element"]: e.get("structure_from") for e in pv["elements"]}["text"] == "reading"
    tree = pv["tree"]
    parts = [n for n in tree if n.get("ref") == f"{P}/imp"]
    assert [len(n.get("rows") or ()) for n in parts] == [1, 94], [(n.get("rows") or ["whole"])[:3] for n in parts]   # the title's line, then the rest of the table where the table stands


def test_a_hint_that_names_lines_shows_them_to_the_reader(library):  # noqa: F811
    """iia-1938-39 pdf 396: footnotes of 17 lines (too many to be listed) printed under two tables; the agent's hint said which
    lines are under which table (r001-r009, r010-r017), and the reading's lines for them stand."""
    f = library / "fn.txt"
    f.write_text("text\n" + "\n".join(f"{i}) note {i}" for i in range(1, 18)) + "\n")
    assert run("import", f"{P}/footnotes", str(f), "--kind", "text", "--method", "typed") == 0
    tx = Element(lib.Ref.parse(f"{P}/text"))
    rows = [{"id": "b005", "cells": {"text": "▦"}, "role": "footnote", "part": f"{P}/footnotes", "part_rows": [f"r{i:03d}" for i in range(1, 10)]},
            {"id": "b011", "cells": {"text": "▦"}, "role": "footnote", "part": f"{P}/footnotes", "part_rows": [f"r{i:03d}" for i in range(10, 18)]}]
    hint = "Tableau 105 (head, table t105, its notes footnotes r001-r009) then Tableau 106 (head, t106, its notes r010-r017)"
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "hint": hint}, "test")
    st = tx.state()
    said = blocks.build_said(st, tx.reading(st["base"]))
    assert len(said["b005"]["part_rows"]) == 9 and len(said["b011"]["part_rows"]) == 8
    tx2 = Element(lib.Ref.parse(f"{P}/text2"))                  # the same reading with no hint: 17 lines were never shown
    tx2.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True}, "test")
    st2 = tx2.state()
    assert blocks.build_said(st2, tx2.reading(st2["base"]))["b005"]["part_rows"] is None


def test_a_new_reading_keeps_only_lines_it_was_shown(library, monkeypatch):  # noqa: F811
    """The model's answer on pdf 62 (trimmed): the table's column heads and its body as two blocks, the body with a run of lines."""
    _table(library, "imp", 72)
    _head(library, ["74", "COMMERCE DE LA FRANCE AVEC LES PAYS ÉTRANGERS", "ALLEMAGNE."])
    answer = {"blocks": [{"role": "page-number", "text": "74", "part": "head/r001", "box_2d": [11, 971, 25, 983]},
                         {"role": "group", "label": "Page heading", "box_2d": [48, 11, 983, 975], "blocks": [
                             {"role": "group", "label": "Importations table header", "box_2d": [75, 11, 141, 488], "blocks": [
                                 {"role": "table", "text": "imp", "part": "imp", "box_2d": [75, 11, 141, 488]}]},
                             {"role": "heading", "text": "ALLEMAGNE.", "part": "head/r003", "box_2d": [173, 173, 190, 807]},
                             {"role": "table", "text": "imp", "part": "imp/r001-r056", "box_2d": [202, 11, 773, 488]}]}],
              "figures": []}
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (json.loads(json.dumps(answer)), {"model": "fake", "usage": None}))
    assert run("read", P, "--as", "text", "--blocks", "--reader", "vlm") == 0
    tx = Element(lib.Ref.parse(f"{P}/text"))
    rd = tx.reading(tx.state()["base"])
    imp = [r for r in rd["rows"] if r.get("part") == f"{P}/imp"]
    assert len(imp) == 1 and "part_rows" not in imp[0]                           # the table once, whole
    assert [g["label"] for g in imp[0]["path"]] == ["Page heading"]              # where both its blocks stood
    assert rd["method"]["lines_named"] == {"head": ["r001", "r002", "r003"]}     # what the model was shown, kept with the reading
    assert [r.get("part_rows") for r in rd["rows"] if r.get("part") == f"{P}/head"] == [["r001"], ["r003"]]


def test_lines_of_a_part_the_build_leaves_out_are_found(library):  # noqa: F811
    """fao-crops-1952 pdf 59: the build names the head's two title lines (r003, r004) and not its page number and running head
    (r001, r002), which are printed on the page and stood nowhere in it."""
    _head(library, ["61", "CROPS — RÉCOLTES", "TABLE 23. - BROAD BEANS (concluded)", "TABLEAU 23. - FÈVES (fin)"])
    tx = Element(lib.Ref.parse(f"{P}/text"))
    rows = [{"id": "b001", "cells": {"text": "▦"}, "role": "heading", "part": f"{P}/head", "part_rows": ["r003"]},
            {"id": "b002", "cells": {"text": "▦"}, "role": "heading", "part": f"{P}/head", "part_rows": ["r004"]}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True}, "test")
    st = tx.state()
    assert blocks.unplaced_lines(st, tx.reading(st["base"])) == [{"part": f"{P}/head", "rows": ["r001", "r002"], "after": None}]
    assert run("block", f"{P}/text", "--add", "--part", "head/r001-r002", "--as", "running-head", "--reason", "page number and running head") == 0
    st = tx.state()
    assert blocks.unplaced_lines(st, tx.reading(st["base"])) == []
