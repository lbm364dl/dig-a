"""R116: two readers on bands settle a figure only where they agree AND its line is confirmed on the page. Real cases where both
readers put figures on the wrong line, or misread a total alike (tests/data/agree: the trial's band readings of 2026-11-20, reader
A the CSIC vision model, B PaddleOCR-VL 1.6, strips of 12 lines with the header, stitched by bands.stitch; the rough layer's words
in the table's region)."""
import json
from pathlib import Path

import pytest

from diga import agree, bands, numfmt

DATA = Path(__file__).parent / "data" / "agree"


def case(name):
    d = json.loads((DATA / f"{name}.json").read_text())
    for w in d["words"]:
        w["line"] = tuple(w["line"]) if isinstance(w["line"], list) else w["line"]
    fmt = numfmt.Format(**{k: tuple(v) if isinstance(v, list) else v for k, v in d["fmt"].items()})
    return d, fmt


def cells_of(got, rd, label):
    rows = [r["id"] for r in rd["rows"] if label in " ".join(str(v) for v in r["cells"].values())]
    return {(r, c): v for (r, c), v in got["cells"].items() if r in rows}


def test_iia_p236_both_readers_slip_on_a_curved_page():
    # pdf 236 is curved: strip 3 (below its cut) gave each line the figures of the line below; both readers did the same, so they
    # agree on Sésame = 12.909 (printed for Canne à sucre). Agreement alone settles it; the seam shows the slip, so it is not settled.
    d, fmt = case("iia-1938-39_p236_t45-crops")
    plain = agree.compare(d["A"], d["B"], d["words"], fmt, d["box"], 2, sums=False, lines=False)
    got = agree.compare(d["A"], d["B"], d["words"], fmt, d["box"], 2)
    sesame = cells_of(got, d["A"], "Sésame")
    assert any(v["a"] == "12.909" for v in sesame.values())
    assert all(plain["cells"][k]["state"] == "settled" for k in sesame)
    assert all(v["state"] == "unplaced" and "seam" in v["why"] for v in sesame.values())
    assert any(s.get("slips") for s in d["A"]["method"]["bands"]["seams"])
    # the line under it, read whole in strip 4 and on its label's line, stays settled
    assert any(v["state"] == "settled" for v in cells_of(got, d["A"], "non en production").values())


def test_mappas_p16_a_strip_slipped_in_both_readers():
    # Mappas 1841 pdf 16: strip 2 gave França the figures of Hespanha, and so on down the strip, in both readers (Estados Unidos
    # = 89 / 14.958, printed a line lower). Its top seam shows it (França named alike in strips 1 and 2 with other figures, which
    # strip 1 gave Hespanha): the strip's figures are not settled.
    d, fmt = case("mappas-brasil-1841-42_p16_mappa")
    plain = agree.compare(d["A"], d["B"], d["words"], fmt, d["box"], 2, sums=False, lines=False)
    got = agree.compare(d["A"], d["B"], d["words"], fmt, d["box"], 2)
    eu = {k: v for k, v in cells_of(got, d["A"], "Estados Unidos").items() if v["a"] == "14.958"}
    assert eu and all(plain["cells"][k]["state"] == "settled" for k in eu)
    assert all(v["state"] == "unplaced" for v in eu.values())


def test_censo_p203_both_readers_misread_a_total_the_sum_catches_it():
    # Censo ejidal 1935 pdf 203: both readers read the italic 9 of ZONA PACÍFICO NORTE's 3 948 037 as 0; the lines below add to
    # 3 948 037 (54 135 + 1 631 740 + 569 335 + 1 692 827), so the total is not settled, nor are the lines of that sum
    d, fmt = case("censo-ejidal-mx-1935_p203_t01")
    got = agree.compare(d["A"], d["B"], d["words"], fmt, d["box"], 2)
    zona = cells_of(got, d["A"], "PACÍFICO NORTE")
    [(k, total)] = [(k, v) for k, v in zona.items() if agree.norm(v["a"]) == "3048037"]
    assert total["state"] == "sum" and "3948037" in total["why"]


def test_a_separator_or_a_sign_that_differs_is_a_difference():
    assert agree.norm("1 234") == agree.norm("1 234") == "1234"
    assert agree.norm("*3 048 037*") == "3048037"
    assert agree.norm("—") == agree.norm("-") == "-"
    assert agree.norm("1.234") != agree.norm("1,234")
    assert agree.norm("(12)") != agree.norm("12")


def _rd(rows, ncols=3):
    names = ["label", "a", "b", "c"][:ncols]
    cols = [{"id": n, "name": n} for n in names]
    return {"columns": cols, "rows": [{"id": f"r{i + 1:03d}", "cells": dict(zip(names, r))} for i, r in enumerate(rows)]}


def test_second_reader_columns_and_lines_are_paired_by_their_figures():
    a = _rd([("Alpha", "12", "340"), ("Beta", "15", "355"), ("Gamma", "17", "360")])
    # the second reader split off an empty column and misread one label: its columns and lines still pair by the figures
    b = _rd([("Aipha", "", "12", "340"), ("Bcta", "", "15", "355"), ("Gamma", "", "17", "366")], ncols=4)
    assert agree.pair_columns(a, b) == {"label": "label", "a": "b", "b": "c"}
    got = agree.compare(a, b, None, None, None, 2, sums=False, lines=False)
    assert got["count"] == {"settled": 5, "differ": 1}
    assert got["cells"][("r003", "b")]["state"] == "differ"
    # with no page to confirm the lines, nothing is settled
    got = agree.compare(a, b, [], None, None, 2, sums=False)
    assert "settled" not in got["count"]


def test_stitch_says_where_each_row_came_from_and_finds_a_slip_at_the_seam():
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}]

    def strip(rows):
        return cols, [{"id": f"r{i + 1:03d}", "cells": {"label": l, "a": x, "b": y}} for i, (l, x, y) in enumerate(rows)]
    s1 = strip([("Coton", "13.382", "16.026"), ("Ricin", "15.095", "13.787"), ("Sésame", "16.812", "15.486")])
    s2 = strip([("Ricin", "16.812", "15.486"), ("Sésame", "12.909", "14.447"), ("Canne", "131.309", "150.181")])
    rf = []
    _c, rows, seams = bands.stitch([s1, s2], overlap=2, rows_from=rf)
    assert len(rf) == len(rows) and rf[0] == [1, 0] and rf[-1][0] == 2
    assert seams[0]["slips"] >= 1
    # a reader whose labels do not pair lines (labels=False) is not judged by them
    _c, _r, seams = bands.stitch([s1, s2], overlap=2, labels=False)
    assert seams[0]["slips"] == 0
    # a seam that agrees has none
    s3 = strip([("Ricin", "15.095", "13.787"), ("Sésame", "16.812", "15.486"), ("Canne", "12.909", "14.447")])
    _c, _r, seams = bands.stitch([s1, s3], overlap=2)
    assert seams[0]["slips"] == 0


def test_a_line_is_named_by_its_own_label_not_its_group():
    # Mappas 1841 pdf 16: strip 2 wrote 'Rio de Janeiro…' (printed once against a brace) in a cell before each line, strip 1 left
    # it blank: the lines are named by their own label; a group cell or a prefix every line repeats is not the line's
    cols = [{"id": "g", "name": "g"}, {"id": "l", "name": "l"}, {"id": "a", "name": "a"}]
    rows = [{"id": "x", "cells": {"g": g, "l": l, "a": "1"}} for g, l in
            [("", "França"), ("", "Hespanha"), ("Rio de Janeiro.....", "Hespanha"), ("Rio de Janeiro.....", "Portugal")]]
    assert bands.own_labels(cols, rows) == ["franca", "hespanha", "hespanha", "portugal"]
    one = [{"id": "x", "cells": {"g": f"2.ª Mancha y Extremadura {l}", "l": "", "a": "1"}} for l in ("Albacete", "Cáceres", "Badajoz")]
    assert bands.own_labels(cols, one) == ["albacete", "caceres", "badajoz"]
    # no suffix rule (judge c3da: Wheat and Buckwheat, India and French India, Total and World total)
    assert not bands._labels_alike("wheat", "buckwheat") and not bands._labels_alike("india", "frenchindia")


def test_exact_copy_strips_give_no_slip():
    # strips cut from a stored table, sharing 2 lines, cannot slip: every slip found is false. These tables gave false slips
    # under earlier rules (group names joined into the label, a TOTAL printed again a few lines off, lines of zeros, a prefix
    # taken off one strip and not the other); over the whole library (7,968 seams) the count is now 0 (judge c3da: 517)
    d = json.loads((DATA / "exact_copies.json").read_text())
    for ref, t in d["tables"].items():
        rows = t["rows"]
        strips, i = [], 0
        while i < len(rows):
            strips.append((t["columns"], rows[i:i + 12]))
            if i + 12 >= len(rows):
                break
            i += 10
        _c, out, seams = bands.stitch(strips, 2)
        assert [s.get("slips", 0) for s in seams] == [0] * len(seams), ref


def test_the_slips_of_real_strips_are_found_when_stitched():
    # reader A's own strips of the trial, stitched now (not the seams stored with the readings): Mappas pdf 16 strip 2 gave França
    # Hespanha's figures; IIA pdf 236 (curved) strip 2 gave Soja the figures strip 1 gave Légumineuses, strip 3 Coton Ricin's
    d = json.loads((DATA / "slipped_strips.json").read_text())
    for tid in ("mappas-brasil-1841-42_p16_mappa", "iia-1938-39_p236_t45-crops"):
        t = d["tables"][tid]
        _c, _r, seams = bands.stitch([(t["columns"], s) for s in t["strips"]], 2)
        assert seams[0]["strip"] == 2 and seams[0]["slips"] >= 1, (tid, seams)
        assert sum(1 for s in seams if s.get("slips")) >= 1


@pytest.fixture
def book(tmp_path, monkeypatch):
    import pymupdf
    from diga import cli, lib
    from diga.element import Element
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    pg = doc.new_page()
    for i, (l, x, y) in enumerate(ROWS):
        pg.insert_text((72, 120 + 20 * i), l)
        pg.insert_text((300, 120 + 20 * i), x)
        pg.insert_text((400, 120 + 20 * i), y)
    pdfp = tmp_path / "book.pdf"
    doc.save(pdfp)
    assert cli.main(["add", str(pdfp), "--slug", "book", "--from", "made for the test"]) == 0
    csv = tmp_path / "t.csv"
    csv.write_text("label,a,b\n" + "\n".join(",".join(r) for r in ROWS) + "\n")
    assert cli.main(["import", "book/p1/t1", str(csv), "--method", "typed for the test"]) == 0
    return Element(lib.Ref.parse("book/p1/t1"))


ROWS = [(n, str(100 + 7 * i), str(500 + 11 * i)) for i, n in enumerate(
    ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea", "Jaffna", "Kandy", "Lombok"])]


def test_reread_with_a_second_reader_keeps_both_and_reports(book, capsys, monkeypatch):
    from diga import cli, readers
    from diga.element import table
    calls = []

    def strip_reader(reader, slug, page, kind, box, hint=None, rotate=0, head=None, **kw):
        calls.append(reader)
        lines = [r for i, r in enumerate(ROWS) if box[1] <= (120 + 20 * i - 4) / 842 * 1000 <= box[3]]
        if reader == "paddle-vl":      # the second reader misreads one figure
            lines = [(l, "999" if l == "Hobart" else x, y) for l, x, y in lines]
        cols, rows = table(["label", "a", "b"], [list(t) for t in lines])
        return cols, rows, {"reader": reader, "model": reader, "usage": {"input_tokens": 1, "output_tokens": 1}}, None
    monkeypatch.setattr(readers, "read", strip_reader)
    monkeypatch.setattr(readers, "configured", lambda: {"paddle-vl": {"family": "paddle", "compare_figures_only": True},
                                                        "teleocr": {"family": "qwen"}})
    monkeypatch.setattr(readers, "family", lambda cfg: "qwen")
    monkeypatch.setattr(readers, "provider_cfg", lambda spec=None: ("csic", {"model": "Qwen/x", "family": "qwen"}))
    assert cli.main(["reread", "book/p1/t1", "--bands", "5", "--overlap", "2", "--second", "paddle-vl", "--box", "0", "100", "1000", "460"]) == 0
    out = capsys.readouterr().out
    assert "paddle-vl" in calls and "vlm" in calls
    assert "agreed on" in out and "DIFFER" in out and "Hobart" not in out.split("DIFFER")[0][-5:]
    # the same family twice is refused
    assert cli.main(["reread", "book/p1/t1", "--bands", "5", "--second", "teleocr", "--box", "0", "100", "1000", "460"]) == 1
    assert "same family" in capsys.readouterr().err
    # dig-a agree on the two kept readings
    rids = [e["reading"] for e in book.events() if e["event"] == "reading"][-2:]
    second, first = rids                    # the second reader's reading is kept first
    assert cli.main(["agree", "book/p1/t1", first, second, "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    differ = [c for c in got["cells"] if c["state"] == "differ"]
    assert [(c["a"], c["b"]) for c in differ] == [("149", "999")]
    assert got["count"]["settled"] >= 20          # the page confirms the other lines (its text layer)
