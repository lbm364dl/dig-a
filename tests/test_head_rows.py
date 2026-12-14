"""A line of column heads printed inside a table's body (role head) and the refresh item that raises one left as data.

iia-1938-39 prints the southern hemisphere's own periods ('HÉMISPHÈRE SUD | 1928-29/1932-33 | 1933-34 …') inside tables headed
'1928-1932 | 1933 …', and often the block's periods as the first line of the body; fao-crops-1949 p43 has a line of real figures
(1673 | 1768 | 2006 | 1675: thousands written without their point) that only looks like years."""
import csv
import json

from diga import checks, items as I, structure
from diga.element import Element
from diga import lib

from test_diga import library, run  # noqa: F401  (the fixture)
from test_refresh import _accept, _list
from test_progress import clock  # noqa: F401  (the fixture)

COLS = "label,a1,a2,a3,a4"
SPLIT = """^1 PAYS = label
^1 Area = a1..a2
^1 Production = a3..a4
HÉMISPHÈRE NORD | 1928-1932 | 1933 | 1928-1932 | 1933
Chine | 10 | 20 | 100 | 200
Corée | 5 | 6 | 50 | 60
{total} Totaux | 15 | 26 | 150 | 260
HÉMISPHÈRE SUD | 1928-29/ 1932-33 | 1933-34 | 1928-29/1932-33 | 1933-34
Argentine | 7 | 8 | 70 | 80
Chili | 1 | 2 | 10 | 20
{total} Totaux | 8 | 10 | 80 | 100
"""


def _typed(library, text, name, cols=COLS):
    f = library / f"{name}.txt"
    f.write_text(text, encoding="utf-8")
    assert run("import", f"book/p1/{name}", str(f), "--lines", "--columns", cols, "--method", "typed") == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


def test_period_lines_are_found_under_the_header_and_inside_the_body(library):
    st = _typed(library, SPLIT, "t20").state()
    got = {g["row"]: g["first"] for g in I.period_head_rows(st)}
    assert got == {"r001": True, "r005": False}
    # a line that repeats the header's own leaf texts counts like a period line
    st2 = {"kind": "table", "columns": [{"id": c} for c in ["l", "a", "b", "c"]],
           "header": [{"text": t, "cols": [c], "levels": [1, 1]} for t, c in (("Pays", "l"), ("Blé", "a"), ("Seigle", "b"), ("Orge", "c"))],
           "rows": {"r001": {"l": "France", "a": "1", "b": "2", "c": "3"}, "r002": {"l": "", "a": "Blé", "b": "Seigle", "c": "Orge"},
                    "r003": {"l": "Italie", "a": "4", "b": "5", "c": "6"}}, "roles": {}}
    assert [g["row"] for g in I.period_head_rows(st2)] == []          # cell for cell the header: the head-row item's, not this one's
    st2["rows"]["r002"]["c"] = "1934"                                  # two of the header's heads and a period
    assert [g["row"] for g in I.period_head_rows(st2)] == ["r002"]
    # a recorded role takes it off: a head line said
    st2["roles"] = {"r002": {"role": "head"}}
    assert I.period_head_rows(st2) == []


def test_a_row_of_real_figures_between_1600_and_2099_is_not_a_period_line():
    def st_(*vals):
        return {"kind": "table", "columns": [{"id": c} for c in ["l", "a", "b", "c", "d", "e"]], "roles": {},
                "rows": {"r001": {"l": "Canada", "a": "12", "b": "13", "c": "14", "d": "15", "e": "x"},
                         "r002": {"l": "United States", **dict(zip("abcde", vals))}}}
    assert I.period_head_rows(st_("1673", "1768", "2006", "1675", "Etats-Unis")) == []       # fao-crops-1949 p43
    assert I.period_head_rows(st_("1912", "1957", "1933", "1904", "")) == []
    assert I.period_head_rows(st_("1950", "1948", "1951", "1949", "")) == []
    assert I.period_head_rows(st_("1673", "1768", "2006", "", "")) == []
    # periods in order, newest first, a block starting again, one head out of its place (a misread): heads
    assert [g["row"] for g in I.period_head_rows(st_("1913", "1925", "1938", "", ""))] == ["r002"]
    assert [g["row"] for g in I.period_head_rows(st_("1938", "1937", "1936", "1935", ""))] == ["r002"]
    assert [g["row"] for g in I.period_head_rows(st_("1932", "1932", "1933", "1932", ""))] == ["r002"]
    assert [g["row"] for g in I.period_head_rows(st_("1935", "1936", "1928-1932", "1933", "1934"))] == ["r002"]
    assert [g["row"] for g in I.period_head_rows(st_("1933", "1934", "1935", "1910", "1937"))] == ["r002"]


def test_the_refresh_list_says_header_for_the_first_line_and_role_head_further_down(library, tmp_path, clock):
    _accept(tmp_path)
    _typed(library, SPLIT, "t20")
    assert run("name", "book/p1/t20", "--ours", "Area and production by hemisphere") == 0
    its = {it["cells"][0]: it for it in _list()["items"] if str(it.get("key", "")).startswith("period-line-")}
    assert set(its) == {"r001", "r005"} and all(it["kind"] == "structure" for it in its.values())
    from diga import refresh as R
    assert 17 <= R.ITEM_SINCE["structure"] <= R.CHECKLIST    # units refreshed before are listed again for this kind (29 since c048)
    assert "directly under the recorded header" in its["r001"]["what"] and "dig-a structure book/p1/t20 --apply" in its["r001"]["fix"]
    assert "dig-a drop book/p1/t20/r001 --seen" in its["r001"]["fix"]
    assert "dig-a role book/p1/t20/r005 --as head" in its["r005"]["fix"] and "dig-a looked book/p1/t20" in its["r005"]["fix"]
    assert run("role", "book/p1/t20/r005", "--as", "head") == 0
    keys = [it["cells"][0] for it in _list()["items"] if str(it.get("key", "")).startswith("period-line-")]
    assert keys == ["r001"]
    # figures that only look like years: answered, and the item stays off while the line says the same
    k = its["r001"]["key"]
    assert run("looked", "book/p1/t20", "--item", k, "--seen", "HÉMISPHÈRE NORD 1928-1932 1933", "--because", "test") == 0
    assert not [it for it in _list()["items"] if str(it.get("key", "")).startswith("period-line-")]


def test_role_head_is_no_data_line_for_sums_and_the_export(library, tmp_path):
    el = _typed(library, SPLIT, "t20")
    assert run("role", "book/p1/t20/r005", "--as", "head") == 0
    st = el.state()
    assert st["roles"]["r005"]["role"] == "head" and "head" in structure.ROLES
    # sums: the head line adds nothing (it would break the grand total of both blocks: 1928+…); the block totals close
    rel = [r for r in checks.table_sums(st) if r["axis"] == "rows"]
    assert not any("r005" in r.get("members", []) for r in rel)
    assert all("r005" not in str(r.get("terms", "")) for r in rel)
    assert {"r004", "r008"} <= {r["total"] for r in rel if r.get("holds", True)}
    # the export: no data record for the head line; the lines under it carry its _ref and its texts
    out = tmp_path / "t20.csv"
    assert run("export", "book/p1/t20", "--out", str(out)) == 0
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    refs = [r["_ref"].rsplit("/", 1)[-1] for r in rows]
    assert "r005" not in refs and "r001" in refs and len(rows) == 7
    arg = next(r for r in rows if r["label"] == "Argentine")
    assert arg["_head"].endswith("/r005") and arg["_heads"] == ("label=HÉMISPHÈRE SUD; a1=1928-29/ 1932-33; a2=1933-34; "
                                                                "a3=1928-29/1932-33; a4=1933-34")
    assert next(r for r in rows if r["label"] == "Chine")["_head"] == ""          # above the head line: the table's header only
    side = json.loads(open(str(out) + ".diga.json", encoding="utf-8").read())
    f = side["faithful"]
    assert f["head_rows"] == [{"row": "r005", "heads": {"label": "HÉMISPHÈRE SUD", "a1": "1928-29/ 1932-33", "a2": "1933-34",
                                                         "a3": "1928-29/1932-33", "a4": "1933-34"}, "rows": ["r006", "r007", "r008"]}]
    assert next(r for r in f["rows"] if r["id"] == "r006")["head"] == "r005" and "head" not in next(r for r in f["rows"] if r["id"] == "r002")
    assert "_head" in side["forms"]["csv"]
    # the structure file and the lines syntax know the role
    assert structure.parse_structure("role r005 head\n", st)["roles"] == [("r005", "head", False)]
    from diga.element import from_lines
    assert from_lines("{head} HÉMISPHÈRE SUD | 1933-34 | 1934-35 | 1933-34 | 1934-35\n", COLS.split(","))[1][0]["role"] == "head"


def test_a_table_with_no_head_line_exports_as_before(library, tmp_path):
    _typed(library, SPLIT, "t21")
    out = tmp_path / "t21.csv"
    assert run("export", "book/p1/t21", "--out", str(out)) == 0
    assert open(out, encoding="utf-8").readline().strip() == "_ref,label,a1,a2,a3,a4,_role,_spans"


def test_check_pin_does_not_compare_the_figures_of_a_head_line(library):
    from diga import pin
    el = _typed(library, SPLIT, "t20")
    assert run("role", "book/p1/t20/r005", "--as", "head") == 0
    st = el.state()
    both = ["paddle", "rapid"]
    cells = [{"row": "r005", "col": "a2", "status": "differs", "token": "1934-35", "engines": both, "how": "grid", "box": [10, 10, 20, 12]},
             {"row": "r006", "col": "a1", "status": "differs", "token": "9", "engines": both, "how": "grid", "box": [10, 20, 20, 22]}]
    side = {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "noise": pin.NOISE_CODE, "engines": both,
            "skew": 0, "pitch": None, "cells": cells, "at": lib.now()}
    lib.write_json(pin.sidecar_path(el), {**side, "counts": pin.counts(side)})
    run("check", "book/p1/t20")
    got = {(i["row"], i["col"]) for i in el.open_issues() if i["found_by"] == "check:pin"}
    assert got == {("r006", "a1")}           # the data line's figure is compared; the head line's period is not
