"""sum: over a quantity printed over two columns (source.json numbers.sub_units, docs/numbers.md): the claim adds `Arrobas | lb.` as
one quantity, the pounds carrying into the arrobas, as check:sum does (checks.sub_columns).

The block is Mappas 1841-42 pdf 212 (Couros): 63? arrobas and 2.009 arrobas 1? lb among six lines under the total 8.081 arrobas 11 lb.
Only 639 with 16 closes: 16 + 27 lb = 1 arroba 11 lb, carried into 8.080 arrobas."""
import pytest

from diga import cli, lib, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)

LINES = [("", "", "lb."),                                                    # r001 units
         ("Gram-Bretanha", "63?", ""), ("França", "284", ""), ("Portugal", "2.009", "1?"),   # r002..r004
         ("Estados Unidos", "275", ""), ("Hamburgo", "748", ""), ("Belgica", "4.125", "27"),  # r005..r007
         ("", "8.081", "11"),                                                # r008 total
         ("", "", ""),                                                       # r009
         ("Inglaterra", "36½", ""), ("Hollanda", "13½", ""), ("", "50", "")]  # r010..r012: halves
SUM = "sum:r008/qty=" + "+".join(f"r{n:03d}/qty" for n in range(2, 8))
LB = {"mark": "lb.", "radix": 32}


def _book(library, tmp_path, lines, sub_units=True, name="q"):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}], **({"sub_units": [LB]} if sub_units else {})}
    lib.write_json(p, src)
    csv = tmp_path / f"{name}.csv"
    csv.write_text("pais,qty,qty_sub\n" + "".join(f"{a},{b},{c}\n" for a, b, c in lines), encoding="utf-8")
    assert cli.main(["import", f"book/p1/{name}", str(csv), "--method", "typed by hand"]) == 0
    assert cli.main(["role", f"book/p1/{name}/r001", "--as", "units"]) == 0
    assert cli.main(["role", f"book/p1/{name}/r008", "--as", "total"]) == 0
    return Element(lib.Ref.parse(f"book/p1/{name}"))


@pytest.fixture
def couros(library, tmp_path):
    return _book(library, tmp_path, LINES)


def _set(lines, row, col, text):
    out = [list(x) for x in lines]
    out[int(row[1:]) - 1][("pais", "qty", "qty_sub").index(col)] = text
    return [tuple(x) for x in out]


def test_a_sum_with_a_pounds_carry_closes(library, tmp_path):
    el = _book(library, tmp_path, _set(_set(LINES, "r002", "qty", "639"), "r004", "qty_sub", "16"))
    st = el.state()
    ok = settles.check(el, st, "r003", "qty", "284", SUM)
    assert ok["sub_units"]["radix"] == 32 and "book/p1/q/r004/qty_sub" in ok["sub_units"]["taken"]
    assert ok["parts"] == [f"book/p1/q/r{n:03d}/qty" for n in range(2, 8)]          # the claim keeps what was named
    assert "lb." in settles.say(ok) and "sum of 6 printed cells" in settles.say(ok)
    # the same claim named by the lb. column: the same quantities
    settles.check(el, st, "r003", "qty", "284", SUM.replace("/qty", "/qty_sub"))


def test_a_held_lb_cell_settles(library, tmp_path, capsys):
    el = _book(library, tmp_path, _set(LINES, "r002", "qty", "639"))
    st = el.state()
    assert settles.check(el, st, "r004", "qty_sub", "16", SUM)["kind"] == "sum"
    with pytest.raises(lib.FolioError, match=r"off by 0 \+ 1/32"):
        settles.check(el, st, "r004", "qty_sub", "15", SUM)
    i = el.issue("r004", "qty_sub", "a digit under a blot", "agent", why=["smudge"], evidence=["sum"])["id"]
    assert cli.main(["decide", "book/p1/q/r004/qty_sub", "--issue", i, "--decision", "the block closes only so", "--use", "16",
                     "--settled-by", SUM]) == 0
    st = el.state()
    assert st["issues"][i]["settles"][0]["sub_units"]["radix"] == 32
    assert settles.restored(el, st, "r004", "qty_sub") == "16"


def test_two_held_cells_one_in_the_lb_column_restored_together(couros, capsys):
    st = couros.state()
    with pytest.raises(lib.FolioError, match="two unknowns"):
        settles.check(couros, st, "r004", "qty_sub", "16", SUM)
    ok = settles.check(couros, st, "r004", "qty_sub", "16", SUM, together={"r002/qty": "639"})
    assert ok["assignments"] == 1
    with pytest.raises(lib.FolioError, match="the one assignment that closes is r002/qty 639, r004/qty_sub 16"):
        settles.check(couros, st, "r004", "qty_sub", "15", SUM, together={"r002/qty": "639"})
    # the lb. cell named by --with while the claim names its line's arrobas cell
    i2 = couros.issue("r002", "qty", "blot", "agent", why=["smudge"], evidence=["sum"])["id"]
    i4 = couros.issue("r004", "qty_sub", "blot", "agent", why=["smudge"], evidence=["sum"])["id"]
    assert cli.main(["decide", "book/p1/q/r002/qty", "--issue", i2, "--decision", "only so", "--use", "639",
                     "--with", "r004/qty_sub=16", "--settled-by", SUM]) == 0
    st = couros.state()
    assert settles.restored(couros, st, "r002", "qty") == "639" and settles.restored(couros, st, "r004", "qty_sub") == "16"
    assert st["issues"][i4]["settles"][0]["together"] == {"book/p1/q/r002/qty": "639"}


def test_a_misplaced_carry_is_refused(library, tmp_path):
    el = _book(library, tmp_path, _set(_set(_set(LINES, "r002", "qty", "639"), "r004", "qty_sub", "16"), "r008", "qty", "8.08?"))
    st = el.state()
    settles.check(el, st, "r008", "qty", "8.081", SUM)
    with pytest.raises(lib.FolioError, match=r"parts add to 8\.081 \+ 11/32 and the total is 8\.080 \+ 11/32.*off by -1 \+ 0/32"):
        settles.check(el, st, "r008", "qty", "8.080", SUM)          # the arrobas alone add to 8.080: the carry left out
    el = _book(library, tmp_path, _set(LINES, "r004", "qty_sub", "3?"), name="q2")
    st = el.state()
    with pytest.raises(lib.FolioError, match="under 32"):
        settles.check(el, st, "r004", "qty_sub", "34", SUM, together={"r002/qty": "639"})    # a pound column never holds an arroba
    with pytest.raises(lib.FolioError, match="no reading of the unread digits closes"):     # 3? lb is 30 or 31: 57 or 58 lb, not 43
        settles.check(el, st, "r004", "qty_sub", "30", SUM, together={"r002/qty": "639"})
    with pytest.raises(lib.FolioError, match="name it once"):
        settles.check(el, st, "r003", "qty", "284", SUM + "+r007/qty_sub")


def test_a_book_without_sub_units_is_unchanged(library, tmp_path):
    el = _book(library, tmp_path, _set(LINES, "r002", "qty", "639"), sub_units=False)
    st = el.state()
    with pytest.raises(lib.FolioError, match=r"off by 1\)"):               # the arrobas column alone, as before
        settles.check(el, st, "r003", "qty", "284", SUM)
    ok = settles.check(el, st, "r011", "qty", "13½", "sum:r012/qty=r010/qty+r011/qty")
    assert "sub_units" not in ok
    with pytest.raises(lib.FolioError, match="not a cell of this sum"):    # the lb. cell is no cell of a claim on the arrobas
        settles.check(el, st, "r003", "qty", "284", SUM, together={"r004/qty_sub": "16"})


def test_figures_with_a_half_add_in_a_sum(couros):
    st = couros.state()
    ok = settles.check(couros, st, "r010", "qty", "36½", "sum:r012/qty=r010/qty+r011/qty")
    assert ok["sub_units"]["radix"] == 32                                  # 36½ arrobas + 13½ arrobas = 50 arrobas, no pounds


def test_a_carried_line_left_out_is_named_with_its_two_columns(library, tmp_path):
    lines = [("", "", "lb."), ("Transporte", "10", "20"), ("Gram-Bretanha", "5", "20"), ("França", "3", ""),
             ("", "", ""), ("", "", ""), ("", "", ""), ("", "19", "8")]         # 10/20 + 5/20 + 3 = 19 arrobas 8 lb
    el = _book(library, tmp_path, lines, name="t")
    assert cli.main(["role", "book/p1/t/r002", "--as", "carried"]) == 0
    with pytest.raises(lib.FolioError, match=r"off by 10 \+ 20/32\); the carried line r002 .*\(\+r002/qty\)"):
        settles.check(el, el.state(), "r004", "qty", "3", "sum:r008/qty=r003/qty+r004/qty")
    settles.check(el, el.state(), "r004", "qty", "3", "sum:r008/qty=r002/qty+r003/qty+r004/qty")
