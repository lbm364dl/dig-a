"""R130: every reading of a table has a say, aligned to the table line by line by content, whatever its line or column count.

Regression cases from the five vision readings of TDC pdf 20 (tdc-fr-1867-1876-p1/p20/table, 43/45/51/42/47 lines): a reading that
adds title lines, one that sets TOTAUX on lines of its own, one whose figures slid a column on half its lines. Before, `batch` kept only
readings of one shape and `readings_of_cell` paired lines by their labels; these readings lost their say on cells they read right."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import aligned, cli, lib, numfmt
from diga.element import Element

DATA = json.loads((Path(__file__).parent / "data" / "aligned" / "tdc_p20_readings.json").read_text(encoding="utf-8"))["readings"]
A, B, C, D, E = range(5)        # 43 lines (the base) · 45 (TOTAUX apart) · 51 (titles) · 42 (slid) · 47 (strips)


@pytest.fixture
def p20(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    el = Element(lib.Ref("book", 1, "table"))
    ids = [el.add_reading("table", r["columns"], r["rows"], {"reader": "vlm", "model": "test"}, "test")["id"] for r in DATA]
    return el, ids


def _row(st, *words, nth=0):
    hits = [r for r, cells in st["rows"].items() if all(any(w in (v or "") for v in cells.values()) for w in words)]
    return hits[nth]


def test_every_reading_has_a_say_whatever_its_line_count(p20):
    el, ids = p20
    st = el.state()
    assert st["base"] == ids[A]
    for k in (B, C, D, E):
        assert el.reading_role(ids[k], st) == "compared"
    al = aligned.align(el, st)
    fives = sum(1 for i in range(len(st["rows"])) for a in range(3, 16) if len(aligned.said(al, i, a)) == 5)
    assert fives >= 400          # most figure cells are read by all five (the coordinator's trial: ~450 of 470 by 4-5)


def test_title_lines_and_separate_totaux_lines_are_structure_not_noise(p20):
    el, ids = p20
    st = el.state()
    al = aligned.align(el, st)
    s = aligned.structure(al, numfmt.of("book"))
    before = [o for o in s["own"] if o["after"] == -1 and ids[C] in o["readings"]]
    assert any("MATI" in o["words"] for o in before)                    # C's title lines: lines only it has, before the first line
    totaux = [o for o in s["own"] if ids[B] in o["readings"] and o["words"].startswith("TOTAUX")]
    assert len(totaux) == 3 and not any(o["figs"] for o in totaux)     # B's TOTAUX on lines of their own: words only
    # and B still has its say on the figures of the TOTAUX Quantités lines
    r = _row(st, "Quantit")
    i = al["spine"]["rows"].index(r)
    assert aligned.said(al, i, al["spine"]["cols"].index("1867"))[ids[B]] == st["rows"][r]["1867"]


def test_a_reading_whose_figures_slid_is_read_under_its_shift(p20):
    el, ids = p20
    st = el.state()
    al = aligned.align(el, st)
    g = al["readings"][ids[D]]
    r = _row(st, "Italie")
    i = al["spine"]["rows"].index(r)
    assert g["shift"].get(i) == 1                                       # its label 'Italie' sits in the 1867 column on that line
    assert el.readings_of_cell(r, "1867", st)[ids[D]] == "288"          # so its 1867 figure is the one under 1868
    assert len(g["shift"]) >= 15                                        # about half its lines slid (the content says which)


def test_the_vote_of_all_readings_and_its_evidence(p20):
    el, ids = p20
    st = el.state()
    fmt = numfmt.of("book")
    al = aligned.align(el, st)
    r = _row(st, "Italie", nth=1)                    # the second Italie: 1869 read 157 by the base, 137 by the four others
    i, a = al["spine"]["rows"].index(r), al["spine"]["cols"].index("1869")
    ev = aligned.cell_evidence(al, i, a, fmt, rels=aligned.sums_of(st, fmt), sp=st)
    top = ev["groups"][0]
    assert top["value"] == "137" and len(top["readings"]) == 4
    assert ev["now"] == "157"
    # the gutter-cut column: readings differ by the digits at the end, the view says to look at the scan, not to vote
    r24 = _row(st, "2,782,71")
    ev = aligned.cell_evidence(al, al["spine"]["rows"].index(r24), len(st["columns"]) - 1, fmt)
    assert ev["cut"] and ev["suggests"]["how"] == "look"


def test_a_reading_with_other_columns_still_has_a_say(p20):
    el, ids = p20
    rd = DATA[A]
    cols = [c for c in rd["columns"] if c["id"] != "unit_s"]       # a reader that left out the units column
    rows = [{"id": r["id"], "cells": {k: v for k, v in r["cells"].items() if k != "unit_s"}} for r in rd["rows"]]
    rid = el.add_reading("table", cols, rows, {"reader": "vlm", "model": "other"}, "test")["id"]
    st = el.state()
    assert el.reading_role(rid, st) == "compared"
    r = _row(st, "Italie")
    assert el.readings_of_cell(r, "1867", st)[rid] == st["rows"][r]["1867"]


def test_readings_view_and_json(p20, capsys):
    el, ids = p20
    assert cli.main(["readings", str(el.ref)]) == 0
    out = capsys.readouterr().out
    assert "slid 1 column right" in out and "words only" in out and "TOTAUX" in out
    assert cli.main(["readings", str(el.ref), "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["readings"][ids[D]]["slid_lines"] and got["count"]["figure cells"] > 400
    assert cli.main(["readings", str(el.ref), "--against", ids[C]]) == 0      # before choosing: aligned to one reading
    assert "aligned to reading" in capsys.readouterr().out


def test_readings_brief_says_each_differing_cell_on_one_line(p20, capsys):
    """c041 (TDC): each differing cell took 3 to 8 lines of the same long sentences (170 KB for pdf 42); --brief says the same cells,
    one line each, with every reading's value, so nothing the long form lists is lost."""
    el, ids = p20
    assert cli.main(["readings", str(el.ref)]) == 0
    long_out = capsys.readouterr().out
    assert cli.main(["readings", str(el.ref), "--brief"]) == 0
    out = capsys.readouterr().out
    assert len(out) * 3 < len(long_out)
    cells, settled = [], set()
    for l in long_out.splitlines():
        if l.startswith("  r") and "| " in l and " table " in l:
            cells.append(l.split()[0])
        elif cells and l.strip().startswith("= settled by"):
            settled.add(cells[-1])
    brief = [l.split()[0] for l in out.splitlines() if l.startswith("  r") and " | " in l]
    assert cells and brief == [c for c in cells if c not in settled]        # the same cells, in the same order, one line each
    assert (f"({len(settled)} cells the readings differ on are settled already" in out) == bool(settled)
    line = next(l for l in out.splitlines() if l.startswith("  " + brief[0] + " "))
    assert len(line.split(" | ")) >= 2
    assert "+ after" in out or "+ before" in out                             # the lines only some readings have
    assert "A-Z: readings" in out


def test_batch_is_retired_and_says_what_instead(p20, capsys):
    # called as the old briefs and runner rule prescribed it, with every old option: the retirement message, not a parser error
    assert cli.main(["batch", "book", "1", "1", "--as", "table", "--hint-file", "x", "--parallel", "4", "--readings", "3",
                     "--extra", "2", "--number-columns", "--hint-even", "e", "--labels-from-facing"]) != 0
    err = capsys.readouterr()
    assert "retired" in (err.out + err.err) and "--times" in (err.out + err.err) and "dig-a readings" in (err.out + err.err)


def test_labels_anchor_the_lines_where_figures_alone_pair_one_off(p20):
    """Judge bfd5: mappas p11 resumo. As many lines as the table, the same labels; the reading put Grã-Bretanha's 1.225.762$827 on
    Hollanda's line, so figures alone paired Grã-Bretanha with Hollanda and Belgica with Grã-Bretanha. The labels agree in place:
    position pairs them."""
    el0, _ = p20
    d = json.loads((Path(__file__).parent / "data" / "aligned" / "mappas_p11_lines.json").read_text(encoding="utf-8"))
    el = Element(lib.Ref("book", 1, "resumo"))
    mk = lambda part: ([{"id": c} for c in part["columns"]],
                       [{"id": f"r{k + 1:03d}", "cells": dict(zip(part["columns"], line))} for k, line in enumerate(part["rows"])])
    el.add_reading("table", *mk(d["table"]), {"reader": "import"}, "test")
    rid = el.add_reading("table", *mk(d["reading"]), {"reader": "vlm", "model": "test"}, "test")["id"]
    st = el.state()
    al = aligned.align(el, st)
    assert al["readings"][rid]["pairs"] == {i: i for i in range(10)}
    gb = _row(st, "Grã-Bretanha")
    assert el.readings_of_cell(gb, "total", st)[rid] == "8.576.978$575"
    assert el.readings_of_cell(_row(st, "Belgica"), "total", st)[rid] == "853.878$870"


def test_a_suggestion_back_to_what_was_corrected_says_the_correction(p20):
    """Judge bfd5: FAO 1949 p21 r025, '3) 4 557' corrected from the readings' '34 557' after a look; the view suggested 34 557 back."""
    el, ids = p20
    st = el.state()
    r = _row(st, "Italie", nth=1)
    el.correct(r, "1869", "167", "agent", "looked at 600 dpi", "167")        # four readings 137; the agent saw 167
    st = el.state()
    fmt = numfmt.of("book")
    al = aligned.align(el, st)
    i, a = al["spine"]["rows"].index(r), al["spine"]["cols"].index("1869")
    ev = aligned.cell_evidence(al, i, a, fmt, fixes=aligned.corrections(el))
    assert ev["suggests"]["how"] == "corrected" and "corrected to 167 by agent" in ev["suggests"]["why"]
    ev = aligned.cell_evidence(al, i, a, fmt)          # no history given: the readings' majority, weak
    assert ev["suggests"]["how"] == "weak" and ev["suggests"]["value"] == "137"


def test_a_count_rests_only_on_lines_read_alone_and_in_place(p20):
    """Judge bfd5: vote counts a reading only where it read the line alone (not merged) and its figures did not slide."""
    el, ids = p20
    st = el.state()
    al = aligned.align(el, st)
    i = al["spine"]["rows"].index(_row(st, "Italie"))
    assert ids[D] not in aligned.plain_readers(al, i)          # its Italie line slid a column
    assert ids[A] in aligned.plain_readers(al, i)


# ---- R131: a new reading adds evidence, it does not reopen what is settled; a sum that closes with one value read settles in bulk ----
# The TDC pdf 20 readings before the unit's work (imp-020-023): the unit later fixed 157 -> 137 (r013/1869), 2,463 -> 2,460 (r011/1875)
# and 363 -> 365 (r031/1876) by their sums, and kept the misprint 186 (r042/1871: 181 + 7 = 188 printed 186). Rereading in strips then
# raised a "readers differ" doubt on every cell a strip read otherwise, cells a closing sum had settled among them (249 -> 441 items).

def _new_reading(el, changes: dict) -> dict:
    """The base reading with some cells read otherwise ({(row, col): value}): a new reading, compared as a reread is."""
    rows = [{"id": r["id"], "cells": {k: changes.get((r["id"], k), v) for k, v in r["cells"].items()}} for r in DATA[A]["rows"]]
    return el.add_reading("table", DATA[A]["columns"], rows, {"reader": "vlm", "model": "strips"}, "test")


def _readers_doubts(el, row, col):
    return [i for i in el.open_issues(row, col) if i["found_by"].startswith("disagreement:")]


def _no_sum_cell(el, st):
    fmt = numfmt.of("book")
    rels = aligned.sums_of(st, fmt)
    for r, cells in st["rows"].items():
        for c in ("1867", "1868", "1869"):
            if (cells.get(c) or "").replace(",", "").isdigit() and not aligned.sum_says(rels, st, r, c, [cells[c]], fmt):
                return r, c


def test_a_new_reading_opens_no_doubt_where_a_sum_settles_the_cell(p20, capsys):
    el, ids = p20
    st = el.state()
    assert st["rows"]["r015"]["1876"] == "2,399"            # r010..r015 = r016 in 1876 closes with 2,399, and with no other value read
    other = _no_sum_cell(el, st)
    rd = _new_reading(el, {("r015", "1876"): "2,390", other: "9" + st["rows"][other[0]][other[1]]})
    cli._compare(el, rd, "test")
    out = capsys.readouterr().out
    assert "2 cells differ" in out and "1 of the cells it differs on are settled (1 by a sum)" in out
    assert not _readers_doubts(el, "r015", "1876")           # evidence, shown in dig-a readings: no doubt
    assert _readers_doubts(el, *other)                       # a cell nothing settles keeps today's doubt
    ev = next(e for e in aligned.view(el)["cells"] if (e["row"], e["col"]) == ("r015", "1876"))
    assert ev["settled"]["how"] == "sum" and "2,390" in ev["said"].values()


def test_a_sum_that_closes_with_the_new_value_keeps_the_doubt(p20):
    el, ids = p20
    rd = _new_reading(el, {("r013", "1869"): "137"})         # the table holds 157; the sum closes with 137 only
    cli._compare(el, rd, "test")
    assert _readers_doubts(el, "r013", "1869")


def test_a_sum_that_would_close_with_other_lines_read_otherwise_does_not_settle(p20):
    """Exact: r031 + r032 = r033 closes with 430 as the table holds the lines, but with 439 too where a reading read a line otherwise
    (a total read otherwise can close with a line read otherwise): arithmetic does not settle 430 by itself."""
    el, ids = p20
    st = el.state()
    fmt = numfmt.of("book")
    al = aligned.align(el, st)
    i, a = al["spine"]["rows"].index("r033"), al["spine"]["cols"].index("de_1867_1876")
    ev = aligned.cell_evidence(al, i, a, fmt, rels=aligned.sums_of(st, fmt), sp=st)
    assert ev["closes_with"] == "430" and "439" in ev["rivals"] and not ev["strong"] and not ev["settled"]


def test_a_look_settles_until_arithmetic_says_otherwise(p20):
    el, ids = p20
    st = el.state()
    r, c = _no_sum_cell(el, st)
    el.correct(r, c, st["rows"][r][c] + "1", "agent", "looked at 600 dpi", st["rows"][r][c] + "1")
    el.check_cell("r013", "1869", "agent", "157")             # someone looked and read 157 where the sum closes with 137
    rd = _new_reading(el, {(r, c): "7", ("r013", "1869"): "137"})
    cli._compare(el, rd, "test")
    assert not _readers_doubts(el, r, c)                     # a look settles against a machine reading
    assert _readers_doubts(el, "r013", "1869")               # but the new value closes the sum: the look gives way to arithmetic


def test_settle_strong_lists_then_applies_with_the_relation(p20, capsys):
    el, ids = p20
    ref = str(el.ref)
    v0 = el.version()
    # a misprint someone kept: arithmetic gives the true total, not what is printed (left alone)
    iss = el.issue("r042", "1871", "states 186, but the sum of r040..r041 is 188", "check", found_by="check:sum")
    el.decide(iss["id"], "book prints 186; print kept", "agent", use="186", why=["misprint"])
    d = el.issue("r015", "1876", "reading x has '2,390' here", "test", found_by="disagreement:vlm-x")
    assert cli.main(["readings", ref, "--settle-strong"]) == 0
    out = capsys.readouterr().out
    assert "157 -> 137 (read so by 4 of 5 readings, the table's own 157)" in out and "2,463 -> 2,460" in out and "dry run" in out
    # judge 36ea: one reading alone against the table's own is no bulk change (365 was right here, the unit saw it at 600 dpi; elsewhere
    # such a lone value was the slip: tabgencom p111 693, indisch p182 '1')
    assert "363 (the sum says 365): left, one reading alone gives 365" in out
    assert "186 -> 188" not in out
    assert el.version() == v0                                # nothing written
    assert cli.main(["readings", ref, "--settle-strong", "--apply", "--by", "agent"]) == 0
    st = el.state()
    assert (st["rows"]["r013"]["1869"], st["rows"]["r011"]["1875"], st["rows"]["r031"]["1876"]) == ("137", "2,460", "363")
    assert st["rows"]["r042"]["1871"] == "186"
    fix = next(e for e in el.events() if e["event"] == "correct" and (e["row"], e["col"]) == ("r013", "1869"))
    assert not fix.get("seen") and fix["fact"]["evidence"][0]["kind"] == "relation" and fix["fact"]["evidence"][0]["holds"]
    closed = st["issues"][d["id"]]
    assert not closed["open"] and closed["outcome"] == "closes now" and closed["fact"]["evidence"][0]["kind"] == "relation"


def _sp(cells: dict, issues: dict | None = None) -> dict:
    return {"columns": [{"id": "label"}, {"id": "val"}], "rows": {r: {"label": r, "val": v} for r, v in cells.items()}, "spans": {},
            "issues": issues or {}, "notes": []}


SUM = [{"total": "r003", "members": ["r001", "r002"], "axis": "rows", "of": "lines", "matches": 6, "comparable": 6}]
FMT = None             # plain figures


def test_a_sum_the_print_is_known_not_to_keep_settles_nothing():
    """tabgencom p209: Colonies prints 103 where 713 + 193 = 906; the misprint was kept on the total after a look at 700 dpi. A reading's
    193 closes the sum, and is not what is printed: the sum settles nothing there."""
    sp = _sp({"r001": "713", "r002": "103", "r003": "906"})
    got = aligned.sum_says(SUM, sp, "r002", "val", ["103", "193"], FMT)
    assert got[0]["closes"] == ["193"]
    kept = {"i058": {"id": "i058", "row": "r003", "col": "val", "value": "906", "open": False, "outcome": "misprint kept",
                     "why": ["misprint", "sum-off"], "found_by": "reader"}}
    sp = _sp({"r001": "713", "r002": "103", "r003": "906"}, kept)
    off = aligned.print_off(sp)
    got = aligned.sum_says(SUM, sp, "r002", "val", ["103", "193"], FMT, off=off)
    assert got[0]["closes"] == [] and got[0]["off"].startswith("r003/val")


def test_a_total_over_blank_lines_is_no_sum():
    """tabgencom p275: a duty of 6 printed on a total line whose two lines are blank; a reading's 0 'closes' 0 + 0 = 0."""
    sp = _sp({"r001": "", "r002": "", "r003": "6"})
    assert aligned.sum_says(SUM, sp, "r003", "val", ["6", "0"], FMT) == []
    sp = _sp({"r001": "-", "r002": "35", "r003": "38"})          # one line printed, a dash beside it: still a sum
    assert aligned.sum_says(SUM, sp, "r002", "val", ["35", "38"], FMT)[0]["closes"] == ["38"]


def test_a_total_printed_as_a_dash_over_dashes_takes_part():
    """Judge 36ea, indisch p182 t108e: dashes across a line and its total; one slid reading put '1' in a line. The sum of nothing
    (total '-', lines '-') takes part and closes with the dash, not with 1."""
    sp = _sp({"r001": "-", "r002": "-", "r003": "-"})
    got = aligned.sum_says(SUM, sp, "r002", "val", ["-", "1"], FMT)
    assert got[0]["closes"] == ["-"]


def test_settling_in_bulk_is_a_change_to_the_book_the_view_is_not():
    import argparse
    from diga import runner
    assert runner.changes_book(argparse.Namespace(cmd="readings", apply=True, settle_strong=True))
    assert not runner.changes_book(argparse.Namespace(cmd="readings", apply=False, settle_strong=True))


def test_a_sum_found_in_the_figures_alone_must_hold_often_or_be_a_printed_total():
    """Judge 36ea, indisch p182 t108e: separate occupations' lines 'summed' to another line, holding by coincidence in two places."""
    sp = _sp({"r001": "-", "r002": "-", "r003": "1"})
    weak = [dict(SUM[0], matches=2, comparable=2)]
    assert aligned.sum_says(weak, sp, "r002", "val", ["-", "1"], FMT) == []
    sp["rows"]["r003"]["label"] = "Totaal"                    # the print says it is a total: it counts
    assert aligned.sum_says(weak, sp, "r002", "val", ["-", "1"], FMT)[0]["closes"] == ["1"]
