"""R155: a reviewer answers "it cannot be told on this copy", keeping the digits that can be read. Real cells: tdc-fr-1867-1876-p1
pdf 22 (r002 moy_1857_1866 `3?8`, a broken thin glyph at a 600 dpi look; r039 moy_1857_1866 `53?,7??`, three thin stems alike;
r038 1873 `6,37?` with an agent's working value 6,374), which a reviewer answered online on 2026-11-30 with figures nobody can read
(388, 531,711, 6,374); and tabgencom-fr-1928-p1 p90/exp r034 cs_val `1.3?0` (the CG twin's 1.300 suggested)."""
import json

import pytest

from diga import asked, cli, lib, settles, viewer
from diga.aligned import Cells
from diga.element import Element, held_form_error, with_restored
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_online import _review

TDC = "label,moy_1857_1866,1873\nCoton,3?8,100\nLaine,\"53?,7??\",\"2,000\"\nSoie,\"531,711\",\"6,37?\"\nTotal,,\"8,474\"\n"


@pytest.fixture
def tdc(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "tdc", "--from", "test"]) == 0
    src = lib.source_dir("tdc") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    f = tmp_path / "t.csv"
    f.write_text(TDC)
    assert cli.main(["import", "tdc/p22/table", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("tdc/p22/table"))
    ids = {}
    ids["coton"] = el.issue("r001", "moy_1857_1866", "older mean, no sum reaches it", "agent", found_by="reader")["id"]
    el.decide(ids["coton"], "older mean, no sum reaches it; spécial p23 prints 388 (another statistic, not proof)", "agent", use="3?8")
    ids["laine"] = el.issue("r002", "moy_1857_1866", "three thin stems, all alike", "agent", found_by="reader")["id"]
    ids["laine2"] = el.issue("r002", "moy_1857_1866", "the stored 4 at [2] was not seen", "agent", found_by="decide")["id"]
    ids["soie"] = el.issue("r003", "1873", "last digit cut", "agent", found_by="reader")["id"]
    el.decide(ids["soie"], "the column's total suggests 6,374, unverified", "agent", use="6,374")
    return el, ids


def _settle(**kw):
    return viewer.settle_cell("tdc", {"ref": "tdc/p22/table", "by": "reviewer anna", **kw})


def _att(row, col):
    a = viewer.attention("tdc", 22, with_comments=False)
    pick = lambda es: [e for e in es if e.get("row") == row and e.get("col") == col]
    return pick(a["entries"]), pick(a.get("decided") or []), a


@pytest.mark.parametrize("now, form, differs, ok", [
    ("3?8", "3?8", False, True),
    ("388", "3?8", False, True),            # a digit the reviewer cannot read becomes ?
    ("531,711", "53?,7??", False, True),
    ("6,37?", "6,37?", False, True),
    ("6,374", "?", False, True),            # wholly unreadable, count not told
    ("6,374", "?,???", False, True),
    ("388", "3?9", False, False),           # a readable digit changed: a fix
    ("3?8", "358", False, False),           # no ?: as printed or fix
    ("3?8", "358?", False, False),          # count differs, not said
    ("388", "3?8?", False, False),
    ("388", "3?8?", True, True),
    ("3?8", "35?", False, False),           # reads a digit where the cell holds ?
    ("531,711", "53?.7??", False, False),   # separators as printed
    ("531,711", "53?,7?", True, True),      # the print shows another digit count, said so
    ("531,711", "59?,7?", True, False),     # ... but a digit the cell does not hold is a fix
    ("", "??", True, True),
    ("Coton", "?", False, False),           # no figure
])
def test_the_held_form_keeps_what_the_cell_holds(now, form, differs, ok):
    assert (held_form_error(now, form, differs) is None) == ok


def test_a_held_cell_answered_not_told_leaves_to_check(tdc):
    el, ids = tdc
    before, _d, _ = _att("r001", "moy_1857_1866")
    assert before and before[0]["waits_on"] == asked.PERSON and before[0]["group"] == "untold"
    res = _settle(row="r001", col="moy_1857_1866", action="untold", value="3?8", note="broken thin glyph")
    assert res["ok"] and res["untold"] == "3?8" and res["before"] is None and res["decided"] == [ids["coton"]]
    st = el.state()
    assert st["rows"]["r001"]["moy_1857_1866"] == "3?8"
    i = st["issues"][ids["coton"]]
    p = i["settles"][0]
    assert p["kind"] == "person" and p["untold"] and p["by"] == "reviewer anna" and p["note"] == "broken thin glyph" and p["held"] == "3?8"
    assert not any(s.get("kind") == "untold" for s in i["settles"])          # a person's answer, not the agent's 600 dpi claim
    left, done, _ = _att("r001", "moy_1857_1866")
    assert not left
    assert done and done[0]["waits_on"] == asked.NOBODY and done[0]["group"] == "decided"
    assert "could not tell it" in done[0]["waits_why"] and "3?8" in done[0]["waits_why"]
    shown = with_restored(st, el)
    assert shown["rows"]["r001"]["moy_1857_1866"] == "3?8"          # never a made-up figure


def test_a_figure_read_in_full_becomes_the_held_form_and_every_doubt_is_answered(tdc):
    el, ids = tdc
    el.issue("r003", "moy_1857_1866", "a reviewer read 531,711 online", "agent", found_by="person")
    res = _settle(row="r003", col="moy_1857_1866", action="untold", value="53?,7??", expect="531,711")
    assert res["before"] == "531,711"
    st = el.state()
    assert st["rows"]["r003"]["moy_1857_1866"] == "53?,7??"
    fix = [e for e in el.events() if e["event"] == "correct"][-1]
    assert fix["by"] == "reviewer anna" and fix["after"] == "53?,7??" and not fix.get("seen")
    # two doubts on one cell (r002): both answered
    res = _settle(row="r002", col="moy_1857_1866", action="untold", value="53?,7??")
    assert sorted(res["decided"]) == sorted([ids["laine"], ids["laine2"]])
    assert all(settles.stated(el.state()["issues"][x]["settles"]).startswith("a reviewer looked") for x in res["decided"])


def test_an_agents_working_value_is_kept_as_a_proposal_not_taken(tdc):
    el, ids = tdc
    left, _d, _ = _att("r003", "1873")
    assert left[0]["group"] == "unproved" and left[0]["working"] == "6,374"
    res = _settle(row="r003", col="1873", action="untold", value="6,37?")
    assert res["proposal"]["use"] == "6,374" and res["proposal"]["by"] == "agent"
    st = el.state()
    assert st["issues"][ids["soie"]]["use"] == "6,37?"
    assert st["issues"][ids["soie"]]["settles"][0]["proposal"]["use"] == "6,374"
    assert [e["verdict"] for e in el.events() if e["event"] == "suggestion"] == ["rejected"]
    assert with_restored(st, el)["rows"]["r003"]["1873"] == "6,37?"
    assert "6,374 proposed by agent was not taken" in settles.say(st["issues"][ids["soie"]]["settles"][0])


def test_a_sum_through_the_cell_settles_neither(tdc):
    """R82: the held form is no value: a sum it takes part in, with another cell in question, settles neither."""
    el, ids = tdc
    _settle(row="r003", col="1873", action="untold", value="6,37?")
    el.issue("r002", "1873", "2,000 or 2,100?", "agent", found_by="reader")
    st = el.state()
    with pytest.raises(lib.DigaError, match="two unknowns"):
        settles.check(el, st, "r002", "1873", "2,000", "sum:r004/1873=r001/1873+r002/1873+r003/1873")
    assert "not fully read" in Cells(el, st).in_question([], ("r003", "1873"))


def test_export_says_a_reviewer_looked(tdc, tmp_path):
    el, ids = tdc
    _settle(row="r001", col="moy_1857_1866", action="untold", value="3?8")
    out = tmp_path / "x.csv"
    assert cli.main(["export", "tdc/p22/table", "--out", str(out)]) == 0
    assert "3?8" in out.read_text()
    status = [r for r in out.with_name("x.csv.status.csv").read_text().splitlines() if "/r001," in r and "moy_1857_1866" in r][0]
    assert "a reviewer looked at the print: not told on this copy" in status and "R155" in status
    assert "restored" not in status.split(":")[0]


def test_refused_answers(tdc):
    el, ids = tdc
    with pytest.raises(viewer.Bad, match="changing a readable digit"):
        _settle(row="r003", col="moy_1857_1866", action="untold", value="53?,7?2")
    with pytest.raises(viewer.Bad, match="sure answer"):
        _settle(row="r001", col="moy_1857_1866", action="untold", value="3?8", confidence="low")
    with pytest.raises(viewer.Bad, match="now holds"):
        _settle(row="r001", col="moy_1857_1866", action="untold", value="3?8", expect="388")
    assert not [e for e in el.events() if e["event"] == "decide" and e["by"] == "reviewer anna"]


def test_answered_again_later(tdc):
    """Someone who finds another copy: a person reads the digit (fix), or an agent restores it with a claim dig-a checks; an agent's
    words alone do not override a person's answer."""
    el, ids = tdc
    _settle(row="r001", col="moy_1857_1866", action="untold", value="3?8")
    with pytest.raises(lib.DigaError, match="R122"):
        el.decide(ids["coton"], "388 likely", "agent", use="388")
    Element(lib.Ref.parse("tdc/p40/table")).add_reading(
        "table", [{"id": "label", "name": "label"}, {"id": "v", "name": "v"}], [{"id": "r001", "cells": {"label": "Coton", "v": "388"}}],
        {"reader": "vlm", "model": "test"}, "test")
    claim = settles.check(el, el.state(), "r001", "moy_1857_1866", "388", "same:p40/table/r001/v")
    el.decide(ids["coton"], "printed whole at p40", "agent", use="388", settles=[claim])
    assert with_restored(el.state(), el)["rows"]["r001"]["moy_1857_1866"] == "388"
    _settle(row="r001", col="moy_1857_1866", action="fix", value="388")
    st = el.state()
    assert st["rows"]["r001"]["moy_1857_1866"] == "388" and st["issues"][ids["coton"]]["outcome"] == "corrected"


def test_nothing_printed_there(tdc):
    el, ids = tdc
    res = _settle(row="r001", col="1873", action="fix", value="", nothing=True)
    assert res["nothing"] and el.state()["rows"]["r001"]["1873"] == ""
    with pytest.raises(viewer.Bad, match="as printed"):
        _settle(row="r001", col="1873", action="fix", value="", nothing=True)
    with pytest.raises(viewer.Bad, match="say what the print reads"):
        _settle(row="r002", col="1873", action="fix", value="")


def test_another_book_tabgencom(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "tabgencom", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text("label,cg_qty,cg_val,cs_qty,cs_val\nPapiers,1.729,1.300,1.729,1.3?0\n")
    assert cli.main(["import", "tabgencom/p90/exp", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("tabgencom/p90/exp"))
    iid = el.issue("r001", "cs_val", "printed 1.3?0, middle digit damaged", "agent", found_by="reader")["id"]
    el.decide(iid, "the twin's 1.300 kept as the suggestion, for a person", "agent", use="1.300")
    res = viewer.settle_cell("tabgencom", {"ref": "tabgencom/p90/exp", "row": "r001", "col": "cs_val", "action": "untold", "value": "1.3?0",
                                           "by": "viewer"})
    assert res["proposal"]["use"] == "1.300"
    st = el.state()
    assert with_restored(st, el)["rows"]["r001"]["cs_val"] == "1.3?0"
    assert "an unnamed reviewer" in settles.say(st["issues"][iid]["settles"][0])


# ---- online (R48): the same answer as a reviewer's write, brought in by `dig-a reviews pull` ----------------------------------

def _book_held():
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.correct("r002", "maize", "2?0", "an agent", "middle digit damaged", seen="2?0")
    iid = el.issue("r002", "maize", "middle digit damaged", "agent")["id"]
    el.decide(iid, "the column total suggests 200, unverified", "agent", use="200")
    return el, iid


def test_pull_brings_in_an_online_untold(library, tmp_path):
    from diga import online
    el, iid = _book_held()
    nc = tmp_path / "nc"
    base = {"kind": "settle", "user": "anna", "page": 1, "ref": "book/p1/t7"}
    _review(nc, "20261130T100000000Z-anna-aaaaaa.json", **base, wid="w-aaaaaa", row="r002", col="maize", action="untold", value="2?0",
            held="2?0", issues=[iid], note="a blot")
    _review(nc, "20261130T100001000Z-anna-bbbbbb.json", **base, wid="w-bbbbbb", row="r003", col="rice", action="untold", value="7?",
            held="75", issues=[])
    _review(nc, "20261130T100002000Z-anna-cccccc.json", **base, wid="w-cccccc", row="r001", col="rice", action="untold", value="3?",
            held="30", issues=[])
    _review(nc, "20261130T100003000Z-anna-dddddd.json", kind="unsettle", user="anna", id="w-cccccc")
    _review(nc, "20261130T100004000Z-anna-eeeeee.json", **base, wid="w-eeeeee", row="r001", col="cassava", action="untold", value="7",
            held="7", issues=[])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    became = {r["file"][-11:-5]: r["became"] for r in online.ledger("book")}
    assert became["aaaaaa"]["untold"] == "2?0" and became["aaaaaa"]["proposal"]["use"] == "200"
    assert became["bbbbbb"]["before"] == "75"
    assert "cancelled" in became["cccccc"] and "skipped" in became["eeeeee"]
    st = el.state()
    assert st["rows"]["r002"]["maize"] == "2?0" and st["rows"]["r003"]["rice"] == "7?" and st["rows"]["r001"]["rice"] == "30"
    p = st["issues"][iid]["settles"][0]
    assert p["kind"] == "person" and p["untold"] and p["by"] == "reviewer anna" and p["note"] == "a blot"
    assert with_restored(st, el)["rows"]["r002"]["maize"] == "2?0"


def test_an_online_untold_on_a_cell_changed_since_is_kept_as_a_comment(library, tmp_path):
    from diga import online
    el, iid = _book_held()
    nc = tmp_path / "nc"
    _review(nc, "20261130T100000000Z-anna-aaaaaa.json", kind="settle", user="anna", page=1, ref="book/p1/t7", wid="w-aaaaaa", row="r002",
            col="maize", action="untold", value="2?0", held="260", issues=[iid])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    became = online.ledger("book")[0]["became"]
    assert "kept" in became
    c = [x for x in viewer.comments("book") if x["id"] == became["comment"]][0]
    assert "not told on this copy" in c["text"]


def test_the_online_page_answers_untold_and_the_pull_applies_it(library, tmp_path):
    import os
    import shutil
    import subprocess
    from pathlib import Path
    from diga import online
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    el, iid = _book_held()
    assert run("pin", "book/p1/t7") == 0
    out = tmp_path / "out"
    assert run("publish", str(out), "--no-images") == 0
    got = tmp_path / "got"
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "DIGA_TEST_HASH": online.hash_password("pw-anna-1")}
    r = subprocess.run(["node", str(root / "tests" / "online_untold.test.mjs"), str(out / "site" / "public"), str(out / "cloud"), str(got)],
                       capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0 and "untold online ok (with the attention list)" in r.stdout, r.stdout + r.stderr
    assert run("reviews", "pull", "--from", str(got)) == 0
    st = el.state()
    assert st["rows"]["r002"]["maize"] == "2?0" and st["rows"]["r003"]["rice"] == "7?"
    assert st["issues"][iid]["settles"][0]["untold"] and st["issues"][iid]["settles"][0]["proposal"]["use"] == "200"
    kinds = sorted(next(iter(b)) for b in (r["became"] for r in online.ledger("book")))
    assert kinds == ["cancelled", "settled", "settled", "takes_back"]
