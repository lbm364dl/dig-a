# Doubts a person may want to see

An agent that cannot settle a doubt from the page still decides what to use, and says so.

- `dig-a decide REF --decision "…" [--use VALUE --evidence CODE] [--why CODE]`: a suggestion for whoever uses the figure. The content keeps what is printed.
- `dig-a review [slug] --by NAME`: a page on this computer with each such doubt, its crop, the readings, the decision, and buttons: accept the decision, it is printed as recorded, or it is printed as … (`--all` adds doubts still being worked; `--out file.html` writes a snapshot without buttons).
- Two separate questions per cell: what is printed, and what to do about it. Answering one does not answer the other.
- Exports carry `value_printed`, and beside it `value_suggested`, `suggestion` and `suggestion_status`.
- Keep these few. Most doubts are settled by looking; this is for print that cannot be read or a book that contradicts itself.

## A figure changed against what the readings agree on (R85)

- Two readings of a page that agree on a figure are evidence. One more look that says otherwise is not enough by itself, least of all on digits that look alike.
- `dig-a fix` on such a cell (two kept readings or more, all with the old figure) looks for arithmetic:

  | what dig-a finds | what happens |
  |---|---|
  | a sum that did not close closes with the new figure | the change stands; `fix` says which sum backs it |
  | no sum decides | the change stands, and a doubt is left open for a person (`disagreement:overruled`), with the new figure to use meanwhile and the readings' figure named |
  | a sum that closed no longer does | the same doubt, and it says which sum broke |

- One reading only, or readings that differ: no rule; the fix is a fix.
- Seen on Mappas pdf 187: both readings had `493`, a step changed it to `403` on the OCR's word and raised nothing; the reviewer reads `493`.

## Settled by evidence: not a question for a person (R82)

- What the print does not show but other print settles is restored by the agent, with a claim dig-a checks. It is then shown as "restored from evidence", for information; nobody is asked.
- `dig-a decide REF/rNNN/col --issue iNNN --decision "…" --use VALUE --settled-by CLAIM [--settled-by CLAIM]` (with `--why`, `--evidence` as always).
- Two claims:

  | claim | says | checked |
  |---|---|---|
  | `sum:TOTAL=PART+PART+…` | the printed total is the sum of these printed cells, the doubted cell among them | with VALUE in its place the sum closes exactly |
  | `same:CELL` | the same words or figure are printed whole in another cell | that cell holds VALUE |

- A cell is `rNNN/col` of the same table or `pN/part/rNNN/col` of another part. Every other cell of a claim must be readable (no `?`).
- The value must fit what the cell shows: every printed character is there, in order, and each `?` stands for one character the print does not show (`?815$277` fits `1.815$277`, not `815$277`).
- A cell counts once in a sum, and no other cell of a claim may be unclear or carry an open doubt.
- Name every printed relation that runs through the cell, one `--settled-by` each (its block's total, the page total, a rate times a value): all must hold. If any one of them leaves another value, the evidence leaves two readings and a person is asked: do not restore.
- A claim is checked again whenever it is shown and at hand-in: when a cell of it changes or is doubted, the cell goes back to a person.
- A claim that does not hold is refused, with the numbers. The doubt then stays a question for a person: say what you tried in the decision.
- The cell is not changed: it keeps what is printed (`14.081$26?`), and exports carry the value to use.
- A person is asked when the evidence leaves more than one reading, or none. Not when it leaves one.
- A doubt a check raised and no agent has looked at waits for an agent, not for a person: look, then settle it, restore it with a claim, or decide and leave it for a person.

