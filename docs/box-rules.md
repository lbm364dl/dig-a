# Box rules: proving a unit's boxes by rule and close crop

A switch, off by default. On, a unit proves its boxes by what a rule checks and by close crops of only the boxes a rule flags;
the whole-table picture (`view --cells`, `pin --reviewed`) is not asked. Off, hand-in is as before.

## The switch

| where | value |
|---|---|
| `DIGA_BOX_RULES` (one invocation) | `on`, `off`, `half` |
| `[boxes] rules` in `harness-run.toml` | `true`, `false` (default), `"half"` |
| `half` | each unit's arm by a hash of its book and id: a wave runs both ways, a rerun keeps its arm |
| `run.json` of a unit run | `box_rules`: true or false, the arm the trial reads |

The arm a unit is accepted under is kept on its `done` event (`box_rules: true`; nothing when false), and every later check of
its pages reads it: refresh hand-in and `refresh-list`, a comments run, the new work of a refresh, a recheck (`harness.box_rules_on`).
A unit being handed in takes the arm of its run, outside a run the switch. Units accepted before are not rechecked under the
rules (`harness.CATCH_UP["box_rules"]`).

## The rules (`boxrules.py`)

A box made from an OCR word whose text is the cell's (`clean`) is not checked, except for a value its column prints more than once.
A numeral: a value of Arabic numbers and Roman numerals I-XXXIX with their separators ('IV', 'XII 1939', '31-XII', '1937-38').
A line's height: the largest of the pin's pitch, 1.25 glyph heights, and the median distance from each figure's box to the
next box below it (a page of figures pinned as text lines has a pitch under its printed spacing).

| rule | flags | hand-in |
|---|---|---|
| `estimated` | a box that is the grid's estimate | not a box: place it or give a reason |
| `taller_than_line` | a figure or numeral boxed 1.6 lines high or more, over ink of more than one line | fix or confirm |
| `overlap` | a figure or numeral whose box covers half or more of another figure's or numeral's box | fix or confirm |
| `empty` | a box with under a fifth of the ink its visible characters need (`?` not counted) | fix or confirm |
| `cut` | `pin.cut_by_box`: a box that cuts a glyph, leaves out leading digits, or takes in a neighbour's | fix or confirm |
| `note_takes_other` | in a notes element (`cite.FN_EL`), a box holding two or more OCR words (letters) of other lines and none of its own | fix or confirm |
| `placement` | what `pin --faults` says today (too small, too large, off the grid, …) | fix or confirm |
| `off_line` | a figure or numeral in a table 0.6 lines or more off the line of its row's clean figures, toward a line its column prints on | advice |
| `same_word_elsewhere` | the same, for a clean OCR word of a value its column prints more than once | advice |

Dropped: the glyph count alone; `cut`'s "a glyph right of the figure" (0 of 9 right on TDC).

## What a unit does

| step | command |
|---|---|
| see what is flagged | `dig-a harness done SLUG UNIT --dry-run`, `dig-a pin REF --faults` |
| crops of the flagged boxes (12 a sheet, box in red, neighbours in blue) | `dig-a pin REF --sheet` |
| a wrong box | `dig-a pin REF/ROW/COL --box X0 Y0 X1 Y1 --fit` |
| a right box | `dig-a pin REF/ROW/COL --right "what the crop shows"` |

`--right` is refused without a sheet showing the box as it is now, and (in a run) in the same shell command as the sheet. It
records `box_confirmed` (who, what was seen, the sheet, the box's fingerprint): a later change to that box asks again for that cell.

## Measured (2026-11-27, accepted units of today, scratch copy)

Precision: boxes judged on close crops, wrong of flagged.

| rule | TDC | FAO |
|---|---|---|
| cut | 17/21 | 16/20 |
| empty | 21/22 | 20/20 |
| taller_than_line | 1/1 (one flag in the book) | 20/20 |
| overlap | 35/40 | 17/23 |
| note_takes_other | no flag | 19/20 |
| off_line | 0/13 (figures set against braces) | 16/16 |
| same_word_elsewhere | no flag | 18/24 |
| estimated | 6/10 | 7/10 |

Boxes to fix or confirm per accepted unit (median / max), and estimates to place or give a reason (median / max):

| book | units | to fix or confirm | estimates | heaviest unit |
|---|---|---|---|---|
| tdc-fr-1867-1876-p1 | 20 | 6.5 / 16 | 9.5 / 41 | |
| fao-crops-1953 | 42 | 8 / 32 | 0 / 227 | the dates and type codes of one unit are all estimates |
| tabgencom-fr-1928-p1 | 115 | 1 / 38 | 23 / 247 | |
| mappas-brasil-1841-42 | 47 | 8 / 147 | 2 / 260 | front-2-5: one box width for a whole column, cutting the wider figures' first digits (9 of 10 looked at are real) |
| iia-1938-39 | 37 | 11 / 86 | 7 / 137 | t85-87: every note boxed over the whole notes block (8 of 8 real) |
| indisch-verslag-1940 | 137 | 4 / 123 | 13 / 324 | III-2-b: boxes on blank paper beside their figures (8 of 8 real) |

tabgencom pdf 75 (its page text, figures read as lines) was flagged 287 times "taller than its line" and 38 times as a note: its
pin's pitch (5.2) is under its printed line spacing, and its lines are not notes. The line height is now also measured from the
boxes themselves, and the note rule applies to notes elements only: 1 and 0 flags. A table's number read into two cells and boxed
on the one print (indisch pdf 27, contents) is not an overlap.

Known faults: the ten tables of the blind test (`truth.json`, 41 faulty boxes put back): the hand-in rules flag 11, the advice
rules 11 more; most of the rest are dates boxed on the same word one line off (FAO) and agent boxes resized by a digit (TDC).

## The trial

`DIGA_BOX_RULES=half dig-a harness run SLUG --wave` on at least three books (TDC or FAO, and one of tabgencom, mappas, iia).

| measure | from |
|---|---|
| cost and turns on boxes per unit | the run folders: calls of `pin`, `view --cells`, `--sheet`, `--right`, and refusals naming boxes |
| known faults caught or missed | `dig-a box-trial SLUG UNIT... --out DIR --faults 3`: in memory, three boxes a table moved one line, cut by a digit on the left, or put on the next cell; the rules arm's tables shown as crops of what the rules flag, the whole arm's as the whole table; a reviewer who did neither unit marks what is wrong; `--score key.json verdicts.json` |
| faults left in what was accepted | the same command with `--sample N`: N real boxes a table shown blind, marked by the same reviewer |
| acceptance | `harness-log.jsonl`: accepted at first hand-in, refusals, released |

A planted fault counts as caught on the rules arm only when a rule flags it and the reviewer calls it wrong; on the whole arm when
the reviewer points inside it. Nothing is written to the library: the faults live in memory, the pictures and `key.json` in DIR.
Adopt the rules arm when it catches at least as many planted faults as the whole arm, leaves no more faulty boxes in the blind
sample, and costs less on boxes; otherwise keep the switch off and say which rule or which kind of fault decided it.
