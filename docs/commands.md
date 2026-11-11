# Commands

`folio <command> --help` for options.

| to | commands |
|---|---|
| register | `add` `sources` `status` `fact` |
| find | `map` `map-add` `map-from` `map-resolve` `find` `page` `anchor` `sheet` `view` `skim` `ocr` `text` |
| read | `readers` `read` `reread` `import` `batch` |
| doubt | `quality` `coverage` `check` `identity` `compare` `readings` `flag` `issues` |
| settle | `trace` `fix` `amend` `confirm` `decide` `review` `retire` `vote` `adopt` `recompare` `note` |
| use | `export` `stale` `log` `render` `notes` |

A reference: `slug/p304/crops/r009/c01`; `…/crops@4/…` is the cell as it stood at version 4.
Boxes are `x0 y0 x1 y1` in permille of the page.

- `import --lines FILE --columns "label,a,b"` keeps a table typed as compact lines: `label | v v v // note`, `_` blank, `# heading`; a line with the wrong number of cells is refused. `//` notes become notes on the row. Values are split on spaces: when a cell holds spaces (a unit such as `Q. m.`, a figure `1 446`), put a `|` between every cell: `Ail | Q. m. | 120 | 4.316`.
- `check` also lists lines with one or two filled cells more or fewer than their block (`check:shape`): a dropped column or merged lines, which sums cannot see.
- `read` on a page already read says who read it, when, and the version; `confirm` with nothing at the ref lists the element's open doubts (use `--issue`: row ids move after an import or adopt).
- `harness next` lists elements already standing on the unit's pages (who made them, version, open doubts): compare and settle those, do not read again.
- `record SOURCE FILE`: FILE is inside the book folder (`method/x.toml`); a repo path `library/sources/<book>/method/x.toml` is taken as the same file.
- `check` also flags a column empty in every line while others are filled (a dropped column, e.g. Indisch p281 Dec/Totaal).
- A value that starts with `-` (`--expect -`, `--to -12,5`) works for the text options (`--expect --to --seen --note --reason …`).
- `read` and `reread` print the box they used; `folio view REF --grid` shows permille marks to place a box.
- `folio adopt REF latest --reason …`: adopt the reading kept last (e.g. the import you just made).
- `folio decide REF --issue iNNN --decision … [--use VALUE]`: a working decision on one open doubt (REF may be the element; `folio issues SLUG/pN` lists the ids).
- `reread REF --trial`: a trial reading of settled content. It is kept and compared, its differences are printed and counted, no doubt is raised. `import --lines` on an element that has a reading puts `//` notes on the rows whose labels match, and names the lines that match none.
- `quality` counts rows the first reading missed or invented (`rows missing N, added M`) apart from wrong figures, which are counted only in the rows both have (a missing block is not "repaired" figures). If labels were misread a lot, the same row can show as missing and added.
- `note` prints the note number (`n12`); `note REF --withdraw n12 --text why` takes it back. `check:place` raises no per-figure doubts when the fitted drift exceeds 2 lines (a skewed page): it says so once and raises the one drift doubt.
- `hold REF/row/col --to "7?6" --seen … --use 766 --decision "…"`: an illegible figure in one call (fix to the held form, doubt kept open, what to use meanwhile). `adopt REF latest` prints the reading it picked (reader, time) and refuses when it is not newer than the base.
- `folio rename-column REF OLD NEW --reason …`: give a column the right name (a garbled or invented reader name, hectares stored as prod_*); logged, history follows.
- `folio show REF --lines`: the content in the `import --lines` format; edit it and import it back instead of typing a table again.
- A book whose decimal mark is the comma sets `"decimal": ","` in source.json; `folio check` then reads 0,975 as 0.975 (set for IIA, the French book and the Indisch Verslag).
- `check:place` clears a figure that sits on a middle line of a wrapped label (the rough layer often garbles the code lines); a figure on the next row's line is still flagged. `check` also finds a total printed above its parts, and keeps a dash-heavy column among the figures it adds.
- `hold REF/row/col --seen … --use … --decision …` without `--to` works on a cell that already holds a `?` (typed by import or fix): it only adds the doubt and the decision.
- `import --kind text FILE`: one line of the file is one row of a `text` column; no header, no bars, no `# `; `// note` still makes a note. (`--lines` is the same for text.)
- `note REF --withdraw nN --text why`: REF is the element or the cell. `rename-column REF --map old=new,old=new --reason …` renames several at once (all or none).
- Recurring slips, from the reports: `fix` takes the column name (`cs_val`), not `cN`, and `show REF/rXXX/col` ignores the suffix. `decide` needs `--issue iNNN` (ids from `folio issues SLUG/pN`). `import` onto the element you will adopt, then `adopt REF latest`: not onto a scratch name. `confirm --rows` takes row ids as `show` prints them (`r001:r039`) and leaves held/decided doubts open.  `check` FAIL lines now print the column's name beside its id. Typed units with spaces need `|` between every cell.
- `show REF --lines` prints its `columns: …` header to stderr, so `show --lines | tail -n +2` drops the first data row: use `2>/dev/null` and no `tail`. `import` needs `--method "…"`.
- `quality` treats every dash glyph (`-` `_` `‒` `–` `—` `−`) as the same printed dash, so a reader's `_` for `-` is not a figure error.
- `sum_tolerance` in source.json (`2` absolute, or `"0.1%"` of the total) lets `check` list, not raise, sum differences that are printed rounding; relations are found without it. Measured: `"0.1%"` clears all 11 doubts on Indisch p348 t250 but would also have hidden real slips elsewhere (Indisch t197 130908950 vs 130918950, t213 864171 vs 864121; IIA 1938-39 p370). Set it only for a book whose print is rounded, and read the "within sum_tolerance" line.
- `flag REF/row/col` echoes the line's label, the column's name and the cell's current value: check them before moving on.
- Not built: a register/contents cross-check against `map.jsonl` (the entries' format differs per book; three ad hoc scripts do not yet share a shape).
- A book can turn the placement check off in source.json ("placement": false, with the reason in facts) where it has been noise; set for the Indisch Verslag.
- `folio identity REF "EXPR" ["EXPR" …]` checks identities the table states and lists every line where one fails (exit 1 if any): `"totaal = runderen + buffels"`, a run `"c20 = c01 + ... + c19"`, group lines `"r076 = r051 + r055 + r061"` (checked in every column; `--cols A:B`), a total that holds an unknown category `"tot >= m + vf"`, shares `"a + ... + d = 100"`, a grand total over column triples `"grand = eur_tot + nat_tot + chi_tot"`, means `"avg = mean(jan ... dec)"`, weighted means `"avg = (10*p1 + 10*p2 + 11*p3) / 31"`, ratios `"yield = prod / area"`, chains `"min <= avg <= max"`. Numbers follow the book's decimal setting; dashes count 0 (left out of a mean); `?` digits, crosses and ditto marks make the line unknown, not failing. `--tol 1` or `--tol 0.5%` for printed rounding; `--rows A:B`. `--flag` raises a doubt on each failing cell (found_by `identity:EXPR`) and a rerun settles those that hold; off by default. Names are the ids `show --csv` prints; one element only (a yield on the facing page is out of reach).
- `folio retire REF --reading ID --reason …` takes one kept reading out of use (a failed `reread --trial`, whose id it prints): recompare, vote and `readings` leave it out. Given `slug/pN/ID` it says which element the reading belongs to. The base cannot be retired.
- `import` onto an element that already has a base keeps the file as a non-base reading and raises a disagreement doubt per differing cell; `adopt REF latest` makes it the base and clears them. On a new element the import is the base at once.
- Scripts beside a brief (`tl_flags.py`, `stack_panels.py`) need folio's python: run them as `.venv/bin/python library/sources/<book>/x.py` (the system python lacks pymupdf).
- Long outputs (`show --lines` of a big table) can be cut by the agent shell's output filter: write them to a file and read that.
- `folio lessons ["pattern"] [--book SLUG]`: every book's lesson lines and experiment results, searchable. Plan units read it before choosing a method.
