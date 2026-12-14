"""A 'Total' that says a line's kind, or a name's second line, is not a total line (fao-crops-1953 c097, fao-crops-1961 c040,
fao-crops-1955 c034); the coverage item does not ask again for a notes block the footnotes part holds (fao-crops-1953 c002,
fao-crops-1961 c043)."""
from diga import covnotes, cite, refresh as R, structure


def _st(cols, rows, roles=None):
    return {"columns": [{"id": c} for c in cols], "rows": {f"r{i + 1:03d}": dict(zip(cols, r)) for i, r in enumerate(rows)},
            "roles": roles or {}}


# fao-crops-1961 p223 (Table 86, cheese): the kind column says 'Total' or 'Factory', the type of production of the country's line
CHEESE = _st(["label", "letters", "kind", "y1", "y2"], [
    ["EUROPE", "", "", "", ""],
    ["Austria", "a d", "Total", "28", "30"],
    ["Belgium", "a", "Total", "10", "9"],
    ["", "d", "Total", "6", "6"],
    ["Bulgaria", "a", "Factory", "31", "36"],
    ["", "b", "Factory", "1", "2"],
    ["Denmark", "a d", "Total", "98", "108"],
    ["Finland", "a", "Total", "24", "23"],
    ["France", "a", "Total", "390", "400"],
])

# fao-crops-1953 p143 (Table 63, meat): a country's name on two lines, 'Austria' then 'Total' (its coverage, like 'Commercial'),
# beside the kinds; the block's own 'Total' in the kind column is the country's sum
MEAT = _st(["label", "kind", "y1", "y2"], [
    ["EUROPE", "", "", ""],
    ["Austria", "Beef and veal", "105", "67"],
    ["Total", "Pork", "163", "78"],
    ["", "Mutton and lamb", "8", "2"],
    ["", "Total", "276", "147"],
    ["Belgium", "Beef and veal", "152", "118"],
    ["Total", "Pork", "141", "130"],
    ["", "Mutton and lamb", "3", "2"],
    ["", "Total", "296", "250"],
    ["Bulgaria", "Beef and veal", "16", "..."],
    ["Commercial", "Pork", "8", "..."],
    ["", "Mutton and lamb", "16", "..."],
    ["", "Total", "40", "..."],
])


def _roles(st):
    return {rid: structure.infer_role(st, rid)[0] for rid in st["rows"]}


def test_a_kind_column_that_says_total_on_most_lines_says_the_line_s_kind():
    got = _roles(CHEESE)
    assert got["r001"] == "section"
    assert all(got[r] == "data" for r in CHEESE["rows"] if r != "r001")     # 'd | Total' under Belgium too: its letters name it
    assert structure.kind_columns(CHEESE)["kind"]["total"] > 0.5


def test_a_bare_total_under_a_name_is_the_name_s_second_line():
    got = _roles(MEAT)
    assert got["r003"] == got["r007"] == "data"                                # 'Total | Pork' under 'Austria | Beef and veal'
    assert got["r005"] == got["r009"] == got["r013"] == "total"               # the country's sum, in the kind column
    assert got["r011"] == "data"


def test_where_the_word_still_makes_a_total():
    # indisch-verslag-1940 p81 t23: '| tot' under m / v f / k ch, with no name, totals them; with a name it is the line's only kind
    sexes = _st(["label", "soort", "a", "b"], [
        ["refused", "m", "5", "2"], ["", "v f", "1", "0"], ["", "k ch", "0", "0"], ["", "tot", "6", "2"],
        ["leaving within 6 months", "tot", "0", "211"], ["leaving after 6 months", "tot", "64", "20"], ["died", "tot", "2", "1"],
        ["waiting", "tot", "601", "86"],
        ["permitted", "m", "1545", "164"], ["", "v f", "1224", "104"], ["", "k ch", "690", "85"], ["", "tot", "3459", "353"]])
    got = _roles(sexes)
    assert "soort" in structure.kind_columns(sexes)
    assert got["r004"] == got["r012"] == "total"
    assert got["r005"] == got["r006"] == got["r008"] == "data"
    # fao-crops-1953 p117: 'Total* | Horses*' opens a continent's Horses / Mules / Asses: its kind is the one a name's first line has
    horses = _st(["label", "kind", "y"], [
        ["France", "Horses", "2"], ["", "Mules", "1"], ["", "Asses", "1"], ["Italy", "Horses", "5"], ["", "Mules", "2"],
        ["", "Asses", "3"], ["Total*", "Horses*", "7"], ["", "Mules", "3"], ["", "Asses", "4"]])
    assert _roles(horses)["r007"] == "total"
    # no kind column: the word decides, as before
    plain = _st(["label", "y"], [["Austria", "5"], ["Belgium", "6"], ["Total", "11"], ["TOTAUX", "11"]])
    assert _roles(plain)["r003"] == _roles(plain)["r004"] == "total"


def test_a_recorded_total_on_such_a_word_is_listed_when_no_sum_closes_on_it(monkeypatch):
    st = {**MEAT, "roles": {"r003": {"role": "total"}, "r005": {"role": "subtotal"}, "r007": {"role": "total"}}}
    real = structure._arith_totals
    monkeypatch.setattr(structure, "_arith_totals", lambda s: {**real(s), "r007": ("total", ["r005", "r006"])})
    got = structure.word_totals_to_look_at(st)
    assert "r003" in got and "r005" not in got
    assert "r007" not in got                     # the arithmetic closes on it: kept off the list
    class El:
        ref = "book/p1/t1"
    prop = structure.propose(El(), {**st, "version": 3})
    line = next(x for x in prop if x.startswith("role r003 "))
    assert "# recorded" in line and "CHECK" in line and "data?" in line
    assert "CHECK" not in next(x for x in prop if x.startswith("role r005 "))


def test_the_roles_item_is_asked_again_of_units_refreshed_before():
    assert R.CHECKLIST >= 40 and R.ITEM_SINCE["roles"] == 40


def test_a_notes_block_held_by_the_footnotes_part_is_not_asked_a_note_again(monkeypatch):
    part = {"mark": "1", "text": "1. Including edible offal.", "ref": "book/p1/footnotes", "row": "r001", "page": 1, "scope": None,
            "box": None, "path": []}
    block = {**part, "ref": "book/p1/text", "row": "b006", "held_by": "book/p1/footnotes"}
    alone = {**part, "ref": "book/p2/text", "row": "b004", "page": 2, "held_by": "book/p2/footnotes"}
    pages = {1: [part, block], 2: [alone]}
    monkeypatch.setattr(cite, "page_footnotes", lambda slug, p: pages[p])
    got = [(n["ref"], n["row"]) for n in covnotes._fn_rows("book", [1, 2])]
    # p1: the part's line, once; p2: the part's lines are not on the page, so the block is the notes there
    assert got == [("book/p1/footnotes", "r001"), ("book/p2/text", "b004")]
