"""R119: moving readers' figures is a command that records each move per cell (dig-a move, a generalisation of slips --move); a
diagnosis or move over many lines is shown in more than one place; a whole import may not move figures. Real cases from
tabgencom-fr-1928-p1 (tests/data/moves: the page's words in the table's region, the table as it stood before the agent's import,
the readings kept then, the import, and the agent's diagnosis; from the library on 2026-11-23), and a book made for the test."""
import json
from pathlib import Path

import pytest

from diga import lib, moves, numfmt, slips

DATA = Path(__file__).parent / "data" / "moves"


def case(name):
    d = json.loads((DATA / f"{name}.json").read_text())
    for w in d["words"]:
        w["line"] = tuple(w["line"]) if isinstance(w["line"], list) else w["line"]
    fmt = numfmt.Format(**{k: tuple(v) if isinstance(v, list) else v for k, v in d["fmt"].items()})
    st = {"columns": d["table"]["columns"], "rows": d["table"]["rows"], "spans": d["table"]["spans"], "issues": {}}
    return d, st, fmt


class _El:          # what slips.diagnosis needs of an element when its evidence is a crop
    def __init__(self, ref):
        self.ref = lib.Ref.parse(ref)


def _refs(d, st):
    return ([("content", st["columns"], [{"id": r, "cells": c} for r, c in st["rows"].items()])]
            + [(k, v["columns"], v["rows"]) for k, v in d["readings"].items()])


# ---- point 2: a diagnosis over many lines is shown in more than one place ------------------------------------------------------------

def test_p327_left_misplaced_column_over_26_lines_needs_more_than_one_crop():
    # the agent's diagnosis i023: misplaced-column over r021..r046, shown by one cell (r021/c01=240 at 110 dpi)
    d, st, fmt = case("tabgencom-fr-1928-p1_p327_left")
    [diag] = d["diagnosis"]
    rows = diag["detail"]["rows"]
    assert (diag["detail"]["kind"], rows[0], rows[-1]) == ("misplaced-column", "r021", "r046")
    el = _El(d["ref"])
    with pytest.raises(lib.DigaError, match=r"26 lines \(r021..r046\) shown on r021"):
        slips.diagnosis(el, st, "misplaced-column", rows, ["c01"], None, fmt, crop="110: r021/c01=240")
    # a second cell near the other end shows it: then it is recorded
    got = slips.diagnosis(el, st, "misplaced-column", rows, ["c01"], None, fmt, crop="110: r021/c01=240 r045/c01=102")
    assert got["shows"] == ["r021/c01", "r045/c01"]


def test_p326_right_cut_over_41_lines_needs_more_than_one_crop():
    d, st, fmt = case("tabgencom-fr-1928-p1_p326_right")
    [diag] = d["diagnosis"]
    rows = diag["detail"]["rows"]
    assert (diag["detail"]["kind"], len(rows)) == ("cut", 41)
    el = _El(d["ref"])
    with pytest.raises(lib.DigaError, match=r"41 lines \(r001..r041\) shown on r001"):
        slips.diagnosis(el, st, "cut", rows, ["label"], None, fmt, crop="110: r001/label=13.000")
    # two looks at both ends (r001 and r036) show the cut over the run; the second figure is made up for the test (it is not among
    # this page's words): what is measured is the threshold, not the print
    slips.diagnosis(el, st, "cut", rows, ["label"], None, fmt, crop="110: r001/label=13.000 r036/label=155")


def test_spread_threshold():
    order = [f"r{i:03d}" for i in range(1, 41)]
    run = order[:20]
    assert moves.spread({"r001"}, order[:3], order) is None                 # three lines: one look
    assert moves.spread({"r001"}, run, order)                                # twenty lines, one look
    assert moves.spread({"r001", "r009"}, run, order)                        # two looks 9 lines apart: under half the run
    assert moves.spread({"r005", "r014"}, run, order) is None                # 10 of 20 lines apart, counted inclusively
    assert moves.spread({"r001", "r030"}, run, order)                        # outside the run: not of it


# ---- point 3: a whole import may not move figures; structure passes ------------------------------------------------------------------

def test_p327_left_the_agents_import_is_structure_only():
    # the import that answered i023 rebuilt heads, units and dash lines, spans and roles, every figure where a reader read it
    d, st, fmt = case("tabgencom-fr-1928-p1_p327_left")
    assert moves.moved_cells(d["import"]["columns"], d["import"]["rows"], _refs(d, st), st["spans"], fmt) == []


def test_p326_right_the_agents_import_takes_the_band_readings_places():
    # the first reading set the 'lames' total a line off; the band reading has it on its line: the import moves nothing a reader
    # did not read in that place
    d, st, fmt = case("tabgencom-fr-1928-p1_p326_right")
    assert moves.moved_cells(d["import"]["columns"], d["import"]["rows"], _refs(d, st), st["spans"], fmt) == []
    first = [r for r in _refs(d, st) if r[0] == "vlm-9cba8067"]
    assert moves.moved_cells(d["import"]["columns"], d["import"]["rows"], [("content",) + first[0][1:]], {}, fmt)


def test_p327_left_an_import_that_moves_figures_is_seen_and_a_span_is_not():
    d, st, fmt = case("tabgencom-fr-1928-p1_p327_left")
    cols = d["import"]["columns"]
    rows = json.loads(json.dumps(d["import"]["rows"]))
    # the import holds 240 (Grande-Bretagne) as one value centred over brut and net, a span: which cell holds it is the file's
    r = next(x for x in rows if x["cells"].get("cg_brut") == "240")
    assert {"cg_brut", "cg_net"} <= set(r["spans"][0]["cols"])
    r["cells"]["cg_net"], r["cells"]["cg_brut"] = "240", ""
    assert moves.moved_cells(cols, rows, _refs(d, st), st["spans"], fmt) == []
    # the 'Total' of 549 (251 net, printed in the net column): put in the brut column by hand, it is a move
    r = next(x for x in rows if x["cells"].get("cg_net") == "251")
    r["cells"]["cg_brut"], r["cells"]["cg_net"] = "251", ""
    got = moves.moved_cells(cols, rows, _refs(d, st), st["spans"], fmt)
    assert [(x["row"], x["col"], x["value"], x["from"]) for x in got] == [(r["id"], "cg_brut", "251", "r005/c03")]
    r["spans"] = [{"cols": ["cg_brut", "cg_net"], "anchor": "cg_brut"}]  # one value across both: where it is held is no move
    assert moves.moved_cells(cols, rows, _refs(d, st), st["spans"], fmt) == []


# ---- point 1: the page's words bear a move out or refuse it ---------------------------------------------------------------------------

def test_p327_left_the_page_refuses_a_move_out_of_the_printed_column():
    d, st, fmt = case("tabgencom-fr-1928-p1_p327_left")
    # the agent read 'centred over brut+net' as misplaced figures; the page prints them in the brut column (c02)
    todo = moves.plan(None, st, ["r021", "r022", "r023", "r028", "r036", "r043"], "c02", "c03")
    said = moves.page_says(None, st, todo, d["words"], d["box"], fmt)
    assert said and set(said.values()) == {"no"}
    # a figure a reader really set a column off: moved back, the page places it
    st2 = json.loads(json.dumps(st))
    for r in ("r003", "r012"):
        st2["rows"][r]["c02"], st2["rows"][r]["c03"] = st2["rows"][r]["c03"], ""
    todo = moves.plan(None, st2, ["r003", "r012"], "c02", "c03")
    assert [(t["row"], t["col"], t["new"]) for t in todo if not t.get("leave")] == [("r003", "c03", "44"), ("r012", "c03", "508")]
    assert moves.page_says(None, st2, todo, d["words"], d["box"], fmt) == {("r003", "c03"): "yes", ("r012", "c03"): "yes"}


# ---- through the commands, on a book made for the test ------------------------------------------------------------------------------

NAMES = ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea", "Jaffna", "Kandy", "Lombok"]


@pytest.fixture
def misplaced_book(tmp_path, monkeypatch):
    import pymupdf
    from diga import cli
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    true = [(n, str(101 + 7 * i), str(500 + 11 * i), str(900 + 13 * i)) for i, n in enumerate(NAMES)]
    doc = pymupdf.open()
    page = doc.new_page()
    for i, (n, a, b, c) in enumerate(true):
        y = 120 + 20 * i
        page.insert_text((72, y), n)
        for x, v in ((300, a), (380, b), (460, c)):
            if not (2 <= i <= 7 and x == 460):          # lines 3-8 print nothing in column c
                page.insert_text((x, y), v)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    # the reader put column b's figures of lines 3-8 in column c
    rows = [list(t) for t in true]
    for i in range(2, 8):
        rows[i][2], rows[i][3] = "", true[i][2]
    csv = tmp_path / "t.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in rows) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "a reading with a column misplaced, for the test"]) == 0
    return true, rows, tmp_path


def test_move_records_each_figure_with_its_diagnosis(misplaced_book, monkeypatch, capsys):
    from diga import cli
    from diga.element import Element
    true, read, tmp_path = misplaced_book
    monkeypatch.setattr(moves, "exempt", lambda: False)       # the gate as an agent meets it
    el = Element(lib.Ref.parse("book/p1/t1"))
    # one look over six lines: refused; the two ends: recorded
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misplaced-column", "--rows", "r003..r008", "--cols", "b,c",
                     "--crop", "300: r003/b=522"]) == 1
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misplaced-column", "--rows", "r003..r008", "--cols", "b,c",
                     "--crop", "300: r003/b=522 r008/b=577"]) == 0
    [iss] = [i for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    # the move outside the diagnosis' columns is refused; the wrong way the page refuses
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--from-col", "a", "--to-col", "c"]) == 1
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--rows", "r010..r011", "--from-col", "b", "--to-col", "c"]) == 1
    capsys.readouterr()
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--map", "r002/b>r003/c", "--crop", "300: r003/c=511"]) == 1
    assert "you saw 511, the move would put 511" not in capsys.readouterr().err
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--map", "r002/b>r003/c"]) == 1
    assert "the page's words print r003/c '511' in the place the move takes it from" in capsys.readouterr().err
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--from-col", "c", "--to-col", "b"]) == 0
    st = el.state()
    for i in range(2, 8):
        r = f"r{i + 1:03d}"
        assert (st["rows"][r]["b"], st["rows"][r]["c"]) == (true[i][2], "")
    ev = [e for e in el.events() if e["event"] == "correct"]
    into = [e for e in ev if e["col"] == "b"]
    assert len(into) == 6 and all(e["evidence"]["basis"] == "move" and e["evidence"]["issue"] == iss["id"]
                                  and e["evidence"]["kind"] == "misplaced-column" and e["evidence"]["from"] == f"{e['row']}/c"
                                  and e["evidence"]["reading"] == st["base"] for e in into)
    out = [e for e in ev if e["col"] == "c"]
    assert len(out) == 6 and all(e["after"] == "" and e["evidence"]["to"] == [f"{e['row']}/b"] for e in out)
    assert not st["issues"][iss["id"]]["open"]
    # c034: a refresh's hand-in takes the moves as the checked evidence they are, not as corrections that lack a --seen
    from diga import refresh
    moved = [e for e in el.events() if e["event"] == "correct"]
    assert moved and all(refresh.by_move(e) for e in moved)
    ch = refresh.changes_since("book", {"pages": [1]}, "")
    assert ch["corrections"] and ch["unseen"] == [] and refresh.refresh_problems(ch) == []
    assert not refresh.by_move({"event": "correct", "evidence": {"basis": "typed"}}) and not refresh.by_move({"event": "correct"})


def test_an_import_that_moves_figures_to_another_line_is_refused_and_within_a_line_doubted(misplaced_book, monkeypatch, capsys):
    from diga import cli
    from diga.element import Element
    true, read, tmp_path = misplaced_book
    monkeypatch.setattr(moves, "exempt", lambda: False)       # the gate as an agent meets it
    # column a's figures of lines 3-8 taken a line down: refused, pointing to dig-a move
    down = [list(r) for r in read]
    for i in range(7, 2, -1):
        down[i][1] = read[i - 1][1]
    down[2][1] = ""
    csv0 = tmp_path / "down.csv"
    csv0.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in down) + "\n")
    capsys.readouterr()
    assert cli.main(["import", "book/p1/t1", str(csv0), "--method", "rebuilt by hand"]) == 1
    err = capsys.readouterr().err
    assert "figures taken to another line" in err and "dig-a move book/p1/t1 --answers" in err and "r004/a '115' (at r003/a of the table before this import (v1))" in err
    assert "the rule:" in err and "next:" in err
    # the reader's figures put in another column of their line (judge d77a): kept, said with span offered, doubted on each cell
    csv = tmp_path / "moved.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(t if i < 2 or i > 7 else (t[0], t[1], t[2], "")) for i, t in enumerate(true)) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "rebuilt by hand", "--adopt", "the print"]) == 0
    out = capsys.readouterr().out
    assert "6 figures in another column of their line" in out and "r003/b '522' (at r003/c of the table before this import (v1))" in out
    assert "dig-a span book/p1/t1/r003/b --to c --align centre" in out
    el = Element(lib.Ref.parse("book/p1/t1"))
    dz = [i for i in el.open_issues() if i["found_by"] == "check:move"]
    assert sorted((i["row"], i["col"]) for i in dz) == [(f"r{k:03d}", "b") for k in range(3, 9)]
    assert all(i["detail"]["from"] == f"{i['row']}/c" and i["detail"]["cols"] == ["b", "c"] for i in dz)
    # the doubt is a diagnosis a move answers: moving the figure back is checked like any move (here the page prints it in b)
    d3 = next(i for i in dz if i["row"] == "r003")
    capsys.readouterr()
    assert cli.main(["move", "book/p1/t1", "--answers", d3["id"], "--map", "r003/b>r003/c"]) == 1
    assert "the page's words print r003/c '522' in the place the move takes it from" in capsys.readouterr().err
    # structure only (a column renamed) passes and says nothing of moves
    csv2 = tmp_path / "same.csv"
    csv2.write_text("label,a,b,col_c\n" + "\n".join(",".join(t) for t in true) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv2), "--method", "heads named"]) == 0
    assert "another column of their line" not in capsys.readouterr().out


# ---- judge 20261123T115822-judge-9642: the book's number format, a cell's words, a reading's own lines, structure in an import ------

def _st(cols, rows):
    return {"columns": [{"id": c, "name": c} for c in cols], "rows": {r: dict(zip(cols, v)) for r, v in rows.items()}, "spans": {},
            "issues": {}}


def test_a_merged_cell_is_split_by_the_books_number_format():
    # FAO prints thousands with a space (fao-crops-1949 p65 '31 150 21 910'), censo-ejidal too ('11 827 707'): not one figure a word
    fmt = numfmt.DEFAULT
    assert moves._figs("31 150 21 910", fmt) == ["31 150", "21 910"]
    assert moves._figs("11 827 707", fmt) == ["11 827 707"]
    st = _st(["label", "a", "b"], {"r001": ["Wheat", "31 150 21 910", ""]})
    todo = moves.plan(None, st, mapping="r001/a#2>r001/b", fmt=fmt)
    assert {(t["col"], t["new"]) for t in todo} == {("b", "21 910"), ("a", "31 150")}


def test_the_words_of_a_cell_a_figure_leaves_stay():
    # censo-ejidal p28: line numbers printed in the label column ('1 Aguascalientes'); the judge measured '' left behind
    fmt = numfmt.DEFAULT
    st = _st(["c01", "num", "fig"], {"r001": ["1 Aguascalientes", "", ""], "r002": ["12 Baja California 3 400", "", ""]})
    todo = moves.plan(None, st, mapping="r001/c01#1>r001/num, r002/c01#2>r002/fig", fmt=fmt)
    left = {t["row"]: t["new"] for t in todo if t.get("leave")}
    assert left == {"r001": "Aguascalientes", "r002": "12 Baja California"}
    # a cell with words and one figure moves its figure, not its words; with two, it asks which
    todo = moves.plan(None, st, mapping="r001/c01>r001/num", fmt=fmt)
    assert {(t["col"], t["new"]) for t in todo} == {("num", "1"), ("c01", "Aguascalientes")}
    with pytest.raises(lib.DigaError, match="#1 … #2"):
        moves.plan(None, st, mapping="r002/c01>r002/fig", fmt=fmt)


class _ElReading(_El):
    def __init__(self, ref, rd):
        super().__init__(ref)
        self.rd = rd

    def reading(self, rid):
        return self.rd


def test_a_range_from_a_reading_pairs_the_readings_own_lines():
    # tabgencom p326/right: the band reading vlm-b51cce4e numbers its head lines too, so its r036 is the table's r031
    fmt = numfmt.DEFAULT
    st = _st(["label", "a", "b"], {"r001": ["Alpha", "", "17"], "r002": ["Beta", "", "23"], "r003": ["Gamma", "", "31"]})
    rd = {"columns": [{"id": "label"}, {"id": "a"}, {"id": "b"}],
          "rows": [{"id": "r001", "cells": {"label": "Head"}}, {"id": "r002", "cells": {"label": "units"}},
                   {"id": "r003", "cells": {"label": "Alpha", "a": "17"}}, {"id": "r004", "cells": {"label": "Beta", "a": "23"}},
                   {"id": "r005", "cells": {"label": "Gamma", "a": "31"}}]}
    el = _ElReading("tabgencom-fr-1928-p1/p326/right", rd)
    todo = moves.plan(el, st, ["r001", "r002", "r003"], "a", "a", reading="vlm-x", fmt=fmt)
    assert [(t["row"], t["new"], t["src"][0]) for t in todo] == [("r001", "17", "r003"), ("r002", "23", "r004"), ("r003", "31", "r005")]
    st["rows"]["r004"] = {"label": "Delta", "a": "", "b": "99"}
    with pytest.raises(lib.DigaError, match="r004 pair with no line of vlm-x"):
        moves.plan(el, st, ["r003", "r004"], "a", "a", reading="vlm-x", fmt=fmt)


def _cols(*ids):
    return [{"id": c, "name": c} for c in ids]


def _rows(lines):
    return [{"id": f"r{i + 1:03d}", "cells": cells} for i, cells in enumerate(lines)]


def test_structure_in_an_import_is_no_move():
    fmt = numfmt.DEFAULT
    # a column put elsewhere (censo p28: the line numbers from first to last)
    now = _rows([{"n": str(i), "label": f"State {chr(65 + i)}", "x": str(100 + 7 * i)} for i in range(1, 11)])
    refs = [("content", _cols("n", "label", "x"), now)]
    moved = _rows([{"label": f"State {chr(65 + i)}", "x": str(100 + 7 * i), "n": str(i)} for i in range(1, 11)])
    assert moves.moved_cells(_cols("label", "x", "n"), moved, refs, {}, fmt) == []
    # a label split from its figure (mulhall p648 'Great Britain . . 7'), a key from its date (iia p44 'E. 31-12-32')
    now = _rows([{"label": "Great Britain . . 7", "x": ""}, {"label": "France . . . 12", "x": ""}, {"label": "E. 31-12-32", "x": ""}])
    refs = [("content", _cols("label", "x"), now)]
    split = _rows([{"label": "Great Britain", "x": "7"}, {"label": "France", "x": "12"}, {"label": "E.", "x": "31-12-32"}])
    assert moves.moved_cells(_cols("label", "x"), split, refs, {}, fmt) == []
    # a merged cell's figures put in their columns is a move (dig-a move REF --map 'rNNN/a#2>rNNN/b')
    now = _rows([{"label": "Wheat", "a": "31 150 21 910", "b": ""}, {"label": "Rye", "a": "4 120", "b": "3 980"}])
    refs = [("content", _cols("label", "a", "b"), now)]
    split = _rows([{"label": "Wheat", "a": "31 150", "b": "21 910"}, {"label": "Rye", "a": "4 120", "b": "3 980"}])
    assert [(x["row"], x["col"], x["value"]) for x in moves.moved_cells(_cols("label", "a", "b"), split, refs, {}, fmt)] == [
        ("r001", "b", "21 910")]


def test_the_import_gate_refuses_only_figures_taken_to_another_line():
    # judge d77a: a figure in another column of its line, of any size, is said and doubted, never refused
    assert not moves.refused({"value": "2", "line": True})
    assert not moves.refused({"value": "6) * 2", "line": True})
    assert not moves.refused({"value": "55.992.963$445", "line": True})
    assert moves.refused({"value": "24", "line": False})
    assert moves.refused({"value": "2", "line": False})
    # key notation retyped (fao-crops-1949 p79 '6*2' -> '6) * 2') and a date's key split off (iia p42 'E.    31-12-32'): in place
    now = _rows([{"label": "Lemons", "a": "6*2", "b": "7"}, {"label": "Costa-Rica", "a": "E.    31-12-32", "b": "539.654"}])
    refs = [("content", _cols("label", "a", "b"), now)]
    typed = _rows([{"label": "Lemons", "k": "", "a": "6) * 2", "b": "7"}, {"label": "Costa-Rica", "k": "E.", "a": "31-12-32", "b": "539.654"}])
    assert moves.moved_cells(_cols("label", "k", "a", "b"), typed, refs, {}, numfmt.Format(decimal=",")) == []


def test_a_label_with_leader_dots_split_from_its_figure_is_no_move():
    # mulhall p680/t07: '35-37 . . . 23' typed as '35-37 . . .' | '23'
    now = _rows([{"a": "23-25 . . . 33", "b": "35-37 . . . 23"}, {"a": "26-28 . . . 35", "b": "38-40 . . . 19"}])
    split = _rows([{"age": "23-25 . . .", "pc": "33", "age_2": "35-37 . . .", "pc_2": "23"},
                   {"age": "26-28 . . .", "pc": "35", "age_2": "38-40 . . .", "pc_2": "19"}])
    assert moves.moved_cells(_cols("age", "pc", "age_2", "pc_2"), split, [("content", _cols("a", "b"), now)], {}, numfmt.DEFAULT) == []


# ---- judge 20261123T154207-judge-d77a: the gate on the library's real imports (tests/data/moves/gate: the import and the table as it
# stood before it, cells only, from the library on 2026-11-23) ------------------------------------------------------------------------

GATE = DATA / "gate"


def gate(name):
    d = json.loads((GATE / f"{name}.json").read_text())
    tup = lambda v: tuple(tup(x) for x in v) if isinstance(v, list) else v
    fmt = numfmt.Format(**{k: tup(v) for k, v in d["fmt"].items()})
    got = moves.moved_cells(d["file"]["columns"], d["file"]["rows"], [tuple(r) for r in d["refs"]], d["spans"], fmt)
    return d, got


def test_a_figure_at_the_readers_own_place_is_never_named_moved():
    # mappas p46: `_col_map` paired 'cada especie' with the reader's 'cada paiz' and lost a column; tabgencom p162/right: cg_brut
    # paired with the reader's net column (Norvège '- | 1.425 | - | 1.423' alike in both). Every figure is where the reader has it
    assert gate("mappas-brasil-1841-42_p46_mappa")[1] == []
    assert gate("tabgencom-fr-1928-p1_p162_right")[1] == []
    # iia p351: the head's years 'from r001/c02 to r001/c02' are in place; the data lines' column fault is said, not refused
    d, got = gate("iia-1938-39_p351_crops")
    assert not [x for x in got if x["row"] == "r001" and x["col"] != "label"]
    assert got and not [x for x in got if moves.refused(x)]


def test_lines_paired_by_figures_whose_labels_differ_are_said_re_paired():
    # mappas p11/resumo: the reader put Grã-Bretanha's right-hand figures on Hollanda's line. Its total and Bahia stayed with the label
    # and are not named; the line is said re-paired and the figures that sit with the other label are named
    d, got = gate("mappas-brasil-1841-42_p11_resumo")
    named = {(x["row"], x["col"]) for x in got}
    assert ("r005", "total") not in named and ("r005", "bahia") not in named
    [line] = [x for x in got if x["row"] == "r005" and x["col"] == "label"]
    assert {k: v for k, v in line["repaired"].items() if k != "figs"} == {
        "label": "r005", "figures": "r004", "figures_label": "Hollanda........................", "kind": "figures"}
    assert {x["col"] for x in got if x.get("of") == "r005"} == {"pern", "maran", "para", "rgs", "parahiba", "fort", "alagoas"}
    assert ("r008", "sergipe") in named          # a figure a line off under the same label: a move to another line, as before
    msg = moves.refusal(d["ref"], [x for x in got if moves.refused(x)])
    assert "lines re-paired: r005 'Grã-Bretanha' has the figures the reader read on its r004 'Hollanda'" in msg
    assert "--kind labels" in msg and "the rule:" in msg
    # indisch p3/reg: the reader's labels and codes slid against its page numbers. The page numbers 17, 20, 23 stayed and are not
    # named; a line whose label alone is elsewhere is said re-paired, not refused; where a code of two digits went to another line
    # (r044 '12D') the line is refused with the code and the label named
    d, got = gate("indisch-verslag-1940_p3_reg")
    assert not [x for x in got if x["col"] == "blz"]
    assert {x["row"] for x in got if x["col"] == "onderwerp" and not moves.refused(x)} >= {"r019", "r020", "r021", "r031"}
    assert [(x["row"], x["col"], x["value"]) for x in got if moves.refused(x)] == [
        ("r044", "no_tabel", "12D"), ("r044", "onderwerp", "Toeneming der Arabische bevolking")]
    # censo p95/t01: the reader's labels slid a line against its figures (Nayarit beside Baja California Sur's figures); the file puts
    # them back: said re-paired, nothing refused
    d, got = gate("censo-ejidal-mx-1935_p95_t01")
    assert not [x for x in got if moves.refused(x)]
    nay = next(x for x in got if x["value"] == "Nayarit")
    assert nay["repaired"]["kind"] == "labels" and nay["repaired"]["figures_label"] == "Baja California, Territorio Sur"
    assert "lines re-paired" in moves.said(d["ref"], got)


def test_a_value_across_two_columns_moved_within_its_line_is_said_with_span():
    # tabgencom p234/left: 17 and 368 printed centred over brut+net; the reader has them in net, the file in brut, no span declared.
    # Said, not refused, and `span` is offered beside `move`
    d, got = gate("tabgencom-fr-1928-p1_p234_left")
    assert got and not [x for x in got if moves.refused(x)]
    x = next(x for x in got if x["row"] == "r016" and x["col"] == "cg_brut")
    assert x["from_col"] == "cg_net"
    text = moves.said(d["ref"], got, [c["id"] for c in d["file"]["columns"]])
    assert "dig-a span tabgencom-fr-1928-p1/p234/left/r016/cg_brut --to cg_net --align centre" in text
    assert "dig-a move tabgencom-fr-1928-p1/p234/left --answers" in text and "the rule:" in text


# ---- judge 20261123T165852-judge-30be: a re-paired line's kind is decided after the union over references; a line re-paired by its
# label is kept with a doubt on the label cell; `check` leaves check:move doubts open ------------------------------------------------

@pytest.mark.parametrize("name", ["self_mappas-brasil-1841-42_p194_mappa", "self_mappas-brasil-1841-42_p11_resumo",
                                  "self_iia-1938-39_p319_crops", "self_iia-1938-39_p305_crops"])
def test_a_table_re_imported_as_it_stands_is_never_refused(name):
    # a kept reading put a line's figures beside another label (mappas p194: the reader slid Rio da Prata's valores column); the
    # table holds them in place: in place in one reference, the line is not refused
    d, got = gate(name)
    assert not [x for x in got if moves.refused(x)]


@pytest.mark.parametrize("name,lines", [("iia-1938-39_p369_crops", 12), ("tabgencom-fr-1928-p1_p78_exp", 6)])
def test_a_line_re_paired_by_its_label_is_kept_and_said_for_a_doubt(name, lines):
    # iia p369 (Guatemala's 2,2 2,5 4,2 read a line up) and tabgencom p78 exp (Aéronefs' 85 3.138) were figure slips on the print;
    # the stored cells cannot tell them from label slips (iia p351, indisch p3): kept, each label cell doubted, never silent
    d, got = gate(name)
    rep = [x for x in got if (x.get("repaired") or {}).get("kind") == "labels" and "of" not in x]
    assert len(rep) >= lines and not [x for x in got if moves.refused(x)]
    assert "doubted (check:move)" in moves.said(d["ref"], got)


def test_a_label_doubt_is_raised_and_check_leaves_check_move_doubts_open(misplaced_book, monkeypatch, capsys):
    from diga import cli
    from diga.element import Element
    true, read, tmp_path = misplaced_book
    monkeypatch.setattr(moves, "exempt", lambda: False)
    el = Element(lib.Ref.parse("book/p1/t1"))
    # the table with lines 3-8's figures put back in b, and lines 10-11's labels as the reader has them swapped against their figures
    # (the reader's labels slid): figures in another column of the line, and two lines re-paired by label
    fixed = [list(t) for t in true]
    fixed[9][0], fixed[10][0] = true[10][0], true[9][0]
    base = [list(r) for r in read]
    base[9][0], base[10][0] = true[10][0], true[9][0]
    csv0 = tmp_path / "base.csv"
    csv0.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in base) + "\n")
    monkeypatch.setattr(moves, "exempt", lambda: True)
    assert cli.main(["import", "book/p1/t1", str(csv0), "--method", "the reader's labels slid", "--adopt", "for the test"]) == 0
    monkeypatch.setattr(moves, "exempt", lambda: False)
    csv = tmp_path / "fixed.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(t) for t in true) + "\n")
    capsys.readouterr()
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "rebuilt", "--adopt", "the print"]) == 0
    out = capsys.readouterr().out
    assert "lines re-paired" in out and "figures in another column of their line" in out
    dz = {(i["row"], i["col"]): i for i in el.open_issues() if i["found_by"] == "check:move"}
    # judge 6bbe: one doubt for the run of two re-paired lines, on its first label; it asks what the print answers, names the table
    # before the import with its version, and quotes the figures rather than the old table's line ids
    lab = dz[("r010", "label")]
    assert ("r011", "label") not in dz and len(dz) == 7
    d = lab["detail"]
    assert d["kind"] == "re-paired" and d["rows"] == ["r010", "r011"] and d["reading"] == "content" and d["version"] == 2
    assert [x["figures"] for x in d["lines"]] == [list(true[9][1:]), list(true[10][1:])]
    text = lab["reason"]
    assert "the table before this import (v2)" in text and "Is each label printed on the line of its figures?" in text
    assert f"{true[9][0]}': {' '.join(true[9][1:])}" in text and "slid and the file is right" not in text
    col = dz[("r003", "b")]
    assert col["detail"]["version"] == 2 and "the table before this import (v2) had it in column c of this line" in col["reason"]
    # a check, sums or none, settles none of them: the print does
    assert cli.main(["check", "book/p1/t1"]) in (0, 1)
    assert {(i["row"], i["col"]) for i in el.open_issues() if i["found_by"] == "check:move"} == set(dz)


def test_a_label_wrapped_over_two_lines_with_its_figures_on_the_last_is_one_line():
    # iia p317/t78: 'United Kingdom; England / and Wales.' printed over two lines, the figures on the second; the table before had
    # them as two lines, the file as one. Structure, no doubt (judge 6bbe saw it on the print)
    d, got = gate("iia-1938-39_p317_t78")
    assert got == []
    # the same shape where the line above holds figures is no wrap: still said
    line = ["United Kingdom; England and Wales.", "721", "760"]
    assert moves._wrapped(line, [["United Kingdom; England and Wales.", "", ""], ["", "721", "760"]], 0, 1, numfmt.DEFAULT)
    assert not moves._wrapped(line, [["United Kingdom; England and Wales.", "5", "6"], ["", "721", "760"]], 0, 1, numfmt.DEFAULT)
    assert not moves._wrapped(line, [["Sweden", "", ""], ["", "721", "760"]], 0, 1, numfmt.DEFAULT)


def test_the_re_paired_text_asks_what_the_print_answers():
    # iia p369: the reader's figures slid and the file is right; the text must not send the reader to move them
    d, got = gate("iia-1938-39_p369_crops")
    text = moves.said(d["ref"], got)
    assert "is each label printed on the line of its figures? Yes: confirm" in text
    assert "'Guatemala' beside 2,2" in text or "'Guatemala' beside" in text
    assert "slid and the file is right" not in text and "the reader's figures slid instead" not in text
    assert "the table before this import" in text


# ---- figure lines printed a line below their names: the words pair by height, a look at the cell outweighs them ------------------

LOW = ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea"]


@pytest.fixture
def low_book(tmp_path, monkeypatch):
    import pymupdf
    from diga import cli
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    figs = {n: (str(101 + 7 * i), str(500 + 11 * i)) for i, n in enumerate(LOW)}
    doc = pymupdf.open()
    page = doc.new_page()
    line = 0
    for i, n in enumerate(LOW):
        page.insert_text((72, 120 + 20 * line), n)
        low = 3 <= i <= 5                   # Djokja, Elmina, Fernando: each figure line one text line below its name
        y = 120 + 20 * (line + 1 if low else line)
        for x, v in zip((300, 380), figs[n]):
            page.insert_text((x, y), v)
        line += 2 if i == 5 else 1          # Fernando's figures stand on a line of their own
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    # read by height: Djokja blank, Elmina holds Djokja's, Fernando Elmina's, a line with no name Fernando's
    rows = []
    for i, n in enumerate(LOW):
        src = LOW[i - 1] if 4 <= i <= 5 else (None if i == 3 else n)
        rows.append([n, *(figs[src] if src else ("", ""))])
        if i == 5:
            rows.append(["", *figs["Fernando"]])
    csv = tmp_path / "t.csv"
    csv.write_text("label,a,b\n" + "\n".join(",".join(r) for r in rows) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "a reading paired by height, for the test"]) == 0
    return figs


def test_a_look_outweighs_the_words_pairing_by_height_and_one_figure_does_not_close_the_diagnosis(low_book, monkeypatch, capsys):
    from diga import cli
    from diga.element import Element
    figs = low_book
    monkeypatch.setattr(moves, "exempt", lambda: False)
    el = Element(lib.Ref.parse("book/p1/t1"))
    st = el.state()
    assert [st["rows"][r]["a"] for r in ("r004", "r005", "r006", "r007")] == ["", "122", "129", "136"]
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "shift", "--rows", "r004..r007", "--cols", "a,b", "--shift", "-1",
                     "--crop", "300: r004/a=122 r006/a=136"]) == 0
    [iss] = [i for i in el.open_issues() if i["found_by"] == "agent:slip"]
    assert iss["row"] == "r004" and iss["col"] is None
    # the words print each figure at the height of the line below: without a look at the cell the move is refused
    capsys.readouterr()
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--rows", "r005..r007", "--from-col", "b", "--shift", "-1"]) == 1
    err = capsys.readouterr().err
    assert "no look at them is recorded" in err and "--crop \"DPI: r004/b=FIG" in err
    # one column moved with a look at each figure the words place otherwise: moved, said, and the diagnosis stays open
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--rows", "r005..r007", "--from-col", "a", "--shift", "-1",
                     "--crop", "300: r005/a=129"]) == 0
    st = el.state()
    assert [st["rows"][r]["a"] for r in ("r004", "r005", "r006", "r007")] == ["122", "129", "136", ""]
    ev = [e for e in el.events() if e["event"] == "correct" and e["row"] == "r004" and e["col"] == "a"][-1]["evidence"]
    assert set(ev["page_against"]) <= {"r004/a", "r005/a", "r006/a"} and ev["page_against"]
    assert "its columns b saw no move" in capsys.readouterr().out
    assert st["issues"][iss["id"]]["open"]
    # a decision recorded on a cell with a crop is a look at it too
    for r, v in (("r004", figs["Djokja"][1]), ("r005", figs["Elmina"][1]), ("r006", figs["Fernando"][1])):
        i = el.issue(r, "b", "figure line below its name", "test")
        el.decide(i["id"], "its line's print", "test", use=v, why=["misplaced"], evidence=["close-look"],
                  fact={"act": "suggested", "value": v, "evidence": [{"id": "e1", "kind": "crop", "dpi": 300, "saw": v}]})
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--rows", "r005..r007", "--from-col", "b", "--shift", "-1"]) == 0
    st = el.state()
    assert [st["rows"][r]["b"] for r in ("r004", "r005", "r006", "r007")] == [figs["Djokja"][1], figs["Elmina"][1], figs["Fernando"][1], ""]
    assert not st["issues"][iss["id"]]["open"]


def test_a_look_does_not_outweigh_the_words_across_columns():
    named = [("r003", "c", "511", 300, True)]
    assert moves.looks({}, named, {("r003", "c"): "511"}) == {("r003", "c"): "crop at 300 dpi"}
    assert moves.looks({}, named, {("r003", "c"): "512"}) == {}
    sug = {("r003", "c"): {"value": "511", "issue": "i009", "fact": {"evidence": [{"kind": "crop", "dpi": 170}]}},
           ("r004", "c"): {"value": "88", "issue": "i010", "fact": {"evidence": [{"kind": "transcript"}]}}}
    assert moves.looks({"suggestions": sug}, [], {("r003", "c"): "511", ("r004", "c"): "88"}) == {("r003", "c"): "i009: crop at 170 dpi"}


# ---- a footnote key set aside beside a figure goes where the figure goes (fao-crops-1953 c008, fao-crops-1955 c025, fao-crops-1960 c016)

class _Named:          # what key_moves needs of an element: its name, and a kept reading
    ref = "book/p1/t1"

    def __init__(self, rd=None):
        self.rd = rd

    def reading(self, rid):
        return self.rd


def test_a_key_goes_with_its_figure_and_stays_where_the_move_cannot_tell():
    fmt = numfmt.DEFAULT
    st = _st(["label", "a", "b"], {"r001": ["Wheat", "", "120"], "r002": ["Rye", "", "31 150 21 910"],
                                   "r003": ["Oats", "77", "45"], "r004": ["Rice", "", "9"]})
    el = _Named()
    keys = {("r001", "b"): "1)", ("r002", "b"): "*", ("r003", "a"): "2)"}
    # a whole figure: its key goes with it, the cell it left loses it
    todo = moves.plan(None, st, mapping="r001/b>r001/a", fmt=fmt)
    k = moves.key_moves(el, st, todo, keys, fmt)
    assert {c: v[0] for c, v in k["set"].items()} == {("r001", "a"): "1)", ("r001", "b"): None} and not k["left"]
    # a part of a merged cell: the key stays, told with the commands
    todo = moves.plan(None, st, mapping="r002/b#2>r002/a", fmt=fmt)
    k = moves.key_moves(el, st, todo, keys, fmt)
    assert k["set"] == {} and "r002/b keeps its key '*'" in k["left"][0] and "dig-a key book/p1/t1/r002/a --set" in k["left"][0]
    # a figure written over, not moved on, keeps its key when the figure moving in brings none
    todo = moves.plan(None, st, mapping="r003/b>r003/a", fmt=fmt)
    k = moves.key_moves(el, st, todo, keys, fmt)
    assert k["set"] == {} and "r003/a keeps its key '2)'" in k["left"][0]
    # a shift down a line: each key goes with its figure, the first cell left loses its key
    todo = moves.plan(None, st, rows=["r001", "r002", "r003"], from_col="b", shift=1, fmt=fmt)
    k = moves.key_moves(el, st, todo, keys, fmt)
    assert {c: v[0] for c, v in k["set"].items()} == {("r002", "b"): "1)", ("r003", "b"): "*", ("r001", "b"): None}
    # slips --move copies a run back and empties no cell: a source that keeps its figure keeps its key
    copied = [t for t in todo if not t.get("leave")]
    k = moves.key_moves(el, st, copied, keys, fmt)
    assert {c: v[0] for c, v in k["set"].items()} == {("r002", "b"): "1)", ("r003", "b"): "*"}
    # from a kept reading: the key that reading set aside beside the figure comes with it
    rd = {"columns": [{"id": "x", "name": "x"}], "rows": [{"id": "r001", "cells": {"x": "120"}}],
          "method": {"footnote_keys_moved_out": {"r001": {"x": "3)"}}}}
    todo = [{"row": "r004", "col": "b", "now": "9", "new": "120", "src": ("r001", "x"), "part": None, "reading": "rd2"}]
    k = moves.key_moves(_Named(rd), st, todo, keys, fmt)
    assert {c: v[0] for c, v in k["set"].items()} == {("r004", "b"): "3)"}


def test_move_takes_the_key_set_aside_beside_a_figure(misplaced_book, monkeypatch, capsys):
    from diga import cli
    from diga.element import Element
    true, read, tmp_path = misplaced_book
    monkeypatch.setattr(moves, "exempt", lambda: False)
    el = Element(lib.Ref.parse("book/p1/t1"))
    assert cli.main(["key", "book/p1/t1/r003/c", "--set", "1)", "--seen", "522 1)"]) == 0
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misplaced-column", "--rows", "r003..r008", "--cols", "b,c",
                     "--crop", "300: r003/b=522 r008/b=577"]) == 0
    [iss] = [i for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    capsys.readouterr()
    assert cli.main(["move", "book/p1/t1", "--answers", iss["id"], "--from-col", "c", "--to-col", "b"]) == 0
    assert "footnote keys went with their figures: r003/b key None -> '1)'; r003/c key '1)' -> None" in capsys.readouterr().out
    keys = el.keys()
    assert keys.get(("r003", "b")) == "1)" and ("r003", "c") not in keys
    [e] = [e for e in el.events() if e["event"] == "key" and e["row"] == "r003" and e["col"] == "b"]
    assert e["evidence"] == {"basis": "move", "issue": iss["id"]} and "moved with its figure from r003/c" in e["reason"]
