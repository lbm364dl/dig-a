# What the maintainer asked for

Standing requests from the person who runs folio. A project step reads this before the complaints, and an agent changing tools or briefs checks its change against it. When one is done, set its status and say where it lives; never delete a line.

Status: **open**, **partial**, **done** (with where).

## Extraction

| # | Request | Status |
|---|---|---|
| R1 | The extraction is faithful to the print, structure included: header levels, headings across the table, figures printed across two columns, row roles. Clean, reusable tables are a later, separate step with its own provenance. No rule may resolve the print (e.g. French "centred goes to brut"). | partial: data model, syntax, checks and export done in project step 12 (docs/faithful.md, `folio structure/role/span/header`); viewer draws it (printed header, row roles, spans; R15); book backfill open. Next project step: `structure --propose` must start from the printed head (head elements, header words above the first row, levels) and propose roles, subtotals and spans reliably; on 30 showcase pages it was never usable as a draft and every header was typed by hand |
| R2 | Everything printed is traced to its place on the page: every figure, label, column header and note has a box. | partial: `folio pin` (figures, labels, taux, header cells: recorded header, else column names); notes open |
| R3 | Nothing printed is silently left out: printed lines that no element holds are flagged (`check:unclaimed`), after a second, closer look so OCR slips are not raised. | partial: second look in `folio pin` (crops at 500 dpi, lines matched to cells, other elements, prose, heads; docs/commands.md); settled lines drawn grey |
| R4 | Find the page's parts before reading them (layout models), as a primitive agents use or override. | done: `folio layout` (step 11) |
| R5 | Word-level OCR with boxes runs on every page, whatever model an agent reads with. | partial: `folio ocr`; not yet adopted by every book (`word_ocr`) |
| R6 | Capture everything printed: titles, units, footnotes, marks, margins. | done: AGENTS.md, `folio coverage` |
| R7 | When a scan is illegible, look for a better copy before holding digits. | done: practice (Mulhall 1903 copy) |

## Review

| # | Request | Status |
|---|---|---|
| R10 | A viewer showing the raw scan beside the result for every book and kind of element, with first reading against settled. | done: `folio viewer` |
| R11 | Viewer boxes sit exactly on the print at any zoom, and the scan stays sharp when zoomed. | done: ink-fitted boxes, hi-res crops |
| R12 | The result table fits its panel at first (no scrollbars when possible), then zooms and pans. | done: viewer redesign |
| R13 | Dragging the scan stops when the button is released, anywhere. | done: viewer redesign |
| R14 | Page list hidden until asked for; calm, legible UI; hover texts in plain words, no internal codes. | done: viewer redesign, tooltips |
| R15 | Column headers are drawn and linked on the scan like cells. | done: `pin` boxes header cells; the viewer draws the printed header in the table (viewer.html `headHtml`), a header cell and its teal frame select each other, a header hover lights its columns' cells, a cell hover its pin box |
| R17 | One place in the viewer listing everything to review across all books: my comments and their answers, open doubts, held digits, misprints kept, printed lines no cell holds. Well structured (grouped, filtered, counted), each item one click from its spot on the scan, without having to remember which book it is in. | done: viewer **Review** (top bar, key `r`) over `/api/review` (cached per element and per book by file signatures): tabs Comments (status, author, answers inline, new answers since last look), Open doubts (by `found_by`, decided meanwhile), Held digits (value used meanwhile), Misprints kept, Printed not held (open check:unclaimed doubts and strong pink lines nobody settled); grouped by book then page, search, book filter, newest or by page; a click opens the cell through `#slug/pNNN/el/row/col`, Esc comes back |
| R19 | A comment left in the viewer reaches an agent without the maintainer handing it over, and comes back answered. | partial: viewer **Send to agent** (Comments tab, Review, "Save and send") appends a `send` event; `folio comments --queued [BOOK] [--json]` lists sent comments with no answer since, for a watcher to dispatch; sending an answered one again means look again. Also the AGENTS.md rule (book agents read and answer comments on their unit's pages); the coordinator dispatches the rest. Open: `harness next` and `done` should show open comments on the unit's pages, and a project step should list tool comments |
| R18 | Comments can be made on any existing box (cell, table, header, region, pink line), and edited or deleted. | done: viewer right-click, Edit and Delete in the Comments tab |
| R16 | The viewer fits the screen, with no overflow right or down. | done (re-check if reported again) |

## How the work is run

| # | Request | Status |
|---|---|---|
| R20 | No hard-wired pipeline: each book or section gets its own method, chosen from a trial. | done: docs/method.md |
| R21 | The harness improves itself: recurring complaints are fixed first, not each agent's own unit. | done: complaints ledger and gate |
| R22 | Agents learn from other books (`folio lessons`). | done |
| R23 | Improvements an agent spots are tried and measured, not just listed. | done: AGENTS.md |
| R24 | Agents that fix or build tools run on Opus; unit runs stay on Sonnet. | done: coordinator practice |
| R25 | Docs are short and split by topic. | done: docs/ |
| R26 | Measures must be honest: a reading score pairs rows by label, a failed first try is not counted as skipped rows. | partial: label pairing done; failed tries still counted |
