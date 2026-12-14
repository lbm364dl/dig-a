"""A printed line no part holds has one definition, the page's coverage by place: hand-in refuses it, the refresh list asks it, the
viewer's page list, review list and scan show it. fao-crops-1955 pdf 20 and 46 (2026-12-09): the pin's own list of lines no cell holds
put a French West Africa and an Egypt line on the people's "To check" list, the rows' raised note keys and figure tops ('22 2 99.5
39.5 1 02 2', '232 2 =m 2821') the OCR had read as lines of their own, which the coverage holds and no agent was ever asked about."""
import json
from pathlib import Path

import pytest

from diga import coverage, lib, viewer, words
from tests.test_diga import library, run  # noqa: F401  (the fixture)

DATA = Path(__file__).parent / "data" / "unheld"


def _real(monkeypatch, name):
    d = json.loads((DATA / name).read_text(encoding="utf-8"))
    for name, toks in (d.get("engines") or {"rapid": d["words"]}).items():
        words.save_engine("book", 1, name, {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0,
                                            "tokens": toks, "fit": {"skipped": "boxes cut from the real page"}}, 200)
    monkeypatch.setattr(coverage, "holders", lambda slug, page, ignore=(): {
        "parts": ["book/p1/crops"], "not_counted": [], "pictures": [], "keys": [{"f": k} for k in d["keys"]],
        "pin_lines": d.get("pin_lines") or [],
        "units": [{**u, "f": coverage.fold(u["text"])} if isinstance(u, dict) else
                  {"ref": "book/p1/crops", "row": u[0], "col": u[1], "text": u[2], "f": coverage.fold(u[2]), "boxes": u[3], "bound": None,
                   "kind": "cell"} for u in d["units"]]})
    return d


@pytest.mark.parametrize("name", ["fao1955_p20.json", "fao1955_p46.json"])
def test_a_rows_raised_keys_and_figure_tops_are_held_by_its_row_so_no_list_asks_them(library, monkeypatch, name):
    d = _real(monkeypatch, name)
    assert d["pin_lines"]                     # the pin read them as a line of their own; the words at their place are held
    r = coverage.page("book", 1)
    assert r["available"] and coverage.refused(r) == []
    assert viewer.coverage("book", 1)["unheld"] == []


def test_a_line_the_pin_read_where_the_pages_words_hold_nothing_is_refused(library, monkeypatch):
    # anuario-es-1908 pdf 14 y 487: the Vascongadas total '10 197 67.145 900 12.600 11.097 79.745', printed on a warped line under
    # Guipuzcoa and in no row; the page's words have '79.745' alone, the pin's reading has five of its figures
    _real(monkeypatch, "anuario1908_p14.json")
    r = coverage.page("book", 1)
    assert ("107 67.145 900 1.097 79.745", "nothing", "book/p1/g1") in [(u["text"], u["how"], u.get("seen_by")) for u in coverage.refused(r)]


def test_a_line_the_coverage_takes_for_a_misplaced_twin_is_refused_when_the_pin_finds_its_figures_held_nowhere(library, monkeypatch):
    # anuario-es-1932 pdf 117 y 331: the Valladolid row '15 90,00 1.350 — 1.350 Valladolid.' is in no part; the coverage took its words
    # for another printing of units placed elsewhere ('misplaced?', reported only), and the pin's line was a person's to find
    _real(monkeypatch, "anuario1932_p117.json")
    r = coverage.page("book", 1)
    assert ("15 90,00 1.350 1.350 Valladolid.", "book/p1/g10") in [(u["text"], u.get("seen_by")) for u in coverage.refused(r)]


def test_a_line_over_a_rows_cells_column_by_column_is_said_so_for_the_agent_who_answers_it(library, monkeypatch):
    # fao-crops-1955 pdf 78 y 874, the page's local OCR (its words where it has no word boxes): '0086 0086', the Far East row's
    # '9 800 9 800' read upside down, over those two cells
    _real(monkeypatch, "fao1955_p78.json")
    r = coverage.page("book", 1)
    line = next(u for u in coverage.refused(r) if u["text"] == "0086 0086")
    over = coverage.over_cells(r, line, coverage.holders("book", 1)["units"])
    assert over["row"] == "crops/r050" and [(w, c) for w, c, _ in over["cells"]] == [("0086", "area_1953"), ("0086", "area_1954")]
    hint = coverage.standing_hint("book", r, line)
    assert "over the cells of crops/r050, column by column" in hint and "--garbled-of crops/r050" in hint
    assert coverage.garbled("book", 1, line, ["crops/r050"])["ok"]          # the answer the evidence points at is one dig-a takes

