# When a value looks wrong

Do not patch it in your own analysis.

1. `folio trace REF`: how it was read, what happened to it; for a failing sum, what folio tried (`tried:`) and the cell it points at.
2. `folio view REF`: read the print yourself.
3. Then one of:
   - the reading is wrong: `folio fix REF --to … --expect … --seen "…" --reason …`
   - the print says the same: `folio confirm REF --seen "…"`
   - the book is wrong: `folio confirm … --outcome "misprint kept" --why misprint[,sum-off|transposed…]` and `folio note`
   - a footnote or heading explains it (a total that "includes those whose sex is unknown"): `folio confirm … --outcome "not an error" --why false-alarm --evidence footnote --cites fn:1 [--cites head:"Tot. (1)"]`
   - settled before with another outcome: `folio confirm REF --issue iNNN --resettle --outcome … --note "why it changed" --seen …`
   - cannot tell: `folio flag REF --reason … --why CODE`
   - a digit you cannot read: `folio hold REF --to "7?6" --seen … --use … --why CODE --evidence CODE --decision …`
   - codes from `folio reasons` ([reasons](reasons.md)); none fits: `other`, and say it in the text.
   - an explanation resting on a footnote, heading or another table cites it: `--cites` ([citations](citations.md)).
4. `folio stale` your exports and re-export.
