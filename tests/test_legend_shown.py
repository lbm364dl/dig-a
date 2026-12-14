"""A meaning the book prints nowhere and its sums show: a legend entry of basis `shown`, with the counts dig-a measured.

Rows cut from anuario-es-1923 (tests/data/legend): pdf 9 g1 (Andalucía, Canarias: » in columns of figures, 27 sums close only when
it adds nothing, none when it stands for the figure above; a reader typed two of them `>`) and pdf 3 g1 (14 such sums: too few
alone), pdf 8 g2 (80 close only when it adds nothing, 5 only when it stands for the figure above: not told apart). The counts for
bold figures are anuario-es-1943's, measured over its 47 tables with bold figures (60 sums close only when they count as themselves)."""
import csv
import json
from pathlib import Path

import pymupdf
import pytest

from diga import cli, legend as G, lib, refresh, shown
from diga.element import Element
from diga.lib import Ref

DATA = Path(__file__).parent / "data" / "legend"
SLUG = "anuario-es-1923"


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of the legend"])


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for n in range(2):
        doc.new_page().insert_text((72, 100), f"page {n + 1}")
    doc.save(tmp_path / "a.pdf")
    assert cli.main(["add", str(tmp_path / "a.pdf"), "--slug", SLUG, "--from", "made for the test"]) == 0
    assert run("numbers", SLUG, "--set", '{"thousands": ["."], "decimal": ","}', "--basis", "pdf 9 prints 18.738") == 0
    p = lib.source_dir(SLUG) / "source.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    s["repeat_marks"] = ["\"", "”", "id.", "idem"]
    p.write_text(json.dumps(s), encoding="utf-8")
    _put(f"{SLUG}/p1/g1", "anuario-es-1923_p9_g1.csv")
    return tmp_path


def _put(ref, name):
    assert run("import", ref, str(DATA / name), "--method", "typed") == 0
    return Element(Ref.parse(ref))


SHOWN = ["legend", SLUG, "--shown", "--mark", "»", "--form", "whole"]


def test_the_sums_show_what_no_line_prints_and_the_entry_keeps_the_counts(book):
    assert run(*SHOWN) == 0
    [e] = G.entries(SLUG)
    assert (e.basis, e.words, e.at, e.numbers, e.kinds) == ("shown", None, None, "none", ("adds_nothing",))
    r = e.evidence["readings"]
    assert r["none"]["only"] >= shown.MIN_HOLDS and r["above"]["only"] == 0
    assert e.evidence["tables"] == {f"{SLUG}/p1/g1": 1}
    el = Element(Ref.parse(f"{SLUG}/p1/g1"))
    assert [u["mark"] for u in G.unexplained(el)] == [">"]
    m = G.meanings(el, el.state())[("r002", "c04")][0]
    assert m.basis == "shown" and m.inferred.startswith("not printed: inferred from the book's sums, which show the mark adds nothing")


def test_a_reader_of_the_export_sees_it_is_inferred_and_from_what(book, tmp_path):
    assert run(*SHOWN) == 0
    out = tmp_path / "g1.csv"
    assert cli.main(["export", f"{SLUG}/p1/g1", "--out", str(out)]) == 0
    rows = list(csv.DictReader(open(str(out) + ".status.csv", encoding="utf-8")))
    cell = next(r for r in rows if r["_ref"].endswith("/r002") and r["column"] == "c04")
    assert cell["means"] == "adds_nothing (inferred)" and cell["words"].startswith("not printed: inferred from the book's sums")
    assert "not whether it is none or not available" in cell["words"] and "close under no reading" in cell["words"]
    assert "close only when it adds nothing" in cell["words"] and cell["legend"] == "G001 no printed line: shown by the book's sums"
    tidy = list(csv.DictReader(open(out, encoding="utf-8")))
    assert "c04: » adds_nothing inferred from sums (G001)" in tidy[1]["_marks"]
    from diga import viewer
    v = viewer.element_view(f"{SLUG}/p1/g1")
    [e] = v["legend"]
    assert e["basis"] == "shown" and e["inferred"].startswith("not printed") and e["evidence"]["tables"] == 1
    assert v["meanings"]["r002|c04"][0]["basis"] == "shown" and v["legend_stale"] == []


def test_refused_where_the_sums_are_too_few_to_show_it(book, capsys):
    _put(f"{SLUG}/p2/g1", "anuario-es-1923_p3_g1.csv")
    assert run(*SHOWN, "--scope", f"{SLUG}/p2/g1") != 0
    err = capsys.readouterr().err
    assert "do not show what » means" in err and f"at least {shown.MIN_HOLDS}" in err
    assert G.entries(SLUG) == []


def test_refused_where_another_reading_also_closes_sums(book, capsys):
    _put(f"{SLUG}/p2/g1", "anuario-es-1923_p8_g2.csv")
    assert run(*SHOWN, "--scope", f"{SLUG}/p2/g1") != 0
    err = capsys.readouterr().err
    assert "the sums do not tell the meanings apart" in err and "5 close only when it stands for the figure above it" in err
    assert G.entries(SLUG) == []


@pytest.mark.parametrize("kind", ["nil", "not_available", "not_applicable", "estimate"])
def test_the_sums_give_no_kind_but_their_own(book, capsys, kind):
    assert run(*SHOWN, "--kind", kind) != 0
    assert "the sums cannot tell none from not available" in capsys.readouterr().err
    assert G.entries(SLUG) == []


def test_their_own_kind_is_never_a_printed_meaning(book, capsys):
    assert run("legend", SLUG, "--add", "--mark", "»", "--form", "whole", "--words", "nada", "--kind", "adds_nothing",
               "--at", f"{SLUG}/p1/g1/r001") != 0
    assert "a printed line says its own kind" in capsys.readouterr().err


def test_no_words_and_no_line_with_an_inferred_meaning(book, capsys):
    assert run(*SHOWN, "--words", "nada") != 0
    assert "no --words and no --at" in capsys.readouterr().err


def test_a_unit_run_may_not_infer_for_the_book(book, capsys, monkeypatch):
    from diga import runner
    monkeypatch.setattr(runner, "active_run", lambda: ({"id": "r1", "kind": "unit", "slug": SLUG, "pages": [1]}, None))
    assert run(*SHOWN) != 0
    assert "a book's legend is said by its plan or its step" in capsys.readouterr().err
    assert run(*SHOWN, "--scope", f"{SLUG}/p1/g1") == 0


def test_a_table_read_after_the_measure_makes_it_stale_until_measured_again(book):
    assert run(*SHOWN) == 0
    el = _put(f"{SLUG}/p2/g1", "anuario-es-1923_p3_g1.csv")
    from diga import viewer
    assert viewer.element_view(f"{SLUG}/p2/g1")["legend_stale"] == ["G001"]
    [item] = [i for i in _items(el) if "--remeasure G001" in i["fix"]]
    assert run("legend", SLUG, "--remeasure", "G001") == 0
    [e] = G.entries(SLUG)
    assert set(e.evidence["tables"]) == {f"{SLUG}/p1/g1", f"{SLUG}/p2/g1"} and e.holds
    assert viewer.element_view(f"{SLUG}/p2/g1")["legend_stale"] == []
    assert not [i for i in _items(el) if "--remeasure" in i["fix"]]


def test_measured_again_and_no_longer_shown_it_goes_out_of_force_visibly(book, monkeypatch):
    assert run(*SHOWN) == 0
    monkeypatch.setattr(shown, "MIN_HOLDS", 1000)
    assert run("legend", SLUG, "--remeasure", "G001") == 0
    [e] = G.entries(SLUG)
    assert not e.holds and "at least 1000" in e.why_not
    el = Element(Ref.parse(f"{SLUG}/p1/g1"))
    assert [u["mark"] for u in G.unexplained(el)] == [">", "»"]
    assert [i for i in _items(el) if "no longer show it" in i["what"]]
    from diga import viewer
    assert viewer.element_view(f"{SLUG}/p1/g1")["legend_unshown"][0]["entry"] == "G001"


def test_propose_shows_the_counts_and_writes_nothing(book, capsys):
    assert run("legend", SLUG, "--propose") == 0
    out = capsys.readouterr().out
    assert "sums, » (whole)" in out and "they show it adds nothing" in out
    assert G.entries(SLUG) == []


def _items(el):
    got = []

    def add(kind, where, what, fix, **kw):
        got.append({"kind": kind, "where": where, "what": what, "fix": fix})
    refresh._legend_items(add, el, el.state(), str(el.ref))
    return got


def test_a_figure_the_sums_count_as_itself_is_no_shown_entry(book, capsys, monkeypatch):
    measured = {"readings": {"value": {"hold": 60, "only": 60}, "none": {"hold": 0, "only": 0}, "negative": {"hold": 0, "only": 0}},
                "sums": 60, "off": 0, "tables": {}, "cells": 982, "when": "2026-11-27"}
    monkeypatch.setattr(shown, "measure", lambda *a, **k: measured)
    assert run("legend", SLUG, "--shown", "--mark", "bold") != 0
    assert "records only a mark that adds nothing" in capsys.readouterr().err
    assert G.entries(SLUG) == []
