# Trial: an old mathematics book (R56)

2026-11-13. What dig-a does with formulae, displayed equations and a mathematical table, as it is today. Measured, not adopted.

## Book and pages

- Crockett, *Elements of Plane and Spherical Trigonometry*, New York: American Book Company, 1896. Bound with his *Logarithmic and Trigonometric Tables, five decimal places*.
- Source: <https://archive.org/details/cu31924004031633>, a Cornell University Library scan. Public domain (US, 1896).
- File: PDF of 8.1 MB, 320 pages of greyscale JPEG2000 images, with a hidden OCR layer that garbles formulae.
- Slug: `crockett-trig-1896`. pdf = printed page + 4 in the trigonometry.

| pdf (printed) | what | element | viewer |
|---|---|---|---|
| 51 (47) | note with 5 displayed identities; Art. 47, prose with inline formulae, roots, nested fractions, refs "from (6)" | text | `#crockett-trig-1896/p51/text` |
| 53 (49) | worked examples: small fractions, √, θ, "Ans." | text | `#crockett-trig-1896/p53/text` |
| 69 (65) | Greek α β, a derivation with numbered equations (3) (4) (1) (2), bold formulae, two figures | text | `#crockett-trig-1896/p69/text` |
| 188 (184) | spherical excess: primes, brackets over two lines, series, Q.E.I., italic theorem | text | `#crockett-trig-1896/p188/text` |
| 200 (tables p. 4) | logarithms of 1000–1509: `*` marks, P.P. side table, S′/T′ columns, footer block | table | `#crockett-trig-1896/p200/logs` |

- Reading: `read --reader vlm` with Qwen/Qwen3.8-27B and markup on (the default).
- Second arm: `reread --trial --hint-file method/hint-math-text.txt` on the 4 text pages.
- Results: `method/experiments.toml` of the book.

## Errors per page (default reading)

| pdf | content wrong | structure / markup | formatting missed |
|---|---|---|---|
| 51 | 0 | 5 displayed lines joined in one string, 2 more in a `\begin{array}`; 1 inline formula without `$`; `\text{ }` used for spacing | NOTE in small capitals |
| 53 | 2: ⅓√5 read ½√5; a damaged minus read + | – | 13 bold problem numbers |
| 69 | 1, repeated 5 times: α read as a in problem 4 | 21 of 50 formulae write sin/cos as letters, with no backslash; `[4.]{.bold}`, a class that does not exist; the caption FIG. 42 left out | 2 bold displayed formulae |
| 188 | 0 | – | – |
| 200 | 1 of 510 mantissas (a broken 2 in 672 read 674) | P.P. held as one text column; ~50 cells of the footer block left out; columns named from the figures (`t_385`); the 72 `*` set aside as "footnote keys" | ~25 bars over a rounded-up 5 lost (count computed, 1 seen) |

- Proportional parts: 135 of 135 right (checked by computing them).
- KaTeX 0.16 parses all 136 formulae of the default reading. Parsing does not catch bare function names.

## What worked

- Formulae are read well. On 4 dense pages, about 140 formulae, 3 kinds of content error. Primes, nested fractions, roots, brackets and the series on p. 184 are right.
- The log table: 99.8% of the figures right on a hard page, with old-style figures and `*` marks.
- `pin` places the table: 93.5% traced, 51 of 51 rows found.
- The viewer lists the book. `/api/element` carries `rows[].marked`.

## What failed

- **`$$…$$` is not in the markup.**
  - `markup.plain("$$x$$")` gives `$x$`, so the stored plain text keeps `$`.
  - `spans` calls it `math`, so a display cannot be told from inline math, and `\tag` fails when rendered inline.
- **The line model breaks on displays.** A text element is "one string per printed line". The model joins displays, or splits one formula over two lines, and does not do it the same way twice.
- **The viewer shows raw LaTeX.**
  - Text elements show the plain value, so bold and italic are not drawn either.
  - Screenshot: `~/.playwright-mcp/math-trial-p51.png`.
- **Pin on text.**
  - 11 of 13 lines are "boxed", but 3 boxes are wrong: two cover the line above, and one runs to x1 = 1057 permille, off the page.
  - The joined display line has no box. OCR words cannot spell LaTeX.
- **OCR agreement is not proof.** On 137|0, the misread 674, RapidOCR also reads 674, so pin marks it `traced`. Only computing log 1370 shows the error.
- **Checks find nothing.**
  - `check` on a text element: "no sum relations".
  - On the log table, sums do not apply, and nothing recomputes a function.
- **Marks that tables of mathematics use.**
  - `*` (the leading figures change) is not a footnote key.
  - A bar over a final 5 (rounded up) has no markup.
  - The P.P. side table and the footer table belong in elements of their own.
- **The reader computes.** With the maths hint, the model's notes on p53 say it "checked" each answer arithmetically ("Fits perfectly"). It gets ⅓ right, but against "never compute".
- **The hint arm** (one read each) fixed ⅓ and α, put one display per string, wrote `\tag` and gave no bare function names. It also lost things:
  - two new errors on p188 (s′³ read s′^{1/3}, a broken 24 read 2 1);
  - prose marked as italic on p51;
  - both figure captions on p69.

  With one read each, the difference is within noise. Not adopted.
- **Tool slips.**
  - `add --slug` silently cuts a slug to 24 characters (`crockett-trigonometry-18`).
  - 3 of 9 text reads came back as JSON the parser could not read; asking again worked. The raw answer is not kept, so the cause cannot be seen. LaTeX backslashes are likely.

## What the project needs, ranked by value for every book

1. **Display math in the markup and the viewer.**
   - `markup`: `$$…$$` as a `display` span, with `\tag{n}` for a printed equation number. `plain` keeps the LaTeX without `$`.
   - Viewer (coordinator): render `marked` with KaTeX, inline and display, and render bold, italic and small caps in text elements too. Fall back to plain on a parse error, and mark that.
   - JSON: `rows[].marked` exists. It needs `rows[].role`, plus `spans` kinds `math` and `display` with `tag`.
   - It also helps prose in the statistical books (italic, small caps).
2. **Text as blocks, not lines: a "text with formulae" element.** Rows with roles:
   - `heading`, `paragraph`, `display` (one per printed display, multi-line allowed, with `tag`);
   - `caption`, `theorem`/`example` (number + statement), `running-head`, `page-number`, `signature`.

   Pin then boxes a block by layout regions, not by spelling (`layout` already finds them). This also needs a `figure` element (caption + box), so figure lettering is not "unclaimed".
3. **Checks suited to text and to computed tables.**
   - A LaTeX parse check on every formula, plus lint: bare function names, `$` missing round LaTeX, invented classes.
   - Agreement of 2 reads compared after normalising the LaTeX. Errors here are single tokens (⅓/½, α/a), which arithmetic cannot see.
   - **Recompute for mathematical tables:** `identity` with functions (`log10`, `sin`, …) and the table's printing rule (last 3 figures, `*` carry, P.P. = d·k/10). It caught the one error that both OCR engines and the pin passed.
4. **Markup for the marks of mathematical tables.** These are printed content:
   - a printed `*` as a mark, not a footnote key;
   - an overline (`[5]{.bar}`);
   - side tables (P.P.) and footer tables found as their own elements.
5. **Cross references and equation numbers.** "from (6)", "(8), Art. 176", "Fig. 30" become citations (the R52 machinery) to a tagged display, an article heading or a figure. This needs (1) and (2) first.
6. Smaller fixes:
   - `add` refuses a slug it would cut, or allows longer slugs.
   - Keep the raw model answer when JSON fails.
   - A reader rule: never verify by computing.
   - Pin: no box outside 0..1000.

## Cost

- 12 vision calls: 9 reads + 3 asked again. About 4k tokens in and 0.8–2k out each.
- OCR (Paddle + Rapid) on 2 pages, about 30 s.
- Download: 8.1 MB PDF, plus 1.6 MB of IA OCR text for choosing pages.

## Not verified

- Every glyph of p51 and p69 at full resolution: checked at 110–200 dpi, with 400 dpi crops where in doubt.
- S′/T′ on p200: about 10 rows sampled.
- Bold and italic: not counted on every line.
- The hint arm: one read per page.
- The bar count: computed, not counted on the scan.
- No `harness`, unit or `quality` run: the book has no harness.
