# dig-a

**dig-a** — **DIGitize Anything**, pronounced like the verb *dig*.
*From scanned pages to structured data, traced to the print.*

You have the scans: statistical yearbooks, old reports, dictionaries, a math book. dig-a turns them into
structured, checkable data: tables with their printed headers, footnotes and units, maps, formulae and
text. Every figure keeps an address back to the cell on the page it was read from, so anyone can check it
against the print. Agents read a book only where needed, doubt what does not add up, and repair a wrong value
at its source; the repairs are kept, so a transcription improves with use.

The commands are `dig-a` and `diga`, the Python package is `diga`, settings use `DIGA_*` environment variables, and exports carry a `.diga.json` provenance sidecar.

- **Read on demand.** Registering a book reads nothing.
- **Nothing overwritten.** Content is derived from a log of readings, corrections and doubts.
- **Every value has an address**, e.g. `iia-1938-39/p304/crops/r009/c01`.
- **No fixed method.** Each book, and each part of one, is read the way that suits it.

## Installation (CPU & GPU)

Requires Python 3.10+.

```bash
# Core CLI and local viewer
pip install -e .

# CPU / ONNX inference (zero PyTorch, zero CUDA)
pip install -e ".[cpu]"
dig-a models download --preset cpu

# GPU / custom neural models (DigaLayoutNet, DigaRestoreNet, DigaCellNet, DigaVLM, DigaSuite)
pip install -e ".[ml]"
dig-a models download --preset gpu

# Training and fine-tuning extras
pip install -e ".[ml,train]"
```

Run `dig-a models status` to see which local readers and weights are available; pre-trained weights are hosted on [Hugging Face Hub (`lbm364dl/dig-a-models`)](https://huggingface.co/lbm364dl/dig-a-models) and fetched automatically via `dig-a models download`. See [docs/custom-models.md](docs/custom-models.md) for the custom neural suite, benchmarks, and serving setup.

## Quickstart

```bash
# 1. Register a scanned PDF (reads nothing yet)
dig-a add scan.pdf --slug my-book --from "Archive shelf 12"

# 2. Read a table on PDF page 12 and pin cells to the print
dig-a read my-book/p12 --as tbl --kind table
dig-a pin my-book/p12/tbl --from-reading

# 3. Inspect, review side-by-side against the scan, or export CSV
dig-a show my-book/p12/tbl
dig-a viewer
dig-a export my-book/p12/tbl --out tbl.csv
```

## Documentation

| | |
|---|---|
| [docs/model.md](docs/model.md) | what dig-a is: its parts, states, runs and the life of a page (read first) |
| [AGENTS.md](AGENTS.md) | rules every agent follows |
| [docs/method.md](docs/method.md) | choosing how to read a book |
| [docs/commands.md](docs/commands.md) | the commands |
| [docs/readers.md](docs/readers.md) | ways of reading a page |
| [docs/custom-models.md](docs/custom-models.md) | local neural models (`DigaRestore`, `DigaCellNet`, `DigaVLM`, `DigaSuite`), benchmarks, and flywheel |
| [docs/library.md](docs/library.md) | where the extractions live (not in this repository) and how to get them |
| [docs/disk.md](docs/disk.md) | what is on disk |
| [docs/everything.md](docs/everything.md) | what counts as done for a page |
| [docs/harness.md](docs/harness.md) | running a book: units, checks, the improvement step |
| [docs/limits.md](docs/limits.md) | known limits |
| [docs/online.md](docs/online.md) | the viewer online for reviewers |

Tests: `pytest` (see [LICENSE](LICENSE), MIT).
