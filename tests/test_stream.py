"""R133, first part: the reading plan in a form dig-a runs (method/read.toml), what is missing by unit, and the reads done by dig-a
with no agent (one `dig-a read` process a page and entry, side by side)."""
import json
import sys

import pytest

from diga import cli, harness as H, lib, stream
from diga.element import Element

from test_runner import book, ready  # noqa: F401  (the fixture)

FAKE = """import json, sys
print(json.dumps({"tables": [{"headers": [["region", "maize"]], "rows": [["Bantam", "120"], ["Batavia", "200"]]}]}))
"""


@pytest.fixture
def planned(book, tmp_path):
    ready()
    script = tmp_path / "fake_reader.py"
    script.write_text(FAKE, encoding="utf-8")
    (lib.home() / "readers.toml").write_text(f'[fake]\ncommand = ["{sys.executable}", "{script}", "{{image}}"]\nfamily = "fake"\n', encoding="utf-8")
    (lib.source_dir("book") / "hint-t.txt").write_text("a table of maize", encoding="utf-8")
    (lib.source_dir("book") / "method").mkdir(exist_ok=True)
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "1-2"\nas = "t9"\nreader = "fake"\ntimes = 2\n\n[[read]]\npages = [2]\nas = "t9"\nreader = "fake"\ntimes = 1\n',
        encoding="utf-8")
    return book


def test_pages_of_a_plan():
    assert stream.pages_of("25-27, 40, pdf 44-45") == [25, 26, 27, 40, 44, 45] and stream.pages_of([3, 4]) == [3, 4]


def test_a_plan_that_names_a_missing_hint_is_refused(planned):
    (lib.source_dir("book") / "method" / "read.toml").write_text('[[read]]\npages = "1"\nas = "t9"\nhint = "nope.txt"\n', encoding="utf-8")
    with pytest.raises(lib.DigaError, match="no hint file"):
        stream.load("book")


def test_what_is_missing_by_unit_then_read_by_dig_a(planned, capsys):
    entries = stream.load("book")
    assert [(t["page"], t["need"]) for t in stream.todo("book", entries)] == [(1, 2), (2, 2)]        # two entries for p2: the larger
    assert [(u["id"], u["missing"]) for u in stream.ready("book", entries)] == [("t7", [1]), ("t8", [2])]
    capsys.readouterr()
    assert cli.main(["stream", "book", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "4 readings missing on 2 pages" in out and "t7: pdf 1 not read yet" in out
    assert cli.main(["stream", "book", "--parallel", "2"]) == 0
    el = Element(lib.Ref.parse("book/p1/t9"))
    assert el.exists() and stream.have("book", 1, "t9", "fake") == 2 and stream.have("book", 2, "t9", "fake") == 2
    assert [u["missing"] for u in stream.ready("book", entries)] == [[], []]
    log = [json.loads(x) for x in (lib.cache_dir("book") / "stream.jsonl").read_text().splitlines()]
    assert sorted((x["page"], x["readings"], x["ok"]) for x in log) == [(1, 2, True), (2, 2, True)]
    capsys.readouterr()
    assert cli.main(["stream", "book"]) == 0            # nothing left: read nothing again
    assert "nothing to read" in capsys.readouterr().out
    # a plan asking more of an element that exists: dig-a rereads it (read refuses an element read already)
    (lib.source_dir("book") / "method" / "read.toml").write_text('[[read]]\npages = "1"\nas = "t9"\nreader = "fake"\ntimes = 3\n', encoding="utf-8")
    assert cli.main(["stream", "book"]) == 0 and stream.have("book", 1, "t9", "fake") == 3
    assert json.loads((lib.cache_dir("book") / "stream.jsonl").read_text().splitlines()[-1])["ok"]


def test_the_dry_run_is_read_only_and_the_reads_are_gated():
    from diga import runner
    a = cli._parse(["stream", "book", "--dry-run"])
    assert not runner.changes_book(a) and runner.changes_book(cli._parse(["stream", "book"]))
    assert not runner.changes_book(cli._parse(["series"])) and not runner.changes_book(cli._parse(["find", "book", "x", "--series"]))


OTHER = """import json, sys
print(json.dumps({"tables": [{"headers": [["region", "maize"]], "rows": [["Bantam", "120"], ["Batavia", "209"]]}]}))
"""


@pytest.fixture
def two_readers(planned, tmp_path):
    """'zeta' the book's reader, 'alpha' a witness of another family that reads two figures otherwise: in name order alpha would come
    first and become the base (fao-crops-1953 c076)."""
    other = tmp_path / "other_reader.py"
    other.write_text(OTHER, encoding="utf-8")
    script = tmp_path / "fake_reader.py"
    (lib.home() / "readers.toml").write_text(
        f'[zeta]\ncommand = ["{sys.executable}", "{script}", "{{image}}"]\nfamily = "zeta"\n'
        f'[alpha]\ncommand = ["{sys.executable}", "{other}", "{{image}}"]\nfamily = "alpha"\n', encoding="utf-8")
    return planned


def test_the_base_is_read_first_and_a_witness_is_kept_and_compared_without_doubts(two_readers):
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "1"\nas = "t9"\nreader = "zeta"\n\n[[read]]\npages = "1"\nas = "t9"\nreader = "alpha"\n', encoding="utf-8")
    entries = stream.load("book")
    assert [(t["reader"], t["role"]) for t in stream.todo("book", entries)] == [("zeta", "base"), ("alpha", "witness")]
    assert cli.main(["stream", "book"]) == 0
    el = Element(lib.Ref.parse("book/p1/t9"))
    assert el.state()["rows"]["r002"]["maize"] == "200"                     # the base's figures, not the witness's
    assert stream.have("book", 1, "t9", "alpha") == 1 and not el.open_issues()    # kept, compared, no doubt opened by it
    # the same plan saying the witness's differences are doubts: they are
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "2"\nas = "t9"\nreader = "zeta"\n\n[[read]]\npages = "2"\nas = "t9"\nreader = "alpha"\ndoubts = true\n', encoding="utf-8")
    assert cli.main(["stream", "book"]) == 0
    assert len(Element(lib.Ref.parse("book/p2/t9")).open_issues()) == 1


def test_an_entry_that_says_base_is_read_first_whatever_its_place(two_readers):
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "1"\nas = "t9"\nreader = "alpha"\n\n[[read]]\npages = "1"\nas = "t9"\nreader = "zeta"\nrole = "base"\n', encoding="utf-8")
    assert [(t["reader"], t["role"], t["doubts"]) for t in stream.todo("book", stream.load("book"))] == [("zeta", "base", True), ("alpha", "witness", False)]
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "1"\nas = "t9"\nreader = "alpha"\nrole = "base"\n\n[[read]]\npages = "1"\nas = "t9"\nreader = "zeta"\nrole = "base"\n', encoding="utf-8")
    with pytest.raises(lib.DigaError, match="two bases"):
        stream.todo("book", stream.load("book"))


def test_a_witness_whose_base_failed_waits_and_never_becomes_the_base(two_readers, tmp_path):
    (tmp_path / "fake_reader.py").write_text("import sys\nsys.exit(2)\n", encoding="utf-8")      # the base reader fails
    (lib.source_dir("book") / "method" / "read.toml").write_text(
        '[[read]]\npages = "1"\nas = "t9"\nreader = "zeta"\n\n[[read]]\npages = "1"\nas = "t9"\nreader = "alpha"\n', encoding="utf-8")
    got = stream.run("book", stream.load("book"), say=lambda m: None)
    assert got["done"] == 0 and got["failed"] == 2 and not Element(lib.Ref.parse("book/p1/t9")).exists()
    log = [json.loads(x) for x in (lib.cache_dir("book") / "stream.jsonl").read_text().splitlines()]
    assert log[-1]["reader"] == "alpha" and log[-1]["error"] == "waits for its base reading"


def test_an_entry_takes_a_box_and_its_keys_are_checked(planned):
    put = lambda body: (lib.source_dir("book") / "method" / "read.toml").write_text(body, encoding="utf-8")
    put('[[read]]\npages = "1"\nas = "left"\nreader = "fake"\nbox = "0 100 500 900"\n\n[[read]]\npages = "1"\nas = "right"\nreader = "fake"\nbox = "region:3"\n')
    ts = stream.todo("book", stream.load("book"))
    assert [(t["as"], t["box"], t["role"]) for t in ts] == [("left", ["0", "100", "500", "900"], "base"), ("right", ["region:3"], "base")]
    argv = stream._argv("book", ts[0], 1)
    assert argv[argv.index("--box") + 1:argv.index("--box") + 5] == ["0", "100", "500", "900"]
    assert cli.main(["stream", "book", "--pages", "1"]) == 0 and Element(lib.Ref.parse("book/p1/left")).exists()
    assert Element(lib.Ref.parse("book/p1/left")).reading(Element(lib.Ref.parse("book/p1/left")).events()[0]["reading"]).get("box") \
        or "box" in json.dumps(Element(lib.Ref.parse("book/p1/left")).events()[0])
    for bad, why in (('box = "0 100 500"', "box"), ('box = "0 100 500 1900"', "box"), ('role = "second"', "role"), ('boxes = "1 2 3 4"', "not a key")):
        put(f'[[read]]\npages = "1"\nas = "t9"\nreader = "fake"\n{bad}\n')
        with pytest.raises(lib.DigaError, match=why):
            stream.load("book")
