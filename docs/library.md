# The library: where the extractions live

The repository holds dig-a itself: the code, the docs, the tests. The **library** (the books, their extractions, the agents' runs) is not in
the repository. It is a folder on disk that dig-a reads and writes, and its shared copy is in Nextcloud.

| What | Where |
|---|---|
| dig-a (code, docs, tests) | this repository |
| The library: `sources/<book>/` (readings, every decision with its history, units, checks), `runs/` (agents' reports and transcripts), `blobs/` (the source PDFs, by content), `readers.toml`, `progress.jsonl`, `project-log.jsonl` | a folder on disk, `library/` beside the code by default; shared copy in Nextcloud (CSIC SACO): `agents/dig-a-library/library/` |
| Exports and comparisons (`exports/`) | Nextcloud: `agents/dig-a-library/exports/` |
| The online site's store (page images, comments, reviewers' answers) | Cloudflare R2 (`dig-a publish --live`, docs/online.md) |
| `library/cache/` (renders, OCR words) | on disk only; dig-a rebuilds it |

## The commands

- `dig-a library list --at AT`: what is shared, who pushed each book and when, and how it stands here.
- `dig-a library pull BOOK … --at AT [--shared]`: a book's extraction and runs, and its PDF; `--shared` also the library's own files
  (readers.toml, progress, project log), filling only what is missing here.
- `dig-a library push BOOK … --at AT [--shared] --by NAME`: send a book back.
- AT is the shared place: a folder synced by the Nextcloud desktop client, or an rclone remote such as `saco:agents/dig-a-library`
  (or set `DIGA_LIBRARY_AT`). The shared copy holds one archive a book (`books/BOOK.tar.gz`, `runs/BOOK.tar.gz`), the PDFs in
  `blobs/` and a `manifest.json`: Nextcloud takes each file as one upload, and a library is tens of thousands of small files.
- One owner per book is checked: a push is refused when someone else pushed the book since you last pulled it, a pull when the book
  here has work not pushed yet. `--force` overrides; what a pull replaces is kept in `library/.replaced/`.

## Getting the library by hand

1. Ask the maintainer for access to the Nextcloud folder `agents/dig-a-library`.
2. Copy it beside the code (`library/`), or anywhere and point dig-a at it with `FOLIO_HOME=/path/to/library` (or `DIGA_HOME`).
   - With the Nextcloud desktop client: sync that folder.
   - With rclone (a WebDAV remote for the server): `rclone copy REMOTE:agents/dig-a-library/library library`.
   - Only the books you work on are needed: `rclone copy REMOTE:agents/dig-a-library/library/sources/BOOK library/sources/BOOK`, plus
     `readers.toml` and the book's PDF in `blobs/` (its name is the `sha256` in `sources/BOOK/source.json`).

## Sending work back

- **One owner per book at a time.** Nextcloud keeps files, it does not merge them: two people changing the same book at once overwrite
  each other's events. Agree who works on which book.
- Copy the book back without deleting anything: `rclone copy library/sources/BOOK REMOTE:agents/dig-a-library/library/sources/BOOK`
  (never `rclone sync`; the desktop client does the same by itself).
- A new book's PDF goes to `blobs/` under its content name (`dig-a add` puts it there).
- Runs are kept under `runs/BOOK/RUN/`; copy them back with the book, so the harness and `dig-a cost` see them.

## Why not in git

The library is about 61,000 files and grows by thousands a day; with its page crops and the agents' transcripts it is several GB.
In git it made the repository slow to clone and every agent's work a commit. dig-a's own records already keep the full history of
every value (nothing is overwritten: docs/disk.md), so git added no history the library does not have.
