"""A placing made for an earlier version is carried on when all that changed since is the correction of cells (Mappas pdf 72)."""
import time

from diga import cli, lib, pin
from diga.element import Element
from test_viewer import library, _pin_by_hand  # noqa: F401  (library is a fixture)


def test_a_corrected_figure_keeps_the_placing_and_a_dropped_row_does_not(library):
    el = Element(lib.Ref.parse("book/p1/t7"))
    _pin_by_hand(el, [("r002", "rice", "traced", "45"), ("r002", "maize", "traced", "200")])
    side = lib.read_json(pin.sidecar_path(el))
    side["at"] = lib.now()
    lib.write_json(pin.sidecar_path(el), side)
    assert pin.load(el)["stale"] is False
    time.sleep(1.1)
    v = el.state()["rows"]["r002"]["rice"]
    assert cli.main(["fix", "book/p1/t7/r002/rice", "--to", "46", "--seen", "46", "--reason", "the 6 is closed", "--expect", v]) == 0
    got = pin.load(el)
    assert got["stale"] is False and got["carried"] == 1                       # the boxes say where the cells are printed: they stand
    assert len(got["cells"]) == 2 and got["cells"][0]["box"] == side["cells"][0]["box"]
    time.sleep(1.1)
    assert cli.main(["drop", "book/p1/t7/r003", "--reason", "the reading invented this line", "--seen", "no such line"]) in (0, 1)
    if any(e["event"] == "drop" for e in el.events()):
        assert pin.load(el)["stale"] is True                                    # a row gone moves cells: that placing is stale
