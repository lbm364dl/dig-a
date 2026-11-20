"""R81: the rules for a table's cells are given for cells only; running text is written with the print's own characters.

Seen on Mulhall 1899 pdf 744: the blocks reading, told "a printed dash standing for a value is '-'" by the rules shared with tables,
wrote ':-' for every printed ':—' (11 of 11), shortened leader dots and joined line-end hyphens; the line-by-line parts of the same page
(cL, cR) have ':—'."""
from pathlib import Path

from diga import blocks, readers, refresh

CELL_ONLY = ('2 496 -> 2496', 'A printed dash or dots standing for a value are "-"', 'An empty cell is ""')


def test_table_prompt_keeps_the_cell_rules_unchanged():
    for rule in CELL_ONLY:
        assert rule in readers.TABLE
    assert readers.RULES == readers.BASE + readers.CELL_RULES and readers.TABLE.startswith(readers.RULES)


def test_no_text_prompt_carries_a_cell_rule():
    for rule in CELL_ONLY:
        assert rule not in readers.TEXT, rule
        assert rule not in readers.TEXT_RULES, rule
    assert "—" in readers.TEXT_RULES and "leader dots" in readers.TEXT_RULES
    # the blocks prompt names the cell rules once, for the cells of a table it is asked to give whole, and nowhere before that
    p = blocks.PROMPT
    scoped = p.index("Only the cells of such a table follow the rules for cells")
    assert p.startswith(readers.TEXT_RULES)
    for rule in ('2 496 -> 2496', 'written "-"'):
        assert p.index(rule) > scoped and p.count(rule) == 1
    assert ':—" is never ":-"' in p


def _asked(monkeypatch, kind):
    seen = []
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (
        seen.append(prompt) or ({"lines": ["Revenue . . . . £5,800,000"]} if kind == "text" else {"columns": ["a", "b"], "rows": [["x", "1"]]}),
        {"model": "fake", "usage": None}))
    monkeypatch.setattr(readers.pdf, "jpeg_under", lambda *a, **k: (b"", 100))
    monkeypatch.setattr(readers.pdf, "page_lines", lambda *a, **k: [])
    monkeypatch.setattr(readers.lib, "blob", lambda slug: None)
    monkeypatch.setattr(readers.lib, "source_dir", lambda slug: Path("/nonexistent"))
    monkeypatch.setattr(readers.numfmt, "of", lambda slug: None)
    with readers.markup_on(True):
        cols, rows, method, _ = readers._vlm("b", 1, kind)
    return seen[0], rows, method


def test_a_text_reading_is_asked_with_the_text_rules_and_markup(monkeypatch):
    prompt, rows, method = _asked(monkeypatch, "text")
    assert prompt.startswith(readers.TEXT_RULES + readers.MARKUP_RULES)
    assert not any(rule in prompt for rule in CELL_ONLY)
    assert rows[0]["cells"]["text"] == "Revenue . . . . £5,800,000"      # stored as answered: nothing normalises the characters
    assert method["prompt_version"] == readers.PROMPT_VERSION >= refresh.TEXT_AS_PRINTED


def test_a_table_reading_is_asked_with_the_cell_rules_and_markup(monkeypatch):
    prompt, _, _ = _asked(monkeypatch, "table")
    assert prompt.startswith(readers.RULES + readers.MARKUP_RULES)


def test_blocks_read_before_r81_with_a_hyphen_for_a_dash_are_listed():
    """The catch-up fact (refresh kind build): Mulhall 1899 pdf 744 b006 'Revenue and debt have grown as follows:-' as read under
    prompt 2026-11-14a; a hyphen inside a word, a range, a minus in a formula (Crockett pdf 69), a table block and a
    block that is a part are no such place."""
    rows = [{"id": "b006", "role": "paragraph"}, {"id": "b018", "role": "paragraph"}, {"id": "b020", "role": "paragraph"},
            {"id": "b007", "role": "table"}, {"id": "b014", "role": "paragraph"}, {"id": "b030", "role": "paragraph", "part": "x/p1/cL"}]
    cells = {"b006": {"text": "Revenue and debt have grown as follows:-"},
             "b018": {"text": "Peru borrowed 32 millions in 1870-72; the bond-holders agreed."},
             "b020": {"text": "The budget of 1896 shows as follows :- and so - on"},
             "b007": {"text": "Revenue | -"}, "b014": {"text": "Then $\\sin(x - y) = DQ$ ."}, "b030": {"text": "as follows:-"}}
    got = refresh.hyphens_for_dashes(rows, cells)
    assert [r for r, _ in got] == ["b006", "b020", "b020"]
    assert 13 <= refresh.ITEM_SINCE["build"] <= refresh.CHECKLIST          # raised with R81 (13); raised again since (R104: 18)


from diga import lib, paras  # noqa: E402
from diga.element import Element  # noqa: E402
from test_folio import library  # noqa: E402,F401  (the fixture)


def test_a_block_that_is_lines_of_a_part_says_what_the_lines_say(library):
    """Mulhall 1899 pdf 744: b006 of the blocks reading 'Revenue and debt have grown as follows:-' is cL/r008, which holds the print's
    'Revenue and debt have grown as follows :—'. The block shows the part's lines (the record), the reading's words kept beside."""
    lines = ["Revenue and debt have grown as follows :—", "Revenue . . . . . . £5,800,000", "Expenditure . . . . . . 5,500,000",
             "redeeming the guarantees given to certain railway com-", "panies."]
    cl = Element(lib.Ref.parse("book/p1/cL"))
    cl.add_reading("text", [{"id": "text", "name": "text"}], [{"id": f"r{i + 1:03d}", "cells": {"text": t}} for i, t in enumerate(lines)],
                   {"reader": "import"}, "test")
    tx = Element(lib.Ref.parse("book/p1/text"))
    rows = [{"id": "b001", "cells": {"text": "Revenue and debt have grown as follows:-"}, "role": "paragraph", "part": "book/p1/cL",
             "part_rows": ["r001"]},
            {"id": "b002", "cells": {"text": "Revenue . . . £5,800,000\nExpenditure . . . 5,500,000"}, "role": "paragraph",
             "part": "book/p1/cL", "part_rows": ["r002", "r003"]},
            {"id": "b003", "cells": {"text": "redeeming the guarantees given to certain railway companies."}, "role": "paragraph",
             "part": "book/p1/cL", "part_rows": ["r004", "r005"]},
            {"id": "b004", "cells": {"text": "A block of its own: as follows:-"}, "role": "paragraph"}]
    tx.add_reading("text", [{"id": "text", "name": "text"}], rows, {"reader": "vlm", "blocks": True, "prompt_version": "2026-11-14a"}, "test")
    st = tx.state()
    got = {b["rows"][0]: b for b in paras.blocks(tx, st, placed={})}
    assert got["b001"]["text"] == "Revenue and debt have grown as follows :—" and got["b001"]["text_read"].endswith("follows:-")
    assert got["b002"]["text"] == "Revenue . . . . . . £5,800,000\nExpenditure . . . . . . 5,500,000"
    assert got["b003"]["text"] == "redeeming the guarantees given to certain railway companies." and "text_read" not in got["b003"]
    assert got["b004"]["text"] == "A block of its own: as follows:-"


def test_a_part_that_reads_otherwise_than_its_block_is_a_fact():
    """Judge 20261117T105529 (amendment 1): Mulhall 1899 pdf 665 b019 read '£1,900,000', its part's line '£1,990,000': shown with the
    part's lines, the two readings' disagreement is said, not hidden. A difference only in dashes or spacing is none."""
    bl = [{"rows": ["b019"], "part": "m/p665/cL", "part_rows": ["r020", "r021"],
           "text_read": "The aggregate value of the above exports was £4,400,000 in 1873, falling to £1,900,000 in 1887, and",
           "text": "The aggregate value of the above exports was £4,400,000 in 1873, falling to £1,990,000 in 1887, and"},
          {"rows": ["b006"], "part": "m/p744/cL", "part_rows": ["r008"], "text_read": "grown as follows:-", "text": "grown as follows :—"},
          {"rows": ["b007"], "text": "no part"}]
    got = paras.part_disagrees(bl)
    assert [(x["block"], x["read"], x["part_says"]) for x in got] == [("b019", "falling to £1,900,000 in 1887,", "falling to £1,990,000 in 1887,")]


def test_lines_read_by_the_vision_model_under_the_old_text_prompt_are_listed_too():
    """Judge 20261117T105529 (amendment 3): IIA 1938-39 pdf 1051, a text read line by line under prompt 2026-11-11b:
    'catégories de terres, - terres' (the old TEXT prompt carried the cell rules too)."""
    rows = [{"id": "l004"}, {"id": "l005"}]
    cells = {"l004": {"text": "la superficie se répartit en trois catégories de terres, - terres"}, "l005": {"text": "labourables et"}}
    assert [r for r, _ in refresh.hyphens_for_dashes(rows, cells)] == ["l004"]
