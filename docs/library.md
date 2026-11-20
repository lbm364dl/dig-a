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

## Getting the library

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
