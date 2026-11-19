"""R56: a page read as blocks and figures (model faked), placed on the scan line by line, the viewer's fields; tables with no figures
boxed by hand, by their reading's boxes and fitted on the ink."""
import json

from diga import blocks, lib, lines, markup, pin, readers, viewer, words
from diga.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture)

ANSWER = {
    "blocks": [
        {"role": "running-head", "text": "[FUNCTIONS OF ANGLES.]{.smallcaps}", "box_2d": [60, 300, 80, 700]},
        {"role": "paragraph", "text": "**62. Sine of the Difference.** Let $x$ and $y$ be the angles.", "box_2d": [100, 100, 140, 900]},
        {"role": "display", "text": "$$CB = a\\tan\\beta \\\\ = a(\\tan\\alpha + \\tan\\beta). \\tag{3}$$", "box_2d": [150, 150, 210, 600]},
        {"role": "paragraph", "text": "Eq. (3) is used, as in Fig. 41 and Art. 62; see (7).", "box_2d": [220, 100, 240, 900]},
    ],
    "figures": [{"number": "Fig. 41", "caption": "Fig. 41.", "box_2d": [300, 500, 500, 900], "caption_box_2d": [480, 650, 495, 750],
                 "shows": "A wall seen from a hill.", "labels": [{"text": "A", "box_2d": [400, 550, 410, 560]}, {"text": "$\\alpha$"}]}],
    "notes": "",
}


def _fake(monkeypatch, answer=ANSWER):
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (json.loads(json.dumps(answer)), {"model": "fake", "usage": None}))


def test_display_math_markup():
    assert markup.plain("$$= a(\\tan\\alpha). \\tag{3}$$") == "= a(\\tan\\alpha). (3)"
    assert markup.spans("$$x$$") == [("math", "x")]
    assert markup.plain("US$ 3 and $x$") == "US$ 3 and x"


def test_parse_boxes_splits_and_figures():
    bl, figs = blocks.parse(ANSWER, region=[0, 0, 500, 1000])
    assert bl[0]["box"] == [150.0, 60.0, 350.0, 80.0]             # box_2d is y-first, of the image: the region's left half here
    roles = [b["role"] for b in bl]
    assert roles == ["running-head", "heading", "paragraph", "display", "display", "paragraph"]     # heading split off, display per line
    assert bl[3]["marked"] == "$$CB = a\\tan\\beta$$" and bl[4]["marked"].endswith("\\tag{3}$$")
    assert figs[0]["number"] == "41" and figs[0]["labels"][1]["box"] is None
    assert blocks.page_box([10, 20, 5, 30]) is None                # an upside-down box is no box


def test_read_blocks_makes_text_and_figure_elements(library, monkeypatch, capsys):
    _fake(monkeypatch)
    assert run("read", "book/p1", "--as", "text", "--blocks", "--reader", "vlm") == 0
    out = capsys.readouterr().out
    assert "6 blocks" in out and "book/p1/fig41: figure 41" in out
    el = Element(lib.Ref.parse("book/p1/text"))
    st = el.state()
    assert list(st["rows"]) == ["b001", "b002", "b003", "b004", "b005", "b006"]
    assert st["roles"]["b002"]["role"] == "heading" and st["boxes"]["b001"] == [300.0, 60.0, 700.0, 80.0]
    assert st["rows"]["b005"]["text"] == "= a(\\tan\\alpha + \\tan\\beta). (3)"
    v = viewer.element_view("book/p1/text")
    for k in ("row_boxes", "text", "lines", "blocks", "lines_info", "contents"):
        assert k in v
    t = v["text"]
    assert t["blocks"] and t["roles"]["b004"] == "display"
    assert t["groups"][0]["rows"] == ["b004", "b005"] and t["groups"][0]["tags"] == [{"tag": "3", "label": "(3)", "row": "b005"}]
    eq = t["equations"][0]
    assert (eq["row"], eq["tag"], eq["article"], eq["group"]) == ("b005", "3", "62", "book/p1/text/b004")
    refs = {r["text"]: r for r in t["references"]}
    assert refs["Eq. (3)"]["target"]["row"] == "b005" and refs["Eq. (3)"]["target"]["how"] == "same article"
    assert refs["Fig. 41"]["target"]["ref"] == "book/p1/fig41"
    assert refs["Art. 62"]["target"]["row"] == "b002"
    assert "(7)" not in refs                                       # a bracketed number that is no equation's is no reference
    # no words on the page: rows sit where the reading put them
    assert v["blocks"]["b001"]["how"] == "reading" and v["lines_info"]["counts"]["reading"] == 6
    f = viewer.element_view("book/p1/fig41")
    assert f["kind"] == "figure" and f["role"] == "figure" and f["box_kind"] == "own" and f["name"] == "Fig. 41"
    fg = f["text"]["figure"]
    assert fg["number"] == "41" and fg["shows"] == "A wall seen from a hill." and fg["shows_src"] == "model"
    assert fg["caption"] == "Fig. 41." and fg["caption_row"] == "r001"
    assert [x["text"] for x in fg["labels"]] == ["A", "\\alpha"] and fg["labels"][1]["marked"] == "$\\alpha$"
    pv = viewer.page_view("book", 1)
    assert {e["element"]: e["group"] for e in pv["elements"]}["fig41"] == "page"
    assert run("figures", "book/p1/fig41", "--shows", "A brick wall on a hill, seen from A.") == 0
    assert viewer.element_view("book/p1/fig41")["text"]["figure"]["shows_src"] == "ours"
    capsys.readouterr()
    assert run("refs", "book/p1") == 0 and "1 numbered equations, 3 references (3 resolved, 0 not)" in capsys.readouterr().out


def test_reread_blocks_adds_a_reading_and_adopts(library, monkeypatch):
    _fake(monkeypatch)
    assert run("read", "book/p1", "--as", "text", "--blocks") == 0
    other = dict(ANSWER, blocks=ANSWER["blocks"][:2])
    _fake(monkeypatch, other)
    assert run("reread", "book/p1/text", "--blocks", "--adopt", "second look") == 0
    el = Element(lib.Ref.parse("book/p1/text"))
    assert len(el.state()["rows"]) == 3
    assert sum(1 for e in Element(lib.Ref.parse("book/p1/fig41")).events() if e["event"] == "reading") == 2


def _store_words(slug, page, toks):
    words.save_engine(slug, page, "rapid", {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0,
                                            "tokens": [list(t) for t in toks], "fit": {"skipped": "made-up boxes"}}, 200)


def test_rows_and_printed_lines_placed_by_words(library, monkeypatch):
    answer = {"blocks": [{"role": "heading", "text": "Sine of two angles", "box_2d": [100, 100, 120, 900]},
                         {"role": "paragraph", "text": "Let x and y be the angles, each being less than ninety degrees in all cases here.",
                          "box_2d": [130, 100, 170, 900]},
                         {"role": "display", "text": "$$\\sin\\alpha = OC$$", "box_2d": [600, 300, 620, 600]}], "figures": []}
    toks = [["Sine", 300, 100, 360, 112, .99], ["of", 365, 100, 380, 112, .99], ["two", 385, 100, 420, 112, .99], ["angles", 425, 100, 500, 112, .99],
            ["Let", 100, 130, 130, 142, .99], ["x", 135, 130, 145, 142, .9], ["and", 150, 130, 190, 142, .99], ["y", 195, 130, 205, 142, .9],
            ["be", 210, 130, 230, 142, .99], ["the", 235, 130, 270, 142, .99], ["angles,", 275, 130, 340, 142, .99], ["each", 345, 130, 400, 142, .99],
            ["being", 405, 130, 470, 142, .99], ["less", 475, 130, 520, 142, .99],
            ["than", 100, 150, 140, 162, .99], ["ninety", 145, 150, 210, 162, .99], ["degrees", 215, 150, 290, 162, .99], ["in", 295, 150, 310, 162, .99],
            ["all", 315, 150, 340, 162, .99], ["cases", 345, 150, 400, 162, .99], ["here.", 405, 150, 450, 162, .99],
            ["junk", 700, 400, 760, 412, .5]]
    _store_words("book", 1, toks)
    _fake(monkeypatch, answer)
    assert run("read", "book/p1", "--as", "text", "--blocks") == 0
    el = Element(lib.Ref.parse("book/p1/text"))
    got = lines.place(el, measure_type=False)
    b = got["blocks"]
    assert b["b001"]["how"] == "token" and b["b001"]["box"] == [300.0, 100.0, 500.0, 112.0]
    ls = got["lines"]["b002"]
    assert len(ls) == 2 and ls[0]["box"][1] == 130 and ls[1]["box"][1] == 150
    text = el.state()["rows"]["b002"]["text"]
    assert text[ls[0]["span"][0]:ls[0]["span"][1]].strip().endswith("less") and text[ls[1]["span"][0]:].startswith("than")
    assert b["b003"]["how"] == "reading"                       # no word spells the display: where the model put it
    assert got["counts"]["placed"] == 3 and got["counts"]["lines"] == 4
    # a hand box wins over the words
    assert run("pin", "book/p1/text/b001/text", "--box", "290", "95", "510", "115") == 0
    assert lines.place(el, measure_type=False)["blocks"]["b001"]["how"] == "hand"
    # pin writes lines.json and the text sidecar, whose cells carry one box per printed line
    assert run("pin", "book/p1") == 0
    side = pin.load(el)
    cell = next(c for c in side["cells"] if c["row"] == "b002")
    assert cell["how"] == "token" and len(cell["boxes"]) == 2
    v = viewer.element_view("book/p1/text")
    assert v["lines_info"]["stale"] is False and v["lines_info"]["made"]
    assert v["row_boxes"]["b001"] == [290.0, 95.0, 510.0, 115.0]


def test_folded_reads_latex_as_printed():
    f, at = lines.folded("\\sin\\alpha + \\frac{3}{4}")
    assert f == "sinα34" and at[0] == 1


def test_a_table_without_figures_is_pinned_by_hand_and_by_its_reading(library, tmp_path, capsys):
    f = tmp_path / "forms.txt"
    f.write_text("1 | 商 | ▣\n2 | 商 | ▣\n3 | 周 | ▣\n", encoding="utf-8")
    assert run("import", "book/p1/f2", str(f), "--lines", "--columns", "no,label,form", "--method", "typed") == 0
    _store_words("book", 1, [["Bantam", 117, 140, 170, 155, .99]])
    capsys.readouterr()
    assert run("pin", "book/p1/f2") == 0                         # it no longer fails with 'too few figures'
    assert "no grid" in capsys.readouterr().out
    el = Element(lib.Ref.parse("book/p1/f2"))
    side = pin.load(el)
    assert side["grid"] is False and side["cells"] == [] and len(side["unboxed"]) == 9
    # a hand box drawn loosely round the printed word 'Bantam' (the made-up page's line 2), fitted on its ink
    assert run("pin", "book/p1/f2/r001/form", "--box", "100", "128", "300", "162", "--fit") == 0
    side = pin.load(el)
    c = next(c for c in side["cells"] if (c["row"], c["col"]) == ("r001", "form"))
    x0, y0, x1, y1 = c["box"]
    assert c["how"] == "agent" and 110 < x0 < 125 and x1 < 220 and 128 < y0 and y1 < 160
    assert all(isinstance(v, float) for v in c["box"])
    assert pin.hull(side) == c["box"]
    # coverage: words read inside a region boxed by hand are held
    assert run("coverage", "book/p1") == 0


def test_boxes_from_a_reading_are_loaded_onto_cells(library, tmp_path, capsys):
    el = Element(lib.Ref("book", 1, "f3"))
    cols = [{"id": "no", "name": "no"}, {"id": "label", "name": "label"}, {"id": "form", "name": "form"}]
    rows = [{"id": "r001", "cells": {"no": "1", "label": "商", "form": "▣"}, "cell_boxes": {"form": [100, 128, 300, 162]}},
            {"id": "r002", "cells": {"no": "2", "label": "周", "form": "▣"}}]
    el.add_reading("table", cols, rows, {"reader": "vlm", "model": "fake"}, "test")
    _store_words("book", 1, [["x", 1, 1, 2, 2, .5]])
    assert run("pin", "book/p1/f3") == 0
    side = pin.load(el)
    assert [(c["row"], c["how"]) for c in side["cells"]] == [("r001", "reading")] and side["counts"]["reading"] == 1
    capsys.readouterr()
    assert run("pin", "book/p1/f3", "--from-reading", "--fit") == 0
    assert "1 cell boxes from reading" in capsys.readouterr().out
    ev = [e for e in el.events() if e["event"] == "pinbox"][-1]
    assert ev["src"].startswith("reading:") and ev["box"][0] > 105 and ev["fit"]["on"] == "ink"
    assert pin.load(el)["cells"][0]["how"] == "reading"         # boxed by the reading: counted apart from hand and traced


def test_groups_give_each_block_its_path_as_read():
    got = {"blocks": [{"role": "running-head", "text": "FOOD"},
                      {"role": "group", "label": "left column", "box_2d": [50, 0, 1000, 500], "blocks": [
                          {"role": "paragraph", "text": "One."},
                          {"role": "group", "label": "boxed note", "blocks": [{"role": "paragraph", "text": "Inside."}]},
                          {"role": "table", "text": "Table 3"}]},
                      {"role": "group", "label": "empty", "blocks": []},
                      {"role": "paragraph", "text": "Across."}]}
    bl, _ = blocks.parse(got)
    paths = [[g["label"] for g in (b.get("path") or [])] for b in bl]
    assert [b["marked"] for b in bl] == ["FOOD", "One.", "Inside.", "Table 3", "Across."]
    assert paths == [[], ["left column"], ["left column", "boxed note"], ["left column"], []]


def test_see_asks_and_stores_nothing_but_the_spend(library, monkeypatch, capsys):
    from diga import cli, lib, readers
    slug = next(p.name for p in (lib.home() / "sources").iterdir() if p.is_dir())
    monkeypatch.setattr(readers, "ask_page", lambda *a, **k: ({"answer": "two columns"}, {"model": "m", "usage": {"input_tokens": 5, "output_tokens": 2}}))
    before = sorted(str(p) for p in lib.source_dir(slug).rglob("*") if p.name != "asks.jsonl")
    cli.main(["see", f"{slug}/p1", "--ask", "how is it built?"])
    assert "two columns" in capsys.readouterr().out
    assert before == sorted(str(p) for p in lib.source_dir(slug).rglob("*") if p.name != "asks.jsonl")
    assert lib.read_jsonl(lib.source_dir(slug) / "asks.jsonl")[0]["usage"]["input_tokens"] == 5


def test_witness_figures_and_register():
    from diga import witness
    assert witness.figures("in 1897 6 per cent of 1,367 and 15,220 4,890; 51.8") == ["1897", "6", "1367", "15220", "4890", "518"]
    ref = [{"text": f"word{i}", "box": [100 + 30 * i, 100 + 20 * i, 120 + 30 * i, 110 + 20 * i]} for i in range(12)]
    off = [{"text": t["text"], "box": [v + 9 for v in t["box"]]} for t in ref]
    back = witness._registered(off, ref)
    assert all(abs(a - b) < 0.5 for t, u in zip(back, ref) for a, b in zip(t["box"], u["box"]))


def test_a_table_the_reading_sees_that_no_part_holds_becomes_a_part(library, monkeypatch, capsys):
    """Mulhall 1899 pdf 665: a list under CEYLON, printed without rules, was held only as lines of the old column text."""
    from diga import cli
    def fake_page(reader, slug, page, prompt, box=None, hint=None, **k):
        return ({"blocks": [{"role": "paragraph", "text": "The whole area showing thus:", "box_2d": [100, 100, 120, 500]},
                            {"role": "table", "text": "Rice | 730,000\nTotal | 16,200,000", "box_2d": [130, 100, 200, 500]}]},
                {"reader": "vlm", "model": "fake"})
    monkeypatch.setattr(readers, "ask_page", fake_page)
    monkeypatch.setattr(readers, "read", lambda *a, **k: ([{"id": "label", "name": "label"}, {"id": "acres", "name": "Acres"}],
                                                         [{"id": "r001", "cells": {"label": "Rice", "acres": "730,000"}},
                                                          {"id": "r002", "cells": {"label": "Total", "acres": "16,200,000"}}],
                                                         {"reader": "vlm", "model": "fake"}, None))
    run("read", "book/p1", "--as", "text", "--blocks", "--reader", "vlm")
    out = capsys.readouterr().out
    made = [e for e in __import__("diga.element", fromlist=["all_elements"]).all_elements("book", pages={1}) if e.ref.element.startswith("t") and e.ref.element != "text"]
    new = [e for e in made if e.reading(e.state()["base"])["method"].get("from_block")]
    assert len(new) == 1 and new[0].state()["rows"]["r002"]["acres"] == "16,200,000"
    text = Element(lib.Ref.parse("book/p1/text"))
    assert [b.get("part") for b in __import__("diga.paras", fromlist=["blocks"]).blocks(text, text.state()) if b["role"] == "table"] == [str(new[0].ref)]
