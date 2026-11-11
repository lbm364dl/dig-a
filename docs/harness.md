# Harness

Two levels, so no one has to remember the loop.

- **Project harness** (`folio harness`, the same for every book): hands out one unit per agent with its brief, accepts a unit only when checks pass, and after each wave refuses new work until an improvement step is recorded.
- **Book harness** (`library/sources/<slug>/harness.toml`): written by the agent that did the "decide how" step (`folio harness init <slug>`). Units (one table, one section), the method, the brief, what "done" means, wave size.

| step | command |
|---|---|
| status | `folio harness status SLUG` |
| take a unit | `folio harness next SLUG --by NAME` prints the brief |
| finish it | `folio harness done SLUG UNIT --report FILE --by NAME` (refused, with reasons, until it passes) |
| between waves | `folio quality SLUG`, try one improvement, `folio harness improve SLUG --what … --result …` |

An orchestrator only starts agents with "take a unit from `folio harness next SLUG` and follow it".
