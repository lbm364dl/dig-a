# Working a book

Every book is a different story, and so is each part of one. A clean
born-digital report, a 150 dpi scan curved at the binding, a ruled table with
totals and a dot-leadered list need different ways of being read. folio does
not prescribe one. It gives an agent the means to try ways, see which is good
enough for these pages, and leave the choice and the evidence where the next
agent will find them.

What is fixed is only what makes the result trustworthy whatever the method:
readings are kept, nothing is overwritten, a correction says what was seen on
the page, a doubt stays open until someone settles it, and every value can be
traced.

## Before reading much: decide how

1. **Look.** `folio sheet`, `folio view`. What kind of pages are these? Text
   layer or bare scan, flat or curved, ruled or not, do tables state totals,
   does one table run over facing pages?
2. **Read the book's own file**, `library/sources/<slug>/method.md`, if there
   is one: what earlier agents tried here, what worked, what it cost.
3. **Try the candidates on a page or two.** The cheapest first. Then check a
   sample of cells against the page yourself and count: how many wrong, of
   what kind, how long it took.
4. **Choose the cheapest way that is good enough for what the data is for,**
   and say what "good enough" was. A different part of the same book may
   deserve a different choice.
5. **Write it down** in `method.md`: the pages it covers, the method, the
   measured error and cost, what to watch for. Revise it when the pages stop
   behaving the way it says.

## The means

Ways of reading, cheapest first (`folio readers` lists what is set up here):

| | gives | typical use |
|---|---|---|
| text layer | words and lines, free | born-digital PDFs; finding one's way in any PDF that has one |
| local OCR (`folio ocr`, `--reader ocr`) | words with positions, seconds per page on the CPU | search in scans; placing cells; an independent check of a model's digits |
| local document models (`readers.toml`) | tables, about a minute per page on the GPU | a second reader of a different family; strong on digits, weak on labels of curved pages |
| vision model (`--reader vlm`) | tables or text from a page or region, with a hint | layouts that need understanding; 30-90 s per call |
| a person or an agent looking at a crop | the truth for that cell | settling doubts; the sample that every method is measured against |
| `folio import` | whatever another pipeline or a person produced | bringing existing work in with its provenance |

Ways of doubting a reading:

* `folio check`: arithmetic the table states (sums, means), and whether each
  figure sits on its label's line in the rough layer.
* another reading, by the same or another reader: `folio reread`,
  `folio compare` (`--figures` when the other reader's labels are poor),
  `folio readings --rows A:B` to see them side by side.
* a second source for the same quantity (another table, another book).

Ways of settling: `folio fix` and `folio confirm` after looking
(`--rows A:B` for a block seen in one crop); `folio vote` when three or more
readings exist and a majority is acceptable evidence for these pages;
`folio adopt` and `folio recompare` when another reading has the better
structure; `folio flag` when you cannot tell.

`folio batch` strings some of these together for a run of pages that share a
layout (readings until two agree on shape, comparison, a further reading where
they disagree, a vote). It is a convenience for a method you have already
found to work on those pages, not a default.

## While working

* One agent owns a table or a section from unread to settled, and sees its
  results at once. Several agents can work different parts of a book at the
  same time; they share the book's notes and `method.md`.
* Always check a sample that nothing flagged. Readers of one family agree on
  their shared mistakes; a check that found nothing proves only what it looked at.
* Put what the book taught you where it will be used: `folio notes --add` (one
  line, given to every later model reading), the hint files, `method.md`.
  Book-specific knowledge never goes into folio's code or into this document.
* Report what you did not verify as plainly as what you did.
