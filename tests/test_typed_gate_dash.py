"""tabgencom dev-334-335 (2026-11-23): the reader read a margin rate with its dash attached ('10.520-'); the import of 10.520 on that
line was refused as a figure no reader read."""
from diga import numfmt, typed


def test_a_dash_printed_after_a_figure_does_not_hide_it():
    fmt = numfmt.of("tabgencom-fr-1928-p1")
    assert typed.held_in("10.520", typed.tokens("10.520-", fmt), fmt)
    assert typed.held_in("10.520", typed.tokens("10.520 —", fmt), fmt)
    assert not typed.held_in("10.521", typed.tokens("10.520-", fmt), fmt)


def test_a_page_number_between_dashes_keeps_its_dashes():
    fmt = numfmt.of("tabgencom-fr-1928-p1")
    assert typed.numfmt_key("-59", fmt) not in typed.tokens("-59-", fmt)       # judge 53d3: a page number between dashes is no -59
