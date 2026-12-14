from __future__ import annotations

import os
import re
import statistics
from pathlib import Path

from . import lib

TRUSTED = ("token", "crop", "ink")
HANGING = "•·*†‡§¶°"
_WORDS = re.compile(r"[^\W\d_]{2}")
_CACHE: dict = {}


def _key(text) -> str:
    import unicodedata
    t = "".join(ch for ch in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(ch))
    w = re.findall(r"[^\W_]+", t)
    return w[0] if w else ""


def _same(token, label) -> bool:
    a, b = _key(token), _key(label)
    return bool(a) and bool(b) and (a.startswith(b) or b.startswith(a))


def _boxes(side: dict, st: dict, cols: list[str], hand: set) -> dict[str, list]:
    out: dict = {c: [] for c in cols}
    for c in side.get("cells") or []:
        col, rid, b, how = c.get("col"), c.get("row"), c.get("box"), c.get("how")
        if col not in out or rid not in st["rows"] or not b or how not in TRUSTED:
            continue
        hb = hand.get((rid, col))
        if hb and not hb[1] <= (b[1] + b[3]) / 2 <= hb[3]:
            continue
        lab = st["rows"][rid].get(col)
        if not _key(lab) or b[2] <= b[0] or b[3] <= b[1]:
            continue
        # print-fact: a mark printed before a name (a bullet, an asterisk, a dagger) hangs out into the margin: its ink starts before the name's
        if str(lab).strip()[:1] in HANGING:
            continue
        if how != "ink" and not _same(c.get("token"), lab):
            continue
        out[col].append({"row": rid, "x": float(b[0]), "y": (b[1] + b[3]) / 2, "h": float(b[3] - b[1]), "x1": float(b[2]),
                         "box": [round(float(v), 1) for v in b], "how": how})
    return out


def _clusters(vals: list[float], gap: float) -> list[list[int]]:
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    out: list = []
    for i in order:
        if out and vals[i] - vals[out[-1][-1]] <= gap:
            out[-1].append(i)
        else:
            out.append([i])
    done: list = []
    while out:
        c = out.pop(0)
        if vals[c[-1]] - vals[c[0]] <= 2 * gap:
            done.append(c)
            continue
        k = max(range(1, len(c)), key=lambda j: vals[c[j]] - vals[c[j - 1]])
        out[:0] = [c[:k], c[k:]]
    return done


def _fit(xs: list[dict]) -> tuple[float, float]:
    ys = [p["y"] for p in xs]
    if len(xs) < 4 or max(ys) - min(ys) < 100:
        return statistics.median(p["x"] for p in xs), 0.0
    my, mx = statistics.mean(ys), statistics.mean(p["x"] for p in xs)
    b = sum((p["y"] - my) * (p["x"] - mx) for p in xs) / sum((y - my) ** 2 for y in ys)
    b = max(-0.03, min(0.03, b))
    return mx - b * my, b


def _merged(cl: list[list[int]], res: list[float], main: list[int]) -> list[list[int]]:
    mid = [statistics.median(res[i] for i in c) for c in cl]
    k = cl.index(main)
    near = [abs(mid[j] - mid[k]) for j in (k - 1, k + 1) if 0 <= j < len(cl)]
    if not near:
        return cl
    step = min(near)
    out = [list(cl[0])]
    for j in range(1, len(cl)):
        if mid[j] - statistics.median(res[i] for i in out[-1]) < 0.6 * step and main[0] not in cl[j] and main[0] not in out[-1]:
            out[-1] += cl[j]
        else:
            out.append(list(cl[j]))
    return out


def column(pts: list[dict]) -> dict:
    if len(pts) < 4:
        return {"none": "fewer than 4 labels with a box on their own ink"}
    hs = sorted(p["h"] for p in pts)
    h = statistics.median(hs)
    one = [p for p in pts if p["h"] <= 1.6 * h] or pts
    gap = 0.4 * h
    a, b = statistics.median(p["x"] for p in one), 0.0
    for _ in range(3):
        res = [p["x"] - (a + b * p["y"]) for p in one]
        cl = _clusters(res, gap)
        main = max(cl, key=lambda c: (len(c), -min(res[i] for i in c)))
        a, b = _fit([one[i] for i in main])
    res = [p["x"] - (a + b * p["y"]) for p in pts]
    cl = _clusters(res, gap)
    main = max(cl, key=lambda c: (len(c), -min(res[i] for i in c)))
    spread = statistics.median(abs(res[i] - statistics.median(res[j] for j in main)) for i in main)
    mad = lambda xs: statistics.median(abs(x - statistics.median(xs)) for x in xs)
    left = mad(res)
    for what, xs in (("centred", [(p["x"] + p["x1"]) / 2 - b * p["y"] for p in pts]), ("set right", [p["x1"] - b * p["y"] for p in pts])):
        if mad(xs) < left:
            return {"none": f"the column's labels are {what}: where a label starts says no indent"}
    cl = _merged(cl, res, main)
    main = next(c for c in cl if set(main) <= set(c))
    k0 = cl.index(main)
    rows = {}
    for k, c in enumerate(cl):
        for i in c:
            p = pts[i]
            rows[p["row"]] = {"level": k - k0, "x": round(p["x"], 1), "off": round(res[i], 1), "box": p["box"], "how": p["how"]}
    steps = [round(statistics.median(res[i] for i in c), 1) for c in cl]
    return {"rows": rows, "steps": steps, "flush": [round(a, 2), round(b, 4)], "noise": round(spread, 2), "gap": round(gap, 2)}


def pointer(el, events: list[dict]) -> dict | None:
    from .element import CHANGING
    path = el.dir / "pin.json"
    if not path.exists():
        return None
    hand: dict = {}
    for e in events:
        if e["event"] == "pinbox":
            k = f"{e.get('row')}|{e.get('col')}"
            if e.get("box"):
                hand[k] = list(e["box"])
            else:
                hand.pop(k, None)
    return {"path": str(path), "changes": "".join(e["event"][0] for e in events if e["event"] in CHANGING), "hand": hand}


def _side(path: str) -> dict:
    try:
        s = os.stat(path)
    except OSError:
        return {}
    key = (path, s.st_mtime_ns, s.st_size)
    side = _CACHE.get(key)
    if side is None:
        side = lib.read_json(Path(path)) or {}
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[key] = side
    return side


def words_columns(st: dict) -> list[str]:
    from . import structure
    out = []
    for c in structure.text_columns(st):
        vals = [str(r.get(c) or "").strip() for r in st["rows"].values()]
        vals = [v for v in vals if v.strip(" -–—_.…")]
        if vals and sum(bool(_WORDS.search(v)) for v in vals) * 2 > len(vals):
            out.append(c)
    return out


def printed(st: dict) -> dict:
    from . import structure
    if "indent" in st:
        return st["indent"]
    at = st.get("pin_at")
    out: dict = {}
    side = _side(at["path"]) if at else {}
    v = side.get("version")
    ch = (at or {}).get("changes", "")
    if isinstance(v, int) and len(ch) >= v and set(ch[v:]) <= {"c"}:
        cols = words_columns(st)
        hand = {tuple(k.split("|", 1)): b for k, b in at["hand"].items()}
        for col, pts in _boxes(side, st, cols, hand).items():
            out[col] = column(pts)
    st["indent"] = out
    return out
