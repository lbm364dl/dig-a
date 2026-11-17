# How a book prints its figures (R80)

One place answers "is this printed string a figure, and what number does it state": `src/diga/numfmt.py`, with the book's declaration. Checks (sums, identities, percentages), pin (a table of figures or of words; clean figures among the OCR words), footnote keys set apart from a figure (readers), the candidates `check` proposes for a slip (explain), coverage and lines (through pin), items, witness, readings compared and votes all read figures through it. No book's rule is in the code.

## Declare it

Only when the book prints figures in a way the default does not read. Look at a few pages first, then:

```
dig-a numbers SLUG --set '{"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}' --basis "pdf 28, 187: 14.081$260 (mil-réis . réis)"
dig-a numbers SLUG '14.081$260' '0$800' --page 28      # what strings read as; a page's cells: numbers, and figures that state none
```

`--set` writes source.json `"numbers"` and a fact `numbers` with its basis; it is a change to the book (needs the run). It lists the pinned pages whose cells now read otherwise: pin them again (a pin does not go stale by itself when the format changes).

| key | what | default |
|---|---|---|
| `decimal` | the mark that is always a decimal point, even before three digits (`0,975` = 0.975) | none: `.` or `,` before three digits groups thousands, before any other count it is a decimal point |
| `thousands` | marks between groups of three digits; spaces always are | `[".", ","]` |
| `parts` | a sign splitting a figure into parts, left to right, each `radix` of the next; the figure is stated in its smallest unit | none |
| `none` | what stands for none of the small unit after a decimal or part mark (`27,—`) | none |

Always, whatever is declared: a leading `+` and a typographic minus are signs; `95[(39)]` (a count held apart in dig-a's notation, `"brackets": "value"`) is 95; a held `?` makes a figure state no number.

## Books that declare one

| book | declaration | why |
|---|---|---|
| indisch-verslag-1940 | `{"decimal": ",", "none": ["—", "-"]}` | decimal comma (0,975); guilders with no cents `27,—` (t106) |
| iia-1938-39, tabgencom-fr-1928-p1 | `{"decimal": ","}` | decimal comma |
| mappas-brasil-1841-42 | `{"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}` | réis `14.081$260` = 14 081 mil-réis 260 réis = 14081260 |

The older top-level `"decimal": ","` is still read.

## Not built

- Parts whose mark is a space or the thousands or decimal mark (`£3 4 6`, `3.4.6`): the radices can be declared (20, 12), but such a figure cannot be told from one with thousands without its column. No book needs it yet.
- A total printed one column over, on its block's last line (Mappas: the countries' values in one column, the good's total beside them in the next). That is layout, not format: `check` does not find it (method/check_reis.py does, for that book).
- The viewer's own figure alignment (viewer.html) still guesses the marks per table.
- A mark printed beside a figure that is not part of it: a footnote key, set apart and recorded (`key`), not declared.

## A declared part mark and the page's OCR (R82)

- An OCR engine has no glyph for a mark like the cifrão: its word for `484.136$480` is `484.136480`, `484.136.480`, or the digits with one stray character where the mark stands (`25.595$771` read `25.5958771`).
- That is the figure as an OCR word can show it, not a disagreement: every digit of every part is read (`numfmt.as_a_word`, `numfmt.reads_parts`; used by the cell placing).
- A digit of a part read otherwise is still a disagreement.
- Strict otherwise: the word's points stand where the figure's thousands marks stand, and a figure with a digit the print does not show (`?`) is never matched this way.
- Measured on Mappas 1841-42, figures "the OCR reads otherwise" (near, wider, differs), stored placing against a fresh one: pdf 28 41 → 1; pdf 187 75 → 22; pdf 9 Resumo 154 → 44; pdf 9 Recapitulação 71 → 13. The book's pages take it when pinned again.

