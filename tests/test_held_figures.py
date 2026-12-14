"""A figure printed once for several lines and kept where it is printed (docs/faithful.md, "A figure held for several lines"): a mean
set at a brace's point between two lines (tdc-fr-1867-1876-p1 pdf 47: 2,205,264 for Allemagne..Autres pays of 'Poissons d'eau douce'),
one mean for three goods (pdf 136: 'étiré en barres' sans distinction / au bois / au coke, Quantités 36,832,272 and Valeurs 9,044,831),
a decade mean braced over several blocks (pdf 138: Acier en barres de toute espèce, en barres, rails, Bandages: 4,809,797 and 4,338,320).
The rows are the print's, from the book's tables (dig-a show --lines, 2026-11-29)."""
import csv
import io
import json

import pytest

from diga import checks, pin, structure, viewer
from diga.element import Element
from diga.lib import DigaError, Ref
from test_diga import library, run  # noqa: F401  (the fixture)
from pathlib import Path

DATA = Path(__file__).parent / "data" / "held"
TDC = "designation,unites,pays,1867,1868,1869,1870,1871,1872,1873,1874,1875,1876,moy_1867_1876,moy_1857_1866,moy_1847_1856"
YEARS = [str(y) for y in range(1867, 1877)]


def load(ref, name):
    assert run("import", ref, str(DATA / name), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    return Element(Ref.parse(ref))


def num(s):
    s = str(s or "").strip()
    return 0 if s in ("", "-", "_") else int(s.replace(",", ""))


def decade_mean(st, rows):
    """What the book's check reads for a held mean: the ten years of its terms together, over ten, half up."""
    total = sum(num(st["rows"][r][y]) for r in rows for y in YEARS)
    return int(total / 10 + 0.5)


def test_pdf47_a_mean_set_between_two_lines_at_a_braces_point_is_held_for_the_braced_lines(library, capsys):
    el = load("book/p47/table", "tdc_p47.lines")
    st = el.state()
    assert st["rows"]["r006"]["pays"] == "Autres pays" and st["rows"]["r006"]["moy_1867_1876"] == "2,205,264"
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--mark", "brace:moy_1867_1876:left",
               "--figure", "r006/moy_1867_1876", "--figure", "r006/moy_1857_1866", "--figure", "r006/moy_1847_1856",
               "--of", "r007", "--seen", "a closing brace after 1876 over Allemagne..Autres pays; the three means at its point, between "
               "Italie and Autres pays") == 0
    st = el.state()
    hs = structure.holds(st)
    assert [(h["row"], h["col"], h["value"], h["rows"], h["of"]) for h in hs][0] == \
        ("r006", "moy_1847_1856", "471,646", ["r001", "r002", "r003", "r004", "r005", "r006"], ["r007"])
    h = structure.held_for(st)[("r002", "moy_1867_1876")]
    assert h["row"] == "r006" and h["terms"] == ["r007"]
    assert decade_mean(st, h["terms"]) == num(h["value"])                  # the TOTAUX Quantités line gives it
    # the stored line keeps the figure once; nothing is copied onto another line
    assert [r for r in st["rows"] if st["rows"][r]["moy_1867_1876"].strip() not in ("", "_")] == ["r006", "r008", "r009"]
    g = next(g for g in structure.gathers(st) if g["id"] == "r001..r006")
    assert [(p["kind"], p["col"], p["row"], p.get("held"), p.get("brace")) for p in g["points"]] == [
        ("cell", "designation", "r001", None, None), ("cell", "unites", "r001", None, None),          # the good's name and unit, spans down
        ("cell", "moy_1867_1876", "r006", True, "before"), ("cell", "moy_1857_1866", "r006", True, None),
        ("cell", "moy_1847_1856", "r006", True, None)]
    assert g["marks"] == [{"kind": "brace", "col": "moy_1867_1876", "opens": "left"}]
    # the faithful record and the viewer say it; the stored line says the figure is held, the others which line holds it
    f = structure.faithful(st)
    cells = {c["cols"][0]: c for c in next(r for r in f["rows"] if r["id"] == "r006")["cells"]}
    assert cells["moy_1867_1876"]["held"] == {"rows": ["r001", "r002", "r003", "r004", "r005", "r006"], "of": ["r007"]}
    cells = {c["cols"][0]: c for c in next(r for r in f["rows"] if r["id"] == "r003")["cells"]}
    assert cells["moy_1867_1876"]["held_by"] == "r006"
    v = viewer.structure_view(st)
    assert v["lines"]["r003"]["held"] == {"moy_1867_1876": "r006", "moy_1857_1866": "r006", "moy_1847_1856": "r006"}
    assert {h["col"] for h in v["holds"]} == {"moy_1867_1876", "moy_1857_1866", "moy_1847_1856"}
    # the structure file says it and reads it back; show says which figures are held
    assert "figure r006 moy_1867_1876 for r001..r006 of r007" in structure.summary_lines(st)
    capsys.readouterr()
    assert run("show", "book/p47/table") == 0
    assert "# 3 figures printed once for several lines, held where they are stored" in capsys.readouterr().out


def test_pdf47_the_tidy_export_gives_a_held_mean_to_its_lines_not_to_one_country(library, tmp_path):
    el = load("book/p47/table", "tdc_p47.lines")
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--figure", "r006/moy_1867_1876", "--of", "r007",
               "--seen", "the mean at the brace's point") == 0
    out = tmp_path / "p47.csv"
    assert run("export", "book/p47/table", "--out", str(out)) == 0
    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    by = {r["_ref"].rsplit("/", 1)[1]: r for r in rows}
    assert by["r006"]["pays"] == "Autres pays" and by["r006"]["moy_1867_1876"] == ""
    assert by["r006"]["_held"] == "moy_1867_1876=2,205,264 for r001..r006 of r007"
    assert by["r001"]["_held"] == "moy_1867_1876 @r006" and by["r007"]["_held"] == ""
    assert by["r006"]["moy_1857_1866"] == "1,311,001"               # not held: as printed on the line
    side = json.loads(Path(str(out) + ".diga.json").read_text())
    assert side["faithful"]["holds"][0]["row"] == "r006" and "_held" in side["forms"]["csv"]


def test_pdf136_one_mean_for_three_goods_is_held_for_the_whole_brace_and_taken_over_their_totals(library):
    el = load("book/p136/table", "tdc_p136.lines")
    st = el.state()
    assert st["rows"]["r010"]["moy_1867_1876"] == "36,832,272" and st["rows"]["r012"]["moy_1867_1876"] == "9,044,831"
    assert run("brace", "book/p136/table/r001", "--through", "r020", "--figure", "r010/moy_1867_1876", "--of", "r006,r013,r019",
               "--seen", "Quantités : 36,832,272 at the point of the brace of étiré en barres, for its three goods") == 0
    assert run("brace", "book/p136/table/r001", "--through", "r020", "--figure", "r012/moy_1867_1876", "--of", "r007,r014,r020",
               "--seen", "Valeurs : 9,044,831 under it") == 0
    st = el.state()
    q, v = (structure.held_for(st)[(r, "moy_1867_1876")] for r in ("r010", "r012"))
    assert q["row"] == "r010" and v["row"] == "r012" and len(q["rows"]) == len(v["rows"]) == 20
    # the three goods' totals together: Valeurs as printed; Quantités 200 off, the misprint the unit kept (36,832,472)
    assert decade_mean(st, v["terms"]) == 9_044_831
    assert decade_mean(st, q["terms"]) - num(q["value"]) == 200
    # a check that reads line by line finds each line's own cell held by another: no line's own mean
    assert structure.held_for(st)[("r013", "moy_1867_1876")]["row"] in ("r010", "r012")
    # the same lines and terms held by a second figure in the same column are refused: one figure is printed once for them
    with pytest.raises(DigaError, match="already held"):
        el.set_hold("r012", "moy_1867_1876", list(q["rows"]), "t", "x", of=["r006", "r013", "r019"])


def test_pdf138_a_decade_mean_braced_over_four_blocks_round_trips_through_the_structure_file(library, tmp_path, capsys):
    el = load("book/p138/table", "tdc_p138.lines")
    st = el.state()
    assert st["rows"]["r012"]["moy_1867_1876"] == "4,809,797" and st["rows"]["r014"]["moy_1867_1876"] == "4,338,320"
    f = tmp_path / "s.txt"
    f.write_text("figure r012 moy_1867_1876 for r001..r021 of r006,r013,r015,r020\n"
                 "figure r014 moy_1867_1876 for r001..r021 of r007,r014,r016,r021\n")
    assert run("structure", "book/p138/table", "--apply", str(f), "--seen", "one brace in the mean column over the four goods") == 0
    st = el.state()
    q = structure.held_for(st)[("r001", "moy_1867_1876")]
    assert q["row"] in ("r012", "r014")
    hs = {h["row"]: h for h in structure.holds(st)}
    assert decade_mean(st, hs["r012"]["terms"]) == 4_809_797                 # en barres de toute espèce, en barres, rails, Bandages
    assert decade_mean(st, hs["r014"]["terms"]) - 4_338_320 == 47             # the Valeurs misprint the unit kept (ten years +470)
    lines = structure.summary_lines(st)
    assert "figure r012 moy_1867_1876 for r001..r021 of r006,r013,r015,r020" in lines
    # applied again: nothing new is written
    capsys.readouterr()
    assert run("structure", "book/p138/table", "--apply", str(f), "--seen", "again") == 0
    assert ": 0 structure events written" in capsys.readouterr().out
    # a line dropped leaves the hold's lines and terms; the figure's own line dropped: it is no longer held
    assert run("drop", "book/p138/table/r021", "--reason", "test", "--seen", "test") == 0
    hs = {h["row"]: h for h in structure.holds(el.state())}
    assert hs["r014"]["rows"][-1] == "r020" and hs["r014"]["of"] == ["r007", "r014", "r016"]
    assert run("drop", "book/p138/table/r012", "--reason", "test", "--seen", "test") == 0
    assert [h["row"] for h in structure.holds(el.state())] == ["r014"]


def test_a_held_figure_is_refused_on_a_blank_cell_or_outside_the_braced_lines(library):
    el = load("book/p47/table", "tdc_p47.lines")
    assert run("brace", "book/p47/table/r001", "--through", "r005", "--figure", "r006/moy_1867_1876", "--seen", "x") != 0
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--figure", "r003/moy_1867_1876", "--seen", "x") != 0
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--of", "r007", "--seen", "x") != 0
    assert not el.state()["holds"]
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--figure", "r006/moy_1867_1876", "--seen", "x") == 0
    assert run("brace", "book/p47/table/r001", "--figure", "r006/moy_1867_1876", "--clear", "--seen", "x") == 0
    assert not structure.holds(el.state())


def test_a_held_figure_follows_its_lines_when_the_table_is_imported_again(library, tmp_path, capsys):
    el = load("book/p47/table", "tdc_p47.lines")
    assert run("brace", "book/p47/table/r001", "--through", "r006", "--figure", "r006/moy_1867_1876", "--of", "r007", "--seen", "x") == 0
    capsys.readouterr()
    assert run("show", "book/p47/table", "--lines") == 0
    f = tmp_path / "again.lines"
    f.write_text(capsys.readouterr().out)
    assert run("import", "book/p47/table", str(f), "--lines", "--columns", TDC, "--method", "typed again", "--adopt", "the same table typed again") == 0
    hs = structure.holds(el.state())
    assert [(h["row"], h["col"], h["of"]) for h in hs] == [("r006", "moy_1867_1876", ["r007"])]


def test_placement_and_sums_read_a_held_figure_beside_all_its_lines():
    """pin's grid rule and the box rules allow a held figure's box anywhere beside its lines (pdf 47: halfway between Italie and
    Autres pays, at the brace's point); a cell stored on another line's height is still said."""
    rows = {f"r{i:03d}": {"label": f"Country {i}", "a": "1.234", "b": "5.678"} for i in range(1, 13)}
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}]
    boxed = {}
    for i, r in enumerate(rows):
        y = 100 + 10 * i
        boxed[(r, "label")] = {"parts": [[41, y, 150 + 5 * (i % 3), y + 8]]}
        boxed[(r, "a")] = {"parts": [[320, y, 360, y + 8]]}
        boxed[(r, "b")] = {"parts": [[420, y, 460, y + 8]]}
    for r in ("r001", "r002", "r003", "r004", "r005"):
        rows[r]["c"] = "-"                                                    # a third cell on each line, so that each line has a height
        boxed[(r, "c")] = {"parts": [[520, 100 + 10 * int(r[1:]) - 10, 530, 108 + 10 * int(r[1:]) - 10]]}
        rows[r]["b"] = ""
        boxed.pop((r, "b"))
    boxed[("r006", "b")] = {"parts": [[420, 120, 460, 128]]}                  # printed level with r003, halfway down r001..r006
    st = {"kind": "table", "rows": rows, "columns": cols, "roles": {}, "spans": {}}
    assert [f for f in pin.off_grid(st, boxed, (6.0, 8.0)) if f[:2] == ("r006", "b")]
    st["holds"] = {"r006/b": {"row": "r006", "col": "b", "rows": ["r001", "r002", "r003", "r004", "r005", "r006"], "of": None}}
    assert not [f for f in pin.off_grid(st, boxed, (6.0, 8.0)) if f[:2] == ("r006", "b")]
    assert structure.figure_lines(st)[("r006", "b")][0] == "r001"
    assert pin.trace_spans(st)[("r006", "b")] == (["r001", "r002", "r003", "r004", "r005", "r006"], ["b"])
    # blank cells a held figure is printed for are covered, as under a span down
    assert ("r002", "b") in checks._covered(st) and ("r006", "b") not in checks._covered(st)


def test_a_mean_left_on_a_country_line_is_proposed_and_asked_where_the_book_records_gathers(library, monkeypatch, capsys):
    """structure.lone_figures finds pdf 47's block mean stored on Autres pays (the only figure of its mean columns among the countries'
    lines), not the Valeurs line's own mean beside its TOTAUX label; structure --propose writes it as a commented 'figure' line; a
    book with [refresh] gathers = true asks it at hand-in until it is held or answered as the line's own."""
    from diga import refresh
    el = load("book/p47/table", "tdc_p47.lines")
    st = el.state()
    assert any(g["id"] == "r007..r008" and g["points"][0]["kind"] == "label" for g in structure.gathers(st))    # TOTAUX. { Quantités / Valeurs
    lone = structure.lone_figures(st)
    assert [(x["row"], x["col"], x["rows"][0], x["rows"][-1]) for x in lone] == [
        ("r006", "moy_1867_1876", "r001", "r006"), ("r006", "moy_1857_1866", "r001", "r006"), ("r006", "moy_1847_1856", "r001", "r006")]
    lines = structure.propose(el, st)
    assert any(l.startswith("# figure r006 moy_1867_1876 for r001..r006  # CHECK '2,205,264'") for l in lines)
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: False)
    assert refresh.once_items(el, st) == []
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: True)
    said = [s for s in refresh.once_items(el, st) if "figures stored" in s]
    assert len(said) == 1 and "3 figures stored on one line of a brace's lines" in said[0] and "--item once-" in said[0]
    # held as printed (the structure file the proposal gives, uncommented): asked no more
    for x in lone:
        assert el.set_hold(x["row"], x["col"], x["rows"], "t", "the block's means at the brace's point", of=["r007"])
    st = el.state()
    assert structure.lone_figures(st) == [] and not [s for s in refresh.once_items(el, st) if "figures stored" in s]
    assert "once" in refresh.KINDS and refresh.ITEM_SINCE["once"] == 33 <= refresh.CHECKLIST


def test_a_sum_never_fills_a_blank_line_with_the_figure_printed_beside_it():
    """TDC imp-134-137 pdf 135 r025 (2026-11-29): `readings --settle-strong --apply` filled a blank mean cell with the mean printed on
    the next line (a reading had put it one line off). A blank cell whose figure from a sum is the one its column holds a line or two
    away, or that a figure held for several lines covers, is no misread of that line: the bulk settle leaves it."""
    from diga import aligned
    st = {"rows": {"r024": {"pays": "Belgique", "moy": ""}, "r025": {"pays": "Angleterre", "moy": ""},
                   "r026": {"pays": "Autres pays", "moy": "1,234,567"}, "r027": {"pays": "TOTAUX", "moy": ""}},
          "columns": [{"id": "pays"}, {"id": "moy"}]}
    assert aligned.beside_same(st, "r025", "moy", "1,234,567") == "r026"
    assert aligned.beside_same(st, "r025", "moy", "7,654,321") is None
    assert aligned.beside_same(st, "r026", "moy", "1,234,567") is None             # not blank: the cell's own figure
    st["holds"] = {"r026/moy": {"row": "r026", "col": "moy", "rows": ["r024", "r025", "r026"], "of": None}}
    assert aligned.beside_same(st, "r024", "moy", "9") == "r026"                    # covered by the figure held for its lines


MEANS = """Blé | Kilog. | Allemagne | 300 | 330 | 360 | 330
 | _ | Belgique | 120 | 150 | 180 | 150
 | _ | Italie | 90 | 120 | 150 | 120
 | _ | Pays-Bas | 211 | 200 | 190 | 200
Orge | Kilog. | Allemagne | 100 | 200 | 300 | _
 | _ | Belgique | 50 | 61 | 70 | 245
 | _ | TOTAUX | 150 | 261 | 370 | _
Seigle | Kilog. | Espagne | 600 | 630 | 660 | 630
 | _ | Suisse | 44 | 45 | 49 | 46
"""


def test_a_held_mean_is_checked_as_the_mean_of_its_terms_years_not_their_sum(library, tmp_path):
    """tdc-fr-1867-1876-p1 c168, c181 (pdf 65, 95, 201): the check of the mean column over the year columns read a held mean
    against the years of its lines added up, never over their number and not over the lines it is taken over (the TOTAUX line):
    a false doubt on each. Orge's mean 245 is printed once for its two countries, taken over TOTAUX: (150+261+370)/3 = 260.3."""
    f = tmp_path / "m.lines"
    f.write_text(MEANS)
    assert run("import", "book/p9/table", str(f), "--lines", "--columns", "designation,unites,pays,1867,1868,1869,moy",
               "--method", "typed from the print") == 0
    el = Element(Ref.parse("book/p9/table"))
    assert run("brace", "book/p9/table/r005", "--through", "r006", "--figure", "r006/moy", "--of", "r007",
               "--seen", "the mean at the brace's point, over the TOTAUX line") == 0

    def mean_rel(st):
        return next(r for r in checks.table_sums(st) if r["axis"] == "columns" and r["total"] == "moy")
    st = el.state()
    st["rows"]["r006"]["moy"] = "260"
    rel = mean_rel(st)
    assert rel["of"] == "mean"
    got = next(x for x in rel["span_readings"] if x.get("row") == "r006")
    assert got["together"] is True and got["rows"] == ["r005", "r006"]
    assert not [b for b in rel["bad"] if b["row"] in ("r005", "r006", "r007")]
    # as printed (245) it is a doubt, its computed side the mean of the terms' years, not their sum (781) nor the lines' (781 + 0)
    rel = mean_rel(el.state())
    bad = next(b for b in rel["bad"] if b["row"] == "r006")
    assert bad["printed"] == 245 and bad["sum"] == 260.333 and bad["terms"] == ["r007"] and bad["over"] == ["r005", "r006"]
