"""Maps for the viewer (R38): what a map trial left beside a source, gathered into one JSON per page. Read only.

A map lives in library/sources/<book>/maps/pNNN/ (map.geojson, georef.json, checks.json, names.json, tint_keys.json,
treaty_probes.json, coast_check.json, overlay*.jpg, ai/...). Vertices are pixels of the full-resolution scan leaf
(maps/scan/*.jp2). That leaf is the image the PDF page is made of, drawn over the whole page (checked on Hertslet v1
pdf 61, 2592x3296 px on 622x791 pt, and v3 pdf 53, 2878x4498 px on 414x647 pt: same aspect within 0.01%, and the
rendered page lines up with the leaf at zero offset), so a pixel maps to permille of the page as x/W, y/H.

The georeference is the trial's own: inverse polynomials pixel -> lon and pixel -> lat (u = x/W, v = y/H; terms 1, u, v,
u2, uv, v2, u3, u2v, uv2, v3). Going the other way (a treaty meridian, a modern coastline onto the scan) is solved by
Newton's method from the linear model.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
from pathlib import Path

import numpy as np

from . import lib

OVERLAY = re.compile(r"overlay[\w-]*\.jpg")
_CACHE: dict = {}
_LOCK = threading.Lock()

OVERLAY_TITLES = {
    "overlay.jpg": ("The trial's own overlay", "classic: tints filled, edges coloured by evidence, doubts circled (drawn by the trial)"),
    "overlay_sam.jpg": ("SAM masks", "SAM 2.1 masks at the printed labels (kept for compact regions with a clear outline: Madagascar)"),
    "overlay_split.jpg": ("Split of same-tint neighbours", "watershed seeded at the labels, then a trace along the printed line (TEED edges)"),
    "overlay_french_flat.jpg": ("French by paper flat-field", "paper colour fitted over the sea and subtracted; purple: blobs with a French label, orange: rejected"),
    "overlay_snap.jpg": ("Outline snapped to printed lines", "red classic, green snapped to the strongest line within 10 px (not adopted)"),
}


def map_dir(slug: str, page: int) -> Path | None:
    d = lib.source_dir(slug) / "maps" / f"p{page:03d}"
    return d if (d / "map.geojson").is_file() else None


def map_pages(slug: str) -> list[int]:
    out = []
    for d in (lib.source_dir(slug) / "maps").glob("p[0-9]*"):
        if (d / "map.geojson").is_file() and d.name[1:].isdigit():
            out.append(int(d.name[1:]))
    return sorted(out)


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---- doubts, sorted by kind for the reviewer (R40) ---------------------------------------------------------------

# Ordered: the first that matches names the doubt. The viewer says what each kind means and what to do about it.
DOUBT_KINDS = [
    ("merged", re.compile(r"several territories of one colou?r|are one \w+ here|whole contiguous tint", re.I)),
    ("damage", re.compile(r"black wedge|scan (covers|is (dark|torn|damaged))|\btorn\b|stain|damage", re.I)),
    ("treaty", re.compile(r"\bArt\.|\bArticle\b|\btreaty\b|shows no such", re.I)),
    ("fade", re.compile(r"\bfades?\b|end of the wash|limit of the colou?r wash", re.I)),
    ("offsheet", re.compile(r"off the sheet|beyond the frame|cut by the frame", re.I)),
    ("label", re.compile(r"\blabel\b", re.I)),
    ("colour", re.compile(r"colou?r|lettering|\bLab\b|\bwash\b|\btint\b|\b(blue|pink|yellow|green|orange|grey|purple)\b", re.I)),
]


def doubt_kind(what: str | None) -> str:
    for k, rx in DOUBT_KINDS:
        if rx.search(what or ""):
            return k
    return "other"


# ---- the georeference ---------------------------------------------------------------------------

def _terms(u, v, deg):
    cols = [np.ones_like(u)]
    for d in range(1, deg + 1):
        for i in range(d + 1):
            cols.append(u ** (d - i) * v ** i)
    return np.stack(cols, -1)


def _dterms(u, v, deg):
    """d/du and d/dv of each term."""
    du, dv = [np.zeros_like(u)], [np.zeros_like(u)]
    for d in range(1, deg + 1):
        for i in range(d + 1):
            a, b = d - i, i
            du.append(a * u ** max(a - 1, 0) * v ** b if a else np.zeros_like(u))
            dv.append(b * u ** a * v ** max(b - 1, 0) if b else np.zeros_like(u))
    return np.stack(du, -1), np.stack(dv, -1)


class Georef:
    def __init__(self, G: dict, model: str):
        m = G["models"][model]
        self.deg = int(model[-1])
        self.sx, self.sy = m["scale"]
        self.lon = np.array(m["lon"])
        self.lat = np.array(m["lat"])
        m1 = G["models"]["poly1"]
        self.l1, self.t1 = np.array(m1["lon"]), np.array(m1["lat"])

    def forward(self, x, y):
        A = _terms(np.asarray(x, float) / self.sx, np.asarray(y, float) / self.sy, self.deg)
        return A @ self.lon, A @ self.lat

    def inverse(self, lon, lat):
        """(lon, lat) -> pixels, and whether the solve converged."""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        # start: the linear model inverted
        a = np.array([[self.l1[1], self.l1[2]], [self.t1[1], self.t1[2]]])
        uv = np.linalg.solve(a, np.stack([lon - self.l1[0], lat - self.t1[0]]))
        u, v = uv[0].copy(), uv[1].copy()
        for _ in range(12):
            A = _terms(u, v, self.deg)
            fl, ft = A @ self.lon - lon, A @ self.lat - lat
            du, dv = _dterms(u, v, self.deg)
            j11, j12, j21, j22 = du @ self.lon, dv @ self.lon, du @ self.lat, dv @ self.lat
            det = j11 * j22 - j12 * j21
            det = np.where(np.abs(det) < 1e-12, 1e-12, det)
            u = u - (j22 * fl - j12 * ft) / det
            v = v - (-j21 * fl + j11 * ft) / det
            u, v = np.clip(u, -2, 3), np.clip(v, -2, 3)
        A = _terms(u, v, self.deg)
        ok = (np.abs(A @ self.lon - lon) < 1e-3) & (np.abs(A @ self.lat - lat) < 1e-3)
        return u * self.sx, v * self.sy, ok


def _georef(d: Path, props: dict):
    G = _read(d / "georef.json")
    if not G:
        return None, None
    model = props.get("georef_model") or min(G["models"], key=lambda k: G["models"][k].get("leave_line_out_rms_km") or 1e9)
    return G, model


# ---- classes ------------------------------------------------------------------------------------

def status_class(p: dict) -> str:
    """One of sovereign, protectorate, sphere, lease, disputed (the fill), or water, boundary, label."""
    kind = (p.get("kind") or "").lower()
    s = (p.get("status") or "").lower()
    if kind == "water":
        return "water"
    if kind == "boundary_ribbon":
        return "boundary"
    if kind == "label":
        return "label"
    if re.search(r"disputed|\bclaim", s):
        return "disputed"
    if kind == "lease" or "lease" in s:
        return "lease"
    if "sphere" in s or kind == "sphere":
        return "sphere"
    if "protectorate" in s and not re.search(r"possession|independent|sovereign|colony", s):
        return "protectorate"
    return "sovereign"


def _legend(d: Path, props: dict, feats: list[dict], scan: Path | None) -> list[dict]:
    """The legend: one entry per colour class the trial keyed, with the printed words and a swatch sampled from the scan."""
    T = _read(d / "tint_keys.json") or {}
    classes = T.get("classes") or {}
    printed = [x.strip() for x in (props.get("legend_printed") or "").split(";") if x.strip()]
    rgb = _swatches(scan, classes) if scan else {}
    out = []
    for k, c in classes.items():
        if k in ("paper", "occluded"):
            continue
        mine = [f for f in feats if f.get("class") == k]
        words = None
        colour = k.split("_")[-1].replace("light", "light ").replace("dark", "dark ").strip()
        for pr in printed:      # "French Purple", "Italian Light Green": the colour word ends the entry
            if pr.lower().replace(" ", "").endswith(colour.replace(" ", "").lower()):
                words = pr
                break
        if not words:
            lf = next((f for f in mine if str(f.get("name_from", "")).startswith("legend")), None)
            words = lf["name_printed"] if lf else None
        out.append({"key": k, "printed": words, "from": c.get("from"), "colour": colour, "rgb": rgb.get(k),
                    "box": (c.get("boxes") or [None])[0], "features": [f["id"] for f in mine]})
    return out


def _swatches(scan: Path, classes: dict) -> dict:
    try:
        from PIL import Image
        im = Image.open(scan).convert("RGB")
    except Exception:
        return {}
    out = {}
    for k, c in classes.items():
        px = []
        for b in c.get("boxes") or []:
            a = np.asarray(im.crop(tuple(int(v) for v in b)))
            if a.size:
                px.append(a.reshape(-1, 3))
        if px:
            out[k] = [int(v) for v in np.median(np.concatenate(px), 0)]
    return out


# ---- geometry helpers ---------------------------------------------------------------------------

def _inside(pt, ring) -> bool:
    x, y = pt
    r = np.asarray(ring, float)
    x0, y0, x1, y1 = r[:, 0], r[:, 1], np.roll(r[:, 0], -1), np.roll(r[:, 1], -1)
    c = ((y0 > y) != (y1 > y)) & (x < (x1 - x0) * (y - y0) / np.where(y1 == y0, 1e-9, y1 - y0) + x0)
    return bool(c.sum() % 2)


def _seg_dist(P, ring):
    """Distance from each point of P to the closed ring (pixels)."""
    r = np.asarray(ring, float)
    a, b = r, np.roll(r, -1, 0)
    ab = b - a
    L = (ab ** 2).sum(1)
    L[L == 0] = 1e-9
    P = np.asarray(P, float)[:, None, :]
    t = np.clip(((P - a) * ab).sum(2) / L, 0, 1)
    q = a + t[..., None] * ab
    return np.sqrt(((P - q) ** 2).sum(2)).min(1)


def _anchor(rings) -> list[float]:
    """A point well inside the outer ring (with its holes), for the label and unplaced doubts."""
    outer = np.asarray(rings[0], float)
    x0, y0 = outer.min(0)
    x1, y1 = outer.max(0)
    best, bd = [float((x0 + x1) / 2), float((y0 + y1) / 2)], -1.0
    n = 24
    xs, ys = np.linspace(x0, x1, n + 2)[1:-1], np.linspace(y0, y1, n + 2)[1:-1]
    cand = [(x, y) for x in xs for y in ys if _inside((x, y), outer) and not any(_inside((x, y), h) for h in rings[1:])]
    if cand:
        dist = _seg_dist(cand, outer)
        for h in rings[1:]:
            dist = np.minimum(dist, _seg_dist(cand, h))
        i = int(np.argmax(dist))
        best, bd = [float(cand[i][0]), float(cand[i][1])], float(dist[i])
    return [round(best[0], 1), round(best[1], 1)]


def _area_px(ring) -> float:
    r = np.asarray(ring, float)
    return float(abs(np.dot(r[:, 0], np.roll(r[:, 1], -1)) - np.dot(r[:, 1], np.roll(r[:, 0], -1))) / 2)


# ---- the map ------------------------------------------------------------------------------------

def _sig(d: Path) -> tuple:
    return tuple(sorted((str(p.relative_to(d)), p.stat().st_mtime_ns, p.stat().st_size) for p in d.rglob("*") if p.is_file()))


def map_view(slug: str, page: int) -> dict:
    s = lib.source(slug)
    slug = s["slug"]
    d = map_dir(slug, page)
    if not d:
        return {"slug": slug, "page": page, "map": False, "pages": map_pages(slug)}
    key = (slug, page)
    sig = _sig(d)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    out = _build(slug, page, d)
    with _LOCK:
        _CACHE[key] = (sig, out)
    return out


def _scan_path(slug: str, props: dict) -> Path | None:
    sc = (props.get("source") or {}).get("scan")
    p = lib.source_dir(slug) / sc if sc else None
    return p if p and p.is_file() else None


def _build(slug: str, page: int, d: Path) -> dict:
    fc = _read(d / "map.geojson")
    props = fc.get("properties") or {}
    G, model = _georef(d, props)
    W, H = (G or {}).get("size") or [None, None]
    scan = _scan_path(slug, props)
    if not W and scan:
        from PIL import Image
        W, H = Image.open(scan).size
    gr = Georef(G, model) if G else None

    feats, points, doubts = [], [], []
    for i, f in enumerate(fc.get("features") or []):
        p = f.get("properties") or {}
        fid = p.get("region") or f"point{i}"
        common = {"id": fid, "kind": p.get("kind"), "name_printed": p.get("name_printed"), "name_normalised": p.get("name_normalised"),
                  "status": p.get("status"), "status_class": status_class(p), "name_from": p.get("name_from"),
                  "treaty_refs": p.get("treaty_refs_printed"), "confidence": p.get("confidence")}
        if (f.get("geometry") or {}).get("type") == "Point":
            px = p.get("_px") or p.get("px")
            points.append({**common, "px": px})
            for j, dd in enumerate(p.get("doubts") or []):
                doubts.append({"id": f"{fid}/d{j + 1}", "feature": fid, "what": dd.get("what"), "kind": doubt_kind(dd.get("what")),
                               "px": px, "placed": False})
            continue
        rings = p.get("_px") or []
        if not rings:
            continue
        evid = p.get("_evidence") or [[] for _ in rings]
        anchor = _anchor(rings)
        ft = {**common, "class": p.get("class"), "area_km2": p.get("area_km2"), "edge_firm_share": p.get("edge_firm_share"),
              "valid_as_drawn": p.get("valid_as_drawn"), "anchor": anchor,
              "rings": [[[round(float(x), 1), round(float(y), 1)] for x, y in r] for r in rings], "evidence": evid,
              "evidence_share": _shares(evid)}
        feats.append(ft)
        for j, dd in enumerate(p.get("doubts") or []):
            if "px_from" in dd:
                a, b = dd["px_from"], dd["px_to"]
                at, placed, seg = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], True, [a, b]
            elif "px" in dd:
                at, placed, seg = dd["px"], True, None
            else:
                at, placed, seg = anchor, False, None
            doubts.append({"id": f"{fid}/d{j + 1}", "feature": fid, "what": dd.get("what"), "kind": doubt_kind(dd.get("what")),
                           "px": [round(float(v), 1) for v in at],
                           "placed": placed, "segment": seg, "length_px": dd.get("length_px")})

    checks = _read(d / "checks.json") or {}
    probes = _probes(d, feats, gr, checks)
    out = {
        "slug": slug, "page": page, "map": True, "pages": map_pages(slug), "size": [W, H],
        "title": props.get("title_printed"), "map_date": props.get("map_date"), "map_date_basis": props.get("map_date_basis"),
        "source": props.get("source"), "base_map": props.get("base_map"), "note_printed": props.get("note_printed"),
        "legend_printed": props.get("legend_printed"), "projection": props.get("projection"), "km_per_px": props.get("km_per_px"),
        "features": feats, "points": points, "doubts": doubts,
        "legend": _legend(d, props, feats, scan),
        "georef": _georef_view(G, model) if G else None,
        "checks": {"closure": checks.get("closure"), "overlaps": checks.get("overlaps"), "gaps": checks.get("gaps_inside_union"),
                   "lakes": checks.get("lakes_vs_natural_earth"), "coast": _read(d / "coast_check.json")},
        "probes": probes,
        "method": _method(slug, page),
        "ai": _ai(d, gr),
        "overlays": [{"file": p.name, "title": OVERLAY_TITLES.get(p.name, (p.stem, ""))[0], "about": OVERLAY_TITLES.get(p.name, ("", ""))[1]}
                     for p in sorted(d.glob("overlay*.jpg")) if p.name != "overlay_1600.jpg"],
        "modern": ne_dir() is not None,
    }
    return out


def _shares(evid) -> dict:
    allv = [e for r in evid for e in r]
    n = len(allv) or 1
    return {k: round(allv.count(k) / n, 3) for k in ("line", "tint", "frame", "fade", "label") if k in allv}


def _georef_view(G: dict, model: str) -> dict:
    mods = {}
    for k, m in G["models"].items():
        mods[k] = {"rms_km": m.get("rms_km"), "p95_km": m.get("p95_km"), "max_km": m.get("max_km"), "n": m.get("n"),
                   "loo_rms_km": m.get("leave_line_out_rms_km"), "loo": m.get("leave_line_out")}
    m = G["models"][model]
    tracks = []
    for L in G.get("lines") or []:
        k = f"{L['kind']} {L['value']}"
        smp = (G.get("samples") or {}).get(k) or []
        step = max(1, len(smp) // 120)
        tracks.append({"kind": L["kind"], "value": L["value"], "label": L.get("label"), "n": L.get("n"), "dropped": L.get("dropped"),
                       "px": [[round(x, 1), round(y, 1)] for x, y in smp[::step]]})
    return {"model": model, "deg": int(model[-1]), "scale": m["scale"], "lon": m["lon"], "lat": m["lat"], "models": mods,
            "km_per_px": G.get("km_per_px"), "frame": G.get("frame"), "tracks": tracks}


def _method(slug: str, page: int) -> dict:
    import tomllib
    f = lib.source_dir(slug) / "method" / "maps.toml"
    try:
        t = tomllib.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    keys = [k for k in t if re.fullmatch(rf"p0*{page}(_.*)?", k)]
    return {k: t[k] for k in keys}


def _probes(d: Path, feats: list[dict], gr: Georef | None, checks: dict) -> list[dict]:
    """Treaty probes: the result from checks.json, the vertices it measured (px) and the treaty line drawn on the scan."""
    P = _read(d / "treaty_probes.json") or []
    res = {r["name"]: r for r in checks.get("treaty") or []}
    if not P or not gr:
        return [dict(r) for r in res.values()]
    byid = {f["id"]: f for f in feats}
    out = []
    for p in P:
        r = dict(res.get(p["name"]) or {"name": p["name"], "text": p.get("text"), "region": p["region"]})
        f = byid.get(p["region"])
        if not f:
            out.append(r)
            continue
        px = np.asarray(f["rings"][0], float)
        lon, lat = gr.forward(px[:, 0], px[:, 1])
        sel = p["select"]
        m = np.ones(len(px), bool)
        for part in sel.split("&"):
            if part.startswith("near:"):
                o = byid.get(part[5:])
                m &= (_seg_dist(px, o["rings"][0]) < 0.04 * 111.32 / (gr_km_px(gr) or 1)) if o else False   # within 0.04 deg, as checks.py
            elif part[:3] in ("lon", "lat") and part[3] in "<>":
                v = lon if part[:3] == "lon" else lat
                x = float(part[4:])
                m &= (v < x) if part[3] == "<" else (v > x)
        e = p.get("expect") or {}
        line = None
        if m.any() and ("lon" in e or "lat" in e):
            if "lon" in e:
                a, b = lat[m].min(), lat[m].max()
                t = np.linspace(a - 0.15, b + 0.15, 40)
                x, y, ok = gr.inverse(np.full_like(t, e["lon"]), t)
            else:
                a, b = lon[m].min(), lon[m].max()
                t = np.linspace(a - 0.15, b + 0.15, 40)
                x, y, ok = gr.inverse(t, np.full_like(t, e["lat"]))
            line = [[round(float(x[i]), 1), round(float(y[i]), 1)] for i in range(len(t)) if ok[i]]
        r |= {"select": sel, "expect_raw": e, "vertices_px": [[round(float(a), 1), round(float(b), 1)] for a, b in px[m]], "line_px": line}
        out.append(r)
    return out


def gr_km_px(gr: Georef) -> float:
    """km per pixel at the centre of the scan."""
    x, y = gr.sx / 2, gr.sy / 2
    lo, la = gr.forward([x, x], [y, y + 1])
    return abs(la[1] - la[0]) * 111.32


def _ai(d: Path, gr: Georef | None) -> dict:
    """The AI trial's results that hold geometry (split traces, snapped outlines, label and prompt points); the others
    are shown as their overlay images."""
    a = d / "ai"
    out: dict = {}
    if not a.is_dir():
        return out
    tr = _read(a / "trace_teed.json")
    if tr:
        spec = {s["region"]: s for s in _read(a / "split_spec.json") or []}
        out["split"] = [{"region": t["region"], "a": t["a"], "b": t["b"], "px": t.get("px"), "strength": t.get("strength"),
                         "gap_share": t.get("gap_share"), "error": t.get("error"), "length_px": t.get("length_px")} for t in tr]
        out["split_seeds"] = [{"region": r, "name": n, "px": pts} for r, s in spec.items() for n, pts in s["seeds"].items()]
    sp = _read(a / "sam_prompts.json")
    if sp:
        res = {r["name"]: r for r in (_read(a / "sam.json") or {}).get("regions", [])}
        out["sam"] = [{"name": p["name"], "pos": p.get("pos"), "neg": p.get("neg"), "ok": (res.get(p["name"]) or {}).get("ok"),
                       "iou": (res.get(p["name"]) or {}).get("iou_pred"), "area_px": (res.get(p["name"]) or {}).get("area_px")} for p in sp]
    ff = _read(a / "gen_french_flat.json")
    if ff:
        out["french_flat"] = [{"id": c["id"], "area_km2": c.get("area_km2"), "lonlat": c.get("centroid_lonlat"),
                               "px": _px_of(gr, c.get("centroid_lonlat")), "french": c.get("french_label_inside"), "words": c.get("words")} for c in ff]
    vl = _read(a / "vlm_labels.json")
    if vl:
        out["vlm_labels"] = [{"text": x.get("text"), "px": x.get("px"), "wash": x.get("wash"), "legend": x.get("legend")}
                             for x in (vl.get("answer") or {}).get("labels", []) if x.get("px")]
    for g in a.glob("*snap*.geojson"):
        fc = _read(g) or {}
        polys = []
        for f in fc.get("features") or []:
            p = f.get("properties") or {}
            if p.get("_px") and (f.get("geometry") or {}).get("type") != "Point":
                polys.append({"region": p.get("region"), "rings": [[[round(float(x), 1), round(float(y), 1)] for x, y in r] for r in p["_px"]]})
        chk = _read(a / (g.stem + "_checks.json")) or {}
        out["snap"] = {"file": g.name, "polygons": polys, "treaty": chk.get("treaty"), "overlaps": chk.get("overlaps")}
    for g in a.glob("*georef_auto_summary.json"):
        G = _read(g) or {}
        out["georef_auto"] = {k: {"rms_km": m.get("rms_km"), "loo_rms_km": m.get("leave_line_out_rms_km")} for k, m in (G.get("models") or {}).items()}
        out["georef_auto_lines"] = len(G.get("lines") or [])
    return out


def _px_of(gr, ll):
    if not gr or not ll:
        return None
    x, y, ok = gr.inverse([ll[0]], [ll[1]])
    return [round(float(x[0]), 1), round(float(y[0]), 1)] if ok[0] else None


# ---- files and the modern layer -----------------------------------------------------------------

def overlay_path(slug: str, page: int, name: str) -> Path | None:
    d = map_dir(slug, page)
    if not d or not OVERLAY.fullmatch(name or ""):
        return None
    p = d / name
    return p if p.is_file() else None


def ne_dir() -> Path | None:
    """Natural Earth 10m (coastline, lakes, rivers): FOLIO_NE_DIR, else library/cache/naturalearth."""
    for c in (os.environ.get("FOLIO_NE_DIR"), lib.home() / "cache" / "naturalearth"):
        if c and (Path(c) / "ne_10m_coastline.geojson").is_file():
            return Path(c)
    return None


def modern(slug: str, page: int) -> dict:
    """Natural Earth coastline, lakes and rivers warped onto the scan through the inverse georeference, as pixel polylines
    (cached under library/cache/<book>/viewer/)."""
    s = lib.source(slug)
    slug = s["slug"]
    d = map_dir(slug, page)
    ne = ne_dir()
    if not d or not ne:
        return {"available": False, "why": "no map on this page" if not d else "Natural Earth 10m is not on this computer (FOLIO_NE_DIR or library/cache/naturalearth)"}
    fc = _read(d / "map.geojson") or {}
    G, model = _georef(d, fc.get("properties") or {})
    if not G:
        return {"available": False, "why": "this map has no georeference"}
    gsig = (d / "georef.json").stat().st_mtime_ns
    cf = lib.cache_dir(slug) / "viewer" / f"map_p{page:04d}_ne_{model}_{gsig}.json"
    if cf.is_file():
        return json.loads(cf.read_text(encoding="utf-8"))
    gr = Georef(G, model)
    W, H = G["size"]
    fr = G.get("frame") or [0, 0, W, H]
    gx, gy = np.meshgrid(np.linspace(fr[0], fr[2], 30), np.linspace(fr[1], fr[3], 30))
    lo, la = gr.forward(gx.ravel(), gy.ravel())
    bb = (lo.min() - 1, la.min() - 1, lo.max() + 1, la.max() + 1)
    out = {"available": True, "model": model, "layers": {}}
    for name, f in (("coast", "ne_10m_coastline.geojson"), ("lakes", "ne_10m_lakes.geojson"), ("rivers", "ne_10m_rivers_lake_centerlines.geojson")):
        lines = []
        for ft in (_read(ne / f) or {}).get("features") or []:
            g = ft.get("geometry") or {}
            for part in _parts(g):
                P = np.asarray(part, float)
                if len(P) < 2 or P[:, 0].max() < bb[0] or P[:, 0].min() > bb[2] or P[:, 1].max() < bb[1] or P[:, 1].min() > bb[3]:
                    continue
                x, y, ok = gr.inverse(P[:, 0], P[:, 1])
                ok &= (x >= fr[0]) & (x <= fr[2]) & (y >= fr[1]) & (y <= fr[3])
                run = []
                for i in range(len(P)):
                    if ok[i]:
                        q = [round(float(x[i]), 1), round(float(y[i]), 1)]
                        if not run or abs(q[0] - run[-1][0]) + abs(q[1] - run[-1][1]) >= 2.5:
                            run.append(q)
                    else:
                        if len(run) > 1:
                            lines.append(run)
                        run = []
                if len(run) > 1:
                    lines.append(run)
        out["layers"][name] = lines
    cf.parent.mkdir(parents=True, exist_ok=True)
    tmp = cf.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(cf)
    return out


def _parts(g: dict):
    t, c = g.get("type"), g.get("coordinates") or []
    if t == "LineString":
        yield c
    elif t == "MultiLineString":
        yield from c
    elif t == "Polygon":
        yield from c
    elif t == "MultiPolygon":
        for poly in c:
            yield from poly
