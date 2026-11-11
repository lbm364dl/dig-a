# Harness

Two levels, so no one has to remember the loop.

- **Project harness** (`folio harness`, the same for every book): hands out one unit per agent with its brief, accepts a unit only when checks pass, and after each wave refuses new work until an improvement step is recorded.
- **Book harness** (`library/sources/<slug>/harness.toml`): units, method, brief, what "done" means, wave size.

## How a book harness is built

`folio harness init SLUG` writes a draft whose only unit is `plan`. An agent takes it like any unit and does the survey: map, anchors, layouts, at least two ways of reading tried and measured on real pages, units listed, method and brief written. `folio harness done SLUG plan` accepts it only when the map has entries, every unit has pages, every method named in `[plan] tried` has a measured result in `method/experiments.toml`, and the brief exists. Until then no other unit is handed out.

## How it improves itself

- Every unit's report has a line `harness: …` saying what in the harness, brief or checks was wrong, missing or in the way.
- `folio harness status` lists those lines since the last improvement step.
- `folio harness improve` is refused if reports said something about the harness and neither `harness.toml` nor its brief changed since the wave began, unless `--harness-unchanged-because "…"` says why.
- What should change for every book (this file, the code, `AGENTS.md`) is proposed in the report; the orchestrating session applies it.

| step | command |
|---|---|
| status | `folio harness status SLUG` |
| take a unit | `folio harness next SLUG --by NAME` prints the brief |
| finish it | `folio harness done SLUG UNIT --report FILE --by NAME` |
| between waves | `folio quality SLUG`, read the `harness:` lines, change what they show, try one improvement, `folio harness improve SLUG --what … --result …` |
