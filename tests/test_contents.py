"""R71: a contents page understood line by line (role, level), its hierarchy, and each printed page number linked to the pdf page and
the element it names. The regression case is the contents page of FAO's 1949 yearbook (pdf 2) as a vision model read it."""
import json
from pathlib import Path

from diga import contents as C, lib, readers, viewer
from diga.element import Element
from tests.test_folio import library, run  # noqa: F401  (the fixture)

FAO = json.loads((Path(__file__).parent / "data" / "fao1949_p2_contents.json").read_text(encoding="utf-8"))
# the printed numbers seen in that scan when the page was read: front matter in roman, a gap after printed 13, then a straight run
FAO_KNOWN = {2: ("roman", 3, "anchor"), 4: ("arabic", 4, "anchor"), 6: ("arabic", 13, "anchor"), 21: ("arabic", 32, "anchor"),
             24: ("arabic", 35, "glance"), 103: ("arabic", 114, "anchor")}


def _fake(monkeypatch, answer):
    monkeypatch.setattr(readers, "_ask", lambda image, prompt, max_tokens=16000: (json.loads(json.dumps(answer)), {"model": "fake", "usage": None}))


def test_fao_contents_page_lines_levels_and_table_roles():
    cols, rows, n = C.parse_answer(FAO)
    assert [c["id"] for c in cols] == ["label", "title", "page"] and len(rows) == 143
    assert n["roles"] == {"title": 1, "column-head": 4, "entry": 134, "continuation": 2, "footnote": 1, "page-number": 1}
    assert n["levels"] == {"section": 14, "table": 102, "subtable": 15, "group": 3} and n["leaders"] == 121
    by = {r["id"]: r for r in rows}
    assert by["r008"]["cells"] == {"label": "1", "title": "*Land use", "page": "13"}        # a printed asterisk is kept as printed
    assert by["r008"]["line"] == {"role": "entry", "level": "table", "leaders": True} and "role" not in by["r008"]
    assert by["r006"]["role"] == "section" and by["r006"]["line"]["level"] == "section"     # a heading with no page: a section row
    assert by["r001"]["role"] == "note" and by["r011"]["role"] == "section"                 # a title; a table that only heads its parts
    assert by["r003"]["box"] == [38.0, 173.0, 310.0, 183.0]                                 # box_2d is y-first


def test_page_numbers_are_placed_only_where_the_scan_says():
    k, n = FAO_KNOWN, 169
    assert C.pdf_of("32", k, n) == {"pdf": 21, "how": "anchor", "why": None}
    assert C.pdf_of("35", k, n)["how"] == "glance"
    r = C.pdf_of("33", k, n)                                   # between two seen pages with the same offset
    assert (r["pdf"], r["how"]) == (22, "between")
    r = C.pdf_of("21", k, n)                                   # between pages whose offsets differ: a gap in the scan, not guessed
    assert r["pdf"] is None and "does not run straight" in r["why"]
    r = C.pdf_of("120", k, n)                                  # past the last seen page: its offset carried
    assert (r["pdf"], r["how"]) == (109, "carried")
    assert "past the end of the scan" in C.pdf_of("200", k, n)["why"]
    r = C.pdf_of("1", k, n)                                    # would fall among the front matter's roman pages
    assert r["pdf"] is None and "roman" in r["why"]
    assert C.pdf_of("see p.", k, n)["why"] == "'see p.' is not a page number"
    assert C.pages_of("12, 45-47; iii") == ["12", "45", "iii"]


ANSWER = {"lines": [
    {"role": "running-head", "title": "YEARBOOK", "box_2d": [20, 300, 40, 700]},
    {"role": "title", "title": "*CONTENTS*", "box_2d": [60, 300, 80, 700]},
    {"role": "column-head", "title": "Page"},
    {"role": "entry", "level": "section", "title": "SECTION I - CROPS"},
    {"role": "entry", "level": "table", "label": "7", "title": "Production of maize", "page": "1", "leaders": True, "box_2d": [100, 100, 115, 900]},
    {"role": "entry", "level": "table", "label": "8", "title": "Rice", "page": "9", "leaders": True},
    {"role": "entry", "level": "subtable", "label": "A", "title": "By province", "page": "x9"},
    {"role": "continuation", "title": "SECTION I - CROPS (concluded)"},
    {"role": "entry", "level": "table", "label": "9", "title": "Cassava", "page": "1"},
    {"role": "entry", "level": "section", "title": "SECTION II - PRICES"},
    {"role": "bogus", "title": "something else"},
], "notes": ""}


def test_read_contents_links_check_viewer_and_corrections(library, monkeypatch, capsys):
    _fake(monkeypatch, ANSWER)
    assert run("anchor", "book", "--pdf-page", "1", "--printed", "1", "--seen", "page number 1 at the foot") == 0
    assert run("read", "book/p1", "--as", "contents", "--contents", "--reader", "vlm") == 0
    out = capsys.readouterr().out
    assert "read as contents" in out and "11 lines" in out and "3 table" in out
    el = Element(lib.Ref.parse("book/p1/contents"))
    st = el.state()
    assert st["kind"] == "table" and st["rows"]["r002"]["title"] == "CONTENTS" and st["marked"][("r002", "title")] == "*CONTENTS*"
    assert st["roles"]["r004"]["role"] == "section" and "r005" not in st["roles"]         # table tools see sections, notes and data rows
    v = C.view(el, st)
    e = {x["row"]: x for x in v["entries"]}
    assert v["kind"] == "contents" and v["structured"] and v["furniture"] == ["r001"]
    assert (e["r005"]["parent"], e["r005"]["depth"], e["r007"]["parent"]) == ("r004", 1, "r006")
    assert e["r008"]["continues"] == "r004" and e["r009"]["parent"] == "r004"             # the list carries on under its section
    assert e["r010"]["parent"] is None and e["r011"]["role"] == "other"
    ln = e["r005"]["links"][0]                                                          # printed 1 is pdf 1, where Table 7 was read
    assert (ln["pdf"], ln["how"], ln["element"], ln["name"]) == (1, "anchor", "book/p1/t7", "Table 7 · Production of maize")
    assert e["r006"]["links"][0]["pdf"] is None and "past the end of the scan" in e["r006"]["links"][0]["why"]
    assert "holds table 7, none names table 9" in e["r009"]["links"][0]["why"]
    what = [(p["row"], p["what"]) for p in v["problems"]]
    assert ("r007", "'x9' is not a page number") in what
    assert any(r == "r009" and "holds table 7, not 9" in w for r, w in what)            # page 1 holds another table …
    assert any(r == "r009" and "runs backwards" in w for r, w in what) and len(what) == 3   # … and comes after page 9
    assert [n["row"] for n in v["tree"]] == ["r004", "r010"] and [n["row"] for n in v["tree"][0]["children"]] == ["r005", "r006", "r009"]
    assert v["counts"]["entries"] == 6 and v["counts"]["to_element"] == 1 and v["counts"]["levels"] == {"section": 2, "table": 3, "subtable": 1}
    # the viewer's element carries it, and draws it
    ev = viewer.element_view("book/p1/contents")
    assert ev["contents"]["structured"] and ev["contents"]["entries"][4]["leaders"] is True
    assert viewer.element_view("book/p1/t7")["contents"] is None
    # what a line is can be corrected, and taken back
    assert run("contents", "book/p1/contents/r011", "--as", "entry", "--level", "group") == 0
    assert C.lines(el, el.state())["r011"] == {"role": "entry", "level": "group", "from": "event"}
    assert run("contents", "book/p1/contents/r011", "--as", "-") == 0
    assert C.lines(el, el.state())["r011"]["role"] == "other"
    capsys.readouterr()
    assert run("contents", "book/p1/contents") == 0
    out = capsys.readouterr().out
    assert "-> book/p1/t7" in out and "CHECK r007" in out and "6 entries" in out
    assert run("contents", "book") == 0
    assert "book/p1/contents  contents  11 lines, 6 entries" in capsys.readouterr().out


def test_a_plain_contents_table_is_said_to_be_plain_and_a_list_running_backwards_is_found(library, tmp_path, capsys):
    t = tmp_path / "c.csv"
    t.write_text("label,title,page\n1,Wheat,12\n2,Rye,15\n", encoding="utf-8")
    assert run("import", "book/p1/contents", str(t), "--method", "typed") == 0
    el = Element(lib.Ref.parse("book/p1/contents"))
    assert C.is_contents(el) and not C.view(el, el.state())["structured"]
    capsys.readouterr()
    run("contents", "book")
    assert "read as a plain table" in capsys.readouterr().out
    for r, lv in (("r001", "table"), ("r002", "table")):
        C.set_line(el, r, "entry", lv, "test")
    assert C.view(el, el.state())["structured"]
    ents = [{"row": "a", "role": "entry", "level": "table", "page": "40", "pages": ["40"]},
            {"row": "b", "role": "entry", "level": "table", "page": "14", "pages": ["14"]}]
    assert "runs backwards" in C.check(ents)[0]["what"] and C.check(ents, "index") == []


def test_a_misread_glance_does_not_place_pages():
    """IIA 1938-39: pdf 1065 was glanced as '65' in a run 1027 … 1035; it must not carry printed 64 to pdf 1064."""
    known = {1040: ("arabic", 1027, "glance"), 1044: ("arabic", 1031, "glance"), 1048: ("arabic", 1035, "anchor"), 1065: ("arabic", 65, "glance")}
    run_ = C.in_run(known)
    assert 1065 not in run_ and len(run_) == 3
    assert C.pdf_of("64", run_, 1100)["pdf"] == 77 and C.pdf_of("1033", run_, 1100)["pdf"] == 1046      # by the run's offset, not pdf 1064
    assert C.in_run({5: ("roman", 3, "anchor"), 9: ("arabic", 1, "glance"), 10: ("arabic", 2, "glance")}).keys() == {5, 9, 10}


def test_a_register_in_page_order_is_checked_and_an_alphabetical_list_is_not():
    """Indisch Verslag 1940: the 'Register' is a list of tables in page order (III, IV, XXIX, 1, 3, 9 …), not an index."""
    def ents(pages):
        return [{"row": f"r{i}", "role": "entry", "level": "table", "page": p, "pages": [p]} for i, p in enumerate(pages)]
    reg = ents(["III", "IV", "XXIX", "1", "3", "9", "7", "12", "15"])
    assert C.which(reg) == "contents" and "runs backwards" in C.check(reg, C.which(reg))[0]["what"]
    idx = ents(["40", "12", "88", "3", "51", "9", "70"])
    assert C.which(idx) == "index" and C.check(idx, "index") == []


def test_another_printed_column_is_kept(library, monkeypatch, capsys):
    """Indisch's lists print a former number beside the number: a column of the page, not to be dropped."""
    ans = {"lines": [{"role": "column-head", "title": "Onderwerp"},
                     {"role": "entry", "level": "table", "label": "1", "extra": {"Vorig No.": "3"}, "title": "Bevolking", "page": "1"},
                     {"role": "entry", "level": "table", "label": "2", "title": "Landbouw", "page": "4"}]}
    cols, rows, _ = C.parse_answer(ans)
    assert [c["id"] for c in cols] == ["label", "vorig_no", "title", "page"] and cols[1]["name"] == "Vorig No."
    assert rows[1]["cells"] == {"label": "1", "vorig_no": "3", "title": "Bevolking", "page": "1"} and rows[2]["cells"]["vorig_no"] == ""
    t = library / "c.csv"                      # a plain reading with the former number; a contents reading without it is not adopted
    t.write_text("no,vorig_no,title,page\n1,3,Bevolking,1\n2,,Landbouw,4\n", encoding="utf-8")
    assert run("import", "book/p1/reg", str(t), "--method", "typed") == 0
    _fake(monkeypatch, {"lines": [x if "extra" not in x else {k: v for k, v in x.items() if k != "extra"} for x in ans["lines"]]})
    capsys.readouterr()
    assert run("reread", "book/p1/reg", "--contents", "--adopt", "structured") != 0
    assert "vorig_no" in capsys.readouterr().err and Element(lib.Ref.parse("book/p1/reg")).state()["rows"]["r001"]["vorig_no"] == "3"
    _fake(monkeypatch, ans)
    assert run("reread", "book/p1/reg", "--contents", "--adopt", "structured") == 0
    st = Element(lib.Ref.parse("book/p1/reg")).state()
    assert st["rows"]["r002"]["vorig_no"] == "3" and C.entries(Element(lib.Ref.parse("book/p1/reg")), st)[1]["label"] == "1"
