"""R108: `dig-a crossread` asks the readers about cells, as text, and the runner counts the pictures an agent opened. No model and no
OCR engine runs here: the two readers are replaced."""
import json
from pathlib import Path

import pytest

from diga import cli, crossread as X, harness as H, numfmt, progress as P, runner
from diga.element import Element
from diga.lib import Ref

from test_runner import as_agent, book, ready, result_line  # noqa: F401  (the fixture)

MAPPAS = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})


# ---- comparing readings ---------------------------------------------------------------------------------------------------------

def test_key_keeps_digits_and_held_marks_and_tells_dashes_from_blanks():
    assert X.key("1 795 080") == X.key("1.795.080") == "1795080"
    assert X.key("4 ?40 703") == "4?40703"
    assert X.key("723[(102)]") == "723"                 # what dig-a holds apart is not the figure
    assert X.key("11) 13") == "13"                      # a footnote key printed before the figure
    assert X.key("—") == X.key("...") == X.key("-") == "-"
    assert X.key("") == ""


def test_a_cifrao_read_as_a_digit_or_a_letter_is_the_same_figure():
    # Mappas p62 mappa r013/valor_pais, measured: stored '117.658$224'; the reader took the cifrão for a 'D'; the digits agree, the mark itself is not confirmed
    assert X.same("117.658$224", "117.658D224", MAPPAS)
    assert X.same("4.537$060", "4.5378060", MAPPAS)       # p10 resumo: the cifrão read as an 8
    assert X.same("958$200", "958200", MAPPAS)            # the mark left out
    assert not X.same("4.537$060", "4.5378069", MAPPAS)   # another last digit is another figure
    assert not X.same("250.600$312", "250.6908312", MAPPAS)
    assert not X.same("117.658$224", "117.6588224")       # a book that declares no such mark: digits must agree


def test_an_agree_through_a_stand_in_for_the_mark_says_the_mark_is_not_confirmed():
    # the reader took the cifrão for a 'D' (and the OCR for an '8'); the digits agree, the mark itself is not confirmed
    v, why = X.judge("117.658$224", {"text": "117.658D224", "sure": True}, {"paddle": "117.6588224"}, {}, fmt=MAPPAS)
    assert v == "agree" and why.startswith("digits agree; the reader gave '8' or 'D' where the book prints its mark (not confirmed)")
    assert X.stand_in("117.658$224", "117.658D224", MAPPAS) == "D"
    assert X.stand_in("958$200", "958200", MAPPAS) == ""                  # the mark left out
    # one reader gives the mark itself: confirmed, a plain AGREE
    v, why = X.judge("117.658$224", {"text": "117.658$224", "sure": True}, {"paddle": "117.6588224"}, {}, fmt=MAPPAS)
    assert v == "agree" and "not confirmed" not in why
    assert X.stand_in("117.658$224", "117.658$224", MAPPAS) is None
    assert X.stand_in("1.795.080", "1.795.080", MAPPAS) is None           # a figure with no mark: nothing to confirm


DECIMAL_COMMA = numfmt.declared({"numbers": {"decimal": ","}})


@pytest.mark.parametrize("stored, printed, fmt", [
    ("8.37", "837", DECIMAL_COMMA),           # tabgencom-fr-1928-p1 p71 imp r034/c03
    ("55,8", "-55,8", numfmt.declared({"numbers": {"decimal": ",", "none": ["—", "-"]}})),   # indisch-verslag-1940 p225 t135 r004/total
    ("813.6", "813,6", DECIMAL_COMMA),        # iia-1938-39 p418 t115 r016/c08
    ("1,050", "1.050", DECIMAL_COMMA),        # iia-1938-39 p345 t86 r008/c03
    ("730,7)", "(730,7)", DECIMAL_COMMA),     # a parenthesis opened before the figure
    ("*10.9", "10.9", None),                  # fao-crops-1949: a star printed before the figure, or not
    ("1.062.608\n982.916", "1.062.608\n— 982.916", None),    # anuario-es-1943: the sign of a figure's second line
])
def test_a_point_a_comma_or_a_sign_that_differs_is_a_look(stored, printed, fmt):
    # judge 20261120T113307-judge-cb15: with both families reading the print right, a stored value that differs from it only in a
    # point, a comma, their place or the sign came out AGREE; it is a LOOK, and the corrected value agrees
    both = ({"text": printed, "sure": True}, {"paddle": printed, "rapid": printed})
    v, why = X.judge(stored, *both, {}, fmt=fmt)
    assert v == "look" and "point, a comma" in why
    assert X.judge(printed, *both, {}, fmt=fmt)[0] == "agree"


def test_letters_count_in_a_cell_of_words_with_a_figure():
    # R108 second judge: 'Vénésucla 1)' and 'Cameroon français 1)' agreed with the corrected print, digits alone compared
    both = lambda printed: ({"text": printed, "sure": True}, {"paddle": printed, "rapid": printed})
    assert X.judge("Vénésucla 1)", *both("Vénézuéla 1)"), {})[0] == "look"
    assert X.judge("Cameroun français 1)", *both("Cameroun français 1)"), {})[0] == "agree"
    assert X.judge("Cameroon français 1)", *both("Cameroun français 1)"), {})[0] == "look"
    assert X.judge("Inde 14", *both("Inde 14)"), {})[0] == "agree"         # a key's closing parenthesis is notation, not a letter
    assert X.agrees("117.658$224", "117.658D224", MAPPAS)                  # the reader took the cifrão for a 'D'; the digits agree, the mark itself is not confirmed


def test_fractions_and_raised_digits_are_characters_of_the_figure():
    # Indisch p351 t253: '0,05¹/₈' printed 0,05¹/₄; Mappas: '2½' against '2¼'
    both = lambda printed: ({"text": printed, "sure": True}, {"paddle": printed, "rapid": printed})
    assert X.judge("0,05¹/₈", *both("0,05¹/₄"), {}, fmt=DECIMAL_COMMA)[0] == "look"
    assert X.judge("0,05¹/₄", *both("0,05¹/₄"), {}, fmt=DECIMAL_COMMA)[0] == "agree"
    assert X.judge("2½", *both("2¼"), {})[0] == "look"
    assert X.agrees("16½", "16 1/2") and not X.agrees("16½", "1612")
    assert X.key("31¹") != X.key("311")                                    # a raised digit is not a digit of the line


def test_a_fraction_written_small_or_plain_is_one_figure():
    # Indisch 1940 p360 t265 (run 20261123T154511-XII-1-a): crossread said LOOK on every fraction cell; as the readers answered there
    v, why = X.judge("50 1/4", {"text": "50¹/₄", "sure": True}, {"paddle": "501/4", "rapid": "501/4"}, {}, fmt=DECIMAL_COMMA)
    assert v == "agree", why                                                # r002/japan_laagste_lowest
    v, why = X.judge("1,85 3/4", {"text": "1,85³/₄", "sure": True}, {"paddle": "1,85³/4", "rapid": "853"}, {}, fmt=DECIMAL_COMMA)
    assert v == "look" and "1,85³/₄" not in why and "1,85³/4" not in why   # r003/new_york: only rapid's '853' is another reading
    assert X.agrees("100 1/8", "100¹/₈") and X.agrees("100 1/8", "1001/8") and X.agrees("92 3/4", "92¾") and X.agrees("1/2", "½")
    assert X.agrees("1/2", "¹⁄₂") and X.agrees("7 1/2", "7 1⁄2")
    v, why = X.judge("102 3/8", {"text": "102³/₄", "sure": True}, {"paddle": "1023/8"}, {}, fmt=DECIMAL_COMMA)
    assert v == "look" and "102³/₄" in why                                  # r003/zicht_op: another fraction is another figure
    assert numfmt.fold_fractions("8¹ 3") == "8¹ 3"                          # a raised key with no slash stays a key


def test_spacing_alone_is_no_difference():
    assert X.agrees("1446.1", "1 446.1") and X.agrees("1 795 080", "1795 080")
    assert X.agrees("4.537$060", "4.5378060", MAPPAS) and not X.agrees("4.537$060", "4,5378060", MAPPAS)


# ---- the verdict ----------------------------------------------------------------------------------------------------------------

def test_both_families_on_the_stored_figure_agree_and_anything_else_is_a_look():
    ok = X.judge("1 795 080", {"text": "1 795 080", "sure": True}, {"paddle": "1 795 080", "rapid": ""}, {})
    assert ok[0] == "agree"
    v, why = X.judge("133", {"text": "138", "sure": True}, {"paddle": "138", "rapid": "138"}, {})
    assert v == "look" and "138" in why
    v, why = X.judge("6 188", {"text": "6 188", "sure": True}, {"paddle": "6 138", "rapid": "6 188"}, {})
    assert v == "look" and "paddle" in why                  # one OCR engine reads other digits
    v, why = X.judge("6 188", {"text": "6 188", "sure": False}, {"paddle": "6 188"}, {})
    assert v == "look" and "not sure" in why
    v, why = X.judge("6 188", {"error": "busy"}, {"paddle": "6 188"}, {})
    assert v == "look" and "no answer" in why
    v, why = X.judge("6 188", {"text": "6 188", "sure": True}, {"paddle": "", "rapid": ""}, {})
    assert v == "look" and "nothing" in why
    v, why = X.judge("6 1?8", {"text": "6 1?8", "sure": True}, {"paddle": "6 1?8"}, {})
    assert v == "look" and "held" in why
    v, _ = X.judge("6 188", {"text": "6 188", "sure": True}, {"paddle": "6 188"}, {}, own_box=False)
    assert v == "look"
    # IIA 1938-39 p389 r036/c10, measured: a figure slid from the next line ('2,5', printed blank) was read back from a grid slot
    # that sits on that line: a figure placed only by its slot is a look; a dash in a slot is not
    v, why = X.judge("2,5", {"text": "2,5", "sure": True}, {"paddle": "2,5"}, {}, slot=True)
    assert v == "look" and "slot" in why
    assert X.judge("-", {"text": "—", "sure": True}, {"paddle": ""}, {}, slot=True)[0] == "agree"


def test_a_digit_the_books_corrections_often_found_misread_is_still_a_look(book, monkeypatch):
    monkeypatch.setattr(X, "LOOKALIKE_MIN", 10)
    # Mappas p226 r015/valor_pais, measured: printed 22$900, every reader read 22$000 as the first reading did; the book's own
    # corrections replaced a 0 113 times out of 182 one-digit corrections
    looks = {"0": [("9", 62), ("6", 59)]}
    reads = ({"text": "22.000", "sure": True}, {"paddle": "22000", "rapid": "22000"})
    assert X.judge("22$000", *reads, {}, fmt=MAPPAS)[0] == "agree"
    v, why = X.judge("22$000", *reads, {}, fmt=MAPPAS, lookalikes=looks)
    assert v == "look" and "0→9 62" in why
    assert X.judge("1.475$118", {"text": "1.475$118", "sure": True}, {"paddle": "1.475$118"}, {}, fmt=MAPPAS, lookalikes=looks)[0] == "agree"
    # learnt from the book's own correct events: one-digit changes only
    assert X.lookalikes("book") == {}                    # nothing corrected in the fixture book yet
    el = Element(Ref.parse("book/p1/t7"))
    for i in range(12):                                   # 120 -> 126 -> 120 …: six 0→6 and six 6→0
        now = el.state()["rows"]["r001"]["maize"]
        el.correct("r001", "maize", "126" if now == "120" else "120", "test", "test", "seen")
    for _ in range(4):                                    # a held digit and a dropped digit are not look-alikes
        el.correct("r002", "maize", "2?0", "test", "test", "seen")
        el.correct("r002", "maize", "20", "test", "test", "seen")
    assert X.lookalikes("book") == {}                    # 6 of each: under LOOKALIKE_MIN
    for i in range(8):
        now = el.state()["rows"]["r001"]["maize"]
        el.correct("r001", "maize", "126" if now == "120" else "120", "test", "test", "seen")
    assert X.lookalikes("book") == {"0": [("6", 10)], "6": [("0", 10)]}


def test_the_arithmetic_favours_a_reading_or_says_a_sum_through_the_cell_fails():
    cols = ["n", "m", "k"]
    body = {"r001": ("a", 120, 7, 31), "r002": ("b", 200, 9, 45), "r003": ("c", 80, 3, 12), "r004": ("Total", 400, 19, 88)}
    st = {"kind": "table", "columns": [{"id": "label"}] + [{"id": c} for c in cols],
          "rows": {r: {"label": v[0], **{c: str(x) for c, x in zip(cols, v[1:])}} for r, v in body.items()},
          "roles": {}, "spans": {}, "header": [], "issues": {}}
    st["rows"]["r002"]["n"] = "280"                       # misread: 200 printed
    sums = X.arithmetic(st, "r002", "n", ["280", "200"], None)
    assert sums["280"] > sums["200"] and sums[X.HELD] <= sums["200"]
    v, why = X.judge("280", {"text": "280", "sure": True}, {"paddle": "280"}, sums)
    assert v == "look" and "favours '200'" in why
    only = X.arithmetic(st, "r002", "n", ["280"], None)  # nobody read another value: the failing sum through the cell still says look
    v, why = X.judge("280", {"text": "280", "sure": True}, {"paddle": "280"}, only)
    assert v == "look" and "does not close" in why


def _desc(text, **k):
    d = {"text": text, "marks": [], "unclear": [], "kind": "print", "left": "", "right": "", "above": "", "below": "",
         "on_line": True, "rule": False, "sure": 1.0}
    d.update(k)
    return {"text": X.as_read(d), "desc": d, "sure": (d["sure"] or 0) >= X.SURE}


def test_a_description_sends_to_look_what_an_agent_would_open_the_picture_for():
    ocr = {"paddle": "8", "rapid": "8"}
    assert X.judge("8", _desc("8"), ocr, {})[0] == "agree"
    # Indisch 1940, measured: '8' stored, the print has a bracketed count beside it, which the description gives as a mark
    v, why = X.judge("8", _desc("8", marks=[{"text": "(1)", "side": "right", "raised": False}]), ocr, {})
    assert v == "look" and "'(1)'" in why
    assert X.judge("8[(1)]", _desc("8", marks=[{"text": "(1)", "side": "right", "raised": False}]), {"paddle": "8(1)"}, {})[0] == "agree"
    # a raised key left of the figure, as the description gives it: '2) 8.1' (FAO 1949 p55 r011), stored with the key run in
    d = _desc("8.1", marks=[{"text": "2)", "side": "left", "raised": True}])
    assert d["text"] == "^2)^ 8.1"          # raised, in the markup, with the bracket the description gives
    assert X.judge("28.1", d, {"paddle": "28.1"}, {})[0] == "look"
    assert X.judge("2) 8.1", d, {"paddle": "8.1"}, {})[0] == "agree"
    assert X.judge("2) 8.1", _desc("8.1"), {"paddle": "8.1"}, {})[0] == "look"        # the stored key the reader does not see
    assert X.judge("7", _desc("7", marks=[{"text": "*)", "side": "right", "raised": True}]), {"paddle": "7"}, {}, apart="*)")[0] == "agree"
    for k, frag in ((dict(unclear=[{"at": 0, "could_be": ["3", "5"], "why": "faint"}]), "could be 3/5 (faint)"),
                    (dict(kind="pencil"), "not print: pencil"), (dict(on_line=False), "off its line"), (dict(rule=True), "rule crosses"),
                    (dict(sure=0.6), "certainty is 0.6")):
        v, why = X.judge("8", _desc("8", **k), ocr, {})
        assert v == "look" and frag in why, (k, why)
    v, why = X.judge("13", _desc("7", above="13"), {"paddle": "7"}, {})
    assert v == "look" and "line above prints" in why


# ---- the command --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def readers_replaced(monkeypatch):
    """The vision model reads '128' everywhere, the OCR reads what each test sets; every cell has a box."""
    said = {"ocr": "120"}
    monkeypatch.setattr(X, "cell_box", lambda el, st, row, col, side=None: ([100, 100, 200, 120], "its word"))
    monkeypatch.setattr(X, "ask_vlm", lambda slug, page, crop, frame, provider=None, describe=True: {"text": "128", "sure": True, "sec": 0.1, "tokens": 9})
    monkeypatch.setattr(X, "ask_ocr", lambda slug, page, crops, reader=None, cells=None: ([{"paddle": said["ocr"], "rapid": ""} for _ in crops],
                                                                                           {"sec": 0.1, "failed": {}}))
    return said


def test_crossread_prints_one_verdict_a_cell_and_writes_nothing(book, readers_replaced, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    before = el.log.read_text()
    assert cli.main(["crossread", "book/p1/t7/r001/maize", "r002/maize"]) == 0
    out = capsys.readouterr().out
    assert "LOOK  book/p1/t7/r001/maize" in out and "vision model reads '128'" in out
    assert "LOOK  book/p1/t7/r002/maize" in out
    assert "2 cells: 0 agree, 2 to look at" in out and "2 vision-model calls" in out
    assert el.log.read_text() == before                   # read-only
    readers_replaced["ocr"] = "128"
    assert cli.main(["crossread", "book/p1/t7/r001", "--json"]) == 0      # a row: its figures
    got = json.loads(capsys.readouterr().out)
    assert [g["ref"] for g in got] == ["book/p1/t7/r001/maize"] and got[0]["vlm"]["text"] == "128"


def test_crossread_counts_the_looks_a_sum_settles(book, readers_replaced, monkeypatch, capsys):
    # c273: the LOOK lines said 'arithmetic settles it … No look is needed' one by one, and the count put them all 'to look at'
    from diga import aligned

    class Fake:
        table = True
        def cell(self, row, col, reads):
            return {"row": row}
        def lines(self, ev):
            return (["arithmetic settles it: 120 closes and no other value named does. No look is needed: …"] if ev["row"] == "r001"
                    else ["sum r001..r003 = r004: closes with none of the values named"])
    monkeypatch.setattr(aligned, "evidence", lambda el: Fake())
    assert cli.main(["crossread", "book/p1/t7/r001/maize", "r002/maize"]) == 0
    out = capsys.readouterr().out
    assert "2 cells: 0 agree, 2 to look at" in out
    assert "of the 2 to look at, 1 need no look: a sum of their table settles them" in out
    assert "dig-a readings book/p1/t7 --settle-strong --apply" in out

    class Unsettled(Fake):
        def lines(self, ev):
            return ["sum r001..r003 = r004: closes with none of the values named"]
    monkeypatch.setattr(aligned, "evidence", lambda el: Unsettled())
    assert cli.main(["crossread", "book/p1/t7/r001/maize", "r002/maize"]) == 0
    out = capsys.readouterr().out
    assert "2 to look at" in out and "need no look" not in out and "--settle-strong" not in out


def test_crossread_is_a_reading_command_inside_a_run_and_refuses_an_element_without_open(book, readers_replaced, capsys):
    assert "crossread" in runner.READ_ONLY
    assert cli.main(["crossread", "book/p1/t7"]) == 1
    assert "--open" in capsys.readouterr().err
    assert cli.main(["crossread", "book/p1/t7", "--open"]) == 0           # nothing held or doubted
    assert "no cells" in capsys.readouterr().out


def test_crossread_on_a_region_compares_the_two_families_text(book, monkeypatch, capsys):
    from diga import readers, words

    class Reader:
        def __init__(self, slug, page, **k):
            self.failed = {}

        def read(self, boxes, white=0.0):
            return [{"paddle": [{"text": "Table 7", "box": [10, 10, 50, 20]}], "rapid": [{"text": "Tablc 7", "box": [10, 10, 50, 20]}]}]

        def close(self):
            pass
    monkeypatch.setattr(words, "CropReader", Reader)
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=0: ({"lines": ["Table 7"], "sure": True}, {"model": "m"}))
    assert cli.main(["crossread", "book/p1", "--box", "50", "50", "500", "150"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("AGREE book/p1") and "vlm: Table 7" in out and "rapid: Tablc 7" in out


# ---- counting the looks (R108) ----------------------------------------------------------------------------------------------------

def _transcript(folder: Path, pictures: int, views: int, crossreads: int) -> None:
    lines = [json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"})]
    for i in range(views):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": f".venv/bin/dig-a view book/p1/t7/r00{i}/maize --dpi 500"}}]}}))
    for _ in range(crossreads):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "dig-a crossread book/p1/t7/r001/maize r002/maize"}}]}}))
    for _ in range(pictures):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/x.png"}}]}}))
        lines.append(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": [{"type": "image", "source": {"type": "base64", "data": "AAAA"}}]}]}}))
    lines.append(result_line())
    (folder / "transcript.jsonl").write_text("\n".join(lines) + "\n")


def test_book_runs_are_told_to_ask_the_readers_first():
    unit = runner.rules({"kind": "unit", "slug": "book", "unit": "t7", "id": "r1", "model": "sonnet", "by": "x", "dir": "/tmp/r1"})
    assert "dig-a crossread" in unit and "R108" in unit and "contact sheet" in unit
    tool = runner.rules({"kind": "tool", "slug": None, "unit": None, "id": "r2", "model": "opus", "by": "x", "dir": "/tmp/r2"})
    assert "dig-a crossread" not in tool


def test_read_transcript_counts_pictures_views_and_crossreads(tmp_path):
    _transcript(tmp_path, pictures=3, views=2, crossreads=1)
    t = runner.read_transcript(tmp_path / "transcript.jsonl")
    assert t["looks"] == {"pictures": 3, "views": 2, "crossreads": 1}


def test_a_run_records_its_looks_and_runs_and_progress_show_them(book, tmp_path, capsys):
    ready()

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            (folder / "report.md").write_text("did it\nharness: nothing")
            assert cli.main(["harness", "done", "book", "t7", "--report", str(folder / "report.md")]) == 0
        _transcript(folder, pictures=4, views=3, crossreads=2)
        return 0
    assert runner.run_one("book", "t7", launcher=agent, say=lambda *a: None) == 0
    done = [e for e in H.events("book") if e["event"] == "done"]
    run = runner.find_run(done[-1]["run"])
    assert run["looks"] == {"pictures": 4, "views": 3, "crossreads": 2}
    capsys.readouterr()
    assert cli.main(["harness", "runs", "book"]) == 0
    assert "pics 4 xr 2" in capsys.readouterr().out
    assert P.run_pictures("book", run["id"]) == 4
    F = P.facts("book")
    assert [u["pictures"] for u in F["units"]] == [4]
    # a run that ended before looks were recorded: counted from its transcript once, kept in the book's cache
    rj = Path(run["dir"]) / "run.json"
    old = json.loads(rj.read_text())
    old.pop("looks")
    rj.write_text(json.dumps(old))
    assert P.run_pictures("book", run["id"]) == 4
