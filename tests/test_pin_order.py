import pytest
"""PIN_CODE 5: a cell's box prints the figure as settled, on its own row's line (Crockett 1896 pdf 200, element logs, r012/p_p).

The fixture is the real case: the settled rows r001-r022 of the log table and the page's word boxes above y 380 permille
(tests/data/crockett_p200_pp.json). The cell r012/p_p '1 4.1 4.0 3.9' was boxed on a lone '39' of the heading line '41 40 39'
printed above it (status differs, then OCR noise, the box kept on that word)."""
import json
from pathlib import Path

from diga import pin
from diga.element import label_of

DATA = Path(__file__).parent / "data" / "crockett_p200_pp.json"



@pytest.fixture(autouse=True)
def _order_rules_on():
    """These test the per-book option "pin_order" (source.json): on here, off for every book that has not asked for it."""
    pin._ORDER["on"] = True
    yield
    pin._ORDER["on"] = False

def crockett():
    d = json.loads(DATA.read_text(encoding="utf-8"))
    rows = [(rid, label_of(d["columns"], cells), dict(cells)) for rid, cells in d["rows"]]
    return d, rows


def cell(res, row, col):
    return next(c for c in res["cells"] if c["row"] == row and c["col"] == col)


def test_crockett_r012_pp_never_on_the_heading_39():
    d, rows = crockett()
    res = pin.trace(d["columns"], rows, d["words"])
    c = cell(res, "r012", "p_p")
    heading = cell(res, "r011", "p_p")           # '41 40 39': its printed line
    # the words of the heading line '41 40 39' (y about 216-227 permille, right of the main table)
    head_words = [t for t in d["words"] if t["box"][0] > 800 and 214 <= (t["box"][1] + t["box"][3]) / 2 <= 228]
    assert head_words, "the fixture holds the heading line"
    if c["status"] in ("traced", "near", "wider", "differs", "ocr_noise"):
        # boxed on a word: it must print every figure of the value, never a part, and not lie on the heading's line
        assert pin.dg(c.get("token")) in (pin.dg("1 4.1 4.0 3.9"), pin.dg("4.1 4.0 3.9"))
        cy = (c["box"][1] + c["box"][3]) / 2
        assert not any(t["box"][1] <= cy <= t["box"][3] for t in head_words)
    else:
        assert c["status"] == "no_token" and c.get("how") == "grid" and c.get("unplaced"), c
    assert "39" != (c.get("token") or "").strip(".")
    # and no two cells of the P.P. column share a printed line
    assert not [f for f in pin.band_faults(res["cells"], {(r, k): v for r, _, cs in rows for k, v in cs.items()}, res["pitch"], res["skew"])
                if f["col"] == "p_p"]
    assert heading["status"] in ("traced", "near", "no_token")


def test_crockett_pp_boxes_print_whole_values():
    """Every boxed P.P. cell is on a line that prints all of its figures (a lost index digit at most)."""
    d, rows = crockett()
    res = pin.trace(d["columns"], rows, d["words"])
    vals = {r: cs["p_p"] for r, _, cs in rows}
    boxed = [c for c in res["cells"] if c["col"] == "p_p" and c.get("how") == "token"]
    assert len(boxed) >= 8
    for c in boxed:
        v = vals[c["row"]]
        assert pin.dg(c["token"]) == pin.dg(v) or pin.lev1(pin.dg(c["token"]), pin.dg(v)), (c["row"], v, c["token"])


def test_figures_and_format():
    assert pin.figures_of("1 4.1 4.0 3.9") == ["1", "4.1", "4.0", "3.9"]
    assert pin.figures_of("44 43 42") == ["44", "43", "42"]
    for one in ("1 446", "12 345 678", "3.9", "95 (39)", "+107 252", "*030"):
        assert len(pin.figures_of(one)) == 1, one
    assert pin.point_of("3.9") == 1 and pin.point_of("39") is None and not pin.format_agrees("3.9", ".39")
    assert pin.point_of("M.1939") is None
    assert pin.point_of("22.889") is None and pin.format_agrees("22.889", "22,889")
    assert not pin.format_agrees("3.9", "39") and pin.format_agrees("3,9", "3.9")


def _grid(words, rows):
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}, {"id": "c", "name": "c"}]
    return cols, [(r, cs["label"], cs) for r, cs in rows]


def _row_words(i, vals, y0=200.0, step=20.0, xs=(300.0, 420.0, 540.0)):
    y = y0 + step * i
    out = [{"text": f"Line{i}", "box": [100.0, y - 4, 160.0, y + 4], "conf": 0.98, "engines": ["rapid"]}]
    for x, v in zip(xs, vals):
        if v is not None:
            out.append({"text": v, "box": [x, y - 4, x + 7 * len(v), y + 4], "conf": 0.98, "engines": ["rapid"]})
    return out


def test_point_dropped_is_weak_and_never_preferred():
    """'3.9' settled: a word '39' is a near match at most; a word that prints '3.9' wins over it."""
    vals = [("12.5", "4.1", "7.2"), ("13.0", "3.9", "7.7"), ("14.5", "5.0", "8.1"), ("15.0", "6.2", "8.8")]
    rows = [(f"r{i + 1:03d}", {"label": f"Line{i}", "a": a, "b": b, "c": c}) for i, (a, b, c) in enumerate(vals)]
    words = [w for i, v in enumerate(vals) for w in _row_words(i, (v[0], "39" if i == 1 else v[1], v[2]))]
    cols, rws = _grid(words, rows)
    res = pin.trace(cols, rws, words)
    c = cell(res, "r002", "b")
    assert c["status"] == "near" and c.get("format") == "point"
    words.append({"text": "3.9", "box": [425.0, 216.0, 446.0, 224.0], "conf": 0.9, "engines": ["paddle"]})
    res = pin.trace(cols, rws, words)
    c = cell(res, "r002", "b")
    assert c["status"] == "traced" and c["token"] == "3.9"


def test_rows_keep_their_order_down_a_column():
    """A column whose words slid a line down: each cell boxed on the next row's word is taken off it, with the reason."""
    vals = [("10", "4", "30"), ("11", "1", "31"), ("12", "1", "32"), ("13", "6", "33"), ("14", "5", "34")]
    rows = [(f"r{i + 1:03d}", {"label": f"Line{i}", "a": a, "b": b, "c": c}) for i, (a, b, c) in enumerate(vals)]
    words = []
    for i, (a, b, c) in enumerate(vals):
        words += _row_words(i, (a, None, c))
    # column b: one '1' word only, half-way between the lines of r002 and r003 (the other '1' lost by the OCR): it is in both rows'
    # slots, and the old matcher gave it to r002 (traced) and to r003 too (differs, the same box)
    for y, v in ((200.0, "4"), (230.0, "1"), (260.0, "6"), (280.0, "5")):
        words.append({"text": v, "box": [420.0, y - 4, 427.0, y + 4], "conf": 0.98, "engines": ["rapid"]})
    cols, rws = _grid(words, rows)
    res = pin.trace(cols, rws, words)
    boxed = [c for c in res["cells"] if c["col"] == "b" and c.get("how") == "token"]
    ys = [(c["row"], (c["box"][1] + c["box"][3]) / 2) for c in boxed]
    assert [y for _, y in ys] == sorted(set(y for _, y in ys)), ys        # strictly down the page, one cell a line
    assert not pin.band_faults(res["cells"], {(r, k): v for r, _, cs in rws for k, v in cs.items()}, res["pitch"], res["skew"])


def test_keep_order_unplaces_two_cells_on_one_line():
    cells = [{"row": "r001", "col": "a", "status": "traced", "how": "token", "box": [100, 100, 110, 108], "token": "5"},
             {"row": "r002", "col": "a", "status": "near", "how": "token", "box": [100, 100, 110, 108], "token": "5"},
             {"row": "r001", "col": "b", "status": "traced", "how": "token", "box": [200, 100, 210, 108], "token": "7"},
             {"row": "r002", "col": "b", "status": "traced", "how": "token", "box": [200, 120, 210, 128], "token": "8"}]
    vals = {("r001", "a"): "5", ("r002", "a"): "6", ("r001", "b"): "7", ("r002", "b"): "8"}
    done = pin.keep_order(cells, vals, 20.0)
    assert done["line"] == 1
    assert cells[1]["status"] == "no_token" and cells[1]["how"] == "grid" and "r001" in cells[1]["unplaced"]
    assert cells[1]["unplaced_token"] == "5" and "token" not in cells[1]
    assert cells[0]["status"] == "traced"
