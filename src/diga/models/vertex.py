"""Vertex AI Spot A100 training launcher & GCS artifact sync utility.

Submits self-contained training jobs to Google Cloud Vertex AI on NVIDIA A100
GPUs (europe-west4 / us-central1), streaming checkpoints to GCS so Spot
preemptions never lose progress.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from typing import Sequence

DEFAULT_PROJECT = os.environ.get("DIGA_GCP_PROJECT", "")
DEFAULT_REGION = "europe-west4"
DEFAULT_BUCKET = os.environ.get("DIGA_GCS_BUCKET", "")
DEFAULT_IMAGE = "europe-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest"

_WEIGHT_FILE_EXTS = (".pt", ".pth", ".safetensors", ".bin", ".tar", ".tar.gz", ".tgz")


def _require_project(project: str | None) -> str:
    resolved = (
        project if project is not None else (os.environ.get("DIGA_GCP_PROJECT", "") or DEFAULT_PROJECT)
    ).strip()
    if not resolved:
        raise ValueError(
            "Missing GCP project ID. Set DIGA_GCP_PROJECT or pass --project / project=..."
        )
    return resolved


def _require_bucket(bucket: str | None) -> str:
    resolved = (
        bucket if bucket is not None else (os.environ.get("DIGA_GCS_BUCKET", "") or DEFAULT_BUCKET)
    ).strip()
    if not resolved:
        raise ValueError(
            "Missing GCS bucket URI. Set DIGA_GCS_BUCKET or pass --bucket / bucket=... (e.g. gs://my-bucket)"
        )
    return resolved


def upload_code_bundle(repo_root: Path, bucket: str | None = None) -> str:
    """Pack src/diga/models (including splits.toml) into a small tarball and upload to GCS."""
    bucket_uri = _require_bucket(bucket)
    tar_path = Path(tempfile.gettempdir()) / "diga_models_code.tar.gz"
    subprocess.run(
        [
            "tar",
            "--exclude=__pycache__",
            "--exclude=*.pyc",
            "-czf",
            str(tar_path),
            "-C",
            str(repo_root),
            "src/diga/models",
            "pyproject.toml",
        ],
        check=True,
    )
    dst = f"{bucket_uri.rstrip('/')}/code/diga_models_code.tar.gz"
    subprocess.run(["gcloud", "storage", "cp", str(tar_path), dst, "--quiet"], check=True)
    return dst


def upload_dataset_tar(local_dir: Path, name: str, bucket: str | None = None) -> str:
    """Archive a local dataset directory into a single tar and upload to GCS (100x faster than file-by-file)."""
    bucket_uri = _require_bucket(bucket)
    tar_path = Path(tempfile.gettempdir()) / f"diga_data_{name}.tar"
    print(f"Packing {local_dir} -> {tar_path}...", flush=True)
    subprocess.run(["tar", "-cf", str(tar_path), "-C", str(local_dir.parent), local_dir.name], check=True)
    dst = f"{bucket_uri.rstrip('/')}/data/{name}.tar"
    print(f"Uploading {tar_path} -> {dst}...", flush=True)
    subprocess.run(["gcloud", "storage", "cp", str(tar_path), dst, "--quiet"], check=True)
    tar_path.unlink(missing_ok=True)
    return dst


def render_vertex_script(
    *,
    code_gcs: str,
    data_tar_gcs: str,
    gcs_out: str,
    train_cmd: str,
    extra_pip: str = "",
    optional_pip: str = "",
    init_weights_gcs: str | None = None,
    extra_data_tars_gcs: Sequence[str] | None = None,
    uv_python: str | None = None,
    uv_torch_index: str | None = None,
) -> str:
    """Render the self-contained container bash script for Vertex AI training."""
    extra_data_lines: list[str] = []
    for idx, extra_tar in enumerate(extra_data_tars_gcs or []):
        uri = extra_tar.strip()
        if not uri:
            continue
        is_gz = uri.endswith((".tar.gz", ".tgz"))
        local_tar = f"/work/extra_data_{idx}.tar.gz" if is_gz else f"/work/extra_data_{idx}.tar"
        tar_flags = "-xzf" if is_gz else "-xf"
        extra_data_lines.extend(
            [
                f"gsutil -q cp {uri} {local_tar}",
                f"tar {tar_flags} {local_tar} -C /work/data",
                f"rm -f {local_tar}",
            ]
        )

    init_lines: list[str] = []
    if init_weights_gcs:
        w_uri = init_weights_gcs.strip().rstrip("/")
        init_lines.append('echo "=== DOWNLOADING INIT WEIGHTS FROM GCS ==="')
        init_lines.append("mkdir -p /work/init_weights")
        if w_uri.endswith(_WEIGHT_FILE_EXTS):
            init_lines.append(f"gsutil -q cp {w_uri} /work/init_weights/")
            if w_uri.endswith((".tar.gz", ".tgz")):
                fname = w_uri.rsplit("/", 1)[-1]
                init_lines.append(f"tar -xzf /work/init_weights/{fname} -C /work/init_weights && rm -f /work/init_weights/{fname}")
            elif w_uri.endswith(".tar"):
                fname = w_uri.rsplit("/", 1)[-1]
                init_lines.append(f"tar -xf /work/init_weights/{fname} -C /work/init_weights && rm -f /work/init_weights/{fname}")
        else:
            init_lines.append(f"gsutil -m -q rsync -r {w_uri} /work/init_weights")

    if uv_python:
        pip_lines = [
            f'echo "=== BOOTSTRAPPING PYTHON {uv_python} VENV VIA UV ==="',
            "pip install -q uv",
            'export PATH="${HOME:-/root}/.local/bin:${PATH:-}"',
            f"uv venv /work/venv --python {uv_python}",
        ]
        if uv_torch_index:
            pip_lines.append(
                f"uv pip install --python /work/venv/bin/python -q torch torchvision --index-url {uv_torch_index}"
            )
        if extra_pip.strip():
            pip_lines.append(
                f"uv pip install --python /work/venv/bin/python -q {extra_pip.strip()}"
            )
        if optional_pip.strip():
            for pkg in shlex.split(optional_pip.strip()):
                pip_lines.append(
                    f"uv pip install --python /work/venv/bin/python -q {shlex.quote(pkg)} || true"
                )
    else:
        pip_lines = ['echo "=== INSTALLING PYTHON DEPS ==="', "pip install -q --upgrade pip"]
        if extra_pip.strip():
            pip_lines.append(f"pip install -q {extra_pip.strip()}")
        if optional_pip.strip():
            for pkg in shlex.split(optional_pip.strip()):
                pip_lines.append(f"pip install -q {shlex.quote(pkg)} || true")

    data_is_gz = data_tar_gcs.strip().endswith((".tar.gz", ".tgz"))
    data_local = "/work/data.tar.gz" if data_is_gz else "/work/data.tar"
    data_tar_flags = "-xzf" if data_is_gz else "-xf"

    parts = [
        "set -euo pipefail",
        'echo "=== GPU INFO ==="',
        "nvidia-smi",
        "mkdir -p /work/code /work/data /work/out",
        "cd /work",
        "",
        'echo "=== DOWNLOADING CODE & DATA FROM GCS ==="',
        f"gsutil -q cp {code_gcs} /work/code.tar.gz",
        "tar -xzf /work/code.tar.gz -C /work/code",
        f"gsutil -q cp {data_tar_gcs} {data_local}",
        f"tar {data_tar_flags} {data_local} -C /work/data",
        f"rm -f {data_local} /work/code.tar.gz",
        *extra_data_lines,
        "",
        *init_lines,
        "" if init_lines else "",
        "# Pull any prior checkpoints from GCS for seamless Spot resume",
        f"gsutil -m -q rsync -r {gcs_out.rstrip('/')} /work/out || true",
        "",
        *pip_lines,
        "",
        'export PYTHONPATH="/work/code/src:${PYTHONPATH:-}"',
        "export PYTHONUNBUFFERED=1",
        "",
        'echo "=== LAUNCHING TRAINING ==="',
        train_cmd,
        "",
        'echo "=== SYNCING FINAL ARTIFACTS TO GCS ==="',
        f"gsutil -m rsync -r /work/out {gcs_out.rstrip('/')}",
        f'echo "TRAINING_COMPLETE" | gsutil cp - {gcs_out.rstrip("/")}/DONE.txt',
    ]
    return "\n".join(parts)


def submit_vertex_job(
    *,
    display_name: str,
    train_cmd: str,
    data_tar_gcs: str,
    data_dir_name: str,
    gcs_out: str,
    extra_pip: str = "",
    optional_pip: str = "",
    init_weights_gcs: str | None = None,
    extra_data_tars_gcs: Sequence[str] | None = None,
    uv_python: str | None = None,
    uv_torch_index: str | None = None,
    project: str | None = None,
    region: str = DEFAULT_REGION,
    bucket: str | None = None,
    machine_type: str = "a2-highgpu-1g",
    accelerator_type: str = "NVIDIA_TESLA_A100",
    accelerator_count: int = 1,
    timeout_sec: int = 14400,
    strategy: str = "SPOT",
    image_uri: str | None = None,
) -> str:
    """Submit a Vertex AI custom training job that unpacks code+data, trains, and syncs weights to GCS."""
    project_id = _require_project(project)
    bucket_uri = _require_bucket(bucket)
    img = image_uri or (
        DEFAULT_IMAGE
        if region.startswith("europe")
        else "us-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest"
    )
    code_gcs = f"{bucket_uri.rstrip('/')}/code/diga_models_code.tar.gz"
    script = render_vertex_script(
        code_gcs=code_gcs,
        data_tar_gcs=data_tar_gcs,
        gcs_out=gcs_out,
        train_cmd=train_cmd,
        extra_pip=extra_pip,
        optional_pip=optional_pip,
        init_weights_gcs=init_weights_gcs,
        extra_data_tars_gcs=extra_data_tars_gcs,
        uv_python=uv_python,
        uv_torch_index=uv_torch_index,
    )

    yaml_cfg = {
        "workerPoolSpecs": [
            {
                "machineSpec": {
                    "machineType": machine_type,
                    "acceleratorType": accelerator_type,
                    "acceleratorCount": accelerator_count,
                },
                "replicaCount": 1,
                "diskSpec": {
                    "bootDiskType": "pd-ssd",
                    "bootDiskSizeGb": 200,
                },
                "containerSpec": {
                    "imageUri": img,
                    "command": ["bash", "-lc"],
                    "args": [script],
                },
            }
        ],
        "scheduling": {
            "timeout": f"{timeout_sec}s",
            "strategy": strategy,
        },
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
        json.dump(yaml_cfg, tf, indent=2)
        cfg_path = tf.name

    try:
        out = subprocess.check_output(
            [
                "gcloud",
                "ai",
                "custom-jobs",
                "create",
                f"--project={project_id}",
                f"--region={region}",
                f"--display-name={display_name}",
                f"--config={cfg_path}",
                "--format=json",
                "--quiet",
            ],
            text=True,
        )
    finally:
        Path(cfg_path).unlink(missing_ok=True)

    info = json.loads(out)
    job_name = info["name"]
    print(f"Submitted Vertex AI job: {job_name} ({display_name} on {accelerator_count}x {accelerator_type} {strategy} in {region})", flush=True)
    return job_name
