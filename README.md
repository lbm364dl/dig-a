# folio

Makes a PDF usable by agents: they find their way through it, read only what
they need, and when a value is wrong they trace it to the page and repair it
there. Repairs are kept, so a transcription improves with use.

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
| [docs/disk.md](docs/disk.md) | what is on disk |
| [docs/everything.md](docs/everything.md) | what counts as done for a page |
| [docs/harness.md](docs/harness.md) | running a book: units, checks, the improvement step |
| [docs/limits.md](docs/limits.md) | known limits |
| [docs/online.md](docs/online.md) | the viewer online for reviewers |

Tests: `.venv/bin/python -m pytest`
