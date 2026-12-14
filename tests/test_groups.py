"""The lines a label applies to, recorded apart from where its brace is printed (R159): a good's name set once beside the brace over its
countries applies also to the lines printed for it after them (its TOTAUX Quantités and Valeurs, its Droits perçus). The brace stays
where it is printed; dig-a proposes the wider extent with the page's evidence and an agent records it. Real rows: tdc-fr-1867-1876-p1
pdf 79 (HUILES { fixes { pures { d'olive, d'arachides, de palme…, de graines grasses, autres; aromatisées }; volatiles … }), as
`dig-a show --lines` gave them on 2026-12-02; imported, the book's r004..r043 are r001..r040 here and its r045 is r041."""
import csv
import io

import pytest

from diga import checks, refresh, structure, viewer
from diga.element import Element
from diga.lib import DigaError, Ref
from test_diga import library, run  # noqa: F401  (the fixture)
from pathlib import Path

DATA = Path(__file__).parent / "data" / "groups"
TDC = "designation,unites,pays,1867,1868,1869,1870,1871,1872,1873,1874,1875,1876,moy_1867_1876,moy_1857_1866,moy_1847_1856"
T = "book/p79/table"
SEEN = "the brace of 'autres' stands beside Belgique..Autres pays; its TOTAUX Quantités, Valeurs and Droits perçus follow, nothing printed in the goods column until 'aromatisées'"


def p79():
    assert run("import", T, str(DATA / "tdc_p79.lines"), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    el = Element(Ref.parse(T))
    assert el.set_hold("r037", "moy_1867_1876", ["r035", "r036", "r037"], "t", "the decade mean at the brace's point", of=["r038"])
    return el


def by_gather(st):
    return {x["gather"]: x for x in structure.groups(st)}


def tidy(st):
    from diga import cli
    return {r["_ref"].rsplit("/", 1)[1]: r for r in csv.DictReader(io.StringIO(cli._tidy_csv(st, T)))}


def test_pdf79_autres_is_printed_beside_its_countries_and_proposed_with_its_totals(library):
    el = p79()
    st = el.state()
    assert [st["rows"][r]["pays"] for r in ("r035", "r036", "r037", "r038", "r039", "r040")] == [
        "Belgique", "Angleterre", "Autres pays", "Quantités", "Valeurs", "Droits perçus"]
    assert st["rows"]["r041"]["designation"] == "aromatisées"
    g = by_gather(st)["r035..r037"]
    assert [(p["col"], p["text"], p["level"]) for p in g["points"]] == [("designation", "autres", 3), ("unites", "Idem.", 0)]
    assert g["printed"] == ["r035", "r036", "r037"] and g["applies"] == g["printed"] and g["how"] == "printed"
    assert g["proposed"] == ["r035", "r036", "r037", "r038", "r039", "r040"]
    assert g["stop"] == "r041, which prints 'aromatisées' in designation"
    assert [(x["row"], x["role"], x["label"]) for x in g["lines"]] == [
        ("r038", "total", "HUILES fixes pures TOTAUX. Quantités"), ("r039", "data", "HUILES fixes pures TOTAUX. Valeurs"),
        ("r040", "data", "HUILES fixes pures Droits perçus")]
    assert g["lines"][0]["sum_of_group"] == 10
    assert [(h["row"], h["col"], h["of"]) for h in g["holds"]] == [("r037", "moy_1867_1876", ["r038"])]
    # the gathers around it and the TOTAUX label: nothing proposed (they print their own extent; Droits perçus prints in pays)
    for gid in ("r001..r051", "r001..r043", "r001..r040", "r038..r039", "r041..r043"):
        x = by_gather(st)[gid]
        assert x["proposed"] == x["printed"], gid
    assert by_gather(st)["r001..r040"]["stop"] == "r041, which prints 'aromatisées' in designation"
    # a line with nothing in the goods column that belongs to no good: the units line under d'arachides' totals ends its group
    x = by_gather(st)["r010..r012"]
    assert x["proposed"][-1] == "r015" and x["stop"] == "r016, a units line"
    assert [x["gather"] for x in structure.groups_open(st)] == ["r001..r006", "r010..r012", "r017..r024", "r028..r031", "r035..r037", "r044..r045"]


def test_pdf79_recording_it_names_the_good_on_its_totals_in_the_export_and_the_viewer(library, capsys):
    el = p79()
    before = tidy(el.state())
    assert "designation=autres" not in before["r038"]["_labels"]
    assert before["r038"]["_labels"] == "designation=HUILES; designation=fixes; designation=pures; pays=TOTAUX."
    assert run("applies", T, "--gather", "r035..r037", "--through", "r040", "--seen", SEEN) == 0
    st = el.state()
    g = next(g for g in structure.gathers(st) if g["id"] == "r035..r037")
    assert g["rows"] == ["r035", "r036", "r037"]                                    # the brace stays where it is printed
    assert g["applies"] == ["r035", "r036", "r037", "r038", "r039", "r040"] and g["applies_how"] == "recorded" and g["applies_seen"] == SEEN
    assert st["spans"]["r035"][0]["down"] == ["r036", "r037"]
    after = tidy(st)
    for r in ("r035", "r036", "r037", "r039", "r040"):
        assert "designation=autres; unites=Idem." in after[r]["_labels"], r
    assert after["r038"]["_labels"] == "designation=HUILES; designation=fixes; designation=pures; designation=autres; unites=Idem.; pays=TOTAUX."
    assert "autres" not in after["r041"]["_labels"] and "designation=aromatisées" in after["r041"]["_labels"]
    assert {k: v for k, v in after["r038"].items() if k != "_labels"} == {k: v for k, v in before["r038"].items() if k != "_labels"}
    v = viewer.structure_view(st)
    sp = next(s for s in v["spans"] if s["row"] == "r035" and s["anchor"] == "designation")
    assert sp["rows"] == ["r035", "r036", "r037"] and sp["applies"] == ["r035", "r036", "r037", "r038", "r039", "r040"]
    assert next(x for x in v["gathers"] if x["id"] == "r035..r037")["applies"][-1] == "r040"
    assert next(x for x in v["gathers"] if x["id"] == "r038..r039")["applies"] == ["r038", "r039"]
    assert "applies r035..r037 through r040" in structure.summary_lines(st)
    assert "r035..r037" not in [x["gather"] for x in structure.groups_open(st)]
    capsys.readouterr()
    assert run("applies", T) == 0
    out = capsys.readouterr().out
    assert "1 recorded with the lines they apply to; 5 proposed" in out and "--gather r001..r006 --through r009" in out


def test_what_cannot_be_recorded_and_the_answer_its_own_lines_alone(library):
    el = p79()
    with pytest.raises(DigaError, match="r041 lies outside r001..r040"):
        el.set_applies("r035..r037", "r041", "t", "x")
    with pytest.raises(DigaError, match="r010 begins 'd'arachides', a label of its own"):
        el.set_applies("r001..r006", "r010", "t", "x")
    with pytest.raises(DigaError, match="r044 lies outside r001..r043"):
        el.set_applies("r041..r043", "r044", "t", "x")
    with pytest.raises(DigaError, match="through r037 at least"):
        el.set_applies("r035..r037", "r036", "t", "x")
    with pytest.raises(DigaError, match="cut through r038..r039"):
        el.set_applies("r035..r037", "r038", "t", "x")
    st = el.state()
    order = list(st["rows"])
    assert el.set_hold("r017", "moy_1857_1866", order[order.index("r010"):order.index("r027") + 1], "t", "one mean braced over two goods")
    with pytest.raises(DigaError, match="holds no label"):
        el.set_applies("r010..r027", "r027", "t", "x")
    with pytest.raises(DigaError, match="no lines are gathered as r002..r003"):
        el.set_applies("r002..r003", "r005", "t", "x")
    el.set_applies("r035..r037", "r037", "t", "only Belgique..Autres pays: the totals below are the whole block's")
    st = el.state()
    g = next(g for g in structure.gathers(st) if g["id"] == "r035..r037")
    assert g["applies"] == ["r035", "r036", "r037"] and g["applies_how"] == "recorded"
    assert "r035..r037" not in [x["gather"] for x in structure.groups_open(st)]
    assert run("applies", T, "--gather", "r035..r037", "--clear", "--seen", "x") == 0
    assert next(g for g in structure.gathers(el.state()) if g["id"] == "r035..r037")["applies_how"] == "printed"


def test_accept_all_and_the_structure_file_say_it_and_a_reread_keeps_it(library, tmp_path):
    el = p79()
    assert run("applies", T, "--accept", "r035..r037,r999..r999", "--seen", SEEN) != 0
    assert run("applies", T, "--accept", "all", "--seen", SEEN) == 0
    st = el.state()
    assert structure.groups_open(st) == []
    rec = {g["id"]: g["applies"][-1] for g in structure.gathers(st) if g["applies_how"] == "recorded"}
    assert rec == {"r001..r006": "r009", "r010..r012": "r015", "r017..r024": "r027", "r028..r031": "r034", "r035..r037": "r040",
                   "r044..r045": "r048"}
    lines = [x for x in structure.summary_lines(st) if x.startswith("applies ")]
    assert len(lines) == 6
    assert run("import", "book/p79/t2", str(DATA / "tdc_p79.lines"), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    f = tmp_path / "s.txt"
    f.write_text("\n".join(lines) + "\n")
    assert run("structure", "book/p79/t2", "--apply", str(f), "--seen", SEEN) == 0
    st2 = Element(Ref.parse("book/p79/t2")).state()
    assert {g["id"]: g["applies"][-1] for g in structure.gathers(st2) if g["applies_how"] == "recorded"} == rec
    f.write_text("applies r035..r037 through r041\n")
    assert run("structure", "book/p79/t2", "--apply", str(f), "--seen", SEEN) != 0
    assert run("drop", f"{T}/r036", "--seen", "x", "--reason", "a test of a dropped line") == 0
    g = next(g for g in structure.gathers(el.state()) if g["id"] == "r035..r037")
    assert g["applies_how"] == "recorded" and "r036" not in g["applies"] and g["applies"][-1] == "r040"


def test_a_grand_total_under_the_last_group_is_not_proposed_for_it(library, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("blé{down=2,centre} | Espagne | 10 | 20\n | Italie | 30 | 40\n{total}  | Total | 40 | 60\n"
                 "orge{down=2,centre} | Espagne | 1 | 2\n | Italie | 3 | 4\n{total}  | Total | 4 | 6\n"
                 "{total}  | Total général | 44 | 66\n")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "good,pays,a,b", "--method", "typed") == 0
    st = Element(Ref.parse("book/p1/t9")).state()
    g = by_gather(st)
    assert g["r001..r002"]["proposed"] == ["r001", "r002", "r003"] and g["r001..r002"]["stop"] == "r004, which prints 'orge' in good"
    assert g["r004..r005"]["proposed"] == ["r004", "r005", "r006"]
    assert g["r004..r005"]["stop"].startswith("r007, whose figures are the sum of lines beyond the group in 2 columns")


def test_mappas_p116_the_page_total_after_the_last_goods_subtotal_is_not_its(library, tmp_path):
    """mappas-brasil-1841-42 pdf 116: '81 Obras de ouro, prata, e pedras preciosas' over its five countries, its subtotal (the countries'
    values summed into the goods' value column, the duty rate, the duty) and then the page's total, under no good."""
    f = tmp_path / "t.lines"
    f.write_text("81 Obras de ouro, prata, e pedras preciosas{down=5} | Gram-Bretanha | 84$000 | _ | _ | _\n"
                 " | Cidades Hanseaticas | 318$000 | _ | _ | _\n | França | 2.541$210 | _ | _ | _\n | Portugal | 2.248$598 | _ | _ | _\n"
                 " | Portos de Italia | 30$000 | _ | _ | _\n{subtotal}  | _ | _ | 5.221$808 | 16 1/2 por % | 861$598\n"
                 "{total}  | _ | _ | 2.779.566$206 | _ | 548.552$218\n")
    assert run("import", "book/p1/t116", str(f), "--lines", "--columns", "label,pais,valor_pais,valor_mercadoria,taxa,importancia",
               "--method", "typed") == 0
    st = Element(Ref.parse("book/p1/t116")).state()
    from diga import numfmt
    réis = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    g = {x["gather"]: x for x in structure.groups(st, réis)}["r001..r005"]
    assert g["proposed"][-1] == "r006" and g["stop"] == "r007, a total line after the subtotal line the group already has (a total of more than it)"
    assert g["lines"][0]["sum_of_group"] == 1
    g = by_gather(st)["r001..r005"]
    assert g["proposed"][-1] == "r006" and g["lines"][0]["sum_of_group"] == 0              # read with no format, '5.221$808' is no number


def test_checks_read_the_same_lines_with_or_without_a_recorded_extent(library):
    el = p79()
    st0 = el.state()
    before = (checks.table_sums(st0), checks.brace_cells(st0), {r: structure.label_cells(st0, r) for r in st0["rows"]}, structure.reach(st0)["gathered"],
              structure.cell_levels(st0))
    assert run("applies", T, "--accept", "all", "--seen", SEEN) == 0
    st = el.state()
    assert (checks.table_sums(st), checks.brace_cells(st), {r: structure.label_cells(st, r) for r in st["rows"]}, structure.reach(st)["gathered"],
            structure.cell_levels(st)) == before


def test_the_server_sends_the_lines_a_label_applies_to_and_hand_in_asks_where_the_book_records_gathers(library, monkeypatch, tmp_path):
    from diga import pin, words
    f = tmp_path / "t.lines"
    f.write_text("FRUITS {gather=2,mark=brace:designation:right} secs | Kilog. | Espagne | 10\n | _ | Italie | 20\n"
                 "{total}  | _ | Quantités | 30\nNOIX | Idem. | Espagne | 5\n")
    assert run("import", "book/p1/t8", str(f), "--lines", "--columns", "designation,unites,pays,y1867", "--method", "typed") == 0
    el = Element(Ref.parse("book/p1/t8"))
    st = el.state()
    words._write_compact(pin.sidecar_path(el), {"version": st["version"], "fp": pin.fingerprint(st), "base": st["base"], "code": pin.PIN_CODE,
                                                "engines": [], "skew": 0.0, "pitch": 10.0, "cells": [], "header": []})
    lab = viewer.cells_view("book/p1/t8")["labels"]
    assert [(x["gather"], x["rows"], x["applies"]) for x in lab] == [("r001..r002", ["r001", "r002"], ["r001", "r002"])]
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: False)
    assert refresh.once_items(el, st) == []
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: True)
    said = refresh.once_items(el, st)
    assert len(said) == 1 and "r001..r002 'FRUITS' through r003" in said[0] and "dig-a applies book/p1/t8" in said[0]
    assert run("applies", "book/p1/t8", "--accept", "all", "--seen", "FRUITS' brace, then its Quantités") == 0
    lab = viewer.cells_view("book/p1/t8")["labels"]
    assert lab[0]["rows"] == ["r001", "r002"] and lab[0]["applies"] == ["r001", "r002", "r003"]
    assert refresh.once_items(el, el.state()) == []
    assert "groups" in refresh.KINDS and refresh.ITEM_SINCE["groups"] == 37 <= refresh.CHECKLIST


def test_pdf130_the_decade_means_set_under_a_block_are_not_lines_of_its_last_kind(library):
    """tdc-fr-1867-1876-p1 pdf 130: 'rectifiées et essences' holds two blocks (Idem. over Belgique..Autres pays, Franc. over Angleterre..
    Autres pays); under the first block's TOTAUX the print sets 'Valeurs :' and '5,779,370' in the column of the means 1857-1866, the
    means of the whole good, on lines of their own. They print nothing in the unit column, yet are no lines of the Idem. block."""
    assert run("import", "book/p130/table", str(DATA / "tdc_p130.lines"), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    st = Element(Ref.parse("book/p130/table")).state()
    assert [st["rows"][r]["pays"] for r in ("r005", "r006")] == ["Quantités", "Valeurs"]
    assert [st["rows"][r]["moy_1857_1866"] for r in ("r007", "r008")] == ["Valeurs :", "5,779,370"]
    g = by_gather(st)["r001..r004"]
    assert [p["text"] for p in g["points"]] == ["Idem."]
    assert g["proposed"][-1] == "r006"
    assert g["stop"] == "r007, whose figures stand only in columns where the group's own lines hold none (moy_1857_1866)"
    t = by_gather(st)["r005..r006"]                    # TOTAUX. { Quantités / Valeurs: its Valeurs line holds a figure in that column
    assert [p["text"] for p in t["points"]] == ["TOTAUX."] and t["proposed"] == ["r005", "r006"]
    assert t["stop"] == "r007, which prints no label of its own and is no total"


def test_fao1953_p118_a_date_printed_once_among_the_figures_is_no_label_of_lines(library, tmp_path):
    """fao-crops-1953 pdf 118: Hawaii's Mules and Asses share one 'IV' in the date column of 1949/50, braced; it is a figure's date set
    once for two lines, standing among the figure columns, not a label: nothing is proposed for it and the export names no line by it."""
    f = tmp_path / "t.lines"
    f.write_text("Hawaii 7) | Horses | IV 1938 | 7 | IV | 8 | ... | 7 | Chevaux | Hawaii 7)\n"
                 " | Mules | IV 1938 | 8 | IV{down=2} | 2 | ... | 2 | Mulets | _\n | Asses | V 1938 | 1 | _ | _ | _ | _ | Anes | _\n"
                 "New Caledonia | Horses | _ | _ | _ | _ | _ | _ | Chevaux | Nouvelle-Calédonie\n"
                 " | Mules | 1939 | 9 | I-II | 10 | 12 | 17 | Mulets | _\n")
    assert run("import", "book/p1/t118", str(f), "--lines", "--columns",
               "label,kind,date_prewar,prewar,date,n_1949_50,n_1950_51,n_1951_52,kind_fr,label_fr", "--method", "typed") == 0
    st = Element(Ref.parse("book/p1/t118")).state()
    assert "date" in structure.text_columns(st) and st["spans"]["r002"][0]["down"] == ["r003"]
    assert structure.groups(st) == []
    assert "_labels" not in tidy(st)["r003"]



P228_MEANS = (("r007", "moy_1847_1856", "r004", "r011", ["r006"]), ("r008", "moy_1847_1856", "r004", "r011", ["r007"]))


def table(page: int, holds=(), name: str = "table"):
    ref = f"book/p{page}/{name}"
    assert run("import", ref, str(DATA / f"tdc_p{page}.lines"), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    el = Element(Ref.parse(ref))
    order = list(el.state()["rows"])
    for row, col, a, b, of in holds:
        assert el.set_hold(row, col, order[order.index(a):order.index(b) + 1], "t", "printed once for those lines", of=of)
    return el


def recordable(el):
    st = el.state()
    return [(x["gather"], structure.applies_problem(st, x["gather"], x["proposed"])) for x in structure.groups(st) if "crosses" not in x]


def test_pdf206_a_unit_label_inside_a_goods_label_ends_with_it_in_either_order(library):
    """tdc-fr-1867-1876-p1 pdf 206: 'TOILE croisée. — Coutil' is braced over Kilog. (Belgique..Autres pays, its TOTAUX Quantités and
    Valeurs) and Franc. (Belgique..Autres pays); the TOTAL des valeurs under Franc.'s countries is the Franc. block's and the good's. Both
    apply through it, the unit label nested in the good's lines, whichever is recorded first (refresh run 20261202T174747)."""
    for k, (first, then) in enumerate((("r004..r011", "r009..r011"), ("r009..r011", "r004..r011"))):
        el = table(206, name=f"t{k}")
        g = by_gather(el.state())
        assert g["r004..r011"]["proposed"][-1] == "r012" and g["r009..r011"]["proposed"][-1] == "r012"
        assert g["r004..r006"]["proposed"][-1] == "r008"
        assert all(why is None for _, why in recordable(el))
        el.set_applies(first, "r012", "t", "the TOTAL des valeurs under Franc.'s countries")
        assert then in [x["gather"] for x in structure.groups_open(el.state())]
        el.set_applies(then, "r012", "t", "the TOTAL des valeurs under Franc.'s countries")
        assert by_gather(el.state())[then]["how"] == "recorded"
    el = table(206, name="t2")
    el.set_applies("r004..r011", "r011", "t", "the good's lines alone")
    with pytest.raises(DigaError, match="cut through r004..r011 'TOILE croisée"):
        el.set_applies("r009..r011", "r012", "t", "x")
    assert "r009..r011" not in [x["gather"] for x in structure.groups_open(el.state())]
    x = by_gather(el.state())["r009..r011"]
    assert x["page"][-1] == "r012" and x["stop"].startswith("r012: through it the lines would cut through r004..r011 'TOILE croisée")


def test_accept_all_records_every_proposal_it_lists(library):
    for page, holds in ((206, ()), (228, P228_MEANS), (61, ()), (324, ())):
        el = table(page, holds)
        assert all(why is None for _, why in recordable(el)), page
        assert run("applies", f"book/p{page}/table", "--accept", "all", "--seen", SEEN) == 0
        assert structure.groups_open(el.state()) == [], page


def test_pdf228_pdf61_a_figure_printed_once_across_two_goods_cuts_no_label(library):
    """pdf 228: the 1847-1856 means 'Quantité 129,???' and 'Valeur : 858,???' are held for r004..r011, across the Kilog. and Franc.
    blocks of 'Façonnés…'; pdf 61: 'Valeurs. — 4,829,868' is set between the Raisins secs' Droits perçus and the first line of Figues.
    A figure's lines are no label's: Kilog. still applies through its TOTAUX, Raisins secs through its Droits perçus."""
    el = table(228, P228_MEANS)
    g = by_gather(el.state())
    assert g["r002..r005"]["proposed"][-1] == "r007" and g["r008..r012"]["proposed"][-1] == "r013"
    el = table(61)
    st = el.state()
    assert st["spans"]["r037"][0]["down"] == ["r038"] and st["rows"]["r037"]["pays"].startswith("Droits perçus")
    g = by_gather(st)
    assert g["r031..r034"]["proposed"][-1] == "r037" and g["r038..r042"]["proposed"][-1] == "r045"


def test_pdf324_a_brace_recorded_one_line_too_far_is_said_and_asked_not_proposed(library, monkeypatch):
    """pdf 324: ENGRAIS is braced from Poudrette to Autres (r001..r020); it was recorded through r023, OREILLONS' first line. No extent
    of either can be recorded: nothing is proposed, the listing says why, and hand-in asks for the brace to be recorded again."""
    el = table(324)
    g = by_gather(el.state())
    for k in ("r001..r023", "r023..r026"):
        assert g[k]["proposed"] == g[k]["printed"] and "cut through" in g[k]["crosses"], k
    assert g["r023..r026"]["page"][-1] == "r028"
    assert [x["gather"] for x in structure.groups_open(el.state())] == ["r003..r005", "r008..r009", "r012..r020"]
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: True)
    assert any("cut through another's" in s and "r001..r023 'ENGRAIS. *'" in s for s in refresh.once_items(el, el.state()))
    with pytest.raises(DigaError, match="cut through r001..r023 'ENGRAIS"):
        el.set_applies("r023..r026", "r026", "t", "x")
    assert run("brace", "book/p324/table/r001", "--through", "r023", "--clear", "--seen", "x") == 0
    assert run("brace", "book/p324/table/r001", "--through", "r020", "--label", "ENGRAIS. *", "--in", "designation",
               "--mark", "brace:designation:right", "--seen", "the brace from Poudrette to Autres") == 0
    g = by_gather(el.state())
    assert g["r001..r020"]["proposed"][-1] == "r022" and g["r023..r026"]["proposed"][-1] == "r028" and "crosses" not in g["r023..r026"]
    assert not any("cut through another's" in s for s in refresh.once_items(el, el.state()))


def recorded_before(el, gid, last):
    st = el.state()
    first = gid.split("..")[0]
    el._append("applies", "t", gather=gid, printed=next(g["rows"] for g in structure.gathers(st) if g["id"] == gid),
               rows=[first] + structure.rows_down(st, first, last), seen="recorded under the rule before 2026-12-03")


def test_records_kept_short_by_the_old_rule_are_asked_once_again(library, monkeypatch):
    """Before 2026-12-03 dig-a refused a unit label's TOTAL des valeurs when the good's brace ended above it (pdf 206 Franc.), and
    agents recorded the label's own lines alone (71 TDC records). Those, and only those, are asked again, once; a record the old rule
    would have let run on (Kilog. through its own lines: a judgment, as pdf 136 'au coke') and every record made since stay."""
    from diga import looked
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: True)
    el = table(206)
    for gid, last in (("r004..r011", "r012"), ("r009..r011", "r011"), ("r004..r006", "r006")):
        recorded_before(el, gid, last)
    st = el.state()
    assert [x["gather"] for x in refresh.short_before(st, structure.groups(st))] == ["r009..r011"]
    assert any("r009..r011 'Franc.' recorded through r011, the page gives r012" in s for s in refresh.once_items(el, st))
    assert run("applies", "book/p206/table", "--gather", "r009..r011", "--through", "r011", "--seen", "its own lines, looked again") == 0
    assert refresh.short_before(el.state(), structure.groups(el.state())) == []
    assert not any("the page gives" in s for s in refresh.once_items(el, el.state()))
    el.set_applies("r004..r006", "r006", "t", "recorded now: never asked again")
    assert not any("the page gives" in s for s in refresh.once_items(el, el.state()))
    el = table(206, name="t2")
    for gid, last in (("r004..r011", "r012"), ("r009..r011", "r011")):
        recorded_before(el, gid, last)
    item = next(s for s in refresh.once_items(el, el.state()) if "the page gives" in s)
    key = item.split("--item ")[1].split()[0]
    assert key.startswith("shortened-")
    looked.add("book", "book/p206/t2", key, "TOTAL des valeurs under Franc.'s countries", "the good's total, a test", "t")
    assert not any("the page gives" in s for s in refresh.once_items(el, el.state()))
