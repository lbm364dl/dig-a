"""Pin: where on the page each settled cell is printed.

`pin_element` matches an element's settled cells to word boxes (words.py) and gives every cell a box in permille of the page:
  how = token   the box of the printed word or figure itself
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


CLEAN_FIG = re.compile(r"\d{1,3}(?:[ .,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")


def dg(s):
    return re.sub(r"\D", "", s or "")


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


def trace(columns, rows, toks_in, ink=None):
    """Port of the trial's matcher. `columns` are the state's columns (label first), `rows` [(id, label, cells)], `toks_in` words.
    Returns None when the table has too little structure to place, else {cells, skew, pitch, colx, H, rows_placed, rows}."""
    cols = columns[1:]
    toks_all = [strip_note(fixdigits(t)) for t in words._split(toks_in)]
    toks = merge_runs(words._split(toks_in))
    if not toks or not rows or not cols:
        return None
    H = statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 8
    wmed = statistics.median([t["box"][2] - t["box"][0] for t in toks if re.fullmatch(r"[\d.,]+", t["text"])] or [15])
    byds = collections.defaultdict(list)
    for t in toks:
        byds[t["ds"]].append(t)
    figs = [(ri, c["id"], dg(r[2].get(c["id"], ""))) for ri, r in enumerate(rows) for c in cols
            if isfig(r[2].get(c["id"], "")) and dg(r[2].get(c["id"], ""))]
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
            d = dg(v) if isfig(v) else ""
            rec = {"row": rid, "col": c["id"], "placed": ys[ri][1], "slot": slotbox(ri, ci)}
            if not (v or "").strip():
                rec.update(status="blank", how="grid", box=rec["slot"])
                out.append(rec)
                continue
            slot = inslot(ri, ci)
            if d:
                ex = [t for t in slot if t["ds"] == d and id(t) not in used]
                if ex:
                    t = min(ex, key=lambda t: abs(yc(t) - skew * xc(t) - ys[ri][0]))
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
            if DASH.match(v):
                dsl = [t for t in slot if DASH.match(t["text"])]
                if dsl:
                    rec.update(status="dash", t=dsl[0])
                else:
                    rec.update(status="dash", how="grid", box=rec["slot"])
            else:
                rec.update(status="text", how="grid", box=rec["slot"])
            out.append(rec)
    for rec in out:
        t = rec.pop("t", None)
        if t is not None:
            rec["how"], rec["box"], rec["token"], rec["conf"] = "token", [round(x, 1) for x in t["box"]], t["text"], round(t.get("conf") or 0, 2)
            rec["engines"] = t.get("engines", [])
    return {"cells": out, "skew": round(skew, 4), "pitch": round(pitch, 2), "colx": [round(x, 1) for x in colx], "H": round(H, 2),
            "rows_placed": sum(1 for v in ys.values() if v[1]), "rows": len(rows)}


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
    """The box around every cell that has a word (or a hand box): the element's real place on the page."""
    bs = [c["box"] for c in side["cells"] if c.get("how") in ("token", "agent")]
    if not bs:
        return None
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def counts(side: dict) -> dict:
    c = collections.Counter(x["status"] for x in side["cells"])
    figs = sum(v for s, v in c.items() if s in ("traced", "near", "wider", "differs", "no_token"))
    traced = c["traced"] + c["near"] + c["wider"]
    return {"figures": figs, "traced": c["traced"], "near": c["near"], "wider": c["wider"], "differs": c["differs"], "no_token": c["no_token"],
            "dash": c["dash"], "blank": c["blank"], "text": c["text"], "share": round((c["traced"] + c["near"] + c["wider"]) / figs, 3) if figs else None,
            "agent": sum(1 for x in side["cells"] if x.get("how") == "agent"), "boxed": traced}


def untraced(side: dict) -> list[dict]:
    """Figure cells no word confirms: no word in the slot, or another value there (near and wider are a misread or a wider word)."""
    return [c for c in side["cells"] if c["status"] in ("differs", "no_token") and c.get("how") != "agent"]


def pin_element(el: Element, engines: list[str] | None = None, by: str | None = None, record: bool = True) -> dict:
    """Pin an element: write its sidecar and one `pinned` event. Raises FolioError when no words are stored for its page."""
    st = el.state()
    if st["kind"] != "table":
        raise lib.FolioError(f"{el.ref} is a {st['kind']}: only tables are pinned")
    toks = words.tokens(el.ref.slug, el.ref.page, engines)
    if toks is None:
        raise lib.FolioError(f"{el.ref.slug}/p{el.ref.page} has no words yet: folio ocr {el.ref.slug} {el.ref.page}")
    label_col = st["columns"][0]["id"]
    rows = [(rid, label_of(st["columns"], cells), {k: v for k, v in cells.items() if k != label_col}) for rid, cells in st["rows"].items()]
    res = trace(st["columns"], rows, toks)
    if res is None:
        raise lib.FolioError(f"{el.ref}: too few figures found on the page to place the grid (columns or rows could not be fitted)")
    measure_ink(el.ref.slug, el.ref.page, res["cells"], res["pitch"])
    un = unclaimed(el, st, toks, res["cells"], res["pitch"], res["skew"], res["H"])
    used = engines or [e for e in words.ENGINES if e in (words.load_words(el.ref.slug, el.ref.page) or {"engines": {}})["engines"]]
    side = {"version": st["version"], "fp": fingerprint(st), "base": st["base"], "at": lib.now(), "engines": used,
            "skew": res["skew"], "pitch": res["pitch"], "colx": res["colx"], "rows_placed": res["rows_placed"], "rows": res["rows"],
            "cells": [{k: v for k, v in c.items() if k in ("row", "col", "box", "how", "status", "token", "conf", "ink", "engines")} | ({"placed": True} if c["status"] == "no_token" and c.get("placed") else {}) for c in res["cells"]]}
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
    """What the other live elements of the page hold: their words, their figures, and where they are pinned."""
    from .element import all_elements
    fw, fd, hulls = set(), set(), []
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
    return fw, fd, hulls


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


def unclaimed(el: Element, st: dict, toks: list[dict], cells: list[dict], pitch: float, skew: float, H: float) -> dict:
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
    sw, sd, shulls = _siblings(el)
    claimed = [c["box"] for c in cells if c.get("how") in ("token", "agent")]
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
        if any(in_box(t, b) for b in claimed) or any(in_box(t, b) for b in shulls):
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
        if c.get("how") in ("token", "agent"):
            rowys.setdefault(c["row"], []).append(yc({"box": c["box"]}) - skew * xc({"box": c["box"]}))
    rowy = sorted(((sum(v) / len(v), r) for r, v in rowys.items()))
    out = []
    for ln in lines:
        ts = sorted(ln["toks"], key=lambda t: t["box"][0])
        # a figure is a clean number: '026.—BORATE', '5)' (a footnote key), '18go.' (a misread) are not
        clean = [dg(t["text"]) for t in ts if CLEAN_FIG.fullmatch(t["text"].strip().rstrip("."))
                 and not re.fullmatch(r"0\d{2,}", t["text"].strip())             # an item code (038), not a figure
                 and not (len(dg(t["text"])) >= 3 and len(set(dg(t["text"]))) == 1)]   # 111, 11111: rules and dashes read as ones
        strong = sum(len(d) >= 2 for d in clean) >= 2
        if not (strong or any(len(d) >= 3 for d in clean)):
            continue
        above = [r for y, r in rowy if y <= ln["y"] + 1]
        text = " ".join(t["text"] for t in ts)
        out.append({"text": text[:120], "y": round(ln["y"], 1), "after": above[-1] if above else None,
                    "boxes": [[round(v, 1) for v in t["box"]] for t in ts],
                    "weak": not strong, "key": f"{round(ln['y'] / 3)}:{dg(text)[:24]}"})
    return {"lines": out, "region": [round(v, 1) for v in reg], "region_how": how}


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
            boxes += [c["box"] for c in side["cells"] if c.get("how") in ("token", "agent")]
    figs = [t for t in toks if len(dg(t["text"])) >= 2 and isfig(t["text"]) and 50 <= yc(t) <= 960]
    box_claimed = [t for t in figs if any(b[0] <= xc(t) <= b[2] and b[1] <= yc(t) <= b[3] for b in boxes)]
    rest = [t for t in figs if t not in box_claimed]
    val_claimed = [t for t in rest if dg(t["text"]) in held]
    free = [t for t in rest if dg(t["text"]) not in held]
    H = statistics.median([t["box"][3] - t["box"][1] for t in toks]) or 8
    lines = [{"y": round(l["y"], 1), "text": " ".join(t["text"] for t in sorted(l["toks"], key=lambda t: t["box"][0]))[:120]}
             for l in group_lines(free, words.skew(slug, page), H)]
    return {"figures": len(figs), "by_box": len(box_claimed), "by_value": len(val_claimed), "unclaimed": len(free), "lines": lines}
