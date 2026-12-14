"""Sums of tables whose totals are recorded (checks.block_sums): a block total printed one column to the right of its lines, a page
total of block totals and a carried line, a quantity over two columns (numfmt sub_units), cells not fully read."""
import dataclasses

from diga import checks, explain, numfmt

REIS = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}], "sub_units": [{"mark": "lb.", "radix": 32}]}})
COLS = ["label", "pais", "qty", "qty_sub", "valor_pais", "valor_merc", "imp"]


def table(lines):
    """lines: (role, label, pais, qty, qty_sub, valor_pais, valor_merc, imp)."""
    rows, roles = {}, {}
    for k, (role, *cells) in enumerate(lines, 1):
        rid = f"r{k:03d}"
        rows[rid] = dict(zip(COLS, cells))
        if role:
            roles[rid] = {"role": role}
    return {"columns": [{"id": c} for c in COLS], "rows": rows, "roles": roles, "header": [], "spans": {}}


def page(pesca="493", total_qty="1.202", merc2="9$000"):
    """Three goods, each a block of country lines with its value total one column to the right and its quantity total on the next
    line; a line carried from the page before; the page total. A kind of sum is believed on two closing figures of its own."""
    return table([
        ("carried", "", "Transporte", "10", "30", "1$000", "50$000", "5$000"),
        (None, "Assucar", "Dinamarca", "100", "8", "2$000", "", ""),
        (None, "", "Hollanda", "15", "", "3$500", "", ""),
        ("subtotal", "", "", "", "", "", "6$500", "0$650"),
        ("subtotal", "", "", "126", "6", "", "", ""),
        ("units", "", "", "", "lb.", "", "", ""),
        (None, "Bolachas", "Suecia", "112", "20", "4$000", "", ""),
        (None, "", "Pesca", pesca, "20", "5$000", "", ""),
        (None, "", "Consumo", "595", "24", "", "", ""),
        ("subtotal", "", "", "", "", "", merc2, "0$900"),
        ("subtotal", "", "", total_qty, "", "", "", ""),
        (None, "Cera", "Suecia", "7", "", "1$000", "", ""),
        (None, "", "Pesca", "8", "", "1$500", "", ""),
        ("subtotal", "", "", "", "", "", "2$500", "0$250"),
        ("subtotal", "", "", "15", "", "", "", ""),
        ("total", "", "", "", "", "", "68$000", "6$800"),
    ])


def rels(st):
    return [r for r in checks.table_sums(st, REIS) if r.get("terms")]


def test_block_totals_in_the_next_column_and_page_total_close():
    rs = rels(page())
    by = {(r["total"], r["at"]): r for r in rs}
    assert by[("r004", "valor_merc")]["of"] == "block, total in the next column" and by[("r004", "valor_merc")]["member_col"] == "valor_pais"
    assert by[("r004", "valor_merc")]["members"] == ["r001", "r002", "r003"]            # the carried line adds into the first block
    # the page total closes in both its columns: found across the columns (mine_sums), and so not tried a second time here
    assert ("r016", "valor_merc") not in by and any(r["total"] == "r016" and not r["bad"] for r in checks.table_sums(page(), REIS))
    assert all(r["matches"] == 1 and not r["bad"] for r in rs), [(r["total"], r["at"], r["bad"]) for r in rs]


def test_quantity_over_two_columns_adds_as_one():
    by = {(r["total"], r["at"]): r for r in rels(page())}
    q = by[("r005", "qty")]
    assert q["radix"] == 32 and q["sub_col"] == "qty_sub" and q["matches"] == 1         # 10 30 + 100 8 + 15 = 126 6 (32 to one)
    assert by[("r011", "qty")]["matches"] == 1                                          # 112 20 + 493 20 + 595 24 = 1.202 0


def test_a_misread_digit_in_a_quantity_is_found_and_explained():
    st = page(pesca="403")
    q = next(r for r in rels(st) if (r["total"], r["at"]) == ("r011", "qty"))
    assert q["bad"] and q["bad"][0]["diff_text"] == "90 + 0/32"
    tried = explain.attempt(st, q, q["bad"][0], rels(st), REIS)
    assert tried["explain"] and (tried["explain"]["row"], tried["explain"]["col"], tried["explain"]["value"]) == ("r008", "qty", "493")


def test_a_cell_not_fully_read_makes_its_sum_unchecked_not_failed():
    q = next(r for r in rels(page(pesca="4?3")) if (r["total"], r["at"]) == ("r011", "qty"))
    assert not q["bad"] and q["unchecked"] == ["r008"]


def test_a_failing_block_total_is_reported_on_the_total():
    st = page(merc2="9$100")
    b = next(r for r in rels(st) if (r["total"], r["at"]) == ("r010", "valor_merc"))
    assert b["bad"] == [{"row": "r010", "col": "valor_merc", "printed": 9100, "sum": 9000,
                         "printed_text": "9$100", "sum_text": "9$000", "diff_text": "0$100"}]      # written as the book writes them


def test_a_page_total_right_by_the_lines_of_a_block_total_that_is_off_is_no_failure():
    st = page(merc2="9$100")                      # the block total is 100 too high; the page total (68$000) adds the lines
    t = next(r for r in rels(st) if (r["total"], r["at"]) == ("r016", "valor_merc"))
    assert not t["bad"] and t["through"] == ["r010"]


def test_no_sub_unit_declared_no_quantity_over_two_columns():
    plain = dataclasses.replace(REIS, sub_units=())
    assert not [r for r in checks.table_sums(page(), plain) if r.get("radix")]


def test_blocks_end_at_item_headings_and_rounded_totals_agree():
    st = {"columns": [{"id": c} for c in ("label", "a")], "header": [], "spans": {},
          "rows": {"r1": {"label": "x", "a": "136"}, "r2": {"label": "ITEM", "a": ""}, "r3": {"label": "p", "a": "0.2"}, "r4": {"label": "q", "a": "1.3"},
                   "r5": {"label": "Total", "a": "1"}, "r6": {"label": "ITEM", "a": ""}, "r7": {"label": "p", "a": "2"}, "r8": {"label": "q", "a": "3"},
                   "r9": {"label": "Total", "a": "5"}, "r10": {"label": "ITEM", "a": ""}, "r11": {"label": "p", "a": "2"}, "r12": {"label": "q", "a": "4"},
                   "r13": {"label": "Total", "a": "6"}},
          "roles": {"r2": {"role": "item"}, "r5": {"role": "total"}, "r6": {"role": "item"}, "r9": {"role": "total"}, "r10": {"role": "item"}, "r13": {"role": "total"}}}
    rs = {r["total"]: r for r in checks.table_sums(st) if r.get("terms")}
    assert rs["r5"]["members"] == ["r3", "r4"] and rs["r5"]["near"] and not rs["r5"]["bad"]     # 1 for 1.5: rounded to its last place
    assert rs["r9"]["matches"] == 1 and rs["r13"]["matches"] == 1



def test_a_heading_inside_a_section_does_not_cut_the_sections_total_off_the_lines_above_it():
    # fao-crops-1953 pdf 178: ASIA, Burma, Ceylon, the heading 'China' over '22 provinces and Taiwan', India, Total of all of them
    lab = [("ASIA", "", "section"), ("Burma", "0.1", None), ("Ceylon", "1.9", None), ("China", "", "item"),
           ("22 provinces and Taiwan", "11.5", None), ("India", "9.0", None), ("Total", "22.5", "total"),
           ("AFRICA", "", "section"), ("Egypt", "16.5", None), ("Union of South Africa", "86.2", None), ("Total", "102.7", "total")]
    st = {"columns": [{"id": "label"}, {"id": "a"}], "header": [], "spans": {},
          "rows": {f"r{k:03d}": {"label": l, "a": v} for k, (l, v, _) in enumerate(lab, 1)},
          "roles": {f"r{k:03d}": {"role": r} for k, (_, _, r) in enumerate(lab, 1) if r}}
    rs = {r["total"]: r for r in checks.table_sums(st) if r.get("terms")}
    assert rs["r007"]["members"] == ["r002", "r003", "r005", "r006"] and rs["r007"]["matches"] == 1 and not rs["r007"]["bad"]
    assert rs["r011"]["matches"] == 1
    # where the item's own lines are its block, that block is still the one taken
    st["rows"]["r007"]["a"] = "20.5"
    rs = {r["total"]: r for r in checks.table_sums(st) if r.get("terms")}
    assert rs["r007"]["members"] == ["r005", "r006"] and rs["r007"]["matches"] == 1


# ---- R85: a figure changed against what every reading has ------------------------------------------------------------------------

import pytest
from diga import cli, lib
from diga.element import Element


@pytest.fixture
def book(tmp_path, monkeypatch):
    import pymupdf
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(["Bantam 120 30", "Batavia 200 45", "West-Java 493 75", "Total 813 150"]):
        page.insert_text((72, 100 + 20 * i), line)
    doc.save(tmp_path / "book.pdf")
    assert cli.main(["add", str(tmp_path / "book.pdf"), "--slug", "book", "--from", "made for the test"]) == 0
    return tmp_path


def read_twice(tmp, body):
    t = tmp / "t.csv"
    t.write_text(body, encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(t), "--method", "typed by hand"]) == 0
    t.write_text(body.replace("Bantam,120", "Bantam,121"), encoding="utf-8")          # a second reading: it differs on another line, agrees on the rest
    assert cli.main(["import", "book/p1/t", str(t), "--method", "typed again"]) == 0
    return Element(lib.Ref.parse("book/p1/t"))


def test_a_change_against_agreeing_readings_with_no_sum_leaves_a_doubt(book, capsys):
    el = read_twice(book, "region,maize\nBantam,120\nBatavia,200\nWest-Java,493\n")          # no total: nothing to add up
    assert cli.main(["fix", "book/p1/t/r003/maize", "--to", "403", "--seen", "403", "--reason", "the OCR reads 403"]) == 0
    st = el.state()
    iss = [i for i in st["issues"].values() if i["open"] and (i["row"], i["col"]) == ("r003", "maize")]
    assert st["rows"]["r003"]["maize"] == "403" and len(iss) == 1
    assert iss[0]["found_by"] == "disagreement:overruled" and iss[0]["use"] == "403" and "'493'" in iss[0]["reason"]
    assert "a doubt is left for a person" in capsys.readouterr().out


def test_a_change_a_sum_backs_leaves_none(book, capsys):
    el = read_twice(book, "region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,45,8\nWest-Java,403,75,15\nTotal,813,150,30\n")
    assert cli.main(["fix", "book/p1/t/r003/maize", "--to", "493", "--seen", "493", "--reason", "the tail of a 9"]) == 0
    assert not [i for i in el.state()["issues"].values() if i["open"] and i["found_by"] == "disagreement:overruled"]
    assert "backed by arithmetic" in capsys.readouterr().out


def test_one_reading_has_no_say(book):
    t = book / "t.csv"
    t.write_text("region,maize\nBantam,120\nBatavia,200\nWest-Java,493\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(t), "--method", "typed by hand"]) == 0
    assert cli.main(["fix", "book/p1/t/r003/maize", "--to", "403", "--seen", "403", "--reason", "x"]) == 0
    assert not [i for i in Element(lib.Ref.parse("book/p1/t")).state()["issues"].values() if i["open"]]


def _one(rows, roles):
    return {"columns": [{"id": c} for c in ("label", "a")], "header": [], "spans": {},
            "rows": {r: {"label": l, "a": a} for r, l, a in rows}, "roles": {r: {"role": x} for r, x in roles.items()}}


def test_parts_and_their_total_are_not_judged_part_by_part():
    """'Pays étrangers', 'Colonies', then the total, the colony line printed among the foreign ones: the parts are not tried."""
    blocks, roles = [], {}
    for k, (lines, pe, col, tot) in enumerate([(("34", "116", "14", "27"), "177", "14", "191"), (("5", "6", "7"), "11", "7", "18"), (("1", "2", "3"), "3", "3", "6")]):
        blocks.append((f"h{k}", "ITEM", "")); roles[f"h{k}"] = "item"
        blocks += [(f"l{k}{i}", "x", v) for i, v in enumerate(lines)]
        blocks += [(f"p{k}", "Pays étrangers", pe), (f"c{k}", "Colonies", col), (f"t{k}", "", tot)]
        roles.update({f"p{k}": "subtotal", f"c{k}": "subtotal", f"t{k}": "total"})
    rs = [r for r in checks.table_sums(_one(blocks, roles)) if r.get("terms")]
    assert {r["total"] for r in rs} == {"t0", "t1", "t2"} and all(r["matches"] == 1 for r in rs)


def test_a_block_total_with_the_page_total_right_under_it_is_still_tried():
    st = page()
    del st["rows"]["r015"]                         # the page total now stands directly under the last block's value total
    st["roles"].pop("r015")
    assert any((r["total"], r["at"], r["matches"]) == ("r014", "valor_merc", 1) for r in rels(st))


def test_a_sum_across_columns_with_an_unread_cell_is_not_failed():
    st = {"columns": [{"id": c} for c in ("label", "a", "b", "c")], "header": [], "spans": {}, "roles": {},
          "rows": {"r1": {"label": "x", "a": "1?", "b": "20", "c": "30"}, "r2": {"label": "y", "a": "5", "b": "6", "c": "7"},
                   "r3": {"label": "z", "a": "1", "b": "1", "c": "1"}, "r4": {"label": "Total", "a": "16", "b": "27", "c": "38"}}}
    rel = next(r for r in checks.table_sums(st) if r["total"] == "r4")
    assert not rel["bad"] and [(b["row"], b["col"]) for b in rel["unread"]] == [("r4", "a")]


def test_a_carried_line_a_block_total_adds_is_not_added_again_in_the_page_total():
    lab = [("Report", "10", "carried"), ("a", "50", None), ("b", "65", None), ("", "125", "subtotal"), ("c", "7", None), ("d", "8", None),
           ("", "15", "subtotal"), ("e", "2", None), ("f", "3", None), ("", "5", "subtotal"), ("Total", "145", "total")]
    st = {"columns": [{"id": "label"}, {"id": "a"}], "header": [], "spans": {},
          "rows": {f"r{k:03d}": {"label": l, "a": v} for k, (l, v, _) in enumerate(lab, 1)},
          "roles": {f"r{k:03d}": {"role": r} for k, (_, _, r) in enumerate(lab, 1) if r}}
    rs = {r["total"]: r for r in checks.table_sums(st) if r.get("terms")}
    assert rs["r004"]["members"] == ["r001", "r002", "r003"] and rs["r004"]["matches"] == 1
    assert rs["r011"]["members"] == ["r004", "r007", "r010"] and rs["r011"]["unbelieved"] == "closes"    # one page total: closes
