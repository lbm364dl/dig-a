"""R74 at hand-in: a unit is not accepted while a page of it has parts and no build (its parts in reading order, with their nesting).

Seen on fao-crops-1953 pdf 123 (unit l57, accepted 2026-11-27): head, table and footnotes, no blocks reading of the page; the viewer
said "the reading order of this page has not been read yet". The build was only a refresh item, so all 30 units of the book accepted
that day owed a second run for it. The parts below are that page's (Table 57, Pigs), trimmed to a few lines.
"""
import json

import pytest

from diga import harness as H, lib, readers, refresh as R
from tests.test_diga import run
from tests.test_runner import book  # noqa: F401  (the fixture)

UNIT = """
[book]
slug = "book"
[plan]
status = "ready"
[method]
summary = "read by the vision model"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "l57"
title = "Table 57, pigs"
pages = [3]
"""

P = "book/p3"

ANSWER = {"blocks": [{"role": "running-head", "text": "LIVESTOCK NUMBERS AND PRODUCTS — CHEPTEL ET SES PRODUITS", "part": "head/r001",
                      "box_2d": [30, 100, 45, 900]},
                     {"role": "page-number", "text": "127", "part": "head/r002", "box_2d": [30, 920, 45, 960]},
                     {"role": "heading", "text": "TABLE 57. - PIGS", "part": "head/r003", "box_2d": [60, 300, 75, 700]},
                     {"role": "heading", "text": "TABLEAU 57. - ESPÈCE PORCINE", "part": "head/r004", "box_2d": [78, 300, 93, 700]},
                     {"role": "table", "text": "table", "part": "table", "box_2d": [100, 60, 880, 960]},
                     {"role": "footnote", "text": "1 1948/49.", "part": "footnotes", "box_2d": [890, 60, 960, 960]}],
          "figures": []}


def _page_123(tmp_path):
    f = tmp_path / "head.csv"
    f.write_text("part,text\nrunning_head,LIVESTOCK NUMBERS AND PRODUCTS — CHEPTEL ET SES PRODUITS\npage,127\n"
                 "title,TABLE 57. - PIGS\ntitle_fr,TABLEAU 57. - ESPÈCE PORCINE\n", encoding="utf-8")
    assert run("import", f"{P}/head", str(f), "--method", "typed by hand") == 0
    f = tmp_path / "table.csv"
    f.write_text("label,date_prewar,prewar,date,n_1949_50,n_1950_51,n_1951_52,label_fr\nEUROPE,,,,,,,EUROPE\n"
                 "Austria,XII 1939,2 830,XII,1 927,2 523,2 448,Autriche\nBelgium,XII 1939,993,15 V,1 344,1 265,1 369,Belgique\n",
                 encoding="utf-8")
    assert run("import", f"{P}/table", str(f), "--method", "typed by hand") == 0
    f = tmp_path / "footnotes.csv"
    f.write_text("key,text,text_fr\n1,1948/49.,1948/49.\n2,February.,Février.\n", encoding="utf-8")
    assert run("import", f"{P}/footnotes", str(f), "--method", "typed by hand") == 0
    for el, name in (("head", "Head of table 57, page 127"), ("table", "Table 57. - Pigs"), ("footnotes", "Notes under table 57, page 127")):
        assert run("name", f"{P}/{el}", "--ours", name) == 0
    H.path("book").write_text(UNIT, encoding="utf-8")
    report = tmp_path / "report.md"
    report.write_text("read the page\nharness: nothing", encoding="utf-8")
    return report


def _build_items(unit):
    return [it for it in R.checklist("book", unit, times={}, all_lessons=[], steps=[])["items"]
            if it["kind"] == "build" and "has not been read" in it["what"]]


def _accepted_before(uid):
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": uid, "at": lib.now(), "by": "test", "report": "old",
                                                     "structure": True, "placement": True, "faithful": True, "refs": True,
                                                     "firstlook": True})


@pytest.mark.build
def test_a_page_with_parts_and_no_build_is_refused_with_the_command(book, tmp_path, monkeypatch, capsys):  # noqa: F811
    report = _page_123(tmp_path)
    unit = H.load("book")["unit"][1]
    assert R.unbuilt_pages("book", [3]) == {3: ["footnotes", "head", "table"]}
    assert run("harness", "done", "book", "l57", "--dry-run") == 1
    out = capsys.readouterr().out
    assert "pdf 3: the build of this page has not been read: it holds 3 parts (footnotes, head, table)" in out
    assert f"dig-a read {P} --as text --blocks" in out
    assert run("harness", "done", "book", "l57", "--report", str(report)) == 1
    assert f"dig-a read {P} --as text --blocks" in capsys.readouterr().err
    assert _build_items(unit)                                       # the refresh item reads the same condition

    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (json.loads(json.dumps(ANSWER)), {"model": "fake", "usage": None}))
    assert run("read", P, "--as", "text", "--blocks", "--reader", "vlm", "--no-tables") == 0
    assert R.unbuilt_pages("book", [3]) == {}
    assert not _build_items(unit)
    assert run("name", f"{P}/text", "--ours", "Page 127, its build") == 0
    capsys.readouterr()
    assert run("harness", "done", "book", "l57", "--report", str(report)) == 0, capsys.readouterr().err
    assert H.events("book")[-1].get("build") is True


@pytest.mark.build
def test_a_unit_accepted_before_is_not_failed_by_a_recheck_for_it(book, tmp_path, monkeypatch):  # noqa: F811
    _page_123(tmp_path)
    _accepted_before("l57")
    h, st, _ = H.state("book")
    unit = st["l57"]["unit"]
    assert st["l57"]["state"] == "done"
    assert not any("build of this page" in p for p in H.verify("book", unit, h))
    monkeypatch.setenv("DIGA_RECHECK_WORKERS", "1")
    r = H.recheck("book", h, st, lambda *a: None, full=True)
    assert r["failing"] == 0
    assert _build_items(unit)                                       # it catches up by the refresh list (CATCH_UP)
    assert H.CATCH_UP["build"] == ["build"]


@pytest.mark.build
def test_a_unit_accepted_under_the_build_is_held_to_it_at_a_recheck(book, tmp_path):  # noqa: F811
    _page_123(tmp_path)
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "l57", "at": lib.now(), "by": "test", "report": "new",
                                                     "build": True})
    h, st, _ = H.state("book")
    assert any("build of this page" in p for p in H.verify("book", st["l57"]["unit"], h))


@pytest.mark.build
def test_a_page_with_a_rough_layer_names_the_reread_that_works(book, tmp_path, monkeypatch, capsys):  # noqa: F811
    """anuario-es-1943 pdf 60, indisch-verslag-1940 pdf 1: the page's OCR text stands as pN/text, so `read pN --as text` refuses
    (read already); the refusal names the reread of that text as blocks."""
    from diga.element import Element
    report = _page_123(tmp_path)
    rough = Element(lib.Ref.parse(f"{P}/text"))
    rough.add_reading("text", [{"id": "text", "name": "text"}],
                      [{"id": "r001", "cells": {"text": "LIVESTOCK NUMBERS AND PRODUCTS"}}, {"id": "r002", "cells": {"text": "127"}}],
                      {"reader": "ocr"}, "test")
    assert R.unbuilt_pages("book", [3]) == {3: ["footnotes", "head", "table"]}
    assert run("harness", "done", "book", "l57", "--dry-run") == 1
    out = capsys.readouterr().out
    assert f"dig-a reread {P}/text --blocks --adopt" in out and f"dig-a read {P} --as text" not in out
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (json.loads(json.dumps(ANSWER)), {"model": "fake", "usage": None}))
    assert run("reread", f"{P}/text", "--blocks", "--no-tables", "--adopt", "the page's build") == 0
    assert R.unbuilt_pages("book", [3]) == {}
    assert run("name", f"{P}/text", "--ours", "Page 127, its build") == 0
    capsys.readouterr()
    assert run("harness", "done", "book", "l57", "--report", str(report)) == 0, capsys.readouterr().err


@pytest.mark.build
def test_a_page_that_is_one_text_counts_as_built(book, tmp_path, capsys):  # noqa: F811
    """tdc-fr-1867-1876-p1 pdf 9, 11, 13: a title or section page read line by line as its one part: its order is its lines and it
    nests nothing, so a build would restate it. With a second part beside it the order between them is unknown: refused."""
    H.path("book").write_text(UNIT, encoding="utf-8")
    f = tmp_path / "text.csv"
    f.write_text("text\nTABLEAU DÉCENNAL\nDU COMMERCE DE LA FRANCE\n1867 À 1876\n", encoding="utf-8")
    assert run("import", f"{P}/text", str(f), "--kind", "text", "--method", "typed by hand") == 0
    assert R.unbuilt_pages("book", [3]) == {}
    assert not _build_items(H.load("book")["unit"][1])
    f = tmp_path / "t.csv"
    f.write_text("label,n\nFrance,12\n", encoding="utf-8")
    assert run("import", f"{P}/t01", str(f), "--method", "typed by hand") == 0
    assert R.unbuilt_pages("book", [3]) == {3: ["t01", "text"]}
    assert run("harness", "done", "book", "l57", "--dry-run") == 1
    assert f"dig-a reread {P}/text --blocks --adopt" in capsys.readouterr().out
