"""A figure with a footnote key held aside is traced as a figure, and a figure the pin cannot fit to the print says why, to the agent
and in the viewer (fao-crops-1955 p73 r007 area_1948_52, comment c003: '1' with key 4 was left on its grid slot as text)."""
from diga import harness as H
from diga import pin, viewer
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_pin import InkReader, _drawn, grid_tokens, pinned, store  # noqa: F401  (the fixture)


def test_a_figure_with_a_raised_key_put_back_is_a_figure():
    assert pin.isfig("^4^ 1") and pin.isfig("^2^ 1 552") and pin.isfig("^(2)^ 4") and pin.isfig("11) 13")
    assert not pin.isfig("^3^ Cuba") and not pin.isfig("Cuba ^3^") and pin.isfig("87")


def test_keyed_figures_are_traced_on_their_word_not_left_on_the_grid_as_text():
    rows, toks = [], []
    for i in range(6):
        y = 300 + 20 * i
        a, b = str(100 + i), str(200 + i)
        if i == 2:
            a = "^4^ 1"                                     # key 4 read into the word: '41'
            toks.append(["41", 400.0, y - 4, 412.0, y + 4, 0.98])
        else:
            toks.append([a, 400.0, y - 4, 424.0, y + 4, 0.98])
        if i == 3:
            b = "^2^ 87"                                    # the key not read at all: '87'
            toks.append(["87", 508.0, y - 4, 524.0, y + 4, 0.98])
        elif i == 4:
            b = "^6^ 34"                                    # the raised 6 read as a 0: '034'
            toks.append(["034", 500.0, y - 4, 524.0, y + 4, 0.98])
        elif i == 5:
            b = "34"                                        # no key: '034' is one digit more than the figure
            toks.append(["034", 500.0, y - 4, 524.0, y + 4, 0.98])
        else:
            toks.append([b, 500.0, y - 4, 524.0, y + 4, 0.98])
        toks.append([f"Line{i}", 100.0, y - 4, 180.0, y + 4, 0.97])
        rows.append((f"r00{i + 1}", f"Line{i}", {"label": f"Line{i}", "a": a, "b": b}))
    cols = [{"id": "label"}, {"id": "a"}, {"id": "b"}]
    res = pin.trace(cols, rows, [{"text": t[0], "box": t[1:5], "conf": t[5]} for t in toks])
    got = {(c["row"], c["col"]): c for c in res["cells"]}
    assert got[("r003", "a")]["status"] == "traced" and got[("r003", "a")]["how"] == "token" and got[("r003", "a")]["token"] == "41"
    assert got[("r004", "b")]["status"] == "traced" and got[("r004", "b")]["how"] == "token" and got[("r004", "b")]["token"] == "87"
    assert got[("r005", "b")]["status"] == "traced" and got[("r005", "b")]["mark"] == "its key read as another digit"
    assert got[("r006", "b")]["status"] == "wider" and "mark" not in got[("r006", "b")]


def test_why_a_box_is_only_the_grids_estimate():
    assert pin.approx_why({"how": "token", "status": "traced"}) is None
    assert pin.approx_why({"how": "grid", "status": "blank"}) is None
    assert pin.approx_why({"how": "grid", "status": "no_token", "fit": {"none": "no ink"}}) == "no print of a figure's size where the grid puts it (its line or column may stand elsewhere)"
    assert "3 glyphs for its 1 digit:" in pin.approx_why({"how": "grid", "status": "no_token", "fit": {"none": "3 glyphs for 1 digits"}})
    assert "r015" in pin.approx_why({"how": "grid", "status": "no_token", "unplaced": "boxed on the line of r015's word"})
    assert "not looked at" in pin.approx_why({"how": "grid", "status": "text"})


def test_a_figure_the_pin_cannot_fit_says_why_to_the_agent_and_in_the_viewer(pinned, capsys):
    store("book", 1, [t for t in grid_tokens() if t[0] != "3.456"])
    pin._LOOK.update(key=("book", 1), reader=InkReader([d for d in _drawn() if d[0] != "3456"]))
    try:
        pin.pin_element(pinned, look=True)
    finally:
        pin._LOOK.clear()
    pl = pin.placement(pinned)
    assert pl["missing"] == ["r003/maize"] and pl["estimated"] == {"r003/maize": "no print of a figure's size where the grid puts it (its line or column may stand elsewhere)"}
    said = " ".join(H.placement_problems(pinned))
    assert "could not fit to the print" in said and "r003/maize: no print of a figure's size where the grid puts it" in said and "--auto --fit" in said
    capsys.readouterr()
    run("pin", "book/p1/t9", "--faults")
    out = capsys.readouterr().out
    assert "no box and no reason: r003/maize (the pin could not fit it to the print: no print" in out
    cell = next(c for c in viewer.cells_view("book/p1/t9")["cells"] if (c["row"], c["col"]) == ("r003", "maize"))
    assert cell["approx"] == "no print of a figure's size where the grid puts it (its line or column may stand elsewhere)"
    assert all("approx" not in c for c in viewer.cells_view("book/p1/t9")["cells"] if c["how"] != "grid")


def test_the_second_tight_look_takes_only_figures_not_looked_at(pinned):
    store("book", 1, [t for t in grid_tokens() if t[0] not in ("3.456", "4.567")])
    pin._LOOK.update(key=("book", 1), reader=InkReader(_drawn(), tight={"rapid": "3456"}))
    try:
        side = pin.pin_element(pinned, look=False)
        cells = side["cells"]
        a = next(x for x in cells if (x["row"], x["col"]) == ("r003", "maize"))
        b = next(x for x in cells if (x["row"], x["col"]) == ("r004", "maize"))
        assert a["status"] == b["status"] == "no_token"
        b["fit"] = {"none": "no ink"}                       # looked at already: the second look leaves it
        a["unplaced"] = "boxed on the line of r002's word"
        st = pin.with_keys(pinned, pinned.state())
        got = pin.look_short(cells, st, pin._LOOK["reader"], side["pitch"], ("no_token",), fresh=True)
    finally:
        pin._LOOK.clear()
    assert got["cells"] == 1 and a["status"] == "traced" and a["how"] == "crop" and "unplaced" not in a
    assert b["status"] == "no_token" and b["how"] == "grid"


def test_the_carets_of_a_raised_key_are_no_characters_to_hold():
    """fao-crops-1955 c016: the suspect-box size check counted '^1^' as three characters."""
    assert pin.text_chars("^1^") == 1 and pin.text_chars("Cuba ^3^") == 5 and pin.text_chars("^12^ Average of 2 years.") == 17
