"""R68: the faithful record is asked at hand-in, not only listed for refresh (seen on fao-crops-1949 pdf 105, 2026-11-15: a fresh
table handed in with column ids of the agent's own (date_prewar, num_1945_46), no printed header, and EUROPE stored as a data row)."""
import pytest

from diga import cli, harness as H, refresh
from diga.element import Element
from diga.lib import Ref
from tests.test_placement import PLACED, run
from tests.test_runner import book  # noqa: F401


def _table(tmp_path, text, ref="book/p1/t9"):
    f = tmp_path / "t.csv"
    f.write_text(text.replace("|", ","), encoding="utf-8")
    assert run("import", ref, str(f), "--method", "typed") == 0
    return Element(Ref.parse(ref))


TYPED = "label|date|num|label_fr\nEUROPE|||EUROPE\nAlbania|1938|54|Albanie\nAustria|1938|246|Autriche\nBelgium|1939|245|Belgique\n"


@pytest.mark.faithful
def test_a_table_with_no_printed_header_or_with_unsaid_heading_lines_is_refused_at_hand_in(book, tmp_path):
    H.path("book").write_text(PLACED.replace("placed = true\n", ""), encoding="utf-8")
    el = _table(tmp_path, TYPED)
    got = [g for g in refresh.faithful_items("book", [1]) if "/t9" in g]
    assert any("no printed header recorded" in g for g in got) and any("no figure and no row role" in g and "r001" in g for g in got)
    h = H.load("book")
    unit = next(u for u in h["unit"] if u["id"] == "t7")
    assert any("no printed header recorded" in p for p in H.verify("book", unit, h, fresh=True))
    assert not any("no printed header recorded" in p for p in H.verify("book", unit, h, fresh=False))     # accepted before: refresh lists it
    assert run("role", "book/p1/t9/r001", "--as", "section", "--wide") == 0
    assert run("header", "book/p1/t9", "--set", "^1 Continent and country = label", "--set", "^1 Date = date",
               "--set", "^1 Thousands - Milliers = num", "--set", "^1 Continents et pays = label_fr") == 0
    assert [g for g in refresh.faithful_items("book", [1]) if "/t9" in g] == []


@pytest.mark.faithful
def test_a_table_printed_with_no_column_head_says_so(book, tmp_path):
    el = _table(tmp_path, "label|a|b\nBread|12|13\nMeat|22|23\nMilk|5|6\n")
    assert any("no printed header" in g and "/t9" in g for g in refresh.faithful_items("book", [1]))
    assert run("header", "book/p1/t9", "--none", "a list of three lines under the article, no head printed") == 0
    assert [g for g in refresh.faithful_items("book", [1]) if "/t9" in g] == []
