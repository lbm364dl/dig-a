"""History's per-figure sources (timeline.provenance): which cells are figures. Judge 20261123T185609-judge-039a."""
from diga import timeline


def test_marked_figures_count_and_labels_with_a_digit_do_not():
    fmt = None
    for v in ("3.580", "3.580 -", "5.6[3) *]", "1[3) *]", "7 por %", "12 950"):
        assert timeline._is_figure(v, fmt), v
    for v in ("Congo belge 2)", "45. — HARENGS *.", "Year 1927-28.", "", "Allemagne"):
        assert not timeline._is_figure(v, fmt), v


def test_a_rate_in_the_first_column_is_traced_to_the_reading_that_gave_it():
    after = {"columns": [{"id": "taux"}, {"id": "pays"}, {"id": "n"}], "rows": {"r001": {"taux": "3.580", "pays": "Suisse", "n": "12"}}}
    strip = {"columns": [{"id": "t"}], "rows": [{"id": "r001", "cells": {"t": "3.580 -"}}]}
    page = {"columns": [{"id": "taux"}, {"id": "pays"}, {"id": "n"}], "rows": [{"id": "r001", "cells": {"taux": "", "pays": "Suisse", "n": "12"}}]}
    got = {p["col"]: p for p in timeline.provenance(after, None, [("strip", strip), ("page", page)])}
    assert got["taux"]["kind"] in ("reread", "moved") and got["taux"]["reading"] == "strip"
    assert "pays" not in got
