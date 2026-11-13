# Ways of reading a page

Cheapest first. `dig-a readers` lists what is set up on this machine.

| reader | gives | cost |
|---|---|---|
| `textlayer` | words and lines | free |
| `ocr` | words with positions (scans) | seconds per page, CPU |
| names in `library/readers.toml` | tables, from local document models | about a minute per page, GPU, one at a time |
| `vlm` | tables or text from a page or region, with a hint | 30-90 s per call |
| an agent or person at a crop | the truth for that cell | attention |
| `import` | what another pipeline or person produced | — |

Ways of doubting a reading: `dig-a check` (sums, means, line placement), `dig-a identity` (identities the table states), another reading, another source for the same quantity.

- `vlm` calls retry when the shared service answers 429 (busy) or 5xx: after 15, 45 and 90 s, then fail. Parallel reads (`batch --parallel`) no longer die on a burst of 429.

## Local models as a second reading (measured 2026-11-11)

12 settled pages (IIA 302-305, 328-329, 372-373; FAO 21, 24, 26, 27), each local model on the whole page at 200 dpi, figures compared in order with the settled content. Qwen (the vlm) had 94.4% right.

| model | right | s/page | agrees with Qwen on | wrong where both agree | Qwen errors it disagrees on |
|---|---|---|---|---|---|
| paddle-vl | 84.0% | 49 | 79.7% of cells | 13 | 259 of 275 (94%) |
| oxr | 80.2% | 138 | 77.5% | 33 | 214 of 275 |
| teleocr | 66.2% | 70 | 63.3% | 38 | 231 of 275 |
| hunyuan | 56.5% | 77 | 53.3% | 5 | 232 of 275 |

- None is a better first reader than Qwen.
- paddle-vl is the useful second reading: looking only where it and Qwen disagree (~20% of cells) would find 94% of Qwen's errors, at ~1 min of GPU per page. Agreement is not proof (13 cells wrong in both). Not yet tried as a gate in a unit.
- Held-out check on 26 more pages (FAO 53-71, IIA 384-395), paddle-vl only: it agrees with Qwen on 70% of cells, 10 of those wrong (~0.2%); where it disagrees it finds 310 of Qwen's 388 errors (80%; FAO 92%, IIA 74%). So disagreement misses a fifth of the errors: it cannot replace comparing with crops. Agreement is a strong sign of right (10 wrong in ~5 600 agreeing cells): a book where an agent's look is too costly could look only at the 30% that disagree, accepting ~0.2% wrong. Not used so far: every unit still compares all cells.
- Raw answers: scratchpad of session e1e2c2b8 (`local/`), not kept.

## The model "corrects" misprints

- Seen on Mulhall (2026-11-12): a printed total 8,340,009 read as 8,340,000; a printed 1,9c0,000 read as 1,900,000. The reading becomes consistent with its sum, so `dig-a check` passes a figure the page does not print.
- So a passing sum proves only that the reading is consistent, not that it is what is printed. Compare every TOTAL and subtotal cell with a crop, whatever the check says; a total that closes exactly where the book is known to have misprints deserves a second look.
