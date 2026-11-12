# Faithful first, tidy later

Two stages, never mixed.

| stage | where | what it holds | who resolves ambiguity |
|---|---|---|---|
| 1. faithful extraction | folio (this repo) | the table as printed: cells, printed header, row roles, spans | nobody: the print's ambiguity is kept |
| 2. tidy derived tables | a later, separate step | clean, reusable tables for analysis | that step, with its own provenance, citing the `_ref` of every cell it used |

## Stage 1: what folio records

- **Grid**: rows x column ids. Checks, pins and exports read it. Column ids are the leaves of the printed header.
- **Header**: the printed column head as cells. Each cell has its text as printed (units too: `Quint¹ métr.`, `mille fr.`), the leaf columns it stands over and the header lines it fills. ` / ` marks a line break inside a cell.
- **Row roles**: `section`, `item`, `data`, `subtotal`, `total`, `note`, `units`, plus `wide` when the label spans the width. Recorded roles are used. Where none is recorded, checks infer one.
- **Spans**: one printed value across several columns, such as a figure centred across `au brut` and `au net`, or a merged cell. It is held once, in one grid cell (the anchor). It lists the columns it covers and its alignment. It is never copied into each column and never assigned to one.

## Not done at stage 1

- Moving a centred figure to `brut` (or to `net`).
- Typing `Total` on a total line that prints no word: record the role `total` instead.
- Flattening a header into ids such as `cg_brut` and dropping the header text.
- Splitting a merged cell into the columns it covers.

## How

- Typing: `import --lines`, with `^1 TEXT = a..b` header lines, `# heading`, `#{item} heading`, `{total} …` and `50{span=2,centre}` (see `src/folio/structure.py`). `show --lines` prints the same form back.
- Commands: `structure REF [--propose | --apply FILE --seen …]`, `role REF/row --as total [--wide] [--through rN]`, `span REF/row/col --to col --align centre --seen …`, `header REF --set "^1 … = a..b"`.
- Checks: a span is tried in each column it covers. `check` says which reading closes (`counted in cg_net` or `not counted`). A failure that one reading closes raises no doubt.
- Export: `.folio.json` holds `faithful` (header cells and tree, roles, spans, each row's printed cells). The CSV is **derived (tidy)**. With a structure it gains `_role` and `_spans` marker columns. A spanned value appears once, in its anchor column, and is marked as spanning.

## Existing elements

- Nothing is migrated in bulk.
- `folio structure REF --propose` drafts a structure from the column names, the labels, the page's `head` element and the pinned boxes. Review it against the page, edit it, then apply it.
