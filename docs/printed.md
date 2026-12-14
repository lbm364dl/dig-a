# What a printed cell is

One owner: `printed.py`. `read(text, set_aside, marked, fmt, looked)` reads a cell; `differ(a, b)` names the parts that differ.
The stored text is never rewritten: the parts are derived each time.

## Parts of a cell

| Part | What it is | Spellings read as the same part |
|---|---|---|
| figure | the digits, `?` for one the print does not show, separators in place; a thousands space closed (`2 496` = `2496`) | `—` `–` `-` `_` one dash; `...` `. . .` `…` `···` one run of dots; `»` `"` `do.` `Idem.` one ditto; `1 1/2` = `1½` |
| keys | footnote keys, numbers or letters (`marks.tokens`) | `2)` `(2)` `²` `^2)^` `$^{2}$` `2 *750`, before or after the figure, or set aside (`[2)]`, a reader's or an agent's) |
| marks | symbol marks: `*` `**` `†` `‡` `§` | raised, glued or spaced |
| bracket | the figure printed in `( )` or `[ ]` | |
| apart | a count held apart beside the figure: `723[(102)]` | |
| text | words and other signs (`%`, `£`, `+`), accents and case aside | |
| type, markup | italic or bold type; how a reader wrote it (math, raised, superscript, italic) | never a difference |

## The form of a key

How a key is printed is a fact of the print, beside the key (`Printed.forms`: key, raised, bracket), written in the markup
([markup](markup.md)): raised between carets with the printed characters inside, on the line plain. `2)`, `(2)` and `^2^` are one key
(no doubt between readings) and three forms (`printed.forms_differ`).

| Form (`printed.FORM_NAMES`) | Written in a cell | Example print |
|---|---|---|
| raised bare | `^2^750`, `Kenya ^14^`, `^2,4^ 866`, `^a^ 3`, `^*^1 050`, `750^3^` | fao-crops 1949, 1952, 1953 |
| raised `)` / `( )` | `^1)^ 125`, `^(2)^ 33` | indisch-verslag-1940 (some tables) |
| on the line `)` / `( )` | `2) 20.217`, `(1) 13.570`, `Canada 10)` | iia-1938-39 |

- A raised key a reader writes `^…^` beside a figure is set apart
  as written (`^2^750`: figure 750, key `^2^`; never 2750): `readers.demark` keeps a key's carets in the plain text and
  `readers.unmark` takes it off the figure. A label keeps its key in its text (`Kenya^14^`), which leads to its note
  (`marks.printed`); `km^2^` does not. A reader's superscript characters (`²750`) read as the same raised key; dig-a writes
  `^2^` (`printed.as_markup`, `dig-a key --set`, `--respell`).
- A book's form, when its print keeps one: `dig-a fact SLUG keys "raised bare" --basis "pages, crop"`. The reader is told it
  (`readers.key_line`); a key written otherwise is evidence (`printed.off_convention`, said by `dig-a key`, listed by the refresh
  kind `keys`), never a refusal. Where a reading wrote a key in the book's form, `dig-a key REF --respell FORM --as-read` respells
  those cells with no look; a key no reading wrote so, or that readings write differently, needs a look.
- Respelling after a look: `dig-a key REF --respell FORM --seen …` changes every key of a table (or a row) to the form seen, set-aside
  keys by `key` events and keys in a cell's text by corrections; it refuses what it cannot write (a raised letter, a key glued to a
  mark) and anything that would change which key or which figure (`printed.respell`, `printed.respell_text`).

## What differs

| `differ` names | When | Raises a doubt (`printed.doubt`) |
|---|---|---|
| nothing | the same print written otherwise | no |
| `separators` | same digits, other points, commas or spaces: `8.37`/`837`, `1.050`/`1,050`, `1 98`/`198`; a book's part mark read as a digit | yes |
| `figure` | other digits, a sign, a held `?`, blank against dots or a dash | yes, except where the table holds `?` and the other reading's digits fit the ones shown (`906,6??` / `906,6`) |
| `key-or-digit` | one side's key run into the other's figure (`750` key 2 / `2 750`): ambiguous until an agent sets the key apart after a look (`dig-a key`), then nothing; a label's key written without its bracket (`Ecuador 22)` / `Ecuador 22`) is the key spelled otherwise, nothing | yes |
| `key`, `mark` | other keys or marks | only when the other reading states keys (marks); a reading silent on them says nothing |
| `bracket`, `apart`, `text` | as named | yes |

A figures-only comparison (a reader with `compare_figures_only`) takes `figure`, `separators` and `key-or-digit` only
(`printed.FIGURE_PARTS`, `printed.same_figure`). A question about a number (sums, quality, `diff`, `check:typed`) asks `printed.same_number`: the same figure and text, or separators alone differing with the same number stated (`3.693` / `3693`); a cell with no figure on either side is compared whole. Readings agree (`printed.agree`, the vote) when neither raises a doubt on the other. Pairing lines for an alignment (`typed.numfmt_key`, `element._norm` for labels)
is looser on purpose: it finds the line; the cells found are then compared by `differ`.

## Where it is used

| Question | Site |
|---|---|
| does a new reading differ from the table (a `disagreement:` doubt, its parts in `detail.parts`) | `element.differences`, `element.differences_in_figures` |
| do readings agree (vote, quality, evidence groups) | `cli._vote`, `cli` quality, `aligned` (`printed.same_figure`) |
| is a typed figure a model's (`check:typed`) | `typed` (`printed.same_figure`) |
| what marks a cell carries for the legend | `legend.cell_marks` (bracket, apart, type) |
| the card's readings grouped by print | `viewer.printed_cells` |
