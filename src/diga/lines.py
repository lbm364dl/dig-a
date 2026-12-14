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
# print-fact: a face's ascender (or cap) height is 0.72 of its size in points
SIZE_PER_ASC = 0.72

GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
         "theta": "θ", "vartheta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
         "varpi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ",
         "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ",
         "Omega": "Ω"}
WORDS = {"sin", "cos", "tan", "cot", "sec", "csc", "cosec", "log", "ln", "exp", "lim", "max", "min", "arcsin", "arccos", "arctan",
         "sinh", "cosh", "tanh", "operatorname", "text", "mathrm", "textrm"}


def folded(value: str) -> tuple[str, list[int]]:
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


_GRAY: collections.OrderedDict = collections.OrderedDict()


# print-fact: the OCR leaves out marks at a line's ends: '=' before a formula, a lone italic 'x', ', x,'
def ink_extend(g, box: list[float], H: float, bound: list[float] | None, avoid: list[list[float]]) -> tuple[list[float], list[float]]:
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
    for a in avoid:
        if a[1] < box[3] and a[3] > box[1]:
            c = (a[0] + a[2]) / 2
            if c <= box[0]:
                lo = max(lo, px(min(a[2], box[0])))
            elif c >= box[2]:
                hi = min(hi, px(max(a[0], box[2])))
    gap = max(3, int(0.9 * H / 1000 * Wp))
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
          box[2] if new1 <= x1 else round((new1 + 1) / Wp * 1000, 1), box[3]]
    return nb, [round(box[0] - nb[0], 1), round(nb[2] - box[2], 1)]


def gray(slug: str, page: int):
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


def _quad_slope(poly) -> float | None:
    p = pin.valid_poly(poly)
    if p is None or len(p) != 4:
        return None
    tl, tr, br, bl = p
    dx_top, dx_bot = tr[0] - tl[0], br[0] - bl[0]
    slopes = []
    if abs(dx_top) > 1.0:
        slopes.append((tr[1] - tl[1]) / dx_top)
    if abs(dx_bot) > 1.0:
        slopes.append((br[1] - bl[1]) / dx_bot)
    return sum(slopes) / len(slopes) if slopes else None


def _toks_skew(toks: list[dict]) -> float:
    wide, all_s = [], []
    for t in toks:
        p = t.get("poly")
        if not p:
            continue
        m = _quad_slope(p)
        if m is None or abs(m) > 0.35:
            continue
        all_s.append(m)
        b = t.get("box")
        if b and b[2] - b[0] >= 10.0:
            wide.append(m)
    src = wide or all_s
    return statistics.median(src) if src else 0.0


def _ols_slope(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 1e-6:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def _line_poly(toks_in_line: list[dict], box: list[float], min_tilt: float = words.POLY_TILT_MIN) -> list[list[float]] | None:
    """Compute a 4-point tilted baseline polygon for a printed line from its matched words when tilt exceeds `min_tilt` permille."""
    if not toks_in_line or not box or box[2] <= box[0] or box[3] <= box[1]:
        return None
    if len(toks_in_line) == 1:
        t0 = toks_in_line[0]
        p0 = pin.valid_poly(t0.get("poly"))
        if p0 is None or len(p0) != 4:
            return None
        b0 = t0.get("box")
        if b0 and abs(box[0] - b0[0]) <= 0.2 and abs(box[2] - b0[2]) <= 0.2:
            return words._quad_poly(p0, 1000.0, 1000.0, min_tilt=min_tilt)
    xs, y_tops, y_bots, q_slopes = [], [], [], []
    for t in toks_in_line:
        b = t.get("box")
        p = pin.valid_poly(t.get("poly"))
        if p is not None and len(p) == 4:
            tl, tr, br, bl = p
            xs.append((tl[0] + tr[0] + br[0] + bl[0]) / 4.0)
            y_tops.append((tl[1] + tr[1]) / 2.0)
            y_bots.append((bl[1] + br[1]) / 2.0)
            qm = _quad_slope(p)
            if qm is not None and abs(qm) <= 0.35:
                q_slopes.append(qm)
        elif b and b[2] > b[0] and b[3] > b[1]:
            xs.append((b[0] + b[2]) / 2.0)
            y_tops.append(float(b[1]))
            y_bots.append(float(b[3]))
    m_line = None
    if len(xs) >= 2 and max(xs) - min(xs) >= 15.0:
        mt, mb = _ols_slope(xs, y_tops), _ols_slope(xs, y_bots)
        if mt is not None and mb is not None and mt * mb > 0:
            m_line = 0.5 * (mt + mb)
    m = m_line if m_line is not None else (statistics.median(q_slopes) if q_slopes else None)
    if m is None or abs(m) > 0.35 or abs(m * (box[2] - box[0])) <= min_tilt:
        return None
    top_c, bot_c = [], []
    for t in toks_in_line:
        p = pin.valid_poly(t.get("poly"))
        if p is not None and len(p) == 4:
            for pt in p:
                v = pt[1] - m * pt[0]
                top_c.append(v)
                bot_c.append(v)
        else:
            b = t.get("box")
            if b and b[2] > b[0] and b[3] > b[1]:
                xc = (b[0] + b[2]) / 2.0
                top_c.append(float(b[1]) - m * xc)
                bot_c.append(float(b[3]) - m * xc)
    if not top_c or not bot_c:
        return None
    c_top, c_bot = min(top_c), max(bot_c)
    if c_bot <= c_top:
        return None
    x0, x1 = float(box[0]), float(box[2])
    cl = lambda y: round(max(0.0, min(1000.0, y)), 1)
    poly = [[round(x0, 1), cl(c_top + m * x0)],
            [round(x1, 1), cl(c_top + m * x1)],
            [round(x1, 1), cl(c_bot + m * x1)],
            [round(x0, 1), cl(c_bot + m * x0)]]
    return words._quad_poly(poly, 1000.0, 1000.0, min_tilt=min_tilt)


def _trim_poly_x(poly, old_x0: float, old_x1: float, new_x0: float, new_x1: float) -> list[list[float]] | None:
    if not poly or old_x1 <= old_x0 or new_x1 <= new_x0:
        return None
    f0 = max(0.0, (new_x0 - old_x0) / (old_x1 - old_x0))
    f1 = min(1.0, (new_x1 - old_x0) / (old_x1 - old_x0))
    sp = words._split_poly(poly, f0, f1)
    return words._quad_poly(sp, 1000.0, 1000.0) if sp is not None else None


def _inside(t, b, m=0.0):
    return b[0] - m <= pin.xc(t) <= b[2] + m and b[1] - m <= pin.yc(t) <= b[3] + m


def reading_order(toks: list[dict], H: float) -> list[list[dict]]:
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


def _find(F: str, f: str, lo: int, hi: int) -> int | None:
    lo = max(0, lo)
    k = F.find(f, lo, min(len(F), hi + len(f)))
    return None if k < 0 else k


def _fuzzy(F: str, f: str, lo: int, hi: int) -> int | None:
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


RUN_MIN = 6
LINK_GAP = 16
ALONE = 0.3


def locate(rows: list[tuple[str, str]], toks: list[dict], H: float, spelt: dict | None = None) -> dict[str, list[tuple[dict, int, int]]]:
    F = {rid: folded(text)[0] for rid, text in rows}
    order = {rid: i for i, (rid, _) in enumerate(rows)}
    engines = sorted({e for t in toks for e in (t.get("engines") or [])}) or [None]
    printed = pin.group_lines([t for t in toks if tfold(t["text"])], _toks_skew(toks), H)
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
            # print-fact: each OCR engine leaves out words the other reads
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
    held: dict = {rid: [] for rid, _ in rows}
    taken: set = set()

    def twice(t):
        b = t["box"]
        return any(id(u) in taken and u is not t and min(b[2], u["box"][2]) - max(b[0], u["box"][0]) > 0.5 * min(b[2] - b[0], u["box"][2] - u["box"][0])
                   for u in lines[line_of[id(t)]])

    def free(rid, a, b):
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
        return abs(a["ln"] - b["ln"]) <= 1 or max(0.0, a["box"][1] - b["box"][3], b["box"][1] - a["box"][3]) <= 1.2 * H

    def continues(a, b):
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
    seen_at: dict = {}
    for r in runs:
        places_ = seen_at.setdefault(r["f"], [])
        b_ = r["box"]
        if not any(min(b_[3], q[3]) - max(b_[1], q[1]) > 0.5 * min(b_[3] - b_[1], q[3] - q[1]) and
                   min(b_[2], q[2]) - max(b_[0], q[0]) > 0.3 * min(b_[2] - b_[0], q[2] - q[0]) for q in places_):
            places_.append(b_)
    crowded = {f for f, ps in seen_at.items() if len(ps) > len({c for r in runs if r["f"] == f for c in r["cands"]})}
    if spelt is not None:
        for rid_, Fr_ in F.items():
            if Fr_ in seen_at:
                spelt[rid_] = len(seen_at[Fr_])

    def continues_any(run, ok):
        n = len(run["f"])
        me = {"box": run["box"], "ln": line_of[id(run["toks"][0])]}
        return [c for c in ok if any(continues({**me, "s": c[1], "e": c[1] + n}, st) for st in held[c[0]])]
    by_len = sorted(runs, key=lambda r: (-len(r["f"]), line_of[id(r["toks"][0])], r["box"][0]))
    later = []
    for run in by_len:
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
    for run in later:
        if any(id(t) in taken or twice(t) for t in run["toks"]):
            continue
        ok = viable(run)
        if ok and run["f"] in crowded:
            ok = continues_any(run, ok)
        if ok:
            place_run(run, ok)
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

    def walk(rid, ts, p, hi):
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
                k = p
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
                if hi - st["e"] >= 1:
                    last = max(st["ws"], key=lambda w: (line_of[id(w[0])], w[0]["box"][0]))[0]
                    ln = line_of[id(last)]
                    got_ = walk(rid, [t for t in lines[ln] if t["box"][0] > last["box"][0]], st["e"], hi)
                    if not got_ and ln + 1 < len(lines):
                        nxt = lines[ln + 1]
                        for i0 in range(len(nxt)):
                            got_ = walk(rid, nxt[i0:], st["e"], hi)
                            if got_ and (sum(w[2] - w[1] for w in got_) >= RUN_MIN or got_[-1][2] >= hi - 1):
                                break
                            got_ = []
                    if got_:
                        give(rid, got_[0][1], got_)
                        added = True
                lo = sts[k - 1]["e"] if k else 0
                if st["s"] - lo >= 1:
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
        frac = ((at[cut - 1] + 1 + at[cut]) / 2) / max(1, len(raw))
        x = x0 + (x1 - x0) * frac
        mid = (at[cut - 1] + 1 + at[cut]) // 2
        base = {k: v for k, v in t.items() if k != "poly"}
        p0 = words._split_poly(t.get("poly"), 0.0, frac) if t.get("poly") else None
        p1 = words._split_poly(t.get("poly"), frac, 1.0) if t.get("poly") else None
        p0 = words._quad_poly(p0, 1000.0, 1000.0) if p0 is not None else None
        p1 = words._quad_poly(p1, 1000.0, 1000.0) if p1 is not None else None
        out.append({**base, "text": raw[:mid], "box": [x0, y0, round(x, 1), y1], "cut_from": raw, **({"poly": p0} if p0 else {})})
        out.append({**base, "text": raw[mid:], "box": [round(x, 1), y0, x1, y1], "cut_from": raw, **({"poly": p1} if p1 else {})})
    return out


REST_MIN = 0.8
REST_LEAD = 0.08


def _extend(got: dict, cand: list[dict], H: float, texts: dict, roles: dict) -> None:
    import re
    taken = {id(w[0]) for ws in got.values() for w in ws}
    held = [w[0]["box"] for ws in got.values() for w in ws]

    def twice(t):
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
                    xs = sorted(w[0]["box"] for w in grp)
                    sp = sorted(max(0.0, q[0] - p_[2]) for p_, q in zip(xs, xs[1:]))
                    # print-fact: a display's parts stand further apart than the words of a line
                    reach = 2.5 * H if disp else max(1.6 * (sp[len(sp) // 2] if sp else 0.0), 0.7 * H)
                    near = t["box"][2] >= b[0] - reach and t["box"][0] <= b[2] + reach
                    is_tag = bool(tag) and re.fullmatch(r"\(\s*" + re.escape(tag.group(1) or tag.group(2)) + r"\s*\)\.?", t["text"].strip())
                    if near or is_tag:
                        at = min(w[1] for w in grp) if t["box"][2] <= b[0] + 1 else max(w[2] for w in grp)
                        ws.append((t, at, at))
                        free.remove(t)
                        added = True
            if not added:
                break


def _line_groups(ws: list[tuple[dict, int, int]], H: float, skew: float | None = None) -> list[list[tuple[dict, int, int]]]:
    sk = _toks_skew([w[0] for w in ws]) if skew is None else skew
    y_of = lambda w: pin.yc(w[0]) - sk * pin.xc(w[0])
    out: list = []
    for w in sorted(ws, key=lambda w: (y_of(w), w[0]["box"][0])):
        if out and abs(y_of(w) - statistics.mean(y_of(x) for x in out[-1])) < 0.6 * H:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(g, key=lambda w: w[0]["box"][0]) for g in out]


def measure(g, box, height_pt: float, text: str) -> dict:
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
    # print-fact: descenders are sparse: the lowest row still dense with ink is the baseline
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


def _table_cells(el: Element) -> list[list[float]]:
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
        if not box and ost.get("base"):
            try:
                box = o.reading(ost["base"]).get("box")
            except Exception:          # noqa: BLE001
                box = None
        if box:
            out.append(box)
    return out


def _spans(text: str, at: list[int], groups: list[list[tuple[dict, int, int]]]) -> list[tuple[int, int]]:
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
    st = st or el.state()
    slug, page = el.ref.slug, el.ref.page
    from . import viewer
    w_pt, h_pt = viewer.page_size(slug, page)
    toks = page_tokens(slug, page) if toks is None else toks
    col = st["columns"][-1]["id"] if st["columns"] else "text"
    rows = [(rid, cells.get(col) or " ".join(v for v in cells.values() if v)) for rid, cells in st["rows"].items()]
    try:
        from . import contents as _C
        if st["kind"] == "table" and _C.is_contents(el, st):
            # print-fact: a contents line prints its label, title and page number on one line
            rows = [(rid, " ".join(v for v in cells.values() if v)) for rid, cells in st["rows"].items()]
    except Exception:          # noqa: BLE001
        pass
    roles = {r: v.get("role") for r, v in (st.get("roles") or {}).items()}
    marked = st.get("marked") or {}
    hand_ev = {r: e for (r, c), e in pin.agent_boxes(el, st).items()}
    hand = {r: e["box"] for r, e in hand_ev.items()}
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
        theirs_ = _table_cells(el)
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
            hp = pin.valid_poly(hand_ev[rid].get("poly"))
            blocks[rid] = {"box": hand[rid], "how": "hand", "text": text, **({"poly": hp} if hp else {})}
            if ws and F and found >= 0.9 * len(F):
                blocks[rid]["by_words"] = [round(v, 1) for v in _union([w[0]["box"] for w in ws])]
            lines[rid] = [{"box": hand[rid], "text": text, "span": [0, len(text)], "how": "hand", **({"poly": hp} if hp else {})}]
            continue
        if ws and (found >= max(1, min(len(F), 0.3 * len(F))) or figure):
            disp = role == "display" or "display" in styles(mk, text)
            groups = [ws] if disp or figure else _line_groups(ws, H)
            spans = [(0, len(text))] if len(groups) == 1 else _spans(text, at, groups)
            lb = []
            for gi, (grp, sp) in enumerate(zip(groups, spans)):
                box = _union([w[0]["box"] for w in grp])
                if g is not None and not figure:
                    theirs = [w[0]["box"] for r2, ws2 in got.items() if r2 != rid for w in ws2]
                    for q in theirs:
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
                if not disp and (not figure or len(_line_groups(grp, H)) == 1):
                    lp = _line_poly([w[0] for w in grp], box)
                    if lp is not None:
                        L["poly"] = lp
                if added[0] > 1.5 or added[1] > 1.5:
                    L["ink_extended"] = added
                if gi < len(groups) - 1 and sp[1] > 0 and text[sp[1] - 1:sp[1]].isalpha() and text[sp[1]:sp[1] + 1].isalpha():
                    L["hyphen"] = True
                if gi < len(groups) - 1 and not disp and not figure:
                    # print-fact: a word broken at a line's end is one word, or a word with its own hyphen, never two words
                    last = max(grp, key=lambda w: w[0]["box"][0])[0]["text"].rstrip()
                    if len(last) > 2 and last[-1] in "-‐‑¬" and last[-2].isalpha():
                        e = sp[1]
                        while e > 0 and text[e - 1] in " -‐‑":
                            e -= 1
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
            if len(lb) == 1 and lb[0].get("poly"):
                B["poly"] = lb[0]["poly"]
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
            rb = [max(0.0, min(1000.0, float(x))) for x in rbox[rid]]
            blocks[rid] = {"box": rb, "how": "reading", "text": text}
            lines[rid] = [{"box": rb, "text": text, "span": [0, len(text)], "how": "reading"}]
            continue
        if rid in is_part:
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
    # print-fact: the OCR reads a displayed formula in pieces, its parts over and under each other; the layout sees it whole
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


KEY_COLS = ("key", "mark", "sign", "note")


def notes_table(el: Element, st: dict) -> bool:
    from . import cite
    return st.get("kind") == "table" and len(st.get("columns") or []) >= 2 and bool(cite.FN_EL.match(el.ref.element or "")) \
        and bool(note_columns(st)[1])


def note_columns(st: dict) -> tuple[str | None, list[str]]:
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
                return out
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


def _token_gutter(cand: list[dict]) -> float | None:
    if len(cand) < 4:
        return None
    x0 = min(t["box"][0] for t in cand)
    x1 = max(t["box"][2] for t in cand)
    if x1 - x0 < 300:
        return None
    lo, hi = int(x0 + 0.25 * (x1 - x0)), int(x0 + 0.75 * (x1 - x0))
    gaps: list[list[int]] = []
    for x in range(lo, hi + 1):
        if not any(t["box"][0] < x < t["box"][2] for t in cand):
            if gaps and gaps[-1][1] == x - 1:
                gaps[-1][1] = x
            else:
                gaps.append([x, x])
    best = max(gaps, key=lambda g_: g_[1] - g_[0], default=None)
    if not best or best[1] - best[0] < 15:
        return None
    cut = round((best[0] + best[1]) / 2.0, 1)
    left_n = sum(1 for t in cand if pin.xc(t) < cut)
    right_n = sum(1 for t in cand if pin.xc(t) > cut)
    if left_n < 4 or right_n < 4:
        return None
    return cut


def _dedup_note_tokens(toks: list[dict]) -> list[dict]:
    """Keep individual words over wider overlapping multi-word OCR spans."""
    ordered = sorted(toks, key=lambda t: (t["box"][2] - t["box"][0], -(t.get("conf") or 0)))
    kept: list[dict] = []
    for t in ordered:
        b = t["box"]
        w, h = max(1e-3, b[2] - b[0]), max(1e-3, b[3] - b[1])
        cov = 0.0
        for k in kept:
            kb = k["box"]
            ox = max(0.0, min(b[2], kb[2]) - max(b[0], kb[0]))
            oy = max(0.0, min(b[3], kb[3]) - max(b[1], kb[1]))
            if oy > 0.4 * min(h, kb[3] - kb[1]) and ox > 0:
                cov += ox
        if cov < 0.65 * w:
            kept.append(t)
    return kept


def _fuzzy_note_cells(col: str, rows: list[tuple[str, str]], mine: list[dict], out: dict, dest: dict) -> None:
    """Align unplaced notes in reading order onto a column's deduplicated OCR token stream."""
    import difflib
    if not mine or not rows:
        return
    split_toks: list[dict] = []
    for t in _dedup_note_tokens(mine):
        txt = t["text"]
        parts = re.split(r"(?<=\.)(?=[-–—])|(?<=[-–—])(?=[A-Za-z0-9'°\"])", txt)
        if len(parts) > 1 and sum(len(p) for p in parts) == len(txt):
            b = t["box"]
            w = b[2] - b[0]
            pos = 0
            base = {k: v for k, v in t.items() if k != "poly"}
            for p in parts:
                if p.strip():
                    f0, f1 = pos / len(txt), (pos + len(p)) / len(txt)
                    x0 = b[0] + w * f0
                    x1 = b[0] + w * f1
                    sp_ = words._split_poly(t.get("poly"), f0, f1) if t.get("poly") else None
                    sp_ = words._quad_poly(sp_, 1000.0, 1000.0) if sp_ is not None else None
                    split_toks.append({**base, "text": p, "box": [round(x0, 1), b[1], round(x1, 1), b[3]], **({"poly": sp_} if sp_ else {})})
                pos += len(p)
        else:
            split_toks.append(t)
    if not split_toks:
        return
    lh = statistics.median(t["box"][3] - t["box"][1] for t in split_toks) or 6.0
    ts = sorted(split_toks, key=lambda t: pin.yc(t))
    glines: list[list[dict]] = []
    for t in ts:
        if glines and abs(pin.yc(t) - statistics.median(pin.yc(u) for u in glines[-1])) < 0.55 * lh:
            glines[-1].append(t)
        else:
            glines.append([t])
    ordered = [t for ln in glines for t in sorted(ln, key=lambda u: u["box"][0])]
    stream: list[str] = []
    cmap: list[tuple[int, int, int]] = []
    for ti, t in enumerate(ordered):
        f = tfold(t["text"])
        if not f:
            continue
        for ci, ch in enumerate(f):
            stream.append(ch)
            cmap.append((ti, ci, len(f)))
    S = "".join(stream)
    if not S:
        return
    pos = 0
    for rid, text in rows:
        F = folded(text)[0]
        if not F or pos >= len(S):
            continue
        if (rid, col) in out:
            ob = out[(rid, col)]["box"]
            # Advance stream cursor past already-placed row so following notes align monotonically.
            end_i = next((k for k in range(len(cmap) - 1, pos - 1, -1)
                          if _inside(ordered[cmap[k][0]], ob, 2.0)), None)
            if end_i is not None:
                pos = end_i + 1
            continue
        start = max(0, pos - 3)
        win_len = max(len(F) + 50, int(len(F) * 1.6) + 30)
        sub = S[start:start + win_len]
        sm = difflib.SequenceMatcher(None, F, sub, autojunk=False)
        blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
        if not blocks:
            continue
        best_span = None
        for bi in range(len(blocks)):
            for bj in range(bi, len(blocks)):
                grp = [b for b in blocks[bi:bj + 1] if b.a >= blocks[bi].a and b.a + b.size <= blocks[bj].a + blocks[bj].size]
                if not grp:
                    continue
                b0, b1 = grp[0].b, grp[-1].b + grp[-1].size
                span_b = b1 - b0
                if span_b > int(len(F) * 1.25) + 8:
                    break
                matched = sum(b.size for b in grp)
                extra = max(0, span_b - matched)
                score = matched - 0.55 * extra - 0.18 * max(0, b0 - 4)
                if best_span is None or score > best_span[0]:
                    best_span = (score, matched / len(F), grp)
        if not best_span or best_span[1] < 0.45:
            continue
        grp = best_span[2]
        a0, b0 = grp[0].a, grp[0].b
        a1, b1 = grp[-1].a + grp[-1].size, grp[-1].b + grp[-1].size
        s0 = max(pos, start + max(0, b0 - a0))
        s1 = min(len(S), start + min(len(sub), b1 + (len(F) - a1)))
        if s1 <= s0:
            s0 = max(0, start + max(0, b0 - a0))
        if s1 <= s0:
            continue
        tok_spans: dict[int, list[int]] = {}
        for k in range(s0, s1):
            ti, ci, flen = cmap[k]
            if ti not in tok_spans:
                tok_spans[ti] = [ci, ci + 1, flen]
            else:
                tok_spans[ti][1] = ci + 1
        boxes = []
        for ti, (c0, c1, flen) in sorted(tok_spans.items()):
            tb = ordered[ti]["box"]
            tw = tb[2] - tb[0]
            x0 = round(tb[0] + tw * (c0 / flen), 1)
            x1 = round(tb[0] + tw * (c1 / flen), 1)
            if x1 > x0:
                boxes.append([x0, round(float(tb[1]), 1), x1, round(float(tb[3]), 1)])
        if not boxes:
            continue
        lgs: list[list[list[float]]] = []
        for b in boxes:
            yc = (b[1] + b[3]) / 2
            if lgs and abs(yc - (lgs[-1][0][1] + lgs[-1][0][3]) / 2) < 0.65 * lh:
                lgs[-1].append(b)
            else:
                lgs.append([b])
        ls = [[round(min(x[0] for x in g_), 1), round(min(x[1] for x in g_), 1),
               round(max(x[2] for x in g_), 1), round(max(x[3] for x in g_), 1)] for g_ in lgs]
        dest[rid] = {"box": _union(ls), "how": "token", "lines": ls}
        pos = s1


def _runin_keys(st: dict, key: str, tcol: str, out: dict, g, side: list[float], one_line: float,
                cand: list[dict], hand: dict) -> None:
    """Box unplaced alphabetic prefix note keys (e.g. 'NOTE') printed at the start of a note's first line."""
    for r, cells in st["rows"].items():
        k = str(cells.get(key) or "").strip()
        if not k or (r, key) in out or (r, key) in hand:
            continue
        x = out.get((r, tcol))
        if not x or not x.get("lines"):
            continue
        line = x["lines"][0]
        k_clean = k.strip("^()[] ")
        if not k_clean:
            continue
        text = str(cells.get(tcol) or "").strip()
        fk, ft = tfold(k_clean), tfold(text)
        if len(fk) >= 2 and fk.isalpha() and (ft.startswith(fk) or any(tfold(t["text"]).startswith(fk)
                                                                       and abs(pin.yc(t) - (line[1] + line[3]) / 2) <= one_line
                                                                       and abs(t["box"][0] - line[0]) <= 12.0 for t in cand)):
            hits = [t for t in cand if tfold(t["text"]).startswith(fk)
                    and abs(pin.yc(t) - (line[1] + line[3]) / 2) <= one_line
                    and abs(t["box"][0] - line[0]) <= 12.0]
            if hits:
                best = min(hits, key=lambda t: (t["box"][2] - t["box"][0], abs(t["box"][0] - line[0])))
                tb = best["box"]
                bf = tfold(best["text"])
                if len(bf) > len(fk) + 2:
                    kb = [round(float(tb[0]), 1), round(float(tb[1]), 1),
                          round(float(tb[0] + (tb[2] - tb[0]) * len(fk) / len(bf)), 1), round(float(tb[3]), 1)]
                else:
                    kb = [round(float(v), 1) for v in tb]
                if kb[2] > kb[0] and not any(words._iou(kb, o["box"]) > 0.3 for (r2, c2), o in out.items() if c2 == key and r2 != r):
                    out[(r, key)] = {"box": kb, "how": "token", "lines": [kb]}


def key_run(g, line: list[float], key: str, lo: float = 0.0, kx: float | None = None) -> tuple[list[float], float] | None:
    if g is None or not line or not str(key or "").strip():
        return None
    import numpy as np
    Hp, Wp = g.shape
    n = len(str(key).strip())
    y0, y1 = max(0, int(line[1] / 1000 * Hp)), min(Hp, int(line[3] / 1000 * Hp) + 1)
    h = max(4, y1 - y0)
    cw = 0.6 * h
    X0 = max(int(lo / 1000 * Wp), int(line[0] / 1000 * Wp - (n + 1.5) * cw), 0)
    X1 = min(Wp, int(line[2] / 1000 * Wp) + 1)
    if X1 - X0 < 4:
        return None
    band = g[y0:y1, X0:X1]
    thr = min(160, float(np.percentile(band, 90)) - 50)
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
    runs = [r for r in runs if int(prof[r[0]:r[1]].sum()) >= 4]
    if len(runs) < 2:
        return None
    # print-fact: a narrow '1' stands apart from the next figure of its key by more than the letters of a word do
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
        return None
    rest = sorted(r[1] - r[0] for r in runs[best[1] + 1:])
    # print-fact: a typescript's letters stand apart as far as a key from its text
    if len(rest) >= 4 and rest[len(rest) // 2] < 1.3 * cw:
        return None
    if kx is not None and abs((X0 + a1) / Wp * 1000 - kx) > max(1.0, 0.5 * cw / Wp * 1000):
        return None
    ys = dark[:, a0:a1].any(axis=1).nonzero()[0]
    # print-fact: a key's ink lies whole inside its line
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
        # print-fact: an OCR engine's word box is not the height of the word's ink
        hi = hi if words.fitted(toks) else None
    hand_ev = pin.agent_boxes(el, st)
    hand = {k: e["box"] for k, e in hand_ev.items()}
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
        # print-fact: the words beside a note on its line are often the next note's
        got = locate(rows, cs, H, {})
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
                # print-fact: a note is printed on lines that follow each other
                # print-fact: a note goes on to the next line from the end of a line to the start of the next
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
    undecided = len(tcols) >= 2 and all(sides[c] == full for c in tcols)
    if undecided and len(tcols) == 2:
        cut = _token_gutter(cand)
        if cut is not None:
            sides = {tcols[0]: [full[0], cut], tcols[1]: [cut, full[1]]}
            undecided = False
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
        fuzzy: dict = {}
        if not undecided and any(r not in raw for r, _ in texts[c]):
            _fuzzy_note_cells(c, texts[c], mine, {(r, c): {"box": _union(bs), "lines": bs} for r, bs in raw.items()}, fuzzy)
            for r, entry in fuzzy.items():
                raw[r] = entry["lines"]
        for r, text in texts[c]:
            if (r, c) in hand:
                hp = pin.valid_poly(hand_ev[(r, c)].get("poly"))
                out[(r, c)] = {"box": hand[(r, c)], "how": "agent", "lines": [hand[(r, c)]], **({"poly": hp} if hp else {})}
            elif r in got:
                ls, lps = [], []
                theirs_ = [b for r2, bs in raw.items() if r2 != r for b in bs]
                grs_r = got[r][0]
                for gi, b in enumerate(raw[r]):
                    if g is not None:
                        b, _ = ink_extend(g, b, 1.2 * (hi or H / pin.LINE_PER_INK), [sx0, 0, sx1, 1000], others + theirs_)
                    b = [round(float(v), 1) for v in b]
                    ls.append(b)
                    lp = _line_poly([w[0] for w in grs_r[gi]], b) if gi < len(grs_r) else None
                    lps.append(lp)
                rec = {"box": _union(ls), "how": "token", "lines": ls}
                if len(ls) == 1 and lps and lps[0] is not None:
                    rec["poly"] = lps[0]
                out[(r, c)] = rec
        if g is not None and not undecided:
            _note_gaps(c, texts[c], out, g, H, [sx0, sx1], region, others, hi)
        for r, entry in fuzzy.items():
            if (r, c) not in out:
                out[(r, c)] = entry
    if key and g is not None:
        ends: dict = {}
        one_line = statistics.median([x["lines"][0][3] - x["lines"][0][1] for (r, c), x in out.items() if c in tcols and x["lines"]] or [H])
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
                        continue
                    kx = None
                    if not sure_only:
                        if len(ends.get(c) or []) < 2:
                            continue
                        kx = statistics.median(ends[c])
                    line = x["lines"][0]
                    if line[3] - line[1] > 1.8 * one_line:
                        continue
                    if line[0] - edge[c] > 2.5 * one_line:
                        continue
                    same = [o["lines"][0] for (r2, c2), o in out.items() if c2 == c and r2 != r and o["lines"]
                            and min(o["lines"][0][3], line[3]) - max(o["lines"][0][1], line[1]) > 0.5 * (line[3] - line[1])
                            and o["lines"][0][2] <= line[0] + 1]
                    lo = max([b[2] for b in same] + [sides[c][0]])
                    kr = key_run(g, line, k.strip("^") or k, lo, kx)
                    if not kr:
                        continue
                    kb, tx = kr
                    # print-fact: a key is never higher than its line
                    if kb[3] - kb[1] > 1.3 * one_line:
                        continue
                    # print-fact: each key is printed once
                    if any(words._iou(kb, o["box"]) > 0.3 for (r2, c2), o in out.items() if c2 == key and r2 != r):
                        continue
                    x["keyed"] = True
                    ends.setdefault(c, []).append(kb[2])
                    if x["how"] != "agent" and kb[0] >= line[0] - 1 and tx > line[0]:
                        x["lines"][0] = [tx, line[1], line[2], line[3]]
                        x["box"] = _union(x["lines"])
                        if x.get("poly") and len(x["lines"]) == 1:
                            tp = _trim_poly_x(x["poly"], line[0], line[2], tx, line[2])
                            if tp is not None:
                                x["poly"] = tp
                            else:
                                x.pop("poly", None)
                    if not got_key and c == tcols[0]:
                        out[(r, key)] = {"box": kb, "how": "ink", "lines": [kb]}
                        got_key = True
        for x in out.values():
            x.pop("keyed", None)
        _runin_keys(st, key, tcols[0], out, g, sides[tcols[0]], one_line, cand, hand)
        for r, cells in st["rows"].items():
            if (r, key) in hand and str(cells.get(key) or "").strip():
                hp = pin.valid_poly(hand_ev[(r, key)].get("poly"))
                out[(r, key)] = {"box": hand[(r, key)], "how": "agent", "lines": [hand[(r, key)]], **({"poly": hp} if hp else {})}
    return out


def line_bands(g, box: list[float], others: list, hi: float | None) -> list[list[float]]:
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
        # print-fact: notes are set close: one line's descenders meet the next line's ascenders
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
        # print-fact: a printed line runs on from its start with word-sized gaps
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
    Hp, Wp = g.shape
    order = [r for r, _ in rows]
    hm = hi or H / pin.LINE_PER_INK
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
        # print-fact: the notes' lines begin at the column's left edge: the key's place, or the text's under a hanging indent
        lefts = [o["box"][0] for (r2, c2), o in out.items() if c2 == col] or [b[0] for b in bands]
        if bands and lefts:
            edge = min(lefts)
            bands = [b for b in bands if b[0] - edge <= 4 * hm * Hp / Wp and b[0] >= max(10.0, edge - 20.0)]
        if bands and (above is None or below is None):
            # print-fact: a note's lines run on with no blank wider than a line between them
            down = below is None and above is not None
            bands = _run_on(bands, from_top=down, whole=above is None and below is None,
                            anchor=above[3] if down else below[1] if below is not None else None)
        if not bands:
            continue
        if len(bands) > len(run) > 1:
            left = min(b[0] for b in bands)
            groups = []
            for b in bands:
                if not groups or b[0] - left < 1.2 * hm * Hp / Wp:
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
    try:
        import cv2
        import numpy as np
    except ImportError:
        return
    # print-fact: a rule printed slanted on the scan is one piece over several rows of pixels, never dark over one row
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        if (w > ink.shape[1] / 3 and h < max(3, 0.5 * line_px)) or (h > 3 * line_px and w < line_px):
            ink[lab == i] = False


def _types(rows, roles, blocks, lines, marked, col, w_pt, h_pt):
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
        em = size or body or 10.0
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
            # print-fact: lines set beside a figure end short together, flush with each other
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
        if run_in:
            T.update(indent_em=None, indent_how="run in after the row before on its printed line: no indent of its own", run_in_after=run_in)
            if len(Ls) == 1:
                T["align_how"] = f"the printed line it shares with {run_in}"
        T["measure_em"] = round((b[2] - b[0]) / 1000 * w_pt / em, 1)
        st_ = styles(marked.get((rid, col)), text)
        T["style"], T["style_how"] = st_, ("markup" if marked.get((rid, col)) else "markup: none recorded")
        B["type"] = T


def path(el: Element):
    return el.dir / "lines.json"


def write(el: Element, by: str | None = None, toks=None) -> dict:
    st = el.state()
    got = place(el, st, toks)
    side = {"version": st["version"], "fp": pin.fingerprint(st), "hand": _hand_sig(el, st), "code": CODE, "made": lib.now(), **got}
    lib.write_json(path(el), side)
    el._append("lines", lib.who(by), version=st["version"], **{k: v for k, v in got["counts"].items() if v})
    return side


def _hand_sig(el, st) -> str:
    return ";".join(f"{r}/{c}={e['n']}" for (r, c), e in sorted(pin.agent_boxes(el, st).items()))


_VIEW_MEMO: dict = {}


def view(el: Element, st: dict) -> dict:
    if st["kind"] not in ("text", "figure") and not (st["kind"] == "table" and len(st["columns"]) == 1):
        return {"lines": {}, "blocks": {}, "lines_info": None}
    side = lib.read_json(path(el))
    fp = pin.fingerprint(st)
    hand = _hand_sig(el, st)
    stale = bool(side) and (side.get("version") != st["version"] or side.get("fp") != fp or side.get("hand") != hand)
    if side and not stale and side.get("code") == CODE:
        info = {"made": side.get("made"), "code": side.get("code"), "stale": False, "outdated": False, "counts": side["counts"],
                "width_pt": side.get("width_pt"), "height_pt": side.get("height_pt")}
        return {"lines": side["lines"], "blocks": side["blocks"], "lines_info": info}
    try:
        ws = words.words_path(el.ref.slug, el.ref.page).stat()
        wsig = (ws.st_mtime_ns, ws.st_size)
    except Exception:          # noqa: BLE001
        wsig = None
    ck = (str(el.ref), st["version"], fp, hand, wsig, bool(side), side.get("code") if side else None, id(place), id(page_tokens))
    hit = _VIEW_MEMO.get(ck)
    if hit is not None:
        return hit
    try:
        got = place(el, st)
    except Exception as e:          # noqa: BLE001
        return {"lines": {}, "blocks": {}, "lines_info": {"made": None, "code": CODE, "stale": bool(side), "outdated": False, "counts": None,
                                                          "why": f"placing failed: {e}"}}
    info = {"made": None, "code": CODE, "stale": stale, "outdated": bool(side) and side.get("code") != CODE, "counts": got["counts"],
            "width_pt": got["width_pt"], "height_pt": got["height_pt"], "live": True}
    res = {"lines": got["lines"], "blocks": got["blocks"], "lines_info": info}
    if len(_VIEW_MEMO) > 128:
        _VIEW_MEMO.clear()
    _VIEW_MEMO[ck] = res
    return res
