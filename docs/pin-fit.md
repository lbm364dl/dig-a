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
| keyed (PIN_CODE 8, checklist 39: the refresh kind `pins` asks accepted units' pages pinned by older code again) | a figure whose footnote key is held aside (`^4^`, `11)`, `⁴`) is a figure: the key is put back before it for matching only, a word or a close-up reading the key run into the figure (`41` for `1` with key 4) is the figure, and the key's glyph may be in the run (glyphs = digits + key digits ± 2). A word of the key's length in digits more, before the figure (`034` for `34` with key 6: the raised key read as another digit), is the figure too, marked `its key read as another digit`; without a key it stays `wider`. Before, a `^N^` key made the cell text, boxed on its grid slot and passed as boxed (fao-crops-1955: 1184 cells) |
| again | a figure the order rule sends back to its grid slot after the look (its word on another row's line, `unplaced`) gets the same look, once |
| estimate | a figure still on its grid slot says why on the cell: the viewer's card ("Box estimated from the row and column, not fitted to the print: …"), `pin --faults` and hand-in name the reason and `--auto --fit` (`pin.approx_why`, `placement()["estimated"]`) |

## Catching up stored pins

- `dig-a pin-fit [BOOK|BOOK/pN[/EL]] [--write] [--paddle] [--list]`: the same look over sidecars of code 3, no re-pin; marks them code 4.
- RapidOCR alone by default (no Paddle start a page); `DIGA_PIN_VLM=0` keeps the vision model out.
- Older code (1), or a stale sidecar: left for `dig-a repin`.

## By hand

- `dig-a pin REF/ROW/COL --box X0 Y0 X1 Y1 --fit`: a rough box round the figure (from `dig-a view REF --cells`), made tight on its ink and checked against the settled value (glyphs per digit). Refused with the reason when there is no ink.
- `--auto --fit`: the rough box from its row and column.
- `harness refresh-list` lists what is left per unit (`pins`: "figures with no box of their own").

## Measured

See the R2 row in [requests.md](requests.md).

# Figures in digit groups (PIN_CODE 6)

A figure printed with thin spaces between its digit groups ('1 130', '12 345') was boxed on its last group only: one engine's word box
over '130' was kept when the engines' words were united (fao-crops-1952 p43: Paddle's box, Rapid's held all four), and `pin --fit`
kept the rightmost run of glyphs, broken at the thousands gap (p54 '3 190' fitted on '190'). Status `traced`, nothing said.

| step | rule (`pin.grow_left`, `pin.widen_short`, `pin.fit_run`) |
|---|---|
| which | a traced figure of 4+ digits (`token`/`crop`, not a hand box, no bracket held apart) whose box is narrower than 0.9 × its glyphs × the page's digit width and holds fewer glyphs than the figure prints |
| glyphs | digits plus tall marks (`$`, `£`, brackets, letters; not points, commas, signs); a piece of ink counts as many digits as its width holds (touching digits); commas and points that reach a glyph's height (old-style faces) are passed over |
| widen | the glyphs to the left on the same line, right to left, while fewer than the figure's: a group gap under 0.6 figure heights or a thousands gap up to 1.6, groups of at most 3 digits, never past the cell boxed before it on the row, never at or past a raised glyph (a key) |
| result | completed exactly: the box grows to them (`grown`: glyphs added); not completed, with figure ink beside the box that it leaves out (left in reach, or a digit cut at its right): `short` ("3 of the 4 glyphs of '2.345'"), a placement fault in `pin --faults` and at review; counted short with no ink beside it (old-style figures, digits run together): left alone |
| --fit | the same growth from the rightmost run inside the drawn box; where the cell has a footnote key set aside, a raised glyph at the run's left end (a key printed close before the figure, '12) 3766') is left out; the glyph check counts glyphs as above |
| never | a hand box (`how: agent`) is applied over the trace and is not touched; values, statuses and keys are not touched |

Catch-up: `dig-a pin-widen [BOOK|REF] [--write]` applies it to stored pins of code 4-5 that are current, no re-pin, no OCR (all books in
about two minutes); stale pins and code 1 are left for `dig-a repin`. Until it runs, the refresh list says every pinned element is
"pinned by older code (pin 4, now 6)", and a refresh run re-pins each such page in full as its mechanical step.

Measured 2026-11-19 over every table of every book (`dig-a over`, the stored boxes against the catch-up's; 3 106 elements, 104 stale
not measured). Boxed short by narrow.py's rule (a traced figure of 4+ digits under 0.6 × the page's median width a digit), hand boxes
left out: fao-crops-1952 21 → 1, fao-crops-1949 41 → 4, indisch 12 → 4, tabgencom 6 → 1, censo 1 → 0, iia 1 → 1, all books 82 → 11;
of the 11 left, 5 are now said `short` (the italic '1 440', '1 390' whose last group is one piece of ink its width counts as two
digits; tabgencom p109 '550.780'), 4 are boxed whole (Indisch p168 years: the page's median misleads the rule) and 1 is a key read into the figure (fao-1949
p22 '10,13) 5.2'); iia p355 '112,9' has its ',9' outside the box and is not said (a digit after a comma further than a group gap).
Boxes changed 1 021 (fao-1952 148, fao-1949 149, indisch 624, tabgencom 69 of 34 895 figures of 4+ digits, iia 7 of 9 903, mulhall
17, mappas 5, censo 2), every one grown to the left; said short 49 (iia 12, indisch 16, tabgencom 9, fao 7, mappas 3, mulhall 2);
hand boxes changed 0. Keys: the 5 cells with a key set aside whose box grew (fao-1952 p39, p41, p48, p80; indisch p104) were looked
at, the key stays out; `--fit` on a rough box over the column (simulated on 125 677 figures) took 91 raised keys out of the run, all
on cells with a key. Samples of the grown and the short were looked at on the scan in every book.

# A fit is the whole figure

`pin --fit` returned a box over part of a figure and passed it: fao-crops-1952 p201 '8 645' fitted on the '8' (its '645' one piece of
ink wider than 1.5 figure heights, left out as no glyph; 2 glyphs for 4 digits passed the ± 2 check); Indisch p158 '3 065' on '30';
tabgencom p80 '52.007' on a '109'. Such boxes stood as boxed, nothing said.

| step | rule (`pin.fit_box`, `pin._ink_blobs(wide=True)`, `pin.narrow_why`, `pin.narrow_fits`) |
|---|---|
| ink | in a fit, a piece of a figure's height wider than one glyph is kept (digits printed touching), counted as many digits as its width holds (`glyphs`); only at the strict threshold and when a fifth of its box is inked (the looser threshold joins a grey or stained ground into wide pieces). The trace's own looks (`look_short`, `widen_short`) are unchanged |
| width | the digits' width at the page's digit width (median of the traced figures' boxes a digit), a `1` half a digit; a fraction's small digits ('2 1/2' printed '2½') not counted; a box as many figure heights high as lines printed ('1928 29/1932-33' on two lines) shares it among them |
| refused | a fit under 0.6 of that width (`NARROW_FIT`), or with fewer glyphs than digits under 0.85 of it (`SHORT_FIT`): "… part of the figure? draw it round the whole figure"; a cell with its key set aside whose fit took a wide piece and more glyphs than the figure prints (the key touching it, fao p25 '14,15)827'): "give the box round the figure alone, without --fit". A figure printed partly small or raised ('0,03⁵', Indisch p352) is refused too: its box is given without `--fit` |
| stored | the latest hand box of a cell that carries `fit` (made with `--fit`), under the same width rule, or with fewer glyphs than digits (as its fit counted them, for the value as it is) under 0.85 of it: a placement fault in `pin --faults` and at review ("its hand box fitted with --fit is …"), on pages with at least five traced figures; a confirmed box is not said. Never moved by dig-a: the unit draws it again |
| never | hand boxes without `fit`, values, statuses and keys are not touched |

Measured 2026-11-19 over every book (`dig-a over`, run 20261119T075708-tool-e6d8). Current hand boxes made with `--fit` (3+ digits):
1 069; under 0.6 × digits × the page's digit width (the triage's fitnarrow rule, current boxes only: rows renumbered since and retired
elements left out, which fitnarrow.py counted: IIA 33 → 6, tabgencom 5 → 2): Indisch 31, IIA 6, mappas 2, tabgencom 2, censo 1, fao 0,
42 in all. Said as placement faults now (every fitted hand box, 1-2 digit figures too): 175 (Indisch 115, censo 39, tabgencom 8, IIA 7,
mappas 3, fao-1949 1, fao-1952 1, Mulhall 1); the IIA period labels on two lines and Indisch p39's stacked figures that fitnarrow
counted are not. 27 of them were looked at on the scan, each a box over part of its figure, a column rule or the wrong row. Simulated
`--fit` on traced figures of 3+ digits (a rough box one digit wider than the word each side, up to 40 an element, 77 003 figures): whole
58 250 → 67 737, part 8 678 → 5 906, refused 9 677 → 2 866 (Mulhall 7 515 → 509: its touching digits are counted now), wider than the
word 398 → 494. Of the parts left, the ones sampled were a word box wider than its ink or a first group the rough box did not reach.

# A box far too large for its text

`placement` says a box that gives its text more than `LARGE_SHARE` (6) times the area its characters need, and more than
`LARGE_LINES` (8) of the page's lines high (`pin.too_large`: a one-line head boxed over half the page), for every boxed cell, with
that cell's own text and box. A confirmed hand box, a picture (▣) and a block that is only ▦ are not said. Before 2026-11-19 the check
sat inside the loop over narrow `--fit` boxes (it came with c027): it ran once for each narrow fit, with the text and box of the last
boxed cell, so a box far too large was said only by chance.

A block of a text that stands for a table printed on the page (`pin.table_blocks`) is measured like ▦: its box is the table's extent,
its text the table's head words or its cells, not text boxed too large. It stands for a table when the reading's (or an agent's) role
for it is `table`, its part is a table element of the page, its text begins '→ table:', or, in a text read as the page's blocks, its
box covers at least 0.8 of a table element's place there (`TABLE_COVER`) and that table fills at least half of the box
(`TABLE_FILL`). Never from its words alone ('|' between words), and never by its box in a text read line by line (a page's head, its
footnotes): there a line boxed over a table is the fault itself (tabgencom pdf 358: a 17-character footnote traced over the page).

Measured 2026-11-19 over every live element (`dig-a over`, run 20261119T091957-tool-0aa2), suspects with 'times the area':
before 0 in every book; with the check back in the loop, 22: Indisch 10 (p89 text l021; p149 head r017, r018; p150 footnotes r001,
head r011; p167 head r015; p168 head r024; p169 head r011; p344 head r006; p345 head r006), tabgencom 6 (pdf 75 text l425, l456,
l459; pdf 358 footnotes r001, head r001; pdf 359 footnotes r001), Mulhall 1899 4 (pdf 36 hd r001; pdf 49 hd r002, r006; pdf 51 hd
r002), Crockett 1 (p51 b011), 字源 1 (pdf 1106 page r001); table blocks change none of them. Five Indisch ones were looked at on the
scan, each a real fault: 'Javaaneche' boxed over the spread's title and heads, four of the head's own notes on the page traced to
words over the whole table. With every confirmation set aside (in memory), table blocks said too large: 177 → 0 (censo 151, fao-1952
16, iia-1938-39 4, tabgencom 3, fao-1949 2, mappas 1); the box rule alone, before it was limited to texts read as blocks, took 8 lines
of Indisch heads and footnotes and tabgencom's footnote for tables, and is no longer used there.
