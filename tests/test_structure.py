"""The faithful layer: printed header, row roles, spans (docs/faithful.md)."""
import csv
import json

import pymupdf
import pytest

from diga import checks, cli, lib, structure, viewer
from diga.element import Element, from_lines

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
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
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
    f.write_text(text, encoding="utf-8")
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
    with pytest.raises(lib.DigaError, match="counts as N"):
        from_lines("A | 5{span=2} | 1 | 2\n", COLS.split(","))
    with pytest.raises(lib.DigaError, match="header"):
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
    f.write_text("label,a,b\nRussia,,\nItaly,1,2\n", encoding="utf-8")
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


def test_a_table_typed_again_keeps_the_braces_and_roles_that_still_fit_it(library, capsys):
    # c048 (TDC pdf 42): a second import of the same table, adopted fresh, dropped the 17 braces recorded on the first one,
    # unsaid; pin then found no goods name and boxed them over the country column. Now what still fits is kept, the rest named.
    el = typed(library, "Soies | Kilog. | 5 | 1\n_ | _ | 3 | 2\n_ | _ | 4 | 2\nTOTAUX | _ | 12 | 5\n", "t9")
    assert run("span", "book/p1/t9/r001/label", "--down", "r003", "--seen", "Soies braced over three lines") == 0
    assert run("span", "book/p1/t9/r001/cg_brut", "--down", "r003", "--seen", "Kilog. braced over three lines") == 0
    assert run("role", "book/p1/t9/r004", "--as", "total") == 0
    f = library / "t9b.txt"         # the same lines typed again, with other figures and no marks of structure
    f.write_text("Soies | Kilog. | 6 | 1\n_ | _ | 3 | 2\n_ | 9 | 4 | 2\nTOTAUX | _ | 13 | 5\n", encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", COLS, "--method", "typed") == 0
    capsys.readouterr()
    assert run("adopt", "book/p1/t9", "latest", "--reason", "typed again", "--fresh") == 0
    out = capsys.readouterr().out
    st = el.state()
    assert [s["anchor"] for s in st["spans"]["r001"]] == ["label"]          # the label's brace still fits: kept
    assert st["spans"]["r001"][0]["down"] == ["r002", "r003"]
    assert st["roles"]["r004"]["role"] == "total"
    assert "kept, as it still fits the new table: 1 spans, 1 line roles" in out
    assert "    the span on r001 over label down to r003" in out and "    the role total of r004" in out
    assert "the span on r001 over cg_brut down to r003: the new table has a value in a cell it covers" in out
    ev = [e for e in el.events() if e["event"] == "adopt"][-1]
    assert ev["carry"] is False and len(ev["kept_structure"]["spans"]) == 1 and len(ev["dropped_structure"]) == 1


def test_a_table_typed_again_with_roles_of_its_own_keeps_no_old_role_of_that_kind(library, capsys):
    # judge 9eca on c048 (mappas-brasil-1841-42 pdf 87): the unit had put `subtotal` on a group's last line, then typed the table
    # again with each group total on a line of its own, marked subtotal. The old line kept its label and is a data line now:
    # its old role must not come back, and the adopt says why. A kind the new table does not mark is still kept.
    el = typed(library, "Sarda | 2 | _ | 1\nNapolitana | 1 | _ | 235\nTodas | 3 | _ | 236\n", "t11")
    assert run("role", "book/p1/t11/r002", "--as", "subtotal") == 0
    assert run("role", "book/p1/t11/r003", "--as", "total") == 0
    f = library / "t11b.txt"
    f.write_text("Sarda | 2 | _ | 1\nNapolitana | 1 | _ | 235\n{subtotal} _ | 3 | _ | 236\nTodas | 3 | _ | 236\n", encoding="utf-8")
    assert run("import", "book/p1/t11", str(f), "--lines", "--columns", COLS, "--method", "typed") == 0
    capsys.readouterr()
    assert run("adopt", "book/p1/t11", "latest", "--reason", "group totals on their own lines", "--fresh") == 0
    out = capsys.readouterr().out
    st = el.state()
    assert "r002" not in st["roles"] and st["roles"]["r003"]["role"] == "subtotal" and st["roles"]["r004"]["role"] == "total"
    assert "the role subtotal of r002: the new table marks its own subtotal lines" in out
    assert "    the role total of r004" in out               # each kept item is named, to be checked on the print
    from diga.element import dropped_unsaid
    assert dropped_unsaid(el, st) == {}


def test_a_fresh_adopt_recorded_before_kept_structure_existed_replays_as_it_did(library):
    # history is not rewritten: an adopt event with no kept_structure (made before c048) drops the old base's spans as it did
    el = typed(library, "Soies | 5 | _ | 1\n_ | 3 | _ | 2\n", "t10")
    assert run("span", "book/p1/t10/r001/label", "--down", "r002", "--seen", "x") == 0
    rows = [{"id": f"r00{i + 1}", "cells": dict(zip(COLS.split(","), r))} for i, r in enumerate([["Soies", "5", "", "1"], ["", "3", "", "2"]])]
    rd = el.add_reading("table", [{"id": c, "name": c} for c in COLS.split(",")], rows, {"reader": "import"}, "test")
    el._append("adopt", "test", reading=rd["id"], reason="old", replaces=el.state()["base"], carry=False, issues_follow=True)
    assert el.state()["spans"] == {}
    # the refresh list names what that adopt dropped and still fits, with the --seen of its first recording
    from diga import refresh
    from diga.element import dropped_unsaid
    lost = dropped_unsaid(el, el.state())
    assert [(s["row"], s["cols"], s["down"], s["seen"]) for s in lost["spans"]] == [("r001", ["label"], ["r002"], "x")]
    assert refresh.ITEM_SINCE["structure"] == 29 <= refresh.CHECKLIST
    assert run("span", "book/p1/t10/r001/label", "--down", "r002", "--seen", "x") == 0       # recorded again: nothing left to list
    assert dropped_unsaid(el, el.state()) == {}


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
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    gb = next(r for r in rows if r["label"] == "Grande-Bretagne")
    assert gb["cg_brut"] == "50" and gb["cg_net"] == "" and gb["_spans"] == "cg_brut..cg_net centre @cg_brut"
    assert next(r for r in rows if r["label"] == "Total")["_role"] == "total"
    side = json.loads(open(str(out) + ".diga.json", encoding="utf-8").read())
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
    assert open(out, encoding="utf-8").readline().strip() == "_ref,label,cg_brut,cg_net,cg_val"


def test_viewer_api_carries_the_structure(library):
    typed(library)
    v = viewer.element_view("book/p1/t1")
    s = v["structure"]
    assert s["recorded"] and s["header_depth"] == 3 and s["roles"]["r005"] == {"role": "total", "wide": False, "recorded": True}
    assert s["spans"][0] == {"row": "r002", "cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "value": "50", "align": "centre"}
    assert s["roles"]["r006"]["recorded"] is False


def test_propose_then_apply(library, tmp_path, capsys):
    f = tmp_path / "p.txt"
    f.write_text("1. Volksscholen | 5 | 6 | 1\nB | 1 | 2 | 3\n", encoding="utf-8")
    assert run("import", "book/p1/t12", str(f), "--lines", "--columns", "label,tons_british,tons_imported,value_total", "--method", "typed") == 0
    el = Element(lib.Ref.parse("book/p1/t12"))
    run("drop", "book/p1/t12/r002", "--reason", "x", "--seen", "x")
    capsys.readouterr()
    run("structure", "book/p1/t12", "--propose")
    out = capsys.readouterr().out
    assert "^1 tons = tons_british..tons_imported" in out and "^2 british = tons_british" in out and "^1-2 value_total = value_total" in out
    g = tmp_path / "s.txt"
    g.write_text("^1 Tons (000 omitted) = tons_british..tons_imported\n^2 British = tons_british\n^2 Imported = tons_imported\n"
                 "^1-2 Value = value_total\nrole r001 data  # a comment\n", encoding="utf-8")
    assert run("structure", "book/p1/t12", "--apply", str(g)) == 1          # --seen is needed
    assert run("structure", "book/p1/t12", "--apply", str(g), "--seen", "the head") == 0
    st = el.state()
    assert len(st["header"]) == 4 and st["roles"]["r001"]["role"] == "data"
    bad = tmp_path / "bad.txt"
    bad.write_text("^1 X = nothere\nrole r001 total\n", encoding="utf-8")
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
    # R1: only where the figure is centred on a printed rule (side["rules_x"] from the scan); none found, nothing proposed
    assert structure._propose_spans(st, side, ["pays"]) == []
    side["rules_x"] = [224.0]          # the rule between au brut and au net, broken where 50 is printed across it
    out = structure._propose_spans(st, side, ["pays"])
    assert len(out) == 1 and out[0].startswith("span r4 cg_brut..cg_net centre")
    # a rule between two groups of the head (QUANTITÉS | VALEURS) is never crossed by a span
    head = [{"text": "QUANTITÉS", "cols": ["cg_brut", "cg_net"], "levels": [1, 1]}, {"text": "VALEURS", "cols": ["cg_val"], "levels": [1, 1]}]
    st["rows"]["r4"].update(cg_brut="", cg_net="50")
    side["cells"][3].update(col="cg_net", box=box(232.0, 248.0))
    side["rules_x"] = [240.0]
    side["cells"] += [{"row": r, "col": "cg_net", "status": "traced", "box": box(225.0, 238.0)} for r in ("r1", "r2", "r3")]
    assert structure._propose_spans(st, side, ["pays"], head) == []


def test_propose_roles_items_after_a_key_and_totals_from_the_arithmetic():
    """R1: '(1) 038 — …' is an item heading; a line that adds the lines above is a total, or a subtotal when a later total adds it
    (Mulhall 'Europe'); a total that prints no label is found too."""
    assert structure.ITEM_HEAD.match("(1) 038 — BORATE") and structure.ITEM_HEAD.match("441 bis. Foo") and not structure.ITEM_HEAD.match("EUROPE")
    cols = [{"id": c} for c in ("label", "a", "b")]
    rows = {"r001": {"label": "France", "a": "1", "b": "2"}, "r002": {"label": "Spain", "a": "3", "b": "4"},
            "r003": {"label": "Europe", "a": "4", "b": "6"}, "r004": {"label": "Peru", "a": "5", "b": "7"},
            "r005": {"label": "Chile", "a": "6", "b": "8"}, "r006": {"label": "America", "a": "11", "b": "15"},
            "r007": {"label": "", "a": "15", "b": "21"}}
    got = structure._arith_totals({"columns": cols, "rows": rows, "roles": {}, "spans": {}})
    assert got["r003"][0] == "subtotal" and got["r006"][0] == "subtotal" and got["r007"][0] == "total"



# ---- spans DOWN rows (a brace, a figure printed once for several lines): Mulhall, Indisch ---------------------------------

BRACE_COLS = "label,a,b,total"
BRACE = """England | 5 | 3 | 8
Wales | 1 | 1 | 2
Ireland | 2 | 7{down=2} | 10{down=2}
Scotland | 1 | _ | _
France | 4 | 4 | 8
{total} Total | 13 | 15 | 28
"""


def braced(library, text=BRACE, name="t9"):
    f = library / f"{name}.txt"
    f.write_text(text, encoding="utf-8")
    assert run("import", f"book/p1/{name}", str(f), "--lines", "--columns", BRACE_COLS, "--method", "typed") == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def test_a_span_down_rows_is_typed_kept_and_round_trips(library, capsys):
    el = braced(library)
    st = el.state()
    assert st["spans"]["r003"] == [{"cols": ["b"], "anchor": "b", "align": None, "from": "reading", "down": ["r004"]},
                                   {"cols": ["total"], "anchor": "total", "align": None, "from": "reading", "down": ["r004"]}]
    assert structure.covered(st)[("r004", "b")]["anchor"] == "b"
    capsys.readouterr()
    run("show", "book/p1/t9", "--lines")
    out = capsys.readouterr().out
    assert "Ireland | 2 | 7{down=2} | 10{down=2}" in out and "Scotland | 1 | _ | _" in out
    # the lines below must leave the covered cell blank, and the span must not run past the table
    with pytest.raises(lib.DigaError, match="write _"):
        from_lines("A | 1 | 2{down=2} | 3\nB | 1 | 4 | 5\n", BRACE_COLS.split(","))
    with pytest.raises(lib.DigaError, match="runs past"):
        from_lines("A | 1 | 2{down=3} | 3\nB | 1 | _ | 5\n", BRACE_COLS.split(","))
    # both ways at once: across two columns and down two lines
    cols, rows, _ = from_lines("A | 4{span=2,down=2,centre} | 3\nB | _ | _ | 5\n", BRACE_COLS.split(","))
    assert rows[0]["spans"] == [{"cols": ["a", "b"], "anchor": "a", "align": "centre", "down": ["r002"]}]


def test_a_span_down_rows_by_command_file_and_its_covered_cells(library, capsys, tmp_path):
    el = typed(library, "A | 1 | 2 | 3\nB | 4 | _ | 6\nC | 7 | 8 | 9\n", name="t8")
    assert run("span", "book/p1/t8/r001/cg_net", "--down", "r002", "--seen", "2 braced over A and B") == 0
    st = el.state()
    assert st["spans"]["r001"][0]["down"] == ["r002"]
    with pytest.raises(lib.DigaError, match="printed once on r001"):
        el.correct("r002", "cg_net", "5", "test", "x", "5")
    # the span cannot take a line whose cell holds a value
    assert run("span", "book/p1/t8/r002/cg_brut", "--down", "r003", "--seen", "x") == 1
    # clearing from the covered cell finds the span on its first line
    assert run("span", "book/p1/t8/r002/cg_net", "--clear", "--seen", "no brace") == 0
    assert not el.state()["spans"]
    f = tmp_path / "s.txt"
    f.write_text("span r001 cg_net through r002\n", encoding="utf-8")
    assert run("structure", "book/p1/t8", "--apply", str(f), "--seen", "brace") == 0
    capsys.readouterr()
    run("structure", "book/p1/t8")
    assert "span r001 cg_net through r002" in capsys.readouterr().out
    # dropping a covered line shortens the span; show prints ^ under the held value
    capsys.readouterr()
    run("show", "book/p1/t8")
    assert "^" in capsys.readouterr().out
    assert run("drop", "book/p1/t8/r002", "--reason", "test", "--seen", "x") == 0
    assert el.state()["spans"]["r001"][0]["down"] == []


def test_check_sum_compares_a_braced_figure_with_its_lines_together(library):
    el = braced(library)
    rel = [r for r in checks.table_sums(el.state()) if r["axis"] == "columns" and r["total"] == "total"][0]
    # Ireland alone (2 + 7 against 10) and Scotland alone (1 + blank) would both fail; printed once for both lines, 2 + 1 + 7 = 10 closes
    assert rel["bad"] == []
    assert "printed once for r003..r004: compared with those lines together, closes" in "\n".join(checks.span_reading_text(rel))
    # one that does not add up fails once, on its first line, saying over which lines
    el2 = braced(library, BRACE.replace("10{down=2}", "11{down=2}"), name="t10")
    rel2 = [r for r in checks.table_sums(el2.state()) if r["axis"] == "columns" and r["total"] == "total"][0]
    assert [(b["row"], b["over"]) for b in rel2["bad"]] == [("r003", ["r003", "r004"])]
    # down the rows the braced value counts once: Total b = 3 + 1 + 7 + 4 = 15
    down = [r for r in checks.table_sums(el.state()) if r["axis"] == "rows"]
    assert down and not any(b["col"] == "b" for r in down for b in r["bad"])
    assert "counted once down the rows" in "\n".join(t for r in down for t in checks.span_reading_text(r))


def test_export_and_viewer_carry_a_span_down_rows(library, tmp_path):
    el = braced(library)
    out = tmp_path / "x.csv"
    assert run("export", "book/p1/t9", "--out", str(out)) == 0
    f = json.loads((tmp_path / "x.csv.diga.json").read_text(encoding="utf-8"))["faithful"]
    sp = f["spans"][0]
    assert sp["rows"] == ["r003", "r004"] and sp["cols"] == ["b"]
    row4 = next(r for r in f["rows"] if r["id"] == "r004")
    assert {"cols": ["b"], "under": "r003"} in row4["cells"]
    lines = list(csv.reader(out.read_text(encoding="utf-8").splitlines()))
    assert "rows r003..r004" in lines[3][-1] and "b under r003" in lines[4][-1]
    v = viewer.structure_view(el.state())
    assert v["spans"][0]["rows"] == ["r003", "r004"]


def test_shape_does_not_judge_a_recorded_total_with_its_items():
    """French c116, c117: a total line prints more figures than its items; with the role recorded, check:shape leaves it alone."""
    cols = [{"id": c} for c in ("label", "a", "b", "c", "d")]
    rows = {f"r{i:03d}": {"label": f"x{i}", "a": "1", "b": "2", "c": "", "d": ""} for i in range(1, 8)}
    rows["r008"] = {"label": "", "a": "7", "b": "14", "c": "3", "d": ""}
    st = {"columns": cols, "rows": rows, "roles": {}, "spans": {}}
    assert [x["row"] for x in checks.shape_odd(st)] == ["r008"]
    st["roles"] = {"r008": {"role": "total"}}
    assert checks.shape_odd(st) == []


def test_sums_keep_side_by_side_lists_apart_and_leave_rates_out():
    """Mulhall c048, c050: two lists printed side by side are summed each on its own (the first list's Total is not the second
    list's line), and a 'per head' or rate column does not add."""
    cols = [{"id": c, "name": n} for c, n in (("label", "label"), ("tons", "Tons"), ("value", "£"), ("sundries", "Sundries"), ("value_2", "£"))]
    rows = {"r001": {"label": "Wheat", "tons": "3", "value": "30", "sundries": "Wine", "value_2": "44"},
            "r002": {"label": "Barley", "tons": "1", "value": "10", "sundries": "Dairy", "value_2": "9"},
            "r003": {"label": "Oats", "tons": "2", "value": "20", "sundries": "Meat", "value_2": "26"},
            "r004": {"label": "Rye", "tons": "4", "value": "40", "sundries": "Hides", "value_2": "4"},
            "r005": {"label": "All grain", "tons": "10", "value": "100", "sundries": "Sundries", "value_2": "83"}}
    st = {"columns": cols, "rows": rows, "roles": {"r005": {"role": "total"}}, "spans": {}}
    rels = [r for r in checks.table_sums(st) if r["axis"] == "rows"]
    assert {r.get("list") for r in rels} == {1} and all(r["bad"] == [] for r in rels)      # one figure column alone proves no sum
    cols2 = [{"id": "label"}, {"id": "a", "name": "Wheat"}, {"id": "b", "name": "Shillings per Inhabitant"}]
    rows2 = {f"r{i:03d}": {"label": f"x{i}", "a": str(i), "b": str(10 * i)} for i in range(1, 5)}
    rows2["r005"] = {"label": "Total", "a": "10", "b": "25"}
    st2 = {"columns": cols2, "rows": rows2, "roles": {}, "spans": {}}
    assert not any(b["col"] == "b" for r in checks.table_sums(st2) for b in r["bad"])


def test_a_span_over_all_members_equals_the_total_and_one_not_counted_closes():
    """Indisch VIII-7-c: int_tot = int_inv + int_loans with int_inv..int_loans printed once: the total is that value. c085: a value
    centred over a count and an average column, left out of the line, lets the other members close."""
    cols = [{"id": c} for c in ("label", "inv", "loans", "tot")]
    rows = {f"r{i:03d}": {"label": f"y{i}", "inv": str(i), "loans": str(2 * i), "tot": str(3 * i)} for i in range(1, 6)}
    rows["r006"] = {"label": "y6", "inv": "50", "loans": "", "tot": "50"}
    st = {"columns": cols, "rows": rows, "roles": {}, "spans": {"r006": [{"cols": ["inv", "loans"], "anchor": "inv", "align": "centre"}]}}
    rel = next(r for r in checks.table_sums(st) if r["axis"] == "columns")
    assert rel["bad"] == [] and "closes counting it once" in "\n".join(checks.span_reading_text(rel))
    cols2 = [{"id": c} for c in ("label", "a", "b", "avg", "tot")]
    rows2 = {f"r{i:03d}": {"label": f"y{i}", "a": str(i), "b": str(2 * i), "avg": "7", "tot": str(3 * i)} for i in range(1, 6)}
    rows2["r006"] = {"label": "y6", "a": "", "b": "4", "avg": "", "tot": "4"}
    rows2["r006"]["a"] = "9"
    st2 = {"columns": cols2, "rows": rows2, "roles": {}, "spans": {"r006": [{"cols": ["a", "avg"], "anchor": "a", "align": "centre"}]}}
    rels = [r for r in checks.table_sums(st2) if r["axis"] == "columns" and r["total"] == "tot"]
    assert rels and rels[0]["bad"] == []


# ---- project step 14: import --lines -----------------------------------------------------------------------------------

def test_import_lines_brackets_one_value_column_and_a_label_brace():
    from diga.element import from_lines
    from diga import checks
    ex = {}
    cols, rows, _ = from_lines("Java | 95[(39)] | 7[2)]\n", ["region", "a", "b"], ex)
    assert rows[0]["cells"]["a"] == "95" and ex["keys"]["r001"]["a"] == "(39)"          # default: a key set aside
    ex = {}
    cols, rows, _ = from_lines("Java | 95[(39)] | 7[2)]\n", ["region", "a", "b"], ex, brackets="value")
    assert rows[0]["cells"]["a"] == "95[(39)]" and ex["keys"]["r001"] == {"b": "2)"}    # the count stays, the footnote key goes
    assert checks.number("95[(39)]") == 95
    cols, rows, _ = from_lines("Java | 1 446\nMadoera 2 310\n", ["region", "a"], {})
    assert [r["cells"]["a"] for r in rows] == ["1 446", "2 310"]                       # one value column: not split on spaces
    cols, rows, _ = from_lines("Producer A{down=2} | 1 | 2\n_ | 3 | 4\nB | 5 | 6\n", ["who", "x", "y"], {})
    assert rows[0]["cells"]["who"] == "Producer A" and rows[1]["cells"]["who"] == ""
    sp = rows[0]["spans"][0]
    assert sp["cols"] == ["who"] and sp["anchor"] == "who" and sp["down"] == ["r002"]


def test_a_label_brace_round_trips_through_show_lines(library, tmp_path, capsys):
    f = tmp_path / "b.txt"
    f.write_text("Producer A{down=2} | 1 | 2\n | 3 | 4\nB | 5 | 6\n", encoding="utf-8")
    assert run("import", "book/p1/br", str(f), "--lines", "--columns", "who,x,y", "--method", "typed") == 0
    capsys.readouterr()
    run("show", "book/p1/br", "--lines")
    out = capsys.readouterr().out
    assert "Producer A{down=2} | 1 | 2" in out


def test_render_tolerates_a_row_role_outside_role_tag():
    """A figure element's call-out rows carry role 'label' (docs/faithful.md), which ROLE_TAG does not define; render
    must still print them rather than raise KeyError (anuario-es-1943 c013)."""
    st = {"columns": [{"id": "label"}], "rows": ["r001"], "roles": {"r001": {"role": "label"}}}
    lines = structure.render(st, {"r001": {"label": "Fig. 1"}})
    assert any("Fig. 1" in l for l in lines)


def test_a_head_of_three_lines_with_a_group_row_is_read_whole(tmp_path, monkeypatch):
    """Anuario 1908 p2 (OCR words from the cache, simplified): the head has a group row (SECANO / REGADIO over two columns each), the column
    names (REGIONES PROVINCIAS | Superficie sembrada | Produccion total ...) and the units. read_head took `REGIONES PROVINCIAS` (label + province
    column, side by side on the line of the names) for a title running into the figures and stopped after the units line; and the group row
    stands 3.2 lines above the names, further than the 2.6 a head line may be."""
    import pymupdf
    from diga import cli, lib, pin, words
    from diga.element import Element
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    rows = [("Central", "Madrid", 84000, 927280, 2850, 57862), ("Central", "Toledo", 198880, 1354380, 1400, 22400), ("Central", "Cuenca", 129500, 963300, 1, 2),
            ("Central", "Soria", 81600, 718080, 3500, 59500), ("Norte", "Leon", 5036, 64468, 1130, 21464), ("Norte", "Zamora", 1070, 18190, 3, 4)]
    f = tmp_path / "t.csv"
    f.write_text("label,prov,sa,pa,sb,pb\n" + "\n".join(",".join(str(x) for x in r) for r in rows) + "\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    T = lambda t, x0, y0, x1, y1: {"text": t, "box": [x0, y0, x1, y1], "conf": 0.97}
    toks = [T("SECANO", 288, 150, 356, 157), T("REGADIO", 461, 150, 539, 156),
            T("REGIONES", 82, 183, 138, 194), T("PROVINCIAS", 154, 182, 224, 193), T("Superficie", 253, 178, 302, 184), T("sembrada.", 245, 189, 314, 195),
            T("Produccion", 342, 177, 376, 183), T("total.", 355, 188, 379, 194), T("Superficie", 430, 177, 479, 184), T("sembrada.", 420, 188, 491, 194),
            T("Produccion", 513, 176, 573, 182), T("total.", 530, 187, 556, 193),
            T("Hectareas", 251, 213, 306, 218), T("Qts.metricos.", 323, 211, 408, 217), T("Hectareas.", 425, 211, 486, 216), T("Qts.metricos.", 499, 210, 589, 216)]
    for i, (lab, prov, a, b, c, d) in enumerate(rows):
        y = 241.0 + 10.9 * i
        toks += [T(lab, 80, y - 4, 130, y + 4), T(prov, 152, y - 4, 200, y + 4)]
        for v, (x0, x1) in zip((a, b, c, d), ((273, 314), (354, 402), (455, 490), (542, 589))):
            s = f"{v:,}".replace(",", ".")
            toks.append(T(s, x0, y - 4, x1, y + 4))
    monkeypatch.setattr(words, "tokens", lambda slug, page: toks if page == 1 else [])
    el = Element(lib.Ref.parse("book/p1/t"))
    head = pin.read_head(el, el.state())
    assert head["lines"] == 3, head
    texts = {c["text"]: c["cols"] for c in head["cells"]}
    sec = next(cols for t, cols in texts.items() if t.startswith("SECANO"))
    reg = next(cols for t, cols in texts.items() if t.startswith("REGADIO"))
    assert {"sa", "pa"} <= set(sec) and not {"sb", "pb"} & set(sec), texts        # the group covers its two columns, not the other group's
    assert {"sb", "pb"} <= set(reg) and not {"sa", "pa"} & set(reg), texts
