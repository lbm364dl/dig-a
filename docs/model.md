# What dig-a is

dig-a turns a scanned book into tables and texts, each value with its address on the page. In: a PDF; `dig-a add` registers it and reads nothing. Out: per element, `dig-a export` (`cli.py:cmd_export`) writes a CSV of the values to use, a `.diga.json` and a `.status.csv` (how each cell was settled, its box).

Actors:
- **dig-a**, the tool: reads pages, keeps every change as an event, raises doubts, checks claims, boxes cells, refuses hand-in until `harness.py:_verify` passes, launches agents.
- **Agents**: `claude -p`, one per run (`runner.py:execute`), with dig-a's prompt, `AGENTS.md`, a model from `harness-run.toml` and a run token; `runner.py:gate_check` refuses a change the token does not cover.
- **People**: the coordinator (`CLAUDE.md`) starts runs, relays and commits. A reviewer answers in the viewer (`viewer.py`).

## Stored things

Paths are under `library/sources/<slug>/` unless they start `library/`.

| Thing | What it is | Stored | Owner |
|---|---|---|---|
| book (also called source) | one registered PDF, by its slug | `source.json`, `library/blobs/` | `lib.py` |
| element (also called part) | a thing read on a page: a table, the text, `head`, `footnotes` | `pages/NNNN/<element>/events.jsonl` | `element.py:Element` |
| reading | one reader's rows x columns, never edited; the adopted one is the base | `readings/<id>.json`, `adopt` event | `readers.py` |
| version | count of `adopt`, `correct`, `split_column`, `drop` events | derived | `element.py:CHANGING` |
| address | `slug/pN/element[@version]/row/col` | every event, every export | `lib.py:Ref` |
| doubt (also called issue) | a question on a cell, row or element; `found_by`: who asked | `issue` event, id `iNNN` | `Element.issue` |
| decision | what to use while the doubt stays open: `use`, claims | `decide` event | `Element.decide` |
| claim | evidence for `use` that dig-a checks: `sum:`, `same:`, `rate:`, `ratio:`, `read:`, `untold:`; `person` from the viewer | in `decide` | `settles.py:_check` |
| held cell | `?` for each character the print does not show (`7?6`); a hold writes it, a doubt and a decision | `correct`, `issue`, `decide` | `cli.py:cmd_hold` |
| restored cell | a cell whose open doubt has `use` and claims (a person's too) that hold | derived | `element.py:_restored` |
| cell's box | where it is printed, in permille | `pin.json` beside `events.jsonl`; an agent's: `pinbox` event | `pin.py` |
| item (also called map entry) | `mNNN`: entry, article, table; each element is part of one | `map.jsonl`, `part_of` event | `items.py` |
| coverage | printed lines no element holds; `looked` answers one | derived | `coverage.py` |
| unit | pdf pages given to one run | `harness.toml`, `harness-log.jsonl` | `harness.py:state` |
| run | one launched agent | `library/runs/<slug>/<id>/` | `runner.py:new_run` |

What a printed cell is (figure, keys, marks, brackets) and which part two readings differ in: [printed.md](printed.md).

An element's events fall in the groups of `element.py`'s docstring: `content`, `doubts`, `faithful`, `about it`, `placement`.

Words with several meanings; here, the first:
- held: a cell with `?`; not a line an element holds.
- figure: a printed number; the `figure` event is an illustration.
- claim: the evidence above; not a unit `claimed`.
- unit: a unit of work, not the row role `units`.
- review: the review run.
- trial: `harness run --trial`, a unit run that marks no unit done; not `reread --trial`.

## States of a doubt

From `Element.state()` and `harness.py:_verify`:

| State | In the state | Hand-in | Export |
|---|---|---|---|
| open | `open`, no `decision` | refused | as printed |
| decided | `open`, with `decision` | accepted (refused if its table's sum or rate proves the value); a person is asked | as printed |
| restored | `open`, `use`, claims that hold | accepted while the claims hold | value to use |
| closed | not `open`, with `outcome` | accepted | as it stands |

A decided or restored doubt is open and finished. The outcomes that close a doubt:

| Outcome | Written by |
|---|---|
| `as printed` | `confirm`, the viewer, the review page |
| `not an error` | `confirm` |
| `misprint kept` | `confirm` |
| `other` | `confirm --propose` |
| `corrected` | the cell changed: `fix`, adopt, `move`, `vote` |
| `closes now` | its check holds now, or readings settle it (`first-look`, `typed`) |
| `superseded` | its row dropped, or a new base does not fit it |
| `adopted` | an adopt whose diagnosis covers it |
| `agreed by vote` | `vote`: most readings agree with the cell |
| `not a difference` | `vote`: the readings write the same print otherwise ([printed.md](printed.md)) |

`resettle` gives a new outcome, keeping the old; not after `corrected`, `closes now`, `superseded`, `adopted`. On a restored cell, `closes now` is read as still open.

## States of a unit

From `harness.py:state`:

| State | Reached by (`harness-log.jsonl` event) |
|---|---|
| `todo` | start, `rejected` (keeps `why`), `released` |
| `claimed` | `claimed` |
| `done` | `done` (hand-in passed), or `settled_by` in `harness.toml` |

A `done` unit is up to date when `refresh.py:checklist` is empty; `refresh_claimed` holds it until `refreshed` or `refresh_released`.

## Kinds of run

`runner.py:KINDS`. Models: `harness-run.toml`. Rights: `runner.py:gate_check`.

| Kind | Started by | May change |
|---|---|---|
| `plan` | `harness run SLUG`, plan due | the book: map, units, method |
| `unit` | `harness run SLUG [UNIT]`, `--wave` | its unit's pages |
| `refresh` | `--refresh`, a triage or review task | its unit's pages (dig-a pins, settles arithmetic first) |
| `step` | after each wave (`harness.py:gate`) | the book (its improvement step) |
| `project` | `dig-a project run` | dig-a's code, in its own copy |
| `tool` | `project run --task FILE`; triage, on a copy | every book (a change to dig-a); on a copy, none |
| `judge` | `dig-a judge`, after `project` and `tool` | nothing (a verdict) |
| `comments` | `harness run SLUG --comments` | commented pages |
| `triage` | `harness run SLUG --until-settled` | `runner.py:SETTLES` commands, on free pages of accepted units |
| `review` | each accepted unit (`[review]`) | `SETTLES` commands, on its unit's pages |

## Life of a page

1. Person: `dig-a add` (`source.json`).
2. Plan run: maps the book (`map.jsonl`), tries readers, writes units and method (`harness.toml`).
3. dig-a's runner claims the unit (`claimed`); the unit run reads the page with a reader (`reading`, `adopt`).
4. dig-a: checks and reader disagreements raise doubts (`issue`); the agent's `first-look` closes what sums or a crop settle.
5. Unit run: `fix`, `confirm`, `hold`, `decide`; header, roles, spans, name, item, pins.
6. Unit run: `harness done`. dig-a runs `_verify`: `done` or `rejected`.
7. Review run: settles what its evidence settles; the rest goes to a refresh or a person.
8. Triage run, after dig-a settles arithmetic: settles more, gives tasks to refresh and tool runs, lists the rest.
9. Reviewer, in the viewer: a comment, or a value (`person` claim).
10. Refresh run, when the checklist grows: `refreshed`.
11. `dig-a export`.
