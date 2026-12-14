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
- The part of a placed unit's text no word at its place spells holds a line piece by its text inside its part's region, or on the line where the unit is placed, beside its box (no wider a gap than parts two texts, 2 line heights): a region from an earlier reading of a piece of a table (a crop) does not bound the rest of it (tabgencom-fr-1928-p1 pdf 71 imp r002: read from y 580-960, the row placed at y 226; 'le malt.' past its label's short box, run by the OCR into 'Qˡ mét.', was refused; held by text since). Measured on tabgencom-fr-1928-p1 (254 pages): that line only changes (53 -> 52). Widening the region to the part's boxes instead was tried and dropped: it also took pdf 311's misboxed head (R118) and two lines of pdf 120 off as held.
- A person answers a refused line in the viewer by its key (R123.2: `held`, the table holds it already; `not_table`, no part of the table): recorded in `looked.jsonl` under their name with `person` the answer; it stands while the line is the same (with `held_by` named, that is checked as an agent's).
- Spelling: substring, a glued footnote key, most letters in order; o/0 and l/i/1 one; ligatures written out (Œ = OE: Tableau
  pdf 159 '34.—ŒUFS' read 'OEUFS'); a misread figure never matches another figure by text only. Whether a figure is the
  printed value is the value checks' job, not coverage's (a rule matching short figures only as themselves added 75 refusals
  nobody could clear: '3.1S1' under a right 3.181).
- One character off, at its own place only (`coverage.one_off`): a word of 3+ characters in a table cell's or a header cell's
  own box is held by it when the unit's text has a word of the same length one character other (a figure only for a figure, any
  digit). Spelling takes a word under 4 characters only as itself, so tabgencom-fr-1928-p1 p81 '431 431' (cells 434 | 434) and
  p216 'au brat. au not.' (head 'au brut. au net.') were listed as print nobody holds. A cell's disagreement is the pin's (near,
  differs), listed by its OCR item: coverage does not list it again. The page's result says each such word (`one_off`: text, as,
  by, box). Not for a text row (its block covers print it does not hold: indisch-verslag-1940 p87 took 141 figures of the table
  under a paragraph), nor for a word of two characters (a two-digit figure is one digit off one in five others), nor for a word
  with no unit at its place (`elsewhere` and `nothing` as before), nor for a cell of more than 8 words (a note cell boxed over a
  whole page, indisch p87).

## What is reported

- Runs: words not held at their place, between held words of one printed line. A run counts when it has two real words (one of
  3+ letters or a 3+ digit figure). Figures printed apart on one row in cells the reading left empty come from the pin's reading
  (below). Joining the page's lone unheld figures of a row was tried and dropped: of 213 such lines it added on the library, the
  sampled ones were all figures the OCR misread where the row's cells hold them (tdc pdf 216 '21,020' at 24,926), the pin's to list.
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
  answered that line with a claim that stands (below). It prints how many stand answered and by whom, and how many are asked again.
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
- A refused line (`held-…`) is answered with one claim, never with words alone:

| Claim | Checked | Use |
|---|---|---|
| `--held-by PART/ROW[/COL]` (one unit per flag, repeated; an id with commas is one unit) | the named units together spell the line: in the order named, across their lines or down their columns; else every word of the line, each using up one word of the units (or two or three the OCR ran together), all within a stretch of 2 words per line word + 2; a word the OCR cut only as the start or end of one. Figures only as themselves. A whole part is refused | the line is held, its place is what is off (a skewed line, stacked one-digit cells '860 850 850' named row by row) |
| `--garbled-of PART/ROW[/COL]` | by place, never by spelling: the units stand on the line (a box within a line's height). A head cell with no box, or boxed off the line, is refused with the way to place it: box it where it is printed (`pin TABLE/header/COLS --box`, over every line it is printed on) | the OCR read the printed line as nonsense ('Yiald- Randamant' for 'Yield — Rendement', once 'Yield — Rendement' is boxed there) |
| `--not-print "what it is"` | recorded as that claim | show-through of the next leaf, a stain, an OCR invention |
| `--untold "what you tried and found"` | recorded as that claim; hand-in takes it and prints it | only after looking at the print and trying the claims above: the line then goes to a person, with the finding |

- A cell of a table's printed head is named `PART/header/COLS` (its columns joined by ','), as `pin` and `coverage --json` name it.
- `--held-by` is refused, and an answer recorded before lapses, when a named unit (of two real words at least) holds every word of
  its text where it is boxed and that box is off the line: the line is another printing of its words, which the record lacks
  (fao-crops-1955 pdf 116-139: 'Thousands — Milliers' printed over one column's head and again as a units line across the
  Oct.-Sept. columns; nine answers named the first printing for the second). Record it where it is printed (`dig-a header … --set`,
  then `pin TABLE/header/COLS --box`).
- The gate's refusal, the unit's list and `looked`'s refusals name the units standing on each line (`coverage.on_the_line`: a unit
  boxed where `--garbled-of` takes it, sharing some of the line's columns), how alike the line and their text are, and the `--garbled-of` that would name them: what to look at, not an answer
  (fao-crops-1955 c10, c12-13: agents tried `crops/h1`, `crops/head`, `crops/r000`; printed heads were answered `--not-print`).
- A head cell is not taken for a line of its table's head by place in the head alone, boxed or not (judge 20261209T001154-4b4a: an
  unboxed head cell stood on every head line, 'Número de orden' on anuario-es-1943 pdf 100's units line 'Qm. Ptas…'; a boxed one
  over its columns let units lines pass, tabgencom-fr-1928-p1 pdf 148, and the second printing 'Thousands — Milliers' pass as
  'Oct.-Sept.', fao-crops-1955 pdf 116). Its box says where it is printed; a line of the head it does not hold is recorded.

- A word of figures the OCR misread as pin knows it misreads them stands for the named unit's figure it prints (`coverage.misread_as`):
  O for 0 and l I | for 1 (`pin.fixdigits`), a part mark of the book read as nothing, a point or one more character ('334.370$893'
  read '334.3708893'), punctuation at the word's edges, and each '?' the unit holds standing for the one character read there
  (`numfmt.reads_parts(…, held=True)`). Every digit the figure states must be read as itself: Mappas pdf 2 '37.3868530' for
  Fructas' 37.336$539 stays refused, the cell may be the misread; a figure stating fewer digits than it holds ('?.??1') takes no
  word. An answer taken this way says which words it read so. This loosens the claim only, never what coverage itself holds.
  (A line with words in it was, and is, spelled loosely, its figures with it: the misreadings matter for lines of figures alone.)
- A refused line in `settle`'s leftovers carries its page, its key (`item`) and the `looked` command that answers it.
- A page a `left_out` entry names (read as the gate reads it: an entry's head pages only): its unheld lines are in the page's
  attention list for information, with the entry's words, not as waiting; `settle`'s leftovers and the viewer's count leave them
  out, as no list asks them. `looked BOOK/pN --item KEY` still takes any of their keys (`dig-a coverage BOOK/pN`), with the same
  checked claims, for an agent who finds a real line there (tabgencom-fr-1928-p1: 34 lines on 'the old OCR's garbles' pages
  counted as leftovers, and `looked` refused their keys, c272/c273).
- Refused: the line as the OCR has it and each named unit's text, with the choices: complete the unit (a correction with `--seen`),
  name the right units, `--garbled-of` the units standing there, or `--not-print`. A unit cut short is completed, never answered (Indisch pdf 280: footnote (1) recorded to
  '…tabellen 194A', its next line answered "held by footnote (1)": refused now).
- Counting and nearness, measured on the judge's cases: '358 358' not held by one '358', 'Tons Tons Tons' not by 'TONS IN 1887',
  'and 1939.' not by a long note ('and' inside 'Landbouwexportgewassen' is no word of it); '1939 panies' (an upright head read
  end first) held by its head cell. Counting alone was not enough for the note: nearness and whole-word pieces are what refuse it.
- `--not-print` answers are listed by their text at `harness done` and in the refresh brief, for the reviewer.
- The claim is checked again at every gate: units that stop spelling the line lose the answer. Answers recorded without a claim
  (before 2026-11-16 evening) are not honoured: listed again as "answered before without naming what holds it".
- `twin-…` (misplaced, not refused) and `held-unsure-…` (page not checked): `--seen`/`--because` as any item.
- A `twin` item where one claimant is a part read line by line and the other the page's blocks reading says what each holds and what
  retiring the line-faithful part would lose: rows as printed, hand boxes, printed forms no other part writes so, figures
  (`refresh.twin_record`, `witness.would_lose`; R78). Mulhall pdf 744/746/728 lost cL/cR ('produc- tion' joined, leaders dropped,
  ':-' for ':—', 44 hand boxes) to a retire the twin item invited.
- Print left out on purpose: `left_out`. A part missing or cut short: extract or complete it.

## One list of unheld lines, and who it waits on (2026-12-09)

- One definition: the page's refused lines less the answers that stand (`coverage.answered`). Hand-in refuses them, the refresh
  kind `held` lists them, and the viewer shows the same lines (page list, review list `unclaimed`, the pink lines on the scan:
  `coverage.asking`, `viewer._coverage`). A line hand-in takes is on no list.
- Who it waits on: an agent, until an agent answered it (hand-in, or the unit's refresh); a person only when an agent recorded
  `--untold` with what it tried, shown with that finding (`asked.of("line", untold=…)`).
- Retired: the pin's own list of lines with figures no cell holds (`check:unclaimed`). It was a second computation from the pin's
  words and grouping, and drifted: fao-crops-1955 pdf 20 (i036, '22 2 99.5 39.5 1 02 2') and pdf 46 ('232 2 =m 2821') were the
  French West Africa and Egypt rows' raised note keys and figure tops, which the coverage holds; one was raised by a book step's
  `check` after the unit was accepted, the other listed from a re-pin, and no agent was asked about either. `dig-a check` closes an
  open `check:unclaimed` doubt (hand-in names the command).
- The pin's own reading of such lines (its sidecar, second look at high dpi) is evidence the coverage takes: a strong line of it
  (two figures or more) is a line no part holds when at two of its figures' places the page's words hold nothing (no word, or a
  word held nowhere there), and no listed line has those words (`seen_by` names the table). Where the page's words are held there,
  the line is held (fao-crops-1955 pdf 20, 46). Regression: anuario-es-1908 pdf 14 y 487, the Vascongadas total ('10 197 67.145
  900 12.600 11.097 79.745') printed under Guipúzcoa and in no row: the page's text layer has '79.745' alone, a run the coverage
  does not count. A line the coverage took for a `misplaced?` twin does not hide it: anuario-es-1932 pdf 117 (Valladolid) and
  anuario-es-1943 pdf 269 (Ciudad Real) are rows no part has, whose words units placed elsewhere spell. A line an agent settled as
  a `check:unclaimed` doubt stays settled.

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
