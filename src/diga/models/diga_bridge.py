"""Native integration bridge connecting DigaSuite / DigaVLM / DigaCell / DigaRestore
directly into dig-a's reader and CLI interfaces.

Supports:
- ``dig-a read REF --reader diga-suite`` (full closed-loop Restore + VLM + Cell + Arbitration)
- ``dig-a read REF --reader diga-suite:4bit`` (default local reader, fast with llama-server)
- ``dig-a read REF --reader diga-vlm`` (grounded faithful VLM alone)
- ``dig-a read REF --reader diga-vlm:4bit``
- ``dig-a models check REF`` (zero-shot DigaCellNet cell verification via ML venv)
- ``dig-a models harvest`` (export verified ground-truth datasets from accepted books)
- ``python -m diga.models.diga_bridge <image> [--mode suite|vlm|restore|text]`` (standalone CLI)

Every reading embeds per-row ``cell_boxes`` and ``cell_polys`` (or ``box`` for single-column
text) in full-page permille [0..1000] so ``dig-a pin REF --from-reading`` pins every cell
directly from the neural models without slow post-hoc OCR matching.

When ``torch`` is not installed in the active ``dig-a`` virtualenv, ``read_element`` and
``verify_cells`` automatically delegate to a self-managing local Unix-socket worker daemon
running in the ML virtualenv (``$DIGA_MODELS_PYTHON`` or ``<repo>/.venv-ml/bin/python``)
so models stay hot across consecutive CLI calls (falling back cleanly to a one-shot
temp-file JSON subprocess when ``DIGA_ML_DAEMON=0`` or when the ML executable does not
support ``--worker``), while holding dig-a's fair R134 GPU queue lock in the caller process.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import urllib.request

from PIL import Image
import pymupdf

from . import models_dir

DEFAULT_VLM_SERVER_URL = "http://127.0.0.1:18795"

CUSTOM_READERS: dict[str, dict[str, Any]] = {
    "diga-suite": {
        "family": "diga-multi-family",
        "model": "DigaSuite (Restore+VLM+Cell)",
        "vlm_4bit": False,
        "full_suite": True,
        "note": "local Restore+VLM+Cell closed-loop reader with cell boxes & polygons",
    },
    "diga-suite:4bit": {
        "family": "diga-multi-family",
        "model": "DigaSuite 4-bit (Restore+VLM+Cell)",
        "vlm_4bit": True,
        "full_suite": True,
        "note": "fast local Restore+VLM+Cell (uses llama-server when up)",
    },
    "diga-vlm": {
        "family": "diga-vlm",
        "model": "DigaVLM (Qwen3.5-4B)",
        "vlm_4bit": False,
        "full_suite": False,
        "note": "local fine-tuned historical table/text VLM with cell boxes",
    },
    "diga-vlm:4bit": {
        "family": "diga-vlm",
        "model": "DigaVLM 4-bit (Qwen3.5-4B)",
        "vlm_4bit": True,
        "full_suite": False,
        "note": "fast local historical VLM (uses llama-server when up)",
    },
}

BUILTIN_READERS = frozenset(CUSTOM_READERS.keys())

# Process-local caches and strict lock hierarchy:
# _TABLE_SEM -> _TORCH_GPU_LOCK -> _CACHE_LOCK / _PDF_LOCK
# _CACHED_SUITE is keyed by (vlm_4bit, backend, server_url) and shares ONE DigaVLM,
# ONE DigaCellRecognizer, and ONE DigaRestorer across diga-suite* and diga-vlm*.
_PDF_LOCK = threading.Lock()
_CACHE_LOCK = threading.RLock()
_SPAWN_LOCK = threading.Lock()
_GPU_LOCK_HELD = threading.local()
_TORCH_FILE_LOCK = threading.local()
_TABLE_SEM: threading.Semaphore | None = None
_CACHED_SUITE: dict[tuple[bool, str, str, str], Any] = {}
_CACHED_CELL_RECOG: Any = None
_CACHED_CELL_CKPT: tuple[str, int] | None = None
_CACHED_RESTORER: Any = None
_CACHED_RESTORE_CKPT: tuple[str, int] | None = None
_CACHED_LAYOUT_DETECTOR: Any = None
_CACHED_LAYOUT_CKPT: tuple[str, int, int, str] | None = None
_SPAWNED_DAEMONS: list[int] = []
_CUDA_GPU_PROBE_CACHE: bool | None = None


@contextmanager
def _torch_file_lock_scope(enabled: bool):
    """Enable cross-process GPU file locking around PyTorch sections in the current thread."""
    prev = getattr(_TORCH_FILE_LOCK, "enabled", False)
    _TORCH_FILE_LOCK.enabled = bool(enabled)
    try:
        yield
    finally:
        _TORCH_FILE_LOCK.enabled = prev


class _TorchGpuLock:
    """Reentrant PyTorch CUDA lock that also takes the cross-process GPU lock when enabled."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._local = threading.local()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if timeout < 0:
            ok = self._lock.acquire(blocking)
        else:
            ok = self._lock.acquire(blocking, timeout)
        if not ok:
            return False
        depth = getattr(self._local, "depth", 0)
        if depth == 0 and getattr(_TORCH_FILE_LOCK, "enabled", False):
            cm = _gpu_lock("diga torch")
            try:
                cm.__enter__()
            except BaseException:
                self._lock.release()
                raise
            self._local.cm = cm
        elif depth == 0:
            self._local.cm = None
        self._local.depth = depth + 1
        return True

    def release(self) -> None:
        depth = getattr(self._local, "depth", 0)
        if depth <= 0:
            raise RuntimeError("cannot release un-acquired lock")
        self._local.depth = depth - 1
        if self._local.depth == 0:
            cm = getattr(self._local, "cm", None)
            self._local.cm = None
            try:
                if cm is not None:
                    cm.__exit__(None, None, None)
            finally:
                self._lock.release()
        else:
            self._lock.release()

    def __enter__(self) -> "_TorchGpuLock":
        self.acquire()
        return self

    def __exit__(self, _exc_type: Any, _exc_val: Any, _exc_tb: Any) -> bool:
        self.release()
        return False


_TORCH_GPU_LOCK = _TorchGpuLock()

_DAEMON_LAUNCHER_CODE = (
    "import os, subprocess, sys\n"
    "log_path = sys.argv[1]\n"
    "cmd = sys.argv[2:]\n"
    "with open(log_path, 'ab') as log_fp:\n"
    "    proc = subprocess.Popen(\n"
    "        cmd,\n"
    "        stdin=subprocess.DEVNULL,\n"
    "        stdout=subprocess.DEVNULL,\n"
    "        stderr=log_fp,\n"
    "        start_new_session=True,\n"
    "        close_fds=True,\n"
    "    )\n"
    "sys.stdout.write(f'{proc.pid}\\n')\n"
    "sys.stdout.flush()\n"
    "os._exit(0)\n"
)


class _DaemonTransportError(Exception):
    """Internal transport failure while reaching or starting the local ML worker daemon."""


class _DaemonBusyError(Exception):
    """Live ML worker daemon is busy or timed out (must not fall back to one-shot GPU)."""


def _vlm_runtime_env() -> tuple[str, str]:
    backend = os.environ.get("DIGA_VLM_BACKEND", "").strip().lower()
    server_url = (os.environ.get("DIGA_VLM_SERVER") or DEFAULT_VLM_SERVER_URL).strip().rstrip("/")
    return backend, server_url


def _gpu_lock_path() -> Path:
    return Path(
        os.environ.get("DIGA_GPU_LOCK", str(Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"))
    ).expanduser()


def resolve_ml_python() -> Path | None:
    """Locate the Python interpreter that has torch/transformers/timm installed."""
    env_py = os.environ.get("DIGA_MODELS_PYTHON")
    if env_py is not None:
        s = env_py.strip()
        if not s or s.lower() in ("off", "none", "false", "0"):
            return None
        cand = Path(s).expanduser()
        return cand if (cand.is_file() and os.access(cand, os.X_OK)) else None

    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        repo_root / ".venv-ml" / "bin" / "python",
        Path.home() / ".cache" / "dig-a" / "ml-venv" / "bin" / "python",
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _has_inproc_torch() -> bool:
    return importlib.util.find_spec("torch") is not None


def _has_onnxruntime() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


def _has_cuda_gpu() -> bool:
    """Detect whether a CUDA GPU is usable without importing torch."""
    global _CUDA_GPU_PROBE_CACHE
    if "CUDA_VISIBLE_DEVICES" in os.environ:
        cvd = os.environ["CUDA_VISIBLE_DEVICES"].strip().lower()
        if cvd in ("", "none", "-1"):
            return False
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None:
        try:
            return bool(torch_mod.cuda.is_available())
        except Exception:
            return False
    if _CUDA_GPU_PROBE_CACHE is not None:
        return _CUDA_GPU_PROBE_CACHE
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        _CUDA_GPU_PROBE_CACHE = False
        return False
    try:
        proc = subprocess.run(
            [nvsmi, "-L"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        ok = proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        ok = False
    _CUDA_GPU_PROBE_CACHE = ok
    return ok


def resolve_device(device: str | None = None) -> str:
    """Resolve active compute device from DIGA_DEVICE=auto|cuda|cpu and CUDA_VISIBLE_DEVICES."""
    raw = device if device is not None else os.environ.get("DIGA_DEVICE", "auto")
    req = (raw or "auto").strip().lower()
    if req == "cpu":
        return "cpu"
    if req in ("cuda", "gpu"):
        return "cuda"
    if req.startswith("cuda:"):
        return req
    if req == "auto":
        return "cuda" if _has_cuda_gpu() else "cpu"
    raise ValueError(f"Invalid DIGA_DEVICE={raw!r} (expected auto, cuda, or cpu)")


def _onnx_cell_files(model_dir: Path | str | None = None) -> tuple[Path, Path, str] | None:
    if not _has_onnxruntime():
        return None
    root = Path(model_dir) if model_dir is not None else (models_dir() / "diga_cell")
    if root.is_file():
        root = root.parent
    if not (root / "meta.json").is_file():
        return None
    enc_fp32, dec_fp32 = root / "encoder.onnx", root / "decoder_step.onnx"
    enc_int8, dec_int8 = root / "encoder_int8.onnx", root / "decoder_step_int8.onnx"
    has_fp32 = enc_fp32.is_file() and dec_fp32.is_file()
    has_int8 = enc_int8.is_file() and dec_int8.is_file()
    req = os.environ.get("DIGA_ONNX_VARIANT", "fp32").strip().lower() or "fp32"
    if req == "int8" and has_int8:
        return enc_int8, dec_int8, "int8"
    if has_fp32:
        return enc_fp32, dec_fp32, "fp32"
    if has_int8:
        return enc_int8, dec_int8, "int8"
    return None


def _onnx_restore_file(model_dir: Path | str | None = None) -> tuple[Path, str] | None:
    if not _has_onnxruntime():
        return None
    root = Path(model_dir) if model_dir is not None else (models_dir() / "diga_restore")
    if root.is_file():
        root = root.parent
    fp32 = root / "model.onnx"
    int8 = root / "model_int8.onnx"
    req = os.environ.get("DIGA_ONNX_VARIANT", "fp32").strip().lower() or "fp32"
    if req == "int8" and int8.is_file():
        return int8, "int8"
    if fp32.is_file():
        return fp32, "fp32"
    if int8.is_file():
        return int8, "int8"
    return None


def _onnx_layout_model_path(ckpt: Path | str | None = None) -> Path | None:
    if not _has_onnxruntime():
        return None
    if ckpt is not None:
        p = Path(ckpt).expanduser()
        if p.suffix == ".onnx":
            return p if p.is_file() else None
        root = p if p.is_dir() else p.parent
    else:
        override = os.environ.get("DIGA_LAYOUT_WEIGHTS")
        if override is not None:
            s = override.strip()
            if not s or s.lower() in ("off", "none", "false", "0"):
                return None
            p = Path(s).expanduser()
            if p.suffix == ".onnx":
                return p if p.is_file() else None
            root = p if p.is_dir() else p.parent
        else:
            root = models_dir() / "diga_layout"
    fp32 = root / "model.onnx"
    int8 = root / "model_int8.onnx"
    req = os.environ.get("DIGA_ONNX_VARIANT", "fp32").strip().lower() or "fp32"
    if req == "int8" and int8.is_file():
        return int8
    if fp32.is_file():
        return fp32
    if int8.is_file():
        return int8
    return None


def onnx_cell_available(model_dir: Path | str | None = None) -> bool:
    """Return True when ONNX Runtime and exported diga-cell ONNX files are ready."""
    return _onnx_cell_files(model_dir) is not None


def onnx_restore_available(model_dir: Path | str | None = None) -> bool:
    """Return True when ONNX Runtime and exported diga-restore ONNX files are ready."""
    return _onnx_restore_file(model_dir) is not None


def onnx_layout_available(model_dir: Path | str | None = None) -> bool:
    """Return True when ONNX Runtime and exported diga-layout ONNX files are ready."""
    return _onnx_layout_model_path(model_dir) is not None


def cpu_llama_server_path() -> Path | None:
    """Locate the pure-CPU llama-server binary (weights/llama_cpp_cpu/llama-server or PATH)."""
    cand = models_dir() / "llama_cpp_cpu" / "llama-server"
    if cand.is_file() and os.access(cand, os.X_OK):
        return cand
    on_path = shutil.which("llama-server")
    if on_path:
        p = Path(on_path)
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def gpu_llama_server_path() -> Path | None:
    """Locate the CUDA GPU llama-server binary under weights/."""
    wdir = models_dir()
    for sub in ("llama_cpp_rs_replay", "llama_cpp"):
        cand = wdir / sub / "llama-server"
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _vlm_server_props(timeout: float = 0.5) -> dict[str, Any] | None:
    """Fetch /props from the local llama.cpp multimodal server when live and vision-enabled."""
    if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
        return None
    url = (os.environ.get("DIGA_VLM_SERVER") or DEFAULT_VLM_SERVER_URL).strip().rstrip("/")
    if not url or url.lower() in ("off", "none", "false", "0"):
        return None
    try:
        with urllib.request.urlopen(f"{url}/props", timeout=timeout) as resp:
            props = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if not (props.get("modalities") or {}).get("vision") or not props.get("media_marker"):
        return None
    return props


def _vlm_server_live(timeout: float = 0.5) -> bool:
    """Lightweight probe of the local llama.cpp multimodal server (no torch import)."""
    return _vlm_server_props(timeout=timeout) is not None


def _use_concurrent_vlm_server(server_live: bool | None = None) -> bool:
    """Return True when llama-server is live and VLM execution is not forced to PyTorch."""
    if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
        return False
    return _vlm_server_live() if server_live is None else bool(server_live)


def llama_server_props(timeout: float = 1.5) -> tuple[str, str]:
    """Return (base_url, media_marker) for the live local DigaVLM llama-server."""
    import urllib.request

    if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
        raise RuntimeError("DIGA_VLM_BACKEND=pytorch disables llama-server")
    url = (os.environ.get("DIGA_VLM_SERVER") or DEFAULT_VLM_SERVER_URL).strip().rstrip("/")
    if not url or url.lower() in ("off", "none", "false", "0"):
        raise RuntimeError("DIGA_VLM_SERVER is disabled")
    with urllib.request.urlopen(f"{url}/props", timeout=timeout) as resp:
        props = json.loads(resp.read().decode("utf-8"))
    if not (props.get("modalities") or {}).get("vision"):
        raise RuntimeError("llama-server has no vision modality")
    mm = props.get("media_marker")
    if not isinstance(mm, str) or not mm:
        raise RuntimeError("llama-server returned no media_marker")
    return url, mm


def ask_llama_crop(base_url: str, media_marker: str, jpeg_bytes: bytes, timeout: float = 60.0) -> tuple[str, int]:
    """Read one cell crop JPEG via local llama-server using DigaVLM's cell arbitration prompt."""
    import base64
    import urllib.request
    from .format import ARBITRATE_PROMPT

    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    pstr = (
        f"<|im_start|>user\n{media_marker}{ARBITRATE_PROMPT}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
    payload = {
        "prompt": {"prompt_string": pstr, "multimodal_data": [b64]},
        "temperature": 0.0,
        "top_p": 1.0,
        "n_predict": 64,
        "repeat_penalty": 1.0,
        "cache_prompt": False,
        "stop": ["<|im_end|>", "<|endoftext|>"],
        "stream": False,
    }
    req = urllib.request.Request(
        f"{base_url}/completion",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    text = str(obj.get("content") or "")
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    first_line = ""
    for ln in text.splitlines():
        s = ln.strip()
        if s:
            first_line = s
            break
    tokens = int(obj.get("tokens_evaluated") or 0) + int(obj.get("tokens_predicted") or 0)
    return first_line, tokens


def _worker_pool_size() -> int:
    """Compute worker concurrency for the persistent ML daemon."""
    raw = (os.environ.get("DIGA_ML_WORKERS") or "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
        return 1
    if not _vlm_server_live():
        return 1
    props = _vlm_server_props()
    server_slots = max(1, int((props or {}).get("total_slots") or 4))
    return min(4, server_slots)


def _has_vlm_weights(wdir: Path) -> bool:
    merged = wdir / "diga_vlm" / "merged" / "config.json"
    adapter = wdir / "diga_vlm" / "best_adapter" / "adapter_config.json"
    return merged.exists() or adapter.exists()


def available_readers() -> dict[str, dict[str, Any]]:
    """Inspect availability of all custom readers without importing torch."""
    inproc = _has_inproc_torch()
    ml_py = None if inproc else resolve_ml_python()
    wdir = models_dir()
    dev = resolve_device()
    server_live = _vlm_server_live()
    has_vlm = server_live or _has_vlm_weights(wdir)
    has_cell_pt = (wdir / "diga_cell" / "best.pt").exists()
    has_cell_onnx = onnx_cell_available(wdir / "diga_cell")
    has_cell = has_cell_pt or has_cell_onnx
    has_restore_pt = (wdir / "diga_restore" / "best.pt").exists()
    has_restore_onnx = onnx_restore_available(wdir / "diga_restore")
    has_restore = has_restore_pt or has_restore_onnx

    out: dict[str, dict[str, Any]] = {}
    for name, meta in CUSTOM_READERS.items():
        cpu_onnx_ok = server_live and ((not meta["full_suite"]) or has_cell_onnx)
        if cpu_onnx_ok and (dev == "cpu" or (not inproc and ml_py is None)):
            avail = True
            mode = "in-process-cpu"
            reason = None
        elif not inproc and ml_py is None:
            avail = False
            mode = "unavailable"
            if not server_live:
                reason = "no torch in venv, DIGA_MODELS_PYTHON/.venv-ml not found, and llama-server is down"
            else:
                reason = f"no ONNX cell weights under {wdir / 'diga_cell'} and no torch/.venv-ml found"
        elif not has_vlm:
            avail = False
            mode = "unavailable"
            reason = f"no VLM weights under {wdir / 'diga_vlm'} and llama-server is down"
        else:
            avail = True
            mode = "in-process" if inproc else "ml-venv"
            reason = None
        out[name] = {
            "available": avail,
            "mode": mode,
            "device": "cpu" if mode == "in-process-cpu" else dev,
            "server_live": server_live,
            "has_cell_weights": has_cell,
            "has_cell_onnx": has_cell_onnx,
            "has_restore_weights": has_restore,
            "has_restore_onnx": has_restore_onnx,
            "family": meta["family"],
            "model": meta["model"],
            "note": meta["note"],
            "reason": reason,
        }
    return out


def is_available(reader: str = "diga-suite:4bit") -> bool:
    """Fast check whether a dig-a custom reader can run on this machine."""
    info = available_readers().get(reader)
    return bool(info and info["available"])


def _expected_layout_model_path() -> Path | None:
    override = os.environ.get("DIGA_LAYOUT_WEIGHTS")
    if override is not None:
        s = override.strip()
        if not s or s.lower() in ("off", "none", "false", "0"):
            return None
        return Path(s).expanduser()
    return models_dir() / "diga_layout" / "best.pt"


def layout_model_path() -> Path | None:
    """Return the active DigaLayoutNet checkpoint or ONNX model path when present, else None."""
    cand = _expected_layout_model_path()
    if cand is None:
        return None
    if cand.is_file():
        return cand
    if os.environ.get("DIGA_LAYOUT_WEIGHTS") is None:
        return _onnx_layout_model_path()
    return None


def layout_available() -> bool:
    """Fast check whether DigaLayoutNet weights and an ONNX or ML runtime are available."""
    if _expected_layout_model_path() is None:
        return False
    if onnx_layout_available():
        return True
    if layout_model_path() is None:
        return False
    return _has_inproc_torch() or resolve_ml_python() is not None


def _ckpt_sig(path: Path) -> tuple[str, int]:
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return str(path), int(mtime_ns)


def _ckpt_sig_size(path: Path) -> tuple[str, int, int]:
    try:
        st = path.stat()
        return str(path), int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return str(path), 0, 0


def _get_shared_layout_detector(
    ckpt: Path | str | None = None,
    device: str | None = None,
) -> Any:
    """Load and cache one layout detector (ONNX on CPU when exported, else PyTorch)."""
    global _CACHED_LAYOUT_DETECTOR, _CACHED_LAYOUT_CKPT
    dev = resolve_device(device)
    use_onnx_path: Path | None = None
    if ckpt is not None and Path(ckpt).suffix == ".onnx":
        use_onnx_path = Path(ckpt)
    elif dev == "cpu" or not _has_inproc_torch():
        use_onnx_path = _onnx_layout_model_path(ckpt)

    if use_onnx_path is not None:
        with _CACHE_LOCK:
            if not use_onnx_path.is_file():
                return None
            p_str, mtime_ns, size = _ckpt_sig_size(use_onnx_path)
            sig = (f"onnx:{p_str}", mtime_ns, size, "cpu")
            if _CACHED_LAYOUT_DETECTOR is not None and _CACHED_LAYOUT_CKPT == sig:
                return _CACHED_LAYOUT_DETECTOR
            from .onnx_runners import OnnxLayoutDetector

            try:
                det = OnnxLayoutDetector(use_onnx_path)
            except FileNotFoundError:
                return None
            _CACHED_LAYOUT_DETECTOR = det
            _CACHED_LAYOUT_CKPT = sig
            return det

    ckpt_path = Path(ckpt) if ckpt is not None else layout_model_path()
    if ckpt_path is None:
        return None
    with _CACHE_LOCK:
        if not ckpt_path.is_file():
            return None
        p_str, mtime_ns, size = _ckpt_sig_size(ckpt_path)
        sig = (p_str, mtime_ns, size, str(device or ""))
        if _CACHED_LAYOUT_DETECTOR is not None and _CACHED_LAYOUT_CKPT == sig:
            return _CACHED_LAYOUT_DETECTOR
        from .layout import DigaLayoutDetector

        try:
            det = DigaLayoutDetector(checkpoint=ckpt_path, device=device)
        except FileNotFoundError:
            return None
        _CACHED_LAYOUT_DETECTOR = det
        _CACHED_LAYOUT_CKPT = sig
        return det


def _get_shared_cell_recognizer(cell_ckpt: Path, *, device: str | None = None) -> Any:
    global _CACHED_CELL_RECOG, _CACHED_CELL_CKPT
    dev = resolve_device(device)
    cell_dir = cell_ckpt if cell_ckpt.is_dir() else cell_ckpt.parent
    onnx_info = _onnx_cell_files(cell_dir) if (dev == "cpu" or not _has_inproc_torch()) else None
    with _CACHE_LOCK:
        if onnx_info is not None:
            enc_path, _, variant = onnx_info
            _, mtime_ns = _ckpt_sig(enc_path)
            sig = (f"onnx:{variant}:{enc_path}", mtime_ns)
            if _CACHED_CELL_RECOG is not None and _CACHED_CELL_CKPT == sig:
                return _CACHED_CELL_RECOG
            from .onnx_runners import OnnxCellRecognizer

            try:
                recog = OnnxCellRecognizer(cell_dir, variant=variant)
            except FileNotFoundError:
                return None
            _CACHED_CELL_RECOG = recog
            _CACHED_CELL_CKPT = sig
            return recog

        if not cell_ckpt.exists():
            return None
        sig = _ckpt_sig(cell_ckpt)
        if _CACHED_CELL_RECOG is not None and _CACHED_CELL_CKPT == sig:
            return _CACHED_CELL_RECOG
        from .cell_ocr import DigaCellRecognizer

        try:
            recog = DigaCellRecognizer(checkpoint=cell_ckpt, device=device)
        except FileNotFoundError:
            return None
        _CACHED_CELL_RECOG = recog
        _CACHED_CELL_CKPT = sig
        return recog


def _get_shared_restorer(restore_ckpt: Path | str | None, *, device: str | None = None) -> Any:
    global _CACHED_RESTORER, _CACHED_RESTORE_CKPT
    ckpt_path = Path(restore_ckpt) if restore_ckpt is not None else (models_dir() / "diga_restore" / "best.pt")
    dev = resolve_device(device)
    rest_dir = ckpt_path if ckpt_path.is_dir() else ckpt_path.parent
    onnx_info = _onnx_restore_file(rest_dir) if (dev == "cpu" or not _has_inproc_torch()) else None
    with _CACHE_LOCK:
        if onnx_info is not None:
            model_path, variant = onnx_info
            _, mtime_ns = _ckpt_sig(model_path)
            sig = (f"onnx:{variant}:{model_path}", mtime_ns)
            if _CACHED_RESTORER is not None and _CACHED_RESTORE_CKPT == sig:
                return _CACHED_RESTORER
            from .onnx_runners import OnnxRestorer

            restorer = OnnxRestorer(rest_dir, variant=variant)
            _CACHED_RESTORER = restorer
            _CACHED_RESTORE_CKPT = sig
            return restorer

        sig = _ckpt_sig(ckpt_path)
        if _CACHED_RESTORER is not None and _CACHED_RESTORE_CKPT == sig:
            return _CACHED_RESTORER
        from .restore import DigaRestorer

        restorer = DigaRestorer(checkpoint=ckpt_path, device=device)
        _CACHED_RESTORER = restorer
        _CACHED_RESTORE_CKPT = sig
        return restorer


def _assess_scan_quality(img: Image.Image) -> Any:
    try:
        from .onnx_runners import assess_scan_quality
    except ModuleNotFoundError:
        from .restore import assess_scan_quality  # type: ignore[no-redef]

    return assess_scan_quality(img)


def _get_suite(reader: str, *, device: str | None = None) -> Any:
    from .suite import DigaSuite

    cfg = CUSTOM_READERS[reader]
    vlm_4bit = bool(cfg["vlm_4bit"])
    full_suite = bool(cfg["full_suite"])
    backend, server_url = _vlm_runtime_env()
    dev = resolve_device(device)
    suite_key = (vlm_4bit, backend, server_url, dev)

    wdir = models_dir()
    restore_ckpt = wdir / "diga_restore" / "best.pt"
    cell_ckpt = wdir / "diga_cell" / "best.pt"
    vlm_merged = wdir / "diga_vlm" / "merged"
    vlm_path = vlm_merged if (vlm_merged / "config.json").exists() else (wdir / "diga_vlm" / "best_adapter")

    with _CACHE_LOCK:
        base = _CACHED_SUITE.get(suite_key)
        if base is None:
            if isinstance(DigaSuite, type):
                class _SharedDigaSuite(DigaSuite):  # type: ignore[valid-type,misc]
                    torch_lock = _TORCH_GPU_LOCK

                    def _get_restorer(self) -> Any:
                        if not self.enable_restore:
                            return None
                        with _CACHE_LOCK:
                            rest = _get_shared_restorer(self._restore_ckpt, device=self._device)
                            self.restorer = rest
                            return rest

                suite_cls: Any = _SharedDigaSuite
            else:
                suite_cls = DigaSuite

            init_kw: dict[str, Any] = {
                "restore_ckpt": restore_ckpt,
                "cell_ckpt": cell_ckpt,
                "vlm_adapter": vlm_path,
                "load_vlm_4bit": vlm_4bit,
                "enable_restore": True,
                "enable_cell": False,
                "enable_arbitration": True,
            }
            try:
                params = inspect.signature(suite_cls).parameters
                if "torch_lock" in params:
                    init_kw["torch_lock"] = _TORCH_GPU_LOCK
                if "device" in params:
                    init_kw["device"] = dev
            except (TypeError, ValueError):
                pass
            base = suite_cls(**init_kw)
            base.torch_lock = _TORCH_GPU_LOCK
            base.enable_cell = True
            _CACHED_SUITE[suite_key] = base

        if full_suite:
            base.cell_ocr = _get_shared_cell_recognizer(cell_ckpt, device=getattr(base, "_device", dev))
            return base

        if isinstance(DigaSuite, type) and isinstance(base, DigaSuite):
            view = object.__new__(type(base))
            view.__dict__.update(base.__dict__)
            view.enable_restore = False
            view.enable_cell = False
            view.enable_arbitration = False
            view.restorer = None
            view.cell_ocr = None
            view.vlm = base.vlm
            view.torch_lock = getattr(base, "torch_lock", _TORCH_GPU_LOCK)
            return view
        return base


@contextmanager
def _gpu_lock(what: str = ""):
    """Acquire dig-a's fair GPU queue lock (or skip when parent or current thread already holds it)."""
    if os.environ.get("DIGA_SKIP_GPU_LOCK") == "1" or getattr(_GPU_LOCK_HELD, "depth", 0) > 0:
        yield
        return
    lock_path = _gpu_lock_path()
    try:
        from .. import lib

        dev = lib.device(
            str(lock_path),
            f"the local GPU device ({lock_path}; runs take turns)",
            note=what or "dig-a model reader",
            unknown="another model",
        )
    except Exception:
        dev = None
    if dev is not None:
        dev.take()
        _GPU_LOCK_HELD.depth = getattr(_GPU_LOCK_HELD, "depth", 0) + 1
        try:
            yield
        finally:
            _GPU_LOCK_HELD.depth = max(0, getattr(_GPU_LOCK_HELD, "depth", 1) - 1)
            dev.give()
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as fp:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
        _GPU_LOCK_HELD.depth = getattr(_GPU_LOCK_HELD, "depth", 0) + 1
        try:
            yield
        finally:
            _GPU_LOCK_HELD.depth = max(0, getattr(_GPU_LOCK_HELD, "depth", 1) - 1)
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def render_page_rgb(
    slug: str,
    page: int,
    *,
    dpi: int = 200,
    box: list[float] | None = None,
    rotate: float = 0.0,
    head: list[float] | None = None,
) -> Image.Image:
    """Render a dig-a PDF page, permille crop region, or stacked band+header directly to RGB."""
    from .. import lib, pdf

    blob_path = lib.blob(slug)
    if head and box:
        with _PDF_LOCK:
            raw, _ = pdf.jpeg_stacked(blob_path, page, head, box, max_bytes=4_000_000, rotate=rotate)
        return Image.open(io.BytesIO(raw)).convert("RGB")

    with _PDF_LOCK:
        with pymupdf.open(blob_path) as doc:
            pg = pdf._page(doc, page)
            pix = pg.get_pixmap(dpi=dpi, clip=pdf._clip(pg, box), colorspace=pymupdf.csRGB, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor=(255, 255, 255), resample=Image.Resampling.BICUBIC)
    return img


def _read_element_inproc(
    reader: str,
    slug: str,
    page: int,
    kind: str,
    *,
    box: list[float] | None = None,
    hint: str | None = None,
    rotate: float = 0.0,
    head: list[float] | None = None,
    device: str | None = None,
) -> tuple[list[dict], list[dict], dict[str, Any], str | None]:
    """Execute custom-model inference in-process (ONNX CPU + llama-server or PyTorch)."""
    cfg = CUSTOM_READERS[reader]
    img_200 = render_page_rgb(slug, page, dpi=200, box=box, rotate=rotate, head=head)
    hi_img = None
    if cfg["full_suite"] and kind == "table" and not head:
        hi_img = render_page_rgb(slug, page, dpi=350, box=box, rotate=rotate)

    suite = _get_suite(reader) if device is None else _get_suite(reader, device=device)
    vlm_uses_server = getattr(getattr(suite, "vlm", None), "server_client", None) is not None
    if kind == "text":
        t0 = time.time()
        work_img = img_200
        restored = False
        if getattr(suite, "enable_restore", False):
            q = _assess_scan_quality(img_200)
            if q.illum_std >= 0.16 or q.bg_median <= 0.45:
                get_restorer = getattr(suite, "_get_restorer", None)
                restorer = get_restorer() if callable(get_restorer) else getattr(suite, "restorer", None)
                if restorer is not None:
                    with _TORCH_GPU_LOCK:
                        work_img, rmeta = restorer.restore_image(img_200, rectify=True)
                    restored = bool(rmeta.get("restored"))
        if vlm_uses_server:
            parsed = suite.vlm.read_text(work_img, hint=hint)
        else:
            with _TORCH_GPU_LOCK:
                parsed = suite.vlm.read_text(work_img, hint=hint)
        cols = [{"id": "text", "name": "text"}]
        rx0, ry0, rx1, ry1 = box if (box and len(box) == 4) else (0.0, 0.0, 1000.0, 1000.0)
        rh = max(1.0, ry1 - ry0)
        rows = []
        for idx, (ln, yb) in enumerate(zip(parsed["lines"], parsed["line_boxes"])):
            row_d: dict[str, Any] = {"id": f"r{idx + 1:03d}", "cells": {"text": ln}}
            if yb is not None:
                row_d["box"] = [
                    round(rx0, 1),
                    round(ry0 + yb[0] * rh / 1000.0, 1),
                    round(rx1, 1),
                    round(ry0 + yb[1] * rh / 1000.0, 1),
                ]
            rows.append(row_d)
        method = {
            "reader": reader,
            "family": cfg["family"],
            "model": f"{reader}-v1",
            "dpi": 200,
            "box": box,
            "restored": restored,
            "timings": {"total_s": round(time.time() - t0, 3)},
        }
        return cols, rows, method, None

    if vlm_uses_server:
        res = suite.extract_table(img_200, hi_res_img=hi_img, hint=hint)
    else:
        with _TORCH_GPU_LOCK:
            res = suite.extract_table(img_200, hi_res_img=hi_img, hint=hint)
    # When head was stacked on top of box (dig-a reread --bands), coordinates belong to the stacked strip, not page permille
    diga_rd = res.to_diga_reading(model_name=f"{reader}-v1", region_box=None if head else box)
    if head:
        for row in diga_rd["rows"]:
            row.pop("cell_boxes", None)
            row.pop("cell_polys", None)
    method = dict(diga_rd["method"])
    method["reader"] = reader
    method["family"] = cfg["family"]
    method["dpi"] = 200
    method["box"] = box
    if diga_rd.get("roles"):
        method["roles"] = diga_rd["roles"]
    if diga_rd.get("head_texts"):
        method["head_texts"] = diga_rd["head_texts"]
    if diga_rd.get("confidence"):
        method["confidence"] = diga_rd["confidence"]
    if diga_rd.get("verified_by"):
        method["verified_by"] = diga_rd["verified_by"]
    if diga_rd.get("disagreements"):
        method["disagreements"] = diga_rd["disagreements"]
    if "boxes_reliable" in diga_rd:
        method["boxes_reliable"] = bool(diga_rd["boxes_reliable"])
    elif "boxes_reliable" in (diga_rd.get("method") or {}):
        method["boxes_reliable"] = bool(diga_rd["method"]["boxes_reliable"])
    elif hasattr(res, "boxes_reliable"):
        method["boxes_reliable"] = bool(res.boxes_reliable)
    note = diga_rd.get("notes") or None
    return diga_rd["columns"], diga_rd["rows"], method, note


def _ml_subprocess_env(*, skip_gpu_lock: bool = True) -> dict[str, str]:
    from .. import lib

    src_dir = str(Path(__file__).resolve().parents[2])
    env = dict(os.environ)
    prev_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}:{prev_pp}" if prev_pp else src_dir
    env["DIGA_HOME"] = str(lib.home())
    env["DIGA_MODELS_DIR"] = str(models_dir())
    if skip_gpu_lock:
        env["DIGA_SKIP_GPU_LOCK"] = "1"
    env.pop("DIGA_FORCE_ML_SUBPROCESS", None)
    return env


def _run_ml_json(ml_python: Path, flag: str, payload: dict[str, Any], *, label: str, timeout_s: int = 900) -> dict[str, Any]:
    from .. import lib

    fd, out_name = tempfile.mkstemp(prefix="diga_ml_", suffix=".json")
    os.close(fd)
    out_path = Path(out_name)
    try:
        out_path.unlink(missing_ok=True)
        done = subprocess.run(
            [str(ml_python), "-m", "diga.models.diga_bridge", flag, "--out", str(out_path)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=_ml_subprocess_env(),
            timeout=timeout_s,
        )
        if done.returncode != 0 or not out_path.exists():
            detail = (done.stderr or done.stdout or "no output").strip()[-600:]
            raise lib.DigaError(f"{label} failed in ML venv ({ml_python}): {detail}")
        return json.loads(out_path.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired as exc:
        raise lib.DigaError(f"{label} timed out after {timeout_s}s") from exc
    finally:
        out_path.unlink(missing_ok=True)


def _daemon_enabled() -> bool:
    return os.environ.get("DIGA_ML_DAEMON", "1").strip().lower() not in ("0", "false", "off", "no")


def _worker_idle_timeout() -> float:
    raw = (os.environ.get("DIGA_ML_IDLE_TIMEOUT") or "600").strip()
    try:
        return max(0.2, float(raw))
    except ValueError:
        return 600.0


def _worker_socket_path(ml_python: Path, *, server_live: bool | None = None) -> Path:
    override = (os.environ.get("DIGA_ML_WORKER_SOCK") or "").strip()
    if override:
        return Path(override).expanduser()
    backend, server_url = _vlm_runtime_env()
    live = _vlm_server_live() if server_live is None else bool(server_live)
    srv_tag = "srv1" if live else "srv0"
    # Keep ml_python as abspath (not resolve) so distinct venv symlinks to /usr/bin/python3 don't collide
    key = f"{os.path.abspath(str(ml_python))}\0{models_dir().resolve()}\0{backend}\0{server_url}\0{srv_tag}"
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"diga-ml-worker-{uid}-{h[:10]}.sock"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rparen = stat_text.rfind(")")
        if rparen != -1:
            fields = stat_text[rparen + 2 :].split()
            if fields and fields[0] in ("Z", "X"):
                return False
    except OSError:
        pass
    return True


def _lockfile_is_held(lock_path: Path) -> bool:
    if not lock_path.exists():
        return False
    try:
        with lock_path.open("r+") as fp:
            try:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def _terminate_pid(pid: int, *, grace_s: float = 1.5) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    for sig, wait_s in ((signal.SIGTERM, grace_s), (signal.SIGKILL, 0.5)):
        if not _pid_is_alive(pid):
            return
        try:
            os.killpg(pid, sig)
        except OSError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            if not _pid_is_alive(pid):
                return
            time.sleep(0.02)


def _send_daemon_request(sock_path: Path, payload: dict[str, Any], *, timeout_s: float) -> dict[str, Any]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connected = False
    try:
        sock.settimeout(min(5.0, max(0.5, timeout_s)))
        sock.connect(str(sock_path))
        connected = True
        sock.settimeout(timeout_s)
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        sock.sendall(raw)
        with sock.makefile("r", encoding="utf-8", errors="replace") as rfile:
            line = rfile.readline()
        if not line:
            raise _DaemonTransportError("ML worker closed connection before responding")
        resp = json.loads(line)
        if not isinstance(resp, dict):
            raise _DaemonTransportError("ML worker returned non-object response")
        return resp
    except (TimeoutError, socket.timeout) as exc:
        if connected or _lockfile_is_held(Path(f"{sock_path}.lock")):
            raise _DaemonBusyError(f"ML worker busy/timed out after {timeout_s:.1f}s") from exc
        raise _DaemonTransportError(str(exc)) from exc
    except BlockingIOError as exc:
        if _lockfile_is_held(Path(f"{sock_path}.lock")):
            raise _DaemonBusyError("ML worker socket backlog busy") from exc
        raise _DaemonTransportError(str(exc)) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise _DaemonTransportError(str(exc)) from exc
    finally:
        sock.close()


def _launch_detached_daemon(
    cmd: list[str],
    log_path: Path,
    env: dict[str, str],
    *,
    launch_timeout_s: float = 10.0,
) -> int:
    """Spawn a detached worker via a short-lived launcher so PID 1 reaps it (zero zombies)."""
    launcher_cmd = [sys.executable, "-c", _DAEMON_LAUNCHER_CODE, str(log_path), *cmd]
    try:
        launcher = subprocess.Popen(
            launcher_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            close_fds=True,
        )
    except OSError as exc:
        raise _DaemonTransportError(f"failed to launch ML worker wrapper: {exc}") from exc

    try:
        out_b, err_b = launcher.communicate(timeout=launch_timeout_s)
    except subprocess.TimeoutExpired as exc:
        try:
            launcher.terminate()
            launcher.wait(timeout=1.5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                launcher.kill()
            except OSError:
                pass
            try:
                launcher.wait(timeout=1.5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        raise _DaemonTransportError("ML worker launcher timed out") from exc

    if launcher.returncode != 0:
        detail = (err_b or out_b).decode("utf-8", errors="replace").strip()[-400:]
        raise _DaemonTransportError(f"failed to launch ML worker (rc={launcher.returncode}): {detail}")
    lines = out_b.decode("utf-8", errors="replace").strip().splitlines()
    try:
        daemon_pid = int(lines[-1])
    except (IndexError, ValueError) as exc:
        raise _DaemonTransportError(f"ML worker launcher returned invalid pid: {out_b!r}") from exc
    if daemon_pid <= 0:
        raise _DaemonTransportError(f"ML worker launcher returned non-positive pid: {daemon_pid}")
    return daemon_pid


def _spawn_ml_daemon(
    ml_python: Path,
    sock_path: Path,
    *,
    start_timeout_s: float = 15.0,
    skip_gpu_lock: bool = True,
) -> None:
    lock_path = Path(f"{sock_path}.lock")
    with _SPAWN_LOCK:
        _SPAWNED_DAEMONS[:] = [pid for pid in _SPAWNED_DAEMONS if _pid_is_alive(pid)]

        if sock_path.exists():
            try:
                pong = _send_daemon_request(sock_path, {"op": "ping"}, timeout_s=1.0)
                if pong.get("ok"):
                    return
            except _DaemonBusyError:
                return
            except _DaemonTransportError:
                pass
        if _lockfile_is_held(lock_path) and _socket_is_live(sock_path):
            return

        idle_s = _worker_idle_timeout()
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        log_path = Path(f"{sock_path}.log")
        cmd = [
            str(ml_python),
            "-m",
            "diga.models.diga_bridge",
            "--worker",
            "--sock",
            str(sock_path),
            "--idle-timeout",
            str(idle_s),
        ]
        daemon_pid = _launch_detached_daemon(cmd, log_path, _ml_subprocess_env(skip_gpu_lock=skip_gpu_lock))
        _SPAWNED_DAEMONS.append(daemon_pid)

        deadline = time.monotonic() + start_timeout_s
        dead_since: float | None = None
        while time.monotonic() < deadline:
            if sock_path.exists():
                try:
                    pong = _send_daemon_request(sock_path, {"op": "ping"}, timeout_s=1.0)
                    if pong.get("ok"):
                        return
                except _DaemonBusyError:
                    return
                except _DaemonTransportError:
                    pass
            if not _pid_is_alive(daemon_pid):
                if dead_since is None:
                    dead_since = time.monotonic()
                # Exit can mean a concurrent worker already won the lockfile; allow brief bind window only if locked
                grace = 2.0 if _lockfile_is_held(lock_path) else 0.25
                if time.monotonic() - dead_since >= grace:
                    _SPAWNED_DAEMONS[:] = [pid for pid in _SPAWNED_DAEMONS if pid != daemon_pid]
                    if _lockfile_is_held(lock_path):
                        raise _DaemonBusyError("concurrent ML worker holds lockfile without responding")
                    raise _DaemonTransportError("ML worker exited before becoming ready")
            time.sleep(0.05)

        _terminate_pid(daemon_pid, grace_s=1.5)
        _SPAWNED_DAEMONS[:] = [pid for pid in _SPAWNED_DAEMONS if pid != daemon_pid]
        if _lockfile_is_held(lock_path):
            raise _DaemonBusyError(f"live ML worker did not respond within {start_timeout_s:.1f}s")
        raise _DaemonTransportError(f"ML worker did not become ready within {start_timeout_s:.1f}s")


def _call_ml_daemon(
    ml_python: Path,
    payload: dict[str, Any],
    *,
    label: str,
    timeout_s: float = 900.0,
    server_live: bool | None = None,
    skip_daemon_gpu_lock: bool = True,
) -> Any:
    """Send a structured request to the persistent local ML worker, spawning it on demand."""
    from .. import lib

    sock_path = _worker_socket_path(ml_python, server_live=server_live)
    if sock_path.exists():
        try:
            resp = _send_daemon_request(sock_path, payload, timeout_s=timeout_s)
            if resp.get("ok"):
                return resp["result"] if "result" in resp else resp
            raise lib.DigaError(f"{label} failed in ML worker: {resp.get('error') or 'unknown error'}")
        except _DaemonBusyError as exc:
            raise lib.DigaError(f"{label} failed: live ML worker busy ({exc})") from exc
        except _DaemonTransportError:
            pass

    try:
        _spawn_ml_daemon(ml_python, sock_path, start_timeout_s=15.0, skip_gpu_lock=skip_daemon_gpu_lock)
        resp = _send_daemon_request(sock_path, payload, timeout_s=timeout_s)
    except _DaemonBusyError as exc:
        raise lib.DigaError(f"{label} failed: live ML worker busy ({exc})") from exc

    if resp.get("ok"):
        return resp["result"] if "result" in resp else resp
    raise lib.DigaError(f"{label} failed in ML worker: {resp.get('error') or 'unknown error'}")


def _read_element_subprocess(
    ml_python: Path,
    reader: str,
    slug: str,
    page: int,
    kind: str,
    *,
    box: list[float] | None = None,
    hint: str | None = None,
    rotate: float = 0.0,
    head: list[float] | None = None,
    timeout_s: int = 900,
    server_live: bool | None = None,
    caller_holds_gpu_lock: bool = True,
) -> tuple[list[dict], list[dict], dict[str, Any], str | None]:
    """Run custom-model inference inside the ML virtualenv via persistent daemon or one-shot fallback."""
    from .. import lib

    req = {
        "reader": reader,
        "slug": slug,
        "page": int(page),
        "kind": kind,
        "box": list(box) if box is not None else None,
        "hint": hint,
        "rotate": float(rotate),
        "head": list(head) if head is not None else None,
    }
    data: dict[str, Any] | None = None
    if _daemon_enabled():
        try:
            data = _call_ml_daemon(
                ml_python,
                {
                    "op": "read",
                    "diga_home": str(lib.home()),
                    "acquire_gpu_lock": not caller_holds_gpu_lock,
                    **req,
                },
                label=f"reader '{reader}'",
                timeout_s=float(timeout_s),
                server_live=server_live,
                skip_daemon_gpu_lock=caller_holds_gpu_lock,
            )
        except _DaemonTransportError:
            data = None
    if data is None:
        if caller_holds_gpu_lock:
            data = _run_ml_json(ml_python, "--internal-read", req, label=f"reader '{reader}'", timeout_s=timeout_s)
        else:
            with _gpu_lock(f"reader {reader} on {slug}/p{page}"):
                data = _run_ml_json(ml_python, "--internal-read", req, label=f"reader '{reader}'", timeout_s=timeout_s)
    return data["cols"], data["rows"], data["method"], data.get("note")


def read_element(
    reader: str,
    slug: str,
    page: int,
    kind: str,
    *,
    box: list[float] | None = None,
    hint: str | None = None,
    rotate: float = 0.0,
    head: list[float] | None = None,
) -> tuple[list[dict], list[dict], dict[str, Any], str | None]:
    """Native dig-a reader returning ``(cols, rows, method, note)`` with grounded cell_boxes."""
    from .. import lib

    if reader not in CUSTOM_READERS:
        raise lib.DigaError(f"unknown custom reader '{reader}' ({', '.join(sorted(CUSTOM_READERS))})")
    if kind not in ("table", "text"):
        raise lib.DigaError(f"reader '{reader}' reads tables and text, not '{kind}'")

    cfg = CUSTOM_READERS[reader]
    force_sub = os.environ.get("DIGA_FORCE_ML_SUBPROCESS") == "1"
    dev = resolve_device()
    inproc_torch = _has_inproc_torch()
    ml_python = None if inproc_torch else resolve_ml_python()
    server_live = _use_concurrent_vlm_server()
    cpu_onnx_ready = (not cfg["full_suite"]) or onnx_cell_available()

    use_inproc_cpu = (
        not force_sub
        and server_live
        and cpu_onnx_ready
        and (dev == "cpu" or (not inproc_torch and ml_python is None))
    )
    if use_inproc_cpu:
        with _torch_file_lock_scope(False):
            return _read_element_inproc(
                reader,
                slug,
                page,
                kind,
                box=box,
                hint=hint,
                rotate=rotate,
                head=head,
                device="cpu",
            )

    use_inproc = inproc_torch and not force_sub
    if not use_inproc and ml_python is None:
        raise lib.DigaError(
            f"reader '{reader}' needs a live llama-server with ONNX CPU weights, torch in this virtualenv, "
            "or an ML virtualenv (set DIGA_MODELS_PYTHON=/path/to/venv/bin/python or symlink .venv-ml); "
            "`dig-a readers` shows status"
        )

    lock_note = f"reader {reader} on {slug}/p{page}"
    if use_inproc:
        if server_live:
            with _torch_file_lock_scope(True):
                return _read_element_inproc(reader, slug, page, kind, box=box, hint=hint, rotate=rotate, head=head)
        with _gpu_lock(lock_note):
            return _read_element_inproc(reader, slug, page, kind, box=box, hint=hint, rotate=rotate, head=head)

    assert ml_python is not None
    if _daemon_enabled() and server_live:
        return _read_element_subprocess(
            ml_python,
            reader,
            slug,
            page,
            kind,
            box=box,
            hint=hint,
            rotate=rotate,
            head=head,
            server_live=True,
            caller_holds_gpu_lock=False,
        )

    with _gpu_lock(lock_note):
        return _read_element_subprocess(
            ml_python,
            reader,
            slug,
            page,
            kind,
            box=box,
            hint=hint,
            rotate=rotate,
            head=head,
            server_live=server_live,
            caller_holds_gpu_lock=True,
        )


def verify_cells(
    slug: str,
    page: int,
    element_name: str,
    *,
    dpi: int = 300,
    min_flag_conf: float = 0.78,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Verify every pinned cell of a dig-a element using DigaCellNet (ONNX CPU or PyTorch)."""
    global _CACHED_CELL_RECOG, _CACHED_CELL_CKPT
    from .. import lib

    force_sub = os.environ.get("DIGA_FORCE_ML_SUBPROCESS") == "1"
    dev = resolve_device()
    inproc_torch = _has_inproc_torch()
    ml_python = None if inproc_torch else resolve_ml_python()

    use_inproc_cpu = (
        not force_sub
        and onnx_cell_available()
        and (dev == "cpu" or (not inproc_torch and ml_python is None))
    )
    if use_inproc_cpu:
        from . import cell_check

        recog = _get_shared_cell_recognizer(models_dir() / "diga_cell" / "best.pt", device="cpu")
        if recog is None:
            raise lib.DigaError("ONNX diga-cell weights could not be loaded for CPU verification")
        return cell_check.verify_element_cells(
            slug,
            page,
            element_name,
            recognizer=recog,
            dpi=dpi,
            min_flag_conf=min_flag_conf,
            use_cache=use_cache,
        )

    use_inproc = inproc_torch and not force_sub
    if not use_inproc and ml_python is None:
        raise lib.DigaError(
            "DigaCellNet verification needs ONNX cell weights, torch, or an ML virtualenv "
            "(set DIGA_MODELS_PYTHON or .venv-ml)"
        )

    lock_note = f"diga-cell check on {slug}/p{page}/{element_name}"
    if use_inproc:
        from . import cell_check

        recog = _reuse_cached_cell_recog()
        with _torch_file_lock_scope(True), _TORCH_GPU_LOCK:
            res = cell_check.verify_element_cells(
                slug,
                page,
                element_name,
                recognizer=recog,
                dpi=dpi,
                min_flag_conf=min_flag_conf,
                use_cache=use_cache,
            )
        with _CACHE_LOCK:
            if _CACHED_CELL_RECOG is None and cell_check._CACHED_CELL_RECOG is not None:
                _CACHED_CELL_RECOG = cell_check._CACHED_CELL_RECOG
                _CACHED_CELL_CKPT = cell_check._CACHED_CELL_CKPT
        return res

    assert ml_python is not None
    req = {
        "slug": slug,
        "page": int(page),
        "element": element_name,
        "dpi": int(dpi),
        "min_flag_conf": float(min_flag_conf),
        "use_cache": bool(use_cache),
    }
    server_live = _use_concurrent_vlm_server()
    if _daemon_enabled() and server_live:
        try:
            return _call_ml_daemon(
                ml_python,
                {"op": "verify", "diga_home": str(lib.home()), "acquire_gpu_lock": True, **req},
                label=lock_note,
                timeout_s=300.0,
                server_live=True,
                skip_daemon_gpu_lock=False,
            )
        except _DaemonTransportError:
            pass
        with _gpu_lock(lock_note):
            return _run_ml_json(ml_python, "--internal-verify", req, label=lock_note, timeout_s=300)

    with _gpu_lock(lock_note):
        if _daemon_enabled():
            try:
                return _call_ml_daemon(
                    ml_python,
                    {"op": "verify", "diga_home": str(lib.home()), "acquire_gpu_lock": False, **req},
                    label=lock_note,
                    timeout_s=300.0,
                    server_live=server_live,
                    skip_daemon_gpu_lock=True,
                )
            except _DaemonTransportError:
                pass
        return _run_ml_json(ml_python, "--internal-verify", req, label=lock_note, timeout_s=300)


def _detect_layout_inproc(
    slug: str,
    page: int,
    *,
    dpi: int = 150,
    ckpt: Path | str | None = None,
    device: str | None = None,
    use_gpu_lock: bool = True,
) -> dict[str, Any]:
    """Run DigaLayoutNet region and text-line detection on one PDF page in-process."""
    from .. import lib

    ckpt_path = Path(ckpt) if ckpt is not None else layout_model_path()
    if ckpt_path is None or not ckpt_path.is_file():
        raise lib.DigaError(
            "DigaLayoutNet weights are not installed (expected diga_layout/best.pt, diga_layout/model.onnx, or DIGA_LAYOUT_WEIGHTS)"
        )
    img = render_page_rgb(slug, page, dpi=dpi)
    if use_gpu_lock:
        with _TORCH_GPU_LOCK:
            det = (
                _get_shared_layout_detector(ckpt_path)
                if device is None
                else _get_shared_layout_detector(ckpt_path, device=device)
            )
            if det is None:
                raise lib.DigaError(f"DigaLayoutNet checkpoint could not be loaded from {ckpt_path}")
            res = det.detect(img)
    else:
        det = (
            _get_shared_layout_detector(ckpt_path)
            if device is None
            else _get_shared_layout_detector(ckpt_path, device=device)
        )
        if det is None:
            raise lib.DigaError(f"DigaLayoutNet checkpoint could not be loaded from {ckpt_path}")
        res = det.detect(img)
    regions = [
        {
            "label": str(r.label),
            "score": float(r.score),
            "box": [float(v) for v in r.box],
            "poly": [[float(pt[0]), float(pt[1])] for pt in r.poly],
        }
        for r in res.regions
    ]
    lines = [
        {
            "box": [float(v) for v in ln.box],
            "poly": [[float(pt[0]), float(pt[1])] for pt in ln.poly],
            "score": float(ln.score),
        }
        for ln in res.lines
    ]
    return {
        "regions": regions,
        "lines": lines,
        "sec": float(res.sec),
        "model": "diga-layout",
    }


def detect_layout(slug: str, page: int, *, dpi: int = 150) -> dict[str, Any]:
    """Detect semantic layout regions and text-line polygons on one PDF page via DigaLayoutNet."""
    from .. import lib

    onnx_path = _onnx_layout_model_path()
    ckpt = layout_model_path()
    if ckpt is None and onnx_path is None:
        raise lib.DigaError(
            "DigaLayoutNet weights are not installed (expected diga_layout/best.pt, diga_layout/model.onnx, or DIGA_LAYOUT_WEIGHTS)"
        )

    force_sub = os.environ.get("DIGA_FORCE_ML_SUBPROCESS") == "1"
    dev = resolve_device()
    inproc_torch = _has_inproc_torch()
    ml_python = None if inproc_torch else resolve_ml_python()

    use_inproc_cpu = (
        not force_sub
        and onnx_path is not None
        and (
            dev == "cpu"
            or (not inproc_torch and ml_python is None)
            or ckpt is None
            or ckpt.suffix == ".onnx"
        )
    )
    if use_inproc_cpu:
        return _detect_layout_inproc(
            slug,
            page,
            dpi=dpi,
            ckpt=onnx_path,
            device="cpu",
            use_gpu_lock=False,
        )

    use_inproc = inproc_torch and not force_sub
    if not use_inproc and ml_python is None:
        raise lib.DigaError(
            "DigaLayoutNet needs ONNX weights, torch, or an ML virtualenv (set DIGA_MODELS_PYTHON or .venv-ml)"
        )

    lock_note = f"diga-layout on {slug}/p{page}"
    if use_inproc:
        with _torch_file_lock_scope(True):
            return _detect_layout_inproc(slug, page, dpi=dpi, ckpt=ckpt)

    assert ml_python is not None
    req = {
        "slug": slug,
        "page": int(page),
        "dpi": int(dpi),
        "ckpt": str(ckpt),
    }
    server_live = _use_concurrent_vlm_server()
    if _daemon_enabled() and server_live:
        try:
            return _call_ml_daemon(
                ml_python,
                {"op": "layout", "diga_home": str(lib.home()), "acquire_gpu_lock": True, **req},
                label=lock_note,
                timeout_s=120.0,
                server_live=True,
                skip_daemon_gpu_lock=False,
            )
        except _DaemonTransportError:
            pass
        with _gpu_lock(lock_note):
            return _run_ml_json(ml_python, "--internal-layout", req, label=lock_note, timeout_s=120)

    with _gpu_lock(lock_note):
        if _daemon_enabled():
            try:
                return _call_ml_daemon(
                    ml_python,
                    {"op": "layout", "diga_home": str(lib.home()), "acquire_gpu_lock": False, **req},
                    label=lock_note,
                    timeout_s=120.0,
                    server_live=server_live,
                    skip_daemon_gpu_lock=True,
                )
            except _DaemonTransportError:
                pass
        return _run_ml_json(ml_python, "--internal-layout", req, label=lock_note, timeout_s=120)


def _reuse_cached_cell_recog() -> Any:
    global _CACHED_CELL_RECOG, _CACHED_CELL_CKPT
    ckpt_path = models_dir() / "diga_cell" / "best.pt"
    cur_sig = _ckpt_sig(ckpt_path) if ckpt_path.exists() else None
    with _CACHE_LOCK:
        if _CACHED_CELL_CKPT is not None and cur_sig is not None and _CACHED_CELL_CKPT != cur_sig:
            _CACHED_CELL_RECOG = None
            _CACHED_CELL_CKPT = None
            for suite in _CACHED_SUITE.values():
                if getattr(suite, "cell_ocr", None) is not None:
                    suite.cell_ocr = None
            return None
        if _CACHED_CELL_RECOG is not None:
            return _CACHED_CELL_RECOG
        for suite in _CACHED_SUITE.values():
            ocr = getattr(suite, "cell_ocr", None)
            if ocr is not None:
                _CACHED_CELL_RECOG = ocr
                return _CACHED_CELL_RECOG
        return None


def _handle_worker_request(raw_line: str) -> dict[str, Any]:
    global _CACHED_CELL_RECOG, _CACHED_CELL_CKPT
    from .. import lib

    try:
        req = json.loads(raw_line)
        if not isinstance(req, dict):
            return {"ok": False, "error": "request must be a JSON object"}
        op = req.get("op")
        if op == "ping":
            return {"ok": True, "pid": os.getpid()}
        with lib.home_override(req.get("diga_home")), _torch_file_lock_scope(bool(req.get("acquire_gpu_lock", False))):
            if op == "read":
                cols, rows, method, note = _read_element_inproc(
                    req["reader"],
                    req["slug"],
                    int(req["page"]),
                    req["kind"],
                    box=req.get("box"),
                    hint=req.get("hint"),
                    rotate=float(req.get("rotate") or 0.0),
                    head=req.get("head"),
                )
                return {
                    "ok": True,
                    "pid": os.getpid(),
                    "result": {"cols": cols, "rows": rows, "method": method, "note": note},
                }
            if op == "verify":
                from . import cell_check

                min_fc = float(req["min_flag_conf"]) if req.get("min_flag_conf") is not None else 0.78
                recog = _reuse_cached_cell_recog()
                with _TORCH_GPU_LOCK:
                    res = cell_check.verify_element_cells(
                        req["slug"],
                        int(req["page"]),
                        req["element"],
                        recognizer=recog,
                        dpi=int(req.get("dpi") or 300),
                        min_flag_conf=min_fc,
                        use_cache=bool(req.get("use_cache", True)),
                    )
                with _CACHE_LOCK:
                    if _CACHED_CELL_RECOG is None and cell_check._CACHED_CELL_RECOG is not None:
                        _CACHED_CELL_RECOG = cell_check._CACHED_CELL_RECOG
                        _CACHED_CELL_CKPT = cell_check._CACHED_CELL_CKPT
                return {"ok": True, "pid": os.getpid(), "result": res}
            if op == "layout":
                res = _detect_layout_inproc(
                    req["slug"],
                    int(req["page"]),
                    dpi=int(req.get("dpi") or 150),
                    ckpt=req.get("ckpt"),
                )
                return {"ok": True, "pid": os.getpid(), "result": res}
        return {"ok": False, "error": f"unknown worker op: {op!r}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _is_heavy_table_request(req: dict[str, Any]) -> bool:
    """Distinguish full-page table reads from fast head/footnotes/text/verify calls."""
    if req.get("op") != "read" or req.get("kind") != "table":
        return False
    reader = str(req.get("reader") or "")
    if CUSTOM_READERS.get(reader, {}).get("full_suite"):
        return True
    box = req.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            if float(box[3]) - float(box[1]) <= 400.0:
                return False
        except (TypeError, ValueError):
            pass
    return True


def _send_and_close(conn: socket.socket, resp: dict[str, Any]) -> None:
    payload = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        conn.settimeout(30.0)
        conn.sendall(payload)
    except OSError:
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _socket_is_live(sock_path: Path) -> bool:
    if not sock_path.exists():
        return False
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(str(sock_path))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _run_worker(sock_path: Path, idle_timeout: float = 600.0) -> None:
    """Serve newline-delimited JSON ML requests over a Unix domain socket until idle timeout."""
    global _TABLE_SEM
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(f"{sock_path}.lock")
    lock_fp = lock_path.open("a+")
    locked = False
    srv: socket.socket | None = None
    bound = False

    try:
        lock_deadline = time.monotonic() + 0.5
        while True:
            try:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                if _socket_is_live(sock_path) or time.monotonic() >= lock_deadline:
                    return
                time.sleep(0.05)

        if sock_path.exists():
            if _socket_is_live(sock_path):
                return
            sock_path.unlink(missing_ok=True)

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        bound = True
        try:
            os.chmod(sock_path, 0o600)
        except OSError:
            pass
        srv.listen(32)

        workers = _worker_pool_size()
        if workers > 1:
            table_cap = max(1, workers - 1)
            table_sem: threading.Semaphore | None = threading.Semaphore(table_cap)
            worker_sem: threading.Semaphore | None = threading.Semaphore(workers)
            table_pool: ThreadPoolExecutor | None = ThreadPoolExecutor(
                max_workers=table_cap, thread_name_prefix="diga-ml-tbl"
            )
            fast_pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="diga-ml-fast")
        else:
            table_sem = None
            worker_sem = None
            table_pool = None
            fast_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="diga-ml")
        _TABLE_SEM = table_sem

        stop = False
        state_lock = threading.Lock()
        in_flight = 0
        last_activity = time.monotonic()

        def _on_signal(_signum: int, _frame: Any) -> None:
            nonlocal stop
            stop = True

        def _serve_connection(conn: socket.socket, line: str, is_table_job: bool) -> None:
            nonlocal in_flight, last_activity
            try:
                if table_sem is not None and is_table_job:
                    with table_sem:
                        if worker_sem is not None:
                            with worker_sem:
                                resp = _handle_worker_request(line)
                        else:
                            resp = _handle_worker_request(line)
                elif worker_sem is not None:
                    with worker_sem:
                        resp = _handle_worker_request(line)
                else:
                    resp = _handle_worker_request(line)
                _send_and_close(conn, resp)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
                with state_lock:
                    in_flight -= 1
                    last_activity = time.monotonic()

        prev_sigterm = signal.signal(signal.SIGTERM, _on_signal)
        prev_sigint = signal.signal(signal.SIGINT, _on_signal)
        try:
            while not stop:
                with state_lock:
                    busy = in_flight > 0
                    remaining = (last_activity + idle_timeout) - time.monotonic()
                if not busy and remaining <= 0.0:
                    break
                srv.settimeout(0.5 if busy else min(remaining, 0.5))
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except InterruptedError:
                    continue
                except OSError:
                    break

                try:
                    conn.settimeout(5.0)
                    with conn.makefile("r", encoding="utf-8", errors="replace") as rfile:
                        raw_line = rfile.readline()
                except OSError:
                    raw_line = ""
                line = raw_line.strip()
                if not line:
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue

                try:
                    req = json.loads(line)
                except Exception as exc:
                    _send_and_close(conn, {"ok": False, "error": str(exc)})
                    continue
                if not isinstance(req, dict):
                    _send_and_close(conn, {"ok": False, "error": "request must be a JSON object"})
                    continue
                if req.get("op") == "ping":
                    with state_lock:
                        last_activity = time.monotonic()
                    _send_and_close(conn, {"ok": True, "pid": os.getpid()})
                    continue

                is_table_job = _is_heavy_table_request(req)
                with state_lock:
                    in_flight += 1
                    last_activity = time.monotonic()
                target_pool = table_pool if (table_pool is not None and is_table_job) else fast_pool
                try:
                    target_pool.submit(_serve_connection, conn, line, is_table_job)
                except RuntimeError:
                    with state_lock:
                        in_flight -= 1
                    _send_and_close(conn, {"ok": False, "error": "ML worker shutting down"})
        finally:
            signal.signal(signal.SIGTERM, prev_sigterm)
            signal.signal(signal.SIGINT, prev_sigint)
            _TABLE_SEM = None
            wait_drain = not stop
            fast_pool.shutdown(wait=wait_drain, cancel_futures=stop)
            if table_pool is not None:
                table_pool.shutdown(wait=wait_drain, cancel_futures=stop)
    finally:
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        if bound:
            sock_path.unlink(missing_ok=True)
        if locked:
            try:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        lock_fp.close()


def _run_internal_read(out_path: Path) -> None:
    req = json.loads(sys.stdin.read())
    cols, rows, method, note = _read_element_inproc(
        req["reader"],
        req["slug"],
        int(req["page"]),
        req["kind"],
        box=req.get("box"),
        hint=req.get("hint"),
        rotate=float(req.get("rotate") or 0.0),
        head=req.get("head"),
    )
    out_path.write_text(
        json.dumps({"cols": cols, "rows": rows, "method": method, "note": note}, ensure_ascii=False),
        encoding="utf-8",
    )


def _run_internal_verify(out_path: Path) -> None:
    from .cell_check import verify_element_cells

    req = json.loads(sys.stdin.read())
    min_fc = float(req["min_flag_conf"]) if req.get("min_flag_conf") is not None else 0.78
    res = verify_element_cells(
        req["slug"],
        int(req["page"]),
        req["element"],
        dpi=int(req.get("dpi") or 300),
        min_flag_conf=min_fc,
        use_cache=bool(req.get("use_cache", True)),
    )
    out_path.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")


def _run_internal_layout(out_path: Path) -> None:
    req = json.loads(sys.stdin.read())
    res = _detect_layout_inproc(
        req["slug"],
        int(req["page"]),
        dpi=int(req.get("dpi") or 150),
        ckpt=req.get("ckpt"),
    )
    out_path.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Run DigaSuite / DigaVLM / DigaRestore on any scan or phone photo.")
    ap.add_argument("image", type=Path, nargs="?", default=None, help="Input scan or phone photo (PNG/JPG/TIFF)")
    ap.add_argument("--internal-read", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--internal-verify", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--internal-layout", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--sock", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--idle-timeout", type=float, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--mode", choices=["suite", "vlm", "restore", "text"], default="suite")
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--force-restore", action="store_true")
    ap.add_argument("--out", type=Path, default=None, help="Output JSON (or restored PNG for --mode restore)")
    ap.add_argument("--hint", type=str, default=None)
    args = ap.parse_args()

    if args.worker:
        if args.sock is None:
            ap.error("--worker requires --sock PATH")
        idle = args.idle_timeout if args.idle_timeout is not None else _worker_idle_timeout()
        _run_worker(args.sock, idle_timeout=idle)
        return

    if args.internal_read:
        if args.out is None:
            ap.error("--internal-read requires --out PATH")
        _run_internal_read(args.out)
        return

    if args.internal_verify:
        if args.out is None:
            ap.error("--internal-verify requires --out PATH")
        _run_internal_verify(args.out)
        return

    if args.internal_layout:
        if args.out is None:
            ap.error("--internal-layout requires --out PATH")
        _run_internal_layout(args.out)
        return

    if args.image is None:
        ap.error("image is required unless --internal-read, --internal-verify, --internal-layout, or --worker is set")

    img = Image.open(args.image).convert("RGB")
    if args.mode == "restore":
        rest = _get_shared_restorer(None)
        out_img, meta = rest.restore_image(img, force=True, rectify=True)
        dst = args.out or args.image.with_suffix(".restored.png")
        out_img.save(dst)
        print(json.dumps({"saved": str(dst), "meta": {k: v for k, v in meta.items() if k not in ("H_inv", "H_fwd")}}, indent=2))
        return

    reader_name = ("diga-suite" if args.mode == "suite" else "diga-vlm") + (":4bit" if args.load_4bit else "")
    suite = _get_suite(reader_name)
    if args.mode == "text":
        parsed = suite.vlm.read_text(img, hint=args.hint)
        payload = parsed
    else:
        res = suite.extract_table(img, force_restore=args.force_restore, hint=args.hint)
        payload = res.to_diga_reading()

    txt = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.out:
        args.out.write_text(txt)
        print(f"Wrote {args.out}")
    else:
        print(txt)


if __name__ == "__main__":
    main()
