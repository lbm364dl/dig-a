"""Custom-trained neural models for faithful extraction of historical scans
and degraded phone-taken document photos inside dig-a.

Components:
- ``degrade``: Physics-based historical scan & phone-photo degradation engine.
- ``format``: Grounded, lossless faithful table/text/cell serialization.
- ``metrics``: Rigorous cell, figure, key, structure, box, and calibration metrics.
- ``restore``: DigaRestoreNet — neural illumination/bleed/ink restorer + deskew.
- ``cell_ocr``: DigaCellNet — independent ConvNeXt+Transformer historical cell recognizer.
- ``vlm_reader``: DigaVLM — fine-tuned grounded faithful document extraction VLM.
- ``suite``: DigaSuite — closed-loop self-verifying multi-model extraction pipeline.
"""
from __future__ import annotations

import os
from pathlib import Path


def models_dir() -> Path:
    """Directory holding trained model weights (override with DIGA_MODELS_DIR)."""
    env = os.environ.get("DIGA_MODELS_DIR")
    if env:
        return Path(env).expanduser()
    # Default: <repo_root>/weights if present, else ~/.cache/dig-a/models
    repo_weights = Path(__file__).resolve().parents[3] / "weights"
    if repo_weights.exists():
        return repo_weights
    return Path.home() / ".cache" / "dig-a" / "models"
