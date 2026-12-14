#!/usr/bin/env python3
"""Monitor Vertex AI training jobs, live progress logs, and GCS artifacts.

Pure stdlib utility for tracking DigaCellNet v2, DigaVLM v2, DigaRestore v2,
and DigaLayoutNet v1 Spot A100 training jobs across regions without requiring
the ML virtualenv.
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import fnmatch
import json
import os
import re
import subprocess
import sys
from typing import Any, Sequence

DEFAULT_PROJECT = os.environ.get("DIGA_GCP_PROJECT", "")
DEFAULT_BUCKET = os.environ.get("DIGA_GCS_BUCKET", "")
DEFAULT_REGIONS = ("europe-west4", "us-central1")
DEFAULT_NAME_PATTERN = "diga-*"

GCS_WEIGHT_TARGETS: tuple[tuple[str, str], ...] = (
    ("diga_cell_v2", "weights/diga_cell_v2"),
    ("diga_vlm_v2", "weights/diga_vlm_v2"),
    ("diga_vlm_v3", "weights/diga_vlm_v3"),
    ("diga_restore_v2", "weights/diga_restore_v2"),
    ("diga_layout_v1", "weights/diga_layout_v1"),
)

GCS_EXPECTED_ARTIFACTS: tuple[str, ...] = (
    "DONE.txt",
    "best.pt",
    "best_adapter/",
    "last_adapter/",
    "train_state.pt",
    "history.json",
)

ACTIVE_JOB_STATES = frozenset(
    {
        "JOB_STATE_QUEUED",
        "JOB_STATE_PENDING",
        "JOB_STATE_RUNNING",
        "JOB_STATE_UPDATING",
        "JOB_STATE_CANCELLING",
    }
)

_STATE_SHORT = {
    "JOB_STATE_QUEUED": "QUEUED",
    "JOB_STATE_PENDING": "PENDING",
    "JOB_STATE_RUNNING": "RUNNING",
    "JOB_STATE_SUCCEEDED": "SUCCEEDED",
    "JOB_STATE_FAILED": "FAILED",
    "JOB_STATE_CANCELLING": "CANCELLING",
    "JOB_STATE_CANCELLED": "CANCELLED",
    "JOB_STATE_PAUSED": "PAUSED",
    "JOB_STATE_EXPIRED": "EXPIRED",
    "JOB_STATE_UPDATING": "UPDATING",
}

# Patterns for container startup noise to drop from training progress logs.
_NOISE_SUBSTRINGS = (
    "pythonjsonlogger",
    "Error in sitecustomize",
    "sitecustomize;",
    "Running pip as the 'root' user",
    "pip's dependency resolver does not currently take into account",
    "TRITON_DEFAULT_FP_FUSION",
    "FP_FUSION_DEFAULT_WARNING",
    "unauthenticated requests to the HF Hub",
    "No running processes found",
    "does not name a directory, bucket, or bucket subdir.",
    "If there is an object with the same path, please add a trailing",
    "slash to specify the directory.",
)

_NOISE_REGEXES = (
    re.compile(r"^\s*[+|][-=+| ]+$"),
    re.compile(r"^\s*\|\s*(GPU|ID|Processes|N/A|\d+\s+NVIDIA|Fan\s+Temp|Memory-Usage)\b"),
    re.compile(r"^\s*\|\s+\|\s+\|\s+Disabled\s*\|$"),
    re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z\s+stdout\s+F\s*$"),
    re.compile(r"^[a-zA-Z0-9_.-]+\s+\d+\.\d+.*requires\s+.*which is incompatible\.$"),
)

# Log metric parsers.
_RE_CELL_EPOCH = re.compile(
    r"\[epoch\s+(?P<epoch>\d+)/(?P<total>\d+)\]\s+"
    r"loss=(?P<loss>[0-9.eE+-]+)\s+"
    r"clean_acc=(?P<clean_acc>[0-9.]+)\s*"
    r"(?:\(canon=(?P<clean_canon>[0-9.]+)(?:,\s*key=(?P<key_acc>[0-9.]+))?\))?\s*"
    r"(?:phone_acc=(?P<phone_acc>[0-9.]+)\s*(?:\(canon=(?P<phone_canon>[0-9.]+)\))?)?"
    r"(?:.*?\((?P<sec>[0-9.]+)s\))?"
)
_RE_CELL_INIT = re.compile(
    r"\[init eval\]\s+"
    r"clean_acc=(?P<clean_acc>[0-9.]+)\s*"
    r"(?:\(canon=(?P<clean_canon>[0-9.]+)(?:,\s*key=(?P<key_acc>[0-9.]+))?\))?\s*"
    r"(?:phone_acc=(?P<phone_acc>[0-9.]+)\s*(?:\(canon=(?P<phone_canon>[0-9.]+)\))?)?"
    r"(?:\s*combined=(?P<combined>[0-9.]+))?"
)
_RE_CELL_FINAL = re.compile(
    r"FINAL CALIBRATED VAL:\s+clean=(?P<clean>\{.*?\})\s+phone=(?P<phone>\{.*\})"
)
_RE_VLM_STEP = re.compile(
    r"\[ep\s+(?P<epoch>\d+)\s+upd\s+(?P<step>\d+)/(?P<total_steps>\d+)\]\s+"
    r"loss=(?P<loss>[0-9.eE+-]+)"
    r"(?:\s+lr=(?P<lr>[0-9.eE+-]+))?"
    r"(?:\s+used=(?P<used>\d+))?"
    r"(?:\s+skip=(?P<skip>\d+))?"
    r"(?:\s*\((?P<elapsed>[0-9.]+)s\))?"
)
_RE_VLM_INIT = re.compile(r"\[INIT EVAL\]\s+val_loss=(?P<val_loss>[0-9.eE+-]+)")
_RE_VLM_EPOCH = re.compile(r"\[EPOCH\s+(?P<epoch>\d+)/(?P<total>\d+)\]\s+(?P<payload>\{.*\})")
_RE_VLM_RESUME = re.compile(
    r"Resumed Spot state.*?start_epoch=(?P<epoch>\d+)\s+resume_step_i=(?P<step_i>\d+)\s+"
    r"global_update=(?P<upd>\d+)\s+best_val_loss=(?P<val_loss>[0-9.eE+-]+|inf)"
)
_RE_RESTORE_EPOCH = re.compile(
    r"\[(?P<tag>epoch|init)\s+(?P<epoch>\d+)/(?P<total>\d+)\]\s+(?P<payload>\{.*\})"
)
_RE_LAYOUT_EPOCH = re.compile(
    r"\[epoch\s+(?P<epoch>\d+)/(?P<total>\d+)\]\s+"
    r"loss=(?P<loss>[0-9.eE+-]+)\s+"
    r"map5=(?P<map5>[0-9.]+)\s+"
    r"table_f1=(?P<table_f1>[0-9.]+)\s+"
    r"multi_split=(?P<multi_split>[0-9.]+)\s+"
    r"line_f1=(?P<line_f1>[0-9.]+)"
    r"(?:\s*\((?P<sec>[0-9.]+)s\))?"
)
_RE_GENERIC_CER = re.compile(r"\b(?:label_)?cer=(?P<cer>[0-9.]+)\b")
_RE_GENERIC_CHAR_ACC = re.compile(r"\bchar_acc=(?P<char_acc>[0-9.]+)\b")
_RE_GENERIC_EXACT = re.compile(r"\b(?:val_exact|exact_acc)=(?P<exact>[0-9.]+)\b")
_RE_GENERIC_VAL_LOSS = re.compile(r"\bval_loss=(?P<val_loss>[0-9.eE+-]+)\b")
_RE_CHECKPOINT = re.compile(
    r"(SYNCING FINAL ARTIFACTS|Copying\s+file://|Uploading\s+.*gs://|"
    r"TRAINING_COMPLETE|seeded best_adapter|Saved checkpoint|"
    r"Resuming adapter weights|Resuming DigaLayoutNet|Warm-started DigaLayoutNet|"
    r"Resumed Spot state|gsutil.*(?:rsync|cp).*gs://\S+/(?:weights|DONE\.txt))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LogEntry:
    timestamp: str
    text: str


@dataclass(frozen=True)
class ProgressSnapshot:
    model_kind: str = "unknown"
    phase: str = "unknown"
    epoch: int | None = None
    total_epochs: int | None = None
    step: int | None = None
    total_steps: int | None = None
    train_loss: float | None = None
    val_loss: float | None = None
    exact_acc: float | None = None
    phone_exact_acc: float | None = None
    canon_acc: float | None = None
    key_exact_acc: float | None = None
    char_acc: float | None = None
    cer: float | None = None
    psnr_out: float | None = None
    psnr_gain: float | None = None
    map5: float | None = None
    table_f1: float | None = None
    multi_split: float | None = None
    line_f1: float | None = None
    lr: float | None = None
    eta_sec: float | None = None
    last_epoch_sec: float | None = None
    checkpoint_events: list[str] = field(default_factory=list)
    recent_lines: list[str] = field(default_factory=list)
    last_log_time: str | None = None


@dataclass(frozen=True)
class JobStatus:
    job_id: str
    resource_name: str
    display_name: str
    region: str
    state: str
    create_time: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    elapsed_sec: float | None = None
    machine_type: str | None = None
    accelerator: str | None = None
    strategy: str | None = None
    error_message: str | None = None
    progress: ProgressSnapshot | None = None


@dataclass(frozen=True)
class ArtifactInfo:
    name: str
    present: bool
    size_bytes: int | None = None
    updated: str | None = None
    file_count: int = 0
    ready: bool = False


@dataclass(frozen=True)
class GcsDirectoryStatus:
    target: str
    uri: str
    exists: bool
    total_objects: int = 0
    total_bytes: int = 0
    artifacts: dict[str, ArtifactInfo] = field(default_factory=dict)
    error: str | None = None


def _run_cmd(cmd: Sequence[str], *, timeout: int = 45) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _parse_iso_time(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Truncate nanoseconds to microseconds for Python's fromisoformat.
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}:\d{2})?$", s)
    if m:
        base, frac, tz = m.groups()
        frac_s = f".{frac[:6].ljust(6, '0')}" if frac else ""
        tz_s = tz or "+00:00"
        s = f"{base}{frac_s}{tz_s}"
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _extract_job_id(resource_name: str) -> str:
    return resource_name.rstrip("/").rsplit("/", 1)[-1]


def _extract_region(resource_name: str, fallback: str = "") -> str:
    m = re.search(r"/locations/([^/]+)/", resource_name)
    return m.group(1) if m else fallback


def _safe_literal_dict(raw: str) -> dict[str, Any] | None:
    try:
        parsed = ast.literal_eval(raw)
        return parsed if isinstance(parsed, dict) else None
    except (SyntaxError, ValueError):
        return None


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return None if f != f or f in (float("inf"), float("-inf")) else f
    except (TypeError, ValueError):
        return None


def is_noise_log_line(line: str) -> bool:
    """Return True when a container log line is known boilerplate noise."""
    s = line.strip()
    if not s:
        return True
    for needle in _NOISE_SUBSTRINGS:
        if needle in s:
            return True
    for rx in _NOISE_REGEXES:
        if rx.search(s):
            return True
    return False


def extract_log_entries(raw_entries: Sequence[dict[str, Any]]) -> list[LogEntry]:
    """Extract normalized chronological LogEntry items from gcloud logging JSON."""
    entries: list[LogEntry] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        ts = str(item.get("timestamp") or item.get("receiveTimestamp") or "")
        text = item.get("textPayload")
        if text is None:
            jp = item.get("jsonPayload")
            if isinstance(jp, dict):
                text = jp.get("message") or jp.get("msg") or jp.get("text")
                if text is None and jp:
                    text = json.dumps(jp, ensure_ascii=False)
        if text is None:
            continue
        for subline in str(text).splitlines():
            clean = subline.strip()
            if clean and not is_noise_log_line(clean):
                entries.append(LogEntry(timestamp=ts, text=clean))

    # gcloud logging read returns newest-first by default; sort chronologically.
    entries.sort(key=lambda e: e.timestamp)
    return entries


def parse_training_logs(
    entries: Sequence[LogEntry],
    *,
    display_name: str = "",
    max_recent: int = 8,
) -> ProgressSnapshot:
    """Parse cleaned chronological training log entries into a ProgressSnapshot."""
    low_name = display_name.lower()
    if "cell" in low_name:
        model_kind = "cell"
    elif "vlm" in low_name:
        model_kind = "vlm"
    elif "restore" in low_name:
        model_kind = "restore"
    elif "layout" in low_name:
        model_kind = "layout"
    else:
        model_kind = "unknown"

    phase = "unknown"
    epoch: int | None = None
    total_epochs: int | None = None
    step: int | None = None
    total_steps: int | None = None
    train_loss: float | None = None
    val_loss: float | None = None
    exact_acc: float | None = None
    phone_exact_acc: float | None = None
    canon_acc: float | None = None
    key_exact_acc: float | None = None
    char_acc: float | None = None
    cer_val: float | None = None
    psnr_out: float | None = None
    psnr_gain: float | None = None
    map5: float | None = None
    table_f1: float | None = None
    multi_split: float | None = None
    line_f1: float | None = None
    lr: float | None = None
    last_epoch_sec: float | None = None
    eta_sec: float | None = None

    epoch_durations: list[float] = []
    vlm_step_points: list[tuple[int, float]] = []
    checkpoint_events: list[str] = []
    interesting_lines: list[str] = []
    last_log_time: str | None = None

    for entry in entries:
        text = entry.text.strip()
        if not text or is_noise_log_line(text):
            continue
        if entry.timestamp:
            last_log_time = entry.timestamp

        # Lifecycle phase markers
        if "DOWNLOADING CODE & DATA" in text or "DOWNLOADING INIT WEIGHTS" in text:
            phase = "downloading"
            interesting_lines.append(text)
        elif "INSTALLING PYTHON DEPS" in text:
            phase = "installing_deps"
            interesting_lines.append(text)
        elif "LAUNCHING TRAINING" in text:
            phase = "training"
            vlm_step_points.clear()
            interesting_lines.append(text)
        elif "SYNCING FINAL ARTIFACTS" in text:
            phase = "syncing"
            checkpoint_events.append(text)
            interesting_lines.append(text)
        elif "TRAINING_COMPLETE" in text or "Job completed successfully" in text:
            phase = "completed"
            checkpoint_events.append(text)
            interesting_lines.append(text)
        elif "Job cancelled." in text:
            phase = "cancelled"
            interesting_lines.append(text)
            continue
        elif "Job failed." in text:
            phase = "failed"
            interesting_lines.append(text)
            continue

        # Model header hints
        if "DigaCellNet:" in text or "DigaCellNet params:" in text:
            model_kind = "cell"
            if phase in ("unknown", "downloading", "installing_deps"):
                phase = "training"
            interesting_lines.append(text)
            continue
        if "DigaVLM SFT:" in text or "VLM SFT:" in text:
            model_kind = "vlm"
            if phase in ("unknown", "downloading", "installing_deps"):
                phase = "training"
            interesting_lines.append(text)
            continue
        if "DigaRestoreNet:" in text:
            model_kind = "restore"
            if phase in ("unknown", "downloading", "installing_deps"):
                phase = "training"
            interesting_lines.append(text)
            continue
        if "DigaLayoutNet:" in text or "DigaLayoutNet params:" in text:
            model_kind = "layout"
            if phase in ("unknown", "downloading", "installing_deps"):
                phase = "training"
            interesting_lines.append(text)
            continue

        # 1. CellNet epoch progress
        m = _RE_CELL_EPOCH.search(text)
        if m:
            model_kind = "cell"
            phase = "training"
            epoch = int(m.group("epoch"))
            total_epochs = int(m.group("total"))
            train_loss = _to_float(m.group("loss"))
            exact_acc = _to_float(m.group("clean_acc"))
            if m.group("clean_canon"):
                canon_acc = _to_float(m.group("clean_canon"))
            if m.group("key_acc"):
                key_exact_acc = _to_float(m.group("key_acc"))
            if m.group("phone_acc"):
                phone_exact_acc = _to_float(m.group("phone_acc"))
            sec = _to_float(m.group("sec"))
            if sec is not None and sec > 0:
                last_epoch_sec = sec
                epoch_durations.append(sec)
                avg_sec = sum(epoch_durations) / len(epoch_durations)
                eta_sec = max(0.0, (total_epochs - epoch) * avg_sec)
            interesting_lines.append(text)
            continue

        m = _RE_CELL_INIT.search(text)
        if m:
            model_kind = "cell"
            phase = "init_eval"
            epoch = 0
            exact_acc = _to_float(m.group("clean_acc"))
            if m.group("clean_canon"):
                canon_acc = _to_float(m.group("clean_canon"))
            if m.group("key_acc"):
                key_exact_acc = _to_float(m.group("key_acc"))
            if m.group("phone_acc"):
                phone_exact_acc = _to_float(m.group("phone_acc"))
            interesting_lines.append(text)
            continue

        m = _RE_CELL_FINAL.search(text)
        if m:
            model_kind = "cell"
            phase = "completed"
            clean_d = _safe_literal_dict(m.group("clean"))
            phone_d = _safe_literal_dict(m.group("phone"))
            if clean_d:
                if _to_float(clean_d.get("exact_acc")) is not None:
                    exact_acc = _to_float(clean_d.get("exact_acc"))
                if _to_float(clean_d.get("canon_acc")) is not None:
                    canon_acc = _to_float(clean_d.get("canon_acc"))
                if _to_float(clean_d.get("key_exact_acc")) is not None:
                    key_exact_acc = _to_float(clean_d.get("key_exact_acc"))
                cer_val = _to_float(clean_d.get("cer"))
                if cer_val is not None:
                    char_acc = round(max(0.0, 1.0 - cer_val), 5)
            if phone_d and _to_float(phone_d.get("exact_acc")) is not None:
                phone_exact_acc = _to_float(phone_d.get("exact_acc"))
            eta_sec = 0.0
            interesting_lines.append(text)
            continue

        # 2. VLM step / epoch progress
        m = _RE_VLM_STEP.search(text)
        if m:
            model_kind = "vlm"
            phase = "training"
            epoch = int(m.group("epoch"))
            step = int(m.group("step"))
            total_steps = int(m.group("total_steps"))
            train_loss = _to_float(m.group("loss"))
            if m.group("lr"):
                lr = _to_float(m.group("lr"))
            elapsed_s = _to_float(m.group("elapsed"))
            if elapsed_s is not None and elapsed_s > 0:
                vlm_step_points.append((step, elapsed_s))
                remaining = max(0, total_steps - step)
                if len(vlm_step_points) >= 2:
                    s0, t0 = vlm_step_points[0]
                    s1, t1 = vlm_step_points[-1]
                    if s1 > s0 and t1 > t0:
                        eta_sec = round(remaining * (t1 - t0) / (s1 - s0), 1)
                elif step > 0:
                    eta_sec = round(remaining * (elapsed_s / step), 1)
            interesting_lines.append(text)
            continue

        m = _RE_VLM_INIT.search(text)
        if m:
            model_kind = "vlm"
            phase = "init_eval"
            epoch = 0
            val_loss = _to_float(m.group("val_loss"))
            if "seeded best_adapter" in text:
                checkpoint_events.append(text)
            interesting_lines.append(text)
            continue

        m = _RE_VLM_RESUME.search(text)
        if m:
            model_kind = "vlm"
            phase = "training"
            epoch = int(m.group("epoch"))
            step = int(m.group("upd"))
            vl = _to_float(m.group("val_loss"))
            if vl is not None:
                val_loss = vl
            checkpoint_events.append(text)
            interesting_lines.append(text)
            continue

        m = _RE_VLM_EPOCH.search(text)
        if m:
            model_kind = "vlm"
            phase = "training"
            epoch = int(m.group("epoch"))
            total_epochs = int(m.group("total"))
            rec = _safe_literal_dict(m.group("payload"))
            if rec:
                if _to_float(rec.get("train_loss")) is not None:
                    train_loss = _to_float(rec.get("train_loss"))
                if _to_float(rec.get("val_loss")) is not None:
                    val_loss = _to_float(rec.get("val_loss"))
                vgen = rec.get("val_gen")
                if isinstance(vgen, dict):
                    if _to_float(vgen.get("cell_strict_acc")) is not None:
                        exact_acc = _to_float(vgen.get("cell_strict_acc"))
                    if _to_float(vgen.get("cell_canon_acc")) is not None:
                        canon_acc = _to_float(vgen.get("cell_canon_acc"))
                    lcer = _to_float(vgen.get("label_cer"))
                    if lcer is not None:
                        cer_val = lcer
                        char_acc = round(max(0.0, 1.0 - lcer), 5)
                sec = _to_float(rec.get("sec"))
                if sec is not None and sec > 0:
                    last_epoch_sec = sec
                    epoch_durations.append(sec)
                    avg_sec = sum(epoch_durations) / len(epoch_durations)
                    eta_sec = max(0.0, (total_epochs - epoch) * avg_sec)
            interesting_lines.append(text)
            continue

        # 3. RestoreNet epoch / init progress
        m = _RE_RESTORE_EPOCH.search(text)
        if m:
            rec = _safe_literal_dict(m.group("payload"))
            if rec and ("val_psnr_out" in rec or "psnr_gain" in rec):
                model_kind = "restore"
                phase = "init_eval" if m.group("tag") == "init" else "training"
                epoch = int(m.group("epoch"))
                total_epochs = int(m.group("total"))
                if _to_float(rec.get("train_loss")) is not None:
                    train_loss = _to_float(rec.get("train_loss"))
                if _to_float(rec.get("val_loss")) is not None:
                    val_loss = _to_float(rec.get("val_loss"))
                psnr_out = _to_float(rec.get("val_psnr_out"))
                psnr_gain = _to_float(rec.get("psnr_gain"))
                sec = _to_float(rec.get("sec"))
                if sec is not None and sec > 0:
                    last_epoch_sec = sec
                    epoch_durations.append(sec)
                    avg_sec = sum(epoch_durations) / len(epoch_durations)
                    eta_sec = max(0.0, (total_epochs - epoch) * avg_sec)
                interesting_lines.append(text)
                continue

        # 3b. LayoutNet epoch / warm-start init progress
        m = _RE_LAYOUT_EPOCH.search(text)
        if m:
            model_kind = "layout"
            epoch = int(m.group("epoch"))
            total_epochs = int(m.group("total"))
            phase = "init_eval" if epoch == 0 else "training"
            train_loss = _to_float(m.group("loss"))
            map5 = _to_float(m.group("map5"))
            table_f1 = _to_float(m.group("table_f1"))
            multi_split = _to_float(m.group("multi_split"))
            line_f1 = _to_float(m.group("line_f1"))
            sec = _to_float(m.group("sec"))
            if sec is not None and sec > 0:
                last_epoch_sec = sec
                epoch_durations.append(sec)
                avg_sec = sum(epoch_durations) / len(epoch_durations)
                eta_sec = max(0.0, (total_epochs - epoch) * avg_sec)
            interesting_lines.append(text)
            continue

        # 4. Generic fallback metric & checkpoint/error extraction
        matched_generic = False
        mg = _RE_GENERIC_VAL_LOSS.search(text)
        if mg:
            val_loss = _to_float(mg.group("val_loss"))
            matched_generic = True
        mg = _RE_GENERIC_EXACT.search(text)
        if mg:
            exact_acc = _to_float(mg.group("exact"))
            matched_generic = True
        mg = _RE_GENERIC_CER.search(text)
        if mg:
            cer_val = _to_float(mg.group("cer"))
            if cer_val is not None:
                char_acc = round(max(0.0, 1.0 - cer_val), 5)
            matched_generic = True
        mg = _RE_GENERIC_CHAR_ACC.search(text)
        if mg:
            char_acc = _to_float(mg.group("char_acc"))
            matched_generic = True

        if _RE_CHECKPOINT.search(text) and "CommandException" not in text:
            if text not in checkpoint_events:
                checkpoint_events.append(text)
            matched_generic = True

        if matched_generic or any(
            kw in text
            for kw in (
                "Calibrated temperature",
                "Traceback",
                "Error:",
                "Exception",
                "OutOfMemoryError",
                "Job is running",
                "Job failed",
                "Job cancelled",
            )
        ):
            interesting_lines.append(text)

    # Deduplicate consecutive identical recent lines while preserving order.
    dedup_recent: list[str] = []
    for ln in interesting_lines:
        if not dedup_recent or dedup_recent[-1] != ln:
            dedup_recent.append(ln)

    return ProgressSnapshot(
        model_kind=model_kind,
        phase=phase,
        epoch=epoch,
        total_epochs=total_epochs,
        step=step,
        total_steps=total_steps,
        train_loss=train_loss,
        val_loss=val_loss,
        exact_acc=exact_acc,
        phone_exact_acc=phone_exact_acc,
        canon_acc=canon_acc,
        key_exact_acc=key_exact_acc,
        char_acc=char_acc,
        cer=cer_val,
        psnr_out=psnr_out,
        psnr_gain=psnr_gain,
        map5=map5,
        table_f1=table_f1,
        multi_split=multi_split,
        line_f1=line_f1,
        lr=lr,
        eta_sec=round(eta_sec, 1) if eta_sec is not None else None,
        last_epoch_sec=last_epoch_sec,
        checkpoint_events=checkpoint_events[-6:],
        recent_lines=dedup_recent[-max_recent:],
        last_log_time=last_log_time,
    )


def parse_job_record(raw: dict[str, Any], *, region_fallback: str = "", now: datetime | None = None) -> JobStatus:
    """Parse one JSON object from `gcloud ai custom-jobs list/describe` into JobStatus."""
    name = str(raw.get("name") or "")
    job_id = _extract_job_id(name) if name else ""
    region = _extract_region(name, fallback=region_fallback)
    display_name = str(raw.get("displayName") or "")
    state = str(raw.get("state") or "JOB_STATE_UNSPECIFIED")
    create_time = raw.get("createTime")
    start_time = raw.get("startTime")
    end_time = raw.get("endTime")

    ref_now = now or datetime.now(timezone.utc)
    t_start = _parse_iso_time(start_time) or _parse_iso_time(create_time)
    t_end = _parse_iso_time(end_time) or ref_now
    elapsed_sec = round(max(0.0, (t_end - t_start).total_seconds()), 1) if t_start else None

    spec = raw.get("jobSpec") or {}
    pools = spec.get("workerPoolSpecs") or []
    machine_type: str | None = None
    accelerator: str | None = None
    if pools and isinstance(pools[0], dict):
        ms = pools[0].get("machineSpec") or {}
        machine_type = ms.get("machineType")
        acc_type = ms.get("acceleratorType")
        acc_cnt = ms.get("acceleratorCount")
        if acc_type:
            accelerator = f"{acc_cnt}x {acc_type}" if acc_cnt else str(acc_type)
    sched = spec.get("scheduling") or {}
    strategy = sched.get("strategy")
    err = raw.get("error") or {}
    error_message = str(err.get("message")) if isinstance(err, dict) and err.get("message") else None

    return JobStatus(
        job_id=job_id,
        resource_name=name,
        display_name=display_name,
        region=region,
        state=state,
        create_time=create_time,
        start_time=start_time,
        end_time=end_time,
        elapsed_sec=elapsed_sec,
        machine_type=machine_type,
        accelerator=accelerator,
        strategy=strategy,
        error_message=error_message,
    )


def list_vertex_jobs(
    *,
    project: str,
    regions: Sequence[str],
    name_pattern: str = DEFAULT_NAME_PATTERN,
    limit: int = 10,
) -> tuple[list[JobStatus], list[str]]:
    """List Vertex AI custom jobs matching `name_pattern` across regions."""
    errors: list[str] = []

    def _query_region(region: str) -> tuple[list[JobStatus], str | None]:
        cmd = [
            "gcloud",
            "ai",
            "custom-jobs",
            "list",
            f"--project={project}",
            f"--region={region}",
            f"--limit={max(limit * 3, 30)}",
            "--format=json",
            "--quiet",
        ]
        proc = _run_cmd(cmd)
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
            return [], f"{region}: {err_msg}"
        raw_out = proc.stdout.strip()
        if not raw_out:
            return [], None
        try:
            items = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            return [], f"{region}: invalid JSON from gcloud ({exc})"
        out: list[JobStatus] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            job = parse_job_record(item, region_fallback=region)
            if not name_pattern or fnmatch.fnmatch(job.display_name, name_pattern):
                out.append(job)
        return out, None

    all_jobs: list[JobStatus] = []
    with ThreadPoolExecutor(max_workers=max(1, len(regions))) as pool:
        for jobs, err in pool.map(_query_region, regions):
            all_jobs.extend(jobs)
            if err:
                errors.append(err)

    # Sort active jobs first, then newest create_time first within each group.
    active = sorted(
        [j for j in all_jobs if j.state in ACTIVE_JOB_STATES],
        key=lambda j: j.create_time or "",
        reverse=True,
    )
    inactive = sorted(
        [j for j in all_jobs if j.state not in ACTIVE_JOB_STATES],
        key=lambda j: j.create_time or "",
        reverse=True,
    )
    return (active + inactive)[:limit], errors


def describe_vertex_job(
    *,
    project: str,
    job_id: str,
    regions: Sequence[str],
) -> tuple[JobStatus | None, str | None]:
    """Describe an explicit job ID or full Vertex AI resource name."""
    if "/locations/" in job_id:
        region = _extract_region(job_id)
        candidate_regions = [region] if region else list(regions)
    else:
        candidate_regions = list(regions)

    last_err: str | None = None
    for region in candidate_regions:
        cmd = [
            "gcloud",
            "ai",
            "custom-jobs",
            "describe",
            job_id,
            f"--project={project}",
            f"--region={region}",
            "--format=json",
            "--quiet",
        ]
        proc = _run_cmd(cmd)
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                raw = json.loads(proc.stdout)
                if isinstance(raw, dict):
                    return parse_job_record(raw, region_fallback=region), None
            except json.JSONDecodeError as exc:
                last_err = f"{region}: invalid JSON ({exc})"
        else:
            last_err = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
    return None, last_err


def fetch_job_logs(
    *,
    project: str,
    job_id: str,
    display_name: str = "",
    limit: int = 200,
) -> tuple[ProgressSnapshot, str | None]:
    """Fetch and parse recent Cloud Logging entries for a Vertex AI custom job."""
    clean_id = _extract_job_id(job_id)
    log_filter = f'resource.type="ml_job" AND resource.labels.job_id="{clean_id}"'
    cmd = [
        "gcloud",
        "logging",
        "read",
        log_filter,
        f"--project={project}",
        f"--limit={limit}",
        "--format=json",
        "--quiet",
    ]
    proc = _run_cmd(cmd, timeout=60)
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        return ProgressSnapshot(), err_msg

    raw_out = proc.stdout.strip()
    if not raw_out:
        return ProgressSnapshot(), None
    try:
        raw_entries = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        return ProgressSnapshot(), f"invalid logging JSON ({exc})"

    entries = extract_log_entries(raw_entries if isinstance(raw_entries, list) else [])
    return parse_training_logs(entries, display_name=display_name), None


def parse_gcs_ls_json(
    raw_items: Sequence[dict[str, Any]],
    *,
    target: str,
    prefix_uri: str,
    expected_artifacts: Sequence[str] = GCS_EXPECTED_ARTIFACTS,
) -> GcsDirectoryStatus:
    """Summarize `gcloud storage ls -r --json` items into artifact readiness flags."""
    norm_prefix = prefix_uri.rstrip("/") + "/"
    rel_objects: dict[str, tuple[int, str | None]] = {}
    rel_prefixes: set[str] = set()

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "")
        # Strip GCS object generation suffix (#123456).
        base_url = url.split("#", 1)[0]
        if not base_url.startswith(norm_prefix):
            continue
        rel = base_url[len(norm_prefix) :]
        if not rel:
            continue
        kind = item.get("type")
        if kind == "prefix" or rel.endswith("/"):
            rel_prefixes.add(rel.rstrip("/") + "/")
        else:
            meta = item.get("metadata") or {}
            size = int(meta.get("size") or 0) if str(meta.get("size") or "").isdigit() else 0
            updated = meta.get("updated") or meta.get("timeCreated")
            rel_objects[rel] = (size, str(updated) if updated else None)

    artifacts: dict[str, ArtifactInfo] = {}
    for expected in expected_artifacts:
        if expected.endswith("/"):
            dir_prefix = expected
            sub_files = [(k, v) for k, v in rel_objects.items() if k.startswith(dir_prefix)]
            present = (dir_prefix in rel_prefixes) or bool(sub_files)
            total_sz = sum(v[0] for _, v in sub_files) if sub_files else None
            latest_upd = max((v[1] for _, v in sub_files if v[1]), default=None)
            adapter_file = f"{dir_prefix}adapter_model.safetensors"
            ready = (adapter_file in rel_objects and rel_objects[adapter_file][0] > 0) or (
                present and not expected.endswith("_adapter/")
            )
            artifacts[expected] = ArtifactInfo(
                name=expected,
                present=present,
                size_bytes=total_sz,
                updated=latest_upd,
                file_count=len(sub_files),
                ready=ready,
            )
        else:
            if expected in rel_objects:
                sz, upd = rel_objects[expected]
                artifacts[expected] = ArtifactInfo(
                    name=expected,
                    present=True,
                    size_bytes=sz,
                    updated=upd,
                    file_count=1,
                    ready=True,
                )
            else:
                artifacts[expected] = ArtifactInfo(name=expected, present=False)

    return GcsDirectoryStatus(
        target=target,
        uri=norm_prefix,
        exists=bool(rel_objects or rel_prefixes),
        total_objects=len(rel_objects),
        total_bytes=sum(sz for sz, _ in rel_objects.values()),
        artifacts=artifacts,
        error=None,
    )


def check_gcs_directory(
    *,
    project: str,
    bucket: str,
    target: str,
    rel_dir: str,
    expected_artifacts: Sequence[str] = GCS_EXPECTED_ARTIFACTS,
) -> GcsDirectoryStatus:
    """Check a single GCS weights output directory for expected checkpoints."""
    prefix_uri = f"{bucket.rstrip('/')}/{rel_dir.strip('/')}/"
    cmd = [
        "gcloud",
        "storage",
        "ls",
        "-r",
        "--json",
        f"--project={project}",
        prefix_uri,
    ]
    proc = _run_cmd(cmd, timeout=45)
    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout).strip()
        if "matched no objects" in err_text.lower() or "not found" in err_text.lower():
            return parse_gcs_ls_json(
                [], target=target, prefix_uri=prefix_uri, expected_artifacts=expected_artifacts
            )
        empty = parse_gcs_ls_json(
            [], target=target, prefix_uri=prefix_uri, expected_artifacts=expected_artifacts
        )
        return GcsDirectoryStatus(
            target=empty.target,
            uri=empty.uri,
            exists=False,
            artifacts=empty.artifacts,
            error=err_text or f"exit {proc.returncode}",
        )

    raw_out = proc.stdout.strip()
    if not raw_out:
        return parse_gcs_ls_json(
            [], target=target, prefix_uri=prefix_uri, expected_artifacts=expected_artifacts
        )
    try:
        items = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        empty = parse_gcs_ls_json(
            [], target=target, prefix_uri=prefix_uri, expected_artifacts=expected_artifacts
        )
        return GcsDirectoryStatus(
            target=empty.target,
            uri=empty.uri,
            exists=False,
            artifacts=empty.artifacts,
            error=f"invalid GCS JSON ({exc})",
        )
    return parse_gcs_ls_json(
        items if isinstance(items, list) else [],
        target=target,
        prefix_uri=prefix_uri,
        expected_artifacts=expected_artifacts,
    )


def check_all_gcs_outputs(
    *,
    project: str,
    bucket: str,
    targets: Sequence[tuple[str, str]] = GCS_WEIGHT_TARGETS,
) -> list[GcsDirectoryStatus]:
    """Check all configured v2 weights directories in parallel."""
    with ThreadPoolExecutor(max_workers=max(1, len(targets))) as pool:
        futs = [
            pool.submit(
                check_gcs_directory,
                project=project,
                bucket=bucket,
                target=name,
                rel_dir=rel,
            )
            for name, rel in targets
        ]
        return [f.result() for f in futs]


def _fmt_duration(sec: float | None) -> str:
    if sec is None:
        return "-"
    s = int(round(max(0.0, sec)))
    if s < 60:
        return f"{s}s"
    m, rem = divmod(s, 60)
    if m < 60:
        return f"{m}m{rem:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def _fmt_bytes(num: int | None) -> str:
    if num is None:
        return "-"
    val = float(num)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if val < 1024.0 or unit == "GiB":
            return f"{int(val)}{unit}" if unit == "B" else f"{val:.1f}{unit}"
        val /= 1024.0
    return f"{num}B"


def _fmt_progress_compact(p: ProgressSnapshot | None, *, active: bool = True) -> str:
    if p is None:
        return "-"
    parts: list[str] = []
    if p.epoch is not None and p.total_epochs is not None:
        parts.append(f"ep {p.epoch}/{p.total_epochs}")
    elif p.epoch is not None:
        parts.append(f"ep {p.epoch}")
    if p.step is not None and p.total_steps is not None:
        parts.append(f"upd {p.step}/{p.total_steps}")
    elif p.step is not None:
        parts.append(f"upd {p.step}")
    if p.train_loss is not None:
        parts.append(f"loss={p.train_loss:.4f}")
    if p.val_loss is not None:
        parts.append(f"val={p.val_loss:.4f}")
    if p.exact_acc is not None:
        parts.append(f"exact={p.exact_acc:.4f}")
    if p.phone_exact_acc is not None:
        parts.append(f"phone={p.phone_exact_acc:.4f}")
    if p.cer is not None:
        parts.append(f"cer={p.cer:.4f}")
    if p.psnr_out is not None:
        parts.append(f"psnr={p.psnr_out:.2f}dB")
    if p.map5 is not None:
        parts.append(f"map5={p.map5:.4f}")
    if p.table_f1 is not None:
        parts.append(f"table_f1={p.table_f1:.4f}")
    if p.multi_split is not None:
        parts.append(f"multi_split={p.multi_split:.4f}")
    if p.line_f1 is not None:
        parts.append(f"line_f1={p.line_f1:.4f}")
    if active and p.eta_sec is not None and p.phase not in ("completed", "cancelled", "failed"):
        parts.append(f"ETA {_fmt_duration(p.eta_sec)}")
    if not parts:
        return f"phase={p.phase}"
    return " ".join(parts)


def format_human_report(report: dict[str, Any]) -> str:
    """Render a clean human-readable status table for jobs, logs, and GCS outputs."""
    lines: list[str] = []
    lines.append(
        f"Vertex AI Monitor | project={report['project']} | "
        f"regions={','.join(report['regions'])} | bucket={report['bucket']}"
    )
    lines.append("")

    jobs: list[dict[str, Any]] = report.get("jobs") or []
    lines.append(f"=== VERTEX AI JOBS ({len(jobs)}) ===")
    if not jobs:
        lines.append("  (no matching jobs found)")
    else:
        headers = ("JOB_ID", "DISPLAY_NAME", "REGION", "STATE", "GPU", "ELAPSED", "PROGRESS")
        rows: list[tuple[str, ...]] = []
        for j in jobs:
            state_short = _STATE_SHORT.get(j["state"], j["state"])
            prog_dict = j.get("progress")
            prog_str = "-"
            if isinstance(prog_dict, dict):
                prog_str = _fmt_progress_compact(
                    ProgressSnapshot(**prog_dict),
                    active=j["state"] in ACTIVE_JOB_STATES,
                )
            rows.append(
                (
                    str(j["job_id"]),
                    str(j["display_name"]),
                    str(j["region"]),
                    state_short,
                    str(j.get("accelerator") or j.get("machine_type") or "-"),
                    _fmt_duration(j.get("elapsed_sec")),
                    prog_str,
                )
            )
        widths = [max(len(headers[i]), max(len(r[i]) for r in rows)) for i in range(len(headers))]
        lines.append("  " + "  ".join(f"{headers[i]:<{widths[i]}}" for i in range(len(headers))))
        lines.append("  " + "  ".join("-" * w for w in widths))
        for r in rows:
            lines.append("  " + "  ".join(f"{r[i]:<{widths[i]}}" for i in range(len(headers))))

    # Detailed recent training progress for jobs that had logs fetched
    jobs_with_logs = [j for j in jobs if isinstance(j.get("progress"), dict)]
    if jobs_with_logs:
        lines.append("")
        lines.append("=== TRAINING PROGRESS LOGS ===")
        for j in jobs_with_logs:
            p = j["progress"]
            state_short = _STATE_SHORT.get(j["state"], j["state"])
            lines.append(
                f"  [{j['display_name']} | id={j['job_id']} | {j['region']} | {state_short} | phase={p['phase']}]"
            )
            recent = p.get("recent_lines") or []
            if recent:
                for ln in recent[-6:]:
                    lines.append(f"    {ln}")
            else:
                lines.append("    (no training progress lines yet)")
            ckpts = p.get("checkpoint_events") or []
            if ckpts:
                lines.append(f"    checkpoints: {ckpts[-1]}")

    gcs_dirs: list[dict[str, Any]] = report.get("gcs_outputs") or []
    if gcs_dirs:
        lines.append("")
        lines.append("=== GCS WEIGHT ARTIFACTS ===")
        g_headers = ("TARGET", *GCS_EXPECTED_ARTIFACTS, "OBJECTS")
        g_rows: list[tuple[str, ...]] = []
        for g in gcs_dirs:
            cells = [g["target"]]
            arts = g.get("artifacts") or {}
            for art_name in GCS_EXPECTED_ARTIFACTS:
                info = arts.get(art_name) or {}
                if not info.get("present"):
                    cells.append("-")
                elif art_name.endswith("/"):
                    tag = "OK" if info.get("ready") else "DIR"
                    cells.append(f"{tag}({info.get('file_count', 0)})")
                else:
                    cells.append(_fmt_bytes(info.get("size_bytes")))
            if g.get("error"):
                cells.append(f"ERR: {g['error'][:40]}")
            else:
                cells.append(f"{g['total_objects']} ({_fmt_bytes(g['total_bytes'])})")
            g_rows.append(tuple(cells))
        g_widths = [
            max(len(g_headers[i]), max(len(r[i]) for r in g_rows)) for i in range(len(g_headers))
        ]
        lines.append("  " + "  ".join(f"{g_headers[i]:<{g_widths[i]}}" for i in range(len(g_headers))))
        lines.append("  " + "  ".join("-" * w for w in g_widths))
        for r in g_rows:
            lines.append("  " + "  ".join(f"{r[i]:<{g_widths[i]}}" for i in range(len(g_headers))))

    errors: list[str] = report.get("errors") or []
    if errors:
        lines.append("")
        lines.append("=== WARNINGS / ERRORS ===")
        for err in errors:
            lines.append(f"  - {err}")

    return "\n".join(lines)


def collect_status(
    *,
    project: str,
    bucket: str,
    regions: Sequence[str],
    name_pattern: str = DEFAULT_NAME_PATTERN,
    limit: int = 10,
    job_id: str | None = None,
    log_limit: int = 200,
    logs_for_recent: int = 3,
    skip_gcs: bool = False,
) -> dict[str, Any]:
    """Collect full Vertex AI job, progress log, and GCS output status."""
    errors: list[str] = []
    jobs: list[JobStatus] = []

    if job_id:
        described, err = describe_vertex_job(project=project, job_id=job_id, regions=regions)
        if described is not None:
            jobs = [described]
        else:
            if err:
                errors.append(f"describe {job_id}: {err}")
            jobs = [
                JobStatus(
                    job_id=_extract_job_id(job_id),
                    resource_name=job_id,
                    display_name=job_id,
                    region=_extract_region(job_id, fallback=regions[0] if regions else ""),
                    state="JOB_STATE_UNSPECIFIED",
                )
            ]
    else:
        jobs, list_errs = list_vertex_jobs(
            project=project, regions=regions, name_pattern=name_pattern, limit=limit
        )
        errors.extend(list_errs)

    # Fetch logs for explicit job, all active jobs, and up to `logs_for_recent` recent jobs.
    log_indices: list[int] = []
    if job_id:
        log_indices = list(range(len(jobs)))
    else:
        for i, j in enumerate(jobs):
            if j.state in ACTIVE_JOB_STATES or len(log_indices) < logs_for_recent:
                log_indices.append(i)

    def _fetch_one(idx: int) -> tuple[int, ProgressSnapshot, str | None]:
        j = jobs[idx]
        snap, err = fetch_job_logs(
            project=project,
            job_id=j.job_id,
            display_name=j.display_name,
            limit=log_limit,
        )
        return idx, snap, err

    gcs_outputs: list[GcsDirectoryStatus] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        log_futs = [pool.submit(_fetch_one, idx) for idx in log_indices]
        gcs_fut = (
            None
            if skip_gcs
            else pool.submit(check_all_gcs_outputs, project=project, bucket=bucket)
        )
        for fut in log_futs:
            idx, snap, err = fut.result()
            if err:
                errors.append(f"logs {jobs[idx].job_id}: {err}")
            jobs[idx] = JobStatus(
                job_id=jobs[idx].job_id,
                resource_name=jobs[idx].resource_name,
                display_name=jobs[idx].display_name,
                region=jobs[idx].region,
                state=jobs[idx].state,
                create_time=jobs[idx].create_time,
                start_time=jobs[idx].start_time,
                end_time=jobs[idx].end_time,
                elapsed_sec=jobs[idx].elapsed_sec,
                machine_type=jobs[idx].machine_type,
                accelerator=jobs[idx].accelerator,
                strategy=jobs[idx].strategy,
                error_message=jobs[idx].error_message,
                progress=snap,
            )
        if gcs_fut is not None:
            gcs_outputs = gcs_fut.result()

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "project": project,
        "bucket": bucket.rstrip("/"),
        "regions": list(regions),
        "jobs": [asdict(j) for j in jobs],
        "gcs_outputs": [asdict(g) for g in gcs_outputs],
        "errors": errors,
    }


def _resolve_project(project: str | None) -> str:
    val = (
        project
        if project is not None
        else (os.environ.get("DIGA_GCP_PROJECT", "") or DEFAULT_PROJECT)
    ).strip()
    if not val:
        raise ValueError(
            "Missing GCP project ID. Pass --project <PROJECT_ID> or set DIGA_GCP_PROJECT."
        )
    return val


def _resolve_bucket(bucket: str | None) -> str:
    val = (
        bucket
        if bucket is not None
        else (os.environ.get("DIGA_GCS_BUCKET", "") or DEFAULT_BUCKET)
    ).strip()
    if not val:
        raise ValueError(
            "Missing GCS bucket URI. Pass --bucket gs://<BUCKET> or set DIGA_GCS_BUCKET."
        )
    return val.rstrip("/")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Monitor Vertex AI diga-* custom jobs, progress logs, and GCS weights."
    )
    ap.add_argument(
        "--project",
        type=str,
        default=None,
        help="GCP project ID (default: $DIGA_GCP_PROJECT).",
    )
    ap.add_argument(
        "--bucket",
        type=str,
        default=None,
        help="GCS bucket URI, e.g. gs://<bucket> (default: $DIGA_GCS_BUCKET).",
    )
    ap.add_argument(
        "--regions",
        type=str,
        default=",".join(DEFAULT_REGIONS),
        help=f"Comma-separated Vertex AI regions (default: {','.join(DEFAULT_REGIONS)}).",
    )
    ap.add_argument(
        "--name-pattern",
        type=str,
        default=DEFAULT_NAME_PATTERN,
        help=f"Glob filter on job displayName (default: {DEFAULT_NAME_PATTERN}).",
    )
    ap.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum recent matching jobs to display across regions (default: 10).",
    )
    ap.add_argument(
        "--job-id",
        type=str,
        default=None,
        help="Inspect a specific Vertex AI job ID or full resource name.",
    )
    ap.add_argument(
        "--log-limit",
        type=int,
        default=200,
        help="Number of Cloud Logging entries to fetch per job (default: 200).",
    )
    ap.add_argument(
        "--logs-for-recent",
        type=int,
        default=3,
        help="Also fetch logs for up to N non-running recent jobs (default: 3).",
    )
    ap.add_argument(
        "--skip-gcs",
        action="store_true",
        help="Skip GCS weights directory checks.",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON status.",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        project = _resolve_project(args.project)
        if args.skip_gcs:
            bucket = (
                args.bucket
                if args.bucket is not None
                else (os.environ.get("DIGA_GCS_BUCKET", "") or DEFAULT_BUCKET)
            ).strip()
        else:
            bucket = _resolve_bucket(args.bucket)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    regions = [r.strip() for r in args.regions.split(",") if r.strip()]
    if not regions:
        print("ERROR: --regions must specify at least one region", file=sys.stderr)
        return 2

    report = collect_status(
        project=project,
        bucket=bucket,
        regions=regions,
        name_pattern=args.name_pattern,
        limit=max(1, args.limit),
        job_id=args.job_id,
        log_limit=max(10, args.log_limit),
        logs_for_recent=max(0, args.logs_for_recent),
        skip_gcs=args.skip_gcs,
    )
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_human_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
