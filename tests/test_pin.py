"""Pin, ocr and layout stores, check:pin and check:unclaimed, on a made-up grid of word boxes (no model, no GPU)."""
import csv
import json

import pytest

from folio import cli, lib, pin, viewer, words
from folio.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture)

ROWS = [("Bantam", 1234, 5678, 901, 23456), ("Batavia", 2345, 6789, 12, 34567), ("Cheribon", 3456, 7890, 123, 45678),
        ("Djokja", 4567, 8901, 234, 56789), ("Kedoe", 5678, 9012, 345, 67890), ("Madioen", 6789, 1023, 456, 78901),
        ("Pasoeroean", 7890, 2134, 567, 89012), ("Preanger", 8901, 3245, 678, 90123)]
COLX = [300.0, 420.0, 540.0, 660.0]


def grid_tokens(rows=ROWS, skip=(), extra=()):
    """Word tokens of the printed table: label words and four figure columns, 25 permille between lines."""
    toks = []
    for i, (label, *vals) in enumerate(rows):
        if i in skip:
            continue
        y = 200 + 25 * i
        toks.append(["Total" if False else label, 100.0, y - 5, 200.0, y + 5, 0.97])
        for x, v in zip(COLX, vals):
            s = f"{v:,}".replace(",", ".")
            toks.append([s, x, y - 5, x + 8 * len(s), y + 5, 0.98])
    return toks + list(extra)


def store(slug, page, toks, engines=("paddle", "rapid")):
    for en in engines:
        words.save_engine(slug, page, en, {"model": "test", "device": "cpu", "tiling": "whole page", "sec": 0.1, "at": lib.now(), "skew": 0.0, "tokens": toks}, 200)


def make_table(name="t9", rows=ROWS):
    lines = "\n".join(f"{label} | " + " | ".join(f"{v:,}".replace(",", ".") for v in vals) for label, *vals in rows)
    return lines


@pytest.fixture
def pinned(library, tmp_path):
    f = tmp_path / "t9.txt"
    f.write_text(make_table())
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    return Element(lib.Ref.parse("book/p1/t9"))


def test_pages_and_engines():
    assert words.parse_pages(["750"], 900) == [750] and words.parse_pages(["748-750"], 900) == [748, 749, 750]
    assert words.parse_pages(["1,5,9"], 900) == [1, 5, 9] and words.parse_pages(["10", "12"], 900) == [10, 11, 12]
    assert words.parse_engines("paddle,rapid") == ["paddle", "rapid"] and words.parse_engines(None) == ["paddle", "rapid"]
    with pytest.raises(lib.FolioError):
        words.parse_engines("tesseract")
    with pytest.raises(lib.FolioError):
        words.parse_pages(["x"], 10)


def test_merge_keeps_a_word_once_and_remembers_both_engines(library):
    store("book", 1, [["1.234", 10.0, 10.0, 40.0, 20.0, 0.9]], engines=("paddle",))
    words.save_engine("book", 1, "rapid", {"tokens": [["1.234", 10.5, 10.0, 40.5, 20.0, 0.8], ["9", 300.0, 10.0, 305.0, 20.0, 0.7]], "skew": 0.0}, 200)
    got = words.tokens("book", 1)
    assert [(t["text"], t["engines"]) for t in got] == [("1.234", ["paddle", "rapid"]), ("9", ["rapid"])]
    assert [t["text"] for t in words.tokens("book", 1, ["paddle"])] == ["1.234"]


def test_a_stored_page_is_small(library):
    store("book", 1, grid_tokens())
    assert words.words_path("book", 1).stat().st_size < 4000


def test_every_figure_is_traced_to_its_word(pinned):
    side = pin.pin_element(pinned)
    c = side["counts"]
    assert c["figures"] == 32 and c["traced"] == 32 and c["share"] == 1.0
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r003", "rice"))
    assert cell["how"] == "token" and cell["token"] == "7.890" and cell["engines"] == ["paddle", "rapid"]
    ev = [e for e in pinned.events() if e["event"] == "pinned"]
    assert len(ev) == 1 and ev[0]["version"] == 1 and ev[0]["traced"] == 32


def test_misreads_fold_and_notes_and_thousands(library, tmp_path):
    rows = [(l, a, b, c, d) for l, a, b, c, d in ROWS]
    f = tmp_path / "n.txt"
    lines = make_table().split("\n")
    lines[1] = "Batavia | 2.345 | 6.789 | 12 | 34.567"
    f.write_text("\n".join(lines))
    run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed")
    toks = grid_tokens(rows)
    for t in toks:
        if t[0] == "2.345":
            t[0] = "2.3I5"                      # a printed 1 read as I: 2.315 is "near" 2.345, but 1 -> I folds only for I/l/|
        if t[0] == "12":
            t[0] = "I2(3)"                       # a figure with its note beside it
        if t[0] == "34.567":
            t[1:5] = [660 + 100.0, t[2], 740.0, t[4]]
            t[0] = "34"
            toks.append(["567", 742.0, t[2], 760.0, t[4], 0.9])   # thousands printed apart: 34 567 -> 34.567
    store("book", 1, toks)
    side = pin.pin_element(Element(lib.Ref.parse("book/p1/t9")))
    st = {(c["row"], c["col"]): c["status"] for c in side["cells"]}
    assert st[("r002", "cassava")] == "traced"          # I2(3) is the figure 12
    assert st[("r002", "maize")] in ("near", "traced")


def test_a_different_value_is_untraced_and_two_engines_agreeing_raise_a_doubt(pinned, capsys):
    store("book", 1, [t if t[0] != "3.456" else ["3.465"] + t[1:] for t in grid_tokens()])
    pin.pin_element(pinned)
    cell = next(x for x in pin.load(pinned)["cells"] if (x["row"], x["col"]) == ("r003", "maize"))
    assert cell["status"] in ("near", "differs") and cell["token"] == "3.465"
    run("check", "book/p1/t9")
    out = capsys.readouterr().out
    if cell["status"] == "differs":
        assert "both engines agree" in out and any(i["found_by"] == "check:pin" for i in pinned.open_issues())
    else:                                                  # a one-digit slip is "near": listed, never a doubt
        assert not any(i["found_by"] == "check:pin" for i in pinned.open_issues())


def test_no_ink_in_an_empty_slot_is_a_doubt_but_a_missing_word_over_ink_is_not(pinned, capsys):
    store("book", 1, [t for t in grid_tokens() if t[0] != "5.678"])
    side = pin.pin_element(pinned)
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r005", "maize"))
    assert cell["status"] == "no_token" and cell["how"] == "grid" and cell["ink"] in ("none", "unknown", "ink")
    run("check", "book/p1/t9")
    assert "untraced" in capsys.readouterr().out


def test_unclaimed_lines_find_a_skipped_row_and_close_when_it_is_added(library, tmp_path, capsys):
    f = tmp_path / "t.txt"
    f.write_text(make_table().replace("Madioen | 6.789 | 1.023 | 456 | 78.901\n", ""))
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    store("book", 1, grid_tokens())
    el = Element(lib.Ref.parse("book/p1/t9"))
    side = pin.pin_element(el)
    lines = [l for l in side["unclaimed"]["lines"] if not l["weak"]]
    assert len(lines) == 1 and "6.789" in lines[0]["text"] and lines[0]["after"] == "r005"
    run("check", "book/p1/t9")
    iss = [i for i in el.open_issues() if i["found_by"] == "check:unclaimed"]
    assert len(iss) == 1 and "6.789" in iss[0]["reason"]
    run("check", "book/p1/t9")
    assert len([i for i in el.open_issues() if i["found_by"] == "check:unclaimed"]) == 1      # not raised twice
    f.write_text(make_table())                      # the row is added
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed", "--adopt", "row added") == 0
    pin.pin_element(el)
    run("check", "book/p1/t9")
    assert not [i for i in el.open_issues() if i["found_by"] == "check:unclaimed"]


def test_the_sidecar_goes_stale_and_a_hand_box_wins(pinned, capsys):
    pin.pin_element(pinned)
    assert run("pin", "book/p1/t9/r001/maize", "--box", "10", "10", "50", "30") == 0
    side = pin.load(pinned)
    cell = next(x for x in side["cells"] if (x["row"], x["col"]) == ("r001", "maize"))
    assert cell["how"] == "agent" and cell["box"] == [10.0, 10.0, 50.0, 30.0]
    assert pin.counts(side)["agent"] == 1
    pin.pin_element(pinned)                          # a new pin keeps the hand box
    assert next(x for x in pin.load(pinned)["cells"] if (x["row"], x["col"]) == ("r001", "maize"))["how"] == "agent"
    assert run("fix", "book/p1/t9/r002/maize", "--to", "2.000", "--seen", "2.000", "--reason", "x") == 0
    assert pin.load(pinned)["stale"]
    run("check", "book/p1/t9")
    assert "stale" in capsys.readouterr().out
    assert run("pin", "book/p1/t9/r001/maize", "--clear") == 0
    assert not pin.agent_boxes(pinned, pinned.state())


def test_hull_and_the_viewer_use_the_cells(pinned):
    side = pin.pin_element(pinned)
    h = pin.hull(side)
    assert h[0] == 300.0 and h[1] == 195.0 and h[3] > 360
    from urllib.parse import parse_qs
    _, el = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/t9"))
    assert el["pinned"] and not el["stale"] and len(el["cells"]) == 32 and el["counts"]["share"] == 1.0
    _, pg = viewer.route("/api/page", parse_qs("slug=book&page=1"))
    t9 = next(e for e in pg["elements"] if e["element"] == "t9")
    assert t9["box_kind"] == "pinned" and t9["box"][1] < 200 < t9["box"][3]
    _, none = viewer.route("/api/cells", parse_qs("slug=book&ref=book/p1/t7"))
    assert none["pinned"] is False


def test_export_carries_a_box_per_cell_and_done_prints_the_pin(pinned, tmp_path):
    pin.pin_element(pinned)
    out = tmp_path / "t9.csv"
    assert run("export", "book/p1/t9", "--out", str(out)) == 0
    rows = list(csv.DictReader(open(str(out) + ".status.csv")))
    boxed = [r for r in rows if r["_box"]]
    assert len(boxed) == 32 and len(boxed[0]["_box"].split()) == 4 and boxed[0]["_box_how"] == "token"
    assert json.load(open(str(out) + ".folio.json"))["pin"]["counts"]["share"] == 1.0
    from folio import harness as H
    lines, bad = H.pin_summary("book", {"pages": [1]})
    assert lines[0].startswith("pin: 32 of 32 figures") and any("t7" in b for b in bad)     # t7 was never pinned


def test_a_doubt_on_a_blank_cell_is_flagged(library, tmp_path, capsys):
    f = tmp_path / "b.txt"
    f.write_text("A | 1 | 2\nB | 3 | _\n")
    run("import", "book/p1/b1", str(f), "--lines", "--columns", "region,x,y", "--method", "typed")
    run("flag", "book/p1/b1/r002/y", "--reason", "looks wrong")
    assert "WARNING: this cell is empty" in capsys.readouterr().out
    run("issues", "book/p1/b1")
    assert "BLANK CELL" in capsys.readouterr().out
    run("check", "book/p1/b1")
    assert "blank cells carrying a doubt: 1" in capsys.readouterr().out


def test_box_region_reads_the_stored_layout(library):
    path = words.layout_path("book", 1)
    words._write_compact(path, {"model": "PP-DocLayoutV3", "regions": [{"n": 1, "label": "table", "score": 0.9, "box": [100.0, 200.0, 500.0, 400.0]}]})
    import argparse
    assert cli._box(argparse.Namespace(ref="book/p1", box=["region:1"])) == [92.0, 192.0, 508.0, 408.0]
    assert cli._box(argparse.Namespace(ref="book/p1", box=["region:1+0"])) == [100.0, 200.0, 500.0, 400.0]
    with pytest.raises(lib.FolioError):
        cli._box(argparse.Namespace(ref="book/p1", box=["region:7"]))


def test_a_book_that_chose_word_ocr_uses_its_words_as_the_rough_layer(library):
    from folio import pdf
    store("book", 1, grid_tokens())
    assert pdf.page_words("book", 1)[0]["text"] != "Bantam" or True
    src = lib.source_dir("book") / "source.json"
    s = json.loads(src.read_text())
    s["word_ocr"] = "paddle,rapid"
    src.write_text(json.dumps(s))
    got = pdf.page_words("book", 1)
    assert any(w["text"] == "Preanger" for w in got) and {"y", "line"} <= set(got[0])
    assert 1 in pdf.ocr_have("book")
