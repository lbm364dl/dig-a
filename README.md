# folio

Turns a PDF into something agents can work from: they find their way through
it, read only the pages they need, and when a number turns out wrong they
trace it back to the page and repair it there. Every repair is kept, so a
document's transcription gets more faithful the more it is used.

Three ideas hold it together.

**Read on demand.** Registering a book reads nothing. Its bookmarks and text
layer give a rough map for free; a page is read properly (by a vision model, or
imported from elsewhere) the first time someone needs it, and the result is
kept.

**Nothing is overwritten.** Each thing read on a page (a table, the page's
text) is an *element*: an append-only log of readings, corrections, doubts and
their settlements. Its content is derived by replaying the log, so every
version that ever existed can be shown again.

**Every value has an address.** `indisch-verslag-1940/p284/t195-hevea/r013/prod_jm_1000kg`
names one cell. Exports carry these addresses, pinned to the version they were
taken at, so an analysis that finds something odd can ask where the value came
from, look at the printed page, fix it, and see which of its files are now out
of date.

## The loop

```bash
folio add book.pdf --slug some-yearbook --from "where the file came from" --by you

# find your way
folio map some-yearbook --grep "rice|padi"          # bookmarks, and what agents have mapped since
folio find some-yearbook "harvested area"           # regex over the text layer and everything read
folio text some-yearbook/p21                        # a page's text, read on first request
folio view some-yearbook/p280                       # an image of the page (a path to open)

# read what you need
folio read some-yearbook/p280 --as t193 --hint "7 value columns …"      # a table, by the vision model
folio read some-yearbook/p284 --as t195-hevea --box 120 165 960 350     # only a region (permille)
folio import some-yearbook/p280/t193 mine.csv --method "typed by hand"  # or bring a reading from elsewhere

# doubt it
folio check  some-yearbook/p280/t193                # totals and averages the table states about itself
folio reread some-yearbook/p280/t193                # a second reading; every disagreement becomes an issue
folio flag   some-yearbook/p280/t193/r012/mais --reason "1,000x its neighbours in my series"
folio issues

# look, then settle
folio trace   some-yearbook/p280/t193/r012/mais     # reading, model, corrections, doubts, where it is printed
folio view    some-yearbook/p280/t193/r012/mais     # a crop of that place on the page
folio fix     some-yearbook/p280/t193/r012/mais --to 1222 --expect 1232 --seen "1 222" --reason "…"
folio confirm some-yearbook/p280/t193/r012/mais --seen "1 232" --outcome "misprint kept"

# use it, and know when it has moved on
folio export some-yearbook/p280/t193 --out data/t193.csv   # each row carries _ref, pinned to a version
folio stale  data/*.csv                                    # exit 1 if the source changed since
folio trace  some-yearbook/p280/t193@1/r012/mais           # what a pinned value was then, and is now
```

`folio status`, `folio log`, `folio notes`, `folio anchor`, `folio fact`,
`folio map-add`, `folio compare`, `folio adopt` and `folio render` are described
by `folio --help`. Agents should read [AGENTS.md](AGENTS.md).

## What is on disk

```
library/
  blobs/<sha256>.pdf            source files, by content hash (not in git)
  cache/                        page images, text-layer survey (derived, not in git)
  sources/<slug>/
    source.json                 identity, where the file came from, facts with their basis
    map.jsonl                   what the book holds and where
    anchors.jsonl               pdf page <-> printed page number, each one observed
    notes.md                    what readers learned about this book; given to later readers
    README.md                   a readable summary (folio render)
    pages/0284/t195-hevea/
      events.jsonl              the element's whole history
      readings/<id>.json        each reading, with its method, model, prompt version, region
      evidence/<hash>.png       the crop a correction rests on
```

The record is plain files, meant to live in git: a correction is a one-line
diff with its reason. `FOLIO_HOME` points at a library elsewhere.

## A bare scan (no text layer, no bookmarks)

```bash
folio sheet some-scan 1 30                 # thirty pages at a glance: where are the title, the contents, the tables?
folio skim  some-scan 1060 1073            # the model glances at pages: kind, printed page number, heading
folio read  some-scan/p1066 --as contents --hint "columns: tableau; title; page"
folio map-from some-scan/p1066/contents --title title --page page --label tableau --kind table
folio find  some-scan "Riz|bovine"         # now searches the map (and skims, OCR, anything read)
folio page  some-scan 198                  # which pdf page carries printed page 198? glances until it sees it
folio map-resolve some-scan --grep Riz     # the same, for mapped entries, only when needed
folio ocr   some-scan 190 250              # local OCR of a page range: full-text search, and placing cells for crops
```

Three rough layers, cheapest first, none of them the record: the **map** (from
the book's own contents pages), **skims** (a model's glance at a page) and
**OCR** (every word and where it is). `folio check` uses the OCR layer for a
second purpose: it compares where each figure of a table sits with where its
row's label sits, and raises a doubt when they are on different printed lines
— the way a vision model fails on tilted or dot-leadered pages, which no
arithmetic can see.

## Readers

| reader | what it is | cost |
|---|---|---|
| `textlayer` | the text already embedded in the PDF | free; as good as the scan's OCR |
| `ocr` | local OCR (RapidOCR, CPU) for scans: lines of text with positions | free; a few seconds a page; digits and accents unreliable |
| `vlm` | a vision model behind an Anthropic-style Messages endpoint (`FOLIO_VLM_URL`, `FOLIO_VLM_MODEL`, key in `FOLIO_VLM_KEY`) | one call per page or region |
| any name in `library/readers.toml` | an outside program that takes a page image and prints the tables it finds: here PaddleOCR-VL 1.6, HunyuanOCR 1.5, OXR 1.0 and TeleOCR, run locally through whep-extract's wrapper scripts (`folio readers`) | GPU; they take turns through a lock file |
| `import` | a CSV made elsewhere: another pipeline, a person | — |

A second reader whose digits are good but whose labels are not (PaddleOCR-VL
on curved pages) is compared by its rows of figures in order, labels ignored
(`compare_figures_only` in `readers.toml`, or `folio compare … --figures`).

A reading records exactly how it was made. Readings of the same element are
compared, never merged: where two disagree, an issue is opened and someone
looks at the page.

## The first book

`library/sources/indisch-verslag-1940` is the *Indisch Verslag 1940*, part II
(524 pages). So far two pages have been read:

* **Table 193**, native food-crop production by residency (pdf 280): 42 rows,
  read by Qwen 3.8. All six of the table's own sums and its ten-year average
  close. A second reading agreed on all 294 figures and disagreed on two
  labels; the page showed one was a misreading (`Besoeeki` → `Besoeki`), now
  corrected with its crop.
* **Table 195, Hevea block** (pdf 284): the first region stopped three years
  short, which a wider second reading exposed. That reading had two wrong
  digits: one caught by arithmetic (`70 834` should be `70 884`: Java + Outer
  ≠ Total), one by disagreement with the first reading (`366 485` vs
  `366 435`). Both were settled from crops of the page.

`examples/hevea.csv` is an export of that block with its addresses.

## Limits, as of now

* One page per element: a table that runs over several pages is one element per page.
* `folio check` only knows sums and means. It finds nothing in a table that states no totals, and it cannot see a wrong label.
* Placing a cell on the page relies on the text layer, or on local OCR for a scan (run for that page on first need).
* The placement check judges only labels and figures that occur once on the page, and ignores offsets under a line and a half (a label that wraps onto two lines looks the same as a one-line slip).
* Two readings by the same model family are not independent. Their agreement is weak evidence.
* No server: agents use the command line. Writers are serialised per element by a file lock.

## Tests

```bash
uv venv && uv pip install -e . pytest && .venv/bin/python -m pytest
```
