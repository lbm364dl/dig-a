"""R48 online: a figure settled by a reviewer on the online site (review file kind `settle`) comes into the book on
`dig-a reviews pull` the way the local viewer settles it, under the reviewer's name, once, and never over what changed since."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from diga import lib, online, viewer
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_online import _review

T7 = "book/p1/t7"
ROOT = Path(__file__).resolve().parent.parent


def _el():
    return Element(lib.Ref.parse(T7))


def _settle(nc, name, **kw):
    wid = "w-" + name.rsplit("-", 1)[1][:-5]
    return _review(nc, name, **{"kind": "settle", "user": "anna", "page": 1, "ref": T7, "wid": wid, **kw})


def _became(name):
    return {r["file"]: r["became"] for r in online.ledger("book")}[name]


def test_settle_applied_as_in_the_local_viewer_and_once(library, tmp_path, capsys):
    el = _el()
    i_fix = el.issue("r002", "maize", "260 or 200?", "test")["id"]
    i_ok = el.issue("r001", "rice", "30 or 80?", "test")["id"]
    nc = tmp_path / "nc"
    _settle(nc, "20261119T100000000Z-anna-aaaaaa.json", row="r002", col="maize", action="fix", value="200", held="260", issues=[i_fix])
    _settle(nc, "20261119T100001000Z-anna-bbbbbb.json", row="r001", col="rice", action="as_printed", value="30", held="30", issues=[i_ok])
    _settle(nc, "20261119T100002000Z-anna-cccccc.json", row="r003", col="rice", action="as_printed", value="75", held="75", issues=[])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    st = _el().state()
    assert st["rows"]["r002"]["maize"] == "200"
    fix = [e for e in _el().events() if e["event"] == "correct"][-1]
    assert fix["by"] == "reviewer anna" and fix["seen"] == "200" and fix["before"] == "260"
    assert not st["issues"][i_fix]["open"] and st["issues"][i_fix]["outcome"] == "corrected"
    assert not st["issues"][i_ok]["open"] and st["issues"][i_ok]["outcome"] == "as printed"
    # a figure with no doubt open: one is raised and settled, so the figure counts as checked (as locally)
    checked = viewer._checked(_el(), _el().state())
    assert checked["r003|rice"]["by"] == "reviewer anna" and checked["r001|rice"]["how"] == "as printed"
    assert _became("20261119T100000000Z-anna-aaaaaa.json")["before"] == "260"
    n_events = len(_el().events())
    capsys.readouterr()
    assert run("reviews", "pull", "--from", str(nc)) == 0          # applied once: a second pull does nothing
    assert "3 imported before" in capsys.readouterr().out
    assert len(_el().events()) == n_events


def test_settle_on_a_cell_changed_since_is_kept_as_a_comment(library, tmp_path):
    el = _el()
    iid = el.issue("r002", "maize", "260 or 200?", "test")["id"]
    el.correct("r002", "maize", "206", "an agent", "read again", seen="206")
    nc = tmp_path / "nc"
    _settle(nc, "20261119T100000000Z-anna-aaaaaa.json", row="r002", col="maize", action="fix", value="200", held="260", issues=[iid])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    assert _el().state()["rows"]["r002"]["maize"] == "206"          # nothing overwritten
    b = _became("20261119T100000000Z-anna-aaaaaa.json")
    assert "comment" in b and "'206' now" in b["kept"]
    c = {c["id"]: c for c in viewer.comments("book")}[b["comment"]]
    assert c["by"] == "reviewer anna" and (c["ref"], c["row"], c["col"]) == (T7, "r002", "maize")
    assert "'200'" in c["text"] and "'206' now" in c["text"]


def test_settle_of_a_doubt_closed_since_is_kept_as_a_comment(library, tmp_path):
    el = _el()
    iid = el.issue("r001", "rice", "30 or 80?", "test")["id"]
    el.resolve(iid, "misprint kept", "an agent", note="the print has 30; the sum wants 80")
    lid = el.issue("r003", None, "the line looks short", "test")["id"]
    el.resolve(lid, "not an error", "an agent", note="looked")
    nc = tmp_path / "nc"
    _settle(nc, "20261119T100000000Z-anna-aaaaaa.json", row="r001", col="rice", action="as_printed", value="30", held="30", issues=[iid])
    _settle(nc, "20261119T100001000Z-anna-bbbbbb.json", issue=lid, action="as_printed")
    _settle(nc, "20261119T100002000Z-anna-cccccc.json", row="r001", col="maize", action="use", value="121", held="120", issues=[])
    n0 = len(_el().events())
    assert run("reviews", "pull", "--from", str(nc)) == 0
    assert len(_el().events()) == n0                                  # nothing settled again
    st = _el().state()
    assert st["issues"][iid]["outcome"] == "misprint kept" and st["issues"][lid]["outcome"] == "not an error"
    b1, b2, b3 = (_became(f"20261119T10000{k}000Z-anna-{x * 6}.json") for k, x in ((0, "a"), (1, "b"), (2, "c")))
    assert "misprint kept" in b1["kept"] and "comment" in b1
    assert "not an error" in b2["kept"] and "comment" in b2
    assert "no doubt is open" in b3["kept"]
    cs = {c["id"]: c for c in viewer.comments("book")}
    assert cs[b2["comment"]].get("row") == "r003"                       # on the doubt's line


def test_settle_taken_back_before_the_pull_is_never_applied(library, tmp_path):
    el = _el()
    iid = el.issue("r002", "maize", "260 or 200?", "test")["id"]
    nc = tmp_path / "nc"
    _settle(nc, "20261119T100000000Z-anna-aaaaaa.json", row="r002", col="maize", action="fix", value="200", held="260", issues=[iid])
    _review(nc, "20261119T100001000Z-ben-bbbbbb.json", kind="unsettle", user="ben", id="w-aaaaaa")       # not ben's to take back
    _review(nc, "20261119T100002000Z-anna-cccccc.json", kind="unsettle", user="anna", id="w-aaaaaa")
    _settle(nc, "20261119T100003000Z-anna-dddddd.json", row="r002", col="maize", action="as_printed", value="260", held="260", issues=[iid])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    st = _el().state()
    assert st["rows"]["r002"]["maize"] == "260" and st["issues"][iid]["outcome"] == "as printed"
    assert "taken back" in _became("20261119T100000000Z-anna-aaaaaa.json")["cancelled"]
    assert "never applied" in _became("20261119T100002000Z-anna-cccccc.json")["takes_back"]
    assert "no settle" in _became("20261119T100001000Z-ben-bbbbbb.json")["skipped"]
    # taken back after it was brought in: not undone by itself, kept as a comment for whoever looks next
    _review(nc, "20261119T100004000Z-anna-eeeeee.json", kind="unsettle", user="anna", id="w-dddddd", text="I misread it")
    assert run("reviews", "pull", "--from", str(nc)) == 0
    assert _el().state()["issues"][iid]["outcome"] == "as printed"
    b = _became("20261119T100004000Z-anna-eeeeee.json")
    c = {c["id"]: c for c in viewer.comments("book")}[b["comment"]]
    assert "takes back" in c["text"] and "I misread it" in c["text"] and c["col"] == "maize"


def test_a_settle_file_that_says_too_little_is_skipped(library, tmp_path):
    nc = tmp_path / "nc"
    _settle(nc, "20261119T100000000Z-anna-aaaaaa.json", row="r002", col="maize", action="fix", value="200")          # no held
    _settle(nc, "20261119T100001000Z-anna-bbbbbb.json", row="r002", col="maize", action="drop", value="200", held="260")
    _settle(nc, "20261119T100002000Z-anna-cccccc.json", ref="other/p1/t7", row="r002", col="maize", action="fix", value="2", held="260")
    assert run("reviews", "pull", "--from", str(nc)) == 0
    assert _el().state()["rows"]["r002"]["maize"] == "260"
    assert all("skipped" in r["became"] for r in online.ledger("book"))


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_online_page_settles_and_the_pull_applies_it(library, tmp_path):
    """static.js and the function as the site runs them (tests/online_static_settle.test.mjs), then `reviews pull` on their files."""
    iid = _el().issue("r002", "maize", "260 or 200?", "test")["id"]
    assert run("pin", "book/p1/t7") == 0                 # boxes, so /api/cells has the cells the page draws
    out = tmp_path / "out"
    assert run("publish", str(out), "--no-images") == 0
    got = tmp_path / "got"
    env = {**os.environ, "DIGA_TEST_HASH": online.hash_password("pw-anna-1")}
    r = subprocess.run(["node", str(ROOT / "tests" / "online_static_settle.test.mjs"), str(out / "site" / "public"), str(out / "cloud"), str(got)],
                       capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0 and "static settle ok" in r.stdout, r.stdout + r.stderr
    assert len(list((got / "book" / "reviews").glob("*.json"))) == 4        # settle, unsettle, settle, settle
    assert run("reviews", "pull", "--from", str(got)) == 0
    st = _el().state()
    assert st["rows"]["r002"]["maize"] == "200" and st["issues"][iid]["outcome"] == "corrected"
    assert [e["by"] for e in _el().events() if e["event"] == "correct"] == ["reviewer anna"]      # once: the first was taken back
    assert viewer._checked(_el(), st)["r001|rice"]["by"] == "reviewer anna"
    kinds = sorted(next(iter(b)) for b in (r["became"] for r in online.ledger("book")))
    assert kinds == ["cancelled", "settled", "settled", "takes_back"]
    # the next publish says these files are in the book: the site shows them no longer as pending
    assert run("publish", str(out), "--no-images") == 0
    assert len(json.loads((out / "cloud" / "book" / "comments.json").read_text())["imported"]) == 4


def test_an_online_take_of_the_suggested_value_restores_the_held_cell(library, tmp_path):
    """R122 (tabgencom-fr-1928-p1 p90 r034 cs_val, `1.3?0`): a reviewer's take online, brought in by the pull, restores the cell
    with the reviewer's reading as its evidence, not a decision left beside a `?`."""
    from diga.element import with_restored
    el = _el()
    el.correct("r002", "maize", "2?0", "an agent", "middle digit damaged", seen="2?0")
    iid = el.issue("r002", "maize", "middle digit damaged", "test")["id"]
    el.decide(iid, "the column total suggests 200, unverified", "test", use="200")
    nc = tmp_path / "nc"
    _settle(nc, "20261123T190359000Z-anna-dddddd.json", row="r002", col="maize", action="use", value="200", held="2?0", issues=[iid])
    assert run("reviews", "pull", "--from", str(nc)) == 0
    st = _el().state()
    shown = with_restored(st, _el())
    assert st["rows"]["r002"]["maize"] == "2?0" and shown["rows"]["r002"]["maize"] == "200"
    p = shown["restored"][("r002", "maize")]["settles"][0]
    assert p["kind"] == "person" and p["by"] == "reviewer anna"
