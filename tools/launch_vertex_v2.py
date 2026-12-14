#!/usr/bin/env python3
"""Launch DigaCellNet v2, DigaVLM v2, and DigaLayoutNet v1 jobs on Vertex AI Spot A100.

Uploads the `src/diga/models` code bundle and harvested dataset tarballs to
GCS, then submits Spot A100 Vertex AI custom jobs with automatic GCS checkpoint
resumption. Use `--dry-run` to inspect all GCS URIs, machine specs, commands,
and rendered container scripts without uploading or submitting.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from diga.models.vertex import (  # noqa: E402
    DEFAULT_BUCKET,
    DEFAULT_IMAGE,
    DEFAULT_PROJECT,
    render_vertex_script,
    submit_vertex_job,
    upload_code_bundle,
    upload_dataset_tar,
)

DEFAULT_CELL_REGION = "europe-west4"
DEFAULT_VLM_REGION = "europe-west4"
DEFAULT_LAYOUT_REGION = "europe-west4"
DEFAULT_VLM_INIT_REL = "weights/diga_vlm_v1/last_adapter"

VLM_UV_PYTHON = "3.12"
VLM_TORCH_INDEX = "https://download.pytorch.org/whl/cu128"

CELL_EXTRA_PIP = "timm rapidfuzz opencv-python-headless pymupdf pillow safetensors"
VLM_EXTRA_PIP = (
    "'transformers>=5.0' 'peft>=0.15' 'accelerate>=1.0' safetensors kernels "
    "qwen-vl-utils rapidfuzz pillow numpy opencv-python-headless"
)
VLM_OPTIONAL_PIP = "flash-linear-attention liger-kernel"
LAYOUT_EXTRA_PIP = "timm opencv-python-headless pymupdf pillow safetensors tomli"

VLM_GPU_SPECS: dict[str, tuple[str, str, int]] = {
    "a100-40": ("a2-highgpu-1g", "NVIDIA_TESLA_A100", 1),
    "a100-80": ("a2-ultragpu-1g", "NVIDIA_A100_80GB", 1),
    "a100-40x2": ("a2-highgpu-2g", "NVIDIA_TESLA_A100", 2),
    "a100-40x4": ("a2-highgpu-4g", "NVIDIA_TESLA_A100", 4),
    "h100-80": ("a3-highgpu-1g", "NVIDIA_H100_80GB", 1),
}


@dataclass(frozen=True)
class JobSpec:
    key: str
    display_name: str
    local_data_dir: Path
    data_dir_name: str
    tar_name: str
    data_tar_gcs: str
    gcs_out: str
    init_weights_gcs: str | None
    extra_pip: str
    train_cmd: str
    region: str
    machine_type: str
    accelerator_type: str
    timeout_sec: int
    accelerator_count: int = 1
    strategy: str = "SPOT"
    uv_python: str | None = None
    uv_torch_index: str | None = None
    optional_pip: str = ""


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


def resolve_image_uri(region: str) -> str:
    if region.startswith("europe"):
        return DEFAULT_IMAGE
    return "us-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest"


def build_job_specs(args: argparse.Namespace) -> list[JobSpec]:
    bucket = _resolve_bucket(args.bucket)
    data_root = args.data_root.expanduser().resolve()
    jobs: list[JobSpec] = []

    if args.job in ("cell", "both", "all"):
        gcs_out = f"{bucket}/weights/diga_cell_v2"
        # train_cell.py hardcodes degrade_prob=0.70 and has no --degrade-prob CLI flag;
        # pass --resume so Spot preemptions continue cleanly from /work/out/last.pt.
        train_cmd = (
            "python3 -m diga.models.train_cell "
            "--data /work/data/cell_crops "
            "--out /work/out "
            "--epochs 20 "
            "--samples-per-epoch 120000 "
            "--batch-size 128 "
            "--lr 6e-4 "
            "--resume "
            "--no-gpu-lock "
            f"--gcs-out {gcs_out}"
        )
        jobs.append(
            JobSpec(
                key="cell",
                display_name="diga-cell-v2-a100",
                local_data_dir=data_root / "cell_crops",
                data_dir_name="cell_crops",
                tar_name="cell_crops_v2",
                data_tar_gcs=f"{bucket}/data/cell_crops_v2.tar",
                gcs_out=gcs_out,
                init_weights_gcs=None,
                extra_pip=CELL_EXTRA_PIP,
                train_cmd=train_cmd,
                region=args.cell_region,
                machine_type="a2-highgpu-1g",
                accelerator_type="NVIDIA_TESLA_A100",
                timeout_sec=14400,
            )
        )

    if args.job in ("vlm", "both", "all"):
        gcs_out = f"{bucket}/weights/diga_vlm_v2"
        vlm_machine, vlm_accel, vlm_accel_count = VLM_GPU_SPECS[args.vlm_gpu]
        raw_init_rel = (
            args.vlm_init_rel
            if getattr(args, "vlm_init_rel", None) is not None
            else os.environ.get("DIGA_VLM_INIT_REL", DEFAULT_VLM_INIT_REL)
        )
        vlm_init_rel = raw_init_rel.strip().lstrip("/")
        vlm_init_gcs = f"{bucket}/{vlm_init_rel}" if vlm_init_rel else None
        vlm_launcher = (
            f"/work/venv/bin/torchrun --standalone --nproc_per_node={vlm_accel_count} "
            "-m diga.models.train_vlm"
            if vlm_accel_count > 1
            else "/work/venv/bin/python -m diga.models.train_vlm"
        )
        train_cmd_parts = [
            "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True",
            vlm_launcher,
            "--data /work/data/vlm_sft",
            "--out /work/out",
        ]
        if vlm_init_gcs:
            train_cmd_parts.append("--init-from /work/init_weights")
        train_cmd_parts.extend(
            [
                "--resume",
                "--epochs 2",
                "--grad-accum 16",
                "--lr 5e-5",
                "--max-pixels 2200000",
                "--max-seq-len 10240",
                "--max-batch-tokens 8192",
                "--max-micro-batch 4",
                "--prefetch-workers 4",
                "--stage2-focus",
                "--save-every-updates 50",
                f"--gcs-out {gcs_out}",
            ]
        )
        train_cmd = " ".join(train_cmd_parts)
        jobs.append(
            JobSpec(
                key="vlm",
                display_name="diga-vlm-v2-a100",
                local_data_dir=data_root / "vlm_sft",
                data_dir_name="vlm_sft",
                tar_name="vlm_sft_v2",
                data_tar_gcs=f"{bucket}/data/vlm_sft_v2.tar",
                gcs_out=gcs_out,
                init_weights_gcs=vlm_init_gcs,
                extra_pip=VLM_EXTRA_PIP,
                optional_pip=VLM_OPTIONAL_PIP,
                train_cmd=train_cmd,
                region=args.vlm_region,
                machine_type=vlm_machine,
                accelerator_type=vlm_accel,
                accelerator_count=vlm_accel_count,
                timeout_sec=57600,
                uv_python=VLM_UV_PYTHON,
                uv_torch_index=VLM_TORCH_INDEX,
            )
        )

    if args.job == "vlm_v3":
        gcs_out = f"{bucket}/weights/diga_vlm_v3"
        vlm_machine, vlm_accel, vlm_accel_count = VLM_GPU_SPECS[args.vlm_gpu]
        raw_init_rel = (
            args.vlm_init_rel
            if getattr(args, "vlm_init_rel", None) is not None
            else os.environ.get("DIGA_VLM_V3_INIT_REL", "weights/diga_vlm_v2/best_adapter")
        )
        vlm_init_rel = raw_init_rel.strip().lstrip("/")
        vlm_init_gcs = f"{bucket}/{vlm_init_rel}" if vlm_init_rel else None
        vlm_launcher = (
            f"/work/venv/bin/torchrun --standalone --nproc_per_node={vlm_accel_count} "
            "-m diga.models.train_vlm"
            if vlm_accel_count > 1
            else "/work/venv/bin/python -m diga.models.train_vlm"
        )
        train_cmd_parts = [
            "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True",
            vlm_launcher,
            "--data /work/data/vlm_sft",
            "--out /work/out",
        ]
        if vlm_init_gcs:
            train_cmd_parts.append("--init-from /work/init_weights")
        train_cmd_parts.extend(
            [
                "--resume",
                "--epochs 2",
                "--grad-accum 16",
                "--lr 4e-5",
                "--max-pixels 2200000",
                "--max-seq-len 10240",
                "--max-batch-tokens 8192",
                "--max-micro-batch 4",
                "--prefetch-workers 4",
                "--v3-focus",
                "--save-every-updates 50",
                f"--gcs-out {gcs_out}",
            ]
        )
        v3_data_dir = (
            data_root / "vlm_sft"
            if (data_root / "vlm_sft" / "train" / "manifest.jsonl").is_file() and data_root.name == "v3"
            else REPO_ROOT / "data" / "v3" / "vlm_sft"
        )
        jobs.append(
            JobSpec(
                key="vlm_v3",
                display_name="diga-vlm-v3-a100",
                local_data_dir=v3_data_dir,
                data_dir_name="vlm_sft",
                tar_name="vlm_sft_v3",
                data_tar_gcs=f"{bucket}/data/vlm_sft_v3.tar",
                gcs_out=gcs_out,
                init_weights_gcs=vlm_init_gcs,
                extra_pip=VLM_EXTRA_PIP,
                optional_pip=VLM_OPTIONAL_PIP,
                train_cmd=" ".join(train_cmd_parts),
                region=args.vlm_region,
                machine_type=vlm_machine,
                accelerator_type=vlm_accel,
                accelerator_count=vlm_accel_count,
                timeout_sec=57600,
                uv_python=VLM_UV_PYTHON,
                uv_torch_index=VLM_TORCH_INDEX,
            )
        )

    if args.job in ("layout", "all"):
        gcs_out = f"{bucket}/weights/diga_layout_v1"
        cmd_parts = [
            "python3 -m diga.models.train_layout",
            "--data /work/data/layout",
            "--out /work/out",
            f"--epochs {args.layout_epochs}",
            f"--batch-size {args.layout_batch_size}",
            f"--lr {args.layout_lr:g}",
        ]
        if args.layout_samples_per_epoch > 0:
            cmd_parts.append(f"--samples-per-epoch {args.layout_samples_per_epoch}")
        cmd_parts.extend(
            [
                "--resume",
                "--no-gpu-lock",
                f"--gcs-out {gcs_out}",
            ]
        )
        jobs.append(
            JobSpec(
                key="layout",
                display_name="diga-layout-v1-a100",
                local_data_dir=data_root / "layout",
                data_dir_name="layout",
                tar_name="layout_v1",
                data_tar_gcs=f"{bucket}/data/layout_v1.tar",
                gcs_out=gcs_out,
                init_weights_gcs=None,
                extra_pip=LAYOUT_EXTRA_PIP,
                train_cmd=" ".join(cmd_parts),
                region=args.layout_region,
                machine_type="a2-highgpu-1g",
                accelerator_type="NVIDIA_TESLA_A100",
                timeout_sec=14400,
                strategy="SPOT",
            )
        )

    return jobs


def validate_local_datasets(jobs: list[JobSpec]) -> None:
    missing: list[str] = []
    for job in jobs:
        for split in ("train", "val"):
            manifest = job.local_data_dir / split / "manifest.jsonl"
            if not manifest.is_file():
                missing.append(f"{job.key}: missing {manifest}")
    if missing:
        raise FileNotFoundError(
            "Harvested v2 dataset(s) incomplete; run harvest or pass --skip-upload:\n  "
            + "\n  ".join(missing)
        )


def print_dry_run(args: argparse.Namespace, jobs: list[JobSpec]) -> None:
    bucket = args.bucket.rstrip("/")
    code_gcs = f"{bucket}/code/diga_models_code.tar.gz"
    print("=== DRY RUN (no uploads, no Vertex AI submissions) ===")
    print(f"project:               {args.project}")
    print(f"CLOUDSDK_CORE_PROJECT: {os.environ.get('CLOUDSDK_CORE_PROJECT')}")
    print(f"bucket:                {bucket}")
    print(f"code_gcs:              {code_gcs}")
    print(f"data_root:             {args.data_root.expanduser().resolve()}")
    print(f"skip_upload:           {args.skip_upload}")
    print(f"jobs:                  {', '.join(j.display_name for j in jobs)}")

    if args.skip_upload:
        print("\n[upload] SKIPPED (--skip-upload): reusing existing code & dataset tarballs in GCS.")
    else:
        print(f"\n[upload] code bundle: {REPO_ROOT / 'src/diga/models'} -> {code_gcs}")
        for job in jobs:
            exists = (job.local_data_dir / "train" / "manifest.jsonl").is_file() and (
                job.local_data_dir / "val" / "manifest.jsonl"
            ).is_file()
            status = "READY" if exists else "MISSING_LOCALLY"
            print(
                f"[upload] dataset tar: {job.local_data_dir} ({status}) -> {job.data_tar_gcs}"
            )

    for job in jobs:
        image_uri = resolve_image_uri(job.region)
        script = render_vertex_script(
            code_gcs=code_gcs,
            data_tar_gcs=job.data_tar_gcs,
            gcs_out=job.gcs_out,
            train_cmd=job.train_cmd,
            extra_pip=job.extra_pip,
            optional_pip=job.optional_pip,
            init_weights_gcs=job.init_weights_gcs,
            uv_python=job.uv_python,
            uv_torch_index=job.uv_torch_index,
        )
        gcloud_cmd = [
            "gcloud",
            "ai",
            "custom-jobs",
            "create",
            f"--project={args.project}",
            f"--region={job.region}",
            f"--display-name={job.display_name}",
            "--config=<temp_job_spec.json>",
            "--format=json",
            "--quiet",
        ]
        print(f"\n==================== JOB: {job.display_name} ====================")
        print(f"region:           {job.region}")
        print(f"machine_type:     {job.machine_type}")
        print(f"accelerator:      {job.accelerator_count}x {job.accelerator_type}")
        print(f"strategy:         {job.strategy}")
        print(f"timeout_sec:      {job.timeout_sec}")
        print(f"image_uri:        {image_uri}")
        print(f"data_tar_gcs:     {job.data_tar_gcs}")
        print(f"init_weights_gcs: {job.init_weights_gcs or '(none)'}")
        print(f"gcs_out:          {job.gcs_out}")
        print(f"uv_python:        {job.uv_python or '(container py310)'}")
        print(f"extra_pip:        {job.extra_pip}")
        print(f"optional_pip:     {job.optional_pip or '(none)'}")
        print(f"train_cmd:        {job.train_cmd}")
        print(f"gcloud_cmd:       {shlex.join(gcloud_cmd)}")
        print("--- rendered Vertex container script ---")
        print(script)
        print("--- end script ---")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(
            "Upload harvested datasets and launch DigaCellNet v2 / DigaVLM v2 / "
            "DigaLayoutNet v1 on Vertex AI Spot A100."
        )
    )
    ap.add_argument(
        "--job",
        choices=("cell", "vlm", "vlm_v3", "layout", "both", "all"),
        default="both",
        help="Which training job(s) to launch: cell, vlm, vlm_v3, layout, both (cell+vlm), or all (default: both).",
    )
    ap.add_argument(
        "--data-root",
        type=Path,
        default=REPO_ROOT / "data" / "v2",
        help="Root directory containing cell_crops/, vlm_sft/, and layout/ (default: <repo>/data/v2).",
    )
    ap.add_argument(
        "--bucket",
        type=str,
        default=None,
        help="Target GCS bucket URI, e.g. gs://<bucket> (default: $DIGA_GCS_BUCKET).",
    )
    ap.add_argument(
        "--project",
        type=str,
        default=None,
        help="GCP project ID (default: $DIGA_GCP_PROJECT).",
    )
    ap.add_argument(
        "--cell-region",
        type=str,
        default=DEFAULT_CELL_REGION,
        help=f"Vertex AI region for DigaCellNet v2 (default: {DEFAULT_CELL_REGION}).",
    )
    ap.add_argument(
        "--vlm-region",
        type=str,
        default=DEFAULT_VLM_REGION,
        help=f"Vertex AI region for DigaVLM v2 (default: {DEFAULT_VLM_REGION}).",
    )
    ap.add_argument(
        "--vlm-gpu",
        choices=tuple(VLM_GPU_SPECS.keys()),
        default="a100-40",
        help="GPU SKU for DigaVLM (default: a100-40).",
    )
    ap.add_argument(
        "--vlm-init-rel",
        type=str,
        default=None,
        help=(
            "Relative GCS path under --bucket for initial VLM adapter weights "
            f"(default: $DIGA_VLM_INIT_REL or {DEFAULT_VLM_INIT_REL}; pass '' to disable)."
        ),
    )
    ap.add_argument(
        "--layout-region",
        type=str,
        default=DEFAULT_LAYOUT_REGION,
        help=f"Vertex AI region for DigaLayoutNet v1 (default: {DEFAULT_LAYOUT_REGION}).",
    )
    ap.add_argument(
        "--layout-epochs",
        type=int,
        default=30,
        help="Training epochs for DigaLayoutNet v1 (default: 30).",
    )
    ap.add_argument(
        "--layout-batch-size",
        type=int,
        default=8,
        help="Batch size for DigaLayoutNet v1 (default: 8).",
    )
    ap.add_argument(
        "--layout-lr",
        type=float,
        default=3e-4,
        help="Peak head learning rate for DigaLayoutNet v1 (default: 3e-4).",
    )
    ap.add_argument(
        "--layout-samples-per-epoch",
        type=int,
        default=0,
        help="Samples per epoch for DigaLayoutNet v1 (default: 0 = full train set).",
    )
    ap.add_argument(
        "--skip-upload",
        action="store_true",
        help="Reuse already-uploaded code and dataset tarballs in GCS.",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print exact GCS URIs, machine specs, commands, and Vertex scripts without uploading or submitting.",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        args.project = _resolve_project(args.project)
        args.bucket = _resolve_bucket(args.bucket)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    os.environ["CLOUDSDK_CORE_PROJECT"] = args.project
    bucket = args.bucket
    jobs = build_job_specs(args)

    if args.dry_run:
        print_dry_run(args, jobs)
        return 0

    if not args.skip_upload:
        validate_local_datasets(jobs)
        code_gcs = upload_code_bundle(REPO_ROOT, bucket=bucket)
        print(f"Uploaded code bundle -> {code_gcs}", flush=True)
        for job in jobs:
            uploaded = upload_dataset_tar(job.local_data_dir, job.tar_name, bucket=bucket)
            print(f"Uploaded {job.key} dataset -> {uploaded}", flush=True)

    submitted: list[tuple[JobSpec, str]] = []
    for job in jobs:
        job_name = submit_vertex_job(
            display_name=job.display_name,
            train_cmd=job.train_cmd,
            data_tar_gcs=job.data_tar_gcs,
            data_dir_name=job.data_dir_name,
            gcs_out=job.gcs_out,
            extra_pip=job.extra_pip,
            optional_pip=job.optional_pip,
            init_weights_gcs=job.init_weights_gcs,
            uv_python=job.uv_python,
            uv_torch_index=job.uv_torch_index,
            project=args.project,
            region=job.region,
            bucket=bucket,
            machine_type=job.machine_type,
            accelerator_type=job.accelerator_type,
            accelerator_count=job.accelerator_count,
            timeout_sec=job.timeout_sec,
            strategy=job.strategy,
        )
        submitted.append((job, job_name))

    print("\n=== SUBMITTED VERTEX AI JOBS ===")
    for job, job_name in submitted:
        print(f"  {job.display_name}: {job_name}")
        print(
            f"    monitor: gcloud ai custom-jobs describe {job_name} "
            f"--project={args.project} --region={job.region}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
