"""The cells of a notes table placed by pin itself (fao-crops-1952: 342 of 342 note cells boxed by hand, by ink scripts per page),
`pin --auto` for a cell of words, and uncross for a name and its translation standing crossed (Jordan / Jordanie)."""
import numpy as np

from diga import lines, pin

HP, WP = 1000, 800          # the page's pixels: one per permille down, 0.8 across


class _Ref:
    slug, page, element = "book", 1, "footnotes"


class _El:
    ref = _Ref()

    def reading(self, rid):
        return {}


def _page(notes, y0=770.0, pitch=9.0, h=5.0):
    """A grey page with notes printed in two languages side by side: each line a small key, then words; nothing else."""
    g = np.full((HP, WP), 255, dtype=np.uint8)
    px = lambda x: int(x / 1000 * WP)
    for i, (en, fr) in enumerate(notes):
        y = int(y0 + i * pitch)
        for x_key, x_text, text in ((60, 72, en), (510, 522, fr)):
            g[y + 1:y + int(h) - 1, px(x_key):px(x_key) + 3] = 0            # the key, a little smaller than the text
            x = x_text
            for w in text.split():
                g[y:y + int(h), px(x):px(x + 2.2 * len(w))] = 0
                x += 2.2 * len(w) + 3.0
    return g


NOTES = [("Average of four years.", "Moyenne de quatre années."), ("Palestine.", "Palestine."), ("1937-39.", "1937-39."),
         ("Figures collected for taxation purposes.", "Chiffres soumis à l'impôt.")]


def _state():
    return {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}, {"id": "text_fr"}],
            "rows": {f"r{i + 1:03d}": {"key": str(i + 8), "text": en, "text_fr": fr} for i, (en, fr) in enumerate(NOTES)}}


def _quiet(monkeypatch, hand=None):
    monkeypatch.setattr(lines, "_figure_boxes", lambda el: [])
    monkeypatch.setattr(lines, "_table_cells", lambda el: [])
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 768.0, 700.0, 806.0]}])
    monkeypatch.setattr(pin, "agent_boxes", lambda el, st, **k: hand or {})


def test_a_notes_table_no_word_spells_gets_one_box_per_row_in_order(monkeypatch):
    """No OCR word on the page: every note is placed on the printed ink inside the notes' region, one band per row in reading order,
    the English on the left half and the French on the right, the key at the band's left and the text after it, each said 'ink'."""
    _quiet(monkeypatch)
    st = _state()
    assert lines.notes_table(_El(), st) and lines.note_columns(st) == ("key", ["text", "text_fr"])
    got = lines.place_cells(_El(), st, toks=[], g=_page(NOTES))
    for i, r in enumerate(st["rows"]):
        y = 770 + 9 * i
        key, en, fr = got[(r, "key")], got[(r, "text")], got[(r, "text_fr")]
        assert {key["how"], en["how"], fr["how"]} == {"ink"}
        for b in (key["box"], en["box"], fr["box"]):
            assert y - 1 <= b[1] and b[3] <= y + 6             # its own printed line, in order
        assert 59 <= key["box"][0] and key["box"][2] <= 65        # the key at the left …
        assert 71 <= en["box"][0] < 74 and en["box"][2] < 500     # … the text after it, on the left half
        assert 521 <= fr["box"][0] < 524 and fr["box"][2] > 530   # the French on the right half, its own key cut off


def test_a_hand_box_wins_and_the_rows_around_it_take_the_ink(monkeypatch):
    hand = {("r002", "text"): {"box": [71.0, 778.0, 99.0, 785.0]}}
    _quiet(monkeypatch, hand)
    got = lines.place_cells(_El(), _state(), toks=[], g=_page(NOTES))
    assert got[("r002", "text")] == {"box": [71.0, 778.0, 99.0, 785.0], "how": "agent", "lines": [[71.0, 778.0, 99.0, 785.0]]}
    assert got[("r003", "text")]["how"] == "ink" and 788 <= got[("r003", "text")]["box"][1] < 790


def test_a_line_the_words_spell_with_its_key_begins_after_the_key(monkeypatch):
    """The OCR read the key with the first word ('8Average'): the text's box begins after the key's ink, and the key is boxed alone."""
    _quiet(monkeypatch)
    toks = [{"text": "8Average", "box": [60.0, 770.0, 89.6, 775.0], "conf": 0.9}, {"text": "of", "box": [92.6, 770.0, 97.0, 775.0], "conf": 0.9},
            {"text": "four", "box": [100.0, 770.0, 108.8, 775.0], "conf": 0.9}, {"text": "years.", "box": [111.8, 770.0, 125.0, 775.0], "conf": 0.9}]
    got = lines.place_cells(_El(), _state(), toks=toks, g=_page(NOTES))
    assert got[("r001", "text")]["how"] == "token" and 71 <= got[("r001", "text")]["box"][0] < 74
    assert got[("r001", "key")]["how"] == "ink" and got[("r001", "key")]["box"][2] <= 65


def _tok(text, x, y):
    return {"text": text, "box": [x, y, x + 2.2 * len(text), y + 5.0], "conf": 0.9}


def test_two_languages_with_no_cut_between_them_place_only_what_the_words_tell_apart(monkeypatch):
    """fao-crops-1952 p28: the notes' region is the whole page (the reading's box), a table's full-width line stands in it, so no
    gutter is found, and no note is long enough to place the languages' sides. 'Palestine.' is printed alike in both languages:
    the words cannot tell which is which, and the ink cannot tell one language's lines from the other's. Neither is placed."""
    _quiet(monkeypatch)
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 690.0, 965.0, 806.0]}])
    notes = [("1936-38.", "1936-38."), ("Palestine.", "Palestine."), ("1928.", "1928."), ("Bread wheat.", "Blé tendre.")]
    g = _page(notes)
    g[700:706, int(0.06 * WP):int(0.95 * WP)] = 0             # a table's line across the page, over the gutter
    # the OCR read the short notes on the French side only (p28: '1936-38.' in English is not among its words): the French words
    # are the only ones that spell the English cell
    toks = [_tok(fr, 522.0, 770.0 + 9 * i) for i, (en, fr) in enumerate(notes[:3])]
    toks += [_tok("Bread", 72.0, 797.0), _tok("wheat.", 86.0, 797.0), _tok("Blé", 522.0, 797.0), _tok("tendre.", 532.6, 797.0)]
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}, {"id": "text_fr"}],
          "rows": {f"r{i + 1:03d}": {"key": str(i + 1), "text": en, "text_fr": fr} for i, (en, fr) in enumerate(notes)}}
    got = lines.place_cells(_El(), st, toks=toks, g=g)
    for r in ("r001", "r002", "r003"):                          # alike in both languages: not placed
        assert (r, "text") not in got and (r, "text_fr") not in got
    assert got[("r004", "text")]["box"][0] < 100 and got[("r004", "text_fr")]["box"][0] > 500     # not alike: each its own words
    assert not [k for k, x in got.items() if x["how"] == "ink" and k[1] != "key"]          # no text by the ink
    assert got[("r004", "key")]["box"][2] <= 65                 # the key at the start of its English line, placed by its words


def test_the_first_note_takes_only_the_lines_that_run_on_from_the_placed_notes(monkeypatch):
    """fao-crops-1952 p26: the first note, which no word spells, took every line of ink from the region's top down to the second note,
    the table's lines too. It takes only its own line, the one that runs on to the placed notes with no blank wider than a line."""
    _quiet(monkeypatch)
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 690.0, 400.0, 806.0]}])
    notes = [("Partly estimated.", ""), ("Includes mixed grain.", ""), ("Figures collected for taxation.", ""), ("Average of four years.", "")]
    g = np.full((HP, WP), 255, dtype=np.uint8)
    px = lambda x: int(x / 1000 * WP)
    for y in (700, 709, 718):                                  # the table's last lines, well above the notes
        g[y:y + 5, px(60):px(300)] = 0
    toks = []
    for i, (en, _) in enumerate(notes):
        y = 770 + 9 * i
        g[y + 1:y + 4, px(60):px(60) + 3] = 0
        x = 72.0
        for w in en.split():
            g[y:y + 5, px(x):px(x + 2.2 * len(w))] = 0
            if i:
                toks.append(_tok(w, x, float(y)))
            x += 2.2 * len(w) + 3.0
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}],
          "rows": {f"r{i + 1:03d}": {"key": str(i + 1), "text": en} for i, (en, _) in enumerate(notes)}}
    got = lines.place_cells(_El(), st, toks=toks, g=g)
    first = got[("r001", "text")]
    assert first["how"] == "ink" and first["box"][1] >= 768 and first["box"][3] <= 777      # its own line, not the table's
    assert lines._run_on([[0, 700, 10, 705], [0, 770, 10, 775]], from_top=False, whole=True) == []


def test_the_key_is_boxed_from_the_first_language_only(monkeypatch):
    """A key printed again before the French text (fao-crops-1952) is not the key column's: when the English line shows no key, the
    key cell stays unboxed rather than take the French one."""
    _quiet(monkeypatch)
    g = _page(NOTES)
    g[:, : int(0.07 * WP)] = 255                                # the English keys not printed (left out of the scan)
    got = lines.place_cells(_El(), _state(), toks=[], g=g)
    assert got[("r001", "text_fr")]["how"] == "ink"
    assert all(got.get((r, "key")) is None or got[(r, "key")]["box"][0] < 500 for r in _state()["rows"])


def test_a_note_run_in_after_another_inside_a_line_gets_no_key(monkeypatch):
    """iia-1938-39 p338: notes run in one after another along a line ('… années. — 2) Moyenne …'). A key is taken only where the
    note begins its line, at the notes' left edge; the run-in note's key is left to the hand."""
    _quiet(monkeypatch)
    monkeypatch.setattr(lines.words, "regions", lambda slug, page: [{"n": 1, "label": "vision_footnote", "box": [55.0, 765.0, 400.0, 806.0]}])
    g = np.full((HP, WP), 255, dtype=np.uint8)
    px = lambda x: int(x / 1000 * WP)
    printed = [(770, [("1", 60.0, ["Partly", "estimated."]), ("2", 130.0, ["Bread", "wheat."])]),
               (779, [("3", 60.0, ["Includes", "mixed", "grain."])]), (788, [("4", 60.0, ["Average", "of", "four", "years."])])]
    toks, rows = [], {}
    for y, notes in printed:
        for k, x_key, ws in notes:
            g[y + 1:y + 4, px(x_key):px(x_key) + 3] = 0
            x = x_key + 12.0
            for w in ws:
                g[y:y + 5, px(x):px(x + 2.2 * len(w))] = 0
                toks.append(_tok(w, x, float(y)))
                x += 2.2 * len(w) + 3.0
            rows[f"r{len(rows) + 1:03d}"] = {"key": k, "text": " ".join(ws)}
    st = {"kind": "table", "columns": [{"id": "key"}, {"id": "text"}], "rows": rows}
    got = lines.place_cells(_El(), st, toks=toks, g=g)
    assert got[("r002", "text")]["how"] == "token" and got[("r002", "text")]["box"][0] > 135
    assert ("r002", "key") not in got                          # run in after note 1: no key
    assert got[("r001", "key")]["box"][2] <= 65 and got[("r003", "key")]["box"][2] <= 65


def test_auto_box_for_a_label_cell_from_the_boxed_text_cells_of_its_column():
    """fao-crops-1952 pdf 25: `pin REF/ROW/label --auto` was refused, the column's cells being words (status text). Its left edge and
    width per letter come from the column's boxed labels, its height from the row's traced figures."""
    st = {"rows": {}}
    cells = []
    for i, name in enumerate(["Jordan", "Algeria", "Egypt", "Uganda", "Cyrenaica"]):
        r = f"r{i + 1:03d}"
        y = 200 + 10 * i
        st["rows"][r] = {"label": name, "v": "12"}
        cells.append({"row": r, "col": "v", "status": "traced", "how": "token", "box": [400.0, y, 410.0, y + 6]})
        if name != "Egypt":
            cells.append({"row": r, "col": "label", "status": "text", "how": "token", "box": [50.0, y, 50.0 + 4 * len(name), y + 6]})
    side = {"cells": cells}
    assert pin.auto_box(side, "r003", "label", st) == [50.0, 220.0, 70.0, 226.0]         # 'Egypt': 5 letters of 4 permille
    assert pin.auto_box(side, "r003", "label")[0] == 50.0                                 # without the state: the column's medians
    notes = {"cells": [{"row": "n1", "col": "text", "status": "text", "how": "agent", "box": [70.0, 770.0, 190.0, 777.0]},
                       {"row": "n2", "col": "key", "status": "text", "how": "token", "box": [60.0, 779.0, 64.0, 785.0]},
                       {"row": "n2", "col": "text", "status": "text", "how": "token", "box": [72.0, 779.0, 200.0, 786.0]}]}
    assert pin.auto_box(notes, "n1", "key") == [60.0, 770.0, 64.0, 777.0]              # a note's key: its row has only words
    # a key '9' boxed by hand joins the pin as a figure by its value (no_token, agent): the key column is still one of words
    notes["cells"][1].update(status="no_token", how="agent")
    assert pin.auto_box(notes, "n1", "key") == [60.0, 770.0, 64.0, 777.0]
    figs = {"cells": [{"row": "a", "col": "v", "status": "no_token", "how": "grid", "box": [400.0, 100.0, 410.0, 106.0]},
                      {"row": "a", "col": "label", "status": "text", "how": "token", "box": [50.0, 100.0, 90.0, 106.0]}]}
    try:                                                     # a column of figures: as before, refused with no traced figure
        pin.auto_box(figs, "a", "v", st)
        assert False
    except pin.lib.FolioError:
        pass


def test_uncross_exchanges_a_name_and_its_translation_standing_crossed_only():
    """fao-crops-1952 pdf 25: 'Jordan' took the words 'Jordanie' in the French column and the French cell the English words; uncross
    exchanged only cells whose words fold the same. Alike names are exchanged too, and only where they stand crossed."""
    pairs = [("Jordan", "Jordanie"), ("Albania", "Albanie"), ("Austria", "Autriche"), ("Belgium", "Belgique"), ("Bulgaria", "Bulgarie"),
             ("Algeria", "Algérie"), ("Wheat", "Blé")]
    st = {"rows": {f"r{i}": {"label": n, "label_fr": f} for i, (n, f) in enumerate(pairs)}}
    cells = []
    for i, r in enumerate(st["rows"]):
        y = 200 + 10 * i
        crossed = r in ("r0", "r6")
        cells.append({"row": r, "col": "label", "how": "token", "status": "text", "token": "en", "box": [805, y, 854, y + 7] if crossed else [29, y, 71, y + 7]})
        cells.append({"row": r, "col": "label_fr", "how": "token", "status": "text", "token": "fr", "box": [22, y, 65, y + 7] if crossed else [814, y, 860, y + 7]})
    assert pin.alike("Jordan", "Jordanie") and pin.alike("Cyrenaica", "Cyrénaïque") and pin.alike("Uganda", "Ouganda")
    assert not pin.alike("Wheat", "Blé") and not pin.alike("Spain", "Espagne")
    assert pin.uncross(cells, st) == 1                       # Jordan / Jordanie; 'Wheat' / 'Blé' are not alike: left as they stand
    by = {(c["row"], c["col"]): c for c in cells}
    assert by[("r0", "label")]["box"][0] == 22 and by[("r0", "label_fr")]["box"][0] == 805 and by[("r0", "label")]["token"] == "fr"
    assert by[("r5", "label")]["box"][0] == 29                # Algeria / Algérie alike but not crossed: no exchange
    assert by[("r6", "label")]["box"][0] == 805
    assert pin.uncross(cells, st) == 0


def test_uncross_leaves_alike_names_each_in_its_own_column():
    """Jordan / Jordanie, Egypt / Egypte, Uganda / Ouganda, OCEANIA / OCÉANIE each boxed in its own column (English on the left,
    French on the right): alike, but not crossed, so nothing is exchanged and no box moves."""
    pairs = [("Jordan", "Jordanie"), ("Egypt", "Egypte"), ("Uganda", "Ouganda"), ("OCEANIA", "OCÉANIE"), ("Albania", "Albanie"),
             ("Belgium", "Belgique")]
    st = {"rows": {f"r{i}": {"label": n, "label_fr": f} for i, (n, f) in enumerate(pairs)}}
    cells = []
    for i, r in enumerate(st["rows"]):
        y = 200 + 10 * i
        cells.append({"row": r, "col": "label", "how": "token", "status": "text", "token": "en", "box": [29, y, 71, y + 7]})
        cells.append({"row": r, "col": "label_fr", "how": "token", "status": "text", "token": "fr", "box": [814, y, 860, y + 7]})
    assert all(pin.alike(n, f) for n, f in pairs)
    before = [dict(c) for c in cells]
    assert pin.uncross(cells, st) == 0
    assert cells == before
    by = {(c["row"], c["col"]): c for c in cells}
    assert by[("r0", "label")]["box"][0] == 29 and by[("r0", "label")]["token"] == "en"          # Jordan stays on the left
    assert by[("r0", "label_fr")]["box"][0] == 814 and by[("r0", "label_fr")]["token"] == "fr"   # Jordanie on the right
