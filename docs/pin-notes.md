# Boxes for the cells of words: notes tables, `pin --auto`, crossed bilingual names

Agents were boxing by hand the text cells of tables that `pin` left unboxed or boxed wrong. fao-crops-1952 boxed 342 of 342 note
cells by hand, fao-crops-1949 520 of 525, iia-1938-39 1051 of 1295, with scripts written per book on the ink of each page
(fao-crops-1952 `notebox.py`, and several more like it). Three general changes, 2026-11-19.

## 1. A notes table's cells are placed like the lines of a text (`lines.place_cells`)

A notes table is a table named footnotes / fn / notes (`cite.FN_EL`), with two columns or more: `key`, then one text column or more
(a column whose values are words in most rows; a column of short figures that is not printed on the note's line, iia's `table`, is
not placed). Before, `pin` placed the last column only, as the row's text (`lines.place`), so the key and the first language were
never boxed. A short note printed alike in both languages ('Palestine.', '1936.') was taken on either side.

Now each cell is placed:
- each text column by the page's words that spell it (`lines.locate`), restricted to the notes' region. When the notes are printed
  in two languages side by side, each column only on its own side: the cut is the gutter between the columns' x-ranges, measured on
  the notes placed with confidence (ten letters or more, three fifths spelt) and on hand boxes; with no such notes, the widest
  stretch with no ink down the notes' region. A note's words are kept only on lines that follow each other, one line going on to
  the next from its end to the next line's start (iia-1938-39 p319: notes run in one after another). Words beside a note on its line
  are not added to it (the next note's, iia-1938-39 p304). Its line is carried over the ink to marks the OCR left out, never into
  another note's words;
- a hand box wins and stands as a placed row for the rows around it;
- the rows no word places: the printed lines of ink in the gap between the rows placed around them, on the column's side, inside
  the notes' region (the reading's box, else the layout's footnote regions together, else the band under the page's tables down to
  its footer). Lines are cut where a row of pixels has next to no ink, and a band higher than a line and a half again at its
  emptiest row (notes set close). Printed rules (wide and flat pieces of ink, slanted too), the scan's border (tall and thin) and ink
  beyond a wide gap on the line are left out. One band per row; with more bands than rows, a band beginning in the key's place
  starts a note;
- the key: the ink at the start of the note's first line, taken as the first run of ink no wider than its characters can be, cut
  from the text at the widest gap. It is refused where the letters after it stand apart as far (a typescript: fao-crops-1949),
  where its ink runs on over the line (a key raised over the line), for a speck, or for a "line" two lines high. Where the text
  begins with a word as short as the key, it is looked for only where the other notes' keys end. The text's box then begins after
  the key. The key cell is boxed once, from the first language's line.

`how` on each cell: `token` (words), `ink`, `agent` (hand).

Placed only where the words or the ink leave one reading (narrowed after measuring, run 20261119T034442-tool-8f9a):
- two languages with no cut found between them (no gutter in the notes' region, no note long enough to place each side: fao-crops-1952
  p28, whose reading's box is the whole page): a note alike in both languages ('1936-38.', 'Palestine.') is not placed by words,
  since the one word the OCR read may be the other language's; and no column is placed by the ink, which cannot tell one language's
  lines from the other's;
- a gap open to the region's edge (rows before the first note placed, or after the last) takes only the lines of ink that run on
  from the placed note, the first within a line of it and none past a blank wider than a line (fao-crops-1952 p26: the first note
  took the table's lines from the top of the page down); with no note placed in the column, the lines must run on all through;
- the key cell only from the first language's line: a later language prints the key again on its own side (fao-crops-1952: 27 keys
  were boxed on the French side), and never higher than 1.3 lines (ink run on into the next note's key);
- a key only where the note begins its line, at the column's left edge (the lower quartile of where its notes' first lines begin):
  a note run in after another inside a line (iia-1938-39 p338 '… années. — 2) Moyenne …') may have taken another note's alike words,
  and its key's place is not known. iia's keys far from the hand box: 34 of 121 → 6 of 59.

## 2. `pin REF/ROW/COL --auto` for a cell of words (`pin.auto_box`)

A column of figures is placed as before. A column of words (labels, a note's key or text) takes its x-range from its own boxed
cells: its hand boxes where it has three or more, else its cells boxed by words. The cell's width is its own text's length at the
column's width per letter, from the column's left edge (or its right edge where the column's cells end alike). The row's height
comes from its figures (not a dash's flat box), else from its cells of words on one line. A hand-boxed figure counts whatever
status the trace left on it. In a table printed in panels side by side, only the rows whose figures stand where this row's do are
used.

## 3. `uncross` for a name and its translation (`pin.alike`)

Two text cells of one row are exchanged when their words fold alike and their boxes stand crossed against the column medians (as
before for words that fold the same). Alike means a difflib ratio ≥ 0.8 (`ALIKE_RATIO`), or a common start of three letters or more
that is longer than either ending, with endings of four letters or fewer. Set on every pair of label cells boxed by words in one row
over the library (study `pairs.py` in run 20261119T010051-tool-de1f):

| likeness | crossed | not crossed |
|---|---|---|
| ≥ 0.9 (most the same words) | 1426 | 613 |
| 0.8 – 0.9 (Jordan / Jordanie, Algeria / Algérie, Peru / Pérou) | 125 | 891 |
| 0.7 – 0.8 | 9 | 344 |
| 0.6 – 0.7 | 9 | 1021 |
| 0.5 – 0.6 | 7 | 1212 |
| under 0.5 (France / '* 5993': not a pair of names) | 25 | not counted |

Under 0.8 the crossed pairs are translations too (Italy / Italie, Mexico / Mexique, ASIA / ASIE, Iraq / Irak, Cyrenaica /
Cyrénaïque at 0.74): the stem-and-ending rule takes them. Spain / Espagne and Brazil / Brésil are not taken: no rule here tells them
from two different names.

## Measured

`dig-a over` over every table of the library, before and after. Truth: the hand boxes the library holds (`pinbox` events; a box
shared by several cells of one element is a region, left out: 123). "pin boxes": what pin gives by itself with every hand box hidden.

Re-measured with the narrowing above (run 20261119T034442-tool-8f9a, its report has the tables per book). "Wrong line": the box's
middle is outside the hand box's rows. "Far": its centre more than 15 permille outside the hand box (a wrong note, not a loose hand
box). In sum (all books):

- Note text cells (3250 hand-boxed): boxed by pin 1606 → 2558; within IoU 0.5 of the hand box 814 → 1847; IoU < 0.2 477 → 166; on a
  wrong line 253 → 74; far 440 → 47. Without the narrowing: 2574 boxed, 111 on a wrong line, 115 far.
- Note keys (1987): 0 → 551 boxed; 323 within IoU 0.5, 11 on a wrong line, 11 far (fao-crops-1952 416 boxed, 4 wrong line, 2 far).
  Without the narrowing: 749 boxed, 59 on a wrong line, 166 far (fao-crops-1952 39 and 92: keys from the French side). IoU is a poor
  witness for a key: hand key boxes are drawn loose (fao-crops-1952: 14 permille wide round a 4 permille key).
- Hand boxes: every one of 5366 on note cells stands exactly as drawn.
- Label cells (14103): within IoU 0.5 4549 → 5104; on a wrong line 773 → 484 (fao-crops-1952 172 → 13 of 378, fao-crops-1949 158 → 28
  of 864); alike bilingual pairs left crossed 337 → 0.
- Figure cells: 0 of 3053 tables changed; tables with no text cell: 0 of 376 changed.
- Label cells whose box changed on tables with no hand box: one table (indisch-verslag-1940 p256 t175, one crossed Dutch / English row, right).
- `--auto`, each hand-boxed cell from the other cells' hand boxes (what an agent who boxed some cells gets for the rest): labels
  869 → 13101 boxed (204 → 6738 within IoU 0.5, 536 → 2868 wrong), notes 0 → 4182 (1924 within 0.5, 1291 wrong; iia's run-in
  notes 916 of those, where a column's x-range means little). On a fresh pin with no hand box anywhere, `--auto` for a label takes
  the column from the trace's own word boxes and is mostly wrong where those are (mappas-brasil-1841-42: 1858 of 2166): look at
  every `--auto` box (`view REF --cells`), as the command says.

Where it is weak: notes run in one after another on long lines (iia-1938-39 p314, p319, p363). The keys of the fao-crops-1949
typescript, raised over the line, are mostly left unboxed. The hand boxes themselves are off on some pages (fao-crops-1949 p27: one
line too high; p87: keys beside where they are printed), so part of "wrong" is the truth's.
