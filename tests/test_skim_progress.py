"""Coordinator's item 2 (2026-11-25): the TDC plan's skim of 578 pages hit a 20-minute timeout and printed nothing, though each page seen
was kept. A long skim says what it covers and prints each page as it is seen; a rerun goes on where it stopped."""
from diga import cli, lib, readers

from test_diga import library, run  # noqa: F401  (the fixture)


def test_a_long_skim_says_each_page_as_it_comes_and_a_rerun_goes_on(library, monkeypatch, capsys):
    s = lib.source("book")
    monkeypatch.setitem(s, "pdf_pages", 12)
    monkeypatch.setattr(lib, "source", lambda slug: s)
    seen = []

    def skim(slug, p):
        seen.append(p)
        if p == 5:
            raise lib.DigaError("the gateway gave no answer")
        return {"pdf_page": p, "kind": "table", "printed": str(p + 10), "heading": f"Tableau {p}"}
    monkeypatch.setattr(readers, "skim", skim)
    assert run("skim", "book", "1", "10") == 0
    out = capsys.readouterr().out
    assert "10 to glance at now" in out and "a skim cut short loses nothing" in out
    assert out.count("/10] ") == 10 and "p5: could not be skimmed" in out and "book/p7  table    printed     17" in out
    assert "in all: 9 of 10 pages known" in out
    seen.clear()
    assert run("skim", "book", "1", "10") == 0         # only the page not seen is asked again
    assert seen == [5]
