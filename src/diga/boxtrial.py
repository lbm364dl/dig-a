from __future__ import annotations

import json
import random
from pathlib import Path

from . import boxrules as B
from . import lib
from .element import all_elements

KINDS = ("other_line", "cut_left", "next_cell")
WHOLE_DPI = 150


def _fig_cells(cx: B.Cells) -> list:
    return [key for key, c in sorted(cx.cells.items())
            if c.get("how") != "grid" and not c.get("parts") and cx.is_numeral(*key)]


def plant(cx: B.Cells, rng: random.Random, n: int) -> list[dict]:
    keys = _fig_cells(cx)
    rng.shuffle(keys)
    line = max(cx.pitch, cx.line_gap())
    out = []
    for r, k in keys:
        if len(out) >= n:
            break
        b = list(cx.cells[(r, k)]["box"])
        kind = KINDS[len(out) % len(KINDS)]
        if kind == "other_line":
            new = [b[0], b[1] + line, b[2], b[3] + line]
        elif kind == "cut_left":
            w = (b[2] - b[0]) / max(1, len(B.P.dg(cx.value(r, k))) or 1)
            if b[2] - b[0] < 2.5 * w:
                continue
            new = [b[0] + 1.2 * w, b[1], b[2], b[3]]
        else:
            row = sorted((c["box"][0], kk) for (rr, kk), c in cx.cells.items() if rr == r and kk != k and c.get("how") != "grid")
            nxt = next((kk for x, kk in row if x > b[2]), None)
            if nxt is None:
                continue
            new = list(cx.cells[(r, nxt)]["box"])
        if not (0 <= new[0] < new[2] <= 1000 and 0 <= new[1] < new[3] <= 1000):
            continue
        cx.cells[(r, k)] = {**cx.cells[(r, k)], "box": new, "how": "agent", "parts": None}
        out.append({"cell": f"{r}/{k}", "kind": kind, "was": b, "planted": new})
    cx._gap = None
    return out


def flagged(cx: B.Cells, rules) -> dict:
    out = {}
    for key in sorted(cx.cells):
        clean = cx.clean(*key)
        for name in rules:
            fn = B.RULES.get(name)
            if fn and not (clean and name not in B.CLEAN_TOO):
                why = fn(cx, *key)
                if why:
                    out.setdefault(key, []).append((name, why))
    return out


def _whole(cx: B.Cells, path: Path) -> dict:
    from PIL import Image, ImageDraw
    g = cx.gray()
    H, W = g.shape
    bs = [b for key in cx.cells for b in cx.parts(*key)]
    x0, y0 = max(0, min(b[0] for b in bs) - 10), max(0, min(b[1] for b in bs) - 10)
    x1, y1 = min(1000, max(b[2] for b in bs) + 10), min(1000, max(b[3] for b in bs) + 10)
    im = Image.fromarray(g[int(y0 / 1000 * H):int(y1 / 1000 * H), int(x0 / 1000 * W):int(x1 / 1000 * W)]).convert("RGB")
    d = ImageDraw.Draw(im)
    for b in bs:
        d.rectangle([(b[0] - x0) / 1000 * W, (b[1] - y0) / 1000 * H, (b[2] - x0) / 1000 * W, (b[3] - y0) / 1000 * H],
                    outline=(220, 0, 0), width=2)
    s = WHOLE_DPI / 300
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))))
    im.save(path)
    return {"picture": path.name, "region": [x0, y0, x1, y1], "size": [im.width, im.height]}


def _sheet(cx: B.Cells, keys: list, start: int, path: Path) -> dict:
    from PIL import Image
    tiles = [B._tile(cx, r, k, [], start + i) for i, (r, k) in enumerate(keys)]
    W = max([2 * B.TILE_W + 30] + [t.width + 20 for t in tiles])
    rows, row, w = [], [], 10
    for t in tiles:
        if row and w + t.width + 10 > W:
            rows.append(row)
            row, w = [], 10
        row.append(t)
        w += t.width + 10
    if row:
        rows.append(row)
    sheet = Image.new("RGB", (W, sum(max(t.height for t in rw) + 12 for rw in rows) + 10), (235, 235, 235))
    y = 10
    for rw in rows:
        x = 10
        for t in rw:
            sheet.paste(t, (x, y))
            x += t.width + 10
        y += max(t.height for t in rw) + 12
    sheet.save(path)
    return {f"{start + i}": f"{r}/{k}" for i, (r, k) in enumerate(keys)}


def make(slug: str, units: list[str], out: Path, faults: int = 3, sample: int = 0, seed: int = 1) -> dict:
    from . import harness as H
    h, st, _ = H.state(slug)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    key = {"slug": slug, "seed": seed, "units": {}}
    n = 0
    for uid in units:
        if uid not in st:
            raise lib.DigaError(f"no unit '{uid}' in {slug}'s harness")
        arm = bool(H.accepted_arm(slug, uid))
        rec = {"arm": "rules" if arm else "whole", "elements": {}}
        for el in all_elements(slug, pages=set(st[uid]["unit"].get("pages") or [])):
            s = el.state()
            if not s["rows"] or s.get("retired"):
                continue
            cx = B.Cells(el, s)
            if not cx.cells or cx.gray() is None:
                continue
            e = {}
            if sample:
                real = _fig_cells(cx) + [k for k in sorted(cx.cells) if not cx.is_numeral(*k)]
                pick = rng.sample(real, min(sample, len(real)))
                n += 1
                e["sample"] = {"sheet": f"{n:03d}-sample.png", "crops": _sheet(cx, pick, 1, out / f"{n:03d}-sample.png")}
            planted = plant(cx, rng, faults)
            e["planted"] = planted
            if arm:
                fl = flagged(cx, B.HAND_IN)
                keys = sorted(fl)
                n += 1
                e["shown"] = {"sheet": f"{n:03d}-flagged.png", "crops": _sheet(cx, keys, 1, out / f"{n:03d}-flagged.png") if keys else {}}
                e["flagged"] = [f"{r}/{k}" for r, k in keys]
            else:
                n += 1
                e["shown"] = _whole(cx, out / f"{n:03d}-whole.png")
            rec["elements"][str(el.ref)] = e
        key["units"][uid] = rec
    (out / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    return key


def score(key: dict, verdicts: dict) -> dict:
    out = {}
    for uid, rec in key["units"].items():
        a = out.setdefault(rec["arm"], {"units": 0, "planted": 0, "caught": 0, "missed": 0, "flagged_by_rules": 0, "sampled": 0,
                                        "sampled_wrong": 0})
        a["units"] += 1
        for ref, e in rec["elements"].items():
            v = verdicts.get(ref, {})
            called = set(v.get("wrong") or [])
            sh = e.get("shown") or {}
            for px, py in v.get("wrong_px") or []:
                x0, y0, x1, y1 = sh["region"]
                x, y = x0 + px / sh["size"][0] * (x1 - x0), y0 + py / sh["size"][1] * (y1 - y0)
                called |= {p["cell"] for p in e["planted"] if p["planted"][0] - 5 <= x <= p["planted"][2] + 5
                           and p["planted"][1] - 5 <= y <= p["planted"][3] + 5}
            for p in e["planted"]:
                a["planted"] += 1
                hit = p["cell"] in called and (rec["arm"] == "whole" or p["cell"] in set(e.get("flagged") or []))
                a["caught" if hit else "missed"] += 1
                a["flagged_by_rules"] += p["cell"] in set(e.get("flagged") or [])
            crops = (e.get("sample") or {}).get("crops") or {}
            a["sampled"] += len(crops)
            a["sampled_wrong"] += len(set(crops.values()) & set(verdicts.get(ref, {}).get("sample_wrong") or []))
    return out
