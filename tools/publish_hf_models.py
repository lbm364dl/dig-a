#!/usr/bin/env python3
"""Publish promoted dig-a neural model weights and manifest.json to Hugging Face Hub.

Generates SHA-256 checksums for all promoted artifacts (DigaLayoutNet, DigaRestoreNet,
DigaCellNet v2b PyTorch + FP32/INT8 ONNX, and DigaVLM v3 GGUFs + LoRA adapter), writes
a Hugging Face model card (README.md) and manifest.json consumed by `dig-a models download`,
and uploads everything cleanly to Hugging Face Hub.

Defaults to creating/updating a PRIVATE staging repo unless `--public` is passed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from diga.models.download import DEFAULT_HF_REPO, PRESET_FILES  # noqa: E402


MODEL_CARD = """---
license: mit
tags:
  - ocr
  - document-ai
  - historical-documents
  - tables
  - layout-analysis
  - vlm
  - onnx
  - gguf
base_model:
  - datalab-to/chandra-ocr-2
---

# dig-a Custom Neural Suite (`DigaLayoutNet`, `DigaRestoreNet`, `DigaCellNet`, `DigaVLM`)

Purpose-trained neural models for faithful extraction of historical tables, running text, headers, and cell bounding boxes in [`dig-a`](https://github.com/lbm364dl/dig-a). Runs end-to-end on either a single NVIDIA GPU or pure CPU via ONNX Runtime + `llama.cpp` with zero PyTorch dependency.

## Quickstart

```bash
# Pure-CPU install (zero PyTorch, zero CUDA)
pip install -e ".[cpu]"
dig-a models download --preset cpu

# GPU install
pip install -e ".[ml]"
dig-a models download --preset gpu

# Verify installed weights and start the local VLM server
dig-a models status
tools/start_vlm_server.sh        # GPU default (HYBRID_Q4MLP + mmproj-q8_0)
tools/start_vlm_server.sh --cpu  # CPU default (Q4_K_M + mmproj-q8_0)
```

## Included Models & Presets

| Model | Role | Architecture | Artifacts | Presets |
|---|---|---|---|---|
| **DigaLayoutNet v1** | Page regions (`table`, `heading`, `running_head`, `footnote`, `paragraph`, `figure`) + text-line polygons | ConvNeXt-Tiny + FPN + stride-2 DBNet (`28.66M`) | `diga_layout/{best.pt,model.onnx,meta.json}` | `cpu`, `gpu`, `all` |
| **DigaRestoreNet** | Archival scan & phone-photo restoration (illumination, bleed-through, ink) | NAFNet residual U-Net (`19.44M`) | `diga_restore/{best.pt,model.onnx,meta.json}` | `cpu`, `gpu`, `all` |
| **DigaCellNet v2b** | Independent non-VLM historical cell OCR (figures, dittos, superscript keys) | ConvNeXt-Small 2D + 6L Transformer + CTC (`52.41M`) | `diga_cell/{best.pt,encoder*.onnx,decoder_step*.onnx,meta.json}` | `cpu` (INT8), `gpu`, `all` |
| **DigaVLM v3** | Grounded tables (GFT), page blocks, multi-level table structure, zoomed arbitration | LoRA on `Qwen3.5-4B` / `chandra-ocr-2` (`4.69B`) | `diga_vlm/gguf/{diga-vlm-HYBRID_Q4MLP,diga-vlm-Q4_K_M,mmproj-q8_0,mmproj-f16}.gguf` + `best_adapter/` | `cpu` (`Q4_K_M`), `gpu` (`HYBRID_Q4MLP`), `all` |

## Unseen Historical Book Benchmarks (Zero Book Overlap)

All training, validation, and test splits are strictly disjoint by entire book (`src/diga/models/splits.toml`):

- **8-table unseen suite (4 books, RTX A2000 12 GB)**: `90.83%` canonical figure accuracy, `98.98%` row F1, `8/8` reliable boxes in `251.4s` (`-17.0%` vs `Q6_K`), `60.30s` (`15.07s/page`) at 4 concurrent workers (`6.9 GB` peak VRAM).
- **Unseen page blocks & table structure (36 examples, 3 books)**: `100.0%` valid DSL on both tasks (`blocks` `0.7839` kind F1 / `0.7127` text similarity; `structure` `0.8266` role F1 / `0.5517` header-span F1 / `0.8344` cell-span F1, `4.74s` median).
- **Layout & text-line detection (752 unseen pages)**: `0.8161` table F1@0.50 (`0.7807` @0.75), `0.5260` footnote AP (`2.7×` over PP-DocLayoutV3), `0.8005` text-line F1@0.50, `64.2 ms/page` GPU / `752 ms/page` ONNX CPU.
- **Pure-CPU zero-torch end-to-end (`censo-ejidal-mx-1935/p23/t01`)**: `87.9s` total (`0.82s` layout + `83.4s` VLM `Q4_K_M` + `3.25s` CellNet INT8 at `44.3 cells/s`), `100.0%` exact cell & figure accuracy (`144/144`), zero PyTorch loaded.
- **Standalone CellNet v2b (10,000 unseen clean crops)**: `74.82%` exact, `87.39%` exact figures, `82.60%` dittos, `72.35%` footnote-key F1, `254.6 cells/s` GPU (`21–44 cells/s` INT8 ONNX CPU).

## License

MIT License (note: `DigaVLM` weights are fine-tuned from `datalab-to/chandra-ocr-2` / Qwen3.5; review upstream base model terms alongside the MIT license for downstream deployment).
"""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def collect_artifacts(weights_dir: Path) -> list[tuple[str, Path, list[str]]]:
    """Return [(repo_rel_path, resolved_local_path, presets), ...] for all promoted files."""
    preset_membership: dict[str, list[str]] = {}
    ordered_rels: list[str] = []
    for preset_name in ("cpu", "gpu", "all"):
        for rel in PRESET_FILES[preset_name]:
            if rel not in preset_membership:
                preset_membership[rel] = []
                ordered_rels.append(rel)
            preset_membership[rel].append(preset_name)

    items: list[tuple[str, Path, list[str]]] = []
    for rel in ordered_rels:
        p = (weights_dir / rel).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Required weight artifact missing: {weights_dir / rel}")
        items.append((rel, p, preset_membership[rel]))

    adapter_dir = (weights_dir / "diga_vlm" / "best_adapter").resolve()
    if adapter_dir.is_dir():
        for child in sorted(adapter_dir.rglob("*")):
            if child.is_file() and not child.name.startswith("."):
                rel = f"diga_vlm/best_adapter/{child.relative_to(adapter_dir).as_posix()}"
                items.append((rel, child, ["all"]))

    return items


def build_manifest(items: list[tuple[str, Path, list[str]]]) -> dict[str, Any]:
    files_meta: dict[str, Any] = {}
    total_bytes = 0
    for rel, path, presets in items:
        sz = path.stat().st_size
        total_bytes += sz
        print(f"  hashing {rel} ({sz / (1024 * 1024):.1f} MB) ...", flush=True)
        files_meta[rel] = {
            "size": sz,
            "sha256": _sha256_file(path),
            "presets": presets,
        }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_bytes": total_bytes,
        "files": files_meta,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Publish promoted dig-a model weights to Hugging Face Hub.")
    ap.add_argument("--repo", default=DEFAULT_HF_REPO, help=f"HF Hub repo ID (default: {DEFAULT_HF_REPO})")
    ap.add_argument("--weights-dir", default=str(REPO_ROOT / "weights"), help="Local weights directory")
    ap.add_argument("--public", action="store_true", help="Create repo as public (default: private staging)")
    ap.add_argument("--dry-run", action="store_true", help="List artifacts and sizes without hashing or uploading")
    ap.add_argument("--skip-upload", action="store_true", help="Hash and print manifest without uploading")
    args = ap.parse_args()

    weights_dir = Path(args.weights_dir).expanduser().resolve()
    items = collect_artifacts(weights_dir)
    total_mb = sum(p.stat().st_size for _, p, _ in items) / (1024 * 1024)
    print(
        f"Collected {len(items)} artifacts ({total_mb / 1024:.2f} GB) from {weights_dir} "
        f"for {args.repo} (visibility={'public' if args.public else 'private'}):",
        flush=True,
    )
    for rel, path, presets in items:
        print(f"  {rel:52s} {path.stat().st_size / (1024 * 1024):7.1f} MB  presets={','.join(presets)}")

    if args.dry_run:
        return 0

    manifest = build_manifest(items)
    if args.skip_upload:
        print(json.dumps(manifest, indent=2))
        return 0

    from huggingface_hub import CommitOperationAdd, HfApi

    api = HfApi()
    who = api.whoami()["name"]
    print(f"\nAuthenticated to Hugging Face Hub as {who}. Creating/updating {args.repo} ...", flush=True)
    api.create_repo(repo_id=args.repo, repo_type="model", private=not args.public, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="diga_hf_meta_") as td:
        meta_dir = Path(td)
        readme_path = meta_dir / "README.md"
        manifest_path = meta_dir / "manifest.json"
        readme_path.write_text(MODEL_CARD.strip() + "\n", encoding="utf-8")
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        operations = [
            CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=str(readme_path)),
            CommitOperationAdd(path_in_repo="manifest.json", path_or_fileobj=str(manifest_path)),
        ]
        for rel, path, _ in items:
            operations.append(CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(path)))

        print(f"Uploading {len(operations)} files in a single Hugging Face commit ...", flush=True)
        info = api.create_commit(
            repo_id=args.repo,
            repo_type="model",
            operations=operations,
            commit_message="Publish dig-a neural model suite (LayoutNet v1, RestoreNet, CellNet v2b, VLM v3 Ep1)",
        )
        print(f"Commit URL: {info.commit_url}", flush=True)

    print(f"\nDONE: https://huggingface.co/{args.repo} (private={not args.public})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
