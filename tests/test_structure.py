"""The faithful layer: printed header, row roles, spans (docs/faithful.md)."""
import csv
import json

import pymupdf
import pytest

from folio import checks, cli, lib, structure, viewer
from folio.element import Element, from_lines

COLS = "label,cg_brut,cg_net,cg_val"
TYPED = """^1-2 PAYS = label
^1 COMMERCE GÉNÉRAL = cg_brut..cg_val
^2 au brut = cg_brut
^2 au net = cg_net
^2 VALEURS = cg_val
^3 Quintaux métriques = cg_brut..cg_net
^3 mille fr. = cg_val
#{item} 027. — BORATE DE MANGANÈSE
Grande-Bretagne | 50{span=2,centre} | _
Allemagne | 30{span=2,centre} | _
Pays-Bas | 8{span=2,centre} | _
{total} Total | 88{span=2,centre} | 65
Russia | _ | _ | _
Italie | 963 | 867 | _
"""


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "a page")
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    return tmp_path


def run(*argv):
    return cli.main(list(argv))


def typed(library, text=TYPED, name="t1"):
    f = library / f"{name}.txt"
    f.write_text(text)
    assert run("import", f"book/p1/{name}", str(f), "--lines", "--columns", COLS, "--method", "typed") == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def test_lines_syntax_records_header_roles_and_spans():
    extras = {}
    cols, rows, notes = from_lines(TYPED, COLS.split(","), extras)
    assert [r["cells"]["label"] for r in rows][:2] == ["027. — BORATE DE MANGANÈSE", "Grande-Bretagne"]
    assert rows[0]["role"] == "item" and rows[0]["wide"] is True
    assert rows[1]["cells"] == {"label": "Grande-Bretagne", "cg_brut": "50", "cg_net": "", "cg_val": ""}
    assert rows[1]["spans"] == [{"cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "align": "centre"}]
    assert rows[4]["role"] == "total" and "role" not in rows[5]          # 'Russia | _ | _ | _': no role claimed
    assert from_lines("# ASIA\n", COLS.split(","))[1][0]["role"] == "section"
    head = {(h["text"], tuple(h["cols"]), tuple(h["levels"])) for h in extras["header"]}
    assert ("COMMERCE GÉNÉRAL", ("cg_brut", "cg_net", "cg_val"), (1, 1)) in head and ("PAYS", ("label",), (1, 2)) in head
    with pytest.raises(lib.FolioError, match="counts as N"):
        from_lines("A | 5{span=2} | 1 | 2\n", COLS.split(","))
    with pytest.raises(lib.FolioError, match="header"):
        from_lines("^1 X = label..cg_net\n^1 Y = cg_net\n", COLS.split(","))      # two cells on one spot


def test_import_round_trips_through_show_lines(library, capsys):
    el = typed(library)
    st = el.state()
    assert len(st["header"]) == 7 and st["roles"]["r005"]["role"] == "total" and "r006" not in st["roles"]
    assert st["spans"]["r002"][0]["anchor"] == "cg_brut"
    capsys.readouterr()
    run("show", "book/p1/t1", "--lines")
    out = capsys.readouterr().out
    assert "^1 COMMERCE GÉNÉRAL = cg_brut..cg_val" in out and "#{item} 027. — BORATE DE MANGANÈSE" in out
    assert "{total} Total | 88{span=2,centre} | 65" in out and "Grande-Bretagne | 50{span=2,centre}" in out
    # Mulhall c029: a row the reader left blank (a row of dots) is NOT written as a heading line when no role says so
    assert "Russia | _ | _ | _" in out and "# Russia" not in out
    f = library / "blank.csv"
    f.write_text("label,a,b\nRussia,,\nItaly,1,2\n")
    run("import", "book/p1/csv", str(f), "--method", "a reader that left the dots out")
    capsys.readouterr()
    run("show", "book/p1/csv", "--lines")
    assert capsys.readouterr().out.splitlines()[0] == "Russia | _ | _"
    el2 = typed(library, out, "t2")
    st2 = el2.state()
    assert st2["rows"] == st["rows"] and st2["header"] == st["header"] and st2["spans"] == st["spans"]
    assert {r: v["role"] for r, v in st2["roles"].items()} == {r: v["role"] for r, v in st["roles"].items()}


def test_a_span_anchored_in_its_second_column_round_trips(library, capsys):
    el = typed(library, "A | _ | 7 | 1\nB | _ | 3 | 2\n", "t3")
    run("span", "book/p1/t3/r001/cg_brut", "--to", "cg_net", "--align", "centre", "--seen", "7 centred across brut and net")
    assert el.state()["spans"]["r001"][0]["anchor"] == "cg_net"
    capsys.readouterr()
    run("show", "book/p1/t3", "--lines")
    out = capsys.readouterr().out
    assert "A | 7{span=2,centre,@2} | 1" in out
    el4 = typed(library, out, "t4")
    assert el4.state()["rows"] == el.state()["rows"] and el4.state()["spans"]["r001"][0]["anchor"] == "cg_net"


def test_show_prints_the_printed_form(library, capsys):
    typed(library)
    capsys.readouterr()
    run("show", "book/p1/t1")
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert any("COMMERCE GÉNÉRAL" in l for l in lines) and any("Quintaux métriques" in l for l in lines)
    gb = next(l for l in lines if l.startswith("r002"))
    assert gb.count("50") == 1                    # one value, printed once across brut and net
    assert "tot" in next(l for l in lines if l.startswith("r005"))
    assert "a value centred across columns is ONE printed value" in out


def test_role_and_span_commands_and_a_covered_cell_cannot_be_fixed(library, capsys):
    el = typed(library, "Total | 1 | 2 | 3\nA | 5 | _ | 1\n", "t5")
    assert run("role", "book/p1/t5/r001", "--as", "total") == 0
    assert el.state()["roles"]["r001"]["role"] == "total"
    assert run("role", "book/p1/t5/r001", "--as", "-") == 0
    assert "r001" not in el.state()["roles"]
    assert run("span", "book/p1/t5/r001/cg_brut", "--to", "cg_net", "--seen", "x") == 1     # two values: not one printed value
    assert run("span", "book/p1/t5/r002/cg_brut", "--to", "cg_net", "--seen", "5 centred") == 0
    assert run("fix", "book/p1/t5/r002/cg_net", "--to", "5", "--seen", "5", "--reason", "x") == 1
    assert "covered by the span" in capsys.readouterr().err
    assert run("span", "book/p1/t5/r002/cg_net", "--clear", "--seen", "printed in brut only") == 0
    assert not el.state()["spans"]
    assert el.version() == 1                       # structure changes no cell and no version


def test_rename_and_drop_carry_the_structure(library):
    el = typed(library)
    assert run("rename-column", "book/p1/t1", "cg_net", "cg_netto", "--reason", "x") == 0
    st = el.state()
    assert st["spans"]["r002"][0]["cols"] == ["cg_brut", "cg_netto"]
    assert any(h["cols"] == ["cg_brut", "cg_netto", "cg_val"] for h in st["header"])
    assert run("drop", "book/p1/t1/r005", "--reason", "x", "--seen", "x") == 0
    assert "r005" not in el.state()["roles"] and "r005" not in el.state()["spans"]


def test_event_roles_and_spans_follow_a_machine_reading_adopted_later(library, tmp_path):
    el = typed(library, "A | 5 | _ | 1\nB | 3 | _ | 2\nTotal | 8 | _ | 3\n", "t6")
    run("role", "book/p1/t6/r003", "--as", "total")
    run("span", "book/p1/t6/r001/cg_brut", "--to", "cg_net", "--seen", "x")
    cols = [{"id": c, "name": c} for c in COLS.split(",")]
    rows = [{"id": f"x{i}", "cells": dict(zip(COLS.split(","), r))} for i, r in enumerate([["A", "5", "", "1"], ["B", "3", "", "2"], ["Total", "8", "", "3"]])]
    rd = el.add_reading("table", cols, rows, {"reader": "vlm", "model": "m"}, "test")
    el.adopt(rd["id"], "test", "test")
    st = el.state()
    assert st["roles"]["x2"]["role"] == "total" and st["spans"]["x0"][0]["cols"] == ["cg_brut", "cg_net"]


def test_header_command_sets_and_removes_a_cell(library):
    el = typed(library, "A | 5 | 1 | 1\n", "t7")
    assert run("header", "book/p1/t7", "--set", "^1 Quantités = cg_brut..cg_net", "--set", "^1 Valeurs = cg_val") == 0
    assert len(el.state()["header"]) == 2
    assert run("header", "book/p1/t7", "--set", "^1 QUANTITÉS = cg_brut..cg_net") == 0     # amend: same place, new text
    assert sorted(h["text"] for h in el.state()["header"]) == ["QUANTITÉS", "Valeurs"]
    assert run("header", "book/p1/t7", "--remove", "^1 = cg_val") == 0
    assert [h["text"] for h in el.state()["header"]] == ["QUANTITÉS"]
    assert run("header", "book/p1/t7", "--set", "^1 Y = cg_net..cg_val") == 1               # overlaps QUANTITÉS on line 1


def test_tree_and_leaf_paths():
    cols = [{"id": c} for c in COLS.split(",")]
    _, _, _ = from_lines("A | 1 | 2 | 3\n", COLS.split(","))
    extras = {}
    from_lines(TYPED, COLS.split(","), extras)
    t = structure.tree(extras["header"], cols)
    cg = next(n for n in t if n["text"] == "COMMERCE GÉNÉRAL")
    # a unit printed across brut and net has no single cell above it but the group: the tree is a view, the cells are the record
    assert [c["text"] for c in cg["children"]] == ["au brut", "au net", "VALEURS", "Quintaux métriques"]
    assert structure.leaf_paths(extras["header"], cols)["cg_brut"] == ["COMMERCE GÉNÉRAL", "au brut", "Quintaux métriques"]


def test_sums_say_which_reading_of_a_span_closes(library):
    # three countries centred across brut and net, the total printed in brut and in net separately: the net total closes
    # only when the spanned figures count in net too
    el = typed(library, "A | 50{span=2,centre} | _\nB | 30{span=2,centre} | _\nC | 8{span=2,centre} | _\n{total} Total | 88 | 88 | 9\n", "t8")
    rels = checks.table_sums(el.state())
    rel = next(r for r in rels if r["axis"] == "rows" and r["total"] == "r004")
    by = {x["col"]: x for x in rel["span_readings"]}
    assert by["cg_brut"]["counted"] is True and by["cg_net"]["counted"] is True and by["cg_net"]["not_counted"] is None
    assert any(t.startswith("span: cg_net") and "closes counting the spanned values in this column" in t for t in checks.span_reading_text(rel))


def test_a_failure_that_a_span_reading_closes_is_not_a_doubt(library, capsys):
    # A..C centred across brut and net (held in net, as a draft put them); the net total holds only D and E: in net the sum
    # closes only when the spanned values are NOT counted there, and check says so instead of raising a doubt
    el = typed(library, "A | 50{span=2,c,@2} | _\nB | 30{span=2,c,@2} | _\nC | 8{span=2,c,@2} | _\nD | 2 | 2 | 1\nE | 3 | 3 | 1\n"
                        "{total} Total | 93 | 5 | 2\n", "t9")
    rel = next(r for r in checks.table_sums(el.state()) if r["axis"] == "rows" and r["total"] == "r006")
    assert not rel["bad"]
    by = {x["col"]: x for x in rel["span_readings"]}
    assert by["cg_brut"]["counted"] is True and by["cg_net"]["counted"] is False and by["cg_net"]["not_counted"] is True
    assert rel["span_closes"][0]["col"] == "cg_net" and "not counted in cg_net" in rel["span_closes"][0]["reading"]
    capsys.readouterr()
    run("check", "book/p1/t9")
    out = capsys.readouterr().out
    assert "closes at r006/cg_net with the spanned values not counted in cg_net" in out
    assert "span: cg_brut (spanned values in r001, r002, r003): closes only when the spanned values count in this column" in out
    assert not [i for i in el.open_issues() if i["found_by"] == "check:sum"]


def test_recorded_roles_steer_the_checks(library):
    # without roles the line 'B' (= A + nothing) could be read as a total; a recorded data role forbids it; a note adds nothing
    el = typed(library, "A | 4 | 4 | 4\nB | 4 | 4 | 4\nC | 8 | 8 | 8\nD | 1 | 1 | 1\nE | 2 | 2 | 2\nF | 3 | 3 | 3\n", "t10")
    before = {r["total"] for r in checks.table_sums(el.state()) if r["axis"] == "rows"}
    assert "r003" in before
    run("role", "book/p1/t10/r003", "--as", "data")
    after = {r["total"] for r in checks.table_sums(el.state()) if r["axis"] == "rows"}
    assert "r003" not in after
    # shape: a recorded heading closes a block; a span fills the columns it is printed across
    st = {"columns": [{"id": c} for c in ["l", "a", "b", "c", "d"]], "rows": {f"r{i}": {"l": "x", "a": "1", "b": "1", "c": "1", "d": "1"} for i in range(6)},
          "spans": {"r3": [{"cols": ["a", "b"], "anchor": "a"}]}, "roles": {}}
    st["rows"]["r3"]["b"] = ""
    assert not checks.shape_odd(st)


def test_export_writes_the_faithful_form_and_marks_the_csv_derived(library, tmp_path):
    typed(library)
    out = tmp_path / "t1.csv"
    run("export", "book/p1/t1", "--out", str(out))
    rows = list(csv.DictReader(open(out)))
    gb = next(r for r in rows if r["label"] == "Grande-Bretagne")
    assert gb["cg_brut"] == "50" and gb["cg_net"] == "" and gb["_spans"] == "cg_brut..cg_net centre @cg_brut"
    assert next(r for r in rows if r["label"] == "Total")["_role"] == "total"
    side = json.loads(open(str(out) + ".folio.json").read())
    assert side["forms"]["csv"].startswith("t1.csv: derived (tidy)")
    f = side["faithful"]
    assert f["header_tree"][1]["text"] == "COMMERCE GÉNÉRAL"
    r2 = next(r for r in f["rows"] if r["id"] == "r002")
    assert r2["cells"][1] == {"cols": ["cg_brut", "cg_net"], "value": "50", "align": "centre", "anchor": "cg_brut"}
    r6 = next(r for r in f["rows"] if r["id"] == "r006")
    assert (r6["role"], r6["wide"], r6["recorded"]) == ("section", True, False)        # inferred, and said to be


def test_export_without_structure_is_unchanged(library, tmp_path):
    typed(library, "A | 1 | 2 | 3\n", "t11")
    out = tmp_path / "t11.csv"
    run("export", "book/p1/t11", "--out", str(out))
    assert open(out).readline().strip() == "_ref,label,cg_brut,cg_net,cg_val"


def test_viewer_api_carries_the_structure(library):
    typed(library)
    v = viewer.element_view("book/p1/t1")
    s = v["structure"]
    assert s["recorded"] and s["header_depth"] == 3 and s["roles"]["r005"] == {"role": "total", "wide": False, "recorded": True}
    assert s["spans"][0] == {"row": "r002", "cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "value": "50", "align": "centre"}
    assert s["roles"]["r006"]["recorded"] is False


def test_propose_then_apply(library, tmp_path, capsys):
    f = tmp_path / "p.txt"
    f.write_text("1. Volksscholen | 5 | 6 | 1\nB | 1 | 2 | 3\n")
    assert run("import", "book/p1/t12", str(f), "--lines", "--columns", "label,tons_british,tons_imported,value_total", "--method", "typed") == 0
    el = Element(lib.Ref.parse("book/p1/t12"))
    run("drop", "book/p1/t12/r002", "--reason", "x", "--seen", "x")
    capsys.readouterr()
    run("structure", "book/p1/t12", "--propose")
    out = capsys.readouterr().out
    assert "^1 tons = tons_british..tons_imported" in out and "^2 british = tons_british" in out and "^1-2 value_total = value_total" in out
    g = tmp_path / "s.txt"
    g.write_text("^1 Tons (000 omitted) = tons_british..tons_imported\n^2 British = tons_british\n^2 Imported = tons_imported\n"
                 "^1-2 Value = value_total\nrole r001 data  # a comment\n")
    assert run("structure", "book/p1/t12", "--apply", str(g)) == 1          # --seen is needed
    assert run("structure", "book/p1/t12", "--apply", str(g), "--seen", "the head") == 0
    st = el.state()
    assert len(st["header"]) == 4 and st["roles"]["r001"]["role"] == "data"
    bad = tmp_path / "bad.txt"
    bad.write_text("^1 X = nothere\nrole r001 total\n")
    n = len(el.events())
    assert run("structure", "book/p1/t12", "--apply", str(bad), "--seen", "x") == 1
    assert len(el.events()) == n                  # all or none


def test_propose_spans_from_pinned_boxes():
    st = {"columns": [{"id": c, "name": c} for c in ["pays", "cg_brut", "cg_net", "cg_val"]],
          "rows": {"r1": {"pays": "A", "cg_brut": "176", "cg_net": "158", "cg_val": ""},
                   "r2": {"pays": "B", "cg_brut": "8", "cg_net": "7", "cg_val": ""},
                   "r3": {"pays": "C", "cg_brut": "46", "cg_net": "41", "cg_val": ""},
                   "r4": {"pays": "D", "cg_brut": "50", "cg_net": "", "cg_val": ""}}, "spans": {}, "roles": {}}
    box = lambda x0, x1: [x0, 0, x1, 5]
    side = {"cells": [{"row": "r1", "col": "cg_brut", "status": "traced", "box": box(205.3, 218.3)},
                      {"row": "r2", "col": "cg_brut", "status": "traced", "box": box(214.0, 218.2)},
                      {"row": "r3", "col": "cg_brut", "status": "traced", "box": box(210.0, 218.4)},
                      {"row": "r4", "col": "cg_brut", "status": "traced", "box": box(219.7, 228.7)}]}
    out = structure._propose_spans(st, side, ["pays"])
    assert len(out) == 1 and out[0].startswith("span r4 cg_brut..cg_net centre")
