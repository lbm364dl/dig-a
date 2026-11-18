# Questions to the library (R55)

The library is asked questions the way a wiki is: "what area does IIA's *Kouang-Toung* mean, and which polygon is it?". An answer is built from the books first, then outside sources, every claim traced, what stays open said plainly. It is kept and reused. Worked example: [queries/iia-polities-trial.md](queries/iia-polities-trial.md) (six IIA 1938-39 records).

Status (2026-11-13, R55 step 1): built and used. What exists:

| piece | where | command |
|---|---|---|
| definition pages of IIA 1938-39 | Table 1 (pdf 40-54 even), Introduction I and V (pdf 7, 8, 18, 19), section title (39), end notes (1051-1058) | read as elements; `method/definitions.toml` |
| coverage notes | `library/sources/<slug>/coverage.jsonl` | `dig-a coverage-note BOOK [--backfill] [--confirm/--reject cvNNN] [REF --add …]` |
| gazetteer | `library/gazetteer/entries.jsonl` | `dig-a gazetteer NAME [--date] [--book]`, `--put FILE`, `--show ID` |
| geodata | `library/geo/` (CShapes 2.0, CC BY-NC-SA: private, never published, out of git; README) | `geo.area_check` |
| answers | `library/answers/<id>.jsonl` (versions) + `<id>.md` | `dig-a ask "Q" --ref REF [--json]`, `--answer FILE`, `--stale`, `--list`, `--show ID`, `--template` |
| viewer | `/api/element` → `answers`, `coverage`; `/api/answer?id=`, `/api/answers` | |
| refresh item | `coverage`: footnotes that speak of a territory with no coverage note (checklist 4) | `harness refresh-list` |

How to answer a question (agent or maintainer):

1. `dig-a ask "QUESTION" --ref BOOK/pN/EL/rNNN --json`: the record, its footnotes and coverage notes, the name in the same book (running text and footnotes first), in other books, gazetteer entries with their area check, earlier answers.
2. Missing a unit: write a gazetteer entry (`--put`; refs are checked, the area check is computed).
3. Write the answer as JSON (`dig-a ask --template`): claims each citing the print (`slug/pN/el/rNNN[/col]`, `fn:slug/pN/footnotes/rNNN`, a bare page `slug/pN` for a page no element holds) or an outside source; `open`; `gaps` (scope `book` or `dig-a`).
4. `dig-a ask --answer FILE --by NAME`: refused when a claim cites nothing or a cite does not resolve; files each gap as a complaint (the same words again count as the same complaint seen again).
5. `dig-a ask --stale` after changes: redo the changed part and store again (a new version with `changed`).

Coverage-note backfill (`--backfill`): deterministic, from the footnote's words (Y compris / Non compris / incl. / excl. / Includes / Excluding / Frontières de / depuis / à partir de); run-on footnote lines are split at their keys; applies to the cells and rows on the same page that carry the mark (a key column, `*` in a label, a key set aside beside a figure, with the column's year). `about`: `area` (a place) or `content` (a product, part of a figure). Status `proposed` until an agent confirms it.

## Where answers come from, in order

1. **The record**: its row, label, keys beside figures, footnotes, the table's head.
2. **The same book elsewhere**: introductory definitions, summary tables (e.g. IIA Table 1 area and population, with `*` "Frontières de 1937"), end notes per country, the same name in other tables. *In the trial this held almost every answer, and none of it was extracted.*
3. **Other books** in the library: the same name in other years and publishers, and how they group it (French trade 1928: "Togo et Cameroun"; FAO 1949: "Germany (1937 area)", Saar apart).
4. **Outside**: a historical boundary dataset (CShapes 2.0 for states and dependencies 1886-2019; GADM for today's subdivisions to build older units), Wikipedia or atlases for dates. Cited by name, version, feature id.

## What the library should hold so questions can be answered

| missing | what it is | in the trial |
|---|---|---|
| **coverage notes as structure** | a footnote or note that defines an area ("Y compris la Sarre", "Non compris la Birmanie", "Frontières de 1937", "à partir de 1933 … Haute-Volta") recorded as `{applies_to: row/cells/years, includes, excludes, from, to, cites}` | every one of the six answers turned on such a note; keys beside figures (`6)` from 1936 only) were set aside, not linked |
| **definition pages read** | introductions, summary area tables and end notes are extracted like tables, not skipped as prose | IIA Table 1, Intro, end notes: unread |
| **gazetteer of names by date** | `library/gazetteer/`: printed name (as printed, per book and language) → unit id → date range → area (book's km² with its ref) → polygon (dataset, version, feature id, or a recipe) | rebuilt by hand six times |
| **cross-book links** | the same unit in several books, with how each one groups or bounds it | found by searching labels |
| **geodata, with licences** | `library/geo/`: small openly licensed sets (Natural Earth, GADM extracts, our own map polygons) with source and licence; CShapes 2.0 (CC BY-NC-SA) kept for private research use, never published, out of git (maintainer, R55) | CShapes used from scratch space |
| **our maps with dates** | map polygons carry `map_date` (Hertslet: 1894, 1895); a query must refuse a polygon whose date does not fit | Hertslet's German Kamerun 1895 ≠ French mandate 1922 |

## The area check (tried, kept)

The book's own printed area against the polygon's area. In the trial: Germany 0.03 %, Czechoslovakia 0.08 %, Poland 0.07 %, French Cameroun 1.0 %, AOF union 1.7 %, India 3.8 %. Under ~0.5 % = same territory; a few % = same unit, other survey or edges; more = wrong unit or date. Every answer that picks a polygon runs it and states the result.

## The command and the stored answer

`dig-a ask "QUESTION" [--ref BOOK/pN/ELEMENT/rNNN]` (an agent runs it; the maintainer may type it).

- The agent gathers in the order above, writes an answer, and stores it.
- Stored under `library/answers/<id>.jsonl` (one event per version; `<id>` from the first record and the question), rendered to `library/answers/<id>.md` for reading:
  - `question`, `asked_by`, `at`
  - `records`: refs of the cells/rows asked about (`_ref`)
  - `claims`: each `{text, cites: [ref | outside source], confidence}`; book cites use the [citations](citations.md) targets (`fn:1@p320`, `p1056` page, `p320/crops/r021`), so the viewer can link each one
  - `polygon`: `{dataset, version, feature ids, valid_from/to, recipe if built, area_check}`
  - `open`: what stays uncertain
  - `depends_on`: every ref and gazetteer entry used, with the version seen
- The viewer shows an answer beside the record it is about (a chip on the row), and each cite opens its page.

## Reuse and revision

- A new question first looks for answers and gazetteer entries for the same unit and date; it builds on them, it does not redo them.
- An answer is **stale** when anything in `depends_on` changed (a corrected cell, a reread footnote, a new gazetteer entry for that name). Staleness is listed like accepted units under the refresh rule ([R51](requests.md), `harness refresh-list`): the answer is re-checked, only the changed part redone, and the new version records what changed. Old versions stay.
- A gazetteer entry written by an answer is reused by every later answer; corrected once, it marks its answers stale.

## A recurring question becomes a capability

The same loop as complaints ([harness.md](harness.md)):

- Each answer ends with a `gaps:` line: what the library lacked (an unread definitions page, a note not linked, no polygon for the unit). It is filed as a complaint with the book, or with dig-a when it holds across books.
- A gap that recurs becomes work: a book step (read the definitions pages of that book), or a project step (coverage notes as structure, a gazetteer command, an area check).
- A question asked several times in one shape ("which area is record X") becomes a command over all records of a book: e.g. `dig-a ask --all-rows BOOK/TABLE` proposes the gazetteer entry for every label not yet covered, leaving doubtful ones open for a person.
- What reaches existing extractions: a new structure (coverage notes, gazetteer links) is a refresh item for accepted units, listed by `harness refresh-list`, so older books catch up and are not left behind.

## First steps, smallest first (done 2026-11-13)

1. Done: IIA 1938-39 Table 1, Introduction I and V, end notes as elements (36 vlm calls).
2. Done: coverage notes, backfill (IIA 1938-39: 99, FAO 1949: 63), refresh item `coverage`.
3. Done: `library/gazetteer/` with the six trial units; `dig-a gazetteer`.
4. Done: `dig-a ask`, the six trial answers stored; viewer JSON (`answers`, `coverage`). The chip is the coordinator's (viewer_page/).
5. Done: `library/geo/` with CShapes 2.0 (private, see its README). Not done: GADM extracts, building polygons (Kwantung), unions by command (c008), map dates on book maps (c010).
