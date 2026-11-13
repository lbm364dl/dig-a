# When a value looks wrong

Do not patch it in your own analysis.

1. `diga trace REF`: how it was read, what happened to it; for a failing sum, what diga tried (`tried:`) and the cell it points at.
2. `diga view REF`: read the print yourself.
3. Then one of:
   - the reading is wrong: `diga fix REF --to … --expect … --seen "…" --reason …`
   - the print says the same: `diga confirm REF --seen "…"`
   - the book is wrong: `diga confirm … --outcome "misprint kept" --why misprint[,sum-off|transposed…]` and `diga note`
   - cannot tell: `diga flag REF --reason … --why CODE`
   - a digit you cannot read: `diga hold REF --to "7?6" --seen … --use … --why CODE --evidence CODE --decision …`
   - codes from `diga reasons` ([reasons](reasons.md)); none fits: `other`, and say it in the text.
4. `diga stale` your exports and re-export.
