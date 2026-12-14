"""R69: printed references found and linked across the book. Footnote marks are one kind: their notes may be printed pages after the
table (seen on the FAO yearbook of 1949, pdf 105: Table 54 'See notes at end of table', the table going on over the next pages and
its notes printed after its last page, so the near-pages rule found none and the viewer said 'not found'). Here: the table on pdf 1,
its continuation on pdf 2, its notes on pdf 3, in another unit's page."""
import json

import pytest

from diga import cite, cli, harness as H, lib, printrefs, refresh, runner, viewer
from diga.element import Element

from tests.test_runner import as_agent, book  # noqa: F401  (the fixture)

HARNESS = """
[book]
slug = "book"
wave = 9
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
id = "u1"
title = "Table 54"
pages = [1, 2]
[[unit]]
id = "u2"
title = "notes page"
pages = [3]
tables = false
"""


def run(*argv):
    return cli.main(list(argv))


def _table(tmp_path, ref, rows):
    f = tmp_path / (ref.replace("/", "_") + ".csv")
    f.write_text("country,area\n" + "\n".join(rows) + "\n", encoding="utf-8")
    assert run("import", ref, str(f), "--method", "typed by hand") == 0
    assert run("name", ref, "--ours", "Table 54 horses") == 0


def _notes(tmp_path, ref="book/p3/footnotes", lines=("1) Including Zanzibar.", "2) Estimate.")):
    f = tmp_path / "fn.txt"
    f.write_text("text\n" + "\n".join(f'"{x}"' for x in lines) + "\n", encoding="utf-8")
    assert run("import", ref, str(f), "--method", "typed by hand", "--kind", "text") == 0


@pytest.fixture
def fao(book, tmp_path):  # noqa: F811
    H.path("book").write_text(HARNESS, encoding="utf-8")
    _table(tmp_path, "book/p1/t54", ["Kenya 1),12", "Chile 2),30"])
    _table(tmp_path, "book/p2/t54b", ["Peru 1),7", "Iraq,9"])
    return tmp_path


def _el(ref):
    return Element(lib.Ref.parse(ref))


def _marks(ref):
    el = _el(ref)
    return {L["mark"]: L for links in cite.table_marks(el, el.state())["cells"].values() for L in links}


def test_notes_pages_after_the_table_resolve_through_the_recorded_link(fao, tmp_path, capsys):
    assert all(L.get("missing") for L in _marks("book/p1/t54").values())        # the near-pages rule: nothing on p1, p2 (or p0)
    assert any("lead to no footnote" in p for p in printrefs.problems([_el("book/p1/t54")]))
    # the link first (the notes are not extracted yet): the marks say so
    assert run("refs", "book/p1/t54", "--add", "--kind", "note", "--printed", "See notes at end of table", "--to", "p3/footnotes") == 0
    m = _marks("book/p1/t54")
    assert m["1"]["missing"] and "not extracted yet" in m["1"]["why"]
    _notes(tmp_path)
    m = _marks("book/p1/t54")
    assert m["1"]["page"] == 3 and m["1"]["via"] == "recorded" and "Zanzibar" in m["1"]["text"] and m["2"]["row"]
    assert cite.find_footnote("book", 1, "1", lib.Ref.parse("book/p1/t54"))["page"] == 3      # fn:1 cites it too
    assert cite.parse(_el("book/p1/t54").ref, _el("book/p1/t54").state(), "fn:2")["ref"] == "book/p3/footnotes"
    assert not printrefs.problems([_el("book/p1/t54")])
    # the continuation shares the notes through its item: the notes part of the table's item
    assert run("map-add", "book", "--kind", "table", "--title", "Table 54", "--pdf-pages", "1", "2", "3", "--basis", "test") == 0
    for ref, role in (("book/p1/t54", "table"), ("book/p2/t54b", "continuation"), ("book/p3/footnotes", "footnotes")):
        assert run("part", ref, "--of", "m001", "--as", role) == 0
    assert _marks("book/p2/t54b")["1"]["via"] == "item" and _marks("book/p2/t54b")["1"]["page"] == 3
    # the viewer: the note's text and where it is printed
    v = viewer.element_view("book/p2/t54b")
    L = next(iter(v["footnotes"].values()))[0]
    assert L["page"] == 3 and "Zanzibar" in L["text"]
    capsys.readouterr()
    assert run("refs", "book/p1") == 0
    out = capsys.readouterr().out
    assert "footnote (1), pdf 3" in out and "[recorded]" in out and "(2 resolved, 0 not)" in out


def test_a_mark_with_no_note_says_why_and_what_was_looked_at(fao, tmp_path, monkeypatch, capsys):
    _notes(tmp_path, lines=("1) Including Zanzibar.",))
    # "printed nowhere" can only be said of a book searched whole (FAO 1949: '*' called not printed with 86 of 169 pages searchable)
    monkeypatch.setattr(printrefs, "searchable", lambda slug: (2, 3, [3]))
    assert run("refs", "book/p1/t54/r002/country", "--add", "--kind", "note", "--mark", "2", "--none", "not-printed",
               "--looked", "pdf 1-2", "--why", "none found") == 1
    assert "only 2 of the book's 3 pages can be searched" in capsys.readouterr().err
    monkeypatch.setattr(printrefs, "searchable", lambda slug: (3, 3, []))
    assert run("refs", "book/p1/t54", "--add", "--kind", "note", "--to", "p3/footnotes") == 0
    m = _marks("book/p1/t54")
    assert not m["1"].get("missing") and m["2"]["missing"] and not m["2"].get("none")
    assert any("(2)" in p for p in printrefs.problems([_el("book/p1/t54")]))
    # --none needs what was looked at and why
    assert run("refs", "book/p1/t54/r002/country", "--add", "--kind", "note", "--mark", "2", "--none", "not-printed") == 1
    assert run("refs", "book/p1/t54/r002/country", "--add", "--kind", "note", "--mark", "2", "--none", "not-printed",
               "--looked", "pdf 1-3 and the notes after the table", "--why", "the book prints no note (2)") == 0
    m = _marks("book/p1/t54")
    assert m["2"]["none"] and m["2"]["because"] == "not-printed" and "pdf 1-3" in m["2"]["looked"]
    assert not printrefs.problems([_el("book/p1/t54")])
    v = viewer.element_view("book/p1/t54")
    assert v["footnotes"]["r002|country"][0]["because"] == "not-printed"
    # a note is extracted, not only linked to a page
    assert run("refs", "book/p1/t54", "--add", "--kind", "note", "--mark", "1", "--place", "p3", "--why", "x") == 1


def test_other_references_take_a_place_an_external_work_or_an_element(fao, capsys):
    el = _el("book/p1/t54")
    assert run("refs", "book/p1/t54/r001", "--add", "--kind", "table", "--printed", "see Table 12", "--place", "p2") == 1   # why needed
    assert run("refs", "book/p1/t54/r001", "--add", "--kind", "table", "--printed", "see Table 12", "--place", "p2",
               "--why", "only pointed at; nothing here reads differently without it") == 0
    assert run("refs", "book/p1/t54/r002", "--add", "--kind", "other", "--printed", "Source: Annuaire 1938", "--external", "Annuaire 1938") == 0
    assert run("refs", "book/p1/t54/r002", "--add", "--kind", "continuation", "--printed", "(continued)", "--to", "p2/t54x") == 0
    got = {r["text"]: r for r in printrefs.references(el)}
    assert got["see Table 12"]["status"] == "place" and got["see Table 12"]["target"]["page"] == 2
    assert got["Source: Annuaire 1938"]["status"] == "external"
    assert got["(continued)"]["status"] == "unresolved"                      # the element it names does not exist
    assert any("'(continued)'" in p for p in printrefs.problems([el]))
    n = got["(continued)"]["n"]
    assert run("refs", "book/p1/t54", "--withdraw", f"x{n}", "--why", "it was p2/t54b") == 0
    assert run("refs", "book/p1/t54/r002", "--add", "--kind", "continuation", "--printed", "(continued)", "--to", "p2/t54b") == 0
    assert {r["status"] for r in printrefs.references(el) if r["source"] == "recorded"} == {"place", "external", "linked"}
    v = viewer.element_view("book/p1/t54")
    assert v["xrefs"]["r001|"][0]["target"]["label"].startswith("printed on pdf 2")
    capsys.readouterr()
    assert run("refs", "book/p1/t54", "--open") == 0
    assert "see Table 12" not in capsys.readouterr().out


def _log(kind, **f):
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": kind, "at": lib.now(), **f})


def _claim(unit):
    _log("claimed", unit=unit, by="agent")


def test_hand_in_refuses_unresolved_marks_and_accepts_linked_or_reasoned(fao, tmp_path):
    h = H.load("book")
    u1 = next(u for u in h["unit"] if u["id"] == "u1")
    _claim("u1")
    probs = H.verify("book", u1, h, fresh=True)
    assert any("lead to no footnote" in p and "end of the table" in p and "dig-a refs" in p for p in probs)
    # printed in a line of the table ("See notes at end of table"): where all its notes are
    assert run("refs", "book/p1/t54/r001", "--add", "--kind", "note", "--printed", "See notes at end of table", "--to", "p3/footnotes") == 0
    assert run("refs", "book/p2/t54b", "--add", "--kind", "note", "--to", "p3/footnotes") == 0
    _notes(tmp_path)
    assert _marks("book/p1/t54")["2"]["via"] == "recorded"                # the mark on r002 too
    probs = H.verify("book", u1, h, fresh=True)
    assert not any("footnote" in p and "lead to" in p for p in probs)
    # the element made outside the unit's pages is held to the unit's checks (here: its name)
    assert any(p.startswith("book/p3/footnotes has no name") for p in probs)
    assert run("name", "book/p3/footnotes", "--ours", "notes to Table 54") == 0
    assert not any("book/p3/footnotes" in p and "no name" in p for p in H.verify("book", u1, h, fresh=True))
    # the unit of pdf 3: the element is there, its page holds something, nothing to redo; its brief says what it is
    u2 = next(u for u in h["unit"] if u["id"] == "u2")
    probs2 = H.verify("book", u2, h, fresh=True)
    assert not any("holds no element" in p or "lead to no footnote" in p or "no name" in p for p in probs2)
    b = H.brief("book", u2, h)
    assert "p3/footnotes (note of p1/t54)" in b and "do not make them again" in b
    assert "Notes belong to the table wherever they are printed" in H.brief("book", u1, h)


def test_units_accepted_before_are_not_failed_and_the_refresh_lists_them(fao):
    h = H.load("book")
    u1 = next(u for u in h["unit"] if u["id"] == "u1")
    _log("done", unit="u1", by="old", report="x", structure=True, placement=True)    # accepted before R69: no `refs`
    assert not H.refs_bound("book", u1, fresh=False)
    assert not any("lead to no footnote" in p for p in H.verify("book", u1, h, fresh=False))
    c = refresh.checklist("book", u1)
    it = [i for i in c["items"] if i["kind"] == "refs"]
    assert it and {i["where"] for i in it} == {"book/p1/t54", "book/p2/t54b"} and "dig-a refs" in it[0]["fix"]
    _log("done", unit="u1", by="new", report="x", structure=True, placement=True, refs=True)
    assert H.refs_bound("book", u1, fresh=False)
    assert "refs" in refresh.KINDS and refresh.ITEM_SINCE["refs"] == 16 <= refresh.CHECKLIST      # 16: also a key held twice (printrefs.key_in_text)


def test_the_gate_lets_a_unit_make_only_the_elements_its_references_name(fao, tmp_path, monkeypatch):
    monkeypatch.delenv("DIGA_MAINTAINER")
    f = tmp_path / "n.txt"
    f.write_text('text\n"1) Including Zanzibar."\n', encoding="utf-8")
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            seen["before"] = run("import", "book/p3/footnotes", str(f), "--method", "typed", "--kind", "text")
            assert run("refs", "book/p1/t54", "--add", "--kind", "note", "--to", "p3/footnotes") == 0
            seen["after"] = run("import", "book/p3/footnotes", str(f), "--method", "typed", "--kind", "text")
            seen["name"] = run("name", "book/p3/footnotes", "--ours", "notes to Table 54")
            seen["other"] = run("note", "book/p3/footnotes2/r001", "--text", "x")
        return 1          # not handed in: the test is the gate

    runner.run_one("book", "u1", launcher=agent, say=lambda *a: None)
    assert seen == {"before": 1, "after": 0, "name": 0, "other": 1}
    assert _el("book/p3/footnotes").exists()


def test_a_key_10_is_the_mark_10_not_table_1s_mark_0():
    """Seen on IIA 1938-39 pdf 412: footnote lines keyed '10)' were read as table 1's note 0 once cell marks went through the same
    resolution as header marks (172 marks of the book lost their note)."""
    assert cite.key_marks("10)") == (["10"], None)
    assert cite.key_marks("12C (1)") == (["1"], "12C") and cite.key_marks("12C 1)") == (["1"], "12C")


def test_a_mark_leads_to_the_note_its_own_page_prints_before_another_page_of_the_item(fao, tmp_path, capsys):
    """c039, c041 (FAO 1961 Tables 19, 58): a table over pages whose pages each print their own notes, numbered from 1. A mark on the
    second page leads to that page's note (1), not the first page's; a mark that page's notes lack is led to another page's note, and
    the listing says its own page prints no such note (a misread key or note number, or notes numbered through the table)."""
    _table(tmp_path, "book/p4/t19", ["Kenya 1),12", "Chile 2),30"])
    _table(tmp_path, "book/p5/t19b", ["Peru 1),7", "Iraq 2),9"])
    _notes(tmp_path, "book/p4/footnotes", ("1) Including Zanzibar.", "2) Estimate."))
    _notes(tmp_path, "book/p5/footnotes", ("1) Lima only.",))
    assert run("map-add", "book", "--kind", "table", "--title", "Table 19", "--pdf-pages", "4", "5", "--basis", "test") == 0
    for ref, role in (("book/p4/t19", "table"), ("book/p5/t19b", "continuation"), ("book/p4/footnotes", "footnotes"),
                      ("book/p5/footnotes", "footnotes")):
        assert run("part", ref, "--of", "m001", "--as", role) == 0
    m = _marks("book/p5/t19b")
    assert m["1"]["page"] == 5 and "Lima" in m["1"]["text"] and not m["1"].get("lacks")
    assert m["2"]["page"] == 4 and "Estimate" in m["2"]["text"] and m["2"]["lacks"] == ["book/p5/footnotes"]
    m = _marks("book/p4/t19")
    assert m["1"]["page"] == 4 and "Zanzibar" in m["1"]["text"] and not m["1"].get("lacks")
    capsys.readouterr()
    assert run("refs", "book/p5/t19b") == 0
    out = capsys.readouterr().out
    assert "not among this page's notes, p5/footnotes" in out and out.count("not among this page's notes") == 1
