"""Rigorous head-to-head benchmark: DigaSuite / DigaVLM / DigaCell / DigaRestore
vs existing dig-a models (recorded Qwen3.8-Flash / Gemini, PaddleOCR-VL 1.6,
HunyuanOCR 1.5, OXR 1.0, zero-shot Chandra-OCR-2, RapidOCR, PP-OCRv5).

Evaluates on 100% HELD-OUT UNSEEN BOOKS across three image conditions:
- ``clean``: Original archival historical scans
- ``phone_photo``: Realistic handheld smartphone photos (3D book curl, gutter shadow,
  perspective keystone tilt, cast phone/hand shadow, uneven lamp illumination,
  reverse-side ink bleed-through, blur, CMOS noise, JPEG compression)
- ``extreme``: Brutal low-quality archival / phone degradation stress test
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Any

import numpy as np
from PIL import Image

from . import models_dir
from .cell_ocr import DigaCellRecognizer
from .degrade import degrade_cell
from .format import parse_table
from .metrics import (
    TableScore,
    cer,
    expected_calibration_error,
    norm_figure_canonical,
    score_table,
)
from .restore import DigaRestorer
from .suite import DigaSuite
from .vlm_reader import DEFAULT_BASE_MODEL, DigaVLM


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    """Directory holding harvested datasets and locked benchmarks (override with DIGA_DATA_DIR)."""
    env = os.environ.get("DIGA_DATA_DIR")
    if env:
        return Path(env).expanduser()
    return _repo_root() / "data"


@contextmanager
def _gpu_slot_lock(use_lock: bool = True):
    """Acquire dig-a's shared GPU lock when running locally alongside other dig-a runs."""
    if not use_lock:
        yield
        return
    import fcntl

    lock_path = Path(
        os.environ.get("DIGA_GPU_LOCK", str(Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"))
    ).expanduser()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as fp:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def _load_bench_items(bench_dir: Path, limit: int | None = None) -> list[tuple[Path, dict[str, Any]]]:
    idx = json.loads((bench_dir / "index.json").read_text())
    # Round-robin stratify across books so any --limit covers every unseen book fairly
    by_book: dict[str, list[dict[str, Any]]] = {}
    for row in idx:
        by_book.setdefault(row["slug"], []).append(row)
    ordered: list[dict[str, Any]] = []
    book_keys = list(by_book.keys())
    pos = 0
    while len(ordered) < len(idx):
        added = False
        for bk in book_keys:
            if pos < len(by_book[bk]):
                ordered.append(by_book[bk][pos])
                added = True
        if not added:
            break
        pos += 1
    items = []
    for row in ordered[: limit or len(ordered)]:
        idir = bench_dir / row["id"]
        truth = json.loads((idir / "truth.json").read_text())
        items.append((idir, truth))
    return items


def _gt_boxes_from_truth(truth: dict[str, Any], condition: str) -> dict[tuple[int, int], list[float]]:
    raw = truth.get("gt_cell_boxes_phone") if condition == "phone_photo" else truth.get("gt_cell_boxes")
    out: dict[tuple[int, int], list[float]] = {}
    for k, v in (raw or {}).items():
        r, c = k.split(",")
        out[(int(r), int(c))] = [float(x) for x in v]
    return out


def _image_for_condition(idir: Path, condition: str) -> Path:
    if condition == "clean":
        return idir / "clean.png"
    if condition == "phone_photo":
        return idir / "phone.png"
    if condition == "phone_aligned":
        return idir / "phone_aligned.png"
    if condition == "extreme":
        return idir / "extreme.png"
    raise ValueError(f"Unknown condition: {condition}")


def score_recorded_legacy_vlm(bench_dir: Path, limit: int | None = None) -> dict[str, Any]:
    """Score the actual recorded legacy dig-a VLM readings (Qwen3.8-Flash / Gemini) on clean scans."""
    items = _load_bench_items(bench_dir, limit)
    by_family: dict[str, TableScore] = {}
    by_book: dict[str, TableScore] = {}
    counts: dict[str, int] = {}

    for _, truth in items:
        gt_rows = truth["rows"]
        # Pick the first non-import VLM reading recorded by dig-a on this element
        for rd in truth.get("raw_readings") or []:
            model = str(rd.get("model") or rd.get("reader") or "").lower()
            if "import" in model or not rd.get("rows"):
                continue
            fam = (
                "legacy_gemini"
                if "gemini" in model
                else ("legacy_paddle_vl" if "paddle" in model else "legacy_vlm_csic_qwen")
            )
            sc = score_table(rd["rows"], gt_rows)
            by_family.setdefault(fam, TableScore()).add(sc)
            counts[fam] = counts.get(fam, 0) + 1
            if fam == "legacy_vlm_csic_qwen":
                by_book.setdefault(truth["slug"], TableScore()).add(sc)
            break

    return {
        "overall": {k: {**v.summary(), "n_tables": counts.get(k, 0)} for k, v in by_family.items()},
        "legacy_vlm_by_book": {k: v.summary() for k, v in by_book.items()},
    }


def _parse_html_or_markdown_tables(text: str) -> list[list[str]]:
    """Extract largest table (HTML <table> or Markdown pipe table) into rows of strings.

    Fairly handles colspan/rowspan grid expansion, <sup> -> ^...^ preservation,
    <thead> skipping (body rows only when <tbody> exists), and unclosed truncated tables.
    """
    from html.parser import HTMLParser

    class _HTMLTbl(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tables: list[list[list[str]]] = []
            self._cur_t: list[list[tuple[str, int, int, bool]]] | None = None
            self._cur_r: list[tuple[str, int, int, bool]] | None = None
            self._in_cell = False
            self._in_thead = False
            self._has_tbody = False
            self._cell_rs = 1
            self._cell_cs = 1
            self._cell_is_th = False
            self._buf: list[str] = []

        def _finish_table(self) -> None:
            if not self._cur_t:
                self._cur_t = None
                return
            # Expand colspan / rowspan into a dense rectangular grid
            grid: list[list[str | None]] = []
            body_flags: list[bool] = []
            for r_idx, raw_row in enumerate(self._cur_t):
                while len(grid) <= r_idx:
                    grid.append([])
                    body_flags.append(True)
                is_header_row = all(is_th for _, _, _, is_th in raw_row)
                body_flags[r_idx] = not is_header_row
                c_idx = 0
                for txt, rs, cs, _ in raw_row:
                    while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                        c_idx += 1
                    for dr in range(rs):
                        rr = r_idx + dr
                        while len(grid) <= rr:
                            grid.append([])
                            body_flags.append(True)
                        for dc in range(cs):
                            cc = c_idx + dc
                            while len(grid[rr]) <= cc:
                                grid[rr].append(None)
                            # Repeat rowspan label on first col (matches dig-a brace/span expansion),
                            # empty on horizontal colspan continuations
                            grid[rr][cc] = txt if (dc == 0 and (dr == 0 or c_idx == 0)) else ""
                    c_idx += cs
            w = max((len(r) for r in grid), default=0)
            rows_out: list[list[str]] = []
            for r, is_body in zip(grid, body_flags):
                if self._has_tbody and not is_body:
                    continue
                row_s = [(c or "") for c in r] + [""] * (w - len(r))
                if any(row_s):
                    rows_out.append(row_s)
            if rows_out:
                self.tables.append(rows_out)
            self._cur_t = None

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            ad = {k.lower(): v for k, v in attrs}
            if t == "table":
                if self._cur_t is not None:
                    self._finish_table()
                self._cur_t = []
                self._has_tbody = False
            elif t == "thead":
                self._in_thead = True
            elif t == "tbody":
                self._in_thead = False
                self._has_tbody = True
            elif t == "tr" and self._cur_t is not None:
                self._cur_r = []
            elif t in ("td", "th") and self._cur_r is not None:
                self._in_cell = True
                self._cell_is_th = (t == "th") or self._in_thead
                try:
                    self._cell_rs = max(1, min(30, int(ad.get("rowspan") or 1)))
                except ValueError:
                    self._cell_rs = 1
                try:
                    self._cell_cs = max(1, min(30, int(ad.get("colspan") or 1)))
                except ValueError:
                    self._cell_cs = 1
                self._buf = []
            elif t == "br" and self._in_cell:
                self._buf.append(" ")
            elif t == "sup" and self._in_cell:
                self._buf.append("^")

        def handle_endtag(self, tag):
            t = tag.lower()
            if t == "sup" and self._in_cell:
                self._buf.append("^")
            elif t in ("td", "th") and self._in_cell:
                self._in_cell = False
                txt = " ".join("".join(self._buf).split())
                self._cur_r.append((txt, self._cell_rs, self._cell_cs, self._cell_is_th))
            elif t == "tr" and self._cur_r is not None and self._cur_t is not None:
                if self._cur_r:
                    self._cur_t.append(self._cur_r)
                self._cur_r = None
            elif t == "thead":
                self._in_thead = False
            elif t == "table" and self._cur_t is not None:
                self._finish_table()

        def handle_data(self, data):
            if self._in_cell:
                self._buf.append(data)

        def finalize(self):
            if self._cur_r and self._cur_t is not None:
                self._cur_t.append(self._cur_r)
                self._cur_r = None
            if self._cur_t is not None:
                self._finish_table()

    if "<table" in text.lower():
        p = _HTMLTbl()
        p.feed(text)
        p.finalize()
        if p.tables:
            return max(p.tables, key=lambda t: sum(len(r) for r in t))

    # Try GFT parser if it emitted GFT
    if "COLS:" in text or "\nR " in text:
        gft = parse_table(text)
        if gft["rows"]:
            return gft["rows"]

    # Fallback: Markdown pipe table
    rows: list[list[str]] = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.count("|") >= 2:
            if re.match(r"^[\s|\-:]+$", s):
                continue
            parts = [c.strip() for c in s.strip("|").split("|")]
            rows.append(parts)
    return rows


def benchmark_external_reader(
    reader_name: str,
    cmd_template: list[str],
    bench_dir: Path,
    condition: str = "clean",
    limit: int = 16,
    use_gpu_lock: bool = True,
) -> dict[str, Any]:
    """Benchmark an existing dig-a local command reader (paddle-vl, hunyuan, oxr) on the held-out set."""
    items = _load_bench_items(bench_dir, limit)
    agg = TableScore()
    by_book: dict[str, TableScore] = {}
    times: list[float] = []
    failures = 0

    for idir, truth in items:
        img_path = _image_for_condition(idir, condition)
        cmd = [os.path.expanduser(a.replace("{image}", str(img_path))) for a in cmd_template]
        t0 = time.time()
        try:
            with _gpu_slot_lock(use_gpu_lock):
                proc = subprocess.run(
                    cmd, input="", text=True, capture_output=True, timeout=240, check=False
                )
            dt = time.time() - t0
            times.append(dt)
            data = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
            tbls = data.get("tables") or []
            pred_rows: list[list[str]] = []
            if tbls:
                best = max(tbls, key=lambda t: len(t.get("rows") or []))
                pred_rows = best.get("rows") or []
            else:
                failures += 1
        except Exception as e:
            failures += 1
            pred_rows = []
            times.append(time.time() - t0)
            print(f"  [{reader_name}/{condition}] {truth['id']} ERR: {e}", flush=True)

        sc = score_table(pred_rows, truth["rows"])
        agg.add(sc)
        by_book.setdefault(truth["slug"], TableScore()).add(sc)
        print(
            f"  [{reader_name}/{condition}] {truth['id']}: "
            f"cell={sc.summary()['cell_canon_acc']:.3f} fig={sc.summary()['figure_canon_acc']:.3f} "
            f"({times[-1]:.1f}s)",
            flush=True,
        )

    return {
        "reader": reader_name,
        "condition": condition,
        "n_tables": len(items),
        "failures": failures,
        "mean_sec": round(float(np.mean(times)) if times else 0.0, 2),
        "overall": agg.summary(),
        "by_book": {k: v.summary() for k, v in by_book.items()},
    }


def benchmark_chandra_zeroshot(
    bench_dir: Path,
    condition: str = "clean",
    limit: int = 16,
    load_in_4bit: bool = False,
    use_gpu_lock: bool = True,
) -> dict[str, Any]:
    """Benchmark off-the-shelf datalab-to/chandra-ocr-2 BEFORE our fine-tuning (exact base ablation)."""
    items = _load_bench_items(bench_dir, limit)
    agg = TableScore()
    by_book: dict[str, TableScore] = {}
    times: list[float] = []

    with _gpu_slot_lock(use_gpu_lock):
        vlm = DigaVLM(
            adapter_dir=Path("/nonexistent"),
            base_model=DEFAULT_BASE_MODEL,
            load_in_4bit=load_in_4bit,
            server_url="pytorch",
        )
        prompt = (
            "OCR this image to HTML.\n\n"
            "Only use these tags ['math', 'br', 'i', 'b', 'u', 'del', 'sup', 'sub', 'table', 'tr', 'td', "
            "'p', 'th', 'div', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'ul', 'ol', 'li', 'input', 'a', 'span', "
            "'img', 'hr', 'tbody', 'small', 'caption', 'strong', 'thead', 'big', 'code', 'chem'], "
            "and these attributes ['class', 'colspan', 'rowspan', 'display', 'checked', 'type', 'border', "
            "'value', 'style', 'href', 'alt', 'align', 'data-bbox', 'data-label'].\n\n"
            "Guidelines:\n"
            "* Tables: Use colspan and rowspan attributes to match table structure.\n"
            "* Formatting: Maintain consistent formatting with the image, including spacing, indentation, "
            "subscripts/superscripts, and special characters.\n"
            "* Use the simplest possible HTML structure that accurately represents the content of the block.\n"
            "* Make sure the text is accurate and easy for a human to read and interpret. Reading order should be correct and natural."
        )
        for idir, truth in items:
            img = Image.open(_image_for_condition(idir, condition)).convert("RGB")
            t0 = time.time()
            raw = vlm.generate(img, prompt, max_new_tokens=3600)
            dt = time.time() - t0
            times.append(dt)
            pred_rows = _parse_html_or_markdown_tables(raw)
            sc = score_table(pred_rows, truth["rows"])
            agg.add(sc)
            by_book.setdefault(truth["slug"], TableScore()).add(sc)
            print(
                f"  [chandra-2-zeroshot/{condition}] {truth['id']}: "
                f"cell={sc.summary()['cell_canon_acc']:.3f} fig={sc.summary()['figure_canon_acc']:.3f} ({dt:.1f}s)",
                flush=True,
            )

    return {
        "reader": "chandra-ocr-2 (zero-shot)",
        "condition": condition,
        "n_tables": len(items),
        "mean_sec": round(float(np.mean(times)) if times else 0.0, 2),
        "overall": agg.summary(),
        "by_book": {k: v.summary() for k, v in by_book.items()},
    }


def benchmark_diga_vlm_or_suite(
    mode: str,
    bench_dir: Path,
    condition: str = "clean",
    *,
    vlm_adapter: Path | None = None,
    cell_ckpt: Path | None = None,
    restore_ckpt: Path | None = None,
    limit: int | None = None,
    load_in_4bit: bool = False,
    use_gpu_lock: bool = True,
) -> dict[str, Any]:
    """Benchmark our trained DigaVLM or full closed-loop DigaSuite."""
    items = _load_bench_items(bench_dir, limit)
    agg = TableScore()
    by_book: dict[str, TableScore] = {}
    times: list[float] = []
    disagree_stats = {"total_cells": 0, "both_agree_n": 0, "both_agree_ok": 0, "disagreed_n": 0, "arb_fixed": 0}

    with _gpu_slot_lock(use_gpu_lock):
        if mode == "diga-vlm":
            suite = DigaSuite(
                vlm_adapter=vlm_adapter,
                load_vlm_4bit=load_in_4bit,
                enable_restore=False,
                enable_cell=False,
                enable_arbitration=False,
            )
        elif mode == "diga-vlm+restore":
            suite = DigaSuite(
                restore_ckpt=restore_ckpt,
                vlm_adapter=vlm_adapter,
                load_vlm_4bit=load_in_4bit,
                enable_restore=True,
                enable_cell=False,
                enable_arbitration=False,
            )
        else:
            suite = DigaSuite(
                restore_ckpt=restore_ckpt,
                cell_ckpt=cell_ckpt,
                vlm_adapter=vlm_adapter,
                load_vlm_4bit=load_in_4bit,
                enable_restore=True,
                enable_cell=True,
                enable_arbitration=True,
            )

        for idir, truth in items:
            img = Image.open(_image_for_condition(idir, condition)).convert("RGB")
            hi_path = idir / "clean_hi.jpg"
            hi_img = Image.open(hi_path).convert("RGB") if (condition == "clean" and hi_path.exists()) else None
            t0 = time.time()
            res = suite.extract_table(img, hi_res_img=hi_img, force_restore=(condition in ("phone_photo", "extreme")))
            dt = time.time() - t0
            times.append(dt)

            gt_boxes = _gt_boxes_from_truth(truth, condition)
            sc = score_table(res.rows, truth["rows"], pred_cell_boxes=res.cell_boxes, gt_cell_boxes=gt_boxes)
            agg.add(sc)
            by_book.setdefault(truth["slug"], TableScore()).add(sc)
            disagree_stats["disagreed_n"] += len(res.disagreements)
            print(
                f"  [{mode}/{condition}] {truth['id']}: "
                f"cell={sc.summary()['cell_canon_acc']:.3f} strict={sc.summary()['cell_strict_acc']:.3f} "
                f"fig={sc.summary()['figure_canon_acc']:.3f} keyF1={sc.summary()['footnote_key_f1']:.3f} "
                f"iou={sc.summary()['box_iou']:.3f} ({dt:.1f}s)",
                flush=True,
            )

    return {
        "reader": mode,
        "condition": condition,
        "n_tables": len(items),
        "mean_sec": round(float(np.mean(times)) if times else 0.0, 2),
        "overall": agg.summary(),
        "by_book": {k: v.summary() for k, v in by_book.items()},
        "disagreements_total": disagree_stats["disagreed_n"],
    }


def benchmark_cells_head_to_head(
    cell_test_dir: Path,
    cell_ckpt: Path | None,
    *,
    condition: str = "clean",
    limit: int = 2000,
    run_rapidocr: bool = True,
    use_gpu_lock: bool = True,
) -> dict[str, Any]:
    """Head-to-head cell-crop benchmark on unseen books: DigaCell vs RapidOCR."""
    recs = [
        json.loads(ln)
        for ln in (cell_test_dir / "manifest.jsonl").read_text().splitlines()
        if ln.strip()
    ][:limit]
    crops = []
    for idx, r in enumerate(recs):
        im = Image.open(cell_test_dir / r["image"]).convert("RGB")
        if condition != "clean":
            im = degrade_cell(im, severity=condition, seed=idx * 41 + 9)
        crops.append(im)

    results: dict[str, Any] = {"condition": condition, "n_cells": len(recs)}

    # 1. RapidOCR (dig-a's built-in CPU OCR)
    if run_rapidocr:
        from rapidocr_onnxruntime import RapidOCR

        ocr = RapidOCR()
        t0 = time.time()
        exact = canon = key_n = key_ok = 0
        cer_sum = 0.0
        for im, r in zip(crops, recs):
            gt = r["text"].strip()
            res, _ = ocr(np.array(im))
            pred = " ".join(x[1] for x in res).strip() if res else ""
            exact += int(pred == gt)
            canon += int(norm_figure_canonical(pred) == norm_figure_canonical(gt))
            cer_sum += cer(pred, gt)
            if r.get("is_key"):
                key_n += 1
                key_ok += int(pred == gt)
        dt = time.time() - t0
        results["rapidocr"] = {
            "exact_acc": round(exact / max(1, len(recs)), 4),
            "canon_acc": round(canon / max(1, len(recs)), 4),
            "cer": round(cer_sum / max(1, len(recs)), 4),
            "key_exact_acc": round(key_ok / max(1, key_n), 4),
            "cells_per_sec": round(len(recs) / max(0.01, dt), 1),
        }

    # 2. Our DigaCellNet
    resolved_cell_ckpt = cell_ckpt if cell_ckpt is not None else (models_dir() / "diga_cell" / "best.pt")
    if resolved_cell_ckpt.exists():
        with _gpu_slot_lock(use_gpu_lock):
            recog = DigaCellRecognizer(checkpoint=resolved_cell_ckpt)
            t0 = time.time()
            preds = recog.predict_batch(crops, batch_size=128)
            dt = time.time() - t0
        exact = canon = key_n = key_ok = 0
        cer_sum = 0.0
        probs, corrs = [], []
        for p, r in zip(preds, recs):
            gt = r["text"].strip()
            ok = p.text == gt
            exact += int(ok)
            canon += int(norm_figure_canonical(p.text) == norm_figure_canonical(gt))
            cer_sum += cer(p.text, gt)
            if r.get("is_key"):
                key_n += 1
                key_ok += int(ok)
            probs.append(p.confidence)
            corrs.append(1.0 if ok else 0.0)
        results["diga_cell"] = {
            "exact_acc": round(exact / max(1, len(recs)), 4),
            "canon_acc": round(canon / max(1, len(recs)), 4),
            "cer": round(cer_sum / max(1, len(recs)), 4),
            "key_exact_acc": round(key_ok / max(1, key_n), 4),
            "ece": round(expected_calibration_error(np.array(probs), np.array(corrs)), 4),
            "cells_per_sec": round(len(recs) / max(0.01, dt), 1),
        }
    return results


def _ssim_gray(a: np.ndarray, b: np.ndarray) -> float:
    import cv2

    ga = cv2.cvtColor((a * 255.0).clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    gb = cv2.cvtColor((b * 255.0).clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    c1, c2 = 0.01**2, 0.03**2
    ma = cv2.GaussianBlur(ga, (11, 11), 1.5)
    mb = cv2.GaussianBlur(gb, (11, 11), 1.5)
    sa = cv2.GaussianBlur(ga * ga, (11, 11), 1.5) - ma * ma
    sb = cv2.GaussianBlur(gb * gb, (11, 11), 1.5) - mb * mb
    sab = cv2.GaussianBlur(ga * gb, (11, 11), 1.5) - ma * mb
    return float(np.mean(((2 * ma * mb + c1) * (2 * sab + c2)) / ((ma * ma + mb * mb + c1) * (sa + sb + c2) + 1e-6)))


def benchmark_restoration_quality(
    bench_dir: Path,
    restore_ckpt: Path | None = None,
    limit: int = 24,
    use_gpu_lock: bool = True,
) -> dict[str, float]:
    """Measure PSNR & SSIM improvement of DigaRestoreNet on held-out phone_aligned scans."""
    items = _load_bench_items(bench_dir, limit)
    psnr_in, psnr_out = [], []
    ssim_in, ssim_out = [], []
    resolved_restore_ckpt = restore_ckpt if restore_ckpt is not None else (models_dir() / "diga_restore" / "best.pt")
    with _gpu_slot_lock(use_gpu_lock):
        restorer = DigaRestorer(checkpoint=resolved_restore_ckpt)
        t0 = time.time()
        for idir, _ in items:
            clean = np.array(Image.open(idir / "clean.png").convert("RGB"), dtype=np.float32) / 255.0
            deg_im = Image.open(idir / "phone_aligned.png").convert("RGB")
            deg = np.array(deg_im, dtype=np.float32) / 255.0
            rest_im, _ = restorer.restore_image(deg_im, force=True, rectify=False)
            rest = np.array(rest_im, dtype=np.float32) / 255.0
            mse_in = float(np.mean((deg - clean) ** 2))
            mse_out = float(np.mean((rest - clean) ** 2))
            psnr_in.append(10.0 * np.log10(1.0 / max(1e-8, mse_in)))
            psnr_out.append(10.0 * np.log10(1.0 / max(1e-8, mse_out)))
            ssim_in.append(_ssim_gray(deg, clean))
            ssim_out.append(_ssim_gray(rest, clean))
        dt = time.time() - t0
    return {
        "n_pages": len(items),
        "psnr_degraded_db": round(float(np.mean(psnr_in)), 2),
        "psnr_restored_db": round(float(np.mean(psnr_out)), 2),
        "psnr_gain_db": round(float(np.mean(psnr_out) - np.mean(psnr_in)), 2),
        "ssim_degraded": round(float(np.mean(ssim_in)), 4),
        "ssim_restored": round(float(np.mean(ssim_out)), 4),
        "ssim_gain": round(float(np.mean(ssim_out) - np.mean(ssim_in)), 4),
        "sec_per_page": round(dt / max(1, len(items)), 3),
    }


_LOWER_IS_BETTER = frozenset({"label_cer", "row_shift_rate", "cer", "ece", "mean_sec", "sec_per_page", "failures"})
_COUNT_KEYS = frozenset({"n_gt_cells", "n_gt_figures", "n_tables", "n_cells", "n_pages", "disagreements_total"})
_DEC2_KEYS = frozenset({"mean_sec", "sec_per_page", "psnr_degraded_db", "psnr_restored_db", "psnr_gain_db", "cells_per_sec"})
_BOOK_SUMMARY_METRICS = ("cell_canon_acc", "figure_canon_acc", "pos_strict_acc", "box_iou")


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _metric_status(name: str, delta: float, eps: float = 1e-6) -> str:
    leaf = name.rsplit(".", 1)[-1]
    if leaf in _COUNT_KEYS:
        return "info"
    if abs(delta) <= eps:
        return "unchanged"
    if leaf in _LOWER_IS_BETTER:
        return "improved" if delta < 0 else "regressed"
    return "improved" if delta > 0 else "regressed"


def _extract_comparable_metrics(res: dict[str, Any]) -> dict[str, float]:
    """Flatten a benchmark result dict into comparable scalar metrics."""
    out: dict[str, float] = {}
    overall = res.get("overall")
    if isinstance(overall, dict):
        if any(isinstance(v, dict) for v in overall.values()):
            for fam, sub in overall.items():
                if isinstance(sub, dict):
                    for k, v in sub.items():
                        if _is_num(v):
                            out[f"{fam}.{k}"] = float(v)
        else:
            for k, v in overall.items():
                if _is_num(v):
                    out[k] = float(v)
            for top_k in ("mean_sec", "failures", "n_tables", "disagreements_total"):
                if top_k in res and _is_num(res[top_k]):
                    out[top_k] = float(res[top_k])
        return out

    if isinstance(res.get("diga_cell"), dict) or isinstance(res.get("rapidocr"), dict):
        for sec in ("diga_cell", "rapidocr"):
            sub = res.get(sec)
            if isinstance(sub, dict):
                for k, v in sub.items():
                    if _is_num(v):
                        out[f"{sec}.{k}"] = float(v)
        if "n_cells" in res and _is_num(res["n_cells"]):
            out["n_cells"] = float(res["n_cells"])
        return out

    for k, v in res.items():
        if _is_num(v):
            out[k] = float(v)
    return out


def compare_with_baseline(
    current: dict[str, Any],
    baseline_data: dict[str, Any],
    key: str,
) -> dict[str, Any]:
    """Compute exact metric deltas between current run and a saved baseline JSON."""
    if not isinstance(baseline_data, dict):
        return {"found": False, "key": key, "available_keys": []}

    if key in baseline_data and isinstance(baseline_data[key], dict):
        base = baseline_data[key]
    elif any(k in baseline_data for k in ("overall", "diga_cell", "psnr_restored_db")):
        base = baseline_data
    else:
        return {"found": False, "key": key, "available_keys": sorted(baseline_data.keys())}

    cur_m = _extract_comparable_metrics(current)
    base_m = _extract_comparable_metrics(base)

    deltas: dict[str, dict[str, Any]] = {}
    improved: list[str] = []
    regressed: list[str] = []
    unchanged: list[str] = []

    for name, cur_val in cur_m.items():
        if name not in base_m:
            continue
        base_val = base_m[name]
        delta = cur_val - base_val
        status = _metric_status(name, delta)
        deltas[name] = {
            "baseline": base_val,
            "current": cur_val,
            "delta": round(delta, 6),
            "status": status,
        }
        if status == "improved":
            improved.append(name)
        elif status == "regressed":
            regressed.append(name)
        elif status == "unchanged":
            unchanged.append(name)

    by_book: dict[str, dict[str, dict[str, float]]] = {}
    cur_books = current.get("by_book")
    base_books = base.get("by_book")
    if isinstance(cur_books, dict) and isinstance(base_books, dict):
        for slug in sorted(set(cur_books.keys()) & set(base_books.keys())):
            cb = cur_books[slug]
            bb = base_books[slug]
            if not (isinstance(cb, dict) and isinstance(bb, dict)):
                continue
            bdiff: dict[str, dict[str, float]] = {}
            for m in _BOOK_SUMMARY_METRICS:
                if m in cb and m in bb and _is_num(cb[m]) and _is_num(bb[m]):
                    cv = float(cb[m])
                    bv = float(bb[m])
                    bdiff[m] = {"baseline": bv, "current": cv, "delta": round(cv - bv, 6)}
            if bdiff:
                by_book[slug] = bdiff

    return {
        "found": True,
        "key": key,
        "deltas": deltas,
        "by_book": by_book,
        "improved": improved,
        "regressed": regressed,
        "unchanged": unchanged,
    }


def _fmt_val(name: str, val: float, signed: bool = False) -> str:
    leaf = name.rsplit(".", 1)[-1]
    if leaf in _COUNT_KEYS:
        return f"{int(round(val)):+d}" if signed else f"{int(round(val))}"
    if leaf in _DEC2_KEYS:
        return f"{val:+.2f}" if signed else f"{val:.2f}"
    return f"{val:+.4f}" if signed else f"{val:.4f}"


def format_baseline_comparison(diff: dict[str, Any], baseline_path: Path | None = None) -> str:
    """Format a promotion-gating delta table against a baseline benchmark run."""
    key = diff.get("key", "")
    src = f" vs {baseline_path}" if baseline_path else ""
    if not diff.get("found"):
        avail = ", ".join(diff.get("available_keys") or []) or "(none)"
        return f"=== BASELINE COMPARISON [{key}]{src} ===\nKey '{key}' not found in baseline (available: {avail})"

    lines = [f"=== BASELINE COMPARISON [{key}]{src} ==="]
    deltas = diff.get("deltas") or {}
    if not deltas:
        lines.append("No overlapping scalar metrics found.")
        return "\n".join(lines)

    w = max(len("metric"), max(len(k) for k in deltas))
    lines.append(f"{'metric':<{w}}  {'baseline':>10}  {'current':>10}  {'delta':>10}  status")
    lines.append("-" * (w + 46))
    for name, row in deltas.items():
        b_s = _fmt_val(name, row["baseline"])
        c_s = _fmt_val(name, row["current"])
        d_s = _fmt_val(name, row["delta"], signed=True)
        lines.append(f"{name:<{w}}  {b_s:>10}  {c_s:>10}  {d_s:>10}  {row['status']}")

    by_book = diff.get("by_book") or {}
    if by_book:
        lines.append("")
        lines.append("Per-book deltas (current [delta]):")
        bw = max(len(s) for s in by_book)
        for slug, metrics in by_book.items():
            parts = []
            for m, short in (
                ("cell_canon_acc", "cell"),
                ("figure_canon_acc", "fig"),
                ("pos_strict_acc", "pos"),
                ("box_iou", "iou"),
            ):
                if m in metrics:
                    parts.append(f"{short}={metrics[m]['current']:.4f} ({metrics[m]['delta']:+.4f})")
            if parts:
                lines.append(f"  {slug:<{bw}}  " + "  ".join(parts))

    imp = diff.get("improved") or []
    reg = diff.get("regressed") or []
    unc = diff.get("unchanged") or []
    summary = f"Summary: {len(imp)} improved, {len(reg)} regressed, {len(unc)} unchanged"
    if reg:
        summary += f" | regressions: {', '.join(reg)}"
    lines.append(summary)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    default_data = data_dir()
    ap = argparse.ArgumentParser(
        description="Head-to-head held-out benchmark for DigaSuite, DigaVLM, DigaCellNet, and DigaRestoreNet."
    )
    ap.add_argument(
        "--bench-dir",
        type=Path,
        default=default_data / "benchmark_test",
        help="Held-out benchmark directory (default: $DIGA_DATA_DIR/benchmark_test or <repo>/data/benchmark_test)",
    )
    ap.add_argument(
        "--cell-test-dir",
        type=Path,
        default=default_data / "cell_crops" / "test",
        help="Held-out cell-crop test directory (default: $DIGA_DATA_DIR/cell_crops/test or <repo>/data/cell_crops/test)",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=_repo_root() / "runs" / "benchmark_results.json",
        help="Output JSON path (default: <repo>/runs/benchmark_results.json)",
    )
    ap.add_argument("--mode", required=True)
    ap.add_argument("--condition", default="clean")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument(
        "--vlm-adapter",
        type=Path,
        default=None,
        help="Optional DigaVLM merged/adapter dir (default: resolved from models_dir()/diga_vlm)",
    )
    ap.add_argument(
        "--cell-ckpt",
        type=Path,
        default=None,
        help="Optional DigaCellNet checkpoint (default: models_dir()/diga_cell/best.pt)",
    )
    ap.add_argument(
        "--restore-ckpt",
        type=Path,
        default=None,
        help="Optional DigaRestoreNet checkpoint (default: models_dir()/diga_restore/best.pt)",
    )
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--no-gpu-lock", action="store_true")
    ap.add_argument(
        "--compare-baseline",
        type=Path,
        default=None,
        help="Optional baseline benchmark JSON to diff against for promotion gating",
    )
    ap.add_argument(
        "--paddle-python",
        default=os.environ.get("DIGA_PADDLE_PYTHON", ""),
        help="Python executable for external paddle-vl reader (or set DIGA_PADDLE_PYTHON)",
    )
    ap.add_argument(
        "--paddle-script",
        default=os.environ.get("DIGA_PADDLE_READER", ""),
        help="Reader script path for external paddle-vl benchmark (or set DIGA_PADDLE_READER)",
    )
    ap.add_argument(
        "--hunyuan-python",
        default=os.environ.get("DIGA_HUNYUAN_PYTHON", ""),
        help="Python executable for external hunyuan reader (or set DIGA_HUNYUAN_PYTHON)",
    )
    ap.add_argument(
        "--hunyuan-script",
        default=os.environ.get("DIGA_HUNYUAN_READER", ""),
        help="Reader script path for external hunyuan benchmark (or set DIGA_HUNYUAN_READER)",
    )
    args = ap.parse_args(argv)

    baseline_data: dict[str, Any] | None = None
    if args.compare_baseline is not None:
        if not args.compare_baseline.exists():
            raise FileNotFoundError(f"Baseline benchmark JSON not found: {args.compare_baseline}")
        baseline_data = json.loads(args.compare_baseline.read_text(encoding="utf-8"))

    use_lock = not args.no_gpu_lock
    args.out.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}

    if args.mode == "legacy-recorded":
        res = score_recorded_legacy_vlm(args.bench_dir, limit=args.limit)
    elif args.mode == "paddle-vl":
        if not args.paddle_python or not args.paddle_script:
            raise ValueError(
                "Mode 'paddle-vl' requires --paddle-python (or DIGA_PADDLE_PYTHON) "
                "and --paddle-script (or DIGA_PADDLE_READER)."
            )
        res = benchmark_external_reader(
            "paddle-vl",
            [args.paddle_python, args.paddle_script, "vl", "{image}"],
            args.bench_dir, args.condition, limit=args.limit or 16, use_gpu_lock=use_lock,
        )
    elif args.mode == "hunyuan":
        if not args.hunyuan_python or not args.hunyuan_script:
            raise ValueError(
                "Mode 'hunyuan' requires --hunyuan-python (or DIGA_HUNYUAN_PYTHON) "
                "and --hunyuan-script (or DIGA_HUNYUAN_READER)."
            )
        res = benchmark_external_reader(
            "hunyuan",
            [args.hunyuan_python, args.hunyuan_script, "hunyuan", "{image}"],
            args.bench_dir, args.condition, limit=args.limit or 12, use_gpu_lock=use_lock,
        )
    elif args.mode == "chandra-zeroshot":
        res = benchmark_chandra_zeroshot(
            args.bench_dir, args.condition, limit=args.limit or 16, load_in_4bit=args.load_4bit, use_gpu_lock=use_lock
        )
    elif args.mode in ("diga-vlm", "diga-vlm+restore", "diga-suite"):
        res = benchmark_diga_vlm_or_suite(
            args.mode, args.bench_dir, args.condition,
            vlm_adapter=args.vlm_adapter, cell_ckpt=args.cell_ckpt, restore_ckpt=args.restore_ckpt,
            limit=args.limit, load_in_4bit=args.load_4bit, use_gpu_lock=use_lock,
        )
    elif args.mode == "cells":
        res = benchmark_cells_head_to_head(
            args.cell_test_dir, args.cell_ckpt, condition=args.condition, limit=args.limit or 2000, use_gpu_lock=use_lock
        )
    elif args.mode == "restore-psnr":
        res = benchmark_restoration_quality(
            args.bench_dir, args.restore_ckpt, limit=args.limit or 24, use_gpu_lock=use_lock
        )
    else:
        raise ValueError(f"Unknown mode: {args.mode}")

    key = f"{args.mode}__{args.condition}"
    existing[key] = res
    args.out.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n=== SAVED RESULT [{key}] ===\n{json.dumps(res, indent=2, ensure_ascii=False)}", flush=True)

    if baseline_data is not None:
        diff = compare_with_baseline(res, baseline_data, key)
        print("\n" + format_baseline_comparison(diff, args.compare_baseline), flush=True)


if __name__ == "__main__":
    main()
