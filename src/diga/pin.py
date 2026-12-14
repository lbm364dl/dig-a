"""Pin: where on the page each settled cell is printed.

`pin_element` matches an element's settled cells to word boxes (words.py) and gives every cell a box in permille of the page:
  how = token   the box of the printed word or figure itself
        crop    the same, found by the second look: the cell's slot read again at 500 dpi (`crop` keeps what each engine read there)
        grid    a slot of the table's grid (a dash, a blank, a figure no word was found for)
        agent   a box an agent gave by hand (`dig-a pin REF/row/col --box ...`); it wins over everything else
        ink     a one- or two-digit figure no engine read: the box of its ink, found in the slot (status ink)
  status = traced | near | wider | differs | no_token | ink | dash | blank | text | ocr_noise
        ocr_noise  the word in the slot cannot be the printed figure (R49, `noise_why`): kept with `noise` (why) and `noisy` (the status
                   it had), counted as an untraced figure, never a disagreement, a doubt or a value offered

The sidecar `pages/<page>/<element>/pin.json` is derived and goes stale when the element's version changes; an agent's box lives
in the element's log and survives a new pin. A box is a place to look, never proof of the value.
"""
from __future__ import annotations

import collections
import json
import math
import re
import statistics
import unicodedata

from . import lib, numfmt, structure, words
from .element import Element, label_of
from .items import working_copy

DASH = re.compile(r"^[\s\-_‒–—−~.·]+$")
FIG = numfmt.FIG          # the default figure; a book's own marks (numfmt.figure_re) are added by isfig(v, fmt)


# The version of the code that makes the boxes. Raise it when a change to pin.py or words.py moves boxes (a sidecar made with a lower
# one is "outdated": `dig-a repin` lists and redoes those pages; the viewer and `harness status` say so). 1: before it was recorded;
# 2: figures whose digits the scan breaks in two fitted whole (French c010), heads, notes and prose boxed (project step 14);
# 3: a word glued over several cells with the column rules between them shared out, a rule read as an extra 1 traced (Indisch c005).
# 4: a figure whose only word is OCR noise, or with no word, boxed on its ink where its row and column are (Indisch c009); see fit_stored.
# (5 was tried 2026-11-14 as a rule for every book from one page, Crockett pdf 200: it is now the per-book option `pin_order` below.)
# 6: a figure printed in digit groups ('1 130') whose word's box holds only its last group is boxed over all its groups on the ink, or
#    said `short` (a placement fault): widen_short; stored pins of code 4-5 catch up without a re-pin (`dig-a pin-widen`, widen_stored).
PIN_CODE = 8          # 7: a cell's box stays in its own table and column (R117): a text cell of a column of figures is matched in that
#                       column's x-range, a value takes no more words than it holds, a word one cell took no other takes, and the page's
#                       other tables bound it by their region or their last known place; a head cell out of reach of the first row
#                       is looked for just above the head cells found under it (R118). Stored pins catch up by `dig-a repin`.
WIDEN_CODE = 6        # the code widen_stored brings pins up to, without a re-pin (PIN_CODE 6); never more: 7 needs the trace run again
ORDER_CODE = 5        # the code order_stored brings pins up to, without a re-pin (PIN_CODE 5)

# The order rules (a value of several figures matched only by a line printing all of them; a figure's decimal point agreeing; a box kept
# on its row's line) came from one page (Crockett pdf 200) and are NOT applied to every book: a book's agent turns them on, with
# evidence from its own pages, by "pin_order": true in its source.json. Off, pin behaves as before. A rule seen on one page belongs to
# that book (its method, hints, checks), not to dig-a for every book (docs/requests.md R58).
_ORDER = {"on": False}


def order_on(slug: str) -> bool:
    try:
        return bool((lib.read_json(lib.source_dir(slug) / "source.json") or {}).get("pin_order"))
    except Exception:          # noqa: BLE001  (no source: the rules stay off)
        return False
BOXED = ("token", "crop", "agent", "reading")   # … or a box the reading returned for the cell (R56: `pin REF --from-reading`)   # a cell whose box is a word's: from the page's words, from the second look, or an agent's
LINE_PER_INK = 1.9          # an engine's box against the ink it holds, in height (French pdf 227: 9.9 against 5.2)
CLEAN_FIG = numfmt.clean_re()          # the default; a book's parted figures ('14.081$260') by numfmt.clean_re(fmt)


def dg(s):
    return re.sub(r"\D", "", s or "")


def main_fig(v):
    """A settled figure without what is held apart in [ ]: '723[(102)]' (a bracketed count printed beside the figure, Indisch 57C) is 723."""
    return KEY_LEAD.sub("", re.sub(r"\[[^\[\]]*\]", "", v or "").strip())


KEY_LEAD = re.compile(r"^\s*(?:\^[(\[]?(\d{1,2}(?:\s*,\s*\d{1,2})*|[a-z]|[*†‡§]+)[)\]]?\^\s*|(\d{1,2}(?:\s*,\s*\d{1,2})*)\)\s+|⁽?([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2}(?:\s*,\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})*)[⁾)]?(?![⁰¹²³⁴⁵⁶⁷⁸⁹/⁄])\s*)(?=\S)")      # a footnote key printed before a figure: '11) 13', '10,13) 5.2'


_SUPDIG = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def lead_key(v):
    """The digits of a footnote key printed before the figure ('11) 13' -> '11'; FAO c001: the engines read '1113')."""
    m = KEY_LEAD.match(re.sub(r"\[[^\[\]]*\]", "", v or ""))
    return dg(next(g for g in m.groups() if g is not None).translate(_SUPDIG)) if m else ""


def apart(v):
    """The digits held apart in [ ] in a settled figure: '723[(102)]' -> '102'."""
    return dg("".join(re.findall(r"\[([^\[\]]*)\]", v or "")))


def fig_hit(d: str, a: str, t: dict, k: str = "") -> bool:
    """Does word `t` print the settled figure (digits `d`, bracketed digits held apart `a`)? Its digits are the figure's; or the figure and
    its bracket read as one word ('）116(116)' for 116[(116)]); or the figure with a bracket whose opening the print or the OCR lost
    ('10212)' for 102 and its (12), Indisch pdf 121)."""
    ds = t.get("ds") or ""
    if ds == d:
        return True
    if a and ds == d + a:
        return True
    if k and ds in (k + d, k[-1:] + d):          # the superscript key before the figure run into it ('1113' for key 11 and 13)
        return True
    x = t["text"].strip()
    return bool(d) and x.endswith(")") and "(" not in x and "（" not in x and ds.startswith(d) and 0 < len(ds) - len(d) <= 3


def isfig(v, fmt=None):
    return numfmt.is_figure(v, fmt) or (bool(KEY_LEAD.match(v or "")) and numfmt.is_figure(KEY_LEAD.sub("", v), fmt))


# ---- PIN_CODE 5: a cell's box prints the figure as settled, on its own row's line (Crockett pdf 200 r012/p_p) -------------------------
# The cell '1 4.1 4.0 3.9' (four figures set apart by space: a column printed without rules read as one cell) was boxed on a lone '39'
# printed on the line above (the heading '41 40 39' of the next block): a word printing a part of the value, of another format ('39' for
# '3.9'), on another row's line. Now: several figures are matched only by the words that print all of them on one line; a figure's
# decimal point must agree; a box stays on its row's line, rows keep their order down a column; what cannot be matched is left unplaced
# with a reason (`unplaced`), not boxed on a wrong word. See docs/pin-fit.md.
_PLAIN_FIG = re.compile(r"[*+\-–—−]?\d[\d.,·]*%?")


def figures_of(v, fmt=None) -> list[str]:
    """The separate printed figures of a settled value: '1 4.1 4.0 3.9' (set apart by space) is four, '44 43 42' three; '1 446', '12 345'
    (digit groups of one figure), '3.9' and '95 (39)' (a figure and its bracketed count) are one."""
    m = main_fig(v).strip()
    if not m:
        return []
    if numfmt.clean_re(fmt).fullmatch(m.lstrip("+-–—−*±")):
        return [m]
    parts = m.split()
    if len(parts) > 1 and all(_PLAIN_FIG.fullmatch(p) for p in parts):
        return parts
    return [m]


def point_of(s) -> int | None:
    """The digits after a figure's decimal point ('3.9' -> 1, '.39' -> 2, '4,25' -> 2), None when it prints none ('39'). A group of 3
    after the point is read as thousands ('22.889'), not a decimal, so the OCR's '22,889' and '22 889' agree with it."""
    x = re.sub(r"[^\d.,·]", " ", s or "").rstrip(" .,·")
    x = x[re.search(r"\d", x).start():] if re.search(r"\d", x) else ""      # a mark before the figure ('M.1939') is not its point
    m = re.search(r"[.,·](\d+)$", x)
    return len(m.group(1)) if m and len(m.group(1)) != 3 else None


def pointed(s) -> tuple:
    """The digit runs between points of a run of figures, spaces left out: '1 4.1 4.0 3.9' and the words '1' '4.1' '4.0' '3.9' are both
    (2, 2, 2, 1); a point the OCR dropped changes it."""
    x = re.sub(r"[^\d.,·]", "", s or "").strip(".,·")
    return tuple(len(p) for p in re.split(r"[.,·]", x))


def format_agrees(v, token, fmt=None) -> bool:
    """Does the word print the settled figure's format: its decimal point where the value has one, none where it has none.
    `fmt`: how the book prints its figures (numfmt, R80). A part mark the book declares (a cifrão) is not expected of an OCR word:
    the figure is compared as such a word can show it (numfmt.as_a_word; Mappas pdf 28: 39 of 41 figures 'read otherwise' by the OCR
    had every digit read and only the cifrão not)."""
    figs = figures_of(v, fmt)
    if len(figs) > 1:
        return pointed(" ".join(figs)) == pointed(token)
    return any(point_of(main_fig(w)) == point_of(token) for w in numfmt.as_a_word(v or "", fmt))


def line_match(v, cand: list[dict], H: float, skew: float = 0.0, fmt=None) -> tuple[list[dict], str] | None:
    """A value of several figures (`figures_of`) is printed by a run of words on ONE line, left to right, that spell all its digits.
    `cand`: the words (with `ds`) near the cell. Returns (run, 'traced' | 'near') or None: 'near' when the run's format differs (a
    point dropped) or one digit is off; never a word that prints only a part."""
    d = dg(main_fig(v))
    ws = sorted((t for t in cand if t.get("ds")), key=lambda t: yc(t) - skew * xc(t))
    lines: list[list[dict]] = []
    for t in ws:
        y = yc(t) - skew * xc(t)
        if lines and abs(y - statistics.mean(yc(u) - skew * xc(u) for u in lines[-1])) < 0.45 * H:
            lines[-1].append(t)
        else:
            lines.append([t])
    best = None
    for ln in lines:
        ln = sorted(ln, key=lambda t: t["box"][0])
        for i in range(len(ln)):
            run, ds = [], ""
            for t in ln[i:]:
                run.append(t)
                ds += t["ds"]
                if ds == d:
                    st_ = "traced" if format_agrees(v, " ".join(u["text"] for u in run), fmt) else "near"
                    if best is None or (st_ == "traced" and best[1] != "traced"):
                        best = (list(run), st_)
                    break
                if len(ds) > len(d) + 1:
                    break
                if len(ds) >= len(d) - 1 and len(run) >= 2 and lev1(d, ds) and best is None and _points(v) == _points(" ".join(u["text"] for u in run)):
                    best = (list(run), "near")          # a digit off (an index the OCR lost), the points all there: '38 37 36' is not '1 3.8 3.7 3.6'
    return best


def _points(s) -> int:
    return len(re.findall(r"(?<=\d)[.,·](?=\d)", main_fig(s or "")))


def run_token(run: list[dict]) -> dict:
    """One word made of a run of words on a line: their text, the box round them."""
    return {"text": " ".join(t["text"] for t in run), "ds": "".join(t.get("ds") or dg(t["text"]) for t in run),
            "conf": min((t.get("conf") or 0) for t in run), "engines": sorted({e for t in run for e in t.get("engines", [])}),
            "box": [min(t["box"][0] for t in run), min(t["box"][1] for t in run), max(t["box"][2] for t in run), max(t["box"][3] for t in run)]}


ORDER_RANK = {"traced": 0, "wider": 1, "near": 2, "ink": 3, "differs": 4, "ocr_noise": 5}
ORDER_HOW = ("token", "crop", "ink")


def _yp(c, skew):
    b = c["box"]
    return (b[1] + b[3]) / 2 - skew * (b[0] + b[2]) / 2


def band_faults(cells: list[dict], values: dict, pitch: float, skew: float = 0.0, skip: set = frozenset(), fmt=None) -> list[dict]:
    """The boxes that break what a cell's box must be (PIN_CODE 5). `values` {(row, col): settled value}; `skip` cells to leave (a span
    down rows sits between lines by design). Each fault {row, col, kind, why}:
      part    a value of several printed figures boxed on a word that prints only some of them
      format  a word whose digits are the figure's but not its decimal point ('39' for '3.9'): a weak match at most
      line    two cells of a column boxed on one printed line, or out of row order: the worse match is not its row's
      band    a box nearer another row's line than its own (the lines from the words traced in each row)"""
    out = []
    order = list(dict.fromkeys(c["row"] for c in cells))
    ri = {r: i for i, r in enumerate(order)}
    boxed = [c for c in cells if c.get("how") in ORDER_HOW and c.get("box") and c.get("status") in ORDER_RANK
             and (c["row"], c["col"]) not in skip]
    for c in boxed:
        v = values.get((c["row"], c["col"])) or ""
        tok = c.get("token") or ""
        if tok and len(figures_of(v)) > 1 and dg(tok) != dg(main_fig(v)) and not (c["status"] == "near" and lev1(dg(tok), dg(main_fig(v)))):
            out.append({"row": c["row"], "col": c["col"], "kind": "part", "why": f"'{tok}' prints only part of '{v}'"})
        elif c["status"] == "traced" and tok and dg(tok) == dg(main_fig(v)) and not format_agrees(v, tok, fmt):
            out.append({"row": c["row"], "col": c["col"], "kind": "format", "why": f"'{tok}' is not printed as '{main_fig(v)}' (the point differs)"})
    # the page's tilt from the words traced on each row (the stored skew can be off: Indisch pdf 191 rises 10 permille over the table)
    sl = []
    for r in dict.fromkeys(c["row"] for c in boxed):
        tr = sorted((c for c in boxed if c["row"] == r and c["status"] == "traced"), key=lambda c: c["box"][0])
        for a, b in zip(tr, tr[1:]):
            dx = (b["box"][0] + b["box"][2] - a["box"][0] - a["box"][2]) / 2
            if dx > 20:
                sl.append(((b["box"][1] + b["box"][3] - a["box"][1] - a["box"][3]) / 2) / dx)
    if len(sl) >= 8:
        skew = statistics.median(sl)
    # each row's line: the median of the words traced in it (a line needs two)
    per = collections.defaultdict(list)
    for c in boxed:
        if c["status"] == "traced":
            per[c["row"]].append((c["col"], _yp(c, skew)))
    # the line pitch from the words themselves: the stored one can be a multiple of it (French pdf 240: 21.2 for lines 7.2 apart)
    steps = []
    for col in dict.fromkeys(c["col"] for c in boxed):
        tr = sorted((c for c in boxed if c["col"] == col and c["status"] == "traced"), key=lambda c: ri[c["row"]])
        steps += [(_yp(b, skew) - _yp(a, skew)) / (ri[b["row"]] - ri[a["row"]]) for a, b in zip(tr, tr[1:]) if 0 < ri[b["row"]] - ri[a["row"]] <= 2]
    steps = [x for x in steps if x > 0]
    if len(steps) >= 4:
        pitch = min(pitch, statistics.median(steps))
    tol = 0.4 * pitch
    for col in dict.fromkeys(c["col"] for c in boxed):
        colc = sorted((c for c in boxed if c["col"] == col), key=lambda c: ri[c["row"]])
        for a, b in zip(colc, colc[1:]):
            ha, hb = a["box"][3] - a["box"][1], b["box"][3] - b["box"][1]
            ov = min(a["box"][3], b["box"][3]) - max(a["box"][1], b["box"][1])
            dy = _yp(b, skew) - _yp(a, skew)
            same = ov > 0.5 * min(ha, hb) and abs(dy) < tol      # two words on one printed line
            above = dy < -0.5 * min(ha, hb)                     # the later row's word printed above the earlier one's
            if same or above:
                worse = max((a, b), key=lambda c: (ORDER_RANK[c["status"]], c is b))
                other = b if worse is a else a
                out.append({"row": worse["row"], "col": col, "kind": "line",
                            "why": f"boxed on the line of {other['row']}'s word" if same else f"boxed above {other['row']}'s word: rows keep their order"})
    # a row's line where this cell is: the words traced nearest it in x on that row (a curved or stepped page, Indisch pdf 88, bends
    # the lines: a median over the whole row would not do)
    per_x = collections.defaultdict(list)
    for c in boxed:
        if c["status"] == "traced":
            per_x[c["row"]].append((c["col"], (c["box"][0] + c["box"][2]) / 2, _yp(c, skew)))

    def line_near(r, c, k=2):
        x = (c["box"][0] + c["box"][2]) / 2
        near = sorted((abs(x2 - x), y2) for col2, x2, y2 in per_x.get(r, []) if col2 != c["col"])[:k]
        return statistics.median(y for _, y in near) if len(near) >= k else None
    for c in boxed:
        r = c["row"]
        yo = line_near(r, c)
        if yo is None:
            continue
        y = _yp(c, skew)
        if abs(y - yo) <= 0.5 * pitch:
            continue
        v = values.get((c["row"], c["col"])) or ""
        tk = c.get("token") or ""
        if len(figures_of(v)) > 1 and (dg(tk) == dg(main_fig(v)) or (lev1(dg(tk), dg(main_fig(v))) and _points(tk) == _points(v))):
            continue        # a line that prints every figure of the value is that value's, wherever the block's lines fall (Crockett P.P.)
        for r2 in (order[ri[r] - 1] if ri[r] > 0 else None, order[ri[r] + 1] if ri[r] + 1 < len(order) else None):
            y2 = line_near(r2, c) if r2 else None
            if y2 is not None and abs(y - y2) < abs(y - yo) - 0.15 * pitch:
                out.append({"row": r, "col": c["col"], "kind": "band", "why": f"boxed nearer {r2}'s line than its own"})
                break
    seen, uniq = set(), []
    for f in out:
        if (f["row"], f["col"]) not in seen:
            seen.add((f["row"], f["col"]))
            uniq.append(f)
    return uniq


def keep_order(cells: list[dict], values: dict, pitch: float, skew: float = 0.0, skip: set = frozenset(), fmt=None) -> collections.Counter:
    """Apply `band_faults` to a table's cells: a `format` match is weak (status near, `format`); a `part`, `line` or `band` box is taken
    off its word and the cell left unplaced with the reason (status no_token, how grid, the slot of its row and column, `unplaced`,
    the word kept in `unplaced_token`). Repeated until no two cells of a column share a line. Returns a Counter of what it did."""
    done = collections.Counter()
    for _ in range(20):
        fs = band_faults(cells, values, pitch, skew, skip, fmt)
        moved = False
        for f in fs:
            c = next(x for x in cells if x["row"] == f["row"] and x["col"] == f["col"])
            if f["kind"] == "format":
                c.update(status="near", format="point")
                done["format"] += 1
                continue
            box = c.get("slot") or cell_band([x for x in cells if x is not c], c, pitch)[0] or c["box"]
            c.update(was=c.get("was") or c["status"], status="no_token", how="grid", box=[round(x, 1) for x in box],
                     unplaced=f["why"], unplaced_token=c.get("token"))
            for k in ("token", "conf", "engines", "noise", "noisy", "tight"):
                c.pop(k, None)
            done[f["kind"]] += 1
            moved = True
        if not moved:
            break
    return done


def lev1(a, b):
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1 or not a or not b:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def fixdigits(t):
    """Printed 1 is often read as I, l or | and 0 as O in a figure: a token of digits and these letters is a figure. A note beside the
    figure ('I2(3)') is left as it is."""
    x = t["text"]
    m = re.match(r"^([^(\[\uff08]*)([(\[\uff08].*)?$", x)
    head, tail = (m.group(1), m.group(2) or "") if m else (x, "")
    if re.search(r"\d", head) or (re.fullmatch(r"[Il|]{1,3}[.,]?[\dIl|Oo]*", head) and len(head) >= 2):
        y = re.sub(r"[Il|]", "1", head)
        y = re.sub(r"(?<=[\d.,])[Oo]|[Oo](?=[\d.,])", "0", y)
        if re.fullmatch(r"[\d.,\s]+", y) and re.search(r"\d", y):
            return dict(t, text=y + tail, fixed=x)
    return t


def strip_note(t):
    """A figure with a note beside it ('95(39)', '20.217[2)]'): the figure is what stands before the bracket."""
    m = re.match(r"^([\d.,\s]*\d)\s*[\(\[（].*$", t["text"])
    if m and re.search(r"\d", m.group(1)):
        return dict(t, text=m.group(1), note=t["text"][len(m.group(1)):])
    return t


_JUNK = r"[|\-—–_.:·'`\[\]!Il\s]"


def trim_junk(t: dict) -> dict:
    """A word that is mostly rule and dash ink around a short figure ('|——|||||4', French p297 right r021: a 300 permille box taken as one
    figure's) is cut to the figure's share of the box, by its characters' share of the text."""
    m = re.fullmatch(rf"({_JUNK}*?)(\d[\d.,\s]*\d|\d)({_JUNK}*)", t["text"])
    if not m or len(m.group(1)) + len(m.group(3)) < 3:
        return t
    n = len(t["text"])
    x0, y0, x1, y1 = t["box"]
    a, b = x0 + (x1 - x0) * m.start(2) / n, x0 + (x1 - x0) * m.end(2) / n
    return dict(t, text=m.group(2), box=[a, y0, b, y1], trimmed=t["text"])


def merge_runs(toks):
    """Tokens plus merges of up to 3 neighbours on a line that are digit groups of one figure (1 446 / 12 345)."""
    toks = [strip_note(fixdigits(t)) for t in toks]
    num = [t for t in toks if re.search(r"\d", t["text"])]
    byline = sorted(num, key=lambda t: (round(yc(t) / 3), t["box"][0]))
    out = [dict(t, ds=dg(t["text"])) for t in num]
    for i, t in enumerate(byline):
        if not re.fullmatch(r"[\d.,]+", t["text"]):
            continue
        cur = [t]
        for u in byline[i + 1:i + 3]:
            h = max(t["box"][3] - t["box"][1], 3)
            if (abs(yc(u) - yc(cur[-1])) < h * 0.5 and 0 <= u["box"][0] - cur[-1]["box"][2] < h * 0.9
                    and re.fullmatch(r"[\d.,]+", u["text"]) and len(dg(u["text"])) == 3):
                cur.append(u)
                out.append({"text": " ".join(z["text"] for z in cur), "ds": "".join(dg(z["text"]) for z in cur), "merged": True,
                            "conf": min((z.get("conf") or 0) for z in cur),
                            "engines": sorted({e for z in cur for e in z.get("engines", [])}),
                            "box": [min(z["box"][0] for z in cur), min(z["box"][1] for z in cur), max(z["box"][2] for z in cur), max(z["box"][3] for z in cur)]})
            else:
                break
    return out


def xc(t):
    return (t["box"][0] + t["box"][2]) / 2


def yc(t):
    return (t["box"][1] + t["box"][3]) / 2


def fold(x):
    x = unicodedata.normalize("NFKD", x or "")
    return "".join(ch for ch in x.lower() if ch.isalnum())


def peaks(xs, width):
    best = []
    for x, r in xs:
        grp = [(a, b) for a, b in xs if abs(a - x) <= width]
        rows = {b for a, b in grp}
        best.append((len(rows), statistics.median(a for a, b in grp), rows))
    best.sort(key=lambda t: -t[0])
    chosen = []
    for v, c, rows in best:
        if all(abs(c - cc) > 2 * width for _, cc, _ in chosen):
            chosen.append((v, c, rows))
        if len(chosen) >= 4:
            break
    return chosen


def _columns_x(cols, figs, byds, wmed):
    """x of each column: the best increasing assignment of the clusters of x where a column's figures are found."""
    n = len(cols)
    cand = {}
    for ci, c in enumerate(cols):
        pts = [(xc(t), ri) for ri, cid, d in figs if cid == c["id"] and len(d) >= 2 for t in byds.get(d, [])]
        cand[ci] = peaks(pts, max(2.0, wmed * 0.6)) if pts else []
    opts = [[(p[0], p[1]) for p in cand[ci]] for ci in range(n)]
    best = {}
    for ci in range(n):
        for k, (v, x) in enumerate(opts[ci]):
            b = (v, None)
            for cj in range(ci):
                for kj, (vj, xj) in enumerate(opts[cj]):
                    if xj + 1 < x and best[(cj, kj)][0] + v > b[0]:
                        b = (best[(cj, kj)][0] + v, (cj, kj))
            best[(ci, k)] = b
    colx = [None] * n
    if best:
        cur = max(best, key=lambda key: best[key][0])
        while cur is not None:
            colx[cur[0]] = opts[cur[0]][cur[1]][1]
            cur = best[cur][1]
    return colx


def _inside(t, b, m=1.0):
    return b[0] - m <= xc(t) <= b[2] + m and b[1] - m <= yc(t) <= b[3] + m


def shape(x):
    """`fold`, with the letters a figure is misread as, and the figures a letter is misread as, made one: o O = 0, l I | = 1. Old-style
    figures print 0 as a small o: Mulhall pdf 752 '£ (000 omitted)' was read '(0o0' and '(0oo', and the head box took 'omitted)' only."""
    return fold(x).replace("o", "0").replace("l", "1").replace("i", "1")


def _match_text(value, cand, H, near_x=None, lines=False):
    """The words among `cand` (sorted by x) that spell `value`, fuzzy on the text: dotted leaders, a dash, a misread letter or a word
    run into its neighbour ('NATUREL(BORAX'), a figure read as a letter ('(0o0' for '(000') do not matter. Returns (words, share of
    the value's letters found). `near_x`: where the table's figures are, to choose between two printings of the same words."""
    import difflib
    L = fold(value)
    if not L:
        return [], 0.0
    Ls = shape(value)
    as_printed: dict = {}           # a figure matched only with its misread digits counts as the value's letters it stands for
    got = []
    for t in cand:
        tf = fold(t["text"])
        if not tf:
            continue
        if tf in L:
            got.append((t, tf, len(tf) >= 3))
        elif len(tf) >= 3 and re.search(r"\d", tf) and shape(t["text"]) in Ls:      # a figure with a digit read as a letter
            k = Ls.index(shape(t["text"]))
            if re.search(r"\d", L[k:k + len(tf)]):
                as_printed[id(t)] = L[k:k + len(tf)]
                got.append((t, tf, True))
        elif len(tf) >= 4:
            sm = difflib.SequenceMatcher(None, tf, L, autojunk=False)
            m = sm.find_longest_match(0, len(tf), 0, len(L))
            if m.size >= max(3, 0.6 * len(tf)) or (m.size >= 4 and sum(b.size for b in sm.get_matching_blocks()) >= 0.8 * len(tf)):   # 'SULFOGYANURE
                got.append((t, tf, True))
    # a short word (de, o, 1) counts only beside a word that is surely part of the label
    solid = [t for t, tf, ok in got if ok]
    keep = [t for t, tf, ok in got if ok or any(abs(t["box"][0] - u["box"][2]) < 3 * H or abs(u["box"][0] - t["box"][2]) < 3 * H for u in solid)]
    if not keep:
        return [], 0.0

    def share_of(ws, lines=lines):
        # `lines`: also in reading order, line by line, and the better of the two counts (a head cell printed on several lines,
        # 'Gesubs. bijzondere / scholen / Subsidized / private schools', Indisch pdf 121: spelled in x order alone its lines interleave and
        # it matched under half its letters; an upright head still reads best in x order)
        orders = [sorted(ws, key=lambda t: t["box"][0])]
        if lines:
            rows_of: list[list] = []
            for t in sorted(ws, key=yc):
                if rows_of and yc(t) - yc(rows_of[-1][0]) < 0.4 * H:
                    rows_of[-1].append(t)
                else:
                    rows_of.append([t])
            orders.append([t for ln in rows_of for t in sorted(ln, key=lambda t: t["box"][0])])
        best = 0
        for ordered in orders:
            sm = difflib.SequenceMatcher(None, L, "".join(as_printed.get(id(t)) or fold(t["text"]) for t in ordered), autojunk=False)
            best = max(best, sum(b.size for b in sm.get_matching_blocks()))
        return min(1.0, best / len(L))
    # the same word printed twice on a line (FINLANDE in both halves of a page): the words fall in groups apart by a wide gap, and the
    # label is the group that spells it best, the one nearest the table's figures on a tie
    keep.sort(key=lambda t: t["box"][0])
    groups, right = [[keep[0]]], keep[0]["box"][2]
    for t in keep[1:]:
        if t["box"][0] - right > 4 * H:
            groups.append([])
        groups[-1].append(t)
        right = max(right, t["box"][2])
    scored = [(share_of(g), g) for g in groups]
    top = max(s for s, _ in scored)
    best = [g for s, g in scored if s >= top - 0.05]
    g = min(best, key=lambda g: abs((g[0]["box"][0] + g[-1]["box"][2]) / 2 - near_x)) if near_x is not None else best[0]
    return _fewest(g, share_of), share_of(g)


def _within(t, u, share=0.7) -> bool:
    """Does word t lie (mostly) in word u's box: two readings of the same ink?"""
    ix = min(t["box"][2], u["box"][2]) - max(t["box"][0], u["box"][0])
    iy = min(t["box"][3], u["box"][3]) - max(t["box"][1], u["box"][1])
    return ix > 0 and iy > 0 and ix * iy >= share * max(1e-6, (t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))


def _fewest(g: list, share_of) -> list:
    """A value takes no more words than it holds (R117): a word that adds none of the value's letters the others do not already give is
    let go. First a word lying in another's box (one engine's 'mille' 'fr.' under the other's 'millefr.'), then the outermost words,
    the one that shrinks the box most first. Which of two readings of a label stays is not settled: where one engine read the leader
    dots and the other did not, the box often ends on the word ('Gram-Bretanha.', not 'Gram-Bretanha...', mappas pdf 204): it sits
    on the word's ink either way (judge 9cfa). The outermost words: tabgencom-fr-1928-p1
    pdf 329 left: 'mille fr.' took its own words and the next column's 'mille fr.', boxed over both). The letters are counted in x
    order and line by line, the better of the two: the second line of a wrapped heading adds letters and stays. A word whose letters
    the count does not take is let go even when they are the value's (fao-crops-1949 pdf 54 footnotes r014: "l'exc" is one engine's
    reading of the line above's '13Moyenne', at its height)."""
    def share(ws):
        return share_of(ws, lines=True)
    have = share(g)
    while len(g) > 1:
        x0, x1 = min(t["box"][0] for t in g), max(t["box"][2] for t in g)
        y0, y1 = min(t["box"][1] for t in g), max(t["box"][3] for t in g)

        def order(t):
            rest = [u for u in g if u is not t]
            gain = (x1 - x0) * (y1 - y0) - (max(u["box"][2] for u in rest) - min(u["box"][0] for u in rest)) \
                * (max(u["box"][3] for u in rest) - min(u["box"][1] for u in rest))
            return (not any(_within(t, u) for u in rest), -gain)
        for t in sorted(g, key=order):
            rest = [u for u in g if u is not t]
            if share(rest) >= have - 1e-9:
                g = rest
                break
        else:
            break
    return g


def _trace_text(columns, rows, out, toks_all, ys, pitch, skew, H, colx, win, beside=(), fmt=None, spans=None, wide=frozenset()):
    """Cells the figure pass leaves: the margin before the first value column (taux: a figure, matched by its digits) and every text
    cell (row labels, item headings; matched to the words on the row by their text). A text cell gets the union box of its words.
    A text cell in a column of figures (a units line 'mille fr.' under a value column) is matched within that column's x-range, grown
    over the empty cells beside it on its row, never across the line (R117); a span within the columns it spans; a row label, a
    heading set across the columns (`wide` rows, a row of one cell) are matched over the line as before."""
    first = columns[0]["id"]
    figboxes = [c["box"] for c in out if c.get("how") == "token"]
    # the words this table's labels can come from: not a figure it holds, not more than 400 permille left of its first figure, and not in
    # a table printed beside it (`beside`: where the figures of the page's other pinned tables are; one that ends before this table's figures begin
    # bounds it on the left, one that starts after they end bounds it on the right; labels may stand right of the figures: FAO's French)
    fx0, fx1 = (min(b[0] for b in figboxes), max(b[2] for b in figboxes)) if figboxes else (0.0, 1000.0)
    xl = max([fx0 - 400.0] + [h[2] for h in beside if h[2] < fx0 - 5])
    xr = min([1000.0] + [h[0] for h in beside if h[0] > fx1 + 5])
    free = [t for t in toks_all if t["text"].strip() and xl <= xc(t) <= xr and not any(_inside(t, b, 0.5) for b in figboxes)]
    # a text column printed before this table's figure columns takes no word right of its figures, one printed after them none left of
    # them: a label never comes from across the middle rule, out of the other half's label column (French pdf 228 left: 'Allemagne'
    # was taken from the right half's line at the row's height, c007). A heading printed across the figure columns stays inside them.
    order = {c["id"]: i for i, c in enumerate(columns)}
    figcols = {c["col"] for c in out if c.get("how") == "token"}
    edge = 0.5 * H

    # Only toward a table printed beside it: with nothing there, labels may stand on either side (IIA pdf 405 prints them right).
    fy0, fy1 = (min(b[1] for b in figboxes), max(b[3] for b in figboxes)) if figboxes else (0.0, 1000.0)
    level = [h for h in beside if h[1] < fy1 and h[3] > fy0]           # side by side, not one above the other
    right_nb = any((h[0] + h[2]) / 2 > fx1 for h in level)     # (its margin column of figures may start before ours end: French taux)
    left_nb = any((h[0] + h[2]) / 2 < fx0 for h in level)

    min_fig_k = min((order[f] for f in figcols if f in order), default=None)
    max_fig_k = max((order[f] for f in figcols if f in order), default=None)
    has_left_text = min_fig_k is not None and any(
        order[c["id"]] < min_fig_k and any((cells.get(c["id"]) or "").strip() and not isfig(cells.get(c["id"]) or "", fmt) for _, _, cells in rows)
        for c in columns
    )
    has_right_text = max_fig_k is not None and any(
        order[c["id"]] > max_fig_k and any((cells.get(c["id"]) or "").strip() and not isfig(cells.get(c["id"]) or "", fmt) for _, _, cells in rows)
        for c in columns
    )
    both_sides_text = has_left_text and has_right_text

    def own_side(t, cid):
        k = order.get(cid, 0)
        if (right_nb or both_sides_text) and any(order.get(f, 0) > k for f in figcols) and xc(t) > fx1 + edge:
            return False
        if (left_nb or both_sides_text) and any(order.get(f, 0) < k for f in figcols) and xc(t) < fx0 - edge and not any(order.get(f, 0) > k for f in figcols):
            return False
        return True

    def side_near_x(cid):
        k = order.get(cid, 0)
        if min_fig_k is not None and k < min_fig_k:
            return fx0
        if max_fig_k is not None and k > max_fig_k:
            return fx1
        return (fx0 + fx1) / 2
    taken = set()

    def take(ws):
        """The words a cell took, and every other reading of the same ink (one engine's 'millefr.' under another's 'mille' 'fr.'):
        a word claimed by one cell is not given to another (R117)."""
        for t in ws:
            taken.add(id(t))
        for u in free:
            if id(u) in taken:
                continue
            ua = max(1e-6, (u["box"][2] - u["box"][0]) * (u["box"][3] - u["box"][1]))
            for t in ws:
                ix = min(u["box"][2], t["box"][2]) - max(u["box"][0], t["box"][0])
                iy = min(u["box"][3], t["box"][3]) - max(u["box"][1], t["box"][1])
                if ix > 0 and iy > 0 and ix * iy >= 0.5 * ua:
                    taken.add(id(u))
                    break
    cix = {c["id"]: i for i, c in enumerate(columns[1:])}          # the column's index in win
    # a column of figures whose place the trace found on the page: most of its cells are figures, two or more of them traced to their
    # word. A column of words (labels, a footnote's text, a unit column of 'Idem') is not one, whatever figure it also holds.
    n_fig, n_val = collections.Counter(), collections.Counter()
    for c in out:
        if c.get("how") == "token" and c.get("status") in ("traced", "near", "wider"):
            n_fig[c["col"]] += 1
    for _, _, cells in rows:
        for k, v in cells.items():
            if (v or "").strip():
                n_val[k] += 1
    known_x = {k for k in cix if n_fig[k] >= 2 and n_fig[k] >= 0.5 * n_val[k]}

    def col_range(rid, cid, cells):
        """The x-range a text cell's words must stand in, or None (matched over the line). Known for a column of figures the trace
        found on the page; a span takes the columns it spans; the empty cells beside it on its row lend theirs (a unit printed
        wider than its column)."""
        if rid in wide or cid not in cix:
            return None
        if sum(1 for v in cells.values() if (v or "").strip()) <= 1:
            return None                     # a heading or note set across the columns: the only thing on its line
        sp = (spans or {}).get((rid, cid))
        ids = [x for x in (sp[1] if sp else [cid]) if x in cix]
        if not ids or not any(x in known_x for x in ids):
            return None
        lo_i, hi_i = min(cix[x] for x in ids), max(cix[x] for x in ids)
        cols_ = columns[1:]
        while lo_i > 0 and not (cells.get(cols_[lo_i - 1]["id"]) or "").strip():
            lo_i -= 1
        while hi_i < len(cols_) - 1 and not (cells.get(cols_[hi_i + 1]["id"]) or "").strip():
            hi_i += 1
        return win[lo_i][0], win[hi_i][1]
    rowof = {rid: ri for ri, (rid, _, _) in enumerate(rows)}
    core = max(0.55 * pitch, H * 0.7)

    def yat(t):
        return yc(t) - skew * xc(t)

    def slot(ri, x0, x1):
        y = ys[ri][0]
        h = max(0.5 * pitch, H * 0.7)
        return [round(x0, 1), round(y + skew * x0 - h, 1), round(x1, 1), round(y + skew * x1 + h, 1)]

    res, pend = [], []
    for ri, (rid, label, cells) in enumerate(rows):
        for ci, c in enumerate([columns[0]] + columns[1:]):
            v = (cells.get(c["id"], "") or "").strip()
            if not v or (ci > 0 and (isfig(v, fmt) or DASH.match(v))):
                continue
            rec = {"row": rid, "col": c["id"], "placed": ys[ri][1]}
            if ci == 0 and DASH.match(v):          # a dash in the margin (taux '-'): the dash word, else a slot
                band = [t for t in free if id(t) not in taken and xc(t) < colx[0] and abs(yat(t) - ys[ri][0]) < core and DASH.match(t["text"])]
                hit = min(band, key=lambda t: abs(yat(t) - ys[ri][0]), default=None)
                if hit:
                    taken.add(id(hit))
                    rec.update(status="dash", how="token", box=[round(x, 1) for x in hit["box"]], token=hit["text"], conf=round(hit.get("conf") or 0, 2),
                               engines=hit.get("engines", []), kind="fig")
                else:
                    rec.update(status="dash", how="grid", kind="fig")
                    pend.append((rec, ri, ci))
            elif ci == 0 and isfig(v, fmt) and dg(v):
                d, lk = dg(main_fig(v)), lead_key(v)
                band = [t for t in free if id(t) not in taken and xc(t) < colx[0] and abs(yat(t) - ys[ri][0]) < core and re.search(r"\d", t["text"])]
                ex = [t for t in band if dg(t["text"]) in {d, lk + d}]
                near = [t for t in band if lev1(d, dg(t["text"]))]
                hit = min(ex or near, key=lambda t: abs(yat(t) - ys[ri][0]), default=None)
                if hit:
                    taken.add(id(hit))
                    rec.update(status="traced" if ex else "near", how="token", box=[round(x, 1) for x in hit["box"]], token=hit["text"],
                               conf=round(hit.get("conf") or 0, 2), engines=hit.get("engines", []), kind="fig")
                else:
                    rec.update(status="no_token", how="grid", kind="fig")
                    pend.append((rec, ri, ci))
            else:
                rng = col_range(rid, c["id"], cells) if ci > 0 else None

                def fits(t, cid=c["id"], rng=rng):
                    return own_side(t, cid) and (rng is None or rng[0] <= xc(t) <= rng[1])
                band = [t for t in free if id(t) not in taken and abs(yat(t) - ys[ri][0]) < core and fits(t)]
                band.sort(key=lambda t: t["box"][0])
                nx = side_near_x(c["id"])
                ws, share = _match_text(v, band, H, nx)
                if share < 0.5:       # a wrapped label: the lines above and below the row, words no other row's band holds
                    wide = [t for t in free if id(t) not in taken and core <= abs(yat(t) - ys[ri][0]) < 1.6 * pitch
                            and min(abs(yat(t) - y2[0]) for y2 in ys.values()) >= abs(yat(t) - ys[ri][0]) - 1e-6 and fits(t)]
                    ws2, share2 = _match_text(v, sorted(band + wide, key=lambda t: t["box"][0]), H, nx)
                    if share2 > share + 0.15:
                        ws, share = ws2, share2
                # words printed once for several lines (a good's name beside the brace of its countries, recorded as a span down
                # rows): the print sets them anywhere down those lines, usually in the middle, not on the first line where the
                # cell is kept. Looked for over all of them (Mappas pdf 72: '38 Couros verdes, e salgados' boxed on an empty spot)
                sp = (spans or {}).get((rid, c["id"]))
                if share < 0.5 and sp and len(sp[0]) > 1:
                    yy = [ys[rowof[r]][0] for r in sp[0] if r in rowof and rowof[r] in ys]
                    if yy:
                        tall = [t for t in free if id(t) not in taken and min(yy) - core <= yat(t) <= max(yy) + core and fits(t)]
                        ws2, share2 = _match_text(v, sorted(tall, key=lambda t: (round(yat(t) / max(H, 1e-6)), t["box"][0])), H, nx, lines=True)
                        if share2 > share and ws2:
                            # the words of the value stand together (one line, or a few wrapped ones): the run of lines that holds
                            # most of them, not a like word standing elsewhere down the block
                            by_y = sorted(ws2, key=yat)
                            runs = [[by_y[0]]]
                            for t in by_y[1:]:
                                (runs[-1].append(t) if yat(t) - yat(runs[-1][-1]) <= 1.5 * pitch else runs.append([t]))
                            best = max(runs, key=lambda g: sum(len(fold(t["text"])) for t in g))
                            ws, share = sorted(best, key=lambda t: t["box"][0]), share2 * sum(len(fold(t["text"])) for t in best) / max(1, sum(len(fold(t["text"])) for t in ws2))
                if ws and share >= 0.5:
                    take(ws)
                    rec.update(status="text", how="token", token=" ".join(t["text"] for t in ws)[:60], conf=round(min((t.get("conf") or 0) for t in ws), 2),
                               engines=sorted({e for t in ws for e in t.get("engines", [])}), kind="text",
                               box=[round(min(t["box"][0] for t in ws), 1), round(min(t["box"][1] for t in ws), 1),
                                    round(max(t["box"][2] for t in ws), 1), round(max(t["box"][3] for t in ws), 1)])
                else:
                    rec.update(status="text", how="grid", kind="text")
                    pend.append((rec, ri, ci))
            res.append(rec)
    # a cell no word was found for: a slot in the x-range its column's traced cells keep, else the margin before the first column
    for rec, ri, ci in pend:
        same = [r["box"] for r in res if r["col"] == rec["col"] and r.get("how") == "token"]
        if same:
            x0, x1 = statistics.median(b[0] for b in same), statistics.median(b[2] for b in same)
        elif ci == 0:
            x0, x1 = max(0.0, win[0][0] - 110), max(10.0, win[0][0] - 30)
        else:
            x0, x1 = win[ci - 1][0], win[ci - 1][1]
        rec["box"] = slot(ri, x0, x1)
        rec["slot"] = rec["box"]
    for rec in res:
        rec.setdefault("slot", rec["box"])
        rec.pop("kind", None)
    return res


def _place_by_labels(rows, ys, wtoks, skew, H, pitch, near_x=None):
    """A row no figure placed (an item heading, a label-only line) sits where its label is printed, when a line of words between the
    rows placed above and below it spells the label (fuzzy, at least 60% of its letters): such a row then counts as placed. Rows stay
    in page order; a label nothing matches keeps its interpolated height."""
    ys = dict(ys)
    yat = lambda t: yc(t) - skew * xc(t)
    lines = group_lines(wtoks, skew, H)
    placed = sorted(ri for ri, v in ys.items() if v[1])
    floor = None
    for ri in range(len(rows)):
        if ys[ri][1]:
            floor = ys[ri][0]
            continue
        label = rows[ri][1] or ""
        if len(fold(label)) < 3:
            continue
        nxt = [j for j in placed if j > ri]
        lo = (floor if floor is not None else ys[ri][0] - 3 * pitch) + 0.4 * H
        hi = (ys[nxt[0]][0] if nxt else ys[ri][0] + 3 * pitch) - 0.4 * H
        best = None
        for ln in lines:
            if not lo < ln["y"] < hi:
                continue
            ws, share = _match_text(label, sorted(ln["toks"], key=lambda t: t["box"][0]), H, near_x)
            if ws and share >= 0.6 and (best is None or share > best[0] + 0.05):     # ties: the upper line (a wrapped label starts there)
                best = (share, statistics.median(yat(t) for t in ws))
        if best:
            ys[ri] = (best[1], True)
            floor = best[1]
    return ys


def _item(text):
    return bool(re.fullmatch(r"0\d{2,}\.?", text.strip()))


def trace_spans(st: dict) -> dict:
    """{(row, anchor column): (rows, columns)}: what trace looks for over several slots: a value printed across columns or down lines,
    and a figure printed once for several lines and held where it is stored (structure.holds: a mean at a brace's point, set between
    two lines or halfway down several blocks)."""
    out = {(rid, sp["anchor"]): ([rid] + list(sp.get("down") or []), list(sp["cols"])) for rid, ss in (st.get("spans") or {}).items() for sp in ss}
    for h in structure.holds(st):
        out.setdefault((h["row"], h["col"]), (list(h["rows"]), [h["col"]]))
    return out


def trace(columns, rows, toks_in, ink=None, beside=(), spans=None, fmt=None, wide=frozenset()):
    """Port of the trial's matcher. `columns` are the state's columns (label first), `rows` [(id, label, cells)], `toks_in` words.
    `spans` {(row, anchor column): (rows, columns)}: a value printed across columns or down lines is looked for over every slot it
    covers (a figure centred across 'au brut' and 'au net', a brace's figure between two lines), not in its anchor's slot alone.
    `wide`: the rows whose text is set across the columns (role wide): their text cells are not held to their column.
    Returns None when the table has too little structure to place, else {cells, skew, pitch, colx, H, rows_placed, rows}."""
    cols = columns[1:]
    toks_all = [strip_note(fixdigits(t)) for t in words._split(toks_in)]
    toks = merge_runs(words._split(toks_in))
    if not toks or not rows or not cols:
        return None
    # H is the height of a line as the engines boxed it: the tolerances below were tuned on those boxes. Boxes fitted to the ink
    # (words.fit_boxes) are about half as tall, so their height is scaled back up.
    H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4) * (LINE_PER_INK if words.fitted(toks_in) else 1.0)
    wmed = statistics.median([t["box"][2] - t["box"][0] for t in toks if re.fullmatch(r"[\d.,]+", t["text"])] or [15])
    byds = collections.defaultdict(list)
    for t in toks:
        byds[t["ds"]].append(t)
    figs = [(ri, c["id"], dg(main_fig(r[2].get(c["id"], "")))) for ri, r in enumerate(rows) for c in cols
            if isfig(r[2].get(c["id"], ""), fmt) and dg(main_fig(r[2].get(c["id"], "")))]
    n = len(cols)
    colx = _columns_x(cols, figs, byds, wmed)
    known = [(i, x) for i, x in enumerate(colx) if x is not None]
    if not known:
        return None
    # one column of figures (a list of 3-7 lines, a figure beside a ditto or unit column: Mulhall c039, c049) is placed too;
    # the step to its neighbours is then a guess of three figure widths
    step = (known[-1][1] - known[0][1]) / max(1, known[-1][0] - known[0][0]) if len(known) > 1 else max(3.0 * wmed, 40.0)
    for i in range(n):
        if colx[i] is None:
            lo = [(j, x) for j, x in known if j < i]
            hi = [(j, x) for j, x in known if j > i]
            if lo and hi:
                (j0, x0), (j1, x1) = lo[-1], hi[0]
                colx[i] = x0 + (x1 - x0) * (i - j0) / (j1 - j0)
            elif lo:
                colx[i] = lo[-1][1] + step * (i - lo[-1][0])
            else:
                colx[i] = hi[0][1] - step * (hi[0][0] - i)
    win = []
    for i in range(n):
        left = (colx[i] + colx[i - 1]) / 2 if i > 0 else colx[i] - ((colx[1] - colx[0]) if n > 1 else step) / 2
        right = (colx[i] + colx[i + 1]) / 2 if i < n - 1 else colx[i] + ((colx[i] - colx[i - 1]) if n > 1 else step) / 2
        win.append((left, right))
    skew = 0.0
    labtoks = [(fold(t["text"]), t) for t in toks_all if xc(t) < colx[0] - wmed * 0.3 and len(fold(t["text"])) >= 4]
    lab = {}
    for ri, (rid, label, cells) in enumerate(rows):
        ws = [w for w in (fold(w) for w in (label or "").split()) if len(w) >= 4][:3]
        for w in ws:
            for f, t in labtoks:
                if f.startswith(w[:6]) or (len(f) >= 6 and w.startswith(f[:6])):
                    lab.setdefault(ri, []).append(t)
    rowy, pitch0 = {}, None
    for _ in range(4):
        rc = {}
        for ri, cid, d in figs:
            ci = next(i for i, c in enumerate(cols) if c["id"] == cid)
            for t in byds.get(d, []):
                if win[ci][0] <= xc(t) < win[ci][1]:
                    rc.setdefault(ri, []).append((yc(t) - skew * xc(t), t, ci))
        tol = max(H * 0.8, 2.0)
        scored = []
        for ri, lst in rc.items():
            ly = [yc(t) - skew * xc(t) for t in lab.get(ri, [])]
            for y, t, ci in lst:
                s_ = len({c2 for y2, t2, c2 in lst if abs(y2 - y) < tol}) + (1.5 if any(abs(y - l) < tol * 1.2 for l in ly) else 0)
                scored.append((ri, y, s_))
        for ri, ly in lab.items():
            for t in ly:
                y = yc(t) - skew * xc(t)
                if not any(r2 == ri and abs(y2 - y) < tol for r2, y2, _ in scored):
                    scored.append((ri, y, 1.0))
        scored.sort()
        if not scored:
            return None
        bestw, prev = [], []
        for a_, (ri, y, s_) in enumerate(scored):
            b_, pj = s_, -1
            for j in range(a_):
                if scored[j][0] < ri and scored[j][1] < y - 0.3 * H:
                    gain = bestw[j] + s_
                    if pitch0:
                        gain -= 0.8 * min(3.0, abs((y - scored[j][1]) / (ri - scored[j][0]) - pitch0) / pitch0)
                    if gain > b_:
                        b_, pj = gain, j
            bestw.append(b_)
            prev.append(pj)
        k = max(range(len(scored)), key=lambda i: bestw[i])
        chain = []
        while k >= 0:
            chain.append(scored[k])
            k = prev[k]
        chain.reverse()
        rowy = {ri: y for ri, y, s_ in chain}
        st_ = sorted((b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(chain, chain[1:]) if b[0] > a[0])
        if st_:
            pitch0 = st_[len(st_) // 2]
        sl = []
        for ri, y0 in rowy.items():
            pts = [(xc(t), yc(t)) for y, t, ci in rc.get(ri, []) if abs(y - y0) < tol]
            for a_ in range(len(pts)):
                for b_ in range(a_ + 1, len(pts)):
                    if abs(pts[b_][0] - pts[a_][0]) > 20:
                        sl.append((pts[b_][1] - pts[a_][1]) / (pts[b_][0] - pts[a_][0]))
        if len(sl) >= 8:
            skew = statistics.median(sl)
    idx = sorted(rowy)
    if len(idx) < 2 and not (len(rows) == 1 and idx):
        return None             # a one-line table (Indisch t222A: one row of nine figures) is placed by its one line
    ys = {}
    for ri in range(len(rows)):
        if ri in rowy:
            ys[ri] = (rowy[ri], True)
            continue
        lo = [j for j in idx if j < ri]
        hi = [j for j in idx if j > ri]
        if lo and hi:
            y = rowy[lo[-1]] + (rowy[hi[0]] - rowy[lo[-1]]) * (ri - lo[-1]) / (hi[0] - lo[-1])
        else:
            p = (rowy[idx[-1]] - rowy[idx[0]]) / max(1, idx[-1] - idx[0])
            y = rowy[lo[-1]] + p * (ri - lo[-1]) if lo else rowy[hi[0]] - p * (hi[0] - ri)
        ys[ri] = (y, False)
    pitch = statistics.median([(rowy[b] - rowy[a]) / (b - a) for a, b in zip(idx, idx[1:])]) if len(idx) > 1 else 2.0 * H
    ys = _place_by_labels(rows, ys, [t for t in toks_all if re.search(r"[^\W\d_]{2}", t["text"])], skew, H, pitch, statistics.mean(colx))

    def slotbox(ri, ci):
        y = ys[ri][0]
        h = max(0.5 * pitch, H * 0.7)
        return [round(win[ci][0], 1), round(y + skew * win[ci][0] - h, 1), round(win[ci][1], 1), round(y + skew * win[ci][1] + h, 1)]

    def inslot(ri, ci):
        y = ys[ri][0]
        return [t for t in toks if win[ci][0] <= xc(t) < win[ci][1] and abs(yc(t) - skew * xc(t) - y) < max(0.55 * pitch, H * 0.7)]

    rix = {r[0]: i for i, r in enumerate(rows)}
    cix = {c["id"]: i for i, c in enumerate(cols)}

    def spanned(rid, cid):
        """The row and column indexes a span anchored here covers, or None."""
        sp = (spans or {}).get((rid, cid))
        if not sp:
            return None
        ris = [rix[r] for r in sp[0] if r in rix]
        cis = [cix[c] for c in sp[1] if c in cix]
        return (ris, cis) if ris and cis and (len(ris) > 1 or len(cis) > 1) else None

    def union(boxes):
        return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]

    # the settled figures of each column by row: a word in this slot that spells the figure of the line above or below in the same
    # column is that line's, not another value of this one (French dev-298: 468 of Belgo-Luxembourg taken as États-Unis' 385, 'differs')
    coldg = {(ri, c["id"]): dg(main_fig(r[2].get(c["id"], ""))) for ri, r in enumerate(rows) for c in cols if isfig(r[2].get(c["id"], ""), fmt)}

    def neighbours(ri, cid):
        return {coldg.get((r2, cid)) for r2 in (ri - 2, ri - 1, ri + 1, ri + 2)} - {None, ""}

    out, used = [], set()
    for ri, (rid, label, cells) in enumerate(rows):
        for ci, c in enumerate(cols):
            v = cells.get(c["id"], "")
            d = dg(main_fig(v)) if isfig(v, fmt) else ""       # the figure; a bracketed part held apart is found beside it (_with_apart)
            a = apart(v)
            sp = spanned(rid, c["id"])
            rec = {"row": rid, "col": c["id"], "placed": ys[ri][1],
                   "slot": union([slotbox(r, k) for r in sp[0] for k in sp[1]]) if sp else slotbox(ri, ci)}
            if sp:
                rec["span"] = True
            if not (v or "").strip():
                rec.update(status="blank", how="grid", box=rec["slot"])
                out.append(rec)
                continue
            slot = [t for r in sp[0] for k in sp[1] for t in inslot(r, k)] if sp else inslot(ri, ci)
            if sp:
                seen_ids = set()
                slot = [t for t in slot if not (id(t) in seen_ids or seen_ids.add(id(t)))]
            if _ORDER["on"] and d and len(figures_of(v)) > 1:
                # several figures set apart by space: the words on ONE line of the row's slot that print them all, never a part
                y0 = ys[ri][0]
                band = [t for t in toks if id(t) not in used and t["box"][2] > win[ci][0] and t["box"][0] < (win[ci][1] if ci < n - 1 else 1000.0)
                        and abs(yc(t) - skew * xc(t) - y0) < max(0.55 * pitch, H * 0.7)]
                got = line_match(v, band, H, skew, fmt)
                if got:
                    run, st_ = got
                    used.update(id(t) for t in run)
                    rec.update(status=st_, t=run_token(run), **({"format": "point"} if st_ == "near" and dg(run_token(run)["text"]) == d else {}))
                else:
                    rec.update(status="no_token", how="grid", box=rec["slot"],
                               unplaced=f"{len(figures_of(v))} figures: no line in the row's place prints them all")
                out.append(rec)
                continue
            if d:
                ex = [t for t in slot if fig_hit(d, a, t, lead_key(v)) and id(t) not in used]
                if ex:
                    # the figure, not its bracketed count when both spell the same digits ('152 (152)'); a word that prints its decimal
                    # point as settled before one that does not ('3.9', not '39'): a word of another format is a weak match (near)
                    key = lambda t: (_ORDER["on"] and not format_agrees(v, t["text"], fmt), t["text"].lstrip()[:1] in "([（", abs(yc(t) - skew * xc(t) - ys[ri][0]))
                    t = min(ex, key=key)
                    used.add(id(t))
                    if not _ORDER["on"] or format_agrees(v, t["text"], fmt):
                        rec.update(status="traced", t=t)
                    else:
                        rec.update(status="near", t=t, format="point")
                    out.append(rec)
                    continue
                nb = neighbours(ri, c["id"])
                dist = lambda t: abs(yc(t) - skew * xc(t) - ys[ri][0])
                slot = sorted((t for t in slot if not (t.get("ds") and t["ds"] in nb and t["ds"] != d)), key=dist)
                wider = [t for t in slot if t.get("ds") and len(t["ds"]) == len(d) + 1 and (t["ds"].startswith(d) or t["ds"].endswith(d))]
                near = [t for t in slot if t.get("ds") and lev1(d, t["ds"]) and t not in wider]
                other = [t for t in slot if re.search(r"\d", t["text"])]
                # every digit of each part read, one character where the book's part mark stands (numfmt.reads_parts): the figure
                marked = [t for t in slot if t.get("ds") and numfmt.reads_parts(v, t["text"], fmt)]
                lk = lead_key(v)
                keyed = [t for t in slot if lk and t.get("ds") and len(t["ds"]) == len(lk) + len(d) and t["ds"].endswith(d)]
                if marked:
                    rec.update(status="traced", t=marked[0], mark="read as a character")
                elif keyed:
                    rec.update(status="traced", t=keyed[0], mark="its key read as another digit")
                elif wider:
                    rec.update(status="wider", t=wider[0])
                elif near:
                    rec.update(status="near", t=near[0])
                elif other:
                    rec.update(status="differs", t=other[0])
                else:
                    rec.update(status="no_token", how="grid", box=rec["slot"])
                    anyt = [t for t in slot if not DASH.match(t["text"])]
                    if anyt:
                        rec["token"] = anyt[0]["text"]
                out.append(rec)
                continue
            if not DASH.match(v):
                continue                  # text in a value column: traced with the labels (_trace_text)
            dsl = [t for t in slot if DASH.match(t["text"])]
            if dsl:
                rec.update(status="dash", t=dsl[0])
            else:
                rec.update(status="dash", how="grid", box=rec["slot"])
            out.append(rec)
    vals = {(rid, k): v for rid, _, cells in rows for k, v in cells.items()}
    for rec in out:
        t = rec.pop("t", None)
        if t is not None:
            rec["how"], rec["box"], rec["token"], rec["conf"] = "token", [round(x, 1) for x in t["box"]], t["text"], round(t.get("conf") or 0, 2)
            rec["engines"] = t.get("engines", [])
            if rec["status"] in ("traced", "wider", "near"):
                _with_apart(rec, vals.get((rec["row"], rec["col"])), t, toks, used, H)
    # PIN_CODE 5: a box prints the figure as settled, on its own row's line; the others are left unplaced with the reason
    order = keep_order(out, vals, pitch, skew, {k for k in (spans or {})}, fmt) if _ORDER["on"] else collections.Counter()
    out += _trace_text(columns, rows, out, toks_all, ys, pitch, skew, H, colx, win, beside, fmt, spans, wide)
    return {"order": dict(order), "cells": out, "skew": round(skew, 4), "pitch": round(pitch, 2), "colx": [round(x, 1) for x in colx], "H": round(H, 2),
            "rows_placed": sum(1 for v in ys.values() if v[1]), "rows": len(rows)}


def _with_apart(rec: dict, v: str | None, t: dict, toks: list[dict], used: set, H: float) -> None:
    """A figure settled with a bracketed part held apart ('723[(102)]'): the figure was traced; its bracket is printed beside it, in the
    same word ('723(102)', its note) or the next word on the line ('(102)'). The box grows to the bracket word, and `apart` says if it
    was found (True) or not (False); either way the cell's figure is traced, the bracket is not a doubt."""
    a = apart(v)
    if not a:
        return
    if dg(t.get("note") or "") == a:
        rec["apart"] = True
        return
    side = [u for u in toks if id(u) not in used and u is not t and dg(u["text"]) == a and abs(yc(u) - yc(t)) < 0.6 * H
            and -1.5 * H < u["box"][0] - t["box"][2] < 3 * H]
    if side:
        u = min(side, key=lambda u: abs(u["box"][0] - t["box"][2]))
        used.add(id(u))
        b = rec["box"]
        rec["box"] = [round(min(b[0], u["box"][0]), 1), round(min(b[1], u["box"][1]), 1), round(max(b[2], u["box"][2]), 1), round(max(b[3], u["box"][3]), 1)]
        rec["token"] = f"{rec['token']} {u['text']}"
        rec["apart"] = True
    else:
        rec["apart"] = False


# ---- ink: is anything printed in a slot no word was found for ----------------------------------------------------------

def measure_ink(slug: str, page: int, cells: list[dict], pitch: float, dpi: int = 150) -> None:
    """Sets `ink` (ink | dash | none) on every cell that has only a grid slot, from the scan itself."""
    todo = [c for c in cells if c["how"] == "grid"]
    if not todo:
        return
    try:
        import cv2
        import numpy as np
        import pymupdf
    except ImportError:
        for c in todo:
            c["ink"] = "unknown"
        return
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    H, W = g.shape
    for c in todo:
        b = c["slot"]
        cy = (b[1] + b[3]) / 2
        hh = min(0.32 * pitch, (b[3] - b[1]) / 2)
        x0, x1 = int((b[0] + 0.05 * (b[2] - b[0])) / 1000 * W), int((b[2] - 0.05 * (b[2] - b[0])) / 1000 * W)
        y0, y1 = int((cy - hh) / 1000 * H), int((cy + hh) / 1000 * H)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        if x1 - x0 < 3 or y1 - y0 < 3:
            c["ink"] = "unknown"
            continue
        roi = g[y0:y1, x0:x1]
        wy0, wy1 = max(0, y0 - int(0.5 * (y1 - y0))), min(H, y1 + int(0.5 * (y1 - y0)))
        m = (roi < np.median(g[wy0:wy1, x0:x1]) - 60).astype(np.uint8)
        n, _, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        dash = blob = False
        for i in range(1, n):
            w, h, a = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT], stats[i, cv2.CC_STAT_AREA]
            if a < 4 or (h >= 2.5 * w and h >= 0.6 * (y1 - y0)):       # specks and vertical rules
                continue
            if w >= 2.0 * h and w >= 0.2 * (x1 - x0):
                dash = True
            elif a >= 10:
                blob = True
        c["ink"] = "dash" if dash and not blob else ("ink" if blob else "none")


# ---- sidecar, agent boxes, staleness -----------------------------------------------------------------------------------

def sidecar_path(el: Element):
    return el.dir / "pin.json"


def fingerprint(st: dict) -> str:
    import hashlib
    h = hashlib.sha1()
    h.update(("|".join(c["id"] for c in st["columns"]) + "#" + "|".join(st["rows"])).encode())
    for rid, cells in st["rows"].items():
        h.update(("\x00".join(f"{k}={v}" for k, v in cells.items())).encode())
    return h.hexdigest()[:12]


def agent_boxes(el: Element, st: dict, header: bool = False, side: dict | None = None) -> dict[tuple, dict]:
    """The latest hand box of every cell (a `pinbox` event; `box: null` takes it back, and so does a later reason why the cell has no
    box, `pinunplaced`, as a later box takes back a reason in unplaced_reasons: iia-1938-39 c051, p348 r008 kept an older wrong hand box
    after the agent said it could not be placed). The printed head's cells (row `header`) only with `header`: they stand on the side's
    header (load), never among the body's cells (Mulhall pdf 717 t05: three header hand boxes made a row 'header' in the grid check,
    KeyError)."""
    out = {}
    for e in el.events():
        if str(e.get("col") or "").startswith((LABEL_KEY, MARK_KEY)):
            continue
        if e["event"] == "pinbox":
            if e.get("box"):
                out[(e["row"], e["col"])] = e
            else:
                out.pop((e["row"], e["col"]), None)
        elif e["event"] == "pinunplaced":
            out.pop((e.get("row"), e.get("col")), None)
    hid = header_ids(st, side) if header else set()      # no head recorded: the pin's traced head (`side`) names the cells
    return {k: v for k, v in out.items() if k[0] in st["rows"] or (k[0] == "header" and k[1] in hid)}


LABEL_KEY = "label:"
MARK_KEY = "mark:"


def mark_hand(el: Element, st: dict) -> dict[str, dict]:
    from . import structure
    ids = {g["id"] for g in structure.gathers(st) if g.get("marks")}
    out: dict = {}
    for e in el.events():
        col = str(e.get("col") or "")
        if e["event"] == "pinbox" and col.startswith(MARK_KEY):
            gid = col[len(MARK_KEY):]
            if e.get("box"):
                out[gid] = e
            else:
                out.pop(gid, None)
    return {k: v for k, v in out.items() if k in ids}


def label_points(st: dict) -> list[tuple[dict, dict]]:
    from . import structure
    return [(g, p) for g in structure.gathers(st) for p in g["points"] if p["kind"] == "label"]


def label_hand(el: Element, st: dict) -> dict[str, dict]:
    ids = {g["id"] for g, _ in label_points(st)}
    out: dict = {}
    for e in el.events():
        gid = str(e.get("col") or "")[len(LABEL_KEY):] if str(e.get("col") or "").startswith(LABEL_KEY) else None
        if not gid:
            continue
        if e["event"] == "pinbox":
            if e.get("box"):
                out[gid] = e
            else:
                out.pop(gid, None)
        elif e["event"] == "pinunplaced":
            out.pop(gid, None)
    return {k: v for k, v in out.items() if k in ids}


def _label_words(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text or "")
    return [w for w in re.findall(r"[^\W\d_]{2,}", "".join(ch for ch in t.lower() if not unicodedata.combining(ch)))]


def place_labels(st: dict, cells: list[dict], toks: list[dict], pitch: float) -> list[dict]:
    import difflib
    ys: dict = {}
    xs: dict = {}
    for c in cells:
        if c.get("box") and c.get("status") not in ("blank", None):
            ys.setdefault(c["row"], []).append(yc(c))
            xs.setdefault(c["col"], []).append(c["box"])
    first = st["columns"][0]["id"] if st["columns"] else None
    pool = list(toks or [])
    out = []
    for g, p in label_points(st):
        e = {"gather": g["id"], "row": g["rows"][0], "col": p.get("col"), "text": p["text"], "box": None, "how": None, "status": "no_token"}
        rows = [r for r in g["rows"] if r in ys]
        want = _label_words(p["text"])
        if rows and want:
            mid = lambda r: sorted(ys[r])[len(ys[r]) // 2]
            y0, y1 = min(mid(r) for r in rows) - pitch, max(mid(r) for r in rows) + pitch
            if p.get("col") and xs.get(p["col"]):
                x0, x1 = min(b[0] for b in xs[p["col"]]) - pitch, max(b[2] for b in xs[p["col"]]) + pitch
            else:
                x0, x1 = 0.0, (min(b[0] for b in xs.get(first) or [[1000.0]]) + pitch)
            cand = [t for t in pool if x0 <= xc(t) <= x1 and y0 <= yc(t) <= y1]
            used = []
            taken = set()
            for w in want:
                best = max(((difflib.SequenceMatcher(None, w, "".join(_label_words(t["text"]))).ratio(), t) for t in cand
                            if tuple(round(v) for v in t["box"]) not in taken), key=lambda x: x[0], default=(0, None))
                if best[1] is not None and best[0] >= 0.7:
                    used.append(best[1])
                    taken.add(tuple(round(v) for v in best[1]["box"]))
            if used:
                e.update(box=[min(t["box"][0] for t in used), min(t["box"][1] for t in used), max(t["box"][2] for t in used),
                              max(t["box"][3] for t in used)], how="token", status="text" if len(used) == len(want) else "part")
        out.append(e)
    return out


def labels_now(el: Element, st: dict, side: dict) -> list[dict]:
    stored = {l["gather"]: l for l in side.get("labels") or []}
    hand = label_hand(el, st)
    out = []
    for g, p in label_points(st):
        l = dict(stored.get(g["id"]) or {"gather": g["id"], "box": None, "how": None, "status": "no_token"})
        l.update(row=g["rows"][0], rows=list(g["rows"]), col=p.get("col"), place=p.get("place"), level=p.get("level", 0), text=p["text"])
        h = hand.get(g["id"])
        if h:
            l.update(box=h["box"], how="carried" if h.get("src") == "cell" else "agent", by=h.get("by"), status="text")
        out.append(l)
    return out


WORD_STATUSES = ("traced", "near", "wider", "differs", "no_token", "ocr_noise")
_WORDS_CACHE: dict = {}


def _page_words(slug: str, page: int) -> list[dict]:
    """The page's OCR words (lines.page_tokens), kept while the words file is unchanged."""
    from . import lines as _L
    p = words.words_path(slug, page)
    try:
        key = (str(p), p.stat().st_mtime_ns)
    except OSError:
        return []
    if _WORDS_CACHE.get("key") != key:
        _WORDS_CACHE.clear()
        _WORDS_CACHE.update(key=key, toks=_L.page_tokens(slug, page) or [])
    return _WORDS_CACHE["toks"]


def read_at(c: dict, v, toks: list[dict], fmt=None) -> None:
    """Set a figure cell's `token`, `status`, `engines`, `conf` from the OCR words that stand in its box (their centre inside it):
    traced when they spell the figure, near when one digit off or only the format differs, differs when they spell another figure,
    no_token when no word with a digit stands there. A cell that is not a figure is left as it is."""
    if not isfig(v, fmt) or not c.get("box"):
        return
    x0, y0, x1, y1 = c["box"]
    inside = sorted((t for t in toks if x0 - 1 <= xc(t) <= x1 + 1 and y0 - 1 <= yc(t) <= y1 + 1 and dg(t.get("text") or "")), key=xc)
    if not inside:
        # no word of the page stands there. A cell traced otherwise (a close-up reading, the figure's shape) keeps that; a word that
        # was put on the cell from elsewhere is not its word
        if c.get("status") not in ("traced", "no_token"):
            for k in ("noise", "noisy", "format"):
                c.pop(k, None)
            c.update(status="no_token", token=None, engines=[], conf=None)
        return
    for k in ("noise", "noisy", "format"):
        c.pop(k, None)
    # the engines' own readings of the place, each joined left to right; the one that agrees best is the cell's word
    by_engine: dict = {}
    for t in inside:
        for en in t.get("engines") or [t.get("engine") or "ocr"]:
            by_engine.setdefault(en, []).append(t)
    d = dg(main_fig(v))
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt

    def judge(text):
        ds = dg(text)
        if (ds == d and format_agrees(v, text, fmt)) or numfmt.reads_parts(str(v), text, fmt):
            return 0, "traced"
        if ds == d or lev1(d, ds):
            return 1, "near"
        # a declared part mark read as one more character ('334.370$893' read '334.3708803'): left out, one digit off is near
        at, k = [], 0
        for ch in str(v):
            if ch.isdigit():
                k += 1
            elif any(ch == m for m, _ in (fmt.parts if fmt else ())):
                at.append(k)
        if len(ds) == len(d) + len(at) and at:
            cut = "".join(x for i, x in enumerate(ds) if i not in {p + j for j, p in enumerate(at)})
            if cut == d or lev1(d, cut):
                return 1, "near"
        return 2, "differs"
    # each engine's reading of the place: its words joined left to right, or one of them alone (a box drawn wide takes in a
    # neighbour's word too): the reading that agrees best is the cell's word
    reads = {}
    for en, ts in by_engine.items():
        opts = [(" ".join(t["text"] for t in ts), ts)] + ([(t["text"], [t]) for t in ts] if len(ts) > 1 else [])
        reads[en] = min(opts, key=lambda o: judge(o[0])[0])
    best = min(reads, key=lambda en: judge(reads[en][0])[0])
    rank, status = judge(reads[best][0])
    if rank == 2 and c.get("status") == "traced":
        return          # traced by a close-up reading before, and the page's words there spell something else: the closer look stands
    c.update(status=status, token=reads[best][0], engines=sorted(en for en in reads if judge(reads[en][0])[0] == rank),
             conf=round(min((t.get("conf") or 0) for t in reads[best][1]), 2))


def _carry(el: Element, st: dict, side: dict) -> bool:
    """Is this placing still that of the element, though it was made for an earlier version? Yes when all that changed the element
    since is the correction of cells (`correct`): a box says where a cell is printed, and a corrected figure is printed where it was.
    Then the corrected cells are read again against the page's words in their boxes (their word may now agree, or no longer), and
    the placing is carried on (`carried`: how many cells). A row dropped, a column split or another reading adopted moves cells:
    that placing is stale, as before. (Mappas pdf 72: two figures corrected in the viewer made the whole table's placing stale, and
    every printed line of the page was listed as held by no cell.)"""
    from .element import CHANGING
    # what changed since is told by the version (one per changing event), not by the time: `at` is to the second, and a correction
    # made in the second of the pin was missed (the placing then stale or carried by the clock; test_pin failed one run in four)
    if not isinstance(side.get("version"), int):
        return False
    since = [e for e in el.events() if e["event"] in CHANGING][side["version"]:]
    if not since or any(e["event"] != "correct" for e in since):
        return False
    cells = {(c["row"], c["col"]): c for c in side.get("cells") or []}
    cols = {c["id"] for c in st.get("columns") or []}
    if any(c["row"] not in st["rows"] or c["col"] not in cols for c in cells.values()):
        return False
    fmt, toks = numfmt.of(el.ref.slug, el.ref), None
    changed = {(e.get("row"), e.get("col")) for e in since}
    for k in changed:
        c = cells.get(k)
        if not c or not c.get("box") or side.get("kind") == "text":
            continue
        v = st["rows"][k[0]].get(k[1])
        if toks is None:
            toks = _page_words(el.ref.slug, el.ref.page) or []
        was = c.get("status")
        if toks:
            c["status"] = None               # read anew: the figure it was traced to is not the cell's figure any more
            read_at(c, v, toks, fmt)
            if c.get("status") is None:
                c["status"] = was if isfig(v, fmt) else ("blank" if not str(v or "").strip() else "dash" if DASH.match(str(v)) else "text")
        elif not str(v or "").strip():
            c["status"] = "blank"
        elif not isfig(v, fmt):
            c["status"] = "dash" if DASH.match(str(v)) else "text"
    side["carried"] = len(changed)
    return True


def load(el: Element, st: dict | None = None) -> dict | None:
    """The sidecar with `stale` set (and the agent boxes applied), or None when the element was never pinned."""
    side = lib.read_json(sidecar_path(el))
    if not side:
        return None
    st = st or el.state()
    side["stale"] = side.get("version") != st["version"] or side.get("fp") != fingerprint(st)
    side["outdated"] = side.get("code", 1) < PIN_CODE        # made by older code: the boxes may be off where the code has improved since
    if side["stale"] and _carry(el, st, side):
        side["stale"] = False          # only figures were corrected since: the places stand (below)
    if renoise(side, st):     # pinned before the noise rule (R49) or under an older one: reclassified here, on the settled values of now
        side["renoised"] = True
    if not side["stale"]:
        hand = agent_boxes(el, st)
        if side.get("grid") is False:        # a cell with no box until one is given by hand: it joins the cells
            left = []
            for u in side.get("unboxed") or []:
                if (u["row"], u["col"]) in hand:
                    hh = hand[(u["row"], u["col"])]
                    side["cells"].append({**u, "how": "agent", "box": hh["box"], **({"poly": hh["poly"]} if hh.get("poly") else {})})
                else:
                    left.append(u)
            side["unboxed"] = left
        toks = None
        for c in side["cells"]:
            h = hand.get((c["row"], c["col"]))
            if h:
                moved = c.get("box") != h["box"]
                c.update(box=h["box"], how="reading" if str(h.get("src") or "").startswith("reading") else "agent", by=h["by"])
                if h.get("poly"):
                    c["poly"] = h["poly"]
                else:
                    c.pop("poly", None)
                # a box given by hand says where the cell is printed; what the OCR read is then what stands THERE, not the word the
                # earlier placing had put on the cell (Mappas pdf 9: on a skewed fold-out that was the next column's figure, and
                # the cell was listed as "read otherwise by the OCR" with its own word, read right, sitting in its box)
                if moved and c.get("status") in WORD_STATUSES and side.get("kind") != "text":
                    if toks is None:
                        toks = _page_words(el.ref.slug, el.ref.page)
                    if toks:
                        read_at(c, st["rows"].get(c["row"], {}).get(c["col"]), toks, numfmt.of(el.ref.slug, el.ref))
        # a hand box on a cell the pin holds no entry for (a column of words the trace never boxes, a row of text it did not find, a
        # box drawn after the pin) is never lost: the cell joins with it, as a table pinned by hand alone has it (_pin_without_grid).
        # fao-crops-1949 p87 footnotes: 51 hand boxes over key, text and text_fr, and only the 17 the trace had placed were loaded,
        # so `view --cells`, cite, witness, structure and the counts missed the rest. An empty cell has nothing to box.
        placed = {(c["row"], c["col"]) for c in side["cells"]}
        col_ids = {c["id"] for c in st.get("columns") or []}
        fmt = None
        for (r, k), h in hand.items():
            v = str((st["rows"].get(r) or {}).get(k) or "").strip()
            if (r, k) in placed or k not in col_ids or not v:
                continue
            fmt = fmt or numfmt.of(el.ref.slug, el.ref)
            side["cells"].append({"row": r, "col": k, "box": h["box"], "status": "no_token" if isfig(v, fmt) else "text",
                                  "how": "reading" if str(h.get("src") or "").startswith("reading") else "agent", "by": h["by"],
                                  **({"poly": h["poly"]} if h.get("poly") else {})})
        hand_h = agent_boxes(el, st, header=True, side=side)
        # a header cell boxed by hand (row `header`, col its header_key), keyed on the recorded head as the box was recorded (side_header_key):
        # the trace leaves out the head cells it cannot spell (a letter 'e' under 'De 36-1 a 48-0'), and keyed on the traced cells alone
        # 'e@2' was 'e', so the hand box was never applied (censo-ejidal p78 t02, p93 t01: c030, c032)
        got = set()
        for hc in side.get("header") or []:
            k = side_header_key(hc, st, side)
            h = hand_h.get(("header", k))
            if h:
                got.add(k)
                hc.update(box=h["box"], how="agent", by=h["by"], **({"confirmed": h["confirmed"]} if h.get("confirmed") else {}))
                if h.get("poly"):
                    hc["poly"] = h["poly"]
                else:
                    hc.pop("poly", None)
        # a recorded head cell the trace has no entry for joins the head with its hand box, as a body cell does above
        rec = [h for h in st.get("header") or [] if h.get("cols")]
        for hc in rec:
            k = header_key(hc, rec)
            h = hand_h.get(("header", k))
            if h and k not in got:
                got.add(k)
                side.setdefault("header", []).append(
                    {"cols": list(hc["cols"]), "levels": list(hc.get("levels") or [1, 1]), "text": hc.get("text"), "status": "header",
                     "source": "recorded", "box": h["box"], "how": "agent", "by": h["by"],
                     **({"confirmed": h["confirmed"]} if h.get("confirmed") else {}),
                     **({"poly": h["poly"]} if h.get("poly") else {})})
        if side.get("header"):
            side["header"].sort(key=lambda r: (r.get("levels") or [1, 1])[0])
        if label_points(st):
            side["labels"] = labels_now(el, st, side)
        if hand:        # one count everywhere (pin line, harness done, check): a hand-boxed figure is traced (French c123, Mulhall c056/c059)
            keep = {k: v for k, v in (side.get("counts") or {}).items() if k in ("unclaimed_lines", "split")}
            side["counts"] = {**counts(side), **keep}
    return side


def hull(side: dict) -> list[float] | None:
    """The box around every cell that has a word (or a hand box): the element's real place on the page. A column none of whose cells
    has a word (a margin the OCR missed) adds its grid slots, so the hull still spans every column."""
    if side.get("kind") == "text" or side.get("grid") is False:      # rows of text, or a table placed only by hand / the reading's boxes
        bs = [c["box"] for c in side["cells"] if c.get("box") and c.get("how") not in ("grid", "none")]
        return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)] if bs else None
    bs = [c["box"] for c in side["cells"] if c.get("how") in BOXED]
    if not bs:
        return None
    seen = {c["col"] for c in side["cells"] if c.get("how") in BOXED}
    bs += [c["box"] for c in side["cells"] if c["col"] not in seen and c.get("status") not in ("blank",) and c.get("how") == "grid"]
    # the printed head is part of the table: its header cells found on the page (words or a crop), not the guessed slots (French pdf 227:
    # the element's box began at the first row and left the head out)
    bs += [h["box"] for h in side.get("header") or [] if h.get("box") and h.get("how") in ("token", "crop", "agent")]
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def valid_poly(poly) -> list[list[float]] | None:
    """Return normalized permille vertices when `poly` holds at least 3 finite non-degenerate points, else None."""
    if not (isinstance(poly, (list, tuple)) and len(poly) >= 3):
        return None
    pts: list[list[float]] = []
    for pt in poly:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
            return None
        x, y = pt[0], pt[1]
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return None
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return None
        pts.append([fx, fy])
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    if max(xs) <= min(xs) or max(ys) <= min(ys):
        return None
    return pts


def draw_box_or_poly(dr, crop, img_size: tuple[int, int], box, outline, width: int = 2,
                     poly=None, bad_boxes: list | None = None, clamp: bool = False) -> bool:
    """Draw a closed permille polygon outline when `poly` is valid, otherwise an axis-aligned rectangle from `box`.
    Returns True when a polygon was drawn and False when it fell back to a rectangle."""
    W, H = img_size
    b = crop or [0.0, 0.0, 1000.0, 1000.0]
    sx = W / max(1e-9, b[2] - b[0])
    sy = H / max(1e-9, b[3] - b[1])
    pts_pm = valid_poly(poly)
    if pts_pm is not None:
        pts = [((p[0] - b[0]) * sx, (p[1] - b[1]) * sy) for p in pts_pm]
        if clamp:
            pts = [(max(0.0, min(W - 1.0, x)), max(0.0, min(H - 1.0, y))) for x, y in pts]
        dr.line(pts + [pts[0]], fill=outline, width=width)
        return True
    x0, y0 = (box[0] - b[0]) * sx, (box[1] - b[1]) * sy
    x1, y1 = (box[2] - b[0]) * sx, (box[3] - b[1]) * sy
    if x1 < x0 or y1 < y0:
        if bad_boxes is not None:
            bad_boxes.append(box)
        x0, x1 = min(x0, x1), max(x0, x1)
        y0, y1 = min(y0, y1), max(y0, y1)
    if clamp:
        x0, x1 = max(0.0, min(W - 1.0, x0)), max(0.0, min(W - 1.0, x1))
        y0, y1 = max(0.0, min(H - 1.0, y0)), max(0.0, min(H - 1.0, y1))
    dr.rectangle([x0, y0, x1, y1], outline=outline, width=width)
    return False


UNTRACED = ("differs", "no_token", "ink", "ocr_noise")


def counts(side: dict) -> dict:
    """The one count of a pinned table, used by `pin`, `harness done`, `check` and the viewer. A figure an agent boxed by hand
    (`pin REF/row/col --box`) is traced (`hand`), whatever the words said: before, the pin line and `harness done` kept it as untraced
    while `check` did not (French c123, Mulhall c056, c059, Indisch c097)."""
    hand = collections.Counter(x["status"] for x in side["cells"] if x.get("how") == "agent" and x["status"] in UNTRACED)
    rbox = sum(1 for x in side["cells"] if x.get("how") == "reading" and x["status"] in UNTRACED)     # boxed where the reading said: not a trace
    c = collections.Counter(x["status"] for x in side["cells"] if not (x.get("how") in ("agent", "reading") and x["status"] in UNTRACED))
    nh = sum(hand.values())
    figs = sum(v for s, v in c.items() if s in ("traced", "near", "wider") + UNTRACED) + nh + rbox
    traced = c["traced"] + c["near"] + c["wider"] + nh
    # ink: a figure's ink where the value should be that no engine read (look_short); boxed on the print, not counted as traced
    return {"figures": figs, "traced": c["traced"], "near": c["near"], "wider": c["wider"], "hand": nh, "differs": c["differs"], "no_token": c["no_token"],
            "ink": c["ink"], "ocr_noise": c["ocr_noise"],
            "dash": c["dash"], "blank": c["blank"], "text": c["text"], "share": round(traced / figs, 3) if figs else None,
            "agent": sum(1 for x in side["cells"] if x.get("how") == "agent"), "boxed": traced,
            "text_traced": sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "token"),
            "label_share": round(sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "token") / c["text"], 3) if c["text"] else None,
            "reading": sum(1 for x in side["cells"] if x.get("how") == "reading"),
            "text_boxed": sum(1 for x in side["cells"] if x["status"] == "text" and x.get("box") and x.get("how") not in ("grid", "none")),
            "text_ink": sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "ink"),
            "text_grid": sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "grid")}


def untraced(side: dict) -> list[dict]:
    """Figure cells no word confirms: no word in the slot, another value there, or only OCR noise there (near and wider are a misread
    or a wider word). Only `differs` is another value; `ocr_noise` is like `no_token` with the noise kept (R49)."""
    return [c for c in side["cells"] if c["status"] in ("differs", "no_token", "ocr_noise") and c.get("how") != "agent"]


# ---- R49: an OCR reading that cannot be the printed figure is noise, not a disagreement -------------------------------------------
# Measured on every sidecar (2026-11-13, 2 027 'differs' in 5 books): see docs/pin-noise.md. Raise NOISE_CODE when the rule changes:
# a sidecar marked with a lower one is reclassified when it is loaded (no re-pin needed) and written back by `dig-a pin --noise`.
NOISE_CODE = 2
NOISE_STATUSES = ("differs", "near", "wider")      # the statuses a word on the page gives; each is checked
_ALIEN = re.compile(r"[^\d\s.,'’`\-–—‒−()\[\]（）/*?%+:;¹²³⁴|Il]")    # not a digit, separator, bracket, mark or a 1 look-alike
NOISE_WHY = {"digits": "its digit count is far from the figure's", "letters": "letters or symbols mixed with the digits",
             "rows": "its box runs over the neighbouring rows", "conf": "the engine itself is unsure of it (under 0.3)",
             "neighbour": "it is the figure of the cell beside it, read where the boxes meet"}


def _edits(a: str, b: str) -> int:
    """How many digits must be changed, dropped or added to turn one digit string into the other."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def neighbours_word(d: str, text: str, beside: list) -> bool:
    """Is this OCR word the figure of a cell beside the one it was found on, not another reading of this one? On a skewed page, or
    where columns stand close, the word of the next cell reaches into a cell's box (Mappas pdf 9: on Rio de Janeiro's 32.437.142$689 the
    word '6.056.1238626', which is Bahia's 6.656.123$625 beside it). It is, when it spells a neighbour's digits within one digit in
    five and is far from this cell's own (over two in five): then it says nothing about this cell. `beside`: the neighbours'
    figures as printed; a sign inside one (the cifrão of '6.656.123$625') may show in the word as one more character."""
    ds = dg(text)
    if len(ds) < 4 or not d:
        return False
    if _edits(ds, d) <= 0.4 * max(len(d), len(ds)):
        return False
    for raw in beside:
        n = dg(raw)
        signs = len(re.findall(r"(?<=\d)[^\d\s.,'’](?=\d)", str(raw)))
        if len(n) >= 4 and _edits(ds, n) <= max(1, len(n) // 5) + signs:
            return True
    return False


def noise_why(d: str, text: str, box=None, row_h: float | None = None, conf=None, status: str = "differs") -> list[str]:
    """Why an OCR word (`text`, its `box`, `conf`) cannot be the print of a figure whose digits are `d`; [] when it can (R49).
      digits   its digit count is off by more than 1 (by more than 1 + len(d)//6 for long figures): '948723958742723423' for 88, '1' for
               364; one digit dropped or added stays a disagreement (88 / 8, 1 637 / 16 371)
      letters  two or more letters or symbols mixed with the digits ('X××8874', '20mg', 'St5'); one stays ('40S' for 498: S for 8)
      rows     its box is over 1.75 times the cell's row height (`row_h`): a word read down two rows or more of a column
               (traced words: 0.1% are that tall)
      conf     the engine gave it under 0.3
    `status` near or wider (the word's digits are the figure's, one off): only letters applies; such a word can be the figure."""
    out = []
    ds = dg(text)
    near = status in ("near", "wider")
    if not near and d and abs(len(ds) - len(d)) > 1 + len(d) // 6:
        out.append("digits")
    if len(_ALIEN.findall(text or "")) >= 2:
        out.append("letters")
    if not near and box and row_h and (box[3] - box[1]) > 1.75 * row_h:
        out.append("rows")
    if not near and conf is not None and conf < 0.3:
        out.append("conf")
    return out


def crop_noise(d: str, read: str) -> list[str]:
    """`noise_why` for what one engine read in the close-up of a cell (all its words in the slot, joined: '18 186' is 5 digits)."""
    return noise_why(d, read) if read else []


def mark_noise(cells: list[dict], st: dict, pitch: float) -> int:
    """Give `ocr_noise` to every figure cell whose word cannot be the printed figure (noise_why): the word, its box, engines and conf stay,
    `noise` says why and `noisy` the status it had. It is not a disagreement: not near/differs/wider, not raised, not offered as a value.
    Idempotent. Returns the number of cells marked."""
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    down = {(rid, sp["anchor"]): 1 + len(sp.get("down") or []) for rid, ss in (st.get("spans") or {}).items() for sp in ss}
    n = 0
    rows = list(st["rows"])
    cols = [x["id"] for x in st["columns"]]
    ri, ci = {r: i for i, r in enumerate(rows)}, {k: i for i, k in enumerate(cols)}

    def beside(r, k):
        out = []
        for dr, dc in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            i, j = ri.get(r, -9) + dr, ci.get(k, -9) + dc
            if 0 <= i < len(rows) and 0 <= j < len(cols):
                out.append(main_fig(vals.get((rows[i], cols[j])) or ""))
        return [x for x in out if dg(x)]
    for c in cells:
        if c.get("status") not in NOISE_STATUSES or not c.get("token"):
            continue
        d = dg(main_fig(vals.get((c["row"], c["col"])) or ""))
        if not d:
            continue
        if c["status"] == "differs" and neighbours_word(d, c["token"], beside(c["row"], c["col"])):
            c.update(noisy=c["status"], status="ocr_noise", noise=["neighbour"])        # whoever placed the box: the word is not this cell's
            n += 1
            continue
        if c.get("how") == "agent":
            continue
        why = noise_why(d, c["token"], c.get("box"), pitch * down.get((c["row"], c["col"]), 1) if pitch else None, c.get("conf"), c["status"])
        if why:
            c.update(noisy=c["status"], status="ocr_noise", noise=why)
            n += 1
    return n


def renoise(side: dict, st: dict) -> bool:
    """Bring a loaded sidecar up to the current noise rule (NOISE_CODE) in place: cells marked by an older rule go back to what they
    were, then the rule runs again; counts are redone. True when anything changed."""
    if side.get("noise", 0) >= NOISE_CODE:
        return False
    before = [(c.get("status"), tuple(c.get("noise") or ())) for c in side["cells"]]
    for c in side["cells"]:
        if c.get("status") == "ocr_noise" and c.get("noisy"):
            c["status"] = c.pop("noisy")
            c.pop("noise", None)
    mark_noise(side["cells"], st, side.get("pitch") or 0)
    side["noise"] = NOISE_CODE
    keep = {k: v for k, v in (side.get("counts") or {}).items() if k in ("unclaimed_lines", "split")}
    side["counts"] = {**counts(side), **keep}
    return before != [(c.get("status"), tuple(c.get("noise") or ())) for c in side["cells"]]


def renoise_all(slug: str | None = None, write: bool = False, pages: set[int] | None = None) -> dict:
    """The noise rule over every pinned table (one book, or all): {book: Counter of differs/near/wider before → kept or ocr_noise}. `write`:
    the sidecars brought up to NOISE_CODE are written back (a re-read just before, so a pin made meanwhile is not overwritten). Cheap:
    no OCR, no image; `load` does the same in memory for a sidecar not written back. `pages`: with `write`, only these pdf pages are
    looked at at all (a harness run's own unit, R57); without `write` every page is listed, as before."""
    from .element import all_elements
    out = collections.defaultdict(collections.Counter)
    for d in sorted(lib.home().glob(f"sources/{slug or '*'}")):
        for el in all_elements(d.name):
            if write and pages is not None and el.ref.page not in pages:
                continue
            p = sidecar_path(el)
            side = lib.read_json(p) if p.exists() else None
            if not side or not side.get("cells") or "pitch" not in side:
                continue
            st = el.state()
            for c in side["cells"]:
                was = c.get("noisy") or c.get("status")
                if was in NOISE_STATUSES:
                    out[d.name][f"{was} before"] += 1
            side.pop("noise", None)          # judged again under the current rule, whatever marked it
            renoise(side, st)
            for c in side["cells"]:
                if c.get("status") == "ocr_noise":
                    out[d.name][f"{c.get('noisy') or 'differs'} -> ocr_noise" + (' (neighbour)' if 'neighbour' in (c.get('noise') or []) else '')] += 1
                elif c.get("status") in NOISE_STATUSES:
                    out[d.name][f"{c['status']} kept"] += 1
            if write:
                now = lib.read_json(p) or {}
                if now.get("at") == side.get("at") and now.get("noise", 0) < NOISE_CODE:
                    words._write_compact(p, side)
                    out[d.name]["written"] += 1
    return out


# ---- the printed column head ----------------------------------------------------------------------------------------------------

def column_windows(st: dict, res: dict) -> dict | None:
    """Where a pinned table's columns and first row are: {cells, ids, top (the first row's height, tilt taken out), win {column: (x0, x1)}}.
    Each column's x-range runs half-way to its neighbours' centres (the centre is where its cells' words are, else the grid's column x),
    and is never narrower than its own words."""
    cells = res["cells"]
    figs = [c for c in cells if c.get("how") in BOXED and c["status"] in ("traced", "near", "wider", "dash", "text")]
    if not figs or len(res["colx"]) < 1:
        return None
    skew, pitch, H, colx = res["skew"], res["pitch"], res["H"], res["colx"]
    ids = [c["id"] for c in st["columns"]]
    vcols = ids[1:]
    top = min(yc({"box": c["box"]}) - skew * xc({"box": c["box"]}) for c in figs)
    x_lo = min(c["box"][0] for c in figs)
    n = len(colx)

    own: dict[str, list] = {}
    for c in cells:
        if c.get("how") in BOXED:
            own.setdefault(c["col"], []).append(c["box"])

    # each column's x-range: half-way to its neighbours' centres (the centre is where its cells' words are, else the grid's column x),
    # and never narrower than its own words
    rng = {cid: (statistics.median(b[0] for b in bs), statistics.median(b[2] for b in bs)) for cid, bs in own.items() if len(bs) >= 2}
    cen = {}
    for k, cid in enumerate(ids):
        if cid in rng:
            cen[cid] = (rng[cid][0] + rng[cid][1]) / 2
        elif k >= 1 and k - 1 < n:
            cen[cid] = colx[k - 1]
    order = sorted(cen, key=lambda c: cen[c])
    win = {}
    for k, cid in enumerate(order):
        lf = (cen[order[k - 1]] + cen[cid]) / 2 if k > 0 else None
        rt = (cen[order[k + 1]] + cen[cid]) / 2 if k < len(order) - 1 else None
        lf = lf if lf is not None else cen[cid] - ((rt - cen[cid]) if rt is not None else 20)
        rt = rt if rt is not None else cen[cid] + (cen[cid] - lf)
        if cid in rng:
            lf, rt = min(lf, rng[cid][0]), max(rt, rng[cid][1])
        win[cid] = (lf, rt)

    return {"cells": cells, "ids": ids, "top": top, "win": win, "figs": figs}


def _page_gray(slug: str, page: int, dpi: int = 300):
    try:
        import numpy as np
        import pymupdf
    except ImportError:
        return None
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def cut_run(t: dict, at: list[float], reach: float, H: float, gray=None) -> list[dict]:
    """A word run cut at the x positions `at`: each cut is moved to the widest ink gap within `reach` of it (`gray`: the page in grey;
    without it, or with no gap of a fifth of a line height there, the cut stays where asked). Each piece is trimmed to its own ink and
    given the run's letters in proportion to its width (est). Returns the pieces, left to right; [t] when nothing is cut."""
    x0, y0, x1, y1 = t["box"]
    text = t["text"]
    at = [c for c in at if x0 < c < x1]
    if not at:
        return [t]
    ink, px = None, 1.0
    if gray is not None:
        Hp, Wp = gray.shape
        band = gray[int(y0 / 1000 * Hp):int(y1 / 1000 * Hp) + 1, int(x0 / 1000 * Wp):int(x1 / 1000 * Wp) + 1]
        if band.size:
            import numpy as np
            ink = (band < min(160, float(np.median(band)) - 50)).sum(axis=0) >= 2
            px = (x1 - x0) / max(1, len(ink))               # permille per pixel column
    cuts = []
    for c in at:
        if ink is not None:
            # blank runs of pixel columns near the cut; beyond the run's ends counts as blank, so a cut whose gap is the run's own end
            # (the run already stops at the column's edge) falls outside it and cuts nothing
            lo, hi = int((c - reach - x0) / px), int((c + reach - x0) / px) + 1
            gaps, i = [], lo
            while i < hi:
                if 0 <= i < len(ink) and ink[i]:
                    i += 1
                    continue
                j = i
                while j < hi and not (0 <= j < len(ink) and ink[j]):
                    j += 1
                gaps.append((j - i, -abs(x0 + (i + j) / 2 * px - c), x0 + (i + j) / 2 * px))
                i = j
            gaps = [g for g in gaps if g[0] * px >= 0.2 * H]
            if gaps:
                c = max(gaps)[2]
            if not x0 < c < x1:
                continue
        cuts.append(c)
    edges = [x0] + sorted(cuts) + [x1]
    parts = []
    for a, b in zip(edges, edges[1:]):
        ca, cb = round(len(text) * (a - x0) / (x1 - x0)), round(len(text) * (b - x0) / (x1 - x0))
        pa, pb = a, b
        if ink is not None:                                 # trimmed to the piece's own ink
            cols = [k for k in range(max(0, int((a - x0) / px)), min(len(ink), int((b - x0) / px) + 1)) if ink[k]]
            if not cols:
                continue
            pa, pb = max(a, x0 + cols[0] * px), min(b, x0 + (cols[-1] + 1) * px)
        if text[ca:cb].strip() and pb - pa > 0.3 * H:
            parts.append(dict(t, text=text[ca:cb].strip(), box=[round(pa, 1), y0, round(pb, 1), y1], est=True, cut=True))
    return parts if len(parts) >= 2 else [t]


def trace_header(st: dict, res: dict, toks: list[dict], gray=None, cs=None) -> list[dict]:
    """Boxes of the printed column head: one per header cell, spanning its columns. With a recorded header (`st["header"]`, the faithful
    layer: text, cols, levels) each cell's text is matched, fuzzy, to the words above the first row within the x-range of its columns;
    without one (fallback) each column's name is matched there instead, and only names the page spells (half their letters) are kept.
    Returns [{cols, levels, text, status: header, how: token|grid, box, token, source: recorded|names}]."""
    g = column_windows(st, res)
    if g is None:
        return []
    cells, skew, pitch, H, colx, ids, top, win = g["cells"], res["skew"], res["pitch"], res["H"], res["colx"], g["ids"], g["top"], g["win"]
    def xr(cid):
        return win.get(cid)
    # a recorded head is searched as far up as a tall block goes (French 227: 14 lines of the table above its first row); the fallback on
    # column names stays near the first row, where a title or the text above is less likely to spell a name
    depth = max(20 * pitch, 150.0) if st.get("header") else 6 * pitch
    above = [t for t in toks if t["text"].strip() and top - depth < yc(t) - skew * xc(t) < top - 0.5 * pitch]
    # words a cell of this table already holds (a section title such as 'UNION DES RÉPUBLIQUES …' between the head and the first figure
    # row) are not head words: French pdf 62 imp took 'UNION' for the head cell 'UNITÉS.'
    held = [c["box"] for c in cells if c.get("how") in BOXED and c.get("box")]
    above = [t for t in above if not any(b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3] for b in held)]
    # a heading line of the table printed across the width (a country title) is not head either, even when pin left it a grid slot:
    # drop a printed line whose words spell most of the label of a row with no figures
    import difflib
    heads = [fold(str(cl.get(ids[0]) or "")) for cl in st["rows"].values()
             if not any(re.search(r"\d", str(v or "")) for k, v in cl.items() if k != ids[0])]
    heads = [h for h in heads if len(h) >= 6]
    if heads and above:
        rows_of: list[list] = []
        for t in sorted(above, key=yc):
            if rows_of and abs(yc(t) - yc(rows_of[-1][0])) < 0.6 * H:
                rows_of[-1].append(t)
            else:
                rows_of.append([t])
        drop = set()
        for ln in rows_of:
            got = "".join(fold(t["text"]) for t in sorted(ln, key=lambda t: t["box"][0]))
            for h in heads:
                sm = difflib.SequenceMatcher(None, h, got, autojunk=False)
                if sum(m.size for m in sm.get_matching_blocks()) >= 0.6 * len(h) and len(got) <= 1.6 * len(h):
                    drop |= {id(t) for t in ln}
                    break
        above = [t for t in above if id(t) not in drop]
    taken: set = set()
    recorded = bool(st.get("header"))
    want = ([(h["text"], list(h["cols"]), list(h["levels"])) for h in st["header"]] if recorded
            else [(str(c.get("name") or ""), [c["id"]], [1, 1]) for c in st["columns"]])
    out = []
    # the deepest head line first (nearest the figures), so a cell above does not take a word of the one below ('U.' of 'U. States')
    for text, cols, levels in sorted(want, key=lambda w: -w[2][0]):
        rs = [xr(c) for c in cols if c in ids]
        rs = [r for r in rs if r]
        if not rs or len(fold(text)) < 2:
            continue
        x0, x1 = min(r[0] for r in rs), max(r[1] for r in rs)
        wid = x1 - x0
        cand = sorted([t for t in above if id(t) not in taken and x0 - 0.15 * wid <= xc(t) <= x1 + 0.15 * wid], key=lambda t: t["box"][0])
        # the same text printed over the next columns (French units lines 'Quint¹ métr.' four times, Indisch 'Eur. Inh. Chin.' per group):
        # a word outside this cell's columns that lies over another cell of the same head lines spelling it is that cell's, never this one's
        # (French pdf 291: 'au brut.' took the 'au' of 'au net.')
        def others_word(t):
            if x0 <= xc(t) <= x1:
                return False
            ft = fold(t["text"])
            for o_text, o_cols, o_lv in want:
                if o_cols == cols or o_lv[0] > levels[1] or o_lv[1] < levels[0] or not ft or ft not in fold(o_text):
                    continue
                ors = [xr(c) for c in o_cols if c in ids and xr(c)]
                if ors and min(r[0] for r in ors) <= xc(t) <= max(r[1] for r in ors) and not set(o_cols) & set(cols):
                    return True
            return False
        cand = [t for t in cand if not others_word(t)]
        ws, share = _match_text(text, cand, H, (x0 + x1) / 2, lines=True)
        # a run the OCR read as one word over this cell's columns and its neighbours' ('Quintmetr.uintr.millefr.uintmetr…', French pdf 227:
        # the whole units line one word over six columns): its part over this cell's columns, cut at the ink gaps nearest their edges, is
        # tried as a word of its own; when it spells the cell better, the run is replaced by its pieces and the rest stays for the neighbours
        # (a line across the page, not a word printed upright: Indisch heads print many upright)
        runs = [t for t in above if id(t) not in taken and t["box"][0] < x1 and t["box"][2] > x0 and len(t["text"]) >= 4
                and t["box"][2] - t["box"][0] > 2 * (t["box"][3] - t["box"][1])
                and t["box"][2] - t["box"][0] > 1.3 * wid and (t["box"][0] < x0 - 0.15 * wid or t["box"][2] > x1 + 0.15 * wid)]
        if runs:
            cut = {id(t): cut_run(t, [x0, x1], 0.3 * wid, H, gray) for t in runs}
            mids = [p for t in runs for p in cut[id(t)] if len(cut[id(t)]) > 1 and x0 <= xc(p) <= x1]
            if mids:
                cand3 = sorted([t for t in cand if id(t) not in cut] + mids, key=lambda t: t["box"][0])
                ws3, share3 = _match_text(text, cand3, H, (x0 + x1) / 2, lines=True)
                # the pieces' letters are shared out by width, so they spell a little worse than the run: a match that took the whole run
                # over the neighbours' columns gives way to its piece as long as the piece still spells the cell
                # and only for a cell printed on one line, as a run is (a piece joined to words of other lines is a chance spelling)
                if ws3 and share3 >= 0.5 and max(yc(w) for w in ws3) - min(yc(w) for w in ws3) < 0.6 * H \
                        and (share < 0.5 or share3 >= share - 0.02 or any(id(w) in cut for w in ws)):
                    used = {id(p) for p in ws3}
                    for t in runs:
                        if len(cut[id(t)]) > 1 and any(id(p) in used for p in cut[id(t)]):
                            k = next(i for i, u in enumerate(above) if u is t)
                            above[k:k + 1] = cut[id(t)]
                    ws, share = ws3, share3
        # a word outside the cell's columns that adds nothing is a neighbour's (French pdf 227 right: 'fr. c.' took the 'fr.' of the left
        # table's 'mille fr.' across the rule)
        inner = [t for t in ws if x0 <= xc(t) <= x1]
        if ws and inner and len(inner) < len(ws):
            ws2, share2 = _match_text(text, inner, H, (x0 + x1) / 2, lines=True)
            if ws2 and share2 >= share - 0.01:
                ws, share = ws2, share2
        if recorded and (not ws or share < 0.5):
            ws4, share4 = _over_found_heads(text, cols, levels, out, toks, taken, x0, x1, wid, pitch, H, gray, others_word)
            if ws4:
                ws, share = ws4, share4
        rec = {"cols": cols, "levels": levels, "text": text, "status": "header", "source": "recorded" if recorded else "names"}
        if ws and share >= 0.5:
            # a cell's words lie on one or a few lines close together: drop words far from the rest (a word of another level)
            # words fall in bands down the page apart by a gap (the cell's own lines, and prose or another table's head above that
            # repeats a word: 'millions of', 'Total'); keep the band that spells the cell best, the lowest (nearest the table) on a tie.
            # Mulhall pdf 22 t10: 'Millions of Acres' took 'millions of' from the prose 9 lines up, 'Total' the head of t08 above.
            # Words are put in printed lines; every run of adjacent lines (no gap over 2.5 line heights) is scored by how well it spells
            # the cell (extra letters cost), and the best is kept: the fewest lines, then the lowest, on a tie.
            ws = sorted(ws, key=yc)
            lines = [[ws[0]]]
            for t in ws[1:]:
                if yc(t) - statistics.median(yc(u) for u in lines[-1]) > 0.6 * H:
                    lines.append([])
                lines[-1].append(t)
            if len(lines) > 1:
                import difflib
                L = fold(text)

                def spells(b):
                    got = "".join(fold(t["text"]) for ln in b for t in sorted(ln, key=lambda t: t["box"][0]))
                    sm = difflib.SequenceMatcher(None, L, got, autojunk=False)
                    return sum(m.size for m in sm.get_matching_blocks()) / max(1, len(L)) - 0.01 * max(0, len(got) - len(L))
                runs = []
                for i in range(len(lines)):
                    for j in range(i, len(lines)):
                        if j > i and yc(lines[j][0]) - yc(lines[j - 1][-1]) > 2.5 * H:
                            break
                        runs.append((round(spells(lines[i:j + 1]), 2), -(j - i), yc(lines[j][-1]), lines[i:j + 1]))
                ws = [t for ln in max(runs, key=lambda r: r[:3])[3] for t in ln]
            ym = statistics.median(yc(t) for t in ws)
            ws = [t for t in ws if abs(yc(t) - ym) < 3.5 * H] or ws
            def theirs(t, cols=cols, levels=levels):
                """a word over a head cell of another level whose recorded text spells it (Indisch pdf 87 'Bijgekomen', pdf 43 'Gebiedsdeel')"""
                ft = fold(t["text"])
                for o_text, o_cols, o_lv in want:
                    if (o_cols, o_lv) == (cols, levels) or not ft or ft not in fold(o_text):
                        continue
                    ors = [xr(c) for c in o_cols if c in ids and xr(c)]
                    if ors and min(r[0] for r in ors) - 2 <= xc(t) <= max(r[1] for r in ors) + 2:
                        return True
                return False
            more = _rest_of_head(text, ws, [t for t in above if id(t) not in taken and not theirs(t)], x0, x1, H, gray)
            if more:
                rec["rest"] = " ".join(t["text"] for t in more)
            ws = ws + more
            for t in ws:
                taken.add(id(t))
            rec.update(how="token", token=" ".join(t["text"] for t in ws)[:80], conf=round(min((t.get("conf") or 0) for t in ws), 2),
                       box=[round(min(t["box"][0] for t in ws), 1), round(min(t["box"][1] for t in ws), 1),
                            round(max(t["box"][2] for t in ws), 1), round(max(t["box"][3] for t in ws), 1)])
        elif recorded:      # a recorded cell the words do not spell: a slot over its columns, above the first row by its level
            yb = top - pitch * (0.8 + 0.9 * (max(h["levels"][1] for h in st["header"]) - levels[1]))
            box = [round(x0, 1), round(yb - 0.9 * pitch * (levels[1] - levels[0] + 1), 1), round(x1, 1), round(yb, 1)]
            # where other cells of the same head lines were found, the slot takes their height: a section title between the head and
            # the first row (French pdf 62 'UNION DES RÉPUBLIQUES …') put the slot of the vertical 'UNITÉS.' on the title
            near = [o["box"] for o in out if o.get("how") == "token" and o["levels"][0] <= levels[1] and o["levels"][1] >= levels[0]]
            if near:
                box[1], box[3] = round(min(b[1] for b in near), 1), round(max(b[3] for b in near), 1)
            box = [max(0.0, box[0]), max(0.0, box[1]), min(1000.0, box[2]), min(1000.0, box[3])]   # on the page (French 228 left: x -23)
            rec.update(how="grid", box=box)
        else:
            continue
        out.append(rec)
    fit_head_to_ink(out, xr, top, depth, pitch, H, gray, cs)
    return sorted(out, key=lambda r: r["levels"][0])


def _over_found_heads(text: str, cols: list, levels: list, found: list[dict], toks: list[dict], taken: set, x0: float, x1: float, wid: float,
                      pitch: float, H: float, gray, others_word) -> tuple[list[dict], float]:
    """A head cell not found within reach of the first row is looked for just above the head cells found under it (R118): its words
    stand over its columns, at most a few lines above the highest of them. A tall item heading between the head and the first row of
    figures puts the top head out of the first search (tabgencom-fr-1928-p1 pdf 311 left: 'COMMERCE GÉNÉRAL.' at y 67-74, the first
    figure row at y 224, the heading lines 168-216). A word read over several heads ('COMMERCE GENERAL. COMMERCE SPECIAL.' as one) is
    cut at this cell's columns first (cut_run). Returns (words, share) when they spell the cell, else ([], 0.0)."""
    below = [o["box"] for o in found if o.get("how") == "token" and o["levels"][0] > levels[1] and set(o["cols"]) & set(cols)]
    if not below:
        return [], 0.0
    yb = min(b[1] for b in below)
    reach = max(6 * pitch, 4 * H)
    pool = [t for t in toks if t["text"].strip() and id(t) not in taken and yb - reach < yc(t) < yb and t["box"][2] > x0 and t["box"][0] < x1]
    out = []
    for t in pool:
        if t["box"][2] - t["box"][0] > 1.3 * wid and (t["box"][0] < x0 - 0.15 * wid or t["box"][2] > x1 + 0.15 * wid):
            out += [p for p in cut_run(t, [x0, x1], 0.3 * wid, H, gray) if x0 <= xc(p) <= x1]      # its part over this cell's columns
        elif x0 - 0.15 * wid <= xc(t) <= x1 + 0.15 * wid and not others_word(t):
            out.append(t)
    ws, share = _match_text(text, sorted(out, key=lambda t: t["box"][0]), H, (x0 + x1) / 2, lines=True)
    if not ws or share < 0.5 or max(t["box"][3] for t in ws) > yb + 0.5 * H:
        return [], 0.0
    return ws, share


def _rule_between(gray, x0: float, x1: float, ya: float, yb: float) -> bool:
    """A rule printed across [x0, x1] somewhere between the heights ya and yb (permille): a pixel row mostly dark over that width."""
    if gray is None or yb <= ya:
        return False
    Hp, Wp = gray.shape
    X0, X1 = max(0, int(x0 * Wp / 1000)), min(Wp, int(x1 * Wp / 1000))
    Y0, Y1 = max(0, int(ya * Hp / 1000)), min(Hp, int(yb * Hp / 1000) + 1)
    if X1 - X0 < 5 or Y1 <= Y0:
        return False
    band = gray[Y0:Y1, X0:X1] < 130
    return bool((band.mean(axis=1) > 0.8).any())


def _rest_of_head(text: str, ws: list[dict], pool: list[dict], x0: float, x1: float, H: float, gray=None) -> list[dict]:
    """The words of a head cell's other printed lines that its first match left out, because the OCR misread them past fuzzy matching
    (Tableau 1928 pdf 188 'DROITS / perçus.', the second line read 'perqus.'): a word over the cell's columns, on a line just above or
    below the words found (within 1.8 line heights, no rule printed between), that spells most of the letters still missing, and that
    no head of another level spells (the caller leaves those out of `pool`) (R78). Returns the words to add."""
    import difflib
    L = fold(text)
    got = "".join(fold(t["text"]) for t in sorted(ws, key=lambda t: (round(yc(t) / max(H, 1.0)), t["box"][0])))
    sm = difflib.SequenceMatcher(None, L, got, autojunk=False)
    have = set()
    for b in sm.get_matching_blocks():
        have |= set(range(b.a, b.a + b.size))
    rest = "".join(ch for i, ch in enumerate(L) if i not in have)
    if len(rest) < 3:
        return []
    top, bot = min(t["box"][1] for t in ws), max(t["box"][3] for t in ws)
    add = []
    for t in sorted(pool, key=lambda t: min(abs(t["box"][1] - bot), abs(top - t["box"][3]))):
        if t in ws or not (x0 - 0.1 * (x1 - x0) <= t["box"][0] and t["box"][2] <= x1 + 0.1 * (x1 - x0)):
            continue                    # the whole word over the cell's columns (an upright word boxed across: Indisch pdf 323)
        ft = fold(t["text"])
        near = -0.3 * H <= t["box"][1] - bot <= 1.8 * H or -0.3 * H <= top - t["box"][3] <= 1.8 * H
        if not near or len(ft) < 3 or difflib.SequenceMatcher(None, ft, rest, autojunk=False).ratio() < 0.6:
            continue
        ya, yb = (bot, t["box"][1]) if t["box"][1] >= bot - 0.3 * H else (t["box"][3], top)
        if _rule_between(gray, max(x0, t["box"][0]), min(x1, t["box"][2]), ya, yb):
            continue                    # beyond a rule: another part of the head, or a title (IIA pdf 405 'YIELD PER HA.')
        add.append(t)
        top, bot = min(top, t["box"][1]), max(bot, t["box"][3])
        m = difflib.SequenceMatcher(None, rest, ft, autojunk=False)
        used = set()
        for b in m.get_matching_blocks():
            used |= set(range(b.a, b.a + b.size))
        rest = "".join(ch for i, ch in enumerate(rest) if i not in used)
        if len(rest) < 3:
            break
    return add


def fit_head_to_ink(head: list[dict], xr, top: float, depth: float, pitch: float, H: float, gray, cs=None) -> int:
    """A head cell placed by its words on less than its letters need, as placement measures it (too_small, by the page's character
    size), is grown to its ink (R78): the marks touching its box and those within half a character of them. It stays in its own band:
    between the head cells printed above and below it over its columns (of whatever kind: grid slots too) and the rules nearest it, in its
    own columns and across by at most one character height a side, off every other head cell's box. A mark clipped at the window's edge,
    and a long thin one, is a rule: never taken, and the growth stops at a rule across. Seen: Mulhall pdf 26 'Oats' (upright, one letter
    boxed), Tableau pdf 63 'Droits / perçus.'; the judge's 20261117T012234 cases (a title above, a broken rule, sub-heads below, show-
    through) must not grow. Returns how many boxes grew."""
    if gray is None or not head or not cs:
        return 0
    try:
        import cv2
        import numpy as np
    except ImportError:
        return 0
    Hp, Wp = gray.shape
    px, py = Wp / 1000.0, Hp / 1000.0
    cw, chh = cs
    grown = 0
    for rec in head:
        b = rec.get("box")
        if rec.get("how") != "token" or not b:
            continue
        n = text_chars(rec.get("text"))
        if too_small(n, [b], cs) is None:
            continue
        rs = [xr(c) for c in rec["cols"] if xr(c)]
        if not rs:
            continue
        others = [o for o in head if o is not rec and o.get("box")]
        lv = rec.get("levels") or [1, 1]
        x0w, x1w = max(min(r[0] for r in rs), b[0] - chh), min(max(r[1] for r in rs), b[2] + chh)
        x0w, x1w = min(x0w, b[0]), max(x1w, b[2])

        def over(o):
            return min(o["box"][2], x1w) > max(o["box"][0], x0w)
        above_ = [o["box"][3] for o in others if over(o) and (o.get("levels") or [1, 1])[1] < lv[0] and o["box"][3] <= b[1] + 1]
        below_ = [o["box"][1] for o in others if over(o) and (o.get("levels") or [1, 1])[0] > lv[1] and o["box"][1] >= b[3] - 1]
        wy0 = max([top - depth] + above_)
        wy1 = min([top - 0.3 * pitch] + below_)
        X0, X1 = max(0, int(x0w * px)), min(Wp, int(x1w * px) + 1)
        Y0, Y1 = max(0, int(wy0 * py)), min(Hp, int(wy1 * py) + 1)
        if X1 - X0 < 3 or Y1 - Y0 < 3 or not (Y0 <= int(b[1] * py) and int(b[3] * py) <= Y1):
            continue
        roi = gray[Y0:Y1, X0:X1]
        m = (roi < min(130, int(np.median(roi)) - 80)).astype(np.uint8)      # print, not show-through
        k, _, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        comps, rules = [], []
        rw, rh = X1 - X0, Y1 - Y0
        for i in range(1, k):
            x, y, w, hh, a = (int(v) for v in stats[i, :5])
            cb = [(X0 + x) / px, (Y0 + y) / py, (X0 + x + w) / px, (Y0 + y + hh) / py]
            if a < 4:
                continue
            clipped = x == 0 or x + w >= rw or y == 0 or y + hh >= rh
            if clipped or w > 4 * max(hh, 1) and w / px > 2 * chh or hh > 4 * max(w, 1) and hh / py > 3 * chh:
                if w > 2 * hh:
                    rules.append(cb)          # a rule across: the growth stops there
                continue
            cx, cy = (cb[0] + cb[2]) / 2, (cb[1] + cb[3]) / 2
            if any(o["box"][0] <= cx <= o["box"][2] and o["box"][1] <= cy <= o["box"][3] for o in others):
                continue
            comps.append(cb)
        top_r = max([r[3] for r in rules if r[3] <= b[1] + 0.5] + [wy0])
        bot_r = min([r[1] for r in rules if r[1] >= b[3] - 0.5] + [wy1])
        comps = [c for c in comps if c[1] >= top_r and c[3] <= bot_r]
        new, gap = list(b), 0.5 * chh
        changed = True
        while changed:
            changed = False
            for c in comps:
                if c[0] >= new[0] and c[2] <= new[2] and c[1] >= new[1] and c[3] <= new[3]:
                    continue
                if c[0] <= new[2] + gap and c[2] >= new[0] - gap and c[1] <= new[3] + gap and c[3] >= new[1] - gap:
                    new = [min(new[0], c[0]), min(new[1], c[1]), max(new[2], c[2]), max(new[3], c[3])]
                    changed = True
        new = [round(v, 1) for v in new]
        if new != b and any(min(new[2], o["box"][2]) > max(new[0], o["box"][0]) and min(new[3], o["box"][3]) > max(new[1], o["box"][1])
                            for o in others):
            continue                        # grown onto another head cell: left as the words gave it
        if new != b:
            rec["box"], rec["grown"] = new, "its ink: the words gave part of it (a head printed upright, or on two lines)"
            grown += 1
    return grown

def look_header(head: list[dict], reader, H: float) -> dict:
    """The second look at the head: every recorded header cell the page's words did not spell (a grid slot) is read again in a crop of its
    slot at high dpi, as printed and, when that does not spell it, turned a quarter each way (Indisch heads are often printed upright).
    Spelled (half its letters, as on the page): the cell gets the words' box (how=crop, `turned` when read turned). Returns {cells, traced}."""
    todo = [h for h in head if h.get("how") == "grid" and h.get("box")]
    if not todo:
        return {"cells": 0, "traced": 0}
    pad = 0.15 * H
    boxes = [[max(0.0, h["box"][0] - pad), max(0.0, h["box"][1] - pad), min(1000.0, h["box"][2] + pad), min(1000.0, h["box"][3] + pad)]
             for h in todo]
    best: dict[int, tuple] = {}
    # a slot much taller than wide holds upright words: read turned first (read as printed, an engine reads an upright line but places
    # its words along it by guess, Indisch pdf 229 'Totaal aantal op 31 Dec.' came out upside down)
    tall = [(b[3] - b[1]) * 1.4 > (b[2] - b[0]) * 1.5 for b in boxes]      # permille down is about 1.4 permille across on these pages
    for turn in (90, -90, 0, 1):
        left = [i for i in range(len(todo)) if best.get(i, (0,))[0] < 0.5 and (tall[i] == (turn in (90, -90)) if turn != 1 else True)]
        if turn == 1:           # the other way round for what is left: a wide slot turned, a tall one as printed
            left = [i for i in left if not tall[i]]
            turn = 90
        if not left:
            continue
        reads = reader.read([boxes[i] for i in left], white=0.3, rotate=turn)
        for i, got in zip(left, reads):
            b = boxes[i]
            toks = [t for ts in got.values() for t in ts if (t.get("text") or "").strip()
                    and b[0] - 1 <= xc(t) <= b[2] + 1 and b[1] - 1 <= yc(t) <= b[3] + 1
                    and (turn or (t["box"][3] - t["box"][1]) * 1.4 <= 1.5 * (t["box"][2] - t["box"][0]) or len(t["text"]) <= 2)]
            # matched where its lines run across: the turned crop's own frame
            cand = sorted(({"text": t["text"], "box": t["rbox"] if turn else t["box"], "conf": t.get("conf"), "_t": t} for t in toks),
                          key=lambda t: t["box"][0])
            ws, share = _match_text(todo[i]["text"], cand, H, None, lines=True)
            if ws and share > best.get(i, (0,))[0]:
                best[i] = (share, turn, [w["_t"] for w in ws])
    n = 0
    for i, h in enumerate(todo):
        if i in best and best[i][0] >= 0.5:
            share, turn, ws = best[i]
            b = boxes[i]          # inside the slot read: a word fitted to the ink can run down a column rule
            h.update(how="crop", token=" ".join(t["text"] for t in ws)[:80], conf=round(min((t.get("conf") or 0) for t in ws), 2),
                     box=[round(max(b[0], min(t["box"][0] for t in ws)), 1), round(max(b[1], min(t["box"][1] for t in ws)), 1),
                          round(min(b[2], max(t["box"][2] for t in ws)), 1), round(min(b[3], max(t["box"][3] for t in ws)), 1)],
                     crop={"dpi": reader.dpi})
            if turn:
                h["turned"] = turn
            n += 1
    return {"cells": len(todo), "traced": n}


def _symbols(s: str) -> str:
    return "".join(ch for ch in s if unicodedata.category(ch).startswith("S"))


def grow_header_to_ink(slug: str, page: int, head: list[dict], toks: list[dict], dpi: int = 300) -> int:
    """A header cell that prints a symbol at its start or end (£, $, %, °) the word OCR did not read as a word: its box is grown to the
    glyph, the nearest ink on its line beside the box that no word holds, within a word space. Mulhall pdf 752 '£ (000 omitted)': neither
    engine read the £, so the box began at '(000'. Returns how many boxes grew."""
    todo = []
    for h in head:
        if h.get("how") != "token" or not h.get("box"):
            continue
        text, tok = h["text"].strip(), h.get("token") or ""
        lead = _symbols(text[:2]) and not any(c in tok for c in _symbols(text[:2]))
        trail = _symbols(text[-2:]) and not any(c in tok for c in _symbols(text[-2:]))
        if lead or trail:
            todo.append((h, bool(lead), bool(trail)))
    if not todo:
        return 0
    try:
        import cv2
        import numpy as np
        import pymupdf
    except ImportError:
        return 0
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    Hp, Wp = g.shape
    grown = 0
    for h, lead, trail in todo:
        b = h["box"]
        y0, y1 = int(b[1] / 1000 * Hp), int(b[3] / 1000 * Hp) + 1
        lh = max(4, y1 - y0)                        # the line's height in pixels: a word space is about half of it, a glyph about as wide
        bx0, bx1 = int(b[0] / 1000 * Wp), int(b[2] / 1000 * Wp)
        ya, yb = max(0, y0 - lh // 3), min(Hp, y1 + lh // 3)
        others = [t["box"] for t in toks if not (t["box"][0] >= b[0] - 0.5 and t["box"][2] <= b[2] + 0.5)]
        new = list(b)
        for side, want in (("left", lead), ("right", trail)):
            if not want:
                continue
            xa, xb = (max(0, bx0 - 3 * lh), bx0) if side == "left" else (bx1, min(Wp, bx1 + 3 * lh))
            if xb - xa < 3:
                continue
            roi = g[ya:yb, xa:xb]
            m = (roi < np.median(g[ya:yb, max(0, bx0 - 6 * lh):min(Wp, bx1 + 6 * lh)]) - 60).astype(np.uint8)
            n, _, stats, _ = cv2.connectedComponentsWithStats(m, 8)
            best = None
            for i in range(1, n):
                x, y, w, hh, a = (int(v) for v in stats[i, :5])
                if a < 6 or hh < 0.35 * lh or (hh >= 3 * w and hh >= 1.2 * lh) or w > 1.5 * lh:   # specks, rules, not one glyph
                    continue
                gx0, gx1 = xa + x, xa + x + w
                gap = bx0 - gx1 if side == "left" else gx0 - bx1
                if gap < 0 or gap > 0.9 * lh:
                    continue
                gb = [gx0 / Wp * 1000, (ya + y) / Hp * 1000, gx1 / Wp * 1000, (ya + y + hh) / Hp * 1000]
                if any(o[0] <= (gb[0] + gb[2]) / 2 <= o[2] and o[1] <= (gb[1] + gb[3]) / 2 <= o[3] for o in others):
                    continue                        # a word of something else
                if best is None or gap < best[0]:
                    best = (gap, gb)
            if best:
                gb = best[1]
                new = [min(new[0], gb[0]), min(new[1], gb[1]), max(new[2], gb[2]), max(new[3], gb[3])]
        new = [round(v, 1) for v in new]
        if new != b:
            h["box"], h["grown"] = new, "a symbol no word holds, from the ink beside the words"
            grown += 1
    return grown


def header_words(side_header: list[dict]) -> set:
    return {w for h in side_header for w in (fold(x) for x in h["text"].split()) if len(w) >= 2}


# ---- the second look: read the doubtful places again, in a crop at high dpi ------------------------------------------------------

LOOKED = ("no_token", "near", "differs")
_LOOK: dict = {}


def look_enabled(toks) -> bool:
    """The second look runs on words fitted to the scan (made-up words, as in the tests, have no ink to read), unless DIGA_SECOND_LOOK=0."""
    import os
    return os.environ.get("DIGA_SECOND_LOOK", "1") != "0" and words.fitted(toks)


def page_reader(slug: str, page: int, say=None) -> "words.CropReader":
    """One crop reader per page, reusing any live OCR worker across pages of the same process until close_reader()."""
    import atexit
    if _LOOK.get("key") != (slug, page):
        old = _LOOK.pop("reader", None)
        worker = None
        if old is not None:
            worker = getattr(old, "worker", None)
            old.worker = None
            old.close()
        nr = words.CropReader(slug, page, say=say)
        if worker is not None:
            nr.worker = worker
        _LOOK.update(key=(slug, page), reader=nr)
        if not _LOOK.get("hooked"):
            atexit.register(close_reader)
            _LOOK["hooked"] = True
    return _LOOK["reader"]


def close_reader():
    r = _LOOK.pop("reader", None)
    _LOOK.pop("key", None)
    if r is not None:
        r.close()


def _figs_of(toks: list[dict]) -> list[dict]:
    """Figure tokens of a crop reading (1/I/l and 0/O folded, a note stripped, digit groups joined), each with its digits `ds`."""
    return [t for t in merge_runs(words._split(toks)) if t.get("ds")]


def look_cells(cells: list[dict], st: dict, reader, pitch: float, H: float, fmt=None) -> dict:
    """Every figure cell left no_token, near or differs is read again in a crop of its slot (a little wider, white margin round it).
    The settled value read there makes the cell `traced` (how=crop). Both engines reading one other value makes it `differs` with both
    engines named, which check:pin raises. Anything read is kept in `crop`. Returns {cells, traced, other}."""
    todo = [c for c in cells if c["status"] in LOOKED and c.get("how") != "agent" and c.get("slot")]
    if not todo:
        return {"cells": 0, "traced": 0, "other": 0}
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    boxes = []
    for c in todo:
        s = c["slot"]
        boxes.append([s[0] - 0.25 * pitch, s[1] - 0.1 * pitch, s[2] + 0.25 * pitch, s[3] + 0.1 * pitch])
    reads = reader.read(boxes, white=0.6)
    taken = [c["box"] for c in cells if c.get("how") in ("token", "agent") and c["status"] in ("traced", "wider") and c not in todo]
    n_tr = n_ot = 0
    for c, got in zip(todo, reads):
        d = dg(main_fig(vals.get((c["row"], c["col"])) or ""))
        a = apart(vals.get((c["row"], c["col"])) or "")
        s = c["slot"]
        cy, half = (s[1] + s[3]) / 2, (s[3] - s[1]) / 2
        per = {}
        for en, toks in got.items():
            per[en] = [t for t in _figs_of(toks) if s[0] - 0.25 * pitch <= xc(t) <= s[2] + 0.25 * pitch and abs(yc(t) - cy) <= half
                       and not any(_inside(t, b, 0.3) for b in taken)]
            per[en] += _thousands(per[en], d)
        c["was"] = c["status"]
        c["crop"] = {"dpi": reader.dpi, **{en: " ".join(t["text"] for t in sorted(ts, key=lambda t: t["box"][0]))[:40] for en, ts in per.items()}}
        if not d:
            continue
        v = vals.get((c["row"], c["col"])) or ""
        if _ORDER["on"] and len(figures_of(v)) > 1:          # several figures: only a line of the crop that prints them all; a part is never a box
            for en, ts in per.items():
                got = line_match(v, ts, H, fmt=fmt)
                if got and got[1] == "traced":
                    t = run_token(got[0])
                    c.update(status="traced", how="crop", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(t.get("conf") or 0, 2),
                             engines=[en])
                    c.pop("unplaced", None)
                    n_tr += 1
                    break
            continue
        k = lead_key(v)
        ex = {en: [t for t in ts if fig_hit(d, a, t, k)] for en, ts in per.items()}
        hit = [(en, t) for en, ts in ex.items() for t in ts]
        if not hit and k:
            ex = {en: [t for t in ts if len(t.get("ds") or "") == len(k) + len(d) and t["ds"].endswith(d)] for en, ts in per.items()}
            hit = [(en, t) for en, ts in ex.items() for t in ts]
            if hit:
                c["mark"] = "its key read as another digit"
        if hit:
            en, t = max(hit, key=lambda p: (format_agrees(v, p[1]["text"], fmt), p[1].get("conf") or 0))
            if not format_agrees(v, t["text"], fmt):          # the digits, not the point: a weak match (Crockett '39' for '3.9')
                c.update(status="near", how="crop", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(t.get("conf") or 0, 2),
                         engines=[en], format="point")
                continue
            c.update(status="traced", how="crop", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(t.get("conf") or 0, 2),
                     engines=sorted(e for e, ts in ex.items() if ts))
            n_tr += 1
            continue
        # one other value read by both engines (each sure of it) at the cell's place: a value to check
        best = {en: max(ts, key=lambda t: (abs(yc(t) - cy) < 0.5 * half, t.get("conf") or 0)) for en, ts in per.items() if ts}
        if len(best) >= 2 and len({t["ds"] for t in best.values()}) == 1 and all((t.get("conf") or 0) >= 0.8 for t in best.values()):
            t = best.get("paddle") or next(iter(best.values()))
            if lev1(d, t["ds"]) and c["was"] != "near":
                c.update(status="near")
            elif not lev1(d, t["ds"]):
                c.update(status="differs")
                n_ot += 1
            c.update(how="crop", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(min(b.get("conf") or 0 for b in best.values()), 2),
                     engines=sorted(best))
        elif c["was"] == "no_token" and any(lev1(d, t["ds"]) for ts in per.values() for t in ts):
            en, t = next((en, t) for en, ts in per.items() for t in ts if lev1(d, t["ds"]))
            c.update(status="near", how="crop", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(t.get("conf") or 0, 2), engines=[en])
    return {"cells": len(todo), "traced": n_tr, "other": n_ot}


def _ink_blobs(g, box, hd: float, wide: bool = False):
    """The glyph-sized ink in `box` (pixels x0, y0, x1, y1 of the grey page `g`): connected components as tall as a figure (half to 1.4
    times `hd`, the figures' height in pixels), not specks, leader dots or rules. Returns [(x, y, w, h)] in page pixels, left to right.
    `wide`: a piece of a figure's height wider than one glyph (1.5 heights) is kept too, as digits printed touching ('645' one piece of
    ink, fao-crops-1952 p201 '8 645'), counted by its width (glyphs); without it such a piece is left out (the trace's looks)."""
    import cv2
    import numpy as np
    x0, y0, x1, y1 = box
    roi = g[y0:y1, x0:x1]
    if roi.size == 0:
        return []
    med = float(np.median(roi))
    strict = roi < min(170, med - 60)
    # a wide piece (wide) only at the strict threshold and as dense as print (a fifth of its box inked: '645' run together fills
    # three fifths); the loose one joins a grey or stained ground into wide pieces (Indisch p157, p191)
    ok = lambda w, h, a, loose=False: not (h < 0.5 * hd or h > 1.4 * hd or a < 0.04 * hd * hd
                                           or (w > 1.5 * hd and (not wide or loose or a < 0.2 * w * h)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(strict.astype(np.uint8), 8)
    out = [(x0 + int(stats[i, 0]), y0 + int(stats[i, 1]), int(stats[i, 2]), int(stats[i, 3])) for i in range(1, n) if ok(*(int(v) for v in stats[i, 2:5]))]
    # faint print (Indisch p322, c009): a glyph the strict threshold breaks into pieces is whole at a looser one; a loose component holding
    # strict ink and of a glyph's size replaces the pieces inside it (one joined to a rule or a neighbour is too big and is not taken)
    n2, lab, st2, _ = cv2.connectedComponentsWithStats((roi < med - 20).astype(np.uint8), 8)
    for i in range(1, n2):
        x, y, w, h, a = (int(v) for v in st2[i, :5])
        if not ok(w, h, a, True) or not strict[lab == i].any():
            continue
        X, Y = x0 + x, y0 + y
        out = [b for b in out if not (X <= b[0] and b[0] + b[2] <= X + w and Y <= b[1] and b[1] + b[3] <= Y + h)]
        out.append((X, Y, w, h))
    return sorted(set(out))


GROUP_GAP = 0.6         # glyphs of one digit group stand closer than this many figure heights (the rightmost run of fit_box)
THOUSANDS_GAP = 1.6     # the gap between two digit groups of one figure ('1 130': a thin space and a lone 1's side bearings) is at most this


def glyphs(run: list, wd: float | None = None) -> int:
    """How many digits the glyph boxes `run` hold: one each, and as many as their width holds of the page's digits (`wd`, pixels a digit
    as the traced figures' boxes give it) where digits touch ('30' as one piece of ink, fao-crops-1952 p43 '1 130'); pieces of one digit
    the scan broke, one over the other (overlapping by half the narrower's width: censo-ejidal p102 '155'), are one."""
    cols = []
    for b in sorted(run):
        if cols and min(cols[-1][1], b[0] + b[2]) - b[0] >= 0.5 * min(cols[-1][1] - cols[-1][0], b[2]):
            cols[-1][1] = max(cols[-1][1], b[0] + b[2])
        else:
            cols.append([b[0], b[0] + b[2]])
    return sum(max(1, round((x1 - x0 + 0.25 * wd) / wd)) if wd else 1 for x0, x1 in cols)


MARK = re.compile(r"[$£€¢%()\[\]/§]|[^\W\d_]")      # marks as tall as a digit: a cifrão, a currency, brackets, a slash, a letter


def glyphs_of(v) -> int:
    """How many glyphs of a figure's height a settled figure prints: its digits and its tall marks ('78.653$055': eight digits and the
    cifrão, nine; '(1 145)': six), not its points, commas, spaces, dashes or signs ('+7 727': four, Indisch p98)."""
    m = main_fig(v)
    return len(dg(m)) + len(MARK.findall(m)) + m.count("?")      # '?': a printed digit not read ('10,991,???': three glyphs)


def low(b, base: float, hm: float) -> bool:
    """Is the glyph box `b` a comma or a point between digit groups: ink of a glyph's height in some faces (old-style figures, Mulhall
    p108 '2,800,000'), whose top stands less than half a digit above the line (`base`: the run's median bottom, `hm` its glyphs'
    height); a digit's top stands two thirds of one or more above it, old-style ones too."""
    return base - b[1] < 0.45 * hm


def on_line(run: list) -> list:
    """The glyph boxes of a run that stand on the figure's line, the commas and points among them (low) left out."""
    if len(run) < 2:
        return list(run)
    base, hm = statistics.median(b[1] + b[3] for b in run), statistics.median(b[3] for b in run)
    return [b for b in run if not low(b, base, hm)]


def raised(b, base: float, hm: float, hd: float) -> bool:
    """Does the glyph box `b` (x, y, w, h) stand raised above a figure's line (`base`: the highest bottom of its digits, the baseline,
    below which round digits and old-style descenders reach; glyphs `hm` high, figures `hd`): a footnote key printed before the figure
    ('²1 794'; fao-crops-1952 p24 '3) 4 557', p25 '12) 3766': its bottom 3-5 px above the line at 300 dpi, a sixth smaller), not a
    digit of it."""
    drop = base - (b[1] + b[3])
    return drop > 0.25 * hd or (drop > 0.12 * hd and b[3] < 0.88 * hm)


def grow_left(blobs: list, run: list, n: int, hd: float, wd: float | None = None, lo: float | None = None, have: int | None = None) -> list:
    """A figure of `n` digits printed in groups set apart by thin spaces ('1 130', '12 345 678'), of which `run` (glyph boxes (x, y, w, h)
    in pixels, left to right) holds the right part: the glyphs to its left among `blobs` (_ink_blobs) taken one by one, right to left,
    while they are fewer than the digits. A glyph is taken when it stands on the run's line, the gap before it is a group's (under
    GROUP_GAP figure heights, `hd` pixels) or a thousands gap (at most THOUSANDS_GAP heights), its group stays within three digits and
    the glyphs do not become more than the digits. Nothing more is taken once the run is as wide as `n` of the page's digits (`wd`,
    pixels a digit: digits touching each other are one piece of ink), left of `lo` (the cell's column), or from a raised glyph on (a
    footnote key printed before the figure: it and what stands left of it are not the figure). `have`: the digits the run holds when
    known otherwise (else glyphs(run)). Returns the run, grown or as it was."""
    have = glyphs(run, wd) if have is None else have
    if not run or have >= n:
        return list(run)
    top, bot = min(b[1] for b in run), max(b[1] + b[3] for b in run)
    base, hm = min(b[1] + b[3] for b in run), statistics.median(b[3] for b in run)
    x0 = min(b[0] for b in run)
    left = sorted((b for b in blobs if b[0] + b[2] <= x0 + 1 and b not in run and (lo is None or b[0] >= lo)
                   and min(b[1] + b[3], bot) - max(b[1], top) >= 0.5 * b[3]), key=lambda b: -(b[0] + b[2]))
    mid = statistics.median(b[1] + b[3] for b in run)
    out, grp = list(run), None          # grp: the digits of the group being taken (None: still the run's own group)
    for b in left:
        if low(b, mid, hm):
            continue                    # a comma or a point between the groups (on_line): not a digit, not the figure's end
        if have >= n or (wd and max(x[0] + x[2] for x in out) - out[0][0] >= 0.9 * n * wd) or raised(b, base, hm, hd):
            break
        gap = out[0][0] - (b[0] + b[2])
        if gap > THOUSANDS_GAP * hd:
            break
        k = glyphs([b], wd)
        if gap > GROUP_GAP * hd:
            grp = k
        elif grp is not None:
            grp += k
        if (grp or 0) > 3 or have + k > n:
            break
        out.insert(0, b)
        have += k
    return out


def widen_short(cells: list[dict], st: dict, g, fitted: bool = True) -> collections.Counter:
    """A traced figure of four or more digits whose word box holds fewer glyphs than its digits: the box one engine gave '1 130' kept
    over '130' when the engines' words were united (fao-crops-1952 p43: Paddle's box, Rapid's held all four). Its groups to the left on
    the ink, up to the cell boxed before it on its row (else half a column beyond its slot), complete the digits (grow_left): the box
    takes them in (`grown`). When they do not, and figure ink stands next to the box that it leaves out (a group to its left, a digit cut
    at its right: iia p303 '2.01|3'), the cell says it (`short`: a placement fault, `pin --faults`), never passes as boxed whole. Glyphs
    counted short with no ink beside the box (old-style figures, digits run together) are not a fault. A hand box is applied over the
    trace, never changed here. Returns {grown, short}."""
    out = collections.Counter()
    if g is None:
        return out
    Hp, Wp = g.shape
    figs = [c for c in cells if c.get("how") in ("token", "crop") and c.get("status") in ("traced", "near", "wider") and c.get("box")
            and dg(c.get("token") or "")]
    if len(figs) < 5:
        return out
    hd = statistics.median(c["box"][3] - c["box"][1] for c in figs) / 1000 * Hp / (1.0 if fitted else LINE_PER_INK)
    wd = statistics.median((c["box"][2] - c["box"][0]) / len(dg(c["token"])) for c in figs) / 1000 * Wp
    boxes = collections.defaultdict(list)                    # what else is boxed on each row: the reach of a figure's own ink
    for c in cells:
        if c.get("box") and c.get("how") in ("token", "crop", "agent", "reading"):
            boxes[c["row"]].append(c)
    for c in cells:
        c.pop("grown", None)
        c.pop("short", None)
        if c.get("how") not in ("token", "crop") or c.get("status") != "traced" or not c.get("box") or "apart" in c:
            continue
        v = (st["rows"].get(c["row"]) or {}).get(c["col"]) or ""
        d, n = dg(main_fig(v)), glyphs_of(v)
        if len(d) < 4 or dg(c.get("token") or "") != d:
            continue
        b = c["box"]
        bx0, bx1 = b[0] / 1000 * Wp, b[2] / 1000 * Wp
        if bx1 - bx0 >= 0.9 * n * wd:
            continue
        sl = c.get("slot") or b
        half = 0.5 * (sl[2] - sl[0])
        lo = max([o["box"][2] for o in boxes[c["row"]] if o is not c and o["box"][2] <= b[0] + 0.5] or [min(sl[0], b[0]) - half]) / 1000 * Wp
        hi = min([o["box"][0] for o in boxes[c["row"]] if o is not c and o["box"][0] >= b[2] - 0.5] or [max(sl[2], b[2]) + half]) / 1000 * Wp
        lo, hi = max(lo, bx0 - (n + 2) * wd), min(hi, bx1 + THOUSANDS_GAP * hd)
        region = (max(0, int(lo)), max(0, int(b[1] / 1000 * Hp - 0.5 * hd)), min(Wp, int(hi) + 1), min(Hp, int(b[3] / 1000 * Hp + 0.5 * hd) + 1))
        bl = _ink_blobs(g, region, hd)
        run = on_line([x for x in bl if bx0 - 2 <= x[0] + x[2] / 2 <= bx1 + 2])
        if not run and fitted:
            # its ink one piece too wide for a glyph ('830' run together, fao-crops-1952 p82 '1 830'): the word's box, fitted to that ink,
            # stands for its glyphs, counted by its width
            run = [(int(bx0), int(b[1] / 1000 * Hp), max(1, int(bx1 - bx0)), max(1, int((b[3] - b[1]) / 1000 * Hp)))]
        # the digits in the box: its glyphs, or as many as its width holds where ink too wide for one glyph was left out ('1000' with its
        # three 0s touching, fao-crops-1952 p25)
        have = max(glyphs(run, wd), round((bx1 - bx0 + 0.25 * wd) / wd)) if run else 0
        if not run or have >= n:
            continue                # its glyphs are all in the box (or none of a figure's size is: nothing to go by)
        grown = grow_left(bl, run, n, hd, wd, lo, have)
        got = have + glyphs(grown[:len(grown) - len(run)], wd)
        if got == n:
            nx0 = round(min(x[0] for x in grown) / Wp * 1000, 1)
            c["box"] = [min(b[0], nx0), round(min(b[1], min(x[1] for x in grown) / Hp * 1000), 1), b[2],
                        round(max(b[3], max(x[1] + x[3] for x in grown) / Hp * 1000), 1)]
            c["grown"] = got - have
            out["grown"] += 1
            continue
        top, bot = min(x[1] for x in run), max(x[1] + x[3] for x in run)
        base, hm = min(x[1] + x[3] for x in run), statistics.median(x[3] for x in run)
        line = [x for x in bl if x not in run and min(x[1] + x[3], bot) - max(x[1], top) >= 0.5 * x[3] and not raised(x, base, hm, hd)
                and not low(x, statistics.median(y[1] + y[3] for y in run), hm)]
        beside = [x for x in line if (x[0] + x[2] / 2 < bx0 and bx0 - (x[0] + x[2]) <= THOUSANDS_GAP * hd)
                  or (x[0] + x[2] / 2 > bx1 and x[0] - bx1 <= GROUP_GAP * hd)]
        if beside:
            c["short"] = f"{have} of the {n} glyphs of '{main_fig(v)}'"
            out["short"] += 1
    return out


FIT_STATUSES = ("no_token", "ocr_noise")      # figure cells with no box of their own: a grid guess, or a word that cannot be the figure (c009)


def approx_why(c: dict) -> str | None:
    if c.get("how") != "grid" or c.get("status") not in ("no_token", "text"):
        return None
    if c.get("unplaced"):
        return f"no word on its own line reads it ({c['unplaced']})"
    why = (c.get("fit") or {}).get("none")
    if not why:
        return "no word read there spells it, and its ink was not looked at"
    m = re.fullmatch(r"(\d+) glyphs for (\d+) digits", why)
    if m:
        return (f"the ink where the grid puts it is {m[1]} glyph{'s' if m[1] != '1' else ''} for its {m[2]} digit{'s' if m[2] != '1' else ''}: "
                f"not plainly this figure alone")
    if why.startswith("width "):
        return f"the ink where the grid puts it is not as wide as its digits ({why})"
    return {"no ink": "no print of a figure's size where the grid puts it (its line or column may stand elsewhere)",
            "no place": "no traced cell in its row and column to place it by",
            "placed by its grid slot only": "nothing traced in its row and column to place it by: the ink there may be another line's",
            }.get(why, f"the ink where the grid puts it is not plainly a figure ({why})")


def cell_band(cells: list[dict], c: dict, pitch: float) -> tuple[list[float] | None, str]:
    """Where a figure cell's print should be, from the print itself: the height of the words traced in its row and the x-range of the
    words traced in its column (a little wider), else its own grid slot. Returns (box in permille, "row-col" | "slot") or (None, "")."""
    ok = [x for x in cells if x is not c and x.get("how") in ("token", "crop", "agent") and x.get("box")
          and x.get("status") in ("traced", "near", "wider", "dash")]
    r = [x["box"] for x in ok if x["row"] == c["row"]]
    k = [x["box"] for x in ok if x["col"] == c["col"] and x.get("status") != "dash"]
    if r and k:
        y0, y1 = statistics.median(b[1] for b in r), statistics.median(b[3] for b in r)
        return [min(b[0] for b in k) - 0.15 * pitch, y0, max(b[2] for b in k) + 0.15 * pitch, y1], "row-col"
    s = c.get("slot") or (c.get("box") if c.get("how") == "grid" else None)
    return (list(s), "slot") if s else (None, "")


def look_short(cells: list[dict], st: dict, reader, pitch: float, statuses: tuple = ("no_token",), fresh: bool = False) -> dict:
    """The tighter look at a figure no engine read, even in the crop (French pdf 227 r037 cs_val '1': a lone thin '1' is what both
    engines miss most), and (c009, Indisch p322: '3' under a word read down five rows) at a figure whose only word is OCR noise. Where
    its print should be (`cell_band`: its row's height and its column's x-range from the words traced there, else its grid slot) is
    searched for glyph-sized ink near the row's middle; the ink found must be plausible for the settled value (about one glyph per digit,
    as wide as that many digits of the page's traced figures), is cut out, upscaled, binarised and read again by both engines, and a '1'
    (or '11') is also known by its shape, one upright stroke per digit. Read as the settled value: `traced` (how=crop, `tight`). Ink of
    a figure's size that still reads as nothing: status `ink`, boxed on that ink (how=ink), the print to look at, likely the settled value
    but not read. Each cell looked at keeps `fit`: where it looked (`from`), glyphs, digits, width against the expected, or `none` (why no
    box). Returns {cells, traced, stroke, ink, vlm, none}."""
    zero = {"cells": 0, "traced": 0, "stroke": 0, "ink": 0, "vlm": 0, "glyphs": 0, "none": 0}
    try:
        import cv2
        import numpy as np  # noqa: F401
    except ImportError:
        return zero
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    todo = [c for c in cells if c["status"] in statuses and c.get("how") != "agent" and (c["status"] != "no_token" or c.get("how") == "grid")
            and not (fresh and c.get("fit"))
            and 1 <= len(dg(main_fig(vals.get((c["row"], c["col"])) or ""))) <= 8       # short ones above all; longer ones get the ink box too
            and (not _ORDER["on"] or len(figures_of(vals.get((c["row"], c["col"])) or "")) == 1)]      # several figures: no ink run is all of them (pin_order)
    if not todo or not hasattr(reader, "gray") or not hasattr(reader, "read_images"):     # a reader that cannot show the page
        return zero
    g = reader.gray()
    if g is None:
        return zero
    Hp, Wp = g.shape
    # the figures' height on this page, in pixels at the reader's dpi, from the figures the words traced; a digit's width likewise
    tr = [c for c in cells if c["status"] == "traced" and c.get("how") in ("token", "crop") and c.get("box") and dg(c.get("token") or "")]
    if not tr:
        return {**zero, "cells": len(todo), "none": len(todo)}
    hd = statistics.median(c["box"][3] - c["box"][1] for c in tr) / 1000 * Hp
    dw = statistics.median((c["box"][2] - c["box"][0]) / len(dg(c["token"])) for c in tr if len(dg(c["token"])) >= 2) \
        if any(len(dg(c["token"])) >= 2 for c in tr) else None
    dw = dw / 1000 * Wp if dw else None
    taken = [c["box"] for c in cells if c.get("how") in BOXED and c.get("box") and c["status"] not in ("ocr_noise",)]
    found, imgs = [], []
    n_none = 0
    for c in todo:
        band, src = cell_band(cells, c, pitch)
        nd = len(dg(main_fig(vals.get((c["row"], c["col"])) or "")))
        nk = len(lead_key(vals.get((c["row"], c["col"])) or ""))
        if band is None:
            c["fit"] = {"none": "no place"}
            n_none += 1
            continue
        cy = (band[1] + band[3]) / 2 / 1000 * Hp
        box = (max(0, int((band[0] - 0.1 * pitch) / 1000 * Wp)), max(0, int(cy - 0.9 * hd)),
               min(Wp, int((band[2] + 0.1 * pitch) / 1000 * Wp)), min(Hp, int(cy + 0.9 * hd)))
        bl = [b for b in _ink_blobs(g, box, hd)
              if abs(b[1] + b[3] / 2 - cy) < 0.6 * hd
              and not any(t[0] <= (b[0] + b[2] / 2) / Wp * 1000 <= t[2] and t[1] <= (b[1] + b[3] / 2) / Hp * 1000 <= t[3]
                          for t in taken if t is not c.get("box"))]
        # the figure is the rightmost run of glyphs close together (figures stand right-aligned; leaders and rules are gone)
        run = []
        for b in reversed(bl):
            if run and run[0][0] - (b[0] + b[2]) > 0.6 * hd:
                break
            run.insert(0, b)
        if not run:
            c["fit"] = {"from": src, "none": "no ink"}
            n_none += 1
            continue
        if len(run) > nd + nk + 2 or len(run) < max(1, nd - 2):     # glyphs about one per digit (two touching digits are one blob)
            c["fit"] = {"from": src, "none": f"{len(run)} glyphs for {nd} digits"}
            n_none += 1
            continue
        ux0, uy0 = min(b[0] for b in run), min(b[1] for b in run)
        ux1, uy1 = max(b[0] + b[2] for b in run), max(b[1] + b[3] for b in run)
        wr = round((ux1 - ux0) / ((nd + (nk if len(run) > nd else 0)) * dw), 2) if dw else None
        ones = set(dg(main_fig(vals.get((c["row"], c["col"])) or ""))) == {"1"}
        if wr is not None and (wr > 1.7 or (wr < 0.45 and not ones)):    # far too wide or narrow for that many digits
            c["fit"] = {"from": src, "none": f"width {wr} of {nd} digits"}
            n_none += 1
            continue
        c["fit"] = {"from": src, "glyphs": len(run), "digits": nd, "width": wr}
        pad = int(0.5 * hd)
        im = g[max(0, uy0 - pad):uy1 + pad, max(0, ux0 - pad):ux1 + pad]
        k = max(1.0, 64.0 / max(1, im.shape[0]))
        im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        _, im = cv2.threshold(im, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        im = cv2.copyMakeBorder(im, 24, 24, 48, 48, cv2.BORDER_CONSTANT, value=255)
        found.append((c, run, [round(ux0 / Wp * 1000, 1), round(uy0 / Hp * 1000, 1), round(ux1 / Wp * 1000, 1), round(uy1 / Hp * 1000, 1)]))
        taken.append(found[-1][2])          # one figure's ink is never a second cell's
        imgs.append(im)
    reads = reader.read_images(imgs) if imgs else []
    n_tr = n_st = n_ink = n_vlm = n_gl = 0
    shapes = None
    for (c, run, ub), got in zip(found, reads):
        d = dg(main_fig(vals.get((c["row"], c["col"])) or ""))
        k = lead_key(vals.get((c["row"], c["col"])) or "")
        c["was"] = c.get("was") or c["status"]
        # the crop holds the figure alone, so a letter that looks like a digit is that digit ('I', 'l', '|' for 1; 'O' for 0)
        hit = sorted(en for en, t in got.items() if dg(re.sub(r"[Il|!\]]", "1", re.sub(r"[Oo]", "0", t))) in {d, k + d})
        stroke = set(d) == {"1"} and len(run) == len(d) and all(h >= 2.2 * w for _, _, w, h in run)
        c["crop"] = {**(c.get("crop") or {}), "tight": {en: t[:20] for en, t in got.items()}}
        if not hit and not stroke:          # the page's own digits: each glyph known by the nearest of the figures traced on this page
            if shapes is None:
                shapes = digit_shapes(g, cells, hd)
            txt, sc = read_by_shape(g, run, shapes)
            c["crop"]["tight"]["glyphs"] = txt or ""
            c["fit"]["glyph_score"] = sc
            if txt in {d, k + d}:
                hit = ["glyphs"]
        if not hit and not stroke:          # the last try: the vision model on the same close-up (never told the settled value)
            got_v = _vlm_figure(g, run, hd)
            if got_v is not None:
                c["crop"]["tight"]["vlm"] = got_v[:20]
                if dg(got_v) in {d, k + d}:
                    hit = ["vlm"]
        if stroke and not hit and any(_rule_piece(g, b, hd) for b in run):
            stroke = False          # a piece of a column rule, not a '1' (Indisch p99: a broken rule beside '59 604')
            c["fit"]["rule"] = True
        if not hit and not stroke:
            # boxed on ink unread only when it is surely a figure where it should be: placed by its row and column (a grid slot can sit
            # on prose), about one glyph a digit, and every glyph like some digit of the page (an 'A', a '£' or two rows of figures not)
            if shapes is None:
                shapes = digit_shapes(g, cells, hd)
            like = digit_like(g, run, shapes)
            c["fit"]["digit_like"] = like
            why = ("placed by its grid slot only" if c["fit"].get("from") != "row-col" else
                   f"{len(run)} glyphs for {len(d)} digits" if abs(len(run) - len(d) - (len(k) if len(run) > len(d) else 0)) > 1 else
                   f"glyphs unlike digits ({like})" if like is None or like < 0.45 else None)
            if why:
                c["fit"]["none"] = why
                n_none += 1
                continue
        if c["status"] == "ocr_noise":      # the noise word stays on record; the cell now has a box of its own
            c["noise_token"] = {"text": c.get("token"), "box": c.get("box"), "noise": c.get("noise")}
            c.pop("noisy", None)
            c.pop("noise", None)
        c.pop("unplaced", None)
        if hit or stroke:
            c.update(status="traced", how="crop", box=ub, token=d, conf=None, engines=hit or ["shape"], tight=True)
            n_tr += bool(hit)
            n_st += not hit
            n_vlm += hit == ["vlm"]
            n_gl += hit == ["glyphs"]
        else:
            c.update(status="ink", how="ink", box=ub, token=None, conf=None, engines=[])
            n_ink += 1
    return {"cells": len(todo), "traced": n_tr, "stroke": n_st, "ink": n_ink, "vlm": n_vlm, "glyphs": n_gl, "none": n_none}


GLYPH_WH = (20, 28)          # a digit's glyph scaled to this (w, h) to compare it with the page's own digits


def _glyph(g, b):
    """One glyph (x, y, w, h in page pixels of the grey page `g`) binarised and scaled to GLYPH_WH, as floats centred on 0."""
    import cv2
    import numpy as np
    x, y, w, h = b
    im = g[y:y + h, x:x + w]
    if im.size == 0:
        return None
    _, im = cv2.threshold(im, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    v = cv2.resize(im, GLYPH_WH, interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    v -= v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n else None


def digit_shapes(g, cells: list[dict], hd: float, per: int = 25) -> dict:
    """The page's own digits: from figures the words traced (token or crop, status traced), each cut into its glyphs; where the glyphs
    are as many as the digits, glyph i is digit i. {digit: [glyph vectors]} (at most `per` each). One font a page, so an unread figure's
    glyphs can be known by the nearest of these (c009, Indisch p322: a lone '3' both engines read as '13' and '-B' in the close-up)."""
    Hp, Wp = g.shape
    out: dict = {}
    for c in cells:
        if c.get("status") != "traced" or c.get("how") not in ("token", "crop") or not c.get("box"):
            continue
        d = dg(c.get("token") or "")
        if not d or any(len(out.get(x, ())) < per for x in d) is False:
            continue
        b = c["box"]
        box = (max(0, int(b[0] / 1000 * Wp) - 2), max(0, int(b[1] / 1000 * Hp) - 2), min(Wp, int(b[2] / 1000 * Wp) + 3), min(Hp, int(b[3] / 1000 * Hp) + 3))
        bl = _ink_blobs(g, box, hd)
        if len(bl) != len(d):
            continue
        for ch, gb in zip(d, bl):
            if len(out.setdefault(ch, [])) < per:
                v = _glyph(g, gb)
                if v is not None:
                    out[ch].append(v)
    return out


def digit_samples(slug: str, page: int, per: int = 4) -> dict:
    """The page's own digits, well printed, for a reader to compare a hard one with (R84): {char: [{box, ref, row, col, value}]}, at most
    `per` a character, from every table part of the page. A sample is one glyph of a figure that is sure: its word was traced on the
    page, the cell is not held (no `?`) and carries no open doubt, and its ink cuts into exactly as many glyphs as the figure has
    characters as tall as a digit (its digits and, where the book declares them, its part marks such as the cifrão), so glyph i is
    character i. Boxes are in permille of the page, a little wider than the glyph. Samples are spread over the page (one a figure
    before a second from the same figure). Empty where the page cannot be rendered or no figure qualifies."""
    import statistics
    from . import lines as _lines
    from .element import all_elements
    g = _lines.gray(slug, page)
    if g is None:
        return {}
    Hp, Wp = g.shape
    fmt = numfmt.of(slug)
    marks = {m for m, _ in fmt.parts if m}
    pool: dict = {}
    for el in all_elements(slug):
        if el.ref.page != page:
            continue
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st.get("retired") or st.get("kind") != "table":
            continue
        side = load(el, st)
        cells = (side or {}).get("cells") or []
        # traced: its word reads the figure (found by dig-a, or boxed by hand on the word and the figure settled)
        tr = [c for c in cells if c.get("status") == "traced" and c.get("box") and dg(str(st["rows"].get(c["row"], {}).get(c["col"]) or ""))]
        if not tr:
            continue
        hd = statistics.median(c["box"][3] - c["box"][1] for c in tr) / 1000 * Hp
        doubted = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i["open"]}
        for c in tr:
            v = main_fig(str(st["rows"].get(c["row"], {}).get(c["col"]) or "")).strip()
            if not v or "?" in v or (c["row"], c["col"]) in doubted or (c["row"], None) in doubted or not isfig(v, fmt):
                continue
            seq = [ch for ch in v if ch.isdigit() or ch in marks]
            b = c["box"]
            box = (max(0, int(b[0] / 1000 * Wp) - 2), max(0, int(b[1] / 1000 * Hp) - 2), min(Wp, int(b[2] / 1000 * Wp) + 3), min(Hp, int(b[3] / 1000 * Hp) + 3))
            bl = _ink_blobs(g, box, hd)
            if len(bl) != len(seq) or len(seq) < 2:
                continue
            for k, (ch, (x, y, w, h)) in enumerate(zip(seq, bl)):
                pad = max(2, int(0.12 * hd))
                gb = [round(max(0, x - pad) / Wp * 1000, 2), round(max(0, y - pad) / Hp * 1000, 2),
                      round(min(Wp, x + w + pad) / Wp * 1000, 2), round(min(Hp, y + h + pad) / Hp * 1000, 2)]
                pool.setdefault(ch, []).append({"box": gb, "ref": str(el.ref), "row": c["row"], "col": c["col"], "value": v, "at": k})
    out: dict = {}
    for ch, ss in pool.items():
        seen, pick, rest = set(), [], []
        for s in ss:                      # one a figure first, down the page, so the samples are not all one figure's
            key = (s["ref"], s["row"], s["col"])
            (rest if key in seen else pick).append(s)
            seen.add(key)
        step = max(1, len(pick) // per)
        out[ch] = (pick[::step] + rest)[:per]
    return out


def digit_like(g, run, shapes: dict) -> float | None:
    """How much the least digit-like glyph of a run looks like some digit of the page (best mean of 3 correlations), or None."""
    import numpy as np
    out = None
    for b in run:
        v = _glyph(g, b)
        sc = [float(np.mean(sorted((float(v @ t) for t in ts), reverse=True)[:3])) for ts in shapes.values() if len(ts) >= 2] if v is not None else []
        if not sc:
            return None
        out = max(sc) if out is None else min(out, max(sc))
    return round(out, 2) if out is not None else None


def _rule_piece(g, b, hd: float) -> bool:
    """A stroke (x, y, w, h in page pixels) with ink right above and right below it in the same x-range: a piece of a printed rule."""
    import numpy as np
    x, y, w, h = b
    r = max(2, int(0.4 * hd))
    up, dn = g[max(0, y - r):y, x:x + w], g[y + h:y + h + r, x:x + w]
    if up.size == 0 or dn.size == 0:
        return False
    thr = float(np.median(g[max(0, y - 2 * r):y + h + 2 * r, max(0, x - 3 * w):x + 4 * w])) - 40
    return bool((up < thr).any(axis=1).mean() > 0.5 and (dn < thr).any(axis=1).mean() > 0.5)


def read_by_shape(g, run, shapes: dict, need: float = 0.75, margin: float = 0.08) -> tuple[str | None, float]:
    """The digits of a run of glyphs known by the page's own digits (`digit_shapes`): each glyph the digit whose shapes it matches best
    (mean of its 3 best correlations), only when that is at least `need` and ahead of the next digit by `margin`. (text, weakest score) or
    (None, score) when a glyph is not sure."""
    import numpy as np
    txt, worst = "", 1.0
    for b in run:
        v = _glyph(g, b)
        if v is None:
            return None, 0.0
        sc = sorted(((float(np.mean(sorted((float(v @ t) for t in ts), reverse=True)[:3])), ch) for ch, ts in shapes.items() if len(ts) >= 2),
                    reverse=True)
        if not sc:
            return None, 0.0
        best = sc[0][0]
        worst = min(worst, best)
        if best < need or (len(sc) > 1 and best - sc[1][0] < margin):
            return None, round(worst, 2)
        txt += sc[0][1]
    return txt, round(worst, 2)


class _RapidOnly(words.CropReader):
    """A crop reader with RapidOCR (CPU) alone: catching up stored pins over whole books without a Paddle start on every page."""

    def __init__(self, slug: str, page: int, dpi: int = 300):
        super().__init__(slug, page, dpi=dpi)
        self.failed["paddle"] = "not asked (rapid only)"


FIT_CODE = 4    # the pin code fit_stored brings code-3 sidecars up to (c009); code 5 (keep_order) is caught up by order_stored
FIT_REV = 2     # 2: a box on unread ink only by row and column, glyphs = digits ± 1, every glyph digit-like; a '1' by its shape not a rule piece


def rejudge(side: dict, st: dict, slug: str, page: int) -> int:
    """Stored fits made under an older FIT_REV judged again by today's rule, no OCR: a box on unread ink (or a '1' known only by its
    shape) that the rule refuses goes back to no box of its own (the noise word put back; a figure with no word gets its row-and-column
    place as its slot). Returns how many went back."""
    g = _page_gray(slug, page, 300)
    cells = side["cells"]
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    tr = [c for c in cells if c["status"] == "traced" and c.get("how") in ("token", "crop") and c.get("box") and dg(c.get("token") or "") and not c.get("fit")]
    n = 0
    if g is not None and tr:
        Hp, Wp = g.shape
        hd = statistics.median(c["box"][3] - c["box"][1] for c in tr) / 1000 * Hp
        shapes = None
        for c in cells:
            f = c.get("fit")
            if not f or "none" in f or not ((c["status"] == "ink") or (c["status"] == "traced" and c.get("engines") == ["shape"])):
                continue
            b = c["box"]
            px = (max(0, int(b[0] / 1000 * Wp) - 2), max(0, int(b[1] / 1000 * Hp) - 2), min(Wp, int(b[2] / 1000 * Wp) + 3), min(Hp, int(b[3] / 1000 * Hp) + 3))
            run = _ink_blobs(g, px, hd)
            d = dg(main_fig(vals.get((c["row"], c["col"])) or ""))
            if c["status"] == "traced":
                why = "a piece of a rule" if run and any(_rule_piece(g, x, hd) for x in run) else None
            else:
                if shapes is None:
                    shapes = digit_shapes(g, cells, hd)
                like = digit_like(g, run, shapes) if run else None
                f["digit_like"] = like
                why = ("placed by its grid slot only" if f.get("from") != "row-col" else
                       f"{f.get('glyphs')} glyphs for {len(d)} digits" if abs((f.get("glyphs") or 0) - len(d)) > 1 else
                       f"glyphs unlike digits ({like})" if like is None or like < 0.45 else None)
            if not why:
                continue
            f["none"] = why
            nt = c.pop("noise_token", None)
            if nt:
                c.update(status="ocr_noise", how="token", token=nt["text"], box=nt["box"], noise=nt["noise"], noisy=c.get("was") or "differs")
            else:
                band, _ = cell_band(cells, c, side.get("pitch") or 10)
                c.update(status="no_token", how="grid", token=None, box=[round(v, 1) for v in band] if band else c["box"])
            c.pop("tight", None)
            c.update(engines=[], conf=None)
            n += 1
    lk = side.setdefault("look", {}).setdefault("fit", {})
    lk.update(rev=FIT_REV, rejudged=lib.now(), back=n)
    keep = {k: v for k, v in (side.get("counts") or {}).items() if k in ("unclaimed_lines", "split")}
    side["counts"] = {**counts(side), **keep}
    return n


def fit_stored(slug: str | None = None, element: str | None = None, page: int | None = None, write: bool = False, paddle: bool = False,
               say=None) -> dict:
    """Catch-up for PIN_CODE 4 without a re-pin (c009): over the stored sidecars made by code 3, every figure with no box of its own
    (no word, or only OCR noise) gets the tight look (`look_short`): boxed on its ink where its row and column are, read in a close-up
    (RapidOCR alone unless `paddle`; the vision model only when DIGA_PIN_VLM is not 0 and a model is set). Every other cell is left as
    it is. `write`: the sidecar is written back with code 4 (a re-read just before, so a pin made meanwhile is not overwritten); a
    sidecar made by older code than 3, or stale, is left for `dig-a repin`. Returns {book: Counter}."""
    from .element import all_elements
    out = collections.defaultdict(collections.Counter)
    for d in sorted(lib.home().glob(f"sources/{slug or '*'}")):
        for el in all_elements(d.name, pages=[page] if page else None):
            if element and el.ref.element != element:
                continue
            p = sidecar_path(el)
            side = lib.read_json(p) if p.exists() else None
            if side and side.get("cells") and side.get("code", 1) >= FIT_CODE and (side.get("look") or {}).get("fit") \
                    and side["look"]["fit"].get("rev", 1) < FIT_REV:
                st = el.state()
                if side.get("version") == st["version"] and side.get("fp") == fingerprint(st):
                    n = rejudge(side, with_keys(el, st), el.ref.slug, el.ref.page)
                    out[d.name]["rejudged"] += 1
                    out[d.name]["unboxed again"] += n
                    if write:
                        now = lib.read_json(p) or {}
                        if now.get("at") == side.get("at"):
                            words._write_compact(p, side)
                            out[d.name]["written"] += 1
                continue
            if not side or side.get("code", 1) >= FIT_CODE:
                continue
            if (not side.get("cells") or "pitch" not in side or side.get("kind") == "text") and side.get("code", 1) == FIT_CODE - 1:
                # a text element's lines (heads, notes): nothing here changed for them; current as they are
                if write and side.get("fp") == fingerprint(el.state()):
                    words._write_compact(p, {**side, "code": FIT_CODE})
                    out[d.name]["text pins"] += 1
                continue
            if not side.get("cells") or "pitch" not in side:
                continue
            st = el.state()
            if side.get("version") != st["version"] or side.get("fp") != fingerprint(st):
                out[d.name]["stale"] += 1
                continue
            if side.get("code", 1) < FIT_CODE - 1:
                out[d.name]["older code"] += 1
                continue
            renoise(side, st)
            kst = with_keys(el, st)
            hand = agent_boxes(el, st)
            cells = side["cells"]
            todo = [c for c in cells if c.get("status") in FIT_STATUSES and (c["row"], c["col"]) not in hand]
            out[d.name]["figures"] += sum(1 for c in cells if c.get("status") not in ("text", "dash", "blank"))
            out[d.name]["before"] += len(todo)
            if todo:
                for c in cells:     # look_short looks only at these; the hand-boxed ones keep what they have
                    c["_skip"] = (c["row"], c["col"]) in hand
                    if c["_skip"]:
                        c["_st"], c["status"] = c["status"], "_hand"
                reader = words.CropReader(el.ref.slug, el.ref.page, dpi=300) if paddle else _RapidOnly(el.ref.slug, el.ref.page)
                try:
                    r = look_short(cells, kst, reader, side["pitch"], FIT_STATUSES)
                finally:
                    reader.close()
                for c in cells:
                    if c.pop("_skip", False):
                        c["status"] = c.pop("_st")
                for k in ("traced", "stroke", "ink", "glyphs", "none"):
                    out[d.name][k] += r.get(k, 0)
                lk = side.setdefault("look", {})
                lk["fit"] = {"at": lib.now(), "code": FIT_CODE, "rev": FIT_REV, **{k: r.get(k, 0) for k in ("cells", "traced", "stroke", "ink", "vlm", "glyphs", "none")},
                             "engines": ["paddle", "rapid"] if paddle else ["rapid"]}
            out[d.name]["after"] += sum(1 for c in cells if c.get("status") in FIT_STATUSES and (c["row"], c["col"]) not in hand)
            side["code"] = FIT_CODE
            keep = {k: v for k, v in (side.get("counts") or {}).items() if k in ("unclaimed_lines", "split")}
            side["counts"] = {**counts(side), **keep}
            out[d.name]["sidecars"] += 1
            if write:
                now = lib.read_json(p) or {}
                if now.get("at") == side.get("at") and now.get("code", 1) < FIT_CODE:
                    words._write_compact(p, side)
                    out[d.name]["written"] += 1
            if say and todo:
                say(f"  {el.ref}: {len(todo)} figures without a box of their own, {sum(1 for c in cells if c.get('status') in FIT_STATUSES and (c['row'], c['col']) not in hand)} left")
    return out


WIDEN_FROM = 4      # the oldest pin code widen_stored brings up to WIDEN_CODE (6) without a re-pin; older ones are left for `dig-a repin`


def column_slots(side: dict, st: dict) -> dict[str, tuple[float, float]]:
    """The x-range (permille) of each value column as the trace windowed it: half way to the neighbouring columns' centres (side "colx",
    in the order of the state's columns after the label). Empty when the stored pin does not say."""
    cols, cx = [c["id"] for c in (st.get("columns") or [])[1:]], side.get("colx") or []
    if len(cols) != len(cx) or not cx:
        return {}
    out = {}
    for i, cid in enumerate(cols):
        left = (cx[i] + cx[i - 1]) / 2 if i else cx[i] - ((cx[1] - cx[0]) / 2 if len(cx) > 1 else 20.0)
        right = (cx[i] + cx[i + 1]) / 2 if i < len(cx) - 1 else cx[i] + ((cx[i] - cx[i - 1]) / 2 if len(cx) > 1 else 20.0)
        out[cid] = (left, right)
    return out


def widen_side(el: Element, st: dict, side: dict, g=None) -> collections.Counter:
    """widen_short over a stored sidecar, in place: the cells a hand boxed are left as they are (the hand box wins anyway), the others get
    their column's x-range from the stored column centres. Returns {grown, short}."""
    hand = agent_boxes(el, st)
    slots = column_slots(side, st)
    cells = [c for c in side["cells"] if (c["row"], c["col"]) not in hand]
    for c in cells:
        if c["col"] in slots and c.get("box"):
            c["slot"] = [slots[c["col"]][0], c["box"][1], slots[c["col"]][1], c["box"][3]]
    need = any(c.get("how") in ("token", "crop") and c.get("status") == "traced" and len(dg(c.get("token") or "")) >= 4 for c in cells)
    if need and g is None:
        g = _page_gray(el.ref.slug, el.ref.page)
    try:
        return widen_short(cells, with_keys(el, st), g if need else None, words.fitted(words.tokens(el.ref.slug, el.ref.page) or []))
    finally:
        for c in cells:
            c.pop("slot", None)


def widen_stored(slug: str | None = None, element: str | None = None, page: int | None = None, write: bool = False, say=None) -> dict:
    """Catch-up for PIN_CODE 6 without a re-pin: over the stored sidecars of code 4 or 5 that are current, a traced figure of four or more
    digits whose word's box holds fewer glyphs than its digits is widened to its digit groups on the ink, or said `short` (widen_short).
    Nothing else moves. `write`: the sidecar is written back with code 6 (re-read just before, so a pin made meanwhile is not
    overwritten). Returns {book: Counter}."""
    from .element import all_elements
    out = collections.defaultdict(collections.Counter)
    for d in sorted(lib.home().glob(f"sources/{slug or '*'}")):
        for el in all_elements(d.name, pages=[page] if page else None):
            if element and el.ref.element != element:
                continue
            p = sidecar_path(el)
            side = lib.read_json(p) if p.exists() else None
            if not side or side.get("code", 1) >= WIDEN_CODE:
                continue
            if side.get("code", 1) < WIDEN_FROM:
                out[d.name]["older code"] += 1
                continue
            st = el.state()
            if side.get("version") != st["version"] or side.get("fp") != fingerprint(st):
                out[d.name]["stale"] += 1
                continue
            r = widen_side(el, st, side) if side.get("cells") and "pitch" in side and side.get("kind") != "text" else collections.Counter()
            for k, v in r.items():
                out[d.name][k] += v
            if r:
                side["widened"] = dict(r)
            side["code"] = WIDEN_CODE
            out[d.name]["sidecars"] += 1
            if write:
                now = lib.read_json(p) or {}
                if now.get("at") == side.get("at") and now.get("code", 1) < WIDEN_CODE:
                    words._write_compact(p, side)
                    out[d.name]["written"] += 1
            if say and r:
                say(f"  {el.ref}: " + ", ".join(f"{k} {v}" for k, v in r.items()))
    return out


def order_stored(slug: str | None = None, element: str | None = None, page: int | None = None, write: bool = False, say=None) -> dict:
    """Catch-up for PIN_CODE 5 without a re-pin: over the stored sidecars of code 4, the boxes that break `band_faults` are taken off
    their words (`keep_order`: unplaced with the reason, or a weak `near` for a format that differs), and a cell of several figures left
    with no box is looked for again on the stored words: a line in its row's place that prints them all. Read-only unless `write`
    (written back with code 5; a re-read just before, so a pin made meanwhile is not overwritten). A sidecar made by older code, or
    stale, is counted and left for `dig-a repin`. Returns {book: Counter} with the faults found before (`part`, `format`, `line`, `band`)
    and what is left after."""
    from .element import all_elements
    out = collections.defaultdict(collections.Counter)
    for d in sorted(lib.home().glob(f"sources/{slug or '*'}")):
        for el in all_elements(d.name, pages=[page] if page else None):
            if element and el.ref.element != element:
                continue
            p = sidecar_path(el)
            side = lib.read_json(p) if p.exists() else None
            if not side:
                continue
            if side.get("code", 1) >= ORDER_CODE:
                out[d.name]["current"] += 1
                continue
            if not side.get("cells") or "pitch" not in side or side.get("kind") == "text":
                if side.get("code", 1) == ORDER_CODE - 1 and write and side.get("fp") == fingerprint(el.state()):
                    words._write_compact(p, {**side, "code": ORDER_CODE})        # lines of a text element: nothing here is about them
                    out[d.name]["text pins"] += 1
                continue
            st = el.state()
            if side.get("version") != st["version"] or side.get("fp") != fingerprint(st):
                out[d.name]["stale"] += 1
                continue
            kst = with_keys(el, st)
            vals = {(r, k): v for r, cs in kst["rows"].items() for k, v in cs.items()}
            hand = agent_boxes(el, st)
            skip = span_cells(st) | set(hand)
            renoise(side, st)
            cells = side["cells"]
            pitch, skew = side["pitch"], side.get("skew") or 0.0
            Fm = numfmt.of(el.ref.slug, el.ref)
            before = band_faults(cells, vals, pitch, skew, skip, Fm)
            for f in before:
                out[d.name][f["kind"]] += 1
            out[d.name]["figures"] += sum(1 for c in cells if c.get("status") not in ("text", "dash", "blank"))
            if side.get("code", 1) < ORDER_CODE - 1:
                out[d.name]["older code"] += 1
                continue
            done = keep_order(cells, vals, pitch, skew, skip, Fm)
            # a cell of several figures with no box: a line of the stored words in its row's band that prints them all
            multi = [c for c in cells if c.get("status") == "no_token" and (c["row"], c["col"]) not in hand
                     and len(figures_of(vals.get((c["row"], c["col"])) or "")) > 1]
            if multi:
                toks = merge_runs(words._split(words.tokens(el.ref.slug, el.ref.page) or []))
                Hh = statistics.median([t["box"][3] - t["box"][1] for t in toks] or [4]) * LINE_PER_INK
                taken = [c["box"] for c in cells if c.get("how") in BOXED and c.get("box")]
                for c in multi:
                    band = cell_band([x for x in cells if x is not c], c, pitch)[0]
                    if not band:
                        continue
                    cand = [t for t in toks if t["box"][2] > band[0] - 0.5 * pitch and t["box"][0] < band[2] + 0.5 * pitch
                            and band[1] - 0.3 * pitch <= yc(t) <= band[3] + 0.3 * pitch and not any(_inside(t, b, 0.3) for b in taken)]
                    got = line_match(vals.get((c["row"], c["col"])), cand, Hh, skew, Fm)
                    if got:
                        t = run_token(got[0])
                        c.update(status=got[1], how="token", box=[round(x, 1) for x in t["box"]], token=t["text"], conf=round(t["conf"], 2),
                                 engines=t["engines"])
                        c.pop("unplaced", None)
                        taken.append(t["box"])
                        done["multi placed"] += 1
                done += keep_order(cells, vals, pitch, skew, skip, Fm)
            after = band_faults(cells, vals, pitch, skew, skip, Fm)
            out[d.name]["left"] += len(after)
            for k, v in done.items():
                out[d.name][f"-> {k}"] += v
            out[d.name]["sidecars"] += 1
            if done:
                side["order"] = dict(collections.Counter(side.get("order") or {}) + done)
                if say:
                    say(f"  {el.ref}: " + ", ".join(f"{k} {v}" for k, v in sorted(done.items())))
            side["code"] = ORDER_CODE
            keep = {k: v for k, v in (side.get("counts") or {}).items() if k in ("unclaimed_lines", "split")}
            side["counts"] = {**counts(side), **keep}
            if write:
                now = lib.read_json(p) or {}
                if now.get("at") == side.get("at") and now.get("code", 1) < ORDER_CODE:
                    words._write_compact(p, side)
                    out[d.name]["written"] += 1
    return out


VLM_FIGURE = ('This image is a close-up of one cell of a printed statistical table. Return only JSON {"text": "..."} with the figure '
              'printed in it exactly as printed (digits, and any comma, point or dash), or {"text": ""} when no figure is printed.')


def _vlm_figure(g, run, hd: float) -> str | None:
    """The vision model's reading of a close-up of a figure's ink (a slot no OCR engine could read), or None when it cannot be asked
    (no model configured, DIGA_PIN_VLM=0, the service failing). A few cells a page at most: only the leftovers of the second look."""
    import os
    if os.environ.get("DIGA_PIN_VLM", "1") == "0" or not os.environ.get("DIGA_VLM_MODEL"):
        return None
    try:
        import cv2
        from . import readers
        ux0, uy0 = min(b[0] for b in run), min(b[1] for b in run)
        ux1, uy1 = max(b[0] + b[2] for b in run), max(b[1] + b[3] for b in run)
        pad = int(1.2 * hd)
        im = g[max(0, uy0 - pad):uy1 + pad, max(0, ux0 - 2 * pad):ux1 + 2 * pad]
        k = max(1.0, 96.0 / max(1, im.shape[0]))
        im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        got, _ = readers._ask(cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(), VLM_FIGURE, 200)
        return str(got.get("text") or "")
    except Exception:       # noqa: BLE001  (the model is a last try: when it cannot answer, the cell stays boxed on its ink)
        return None


def split_runs(cells: list[dict], st: dict, toks: list[dict], H: float) -> int:
    """One OCR word over a run of figures printed close together on one line (Indisch t218 'Ned.-Indië': nine figures read as one word of
    63 digits, a figure's tail '632' glued to the next two): its digits are the settled figures of the line's cells in column order (dash
    and blank cells between are skipped), the first possibly only its tail and the last only its head. The word's box is shared out by
    the digits' share; a whole figure is `traced` (`split`), a cut one `near` (the rest of it is in another word). Returns cells split."""
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    order_c = {c["id"]: i for i, c in enumerate(st["columns"])}
    n = 0
    for t in (fixdigits(u) for u in words._split(toks)):
        d = dg(t["text"])
        if len(d) < 6 or not re.fullmatch(r"[\d.,\s]+", t["text"]):
            continue
        b = t["box"]
        yt = (b[1] + b[3]) / 2
        byrow: dict = {}
        for c in cells:
            if c.get("how") == "agent" or not c.get("slot"):
                continue
            sl = c["slot"]
            f = dg(main_fig(vals.get((c["row"], c["col"])) or ""))
            if f and sl[1] <= yt <= sl[3] and sl[0] < b[2] and sl[2] > b[0]:
                byrow.setdefault(c["row"], []).append((c, f))
        for row, lst in byrow.items():
            if len(lst) < 2:
                continue
            lst.sort(key=lambda x: order_c[x[0]["col"]])
            if any(c["status"] == "traced" and c.get("box") == b for c, _ in lst) and len(lst) < 2:
                continue
            fit = None
            for i in range(len(lst)):
                f0 = lst[i][1]
                for k in range(len(f0)):          # the word starts with the tail f0[k:] of cell i
                    if not d.startswith(f0[k:]):
                        continue
                    pos, parts = len(f0) - k, [(lst[i][0], f0[k:], k > 0)]
                    for c, f in lst[i + 1:]:
                        if pos >= len(d):
                            break
                        if d.startswith(f, pos):
                            parts.append((c, f, False))
                            pos += len(f)
                        elif f.startswith(d[pos:]) and len(d) - pos >= 2:
                            parts.append((c, d[pos:], True))
                            pos = len(d)
                        else:
                            break
                    if pos == len(d) and sum(not cut for _, _, cut in parts) >= 2:
                        fit = parts
                        break
                if fit:
                    break
            if not fit:
                continue
            x = b[0]
            for c, piece, cut in fit:
                w = (b[2] - b[0]) * len(piece) / len(d)
                box = [round(x, 1), round(b[1], 1), round(x + w, 1), round(b[3], 1)]
                x += w
                if c["status"] == "traced" and c.get("box") != b:
                    continue                      # a cell traced to a word of its own keeps it
                if cut and c["status"] == "traced":
                    continue
                c.update(status="near" if cut else "traced", how="token", box=box, token=t["text"], conf=round(t.get("conf") or 0, 2),
                         engines=t.get("engines", []), split=len(fit))
                n += 1
            break
    return n


def rule_ones(cells: list[dict], st: dict, g) -> int:
    """A figure read with one more '1' at an end, where that '1' is the column rule printed against it (Indisch c005: '17 245|' read
    '172451'): when the ink at that end of the word holds a vertical stroke at least twice as tall as the digits, the cell is the figure
    itself, `traced` with `rule`, its box short of the rule. Returns how many cells."""
    if g is None:
        return 0
    Hp, Wp = g.shape
    px, py = Wp / 1000.0, Hp / 1000.0
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    n = 0
    for c in cells:
        if c.get("status") != "wider" or not c.get("box") or not c.get("token"):
            continue
        d, td = dg(main_fig(vals.get((c["row"], c["col"])) or "")), dg(c["token"])
        # a footnote mark read into the word, '(4)1957' or '74,-(2)': the figure is there whole beside its mark (Indisch p123, p213)
        m = re.fullmatch(r"\s*[(（]\s*\d{1,2}\s*[)）]\s*(.+?)\s*|\s*(.+?)\s*[(（]\s*\d{1,2}\s*[)）]\s*", c["token"])
        if d and m and dg(m.group(1) or m.group(2)) == d:
            c.update(status="traced", mark=True)
            n += 1
            continue
        side = "end" if td == d + "1" else "start" if td == "1" + d else None
        if not d or not side:
            continue
        x0, y0, x1, y1 = c["box"]
        w1 = (x1 - x0) / len(td)                        # about one digit
        h = y1 - y0
        xa, xb = (x1 - 1.2 * w1, x1 + 0.4 * w1) if side == "end" else (x0 - 0.4 * w1, x0 + 1.2 * w1)
        strip = g[max(0, int((y0 - 1.5 * h) * py)):min(Hp, int((y1 + 1.5 * h) * py)), max(0, int(xa * px)):min(Wp, int(xb * px) + 1)]
        if strip.size == 0:
            continue
        dark = strip < min(150, int(strip.min()) + 0.5 * (int(strip.max()) - int(strip.min())))
        if dark.mean(axis=0).max() < 0.45:              # no stroke at least twice a digit's height (the strip is four lines tall)
            continue
        c.update(status="traced", rule=True, box=[round(x0, 1), y0, round(x1 - w1, 1), y1] if side == "end" else [round(x0 + w1, 1), y0, round(x1, 1), y1])
        n += 1
    return n


def glued_digits(t: dict) -> set[str]:
    """The digit strings a word over several cells may stand for: as read ('|', I and l taken as 1), with the rules between figures
    ('|', '!', brackets) dropped instead, and either with a lone 1 at an end taken for the rule beside the figure."""
    raw = t.get("fixed") or t["text"]
    out = {dg(t["text"]), dg(re.sub(r"[|!\[\]]", " ", raw).replace("I", "1").replace("l", "1"))}
    for d in list(out):
        for e in (d[1:] if d.startswith("1") else None, d[:-1] if d.endswith("1") else None, d[1:-1] if len(d) > 2 and d[0] == d[-1] == "1" else None):
            if e:
                out.add(e)
    return {d for d in out if len(d) >= 2}


def split_glued(cells: list[dict], st: dict, toks: list[dict], H: float, fmt=None) -> int:
    """One OCR word over several cells: its digits are the settled figures of two or more cells next to each other, in order (French
    pdf 228 left r027-r029 cs_net '2', '5', '2' printed one under the other and read as one word '252', c008). The word's box is shared
    out: down the column at the half-way lines between the rows' heights, across a row by the figures' lengths. Each cell is then
    `traced` with `split` (how many cells share the word). Returns how many cells were split."""
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    order_r = {r: i for i, r in enumerate(st["rows"])}
    order_c = {c["id"]: i for i, c in enumerate(st["columns"])}
    figs = [t for t in (fixdigits(u) for u in words._split(toks)) if len(dg(t["text"])) >= 2 and isfig(t["text"], fmt)]
    open_ = [c for c in cells if c.get("slot") and c.get("how") != "agent" and dg(main_fig(vals.get((c["row"], c["col"])) or ""))]
    n = 0
    for t in figs:
        b, d = t["box"], dg(t["text"])
        # a word's box may be fitted to the ink of only one of its lines (French pdf 228 left cs_brut '53' boxed on the '3' alone): the
        # cells it may spell reach as many lines up and down as it has extra digits
        reach = 0.3 * H + 1.6 * H * (len(d) - 1)
        hit = [c for c in open_ if c["slot"][0] <= b[2] and c["slot"][2] >= b[0]
               and b[1] - reach <= (c["slot"][1] + c["slot"][3]) / 2 <= b[3] + reach]
        if len(hit) < 2 or all(c["status"] == "traced" for c in hit):
            continue
        if any(c["status"] == "traced" and c.get("box") == b and dg(main_fig(vals[(c["row"], c["col"])])) == d for c in open_):
            continue                    # the word is one cell's own figure
        # the cut boxes are inside the word's box; a stacked word whose box is fitted to one line is widened to its lines below
        for axis in ("down", "across"):
            if axis == "down":
                grp = [c for c in hit if c["col"] == max(set(x["col"] for x in hit), key=lambda k: sum(x["col"] == k for x in hit))]
                grp.sort(key=lambda c: order_r[c["row"]])
                ok = len(grp) >= 2 and all(order_r[q["row"]] == order_r[p["row"]] + 1 for p, q in zip(grp, grp[1:]))
            else:
                # the row most of its cells lie on; of rows as full, the one nearest the word (its reach takes in rows above and below)
                ym = (b[1] + b[3]) / 2
                near_y = lambda k: -min(abs((x["slot"][1] + x["slot"][3]) / 2 - ym) for x in hit if x["row"] == k)
                grp = [c for c in hit if c["row"] == max(set(x["row"] for x in hit), key=lambda k: (sum(x["row"] == k for x in hit), near_y(k)))]
                grp.sort(key=lambda c: order_c[c["col"]])
                ok = len(grp) >= 2 and all(order_c[q["col"]] == order_c[p["col"]] + 1 for p, q in zip(grp, grp[1:]))
            # the run of cells the word spells may be part of what its box touches (a neighbour traced to its own word above). The
            # word may hold the column rules between the figures, read as '|' or as '1', and spaces (Indisch c005: '3 812', '62 371',
            # '23 981' between rules read '3812|62371|23981' and '38126237123981'): every reading of it is tried, and a run is taken
            # only when exactly one run of cells spells it
            wins = {(i, j) for i in range(len(grp)) for j in range(len(grp), i + 1, -1) for dd in glued_digits(t)
                    if "".join(dg(main_fig(vals[(c["row"], c["col"])])) for c in grp[i:j]) == dd} if ok else set()
            win = grp[min(wins)[0]:min(wins)[1]] if len(wins) == 1 else None
            if not win:
                continue
            # a cell traced to a word of its own keeps it: only cells left on this word, or on none, share it
            if any(c["status"] == "traced" and c.get("how") in ("token", "crop") and c.get("box") != b for c in win):
                continue
            grp = win
            ds = [dg(main_fig(vals[(c["row"], c["col"])])) for c in grp]
            if axis == "down":
                ys = [(c["slot"][1] + c["slot"][3]) / 2 for c in grp]
                half = min(q - p for p, q in zip(ys, ys[1:])) / 2
                cuts = [min(b[1], ys[0] - half)] + [(p + q) / 2 for p, q in zip(ys, ys[1:])] + [max(b[3], ys[-1] + half)]
                parts = [[b[0], cuts[i], b[2], cuts[i + 1]] for i in range(len(grp))]
            else:
                tot, x = sum(len(s) for s in ds), b[0]
                parts = []
                for s in ds:
                    w = (b[2] - b[0]) * len(s) / tot
                    parts.append([x, b[1], x + w, b[3]])
                    x += w
            for c, p, s in zip(grp, parts, ds):
                c.update(status="traced", how="token", box=[round(v, 1) for v in p], token=t["text"], conf=round(t.get("conf") or 0, 2),
                         engines=t.get("engines", []), split=len(grp))
                n += 1
            break
    return n


def pin_element(el: Element, engines: list[str] | None = None, by: str | None = None, record: bool = True, look: bool | None = None,
                say=None) -> dict:
    """Pin an element: write its sidecar and one `pinned` event. Raises DigaError when no words are stored for its page. `look`: read the
    untraced cells and the unclaimed lines again in crops at high dpi (default: when the words are fitted to the scan)."""
    import time as _time
    st = el.state()
    if st["kind"] != "table":
        raise lib.DigaError(f"{el.ref} is a {st['kind']}: only tables are pinned")
    _ORDER["on"] = order_on(el.ref.slug)          # the order rules only where the book's agent turned them on
    F = numfmt.of(el.ref.slug, el.ref)                    # how the book prints its figures (source.json "numbers", R80)
    words.refit_page(el.ref.slug, el.ref.page)          # boxes stored before fitting existed are fitted to the ink first
    toks = words.tokens(el.ref.slug, el.ref.page, engines)
    if toks is None:
        raise lib.DigaError(f"{el.ref.slug}/p{el.ref.page} has no words yet: dig-a ocr {el.ref.slug} {el.ref.page}")
    toks = [trim_junk(t) for t in toks]
    kst = with_keys(el, st)          # a footnote key held aside before a figure is printed there: the engines read it into the word
    rows = [(rid, label_of(st["columns"], cells, F), dict(cells)) for rid, cells in kst["rows"].items()]
    spans = trace_spans(st)
    res = trace(st["columns"], rows, toks, beside=_siblings(el)[3], spans=spans, fmt=F, wide=wide_rows(st))
    if res is None:      # no grid: a table of words or drawn glyphs (a forms table): its cells keep the boxes given by hand or by the reading
        return _pin_without_grid(el, st, engines, by, record)
    vals = {(r, k): v for r, cs in kst["rows"].items() for k, v in cs.items()}
    skip = span_cells(st)
    order = collections.Counter(res.get("order") or {})          # PIN_CODE 5: trace kept each box on its row's line, as printed
    measure_ink(el.ref.slug, el.ref.page, res["cells"], res["pitch"])
    n_split = split_runs(res["cells"], kst, toks, res["H"]) + split_glued(res["cells"], kst, toks, res["H"], F)
    gray = _page_gray(el.ref.slug, el.ref.page)
    rule_ones(res["cells"], kst, gray)
    reader, lk = None, None
    if look if look is not None else look_enabled(toks):
        reader = page_reader(el.ref.slug, el.ref.page, say)
        t0, s0 = _time.time(), reader.sec
        before = collections.Counter(c["status"] for c in res["cells"] if c["status"] in LOOKED)
        lk = look_cells(res["cells"], kst, reader, res["pitch"], res["H"], F)
        mark_noise(res["cells"], kst, res["pitch"])  # first, so a figure whose only word is noise gets the tight look too (c009)
        lk["short"] = look_short(res["cells"], kst, reader, res["pitch"], FIT_STATUSES)
    widened = widen_short(res["cells"], kst, gray, words.fitted(toks))      # a figure in digit groups boxed over all of them (PIN_CODE 6)
    order += keep_order(res["cells"], vals, res["pitch"], res["skew"], skip, F)        # the second look must keep them too
    if reader is not None:
        lk["short_again"] = look_short(res["cells"], kst, reader, res["pitch"], ("no_token",), fresh=True)
    if lk is not None:
        lk["before"] = dict(before)
        lk["after"] = dict(collections.Counter(c["status"] for c in res["cells"] if c["status"] in LOOKED + ("ink",)))
    head = trace_header(st, res, [strip_note(fixdigits(t)) for t in words._split(toks)], gray=_page_gray(el.ref.slug, el.ref.page),
                        cs=char_size(el.ref.slug, el.ref.page))
    if reader is not None:
        lk["header"] = look_header(head, reader, res["H"])
    grow_header_to_ink(el.ref.slug, el.ref.page, head, toks)
    un = unclaimed(el, st, toks, res["cells"], res["pitch"], res["skew"], res["H"], reader=reader, header=head)
    mark_noise(res["cells"], kst, res["pitch"])      # R49: a word that cannot be the printed figure is noise, not a disagreement
    if reader is not None:
        lk.update(dpi=reader.dpi, sec=round(_time.time() - t0, 2), ocr_sec=round(reader.sec - s0, 2), failed=reader.failed or None)
    used = engines or [e for e in words.ENGINES if e in (words.load_words(el.ref.slug, el.ref.page) or {"engines": {}})["engines"]]
    uncross(res["cells"], kst)
    side = {"version": st["version"], "fp": fingerprint(st), "base": st["base"], "at": lib.now(), "code": PIN_CODE, "engines": used,
            "skew": res["skew"], "pitch": res["pitch"], "colx": res["colx"], "rows_placed": res["rows_placed"], "rows": res["rows"],
            "cells": [{k: v for k, v in c.items() if k in ("row", "col", "box", "how", "status", "token", "conf", "ink", "engines", "was", "crop", "apart", "tight", "split", "rule", "mark", "noise", "noisy", "noise_token", "fit", "unplaced", "unplaced_token", "format", "grown", "short")} | ({"placed": True} if c["status"] == "no_token" and c.get("placed") else {}) for c in res["cells"]]}
    side["header"] = head
    labs = place_labels(st, res["cells"], toks, res["pitch"])
    if labs:
        side["labels"] = labs
    side["noise"] = NOISE_CODE
    if order:
        side["order"] = dict(order)
    if lk:
        side["look"] = lk
    side["unclaimed"] = un
    side["counts"] = counts(side)
    side["counts"]["unclaimed_lines"] = sum(1 for l in un["lines"] if not l["weak"])
    side["counts"]["split"] = n_split
    if widened:
        side["widened"] = dict(widened)
    words._write_compact(sidecar_path(el), side)
    if record:
        el._append("pinned", lib.who(by), version=st["version"], engines=used, **{k: v for k, v in side["counts"].items() if k != "boxed"})
    return load(el, st)


def refresh_header(el: Element, st: dict | None = None) -> list[dict]:
    """Re-trace header boxes and unclaimed lines on an existing non-stale pin sidecar after header structure changes."""
    st = st or el.state()
    if st.get("kind") != "table":
        return []
    side = load(el, st)
    if not side or side.get("stale") or not side.get("cells") or side.get("colx") is None:
        return []
    ocr_eng = [e for e in (side.get("engines") or []) if e in words.ENGINES] or None
    toks = words.tokens(el.ref.slug, el.ref.page, ocr_eng)
    if not toks:
        return []
    toks = [trim_junk(t) for t in toks]
    H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4.0) * (LINE_PER_INK if words.fitted(toks) else 1.0)
    res = {"cells": side["cells"], "skew": float(side.get("skew") or 0.0), "pitch": float(side.get("pitch") or 10.0),
           "colx": side.get("colx") or {}, "H": H}
    head = trace_header(st, res, [strip_note(fixdigits(t)) for t in words._split(toks)],
                        gray=_page_gray(el.ref.slug, el.ref.page), cs=char_size(el.ref.slug, el.ref.page))
    grow_header_to_ink(el.ref.slug, el.ref.page, head, toks)
    un = unclaimed(el, st, toks, side["cells"], res["pitch"], res["skew"], H, header=head)
    raw = lib.read_json(sidecar_path(el))
    if not raw:
        return head
    raw["header"] = head
    raw["unclaimed"] = un
    if isinstance(raw.get("counts"), dict):
        raw["counts"]["unclaimed_lines"] = sum(1 for l in un["lines"] if not l["weak"])
    words._write_compact(sidecar_path(el), raw)
    return head


def wide_rows(st: dict) -> set:
    """The rows whose text is set across the table's columns (role wide: a heading, a note): not held to a column (R117)."""
    return {r for r, v in (st.get("roles") or {}).items() if (v or {}).get("wide")}


def span_cells(st: dict) -> set:
    """The cells a span anchors (a figure across columns or down lines): set between lines or columns by design, left out of keep_order."""
    return {(rid, sp["anchor"]) for rid, ss in (st.get("spans") or {}).items() for sp in ss}


PICTURE = "▣"          # a picture printed among the text or in a cell (a drawn character form, a seal, a symbol): never a look-alike


def pictures_in(v) -> int:
    """How many pictures a cell's text holds inline (a cell that is only ▣ is a picture itself: its box is the cell's)."""
    v = str(v or "").strip()
    return 0 if v == PICTURE else v.count(PICTURE)


def reading_cell_pictures(el: Element, st: dict, rid: str | None = None) -> dict[tuple, list]:
    """The boxes a reading returned for the pictures inside its cells' text (rows' `pictures` {col: [box…]}), {(row, col): [box…]}."""
    rd = el.reading(rid or st["base"])
    out = {}
    for r in rd["rows"]:
        if r["id"] in st["rows"]:
            for c, bs in (r.get("pictures") or {}).items():
                if c in st["rows"][r["id"]] and bs and len(bs) == pictures_in(st["rows"][r["id"]][c]):
                    out[(r["id"], c)] = [list(b) for b in bs if b]
    return out


def reading_cell_boxes(el: Element, st: dict, rid: str | None = None) -> dict[tuple, list]:
    """The boxes a reading returned for single cells (rows' `cell_boxes` {col: box}; a one-column row's `box` too), {(row, col): box},
    for the non-empty cells that stand in the content now (the base by default)."""
    rd = el.reading(rid or st["base"])
    out = {}
    one = len(st["columns"]) == 1
    for r in rd["rows"]:
        if r["id"] not in st["rows"]:
            continue
        row_vals = st["rows"][r["id"]]
        for c, b in (r.get("cell_boxes") or {}).items():
            if b and c in row_vals and str(row_vals.get(c) or "").strip():
                out[(r["id"], c)] = list(b)
        if one and r.get("box") and (r["id"], st["columns"][0]["id"]) not in out:
            cid0 = st["columns"][0]["id"]
            if str(row_vals.get(cid0) or "").strip():
                out[(r["id"], cid0)] = list(r["box"])
    return out


def reading_cell_polys(el: Element, st: dict, rid: str | None = None) -> dict[tuple, list]:
    """Optional polygonal outlines (`cell_polys` {col: [[x, y], ...]}) returned by a reading for non-empty cells."""
    rd = el.reading(rid or st["base"])
    out = {}
    for r in rd["rows"]:
        if r["id"] not in st["rows"]:
            continue
        row_vals = st["rows"][r["id"]]
        for c, p in (r.get("cell_polys") or {}).items():
            if p and len(p) >= 3 and c in row_vals and str(row_vals.get(c) or "").strip():
                out[(r["id"], c)] = [[float(pt[0]), float(pt[1])] for pt in p]
    return out


VERIFIED_BY_TRACED = frozenset({
    "both_families_agree",
    "sum_and_cell",
    "sum_and_zoom",
    "zoom_confirmed_cell",
    "zoom_confirmed_vlm",
    "zoom_confirmed_key",
    "margin_key_vlm",
})
VERIFIED_BY_FIRSTLOOK = frozenset({
    "both_families_agree",
    "sum_and_cell",
    "zoom_confirmed_cell",
})


def reading_evidence(el: Element, st: dict | None = None, rid: str | None = None) -> dict:
    """Normalized grounding, verification, confidence, and disagreement evidence from an element's base (or given) reading.

    Returns an empty-evidence dict (``has_cell_boxes=False``, ``boxes_reliable=False``, empty maps) for
    readings without grounded boxes/verification so legacy cloud-VLM paths stay untouched.
    """
    st = st or el.state()
    empty = {
        "reader": "",
        "has_cell_boxes": False,
        "cell_boxes": {},
        "cell_polys": {},
        "boxes_reliable": False,
        "verified_by": {},
        "confidence": {},
        "disagreements": [],
        "base_cells": {},
    }
    target_rid = rid or st.get("base")
    if not target_rid:
        return empty
    try:
        rd = el.reading(target_rid)
    except Exception:          # noqa: BLE001
        return empty
    if not rd:
        return empty

    method = rd.get("method") or {}
    reader = str(method.get("reader") or "")
    cell_boxes = reading_cell_boxes(el, st, target_rid)
    cell_polys = reading_cell_polys(el, st, target_rid)

    st_cols = st.get("columns") or []
    st_col_ids = {c["id"] for c in st_cols}
    col_lookup: dict[str, str] = {}
    for c in st_cols:
        cid = c["id"]
        col_lookup[cid] = cid
    for c in st_cols:
        cid = c["id"]
        nm = str(c.get("name") or "")
        if nm and nm not in col_lookup:
            col_lookup[nm] = cid
        nms = nm.strip()
        if nms and nms not in col_lookup:
            col_lookup[nms] = cid
    for idx, rc in enumerate(rd.get("columns") or []):
        target_cid = rc["id"] if rc.get("id") in st_col_ids else (st_cols[idx]["id"] if idx < len(st_cols) else None)
        if not target_cid:
            continue
        if rc.get("id") and rc["id"] not in col_lookup:
            col_lookup[rc["id"]] = target_cid
        nm = str(rc.get("name") or "")
        if nm and nm not in col_lookup:
            col_lookup[nm] = target_cid
        nms = nm.strip()
        if nms and nms not in col_lookup:
            col_lookup[nms] = target_cid

    def _resolve_col(raw_col) -> str | None:
        if isinstance(raw_col, int):
            return st_cols[raw_col]["id"] if 0 <= raw_col < len(st_cols) else None
        if raw_col is None:
            return None
        s = str(raw_col)
        if s in col_lookup:
            return col_lookup[s]
        ss = s.strip()
        if ss in col_lookup:
            return col_lookup[ss]
        slug = re.sub(r"[^A-Za-z0-9_]+", "_", ss.lower()).strip("_")
        if slug in col_lookup:
            return col_lookup[slug]
        return None

    rd_rows = rd.get("rows") or []
    st_rows = st.get("rows") or {}
    base_cells: dict[tuple[str, str], str] = {}
    for r in rd_rows:
        r_id = r.get("id")
        if not r_id:
            continue
        for k, v in (r.get("cells") or {}).items():
            ck = _resolve_col(k) or k
            base_cells[(r_id, ck)] = str(v or "")

    raw_vb = method.get("verified_by") if method.get("verified_by") is not None else rd.get("verified_by")
    verified_by: dict[tuple[str, str], str] = {}
    if isinstance(raw_vb, dict):
        for k, v in raw_vb.items():
            if not isinstance(k, str) or "/" not in k:
                continue
            r_id, raw_c = k.split("/", 1)
            cid = _resolve_col(raw_c)
            if r_id in st_rows and cid in st_col_ids:
                verified_by[(r_id, cid)] = str(v or "")

    raw_conf = method.get("confidence") if method.get("confidence") is not None else rd.get("confidence")
    confidence: dict[tuple[str, str], float] = {}
    if isinstance(raw_conf, dict):
        for k, v in raw_conf.items():
            if not isinstance(k, str) or "/" not in k:
                continue
            r_id, raw_c = k.split("/", 1)
            cid = _resolve_col(raw_c)
            if r_id in st_rows and cid in st_col_ids:
                try:
                    confidence[(r_id, cid)] = float(v)
                except (TypeError, ValueError):
                    pass

    raw_dis = method.get("disagreements") if method.get("disagreements") is not None else rd.get("disagreements")
    disagreements: list[dict] = []
    if isinstance(raw_dis, list):
        for d in raw_dis:
            if not isinstance(d, dict):
                continue
            raw_r = d.get("row_id") if d.get("row_id") is not None else d.get("row")
            if isinstance(raw_r, int):
                r_id = rd_rows[raw_r]["id"] if 0 <= raw_r < len(rd_rows) else f"r{raw_r + 1:03d}"
            else:
                r_id = str(raw_r or "")
            raw_c = d.get("col_id") if d.get("col_id") is not None else d.get("col")
            cid = _resolve_col(raw_c)
            if r_id not in st_rows or cid not in st_col_ids:
                continue
            try:
                cc = float(d.get("cell_conf") or 0.0)
            except (TypeError, ValueError):
                cc = 0.0
            disagreements.append({
                "row_id": r_id,
                "col_id": cid,
                "vlm": str(d.get("vlm") or ""),
                "cell": str(d.get("cell") or ""),
                "chosen": str(d.get("chosen") or ""),
                "how": str(d.get("how") or ""),
                "cell_conf": cc,
            })

    raw_rel = method["boxes_reliable"] if "boxes_reliable" in method else rd.get("boxes_reliable")
    if raw_rel is not None:
        boxes_reliable = bool(raw_rel)
    elif verified_by:
        has_arb = any(v == "sum_and_cell" or v.startswith("zoom_confirmed_") for v in verified_by.values())
        if has_arb:
            boxes_reliable = True
        else:
            nonempty_checked = [
                v for (r, c), v in verified_by.items()
                if v != "vlm_only" and (str((st_rows.get(r) or {}).get(c) or "").strip() or base_cells.get((r, c), "").strip())
            ]
            boxes_reliable = bool(nonempty_checked) and (
                sum(1 for v in nonempty_checked if v == "both_families_agree") / len(nonempty_checked) >= 0.30
            )
    else:
        boxes_reliable = False

    return {
        "reader": reader,
        "has_cell_boxes": bool(cell_boxes),
        "cell_boxes": cell_boxes,
        "cell_polys": cell_polys,
        "boxes_reliable": boxes_reliable,
        "verified_by": verified_by,
        "confidence": confidence,
        "disagreements": disagreements,
        "base_cells": base_cells,
    }


def pin_from_reading(el: Element, by: str | None = None, st: dict | None = None, rid: str | None = None) -> dict | None:
    """Write a full pin.json sidecar directly from a reading's grounded cell_boxes/cell_polys and verification evidence.

    Produces zero events.jsonl entries; returns None when the reading has no cell_boxes.
    """
    st = st or el.state()
    ev = reading_evidence(el, st, rid)
    if not ev["has_cell_boxes"]:
        return None

    slopes: list[float] = []
    for poly in ev["cell_polys"].values():
        if len(poly) >= 4:
            tl = poly[0]
            tr = poly[len(poly) // 2 - 1]
            dx = tr[0] - tl[0]
            if dx > 15.0:
                s = (tr[1] - tl[1]) / dx
                if -0.25 <= s <= 0.25:
                    slopes.append(s)
    skew = round(statistics.median(slopes), 4) if slopes else 0.0

    F = numfmt.of(el.ref.slug, el.ref)
    cols = st.get("columns") or []
    col0 = cols[0]["id"] if cols else None
    is_text_el = st.get("kind") == "text"
    dis_by_cell = {(d["row_id"], d["col_id"]): d for d in ev["disagreements"]}

    toks: list[dict] = []
    if not is_text_el:
        try:
            raw_toks = words.tokens(el.ref.slug, el.ref.page, None) or []
            toks = [trim_junk(t) for t in raw_toks]
        except Exception:          # noqa: BLE001
            toks = []

    cells: list[dict] = []
    row_ys: list[float] = []
    row_y_ranges: dict[str, tuple[float, float]] = {}
    col_xs: dict[str, list[float]] = collections.defaultdict(list)
    col_x0s: dict[str, list[float]] = collections.defaultdict(list)
    col_x1s: dict[str, list[float]] = collections.defaultdict(list)
    box_hs: list[float] = []
    rows_with_box: set[str] = set()

    for r, row_vals in (st.get("rows") or {}).items():
        r_y_vals: list[float] = []
        r_y0_vals: list[float] = []
        r_y1_vals: list[float] = []
        for c_obj in cols:
            c = c_obj["id"]
            v = str(row_vals.get(c) or "").strip()
            if not v or (r, c) not in ev["cell_boxes"]:
                continue
            raw_b = ev["cell_boxes"][(r, c)]
            box = [round(float(x), 1) for x in raw_b]
            xc_val = 0.5 * (box[0] + box[2])
            yc_val = 0.5 * (box[1] + box[3])
            r_y_vals.append(yc_val - skew * xc_val)
            r_y0_vals.append(box[1] - skew * xc_val)
            r_y1_vals.append(box[3] - skew * xc_val)
            col_xs[c].append(xc_val)
            col_x0s[c].append(box[0])
            col_x1s[c].append(box[2])
            if box[3] > box[1]:
                box_hs.append(box[3] - box[1])
            rows_with_box.add(r)

            vb = ev["verified_by"].get((r, c))
            traced_ev = ev["boxes_reliable"] and vb in VERIFIED_BY_TRACED
            dis = dis_by_cell.get((r, c))
            dis_tok = str((dis or {}).get("cell") or "").strip()
            has_conflict_tok = bool(dis_tok and dis_tok != v)
            unverified_fig = False
            if is_text_el or c == col0 or (not isfig(v, F) and not DASH.match(v)):
                status = "text"
                conf = round(float(ev["confidence"].get((r, c), 0.90 if traced_ev else 0.70)), 2)
                engines = ["diga-vlm", "diga-cell"] if traced_ev else ["diga-vlm"]
            elif DASH.match(v):
                status = "dash"
                conf = round(float(ev["confidence"].get((r, c), 0.90 if traced_ev else 0.70)), 2)
                engines = ["diga-vlm", "diga-cell"] if traced_ev else ["diga-vlm"]
            elif traced_ev:
                status = "traced"
                conf = round(float(ev["confidence"].get((r, c), 0.90)), 2)
                engines = ["diga-vlm", "diga-cell"]
            elif has_conflict_tok:
                status = "near"
                conf = round(float(ev["confidence"].get((r, c), 0.70)), 2)
                engines = ["diga-cell"]
            else:
                status = "traced"
                conf = round(float(ev["confidence"].get((r, c), 0.70)), 2)
                engines = ["diga-vlm"]
                unverified_fig = True

            rec: dict = {
                "row": r,
                "col": c,
                "box": box,
                "how": "reading",
                "status": status,
                "conf": conf,
                "engines": engines,
            }
            if (r, c) in ev["cell_polys"]:
                rec["poly"] = [[round(float(pt[0]), 1), round(float(pt[1]), 1)] for pt in ev["cell_polys"][(r, c)]]
            if status == "near" and has_conflict_tok:
                rec["token"] = dis_tok
            elif unverified_fig and toks:
                read_at(rec, v, toks, F)
            cells.append(rec)
        if r_y_vals:
            row_ys.append(statistics.median(r_y_vals))
        if r_y0_vals and r_y1_vals:
            row_y_ranges[r] = (statistics.median(r_y0_vals), statistics.median(r_y1_vals))

    diffs = [b - a for a, b in zip(row_ys, row_ys[1:]) if b - a > 1.0]
    pitch = round(statistics.median(diffs), 2) if diffs else (round(statistics.median(box_hs), 2) if box_hs else 12.0)

    vcols = [c["id"] for c in cols[1:]]
    raw_colx: list[float | None] = [
        round(statistics.median(col_xs[cid]), 1) if col_xs.get(cid) else None for cid in vcols
    ]
    known_cx = [(i, x) for i, x in enumerate(raw_colx) if x is not None]
    colx: list[float] = []
    if known_cx:
        step = (
            (known_cx[-1][1] - known_cx[0][1]) / max(1, known_cx[-1][0] - known_cx[0][0])
            if len(known_cx) > 1
            else 60.0
        )
        for i, x in enumerate(raw_colx):
            if x is not None:
                colx.append(x)
            else:
                lo = [(j, v) for j, v in known_cx if j < i]
                hi = [(j, v) for j, v in known_cx if j > i]
                if lo and hi:
                    (j0, x0), (j1, x1) = lo[-1], hi[0]
                    colx.append(round(x0 + (x1 - x0) * (i - j0) / (j1 - j0), 1))
                elif lo:
                    colx.append(round(lo[-1][1] + step * (i - lo[-1][0]), 1))
                else:
                    colx.append(round(hi[0][1] - step * (hi[0][0] - i), 1))

    # Emit interpolated "blank" grid slots for empty table cells so crossread.cell_box and blank-doubt overlays work
    if not is_text_el and row_y_ranges:
        col_x_ranges: dict[str, tuple[float, float]] = {}
        for c_obj in cols:
            cid = c_obj["id"]
            if col_x0s.get(cid) and col_x1s.get(cid):
                col_x_ranges[cid] = (statistics.median(col_x0s[cid]), statistics.median(col_x1s[cid]))
        widths = [x1 - x0 for x0, x1 in col_x_ranges.values() if x1 > x0]
        half_w = 0.5 * (statistics.median(widths) if widths else 40.0)
        for idx, cid in enumerate(vcols):
            if cid not in col_x_ranges and idx < len(colx):
                cx = colx[idx]
                col_x_ranges[cid] = (max(0.0, cx - half_w), min(1000.0, cx + half_w))

        row_ids = list((st.get("rows") or {}).keys())
        known_rows = [(i, r) for i, r in enumerate(row_ids) if r in row_y_ranges]
        for idx, r in enumerate(row_ids):
            if r not in row_y_ranges and known_rows:
                ref_idx, ref_r = min(known_rows, key=lambda pair: abs(pair[0] - idx))
                dy = (idx - ref_idx) * pitch
                ry0, ry1 = row_y_ranges[ref_r]
                row_y_ranges[r] = (ry0 + dy, ry1 + dy)

        for r, row_vals in (st.get("rows") or {}).items():
            yr = row_y_ranges.get(r)
            if yr is None:
                continue
            for c_obj in cols:
                c = c_obj["id"]
                if str(row_vals.get(c) or "").strip():
                    continue
                xr = col_x_ranges.get(c)
                if xr is None:
                    continue
                xc_slot = 0.5 * (xr[0] + xr[1])
                bx0 = max(0.0, min(999.0, xr[0]))
                bx1 = max(bx0 + 1.0, min(1000.0, xr[1]))
                by0 = max(0.0, min(999.0, yr[0] + skew * xc_slot))
                by1 = max(by0 + 1.0, min(1000.0, yr[1] + skew * xc_slot))
                cells.append({
                    "row": r,
                    "col": c,
                    "box": [round(bx0, 1), round(by0, 1), round(bx1, 1), round(by1, 1)],
                    "how": "grid",
                    "status": "blank",
                })

    head: list[dict] = []
    labs: list[dict] = []
    un: dict = {"lines": [], "region": None}
    if not is_text_el and toks:
        H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4.0) * (
            LINE_PER_INK if words.fitted(toks) else 1.0
        )
        if colx:
            try:
                res_h = {"cells": cells, "skew": skew, "pitch": pitch, "colx": colx, "H": H}
                head = trace_header(
                    st,
                    res_h,
                    [strip_note(fixdigits(t)) for t in words._split(toks)],
                    gray=_page_gray(el.ref.slug, el.ref.page),
                    cs=char_size(el.ref.slug, el.ref.page),
                )
                grow_header_to_ink(el.ref.slug, el.ref.page, head, toks)
            except Exception:          # noqa: BLE001
                head = []
        try:
            labs = place_labels(st, cells, toks, pitch)
        except Exception:          # noqa: BLE001
            labs = []
        try:
            un = unclaimed(el, st, toks, cells, pitch, skew, H, header=head)
        except Exception:          # noqa: BLE001
            un = {"lines": [], "region": None}

    side: dict = {
        "version": st["version"],
        "fp": fingerprint(st),
        "base": st.get("base"),
        "at": lib.now(),
        "code": PIN_CODE,
        "noise": NOISE_CODE,
        "engines": ["diga-suite"],
        "skew": skew,
        "pitch": pitch,
        "colx": colx,
        "rows_placed": len(rows_with_box),
        "rows": len(st.get("rows") or {}),
        "cells": cells,
        "header": head,
        "unclaimed": un,
    }
    if labs:
        side["labels"] = labs
    if is_text_el:
        side["kind"] = "text"
    side["counts"] = counts(side)
    side["counts"]["unclaimed_lines"] = sum(1 for l in un["lines"] if not l["weak"])
    lib.write_json(sidecar_path(el), side)
    return load(el, st)


def _pin_without_grid(el: Element, st: dict, engines, by, record) -> dict:
    """A table whose figures cannot place a grid (none, or too few: a table of words or drawn forms, ziyuan p300 f2): pinned all the
    same, every cell with the box given by hand (`pin REF/ROW/COL --box … [--fit]`) or returned by its reading, the rest with none.
    The line says how many are boxed; nothing is guessed."""
    rbx = reading_cell_boxes(el, st)
    cells = []
    for rid, row in st["rows"].items():
        for c in st["columns"]:
            v = (row.get(c["id"]) or "").strip()
            if not v:
                continue
            rec = {"row": rid, "col": c["id"], "status": "no_token" if isfig(v, numfmt.of(el.ref.slug, el.ref)) else "text", "how": "none", "box": None}
            if (rid, c["id"]) in rbx:
                rec.update(box=rbx[(rid, c["id"])], how="reading")
            cells.append(rec)
    unboxed = [{k: c[k] for k in ("row", "col", "status")} for c in cells if not c["box"]]
    cells = [c for c in cells if c["box"]]           # every consumer of a sidecar expects a box on each cell
    side = {"version": st["version"], "fp": fingerprint(st), "base": st["base"], "at": lib.now(), "code": PIN_CODE, "engines": engines or [],
            "skew": 0.0, "pitch": None, "colx": [], "rows_placed": 0, "rows": len(st["rows"]), "cells": cells, "header": [],
            "unclaimed": {"lines": [], "region": None}, "grid": False, "unboxed": unboxed,
            "why": "too few figures found on the page to place a grid: cells are boxed only by hand or by the reading's boxes"}
    side["counts"] = counts(side)
    words._write_compact(sidecar_path(el), side)
    if record:
        el._append("pinned", lib.who(by), version=st["version"], grid=False, **{k: v for k, v in side["counts"].items() if k != "boxed" and v})
    return load(el, st)


def _components(ink) -> list[tuple]:
    """Connected pieces of ink (8-connected) as (x0, y0, x1, y1, area), specks of under 4 pixels left out; [] without cv2."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    n, _lab, stats, _c = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    return [(int(x), int(y), int(x + bw - 1), int(y + bh - 1), int(a)) for x, y, bw, bh, a in stats[1:] if a >= 4]


class DotFit(lib.DigaError):
    """A fit to the ink that kept a speck far smaller than one glyph of the line: refused; the box as drawn is kept (c028)."""


DOT_H, DOT_W = 0.3, 0.5     # a fit under these shares of the line's glyph height (its height and its width) is a speck, not print


def line_glyph(slug: str, page: int, box: list[float]) -> float | None:
    """The height (permille of the page's height) of a glyph of the line `box` stands on: the median height of the page's words with
    a letter or digit whose middle lies in the box's band; else of every such word of the page. None when the page has no words."""
    toks = [t for t in _page_words(slug, page) if re.search(r"\w", str(t.get("text") or "")) and t.get("box")]
    if not toks:
        return None
    band = [t for t in toks if box[1] <= (t["box"][1] + t["box"][3]) / 2 <= box[3]]
    return statistics.median(t["box"][3] - t["box"][1] for t in (band or toks))


def dot_fit(w_px: float, h_px: float, glyph_px: float | None, value: str) -> str | None:
    """Why a fit of w_px × h_px pixels is a speck and not the print of `value` (None when it is not, when the line's glyph height is
    not known, or when the value has no letter or digit: a printed '.', '-' or '·' is that small). c028: p70 text b001, 4 × 3 px
    for a page number about 25 px tall."""
    if not glyph_px or not re.search(r"\w", str(value or "")):
        return None
    if h_px < DOT_H * glyph_px and w_px < DOT_W * glyph_px:
        return (f"the ink kept is {int(w_px)} x {int(h_px)} px, a speck: a glyph of this line is about {int(round(glyph_px))} px tall "
                f"(the fit is refused when under {DOT_H:g} of that high and {DOT_W:g} of it wide)")
    return None


def fit_ink(el: Element, rough: list[float], words_in_it: bool = False, value: str | None = None) -> tuple[list[float], dict]:
    """A rough box made tight on the ink inside it, for anything printed (a word, a drawn glyph, a figure on a page with no traced
    figures): the box round the dark pixels, specks under a tenth of a typical stroke left out and a rule along an edge cut off.
    With the cell's `value`: a fit that kept a speck far smaller than a glyph of the line (dot_fit) raises DotFit (c028)."""
    g = _page_gray(el.ref.slug, el.ref.page, 300)
    if g is None:
        raise lib.DigaError("the page cannot be rendered here (no pymupdf/numpy)")
    Hp, Wp = g.shape
    x0, y0 = max(0, int(rough[0] / 1000 * Wp)), max(0, int(rough[1] / 1000 * Hp))
    x1, y1 = min(Wp, int(rough[2] / 1000 * Wp) + 1), min(Hp, int(rough[3] / 1000 * Hp) + 1)
    ink = g[y0:y1, x0:x1] < 140
    if ink.size == 0 or not ink.any():
        raise lib.DigaError(f"no ink in {rough}: look again (dig-a view … --box) or give the box without --fit")
    h, w = ink.shape
    for _ in range(2):          # a ruled line along an edge of the rough box is the table's, not the cell's
        rows, cols = ink.sum(axis=1), ink.sum(axis=0)
        if h > 4 and rows[0] > 0.8 * w:
            ink[0] = False
        if h > 4 and rows[-1] > 0.8 * w:
            ink[-1] = False
        if w > 4 and cols[0] > 0.8 * h:
            ink[:, 0] = False
        if w > 4 and cols[-1] > 0.8 * h:
            ink[:, -1] = False
    comps = _components(ink)
    if comps:       # the largest piece of ink not cut by the box's edge, and what sits on it (a dot, a stroke apart); a line running in
        # from outside (a connecting rule, the next glyph) is cut by the edge and left out
        inner = [c for c in comps if not (c[0] == 0 or c[1] == 0 or c[2] >= w - 1 or c[3] >= h - 1)] or comps
        main = max(inner, key=lambda c: c[4])
        gap = 0.35 * (main[3] - main[1] + 1)        # the letters of a word, the strokes of a glyph: pieces this close to the kept ones
        keep, grew = [main], True
        while grew:
            grew = False
            for c in inner:
                if c in keep or c[4] < 4:
                    continue
                if any(c[0] <= k[2] + gap and c[2] >= k[0] - gap and c[1] <= k[3] + gap and c[3] >= k[1] - gap for k in keep):
                    keep.append(c)
                    grew = True
        cx0, cy0, cx1, cy1 = min(c[0] for c in keep), min(c[1] for c in keep), max(c[2] for c in keep), max(c[3] for c in keep)
        # a line of words, a title in two sizes, a note over two lines: the pieces are further apart than the strokes of one glyph, and
        # keeping only the cluster round the largest piece cut the box to a few letters (67 refresh reports of 2026-11-15). When the
        # ink of the box reaches well beyond that cluster, the box is the whole of it: every piece that is not a speck or an edge's rule.
        real = [c for c in inner if c[4] >= 4]
        if real and words_in_it:        # only for a cell that holds several words: a single glyph or word keeps the cluster (its neighbours are not its ink)
            ax0, ay0, ax1, ay1 = min(c[0] for c in real), min(c[1] for c in real), max(c[2] for c in real), max(c[3] for c in real)
            if (cx1 - cx0 + 1) < 0.75 * (ax1 - ax0 + 1) or (cy1 - cy0 + 1) < 0.6 * (ay1 - ay0 + 1):
                cx0, cy0, cx1, cy1 = ax0, ay0, ax1, ay1
        rr, cc = [cy0, cy1], [cx0, cx1]
    else:
        rows, cols = ink.sum(axis=1), ink.sum(axis=0)
        rr, cc = (rows >= 2).nonzero()[0], (cols >= 2).nonzero()[0]
    if not len(rr) or not len(cc):
        raise lib.DigaError(f"only specks of ink in {rough}: give the box without --fit")
    box = [round(float((x0 + cc[0]) / Wp * 1000), 1), round(float((y0 + rr[0]) / Hp * 1000), 1),
           round(float((x0 + cc[-1] + 1) / Wp * 1000), 1), round(float((y0 + rr[-1] + 1) / Hp * 1000), 1)]
    wpx, hpx = int(cc[-1] - cc[0] + 1), int(rr[-1] - rr[0] + 1)
    if value is not None:
        gl = line_glyph(el.ref.slug, el.ref.page, rough)
        why = dot_fit(wpx, hpx, gl / 1000 * Hp if gl else None, value)
        if why:
            raise DotFit(f"fit to the ink in {[round(v, 1) for v in rough]} refused: {why}; the box is kept as drawn")
    return box, {"from": "hand", "on": "ink", "px": [wpx, hpx], "pieces": len(comps) if comps else None}


def _thousands(ts: list[dict], d: str) -> list[dict]:
    """Groups of a figure printed with thin spaces ('142 908', '1 839 386') that a crop read as separate words: 2 or 3 words side
    by side whose digits together are the settled figure, as one word (Indisch c088: '908' alone raised 'two engines read')."""
    ts = sorted(ts, key=lambda t: t["box"][0])
    out = []
    for i in range(len(ts)):
        for j in (i + 2, i + 3):
            grp = ts[i:j]
            if len(grp) == j - i and "".join(dg(t["text"]) for t in grp) == d and len(d) >= 4:
                out.append({**grp[-1], "text": " ".join(t["text"] for t in grp), "ds": d,
                            "box": [grp[0]["box"][0], min(t["box"][1] for t in grp), grp[-1]["box"][2], max(t["box"][3] for t in grp)]})
    return out


def with_keys(el: Element, st: dict) -> dict:
    """The state with each footnote key held aside before a figure put back in front of it ('11) 13'), for matching words only."""
    try:
        keys = el.keys(st)
    except Exception:
        return st
    rows = {r: dict(c) for r, c in st["rows"].items()}
    for (r, c), k in keys.items():
        v = (rows.get(r, {}).get(c) or "").strip()
        if v and re.fullmatch(r"\d{1,2}\)|⁽?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2}⁾?|\^\(?\d{1,2}\)?\^", str(k or "").strip()) and not KEY_LEAD.match(v):
            rows[r][c] = f"{k.strip()} {v}"
    return {**st, "rows": rows}


def auto_box(side: dict, row: str, col: str, st: dict | None = None) -> list[float]:
    """A box for one cell from its neighbours (Indisch c093: done by a scratch script): the height of the traced cells of its row and the
    x-range of the traced cells of its column (medians), so a figure the OCR missed or misplaced is boxed where its line and column are.
    A column of words (labels, a note's text: status text) gives its x-range from its own boxed cells too, by a word or a hand, and a
    row of words alone (a note) its height. With the element's state `st`, a text cell's width is its own text's: its length at the
    column's measured width per character, from the column's left edge (or its right edge, where the column's cells end alike)."""
    import statistics as S
    traced = [c for c in side["cells"] if c.get("how") in ("token", "crop", "agent", "reading") and c.get("box") and c["status"] in ("traced", "near", "wider", "dash")]
    # a column of figures: one the pin traced a figure in, or slotted one in (a hand box joined to a cell says nothing: a note's key
    # '8' boxed by hand is joined as a figure by its value)
    if any(c["col"] == col for c in traced) or any(c["col"] == col and c["status"] not in ("text", "blank") and c.get("how") != "agent"
                                                   for c in side["cells"]):
        r = [c["box"] for c in traced if c["row"] == row]          # a column of figures: as it always was
        k = [c["box"] for c in traced if c["col"] == col]
        if not r or not k:
            raise lib.DigaError(f"no traced cell in row {row} or column {col} to place a box from: give the box by hand (--box X0 Y0 X1 Y1)")
        return [round(S.median(b[0] for b in k), 1), round(S.median(b[1] for b in r), 1), round(S.median(b[2] for b in k), 1), round(S.median(b[3] for b in r), 1)]
    # a column of words: a hand box is the agent's word, whatever the status the trace left on the cell
    ok = [c for c in side["cells"] if c.get("how") in ("token", "crop", "agent", "reading") and c.get("box")
          and (c["status"] in ("traced", "near", "wider", "dash", "text") or (c.get("how") in ("agent", "reading") and c["status"] != "blank"))]
    figs = [c for c in ok if c["status"] != "text"]
    # the row's height from its figures (not a dash's flat box), else from its cells of words on one line (a note)
    r = [c["box"] for c in figs if c["row"] == row and c["status"] != "dash"] \
        or [c["box"] for c in ok if c["row"] == row and not c.get("boxes") and c["status"] != "dash"]
    words_ = [c for c in ok if c["col"] == col]
    by_hand = [c for c in words_ if c.get("how") == "agent"]
    # by the column's hand boxes where it has a few (the words' own matches may be wrong, mappas-brasil-1841-42 p7: the trace's labels
    # a column off), else by its words
    kc = by_hand if len(by_hand) >= 3 else words_
    # a table printed in panels side by side (indisch-verslag-1940 p33 t1b: the label column at x 140 in one panel and 483 in the
    # other): the column's cells of the rows whose figures stand where this row's do
    fx = collections.defaultdict(list)
    for c in figs:
        fx[c["row"]].append((c["box"][0] + c["box"][2]) / 2)
    if fx.get(row) and kc:
        here = S.median(fx[row])
        near = [c for c in kc if fx.get(c["row"]) and abs(S.median(fx[c["row"]]) - here) < 100]
        kc = near or kc
    k = [c["box"] for c in kc]
    if not r or not k:
        raise lib.DigaError(f"no traced cell in row {row} or column {col} to place a box from: give the box by hand (--box X0 Y0 X1 Y1)")
    x0, x1 = S.median(b[0] for b in k), S.median(b[2] for b in k)
    if st is not None:
        val = lambda rr: str((st["rows"].get(rr) or {}).get(col) or "").strip()
        per = [(c["box"][2] - c["box"][0]) / len(val(c["row"])) for c in kc if len(val(c["row"])) >= 3 and not c.get("boxes")]
        n = len(val(row))
        if per and n:
            w = S.median(per) * n
            spread = lambda xs: S.median(abs(v - S.median(xs)) for v in xs)
            if len(k) >= 3 and spread([b[2] for b in k]) < spread([b[0] for b in k]):
                x0 = x1 - w           # the column's cells end alike: set to the right
            else:
                x1 = x0 + w
    return [round(x0, 1), round(S.median(b[1] for b in r), 1), round(x1, 1), round(S.median(b[3] for b in r), 1)]


def header_key(cell: dict, header: list[dict]) -> str:
    """A head cell's id as a hand box, an answer or a fault names it (row `header`): the columns it spans joined by ','; where another
    cell of the head spans the same columns (Tableau 'DROITS perçus.' over 'mille fr.', both on `droits`), its first level too:
    'droits@2'."""
    cols = ",".join(cell.get("cols") or [])
    same = [h for h in header or [] if list(h.get("cols") or []) == list(cell.get("cols") or [])]
    if len(same) <= 1:
        return cols
    lv = list(cell.get("levels") or [1, 1])
    if sum(1 for h in same if (h.get("levels") or [1, 1])[0] == lv[0]) > 1:
        return f"{cols}@{lv[0]}-{lv[-1]}"
    return f"{cols}@{lv[0]}"


def side_header_key(hc: dict, st: dict, side: dict | None) -> str:
    """The id of a head cell of the pin (side['header']) as a hand box names it: keyed on the recorded head (st['header']), the same list
    the box was checked against when it was recorded (header_ids), whatever cells the trace found; on the traced cells only where no head
    is recorded (the fallback on column names). Keyed on the traced cells, a cell whose sibling over the same columns the trace left out
    (a one-letter head) lost its '@level' and its hand box (censo-ejidal p78 t02: 'e@2' recorded, 'e' looked up)."""
    rec = [h for h in st.get("header") or [] if h.get("cols")]
    return header_key(hc, rec if rec else (side or {}).get("header") or [])


def header_unknown(st: dict, col: str, ref: str = "") -> str:
    """What to say for a head cell named `col` that the recorded head does not hold: the right ids when `col` names the columns of cells
    printed on several levels ('e' where 'e@2' and 'e@3' stand over e), else the head's ids."""
    hs = [h for h in st.get("header") or [] if h.get("cols")]
    base = col.split("@", 1)[0]
    same = [h for h in hs if ",".join(h.get("cols") or []) == base]
    if same:
        return (f"{ref + ' ' if ref else ''}header/{col}: more than one head cell spans '{base}', name it with its level: "
                + "; ".join(f"header/{header_key(h, hs)} '{str(h.get('text'))[:30]}'" for h in same))
    ids = sorted({header_key(h, hs) for h in hs})
    return (f"{ref + ' has' if ref else 'header/' + col + ':'} no header cell over '{col}' (its header cells: "
            + "; ".join(f"header/{i}" for i in ids[:8]) + (" …" if len(ids) > 8 else "") + ")")


def header_ids(st: dict, side: dict | None = None) -> set[str]:
    """The ids of a table's recorded header cells as a hand box names them (header_key). Where no head is recorded, the head cells the
    pin traced from the column names (`side`), keyed as the unit's list and `side_header_key` name them: a key the list prints is one
    `pin REF/header/KEY` takes (c241)."""
    hs = [h for h in st.get("header") or [] if h.get("cols")]
    if not hs and side:
        hs = [h for h in side.get("header") or [] if h.get("cols")]
    return {header_key(h, hs) for h in hs}


def head_cells(el: Element, st: dict, side: dict | None = None) -> dict[str, dict]:
    """{key: head cell} of a table's printed head as `pin REF/header/KEY`, the unit's list and `view REF/header/KEY` name them: the
    recorded head; with none recorded, the pin's traced head. Each cell carries its pinned `box` (and `how`) where the pin has one."""
    side = load(el, st) if side is None else side
    traced = {side_header_key(h, st, side): h for h in (side or {}).get("header") or [] if h.get("cols")}
    rec = [h for h in st.get("header") or [] if h.get("cols")]
    if not rec:
        return traced
    out = {}
    for h in rec:
        k = header_key(h, rec)
        t = traced.get(k) or {}
        out[k] = {**h, **({"box": t["box"], "how": t.get("how")} if t.get("box") else {})}
    return out


def header_refused(el: Element, st: dict, col: str, side: dict | None = None) -> str | None:
    """Why `header/COL` names no head cell of the table (header_unknown), or None when it names one. With no head recorded, the keys of
    the pin's traced head are taken (the list prints them)."""
    if col in header_ids(st):
        return None
    if not [h for h in st.get("header") or [] if h.get("cols")]:
        side = load(el, st) if side is None else side
        if col in header_ids(st, side):
            return None
        hs = [h for h in (side or {}).get("header") or [] if h.get("cols")]
        if hs:
            ids = sorted({header_key(h, hs) for h in hs})
            return (f"{el.ref} has no header cell '{col}' (no head is recorded; the pin's traced head cells: "
                    + "; ".join(f"header/{i}" for i in ids[:8]) + (" …" if len(ids) > 8 else "") + ")")
    return header_unknown(st, col, str(el.ref))


def set_agent_box(el: Element, row: str, col: str, box, by: str, **extra) -> dict:
    st = el.state()
    if col.startswith(LABEL_KEY):
        if not any(g["id"] == col[len(LABEL_KEY):] and g["rows"][0] == row for g, _ in label_points(st)):
            raise lib.DigaError(f"{el.ref} has no label held over {col[len(LABEL_KEY):]} (dig-a structure {el.ref} lists them)")
        return el._append("pinbox", by, row=row, col=col, box=box, version=st["version"], **extra)
    if col.startswith(MARK_KEY):
        from . import structure
        if not any(g["id"] == col[len(MARK_KEY):] and g["rows"][0] == row and g.get("marks") for g in structure.gathers(st)):
            raise lib.DigaError(f"{el.ref} has no recorded mark over {col[len(MARK_KEY):]} (dig-a brace … --mark records one first)")
        return el._append("pinbox", by, row=row, col=col, box=box, version=st["version"], **extra)
    if row == "header":         # a cell of the printed head (R78, Mulhall c118/c119): boxed by hand like any cell
        why = header_refused(el, st, col)
        if why:
            raise lib.DigaError(why)
        return el._append("pinbox", by, row=row, col=col, box=box, version=st["version"], **extra)
    if row not in st["rows"] or col not in st["rows"][row]:
        raise lib.DigaError(f"{el.ref} has no cell {row}/{col} (rows are {', '.join(list(st['rows'])[:3])}…, columns "
                             f"{', '.join(list(next(iter(st['rows'].values()), {}))[:4])}: dig-a show {el.ref})")
    return el._append("pinbox", by, row=row, col=col, box=box, version=st["version"], **extra)


EMPTY_CELL = re.compile(r"^\s*(?:[-–—_.…·]+|\.\s?\.\s?\.)?\s*$")


def set_unplaced(el: Element, row: str, col: str, why: str, by: str) -> dict:
    """A cell the agent looked for and could not box, with the reason (placement as a unit's outcome: boxed, or said why not)."""
    st = el.state()
    if col.startswith(LABEL_KEY):
        if not any(g["id"] == col[len(LABEL_KEY):] and g["rows"][0] == row for g, _ in label_points(st)):
            raise lib.DigaError(f"{el.ref} has no label held over {col[len(LABEL_KEY):]} (dig-a structure {el.ref} lists them)")
    elif row not in st["rows"] or col not in st["rows"][row]:
        raise lib.DigaError(f"{el.ref} has no cell {row}/{col} (rows are {', '.join(list(st['rows'])[:3])}…: dig-a show {el.ref})")
    if not (why or "").strip():
        raise lib.DigaError("say why the cell has no box (what you looked at)")
    return el._append("pinunplaced", by, row=row, col=col, why=why.strip(), version=st["version"])


def unplaced_reasons(el: Element, st: dict) -> dict[tuple, str]:
    """The latest reason each cell has no box; a later box (pinbox) takes it back."""
    out = {}
    for e in el.events():
        k = (e.get("row"), e.get("col"))
        if e["event"] == "pinunplaced":
            out[k] = e["why"]
        elif e["event"] == "pinbox" and e.get("box"):
            out.pop(k, None)
    return {k: v for k, v in out.items() if k[0] in st["rows"]}


def views_path(slug: str):
    return lib.cache_dir(slug) / "views.jsonl"


def views_of(slug: str, ref: str, fp) -> list[dict]:
    """The recorded looks at one element's boxes as they are now (their fingerprint `fp`)."""
    p = views_path(slug)
    try:
        s = p.stat()
    except OSError:
        return []
    key = (str(p), s.st_ino, s.st_size, s.st_mtime_ns)
    if _VIEWS.get("key") != key:                # the file parsed once while unchanged (a check of every unit asks it per table)
        by: dict = {}
        for v in lib.read_jsonl(p):
            by.setdefault(v.get("ref"), []).append(v)
        _VIEWS.clear()
        _VIEWS.update(key=key, by=by)
    return [dict(v) for v in _VIEWS["by"].get(ref, ()) if v.get("boxes") == fp]


_VIEWS: dict = {}


SMALL_SHARE = 0.35        # a box with less than this share of the area its text needs (characters x the page's character) is suspect
SMALL_SHARE_SHORT = 0.15  # for 1-3 characters: a footnote mark or superscript is small and right; a corner of a headword is not


def text_chars(v: str) -> int:
    """Characters a box must hold: no spaces, no [glyph:…] marks, no dot leaders or ellipses (narrow: 'Horses . . . . .')."""
    return len(re.sub(r"\s|\[glyph:[^\]]*\]|[.·…‥]+|\^", "", str(v or "")))


def too_small(n: int, boxes: list[list[float]], cs: tuple[float, float] | None) -> float | None:
    """The share of the area its n characters need that the box(es) give, when that is too small; None when it is not (or cannot be
    measured). Any script: the need is n x the page's typical character."""
    if not cs or n < 1:
        return None
    need = n * cs[0] * cs[1]
    have = sum(max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) for b in boxes)
    share = have / need if need else 1.0
    return share if share < (SMALL_SHARE if n >= 4 else SMALL_SHARE_SHORT) else None


LARGE_SHARE = 6.0         # a box more than this many times the area its text needs, and LARGE_LINES lines high, is suspect
LARGE_LINES = 8.0         # above big type (a headword printed four lines high is right): a line-sized text boxed over a page is not


def big_lines(boxes: list[list[float]], cs) -> float:
    return sum(max(0.0, b[3] - b[1]) for b in boxes) / cs[1] if cs else 0.0


def too_large(n: int, boxes: list[list[float]], cs, value: str = "") -> float | None:
    """How many times the area its text needs a box gives, when far too large (a one-line heading boxed over the whole page); None
    when not, or when it cannot be measured. A cell that is a picture (▣) is not text: its box is the picture's."""
    if not cs or n < 1 or value.strip() == PICTURE:
        return None
    need = n * cs[0] * cs[1]
    have = sum(max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) for b in boxes)
    return have / need if have > LARGE_SHARE * need and big_lines(boxes, cs) > LARGE_LINES else None


def char_size(slug: str, page: int) -> tuple[float, float] | None:
    """The page's typical character, in permille (width, height): the median over its OCR words of width per character and height,
    falling back to pinned / reading cell boxes when OCR words are missing or too few."""
    ws: list[float] = []
    hs: list[float] = []
    try:
        toks = words.tokens(slug, page, None) or []
        ws = [(t["box"][2] - t["box"][0]) / len(t["text"]) for t in toks if len(t.get("text") or "") >= 2 and t["box"][2] > t["box"][0]]
        hs = [t["box"][3] - t["box"][1] for t in toks if t["box"][3] > t["box"][1]]
    except Exception:          # noqa: BLE001  (no words: try reading/pin boxes below)
        ws, hs = [], []
    if len(ws) >= 10:
        return round(statistics.median(ws), 2), round(statistics.median(hs), 2)
    try:
        from .element import all_elements
        b_ws: list[float] = []
        b_hs: list[float] = []
        for el in all_elements(slug, pages={page}):
            st = el.state()
            if st.get("retired") or st.get("kind") != "table" or not st.get("rows"):
                continue
            rows = st["rows"]
            side = lib.read_json(sidecar_path(el))
            pairs: list[tuple[list[float], str]] = []
            if side and isinstance(side.get("cells"), list):
                for c in side["cells"]:
                    if c.get("status") == "blank" or c.get("how") == "grid" or c.get("boxes"):
                        continue
                    b = c.get("box")
                    if (
                        isinstance(b, (list, tuple))
                        and len(b) == 4
                        and not isinstance(b[0], (list, tuple))
                        and b[2] > b[0]
                        and b[3] > b[1]
                    ):
                        v = str((rows.get(c.get("row")) or {}).get(c.get("col")) or "").strip()
                        if v and "\n" not in v:
                            pairs.append((b, v))
            if not pairs and st.get("base"):
                for (r, k), b in reading_cell_boxes(el, st).items():
                    if (
                        isinstance(b, (list, tuple))
                        and len(b) == 4
                        and not isinstance(b[0], (list, tuple))
                        and b[2] > b[0]
                        and b[3] > b[1]
                    ):
                        v = str((rows.get(r) or {}).get(k) or "").strip()
                        if v and "\n" not in v:
                            pairs.append((b, v))
            for b, v in pairs:
                n = text_chars(v)
                if n >= 2:
                    b_ws.append((b[2] - b[0]) / n)
                    b_hs.append(b[3] - b[1])
        if len(b_ws) >= 5 and len(b_hs) >= 5:
            return round(statistics.median(b_ws), 2), round(statistics.median(b_hs), 2)
    except Exception:          # noqa: BLE001
        pass
    return None


def ocr_found_too_few(slug: str, page: int) -> bool:
    """The OCR ran on the page and found fewer words than a character size needs (char_size: 10): a title page, a chapter cover, a plate. There
    is nothing to measure box sizes by, and the size check does not apply. False where the OCR was not run (`words.tokens` is None): that page
    still needs `dig-a ocr`."""
    try:
        toks = words.tokens(slug, page, None)
    except Exception:          # noqa: BLE001
        return False
    if toks is None:
        return False
    return sum(1 for t in toks if len(t.get("text") or "") >= 2 and t["box"][2] > t["box"][0]) < 10


def _fp(items) -> str:
    import hashlib
    try:
        items = sorted(items)
    except TypeError:          # a cell both boxed and said to have no box (two entries of one cell, a list beside a text): by their text
        items = sorted(items, key=lambda x: json.dumps(x, separators=(",", ":"), default=str))
    return hashlib.sha1(json.dumps(items, separators=(",", ":")).encode()).hexdigest()[:12]


GRID_MIN = 4           # a column's or a table's band is known from at least this many ordinary cells


def _main_band(bs: list, w_char: float):
    """Where a column stands across the page: the band of its largest group of cells that start (or end) together. Labels start
    together, figures end together; a minority set elsewhere (a second level of label, cells matched to another place) is not in it.
    None when no group holds half the cells."""
    best = None
    for edge in (0, 2):
        xs = sorted(bs, key=lambda b: b[edge])
        groups, g = [], [xs[0]]
        for b in xs[1:]:
            if b[edge] - g[-1][edge] <= 3 * w_char:
                g.append(b)
            else:
                groups.append(g)
                g = [b]
        groups.append(g)
        top = max(groups, key=len)
        if best is None or len(top) > len(best):
            best = top
    if len(best) < max(GRID_MIN, (len(bs) + 1) // 2):
        return None
    x0s, x1s, n = sorted(b[0] for b in best), sorted(b[2] for b in best), len(best)
    return (x0s[n // 10], x1s[n - 1 - n // 10])


def table_extent(st: dict, boxed: dict, cs=None):
    """[x0, y0, x1, y1] of where a table's columns and rows stand (from its column bands, so a few wrong boxes do not stretch it)."""
    g = _grid_of(st, boxed, cs)
    if not g or not g["band"]:
        return None
    ys = sorted(g["row_y"].values())
    if not ys:
        return None
    return [min(b[0] for b in g["band"].values()), ys[0] - g["h"], max(b[1] for b in g["band"].values()), ys[-1] + g["h"]]


def _grid_of(st: dict, boxed: dict, cs=None):
    if st.get("kind") != "table":
        return None
    roles, spans = st.get("roles") or {}, st.get("spans") or {}
    rows = list(st["rows"])
    wide_row = {r for r in rows if (roles.get(r) or {}).get("wide")
                or sum(1 for v in st["rows"][r].values() if not EMPTY_CELL.match(str(v or ""))) <= 1}
    span_of = {(r, sp["anchor"]): sp["cols"] for r, sps in spans.items() for sp in sps or [] if sp.get("anchor") and sp.get("cols")}
    spanned = {(r, c) for (r, a), cols in span_of.items() for c in cols}

    def hull(parts):
        return [min(b[0] for b in parts), min(b[1] for b in parts), max(b[2] for b in parts), max(b[3] for b in parts)]
    box = {k: hull(c["parts"]) for k, c in boxed.items() if c.get("parts")}
    ordinary = {k: b for k, b in box.items() if k[0] not in wide_row and k not in spanned}
    if len(ordinary) < 2 * GRID_MIN:
        return None
    med = lambda xs: sorted(xs)[len(xs) // 2]          # noqa: E731
    h = med([b[3] - b[1] for b in ordinary.values()])
    w_char = cs[0] if cs else h * 0.6
    band = {}
    for col in {k[1] for k in ordinary}:
        bs = [b for k, b in ordinary.items() if k[1] == col]
        if len(bs) >= GRID_MIN:
            mb = _main_band(bs, w_char)
            if mb:
                band[col] = mb
    by_row = {}
    for (r, c), b in box.items():
        by_row.setdefault(r, []).append((b[1] + b[3]) / 2)
    row_y = {r: med(ys) for r, ys in by_row.items() if len(ys) >= 3}
    return {"rows": rows, "wide_row": wide_row, "span_of": span_of, "spanned": spanned, "box": box, "h": h, "w_char": w_char, "band": band,
            "row_y": row_y, "med": med, "lines": structure.figure_lines(st)}


def off_grid(st: dict, boxed: dict, cs=None, others: list | None = None, region: list | None = None) -> list[tuple[str, str, str]]:
    """Cells of a table boxed outside the grid the other cells make on the page: [(row, col, what)]. A table's ordinary cells stand in
    the band of their column (across) and at the height of their row; a cell that stands in another column's band, at another row's
    height, or inside another table of the page (`others`: their extents) was matched to the same words printed elsewhere (the same
    country in the table beside it or in the other language's column, the same unit in the next column, a figure three rows down).
    A cell that is merely set apart (an indented Total, a heading above the rows, a second level of label) stands in no other cell's
    place and is not listed. Lines printed across the table and rows that do not go down the page (a chart drawn as a table) are left
    out; a cell spanning columns is held to the columns it spans. Geometry only: nothing here knows a book. The agent looks, and moves
    or confirms.
    R117: a box inside another table of the page is named too, whatever the grid says, when it also lies outside its own table: its
    centre outside the table's `region` (Element.region: where it was read from), or, in a column too short for a band, beyond every
    column of the table (tabgencom-fr-1928-p1 pdf 329 left: r001/droits boxed at x 763 on the right table's 'mille fr.', 0 faults
    said). Outside the region alone is not enough: a region is the crop a reading was asked for, often tighter or a part (measured
    on the library: some 3,000 stored boxes outside their region with no other table there)."""
    out = []
    if region and others:
        pad = 2 * (cs[0] if cs else 4.0)
        for (r, c), b in sorted(box_of(boxed).items()):
            mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if region[0] - pad <= mx <= region[2] + pad and region[1] - pad <= my <= region[3] + pad:
                continue
            if any(o[0] <= mx <= o[2] and o[1] <= my <= o[3] for o in others):
                out.append((r, c, f"boxed at x {b[0]:.0f}-{b[2]:.0f}, y {b[1]:.0f}-{b[3]:.0f}, inside another table of the page and outside "
                                  f"its own table's region x {region[0]:.0f}-{region[2]:.0f}, y {region[1]:.0f}-{region[3]:.0f}"))
    named = {(r, c) for r, c, _ in out}
    g = _grid_of(st, boxed, cs)
    if not g:
        return sorted(out)
    rows, box, h, w_char, band, row_y, med = g["rows"], g["box"], g["h"], g["w_char"], g["band"], g["row_y"], g["med"]
    ys = [row_y[r] for r in rows if r in row_y]
    if sum(1 for a, b2 in zip(ys, ys[1:]) if b2 < a - h) > max(1, len(ys) // 10):
        return sorted(out)           # rows that do not go down the page in order: a chart or tree drawn as a table has no grid
    order = {r: i for i, r in enumerate(rows)}

    def in_own_band(r2, c2, b2):
        return c2 not in band or (band[c2][0] - w_char <= (b2[0] + b2[2]) / 2 <= band[c2][1] + w_char)
    col_dy = {}
    for col in {k[1] for k in box}:
        ds = [(b[1] + b[3]) / 2 - row_y[r] for (r, c), b in box.items() if c == col and r in row_y and in_own_band(r, c, b)]
        if len(ds) >= GRID_MIN:
            col_dy[col] = med(ds)

    def local_dy(r, c):              # the column's offset from its rows near this one (a warped scan drifts down the page), from the
        ds = [(b2[1] + b2[3]) / 2 - row_y[r2] for (r2, c2), b2 in box.items()            # neighbours that stand in the column's band
              if c2 == c and r2 != r and r2 in row_y and abs(order[r2] - order[r]) <= 4 and in_own_band(r2, c2, b2)]
        return med(ds) if len(ds) >= 3 else col_dy.get(c)
    for (r, c), b in box.items():
        if r in g["wide_row"] or (r, c) in named:
            continue
        cols = g["span_of"].get((r, c)) or ([c] if (r, c) not in g["spanned"] else None)
        if not cols:
            continue
        own = [band[x] for x in cols if x in band]
        mid_x, mid_y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if own:
            lo, hi = min(x[0] for x in own), max(x[1] for x in own)
            if not lo - w_char <= mid_x <= hi + w_char and (b[2] < lo or b[0] > hi or b[2] - b[0] < 1.5 * (hi - lo)):
                other = next((x for x, bd in band.items() if x not in cols and bd[0] <= mid_x <= bd[1] and not lo <= (bd[0] + bd[1]) / 2 <= hi),
                             None)                       # it stands in another column's place,
                beside = next((o for o in others or [] if o[0] <= mid_x <= o[2] and o[1] <= mid_y <= o[3]), None) \
                    if (b[2] < lo or b[0] > hi) and not other else None                  # or inside another table of the page
                if other or beside:
                    out.append((r, c, f"boxed at x {b[0]:.0f}-{b[2]:.0f}, " + (f"where column {other} stands" if other else "inside another table of the page")
                                + f"; its own column stands at {lo:.0f}-{hi:.0f}"))
                    continue
        elif band:
            # its column has too few cells for a band (a droits column printed on the totals only): beyond every column of its table
            # and inside another table of the page (R117)
            tx0, tx1 = min(x[0] for x in band.values()), max(x[1] for x in band.values())
            if b[0] > tx1 + 2 * w_char or b[2] < tx0 - 2 * w_char:
                if any(o[0] <= mid_x <= o[2] and o[1] <= mid_y <= o[3] for o in others or []):
                    out.append((r, c, f"boxed at x {b[0]:.0f}-{b[2]:.0f}, inside another table of the page, beyond every column of its own "
                                      f"(x {tx0:.0f}-{tx1:.0f})"))
                    continue
        dy = local_dy(r, c) if r in row_y and c in col_dy else None
        if dy is not None and abs((mid_y - row_y[r]) - dy) > 1.5 * h:
            at = next((r2 for r2, y2 in row_y.items() if r2 != r and abs(mid_y - (y2 + dy)) < 0.5 * h), None)
            if at and at in g["lines"].get((r, c), ()):
                continue                                # printed once for several lines, at their middle: beside its own lines
            if at:                                      # it stands at another row's height (its column's offset near here allowed)
                out.append((r, c, f"boxed at y {b[1]:.0f}-{b[3]:.0f}, where row {at} stands; the rest of its own row stands at y {row_y[r]:.0f}"))
    return sorted(out)


def box_of(boxed: dict) -> dict:
    """{(row, col): the box around a boxed cell's parts}."""
    return {k: [min(b[0] for b in c["parts"]), min(b[1] for b in c["parts"]), max(b[2] for b in c["parts"]), max(b[3] for b in c["parts"])]
            for k, c in boxed.items() if c.get("parts")}


def _boxed_cells(el: Element, st: dict) -> dict:
    side = load(el, st)
    out = {}
    for c in (side or {}).get("cells") or []:
        if side.get("stale"):
            break
        if c.get("box") and c.get("status") != "no_token":
            out[(c["row"], c["col"])] = {"parts": [c["box"]]}
    for (r, k), hb in agent_boxes(el, st).items():
        out[(r, k)] = {"parts": hb.get("parts") or [hb["box"]]}
    return out


def other_tables(el: Element) -> list:
    """The extents of the other tables on the element's page (where a cell of this one may have been matched by mistake)."""
    from .element import all_elements
    out = []
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element:
            continue
        try:
            st = o.state()
            if st.get("kind") != "table" or not st["rows"] or st.get("retired"):
                continue
            ext = table_extent(st, _boxed_cells(o, st), char_size(o.ref.slug, o.ref.page))
            if ext:
                # its printed head is part of it: the head cells traced on the page (words, a crop or a hand), not the guessed slots
                # (judge 9cfa on R117: tabgencom-fr-1928-p1 pdf 329, the right table's units line at y 145 lay above its rows' extent,
                # so the left's r001/droits boxed on it was not seen inside another table)
                side = load(o, st)
                hb = [h["box"] for h in (side or {}).get("header") or []
                      if not (side or {}).get("stale") and h.get("box") and h.get("how") in ("token", "crop", "agent")]
                if hb:
                    ext = [min([ext[0]] + [b[0] for b in hb]), min([ext[1]] + [b[1] for b in hb]),
                           max([ext[2]] + [b[2] for b in hb]), max([ext[3]] + [b[3] for b in hb])]
            if not ext:
                # changed since it was pinned (a stale sidecar): its last known place; never pinned: the region it was read from,
                # an import's the readings' it rebuilds (R117: tabgencom-fr-1928-p1 pdf 329 right, both its pin and its base silent)
                side = lib.read_json(sidecar_path(o)) if sidecar_path(o).exists() else None
                ext = (hull(side) if side and side.get("cells") and side.get("kind") != "text" else None) or o.region(st)[0]
            if ext:
                out.append(ext)
        except Exception:          # noqa: BLE001
            continue
    return out


TABLE_COVER = 0.8          # a block's box covers a table of the page when it holds this share of the table's extent,
TABLE_FILL = 0.5           # and the table fills this share of the block's box (a head boxed over a whole page is not the table there)


def table_blocks(el: Element, st: dict, boxed: dict) -> set:
    """The blocks of a text that stand for a table printed on the page, whose box is that table's extent and not text boxed too large:
    the reading's (or an agent's) role `table` or a part of the page that is a table, a text that says so ('→ table: part t01'), or a
    box that covers a table element of the page and is mostly that table, in a text read as the page's blocks (fao-crops-1952 notes
    p188: the tung table held as t01, its block's text its head's words; censo-ejidal p19 b002). Not by its box in a text read line by
    line (a page's head, its footnotes): a line boxed over a table is the fault the too-large check is for (tabgencom pdf 358, a
    one-line footnote traced over the page). Never from the words alone: a block of '|' lines is not taken for a table."""
    if st.get("kind") != "text":
        return set()
    out, by_blocks = set(), False
    try:
        from . import blocks as _B
        base = el.reading(st["base"]) if st.get("base") else {}
        said, by_blocks = _B.build_said(st, base), _B.is_blocks_reading(base)
    except Exception:          # noqa: BLE001  (no reading to say how the page is built)
        said = {}
    tables, parts = [], set()
    try:
        from .element import all_elements
        for o in all_elements(el.ref.slug, pages={el.ref.page}):
            if o.ref.element == el.ref.element:
                continue
            ost = o.state()
            if ost.get("kind") != "table" or ost.get("retired"):
                continue
            parts.add(str(o.ref))
            side = load(o, ost)
            h = (hull(side) if side and not side.get("stale") and side.get("cells") else None) \
                or o.region(ost)[0]
            if h and h[2] > h[0] and h[3] > h[1]:
                tables.append(h)
    except Exception:          # noqa: BLE001
        pass

    def area(b):
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    for (r, k), c in boxed.items():
        x = said.get(r) or {}
        if x.get("role") == "table" or str(x.get("part") or "") in parts:
            out.add(r)
            continue
        if str((st["rows"].get(r) or {}).get(k) or "").lstrip().startswith("→ table:"):
            out.add(r)
            continue
        ps = c.get("parts") or []
        if not ps or not by_blocks:
            continue
        b = [min(p[0] for p in ps), min(p[1] for p in ps), max(p[2] for p in ps), max(p[3] for p in ps)]
        for t in tables:
            inter = [max(b[0], t[0]), max(b[1], t[1]), min(b[2], t[2]), min(b[3], t[3])]
            if area(t) and area(inter) >= TABLE_COVER * area(t) and area(t) >= TABLE_FILL * area(b):
                out.add(r)
                break
    return out


def reviews_standing(el: Element, st: dict) -> list[dict]:
    """The reviews of the boxes that can still stand for them: made at this version, or at an earlier one when all that changed the
    element since is the correction of cells (`correct`: a label or a figure typed again is printed where it was, and the pin carries
    its boxes over, `_carry`). Whether a review stands is then told by the boxes it looked at (its fingerprint against the boxes of
    now, `placement`): a correction that moves no box lapses no review."""
    from .element import CHANGING
    evs = el.events()
    reviews = [e for e in evs if e["event"] == "placement_reviewed" and isinstance(e.get("version"), int)
               and e["version"] <= st["version"]]
    if not reviews or reviews[-1]["version"] == st["version"]:
        return [e for e in reviews if e["version"] == st["version"]]
    changing = [e for e in evs if e["event"] in CHANGING]
    return [e for e in reviews if all(x["event"] == "correct" for x in changing[e["version"]:st["version"]])]


def placement(el: Element, char: dict | None = None) -> dict:
    """Where every non-empty cell of an element stands: boxed (and how), said why not, or neither; boxes on the page; boxes far too
    small for their text; and whether the boxes as they are now were drawn on the scan and reviewed. The proof of review is in the
    element's own record (the review carries the fingerprint of the boxes it looked at), so it holds on any machine.
    `char`: a dict kept by a caller that asks for several elements of a page, so the page's character size is measured once."""
    st = el.state()
    side = load(el, st)
    boxed, why_not, missing, off, pictures_missing = {}, unplaced_reasons(el, st), [], [], []
    for c in (side or {}).get("cells") or []:
        if side.get("stale"):
            break
        if c.get("box") and c.get("how") in ("token", "crop", "ink", "agent", "reading", "grid") \
                and (c.get("how") in ("agent", "reading") or c.get("status") != "no_token") \
                and not (c.get("how") == "grid" and c.get("status") in ("no_token", None)):
            boxed[(c["row"], c["col"])] = {**c, "parts": [c["box"]]}
    hand = agent_boxes(el, st)
    for (r, k), h in hand.items():
        boxed[(r, k)] = {"row": r, "col": k, "box": h["box"], "how": "agent", "parts": h.get("parts") or [h["box"]]}
    hand = dict(hand)
    for k, v in _picture_boxes(el, st).items():          # a cell's own box and its pictures' boxes come from separate records
        hand[k] = {**(hand.get(k) or {}), **v}
    for rid, cells in st["rows"].items():
        for col, v in cells.items():
            if EMPTY_CELL.match(str(v or "")):
                continue
            c = boxed.get((rid, col))
            k = pictures_in(v)
            if c and k and len((hand.get((rid, col)) or {}).get("figures") or []) != k and (rid, col) not in why_not:
                pictures_missing.append(f"{rid}/{col} ({k} picture{'s' if k > 1 else ''} in its text, not all with an id and a box)")
            if c:
                for b in c["parts"]:
                    if not (len(b) == 4 and 0 <= b[0] < b[2] <= 1000 and 0 <= b[1] < b[3] <= 1000):
                        off.append(f"{rid}/{col} {b}")
            elif (rid, col) not in why_not:
                missing.append(f"{rid}/{col}")
    est = {f"{c['row']}/{c['col']}": approx_why(c) for c in (side or {}).get("cells") or [] if not (side or {}).get("stale") and approx_why(c)}
    from . import refresh as _R
    if side and not side.get("stale") and _R.gathers_on(el.ref.slug):
        for l in side.get("labels") or []:
            k = (l["row"], LABEL_KEY + l["gather"])
            if not l.get("box") and k not in why_not:
                missing.append(f"{l['row']}/{LABEL_KEY}{l['gather']} (the label '{l['text']}' held over {l['gather']})")
    reviews = reviews_standing(el, st)
    pk = (el.ref.slug, el.ref.page)
    if char is not None and pk not in char:
        char[pk] = char_size(*pk)
    cs = (char[pk] if char is not None else char_size(*pk)) or next((tuple(e["char_size"]) for e in reversed(reviews) if e.get("char_size")), None)
    suspect = []
    tables_here = table_blocks(el, st, boxed)
    for (r, k), c in boxed.items():
        if str((st["rows"].get(r) or {}).get(k) or "").strip() == "▦":
            continue                # a block standing for another part of the page (a table in a column of text): its box is that part's extent
        n = text_chars((st["rows"].get(r) or {}).get(k))
        sh = too_small(n, c["parts"], cs)
        if sh is not None and not (hand.get((r, k)) or {}).get("confirmed"):
            suspect.append(f"{r}/{k} ({n} characters in {sh:.0%} of the area they need)")
        if c.get("short") and c.get("how") in ("token", "crop"):
            # the trace found fewer glyphs in the word's box than the figure's digits and no digit group to its left completing them
            # (widen_short): a figure boxed on part of its print does not pass as boxed whole
            suspect.append(f"{r}/{k} (its word's box holds {c['short']}: part of the figure? box it whole: --box … --fit)")
        # a text boxed far beyond what it needs (a one-line head boxed over half the page); a block that stands for a table printed
        # there is measured like '▦': its box is the table's extent (fao-crops-1952 notes p188, censo-ejidal p19)
        big = None if r in tables_here else too_large(n, c["parts"], cs, str((st["rows"].get(r) or {}).get(k) or ""))
        if big is not None and not (hand.get((r, k)) or {}).get("confirmed"):
            suspect.append(f"{r}/{k} ({n} characters in {big:.0f} times the area they need, {big_lines(c['parts'], cs):.0f} lines high)")
    # a hand box fitted on part of its figure (the '8' of '8 645', fao-crops-1952 p201): fitted before fit_box refused such a box
    for (r, k), why in narrow_fits(el, st, side).items():
        suspect.append(f"{r}/{k} (its hand box fitted with --fit is {why}: part of the figure? draw it round the whole figure: --box … --fit)")
    for r, k, what in off_grid(st, boxed, cs, other_tables(el) if st.get("kind") == "table" else None,
                               el.region(st)[0] if st.get("kind") == "table" else None):
        if not (hand.get((r, k)) or {}).get("confirmed"):
            suspect.append(f"{r}/{k} ({what}: matched to the same words elsewhere?)")
    elsewhere = []          # said, not refused: a box drawn by hand, and where the print's own words spell that text. The agent judges.
    try:
        if st.get("kind") == "text" and st["columns"]:
            from . import lines as _L
            tc = st["columns"][-1]["id"]
            for r, bl in (_L.view(el, st).get("blocks") or {}).items():
                bw, hb = bl.get("by_words"), bl.get("box")
                if bw and hb and (min(hb[2], bw[2]) <= max(hb[0], bw[0]) or min(hb[3], bw[3]) <= max(hb[1], bw[1])):
                    elsewhere.append(f"{r}/{tc}: drawn by hand at {[round(v) for v in hb]}; the print's words spell it at {[round(v) for v in bw]}")
    except Exception:          # noqa: BLE001
        pass
    if st.get("kind") == "table" and not (side or {}).get("stale"):
        # R118: a printed line whose words this table holds (its head, or one row's cells) boxed away from their print is this table's
        # box fault, for the pin and the agents (coverage `misboxed`), never a line for a person (tabgencom-fr-1928-p1 pdf 311 left:
        # the top head placed by estimate at y 75-124, printed at y 67-74). A cell confirmed where it is boxed is not named.
        from . import coverage as _C
        mine = str(el.ref) + "/"
        for u, w in [(u, w) for u in _C.misboxed(el.ref.slug, el.ref.page, str(el.ref)) for w in u.get("held_by") or [u["by"]]
                     if str(w).startswith(mine)]:
            r, k = str(w)[len(mine):].split("/", 1)
            if (r, k) in _C.confirmed_cells(el, st, side):
                continue
            b = u["box"]
            suspect.append(f"{r}/{k} (its words are printed at x {b[0]:.0f}-{b[2]:.0f}, y {b[1]:.0f}-{b[3]:.0f} in the line "
                           f"'{str(u['text'])[:60]}', and its box is elsewhere: box it where it is printed)")
    for what in outside_table(el, st, boxed, side):         # R66: a table's box standing in a block of running text
        if not any(x.startswith(what.split(" (")[0] + " (") for x in suspect) and \
                not ({**hand, **agent_boxes(el, st, header=True, side=side)}.get(tuple(what.split(" (")[0].split(" '")[0].split("/", 1))) or {}).get("confirmed"):
            suspect.append(what)
    fp = _fp([[r, k, c["parts"], (hand.get((r, k)) or {}).get("figures")] for (r, k), c in boxed.items()]
             + [[r, k, w] for (r, k), w in why_not.items() if (r, k) not in boxed])      # a cell boxed since is no longer "no box, because …"
    reviewed = bool(reviews) and reviews[-1].get("boxes") == fp
    from . import track          # the views of these boxes, not the book's whole views file (it grows with every look at any page)
    views = track.value(views_of, el.ref.slug, str(el.ref), fp)
    try:
        from . import pictures as PX
        pictures_off = PX.box_problems(el, st) if any(PICTURE in str(v or "") for cs_ in st["rows"].values() for v in cs_.values()) else []
    except Exception:          # noqa: BLE001  (no scan here: the ink cannot be looked at)
        pictures_off = []
    header_small = []      # R78: a head's cell boxed in part (one letter of a head printed upright, one line of two): said, not refused
    col_ids = {c["id"] for c in st.get("columns") or []}
    for hc in (side or {}).get("header") or []:
        if side.get("stale") or not hc.get("box") or hc.get("how") not in ("token", "crop", "agent") or hc.get("confirmed"):
            continue
        if hc.get("source") == "names" and str(hc.get("text") or "") in col_ids:
            continue                # no head recorded: the text is a column's id, not what is printed, so its letters say nothing
        n = text_chars(hc.get("text"))
        sh = too_small(n, [hc["box"]], cs)
        if sh is not None:
            header_small.append({"key": side_header_key(hc, st, side), "text": str(hc.get("text"))[:60], "box": hc["box"],
                                 "said": f"header/{side_header_key(hc, st, side)} '{str(hc.get('text'))[:30]}' ({n} characters in "
                                         f"{sh:.0%} of the area they need: a head printed upright or on two lines boxed in part?)"})
    return {"boxed": len(boxed), "unplaced": len(why_not), "missing": missing, "estimated": {m: est[m] for m in missing if m in est}, "off_page": off, "suspect": suspect, "header_small": header_small,
            "pictures_missing": pictures_missing, "pictures_off": pictures_off, "elsewhere": elsewhere,
            "reviewed": reviewed, "viewed": bool(views), "measured": cs is not None or not boxed or ocr_found_too_few(*pk), "char_size": cs, "fp": fp,
            "stale": bool(side and side.get("stale")), "pinned": side is not None}


ALIKE_RATIO = 0.8          # two names alike enough to be taken one for the other (measured on every bilingual table: docs/pin-notes.md)


def alike(a: str, b: str) -> bool:
    """Two cells' words the trace can take one for the other: the same after folding case and accents, or nearly so. A name and its
    translation in a bilingual table ('Jordan' 'Jordanie', 'Algeria' 'Algérie', 'Uganda' 'Ouganda'): a likeness ratio of ALIKE_RATIO
    or more (difflib), or one stem and short endings ('Cyrenaica' 'Cyrénaïque', 'Italy' 'Italie', 'ASIA' 'ASIE': a common start of
    three letters or more, longer than either ending, endings of four letters or fewer)."""
    import difflib
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return False
    if fa == fb:
        return True
    p = 0
    while p < min(len(fa), len(fb)) and fa[p] == fb[p]:
        p += 1
    ra, rb = len(fa) - p, len(fb) - p
    if p >= 3 and p >= max(ra, rb) + 1 and max(ra, rb) <= 4:
        return True
    return difflib.SequenceMatcher(None, fa, fb, autojunk=False).ratio() >= ALIKE_RATIO


def uncross(cells: list[dict], st: dict) -> int:
    """Two columns of one row that print the same or alike words (a bilingual table: 'EUROPE' in the English column and in the French
    one; 'Jordan' and 'Jordanie') each take the occurrence printed in their own column. The words alone cannot tell them apart (the
    match allows a misread letter), so the first column took whichever it met; where the two boxes stand crossed against where the
    rest of each column stands, they are exchanged. Alike but not the same: only two cells of words (status text). Returns how many
    rows."""
    import statistics
    by = {(c["row"], c["col"]): c for c in cells if c.get("box") and c.get("how") == "token"}
    xs: dict = {}
    for (r, k), c in by.items():
        xs.setdefault(k, []).append((c["box"][0] + c["box"][2]) / 2)
    med = {k: statistics.median(v) for k, v in xs.items() if len(v) >= 5}
    n = 0
    for r, vals in st["rows"].items():
        ks = [k for k in vals if (r, k) in by and k in med and fold(vals[k]) and not re.fullmatch(r"[\d.,\s()\-]*", str(vals[k]))]
        for i, a in enumerate(ks):
            for b in ks[i + 1:]:
                ca, cb = by[(r, a)], by[(r, b)]
                if fold(vals[a]) != fold(vals[b]) and not (ca.get("status") == cb.get("status") == "text" and alike(vals[a], vals[b])):
                    continue
                xa, xb = (ca["box"][0] + ca["box"][2]) / 2, (cb["box"][0] + cb["box"][2]) / 2
                if abs(xa - med[b]) + abs(xb - med[a]) + 20 < abs(xa - med[a]) + abs(xb - med[b]):
                    for f in ("box", "token", "conf", "engines", "status", "tight", "apart"):
                        va, vb = ca.get(f), cb.get(f)
                        for c, v in ((ca, vb), (cb, va)):
                            if v is None:
                                c.pop(f, None)
                            else:
                                c[f] = v
                    n += 1
    return n


def outside_table(el: Element, st: dict, boxed: dict, side: dict | None) -> list[str]:
    """R66, a second witness for wrong matches: the page's layout (`dig-a layout`, a model that sees blocks, not words). When most of
    a table's boxes stand in what the layout sees as a table, a box of it (a cell, or a printed header cell) that stands in a block
    of running text outside every table is suspect: its words were found where the text prints them too ('of food' in the paragraph
    above 'Tons Yearly of Food'). Nothing is said when the page has no layout or the layout does not see this table."""
    if st.get("kind") != "table" or not boxed:
        return []
    regs = words.regions(el.ref.slug, el.ref.page)
    tabs = [r["box"] for r in regs if str(r.get("label")) == "table"]
    text = [r for r in regs if str(r.get("label")) in ("text", "paragraph_title", "doc_title", "content", "abstract", "footnote", "vision_footnote")]
    if not tabs or not text:
        return []

    def centre(b):
        return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    def within(b, r, pad=0.0):
        x, y = centre(b)
        return r[0] - pad <= x <= r[2] + pad and r[1] - pad <= y <= r[3] + pad
    cells = [(f"{r}/{k}", c["parts"][0], (hand_confirmed := False)) for (r, k), c in boxed.items() if c.get("how") != "grid" and c.get("parts")]
    inside = sum(1 for _, b, _ in cells if any(within(b, t, 4) for t in tabs))
    if not cells or inside < 0.6 * len(cells):
        return []                                       # the layout does not see this table as one: it is no witness here
    out, theirs = [], None
    own = [t for t in tabs if sum(1 for _, b, _ in cells if within(b, t, 4)) >= 0.2 * len(cells)]       # the table region(s) this table is printed in
    heads = [((f"header/{side_header_key(h, st, side)}" if h.get("cols") else "header") + f" '{str(h.get('text'))[:30]}'", h["box"])
             for h in (side or {}).get("header") or []
             if h.get("box") and h.get("how") not in ("grid", None) and not (side or {}).get("stale")]
    pitch = float((side or {}).get("pitch") or 10.0)

    def far(b):
        """More than three lines from the table's own region: a heading printed just above a table is part of it, whatever the layout calls it."""
        x, y = centre(b)
        return all(max(t[0] - x, x - t[2], t[1] - y, y - t[3], 0) > 3 * pitch for t in own)
    for name, b in [(n, b) for n, b, _ in cells] + heads:
        if any(within(b, t, 4) for t in own) or not far(b):
            continue
        if any(within(b, t) for t in tabs):
            if theirs is None:                  # the layout's table regions that hold another table of the page (most of its boxes)
                theirs = []
                from .element import all_elements
                for o in all_elements(el.ref.slug, pages={el.ref.page}):
                    if o.ref.element == el.ref.element:
                        continue
                    try:
                        ost = o.state()
                        if ost.get("kind") != "table" or ost.get("retired"):
                            continue
                        ob = [c["parts"][0] for c in _boxed_cells(o, ost).values()]
                    except Exception:          # noqa: BLE001
                        continue
                    theirs += [t for t in tabs if ob and sum(1 for x in ob if within(x, t, 4)) >= 0.5 * len(ob)]
            if any(within(b, t) for t in theirs):
                out.append(f"{name} (stands in another table of the page, as its layout sees it: matched to the same words elsewhere?)")
        elif any(within(b, r["box"]) for r in text):
            out.append(f"{name} (stands in a block of running text outside the table, as the page's layout sees it: matched to the same words elsewhere?)")
    return out


def _picture_boxes(el: Element, st: dict) -> dict:
    """Cells whose inline pictures all have a record with a box: {(row, col): {"figures": [box…], "pictures": [record…]}}."""
    from . import pictures as PX
    out = {}
    for key, rs in PX.index(el, st).items():
        if key[0] == "lost" or not rs or None in rs or rs[0].get("whole"):
            continue
        out[key] = {"figures": [r["box"] for r in rs], "pictures": rs}
    return out


def set_pictures(el: Element, row: str, col: str, boxes: list, by: str, src: str | None = None) -> list[dict]:
    """The pictures printed inside a cell's text (▣), in order: each gets (or keeps) an id in the book's picture register, with its box
    and, when given ({"box", "shows", "corresponds"}), what it shows and what it corresponds to (R62)."""
    from . import pictures as PX
    st = el.state()
    if row not in st["rows"] or col not in st["rows"][row]:
        raise lib.DigaError(f"{el.ref} has no cell {row}/{col}")
    k = pictures_in(st["rows"][row][col])
    if len(boxes) != k:
        raise lib.DigaError(f"{el.ref}/{row}/{col} holds {k} picture{'s' if k != 1 else ''} (▣) in its text, not {len(boxes)}")
    out = []
    for i, b in enumerate(boxes):
        d = b if isinstance(b, dict) else {"box": b}
        out.append(PX.add(el, row, col, i, [float(x) for x in d["box"]], by, shows=d.get("shows"), corresponds=d.get("corresponds"), src=src,
                          pid=d.get("id")))
    return out


def record_view(el: Element) -> None:
    """`dig-a view REF --cells` drew this element's boxes as they are now (their fingerprint): a review may follow."""
    fp = placement(el)["fp"]
    lib.append_jsonl(views_path(el.ref.slug), lambda ex: {"ref": str(el.ref), "boxes": fp, "at": lib.now()})


def review_placement(el: Element, note: str, by: str) -> dict:
    """The agent says it looked at the element's boxes on the page (`dig-a view REF --cells` drew them as they are now) and what it saw.
    The review keeps the fingerprint of those boxes and the character size the size check used: it stands until a box changes."""
    if not (note or "").strip():
        raise lib.DigaError("say what you looked at and what you found (--reviewed \"…\")")
    pl = placement(el)
    if pl["missing"]:
        raise lib.DigaError(f"{el.ref}: {len(pl['missing'])} cells have neither a box nor a reason ({', '.join(pl['missing'][:8])}…): "
                             "box them (dig-a pin REF --from-file, or REF/ROW/COL --box) or say why not, then review")
    if pl.get("pictures_off"):
        raise lib.DigaError(f"{el.ref}: picture boxes that do not fit their ink: {'; '.join(pl['pictures_off'][:4])}: fix them "
                             "(a --from-file entry's \"figures\" with the right boxes)")
    if pl["pictures_missing"]:
        raise lib.DigaError(f"{el.ref}: pictures printed in the text (▣) have no box: {'; '.join(pl['pictures_missing'][:5])}: give each its "
                             "box, in order (\"figures\": [[x0,y0,x1,y1], …] in a --from-file entry), or say why the cell cannot be placed")
    if not pl["viewed"]:
        raise lib.DigaError(f"{el.ref}: its boxes as they are now were not drawn on the scan: dig-a view {el.ref} --cells (the picture "
                             "it writes is what you review), then --reviewed")
    if not pl["measured"]:
        raise lib.DigaError(f"{el.ref}: the page's character size is unknown (no OCR words), so box sizes cannot be checked: "
                             f"dig-a ocr {el.ref.slug} {el.ref.page}, then review")
    if pl["suspect"]:
        # each is said as what it is: too small, too large, or matched to the same words elsewhere (Mappas c040: a label 15 lines
        # high was called 'far too small')
        raise lib.DigaError(f"{el.ref}: {len(pl['suspect'])} boxes that do not fit their text ({'; '.join(pl['suspect'][:4])}): fix them "
                             "(dig-a pin REF --from-file; a text printed in pieces takes \"boxes\": [[…], […]]), or confirm one that is "
                             "right with \"confirmed\": \"why\"")
    # no character size where nothing is boxed on a page with no OCR words (every cell a null box with its reason): nothing was measured
    # by it, and None is recorded (iia-1938-39 pdf 416 c039: list(None) raised a TypeError)
    return el._append("placement_reviewed", by, version=el.state()["version"], note=note.strip(), boxed=pl["boxed"],
                      unplaced=pl["unplaced"], boxes=pl["fp"], char_size=list(pl["char_size"]) if pl["char_size"] else None)


def fit_run(bl: list, hd: float, wd: float, n: int, keyed: bool = False) -> tuple[list, list]:
    """The glyphs of a figure among the glyph boxes `bl` of a rough box (left to right): the rightmost run of glyphs close together
    (under GROUP_GAP figure heights apart), as for `look_short`; then, where the cell has a footnote key set aside (`keyed`), a raised
    glyph at its left end left out (a key printed close before the figure, '12) 3766', fao-crops-1952 p25; only there: an old-style 1
    stands as high above the descenders' bottoms, Mulhall '1,694'); then, for a figure of `n` glyphs printed in digit groups ('1 130',
    '12 345': the gap before its last group is wider than its digits', fao-crops-1952 p54 '3 190' fitted on '190'), the groups to its
    left while the glyphs ask for them (grow_left). Returns (the rightmost run as found, the figure's glyphs)."""
    run = []
    for b in reversed(bl):
        if run and run[0][0] - (b[0] + b[2]) > GROUP_GAP * hd:
            break
        run.insert(0, b)
    first = list(run)
    while keyed and len(run) > 1 and raised(run[0], min(b[1] + b[3] for b in run[1:]), statistics.median(b[3] for b in run[1:]), hd):
        run.pop(0)
    return first, (grow_left(bl, run, n, hd, wd) if n and run else run)


def fit_box(el: Element, side: dict, row: str, col: str, rough: list[float]) -> tuple[list[float], dict]:
    """A hand box made tight (c009): the glyph-sized ink inside the rough box an agent drew round a figure (permille), the rightmost run
    of glyphs close together, as for `look_short`; checked against the settled value (about one glyph a digit, as wide as that many of
    the page's digits). Returns (box, fit) or DigaError saying why (no ink, glyphs or width far off)."""
    st = el.state()
    d = dg(main_fig((st["rows"].get(row) or {}).get(col) or ""))
    dq = re.sub(r"[^\d?]", "", main_fig((st["rows"].get(row) or {}).get(col) or ""))      # with its unread digits ('?'): printed glyphs too
    g = _page_gray(el.ref.slug, el.ref.page, 300)
    if g is None:
        raise lib.DigaError("the page cannot be rendered here (no pymupdf/numpy)")
    Hp, Wp = g.shape
    tr = [c for c in side["cells"] if c["status"] == "traced" and c.get("how") in ("token", "crop") and c.get("box") and dg(c.get("token") or "")]
    if not tr:
        raise lib.DigaError("no traced figure on the page to measure a figure's height by: give the box as it is, without --fit")
    hd = statistics.median(c["box"][3] - c["box"][1] for c in tr) / 1000 * Hp
    px = (max(0, int(rough[0] / 1000 * Wp)), max(0, int(rough[1] / 1000 * Hp)), min(Wp, int(rough[2] / 1000 * Wp) + 1), min(Hp, int(rough[3] / 1000 * Hp) + 1))
    bl = _ink_blobs(g, px, hd, wide=True)
    try:
        keyed = (row, col) in el.keys(st)
    except Exception:          # noqa: BLE001  (no base reading to read keys from: nothing set aside)
        keyed = False
    wd = statistics.median((c["box"][2] - c["box"][0]) / len(dg(c["token"])) for c in tr) / 1000 * Wp
    run, grown = fit_run(bl, hd, wd, glyphs_of((st["rows"].get(row) or {}).get(col) or "") if d else 0, keyed)
    if not run:
        raise lib.DigaError(f"no ink of a figure's size in {rough}: look again (dig-a view {el.ref}/{row}/{col} --cells) or give the box without --fit")
    ng = glyphs(on_line(grown), wd)
    fit = {"from": "hand", "glyphs": ng, "digits": len(d)}
    if grown and grown[0][0] < run[0][0]:
        fit["groups"] = "taken to the left"
    run = grown
    ux0, uy0 = min(b[0] for b in run), min(b[1] for b in run)
    ux1, uy1 = max(b[0] + b[2] for b in run), max(b[1] + b[3] for b in run)
    if d and (ng > len(dq) + 2 or ng < max(1, len(dq) - 2)):
        raise lib.DigaError(f"{ng} glyphs in that box for the {len(dq)} digits of {dq}: draw it round that figure alone")
    if d and keyed and ng > glyphs_of((st["rows"].get(row) or {}).get(col) or "") and any(b[2] > 1.5 * hd for b in run):
        # a key printed against the figure, its last glyph one piece of ink with the first digits (fao-crops-1952 p25 '14,15)827'):
        # the wide piece cannot be cut here (a glyph too many from anything else, a broken rule beside '368' at iia p413, passes as before)
        raise lib.DigaError(f"{ng} glyphs in that box for the {len(d)} digits of {d}, its key set aside: the key's ink touches the "
                             "figure: give the box round the figure alone, without --fit")
    out = [round(ux0 / Wp * 1000, 1), round(uy0 / Hp * 1000, 1), round(ux1 / Wp * 1000, 1), round(uy1 / Hp * 1000, 1)]
    cut = cut_by_box(g, run, px, hd, keyed, row_boxes(side, row, col, Wp, Hp, st), wd)
    if d and cut:
        # a box from the column's median x-range, or from an OCR word that merged two cells, can leave a figure's leading digit
        # outside and still hold as many glyphs as the figure has digits (a neighbour's taken in): a look through it reads another figure
        raise lib.DigaError(f"the box cuts a figure ({cut}): draw it round the whole figure (dig-a view {el.ref}/{row}/{col} --cells); "
                             "a figure printed against its neighbour with no gap: give its box without --fit")
    if d:
        # the box over part of the figure ('8' of '8 645', '30' of '3 065', a '109' for '52.007'): too narrow for its digits at the
        # page's digit width, or fewer glyphs than digits where the width does not hold them either
        why = narrow_why(out, (st["rows"].get(row) or {}).get(col) or "", wd / Wp * 1000, hd / Hp * 1000, ng)
        if why:
            raise lib.DigaError(f"the ink found in {rough} is {why}: part of the figure? draw it round the whole figure "
                                 f"(dig-a view {el.ref}/{row}/{col} --cells); a figure printed in part smaller or raised ('0,03⁵'): "
                                 "give its box without --fit")
    return out, fit


def cut_by_box(g, run: list, px, hd: float, keyed: bool = False, others: list | None = None, wd: float | None = None) -> str | None:
    """Does the box `px` (pixels x0, y0, x1, y1 of the grey page `g`) hold the whole figure whose glyphs `run` were found in it? Two
    ways it does not (both with as many glyphs as digits):
    - it takes in another cell's ink: a glyph of the run stands in the box of another cell of the row (`others`: [(name, pixel box,
      its value)]) that holds no more glyphs than that cell's figure prints (`wd`: the page's digit width, to count touching digits);
    - it leaves part of the figure out: a glyph of the run's line outside the box (or that its edge goes through), within GROUP_GAP
      figure heights (`hd` pixels) of the run, the gap within which fit_run joins glyphs into one figure, and in no other cell's box.
    The second needs the row's boxes: in a book of close columns (the next figure 0.3 to 0.5 figure heights away) the gap alone
    cannot tell a digit left out from the neighbour's first. Which, where, or None. Not counted: points and commas (low), a raised
    glyph (a footnote key), and on the left a cell's key set aside (`keyed`: '12) 3766', the key's bracket stands close before the
    figure). Ink is looked for in a strip a few figure heights wide on each side, on the run's line."""
    if not run:
        return None
    H, W = g.shape
    top, bot = min(b[1] for b in run), max(b[1] + b[3] for b in run)
    x0, x1 = min(b[0] for b in run), max(b[0] + b[2] for b in run)
    reach, tol = GROUP_GAP * hd, max(2.0, 0.12 * hd)      # tol: a glyph's edge as two thresholds find it
    lo_x, hi_x = max(0, int(x0 - reach - 2 * hd)), min(W, int(x1 + reach + 2 * hd))
    bl = _ink_blobs(g, (lo_x, max(0, int(top - 0.4 * hd)), hi_x, min(H, int(bot + 0.4 * hd))), hd, wide=True)
    base, hm = min(b[1] + b[3] for b in run), statistics.median(b[3] for b in run)
    mid = statistics.median(b[1] + b[3] for b in run)

    def holds_own(o, v) -> bool:
        """Does another cell's box hold no more glyphs than its own figure prints? A box wider than its figure (a token of two cells,
        a box drawn over the rule and the next figure's first digit) says nothing of whose a glyph in it is."""
        if v is None:
            return True
        n = glyphs_of(v)
        m = 0.5 * hd           # the page's ground around it: a tight box of bold digits is mostly ink
        ob = _ink_blobs(g, (max(0, int(o[0] - m)), max(0, int(o[1] - m)), min(W, int(o[2] + m) + 1), min(H, int(o[3] + m) + 1)), hd, wide=True)
        ob = [b for b in ob if min(b[0] + b[2], o[2]) - max(b[0], o[0]) >= 0.5 * b[2]]
        return not n or glyphs(on_line(ob), wd) <= n if ob else True

    def owner(b, sure: bool):
        """The other cell whose box the glyph `b` stands in (`sure`: only a box that holds its own figure alone)."""
        for name, o, *v in others or []:
            if min(b[0] + b[2], o[2]) - max(b[0], o[0]) >= 0.5 * b[2] and min(b[1] + b[3], o[3]) - max(b[1], o[1]) >= 0.5 * b[3] \
                    and (not sure or holds_own(o, v[0] if v else None)):
                return name
        return None
    said = []
    for b in bl:
        if min(b[1] + b[3], bot) - max(b[1], top) < 0.5 * b[3] or low(b, mid, hm) or raised(b, base, hm, hd):
            continue
        inside = b[0] >= px[0] - tol and b[0] + b[2] <= px[2] + tol
        in_run = min(b[0] + b[2], x1) - max(b[0], x0) >= 0.5 * b[2]
        if in_run:
            who = owner(b, True)            # a glyph of the figure found claimed by a neighbour: only by a box that holds its own alone
            if who:
                said.append((0, f"the figure found takes in a glyph of {who}'s box"))
            continue
        if inside or owner(b, False):       # ink outside it in any other cell's box is accounted for
            continue
        if b[0] < px[0] - tol and b[0] + b[2] > px[0] + tol:
            said.append((0, "the box's left edge goes through a glyph no other cell is boxed on"))
        elif b[0] < px[2] - tol and b[0] + b[2] > px[2] + tol:
            said.append((0, "the box's right edge goes through a glyph no other cell is boxed on"))
        elif b[0] + b[2] <= x0 + 1 and x0 - (b[0] + b[2]) <= reach and not keyed:
            said.append((x0 - (b[0] + b[2]), f"a glyph {max(0, x0 - (b[0] + b[2])) / hd:.1f} figure heights left of the figure found, "
                                             "outside the box and in no other cell's box: a leading digit left out?"))
        elif b[0] >= x1 - 1 and b[0] - x1 <= reach:
            said.append((b[0] - x1, f"a glyph {max(0, b[0] - x1) / hd:.1f} figure heights right of the figure found, "
                                    "outside the box and in no other cell's box: a last digit left out?"))
    return min(said)[1] if said else None


def row_boxes(side: dict, row: str, col: str, Wp: int, Hp: int, st: dict | None = None) -> list:
    """The boxes of the other cells of `row` on the pin's side, in pixels of a page Wp x Hp: [(row/col, box, value)] (for cut_by_box;
    the value from the element's state `st`, None without it)."""
    vals = (st or {}).get("rows", {}).get(row) or {}
    out = []
    for c in (side or {}).get("cells") or []:
        b = c.get("box")
        if c.get("row") != row or c.get("col") == col or not b or isinstance(b[0], list) or c.get("status") == "blank":
            continue
        out.append((f"{row}/{c['col']}", (b[0] / 1000 * Wp, b[1] / 1000 * Hp, b[2] / 1000 * Wp, b[3] / 1000 * Hp),
                    str(vals[c["col"]]) if st and vals.get(c["col"]) is not None else None))
    return out


NARROW_FIT = 0.6        # a fitted box under this share of its digits' width (fig_width × the page's digit width) is over part of the figure
SHORT_FIT = 0.85        # a fitted box with fewer glyphs than digits passes only when it is at least this share of their width


def fig_width(d: str) -> float:
    """The width of the digits `d` in the page's digits: a '1' half of one (its ink is narrow in most faces: '111' at tabgencom p117)."""
    return sum(0.5 if ch == "1" else 1.0 for ch in d)


FRACTION = re.compile(r"\d+\s*/\s*\d+")


def narrow_why(box: list[float], v: str, wd: float, hd: float, ng: int | None = None) -> str | None:
    """Why a box fitted to the ink of the figure `v` (permille) stands over part of it, or None: its width far under what its digits take
    at the page's digit width `wd` (NARROW_FIT), or, given its glyph count `ng`, fewer glyphs than digits in less than SHORT_FIT of that
    width (touching digits are counted by their width already: glyphs). A fraction's digits are small ('2 1/2' printed '2½', Mulhall
    p141: not of a figure's height, the fit does not find them) and are not counted; a figure printed on several lines ('1928 29/1932-33'
    at iia p349: as many lines as the box is figure heights `hd` high) shares the width among them."""
    m = main_fig(v)
    d = dg(FRACTION.sub("", m))
    if not d or not wd or not hd:
        return None
    w, h = box[2] - box[0], box[3] - box[1]
    lines = max(1, int(h / hd + 0.35))
    need = fig_width(d) * wd / lines
    if w < NARROW_FIT * need:
        return f"{w:.1f} wide where the {len(d)} digits of '{m}' take about {need:.1f}"
    if ng is not None and ng < len(d) and w < SHORT_FIT * need:
        return f"{ng} glyphs, {w:.1f} wide, for the {len(d)} digits of '{m}' (about {need:.1f} wide)"
    return None


def narrow_fits(el: Element, st: dict, side: dict | None) -> dict[tuple, str]:
    """The stored hand boxes made with --fit over part of their figure: {(row, col): why} for the cells whose latest hand box carries a
    fit and is far narrower than the digits of the settled value at the page's digit width, or holds fewer glyphs (as the fit counted
    them) in less than SHORT_FIT of it (narrow_why: censo-ejidal p80 '8 794' fitted on '794', Indisch p327 '10 553' on '10'), by the
    page's traced figures (at least five). Confirmed boxes are left out. A placement fault (`placement`), never moved here."""
    tr = [c for c in (side or {}).get("cells") or [] if c.get("status") == "traced" and c.get("how") in ("token", "crop") and c.get("box")
          and dg(c.get("token") or "")]
    if len(tr) < 5:
        return {}
    hd = statistics.median(c["box"][3] - c["box"][1] for c in tr)
    wd = statistics.median((c["box"][2] - c["box"][0]) / len(dg(c["token"])) for c in tr)
    out = {}
    for (r, k), e in agent_boxes(el, st).items():
        b = e.get("box")
        if not isinstance(e.get("fit"), dict) or "digits" not in e["fit"] or e.get("confirmed") or not b or isinstance(b[0], list):
            continue
        v = (st["rows"].get(r) or {}).get(k) or ""
        ng = e["fit"].get("glyphs") if e["fit"].get("digits") == len(dg(main_fig(v))) else None      # counted for the value as it is
        why = narrow_why(b, v, wd, hd, ng if isinstance(ng, int) else None)
        if why:
            out[(r, k)] = why
    return out


# ---- the reverse direction: printed, held nowhere ----------------------------------------------------------------------

def _siblings(el: Element):
    """What the other live elements of the page hold: their words, their figures, where they are pinned (the hull of their cells) and
    where their figures are (the box around their figure cells traced to a word: these do not depend on how labels were matched)."""
    from .element import all_elements
    fw, fd, hulls, fhulls = set(), set(), [], []
    F = numfmt.of(el.ref.slug, el.ref)
    for o in all_elements(el.ref.slug, pages=[el.ref.page]):
        if o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or working_copy(o.ref.element):
            continue
        for c in ost["columns"]:
            fw.update(w for w in (fold(x) for x in str(c.get("name") or "").split()) if len(w) >= 3)
        for cells in ost["rows"].values():
            for v in cells.values():
                fw.update(w for w in (fold(x) for x in (v or "").split()) if len(w) >= 3 and not w.isdigit())
                if len(dg(v)) >= 3 and isfig(v, F):
                    fd.add(dg(v))
        # its printed head (recorded, or traced by its pin) is its own too: a neighbour's head line '1875 1885 1895' is not a row
        # this table skipped (Mulhall c045, c049, c050: 17 false check:unclaimed lines on pdf 58-60)
        for hc in ost.get("header") or []:
            ht = str(hc.get("text") or "")
            fw.update(w for w in (fold(x) for x in ht.split()) if len(w) >= 3 and not w.isdigit())
            fd.update(dg(x) for x in re.findall(r"\d[\d,.]*", ht) if len(dg(x)) >= 3)
        side = lib.read_json(sidecar_path(o)) if sidecar_path(o).exists() else None
        # a sidecar made before the element's last change (stale) still says where it was printed: its last known place bounds its
        # neighbours as a fresh one does (tabgencom-fr-1928-p1 pdf 329: the right table, corrected after it was pinned, bounded nothing,
        # and the left took the right's 'mille fr.' at x 763 for its droits head line, R117)
        fresh = bool(side) and side.get("version") == ost["version"] and side.get("fp") == fingerprint(ost)
        h = None
        if fresh or (side and side.get("cells") and ost["kind"] == "table"):
            hulls += [hc["box"] for hc in side.get("header") or [] if hc.get("how") == "token" and hc.get("box")]
            h = hull(side)
            if h:
                hulls.append(h)
            fb = [c["box"] for c in side["cells"] if c.get("how") in ("token", "crop", "reading") and c.get("box") and c["status"] in ("traced", "near", "wider")]
            if fb:
                fhulls.append([min(b[0] for b in fb), min(b[1] for b in fb), max(b[2] for b in fb), max(b[3] for b in fb)])
        if not h and not fresh and ost["kind"] == "table":
            # not pinned (yet): the region it was read from stands for its place (Indisch c083: the lower of two stacked tables, pinned
            # after the upper one, had its lines raised as the upper one's unclaimed lines); an import's is the readings' it rebuilds
            b, _ = o.region(ost)
            if b:
                hulls.append(b)
    return fw, fd, hulls, fhulls


def search_region(slug: str, page: int, h: list[float], pitch: float):
    """Where to look for printed lines the element does not hold: the layout regions the pinned cells lie in, joined, and stretched up
    and down to the next region; without a stored layout the hull of the cells with three line pitches above and below."""
    regs = words.regions(slug, page)
    area = (h[2] - h[0]) * (h[3] - h[1]) or 1.0
    inside = []
    for r in regs:
        b = r["box"]
        ov = max(0, min(b[2], h[2]) - max(b[0], h[0])) * max(0, min(b[3], h[3]) - max(b[1], h[1]))
        if ov / area >= 0.25 or ov / max(1.0, (b[2] - b[0]) * (b[3] - b[1])) >= 0.5:
            inside.append(b)
    if not inside:
        return [h[0] - 5, max(0, h[1] - 3 * pitch), h[2] + 5, min(1000, h[3] + 3 * pitch)], "hull of the pinned cells, 3 lines above and below (no layout stored)"
    x0, x1 = min(b[0] for b in inside + [h]), max(b[2] for b in inside + [h])
    y0, y1 = min(b[1] for b in inside + [h]), max(b[3] for b in inside + [h])
    ovx = lambda b: min(b[2], x1) - max(b[0], x0) > 0.5 * min(x1 - x0, b[2] - b[0])
    # a table runs on into the next table region (a page cut in two by a title: French p90 exp holds 86 rows in two regions);
    # titles are crossed, any other region (text, notes, page number) ends it
    for direction in (1, -1):
        probe = sorted((r for r in regs if r["box"] not in inside and ovx(r["box"]) and (r["box"][1] >= y1 - 1 if direction > 0 else r["box"][3] <= y0 + 1)),
                       key=lambda r: r["box"][1] if direction > 0 else -r["box"][3])
        for r in probe:
            if r["label"] == "table":
                x0, x1 = min(x0, r["box"][0]), max(x1, r["box"][2])
                y0, y1 = min(y0, r["box"][1]), max(y1, r["box"][3])
            elif r["label"] not in ("paragraph_title", "figure_title", "doc_title"):
                if direction > 0:
                    y1 = max(y1, r["box"][1])
                else:
                    y0 = min(y0, r["box"][3])
                break
        else:                       # nothing ends it on this side: as far as the page's text area goes
            if direction > 0:
                y1 = 960.0
            else:
                y0 = 50.0
    return [x0 - 5, y0, x1 + 5, y1], "the layout region of the cells, joined to the table regions that follow and precede it"


def group_lines(cand: list[dict], skew: float, H: float) -> list[dict]:
    """Tokens grouped into printed lines by their height (the tilt taken out): [{y, toks}] top to bottom; a word two engines both
    gave at one place is kept once."""
    cand = sorted(cand, key=lambda t: (yc(t) - skew * xc(t), t["box"][0]))
    lines, tol = [], max(H * 0.6, 2.0)
    for t in cand:
        y = yc(t) - skew * xc(t)
        if lines and abs(y - lines[-1]["y"]) < tol:
            ln = lines[-1]
            if not any(u["text"] == t["text"] and abs(xc(u) - xc(t)) < 0.6 * (t["box"][2] - t["box"][0] + 1) for u in ln["toks"]):
                ln["toks"].append(t)
                ln["y"] = (ln["y"] * (len(ln["toks"]) - 1) + y) / len(ln["toks"])
        else:
            lines.append({"y": y, "toks": [t]})
    return lines


def unclaimed(el: Element, st: dict, toks: list[dict], cells: list[dict], pitch: float, skew: float, H: float, reader=None,
              header: list[dict] = ()) -> dict:
    """Word tokens inside the element's region that no settled cell claims, grouped by printed line. A line with figures is a
    candidate skipped row: printed, held nowhere."""
    label_words = set()
    for c in st["columns"]:
        label_words.update(w for w in (fold(x) for x in str(c.get("name") or "").split()) if len(w) >= 2)
    first = st["columns"][0]["id"]
    for cs in st["rows"].values():
        for k, v in cs.items():
            label_words.update(w for w in (fold(x) for x in (v or "").split()) if len(w) >= 2 and (k == first or not w.isdigit()))
    for n in st["notes"]:
        label_words.update(w for w in (fold(x) for x in (n.get("text") or "").split()) if len(w) >= 3)
    label_words |= header_words(header)            # the printed column head is the table's own (trace_header)
    for h in st.get("header") or []:
        label_words.update(w for w in (fold(x) for x in (h.get("text") or "").split()) if len(w) >= 2)
    sw, sd, shulls, _ = _siblings(el)
    claimed = [c["box"] for c in cells if c.get("how") in BOXED] + [h["box"] for h in header if h.get("how") == "token"]
    h = hull({"cells": cells})
    if not h:
        return {"lines": [], "region": None}
    reg, how = search_region(el.ref.slug, el.ref.page, h, pitch)
    # the region stops at a table beside it on the page: above the top of one below, below the bottom of one above (c083)
    for b in shulls:
        if min(b[2], h[2]) - max(b[0], h[0]) <= 0.3 * min(b[2] - b[0], h[2] - h[0]):
            continue                                  # not over the same columns of the page
        if b[1] >= h[3] - 0.5 * pitch:
            reg = [reg[0], reg[1], reg[2], min(reg[3], b[1])]
        elif b[3] <= h[1] + 0.5 * pitch:
            reg = [reg[0], max(reg[1], b[3]), reg[2], reg[3]]

    def in_box(t, b):
        return b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3]
    cand = []
    for t in toks:
        if not t["text"].strip() or not in_box(t, reg) or yc(t) < 50 or yc(t) > 960:
            continue
        if any(in_box(t, [b[0] - 1.5, b[1] - 1.5, b[2] + 1.5, b[3] + 1.5]) for b in claimed) or any(in_box(t, b) for b in shulls):
            continue
        f, d = fold(t["text"]), dg(t["text"])
        if f and f in label_words:
            continue
        if (len(f) >= 3 and f in sw and not d) or (len(d) >= 3 and d in sd):
            continue
        if DASH.match(t["text"]) or len(f) == 0:
            continue
        cand.append(t)
    lines = group_lines(cand, skew, H)
    # row ids by height, to hang a line on the row above it
    rowys: dict[str, list] = {}
    for c in cells:
        if c.get("how") in BOXED:
            rowys.setdefault(c["row"], []).append(yc({"box": c["box"]}) - skew * xc({"box": c["box"]}))
    rowy = sorted(((sum(v) / len(v), r) for r, v in rowys.items()))
    out = []
    for ln in lines:
        ts = sorted(ln["toks"], key=lambda t: t["box"][0])
        clean = clean_figs(ts, numfmt.of(el.ref.slug, el.ref))
        strong = sum(len(d) >= 2 for d in clean) >= 2
        if not (strong or any(len(d) >= 3 for d in clean)):
            continue
        above = [r for y, r in rowy if y <= ln["y"] + 1]
        text = " ".join(t["text"] for t in ts)
        out.append({"text": text[:120], "y": round(ln["y"], 1), "after": above[-1] if above else None,
                    "boxes": [[round(v, 1) for v in t["box"]] for t in ts],
                    "weak": not strong, "key": f"{round(ln['y'] / 3)}:{dg(text)[:24]}", "figs": clean})
    res = {"lines": out, "region": [round(v, 1) for v in reg], "region_how": how}
    if reader is not None and out:
        look_lines(el, st, res, cells, reader, pitch, skew, H, claimed, shulls)
    for l in res["lines"]:
        l.pop("figs", None)
    return res


def clean_figs(ts: list[dict], fmt=None) -> list[str]:
    """The digits of the clean figures among tokens: '026.—BORATE', '5)' (a footnote key), '18go.' (a misread) are not figures."""
    return [dg(t["text"]) for t in ts if numfmt.clean_re(fmt).fullmatch(t["text"].strip().rstrip("."))
            and not _item(t["text"])                                        # an item number (038, 026.), not a figure
            and not (len(dg(t["text"])) >= 3 and len(set(dg(t["text"]))) == 1)]   # 111, 11111: rules and dashes read as ones


def _page_texts(el: Element) -> list[dict]:
    """Every line the page's other live elements hold: tables row by row, text elements paragraph by paragraph (head, notes, prose):
    [{el, row, text (folded), figs}]."""
    from .element import all_elements
    out = []
    F = numfmt.of(el.ref.slug, el.ref)
    for o in all_elements(el.ref.slug, pages={el.ref.page}):
        if o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or working_copy(o.ref.element):
            continue
        for rid, cells in ost["rows"].items():
            vals = [v or "" for v in cells.values()]
            out.append({"el": o.ref.element, "row": rid, "text": fold(" ".join(vals)), "prose": ost["kind"] != "table",
                        "figs": [d for v in vals for d in clean_figs([{"text": w} for w in v.split()], F) if len(d) >= 2]})
        for n in ost["notes"]:
            out.append({"el": o.ref.element, "row": "note", "text": fold(n.get("text") or ""), "figs": [], "prose": True})
    return out


def _text_cover(line: str, text: str) -> set:
    """Which letters of a printed line (folded) a held text spells near one place in it: the longest common run anchors a window of
    the text as long as the line; the letters matched there in order are covered."""
    import difflib
    if not line or not text:
        return set()
    sm = difflib.SequenceMatcher(None, line, text, autojunk=False)
    m = sm.find_longest_match(0, len(line), 0, len(text))
    if m.size < 4:
        return set()
    lo = max(0, m.b - m.a - 3)
    win = text[lo:lo + len(line) + 6]
    sm = difflib.SequenceMatcher(None, line, win, autojunk=False)
    return {b.a + k for b in sm.get_matching_blocks() if b.size >= 3 for k in range(b.size)}


def _text_held(line: str, others: list[dict]) -> tuple[float, list]:
    """The share of a printed line the page's prose (text elements, notes, the running head) spells, and which, in up to three pieces: a
    line read across two printed columns (Mulhall's two-column prose: one line of cL and one of cR side by side) is held by both
    together. Table rows hold a line only by its figures (look_lines), never by its text: French p90 imp lists the same goods as exp, so
    a skipped row of exp ('Autres articles 1.428 1.333') is spelled almost whole by a row of imp with other figures."""
    covs = [(o, _text_cover(line, o["text"])) for o in others if o.get("prose")]
    covs = [c for c in covs if len(c[1]) >= 4]
    got, used = set(), []
    for _ in range(3):
        best = max(covs, key=lambda c: len(c[1] - got), default=None)
        if best is None or len(best[1] - got) < 4:
            break
        got |= best[1]
        used.append(best[0])
    return (len(got) / len(line) if line else 0.0), used


def _holds(figs: list[str], have: list[str]) -> int:
    """How many of the line's figures a list of held figures has (each held figure used once)."""
    pool, n = list(have), 0
    for f in figs:
        if f in pool:
            pool.remove(f)
            n += 1
    return n


def look_lines(el: Element, st: dict, res: dict, cells: list[dict], reader, pitch: float, skew: float, H: float, claimed, shulls) -> None:
    """The second look at unclaimed lines: each line is read again at high dpi across the whole search region, then matched against
    the element's settled cells (near its height, a misread figure of an untraced cell allowed; or one row holding most of its figures),
    the other elements of the page (figures of one row, or the line's text, fuzzy) and the page's running head, page number and
    footnotes. A matched line moves to `held` with what holds it; a line still unmatched stays with `why` (for the viewer and the doubt)."""
    reg = res["region"]
    lines = res["lines"]
    vals = {(r, k): v for r, cs in st["rows"].items() for k, v in cs.items()}
    F = numfmt.of(el.ref.slug, el.ref)
    first = st["columns"][0]["id"]
    own = []          # (y of the cell's line, x0, x1, digits, untraced before the second look, row)
    rowfigs: dict[str, list] = {}
    for c in cells:
        v = vals.get((c["row"], c["col"])) or ""
        if c["col"] == first or not isfig(v, F) or not dg(v):
            continue
        b = c["box"]
        for d in filter(None, (dg(main_fig(v)), apart(v))):     # a bracketed count held apart is printed on the line too
            own.append(((b[1] + b[3]) / 2 - skew * (b[0] + b[2]) / 2, b[0], b[2], d, c.get("was", c["status"]) in LOOKED, c["row"]))
            rowfigs.setdefault(c["row"], []).append(d)
    others = _page_texts(el)
    band = max(0.5 * pitch, 0.7 * H)
    boxes = []
    for l in lines:
        ys = [(b[1] + b[3]) / 2 for b in l["boxes"]]
        cy = sum(ys) / len(ys)
        boxes.append([reg[0], cy - band, reg[2], cy + band])
    reads = reader.read(boxes, white=0.6)
    keep, held = [], []
    for l, got, bx in zip(lines, reads, boxes):
        x0, x1 = min(b[0] for b in l["boxes"]), max(b[2] for b in l["boxes"])
        full, figv = {}, {"page": l["figs"]}
        for en, toks in got.items():
            on = sorted([t for t in toks if abs(yc(t) - skew * xc(t) - l["y"]) < max(2.0, 0.4 * pitch)], key=lambda t: t["box"][0])
            full[en] = on
            mine = [t for t in on if not any(_inside(t, [b[0] - 1.5, b[1] - 1.5, b[2] + 1.5, b[3] + 1.5]) for b in claimed)
                    and not any(_inside(t, b) for b in shulls) and x0 - 2 * H <= xc(t) <= x1 + 2 * H]
            figv[en] = clean_figs(mine, F)
        l["crop"] = {"dpi": reader.dpi, **{en: " ".join(t["text"] for t in ts)[:120] for en, ts in full.items()}}
        why_held = None
        # 1. the element's own cells: a figure at this height in a cell's column, or one row holding most of the line's figures
        for name, fs in figv.items():
            fs = [f for f in fs if len(f) >= 2]
            if not fs:
                continue
            near = [o for o in own if abs(o[0] - l["y"]) < 1.5 * pitch]
            ok = all(any(o[3] == f or (o[4] and len(f) >= 3 and lev1(o[3], f)) for o in near) for f in fs)
            if ok:
                why_held = f"cells of this table near this height hold {' '.join(fs[:4])} (read by {name})"
                break
            if len(fs) >= 2:
                for r, have in rowfigs.items():
                    if _holds(fs, have) >= max(2, -(-2 * len(fs) // 3)):
                        why_held = f"row {r} of this table holds {' '.join(fs[:4])} (read by {name})"
                        break
            if why_held:
                break
        # 2. the page's other elements: one row (or paragraph) holding the line's figures, or spelling the line's text
        if not why_held:
            for name, fs in figv.items():
                fs = [f for f in fs if len(f) >= 2]
                if not fs:
                    continue
                for o in others:
                    if o["figs"] and _holds(fs, o["figs"]) >= (len(fs) if len(fs) <= 2 else max(2, -(-2 * len(fs) // 3))):
                        why_held = f"{o['el']} {o['row']} holds {' '.join(fs[:4])} (read by {name})"
                        break
                if why_held:
                    break
        if not why_held:
            texts = {"page": fold(l["text"]), **{en: fold(" ".join(t["text"] for t in ts)) for en, ts in full.items()}}
            for name, tx in texts.items():
                if len(tx) < 8:
                    continue
                share, used = _text_held(tx, others)
                if share >= 0.8:
                    why_held = f"{' and '.join(o['el'] + ' ' + o['row'] for o in used)} hold{'s' if len(used) == 1 else ''} this text ({name} reading)"
                    break
        # 3. running head, page number, footnote
        if not why_held:
            fs = [f for f in l["figs"] if f]
            if (l["y"] < 75 or l["y"] > 940) and len(fs) <= 2 and all(len(f) <= 4 for f in fs):
                why_held = "a running head or page number (top or bottom of the page)"
            else:
                line_text = next((" ".join(t["text"] for t in ts) for ts in full.values() if ts), l["text"])
                hb = hull({"cells": cells})
                if (hb and l["y"] > hb[3] and re.match(r"^\s*(\(?[0-9]{1,2}\)|[*†‡§]|\(?[a-z]\))\s*\S", line_text)
                        and len(re.findall(r"[^\W\d_]{3,}", line_text)) >= 3):
                    why_held = "a footnote below the table (a note key, then words)"
        if why_held:
            l["held"] = why_held
            held.append(l)
            continue
        # still unmatched: say why it counts
        sure = max((fs for fs in figv.values()), key=lambda fs: sum(len(f) >= 2 for f in fs))
        if not l["weak"] and all(sum(len(f) >= 2 for f in fs) < 2 for en, fs in figv.items() if en != "page" and full.get(en)) and any(full.values()):
            l["weak"] = True          # at high dpi neither engine reads two figures there: words misread as figures
        near_rows = sorted({o[5] for o in own if abs(o[0] - l["y"]) < 1.5 * pitch})
        nf = len([f for f in sure if len(f) >= 2]) or len(sure)
        l["why"] = (f"{nf} figure{'s' if nf != 1 else ''} ({' '.join(sure[:4])}): " +
                    (f"no row near this height holds them (rows {', '.join(near_rows)} do not)" if near_rows else "no row near this height holds them")
                    + "; nothing else on the page holds them either")
        keep.append(l)
    res["lines"] = keep
    res["held"] = [{k: l[k] for k in ("text", "y", "key", "held", "boxes", "weak")} for l in held]


def page_figures(slug: str, page: int) -> dict | None:
    """The figure-level coverage of a page: every figure word the OCR found, and whether a settled cell claims it (the cell's box, when pinned,
    else a settled figure of the same digits in any element of the page). The rest are printed figures held nowhere."""
    from .element import all_elements
    toks = words.tokens(slug, page)
    if toks is None:
        return None
    boxes, held = [], set()
    F = numfmt.of(slug)
    for o in all_elements(slug):
        if o.ref.page != page:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or working_copy(o.ref.element):
            continue
        for cells in ost["rows"].values():
            for v in cells.values():
                if isfig(v, F) and len(dg(v)) >= 2:
                    held.add(dg(v))
                # figures inside held prose (Mulhall c040: '492', '1888' in the text columns) and in recorded head cells
                held.update(dg(x) for x in re.findall(r"\d[\d,.\-–]*", v or "") if len(dg(x)) >= 2)
        try:                                        # bracketed counts and keys held beside a figure ('723[(102)]', Indisch c087)
            held.update(dg(k) for k in o.keys(ost).values() if len(dg(k)) >= 2)
        except Exception:
            pass
        for h in ost.get("header") or []:          # the recorded head's years and units (FAO c003, Indisch c091, Mulhall c043)
            held.update(dg(x) for x in re.findall(r"\d[\d,.\-–/]*", str(h.get("text") or "")) if len(dg(x)) >= 2)
        side = load(o, ost)
        if side and not side["stale"]:
            boxes += [c["box"] for c in side["cells"] if c.get("how") in BOXED]
            boxes += [h["box"] for h in side.get("header") or [] if h.get("box") and h.get("how") == "token"]
    figs = [t for t in toks if len(dg(t["text"])) >= 2 and isfig(t["text"], F) and 50 <= yc(t) <= 960]
    box_claimed = [t for t in figs if any(b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3] for b in boxes)]
    rest = [t for t in figs if t not in box_claimed]
    def pieces(d, k=0):
        """Digits the OCR ran together ('1876-801881-901891-95' over three head cells), each piece held."""
        return k == len(d) or any(d[k:j] in held and pieces(d, j) for j in range(k + 2, len(d) + 1))
    val_claimed = [t for t in rest if dg(t["text"]) in held or pieces(dg(t["text"]))]
    free = [t for t in rest if t not in val_claimed]
    H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4) * (LINE_PER_INK if words.fitted(toks) else 1.0)
    lines = [{"y": round(l["y"], 1), "text": " ".join(t["text"] for t in sorted(l["toks"], key=lambda t: t["box"][0]))[:120]}
             for l in group_lines(free, words.skew(slug, page), H)]
    return {"figures": len(figs), "by_box": len(box_claimed), "by_value": len(val_claimed), "unclaimed": len(free), "lines": lines}


# ---- the printed head read from the word boxes (structure --propose, R1) ---------------------------------------------------

HEAD_MAX_LINES = 9


def _group_line(upper: list[dict], lower: list[dict]) -> bool:
    """Is `upper` (the phrases of a head line) a group row over `lower` (the line under it)? At least one of its cells covers two or more columns
    that two or more different cells of the line below stand over."""
    for p in upper:
        if len(p["cols"]) < 2:
            continue
        if sum(1 for q in lower if set(q["cols"]) & set(p["cols"])) >= 2:
            return True
    return False


def read_head(el: Element, st: dict, toks_in: list[dict] | None = None) -> dict:
    """The column head as printed, read from the page's word boxes above the table's first row: lines (top = 1), and on each line
    the phrases (words close together), each over the leaf columns its x extent covers. A cell with nothing printed under it fills
    the lines down to the last; a line that only continues some cells of the line above (fewer cells, same columns: 'Out of' over
    'Europe') is part of those cells (' / '). The walk up from the first row stops at a gap, a line of prose or a title (words over
    the label column running into the figures), another table, or after HEAD_MAX_LINES lines.
    Returns {"cells": [{text, cols, levels, box}], "lines": n, "why": text when nothing was read}. Nothing is applied."""
    toks_in = toks_in if toks_in is not None else words.tokens(el.ref.slug, el.ref.page)
    if not toks_in:
        return {"cells": [], "why": f"no words for the page (dig-a ocr {el.ref.slug} {el.ref.page})"}
    F = numfmt.of(el.ref.slug, el.ref)
    rows = [(rid, label_of(st["columns"], cells, F), dict(cells)) for rid, cells in st["rows"].items()]
    sib = _siblings(el)
    res = trace(st["columns"], rows, toks_in, beside=sib[3], fmt=F)
    if res is None:
        return {"cells": [], "why": "the table could not be placed on the page"}
    g = column_windows(st, res)
    if g is None or not g["win"]:
        return {"cells": [], "why": "no column could be placed"}
    skew, pitch, H = res["skew"], res["pitch"], res["H"]
    ids, top, win = g["ids"], g["top"], g["win"]
    order = [c for c in ids if c in win]
    X0, X1 = min(win[c][0] for c in order), max(win[c][1] for c in order)
    W = max(1.0, X1 - X0)
    toks = words._split(toks_in)
    held = [c["box"] for c in g["cells"] if c.get("how") in BOXED and c.get("box")]
    xs = (min(win[c][0] for c in win), max(win[c][1] for c in win))
    others = [h for h in sib[2] if h[3] < top - 0.3 * pitch          # tables above this one on the page (not a neighbour's head beside it,
              and h[3] - h[1] > 2.5 * pitch                          # nor one cell of its head)
              and min(h[2], xs[1]) - max(h[0], xs[0]) > 0.5 * (h[2] - h[0])]

    def y_of(t):
        return yc(t) - skew * xc(t)

    def in_other(t):
        return any(h[0] - 2 <= xc(t) <= h[2] + 2 and h[1] - 2 <= yc(t) <= h[3] + 2 for h in others)

    band = [t for t in toks if t["text"].strip() and top - 25 * pitch < y_of(t) < top - 0.4 * pitch
            and not any(b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3] for b in held)]
    band = _one_reading(band)
    lines = group_lines(band, skew, H)
    sib_x = [(h[0], h[2]) for h in sib[2]]

    def outside(t):
        x = xc(t)
        return (x < X0 - 0.04 * W or x > X1 + 0.04 * W) and not any(a - 2 <= x <= b + 2 for a, b in sib_x)

    label = ids[0]
    kept, last_y = [], top
    for ln in reversed(lines):
        ts = [t for t in ln["toks"] if X0 - 0.04 * W <= xc(t) <= X1 + 0.04 * W]
        if not ts:
            continue
        gap = last_y - ln["y"]
        ph = _phrases(sorted(ts, key=lambda t: t["box"][0]), win, order, H)
        # a group row (SECANO / REGADIO over two columns each) stands a little further above the names than a head line does: up to 4.2 lines,
        # when its cells each cover several of the cells of the line below (Anuario 1908 p2: 3.2 lines)
        group = bool(kept) and _group_line(ph, kept[-1]["phrases"])
        if gap > (6.0 if not kept else 4.2 if group else 2.6) * pitch:
            break
        if any(in_other(t) for t in ts) or any(outside(t) for t in ln["toks"]):
            break                                          # another table above, or prose running past the table's sides
        if _prose(ts) or any(len(p["toks"]) >= 8 and p["x1"] - p["x0"] > 0.6 * W for p in ph) or (len(ph) == 1 and len(ph[0]["toks"]) >= 5 and ph[0]["x1"] - ph[0]["x0"] > 0.4 * W):
            break                                          # a line of prose
        if len(ph) == 1 and any(label in p["cols"] and len(p["cols"]) >= 2 for p in ph) and (kept or any(len(p["toks"]) > 5 for p in ph)):
            break                                          # a title: words over the label column running into the figures, alone on their line
                                                           # (not `REGIONES PROVINCIAS`: the heads of two columns side by side, with the others of the line)
        ph = [p for p in ph if not re.fullmatch(r"[\W\d_]|\d{1,2}", p["text"]) or p["text"] in "£$%"]     # specks
        if ph:
            kept.append({"y": ln["y"], "phrases": ph})
            last_y = ln["y"]
        if len(kept) >= HEAD_MAX_LINES:
            break
    kept.reverse()
    cells = [dict(p, y=ln["y"]) for ln in kept for p in ln["phrases"]]
    if not cells:
        return {"cells": [], "lines": 0, "why": "no printed head found above the first row"}
    ht = statistics.median(t["box"][3] - t["box"][1] for c in cells for t in c["toks"])
    # the lines of one cell (TAUX / moyen / d'éva- / luation.; Out of / Europe) lie closer together than the head's levels, which
    # rules or wider spacing keep apart: a phrase right under another over the same columns, nothing between, is part of it
    cells.sort(key=lambda c: c["y0"])
    merged: list[dict] = []
    for c in cells:
        up = [m for m in merged if m["cols"] == c["cols"] and 0 <= c["y0"] - m["y1"] < 0.9 * ht]
        between = up and any(m is not up[-1] and set(m["cols"]) & set(c["cols"]) and m["y0"] > up[-1]["y1"] - 0.5 for m in merged)
        if up and not between:
            m = up[-1]
            m.update(text=m["text"] + " / " + c["text"], x0=min(m["x0"], c["x0"]), x1=max(m["x1"], c["x1"]), y1=max(m["y1"], c["y1"]))
        else:
            merged.append(dict(c))
    cells = merged
    # a heading over a group stands over the columns under it that a lower head line names, its words centred over them and often
    # narrower ('Tons Produced' over In Europe | Out of Europe | Total; 'Millions of Acres' over Wheat .. Total): each such column goes to
    # the nearest heading on the line, keeping each heading's columns side by side; never the label column, never a column whose head
    # is a cell printed down from higher up
    def dist(c, col):
        m = (win[col][0] + win[col][1]) / 2
        return 0.0 if c["x0"] <= m <= c["x1"] else min(abs(m - c["x0"]), abs(m - c["x1"]))
    for c in sorted(cells, key=lambda c: c["y0"]):
        line = [o for o in cells if abs(o["y"] - c["y"]) < 0.6 * H]
        lower = [o for o in cells if o["y0"] > c["y1"] - 0.3 * ht]
        if not lower:
            continue
        claim = []
        for col in order:
            if col == label or not any(col in o["cols"] for o in lower):
                continue
            if any(col in o["cols"] and o["y1"] < c["y0"] and o not in line for o in cells):
                continue
            near = min(line, key=lambda o: dist(o, col))
            if near is c:
                claim.append(order.index(col))
        if claim:
            own = [order.index(x) for x in c["cols"]]
            run = sorted(set(claim) | set(own))
            k0 = min(own)
            lo, hi = k0, max(own)
            while lo - 1 in run:
                lo -= 1
            while hi + 1 in run:
                hi += 1
            c["cols"] = order[lo:hi + 1]
    # levels by nesting: a cell is one line below the deepest cell above it that stands over any of its columns
    cells.sort(key=lambda c: c["y0"])
    for k, c in enumerate(cells):
        ups = [u["levels"][0] for u in cells[:k] if set(u["cols"]) & set(c["cols"]) and u["y1"] <= c["y0"] + 0.5 * ht]
        c["levels"] = [max(ups, default=0) + 1] * 2
    D = max(c["levels"][0] for c in cells)
    for c in cells:
        if not any(set(o["cols"]) & set(c["cols"]) and o["levels"][0] > c["levels"][0] for o in cells):
            c["levels"][1] = D
    out = [{"text": c["text"], "cols": c["cols"], "levels": c["levels"],
            "box": [round(c["x0"], 1), round(c["y0"], 1), round(c["x1"], 1), round(c["y1"], 1)]} for c in cells]
    # two cells on one spot (a nesting the words could not settle): the later one is dropped, said in `dropped`
    taken, final, dropped = set(), [], []
    for c in sorted(out, key=lambda c: (c["levels"][0], order.index(c["cols"][0]))):
        spots = {(lv, x) for lv in range(c["levels"][0], c["levels"][1] + 1) for x in c["cols"]}
        if spots & taken:
            dropped.append(c["text"])
            continue
        taken |= spots
        final.append(c)
    return {"cells": final, "lines": D, "dropped": dropped, "why": None}


_PROSE = re.compile(r"^(the|was|were|is|are|as|which|that|with|for|by|from|to|in|and|of|a|an|it|this|these|he|we|be|has|had|following|follows)$", re.I)


def _prose(ts: list[dict]) -> bool:
    """A printed line of text, not a head: a sentence's colon before the table (':—'), or three or more little words of English prose."""
    words_ = [t["text"].strip(".,;:—-") for t in ts]
    return any(re.search(r":\s*[—–-]*$", t["text"]) for t in ts) or sum(1 for w in words_ if _PROSE.match(w)) >= 3 and len(ts) >= 6


def _one_reading(ts: list[dict]) -> list[dict]:
    """Two engines boxed the same words: keep one reading, the finer (a word box over a whole run of words gives way to the separate
    words), so a head is not spelled twice ('Area Area-Superficie - Superficie')."""
    out = []
    for t in sorted(ts, key=lambda t: t["box"][2] - t["box"][0]):
        w = max(0.1, t["box"][2] - t["box"][0])
        cover = sum(max(0.0, min(t["box"][2], u["box"][2]) - max(t["box"][0], u["box"][0])) for u in out
                    if min(t["box"][3], u["box"][3]) - max(t["box"][1], u["box"][1]) > 0.4 * (t["box"][3] - t["box"][1]))
        if cover < 0.4 * w:
            out.append(t)
    return out


def _phrases(ts: list[dict], win: dict, order: list[str], H: float) -> list[dict]:
    """The words of one head line put together into cells: words apart by more than a line's height, or by half of it across the
    edge between two columns, are separate cells. Each cell stands over the columns whose middle its words cover (else the one
    under its middle); cells over a shared column are one cell."""
    groups = [[ts[0]]]
    edges = sorted({win[c][0] for c in order} | {win[c][1] for c in order})
    for a, b in zip(ts, ts[1:]):
        gap = b["box"][0] - a["box"][2]
        cross = any(a["box"][2] - 0.5 <= e <= b["box"][0] + 0.5 for e in edges)
        if gap > 1.1 * H or (cross and gap > 0.45 * H):
            groups.append([])
        groups[-1].append(b)
    out = []
    for grp in groups:
        x0, x1 = min(t["box"][0] for t in grp), max(t["box"][2] for t in grp)
        mids = [c for c in order if x0 - 0.12 * (win[c][1] - win[c][0]) <= (win[c][0] + win[c][1]) / 2 <= x1 + 0.12 * (win[c][1] - win[c][0])]
        if not mids:
            m = (x0 + x1) / 2
            mids = [min(order, key=lambda c: 0 if win[c][0] <= m <= win[c][1] else min(abs(m - win[c][0]), abs(m - win[c][1])))]
        i, j = order.index(mids[0]), order.index(mids[-1])
        out.append({"text": " ".join(t["text"] for t in grp), "cols": order[i:j + 1], "toks": grp, "x0": x0, "x1": x1,
                    "y0": min(t["box"][1] for t in grp), "y1": max(t["box"][3] for t in grp)})
    merged = []
    for p in out:
        if merged and set(p["cols"]) & set(merged[-1]["cols"]):
            q = merged[-1]
            cols = order[order.index(q["cols"][0]):order.index(p["cols"][-1]) + 1] if order.index(p["cols"][-1]) >= order.index(q["cols"][0]) else q["cols"]
            merged[-1] = {**q, "text": q["text"] + " " + p["text"], "cols": cols, "toks": q["toks"] + p["toks"], "x1": max(q["x1"], p["x1"]),
                          "y0": min(q["y0"], p["y0"]), "y1": max(q["y1"], p["y1"])}
        else:
            merged.append(p)
    return merged


def rules_x(slug: str, page: int, box: list[float], dpi: int = 150, min_run: float = 18.0) -> list[float]:
    """The x (permille) of the vertical rules printed inside `box` (a table's hull): columns of pixels dark over most of its height. A
    rule printed only in some blocks, or broken where a figure is printed across it, still counts (a sixth of the height)."""
    try:
        import numpy as np
        import pymupdf
    except ImportError:
        return []
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    Hh, Ww = g.shape
    x0, x1 = max(0, int(box[0] / 1000 * Ww)), min(Ww, int(box[2] / 1000 * Ww))
    y0, y1 = max(0, int(box[1] / 1000 * Hh)), min(Hh, int(box[3] / 1000 * Hh))
    if x1 - x0 < 5 or y1 - y0 < 20:
        return []
    roi = g[y0:y1, x0:x1] < 128
    # a rule runs unbroken over several lines; a column of figures is broken between them: the longest dark run in each pixel column
    # (with a neighbour's help, the rule may lean by a pixel) must pass min_run permille of the page
    import numpy as np
    dark = roi | np.roll(roi, 1, axis=1)
    longest = np.zeros(dark.shape[1])
    for k in range(dark.shape[1]):
        col = np.concatenate(([0], dark[:, k].astype(np.int8), [0]))
        d = np.flatnonzero(np.diff(col))
        if len(d):
            longest[k] = (d[1::2] - d[::2]).max()
    share = longest / Hh * 1000 / max(1.0, min_run)
    out, k = [], 0
    while k < len(share):
        if share[k] >= 1:
            j = k
            while j + 1 < len(share) and share[j + 1] >= 1:
                j += 1
            if j - k <= 4:                      # a rule is thin; a wide dark band is something else
                out.append(round((x0 + (k + j) / 2) / Ww * 1000, 1))
            k = j + 1
        else:
            k += 1
    return out


# ---- text elements: notes, footnotes, heads (R2: every note has a box) -------------------------------------------------------

TEXT_NAMES = re.compile(r"^(head|footnotes?|fn|notes?|marks|title|caption)(\b|[-_\d])", re.I)


def text_like(el: Element, st: dict) -> bool:
    """An element pinned line by line (pin_text), not as a grid of figures: a text, or a table of words such as footnotes typed as
    key | text, a running head typed in columns (c113: such 'tables' were refused by the grid, 'too few figures', and their pin item never
    cleared). Named so (head, footnotes, notes, marks …), or no cell outside a 'key' column is a figure."""
    if st["kind"] in ("text", "figure"):
        return True
    if st["kind"] != "table" or not st["rows"]:
        return False
    if TEXT_NAMES.match(el.ref.element):
        return True
    try:                    # a contents page, a list of tables, an index: lines of a list (often in several columns of the page), not a grid
        from . import contents as _C
        if _C.is_contents(el, st):
            return True
    except Exception:          # noqa: BLE001
        pass
    F = numfmt.of(el.ref.slug, el.ref)          # a table of réis figures (14.081$260, Mappas 1841-42) is a table of figures where the book declares them
    return not any(isfig((v or "").strip(), F) for cells in st["rows"].values() for c, v in cells.items() if c != "key" and (v or "").strip())


def text_cells(el: Element, st: dict, toks: list[dict]) -> tuple[list[dict], dict]:
    """(the sidecar's cells, lines.place's result) of a text element or a table of words; changes nothing. A row's text is placed as one
    cell of the last column (a contents line on its title); a notes table (lines.notes_table: key | text | text in another language)
    gets every cell placed on its own (lines.place_cells), its key and each language, `how` saying by what: token, agent, ink."""
    from . import lines as L
    got = L.place(el, st, toks)
    if L.notes_table(el, st):
        vals = {(r, k): str(v or "") for r, cs in st["rows"].items() for k, v in cs.items()}
        placed = L.place_cells(el, st, toks, g=L.gray(el.ref.slug, el.ref.page))
        cells = []
        for rid, cs in st["rows"].items():
            for c in st["columns"]:
                x = placed.get((rid, c["id"]))
                if not x or not x.get("box"):
                    continue          # not placed: no cell here (a hand box later joins it, load)
                ls = [[round(float(v), 1) for v in b] for b in x.get("lines") or [] if b]
                cells.append({"row": rid, "col": c["id"], "status": "text", "how": x["how"], "box": [round(float(v), 1) for v in x["box"]],
                              "token": vals[(rid, c["id"])][:200], "conf": 1.0, "text_fit": {"from": "cells"},
                              **({"boxes": ls} if len(ls) > 1 else {}),
                              **({"poly": x["poly"]} if x.get("poly") else {})})
        return cells, got
    col = st["columns"][-1]["id"]
    try:                    # a contents line is boxed whole, held on its title
        from . import contents as _C
        if st["kind"] == "table" and _C.is_contents(el, st):
            col = _C._cols(st)[1] or col
    except Exception:          # noqa: BLE001
        pass
    how_of = {"token": "token", "hand": "agent", "reading": "reading", "layout": "layout", "ink": "ink"}
    cells = []
    for rid in st["rows"]:
        B = got["blocks"].get(rid) or {}
        rec = {"row": rid, "col": col}
        if B.get("box"):
            ls = [x["box"] for x in got["lines"].get(rid) or [] if x.get("box")]
            rec.update(status="text", how=how_of.get(B["how"], B["how"]), box=B["box"], token=B.get("text", "")[:200], conf=1.0,
                       text_fit={"from": "lines"}, **({"boxes": ls} if len(ls) > 1 else {}),
                       **({"poly": B["poly"]} if B.get("poly") else {}))
            cells.append(rec)          # a row not placed keeps no cell here; lines.json says why
    return cells, got


def pin_text(el: Element, engines: list[str] | None = None, by: str | None = None, record: bool = True) -> dict:
    """Give each row of a text element (a page's text, footnotes, notes, a running head, a title; a figure's caption and lettering) its
    place on the scan, and each printed line of it (lines.py: the page's words that spell it, else a hand box, the reading's box, a
    layout region or the ink between the rows around it). Cells are `text` with how token / agent / reading / layout / ink, the union
    box and, for a row over several printed lines, `boxes` one per line; a row not found keeps no box (`no_token`). The placement is
    kept as lines.json too (the viewer's lines and blocks). Same sidecar as a table."""
    from . import lines as L
    st = el.state()
    if not text_like(el, st):
        raise lib.DigaError(f"{el.ref} is a {st['kind']} of figures: pin_text is for text elements and tables of words (footnotes, heads)")
    toks = L.page_tokens(el.ref.slug, el.ref.page) if engines is None else (
        [t for t in words._split(words.tokens(el.ref.slug, el.ref.page, engines) or []) if t["text"].strip()] or None)
    if toks is None and not st["boxes"] and not agent_boxes(el, st):
        raise lib.DigaError(f"{el.ref.slug}/p{el.ref.page} has no words yet: dig-a ocr {el.ref.slug} {el.ref.page}")
    cells, got = text_cells(el, st, toks or [])
    found = len({c["row"] for c in cells if c.get("box")})
    H = statistics.median([t["box"][3] - t["box"][1] for t in toks]) if toks else 0.0
    side = {"version": st["version"], "fp": fingerprint(st), "base": st["base"], "at": lib.now(), "code": PIN_CODE, "engines": engines or [], "skew": 0.0,
            "pitch": round(H, 2), "colx": [], "rows_placed": found, "rows": len(st["rows"]), "cells": cells, "header": [],
            "unclaimed": {"lines": [], "region": None}, "kind": "text"}
    side["counts"] = counts(side)
    words._write_compact(sidecar_path(el), side)
    lside = {"version": st["version"], "fp": fingerprint(st), "hand": L._hand_sig(el, st), "code": L.CODE, "made": lib.now(), **got}
    lib.write_json(L.path(el), lside)
    if record:
        el._append("pinned", lib.who(by), version=st["version"], text_traced=side["counts"]["text_traced"], rows=found)
        el._append("lines", lib.who(by), version=st["version"], **{k: v for k, v in got["counts"].items() if v})
    return load(el, st)


def outdated(slug: str | None = None) -> list[tuple[str, int, str]]:
    """Every pinned element (all books, or one) whose boxes were made by older code: (slug, page, element), by book and page."""
    out = []
    for f in sorted(lib.home().glob(f"sources/{slug or '*'}/pages/*/*/pin.json")):
        side = lib.read_json(f) or {}
        if side.get("code", 1) < PIN_CODE:
            out.append((f.parts[-5], int(f.parts[-3]), f.parts[-2]))
    return out
