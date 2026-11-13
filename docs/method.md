# Choosing how to read a book

Each book, and each part of one, is its own story. No fixed recipe.

1. Look: `folio sheet`, `folio view`.
2. Read `library/sources/<slug>/method/` and `folio notes <slug>`.
3. Try the cheapest candidate readers on one or two pages ([readers](readers.md)).
4. Check a sample of cells against the page yourself. Count errors and time.
5. Pick the cheapest method that is good enough for the purpose.
6. Record it in `method/<section>.toml`: pages, method, measured error, cost, what to watch.

Revise the record when the pages stop behaving as it says.

What is extracted is the table as printed: printed header, row roles, values printed across columns ([faithful](faithful.md)). A book's method never resolves what the print leaves open ("centred goes to brut"); a tidy table is a later step.

`folio quality <slug>` shows how much of each first reading had to be repaired. Compare methods with it, not with impressions.

## Where the figures are printed: layout, ocr, pin

Three primitives, none applied for you; you choose per page.

- `folio layout` before choosing boxes: the regions find tables (all 39 on 6 Mulhall pages) at 0.1 s a page; read from `--box region:N`. Override it when it merges halves or spreads, as every layout model does.
- `folio ocr` then `folio pin` once a book adopts them (source.json `word_ocr`): always, after settling a table and again after every change to it. A settled figure then points to the word that prints it, for review and for `check:pin` and `check:unclaimed`; the second finds a skipped block of rows (printed, held by no cell) that no sum can see.
- `ocr_noise` is no reading at all (a word that cannot be the figure: [pin-noise.md](pin-noise.md)): treat it like no word, never as another value.
- Untraced is not wrong: near and differs are mostly OCR misreads (every one examined in the trial was). Settle by looking at the page; give the box by hand (`folio pin REF/row/col --box …`) when you know better. Spreads and curved halves trace worse (Indisch 102: 87%): trust the "rows found" count in the pin line.
