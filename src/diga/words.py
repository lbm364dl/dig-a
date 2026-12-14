from __future__ import annotations

import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

class _LazyPyMuPDF:
    _mod = None

    def __getattr__(self, name):
        if self._mod is None:
            import pymupdf as _m
            self._mod = _m
        return getattr(self._mod, name)


pymupdf = _LazyPyMuPDF()

from . import lib

ENGINES = ("paddle", "rapid")
ALIASES = {"paddle": "paddle", "p": "paddle", "rapid": "rapid", "rapidocr": "rapid", "r": "rapid"}
LAYOUT_MODELS = {
    "diga-layout": "diga-layout",
    "v3": "PP-DocLayoutV3",
    "v2": "PP-DocLayoutV2",
    "plus-l": "PP-DocLayout_plus-L",
    "l": "PP-DocLayout-L",
}
TILE, OVERLAP, DPI = 1300, 200, 200
LOCK = Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"
PADDLE_PY = "~/.local/share/dig-a/paddle-venv/bin/python"
PADDLE_PYS = (PADDLE_PY, "~/paddle-gpu-venv/bin/python", "~/.local/share/dig-a/paddle-cpu/bin/python")
WORKER = Path(__file__).parent / "workers" / "paddle_worker.py"
ONNX_LAYOUT = {"PP-DocLayoutV3": "pp_doc_layoutv3", "PP-DocLayoutV2": "pp_doc_layoutv2"}
RAPID_MODELS = ("v4", "v5", "v6")


def parse_engines(spec) -> list[str]:
    if spec in (None, "", []):
        return list(ENGINES)
    names = spec.split(",") if isinstance(spec, str) else list(spec)
    out = []
    for n in names:
        k = ALIASES.get(n.strip().lower())
        if not k:
            raise lib.DigaError(f"engine '{n}': one of {', '.join(ENGINES)}")
        if k not in out:
            out.append(k)
    return out


def book_engines(slug: str) -> list[str] | None:
    v = lib.source(slug).get("word_ocr")
    return parse_engines(v) if v else None


def parse_pages(spec: list[str], total: int) -> list[int]:
    if len(spec) == 2 and all(re.fullmatch(r"\d+", s) for s in spec):
        a, b = int(spec[0]), int(spec[1])
        spec = [f"{a}-{b}"]
    pages: list[int] = []
    for part in ",".join(spec).split(","):
        m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not m:
            raise lib.DigaError(f"pages '{part}': expected 750, 748-750 or 1,5,9")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        pages += [p for p in range(a, b + 1) if 1 <= p <= total]
    if not pages:
        raise lib.DigaError(f"no page of those is inside 1..{total}")
    return sorted(set(pages))


def _r1(v: float) -> float:
    return round(float(v), 1)


POLY_TILT_MIN = 0.5


def _pt2(pt) -> tuple[float, float] | None:
    if isinstance(pt, (str, bytes, dict)) or not hasattr(pt, "__len__") or len(pt) != 2:
        return None
    x, y = pt[0], pt[1]
    if isinstance(x, (bool, str, bytes)) or isinstance(y, (bool, str, bytes)):
        return None
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return None
    return (fx, fy) if math.isfinite(fx) and math.isfinite(fy) else None


def _valid_poly(poly) -> bool:
    if isinstance(poly, (str, bytes, dict)) or not hasattr(poly, "__len__") or len(poly) < 3:
        return False
    xs, ys = [], []
    for pt in poly:
        xy = _pt2(pt)
        if xy is None:
            return False
        xs.append(xy[0])
        ys.append(xy[1])
    return max(xs) > min(xs) and max(ys) > min(ys)


def _quad_poly(pts, W: float, H: float, min_tilt: float = POLY_TILT_MIN) -> list[list[float]] | None:
    """Convert a 4-corner quad to permille vertices when it tilts past `min_tilt` permille from its AABB."""
    if isinstance(pts, (str, bytes, dict)) or not hasattr(pts, "__len__") or len(pts) != 4 or W <= 0 or H <= 0:
        return None
    poly: list[list[float]] = []
    for pt in pts:
        xy = _pt2(pt)
        if xy is None:
            return None
        poly.append([_r1(xy[0] / W * 1000.0), _r1(xy[1] / H * 1000.0)])
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    if x1 <= x0 or y1 <= y0:
        return None
    dev = max(min(max(abs(px - cx), abs(py - cy)) for cx in (x0, x1) for cy in (y0, y1)) for px, py in poly)
    return poly if dev > min_tilt else None


def _oriented_quad(char_boxes, line_box) -> list[list[float]] | None:
    """Tight 4-corner quad enclosing character quads along `line_box`'s top-edge direction."""
    if not char_boxes:
        return None
    if len(char_boxes) == 1 and hasattr(char_boxes[0], "__len__") and len(char_boxes[0]) == 4:
        pts1 = [_pt2(p) for p in char_boxes[0]]
        if all(p is not None for p in pts1):
            return [[p[0], p[1]] for p in pts1]
    pts = [xy for bb in char_boxes for p in bb if (xy := _pt2(p)) is not None]
    if not pts:
        return None
    dx, dy = 1.0, 0.0
    if line_box is not None and hasattr(line_box, "__len__") and len(line_box) >= 2:
        p0, p1 = _pt2(line_box[0]), _pt2(line_box[1])
        if p0 is not None and p1 is not None:
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L <= 1e-6:
        return None
    ux, uy = dx / L, dy / L
    vx, vy = -uy, ux
    ss = [px * ux + py * uy for px, py in pts]
    ts = [px * vx + py * vy for px, py in pts]
    s0, s1, t0, t1 = min(ss), max(ss), min(ts), max(ts)
    if s1 <= s0 or t1 <= t0:
        return None
    return [
        [s0 * ux + t0 * vx, s0 * uy + t0 * vy],
        [s1 * ux + t0 * vx, s1 * uy + t0 * vy],
        [s1 * ux + t1 * vx, s1 * uy + t1 * vy],
        [s0 * ux + t1 * vx, s0 * uy + t1 * vy],
    ]


def _refit_poly(poly, nb: list[float]) -> list[list[float]] | None:
    """Re-project a 4-corner tilted quad onto a refitted AABB `nb` while keeping its edge slope."""
    if not _valid_poly(poly) or len(poly) != 4:
        return None
    tl, tr, br, bl = poly
    dx_top, dx_bot = float(tr[0]) - float(tl[0]), float(br[0]) - float(bl[0])
    slopes = []
    if abs(dx_top) > 1e-6:
        slopes.append((float(tr[1]) - float(tl[1])) / dx_top)
    if abs(dx_bot) > 1e-6:
        slopes.append((float(br[1]) - float(bl[1])) / dx_bot)
    if not slopes:
        return None
    m = sum(slopes) / len(slopes)
    nx0, ny0, nx1, ny1 = [float(v) for v in nb]
    nw, nh = nx1 - nx0, ny1 - ny0
    if nw <= 0 or nh <= 0:
        return None
    drop = m * nw
    cap = 0.75 * nh
    if abs(drop) > cap:
        drop = math.copysign(cap, drop)
    if drop >= 0:
        pts = [[nx0, ny0], [nx1, ny0 + drop], [nx1, ny1], [nx0, ny1 - drop]]
    else:
        pts = [[nx0, ny0 - drop], [nx1, ny0], [nx1, ny1 + drop], [nx0, ny1]]
    return _quad_poly(pts, 1000.0, 1000.0)


def _split_poly(poly, f0: float, f1: float) -> list[list[float]] | None:
    """Slice a 4-corner quad `[tl, tr, br, bl]` horizontally to fractions `[f0, f1]` along its top and bottom edges."""
    if not _valid_poly(poly) or len(poly) != 4 or f1 <= f0:
        return None
    tl, tr, br, bl = poly
    lerp = lambda a, b, f: [_r1(a[0] + (b[0] - a[0]) * f), _r1(a[1] + (b[1] - a[1]) * f)]
    pts = [lerp(tl, tr, f0), lerp(tl, tr, f1), lerp(bl, br, f1), lerp(bl, br, f0)]
    return pts if _valid_poly(pts) else None


def words_path(slug: str, page: int) -> Path:
    return lib.cache_dir(slug) / "words" / f"p{page:04d}.json"


def layout_path(slug: str, page: int) -> Path:
    return lib.cache_dir(slug) / "layout" / f"p{page:04d}.json"


def load_words(slug: str, page: int) -> dict | None:
    return lib.read_json(words_path(slug, page))


def load_layout(slug: str, page: int) -> dict | None:
    return lib.read_json(layout_path(slug, page))


import threading


def _write_compact(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


_SAVE_LOCK = threading.Lock()


def save_engine(slug: str, page: int, engine: str, record: dict, dpi: int) -> None:
    fit_record(slug, page, record)
    with _SAVE_LOCK:
        got = load_words(slug, page) or {"dpi": dpi, "engines": {}}
        got["dpi"] = dpi
        got["engines"][engine] = record
        _write_compact(words_path(slug, page), got)


# print-fact: Paddle's word box sits right of the printed word's ink, and Rapid's starts left of it
# print-fact: both engines box a word about twice the height of its ink
FIT_DPI = 300
FIT_VERSION = 2


def fit_boxes(g, toks: list[list], only=None) -> int:
    import cv2
    import numpy as np
    Hp, Wp = g.shape
    px, py = Wp / 1000.0, Hp / 1000.0
    order = sorted(range(len(toks)) if only is None else only, key=lambda i: toks[i][1])
    bstep = 20.0
    bands: dict[int, list[int]] = {}
    for ui, u in enumerate(toks):
        for bk in range(int(u[2] // bstep), int(u[4] // bstep) + 1):
            bands.setdefault(bk, []).append(ui)
    moved = 0
    for i in order:
        t = toks[i]
        x0, y0, x1, y1 = t[1:5]
        bh = max(1.0, (y1 - y0) * py)
        pad = 0.4 * bh
        left, right = x0 * px - pad, x1 * px + pad
        seen_u: set[int] = set()
        for bk in range(int(y0 // bstep) - 1, int(y1 // bstep) + 2):
            for ui in bands.get(bk, ()):
                if ui == i or ui in seen_u:
                    continue
                seen_u.add(ui)
                u = toks[ui]
                if min(u[4], y1) - max(u[2], y0) < 0.5 * min(u[4] - u[2], y1 - y0):
                    continue
                if u[3] <= (x0 + x1) / 2 and u[3] * px > left:
                    left = min(x0 * px, u[3] * px + 1)
                if u[1] >= (x0 + x1) / 2 and u[1] * px < right:
                    right = max(x1 * px, u[1] * px - 1)
        ax0, ax1 = max(0, int(left)), min(Wp, int(right) + 1)
        ay0, ay1 = max(0, int(y0 * py - 0.3 * bh)), min(Hp, int(y1 * py + 0.3 * bh) + 1)
        roi = g[ay0:ay1, ax0:ax1]
        if roi.shape[0] < 6 or roi.shape[1] < 3 or int(roi.max()) - int(roi.min()) < 50:
            continue
        thr, _ = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = (roi <= min(thr, int(roi.max()) - 35)).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
        for k in range(1, n):
            w, h = st[k, cv2.CC_STAT_WIDTH], st[k, cv2.CC_STAT_HEIGHT]
            if (h >= 3 * w and h >= 0.85 * roi.shape[0]) or (w >= 0.9 * roi.shape[1] and w > 4 * h and w > 1.2 * bh):
                m[lab == k] = 0
        bx0, bx1 = max(0, int(x0 * px) - ax0), min(roi.shape[1], int(x1 * px) - ax0 + 1)
        cy0, cy1 = int(y0 * py) - ay0, int(y1 * py) - ay0
        if bx1 - bx0 < 2:
            continue
        n, _, st, _ = cv2.connectedComponentsWithStats(m, 8)
        comps = [(int(st[k, 0]), int(st[k, 0] + st[k, 2]), int(st[k, 1]), int(st[k, 1] + st[k, 3]), int(st[k, cv2.CC_STAT_AREA]))
                 for k in range(1, n) if st[k, cv2.CC_STAT_AREA] >= 3]
        cand = [c for c in comps if min(c[1], bx1) - max(c[0], bx0) >= 0.3 * (c[1] - c[0]) and cy0 <= (c[2] + c[3]) / 2 <= cy1]
        if not cand:
            continue
        if not cand and len(t[0].strip()) <= 3:
            near = [c for c in comps if cy0 <= (c[2] + c[3]) / 2 <= cy1 and c[3] - c[2] >= 0.25 * bh]
            cand = sorted(near, key=lambda c: max(c[0] - bx1, bx0 - c[1], 0))[:1]
        if not cand:
            continue
        mid = (cy0 + cy1) / 2
        tall = [c for c in cand if c[3] - c[2] >= 0.2 * bh] or cand
        hmed = sorted(c[3] - c[2] for c in tall)[len(tall) // 2]
        anchor = min(tall, key=lambda c: abs((c[3] - c[2]) - hmed) + 0.5 * abs((c[2] + c[3]) / 2 - mid))
        r0, r1 = anchor[2], anchor[3]
        if r1 - r0 < 0.2 * bh:
            continue
        # print-fact: a faint scan breaks some digits into a top and a bottom stroke, each about half the digit's height
        ah, word = r1 - r0, [ch for ch in t[0] if ch.isalnum()]
        broken = ah < 0.42 * bh and word and sum(ch.isdigit() for ch in word) >= 0.6 * len(word)
        for c in sorted(cand, key=lambda c: c[3] - c[2]) if broken else ():
            if 1.2 * (r1 - r0) <= c[3] - c[2] <= min(0.6 * bh, 1.9 * ah) and min(c[3], r1) - max(c[2], r0) >= 0.8 * (r1 - r0):
                r0, r1 = min(r0, c[2]), max(r1, c[3])
        within = lambda c: min(c[3], r1) - max(c[2], r0) >= 0.5 * (c[3] - c[2]) and c[3] - c[2] <= 1.35 * (r1 - r0)
        inline = lambda c: within(c) or min(c[3], r1) - max(c[2], r0) >= 0.8 * (r1 - r0)
        seed = [c for c in cand if inline(c)]
        lo, hi = min(c[0] for c in seed), max(c[1] for c in seed)
        gap, grew = 0.3 * bh, True
        while grew:
            grew = False
            for c in comps:
                if inline(c) and (c[0] < lo and c[1] >= lo - gap or c[1] > hi and c[0] <= hi + gap):
                    lo, hi, grew = min(lo, c[0]), max(hi, c[1]), True
        mem = [c for c in comps if c[0] >= lo and c[1] <= hi and within(c)] or [anchor]
        nb = [_r1((ax0 + lo) / px), _r1((ay0 + min(c[2] for c in mem)) / py), _r1((ax0 + hi) / px), _r1((ay0 + max(c[3] for c in mem)) / py)]
        # print-fact: a lone 1 is printed far narrower than the box an engine gives it
        if nb[2] - nb[0] < (0.4 if len(t[0].strip()) > 2 else 0.15) * (x1 - x0) or nb[3] - nb[1] < 0.25 * (y1 - y0):
            continue
        if nb != [_r1(v) for v in (x0, y0, x1, y1)]:
            t[1:5] = nb
            if len(t) >= 7 and _valid_poly(t[6]):
                np_ = _refit_poly(t[6], nb)
                if np_ is not None:
                    t[6] = np_
                else:
                    del t[6]
            moved += 1
    return moved


def page_gray(slug: str, page: int, dpi: int = FIT_DPI):
    import numpy as np
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def fit_record(slug: str, page: int, record: dict, g=None) -> None:
    if record.get("fit"):
        return
    try:
        import cv2  # noqa: F401
    except ImportError:
        return
    g = page_gray(slug, page) if g is None else g
    moved = fit_boxes(g, record["tokens"])
    record["fit"] = {"dpi": FIT_DPI, "moved": moved, "of": len(record["tokens"]), "v": FIT_VERSION}


def _figure(text: str) -> bool:
    w = [ch for ch in text if ch.isalnum()]
    return sum(ch.isdigit() for ch in w) >= max(2, 0.6 * len(w))


def refit_short(g, toks: list[list]) -> int:
    figs = [i for i, t in enumerate(toks) if _figure(t[0]) and t[4] > t[2]]
    if len(figs) < 10:
        return 0
    med = statistics.median(toks[i][4] - toks[i][2] for i in figs)
    short = [i for i in figs if toks[i][4] - toks[i][2] < 0.8 * med]
    grew = 0
    for i in short:
        t = toks[i]
        old, mid = list(t[1:5]), (t[2] + t[4]) / 2
        old_poly = [list(p) for p in t[6]] if len(t) >= 7 and _valid_poly(t[6]) else None
        t[2], t[4] = mid - med, mid + med
        fit_boxes(g, toks, only=[i])
        if t[4] - t[2] > old[3] - old[1] + 0.3 and t[4] - t[2] < 1.5 * med:
            grew += 1
        else:
            t[1:5] = old
            if old_poly is not None:
                if len(t) >= 7:
                    t[6] = old_poly
                else:
                    t.append(old_poly)
            elif len(t) >= 7:
                del t[6]
    return grew


def refit_page(slug: str, page: int) -> int:
    got = load_words(slug, page)
    todo = [e for e, r in (got or {"engines": {}})["engines"].items() if (r.get("fit") or {}).get("v", 1) < FIT_VERSION]
    if not todo:
        return 0
    g = page_gray(slug, page)
    for e in todo:
        r = got["engines"][e]
        if r.get("fit"):
            r["fit"].update(v=FIT_VERSION, regrown=refit_short(g, r["tokens"]))
        else:
            fit_record(slug, page, r, g)
    with _SAVE_LOCK:
        _write_compact(words_path(slug, page), got)
    return len(todo)


def regions(slug: str, page: int) -> list[dict]:
    got = load_layout(slug, page)
    return got["regions"] if got else []


def layout_lines(slug: str, page: int) -> list[dict]:
    got = load_layout(slug, page)
    return list(got.get("lines") or []) if got else []


def region_box(slug: str, page: int, n: int, pad: float = 8.0) -> list[float]:
    for r in regions(slug, page):
        if r["n"] == n:
            b = r["box"]
            return [max(0.0, b[0] - pad), max(0.0, b[1] - pad), min(1000.0, b[2] + pad), min(1000.0, b[3] + pad)]
    raise lib.DigaError(f"{slug}/p{page} has no region {n}: dig-a layout {slug} {page}" + (f" (it has {len(regions(slug, page))})" if load_layout(slug, page) else ""))


def _render(blob: Path, page: int, out: Path, dpi: int, gray: bool = False) -> None:
    with pymupdf.open(blob) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)


PADDLE_INSTALL = ("python3 -m venv ~/.local/share/dig-a/paddle-cpu && ~/.local/share/dig-a/paddle-cpu/bin/pip install paddlepaddle==3.2.2 "
                  "-i https://www.paddlepaddle.org.cn/packages/stable/cpu/ && ~/.local/share/dig-a/paddle-cpu/bin/pip install paddleocr==3.7.0")


def paddle_python() -> str | None:
    env_py = os.environ.get("DIGA_PADDLE_PYTHON")
    if env_py:
        p = os.path.expanduser(env_py)
        return p if Path(p).exists() else None
    return next((os.path.expanduser(p) for p in PADDLE_PYS if Path(os.path.expanduser(p)).exists()), None)


def _paddle_python() -> str:
    p = paddle_python()
    if not p:
        raise lib.DigaError(f"PaddleOCR is not installed here (looked for {', '.join(PADDLE_PYS)}; DIGA_PADDLE_PYTHON names another). "
                             f"For the CPU: {PADDLE_INSTALL}")
    return p


def has_gpu() -> bool:
    if os.environ.get("DIGA_GPU") in ("0", "1"):
        return os.environ["DIGA_GPU"] == "1"
    return Path("/proc/driver/nvidia/version").exists() or Path("/dev/nvidia0").exists()


def paddle_device() -> str:
    return os.environ.get("DIGA_PADDLE_DEVICE") or ("gpu" if has_gpu() else "cpu")


def _paddle_env() -> dict:
    return {**os.environ, "DIGA_PADDLE_DEVICE": paddle_device()}


class _NoDevice:
    waited_s, takes = 0.0, 0

    def take(self):
        return self

    def give(self) -> None:
        pass

    def wanted(self) -> bool:
        return False

    def waited(self) -> bool:
        return False

    __enter__ = take

    def __exit__(self, *a):
        return False


def _device_lock(say=None, note: str | None = None):
    return gpu_lock(say, note=note) if paddle_device() == "gpu" else _NoDevice()


def rapid_models(slug: str | None = None) -> str:
    v = os.environ.get("DIGA_RAPID_MODELS") or (lib.source(slug).get("rapid_models") if slug else None) or "v4"
    v = str(v).strip().lower()
    if v not in RAPID_MODELS:
        raise lib.DigaError(f"rapid_models '{v}': one of {', '.join(RAPID_MODELS)}")
    return v


def _importable(mod: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def engine_missing(engine: str, slug: str | None = None) -> str | None:
    if engine == "paddle":
        if paddle_python():
            return None
        return f"PaddleOCR is not installed here (no {' or '.join(PADDLE_PYS)}; for the CPU: {PADDLE_INSTALL})"
    if engine == "rapid":
        m = rapid_models(slug)
        if m == "v4":
            return None if _importable("rapidocr_onnxruntime") else "RapidOCR is not installed: pip install rapidocr-onnxruntime"
        return None if _importable("rapidocr") else f"RapidOCR {m} models need the rapidocr package: pip install --no-deps rapidocr==3.10.0"
    return f"unknown engine {engine}"


class gpu_lock(lib.device):
    def __init__(self, say=None, poll: float = 0.1, after: float = 2.0, every: float = 60.0, note: str | None = None, what: str | None = None,
                 run: str | None = None, window: float | None = None, quantum: float | None = None):
        lock_path = os.environ.get("DIGA_GPU_LOCK") or LOCK
        super().__init__(lock_path, what or "the GPU lock (one local model on the GPU at a time; runs take turns)",
                         say, poll, after, every, run=run, note=note, unknown="another model", window=window, quantum=quantum)


class Worker:
    IDLE, IDLE_MAX = 0.5, 60.0
    LAST_LINES = 8

    def __init__(self, argv: list, env: dict | None = None, say=None, note: str | None = None, device=None):
        import threading
        self.argv, self.env, self.say = [str(a) for a in argv], env or dict(os.environ), say
        self.dev = device if device is not None else _device_lock(say, note)
        self.shared = not isinstance(self.dev, _NoDevice)
        self.proc, self.loaded, self.busy, self.last, self.gen = None, False, 0, 0.0, 0
        self.starts, self.start_sec, self.gave = 0, 0.0, 0
        self.err, self.died = None, ""
        self._lock = threading.RLock()

    def prepare(self) -> None:
        import tempfile
        with self._lock:
            if self.proc is None:
                self.err = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
                self.proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True,
                                             bufsize=1, env={**self.env, "DIGA_WORKER_WAIT": "1"})

    @staticmethod
    def death_log() -> Path:
        return Path(os.environ.get("DIGA_WORKER_LOGS") or Path.home() / ".cache" / "dig-a" / "worker-deaths")

    def _last_words(self, p) -> str:
        try:
            rc = p.wait(timeout=10)
        except Exception:       # noqa: BLE001
            p.kill()
            rc = p.wait(timeout=10)
        text = ""
        if self.err is not None:
            try:
                self.err.flush()
                self.err.seek(0)
                text = self.err.read()
            except (OSError, ValueError):
                pass
        lines = [re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in text.splitlines()]
        lines = [l for l in lines if l]
        kept = ""
        if text:
            try:
                d = self.death_log()
                d.mkdir(parents=True, exist_ok=True)
                f = d / f"{time.strftime('%Y%m%dT%H%M%S')}-pid{p.pid}-{Path(self.argv[1]).stem if len(self.argv) > 1 else 'worker'}.log"
                f.write_text(" ".join(self.argv) + f"\nexit {rc}\n\n" + text, encoding="utf-8")
                kept = f"; all of it in {f}"
            except OSError:
                pass
        last = " | ".join(lines[-self.LAST_LINES:])[-900:]
        return f"exit {rc}" + (f", its last words: {last}" if last else ", nothing on its error output") + kept

    def _start(self) -> None:
        import threading
        self.prepare()
        self.dev.take()
        t = time.time()
        try:
            line = self.proc.stdout.readline()
            if '"imported"' in line:
                self.proc.stdin.write('{"load": true}\n')
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
            if '"ready"' not in line:
                raise OSError("no ready line")
        except OSError:
            p, self.proc = self.proc, None
            if p is not None:
                try:
                    p.stdin.close()
                except OSError:
                    pass
                self.died = self._last_words(p)
            self._stop()
            raise lib.DigaError(f"the worker did not start ({self.died}; run it by hand: " + " ".join(self.argv) + ")") from None
        self.loaded, self.last, self.gen = True, time.time(), self.gen + 1
        self.starts, self.start_sec = self.starts + 1, self.start_sec + time.time() - t
        if self.shared:
            threading.Thread(target=self._watch, args=(self.gen,), daemon=True).start()

    def _stop(self) -> None:
        p, self.proc, self.loaded, self.busy = self.proc, None, False, 0
        if p is not None:
            try:
                p.stdin.close()
                p.wait(timeout=30)
            except Exception:       # noqa: BLE001
                p.kill()
                try:
                    p.wait(timeout=10)
                except Exception:   # noqa: BLE001
                    pass
        if self.err is not None and self.proc is None:
            self.err.close()
            self.err = None
        self.dev.give()

    def _watch(self, gen: int) -> None:
        while True:
            time.sleep(0.2)
            with self._lock:
                if not self.loaded or self.gen != gen:
                    return
                idle = time.time() - self.last
                if self.busy or idle < self.IDLE:
                    continue
                if idle >= self.IDLE_MAX or self.dev.waited():
                    self._stop()
                    return

    def send(self, line: str) -> None:
        with self._lock:
            if self.loaded and not self.busy and self.dev.wanted():
                self.gave += 1
                self._stop()
            if not self.loaded:
                self._start()
            try:
                self.proc.stdin.write(line + "\n")
                self.proc.stdin.flush()
            except OSError as e:
                p, self.proc = self.proc, None
                self.died = self._last_words(p)
                self._stop()
                raise lib.DigaError(f"the worker died ({e}; {self.died})") from None
            self.busy += 1

    def recv(self) -> str:
        p = self.proc
        reply = p.stdout.readline() if p is not None else ""
        with self._lock:
            self.busy, self.last = max(0, self.busy - 1), time.time()
            if not reply:
                if p is not None and self.proc is p:
                    self.died = self._last_words(p)
                self._stop()
        return reply

    def ask(self, line: str) -> str:
        self.send(line)
        return self.recv()

    def close(self) -> None:
        with self._lock:
            self._stop()


def _paddle_batch(slug: str, pages: list[int], mode: str, args: list[str], dpi: int, on_result, say=None, gray: bool = False) -> None:
    import tempfile
    blob = lib.blob(slug)
    base = lib.cache_dir(slug) / "tmp_paddle"
    base.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=base))
    w = Worker([_paddle_python(), WORKER, mode, *args], _paddle_env(), say, note=f"PaddleOCR {mode}, {len(pages)} pages of {slug}")
    files = lambda p: (tmp / f"p{p:04d}.png", tmp / f"p{p:04d}.json")
    job = lambda p: json.dumps({"png": str(files(p)[0]), "out": str(files(p)[1])})
    try:
        if pages:
            w.prepare()
            _render(blob, pages[0], files(pages[0])[0], dpi, gray)
            w.send(job(pages[0]))
        for i, p in enumerate(pages):
            nxt = pages[i + 1] if i + 1 < len(pages) else None
            if nxt is not None:
                _render(blob, nxt, files(nxt)[0], dpi, gray)
            reply = w.recv()
            png, out = files(p)
            png.unlink(missing_ok=True)
            if not reply:
                raise lib.DigaError(f"the PaddleOCR worker died at pdf {p} ({w.died or 'no reply'})")
            failed = None
            if nxt is not None:
                try:
                    w.send(job(nxt))
                except lib.DigaError as e:
                    failed = e
            try:
                said = json.loads(reply)
            except ValueError:
                said = {}
            res = lib.read_json(out) or {"error": said.get("error") or "no output"}
            out.unlink(missing_ok=True)
            on_result(p, res)
            if failed:
                raise failed
    finally:
        w.close()
        shutil.rmtree(tmp, ignore_errors=True)
    if say and w.gave:
        say(f"  the GPU was given up {w.gave} time{'s' if w.gave != 1 else ''} between pages to another run that was owed it: "
            f"{w.dev.waited_s:.0f} s of waiting for it in all, {w.starts} model starts ({w.start_sec:.0f} s)")


def run_paddle_words(slug: str, pages: list[int], dpi: int = DPI, say=None) -> dict[int, int]:
    got = {}

    def keep(p, res):
        if "error" in res:
            if say:
                say(f"  pdf {p}: paddle failed: {res['error']}")
            return
        toks = []
        for t in res["tokens"]:
            row = [t[0], _r1(t[1]), _r1(t[2]), _r1(t[3]), _r1(t[4]), round(t[5], 2)]
            poly = _quad_poly(t[6], 1000.0, 1000.0) if len(t) >= 7 and t[6] else None
            if poly is not None:
                row.append(poly)
            toks.append(row)
        save_engine(slug, p, "paddle", {"model": f"PP-OCRv5 {res.get('size', 'server')} det+rec", "device": res.get("device", "gpu"), "tiling": f"{res.get('tiles', 1)} tiles of {TILE}px, overlap {OVERLAP}px",
                                         "sec": res["sec"], "at": lib.now(), "skew": round(res.get("skew", 0.0), 4), "tokens": toks}, dpi)
        got[p] = len(toks)
        if say:
            say(f"  pdf {p}: paddle {len(toks)} words, {res['sec']} s")
    # print-fact: Paddle reads fewer of a scan's words from an RGB render than from a grey one
    _paddle_batch(slug, pages, "words", [str(TILE), str(OVERLAP)], dpi, keep, say, gray=True)
    return got


_RAPID = None


RAPID_NAMES = {"v4": "RapidOCR (PP-OCR onnx), word boxes from character boxes",
               "v5": "RapidOCR 3 (PP-OCRv5 mobile det, server rec, onnx), word boxes",
               "v6": "RapidOCR 3 (PP-OCRv6 small det+rec, onnx), word boxes"}
_RAPID_MODELS = None


import queue

_RAPID_POOLS: dict[str, queue.SimpleQueue] = {}
_RAPID_POOL_LOCK = threading.Lock()
_RAPID_LOG_QUIET = False


def _rapid_one(args):
    path, page, dpi, models = args if len(args) == 4 else (*args, None)
    import numpy as np
    with lib.slots("rapid-ocr", int(os.environ.get("DIGA_RAPID_SLOTS") or 6)):
        with pymupdf.open(path) as doc:
            pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        t = time.time()
        toks, slopes = _rapid_tokens(img, models=models)
        sec = round(time.time() - t, 2)
        fit_info = None
        if dpi == FIT_DPI:
            try:
                import cv2  # noqa: F401
                moved = fit_boxes(img, toks)
                fit_info = {"dpi": FIT_DPI, "moved": moved, "of": len(toks), "v": FIT_VERSION}
            except ImportError:
                pass
    slopes.sort()
    rec = {"model": RAPID_NAMES[models or "v4"], "device": "cpu", "tiling": "whole page", **({"models": models} if models and models != "v4" else {}),
           "sec": sec, "at": lib.now(), "skew": round(slopes[len(slopes) // 2], 4) if slopes else 0.0, "tokens": toks}
    if fit_info is not None:
        rec["fit"] = fit_info
    return page, rec


def _rapid3(models: str):
    from rapidocr import ModelType, OCRVersion, RapidOCR
    if models == "v6":
        det = rec = (OCRVersion.PPOCRV6, ModelType.SMALL)
    else:
        det, rec = (OCRVersion.PPOCRV5, ModelType.MOBILE), (OCRVersion.PPOCRV5, ModelType.SERVER)
    # print-fact: RapidOCR's angle classifier turns some bold display lines upside down
    return RapidOCR(params={"Global.use_cls": False, "Global.log_level": "critical",
                            "Det.ocr_version": det[0], "Det.model_type": det[1], "Rec.ocr_version": rec[0], "Rec.model_type": rec[1],
                            "EngineConfig.onnxruntime.intra_op_num_threads": 4, "EngineConfig.onnxruntime.inter_op_num_threads": 1})


def _rapid3_tokens(eng, img):
    import cv2
    H, W = img.shape[:2]
    r = eng(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR) if img.ndim == 2 else img, return_word_box=True)
    toks, slopes = [], []
    boxes, txts, scores = r.boxes if r.boxes is not None else [], r.txts or (), r.scores or ()
    wres = r.word_results or [()] * len(txts)
    for box, text, conf, wr in zip(boxes, txts, scores, wres):
        box = [[float(v) for v in p] for p in box]
        if box[1][0] - box[0][0] > 0.12 * W:
            slopes.append(((box[1][1] - box[0][1]) / H) / ((box[1][0] - box[0][0]) / W))
        words_ = [w for w in (wr or ()) if w and str(w[0]).strip()]
        if not words_:
            words_ = [(text, conf, box)]
        for w in words_:
            xs, ys = [float(p[0]) for p in w[2]], [float(p[1]) for p in w[2]]
            row = [str(w[0]), _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000),
                   round(float(w[1] if w[1] is not None else conf), 2)]
            poly = _quad_poly(w[2], W, H)
            if poly is not None:
                row.append(poly)
            toks.append(row)
    return toks, slopes


def _borrow_rapid(models: str):
    global _RAPID_LOG_QUIET
    with _RAPID_POOL_LOCK:
        q = _RAPID_POOLS.setdefault(models, queue.SimpleQueue())
        if not _RAPID_LOG_QUIET:
            import logging
            logging.disable(logging.WARNING)
            _RAPID_LOG_QUIET = True
    try:
        return q.get_nowait()
    except queue.Empty:
        if models == "v4":
            from rapidocr_onnxruntime import RapidOCR
            return RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1)
        return _rapid3(models)


def _return_rapid(models: str, eng) -> None:
    with _RAPID_POOL_LOCK:
        q = _RAPID_POOLS.setdefault(models, queue.SimpleQueue())
    q.put(eng)


def _rapid_tokens(img, models: str | None = None):
    models = models or _RAPID_MODELS or rapid_models()
    eng = _borrow_rapid(models)
    try:
        if models != "v4":
            return _rapid3_tokens(eng, img)
        H, W = img.shape[:2]
        res, _ = eng(img, return_word_box=True)
    finally:
        _return_rapid(models, eng)
    toks, slopes = [], []
    for line in res or []:
        box, text, conf = line[0], line[1], float(line[2])
        cb = line[3] if len(line) > 3 else None
        if box[1][0] - box[0][0] > 0.12 * W:
            slopes.append(((box[1][1] - box[0][1]) / H) / ((box[1][0] - box[0][0]) / W))
        if not cb:
            continue
        chars = line[4] if len(line) > 4 else list(text)
        if len(chars) == len(cb):
            cur, curt = [], ""
            for ch, b in list(zip(chars, cb)) + [(" ", None)]:
                if ch == " ":
                    if curt:
                        xs, ys = [p[0] for bb in cur for p in bb], [p[1] for bb in cur for p in bb]
                        row = [curt, _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000), round(conf, 2)]
                        quad = _oriented_quad(cur, box)
                        poly = _quad_poly(quad, W, H) if quad is not None else None
                        if poly is not None:
                            row.append(poly)
                        toks.append(row)
                    cur, curt = [], ""
                else:
                    cur.append(b)
                    curt += ch
        else:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            row = [text, _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000), round(conf, 2)]
            poly = _quad_poly(box, W, H)
            if poly is not None:
                row.append(poly)
            toks.append(row)
    return toks, slopes


def run_rapid_words(slug: str, pages: list[int], dpi: int = DPI, workers: int = 4, say=None) -> dict[int, int]:
    why = engine_missing("rapid", slug)
    if why:
        raise lib.DigaError(why)
    from concurrent.futures import ThreadPoolExecutor
    path, got, models = str(lib.blob(slug)), {}, rapid_models(slug)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(pages)))) as pool:
        for p, rec in pool.map(_rapid_one, [(path, p, dpi, models) for p in pages]):
            save_engine(slug, p, "rapid", rec, dpi)
            got[p] = len(rec["tokens"])
            if say:
                say(f"  pdf {p}: rapid {len(rec['tokens'])} words, {rec['sec']} s")
    return got


LOOK_DPI = 500


def crop_key(im) -> str:
    import hashlib
    return hashlib.sha1(repr((im.shape, str(im.dtype))).encode() + im.tobytes()).hexdigest()[:24]


_ENGINE_KEYS: dict = {}


def engine_key(engine: str) -> str:
    models = (_RAPID_MODELS or rapid_models()) if engine == "rapid" else None
    k = (engine, models)
    if k not in _ENGINE_KEYS:
        import hashlib
        import importlib.metadata as md
        parts = [engine, str(models), hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:12]]
        if engine == "paddle":
            parts += [hashlib.sha1(WORKER.read_bytes()).hexdigest()[:12] if WORKER.exists() else "", paddle_device()]
        else:
            for pkg in ("rapidocr_onnxruntime", "rapidocr", "onnxruntime"):
                try:
                    parts.append(f"{pkg}={md.version(pkg)}")
                except md.PackageNotFoundError:
                    pass
        _ENGINE_KEYS[k] = ":" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]
    return _ENGINE_KEYS[k]


class CropReader:
    worker = None

    def __init__(self, slug: str, page: int, dpi: int = LOOK_DPI, say=None):
        self.slug, self.page, self.dpi, self.say = slug, page, dpi, say
        self.g, self.worker, self.failed, self.sec, self.crops = None, None, {}, 0.0, 0
        self.engine_sec: dict[str, float] = {}
        self.memo, self.fresh, self.hits = None, {}, 0
        global _RAPID_MODELS
        try:
            _RAPID_MODELS = rapid_models(slug)
        except Exception:       # noqa: BLE001
            pass

    def gray(self):
        if self.g is None:
            self.g = page_gray(self.slug, self.page, self.dpi)
        return self.g

    memo, fresh, hits = None, None, 0

    def _path(self) -> Path | None:
        if os.environ.get("DIGA_CROP_CACHE") == "0":
            return None
        try:
            return lib.cache_dir(self.slug) / "crops" / f"p{self.page:04d}.json"
        except Exception:       # noqa: BLE001
            return None

    def _cached(self, key: str):
        if self.memo is None:
            p = self._path()
            try:
                self.memo = (lib.read_json(p) or {}) if p and p.exists() else {}
            except (OSError, ValueError):
                self.memo = {}
        if self.fresh is None:
            self.fresh = {}
        got = self.fresh.get(key)
        if got is None:
            got = self.memo.get(key)
            self.hits += got is not None
        return got

    def _keep_fresh(self):
        p = self._path()
        if not self.fresh or p is None:
            return
        try:
            now = (lib.read_json(p) or {}) if p.exists() else {}
            now.update(self.fresh)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(now, separators=(",", ":")))
            tmp.replace(p)
            self.memo = now
            self.fresh = {}
        except (OSError, ValueError):
            pass

    def _paddle(self, imgs) -> list[list] | None:
        import base64
        import cv2
        if "paddle" in self.failed:
            return None
        try:
            if self.worker is None:
                self.worker = Worker([_paddle_python(), WORKER, "crops"], _paddle_env(), self.say,
                                     note=f"PaddleOCR close-ups of {self.slug}/p{self.page}")
            self.worker.prepare()
            job = [base64.b64encode(cv2.imencode(".png", im)[1].tobytes()).decode() for im in imgs]
            reply = json.loads(self.worker.ask(json.dumps({"crops": job})) or "{}")
            if "crops" not in reply:
                raise lib.DigaError(reply.get("error") or f"no reply ({self.worker.died or 'the worker gave none'})")
            return reply["crops"]
        except (lib.DigaError, OSError, ValueError) as e:
            self.failed["paddle"] = str(e)[:200]
            self.close()
            return None

    def read(self, boxes: list[list[float]], white: float = 0.0, rotate: int = 0) -> list[dict]:
        import cv2
        if not boxes:
            return []
        t0 = time.time()
        g = self.gray()
        Hp, Wp = g.shape
        cl = lambda v, hi: min(hi, max(0, v))
        px = [(cl(int(b[0] / 1000 * Wp), Wp), cl(int(b[1] / 1000 * Hp), Hp), cl(int(b[2] / 1000 * Wp) + 1, Wp), cl(int(b[3] / 1000 * Hp) + 1, Hp))
              for b in boxes]
        imgs, mar = [], []
        for x0, y0, x1, y1 in px:
            im = g[y0:y1, x0:x1]
            m = max(0, int(white * (y1 - y0))) if im.size else 0
            im = cv2.copyMakeBorder(im, m, m, m, m, cv2.BORDER_CONSTANT, value=255) if m else im
            if rotate and im.size:
                im = cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE if rotate == 90 else cv2.ROTATE_90_COUNTERCLOCKWISE)
            imgs.append(im)
            mar.append(m)
        out = [{} for _ in boxes]

        def keep(i, en, raw):
            x0, y0, x1, y1 = px[i]
            x0, y0 = x0 - mar[i], y0 - mar[i]
            rb = [[_r1(v / Wp * 1000) for v in t[1:5]] for t in raw if str(t[0]).strip()]
            if rotate:
                h, w = imgs[i].shape[:2]
                if rotate == 90:
                    raw = [[t[0], t[2], w - t[3], t[4], w - t[1], t[5]] for t in raw]
                else:
                    raw = [[t[0], h - t[4], t[1], h - t[2], t[3], t[5]] for t in raw]
            pm = [[t[0], _r1((x0 + t[1]) / Wp * 1000), _r1((y0 + t[2]) / Hp * 1000), _r1((x0 + t[3]) / Wp * 1000), _r1((y0 + t[4]) / Hp * 1000),
                   round(float(t[5]), 2)] for t in raw if str(t[0]).strip()]
            try:
                fit_boxes(g, pm)
            except Exception:       # noqa: BLE001
                pass
            out[i][en] = [{"text": t[0], "box": t[1:5], "conf": t[5], "engines": [en], "fit": True} | ({"rbox": r} if rotate else {})
                          for t, r in zip(pm, rb)]
        ck = [crop_key(im) if im.size else None for im in imgs]
        pk, rk = engine_key("paddle"), engine_key("rapid")
        need_p = [i for i, im in enumerate(imgs) if im.size and self._cached(ck[i] + pk) is None]
        need_r = [i for i, im in enumerate(imgs) if im.shape[0] >= 8 and im.shape[1] >= 8 and self._cached(ck[i] + rk) is None]

        def _do_paddle():
            tp = time.time()
            res = self._paddle([imgs[i] for i in need_p]) if need_p else []
            return res, time.time() - tp

        def _do_rapid():
            tr = time.time()
            got_r: dict[int, list] = {}
            err_r = None
            try:
                def _one(i):
                    im = imgs[i]
                    toks, _ = _rapid_tokens(im)
                    h, w = im.shape
                    return i, [[t[0], t[1] * w / 1000, t[2] * h / 1000, t[3] * w / 1000, t[4] * h / 1000, t[5]] for t in toks]
                if len(need_r) >= 4:
                    import concurrent.futures as _cf
                    # Warm up the singleton engine once before fanning out across threads
                    i0, r0 = _one(need_r[0])
                    got_r[i0] = r0
                    with _cf.ThreadPoolExecutor(max_workers=min(6, len(need_r) - 1)) as rex:
                        for i, r in rex.map(_one, need_r[1:]):
                            got_r[i] = r
                else:
                    for i in need_r:
                        _, got_r[i] = _one(i)
            except ImportError as e:
                err_r = str(e)
            return got_r, err_r, time.time() - tr

        if need_p and need_r:
            import concurrent.futures as _cf
            with _cf.ThreadPoolExecutor(max_workers=2) as ex:
                fp, fr = ex.submit(_do_paddle), ex.submit(_do_rapid)
                got, dt_p = fp.result()
                got_r, err_r, dt_r = fr.result()
        else:
            got, dt_p = _do_paddle()
            got_r, err_r, dt_r = _do_rapid()

        self.engine_sec["paddle"] = self.engine_sec.get("paddle", 0.0) + dt_p
        self.engine_sec["rapid"] = self.engine_sec.get("rapid", 0.0) + dt_r
        if got is not None:
            for i, raw in zip(need_p, got):
                self.fresh[ck[i] + pk] = raw
            for i, im in enumerate(imgs):
                keep(i, "paddle", self._cached(ck[i] + pk) if im.size else [])
        if err_r is not None:
            self.failed["rapid"] = err_r
        else:
            for i, raw in got_r.items():
                self.fresh[ck[i] + rk] = raw
            for i, im in enumerate(imgs):
                if im.shape[0] < 8 or im.shape[1] < 8:
                    keep(i, "rapid", [])
                else:
                    keep(i, "rapid", self._cached(ck[i] + rk) or [])
        self._keep_fresh()
        self.sec += time.time() - t0
        self.crops += len(boxes)
        return out

    def read_images(self, imgs) -> list[dict]:
        t0 = time.time()
        out = [{} for _ in imgs]
        ck = [crop_key(im) for im in imgs]
        pk, rk = engine_key("paddle"), engine_key("rapid")
        need = [i for i in range(len(imgs)) if self._cached(ck[i] + pk) is None]
        got = self._paddle([imgs[i] for i in need]) if need else []
        if got is not None:
            for i, raw in zip(need, got):
                self.fresh[ck[i] + pk] = raw
            for o, k in zip(out, ck):
                raw = self._cached(k + pk)
                o["paddle"] = " ".join(str(t[0]) for t in sorted(raw, key=lambda t: t[1]) if str(t[0]).strip())
        try:
            for o, im, k in zip(out, imgs, ck):
                toks = self._cached(k + rk)
                if toks is None:
                    toks = self.fresh[k + rk] = _rapid_tokens(im)[0]
                o["rapid"] = " ".join(str(t[0]) for t in sorted(toks, key=lambda t: t[1]) if str(t[0]).strip())
        except ImportError as e:
            self.failed["rapid"] = str(e)
        self._keep_fresh()
        self.sec += time.time() - t0
        self.crops += len(imgs)
        return out

    def close(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _layout_backend_env() -> str:
    return (os.environ.get("DIGA_LAYOUT_BACKEND") or "").strip().lower()


def _diga_layout_available() -> bool:
    try:
        from .models import diga_bridge
        return bool(diga_bridge.layout_available())
    except Exception:          # noqa: BLE001
        return False


def default_layout_model() -> str:
    """Default layout model: diga-layout when weights are installed and not forced to paddle/onnx, else PP-DocLayoutV3."""
    want = _layout_backend_env()
    if want == "diga-layout":
        return "diga-layout"
    if want in ("paddle", "onnx"):
        return "PP-DocLayoutV3"
    return "diga-layout" if _diga_layout_available() else "PP-DocLayoutV3"


def resolve_layout_model(model: str | None = None) -> str:
    if model is None or not str(model).strip() or str(model).strip().lower() == "auto":
        return default_layout_model()
    raw = str(model).strip()
    low = raw.lower()
    if low in ("diga-layout", "diga"):
        return "diga-layout"
    return LAYOUT_MODELS.get(low, raw)


def layout_backend(name: str) -> tuple[str | None, str]:
    want = _layout_backend_env()
    diga_ok = _diga_layout_available()
    if want == "diga-layout":
        return (
            ("diga-layout", "DigaLayoutNet (asked for)")
            if diga_ok
            else (None, "DigaLayoutNet weights are not installed (expected diga_layout/best.pt or DIGA_LAYOUT_WEIGHTS)")
        )
    if name == "diga-layout":
        return (
            ("diga-layout", "DigaLayoutNet local")
            if diga_ok
            else (None, "DigaLayoutNet weights are not installed (expected diga_layout/best.pt or DIGA_LAYOUT_WEIGHTS)")
        )
    py, onnx = paddle_python(), name in ONNX_LAYOUT and _importable("rapid_layout")
    if want == "onnx":
        return ("onnx", "asked for") if onnx else (None, f"{name} as ONNX needs rapid-layout (pip install rapid-layout==1.2.1)"
                                                    + ("" if name in ONNX_LAYOUT else f"; it has no {name}"))
    if want == "paddle":
        return ("paddle", "asked for") if py else (None, f"PaddleOCR is not installed here (for the CPU: {PADDLE_INSTALL})")
    if py and paddle_device() == "gpu":
        return "paddle", "on the GPU"
    if onnx:
        return "onnx", "ONNX on the CPU (rapid-layout)"
    if py:
        return "paddle", "Paddle on the CPU"
    return None, (f"no layout model runs here: pip install rapid-layout==1.2.1 (PP-DocLayoutV3/V2 as ONNX on the CPU)"
                  + ("" if name in ONNX_LAYOUT else f"; {name} needs PaddleOCR (for the CPU: {PADDLE_INSTALL})"))


def _diga_layout(slug: str, pages: list[int], dpi: int, keep, say=None) -> None:
    from .models import diga_bridge
    for p in pages:
        try:
            res = diga_bridge.detect_layout(slug, p, dpi=dpi)
        except Exception as e:  # noqa: BLE001
            res = {"error": f"{type(e).__name__}: {e}"}
        keep(p, res)


def _format_layout_region(r: dict, idx: int) -> dict:
    item: dict = {
        "n": idx,
        "label": r["label"],
        "score": r["score"],
        "box": r["box"],
    }
    if _valid_poly(r.get("poly")):
        item["poly"] = [[_r1(pt[0]), _r1(pt[1])] for pt in r["poly"]]
    return item


def _format_layout_lines(lines: list[dict]) -> list[dict]:
    out: list[dict] = []
    for ln in lines:
        box = ln.get("box")
        if not box or len(box) != 4:
            continue
        item: dict = {
            "box": [_r1(v) for v in box],
            "score": round(float(ln.get("score", 0.0)), 4),
        }
        if _valid_poly(ln.get("poly")):
            item["poly"] = [[_r1(pt[0]), _r1(pt[1])] for pt in ln["poly"]]
        out.append(item)
    return out


def save_layout_result(
    slug: str,
    page: int,
    res: dict,
    *,
    model: str,
    dpi: int = 150,
    device: str | None = None,
    runtime: str | None = None,
) -> list[dict]:
    """Sort detected regions in reading order, preserve polygons and text lines, and write layout/pNNNN.json."""
    regs = sorted(res.get("regions") or [], key=lambda r: (round(r["box"][1] / 20), r["box"][0]))
    formatted_regs = [_format_layout_region(r, i) for i, r in enumerate(regs, 1)]
    record: dict = {
        "model": model,
        "dpi": dpi,
        "sec": res.get("sec", 0.0),
        "at": lib.now(),
        "device": device if device is not None else ("gpu" if has_gpu() else "cpu"),
        "runtime": runtime or model,
        "regions": formatted_regs,
    }
    if "lines" in res and res["lines"] is not None:
        record["lines"] = _format_layout_lines(res["lines"])
    _write_compact(layout_path(slug, page), record)
    return formatted_regs


def _onnx_layout(slug: str, pages: list[int], name: str, dpi: int, keep, say=None) -> None:
    import logging

    import numpy as np
    from rapid_layout import RapidLayout
    t = time.time()
    was = logging.root.manager.disable
    logging.disable(logging.INFO)
    try:
        m = RapidLayout(model_type=ONNX_LAYOUT[name], conf_thresh=0.5)
    finally:
        logging.disable(was)
    if say:
        say(f"  {name} (ONNX) loaded in {time.time() - t:.1f} s")
    with pymupdf.open(lib.blob(slug)) as doc:
        for p in pages:
            t = time.time()
            try:
                pix = doc[p - 1].get_pixmap(dpi=dpi)
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, 2::-1].copy()
                r = m(img)
                H, W = img.shape[:2]
                regs = [{"label": str(c), "score": round(float(sc), 3),
                         "box": [_r1(1000 * float(b[0]) / W), _r1(1000 * float(b[1]) / H), _r1(1000 * float(b[2]) / W), _r1(1000 * float(b[3]) / H)]}
                        for b, c, sc in zip(r.boxes if r.boxes is not None else [], r.class_names or [], r.scores if r.scores is not None else [])]
                res = {"regions": regs, "sec": round(time.time() - t, 2)}
            except Exception as e:  # noqa: BLE001
                res = {"error": f"{type(e).__name__}: {e}"}
            keep(p, res)


def run_layout(slug: str, pages: list[int], model: str | None = None, dpi: int = 150, say=None) -> dict[int, int]:
    name = resolve_layout_model(model)
    got = {}
    backend, how = layout_backend(name)
    if backend is None:
        if say:
            say(f"layout {name}: skipped, {how}")
        return got
    if backend == "diga-layout":
        name = "diga-layout"
        device = "gpu" if has_gpu() else "cpu"
        runtime = "diga-layout"
    elif backend == "onnx":
        device = "cpu"
        runtime = "onnxruntime (rapid-layout)"
    else:
        device = paddle_device()
        runtime = "paddle"

    def keep(p, res):
        if "error" in res:
            if say:
                say(f"  pdf {p}: layout failed: {res['error']}")
            return
        regs = save_layout_result(slug, p, res, model=name, dpi=dpi, device=device, runtime=runtime)
        got[p] = len(regs)
        if say:
            say(f"  pdf {p}: {len(regs)} regions ({', '.join(sorted({r['label'] for r in regs}))}), {res.get('sec', 0.0)} s")
    if backend == "diga-layout":
        _diga_layout(slug, pages, dpi, keep, say)
    elif backend == "onnx":
        _onnx_layout(slug, pages, name, dpi, keep, say)
    else:
        _paddle_batch(slug, pages, "layout", [name], dpi, keep, say)
    return got


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def _split(tokens: list[dict]) -> list[dict]:
    out = []
    for t in tokens:
        parts = t["text"].split()
        if len(parts) <= 1:
            item = dict(t, text=t["text"].strip())
            if t.get("poly"):
                item["poly"] = [list(p) for p in t["poly"]]
            out.append(item)
            continue
        x0, y0, x1, y1 = t["box"]
        poly = t.get("poly") if _valid_poly(t.get("poly")) and len(t["poly"]) == 4 else None
        n, pos = sum(len(p) for p in parts) + len(parts) - 1, 0
        for p in parts:
            f0, f1 = pos / n, (pos + len(p)) / n
            pos += len(p) + 1
            sp = _split_poly(poly, f0, f1) if poly is not None else None
            if sp is not None:
                sxs, sys_ = [q[0] for q in sp], [q[1] for q in sp]
                sp_keep = _quad_poly(sp, 1000.0, 1000.0)
                item = {k: v for k, v in t.items() if k != "poly"}
                item.update(text=p, box=[min(sxs), min(sys_), max(sxs), max(sys_)], est=True)
                if sp_keep is not None:
                    item["poly"] = sp_keep
                out.append(item)
            else:
                a, b = x0 + (x1 - x0) * f0, x0 + (x1 - x0) * f1
                item = {k: v for k, v in t.items() if k != "poly"}
                item.update(text=p, box=[a, y0, b, y1], est=True)
                out.append(item)
    return out


def tokens(slug: str, page: int, engines: list[str] | None = None) -> list[dict] | None:
    f = words_path(slug, page)
    try:
        st = f.stat()
        key = (str(f), st.st_mtime_ns, st.st_size, tuple(engines or ()))
    except OSError:
        return None
    hit = _TOKENS.get(key)
    if hit is None:
        hit = _tokens(slug, page, engines)
        if len(_TOKENS) >= 24:
            try:
                _TOKENS.pop(next(iter(_TOKENS)), None)
            except (RuntimeError, StopIteration):
                pass
        _TOKENS[key] = hit
    return None if hit is None else [
        dict(t, box=list(t["box"]), engines=list(t["engines"]),
             **({"poly": [list(p) for p in t["poly"]]} if t.get("poly") else {}))
        for t in hit
    ]


_TOKENS: dict = {}


def _tokens(slug: str, page: int, engines: list[str] | None = None) -> list[dict] | None:
    got = load_words(slug, page)
    if not got:
        return None
    engines = [e for e in (engines or list(ENGINES)) if e in got["engines"]]
    if not engines:
        return None
    out: list[dict] = []
    by_text: dict[str, list[int]] = {}
    by_digits: dict[str, list[int]] = {}
    for en in engines:
        fit = bool((got["engines"][en].get("fit") or {}).get("dpi"))
        raw_dicts = [
            {"text": r[0], "box": r[1:5], "conf": r[5], "fit": fit,
             **({"poly": [list(p) for p in r[6]]} if len(r) >= 7 and _valid_poly(r[6]) else {})}
            for r in got["engines"][en]["tokens"]
        ]
        for t in _split(raw_dicts):
            dg = _digits(t["text"])
            same = by_text.get(t["text"], ())
            if dg and dg in by_digits:
                same = sorted(set(same).union(by_digits[dg]))
            for i in same:
                u = out[i]
                if _iou(t["box"], u["box"]) > 0.4:
                    u["engines"] = sorted(set(u["engines"]) | {en})
                    if not u.get("poly") and t.get("poly"):
                        u["poly"] = [list(p) for p in t["poly"]]
                    break
            else:
                by_text.setdefault(t["text"], []).append(len(out))
                if dg:
                    by_digits.setdefault(dg, []).append(len(out))
                out.append(dict(t, engines=[en]))
    return out


def fitted(toks: list[dict]) -> bool:
    return bool(toks) and all(t.get("fit") for t in toks[:50])


def skew(slug: str, page: int) -> float:
    got = load_words(slug, page)
    if not got:
        return 0.0
    v = sorted(e.get("skew", 0.0) for e in got["engines"].values())
    return v[len(v) // 2]


def summary(slug: str, page: int) -> str:
    got = load_words(slug, page)
    if not got:
        return "no words"
    return ", ".join(f"{k} {len(v['tokens'])}" for k, v in got["engines"].items())
