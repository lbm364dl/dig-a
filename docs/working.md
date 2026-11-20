# While working

- One agent owns a table or section from unread to settled.
- Name every element you make or settle for a reader: `dig-a name REF --printed "Table 57C · title"` or `--ours "…"` ([names](names.md)). `harness done` refuses unnamed ones.
- Every doubt, held digit and misprint you write carries reason codes (`--why`, `--evidence`) from `dig-a reasons` beside the text ([reasons](reasons.md)). None fits: `other`, said in the text; it is counted.
- Check a sample that nothing flagged: readers of one family share mistakes.
- A block where readings split evenly is a slide. Only the page decides.
- The majority structure can be the wrong one. `dig-a readings --rows A:B`; say what is wrong as a diagnosis dig-a checks (`dig-a diagnose REF --kind … --rows … --cols … --crop|--sum|--from-reading|--from-issue …`), then `dig-a adopt REF RID --reason … --answers iNNN` and `dig-a recompare` (R115).
- Book lessons go in `dig-a notes --add` (one line), a hint file, or `method/`. Never in dig-a's code or docs.
- A found location goes in the map: `dig-a map-add … --basis`.
- References use PDF pages. Record a printed page number only where seen.
- Lines that slid (a slide): `dig-a check` raises a `check:slip` doubt per run; check the print on a line of it, then `dig-a slips REF --move iNNN --crop "DPI: rNNN/col=FIG"` moves the reader's figures, or confirm the table. Many other cells wrong in one block: record the diagnosis (`dig-a diagnose`, any kind), then `dig-a amend REF t.csv --seen … --box … --answers iNNN` from `dig-a show REF --csv`.
- Rows missing, extra or merged, a column lost or split, a region cut off, heads read as data: record the diagnosis (`dig-a diagnose REF --kind missing-rows|extra-rows|merged|lost-column|split-column|cut|header-as-data …` with what showed it), then read again (`dig-a reread REF --box …` or `--bands 12`) and adopt with `--answers iNNN`. A table typed by eye is the last resort (R111, R112). An adoption that changes no cell (heads, roles, notes) needs no diagnosis.
- Several agents work a book at once: append to `method/*.toml` with `dig-a record SLUG method/FILE.toml --text '…'` (locked, refused if the file would not parse), never by editing it directly.
- To answer an open experiment (an entry with no `result`), append a sub-table under its name: `dig-a record SLUG method/experiments.toml --text '[NAME.wave2]
result = "…"'`. An entry is closed once it or any sub-table has a `result`.
- Trial readings (band rereads, test regions) are retired once used: `dig-a retire REF --reason …` for a scratch element, `dig-a retire REF --reading ID --reason …` for a `reread --trial` reading, so coverage, votes and checks do not count them.
- An identity the table states (a row total, group lines, shares to 100, M + V.F. = Tot): `dig-a identity REF "…"`, not a one-off script. Name every identity you checked in the report.
- A trial reading (a band, a rotation, a model you are testing) on settled content uses `dig-a reread REF --trial …`: no doubts are raised, so nothing settled is disturbed. Never close doubts a trial raised in bulk.
- Counting figures per printed line against the text layer (to find a dropped column or row) was measured on 56 settled Indisch tables and is too noisy to keep as a check; count by eye with `view`, or use `check:shape`.
- A sum doubt carries what dig-a tried (R50): `dig-a check` prints `tried:`, `dig-a trace` shows it. Look at the cell it names on the print before anything else: a line that is not a figure (`78!`: the sum counted it as nothing), a look-alike digit (3/8, 1/4, 0/9 …), a digit too many or too few, a line left out or counted twice, a gap carried from the lines below. It is a place to look, never a value to write.
- No single explanation: read the total and its lines close up yourself. Leave the doubt open only with a word on the difference (what you saw, what is left).
- `dig-a explain-sums [BOOK] [--write]` runs the same attempt over a book's open sum doubts.
- Column heads printed again inside a table (a block's own periods under a hemisphere, the years of a second block): give the line role `head` (`dig-a role REF/rNNN --as head`), never leave it as data, where sums would add its years and the export would hand them out as figures. The lines below it, down to the next head line, take its texts as their column heads in the export ([faithful](faithful.md)). A head line that is the first line of the body is the header's lowest level: record it there (`dig-a structure REF --apply`) and drop the row with `--seen`. The refresh list raises both (kind structure, item `period-line`); a script of the book that reads such a line from the rows (iia's tidy_crops.py reads 'periods' lines by content) must read it from the header once it is dropped.
