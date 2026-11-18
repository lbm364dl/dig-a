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
- `dig-a decide REF/rNNN/col --issue iNNN --decision "…" --use VALUE --settled-by CLAIM [--settled-by CLAIM] [--with rNNN/col=VALUE …]` (with `--why`, `--evidence` as always).
- Three claims:

  | claim | says | checked |
  |---|---|---|
  | `sum:TOTAL=PART+PART+…` | the printed total is the sum of these printed cells, the doubted cell among them | with VALUE in its place the sum closes exactly |
  | `same:CELL` | the same words or figure are printed whole in another cell | that cell holds VALUE |
  | `rate:CELL=BASE*RATE@SOURCE` | the figure CELL is computed from the printed figure BASE by a printed rate (a duty at 7 per cent of a value, a share of a total); the doubted cell is CELL or BASE; RATE is `7%`, `1½%` or `0.015`; SOURCE is where the rate is printed: a cell (`r003/taxa`) or a heading (`head:TEXT`) | SOURCE states the rate; every reading of the doubted cell is tried, and exactly one leaves CELL within the tolerance of BASE × RATE: the book's `sum_tolerance`, else one unit of the last printed place of CELL |

- A rate is printed rounded or truncated, so `rate:` is not an equation. A cut last digit of a duty usually leaves two or three readings within one unit (Mappas pdf 56: 1½% of 6.443$820 is 96$657 and 0.3 réis, and both `96$657` and `96$658` come within one réis of it): refused, a person is asked. A hidden digit higher up leaves one (pdf 78: 7% of 2.825$668 is 197$796 and 0.76 réis; of `197$7?6` only `197$796` comes near). Cite where the rate is printed, not a ditto mark under it (`»`).
- A cell is `rNNN/col` of the same table or `pN/part/rNNN/col` of another part. Every other cell of a claim must be readable (no `?`), except in a sum as below.
- The value must fit what the cell shows: every printed character is there, in order, and each `?` stands for one character the print does not show (`?815$277` fits `1.815$277`, not `815$277`).
- A cell counts once in a sum, and no other cell of a claim may be unclear or carry an open doubt, with three exceptions in a `sum:`:
  - A cell already restored from evidence (its open doubt carries a value to use and a checked claim that still holds) counts by its value to use. A chain is followed; when the restored cell's own claim stops holding, so does this one. A claim that comes back through the cell itself rests on itself and does not count.
  - The total, when its only open doubt is the sum doubt on this very sum (the same total and lines: the gap the unread digits explain).
  - Several held cells of one sum restored together: `--with CELL=VALUE`, one for each other cell. dig-a tries every reading of their hidden digits (each `?` a digit) and accepts only when exactly one assignment closes the sum and it is the values given; each cell's open doubt is decided with the same claim. Two blots at the same place value leave several and are refused with the count (Mappas pdf 29, `93.57?$865` and `3.08?$000`: four pairs close). Pdf 58: `3.731$60?` and `10.133$3?5` under the block total 126.988$984 with the Transporte: only `3.731$600` with `10.133$365` closes.
- Name every printed relation that runs through the cell, one `--settled-by` each (its block's total, the page total, a rate times a value): all must hold. If any one of them leaves another value, the evidence leaves two readings and a person is asked: do not restore.
- A claim is checked again whenever it is shown and at hand-in: when a cell of it changes or is doubted, the cell goes back to a person.
- A claim that does not hold is refused, with the numbers. When a carried line ('Transporte', role carried) of a column of the claim is not among its terms and the sum is off by exactly that line, the refusal names it (`+rNNN/col`): the page's carried line is a term of the block it opens (mappas c027, p58 Manteiga). An unknown `--evidence` or `--why` code is refused with the nearest code named (`sum`: column-sum); the codes are not widened. The doubt then stays a question for a person: say what you tried in the decision.
- The cell is not changed: it keeps what is printed (`14.081$26?`), and exports carry the value to use.
- A person is asked when the evidence leaves more than one reading, or none. Not when it leaves one.
- A doubt a check raised and no agent has looked at waits for an agent, not for a person: look, then settle it, restore it with a claim, or decide and leave it for a person.

