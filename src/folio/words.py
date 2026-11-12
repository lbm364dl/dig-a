"""Word boxes and layout regions of a page, kept compactly (derived from the scan, never the record).

library/cache/<slug>/words/p0750.json    {"dpi", "engines": {"paddle": {tokens: [[text, x0, y0, x1, y1, conf], ...], ...}, "rapid": {...}}}
library/cache/<slug>/layout/p0750.json   {"model", "dpi", "sec", "regions": [{"n", "label", "score", "box"}]}

Boxes are permille of the page, one decimal. A token is one printed word or figure. Engines are kept apart; `merged` unites
them (paddle first) the way the trace trial did. Both stores are advisory: a book's source.json `word_ocr` says which engines it
uses and then `pdf.page_words` prefers the stored words to the rough layer.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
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
WORKER = Path(__file__).parent / "workers" / "paddle_worker.py"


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
    got = load_words(slug, page) or {"dpi": dpi, "engines": {}}
    got["dpi"] = dpi
    got["engines"][engine] = record
    _write_compact(words_path(slug, page), got)


def regions(slug: str, page: int) -> list[dict]:
    got = load_layout(slug, page)
    return got["regions"] if got else []


def region_box(slug: str, page: int, n: int, pad: float = 8.0) -> list[float]:
    """The box of region n of a page's stored layout, padded (the trial read tables from PP-DocLayoutV3 boxes +8 permille)."""
    for r in regions(slug, page):
        if r["n"] == n:
            b = r["box"]
            return [max(0.0, b[0] - pad), max(0.0, b[1] - pad), min(1000.0, b[2] + pad), min(1000.0, b[3] + pad)]
    raise lib.FolioError(f"{slug}/p{page} has no region {n}: folio layout {slug} {page}" + (f" (it has {len(regions(slug, page))})" if load_layout(slug, page) else ""))


# ---- running ---------------------------------------------------------------------------

def _render(blob: Path, page: int, out: Path, dpi: int, gray: bool = False) -> None:
    with pymupdf.open(blob) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)


def _paddle_python() -> str:
    p = os.path.expanduser(os.environ.get("FOLIO_PADDLE_PYTHON", PADDLE_PY))
    if not Path(p).exists():
        raise lib.FolioError(f"the PaddleOCR interpreter {p} is not there (set FOLIO_PADDLE_PYTHON)")
    return p


class gpu_lock:
    """The one GPU slot every local model holds (shared with whep-extract): an overlap crashed a Paddle run."""

    def __init__(self, say=None):
        self.path, self.say = os.path.expanduser(os.environ.get("FOLIO_GPU_LOCK", LOCK)), say

    def __enter__(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if self.say:
                self.say("waiting for the GPU lock (another model holds it) …")
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


def _paddle_batch(slug: str, pages: list[int], mode: str, args: list[str], dpi: int, on_result, say=None, gray: bool = False) -> None:
    """One worker process for the whole batch (the model loads once) under the GPU lock; `on_result(page, result)` per page."""
    blob = lib.blob(slug)
    tmp = lib.cache_dir(slug) / "tmp_paddle"
    tmp.mkdir(exist_ok=True)
    with gpu_lock(say):
        proc = subprocess.Popen([_paddle_python(), str(WORKER), mode, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, bufsize=1)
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
        save_engine(slug, p, "paddle", {"model": "PP-OCRv5 server det+rec", "device": "gpu", "tiling": f"{res.get('tiles', 1)} tiles of {TILE}px, overlap {OVERLAP}px",
                                         "sec": res["sec"], "at": lib.now(), "skew": round(res.get("skew", 0.0), 4), "tokens": toks}, dpi)
        got[p] = len(toks)
        if say:
            say(f"  pdf {p}: paddle {len(toks)} words, {res['sec']} s")
    # grey on purpose: the same scan as RGB lost a third of the words on Indisch pdf 102 (1137 against 1529)
    _paddle_batch(slug, pages, "words", [str(TILE), str(OVERLAP)], dpi, keep, say, gray=True)
    return got


_RAPID = None


def _rapid_one(args):
    """One page, CPU: RapidOCR word boxes (character boxes merged into words)."""
    path, page, dpi = args
    global _RAPID
    if _RAPID is None:
        import logging
        logging.disable(logging.WARNING)
        from rapidocr_onnxruntime import RapidOCR
        _RAPID = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)
    import numpy as np
    with pymupdf.open(path) as doc:
        pix = doc[page - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    H, W = img.shape
    t = time.time()
    res, _ = _RAPID(img, return_word_box=True)
    sec = round(time.time() - t, 2)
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
    slopes.sort()
    return page, {"model": "RapidOCR (PP-OCR onnx), word boxes from character boxes", "device": "cpu", "tiling": "whole page",
                  "sec": sec, "at": lib.now(), "skew": round(slopes[len(slopes) // 2], 4) if slopes else 0.0, "tokens": toks}


def run_rapid_words(slug: str, pages: list[int], dpi: int = DPI, workers: int = 4, say=None) -> dict[int, int]:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        raise lib.FolioError("RapidOCR is not installed: pip install rapidocr-onnxruntime")
    from concurrent.futures import ProcessPoolExecutor
    os.environ.setdefault("OMP_NUM_THREADS", "3")
    path, got = str(lib.blob(slug)), {}
    with ProcessPoolExecutor(max(1, min(workers, len(pages)))) as pool:
        for p, rec in pool.map(_rapid_one, [(path, p, dpi) for p in pages]):
            save_engine(slug, p, "rapid", rec, dpi)
            got[p] = len(rec["tokens"])
            if say:
                say(f"  pdf {p}: rapid {len(rec['tokens'])} words, {rec['sec']} s")
    return got


def run_layout(slug: str, pages: list[int], model: str = "v3", dpi: int = 150, say=None) -> dict[int, int]:
    name = LAYOUT_MODELS.get(model.lower(), model)
    got = {}

    def keep(p, res):
        if "error" in res:
            if say:
                say(f"  pdf {p}: layout failed: {res['error']}")
            return
        regs = sorted(res["regions"], key=lambda r: (round(r["box"][1] / 20), r["box"][0]))     # reading order: top to bottom, then left
        for i, r in enumerate(regs, 1):
            r["n"] = i
        _write_compact(layout_path(slug, p), {"model": name, "dpi": dpi, "sec": res["sec"], "at": lib.now(),
                                               "regions": [{"n": r["n"], "label": r["label"], "score": r["score"], "box": r["box"]} for r in regs]})
        got[p] = len(regs)
        if say:
            say(f"  pdf {p}: {len(regs)} regions ({', '.join(sorted({r['label'] for r in regs}))}), {res['sec']} s")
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
    already give at the same place with the same text or the same digits), cut into words. None when nothing is stored."""
    got = load_words(slug, page)
    if not got:
        return None
    engines = [e for e in (engines or list(ENGINES)) if e in got["engines"]]
    if not engines:
        return None
    out: list[dict] = []
    for en in engines:
        for t in _split([{"text": r[0], "box": r[1:5], "conf": r[5]} for r in got["engines"][en]["tokens"]]):
            dg = _digits(t["text"])
            for u in out:
                if _iou(t["box"], u["box"]) > 0.4 and (u["text"] == t["text"] or (dg and _digits(u["text"]) == dg)):
                    u["engines"] = sorted(set(u["engines"]) | {en})
                    break
            else:
                out.append(dict(t, engines=[en]))
    return out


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
