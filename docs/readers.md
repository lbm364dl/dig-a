# Ways of reading a page

Cheapest first. `folio readers` lists what is set up on this machine.

| reader | gives | cost |
|---|---|---|
| `textlayer` | words and lines | free |
| `ocr` | words with positions (scans) | seconds per page, CPU |
| names in `library/readers.toml` | tables, from local document models | about a minute per page, GPU, one at a time |
| `vlm` | tables or text from a page or region, with a hint | 30-90 s per call |
| an agent or person at a crop | the truth for that cell | attention |
| `import` | what another pipeline or person produced | — |

Ways of doubting a reading: `folio check` (sums, means, line placement), another reading, another source for the same quantity.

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
- Raw answers: scratchpad of session e1e2c2b8 (`local/`), not kept.
