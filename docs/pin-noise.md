# OCR noise in pin (R49)

An OCR word that cannot be the printed figure is `ocr_noise`, not a disagreement.

## The rule (`pin.noise_why`)

| code | when | example |
|---|---|---|
| `digits` | digit count off by more than 1 (more than 1 + len//6 for figures of 6+ digits) | 88 read `948723958742723423`; 364 read `1` |
| `letters` | 2+ letters or symbols in the word (not separators, brackets, I/l/\|) | `X××8874`, `20mg`, `St5` |
| `rows` | box taller than 1.75 row heights (span rows counted) | one word read down a column |
| `conf` | engine confidence under 0.3 | |

- Stays a disagreement: one digit dropped or added (88/8, 88/888), any same-length other value (88/36, 1 637/1 687), one odd letter (`40S` for 498).
- `near` and `wider`: only `letters` applies (their digits are the figure's, one off).
- Close-up readings (`crop`) and the engines' words on the box: `digits`, `letters`, `conf` on the whole read ("18 186" for 88 is 5 digits).

## What it does

- Sidecar cell: `status: ocr_noise`, `token`, `box`, `engines`, `conf` kept; `noise` (codes), `noisy` (the status it had).
- Counted as a figure, untraced (`counts.ocr_noise`); listed by `pin --list` and `harness done` as noise, no value.
- Never: a `check:pin` doubt, an "OCR reads otherwise" mark or count (viewer `OCR_OFF`), a value offered in a cell's story.
- Viewer story of near/differs/wider cells: `ocr`/`crop` keep plausible reads only; the rest go to `ocr_noise`/`crop_noise` with `why`.
- `check` closes an old `check:pin` doubt whose cell is now noise ("closes now", note names the word and why).

## Versions

- `pin.NOISE_CODE` (now 1) in the sidecar as `noise`. Raise it when the rule changes.
- A sidecar with a lower one is reclassified in memory by `pin.load` and the viewer's counts (no re-pin).
- `dig-a pin-noise [BOOK]` lists per book what moves; `--write` stores it (all books: about 6 s).
- A stale sidecar is judged on the settled values of now; a re-pin redoes it.

## Measured (2026-11-13, all sidecars)

| book | differs → kept / noise | near noise | wider noise | "OCR reads otherwise" unchecked |
|---|---|---|---|---|
| Indisch 1940 | 1477 → 734 / 743 | 8 | 1 | 3457 → 2715 |
| IIA 1938-39 | 227 → 16 / 211 | 2 | 2 | 430 → 234 |
| French 1928 | 191 → 132 / 59 | 1 | 2 | 2299 → 2242 |
| Mulhall 1899 | 101 → 45 / 56 | 8 | 2 | 254 → 196 |
| FAO 1949 | 31 → 25 / 6 | 2 | 1 | 57 → 51 |

- Tall boxes: 0.1% of traced words exceed 1.75 row heights (2.0: 0.07%), so `rows` rarely hits a real word.
- IIA's noise is mostly two-line year heads (`1928-29/1932-33`) read in pieces and columns read as one word.
- Open doubts: none raised by `check:pin` sits on a noise cell (2 open `check:pin` doubts in all books, both French, both plausible readings: 104.423/101.421, 1?3/158). 7 open doubts by readers/agents sit on noise cells; they rest on other evidence and are left alone.
