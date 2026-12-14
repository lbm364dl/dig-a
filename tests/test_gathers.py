"""A printed mark that gathers lines (a brace, a bracket, a rule, or none where a label is set once beside its lines): the lines it
encloses, the column it stands in, the side it opens to, what stands at its point, and marks inside marks. Real rows: tdc-fr-1867-1876-p1
pdf 70 (CAFÉ, TOTAUX, GIROFLE { Clous / Griffes }, CANELLE), fao-crops-1953 pdf 158 (France: '} 330 {'), indisch-verslag-1940 pdf 306
(a producer's name printed once on the first of its year lines, no mark)."""
import csv
import io
import json
from pathlib import Path

import pytest

from diga import across, checks, structure, viewer
from diga.element import Element
from diga.lib import DigaError, Ref
from test_diga import library, run  # noqa: F401  (the fixture)

DATA = Path(__file__).parent / "data" / "gathers"
TDC = "designation,unites,pays,1867,1868,1869,1870,1871,1872,1873,1874,1875,1876,moy_1867_1876,moy_1857_1866,moy_1847_1856"
FAO = "label,kind,period_prewar,prewar,prod_1948_50,prod_1951,prod_1952,kind_fr,label_fr"
IND = "label,year,eur,ov,lab,gq,gv"


def load(ref, name, cols):
    assert run("import", ref, str(DATA / name), "--lines", "--columns", cols, "--method", "typed from the print") == 0
    return Element(Ref.parse(ref))


def by_id(st):
    return {g["id"]: g for g in structure.gathers(st)}


def pts(g):
    return [(p["kind"], p["col"], p.get("value") or p.get("text"), p["level"], p.get("brace")) for p in g["points"]]


def test_tdc_p70_goods_totals_and_kinds_are_recorded_as_printed(library):
    el = load("book/p1/t70", "tdc_p70.lines", TDC)
    st = el.state()
    g = by_id(st)
    assert pts(g["r001..r019"]) == [("cell", "designation", "CAFÉ +", 0, None), ("cell", "unites", "Kilog.", 0, "after")]
    assert g["r001..r019"]["marks"] == [{"kind": "brace", "col": "pays", "opens": "right"}]
    assert pts(g["r020..r021"]) == [("label", "pays", "TOTAUX.", 0, "after")]
    assert st["rows"]["r020"]["designation"] == "" and st["rows"]["r020"]["pays"] == "Quantités"
    assert pts(g["r022..r025"]) == [("label", "designation", "GIROFLE... +", 0, "after")]
    assert pts(g["r022..r023"]) == [("cell", "designation", "Clous.", 1, None), ("cell", "unites", "Idem.", 0, "after")]
    assert g["r022..r023"]["in"] == "r022..r025" and g["r024..r025"]["in"] == "r022..r025" and g["r022..r025"]["in"] is None
    assert pts(g["r026..r029"])[1] == ("cell", "unites", "Idem.", 0, "after")
    assert pts(g["r030..r031"]) == [("label", "pays", "TOTAUX.", 0, "after")]
    v = viewer.structure_view(st)
    assert v["depth"] == {"designation": 2, "unites": 1, "pays": 2}
    assert v["levels"]["r020"] == {"pays": 1} and v["levels"]["r022"] == {"designation": 1}
    assert {s["row"]: s.get("brace") for s in v["spans"] if s["cols"] == ["unites"]}["r026"] == "after"
    assert v["lines"]["r023"]["gathered"] == ["r022..r023", "r022..r025"]
    assert v["braces"] == []


def test_tdc_p70_round_trips_through_show_lines_and_the_structure_file(library, capsys, tmp_path):
    el = load("book/p1/t70", "tdc_p70.lines", TDC)
    capsys.readouterr()
    assert run("show", "book/p1/t70", "--lines") == 0
    text = capsys.readouterr().out
    assert "{total}  | _ | TOTAUX. {gather=2,mark=brace:pays:right} Quantités" in text
    assert "GIROFLE... + {gather=4,mark=brace:designation:right} Clous.{down=2,centre" in text
    f = tmp_path / "again.lines"
    f.write_text(text)
    before = structure.gathers(el.state())
    el2 = load("book/p1/t71", "tdc_p70.lines", TDC)
    assert run("import", "book/p1/t72", str(f), "--lines", "--columns", TDC, "--method", "typed") == 0
    again = structure.gathers(Element(Ref.parse("book/p1/t72")).state())
    strip = lambda gs: [{k: g[k] for k in ("id", "rows", "points", "marks", "in")} for g in gs]
    assert strip(again) == strip(before) == strip(structure.gathers(el2.state()))
    lines = structure.summary_lines(el.state())
    assert "gather r020 through r021 mark brace:pays:right in pays = TOTAUX." in lines
    assert "gather r026 through r029 mark brace:pays:right" in lines


def test_the_tidy_export_and_the_book_names_keep_a_label_held_by_a_mark(library, tmp_path):
    el = load("book/p1/t70", "tdc_p70.lines", TDC)
    out = tmp_path / "t70.csv"
    assert run("export", "book/p1/t70", "--out", str(out)) == 0
    recs = {r["_ref"].rsplit("/", 1)[1]: r for r in csv.DictReader(io.StringIO(out.read_text()))}
    assert recs["r021"]["_labels"] == "pays=TOTAUX." and recs["r023"]["_labels"] == "designation=GIROFLE... +; designation=Clous.; unites=Kilog."
    fj = json.loads(out.with_suffix(".diga.json").read_text()) if out.with_suffix(".diga.json").exists() else None
    if fj:
        assert any(g["id"] == "r020..r021" for g in fj["faithful"]["gathers"])
    names = {x["row"]: x["label"] for x in across.book_lines("book") if x["ref"].endswith("t70")}
    assert names["r020"].startswith("TOTAUX. Quantités") and names["r021"].startswith("TOTAUX. Valeurs")
    assert structure.label_cells(el.state(), "r021")["pays"] == "TOTAUX. Valeurs"


def test_fao_p158_one_figure_for_goat_and_sheep_with_a_brace_on_each_side(library):
    st = load("book/p1/t158", "fao1953_p158_france.lines", FAO).state()
    g = by_id(st)["r002..r003"]
    assert pts(g) == [("cell", "prewar", "330", 0, "both")]
    assert [m["col"] for m in g["marks"]] == ["prewar", "prod_1948_50"]
    assert structure.faithful(st)["spans"][0]["brace"] == "both"


def test_indisch_p306_a_name_set_once_beside_its_lines_with_no_mark(library):
    st = load("book/p1/t306", "indisch_p306.lines", IND).state()
    g = by_id(st)
    assert g["r001..r003"]["marks"] == [] and g["r001..r003"]["printed"] == "none"
    assert pts(g["r004..r006"]) == [("cell", "label", "Simau", 0, None)]


def test_brace_command_records_moves_and_refuses_naming_what_is_missing(library, capsys, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("CANELLE +{down=4,centre} | Idem.{down=4,centre} | Allemagne | 1\n | _ | Chine | 2\n | _ | Autres | 3\n | _ | Inde | 4\n"
                 "TOTAUX.{down=2,centre} | _ | Quantités | 10\n | _ | Valeurs | 20\n")
    assert run("import", "book/p1/t5", str(f), "--lines", "--columns", "designation,unites,pays,y1867", "--method", "typed") == 0
    T = "book/p1/t5"
    capsys.readouterr()
    assert run("brace", T + "/r001", "--through", "r004", "--seen", "x") == 1
    assert "say what is printed" in capsys.readouterr().err
    assert run("brace", T + "/r001", "--through", "r004", "--mark", "brace:nowhere:right", "--seen", "x") == 1
    assert "the column the brace stands in" in capsys.readouterr().err
    assert run("brace", T + "/r001", "--through", "r004", "--mark", "brace:pays:up", "--seen", "x") == 1
    assert "opens to" in capsys.readouterr().err
    assert run("brace", T + "/r001", "--through", "r004", "--mark", "none", "--mark", "brace:pays:right", "--seen", "x") == 1
    assert run("brace", T + "/r001", "--through", "r001", "--mark", "none", "--seen", "x") == 1
    assert run("brace", T + "/r005", "--through", "r006", "--label", "TOTAUX.", "--out-of", "designation", "--seen", "x") == 1
    assert "missing: one of --in (" in capsys.readouterr().err
    assert run("brace", T + "/r005", "--through", "r006", "--out-of", "designation", "--in", "pays", "--mark", "brace:pays:right",
               "--seen", "TOTAUX. in the pays column, a brace to Quantités and Valeurs") == 0
    st = Element(Ref.parse(T)).state()
    assert st["rows"]["r005"]["designation"] == "" and not st["spans"].get("r005")
    assert pts(by_id(st)["r005..r006"]) == [("label", "pays", "TOTAUX.", 0, "after")]
    assert run("brace", T + "/r001", "--through", "r004", "--mark", "brace:pays:right", "--seen", "Idem. {") == 0
    assert by_id(Element(Ref.parse(T)).state())["r001..r004"]["points"][1]["brace"] == "after"
    assert run("brace", T + "/r001", "--through", "r004", "--mark", "none", "--seen", "no brace") == 0
    assert by_id(Element(Ref.parse(T)).state())["r001..r004"]["marks"] == []
    with pytest.raises(DigaError, match="a label needs"):
        structure.parse_structure("gather r005 through r006 in pays", Element(Ref.parse(T)).state())
    assert structure.parse_structure("gather r005 through r006 mark none", Element(Ref.parse(T)).state())["gathers"][0][2] == []
    assert run("brace", T + "/r001", "--clear", "--seen", "x") == 0
    assert by_id(Element(Ref.parse(T)).state())["r001..r004"]["marks"] is None


def test_lines_refuse_what_is_not_a_gather(library, tmp_path):
    bad = {"A {gather=1,nomark} x | 1\nB | 2\n": "2 lines or more",
           "{gather=2} x | 1\nB | 2\n": "says nothing",
           "A {gather=3,nomark} x | 1\nB | 2\n": "runs past",
           "A{down=2,mark=brace:zz:right} | 1\n_ | 2\n": "the column the brace stands in"}
    for k, (text, why) in enumerate(bad.items()):
        f = tmp_path / f"b{k}.lines"
        f.write_text(text)
        with pytest.raises(DigaError, match=why):
            from diga.element import from_lines
            from_lines(text, ["label", "v"])


def test_old_brace_and_span_events_still_replay_as_gathers(library):
    el = load("book/p1/t9", "indisch_p306.lines", IND)
    el._append("brace", "old", row="r001", rows=["r001", "r002", "r003", "r004"], col="label", label="CÉRÉALES", margin=True, seen="old")
    g = by_id(el.state())
    assert pts(g["r001..r004"]) == [("label", None, "CÉRÉALES", 0, None)]
    assert g["r001..r004"]["marks"] == [{"kind": "brace", "col": None, "opens": None}]
    assert g["r001..r003"]["in"] == "r001..r004"
    assert structure.label_cells(el.state(), "r002")["label"] == ""
    el._append("gather", "t", row="r001", rows=["r001", "r002", "r003", "r004", "r005", "r006"], label=None, marks=[], seen="x")
    g = by_id(el.state())
    assert g["r001..r003"]["in"] == "r001..r004" and g["r001..r004"]["in"] == "r001..r006"
    el._append("brace", "old", row="r001", clear=True, seen="old")
    assert "r001..r004" not in by_id(el.state())
    st = el.state()
    assert structure.reach(st)["gathered"]["r002"] == ["r001..r003", "r001..r006"]
    assert checks.brace_cells(st) == []


def test_accepted_tables_list_the_labels_to_look_at_where_they_are_printed(library, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("CANELLE +{down=2,centre} | Idem.{down=2,centre} | Allemagne | 1\n | _ | Chine | 2\n"
                 "TOTAUX.{down=2,centre} | _ | Quantités | 3\n | _ | Valeurs | 20\n"
                 "GIROFLE {gather=2,margin} Clous. | Idem. | Quantités | 4\n_ | _ | Valeurs | 5\n")
    assert run("import", "book/p1/t6", str(f), "--lines", "--columns", "designation,unites,pays,y1867", "--method", "typed") == 0
    T = "book/p1/t6"
    got = structure.labels_to_look_at(Element(Ref.parse(T)).state())
    assert [(x["kind"], x["row"], x["last"], x.get("next")) for x in got] == [("margin", "r005", "r006", None), ("beside", "r003", "r004", "pays")]
    assert run("brace", T + "/r003", "--through", "r004", "--out-of", "designation", "--in", "pays", "--mark", "brace:pays:right", "--seen", "x") == 0
    assert run("brace", T + "/r005", "--through", "r006", "--label", "GIROFLE", "--in", "designation", "--mark", "brace:designation:right",
               "--seen", "x") == 0
    assert structure.labels_to_look_at(Element(Ref.parse(T)).state()) == []


def test_a_total_is_listed_only_where_the_next_printed_column_has_a_sub_label_on_each_of_its_lines(library, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("TOTAUX.{down=2,centre} | _ | Quantités | 3\n | _ | _ | 20\n"
                 "TOTAUX.{down=2,centre} | kg | Quantités | 3\n | _ | Valeurs | 20\n")
    assert run("import", "book/p1/t8", str(f), "--lines", "--columns", "designation,unites,pays,y1867", "--method", "typed") == 0
    assert structure.labels_to_look_at(Element(Ref.parse("book/p1/t8")).state()) == []


P176 = "label,prod_1938,prod_1948_51,prod_1951_52,prod_1952_53,cons_1938,cons_1948_51,cons_1951_52,cons_1952_53,label_fr"


def test_fao_p176_names_printed_over_two_lines_hold_one_line_of_figures(library, capsys):
    el = load("book/p1/t176", "fao1953_p176_asia.lines", P176)
    T = "book/p1/t176"
    capsys.readouterr()
    assert run("wrap", T + "/r005", "--through", "r006", "--reads", "part", "--seen", "China / 22 provinces and Taiwan set in") == 0
    assert "recorded as a heading" in capsys.readouterr().out
    assert run("wrap", T + "/r008", "--through", "r009", "--reads", "continues", "--seen", "United Kingdom / dependent territories") == 0
    assert run("wrap", T + "/r002", "--through", "r003", "--seen", "Associated States … / Viet-Nam set in") == 0
    assert run("wrap", T + "/r006", "--through", "r007", "--seen", "x") == 1
    assert "holds one line of figures" in capsys.readouterr().err
    st = el.state()
    w = {x["row"]: x for x in structure.wraps(st)}
    assert w["r005"]["figures"] == "r006" and w["r005"]["reads"] == "part" and w["r002"]["reads"] is None
    R = structure.reach(st)
    assert "r005" not in R["heads"] and "r002" not in R["heads"]
    assert structure.placed(st)["r006"]["wrap"] == {"rows": ["r005", "r006"], "figures": "r006", "reads": "part"}
    names = {x["row"]: x for x in across.book_lines("book") if x["ref"].endswith("t176")}
    assert names["r006"]["label"].startswith("China / 22 provinces and Taiwan")
    assert names["r009"]["label"].startswith("United Kingdom dependent territories")
    assert names["r007"]["head"] == names["r004"]["head"]
    assert "r005" not in names and "r008" not in names
    assert names["r003"]["label"].startswith("Associated States of Cambodia, Laos, Viet-Nam / Viet-Nam")
    assert "wrap r005 through r006 part" in structure.summary_lines(st)
    assert structure.parse_structure("wrap r005 through r006 part", st)["wraps"] == [("r005", "r006", "part")]
    assert structure.wrap_text(["Associated States of Cam-", "bodia, Laos"], "continues") == "Associated States of Cambodia, Laos"
    assert structure.wrap_text(["Viet-", "Nam"], "continues") == "Viet- Nam"
    assert viewer.structure_view(st)["lines"]["r009"]["wrap"]["reads"] == "continues"
    assert run("wrap", T + "/r005", "--clear", "--seen", "x") == 0
    assert "r005" not in {x["row"] for x in structure.wraps(el.state())}

def test_a_name_line_recorded_as_a_heading_names_nothing_below_it(library, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("{item} China | _\n22 provinces and Taiwan | 4.2\nIndia | 0.6\n")
    assert run("import", "book/p1/t3", str(f), "--lines", "--columns", "label,v", "--method", "typed") == 0
    assert run("wrap", "book/p1/t3/r001", "--through", "r002", "--seen", "China / 22 provinces and Taiwan") == 0
    names = {x["row"]: x for x in across.book_lines("book") if x["ref"].endswith("t3")}
    assert names["r003"]["head"] == "" and names["r002"]["label"] == "China / 22 provinces and Taiwan"


def test_a_total_moved_out_of_the_goods_column_keeps_its_role_and_its_sums(library, capsys, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("CANELLE +{down=4,centre} | Idem.{down=4,centre} | Allemagne | 69,119 | 67,686\n | _ | Angleterre | 55,280 | 41,619\n"
                 " | _ | Chine | 23,630 | 14,174\n | _ | Autres pays | 24,933 | 33,063\n"
                 "TOTAUX.{down=2,centre} | _ | Quantités | 172,962 | 156,542\n | _ | Valeurs | 618,428 | 469,626\n")
    assert run("import", "book/p1/t70", str(f), "--lines", "--columns", "designation,unites,pays,y1867,y1868", "--method", "typed") == 0
    el = Element(Ref.parse("book/p1/t70"))
    st = el.state()
    assert not st["roles"] and structure.roles(st)["r005"]["role"] == "total"
    rels = lambda st: [(r["axis"], r["total"], r["members"], r["of"], r["matches"], r["comparable"], r["bad"]) for r in checks.table_sums(st)]
    before = (structure.roles(st), rels(st))
    assert run("check", "book/p1/t70") == 0
    doubts = sorted((i.get("row"), i.get("found_by")) for i in el.state()["issues"].values() if i.get("open"))
    assert run("brace", "book/p1/t70/r005", "--through", "r006", "--out-of", "designation", "--in", "pays", "--mark", "brace:pays:right",
               "--seen", "TOTAUX. in the pays column") == 0
    st = el.state()
    assert st["rows"]["r005"]["designation"] == "" and structure.roles(st) == before[0]
    assert rels(st) == before[1]
    assert run("check", "book/p1/t70") == 0
    assert sorted((i.get("row"), i.get("found_by")) for i in el.state()["issues"].values() if i.get("open")) == doubts
    from diga import aligned
    assert aligned._believed({"axis": "rows", "total": "r005", "matches": 1}, st)
    assert not aligned._believed({"axis": "rows", "total": "r006", "matches": 1}, st)
    assert run("brace", "book/p1/t70/r001", "--through", "r002", "--label", "TOTAUX", "--margin", "--seen", "x") == 0
    assert structure.roles(el.state())["r001"]["role"] == "data"


def test_the_gathers_refresh_is_listed_only_where_the_book_turns_it_on(monkeypatch):
    from diga import harness, refresh
    monkeypatch.setattr(harness, "load", lambda slug: {"unit": []})
    assert not refresh.gathers_on("tdc")
    monkeypatch.setattr(harness, "load", lambda slug: {"refresh": {"gathers": True}})
    assert refresh.gathers_on("tdc")
    assert "gathers" not in harness.CATCH_UP
