# Faithful first, tidy later

Two stages, never mixed.

| stage | where | what it holds | who resolves ambiguity |
|---|---|---|---|
| 1. faithful extraction | dig-a (this repo) | the table as printed: cells, printed header, row roles, spans | nobody: the print's ambiguity is kept |
| 2. tidy derived tables | a later, separate step | clean, reusable tables for analysis | that step, with its own provenance, citing the `_ref` of every cell it used |

## Stage 1: what dig-a records

- **Grid**: rows x column ids. Checks, pins and exports read it. Column ids are the leaves of the printed header.
- **Header**: the printed column head as cells. Each cell has its text as printed (units too: `Quint¹ métr.`, `mille fr.`), the leaf columns it stands over and the header lines it fills. ` / ` marks a line break inside a cell.
- **Row roles**: `section`, `item`, `data`, `subtotal`, `total`, `carried`, `note`, `units`, `head`, plus `wide` when the label spans the width. Recorded roles are used. Where none is recorded, checks infer one.
  - `head`: a line of the body that prints column heads for the lines below it, such as a block's own periods (`HÉMISPHÈRE SUD | 1928-29/1932-33 | 1933-34 …` under a table headed `1928-1932 | 1933 …`). It stays where it is printed and is no data line: sums, the shape checks, check:pin's figure comparison and repeat marks leave it out. The export leaves it out of the CSV's records and gives each line under it, down to the next head line or the table's end, its `_ref` as `_head` and its texts as `_heads` (`faithful` has `head_rows`, and `head` on each row under one). A line of heads directly under the table's head, as the first line of the body, is the header's own lowest level: record it in the header and drop the row (column heads are recorded once). The refresh list raises a body line with no role whose cells, all but at most one of at least 3, are periods (a year, `1928-29/1932-33`, `1928-1932`) running in order as heads do, or the header's own leaf texts; a line of figures that only look like years (1.754 stored as 1754; they jump about: `1673 | 1768 | 2006 | 1675`) is not raised, and one raised all the same is answered with `dig-a looked`.
  - `carried`: the line that brings amounts forward from the page or column before (`Transporte`, `Report`, `Brought forward`). It adds into what follows (the open block, the page total) and is never the total of lines on this page. Not `subtotal`: a subtotal closes a block.
  - Recorded totals are what the sums of tall lists are read from (docs/numbers.md, "Sums from recorded totals"): record `subtotal` on each block's total line and `total` on the page or grand total.
- **Spans**: one printed value across several columns, such as a figure centred across `au brut` and `au net`, or a merged cell. It is held once, in one grid cell (the anchor). It lists the columns it covers and its alignment. It is never copied into each column and never assigned to one.
- **Spans down rows**: one printed value for several lines, such as a figure behind a brace or set between two lines (Mulhall, Indisch). It is held once, on its first line; the cells below it stay blank and are covered by it. A span can go across columns and down rows at once.

## Figures come from the readers (R111)

- The order of evidence for a figure: (1) a reader on the whole table; (2) where a figure is in doubt or the readers disagree, the readers again on a crop of the cell (`dig-a crossread`, R108); (3) the agent's own eye only where they still disagree, and then with what it saw (`--seen`).
- Typing a whole table by eye is no method for figures. `import` refuses a figure printed on the same line of nothing the readers read (the table's content and readings, the other parts of its page, parts named with `--from`, their printed heads), unless the file says what is printed in that cell (`// @COL seen: …`) or `--no-reader "why"` says why no reader can read the table (handwriting, a drawing, a layout every reader fails on after the crops were tried).
- The structure is the agent's to rebuild, with dig-a's tools as helpers: a slid line moved, a merged cell split, a heading restored, a missed line's place. That passes: its figures are the readers'. A line the readers missed gets its figures from a reader on that line's crop first.
- A typed figure that differs from every vision model reading of its cell (lines paired by the figures they share, not by labels) is a correction of the model's reading: it says what is printed (a check with `seen`), else carries a doubt `check:typed` until it does. Seen on tabgencom pdf 62 (Embarcations, valeurs): the vision model and both OCR engines read 1.731, the typed table has 1.734 with one note for the whole table.
- Typed figures from before (R64): `dig-a typed SLUG --crossread` and the refresh kind `typed` (docs/commands.md).

## Not done at stage 1

- Moving a centred figure to `brut` (or to `net`).
- Typing `Total` on a total line that prints no word: record the role `total` instead.
- Flattening a header into ids such as `cg_brut` and dropping the header text.
- Splitting a merged cell into the columns it covers.

## How

- Typing: `import --lines` (a label too takes `{down=N}`; `--brackets value` keeps a printed bracketed count `95[(39)]` in its cell), with `^1 TEXT = a..b` header lines, `# heading`, `#{item} heading`, `{total} …`, `50{span=2,centre}` and `7{down=2}` (printed once for this line and the next; the line below writes `_` there; `{span=2,down=3}` both ways). See `src/diga/structure.py`. `show --lines` prints the same form back.
- Commands: `structure REF [--propose | --apply FILE --seen …]`, `role REF/row --as total [--wide] [--through rN]`, `span REF/row/col --to col [--down rN] --align centre --seen …`, `header REF --set "^1 … = a..b"`. A structure file says `span r007 total through r009` for a span down rows.
- Checks: a span is tried in each column it covers. `check` says which reading closes (`counted in cg_net` or `not counted`). A failure that one reading closes raises no doubt. A span down rows counts once down the rows; across a line it is compared with the lines it covers together (the other columns summed over them), never line by line.
- Export: `.folio.json` holds `faithful` (header cells and tree, roles, spans, each row's printed cells). The CSV is **derived (tidy)**. With a structure it gains `_role` and `_spans` marker columns. A spanned value appears once, in its anchor column, and is marked as spanning.

## Existing elements

- Nothing is migrated in bulk.
- `dig-a structure REF --propose` drafts a structure. Review it against the page, edit it, then apply it.
  - Header: the recorded header of the nearest table with the same columns (a continuation page, the other half); one of the same printed table (the map item it is part of, else the table number in its page's head) comes before a nearer one of another table, and another table's head is said with a WARNING (iia-1938-39 c027: Table 114 got Table 113's head, both c01..c10; measured on 8 books: IIA 29 donors right that were wrong, 1 worse, no other book worse; refusing another table's head outright lost a right head 3 times in 4) (each cell the words printed above this table's first row do not spell is marked CHECK; a WARNING and the head read from the print when they disagree overall: project step 14), else the head read from the page's words above the first row (lines, cells over the columns their words cover, a group heading over the columns the line below names), else the column ids.
  - Roles: headings with no figures (`item` when numbered, also after a key: `(1) 038 —`), and lines the arithmetic shows to be the sum of others: `total`, or `subtotal` when a later total adds them (a total with no printed label too).
  - Spans: only a pinned figure centred on a printed vertical rule, never across a rule that parts two groups of the head. Figures centred where no rule is printed are not proposed: add them.
  - Measured on the 65 showcase tables (French 226-231, Mulhall 748-752 and 22, Indisch 118-121, FAO 21-24) against the structure recorded by hand: header cells right 245 → 648 of 732 (wrong 392 → 87); leaf heads right 54 → 370 of 528; roles right 298 → 333 of 347 (wrong 33 → 6); spans 135 right and 15 wrong → 68 right and 0 wrong. From the print alone (no table with the same columns): header cells 351 right, 402 wrong.

## Running text is not a cell (R81)

- The rules that make a cell a value (thousands without the gap, a dash for nothing written "-") are for a table's cells only.
- Running text (headings, paragraphs, notes, captions, labels) is written with the print's own characters: — – - as printed, leader
  dots, figures spaced as printed, the print's quotation marks ([readers](readers.md)).
- A paragraph block joins its lines; the printed lines are held line by line where they matter ([blocks](blocks.md)).

## Pictures are not text

What is printed as a picture stays a picture: a drawing or diagram (a figure element with its box, caption, lettering and what it shows), a cell that holds a drawn form (`▣`, its box the cell's), or a picture inside a line of text (`▣` where it stands, its own box in the cell's `figures`, in order). A drawn or ancient form of a character, a seal, a symbol, a mark no character of the type writes faithfully: never a look-alike character, never a description in its place.

- Readings are told so (readers.RULES, the blocks prompt); a blocks reading boxes each picture inside a text (`pictures`), and `dig-a pin REF --from-reading` records those boxes.
- An agent records them with `dig-a pin REF --from-file FILE`, an entry `{"row", "col", "figures": [[x0, y0, x1, y1], …]}`.
- `[done] placed = true` refuses a cell whose text holds a ▣ with no box; the viewer shows each ▣ as the picture cut from the scan.

- Each picture has a stable id in the book's picture register (R62, `library/sources/<slug>/pictures.jsonl`): its box, the hash of its crop, what it shows, what it corresponds to (`f1/r004`: form 4 of the entry's diagram; a character; another picture's id). An id is never reused, and it stays with its picture when the text is edited (it is found by the characters around it). `dig-a pictures BOOK --check` lists a ▣ with no id, an id that lost its place, a crop whose pixels changed (`--hashes`).

## A restored cell holds the number (R92)

- A cell whose print does not show a character is stored as the print shows it, with `?` for each character not shown (`14.081$26?`).
- When other print settles it and dig-a has checked the claim (`decide --settled-by`, docs/review.md), the cell's **value** is the restored number: in the table the viewer shows, in the counts of held cells, in the export (the CSV holds the number; `.status.csv` says "restored from evidence", what the print shows and what it rests on). The stored text stays as the print shows it; that is the trace (`element.with_restored(st, el)`: `rows` with the values, `printed` with what the print shows).
- It holds only while the claims still hold against the cells as they are now (`settles.restored`); a restoration gone stale shows its `?` again.
- A suggestion nobody checked is not a value: the cell is exported as printed and the status says what was suggested.
- **Not yet in the sums.** `checks.table_sums` still reads such a cell as unread (`as_printed=True`). With the restored values the mined relations change and displace recorded totals and blocks, which raised false failures on Mappas pdf 42, 51, 57 and 101. Recorded roles must come before mined relations first.
- `?` remains the value only where nothing settles it (no evidence; at most a suggestion nobody checked).

## Repeat marks: "the same as above" (R94)

- A cell that prints a mark for "the same as above" (`»`, `"`, `„`, `do.`, `id.`, `idem`, `ditto`) is typed as the mark it prints. It is not replaced by the value, and not typed as a look-alike of another mark.
- dig-a knows what it stands for (`src/diga/repeats.py`): the value of the nearest cell above in the same column that holds something other than a repeat mark. Blank cells between do not break the run. The viewer shows the value faint beside the mark; the tidy CSV of an export holds the value and `.status.csv` says "repeat mark '»' in the print: the value of rNNN"; the faithful record keeps the mark.
- A mark with nothing above it in its table (the first line of a page that continues another) is not guessed: it stays as printed and says so.
- **dig-a's reading is a default; whoever looks at the page has the last word.** `dig-a repeat REF` lists every mark of a table and how it is read. Where a mark is not a repeat mark (`"` for inches or seconds, a sign the table uses for something else), or stands for another value than dig-a takes, say so with what the print shows: `dig-a repeat REF/ROW/COL --not --seen "…"` (one cell), `dig-a repeat REF --col COL --not --seen "…"` (a column), `dig-a repeat REF --not --seen "…"` (the table), `dig-a repeat REF/ROW/COL --stands-for VALUE --seen "…"`; `--reset` takes it back. It is kept as a `repeat` event under the name of who said it, and the viewer and the export say whose reading it is.
- The marks are the well-known ones unless the book says otherwise in `source.json`: `"repeat_marks": ["»", "do."]` (its own list), or `[]` when its `»` or `"` mean something else.
- A value with a mark in it is read word for word against the whole value above: `17 »` under `7 por %` is `17 por %`; `» Cambodia` under `Indochina: Annam` is `Indochina: Cambodia`; `8 ,,` under `5 regiments` is `8 regiments`. Only a mark that is a sign counts inside a cell (`do` in `Rio Grande do Sul` is a word), and a quotation (`« … »`, `“ … ”`) is not a repeat. A part that does not line up with the value above is left as printed.
- A mark under a value that is itself written with a mark is not guessed when the two readings differ (Mappas: under `5 »` a bare `»` is the line above on some pages and the general 20 por % on others; judge 20261118T155229-judge-8792): the viewer and the export say "not settled" with both readings, and the page's agent settles it from the row's arithmetic with a claim dig-a checks (`dig-a decide … --use … --settled-by rate:…`), which then counts as the cell's value.
- A cell other print settles, or one with an open doubt, says that first in the export's status.
