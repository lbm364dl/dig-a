"""R153: every entry of a page's attention list says who it waits on (a person, an agent, nobody) and why; "To check", the page's
counts, the book's to-check tally and the review count hold only what waits on a person.

The cases in tests/data/asked/cases.json are real entries cut from the library (tdc-fr-1867-1876-p1 pdf 22, 34, 56, 70, 120 and
mappas-brasil-1841-42 pdf 68, 69, 103, 187; tdc pdf 130, 151; tabgencom-fr-1928-p1 pdf 73, 78; fao-crops-1949 pdf 35): each with the issue it rests on and the class it was given. On pdf 22 an agent's
working value with its reason (r036 moy_1867_1876 5,214, r038 1873 6,374, r039 1874 684,900, the held r035 1873 232) is a person's to
confirm, counted apart from the work (judge 1145: of 239 such values a person later answered, 55 differ); a doubt whose value to use is
the unread digits again (r002 moy_1857_1866 '3?8', r036 moy_1857_1866 '3,3?1') is no figure and is a person's work. A misprint an agent
states in words only (pdf 56 r039 1868) is for information."""
import json
from pathlib import Path

import pytest

from diga import asked, facts, viewer
from diga import lib
from diga.element import Element
from test_diga import library, run  # noqa: F401  (the fixture)

CASES = json.loads((Path(__file__).parent / "data" / "asked" / "cases.json").read_text(encoding="utf-8"))
OUT = ("waits_on", "group", "working", "working_why")


def _input(e):
    keep = {k: v for k, v in e.items() if k not in OUT}
    if not e.get("for_agent"):
        keep.pop("waits_why", None)
    return keep


@pytest.mark.parametrize("c", CASES, ids=[f"{c['entry']['group']}:{c['from']}" for c in CASES])
def test_each_real_entry_is_classed_by_the_rule_of_its_kind(c):
    got = asked.of_entry(_input(c["entry"]), c["issue"] or {}, settles_itself=c["settles_itself"], checked=c["checked"])
    assert (got["group"], got["waits_on"]) == (c["entry"]["group"], c["entry"]["waits_on"])
    assert got["waits_on"] == asked.GROUPS[got["group"]][0] and got["waits_why"]


def _case(where):
    return next(c for c in CASES if c["from"] == where)


def test_tdc_pdf_22_an_agents_working_value_is_to_confirm_and_the_unread_digits_are_work():
    for where, value in (("tdc-fr-1867-1876-p1 pdf 22 table r036/moy_1867_1876", "5,214"), ("tdc-fr-1867-1876-p1 pdf 22 table r038/1873", "6,374"),
                         ("tdc-fr-1867-1876-p1 pdf 22 table r039/1874", "684,900")):
        c = _case(where)
        got = asked.of_entry(_input(c["entry"]), c["issue"])
        assert got["waits_on"] == "person" and got["group"] == "unproved" and got["working"] == value and got["working_why"]
        assert asked.confirm(got) and not asked.work(got)
    for where in ("tdc-fr-1867-1876-p1 pdf 22 table r002/moy_1857_1866", "tdc-fr-1867-1876-p1 pdf 22 table r036/moy_1857_1866"):
        c = _case(where)
        got = asked.of_entry(_input(c["entry"]), c["issue"])
        assert got["waits_on"] == "person" and got["group"] == "untold" and "?" in got["working"] and asked.work(got) and not asked.confirm(got)


def test_a_doubt_kept_as_read_with_no_value_given_uses_the_value_it_holds():
    """tdc pdf 34 r017 moy_1857_1866: decided, no --use: the value to use is the one recorded (184,279,502), a working value."""
    i = {"found_by": "disagreement:vlm-ac25fdae", "decision": "no sum covers the 1857-1866 mean; the print leaves 5 or 8", "use": None}
    got = asked.of("doubt", i, value="184,279,502", decision=i["decision"])
    assert got["group"] == "unproved" and got["working"] == "184,279,502"
    assert asked.of("doubt", {**i, "decision": None}, value="184,279,502")["group"] == "open"
    assert asked.of("doubt", {**i, "use": ""}, value="184,279,502")["group"] == "untold"


def test_what_asks_a_person_even_with_a_value():
    i = {"found_by": "reader", "decision": "1.300 maybe", "use": "1.300"}
    assert asked.of("doubt", {**i, "confidence": "low"}, value="1.3?0")["group"] == "low"
    assert asked.of("doubt", {**i, "found_by": "disagreement:overruled"}, value="403")["group"] == "overruled"
    assert asked.of("doubt", {**i, "waits_on": [{"ref": "book/p9"}]}, value="1.3?0")["waits_on"] == "agent"
    assert asked.of("doubt", i, value="1.3?0", settles_itself=True)["group"] == "agent-settles"
    assert asked.of("doubt", i, value="1.3?0", route=asked.AGENT, route_why="no agent has looked")["group"] == "first-look"
    assert asked.of("doubt", i, value="1.3?0", restored=True)["group"] == "restored"
    assert asked.of("doubt", i, value="1.3?0", limit=True)["group"] == "limit"
    assert asked.of("doubt", i, value="1.3?0", done=True)["group"] == "decided"


def test_comments_wait_on_whoever_acts_next():
    assert asked.of("comment", comment_state="answered")["waits_on"] == "person"
    assert asked.of("comment", comment_state="saved")["waits_on"] == "person"
    assert asked.of("comment", comment_state="approval")["waits_on"] == "person"
    for s in ("waiting", "working", "coordinator", "sent"):
        assert asked.of("comment", comment_state=s)["group"] == "comment-agent"
    assert asked.of("comment", comment_state="closed")["waits_on"] == "nobody"


def test_a_misprint_is_for_information_only_with_evidence_dig_a_checks(monkeypatch):
    """tdc pdf 34 r016 1873 (check:sum) and r017 moy_1867_1876 (a relation the agent recorded) against pdf 56 r039 1868 (a sum said in
    words only: '76.307 … as 76,307 the countries add to TOTAUX 151,077')."""
    assert asked.misprint_checked(None, {}, {"found_by": "check:sum"})
    assert asked.misprint_checked(None, {}, {"found_by": "check:unclaimed"}) is None
    words = _case("tdc-fr-1867-1876-p1 pdf 56 table r039/1868")["issue"]
    assert asked.misprint_checked(None, {}, words) is None
    rel = {"found_by": "decide", "fact": {"evidence": [{"kind": "relation", "expr": "r017/1867 + r017/1868 - 2*r017/moy = -1"}]}}
    monkeypatch.setattr(facts, "relation", lambda *a, **k: {})
    assert "r017/1867" in asked.misprint_checked(None, {}, rel)

    def broken(*a, **k):
        raise lib.DigaError("does not hold")
    monkeypatch.setattr(facts, "relation", broken)
    assert asked.misprint_checked(None, {}, rel) is None
    assert asked.of("misprint", checked="x")["waits_on"] == "nobody"
    assert asked.of("misprint")["group"] == "misprint-unchecked" and asked.of("misprint")["waits_on"] == "nobody"


def test_a_page_its_unit_has_not_worked_waits_on_that_units_agent():
    e = {"kind": "line", "waits_on": "person"}
    assert asked.unworked(e, ("imp-200-203", "todo"))["group"] == "unit"
    assert "being worked on" in asked.unworked(e, ("imp-200-203", "claimed"))["waits_why"]
    assert asked.unworked(e, None) == {}
    assert asked.unworked({"kind": "comment", "waits_on": "person"}, ("u", "todo")) == {}
    assert asked.unworked({"kind": "doubt", "waits_on": "nobody"}, ("u", "todo")) == {}


def _att():
    viewer._ATT_EL.clear()
    return viewer.attention("book", 1, with_comments=False)


def test_the_page_and_book_counts_hold_only_what_waits_on_a_person(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    a = el.issue("r001", "maize", "blurred", "agent", found_by="reader")
    el.decide(a["id"], "the crop shows a 1 or a 7 at the first place; 120 as the readings have it", "agent", use="120")
    b = el.issue("r002", "rice", "blurred", "agent", found_by="reader")
    el.decide(b["id"], "first digit not told", "agent", use="?5")
    c = el.issue("r003", "rice", "blurred", "agent", found_by="reader")
    d = el.issue("r001", "rice", "blurred", "agent", found_by="reader")
    el.decide(d["id"], "the column sum gives 30", "agent", use="30")          # a sum said to close, no claim: the agent's to record
    att = _att()
    by = {e.get("id"): e for e in att["entries"] if e["kind"] == "doubt"}
    assert by[a["id"]]["waits_on"] == "person" and by[a["id"]]["group"] == "unproved" and by[a["id"]]["working"] == "120"
    assert by[b["id"]]["group"] == "untold" and by[c["id"]]["group"] == "open"
    assert by[d["id"]]["waits_on"] == "agent" and by[d["id"]]["group"] == "agent-settles"
    person = [e for e in att["entries"] if e["waits_on"] == "person"]
    work = [e for e in person if e["group"] != "unproved"]
    assert att["total"] == len(work) == sum(att["counts"].values()) and att["counts"]["doubt"] == 2
    assert att["confirm_total"] == 1 and att["confirm"]["doubt"] == 1 and att["total"] + att["confirm_total"] == len(person)
    assert viewer._tocheck_count(att) == att["total"]
    assert att["groups"]["unproved"]["keys"] == [by[a["id"]]["key"]] and att["groups"]["unproved"]["waits_on"] == "person"
    assert att["waits"]["person"] == len(person)
    t = viewer.book_tocheck("book", wait=True)
    assert t["total"] == att["total"] and t["groups"]["unproved"]["n"] == 1 and t["waits"]["person"] == len(person)
    assert t["confirm_total"] == 1 and t["confirm_pages"] == {"1": 1}
    viewer._REVIEW_BOOK.clear()
    viewer._REVIEW_EL.clear()
    rv = viewer.review(slug="book")
    items = {it.get("id"): it for it in rv["items"] if it["kind"] == "doubt"}
    assert items[a["id"]]["group"] == "unproved" and items[c["id"]]["waits_on"] == "person"
    assert rv["asked"]["doubt"] == 2 and rv["confirm"]["doubt"] == 1 and rv["confirm"]["total"] == 1 and rv["counts"]["doubt"] == 4


def test_on_a_page_whose_unit_is_not_accepted_nothing_of_the_page_waits_on_a_person(library):
    from diga import harness as H
    from test_progress import HARNESS
    H.path("book").write_text(HARNESS, encoding="utf-8")
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.issue("r003", "rice", "blurred", "agent", found_by="reader")
    viewer._UNITS.clear()
    att = _att()
    assert att["total"] == 0 and all(e["waits_on"] != "person" for e in att["entries"])
    assert any(e["group"] == "unit" and "u1" in e["waits_why"] for e in att["entries"])
