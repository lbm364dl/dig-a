"""A label a gather holds (a brace's label printed inside a column, or in the margin) has its place on the page like a cell: placed from
the OCR words by the pin, given by hand, carried from the cell when `brace --out-of` moves it; coverage counts its ink; the server sends
it; hand-in asks it where the book turns the gathers refresh on. Real rows and words: tdc-fr-1867-1876-p1 pdf 70."""
import json
from pathlib import Path

from diga import coverage, pin, refresh, structure, viewer, words
from diga.element import Element
from diga.lib import Ref
from test_diga import library, run  # noqa: F401  (the fixture)

DATA = Path(__file__).parent / "data" / "gathers"
TDC = "designation,unites,pays,1867,1868,1869,1870,1871,1872,1873,1874,1875,1876,moy_1867_1876,moy_1857_1866,moy_1847_1856"


def p70(ref="book/p1/t70"):
    assert run("import", ref, str(DATA / "tdc_p70.lines"), "--lines", "--columns", TDC, "--method", "typed from the print") == 0
    return Element(Ref.parse(ref)), json.loads((DATA / "tdc_p70_pin.json").read_text(encoding="utf-8"))


def side_for(el, cells, pitch, **more):
    st = el.state()
    words._write_compact(pin.sidecar_path(el), {"version": st["version"], "fp": pin.fingerprint(st), "base": st["base"], "code": pin.PIN_CODE,
                                                "engines": [], "skew": 0.0, "pitch": pitch, "cells": cells, "header": [], **more})


def test_the_pin_places_each_label_from_the_words_of_the_page(library):
    el, real = p70()
    got = {l["gather"]: l for l in pin.place_labels(el.state(), real["cells"], real["words"], real["pitch"])}
    assert got["r022..r025"]["text"] == "GIROFLE... +" and got["r022..r025"]["box"] == [93.6, 490.5, 149.0, 495.2]
    assert got["r022..r025"]["how"] == "token" and got["r022..r025"]["status"] == "text"
    assert got["r020..r021"]["box"] == [287.9, 406.0, 320.9, 409.7] and got["r030..r031"]["box"][1] == 634.8
    far = [dict(t, box=[t["box"][0] + 400, t["box"][1], t["box"][2] + 400, t["box"][3]]) for t in real["words"]]
    assert all(l["box"] is None and l["status"] == "no_token" for l in pin.place_labels(el.state(), real["cells"], far, real["pitch"]))
    no_totaux = [t for t in real["words"] if "TOTA" not in t["text"].upper()]
    got = {l["gather"]: l for l in pin.place_labels(el.state(), real["cells"], no_totaux, real["pitch"])}
    assert got["r020..r021"]["box"] is None and got["r022..r025"]["box"]
    import copy
    st = copy.deepcopy(el.state())
    st["gathers"]["r022..r025"]["label"]["text"] = "GIROFLE... + Zanzibar"
    st["gathers"]["r020..r021"]["label"]["text"] = "TOTAUX. TOTAUX."
    got = {l["gather"]: l for l in pin.place_labels(st, real["cells"], real["words"], real["pitch"])}
    assert got["r022..r025"]["status"] == "part" and got["r020..r021"]["status"] == "part"


def test_a_label_moved_out_of_a_cell_keeps_the_cells_box_and_the_server_sends_it(library, tmp_path):
    f = tmp_path / "t.lines"
    f.write_text("CANELLE +{down=2,centre} | Idem.{down=2,centre} | Allemagne | 1\n | _ | Chine | 2\n"
                 "TOTAUX.{down=2,centre} | _ | Quantités | 3\n | _ | Valeurs | 20\n")
    assert run("import", "book/p1/t5", str(f), "--lines", "--columns", "designation,unites,pays,y1867", "--method", "typed") == 0
    el = Element(Ref.parse("book/p1/t5"))
    box = [288.5, 634.8, 320.9, 640.0]
    side_for(el, [{"row": "r003", "col": "designation", "status": "text", "how": "token", "box": box},
                  {"row": "r003", "col": "pays", "status": "text", "how": "token", "box": [330.0, 630.0, 370.0, 636.0]}], 11.7)
    assert run("brace", "book/p1/t5/r003", "--through", "r004", "--out-of", "designation", "--in", "pays", "--mark", "brace:pays:right",
               "--seen", "TOTAUX. in the pays column") == 0
    side = pin.load(el, el.state())
    assert not side["stale"]
    assert [(l["gather"], l["box"], l["how"], l["col"]) for l in side["labels"]] == [("r003..r004", box, "carried", "pays")]
    v = viewer.cells_view("book/p1/t5")
    assert v["labels"][0]["box"] == box and v["labels"][0]["rows"] == ["r003", "r004"] and v["labels"][0]["text"] == "TOTAUX."
    units = [u for u in coverage.holders("book", 1)["units"] if u["kind"] == "label"]
    assert [(u["text"], u["boxes"]) for u in units] == [("TOTAUX.", [box])]
    side_for(el, [{"row": "r001", "col": "designation", "status": "text", "how": "token", "box": [90.0, 560.0, 140.0, 566.0]}], 11.7)
    s0 = json.loads(pin.sidecar_path(el).read_text())
    words._write_compact(pin.sidecar_path(el), dict(s0, version=s0["version"] + 7))
    assert run("brace", "book/p1/t5/r001", "--through", "r002", "--out-of", "designation", "--in", "pays", "--seen", "x") == 0
    assert "r001..r002" not in pin.label_hand(el, el.state())


def test_hand_boxes_for_a_label_and_a_mark_and_what_hand_in_asks(library, tmp_path, monkeypatch, capsys):
    el, real = p70()
    side_for(el, real["cells"], real["pitch"])
    T = "book/p1/t70"
    assert [l["box"] for l in pin.load(el, el.state())["labels"]] == [None, None, None]
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: False)
    assert not [m for m in pin.placement(el)["missing"] if pin.LABEL_KEY in m]
    monkeypatch.setattr(refresh, "gathers_on", lambda slug: True)
    missing = [m for m in pin.placement(el)["missing"] if pin.LABEL_KEY in m]
    assert len(missing) == 3 and "GIROFLE... +" in " ".join(missing)
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"label": "r022..r025", "box": [93.6, 490.5, 149.0, 495.2]},
                             {"label": "r020..r021", "why": "not printed on this copy"},
                             {"label": "r099..r100", "box": [1, 1, 2, 2]},
                             {"label": "r030..r031"},
                             {"mark": "r026..r029", "box": [236.0, 566.0, 240.0, 612.0]},
                             {"mark": "r022..r023", "why": "x"}]))
    capsys.readouterr()
    assert run("pin", T, "--from-file", str(f)) == 0
    out = capsys.readouterr().out
    assert "refused 3" in out and "has none of box, boxes, why" in out and "no label held over those lines" in out and "needs its box" in out
    labs = {l["gather"]: l for l in pin.load(el, el.state())["labels"]}
    assert labs["r022..r025"]["box"] == [93.6, 490.5, 149.0, 495.2] and labs["r022..r025"]["how"] == "agent"
    missing = [m for m in pin.placement(el)["missing"] if pin.LABEL_KEY in m]
    assert missing == ["r030/label:r030..r031 (the label 'TOTAUX.' held over r030..r031)"]
    assert viewer.cells_view(T)["marks"] == [{"gather": "r026..r029", "box": [236.0, 566.0, 240.0, 612.0], "by": "test"}]
    assert pin.agent_boxes(el, el.state()) == {}
    assert structure.gathers(el.state())


def test_accepted_tables_list_labels_with_no_place_only_where_the_book_turns_it_on(library, monkeypatch):
    el, real = p70()
    side_for(el, real["cells"], real["pitch"])
    assert [l["gather"] for l in refresh.unboxed_labels(el, el.state())] == ["r020..r021", "r022..r025", "r030..r031"]
    side_for(el, real["cells"], real["pitch"], labels=pin.place_labels(el.state(), real["cells"], real["words"], real["pitch"]))
    assert refresh.unboxed_labels(el, el.state()) == []
    el._append("drop", "test", row="r001")
    assert [l["gather"] for l in refresh.unboxed_labels(el, el.state())] == ["r020..r021", "r022..r025", "r030..r031"]
