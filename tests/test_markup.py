"""R53: markup parser (plain from marked, spans, marks, math) and the reader's split of a marked answer."""
from diga import markup as M
from diga import readers


def test_plain_keeps_every_printed_character():
    assert M.plain("*Manado* (m,p)") == "Manado (m,p)"
    assert M.plain("**Totaal Nederl.-Indië**") == "Totaal Nederl.-Indië"
    assert M.plain("Tot. ^(1)^") == "Tot. (1)"
    assert M.plain("[Blousses]{.smallcaps}, y compris") == "Blousses, y compris"
    assert M.plain("[Bron]{.spaced}:") == "Bron:"
    assert M.plain("Quint^x^ métr.") == "Quintx métr."
    assert M.plain("H~2~O") == "H2O"
    assert M.plain("*1251*") == "1251"
    assert M.plain("V.-*F.*") == "V.-F."


def test_plain_text_is_left_alone():
    for s in ["1251", "Belgique 2)", "74.761 *", "*", "**", "*) 12 *)", "US$ 3", "$ 5", "a * b", "In % van—of—Nederl.-Indië",
              "[a] b", "x^", "2 ^ 3", "Kenya 13)"]:
        assert M.plain(s) == s, s
        assert not M.has_markup(s), s


def test_escapes():
    assert M.plain(r"5 \* 3") == "5 * 3"
    assert M.plain(r"\*not italic\*") == "*not italic*"
    assert M.plain(M.escape("a*b*c^d^")) == "a*b*c^d^"


def test_nesting_and_spans():
    assert M.plain("**Tot. ^(1)^**") == "Tot. (1)"
    assert M.spans("**Tot. ^(1)^**") == [("bold", "Tot. (1)"), ("sup", "(1)")]
    assert M.spans("*Outer* **Provinces**") == [("italic", "Outer"), ("bold", "Provinces")]
    assert M.spans("*[Total]{.smallcaps}*") == [("italic", "Total"), ("smallcaps", "Total")]
    assert M.plain("**bold *and italic* inside**") == "bold and italic inside"


def test_math_keeps_its_source():
    assert M.plain("Area $\\pi r^2$ m^2^") == "Area \\pi r^2 m2"
    assert M.spans("$x_1 + x^2$") == [("math", "x_1 + x^2")]
    assert M.plain("$\\frac{a}{b}$") == "\\frac{a}{b}"


def test_marks_are_raised_keys_with_their_place():
    ms = M.marks("Tot. ^(1)^")
    assert ms == [{"mark": "(1)", "start": 5, "end": 8}]
    assert M.plain("Tot. ^(1)^")[5:8] == "(1)"
    assert [m["mark"] for m in M.marks("^2)^ 20.217 and ^*^ x^a)^")] == ["2)", "*", "a)"]
    assert M.marks("H~2~O *italic*") == []
    assert M.marks("^Nat.^") == []


def test_agrees_with_a_value_whose_key_was_set_apart():
    assert M.agrees("*1251*", "1251")
    assert M.agrees("*1 251*", "1251")
    assert M.agrees("^2)^ 20.217", "20.217")
    assert not M.agrees("*1251*", "1257")


def test_reader_splits_a_marked_answer():
    names, rows, mnames, marked = readers.demark(["Residenties", "*Area* ^(1)^", "1939"],
                                                 [["*Manado* (m,p)", "*1251*", "1197"], ["**Totaal**", "**2448**", ""]])
    assert names == ["Residenties", "Area (1)", "1939"]
    assert rows == [["Manado (m,p)", "1251", "1197"], ["Totaal", "2448", ""]]
    assert mnames == [None, "*Area* ^(1)^", None]
    assert marked == [{0: "*Manado* (m,p)", 1: "*1251*"}, {0: "**Totaal**", 1: "**2448**"}]
    cols, rws = readers.table(names, rows)
    readers.attach_marked(cols, rws, mnames, marked)
    assert cols[1]["marked"] == "*Area* ^(1)^" and "marked" not in cols[0]
    assert rws[0]["marked"] == {cols[0]["id"]: "*Manado* (m,p)", cols[1]["id"]: "*1251*"}


# ---- storage round trip: reading -> state -> correction -> viewer JSON ---------------------------------------------------------

from diga import lib, viewer  # noqa: E402
from diga.element import Element  # noqa: E402
from test_diga import library, run  # noqa: E402,F401  (the fixture)


def _read_marked(monkeypatch):
    answer = {"columns": ["Residenties", "*Area* ^(1)^", "Tot."],
              "rows": [["*Bantam* (p)", "*120*", "^2)^ 30"], ["Batavia", "200", "45"], ["**West-Java**", "**320**", "**75**"]]}
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (answer, {"model": "fake", "usage": None}))
    with readers.markup_on(True):
        cols, rows, method, notes = readers.read("vlm", "book", 1, "table")
    el = Element(lib.Ref.parse("book/p1/t9"))
    el.add_reading("table", cols, rows, method, "test")
    return el, cols


def test_a_marked_reading_is_stored_and_plain_values_are_unchanged(library, monkeypatch):
    el, cols = _read_marked(monkeypatch)
    st = el.state()
    area, tot = cols[1]["id"], cols[2]["id"]
    assert st["rows"]["r001"] == {cols[0]["id"]: "Bantam (p)", area: "120", tot: "30"}       # key set apart as before, plain values
    assert el.reading(st["base"])["method"]["markup"] == "markup-1"
    assert st["marked"][("r001", area)] == "*120*" and ("r001", tot) not in st["marked"]
    assert el.keys(st)[("r001", tot)] == "^2)^"             # a raised key is set apart in the markup it was written in
    assert ("r002", area) not in st["marked"]                                                 # ordinary type: nothing kept
    assert st["columns"][1]["marked"] == "*Area* ^(1)^" and st["columns"][1]["name"] == "Area (1)"
    # a correction drops the old formatting unless what was seen is written with it
    assert run("fix", f"book/p1/t9/r001/{area}", "--to", "126", "--expect", "120", "--seen", "126", "--reason", "x") == 0
    assert ("r001", area) not in el.state()["marked"]
    assert run("fix", f"book/p1/t9/r003/{area}", "--to", "321", "--expect", "320", "--seen", "**321**", "--reason", "x") == 0
    assert el.state()["marked"][("r003", area)] == "**321**"
    rows = {r["id"]: r for r in viewer.element_view("book/p1/t9")["rows"]}
    assert rows["r003"]["marked"][area] == "**321**" and "marked" not in rows["r002"]
    assert viewer.element_view("book/p1/t9")["columns"][1]["marked"] == "*Area* ^(1)^"


def test_old_elements_have_no_markup(library):
    st = Element(lib.Ref.parse("book/p1/t7")).state()
    assert st["marked"] == {} and not any("marked" in r for r in viewer.element_view("book/p1/t7")["rows"])


def test_a_class_written_otherwise_is_still_taken_off():
    assert M.plain("[Java]{.italics} en—*and*—Madoera") == "Java en—and—Madoera"          # Indisch p346, markup trial
    assert M.spans("[Java]{.italics}") == [("italic", "Java")]
    assert M.plain("[x]{.weird}") == "x" and M.spans("[x]{.weird}") == [("weird", "x")]
    assert M.plain("[a] {.b}") == "[a] {.b}"


def test_a_markdown_escape_in_the_answer_is_not_a_broken_json(monkeypatch):
    raw = '{"columns": ["a", "b"], "rows": [["Tot.", "^\\*^ 5"]]}'
    monkeypatch.setattr(readers, "_post", lambda req: {"content": [{"type": "text", "text": raw}], "model": "m"})
    monkeypatch.setenv("DIGA_VLM_KEY", "k")
    got, _ = readers._ask(b"", "p")
    assert got["rows"] == [["Tot.", "^\\*^ 5"]] and M.plain(got["rows"][0][1]) == "* 5"
