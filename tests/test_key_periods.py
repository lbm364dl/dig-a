"""fao-crops-1955 comments c001/c002 (complaints c046, c047): a key read 8 ('1935-39.') on a 1948-52 column was kept; no tool set what
each note says beside the column it is keyed in. Told, never refused: a key whose note is only a period that falls in another column
of the table and not in its own."""
from diga import cite, lib
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_marks import _keyed, _notes


def test_periods_are_read_from_heads_and_notes():
    assert cite.periods("1948-52") == [(1948, 1952)] and cite.periods("1934/35") == [(1934, 1935)]
    assert cite.periods("1 000 metric tons") == [] and cite.periods("1948 and 1949.") == [(1948, 1948), (1949, 1949)]


def test_a_key_whose_note_names_another_columns_years_is_told(library, tmp_path, capsys):
    _notes(tmp_path, ["(3) Average of 2 years.", "(8) 1935-39.", "(9) 1948.", "(4) 1939.", "(5) Not comparable with 1936."])
    el = _keyed(tmp_path, "Jordan | 4 | 2[8)]\nPeru | 5[8)] | 3[3)]\nChile | 6[4)] | 7[5)]\n", cols="label,a_1934_38,a_1948_52")
    got = cite.key_periods(el)
    assert [(p["row"], p["col"], p["mark"]) for p in got] == [("r001", "a_1948_52", "8")]
    assert got[0]["fits_columns"] == ["a_1934_38"] and [m for m, _ in got[0]["fit"]] == ["9"] and "3" in got[0]["no_year"]
    said = cite.say_period(got[0])
    assert "note 8 ('(8) 1935-39.') names 1935-1939, outside the column's 1948-1952 and within a_1934_38's" in said and "9 '(9) 1948.'" in said
    capsys.readouterr()
    assert run("check", "book/p1/kk") == 0
    out = capsys.readouterr().out
    assert "told, not refused: 1 keys lead to a note whose years fall in another column" in out and "r001/a_1948_52 key 8)" in out
    assert run("key", "book/p1/kk/r001/a_1948_52", "--set", "9)", "--seen", "a raised 9) before 2") == 0
    assert "told, not refused" not in capsys.readouterr().out and not cite.key_periods(Element(lib.Ref.parse("book/p1/kk")))
    assert run("key", "book/p1/kk/r001/a_1948_52", "--set", "8)", "--seen", "a raised 8) before 2") == 0
    assert "told, not refused: r001/a_1948_52 key 8)" in capsys.readouterr().out
