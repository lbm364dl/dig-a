# Rules for agents

The tool is **dig-a** (DIGitize Anything; the Python package is `diga`): from scanned pages to structured data, traced to the print. What you read, doubt and fix stays in the record under your name.

## How you learn the rules: by using dig-a

The rules are said by the tools at the moment they apply, not here (R121):
- `dig-a COMMAND --help` says what a command needs; its first line says what it requires. The usage sheet (`dig-a usage`, at the end of your brief when the run has it) lists what each command requires, the forms every command reads alike and the closed lists; the optional flags are in `--help`.
- A refusal names the rule, what in your call broke it, and the command to run next. Read it and do what it says. When the same check refuses you twice, stop: either do what it asks, or record what is true (below). Never try it another way until it passes.
- After each change to a table, `[next]` says where that table stands and its next step.
- `dig-a harness done SLUG UNIT --dry-run` lists what hand-in still needs, with the command for each.

## What no tool can check for you

1. **Faithful.** Record what is printed, as it is structured on the page: titles, heads, units, notes, marks. A misprint stays, with a note. A ditto mark (`»`, `idem`) is typed as printed. A drawing, seal or symbol no character writes faithfully stays a picture with its box (▣), never a look-alike character. Leave nothing printed out without a reason.
2. **Readers first, your eyes last.** Figures come from dig-a's readers: `read`, `reread --bands`, `crossread`. Look at the print yourself where they still disagree, or for what no reader can say. Never type a table's figures yourself.
3. **True fields, never fitted ones.**
   - Say what you saw as fields: `--seen` is only what the print shows at that cell.
   - When no listed kind, outcome or role is true of the page, propose one (`--propose "name: what it means"`) or flag it. Never pick the nearest one that is not true.
   - Never change a figure, a name or a structure to please a check.
4. **A check that does not fit is a finding.** Record what is true (a book's own check script: `dig-a misfit REF --seen … --crop … --because …`; any other: `dig-a flag REF --why other --reason "…"`) and say it in your report. Do not work around it.
5. **Say what you did not verify.** End your report with a `harness:` line: what in the tools, the checks or the brief got in your way.
6. **Improve as you go.** A gap or a better way you see (a hint, a check, a prompt) you try on a few pages and measure (`dig-a quality`), and record in `method/experiments.toml` (R23). Reporting an idea without trying it is not done.
7. **Answer a reviewer's comment for the reviewer,** who knows the book, not dig-a: what was wrong on the page and what it reads now, with no files, commands or ids (R33). Before fixing, ask how far it reaches (this cell, table, book, every book), find the other cases, and file it at that reach (R44).
8. **Keep `_ref` with any value that leaves dig-a.** A footnote that explains a sum is "not an error" citing it (`--why false-alarm --evidence footnote --cites fn:N`), not a misprint (R52).

Never edit `events.jsonl`, readings or exports by hand. Never `git commit`.

## When a command points you there

The docs are reference, not reading for the start:
- [docs/model.md](docs/model.md): what dig-a is
- [docs/commands.md](docs/commands.md): commands
- [docs/readers.md](docs/readers.md): readers
- [docs/review.md](docs/review.md): doubts, claims, fields
- [docs/faithful.md](docs/faithful.md): structure
- [docs/citations.md](docs/citations.md): references and notes
- [docs/names.md](docs/names.md): names
- [docs/reasons.md](docs/reasons.md): reason codes

The maintainer's standing requests are in [docs/requests.md](docs/requests.md). A change to a tool, check or brief must not go against them.
