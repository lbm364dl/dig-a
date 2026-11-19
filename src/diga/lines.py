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
import re

import collections
import difflib
import statistics
import unicodedata

from . import lib, markup, pin, words
from .element import Element

CODE = 6
# 3: rows the walk left are looked for among the printed lines no row took, by what they spell (match_rest)
# 4: a text is found by what it spells, with no order or layout assumed (locate); beside a box drawn by hand, where the words spell
#    the whole text; a line end where the text's join looks wrong is marked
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


RUN_MIN = 6        # letters a run of printed words must spell to say where a text is, unless it spells the whole of it
LINK_GAP = 16      # letters of a text that may lie unfound between two stretches that still continue each other (a misread word)
ALONE = 0.3        # a stretch that nothing continues stands only if it is this share of its text


def locate(rows: list[tuple[str, str]], toks: list[dict], H: float, spelt: dict | None = None) -> dict[str, list[tuple[dict, int, int]]]:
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
    # The same words printed in more places than the texts have for them (one row 'AGRICULTURE', the running head printed twice):
    # spelling cannot say which printing is the row's. Such a run is taken only where it continues text already found.
    seen_at: dict = {}                 # what is spelt -> the places it is printed (two engines' readings of one place are one place)
    for r in runs:
        places_ = seen_at.setdefault(r["f"], [])
        b_ = r["box"]
        if not any(min(b_[3], q[3]) - max(b_[1], q[1]) > 0.5 * min(b_[3] - b_[1], q[3] - q[1]) and
                   min(b_[2], q[2]) - max(b_[0], q[0]) > 0.3 * min(b_[2] - b_[0], q[2] - q[0]) for q in places_):
            places_.append(b_)
    crowded = {f for f, ps in seen_at.items() if len(ps) > len({c for r in runs if r["f"] == f for c in r["cands"]})}
    if spelt is not None:              # for the caller's "why not": how many places spell a row's whole text
        for rid_, Fr_ in F.items():
            if Fr_ in seen_at:
                spelt[rid_] = len(seen_at[Fr_])

    def continues_any(run, ok):
        n = len(run["f"])
        me = {"box": run["box"], "ln": line_of[id(run["toks"][0])]}
        return [c for c in ok if any(continues({**me, "s": c[1], "e": c[1] + n}, st) for st in held[c[0]])]
    by_len = sorted(runs, key=lambda r: (-len(r["f"]), line_of[id(r["toks"][0])], r["box"][0]))
    later = []
    for run in by_len:                                   # what only one row can hold
        if any(id(t) in taken or twice(t) for t in run["toks"]):
            continue
        ok = viable(run)
        if run["f"] in crowded:
            later.append(run)
        elif len({rid for rid, _ in ok}) == 1:
            place_run(run, ok)
        elif ok:
            later.append(run)
    later.sort(key=lambda r: (line_of[id(r["toks"][0])], r["box"][0]))
    for run in later:                                    # the same words in several rows: each printing to the row it continues,
        if any(id(t) in taken or twice(t) for t in run["toks"]):     # else to the first row still without them, in the order of the page
            continue
        ok = viable(run)
        if ok and run["f"] in crowded:
            ok = continues_any(run, ok)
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

def _table_cells(el: Element) -> list[list[float]]:
    """The boxes of the cells of the page's tables, as pinned (their words are the tables', not a text's)."""
    out = []
    d = lib.source_dir(el.ref.slug) / "pages" / f"{el.ref.page:04d}"
    for p in sorted(d.glob("*/events.jsonl")):
        if p.parent.name == el.ref.element:
            continue
        try:
            o = Element(lib.Ref(el.ref.slug, el.ref.page, p.parent.name))
            ost = o.state()
            if ost.get("kind") != "table" or ost.get("retired") or len(ost["columns"]) < 2 or pin.text_like(o, ost):
                continue
            side = pin.load(o, ost)
            if side and not side.get("stale"):
                out += [c["box"] for c in side.get("cells") or [] if c.get("box") and c.get("how") in ("token", "crop", "ink", "agent")]
        except Exception:          # noqa: BLE001
            continue
    return out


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
        theirs_ = _table_cells(el)      # a printed word is one part's: what a table's cells hold is not running text
        cand = [t for t in toks if not any(_inside(t, b, 2) for b in others) and (not region or _inside(t, region, 10))
                and not any(_inside(t, b, 0.5) for b in theirs_)]
        cand = split_across(cand, rows)
        spelt = {}
        got = locate(rows, cand, H, spelt)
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
        ws = got.get(rid) or []
        found = sum(w[2] - w[1] for w in ws)
        if rid in hand:
            # A box drawn by hand is the agent's word and stands. Where the print's own words spell the whole text somewhere else,
            # that is said beside it (`by_words`), for the agent to look at: the box may date from before the words could be found.
            blocks[rid] = {"box": hand[rid], "how": "hand", "text": text}
            if ws and F and found >= 0.9 * len(F):
                blocks[rid]["by_words"] = [round(v, 1) for v in _union([w[0]["box"] for w in ws])]
            lines[rid] = [{"box": hand[rid], "text": text, "span": [0, len(text)], "how": "hand"}]
            continue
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
                if gi < len(groups) - 1 and not disp and not figure:
                    # The print breaks a word here (the line's last word ends in a hyphen). In the text the two halves are then one
                    # word ('follows'), or a word with its own hyphen ('grain-crops'). A space between them is neither.
                    last = max(grp, key=lambda w: w[0]["box"][0])[0]["text"].rstrip()
                    if len(last) > 2 and last[-1] in "-‐‑¬" and last[-2].isalpha():
                        e = sp[1]
                        while e > 0 and text[e - 1] in " -‐‑":
                            e -= 1                       # just after the last letter of this line's part of the text
                        after = text[e:e + 3]
                        how = "hyphen and space" if after[:2] in ("- ", "‐ ") else \
                            "two words" if after[:1] == " " and after[1:2].islower() else None
                        if how:
                            a0 = text.rfind(" ", 0, e) + 1
                            b0 = text.find(" ", e + len(after[:2].rstrip()) + 1)
                            L["join"] = {"printed": last, "text": text[a0:(b0 if b0 > 0 else len(text))].strip(), "how": how}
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
            rb = [max(0.0, min(1000.0, float(x))) for x in rbox[rid]]          # a place off the page is cut at the page's edge
            blocks[rid] = {"box": rb, "how": "reading", "text": text}
            lines[rid] = [{"box": rb, "text": text, "span": [0, len(text)], "how": "reading"}]
            continue
        if rid in is_part:               # the block is a table or a figure of the page: it is where that part is, not placed as text
            blocks[rid] = {"box": None, "how": "unplaced", "text": text, "type": None, "part": is_part[rid],
                           "why": f"this block is {is_part[rid]}: it stands where that part does"}
            continue
        blocks[rid] = {"box": None, "how": "unplaced", "text": text, "type": None,
                       "why": (f"'{F[:30]}' is printed alike in {spelt[rid]} places and nothing says which is this one"
                               if toks and not figure and (spelt.get(rid) or 0) > 1 else
                               f"no word reads '{F[:30]}' anywhere on the page" if toks else
                               f"no word boxes for this page yet (dig-a ocr {slug} {page})")}
    if not figure:
        _formulas(el, rows, roles, blocks, lines)
        _gaps(el, st, rows, roles, blocks, lines, toks, g, H)
    _types(rows, roles, blocks, lines, marked, col, w_pt, h_pt)
    cnt = collections.Counter(b["how"] for b in blocks.values())
    counts = {"rows": len(rows), "placed": sum(v for k, v in cnt.items() if k != "unplaced"), "token": cnt["token"], "hand": cnt["hand"],
              "reading": cnt["reading"], "ink": cnt["ink"], "layout": cnt["layout"], "unplaced": cnt["unplaced"],
              "lines": sum(len(v) for v in lines.values()), "partial": sum(1 for b in blocks.values() if b.get("missing")),
              "typed": sum(1 for v in lines.values() for L in v if L.get("size_pt"))}
    return {"lines": lines, "blocks": blocks, "counts": counts, "width_pt": w_pt, "height_pt": h_pt}


def _formulas(el, rows, roles, blocks, lines) -> None:
    """A formula set on a line of its own is a shape, not a run of words: its parts stand over and under each other and the OCR reads
    them in pieces. What the words or the reading give is roughly where it is; the page's layout sees the formula whole. Each display
    takes the layout's formula region it overlaps most, one region to one display, in the order they are read."""
    regs = [r for r in words.regions(el.ref.slug, el.ref.page) if "formula" in str(r.get("label")) and "number" not in str(r.get("label"))]
    if not regs:
        return
    pairs = sorted(((words._iou(blocks[rid]["box"], r["box"]), rid, i) for rid, _ in rows if roles.get(rid) == "display" and blocks[rid].get("box")
                    for i, r in enumerate(regs)), reverse=True)
    done, used = set(), set()
    for v, rid, i in pairs:
        if v < 0.2 or rid in done or i in used:
            continue
        done.add(rid)
        used.add(i)
        box = [round(x, 1) for x in regs[i]["box"]]
        blocks[rid] = {**blocks[rid], "box": box, "seen_whole_by": "layout"}
        lines[rid] = [{**(lines[rid][0] if lines.get(rid) else {"text": blocks[rid]["text"], "span": [0, len(blocks[rid]["text"])], "how": blocks[rid]["how"]}),
                       "box": box}]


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


def _ink_bands(g, box, others, H, rules: bool = False) -> list[list[float]]:
    """Printed lines of ink inside a box (permille), the figures on the page left out; each a box round its ink. `rules`: a printed
    rule (a row of pixels dark over most of the box's width: the rule under a table) is left out too, so it does not join the line of
    text under it."""
    Hp, Wp = g.shape
    x0, y0, x1, y1 = int(box[0] / 1000 * Wp), int(box[1] / 1000 * Hp) + 1, int(box[2] / 1000 * Wp) + 1, int(box[3] / 1000 * Hp)
    if y1 - y0 < 3 or x1 - x0 < 3:
        return []
    ink = g[y0:y1, x0:x1] < 140
    for b in others:
        bx0, by0, bx1, by1 = int(b[0] / 1000 * Wp) - x0, int(b[1] / 1000 * Hp) - y0, int(b[2] / 1000 * Wp) - x0, int(b[3] / 1000 * Hp) - y0
        ink[max(0, by0):max(0, by1), max(0, bx0):max(0, bx1)] = False
    if rules:
        _drop_rules(ink, H / 1000 * Hp)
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


# ---- the cells of a notes table (key | text | text in another language) ----------------------------------------------------
# A notes table is typed as a table (one row a note, its key, its text, the same note in a second language) but printed as lines of
# a text. place() above places one column (the last) as the row's text, so its key and the first language were never boxed, and a
# short note printed alike in both languages ('Palestine.', '1936.') was taken on either side: every note cell of fao-crops-1952 and
# most of fao-crops-1949 and iia-1938-39 were boxed by hand, by scripts on the ink of each page. place_cells boxes each cell itself.

KEY_COLS = ("key", "mark", "sign", "note")


def notes_table(el: Element, st: dict) -> bool:
    """A table of notes (named so: cite.FN_EL) of two columns or more, one of them its keys or its notes in two languages."""
    from . import cite
    return st.get("kind") == "table" and len(st.get("columns") or []) >= 2 and bool(cite.FN_EL.match(el.ref.element or "")) \
        and bool(note_columns(st)[1])


def note_columns(st: dict) -> tuple[str | None, list[str]]:
    """(the key column, the text columns in the table's order). A text column holds words in most of its rows; a column of short
    figures that are not printed on the note's line (the table a note belongs to, iia-1938-39 'table') is neither, and is not placed."""
    key = next((c["id"] for c in st["columns"] if c["id"] in KEY_COLS), None)
    texts = []
    for c in st["columns"]:
        if c["id"] == key:
            continue
        vs = [str(r.get(c["id"]) or "").strip() for r in st["rows"].values()]
        vs = [v for v in vs if v]
        if vs and sum(1 for v in vs if len(tfold(v)) >= 4) >= 0.5 * len(vs):
            texts.append(c["id"])
    return key, texts


def notes_region(el: Element, st: dict) -> list[float] | None:
    """Where the notes are printed: the box their reading returned, else the layout's footnote regions together, else the band under
    the page's tables (down to the page's footer or number, if the layout has one)."""
    try:
        b = el.reading(st["base"]).get("box") if st.get("base") else None
    except Exception:          # noqa: BLE001
        b = None
    if b:
        return [float(v) for v in b]
    regs = words.regions(el.ref.slug, el.ref.page)
    fn = [r["box"] for r in regs if "footnote" in str(r.get("label"))]
    if fn:
        return _union(fn)
    cells = _table_cells(el)
    if not cells:
        return None
    top = max(c[3] for c in cells)
    foot = [r["box"][1] for r in regs if r.get("label") in ("footer", "number") and r["box"][1] > top]
    x0, x1 = min(c[0] for c in cells), max(c[2] for c in cells)
    return [max(0.0, x0 - 20), top, min(1000.0, x1 + 20), min(foot) if foot else 1000.0]


def _sides(tcols: list[str], placed: dict, region: list[float] | None, g) -> dict[str, list[float]]:
    """Each text column's x-range on the page. Notes printed in two languages side by side (EN on the left half, FR on the right) are
    cut at the gutter between the columns' x-ranges, measured on the rows placed with confidence (long texts, or a hand box). Columns
    that stand over each other (one language under the other) share the page's width. Without evidence for a column, the gutter of
    the notes' ink is taken, the columns in the table's order from left to right."""
    full = [region[0], region[2]] if region else [0.0, 1000.0]
    out = {c: list(full) for c in tcols}
    if len(tcols) < 2:
        return out
    meds = {c: statistics.median((b[0] + b[2]) / 2 for b in placed[c]) for c in tcols if placed.get(c)}
    if len(meds) == len(tcols):
        order = sorted(tcols, key=lambda c: meds[c])
        cuts = []
        for a, b in zip(order, order[1:]):
            if meds[b] - meds[a] < 100:
                return out          # over each other, not side by side
            ra, lb = max(x[2] for x in placed[a]), min(x[0] for x in placed[b])
            cuts.append((ra + lb) / 2 if ra < lb else (meds[a] + meds[b]) / 2)
    elif g is not None and region and len(tcols) == 2:
        cut = _gutter(g, region)
        if cut is None:
            return out
        order, cuts = list(tcols), [cut]
    else:
        return out
    edges = [full[0]] + cuts + [full[1]]
    return {c: [edges[i], edges[i + 1]] for i, c in enumerate(order)}


def _gutter(g, region: list[float]) -> float | None:
    """The middle of the widest stretch with no ink down the notes' region, in its middle half (the gutter between two languages)."""
    Hp, Wp = g.shape
    x0, y0, x1, y1 = int(region[0] / 1000 * Wp), int(region[1] / 1000 * Hp), int(region[2] / 1000 * Wp), int(region[3] / 1000 * Hp)
    if x1 - x0 < 20 or y1 - y0 < 3:
        return None
    ink = (g[y0:y1, x0:x1] < 140).sum(axis=0) > 0
    xs = ink.nonzero()[0]
    if not len(xs):
        return None
    a, b = xs[0], xs[-1]
    lo, hi = a + (b - a) // 4, b - (b - a) // 4
    best, cur = (0, None), None
    for x in range(lo, hi + 1):
        if not ink[x]:
            cur = x if cur is None else cur
            if x - cur + 1 > best[0]:
                best = (x - cur + 1, (cur + x) / 2)
        else:
            cur = None
    if best[1] is None or best[0] < 0.02 * Wp:
        return None
    return round((x0 + best[1]) / Wp * 1000, 1)


def key_run(g, line: list[float], key: str, lo: float = 0.0, kx: float | None = None) -> tuple[list[float], float] | None:
    """The note's key printed at the start of its first line: (the key's box, the x where the text after it begins), or None. The
    line's ink is looked at from a little left of its box (the OCR often leaves a small key out) up to its end, cut into runs at gaps of
    a fifth of the line's height; the key is the first runs when they are no wider than its characters can be and the text follows
    close after them. `lo`: nothing left of it is this line's (another note printed before it on the same line). `kx`: where the
    other notes' keys end (permille): the key found must end there too."""
    if g is None or not line or not str(key or "").strip():
        return None
    import numpy as np
    Hp, Wp = g.shape
    n = len(str(key).strip())
    y0, y1 = max(0, int(line[1] / 1000 * Hp)), min(Hp, int(line[3] / 1000 * Hp) + 1)
    h = max(4, y1 - y0)
    cw = 0.6 * h                       # a character is never wider than this share of the line's height
    X0 = max(int(lo / 1000 * Wp), int(line[0] / 1000 * Wp - (n + 1.5) * cw), 0)
    X1 = min(Wp, int(line[2] / 1000 * Wp) + 1)
    if X1 - X0 < 4:
        return None
    band = g[y0:y1, X0:X1]
    thr = min(160, float(np.percentile(band, 90)) - 50)          # under the paper's grey (a dense line's median is ink)
    dark = band < thr
    prof = dark.sum(axis=0)
    gk = max(2, int(0.2 * h))
    runs, s, last = [], None, None
    for x, v in enumerate(prof):
        if v:
            if s is None:
                s = x
            elif x - last > gk:
                runs.append((s, last + 1))
                s = x
            last = x
    if s is not None:
        runs.append((s, last + 1))
    runs = [r for r in runs if int(prof[r[0]:r[1]].sum()) >= 4]          # a speck is not a key
    if len(runs) < 2:
        return None
    # the key is the first runs together, no wider than its characters can be, cut from the text at the widest gap they leave
    # (a narrow '1' stands apart from the '2' of '12' by more than the letters of a word do)
    best = None
    for m in range(len(runs) - 1):
        if runs[m][1] - runs[0][0] > n * cw + 2:
            break
        gap = runs[m + 1][0] - runs[m][1]
        if best is None or gap > best[0]:
            best = (gap, m)
    if best is None:
        return None
    a0, a1, b0 = runs[0][0], runs[best[1]][1], runs[best[1] + 1][0]
    if b0 - a1 > 3 * cw or a1 - a0 < max(2, 0.15 * h):
        return None          # too far from its text, or a speck
    rest = sorted(r[1] - r[0] for r in runs[best[1] + 1:])
    if len(rest) >= 4 and rest[len(rest) // 2] < 1.3 * cw:
        return None          # the line's letters stand apart (a typescript): a gap does not tell a key from a letter
    if kx is not None and abs((X0 + a1) / Wp * 1000 - kx) > max(1.0, 0.5 * cw / Wp * 1000):
        return None
    ys = dark[:, a0:a1].any(axis=1).nonzero()[0]
    # the key's ink is whole inside its line: ink that runs on over the line's top or bottom is another line's (a key raised over
    # the line on a typescript, fao-crops-1949 p87: the piece in the line's box is the next note's key, or the text's first digit)
    m = int(0.5 * h)
    e0, e1 = max(0, y0 - m), min(Hp, y1 + m)
    col = (g[e0:e1, X0 + a0:X0 + a1] < thr).any(axis=1)
    top, bot = y0 + ys[0] - e0, y0 + ys[-1] - e0
    while top > 0 and (col[top - 1] or (top > 1 and col[top - 2])):
        top -= 1
    while bot < len(col) - 1 and (col[bot + 1] or (bot < len(col) - 2 and col[bot + 2])):
        bot += 1
    if e0 + top < y0 - 0.25 * h or e0 + bot > y1 - 1 + 0.25 * h:
        return None
    pm = lambda v, W: round(float(v) / W * 1000, 1)
    return [pm(X0 + a0, Wp), pm(e0 + top, Hp), pm(X0 + a1, Wp), pm(e0 + bot + 1, Hp)], pm(X0 + b0, Wp)


def _first_word(text: str) -> str:
    return (str(text or "").split() or [""])[0]


def place_cells(el: Element, st: dict | None = None, toks: list[dict] | None = None, g=None) -> dict[tuple, dict]:
    """{(row, col): {"box", "how", "lines"}} for the cells of a notes table, placed in reading order like the lines of a text:
      - each text column by the page's words that spell it (locate), on its own side of the page when the notes are printed in two
        languages side by side (_sides);
      - a hand box wins and stands as a placed row;
      - the rows the words did not place, by the printed lines of ink in the gap between the rows placed around them, inside the
        notes' region (notes_region), on the column's side: one band per row (a band whose ink starts in the key's place begins a
        note; the lines after it without a key continue it);
      - the key, from the ink at the start of the note's first line (key_run), and the text then begins after it.
    `how`: token (words), agent (hand), ink (the ink alone, or a key cut from its line)."""
    st = st or el.state()
    key, tcols = note_columns(st)
    if not tcols:
        return {}
    slug, page = el.ref.slug, el.ref.page
    toks = page_tokens(slug, page) if toks is None else toks
    toks = toks or []
    H, hi = 4.0, None
    if toks:
        hi = statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4
        H = hi * (pin.LINE_PER_INK if words.fitted(toks) else 1.0)
        hi = hi if words.fitted(toks) else None          # an engine's box is not the ink's height: taken from H then
    hand = {k: e["box"] for k, e in pin.agent_boxes(el, st).items()}
    others = _figure_boxes(el)
    theirs = _table_cells(el)
    rbox = None
    try:
        rbox = el.reading(st["base"]).get("box") if st.get("base") else None
    except Exception:          # noqa: BLE001
        pass
    region = notes_region(el, st)
    cand = [t for t in toks if not any(_inside(t, b, 2) for b in others) and (not region or _inside(t, region, 10 if rbox else 2 * H))
            and not any(_inside(t, b, 0.5) for b in theirs)]
    texts = {c: [(r, str(cells.get(c) or "")) for r, cells in st["rows"].items() if str(cells.get(c) or "").strip()] for c in tcols}

    def by_words(col, cs):
        rows = texts[col]
        cs = split_across(cs, rows)
        got = locate(rows, cs, H, {})          # no _extend: the words beside a note on its line are often the next note's
        out = {}
        colL = min((t["box"][0] for t in cs), default=0.0)
        colR = max((t["box"][2] for t in cs), default=1000.0)
        reach = max(25.0, 0.15 * (colR - colL))
        for r, text in rows:
            ws = got.get(r) or []
            F = folded(text)[0]
            found = sum(w[2] - w[1] for w in ws)
            if ws and found >= max(1, min(len(F), 0.3 * len(F))):
                grs = _line_groups(ws, H)
                # a note is printed on lines that follow each other: a stretch found far from the rest (the same words in another
                # note, iia-1938-39 p359 'See general observations on p. 263') is let go, the lines holding most of the text kept
                # and a text goes on to the next line only from the end of a line to the start of the next (the notes run in one after
                # another, iia-1938-39 p319: 'Average of three years.' found as 'Average of' on one line and 'three years.' on another)
                runs_, cur = [], [grs[0]]
                for a, b in zip(grs, grs[1:]):
                    ea, sb = max(w[0]["box"][2] for w in a), min(w[0]["box"][0] for w in b)
                    if pin.yc(b[0][0]) - pin.yc(a[0][0]) > 2.5 * H or ea < colR - reach or sb > colL + reach:
                        runs_.append(cur)
                        cur = []
                    cur.append(b)
                runs_.append(cur)
                grs = max(runs_, key=lambda gs: sum(w[2] - w[1] for gr in gs for w in gr))
                found = sum(w[2] - w[1] for gr in grs for w in gr)
                if found >= max(1, min(len(F), 0.3 * len(F))):
                    out[r] = (grs, found >= 0.6 * len(F) and len(F) >= 10)
        return out
    first = {c: by_words(c, cand) for c in tcols}
    sure = {c: [_union([w[0]["box"] for gr in grs for w in gr]) for r, (grs, ok) in first[c].items() if ok and (r, c) not in hand]
            + [hand[(r, c)] for r, _ in texts[c] if (r, c) in hand] for c in tcols}
    sides = _sides(tcols, sure, region, g)
    full = [region[0], region[2]] if region else [0.0, 1000.0]
    # two languages and no cut between them (no gutter in the notes' region, too few notes placed with confidence: fao-crops-1952 p28,
    # whose reading's box is the whole page): the words cannot tell a note from its alike translation ('1936-38.' '1936-38.') and the
    # ink cannot tell one language's lines from the other's. Only what the words place unambiguously is placed.
    undecided = len(tcols) >= 2 and all(sides[c] == full for c in tcols)
    out: dict = {}
    for c in tcols:
        sx0, sx1 = sides[c]
        mine = [t for t in cand if sx0 - 1 <= pin.xc(t) <= sx1 + 1]
        got = first[c] if sides[c] == full else by_words(c, mine)
        if undecided:
            got = {r: v for r, v in got.items()
                   if not any(c2 != c and pin.alike(str(st["rows"][r].get(c) or ""), str(st["rows"][r].get(c2) or "")) for c2 in tcols)}
        raw = {r: [_union([w[0]["box"] for w in gr]) for gr in got[r][0]] for r, _ in texts[c] if r in got and (r, c) not in hand}
        raw.update({r: [hand[(r, c)]] for r, _ in texts[c] if (r, c) in hand})
        for r, text in texts[c]:
            if (r, c) in hand:
                out[(r, c)] = {"box": hand[(r, c)], "how": "agent", "lines": [hand[(r, c)]]}
            elif r in got:
                ls = []
                # several notes printed on one line (iia-1938-39 p304 'a) … b) …'): a note's line is carried over the ink only up to
                # the next note's words, and only over word-sized gaps
                theirs_ = [b for r2, bs in raw.items() if r2 != r for b in bs]
                for b in raw[r]:
                    if g is not None:
                        b, _ = ink_extend(g, b, 1.2 * (hi or H / pin.LINE_PER_INK), [sx0, 0, sx1, 1000], others + theirs_)
                    ls.append([round(float(v), 1) for v in b])
                out[(r, c)] = {"box": _union(ls), "how": "token", "lines": ls}
        if g is not None and not undecided:
            _note_gaps(c, texts[c], out, g, H, [sx0, sx1], region, others, hi)
    if key and g is not None:
        ends: dict = {}          # where the keys found end, per text column: the key column of the notes
        one_line = statistics.median([x["lines"][0][3] - x["lines"][0][1] for (r, c), x in out.items() if c in tcols and x["lines"]] or [H])
        later: dict = {}         # a key taken from a later language only, kept while its first language is looked at again
        # where the column's notes begin their line (the key's place): the lower quartile of the starts of the column's placed notes'
        # first lines (one note placed too far left does not move it)
        def _low(xs):
            xs = sorted(xs)
            return xs[len(xs) // 4] if xs else 0.0
        edge = {c: _low([o["lines"][0][0] for (r2, c2), o in out.items() if c2 == c and o["lines"]]) for c in tcols}
        for sure_only in (True, False):
            for r, cells in st["rows"].items():
                k = str(cells.get(key) or "").strip()
                if not k or (sure_only and (r, key) in out):
                    continue
                got_key = (r, key) in hand or (r, key) in out
                for c in tcols:
                    x = out.get((r, c))
                    if not x or not x["lines"] or x.get("keyed"):
                        continue
                    v = str(cells.get(c) or "")
                    short = len(_first_word(v)) <= len(k) + 1
                    if sure_only and short:
                        continue           # a first word as short as the key: its ink could be taken for the key's (looked at after)
                    kx = None
                    if not sure_only:      # the second look: only where the other notes' keys end
                        if len(ends.get(c) or []) < 2:
                            continue
                        kx = statistics.median(ends[c])
                    line = x["lines"][0]
                    if line[3] - line[1] > 1.8 * one_line:
                        continue           # a "line" over two printed lines (words of two lines run together): no start to look at
                    if line[0] - edge[c] > 2.5 * one_line:
                        continue           # a note run in after another inside a line (iia-1938-39 p338 '… années. — 2) Moyenne …'):
                        #                    its words may be another note's alike words, its key's place is not known
                    same = [o["lines"][0] for (r2, c2), o in out.items() if c2 == c and r2 != r and o["lines"]
                            and min(o["lines"][0][3], line[3]) - max(o["lines"][0][1], line[1]) > 0.5 * (line[3] - line[1])
                            and o["lines"][0][2] <= line[0] + 1]
                    lo = max([b[2] for b in same] + [sides[c][0]])
                    kr = key_run(g, line, k, lo, kx)
                    if not kr:
                        continue
                    kb, tx = kr
                    if kb[3] - kb[1] > 1.3 * one_line:
                        continue           # a key is never higher than its line: ink run on into the next note's key (fao-crops-1952 p39)
                    if any(words._iou(kb, o["box"]) > 0.3 for (r2, c2), o in out.items() if c2 == key and r2 != r):
                        continue           # another note's key (two rows placed on one line): each key is printed once
                    x["keyed"] = True
                    ends.setdefault(c, []).append(kb[2])
                    if x["how"] != "agent" and kb[0] >= line[0] - 1 and tx > line[0]:
                        x["lines"][0] = [tx, line[1], line[2], line[3]]          # the key was read with the text: the text begins after it
                        x["box"] = _union(x["lines"])
                    # the key cell from the first language's line only: a later language prints the key again on its own side,
                    # not where the key column stands (fao-crops-1952: 27 keys boxed on the French side)
                    if not got_key and c == tcols[0]:
                        out[(r, key)] = {"box": kb, "how": "ink", "lines": [kb]}
                        got_key = True
            if sure_only:
                # a row whose key was taken from a later language only (its first one begins with a short word) waits for the second
                # look, on its first language, where the keys of the others end
                for r in st["rows"]:
                    x = out.get((r, key))
                    first_c = next((c for c in tcols if (r, c) in out), None)
                    if x and x["how"] == "ink" and first_c and not out[(r, first_c)].get("keyed") and len(ends.get(first_c) or []) >= 2:
                        later[r] = out.pop((r, key))
        for r, x in later.items():
            out.setdefault((r, key), x)          # the first language did not show it: the later one's stands
        for x in out.values():
            x.pop("keyed", None)
        for r, cells in st["rows"].items():
            if (r, key) in hand and str(cells.get(key) or "").strip():
                out[(r, key)] = {"box": hand[(r, key)], "how": "agent", "lines": [hand[(r, key)]]}
    return out


def line_bands(g, box: list[float], others: list, hi: float | None) -> list[list[float]]:
    """The printed lines of ink inside a box (permille), each a box round its ink: rows of pixels with ink, cut where a row has next to
    none; a band higher than a line and a half is cut again at its emptiest row (two lines whose descenders and ascenders meet, set
    close as notes are). Printed rules and the page's figures are left out. `hi`: the height of a line's ink (permille); None (no
    words on the page): the bands' own median height."""
    import numpy as np
    Hp, Wp = g.shape
    x0, y0, x1, y1 = int(box[0] / 1000 * Wp), max(0, int(box[1] / 1000 * Hp)), int(box[2] / 1000 * Wp) + 1, min(Hp, int(box[3] / 1000 * Hp) + 1)
    if y1 - y0 < 3 or x1 - x0 < 3:
        return []
    ink = g[y0:y1, x0:x1] < 140
    for b in others:
        bx0, by0, bx1, by1 = int(b[0] / 1000 * Wp) - x0, int(b[1] / 1000 * Hp) - y0, int(b[2] / 1000 * Wp) - x0, int(b[3] / 1000 * Hp) - y0
        ink[max(0, by0):max(0, by1), max(0, bx0):max(0, bx1)] = False
    _drop_rules(ink, max(3.0, (hi or 4.0) / 1000 * Hp))
    prof = ink.sum(axis=1)
    if not prof.any():
        return []
    empty = prof <= max(2, 0.03 * prof.max())
    spans, s = [], None
    for i, e in enumerate(empty):
        if not e and s is None:
            s = i
        elif e and s is not None:
            spans.append([s, i])
            s = None
    if s is not None:
        spans.append([s, len(empty)])
    if not spans:
        return []
    hp = max(3.0, hi / 1000 * Hp) if hi else max(3.0, float(statistics.median(b - a for a, b in spans)))
    out = []
    while spans:
        a, b = spans.pop(0)
        if b - a > 1.5 * hp:
            lo, hi_ = a + int(0.35 * hp), b - int(0.35 * hp)
            if hi_ > lo:
                k = lo + int(np.argmin(prof[lo:hi_]))
                spans[0:0] = [[a, k], [k + 1, b]]
                continue
        if b - a >= 0.4 * hp:
            out.append([a, b])
    res = []
    for a, b in out:
        cols = ink[a:b].sum(axis=0).nonzero()[0]
        if not len(cols):
            continue
        # a printed line runs on from its start with word-sized gaps; ink beyond a wide gap is something else on that height (a
        # table's label run over two lines, a mark at the page's edge: fao-crops-1949 p33)
        segs, s0 = [], cols[0]
        for p_, q in zip(cols, cols[1:]):
            if q - p_ > 3 * hp:
                segs.append((s0, p_))
                s0 = q
        segs.append((s0, cols[-1]))
        k = next((i for i, (u, v) in enumerate(segs) if v - u >= 0.5 * hp), 0)
        c0, c1 = segs[k][0], segs[k][1]
        res.append([round((x0 + c0) / Wp * 1000, 1), round((y0 + a) / Hp * 1000, 1),
                    round((x0 + c1 + 1) / Wp * 1000, 1), round((y0 + b) / Hp * 1000, 1)])
    return res


def _note_gaps(col, rows, out, g, H, side, region, others, hi=None) -> None:
    """The rows of one text column the words did not place, between the rows placed around them: the printed lines of ink in that gap
    on the column's side, inside the notes' region. One band per row; when there are more bands than rows, a band whose ink begins in
    the key's place starts a note and the bands after it without one continue it; when there are fewer, the tallest band is cut in
    two (two lines printed close) while it stays over the line's height."""
    Hp, Wp = g.shape
    order = [r for r, _ in rows]
    hm = hi or H / pin.LINE_PER_INK          # margins only; the bands measure their own line height when no word says it
    i = 0
    while i < len(order):
        if (order[i], col) in out:
            i += 1
            continue
        j = i
        while j < len(order) and (order[j], col) not in out:
            j += 1
        run = order[i:j]
        above = next((out[(order[k], col)]["box"] for k in range(i - 1, -1, -1) if (order[k], col) in out), None)
        below = next((out[(order[k], col)]["box"] for k in range(j, len(order)) if (order[k], col) in out), None)
        i = j
        if region is None and (above is None or below is None):
            continue
        y0 = above[3] if above else region[1] - 0.3 * hm
        y1 = below[1] if below else region[3] + 0.3 * hm
        x0, x1 = side
        if region:
            x0, x1 = max(x0, region[0] - 2 * H), min(x1, region[2] + 2 * H)
        if y1 - y0 < 0.5 * hm or x1 - x0 < 2:
            continue
        bands = line_bands(g, [x0, y0, x1, y1], others, hi)
        # the notes' lines begin at the column's left edge (the key's place, or the text's under a hanging indent): a band that
        # begins far right of it is not a note's line
        lefts = [o["box"][0] for (r2, c2), o in out.items() if c2 == col] or [b[0] for b in bands]
        if bands and lefts:
            edge = min(lefts)
            bands = [b for b in bands if b[0] - edge <= 4 * hm * Hp / Wp]
        if bands and (above is None or below is None):
            # a gap open to the region's edge (no note placed before the first rows, or after the last): the notes' lines run on from
            # the placed note with no blank wider than a line between them; ink past such a blank is not theirs (fao-crops-1952 p26,
            # p28: the reading's box was the whole page and the first note took the table's lines above it). With no note placed
            # at all in the column, the lines must run on so all through.
            down = below is None and above is not None
            bands = _run_on(bands, from_top=down, whole=above is None and below is None,
                            anchor=above[3] if down else below[1] if below is not None else None)
        if not bands:
            continue
        if len(bands) > len(run) > 1:
            left = min(b[0] for b in bands)
            groups = []
            for b in bands:
                if not groups or b[0] - left < 1.2 * hm * Hp / Wp:          # the key's place: within about a character of the left
                    groups.append([b])
                else:
                    groups[-1].append(b)
            bands = groups if len(groups) == len(run) else None
        elif len(bands) < len(run):
            bands = None
        else:
            bands = [[b] for b in bands] if len(run) == len(bands) else [bands]
        if not bands:
            continue
        for r, bs in zip(run, bands):
            ls = [[round(float(v), 1) for v in b] for b in bs]
            out[(r, col)] = {"box": _union(ls), "how": "ink", "lines": ls}


def _run_on(bands: list[list[float]], from_top: bool, whole: bool = False, anchor: float | None = None) -> list[list[float]]:
    """The lines of ink (boxes in reading order) that run on from the first (`from_top`) or from the last, each no further from the one
    before than a line's height; `anchor`: the edge of the placed note they run on from (the bottom of the one above, `from_top`, or
    the top of the one below), which the first line must be as near; `whole`: all of them or none."""
    if not bands:
        return []
    bands = sorted(bands, key=lambda b: b[1])
    lh = statistics.median(b[3] - b[1] for b in bands)
    seq = bands if from_top else bands[::-1]
    if anchor is not None and (seq[0][1] - anchor if from_top else anchor - seq[0][3]) > lh:
        return []
    keep = [seq[0]]
    for b in seq[1:]:
        gap = b[1] - keep[-1][3] if from_top else keep[-1][1] - b[3]
        if gap > lh:
            break
        keep.append(b)
    if whole and len(keep) < len(bands):
        return []
    return sorted(keep, key=lambda b: b[1])


def _drop_rules(ink, line_px: float) -> None:
    """Clear from an ink mask every piece of ink that is a printed rule: a connected piece wider than a third of the mask and lower
    than half a line (a rule printed slanted on the scan is one piece over several rows of pixels, never dark over one row), or one
    higher than three lines and narrower than one (a vertical rule, the scan's dark border: fao-crops-1949 p33)."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        if (w > ink.shape[1] / 3 and h < max(3, 0.5 * line_px)) or (h > 3 * line_px and w < line_px):
            ink[lab == i] = False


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
