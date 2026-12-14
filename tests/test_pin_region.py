"""R117: a cell's box stays in its own table and column. The real case: tabgencom-fr-1928-p1 pdf 329, two tables side by side, both
rebuilt by an import (no box) and the right one changed since it was pinned; the left's units line r001 'mille fr.' under droits was
boxed on the right table's 'mille fr.' at x 763, its cs_val took droits' words, and `pin --faults` said nothing
(tests/data/pin: the page's words above y 330, the left table's first 16 rows as stored)."""
import json
from pathlib import Path

from diga import lib, pin
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)

DATA = Path(__file__).parent / "data" / "pin"


def _p329():
    d = json.loads((DATA / "tabgencom-fr-1928-p1_p329_left.json").read_text())
    toks = [{"text": t[0], "box": t[1:5], "conf": t[5], "engines": t[6]} for t in d["tokens"]]
    rows = [(rid, pin.label_of(d["columns"], c), dict(c)) for rid, c in d["rows"].items()]
    spans = {(r, a): (rs, cs) for r, a, rs, cs in d["spans"]}
    return d, toks, rows, spans


RIGHT_FIGURES = [[516.0, 169.3, 978.7, 971.0]]        # the right table's figures as it was pinned before it changed (its taux to its droits)


def _trace_p329(beside=()):
    d, toks, rows, spans = _p329()
    res = pin.trace(d["columns"], rows, [pin.trim_junk(t) for t in toks], beside=beside, spans=spans, wide=set(d["wide"]))
    return d, res, {(c["row"], c["col"]): c for c in res["cells"]}


def test_a_units_line_is_boxed_in_its_own_columns_with_no_neighbour_known():
    """With nothing known of the table beside it, each 'mille fr.' and 'Quintal métrique.' of r001 is the one printed in its own column."""
    d, res, by = _trace_p329()
    colx = dict(zip([c["id"] for c in d["columns"][1:]], res["colx"]))
    droits, cs_val = by[("r001", "droits")], by[("r001", "cs_val")]
    assert droits["how"] == "token" and 455 < droits["box"][0] and droits["box"][2] < 500           # head 463-519, not x 763
    assert abs((droits["box"][0] + droits["box"][2]) / 2 - colx["droits"]) < 20
    assert cs_val["how"] == "token" and 410 < cs_val["box"][0] and cs_val["box"][2] < 450          # its own words, not droits' too
    assert by[("r001", "cg_val")]["box"][2] < 320 and by[("r001", "cg_val")]["box"][0] > 270
    # the two 'Quintal métrique.' are not crossed: commerce général's under cg_brut, commerce spécial's under cs_brut
    assert by[("r001", "cg_brut")]["box"][0] < 200 and by[("r001", "cg_brut")]["box"][2] < 300
    assert by[("r001", "cs_brut")]["box"][0] > 320
    # every cell of a figure column lies inside the left table's region (labels are held by the table beside: below)
    reg = d["left_region"]
    for (r, k), c in by.items():
        if c.get("how") == "token" and k not in ("pays", "taux"):
            assert reg[0] <= (c["box"][0] + c["box"][2]) / 2 <= reg[2], (r, k, c["box"])


def test_labels_and_headings_are_still_matched_over_the_line():
    """Row labels (pays) and item headings (wide rows) are not held to a column: they keep their words; the table beside, known
    by where its figures were, keeps 'Allemagne' of its own line out of the left's r004."""
    d, res, by = _trace_p329(beside=RIGHT_FIGURES)
    assert by[("r004", "pays")]["box"][2] < 200 and by[("r001", "droits")]["box"][2] < 500
    heads = [r for r in d["wide"] if (d["rows"][r].get("pays") or "").strip() and r != "r014"]       # r014 runs on below the fixture's words
    assert heads
    for r in heads:
        assert by[(r, "pays")]["how"] == "token"
    labelled = [r for r, c in d["rows"].items() if (c.get("pays") or "").strip() and r not in d["wide"] and r <= "r012"]   # the fixture ends at y 330
    assert sum(1 for r in labelled if by[(r, "pays")]["how"] == "token") >= len(labelled) - 1


def test_a_value_takes_no_more_words_than_it_holds():
    """'mille fr.' with a second engine's 'milefr.' over the same ink and a stray 'fr.' beside it: the words that spell it, once."""
    toks = [{"text": w, "box": b} for w, b in [("mille", [417.0, 141.6, 440.3, 145.0]), ("milefr.", [417.0, 141.6, 446.7, 145.0]),
                                                ("fr.", [441.3, 141.6, 446.7, 145.0]), ("fr.", [452.0, 141.9, 457.3, 145.3])]]
    ws, share = pin._match_text("mille fr.", toks, 10.0)
    assert share == 1.0 and max(t["box"][2] for t in ws) < 450 and len(ws) <= 2
    # a label keeps its leaders (the longer of two readings of the same ink), and a wrapped heading its second line
    ws, _ = pin._match_text("Italie", [{"text": "Italie.......", "box": [56.7, 732.2, 161.0, 738.4]},
                                        {"text": "Italie", "box": [56.7, 732.2, 77.3, 738.2]}], 7.0)
    assert [t["text"] for t in ws] == ["Italie......."]
    two = [{"text": w, "box": b} for w, b in [("MONTURES", [177.0, 341.3, 224.7, 346.2]), ("DE", [231.3, 341.5, 242.0, 346.5]),
                                              ("PARAPLUIES", [250.3, 341.5, 309.2, 346.5]), ("LEES", [188.0, 348.8, 208.7, 355.9]),
                                              ("DITES", [215.0, 351.2, 241.8, 356.2]), ("PARAGON", [247.1, 351.2, 295.3, 356.2])]]
    ws, _ = pin._match_text("MONTURES DE PARAPLUIES CANNELÉES DITES PARAGON", two, 7.0)
    assert {"LEES", "DITES", "PARAGON"} <= {t["text"] for t in ws}


def _p329_boxed():
    d, res, by = _trace_p329()
    boxed = {k: {"parts": [c["box"]]} for k, c in by.items() if c.get("how") == "token"}
    st = {"kind": "table", "columns": d["columns"], "rows": d["rows"], "roles": {r: {"wide": True} for r in d["wide"]},
          "spans": {}}
    return d, st, boxed


def test_faults_name_a_box_in_another_table_and_outside_its_own():
    """`pin --faults` said 0 for r001/droits boxed at x 763. Now: outside the left's region and inside the right table (known by its
    region only: an import, its pin stale), it is named; outside its own region alone (a region is a crop, often tight) it is not."""
    d, st, boxed = _p329_boxed()
    others = [d["right_region"]]
    assert not [f for f in pin.off_grid(st, boxed, None, others, d["left_region"]) if f[:2] == ("r001", "droits")]
    boxed[("r001", "droits")] = {"parts": [[762.7, 144.5, 793.0, 147.9]]}          # where it was boxed before R117
    said = [f for f in pin.off_grid(st, boxed, None, others, d["left_region"]) if f[:2] == ("r001", "droits")]
    assert said and "inside another table of the page" in said[0][2] and "outside its own table's region" in said[0][2]
    assert not [f for f in pin.off_grid(st, boxed, None, [], d["left_region"]) if f[:2] == ("r001", "droits")]
    # with no region of its own: droits holds too few figures for a band, and stands beyond every column of its table, in the other
    said = [f for f in pin.off_grid(st, boxed, None, others) if f[:2] == ("r001", "droits")]
    assert said and "beyond every column" in said[0][2]


def test_an_imported_table_knows_its_region_and_bounds_its_neighbour_when_stale(library, tmp_path):
    """An import carries no box: the element's region is that of the readings it rebuilds. A neighbour never pinned bounds by that
    region; one changed since it was pinned still bounds by its last known place."""
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}]
    right = Element(lib.Ref.parse("book/p1/right"))
    right.add_reading("table", cols, [{"id": "r001", "cells": {"label": "Suisse", "a": "12"}}], {"reader": "vlm"}, "test", box=[500, 60, 1000, 990])
    rd = right.add_reading("table", cols, [{"id": "r001", "cells": {"label": "Suisse", "a": "12"}},
                                           {"id": "r002", "cells": {"label": "Belgique", "a": "34"}}],
                           {"reader": "import", "how": "restructure of the readers' figures"}, "test")
    right.adopt(rd["id"], "the readers' figures restructured", "test")
    st = right.state()
    assert st["base"] == rd["id"]
    assert right.reading(st["base"]).get("box") is None
    assert right.region(st) == ([500.0, 60.0, 1000.0, 990.0], f"reading {right.events()[0]['reading']} (the base has no box)")
    left = Element(lib.Ref.parse("book/p1/left"))
    left.add_reading("table", cols, [{"id": "r001", "cells": {"label": "Suisse", "a": "56"}}], {"reader": "vlm"}, "test", box=[0, 60, 500, 990])
    assert [500.0, 60.0, 1000.0, 990.0] in pin._siblings(left)[2]
    # pinned once, then changed: the stale sidecar still says where it stood
    lib.write_json(pin.sidecar_path(right), {"version": -1, "fp": "old", "cells": [
        {"row": "r001", "col": "a", "box": [700.0, 100.0, 720.0, 110.0], "how": "token", "status": "traced"},
        {"row": "r001", "col": "label", "box": [600.0, 100.0, 650.0, 110.0], "how": "token", "status": "text"}]})
    hulls, fhulls = pin._siblings(left)[2:]
    assert [600.0, 100.0, 720.0, 110.0] in hulls and [700.0, 100.0, 720.0, 110.0] in fhulls


def test_another_tables_extent_includes_its_traced_head(library):
    """Judge 9cfa on R117: `pin --faults` still said 0 on p329 left, because the right table's extent covered its rows only and its
    units line (its head's lowest level, y 145) lay above them. A table's extent includes the head cells traced on the page."""
    cols = [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}]
    right = Element(lib.Ref.parse("book/p1/right"))
    rows = [{"id": f"r{i:03d}", "cells": {"label": f"Land{i}", "a": str(100 + i), "b": str(200 + i)}} for i in range(1, 9)]
    right.add_reading("table", cols, rows, {"reader": "vlm"}, "test", box=[500, 60, 1000, 990])
    st = right.state()
    cells = []
    for i in range(1, 9):
        y = 200 + 20 * i
        cells += [{"row": f"r{i:03d}", "col": "label", "box": [600.0, y, 650.0, y + 8], "how": "token", "status": "text"},
                  {"row": f"r{i:03d}", "col": "a", "box": [700.0, y, 720.0, y + 8], "how": "token", "status": "traced"},
                  {"row": f"r{i:03d}", "col": "b", "box": [800.0, y, 820.0, y + 8], "how": "token", "status": "traced"}]
    head = [{"cols": ["a"], "levels": [1, 1], "text": "mille fr.", "status": "header", "how": "token", "box": [700.0, 145.0, 730.0, 150.0]},
            {"cols": ["b"], "levels": [1, 1], "text": "Quintal", "status": "header", "how": "grid", "box": [800.0, 40.0, 830.0, 50.0]}]
    lib.write_json(pin.sidecar_path(right), {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "noise": pin.NOISE_CODE,
                                             "cells": cells, "header": head, "pitch": 20.0, "skew": 0.0, "colx": [700.0, 810.0]})
    left = Element(lib.Ref.parse("book/p1/left"))
    left.add_reading("table", cols, rows[:1], {"reader": "vlm"}, "test", box=[0, 60, 500, 990])
    ext = pin.other_tables(left)
    assert len(ext) == 1 and ext[0][1] <= 145.0 and ext[0][1] > 50.0      # the traced head counts; the guessed slot does not


def _p311(merge=False):
    d = json.loads((DATA / "tabgencom-fr-1928-p1_p311_left.json").read_text())
    toks = [{"text": t[0], "box": t[1:5], "conf": t[5], "engines": t[6]} for t in d["tokens"]]
    if merge:           # the OCR reads both top heads as one line, as R118 found it: one word over the seven value columns
        top = [t for t in toks if t["text"] in ("COMMERCE", "GENERAL.", "SPECIAL.") and t["box"][1] < 80]
        toks = [t for t in toks if t not in top] + [{"text": "COMMERCE GENERAL. COMMERCE SPECIAL.", "conf": 0.9, "engines": ["paddle"],
                                                       "box": [min(t["box"][0] for t in top), min(t["box"][1] for t in top),
                                                               max(t["box"][2] for t in top), max(t["box"][3] for t in top)]}]
    st = {"columns": d["columns"], "header": d["header"], "rows": d["rows"]}
    rows = [(rid, pin.label_of(d["columns"], c), dict(c)) for rid, c in d["rows"].items()]
    spans = {(r, a): (rs, cs) for r, a, rs, cs in d["spans"]}
    res = pin.trace(d["columns"], rows, [pin.trim_junk(t) for t in toks], spans=spans, wide=set(d["wide"]))
    head = pin.trace_header(st, res, [pin.strip_note(pin.fixdigits(t)) for t in pin.words._split(toks)])
    return {tuple(h["cols"]): h for h in head if h["levels"][0] == 1 and len(h["cols"]) > 1}


def test_a_top_head_above_a_tall_item_heading_is_traced_where_it_is_printed():
    """R118, tabgencom-fr-1928-p1 pdf 311 left: a five-line item heading (r001) stands between the head and the first row of figures,
    and the top head 'COMMERCE GÉNÉRAL.' / 'COMMERCE SPÉCIAL.' (y 67-74) was out of reach: placed by estimate at y 75-124. It is
    looked for just above the head cells found under it."""
    for merge in (False, True):           # its words apart, or read as one line over both heads (cut at the columns)
        top = _p311(merge)
        cg, cs = top[("cg_brut", "cg_net", "cg_val")], top[("cs_brut", "cs_net", "cs_val", "droits")]
        assert cg["how"] == cs["how"] == "token", (merge, cg, cs)
        assert cg["box"][3] < 80 and cs["box"][3] < 80 and cg["box"][2] <= cs["box"][0] + 1, (merge, cg["box"], cs["box"])
        assert 180 < cg["box"][0] and cs["box"][2] < 480


def _six_rows(tmp_path, away_box=None):
    """t5: six lines 'LandN 10N 20N' printed down the page, every cell boxed on its print, r003's figures boxed elsewhere. Read from a
    region that leaves its upper lines out (a crop cut short, as pdf 311 left's cut off its head): inside it the cells' own text
    would hold the line."""
    from diga import words
    toks = []
    for i in range(1, 7):
        y = 200 + 20 * i
        toks += [[f"Land{i}", 100, y, 150, y + 8, .99], [str(100 + i), 300, y, 320, y + 8, .99], [str(200 + i), 400, y, 420, y + 8, .99]]
    for en in ("paddle", "rapid"):
        words.save_engine("book", 1, en, {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0,
                                          "tokens": toks, "fit": {"skipped": "made-up boxes"}}, 200)
    run("retire", "book/p1/t7", "--reason", "not on this made-up page")
    el = Element(lib.Ref.parse("book/p1/t5"))
    el.add_reading("table", [{"id": "label", "name": "label"}, {"id": "a", "name": "a"}, {"id": "b", "name": "b"}],
                   [{"id": f"r{i:03d}", "cells": {"label": f"Land{i}", "a": str(100 + i), "b": str(200 + i)}} for i in range(1, 7)],
                   {"reader": "vlm"}, "test", box=[50, 275, 600, 400])
    for i in range(1, 7):
        y = 200 + 20 * i
        for c, x in (("label", 100), ("a", 300), ("b", 400)):
            b = [x - 2, y - 2, x + 22 if c != "label" else x + 52, y + 10]
            if i == 3 and c != "label" and away_box:
                b = [x - 2, away_box, x + 22, away_box + 12]
            pin.set_agent_box(el, f"r{i:03d}", c, b, "test")
    return el


def test_a_line_one_row_holds_boxed_away_from_its_print_is_that_tables_placement_fault(library, tmp_path):
    """R118: the line '103 203' is r003's, whose two figures are boxed lower down where nothing is printed: a box fault for the agents
    (coverage misboxed, pin.placement), not a line for a person. Confirmed where they are boxed, it is the gate's line again."""
    from diga import coverage
    el = _six_rows(tmp_path, away_box=600)
    r = coverage.page("book", 1)
    mb = [u for u in r["unheld"] if u["how"] == "misboxed"]
    assert len(mb) == 1 and mb[0]["text"] == "103 203" and set(mb[0]["held_by"]) == {"book/p1/t5/r003/a", "book/p1/t5/r003/b"}
    assert coverage.refused(r) == []
    sus = pin.placement(el)["suspect"]
    assert any(s.startswith("r003/a (its words are printed at") for s in sus) and any(s.startswith("r003/b (") for s in sus)
    for c, x in (("a", 300), ("b", 400)):
        pin.set_agent_box(el, "r003", c, [x - 2, 600, x + 22, 612], "test", confirmed="printed here, checked on the scan")
    r = coverage.page("book", 1)
    assert [u["how"] for u in r["unheld"]] == ["elsewhere"] and len(coverage.refused(r)) == 1


def test_a_line_of_figures_another_row_spells_loosely_or_over_other_columns_stays_a_line(library, tmp_path):
    """Judge on R118: a figure is taken as printed or through a known misreading, never spelled loosely (anuario-es-1943 p424 g3,
    'Quinquenio 1931.1'), and each word stands over its cell's columns (tabgencom pdf 149: a units line over other columns)."""
    from diga import coverage, words
    _six_rows(tmp_path, away_box=600)
    got = words.load_words("book", 1)
    for name, en in got["engines"].items():     # the line printed with its two figures swapped: each over the other's column
        for t in en["tokens"]:
            if t[0] == "103":
                t[0] = "203"
            elif t[0] == "203":
                t[0] = "103"
        words.save_engine("book", 1, name, {**en}, 200)
    r = coverage.page("book", 1)
    assert not [u for u in r["unheld"] if u["how"] == "misboxed"]


def test_a_figure_glued_at_its_own_place_or_spelled_loosely_holds_no_misboxed_line(library):
    """Judge on R118: indisch p344 t247 ('1989' read glued as '19891988' at its own place: the cell is on its print, not astray) and
    anuario-es-1943 p424 g3 (a word '1931.1' is not the figure '1931-35' spelled loosely): both lines stay the gate's."""
    from diga import coverage as C
    u = {"f": "1989", "boxes": [[300.0, 200.0, 320.0, 208.0]]}
    assert C._glued_here(u, [{"box": [300.0, 200.0, 340.0, 208.0], "alts": ["19891988"]}], 3.0)
    assert not C._glued_here(u, [{"box": [300.0, 300.0, 340.0, 308.0], "alts": ["19891988"]}], 3.0)
    cell = {"ref": "book/p1/g3", "row": "r006", "col": "label", "kind": "cell", "f": C.fold("Quinquenio 1931-35"),
            "text": "Quinquenio 1931-35", "boxes": [[100.0, 600.0, 200.0, 608.0]], "bound": [0.0, 0.0, 1000.0, 1000.0]}
    run_ = [{"text": w, "f": C.fold(w), "alts": [C.fold(w)], "box": b}
            for w, b in (("Quinquenio", [100.0, 170.0, 150.0, 178.0]), ("1931.1", [155.0, 170.0, 180.0, 178.0]))]
    how = {id(t): ("elsewhere", None) for t in run_}
    assert C._misboxed_by(run_, how, [cell], [cell], 3.0, 6.0, "book") == []


def test_a_cell_read_through_its_held_digit_at_its_place_is_on_its_print(library):
    """Judge e45c on R118, tabgencom pdf 97 imp r055: '3.7?5' boxed exactly on '3.785' is on its print (the '?' stands for the one
    character read there): not astray, so the line '3.785 3.319' printed elsewhere stays the gate's."""
    from diga import coverage as C
    u = {"kind": "cell", "text": "3.7?5", "f": C.fold("3.7?5"), "boxes": [[300.0, 760.0, 320.0, 768.0]]}
    here = {"text": "3.785", "box": [300.0, 760.0, 320.0, 768.0], "alts": [C.fold("3.785")]}
    assert C._glued_here(u, [here], 3.0)
    assert not C._glued_here(u, [{**here, "box": [300.0, 100.0, 320.0, 108.0]}], 3.0)


def test_a_head_cell_placed_on_its_words_is_misboxed_only_by_a_line_next_to_it(library):
    """Judge e45c on R118: a head cell the pin placed on its words is short of its print at most (indisch p264, p330: misboxed by the
    line next to it); a line far from it that spells it is a second printing, a panelled table's repeated head (indisch p98 t37), and
    stays 'elsewhere'."""
    from diga import coverage as C
    ref = "book/p1/t37"
    head = {"ref": ref, "row": "header", "col": "a", "kind": "header", "text": "Births Deaths", "f": C.fold("Births Deaths"),
            "boxes": [[880.0, 160.0, 960.0, 168.0]], "bound": [0.0, 0.0, 1000.0, 1000.0]}
    cells = [{"ref": ref, "row": f"r{i:03d}", "col": "a", "kind": "cell", "text": str(i), "f": str(i),
              "boxes": [[880.0, 200.0 + 10 * i, 960.0, 208.0 + 10 * i]], "bound": None} for i in range(1, 5)]
    C._SLOTS.clear()
    C._SLOTS[ref] = {"slots": {}, "head": [], "how": {("header", "a"): "token"}}

    def line(x0, y0):
        return [{"text": w, "f": C.fold(w), "alts": [C.fold(w)], "box": [x0 + 40 * k, y0, x0 + 40 * k + 35, y0 + 8]}
                for k, w in enumerate(("Births", "Deaths"))]
    for run_, expect in ((line(880.0, 170.0), [f"{ref}/header/a"]), (line(390.0, 170.0), [])):
        how = {id(t): ("elsewhere", None) for t in run_}
        if not expect:              # the far copy over its own panel's column: the column range is no help, the distance is
            C._SLOTS[ref]["slots"] = {"a": (380.0, 1000.0)}
        assert C._misboxed_by(run_, how, [head], [head] + cells, 3.0, 6.0, "book") == expect
