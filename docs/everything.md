# Everything on the page

A page is done when all that is printed on it can be reached, not when its table is read.

- How it is held is free: a table, a text element, a `head` or `footnotes` element, keys set aside by a reading. It must have an address.
- `folio coverage slug/pN` lists the lines the rough layer sees that no element holds.
- A few stray words are OCR noise. A whole line is something unread.
- What is left out on purpose (a printer's signature, a library stamp, a footnote line the OCR garbles but `footnotes` holds) is named in `method/<section>.toml` under `left_out`, with its pages as "pdf 362, 363" or "pdf 350-353". `folio left-out SLUG PAGES --why "…"` writes the entry.
- Unchecked material is still worth holding: say it is unchecked.
