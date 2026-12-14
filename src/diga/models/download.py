"""Pure-stdlib model weights downloader for dig-a (Hugging Face Hub).

Downloads promoted DigaLayoutNet, DigaRestoreNet, DigaCellNet, and DigaVLM weights
with zero PyTorch or third-party dependencies so both CPU-only and GPU installs work
out of the box.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

from . import models_dir

DEFAULT_HF_REPO = "lbm364dl/dig-a-models"
DEFAULT_HF_ENDPOINT = "https://huggingface.co"
DEFAULT_REVISION = "main"

PRESET_FILES: dict[str, tuple[str, ...]] = {
    "cpu": (
        "diga_layout/model.onnx",
        "diga_layout/meta.json",
        "diga_restore/model.onnx",
        "diga_restore/meta.json",
        "diga_cell/encoder_int8.onnx",
        "diga_cell/decoder_step_int8.onnx",
        "diga_cell/meta.json",
        "diga_vlm/gguf/diga-vlm-Q4_K_M.gguf",
        "diga_vlm/gguf/mmproj-q8_0.gguf",
    ),
    "gpu": (
        "diga_layout/best.pt",
        "diga_layout/model.onnx",
        "diga_layout/meta.json",
        "diga_restore/best.pt",
        "diga_restore/meta.json",
        "diga_cell/best.pt",
        "diga_cell/meta.json",
        "diga_vlm/gguf/diga-vlm-HYBRID_Q4MLP.gguf",
        "diga_vlm/gguf/mmproj-q8_0.gguf",
    ),
    "all": (
        "diga_layout/best.pt",
        "diga_layout/model.onnx",
        "diga_layout/meta.json",
        "diga_restore/best.pt",
        "diga_restore/model.onnx",
        "diga_restore/meta.json",
        "diga_cell/best.pt",
        "diga_cell/encoder.onnx",
        "diga_cell/decoder_step.onnx",
        "diga_cell/encoder_int8.onnx",
        "diga_cell/decoder_step_int8.onnx",
        "diga_cell/meta.json",
        "diga_vlm/gguf/diga-vlm-HYBRID_Q4MLP.gguf",
        "diga_vlm/gguf/diga-vlm-Q4_K_M.gguf",
        "diga_vlm/gguf/mmproj-q8_0.gguf",
        "diga_vlm/gguf/mmproj-f16.gguf",
    ),
}

COMPONENT_PREFIXES: dict[str, str] = {
    "layout": "diga_layout/",
    "restore": "diga_restore/",
    "cell": "diga_cell/",
    "vlm": "diga_vlm/",
}


class _CrossOriginSafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization headers when following redirects to a different host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_host = urllib.parse.urlparse(req.full_url).netloc.lower()
        new_host = urllib.parse.urlparse(new_req.full_url).netloc.lower()
        if old_host != new_host:
            for hdr in list(new_req.headers):
                if hdr.lower() == "authorization":
                    new_req.remove_header(hdr)
            for hdr in list(new_req.unredirected_hdrs):
                if hdr.lower() == "authorization":
                    new_req.unredirected_hdrs.pop(hdr, None)
        return new_req


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_CrossOriginSafeRedirectHandler())


def resolve_hf_token(explicit: str | None = None) -> str | None:
    """Resolve an optional Hugging Face token from explicit arg, env, or cache file."""
    if explicit and explicit.strip():
        return explicit.strip()
    for env_key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val
    hf_home = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface")).expanduser()
    token_file = hf_home / "token"
    if token_file.is_file():
        try:
            tok = token_file.read_text(encoding="utf-8").strip()
            if tok:
                return tok
        except OSError:
            pass
    return None


def resolve_hf_repo(repo: str | None = None) -> str:
    """Resolve target Hugging Face repository ID."""
    if repo and repo.strip():
        return repo.strip()
    env = (os.environ.get("DIGA_HF_REPO") or "").strip()
    return env or DEFAULT_HF_REPO


def resolve_hf_endpoint(endpoint: str | None = None) -> str:
    """Resolve Hugging Face Hub base URL."""
    if endpoint and endpoint.strip():
        return endpoint.strip().rstrip("/")
    env = (os.environ.get("DIGA_HF_ENDPOINT") or os.environ.get("HF_ENDPOINT") or "").strip()
    return env.rstrip("/") if env else DEFAULT_HF_ENDPOINT


def file_resolve_url(repo: str, rel_path: str, *, revision: str = DEFAULT_REVISION, endpoint: str | None = None) -> str:
    base = resolve_hf_endpoint(endpoint)
    quoted = urllib.parse.quote(rel_path.lstrip("/"), safe="/")
    rev = urllib.parse.quote(revision, safe="")
    return f"{base}/{repo}/resolve/{rev}/{quoted}"


def sha256_file(path: Path, chunk_bytes: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_bytes)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _make_request(url: str, token: str | None) -> urllib.request.Request:
    headers = {"User-Agent": "dig-a-models-download/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def fetch_manifest(
    repo: str,
    *,
    revision: str = DEFAULT_REVISION,
    endpoint: str | None = None,
    token: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any] | None:
    """Fetch optional manifest.json mapping relative file paths to sha256/size metadata."""
    url = file_resolve_url(repo, "manifest.json", revision=revision, endpoint=endpoint)
    opener = _build_opener()
    try:
        with opener.open(_make_request(url, token), timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    except (urllib.error.URLError, json.JSONDecodeError, OSError):
        return None


def select_files(
    preset: str = "cpu",
    *,
    components: Sequence[str] | None = None,
    manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Resolve the ordered list of relative weight paths for a preset and optional component filter."""
    key = (preset or "cpu").strip().lower()
    if key not in PRESET_FILES:
        raise ValueError(f"Unknown preset {preset!r} (expected one of {', '.join(PRESET_FILES)})")

    manifest_files = (manifest or {}).get("files") if isinstance(manifest, dict) else None
    if isinstance(manifest_files, dict) and manifest_files:
        from_manifest = [
            rel
            for rel, meta in manifest_files.items()
            if isinstance(meta, dict) and key in (meta.get("presets") or ())
        ]
        selected = from_manifest if from_manifest else list(PRESET_FILES[key])
    else:
        selected = list(PRESET_FILES[key])

    if components:
        allowed_prefixes: list[str] = []
        exact_paths: set[str] = set()
        for comp in components:
            c = comp.strip()
            if not c:
                continue
            if c.lower() in COMPONENT_PREFIXES:
                allowed_prefixes.append(COMPONENT_PREFIXES[c.lower()])
            else:
                exact_paths.add(c.lstrip("/"))
        filtered = [
            rel
            for rel in selected
            if rel in exact_paths or any(rel.startswith(pref) for pref in allowed_prefixes)
        ]
        for ep in sorted(exact_paths):
            if ep not in filtered:
                filtered.append(ep)
        selected = filtered

    return selected


def _safe_dest_path(dest: Path, rel_path: str) -> Path:
    dest_root = dest.resolve()
    target = (dest_root / rel_path).resolve()
    try:
        target.relative_to(dest_root)
    except ValueError as exc:
        raise ValueError(f"Refusing path outside destination directory: {rel_path!r}") from exc
    return target


def _format_bytes(n: int | None) -> str:
    if n is None or n < 0:
        return "?"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} GB"


def download_models(
    *,
    preset: str = "cpu",
    repo: str | None = None,
    dest: Path | str | None = None,
    revision: str = DEFAULT_REVISION,
    components: Sequence[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    verify: bool = True,
    token: str | None = None,
    endpoint: str | None = None,
    timeout: float = 60.0,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Download promoted dig-a neural weights from Hugging Face Hub into dest."""
    repo_id = resolve_hf_repo(repo)
    dest_dir = Path(dest).expanduser() if dest is not None else models_dir()
    tok = resolve_hf_token(token)
    log = progress or (lambda msg: print(msg, file=sys.stderr, flush=True))

    manifest = fetch_manifest(repo_id, revision=revision, endpoint=endpoint, token=tok, timeout=min(timeout, 30.0))
    manifest_files = (manifest or {}).get("files") if isinstance(manifest, dict) else {}
    if not isinstance(manifest_files, dict):
        manifest_files = {}

    files = select_files(preset, components=components, manifest=manifest)
    opener = _build_opener()
    results: list[dict[str, Any]] = []
    total_downloaded_bytes = 0
    n_downloaded = 0
    n_skipped = 0

    for rel in files:
        target = _safe_dest_path(dest_dir, rel)
        meta = manifest_files.get(rel) if isinstance(manifest_files.get(rel), dict) else {}
        expected_sha = meta.get("sha256") if isinstance(meta.get("sha256"), str) else None
        expected_size = meta.get("size") if isinstance(meta.get("size"), int) else None
        url = file_resolve_url(repo_id, rel, revision=revision, endpoint=endpoint)

        if target.is_file() and not force:
            if verify and expected_sha:
                cur_sha = sha256_file(target)
                if cur_sha == expected_sha:
                    n_skipped += 1
                    results.append({
                        "file": rel,
                        "path": str(target),
                        "status": "skipped_verified",
                        "bytes": target.stat().st_size,
                        "sha256": cur_sha,
                    })
                    continue
            elif not expected_sha and target.stat().st_size > 0:
                n_skipped += 1
                results.append({
                    "file": rel,
                    "path": str(target),
                    "status": "skipped_exists",
                    "bytes": target.stat().st_size,
                })
                continue

        if dry_run:
            results.append({
                "file": rel,
                "path": str(target),
                "url": url,
                "status": "would_download",
                "expected_bytes": expected_size,
                "expected_sha256": expected_sha,
            })
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.part.{os.getpid()}")
        log(f"Downloading {rel} ({_format_bytes(expected_size)}) ...")
        h = hashlib.sha256()
        written = 0
        try:
            with opener.open(_make_request(url, tok), timeout=timeout) as resp, part.open("wb") as out_fh:
                cl_hdr = resp.headers.get("Content-Length")
                total_len = int(cl_hdr) if cl_hdr and cl_hdr.isdigit() else expected_size
                next_report = 128 * 1024 * 1024
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out_fh.write(chunk)
                    h.update(chunk)
                    written += len(chunk)
                    if total_len and written >= next_report and written < total_len:
                        pct = (written / total_len) * 100.0
                        log(f"  {rel}: {_format_bytes(written)} / {_format_bytes(total_len)} ({pct:.0f}%)")
                        next_report += 128 * 1024 * 1024
            got_sha = h.hexdigest()
            if verify and expected_sha and got_sha != expected_sha:
                raise RuntimeError(
                    f"SHA-256 mismatch for {rel}: expected {expected_sha}, got {got_sha}"
                )
            os.replace(part, target)
        except Exception:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        total_downloaded_bytes += written
        n_downloaded += 1
        results.append({
            "file": rel,
            "path": str(target),
            "status": "downloaded",
            "bytes": written,
            "sha256": got_sha,
        })

    return {
        "repo": repo_id,
        "revision": revision,
        "preset": preset,
        "dest": str(dest_dir),
        "dry_run": bool(dry_run),
        "manifest_loaded": manifest is not None,
        "downloaded": n_downloaded,
        "skipped": n_skipped,
        "total_bytes": total_downloaded_bytes,
        "files": results,
    }
