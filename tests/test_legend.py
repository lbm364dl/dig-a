"""A book's legend: what its own words say a mark means, given to every cell that carries the mark.

Rows are cut from real pages (tests/data/legend): fao-crops-1953 pdf 3 (explanatory notes, Symbols), pdf 123 (Table 57, pigs:
Germany, its Eastern and Western parts in parentheses, dots, a dash, the italic continent Total) and pdf 124 (Chile, an asterisk);
fao-crops-1952 pdf 6 (the same Symbols in the edition before); iia-1938-39 pdf 350 (wine: its own note says the figures in
parentheses are not counted in the totals)."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import cli, legend as G, lib, numfmt
from diga.element import Element
from diga.lib import DigaError, Ref

DATA = Path(__file__).parent / "data" / "legend"


def run(*args):
    return cli.main([*args, "--as-maintainer", "test of the legend"])


def _pdf(tmp_path, name, pages):
    doc = pymupdf.open()
    for n in range(pages):
        doc.new_page().insert_text((72, 100), f"{name} page {n + 1}")
    p = tmp_path / f"{name}.pdf"
    doc.save(p)
    return p


def _put(ref, name):
    assert run("import", ref, str(DATA / name), "--method", "typed") == 0
    return Element(Ref.parse(ref))


@pytest.fixture
def books(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    for slug, pages in (("fao-crops-1953", 3), ("fao-crops-1952", 1), ("iia-1938-39", 1)):
        assert cli.main(["add", str(_pdf(tmp_path, slug, pages)), "--slug", slug, "--from", "made for the test"]) == 0
    _put("fao-crops-1953/p1/notes", "fao-crops-1953_p3_notes.csv")
    _put("fao-crops-1953/p2/table", "fao-crops-1953_p123_table.csv")
    _put("fao-crops-1953/p3/table", "fao-crops-1953_p124_table_r020.csv")
    _put("fao-crops-1952/p1/text", "fao-crops-1952_p6_text.csv")
    _put("iia-1938-39/p1/crops", "iia-1938-39_p350_crops.csv")
    _put("iia-1938-39/p1/footnotes", "iia-1938-39_p350_footnotes.csv")
    assert run("map-add", "iia-1938-39", "--kind", "table", "--title", "Vigne", "--pdf-pages", "1", "--basis", "the table's head") == 0
    assert run("part", "iia-1938-39/p1/crops", "--of", "m001", "--as", "table") == 0
    assert run("part", "iia-1938-39/p1/footnotes", "--of", "m001", "--as", "notes") == 0
    return tmp_path


def _row(el, label):
    st = el.state()
    return next(r for r, c in st["rows"].items() if c.get("label") == label)


FAO_LEGEND = [
    ("( )", "Component of a country total", "component", "r008", None),
    ("...", "Data not available", "not_available", "r007", None),
    ("—", "None, in negligible quantity (less than one-half of the unit indicated) or entry not applicable", "nil,not_applicable",
     "r005", "r006"),
]


def _fao_legend():
    for mark, words, kind, row, through in FAO_LEGEND:
        args = ["legend", "fao-crops-1953", "--add", "--mark", mark, "--words", words, "--kind", kind, "--at", f"fao-crops-1953/p1/notes/{row}"]
        assert run(*args, *(["--through", through] if through else [])) == 0
    assert run("legend", "fao-crops-1953", "--add", "--mark", "*", "--form", "key", "--words", "Unofficial figure", "--kind", "unofficial",
               "--at", "fao-crops-1953/p1/notes/r004") == 0


def test_propose_lists_the_books_own_lines_and_writes_nothing(books, capsys):
    assert run("legend", "fao-crops-1953", "--propose") == 0
    out = capsys.readouterr().out
    for row, mark in (("r003", "•"), ("r004", "*"), ("r005", "—"), ("r007", "..."), ("r008", "( )")):
        assert f"fao-crops-1953/p1/notes/{row}: {mark!r}" in out
    assert not G.path("fao-crops-1953").exists()


def test_the_western_zone_cell_carries_what_the_book_says_its_parentheses_mean(books):
    _fao_legend()
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    st = el.state()
    ms = G.meanings(el, st)
    west = _row(el, "Western")
    assert st["rows"][west]["n_1950_51"] == "(11 890)"
    [m] = ms[(west, "n_1950_51")]
    assert (m.mark, m.kinds, m.words, m.at) == ("( )", ("component",), "Component of a country total", "fao-crops-1953/p1/notes/r008")
    albania, iceland = _row(el, "Albania"), _row(el, "Iceland")
    assert [x.kinds for x in ms[(albania, "n_1950_51")]] == [("not_available",)]
    assert [x.kinds for x in ms[(iceland, "n_1949_50")]] == [("nil", "not_applicable")]
    assert (_row(el, "Germany"), "n_1950_51") not in ms


def test_a_key_beside_a_figure_carries_its_meaning(books):
    _fao_legend()
    el = Element(Ref.parse("fao-crops-1953/p3/table"))
    assert run("fix", "fao-crops-1953/p3/table/r001/n_1949_50", "--to", "*600", "--seen", "*600", "--reason", "the asterisk before it") == 0
    ms = G.meanings(el, el.state())
    assert [m.kinds for m in ms[("r001", "n_1949_50")]] == [("unofficial",)]
    assert ("r001", "n_1950_51") not in ms


@pytest.mark.parametrize("args, says", [
    (["--mark", "( )", "--words", "Component of a country total", "--kind", "component"], "missing: --at"),
    (["--mark", "( )", "--kind", "component", "--at", "fao-crops-1953/p1/notes/r008"], "missing: --words"),
    (["--mark", "( )", "--words", "Estimated figure", "--kind", "estimate", "--at", "fao-crops-1953/p1/notes/r008"], "are not printed at"),
    (["--mark", "( )", "--words", "Component of a country total", "--at", "fao-crops-1953/p1/notes/r008"], "missing: --kind"),
    (["--mark", "( )", "--words", "Component of a country total", "--kind", "partly", "--at", "fao-crops-1953/p1/notes/r008"], "--kind partly"),
    (["--mark", "( )", "--words", "Component", "--kind", "component", "--at", "fao-crops-1953/p1/notes"], "as an element row"),
    (["--mark", "×", "--words", "Data not available", "--kind", "not_available", "--at", "fao-crops-1953/p1/notes/r007"], "--form"),
])
def test_add_refuses_a_meaning_the_book_does_not_state_where_it_is_cited(books, capsys, args, says):
    assert run("legend", "fao-crops-1953", "--add", *args) != 0
    assert says in capsys.readouterr().err
    assert G.entries("fao-crops-1953") == []


def test_two_entries_for_one_mark_at_one_scope_are_refused(books, capsys):
    _fao_legend()
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1953/p1/notes/r008") != 0
    assert "already gives ( ) a meaning for the book" in capsys.readouterr().err


def test_a_tables_own_note_holds_for_its_table_at_most(books, capsys):
    words = "Les chiffres entre parenthèses ne sont pas compris dans les totaux"
    base = ["legend", "iia-1938-39", "--add", "--mark", "( )", "--words", words, "--kind", "not_counted", "--at", "iia-1938-39/p1/footnotes/r003"]
    assert run(*base, "--scope", "book") != 0
    assert "wider than where the book says it" in capsys.readouterr().err
    assert run(*base) == 0
    [e] = G.entries("iia-1938-39")
    assert (e.scope.level, e.scope.item, e.numbers) == ("item", "m001", "none")
    el = Element(Ref.parse("iia-1938-39/p1/crops"))
    st = el.state()
    spain = next(r for r, c in st["rows"].items() if c["label"].startswith("Espagne"))
    assert [m.kinds for m in G.meanings(el, st)[(spain, "c01")]] == [("not_counted",)]


def test_a_legend_from_another_edition_counts_and_says_so(books):
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1952/p1/text/r006") == 0
    [e] = G.entries("fao-crops-1953")
    assert e.edition == "fao-crops-1952" and e.scope.level == "book"
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    [m] = G.meanings(el, el.state())[(_row(el, "Western"), "n_1950_51")]
    assert m.edition == "fao-crops-1952"


def test_explained_nowhere_needs_the_series_searched_first(books, capsys):
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "italic", "--looked", "the explanatory notes") != 0
    assert "dig-a find fao-crops-1953" in capsys.readouterr().err


def test_unexplained_lists_the_marks_no_entry_covers_and_type_cells(books):
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    assert run("fix", "fao-crops-1953/p2/table/r009/n_1950_51", "--to", "76 800", "--seen", "*76 800*", "--reason", "printed italic") == 0
    got = {u["mark"]: u["n"] for u in G.unexplained(el)}
    assert got == {"( )": 10, "...": 6, "—": 1, "italic type": 1}
    _fao_legend()
    assert {u["mark"] for u in G.unexplained(el)} == {"italic type"}


@pytest.mark.parametrize("text, key, marked, want", [
    ("(11 890)", None, None, ["wrap:( )"]),
    ("( )", None, None, ["wrap:( )"]),
    ("[45]", None, None, ["wrap:[ ]"]),
    ("723[(102)]", None, None, ["apart:[( )]"]),
    ("...", None, None, ["whole:..."]),
    (". . .", None, None, ["whole:..."]),
    ("-", None, None, ["whole:—"]),
    ("×", None, None, ["whole:×"]),
    ("600", "*", None, ["key:*"]),
    ("76 800", None, "*76 800*", ["type:italic"]),
    ("12 000", None, "**12 000**", ["type:bold"]),
    ("Germany", None, None, []),
    ("1 927", None, None, []),
])
def test_the_marks_a_cell_carries(text, key, marked, want):
    assert [m.key() for m in G.cell_marks(text, key, marked)] == want


def test_a_footnote_key_alone_in_a_cell_is_no_legend_mark(books):
    el = Element(Ref.parse("iia-1938-39/p1/crops"))
    for row in ("r003", "r004"):
        assert run("fix", f"iia-1938-39/p1/crops/{row}/c08", "--to", "*)", "--seen", "*)", "--reason", "the key printed alone") == 0
    assert "*)" not in {u["mark"] for u in G.unexplained(el)}


def test_a_tables_entry_no_stored_cell_carries_is_said(books):
    assert run("legend", "iia-1938-39", "--add", "--mark", "*", "--form", "key", "--words", "Chiffre approximatif calculé", "--kind",
               "approximate", "--at", "iia-1938-39/p1/footnotes/r001") == 0
    el = Element(Ref.parse("iia-1938-39/p1/crops"))
    assert [u["mark"] for u in G.uncarried(el)] == ["*"]


def test_numbers_follow_the_legend_and_a_disagreeing_declaration_is_refused(books, capsys):
    slug = "fao-crops-1953"
    assert numfmt.of(slug).parens is None and numfmt.value("(11 890)", numfmt.of(slug)) is None
    _fao_legend()
    assert numfmt.of(slug).parens == "value" and numfmt.value("(11 890)", numfmt.of(slug)) == 11890
    assert run("numbers", slug, "--set", '{"parens": "negative"}', "--basis", "a test") != 0
    assert "disagrees with the book's legend" in capsys.readouterr().err
    assert run("numbers", slug, "--set", '{"decimal": "."}', "--basis", "pdf 3: a period divides the decimals") == 0
    assert numfmt.of(slug).parens == "value"


def test_a_declared_parens_the_legend_would_contradict_refuses_the_entry(books, capsys):
    slug = "iia-1938-39"
    assert run("numbers", slug, "--set", '{"parens": "negative"}', "--basis", "a test") == 0
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1953/p1/notes/r008") == 0
    p = lib.source_dir("fao-crops-1953") / "source.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    s["numbers"] = {"parens": "negative"}
    p.write_text(json.dumps(s), encoding="utf-8")
    assert run("legend", "fao-crops-1953", "--drop", "G001", "--reason", "a test") == 0
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1953/p1/notes/r008") != 0
    assert "source.json numbers.parens says 'negative'" in capsys.readouterr().err


def test_a_tables_entry_changes_only_that_tables_arithmetic(books):
    slug = "iia-1938-39"
    assert run("numbers", slug, "--set", '{"decimal": ",", "parens": "value"}', "--basis", "a test") == 0
    ref = Ref.parse("iia-1938-39/p1/crops")
    assert numfmt.of(slug, ref).parens == "value"
    assert run("legend", slug, "--add", "--mark", "( )", "--words", "Les chiffres entre parenthèses ne sont pas compris dans les totaux",
               "--kind", "not_counted", "--at", "iia-1938-39/p1/footnotes/r003") == 0
    assert numfmt.of(slug).parens == "value" and numfmt.of(slug, ref).parens is None
    assert numfmt.of(slug, Ref.parse("iia-1938-39/p1/footnotes")).parens is None


def test_a_book_with_no_legend_reads_as_before(books):
    for slug in ("fao-crops-1953", "iia-1938-39"):
        assert numfmt.of(slug) == numfmt.declared(lib.source(slug)) and not G.path(slug).exists()
        assert numfmt.of(slug, Ref.parse(f"{slug}/p1/notes" if slug.startswith("fao") else f"{slug}/p1/crops")) is numfmt.of(slug)


def test_the_listing_and_a_tables_view_read_only(books, capsys):
    _fao_legend()
    assert run("legend", "fao-crops-1953") == 0
    assert "G001 ( ): 'Component of a country total' = component" in capsys.readouterr().out
    assert run("legend", "fao-crops-1953/p2/table") == 0
    out = capsys.readouterr().out
    assert "G001 on 10 cells" in out and "G002 on 7 cells" in out


def test_parse_scope_names_what_it_takes(books):
    with pytest.raises(DigaError):
        G.parse_scope("fao-crops-1953", "everywhere")
    assert G.parse_scope("fao-crops-1953", "2-3").pages == (2, 3)
    assert G.parse_scope("fao-crops-1953", "fao-crops-1953/p2/table", "n_1950_51").level == "column"


def _export(tmp_path, ref):
    import csv
    out = tmp_path / "out" / "t.csv"
    assert cli.main(["export", ref, "--out", str(out)]) == 0
    tidy = list(csv.DictReader(out.open(encoding="utf-8")))
    status = list(csv.DictReader(open(str(out) + ".status.csv", encoding="utf-8")))
    meta = json.loads(Path(str(out) + ".diga.json").read_text(encoding="utf-8"))
    return tidy, status, meta


def test_the_export_gives_the_number_its_marks_and_the_books_words(books, tmp_path):
    _fao_legend()
    tidy, status, meta = _export(tmp_path, "fao-crops-1953/p2/table")
    west = next(r for r in tidy if r["label"] == "Western")
    assert west["n_1950_51"] == "11890"
    assert "n_1950_51: ( ) component (G001)" in west["_marks"]
    alb = next(r for r in tidy if r["label"] == "Albania")
    assert alb["n_1950_51"] == "..." and "n_1950_51: ... not_available (G002)" in alb["_marks"]
    ref = west["_ref"]
    cell = next(s for s in status if s["_ref"] == ref and s["column"] == "n_1950_51")
    assert (cell["printed"], cell["mark"], cell["means"], cell["words"], cell["legend"]) == (
        "(11 890)", "( )", "component", "Component of a country total", "G001 fao-crops-1953/p1/notes/r008")
    ice = next(s for s in status if s["column"] == "n_1949_50" and s["printed"] == "—")
    assert ice["means"] == "nil/not_applicable"
    assert {e["id"] for e in meta["legend"]} == {"G001", "G002", "G003", "G004"}
    row = next(r for r in meta["faithful"]["rows"] if r["id"] == ref.rsplit("/", 1)[1])
    assert "(11 890)" in json.dumps(row, ensure_ascii=False)
    assert meta["marks"][f"{ref.rsplit('/', 1)[1]}/n_1950_51"][0]["means"] == "a part of a total printed with it"


def test_an_export_of_a_book_with_no_legend_is_as_before(books, tmp_path):
    tidy, status, meta = _export(tmp_path, "fao-crops-1953/p2/table")
    assert "_marks" not in tidy[0] and "printed" not in status[0] and "legend" not in meta and "marks" not in meta
    assert next(r for r in tidy if r["label"] == "Western")["n_1950_51"] == "(11 890)"


def test_adding_is_a_change_to_the_book_and_needs_a_run(books, capsys, monkeypatch):
    monkeypatch.delenv("DIGA_MAINTAINER")
    assert cli.main(["legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind",
                     "component", "--at", "fao-crops-1953/p1/notes/r008"]) != 0
    assert "harness" in capsys.readouterr().err and G.entries("fao-crops-1953") == []
    assert cli.main(["legend", "fao-crops-1953"]) == 0


def test_a_unit_run_gives_meanings_for_its_tables_not_for_the_book(books, capsys, monkeypatch):
    from diga import runner
    monkeypatch.setattr(runner, "active_run", lambda: ({"id": "r1", "kind": "unit", "slug": "fao-crops-1953", "pages": [1, 2]}, None))
    add = ["legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
           "--at", "fao-crops-1953/p1/notes/r008"]
    assert run(*add) != 0
    assert "a book's legend is said by its plan or its step" in capsys.readouterr().err
    assert run(*add, "--scope", "fao-crops-1953/p2/table") == 0


def test_the_viewer_gets_each_cells_meaning_and_the_legend_in_force(books):
    from diga import viewer
    assert not {"legend", "meanings", "marks_unexplained", "marks_uncarried"} & set(viewer.element_view("fao-crops-1953/p2/table"))
    _fao_legend()
    v = viewer.element_view("fao-crops-1953/p2/table")
    west = next(r["id"] for r in v["rows"] if r["cells"].get("label") == "Western")
    [m] = v["meanings"][f"{west}|n_1950_51"]
    assert (m["mark"], m["kinds"], m["words"], m["at"]) == ("( )", ["component"], "Component of a country total",
                                                           "fao-crops-1953/p1/notes/r008")
    assert {e["id"] for e in v["legend"]} == {"G001", "G002", "G003", "G004"}
    assert v["marks_unexplained"] == [] and v["marks_uncarried"] == []


HAND_IN = """
[book]
slug = "fao-crops-1953"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "t57"
title = "Table 57"
pages = [2]
"""


@pytest.mark.legend
def _unit(monkeypatch):
    from diga import harness as H
    monkeypatch.setattr(H, "placement_problems", lambda el: [])
    H.path("fao-crops-1953").write_text(HAND_IN, encoding="utf-8")
    h = H.load("fao-crops-1953")
    return H, h, next(u for u in h["unit"] if u["id"] == "t57")


def _asked(H, h, unit, fresh=True):
    return {p.split(" cells print ")[1].split(" (")[0] for p in H.verify("fao-crops-1953", unit, h, fresh=fresh) if "legend does not say" in p}


@pytest.mark.legend
def test_a_book_with_no_legend_has_its_marks_listed_at_hand_in_not_refused(books, monkeypatch, capsys):
    H, h, unit = _unit(monkeypatch)
    assert _asked(H, h, unit) == set()
    cli._say_legend_marks("fao-crops-1953", unit)
    out = capsys.readouterr().out
    assert "listed, not refused" in out and "cells print ( )" in out and "cells print ..." in out


@pytest.mark.legend
def test_once_its_step_made_a_legend_hand_in_refuses_a_mark_it_does_not_cover(books, monkeypatch, capsys):
    from diga import refresh
    H, h, unit = _unit(monkeypatch)
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1953/p1/notes/r008") == 0
    assert _asked(H, h, unit) == {"...", "—"}
    assert _asked(H, h, unit, fresh=False) == set()
    cli._say_legend_marks("fao-crops-1953", unit)
    assert "listed, not refused" not in capsys.readouterr().out
    items = [i for i in refresh.unit_items("fao-crops-1953", unit)[0] if i["kind"] == "legend"]
    assert len(items) == 2 and "--scope fao-crops-1953/p2/table" in items[0]["fix"]
    G.drop("fao-crops-1953", "G001", "a test", "test")
    _fao_legend()
    assert _asked(H, h, unit) == set()
    assert not [i for i in refresh.unit_items("fao-crops-1953", unit)[0] if i["kind"] == "legend"]


def test_type_is_asked_on_figures_only_and_not_on_a_line_whose_role_accounts_for_it(books):
    _put("fao-crops-1953/p3/g3", "anuario-es-1943_p342_g3.csv")
    el = Element(Ref.parse("fao-crops-1953/p3/g3"))
    st = el.state()
    mean = next(r for r, c in st["rows"].items() if c["label"].startswith("Media"))
    for col, v in (("label", "Media del quinquenio 1931-35"), ("c01", "75.230"), ("c02", "28.012.889"), ("c03", "10.444.029")):
        assert run("fix", f"fao-crops-1953/p3/g3/{mean}/{col}", "--to", v, "--seen", f"**{v}**", "--reason", "printed bold") == 0
    [bold] = [u for u in G.unexplained(el) if u["mark"] == "bold type"]
    assert bold["cells"] == [f"{mean}/c01", f"{mean}/c02", f"{mean}/c03"]
    table = Element(Ref.parse("fao-crops-1953/p2/table"))
    total = _row(table, "Total")
    for col, v in (("label", "Total"), ("n_1950_51", "76 800")):
        assert run("fix", f"fao-crops-1953/p2/table/{total}/{col}", "--to", v, "--seen", f"*{v}*", "--reason", "printed italic") == 0
    assert [u["cells"] for u in G.unexplained(table) if u["mark"] == "italic type"] == [[f"{total}/n_1950_51"]]
    assert run("role", f"fao-crops-1953/p2/table/{total}", "--as", "total") == 0
    assert not [u for u in G.unexplained(table) if u["mark"] == "italic type"]


def test_a_unit_run_may_not_say_for_the_book_that_nothing_explains_a_mark(books, capsys, monkeypatch):
    from diga import printrefs, runner
    monkeypatch.setattr(printrefs, "series_search", lambda slug: {"books": {}})
    monkeypatch.setattr(runner, "active_run", lambda: ({"id": "r1", "kind": "refresh", "slug": "fao-crops-1953", "pages": [2]}, None))
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "italic", "--looked", "the explanatory notes") != 0
    assert "a book's legend is said by its plan or its step" in capsys.readouterr().err
    assert G.entries("fao-crops-1953") == []


def test_the_same_mark_said_nowhere_once_covers_every_table(books, monkeypatch):
    from diga import printrefs
    monkeypatch.setattr(printrefs, "series_search", lambda slug: {"books": {}})
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    assert run("fix", "fao-crops-1953/p2/table/r009/n_1950_51", "--to", "76 800", "--seen", "*76 800*", "--reason", "printed italic") == 0
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "italic", "--looked", "the 1949-1961 editions' symbols") == 0
    assert "italic type" not in {u["mark"] for u in G.unexplained(el)}
    [m] = G.meanings(el, el.state())[("r009", "n_1950_51")]
    assert m.kinds == () and m.words is None


def test_a_type_entry_reaches_figures_not_the_labels_set_in_the_same_type(books, monkeypatch):
    # fao-crops-1953 pdf 179-181 (tractors): 'Figures in italics are estimates'; the italic 'Total' labels are no estimate
    from diga import printrefs
    monkeypatch.setattr(printrefs, "series_search", lambda slug: {"books": {}})
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    total = _row(el, "Total")
    for col, v in (("label", "Total"), ("n_1950_51", "76 800")):
        assert run("fix", f"fao-crops-1953/p2/table/{total}/{col}", "--to", v, "--seen", f"*{v}*", "--reason", "printed italic") == 0
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "italic", "--looked", "the explanatory notes") == 0
    ms = G.meanings(el, el.state())
    assert (total, "n_1950_51") in ms and (total, "label") not in ms


def test_a_mark_printed_before_a_name_carries_its_meaning(books):
    # fao-crops-1953 pdf 65, 176: '•Réunion', '•Azores': '• Country newly included in the table'
    _fao_legend()
    el = Element(Ref.parse("fao-crops-1953/p2/table"))
    ice = _row(el, "Iceland")
    assert run("fix", f"fao-crops-1953/p2/table/{ice}/label", "--to", "•Iceland", "--seen", "•Iceland", "--reason", "bullet printed") == 0
    total = _row(el, "Total")
    assert run("fix", f"fao-crops-1953/p2/table/{total}/label", "--to", "Total*", "--seen", "Total*", "--reason", "asterisk printed") == 0
    assert (ice, "label") not in G.meanings(el, el.state())
    with pytest.raises(DigaError, match="name \\(set beside a name"):
        G.mark_of("•")
    assert run("legend", "fao-crops-1953", "--add", "--mark", "•", "--form", "name", "--words", "Country newly included in the table",
               "--kind", "new", "--at", "fao-crops-1953/p1/notes/r003") == 0
    ms = G.meanings(el, el.state())
    assert [m.kinds for m in ms[(ice, "label")]] == [("new",)]
    assert (total, "label") not in ms              # '*' beside a figure says nothing of a label
    assert not G._beside_name(G.entries("fao-crops-1953")[-1], "•12", numfmt.of("fao-crops-1953"))


@pytest.mark.legend
def test_a_unit_records_for_its_pages_a_mark_nothing_there_explains(books, monkeypatch, capsys):
    # tdc-fr-1867-1876-p1: a dot nothing in the volume explains; a unit could not hand in until a step recorded it
    from diga import runner
    H, h, unit = _unit(monkeypatch)
    assert run("legend", "fao-crops-1953", "--add", "--mark", "( )", "--words", "Component of a country total", "--kind", "component",
               "--at", "fao-crops-1953/p1/notes/r008") == 0
    assert _asked(H, h, unit) == {"...", "—"}
    monkeypatch.setattr(runner, "active_run", lambda: ({"id": "r1", "kind": "unit", "slug": "fao-crops-1953", "pages": [2]}, None))
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "...", "--looked", "this page and pdf 1's notes") != 0
    assert "--nowhere --mark M --form F --scope PAGES" in capsys.readouterr().err
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "...", "--scope", "2", "--looked", "this page and pdf 1's notes") == 0
    assert _asked(H, h, unit) == {"—"}
    [w] = G.waiting("fao-crops-1953")
    assert "is the book's step's to say" in G.describe(w)
    assert run("legend", "fao-crops-1953", "--nowhere", "--mark", "( )", "--scope", "2", "--looked", "this page") != 0
    assert "G001 gives ( ) the meaning the book prints" in capsys.readouterr().err
