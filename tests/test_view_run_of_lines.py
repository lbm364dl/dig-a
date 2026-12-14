"""`view REF/rA..rB` crashed with KeyError 'rA..rB' in cli._where, and so did a line or a column the table has not (tdc c224: p137,
p247, p338; fao-crops-1960 'r058'). A run of lines is shown whole, the hull of where each line is printed; an unknown line or column
is refused with the table's own."""
from pathlib import Path

import pytest

from diga import cli, lib
from diga.element import Element
from diga.lib import Ref
from tests.test_head_view_and_build_show import _side, run
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def _cells(el):
    st = el.state()
    rows = list(st["rows"])
    return rows, [{"row": r, "col": "maize", "box": [300, 200 + 25 * i, 330, 208 + 25 * i], "how": "token", "status": "traced"}
                  for i, r in enumerate(rows)]


def test_a_run_of_lines_is_shown_whole(book, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    rows, cells = _cells(el)
    assert len(rows) >= 2
    _side(el, [], cells=cells)
    st = el.state()
    a, b = rows[0], rows[1]
    w = cli._where(el, st, f"{a}..{b}", None)
    one, two = cli._where(el, st, a, None), cli._where(el, st, b, None)
    assert w["box"] == [min(one["box"][0], two["box"][0]), one["box"][1], max(one["box"][2], two["box"][2]), two["box"][3]]
    assert w["rows"] == [a, b] and w["how"].startswith(f"lines {a}..{b}: 2 of 2 placed, the hull of pinned")
    assert cli._where(el, st, f"{b}..{a}", None)["box"] == w["box"]          # either order
    capsys.readouterr()
    for ref in (f"book/p1/t7/{a}..{b}", f"book/p1/t7/{a}..{b}/maize"):
        assert run("view", ref) == 0
        out = capsys.readouterr().out
        assert Path(next(ln for ln in out.splitlines() if ln.endswith(".png"))).is_file()
        assert f"lines {a}..{b}" in out and "settled value" not in out          # a run of lines is no cell: no cell frame


def test_a_line_or_column_the_table_has_not_is_refused(book, capsys):
    el = Element(Ref.parse("book/p1/t7"))
    rows, cells = _cells(el)
    _side(el, [], cells=cells)
    st = el.state()
    with pytest.raises(lib.DigaError, match=f"has no line r999 \\(lines {rows[0]}…{rows[-1]}\\); a run of lines: REF/rA..rB"):
        cli._where(el, st, "r999", None)
    with pytest.raises(lib.DigaError, match="no line r999"):
        cli._where(el, st, f"{rows[0]}..r999", None)
    capsys.readouterr()
    assert run("view", "book/p1/t7/r999") != 0
    assert run("view", f"book/p1/t7/{rows[0]}/wheat") != 0
    err = capsys.readouterr().err
    assert "has no line r999" in err and "has no column wheat (columns: region, maize" in err
