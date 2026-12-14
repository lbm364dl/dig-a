"""A cell of a sum that is not a figure is never silently nothing, and a cell of a column of figures that is not a figure as the book
prints them is doubted. Seen on anuario-es-1943 pdf 65 (Cuadro 17, rye by province: Barcelona 1942 read '78!' for the printed 781;
the column's total 609.420 against lines adding to 608.639, 'nothing explains a difference of 781') and anuario-es-1932 pdf 126
(Cádiz, total area of vineyard read '1!.445' for 11.445). Fixtures shaped like those tables; the real library is not needed."""
from diga import checks, explain, lib, numfmt, refresh
from diga.element import Element
from test_diga import library, run  # noqa: F401  (the fixture)

ES = numfmt.declared({"numbers": {"thousands": ["."], "decimal": ","}})       # the Spanish yearbooks' declaration


def table(cols, rows, roles=None):
    return {"columns": [{"id": c} for c in cols], "rows": {r: dict(zip(cols, v)) for r, v in rows.items()},
            "roles": {r: {"role": x} for r, x in (roles or {}).items()}, "header": [], "spans": {}, "notes": []}


def rye_1943(barcelona="78!"):
    """Cuadro 17 of 1943 cut to six provinces: average 1931-35, 1942, 1943; the 1942 column off by Barcelona's 781."""
    rows = {"r001": ["1", "Alava", "152", "34", "24"], "r002": ["2", "Albacete", "14.703", "23.461", "29.478"],
            "r003": ["3", "Alicante", "52", "70", "56"], "r004": ["4", "Almería", "4.246", "3.200", "4.600"],
            "r005": ["5", "Avila", "22.328", "27.019", "30.000"], "r008": ["8", "Barcelona", "1.872", barcelona, "780"]}
    tot = [sum(numfmt.value(v[k], ES) or 0 for v in rows.values()) for k in (2, 3, 4)]
    tot[1] += 0 if numfmt.value(barcelona, ES) is not None else 781            # the print's total holds Barcelona's 781
    rows["r051"] = ["", "Totales"] + [numfmt.regroup(str(int(t)), "1.000", ES) for t in tot]
    return table(["label", "c01", "c02", "c03", "c04"], rows)


def test_stray_characters_read_as_the_digits_they_stand_for():
    s = numfmt.stray_figure
    assert s("78!", ES)["reads"][0] == "781" and s("78!", ES)["values"][0] == 781
    assert s("1!.445", ES)["reads"] == ["11.445"]
    assert s("3.4O5", ES)["reads"] == ["3.405"] and not s("3.4O5", ES)["edge_letter"]
    assert s("10B", ES)["edge_letter"]                              # a letter at the edge: a code as often as a misread
    for fine in ("781", "1.182,63", "—", "...", "»", "", "7?6", "I 1937", "12 a)", "(1 182)", "Ha."):
        assert s(fine, ES) is None, fine
    assert numfmt.not_a_figure("78!", ES) and numfmt.not_a_figure("226.9*") and not numfmt.not_a_figure("—")
    assert not numfmt.not_a_figure("7?6") and not numfmt.not_a_figure("") and not numfmt.not_a_figure("»")


def test_a_bar_at_the_cells_edge_is_read_first_as_a_rule_not_a_1():
    """A '|' at the figure's edge is a table rule read into the cell as often as a 1: the reading that drops it comes first. Inside
    the figure, or a '!' at the edge, it stands for a 1 first."""
    s = numfmt.stray_figure
    assert s("78|", ES)["reads"] == ["78", "781"] and s("78|", ES)["values"] == [78, 781]
    assert s("|781", ES)["reads"] == ["781", "1781"]
    assert s("78!", ES)["reads"] == ["781", "78"]
    assert s("7|1", ES)["reads"] == ["711"]


def test_thousands_and_decimals_together_are_a_figure():
    # anuario-es-1943 pdf 126: '1.182,63' in a book that declares '.' thousands and ',' decimals was no figure; 5 sums counted it as 0
    assert numfmt.value("1.182,63", ES) == 1182.63 and numfmt.value("1.000,00", ES) == 1000
    assert numfmt.value("1,182.63") == 1182.63 and numfmt.value("1.182,63") == 1182.63
    assert numfmt.value("66.320,000") == 66320000 and numfmt.value("0,975", ES) == 0.975          # as before


def test_the_sum_names_the_cell_and_the_reading_that_closes_it():
    st = rye_1943()
    rels = checks.table_sums(st, ES)
    [(rel, b)] = [(r, b) for r in rels for b in r["bad"]]
    assert (b["row"], b["col"], b["printed"] - b["sum"]) == ("r051", "c03", 781)
    assert b["not_figures"] == [{"row": "r008", "col": "c03", "text": "78!"}]
    a = explain.attempt(st, rel, b, rels, ES)
    e = a["explain"]
    assert (e["kind"], e["row"], e["col"], e["value"], e["from"]) == ("figure", "r008", "c03", "781", "78!")
    assert "'78!', not a figure" in a["said"] and "as 781 the sum closes" in a["said"]
    assert a["tried"][0]["step"] == "figure" and a["tried"][0]["found"] == 1 and "8 Barcelona reads '78!'" in a["tried"][0]["label"]


def test_with_no_reading_the_difference_is_its_value_when_it_keeps_the_digits():
    st = rye_1943("78#")                     # a character with no digit it stands for
    rels = checks.table_sums(st, ES)
    [(rel, b)] = [(r, b) for r in rels for b in r["bad"]]
    a = explain.attempt(st, rel, b, rels, ES)
    assert a["explain"]["kind"] == "figure" and a["explain"]["value"] == "781" and "(the difference)" in a["said"]


def test_a_cell_not_a_figure_is_named_even_when_something_else_explains():
    st = rye_1943("78#")
    st["rows"]["r051"]["c03"] = "55.836"     # off by 781 + 3 000: neither the cell nor a look-alike alone
    rels = checks.table_sums(st, ES)
    [(rel, b)] = [(r, b) for r in rels for b in r["bad"]]
    a = explain.attempt(st, rel, b, rels, ES)
    assert "reads '78#', not a figure, and counts as nothing in this sum" in a["said"]


def test_a_total_that_is_not_a_figure_is_said_and_the_check_names_it():
    # anuario-es-1932 pdf 126: area in production + not yet producing = total area; Cádiz's total read '1!.445'
    rows = {"r001": ["Alava", "3.619", "710", "4.329"], "r002": ["Albacete", "68.633", "5.665", "74.298"],
            "r003": ["Alicante", "56.691", "8.834", "65.525"], "r011": ["Cádiz", "11.048", "397", "1!.445"]}
    st = table(["label", "c03", "c04", "c05"], rows)
    rels = checks.table_sums(st, ES)
    rel = next(r for r in rels if r["axis"] == "columns" and r["total"] == "c05")
    assert rel["unfigured"] == [{"row": "r011", "col": "c05", "text": "1!.445"}] and not rel["bad"]
    [x] = checks.stray_cells(st, ES)
    assert (x["row"], x["col"], x["reads"]) == ("r011", "c05", ["11.445"])
    grid = explain._grid(st, ES)
    assert explain.gap(grid, rel, "r011", {("r011", "c05"): 11445}) == 0          # as 11.445 the line closes


def test_no_false_alarm_on_codes_labels_and_declared_marks():
    rows = {f"r{i:03d}": [f"Item {i}", f"{i}{'ABC'[i % 3]}", str(100 + i), "—" if i % 4 else "..."] for i in range(1, 9)}
    rows["r009"] = ["I 1937", "12", "300", "»"]
    st = table(["label", "code", "qty", "other"], rows)
    assert checks.stray_cells(st, ES) == []                      # '1A', '2B', … is a column of codes; marks stay marks
    st = table(["label", "qty"], {"r1": ["Alava", "152"], "r2": ["Albacete", "14.703"], "r3": ["Alicante", "52"], "r4": ["Avila", "10B"]})
    assert [x["text"] for x in checks.stray_cells(st, ES)] == ["10B"]   # one letter alone in a column of figures is doubted
    st = table(["label", "qty"], {"r1": ["Alava", "152"], "r2": ["Albacete", "14.703"], "r3": ["Alicante", "52"], "r4": ["Avila", "Ha."]},
               roles={"r4": "units"})
    assert checks.stray_cells(st, ES) == []


def test_check_raises_a_figure_doubt_and_the_sum_doubt_names_the_cell(library, capsys, tmp_path):
    src = lib.source("book")
    src["numbers"] = {"thousands": ["."], "decimal": ","}
    lib.write_json(lib.source_dir("book") / "source.json", src)
    st = rye_1943()
    f = tmp_path / "rye.csv"
    f.write_text("provincia,prom,y1942,y1943\n" + "\n".join(",".join(f'"{x}"' for x in v[1:]) for v in
                                                           ([c for c in row.values()] for row in st["rows"].values())) + "\n")
    assert run("import", "book/p1/t8", str(f), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/t8"))
    assert run("check", "book/p1/t8") == 0
    out = capsys.readouterr().out
    assert "not a figure at book/p1/t8/r006/y1942: '78!', read as 781" in out
    iss = {i["found_by"]: i for i in el.open_issues()}
    fig = iss["check:figure"]
    assert fig["row"] == "r006" and fig["detail"]["read"] == "781" and fig["detail"]["closes"]
    sm = iss["check:sum"]
    assert "r006/y1942 reads '78!', not a figure" in sm["reason"] and sm["detail"]["explain"]["value"] == "781"
    # an accepted unit catches up through the refresh kind `figures` until the check has raised its doubt
    assert "figures" in refresh.KINDS and refresh.ITEM_SINCE["figures"] <= refresh.CHECKLIST


def test_figures_whose_marks_do_not_group_as_the_book_prints_them():
    # anuario-es-1943 pdf 118 r051 '1,412,996' and pdf 224 '3.603.6' in a book of points: digits and marks only, no figure
    st = table(["label", "qty"], {"r1": ["Alava", "152"], "r2": ["Albacete", "14.703"], "r3": ["Alicante", "52"],
                                  "r4": ["Avila", "1,412,996"], "r5": ["Burgos", "3.603.6"], "r6": ["Cádiz", "1.182,63"]})
    got = {x["text"]: x["kind"] for x in checks.stray_cells(st, ES)}
    assert got == {"1,412,996": "marks", "3.603.6": "marks"}


def test_an_accepted_unit_lists_the_cell_until_the_check_raised_its_doubt(library, tmp_path, clock):  # noqa: F811
    """R64: units accepted before the figure check catch up through the refresh kind `figures`."""
    from test_refresh import _accept, _kinds, _list, _item
    f = tmp_path / "rye.csv"
    f.write_text("provincia,y1942\nAlava,34\nAlbacete,23461\nAlicante,70\nBarcelona,78!\n")
    assert run("import", "book/p1/t8", str(f), "--method", "typed by hand") == 0
    assert run("name", "book/p1/t8", "--ours", "rye sown in 1942 by province") == 0
    _accept(tmp_path)
    c = _list()
    assert "figures" in _kinds(c) and "r004/y1942 '78!'" in _item(c, "figures")["what"]
    assert run("check", "book/p1/t8") == 0
    assert "figures" not in _kinds(_list())


from test_progress import clock  # noqa: E402,F401  (the fixture)
