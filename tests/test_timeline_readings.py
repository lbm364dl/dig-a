"""History: several readings of one page say which one each is, what part of the table it read, and what it is to the table now
(maintainer, 2026-11-25, TDC p20: 'read by the vision model' four times read as the same step again; judge 20261125T103223-judge-2ec3:
a box is no part, and a retired or other-layout reading is no witness)."""
from types import SimpleNamespace

from diga import timeline
from diga.element import Element


def test_reading_words_say_which_part_and_role():
    say = timeline._reading_say
    assert say({"reader": "vlm"}, {"nth": 1, "rows": 43, "role": "table"}) == \
        "Reading 1 by the vision model, the whole table (43 lines): the table stands on it"
    w = say({"reader": "vlm"}, {"nth": 5, "rows": 47, "strips": 8, "role": "compared"})
    assert w.startswith("Reading 5 by the vision model, the whole table in 8 strips (47 lines)") and "compared" in w
    # a boxed reading of the whole table is the whole table: only fewer lines than half the table make a part
    assert "the whole table" in say({"reader": "vlm"}, {"nth": 2, "rows": 43, "box": [0, 80, 1000, 950], "role": "compared"})
    assert "a part of the table" in say({"reader": "vlm"}, {"nth": 3, "rows": 6, "part": True, "role": "compared"})
    assert "set aside" in say({"reader": "vlm"}, {"nth": 4, "rows": 43, "role": "set aside"})
    assert "no say" in say({"reader": "vlm"}, {"nth": 4, "rows": 43, "role": "not aligned"})


def _el(retired=()):
    st = {"base": "vlm-a", "columns": [{"id": "a"}, {"id": "b"}]}
    rd = {"vlm-a": {"id": "vlm-a", "columns": [1, 2]}, "vlm-b": {"id": "vlm-b", "columns": [1, 2]},
          "vlm-c": {"id": "vlm-c", "columns": [1, 2, 3]}}
    return SimpleNamespace(state=lambda: st, retired_readings=lambda: set(retired), reading=lambda r: rd[r]), st


def test_reading_role_is_the_comparisons_rule():
    el, st = _el(retired={"vlm-b"})
    role = lambda r: Element.reading_role(el, r, st)
    assert role("vlm-a") == "table"
    assert role("vlm-b") == "set aside"          # retired: no say, not a witness
    # R130: a reading of other columns or another line count still has a say through the alignment (tests/test_aligned.py)
    el2, st2 = _el()
    assert Element.reading_role(el2, "vlm-b", st2) == "compared"
