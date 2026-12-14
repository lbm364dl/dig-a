"""R135: a reader taught by the book's own digits (glyphs.py): evidence, never a decision.

Real fixtures (tests/data/r135, cut from the library on 2026-11-27 by glyphs.py itself):

- tdc_glyphs: tdc-fr-1867-1876-p1, 60 glyphs of each digit from cells of sums that close on pdf 38-41 and 43-50, and the glyphs of
  cells of pdf 42 as its first reading has them. Its three vision readings and the OCR read 810 and 10,116 in 1873 where the print
  has 840 and 10,146 (the crossbarless 4 of this face, "which no reader reads"): the sum closes on both pairs.
- tdc_p42: the same lines as the table holds them, and what the whole book's reader read on their cells.
- tab_cells: tabgencom-fr-1928-p1 pdf 157 left (150 dpi grey), 40 cells and r011 cs_brut, held '43.4?3' ("cannot tell" on record).
- fao_cells: fao-crops-1953 pdf 44, figures the table holds plain ('61300') and the page prints in groups of three ('61 300'):
  cut as held they read 11300, the first digit taken from the gap.
"""
import json
from pathlib import Path

import cv2
import numpy as np
import pymupdf
import pytest

from diga import across, aligned, cli, glyphs, harness, lib, refresh, runner, settles
from diga.element import Element

D = Path(__file__).parent / "data" / "r135"
P42 = json.loads((D / "tdc_p42.json").read_text(encoding="utf-8"))


def _mosaic():
    """(examples X, their digits, {cell: its glyphs})."""
    info = json.loads((D / "tdc_glyphs.json").read_text(encoding="utf-8"))
    m = 255 - cv2.imread(str(D / "tdc_glyphs.png"), cv2.IMREAD_GRAYSCALE)
    per = info["per"]
    cut = lambda r, k: m[r * 32:(r + 1) * 32, k * 24:(k + 1) * 24]      # noqa: E731
    X = np.array([cut(d, k) for d in range(10) for k in range(per)], np.uint8).reshape(-1, 768).astype(np.float32) / 255
    y = np.repeat(np.arange(10), per)
    tests, k = {}, 0
    for t in info["tests"]:
        tests[t["cell"]] = (t["table"], np.array([cut(10, k + j) for j in range(t["n"])], np.uint8).reshape(-1, 768).astype(np.float32) / 255)
        k += t["n"]
    return X, y, tests


def _sheet(name):
    g = cv2.imread(str(D / f"{name}.png"), cv2.IMREAD_GRAYSCALE)
    cells = [{"row": f"r{k:03d}", "col": "c", "now": c["value"], "pat": glyphs.pattern(c["value"]), "box": c["box"], "status": c["status"],
              "how": c["how"], "token": c["token"], "role": c["role"]}
             for k, c in enumerate(json.loads((D / f"{name}.json").read_text(encoding="utf-8"))["cells"])]
    return g, cells


def _index_of(cells):
    ex = [c for c in cells if c["role"] == "example" and c.get("glyphs") is not None]
    X = np.array([im for c in ex for (ch, _), im in zip(c["pat"], c["glyphs"]) if ch.isdigit()], np.uint8).reshape(-1, 768).astype(np.float32) / 255
    y = np.array([int(ch) for c in ex for ch, _ in c["pat"] if ch.isdigit()])
    return glyphs.Index.fit(X, y)


# ---- the reader ---------------------------------------------------------------------------------------------------------------------

def test_a_crossbarless_4_every_reader_read_as_1_is_read_as_4_by_examples_of_other_pages():
    X, y, tests = _mosaic()
    ix = glyphs.Index.fit(X, y)
    read = {cell: "".join(str(int(d)) for d in ix.read(g)[0]) for cell, (_table, g) in tests.items()}
    assert read["p42/table/r004/1873"] == "840" and tests["p42/table/r004/1873"][0] == "810"
    assert read["p42/table/r006/1873"] == "10146" and tests["p42/table/r006/1873"][0] == "10,116"
    assert read["p42/table/r022/1876"] == "426171" and read["p42/table/r032/1873"] == "5483"
    assert read["p42/table/r002/1873"] == "4523" and read["p42/table/r005/1873"] == "3192"          # figures read right stay
    pred, conf, second = ix.read(tests["p42/table/r006/1873"][1])
    assert int(second[3]) == 1 and 0 < conf[3] < 1          # how sure, and the next nearest: the 1 the readers read


def test_a_page_is_never_read_by_its_own_examples():
    """A cell of a sum that closes is an example with the table's digit: read by itself it would give the table's figure back, and
    a line and its total misread alike would confirm each other."""
    X, y, tests = _mosaic()
    g = tests["p42/table/r006/1873"][1]
    own = np.repeat(g[3:4], 3, axis=0)                       # the crossbarless 4 of 10,1[4]6, kept three times as the 1 the table has
    ix = glyphs.Index.fit(np.vstack([X, own]), np.concatenate([y, [1, 1, 1]]), np.concatenate([np.zeros(len(y), int), [42, 42, 42]]))
    assert int(ix.read(g)[0][3]) == 1                        # read by its own example: the table's digit comes back
    assert int(ix.read(g, not_page=42)[0][3]) == 4           # as glyphs.reads asks: the page's own examples left out


def test_cells_are_cut_by_their_pieces_or_by_the_page_pitch_and_a_doubtful_box_is_refused():
    g, cells = _sheet("tab_cells")
    cells[3]["status"], cells[3]["token"] = "differs", "9.999"            # a word's box that reads another figure
    cells[5]["box"] = [cells[5]["box"][0] - 150, cells[5]["box"][1], cells[5]["box"][2], cells[5]["box"][3]]     # a box run over its neighbour
    m = glyphs.cut_cells(g, cells)
    assert m["up"] == 4 and 26 < m["adv"] < 30 and 42 < m["sep"]["."] < 50 and m["spread"] < 0.15        # one pitch, measured on the page
    assert "reads another figure ('9.999')" in cells[3]["refused"] and cells[5].get("refused")
    cut = [c for c in cells if c.get("cut")]
    assert len(cut) >= 36 and {c["cut"] for c in cut} == {"cc", "pitch"}
    assert all(len(c["glyphs"]) == len(c["pat"]) for c in cut)
    held = next(c for c in cells if c["role"] == "held")
    assert held["now"] == "43.4?3" and held["cut"] == "pitch" and len(held["glyphs"]) == 5          # the held digit is a glyph of the print


def test_a_digit_the_print_does_not_show_clearly_is_not_called_sure():
    """tabgencom p157/left r011 cs_brut '43.4?3': an agent recorded "cannot tell"; a careful eye reads a 6, the OCR a 0 and a 6."""
    g, cells = _sheet("tab_cells")
    glyphs.cut_cells(g, cells)
    meta = {"sure": {"cc": 0.2, "pitch": 0.2}, "lean": {"cc": 0.15, "pitch": 0.15}, "held_out": {"sure_right": 0.9998}}
    glyphs.read_cells("book", cells, meta, index=_index_of(cells))
    held = next(c for c in cells if c["role"] == "held")
    rd = held["read"]
    assert rd["held"] == [3] and rd["off"] == [] and rd["digits"][:3] == "434" and rd["digits"][4] == "3"
    assert rd["sure"][3] != "sure" and {rd["digits"][3], rd["runner"][3]} == {"0", "6"}
    r = {"now": held["now"], "read": rd}
    assert glyphs.value(r) == "43.4?3"                       # as a reading it gives no digit there: it counts for nothing at that place
    assert "digit [3], which the cell does not show" in glyphs.says(r, meta) and "sure (next" not in glyphs.says(r, meta)
    # a cell it reads two digits otherwise than the table is a cut or a box off the figure: refused, not reported
    other = next(c for c in cells if c.get("read") and len(c["pat"]) >= 4 and c["role"] == "example")
    wrong = dict(other, now="".join(ch if not ch.isdigit() else "9" if ch == "1" else "1" for ch in other["now"]))
    wrong["pat"] = glyphs.pattern(wrong["now"])
    wrong.pop("read")
    glyphs.read_cells("book", [wrong], meta, index=_index_of(cells))
    assert "otherwise than the table" in wrong["refused"] and "read" not in wrong


def test_a_plain_figure_is_cut_as_the_page_prints_it_in_groups_of_three():
    g, cells = _sheet("fao_cells")
    cells = [c for c in cells if c["now"].isdigit()]
    assert len(cells) >= 12 and all(len(c["pat"]) >= 4 for c in cells)
    m = glyphs.cut_cells(g, cells)
    assert m["groups"] and m["sep"][glyphs.GROUP] > 1.5 * m["adv"]
    assert all(c.get("cut") == "cc" and len(c["glyphs"]) == len(c["pat"]) for c in cells), [c.get("refused") for c in cells if c.get("refused")]
    # as held ('61300', five glyphs on one pitch) the same pieces do not stand: the figure would be cut by the pitch, a digit off
    c = cells[0]
    plain = glyphs.rel_centres(glyphs.pattern(c["now"]), m["adv"], m["sep"])
    grouped = glyphs.rel_centres(c["pat"], m["adv"], m["sep"])
    assert grouped[0] - plain[0] > 0.5 * m["adv"] and any(gap == glyphs.GROUP for _ch, gap in c["pat"])


def test_a_figure_with_a_space_that_groups_no_thousands_is_not_read_as_one_figure():
    """numfmt.same_spacing (project step b5eb): '1 98' and '198' are two readings (a key run in, or read apart). The reader cuts by the
    table's own pattern, so it would only give the table's spacing back: it refuses such a cell, and gives no measure from it."""
    g, cells = _sheet("fao_cells")
    cells = [c for c in cells if c["now"].isdigit()]
    odd = dict(cells[0], row="r900", now=cells[0]["now"][:-2] + " " + cells[0]["now"][-2:])     # '29 50' for the printed 2 950
    odd["pat"] = glyphs.pattern(odd["now"])
    m = glyphs.cut_cells(g, cells + [odd])
    assert "digits after a space that are no group of three" in odd["refused"] and "glyphs" not in odd
    assert m["groups"] and all(c.get("cut") for c in cells)          # the page's own steps are measured without it


def test_sureness_is_the_sureness_at_which_held_out_digits_were_right():
    rng = np.random.default_rng(0)
    conf = rng.random(20000)
    ok = (rng.random(20000) < np.clip(0.5 + 2.6 * conf, 0, 0.9995)).astype(float)       # right more often the surer it is
    ok[np.argsort(-conf)[:20]] = 0                           # a few wrong labels among the surest do not move the threshold
    thr, share, right = glyphs._threshold(conf, ok, 0.99)
    assert 0.15 < thr < 0.3 and 0.7 < share < 0.85 and right > 0.99
    assert glyphs._threshold(conf[:150], ok[:150], 0.99) is None


# ---- where it shows -----------------------------------------------------------------------------------------------------------------

@pytest.fixture
def book(tmp_path, monkeypatch):
    """pdf 42's lines r001-r007 as the first reading has them (imported) with the vision reading beside; the reader's real reads."""
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    for _ in range(44):
        doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text(encoding="utf-8"))
    s["numbers"] = {"thousands": [","]}
    src.write_text(json.dumps(s), encoding="utf-8")
    el = Element(lib.Ref.parse("book/p42/table"))
    el.add_reading("table", P42["columns"], P42["rows"], {"reader": "vlm", "model": "test"}, "reader")
    el.add_reading("table", P42["columns"], P42["rows"], {"reader": "vlm", "model": "test"}, "reader")
    el.set_role("r006", "total", "typist")
    for m in (across._PAGES, across._BEFORE, across._LINES, across._GAPS, across._WEIGHTS, across._RESTING, aligned._CELLS, aligned._ALIGNED):
        m.clear()
    reads = {tuple(k.split("/", 1)): v for k, v in P42["reads"].items()}
    monkeypatch.setattr(glyphs, "usable", lambda slug: dict(P42["meta"], slug="book", contradicts={"cells": 32468, "against_sum": 150, "pairs": 88}))
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: reads)
    return el, reads


def test_a_sum_that_closes_on_what_it_reads_too_settles_nothing_and_the_evidence_says_what_it_reads(book):
    el, reads = book
    st = el.state()
    assert st["rows"]["r004"]["1873"] == "810" and st["rows"]["r006"]["1873"] == "10,116"
    C = aligned.evidence(el, st)
    ev = C.cell("r004", "1873")
    assert ev["glyphs"]["otherwise"]["value"] == "840" and ev["glyphs"]["otherwise"]["digit"] == "4" and ev["glyphs"]["reads"] == "840"
    # 4,523 + 1,591 + 810 + 3,192 = 10,116 closes; so does 840 with the 10,146 it reads at the total: no value stands alone
    assert ev["stands"] is None and "840" in ev["rivals"] and not ev["settled"]
    ls = C.lines(ev)
    assert ls[0].startswith("the book's own digits read 4 at digit [1], where the table has 1, sure (next nearest 1)") and "never a decision" in ls[0]
    # judge a8f5: no share of its sure digits right on held-out pages is quoted where it reads against the table; what is said is
    # what is measured for this kind of place, and that no look is recorded yet
    assert "99.9" not in ls[0] and "held out," not in ls[0] and ev["glyphs"]["kind"] == "pair"
    assert "The sum closes on what it reads in another of its cells too: arithmetic cannot tell the two" in ls[0]
    assert "What looks at such places showed in this book: dig-a glyphs book." in ls[0]
    assert any("arithmetic does not settle it alone" in x and "840" in x for x in ls)
    tot = C.cell("r006", "1873")
    assert tot["glyphs"]["otherwise"]["value"] == "10,146" and tot["stands"] is None
    # a figure it reads as the table has it is said so, and stands as before
    ok = C.cell("r002", "1873")
    assert ok["glyphs"]["otherwise"] is None and C.lines(ok)[0] == "the book's own digits read 4,523 as the table has it, sure of every digit"
    # it is one more reading of the cell, of a family of its own; nothing is written
    fam: dict = {}
    rd = aligned.readings_of(el, st, "r004", "1873", C, fam)
    assert (glyphs.WHO, "840") in rd and fam[(glyphs.WHO, "840")] == glyphs.FAMILY and aligned.family_of("vlm") != glyphs.FAMILY
    assert el.state()["version"] == st["version"] and not el.state()["issues"]
    plan = {(x["row"], x["col"]): x for x in aligned.settle_plan(el, st)}
    assert ("r004", "1873") not in plan or plan[("r004", "1873")]["act"] in ("skip", "none")


def test_a_value_that_stands_on_its_sum_is_not_closed_in_silence_where_it_reads_another_digit_sure(book, monkeypatch):
    """Only the line read otherwise (the total as the table has it): the sum closes with 810 and not with 840. The print may differ
    from the arithmetic (a misprint stays as printed) or the reader misreads: a look decides, not the bulk settle."""
    el, reads = book
    lone = dict(reads)
    lone[("r006", "1873")] = {"now": "10,116", "read": dict(reads[("r006", "1873")]["read"], digits="10116", off=[])}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: lone)
    iss = el.issue("r004", "1873", "the readers differ on the middle digit", "unit", found_by="disagreement:test", why=["readers-differ"])
    aligned._CELLS.clear()
    st = el.state()
    C = aligned.evidence(el, st)
    ev = C.cell("r004", "1873")
    assert ev["stands"] and ev["glyphs"]["against_sum"] and ev["settled"] is None and ev["glyphs"]["kind"] == "sum"
    said = C.lines(ev, iss["id"])[0]
    assert ("Against a sum that closes with the table's figure: on this book's pages held out it read so, sure, in 150 of 32,468 cells of "
            "closing sums, and arithmetic was against it in every one") in said and "99.9" not in said
    line = next(x for x in C.lines(ev, iss["id"]) if "closes its sum" in x)
    assert "the book's own digits read 840 here, sure" in line and "not settled without a look" in line and "arithmetic settles it" not in " ".join(C.lines(ev))
    x = next(x for x in aligned.settle_plan(el, st) if (x["row"], x["col"]) == ("r004", "1873"))
    assert x["act"] == "skip" and x["glyphs"] == "840" and "book's own digits" in x["why"]
    # the same cell with nothing read otherwise is closed by the bulk settle, as before
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: {})
    aligned._CELLS.clear()
    y = next(x for x in aligned.settle_plan(el, st) if (x["row"], x["col"]) == ("r004", "1873"))
    assert y["act"] == "close" and iss["id"] in y["doubts"]


def test_the_sweep_names_the_pair_and_the_failing_sums_its_reading_closes(book, monkeypatch):
    el, _reads = book
    fs = {(f["row"], f["col"]): f for f in glyphs.table_findings(el, el.state())}
    pair = fs[("r004", "1873")]
    assert pair["kind"] == "pair" and pair["reads"] == "840" and pair["sums"][0]["with"] == [{"cell": "r006/1873", "table": "10,116", "reads": "10,146"}]
    assert fs[("r006", "1873")]["kind"] == "pair"
    # 4,600 + 4,913 + 829 is 30 short of the total 10,372, and closes with the 4,943 it reads; 14,251 … is 3 short and closes with 14,254
    assert fs[("r004", "1870")]["kind"] == "mends" and fs[("r004", "1870")]["mends"]["off"] == 30
    assert fs[("r002", "1869")]["kind"] == "mends" and fs[("r002", "1869")]["reads"] == "14,254"
    line = glyphs.finding_line(pair)
    assert "book/p42/table/r004/1873  table 810  reads 840 ([1] 4), sure" in line and "closes as well with 840 here and 10,146 at r006/1873" in line
    assert "as the table" in line and "look: dig-a view book/p42/table/r004/1873" in line and "box traced" in line and pair["own_box"]
    # the catch-up kind lists them for an accepted unit; a look recorded on a cell takes it off the list
    item, = glyphs.items("book", [42])
    assert item["kind"] == "glyphs" and item["where"] == "book/p42/table" and "r004/1873" in item["cells"] and "never a decision" in item["fix"]
    n = len(item["cells"])
    assert cli.main(["confirm", "book/p42/table/r004/1873", "--no-doubt", "--seen", "810: a 1 with its foot serif"]) == 0
    aligned._CELLS.clear()
    item, = glyphs.items("book", [42])
    assert "r004/1873" not in item["cells"] and len(item["cells"]) == n - 1
    # a look made before the book had this reader did not have its evidence (TDC pdf 24 r003/1876: 1,219 "corrected after a look"
    # to 1,249 to close a sum that 4,840 for 4,810 closes too): the cell is listed once more, the look said
    meta = glyphs.usable("book")
    monkeypatch.setattr(glyphs, "usable", lambda slug: dict(meta, first="2999-01-01T00:00:00+00:00"))
    item, = glyphs.items("book", [42])
    assert "r004/1873" in item["cells"] and "looked at before the book had this reader" in " ".join(item["every"])


def test_it_counts_as_a_family_for_a_digit_on_record_only_where_it_is_sure(book, monkeypatch):
    """A held digit one family of readers reads is not on record (judge 89c1: one family fails alike). The book's own digits, sure of
    the same digit, are a second family: it is on record, and no sum puts another there without a look. Not sure, it says nothing."""
    el, reads = book
    assert cli.main(["fix", "book/p42/table/r004/1873", "--to", "8?0", "--seen", "the middle digit is a thin stroke", "--reason", "not told"]) == 0
    aligned._CELLS.clear()
    st = el.state()
    assert st["rows"]["r004"]["1873"] == "8?0"
    held = dict(reads)
    held[("r004", "1873")] = {"now": "8?0", "read": {"digits": "810", "conf": [0.5, 0.45, 0.4], "runner": "647", "sure": ["sure"] * 3, "off": [], "held": [1], "cut": "cc"}}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: held)
    ps = settles.print_says(el, st, "r004", "1873", "840")
    assert ps["on_record"] == "1" and glyphs.FAMILY in ps["families"]["1"] and ps["verdict"] in settles.AGAINST
    unsure = dict(held)
    unsure[("r004", "1873")] = {"now": "8?0", "read": dict(held[("r004", "1873")]["read"], sure=["sure", "leans", "sure"])}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: unsure)
    aligned._CELLS.clear()
    ps = settles.print_says(el, st, "r004", "1873", "840")
    assert glyphs.FAMILY not in ps["families"].get("1", "")
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: {})
    aligned._CELLS.clear()
    assert settles.print_says(el, st, "r004", "1873", "840")["on_record"] == ps["on_record"]         # as without the reader
    # judge a8f5: read in a box that is not the cell's own word (one digit off: it may be the neighbour's) it counts for nothing
    near = dict(held)
    near[("r004", "1873")] = {"now": "8?0", "read": dict(held[("r004", "1873")]["read"], box="near now", own=False)}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: near)
    aligned._CELLS.clear()
    assert glyphs.value(near[("r004", "1873")]) is None
    assert glyphs.FAMILY not in settles.print_says(el, st, "r004", "1873", "840")["families"].get("1", "")
    assert "read in a box near now" in glyphs.says(near[("r004", "1873")]) and "counts for nothing on record" in glyphs.says(near[("r004", "1873")])
    # and it reads the box the OCR's word stands in: with that word alone it is one witness, not two families
    fam = {"own": glyphs.FAMILY, "word": aligned.OCR, "model": aligned.VISION}
    assert settles._support(["own", "word"], fam) == [aligned.OCR] and not settles._recorded(["own", "word"], fam)
    assert settles._recorded(["own", "model"], fam) and settles._recorded(["word", "model"], fam)


def test_the_box_a_cell_is_read_in_is_said_and_a_held_cell_is_not_read_in_another_words_box():
    assert glyphs.box_words({"now": "810", "status": "traced", "src": "pin"}) == ("traced", True)
    assert glyphs.box_words({"now": "810", "status": "traced", "src": "trace"}) == ("traced now", True)
    assert glyphs.box_words({"now": "11", "status": "near", "token": "31", "src": "trace"}) == ("near now", False)      # tabgencom p282/left r035
    assert glyphs.box_words({"now": "3.?93", "status": "near", "token": "3.693", "src": "pin"}) == ("traced", True)    # the held cell's own word
    assert glyphs.box_words({"now": "3.?93", "status": "near", "token": "3.593", "src": "pin"}) == ("traced", True)
    assert glyphs.box_words({"now": "3.?93", "status": "near", "token": "8.693", "src": "pin"})[1] is False
    g, cells = _sheet("tab_cells")
    held = next(c for c in cells if c["role"] == "held")
    assert glyphs.fits_held(held["now"], held["token"])
    other = dict(held, row="r999", token="48.908", status="differs")                    # a held cell with the neighbour's word in its box
    cells.append(other)
    glyphs.cut_cells(g, cells)
    assert held.get("cut") and "reads another figure ('48.908')" in other["refused"]


# ---- a book that cannot have it, and the catch-up --------------------------------------------------------------------------------

def test_a_book_without_closing_sums_is_told_it_cannot_have_the_reader(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text("region,maize\nBantam,120\nBatavia,200\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t7", str(f), "--method", "typed by hand"]) == 0
    assert "not taught yet" in glyphs.status_words("book")[0] and glyphs.usable("book") is None
    assert cli.main(["glyphs", "book", "--teach", "--workers", "1"]) == 3
    out = capsys.readouterr().out
    assert "this book cannot have it" in out and "none of its tables holds a believed sum that closes exactly" in out
    m = glyphs.status("book")
    assert m["ok"] is False and glyphs.usable("book") is None and glyphs.reads(Element(lib.Ref.parse("book/p1/t7"))) == {}
    # its evidence is as before: nothing of the reader in it, nothing listed
    ev = aligned.evidence(Element(lib.Ref.parse("book/p1/t7"))).cell("r001", "maize")
    assert "glyphs" not in ev and glyphs.items("book", [1]) == [] and glyphs.sweep("book") == []


def test_the_looks_recorded_in_the_book_are_counted_by_kind_of_place(book):
    """What `dig-a glyphs BOOK` says of the places where it reads against the table: the looks at such cells, from the tables' own
    records."""
    el, reads = book
    meta = glyphs.usable("book")
    st = el.state()
    glyphs._keep(el, st, meta, reads)
    words = glyphs.context("sum", meta, "book")
    assert glyphs.looked("book") == {} and glyphs.tally("book") == {"sum": [0, 0], "mends": [0, 0], "readings": [0, 0]}
    # someone looks at r004/1870 (4,913: its sum is 30 off, it reads 4,943) and the print has the 4: one that mended a sum
    assert cli.main(["fix", "book/p42/table/r004/1870", "--to", "4,943", "--seen", "4,9 then a 4 with no foot serif, 3", "--reason", "misread"]) == 0
    # someone looks at r006/1873 and reads the table's 10,116 where it reads 10,146
    assert cli.main(["confirm", "book/p42/table/r006/1873", "--no-doubt", "--seen", "10,116"]) == 0
    st = el.state()
    now = dict(reads)
    now[("r004", "1870")] = {"now": "4,943", "read": dict(reads[("r004", "1870")]["read"], off=[])}
    glyphs._keep(el, st, meta, now)
    t = glyphs.tally("book")
    assert t["mends"] == [1, 0] and t["sum"] == [0, 1] and t["readings"] == [0, 0]
    assert glyphs.looked("book")["mends"] == [1, 0]              # kept for `dig-a glyphs BOOK` (looked.json)
    # a cell's evidence does not quote it: every unit's kept check reads that evidence (track), and would be computed again each
    # time a look anywhere in the book moved the count
    assert glyphs.context("sum", meta, "book") == words and "dig-a glyphs book" in words


def test_a_kept_check_stays_kept_when_it_reads_a_table_for_the_first_time_and_notices_a_teaching(book, monkeypatch):
    """A unit's check is kept by what it read (track) and anything that writes to the library is not kept: a table's reads, written
    the first time the table is asked, are a cache that gives the same answer whatever it holds; the reader itself is not."""
    from diga import track
    monkeypatch.delenv("DIGA_MEMO", raising=False)
    el, reads = book
    meta, st, calls = glyphs.usable("book"), el.state(), []

    def check():
        calls.append(1)
        glyphs.status("book")                       # what every cell's evidence asks first: is the book taught?
        glyphs._keep(el, st, meta, reads)           # what reads() does the first time a table is asked
        return len(reads)
    assert "glyph-reads" in str(glyphs._reads_file("book", el)) and track.cached("book", "checklist", ("r135",), check) == len(reads)
    track.cached("book", "checklist", ("r135",), check)
    assert len(calls) == 1                          # kept, though it wrote the table's reads
    glyphs.root("book").mkdir(parents=True, exist_ok=True)
    lib.write_json(glyphs.root("book") / "meta.json", dict(meta, at="2999-01-01"))
    track.cached("book", "checklist", ("r135",), check)
    assert len(calls) == 2                          # the book was taught since: computed again


def test_the_reader_takes_the_cores_it_was_given_and_no_more():
    """Taught before a unit starts, on a machine doing other work: numpy's and OpenCV's own threads are held to its processes
    (unbounded, one matrix product took all 32 cores: five times the processor time for 2.5 times the speed) and given back."""
    import cv2
    assert glyphs._workers(3) == 3 and 1 <= glyphs._workers(None) <= 8
    with glyphs._threads(64) as outer:                  # what the process had (a bound already set lower is kept)
        had = [was for _f, was in outer.back]
    with glyphs._threads(2) as t:
        assert cv2.getNumThreads() <= 2 and [was for _f, was in t.back] == had
        X = np.random.default_rng(0).random((200, 64), dtype=np.float32)
        assert (X @ X.T).shape == (200, 200)
    with glyphs._threads(64) as after:
        assert [was for _f, was in after.back] == had  # given back


def test_teaching_is_due_once_and_dig_a_runs_it_before_a_run_starts(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    assert glyphs.due("book") == "it was never taught"
    m = glyphs.teach_if_due("book", workers=1)
    assert m and m["ok"] is False and glyphs.due("book") is None and glyphs.teach_if_due("book", workers=1) is None
    assert cli.main(["glyphs", "book", "--teach", "--if-due"]) == 0                    # nothing due: said, nothing taught again
    assert glyphs.status("book")["at"] == m["at"]
    assert "glyphs" in runner.READ_ONLY and {"unit", "refresh", "triage"} <= set(runner.TEACH_BEFORE) and "plan" not in runner.TEACH_BEFORE


def test_the_catch_up_kind_is_wired():
    assert "glyphs" in refresh.KINDS and refresh.ITEM_SINCE["glyphs"] == 28 <= refresh.CHECKLIST and "R135" in refresh.KIND_WHY["glyphs"]
    assert harness.CATCH_UP["own_digits_read_otherwise"] == ["glyphs"]
    assert refresh.glyph_items("no-such-book", [1]) == []


# ---- R138: between a sum and the readers on record -------------------------------------------------------------------------------------
# pdf 42's 1870 column as the readings have it: 4,600 + 4,913 + 829 = 10,342 under a total of 10,372; the print has 4,943 (the book's
# crossbarless 4, a 1 to both vision readings). The cell is held at that digit, as an agent that cannot tell 4 from 1 leaves it.

SUM_1870 = "sum:r006/1870=r002/1870+r004/1870+r005/1870"
BOTH = {"n": [17000] * 10, "pairs": {"4>1": 185, "9>0": 47, "6>0": 11}}


MEASURED_LINE = {"cc": {"line": "999 in 1,000 right at that sureness"}, "pitch": {"line": "999 in 1,000 right at that sureness"}}


def _taught(monkeypatch, both=None, line=True, **more):
    """The book's reader with what teaching counts since R138: the readers' confusions and whether its sure line is measured."""
    meta = glyphs.usable("book")
    m = dict(meta, confused={"vision": BOTH, "ocr": BOTH, "both": BOTH if both is None else both},
             held_out={**(meta.get("held_out") or {}), "by_cut": MEASURED_LINE if line else {"cc": {"line": "the floor (0.3)"}, "pitch": {"line": "the floor (0.3)"}},
                       "misread": {"places": 2633, "sure": 1977, "sure_right": 0.9944, "sure_wrong": 11}}, **more)
    monkeypatch.setattr(glyphs, "usable", lambda slug: m)
    for c in (aligned._CELLS, aligned._ALIGNED):
        c.clear()
    return m


def _held(el, reads, cell="r004", to="4,9?3", unsure=None, monkeypatch=None, confused=None):
    from diga import settles
    # the OCR read these lines as the model did (on the real page too): the second family that puts the digit on record
    el.add_reading("table", P42["columns"], P42["rows"], {"reader": "paddle", "model": "test"}, "reader")
    assert cli.main(["hold", f"book/p42/table/{cell}/1870", "--to", to, "--seen", "a thin glyph at the tens", "--use", to,
                     "--decision", "the digit cannot be told", "--why", "faint", "--evidence", "no-support"]) == 0
    if unsure is not None:               # the reader as it is where the glyph is broken: not sure of that digit
        r = reads[(cell, "1870")]
        now = dict(reads)
        now[(cell, "1870")] = {**r, "read": {**r["read"], "sure": ["unsure" if j == unsure else w for j, w in enumerate(r["read"]["sure"])]}}
        monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: now)
    if confused is not None:
        meta = glyphs.usable("book")
        monkeypatch.setattr(glyphs, "usable", lambda slug: dict(meta, confused={"vision": BOTH, "ocr": BOTH, "both": confused}))
    for m in (aligned._CELLS, aligned._ALIGNED):
        m.clear()
    return el.state(), settles


def test_r138_kind_1_the_sum_and_the_books_own_digits_agree_and_the_claim_is_taken_with_no_look(book, monkeypatch):
    el, reads = book
    st, settles = _held(el, reads)
    # judge df69: without a measured confusion of that very pair, or with a sure line that is only the floor, a look comes first
    ps = settles.print_says(el, st, "r004", "1870", "4,943")
    assert ps["kind"] == 1 and ps["gate"] == {"confused": False, "line": False} and ps["verdict"] in ("table", "otherwise")
    for both, line, why in (({"n": [17000] * 10, "pairs": {"9>0": 47}}, True, "no measured confusion"), (None, False, "its sure line is the floor")):
        _taught(monkeypatch, both=both, line=line)
        with pytest.raises(lib.DigaError) as e:
            settles.check(el, st, "r004", "1870", "4,943", SUM_1870)
        assert "as the sum gives it; that spares the look only where" in str(e.value) and why in str(e.value) and "Look at a crop" in str(e.value)
        assert any(why in x and "that spares the look only where" in x for x in aligned.evidence(el, st).lines(aligned.evidence(el, st).cell("r004", "1870")))
    _taught(monkeypatch)                # both measured: 4 read as 1 by both families at 185 of 17,000 places; the line 999 in 1,000
    ps = settles.print_says(el, st, "r004", "1870", "4,943")
    assert ps["on_record"] == "1" and ps["own"]["state"] == "sure" and ps["own"]["reads"] == "4" and ps["kind"] == 1 and ps["verdict"] == "own"
    # where the tie-break speaks, the rate quoted is the one measured at contested places (not the 999 in 1,000 of clean digits)
    assert "it was sure at 1,977 places and wrong at 11 of them" in settles.print_words(ps) and "both read 1 at 185 of 17,000 places" in settles.print_words(ps)
    c = settles.check(el, st, "r004", "1870", "4,943", SUM_1870)                 # no look, no --crop: arithmetic and a reader taught by it
    assert c["own"]["reads"] == "4" and c["own"]["on_record"] == "1" and "1" in c["readers"]["other"] and c["own"]["stamp"] == glyphs.usable("book").get("stamp")
    assert "what the book's own digits read there too, sure, in the cell's own box" in settles.say(c) and "with no look" in settles.say(c)
    ev = aligned.evidence(el, st).cell("r004", "1870")
    assert ev["given"]["value"] == "4,943" and ev["given"]["print"]["verdict"] == "own" and not ev.get("against")
    assert any("a correction that rests on both, no look is needed" in x for x in aligned.evidence(el, st).lines(ev))
    assert cli.main(["decide", "book/p42/table/r004/1870", "--use", "4,943", "--settled-by", SUM_1870, "--why", "faint",
                     "--evidence", "column-sum"]) == 0
    st = el.state()
    assert settles.restored(el, st, "r004", "1870") == "4,943" and st["rows"]["r004"]["1870"] == "4,9?3"     # the cell keeps what it shows
    # judge df69: the settlement keeps what the reader read. Taught again and not sure there any more, it does not lapse in
    # silence (the cell would show its ? again on an accepted page) nor stand unseen: the refresh kind lists it
    r = reads[("r004", "1870")]
    now = dict(reads)
    now[("r004", "1870")] = {**r, "read": {**r["read"], "sure": ["sure", "sure", "leans", "sure"]}}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: now)
    _taught(monkeypatch, both={"n": [17000] * 10, "pairs": {}}, line=False)          # and nothing of its gates is measured now
    assert settles.print_says(el, st, "r004", "1870", "4,943")["verdict"] in ("table", "otherwise")          # asked afresh: a look
    assert settles.restored(el, st, "r004", "1870") == "4,943"                                              # the record stands
    its = glyphs.items("book", [42])
    assert any("settlements rest on what the book's own digits read when they were made" in i["what"] and "r004/1870" in i["cells"] for i in its)
    why = glyphs.differs_now(next(x["own"] for i in st["issues"].values() for x in (i.get("settles") or []) if x.get("own")),
                             glyphs.at_held(now[("r004", "1870")], [2]))
    assert "it rests on the book's own digits reading 4 there, sure; as taught now: the book's own digits are not sure there either" in why
    assert glyphs.differs_now({"state": "unsure", "lean": "4"}, {"state": "sure", "reads": "1", "runner": "4"}) and not glyphs.differs_now(
        {"state": "sure", "reads": "4"}, {"state": "sure", "reads": "4", "runner": "1"})


def test_r138_kind_2_the_books_own_digits_back_the_digit_on_record_and_the_sum_is_told_why_not(book):
    """r002 4,600 held at its hundreds: with r004 as the readings have it (4,913) the sum wants 4,630; both readings and the book's
    own digits read the 0."""
    el, reads = book
    st, settles = _held(el, reads, cell="r002", to="4,6?0")
    ps = settles.print_says(el, st, "r002", "1870", "4,630")
    assert ps["on_record"] == "0" and ps["own"]["reads"] == "0" and ps["kind"] == 2 and ps["verdict"] == "printed" and "printed" in settles.AGAINST
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r002", "1870", "4,630", SUM_1870)
    said = str(e.value)
    assert "the book's own digits read 0 there, sure, in the cell's own box" in said and "the print shows 0" in said
    assert "no look is asked" in said and "--use 4,600 --settled-by read:" in said and "gap on its total" in said
    c = settles.check(el, st, "r002", "1870", "4,600", "read:")                 # no look: three kinds of reader read it
    assert c["kind"] == "read" and c["own"]["reads"] == "0" and "untold" not in c and "the print shows it" in settles.say(c)
    assert settles.holds(el, st, "r002", "1870", "4,600", c)


def test_r138_kind_3_the_reader_is_not_sure_either_and_the_record_stands_unless_its_readers_mix_the_two_digits(book, monkeypatch):
    el, reads = book
    st, settles = _held(el, reads, unsure=2, monkeypatch=monkeypatch, confused={"n": [17000] * 10, "pairs": {"9>0": 47}})
    ps = settles.print_says(el, st, "r004", "1870", "4,943")
    assert ps["own"]["state"] == "unsure" and ps["kind"] == 3 and ps["verdict"] in ("table", "otherwise") and not ps["confused"]["measured"]
    # a look that cannot tell does not undo the digit on record (judge 89c1), and the refusal says what the reader and the count say
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r004", "1870", "4,943", SUM_1870, seen=[{"dpi": 700, "untold": {2}, "digits": {}, "saw": "a thin stroke"}])
    assert "--settled-by read:" in str(e.value) and "are not sure there either" in str(e.value) and "no measured confusion" in str(e.value)
    with pytest.raises(lib.DigaError):
        settles.check(el, st, "r004", "1870", "4,913", "read:")                 # the reader is not sure: the look is asked, as before
    # this book's two families are measured to read 1 where its sums fix 4 (TDC: 185 of 17,000 places): their 1 is no evidence
    meta = glyphs.usable("book")
    monkeypatch.setattr(glyphs, "usable", lambda slug: dict(meta, confused={"vision": BOTH, "ocr": BOTH, "both": BOTH}))
    ps = settles.print_says(el, st, "r004", "1870", "4,943")
    assert ps["confused"]["measured"] and ps["confused"]["both"] == [185, 17000] and ps["verdict"] == "otherwise"     # still: no look says it cannot be told
    assert glyphs.confusion(glyphs.usable("book"), "6", "0")["measured"] is False          # 11 of 17,000: under one in a thousand
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r004", "1870", "4,943", SUM_1870)
    assert "nobody can tell on this copy and the sum gives the value to use" in str(e.value) and "[2]=?" in str(e.value)
    look = [{"dpi": 700, "untold": {2}, "digits": {}, "saw": "a thin stroke, 4 or 1"}]
    c = settles.check(el, st, "r004", "1870", "4,943", SUM_1870, seen=look)                  # with the look that cannot tell: taken
    assert c["nobody"]["own"]["state"] == "unsure" and c["nobody"]["on_record"] == "1"
    assert settles.stated([c]).startswith("a stated uncertainty: the digit is given by arithmetic where nobody can tell it")
    # judge df69: a reader that cannot cut the cell backs nothing: the look alone does not undo the digit on record
    cut = dict(reads)
    cut[("r004", "1870")] = {"now": "4,913", "refused": "the pieces and the page's pitch disagree"}
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: cut)
    for m_ in (aligned._CELLS, aligned._ALIGNED):
        m_.clear()
    ps = settles.print_says(el, st, "r004", "1870", "4,943", seen=look)
    assert ps["own"]["state"] == "refused" and ps["kind"] == 3 and ps["untold"] and ps["verdict"] in ("table", "otherwise")
    with pytest.raises(lib.DigaError) as e:
        settles.check(el, st, "r004", "1870", "4,943", SUM_1870, seen=look)
    assert "cannot cut the cell" in str(e.value) and "that backs nothing either way" in str(e.value) and "--settled-by read:" in str(e.value)


def test_r138_the_sure_line_is_where_it_was_right_999_times_in_1000_and_never_under_the_floor():
    rng = np.random.default_rng(1)
    conf = rng.random(40000).astype(np.float32)
    ok = rng.random(40000) > np.where(conf < 0.2, 0.05, np.where(conf < 0.45, 0.004, 0.0002))       # 5%, 0.4%, 0.02% wrong
    t99, t999 = glyphs._threshold(conf, ok.astype(float), glyphs.SURE_RIGHT), glyphs._threshold(conf, ok.astype(float), glyphs.SURE_STRICT)
    assert 0.15 < t99[0] < 0.3 and 0.38 < t999[0] < 0.55 and glyphs.SURE_FLOOR == 0.30 and glyphs.CODE >= 2
    # what the tie-break stands on: at_held calls a digit sure only as the reads do, in the cell's own box
    r = {"now": "8?0", "read": {"digits": "840", "conf": [0.5, 0.45, 0.5], "runner": "311", "sure": ["sure"] * 3, "off": [], "held": [1], "box": "traced", "own": True}}
    assert glyphs.at_held(r, [1]) == {"reads": "4", "lean": "4", "conf": [0.45], "runner": "1", "box": "traced", "cut": None, "state": "sure"}
    assert glyphs.at_held({**r, "read": {**r["read"], "sure": ["sure", "leans", "sure"]}}, [1])["state"] == "unsure"
    assert glyphs.at_held({**r, "read": {**r["read"], "own": False, "box": "near"}}, [1])["state"] == "near"
    assert glyphs.at_held({"now": "8?0", "refused": "its word's box reads another figure"}, [1])["state"] == "refused" and glyphs.at_held(None, [1])["state"] == "none"


def test_r138_a_digit_nobody_can_tell_and_nothing_gives_is_a_stated_uncertainty_with_what_was_tried(book, monkeypatch):
    el, reads = book
    st, settles = _held(el, reads, unsure=2, monkeypatch=monkeypatch)
    look = [{"dpi": 700, "untold": {2}, "digits": {}, "saw": "a thin stroke, 4 or 1"}]
    with pytest.raises(lib.DigaError) as e:            # a digit is on record: that is its value to use
        settles.check(el, st, "r004", "1870", "4,9?3", "untold:", seen=look)
    assert "is on record" in str(e.value) and "--settled-by read:" in str(e.value)
    monkeypatch.setattr(settles, "_recorded", lambda whos, fam: False)          # as where one reader alone read the place
    with pytest.raises(lib.DigaError) as e:            # and a sum gives the digit: that is its value to use
        settles.check(el, st, "r004", "1870", "4,9?3", "untold:", seen=look)
    assert "a sum of the cell's evidence gives 4,943" in str(e.value)
    assert cli.main(["hold", "book/p42/table/r002/1870", "--to", "4,?00", "--seen", "a blot at the hundreds", "--use", "4,?00",
                     "--decision", "the digit cannot be told", "--why", "smudge", "--evidence", "no-support"]) == 0          # two unknowns: the sum gives neither
    for m in (aligned._CELLS, aligned._ALIGNED):
        m.clear()
    st = el.state()
    with pytest.raises(lib.DigaError) as e:            # no look yet
        settles.check(el, st, "r004", "1870", "4,9?3", "untold:")
    assert "takes the look that says the digit cannot be told" in str(e.value)
    c = settles.check(el, st, "r004", "1870", "4,9?3", "untold:", seen=look)
    assert c["kind"] == "untold" and c["own"]["state"] == "unsure" and "1" in c["readers"]
    assert settles.say(c).startswith("not told: nobody can tell the digit on this copy") and "waits on nobody" in settles.say(c)
    assert settles.stated([c]) == "not told on this copy, a stated uncertainty: no figure was restored and none is given" == settles.rests_on([c])
    assert settles.stated([{"kind": "sum"}]) is None and settles.rests_on([{"kind": "sum"}]) == "restored from evidence dig-a checked"
    now_ = glyphs.reads(el, st)
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: {**now_, ("r004", "1870"): {"now": "4,913", "refused": "the pieces and the pitch disagree"}})
    for m_ in (aligned._CELLS, aligned._ALIGNED):
        m_.clear()
    with pytest.raises(lib.DigaError) as e:            # judge df69: a reader that cannot cut the cell backs nothing
        settles.check(el, st, "r004", "1870", "4,9?3", "untold:", seen=look)
    assert "that backs nothing" in str(e.value) and "stays a question" in str(e.value)
    monkeypatch.setattr(glyphs, "reads", lambda el_, st=None: now_)
    for m_ in (aligned._CELLS, aligned._ALIGNED):
        m_.clear()
    with pytest.raises(lib.DigaError):                 # the reader reads r002's digit, sure: not a digit nobody can tell
        settles.check(el, st, "r002", "1870", "4,?00", "untold:", seen=[{"dpi": 700, "untold": {1}, "digits": {}, "saw": "a blot"}])
    # recorded, it waits on nobody: the page's list has it with what other print settles, for information (R132 means 5)
    from diga import viewer
    before = viewer.attention("book", 42)
    assert any(e.get("row") == "r004" and e.get("col") == "1870" for e in before["entries"])
    assert cli.main(["decide", "book/p42/table/r004/1870", "--use", "4,9?3", "--settled-by", "untold:", "--crop", "700:[2]=? a thin stroke, 4 or 1",
                     "--why", "faint", "--evidence", "no-support"]) == 0
    st = el.state()
    assert settles.restored(el, st, "r004", "1870") == "4,9?3" and st["rows"]["r004"]["1870"] == "4,9?3"
    after = viewer.attention("book", 42)
    assert not any(e.get("row") == "r004" and e.get("col") == "1870" for e in after["entries"])
    assert any(e.get("row") == "r004" and e.get("col") == "1870" for e in after["restored"])
    # and nobody reads it as a figure someone verified: the viewer's list, `dig-a issues` and the export say what it is
    item = next(x for x in viewer.review(kind="restored", slug="book")["items"] if x.get("row") == "r004" and x.get("col") == "1870")
    assert item["text"].startswith("Not told on this copy, a stated uncertainty: no figure was restored")
    out = Path(lib.home()).parent / "p42.csv"
    assert cli.main(["export", "book/p42/table", "--out", str(out)]) == 0
    assert '"4,9?3"' in out.read_text(encoding="utf-8")                           # exported as it stands, with its ?
    line = next(x for x in Path(str(out) + ".status.csv").read_text(encoding="utf-8").splitlines() if "/r004,1870," in x)
    assert "not told on this copy, a stated uncertainty: no figure was restored and none is given (R138; the print shows '4,9?3')" in line
    assert "restored from evidence" not in line
