# Owning a table

One agent takes one table (the pages it runs over) from unread to settled.
The commands do the mechanical part; the agent supplies what they cannot:
looking at the page, noticing that a layout differs, deciding which reading is
right, and writing down what the next agent should know.

## The procedure

1. **Look first.** `folio view <slug>/p<N> --dpi 95` for each page of the table.
   Count the figure columns, note where the labels are (left or right), and
   anything odd: a country printed on two lines, a block that repeats headings,
   a page that is a two-page spread.

2. **Read your pages.** For a run of pages with one layout:

   ```bash
   folio batch <slug> FIRST LAST --as <name> --number-columns \
       --hint-file library/sources/<slug>/hint-<kind>.txt \
       --hint-even "left-hand page: N figure columns …" --hint-odd "right-hand page: M figure columns …"
   ```

   It takes readings until two agree on the table's shape, compares the rest
   with one of those, takes another reading where they disagree, and lets a
   majority of three settle a cell. It prints one line per page. If your pages
   are not like the hint, write your own hint: do not force it.

3. **Judge each page.** `folio issues <slug> | grep p<N>` and, for the rows in
   doubt, `folio readings <ref> --rows r037:r043` (all readings side by side)
   and `folio view <slug>/p<N> --box … --dpi 180` (the page itself).
   * The majority shape can be the wrong one (two readings merging a two-line
     entry that a third kept apart). If another reading is better,
     `folio adopt <ref> <reading> --reason …`, then `folio recompare <ref>`.
   * A block where two readings say one thing and two another is a slide:
     only the page decides. Read the crop, then
     `folio confirm <ref> --rows A:B --seen "…" --outcome "as printed"` if the
     content is right, or `folio fix` the cells that are not.
   * Element-level doubts ("does not have the same rows") are usually heading
     lines or a merged entry in the other reading: once you have checked that,
     `folio confirm <ref> --issue iNNN --outcome "not an error" --seen …`.

4. **Check a sample that nothing flagged.** Three readings by one model agree
   on their shared mistakes. Pick two or three rows per page that have no
   doubt, crop them, and compare. If you find an error there, say so in your
   report: it means agreement on this kind of page cannot be trusted.

5. **Leave it better.** `folio notes <slug> --add "…"` for anything about the
   book that would have saved you time. Improve the hint file if your pages
   showed it to be wrong or incomplete. `folio map-add` the table with its pdf
   pages.

6. **Report**: pages done, cells corrected and how they were found, doubts
   left open and why, what you could not read, what you changed in hints or
   notes, roughly how many model calls and page views it took.

## What the first table (wheat, IIA 1938-39) taught

* Left-hand pages: labels at the left, 10 figure columns. Right-hand pages:
  labels at the right, 11 figure columns. Telling the reader the count, and to
  name columns c01…, stopped it inventing 23 columns.
* A country printed on two lines (Argentina a) and b), États-Unis a) and b))
  is two rows. Readings often merge them; prefer the reading that does not.
* On right-hand pages the labels are far from the first figures and the page
  curves: readings slide the production block by one country in about half
  the runs. The vote ties (2 against 2) and leaves it open, as it should.
* A reader may repeat the next row's figures on a row that prints "..."
  (Burma took China's production). The placement check caught it.
* Labels differ between readings in footnote keys, accents and dots; these are
  not counted as differences. Real label errors still need a look.
* Totals are rounded by the book's own rules (see its p. 263): they do not
  equal the sum of the rows, so the sum check says nothing here.

## Rules that do not bend

* Never edit files under `library/sources/` by hand; never write a figure you
  have not seen on the page; `--seen` is what is printed, not what you expect.
* Take turns on the GPU through the lock in `library/readers.toml` if you use
  a local reader.
* Work only on your own pages. Do not commit; the session that started you does.
