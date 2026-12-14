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
| `sub_units` | a quantity printed over two columns: `[{"mark": "lb.", "radix": 32}]` says a column whose unit is printed as `lb.` counts 32 to one of the column on its left | none |
| `parens` | what a whole cell printed in parentheses states (`(1 182)`): `"value"` the number inside (a component of a total: the FAO crop yearbooks print a country's parts in parentheses under it, fao-crops-1952 explanatory notes pdf 6), `"negative"` its negative (an account's deficit). Read by sums, identities, `rate:`/`ratio:`/`sum:` claims and `numbers` | none: `(1 182)` states no number, enters no sum or identity (a book may print it for other things: tabgencom-fr-1928-p1 473 such cells, indisch-verslag-1940 191, iia-1938-39 652) |
| `by_rate` | how the book cuts a figure it computed by a printed rate (a duty at 20 per cent of a value): `"truncated"` or `"rounded"` (half up). Read by `rate:` claims only (docs/review.md); declared only from `dig-a numbers SLUG --rates CELL=BASE*RATE` on the book's clear cells | none: a `rate:` claim takes either |

Always, whatever is declared: a leading `+` and a typographic minus are signs; `95[(39)]` (a count held apart in dig-a's notation, `"brackets": "value"`) is 95; a held `?` makes a figure state no number. A printed fraction after a figure is part of it: `122½` is 122.5, `3.555½` 3555.5 (thousands as declared), `53 1/2` 53.5 when the space is printed (`531/2` is not read); halves, quarters and eighths only (Mappas 603 cells, Mulhall 85: sums of quantities with a half could not close, mappas c051, c060). A cell with a fraction is still not counted a figure by pin (`is_figure`): only sums and checks read its number.

Thousands and decimals together: `1.182,63` is 1182.63 in a book that declares `"decimal": ","` (thousands the other marks), and by default when the mark before the last digits is the other one than the one that groups and the last digits are not three (`1,182.63`, `1.182,63`; `66.320,000` stays grouped thousands). Before 2026-11-20 such a cell stated no number, so sums counted it as nothing; measured by the judge (20261120T143131-judge-b1e1) over the library, reading it as a number opens 2 sum failures and closes none.

## A cell that is not a figure

- A cell with digits that states no number by the book's format (`78!`, `1!.445`, `226.9*`, `£ 80,500,000`) counts as nothing in a sum. Since 2026-11-20 it is never silent:
  - a failing sum names it (`checks.not_figure_cells`; `dig-a check` writes it into the doubt), and the explanation tries it first (`explain` step `figure`): read with its stray characters as the digits they most likely stand for (`!` `|` `l` `I` for 1, `O` `o` for 0, `S` 5, `B` 8, `Z` 2, `G` `b` 6, `g` `q` 9: `numfmt.STRAY_DIGIT`), or with the difference as its value when that keeps the digits it shows, in order. One such cell that closes the sum is the explanation (`'8 Barcelona' (1942 - Ha.) reads '78!', not a figure (the '!' is no digit); as 781 the sum closes`); otherwise it is named before what else was tried.
  - a total that is not a figure is not compared; `dig-a check` says so (`not checked where the total is not a figure`).
  - `dig-a check` raises `check:figure` on the cell itself (`checks.stray_cells`), in a column of figures (not the stub; three figures or more, twice as many as other text; heading, note, units and head lines left out):
    - a stray character beside digits (kind `stray`): a `!` or `|` anywhere, a letter between digits; a letter at a figure's edge (`10B`) only when no other cell of the column has letters touching digits, and no letter at all in a column where three cells do (a column of codes);
    - digits and the marks of figures only that do not group as the book prints figures (kind `marks`: `1,412,996` in a book of points, `3.603.6`, `24.`, `1.460` and `1.900` read into one cell).
  - Not named: blanks, dashes, `...`, `»` and other marks with no digit; a held `?`; what the book declares (part marks, `none`, `parens`); footnote keys, percent signs, units and codes beside a figure.
- Measured 2026-11-20 over the library (read-only walk, 28 books, 4,768 tables): `check:figure` names 51 cells: the 2 strays seen by the maintainer (anuario-es-1943 pdf 65 `78!`, anuario-es-1932 pdf 126 `1!.445`) and 49 marks cells, 34 of them in anuario-es-1943 (`1,412,996`, `3.603.6`, `.2.925`, `216.553.584.`); possibly right as printed: Indisch `-,89` and `73.`, FAO 1949 `.12`. Failing sums with a line not a figure: 25, each now named (before: 0); 5 explained by it (pdf 65 `78!` as 781, pdf 396 `.2.925`, pdf 458 `216.553.584.`, Mulhall `226.9*`, `£ 80,500,000`).

## Books that declare one

| book | declaration | why |
|---|---|---|
| indisch-verslag-1940 | `{"decimal": ",", "none": ["—", "-"]}` | decimal comma (0,975); guilders with no cents `27,—` (t106) |
| iia-1938-39, tabgencom-fr-1928-p1 | `{"decimal": ","}` | decimal comma |
| mappas-brasil-1841-42 | `{"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}` | réis `14.081$260` = 14 081 mil-réis 260 réis = 14081260 |

The older top-level `"decimal": ","` is still read.

## A figure in parentheses (`parens`)

- The book's legend is the one place that says what a figure in parentheses is ([citations](citations.md), "A book's legend"). An entry for `( )` gives `parens` from its kinds: a component, an estimate, an unofficial or provisional figure is its number (`"value"`), a negative its negative, not counted in the totals or not available no number. An entry of a table's note gives it for that table only (`numfmt.of(SLUG, REF)`). A `"parens"` in source.json that disagrees with the legend is refused by `dig-a numbers SLUG --set` and by `dig-a legend SLUG --add`; with no legend entry, `"parens"` is read as below.

- Declared, a cell that is only a figure in parentheses (`(1 182)`, `( 791 )`) is that number (`"value"`) or its negative (`"negative"`) for every check: sums, identities, claims (`decide --settled-by sum:`, `rate:`). Not declared, it states none, as always; in an identity a lone `(43)` is still a footnote key before nothing (blank).
- Only the whole cell: `(12) 345`, `95[(39)]`, `((5))`, `(-5)`, `(Beet 9)` read as without the declaration.
- Declare it from the book's own words (an explanatory note), not from sums that happen to close: `dig-a numbers SLUG --set '{"parens": "value"}' --basis "pdf 6: …"`, keeping the keys declared already.
- Measured 2026-11-19 (run 20261119T034444-tool-7c10), `"value"` in memory for the two FAO crop yearbooks, nothing else changed: fao-crops-1952 sums that hold 10 → 17, that hold but for a yield 10 → 19, that fail 3 → 4; fao-crops-1949 4 → 9, 7 → 17, 1 → 1. The one new doubt, fao-crops-1952 p30 r011 area 1950 (Germany 1 869; Eastern (710) + Western (1 158) = 1 868, Berlin `...`), is the country total holding a component it does not print, not a misread. Undeclared, no sum, identity or cell reads otherwise in any book.

## How computed figures are cut (`by_rate`)

- A duty printed beside a value and a rate (`20 por %`) is the product cut to the last printed place: truncated or rounded. Without a declaration a `rate:` claim accepts either, so a product whose fraction is a half or more leaves two readings of a hidden last digit.
- Measure first: `dig-a numbers SLUG --rates importancia=valor_mercadoria*taxa` counts the clear computed cells with a clear base, where truncating and rounding differ, how many are truncated and how many rounded, and lists the rounded ones and those that are neither (a misprint, another rate or base). It prints the `--set` to run with what is declared already.
- Declare it only when one way holds for nearly all the cells where the two differ, and give that count as the basis. Mappas 1841-42: 252 truncated, 1 rounded (pdf 196 r009, 7% of 15.282$850 printed 1.069$800).

## A quantity over two columns (`sub_units`)

- Old tables print a quantity in a large and a small unit side by side: `6.309 | 16` under `Arrobas | lb.`, 32 lb to the arroba.
- The cells stay two cells, as printed. Only sums read them as one quantity, in the small unit (`6309 × 32 + 16`).
- A column is the small unit when a declared mark is printed in it: in a line with role `units`, or in its own column head. The column on its left is the large unit.
- Blocks in different units: each units line holds down to the next. Lines above the first have no unit on this page and their sum is not checked, unless the column prints one mark only.
- A sum doubt on such a quantity writes it `6.309 + 16/32`.
- A `sum:` claim (decide --settled-by, [review.md](review.md)) adds it the same way, with the same columns: a named cell of either column takes the other column of its line, the small unit carries, and either column may be the restored cell. Measured 2026-11-19 on Mappas 1841-42, the only book that declares one: of 12 sums `dig-a check` finds over a quantity with one or two held cells, 5 settled before and 7 now (pdf 201 Assucar `?44.953`; pdf 212 `63?` with `1?` lb; pdf 187 `2?` with `1?` lb); pdf 187 `6.3??` no longer settles on the arrobas alone (its lines' pounds do not close); 319 of 321 stored claims still hold, the two that stopped (pdf 187) rested on each other and hold as one claim restored together. 15 of the book's 47 tables with a lb. column record no `lb.` mark (pdf 209, 210) and are not read so, by check or claim.
- Declare it with the rest: `dig-a numbers SLUG --set '{…, "sub_units": [{"mark": "lb.", "radix": 32}]}' --basis "…"`.

## Sums from recorded totals

`dig-a check` finds sums in two ways. Across the columns (a total line that adds the lines above it in most columns), as before. And, new, from the totals a table records (roles `subtotal`, `total`), for tall lists where a line has one or two figures and the first way has nothing to count:

| kind | what the total adds |
|---|---|
| block | the lines with a figure in its column since the total before, or since the heading (`section`, `item`) |
| block, total in the next column | the total stands one column to the right of its lines (an inner and an outer money column): the lines of the column just to the left, which the total's line leaves blank |
| totals | a `total` line with no lines of its own: the totals above it in its column and the lines in no block (a `carried` line) |

- Each kind is believed on its own record in the table: it closes for two figures or more and for 6 in 10 of those it can be tried on. A kind that is not believed is still printed by `dig-a check`, line by line, as "too few … to rely on": no doubt is raised from it. Then a failure is a doubt on the total, with what was tried to explain it (a look-alike digit in any line, as for every sum).
- A cell not fully read (`1?2`) makes its sum "not checked", never failed.
- A total printed to fewer decimals than its lines agrees within one of its last place.
- A total figure already covered by a sum found across the columns is not tried twice.
- Totals printed one under another with no lines between: when the last is the sum of the others or of the lines above (`Pays étrangers`, `Colonies`, then the total), only the last is tried, against all the lines; otherwise each is tried as it stands (a block total with the page total under it).
- A page total that closes with the lines of a block total that is itself off is not a failure of its own; the check says which block.
- Measured 2026-11-18 on every table of the library: no relation found before changed; 153 block sums added in the other books, 8 failing (all French trade tables, the same difference in two columns of one line: a misread line). Mappas pdf 28 and 187 went from "no sum relations found" to 9 and 11 sums.

## Not built

- Parts whose mark is a space or the thousands or decimal mark (`£3 4 6`, `3.4.6`): the radices can be declared (20, 12), but such a figure cannot be told from one with thousands without its column. No book needs it yet.
- A total printed one column over, on its block's last line (Mappas: the countries' values in one column, the good's total beside them in the next). That is layout, not format: `check` does not find it (method/check_reis.py does, for that book).
- The viewer's own figure alignment (viewer_page/) still guesses the marks per table.
- A mark printed beside a figure that is not part of it: a footnote key, set apart and recorded (`key`), not declared.

## A declared part mark and the page's OCR (R82)

- An OCR engine has no glyph for a mark like the cifrão: its word for `484.136$480` is `484.136480`, `484.136.480`, or the digits with one stray character where the mark stands (`25.595$771` read `25.5958771`).
- That is the figure as an OCR word can show it, not a disagreement: every digit of every part is read (`numfmt.as_a_word`, `numfmt.reads_parts`; used by the cell placing).
- A digit of a part read otherwise is still a disagreement.
- Strict otherwise: the word's points stand where the figure's thousands marks stand, and a figure with a digit the print does not show (`?`) is never matched this way.
- Measured on Mappas 1841-42, figures "the OCR reads otherwise" (near, wider, differs), stored placing against a fresh one: pdf 28 41 → 1; pdf 187 75 → 22; pdf 9 Resumo 154 → 44; pdf 9 Recapitulação 71 → 13. The book's pages take it when pinned again.

