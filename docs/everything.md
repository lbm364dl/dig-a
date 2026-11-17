# Everything on the page

A page is done when all that is printed on it can be reached, not when its table is read.

- How it is held is free: a table, a text element, a `head` or `footnotes` element, keys set aside by a reading. It must have an address.
- `dig-a coverage slug/pN` lists the printed lines no part holds where they are printed; the same words printed elsewhere hold nothing ([coverage](coverage.md)).
- A stray word is OCR noise. A run of words is something unread.
- What is left out on purpose (a printer's signature, a library stamp, a footnote line the OCR garbles but `footnotes` holds) is named in `method/<section>.toml` under `left_out`, with its pages as "pdf 362, 363" or "pdf 350-353". `dig-a left-out SLUG PAGES --why "…"` writes the entry.
- Unchecked material is still worth holding: say it is unchecked.
- Everything held is part of an item, the thing a reader names (an entry, an article, a table, a section, the page's furniture): `dig-a map-add`, `dig-a part`. A unit is not accepted otherwise (R61, [harness](harness.md)).
- The record of the print is the parts. A blocks reading of a page is the model's reading of its build: where it holds what a part read line by line holds, the build names the part's lines and the part stays; what a refresh makes (a page's text, a table) is new work, named, in an item and placed before the refresh is accepted (R78).
