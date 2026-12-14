"""A misprint kept on a cell a person settled. Real case: tdc-fr-1867-1876-p1 p333/table r041/moy_1867_1876. A review run kept the
printed mean 5,544,902 as a misprint (i088), then settled it 'not an error' (an oval 9, it thought) and held the cell 5,544,9?2 (i089);
reviewer justin read 5,544,902 at the print online (a fix, i089 closed 'corrected'). The book's check then asks for a misprint kept on
the mean, and `dig-a confirm … --outcome 'misprint kept'` crashed (TypeError: Element.issue declined, i088 being settled on that very
figure, and its None went into the list)."""
import pytest

from diga import cli, lib
from diga.element import Element, person_claim

CSV = "label,1867,1868,moy\nValeurs,100,300,290\n"
CELL = "book/p1/t/r001/moy"
FIELDS = ["--why", "misprint", "--seen", "290", "--crop", "700:[0]=2 [1]=9 [2]=0 clear",
          "--relation", "r001/1867 + r001/1868 - 2*r001/moy = -180"]


@pytest.fixture
def el(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text(CSV)
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    return Element(lib.Ref.parse("book/p1/t"))


def _as_on_p333(el):
    first = el.issue("r001", "moy", "the years give 200; printed 290", "review", found_by="reader", why=["misprint"])["id"]
    el.resolve(first, "misprint kept", "review", seen="290", why=["misprint"])
    el.resettle(first, "not an error", "review", "this face's 9 prints as an oval: held", seen="2?0")
    el.correct("r001", "moy", "2?0", "review", "held: the print does not show every digit", seen="2?0: [1] an oval")
    held = el.issue("r001", "moy", "held: the print does not show every digit", "review", found_by="reader", why=["look-alike"])["id"]
    el.decide(held, "held", "review", use="200")
    el.correct("r001", "moy", "290", "reviewer justin", "a reviewer read the print in the viewer", seen="290")
    st = el.state()
    assert st["issues"][held]["outcome"] == "corrected" and not el.open_issues()
    return first, held


def test_confirm_names_the_settled_doubt_and_its_resettle(el, capsys):
    first, held = _as_on_p333(el)
    n = len(el.events())
    for extra in ([], ["--issue", held]):
        assert cli.main(["confirm", CELL, "--outcome", "misprint kept", *FIELDS, *extra]) == 1
        err = capsys.readouterr().err
        assert "R52" in err and first in err and "'not an error'" in err
        assert f"dig-a confirm {CELL} --issue {first} --resettle --note" in err and "--outcome 'misprint kept'" in err
    assert len(el.events()) == n

    assert cli.main(["confirm", CELL, "--issue", first, "--resettle", "--note", "a reviewer read 290 at the print; the years give 200",
                     "--outcome", "misprint kept", *FIELDS]) == 0
    st = el.state()
    assert st["rows"]["r001"]["moy"] == "290"
    i = st["issues"][first]
    assert not i["open"] and i["outcome"] == "misprint kept" and i["value"] == "290"
    assert any(e["kind"] == "crop" for e in i["fact"]["evidence"]) and any(e["kind"] == "relation" for e in i["fact"]["evidence"])
    assert st["issues"][held]["outcome"] == "corrected"
    assert [e for e in el.events() if e["event"] == "correct"][-1]["by"] == "reviewer justin"

    assert cli.main(["confirm", CELL, "--outcome", "misprint kept", *FIELDS]) == 1
    assert "kept as a misprint already" in capsys.readouterr().err


def test_flag_says_which_doubt_holds_it(el, capsys):
    first, _ = _as_on_p333(el)
    capsys.readouterr()
    assert cli.main(["flag", CELL, "--why", "misprint", "--reason", "the years give 200"]) == 0
    out = capsys.readouterr().out
    assert "not raised" in out and first in out and "already open" not in out


def test_a_person_restoration_stays_and_the_misprint_is_kept_beside_it(el, capsys):
    el.correct("r001", "moy", "2?0", "review", "held", seen="2?0")
    rid = el.issue("r001", "moy", "held", "review", found_by="reader", why=["look-alike"])["id"]
    el.decide(rid, "a reviewer takes 290", "reviewer justin", use="290", evidence=["close-look"],
              settles=[person_claim("reviewer justin", "2?0", "290")])
    capsys.readouterr()
    assert cli.main(["confirm", CELL, "--issue", rid, "--outcome", "misprint kept", *FIELDS]) == 1
    err = capsys.readouterr().err
    assert "R122" in err and rid in err and "reviewer justin" in err
    assert cli.main(["confirm", CELL, "--outcome", "as printed", "--seen", "2?0"]) == 1
    assert "R122" in capsys.readouterr().err

    assert cli.main(["confirm", CELL, "--outcome", "misprint kept", *FIELDS[:4], "--relation", "r001/1867 + r001/1868 = 400"]) == 0
    st = el.state()
    mine = st["issues"][rid]
    assert mine["open"] and mine["use"] == "290" and mine["settles"][0]["kind"] == "person"
    kept = [i for i in st["issues"].values() if i["id"] != rid and i.get("outcome") == "misprint kept"]
    assert len(kept) == 1 and kept[0]["col"] == "moy"


def test_a_reviewers_second_answer_on_a_figure_a_person_checked_is_recorded(el):
    from diga import viewer
    d = {"ref": "book/p1/t", "row": "r001", "col": "moy", "by": "reviewer justin"}
    assert viewer.settle_cell("book", {**d, "action": "as_printed", "value": "290"})["settled"]
    assert viewer.settle_cell("book", {**d, "action": "as_printed", "value": "290"})["settled"]
    out = viewer.settle_cell("book", {**d, "action": "as_printed", "value": "290", "confidence": "low"})
    assert out["open"] and el.state()["issues"][out["open"][0]]["confidence"] == "low"


def test_confirm_no_doubt_misprint_kept_on_a_settled_figure_refuses_and_never_crashes(el, capsys):
    """tdc-fr-1867-1876-p1 c395 (p310/table r036/moy_1867_1876): the same call with --no-doubt crashed with the TypeError of p333."""
    first, held = _as_on_p333(el)
    n = len(el.events())
    assert cli.main(["confirm", CELL, "--no-doubt", "--outcome", "misprint kept", *FIELDS]) == 1
    err = capsys.readouterr().err
    assert "TypeError" not in err and "Traceback" not in err and "R52" in err and first in err
    assert len(el.events()) == n
