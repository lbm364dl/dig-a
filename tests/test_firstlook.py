"""R124: doubts reach an agent first, whatever raised them (revised by judge c948: a sum gap is never noted on the print without an agent's look).

Seen on tabgencom-fr-1928-p1 (the reviewer Justin's 325 answers, 2026-11-23/24): 189 were "as printed", the table was right; about 55
came from the viewer's "OCR reads otherwise" list with no doubt raised (p63 exp r071 cs_val '1.006', p83 imp r023 cg_qty '6.547' …),
13 from check:pin doubts (p62 imp r032 c02 'Bois communs' 104.423 where two engines read 101.421; p70 imp r011 34.611), and sum gaps
nobody could locate (p80 imp r038 cs_val 121.409, check:sum, answered as printed). An OCR-only disagreement and a disagreement between
readers are places for an agent to look first; a sum nothing explains is the print disagreeing with itself (R83). Fixtures are shaped
like those cells; the real library is not needed (the readers are stood in for)."""
import pymupdf
import pytest

from diga import cli, firstlook, harness as H, lib, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)
from test_viewer import _pin_by_hand


class Readers:
    """Stands in for dig-a crossread: both families read `said[row/col]` on the cell's crop; agree when that is the stored figure.
    A cell not in `said` is one the vision model could not be asked about (no answer)."""
    def __init__(self, said):
        self.said, self.asked = said, []

    def crossread(self, cells, provider=None):
        out = []
        for el, r, c in cells:
            self.asked.append(f"{r}/{c}")
            stored = el.state()["rows"][r][c]
            if f"{r}/{c}" not in self.said:
                out.append({"row": r, "col": c, "vlm": {"error": "no key"}, "ocr": {}, "verdict": "look", "why": "the vision model gave no answer"})
                continue
            v = self.said[f"{r}/{c}"]
            out.append({"row": r, "col": c, "vlm": {"text": v}, "ocr": {"paddle": v, "rapid": v},
                        "verdict": "agree" if v == stored else "look", "why": "" if v == stored else f"the vision model reads {v!r}"})
        return out


def _att():
    viewer._ATT_EL.clear()
    return viewer.attention("book", 1, with_comments=False)


def _t7():
    return Element(lib.Ref.parse("book/p1/t7"))


def test_an_ocr_only_figure_is_never_to_check_and_the_first_look_settles_or_leaves_a_doubt(library, monkeypatch):
    """p63 exp r071 '1.006' (the OCR read '1.906', Justin: 1.906) and p83 imp r023 '6.547' (the OCR read otherwise, Justin: as printed):
    neither is a person's question before an agent looked. The readers on a close crop read 6.547 as the table holds: recorded, kept
    for information. They read another figure for the other: a doubt check:pin with what was tried, for the agent's eye, then a person."""
    el = _t7()
    _pin_by_hand(el, [("r001", "maize", "differs", "126"), ("r003", "maize", "differs", "820")])
    att = _att()
    assert not [e for e in att["entries"] if e["kind"] == "figure"]
    info = {(e["row"], e["col"]): e for e in att["for_information"]}
    assert info[("r001", "maize")]["for_agent"] and info[("r003", "maize")]["for_agent"]
    assert {(p["row"], p["col"]) for p in firstlook.places(el)} == {("r001", "maize"), ("r003", "maize")}
    R = Readers({"r001/maize": "120", "r003/maize": "820"})
    monkeypatch.setattr(firstlook, "crossread_available", lambda: R)
    assert run("first-look", "book/p1/t7") == 0
    st = el.state()
    assert st["first_looks"][("r001", "maize")]["verdict"] == "agree"
    assert not [i for i in st["issues"].values() if i.get("row") == "r001"]          # nothing raised where the readers agree
    assert "r001|maize" not in viewer._checked(el, st)                             # and no check against the print (R108)
    d = next(i for i in st["issues"].values() if i.get("row") == "r003" and i["open"])
    assert d["found_by"] == "check:pin" and d["first_look"]["verdict"] == "look" and d["first_look"]["read"]["vision model"] == "820"
    att = _att()
    info = {(e["row"], e["col"]): e for e in att["for_information"]}
    assert info[("r001", "maize")]["skip"] == "the readers on a close crop read the settled value" and not info[("r001", "maize")].get("for_agent")
    e = next(e for e in att["entries"] if e.get("row") == "r003" and e["kind"] == "doubt")
    assert e["for_agent"]                    # a check's doubt the agent has not decided: its eye first
    assert not firstlook.places(el)
    el.decide(d["id"], "820 or 320, the crop does not tell", "agent", use="320")
    e = next(e for e in _att()["entries"] if e.get("row") == "r003" and e["kind"] == "doubt")
    assert not e["for_agent"] and "820" in e["looked"]          # looked at and not settled: a person's, with what was tried
    el.correct("r001", "maize", "121", "agent", "test: another value", seen=None)
    assert firstlook.looked(el.state(), row="r001", col="maize") is None          # the look was of 120: it no longer holds


def test_a_check_pin_doubt_waits_for_the_first_look_and_the_readers_settle_it(library, monkeypatch, tmp_path):
    """p62 imp r032 c02 'Bois communs': 104.423 settled, two engines read 101.421 (check:pin), decided by the unit's agent and answered
    by Justin as printed. Decided by an agent with no first look, it waits for the agent, not for a person; hand-in names first-look;
    the readers reading the settled value on a close crop close it ('closes now', not 'as printed')."""
    el = _t7()
    i = el.issue("r003", "maize", "two engines read '310' where '320' is settled", "dig-a check", found_by="check:pin")
    el.decide(i["id"], "the crop does not tell 2 from 1", "agent", use="320")
    e = next(e for e in _att()["entries"] if e.get("id") == i["id"])
    assert e["for_agent"] and e["first"] == "disagreement" and e["waits_on"] == "agent"
    from test_progress import HARNESS
    H.path("book").write_text(HARNESS)
    assert run("harness", "next", "book") == 0
    problems = H.verify("book", H.state("book")[1]["u1"]["unit"], H.load("book"), fresh=True)
    assert any("dig-a first-look book/p1/t7" in p and i["id"] in p for p in problems)
    monkeypatch.setattr(firstlook, "crossread_available", lambda: Readers({"r003/maize": "320"}))
    r = firstlook.run(el, "agent")
    assert r["agree"] == 1
    iss = el.state()["issues"][i["id"]]
    assert not iss["open"] and iss["outcome"] == "closes now"
    problems = H.verify("book", H.state("book")[1]["u1"]["unit"], H.load("book"), fresh=True)
    assert not any("first-look" in p for p in problems)


def test_a_reader_disagreement_a_sum_closes_on_is_restored_from_evidence(library):
    """A doubt raised because another reading reads otherwise (disagreement:…) on a figure a sum of its table closes on as printed:
    the first look settles it with the sum (R82 claim, checked), nobody is asked."""
    el = _t7()
    i = el.issue("r002", "rice", "reading vlm-1 has '48' here", "agent", found_by="disagreement:vlm-1")
    assert firstlook.route(el.state(), el.state()["issues"][i["id"]]) == ("agent", "disagreement")
    r = firstlook.run(el, "agent", readers=False)
    assert r["sum"] == 1
    att = _att()
    assert f"doubt|book/p1/t7|{i['id']}" in [e["key"] for e in att["restored"]]
    assert not [e for e in att["entries"] if e.get("id") == i["id"]]


def _sum_gap_table(tmp_path, total="8.802", lines=("1.234", "2.111", "5.020"), name="t2"):
    """A table whose value column's total is off against its lines, its quantities closing (so dig-a's sum check relies on the kind
    of sum): by default off by 437, nothing one misread digit or one line explains (shaped like tabgencom p80 imp r038 cs_val)."""
    f = tmp_path / f"{name}.csv"
    f.write_text("label,qty,val,droits\n" + "".join(f"L{k},{q},{v},{d}\n" for k, (q, v, d) in enumerate(zip((12, 25, 7), lines, (40, 71, 13))))
                 + f"Total,44,{total},124\n")
    assert run("import", f"book/p1/{name}", str(f), "--method", "typed by hand") == 0
    assert run("role", f"book/p1/{name}/r004", "--as", "total") == 0
    assert run("check", f"book/p1/{name}") == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def test_a_sum_gap_nothing_explains_is_the_agents_to_look_at_and_note(library, tmp_path, monkeypatch):
    """Judge c948: first-look never writes "the print disagrees with itself" nor decides a sum gap. It puts the readers on the total
    and its lines and records what they read; the agent looks at the print and writes the R83 note itself (--seen), and only then is
    it the print's own, shown "In the print"; otherwise it decides, and a person sees it with what was tried."""
    el = _sum_gap_table(tmp_path)
    i = next(i for i in el.state()["issues"].values() if i["found_by"] == "check:sum")
    assert "nothing explains a difference of 437" in i["detail"]["said"]
    assert firstlook.route(el.state(), i) == ("agent", "sum gap")
    R = Readers({"r004/val": "8.802", "r001/val": "1.234", "r002/val": "2.111", "r003/val": "5.020"})
    monkeypatch.setattr(firstlook, "crossread_available", lambda: R)
    r = firstlook.run(el, "agent")
    assert r["look"] == 1 and set(R.asked) == {"r004/val", "r001/val", "r002/val", "r003/val"}
    st = el.state()
    i = st["issues"][i["id"]]
    assert not [n for n in st["notes"] if n.get("about") == "print"] and not i.get("decision")      # nothing noted, nothing decided
    assert "as the table holds them" in i["first_look"]["said"]
    assert firstlook.route(st, i) == ("agent", "sum gap seen")
    assert [p["kind"] for p in firstlook.places(el)] == ["sum gap seen"]
    assert firstlook.run(el, "agent")["eye"] == 1 and len(R.asked) == 4          # not read again
    with pytest.raises(lib.DigaError):
        firstlook.in_print(el, i["id"], "", "agent")                              # the note rests on a look at the print
    assert run("first-look", "book/p1/t2", "--in-print", i["id"], "--seen", "8.802 printed clearly; lines 1.234, 2.111, 5.020") == 0
    st = el.state()
    note = firstlook.noted(st, st["issues"][i["id"]])
    assert note and "8.802" in note["text"] and note["seen"].startswith("8.802")
    assert {(c["row"], c["col"]) for c in note["cites"]} == {("r001", "val"), ("r002", "val"), ("r003", "val")}
    assert firstlook.route(st, st["issues"][i["id"]]) == ("print", None)
    att = _att()
    assert not [e for e in att["entries"] if e.get("id") == i["id"]]                       # not To check
    assert [e for e in att["entries"] if e["kind"] == "pnote" and e["row"] == "r004"]         # "In the print"
    rev = {it["id"]: it for it in viewer.element_review(el)}
    assert rev[i["id"]]["in_print"] and rev[i["id"]]["weight"] == 0


@pytest.mark.parametrize("case,printed,stored,lines", [
    # the judge's counter-examples (c948): "nothing explains" sums that were misreads of the total, shaped as tables of the fixture
    ("censo-ejidal-mx-1935 p109/t01 r002/h", "632.130", "682.180", ("100.000", "200.130", "332.000")),
    ("mappas-brasil-1841-42 p11/recap r007/total", "39.084.297", "30.084.297", ("10.000.000", "20.084.297", "9.000.000")),
    ("mappas-brasil-1841-42 p212/mappa r012/valor_pais", "22.676", "22.070", ("10.000", "10.676", "2.000")),
    ("tabgencom-fr-1928-p1 p72 exp r028 cs_val", "5.828.083", "5.623.083", ("2.000.000", "3.000.000", "828.083")),
])
def test_a_misread_total_is_never_noted_as_the_prints_own_without_a_look(library, tmp_path, monkeypatch, case, printed, stored, lines):
    el = _sum_gap_table(tmp_path, total=stored, lines=lines, name="m1")
    monkeypatch.setattr(firstlook, "crossread_available", lambda: Readers({"r004/val": printed, **{f"r00{k + 1}/val": v for k, v in enumerate(lines)}}))
    firstlook.run(el, "agent")
    st = el.state()
    assert not [n for n in st["notes"] if n.get("about") == "print"], case
    sums = [i for i in st["issues"].values() if i["open"] and i.get("row") == "r004" and i.get("col") == "val"]
    assert sums, case
    for i in sums:
        assert firstlook.route(st, i)[0] != "print", case
        if firstlook.sum_gap(st, i):          # censo p109, mappas p212, tabgencom p72 (mappas p11's 0/9 is one of several explanations)
            assert f"read '{printed}'" in i["first_look"]["said"], case          # what the readers read is on the doubt
    for i in sums:
        el.decide(i["id"], "the total may be misread; the crop does not settle it", "agent")
    st = el.state()
    assert all(firstlook.route(st, st["issues"][i["id"]]) == ("person", None) for i in sums), case


def test_an_agents_own_doubt_still_reaches_a_person(library):
    """The agents' own doubts (p105 exp r011 cs_val '76?', 'reading crops 600-700 dpi: digit blurred'; p96 exp 'my look') were looked at
    by the agent: they stay a person's question, as before."""
    el = _t7()
    i = el.issue("r003", "maize", "last digit blurred at 600 dpi: 320 or 328", "agent", found_by="reading crops 600-700 dpi: digit blurred")
    el.decide(i["id"], "320 meanwhile", "agent", use="320")
    assert firstlook.route(el.state(), el.state()["issues"][i["id"]]) == ("person", None)
    e = next(e for e in _att()["entries"] if e.get("id") == i["id"])
    assert not e["for_agent"] and e["waits_on"] == "person"


def test_nothing_is_recorded_when_the_readers_cannot_be_asked(library, monkeypatch):
    el = _t7()
    _pin_by_hand(el, [("r003", "maize", "differs", "820")])
    monkeypatch.setattr(firstlook, "crossread_available", lambda: Readers({}))
    r = firstlook.run(el, "agent")
    assert r["unread"] == 1 and not el.state()["first_looks"] and not el.open_issues()
    assert firstlook.places(el)                         # it still waits


def test_a_sum_dig_a_could_not_try_is_no_sum_gap(library, tmp_path):
    """mappas-brasil-1841-42 p212/mappa r012/valor_pais (judge c948): an agent's sum doubt dig-a finds no sum for on the page (norel),
    decided, was a misread (22.070 for 22.676): nothing was tried, so it is no sum gap; it stays a person's question."""
    f = tmp_path / "t3.csv"
    f.write_text("label,val\nCacao,1.234\nCafe,2.111\nTotal,9.000\n")
    assert run("import", "book/p1/t3", str(f), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/t3"))
    i = el.issue("r003", "val", "lines on p1 and p2 add to 8.802, the total prints 9.000; gap not located", "agent", why=["sum-off"])
    assert run("explain-sums", "book", "--write") == 0
    el.decide(i["id"], "kept as printed; the gap is not located", "agent")
    i = el.state()["issues"][i["id"]]
    assert i["detail"]["norel"] and not firstlook.sum_gap(el.state(), i)
    assert firstlook.route(el.state(), i) == ("person", None)


def test_the_agent_records_what_it_finds_and_nothing_stops_it(library, tmp_path, monkeypatch):
    """censo-ejidal-mx-1935 p109/t01 r002/h: 682 180 stored, 632 130 printed (two digits, the same look-alike twice). dig-a does not
    guess it; the first look says the gap, its lines, what was tried and what the readers read; the agent fixes the misread with what
    it saw and the doubt closes; no note on the print is left."""
    el = _sum_gap_table(tmp_path, total="682.180", lines=("100.000", "200.130", "332.000"), name="m2")
    monkeypatch.setattr(firstlook, "crossread_available", lambda: Readers({"r004/val": "632.130", "r001/val": "100.000",
                                                                           "r002/val": "200.130", "r003/val": "332.000"}))
    firstlook.run(el, "agent")
    i = next(i for i in el.open_issues() if i.get("found_by") == "check:sum")
    said = i["first_look"]["said"]
    assert "prints 682.180" in said and "r001/val '100.000'" in said and "dig-a tried" in said and "read '632.130'" in said
    assert run("fix", "book/p1/m2/r004/val", "--to", "632.130", "--expect", "682.180", "--seen", "632.130: the 3s are open on the left",
               "--reason", "both 3s misread as 8") == 0
    assert run("check", "book/p1/m2") == 0
    st = el.state()
    assert not st["issues"][i["id"]]["open"] and not [n for n in st["notes"] if n.get("about") == "print"]


def test_boxrules_cells_clean_accepts_verified_diga_cell_reading_and_rejects_weak_or_labels(library):
    from diga import boxrules as B

    rec = {
        "ref": "book/p1/t7",
        "kind": "table",
        "pitch": 12.0,
        "rows": {
            "r001": {"label": "France", "c01": "660,004", "c02": "12,340"},
            "r002": {"label": "Spain", "c01": "660,004", "c02": "12,340"},
            "r003": {"label": "Italy", "c01": "660,004", "c02": "12,340"},
            "r004": {"label": "Peru", "c01": "660,004", "c02": "12,340"},
            "r005": {"label": "Chile", "c01": "660,004", "c02": "12,340"},
            "r006": {"label": "Brazil", "c01": "660,004", "c02": "12,340"},
        },
        "cells": {
            "r001/c01": {"row": "r001", "col": "c01", "box": [200, 100, 260, 114], "how": "reading", "status": "traced",
                         "engines": ["diga-vlm", "diga-cell"], "conf": 0.92},
            "r001/c02": {"row": "r001", "col": "c02", "poly": [[270, 100], [330, 100], [330, 114], [270, 114]],
                         "how": "reading", "status": "traced", "engines": ["diga-vlm", "diga-cell"], "conf": 0.92},
            "r001/label": {"row": "r001", "col": "label", "box": [50, 100, 150, 114], "how": "reading", "status": "traced",
                           "engines": ["diga-vlm", "diga-cell"], "conf": 0.98},
            "r002/c01": {"row": "r002", "col": "c01", "box": [200, 120, 260, 134], "how": "reading", "status": "traced",
                         "engines": ["diga-vlm", "diga-cell"], "conf": 0.80},
            "r003/c01": {"row": "r003", "col": "c01", "box": [200, 140, 260, 154], "how": "reading", "status": "traced",
                         "engines": ["diga-vlm"], "conf": 0.96},
            "r004/c01": {"row": "r004", "col": "c01", "box": [200, 160, 260, 174], "how": "reading", "status": "near",
                         "engines": ["diga-cell"], "conf": 0.96},
            "r005/c01": {"row": "r005", "col": "c01", "box": [], "how": "reading", "status": "traced",
                         "engines": ["diga-vlm", "diga-cell"], "conf": 0.96},
            "r006/c01": {"row": "r006", "col": "c01", "poly": [[0, 0], [0, 0], [0, 0]], "how": "reading", "status": "traced",
                         "engines": ["diga-vlm", "diga-cell"], "conf": 0.96},
            "r006/c02": {"row": "r006", "col": "c02", "box": [270, 180, 330, 194], "how": "reading", "status": "traced",
                         "verified_by": "vlm_only", "engines": ["diga-vlm", "diga-cell"], "conf": 0.96},
        },
    }
    cx = B.Cells.of(rec)
    assert cx.clean("r001", "c01") is True
    assert cx.clean("r001", "c02") is True
    assert B.same_word_elsewhere(cx, "r001", "c02") is None
    assert cx.clean("r001", "label") is False     # label cells stay subject to geometric checks
    assert cx.clean("r002", "c01") is False       # conf=0.80 < 0.90
    assert cx.clean("r003", "c01") is False       # vlm_only (no diga-cell)
    assert cx.clean("r004", "c01") is False       # disputed (status != traced)
    assert cx.clean("r005", "c01") is False       # empty box/poly
    assert cx.clean("r006", "c01") is False       # degenerate zero-area poly
    assert cx.clean("r006", "c02") is False       # explicit vlm_only marker


def test_shortcircuit_diga_suite_calibrated_lookalike_handling(library, monkeypatch):
    from diga import crossread, numfmt, pin

    el = Element(lib.Ref.parse("book/p1/lk1"))
    cols = [{"id": "pays", "name": "PAYS"}, {"id": "val", "name": "VAL"}]
    rows = [{"id": "r001", "cells": {"pays": "France", "val": "660,004"}}]
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "boxes_reliable": True,
            "verified_by": {"r001/val": "both_families_agree"},
            "confidence": {"r001/val": 0.96},
        },
        "tester",
    )
    st = el.state()
    fmt = numfmt.of("book", el.ref)
    monkeypatch.setattr(crossread, "lookalikes", lambda slug: {"6": [("0", 30)], "0": [("6", 25)]})

    def _check(vb, conf, sc_cell, ocr_tok):
        ev = pin.reading_evidence(el, st)
        ev["verified_by"][("r001", "val")] = vb
        ev["confidence"][("r001", "val")] = conf
        p = {"kind": "figure", "row": "r001", "col": "val", "issue": None, "value": "660,004", "ocr": ocr_tok}
        cache = {"side_cells": {("r001", "val"): sc_cell} if sc_cell else {}}
        return firstlook._can_shortcircuit_diga_suite(el, st, fmt, ev, p, None, "660,004", cache)

    # both_families_agree + conf >= 0.95 + ocr_noise or canonically agreeing OCR -> short-circuits
    assert _check("both_families_agree", 0.96, {"row": "r001", "col": "val", "status": "ocr_noise", "token": "|660,004|"}, "|660,004|") is True
    assert _check("both_families_agree", 0.96, {"row": "r001", "col": "val", "status": "differs", "token": "660,004."}, "660,004.") is True

    # Conflicting digit from OCR (600,004 vs 660,004) -> STILL routes to eyes/verification
    assert _check("both_families_agree", 0.96, {"row": "r001", "col": "val", "status": "differs", "token": "600,004"}, "600,004") is False
    # Conflicting close-crop OCR even when page token was ocr_noise -> STILL rejected
    assert _check(
        "both_families_agree",
        0.96,
        {"row": "r001", "col": "val", "status": "ocr_noise", "token": "||", "crop": {"dpi": 300, "paddle": "600,004"}},
        "||",
    ) is False
    # Low confidence (0.90 < 0.95) -> STILL rejected
    assert _check("both_families_agree", 0.90, {"row": "r001", "col": "val", "status": "ocr_noise", "token": "||"}, "||") is False
    # Non-both_families_agree labels (zoom_confirmed_vlm, zoom_confirmed_cell) -> STILL rejected
    assert _check("zoom_confirmed_vlm", 0.98, {"row": "r001", "col": "val", "status": "ocr_noise", "token": "||"}, "||") is False
    assert _check("zoom_confirmed_cell", 0.98, {"row": "r001", "col": "val", "status": "ocr_noise", "token": "||"}, "||") is False

    # Open non-check:pin doubt on the same cell -> STILL rejected even at high confidence with ocr_noise
    el.issue("r001", "val", "other reading gave 600,004", "tester", found_by="disagreement:vlm-1")
    st_doubted = el.state()
    ev_d = pin.reading_evidence(el, st_doubted)
    p_d = {"kind": "figure", "row": "r001", "col": "val", "issue": None, "value": "660,004", "ocr": "||"}
    assert firstlook._can_shortcircuit_diga_suite(
        el, st_doubted, fmt, ev_d, p_d, None, "660,004",
        {"side_cells": {("r001", "val"): {"row": "r001", "col": "val", "status": "ocr_noise", "token": "||"}}},
    ) is False


def test_crossread_local_fast_path_and_explicit_custom_reader_errors(tmp_path, monkeypatch):
    import json
    import sys
    import types
    import urllib.request
    from diga import crossread, readers
    from diga.models import diga_bridge

    class FakePix:
        def __init__(self, w=200, h=300):
            self.width, self.height = w, h
            # Left half (crop 1: x=100..200 pm -> 20..40 px) dark; right half (crop 2: x=300..400 pm -> 60..80 px) light
            row = bytes([40] * 50 + [230] * (w - 50))
            self.samples = row * h

    class FakePage:
        rect = types.SimpleNamespace(x0=0.0, y0=0.0, width=500.0, height=720.0)

        def get_pixmap(self, dpi=300, clip=None, colorspace=None):
            return FakePix()

    class FakeDoc:
        def __getitem__(self, idx):
            return FakePage()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def close(self):
            pass

    el = types.SimpleNamespace(ref=lib.Ref("book", 1, "t1"))
    chunk = [
        {"el": el, "crop": [100, 100, 200, 140], "frame": [110, 110, 190, 130]},
        {"el": el, "crop": [300, 100, 400, 140], "frame": [310, 110, 390, 130]},
    ]

    cloud_calls = []
    monkeypatch.setitem(sys.modules, "pymupdf", types.SimpleNamespace(open=lambda p: FakeDoc(), csGRAY="GRAY", Rect=pymupdf.Rect))
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / f"{slug}.pdf")
    monkeypatch.setattr(
        readers,
        "_ask_many",
        lambda imgs, prompt, max_tok: (
            cloud_calls.append("many"),
            (
                {"1": {"text": "cloud1", "sure": 1.0}, "2": {"text": "cloud2", "sure": 1.0}},
                {"model": "cloud-m", "family": "vlm", "usage": {"input_tokens": 10, "output_tokens": 10}},
            ),
        )[1],
    )
    monkeypatch.setattr(
        readers,
        "_ask",
        lambda img, prompt, max_tok: (
            cloud_calls.append("one"),
            ({"text": "cloud1", "sure": 1.0}, {"model": "cloud-m", "family": "vlm", "usage": {}}),
        )[1],
    )

    # Explicit custom reader with describe=True raises DigaError instead of silently falling back to cloud CSIC
    with pytest.raises(lib.DigaError, match="describe=True"):
        crossread.ask_vlm_batch(chunk, provider="diga-suite:4bit", describe=True)
    with pytest.raises(lib.DigaError, match="describe=True"):
        crossread.ask_vlm("book", 1, [100, 100, 200, 140], None, provider="diga-suite:4bit", describe=True)
    with pytest.raises(lib.DigaError, match="describe=True"):
        crossread.crossread([(el, "r001", "c01")], provider="diga-suite:4bit", describe=True)
    with pytest.raises(lib.DigaError, match="vision-model provider"):
        crossread.region("book", 1, [100, 100, 200, 140], provider="diga-suite:4bit", ocr=False)
    assert cloud_calls == []

    # Explicit custom reader with describe=False when server is down raises DigaError (no silent cloud fallback)
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: False)
    with pytest.raises(lib.DigaError, match="llama-server"):
        crossread.ask_vlm_batch(chunk, provider="diga-suite:4bit", describe=False)
    assert cloud_calls == []

    # Local fast path when provider=None, describe=False, default_reader=diga-suite:4bit, and llama-server is live
    class FakeResp:
        def __init__(self, obj):
            self._data = json.dumps(obj).encode("utf-8")

        def read(self):
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    import base64
    import io
    from PIL import Image

    def fake_urlopen(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/props"):
            return FakeResp({"modalities": {"vision": True}, "media_marker": "<__media__>"})
        assert url.endswith("/completion")
        body = json.loads(req.data.decode("utf-8"))
        assert body["cache_prompt"] is False
        img = Image.open(io.BytesIO(base64.b64decode(body["prompt"]["multimodal_data"][0]))).convert("L")
        raw_px = img.tobytes()
        mean = sum(raw_px) / max(1, len(raw_px))
        txt = "660,004" if mean < 128 else "12?4"
        return FakeResp({"content": txt, "tokens_evaluated": 20, "tokens_predicted": 4})

    monkeypatch.setenv("DIGA_VLM_SERVER", "http://127.0.0.1:18795")
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: True)
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    got = crossread.ask_vlm_batch(chunk, provider=None, describe=False)
    assert cloud_calls == []
    assert [g["text"] for g in got] == ["660,004", "12?4"]
    assert [g["sure"] for g in got] == [True, False]
    assert all(g["family"] == "diga-vlm" and g["cost"] == 0.0 for g in got)

    one = crossread.ask_vlm("book", 1, [100, 100, 200, 140], None, provider=None, describe=False)
    assert cloud_calls == []
    assert one["family"] == "diga-vlm" and one["cost"] == 0.0 and one["text"] in ("660,004", "12?4")

    # Clean fallback to cloud when provider=None and llama-server is unavailable
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: False)
    fb_down = crossread.ask_vlm_batch(chunk, provider=None, describe=False)
    assert cloud_calls == ["many"]
    assert [g["text"] for g in fb_down] == ["cloud1", "cloud2"]
    fb_one = crossread.ask_vlm("book", 1, [100, 100, 200, 140], None, provider=None, describe=False)
    assert cloud_calls == ["many", "one"]
    assert fb_one["text"] == "cloud1"

    # Clean fallback to cloud when provider=None and local fast path fails
    cloud_calls.clear()
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda timeout=0.5: True)
    monkeypatch.setattr(crossread, "ask_local_batch", lambda ch, provider=None: (_ for _ in ()).throw(OSError("server down")))
    fb = crossread.ask_vlm_batch(chunk, provider=None, describe=False)
    assert cloud_calls == ["many"]
    assert [g["text"] for g in fb] == ["cloud1", "cloud2"]


@pytest.mark.parametrize(
    "default_reader,provider,expect_describe_false",
    [
        ("diga-suite:4bit", None, True),
        ("diga-vlm:4bit", None, True),
        ("vlm", None, False),
        ("vlm", "diga-suite:4bit", True),
        ("vlm", "diga-vlm:4bit", True),
        ("diga-suite:4bit", "vlm", False),
        ("diga-suite:4bit", "vlm:gemini", False),
    ],
)
def test_run_many_passes_describe_false_only_for_custom_readers(
    library, monkeypatch, default_reader, provider, expect_describe_false
):
    from diga import readers

    el = _t7()
    _pin_by_hand(el, [("r001", "maize", "differs", "126")])
    unset = object()
    calls: list[tuple[list[tuple[str, str, str]], str | None, object]] = []

    class SpyCrossread:
        def crossread(self, cells, provider=None, describe=unset):
            calls.append(([(str(e.ref), r, c) for e, r, c in cells], provider, describe))
            return [
                {
                    "el": e,
                    "row": r,
                    "col": c,
                    "vlm": {"text": "120"},
                    "ocr": {"paddle": "120"},
                    "verdict": "agree",
                    "why": "",
                }
                for e, r, c in cells
            ]

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": default_reader)
    monkeypatch.setattr(firstlook, "crossread_available", lambda: SpyCrossread())

    out = firstlook.run_many([el], "agent", provider=provider)
    assert len(calls) == 1
    got_cells, got_provider, got_describe = calls[0]
    assert got_cells == [("book/p1/t7", "r001", "maize")]
    assert got_provider == provider
    if expect_describe_false:
        assert got_describe is False
    else:
        assert got_describe is unset
    assert out["book/p1/t7"]["agree"] == 1
    assert el.state()["first_looks"][("r001", "maize")]["verdict"] == "agree"


@pytest.mark.parametrize(
    "default_reader,provider",
    [
        ("diga-suite:4bit", None),
        ("vlm", "diga-vlm:4bit"),
    ],
)
def test_run_many_handles_legacy_crossread_signature_without_describe(
    library, monkeypatch, default_reader, provider
):
    from diga import readers

    el = _t7()
    _pin_by_hand(el, [("r001", "maize", "differs", "126")])
    calls: list[tuple[list[tuple[str, str, str]], str | None]] = []

    class LegacyCrossread:
        def crossread(self, cells, provider=None):
            calls.append(([(str(e.ref), r, c) for e, r, c in cells], provider))
            return [
                {
                    "row": r,
                    "col": c,
                    "vlm": {"text": "120"},
                    "ocr": {"paddle": "120"},
                    "verdict": "agree",
                    "why": "",
                }
                for _, r, c in cells
            ]

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": default_reader)
    monkeypatch.setattr(firstlook, "crossread_available", lambda: LegacyCrossread())

    out = firstlook.run_many([el], "agent", provider=provider)
    assert calls == [([("book/p1/t7", "r001", "maize")], provider)]
    assert out["book/p1/t7"]["agree"] == 1
    assert el.state()["first_looks"][("r001", "maize")]["verdict"] == "agree"
