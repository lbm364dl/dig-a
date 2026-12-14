"""R132, catch-up (R64) for the two rules of 2026-11-26: a sum does not overrule the print (refresh kind `print`) and a gap keeps
its record (refresh kind `gap`). Accepted units get both on their refresh list; both need an agent. On the real rows of
tabgencom-fr-1928-p1 (tests/data/r132/print_rows.json): p311/left r046 cs_net, held '9?1' and restored 971 on its sum where every
reading shows 931; p83-p84 exp TURQUIE, commerce spécial 20 over its TOTAUX with nothing recorded."""
from diga import harness as H, lib, refresh, settles
from test_r132_print import _fresh, book  # noqa: F401  (book is a fixture: the real rows)

HARNESS = """
[book]
slug = "book"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "u83"
title = "p83-p84"
pages = [83, 84]
[[unit]]
id = "u311"
title = "p311"
pages = [311]
"""


def _accepted():
    H.path("book").write_text(HARNESS, encoding="utf-8")
    for u in ("u83", "u311"):
        lib.append_jsonl(H.log_path("book"), lambda ex, u=u: {"event": "done", "unit": u, "at": lib.now(), "by": "test"})
    return {u["id"]: u for u in H.load("book")["unit"]}


def test_the_refresh_list_has_the_restorations_against_the_readings_and_the_gaps_nothing_records(book):
    el = book("p311/left")
    el.correct("r046", "cs_net", "9?1", "unit", "held", "9?1: middle digit faint")
    iid = el.issue("r046", "cs_net", "held: the print does not show every digit", "unit", why=["smudge"])["id"]
    stored = settles._check(el, el.state(), "r046", "cs_net", "971", "sum:r047/cs_net=r041/cs_net..r046")       # as it was taken before the rule
    el.decide(iid, "settled 971: sum claim checked", "triage", use="971", settles=[stored])
    _fresh()
    units = _accepted()
    assert H.CATCH_UP["sum_does_not_overrule_the_print"] == ["print"] and H.CATCH_UP["gap_on_record"] == ["gap"]
    assert {"print", "gap"} <= set(refresh.KINDS) and refresh.ITEM_SINCE["print"] == refresh.ITEM_SINCE["gap"] == 27 <= refresh.CHECKLIST
    item, = [it for it in refresh.checklist("book", units["u311"])["items"] if it["kind"] == "print"]
    assert item["where"] == "book/p311/left" and item["cells"] == [iid] and not item.get("mechanical")          # an agent looks: never dig-a's own
    assert "'9?1' to use 971: at that digit every reading of the cell reads otherwise (3: " in item["what"]
    assert "a sum says which figure is true, not which is printed" in item["why"] and "--crop" in item["fix"]
    gap, = [it for it in refresh.checklist("book", units["u83"])["items"] if it["kind"] == "gap"]
    assert gap["where"] == "book/p84/exp" and gap["cells"] == ["r039/cs_val"] and not gap.get("mechanical")
    assert "r039/cs_val prints 483 777, its 66 lines over p83/exp and p84/exp add to 483 797" in gap["what"]
    assert "a doubt on its total until someone explains it" in gap["why"] and "dig-a check book/p84/exp" in gap["fix"]
    # the other unit has neither
    assert not [it for it in refresh.checklist("book", units["u311"])["items"] if it["kind"] == "gap"]
    assert not [it for it in refresh.checklist("book", units["u83"])["items"] if it["kind"] == "print"]
