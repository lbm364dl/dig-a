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

## Asking the readers about cells (R108)

The order of evidence for a figure: (1) a reader on the whole table (`dig-a read`); (2) the readers again on a crop of each place
in question, `dig-a crossread CELL [rNNN/COL …] | REF/ROW | REF --open | SLUG/pN --box …` (src/diga/crossread.py); (3) the agent's
own eyes only where they still disagree, or for what no reader can say. It writes nothing; what it says is never a check against the
print (`--seen` is what the agent saw).

| part | what it does | cost a place |
|---|---|---|
| description | the default vision model on a crop of the cell with its neighbours, the cell framed in red, ≥ 72 px high; told nothing of the stored value; answers `crossread.DESCRIBE` as JSON | 1 gateway call: median 2.8 s, ~715 tokens |
| local OCR | PP-OCRv5 (GPU lock) and RapidOCR (CPU) on a tight crop of the cell, the words whose middle lies in it | one batch a page: ~2-5 s a page, then a fraction of a second a cell |
| free | the page OCR's word the pin found, the element's other kept readings | — |
| arithmetic | the table's sums, printed percentages and rates (as `check`) with each value read, and with the cell held | up to a second |

The description (`DESCRIBE`): `text` (the characters as printed: digits with points, commas and spaces, sign, brackets, dash or
leaders, repeat marks; `?` for one not made out), `marks` (keys, asterisks, daggers, letters beside the figure, each with its side
and whether raised), `unclear` (each doubtful character: position, what it could be, why: faint, smudge, broken type, cut by the
edge or a rule, show-through), `kind` (print, handwriting, pencil, stamp, corrected on the page), `left right above below` (what is
printed beside the frame), `on_line`, `rule` (a rule crosses the figure), `sure` (0-1). The reading compared is `marks` left +
`text` + `marks` right, in dig-a's notation ('2) 8.1').

**Verdict.** `AGREE` only when all of these hold: the description and an OCR engine read the stored figure (`crossread.agrees`:
digits, points and commas in their places, sign, an opening parenthesis, a star before it; a bracketed count dig-a holds apart as
`8[(1)]` is read as printed beside it); no reader reads it otherwise; every mark beside the figure is in the stored value (or held
apart by the reading), and no key the stored value holds is missing; nothing unclear; print; on its line; no rule across; `sure` ≥
0.8; no value read closes more of the arithmetic and no sum through the cell fails as stored; the cell has its own word (not only
its grid slot); and its figure holds no digit the book's own corrections often found misread (`crossread.lookalikes`: replaced in ≥
20 one-digit corrections and ≥ 20% of them; today Mappas `0`, Censo ejidal `8 3 0`, the French `1`). Else `LOOK`, with every reason.
A cell of words with a figure ('Cameroun français 1)') is compared letter by letter too (accents and case kept, punctuation and
spaces not); a fraction or a raised or lowered digit is a character of the figure ('2½' is not '2¼', '0,05¹/₈' not '0,05¹/₄', '16½'
is '16 1/2'), as the second judge (20261120T152959-judge-1f69) asked: with perfect readers over the library's 3,788 corrections,
false AGREEs fell from 920 to 740, none of them letters or fractions (the rest is notation: keys written as `k)` or held in `[ ]`,
thousands spaces, dashes and apostrophes in prose). A book's mark inside its figures (Mappas' cifrão, numfmt `parts`) read as any
one character is the same figure, but the mark is then not confirmed, and the verdict says so: "AGREE … digits agree; the reader
gave 'D' where the book prints its mark (not confirmed)".

**Measured 2026-11-20** (scratchpad of the R108 session, `r108/`; nothing written to the books; csic `Qwen/Qwen3.8-27B`, PP-OCRv5,
RapidOCR). Corrections agents made by eye (`correct` with `--seen`, the cell's box pinned, its value still the corrected one), each
judged on the value it replaced and the table as it stood before: 350 sampled across the six accepted books, all 83 of the
separator and sign kind (the judge's 68 plus Anuario 1943), 60 raised keys run into a figure (FAO 1949) and 60 bracketed counts left
out (Indisch 1940). Also 219 cells agents checked and left, 180 ordinary figure cells (no correction, check or doubt), 30 a book.

| book | digits | held | marks (point, comma, sign, key notation) | blank/dash | raised key run in | bracketed count left out | checked: no look | ordinary: no look |
|---|---|---|---|---|---|---|---|---|
| Censo ejidal 1935 | 35 / 0 | 13 / 0 | 1 / 0 | 1 / 0 | | | 1 of 30 | 6 of 30 |
| Mappas Brasil 1841-42 | 57 / 2 | 58 / 0 | 1 / 1 | 2 / 0 | | | 1 of 60 | 2 of 30 |
| French 1928 p1 | 31 / 0 | 17 / 1 | 3 / 0 | | | | 3 of 40 | 6 of 30 |
| IIA 1938-39 | 20 / 0 | 2 / 0 | 18 / 0 | 23 / 0 | | | 6 of 40 | 6 of 30 |
| FAO 1949 | 10 / 11 (keys) | | 20 / 11 | 11 / 0 | 27 / 33 | | 1 of 19 | 10 of 30 |
| FAO 1952 | 7 / 0 | | 31 / 8 | 1 / 0 | | | 4 of 30 | 14 of 30 |
| Indisch 1940 | | | 7 / 0 | | | 60 / 0 | | |
| Mulhall 1899 | | | 9 / 0 | | | | | |
| Anuario 1943 | | | 18 / 3 | | | | | |
| all | 160 / 13 | 90 / 1 | 108 / 23 | 38 / 0 | 27 / 33 | 60 / 0 | 16 of 219 | 44 of 180 |

(caught by a LOOK / missed by an AGREE)

- What slips through: raised footnote keys printed in front of a figure (FAO 1949: 44 of 81 such corrections, counting the 11 the
  table files under digits; the model reads '²⁾8.1' as '28.1' even when asked about raised marks, and asking for each character's
  height did not help on 8 tried); how dig-a writes a key or a star (a star the reading held apart, 'Inde 14' → 'Inde 14)': notation,
  not print, 13); separators the readers read alike and wrongly (Anuario '28 00' printed 28,00, 3); one 8 read for 3 by every reader
  (Mappas p208 '4.811'); one fraction written ½ for 1/2; one digit an agent held.
- So: a figure in a book that prints raised keys in front of its figures is not settled by AGREE (FAO 1949, FAO 1952): the agent
  looks at those figures. That is book matter, said in the book's brief.
- Of the 83 separator and sign corrections, 70 are LOOK with the real readers (13 AGREE: 9 stars and spaces of notation, the 3
  Anuario separators, 1 more); had both families read the print, 81 of 89 in the library would be LOOK (the 8 others differ by a space).
- What the description adds over its text alone, on the same 952 cells: misses 95 → 70, ordinary cells saved 60 → 44. `on_line` is
  the field that earns most (17 misses, mostly raised keys, at 14 ordinary cells); `marks` and `unclear` a few; `kind`, `rule` and
  `sure` changed nothing here.
- Looks saved: 24% of ordinary figure cells (FAO 1952 14 of 30, Mappas 2 of 30), 7% of the hard cells agents checked. Without the
  book's look-alike digits it would be more, at the cost of 9 digit misreads (Mappas 8 of 59, the French 1 of 31, measured with
  the first prompt).
- Both families agreeing on one other value was the print in only 64 of 126 cells (first prompt): the readers say where to look,
  never what to write.
- The gateway answered 429 at 12 calls at a time (retried; 1 call lost of 952); the 90th percentile of a call was 62 s with retries.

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

## Slipped lines (R115)

A reading slips when it puts a run of figures a line (or more) off their labels: Tabgencom pdf 66, the vision model gave 'Fils de
coton' the figures of 'Fils de laine' and so on down five lines; the agent wrote "slid labels" and retyped the table, and nothing
recorded why. `dig-a slips REF` (read-only) and `check:slip` (raised by `dig-a check`, one doubt per run) find it on the page
(src/diga/slips.py):

| step | how |
|---|---|
| each row's line | its label found in the rough layer (OCR words or text layer), rows matched to the hits in order down the page; lines that share their first words under a brace by their own words; a label found inside another ('NORTH. HEMIS. — Totals') does not count; labels printed on both sides of a page: the side most were found on. A row with no label found: placed by its own figures when most sit on one line |
| each figure's place | its digits in the rough layer, in its column's band; the figures' height against their labels' fitted over the table (tilt, curve, a column set half a line low) from rows whose label is one line |
| a figure off | on another row's line itself (not between lines), that row holding figures (not a heading) |
| a run | two rows or more in a column off the same way (one more or less where the reading skipped a line), joined across columns; 3 figures at least, at most 3 lines off |
| raised when | on 30% of its lines the page prints the figure the table holds that many lines off ("the figures one line away"), and 80% of the page's other figures sit on their own rows |

The doubt's fields: the lines, the columns, the shift, per figure the line it is printed on, per line what the page prints there
and which line of the table holds it, the kept readings that have the run where the page has it, the table's failing sums that
close once it is moved. The doubt asks to check the print first. `dig-a slips REF --move iNNN --crop "DPI: rNNN/col=FIG"` moves the reader's figures back where the page confirms them, once a crop names a figure on a line of the run as the move puts it (or a sum closes only moved; a crop that shows another figure refuses it: Anuario 1923 pdf 22) (nothing typed;
the run's first or last line, whose figure the reading lost, is named and left).

**A diagnosis is a record** ("we still dont know why agents decide the extraction seems slipped"): an agent that judges a reading
wrong says so as fields before acting, `dig-a diagnose REF --kind KIND --rows … --cols …` (also `dig-a slips REF --diagnose`), with
what showed it; dig-a checks every piece for every kind and refuses what contradicts it.

| kind | says |
|---|---|
| `shift` (`--shift K`) | the figures of these lines are printed K lines on |
| `merged`, `split-line` | printed lines made one, or one line made two |
| `lost` | figures printed on these lines the reader left out |
| `missing-rows`, `extra-rows`, `cut` | printed lines not read; lines the print does not have; a region cut off or a clipped edge |
| `lost-column`, `extra-column`, `split-column`, `misplaced-column` | a column lost, made up, split or joined; figures in another column |
| `header-as-data`, `labels`, `marks`, `misread` | heads read as data; labels or roles; keys, dots, dashes, separators; figures or words read otherwise |

| evidence | checked |
|---|---|
| `--crop "300: r020/c03=77 …"` | shift: each named figure is the reader's figure the shift puts there. Any other kind: one named cell at least differs from the table (else the crop shows the table right); lost: the figure is nowhere on its line; misplaced-column: it is on its line in another column |
| `--sum "RELATION"` | closes with the figures moved or seen and not as the table stands; with none, fails as the table stands |
| `--from-reading RID` | a shift's figures where the shift puts them (60%); more or fewer lines (missing, cut, merged; extra, split); more or fewer columns (lost, extra, split column); else other values in these cells |
| `--from-issue iNNN` | a doubt with fields on these lines or columns (a check's, a disagreement, one recorded with --relation/--crop/--same/--read) |

Tabgencom pdf 66 as fields: shift +1 on r017–r023 (crop names 77, 798, 753, 151 on r020–r023), merged r017 ('Pierres gemmes' and
'Fers et aciers' one line: the crop shows dots and 322 where the reading has 9.591), lost r017/c03 (636) (tests/test_slips.py).

Replacing a table's reading (`adopt`, `import --adopt`, `reread --adopt`, `--bands --adopt`) when it changes cells, and `amend` of 3
cells or more, name what they answer (`--answers iNNN`: a diagnosis or any doubt with fields) or are refused (the maintainer is
exempt); an adoption that changes no cell (heads, roles, notes) is not asked. The adoption records what it answers, closes it, and
closes as 'adopted' only the doubts of changed cells it covers: the others stay open (8,167 were closed in bulk before). What
a diagnosis covers is what its evidence shows (judge c355): a shift its lines and the cells its figures move to; any other kind
the crop's named cells that differ and the cells where another reading differs (`shows` in its fields), never its whole
`--rows`; a doubt its own cell. A diagnosis whose evidence is the reading being adopted answers nothing (circular). The
one-step paths (`import --adopt`, `reread --adopt`, `--bands --adopt`) doubt the differing cells first, as `import` then
`adopt` does, so the uncovered ones stay open on every path (tests/test_slips_probe.py: the judge's probe).
Measured on the library (scratchpad `r115/kinds.py`, `kinds.out`): of the 1,654 adoptions that replaced a table's base, the reason's
own words name a kind for 1,610; of the 44 left, the 25 read by hand are a box widened (cut), columns named (header-as-data), a vote
of readings (batch, not gated), a structure backfill that changes no cell (not asked), or no reason at all ('x'). Of the 269 passes
of 3+ cells, 254 name a kind; the 15 left are footnote numbering (labels), a sum restored (misread with --sum), votes (not gated).

**Measured 2026-11-20** (session scratchpad `r115/`: ev2.py, rep2.py, rep2.md per case; nothing written to the books). Each
machine reading of the survey as it was before any fix, laid out as the table, against its page's rough layer (the OCR cached for
the page; no other readings used): the 53 that slipped (survey truth: 1,271 figures), and the 2,456 the survey found clean (87,589
lines) for false alarms. Thresholds chosen on one part and reported on the other:

| set | slipped readings found | slipped figures in found runs | raised runs on a real slip | false alarms in clean readings | per 1,000 lines |
|---|---|---|---|---|---|
| chosen on IIA (0.2, 0.6), reported on the other books | 7/23 | 181/489 | 10/17 | 28 runs in 24 of 2,221 | 0.35 |
| chosen on the other books (0.3, 0.9), reported on IIA | 15/30 | 234/782 | 17/20 | 6 runs in 5 of 235 | 0.80 |
| dig-a's (0.3, 0.8), all | 24/53 | 458/1,271 | 29/42 | 27 runs in 24 of 2,456 | 0.31 |

| book (dig-a's thresholds) | slipped found | false alarms / 1,000 lines |
|---|---|---|
| IIA 1938-39 | 17/30 | 0.94 |
| Tabgencom 1928 | 5/9 | 0.36 |
| FAO 1952 | 1/1 | 0.27 |
| Indisch 1940 | 1/4 | 0.23 |
| FAO 1949, Mappas, Mulhall, Anuario 1943 | 0/2, 0/3, 0/3, 0/1 | 0.32, 0.21, 1.11, 0.06 |
| Anuario 1923, 1932 | — | 1.27, 0.09 |

- Patterns that look like a slip, in clean readings: the same figure on consecutive lines 0.40 / 1,000 lines, repeat marks
  (», Idem) 0.85, sparse columns 0.28, a total equal to one of its lines 0.39.
- Since the judge (59b1): the tilt of a text layer is read from the table's own lines and a row's figures are traced along
  their printed line; false alarms 0.45 → 0.31 per 1,000 lines (Anuario 1923 6.37 → 1.27), found 24/53 as before.
- On the tables as they stand (4,393), before the judge's changes: 27 runs in 21 tables; `check:place` on the same tables: 2,782 doubts in 683 tables.
  Indisch 1940 (placement turned off as noise): 11 runs in 7 of 566 tables against 1,088 doubts in 80.
- "Clean" means no run of 3 the survey matched to the final table: some false alarms may be slips it missed (IIA pdf 311: two
  clean readings fire on the lines where a third slipped). Not looked at one by one.

- Not found: tables whose labels the rough layer does not give (Mappas pdf 2: 6 of 72 labels; Indisch pdf 263: a year column),
  pages whose text layer sits lines away from the print (Indisch), slips onto the second line of a wrapped label, small tables of
  Mulhall. A reading that slipped in many places (IIA pdf 236, 40 figures) leaves too few figures in place to judge: `--all` shows
  the run as weak.
- Of the 27 runs on tables as they stand two were looked at. Anuario 1923 pdf 22 is a false alarm (a brace group, '5.ª Aragón {
  Zaragoza / Huesca / Teruel': the table is right). Anuario 1943 pdf 118 prints the
  province codes a line below their names (Cáceres' 10 on Gerona's line, 48 under Vizcaya); the reading took them as printed, the
  table has them on the names' lines, and `check:slip` says so. Answered from the print, not undone.
- Why `check:place` was noise on Indisch: it judges single figures against their label's line in points, and that book's text
  layer puts labels up to a line from their figures (pdf 51: 'Lemahabang' and 'Plered' at one height); a skew fit then moves every
  figure. Runs only, position counted in rows, the fit trimmed from the median, and the 80% rule leave 11 runs.

## Reading in bands (R115)

`dig-a reread REF --bands N [--overlap K]` (src/diga/bands.py): the rough layer's printed lines of the region are cut into strips of
N lines, each sharing K with the next (edges half a line beyond, plus the page's tilt); the same reader reads each strip, told the
table's columns, with the table's column heads stacked above every strip but the first (R116; `pdf.jpeg_stacked`, the heads found as the region's top down to its first line of figures); the strips are joined where their shared lines agree (by figures, labels where a
line has none; a fragment cut at a strip's top passed over); of a shared line the version farther from its strip's edge is kept,
and where two strips give it other labels the page decides (the version whose figures sit on its label's line), else the earlier.
A strip whose shared lines disagree in label is asked once more with a line more above. The stitched reading is kept as one reading
(its method: strips, seams, the head, tokens), compared or adopted (`--adopt … --answers iNNN`), and looked at for slips at once. Before this
the mappas fold-outs were read in strips by hand (60 scratch elements on one page); `read --box` reads one region.

**Measured 2026-11-20** on 11 of the survey's slipped tables (csic `Qwen/Qwen3.8-27B`, as the slipped readings; the same box as the
slipped reading; 12 lines a strip, 2 shared; nothing written: scratchpad `r115/` bandev.py, restitch.py), against the table as it
stands (scan.py's measure: runs of 3+ figures equal to the table's a line away):

| table | slipped figures | wrong figures | rows (table) |
|---|---|---|---|
| Tabgencom pdf 66, 78, 84 | 21, 45, 52 → 0, 0, 0 | 25, 79, 54 → 4, 18, 4 | 80 (70), 86 (85), 97 (92) |
| IIA pdf 305, 395 | 11, 67 → 0, 0 | 32, 119 → 7, 42 | 60 (56), 56 (50) |
| IIA pdf 236 | 40 → 18 | 52 → 24 | 47 (36) |
| IIA pdf 328 | 58 → **120** | 78 → **161** | 78 (64) |
| FAO 1949 pdf 99, FAO 1952 pdf 88 | 18, 13 → 0, 0 | 46, 66 → 18, 24 | 38 (35), 73 (49) |
| Indisch pdf 344 | 30 → 0 | 36 → 6 | 56 (56) |
| Mappas pdf 6 | 20 → 5 | 20 → 12 | 21 (19) |
| all 11 | 375 → 143 (8 tables to 0) | 607 → 320 | |

- Strips slip too: on IIA pdf 328 (labels on the right, dense lines) three strips put their labels a line off their figures, and
  the stitched reading is worse than the whole page. The check runs on the new reading at once and says so; keep the better.
- Stitching leaves extra lines (a line read in two strips with other labels, a heading read twice): 6 of 11 have more rows than the
  table, so figures pair less (missing in the comparison: 325 → 564). The seams are listed in the method and printed.
- Cost: 98 calls for 11 tables (8-12 a table, retries included), 252k tokens in, 71k out, 60-140 s a table. One table (IIA pdf 319)
  failed on an empty strip (fixed since, not run again).

## The model "corrects" misprints

- Seen on Mulhall (2026-11-12): a printed total 8,340,009 read as 8,340,000; a printed 1,9c0,000 read as 1,900,000. The reading becomes consistent with its sum, so `dig-a check` passes a figure the page does not print.
- So a passing sum proves only that the reading is consistent, not that it is what is printed. Compare every TOTAL and subtotal cell with a crop, whatever the check says; a total that closes exactly where the book is known to have misprints deserves a second look.

## Characters a reader could not make out (R113, `dig-a unsure`)

`dig-a unsure REF[/ROW[/COL]]` names the figure cells where a reader was unsure of a character, in words: "PaddleOCR-VL read
'1 945 159': the 6th digit 5 at 83%, 3 at 16%". Where to look (reread on a smaller crop, then look), never what to write; nothing
is written to the book. A doubt raised from it takes `--why reader-unsure`.

- PaddleOCR-VL 1.6 (the HF copy PaddleX keeps, run with transformers >= 5: `workers/vl_chars.py`, interpreter `FOLIO_CHARS_PYTHON`
  or `~/hunyuan-venv/bin/python`) reads a tight crop of each pinned cell ("OCR:") under the GPU lock and keeps each character's
  probability and the four others it weighed. Digits are one token each. 0.1 s a cell; a table of 278 cells in 34 s. Kept in
  `cache/<slug>/chars/`.
- A place counts when the characters weighed instead that would change the figure add up to 0.10 (`--at-least`): another digit, a
  letter or mark in a digit's place, or ending the figure early ("nothing more"). A thousands gap written or not is not counted.
- The page OCR's confidence in the cell's word (kept by `pin`) counts under 0.80 (`--below`); `--words-only` needs no GPU.

Measured 2026-11-20 on 492 figure cells of 14 books: 166 corrected by an agent who saw the print (the first reader was wrong; 9
books) and 326 never touched (14 books); PaddleOCR-VL on the cell's crop, the stored page OCR on the same cells.

| flag | wrong cells caught | right cells flagged |
|---|---|---|
| VL doubt >= 0.02 | 46% | 19% |
| VL doubt >= 0.05 | 39% | 15% |
| VL doubt >= 0.10 | 32% | 12% |
| VL doubt >= 0.20 | 22% | 9% |
| VL doubt >= 0.30 | 15% | 5% |
| page OCR (PP-OCRv5) word conf < 0.90 (149 wrong, 213 right cells with a word) | 21% | 13% |
| page OCR (PP-OCRv5) word conf < 0.80 | 4% | 6% |

- AUC: VL doubt 0.72 on the stored cells (0.76 on its own misreads); page OCR confidence 0.63 (PP-OCRv5) and 0.61 (RapidOCR) on the
  stored cells, 0.77 and 0.73 on their own misreads. The OCR's confidence says where the OCR erred, hardly where the first reader did.
- Where PaddleOCR-VL read the same wrong digits as the first reader (51 cells; crossread would call them AGREE), it was unsure on 13 at
  0.10, against 21 of 292 right cells it agreed on (7%). Leaving out raised footnote keys and boxes that took in a neighbour (FAO 1952,
  IIA), 7 of 13 digit misreads both readers made were flagged (none of the 3 of Anuario 1943) (censo 1 945 159/139, IIA 9.241/9.240, Indisch 823684/828684, Mappas
  50/59 and 70/79, Tabgencom 505.915/505.945 and 12.960/12.060).
- Where VL was wrong and unsure (46 cells), one of its alternatives at the unsure place gives the printed figure on 18.
- Not caught: raised footnote keys read into the figure (FAO 1949: no digit doubt, the model is sure of the digits), and figures of
  another row (Anuario 1943). On a hard page the flags are many: IIA 1938-39 pdf 332, 50 of 275 figure cells.
- The model's answer depends on the image: a JPEG and a PNG crop of the same cell gave 9.241 and 9.247 for IIA's 9.240.
- Scripts and data: session scratchpad `r113/` (sample.py, vlprobs.py, analyse.py), not kept.
