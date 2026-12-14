"""Every figure the page's OCR reads otherwise is first put to the unit's agent: the refresh list's 'ocr' item spares a cell only for the
reasons that are evidence of the settled value (refresh.OCR_EVIDENCE) or an open doubt on it, the same rule as the viewer, and lists the
others with dig-a's reason as a hint (fao-crops-1949, settle round 1: 18 cells in 13 units went to a person unseen by any agent; one was
a real error, ¹17.4 typed '1) 7.4' and read '117.4'). R124: such a figure reaches no person by itself; hand-in (`harness done`) shows
the same cells and refuses the unit until an agent's first look has been through them (`dig-a first-look`)."""
import pytest

from diga import harness as H, lib, refresh as R, viewer
from diga.element import Element

from test_diga import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)
from test_viewer import _pin_by_hand


def _cells(c):
    return set(next((it for it in c["items"] if it["kind"] == "ocr"), {}).get("cells") or [])


def _list():
    _, st, _ = H.state("book")
    return R.checklist("book", st["u1"]["unit"])


def _waits():
    viewer._ATT_EL.clear()
    att, _ = viewer.element_attention(Element(lib.Ref.parse("book/p1/t7")))
    return {f"{e['row']}/{e['col']}" for e in att if e["kind"] == "figure" and not e.get("done") and e.get("for_agent")}


def _setup(tmp_path, hand_in=True):
    """Claim u1, then pin t7 by hand: r001/maize 120 read '20' (no read of the same length), r002/maize 260 read '200' by the pin's
    word and '260' by the close-up (an engine reads the settled value), r003/maize '3) 320' read '3' (only the raised key)."""
    from diga import pin
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.correct("r003", "maize", "3) 320", "test", "test: a footnote key printed before the figure", seen=None)
    assert run("refs", "book/p1/t7/r003/maize", "--add", "--kind", "note", "--mark", "3", "--none", "not-printed",
               "--looked", "the page", "--why", "a test page") == 0
    _pin_by_hand(el, [("r001", "maize", "differs", "20"), ("r002", "maize", "differs", "200"), ("r003", "maize", "differs", "3")])
    side = lib.read_json(pin.sidecar_path(el))
    side["cells"][1]["crop"] = {"dpi": 400, "paddle": "260"}
    side["counts"] = pin.counts(side)
    lib.write_json(pin.sidecar_path(el), side)
    if hand_in:
        assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0
    return el, rep


def test_the_agent_is_asked_every_figure_the_viewer_leaves_to_a_person(library, tmp_path, clock):
    from diga import pin
    el, _ = _setup(tmp_path, hand_in=False)
    st = el.state()
    whys: dict = {}
    keep, _ = R.ocr_filter(el, st, list(pin.load(el, st)["cells"]), whys, habits={})
    assert whys[("r001", "maize")] == "no read of the same length"          # the rule for agents skipped it before this change
    assert whys[("r002", "maize")] == "an engine reads the settled value"
    assert not keep or {c["row"] for c in keep} == {"r003"}
    c = _list()
    it = next(it for it in c["items"] if it["kind"] == "ocr")
    assert _cells(c) == {"r001/maize", "r003/maize"} == _waits()             # the same cells as the viewer's
    assert "r001/maize '120' OCR '20' (no read of the same length)" in it["what"]
    assert "r003/maize '3) 320' OCR '3' (the OCR read only the raised key)" in it["what"]
    assert "r002/maize" not in it["what"]          # evidence for 260: the viewer keeps it for information, nobody is asked
    assert R.ITEM_SINCE["ocr"] == 24 <= R.CHECKLIST     # units refreshed before checklist 24 (R124) are listed again for this kind
    assert "dig-a first-look book/p1/t7" in it["fix"]


def test_a_figure_checked_with_no_doubt_leaves_both_lists(library, tmp_path, clock):
    _setup(tmp_path, hand_in=False)
    assert run("confirm", "book/p1/t7/r001/maize", "--seen", "120", "--outcome", "as printed", "--no-doubt") == 0
    assert run("fix", "book/p1/t7/r003/maize", "--to", "3) 820", "--expect", "3) 320", "--seen", "³820", "--reason", "misread") == 0
    assert "r001/maize" not in _cells(_list()) and "r001/maize" not in _waits()
    assert "r003/maize" not in _cells(_list()) and "r003/maize" not in _waits()


def test_hand_in_shows_the_figures_and_refuses_until_an_agent_looked(library, tmp_path, clock, capsys, monkeypatch):
    """R124: the figures are listed at hand-in and the unit is refused until `dig-a first-look` has been through them; the readers
    reading the settled value on a close crop record the look (no check against the print), and the hand-in passes."""
    from diga import firstlook
    _, rep = _setup(tmp_path, hand_in=False)
    capsys.readouterr()
    assert run("harness", "done", "book", "u1", "--report", str(rep)) != 0
    cap = capsys.readouterr()
    out = cap.out + cap.err
    line = next(x for x in out.splitlines() if x.startswith("  [ocr] book/p1/t7"))
    assert "r001/maize '120' OCR '20' (no read of the same length)" in line and "r003/maize" in line and "r002/maize" not in line
    assert "dig-a first-look book/p1/t7" in out
    monkeypatch.setattr(firstlook, "crossread_available", lambda: _Readers({"r001/maize": "120", "r003/maize": "3) 320"}))
    assert run("first-look", "book/p1/t7") == 0
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0
    assert not _waits()


class _Readers:
    """Stands in for dig-a crossread: both families read `said[row/col]` on the crop (verdict agree when it is the stored figure)."""
    def __init__(self, said):
        self.said = said

    def crossread(self, cells, provider=None):
        out = []
        for el, r, c in cells:
            v = self.said.get(f"{r}/{c}")
            stored = el.state()["rows"][r][c]
            out.append({"row": r, "col": c, "vlm": {"text": v}, "ocr": {"paddle": v, "rapid": v},
                        "verdict": "agree" if v == stored else "look", "why": "" if v == stored else f"the vision model reads {v!r}"})
        return out


def test_allow_list_test_skips_without_the_library(monkeypatch, tmp_path):
    """The settle loop runs the tests in a copy of the code with no library/: the allow-list test has nothing to match there."""
    import test_portable_book_tools as T
    monkeypatch.setattr(T, "SOURCES", tmp_path / "library" / "sources")
    with pytest.raises(pytest.skip.Exception):
        T.test_allow_list_entries_still_match()


def test_a_contents_table_is_put_to_the_agent_too(library, tmp_path, clock):
    """The viewer asks a person about a contents table's page numbers the OCR reads otherwise (fao-crops-1949 p2: 27, indisch p23: 2);
    the refresh list put no item on a contents table (refresh.SKIP_EL). Its 'ocr' item now holds them as well."""
    _setup(tmp_path, hand_in=False)
    toc = tmp_path / "toc.csv"
    toc.write_text("title,page\nMaize,12\nRice,18\n", encoding="utf-8")
    assert run("import", "book/p1/contents", str(toc), "--method", "typed by hand") == 0
    el = Element(lib.Ref.parse("book/p1/contents"))
    _pin_by_hand(el, [("r001", "page", "differs", "17"), ("r002", "page", "differs", "13")])
    viewer._ATT_EL.clear()
    att, _ = viewer.element_attention(el)
    waits = {f"{e['row']}/{e['col']}" for e in att if e["kind"] == "figure" and e.get("for_agent")}
    got = {it["where"]: set(it["cells"]) for it in _list()["items"] if it["kind"] == "ocr"}
    assert waits and got.get("book/p1/contents") == waits
