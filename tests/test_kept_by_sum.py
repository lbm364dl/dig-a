"""tdc-fr-1867-1876-p1 c193 (pdf 154): `readings --settle-strong --apply` closed five check:pin doubts ('two engines read 1,011,629
where 1,044,629 is settled') with the sum r003 + r004 + r005 = r006 that closes only with the cell's value; the next `dig-a check`
raised the same five again (same cells, same values, same OCR token), and again after the next settle. A doubt closed with the value
kept and a sum as what it rests on is a settled question while the cell and the sum's figures read as they did."""
from diga import facts
from diga.element import Element
from diga.lib import Ref
from test_diga import library, run  # noqa: F401  (the fixture)

LINES = """Allemagne | 706,147
Belgique | 288,957
Autres pays | 49,525
TOTAUX | 1,044,629
"""
PIN = {"token": "1,011,629", "ink": None, "box": [479.9, 288.8, 518.7, 294.6]}
REASON = "two engines read '1,011,629' where '1,044,629' is settled"


def _closed_by_sum(tmp_path):
    f = tmp_path / "t.lines"
    f.write_text(LINES)
    assert run("import", "book/p154/table", str(f), "--lines", "--columns", "pays,1869", "--method", "typed from the print") == 0
    el = Element(Ref.parse("book/p154/table"))
    iss = el.issue("r004", "1869", REASON, "dig-a check", found_by="check:pin", detail=PIN)
    fact = facts.build(el, el.state(), "r004", "1869", "kept", "1,044,629", {"relation": ["r001/1869 + r002/1869 + r003/1869 = r004/1869"]})
    el.resolve(iss["id"], "closes now", "settle", note="R132 arithmetic: closes only with it", evidence=["column-sum"], fact=fact)
    return el, iss["id"]


def test_a_doubt_a_sum_closed_with_the_value_kept_is_not_raised_again(library, tmp_path):
    el, first = _closed_by_sum(tmp_path)
    assert el.state()["issues"][first]["outcome"] == "closes now"
    assert el.issue("r004", "1869", REASON, "dig-a check", found_by="check:pin", detail=PIN) is None
    assert [i for i in el.state()["issues"].values() if i["open"]] == []


def test_it_is_asked_again_once_a_figure_of_the_sum_changed(library, tmp_path):
    el, first = _closed_by_sum(tmp_path)
    el.correct("r002", "1869", "288,951", "test", "a look at the print", "288,951")
    again = el.issue("r004", "1869", REASON, "dig-a check", found_by="check:pin", detail=PIN)
    assert again and again["id"] != first


def test_a_check_closing_a_doubt_by_itself_still_leaves_it_to_be_asked_again(library, tmp_path):
    """'closes now' with no kept value and sum on it (a check that found its sum closing after a correction) settles nothing."""
    f = tmp_path / "t.lines"
    f.write_text(LINES)
    assert run("import", "book/p154/table", str(f), "--lines", "--columns", "pays,1869", "--method", "typed from the print") == 0
    el = Element(Ref.parse("book/p154/table"))
    iss = el.issue("r004", "1869", REASON, "dig-a check", found_by="check:pin", detail=PIN)
    el.resolve(iss["id"], "closes now", "dig-a check", note="the sum closes now")
    assert el.issue("r004", "1869", REASON, "dig-a check", found_by="check:pin", detail=PIN)
