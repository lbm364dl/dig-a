# Working with a folio library

You are using documents that other agents and people also rely on. What you
read, doubt and correct stays in the record under your name. `README.md` has
the commands; these are the rules.

## Finding things

1. `folio sources`, then `folio status <slug>`: what the book is and what has been read.
2. `folio map <slug> --grep …` and `folio find <slug> "regex"`. The map and the
   text layer are rough OCR: search loosely, and treat a hit as a place to
   look, not as what the page says.
   A bare scan has neither. Start with `folio sheet` over the first and last
   pages to find the contents pages, read them (`folio read … --as contents`)
   and turn them into the map (`folio map-from`). Then `folio page` /
   `folio map-resolve` find the PDF page of a printed page number, and
   `folio ocr` makes a range of pages searchable.
3. Read only the pages you need. If you learn where something is (from a
   contents page, an index), record it with `folio map-add … --basis`, so the
   next agent does not search again.
4. Printed page numbers and PDF page numbers differ. References use PDF pages.
   Record a pair only when you have seen it (`folio anchor`); never extend an
   offset to other pages.

## Reading

Before reading more than a page or two of a book, read [docs/working-a-book.md](docs/working-a-book.md).


* Before reading a page with the model, look at it (`folio view`) and give the
  reader a `--hint`: the columns, the panels, what to ignore. Read a region
  (`--box`) when a page holds several tables or is too dense to read whole.
* After a first reading, always run `folio check`. For anything you will
  depend on, take a second reading (`folio reread`) and settle what it raises.
* When a book teaches you something that will help the next reader (how
  thousands are printed, how panels repeat), add it with `folio notes --add`.
  Notes are passed to every later model reading of that book. Keep them about
  the book: no page-specific values.

## When a value looks wrong

This is the point of the system. Do not patch the value in your own analysis.

1. `folio trace <ref>`: how the value was read, what has happened to it, who else doubted it.
2. `folio view <ref>`: open the crop and read the print yourself.
3. Then one of:
   * the reading is wrong → `folio fix <ref> --to … --expect <current> --seen "<what is printed>" --reason …`
   * the print says what the record says → `folio confirm <ref> --seen …`
     (use `--outcome "misprint kept"` and `folio note` when the book itself is wrong:
     the record is what is printed, not what should have been)
   * you cannot tell → `folio flag <ref> --reason …` and say so; an open doubt is useful, a guess is not.
4. `folio stale <your exports>` and re-export what moved.

## Rules

* **Arithmetic and disagreement say where to look, never what to write.** A
  correction needs `--seen`: what you literally saw on the page.
* **Never edit files under `library/sources/` by hand,** and never edit an
  export. Everything goes through the commands, which append.
* **Use `--expect`** when fixing, so a correction made on a stale view is refused.
* **Say who you are** (`--by`, or `FOLIO_BY`): model and, if any, the person you work for.
* **Keep addresses with the data.** When values leave folio, the `_ref` column
  goes with them, into whatever is derived.
* **Do not claim more than was checked.** A table whose sums close has
  consistent figures; its labels, and cells no sum touches, are unverified.
