# Reason codes (R45)

Every held digit, doubt and misprint kept carries codes beside its free text. The viewer shows the codes as icons; the text is the tooltip.

| axis | says | given by |
|---|---|---|
| `why` | what is wrong on the print (print, book, reading, tool) | `--why CODE[,CODE]` |
| `evidence` | what the value used or kept rests on | `--evidence CODE[,CODE]` |
| `check` | who raised the doubt | derived from `found_by`; never typed |

- The list: `dig-a reasons` (data in `src/diga/reasons.toml`: label, icon, group, meaning).
- A row reads as 2-3 icons: check, why, evidence. Pick the fewest codes that say it.

## Which command needs which

| command | needs |
|---|---|
| `flag` (an agent's own look) | `--why` |
| `hold` | `--why` and `--evidence` (`no-support` when nothing settles it) |
| `decide` | `--why` if the doubt has none; `--evidence` with `--use` if it has none |
| `confirm --outcome "misprint kept"` | `--why` if the doubt has none (`misprint` alone is fine) |
| `confirm --resettle` (R52) | `--note` (why the understanding changed); codes given replace the doubt's |
| checks (`check`, `identity`, pin, readers) | nothing: they code their doubts by `found_by` |

- An unknown code is refused with the list.
- None fits: `--why other` (or `--evidence other`) and say it in the text (`--reason`, `--decision`, `--note`).
- Recode a doubt: `dig-a reasons REF --issue iNNN --why … --evidence … [--text …]`.
- `evidence footnote` (added R52, from 8 recurring `other`s): a footnote, heading or note printed with the table explains it; cite it (`--cites fn:N`, [citations](citations.md)).

## Examples

- `dig-a hold REF/r012/c03 --to "2?6" --seen "2?6" --use 236 --why binding --evidence row-identity,glyph-trace --decision "…"`
- `dig-a flag REF/r004/val --reason "3 or 8" --why look-alike`
- `dig-a confirm REF --issue i007 --outcome "misprint kept" --why transposed --evidence column-sum --note "…" --seen "…"`

## The list grows (harness)

- `dig-a reasons --other [BOOK]`: every `other`, grouped by its words.
- `project feedback` ranks a recurring `other` (2+ doubts, or 2+ books).
- A project step adds the code to reasons.toml (label 1-2 words, icon, group, meaning) and a rule in `reasons.RULES` if old texts say it, in its copy of dig-a's code, and names the backfill in its report. It does not run it: a project step changes no book (R137, docs/harness.md).
- Once its change is in the repository, the backfill is a run of its own there (`dig-a project run --task FILE`): `dig-a reasons --backfill`, then the `other`s the code covers recoded (`dig-a reasons REF --issue iNNN --why NEW`).

## Backfill

- `dig-a reasons --backfill [BOOK] [--dry-run]`: codes the texts written before the codes, by regular expressions in `reasons.RULES`. It writes one `reasons` event per doubt (`source: backfill-v1`). It touches only an axis with no code yet, and leaves a doubt uncoded where no rule is sure.
- `dig-a reasons --coverage [BOOK]`: the coded share per book and kind.
