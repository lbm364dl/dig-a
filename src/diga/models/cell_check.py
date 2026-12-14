"""Fast drop-in cell verifier & confidence sweeper powered by DigaCellNet.

Replaces both dig-a's legacy PCA-64 3-NN digit-only reader (glyphs.py, which
requires 2,000+ sum-closed digits in the same book first) and slow charconf.py
(24-cell PaddleOCR-VL batches):

- Works zero-shot on page 1 of any unseen historical book (or bad phone photo).
- Reads figures, footnote keys ('2) 451', '^1^ 12'), labels, accents, dashes,
  blanks, and ditto marks ('»', 'Idem.') in ONE GPU batch (~0.4s for 300 cells).
- Returns calibrated cell & per-character probabilities, runner-up characters,
  and a ranked list of suspicious cells where the table disagrees with DigaCell.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
from typing import TYPE_CHECKING, Any

from PIL import Image

if TYPE_CHECKING:
    from .cell_ocr import CellPrediction, DigaCellRecognizer

try:
    from .metrics import norm_figure_canonical
except ModuleNotFoundError:
    _DASH_RE = re.compile(r"^[\s\-_‒–—−~.·…]+$")

    def norm_figure_canonical(val: str) -> str:
        s = " ".join((val or "").strip().split())
        if not s:
            return ""
        if _DASH_RE.match(s):
            return "-"
        return re.sub(r"(?<=\d)\s+(?=\d)", "", s)


_CACHE_SCHEMA = 2
_RECOG_LOCK = threading.Lock()
_CACHED_CELL_RECOG: Any = None
_CACHED_CELL_CKPT: tuple[str, int] | None = None


def _cell_checkpoint_info(checkpoint: Path | str | None = None) -> tuple[str, int]:
    from . import models_dir

    ckpt = Path(checkpoint) if checkpoint else (models_dir() / "diga_cell" / "best.pt")
    try:
        mtime_ns = ckpt.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return str(ckpt), int(mtime_ns)


def _get_cell_recognizer(checkpoint: Path | str | None = None) -> DigaCellRecognizer:
    """Return a process-local cached DigaCellRecognizer, reloading if checkpoint mtime changes."""
    global _CACHED_CELL_RECOG, _CACHED_CELL_CKPT
    from .cell_ocr import DigaCellRecognizer

    ckpt_sig = _cell_checkpoint_info(checkpoint)
    with _RECOG_LOCK:
        if _CACHED_CELL_RECOG is not None and _CACHED_CELL_CKPT == ckpt_sig:
            return _CACHED_CELL_RECOG
        recog = DigaCellRecognizer(checkpoint=Path(ckpt_sig[0]))
        _CACHED_CELL_RECOG = recog
        _CACHED_CELL_CKPT = ckpt_sig
        return recog


def _crop_cell_from_image(
    img: Image.Image,
    box_pm: list[float],
    pad_x_frac: float = 0.10,
    pad_y_frac: float = 0.22,
) -> Image.Image:
    """Single-pass cell crop matching dataset.py padding without double-padding."""
    w, h = img.size
    bw = max(2.0, box_pm[2] - box_pm[0])
    bh = max(3.0, box_pm[3] - box_pm[1])
    pad_x = max(2.5, min(8.0, bw * pad_x_frac))
    pad_y = max(2.0, min(6.0, bh * pad_y_frac))
    x0 = max(0, min(w - 1, int(math.floor(max(0.0, box_pm[0] - pad_x) * w / 1000.0))))
    y0 = max(0, min(h - 1, int(math.floor(max(0.0, box_pm[1] - pad_y) * h / 1000.0))))
    x1 = max(x0 + 1, min(w, int(math.ceil(min(1000.0, box_pm[2] + pad_x) * w / 1000.0))))
    y1 = max(y0 + 1, min(h, int(math.ceil(min(1000.0, box_pm[3] + pad_y) * h / 1000.0))))
    return img.crop((x0, y0, x1, y1))


def _boxes_digest(box_map: dict[tuple[str, str], list[float]]) -> str:
    canonical = [(rid, cid, [round(x, 3) for x in box]) for (rid, cid), box in sorted(box_map.items())]
    return hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def verify_element_cells(
    slug: str,
    page: int,
    element_name: str,
    *,
    recognizer: DigaCellRecognizer | None = None,
    dpi: int = 300,
    min_flag_conf: float = 0.78,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Verify every pinned cell of a dig-a element against DigaCellNet in one batch.

    Returns a summary dict with:
    - ``n_checked``: total pinned cells verified
    - ``n_agree``: cells where DigaCell agrees canonically with the stored table
    - ``disagreements``: ranked list (highest DigaCell confidence first) of cells
      where DigaCell reads something different from the table
    - ``low_confidence``: cells where DigaCell's calibrated confidence < 0.70
    - ``cells``: per-(row, col) detailed prediction + per-char confidences + runner-ups
    """
    from .. import lib, pin as _pin
    from ..element import Element
    from .diga_bridge import render_page_rgb

    ref = lib.Ref(slug, page, element_name)
    el = Element(ref).must_exist()
    st = el.state()
    pin_path = _pin.sidecar_path(el)
    rows_dict = st.get("rows") or {}
    box_map: dict[tuple[str, str], list[float]] = {}

    side = _pin.load(el, st)
    has_valid_pin = bool(
        side is not None
        and not side.get("stale")
        and any(pc.get("box") and len(pc["box"]) == 4 for pc in (side.get("cells") or []))
    )
    if has_valid_pin:
        assert side is not None
        for pc in side.get("cells") or []:
            rid, cid, box = pc.get("row"), pc.get("col"), pc.get("box")
            if not (rid and cid and box and len(box) == 4):
                continue
            rid_s, cid_s = str(rid), str(cid)
            if pc.get("status") == "blank":
                continue
            cur_val = str((rows_dict.get(rid_s) or {}).get(cid_s, "") or "").strip()
            if pc.get("how") == "grid" and not cur_val:
                continue
            box_map[(rid_s, cid_s)] = [float(x) for x in box]
    else:
        # Ignore stale or absent pin.json and fall back to reading_cell_boxes + agent_boxes
        if st.get("base"):
            for (rid, cid), bx in _pin.reading_cell_boxes(el, st).items():
                if bx and len(bx) == 4:
                    box_map[(str(rid), str(cid))] = [float(x) for x in bx]
        for (rid, cid), ev in _pin.agent_boxes(el, st).items():
            bx = ev.get("box")
            if bx and len(bx) == 4:
                box_map[(str(rid), str(cid))] = [float(x) for x in bx]

    if not box_map and not has_valid_pin:
        raise lib.DigaError(
            f"{ref}: no cell boxes found; run `dig-a pin {ref} --from-reading` or `dig-a pin {ref}` first"
        )

    ckpt_str, ckpt_mtime_ns = _cell_checkpoint_info()
    pin_mtime = pin_path.stat().st_mtime_ns if pin_path.exists() else 0
    cache_key = {
        "version": int(st.get("version", 0)),
        "pin_mtime": pin_mtime,
        "boxes_hash": _boxes_digest(box_map),
        "dpi": int(dpi),
        "min_flag_conf": round(float(min_flag_conf), 6),
        "ckpt": [ckpt_str, ckpt_mtime_ns],
    }
    cache_path = lib.cache_dir(slug) / "diga_cell" / f"p{int(page):04d}_{element_name}.json"

    if use_cache and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("schema") == _CACHE_SCHEMA
                and cached.get("key") == cache_key
                and isinstance(cached.get("result"), dict)
            ):
                return cached["result"]
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    coords: list[tuple[str, str, str, list[float]]] = []
    for (rid, cid), box in sorted(box_map.items()):
        if rid not in rows_dict or cid not in rows_dict[rid]:
            continue
        val = str(rows_dict[rid].get(cid, "") or "").strip()
        coords.append((rid, cid, val, box))

    if coords:
        page_img = render_page_rgb(slug, page, dpi=dpi)
        crops = [_crop_cell_from_image(page_img, box, pad_x_frac=0.10, pad_y_frac=0.22) for _, _, _, box in coords]
        recog = recognizer if recognizer is not None else _get_cell_recognizer()
        preds: list[CellPrediction] = recog.predict_batch(crops, batch_size=128)
    else:
        preds = []

    n_agree = 0
    disagreements: list[dict[str, Any]] = []
    low_conf: list[dict[str, Any]] = []
    cell_map: dict[str, dict[str, Any]] = {}

    for (rid, cid, cur_val, box), pred in zip(coords, preds):
        agree = norm_figure_canonical(cur_val) == norm_figure_canonical(pred.text)
        if agree:
            n_agree += 1
        key = f"{rid}/{cid}"
        info = {
            "row": rid,
            "col": cid,
            "table_value": cur_val,
            "diga_cell": pred.text,
            "agree": agree,
            "confidence": pred.confidence,
            "min_char_conf": pred.min_char_conf,
            "char_confs": pred.char_confs,
            "runner_ups": pred.runner_ups,
            "category": pred.category,
            "has_key_prob": pred.has_key_prob,
            "box": [round(x, 1) for x in box],
        }
        cell_map[key] = info
        if not agree and pred.confidence >= min_flag_conf:
            disagreements.append(info)
        if pred.confidence < 0.70:
            low_conf.append(info)

    disagreements.sort(key=lambda d: d["confidence"], reverse=True)
    low_conf.sort(key=lambda d: d["confidence"])

    result = {
        "ref": str(ref),
        "n_checked": len(coords),
        "n_agree": n_agree,
        "agreement_rate": round(n_agree / max(1, len(coords)), 4),
        "n_flagged": len(disagreements),
        "disagreements": disagreements,
        "low_confidence": low_conf,
        "cells": cell_map,
    }

    if use_cache:
        tmp = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps({"schema": _CACHE_SCHEMA, "key": cache_key, "result": result}, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(cache_path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    return result
