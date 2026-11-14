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

import collections
import difflib
import statistics
import unicodedata

from . import lib, markup, pin, words
from .element import Element

CODE = 2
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
            if a[2] <= box[0]:
                lo = max(lo, px(a[2]))
            elif a[0] >= box[2]:
                hi = min(hi, px(a[0]))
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


def _extend(got: dict, cand: list[dict], H: float, texts: dict, roles: dict) -> None:
    """Words no row took that stand right beside a row's words on the same printed line join it: a lone '4.', '=', 'x,' or the end of a
    formula the OCR read otherwise; a display also takes its printed number '(4)' at the line's end, and the words of its fraction lines."""
    import re
    taken = {id(w[0]) for ws in got.values() for w in ws}
    free = [t for t in cand if id(t) not in taken]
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
                    near = t["box"][2] >= b[0] - 2.5 * H and t["box"][0] <= b[2] + 2.5 * H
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
        if ost.get("kind") == "figure" and not ost.get("retired") and (ost.get("figure") or {}).get("box"):
            out.append(ost["figure"]["box"])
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
        got = match_rows(rows, reading_order(cand, H), near=rbox)
        _extend(got, cand, H, dict(rows), roles)
    g = gray(slug, page) if measure_type else None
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
        blocks[rid] = {"box": None, "how": "unplaced", "text": text, "type": None,
                       "why": (f"no word reads '{F[:30]}' near where the row stands" if toks else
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
        if blocks[order[i]]["how"] != "unplaced":
            i += 1
            continue
        j = i
        while j < len(order) and blocks[order[j]]["how"] == "unplaced":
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
