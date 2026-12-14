"""R115: slipped lines found on the page with their evidence (check:slip), the fix by moving the reader's figures, and the
banded reread's stitching. Real cases (tests/data/slips: the rough layer's words in the table's region, the slipped machine
reading, the table as it stands now, from the library on 2026-11-20)."""
import json
from pathlib import Path

import pytest

from diga import bands, numfmt, slips

DATA = Path(__file__).parent / "data" / "slips"


def case(name):
    d = json.loads((DATA / f"{name}.json").read_text())
    for w in d["words"]:            # a text layer's line is (block, line), kept as a list in JSON
        w["line"] = tuple(w["line"]) if isinstance(w["line"], list) else w["line"]
    fmt = numfmt.Format(**{k: tuple(v) if isinstance(v, list) else v for k, v in d["fmt"].items()})
    return d, fmt


def runs_of(name, which):
    d, fmt = case(name)
    return slips.find(None, d[which], d["words"], fmt, d["box"], others=False)


def covers(runs, rows, cols, shift):
    """Some run moves these columns over most of these lines, the same way."""
    for r in runs:
        if (r["shift"] > 0) == (shift > 0) and set(cols) & set(r["cols"]) and len(set(rows) & set(r["rows"])) * 2 >= len(rows):
            return True
    return False


def test_tabgencom_p66_the_slip_the_agent_called_slid_labels():
    # R115's case: the vision model's reading of pdf 66 (right half) put the figures of 'Fils de laine' … 'Papiers' a line up
    # (the reading's rows r019-r023 hold the figures printed one line lower); the agent retyped the table. Found on the page:
    runs = runs_of("tabgencom-fr-1928-p1_p66_exp", "slipped")
    assert covers(runs, ["r019", "r020", "r021", "r022", "r023"], ["c02", "c03", "c05"], +1)
    run = runs[0]
    # the evidence anyone can check: on these lines the page prints the figure the reading has one line up
    moved = [p for p in run["page"] if p["moved"]]
    assert len(moved) >= 10
    p = next(p for p in moved if p["row"] == "r020" and p["col"] == "c03")
    assert (p["table"], p["printed_on"], p["page_here"], p["table_from"]) == ("798", "r021", "77", "r019")
    said = slips.text(case("tabgencom-fr-1928-p1_p66_exp")[0]["slipped"], run)
    assert said.startswith("slipped lines r017–r023") and "one line below" in said
    # the table as it stands (retyped from crops) has no slip
    assert runs_of("tabgencom-fr-1928-p1_p66_exp", "table") == []


def test_iia_p305_slipped_reading_found():
    name = "iia-1938-39_p305_crops"
    assert covers(runs_of(name, "slipped"), ["r038", "r039", "r040", "r041"], ["c01", "c02", "c03"], +1)
    assert runs_of(name, "table") == []


def test_iia_p236_slip_shown_weak():
    # a small table whose reading slipped in many places (40 figures): the other columns sit on their rows too poorly (77%) for the
    # run to be raised; `dig-a slips --all` still shows it, marked weak
    name = "iia-1938-39_p236_t45-crops"
    d, fmt = case(name)
    assert runs_of(name, "slipped") == []
    weak = slips.find(None, d["slipped"], d["words"], fmt, d["box"], others=False, every=True)
    assert covers(weak, ["r020", "r021", "r022", "r023"], ["area_1936_ha", "area_1937_ha"], +1) and not weak[0]["raised"]
    assert runs_of(name, "table") == []


def test_fao_1949_p99_table_clean():
    # the reading slipped r008-r010 a line up in six columns; on this page the slip is not shown well enough to raise (recall is
    # partial: said in docs/readers.md); the retyped table raises nothing
    assert runs_of("fao-crops-1949_p99_crops", "table") == []


def test_anuario_p118_codes_printed_a_line_low():
    # The province codes of Anuario 1943 pdf 118 are printed one line below their names (Cáceres' 10 on Gerona's line, 48 under
    # Vizcaya's). The machine reading took them as printed; the table now has them on the names' lines. check:slip says so on the
    # table, with the shift: a doubt the agent answers from the print ('not an error' with what it saw), not a slip to undo blindly.
    runs = runs_of("anuario-es-1943_p118_table", "table")
    assert len(runs) == 1 and runs[0]["cols"] == ["col_12"] and runs[0]["shift"] == 1
    assert runs_of("anuario-es-1943_p118_table", "slipped") == []


@pytest.mark.parametrize("name", ["iia-1938-39_p370_crops", "tabgencom-fr-1928-p1_p93_exp", "iia-1938-39_p337_crops",
                                  "fao-crops-1949_p37_crops"])
def test_no_false_alarm_where_check_place_was_noisy(name):
    # a label centred on a group of lines (IIA pdf 370 'Indes néerlandaises'), lines that share their first words under a brace
    # (Tabgencom pdf 93 'Colis postaux : contenant …'), a total whose word is found inside another label (IIA pdf 337 'NORTH.
    # HEMIS. — Totals'), labels printed on both sides of a tilted page (FAO 1949 pdf 37): no slip
    assert runs_of(name, "table") == []


def test_one_doubt_per_run_with_fields():
    d, fmt = case("tabgencom-fr-1928-p1_p66_exp")
    run = slips.find(None, d["slipped"], d["words"], fmt, d["box"], others=False)[0]
    det = slips.detail(run)
    assert det["key"] == f"{run['rows'][0]}-{run['rows'][-1]}:+1"
    assert set(det) >= {"rows", "cols", "shift", "figs", "page", "moved"}
    assert all({"row", "col", "digits", "printed_on"} <= set(f) for f in det["figs"])


def test_move_takes_only_what_the_page_confirms():
    d, fmt = case("tabgencom-fr-1928-p1_p66_exp")
    st = d["slipped"]
    run = slips.find(None, st, d["words"], fmt, d["box"], others=False)[0]
    todo = slips.moves(st, slips.detail(run))
    assert todo
    for row, col, now, new, src in todo:
        assert st["rows"][src][col] == new         # a figure the reader read, moved, never typed
    got = {(r, c): new for r, c, _now, new, _src in todo}
    assert got[("r020", "c03")] == "77"            # Fils de laine prints 77 (the reading had it on Fils de coton)


def _strip(rows):
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}]
    return cols, [{"id": f"r{i + 1:03d}", "cells": {"label": l, "a": x, "b": y}} for i, (l, x, y) in enumerate(rows)]


def test_stitch_joins_strips_on_their_shared_lines():
    s1 = _strip([("Alpha", "1", "2"), ("Beta", "3", "4"), ("Gamma", "5", "6"), ("Delta", "7", "8")])
    s2 = _strip([("Gamma", "5", "6"), ("Delta", "7", "8"), ("Epsilon", "9", "10"), ("Zeta", "11", "12")])
    cols, rows, seams = bands.stitch([s1, s2], overlap=2)
    assert [r["cells"]["label"] for r in rows] == ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]
    assert seams[0]["shared"] == 2 and seams[0]["label_conflicts"] == 0


def test_stitch_passes_over_a_cut_fragment_and_keeps_labels_on_conflict():
    # Tabgencom pdf 84, strip 9: the top edge cut 'Thé' (its label read, its figures not) and the strip's labels slid a line
    # against its figures. The shared lines are paired by figures; where the two strips give a line other labels, the earlier
    # strip's line is kept, and the seam counts the conflicts (the strip is then asked again with a line more above).
    s1 = _strip([("Sucres", "122.498", "36.749"), ("Thé", "1.105", "2.132"), ("Tabac", "2.095", "2.730")])
    s2 = _strip([("Thé.", "", ""), ("Tabac", "1.105", "2.132"), ("Huiles", "2.095", "2.730"), ("Cire", "341", "3.753")])
    cols, rows, seams = bands.stitch([s1, s2], overlap=2)
    assert [(r["cells"]["label"], r["cells"]["a"]) for r in rows] == [("Sucres", "122.498"), ("Thé", "1.105"), ("Tabac", "2.095"),
                                                                     ("Cire", "341")]
    assert seams[0]["skipped_top"] == 1 and seams[0]["label_conflicts"] == 2


def test_cut_strips_overlap(tmp_path, monkeypatch):
    ys = [100 + 10 * i for i in range(30)]
    monkeypatch.setattr(bands, "lines_in", lambda slug, page, box: ys)
    monkeypatch.setattr(bands.pdf, "rough_tilt", lambda slug, page: 0.0)
    boxes = bands.cut("x", 1, [0, 90, 1000, 400], n=12, overlap=2)
    assert len(boxes) == 3
    assert boxes[0][1] == 90 and boxes[-1][3] == 400
    for a, b in zip(boxes, boxes[1:]):
        assert b[1] < a[3]          # each strip shares lines with the next


# ---- through the commands, on a book made for the test --------------------------------------------------------------------------

NAMES = ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea", "Jaffna", "Kandy", "Lombok"]


@pytest.fixture
def slipped_book(tmp_path, monkeypatch):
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
            page.insert_text((x, y), v)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    # the reader put the figures of columns a and b of lines 5-8 one line up (as Tabgencom pdf 66): Djokja (r004) holds Elmina's, …
    rows = [list(t) for t in true]
    for i in range(3, 7):
        rows[i][1], rows[i][2] = true[i + 1][1], true[i + 1][2]
    csv = tmp_path / "t.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in rows) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "a slipped reading, for the test"]) == 0
    return true


def test_check_raises_one_slip_doubt_per_run_and_move_fixes_it(slipped_book, capsys):
    from diga import cli, lib
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t1"))
    assert cli.main(["check", "book/p1/t1"]) == 0
    slip = [i for i in el.open_issues() if i["found_by"] == "check:slip"]
    assert len(slip) == 1
    iss = slip[0]
    assert iss["row"] == "r004" and iss["col"] is None and "slipped-lines" in iss["why"]
    assert iss["detail"]["shift"] == 1 and set(iss["detail"]["cols"]) == {"a", "b"}
    assert not [i for i in el.open_issues() if i["found_by"] == "check:place" and i["col"] in ("a", "b") and i["row"] in iss["detail"]["rows"]]
    assert cli.main(["check", "book/p1/t1"]) == 0                     # not raised twice
    assert len([i for i in el.open_issues() if i["found_by"] == "check:slip"]) == 1
    capsys.readouterr()
    # the print is looked at first (judge 59b1): no move without a crop naming a figure on a line of the run, nor against it
    assert cli.main(["slips", "book/p1/t1", "--move", iss["id"]]) == 1
    assert cli.main(["slips", "book/p1/t1", "--move", iss["id"], "--crop", "300: r005/a=136"]) == 1
    assert el.state()["rows"]["r005"]["a"] == "136"
    assert cli.main(["slips", "book/p1/t1", "--move", iss["id"], "--crop", "300: r005/a=129 what Elmina's line prints"]) == 0
    st = el.state()
    for r in ("r005", "r006", "r007"):
        i = int(r[1:]) - 1
        assert (st["rows"][r]["a"], st["rows"][r]["b"]) == slipped_book[i][1:3]
    assert not st["issues"][iss["id"]]["open"]
    ev = [e for e in el.events() if e["event"] == "correct"]
    assert ev and all(e["evidence"]["basis"] == "slip" and e["evidence"]["issue"] == iss["id"] and e["evidence"]["crop"]["saw"] == {"r005/a": "129"}
                      for e in ev)


def test_an_agents_diagnosis_is_fields_then_the_move_answers_it(slipped_book, capsys):
    from diga import cli, lib
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t1"))
    # a crop that contradicts the shift is refused, with the numbers
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1",
                     "--crop", "300: r005/a=136"]) == 1
    # no evidence: refused
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1"]) == 1
    assert not [i for i in el.open_issues() if i["found_by"] == "agent:slip"]
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1",
                     "--crop", "300: r005/a=129 r006/a=136 r006/b=555", "--seen", "r005 prints 129, the reading has 136"]) == 0
    [iss] = [i for i in el.open_issues() if i["found_by"] == "agent:slip"]
    d = iss["detail"]
    assert (d["kind"], d["rows"], d["cols"], d["shift"]) == ("shift", ["r004", "r005", "r006", "r007"], ["a", "b"], 1)
    assert d["evidence"]["crop"]["saw"] == {"r005/a": "129", "r006/a": "136", "r006/b": "555"} and d["checked"]
    assert d["has"]["r005/a"] == "136" and "slipped-lines" in iss["why"]
    assert cli.main(["slips", "book/p1/t1", "--move", iss["id"]]) == 0
    st = el.state()
    assert [st["rows"][r]["a"] for r in ("r005", "r006", "r007", "r008")] == ["129", "136", "143", "150"]
    assert not st["issues"][iss["id"]]["open"]


def test_reread_in_bands_reads_strips_and_stitches_them(slipped_book, capsys, monkeypatch):
    from diga import cli, lib, readers
    from diga.element import Element, table
    asked = []

    def strip_reader(reader, slug, page, kind, box, hint=None, rotate=0, head=None, **kw):
        # the page's lines whose middle is in the strip (lines at y = 120 + 20 i points on an 842-point page), read right
        asked.append((box, hint, head))
        lines = [t for i, t in enumerate(slipped_book) if box[1] <= (120 + 20 * i - 4) / 842 * 1000 <= box[3]]
        cols, rows = table(["label", "a", "b", "c"], [list(t) for t in lines])
        return cols, rows, {"reader": "vlm", "model": "fake", "usage": {"input_tokens": 10, "output_tokens": 5}}, None
    monkeypatch.setattr(readers, "read", strip_reader)
    assert cli.main(["reread", "book/p1/t1", "--bands", "5", "--overlap", "2", "--box", "0", "100", "1000", "460",
                     "--adopt", "the reading slipped; read in bands"]) == 0
    assert len(asked) >= 3 and "strip 2 of" in asked[1][1] and "label | a | b | c" in asked[1][1]
    assert asked[0][2] is None and asked[1][2] and all(h == asked[1][2] for _b, _h, h in asked[1:])   # R116: the head goes with each later strip
    assert "column headings are repeated" in asked[1][1]
    st = Element(lib.Ref.parse("book/p1/t1")).state()
    assert [tuple(c.values()) for c in st["rows"].values()] == [tuple(t) for t in slipped_book]
    rd = Element(lib.Ref.parse("book/p1/t1")).reading(st["base"])
    assert rd["method"]["bands"]["lines"] == 5 and rd["method"]["usage"]["input_tokens"] == 10 * len(asked)
    assert "slips in the new reading: 0" in capsys.readouterr().out


def test_replacing_a_reading_names_the_diagnosis_it_answers(slipped_book, tmp_path, monkeypatch, capsys):
    # R115 (maintainer: "we still dont know why agents decide the extraction seems slipped"): adopt, import or reread adopted over
    # a table, and amend of many cells, name the diagnosis they answer; the adoption records it; only the cells it covers have
    # their doubts closed as adopted, the other differing cells stay open
    from diga import cli, lib
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t1"))
    st = el.state()
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    with pytest.raises(lib.DigaError, match="say what it answers"):
        slips.answered(el, st, None, "dig-a adopt")
    with pytest.raises(lib.DigaError, match="no doubt with fields of that id"):
        slips.answered(el, st, ["i999"], "dig-a adopt")
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")
    # a retyped table that also changes one cell outside the slip (r010/c)
    rows = [list(t) for t in slipped_book]
    rows[9][3] = "999"
    csv = tmp_path / "typed.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in rows) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "typed"]) == 0
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    differing = {(i["row"], i["col"]) for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"}
    assert ("r010", "c") in differing and ("r005", "a") in differing
    # a diagnosis whose evidence is the reading being adopted answers nothing (judge c355: circular)
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1",
                     "--from-reading", rid]) == 0
    [circ] = [i["id"] for i in el.open_issues() if i["found_by"] == "agent:slip"]
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    with pytest.raises(lib.DigaError, match="no evidence for itself"):
        slips.answered(el, el.state(), [circ], "dig-a adopt", rid)
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")
    el.resolve(circ, "superseded", "test", note="withdrawn: circular")
    # R119: four lines are shown on two of them, half the run apart (one crop line alone is refused)
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1",
                     "--crop", "300: r005/a=129"]) == 1
    assert cli.main(["slips", "book/p1/t1", "--diagnose", "--rows", "r004..r007", "--cols", "a,b", "--shift", "1",
                     "--crop", "300: r005/a=129 r007/a=143"]) == 0
    [diag] = [i["id"] for i in el.open_issues() if i["found_by"] == "agent:slip"]
    assert cli.main(["adopt", "book/p1/t1", rid, "--reason", "the typed table", "--answers", diag]) == 0
    st = el.state()
    adopt = [e for e in el.events() if e["event"] == "adopt"][-1]
    assert adopt["answers"] == [diag] and not st["issues"][diag]["open"]
    still = {(i["row"], i["col"]) for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"}
    assert ("r010", "c") in still and ("r005", "a") not in still


def test_the_p66_diagnosis_fits_the_fields():
    # what happened on Tabgencom pdf 66 (the survey): lines r017-r023 shifted +1, 'Fers et aciers' and 'Pierres gemmes' merged, 636
    # lost. Each is a diagnosis dig-a can state and check on the slipped reading (here the reading laid out as a table)
    d, fmt = case("tabgencom-fr-1928-p1_p66_exp")
    st = dict(d["slipped"], issues={})

    class El:              # the slipped reading as an element would hold it
        ref = "tabgencom-fr-1928-p1/p66/exp"
    ids = list(st["rows"])
    rows = ids[ids.index("r017"):ids.index("r023") + 1]
    shift = slips.diagnosis(El, st, "shift", rows, ["c02", "c03", "c04", "c05"], 1, fmt,
                            crop="300: r020/c03=77 r021/c03=798 r022/c03=753 r023/c03=151")
    assert shift["shift"] == 1 and {"row": "r020", "col": "c03", "to": "77"} in shift["moves"]
    with pytest.raises(Exception, match="does not bear out"):
        slips.diagnosis(El, st, "shift", rows, ["c03"], 1, fmt, crop="300: r020/c03=798")
    # the print has no quantity on Pierres gemmes (dots) and 322 beside it; the reading put Fers et aciers' 9.591 on that line
    merged = slips.diagnosis(El, st, "merged", ["r017"], ["c02", "c03"], None, fmt, crop="300: r017/c02=... r017/c03=322")
    with pytest.raises(Exception, match="shows the table right"):
        slips.diagnosis(El, st, "merged", ["r017"], ["c03"], None, fmt, crop="300: r017/c03=322")
    with pytest.raises(Exception, match="not lost"):
        slips.diagnosis(El, st, "lost", ["r017"], ["c03"], None, fmt, crop="300: r017/c03=9.591")
    lost = slips.diagnosis(El, st, "lost", ["r017"], ["c03"], None, fmt, crop="300: r017/c03=636")
    assert merged["kind"] == "merged" and lost["evidence"]["crop"]["saw"] == {"r017/c03": "636"}


def test_anuario_1923_p22_brace_group_is_no_slip():
    # Anuario 1923 pdf 22 (judge 59b1): '5.ª Aragón { Zaragoza / Huesca / Teruel', a right table on a page whose text layer tilts
    # (Huesca's line falls 11 permille across the page, its lines 10 apart). The check raised 3 runs here; it is silent now (the
    # tilt read from the table's own lines; a row's figures traced along their printed line)
    assert runs_of("anuario-es-1923_p22_g2", "table") == []
    # and a move the check would have proposed (Teruel's 150 onto Huesca's line) is refused by what the print shows
    d, fmt = case("anuario-es-1923_p22_g2")
    st = d["table"]
    assert st["rows"]["r023"]["c08"] == "52"
    with pytest.raises(Exception, match="does not bear out the move"):
        slips.check_move(None, st, [("r023", "c08", "52", "150", "r024")], crop="300: r023/c08=52")
    with pytest.raises(Exception, match="check the print before moving"):
        slips.check_move(None, st, [("r023", "c08", "52", "150", "r024")])


def test_a_diagnosis_of_any_kind_checks_its_evidence(slipped_book, tmp_path, capsys):
    # the faults the library's adoptions name (judge 59b1: a lost column, a region cut off, a wrong split, header rows, misreads):
    # each is a kind, and each kind's evidence is checked
    from diga import cli, lib
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t1"))
    # a misread: the crop must differ from the table somewhere it names
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r002", "--cols", "c", "--crop", "300: r002/c=913"]) == 1
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r002", "--cols", "c", "--crop", "300: r002/c=918"]) == 0
    # a lost column: another reading that has one more column shows it; one with as many does not
    wide = tmp_path / "wide.csv"
    wide.write_text("label,a,b,c,d\n" + "\n".join(",".join(list(t) + ["1"]) for t in slipped_book) + "\n")
    assert cli.main(["import", "book/p1/t1", str(wide), "--method", "read again"]) == 0
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "lost-column", "--cols", "Total", "--from-reading", rid]) == 0
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "extra-column", "--cols", "c", "--from-reading", rid]) == 1
    # a region cut off: a sum that fails as the table stands
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "cut", "--rows", "r012", "--sum", "r001..r002 = r003"]) == 0
    kinds = sorted((i["detail"] or {}).get("kind") for i in el.open_issues() if i["found_by"] in ("agent:diagnosis", "agent:slip"))
    assert kinds == ["cut", "lost-column", "misread"]
    # what an adoption may answer: any doubt with fields; a doubt in words only is not
    st = el.state()
    assert cli.main(["flag", "book/p1/t1/r002/c", "--reason", "looks odd", "--why", "other"]) == 0
    words_only = [i["id"] for i in el.open_issues() if i["found_by"] not in ("agent:diagnosis", "agent:slip")
                  and not i["found_by"].startswith("disagreement")][0]
    with pytest.raises(lib.DigaError, match="no doubt with fields"):
        slips.answered(el, el.state(), [words_only], "dig-a adopt")
    dis = [i["id"] for i in el.open_issues() if i["found_by"].startswith("disagreement")]
    assert dis and slips.answered(el, el.state(), dis[:1], "dig-a adopt")


def test_an_adoption_that_changes_no_cell_is_not_asked(slipped_book, tmp_path, monkeypatch):
    # a structure backfill, notes, heads (judge 59b1's survey: "backfill of the printed structure (faithful layer)")
    import argparse
    from diga import cli, lib
    from diga.element import Element
    el = Element(lib.Ref.parse("book/p1/t1"))
    same = tmp_path / "same.csv"
    same.write_text("label,a,b,c\n" + "\n".join(",".join(r["cells"][c] for c in ("label", "a", "b", "c"))
                                               for r in [{"cells": v} for v in el.state()["rows"].values()]) + "\n")
    assert cli.main(["import", "book/p1/t1", str(same), "--method", "same figures"]) == 0
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    assert cli._answers(argparse.Namespace(answers=None), el, "dig-a adopt", rid) is None
    first = [e["reading"] for e in el.events() if e["event"] == "reading"][0]
    other = tmp_path / "other.csv"
    other.write_text("label,a,b,c\n" + "\n".join(",".join(t) for t in slipped_book) + "\n")
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")
    assert cli.main(["import", "book/p1/t1", str(other), "--method", "typed"]) == 0
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    rid2 = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    with pytest.raises(lib.DigaError, match="say what it answers"):
        cli._answers(argparse.Namespace(answers=None), el, "dig-a adopt", rid2)
    assert first != rid2


def test_slips_looks_without_writing(slipped_book, capsys, monkeypatch):
    from diga import cli
    monkeypatch.delenv("DIGA_MAINTAINER", raising=False)
    capsys.readouterr()
    assert cli.main(["slips", "book/p1/t1"]) == 0               # no run needed: it only looks
    out = capsys.readouterr().out
    assert "1 runs of slipped figures" in out and "slipped lines r004" in out
