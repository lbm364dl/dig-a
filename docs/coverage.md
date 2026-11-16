# Coverage by place (`dig-a coverage`)

A printed line is held by the part that stands where it is printed. The same words printed elsewhere on the page hold nothing here
(a title repeated as running head, a country in two tables, a column of text whose words recur). Tools state facts; the gate decides.

Regression: Mulhall 1899 pdf 665 and 658 lost an unruled table when an old column text was retired. The old check (any printed word
found anywhere in any part) said nothing; this one lists every line of it.

## What is compared

- The page's words: the word boxes read on the scan (`dig-a ocr`, the frame pin and lines place in), else the rough layer (text layer
  or local OCR). Words two engines read at one place are one word with two readings: held when either is.
- Not taken as printed (neither held nor unheld): a word every engine read with confidence under 0.8; a word of 3+ letters standing
  taller than wide (print across the grain, an upright column head); a word whose box would hold three times its letters (small
  print summed up). Measured on 45 looked-at lines: garbles 0.4-0.75, print 0.85+.
- A unit: a text's row (its printed lines as placed), a table's cell (as pinned or boxed by hand), a recorded header cell, a column
  name when no header is recorded. Rough-layer copies and scratch reads (`items.working`) hold nothing.

## How a word is held (tightest known place first)

| State | Means |
|---|---|
| place | a unit whose box holds most of the word, and whose text spells it (OCR slips allowed) |
| picture | inside a figure's box, a ▣ cell's box, or a boxed ▣ inside a text |
| region | a unit with no box, inside the region its part was read from (the reading's box, or the column it was cut from) |
| key | a footnote key a reading set aside; a key run into a figure ('⁷7.4' read '77.4') is the figure |
| text | a unit with no known place, or the part of a placed unit's text no word at its place spells (a line its placement missed): its text spells the line piece, words in order; place unknown |
| elsewhere / nothing | no unit at its place; units placed elsewhere spell it / no unit spells it |

- Header cells and column names recorded without a box have no region: often printed above the box the table was read from.
- Spelling: substring, a glued footnote key, most letters in order; o/0 and l/i/1 one; ligatures written out (Œ = OE: Tableau
  pdf 159 '34.—ŒUFS' read 'OEUFS'); a misread figure never matches another figure by text only.

## What is reported

- Runs: words not held at their place, between held words of one printed line. A run counts when it has two real words (one of
  3+ letters or a 3+ digit figure).
- Words set aside (unsure, upright, summed) are counted on the page. Most of a page's words set aside: `NOT CHECKED`, neither
  covered nor refused; the unit's list asks it (`held`, answerable).
- `not held`: `nothing`, or `elsewhere` (says which unit spells it elsewhere). Each with its key `[held-…]`.
- `misplaced?`: a unit spells the run (in order, or most words) but stands on print another unit holds too: two parts claim one
  printing, this printing has none. A placement to look at (`dig-a view`, `pin --box`), not content missing.
- `by text only, place unknown`: held only by text; weaker, for information. A count; `--text-only` lists them.
- `answered`: a line an agent answered with `dig-a looked` (who, why).
- `--json`: every line with its segments and holders. `--without t10,t11`: as if those parts were not there (ask before `retire`).

## The gate (`harness done`, `harness recheck`)

- Refuses `nothing` and `elsewhere` lines on the unit's pages, unless a `left_out` entry in method/ names the page, or an agent
  answered that line (`dig-a looked BOOK/pN --item held-… --seen … --because …`). It prints how many stand answered and by whom.
- Not checked pages are not refused.
- Reports only: `misplaced?`, `by text only`.
- Why not refuse `misplaced?`: the 11 looked at were all placement faults (a row on a repeated phrase, a heading on the running
  head, a table boxed on another table with the same names), the content held; 24 such lines on the measured pages, 22 in Mulhall.

## Answering one line (`dig-a looked`)

| Key part | Why |
|---|---|
| page (`BOOK/pN`) | the answer is about this printing |
| what the line says, folded (case, accents, punctuation, ligatures, o/0, l/1) | the fact itself: a line that reads otherwise asks again |
| which printing (`#2`), only when the page has the same unheld words twice | two printings, two answers |
| no coordinates | the OCR run again or a box fitted moves a line by a permille or two; the answer must stand |

- `held-…`: a refused line. `twin-…`: a `misplaced?` line. `held-unsure-…`: a page not checked.
- Answer only when the line IS held and the check is wrong (a box a little off that you judge right, show-through, a warped scan).
  Print left out on purpose: `left_out`. A part missing or cut short: extract or complete it.

## Catch-up: refresh kind `held` (checklist 10)

- Per page of an accepted unit that no `left_out` entry names: one item for the refused lines, one for the `misplaced?` lines
  (naming both units), one for a page not checked. Each line keyed; answered lines leave the list (`stays`).
- `harness.CATCH_UP["coverage_no_unheld_lines"] = ["held"]`.

## Measured (accepted units' pages, old bag-of-words against this)

| Book | Pages | Old unheld | Gate lines (pages) | Real / false | `misplaced?` | Text only |
|---|---|---|---|---|---|---|
| fao-crops-1949 | 83 of 83 | 0 | 15 (3) | 15 / 0 | 1 | 203 |
| iia-1938-39 | 68 of 68 | 10, all junk on left-out pages | 5 (4) | 2 / 3 | 0 | 181 |
| indisch-verslag-1940 | 80 of 358 | 86, all on left-out pages | 5 (3) | 0 / 5 | 1 | 256 |
| mulhall-dictionary-1899 | 80 of 175 | 2 (left out) | 0 | - | 22 | 50 |
| tabgencom-fr-1928-p1 | 80 of 240 | 11 | 0 (all pages left out) | - | 0 | 427 |

- Real gaps the old check hid: FAO pdf 68 and 99 notes typed as stubs ('NOTE: Area figures'), FAO pdf 73 French note 7 missing and
  the English rest typed in its French column, FAO pdf 99 and IIA pdf 398/399 titles cut short.
- False alarms left: a warped scan near the binding (IIA 372), figures the OCR read as one (IIA 402), a label box a line and a half
  off (Indisch 81), a header printed twice for a two-half table with one box (Indisch 157), a header box narrower than its line
  (Indisch 287). Each is a box to fix or a `left_out` line saying why.
- Mulhall 665/658 with t10/t08 left out: 5 and 4 lines not held (4 and 4 `elsewhere`); with them: none.

## Open

- Pages with no word boxes fall back on the rough layer; a text layer laid off the scan (Mulhall 1899, Indisch: placement off)
  gives false lines there.
- Show-through of the next leaf read by the OCR at 0.8+ would count as print.
