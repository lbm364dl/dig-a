"""c397 (tdc-fr-1867-1876-p1, comments c012, c014, c015): a reviewer's answers pulled from the online viewer on 3 Dec 2026 corrected a
figure elsewhere in the table; the viewer's sums after that correction closed 'closes now' the sum doubts of three totals still held
with ? (p176 r029/1874 '3?,723', p515 r026/1875 '475,?93' and r026/1876 '1,5?9,2??'). Each held figure was left with no doubt and no
value to use, and the reviewer's own answer to that doubt, next in the same pull, was set aside as 'settled since'. `dig-a check`
keeps the last doubt of a held figure (c028); the viewer's sums now keep it too."""
from diga import lib, viewer
from diga.element import Element

from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_online import _review


def _held_and_plain():
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("fix", "book/p1/t7/r001/cassava", "--to", "?", "--seen", "? (blot)", "--reason", "blotted") == 0
    for i in el.open_issues("r001", "cassava"):
        el.resolve(i["id"], "closes now", "test")
    held = el.issue("r001", "cassava", "states ?, the sum is off", "dig-a check", found_by="check:sum")["id"]
    el.decide(held, "the line's ratio gives 7", "agent", use="7")
    plain = el.issue("r002", "rice", "states 45, the sum is off", "dig-a check", found_by="check:sum")["id"]
    return el, held, plain


def test_a_correction_in_the_viewer_leaves_the_last_doubt_of_a_held_figure_open(library):
    el, held, plain = _held_and_plain()
    out = viewer.settle_cell("book", {"ref": "book/p1/t7", "row": "r002", "col": "maize", "action": "fix", "value": "200",
                                      "by": "reviewer anna"})
    st = el.state()
    assert not st["issues"][plain]["open"] and st["issues"][plain]["outcome"] == "closes now"
    assert st["issues"][held]["open"] and st["issues"][held]["use"] == "7"       # the held figure keeps its doubt and its value
    assert [c["id"] for c in out["closed"]] == [plain]
    # once a person has settled the held figure, a later correction closes its sum doubt as before: only the last doubt is kept
    viewer.settle_cell("book", {"ref": "book/p1/t7", "row": "r001", "col": "cassava", "action": "fix", "value": "7", "by": "reviewer anna"})
    assert not el.state()["issues"][held]["open"]


def test_a_pulled_answer_to_a_held_figure_is_applied_after_a_correction_in_the_same_pull(library, tmp_path):
    el, held, plain = _held_and_plain()
    nc = tmp_path / "nc"
    _review(nc, "20261203T122900000Z-anna-aaaaaa.json", kind="settle", user="anna", page=1, ref="book/p1/t7", wid="w-aaaaaa",
            row="r002", col="maize", action="fix", value="200", held="260", issues=[])
    _review(nc, "20261203T122901000Z-anna-bbbbbb.json", kind="settle", user="anna", page=1, ref="book/p1/t7", wid="w-bbbbbb",
            row="r001", col="cassava", action="use", value="7", held="?", issues=[held])
    assert run("reviews", "pull", "--from", str(nc), "--by", "maintainer") == 0
    st = el.state()
    assert st["rows"]["r002"]["maize"] == "200" and st["rows"]["r001"]["cassava"] == "?"
    assert st["issues"][held]["decided_by"] == "reviewer anna" and st["issues"][held]["use"] == "7"
    assert not [c for c in viewer.comments("book") if "online decision not applied" in c["text"]]
