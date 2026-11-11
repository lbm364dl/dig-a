# On disk

```
library/
  readers.toml               outside readers on this machine
  blobs/                     source files by hash (not in git)
  cache/                     page images, OCR (derived, not in git)
  sources/<slug>/
    source.json              identity, origin, facts with their basis
    map.jsonl                what the book holds and where
    anchors.jsonl skims.jsonl   printed page numbers seen / glanced
    notes.md                 one-line lessons, given to every model reading
    method/<section>.toml    how that part is read, and why
    hint-*.txt               hints for readers
    pages/0304/<element>/    events.jsonl, readings/, evidence/
```

`FOLIO_HOME` points at a library elsewhere.
