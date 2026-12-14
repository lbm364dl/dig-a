"""An average line is a recorded role, `mean`, with the lines it is taken over where the print says which; dig-a check checks it.

Rows cut from anuario-es-1943 pdf 342 g3 (tests/data/legend): five crop years 1931-32 … 1935-36, then 'Media del quinquenio 1931-35'
printed bold, its figures the mean of the five lines to the printed last place (75.230 for 72.476 … 76.793). In c04 the reading
holds '306.209,471' for 1931-32 where every other line prints whole units: the mean does not hold there, and is a doubt."""
from pathlib import Path

import pymupdf
import pytest

from diga import checks, cli, legend as G, numfmt, structure
from diga.element import Element
from diga.lib import Ref

DATA = Path(__file__).parent / "data" / "legend"
SLUG = "anuario-es-1943"
REF = f"{SLUG}/p1/g3"


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of the mean role"])


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "page")
    doc.save(tmp_path / "a.pdf")
    assert cli.main(["add", str(tmp_path / "a.pdf"), "--slug", SLUG, "--from", "made for the test"]) == 0
    assert run("numbers", SLUG, "--set", '{"thousands": ["."], "decimal": ","}', "--basis", "pdf 342 prints 306.209,471") == 0
    assert run("import", REF, str(DATA / "anuario-es-1943_p342_g3.csv"), "--method", "typed") == 0
    el = Element(Ref.parse(REF))
    mean = next(r for r, c in el.state()["rows"].items() if c["label"].startswith("Media"))
    for col, v in (("c01", "75.230"), ("c02", "28.012.889"), ("c03", "10.444.029")):
        assert run("fix", f"{REF}/{mean}/{col}", "--to", v, "--seen", f"**{v}**", "--reason", "printed bold") == 0
    return el, mean


def _mean_rel(el):
    st = el.state()
    return [r for r in checks.table_sums(st, numfmt.of(SLUG)) if r.get("recorded")]


def test_a_mean_line_with_its_lines_is_checked_to_the_printed_last_place(table, capsys):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001..r005") == 0
    st = el.state()
    assert st["roles"][mean]["role"] == "mean" and st["roles"][mean]["of"] == ["r001", "r002", "r003", "r004", "r005"]
    [rel] = _mean_rel(el)
    assert (rel["of"], rel["matches"], rel["comparable"], [b["col"] for b in rel["bad"]]) == ("mean", 3, 4, ["c04"])
    assert run("check", REF) == 0
    assert "row r006 = mean of r001..r005: holds in 3/4" in capsys.readouterr().out
    from diga import viewer
    assert viewer.element_view(REF)["structure"]["roles"][mean]["of"] == ["r001", "r002", "r003", "r004", "r005"]


def test_a_mean_that_does_not_hold_is_a_doubt_and_one_that_holds_is_none(table):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001..r005") == 0
    [rel] = _mean_rel(el)
    assert [(b["col"], b["printed"]) for b in rel["bad"]] == [("c04", 208144592)]
    assert run("check", REF) == 0
    [i] = [i for i in el.state()["issues"].values() if i.get("found_by") == "check:mean"]
    assert (i["row"], i["col"]) == (mean, "c04")
    assert run("fix", f"{REF}/{mean}/c01", "--to", "75.231", "--seen", "75.231", "--reason", "a test of the place") == 0
    assert [b["col"] for b in _mean_rel(el)[0]["bad"]] == ["c01", "c04"]


def test_the_lines_of_a_mean_are_other_lines_of_the_table_and_only_for_a_mean(table, capsys):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "total", "--of", "r001..r005") != 0
    assert "only with --as mean" in capsys.readouterr().err
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r005..r006") != 0
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001") != 0
    assert "mean" not in {v["role"] for v in el.state()["roles"].values()}


def test_type_on_a_mean_line_is_not_asked_and_before_its_role_the_figures_say_what_it_is(table):
    el, mean = table
    [bold] = [u for u in G.unexplained(el) if u["mark"] == "bold type"]
    assert G.problems_fix(el, bold).startswith(f"{mean} is, by its figures, the mean of r001..r005 (in 3 of 4 columns)")
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001..r005") == 0
    assert not [u for u in G.unexplained(el) if u["mark"] == "bold type"]


def test_a_mean_role_without_its_lines_is_recorded_and_not_checked(table):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "mean") == 0
    assert "of" not in el.state()["roles"][mean] and _mean_rel(el) == []
    assert structure.rows_of(el.state(), "r001..r003,r005") == ["r001", "r002", "r003", "r005"]


def test_a_reading_adopted_later_keeps_the_mean_and_its_lines(table):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001..r005") == 0
    st = el.state()
    cols = [{"id": c["id"], "name": c.get("name") or c["id"]} for c in st["columns"]]
    rows = [{"id": f"x{i}", "cells": dict(cells)} for i, cells in enumerate(st["rows"].values())]
    rd = el.add_reading("table", cols, rows, {"reader": "vlm", "model": "m"}, "test")
    el.adopt(rd["id"], "test", "test")
    st = el.state()
    assert st["roles"]["x5"]["role"] == "mean" and st["roles"]["x5"]["of"] == ["x0", "x1", "x2", "x3", "x4"]


def test_the_table_typed_again_keeps_the_mean_and_its_lines(table, tmp_path):
    el, mean = table
    assert run("role", f"{REF}/{mean}", "--as", "mean", "--of", "r001..r005") == 0
    again = tmp_path / "again.csv"
    again.write_text((DATA / "anuario-es-1943_p342_g3.csv").read_text(encoding="utf-8").replace('"306.209,471"', "306.209.471"),
                     encoding="utf-8")
    assert run("import", REF, str(again), "--method", "typed") == 0
    assert run("adopt", REF, "latest", "--reason", "typed again", "--fresh") == 0
    st = el.state()
    assert st["roles"][mean]["role"] == "mean" and st["roles"][mean]["of"] == ["r001", "r002", "r003", "r004", "r005"]
