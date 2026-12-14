"""c011 (tdc-fr-1867-1876-p1, run 20261125T104242-step-be1a): an import of restructured lines (53 -> 46 rows) adopted as the base left the
agents' doubts and holds on the old line numbers, now other lines: ~40 commands to close by hand on pdf 56. A doubt follows its line
through an adopt; a line the adopted reading has no counterpart for has its doubts closed as superseded, saying which line it was.
Adopts recorded before (no issues_follow) are read as they were."""
import pytest

from diga import lib
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)


def test_doubts_follow_their_lines_through_an_adopt(library, tmp_path):
    el = Element(lib.Ref.parse("book/p1/t7"))
    on_west = el.issue("r003", "rice", "under a blot", "agent", found_by="reader", why=["smudge"])
    el.decide(on_west["id"], "75 or 76", "agent", use="75")
    on_batavia = el.issue("r002", "rice", "faint", "agent", found_by="reader", why=["faint"])
    f = tmp_path / "t7b.csv"            # Batavia left out: West-Java is now line 2
    f.write_text("region,maize,rice,cassava\nBantam,120,30,7\nWest-Java,320,75,15\n", encoding="utf-8")
    assert run("import", "book/p1/t7", str(f), "--method", "typed by hand", "--adopt", "the page has two lines") == 0
    st = el.state()
    assert st["rows"]["r002"]["region"] == "West-Java"
    w = st["issues"][on_west["id"]]
    assert w["open"] and w["row"] == "r002" and w["use"] == "75"          # still on West-Java's line
    assert st["suggestions"][("r002", "rice")]["value"] == "75"
    b = st["issues"][on_batavia["id"]]
    assert not b["open"] and b["outcome"] == "superseded"
    note = [e for e in el.events() if e["event"] == "resolve" and e["issue"] == on_batavia["id"]][-1]["note"]
    assert "r002 'Batavia'" in note and "no counterpart" in note
    adopt = [e for e in el.events() if e["event"] == "adopt"][-1]
    assert adopt["issues_follow"] and adopt["unmatched"] == ["r002"]



def test_c007_a_vote_goes_on_when_its_correction_closed_another_doubt_of_the_cell(library, monkeypatch):
    """tdc p28/p29: the vote took its list of open doubts once; correcting a cell for the first closed the second doubt of the same
    cell, and resolving that one stopped the page ('has no open issue')."""
    from diga import aligned, cli
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.issue("r002", "maize", "reading a has '200' here", "agent", found_by="disagreement:a")
    el.issue("r002", "maize", "reading b has '200' here", "agent", found_by="disagreement:b")
    monkeypatch.setattr(aligned, "align", lambda el, st, *a, **k: {"spine": {"rows": list(st["rows"])}})
    monkeypatch.setattr(aligned, "plain_readers", lambda al, i: {"a", "b", "c"})
    monkeypatch.setattr(Element, "readings_of_cell", lambda self, r, c, st=None: {"a": "200", "b": "200", "c": "260"})
    real = Element.reading
    monkeypatch.setattr(Element, "reading", lambda self, rid: {"method": {"reader": "vlm"}} if rid in "abc" else real(self, rid))
    stood, changed, left = cli._vote(el, "agent")
    assert changed == 1 and el.state()["rows"]["r002"]["maize"] == "200"
    assert not [i for i in el.open_issues() if i.get("row") == "r002"]


@pytest.mark.parametrize("held", [{"a": "2", "b": "2"}, {}])
def test_a_vote_on_readings_that_differ_from_the_table_only_by_a_key_agrees(library, monkeypatch, held):
    """The readings and the table print the same figure; the readings hold a key the table does not, or the table holds one they are
    silent on: the vote agrees with the table and corrects nothing."""
    from diga import aligned, cli
    el = Element(lib.Ref.parse("book/p1/t7"))
    v = el.state()["rows"]["r002"]["maize"]
    iss = el.issue("r002", "maize", f"reading a has '{v}' here", "agent", found_by="disagreement:a")
    monkeypatch.setattr(aligned, "align", lambda el, st, *a, **k: {"spine": {"rows": list(st["rows"])}})
    monkeypatch.setattr(aligned, "plain_readers", lambda al, i: {"a", "b", "c"})
    monkeypatch.setattr(aligned, "held_said", lambda al, r, c: held)
    if not held:
        monkeypatch.setattr(Element, "keys", lambda self, st=None: {("r002", "maize"): "2"})
    monkeypatch.setattr(Element, "readings_of_cell", lambda self, r, c, st=None: {"a": v, "b": v, "c": "999"})
    real = Element.reading
    monkeypatch.setattr(Element, "reading", lambda self, rid: {"method": {"reader": "vlm"}} if rid in "abc" else real(self, rid))
    stood, changed, left = cli._vote(el, "agent")
    assert (stood, changed) == (1, 0)
    assert el.state()["issues"][iss["id"]]["outcome"] == "agreed by vote" and el.state()["rows"]["r002"]["maize"] == v


def test_readings_that_differ_only_by_a_key_one_of_them_holds_are_one_print(library, monkeypatch):
    from diga import aligned, cli
    el = Element(lib.Ref.parse("book/p1/t7"))
    v = el.state()["rows"]["r002"]["maize"]
    iss = el.issue("r002", "maize", f"reading a has '{v}' here", "agent", found_by="disagreement:a")
    monkeypatch.setattr(aligned, "align", lambda el, st, *a, **k: {"spine": {"rows": list(st["rows"])}})
    monkeypatch.setattr(aligned, "plain_readers", lambda al, i: {"a", "b"})
    monkeypatch.setattr(aligned, "held_said", lambda al, r, c: {"a": "1)"})
    monkeypatch.setattr(Element, "readings_of_cell", lambda self, r, c, st=None: {"a": v, "b": v})
    real = Element.reading
    monkeypatch.setattr(Element, "reading", lambda self, rid: {"method": {"reader": "vlm"}} if rid in "ab" else real(self, rid))
    assert cli._vote(el, "agent")[:2] == (1, 0)
    assert el.state()["issues"][iss["id"]]["outcome"] == "not a difference"
