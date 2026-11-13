# While working

- One agent owns a table or section from unread to settled.
- Name every element you make or settle for a reader: `diga name REF --printed "Table 57C · title"` or `--ours "…"` ([names](names.md)). `harness done` refuses unnamed ones.
- Every doubt, held digit and misprint you write carries reason codes (`--why`, `--evidence`) from `diga reasons` beside the text ([reasons](reasons.md)). None fits: `other`, said in the text; it is counted.
- Check a sample that nothing flagged: readers of one family share mistakes.
- A block where readings split evenly is a slide. Only the page decides.
- The majority structure can be the wrong one. `diga readings --rows A:B`, then `diga adopt` and `diga recompare`.
- Book lessons go in `diga notes --add` (one line), a hint file, or `method/`. Never in diga's code or docs.
- A found location goes in the map: `diga map-add … --basis`.
- References use PDF pages. Record a printed page number only where seen.
- Many cells wrong in one block (a slide): `diga show REF --csv > t.csv`, edit it to what the page shows, `diga amend REF t.csv --seen … --box …`.
- Rows missing, extra or merged: `diga import` your corrected CSV as a reading, then `diga adopt` it.
- Several agents work a book at once: append to `method/*.toml` with `diga record SLUG method/FILE.toml --text '…'` (locked, refused if the file would not parse), never by editing it directly.
- To answer an open experiment (an entry with no `result`), append a sub-table under its name: `diga record SLUG method/experiments.toml --text '[NAME.wave2]
result = "…"'`. An entry is closed once it or any sub-table has a `result`.
- Trial readings (band rereads, test regions) are retired once used: `diga retire REF --reason …` for a scratch element, `diga retire REF --reading ID --reason …` for a `reread --trial` reading, so coverage, votes and checks do not count them.
- An identity the table states (a row total, group lines, shares to 100, M + V.F. = Tot): `diga identity REF "…"`, not a one-off script. Name every identity you checked in the report.
- A trial reading (a band, a rotation, a model you are testing) on settled content uses `diga reread REF --trial …`: no doubts are raised, so nothing settled is disturbed. Never close doubts a trial raised in bulk.
- Counting figures per printed line against the text layer (to find a dropped column or row) was measured on 56 settled Indisch tables and is too noisy to keep as a check; count by eye with `view`, or use `check:shape`.
- A sum doubt carries what diga tried (R50): `diga check` prints `tried:`, `diga trace` shows it. Look at the cell it names on the print before anything else: a look-alike digit (3/8, 1/4, 0/9 …), a digit too many or too few, a line left out or counted twice, a gap carried from the lines below. It is a place to look, never a value to write.
- No single explanation: read the total and its lines close up yourself. Leave the doubt open only with a word on the difference (what you saw, what is left).
- `diga explain-sums [BOOK] [--write]` runs the same attempt over a book's open sum doubts.
