"""R46: element names: recorded through a command with their source, required by `harness done`, backfilled from the print, served."""
import pytest

from diga import lib, names
from diga.element import Element
from test_folio import library, run  # noqa: F401  (the fixture)


def test_name_is_recorded_with_its_source(library, capsys):
    assert run("name", "book/p1/t7", "--printed", "Table 7 · Production of maize") == 0
    st = Element(lib.Ref.parse("book/p1/t7")).state()
    assert st["name"] == "Table 7 · Production of maize" and st["name_src"] == "printed"
    assert run("name", "book/p1/t7", "--ours", "Maize, rice and cassava by region") == 0
    assert Element(lib.Ref.parse("book/p1/t7")).state()["name_src"] == "ours"
    assert run("name", "book/p1/t7", "--ours", "x" * 80) == 1                 # too long
    assert run("name", "book/p1/t7", "--ours", "t7") == 1                     # an id is not a name
    assert run("name", "book/p1/t7") == 0 and "Maize, rice" in capsys.readouterr().out
    assert names.coverage(["book"])["book"] == {"elements": 1, "printed": 0, "ours": 1}
    assert run("name", "book", "--missing") == 0 and "0 elements without a name" in capsys.readouterr().out


def test_viewer_serves_the_name(library):
    from diga import viewer
    run("name", "book/p1/t7", "--printed", "Table 7 · Production of maize")
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "odd", "--why", "faint") == 0
    assert viewer.element_view("book/p1/t7")["name"] == "Table 7 · Production of maize"
    assert viewer.summarize(Element(lib.Ref.parse("book/p1/t7")))["name_src"] == "printed"
    it = next(i for i in viewer.review()["items"] if i["kind"] == "doubt")
    assert it["name"] == "Table 7 · Production of maize" and it["element"] == "t7"


@pytest.mark.parametrize("lines, want", [
    (["32", "CROPS — RECOLTES", "TABLE 6. - WHEAT"], "Table 6 · Wheat"),
    (["— 336 —", "TABLEAU 96 (fin).", "Café. — SUPERFICIE, PRODUCTION ET RENDEMENT PAR HA.", "PAYS"],
     "Tableau 96 (fin) · Café — superficie, production et…"),
    (["CROPS — RECOLTES", "TABLE 20. - DRY BEANS | TABLEAU 20. - HARICOTS SECS"], "Table 20 · Dry beans"),
])
def test_caption_rule(lines, want):
    caps = names._captions(lines)
    assert names._caption_name(caps[0]) == want


def test_role_names_and_footnote_marks():
    st = {"rows": {"r1": {"key": "(1)", "text": "a"}, "r2": {"key": "(4)", "text": "b"}}}
    assert names.role_name("footnotes", st) == "Footnotes (1)–(4)"
    assert names.role_name("head", {"rows": {}}) == "Page heading"
    assert names.role_name("t12", {"rows": {}}) is None
    assert names._proper("TRIPOLITAINE ET CYRÉNAÏQUE") == "Tripolitaine et Cyrénaïque"


def test_backfill_names_the_sure_ones_and_done_requires_names(library, capsys, tmp_path):
    f = tmp_path / "head.txt"
    f.write_text("32\nTABLE 7. - MAIZE\n", encoding="utf-8")
    assert run("import", "book/p1/head", str(f), "--method", "typed", "--kind", "text") == 0
    assert run("retire", "book/p1/t7", "--reason", "the test reads it again as crops") == 0
    f0 = tmp_path / "crops.csv"
    f0.write_text("region,maize\nBantam,120\n", encoding="utf-8")
    assert run("import", "book/p1/crops", str(f0), "--method", "typed") == 0
    assert run("name", "book", "--backfill") == 0
    cr = Element(lib.Ref.parse("book/p1/crops")).state()
    assert cr["name"] == "Table 7 · Maize" and cr["name_src"] == "printed"
    assert Element(lib.Ref.parse("book/p1/head")).state()["name"] == "Page heading"
    ev = Element(lib.Ref.parse("book/p1/crops")).events()[-1]
    assert ev["event"] == "name" and ev["source"] == "backfill-v1:caption" and ev.get("auto")
    run("name", "book", "--backfill")                                         # named ones are left alone
    assert sum(e["event"] == "name" for e in Element(lib.Ref.parse("book/p1/crops")).events()) == 1
    # the done gate: an unnamed element on a unit's pages, only for a unit being finished now
    from diga import harness as H
    f2 = tmp_path / "t8.csv"
    f2.write_text("region,x\nA,1\n", encoding="utf-8")
    assert run("import", "book/p1/t8", str(f2), "--method", "typed") == 0
    h = {"done": {"coverage_no_unheld_lines": False, "no_open_issues_without_decision": False}}
    unit = {"id": "u1", "pages": [1]}
    assert any("book/p1/t8 has no name" in p for p in H.verify("book", unit, h, fresh=True))
    assert not any("has no name" in p for p in H.verify("book", unit, h))   # a recheck of old work is not failed on it
