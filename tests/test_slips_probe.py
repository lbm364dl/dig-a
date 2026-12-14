"""R115: the second judge's probe (20261120T203342-judge-c355, test_circular.py), kept as tests of the --answers gate: a diagnosis
whose evidence is the reading being adopted answers nothing; a diagnosis covers only the cells its evidence shows; the one-step
paths (import --adopt) leave the uncovered changed cells doubted, as import then adopt does. A book made in tmp."""
import os

import pymupdf
import pytest

from diga import cli, lib, slips
from diga.element import Element

NAMES = ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea", "Jaffna", "Kandy", "Lombok"]


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "judge probe")
    true = [(n, str(101 + 7 * i), str(500 + 11 * i), str(900 + 13 * i)) for i, n in enumerate(NAMES)]
    doc = pymupdf.open()
    page = doc.new_page()
    for i, (n, a, b, c) in enumerate(true):
        y = 120 + 20 * i
        page.insert_text((72, y), n)
        for x, v in ((300, a), (380, b), (460, c)):
            page.insert_text((x, y), v)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the probe"]) == 0
    csv = tmp_path / "t.csv"
    csv.write_text("label,a,b,c\n" + "\n".join(",".join(t) for t in true) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "first"]) == 0
    # the gate as an agent meets it: the maintainer's exemption taken away inside slips.answered only
    orig = slips.answered

    def strict(*a, **k):
        m = os.environ.pop("DIGA_MAINTAINER", None)
        try:
            return orig(*a, **k)
        finally:
            if m:
                os.environ["DIGA_MAINTAINER"] = m
    monkeypatch.setattr(slips, "answered", strict)
    return tmp_path, true


def _typed(tmp_path, true, name):
    rows = [list(t) for t in true]
    for i in range(12):
        rows[i][3] = str(int(rows[i][3]) + 1)        # every c cell changed: 12 cells
    f = tmp_path / name
    f.write_text("label,a,b,c\n" + "\n".join(",".join(r) for r in rows) + "\n")
    return f


def _el():
    return Element(lib.Ref.parse("book/p1/t1"))


def test_a_reading_is_no_evidence_for_its_own_adoption(book):
    tmp_path, true = book
    el = _el()
    assert cli.main(["import", "book/p1/t1", str(_typed(tmp_path, true, "typed.csv")), "--method", "typed by the agent"]) == 0
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    assert cli.main(["adopt", "book/p1/t1", rid, "--reason", "typed"]) == 1      # the gate is on
    assert len([i for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"]) == 12
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001..r012", "--from-reading", rid]) == 0
    [d] = [i["id"] for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    assert cli.main(["adopt", "book/p1/t1", rid, "--reason", "typed", "--answers", d]) == 1     # circular: refused
    assert el.state()["base"] != rid
    assert len([i for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"]) == 12


def test_one_disagreement_answers_for_its_own_cell_only(book):
    tmp_path, true = book
    el = _el()
    assert cli.main(["import", "book/p1/t1", str(_typed(tmp_path, true, "typed2.csv")), "--method", "typed by the agent"]) == 0
    rid = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
    one = [i["id"] for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"][0]
    assert cli.main(["adopt", "book/p1/t1", rid, "--reason", "typed", "--answers", one]) == 0
    assert len([i for i in el.open_issues() if i["found_by"] == f"disagreement:{rid}"]) == 11


def test_a_crop_of_one_cell_covers_that_cell_however_wide_the_rows(book):
    tmp_path, true = book
    el = _el()
    # R119: twelve lines are not shown by one cell; two cells at the ends show the run, and cover those two cells only
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001..r012", "--cols", "c", "--crop", "300: r001/c=901"]) == 1
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001..r012", "--cols", "c", "--crop",
                     "300: r001/c=901 r012/c=1044"]) == 0
    [d] = [i for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    assert d["detail"]["shows"] == ["r001/c", "r012/c"] and slips.covered([d], el.state()) == {("r001", "c"), ("r012", "c")}


def test_import_adopt_leaves_the_uncovered_changed_cells_doubted(book):
    tmp_path, true = book
    el = _el()
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001", "--cols", "c", "--crop", "300: r001/c=901"]) == 0
    [d] = [i["id"] for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    assert cli.main(["import", "book/p1/t1", str(_typed(tmp_path, true, "typed3.csv")), "--method", "typed", "--adopt", "typed",
                     "--answers", d]) == 0
    st = el.state()
    assert all(st["rows"][f"r{i + 1:03d}"]["c"] == str(901 + 13 * i) for i in range(12))       # the 12 cells changed
    open_on_c = sorted(i["row"] for i in el.open_issues() if i.get("col") == "c")
    assert len(open_on_c) == 11 and "r001" not in open_on_c        # covered by the crop: closed; the 11 others stay open


def test_a_crop_names_a_figure_printed_with_thousands_spaces():
    # fao-crops-1953 c086, fao-crops-1960 c013: '2 811' was cut at the space, the diagnosis refused until typed without it
    assert slips.crop_figs("400: r012/c03=2 811 r013/c03=5") == [("r012", "c03", "2 811"), ("r013", "c03", "5")]
    assert slips.crop_figs("300: r003/b=1 150, r004/b=3 663 872; faint") == [("r003", "b", "1 150"), ("r004", "b", "3 663 872")]
    assert slips.crop_figs("600: r001/x='6 820' r002/y=\"1 234 567\"") == [("r001", "x", "6 820"), ("r002", "y", "1 234 567")]
    assert slips.crop_figs("300: r003/b=522 r008/b=577 r009/b=- r010/b=...") == [
        ("r003", "b", "522"), ("r008", "b", "577"), ("r009", "b", "-"), ("r010", "b", "...")]
    assert slips.crop_figs("300: r003/b=12.5 (a bit faint)") == [("r003", "b", "12.5")]


def test_a_diagnosis_keeps_a_spaced_figure_whole(book):
    tmp_path, true = book
    el = _el()
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001..r012", "--cols", "c", "--crop",
                     "300: r001/c=9 01 r012/c=1 044"]) == 0
    [d] = [i for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    assert d["detail"]["evidence"]["crop"]["saw"] == {"r001/c": "9 01", "r012/c": "1 044"}


def test_a_keys_look_alike_readings_are_candidates_of_the_key(book, capsys):
    # fao-crops-1961 c024, c031, fao-crops-1960 c020: a raised key blob, 4 or 5, had no place: --candidates took only the figure's
    tmp_path, true = book
    el = _el()
    assert cli.main(["flag", "book/p1/t1/r003/c", "--why", "other", "--reason", "raised key 4 or 5", "--candidates", "^4^|^5^"]) == 1
    assert "has none set aside or written" in capsys.readouterr().err
    assert cli.main(["key", "book/p1/t1/r003/c", "--set", "^?^", "--seen", "926 with a raised blob"]) == 0
    assert cli.main(["flag", "book/p1/t1/r003/c", "--why", "other", "--reason", "raised key 4 or 5", "--candidates", "^4^|^5^"]) == 0
    [i] = [i for i in el.open_issues("r003", "c") if (i.get("fact") or {}).get("evidence")]
    [e] = [e for e in i["fact"]["evidence"] if e["kind"] == "candidates"]
    assert e["of"] == "key" and e["values"] == ["^4^", "^5^"] and e["key"] == "^?^"
    from diga import aligned
    assert not {"^4^", "^5^"} & set(aligned.named_values(el, el.state(), "r003", "c"))      # no figure the sums are asked about
    # the whole cell with its key read otherwise is the key's candidates too; the figure's own still go as before
    assert cli.main(["flag", "book/p1/t1/r003/c", "--why", "other", "--reason", "key again", "--candidates", "926 ^4^|926 ^5^"]) == 0
    assert cli.main(["flag", "book/p1/t1/r004/c", "--why", "other", "--reason", "3 or 8", "--candidates", "939|989"]) == 0
