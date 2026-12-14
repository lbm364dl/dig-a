# Blocks of a text: paragraphs, headings and the rest (R72)

A text element read one row per printed line is shown and handled as the blocks a reader sees. Derived, never stored; no per-book rule.

## Where a block comes from (in this order)

| How | From | Role |
|---|---|---|
| reading | the reading's own blocks (`read --blocks`) | as read |
| layout | consecutive rows placed in one layout region (`dig-a layout`) | by the region's label (below) |
| type | no region holds the row: first-line indent, a short line above, a centred line, a gap wider than the leading | paragraph; a lone centred line is a heading |
| row | the row has no place on the scan | paragraph, alone |

Layout labels: header → running-head, number → page-number, footer → running-foot, paragraph_title / doc_title / figure_title → heading,
footnote → footnote, display_formula → display, aside_text → aside, anything else → paragraph (the label is kept on the block).

## Placing rows on the scan (lines.py), what changed with R72

| Rule | Seen on |
|---|---|
| rows the walk loses are looked for among the printed lines no row took, by what they spell (≥ 0.8, clearly best, or the only place between their neighbours) | Mulhall two-column prose |
| a printed line is cut where the layout changes block | Mulhall: text beside a table |
| each OCR engine's reading of a line is a candidate of its own; the same place read twice is one place | '18g6 1896' |
| a word that spells the end of one row and the start of the next is cut there | Crockett pdf 69: 'Angles.—Let' |
| a paragraph does not take the lettering of a figure beside it (figure box from its record, else its reading's box) | Crockett pdf 69 |

Measured, 25 text elements a book, rows placed before → after: Mulhall 86 → 217 of 360, IIA 152 → 194 of 341, FAO 173 → 190 of 199,
Indisch 93 → 103 of 181, Tableau 63 → 66 of 76. Layout and typography agree on 9 block boundaries in 10 (not a check against the print).

## Checks and refresh

- `pin.outside_table` (R66): a table's box, cell or header cell, standing in a block of running text or in another table of the page as
  the layout sees it, more than three lines from the table's own region, is suspect. 8 of 300 sampled tables.
- `pin.uncross`: the same words in two columns of a row (a bilingual table) each take the occurrence in their own column; two cells of words alike but not the same (a name and its translation: 'Jordan' 'Jordanie', 'Uganda' 'Ouganda', 'Cyrenaica' 'Cyrénaïque') too, only where their boxes stand crossed against the column medians ([pin-notes.md](pin-notes.md)).
- A refresh starts with what needs no judgement, run by dig-a under the run's token (`runner.mechanical_plan`: OCR, layout, pins);
  `mechanical.log` in the run folder.

## At hand-in

| Case | Hand-in | Why |
|---|---|---|
| a page with parts and no build read (no blocks reading of the whole page, not said blank) | refused: `read SLUG/pN --as text --blocks`, or `reread SLUG/pN/text --blocks --adopt "…"` where pN/text stands (a rough layer, a text read line by line) | the page's reading order and nesting are known from nothing else; the viewer shows the parts in no order |
| a page whose one part is a text read whole, line by line (a title or section page) | built | its order is its lines and it nests nothing: a build would restate it; the viewer draws one part as it is |
| a table the page prints that no part holds | listed (`build`) | the reading may be wrong that it is a table; `--no-tables` keeps its rows as text, which coverage counts as held |
| a build that is one flat run | listed (`build`); `read` says it | a plain page is one run: nothing is wrong to refuse, and saying so is a statement no tool checks |
| a part printed in several places | answerable (`looked`) | one thing printed around another is right as built |
| lines no block names, blocks on one print, a part read otherwise, a line set apart | answerable (`looked`) | facts with a question: the page may be right |
| parts the build leaves out, text read before the print's dashes | listed (`build`) | the build is there; the order of the rest is the agent's to place, or an old prompt's |

Units accepted before: `harness.CATCH_UP["build"]`, the `build` kind; a recheck does not fail them (`harness.build_bound`).

## A table the reading sees that no part holds

- When a blocks reading of a page becomes its base (`read --blocks` on a page with no text yet, `reread --blocks --adopt`, `adopt`),
  each table block it gives that no recorded part holds is read as a table (`blocks.make_tables`) and becomes a part named like the
  page's other tables (`t01`, `t02` …); the block then says it is that part.
- Cost: one more model call per such table (the ordinary table reading, on the place the reading gave, a little padded).
- The new table is a first reading like any other: check it, name it, give it its header.
- Not wanted (you extract it yourself, or the reading is wrong about it being a table): `--no-tables`. The block keeps its rows as
  text and the unit's list names it (`build`: a table the page prints that no part holds).
- A block with no place, or a reading that fails: nothing is made, the rows stay, and it is said.

## Items that ask (`dig-a looked`)

- Some list items are a fact with a question, not a fault: a row that says what the header says, lines the layout sees inside a
  table, a line end joined with a space, a part printed in two places.
- The page may be right as it is. Then: `dig-a looked WHERE --item KEY --seen "…" --because "…"` (the item's fix line gives both).
- The answer is kept in the book (`looked.jsonl`); the item is left off while the fact is the same and asked again when it changes.
- A mark led to a note by the tool's guess is not answered this way: its answer is where the notes are (`dig-a refs … --add`).
- A row that says what the header says (`head-row`) states where it is printed: on the head's lowest line (or right under where that
  line was guessed, its words taken by the row), or below the head. The answer "the print repeats the line" is a claim, checked
  like a lost line's: refused for a row that stands on the head, and an answer given before is asked again (R78; IIA pdf 388-391:
  r001 'HÉMISPHÈRE NORD 1928-1932 …' answered as repeated, printed on the head). Measured: 37 such rows in the library; 9 of 18 IIA
  rows stand on the head (pdf 384-391, 406: the head's year line typed again as r001, with the stub's head 'PAYS' or the hemisphere
  as its label; p388, p390, p406 looked at on the scan), none of the 12 Tableau unit lines with boxes (all 140-800‰ below the head);
  16 have no boxes to say (no fact, the answer stands as before).
- The key is made of what the fact says (the lines and their words, the part), so a moved box does not ask again and other words do.
- `dig-a looked BOOK[/pN]` lists the answers; the unit's list and brief show them; `--withdraw` takes one back. Things dig-a requires cannot be answered this way.

## The build against what the parts hold (R78)

From the review of the 40-unit trial (2026-11-16): the vision model's boxes, roles and paragraphs were checked by nothing.

| Fact | How dig-a knows | Unit's list |
|---|---|---|
| a block that is a part stands where the part is | the part's own cells (pin) or lines (lines.py), not the reading's box (`paras.blocks`: `box_how` "part", `box_read`) | none: the place is taken |
| two blocks stand on one printing | the share of the smaller one's print the other stands on > 50% (`blocks.place_faults`); two blocks of one part not compared; a heading run in on its paragraph's first line (the next block, starting where the heading's last line ends, the two not on one print line by line) not listed (Crockett pdf 69, 188: 3 of 8 pairs; judge 20261116T235523) | `build`, answerable (`block-place`) |
| a line the print sets apart inside a paragraph block | a line centred in the block's measure, under 70% of it, in from the left by 8%, in a block of 3+ lines with one of full measure (`paras.lines_set_apart`) | `build`, answerable (`set-apart`) |

- Seen: IIA pdf 396 t105 boxed [94,87,420,958] (x and y swapped; its cells at [88,86,959,417]); Mulhall pdf 744 t02's head traced
  onto t01, lead-in lines inside t04; Mulhall pdf 716 INDIA, CAPE COLONY, ALGERIA, JAMAICA, CURIOSITIES, CURRENTS, CUSTOMS inside
  paragraph blocks.
- Measured (whole-page builds, 2026-11-17): pages with a pair on one printing: FAO 1 of 19, IIA 5 of 37, Indisch 4 of 30, Mulhall 16
  of 50, Tableau 11 of 29, Crockett 2 of 4; 16 pages looked at on the scan, 15 real (a table's head traced onto the table above, a
  footnote or head line boxed over the page, a line boxed across both columns, a table's cells in the other half), 1 unsure (FAO
  pdf 42: the crops hull reaches the notes through guessed grid slots). Lines set apart: 11 on 3 Mulhall pages, all headings or
  displayed lines; none elsewhere. A first rule (any line, notes included) gave 13 false alarms on notes printed several to a
  line and two-line centred titles; the block's measure ignores one line placed far off (Mulhall pdf 648).
- A block that is no part is also held line by line against the parts: a placed line standing on a part's print (most of it inside,
  or running into it on its printed line by a tenth of its width) makes the pair a fact, whatever the hulls share (rerun of
  II-p744: 'Debt amounts to 8 millions …' placed from x 361 into t01; 'Public debt …' with a first line of t06's words). Measured:
  7 such lines on Mulhall (5 pages no pair named before), none in the other books; 4 new pages looked at on the scan (pdf 26, 647,
  657, 663): all real (a line run across into the other column's table, a fragment on a table's row or head).
- Not kept: deriving a block's box from its lines is already how it is drawn (the line placer's boxes); the faults are the lines'
  own places, so the fact is said of the line.
- Not kept: a fact for a block whose reading box disagrees with its part's place (66 on Mulhall's 50 pages, mostly running heads
  boxed a line off by the reading): once the place is the part's, the reading's box says nothing the agent can act on.
- What a refresh makes is new work: `harness done --refresh` holds every element made since the claim to today's hand-in (part of an
  item, placed, boxes looked at). After a blocks reading becomes the base, `read`/`adopt` print what the page's build now asks.
- The record of the print is the parts: a part read line by line keeps the printed lines, their words as printed and their boxes; the
  blocks reading is the model's paragraphs. The build names a part's lines (`block --part cL/r001-r004`); `retire --dry-run` says
  what would go with a part.
- A block's text is derived, the lines are the record (R81). A paragraph block is its printed lines joined: a word broken at a line's
  end joined (the break's hyphen dropped, a word's own hyphen kept), as `paras.join` joins a part's lines. Where each line ends and
  which hyphens are breaks is held by a part read line by line (`TEXT`: one string per line, the break's hyphen kept) where there is
  one, else only by the scan and its OCR lines (`lines.view` places them; the item that asks about a line end joined with a space
  reads them). Every other character of a block is the print's own: ':—' stays ':—', leader dots stay ([readers](readers.md)).
- A reading's lines of a part stand only where the model was shown them (R104): `read` lists the lines of a part of a few lines of
  text (`lines_named`: text-like, 2-14 lines; the head, the notes), and an agent's hint may name lines (`r001-r009`); what it was
  shown is kept with the reading (`method.lines_named`). A run it gives for a table of figures ('imp/r001-r056' for a table of 72
  lines, tabgencom pdf 62) is its guess at the count, not the record: the block is the part whole. A part the reading names whole
  in several blocks (a table's column heads in one group, its body in another) stands once, in the groups they all stand in.
  Readings made before are read the same way (`build_said`: the part as it stood when the reading was made, and its hint), so no
  stored build is rewritten. An agent's `block --part X/ROWS` stands as said. Measured 2026-11-19 over 1029 builds: guessed lines on
  122 parts (tabgencom 77, mappas 15, IIA 14, Mulhall 14) down to 3; lines of a part no block names while others are named one by
  one, 438 on 106 parts down to 156 on 77, none of them typed after the build said its word. Those 156 are listed in the unit's
  list (`build`, answerable `unplaced-lines`, `blocks.unplaced_lines`; checklist 18), each with the block to give them to.
- A block the build names as lines of a part (`part_rows`) is shown with those lines joined (`paras.part_text`; a reading that kept
  the lines apart, a list with leaders, keeps them apart), when the two spell the same words (letters and digits, a letter or two
  apart: `paras.same_words`); the reading's own words stay beside as `text_read`. Lines typed with a key ('title_en | …') and a
  block that is only ▦ keep what the reading gave. Measured 2026-11-17 over the library: 187 blocks (Mulhall 185, IIA 2), 140 of
  them a reading's ':-' now the part's ':—'; where the part is the poorer copy it now shows (Mulhall pdf 648 'thus :' ×2, 751 ':'
  for ':—'; pdf 763 'beetsugar', a line-end join): the part is the record, so that is what a unit corrects.
- Where the block and its part's lines read otherwise in letters or figures (not only dashes, spacing, line ends), two readings
  disagree: the unit's list says so (`build`, answerable `part-differs`, `paras.part_disagrees`) with both texts where they differ,
  and the print decides (a correction of the part with --seen, or an answer that says what is printed). Measured: 4 (Mulhall pdf 665
  '£1,900,000' / part '£1,990,000', 655 'exportation' / 'exporttation', 666 'negroes' / 'negros'; IIA pdf 358 '(fn)' / '(fin)').
- A reading that kept a block's lines apart (any line break in it) shows the part's lines apart too.

## Viewer

- `/api/element` `paras`; a text is drawn as paragraphs and headings; the scan outlines blocks, a line only under the pointer.
- Page summary `blocks`: the parts tree lists a text's blocks by their first words.
- Parts on the scan: one quiet outline each, no name tag on the print, the part under the pointer named at the foot.

## Open

- Rows still unplaced: IIA 40%, Mulhall 1903 56%, Indisch 22% of text rows (OCR too far from the reading, or readings that describe
  the page instead of transcribing it).
- Prose pages read as blocks by the vision model is not yet a rule for runs.
