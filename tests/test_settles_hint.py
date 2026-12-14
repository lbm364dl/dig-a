"""Before a hidden or cut digit stays a question for a person, look for the same figure printed elsewhere (at its own or another
scale) and for a printed ratio it is part of, and restore it with the claim dig-a checks. R121: said by `decide` and `hold` at the
moment a held digit is left for a person, not in the brief at the start."""
from diga import harness as H
from tests.test_items import HARNESS
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def test_every_unit_is_handed_the_hint_to_look_elsewhere_before_a_person(book):
    from diga import guide as G
    b = G.elsewhere_hint("1?3", None)
    assert G.elsewhere_hint("123", None) == "" and G.elsewhere_hint("1?3", ["sum:x"]) == ""
    for words in ("the same figure printed elsewhere, at its own or another scale", 'dig-a find BOOK "<visible digits>"',
                  "a figure per head", "same:CELL/SCALE@SOURCE", "ratio:CELL=A÷B*SCALE@SOURCE"):
        assert words in b, words
