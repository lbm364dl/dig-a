"""R127: a brace that groups lines under a label gives each enclosed line that label; the brace is kept as a group, never as a character.
Real cases, as the library holds them on 2026-11-24: tabgencom-fr-1928-p1 p189 right r018-r019 ('Indes { anglaises', 'Indes {
hollandaises'), p200 left r043-r044 ('Indes. { anglaises', then 'hollandaises' alone), p166 right r055-r056 (the label repeated with a
dash: not flagged); iia-1938-39 p406 ('Totaux §) . . . {a)', '{b)'; 'Prov. extérieures b) { d)', 'r) e)'); fao-crops-1949 p34 r052
('{ 1 372' beside a figure). Cells that hold '{' and are no printed brace: anuario-es-1932 p106 ('textTOTALES{/text}'), p211 (a
serialised value), p261 ('Cas^{lla}'). A label wrapped on two lines ('Hay and' / 'straw', mulhall-dictionary-1899 p50 t107) is no brace
group: a rule that took a lone lower-case line for a lost parent flagged only such lines in the library (5 of 5), and is not used."""

from diga import checks, readers, refresh, structure
from diga.element import Element
from diga.lib import Ref
from test_diga import library, run  # noqa: F401  (the fixture)


def table(cols, rows, gathers=None):
    return {"kind": "table", "columns": [{"id": c} for c in cols], "rows": {r: dict(zip(cols, v)) for r, v in rows.items()},
            "roles": {}, "header": [], "spans": {}, "notes": [], "gathers": gathers or {}}


def p189_right():
    return table(["taux", "pays", "cg_brut"], {
        "r013": ["", "Grande-Bretagne", "44.012"], "r014": ["", "Allemagne", "9.957"],
        "r018": ["", "Indes { anglaises", "140.360"], "r019": ["", "Indes { hollandaises", "250.622"],
        "r020": ["", "Autres pays de provenance", "1.204"]})


def p200_left():
    return table(["taux", "pays_de_provenance", "cg"], {
        "r042": ["", "Italie", "1"], "r043": ["", "Indes. { anglaises", "2.273"], "r044": ["", "hollandaises", "251"],
        "r045": ["", "Total", "2.525"]})


def kinds(st):
    return [(f["row"], f["col"], f["kind"], f.get("parent")) for f in checks.brace_cells(st)]


def test_a_brace_read_into_a_label_is_flagged_with_its_parent():
    assert kinds(p189_right()) == [("r018", "pays", "label", "Indes"), ("r019", "pays", "label", "Indes")]


def test_a_line_that_lost_the_parent_beside_the_brace_is_flagged():
    assert kinds(p200_left()) == [("r043", "pays_de_provenance", "label", "Indes"), ("r044", "pays_de_provenance", "child", "Indes")]
    f = checks.brace_cells(p200_left())[1]
    assert "reads 'Indes hollandaises'" in checks.brace_text(f)


def test_keys_under_a_brace_and_a_figure_beside_one():
    iia = table(["label", "c01"], {"r008": ["Trinité et Tobago r) . b)", "0,3"], "r009": ["Totaux §) . . . {a)", "-"], "r010": ["{b)", "-"],
                                   "r011": ["Asie.", ""], "r029": ["Prov. extérieures b) { d)", "336,4"], "r030": ["r) e)", "..."],
                                   "r031": ["Indochine r) . . . . . b)", "97,9"]})
    assert kinds(iia) == [("r009", "label", "label", "Totaux §)"), ("r010", "label", "label", None),
                          ("r029", "label", "label", "Prov. extérieures b)"), ("r030", "label", "child", "Prov. extérieures b)")]
    fao = table(["country", "area_1948", "prod_1948"], {"r051": ["Mexico", "120", "88"], "r052": ["Tunisia", "{ 1 372", "{ 595}"],
                                                        "r053": ["Algeria", "", ""]})
    assert kinds(fao) == [("r052", "area_1948", "figure", None), ("r052", "prod_1948", "figure", None)]
    assert "dig-a span" in checks.brace_text(checks.brace_cells(fao)[0])


def test_what_is_no_printed_brace_is_not_flagged():
    for v in ("textTOTALES{/text}", "{'col_span': 4, 'text': 'Sin producción apreciable'}", "en las regiones de Cas^{lla} la V",
              "Producción que ocupa el 1.^{er} lugar", "[Total]{.smallcaps}", "Indes anglaises", ""):
        assert not checks.printed_brace(v), v
    for v in ("Indes { anglaises", "{b)", "{ 1 372", "} 7.3 {", "386 }", "Lithuanie {"):
        assert checks.printed_brace(v), v
    wrapped = table(["label", "c01"], {"r006": ["Wheat", "10"], "r007": ["Hay and", ""], "r008": ["straw", "4"]})
    assert kinds(wrapped) == []
    p166 = table(["taux", "pays", "cg"], {"r055": ["", "Indes — anglaises", "10.958"], "r056": ["", "Indes — hollandaises", "91.458"]})
    assert kinds(p166) == []                      # complete labels: the dash form is not this check's (measured: too many printed dashes)


def test_a_recorded_group_wants_each_line_to_carry_its_label():
    st = table(["taux", "pays", "cg"], {"r043": ["", "Indes anglaises", "2.273"], "r044": ["", "hollandaises", "251"]},
               gathers={"r043..r044": {"rows": ["r043", "r044"], "label": {"text": "Indes", "col": "pays", "place": "each"}, "marks": None}})
    assert kinds(st) == [("r044", "pays", "child", "Indes")]
    st["rows"]["r044"]["pays"] = "Indes hollandaises"
    assert kinds(st) == []


def test_check_raises_the_doubts_a_fix_and_the_group_settle_them_and_export_keeps_the_group(library, capsys, tmp_path):
    f = tmp_path / "p200.csv"
    f.write_text("pays,cg\nItalie,1\nIndes. { anglaises,2.273\nhollandaises,251\nTotal,2.525\n")
    assert run("import", "book/p1/t9", str(f), "--method", "typed by hand") == 0
    el = Element(Ref.parse("book/p1/t9"))
    capsys.readouterr()
    assert run("check", "book/p1/t9") == 0
    out = capsys.readouterr().out
    assert "brace: book/p1/t9/r002/pays label" in out and "brace: book/p1/t9/r003/pays child" in out
    br = [i for i in el.open_issues() if i["found_by"] == "check:brace"]
    assert sorted(i["row"] for i in br) == ["r002", "r003"]
    # the refresh list of an accepted unit names them while no doubt holds them (R64 catch-up)
    assert refresh.CHECKLIST >= 24 and "braces" in refresh.KINDS
    # the labels written whole, the group recorded: the doubts close
    assert run("fix", "book/p1/t9/r002/pays", "--to", "Indes anglaises", "--seen", "Indes { anglaises", "--reason", "a brace gives each line its label") == 0
    assert run("fix", "book/p1/t9/r003/pays", "--to", "Indes hollandaises", "--seen", "hollandaises (under the brace of Indes)",
               "--reason", "a brace gives each line its label") == 0
    assert run("brace", "book/p1/t9/r002", "--through", "r003", "--label", "Indes", "--seen", "Indes { anglaises / hollandaises") == 0
    assert run("check", "book/p1/t9") == 0
    assert not [i for i in el.open_issues() if i["found_by"] == "check:brace"]
    st = el.state()
    assert st["gathers"]["r002..r003"]["rows"] == ["r002", "r003"] and st["gathers"]["r002..r003"]["label"]["text"] == "Indes"
    g = structure.faithful(st)["gathers"][0]
    assert g["rows"] == ["r002", "r003"] and g["points"] == [{"kind": "label", "text": "Indes", "col": "pays", "place": "each", "level": 0}]
    line = "gather r002 through r003 each pays = Indes"
    assert line in structure.summary_lines(st)
    assert structure.parse_structure(line, st)["gathers"] == [("r002", "r003", None, "Indes", "pays", "each")]
    assert structure.parse_structure("brace r002 through r003 pays = Indes", st)["braces"] == [("r002", "r003", "pays", "Indes", False)]
    out_json = tmp_path / "t9.json"
    assert run("export", "book/p1/t9", "--out", str(out_json)) == 0
    assert run("brace", "book/p1/t9/r002", "--clear", "--seen", "no brace") == 0
    assert el.state()["gathers"] == {}
    assert run("brace", "book/p1/t9/r002", "--through", "r002", "--label", "Indes", "--seen", "x") == 1      # one line is no group


def test_the_readers_are_told_what_a_brace_means():
    for p in (readers.RULES, readers.TABLE):
        assert "A brace ({ or }) is not a character of any cell" in p and '"Indes anglaises" and "Indes hollandaises"' in p
    assert "A brace ({ or })" not in readers.TEXT_RULES                 # a cell rule (R81): running text keeps its print
    assert readers.PROMPT_VERSION >= "2026-11-24a"


def test_a_label_printed_in_the_margin_beside_a_brace_is_the_groups_not_the_lines(library, capsys, tmp_path):
    """R129.4 (tdc-fr-1867-1876-p1 p56, comment c005, complaint c003): 'CÉRÉALES' is printed in the margin beside a brace over Froment,
    Seigle, Maïs and Orge (not 'Pain et biscuit', which has a mark of its own); the table has no column for it. Recorded as a margin
    group: the lines keep their own labels, check:brace does not ask them to carry it, the export keeps it, the viewer is given it to
    draw as one cell over the four lines."""
    f = tmp_path / "p56.csv"
    f.write_text("designation,pays,q1867\nFroment,France,10\nSeigle,France,2\nMaïs,France,3\nOrge,France,4\nPain et biscuit,France,5\n")
    assert run("import", "book/p1/t56", str(f), "--method", "typed by hand") == 0
    el = Element(Ref.parse("book/p1/t56"))
    assert run("brace", "book/p1/t56/r001", "--through", "r004", "--label", "CÉRÉALES", "--margin",
               "--seen", "CÉRÉALES in the margin, a brace over Froment … Orge") == 0
    st = el.state()
    assert st["gathers"]["r001..r004"]["label"] == {"text": "CÉRÉALES", "col": None, "place": "margin"}
    assert checks.brace_cells(st) == []                     # the lines keep 'Froment', 'Seigle' … as printed
    assert structure.faithful(st)["gathers"][0]["points"] == [{"kind": "label", "text": "CÉRÉALES", "col": None, "place": "margin", "level": 0}]
    line = "gather r001 through r004 margin = CÉRÉALES"
    assert line in structure.summary_lines(st)
    assert structure.parse_structure(line, st)["gathers"] == [("r001", "r004", None, "CÉRÉALES", None, "margin")]
    from diga import viewer
    assert viewer.structure_view(st)["braces"][0]["margin"] is True
    # not margin: the lines are asked to carry the label (R127 unchanged)
    assert run("brace", "book/p1/t56/r001", "--clear", "--seen", "x") == 0
    assert run("brace", "book/p1/t56/r001", "--through", "r004", "--label", "CÉRÉALES", "--seen", "x") == 0
    assert len(checks.brace_cells(el.state())) == 4


def test_c010_a_label_printed_down_its_block_may_stand_on_any_of_its_lines():
    """tdc-fr-1867-1876-p1 p56 r002 ('Froment, épeautre et méteil.' spanned down r002..r007, centred beside its brace): check:place
    found the goods name lower than r002's figures and raised 10 false doubts a block (115 on the book's tables, 64 on mappas-brasil's,
    all closed 'not an error', 'as printed' or superseded). The label may stand on any line it is printed down; Indisch prints it on
    the first (judge 74a5), and its rows are still measured."""
    from diga import pdf
    st = table(["designation", "pays", "q"], {"r002": ["Froment.", "Allemagne...", "1"], "r003": ["", "Belgique...", "2"],
                                              "r004": ["", "Espagne...", "3"]})
    st["spans"] = {"r002": [{"cols": ["designation"], "anchor": "designation", "down": ["r003", "r004"]}]}
    assert structure.label_down(st) == {"r002": 2}
    st["spans"] = {"r002": [{"cols": ["q"], "anchor": "q", "down": ["r003"]}]}          # a figure printed down: not the label
    assert structure.label_down(st) == {}
    flat = [{"i": k, "row": f"r{k:03d}", "col": "q", "value": "100", "lines_off": 0.0, "alt": 0.0} for k in range(1, 9)]
    centred = {"i": 9, "row": "r009", "col": "q", "value": "200", "lines_off": -2.0, "alt": -2.0}
    assert [m["row"] for m in pdf.misplaced(flat + [centred])[0]] == ["r009"]                     # as before: two lines off
    assert pdf.misplaced(flat + [{**centred, "slack": 2}])[0] == []                                # its label printed down 2 lines
    assert [m["row"] for m in pdf.misplaced(flat + [{**centred, "lines_off": -3.5, "alt": -3.5, "slack": 2}])[0]] == ["r009"]
    assert [m["row"] for m in pdf.misplaced(flat + [{**centred, "lines_off": 1.5, "alt": 1.5, "slack": 2}])[0]] == ["r009"]   # below: no
