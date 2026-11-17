"""R80: a book declares how it prints its figures (source.json "numbers"); every part of dig-a reads figures through numfmt."""
import json

import pytest

from diga import checks, cli, explain, lib, numfmt, pin, readers, witness

REIS = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})      # Mappas 1841-42
INDISCH = numfmt.declared({"numbers": {"decimal": ",", "none": ["—", "-"]}})                 # Indisch Verslag 1940


def test_default_reads_as_before():
    v = numfmt.value
    assert v("1 234") == 1234 and v("1,234") == 1234 and v("1.234.567") == 1234567 and v("66.320,000") == 66320000
    assert v("12,5") == 12.5 and v("10.5") == 10.5 and v("+2 807") == 2807 and v("−5") == -5
    assert v("95[(39)]") == 95                      # dig-a's own notation: a bracketed count held apart
    assert v("27,—") is None                        # a round figure with a dash for its cents is a declaration now (Indisch)
    assert v("14.081$260") is None and not numfmt.is_figure("14.081$260")
    assert numfmt.is_figure("4,—") and numfmt.is_figure("7?6") and not numfmt.is_figure("Arrobas")
    assert checks.number("0,975", True) == 0.975 and checks.number("0,975") == 975     # the older bool still taken


def test_indisch_declaration():
    assert numfmt.value("27,—", INDISCH) == 27 and numfmt.value("-1 247,—", INDISCH) == -1247 and numfmt.value("48,-", INDISCH) == 48
    assert numfmt.value("0,975", INDISCH) == 0.975 and numfmt.value("146.2", INDISCH) == 146.2
    assert checks.cell_value("4,—", INDISCH) == 4.0 and checks.cell_value("4,—") is None


def test_reis():
    v = lambda s: numfmt.value(s, REIS)
    assert v("14.081$260") == 14081260 and v("0$800") == 800 and v("2.679.670$183") == 2679670183 and v("58.818") == 58818
    assert v("1.262$00") is None and v("?815$277") is None and v("1,262$000") is None
    assert numfmt.is_figure("14.081$260", REIS) and pin.isfig("?815$277", REIS) and not pin.isfig("20 por %", REIS)
    assert witness.figures("14.081$260 e 0$800", REIS) == ["14081260", "0800"] and witness.figures("14.081$260") == ["14081", "260"]
    assert numfmt.plain_figure("14.081$260", REIS) and not numfmt.plain_figure("14.081$260")
    contos = numfmt.declared({"numbers": {"thousands": [".", ":"], "parts": [{"mark": "$", "radix": 1000}]}})
    assert numfmt.value("1:234.567$890", contos) == 1234567890


def test_declaration_refused():
    with pytest.raises(lib.FolioError):
        numfmt.declared({"numbers": {"decimals": ","}})
    with pytest.raises(lib.FolioError):
        numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": ".", "radix": 1000}]}})
    assert numfmt.declared({"decimal": ","}) == numfmt.DECIMAL_COMMA and numfmt.declared({}) == numfmt.DEFAULT


def test_reis_sum_found_only_when_declared():
    """Mappas 1841-42 pdf 187, its last good open at the foot of the page: the countries' quantities and values (Gram-Bretanha 1 arroba
    4$000, Cidades Hanseaticas 29 arrobas 19 lb 118$375) add up to the total line (30 | 19 | 122$375). Read as text before: no relation."""
    cols = [{"id": c} for c in ("pais", "qty", "qty_sub", "valor_pais")]
    rows = {"r077": {"pais": "Gram-Bretanha", "qty": "1", "qty_sub": "", "valor_pais": "4$000"},
            "r078": {"pais": "Cidades Hanseaticas", "qty": "29", "qty_sub": "19", "valor_pais": "118$375"},
            "r079": {"pais": "", "qty": "30", "qty_sub": "19", "valor_pais": "122$375"}}
    st = {"columns": cols, "rows": rows}
    assert not checks.table_sums(st)
    got = checks.table_sums(st, REIS)
    assert got and got[0]["total"] == "r079" and got[0]["matches"] == 2 and not got[0]["bad"]
    rows["r079"]["valor_pais"] = "122$275"
    assert not checks.table_sums(st, REIS)          # one position of two is no evidence of a relation


def test_numbers_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path))
    d = tmp_path / "sources" / "bk"
    d.mkdir(parents=True)
    (d / "source.json").write_text(json.dumps({"slug": "bk", "decimal": ",", "facts": {}}))
    assert numfmt.of("bk") == numfmt.DECIMAL_COMMA
    cli.main(["numbers", "bk", "14.081$260", "--set", '{"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}',
              "--basis", "pdf 28: 14.081$260", "--by", "test"])
    s = json.loads((d / "source.json").read_text())
    assert "decimal" not in s and s["numbers"]["parts"][0]["mark"] == "$" and s["facts"]["numbers"]["basis"] == "pdf 28: 14.081$260"
    assert numfmt.of("bk") == REIS
    out = capsys.readouterr().out
    assert "14081260" in out and "no pinned page reads otherwise" in out
    assert cli.main(["numbers", "bk", "--set", '{"thousands": ["."]}']) != 0          # no --basis: refused
    assert numfmt.of("bk") == REIS


def test_other_forms_follow_the_declaration():
    """pin's clean figures among OCR words, a footnote key set apart by readers, a slip candidate written by explain (judge of R80)."""
    assert pin.clean_figs([{"text": "14.081$260"}, {"text": "58.818"}], REIS) == ["14081260", "58818"]
    assert pin.clean_figs([{"text": "14.081$260"}]) == []
    assert readers.split_key("14.081$260 a)", REIS) == ("14.081$260", "a)") and readers.split_key("14.081$260 a)") is None
    assert readers.split_key("2) 20.217") == ("20.217", "2)")
    assert numfmt.regroup("14081360", "14.081$260", REIS) == "14.081$360" and numfmt.regroup("1234", "5 678") == "1 234"
    got = explain.value_candidates("14.081$260", 14081360, REIS)
    assert any(c["value"] == "14.081$360" for c in got)
    assert any(c["value"] == "1.408$126" for c in explain.value_candidates("14.081$260", 1408126, REIS))      # a digit fewer, written as printed
    with pytest.raises(lib.FolioError):
        numfmt.declared({"numbers": {"beside": ["*"]}})          # not a key: a mark beside a figure is a key, set apart
