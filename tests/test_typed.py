"""R111: figures come from the readers; an agent's eye only where they still disagree, and then with what it saw.

Seen on tabgencom-fr-1928-p1 pdf 62 (imp, Embarcations, valeurs): the vision model and both OCR engines read 1.731; an agent typed the
whole table (import-4c36e0c3, one note for the table: "every cell compared with 260 dpi crops …") with 1.734, and nothing recorded why.
Pairing artefacts measured on the library: pdf 66 exp (the model slid its labels a line against the figures: 'Papiers' beside the
figures of 'Tissus de laine'), pdf 113 expA ('Aéronefs' printed under each country), a line read shifted by a column. Fixtures are
shaped like those lines; the real library is not needed."""
import pymupdf
import pytest

from diga import cli, lib, numfmt, printed, refresh, typed
from diga.element import Element, table
from diga.lib import Ref

COLS = ["label", "unit", "c02", "c03", "c04", "c05", "c06"]
VLM_P62 = [["Embarcations", "T. de j.", "10.070", "1.731", "10.070", "1.731", "12"],
           ["Bateaux à vapeur", "Idem", "3", "406", "3", "406", "_"],
           ["Voitures", "Idem", "1.112", "8.950", "1.112", "8.950", "4"]]


def run(*argv):
    return cli.main(list(argv))


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    doc.new_page()
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert run("add", str(pdf), "--slug", "book", "--from", "made for the test") == 0
    return tmp_path


def vlm(ref: str, lines: list[list[str]], cols=COLS) -> Element:
    el = Element(Ref.parse(ref))
    c, r = table(cols, [[("" if v == "_" else v) for v in line] for line in lines])
    el.add_reading("table", c, r, {"reader": "vlm", "model": "Qwen/Qwen3.8-27B"}, "a unit")
    return el


def typed_base(el: Element, lines: list[list[str]], cols=COLS) -> None:
    """A table an agent typed before R111 (import, adopted fresh): written straight to the record, as the old import did."""
    c, r = table(cols, [[("" if v == "_" else v) for v in line] for line in lines])
    rd = el.add_reading("table", c, r, {"reader": "import", "model": None, "how": "every cell compared with 260 dpi crops"}, "a unit")
    el.adopt(rd["id"], "every cell compared with 260 dpi crops; heading rows added, dashes restored, slides fixed", "a unit")


def lines_file(tmp_path, text: str):
    f = tmp_path / "t.txt"
    f.write_text(text)
    return str(f)


def test_the_typed_figure_that_differs_from_the_model_is_found(book):
    el = vlm("book/p1/imp", VLM_P62)
    typed_base(el, [["Embarcations", "T. de j.", "10.070", "1.734", "10.070", "1.734", "12"]] + VLM_P62[1:])
    d = typed.disagreements(el)
    assert [(x["row"], x["col"], x["typed"], [m["value"] for m in x["model"]]) for x in d["cells"]] == [
        ("r001", "c03", "1.734", ["1.731"]), ("r001", "c05", "1.734", ["1.731"])]
    assert [x["row"] for x in typed.unanswered(el)] == ["r001", "r001"]       # nothing says what is printed


def test_labels_slid_by_the_model_and_repeated_labels_are_no_disagreement(book):
    # pdf 66 exp: the model's labels sit a line above their figures; the agent's typing put them back. Lines pair by their figures
    model = [["Tissus de coton", "Idem", "144", "798", "69", "339", "_"], ["Tissus de laine", "Idem", "70", "753", "69", "736", "_"],
             ["Papiers", "Idem", "116", "151", "116", "151", "_"], ["Ouvrages en peau", "Idem", "14", "146", "14", "146", "_"]]
    el = vlm("book/p1/exp", model)
    typed_base(el, [["Fils de laine", "Idem...", "144", "798", "69", "339", "_"], ["Tissus de coton", "Idem...", "70", "753", "69", "736", "_"],
                    ["Tissus de laine", "Idem...", "116", "151", "116", "151", "_"], ["Papiers", "Idem...", "14", "146", "14", "146", "_"]])
    assert typed.disagreements(el)["cells"] == []


def test_a_line_read_shifted_by_a_column_pairs_by_its_values(book):
    # iia p319 r019/c11: the per-cell story paired a typed 17,0 with the model's 'Colombia' (the model read the line a column over)
    cols = ["label", "c01", "c02", "c03"]
    el = vlm("book/p1/t1", [["", "Colombia", "12,5", "17,1"], ["Chile", "3,0", "4,1", "5,2"]], cols)
    typed_base(el, [["Colombia", "12,5", "17,0", "_"], ["Chile", "3,0", "4,1", "5,2"]], cols)
    d = typed.disagreements(el)
    assert [(x["col"], x["typed"], x["model"][0]["value"]) for x in d["cells"]] == [("c02", "17,0", "17,1")]    # not 'Colombia'


def test_a_figure_the_model_set_on_another_line_is_no_disagreement(book):
    # mappas p226 r004: the model put the block's value and duty on the line of Rio da Prata; the agent typed them on the line below
    cols = ["label", "qty", "valor", "direitos"]
    el = vlm("book/p1/mappa", [["Rio da Prata", "3.437½", "3.585$280", "285$465"], ["Lisboa", "120", "4.078$080", ""]], cols)
    typed_base(el, [["Rio da Prata", "3.437½", "3.585$280", "_"], ["Lisboa", "120", "4.078$080", "285$465"]], cols)
    assert typed.disagreements(el)["cells"] == []
    typed_base(el, [["Rio da Prata", "3.437½", "3.585$280", "_"], ["Lisboa", "120", "4.078$080", "285$405"]], cols)
    assert [(x["row"], x["col"]) for x in typed.disagreements(el)["cells"]] == [("r001", "direitos"), ("r002", "direitos")]


def test_a_footnote_key_or_a_merged_line_is_no_figure_changed(book):
    # fao-crops-1949 p35 r048: typed '17) 184', the model '184'; fao-crops-1952 p96 r028: the model read two lines into one cell;
    # iia p401 r047: the model read the label 'India 7)' a column over, where the agent typed 1,1 (the line's 1,1 is a column on)
    cols = ["label", "a", "b", "c"]
    el = vlm("book/p1/fao", [["Chile", "184", "33 180\n31 150", "India 7)"], ["Peru", "12", "40", "1,1"]], cols)
    typed_base(el, [["Chile", "17) 184", "31150", "1,1"], ["Peru", "12", "40", "1,1"]], cols)
    assert typed.disagreements(el)["cells"] == []
    typed_base(el, [["Chile", "17) 185", "31150", "2,1"], ["Peru", "12", "40", "1,1"]], cols)
    assert [x["col"] for x in typed.disagreements(el)["cells"]] == ["a", "c"]
    # mappas p3 r011: the model took the cifrão for an 8; p192 r045: a 6 typed where the model read 0 is a figure changed
    reis = numfmt.Format(parts=(("$", 1000),))
    assert printed.differ(printed.read("476.003$868", fmt=reis), printed.read("476.0038868", fmt=reis)) == ("separators",)
    assert not printed.same_number("365$500", "305$500", reis)
    assert not printed.same_number("1?4$000", "174$000", reis)         # a held digit is no mark: the model's reading of it is a disagreement


@pytest.mark.typed
def test_import_refuses_figures_no_reader_read(book, tmp_path, capsys):
    vlm("book/p1/imp", VLM_P62)
    whole = "\n".join(" | ".join(line) for line in [["Embarcations", "T. de j.", "10.070", "1.734", "10.070", "1.734", "12"]] + VLM_P62[1:])
    cols = ",".join(COLS)
    assert run("import", "book/p1/imp", lines_file(tmp_path, whole), "--lines", "--columns", cols, "--method", "typed", "--adopt", "retyped") == 1
    err = capsys.readouterr()
    assert "2 figures" in err.err + err.out and "r001/c03 '1.734'" in err.err + err.out
    assert Element(Ref.parse("book/p1/imp")).state()["base"].startswith("vlm-")                        # nothing kept


@pytest.mark.typed
def test_structure_rebuilt_from_the_readers_figures_passes(book, tmp_path):
    # a heading restored, a slid line moved back, a merged cell split: the figures are the readers'; no doubt, nothing refused
    cols = ["label", "c01", "c02"]
    vlm("book/p1/t2", [["Bantam", "120 30", ""], ["West-Java", "320", "75"], ["Batavia", "200", "45"]], cols)
    f = lines_file(tmp_path, "# JAVA\nBantam | 120 | 30\nBatavia | 200 | 45\nWest-Java | 320 | 75\n")
    assert run("import", "book/p1/t2", f, "--lines", "--columns", ",".join(cols), "--method", "structure", "--adopt", "heading, split, order") == 0
    el = Element(Ref.parse("book/p1/t2"))
    assert el.state()["rows"]["r003"] == {"label": "Batavia", "c01": "200", "c02": "45"} and not [i for i in el.open_issues() if i["found_by"] == "check:typed"]   # R115 keeps its differences with the old base doubted
    # a line the readers missed is new: its figures come from a reader on its crop first
    f = lines_file(tmp_path, "# JAVA\nBantam | 120 | 30\nBatavia | 200 | 45\nWest-Java | 320 | 75\nMadoera | 88 | 9\n")
    assert run("import", "book/p1/t2", f, "--lines", "--columns", ",".join(cols), "--method", "line added", "--adopt", "x") == 1
    el.add_reading("table", *table(cols, [["Madoera", "88", "9"]]), {"reader": "vlm", "model": "m"}, "a unit", box=[100, 500, 900, 520])
    assert run("import", "book/p1/t2", f, "--lines", "--columns", ",".join(cols), "--method", "line added", "--adopt", "x") == 0


@pytest.mark.typed
def test_a_table_split_out_of_the_reading_of_its_page_column_passes(book, tmp_path):
    # mulhall-dictionary-1899 p22: the vision model read the left column whole (rawL, one line a row of text); the agent split its table
    # out into t01 by import. Every figure is in rawL's reading: 1,454 of 1,515 such splits were refused before the page counted
    raw = Element(Ref.parse("book/p1/rawL"))
    c, r = table(["text"], [["AGRICULTURE"], ["1840 9,036 1,824 55,080,000"], ["1860 14,923 2,483 66,000,000"], ["1887 £ 23,006 3,948 80,050,000"]])
    raw.add_reading("text", c, r, {"reader": "vlm", "model": "m"}, "a unit")
    cols = "year,capital,product,peasants"
    f = lines_file(tmp_path, "1840 | 9,036 | 1,824 | 55,080,000\n1860 | 14,923 | 2,483 | 66,000,000\n1887 | £ 23,006 | 3,948 | 80,050,000\n")
    assert run("import", "book/p1/t01", f, "--lines", "--columns", cols, "--method", "split from p1/rawL") == 0
    # the same table taken from a column read on another page: named with --from, and then counted
    f2 = lines_file(tmp_path, "1840 | 9,036 | 1,824 | 55,080,000\n")
    assert run("import", "book/p2/t01", f2, "--lines", "--columns", cols, "--method", "split") == 1
    assert run("import", "book/p2/t01", f2, "--lines", "--columns", cols, "--method", "split", "--from", "book/p1/rawL") == 0
    assert Element(Ref.parse("book/p2/t01")).reading(Element(Ref.parse("book/p2/t01")).state()["base"])["method"]["from"] == ["book/p1/rawL"]


@pytest.mark.typed
def test_periods_moved_from_the_head_into_the_body_and_no_reader_where_readers_read(book, tmp_path):
    # iia-1938-39 p338: the reading's head held the block's periods; the agent moved them into the body as a line of role head
    cols = ["label", "c01", "c02"]
    el = Element(Ref.parse("book/p1/crops"))
    c, r = table(cols, [["Chile", "120", "130"], ["Peru", "40", "45"]])
    c[1]["name"], c[2]["name"] = "1928-29 / 1932-33", "1933-34"
    el.add_reading("table", c, r, {"reader": "vlm", "model": "m"}, "a unit")
    f = lines_file(tmp_path, "{head} | 1928-29/1932-33 | 1933-34\nChile | 120 | 130\nPeru | 40 | 45\n")
    assert run("import", "book/p1/crops", f, "--lines", "--columns", ",".join(cols), "--method", "periods into the body", "--adopt", "x") == 0
    # every figure is the readers': --no-reader would record something false, and is refused
    assert run("import", "book/p1/crops", f, "--lines", "--columns", ",".join(cols), "--method", "x", "--no-reader", "handwriting") == 1


@pytest.mark.typed
def test_a_figure_set_by_eye_says_what_is_printed_and_it_shows_as_checked(book, tmp_path):
    from diga import viewer
    vlm("book/p1/imp", VLM_P62)
    lines = [" | ".join(line) for line in VLM_P62]
    lines[0] = "Embarcations | T. de j. | 10.070 | 1.734 | 10.070 | 1.734 | 12 // @c03 seen: 1.734, the last figure a closed 4 // @c05 seen: 1.734"
    assert run("import", "book/p1/imp", lines_file(tmp_path, "\n".join(lines)), "--lines", "--columns", ",".join(COLS),
               "--method", "typed after crossread disagreed", "--adopt", "the readers disagreed on two cells") == 0
    el = Element(Ref.parse("book/p1/imp"))
    st = el.state()
    assert st["rows"]["r001"]["c03"] == "1.734" and not [i for i in el.open_issues() if i["found_by"] == "check:typed"] and not st["notes"]      # `seen:` is no note
    chk = viewer._checked(el, st)
    assert chk["r001|c03"]["seen"] == "1.734, the last figure a closed 4" and typed.unanswered(el) == []
    assert el.reading(st["base"])["method"]["seen"]["r001/c03"].startswith("1.734")


@pytest.mark.typed
def test_no_reader_is_recorded_and_differing_figures_get_a_doubt_check_leaves_open(book, tmp_path):
    vlm("book/p1/imp", VLM_P62)
    whole = "\n".join(" | ".join(line) for line in [["Embarcations", "T. de j.", "10.070", "1.734", "10.070", "1.734", "12"]] + VLM_P62[1:])
    assert run("import", "book/p1/imp", lines_file(tmp_path, whole), "--lines", "--columns", ",".join(COLS), "--method", "typed",
               "--no-reader", "handwritten corrections over the print", "--adopt", "typed") == 0
    el = Element(Ref.parse("book/p1/imp"))
    assert el.reading(el.state()["base"])["method"]["no_reader"] == "handwritten corrections over the print"
    iss = [i for i in el.open_issues() if i["found_by"] == "check:typed"]
    assert sorted((i["row"], i["col"]) for i in iss) == [("r001", "c03"), ("r001", "c05")] and "'1.731'" in iss[0]["reason"]
    run("check", "book/p1/imp")
    assert len([i for i in el.open_issues() if i["found_by"] == "check:typed"]) == 2      # no sum settles what is printed
    assert run("confirm", "book/p1/imp/r001/c03", "--seen", "1.734: the 4 is closed at the top") == 0
    st = el.state()
    assert typed.status(el, st, ("r001", "c03")) == "checked" and typed.status(el, st, ("r001", "c05")) == "doubt"


def test_the_catch_up_asks_the_readers_first(book, monkeypatch):
    el = vlm("book/p1/imp", VLM_P62)
    typed_base(el, [["Embarcations", "T. de j.", "10.070", "1.734", "10.070", "1.734", "12"],
                    ["Bateaux à vapeur", "Idem", "3", "408", "3", "406", "_"]] + VLM_P62[2:])
    assert len(typed.unanswered(el)) == 3

    class Fake:      # crossread (R108): both families agree with the typed 1.734 in c03; they read 1.731 in c05 and 406 in r002
        @staticmethod
        def crossread(cells, provider=None):
            said = {("r001", "c03"): ("agree", "1.734"), ("r001", "c05"): ("look", "1.731"), ("r002", "c03"): ("look", "406")}
            return [{"row": r, "col": c, "verdict": said[(r, c)][0], "why": "x", "vlm": {"text": said[(r, c)][1]},
                     "ocr": {"ppocr": said[(r, c)][1]}} for _, r, c in cells]
    monkeypatch.setattr(typed, "crossread_available", lambda: Fake)
    assert "typed" in refresh.KINDS and refresh.ITEM_SINCE["typed"] <= refresh.CHECKLIST and "typed" in refresh.KIND_WHY
    res = typed.catch_up(el, "unit")
    assert (res["agree"], res["look"]) == (1, 2)
    st = el.state()
    from diga import viewer
    # the readers' agreement is said, never recorded as a check against the print (R108)
    assert typed.status(el, st, ("r001", "c03")) == "readers" and "r001|c03" not in viewer._checked(el, st)
    assert typed.status(el, st, ("r001", "c05")) == "doubt"
    i = next(i for i in el.open_issues() if (i["row"], i["col"]) == ("r002", "c03"))
    assert i["found_by"] == "check:typed" and "'406'" in i["reason"] and typed.unanswered(el) == []
    assert typed.catch_up(el, "unit")["cells"] == []            # asked once


def test_without_crossread_the_cells_are_listed_or_flagged(book, monkeypatch):
    el = vlm("book/p1/imp", VLM_P62)
    typed_base(el, [["Embarcations", "T. de j.", "10.070", "1.734", "10.070", "1.731", "12"]] + VLM_P62[1:])
    monkeypatch.setattr(typed, "crossread_available", lambda: None)
    assert typed.catch_up(el, "unit")["flagged"] == 0 and not el.open_issues()        # listed only
    assert typed.catch_up(el, "unit", flag=True)["flagged"] == 1
    assert typed.unanswered(el) == []
