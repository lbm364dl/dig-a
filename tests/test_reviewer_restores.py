"""R122: a reviewer's chosen value for a held cell is evidence. Taking the suggested value in the viewer (local or online) restores
the cell as a checked claim does (R82, R92): the value is the chosen one wherever restored values count, the text keeps the print's
form, and the record says it rests on a person's reading. Real case: tabgencom-fr-1928-p1 p90/exp r034 cs_val printed `1.3?0`,
reviewer justin took 1.300 online (i032, event n162: a decision with no `settles`, read so by the read rule)."""
import pytest

from diga import cli, lib, settles, viewer
from diga.element import Element, with_restored

CSV = "label,cg_qty,cg_val,cs_qty,cs_val\nPapiers,1.729,1.300,1.729,1.3?0\nCartons,24,554,24,554\n"
TAKES = "a reviewer takes 1.300 (the suggested value) in the viewer"


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text(CSV)
    assert cli.main(["import", "book/p1/exp", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/exp"))
    # as the unit left it: held, the CG twin's value suggested for a person (decision with no claim)
    iid = el.issue("r001", "cs_val", "Papiers CS valeurs: printed 1.3?0, middle digit damaged", "agent", found_by="reader")["id"]
    el.decide(iid, "Held as it was, the twin's 1.300 kept as the suggestion, for a person", "agent", use="1.300",
              why=["damaged"], evidence=["elsewhere"])
    return el, iid


def restored(el):
    return with_restored(el.state(), el)["restored"]


def _printed_again():
    """The same figure printed again in another table of the book: what `same:` means (judge 1725: the CG column of the same line is
    another statistic, often equal; a `same:` naming it is refused)."""
    Element(lib.Ref.parse("book/p1/recap")).add_reading(
        "table", [{"id": "label", "name": "label"}, {"id": "v", "name": "v"}], [{"id": "r001", "cells": {"label": "Papiers", "v": "1.300"}}],
        {"reader": "vlm", "model": "test"}, "test")
    return "same:p1/recap/r001/v"


def test_a_take_recorded_before_r122_restores_by_the_read_rule(table, capsys):
    el, iid = table
    # exactly what the online import wrote on 2026-11-23 (no settles): read as a person's reading, no event rewritten
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"])
    n = len(el.events())
    st = el.state()
    shown = with_restored(st, el)
    assert shown["rows"]["r001"]["cs_val"] == "1.300" and shown["printed"][("r001", "cs_val")] == "1.3?0"
    assert st["rows"]["r001"]["cs_val"] == "1.3?0"            # the text keeps what the print shows
    p = shown["restored"][("r001", "cs_val")]["settles"][0]
    assert p["kind"] == "person" and p["by"] == "reviewer justin" and p["held"] == "1.3?0"
    assert settles.restored(el, st, "r001", "cs_val") == "1.300"
    assert "read at the print by a person (reviewer justin" in settles.say(p)
    assert len(el.events()) == n
    # nobody is asked about it: not held, not a doubt to check; listed as restored, by a reviewer
    att = viewer.attention("book", 1, with_comments=False)
    assert not [e for e in att["entries"] if e.get("kind") == "held" or (e.get("kind") == "doubt" and e.get("id") == iid
                                                                          and not e.get("restored"))]
    rs = [e for e in att["restored"] if e.get("id") == iid]
    assert rs and rs[0]["person"]["by"] == "reviewer justin"
    v = viewer.element_view("book/p1/exp")           # the card and the table: restored, by a reviewer
    assert v["restored"]["r001|cs_val"]["person"]["by"] == "reviewer justin" and v["restored"]["r001|cs_val"]["use"] == "1.300"
    assert "r001|cs_val" not in v["held"]
    # the agent's views count it settled
    capsys.readouterr()
    assert cli.main(["issues", "book/p1"]) == 0
    assert "restored by a person's reading" in capsys.readouterr().out
    assert cli.main(["show", "book/p1/exp"]) == 0
    out = capsys.readouterr().out
    assert "open issue (0" in out and "r001/cs_val 1.300 by a person's reading" in out


def test_the_export_carries_the_value_and_says_a_person_read_it(table, tmp_path):
    el, iid = table
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"])
    out = tmp_path / "x.csv"
    assert cli.main(["export", "book/p1/exp", "--out", str(out)]) == 0
    assert "1.729,1.300,1.729,1.300" in out.read_text()
    st = (tmp_path / "x.csv.status.csv").read_text()
    assert "restored by a person who read the print (R122; the print shows '1.3?0')" in st


def test_the_viewer_take_writes_the_persons_reading(table):
    el, iid = table
    res = viewer.settle_cell("book", {"ref": "book/p1/exp", "row": "r001", "col": "cs_val", "action": "use", "value": "1.300",
                                      "by": "reviewer anna"})
    assert res["decided"] == [iid]
    ev = [e for e in el.events() if e["event"] == "decide"][-1]
    assert ev["settles"][0]["kind"] == "person" and ev["settles"][0]["by"] == "reviewer anna" and ev["settles"][0]["held"] == "1.3?0"
    assert restored(el)[("r001", "cs_val")]["use"] == "1.300"
    # dig-a check does not close it 'closes now': the doubt is the restoration
    assert cli.main(["check", "book/p1/exp"]) in (0, 1)
    assert el.state()["issues"][iid]["open"] and ("r001", "cs_val") in restored(el)


def test_nothing_overrides_a_persons_reading_in_silence(table, capsys):
    el, iid = table
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"])
    with pytest.raises(lib.DigaError, match="R122"):
        el.decide(iid, "the twin proves nothing", "agent", use="1.390")
    with pytest.raises(lib.DigaError, match="R122"):
        settles.check(el, el.state(), "r001", "cs_val", "1.390", "same:r001/cg_val")
    with pytest.raises(lib.DigaError, match="no claim an agent gives"):
        settles.check(el, el.state(), "r001", "cs_val", "1.300", "person:justin")
    # the same value with a claim: both kept
    with pytest.raises(lib.DigaError, match="no sum of the line dig-a believes makes one the total of the other"):
        settles.check(el, el.state(), "r001", "cs_val", "1.300", "same:r001/cg_val")          # the twin column is no `same:` (judge 1725)
    el.decide(iid, "the same is printed in the recapitulation", "agent", use="1.300",
              settles=[settles.check(el, el.state(), "r001", "cs_val", "1.300", _printed_again())])
    kinds = [s["kind"] for s in restored(el)[("r001", "cs_val")]["settles"]]
    assert kinds == ["same", "person"]          # the checked claim named first (judge cfaa)
    # a disagreement raised for a person brings the ? back until a person settles it
    assert cli.main(["flag", "book/p1/exp/r001/cs_val", "--why", "other", "--reason", "the sum of the column wants 1.390"]) == 0
    assert ("r001", "cs_val") not in restored(el)


def test_a_new_reading_of_another_figure_takes_it_back_to_a_person(table):
    el, iid = table
    el.decide(iid, TAKES, "reviewer justin", use="1.300", evidence=["close-look"])
    el.correct("r001", "cs_val", "1.390", "agent", "read again at 600 dpi", seen="1.390")
    assert ("r001", "cs_val") not in restored(el)
