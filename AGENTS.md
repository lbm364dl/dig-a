# Rules for agents

The tool is **dig-a** (DIGitize Anything, pronounced like the verb *dig*; the Python package is `diga`), from scanned pages to structured data, traced to the print. Formerly folio: `folio …` still runs it.

What you read, doubt and fix stays in the record under your name (`--by` or `FOLIO_BY`; `DIGA_BY` works too).

- Never edit `events.jsonl`, readings or exports by hand. Use the commands.
- Do not `git commit`: several agents work at once and one commit sweeps in the others' half-done work. The coordinator commits.
- A correction needs `--seen`: what is literally printed.
- Arithmetic, disagreement and votes say where to look, not what to write.
- Transcribe what is printed. A misprint stays, with a note.
- Use `--expect` when fixing. Leave a doubt open rather than guess.
- What the print does not show but other print settles (a sum that closes one way, the same words printed whole elsewhere) is not a guess and not a question for a person: restore it with a claim dig-a checks (`dig-a decide … --use VALUE --settled-by sum:… | same:…`, [docs/review.md](docs/review.md)). A person is asked only when the evidence leaves more than one reading, or none.
- A doubt, held digit or misprint says why with codes from `dig-a reasons` (`--why`, `--evidence`) beside the text ([docs/reasons.md](docs/reasons.md)). None fits: `other`, and the text says it.
- An explanation that rests on the print elsewhere cites it: a footnote (`--cites fn:1`), a heading (`head:"Tot. (1)"`), another cell, row or table (`r019/col`, `p49/t8b`). Understood a settled doubt better later: settle it again (`confirm --issue iNNN --resettle`), never leave the old outcome ([docs/citations.md](docs/citations.md)).
- Keep `_ref` with any value that leaves dig-a.
- Every element gets a name a reviewer understands: the printed number and title, else your short words (`dig-a name`, [docs/names.md](docs/names.md)). Ids are dig-a's, not the reader's.
- Extraction is faithful: record the print's structure (header, row roles, values printed across columns), never resolve it ([docs/faithful.md](docs/faithful.md)). Tidy tables are a later, separate step.
- A picture is not text. A drawing, a diagram, a seal, a symbol, a drawn or ancient form of a character that no character of the type writes faithfully: keep it as a picture with its box (a figure element, a cell that is ▣, or ▣ inside a text with its own box: `dig-a pin REF --from-file` with `"figures"`), and say what it shows where it helps. Never write a look-alike character for it, whatever a reading proposes ([faithful](docs/faithful.md)).
- A mark for "the same as above" (`»`, `"`, `„`, `do.`, `idem`) is typed as printed; dig-a reads the value above for it. That reading is a default, not a fact about your page: look at `dig-a repeat REF`, and where a mark is not a repeat mark (inches, seconds, a sign of the table's own) or stands for something else than dig-a takes, say so with what the print shows (`dig-a repeat … --not | --stands-for VALUE --seen "…"`, [docs/faithful.md](docs/faithful.md)).
- A table's column heads are recorded once, as the table's printed header (`dig-a structure`, `dig-a header`). Never type them again as lines of the page head, a text or the notes: the page head holds what is printed above the table (running head, page number, title, source, unit).
- Everything printed is content: titles, headings, units, footnotes, marks, margins. Leave nothing out without a reason, and write the reason in `method/`. `dig-a coverage` shows what no element holds.
- What the page points to elsewhere in the book is found and linked, wherever it is printed: a footnote mark, "See notes at end of table", "(continued)", "see Table 12", "Eq. (3)", a key of units or symbols printed once. Notes belong to the table wherever they are printed: find them, extract them, link them; say plainly when the book prints none, and only after the whole book was searched: `dig-a find BOOK "…" --whole` reads the pages nobody could search yet with the local OCR (once, kept for everyone after you). Extract what your pages cannot be read right without (notes, a key, a shared header, an equation), as a small element on its own page; link the rest to its page; never more ([docs/citations.md](docs/citations.md), `dig-a refs`).
- A reading is an answer, not a fact, and the model does not answer alike twice. When an answer is poor (text missing, no places, the page's build not given, a table not recognised), ask again: the same question, with a hint of what you see, on a region, or with another reader; compare and keep the best, or say it yourself (`dig-a block`, `dig-a pin --from-file`, a correction with `--seen`). The tools serve your judgment of the page; none of them decides it. Two or three tries, then report what still lacks.
- Say what you did not verify.
- Improve as you go. When you see a gap or a possible improvement (in a prompt, a hint, a check, the tool), try it on a few pages, measure it with `dig-a quality`, keep it if it helps, and record it in `method/experiments.toml`. Reporting an idea without trying it is not done.
- Stuck on a layout (spreads, panels, clipped digits, boxes, totals)? `dig-a lessons "<topic>"` shows how the other books handled it. Test before adopting: each book is different.
- If `harness next` says a PROJECT step is due, stop and report: a project step changes dig-a itself and is given to one agent on its own. A BOOK improvement step you do yourself.
- End every unit report with a `harness:` line (it is filed and counted until fixed: `dig-a complaints`): what in the brief, the checks or dig-a itself got in your way. A project step turns recurring lines into changes to dig-a (docs/harness.md).
- An item of your list that asks you to look, where the page is right as it stands: answer it (`dig-a looked WHERE --item KEY --seen "…" --because "…"`, the item gives the command). Do not change the page to make the item go away.
- Never change a cell or a column name, or make up an element or a method line, to please a check: report the check instead. Correcting a name to what the page prints (`dig-a rename-column`) is not that: do it.
- Before you report, look at `method/experiments.toml` for open entries (no `result`) that your pages could answer, and answer one.

- Before you settle a unit, read the maintainer's comments on its pages (`dig-a comments BOOK --page N`), act on them, and answer each (`dig-a comments BOOK --answer cNNN --text "…" [--close]`). A comment about a tool, not a page, is answered and filed as a complaint scoped to dig-a. Write the answer for the reviewer, who knows the book and not dig-a: what was wrong on the page and what it reads now, or what a tool change means for the book. No file names, functions, commands or ids; "Fixed." is enough when it is all there is. Every comment also goes into the complaints ledger (`dig-a complaints BOOK --file UNIT --text "comment cNNN: …"`): a real error the reviewer found means the checks missed it, so file why, and fix the cause (a check, a brief rule, a tool) the same way you would a recurring complaint. Before fixing, ask how far the comment reaches: this cell, this table, this book, or every book. Find the other cases (same layout, same tool fault, same legacy gap) with dig-a's searches, count them per book, and file the complaint at that reach (`--scope … dig-a` when it holds beyond the book), so a project step takes it; fix what is in your reach and say what remains. `--answer` refuses until the cause is recorded: file the complaint first (it is found by the comment id), or say `--no-error "why"` when the page had no error. `harness next` and `done` list the open comments on the unit's pages.
- The maintainer's standing requests are in [docs/requests.md](docs/requests.md). A change to a tool, check or brief must not go against them.

Then read:
- [docs/method.md](docs/method.md) before reading more than a page or two of a book
- [docs/working.md](docs/working.md) while working a table or section
- [docs/wrong-value.md](docs/wrong-value.md) when a value looks wrong
- [docs/review.md](docs/review.md) when you cannot settle a doubt yourself
- [docs/everything.md](docs/everything.md) for what counts as done
- [docs/commands.md](docs/commands.md) for the commands
