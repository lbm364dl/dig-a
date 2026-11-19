# Markup: the print's formatting (R53)

Italic, bold, small caps, raised marks and formulae carry meaning (Indisch: italic rows are preliminary figures, the English half of a label is italic; French: section heads in small caps, totals bold). They are kept as markup beside the plain value.

## The markup

One for every book: a subset of Pandoc Markdown's inline syntax.

| printed | written |
|---|---|
| italic | `*Outer Provinces*`, `*1251*` |
| bold | `**Totaal**` |
| small capitals | `[Cardées]{.smallcaps}` |
| letter-spaced | `[Bron]{.spaced}` |
| raised / lowered | `^x^`, `~2~` (`Quint^l^`, `H~2~O`) |
| formula | `$\frac{a}{b}$` (LaTeX; nothing inside is parsed) |
| footnote mark printed raised | a superscript holding the key as printed: `^(1)^`, `^1)^`, `^*^` |

- A key printed on the line is not formatting: `2) 20.217` stays plain.
- Nesting is allowed: `**Tot. ^(1)^**`.
- A literal `*` `^` `~` `$` `[` may be escaped with `\`. A lone `*`, `**` or `*)` with nothing to close it is read as text.

## Storage

- A cell keeps its plain `value`: sums, checks, pins and exports read it, unchanged.
- Where the print is formatted, the cell also has `marked`. `markup.plain(marked)` gives the value back (the markup taken off, every character kept). A key set apart from a figure (`readers.unmark`) stays in `marked`.
- Reading file: a row has `"marked": {col: text}` (only formatted cells); a column has `"marked"` when its name is formatted; `method.markup` = `markup-1`.
- State: `st["marked"]` `{(row, col): text}`, from the base reading, renames followed.
  - A correction drops the cell's old marking unless `--seen` is written with markup that stands for the new value (`--seen "*1 251*"`). It is then kept on the `correct` event as `marked`.
  - A correction of the marking alone: the same value with `--seen` in other markup changes the marking; the same value with a plain `--seen` (the print shows no formatting) removes it (iia c053).
  - A correction to the value the cell already holds, with `--seen` in markup that differs from its recorded marking (`fix …/r003/area --to 120 --seen "**120**"`), changes the marking only: the `correct` event has `marking_only: true` and `marked_before`; the cell's doubts stay open and the correction counts are not moved (c053). Refused, as any correction that changes nothing, when the marking is the same or `--seen` has no markup.
  - A marking that no longer stands for the value (`markup.agrees`) is dropped.
- Old readings have no `marked`; nothing is migrated.

## Functions (`src/diga/markup.py`)

- `plain(m)`: the plain text.
- `spans(m)`: `[(kind, text)]`.
- `marks(m)`: raised footnote keys with their place in the plain text, for linking them to footnotes (R36, R52).
- `agrees(m, value)`, `has_markup`, `escape`.

## Reading

- `readers.MARKUP_RULES` is added to the prompt when `readers.MARKUP` is on (`readers.markup_on(True)`). The answer is split by `readers.demark`, and the plain values then go through the usual checks.
- Now that markup is the default, `dig-a reading-trial BOOK --markup` changes nothing. To compare with the old prompt, run the trial with `FOLIO_MARKUP=0`.

## Viewer JSON

- `/api/element`:
  - `rows[].marked` `{col: text}` (only formatted cells);
  - `columns[].marked`;
  - `first.rows[].marked` and `first.columns[].marked` (the raw reading).
- `/api/cells`: `cells[].marked`.
- Render with the table above. Where there is no `marked`, show the value.

## Trial and decision (2026-11-13)

Pages: Indisch p47 (italic rows of preliminary figures, italic labels, bold totals, raised (1) in the head), p264 (raised (1)/(2) before figures, italic English), p302, p346 (bold and italic labels, % rows). French p155 (small-caps headings with a raised +, bold totals). `dig-a reading-trial --markup`: the tables were read with markup and with the current prompt, 2 reads each.

| | values wrong (markup vs now) | formatting right / marked | found / printed |
|---|---|---|---|
| Indisch, 4 tables | 15 vs 14 of 1202 (noise 44) | 166/173 | italic labels 75/85, bold 85/119, raised marks 6/14, **italic figures 0/574** |
| French p155/left | 12 vs 12 of 193 | 45/50 | small caps 10/10, raised + 10/10, bold totals 25/49 |

- Checked by eye on 300 dpi crops of the 5 tables (about 1 550 cells in 250 rows). Row by row: every cell of a row shares its type. Raised marks were checked cell by cell. Header cells were not scored.
- Where it fails:
  - **Whole rows of figures in italic** (Indisch preliminary counts) are not marked. With a note naming the rule, one read of two marked 269 of 287 and the other 25: not reliable.
  - Bold totals are marked in some reads and missed in others.
  - Heavier ink can be taken for bold.
  - The model sometimes writes its own class name (`{.italics}`). It is read as the same kind.
- **Decision:** kept.
  - Every vision reading asks for markup (`FOLIO_MARKUP=0` turns it off).
  - Formatting in a cell is a first reading, like a figure: trust a mark that is there more than a missing one.
  - An italic figure is never inferred from the label.
- **Accepted units:** no refresh item. The values do not change, and re-reading every accepted table for its type would cost a vision call per table and put settled values at risk. Markup comes with new readings. Where formatting matters for a table (a reviewer asks, or a book step wants italic preliminary rows), a book step re-reads that table and adopts or compares it as usual. Corrections keep formatting when `--seen` is written with it. A project step that records this change says `--no-refresh-because "markup comes with new readings; plain values unchanged"`.
