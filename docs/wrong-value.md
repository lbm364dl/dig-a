# When a value looks wrong

Do not patch it in your own analysis.

1. `dig-a trace REF`: how it was read, what happened to it; for a failing sum, what dig-a tried (`tried:`) and the cell it points at.
2. `dig-a crossread REF`: the readers again, on a crop of the cell (the first reading was on the whole table; R108, [readers](readers.md#asking-the-readers-about-cells-r108)); where it says LOOK, `dig-a view REF` (several cells: one contact sheet) and read the print yourself.
3. Then one of:
   - the reading is wrong: `dig-a fix REF --to … --expect … --seen "…" --reason …`
   - the print says the same: `dig-a confirm REF --seen "…"`
   - the book is wrong: `dig-a confirm … --outcome "misprint kept" --why misprint[,sum-off|transposed…]` and `dig-a note`
   - a footnote or heading explains it (a total that "includes those whose sex is unknown"): `dig-a confirm … --outcome "not an error" --why false-alarm --evidence footnote --cites fn:1 [--cites head:"Tot. (1)"]`
   - settled before with another outcome: `dig-a confirm REF --issue iNNN --resettle --outcome … --note "why it changed" --seen …`
   - a cell that is not a figure (`check:figure`, `78!`): read the print; a misread is a `fix` with `--seen`; a sum that closes with the reading is no proof of what is printed
   - a figure typed where the vision model read another (`check:typed`, R111): the readers on the cell's crop first (`dig-a typed REF --crossread`); where they still disagree, your eye: as typed, `dig-a confirm REF --seen "…"`; else `dig-a fix … --seen "…"`
   - cannot tell: `dig-a flag REF --reason … --why CODE`
   - a digit you cannot read: `dig-a hold REF --to "7?6" --seen … --use … --why CODE --evidence CODE --decision …`
   - codes from `dig-a reasons` ([reasons](reasons.md)); none fits: `other`, and say it in the text.
   - an explanation resting on a footnote, heading or another table cites it: `--cites` ([citations](citations.md)).
4. `dig-a stale` your exports and re-export.
