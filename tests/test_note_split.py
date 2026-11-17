"""A block of text that holds several footnotes is split into its notes (cite.split_notes)."""
from diga import cite

CENSO = ("(1).—Entiéndese por antigüedad de las posesiones agrarias, el tiempo transcurrido hasta abril de 1935.\n"
         "(2).—No se incluye a los ejidatarios.\n(3).—No se incluyen las tierras no cultivadas desde 1933-34.")


def test_notes_one_under_another_whatever_follows_the_mark():
    parts = cite.split_notes(CENSO)
    assert [p[:3] for p in parts] == ["(1)", "(2)", "(3)"] and parts[1] == "(2).—No se incluye a los ejidatarios."


def test_notes_run_on_in_one_line_as_before():
    assert cite.split_notes("(1) Provisional. (2) Excluding Burma.") == ["(1) Provisional.", "(2) Excluding Burma."]


def test_a_wrapped_line_that_opens_with_a_bracket_is_not_a_note():
    one = "(a).—See the table of the year\n(a).—of the first series, which gives the same."
    assert cite.split_notes(one) == [one]              # the same mark twice: one note printed over two lines


def test_plain_text_is_one_part():
    assert cite.split_notes("Source: the yearbook.") == ["Source: the yearbook."]
