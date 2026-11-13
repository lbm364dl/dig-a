# Citations and resettling (R52, R36)

An explanation says what on the print it rests on, so the viewer can show it and point at it.

## Targets (`--cites`, repeatable)

| target | cites |
|---|---|
| `fn:1` | the footnote marked (1): this page, else the next, else the one before |
| `fn:1@p50` | the footnote (1) on page 50 |
| `fn:p47/footnotes/r006` | a footnote line by its element row |
| `head:"Tot. (1)"` | a header cell of this table by its printed text |
| `head:COLUMN` | the header cell over that column (with no header recorded: the column) |
| `head:"Total"@p49/t8b` | a header cell of another table |
| `r019/col`, `r019` | a cell or row of this table |
| `t8b`, `p49/t8b/r020/col`, `slug/p49/t8b` | another element, cell or row |

- Taken by `note`, `confirm`, `decide`, `reasons`, `flag`, `hold`; later by `folio cite REF --issue iNNN | --note-n N --cites …`.
- A target that does not exist is refused, with what exists.
- Stored on the event: `cites: [{kind, ref, row, col, mark, cols, levels, page, text}]`.

## Settling again

- `folio confirm REF --issue iNNN --resettle --outcome "not an error" --why false-alarm --evidence footnote --cites fn:1 --seen "…" --note "why it changed"`.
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

- `folio cite BOOK --backfill`: explanations that name a footnote ('footnote 1', 'Tot. (1)', 'footnote key (4)') are linked to it where the page's footnotes have that mark (`cite` events, source `backfill-cites-v1`). A page with footnotes of its own is never linked to a neighbour's; 'no footnote (2)' is skipped.
- `folio cite BOOK --marks`: footnote marks of tables (cells, header cells) linked to a footnote, and the unlinked.
- `folio cite BOOK --uncited`: settlements and notes naming a footnote, a quoted heading or another table with no citation; the refresh checklist lists them (`cites`).
