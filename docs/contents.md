# Contents pages and indexes (R71)

A contents page is the book describing its own structure. dig-a keeps it as a table and also records what each line is.

## What is stored

| Where | What |
|---|---|
| columns | `label` (number or letter printed before the title), `title` (as printed, with markup), `page` (as printed); any other printed column (a former number) is kept between label and title under its printed head |
| reading row `line` | `role`, `level` (entries), `leaders` (dots printed up to the page number) |
| reading row `role` | its role as a table row: `section` (heading with no page), `note` (not an entry); entries with a page are data rows |
| event `entry` | a correction of what a line is (wins over the reading) |

- Roles: title, column-head, entry, continuation, note, footnote, running-head, page-number, signature, other
- Levels: part, chapter, section, subsection, group, table, subtable, figure, appendix, term, subterm, other

## What is derived (never stored)

| Thing | Rule |
|---|---|
| parent | the nearest entry before it of a higher level; a continuation line ("… (concluded)") brings back its section |
| pdf page of a printed number | seen there (anchor, glance); or between two seen pages with the same offset; or carried past the last seen page |
| not placed, with why | offsets around it differ (a gap in the scan), another series in between (roman front matter), past the end of the scan |
| element | for a table, subtable or figure: the element on that page naming its number, else its title |
| seen pages used | only those in the book's rising run: a seen number that breaks it (a glance reading '1065' as '65') is left out |
| kind | `contents` when the list is in page order, `index` when its page numbers go back often; told by the list, never by the element's name |
| link check | list runs backwards (not for an index), the page holds another table, page cell not a number, a table with no page where others have one |

## Commands

- `dig-a read SLUG/pN --as contents --contents` / `dig-a reread REF --contents [--adopt REASON]`: read line by line (vision model, prompt `contents-1`)
- `dig-a contents SLUG`: the book's contents and index elements, which are still plain tables, pages a glance called contents
- `dig-a contents REF [--open] [--json]`: lines, hierarchy, links, check
- `dig-a contents REF/ROW --as ROLE [--level LEVEL]` (`--as -` takes it back)

## Viewer

`/api/element` → `contents`: `{kind, structured, entries[], tree[], problems[], furniture[], counts}`.
An entry: `row, role, level, depth, parent, label, title, page, pages, leaders, box, box_how, boxes, links[]`;
a link: `printed, pdf, how, basis, element, name, also, why`. A page number opens its page, or the table it names.

## Trial (FAO 1949 pdf 2, reading of 2026-11-13, nothing stored)

| | |
|---|---|
| lines | 143 (134 entries: 14 section, 102 table, 15 subtable, 3 group) |
| page numbers | 121: 79 placed on a pdf page (50 seen there), 48 linked to the table they name |
| not placed | 42: 34 past the end of the scan (169 pdf pages), 7 in the gap between pdf 4/6 and 21, 1 among the roman pages |
| check | 0 problems |

## Judged (2026-11-15, run 20261115T141529-judge-d119): keep in dig-a

Three faults it found, fixed with tests: a "register" taken for an index by its name (Indisch's is in page order); one misread glance
placing pages (IIA pdf 1065); another printed column lost on re-reading (Indisch "vorig no": `reread --contents --adopt` refuses).

## Not done
- `known_pages` does not use the map's resolved pages (`map-resolve`); where both place a page they agree (FAO 53/54, Indisch 726/730).

- No hand-in requirement: an accepted unit with a plain contents table is not failed (`dig-a contents SLUG` lists them).
- Cell pins come from `pin` as for any table; boxes fall back to the reading's line box.
- The map (items) is not written from the entries.
