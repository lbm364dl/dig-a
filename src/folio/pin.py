"""Pin: where on the page each settled cell is printed.

`pin_element` matches an element's settled cells to word boxes (words.py) and gives every cell a box in permille of the page:
  how = token   the box of the printed word or figure itself
        crop    the same, found by the second look: the cell's slot read again at 500 dpi (`crop` keeps what each engine read there)
        grid    a slot of the table's grid (a dash, a blank, a figure no word was found for)
        agent   a box an agent gave by hand (`folio pin REF/row/col --box ...`); it wins over everything else
  status = traced | near | wider | differs | no_token | dash | blank | text

The sidecar `pages/<page>/<element>/pin.json` is derived and goes stale when the element's version changes; an agent's box lives
in the element's log and survives a new pin. A box is a place to look, never proof of the value.
"""
from __future__ import annotations

import collections
import re
import statistics
import unicodedata

from . import lib, words
from .element import Element, label_of

DASH = re.compile(r"^[\s\-_‒–—−~.·]+$")
FIG = re.compile(r"[\s\d.,\-–—‒−()\[\]/?¹²³⁴*+%'’:;]*\d[\s\d.,\-–—‒−()\[\]/?¹²³⁴*+%'’:;]*")


BOXED = ("token", "crop", "agent")   # a cell whose box is a word's: from the page's words, from the second look, or an agent's
LINE_PER_INK = 1.9          # an engine's box against the ink it holds, in height (French pdf 227: 9.9 against 5.2)
CLEAN_FIG = re.compile(r"\d{1,3}(?:[ .,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")


def dg(s):
    return re.sub(r"\D", "", s or "")


def main_fig(v):
    """A settled figure without what is held apart in [ ]: '723[(102)]' (a bracketed count printed beside the figure, Indisch 57C) is 723."""
    return re.sub(r"\[[^\[\]]*\]", "", v or "").strip()


def apart(v):
    """The digits held apart in [ ] in a settled figure: '723[(102)]' -> '102'."""
    return dg("".join(re.findall(r"\[([^\[\]]*)\]", v or "")))


def fig_hit(d: str, a: str, t: dict) -> bool:
    """Does word `t` print the settled figure (digits `d`, bracketed digits held apart `a`)? Its digits are the figure's; or the figure and
    its bracket read as one word ('）116(116)' for 116[(116)]); or the figure with a bracket whose opening the print or the OCR lost
    ('10212)' for 102 and its (12), Indisch pdf 121)."""
    ds = t.get("ds") or ""
    if ds == d:
        return True
    if a and ds == d + a:
        return True
    x = t["text"].strip()
    return bool(d) and x.endswith(")") and "(" not in x and "（" not in x and ds.startswith(d) and 0 < len(ds) - len(d) <= 3


def isfig(v):
    return bool(FIG.fullmatch(v or ""))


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

    def share_of(ws):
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
    return g, share_of(g)


def _trace_text(columns, rows, out, toks_all, ys, pitch, skew, H, colx, win, beside=()):
    """Cells the figure pass leaves: the margin before the first value column (taux: a figure, matched by its digits) and every text
    cell (row labels, item headings; matched to the words on the row by their text). A text cell gets the union box of its words."""
    first = columns[0]["id"]
    figboxes = [c["box"] for c in out if c.get("how") == "token"]
    # the words this table's labels can come from: not a figure it holds, not more than 400 permille left of its first figure, and not in
    # a table printed beside it (`beside`: where the figures of the page's other pinned tables are; one that ends before this table's figures begin
    # bounds it on the left, one that starts after they end bounds it on the right; labels may stand right of the figures: FAO's French)
    fx0, fx1 = (min(b[0] for b in figboxes), max(b[2] for b in figboxes)) if figboxes else (0.0, 1000.0)
    xl = max([fx0 - 400.0] + [h[2] for h in beside if h[2] < fx0 - 5])
    xr = min([1000.0] + [h[0] for h in beside if h[0] > fx1 + 5])
    free = [t for t in toks_all if t["text"].strip() and xl <= xc(t) <= xr and not any(_inside(t, b, 0.5) for b in figboxes)]
    taken = set()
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
            if not v or (ci > 0 and (isfig(v) or DASH.match(v))):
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
            elif ci == 0 and isfig(v) and dg(v):
                d = dg(v)
                band = [t for t in free if id(t) not in taken and xc(t) < colx[0] and abs(yat(t) - ys[ri][0]) < core and re.search(r"\d", t["text"])]
                ex = [t for t in band if dg(t["text"]) == d]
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
                band = [t for t in free if id(t) not in taken and abs(yat(t) - ys[ri][0]) < core]
                band.sort(key=lambda t: t["box"][0])
                ws, share = _match_text(v, band, H, (fx0 + fx1) / 2)
                if share < 0.5:       # a wrapped label: the lines above and below the row, words no other row's band holds
                    wide = [t for t in free if id(t) not in taken and core <= abs(yat(t) - ys[ri][0]) < 1.6 * pitch
                            and min(abs(yat(t) - y2[0]) for y2 in ys.values()) >= abs(yat(t) - ys[ri][0]) - 1e-6]
                    ws2, share2 = _match_text(v, sorted(band + wide, key=lambda t: t["box"][0]), H, (fx0 + fx1) / 2)
                    if share2 > share + 0.15:
                        ws, share = ws2, share2
                if ws and share >= 0.5:
                    for t in ws:
                        taken.add(id(t))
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


def trace(columns, rows, toks_in, ink=None, beside=()):
    """Port of the trial's matcher. `columns` are the state's columns (label first), `rows` [(id, label, cells)], `toks_in` words.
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
            if isfig(r[2].get(c["id"], "")) and dg(main_fig(r[2].get(c["id"], "")))]
    n = len(cols)
    colx = _columns_x(cols, figs, byds, wmed)
    known = [(i, x) for i, x in enumerate(colx) if x is not None]
    if len(known) < 2:
        return None
    step = (known[-1][1] - known[0][1]) / max(1, known[-1][0] - known[0][0])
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
        left = (colx[i] + colx[i - 1]) / 2 if i > 0 else colx[i] - (colx[1] - colx[0]) / 2
        right = (colx[i] + colx[i + 1]) / 2 if i < n - 1 else colx[i] + (colx[i] - colx[i - 1]) / 2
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
    if len(idx) < 2:
        return None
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
    pitch = statistics.median([(rowy[b] - rowy[a]) / (b - a) for a, b in zip(idx, idx[1:])])
    ys = _place_by_labels(rows, ys, [t for t in toks_all if re.search(r"[^\W\d_]{2}", t["text"])], skew, H, pitch, statistics.mean(colx))

    def slotbox(ri, ci):
        y = ys[ri][0]
        h = max(0.5 * pitch, H * 0.7)
        return [round(win[ci][0], 1), round(y + skew * win[ci][0] - h, 1), round(win[ci][1], 1), round(y + skew * win[ci][1] + h, 1)]

    def inslot(ri, ci):
        y = ys[ri][0]
        return [t for t in toks if win[ci][0] <= xc(t) < win[ci][1] and abs(yc(t) - skew * xc(t) - y) < max(0.55 * pitch, H * 0.7)]

    out, used = [], set()
    for ri, (rid, label, cells) in enumerate(rows):
        for ci, c in enumerate(cols):
            v = cells.get(c["id"], "")
            d = dg(main_fig(v)) if isfig(v) else ""       # the figure; a bracketed part held apart is found beside it (_with_apart)
            a = apart(v)
            rec = {"row": rid, "col": c["id"], "placed": ys[ri][1], "slot": slotbox(ri, ci)}
            if not (v or "").strip():
                rec.update(status="blank", how="grid", box=rec["slot"])
                out.append(rec)
                continue
            slot = inslot(ri, ci)
            if d:
                ex = [t for t in slot if fig_hit(d, a, t) and id(t) not in used]
                if ex:
                    # the figure, not its bracketed count when both spell the same digits ('152 (152)')
                    t = min(ex, key=lambda t: (t["text"].lstrip()[:1] in "([（", abs(yc(t) - skew * xc(t) - ys[ri][0])))
                    used.add(id(t))
                    rec.update(status="traced", t=t)
                    out.append(rec)
                    continue
                wider = [t for t in slot if t.get("ds") and len(t["ds"]) == len(d) + 1 and (t["ds"].startswith(d) or t["ds"].endswith(d))]
                near = [t for t in slot if t.get("ds") and lev1(d, t["ds"]) and t not in wider]
                other = [t for t in slot if re.search(r"\d", t["text"])]
                if wider:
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
    out += _trace_text(columns, rows, out, toks_all, ys, pitch, skew, H, colx, win, beside)
    return {"cells": out, "skew": round(skew, 4), "pitch": round(pitch, 2), "colx": [round(x, 1) for x in colx], "H": round(H, 2),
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


def agent_boxes(el: Element, st: dict) -> dict[tuple, dict]:
    """The latest hand box of every cell (a `pinbox` event; `box: null` takes it back)."""
    out = {}
    for e in el.events():
        if e["event"] == "pinbox":
            if e.get("box"):
                out[(e["row"], e["col"])] = e
            else:
                out.pop((e["row"], e["col"]), None)
    return {k: v for k, v in out.items() if k[0] in st["rows"]}


def load(el: Element, st: dict | None = None) -> dict | None:
    """The sidecar with `stale` set (and the agent boxes applied), or None when the element was never pinned."""
    side = lib.read_json(sidecar_path(el))
    if not side:
        return None
    st = st or el.state()
    side["stale"] = side.get("version") != st["version"] or side.get("fp") != fingerprint(st)
    if not side["stale"]:
        hand = agent_boxes(el, st)
        for c in side["cells"]:
            h = hand.get((c["row"], c["col"]))
            if h:
                c.update(box=h["box"], how="agent", by=h["by"])
    return side


def hull(side: dict) -> list[float] | None:
    """The box around every cell that has a word (or a hand box): the element's real place on the page. A column none of whose cells
    has a word (a margin the OCR missed) adds its grid slots, so the hull still spans every column."""
    bs = [c["box"] for c in side["cells"] if c.get("how") in BOXED]
    if not bs:
        return None
    seen = {c["col"] for c in side["cells"] if c.get("how") in BOXED}
    bs += [c["box"] for c in side["cells"] if c["col"] not in seen and c.get("status") not in ("blank",) and c.get("how") == "grid"]
    # the printed head is part of the table: its header cells found on the page (words or a crop), not the guessed slots (French pdf 227:
    # the element's box began at the first row and left the head out)
    bs += [h["box"] for h in side.get("header") or [] if h.get("box") and h.get("how") in ("token", "crop", "agent")]
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def counts(side: dict) -> dict:
    c = collections.Counter(x["status"] for x in side["cells"])
    figs = sum(v for s, v in c.items() if s in ("traced", "near", "wider", "differs", "no_token"))
    traced = c["traced"] + c["near"] + c["wider"]
    return {"figures": figs, "traced": c["traced"], "near": c["near"], "wider": c["wider"], "differs": c["differs"], "no_token": c["no_token"],
            "dash": c["dash"], "blank": c["blank"], "text": c["text"], "share": round((c["traced"] + c["near"] + c["wider"]) / figs, 3) if figs else None,
            "agent": sum(1 for x in side["cells"] if x.get("how") == "agent"), "boxed": traced,
            "text_traced": sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "token"),
            "label_share": round(sum(1 for x in side["cells"] if x["status"] == "text" and x.get("how") == "token") / c["text"], 3) if c["text"] else None}


def untraced(side: dict) -> list[dict]:
    """Figure cells no word confirms: no word in the slot, or another value there (near and wider are a misread or a wider word)."""
    return [c for c in side["cells"] if c["status"] in ("differs", "no_token") and c.get("how") != "agent"]


# ---- the printed column head ----------------------------------------------------------------------------------------------------

def trace_header(st: dict, res: dict, toks: list[dict]) -> list[dict]:
    """Boxes of the printed column head: one per header cell, spanning its columns. With a recorded header (`st["header"]`, the faithful
    layer: text, cols, levels) each cell's text is matched, fuzzy, to the words above the first row within the x-range of its columns;
    without one (fallback) each column's name is matched there instead, and only names the page spells (half their letters) are kept.
    Returns [{cols, levels, text, status: header, how: token|grid, box, token, source: recorded|names}]."""
    cells = res["cells"]
    figs = [c for c in cells if c.get("how") in BOXED and c["status"] in ("traced", "near", "wider", "dash", "text")]
    if not figs or len(res["colx"]) < 1:
        return []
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
        ws, share = _match_text(text, cand, H, (x0 + x1) / 2, lines=True)
        # a word outside the cell's columns that adds nothing is a neighbour's (French pdf 227 right: 'fr. c.' took the 'fr.' of the left
        # table's 'mille fr.' across the rule)
        inner = [t for t in ws if x0 <= xc(t) <= x1]
        if ws and inner and len(inner) < len(ws):
            ws2, share2 = _match_text(text, inner, H, (x0 + x1) / 2, lines=True)
            if ws2 and share2 >= share - 0.01:
                ws, share = ws2, share2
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
    return sorted(out, key=lambda r: r["levels"][0])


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
    """The second look runs on words fitted to the scan (made-up words, as in the tests, have no ink to read), unless FOLIO_SECOND_LOOK=0."""
    import os
    return os.environ.get("FOLIO_SECOND_LOOK", "1") != "0" and words.fitted(toks)


def page_reader(slug: str, page: int, say=None) -> "words.CropReader":
    """One crop reader per page, kept open across the page's tables (one GPU lock, one Paddle start) and closed when another page is
    pinned or the process ends."""
    import atexit
    if _LOOK.get("key") != (slug, page):
        close_reader()
        _LOOK.update(key=(slug, page), reader=words.CropReader(slug, page, say=say))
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


def look_cells(cells: list[dict], st: dict, reader, pitch: float, H: float) -> dict:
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
        c["was"] = c["status"]
        c["crop"] = {"dpi": reader.dpi, **{en: " ".join(t["text"] for t in sorted(ts, key=lambda t: t["box"][0]))[:40] for en, ts in per.items()}}
        if not d:
            continue
        ex = {en: [t for t in ts if fig_hit(d, a, t)] for en, ts in per.items()}
        hit = [(en, t) for en, ts in ex.items() for t in ts]
        if hit:
            en, t = max(hit, key=lambda p: p[1].get("conf") or 0)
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


def pin_element(el: Element, engines: list[str] | None = None, by: str | None = None, record: bool = True, look: bool | None = None,
                say=None) -> dict:
    """Pin an element: write its sidecar and one `pinned` event. Raises FolioError when no words are stored for its page. `look`: read the
    untraced cells and the unclaimed lines again in crops at high dpi (default: when the words are fitted to the scan)."""
    import time as _time
    st = el.state()
    if st["kind"] != "table":
        raise lib.FolioError(f"{el.ref} is a {st['kind']}: only tables are pinned")
    words.refit_page(el.ref.slug, el.ref.page)          # boxes stored before fitting existed are fitted to the ink first
    toks = words.tokens(el.ref.slug, el.ref.page, engines)
    if toks is None:
        raise lib.FolioError(f"{el.ref.slug}/p{el.ref.page} has no words yet: folio ocr {el.ref.slug} {el.ref.page}")
    rows = [(rid, label_of(st["columns"], cells), dict(cells)) for rid, cells in st["rows"].items()]
    res = trace(st["columns"], rows, toks, beside=_siblings(el)[3])
    if res is None:
        raise lib.FolioError(f"{el.ref}: too few figures found on the page to place the grid (columns or rows could not be fitted)")
    measure_ink(el.ref.slug, el.ref.page, res["cells"], res["pitch"])
    reader, lk = None, None
    if look if look is not None else look_enabled(toks):
        reader = page_reader(el.ref.slug, el.ref.page, say)
        t0, s0 = _time.time(), reader.sec
        before = collections.Counter(c["status"] for c in res["cells"] if c["status"] in LOOKED)
        lk = look_cells(res["cells"], st, reader, res["pitch"], res["H"])
        lk["before"] = dict(before)
        lk["after"] = dict(collections.Counter(c["status"] for c in res["cells"] if c["status"] in LOOKED))
    head = trace_header(st, res, [strip_note(fixdigits(t)) for t in words._split(toks)])
    if reader is not None:
        lk["header"] = look_header(head, reader, res["H"])
    grow_header_to_ink(el.ref.slug, el.ref.page, head, toks)
    un = unclaimed(el, st, toks, res["cells"], res["pitch"], res["skew"], res["H"], reader=reader, header=head)
    if reader is not None:
        lk.update(dpi=reader.dpi, sec=round(_time.time() - t0, 2), ocr_sec=round(reader.sec - s0, 2), failed=reader.failed or None)
    used = engines or [e for e in words.ENGINES if e in (words.load_words(el.ref.slug, el.ref.page) or {"engines": {}})["engines"]]
    side = {"version": st["version"], "fp": fingerprint(st), "base": st["base"], "at": lib.now(), "engines": used,
            "skew": res["skew"], "pitch": res["pitch"], "colx": res["colx"], "rows_placed": res["rows_placed"], "rows": res["rows"],
            "cells": [{k: v for k, v in c.items() if k in ("row", "col", "box", "how", "status", "token", "conf", "ink", "engines", "was", "crop", "apart")} | ({"placed": True} if c["status"] == "no_token" and c.get("placed") else {}) for c in res["cells"]]}
    side["header"] = head
    if lk:
        side["look"] = lk
    side["unclaimed"] = un
    side["counts"] = counts(side)
    side["counts"]["unclaimed_lines"] = sum(1 for l in un["lines"] if not l["weak"])
    words._write_compact(sidecar_path(el), side)
    if record:
        el._append("pinned", lib.who(by), version=st["version"], engines=used, **{k: v for k, v in side["counts"].items() if k != "boxed"})
    return load(el, st)


def set_agent_box(el: Element, row: str, col: str, box, by: str) -> dict:
    st = el.state()
    if row not in st["rows"] or col not in st["rows"][row]:
        raise lib.FolioError(f"{el.ref} has no cell {row}/{col}")
    return el._append("pinbox", by, row=row, col=col, box=box, version=st["version"])


# ---- the reverse direction: printed, held nowhere ----------------------------------------------------------------------

def _siblings(el: Element):
    """What the other live elements of the page hold: their words, their figures, where they are pinned (the hull of their cells) and
    where their figures are (the box around their figure cells traced to a word: these do not depend on how labels were matched)."""
    from .element import all_elements
    fw, fd, hulls, fhulls = set(), set(), [], []
    for o in all_elements(el.ref.slug):
        if o.ref.page != el.ref.page or o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or re.match(r"raw|scratch|trial|tmp", o.ref.element, re.I):
            continue
        for c in ost["columns"]:
            fw.update(w for w in (fold(x) for x in str(c.get("name") or "").split()) if len(w) >= 3)
        for cells in ost["rows"].values():
            for v in cells.values():
                fw.update(w for w in (fold(x) for x in (v or "").split()) if len(w) >= 3 and not w.isdigit())
                if len(dg(v)) >= 3 and isfig(v):
                    fd.add(dg(v))
        side = lib.read_json(sidecar_path(o)) if sidecar_path(o).exists() else None
        if side and side.get("version") == ost["version"] and side.get("fp") == fingerprint(ost):
            h = hull(side)
            if h:
                hulls.append(h)
            fb = [c["box"] for c in side["cells"] if c.get("how") in ("token", "crop") and c["status"] in ("traced", "near", "wider")]
            if fb:
                fhulls.append([min(b[0] for b in fb), min(b[1] for b in fb), max(b[2] for b in fb), max(b[3] for b in fb)])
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
        clean = clean_figs(ts)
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


def clean_figs(ts: list[dict]) -> list[str]:
    """The digits of the clean figures among tokens: '026.—BORATE', '5)' (a footnote key), '18go.' (a misread) are not figures."""
    return [dg(t["text"]) for t in ts if CLEAN_FIG.fullmatch(t["text"].strip().rstrip("."))
            and not _item(t["text"])                                        # an item number (038, 026.), not a figure
            and not (len(dg(t["text"])) >= 3 and len(set(dg(t["text"]))) == 1)]   # 111, 11111: rules and dashes read as ones


def _page_texts(el: Element) -> list[dict]:
    """Every line the page's other live elements hold: tables row by row, text elements paragraph by paragraph (head, notes, prose):
    [{el, row, text (folded), figs}]."""
    from .element import all_elements
    out = []
    for o in all_elements(el.ref.slug):
        if o.ref.page != el.ref.page or o.ref.element == el.ref.element:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or re.match(r"raw|scratch|trial|tmp", o.ref.element, re.I):
            continue
        for rid, cells in ost["rows"].items():
            vals = [v or "" for v in cells.values()]
            out.append({"el": o.ref.element, "row": rid, "text": fold(" ".join(vals)), "prose": ost["kind"] != "table",
                        "figs": [d for v in vals for d in clean_figs([{"text": w} for w in v.split()]) if len(d) >= 2]})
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
    first = st["columns"][0]["id"]
    own = []          # (y of the cell's line, x0, x1, digits, untraced before the second look, row)
    rowfigs: dict[str, list] = {}
    for c in cells:
        v = vals.get((c["row"], c["col"])) or ""
        if c["col"] == first or not isfig(v) or not dg(v):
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
            figv[en] = clean_figs(mine)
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
    for o in all_elements(slug):
        if o.ref.page != page:
            continue
        ost = o.state()
        if not ost["base"] or ost.get("retired") or re.match(r"raw|scratch|trial|tmp", o.ref.element, re.I):
            continue
        for cells in ost["rows"].values():
            for v in cells.values():
                if isfig(v) and len(dg(v)) >= 2:
                    held.add(dg(v))
        side = load(o, ost)
        if side and not side["stale"]:
            boxes += [c["box"] for c in side["cells"] if c.get("how") in BOXED]
    figs = [t for t in toks if len(dg(t["text"])) >= 2 and isfig(t["text"]) and 50 <= yc(t) <= 960]
    box_claimed = [t for t in figs if any(b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3] for b in boxes)]
    rest = [t for t in figs if t not in box_claimed]
    val_claimed = [t for t in rest if dg(t["text"]) in held]
    free = [t for t in rest if dg(t["text"]) not in held]
    H = (statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 4) * (LINE_PER_INK if words.fitted(toks) else 1.0)
    lines = [{"y": round(l["y"], 1), "text": " ".join(t["text"] for t in sorted(l["toks"], key=lambda t: t["box"][0]))[:120]}
             for l in group_lines(free, words.skew(slug, page), H)]
    return {"figures": len(figs), "by_box": len(box_claimed), "by_value": len(val_claimed), "unclaimed": len(free), "lines": lines}
