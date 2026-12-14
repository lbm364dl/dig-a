"""Unit tests for pure-stdlib Hugging Face model downloader (`dig-a models download`)."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from diga.models import download as DL

REPO_ROOT = Path(__file__).resolve().parents[1]


def _start_stub_hf_server(
    files: dict[str, bytes],
    *,
    redirect_target: str | None = None,
) -> tuple[ThreadingHTTPServer, str, list[dict[str, str]]]:
    seen_headers: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            seen_headers.append({
                "path": self.path,
                "auth": self.headers.get("Authorization") or "",
            })
            prefix = "/org/repo/resolve/main/"
            if not self.path.startswith(prefix):
                self.send_response(404)
                self.end_headers()
                return
            rel = self.path[len(prefix):]
            if redirect_target and rel != "manifest.json":
                self.send_response(302)
                self.send_header("Location", f"{redirect_target}/{rel}")
                self.end_headers()
                return
            body = files.get(rel)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}", seen_headers


def _start_cdn_server(files: dict[str, bytes]) -> tuple[ThreadingHTTPServer, str, list[dict[str, str]]]:
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            seen.append({"path": self.path, "auth": self.headers.get("Authorization") or ""})
            rel = self.path.lstrip("/")
            body = files.get(rel)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    # Bind to localhost so netloc differs from 127.0.0.1
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://localhost:{port}", seen


def test_download_module_never_imports_torch():
    env = dict(os.environ)
    src = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = f"{src}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src
    proc = subprocess.run(
        [sys.executable, "-c", "import sys, diga.models.download; assert 'torch' not in sys.modules"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_select_files_presets_and_component_filter():
    cpu_files = DL.select_files("cpu")
    assert "diga_layout/model.onnx" in cpu_files
    assert "diga_vlm/gguf/diga-vlm-Q4_K_M.gguf" in cpu_files
    assert "diga_vlm/gguf/diga-vlm-HYBRID_Q4MLP.gguf" not in cpu_files

    gpu_files = DL.select_files("gpu")
    assert "diga_vlm/gguf/diga-vlm-HYBRID_Q4MLP.gguf" in gpu_files
    assert "diga_cell/best.pt" in gpu_files

    only_layout = DL.select_files("gpu", components=["layout"])
    assert only_layout == ["diga_layout/best.pt", "diga_layout/model.onnx", "diga_layout/meta.json"]

    with pytest.raises(ValueError, match="Unknown preset"):
        DL.select_files("tpu")


def test_download_models_manifest_verify_skip_and_cross_origin_auth_strip(tmp_path: Path):
    payloads = {
        "diga_layout/model.onnx": b"onnx-layout-bytes",
        "diga_layout/meta.json": b'{"version": 1}',
    }
    manifest = {
        "version": 1,
        "files": {
            rel: {
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "presets": ["cpu", "gpu", "all"],
            }
            for rel, data in payloads.items()
        },
    }
    server_files = {"manifest.json": json.dumps(manifest).encode("utf-8"), **payloads}
    cdn_srv, cdn_url, cdn_seen = _start_cdn_server(payloads)
    hf_srv, hf_url, hf_seen = _start_stub_hf_server(server_files, redirect_target=cdn_url)
    try:
        # 1. Dry-run writes nothing
        dry = DL.download_models(
            preset="cpu",
            repo="org/repo",
            dest=tmp_path,
            endpoint=hf_url,
            token="hf_secret_test",
            dry_run=True,
            progress=lambda _: None,
        )
        assert dry["dry_run"] is True
        assert dry["downloaded"] == 0
        assert len(dry["files"]) == 2
        assert all(f["status"] == "would_download" for f in dry["files"])
        assert not (tmp_path / "diga_layout").exists()

        # 2. Live download follows cross-origin redirect without leaking Authorization header
        res = DL.download_models(
            preset="cpu",
            repo="org/repo",
            dest=tmp_path,
            endpoint=hf_url,
            token="hf_secret_test",
            progress=lambda _: None,
        )
        assert res["downloaded"] == 2
        assert res["skipped"] == 0
        assert (tmp_path / "diga_layout" / "model.onnx").read_bytes() == payloads["diga_layout/model.onnx"]
        assert any(h["auth"] == "Bearer hf_secret_test" for h in hf_seen)
        assert len(cdn_seen) == 2
        assert all(h["auth"] == "" for h in cdn_seen)

        # 3. Second call skips already verified files
        res2 = DL.download_models(
            preset="cpu",
            repo="org/repo",
            dest=tmp_path,
            endpoint=hf_url,
            token="hf_secret_test",
            progress=lambda _: None,
        )
        assert res2["downloaded"] == 0
        assert res2["skipped"] == 2
        assert all(f["status"] == "skipped_verified" for f in res2["files"])
    finally:
        hf_srv.shutdown()
        cdn_srv.shutdown()


def test_download_models_rejects_sha256_mismatch_and_path_traversal(tmp_path: Path):
    good = b"clean-bytes"
    manifest = {
        "files": {
            "diga_layout/meta.json": {
                "size": len(good),
                "sha256": "0" * 64,
                "presets": ["cpu"],
            }
        }
    }
    srv, url, _ = _start_stub_hf_server({
        "manifest.json": json.dumps(manifest).encode("utf-8"),
        "diga_layout/meta.json": good,
    })
    try:
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            DL.download_models(
                preset="cpu",
                repo="org/repo",
                dest=tmp_path,
                endpoint=url,
                progress=lambda _: None,
            )
        assert not (tmp_path / "diga_layout" / "meta.json").exists()
    finally:
        srv.shutdown()

    with pytest.raises(ValueError, match="outside destination"):
        DL._safe_dest_path(tmp_path, "../escape.bin")


def test_cli_models_download_dry_run_json(tmp_path: Path):
    payload = b'{"ok": true}'
    manifest = {
        "files": {
            "diga_layout/meta.json": {
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "presets": ["cpu"],
            }
        }
    }
    srv, url, _ = _start_stub_hf_server({"manifest.json": json.dumps(manifest).encode("utf-8")})
    try:
        env = dict(os.environ)
        env["DIGA_HF_ENDPOINT"] = url
        proc = subprocess.run(
            [
                sys.executable, "-m", "diga.cli", "models", "download",
                "--preset", "cpu", "--repo", "org/repo", "--dest", str(tmp_path),
                "--dry-run", "--json",
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["dry_run"] is True
        assert out["repo"] == "org/repo"
        assert [f["file"] for f in out["files"]] == ["diga_layout/meta.json"]
    finally:
        srv.shutdown()
