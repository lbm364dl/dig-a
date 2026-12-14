"""R72: a text's blocks (paragraphs, headings …) from the reading, the page's layout or the print's typography; rows the walk loses
are placed by what they spell; a word run over two rows is cut; a table's box standing in running text is suspect."""
from diga import lines, paras, pin


def tok(text, x0, y0, x1, y1, engines=("paddle", "rapid")):
    return {"text": text, "box": [x0, y0, x1, y1], "conf": 0.9, "engines": list(engines)}


def line(words, x, y, w=12, h=8, **kw):
    out = []
    for t in words.split():
        out.append(tok(t, x, y, x + w * len(t) / 2, y + h, **kw))
        x += w * len(t) / 2 + 6
    return out


def test_rows_grouped_by_layout_regions_then_by_type():
    """Mulhall 1899 pdf 647, left column: three lines of a paragraph, a centred heading, two more lines; then lines no region holds."""
    rows = ["r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9"]
    boxes = {"r1": [91, 110, 487, 122], "r2": [91, 122, 487, 130], "r3": [92, 134, 174, 144], "r4": [232, 152, 350, 158],
             "r5": [108, 163, 488, 172], "r6": [92, 176, 145, 183],
             "r7": [108, 300, 488, 309], "r8": [92, 312, 300, 320], "r9": [108, 324, 488, 333]}
    types = {"r7": {"align": "full", "indent_em": 0.9}, "r8": {"align": "left", "indent_em": 0.0}, "r9": {"align": "full", "indent_em": 0.9}}
    regions = [{"n": 4, "label": "text", "box": [86, 107, 492, 145]}, {"n": 6, "label": "figure_title", "box": [226, 147, 354, 160]},
               {"n": 7, "label": "text", "box": [89, 161, 491, 186]}, {"n": 8, "label": "table", "box": [89, 188, 490, 290]}]

    class El:
        class ref:
            slug, page, element = "b", 1, "cL"

        def reading(self, rid):
            return {"method": {"reader": "import"}}
    st = {"kind": "text", "columns": [{"id": "text"}], "base": "x", "roles": {}, "boxes": {},
          "rows": {r: {"text": t} for r, t in zip(rows, ["since 1880. It is", "of Belgian operatives to avoid mili-", "tary service.", "UNITED STATES",
                                                         "The census of 1890 compares", "thus:-", "The class of children", "a notable rise.", "As a general rule"])}}
    placed = {"blocks": {r: {"box": boxes[r], "type": types.get(r, {})} for r in rows}}
    bl = paras.blocks(El(), st, placed, regions)
    assert [(b["rows"], b["role"], b["how"]) for b in bl] == [
        (["r1", "r2", "r3"], "paragraph", "layout"), (["r4"], "heading", "layout"), (["r5", "r6"], "paragraph", "layout"),
        (["r7", "r8"], "paragraph", "type"), (["r9"], "paragraph", "type")]          # r9: after a line that stops short, and indented
    assert bl[0]["text"] == "since 1880. It is of Belgian operatives to avoid military service."        # the broken word joined
    assert bl[0]["box"] == [91, 110, 487, 144] and bl[1]["label"] == "figure_title"
    assert paras.counts(bl) == {"paragraph": 4, "heading": 1}
    assert paras.join(["well-", "Known", "3-", "b"]) == "well- Known 3- b"          # a hyphen before a capital, or after a figure, stays


def test_a_word_over_two_rows_is_cut_and_each_row_gets_its_part():
    """Crockett 1896 pdf 69: the heading '62. … Two Angles.' runs into its paragraph '— Let x …' and one engine read 'Angles.—Let'."""
    rows = [("b12", "62. Sine of Two Angles."), ("b13", "— Let x and y be the angles")]
    toks = [tok("Two", 670, 440, 722, 452), tok("Angles.—Let", 737, 439, 919, 455, engines=("paddle",)), tok("and", 100, 460, 130, 470)]
    cut = lines.split_across(toks, rows)
    assert [t["text"] for t in cut] == ["Two", "Angles.", "—Let", "and"]
    assert cut[1]["box"][2] == cut[2]["box"][0] and 840 < cut[2]["box"][0] < 870
    assert lines.split_across([tok("Angles.", 1, 1, 9, 9)], rows)[0]["text"] == "Angles."      # a word of one row is left whole


def test_rows_the_walk_lost_are_placed_by_what_they_spell():
    """A page of two columns read across: the walk follows the left column and loses the right one; each lost row is found on the
    printed line that spells it, in either engine's reading; a row printed alike in two places is not placed by its words alone."""
    left = line("The capital value of house property", 100, 100) + line("compares with population as follows", 100, 112)
    right = line("Considering merely the weight of food", 560, 100, engines=("paddle",)) + line("Considering merely the welght of f0od", 560, 100, engines=("rapid",)) \
        + line("appears that one farming hand", 560, 112)
    twice = line("AGRICULTURE", 120, 60) + line("AGRICULTURE", 600, 60)
    toks = left + right + twice
    rows = [("r1", "Considering merely the weight of food"), ("r2", "appears that one farming hand"), ("r3", "AGRICULTURE")]
    got = lines.locate(rows, toks, 8.0)
    assert got["r1"] and all(t["box"][0] >= 560 for t, _, _ in got["r1"]) and {t["engines"][0] for t, _, _ in got["r1"]} == {"paddle"}
    assert got["r2"] and min(t["box"][1] for t, _, _ in got["r2"]) == 112
    assert not got["r3"]            # printed alike in two places, one row: spelling cannot say which


def test_text_in_two_columns_is_found_by_what_it_spells():
    """Mulhall 1899 pdf 28 (two columns, the reading gave no places): each paragraph inside its own column, whatever the line says across."""
    L = line("The values of these crops in 1887 were", 90, 260) + line("thus made up", 90, 272)
    R = line("According to Mr. Spallart the average", 515, 260) + line("values of grain in 1878-81 throughout", 515, 272)
    rows = [("a", "The values of these crops in 1887 were thus made up"), ("b", "According to Mr. Spallart the average values of grain in 1878-81 throughout")]
    got = lines.locate(rows, L + R, 8.0)
    assert got["a"] and max(t["box"][2] for t, _, _ in got["a"]) < 500 and len({t["box"][1] for t, _, _ in got["a"]}) == 2
    assert got["b"] and min(t["box"][0] for t, _, _ in got["b"]) >= 515 and len({t["box"][1] for t, _, _ in got["b"]}) == 2


def test_a_table_box_in_running_text_is_suspect(monkeypatch):
    """Mulhall 1899 pdf 647, 'Tons Yearly of Food': the header's words were found in the paragraph above the table ('of food')."""
    regions = [{"n": 16, "label": "text", "box": [93, 622, 496, 748]}, {"n": 19, "label": "table", "box": [95, 751, 493, 923]},
               {"n": 18, "label": "table", "box": [514, 708, 916, 922]}]
    monkeypatch.setattr(pin.words, "regions", lambda slug, page: regions)

    class El:
        class ref:
            slug, page, element = "b", 1, "t03"
    st = {"kind": "table"}
    boxed = {(f"r{i}", "c"): {"how": "token", "parts": [[100 + 40 * (i % 5), 800 + 10 * i, 130 + 40 * (i % 5), 808 + 10 * i]]} for i in range(10)}
    side = {"pitch": 10.0, "header": [{"text": "Tons Yearly of Food", "how": "token", "box": [305, 679, 352, 688]},
                                      {"text": "Grain", "how": "token", "box": [250, 763, 290, 771]},
                                      {"text": "label", "how": "grid", "box": [79, 640, 181, 660]}]}
    out = pin.outside_table(El(), st, boxed, side)
    assert len(out) == 1 and out[0].startswith("header 'Tons Yearly of Food' (stands in a block of running text outside the table")
    side["header"][0]["box"] = [305, 735, 352, 744]                # a heading printed just above the table is part of it
    assert pin.outside_table(El(), st, boxed, side) == []
    monkeypatch.setattr(pin.words, "regions", lambda slug, page: [])        # no layout: no witness, nothing said
    assert pin.outside_table(El(), st, boxed, {"pitch": 10.0, "header": [{"text": "x", "how": "token", "box": [305, 679, 352, 688]}]}) == []


def test_the_same_words_in_two_columns_take_their_own_column():
    """FAO 1949 pdf 24, a bilingual table: 'EUROPE' is printed in the English label column and in the French one; the boxes were crossed."""
    st = {"rows": {f"r{i}": {"label": n, "label_fr": f} for i, (n, f) in enumerate(
        [("EUROPE", "EUROPE"), ("Albania", "Albanie"), ("Austria", "Autriche"), ("Belgium", "Belgique"), ("Bulgaria", "Bulgarie"), ("France", "France")])}}
    cells = []
    for i, r in enumerate(st["rows"]):
        y = 200 + 10 * i
        crossed = r in ("r0", "r5")
        cells.append({"row": r, "col": "label", "how": "token", "status": "text", "token": "en", "box": [805, y, 854, y + 7] if crossed else [29, y, 71, y + 7]})
        cells.append({"row": r, "col": "label_fr", "how": "token", "status": "text", "token": "fr", "box": [22, y, 65, y + 7] if crossed else [814, y, 860, y + 7]})
    assert pin.uncross(cells, st) == 2
    by = {(c["row"], c["col"]): c for c in cells}
    assert by[("r0", "label")]["box"][0] == 22 and by[("r0", "label_fr")]["box"][0] == 805 and by[("r0", "label")]["token"] == "fr"
    assert by[("r1", "label")]["box"][0] == 29 and pin.uncross(cells, st) == 0


def test_a_line_read_by_two_engines_is_one_place_and_a_tables_words_are_not_text():
    """FAO 1949 pdf 23 (running head read by two engines 2 permille apart) and pdf 27 (page number '38' also a figure in the table)."""
    head = line("CROPS RECOLTES", 427, 60, engines=("paddle",)) + [dict(t, box=[t["box"][0] + 2, t["box"][1], t["box"][2] + 2, t["box"][3]], engines=["rapid"])
                                                                   for t in line("CROPS RECOLTES", 427, 60)]
    spelt = {}
    got = lines.locate([("h", "CROPS RECOLTES")], head, 8.0, spelt)
    assert got["h"] and spelt["h"] == 1
    two = line("AGRICULTURE", 120, 60) + line("AGRICULTURE", 600, 60)
    spelt = {}
    assert not lines.locate([("h", "AGRICULTURE")], two, 8.0, spelt)["h"] and spelt["h"] == 2
