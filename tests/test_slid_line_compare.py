"""c396 (tdc-fr-1867-1876-p1 comment c017, pdf 137 r013): one model reading set the line 'Autres pays' one column right. The viewer's
cell card paired that reading by one column map for every line, so it offered the 1857-1866 mean 1,616,639 as a reading of the
1847-1856 one (the table: 2,462,946), and keeping the reading raised a doubt on every figure of the line, each naming its neighbour.

Which of the two slid the line, the shift does not say: the table may hold a slid line from a first reading that a later reading
reads right (judge 2c93: 5,034 such lines in 13 books). So the comparison stays in place, a slid line raises one doubt for the line
(never one per figure, never none), the test of "lays the table out differently" counts every cell in place, and the card shows what a
slid reading read for a figure marked as from a slid line, never as a plain reading of it."""
import json

import pymupdf
import pytest

from diga import cli, lib, viewer
from diga.element import Element, differences

IDS = ("pays", "1873", "1874", "1875", "1876", "moy_1867_1876", "moy_1857_1866", "moy_1847_1856")
COLS = [{"id": c, "name": c} for c in IDS]
RIGHT = {"r012": ("Suisse", "1,204", "988", "1,377", "1,515", "1,320", "1,101", "954"),
         "r013": ("Autres pays", "17,416", "53,091", "339,622", "55,645", "2,655,412", "1,616,639", "2,462,946"),
         "r014": ("Belgique", "3,301", "4,477", "5,012", "6,140", "4,900", "2,811", "1,730")}
READ_SLID = ("", "Autres pays", "17,416", "53,091", "339,622", "55,615", "2,655,412", "1,616,639")      # vlm-e31c0111 on p137
TABLE_SLID = ("Autres pays", "", "17,416", "53,091", "339,622", "55,645", "2,655,412", "1,616,639")     # a first reading that slid it


def _st(r013):
    return {"kind": "table", "columns": COLS, "rows": {r: dict(zip(IDS, v)) for r, v in {**RIGHT, "r013": r013}.items()},
            "spans": {}, "roles": {}}


def _rd(rid, r013):
    return {"id": rid, "columns": COLS, "method": {"reader": "vlm"},
            "rows": [{"id": r, "cells": dict(zip(IDS, v))} for r, v in {**RIGHT, "r013": r013}.items()]}


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    doc.save(tmp_path / "book.pdf")
    assert cli.main(["add", str(tmp_path / "book.pdf"), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")

    def make(base_r013, new_r013, total=False):
        el = Element(lib.Ref("book", 1, "table"))
        lines = {**RIGHT, "r013": base_r013}
        if total:
            lines["r014"] = ("Totaux", "18,620", "54,079", "340,999", "57,160", "2,656,732", "1,617,740", "2,463,900")
        el.add_reading("table", COLS, [{"id": r, "cells": dict(zip(IDS, v))} for r, v in lines.items()], {"reader": "vlm", "model": "t"}, "test")
        rows = [{"id": r, "cells": dict(zip(IDS, v))} for r, v in {**lines, "r013": new_r013}.items()]
        return el, el.add_reading("table", COLS, rows, {"reader": "vlm", "model": "t"}, "test")
    return make


def _theirs(el, rid):
    return [i for i in el.state()["issues"].values() if i["open"] and i["found_by"] == f"disagreement:{rid}"]


def test_the_shift_is_found_both_ways_and_the_comparison_stays_in_place():
    d = differences(_st(RIGHT["r013"]), _rd("vlm-slid", READ_SLID), find_slid=True)
    assert d["slid"]["r013"]["shift"] == 1 and d["slid"]["r013"]["cols"]["moy_1847_1856"] is None
    assert len([x for x in d["diffs"] if x["row"] == "r013"]) == 8          # in place: what each figure has beside it
    d = differences(_st(TABLE_SLID), _rd("vlm-right", RIGHT["r013"]), find_slid=True)
    assert d["slid"]["r013"]["shift"] == -1
    assert d["slid"]["r013"]["cols"]["1873"] is None                         # a figure never slides into the label column
    # the figure the table lacks stays a difference: a shift never turns a disagreement into silence
    assert ("moy_1847_1856", "2,462,946") in [(x["col"], x["other"]) for x in d["diffs"] if x["row"] == "r013"]
    assert not differences(_st(RIGHT["r013"]), _rd("p", RIGHT["r013"]), find_slid=True)["slid"]


def test_a_reading_that_slid_the_line_raises_one_doubt_for_the_line(book, capsys):
    el, rd = book(RIGHT["r013"], READ_SLID)
    cli._compare(el, rd, "test")
    mine = _theirs(el, rd["id"])
    assert [(i["row"], i["col"]) for i in mine] == [("r013", None), ("r013", "pays")]      # the line, and its label read apart
    line = mine[0]
    assert "1 column to the right of the table: one of the two has slid it" in line["reason"]
    assert "Under that shift 5 of its 6 figures are the same" in line["reason"]             # 1876: 55,615 against 55,645
    assert line["detail"]["slid"] == 1 and line["detail"]["in_place"]["moy_1847_1856"] == "1,616,639"


def test_a_table_that_slid_the_line_raises_one_doubt_and_keeps_the_figure_it_lacks(book):
    el, rd = book(TABLE_SLID, RIGHT["r013"])
    cli._compare(el, rd, "test")
    mine = _theirs(el, rd["id"])
    assert [(i["row"], i["col"]) for i in mine] == [("r013", None)]
    assert "1 column to the left of the table: one of the two has slid it" in mine[0]["reason"]
    assert "Under that shift 6 of its 6 figures are the same" in mine[0]["reason"]
    assert mine[0]["detail"]["in_place"]["moy_1847_1856"] == "2,462,946"                 # said, not lost


def test_a_line_a_sum_settles_raises_no_doubt_when_the_reading_slid_it(book):
    """R131: the table's line closes its total with its own figures and no value read closes it otherwise: the reading slid it."""
    el, rd = book(RIGHT["r013"], READ_SLID, total=True)
    cli._compare(el, rd, "test")
    assert not [i for i in _theirs(el, rd["id"]) if i["row"] == "r013" and i["col"] != "pays"]


def test_a_reading_with_every_line_over_lays_the_table_out_differently(book, capsys):
    """judge 2c93 (anuario-es-1943 p86/g4: a first reading lost two columns, 214 of 306 cells differ): the layout test counts every
    cell in place, so a reading set over on every line is a table laid out differently, not a few lines slid."""
    el = Element(lib.Ref("book", 1, "table"))
    el.add_reading("table", COLS, [{"id": r, "cells": dict(zip(IDS, v))} for r, v in RIGHT.items()], {"reader": "vlm", "model": "t"}, "test")
    over = [{"id": r, "cells": dict(zip(IDS, (v[0], "") + v[1:-1]))} for r, v in RIGHT.items()]
    rd = el.add_reading("table", COLS, over, {"reader": "vlm", "model": "t"}, "test")
    cli._compare(el, rd, "test")
    assert [i["reason"] for i in _theirs(el, rd["id"]) if "lays the table out differently" in i["reason"]]


def test_the_card_marks_a_slid_reading_and_offers_no_neighbour(book):
    comps = {"vlm-slid": viewer._compare(_st(RIGHT["r013"]), _rd("vlm-slid", READ_SLID)),
             "vlm-place": viewer._compare(_st(RIGHT["r013"]), _rd("vlm-place", RIGHT["r013"][:-1] + ("2,462,916",)))}
    cards = viewer.printed_cells(_st(RIGHT["r013"]), {}, set(), comps)
    card = cards["r013|moy_1847_1856"]
    offered = {s["reading"]: s["text"] for g in card["readings"] for s in g["spellings"]}
    assert offered == {"vlm-place": "2,462,916"}                     # not 1,616,639, the 1857-1866 mean set there
    assert card["slid"] == [{"reading": "vlm-slid", "shift": 1, "text": "", "same": False}]
    assert cards["r013|1876"]["slid"] == [{"reading": "vlm-slid", "shift": 1, "text": "55,615", "same": False}]
    # the table slid, the reading right: the reading's figure under the shift is the table's own, marked as from a slid line
    comps = {"vlm-right": viewer._compare(_st(TABLE_SLID), _rd("vlm-right", RIGHT["r013"]))}
    cards = viewer.printed_cells(_st(TABLE_SLID), {}, set(), comps)
    card = cards["r013|moy_1847_1856"]
    assert not [s for g in card["readings"] for s in g["spellings"]]
    assert card["slid"] == [{"reading": "vlm-right", "shift": -1, "text": "1,616,639", "same": True}]
    assert len([x for x in comps["vlm-right"]["diffs"] if x["row"] == "r013"]) == 7     # the history still counts the line as differing


def test_the_card_says_the_slide_in_words(tmp_path):
    """The card (03-cell-card.js, slidSays): a value read on a slid line is said apart, with the way it slid; not a choice."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    html = viewer.page_html()
    esc = html[html.index("const esc="):].split("\n", 1)[0]
    src = html[html.index("function slidSays("):html.index("function focusLedger(")]
    rs = [{"id": "vlm-a", "reader": "vlm", "slid": -1, "value": "1,616,639"}, {"id": "vlm-b", "reader": "vlm", "value": "9"}]
    f = tmp_path / "s.js"
    f.write_text(esc + "\n" + src + f"\nconsole.log(slidSays({json.dumps(rs)},[{{\"reading\":\"vlm-c\",\"shift\":1,\"text\":\"\"}}],"
                 "\"1,616,639\",r=>\"the vision model\"));", encoding="utf-8")
    out = subprocess.run([node, str(f)], capture_output=True, text=True, timeout=60).stdout
    assert "The vision model set this line 1 column to the left: read so, it has <b>1,616,639</b> (the same) here" in out
    assert "1 column to the right: read so, it has no figure here" in out
    assert out.count("One of the two slid the line") == 2 and "vlm-b" not in out and ">9<" not in out
