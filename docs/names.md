# Element names (R46)

Ids (`t57c`, `imp`, `left`) are dig-a's. A reviewer sees the name, so every element gets one.

| source | when | example |
|---|---|---|
| `printed` | the page gives a number or a title | `Table 57C · Aantal leerlingen`, `Importations · Union des Républiques Socialistes Soviétiques`, `Tableau 96 (fin) · Café` |
| `ours` | the print names nothing, or a page part | `Page heading`, `Footnotes (1)–(8)`, `Text, left column`, `Wheat by country, 1887-89` |

- Command: `dig-a name REF --printed "…"` or `dig-a name REF --ours "…"`. With neither, it prints the name.
- At most 64 characters (aim for 60). Keep the printed number and the first words of the title. Shorten the title, never the number.
- Use the print's own words and its word for "table" (Table, Tableau, Tabel). Capitals may be lowered. Add `(fin)`, `(continued)` as printed.
- Two elements on one page with one name tell a reader nothing: add what tells them apart (`nos 026–034`, `left half`, the country).
- `harness done` refuses a unit with an unnamed element on its pages. `dig-a name BOOK --missing` lists them.
- `dig-a name [BOOK] --coverage`: the named share. `--backfill [--dry-run]`: names from the print where a rule is sure (rules in `names.py`):
  - page parts by id (`head`, `footnotes`, `cL` …);
  - the map's table number on that page;
  - the caption in the page heading (`TABLE 6. - WHEAT`);
  - French imp/exp country headings, and left/right section with item numbers.
- The viewer gets `name` and `name_src` on elements, page lists and review items.
