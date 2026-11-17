# Ways of reading a page

Cheapest first. `dig-a readers` lists what is set up on this machine.

| reader | gives | cost |
|---|---|---|
| `textlayer` | words and lines | free |
| `ocr` | words with positions (scans) | seconds per page, CPU |
| names in `library/readers.toml` | tables, from local document models | about a minute per page, GPU, one at a time |
| `vlm`, `vlm:PROVIDER[:MODEL]` | tables or text from a page or region, with a hint; CSIC gateway, Gemini, or any provider set up ([below](#vision-models-which-one-is-a-choice)) | 20-90 s per call |
| an agent or person at a crop | the truth for that cell | attention |
| `import` | what another pipeline or person produced | — |

Ways of doubting a reading: `dig-a check` (sums, means, line placement), `dig-a identity` (identities the table states), another reading, another source for the same quantity.

- `vlm` calls retry when the shared service answers 429 (busy) or 5xx: after 15, 45 and 90 s, then fail. Parallel reads (`batch --parallel`) no longer die on a burst of 429.

## Vision models: which one is a choice

`--reader vlm` uses the default provider; `--reader vlm:NAME` picks one, `vlm:NAME:MODEL` also its model (e.g. `vlm:gemini:gemini-3.1-flash-lite`). Not everyone has every key: `dig-a readers` marks each provider `available` or `no key`, and a provider without a key is simply not used.

| provider | API | model (override) | key, first found |
|---|---|---|---|
| `csic` (default) | Anthropic messages, at `FOLIO_VLM_URL` (default the CSIC gateway) | `FOLIO_VLM_MODEL` | `FOLIO_VLM_KEY`, `CSIC_LLM_API_KEY`, `CSIC_API_KEY`, `ANTHROPIC_API_KEY` |
| `gemini` | Gemini `generateContent` (thinking low, JSON answers) | `gemini-3.8-flash` (`FOLIO_GEMINI_MODEL`) | `FOLIO_GEMINI_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, file `~/.config/dig-a/keys/gemini` |

- `FOLIO_VLM_PROVIDER=gemini` makes Gemini your default.
- A library adds a provider, or changes one's fields, in `library/readers.toml`; `api` is `anthropic`, `openai` (any `/chat/completions` server: vLLM, Ollama, OpenAI) or `gemini`. Never a key there: name where each person keeps it.

```toml
[vlm.local]
api = "openai"
url = "http://127.0.0.1:8000/v1/chat/completions"
model = "Qwen2.5-VL-7B"
key_env = "LOCAL_VLM_KEY"          # or key_file = "~/.config/dig-a/keys/local"
family = "qwen"                    # else guessed from the model name
```

- Every reading records `provider`, `api`, `model`, `family` and `usage` (input/output tokens; Gemini's thinking tokens count as output) in its method, so `dig-a cost` counts it and a vote knows which readings are independent (two Qwen readings are one family, Qwen and Gemini two).
- `read … --blocks` (R56) asks any provider for the page's blocks and figures with boxes as `box_2d` [ymin, xmin, ymax, xmax] in thousandths of the image (Gemini's own convention; dig-a turns them into x0 y0 x1 y1 permille of the page, the region taken into account). Measured on Crockett pdf 69 with `vlm:gemini` (gemini-3.8-flash, 21 s): 25 blocks, both figures and all 18 labels with boxes; checked on the scan, every block box and label box was on its print, figure boxes within ~7 permille of the layout's picture regions; OCR words then placed 24 of 25 blocks more tightly (the 25th, a bold display the OCR reads as '00 uIs 00', keeps the model's box, which is right).
- To compare: `dig-a reread REF --reader vlm:gemini` keeps a second reading beside the first and says where they differ.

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

## What a reading is told: cells and running text (R81)

| rule | where it holds |
|---|---|
| write what is printed; a picture is ▣, never a look-alike (`readers.BASE`) | everywhere |
| thousands without the gap (2 496 → 2496); an empty cell ""; a dash or dots standing for a value "-"; a footnote key in its figure's cell (`readers.CELL_RULES`) | a table's cells only: `TABLE`, and the cells of a table a blocks reading gives whole |
| dashes as printed (— – -), leader dots kept, figures spaced as printed, quotation marks and apostrophes as printed, æ œ as printed, a type ligature (ﬁ) as its letters; footnote keys where they stand (`readers.PRINTED_RULES`) | running text: `TEXT` (line by line), the blocks of `read --blocks` (headings, paragraphs, notes, captions, labels) |
| a word broken at a line's end keeps its hyphen | `TEXT` (one string per printed line) |
| a word broken at a line's end is joined (the break's hyphen dropped, a word's own hyphen kept) | a block of `read --blocks`: a paragraph is derived text ([blocks](blocks.md)) |

- `contents` (index, contents) has its own fields: `leaders` true/false, no dots written; `see` asks a free question; neither carries the rules.
- Nothing after the model changes these characters in what is stored. Folded for comparison only: `coverage.fold`, `pin.shape`,
  `element._norm`, `structure._fold`, `lines` (letters and digits), `numfmt.value` (– and − read as minus, for the number only),
  `markup.agrees` (spaces in figures). Changed when stored: a footnote key moved out of a table cell (`readers.unmark`, kept apart),
  '&' taken out of a display's LaTeX lines (`blocks._split_display`: alignment, not print).
- Readings record `prompt_version`; `2026-11-17a` is the first with the split. The refresh item `build` lists running text read
  before it (a blocks reading's blocks of their own, a text read line by line by the vision model) that holds a lone hyphen where a
  dash would stand (`refresh.hyphens_for_dashes`, answerable): Mulhall 1899 4 texts (pdf 27, 647, 648), 10 places; IIA 1938-39 pdf 8,
  1051, 3 places; none elsewhere.
- The table prompt (with its markup rules) is the same text as before, word for word.
- Measured 2026-11-17, one blocks reading a page with the old and the new prompt (csic, default model; nothing stored), against the
  line-by-line parts (Mulhall cL/cR) or the scan:

| page | printed dashes in running text | before | after | other |
|---|---|---|---|---|
| Mulhall 1899 pdf 744 | 12 (':—' ×11 and one more, cL/cR) | 0 (12 ':-') | 12 | leaders kept both times, 4 → 6 dots a run (about 14 printed) |
| Mulhall 1899 pdf 665 | 10 (cL/cR) | 0 (10 ':-') | 10 | |
| Mulhall 1899 pdf 762 | 11, all in blocks that are parts | – | – | no running text of the reading's own |
| Crockett pdf 51 | 2 ('NOTE. — These', 'Others. — Suppose') | 0 | 1 | 'NOTE. - These' both times |
| Crockett pdf 69 | 'NOTE.—At', 'Angles.—Let', signature '— 5' (from the readings; not counted on the scan) | 2 | 3 | 'Angles.—Let' dropped before |
| Crockett pdf 188 | 2 | 2 | 2 | |
| Hertslet v1 pdf 169, 263 | 5, 4 | 5, 4 | 5, 4 | p263 'lxxviii' read 'Lxxviii' after (a letter, not a rule) |
| Indisch pdf 2, 14, 346 | 1 (head) | 1 | 1 | p2 'n.l.' read 'n.1.' after; p346 the raised ^(1)^ written plain after (noise of one ask) |
| Hertslet v1 pdf 249 (a list read as a table block) | — in cells 10 | 10 | 10 | cells: “ ” and „ as printed after (straight quotes before) |

  No figure in a sentence or a cell came back spaced; no table block lost a "-". The old rules hurt the colon dash above all (a
  ':—' before a table reads as "a dash standing for a value").

## The model "corrects" misprints

- Seen on Mulhall (2026-11-12): a printed total 8,340,009 read as 8,340,000; a printed 1,9c0,000 read as 1,900,000. The reading becomes consistent with its sum, so `dig-a check` passes a figure the page does not print.
- So a passing sum proves only that the reading is consistent, not that it is what is printed. Compare every TOTAL and subtotal cell with a crop, whatever the check says; a total that closes exactly where the book is known to have misprints deserves a second look.
