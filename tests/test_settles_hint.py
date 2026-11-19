"""The brief every unit is handed: before a hidden or cut digit stays a question for a person, look for the same figure printed
elsewhere (at its own or another scale) and for a printed ratio it is part of, and restore it with the claim dig-a checks."""
from diga import harness as H
from tests.test_items import HARNESS
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def test_every_unit_is_handed_the_hint_to_look_elsewhere_before_a_person(book):
    H.path("book").write_text(HARNESS.format(done=""), encoding="utf-8")
    h = H.load("book")
    b = H.brief("book", h["unit"][1], h)
    for words in ("the same figure printed elsewhere, at its own or another scale", 'dig-a find BOOK "<visible digits>"',
                  "a figure per head", "same:CELL/SCALE@SOURCE", "ratio:CELL=A÷B*SCALE@SOURCE"):
        assert words in b, words
