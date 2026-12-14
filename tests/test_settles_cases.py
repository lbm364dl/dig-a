"""Cases of settles.py that only a comment held, as tests.

Real rows (tests/data/settles_cases, cut from the library with each table's own state):

- mappas_p25: mappas-brasil-1841-42 pdf 25 r001..r005. 'Objectos diversos' nac_imp '3.844.070$?58' and its Somma '3.844.070$65?',
  both held, each beside the export column of its line printing 3.844.070$658; each restored on `same:` its own line's export cell.
- mappas_p112: pdf 112 r001..r010. r010 'Azeite de peixe' / Pesca: the one country's value '31.166$9?8', the good's total
  31.166$978 beside it, the duty 6.233$395 at the 20 per cent printed on r006.
- mappas_p2: pdf 2 r008..r018. r017 'Ferro, e aço' '586.247$60?' (cut), the duty 117.249$520, 20 per cent printed on r008.
- censo_p82: censo-ejidal-mx-1935 pdf 82 t01 r027..r038. r027 i held '8?6', imported 836; the lines below add to 826.
- mappas_p40: pdf 40 r055..r059. r057 'Gram-Bretanha' held '241.1?7$556', imported 241.167$556; the foot asks 241.157$556.
- mappas_p186: pdf 186 r040..r056 (Arroz pilado). r049 'Italia' held '79$9?9', imported 79$909; with the book's reader as it was
  taught then (its meta and its read of that cell: 9, sure at 0.34, a sure line that is only the floor)."""
import json
from pathlib import Path

import pymupdf
import pytest

from diga import across, aligned, cli, facts, glyphs, lib, settles
from diga.element import Element

D = Path(__file__).parent / "data" / "settles_cases"


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(200):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    _fresh()

    def part(name, where, readers=()):
        """The table as it was imported (a held cell as it was before it was held), each reader's value for that cell beside it, then
        the cell held as the unit held it."""
        d = json.loads((D / name).read_text(encoding="utf-8"))
        src = lib.source_dir("book") / "source.json"
        s = json.loads(src.read_text(encoding="utf-8"))
        s["numbers"] = d["numbers"] or {}
        src.write_text(json.dumps(s), encoding="utf-8")
        h = d.get("held")
        rows = [{"id": r["id"], "cells": dict(r["cells"], **({h["col"]: h["before"]} if h and r["id"] == h["row"] else {}))} for r in d["rows"]]
        el = Element(lib.Ref.parse(f"book/{where}"))
        el.add_reading("table", d["columns"], rows, {"reader": "import"}, "typist")
        for r, role in d["roles"].items():
            el.set_role(r, role, "typist")
        for reader, v in readers:
            el.add_reading("table", d["columns"], [{"id": r["id"], "cells": dict(r["cells"], **({h["col"]: v} if r["id"] == h["row"] else {}))}
                                                   for r in rows], {"reader": reader, "model": "test"}, "reader")
        if h:
            el.correct(h["row"], h["col"], h["to"], "unit", "held: the print does not show every digit", h["seen"])
        _fresh()
        return el, d

    return part


def _fresh():
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, across._WEIGHTS, across._RESTING, aligned._CELLS, aligned._ALIGNED):
        m.clear()


def _decided(el, d):
    """The doubts of the data file, decided as the library has them (the claims they were restored on)."""
    for i in d["issues"]:
        iss = el.issue(i["row"], i["col"], i["reason"], "unit", found_by=i["found_by"], why=i["why"], evidence=i["evidence"])
        el.decide(iss["id"], i["decision"], "unit", use=i["use"], settles=i["settles"])
    _fresh()


# ---- settles._instead: the claim dig-a's check takes where a restoration rests on another column of its own line -------------------

def test_a_line_whose_own_cell_is_held_is_no_answer_for_the_cell(book):
    """Mappas pdf 25: the line and its Somma are both held in nac_imp, each beside the same export figure. The other line's export
    cell is a figure printed whole, and the check would take it as `same:`, but that line asks the same question of the column: it
    is no answer, and the catch-up names no claim for either."""
    el, d = book("mappas_p25.json", "p25/mappa")
    use = "3.844.070$658"
    st = el.state()
    assert st["rows"]["r004"]["nac_imp"] == "3.844.070$?58" and st["rows"]["r005"]["nac_imp"] == "3.844.070$65?"
    assert settles.check(el, st, "r004", "nac_imp", use, "same:r005/nac_exp")["kind"] == "same"       # what the skip leaves out
    _decided(el, d)
    st = el.state()
    assert settles._instead(el, st, "r004", "nac_imp", use) is None
    assert settles._instead(el, st, "r005", "nac_imp", use) is None
    item, = settles.same_items("book", pages=[25])
    assert len(item["every"]) == 2 and not any("dig-a's check takes" in x for x in item["every"]), item["every"]


def test_a_line_held_in_the_column_with_no_doubt_open_is_no_answer_either(book):
    """Mappas pdf 25 with the Somma's nac_imp held '3.844.070$65?' and no doubt open on it (a cell fixed to a held form, or typed with
    a '?', raises none; such cells are many in the library): the '?' alone says the line asks the same question of the column."""
    el, d = book("mappas_p25.json", "p25/mappa")
    _decided(el, {"issues": [i for i in d["issues"] if i["row"] == "r004"]})
    st = el.state()
    assert not settles._doubted(el, st, "r005", "nac_imp") and "?" in st["rows"]["r005"]["nac_imp"]
    assert settles._instead(el, st, "r004", "nac_imp", "3.844.070$658") is None


def test_a_line_doubted_in_the_column_though_printed_whole_is_no_answer_either(book):
    """Mappas pdf 25 with the Somma's nac_imp read whole, 3.844.070$658, and a doubt open on it (a figure doubted is not yet a
    figure anyone can lean on): its line's export cell is no answer for the held line above."""
    el, d = book("mappas_p25.json", "p25/mappa")
    el.correct("r005", "nac_imp", "3.844.070$658", "unit", "read whole", "3.844.070$658")
    el.issue("r005", "nac_imp", "the sum of the lines above is not checked yet", "unit", found_by="reader", why=["look-alike"])
    _decided(el, {"issues": [i for i in d["issues"] if i["row"] == "r004"]})
    st = el.state()
    assert settles._doubted(el, st, "r005", "nac_imp") and "?" not in st["rows"]["r005"]["nac_imp"]
    assert settles._instead(el, st, "r004", "nac_imp", "3.844.070$658") is None


def test_a_cell_is_tried_as_the_base_of_the_rate_printed_for_its_line(book):
    """Mappas pdf 112 r010: the one country's value '31.166$9?8' was restored on the good's total beside it (`same:` its own line,
    which the check does not take). The duty 6.233$395 at the 20 per cent printed on r006 is 20% of it, truncated, for one
    reading of the hidden digit only: the catch-up names that rate claim, the cell as its BASE."""
    el, d = book("mappas_p112.json", "p112/mappa")
    _decided(el, d)
    st = el.state()
    use, claim = "31.166$978", "rate:r010/importancia=r010/valor_pais*20%@r006/taxa"
    assert settles.rate_claim(el, st, "r010", "valor_pais", use) is None          # not as the duty: the loop over the bases finds it
    assert settles._instead(el, st, "r010", "valor_pais", use) == claim
    assert settles.check(el, st, "r010", "valor_pais", use, claim)["kind"] == "rate"
    for other in ("31.166$968", "31.166$988"):                                    # another digit gives another duty
        with pytest.raises(lib.DigaError, match="the reading that fits is 31.166\\$978"):
            settles.check(el, st, "r010", "valor_pais", other, claim)
    item, = settles.same_items("book", pages=[112])
    assert f"dig-a's check takes --settled-by {claim}" in item["every"][0], item["every"]


# ---- settles._rate: a cut last digit of the base ----------------------------------------------------------------------------------

def test_a_cut_last_digit_of_the_base_leaves_five_readings_and_is_refused(book):
    """Mappas pdf 2 r017: '586.247$60?' under a duty of 117.249$520 at 20 per cent. 586.247$600 to $604 all give that duty,
    truncated as the book cuts: the claim is refused, whichever of them is given."""
    el, _d = book("mappas_p2.json", "p2/mappa")
    st = el.state()
    assert st["rows"]["r017"]["valor"] == "586.247$60?" and st["rows"]["r008"]["taxa"] == "20 por %"
    claim = "rate:r017/importancia=r017/valor*20%@r008/taxa"
    for use in ("586.247$603", "586.247$600"):
        with pytest.raises(lib.DigaError, match=r"rate: 5 readings of '586\.247\$60\?' fit \(20% of it is 117\.249\$520, truncated .*"
                                                 r"586\.247\$600, 586\.247\$601, 586\.247\$602, 586\.247\$603, 586\.247\$604\): "
                                                 r"the evidence leaves more than one reading; a person is asked"):
            settles.check(el, st, "r017", "valor", use, claim)
    assert settles.rate_claim(el, st, "r017", "valor", "586.247$603") is None


# ---- settles.print_says: what the readers have on record against a sum ------------------------------------------------------------

def test_five_readings_of_836_are_on_record_against_the_sums_826(book):
    """censo-ejidal-mx-1935 pdf 82 t01 r027 i '8?6': the import, the vision model and both OCR engines read 836 (the library has five
    readings: the vision model, the import, the OCR's word, paddle and rapid on the pin's crop; the engines are given here as
    readings of the table); the lines below add to 826, and at 700 dpi the print reads as the readers' 3. The readers' digit is
    on record: the sum does not put its 2 there, and where the place cannot be told the 3 on record is the value to use."""
    el, d = book("censo_p82.json", "p82/t01", readers=[("vlm", "836"), ("paddle", "836"), ("rapid", "836")])
    st = el.state()
    ps = settles.print_says(el, st, "r027", "i", "826")
    assert ps["at"] == [1] and ps["gives"] == "2" and ps["on_record"] == "3" and ps["verdict"] == "otherwise"
    assert ps["families"]["3"] == "the OCR engines and the vision model"
    assert settles.put_back("8?6", ps) == "836"
    claim = "sum:r027/i=r028/i..r038"
    with pytest.raises(lib.DigaError, match=r"the evidence gives 2 at digit \[1\] of '8\?6', and every reading of the cell reads otherwise "
                                             r"\(3: .*\): 3 is on record \(the OCR engines and the vision model\)"):
        settles.check(el, st, "r027", "i", "826", claim)
    got = settles.check(el, st, "r027", "i", "836", "read:", seen=[facts._crop("700:[1]=? the italic digit is a blot, 2 or 3", 1)])
    assert got["kind"] == "read" and got["use"] == "836"


def test_a_look_that_reads_the_readers_digit_is_not_overruled_by_the_sum(book):
    """mappas-brasil-1841-42 pdf 40 r057 '241.1?7$556': the import, the vision model and the OCR's word (paddle) read 241.167$556,
    rapid on the pin's crop 241.467$556 (the library has the OCR's word and the engines' reads on the pin's crop; they are given
    here as readings of the table by paddle and rapid); the foot total asks 241.157$556; at 700 dpi the damaged glyph reads as the readers' 6. A look recorded on the cell that reads another
    digit than the sum's makes two looks disagree, which arithmetic does not settle: refused, and said as the look's."""
    el, d = book("mappas_p40.json", "p40/mappa", readers=[("vlm", "241.167$556"), ("paddle", "241.167$556"), ("rapid", "241.467$556")])
    st = el.state()
    use, claim = "241.157$556", "sum:r059/valor_pais=r055/valor_pais+r056/valor_pais+r057/valor_pais+r058/valor_pais"
    ps = settles.print_says(el, st, "r057", "valor_pais", use)
    assert ps["at"] == [4] and ps["gives"] == "5" and ps["on_record"] == "6" and ps["verdict"] == "otherwise"
    look = facts._crop("700:[4]=6 the bowl of a 6 under the damage", 1)
    ps = settles.print_says(el, st, "r057", "valor_pais", use, seen=[look])
    assert ps["verdict"] == "looked" and ps["looked"]["other"] and settles.print_words(ps).startswith("a look recorded on the cell reads otherwise")
    with pytest.raises(lib.DigaError, match=r"a look recorded on the cell reads otherwise .*Two looks at the print would disagree here"):
        settles.check(el, st, "r057", "valor_pais", use, claim, seen=[look])


# ---- settles.print_says, R138 (1): the book's own digits and the sum against a record, and the gate on that -------------------------

def test_the_real_mappas_cell_of_the_first_kind_goes_to_a_look_while_its_sure_line_is_the_floor(book, monkeypatch):
    """mappas-brasil-1841-42 pdf 186 r049 valor_pais '79$9?9' (Italia). The import, the vision model and the OCR read
    79$909; the book's own digits read 9, sure at 0.34, in the cell's own box, as the restoration gives it (79$999). This book's
    two families are measured to read 0 for 9 (both at 11 of 1,312 places), but its sure line is only the floor (0.3): a look
    comes first. Where the line is measured on the book the same reading is taken with no look (`own`)."""
    el, d = book("mappas_p186.json", "p186/mappa", readers=[("vlm", "79$909"), ("paddle", "79$909")])
    meta = dict(d["glyphs"]["meta"], slug="book")
    read = {("r049", "valor_pais"): d["glyphs"]["read"]}
    monkeypatch.setattr(glyphs, "usable", lambda slug: meta)
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: read)
    _fresh()
    st = el.state()
    ps = settles.print_says(el, st, "r049", "valor_pais", "79$999")
    assert ps["on_record"] == "0" and ps["own"]["state"] == "sure" and ps["own"]["reads"] == "9" and ps["kind"] == 1
    assert ps["confused"]["measured"] and ps["confused"]["both"] == [11, 1312]
    assert ps["gate"] == {"confused": True, "line": False} and ps["verdict"] == "table"
    measured = dict(meta, held_out=dict(meta["held_out"], by_cut={"cc": {"line": "999 in 1,000 right at that sureness"}}))
    monkeypatch.setattr(glyphs, "usable", lambda slug: measured)
    _fresh()
    ps = settles.print_says(el, st, "r049", "valor_pais", "79$999")
    assert ps["gate"] == {"confused": True, "line": True} and ps["verdict"] == "own"


# ---- settles.scan_dpi, untold_dpi: "cannot be told" from a crop that shows every dot of the scan ------------------------------------

def test_cannot_be_told_counts_from_the_scans_own_resolution_where_it_is_above_600(tmp_path, monkeypatch):
    """A page scanned at 1200 dpi: a crop at 600 shows half its dots, so "cannot be told" counts from 1200 there; a page at 150 dpi
    (tabgencom's) and a page with no image count from 600."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    monkeypatch.setattr(settles, "_SCAN", {})
    doc = pymupdf.open()
    for px in (2400, 300, None):              # laid on 2 inches: 1200 dpi, 150 dpi, no image
        page = doc.new_page()
        if px:
            page.insert_image(pymupdf.Rect(72, 72, 216, 144), pixmap=pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, px, px // 2), False))
    pdf = tmp_path / "scan.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "scan", "--from", "made for the test"]) == 0
    assert [settles.scan_dpi("scan", p) for p in (1, 2, 3)] == [1200, 150, None]
    assert [settles.untold_dpi("scan", p) for p in (1, 2, 3)] == [1200, 600, 600]
    el = Element(lib.Ref.parse("scan/p1/t"))
    cols = [{"id": "label", "name": "label"}, {"id": "v", "name": "v"}]
    el.add_reading("table", cols, [{"id": f"r{k + 1:03d}", "cells": {"label": a, "v": b}} for k, (a, b) in enumerate(
        [("a", "123"), ("b", "200"), ("Total", "333")])], {"reader": "import"}, "typist")
    el.set_role("r003", "total", "typist")
    el.correct("r001", "v", "1?3", "unit", "held", "1?3: the middle digit is a blot")
    _fresh()
    st = el.state()
    # the table's own figure alone is no record: a look that could not tell lets the sum give the digit, from a crop at 1200 dpi
    ps = settles.print_says(el, st, "r001", "v", "133", seen=[facts._crop("600:[1]=? a blot", 1)])
    assert ps["on_record"] is None and "untold" not in ps and ps["verdict"] == "otherwise"
    ps = settles.print_says(el, st, "r001", "v", "133", seen=[facts._crop("1200:[1]=? a blot", 1)])
    assert ps["untold"]["dpi"] == 1200 and ps["verdict"] == "untold"
