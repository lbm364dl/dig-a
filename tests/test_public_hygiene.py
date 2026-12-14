"""Structural public-release hygiene guards for dig-a.

Prevents personal GCP project/billing IDs, personal email handles, local machine
paths, unignored secrets/weights, or broken wheel packaging metadata from
entering tracked source, tools, or configuration files.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Split-string literals so this guard file never contains the raw forbidden tokens.
FORBIDDEN_SECRETS: tuple[tuple[str, str], ...] = (
    ("project-" + "e1584979", "hardcoded personal GCP project ID"),
    ("904814" + "094975", "hardcoded personal GCP project/bucket number"),
    ("0170A8-" + "238FE7", "hardcoded personal GCP billing ID"),
    ("ctl." + "covaci", "hardcoded personal email handle"),
)

LEGACY_BRAND = "fo" + "lio"

FORBIDDEN_DOC_TOKENS: tuple[tuple[str, str], ...] = (
    ("12r" + "Weya", "private Google Drive folder ID"),
    ("/home/usuario/" + "alvaro-compare", "personal local path alvaro-compare"),
    ("/home/usuario/" + LEGACY_BRAND, "personal local checkout path"),
    ("nc-" + "csic:", "private institutional rclone remote"),
)

PERSONAL_NAME = "cata" + "lin"

ALLOW_SECRET_SCAN_SKIP = frozenset(
    {
        "tests/test_public_hygiene.py",
    }
)

TEXT_SUFFIXES = frozenset(
    {
        "",
        ".py",
        ".sh",
        ".toml",
        ".json",
        ".js",
        ".mjs",
        ".ts",
        ".css",
        ".html",
        ".md",
        ".txt",
        ".yml",
        ".yaml",
        ".cfg",
        ".ini",
    }
)


def _files_to_scan() -> list[Path]:
    """Return tracked files plus src/diga and cleaned release files (deduplicated)."""
    rels: set[str] = set()
    res = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    )
    for ln in res.stdout.splitlines():
        if ln.strip():
            rels.add(ln.strip())

    # Always scan all source modules under src/diga (including untracked new modules)
    for p in (ROOT / "src" / "diga").rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            rels.add(p.relative_to(ROOT).as_posix())

    for extra in (
        "pyproject.toml",
        "README.md",
        "docs/requests.md",
        "docs/custom-models.md",
        "tools/deploy_vlm_v2.sh",
        "tools/launch_vertex_v2.py",
        "tools/check_vertex_jobs.py",
        "tools/publish_hf_models.py",
        "tests/test_flywheel_dataset.py",
        "tests/test_vertex_tools.py",
        "tests/test_models_download.py",
    ):
        if (ROOT / extra).is_file():
            rels.add(extra)

    out: list[Path] = []
    for rel in sorted(rels):
        if rel in ALLOW_SECRET_SCAN_SKIP:
            continue
        p = ROOT / rel
        if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES:
            out.append(p)
    return out


def test_no_personal_gcp_ids_billing_ids_or_email_in_repo():
    hits: list[str] = []
    for path in _files_to_scan():
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(ROOT).as_posix()
        for needle, label in FORBIDDEN_SECRETS:
            if needle in text:
                for lineno, line in enumerate(text.splitlines(), 1):
                    if needle in line:
                        hits.append(f"{rel}:{lineno}: {label}")
    assert not hits, "Forbidden personal/cloud identifiers found:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize(
    "sample_path",
    [
        ".playwright-mcp/",
        ".playwright-mcp/trace.yml",
        ".env",
        ".env.local",
        ".dev.vars",
        "model.gguf",
        "model.onnx",
        "weights.pt",
        "weights.pth",
        "adapter.safetensors",
        "checkpoint.ckpt",
        "gcp-service-account.json",
        "dist/",
        "build/",
    ],
)
def test_gitignore_ignores_secrets_and_model_binaries(sample_path: str):
    res = subprocess.run(
        ["git", "-C", str(ROOT), "check-ignore", "-q", sample_path],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f".gitignore does not ignore {sample_path!r}"


def test_pyproject_package_data_and_extras():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = cfg["project"]
    assert project.get("readme") == "README.md"
    assert (ROOT / "README.md").is_file()
    assert any(dep.split("[", 1)[0].split(">", 1)[0].split("<", 1)[0].split("=", 1)[0].strip() == "numpy" for dep in project["dependencies"])

    extras = project.get("optional-dependencies", {})
    for group in ("cpu", "onnx", "ml", "train"):
        assert group in extras and extras[group], f"Missing optional-dependencies.{group}"

    pkg_data = cfg["tool"]["setuptools"]["package-data"]
    diga_data = set(pkg_data.get("diga", []))
    models_data = set(pkg_data.get("diga.models", []))

    assert "models/splits.toml" in diga_data or "splits.toml" in models_data
    assert "track_site/*.py" in diga_data
    assert "workers/*.py" in diga_data

    # Confirm the actual packaged data files exist on disk
    assert (ROOT / "src" / "diga" / "models" / "splits.toml").is_file()
    assert (ROOT / "src" / "diga" / "track_site" / "sitecustomize.py").is_file()
    assert (ROOT / "src" / "diga" / "workers" / "paddle_worker.py").is_file()


def test_no_hardcoded_local_paths_in_benchmark_or_deploy_script():
    bench_text = (ROOT / "src" / "diga" / "models" / "benchmark.py").read_text(encoding="utf-8")
    for bad in ("~/paddle-gpu-venv", "~/hunyuan-venv", "~/whep-extract", ".whep-extract/locks"):
        assert bad not in bench_text, f"Hardcoded local path {bad!r} still in benchmark.py"

    deploy = ROOT / "tools" / "deploy_vlm_v2.sh"
    syntax = subprocess.run(["bash", "-n", str(deploy)], capture_output=True, text=True, check=False)
    assert syntax.returncode == 0, syntax.stderr

    # Without DIGA_GCS_BUCKET or --gcs-adapter, deploy script must fail cleanly with usage error
    missing = subprocess.run(
        ["bash", str(deploy)],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 2
    assert "DIGA_GCS_BUCKET" in missing.stderr


def test_no_personal_name_or_stale_web_brand_leaks():
    stale_viewer = LEGACY_BRAND + "-viewer"
    wrangler = (ROOT / "src" / "diga" / "web" / "cloudflare" / "wrangler.toml").read_text(encoding="utf-8")
    assert stale_viewer not in wrangler
    pkg_json = (ROOT / "src" / "diga" / "web" / "package.json").read_text(encoding="utf-8")
    assert stale_viewer not in pkg_json

    rx_name = re.compile(re.escape(PERSONAL_NAME), re.IGNORECASE)
    for rel in (
        "src/diga/cost.py",
        "src/diga/viewer_page/js/16-timeline.js",
        "src/diga/viewer_page/js/23-history.js",
    ):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        assert not rx_name.search(txt), f"Personal name still present in {rel}"


def test_zero_legacy_brand_mentions_in_repo():
    rx_legacy = re.compile(re.escape(LEGACY_BRAND), re.IGNORECASE)
    hits: list[str] = []
    for path in _files_to_scan():
        rel = path.relative_to(ROOT).as_posix()
        if rx_legacy.search(rel):
            hits.append(f"{rel}: legacy brand in filename")
        text = path.read_text(encoding="utf-8", errors="ignore")
        if rx_legacy.search(text):
            for lineno, line in enumerate(text.splitlines(), 1):
                if rx_legacy.search(line):
                    hits.append(f"{rel}:{lineno}: legacy brand mention")
    assert not hits, f"Legacy brand mentions found ({len(hits)}):\n  " + "\n  ".join(hits[:25])


def test_no_private_drive_id_or_personal_paths_in_tracked_docs():
    scanned = {p.relative_to(ROOT).as_posix() for p in _files_to_scan()}
    for required in (
        "docs/requests.md",
        "docs/custom-models.md",
        "tools/launch_vertex_v2.py",
        "tools/check_vertex_jobs.py",
        "tests/test_vertex_tools.py",
    ):
        assert required in scanned, f"{required} must be covered by public-hygiene scan"

    res = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "docs/"],
        capture_output=True,
        text=True,
        check=True,
    )
    doc_rels = {ln.strip() for ln in res.stdout.splitlines() if ln.strip()}
    for extra_doc in ("docs/requests.md", "docs/custom-models.md", "README.md"):
        if (ROOT / extra_doc).is_file():
            doc_rels.add(extra_doc)

    hits: list[str] = []
    for rel in sorted(doc_rels):
        p = ROOT / rel
        if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for needle, label in (*FORBIDDEN_SECRETS, *FORBIDDEN_DOC_TOKENS):
            if needle in text:
                for lineno, line in enumerate(text.splitlines(), 1):
                    if needle in line:
                        hits.append(f"{rel}:{lineno}: {label}")
    assert not hits, "Private identifiers or personal paths found in docs:\n  " + "\n  ".join(hits)


def test_words_defaults_and_dataset_extra_lib_and_gitignore_hygiene(monkeypatch, tmp_path: Path):
    from diga import words
    from diga.models import dataset

    # words.LOCK defaults to ~/.cache/dig-a/locks/gpu.lock (no .whep-extract default)
    assert ".whep-extract" not in str(words.LOCK)
    assert words.LOCK == Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"

    monkeypatch.delenv("DIGA_GPU_LOCK", raising=False)
    assert words.gpu_lock().path == Path.home() / ".cache" / "dig-a" / "locks" / "gpu.lock"

    diga_lock = tmp_path / "diga.lock"
    monkeypatch.setenv("DIGA_GPU_LOCK", str(diga_lock))
    assert words.gpu_lock().path == diga_lock

    # words.paddle_python honors DIGA_PADDLE_PYTHON and includes ~/.local/share/dig-a/paddle-venv/bin/python
    assert "~/.local/share/dig-a/paddle-venv/bin/python" in words.PADDLE_PYS
    fake_py = tmp_path / "paddle-py"
    fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    monkeypatch.setenv("DIGA_PADDLE_PYTHON", str(fake_py))
    assert words.paddle_python() == str(fake_py)

    # dataset.py keeps secondary library opt-in via --extra-lib (default None, zero vt-books default)
    ds_text = (ROOT / "src" / "diga" / "models" / "dataset.py").read_text(encoding="utf-8")
    assert "vt-books" not in ds_text
    ap = dataset.build_cli_parser()
    assert ap.parse_args([]).extra_lib is None
    assert ap.parse_args(["--extra-lib", str(tmp_path)]).extra_lib == tmp_path

    # Stale maintainer-only single-file ignores removed from .gitignore
    gi_lines = {ln.strip() for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for stale in ("/hertslet1896_v1.pdf", "/meta*.json", "/.out"):
        assert stale not in gi_lines, f"Stale ignore rule {stale!r} still in .gitignore"
