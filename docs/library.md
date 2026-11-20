# The library: where the extractions live

The repository holds dig-a itself: the code, the docs, the tests. The **library** (the books, their extractions, the agents' runs) is not in
the repository. It is a folder on disk that dig-a reads and writes, and its shared copy is in Nextcloud.

| What | Where |
|---|---|
| dig-a (code, docs, tests) | this repository |
| The library: `sources/<book>/` (readings, every decision with its history, units, checks), `runs/` (agents' reports and transcripts), `blobs/` (the source PDFs, by content), `readers.toml`, `progress.jsonl`, `project-log.jsonl` | a folder on disk, `library/` beside the code by default; shared copy in Nextcloud (CSIC SACO), `agents/dig-a-online/`, one archive a book (`dig-a library`) |
| Exports and comparisons (`exports/`) | Nextcloud: `agents/dig-a-online/exports.tar.gz` |
| The online site's store (page images, comments, reviewers' answers) | Cloudflare R2 (`dig-a publish --live`, docs/online.md) |
| `library/cache/` (renders, OCR words) | on disk only; dig-a rebuilds it |

## How we work

- Each person works in a library on their own computer: agents read and write many small files at once, which a synced folder
  cannot take. The shared copy in Nextcloud (`agents/dig-a-online`) is kept up to date by dig-a itself:
  - once, tell your library where the shared copy is: `dig-a library at FOLDER` (a folder the Nextcloud desktop client syncs) or
    `dig-a library at REMOTE:agents/dig-a-online` (rclone);
  - from then on, every run on a book that is accepted, and every `publish --live`, pushes that book in the background (only what
    changed is sent; `runs/library-push.log` says what went);
  - `dig-a library pull BOOK` the first time you work on a book, and whenever you want someone else's latest.
- One owner per book at a time: a push that would overwrite someone else's newer work is refused (and logged), never forced by itself.

## The commands

- `dig-a library list --at AT`: what is shared, who pushed each book and when, and how it stands here.
- `dig-a library pull BOOK … --at AT [--shared]`: a book's extraction and runs, and its PDF; `--shared` also the library's own files
  (readers.toml, progress, project log), filling only what is missing here.
- `dig-a library push BOOK … --at AT [--shared] --by NAME`: send a book back.
- AT is the shared place: a folder synced by the Nextcloud desktop client, or an rclone remote such as `saco:agents/dig-a-online`
  (or set `DIGA_LIBRARY_AT`). The shared copy holds one archive a book (`books/BOOK.tar.gz`, `runs/BOOK.tar.gz`), the PDFs in
  `blobs/` and a `manifest.json`: Nextcloud takes each file as one upload, and a library is tens of thousands of small files.
- One owner per book is checked: a push is refused when someone else pushed the book since you last pulled it, a pull when the book
  here has work not pushed yet. `--force` overrides; what a pull replaces is kept in `library/.replaced/`.

## By hand, without dig-a

The shared copy is archives, not loose files: `books/BOOK.tar.gz` (the book's `sources/BOOK`), `runs/BOOK.tar.gz` (its `runs/BOOK`),
`blobs/SHA256.pdf`, `shared.tar.gz` (readers.toml, progress, project log, answers, the maintainer's overrides), `runs/_project.tar.gz`
and `manifest.json`. Unpacking one by hand works, but a copy sent back by hand skips the one-owner check: use `dig-a library push`.

- `push` and `pull` are refused inside a harness run (an agent never swaps a whole book).
- `pull --shared` adds to the logs here (progress, project log, overrides) the lines they lack; other files here are kept.
- `library/geo` (gazetteer data with its own licences) is not in the shared copy.

## Why not in git

The library is about 61,000 files and grows by thousands a day; with its page crops and the agents' transcripts it is several GB.
In git it made the repository slow to clone and every agent's work a commit. dig-a's own records already keep the full history of
every value (nothing is overwritten: docs/disk.md), so git added no history the library does not have.
