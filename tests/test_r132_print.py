"""R132, after the test triage of 2026-11-26: a sum does not overrule the print, and a gap keeps its record.

Regression cases are real rows of tabgencom-fr-1928-p1 (tests/data/r132/print_rows.json, cut from the library on 2026-11-26), with
the vision model's reading of the same lines and the doubts as they stood:

- p311/left r046 cs_net: the import and the vision model read 931 (the OCR's word too); a unit held it '9?1' ("middle digit faint,
  3 or 7") because the block's total 16.013 closes only with 971, and the triage settled 971 on that sum: the checker took it, the
  held digit counting as unknown. The print shows a 3.
- p62/imp r060 c05: typed 1.734, paddle on the crop 1.734, the vision model 1.731 on the table and on the crop. The triage held it
  '1.73?' and settled 1.731 on its block's sum. Three looks read the 4 of this face.
- p83/exp r091 (TURQUIE, 66 lines over p83 and p84, TOTAUX on p84/exp r039): commerce spécial 20 over; p78/exp r043..r083 under
  r084: commerce général 10 over. The triage closed cells of both as printed, and the gaps were then recorded nowhere."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import across, aligned, cli, facts, lib, settles
from diga.element import Element

DATA = json.loads((Path(__file__).parent / "data" / "r132" / "print_rows.json").read_text(encoding="utf-8"))


@pytest.fixture
def book(tmp_path, monkeypatch):
    """The parts as the import read them (a cell held since holds what it held before), the vision model's reading beside."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(320):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"decimal": ","}
    src.write_text(json.dumps(s), encoding="utf-8")
    for part, d in DATA.items():
        before = {(h["row"], h["col"]): h["before"] for h in d.get("held") or []}
        rows = [{"id": r["id"], "cells": {c: before.get((r["id"], c), v) if "?" in str(v or "") else v for c, v in r["cells"].items()}}
                for r in d["rows"]]
        el = Element(lib.Ref.parse(f"book/{part}"))
        el.add_reading("table", d["columns"], rows, {"reader": "import"}, "typist", header=d["header"] or None)
        for r, role in d["roles"].items():
            el.set_role(r, role, "typist")
        if d.get("model"):
            el.add_reading("table", d["columns"], d["model"], {"reader": "vlm", "model": "test"}, "reader")
        if part == "p311/left":        # the OCR's word reads 931 there too: the second family that puts the 3 on record
            el.add_reading("table", d["columns"], rows, {"reader": "paddle", "model": "test"}, "reader")
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, across._WEIGHTS, across._RESTING, aligned._CELLS, aligned._ALIGNED):
        m.clear()
    # the values of the country pages are printed in thousands of francs, and their blocks add to the unit: dig-a reads that from
    # the block sums of the two parts before and after (across.exact_kind; on the real book p82/exp, p84/exp, p86/exp give it for
    # p83-p84, p62/imp and p63/imp for p62). The fixture carries the blocks of the cases only, so it is given here
    monkeypatch.setattr(across, "exact_kind", lambda el, st, fmt: True)
    return lambda part: Element(lib.Ref.parse(f"book/{part}"))


def _doubt(el, part, row, col):
    d = next(i for i in DATA[part]["issues"] if (i["row"], i["col"]) == (row, col))
    return el.issue(row, col, d["reason"], "unit", found_by=d["found_by"], detail=d["detail"], why=d["why"], evidence=d["evidence"])["id"]


def _fresh():
    aligned._CELLS.clear()


# ---- 3. a sum does not overrule the print ------------------------------------------------------------------------------------------

def test_holding_a_digit_the_readings_read_is_said_with_their_digits(book, capsys):
    el = book("p311/left")
    assert el.state()["rows"]["r046"]["cs_net"] == "931"
    capsys.readouterr()
    assert cli.main(["hold", "book/p311/left/r046/cs_net", "--to", "9?1", "--seen", "9?1: middle digit faint at 800 dpi (3 or 7)",
                     "--use", "9?1", "--why", "smudge", "--evidence", "column-sum", "--decision", "middle digit 3 or 7"]) == 0
    out = capsys.readouterr().out
    assert "the readings of this cell read a digit where '9?1' holds one (3: the table as it was imported, the vision model on the table, paddle on the table)" in out
    note = next(line for line in out.splitlines() if "note:" in line)
    assert "3 is on record (the OCR engines and the vision model): if you see it on the crop, the cell is 931" in note
    assert "if the place cannot be told, the cell keeps its ? with 931 to use (dig-a decide … --use 931 --settled-by read:" in note
    assert "only with a look that names it on a crop" in note and "\"cannot tell\" does not undo a digit on record" in note
    assert "person" not in note
    # what the evidence says at the doubt: the sum's figure, who reads what at that digit, and the three true next steps
    _fresh()
    said = "\n".join(aligned.tell(el, "r046", "cs_net"))
    assert "arithmetic would give 971 where the cell shows no digit, and at that digit every reading of the cell reads otherwise (3: " in said
    assert '--crop "DPI:[1]=7 what the crop shows"' in said and "dig-a fix book/p311/left/r046/cs_net --to 931" in said
    assert "arithmetic gives what the print does not show" not in said


def test_a_sum_does_not_give_a_digit_every_reading_reads_otherwise(book, capsys):
    """tabgencom p311/left r046 cs_net '9?1': 971 on the block's sum was taken by the checker; the print shows a 3."""
    el = book("p311/left")
    el.correct("r046", "cs_net", "9?1", "unit", "held: the print does not show every digit", "9?1: middle digit faint at 800 dpi (3 or 7)")
    iid = el.issue("r046", "cs_net", "held: the print does not show every digit", "unit", why=["smudge"])["id"]
    _fresh()
    st = el.state()
    claim = "sum:r047/cs_net=r041/cs_net..r046"
    ps = settles.print_says(el, st, "r046", "cs_net", "971")
    assert ps["verdict"] == "otherwise" and ps["gives"] == "7" and set(ps["other"]) == {"3"} and not ps["same"]
    with pytest.raises(lib.DigaError, match=r"the evidence gives 7 at digit \[1\] of '9\?1', and every reading of the cell reads otherwise \(3: .*"
                                             r"A sum gives a digit only where the print shows none.*dig-a fix book/p311/left/r046/cs_net --to 931"):
        settles.check(el, st, "r046", "cs_net", "971", claim)
    assert cli.main(["decide", "book/p311/left/r046/cs_net", "--use", "971", "--settled-by", claim, "--evidence", "column-sum"]) != 0
    assert settles.restored(el, el.state(), "r046", "cs_net") is None
    # the one evidence says the same on every path: nothing is given, the bulk settle leaves it and says why
    ev = aligned.evidence(el).cell("r046", "cs_net")
    assert ev["given"] is None and ev["against"]["value"] == "971" and ev["against"]["print"]["verdict"] == "otherwise"
    x = next(x for x in aligned.settle_plan(el) if (x["row"], x["col"]) == ("r046", "cs_net"))
    assert x["act"] == "skip" and x["print"] == "otherwise" and "a sum gives a digit only where the print shows none" in x["why"]
    # the refusal's next steps are three true ones; nobody is sent to a person (R118: a person has the same scan)
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r046", "cs_net", "971", claim)
    said = str(e.value)
    assert "every reading of the cell reads otherwise (3: the table as it was imported, the vision model on the table, paddle on the table): 3 is on record "\
           "(the OCR engines and the vision model)" in said
    assert '--crop "DPI:[1]=7 what the crop shows"' in said                                     # the sum's digit named: a correction
    assert 'If you see the 3 on it: the cell takes what is printed (dig-a fix book/p311/left/r046/cs_net --to 931 --seen' in said
    # a place that cannot be told keeps its ?: nobody is pushed to write a digit as seen (judge 89c1)
    assert 'the cell keeps its ? and the digit on record is its value to use, dig-a decide book/p311/left/r046/cs_net --use 931 '\
           '--settled-by read: --crop "DPI:[1]=? what is there"' in said
    assert "person" not in said and "suggestion" not in said


def _p163(book, readers):
    """tabgencom p163/left r001..r011: the Total's cg_brut '181.73?' (cut by the edge; 161.878 + 19.858 = 181.736), with what each
    reader is given to have read of it."""
    d = json.loads((Path(__file__).parent / "data" / "r132" / "tabgencom_rows.json").read_text(encoding="utf-8"))["p163/left"]
    el = book("p163/left")
    el.add_reading("table", d["columns"], d["rows"], {"reader": "import"}, "typist", header=d["header"] or None)
    for r, role in d["roles"].items():
        el.set_role(r, role, "typist")
    for reader, last in readers:
        rows = [{"id": r["id"], "cells": dict(r["cells"], **({"cg_brut": last} if r["id"] == "r011" else {}))} for r in d["rows"]]
        el.add_reading("table", d["columns"], rows, {"reader": reader, "model": "test"}, "reader")
    _fresh()
    return el


def test_a_look_that_cannot_tell_lets_the_sum_give_a_digit_no_reading_has_on_record(book, capsys):
    """Judge 22f2: a smudge, a blot or a cut that readers guessed at needs a true way through. A crop may record that a digit
    cannot be told ('[k]=?'). Where no digit is on record for the place (the readings differ among themselves, the table itself
    held none: tabgencom p163/left r011, cut by the edge), the print then shows none: the sum gives it, the cell keeps its ?, and
    what the readings read stays on the claim."""
    el = _p163(book, [("vlm", "181.735"), ("paddle-vl", "181.738")])
    iid = el.issue("r011", "cg_brut", "the last digit is cut by the edge", "unit", why=["edge-cut"])["id"]
    _fresh()
    st = el.state()
    claim = aligned.evidence(el).cell("r011", "cg_brut")["against"]["sums"][0]["claim"]
    ps = settles.print_says(el, st, "r011", "cg_brut", "181.736")
    assert ps["verdict"] == "otherwise" and ps["on_record"] is None and set(ps["other"]) == {"5", "8"}        # one reader each: no record
    with pytest.raises(lib.DigaError, match="read: no one digit is on record"):
        settles.check(el, st, "r011", "cg_brut", "181.735", "read:", seen=[facts._crop("600:[5]=? the edge cuts it", 1)])
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r011", "cg_brut", "181.736", claim)
    said = str(e.value)
    assert "no reading of the cell reads it (5: the vision model on the table; 8: paddle-vl on the table)" in said
    assert '--crop "DPI:[5]=6 what the crop shows"' in said and '--crop "DPI:[5]=? what is there"' in said
    assert "person" not in said and "suggestion" not in said
    # the crop field takes it, and keeps it apart from the digits seen
    c = facts._crop("600:[5]=? the edge cuts the last digit", 1)
    assert c["untold"] == [5] and "digits" not in c and c["saw"] == "the edge cuts the last digit"
    assert facts._crop("700:[0]=9 [1]=? the 9 is clear, the next digit is a blot", 1) == {
        "id": "e1", "kind": "crop", "dpi": 700, "saw": "the 9 is clear, the next digit is a blot", "digits": [{"at": 0, "char": "9"}], "untold": [1]}
    with pytest.raises(lib.DigaError, match="seen .* or cannot be told .*, not both"):
        facts._crop("700:[1]=7 [1]=? both", 1)
    # not from a crop too small to show a digit of the scan
    assert settles.untold_dpi("book", 163) == 600
    capsys.readouterr()
    assert cli.main(["decide", "book/p163/left/r011/cg_brut", "--issue", iid, "--use", "181.736", "--settled-by", claim, "--evidence", "column-sum",
                     "--crop", "300:[5]=? cannot make it out"]) != 0
    assert "a digit cannot be told ([k]=?) only on a crop at 600 dpi or more" in capsys.readouterr().err
    assert settles.print_says(el, st, "r011", "cg_brut", "181.736", seen=[facts._crop("300:[5]=? too small", 1)])["verdict"] == "otherwise"
    # at 600 dpi: taken, marked
    got = settles.check(el, st, "r011", "cg_brut", "181.736", claim, seen=[c])
    assert got["readers"]["untold"]["dpi"] == 600 and set(got["readers"]["other"]) == {"5", "8"} and "seen" not in got
    assert "the 6 it gives cannot be told on the print (a crop at 600 dpi" in settles.say(got) and "the readings read 5: " in settles.say(got)
    assert cli.main(["decide", "book/p163/left/r011/cg_brut", "--issue", iid, "--use", "181.736", "--settled-by", claim, "--evidence", "column-sum",
                     "--crop", "600:[5]=? the edge cuts the last digit"]) == 0
    _fresh()
    st = el.state()
    assert st["rows"]["r011"]["cg_brut"] == "181.73?" and settles.restored(el, st, "r011", "cg_brut") == "181.736"      # the cell keeps the ?
    assert settles.print_says(el, st, "r011", "cg_brut", "181.736")["verdict"] == "untold"                               # from the record
    assert not settles.print_items("book", [163])
    # a look that reads another digit there is not overridden by one that cannot tell
    assert settles.print_says(el, st, "r011", "cg_brut", "181.736", seen=[facts._crop("700:[5]=5 the flat top of a 5", 2)])["verdict"] == "looked"


def _p121(book):
    """tabgencom p121/imp r001..r045 with r014 cg_val as the library has it read: 3.693 imported, the OCR's word and paddle on the
    crop 3.693, rapid on the crop 3.093 (given here as readings of the table by those engines); held '3.?93' by a unit because the
    block's TOTAUX closes with 3.093."""
    el = book("p121/imp")
    d = DATA["p121/imp"]
    assert el.state()["rows"]["r014"]["cg_val"] == "3.693"           # as imported
    for reader, v in (("paddle", "3.693"), ("rapid", "3.093")):
        rows = [{"id": r["id"], "cells": dict(r["cells"], **({"cg_val": v} if r["id"] == "r014" else {}))} for r in d["rows"]]
        el.add_reading("table", d["columns"], rows, {"reader": reader, "model": "test"}, "reader")
    el.correct("r014", "cg_val", "3.?93", "unit", "the block adds to TOTAUX only with 3.093", "3.?93: second digit blurred, read 6 but may be 0")
    iid = el.issue("r014", "cg_val", "CG values of the block add to TOTAUX 522.099 only with 3.093 (+600 with 3.693)", "unit", why=["faint"])["id"]
    _fresh()
    return el, iid


def test_cannot_tell_does_not_undo_a_digit_on_record(book, capsys):
    """The first round on the real book (triage 20261126T171113): "cannot be told" was recorded on some 40 cells and the sum's digit
    went in as the value to use; on a dozen and more the print shows the digit the readers read. tabgencom p121/imp r014 cg_val:
    "oval glyph, 0 or 6 not told apart" at 1000 dpi and 3.093 taken; the print shows the 6 of the 2.690 beside it. A digit on
    record for the place is what the print shows as far as anyone can read it: an agent's "cannot tell" does not let a sum put
    another there. Judge 89c1: nor is the agent sent to write the readers' digit as seen: the cell keeps its ?, the digit on
    record is the value to use (`read:`), the readers stay on the claim, the sum's gap goes on its total."""
    el, iid = _p121(book)
    st = el.state()
    claim = "sum:r045/cg_val=r002/cg_val..r044"
    look = facts._crop("1000:[1]=? oval glyph, 0 or 6 not told apart", 1)
    ps = settles.print_says(el, st, "r014", "cg_val", "3.093", seen=[look])
    assert ps["verdict"] == "table" and ps["on_record"] == "6" and ps["same"] == ["rapid on the table"] and ps["untold"]["dpi"] == 1000
    assert ps["other"] == {"6": ["the table as it was imported", "paddle on the table"]}
    assert ps["families"] == {"6": "the OCR engines and the vision model"}
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r014", "cg_val", "3.093", claim, seen=[look])
    said = str(e.value)
    assert "the readers differ (0: rapid on the table; 6: the table as it was imported, paddle on the table): 6 is on record "\
           "(the OCR engines and the vision model)" in said
    assert "The look that could not tell it (a crop at 1000 dpi) does not undo that: what is on record is what the print shows as far as anyone can read it" in said
    assert '--crop "DPI:[1]=0 what the crop shows"' in said                                     # a claim someone can check
    assert 'dig-a decide book/p121/imp/r014/cg_val --use 3.693 --settled-by read: --crop "DPI:[1]=? what is there"' in said
    assert "If you see the 6 on it: the cell takes what is printed (dig-a fix book/p121/imp/r014/cg_val --to 3.693 --seen" in said
    capsys.readouterr()
    assert cli.main(["decide", "book/p121/imp/r014/cg_val", "--issue", iid, "--use", "3.093", "--settled-by", claim, "--evidence", "column-sum",
                     "--crop", "1000:[1]=? oval glyph, 0 or 6 not told apart"]) != 0
    assert "does not undo that" in capsys.readouterr().err and settles.restored(el, el.state(), "r014", "cg_val") is None
    # what the real round recorded (taken then) no longer holds, and is listed again for a unit or a triage to redo
    stored = settles._check(el, st, "r014", "cg_val", "3.093", claim)
    stored["readers"] = {"at": [1], "gives": "0", "same": [], "other": {"6": ["the table as it was imported"]}, "untold": {"at": [1], "dpi": 1000, "by": ["a decision"]}}
    fact = facts.build(el, st, "r014", "cg_val", "settled", "3.093", {"crop": ["1000:[1]=? oval glyph, 0 or 6 not told apart"]}, claims=[stored], uses=True)
    el.decide(iid, "settled 3.093: 1000 dpi: oval glyph, 0 or 6 not told apart; sum claim checked", "triage", use="3.093", settles=[stored], fact=fact)
    _fresh()
    st = el.state()
    assert not settles.holds(el, st, "r014", "cg_val", "3.093", st["issues"][iid]["settles"][0]) and settles.restored(el, st, "r014", "cg_val") is None
    item, = settles.print_items("book", [121])
    assert item["cells"] == [iid] and "6 is on record (the OCR engines and the vision model)" in item["every"][0]
    assert "the look that could not tell it (a crop at 1000 dpi) does not undo it: the cell keeps its ? with 3.693 to use (--use 3.693 --settled-by read:)" in item["every"][0]
    assert '--settled-by read: --crop "DPI:[k]=? what is there"' in item["fix"] and "person" not in item["fix"]
    said = "\n".join(aligned.tell(el, "r014", "cg_val", iid))
    assert "6 is on record, so it is the value to use (dig-a decide book/p121/imp/r014/cg_val" in said and "--use 3.693 --settled-by read:" in said
    # a look that names the sum's digit is a claim someone can check: taken, as a correction
    assert settles.check(el, st, "r014", "cg_val", "3.093", claim, seen=[facts._crop("1000:[1]=0 a closed oval, no hook", 2)])["seen"]["gives"] == "0"
    # read: is what it says: the digit on record, with the look; never another value, never without the look
    with pytest.raises(lib.DigaError, match="read: the OCR engines and the vision model read 6 there .*and '3.093' is another value: --use 3.693"):
        settles.check(el, st, "r014", "cg_val", "3.093", "read:")
    b = book("p311/left")
    b.correct("r046", "cs_net", "9?1", "unit", "held", "9?1: middle digit faint")
    _fresh()
    with pytest.raises(lib.DigaError, match=r"read: takes the look that says the digit cannot be told, on a crop at 600 dpi or more.*If you see the digit"):
        settles.check(b, b.state(), "r046", "cs_net", "931", "read:")
    # the cell keeps its ?, the digit on record is the value to use, the readers are on the claim, the gap goes on the total
    capsys.readouterr()
    assert cli.main(["decide", "book/p121/imp/r014/cg_val", "--issue", iid, "--use", "3.693", "--settled-by", "read:", "--evidence", "readings",
                     "--crop", "1000:[1]=? oval glyph, 0 or 6 not told apart"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 3.693 to use" in out and "the lines add to 600 more than the total" in out
    assert "3.093 here, one digit away, would close it (rapid on the table read it)" in out and "is raised on the total (one per sum)" in out
    _fresh()
    st = el.state()
    assert st["rows"]["r014"]["cg_val"] == "3.?93" and settles.restored(el, st, "r014", "cg_val") == "3.693"       # the cell keeps the ?
    got = st["issues"][iid]["settles"][0]
    assert got["kind"] == "read" and got["digit"] == "6" and got["untold"]["dpi"] == 1000
    assert got["readers"] == {"6": ["the table as it was imported", "paddle on the table"], "0": ["rapid on the table"]}
    assert "the OCR engines and the vision model read 6 at the place" in settles.say(got)
    assert "the cell keeps its ?" in settles.say(got) and settles.holds(el, st, "r014", "cg_val", "3.693", got)
    gap = [i for i in st["issues"].values() if i["open"] and (i.get("row"), i.get("col")) == ("r045", "cg_val")]
    assert len(gap) == 1 and gap[0]["detail"]["kept"] == {"cell": "book/p121/imp/r014/cg_val", "value": "3.693", "closes_with": "3.093",
                                                          "closes_read": ["rapid on the table"]}
    assert not settles.print_items("book", [121])
    # every reading agreeing (p311/left r046: 931 imported and read by the vision model, the sum 971) is the same
    c2 = facts._crop("800:[1]=? faint, 3 or 7", 1)
    ps = settles.print_says(b, b.state(), "r046", "cs_net", "971", seen=[c2])
    assert ps["verdict"] == "otherwise" and ps["on_record"] == "3" and ps["untold"]["dpi"] == 800
    with pytest.raises(lib.DigaError, match=r"every reading of the cell reads otherwise \(3: .*3 is on record.*The look that could not tell it "
                                             r"\(a crop at 800 dpi\) does not undo that"):
        settles.check(b, b.state(), "r046", "cs_net", "971", "sum:r047/cs_net=r041/cs_net..r046", seen=[c2])


def test_on_record_is_two_families_of_readers_or_the_tables_figure_with_a_reader(book, capsys):
    """Judge 89c1: one reader alone is no agreement, and the table's held digit by itself is not what the print shows. tabgencom
    p216/right r004 cg_brut '3?.451' (Pologne; the sum closes with 34.451): 31.451 imported, the vision model and the OCR's word
    31.451, rapid on the crop 35.451; at 1000 dpi the second glyph is a 5 or this face's 4, not a 1. The readers are added one by
    one here (the part is built without the fixture's own vision reading) to show where the line falls."""
    d = DATA["p216/right"]
    el = book("p217/right")
    el.add_reading("table", d["columns"], [{"id": r["id"], "cells": dict(r["cells"], **({"cg_brut": "31.451"} if r["id"] == "r004" else {}))}
                                           for r in d["rows"]], {"reader": "import"}, "typist", header=d["header"] or None)
    for r, role in d["roles"].items():
        el.set_role(r, role, "typist")
    el.correct("r004", "cg_brut", "3?.451", "unit", "second digit reads two ways (1/4)", "3?.451, second digit 1 or 4 at 1200 dpi")
    claim, look = d["claim"], facts._crop("800:[1]=? narrow glyph, 1 or 4", 1)

    def reads(reader, v):
        rows = [{"id": r["id"], "cells": dict(r["cells"], **({"cg_brut": v} if r["id"] == "r004" else {}))} for r in d["rows"]]
        el.add_reading("table", d["columns"], rows, {"reader": reader, "model": "test"}, "reader")
        _fresh()

    def says(seen=None):
        _fresh()
        return settles.print_says(el, el.state(), "r004", "cg_brut", "34.451", seen=seen)
    # the table's own figure alone: an import is not a reading of the print, so nothing is on record
    ps = says()
    assert ps["other"] == {"1": ["the table as it was imported"]} and ps["on_record"] is None and ps["verdict"] == "otherwise"
    with pytest.raises(lib.DigaError, match=r"every reading of the cell reads otherwise \(1: the table as it was imported\): no digit is on record there"
                                             r".*no digit is on record for the place, so the sum then gives it"):
        settles.check(el, el.state(), "r004", "cg_brut", "34.451", claim)
    assert says([look])["verdict"] == "untold"
    with pytest.raises(lib.DigaError, match="read: no one digit is on record"):
        settles.check(el, el.state(), "r004", "cg_brut", "31.451", "read:", seen=[look])
    # one family of readers alone (rapid on the crop: a 5) is no record either
    reads("rapid", "35.451")
    ps = says([look])
    assert ps["families"] == {"1": "the vision model", "5": "the OCR engines"} and ps["on_record"] is None and ps["verdict"] == "untold"
    got = settles.check(el, el.state(), "r004", "cg_brut", "34.451", claim, seen=[look])
    assert got["readers"]["untold"]["dpi"] == 800 and set(got["readers"]["other"]) == {"1", "5"}
    # the vision model reading the 1 too is the import's own family again: still no record (tdc pdf 79 r055); the OCR's word, as
    # in the library, is a second family: on record
    reads("vlm", "31.451")
    assert says([look])["on_record"] is None and says([look])["verdict"] == "untold"
    reads("paddle", "31.451")
    ps = says([look])
    assert ps["verdict"] == "otherwise" and ps["on_record"] == "1"
    assert ps["families"] == {"1": "the OCR engines and the vision model", "5": "the OCR engines"}
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, el.state(), "r004", "cg_brut", "34.451", claim, seen=[look])
    said = str(e.value)
    # the place cannot be told: the cell keeps its ?, and nobody is sent to write 31.451 as seen
    assert 'the cell keeps its ? and the digit on record is its value to use, dig-a decide book/p217/right/r004/cg_brut --use 31.451 '\
           '--settled-by read: --crop "DPI:[1]=? what is there"' in said
    assert "If you see the 1 on it: the cell takes what is printed" in said and "nobody writes a digit as seen that nobody saw" in said
    assert "fix book/p217/right/r004/cg_brut --to 31.451 --seen" in said.split("If the digit cannot be told")[0]       # only for who sees it
    assert "fix" not in said.split("If the digit cannot be told")[1]
    # whoever sees the 4 on the crop names it: the sum's value, as a correction
    got = settles.check(el, el.state(), "r004", "cg_brut", "34.451", claim, seen=[facts._crop("1000:[1]=4 the thin diagonal of this face's 4", 2)])
    assert got["seen"]["gives"] == "4" and set(got["seen"]["other"]) == {"1", "5"}
    # the place not told: the cell keeps its ? with 31.451 to use, and the sum its restoration had been checked on (one an agent
    # named: every country line = Total, which dig-a's own relations may not find) is left 3.000 short: on record on its total
    iid = el.issue("r004", "cg_brut", "second digit reads two ways (1/4)", "unit", why=["look-alike"])["id"]
    old = settles._check(el, el.state(), "r004", "cg_brut", "34.451", claim)
    el.decide(iid, "settled 34.451: sum claim checked", "triage", use="34.451", settles=[old])
    capsys.readouterr()
    assert cli.main(["decide", "book/p217/right/r004/cg_brut", "--issue", iid, "--use", "31.451", "--settled-by", "read:", "--evidence", "readings",
                     "--crop", "800:[1]=? narrow glyph, 1 or 4"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 31.451 to use" in out and "34.451 here, one digit away, would close it" in out
    _fresh()
    st = el.state()
    assert st["rows"]["r004"]["cg_brut"] == "3?.451" and settles.restored(el, st, "r004", "cg_brut") == "31.451"
    gap = [i for i in st["issues"].values() if i["open"] and (i.get("row"), i.get("col")) == ("r016", "cg_brut")]
    assert len(gap) == 1 and gap[0]["detail"]["kept"]["closes_with"] == "34.451" and "31.451" in gap[0]["reason"]
    # two families of readers agreeing are a record without the table (the table silent, the vision model and the OCR 931: p254's kind)
    t = _p163(book, [("vlm", "181.735"), ("paddle", "181.735"), ("rapid", "181.738")])
    ps = settles.print_says(t, t.state(), "r011", "cg_brut", "181.736")
    assert ps["on_record"] == "5" and ps["families"]["5"] == "the OCR engines and the vision model" and ps["verdict"] == "otherwise"
    # the vision model on the table and on a crop are one family: alone they are no record (p154/right r051)
    t2 = book("p164/left")
    d2 = json.loads((Path(__file__).parent / "data" / "r132" / "tabgencom_rows.json").read_text(encoding="utf-8"))["p163/left"]
    t2.add_reading("table", d2["columns"], d2["rows"], {"reader": "import"}, "typist", header=d2["header"] or None)
    rows = [{"id": r["id"], "cells": dict(r["cells"], **({"cg_brut": "181.735"} if r["id"] == "r011" else {}))} for r in d2["rows"]]
    t2.add_reading("table", d2["columns"], rows, {"reader": "vlm", "model": "test"}, "reader")
    iss = t2.issue("r011", "cg_brut", "typed where the model read otherwise", "unit", found_by="check:typed",
                   detail={"crossread": {"read": "the vision model on the crop '181.735'"}})
    _fresh()
    ps = settles.print_says(t2, t2.state(), "r011", "cg_brut", "181.736")
    assert ps["other"] == {"5": ["the vision model on the table", "the vision model on the crop"]} and ps["on_record"] is None and iss


def test_a_look_that_names_the_digit_on_a_crop_makes_it_a_correction(book, capsys):
    el = book("p311/left")
    el.correct("r046", "cs_net", "9?1", "unit", "held", "9?1: middle digit faint")
    iid = el.issue("r046", "cs_net", "held: the print does not show every digit", "unit", why=["smudge"])["id"]
    _fresh()
    claim = "sum:r047/cs_net=r041/cs_net..r046"
    # a crop that names another digit, or none, does not: only the sum's digit named
    with pytest.raises(lib.DigaError, match="reads otherwise"):
        settles.check(el, el.state(), "r046", "cs_net", "971", claim, seen=[facts._crop("800:the digit is faint", 1)])
    got = settles.check(el, el.state(), "r046", "cs_net", "971", claim, seen=[facts._crop("800:[1]=7 the flat bar and the stem of a 7", 1)])
    assert got["seen"]["gives"] == "7" and set(got["seen"]["other"]) == {"3"}
    assert "was named at a look" in settles.say(got) and "where readings read otherwise (3: " in settles.say(got)
    capsys.readouterr()
    assert cli.main(["decide", "book/p311/left/r046/cs_net", "--issue", iid, "--use", "971", "--settled-by", claim, "--evidence", "column-sum",
                     "--crop", "800:[1]=7 the flat bar and the stem of a 7"]) == 0
    _fresh()
    st = el.state()
    assert settles.restored(el, st, "r046", "cs_net") == "971"           # checked again from the record: the look is on the decision
    assert settles.print_says(el, st, "r046", "cs_net", "971")["verdict"] == "seen"
    assert not settles.print_items("book", [311])


def test_a_sum_does_not_correct_what_the_table_held_where_the_readers_differ(book, capsys):
    """tabgencom p62/imp r060 c05: 1.734 typed (and paddle on the crop), held '1.73?', settled 1.731 on the block's sum with the
    vision model; the print shows a 4."""
    el = book("p62/imp")
    iid = _doubt(el, "p62/imp", "r060", "c05")
    capsys.readouterr()
    assert cli.main(["hold", "book/p62/imp/r060/c05", "--to", "1.73?", "--seen", "1.73? : the last digit is a narrow stroke, this face's 4 or a 1",
                     "--use", "1.73?", "--why", "look-alike", "--evidence", "readings", "--decision", "4 and 1 look alike in this face"]) == 0
    out = capsys.readouterr().out
    assert "read a digit where '1.73?' holds one (" in out and "4: the table as it was imported" in out and "1: the vision model on the table" in out
    _fresh()
    st = el.state()
    ps = settles.print_says(el, st, "r060", "c05", "1.731")
    assert ps["verdict"] == "table" and "the vision model on the table" in ps["same"]
    assert ps["other"]["4"][0] == "the table as it was imported" and "paddle on the crop" in ps["other"]["4"]
    claim = "sum:r064/c05=r002/c05..r063"
    with pytest.raises(lib.DigaError, match=r"the evidence gives 1 at digit \[3\] of '1\.73\?', and the readers differ \(1: .*; 4: .*paddle on the crop.*"
                                             r"\): 4 is on record \(the OCR engines and the vision model\)\. The sum would correct what was read, "
                                             r"and a correction takes a look.*which figure is true, not which is printed.*If you see the 4 on it: the "
                                             r"cell takes what is printed.*--use 1\.734 --settled-by read:"):
        settles.check(el, st, "r060", "c05", "1.731", claim)
    assert cli.main(["decide", "book/p62/imp/r060/c05", "--issue", iid, "--use", "1.731", "--settled-by", claim, "--evidence", "column-sum"]) != 0
    assert settles.restored(el, el.state(), "r060", "c05") is None
    # the other way round the table's own digit is what the value gives: the readers differ, nothing is corrected
    assert settles.print_says(el, st, "r060", "c05", "1.734")["verdict"] == "split"
    # the faithful end: the cell takes what is printed, and the block's total carries the gap with the figure that would close it
    capsys.readouterr()
    assert cli.main(["fix", "book/p62/imp/r060/c05", "--to", "1.734", "--seen", "1.734: the 4 of this face, like the 4s above and below",
                     "--reason", "put back"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 1.734 kept" in out and "1.731 here, one digit away, would close it" in out
    gap = [i for i in el.state()["issues"].values() if i["open"] and (i.get("row"), i.get("col")) == ("r064", "c05")]
    assert len(gap) == 1 and gap[0]["detail"]["kept"]["closes_with"] == "1.731" and "the lines add to 3 more than the total" in gap[0]["reason"]


def test_readers_that_differ_where_the_table_held_no_digit_let_the_sum_pick_and_say_so(book, capsys):
    """tabgencom p163/left r011 cg_brut '181.73?' (the last digit cut by the edge; 161.878 + 19.858 = 181.736): the OCR reads a 6
    there and the vision model a 5. The table never held a digit there: the sum corrects nothing, it picks among what was read."""
    el = _p163(book, [("vlm", "181.735"), ("paddle-vl", "181.736")])
    st = el.state()
    assert st["rows"]["r011"]["cg_brut"] == "181.73?"
    ps = settles.print_says(el, st, "r011", "cg_brut", "181.736")
    assert ps["verdict"] == "split" and ps["same"] == ["paddle-vl on the table"] and ps["other"] == {"5": ["the vision model on the table"]}
    ev = aligned.evidence(el).cell("r011", "cg_brut")
    assert ev["given"]["value"] == "181.736" and not ev.get("against")
    got = settles.check(el, st, "r011", "cg_brut", "181.736", ev["given"]["sums"][0]["claim"])
    assert got["readers"]["other"] == {"5": ["the vision model on the table"]} and "seen" not in got
    assert "at the digit it gives the readers differ (6: paddle-vl on the table; 5: the vision model on the table)" in settles.say(got)
    x = next(x for x in aligned.settle_plan(el) if (x["row"], x["col"]) == ("r011", "cg_brut"))
    assert x["act"] == "restore"
    said = "\n".join(aligned.tell(el, "r011", "cg_brut"))
    assert "arithmetic gives what the print does not show: 181.736" in said and "At that digit the readers differ (6: " in said


def test_a_restoration_already_recorded_against_the_readings_is_listed(book):
    """R64: what was restored so before the rule is listed per table, with who reads what there (refresh kind `print`)."""
    el = book("p311/left")
    el.correct("r046", "cs_net", "9?1", "unit", "held", "9?1: middle digit faint")
    iid = el.issue("r046", "cs_net", "held: the print does not show every digit", "unit", why=["smudge"])["id"]
    stored = settles._check(el, el.state(), "r046", "cs_net", "971", "sum:r047/cs_net=r041/cs_net..r046")       # as it was taken before
    el.decide(iid, "settled 971: sum claim checked", "triage", use="971", settles=[stored])
    _fresh()
    st = el.state()
    assert not settles.holds(el, st, "r046", "cs_net", "971", st["issues"][iid]["settles"][0])
    items = settles.print_items("book", [311])
    assert len(items) == 1 and items[0]["kind"] == "print" and items[0]["cells"] == [iid]
    assert "'9?1' to use 971: at that digit every reading of the cell reads otherwise (3: " in items[0]["every"][0]
    assert '--crop "DPI:[k]=d' in items[0]["fix"] and '--settled-by read: --crop "DPI:[k]=? what is there"' in items[0]["fix"]
    assert "person" not in items[0]["fix"]


# ---- 4. a cell closed as printed does not take the record of its block's gap with it -------------------------------------------

def test_put_back_and_settled_as_printed_the_gap_goes_on_the_total(book, capsys):
    """The true next step of the p311 case: the cell takes what is printed, the total carries the doubt that names the gap and the
    cell and value that would close it."""
    el = book("p311/left")
    el.correct("r046", "cs_net", "9?1", "unit", "held", "9?1: middle digit faint")
    iid = el.issue("r046", "cs_net", "held: the print does not show every digit", "unit", why=["smudge"])["id"]
    capsys.readouterr()
    assert cli.main(["fix", "book/p311/left/r046/cs_net", "--to", "931", "--seen", "931: the middle digit is a 3 at 600 dpi", "--reason", "put back"]) == 0
    out = capsys.readouterr().out
    assert not [i for i in el.open_issues("r046", "cs_net")] and iid in el.state()["issues"]          # the correction closed the hold's doubt
    assert "still does not close with 931 kept" in out and "the lines add to 40 less than the total" in out
    assert "971 here, one digit away, would close it" in out and "is raised on the total (one per sum)" in out
    # (relied on though too few blocks of the kind close in the table for its own check: the same six lines add to their total to
    # the unit in the commerce général, and 40 in 16.013 is what one digit leaves)
    assert aligned.sum_gaps(aligned.evidence(el), "r046", "cs_net")[0]["recorded"]
    st = el.state()
    gap = [i for i in st["issues"].values() if i["open"] and i.get("row") == "r047" and i.get("col") == "cs_net"]
    assert len(gap) == 1 and gap[0]["found_by"] == "block sum" and gap[0]["why"] == ["sum-off"]
    d = gap[0]["detail"]
    assert d["printed"] - d["sum"] == 40 and d["kept"] == {"cell": "book/p311/left/r046/cs_net", "value": "931", "closes_with": "971"}
    assert "Recorded when r046/cs_net was corrected after a look with 931: 971 there would close the sum, which no reading of the cell gives" in gap[0]["reason"]
    # one per sum: another line of the block settled as printed raises nothing more and says where the gap is on record
    i2 = el.issue("r044", "cs_net", "OCR reads otherwise", "unit", why=["ocr-differs"])["id"]
    capsys.readouterr()
    assert cli.main(["confirm", "book/p311/left/r044/cs_net", "--issue", i2, "--outcome", "as printed", "--seen", "as stored"]) == 0
    out = capsys.readouterr().out
    assert f"The gap is on record: {gap[0]['id']} on the total, open" in out
    assert len([i for i in el.state()["issues"].values() if i["open"] and i.get("row") == "r047"]) == 1
    # dig-a check leaves the record where it is while the sum is off, and closes it when the sum closes
    capsys.readouterr()
    assert cli.main(["check", "book/p311/left"]) == 0
    assert el.state()["issues"][gap[0]["id"]]["open"]


def test_a_cell_settled_as_printed_in_a_block_over_pages_leaves_the_gap_on_its_total(book, capsys):
    """tabgencom p83/exp r091 cs_val 957 (TURQUIE, 66 lines over two pages, TOTAUX on p84/exp r039: 20 over). Closed as printed by
    the triage with the gap recorded nowhere: dig-a check only said the block does not close."""
    el, tot = book("p83/exp"), book("p84/exp")
    iid = _doubt(el, "p83/exp", "r091", "cs_val")
    capsys.readouterr()
    assert cli.main(["confirm", "book/p83/exp/r091/cs_val", "--issue", iid, "--outcome", "as printed", "--seen", "957",
                     "--crop", "600:[1]=5 the flat top of a 5"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 957 kept: the total book/p84/exp/r039/cs_val prints 483 777, its lines add to 483 797" in out
    assert "the lines add to 20 more than the total" in out
    assert "937 here, one digit away, would close it (the vision model on the table read it)" in out
    gap = [i for i in tot.state()["issues"].values() if i["open"] and (i.get("row"), i.get("col")) == ("r039", "cs_val")]
    assert len(gap) == 1 and gap[0]["found_by"] == "block sum" and gap[0]["detail"]["over"] == ["p83/exp", "p84/exp"]
    assert gap[0]["detail"]["kept"]["closes_with"] == "937" and "book/p83/exp/r091/cs_val" in gap[0]["detail"]["cells"]
    assert "937 there would close the sum (read so by the vision model on the table)" in gap[0]["reason"]
    # decided kept is a closing too; the gap is on record, nothing more is raised
    i2 = el.issue("r086", "cs_val", "OCR reads 1.613", "unit", why=["ocr-differs"])["id"]
    capsys.readouterr()
    assert cli.main(["decide", "book/p83/exp/r086/cs_val", "--issue", i2, "--decision", "scan too blurred to settle; kept", "--evidence", "no-support"]) == 0
    assert f"The gap is on record: {gap[0]['id']} on the total, open" in capsys.readouterr().out
    assert len([i for i in tot.state()["issues"].values() if i["open"] and i.get("row") == "r039"]) == 1
    # the commerce général of the same block closes: nothing is said or raised for it
    assert not [i for i in tot.state()["issues"].values() if i.get("row") == "r039" and i.get("col") == "cg_val"]
    # dig-a check on the total's part keeps the record (its own sums do not know a block over pages) ...
    capsys.readouterr()
    assert cli.main(["check", "book/p84/exp"]) == 0
    out = capsys.readouterr().out
    assert tot.state()["issues"][gap[0]["id"]]["open"] and "the gap is on record" in out
    # ... and closes it when the block closes (the line read as the vision model read it), also once it was decided kept
    assert cli.main(["decide", "book/p84/exp/r039/cs_val", "--issue", gap[0]["id"], "--decision", "unexplained; kept as printed",
                     "--evidence", "no-support"]) == 0
    assert cli.main(["fix", "book/p83/exp/r091/cs_val", "--to", "937", "--seen", "937 on a closer look", "--reason", "test"]) == 0
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, aligned._CELLS, aligned._ALIGNED):
        m.clear()
    assert cli.main(["check", "book/p84/exp"]) == 0
    assert tot.state()["issues"][gap[0]["id"]]["outcome"] == "closes now"


def test_check_raises_the_doubt_on_a_recorded_total_whose_block_over_pages_does_not_close(book, capsys):
    tot = book("p84/exp")
    capsys.readouterr()
    assert cli.main(["check", "book/p84/exp"]) == 0
    out = capsys.readouterr().out
    gap = [i for i in tot.state()["issues"].values() if i["open"] and i.get("found_by") == "block sum"]
    # (a sum dig-a relies on: values in thousands whose blocks hereabouts add to the unit, off by 20 in 483.777; the commerce général
    # of the same block closes and gets nothing)
    assert [(i["row"], i["col"]) for i in gap] == [("r039", "cs_val")]
    assert f"{gap[0]['id']} raised on the total (the block sums of the parts hereabouts add to the unit)" in out
    assert "states 483 777, but the sum of 66 lines" in gap[0]["reason"] and "the lines add to 20 more than the total" in gap[0]["reason"]
    assert cli.main(["check", "book/p84/exp"]) == 0             # once: the same check raises nothing more and closes nothing
    assert [i["id"] for i in tot.state()["issues"].values() if i["open"] and i.get("found_by") == "block sum"] == [gap[0]["id"]]
    # the catch-up list had it before the check ran, and no longer has it
    assert not aligned.gap_items("book", [84])
    # with the gap on its total, a line of the block is not a second unknown for a claim on that very sum
    st = tot.state()
    assert settles._sum_doubt_of(tot, st, "r039", "cs_val", (str(tot.ref), "r039", "cs_val"),
                                 {tuple(x.rsplit("/", 2)) for x in gap[0]["detail"]["cells"]})


def test_the_catch_up_lists_the_gaps_over_pages_no_doubt_records(book):
    items = aligned.gap_items("book", [84])
    assert len(items) == 1 and items[0]["kind"] == "gap" and items[0]["where"] == "book/p84/exp" and items[0]["cells"] == ["r039/cs_val"]
    assert "r039/cs_val prints 483 777, its 66 lines over p83/exp and p84/exp add to 483 797" in items[0]["every"][0]


def test_a_block_on_its_page_too_few_of_whose_kind_close_keeps_its_gap_too(book, capsys):
    """tabgencom p78/exp r043..r083 under TOTAUX r084: commerce général valeurs 10 over; dig-a check raises no doubt from it (too few
    blocks of the kind close in the table). r045 was closed as printed by the triage."""
    el = book("p78/exp")
    iid = _doubt(el, "p78/exp", "r045", "c03")
    capsys.readouterr()
    assert cli.main(["confirm", "book/p78/exp/r045/c03", "--issue", iid, "--outcome", "as printed", "--seen", "1.639"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 1.639 kept" in out and "the lines add to 10 more than the total" in out
    gap = [i for i in el.state()["issues"].values() if i["open"] and (i.get("row"), i.get("col")) == ("r084", "c03")]
    assert len(gap) == 1 and gap[0]["found_by"] == "block sum" and gap[0]["detail"]["printed"] - gap[0]["detail"]["sum"] == -10
    capsys.readouterr()
    assert cli.main(["check", "book/p78/exp"]) == 0             # the table's own check does not close what it does not know
    assert el.state()["issues"][gap[0]["id"]]["open"]


def test_no_doubt_is_raised_from_a_sum_dig_a_does_not_rely_on(book, capsys, monkeypatch):
    """A block over parts, or one too few of whose kind close in the table, is shown at a doubt; a doubt is raised on its total only
    where its lines are surely the total's: another column of the block adds to its total on the same lines, or the block sums
    hereabouts add to the unit. In Mulhall's dictionary none of the 538 blocks over parts dig-a believes closes: nothing is asked."""
    monkeypatch.setattr(across, "exact_kind", lambda el, st, fmt: False)
    el = book("p78/exp")                                   # r084: commerce général 10 over, commerce spécial 2.400 over: no column closes
    iid = _doubt(el, "p78/exp", "r045", "c05")
    capsys.readouterr()
    assert cli.main(["confirm", "book/p78/exp/r045/c05", "--issue", iid, "--outcome", "as printed", "--seen", "1.639"]) == 0
    out = capsys.readouterr().out
    assert "still does not close with 1.639 kept" in out and "the lines add to 2 400 more than the total" in out
    assert "No doubt is raised on the total from it" in out and "dig-a flag book/p78/exp/r084/c05 --why sum-off" in out
    assert not [i for i in el.state()["issues"].values() if i.get("row") == "r084"]
    # a list a book keeps for a script of its own is no record dig-a reads (judge 22f2): the gap is raised where dig-a relies on it
    (lib.source_dir("book") / "known.txt").write_text("p311/left/r040 col 7   # cs countries add to 15.973, total 16.013\n", encoding="utf-8")
    b = book("p311/left")
    i2 = b.issue("r044", "cs_net", "OCR reads otherwise", "unit", why=["ocr-differs"])["id"]
    assert cli.main(["confirm", "book/p311/left/r044/cs_net", "--issue", i2, "--outcome", "as printed", "--seen", "as stored"]) == 0
    assert "is raised on the total (one per sum)" in capsys.readouterr().out
