"""The book's index of lines (across.book_lines) kept between commands under the book's cache (memo/lines): a listing of one table
read every table of the book again, twice, on every call (tdc-fr-1867-1876-p1 pdf 256, 2026-11-30: `dig-a issues` over 8 minutes
in a unit). Each table's lines are kept with what says they are as they were (its event log, its pin file, the pages a part that
starts mid-block takes its heading from); a table that changed is read again, and only it."""
import multiprocessing
import os

import pytest

from diga import across, cli, lib, structure
from diga.element import Element


@pytest.fixture
def library(tmp_path, monkeypatch):
    import pymupdf
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    monkeypatch.delenv("DIGA_MEMO", raising=False)
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 100), "a page")
    doc.save(tmp_path / "book.pdf")
    assert cli.main(["add", str(tmp_path / "book.pdf"), "--slug", "book", "--from", "made for the test"]) == 0
    tables = {"book/p1/t1": "# SUÈDE.\n | | Peaux de phoque | 1,200\n | | Laines | 300\n",
              "book/p2/t1": "# NORVÈGE.\n | | Peaux de phoque | 800\n | | Laines | 75\n",
              "book/p3/t1": " | | Peaux de phoque | 640\n | | Laines | 12\n",
              "book/p3/t2": "# PEAUX DE PHOQUE.\n | | Suède | 1,200\n | | Norvège | 800\n"}
    for ref, text in tables.items():
        f = tmp_path / "t.txt"
        f.write_text(text, encoding="utf-8")
        assert cli.main(["import", ref, str(f), "--lines", "--columns", "goods,unit,country,a", "--method", "typed"]) == 0
    return tmp_path


def new_process():
    """What a new dig-a command starts with: nothing in memory."""
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, across._WEIGHTS, across._RESTING, structure._DERIVED,
              structure._TEXT_COLUMNS):
        m.clear()


@pytest.fixture
def parts(monkeypatch):
    got = []
    real = across._part_lines

    def counted(el, st, fmt):
        got.append(str(el.ref))
        return real(el, st, fmt)
    monkeypatch.setattr(across, "_part_lines", counted)
    return got


def walked(monkeypatch):
    """book_lines as it was: every table of the book read in this process."""
    monkeypatch.setenv("DIGA_MEMO", "0")
    new_process()
    out = across.book_lines("book")
    monkeypatch.delenv("DIGA_MEMO")
    new_process()
    return out


def test_a_second_command_reads_no_table_again(library, parts, monkeypatch):
    want = walked(monkeypatch)
    parts.clear()
    assert across.book_lines("book") == want
    assert sorted(parts) == ["book/p1/t1", "book/p2/t1", "book/p3/t1", "book/p3/t2"]
    assert across.lines_path("book").exists()
    parts.clear()
    new_process()
    assert across.book_lines("book") == want
    assert parts == []


def test_a_part_that_starts_mid_block_takes_the_heading_of_the_part_before(library, monkeypatch):
    got = {(x["ref"], x["row"]): x["head"] for x in across.book_lines("book")}
    assert got[("p3/t1", "r001")] == "NORVÈGE."                     # p3/t1 prints no heading: its block began on pdf 2
    new_process()
    assert {(x["ref"], x["row"]): x["head"] for x in across.book_lines("book")} == got
    assert across.book_lines("book") == walked(monkeypatch)


def test_a_change_to_one_table_reads_again_only_it_and_the_parts_that_may_go_on_from_its_page(library, parts, monkeypatch):
    across.book_lines("book")
    new_process()
    parts.clear()
    assert cli.main(["fix", "book/p1/t1/r003/a", "--to", "301", "--seen", "301", "--reason", "the tail of a 1"]) == 0
    new_process()
    got = across.book_lines("book")
    assert sorted(parts) == ["book/p1/t1", "book/p3/t1"]        # p3/t1 starts mid-block: its heading may come from pdf 1 or 2
    assert {x["row"]: x["figs"]["a"] for x in got if x["ref"] == "p1/t1"}["r003"] == "301"
    assert got == walked(monkeypatch)


def test_a_new_heading_on_the_page_before_reaches_the_part_that_goes_on_from_it(library, parts, monkeypatch):
    across.book_lines("book")
    f = library / "t.txt"
    f.write_text("# DANEMARK.\n | | Peaux de phoque | 800\n | | Laines | 75\n", encoding="utf-8")
    assert cli.main(["import", "book/p2/t2", str(f), "--lines", "--columns", "goods,unit,country,a", "--method", "typed"]) == 0
    new_process()
    parts.clear()
    got = across.book_lines("book")
    assert sorted(parts) == ["book/p2/t2", "book/p3/t1"]           # p3/t1 keeps its lines; its heading is the new last one of pdf 2
    assert {(x["ref"], x["row"]): x["head"] for x in got}[("p3/t1", "r001")] == "DANEMARK."
    assert got == walked(monkeypatch)


def test_an_index_cut_short_or_from_other_code_is_built_again(library, parts, monkeypatch):
    want = across.book_lines("book")
    across.lines_path("book").write_bytes(b"\x80\x05not a pickle")
    new_process()
    parts.clear()
    assert across.book_lines("book") == want and len(parts) == 4
    monkeypatch.setattr("diga.track.code_version", lambda: "other code")
    new_process()
    parts.clear()
    assert across.book_lines("book") == want and len(parts) == 4


def _build(home: str, q):
    os.environ["DIGA_HOME"] = home
    new_process()
    q.put([(x["ref"], x["row"], x["head"], x["figs"]) for x in across.book_lines("book")])


def test_two_commands_building_the_index_at_once_both_get_the_book(library, monkeypatch):
    want = [(x["ref"], x["row"], x["head"], x["figs"]) for x in walked(monkeypatch)]
    across.lines_path("book").unlink(missing_ok=True)
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    ps = [ctx.Process(target=_build, args=(str(lib.home()), q)) for _ in range(2)]
    for p in ps:
        p.start()
    got = [q.get(timeout=120) for _ in ps]
    for p in ps:
        p.join(timeout=60)
    assert got == [want, want]
    assert not list(across.lines_path("book").parent.glob("*.tmp"))
    new_process()
    assert [(x["ref"], x["row"], x["head"], x["figs"]) for x in across.book_lines("book")] == want


def test_the_doubts_of_one_table_name_lines_elsewhere_without_reading_the_book(library, parts, monkeypatch):
    across.book_lines("book")
    new_process()
    parts.clear()
    states = []
    real = Element.state

    def counted(self, *a, **k):
        states.append(str(self.ref))
        return real(self, *a, **k)
    monkeypatch.setattr(Element, "state", counted)
    el = Element(lib.Ref.parse("book/p3/t2"))
    got = across.elsewhere(el, el.state(), "r002", ["1,200"])
    assert [x["ref"] for x in got["lines"]] == ["p1/t1"] and got["lines"][0]["holds"] == ["1,200"]
    assert parts == [] and "book/p2/t1" not in states                # no other table's state was read
