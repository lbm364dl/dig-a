"""Every requirement checked at hand-in says how units accepted before it catch up (a refresh kind, or why none)."""
import inspect
import re

from diga import harness, refresh


def test_every_hand_in_requirement_has_a_refresh_kind_or_a_reason():
    src = inspect.getsource(harness._verify)          # verify keeps its results (track.cached); _verify checks
    keys = set(re.findall(r'd\.get\("([a-z_]+)"', src))
    assert keys, "verify no longer reads [done] keys this way: update this test"
    keys -= {"items", "placed"}                                   # the retired key (only refused when false); structure is ALWAYS below
    always = set(re.findall(r"if (\w+_bound)\(", src))
    assert always == {"structure_bound", "placement_bound", "faithful_bound", "refs_bound", "firstlook_bound", "legend_bound", "build_bound"}, f"verify asks something new always ({always}): add it to CATCH_UP and here"
    keys |= {"structure", "placement", "faithful", "refs", "first_look", "legend", "build"}                   # requirements with no [done] key are listed here by hand, one per always-on check
    missing = sorted(keys - set(harness.CATCH_UP))
    assert not missing, (f"hand-in requirements with no entry in harness.CATCH_UP: {missing}. Say which refresh kind lists the accepted "
                         f"units that lack it (add the kind to refresh.py), or 'none: why'")
    for key, how in harness.CATCH_UP.items():
        if isinstance(how, str):
            assert how.startswith("none: ") and len(how) > 20, f"{key}: an exemption says why"
        else:
            unknown = [k for k in how if k not in refresh.KINDS]
            assert how and not unknown, f"{key}: refresh kinds {unknown} do not exist (refresh.KINDS)"
    for k in refresh.KINDS:
        assert k in refresh.KIND_WHY and k in refresh.ITEM_SINCE, f"refresh kind {k} has no reason or no checklist number"


def test_accepted_pages_lacking_pictures_or_placement_are_refresh_items(book, tmp_path, monkeypatch):  # noqa: F811
    """A ▣ with no picture record, and (where the book asks for placement) a cell with no box, are listed for accepted units: this is how
    pages accepted before R62 and the placement checks catch up. Seen on 字源 pdf 13-14, 1106-1107: 24 picture boxes, 1 text box."""
    import json
    from diga import cli, pin
    from diga.element import Element
    from diga.lib import Ref
    from tests.test_placement import PLACED, run
    from diga import harness as H
    monkeypatch.setattr(pin, "char_size", lambda slug, page: (8.0, 12.0))
    f = tmp_path / "t.txt"
    f.write_text("text\nthe form ▣ is drawn\n", encoding="utf-8")
    assert run("import", "book/p1/x1", str(f), "--kind", "text", "--method", "typed") == 0
    assert any("pictures" in m for m in refresh.picture_items("book", [1]))         # ▣ with no record
    assert any("neither a box nor a reason" in m for m in refresh.placement_items("book", [1]))   # asked for now: the unboxed cell is listed
    el = Element(Ref.parse("book/p1/x1"))
    r = next(iter(el.state()["rows"]))
    b = tmp_path / "b.json"
    b.write_text(json.dumps([{"row": r, "col": "text", "box": [100, 100, 300, 113], "figures": [[170, 100, 182, 113]]}]), encoding="utf-8")
    assert run("pin", "book/p1/x1", "--from-file", str(b)) == 0
    assert not [m for m in refresh.picture_items("book", [1]) if "have an id" in m]  # recorded now


from tests.test_runner import book  # noqa: E402,F401
