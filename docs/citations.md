# Citations and resettling (R52, R36)

An explanation says what on the print it rests on, so the viewer can show it and point at it.

## Targets (`--cites`, repeatable)

| target | cites |
|---|---|
| `fn:1` | the footnote marked (1) where the table's marks lead (below): where its notes are recorded to be, its item's notes, this page, the next, the one before |
| `fn:1@p50` | the footnote (1) on page 50 |
| `fn:p47/footnotes/r006` | a footnote line by its element row |
| `head:"Tot. (1)"` | a header cell of this table by its printed text |
| `head:COLUMN` | the header cell over that column (with no header recorded: the column) |
| `head:"Total"@p49/t8b` | a header cell of another table |
| `r019/col`, `r019` | a cell or row of this table |
| `t8b`, `p49/t8b/r020/col`, `slug/p49/t8b` | another element, cell or row |
| `p109`, `slug/p109` | a whole page, extracted or not (the same figure printed on a page nobody has read yet: Mappas c002); what it shows there is said in the text. Cite an element of the page when there is one |

- A place not read yet that would settle an open doubt is not cited but waited on: `--waits-on pN[/PART][:what]` ([review](review.md), R110); the doubt comes back when it is read.
- Taken by `note`, `confirm`, `decide`, `reasons`, `flag`, `hold`; later by `dig-a cite REF --issue iNNN | --note-n N --cites …`.
- A target that does not exist is refused, with what exists.
- Stored on the event: `cites: [{kind, ref, row, col, mark, cols, levels, page, text}]`.

## Settling again

- `dig-a confirm REF --issue iNNN --resettle --outcome "not an error" --why false-alarm --evidence footnote --cites fn:1 --seen "…" --note "why it changed"`.
- A `resettle` event: the doubt's outcome and the codes given become the latest; every settlement stays in `settlements`.
- Refused on an open doubt (settle it) and on one closed by a change (`corrected`, `superseded`): raise a new doubt.

## Viewer JSON (`/api/element`)

- `settled`, `doubts`, `misprints` items: `cites` [{kind, ref, row, col, mark, page, cols, levels, text, label, box}], resolved now; `settlements` [{n, event, outcome, by, at, note, seen, why, evidence, before, cites}] and `resettled: true` when settled more than once.
- `notes`, `rownotes` items: `cites`.
- `footnotes` {"row|col": [{mark, text, ref, row, page, box} | {mark, missing}]}: marks in cells.
- `header_footnotes` [{cols, levels, text, marks: [{mark, text, ref, row, page, box} | {mark, missing}]}]: marks in header cells ('Tot. (1)').
- `box`: permille of the page, as the pinned cells of `/api/cells`; null when the target is not pinned.
- `/api/timeline` steps: `resettle` ("settled again: misprint kept → not an error") and `cite`, with `cites` and `before`.

## Backfill and coverage

- `dig-a cite BOOK --backfill`: explanations that name a footnote ('footnote 1', 'Tot. (1)', 'footnote key (4)') are linked to it where the page's footnotes have that mark (`cite` events, source `backfill-cites-v1`). A page with footnotes of its own is never linked to a neighbour's; 'no footnote (2)' is skipped.
- `dig-a cite BOOK --marks`: footnote marks of tables (cells, header cells) linked to a footnote (and how: recorded, item, near), said to have none, and the unlinked.
- `dig-a cite BOOK --uncited`: settlements and notes naming a footnote, a quoted heading or another table with no citation; the refresh checklist lists them (`cites`).

## Printed references across the book (R69)

A printed reference is anything on the page that points elsewhere in the book: a footnote mark, "See notes at end of table", "(continued)", "see Table 12", "voir page 45", "cf. Art. 62", "Eq. (3)", "Fig. 41", a units or abbreviations key printed once for a section, a symbol explained in a legend. Each has a target, recorded once so nobody looks again (`src/diga/printrefs.py`).

Where they come from (no new text detectors):

| source | what |
|---|---|
| mark | footnote marks of tables as the reading recorded them (`cite.table_marks`): keys set aside beside figures, '(1)' alone in a heading line, '6) 5.4', 'Kenya 13)', a key after a word inside a table's label followed only by marks, punctuation, a closing bracket or a remark in brackets ('AUTRICHE 2) *' gives 2 and *, 'Bulgarie 2).', 'Kenya 6))', 'AGAVES 5) (concluded)'; not 'Zone 2) north', not in a page's head: `viewer.label_key`, 2026-11-19: 29 IIA notes, FAO-1952 p102 note 5 and Indisch p208 note 2 reached that no mark reached before), marks in recorded header cells ('Tot. (1)'); R103: any key the table's notes print, in its printed form, in labels, cells, header cells and the page's head (below, *Marks in the notes' own keys*). Marks in running text of text elements: `cite.marks_in_text` (a key the page or a neighbour prints a note for); others: record them by hand. |
| text | the R56 references of text elements read as blocks (`blocks.references`: Eq. (3), a bare (4) that is an equation's number, Fig. 41, Art. 62) |
| recorded | what the agent records while reading the page: `dig-a refs REF[/ROW[/COL]] --add --kind KIND --printed "…"` and a target |

Targets: an **element** of the book (or a line of it; extracted, or to be extracted: `--to pN/ELEMENT[/ROW]`), a **place** not extracted (`--place pN [--box …] --why "…"`: a link is enough), **external** (`--external "the work"`: another work, never chased), **none** (`--none not-printed|not-a-mark|not-found --looked "what was looked at" --why "…"`). A recorded reference overrides what dig-a found for the same line and words.

- **Extract or link.** The target is extracted, as an ordinary element on its own page (typed from the print, boxed, named, part of the item it belongs to), when the unit's pages cannot be read right without it: the notes on its figures, a key that defines its symbols, the header or units a continuation shares, an equation its text uses. Otherwise a link to the page is enough. The agent says which and why in one line (`--why`). Never the pages around it. A note is always extracted or said to be none (`--place` is refused for `--kind note`).
- **A table's notes.** `dig-a refs SLUG/pN/TABLE --add --kind note --to pM/footnotes` says where all its marks lead (`--mark M` for one mark, REF/ROW/COL for one cell; the most specific record wins). A mark then resolves: the recorded place, else the notes of its item (the parts of the same item that are footnotes by id or role, and note places recorded on its other parts: a table that goes on over pages shares its notes, said once on any part or by making the notes part of the item), else this page, the next, the one before. `cite.resolve_mark`; `fn:1` citations use the same.
- **Work outside the unit's pages.** Recording the reference first (`--to pM/ELEMENT`) is what lets a unit run make and work that element although pdf M is not the unit's (the run gate allows exactly the elements its references name; nothing else on that page). At hand-in the unit is held to those elements as to its own (open doubts, name, placement, part of an item) when it made them while it held the unit. The unit that owns pdf M later finds them in its brief ("elements that references printed elsewhere point at: keep them, do not make them again"); they count for its page (it holds an element, its lines are held) and are checked as any element of its pages.
- **Hand-in** (`harness.refs_bound`, new work always; the `done` event says `refs`): every reference on the unit's pages has a target; a recorded element target exists; a mark leading nowhere is refused with where notes usually are and how to link them. Units accepted before are not failed: the refresh kind `refs` (checklist 7) lists theirs.
- **A key prints all of its marks.** A key set aside beside a figure, a notes element's key cell and the `[key]` of `show/import --lines` are read by one parser (`marks.tokens`): '3) *' is the marks 3 and * (two notes), '6,7)' 6 and 7, '12) 13)' 12 and 13, 'b *)' b and *, '⁵' 5; '**' and '††' are marks of their own (not '*' twice); the same mark printed twice ('† †') leads to its note once. A key with a word in it ('NOTE') is no mark. Before, '14) *' gave no mark at all (fao-crops-1952: 161 keys, iia-1938-39: 15; 161 more cells now reach their note in fao-crops-1952). A '(11)' among the figures of a data line is still a figure.
- **Marks in the notes' own keys (R103).** The notes a table can lead to (where its notes are recorded to be, its item's notes, this page, the next, the one before: `cite.note_keys`; a mark recorded with `refs … --add --kind note --mark M` too) say which letters and symbols are marks; no list of marks is fixed. `marks.printed` finds them in every printed form: 'a)', '(a)', '* )', '§)', a symbol bare, several on one label ('États-Unis ** a)'), a label that is only a mark ('b)'), a key before a figure ('a) 1.234'); in labels and cells at the end (then only punctuation, leader dots, closing brackets or a remark in brackets) or before the words when a symbol is among them, as a stub printed on the right of the table sets them ('**) Chine', '**a) United States'; 'a) Canada' alone there is not read: a letter before a word is an item of a list elsewhere, e.g. Indisch 'a) permanently …'), in a page's head held as a table, a header cell and running text wherever they stand before the end, punctuation or a dash ('SUPERFICIE *), PRODUCTION'). Not a mark: a key the notes do not print ('Canada c)' with no note c), a letter or number glued to a word or a figure ('person(s)', '12a)'), a letter followed by a word ('a) le blé': an item of a list), a 'k)' closing a bracket opened before it ('(Annam a)'), a number with no word before it, a symbol set apart in the middle of words ('Area * production'), symbols with nothing before them ('* * *'). Rows of role note or units and notes elements are not read for marks. A note may be keyed by a run of one symbol ('**) Données…' is the note **). Letter-keyed notes count among the notes no mark reaches. Measured over the library on 2026-11-19 (run 20261119T101514-tool-577a): 1161 marks linked that were not (IIA 1114, Indisch 37, FAO 1949 6, FAO 1952 2, Mulhall 1, Tabgencom 1), none lost or led elsewhere; notes no mark reaches 1138 to 816.
- **A key held twice.** A cell whose text ends in a key in `show --lines` notation that holds every mark of the key set aside beside it ('269[4) *]' with the key '4) *') holds its key twice: an import that read one mark only left it in the text. Named at hand-in (`printrefs.key_in_text`, with the `dig-a fix` that makes the cell the figure) and as a `refs` item of the refresh (checklist 16). dig-a's own notation for a printed bracket ('95[(39)]', '66[±]': no key set aside) is not named.
- **Notes no mark reaches.** The other way round: a line of a notes element keyed by a number, a symbol or a letter that no mark of a table, a header or a text leads to (`cite.unreached_notes`; a mark that leads to the first of its item's notes reaches the item's other notes with that mark too). A question, not a fault: listed by `dig-a refs SLUG[/pN] --unexplained`, never a refusal. A note linked by hand is reached: a note link recorded to a line reaches that line, one recorded to a notes element with a mark reaches the note with that mark there (a link with neither says where the marks are, not which note). A key closed by a bracket after a word in running text ('FIGS 1)', 'VIGNOBLE) 1).'), at a line's end or before punctuation or a dash, is a mark like '(1)' where the page or a neighbour prints a note 1 (not '(a)' items, not a figure in brackets, not a bracket that closes one opened before it). A line of a notes element is not a note when it opens with a decimal figure ('15.9 Jamaica', a factor listed among the notes) or is a row of a table printed among the notes (a block of the notes read as a table); a note typed with its key in a cell of its own ('(1) | Incl. …') still is.
- **Read-only listing:** `dig-a refs SLUG/pN`, `dig-a refs SLUG --unit UNIT [--open]` (the unit's pages and the elements it made outside them), `dig-a refs SLUG [--list]` (counts by kind and status).
- **Viewer:** a mark's tip gives the note's text and "printed on pdf N" (a click goes there), what is recorded when it has none ("the book prints no note for it", what was looked at), else "not found yet" and why; recorded references (`xrefs` in `/api/element`) are links in the cell or line where their words are printed, with their target in the tip.
