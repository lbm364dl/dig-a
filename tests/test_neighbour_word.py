"""An OCR word that is the figure of the cell beside it says nothing about the cell it was found on (pin.neighbours_word)."""
from diga import pin


def test_the_next_cells_figure_with_its_sign_read_as_a_digit():
    assert pin.neighbours_word("32437142689", "6.056.1238626", ["6.656.123$625", "171.339$653"])      # Mappas pdf 9


def test_another_reading_of_the_cell_itself_stays_a_disagreement():
    assert not pin.neighbours_word("493", "403", ["750", "928"])
    assert not pin.neighbours_word("14081260", "14081266", ["14081266"])        # one digit from its own: this cell's word


def test_a_word_that_is_nobodys_figure_stays():
    assert not pin.neighbours_word("32437142689", "9988776655", ["6.656.123$625"])
