"""The first column of a table takes part in the sums when it is figures (checks.first_column_may_add): the right-hand page of a
spread prints its labels on the left page only (Censo ejidal p34/t01 i, p70/t02 g: slips found by hand only, c013, c025, c027).
It stays out when it holds the labels (words, codes with words: Indisch t247), when it stands left of the labels (line numbers,
a rate: the French tables' 'TAUX moyen'), and when it is line numbers or years (addable)."""
from diga import checks


def table(cols, lines, roles=None):
    rows = {f"r{k:03d}": dict(zip(cols, cells)) for k, cells in enumerate(lines, 1)}
    return {"columns": [{"id": c} for c in cols], "rows": rows, "roles": {r: {"role": v} for r, v in (roles or {}).items()},
            "header": [], "spans": {}}


# a right page: no labels, a total line first, then its lines; the first column (e) is figures like the others
RIGHT = [["1 000", "199", "346", "69"],
         ["113", "27", "41", "9"],
         ["208", "35", "66", "14"],
         ["297", "58", "87", "21"],
         ["382", "79", "152", "25"]]


def bad_cells(st):
    return {(b["row"], b["col"]) for r in checks.table_sums(st) for b in r["bad"]}


def test_a_wrong_figure_in_the_first_column_of_a_right_page_raises_a_sum_doubt():
    st = table(["e", "f", "g", "h"], RIGHT, {"r001": "total"})
    assert checks.first_column_adds(st) and checks.value_columns(st) == ["e", "f", "g", "h"]
    assert not bad_cells(st)
    st["rows"]["r003"]["e"] = "268"          # 208 misread
    assert ("r001", "e") in bad_cells(st)
    # an identity between lines is tried in the first column too (dig-a identity)
    r = checks.check_identity(st, "r001 = r002 + r003 + r004 + r005")
    assert [b["col"] for b in r["bad"]] == ["e"]


def test_labels_that_carry_codes_stay_out():
    # Indisch t247: labels with codes; some are only codes ('27', '1939'), the others carry words
    lines = [["Eetwaren 22/162", "1 000", "330", "60"],
             ["27", "100", "30", "6"],
             ["1939", "200", "60", "12"],
             ["12 Rijst", "300", "90", "18"],
             ["biscuits 27", "400", "150", "24"]]
    st = table(["omschrijving", "f", "g", "h"], lines, {"r001": "total"})
    assert checks.holds_labels(st) and not checks.first_column_adds(st)
    assert checks.value_columns(st) == ["f", "g", "h"]
    assert not any(c == "omschrijving" for _, c in bad_cells(st))
    assert checks.check_identity(st, "r001 = r002 + r003 + r004 + r005")["bad"] == []


def test_a_first_column_of_line_numbers_stays_out():
    lines = [[str(k)] + cells for k, cells in enumerate(RIGHT, 1)]
    st = table(["num", "e", "f", "g", "h"], lines, {"r001": "total"})
    assert not checks.first_column_adds(st)
    assert not bad_cells(st)
    assert checks.check_identity(st, "r001 = r002 + r003 + r004 + r005")["bad"] == []


def test_figures_printed_left_of_the_labels_stay_out():
    # a rate before the labels (TAUX moyen d'évaluation | PAYS | quantities): it keys the line, it is not a quantity of it
    lines = [["4.500", "Total", "1 000", "330"],
             ["3.100", "Grande-Bretagne", "100", "30"],
             ["2.000", "Allemagne", "200", "60"],
             ["1.700", "Suisse", "300", "90"],
             ["900", "Autres pays", "400", "150"]]
    st = table(["taux", "pays", "qty", "val"], lines, {"r001": "total"})
    assert not checks.holds_labels(st) and not checks.first_column_may_add(st)
    assert 0 not in checks.figure_columns(st)
    assert not bad_cells(st)


def test_a_column_recorded_as_the_labels_or_with_heading_words_stays_out():
    st = table(["label", "f", "g"], [["1 000", "330", "60"], ["100", "30", "6"], ["900", "300", "54"]], {"r001": "total"})
    assert checks.holds_labels(st)
    st = table(["e", "f", "g"], [["A. Ziekten", "", ""], ["1 000", "330", "60"], ["100", "30", "6"], ["900", "300", "54"],
                                 ["2", "3", "4"], ["5", "6", "7"]], {"r001": "section"})
    assert checks.holds_labels(st)
