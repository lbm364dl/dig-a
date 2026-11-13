# While working

- One agent owns a table or section from unread to settled.
- Name every element you make or settle for a reader: `folio name REF --printed "Table 57C · title"` or `--ours "…"` ([names](names.md)). `harness done` refuses unnamed ones.
- Every doubt, held digit and misprint you write carries reason codes (`--why`, `--evidence`) from `folio reasons` beside the text ([reasons](reasons.md)). None fits: `other`, said in the text; it is counted.
- Check a sample that nothing flagged: readers of one family share mistakes.
- A block where readings split evenly is a slide. Only the page decides.
- The majority structure can be the wrong one. `folio readings --rows A:B`, then `folio adopt` and `folio recompare`.
- Book lessons go in `folio notes --add` (one line), a hint file, or `method/`. Never in folio's code or docs.
- A found location goes in the map: `folio map-add … --basis`.
- References use PDF pages. Record a printed page number only where seen.
- Many cells wrong in one block (a slide): `folio show REF --csv > t.csv`, edit it to what the page shows, `folio amend REF t.csv --seen … --box …`.
- Rows missing, extra or merged: `folio import` your corrected CSV as a reading, then `folio adopt` it.
- Several agents work a book at once: append to `method/*.toml` with `folio record SLUG method/FILE.toml --text '…'` (locked, refused if the file would not parse), never by editing it directly.
- To answer an open experiment (an entry with no `result`), append a sub-table under its name: `folio record SLUG method/experiments.toml --text '[NAME.wave2]
result = "…"'`. An entry is closed once it or any sub-table has a `result`.
- Trial readings (band rereads, test regions) are retired once used: `folio retire REF --reason …` for a scratch element, `folio retire REF --reading ID --reason …` for a `reread --trial` reading, so coverage, votes and checks do not count them.
- An identity the table states (a row total, group lines, shares to 100, M + V.F. = Tot): `folio identity REF "…"`, not a one-off script. Name every identity you checked in the report.
- A trial reading (a band, a rotation, a model you are testing) on settled content uses `folio reread REF --trial …`: no doubts are raised, so nothing settled is disturbed. Never close doubts a trial raised in bulk.
- Counting figures per printed line against the text layer (to find a dropped column or row) was measured on 56 settled Indisch tables and is too noisy to keep as a check; count by eye with `view`, or use `check:shape`.
- A sum doubt carries what folio tried (R50): `folio check` prints `tried:`, `folio trace` shows it. Look at the cell it names on the print before anything else: a look-alike digit (3/8, 1/4, 0/9 …), a digit too many or too few, a line left out or counted twice, a gap carried from the lines below. It is a place to look, never a value to write.
- No single explanation: read the total and its lines close up yourself. Leave the doubt open only with a word on the difference (what you saw, what is left).
- `folio explain-sums [BOOK] [--write]` runs the same attempt over a book's open sum doubts.
