"""An OCR word that is the figure of the cell beside it says nothing about the cell it was found on (pin.neighbours_word)."""
from diga import pin


def test_the_next_cells_figure_with_its_sign_read_as_a_digit():
    assert pin.neighbours_word("32437142689", "6.056.1238626", ["6.656.123$625", "171.339$653"])      # Mappas pdf 9


def test_another_reading_of_the_cell_itself_stays_a_disagreement():
    assert not pin.neighbours_word("493", "403", ["750", "928"])
    assert not pin.neighbours_word("14081260", "14081266", ["14081266"])        # one digit from its own: this cell's word


def test_a_word_that_is_nobodys_figure_stays():
    assert not pin.neighbours_word("32437142689", "9988776655", ["6.656.123$625"])


def _tok(box, text, engines=("paddle", "rapid")):
    return {"box": box, "text": text, "engines": list(engines), "conf": 0.9}


def test_a_hand_box_takes_the_word_that_stands_in_it():
    """The word the earlier placing put on the cell was the next column's; its own word, read right, stands in the box."""
    from diga import numfmt
    fmt = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    toks = [_tok([193, 807, 238, 819], "32.437.1428689"), _tok([248, 805, 289, 817], "6.056.1238626")]
    rio = {"row": "r004", "col": "rio", "box": [193.4, 807.1, 238.0, 819.1], "status": "differs", "token": "6.056.1238626"}
    pin.read_at(rio, "32.437.142$689", toks, fmt)
    assert rio["status"] == "traced" and rio["token"] == "32.437.1428689"
    bahia = {"row": "r004", "col": "bahia", "box": [248.1, 805.5, 289.5, 816.8], "status": "no_token", "token": None}
    pin.read_at(bahia, "6.656.123$625", toks, fmt)
    assert bahia["status"] == "differs" and bahia["token"] == "6.056.1238626"       # two digits off: its own word, a real disagreement


def test_a_hand_box_with_no_word_keeps_a_closer_reading():
    c = {"row": "r1", "col": "a", "box": [10, 10, 20, 20], "status": "traced", "token": "120", "how": "crop"}
    pin.read_at(c, "120", [_tok([100, 100, 120, 110], "999")])
    assert c["status"] == "traced" and c["token"] == "120"
    d = {"row": "r1", "col": "a", "box": [10, 10, 20, 20], "status": "differs", "token": "999"}
    pin.read_at(d, "120", [_tok([100, 100, 120, 110], "999")])
    assert d["status"] == "no_token" and d["token"] is None
