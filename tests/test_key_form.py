"""A footnote key is kept as it is printed: its characters and whether it is raised; a bracket only where the page prints one.

The maintainer's cell: fao-crops-1953 pdf 158, Bulgaria, cow milk, 1948-50, printed with a small raised 2 and an asterisk before 750 and
stored with the key '2) *': the ')' was an addition, from the reader prompt's examples (every key carried one) and the book's hints.
tests/data/printed/key_forms.json holds real cells with what a close look at each crop showed (fao-crops-1953 and 1949 print their keys
raised and bare, iia-1938-39 on the line with a bracket, indisch-verslag-1940 in brackets, raised or not)."""
import json
from pathlib import Path

import pytest

from diga import crossread, marks, pin, printed as P, readers, refresh
from diga.element import Element
from diga.lib import Ref

from test_diga import library, run  # noqa: F401  (the fixture)

CELLS = json.loads((Path(__file__).parent / "data" / "printed" / "key_forms.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("c", CELLS, ids=[c["where"] for c in CELLS])
def test_the_stored_spelling_says_a_form_and_the_print_says_its_own(c):
    p = P.read(c["text"], c["key"], marked=c["marked"])
    want = P.parse_form(c["print"])
    assert want and P.form_of(p)
    if c["marked"]:              # a markup reading kept the key raised: the form is the print's, whatever the plain text added
        assert set(P.form_of(p).values()) == {(True, ")")} and want == (True, "")
    respelled = P.respell(c["key"], want) if c["key"] else P.respell_text(c["text"], want)
    if set(P.form_of(p).values()) == {want}:          # stored as printed (iia-1938-39 prints its keys so): nothing to respell
        assert respelled in (None, c["key"]) and not c["marked"]
        return
    q = P.read(c["text"], respelled) if c["key"] else P.read(respelled)
    assert set(P.form_of(q).values()) == {want}
    assert P.differ(p, q) == () and sorted(p.keys) == sorted(q.keys)      # the same key, the same figure: only its form differs


def test_the_maintainers_cell_one_key_two_forms():
    stored = P.read("750", "2) *")
    read = P.read("²*750")
    assert P.differ(stored, read) == () and P.doubt(stored, read) == ()        # R147: one print, no doubt between the readings
    assert P.forms_differ(stored, read) == ("2",)                              # but two forms of it: a fact, kept beside
    assert P.form_of(stored)["2"] == (False, ")") and P.form_of(read)["2"] == (True, "")
    assert P.read("750", "2) *").text == "750"                                 # the stored text is never rewritten


@pytest.mark.parametrize("text, key, marked, form", [
    ("(1) 125", None, None, (False, "( )")),
    ("125 1)", None, None, (False, ")")),
    ("¹⁾125", None, None, (True, ")")),
    ("⁽²⁾ 33", None, None, (True, "( )")),
    ("(³) 1 326 439", None, None, (True, "( )")),
    ("^2^ *750", None, None, (True, "")),
    ("750", "²", None, (True, "")),
    ("750", "2", None, (False, "")),
    ("20.217", "2)", "^2)^ 20.217", (True, ")")),
    ("Kenya ¹⁴", None, None, (True, "")),
])
def test_a_keys_form(text, key, marked, form):
    assert set(P.form_of(P.read(text, key, marked=marked)).values()) == {form}


def test_a_book_convention_is_evidence_not_a_refusal():
    conv = P.parse_form("raised bare")
    assert P.off_convention(P.read("750", "2)"), conv) == ("2",)
    assert P.off_convention(P.read("²750"), conv) == () and P.off_convention(P.read("750", "2)"), None) == ()
    assert P.parse_form("raised") is None and P.parse_form(" on the line  ( ) ") == (False, "( )")


def test_a_fraction_of_the_print_is_read_without_failing():
    assert P.read("7/4").figure == "74" and P.read("12 3/4").figure == "12¾"


def test_the_base_prompt_is_unchanged_until_its_trial():
    assert readers.PROMPT_VERSION == "2026-11-24a" and '"2) 20.217", "74.761 2)", "Belgique 2)"' in readers.CELL_RULES


@pytest.mark.parametrize("answer, plain, key", [
    ("^2^ 750", "750", "^2^"),
    ("^2^750", "750", "^2^"),
    ("^2,4^ 866", "866", "^2,4^"),
    ("^2 *^750", "750", "^2 *^"),
    ("^*^1 050", "1 050", "^*^"),
    ("750^3^", "750", "^3^"),
    ("^2)^ 20.217", "20.217", "^2)^"),
    ("^(4,11)^ 33", "33", "^(4,11)^"),
    ("²*750", "750", "²*"),
    ("2) 20.217", "20.217", "2)"),
    ("^*^750", "750", "^*^"),
])
def test_a_raised_key_stays_raised_and_apart_from_the_figure(answer, plain, key):
    _, rows, _, marked = readers.demark(None, [["x", answer]])
    assert readers.split_key(rows[0][1]) == (plain, key)
    assert readers.split_key(answer) == (plain, key)            # the plain prompt's answer, stored as written, the same
    assert marked[0] == ({} if answer == rows[0][1] else {1: answer})


def test_a_raised_key_on_a_label_stays_in_its_text():
    _, rows, _, _ = readers.demark(None, [["Kenya^14^", "30"], ["*Kenya* ^14^", "30"]])
    assert rows[0][0] == "Kenya^14^" and rows[1][0] == "Kenya ^14^"
    assert P.read("Kenya^14^").keys == ("14",) and P.read("Kenya^14^").rest == "Kenya"


def test_a_raised_key_on_a_label_leads_to_its_note():
    keys = {"7", "14", "3", "4", "2"}
    assert marks.printed("Kenya ^14^", keys) == ["14"] and marks.printed("Kenya^14^", keys) == ["14"]
    assert marks.printed("Grenada ^3,4^", keys) == ["3", "4"] and marks.printed("Siam ^a^", keys | {"a"}) == ["a"]
    assert marks.printed("Kenya ¹⁴", keys) == ["14"] and marks.printed("Tanganyika⁷", keys) == ["7"]       # a reader's superscripts
    assert marks.printed("Hect¹.", {"1"}) == marks.printed("Hect^1^.", {"1"}) == marks.printed("B.H¹.I.K.", {"1"}) == []     # tdc p450, tabgencom p288
    assert marks.printed("MERCU¹", {"1"}) == [] and marks.printed("U.S.A.¹", {"1"}) == ["1"]                              # tabgencom p234
    assert marks.printed("per km^2^", keys) == [] and marks.printed("per km²", keys) == [] and marks.printed("Zone 2", keys) == []


def test_crossread_writes_a_raised_mark_raised():
    d = {"text": "750", "marks": [{"text": "2", "side": "left", "raised": True}, {"text": "*", "side": "left", "raised": True}]}
    assert crossread.as_read(d) == "^2^ ^*^ 750"
    assert pin.lead_key("^2)^ 8.1") == pin.lead_key("²⁾ 8.1") == "2" and pin.lead_key("³/₄") == ""
    assert crossread.key("750^3^") == "750" and crossread.key("Kenya^14^") == crossread.key("Kenya 14)")


def test_a_raised_key_before_a_figure_is_no_digit_of_it():
    from diga import checks, typed
    assert checks.cell_value("¹⁰ 3.2") == checks.cell_value("10) 3.2") == checks.cell_value("^10^ 3.2") == 3.2
    assert checks.cell_value("^2^750") == checks.cell_value("750^3^") == 750.0 and checks.cell_value("⁽²⁾ 33") == 33.0
    assert checks.cell_value("0,24³/₄") is None                     # a raised digit before a slash is a fraction's, not a key
    assert typed.bare("² *750") == typed.bare("2) *750") == typed.bare("^2^ *750") == "*750" and typed.bare("100¹/₈") == "100¹/₈"


def test_respelling_keeps_the_key_and_refuses_what_it_cannot_write():
    assert P.respell("4,5)", (True, "")) == "^4,5^" and P.respell("(7) (1)", (False, ")")) == "7) 1)"
    assert P.respell("a)", (True, "")) == "^a^" and P.respell("2)*", (True, "")) == "^2^*" and P.respell("2", (True, "( )")) == "^(2)^"
    assert P.respell("^2^", (False, ")")) == "2)" and P.respell("", (True, "")) is None
    assert P.as_markup("²") == "^2^" and P.as_markup("⁽⁴,¹¹⁾ *") == "^(4,11)^ *" and P.as_markup("2)") == "2)"
    assert P.respell_text("Zone 2", (True, "")) is None
    assert P.respell_text("No. 12", (True, "")) is None          # a number that is no key is never respelled into one


def _table(tmp_path, name, rows):
    f = tmp_path / f"{name}.csv"
    f.write_text("country,area\n" + "\n".join(rows) + "\n", encoding="utf-8")
    assert run("import", f"book/p1/{name}", str(f), "--method", "typed by hand") == 0
    return Element(Ref.parse(f"book/p1/{name}"))


def test_dig_a_key_respells_a_table_after_a_look(library, tmp_path, capsys):
    el = _table(tmp_path, "kr", ["Kenya 14),30", "Bulgaria,750", "Zone 2,5"])
    assert run("key", "book/p1/kr/r002/area", "--set", "2) *", "--seen", "2 *750") == 0
    assert run("key", "book/p1/kr", "--respell", "raised", "--seen", "x") != 0
    assert run("key", "book/p1/kr", "--respell", "raised bare", "--seen", "a crop of the table: every key small and raised, no bracket") == 0
    st = el.state()
    assert st["rows"]["r001"]["country"] == "Kenya ^14^" and el.keys(st)[("r002", "area")] == "^2^ *"
    assert st["rows"]["r003"]["country"] == "Zone 2"
    assert run("key", "book/p1/kr/r002/area", "--set", "² *", "--seen", "2 *750") == 0
    assert el.keys()[("r002", "area")] == "^2^ *"                # dig-a writes the markup, never a superscript character


def test_the_refresh_lists_keys_a_reading_wrote_raised_or_the_book_prints_otherwise(library, tmp_path):
    el = _table(tmp_path, "kf", ["Kenya,30", "Bulgaria,750"])
    assert run("key", "book/p1/kf/r002/area", "--set", "2)", "--seen", "2 750") == 0
    assert refresh.key_forms(el, el.state())["convention"] == []
    assert pin.with_keys(el, el.state())["rows"]["r002"]["area"] == "2) 750"
    assert run("key", "book/p1/kf/r002/area", "--set", "^2^", "--seen", "a small raised 2 before 750") == 0
    assert pin.with_keys(el, el.state())["rows"]["r002"]["area"] == "^2^ 750"      # put back in front to pair the page's words
    assert run("key", "book/p1/kf/r002/area", "--set", "2)", "--seen", "2 750") == 0
    # a reading stored before carets were kept: its plain text ran the key into the figure ('2 750'), its marked text has it raised
    st = el.state()
    rd = el.reading(st["base"])
    cols = [c["id"] for c in rd["columns"]]
    rd = dict(rd, id="vlm-old", method={"reader": "vlm", "markup": "markup-1"},
              rows=[{"id": r["id"], "cells": dict(r["cells"], **({cols[1]: "2 750"} if r["id"] == "r002" else {})),
                     **({"marked": {cols[1]: "^2^ 750"}} if r["id"] == "r002" else {})} for r in rd["rows"]])
    (Path(el.dir) / "readings" / "vlm-old.json").write_text(json.dumps(rd), encoding="utf-8")
    got = refresh.key_forms(el, el.state())["reading"]
    assert [(x["cell"], x["stored"], x["read"], x["readings"]) for x in got] == [("r002/area", "on the line )", "raised bare", ["vlm-old"])]
    (Path(el.dir) / "readings" / "vlm-old.json").unlink()
    assert run("fact", "book", "keys", "raised", "--basis", "x") != 0
    assert run("fact", "book", "keys", "raised bare", "--basis", "pdf 1 crop: the keys small and raised") == 0
    got = refresh.key_forms(el, el.state())
    assert [x["cell"] for x in got["convention"]] == ["r002/area"] and got["convention_form"] == (True, "") and not got["as_read"]
    assert "This book prints its footnote keys raised bare" in readers.key_line("book")
    # the book's form and a reading that wrote it so: no look needed, and only those cells are respelled
    (Path(el.dir) / "readings" / "vlm-old.json").write_text(json.dumps(rd), encoding="utf-8")
    got = refresh.key_forms(el, el.state())
    assert [x["cell"] for x in got["as_read"]] == ["r002/area"] and not got["convention"]
    assert run("key", "book/p1/kf", "--respell", "raised )", "--as-read", "--seen", "x") != 0      # only to the book's form
    assert run("key", "book/p1/kf", "--respell", "raised bare", "--as-read", "--seen", "the book's form and the reading") == 0
    assert el.keys()[("r002", "area")] == "^2^" and not refresh.key_forms(el, el.state())["as_read"]
    # readings that saw it raised but disagree on its brackets: a look
    rd2 = dict(rd, id="vlm-other", rows=[dict(r, marked={cols[1]: "^2)^ 750"}) if r["id"] == "r002" else r for r in rd["rows"]])
    (Path(el.dir) / "readings" / "vlm-other.json").write_text(json.dumps(rd2), encoding="utf-8")
    assert run("key", "book/p1/kf/r002/area", "--set", "2)", "--seen", "x") == 0
    got = refresh.key_forms(el, el.state())
    assert not got["as_read"] and got["convention"][0]["conflict"] == ["raised )", "raised bare"]


def test_a_reading_is_told_the_books_recorded_key_form(monkeypatch):
    seen = []
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (
        seen.append(prompt) or {"columns": ["a", "b"], "rows": [["x", "1"]]}, {"model": "fake", "usage": None}))
    monkeypatch.setattr(readers.pdf, "jpeg_under", lambda *a, **k: (b"", 100))
    monkeypatch.setattr(readers.pdf, "page_lines", lambda *a, **k: [])
    monkeypatch.setattr(readers.lib, "blob", lambda slug: None)
    monkeypatch.setattr(readers.lib, "source_dir", lambda slug: Path("/nonexistent"))
    monkeypatch.setattr(readers.numfmt, "of", lambda slug: None)
    monkeypatch.setattr(P, "convention", lambda slug: (True, ""))
    readers._vlm("b", 1, "table")
    assert 'This book prints its footnote keys raised bare, written "^2^" for a key 2' in seen[0]
