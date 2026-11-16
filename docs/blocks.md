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
- `pin.uncross`: the same words in two columns of a row (a bilingual table) each take the occurrence in their own column.
- A refresh starts with what needs no judgement, run by dig-a under the run's token (`runner.mechanical_plan`: OCR, layout, pins);
  `mechanical.log` in the run folder.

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
- The key is made of what the fact says (the lines and their words, the part), so a moved box does not ask again and other words do.
- `dig-a looked BOOK[/pN]` lists the answers; the unit's list and brief show them; `--withdraw` takes one back. Things dig-a requires cannot be answered this way.

## Viewer

- `/api/element` `paras`; a text is drawn as paragraphs and headings; the scan outlines blocks, a line only under the pointer.
- Page summary `blocks`: the parts tree lists a text's blocks by their first words.
- Parts on the scan: one quiet outline each, no name tag on the print, the part under the pointer named at the foot.

## Open

- Rows still unplaced: IIA 40%, Mulhall 1903 56%, Indisch 22% of text rows (OCR too far from the reading, or readings that describe
  the page instead of transcribing it).
- Prose pages read as blocks by the vision model is not yet a rule for runs.
