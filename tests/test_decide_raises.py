"""decide on a cell with no doubt of its own raises the cell's doubt and decides it (censo-ejidal c018, mappas c062: a dig-a flag
was needed first); a doubt on the cell's line is not the cell's, for decide and hold alike (censo-ejidal c015)."""
import pytest

from diga import cli, lib
from diga.element import Element

CSV = "region,a,b,total\nBantam,120,30,150\nBatavia,200,40,240\nTotal,320,70,390\n"


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text(CSV, encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    return Element(lib.Ref.parse("book/p1/t"))


def own(el, row, col):
    return [i for i in el.state()["issues"].values() if i.get("row") == row and i.get("col") == col]


def test_decide_on_a_cell_with_no_doubt_raises_its_own(table, capsys):
    el = table
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "a worn digit; the 2 is likely", "--use", "120",
                     "--why", "faint", "--evidence", "no-support"]) == 0
    (i,) = own(el, "r001", "a")
    assert i["open"] and i["found_by"] == "decide" and i["why"] == ["faint"] and i.get("use") == "120"
    assert "raised by this decision" in capsys.readouterr().out


def test_decide_without_why_on_such_a_cell_is_refused_and_writes_nothing(table):
    el = table
    n = len(el.events())
    assert cli.main(["decide", "book/p1/t/r001/a", "--decision", "worn", "--use", "120", "--evidence", "no-support"]) != 0
    assert len(el.events()) == n


def test_a_doubt_on_the_line_is_not_the_cells(table):
    el = table
    line = el.issue("r002", None, "the line does not add up", "test", found_by="check:sum", why=["other"])["id"]
    assert cli.main(["decide", "book/p1/t/r002/a", "--decision", "a blotted 0", "--use", "200",
                     "--why", "smudge", "--evidence", "row-identity"]) == 0
    st = el.state()
    assert st["issues"][line].get("use") is None and st["issues"][line]["open"]
    (i,) = own(el, "r002", "a")
    assert i.get("use") == "200"


def test_hold_on_a_cell_whose_line_has_a_doubt_raises_the_cells(table):
    el = table
    line = el.issue("r002", None, "the line does not add up", "test", found_by="check:sum", why=["other"])["id"]
    assert cli.main(["hold", "book/p1/t/r002/b", "--to", "4?", "--seen", "4 and a blot", "--decision", "the line total gives 40",
                     "--use", "40", "--why", "smudge", "--evidence", "row-identity"]) == 0
    st = el.state()
    assert st["issues"][line].get("use") is None
    (i,) = own(el, "r002", "b")
    assert i["open"] and i.get("use") == "40"


def test_evidence_crops_of_calls_at_once_do_not_share_a_file(table, monkeypatch):
    """fao-crops-1952 c005/c006: every fix rendered to one _evidence.png and moved it; two agents at once lost each other's file."""
    from diga import pdf
    seen = []
    real = pdf.render
    def render(path, page, out, dpi=120, box=None):
        seen.append(out.name)
        return real(path, page, out, dpi, box)
    monkeypatch.setattr(pdf, "render", render)
    el = table
    st = el.state()
    a = cli._evidence(el, st, "r001", "a", [10, 10, 100, 50])
    b = cli._evidence(el, st, "r001", "b", [10, 60, 100, 90])
    assert len(set(seen)) == 2 and all(n.startswith("_evidence-") for n in seen)
    assert (el.dir / a["crop"]).exists() and (el.dir / b["crop"]).exists()
    assert not list(lib.cache_dir("book").glob("_evidence*"))


def test_a_blank_cell_a_sum_settles_is_restored_by_a_claim(table, tmp_path):
    """censo-ejidal c028: a figure the print omits (a blank cell) that the column total settles could not be restored by a claim."""
    f = tmp_path / "t2.csv"
    f.write_text("region,a,b,total\nBantam,,30,150\nBatavia,200,40,240\nTotal,320,70,390\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/u", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/u"))
    assert cli.main(["decide", "book/p1/u/r001/a", "--decision", "not printed; the column total gives 120", "--use", "130",
                     "--settled-by", "sum:r003/a=r001/a+r002/a", "--why", "not-printed", "--evidence", "column-sum"]) != 0   # does not close
    assert cli.main(["decide", "book/p1/u/r001/a", "--decision", "not printed; the column total gives 120", "--use", "120",
                     "--settled-by", "sum:r003/a=r001/a+r002/a", "--why", "not-printed", "--evidence", "column-sum"]) == 0
    (i,) = own(el, "r001", "a")
    assert i.get("use") == "120" and el.state()["rows"]["r001"]["a"] == ""          # the print stays blank


def test_a_reading_over_the_whole_page_counts_as_read_whole():
    """censo-ejidal c033: a page first read in a lower region kept asking 'the build has not been read' after a whole-page reread."""
    from diga import refresh
    assert refresh.whole_page(None) and refresh.whole_page([0, 0, 1000, 1000]) and refresh.whole_page([2, 3, 998, 1000])
    assert not refresh.whole_page([0, 400, 1000, 1000])
