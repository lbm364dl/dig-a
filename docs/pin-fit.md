# Boxes for figures the OCR did not find (c009)

A figure with no box of its own: no OCR word (`no_token`, a grid guess) or only a word that cannot be it (`ocr_noise`).

## What pin does (`pin.look_short`, PIN_CODE 4)

| step | rule |
|---|---|
| where | its row's height and its column's x-range, from the words traced there (`fit.from: row-col`); else its grid slot (`slot`) |
| ink | glyph-sized ink near the row's middle, the rightmost run; faint print joined (a looser threshold where the strict one breaks a glyph) |
| plausible | glyphs = digits ± 2; width 0.45-1.7 × that many of the page's traced digits (a `1` may be thinner) |
| read | close-up, upscaled and binarised, both engines; a `1` by its shape; the page's own digits (`engines: glyphs`, each glyph matched to the traced figures' glyphs, ≥ 0.75 and 0.08 ahead); the vision model last |
| result | read as settled: `traced`, `how: crop`, `tight`; not read: `ink`, `how: ink` ("printed, not read") |
| record | `fit`: from, glyphs, digits, width, glyph_score, or `none` (why: no place, no ink, glyphs, width); a noise word kept in `noise_token` |
| once | a figure's ink is never given to a second cell |

## Catching up stored pins

- `dig-a pin-fit [BOOK|BOOK/pN[/EL]] [--write] [--paddle] [--list]`: the same look over sidecars of code 3, no re-pin; marks them code 4.
- RapidOCR alone by default (no Paddle start a page); `FOLIO_PIN_VLM=0` keeps the vision model out.
- Older code (1), or a stale sidecar: left for `dig-a repin`.

## By hand

- `dig-a pin REF/ROW/COL --box X0 Y0 X1 Y1 --fit`: a rough box round the figure (from `dig-a view REF --cells`), made tight on its ink and checked against the settled value (glyphs per digit). Refused with the reason when there is no ink.
- `--auto --fit`: the rough box from its row and column.
- `harness refresh-list` lists what is left per unit (`pins`: "figures with no box of their own").

## Measured

See the R2 row in [requests.md](requests.md).
