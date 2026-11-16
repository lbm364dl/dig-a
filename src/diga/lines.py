"""Every part of a page gets a place on the scan (R56): each row of a text or figure element, and each printed line of a row.

A row is placed, in this order of trust:
  hand     a box given by hand (`dig-a pin REF/ROW/COL --box …`), which wins over everything;
  token    the page's OCR words that spell it (RapidOCR or Paddle word boxes, `dig-a ocr`), walked in reading order with the row text;
  reading  the box the reading returned for it (a vision model asked for boxes: `read --blocks`);
  layout   a layout region (`dig-a layout`) between the rows placed before and after it that no placed row covers;
  ink      the printed lines of ink in that gap;
or it is reported unplaced, with the reason. A row placed by words also gets one entry per printed line it spans, with the part of
its text printed there (`span`, character offsets into the row's text), whether the line is cut short, ends in a hyphen, and the
type measured on the ink (baseline, x-height, ascender/cap height, size in points). Blocks get their box, how, and the type of the
whole block (size, leading, alignment, indent and measure in ems, the share of formatted text from the markup).

The result is kept beside the element as `lines.json` (written by `dig-a pin`; stale when the element changes) and computed on the
fly for the viewer when the page has words but nothing is stored.
"""
from __future__ import annotations

import os

import collections
import difflib
import statistics
import unicodedata

from . import lib, markup, pin, words
from .element import Element

CODE = 3
# 3: rows the walk left are looked for among the printed lines no row took, by what they spell (match_rest)
# 2: a word-matched line carried over the ink of its own line to the marks the OCR left out ('=', a leading italic 'x', ', x,'), never into another row's words or a figure (ink_extend)
SIZE_PER_ASC = 0.72        # a face's ascender (or cap) height against its size in points: Crockett 7.2 pt ascenders for 10 pt type

GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
         "theta": "θ", "vartheta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
         "varpi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ",
         "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ",
         "Omega": "Ω"}
WORDS = {"sin", "cos", "tan", "cot", "sec", "csc", "cosec", "log", "ln", "exp", "lim", "max", "min", "arcsin", "arccos", "arctan",
         "sinh", "cosh", "tanh", "operatorname", "text", "mathrm", "textrm"}


def folded(value: str) -> tuple[str, list[int]]:
    """The letters and digits of a row's text, lower case, with each one's offset in the text: LaTeX read as it prints (\\alpha → α,
    \\sin → sin; \\frac, \\left and braces print nothing), so it can be found in what the OCR reads."""
    out, at = [], []
    i, n = 0, len(value)
    while i < n:
        c = value[i]
        if c == "\\":
            j = i + 1
            while j < n and value[j].isalpha():
                j += 1
            name = value[i + 1:j]
            if name in GREEK:
                out.append(GREEK[name].lower())
                at.append(i)
            elif name in ("sin", "cos", "tan", "cot", "sec", "csc", "cosec", "log", "ln", "exp", "lim", "max", "min"):
                for k, ch in enumerate(name):
                    out.append(ch)
                    at.append(i + 1 + k)
            i = max(j, i + 2) if j == i + 1 else j
            continue
        for ch in unicodedata.normalize("NFKD", c):
            if ch.isalnum():
                out.append(ch.lower())
                at.append(i)
        i += 1
    return "".join(out), at


def tfold(text: str) -> str:
    return folded(text)[0]


# ---- the page --------------------------------------------------------------------------------------------------------------

_GRAY: collections.OrderedDict = collections.OrderedDict()


def ink_extend(g, box: list[float], H: float, bound: list[float] | None, avoid: list[list[float]]) -> tuple[list[float], list[float]]:
    """A line's box from its OCR words, carried left and right over the ink of the same line while the gaps stay word-sized: the marks
    the OCR left out ('=' before a formula, a single italic 'x' starting a line, ', x,' at its end) belong to the printed line. Never past
    `bound` (the block's region, when the reading gave one) nor into a figure. Returns (box, [permille added left, right])."""
    if g is None or not box:
        return box, [0.0, 0.0]
    import numpy as np
    Hp, Wp = g.shape
    px = lambda v: int(v / 1000 * Wp)
    h = box[3] - box[1]
    y0, y1 = int((box[1] + 0.2 * h) / 1000 * Hp), int((box[3] - 0.2 * h) / 1000 * Hp) + 1
    if y1 <= y0:
        return box, [0.0, 0.0]
    band = g[y0:y1, :]
    thr = min(160, float(np.median(band)) - 50)
    ink = (band < thr).sum(axis=0) >= 1
    lo, hi = px(bound[0]) if bound else 0, (px(bound[2]) if bound else Wp - 1)
    for a in avoid:          # a figure on this line: the line stops at it
        if a[1] < box[3] and a[3] > box[1]:
            c = (a[0] + a[2]) / 2                 # by its middle: a word may overlap the box's end by a mark (a dash both engines read)
            if c <= box[0]:
                lo = max(lo, px(min(a[2], box[0])))
            elif c >= box[2]:
                hi = min(hi, px(max(a[0], box[2])))
    gap = max(3, int(0.9 * H / 1000 * Wp))          # a word's space, not a column's gutter
    x0, x1 = px(box[0]), px(box[2])
    last, x = x0, x0 - 1
    while x >= lo:
        if ink[x]:
            last = x
        elif last - x > gap:
            break
        x -= 1
    new0 = last
    last, x = x1, x1 + 1
    while x <= hi and x < Wp:
        if ink[x]:
            last = x
        elif x - last > gap:
            break
        x += 1
    new1 = last
    nb = [box[0] if new0 >= x0 else round(new0 / Wp * 1000, 1), box[1],
          box[2] if new1 <= x1 else round((new1 + 1) / Wp * 1000, 1), box[3]]      # nothing found: the box stays as the words gave it
    return nb, [round(box[0] - nb[0], 1), round(nb[2] - box[2], 1)]


def gray(slug: str, page: int):
    """The page in grey at 300 dpi (two kept in memory), or None where it cannot be rendered."""
    k = (slug, page)
    if k in _GRAY:
        return _GRAY[k]
    try:
        g = words.page_gray(slug, page, 300)
    except Exception:          # noqa: BLE001
        g = None
    _GRAY[k] = g
    while len(_GRAY) > 2:
        _GRAY.popitem(last=False)
    return g


def page_tokens(slug: str, page: int) -> list[dict] | None:
    toks = words.tokens(slug, page)
    if toks is None:
        return None
    return [t for t in words._split(toks) if t["text"].strip() and pin.fold(t["text"])]


def _union(bs):
    bs = [b for b in bs if b]
    if not bs:
        return None
    return [round(min(b[0] for b in bs), 1), round(min(b[1] for b in bs), 1), round(max(b[2] for b in bs), 1), round(max(b[3] for b in bs), 1)]


def _inside(t, b, m=0.0):
    return b[0] - m <= pin.xc(t) <= b[2] + m and b[1] - m <= pin.yc(t) <= b[3] + m


def reading_order(toks: list[dict], H: float) -> list[list[dict]]:
    """The words as printed lines, each cut at wide gaps into segments (a text beside a figure's lettering), in reading order."""
    lines = pin.group_lines(toks, 0.0, H)
    segs = []
    for ln in lines:
        ts = sorted(ln["toks"], key=lambda t: t["box"][0])
        cur = [ts[0]]
        for t in ts[1:]:
            if t["box"][0] - cur[-1]["box"][2] > 4.0 * H:
                segs.append(cur)
                cur = []
            cur.append(t)
        segs.append(cur)
    return segs


# ---- placing text rows by their words ---------------------------------------------------------------------------------------

def _find(F: str, f: str, lo: int, hi: int) -> int | None:
    lo = max(0, lo)
    k = F.find(f, lo, min(len(F), hi + len(f)))
    return None if k < 0 else k


def _fuzzy(F: str, f: str, lo: int, hi: int) -> int | None:
    """A word misread by a letter or two (the OCR's 'tanα' for 'tan a', 'perpendicu' cut): where in F[lo:hi] it fits best."""
    if len(f) < 4:
        return None
    seg = F[max(0, lo):min(len(F), hi + len(f) + 2)]
    if not seg:
        return None
    sm = difflib.SequenceMatcher(None, f, seg, autojunk=False)
    m = sm.find_longest_match(0, len(f), 0, len(seg))
    if m.size >= max(3, 0.6 * len(f)):
        return max(0, lo) + m.b - m.a if m.b >= m.a else max(0, lo) + m.b
    return None


ENTER = 8          # a row is entered by a word among its first letters: a word further in may be any row's ('Bantam' in a footnote)


def match_rows(rows: list[tuple[str, str]], segs: list[list[dict]], near: dict | None = None) -> dict[str, list[tuple[dict, int, int]]]:
    """Walk the words in reading order with the rows in their order: a word is the current row's when it spells the text just after
    what was found of it, the next row's (up to three on, a row the OCR could not read is passed over) when it spells that row's start;
    otherwise it is left (a figure's lettering, a garbled formula). `near` {row: box}: where the reading said a row is; a word far above
    or below it is not that row's (Crockett p69: a bold display the OCR read as '00 uIs 00' left its row free to take the next line's
    words). Returns {row: [(word, start, end in the row's folded text)]}."""
    F = [(rid, *folded(text)) for rid, text in rows]
    near = near or {}

    def ok(rid, t):
        b = near.get(rid)
        if not b:
            return True
        pad = max(8.0, 0.4 * (b[3] - b[1]))
        return b[1] - pad <= pin.yc(t) <= b[3] + pad
    got: dict = {rid: [] for rid, _ in rows}
    j, c = 0, 0
    for seg in segs:
        for t in seg:
            f = tfold(t["text"])
            if not f or j >= len(F):
                continue
            rid, Fj, _ = F[j]
            # a row is entered near its start (as the next row is, below); once entered, the walk follows it with room for misreads
            win = 3 if len(f) == 1 else (max(30, 3 * len(f)) if got[rid] else ENTER)
            pos = _find(Fj, f, c - 2, c + win) if ok(rid, t) else None
            if pos is None and len(f) >= 4 and ok(rid, t):
                pos = _fuzzy(Fj, f, c - 2, c + win)
            if pos is not None:
                got[rid].append((t, pos, pos + len(f)))
                c = max(c, pos + len(f))
                continue
            if len(f) < 2:
                continue
            for k in (1, 2, 3):
                if j + k >= len(F):
                    break
                rk, Fk, _ = F[j + k]
                if not ok(rk, t):
                    continue
                pos = _find(Fk, f, 0, ENTER)
                if pos is None and len(f) >= 5:
                    pos = _fuzzy(Fk, f, 0, ENTER)
                if pos is not None:
                    j, c = j + k, pos + len(f)
                    got[rk].append((t, pos, pos + len(f)))
                    break
    return got


RUN_MIN = 6        # letters a run of printed words must spell to say where a text is, unless it spells the whole of it
LINK_GAP = 16      # letters of a text that may lie unfound between two stretches that still continue each other (a misread word)
ALONE = 0.3        # a stretch that nothing continues stands only if it is this share of its text


def locate(rows: list[tuple[str, str]], toks: list[dict], H: float) -> dict[str, list[tuple[dict, int, int]]]:
    """Where each text is printed: {row: [(word, start, end in the row's folded text)]}.

    A text is where its words are. Nothing is assumed about how the page is laid out or in what order its words come: no walk across
    the page, no columns, no place said by a reading.
      1. On each printed line, the longest runs of words that follow each other and together spell a stretch of some row's text. A run
         stops by itself where the next word is not that text's (the gutter between two columns, a table beside the prose).
      2. Runs are given to rows, longest first. A stretch of a row's text is printed once, so a run cannot take what another holds.
         Where a run spells several places alike (a running head printed twice, 'as follows'), it goes where the text it continues
         already is, else to the first place free in the order of the page.
      3. A text is continuous: a stretch stands when another stretch of the same text continues it (next in the text and next on the
         page: the same line, or a line beside it), or when it is a good share of its text by itself. A stretch nothing continues
         (the same word printed elsewhere on the page) is let go.
      4. What a row still lacks (a short last line, a word the OCR misread) is read on from the words it has: along the same printed
         line, then the line below, back along the line and the line above, each word taken only if it spells what comes next.
    What cannot be found by what it spells (a formula: its parts stand over and under each other and the OCR garbles them) is left
    here with no words; it is placed after, between the rows that have theirs, by the page's layout regions or its ink (_gaps)."""
    F = {rid: folded(text)[0] for rid, text in rows}
    order = {rid: i for i, (rid, _) in enumerate(rows)}
    engines = sorted({e for t in toks for e in (t.get("engines") or [])}) or [None]
    printed = pin.group_lines([t for t in toks if tfold(t["text"])], 0.0, H)
    lines = [sorted(ln["toks"], key=lambda t: t["box"][0]) for ln in printed]
    line_of = {id(t): k for k, ts in enumerate(lines) for t in ts}

    def places(f: str) -> list[tuple[str, int]]:
        out = []
        for rid, Fr in F.items():
            k = Fr.find(f)
            while k >= 0:
                out.append((rid, k))
                k = Fr.find(f, k + 1)
        return out
    runs = []
    for ts_all in lines:
        for e in engines:
            # the line as this engine read it; a word only the other engine read stands in its place (words follow each other on
            # the page, not in one engine's list)
            mine = [t for t in ts_all if e is None or e in (t.get("engines") or [e])]

            def same_word(t, u):
                return min(t["box"][2], u["box"][2]) - max(t["box"][0], u["box"][0]) > 0.3 * min(t["box"][2] - t["box"][0], u["box"][2] - u["box"][0])
            ts = sorted(mine + [t for t in ts_all if t not in mine and not any(same_word(t, u) for u in mine)], key=lambda t: t["box"][0])
            i = 0
            while i < len(ts):
                f, j, cands = "", i, []
                while j < len(ts):
                    c = places(f + tfold(ts[j]["text"]))
                    if not c:
                        break
                    f, cands, j = f + tfold(ts[j]["text"]), c, j + 1
                if j > i and (len(f) >= RUN_MIN or any(F[r] == f for r, _ in cands)):
                    runs.append({"toks": ts[i:j], "f": f, "cands": cands, "box": _union([t["box"] for t in ts[i:j]])})
                    i = j
                else:
                    i += 1
    held: dict = {rid: [] for rid, _ in rows}           # the stretches of each row's text found: {s, e, toks, box, ln}
    taken: set = set()

    def twice(t):
        """The same printed word as one already given, read by the other engine."""
        b = t["box"]
        return any(id(u) in taken and u is not t and min(b[2], u["box"][2]) - max(b[0], u["box"][0]) > 0.5 * min(b[2] - b[0], u["box"][2] - u["box"][0])
                   for u in lines[line_of[id(t)]])

    def free(rid, a, b):
        # a letter or two may be shared at a joint (a misread, a hyphen), never the most of a short stretch
        return all(min(b, st["e"]) - max(a, st["s"]) <= min(2, 0.4 * (b - a)) for st in held[rid])

    def give(rid, pos, ts):
        ws, at = [], pos
        for t, a, b in ts:
            ws.append((t, a, b))
            taken.add(id(t))
            at = max(at, b)
        st = {"s": pos, "e": at, "ws": ws, "box": _union([w[0]["box"] for w in ws]), "ln": line_of[id(ws[0][0])]}
        held[rid].append(st)
        return st

    def spell(ts, pos):
        out, at = [], pos
        for t in ts:
            n = len(tfold(t["text"]))
            out.append((t, at, at + n))
            at += n
        return out

    def beside(a, b):
        """Two stretches next to each other on the page: on one printed line, or on lines one after the other."""
        return abs(a["ln"] - b["ln"]) <= 1 or max(0.0, a["box"][1] - b["box"][3], b["box"][1] - a["box"][3]) <= 1.2 * H

    def continues(a, b):
        """Next in the text (little unfound between them) and next on the page."""
        gap = max(a["s"], b["s"]) - min(a["e"], b["e"])
        return gap <= LINK_GAP and beside(a, b)
    def viable(run):
        n = len(run["f"])
        return [(rid, pos) for rid, pos in run["cands"] if free(rid, pos, pos + n)]

    def place_run(run, ok):
        n = len(run["f"])
        me = {"box": run["box"], "ln": line_of[id(run["toks"][0])]}

        def rank(c):
            rid, pos = c
            cont = any(continues({**me, "s": pos, "e": pos + n}, st) for st in held[rid])
            return (0 if cont else 1, order[rid], pos)
        rid, pos = min(ok, key=rank)
        give(rid, pos, spell(run["toks"], pos))
        return rid
    by_len = sorted(runs, key=lambda r: (-len(r["f"]), line_of[id(r["toks"][0])], r["box"][0]))
    later = []
    for run in by_len:                                   # what only one row can hold
        if any(id(t) in taken or twice(t) for t in run["toks"]):
            continue
        ok = viable(run)
        if len({rid for rid, _ in ok}) == 1:
            place_run(run, ok)
        elif ok:
            later.append(run)
    later.sort(key=lambda r: (line_of[id(r["toks"][0])], r["box"][0]))
    for run in later:                                    # the same words in several rows: each printing to the row it continues,
        if any(id(t) in taken or twice(t) for t in run["toks"]):     # else to the first row still without them, in the order of the page
            continue
        ok = viable(run)
        if ok:
            place_run(run, ok)
    # 3. a text is continuous
    for rid, sts in held.items():
        changed = True
        while changed and len(sts) > 0:
            changed = False
            for st in list(sts):
                if (st["e"] - st["s"]) >= ALONE * max(1, len(F[rid])) or any(o is not st and continues(st, o) for o in sts):
                    continue
                sts.remove(st)
                for t, _, _ in st["ws"]:
                    taken.discard(id(t))
                changed = True

    # 4. reading on from the words a row has
    def walk(rid, ts, p, hi):
        """Take the words of `ts`, in order, that spell the row's text on from `p` (a letter or two may be misread). A word that spells
        nothing there (a formula the OCR garbled) is passed over; after a few of those the text is taken to have ended. Stops at `hi`."""
        Fr, out, missed = F[rid], [], 0
        for t in ts:
            if id(t) in taken or twice(t):
                if out:
                    continue
                break
            f = tfold(t["text"])
            if not f:
                continue
            if p >= hi or missed >= 4:
                break
            win = 3 if len(f) == 1 else max(30, 3 * len(f)) if out or missed else len(f) + 3
            k = Fr.find(f, max(0, p - 1), min(len(Fr), p + win + len(f)))
            if k < 0 and len(f) >= 4:
                k = _fuzzy(Fr, f, p - 1, p + min(win, 12))
                k = -1 if k is None else k
            if k < 0 and len(f) >= 3 and p + len(f) <= len(Fr) and \
                    difflib.SequenceMatcher(None, f, Fr[p:p + len(f)], autojunk=False).ratio() >= 0.6:
                k = p                                    # the next word of the text with a letter misread ('NorE' for 'NOTE')
            if k < 0 or k + len(f) > hi + 2 or not free(rid, k, k + len(f)):
                missed += 1
                continue
            out.append((t, k, k + len(f)))
            p, missed = k + len(f), 0
        return out
    for _ in range(6):
        added = False
        for rid, _text in rows:
            sts = sorted(held[rid], key=lambda st: st["s"])
            if not sts:
                continue
            n = len(F[rid])
            for k, st in enumerate(sts):
                hi = sts[k + 1]["s"] if k + 1 < len(sts) else n
                if hi - st["e"] >= 1:                    # on from its end: along its line, then the line below from where the text goes on
                    last = max(st["ws"], key=lambda w: (line_of[id(w[0])], w[0]["box"][0]))[0]
                    ln = line_of[id(last)]
                    got_ = walk(rid, [t for t in lines[ln] if t["box"][0] > last["box"][0]], st["e"], hi)
                    if not got_ and ln + 1 < len(lines):
                        nxt = lines[ln + 1]
                        for i0 in range(len(nxt)):       # wherever on the line below the text goes on: what it spells says
                            got_ = walk(rid, nxt[i0:], st["e"], hi)
                            # a new line is entered on evidence: enough letters, or all the text still lacks ('where', a last word)
                            if got_ and (sum(w[2] - w[1] for w in got_) >= RUN_MIN or got_[-1][2] >= hi - 1):
                                break
                            got_ = []
                    if got_:
                        give(rid, got_[0][1], got_)
                        added = True
                lo = sts[k - 1]["e"] if k else 0
                if st["s"] - lo >= 1:                    # back from its start: the words before it on its line, then the line above
                    first = min(st["ws"], key=lambda w: (line_of[id(w[0])], w[0]["box"][0]))[0]
                    ln = line_of[id(first)]
                    before = [t for t in lines[ln] if t["box"][0] < first["box"][0]]
                    tries = [before[i0:] for i0 in range(len(before))]
                    if ln > 0:
                        up = lines[ln - 1]
                        tries += [up[i0:] for i0 in range(len(up))]
                    best = None
                    for ts in tries:
                        need = sum(len(tfold(t["text"])) for t in ts)
                        got_ = walk(rid, ts, max(lo, st["s"] - need - 2), st["s"])
                        on_line = bool(ts) and line_of[id(ts[0])] == ln
                        if got_ and abs(got_[-1][2] - st["s"]) <= 3 and len(got_) == len([t for t in ts if id(t) not in taken and not twice(t)]) \
                                and (on_line or sum(w[2] - w[1] for w in got_) >= RUN_MIN or got_[0][1] <= lo + 1) \
                                and (best is None or len(got_) > len(best)):
                            best = got_
                    if best:
                        give(rid, best[0][1], best)
                        added = True
        if not added:
            break
    got = {rid: sorted((w for st in sts for w in st["ws"]), key=lambda w: (w[1], w[0]["box"][1], w[0]["box"][0])) for rid, sts in held.items()}
    return got


def split_across(toks: list[dict], rows: list[tuple[str, str]]) -> list[dict]:
    """A word the OCR read as one where the print ends one row and starts the next on the same line (a heading run into its
    paragraph: 'Angles.—Let') is cut in two at that place, so each row gets its own part of the line. Only when the word spells
    the very end of a row and the very start of the row after it, two letters or more on each side."""
    F = [folded(text)[0] for _, text in rows]
    out = []
    for t in toks:
        f, at = folded(t["text"])
        cut = None
        if len(f) >= 4:
            for i in range(len(F) - 1):
                for k in range(2, len(f) - 1):
                    if F[i].endswith(f[:k]) and F[i + 1].startswith(f[k:]) and not (f in F[i] or f in F[i + 1]):
                        cut = k
                        break
                if cut:
                    break
        if not cut or len(at) != len(f):
            out.append(t)
            continue
        raw = t["text"]
        x0, y0, x1, y1 = t["box"]
        x = x0 + (x1 - x0) * ((at[cut - 1] + 1 + at[cut]) / 2) / max(1, len(raw))
        mid = (at[cut - 1] + 1 + at[cut]) // 2
        out.append(dict(t, text=raw[:mid], box=[x0, y0, round(x, 1), y1], cut_from=raw))
        out.append(dict(t, text=raw[mid:], box=[round(x, 1), y0, x1, y1], cut_from=raw))
    return out


REST_MIN = 0.8          # a row left by the walk is placed on printed lines that spell it at least this well …
REST_LEAD = 0.08        # … and clearly better than any other place, unless only one place lies between the rows placed around it


def match_rest(rows: list[tuple[str, str]], got: dict, segs: list[list[dict]], H: float, regions: list[dict] | None = None) -> dict[str, str]:
    """Rows the walk left (it follows the words once, in reading order: on a page of two columns, or past a table, it loses a row and
    the rows after it): each is looked for among the printed lines no row took, by what it spells. A row of several printed lines takes
    a run of lines one under the other. It is placed where the lines spell it (REST_MIN) and nowhere else nearly as well (REST_LEAD);
    when several places spell it alike (a short line, a word printed twice), only the one between the rows placed before and after
    it, in their column. Otherwise it stays unplaced. Fills `got` in place; returns {row: why not} for rows looked for and not placed."""
    used = {id(t) for ws in got.values() for t, _, _ in ws}
    # the page's words are two engines' readings united: where they read a word differently both stand side by side ('18g6 1896'),
    # which spells no row. Each engine's line is a candidate of its own.
    engines = sorted({e for seg in segs for t in seg for e in (t.get("engines") or [])}) or [None]
    if regions:                 # a printed line is cut where the page's layout changes block (the next column, a table beside the text)
        def reg(t):
            hit = [r for r in regions if _inside(t, r["box"], 2)]
            return min(hit, key=lambda r: (r["box"][2] - r["box"][0]) * (r["box"][3] - r["box"][1]))["n"] if hit else None
        cut = []
        for seg in segs:
            cur, last = [], None
            for t in seg:
                g = reg(t)
                if cur and g is not None and last is not None and g != last:
                    cut.append(cur)
                    cur = []
                cur.append(t)
                last = g if g is not None else last
            if cur:
                cut.append(cur)
        segs = cut
    free = []
    for seg in segs:
        for e in engines:
            ts = [t for t in seg if id(t) not in used and tfold(t["text"]) and (e is None or e in (t.get("engines") or []))]
            if ts:
                free.append({"toks": ts, "box": _union([t["box"] for t in ts]), "f": "".join(tfold(t["text"]) for t in ts), "eng": e})
    if not free:
        return {}

    def below(a, taken):
        """The free line printed next under `a` in its column."""
        best = None
        for b in free:
            if id(b) in taken or b is a or b["eng"] != a["eng"] or gone(b):
                continue
            dy = b["box"][1] - a["box"][1]
            ov = min(a["box"][2], b["box"][2]) - max(a["box"][0], b["box"][0])
            if 0.4 * H < dy < 3.2 * H and ov > 0.3 * min(a["box"][2] - a["box"][0], b["box"][2] - b["box"][0]):
                if best is None or dy < best["box"][1] - a["box"][1]:
                    best = b
        return best
    spent: list = []           # boxes of the printed lines given to a row: the other engine's reading of the same line goes with it

    def gone(x):
        if any(id(t) in used for t in x["toks"]):
            return True
        b = x["box"]
        for q in spent:
            oy = min(b[3], q[3]) - max(b[1], q[1])
            ox = min(b[2], q[2]) - max(b[0], q[0])
            if oy > 0.5 * min(b[3] - b[1], q[3] - q[1]) and ox > 0.5 * min(b[2] - b[0], q[2] - q[0]):
                return True
        return False
    order = [rid for rid, _ in rows]
    why: dict = {}
    placed_box = {rid: _union([t["box"] for t, _, _ in ws]) for rid, ws in got.items() if ws}
    taken: set = set()
    for i, (rid, text) in enumerate(rows):
        if got.get(rid):
            continue
        F, _ = folded(text)
        if len(F) < 2:
            continue
        cands = []
        for a in free:
            if id(a) in taken or gone(a):
                continue
            run, f = [a], a["f"]
            while len(f) < 0.85 * len(F) and len(run) < 40:
                nx = below(run[-1], taken | {id(x) for x in run})
                if nx is None:
                    break
                run.append(nx)
                f += nx["f"]
            if not 0.6 * len(F) <= len(f) <= 1.5 * len(F) + 3:
                continue
            sm = difflib.SequenceMatcher(None, F, f, autojunk=False)
            if sm.real_quick_ratio() < REST_MIN or sm.quick_ratio() < REST_MIN:
                continue
            r = sm.ratio()
            if r >= REST_MIN:
                cands.append((r, run))
        if not cands:
            why[rid] = "no printed line left on the page spells it"
            continue
        cands.sort(key=lambda x: -x[0])
        places: list = []          # the same printed lines read by another engine are one place, not a second one
        for r, run in cands:
            b = _union([x["box"] for x in run])
            if not any(min(b[3], q[3]) - max(b[1], q[1]) > 0.5 * min(b[3] - b[1], q[3] - q[1])
                       and min(b[2], q[2]) - max(b[0], q[0]) > 0.5 * min(b[2] - b[0], q[2] - q[0]) for q in places):
                places.append(b)
                run[0]["_keep"] = True
            else:
                run[0]["_keep"] = False
        cands = [(r, run) for r, run in cands if run[0].pop("_keep")]
        pick = None
        if len(cands) == 1 or cands[0][0] - cands[1][0] >= REST_LEAD:
            pick = cands[0][1]
        else:                       # spelt alike in several places: only the one between the rows placed around it
            before = next((placed_box[r] for r in reversed(order[:i]) if r in placed_box), None)
            after = next((placed_box[r] for r in order[i + 1:] if r in placed_box), None)

            def between(run):
                b = _union([x["box"] for x in run])
                if before and not (b[1] >= before[1] - H and min(b[2], before[2]) > max(b[0], before[0])):
                    return False
                if after and not (b[3] <= after[3] + H and min(b[2], after[2]) > max(b[0], after[0])):
                    return False
                return bool(before or after)
            ok = [run for r, run in cands if r >= cands[0][0] - REST_LEAD and between(run)]
            if len(ok) == 1:
                pick = ok[0]
            else:
                why[rid] = f"printed alike in {len(cands)} places: not placed by its words alone"
        if pick is None:
            continue
        c, ws = 0, []
        for seg in pick:
            taken.add(id(seg))
            spent.append(seg["box"])
            for t in seg["toks"]:
                used.add(id(t))
                f = tfold(t["text"])
                pos = _find(F, f, c - 2, c + max(30, 3 * len(f)))
                if pos is None:
                    pos = min(c, max(0, len(F) - 1))
                ws.append((t, pos, min(len(F), pos + len(f))))
                c = max(c, pos + len(f))
        got[rid] = ws
        placed_box[rid] = _union([t["box"] for t, _, _ in ws])
    return why


def _extend(got: dict, cand: list[dict], H: float, texts: dict, roles: dict) -> None:
    """Words no row took that stand right beside a row's words on the same printed line join it: a lone '4.', '=', 'x,' or the end of a
    formula the OCR read otherwise; a display also takes its printed number '(4)' at the line's end, and the words of its fraction lines."""
    import re
    taken = {id(w[0]) for ws in got.values() for w in ws}
    held = [w[0]["box"] for ws in got.values() for w in ws]

    def twice(t):
        """The same printed word as one a row already has, read by the other engine: it is not free."""
        b = t["box"]
        return any(min(b[3], q[3]) - max(b[1], q[1]) > 0.5 * min(b[3] - b[1], q[3] - q[1])
                   and min(b[2], q[2]) - max(b[0], q[0]) > 0.5 * min(b[2] - b[0], q[2] - q[0]) for q in held)
    free = [t for t in cand if id(t) not in taken and not twice(t)]
    for rid, ws in got.items():
        if not ws:
            continue
        disp = roles.get(rid) == "display"
        tag = re.search(r"\\tag\{([^}]*)\}|\((\d{1,3}[a-z]?)\)\s*$", texts.get(rid) or "")
        for _ in range(4):
            added = False
            groups = [ws] if disp else _line_groups(ws, H)
            for grp in groups:
                b = _union([w[0]["box"] for w in grp])
                h = b[3] - b[1]
                for t in list(free):
                    y = pin.yc(t)
                    if not (b[1] - 0.25 * h <= y <= b[3] + 0.25 * h):
                        continue
                    if not disp and abs(y - (b[1] + b[3]) / 2) > 0.45 * max(h, H):
                        continue
                    # beside the row's words as its own words are beside each other: no farther than the row's word spacing on this
                    # line (a display's parts stand further apart). What lies across a gutter is another text's, or a table's.
                    xs = sorted(w[0]["box"] for w in grp)
                    sp = sorted(max(0.0, q[0] - p_[2]) for p_, q in zip(xs, xs[1:]))
                    reach = 2.5 * H if disp else max(1.6 * (sp[len(sp) // 2] if sp else 0.0), 0.7 * H)
                    near = t["box"][2] >= b[0] - reach and t["box"][0] <= b[2] + reach
                    is_tag = bool(tag) and re.fullmatch(r"\(\s*" + re.escape(tag.group(1) or tag.group(2)) + r"\s*\)\.?", t["text"].strip())
                    if near or is_tag:
                        at = min(w[1] for w in grp) if t["box"][2] <= b[0] + 1 else max(w[2] for w in grp)
                        ws.append((t, at, at))     # no letters of the row's text: its place only
                        free.remove(t)
                        added = True
            if not added:
                break


def _line_groups(ws: list[tuple[dict, int, int]], H: float) -> list[list[tuple[dict, int, int]]]:
    out: list = []
    for w in sorted(ws, key=lambda w: (pin.yc(w[0]), w[0]["box"][0])):
        if out and abs(pin.yc(w[0]) - statistics.mean(pin.yc(x[0]) for x in out[-1])) < 0.6 * H:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(g, key=lambda w: w[0]["box"][0]) for g in out]


# ---- the type, measured on the ink -----------------------------------------------------------------------------------------

def measure(g, box, height_pt: float, text: str) -> dict:
    """Baseline, x-height and ascender (or cap) height of one printed line, from the ink in its box: the baseline is the lowest row
    of pixels still dense with ink (descenders are sparse), the top the first row with any ink, the x-height where the dense band
    starts. Size in points = ascender / 0.72."""
    if g is None or not box:
        return {}
    Hp, Wp = g.shape
    y0, y1 = int(box[1] / 1000 * Hp), int(box[3] / 1000 * Hp) + 1
    x0, x1 = int(box[0] / 1000 * Wp), int(box[2] / 1000 * Wp) + 1
    if y1 - y0 < 4 or x1 - x0 < 2:
        return {}
    crop = g[max(0, y0 - 2):min(Hp, y1 + 2), max(0, x0):min(Wp, x1)]
    prof = (crop < 140).sum(axis=1)
    m = int(prof.max()) if prof.size else 0
    if m < 2:
        return {}
    dense = [i for i, v in enumerate(prof) if v >= 0.35 * m]
    anyink = [i for i, v in enumerate(prof) if v >= max(2, 0.04 * m)]
    if not dense or not anyink:
        return {}
    base, top = dense[-1], anyink[0]
    xh_top = next((i for i, v in enumerate(prof) if v >= 0.5 * m), top)
    pt = height_pt / Hp
    lower = any(ch.islower() for ch in text if ch.isalpha())
    asc_pt = round((base - top + 1) * pt, 2)
    out = {"baseline": round((max(0, y0 - 2) + base + 1) / Hp * 1000, 1), "x_height_pt": round((base - xh_top + 1) * pt, 2) if lower else None,
           "asc_pt": asc_pt, "size_pt": round(asc_pt / SIZE_PER_ASC, 1),
           "type_how": "ink: ascender height" if any(ch in "bdfhklt" for ch in text) else "ink: cap height"}
    return out


def styles(marked: str | None, plain: str, span: tuple[int, int] | None = None) -> dict:
    """The share of a row's (or a line's) printed characters in each kind of formatting, from its markup."""
    if not marked:
        return {}
    kinds: list[set] = []

    def walk(nodes, ks):
        for nd in nodes:
            if isinstance(nd, str):
                kinds.extend(set(ks) for _ in nd)
            elif nd[0] == "math":
                kinds.extend(set(ks) | {"math"} for _ in nd[1])
            elif nd[0] == "display":
                kinds.extend(set(ks) | {"display"} for _ in markup.display_plain(nd[1]))
            else:
                walk(nd[1], ks | {nd[0]})
    walk(markup.parse(marked), set())
    if len(kinds) != len(plain):
        return {}
    a, b = span or (0, len(plain))
    sel = [k for ch, k in zip(plain[a:b], kinds[a:b]) if not ch.isspace()]
    if not sel:
        return {}
    cnt = collections.Counter(x for k in sel for x in k)
    return {k: round(v / len(sel), 2) for k, v in sorted(cnt.items()) if v / len(sel) >= 0.02}


# ---- the element ------------------------------------------------------------------------------------------------------------

def _figure_boxes(el: Element) -> list[list[float]]:
    """Boxes of the other figures on the page (their lettering is not running text)."""
    out = []
    d = lib.source_dir(el.ref.slug) / "pages" / f"{el.ref.page:04d}"
    for p in sorted(d.glob("*/events.jsonl")):
        if p.parent.name == el.ref.element:
            continue
        try:
            o = Element(lib.Ref(el.ref.slug, el.ref.page, p.parent.name))
            ost = o.state()
        except Exception:          # noqa: BLE001
            continue
        if ost.get("kind") != "figure" or ost.get("retired"):
            continue
        box = (ost.get("figure") or {}).get("box")
        if not box and ost.get("base"):          # a figure read before figures kept their own record: the box its reading was made on
            try:
                box = o.reading(ost["base"]).get("box")
            except Exception:          # noqa: BLE001
                box = None
        if box:
            out.append(box)
    return out


def _spans(text: str, at: list[int], groups: list[list[tuple[dict, int, int]]]) -> list[tuple[int, int]]:
    """Each printed line's part of the row's text: cut between the last letter found on one line and the first on the next, at a space."""
    n = len(text)
    firsts = [at[min(len(at) - 1, min(w[1] for w in g))] if at else 0 for g in groups]
    lasts = [at[min(len(at) - 1, max(w[2] for w in g) - 1)] + 1 if at else n for g in groups]
    cuts = [0]
    for i in range(len(groups) - 1):
        a, b = lasts[i], max(lasts[i], firsts[i + 1])
        k = text.rfind(" ", a, b + 1)
        cut = k + 1 if k >= a else (a if text[a:a + 1] in ("-", "‐") else b)
        if text[cut - 1:cut] == "-" and cut < b:
            cut = cut
        cuts.append(max(cuts[-1], min(n, cut)))
    cuts.append(n)
    return [(cuts[i], cuts[i + 1]) for i in range(len(groups))]


def place(el: Element, st: dict | None = None, toks: list[dict] | None = None, measure_type: bool = True) -> dict:
    """{"lines": {row: [line]}, "blocks": {row: block}, "counts": {...}} for a text or figure element (see the module doc)."""
    st = st or el.state()
    slug, page = el.ref.slug, el.ref.page
    from . import viewer
    w_pt, h_pt = viewer.page_size(slug, page)
    toks = page_tokens(slug, page) if toks is None else toks
    col = st["columns"][-1]["id"] if st["columns"] else "text"
    rows = [(rid, cells.get(col) or " ".join(v for v in cells.values() if v)) for rid, cells in st["rows"].items()]
    try:                    # a line of a contents list is its label, title and page number together, as printed on one line
        from . import contents as _C
        if st["kind"] == "table" and _C.is_contents(el, st):
            rows = [(rid, " ".join(v for v in cells.values() if v)) for rid, cells in st["rows"].items()]
    except Exception:          # noqa: BLE001
        pass
    roles = {r: v.get("role") for r, v in (st.get("roles") or {}).items()}
    marked = st.get("marked") or {}
    hand = {r: e["box"] for (r, c), e in pin.agent_boxes(el, st).items()}
    rbox = dict(st.get("boxes") or {})
    figure = st["kind"] == "figure"
    fbox = (st.get("figure") or {}).get("box")
    lines: dict = {r: [] for r, _ in rows}
    blocks: dict = {}
    H = 4.0
    if toks:
        H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4) * (pin.LINE_PER_INK if words.fitted(toks) else 1.0)
    got: dict = {r: [] for r, _ in rows}
    region, others = None, []
    if toks and figure:
        region = [fbox[0] - 15, fbox[1] - 15, fbox[2] + 15, fbox[3] + 60] if fbox else [0, 0, 1000, 1000]
        cand = [t for t in toks if _inside(t, region)]
        used: set = set()
        for rid, text in rows:
            f = tfold(text)
            if not f:
                continue
            near = rbox.get(rid)
            if roles.get(rid) == "caption" or len(f) > 3:
                ws, share = pin._match_text(text, sorted(cand, key=lambda t: t["box"][0]), H, lines=True)
                if ws and share >= 0.5:
                    got[rid] = [(t, 0, len(f)) for t in ws]
                continue
            hits = [t for t in cand if tfold(t["text"]) == f and id(t) not in used]
            if near:
                hits.sort(key=lambda t: abs(pin.xc(t) - (near[0] + near[2]) / 2) + abs(pin.yc(t) - (near[1] + near[3]) / 2))
                hits = [t for t in hits if abs(pin.xc(t) - (near[0] + near[2]) / 2) < 60 and abs(pin.yc(t) - (near[1] + near[3]) / 2) < 60]
            if hits:
                used.add(id(hits[0]))
                got[rid] = [(hits[0], 0, len(f))]
    elif toks:
        others = _figure_boxes(el)
        region = (el.reading(st["base"]).get("box") if st.get("base") else None)
        cand = [t for t in toks if not any(_inside(t, b, 2) for b in others) and (not region or _inside(t, region, 10))]
        cand = split_across(cand, rows)
        if os.environ.get("DIGA_OLD_MATCH"):
            segs = reading_order(cand, H)
            got = match_rows(rows, segs, near=rbox)
            match_rest(rows, got, segs, H, words.regions(slug, page))
        else:
            got = locate(rows, cand, H)
        _extend(got, cand, H, dict(rows), roles)
    g = gray(slug, page) if measure_type else None
    is_part: dict = {}
    try:
        base = el.reading(st["base"]) if st.get("base") else {}
        is_part = {r["id"]: r["part"] for r in base.get("rows") or [] if r.get("part")}
        is_part.update({r: v["part"] for r, v in (st.get("struct") or {}).items() if v.get("part")})
        for r, v in (st.get("struct") or {}).items():
            if "part" in v and not v["part"]:
                is_part.pop(r, None)
    except Exception:          # noqa: BLE001
        pass
    for rid, text in rows:
        F, at = folded(text)
        role = roles.get(rid)
        mk = marked.get((rid, col))
        if rid in hand:
            blocks[rid] = {"box": hand[rid], "how": "hand", "text": text}
            lines[rid] = [{"box": hand[rid], "text": text, "span": [0, len(text)], "how": "hand"}]
            continue
        ws = got.get(rid) or []
        found = sum(w[2] - w[1] for w in ws)
        if ws and (found >= max(1, min(len(F), 0.3 * len(F))) or figure):
            disp = role == "display" or "display" in styles(mk, text)
            groups = [ws] if disp or figure else _line_groups(ws, H)
            spans = [(0, len(text))] if len(groups) == 1 else _spans(text, at, groups)
            lb = []
            for gi, (grp, sp) in enumerate(zip(groups, spans)):
                box = _union([w[0]["box"] for w in grp])
                if g is not None and not figure:
                    # never into another row's words on the same line (a heading that ends where the paragraph begins: '62. … — Let')
                    theirs = [w[0]["box"] for r2, ws2 in got.items() if r2 != rid for w in ws2]
                    for q in theirs:        # two rows' words that overlap on one line (two engines cut the line differently): halfway
                        if min(box[3], q[3]) - max(box[1], q[1]) <= 0.5 * min(box[3] - box[1], q[3] - q[1]):
                            continue
                        if box[0] < q[0] < box[2] < q[2]:
                            box = [box[0], box[1], round((q[0] + box[2]) / 2, 1), box[3]]
                        elif q[0] < box[0] < q[2] < box[2]:
                            box = [round((box[0] + q[2]) / 2, 1), box[1], box[2], box[3]]
                    box, added = ink_extend(g, box, H, region if not figure else None, others + theirs)
                else:
                    added = [0.0, 0.0]
                L = {"box": box, "text": text[sp[0]:sp[1]].strip(), "span": [sp[0], sp[1]], "how": "token"}
                if added[0] > 1.5 or added[1] > 1.5:
                    L["ink_extended"] = added          # permille added left and right: marks the OCR left out
                if gi < len(groups) - 1 and sp[1] > 0 and text[sp[1] - 1:sp[1]].isalpha() and text[sp[1]:sp[1] + 1].isalpha():
                    L["hyphen"] = True
                if disp:
                    L.update(type_how="unmeasured", type_why="a display: its height is the formula's, not the type's")
                elif g is not None:
                    L.update(measure(g, box, h_pt, L["text"]))
                sty = styles(mk, text, sp)
                if sty:
                    L["style"] = sty
                lb.append(L)
            lines[rid] = lb
            B = {"box": _union([L["box"] for L in lb]), "how": "token", "text": text}
            missing = []
            if F and ws:
                lo, hi = min(w[1] for w in ws), max(w[2] for w in ws)
                if lo >= 3:
                    missing.append({"span": [0, at[lo]], "text": text[:at[lo]]})
                if len(F) - hi >= 3:
                    missing.append({"span": [at[hi], len(text)], "text": text[at[hi]:]})
            if missing:
                for m in missing:
                    m["why"] = "not found beside the rest of the row (the OCR read it otherwise, or missed it)"
                B["missing"] = missing
            blocks[rid] = B
            continue
        if rbox.get(rid):
            blocks[rid] = {"box": rbox[rid], "how": "reading", "text": text}
            lines[rid] = [{"box": rbox[rid], "text": text, "span": [0, len(text)], "how": "reading"}]
            continue
        if rid in is_part:               # the block is a table or a figure of the page: it is where that part is, not placed as text
            blocks[rid] = {"box": None, "how": "unplaced", "text": text, "type": None, "part": is_part[rid],
                           "why": f"this block is {is_part[rid]}: it stands where that part does"}
            continue
        blocks[rid] = {"box": None, "how": "unplaced", "text": text, "type": None,
                       "why": (f"no word reads '{F[:30]}' anywhere on the page" if toks else
                               f"no word boxes for this page yet (dig-a ocr {slug} {page})")}
    if not figure:
        _gaps(el, st, rows, roles, blocks, lines, toks, g, H)
    _types(rows, roles, blocks, lines, marked, col, w_pt, h_pt)
    cnt = collections.Counter(b["how"] for b in blocks.values())
    counts = {"rows": len(rows), "placed": sum(v for k, v in cnt.items() if k != "unplaced"), "token": cnt["token"], "hand": cnt["hand"],
              "reading": cnt["reading"], "ink": cnt["ink"], "layout": cnt["layout"], "unplaced": cnt["unplaced"],
              "lines": sum(len(v) for v in lines.values()), "partial": sum(1 for b in blocks.values() if b.get("missing")),
              "typed": sum(1 for v in lines.values() for L in v if L.get("size_pt"))}
    return {"lines": lines, "blocks": blocks, "counts": counts, "width_pt": w_pt, "height_pt": h_pt}


def _gaps(el, st, rows, roles, blocks, lines, toks, g, H):
    """Rows the words did not place, between two placed ones: the layout's regions in that gap, else its printed lines of ink."""
    order = [r for r, _ in rows]
    placed = [b["box"] for b in blocks.values() if b.get("box")]
    if not placed:
        return
    left, right = min(b[0] for b in placed), max(b[2] for b in placed)
    regs = words.regions(el.ref.slug, el.ref.page)
    others = _figure_boxes(el)
    i = 0
    while i < len(order):
        if blocks[order[i]]["how"] != "unplaced" or blocks[order[i]].get("part"):
            i += 1
            continue
        j = i
        while j < len(order) and blocks[order[j]]["how"] == "unplaced" and not blocks[order[j]].get("part"):
            j += 1
        run = order[i:j]
        above = next((blocks[order[k]]["box"] for k in range(i - 1, -1, -1) if blocks[order[k]].get("box")), None)
        below = next((blocks[order[k]]["box"] for k in range(j, len(order)) if blocks[order[k]].get("box")), None)
        y0, y1 = (above[3] if above else 0.0), (below[1] if below else 1000.0)
        i = j
        if y1 - y0 < 3:
            continue
        taken = [b["box"] for b in blocks.values() if b.get("box")]
        free = lambda b: not any(min(b[3], t[3]) - max(b[1], t[1]) > 0.5 * (b[3] - b[1]) and min(b[2], t[2]) > max(b[0], t[0]) for t in taken)
        rg = [r["box"] for r in regs if r.get("label") not in ("image", "figure", "header", "number", "footer")
              and r["box"][1] >= y0 - 2 and r["box"][3] <= y1 + 2 and free(r["box"])]
        bands, how = sorted(rg, key=lambda b: b[1]), "layout"
        if not bands and g is not None:
            bands, how = _ink_bands(g, [left, y0, right, y1], others, H), "ink"
        if not bands:
            continue
        if len(run) == 1:
            pairs = [(run[0], _union(bands))]
        elif len(run) == len(bands):
            pairs = list(zip(run, bands))
        else:
            for r in run:
                blocks[r]["why"] = (f"{len(run)} rows and {len(bands)} printed {'regions' if how == 'layout' else 'lines of ink'} "
                                    "between the rows placed around them: not paired")
            continue
        for r, b in pairs:
            text = blocks[r]["text"]
            blocks[r] = {"box": b, "how": how, "text": text}
            lines[r] = [{"box": b, "text": text, "span": [0, len(text)], "how": how}]


def _ink_bands(g, box, others, H) -> list[list[float]]:
    """Printed lines of ink inside a box (permille), the figures on the page left out; each a box round its ink."""
    Hp, Wp = g.shape
    x0, y0, x1, y1 = int(box[0] / 1000 * Wp), int(box[1] / 1000 * Hp) + 1, int(box[2] / 1000 * Wp) + 1, int(box[3] / 1000 * Hp)
    if y1 - y0 < 3 or x1 - x0 < 3:
        return []
    ink = g[y0:y1, x0:x1] < 140
    for b in others:
        bx0, by0, bx1, by1 = int(b[0] / 1000 * Wp) - x0, int(b[1] / 1000 * Hp) - y0, int(b[2] / 1000 * Wp) - x0, int(b[3] / 1000 * Hp) - y0
        ink[max(0, by0):max(0, by1), max(0, bx0):max(0, bx1)] = False
    prof = ink.sum(axis=1)
    gap = max(2, int(0.35 * H / 1000 * Hp))
    rows = [i for i, v in enumerate(prof) if v >= 3]
    bands, cur = [], []
    for i in rows:
        if cur and i - cur[-1] > gap:
            bands.append(cur)
            cur = []
        cur.append(i)
    if cur:
        bands.append(cur)
    out = []
    for b in bands:
        if len(b) < 3:
            continue
        cols = ink[b[0]:b[-1] + 1].sum(axis=0).nonzero()[0]
        if not len(cols):
            continue
        out.append([round((x0 + cols[0]) / Wp * 1000, 1), round((y0 + b[0]) / Hp * 1000, 1),
                    round((x0 + cols[-1] + 1) / Wp * 1000, 1), round((y0 + b[-1] + 1) / Hp * 1000, 1)])
    return out


def _types(rows, roles, blocks, lines, marked, col, w_pt, h_pt):
    """Each block's type: size, leading, alignment, indent and measure (in ems of the body type), style shares from the markup."""
    sizes = [L["size_pt"] for v in lines.values() for L in v if L.get("size_pt")]
    body = statistics.median(sizes) if sizes else None
    boxes = [b["box"] for r, b in blocks.items() if b.get("box") and roles.get(r) not in ("running-head", "page-number", "signature")]
    if not boxes:
        return
    cl, cr = min(b[0] for b in boxes), max(b[2] for b in boxes)
    pt = h_pt / 1000.0
    prev_last = None
    for rid, text in rows:
        B = blocks[rid]
        if not B.get("box"):
            continue
        L0 = (lines.get(rid) or [None])[0]
        shared = prev_last and L0 and L0.get("box") and min(prev_last[1]["box"][3], L0["box"][3]) - max(prev_last[1]["box"][1], L0["box"][1]) > \
            0.5 * min(prev_last[1]["box"][3] - prev_last[1]["box"][1], L0["box"][3] - L0["box"][1]) and L0["box"][0] > prev_last[1]["box"][0]
        run_in = prev_last[0] if shared else None
        ll = [x for x in lines.get(rid) or [] if x.get("box")]
        prev_last = (rid, ll[-1]) if ll else None
        Ls = [L for L in lines.get(rid) or [] if L.get("box")]
        sz = [L["size_pt"] for L in Ls if L.get("size_pt")]
        size = round(statistics.median(sz), 1) if sz else None
        em = size or body or 10.0                    # points; x permille are of the page width
        b = B["box"]
        T = {"size_pt": size, "size_how": "median of the lines' ascender / cap height" if size else "unmeasured"}
        bl = [L["baseline"] for L in Ls if L.get("baseline")]
        if len(bl) >= 2:
            T.update(leading_pt=round(statistics.median(y - x for x, y in zip(bl, bl[1:])) * pt, 2), leading_how="baseline to baseline")
        else:
            T.update(leading_pt=None, leading_how="unmeasured: one line")
        width = cr - cl
        if len(Ls) >= 2:
            ends = [L["box"][2] for L in Ls[:-1]]
            # justified: every line but the last ends flush, against the block's right edge or (lines set beside a figure) with the others
            # cut short at the same place
            flush = lambda e: abs(e - b[2]) < 0.012 * width or sum(1 for f in ends if abs(f - e) < 0.012 * width) >= 2
            T["align"] = "justified" if all(flush(e) for e in ends) else "left"
            T["align_how"] = "line ends against the block's measure"
            first, rest = Ls[0]["box"][0], statistics.median(L["box"][0] for L in Ls[1:])
            T["indent_em"], T["indent_how"] = round((first - rest) / 1000 * w_pt / em, 2), "first line against the others"
            short = [i for i, L in enumerate(Ls[:-1]) if L["box"][2] < b[2] - 0.03 * width]
            if short:
                T["short_lines"] = short
                for i in short:
                    Ls[i]["short"] = True
        else:
            mid = (b[0] + b[2]) / 2
            if b[2] - b[0] > 0.9 * width:
                T["align"] = "full"
            elif abs(mid - (cl + cr) / 2) < 0.03 * width and b[0] - cl > 0.05 * width:
                T["align"] = "centred"
            elif cr - b[2] < 0.02 * width and b[0] - cl > 0.3 * width:
                T["align"] = "right"
            else:
                T["align"] = "left"
            T["align_how"] = "one line against the text column"
            T["indent_em"], T["indent_how"] = round((b[0] - cl) / 1000 * w_pt / em, 2), "from the text column's left edge"
        if run_in:          # a paragraph run in after a heading on its printed line: no indent of its own
            T.update(indent_em=None, indent_how="run in after the row before on its printed line: no indent of its own", run_in_after=run_in)
            if len(Ls) == 1:
                T["align_how"] = f"the printed line it shares with {run_in}"
        T["measure_em"] = round((b[2] - b[0]) / 1000 * w_pt / em, 1)
        st_ = styles(marked.get((rid, col)), text)
        T["style"], T["style_how"] = st_, ("markup" if marked.get((rid, col)) else "markup: none recorded")
        B["type"] = T


# ---- stored and viewed -----------------------------------------------------------------------------------------------------

def path(el: Element):
    return el.dir / "lines.json"


def write(el: Element, by: str | None = None, toks=None) -> dict:
    """Place the element's rows and keep it as lines.json (with a `lines` event)."""
    st = el.state()
    got = place(el, st, toks)
    side = {"version": st["version"], "fp": pin.fingerprint(st), "hand": _hand_sig(el, st), "code": CODE, "made": lib.now(), **got}
    lib.write_json(path(el), side)
    el._append("lines", lib.who(by), version=st["version"], **{k: v for k, v in got["counts"].items() if v})
    return side


def _hand_sig(el, st) -> str:
    return ";".join(f"{r}/{c}={e['n']}" for (r, c), e in sorted(pin.agent_boxes(el, st).items()))


def view(el: Element, st: dict) -> dict:
    """{"lines", "blocks", "lines_info"} for the element view: the stored placement when current, else placed now when the page has
    words or the reading gave boxes (not stored), else empty with why."""
    if st["kind"] not in ("text", "figure") and not (st["kind"] == "table" and len(st["columns"]) == 1):
        return {"lines": {}, "blocks": {}, "lines_info": None}
    side = lib.read_json(path(el))
    stale = bool(side) and (side.get("version") != st["version"] or side.get("fp") != pin.fingerprint(st) or side.get("hand") != _hand_sig(el, st))
    if side and not stale and side.get("code") == CODE:
        info = {"made": side.get("made"), "code": side.get("code"), "stale": False, "outdated": False, "counts": side["counts"],
                "width_pt": side.get("width_pt"), "height_pt": side.get("height_pt")}
        return {"lines": side["lines"], "blocks": side["blocks"], "lines_info": info}
    try:
        got = place(el, st)
    except Exception as e:          # noqa: BLE001  (a page that cannot be placed still shows its text)
        return {"lines": {}, "blocks": {}, "lines_info": {"made": None, "code": CODE, "stale": bool(side), "outdated": False, "counts": None,
                                                          "why": f"placing failed: {e}"}}
    info = {"made": None, "code": CODE, "stale": stale, "outdated": bool(side) and side.get("code") != CODE, "counts": got["counts"],
            "width_pt": got["width_pt"], "height_pt": got["height_pt"], "live": True}
    return {"lines": got["lines"], "blocks": got["blocks"], "lines_info": info}
