"""A label's printed indent (indent.py) and the lines a heading stands over (structure.reach), on rows cut from real pages:
fao-crops-1953 pdf 176 (Asia and Africa blocks of Table 81), indisch-verslag-1940 pdf 137 t66 (school headings nested three deep,
set out from their lines), fao-crops-1949 pdf 72 (Europe: Czechoslovakia and Hungary over 'Grown alone' and 'With other crops')."""
import json
from pathlib import Path

import pytest

from diga import checks, indent, structure

DATA = Path(__file__).parent / "data" / "indent"


def table(name, tmp_path, pinned=True):
    d = json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
    st = {"kind": "table", "columns": d["columns"], "rows": d["rows"], "roles": d["roles"], "header": [], "spans": {}, "braces": {},
          "indents": {}, "reaches": {}}
    if pinned:
        p = tmp_path / f"{name}.pin.json"
        p.write_text(json.dumps({"version": 1, "cells": d["pin_cells"]}), encoding="utf-8")
        st["pin_at"] = {"path": str(p), "changes": "a", "hand": d["hand"]}
    return st


def level(st, col="label"):
    return {r: v["level"] for r, v in (indent.printed(st)[col].get("rows") or {}).items()}


# ---- A: the printed indent --------------------------------------------------------------------------------------------------------

def test_the_print_sets_countries_flush_and_only_a_second_line_in(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    lv = level(st)
    assert lv["r003"] == lv["r007"] == 1                                  # Viet-Nam; 22 provinces and Taiwan
    assert lv["r026"] == lv["r027"] == lv["r028"] == 1                    # Algeria, Morocco, Tunisia under French North Africa
    assert all(lv[r] == 0 for r in ("r002", "r004", "r005", "r006", "r008", "r011", "r018", "r024", "r025", "r030"))
    assert "r029" not in lv                                               # •Réunion: the bullet hangs out, the name starts after it
    assert lv["r001"] == lv["r023"] == -1                                 # ASIA, AFRICA set out
    assert lv["r022"] == lv["r033"] == 2                                  # Total, set in further
    assert indent.printed(st)["label"]["flush"][1] > 0.005                # the scan leans: flush names start at 52 in Asia, 55 in Africa


def test_a_label_whose_box_holds_only_its_second_line_has_no_indent(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    assert "r020" not in level(st)                                        # 'United Kingdom dependent territories': the box is on 'dependent'


def test_the_second_language_column_has_its_own_flush_edge_and_agrees(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    en, fr = level(st, "label"), level(st, "label_fr")
    both = set(en) & set(fr)
    assert len(both) >= 20 and all(en[r] == fr[r] for r in both)


def test_a_hand_box_does_not_stand_for_where_the_ink_starts(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    assert st["pin_at"]["hand"]["r003|label"][0] < 54                     # the agent's box for Viet-Nam starts with the flush names
    assert level(st)["r003"] == 1


def test_no_pin_no_indent(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path, pinned=False)
    assert indent.printed(st) == {} and structure.levels(st) == {}


def test_a_pin_made_before_a_line_was_dropped_says_nothing(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    st["pin_at"]["changes"] = "ad"
    assert indent.printed(st) == {}
    st = table("fao1953_p176_asia_africa", tmp_path)
    st["pin_at"]["changes"] = "acc"
    assert level(st)["r003"] == 1


def test_centred_labels_say_no_indent():
    pts = [{"row": f"r{k:03d}", "x": 500 - w / 2, "x1": 500 + w / 2, "y": 100 + 10 * k, "h": 6.0, "box": [], "how": "token"}
           for k, w in enumerate([40, 120, 60, 90, 30, 150, 70])]
    assert "centred" in indent.column(pts)["none"]


def test_a_recorded_indent_stands_where_no_box_says(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    st["indents"] = {"r020": {"label": {"level": 0, "by": "agent", "seen": "flush with Turkey"}}}
    lv = structure.levels(st)
    assert lv["r020"]["how"] == "recorded" and lv["r020"]["level"] == 0 and lv["r003"]["how"] == "printed"


# ---- B: the lines a heading stands over ---------------------------------------------------------------------------------------------

def test_a_heading_stands_over_the_lines_the_print_sets_in_under_it(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    got = structure.reach(st)
    assert got["heads"]["r002"] == {"rows": ["r003"], "how": "printed"}
    assert got["heads"]["r006"] == {"rows": ["r007"], "how": "printed"}
    assert "r025" not in got["heads"]          # French North Africa over Algeria, Morocco, Tunisia, then •Réunion, unmeasured: end unknown
    assert got["under"]["r008"] == "r001" and got["under"]["r004"] == "r001"       # India, Burma: Asia's, not the Associated States' or China's
    assert got["under"]["r022"] == "r001" and got["under"]["r033"] == "r023"


def test_with_nothing_known_a_heading_reaches_the_next_one_and_says_so(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path, pinned=False)
    got = structure.reach(st)
    assert got["heads"]["r002"] == {"rows": ["r003", "r004", "r005"], "how": "assumed"}
    assert got["heads"]["r006"]["rows"][:2] == ["r007", "r008"] and got["heads"]["r006"]["how"] == "assumed"
    assert "r025" not in got["heads"]


def test_a_recorded_reach_outweighs_the_print(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    st["reaches"] = {"r006": {"rows": [], "by": "agent", "seen": "China is the name; 22 provinces and Taiwan its second line"}}
    got = structure.reach(st)
    assert got["heads"]["r006"]["how"] == "recorded" and got["under"]["r007"] == "r001"


def test_headings_nested_three_deep_set_out_from_their_lines(tmp_path):
    st = table("indisch_p137_t66", tmp_path)
    got = structure.reach(st)
    h = got["heads"]
    assert h["r006"]["rows"] == [f"r{k:03d}" for k in range(7, 20)]      # 2. Bijzondere scholen
    assert h["r007"]["rows"] == ["r008"]                                  # a. Neutraal
    assert h["r009"]["rows"] == [f"r{k:03d}" for k in range(10, 20)]     # b. Op godsdienstigen grondslag
    assert h["r010"]["rows"] == ["r011", "r012", "r013"] and h["r014"]["rows"] == ["r015", "r016", "r017", "r018", "r019"]
    assert got["under"]["r012"] == "r010" and got["under"]["r010"] == "r009" and got["under"]["r009"] == "r006"
    assert all(v["how"] == "printed" for k, v in h.items() if k != "r001")


def test_a_heading_whose_indent_no_box_says_stops_what_the_print_can_tell(tmp_path):
    st = table("indisch_p137_t66", tmp_path)
    d = json.loads(Path(st["pin_at"]["path"]).read_text())
    d["cells"] = [c for c in d["cells"] if c["row"] != "r009"]          # b. Op godsdienstigen grondslag: no box on its ink
    Path(st["pin_at"]["path"]).write_text(json.dumps(d))
    h = structure.reach(st)["heads"]
    assert h["r007"] == {"rows": ["r008"], "how": "assumed"}              # a. Neutraal: not over b. and its lines
    assert h["r006"]["how"] == "assumed"


def test_a_line_set_in_further_than_one_step_is_not_put_under_the_line_above(tmp_path):
    st = table("indisch_p137_t66", tmp_path)
    assert "r016" not in structure.reach(st)["heads"]                     # Soerakarta, then 'Java en - and - Mad.' set far in: a sum


def test_a_total_closes_the_block_of_the_heading_over_its_lines(tmp_path):
    st = table("fao1949_p72_europe", tmp_path)
    rs = {r["at"]: r for r in checks.table_sums(st) if r.get("total") == "r013" and r.get("axis") == "rows"}
    assert rs["prod_1934_38"]["members"] == ["r002", "r004", "r005", "r008", "r009", "r011", "r012"]       # 130+1+5+5+21+173+12 = 347
    assert rs["prod_1934_38"]["matches"] == 1 or rs["prod_1934_38"].get("unbelieved") == "closes"
    st = table("fao1949_p72_europe", tmp_path, pinned=False)
    rs = {r["at"]: r for r in checks.table_sums(st) if r.get("total") == "r013" and r.get("axis") == "rows"}
    assert rs["prod_1934_38"]["members"] == ["r008", "r009", "r011", "r012"]
    assert not rs["prod_1934_38"]["matches"] and rs["prod_1934_38"].get("unbelieved") != "closes"


def test_the_heading_a_total_closes(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    assert structure.heading_over(st, "r022") == "r001" and structure.heading_over(st, "r027") == "r023"


def test_the_faithful_record_and_the_structure_file_carry_indent_and_reach(tmp_path):
    st = table("fao1953_p176_asia_africa", tmp_path)
    f = {r["id"]: r for r in structure.faithful(st)["rows"]}
    assert f["r003"]["indent"]["level"] == 1 and f["r003"]["indent"]["how"] == "printed" and f["r003"]["indent"]["box"]
    assert f["r003"]["under"] == {"row": "r002", "how": "printed"} and "indent" not in f["r020"]
    spec = structure.parse_structure("indent r020 label 0\nunder r006 none\nunder r002 r003", st)
    assert spec["indents"] == [("r020", "label", 0)] and spec["unders"] == [("r006", []), ("r002", ["r003"])]
    with pytest.raises(Exception):
        structure.parse_structure("under r006 r001", st)
    st["indents"] = {"r020": {"label": {"level": 0}}}
    st["reaches"] = {"r006": {"rows": []}}
    assert "indent r020 label 0" in structure.summary_lines(st) and "under r006 none" in structure.summary_lines(st)


def test_an_assumed_reach_goes_on_past_a_heading_whose_own_lines_the_print_shows(tmp_path):
    st = table("fao1949_p72_europe", tmp_path)
    d = json.loads(Path(st["pin_at"]["path"]).read_text())
    d["cells"] = [c for c in d["cells"] if c["row"] != "r001"]
    Path(st["pin_at"]["path"]).write_text(json.dumps(d))
    got = structure.reach(st)
    assert got["heads"]["r001"]["how"] == "assumed"
    assert got["heads"]["r001"]["rows"] == [f"r{k:03d}" for k in range(2, 15)]     # EUROPE over Czechoslovakia and Hungary too
    assert got["heads"]["r003"]["rows"] == ["r004", "r005"] and got["under"]["r006"] == "r001"


def test_the_heading_a_line_stands_under_is_named_after_its_reach(tmp_path):
    from diga import across
    st = table("fao1953_p176_asia_africa", tmp_path)
    assert across.heading_above(None, st, "r008") == "ASIA"               # India: not 'China'
    assert across.heading_above(None, st, "r007") == "China"


@pytest.fixture
def library(tmp_path, monkeypatch):
    import pymupdf
    from diga import cli
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "a page")
    doc.save(tmp_path / "book.pdf")
    assert cli.main(["add", str(tmp_path / "book.pdf"), "--slug", "book", "--from", "made for the test"]) == 0
    return tmp_path


def test_an_agent_records_indent_and_reach_with_a_structure_file(library, capsys):
    from diga import cli, lib
    from diga.element import Element
    f = library / "t.txt"
    f.write_text("#{item} China\n22 provinces and Taiwan | 4.2\nIndia | 0.6\n{total} Total | 4.8\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t1", str(f), "--lines", "--columns", "label,a", "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/t1"))
    assert structure.reach(el.state())["heads"]["r001"] == {"rows": ["r002", "r003", "r004"], "how": "assumed"}
    s = library / "s.txt"
    s.write_text("indent r002 label 1\nunder r001 r002\n", encoding="utf-8")
    assert cli.main(["structure", "book/p1/t1", "--apply", str(s), "--seen", "22 provinces set in under China; India flush"]) == 0
    st = el.state()
    got = structure.reach(st)
    assert got["heads"]["r001"]["how"] == "recorded" and got["heads"]["r001"]["rows"] == ["r002"]
    assert structure.levels(st)["r002"] == {"level": 1, "how": "recorded", "col": "label", "by": "test",
                                            "seen": "22 provinces set in under China; India flush"}
    rs = {r["at"]: r for r in checks.table_sums(st) if r.get("total") == "r004"}
    assert rs["a"]["members"] == ["r002", "r003"]
    capsys.readouterr()
    cli.main(["structure", "book/p1/t1"])
    out = capsys.readouterr().out
    assert "indent r002 label 1" in out and "under r001 r002" in out
    s.write_text("indent r002 label -\nunder r001 -\n", encoding="utf-8")
    assert cli.main(["structure", "book/p1/t1", "--apply", str(s), "--seen", "taken back"]) == 0
    assert structure.reach(el.state())["heads"]["r001"]["how"] == "assumed" and not el.state()["indents"]


# ---- after the judge (20261127T231627-judge-d812) ---------------------------------------------------------------------------------

def test_a_continuation_heading_keeps_the_name_it_continues_across_the_book(library):
    from diga import across, cli
    f = library / "t.txt"                    # tdc-fr-1867-1876-p1 pdf 230: 'TISSUS DE COTON.' then '(Suite.)' over the lines
    f.write_text("# TISSUS DE COTON.\n# (Suite.)\n | Kilog. | Angleterre | 45,336\n | | Belgique | 1,667\n | | Autres pays | 66\n",
                 encoding="utf-8")
    assert cli.main(["import", "book/p1/t1", str(f), "--lines", "--columns", "goods,unit,country,a", "--method", "typed"]) == 0
    got = {x["row"]: x["head"] for x in across.book_lines("book")}
    assert got == {"r003": "TISSUS DE COTON.", "r004": "TISSUS DE COTON.", "r005": "TISSUS DE COTON."}


def test_lines_with_no_box_at_the_end_of_a_printed_reach_leave_its_end_unknown(tmp_path):
    st = table("tabgencom_p91_exp", tmp_path)
    got = structure.reach(st)
    assert "r090" not in structure.levels(st)                            # 'Produits chimiques', the last line: no box on its ink
    assert got["heads"]["r074"]["how"] == "assumed" and got["heads"]["r074"]["rows"][-1] == "r090"     # PALESTINE.


def test_an_assumed_reach_does_not_take_lines_the_print_sets_at_its_own_level_under_an_outer_heading(tmp_path):
    st = table("fao1952_p67_america_asia", tmp_path)
    got = structure.reach(st)
    assert got["heads"]["r041"] == {"rows": ["r042"], "how": "assumed"}   # British Borneo; North Borneo has no box
    assert got["under"]["r045"] == got["under"]["r046"] == "r040"         # Cyprus, India: ASIA's
    assert got["heads"]["r047"] == {"rows": ["r048", "r049"], "how": "assumed"}      # Indochina: Cambodia, then a bulleted name


def test_a_mark_hanging_before_a_name_says_nothing_of_its_indent(tmp_path):
    st = table("fao1952_p67_america_asia", tmp_path)
    lv = structure.levels(st)
    assert "r010" not in lv and "r012" not in lv and "r023" not in lv    # •Grenada, •St. Lucia, •Panama: the bullet hangs out
    got = structure.reach(st)
    assert got["heads"]["r009"] == {"rows": ["r010", "r011", "r012", "r013", "r014"], "how": "printed"}    # British West Indies
    assert "r023" not in got["heads"] and got["under"]["r024"] == "r008"


def test_a_line_whose_two_label_columns_disagree_has_no_indent(tmp_path):
    st = table("fao1949_p34_europe_asia", tmp_path)
    pr = indent.printed(st)
    assert pr["label"]["rows"]["r042"]["off"] > 15 and pr["label_fr"]["rows"]["r042"]["off"] < -15     # Manchuria / Mandchourie
    assert "r042" not in structure.levels(st) and structure.levels(st)["r040"]["level"] == 1          # 22 provinces: both agree


def test_one_steps_run_of_labels_is_not_chained_into_the_flush_edge():
    pts = [{"row": f"r{k:03d}", "x": x, "x1": x + 40, "y": 100 + 10 * k, "h": 6.0, "box": [], "how": "token"}
           for k, x in enumerate([50, 50.4, 49.8, 51.5, 53.2, 54.9, 55.6, 55.2, 50.1, 50.2])]
    lv = {r: v["level"] for r, v in indent.column(pts)["rows"].items()}
    assert lv["r000"] == 0 and lv["r006"] == 1


def test_a_block_sum_says_how_its_block_was_bounded(tmp_path):
    st = table("fao1949_p72_europe", tmp_path)
    rel = next(r for r in checks.table_sums(st) if r.get("total") == "r013" and r["at"] == "prod_1934_38")
    assert rel["bounded"] == {"by": "r001", "how": "printed", "passed": [{"row": "r003", "how": "printed"}, {"row": "r007", "how": "printed"}]}
    st = table("fao1949_p72_europe", tmp_path, pinned=False)
    rel = next(r for r in checks.table_sums(st) if r.get("total") == "r013" and r["at"] == "prod_1934_38")
    assert rel["bounded"] == {"by": "r007", "how": "assumed"}
