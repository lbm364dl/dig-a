"""R136: what a book does not say, its series may. dig-a says which books of the library belong together, searches a series (or the
whole library) in one call, keeps that search, and a key of the book explained nowhere is recorded once with where it was looked for:
asked on the one table where it is recorded until the series was searched, then on none."""
import json

import pymupdf
import pytest

from diga import cli, lib, printrefs, series
from diga.element import Element


def run(*argv):
    return cli.main(list(argv))


@pytest.mark.parametrize("slug, want", [
    ("fao-crops-1953", "fao-crops"), ("iia-1938-39", "iia"), ("iia-1909-21-crop-tables", "iia"), ("hertslet-africa-1896-v1", "hertslet-africa"),
    ("tdc-fr-1867-1876-p1", "tdc-fr"), ("ziyuan-2012", "ziyuan"), ("book", None), ("1953-crops", None), ("anuario-es-1908", "anuario-es"),
])
def test_a_series_is_inferred_from_the_slug_up_to_its_first_year(slug, want):
    assert series.inferred(slug) == want


def _book(tmp_path, slug, lines):
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(lines + ["filler words here"] * 8):        # enough words for a text layer
        page.insert_text((72, 100 + 20 * i), line)
    pdf = tmp_path / f"{slug}.pdf"
    doc.save(pdf)
    assert run("add", str(pdf), "--slug", slug, "--from", "made for the test") == 0


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    _book(tmp_path, "crops-1950", ["Production of maize", "Europe (632) 1 768", "filler words"])
    _book(tmp_path, "crops-1951", ["Explanatory notes", "Figures in parentheses are components of a total", "filler"])
    _book(tmp_path, "other-1950", ["Figures in parentheses mean something else here"])
    for name in ("ta", "tb"):
        f = tmp_path / f"{name}.csv"
        f.write_text("country,area\nEastern,(632)\nWestern,(1 136)\nGermany,1 768\n", encoding="utf-8")
        assert run("import", f"crops-1950/p1/{name}", str(f), "--method", "typed by hand") == 0
    return tmp_path


def test_which_books_belong_together_recorded_over_inferred(shelf, capsys):
    assert series.members("crops-1950") == ["crops-1951"] and series.of("crops-1950")["how"] == "inferred"
    assert series.groups() == {"crops": ["crops-1950", "crops-1951"], "other": ["other-1950"]}
    assert run("fact", "other-1950", "series", "crops", "--basis", "the same yearbook under another name (test)") == 0
    assert series.members("crops-1950") == ["crops-1951", "other-1950"] and series.of("other-1950")["how"] == "recorded"
    assert run("fact", "crops-1951", "series", "none", "--basis", "a different work (test)") == 0
    assert series.members("crops-1950") == ["other-1950"] and series.of("crops-1951")["name"] is None
    capsys.readouterr()
    assert run("series", "crops-1950") == 0
    assert "with other-1950" in capsys.readouterr().out


def test_find_searches_the_series_and_keeps_the_search(shelf, capsys):
    capsys.readouterr()
    assert run("find", "crops-1950", "parenthes", "--series") == 0
    out = capsys.readouterr().out
    assert "== crops-1951" in out and "crops-1951/p1" in out and "other-1950" not in out
    assert "searched 2 books for /parenthes/: hits in 1 (crops-1951 1)" in out
    kept = [json.loads(x) for x in (lib.home() / "cache" / "crops-1950" / "finds.jsonl").read_text().splitlines()]
    assert kept[-1]["scope"] == "series" and kept[-1]["books"]["crops-1951"]["hits"] == 1
    assert printrefs.series_search("crops-1950")["pattern"] == "parenthes"
    capsys.readouterr()
    assert run("find", "crops-1950", "parenthes", "--library") == 0
    assert "other-1950/p1" in capsys.readouterr().out


def test_a_key_said_nowhere_is_looked_for_in_the_series_first(shelf, capsys):
    assert printrefs.series_search("crops-1950") is False          # other editions, no search kept
    args = ("refs", "crops-1950/p1/ta", "--add", "--kind", "key", "--mark", "( )", "--printed", "( )", "--none", "not-found", "--looked", "p1",
            "--why", "nothing in the book says what the brackets mean")
    capsys.readouterr()
    assert run(*args) != 0
    err = capsys.readouterr()
    assert "R136" in err.err + err.out and "dig-a find crops-1950" in err.err + err.out
    assert run("find", "crops-1950", "brackets", "--series") == 0
    assert run(*args) == 0
    rec = printrefs.recorded(Element(lib.Ref.parse("crops-1950/p1/ta")))[-1]
    assert rec["target"]["searched"]["series"]["books"]["crops-1951"]["of"] == 1
    # a numbered note is each table's own: never asked about the series
    assert not printrefs.book_wide("note", "3") and printrefs.book_wide("note", "*") and printrefs.book_wide("key", "italic")


def test_a_book_key_said_nowhere_is_asked_once_and_not_again_after_the_series(shelf):
    ta, tb = (Element(lib.Ref.parse(f"crops-1950/p1/{n}")) for n in ("ta", "tb"))
    assert [u["state"] for u in printrefs.unexplained(ta)] == ["not-looked"] == [u["state"] for u in printrefs.unexplained(tb)]
    # recorded before the series was searched (as a book's earlier record): asked on that table only, with the series to search
    printrefs.record(ta, "key", {"type": "none", "because": "not-found", "looked": "p1", "searched": {"pages": 1, "of": 1}}, "test",
                     mark="( )", text="figures printed in parentheses", why="not explained in this copy")
    printrefs._KEYS.clear()
    got = printrefs.unexplained(ta)
    assert len(got) == 1 and "--series" in got[0]["why"] and printrefs.unexplained(tb) == []
    assert [s["series"] for s in printrefs.book_stated("crops-1950")] == [False]
    # recorded again after the series was searched: asked on no table; said once for the book
    assert run("find", "crops-1950", "parenthes", "--series") == 0
    assert run("refs", "crops-1950/p1/tb", "--add", "--kind", "key", "--mark", "( )", "--printed", "( )", "--none", "not-found", "--looked", "p1; crops-1951 p1",
               "--why", "crops-1951 p1 says components of a total; not this book") == 0
    printrefs._KEYS.clear()
    assert printrefs.unexplained(ta) == [] == printrefs.unexplained(tb)
    st = printrefs.book_stated("crops-1950")
    assert len(st) == 1 and st[0]["series"] and st[0]["books"] == ["crops-1951"] and st[0]["at"] == "crops-1950/p1/tb"


def test_a_book_with_no_other_edition_needs_no_series_search(shelf):
    assert run("fact", "crops-1951", "series", "none", "--basis", "test") == 0
    assert printrefs.series_search("crops-1950") is None
    ta = Element(lib.Ref.parse("crops-1950/p1/ta"))
    assert run("refs", "crops-1950/p1/ta", "--add", "--kind", "key", "--mark", "( )", "--printed", "( )", "--none", "not-found", "--looked", "p1",
               "--why", "not explained") == 0
    printrefs._KEYS.clear()
    assert printrefs.unexplained(ta) == []
