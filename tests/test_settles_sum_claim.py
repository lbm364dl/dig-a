"""sum_claims: at hand-in, a doubt whose value to use a sum of its own table proves is settled by evidence, not left for a person (R82).

As `harness done` names the rate: claim for a held cell its line's printed rate proves, it names the sum: claim for a held cell whose
block closes only with its value to use, and for a doubt on a clear cell (the sum doubt of a block that closes now that a held line
is restored, a figure some readers took for another) whose printed value a sum of the table closes on. Nothing is named when the
sum has another unknown (two held lines: --with is the agent's call), when it does not close, or when a relation the cell is in
leaves another value."""
import pytest

from diga import cli, lib, settles
from diga import harness as H
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)
from tests.test_items import HARNESS

ROWS = [  # label, a, role
    ("wheat", "10", ""), ("rye", "20", ""), ("oats", "30", ""), ("Total", "60", "total"),           # r001-r004: clear, closes
    ("hay", "5", ""), ("straw", "15", ""), ("Total", "20", "total"),                                # r005-r007: clear, closes
    ("maize", "100", ""), ("rice", "2?0", ""), ("millet", "50", ""), ("Total", "400", "total"),     # r008-r011: one held line, 250
    ("peas", "1?", ""), ("beans", "2?", ""), ("Total", "40", "total"),                              # r012-r014: two held lines
    ("flax", "7?", ""), ("hemp", "10", ""), ("Total", "99", "total"),                               # r015-r017: closes with none
    ("hops", "3?", ""), ("tea", "5", ""), ("Total", "35", "total"),                                 # r018-r020: held, then restored
]
REF = "book/p1/t"


@pytest.fixture
def table(library, tmp_path):
    csv = tmp_path / "t.csv"
    csv.write_text("label,a\n" + "".join(f"{l},{a}\n" for l, a, _r in ROWS), encoding="utf-8")
    assert cli.main(["import", REF, str(csv), "--method", "typed by hand"]) == 0
    for n, (_l, _a, role) in enumerate(ROWS, 1):
        if role:
            assert cli.main(["role", f"{REF}/r{n:03d}", "--as", role]) == 0
    H.path("book").write_text(HARNESS.format(done=""), encoding="utf-8")
    return Element(lib.Ref.parse(REF))


def unit():
    h = H.load("book")
    return h, next(u for u in h["unit"] if u["id"] == "t7")


def said(iid):
    h, u = unit()
    return [p for p in H.verify("book", u, h) if f"open issue {iid} " in p]


def held(el, row, use, why="smudge"):
    iid = el.issue(row, "a", "a digit under a blot", "agent", why=[why])["id"]
    assert cli.main(["decide", f"{REF}/{row}/a", "--issue", iid, "--decision", "meanwhile", "--use", use, "--evidence", "column-sum"]) == 0
    return iid


def test_a_held_cell_its_block_proves_is_named_with_the_claim(table):
    claim = "sum:r011/a=r008/a+r009/a+r010/a"
    assert settles.sum_claims(table, table.state(), "r009", "a", "250") == [claim]
    assert settles.sum_claim(table, table.state(), "r009", "a", "260") is None        # fits the print, not the sum
    iid = held(table, "r009", "250")
    out = said(iid)
    assert len(out) == 1 and f"--use 250 --settled-by {claim}" in out[0] and "settled by evidence" in out[0], out
    assert cli.main(["decide", f"{REF}/r009/a", "--issue", iid, "--decision", "the block closes only so", "--use", "250",
                     "--settled-by", claim]) == 0
    assert not said(iid)


def test_two_held_cells_in_one_sum_name_nothing(table):
    i12 = held(table, "r012", "15")
    held(table, "r013", "25")
    assert settles.sum_claims(table, table.state(), "r012", "a", "15") == []          # it would need --with r013/a=25: the agent's call
    assert not said(i12)


def test_a_sum_that_does_not_close_names_nothing(table):
    iid = held(table, "r015", "75")
    assert settles.sum_claims(table, table.state(), "r015", "a", "75") == []
    assert not said(iid)                                                               # still a question for a person


def test_a_relation_the_cell_is_surely_in_that_leaves_another_value_names_nothing(table):
    st = table.state()
    closes = {"axis": "rows", "total": "r011", "members": ["r008", "r009", "r010"], "at": "a", "of": "lines"}
    other = {"axis": "rows", "total": "r004", "members": ["r001", "r009"], "at": "a", "of": "lines"}       # 60 = 10 + 250: no
    assert settles.sum_claims(table, st, "r009", "a", "250", [closes]) == ["sum:r011/a=r008/a+r009/a+r010/a"]
    assert settles.sum_claims(table, st, "r009", "a", "250", [closes, other]) == []            # two relations, two readings
    # a block of a kind too few close in the table (a subtotal with no role taken with its lines, tabgencom p162): not relied on,
    # so its not closing contradicts nothing; it would still prove by closing exactly
    unbelieved = {**other, "unbelieved": "not checked"}
    assert settles.sum_claims(table, st, "r009", "a", "250", [closes, unbelieved]) == ["sum:r011/a=r008/a+r009/a+r010/a"]


def test_a_sum_doubt_that_closes_with_a_restored_line_is_named(table):
    sd = table.issue("r020", "a", "states 35, but the lines add to 5", "dig-a check", found_by="check:sum",
                     detail={"members": ["r018", "r019"], "axis": "rows", "printed": 35, "sum": 5})["id"]
    assert cli.main(["decide", f"{REF}/r020/a", "--issue", sd, "--decision", "a line is held", "--why", "sum-off"]) == 0
    assert not said(sd)                                                                # r018 held, not restored: nothing closes
    i18 = table.issue("r018", "a", "a digit under a blot", "agent", why=["smudge"])["id"]
    claim = "sum:r020/a=r018/a+r019/a"
    assert cli.main(["decide", f"{REF}/r018/a", "--issue", i18, "--decision", "the block closes only so", "--use", "30",
                     "--evidence", "column-sum", "--settled-by", claim]) == 0
    out = said(sd)
    assert len(out) == 1 and "false alarm" in out[0] and f"--use 35 --settled-by {claim}" in out[0], out
    assert cli.main(["decide", f"{REF}/r020/a", "--issue", sd, "--decision", "closes with the restored line", "--use", "35",
                     "--evidence", "column-sum", "--settled-by", claim]) == 0
    assert not said(sd)


def test_a_clear_figure_a_sum_closes_on_is_named_but_not_a_sum_off_doubt(table):
    look = table.issue("r004", "a", "the 6 may be a 5", "agent", why=["look-alike"])["id"]
    assert cli.main(["decide", f"{REF}/r004/a", "--issue", look, "--decision", "keep 60", "--use", "60", "--evidence", "close-look"]) == 0
    out = said(look)
    assert len(out) == 1 and "--use 60 --settled-by sum:r004/a=r001/a+r002/a+r003/a" in out[0], out
    # a sum that does not close, its lines not recorded: which sum is doubted is not known, and another that closes says nothing of it
    off = table.issue("r007", "a", "lines add to another figure elsewhere", "agent", why=["sum-off"])["id"]
    assert cli.main(["decide", f"{REF}/r007/a", "--issue", off, "--decision", "keep 20", "--use", "20", "--evidence", "no-support"]) == 0
    assert not said(off)
