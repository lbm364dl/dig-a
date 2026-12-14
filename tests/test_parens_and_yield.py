"""A figure in parentheses states a number only where the book declares what it means (numfmt "parens": the FAO crop yearbooks print a
country's components in parentheses under its total, fao-crops-1952 explanatory notes pdf 6); a yield (a quantity per area or per head)
does not add (checks.rate_column: FAO 'Yield - Rendement' over '100 kg/hectare', false sum doubts on continent and world totals)."""
import json

import pytest

from diga import checks, cli, lib, numfmt

VALUE = numfmt.declared({"numbers": {"parens": "value"}})
NEGATIVE = numfmt.declared({"numbers": {"parens": "negative"}})


def test_a_figure_in_parentheses_reads_only_when_declared():
    assert numfmt.value("(1 182)", VALUE) == 1182 and numfmt.value("( 791 )", VALUE) == 791 and numfmt.value("(12.5)", VALUE) == 12.5
    assert numfmt.value("(1 182)") is None and numfmt.value("(1 182)", numfmt.DEFAULT) is None       # the default: no number, as always
    assert numfmt.value("(43)", NEGATIVE) == -43 and numfmt.value("(12.5)", NEGATIVE) == -12.5
    assert numfmt.value("1 182", VALUE) == 1182 and numfmt.value("-7", NEGATIVE) == -7                # a plain figure as always
    for s in ("(a)", "((5))", "()", "(-5)", "(Beet 9)"):
        assert numfmt.value(s, VALUE) is None, s
    assert numfmt.value("95[(39)]", VALUE) == 95 and numfmt.value("(12) 345", VALUE) is None         # only a whole cell
    # identities read it too; undeclared, a lone '(43)' stays what it was (a footnote key before nothing: blank)
    assert checks.cell_value("(1 182)", VALUE) == 1182.0 and checks.cell_value("(43)", NEGATIVE) == -43.0
    assert checks.cell_value("(1 182)") is None and isinstance(checks.cell_value("(43)"), checks._Blank)
    assert "parentheses" in numfmt.describe(VALUE) and "negative" in numfmt.describe(NEGATIVE)


def test_parens_declaration_refused_unless_known():
    with pytest.raises(lib.DigaError):
        numfmt.declared({"numbers": {"parens": "component"}})
    assert numfmt.declared({"numbers": {"parens": "value"}}).parens == "value"
    assert numfmt.declared({"numbers": {"thousands": [","]}}).parens is None


def test_numbers_set_takes_parens(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    d = tmp_path / "sources" / "bk"
    d.mkdir(parents=True)
    (d / "source.json").write_text(json.dumps({"slug": "bk", "facts": {}}), encoding="utf-8")
    cli.main(["numbers", "bk", "(135)"])
    assert "'(135)': not a number" in capsys.readouterr().out
    cli.main(["numbers", "bk", "(135)", "--set", '{"parens": "value"}', "--basis", "pdf 6: components in parentheses", "--by", "test"])
    assert "'(135)': 135" in capsys.readouterr().out and numfmt.of("bk").parens == "value"


def _table(lines, cols):
    rows = {f"r{k:03d}": dict(zip(cols, cells)) for k, cells in enumerate(lines, 1)}
    return {"columns": [{"id": c} for c in cols], "rows": rows, "roles": {}, "header": [], "spans": {}}


# fao-crops-1952 p47 (area 1934-38 prints 1 975 over (791), (1 182), (2)): a country's total, its components in parentheses below
COLS = ["country", "a1934_38", "a1948", "a1949"]
GERMANY = [["Germany", "1 975", "2 000", "2 100"],
           ["Eastern", "(791)", "(800)", "(850)"],
           ["Western", "(1 182)", "(1 198)", "(1 248)"],
           ["Berlin", "(2)", "(2)", "(2)"]]


def _sums(st, fmt=None):
    return [(r["total"], r["members"], r["matches"], [(b["row"], b["col"], b["printed"], b["sum"]) for b in r["bad"]])
            for r in checks.table_sums(st, fmt)]


def test_a_sum_over_components_in_parentheses():
    st = _table(GERMANY, COLS)
    assert _sums(st) == []                                     # not declared: the components are no figures, no sum, as before
    assert _sums(st, VALUE) == [("r001", ["r002", "r003", "r004"], 3, [])]
    assert checks.check_identity(st, "r001 = r002 + r003 + r004", VALUE)["bad"] == []
    st["rows"]["r003"]["a1948"] = "(1 189)"                    # a component misread: the country's total is doubted
    assert [b for *_, bad in _sums(st, VALUE) for b in bad] == [("r001", "a1948", 2000, 1991)]
    assert _sums(st) == []                                     # and still nothing undeclared
    # the accountant's minus: a balance over its parts, the deficit in parentheses
    acct = _table([["Balance", "60", "70", "80"], ["Receipts", "100", "120", "130"], ["Costs", "(40)", "(50)", "(50)"]], COLS)
    assert checks.check_identity(acct, "r001 = r002 + r003", NEGATIVE)["bad"] == []
    assert checks.check_identity(acct, "r001 = r002 + r003", VALUE)["bad"]


def test_a_yield_is_a_rate():
    assert checks.rate_column("yield_1950", "Yield - Rendement 100 kg/hectare") and checks.rate_column("c1950", "100 kg/hectare")
    for unit in ("kg/ha", "q/ha", "t/ha", "m. t. /hectare", "bu/acre", "lb/acre", "kg/head", "Bu. / acre", "Rendement en quintaux par hectare",
                 "RENDEMENT EN HECTOLITRES PAR HECTARE", "dz je ha", "Ertrag pro Hektar", "rendimiento por hectárea", "resa all'ettaro"):
        assert checks.rate_column("c1", unit), unit
    for unit in ("1 000 hectares", "Area - Superficie 1 000 hectares", "1 000 metric tons", "Production 1 000 qx",
                 "Hectaren / Hectares", "1 000 ha / 1 000 acres", "Superficie en milliers d'hectares", "par pays", "production"):
        assert not checks.rate_column("c1", unit), unit
    # the word alone is no rate: a harvest is called a yield too, and adds (Mulhall p58 t104, Indisch t200: their totals close)
    assert not checks.rate_column("y1869", "Yield, Million Bushels 1869")
    assert not checks.rate_column("normale_opbrengst_normal", "Normale opbrengst Normal yield 1937")


def test_a_price_or_an_abbreviated_area_unit_is_a_rate():
    """anuario-es-1932 c006: PRECIO DEL Q.M. (a price per metric quintal) and PRODUCCION MEDIA POR H.a / POR H.A. (an abbreviated
    hectárea with its own stops) were missed, raising a sum doubt on every price or per-h.a. column of cereales-a and leguminosas."""
    for unit in ("PRECIO DEL Q.M.", "Precio", "price per bushel", "prix du quintal", "Preis je Dezitonne", "prezzo al quintale",
                 "PRODUCCION MEDIA POR H.a", "POR H.A.", "rendimiento por h.a."):
        assert checks.rate_column("c1", unit), unit
    assert not checks.rate_column("c1", "precious metals")       # a word boundary: 'precio'/'price' is not a prefix match


def _continents(yield_head):
    """fao-crops-1952 p61: continent lines under their countries; the area adds, the yield (100 kg/hectare) never does."""
    cols = ["country", "a1948", "a1949", "a1950", "c1949", "c1950"]
    lines = [["A", "90", "100", "110", "12.0", "11.0"], ["B", "210", "200", "190", "2.0", "3.0"], ["Africa", "300", "300", "300", "5.3", "5.7"],
             ["C", "15", "20", "25", "3.0", "4.0"], ["D", "25", "30", "35", "6.0", "5.0"], ["Asia", "40", "50", "60", "4.8", "4.6"]]
    st = _table(lines, cols)
    st["header"] = [{"text": "Area 1 000 ha", "cols": ["a1948", "a1949", "a1950"]}, {"text": yield_head, "cols": ["c1949", "c1950"]}]
    return st


def test_a_yield_that_does_not_add_raises_no_doubt():
    rels = [r for r in checks.table_sums(_continents("Yield - Rendement 100 kg/hectare")) if r["axis"] == "rows"]
    assert {r["total"] for r in rels if r["matches"]} == {"r003", "r006"}          # the areas add, as before
    assert not [b for r in rels for b in r["bad"]]
    assert {(b["row"], b["col"]) for r in rels for b in r.get("rate", [])} == {("r003", "c1949"), ("r003", "c1950"), ("r006", "c1949"), ("r006", "c1950")}
    # the same columns headed as a quantity: every failure is a doubt, as before
    bad = {(b["row"], b["col"]) for r in checks.table_sums(_continents("Production 1 000 qx")) for b in r["bad"]}
    assert bad >= {("r003", "c1949"), ("r006", "c1950")}


def test_a_yield_neither_holds_a_cell_nor_closes_a_doubt(tmp_path, monkeypatch):
    """refresh.holding_cells does not count a yield that fails as held; dig-a check leaves a doubt already on it open (it is no sum,
    so it does not 'close now')."""
    from diga import refresh
    from diga.element import Element
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    st = _continents("100 kg/hectare")
    f = tmp_path / "t.csv"
    f.write_text("country,a1948,a1949,a1950,yield 100 kg/ha 1949,yield 100 kg/ha 1950\n"
                 + "".join(",".join(r[c] for c in r) + "\n" for r in st["rows"].values()), encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/t"))
    now = el.state()
    ycols = [c["id"] for c in now["columns"] if "100 kg/ha" in (c.get("name") or "")]
    assert len(ycols) == 2 and all(checks.rate_column(c["name"]) for c in now["columns"] if c["id"] in ycols)
    rels = checks.table_sums(now)
    assert not [b for r in rels for b in r["bad"]] and {b["col"] for r in rels for b in r.get("rate", [])} == set(ycols)
    held = refresh.holding_cells(now, None, None)
    assert ("r003", "a1949") in held and ("r003", ycols[0]) not in held
    i = el.issue("r003", ycols[0], "the column does not add up", "test", found_by="check:sum")["id"]
    assert cli.main(["check", "book/p1/t"]) == 0
    assert el.state()["issues"][i]["open"]
