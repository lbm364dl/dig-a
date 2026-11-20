# dig-a

**dig-a** — **DIGitize Anything**, pronounced like the verb *dig*.
*From scanned pages to structured data, traced to the print.*

You have the scans: statistical yearbooks, old reports, dictionaries, a math book. dig-a turns them into
structured, checkable data: tables with their printed headers, footnotes and units, maps, formulae and
text. Every figure keeps an address back to the cell on the page it was read from, so anyone can check it
against the print. Agents read a book only where needed, doubt what does not add up, and repair a wrong value
at its source; the repairs are kept, so a transcription improves with use.

Formerly *folio*: the `folio` command and `import folio` still work for a while.

- **Read on demand.** Registering a book reads nothing.
- **Nothing overwritten.** Content is derived from a log of readings, corrections and doubts.
- **Every value has an address**, e.g. `iia-1938-39/p304/crops/r009/c01`.
- **No fixed method.** Each book, and each part of one, is read the way that suits it.

| | |
|---|---|
| [AGENTS.md](AGENTS.md) | rules every agent follows |
| [docs/method.md](docs/method.md) | choosing how to read a book |
| [docs/commands.md](docs/commands.md) | the commands |
| [docs/readers.md](docs/readers.md) | ways of reading a page |
| [docs/library.md](docs/library.md) | where the extractions live (not in this repository) and how to get them |
| [docs/disk.md](docs/disk.md) | what is on disk |
| [docs/everything.md](docs/everything.md) | what counts as done for a page |
| [docs/harness.md](docs/harness.md) | running a book: units, checks, the improvement step |
| [docs/limits.md](docs/limits.md) | known limits |
| [docs/online.md](docs/online.md) | the viewer online for reviewers |

Tests: `.venv/bin/python -m pytest`
