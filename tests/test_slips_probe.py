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
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "judge probe")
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
    assert cli.main(["diagnose", "book/p1/t1", "--kind", "misread", "--rows", "r001..r012", "--cols", "c", "--crop", "300: r001/c=901"]) == 0
    [d] = [i for i in el.open_issues() if i["found_by"] == "agent:diagnosis"]
    assert d["detail"]["shows"] == ["r001/c"] and slips.covered([d], el.state()) == {("r001", "c")}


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
