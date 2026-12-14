"""Cases of checks.py that only a comment held, as tests.

Real rows (tests/data/checks_cases, cut from the library with each table's recorded roles and header):

- indisch_t35b: indisch-verslag-1940 pdf 96 t35b r001..r008, r057, r058. Deaths by cause, age and sex. r058 'Per 1000 Europeanen'
  is a line of rates (10,62 in tot_t where the line would 'sum' to 21,07); r007 'Diphterie' is the sum of r004..r006 in two of
  three places, by chance.
- indisch_t134b: pdf 224 t134b r001..r012. Loans by size; each `_m` column is headed 'Gemidd. bedrag / Aver. amount' while its id
  says nothing.
- mulhall_p59_t114: mulhall-dictionary-1899 pdf 59 t114. 'value_per_ton', 'product_per_acre' beside acres, tons and value.
- censo_p28_t01: censo-ejidal-mx-1935 pdf 28 t01. The right page of a spread with its line numbers 1..10 at the right edge
  ('num'). The real column is named 'num'; the test also names it as a reader names columns by letter ('s').
- indisch_t221: pdf 307 t221 r001..r006. Oil companies, three years each in 'year', headed 'Jaar / Year'. The real column is
  named 'year'; the tests rename it ('c2') so that only what each rule reads tells it is a column of years.
- mappas_p28: mappas-brasil-1841-42 pdf 28 mappa. A line carried from the page before (r001); blocks whose value total stands one
  column to the right of their lines; r007 the duty of a second rate on its own line of 'importancia'; the page total r059.
- mappas_p9_resumo: pdf 9 resumo. r025 adds the subtotal r022 and the one line r024 under 'Additamento'.
- mappas_p187: pdf 187 mappa. The last block's value lines r077..r078 stand in 'valor_pais' under totals set in 'valor_mercadoria'.
- crockett_p200: crockett-trig-1896 pdf 200 logs r001..r006. The P.P. block, four columns printed without rules, read into 'p_p'.

The other tables are made for the test, shaped like the case the comment named (a total above a run of parts; a brace with its
parent printed again; a heading among lines of figures)."""
import json
from pathlib import Path

from diga import checks, numfmt

D = Path(__file__).parent / "data" / "checks_cases"
ES = numfmt.declared({"numbers": {"thousands": ["."], "decimal": ","}})


def table(cols, lines, roles=None, header=None):
    rows = {f"r{k:03d}": dict(zip(cols, cells)) for k, cells in enumerate(lines, 1)}
    return {"kind": "table", "columns": [{"id": c} for c in cols], "rows": rows,
            "roles": {r: {"role": v} for r, v in (roles or {}).items()}, "header": header or [], "spans": {}}


def cut(name, rename=None):
    d = json.loads((D / f"{name}.json").read_text(encoding="utf-8"))
    st = {"kind": "table", "columns": d["columns"], "rows": d["rows"], "roles": d["roles"], "header": d["header"], "spans": d["spans"]}
    for old, new in (rename or {}).items():
        st["columns"] = [{"id": new, "name": new} if c["id"] == old else c for c in st["columns"]]
        st["rows"] = {r: {(new if k == old else k): v for k, v in cells.items()} for r, cells in st["rows"].items()}
        st["header"] = [dict(h, cols=[new if c == old else c for c in h["cols"]]) for h in st["header"]]
    return st, numfmt.declared({"numbers": d["numbers"]}) if d["numbers"] else None


def bad(rels, axis=None):
    return sorted((b["row"], b["col"]) for r in rels if axis in (None, r["axis"]) for b in r["bad"])


def totals(rels, axis="rows"):
    return {r["total"]: r for r in rels if r["axis"] == axis}


# ---- mine_sums: what makes a relation believable --------------------------------------------------------------------------------

def test_a_line_that_is_the_sum_of_three_small_counts_in_two_of_three_places_is_no_total():
    st, fmt = cut("indisch_t35b")
    rels = checks.table_sums(st, fmt)
    assert "r007" not in totals(rels) and not bad(rels, "rows")


def test_a_grand_total_is_found_over_a_block_believed_on_weak_evidence():
    # r007 is the sum of r004..r006 in four places of five (weak: it fails in one); the grand total r008 adds the block total r003
    # (strong: a, b), the lines r004..r006 and r007 itself, which the weak block would otherwise hide from it
    st = table(["label", "c1", "c2", "c3", "c4", "c5"],
               [["a", "10", "20", "30", "40", "50"], ["b", "5", "5", "5", "5", "5"], ["T", "15", "25", "35", "45", "55"],
                ["c", "7", "8", "9", "10", "11"], ["d", "3", "3", "3", "3", "3"], ["e", "2", "2", "2", "2", "2"],
                ["W", "12", "13", "14", "15", "99"], ["G", "39", "51", "63", "75", "170"]])
    rels = totals(checks.table_sums(st))
    assert rels["r008"]["members"] == ["r003", "r004", "r005", "r006", "r007"] and rels["r008"]["bad"] == []


# ---- table_sums: columns that do not add ------------------------------------------------------------------------------------------

def test_a_column_headed_as_an_average_does_not_add_whatever_its_id():
    st, fmt = cut("indisch_t134b")
    rels = totals(checks.table_sums(st, fmt))
    assert {"r006", "r012"} <= set(rels) and not any(b["col"].endswith("_m") for r in rels.values() for b in r["bad"])
    ids = [c["id"] for c in st["columns"]]
    assert not any(ids[k].endswith("_m") for k in checks.figure_columns(st, fmt))


def test_a_column_of_a_rate_per_unit_does_not_add():
    st, fmt = cut("mulhall_p59_t114")
    ids = [c["id"] for c in st["columns"]]
    assert [ids[k] for k in checks.figure_columns(st, fmt)] == ["acres", "tons", "value"]
    assert not bad(checks.table_sums(st, fmt), "rows")


def test_a_column_named_as_an_index_does_not_add():
    st = table(["label", "a", "b", "total", "index"],
               [["Bantam", "10", "20", "30", "100"], ["Batavia", "20", "30", "50", "110"], ["Banjoemas", "30", "40", "70", "95"],
                ["Total", "60", "90", "150", "102"]], {"r004": "total"})
    assert checks.figure_columns(st) == [1, 2, 3]
    assert not bad(checks.table_sums(st))


def test_a_column_of_years_does_not_add_by_its_figures_alone():
    st, fmt = cut("indisch_t221", {"year": "c2"})
    st["header"] = [h for h in st["header"] if h["cols"] != ["c2"]]
    assert 1 not in checks.figure_columns(st, fmt)


def test_a_column_headed_jaar_year_does_not_add_with_a_misread_year_in_it():
    st, fmt = cut("indisch_t221", {"year": "c2"})
    st["rows"]["r005"]["c2"] = "938"
    assert 1 not in checks.figure_columns(st, fmt)


def test_printed_line_numbers_from_one_do_not_add_whatever_the_column_is_named():
    for name in ("num", "s"):
        st, fmt = cut("censo_p28_t01", {"num": name})
        ids = [c["id"] for c in st["columns"]]
        assert name not in [ids[k] for k in checks.figure_columns(st, fmt)]
        assert not bad(checks.table_sums(st, fmt))


def test_a_line_of_rates_is_left_out_of_the_sums_across():
    st, fmt = cut("indisch_t35b")
    rels = checks.table_sums(st, fmt)
    assert {"tot_m", "tot_f", "tot_t"} <= set(totals(rels, "columns")) and not bad(rels, "columns")


# ---- block_sums: the sums of a table whose totals are recorded -------------------------------------------------------------------

def _block(rels, total, at=None):
    return [r for r in rels if r.get("terms") and r["total"] == total and at in (None, r["at"])]


def _parts(blocks):
    lines, roles = [], {}
    for k, (ls, parts, tot) in enumerate(blocks):
        lines.append(["ITEM", ""])
        roles[f"r{len(lines):03d}"] = "item"
        lines += [["x", v] for v in ls]
        for p in parts:
            lines.append(["part", p])
            roles[f"r{len(lines):03d}"] = "subtotal"
        lines.append(["", tot])
        roles[f"r{len(lines):03d}"] = "total"
    return table(["label", "a"], lines, roles)


def test_the_last_of_a_run_of_parts_and_their_total_adds_the_lines_above_the_run():
    st = _parts([(("34", "116", "14", "27"), ("177", "14"), "191"), (("5", "6", "7"), ("11", "7"), "18"), (("1", "2", "3"), ("3", "3"), "6")])
    rels = checks.table_sums(st)
    assert [(r["total"], r["of"], r["members"]) for r in rels if r.get("terms")] == [
        ("r008", "block", ["r002", "r003", "r004", "r005"]), ("r015", "block", ["r010", "r011", "r012"]),
        ("r022", "block", ["r017", "r018", "r019"])]


def test_one_part_printed_above_its_total_is_not_tried_on_the_lines():
    st = _parts([(("1", "2", "3"), ("4",), "6"), (("5", "6", "7"), ("12",), "18"), (("2", "2", "2"), ("4",), "6")])
    rels = checks.table_sums(st)
    assert [r["total"] for r in rels if r.get("terms")] == ["r006", "r012", "r018"]


def test_a_block_of_lines_ends_at_a_total_set_in_the_next_column():
    st, fmt = cut("mappas_p187")
    rel = _block(checks.table_sums(st, fmt), "r079", "valor_pais")
    assert [r["members"] for r in rel] == [["r077", "r078"]]


def test_a_figure_in_the_page_totals_column_beside_lines_a_column_to_its_left_is_a_line_of_its_own():
    st, fmt = cut("mappas_p28")
    rel = _block(checks.table_sums(st, fmt), "r059", "importancia")
    assert len(rel) == 1 and "r007" in rel[0]["members"] and rel[0].get("unbelieved") in (None, "closes") and not rel[0]["bad"]


def test_a_page_total_adds_the_block_totals_not_their_lines():
    st, fmt = cut("mappas_p9_resumo")
    assert {tuple(r["members"]) for r in _block(checks.table_sums(st, fmt), "r025")} == {("r022", "r024")}


# ---- _span_readings: a value printed across columns -----------------------------------------------------------------------------

def test_a_failure_across_a_line_that_closes_with_the_spanned_value_in_each_column_is_no_failure():
    st = table(["label", "a", "b", "c", "t"], [["x", "1", "2", "3", "6"], ["y", "4", "5", "6", "15"], ["z", "7", "8", "9", "24"], ["w", "10", "", "5", "25"]])
    st["spans"] = {"r004": [{"anchor": "a", "cols": ["a", "b"]}]}
    rel = totals(checks.table_sums(st), "columns")["t"]
    assert rel["bad"] == [] and [c["reading"] for c in rel["span_closes"]] == ["the spanned value counted in each column it covers"]


# ---- shape_odd, shape_text, merged_columns -----------------------------------------------------------------------------------

def test_a_line_carried_from_the_page_before_is_not_judged_with_its_block():
    st, fmt = cut("mappas_p28")
    assert st["roles"]["r001"]["role"] == "carried" and checks.shape_odd(st) == []


def test_a_line_recorded_as_a_heading_ends_its_block():
    full = ["x", "1", "2", "3", "4", "5"]
    st = table(["label", "a", "b", "c", "d", "e"], [full] * 5 + [["Heading", "", "2", "3", "4", "5"]] + [full] * 4, {"r006": "section"})
    assert checks.shape_odd(st) == []
    st["roles"] = {}
    assert [o["row"] for o in checks.shape_odd(st)] == ["r006"]


def test_a_line_with_far_fewer_cells_than_its_block_is_not_odd():
    full = ["x", "1", "2", "3", "4", "5"]
    assert checks.shape_odd(table(["label", "a", "b", "c", "d", "e"], [full] * 6 + [["y", "1", "", "", "", "5"]] + [full] * 3)) == []
    assert [o["row"] for o in checks.shape_odd(table(["label", "a", "b", "c", "d", "e"], [full] * 6 + [["y", "1", "", "3", "4", "5"]] + [full] * 3))] == ["r007"]


def test_a_value_printed_once_for_several_lines_fills_its_column_on_each():
    full = ["x", "1", "2", "3", "4", "5"]
    st = table(["label", "a", "b", "c", "d", "e"], [full] * 2 + [["y", "1", "2", "9", "4", "5"], ["z", "1", "2", "", "4", "5"]] + [full] * 4)
    st["spans"] = {"r003": [{"anchor": "c", "cols": ["c"], "down": ["r004"]}]}
    assert checks.shape_odd(st) == []


def test_a_shape_doubt_names_a_column_by_its_printed_head():
    st = table(["label", "a", "b"], [["x", "1", "2"]], header=[{"cols": ["a"], "text": "Tons.  of\nwheat."}])
    text = checks.shape_text(st, {"cols": ["a"], "usual_cols": ["a", "b"], "filled": 1, "usual": 2, "block": 5})
    assert "‘Tons. of wheat’, ‘b’" in text


def test_columns_printed_without_rules_and_read_as_one_are_found():
    st, fmt = cut("crockett_p200")
    m = checks.merged_columns(st)
    assert [(x["col"], x["k"], x["lines"]) for x in m] == [("p_p", 4, 6)]


# ---- stray_cells and not_figure_cells ------------------------------------------------------------------------------------------

def test_the_stub_is_not_searched_for_stray_characters():
    st = table(["label", "a", "b"], [["27", "1", "2"], ["1939", "3", "4"], ["12 Rijst", "5", "6"], ["biscuits 27", "7", "8"], ["31", "1", "1"],
                                     ["32", "1", "1"], ["33", "1", "1"], ["34", "2", "2"], ["4O5", "3", "3"]])
    assert checks.holds_labels(st) and checks.stray_cells(st) == []


def test_a_block_sum_names_a_line_of_its_block_that_is_not_a_figure():
    st = table(["label", "a"], [["ITEM", ""], ["x", "10"], ["y", "78!"], ["z", "5"], ["Tot", "96"], ["ITEM", ""], ["x", "1"], ["y", "2"], ["Tot", "3"],
                                ["ITEM", ""], ["x", "4"], ["y", "4"], ["Tot", "8"]],
               {"r001": "item", "r005": "total", "r006": "item", "r009": "total", "r010": "item", "r013": "total"})
    assert [b.get("not_figures") for r in checks.table_sums(st) for b in r["bad"]] == [[{"row": "r003", "col": "a", "text": "78!"}]]


# ---- brace_cells ---------------------------------------------------------------------------------------------------------------

def test_a_line_below_a_brace_that_prints_the_parent_again_is_complete():
    st = table(["label", "a"], [["Indes. { anglaises", "1"], ["Indes hollandaises", "2"], ["françaises", "3"], ["Chine", "4"]])
    assert [(f["row"], f["kind"]) for f in checks.brace_cells(st)] == [("r001", "label"), ("r003", "child")]


# ---- check_identity ------------------------------------------------------------------------------------------------------------

def test_an_identity_skips_a_heading_line_and_a_column_of_text():
    st = table(["label", "a", "b", "t"], [["x", "1", "2", "3"], ["HEAD", "", "", ""], ["y", "4", "5", "10"]])
    assert checks.check_identity(st, "t = a + b")["checked"] == 2
    st = table(["label", "unit", "a", "b"], [["x", "kg", "1", "2"], ["y", "kg", "3", "4"], ["t", "kg", "4", "7"]])
    r = checks.check_identity(st, "r003 = r001 + r002")
    assert (r["checked"], r["unknown"]) == (2, 0)


# ---- percent_relations ---------------------------------------------------------------------------------------------------------

def test_a_printed_percentage_of_the_total_line_is_recomputed():
    st = table(["label", "a", "pct"], [["x", "20", "10,0"], ["y", "30", "15,0"], ["z", "50", "25,0"], ["w", "100", "50,0"], ["Total", "200", "100,0"]],
               {"r005": "total"})
    assert [(r["kind"], r["members"], r["matches"]) for r in checks.percent_relations(st)] == [("share of line", ["a", "r005"], 5)]


def test_a_percentage_cut_by_a_unit_of_its_last_decimal_still_agrees():
    st = table(["label", "a", "b", "pct"], [["x", "2", "3", "66,6"], ["y", "1", "6", "16,6"], ["z", "7", "9", "77,7"], ["w", "8", "9", "88,8"],
                                            ["v", "5", "9", "55,5"]])
    assert [(r["kind"], r["members"], r["matches"], r["bad"]) for r in checks.percent_relations(st, ES)] == [("share", ["a", "b"], 5, [])]


# ---- sum_tolerance: rounding the book allows is listed, never a match ------------------------------------------------------------

def test_a_sum_within_the_books_tolerance_never_makes_a_relation_believed():
    lines = [["x", "10", "20", "30"], ["y", "5", "6", "7"], ["Total", "16", "27", "38"]]
    assert not [r for r in checks.table_sums(table(["label", "a", "b", "c"], lines), None, 2) if r["axis"] == "rows"]
    lines[2] = ["Total", "15", "26", "38"]
    rel = [r for r in checks.table_sums(table(["label", "a", "b", "c"], lines), None, 2) if r["axis"] == "rows"]
    assert [(r["total"], r["matches"], [b["col"] for b in r["near"]], r["bad"]) for r in rel] == [("r003", 2, ["c"], [])]


# ---- table_sums(as_printed=False): a restored cell counts with its value ----------------------------------------------------------

def test_a_restored_cell_counts_with_its_value_only_when_asked():
    st = table(["region", "a", "b", "total"], [["Bantam", "1?0", "30", "160"], ["Batavia", "200", "40", "240"], ["Banjoemas", "100", "10", "110"]])
    st["restored"] = {("r001", "a"): {"use": "120"}}
    printed = [r for r in checks.table_sums(st) if r["axis"] == "columns"]
    assert printed and bad(printed) == []
    assert [(b["row"], b["printed"], b["sum"]) for r in checks.table_sums(st, as_printed=False) if r["axis"] == "columns"
            for b in r["bad"]] == [("r001", 160, 150)]


# ---- stray_cells: a letter beside digits --------------------------------------------------------------------------------------

def test_a_letter_at_a_figures_edge_is_doubted_only_where_no_other_cell_has_one():
    lines = [["Alava", "152"], ["Albacete", "14.703"], ["Alicante", "52"], ["Avila", "10B"], ["Badajoz", "61"], ["Burgos", "70"]]
    assert [x["text"] for x in checks.stray_cells(table(["label", "qty"], lines), ES)] == ["10B"]
    assert checks.stray_cells(table(["label", "qty"], lines + [["Cadiz", "4b"]]), ES) == []


def test_a_column_where_letters_touch_digits_in_three_cells_holds_codes():
    lines = [[f"L{i}", v] for i, v in enumerate(["152", "203", "52", "61", "70", "88", "91", "1O5", "2O7", "3O9"])]
    assert checks.stray_cells(table(["label", "code"], lines), ES) == []
    assert [x["text"] for x in checks.stray_cells(table(["label", "code"], lines[:8]), ES)] == ["1O5"]


# ---- sub_columns: a small-unit column whose units lines print different marks ---------------------------------------------------

def test_each_units_line_holds_its_radix_down_to_the_next_and_the_lines_above_the_first_have_none():
    fmt = numfmt.declared({"numbers": {"sub_units": [{"mark": "lb.", "radix": 32}, {"mark": "oz.", "radix": 16}]}})
    st = table(["label", "qty", "qty_sub"],
               [["Couros", "12", "5"], ["", "", "lb."], ["Gram-Bretanha", "63", "11"], ["", "", "oz."], ["França", "284", "3"]],
               {"r002": "units", "r004": "units"})
    sub = checks.sub_columns(st, fmt)
    assert sub["qty_sub"]["main"] == "qty"
    assert sub["qty_sub"]["radix"] == {"r001": None, "r002": 32, "r003": 32, "r004": 16, "r005": 16}


# ---- parse_identity: a run with nothing between its ends ------------------------------------------------------------------------

def test_a_run_whose_ends_are_neighbours_is_the_two_ends():
    st = table(["label", "a", "b", "t"], [["x", "5", "2", "3"], ["y", "9", "5", "4"], ["z", "4", "1", "5"]])
    assert [b["row"] for b in checks.check_identity(st, "t = a - ... - b")["bad"]] == ["r003"]
    assert [b["row"] for b in checks.check_identity(st, "t = a + ... + b")["bad"]] == ["r001", "r002"]
