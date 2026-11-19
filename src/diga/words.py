"""Word boxes and layout regions of a page, kept compactly (derived from the scan, never the record).

library/cache/<slug>/words/p0750.json    {"dpi", "engines": {"paddle": {tokens: [[text, x0, y0, x1, y1, conf], ...], ...}, "rapid": {...}}}
library/cache/<slug>/layout/p0750.json   {"model", "dpi", "sec", "regions": [{"n", "label", "score", "box"}]}

Boxes are permille of the page, one decimal. A token is one printed word or figure. Engines are kept apart; `merged` unites
them (paddle first) the way the trace trial did. Both stores are advisory: a book's source.json `word_ocr` says which engines it
uses and then `pdf.page_words` prefers the stored words to the rough layer.
"""
from __future__ import annotations

from . import filelock
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pymupdf

from . import lib

ENGINES = ("paddle", "rapid")
ALIASES = {"paddle": "paddle", "p": "paddle", "rapid": "rapid", "rapidocr": "rapid", "r": "rapid"}
LAYOUT_MODELS = {"v3": "PP-DocLayoutV3", "v2": "PP-DocLayoutV2", "plus-l": "PP-DocLayout_plus-L", "l": "PP-DocLayout-L"}
TILE, OVERLAP, DPI = 1300, 200, 200
LOCK = "~/.whep-extract/locks/slot-gpu-gateway.lock"
PADDLE_PY = "~/paddle-gpu-venv/bin/python"
# Where a PaddleOCR interpreter is looked for, in order (FOLIO_PADDLE_PYTHON first): the GPU venv of the machine that had one, then
# the CPU venv `dig-a doctor` tells how to make (paddlepaddle 3.2.2 CPU + paddleocr 3.7: 3.3.1's oneDNN fails on PP-OCRv5)
PADDLE_PYS = (PADDLE_PY, "~/.local/share/dig-a/paddle-cpu/bin/python")
WORKER = Path(__file__).parent / "workers" / "paddle_worker.py"
# PP-DocLayout models as ONNX on the CPU (rapid-layout): the same model as Paddle's; on Crockett pdf 69 the same 22 regions, labels
# and boxes (to 0.1 permille) as PP-DocLayoutV3 on the GPU, 1.3 s a page
ONNX_LAYOUT = {"PP-DocLayoutV3": "pp_doc_layoutv3", "PP-DocLayoutV2": "pp_doc_layoutv2"}
# RapidOCR model sets (`"rapid_models"` in source.json, or FOLIO_RAPID_MODELS): v4 is rapidocr-onnxruntime's own (the default, what
# every stored page was read with); v5 and v6 need the `rapidocr` package (3.x). Measured on ziyuan-2012 pdf 300 against its settled
# text (1100 CJK characters): v4 recall 0.917, v5 server 0.952, v6 small 0.965 (6 s a page); on Crockett pdf 69 v6 reads the bold line
# v4 turns upside down.
RAPID_MODELS = ("v4", "v5", "v6")


def parse_engines(spec) -> list[str]:
    if spec in (None, "", []):
        return list(ENGINES)
    names = spec.split(",") if isinstance(spec, str) else list(spec)
    out = []
    for n in names:
        k = ALIASES.get(n.strip().lower())
        if not k:
            raise lib.FolioError(f"engine '{n}': one of {', '.join(ENGINES)}")
        if k not in out:
            out.append(k)
    return out


def book_engines(slug: str) -> list[str] | None:
    """The engines a book chose in source.json (`"word_ocr": "paddle,rapid"` or a list); None when it chose none."""
    v = lib.source(slug).get("word_ocr")
    return parse_engines(v) if v else None


def parse_pages(spec: list[str], total: int) -> list[int]:
    """`750`, `748-750`, `1,5,9`, and the older `first last` pair of numbers."""
    if len(spec) == 2 and all(re.fullmatch(r"\d+", s) for s in spec):
        a, b = int(spec[0]), int(spec[1])
        spec = [f"{a}-{b}"]
    pages: list[int] = []
    for part in ",".join(spec).split(","):
        m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not m:
            raise lib.FolioError(f"pages '{part}': expected 750, 748-750 or 1,5,9")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        pages += [p for p in range(a, b + 1) if 1 <= p <= total]
    if not pages:
        raise lib.FolioError(f"no page of those is inside 1..{total}")
    return sorted(set(pages))


def _r1(v: float) -> float:
    return round(float(v), 1)


# ---- stores ----------------------------------------------------------------------------

def words_path(slug: str, page: int) -> Path:
    return lib.cache_dir(slug) / "words" / f"p{page:04d}.json"


def layout_path(slug: str, page: int) -> Path:
    return lib.cache_dir(slug) / "layout" / f"p{page:04d}.json"


def load_words(slug: str, page: int) -> dict | None:
    return lib.read_json(words_path(slug, page))


def load_layout(slug: str, page: int) -> dict | None:
    return lib.read_json(layout_path(slug, page))


def _write_compact(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def save_engine(slug: str, page: int, engine: str, record: dict, dpi: int) -> None:
    fit_record(slug, page, record)
    got = load_words(slug, page) or {"dpi": dpi, "engines": {}}
    got["dpi"] = dpi
    got["engines"][engine] = record
    _write_compact(words_path(slug, page), got)


# ---- fitting a word box to its ink -------------------------------------------------------------------------------------------
#
# Neither engine's word box is where the word is printed. Measured at 600 dpi on French pdf 227 (191 figures both engines read):
# Paddle's box comes from its recogniser's character positions, which fire late, so both edges sit about 1 permille right of the
# ink (a quarter of a digit; on half the figures the first digit is cut: '251' boxed as '51'); Rapid's starts 1.5-2 permille left of
# it. Both are about twice the ink's height (3 permille above, 2 below). So every box is fitted to the scan before it is stored.

FIT_DPI = 300
FIT_VERSION = 2       # 2: a figure whose digits the scan breaks in two is fitted to its whole height (French pdf 62 '22.889')


def fit_boxes(g, toks: list[list], only=None) -> int:
    """Fits each token [text, x0, y0, x1, y1, conf] (permille) to the ink of the grey page `g` in place. The line is the height of the
    strongest mark in the box (near its middle); the word is the marks of that line that lie at least a third in the box,
    joined outwards to marks at most a third of the box height away, at most one character beyond the box and never into a neighbouring
    word of the same line. Rules and specks are left out. A box the ink does not support (too faint, nothing in the box, too small a
    remainder) is kept as the engine gave it. `only`: the indices to fit (the others still bound their neighbours). Returns how many
    moved."""
    import cv2
    import numpy as np
    Hp, Wp = g.shape
    px, py = Wp / 1000.0, Hp / 1000.0
    order = sorted(range(len(toks)) if only is None else only, key=lambda i: toks[i][1])
    moved = 0
    for i in order:
        t = toks[i]
        x0, y0, x1, y1 = t[1:5]
        bh = max(1.0, (y1 - y0) * py)              # the box height in pixels (about twice the ink)
        pad = 0.4 * bh                              # about one character
        left, right = x0 * px - pad, x1 * px + pad
        for u in toks:                              # a neighbour on the same line bounds the reach
            if u is t or min(u[4], y1) - max(u[2], y0) < 0.5 * min(u[4] - u[2], y1 - y0):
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
        for k in range(1, n):                       # vertical and horizontal rules are not the word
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
        if not cand and len(t[0].strip()) <= 3:     # a short word boxed beside its ink: the nearest mark of the box's height
            near = [c for c in comps if cy0 <= (c[2] + c[3]) / 2 <= cy1 and c[3] - c[2] >= 0.25 * bh]
            cand = sorted(near, key=lambda c: max(c[0] - bx1, bx0 - c[1], 0))[:1]
        if not cand:
            continue
        # the line: a mark of the usual height near the box's middle (not one run into a rule or the line below), then the marks
        # that sit within its height (dots, commas) or cross it whole (a digit touching a rule: its width counts, not its height)
        mid = (cy0 + cy1) / 2
        tall = [c for c in cand if c[3] - c[2] >= 0.2 * bh] or cand
        hmed = sorted(c[3] - c[2] for c in tall)[len(tall) // 2]
        anchor = min(tall, key=lambda c: abs((c[3] - c[2]) - hmed) + 0.5 * abs((c[2] + c[3]) / 2 - mid))
        r0, r1 = anchor[2], anchor[3]
        if r1 - r0 < 0.2 * bh:                      # a dot or a dash is no line height to go by
            continue
        # a faint scan breaks digits into a top and a bottom stroke (French pdf 62 '22.889': each 2 is two marks, the 8s are whole),
        # so the usual mark is half a digit (a third of the box, where a whole digit is half of it): in a figure (letters have ascenders, the line is their x-height), a mark of the word that holds the anchor's whole height and is at most about twice as
        # tall and half the box (not a digit run into the line below or a rule) sets the line's height instead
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
        if nb[2] - nb[0] < (0.4 if len(t[0].strip()) > 2 else 0.15) * (x1 - x0) or nb[3] - nb[1] < 0.25 * (y1 - y0):   # a lone 1 is narrow
            continue
        if nb != [_r1(v) for v in (x0, y0, x1, y1)]:
            t[1:5] = nb
            moved += 1
    return moved


def page_gray(slug: str, page: int, dpi: int = FIT_DPI):
    import numpy as np
    with pymupdf.open(lib.blob(slug)) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def fit_record(slug: str, page: int, record: dict, g=None) -> None:
    """Fits an engine's word boxes to the ink (once: `fit` records it). Without cv2 they stay as the engine gave them."""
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
    """Fits again the figures an earlier fit cut short (a box under 0.8 of the page's usual figure height: the fit stopped at a gap
    in broken digits, French pdf 62 '22.889' boxed on the top half). The engine's own box is gone, so one of the usual engine size
    (twice the usual ink, on the same middle) is fitted again; the new box is kept only when it is taller. Returns how many grew."""
    figs = [i for i, t in enumerate(toks) if _figure(t[0]) and t[4] > t[2]]
    if len(figs) < 10:
        return 0
    med = statistics.median(toks[i][4] - toks[i][2] for i in figs)
    short = [i for i in figs if toks[i][4] - toks[i][2] < 0.8 * med]
    grew = 0
    for i in short:
        t = toks[i]
        old, mid = list(t[1:5]), (t[2] + t[4]) / 2
        t[2], t[4] = mid - med, mid + med
        fit_boxes(g, toks, only=[i])
        if t[4] - t[2] > old[3] - old[1] + 0.3 and t[4] - t[2] < 1.5 * med:
            grew += 1
        else:
            t[1:5] = old
    return grew


def refit_page(slug: str, page: int) -> int:
    """Fits the stored boxes of every engine of a page that were stored before fitting existed, and mends those an earlier fit cut
    short. Returns how many engines it fitted."""
    got = load_words(slug, page)
    todo = [e for e, r in (got or {"engines": {}})["engines"].items() if (r.get("fit") or {}).get("v", 1) < FIT_VERSION]
    if not todo:
        return 0
    g = page_gray(slug, page)
    for e in todo:
        r = got["engines"][e]
        if r.get("fit"):                                    # fitted by an earlier version: the engine's box is gone
            r["fit"].update(v=FIT_VERSION, regrown=refit_short(g, r["tokens"]))
        else:
            fit_record(slug, page, r, g)
    _write_compact(words_path(slug, page), got)
    return len(todo)


def regions(slug: str, page: int) -> list[dict]:
    got = load_layout(slug, page)
    return got["regions"] if got else []


def region_box(slug: str, page: int, n: int, pad: float = 8.0) -> list[float]:
    """The box of region n of a page's stored layout, padded (the trial read tables from PP-DocLayoutV3 boxes +8 permille)."""
    for r in regions(slug, page):
        if r["n"] == n:
            b = r["box"]
            return [max(0.0, b[0] - pad), max(0.0, b[1] - pad), min(1000.0, b[2] + pad), min(1000.0, b[3] + pad)]
    raise lib.FolioError(f"{slug}/p{page} has no region {n}: dig-a layout {slug} {page}" + (f" (it has {len(regions(slug, page))})" if load_layout(slug, page) else ""))


# ---- running ---------------------------------------------------------------------------

def _render(blob: Path, page: int, out: Path, dpi: int, gray: bool = False) -> None:
    with pymupdf.open(blob) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)


PADDLE_INSTALL = ("python3 -m venv ~/.local/share/dig-a/paddle-cpu && ~/.local/share/dig-a/paddle-cpu/bin/pip install paddlepaddle==3.2.2 "
                  "-i https://www.paddlepaddle.org.cn/packages/stable/cpu/ && ~/.local/share/dig-a/paddle-cpu/bin/pip install paddleocr==3.7.0")


def paddle_python() -> str | None:
    """The PaddleOCR interpreter here: FOLIO_PADDLE_PYTHON when set (None if it is not there), else the first of PADDLE_PYS that is."""
    if os.environ.get("FOLIO_PADDLE_PYTHON"):
        p = os.path.expanduser(os.environ["FOLIO_PADDLE_PYTHON"])
        return p if Path(p).exists() else None
    return next((os.path.expanduser(p) for p in PADDLE_PYS if Path(os.path.expanduser(p)).exists()), None)


def _paddle_python() -> str:
    p = paddle_python()
    if not p:
        raise lib.FolioError(f"PaddleOCR is not installed here (looked for {', '.join(PADDLE_PYS)}; FOLIO_PADDLE_PYTHON names another). "
                             "`dig-a doctor` says how to install it for the CPU")
    return p


def has_gpu() -> bool:
    """An NVIDIA GPU with its driver (FOLIO_GPU=0/1 says so instead)."""
    if os.environ.get("FOLIO_GPU") in ("0", "1"):
        return os.environ["FOLIO_GPU"] == "1"
    return Path("/proc/driver/nvidia/version").exists() or Path("/dev/nvidia0").exists()


def paddle_device() -> str:
    """'gpu' or 'cpu' (FOLIO_PADDLE_DEVICE says so instead)."""
    return os.environ.get("FOLIO_PADDLE_DEVICE") or ("gpu" if has_gpu() else "cpu")


def _paddle_env() -> dict:
    return {**os.environ, "FOLIO_PADDLE_DEVICE": paddle_device()}


def _device_lock(say=None):
    """The GPU lock when Paddle runs on the GPU; nothing to share on the CPU."""
    import contextlib
    return gpu_lock(say) if paddle_device() == "gpu" else contextlib.nullcontext()


def rapid_models(slug: str | None = None) -> str:
    """The RapidOCR model set: FOLIO_RAPID_MODELS, else the book's `rapid_models` in source.json, else v4."""
    v = os.environ.get("FOLIO_RAPID_MODELS") or (lib.source(slug).get("rapid_models") if slug else None) or "v4"
    v = str(v).strip().lower()
    if v not in RAPID_MODELS:
        raise lib.FolioError(f"rapid_models '{v}': one of {', '.join(RAPID_MODELS)}")
    return v


def _importable(mod: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def engine_missing(engine: str, slug: str | None = None) -> str | None:
    """Why a word engine cannot run here (one line), or None when it can."""
    if engine == "paddle":
        if paddle_python():
            return None
        return f"PaddleOCR is not installed here (no {' or '.join(PADDLE_PYS)}; `dig-a doctor` says how)"
    if engine == "rapid":
        m = rapid_models(slug)
        if m == "v4":
            return None if _importable("rapidocr_onnxruntime") else "RapidOCR is not installed: pip install rapidocr-onnxruntime"
        return None if _importable("rapidocr") else f"RapidOCR {m} models need the rapidocr package: pip install --no-deps rapidocr==3.10.0"
    return f"unknown engine {engine}"


class gpu_lock:
    """The one GPU slot every local model holds (shared with whep-extract): an overlap crashed a Paddle run."""

    def __init__(self, say=None, poll: float = 0.5, after: float = 2.0, every: float = 60.0):
        self.path, self.say = os.path.expanduser(os.environ.get("FOLIO_GPU_LOCK", LOCK)), say
        self.poll, self.after, self.every = poll, after, every

    def holders(self) -> list[str]:
        """Who holds the lock, as dig-a wrote it beside the lock (another program that holds it writes nothing: then 'another model')."""
        try:
            return [Path(self.path + ".holder").read_text(encoding="utf-8").strip() or "another model"]
        except OSError:
            return ["another model (not dig-a)"]

    def __enter__(self):
        # c073: pin waited 10-60 minutes here with nothing said. The wait is said (lib.waiting: who holds it, how many wait, every minute)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        w = lib.waiting(Path(self.path), "the GPU lock (Paddle close-ups and layout run on the GPU one process at a time)", self.holders,
                        self.say, self.after, self.every)
        while True:
            try:
                filelock.lock(self.fd, blocking=False)
                break
            except OSError:
                w.tick()
                time.sleep(self.poll)
        w.done()
        try:
            Path(self.path + ".holder").write_text(lib.holder_line(), encoding="utf-8")
        except OSError:
            pass
        return self

    def __exit__(self, *a):
        try:
            Path(self.path + ".holder").write_text("", encoding="utf-8")
        except OSError:
            pass
        filelock.unlock(self.fd)
        os.close(self.fd)


def _paddle_batch(slug: str, pages: list[int], mode: str, args: list[str], dpi: int, on_result, say=None, gray: bool = False) -> None:
    """One worker process for the whole batch (the model loads once) under the GPU lock; `on_result(page, result)` per page."""
    blob = lib.blob(slug)
    tmp = lib.cache_dir(slug) / "tmp_paddle"
    tmp.mkdir(exist_ok=True)
    py = _paddle_python()
    with _device_lock(say):
        proc = subprocess.Popen([py, str(WORKER), mode, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, bufsize=1, env=_paddle_env())
        try:
            ready = proc.stdout.readline()
            if '"ready"' not in ready:
                raise lib.FolioError("the PaddleOCR worker did not start (run it by hand: "
                                     f"{_paddle_python()} {WORKER} {mode} {' '.join(args)})")
            for p in pages:
                png, out = tmp / f"p{p:04d}.png", tmp / f"p{p:04d}.json"
                _render(blob, p, png, dpi, gray)
                proc.stdin.write(json.dumps({"png": str(png), "out": str(out)}) + "\n")
                proc.stdin.flush()
                reply = proc.stdout.readline()
                png.unlink(missing_ok=True)
                if not reply:
                    raise lib.FolioError(f"the PaddleOCR worker died at pdf {p}")
                res = lib.read_json(out) or {"error": "no output"}
                out.unlink(missing_ok=True)
                on_result(p, res)
        finally:
            try:
                proc.stdin.close()
                proc.wait(timeout=30)
            except Exception:
                proc.kill()
            shutil.rmtree(tmp, ignore_errors=True)


def run_paddle_words(slug: str, pages: list[int], dpi: int = DPI, say=None) -> dict[int, int]:
    got = {}

    def keep(p, res):
        if "error" in res:
            if say:
                say(f"  pdf {p}: paddle failed: {res['error']}")
            return
        toks = [[t[0], _r1(t[1]), _r1(t[2]), _r1(t[3]), _r1(t[4]), round(t[5], 2)] for t in res["tokens"]]
        save_engine(slug, p, "paddle", {"model": f"PP-OCRv5 {res.get('size', 'server')} det+rec", "device": res.get("device", "gpu"), "tiling": f"{res.get('tiles', 1)} tiles of {TILE}px, overlap {OVERLAP}px",
                                         "sec": res["sec"], "at": lib.now(), "skew": round(res.get("skew", 0.0), 4), "tokens": toks}, dpi)
        got[p] = len(toks)
        if say:
            say(f"  pdf {p}: paddle {len(toks)} words, {res['sec']} s")
    # grey on purpose: the same scan as RGB lost a third of the words on Indisch pdf 102 (1137 against 1529)
    _paddle_batch(slug, pages, "words", [str(TILE), str(OVERLAP)], dpi, keep, say, gray=True)
    return got


_RAPID = None


RAPID_NAMES = {"v4": "RapidOCR (PP-OCR onnx), word boxes from character boxes",
               "v5": "RapidOCR 3 (PP-OCRv5 mobile det, server rec, onnx), word boxes",
               "v6": "RapidOCR 3 (PP-OCRv6 small det+rec, onnx), word boxes"}
_RAPID_MODELS = None        # the set the current process reads with (None: rapid_models(), i.e. FOLIO_RAPID_MODELS or v4)


def _rapid_one(args):
    """One page, CPU: RapidOCR word boxes (character boxes merged into words)."""
    global _RAPID_MODELS
    path, page, dpi, models = args if len(args) == 4 else (*args, None)
    _RAPID_MODELS = models or _RAPID_MODELS
    import numpy as np
    with pymupdf.open(path) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    t = time.time()
    toks, slopes = _rapid_tokens(img)
    sec = round(time.time() - t, 2)
    slopes.sort()
    return page, {"model": RAPID_NAMES[models or "v4"], "device": "cpu", "tiling": "whole page", **({"models": models} if models and models != "v4" else {}),
                  "sec": sec, "at": lib.now(), "skew": round(slopes[len(slopes) // 2], 4) if slopes else 0.0, "tokens": toks}


def _rapid3(models: str):
    """rapidocr 3.x with the PP-OCRv5 or v6 models, without the angle classifier (with it, v4 turned Crockett pdf 69's bold display
    upside down)."""
    from rapidocr import ModelType, OCRVersion, RapidOCR
    if models == "v6":
        det = rec = (OCRVersion.PPOCRV6, ModelType.SMALL)
    else:
        det, rec = (OCRVersion.PPOCRV5, ModelType.MOBILE), (OCRVersion.PPOCRV5, ModelType.SERVER)
    return RapidOCR(params={"Global.use_cls": False, "Global.log_level": "critical",
                            "Det.ocr_version": det[0], "Det.model_type": det[1], "Rec.ocr_version": rec[0], "Rec.model_type": rec[1],
                            "EngineConfig.onnxruntime.intra_op_num_threads": 3, "EngineConfig.onnxruntime.inter_op_num_threads": 1})


def _rapid3_tokens(eng, img):
    """rapidocr 3: words come with their boxes (`word_results`), one tuple per line."""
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
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            words_ = [(text, conf, [[min(xs), min(ys)], [max(xs), max(ys)]])]
        for w in words_:
            xs, ys = [float(p[0]) for p in w[2]], [float(p[1]) for p in w[2]]
            toks.append([str(w[0]), _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000),
                         round(float(w[1] if w[1] is not None else conf), 2)])
    return toks, slopes


def _rapid_tokens(img):
    """RapidOCR on a grey image: word tokens [text, x0, y0, x1, y1, conf] in permille of the image, and the slopes of long lines."""
    global _RAPID
    models = _RAPID_MODELS or rapid_models()
    if _RAPID is None or _RAPID[0] != models:
        import logging
        logging.disable(logging.WARNING)
        if models == "v4":
            from rapidocr_onnxruntime import RapidOCR
            _RAPID = (models, RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1))
        else:
            _RAPID = (models, _rapid3(models))
    if models != "v4":
        return _rapid3_tokens(_RAPID[1], img)
    H, W = img.shape
    res, _ = _RAPID[1](img, return_word_box=True)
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
                        toks.append([curt, _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000), round(conf, 2)])
                    cur, curt = [], ""
                else:
                    cur.append(b)
                    curt += ch
        else:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            toks.append([text, _r1(min(xs) / W * 1000), _r1(min(ys) / H * 1000), _r1(max(xs) / W * 1000), _r1(max(ys) / H * 1000), round(conf, 2)])
    return toks, slopes


def run_rapid_words(slug: str, pages: list[int], dpi: int = DPI, workers: int = 4, say=None) -> dict[int, int]:
    why = engine_missing("rapid", slug)
    if why:
        raise lib.FolioError(why)
    from concurrent.futures import ProcessPoolExecutor
    os.environ.setdefault("OMP_NUM_THREADS", "3")
    path, got, models = str(lib.blob(slug)), {}, rapid_models(slug)
    with ProcessPoolExecutor(max(1, min(workers, len(pages)))) as pool:
        for p, rec in pool.map(_rapid_one, [(path, p, dpi, models) for p in pages]):
            save_engine(slug, p, "rapid", rec, dpi)
            got[p] = len(rec["tokens"])
            if say:
                say(f"  pdf {p}: rapid {len(rec['tokens'])} words, {rec['sec']} s")
    return got


# ---- the second look: crops of one page at high dpi ------------------------------------------------------------------------

LOOK_DPI = 500


class CropReader:
    """Reads small boxes of one page again at `dpi` with both engines: Paddle on the GPU (one worker, started on the first call, the GPU
    lock held from then until `close`: one acquisition per page) and RapidOCR on the CPU. The page is rendered once; the crops never touch
    the disk. `read(boxes)` -> per box {"paddle": [tok], "rapid": [tok]}, tok {text, box (permille of the page, fitted to the ink), conf,
    engines}. An engine that cannot run is left out and named in `failed`."""

    def __init__(self, slug: str, page: int, dpi: int = LOOK_DPI, say=None):
        self.slug, self.page, self.dpi, self.say = slug, page, dpi, say
        self.g, self.proc, self.lock, self.failed, self.sec, self.crops = None, None, None, {}, 0.0, 0
        self.engine_sec: dict[str, float] = {}
        global _RAPID_MODELS
        try:
            _RAPID_MODELS = rapid_models(slug)          # the book's RapidOCR models read its close-ups too
        except Exception:                               # noqa: BLE001  (a book unknown here: the default)
            pass

    def gray(self):
        if self.g is None:
            self.g = page_gray(self.slug, self.page, self.dpi)
        return self.g

    def _paddle(self, imgs) -> list[list] | None:
        import base64
        import cv2
        if "paddle" in self.failed:
            return None
        try:
            if self.proc is None:
                py = _paddle_python()
                self.lock = _device_lock(self.say)
                self.lock.__enter__()
                self.proc = subprocess.Popen([py, str(WORKER), "crops"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1, env=_paddle_env())
                if '"ready"' not in self.proc.stdout.readline():
                    raise lib.FolioError("the PaddleOCR worker did not start")
            job = [base64.b64encode(cv2.imencode(".png", im)[1].tobytes()).decode() for im in imgs]
            self.proc.stdin.write(json.dumps({"crops": job}) + "\n")
            self.proc.stdin.flush()
            reply = json.loads(self.proc.stdout.readline() or "{}")
            if "crops" not in reply:
                raise lib.FolioError(reply.get("error", "no reply"))
            return reply["crops"]
        except (lib.FolioError, OSError, ValueError) as e:
            self.failed["paddle"] = str(e)[:200]
            self.close()
            return None

    def read(self, boxes: list[list[float]], white: float = 0.0, rotate: int = 0) -> list[dict]:
        """`white`: a white margin around each crop, as a share of its height (room for the detector without the lines above and below).
        `rotate`: 90 (clockwise) or -90 turns each crop before it is read, for text printed upright (a vertical column head reads bottom to
        top: rotate 90). Boxes come back on the page as always; each word also has `rbox`, its box in the turned crop (permille of the
        page's width), where its lines run across as in ordinary text, to match words in reading order."""
        import cv2
        if not boxes:
            return []
        t0 = time.time()
        g = self.gray()
        Hp, Wp = g.shape
        # every edge on the page: a slot placed off it (a right panel's rows interpolated above the page, Indisch c151/c160 pdf 33,
        # 54, 57) had a negative bottom, which numpy reads from the end of the image: a crop of most of the page and a negative margin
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
            if rotate:          # back from the turned crop to the crop as printed
                h, w = imgs[i].shape[:2]          # the turned crop: its width is the printed crop's height
                if rotate == 90:            # (x, y) printed -> (h0 - y, x) turned, h0 = w
                    raw = [[t[0], t[2], w - t[3], t[4], w - t[1], t[5]] for t in raw]
                else:                       # (x, y) printed -> (y, w0 - x) turned, w0 = h
                    raw = [[t[0], h - t[4], t[1], h - t[2], t[3], t[5]] for t in raw]
            pm = [[t[0], _r1((x0 + t[1]) / Wp * 1000), _r1((y0 + t[2]) / Hp * 1000), _r1((x0 + t[3]) / Wp * 1000), _r1((y0 + t[4]) / Hp * 1000),
                   round(float(t[5]), 2)] for t in raw if str(t[0]).strip()]
            try:
                fit_boxes(g, pm)
            except Exception:       # noqa: BLE001  (a box that cannot be fitted stays as the engine gave it)
                pass
            out[i][en] = [{"text": t[0], "box": t[1:5], "conf": t[5], "engines": [en], "fit": True} | ({"rbox": r} if rotate else {})
                          for t, r in zip(pm, rb)]
        tp = time.time()
        got = self._paddle([im for im in imgs if im.size]) if any(im.size for im in imgs) else []
        self.engine_sec["paddle"] = self.engine_sec.get("paddle", 0.0) + time.time() - tp
        tp = time.time()
        if got is not None:
            it = iter(got)
            for i, im in enumerate(imgs):
                keep(i, "paddle", next(it) if im.size else [])
        try:
            for i, im in enumerate(imgs):
                if im.shape[0] < 8 or im.shape[1] < 8:
                    keep(i, "rapid", [])
                    continue
                toks, _ = _rapid_tokens(im)
                h, w = im.shape
                keep(i, "rapid", [[t[0], t[1] * w / 1000, t[2] * h / 1000, t[3] * w / 1000, t[4] * h / 1000, t[5]] for t in toks])
        except ImportError as e:
            self.failed["rapid"] = str(e)
        self.engine_sec["rapid"] = self.engine_sec.get("rapid", 0.0) + time.time() - tp
        self.sec += time.time() - t0
        self.crops += len(boxes)
        return out

    def read_images(self, imgs) -> list[dict]:
        """Images made by the caller (a crop upscaled and binarised) read with both engines: per image {engine: text read}, the words
        joined left to right; positions are not kept."""
        t0 = time.time()
        out = [{} for _ in imgs]
        got = self._paddle(imgs) if imgs else []
        if got is not None:
            for o, raw in zip(out, got):
                o["paddle"] = " ".join(str(t[0]) for t in sorted(raw, key=lambda t: t[1]) if str(t[0]).strip())
        try:
            for o, im in zip(out, imgs):
                toks, _ = _rapid_tokens(im)
                o["rapid"] = " ".join(str(t[0]) for t in sorted(toks, key=lambda t: t[1]) if str(t[0]).strip())
        except ImportError as e:
            self.failed["rapid"] = str(e)
        self.sec += time.time() - t0
        self.crops += len(imgs)
        return out

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except Exception:       # noqa: BLE001
                self.proc.kill()
            self.proc = None
        if self.lock is not None:
            self.lock.__exit__(None, None, None)
            self.lock = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def layout_backend(name: str) -> tuple[str | None, str]:
    """How a layout model runs here: ('paddle', why) on the GPU, else ('onnx', why) when rapid-layout has the model, else Paddle on the
    CPU; (None, why not) when nothing can. FOLIO_LAYOUT_BACKEND=paddle|onnx asks for one."""
    want = os.environ.get("FOLIO_LAYOUT_BACKEND", "").strip().lower()
    py, onnx = paddle_python(), name in ONNX_LAYOUT and _importable("rapid_layout")
    if want == "onnx":
        return ("onnx", "asked for") if onnx else (None, f"{name} as ONNX needs rapid-layout (pip install rapid-layout==1.2.1)"
                                                    + ("" if name in ONNX_LAYOUT else f"; it has no {name}"))
    if want == "paddle":
        return ("paddle", "asked for") if py else (None, "PaddleOCR is not installed here (`dig-a doctor` says how)")
    if py and paddle_device() == "gpu":
        return "paddle", "on the GPU"
    if onnx:
        return "onnx", "ONNX on the CPU (rapid-layout)"
    if py:
        return "paddle", "Paddle on the CPU"
    return None, (f"no layout model runs here: pip install rapid-layout==1.2.1 (PP-DocLayoutV3/V2 as ONNX on the CPU)"
                  + ("" if name in ONNX_LAYOUT else f"; {name} needs PaddleOCR (`dig-a doctor`)"))


def _onnx_layout(slug: str, pages: list[int], name: str, dpi: int, keep, say=None) -> None:
    """PP-DocLayout as ONNX in this process (rapid-layout); boxes in permille, the same labels as Paddle's. The model file is
    fetched on first use (into rapid-layout's folder)."""
    import logging

    import numpy as np
    from rapid_layout import RapidLayout
    t = time.time()
    was = logging.root.manager.disable
    logging.disable(logging.INFO)               # rapid-layout says every step of loading at INFO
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
            except Exception as e:      # noqa: BLE001  (one page failing must not lose the batch)
                res = {"error": f"{type(e).__name__}: {e}"}
            keep(p, res)


def run_layout(slug: str, pages: list[int], model: str = "v3", dpi: int = 150, say=None) -> dict[int, int]:
    """Region boxes of pages, by whatever runs here (`layout_backend`); with nothing that can, one line and nothing stored."""
    name = LAYOUT_MODELS.get(model.lower(), model)
    got = {}
    backend, how = layout_backend(name)
    if backend is None:
        if say:
            say(f"layout {name}: skipped, {how}")
        return got
    device = "cpu" if backend == "onnx" else paddle_device()
    runtime = "onnxruntime (rapid-layout)" if backend == "onnx" else "paddle"

    def keep(p, res):
        if "error" in res:
            if say:
                say(f"  pdf {p}: layout failed: {res['error']}")
            return
        regs = sorted(res["regions"], key=lambda r: (round(r["box"][1] / 20), r["box"][0]))     # reading order: top to bottom, then left
        for i, r in enumerate(regs, 1):
            r["n"] = i
        _write_compact(layout_path(slug, p), {"model": name, "dpi": dpi, "sec": res["sec"], "at": lib.now(), "device": device, "runtime": runtime,
                                               "regions": [{"n": r["n"], "label": r["label"], "score": r["score"], "box": r["box"]} for r in regs]})
        got[p] = len(regs)
        if say:
            say(f"  pdf {p}: {len(regs)} regions ({', '.join(sorted({r['label'] for r in regs}))}), {res['sec']} s")
    if backend == "onnx":
        _onnx_layout(slug, pages, name, dpi, keep, say)
    else:
        _paddle_batch(slug, pages, "layout", [name], dpi, keep, say)
    return got


# ---- using the words -----------------------------------------------------------------------

def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def _split(tokens: list[dict]) -> list[dict]:
    """A token that holds spaces ('1 446', a whole line when no word boxes came) is cut into words, the box shared by length."""
    out = []
    for t in tokens:
        parts = t["text"].split()
        if len(parts) <= 1:
            out.append(dict(t, text=t["text"].strip()))
            continue
        x0, y0, x1, y1 = t["box"]
        n, pos = sum(len(p) for p in parts) + len(parts) - 1, 0
        for p in parts:
            a, b = x0 + (x1 - x0) * pos / n, x0 + (x1 - x0) * (pos + len(p)) / n
            pos += len(p) + 1
            out.append(dict(t, text=p, box=[a, y0, b, y1], est=True))
    return out


def tokens(slug: str, page: int, engines: list[str] | None = None) -> list[dict] | None:
    """The page's words as [{text, box, conf, engines}]: the given engines united (paddle first, then rapid words that paddle did not
    already give at the same place with the same text or the same digits), cut into words. None when nothing is stored.
    Kept for the last few pages against the words file's size and time (uniting is quadratic: half a second on a full table page, and
    the viewer asks for it for coverage and for the page's character size); each call gets its own copies."""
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
            except (RuntimeError, StopIteration):      # another thread of the viewer changed it meanwhile
                pass
        _TOKENS[key] = hit
    return None if hit is None else [dict(t, box=list(t["box"]), engines=list(t["engines"])) for t in hit]


_TOKENS: dict = {}


def _tokens(slug: str, page: int, engines: list[str] | None = None) -> list[dict] | None:
    got = load_words(slug, page)
    if not got:
        return None
    engines = [e for e in (engines or list(ENGINES)) if e in got["engines"]]
    if not engines:
        return None
    out: list[dict] = []
    for en in engines:
        fit = bool((got["engines"][en].get("fit") or {}).get("dpi"))      # fitted to the ink (not a record that skipped it)
        for t in _split([{"text": r[0], "box": r[1:5], "conf": r[5], "fit": fit} for r in got["engines"][en]["tokens"]]):
            dg = _digits(t["text"])
            for u in out:
                if _iou(t["box"], u["box"]) > 0.4 and (u["text"] == t["text"] or (dg and _digits(u["text"]) == dg)):
                    u["engines"] = sorted(set(u["engines"]) | {en})
                    break
            else:
                out.append(dict(t, engines=[en]))
    return out


def fitted(toks: list[dict]) -> bool:
    """Whether these tokens (from `tokens`) carry boxes fitted to the ink."""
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
