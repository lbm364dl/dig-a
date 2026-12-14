# Limits

- An element covers one page. Facing pages are joined by a script beside the source.
- `dig-a check` knows sums, means and line placement. It cannot see a wrong label.
- Readings by one model family share mistakes: their agreement is weak evidence.
- Placing a cell needs a text layer or local OCR of that page.
- No server: agents use the command line.

## Recovered from the published site, not from the code (R56, 2026-11-14)

The work of 2026-11-13 on blocks, figures and layout boxes (R56, "R58") was lost with the computer it was done on; it was rebuilt from the published site's JSON and viewer. Not recovered or not the same:
- `contents` (R59, a contents page as printed, entries linked to pages): made anew as `dig-a contents` (R71, [contents](contents.md)), not the lost code; the element view sends `contents` on a contents page, `null` elsewhere.
- Type metrics are measured anew (ink profile at 300 dpi); they agree with the published ones to a few tenths of a point on Crockett p69 but are not the lost algorithm. `unstructured_equations` lists `\tag`s in rows not read as displays; its meaning in the lost code is a guess.
- `lines_info.code` restarts at 1; the published pages' "lines" events by "opus, layout boxes R58" have no counterpart command (placing is done by `pin` and `read --blocks`).
- Layout regions (`dig-a layout`, a GPU model) are not available on a machine without a GPU: the `layout` fallback and a figure box snapped to the layout (`box_how: layout`) need them; without, the model's box is kept (`box_how: reading`).
- Word boxes on a CPU-only machine come from RapidOCR alone (Paddle is GPU); they suffice for placing (Crockett p69: 317 words, 24 of 25 blocks placed). Single Greek letters and some capitals in figures are often missed by both engines: those labels keep the model's boxes.
- Two-column pages read whole (no box) are walked top to bottom across both columns: read each column with its own `--box`.
- A vision reading of a table does not yet return cell boxes (only `read --blocks` asks for boxes); `pin --from-reading` loads them when a reading has them (an import or a future table prompt).
