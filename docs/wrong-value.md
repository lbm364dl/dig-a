# When a value looks wrong

Do not patch it in your own analysis.

1. `folio trace REF`: how it was read, what happened to it.
2. `folio view REF`: read the print yourself.
3. Then one of:
   - the reading is wrong: `folio fix REF --to … --expect … --seen "…" --reason …`
   - the print says the same: `folio confirm REF --seen "…"`
   - the book is wrong: `folio confirm … --outcome "misprint kept"` and `folio note`
   - cannot tell: `folio flag REF --reason …`
4. `folio stale` your exports and re-export.
