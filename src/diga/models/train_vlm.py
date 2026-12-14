"""Multi-task A100 LoRA SFT training pipeline for DigaVLM (Qwen3.5-4B / chandra-ocr-2).

Key engineering features:
- Adapts ALL 4 architectural subsystems: Vision Encoder, Vision Merger,
  Gated-DeltaNet Linear-Attention (24 layers), Full-Attention (8 layers), and MLP.
- Masks loss strictly on assistant completion tokens (zero gradient wasted on
  system/user prompt or image pad tokens).
- Gradient checkpointing + BF16 + AdamW + cosine schedule with warmup.
- Automatic GCS sync of checkpoints after every epoch (spot-preemption safe!).
- Periodic validation on unseen books (computing both token NLL and end-to-end
  generated GFT table accuracy!).
"""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Iterator, Sequence

from PIL import Image
import torch
import torch.distributed as dist
import torch.nn.functional as F
from torch.nn.parallel import DistributedDataParallel
from torch.utils.data import Dataset

from .format import parse_table
from .metrics import TableScore, score_table
from .vlm_reader import DEFAULT_BASE_MODEL, QWEN35_LORA_TARGETS, _fit_pixels

try:
    from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss as _LIGER_CE_CLS
except Exception:
    _LIGER_CE_CLS = None

DEFAULT_FOCUS_BOOKS = (
    "tdc-fr-",
    "anuario-es-",
    "tabgencom-fr-",
    "indisch-verslag-",
    "mappas-brasil-",
)


def _estimate_table_cells(rec: dict[str, Any], r_lines: list[str]) -> int:
    if rec.get("n_cells") is not None:
        return int(rec["n_cells"])
    return sum(ln.count("|") for ln in r_lines)


_TASK_VISION_TOKENS: dict[str, int] = {
    "arbitrate": 180,
    "band": 420,
    "text": 520,
    "table": 1200,
    "blocks": 1200,
    "structure": 1200,
}


def _estimate_total_tokens(rec: dict[str, Any]) -> int:
    if rec.get("n_tokens") is not None:
        return int(rec["n_tokens"])
    tgt = str(rec.get("target") or "")
    prompt = str(rec.get("prompt") or "")
    task = str(rec.get("task") or "table")
    vis = _TASK_VISION_TOKENS.get(task, 1200)
    return vis + int((len(prompt) + len(tgt)) / 2.8)


def _is_dense_long_table(rec: dict[str, Any], r_lines: list[str]) -> bool:
    return (_estimate_table_cells(rec, r_lines) >= 300) or (_estimate_total_tokens(rec) >= 2500)


def _resolve_adapter_dir(path: Path) -> Path:
    """Resolve a LoRA adapter directory or weights file to the directory containing adapter_model.safetensors."""
    p = Path(path)
    if p.is_file() and p.name == "adapter_model.safetensors":
        return p.parent
    if (p / "adapter_model.safetensors").exists():
        return p
    if (p / "best_adapter" / "adapter_model.safetensors").exists():
        return p / "best_adapter"
    raise FileNotFoundError(f"adapter_model.safetensors not found under {path}")


def _configure_cuda_perf() -> None:
    """Enable TF32 tensor-core math and cuDNN autotuning."""
    if hasattr(torch.backends, "cuda") and hasattr(torch.backends.cuda, "matmul"):
        torch.backends.cuda.matmul.allow_tf32 = True
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.allow_tf32 = True
        torch.backends.cudnn.benchmark = True
    if hasattr(torch, "set_float32_matmul_precision"):
        torch.set_float32_matmul_precision("high")


def _probe_kernel_backends() -> dict[str, bool]:
    """Report import availability of optional GPU acceleration backends."""
    out: dict[str, bool] = {}
    for name in ("fla", "causal_conv1d", "flash_attn", "liger_kernel", "kernels"):
        try:
            out[name] = importlib.util.find_spec(name) is not None
        except Exception:
            out[name] = False
    return out


def _select_attn_implementation(
    backends: dict[str, bool] | None = None,
    *,
    cuda: bool | None = None,
) -> str:
    """Select flash_attention_2 when flash_attn is importable on CUDA, else sdpa."""
    info = backends if backends is not None else _probe_kernel_backends()
    use_cuda = torch.cuda.is_available() if cuda is None else bool(cuda)
    if use_cuda and info.get("flash_attn", False):
        return "flash_attention_2"
    return "sdpa"


def _build_adamw(
    params: Any,
    *,
    device: torch.device,
    **kwargs: Any,
) -> torch.optim.AdamW:
    """Construct AdamW with fused CUDA kernels when supported."""
    if device.type == "cuda":
        try:
            return torch.optim.AdamW(params, fused=True, **kwargs)
        except (TypeError, RuntimeError):
            pass
    return torch.optim.AdamW(params, **kwargs)


def _resolve_prefetch_workers(prefetch_workers: int | None, device: torch.device) -> int:
    """Resolve background CPU prefetch worker count (4 on CUDA by default, 0 to disable)."""
    if prefetch_workers is not None:
        return max(0, int(prefetch_workers))
    return 4 if device.type == "cuda" else 0


def _epoch_indices(n_samples: int, epoch: int, resume_step_i: int = 0) -> list[tuple[int, int]]:
    """Return deterministic (step_i, dataset_idx) pairs for an epoch, skipping indices[:resume_step_i]."""
    indices = list(range(n_samples))
    random.Random(100 + epoch).shuffle(indices)
    start = max(0, min(int(resume_step_i), len(indices)))
    return [(step_i, indices[step_i]) for step_i in range(start, len(indices))]


def _plan_micro_batches(
    records: Sequence[dict[str, Any]],
    step_indices: Sequence[tuple[int, int]],
    max_batch_tokens: int,
    max_micro_batch: int = 4,
    mega_batch_size: int = 128,
    max_pad_ratio: float = 1.25,
) -> list[list[tuple[int, int]]]:
    """Pack step_indices into length-bucketed micro-batches within mega-batches of 128 samples."""
    steps = list(step_indices)
    if not steps:
        return []
    if max_batch_tokens <= 0 or max_micro_batch <= 1:
        return [[pair] for pair in steps]

    max_mb = max(1, int(max_micro_batch))
    budget = int(max_batch_tokens)
    mega = max(1, int(mega_batch_size))
    pad_cap = max(1.0, float(max_pad_ratio))
    planned: list[list[tuple[int, int]]] = []

    for chunk_idx, start in enumerate(range(0, len(steps), mega)):
        chunk = steps[start : start + mega]
        chunk_sorted = sorted(
            chunk,
            key=lambda pair: (_estimate_total_tokens(records[pair[1]]), pair[0], pair[1]),
        )
        chunk_batches: list[list[tuple[int, int]]] = []
        cur: list[tuple[int, int]] = []
        cur_min_len = 0
        cur_max_len = 0
        for pair in chunk_sorted:
            est = max(1, _estimate_total_tokens(records[pair[1]]))
            cand_max = max(cur_max_len, est)
            if cur and (
                len(cur) >= max_mb
                or cand_max * (len(cur) + 1) > budget
                or cand_max > cur_min_len * pad_cap
            ):
                chunk_batches.append(cur)
                cur = [pair]
                cur_min_len = est
                cur_max_len = est
            else:
                if not cur:
                    cur_min_len = est
                cur.append(pair)
                cur_max_len = cand_max
        if cur:
            chunk_batches.append(cur)

        seed_val = 7919 + chunk_idx * 104729 + chunk[0][0] * 31 + chunk[0][1]
        random.Random(seed_val).shuffle(chunk_batches)
        planned.extend(chunk_batches)
    return planned


def _skip_planned_steps(
    micro_batches: Sequence[list[tuple[int, int]]],
    skip_steps: int,
) -> tuple[list[list[tuple[int, int]]], int]:
    """Skip the first skip_steps samples from a deterministic micro-batch plan."""
    target = max(0, int(skip_steps))
    if target == 0:
        return [list(mb) for mb in micro_batches], 0
    seen = 0
    remaining: list[list[tuple[int, int]]] = []
    for mb in micro_batches:
        mb_len = len(mb)
        if seen + mb_len <= target:
            seen += mb_len
            continue
        if seen < target:
            offset = target - seen
            remaining.append(list(mb[offset:]))
            seen = target
        else:
            remaining.append(list(mb))
    return remaining, seen


def _save_train_state(
    path: Path,
    *,
    epoch: int,
    step_i: int,
    global_update: int,
    optimizer: torch.optim.Optimizer,
    scheduler: torch.optim.lr_scheduler.LRScheduler,
    best_val_loss: float,
    history: list[dict[str, Any]],
) -> None:
    """Atomically save Spot-resumable training state alongside last_adapter."""
    payload = {
        "epoch": int(epoch),
        "step_i": int(step_i),
        "global_update": int(global_update),
        "optimizer": optimizer.state_dict(),
        "scheduler": scheduler.state_dict(),
        "best_val_loss": float(best_val_loss),
        "history": history,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(payload, tmp)
    os.replace(tmp, path)


def _load_train_state(
    path: Path,
    optimizer: torch.optim.Optimizer,
    scheduler: torch.optim.lr_scheduler.LRScheduler,
) -> dict[str, Any]:
    """Restore optimizer, scheduler, and mid-epoch cursor from train_state.pt."""
    state = torch.load(path, map_location="cpu", weights_only=False)
    optimizer.load_state_dict(state["optimizer"])
    scheduler.load_state_dict(state["scheduler"])
    return {
        "start_epoch": int(state.get("epoch", 1)),
        "resume_step_i": int(state.get("step_i", 0)),
        "global_update": int(state.get("global_update", 0)),
        "best_val_loss": float(state.get("best_val_loss", float("inf"))),
        "history": list(state.get("history") or []),
    }


def _resolve_resume_target(out_dir: Path, resume: bool) -> tuple[Path | None, Path | None]:
    """Return (adapter_dir, state_path) to load when --resume is set.

    When both train_state.pt and last_adapter exist, strictly loads last_adapter
    (never best_adapter) so optimizer/scheduler/step cursor match adapter weights 1:1.
    """
    if not resume:
        return None, None
    last_dir = out_dir / "last_adapter"
    state_path = out_dir / "train_state.pt"
    if state_path.exists() and (last_dir / "adapter_model.safetensors").exists():
        return last_dir, state_path
    if (last_dir / "adapter_model.safetensors").exists():
        return last_dir, None
    best_dir = out_dir / "best_adapter"
    if (best_dir / "adapter_model.safetensors").exists():
        return best_dir, None
    return None, None


class _VlmSftDataset(Dataset):
    def __init__(
        self,
        split_dir: Path,
        max_samples: int | None = None,
        seed: int = 42,
        stage2_focus: bool = False,
        focus_books: Sequence[str] | None = None,
        v3_focus: bool = False,
        stratify_tasks: bool = False,
    ):
        self.root = split_dir
        recs = [
            json.loads(ln)
            for ln in (split_dir / "manifest.jsonl").read_text().splitlines()
            if ln.strip()
        ]
        rng = random.Random(seed)
        if stage2_focus or v3_focus:
            # Clean high-res long-context focus:
            # Purge noisy table-task layout blocks (| running_head | / | page |), ungrounded
            # no-box tables, and all-empty skeletons; keep 100% of clean grounded tables and
            # upweight dense long tables (>=300 cells or >=2500 tokens), focus books, degraded
            # phone/extreme pages, and footnote keys. Preserve 100% of Task E (blocks), Task F
            # (structure), and other multi-task records (e.g. cell, page_map) without filtering
            # or down-weighting.
            focus_terms = tuple(
                b.strip() for b in (focus_books if focus_books else DEFAULT_FOCUS_BOOKS) if b.strip()
            )
            focused: list[dict[str, Any]] = []
            for r in recs:
                task = r.get("task", "table")
                img_p = str(r.get("image", ""))
                slug = str(r.get("slug", ""))
                tgt = str(r.get("target", ""))
                if task in ("table", "table_hint"):
                    first_line = tgt.splitlines()[0] if tgt else ""
                    el_low = str(r.get("element", "")).lower()
                    if (
                        "_blocks_" in img_p
                        or el_low in ("footnotes", "head")
                        or el_low.startswith(("footnote", "head"))
                        or "| running_head |" in tgt
                        or "| page |" in tgt
                        or "[" not in first_line
                    ):
                        continue
                    r_lines = [ln for ln in tgt.splitlines() if ln.startswith("R")]
                    if not r_lines:
                        continue
                    emp = sum(1 for ln in r_lines if "|" in ln and not ln.split("|", 1)[1].replace("|", "").strip())
                    if emp / len(r_lines) > 0.5:
                        continue
                    focused.append(r)
                    n_rows = len(r_lines)
                    is_dense_long = _is_dense_long_table(r, r_lines)
                    is_focus_book = any(b == slug or b in slug or b in img_p for b in focus_terms)
                    is_degraded = any(k in img_p for k in ("_phone", "_extreme"))
                    has_key = ("1)" in tgt) or ("2)" in tgt) or ("^" in tgt)
                    has_ditto = bool(r.get("has_ditto")) or any(
                        c.strip() == "»" for ln in r_lines for c in ln.split("|")[1:]
                    )
                    has_multiline = bool(r.get("has_multiline")) or any("\\n" in ln for ln in r_lines)
                    if has_ditto or has_multiline:
                        focused.extend([r, r])
                    elif is_dense_long or n_rows >= 25 or (is_focus_book and (is_degraded or focus_books)) or ("tdc-fr-" in img_p):
                        focused.append(r)
                    elif is_degraded and has_key and rng.random() < 0.6:
                        focused.append(r)
                elif task in ("blocks", "structure"):
                    if tgt.strip():
                        focused.append(r)
                elif task == "arbitrate":
                    if rng.random() < 0.45:
                        focused.append(r)
                elif task == "band":
                    if rng.random() < 0.35:
                        focused.append(r)
                elif task == "text":
                    if rng.random() < 0.25:
                        focused.append(r)
                else:
                    if tgt.strip():
                        focused.append(r)
            recs = focused
        if stratify_tasks and max_samples is not None and len(recs) > max_samples:
            by_task: dict[str, list[dict[str, Any]]] = {}
            for r in recs:
                by_task.setdefault(str(r.get("task", "table")), []).append(r)
            for items in by_task.values():
                rng.shuffle(items)
            selected: list[dict[str, Any]] = []
            task_keys = sorted(by_task.keys())
            cursors = {k: 0 for k in task_keys}
            while len(selected) < max_samples:
                progressed = False
                for k in task_keys:
                    if len(selected) >= max_samples:
                        break
                    idx = cursors[k]
                    if idx < len(by_task[k]):
                        selected.append(by_task[k][idx])
                        cursors[k] = idx + 1
                        progressed = True
                if not progressed:
                    break
            recs = selected
        else:
            rng.shuffle(recs)
            if max_samples is not None and len(recs) > max_samples:
                recs = recs[:max_samples]
        self.records = recs

    def task_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self.records:
            t = str(r.get("task", "table"))
            counts[t] = counts.get(t, 0) + 1
        return {k: counts[k] for k in sorted(counts)}

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        r = self.records[idx]
        img = Image.open(self.root / r["image"]).convert("RGB")
        return {
            "image": img,
            "prompt": r["prompt"],
            "target": r["target"],
            "task": r.get("task", "table"),
        }


def _prepare_sample(
    processor: Any,
    img: Image.Image,
    prompt: str,
    target: str,
    max_pixels: int,
    max_seq_len: int,
) -> dict[str, torch.Tensor] | None:
    """Encode a single (image, prompt, target) with exact assistant-only label masking."""
    rgb = _fit_pixels(img, max_pixels)

    user_msgs = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": rgb},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    full_msgs = user_msgs + [
        {
            "role": "assistant",
            "content": [{"type": "text", "text": target}],
        }
    ]

    prompt_inputs = processor.apply_chat_template(
        user_msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt"
    )
    full_inputs = processor.apply_chat_template(
        full_msgs, tokenize=True, add_generation_prompt=False, return_dict=True, return_tensors="pt"
    )

    prompt_len = prompt_inputs["input_ids"].shape[1]
    full_len = full_inputs["input_ids"].shape[1]
    if full_len > max_seq_len or full_len <= prompt_len + 1:
        return None

    labels = full_inputs["input_ids"].clone()
    labels[:, :prompt_len] = -100
    full_inputs["labels"] = labels
    return full_inputs


_SEQUENCE_PAD_KEYS: dict[str, str] = {
    "input_ids": "pad_id",
    "attention_mask": "zero",
    "labels": "ignore",
    "mm_token_type_ids": "zero",
    "token_type_ids": "zero",
    "position_ids": "zero",
}


def _resolve_pad_token_id(processor: Any) -> int:
    tok = getattr(processor, "tokenizer", processor)
    for attr in ("pad_token_id", "eos_token_id"):
        val = getattr(tok, attr, None)
        if isinstance(val, int) and val >= 0:
            return val
    return 0


def _prepare_batch(
    processor: Any,
    items: Sequence[dict[str, Any]],
    max_pixels: int,
    max_seq_len: int,
) -> dict[str, torch.Tensor] | None:
    """Encode 1 or N samples with right-padding and strict prompt/pad label masking."""
    samples: list[dict[str, Any]] = []
    for item in items:
        try:
            sample = _prepare_sample(
                processor,
                item["image"],
                item["prompt"],
                item["target"],
                max_pixels,
                max_seq_len,
            )
        except Exception:
            continue
        if sample is not None:
            samples.append(sample)

    if not samples:
        return None
    if len(samples) == 1:
        s0 = dict(samples[0])
        if "attention_mask" not in s0 and "input_ids" in s0:
            s0["attention_mask"] = torch.ones_like(s0["input_ids"])
        return s0

    pad_id = _resolve_pad_token_id(processor)
    max_len = max(int(s["input_ids"].shape[1]) for s in samples)

    batch: dict[str, Any] = {}
    keys = list(samples[0].keys())
    if "attention_mask" not in keys:
        keys.append("attention_mask")

    for key in keys:
        if key == "attention_mask":
            tensors = [
                s["attention_mask"] if "attention_mask" in s else torch.ones_like(s["input_ids"])
                for s in samples
            ]
        elif all(key in s for s in samples):
            tensors = [s[key] for s in samples]
        else:
            continue

        first = tensors[0]
        if not isinstance(first, torch.Tensor):
            continue

        pad_mode = _SEQUENCE_PAD_KEYS.get(key)
        if pad_mode is not None and first.ndim == 2 and first.shape[0] == 1:
            if pad_mode == "pad_id":
                fill_val = pad_id
            elif pad_mode == "ignore":
                fill_val = -100
            else:
                fill_val = 0
            out = first.new_full((len(samples), max_len), fill_val)
            for row_i, t in enumerate(tensors):
                seq_len = int(t.shape[1])
                out[row_i, :seq_len] = t[0]
            batch[key] = out
        else:
            batch[key] = torch.cat(tensors, dim=0)

    if "labels" in batch and "attention_mask" in batch:
        batch["labels"] = batch["labels"].masked_fill(batch["attention_mask"] == 0, -100)
    return batch


def _count_valid_samples(batch: dict[str, Any]) -> int:
    """Count samples in a batch with at least one unmasked assistant target token."""
    labels = batch.get("labels")
    if isinstance(labels, torch.Tensor) and labels.ndim == 2 and labels.shape[1] > 1:
        return int((labels[:, 1:] != -100).any(dim=1).sum().item())
    input_ids = batch.get("input_ids")
    if isinstance(input_ids, torch.Tensor) and input_ids.ndim >= 1:
        return int(input_ids.shape[0])
    return 1


class _PrefetchBatchLoader:
    """Prefetch and preprocess micro-batches concurrently on background CPU threads."""

    def __init__(
        self,
        dataset: Any,
        micro_batches: Sequence[list[tuple[int, int]]],
        prepare_fn: Callable[[list[dict[str, Any]]], dict[str, Any] | None],
        *,
        num_workers: int = 0,
        max_prefetch: int | None = None,
    ) -> None:
        self.dataset = dataset
        self.micro_batches = [list(mb) for mb in micro_batches]
        self.prepare_fn = prepare_fn
        self.num_workers = max(0, int(num_workers))
        self.max_prefetch = (
            max(1, int(max_prefetch))
            if max_prefetch is not None
            else max(1, self.num_workers * 2)
        )

    def _load_one(self, mb: list[tuple[int, int]]) -> dict[str, Any] | None:
        items: list[dict[str, Any]] = []
        for _, idx in mb:
            try:
                items.append(self.dataset[idx])
            except Exception:
                continue
        if not items:
            return None
        try:
            return self.prepare_fn(items)
        except Exception:
            return None

    def __len__(self) -> int:
        return len(self.micro_batches)

    def __iter__(self) -> Iterator[tuple[list[tuple[int, int]], dict[str, Any] | None]]:
        if self.num_workers <= 0 or len(self.micro_batches) <= 1:
            for mb in self.micro_batches:
                yield mb, self._load_one(mb)
            return

        pending: deque[tuple[list[tuple[int, int]], Future[dict[str, Any] | None]]] = deque()
        it = iter(self.micro_batches)
        with ThreadPoolExecutor(max_workers=self.num_workers) as pool:
            try:
                for _ in range(min(self.max_prefetch, len(self.micro_batches))):
                    mb = next(it)
                    pending.append((mb, pool.submit(self._load_one, mb)))

                while pending:
                    mb, fut = pending.popleft()
                    nxt = next(it, None)
                    if nxt is not None:
                        pending.append((nxt, pool.submit(self._load_one, nxt)))
                    try:
                        batch = fut.result()
                    except Exception:
                        batch = None
                    yield mb, batch
            finally:
                for _, fut in pending:
                    fut.cancel()


def _try_liger_sample_mean_loss(
    lm_head: Any,
    shift_hidden: torch.Tensor,
    shift_labels: torch.Tensor,
    row_counts: torch.Tensor,
    n_valid_samples: int,
) -> torch.Tensor | None:
    """Compute exact per-sample mean CE via LigerFusedLinearCrossEntropyLoss on CUDA."""
    if _LIGER_CE_CLS is None or not shift_hidden.is_cuda:
        return None
    if not isinstance(lm_head, torch.nn.Linear):
        return None
    try:
        liger_ce = _LIGER_CE_CLS(ignore_index=-100, reduction="mean")
        total_loss = shift_hidden.new_zeros((), dtype=torch.float32)
        weight = lm_head.weight
        bias = lm_head.bias
        for b_idx in range(shift_hidden.shape[0]):
            if int(row_counts[b_idx].item()) == 0:
                continue
            mask_b = shift_labels[b_idx] != -100
            h_b = shift_hidden[b_idx][mask_b]
            y_b = shift_labels[b_idx][mask_b].to(h_b.device)
            if h_b.dtype != weight.dtype:
                h_b = h_b.to(weight.dtype)
            if bias is not None:
                row_loss = liger_ce(weight, h_b, y_b, bias)
            else:
                row_loss = liger_ce(weight, h_b, y_b)
            total_loss = total_loss + row_loss.float()
        return total_loss / n_valid_samples
    except Exception:
        return None


def _chunked_causal_lm_loss(
    model: Any,
    batch: dict[str, Any],
    chunk_size: int = 512,
    use_liger: bool = True,
) -> torch.Tensor:
    """Compute exact per-sample-mean assistant-only causal LM cross-entropy in token chunks.

    Avoids materializing the full [B, L, vocab_size] FP32 logits tensor, and weights each
    sample equally regardless of assistant sequence length so micro-batching matches
    single-sample gradient accumulation exactly.
    """
    labels = batch.get("labels")
    if labels is None:
        return model(**batch).loss

    raw_model = (
        model.module
        if hasattr(model, "module") and not hasattr(model, "get_base_model")
        else model
    )
    active_cfg = getattr(raw_model, "active_peft_config", None)
    if getattr(active_cfg, "is_prompt_learning", False):
        return model(**batch).loss

    base = raw_model.get_base_model() if hasattr(raw_model, "get_base_model") else raw_model
    backbone = getattr(base, "model", None)
    lm_head = getattr(base, "lm_head", None)
    if backbone is None or lm_head is None:
        return model(**batch).loss

    model_inputs = {k: v for k, v in batch.items() if k not in ("labels", "use_cache")}
    outputs = backbone(**model_inputs, use_cache=False)
    hidden = outputs.last_hidden_state if hasattr(outputs, "last_hidden_state") else outputs[0]

    shift_hidden = hidden[:, :-1, :]
    shift_labels = labels[:, 1:].to(shift_hidden.device)
    mask = shift_labels != -100
    row_counts = mask.sum(dim=1)
    n_valid_samples = int((row_counts > 0).sum().item())
    n_valid = int(row_counts.sum().item())
    if n_valid == 0 or n_valid_samples == 0:
        return (hidden.sum() * 0.0).float()

    if use_liger:
        liger_loss = _try_liger_sample_mean_loss(
            lm_head, shift_hidden, shift_labels, row_counts, n_valid_samples
        )
        if liger_loss is not None:
            return liger_loss

    row_denom = row_counts.clamp(min=1).to(dtype=torch.float32).unsqueeze(1).expand_as(shift_labels)
    valid_h = shift_hidden[mask]
    valid_y = shift_labels[mask]
    valid_w = 1.0 / row_denom[mask]

    def _ce_chunk(
        h_chunk: torch.Tensor,
        y_chunk: torch.Tensor,
        w_chunk: torch.Tensor,
    ) -> torch.Tensor:
        tok_loss = F.cross_entropy(lm_head(h_chunk).float(), y_chunk, reduction="none")
        return (tok_loss * w_chunk).sum()

    use_ckpt = torch.is_grad_enabled() and valid_h.requires_grad
    total_loss = valid_h.new_zeros((), dtype=torch.float32)
    step = max(1, int(chunk_size))
    for start in range(0, n_valid, step):
        h_chunk = valid_h[start : start + step]
        y_chunk = valid_y[start : start + step]
        w_chunk = valid_w[start : start + step]
        if use_ckpt:
            chunk_loss = torch.utils.checkpoint.checkpoint(
                _ce_chunk, h_chunk, y_chunk, w_chunk, use_reentrant=False
            )
        else:
            chunk_loss = _ce_chunk(h_chunk, y_chunk, w_chunk)
        total_loss = total_loss + chunk_loss
    return total_loss / n_valid_samples


class _ChunkedLossDDPWrapper(torch.nn.Module):
    """Wrap a PEFT model so DistributedDataParallel runs _chunked_causal_lm_loss inside forward()."""

    def __init__(self, peft_model: torch.nn.Module, chunk_size: int = 512) -> None:
        super().__init__()
        self.peft_model = peft_model
        self.chunk_size = chunk_size

    def forward(self, batch: dict[str, Any]) -> torch.Tensor:
        return _chunked_causal_lm_loss(self.peft_model, batch, chunk_size=self.chunk_size)


def _sync_gcs(local_dir: Path, gcs_uri: str | None) -> None:
    """Sync adapter dirs first, then commit train_state.pt and history.json last."""
    if not gcs_uri:
        return
    base_uri = gcs_uri.rstrip("/")

    def _run_gsutil(cmd: list[str], label: str) -> bool:
        try:
            res = subprocess.run(cmd, check=False, capture_output=True, text=True)
        except Exception as exc:
            print(f"  [WARN] GCS sync failed for {label}: {exc}", flush=True)
            return False
        if res.returncode != 0:
            lines = (res.stderr or res.stdout or "").strip().splitlines()
            tail = lines[-1] if lines else f"exit={res.returncode}"
            print(
                f"  [WARN] GCS sync non-zero ({res.returncode}) for {label}: {tail}",
                flush=True,
            )
            return False
        return True

    last_adapter_ok = True
    for subdir in ("best_adapter", "last_adapter"):
        src_dir = local_dir / subdir
        if src_dir.is_dir():
            ok = _run_gsutil(
                ["gsutil", "-m", "rsync", "-r", str(src_dir), f"{base_uri}/{subdir}"],
                subdir,
            )
            if subdir == "last_adapter" and not ok:
                last_adapter_ok = False

    if not last_adapter_ok:
        print(
            "  [WARN] Skipping train_state.pt / history.json upload because last_adapter sync failed",
            flush=True,
        )
        return

    for fname in ("train_state.pt", "history.json"):
        src_file = local_dir / fname
        if src_file.is_file():
            _run_gsutil(
                ["gsutil", "cp", str(src_file), f"{base_uri}/{fname}"],
                fname,
            )


class _AsyncGcsSyncer:
    """Stage checkpoints under out/.gcs_stage and upload to GCS on a background thread."""

    def __init__(self, out_dir: Path, gcs_uri: str | None) -> None:
        self.out_dir = Path(out_dir)
        self.gcs_uri = gcs_uri
        self.stage_root = self.out_dir / ".gcs_stage"
        self._thread: threading.Thread | None = None
        self._seq = 0

    def wait(self) -> None:
        """Join any in-flight background GCS upload."""
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def _snapshot(self) -> Path:
        self._seq += 1
        snap_dir = self.stage_root / f"snap_{self._seq}"
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)
        snap_dir.mkdir(parents=True, exist_ok=True)
        for subdir in ("best_adapter", "last_adapter"):
            src = self.out_dir / subdir
            if src.is_dir():
                shutil.copytree(src, snap_dir / subdir)
        for fname in ("train_state.pt", "history.json"):
            src_file = self.out_dir / fname
            if src_file.is_file():
                shutil.copy2(src_file, snap_dir / fname)
        return snap_dir

    def _upload_and_cleanup(self, snap_dir: Path) -> None:
        try:
            _sync_gcs(snap_dir, self.gcs_uri)
        finally:
            shutil.rmtree(snap_dir, ignore_errors=True)

    def submit(self) -> None:
        """Wait for prior uploads, copy artifacts into a snapshot dir, and upload asynchronously."""
        if not self.gcs_uri:
            return
        self.wait()
        snap_dir = self._snapshot()
        t = threading.Thread(
            target=self._upload_and_cleanup,
            args=(snap_dir,),
            name=f"diga-gcs-sync-{self._seq}",
        )
        t.start()
        self._thread = t

    def close(self) -> None:
        """Wait for any pending upload and remove the staging directory."""
        self.wait()
        shutil.rmtree(self.stage_root, ignore_errors=True)


def _interleaved_val_indices(val_ds: _VlmSftDataset, max_items: int) -> list[int]:
    """Select up to max_items validation indices round-robin across tasks."""
    limit = min(len(val_ds), max(0, int(max_items)))
    if limit == 0:
        return []
    by_task: dict[str, list[int]] = {}
    for idx, rec in enumerate(val_ds.records):
        by_task.setdefault(str(rec.get("task", "table")), []).append(idx)
    if len(by_task) <= 1:
        return list(range(limit))
    task_keys = sorted(by_task.keys())
    cursors = {k: 0 for k in task_keys}
    out: list[int] = []
    while len(out) < limit:
        progressed = False
        for k in task_keys:
            if len(out) >= limit:
                break
            pos = cursors[k]
            if pos < len(by_task[k]):
                out.append(by_task[k][pos])
                cursors[k] = pos + 1
                progressed = True
        if not progressed:
            break
    return out


@torch.inference_mode()
def _eval_val_loss_by_task(
    model: Any,
    processor: Any,
    val_ds: _VlmSftDataset,
    device: torch.device,
    max_pixels: int,
    max_seq_len: int,
    max_items: int = 90,
) -> tuple[float, dict[str, float]]:
    model.eval()
    total_loss = 0.0
    n = 0
    task_loss: dict[str, float] = {}
    task_n: dict[str, int] = {}
    for idx in _interleaved_val_indices(val_ds, max_items):
        item = val_ds[idx]
        task = str(item.get("task", "table"))
        batch = _prepare_sample(
            processor, item["image"], item["prompt"], item["target"], max_pixels, max_seq_len
        )
        if batch is None:
            continue
        batch = {k: v.to(device) if hasattr(v, "to") else v for k, v in batch.items()}
        with torch.autocast(device_type="cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"):
            loss = _chunked_causal_lm_loss(model, batch)
        if torch.isfinite(loss):
            val = float(loss.item())
            total_loss += val
            n += 1
            task_loss[task] = task_loss.get(task, 0.0) + val
            task_n[task] = task_n.get(task, 0) + 1
        del loss, batch
    per_task = {t: round(task_loss[t] / task_n[t], 4) for t in sorted(task_n) if task_n[t] > 0}
    return total_loss / max(1, n), per_task


@torch.inference_mode()
def _eval_val_loss(
    model: Any,
    processor: Any,
    val_ds: _VlmSftDataset,
    device: torch.device,
    max_pixels: int,
    max_seq_len: int,
    max_items: int = 80,
) -> float:
    loss, _ = _eval_val_loss_by_task(
        model, processor, val_ds, device, max_pixels, max_seq_len, max_items=max_items
    )
    return loss


@torch.inference_mode()
def _eval_val_generation(
    model: Any,
    processor: Any,
    val_ds: _VlmSftDataset,
    device: torch.device,
    max_pixels: int,
    max_tables: int = 10,
) -> dict[str, float]:
    model.eval()
    agg = TableScore()
    done = 0
    for idx in range(len(val_ds)):
        if done >= max_tables:
            break
        r = val_ds.records[idx]
        if r.get("task") not in ("table", "table_hint"):
            continue
        img = _fit_pixels(Image.open(val_ds.root / r["image"]).convert("RGB"), max_pixels)
        msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": img},
                    {"type": "text", "text": r["prompt"]},
                ],
            }
        ]
        inp = processor.apply_chat_template(
            msgs, tokenize=False, add_generation_prompt=True
        ) + "COLS: label["
        inp = processor(text=[inp], images=[img], return_tensors="pt")
        inp = {k: v.to(device) if hasattr(v, "to") else v for k, v in inp.items()}
        start = inp["input_ids"].shape[1]
        eos_ids = [
            i for i in (getattr(processor.tokenizer, "eos_token_id", None), 248044) if isinstance(i, int)
        ]
        out = model.generate(
            **inp, max_new_tokens=4400, do_sample=False, repetition_penalty=1.02, eos_token_id=eos_ids or None
        )
        txt = "COLS: label[" + processor.decode(out[0, start:], skip_special_tokens=True)
        if "</think>" in txt:
            txt = txt.split("</think>", 1)[1]
        pred_p = parse_table(txt)
        gt_p = parse_table(r["target"])
        agg.add(
            score_table(
                pred_p["rows"],
                gt_p["rows"],
                pred_cell_boxes=pred_p["cell_boxes"],
                gt_cell_boxes=gt_p["cell_boxes"],
            )
        )
        done += 1
    return agg.summary()


def _load_base_vlm(
    model_cls: Any,
    base_model: str,
    *,
    device: torch.device,
    local_rank: int = 0,
    no_kernels: bool = False,
    is_main: bool = True,
) -> tuple[Any, dict[str, Any]]:
    """Load base VLM with optimal attention and hub kernels, falling back cleanly."""
    backends = _probe_kernel_backends()
    attn_impl = _select_attn_implementation(backends, cuda=(device.type == "cuda"))
    use_kernels = (not no_kernels) and (device.type == "cuda")

    load_kwargs: dict[str, Any] = {
        "dtype": torch.bfloat16,
        "device_map": {"": local_rank} if device.type == "cuda" else None,
        "attn_implementation": attn_impl,
        "use_kernels": use_kernels,
    }

    try:
        model = model_cls.from_pretrained(base_model, **load_kwargs)
    except Exception as exc:
        if use_kernels:
            if is_main:
                print(
                    f"  [WARN] from_pretrained with use_kernels=True failed ({exc}); retrying without hub kernels",
                    flush=True,
                )
            load_kwargs.pop("use_kernels", None)
            use_kernels = False
            try:
                model = model_cls.from_pretrained(base_model, **load_kwargs)
            except Exception as exc2:
                if attn_impl == "flash_attention_2":
                    if is_main:
                        print(
                            f"  [WARN] flash_attention_2 load failed ({exc2}); falling back to sdpa",
                            flush=True,
                        )
                    attn_impl = "sdpa"
                    load_kwargs["attn_implementation"] = attn_impl
                    model = model_cls.from_pretrained(base_model, **load_kwargs)
                else:
                    raise
        elif attn_impl == "flash_attention_2":
            if is_main:
                print(
                    f"  [WARN] flash_attention_2 load failed ({exc}); falling back to sdpa",
                    flush=True,
                )
            attn_impl = "sdpa"
            load_kwargs["attn_implementation"] = attn_impl
            model = model_cls.from_pretrained(base_model, **load_kwargs)
        else:
            raise

    status = {
        "attn": attn_impl,
        "use_kernels": use_kernels,
        "fla": backends["fla"],
        "causal_conv1d": backends["causal_conv1d"],
        "flash_attn": backends["flash_attn"],
        "liger_kernel": backends["liger_kernel"],
    }
    if is_main:
        print(
            f"Kernel backends: attn={status['attn']} use_kernels={status['use_kernels']} "
            f"fla={status['fla']} causal_conv1d={status['causal_conv1d']} "
            f"flash_attn={status['flash_attn']} liger_kernel={status['liger_kernel']}",
            flush=True,
        )
    return model, status


def _finish_optimizer_step(
    trainable_params: list[torch.nn.Parameter],
    opt: torch.optim.Optimizer,
    sched: torch.optim.lr_scheduler.LRScheduler,
    *,
    accum: int,
    grad_accum: int,
) -> None:
    """Normalize accumulated gradients to exact sample mean, clip, and step optimizer."""
    if accum > 0 and accum != grad_accum:
        scale = float(grad_accum) / float(accum)
        for p in trainable_params:
            if p.grad is not None:
                p.grad.mul_(scale)
    torch.nn.utils.clip_grad_norm_(trainable_params, 1.0)
    opt.step()
    sched.step()
    opt.zero_grad(set_to_none=True)


def train(args: argparse.Namespace) -> None:
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForImageTextToText, AutoProcessor

    world_size = int(os.environ.get("WORLD_SIZE", "1"))
    rank = int(os.environ.get("RANK", "0"))
    local_rank = int(os.environ.get("LOCAL_RANK", "0"))
    is_ddp = world_size > 1
    is_main = rank == 0
    ddp_initialized = False
    gcs_syncer: _AsyncGcsSyncer | None = None

    if is_ddp:
        if torch.cuda.is_available():
            torch.cuda.set_device(local_rank)
            device = torch.device(f"cuda:{local_rank}")
            backend = "nccl"
        else:
            device = torch.device("cpu")
            backend = "gloo"
        dist.init_process_group(backend=backend)
        ddp_initialized = True
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    try:
        if device.type == "cuda":
            _configure_cuda_perf()

        if is_main:
            args.out.mkdir(parents=True, exist_ok=True)
            gcs_syncer = _AsyncGcsSyncer(args.out, args.gcs_out)
        if is_ddp:
            dist.barrier()

        if is_main:
            print(
                f"Loading base model {args.base_model} on {device}"
                + (f" (DDP world_size={world_size})" if is_ddp else "")
                + "...",
                flush=True,
            )
        processor = AutoProcessor.from_pretrained(args.base_model)
        model, _ = _load_base_vlm(
            AutoModelForImageTextToText,
            args.base_model,
            device=device,
            local_rank=local_rank,
            no_kernels=bool(getattr(args, "no_kernels", False)),
            is_main=is_main,
        )
        model.config.use_cache = False
        if hasattr(model, "gradient_checkpointing_enable"):
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})

        # Find which target modules actually exist in this model cleanly
        present_names = {
            name.split(".")[-1] for name, mod in model.named_modules() if isinstance(mod, torch.nn.Linear)
        }
        targets = [t for t in QWEN35_LORA_TARGETS if t in present_names]
        if is_main:
            print(f"LoRA r={args.lora_r} alpha={args.lora_alpha} targets={targets}", flush=True)

        lcfg = LoraConfig(
            r=args.lora_r,
            lora_alpha=args.lora_alpha,
            lora_dropout=0.05,
            target_modules=targets,
            bias="none",
            task_type="CAUSAL_LM",
        )
        model = get_peft_model(model, lcfg)
        if is_main:
            model.print_trainable_parameters()

        # Resume from latest adapter checkpoint on Spot restart (takes precedence over --init-from)
        resume_dir, resume_state_path = _resolve_resume_target(args.out, args.resume)
        resuming = resume_dir is not None
        warm_started = False

        if resuming and resume_dir is not None:
            from peft import set_peft_model_state_dict
            from safetensors.torch import load_file

            if is_main:
                print(f"Resuming adapter weights from {resume_dir}", flush=True)
            set_peft_model_state_dict(model, load_file(str(resume_dir / "adapter_model.safetensors")))
        elif args.init_from is not None:
            from peft import set_peft_model_state_dict
            from safetensors.torch import load_file

            init_dir = _resolve_adapter_dir(Path(args.init_from))
            cfg_file = init_dir / "adapter_config.json"
            if cfg_file.exists():
                init_acfg = json.loads(cfg_file.read_text())
                if init_acfg.get("r") is not None and int(init_acfg["r"]) != int(args.lora_r):
                    raise ValueError(
                        f"LoRA rank mismatch in --init-from {init_dir}: "
                        f"adapter has r={init_acfg['r']}, CLI has --lora-r={args.lora_r}"
                    )
            if is_main:
                print(f"Warm-starting LoRA adapter weights from {init_dir}", flush=True)
            set_peft_model_state_dict(model, load_file(str(init_dir / "adapter_model.safetensors")))
            warm_started = True

        ddp_model: DistributedDataParallel | None = None
        if is_ddp:
            ddp_kwargs: dict[str, Any] = {"find_unused_parameters": False}
            if device.type == "cuda":
                ddp_kwargs["device_ids"] = [local_rank]
                ddp_kwargs["output_device"] = local_rank
            ddp_model = DistributedDataParallel(_ChunkedLossDDPWrapper(model), **ddp_kwargs)

        focus_list = (
            [s.strip() for s in args.focus_books.split(",") if s.strip()]
            if getattr(args, "focus_books", None)
            else None
        )
        v3_focus = bool(getattr(args, "v3_focus", False))
        max_batch_tokens = int(getattr(args, "max_batch_tokens", 0) or 0)
        max_micro_batch = max(1, int(getattr(args, "max_micro_batch", 4) or 4))
        prefetch_workers = _resolve_prefetch_workers(getattr(args, "prefetch_workers", None), device)

        train_ds = _VlmSftDataset(
            args.data / "train",
            max_samples=args.max_train_samples,
            seed=42,
            stage2_focus=args.stage2_focus,
            focus_books=focus_list,
            v3_focus=v3_focus,
        )
        val_ds = _VlmSftDataset(args.data / "val", max_samples=250, seed=123, stratify_tasks=True)
        if is_main:
            print(
                f"DigaVLM SFT: train={len(train_ds)} val={len(val_ds)} grad_accum={args.grad_accum} "
                f"max_seq_len={args.max_seq_len} max_batch_tokens={max_batch_tokens} "
                f"max_micro_batch={max_micro_batch} prefetch_workers={prefetch_workers} "
                f"stage2={args.stage2_focus} v3_focus={v3_focus} "
                f"focus_books={focus_list} train_tasks={train_ds.task_counts()} val_tasks={val_ds.task_counts()}",
                flush=True,
            )

        trainable_params = [p for p in model.parameters() if p.requires_grad]
        opt = _build_adamw(
            trainable_params,
            device=device,
            lr=args.lr,
            weight_decay=0.01,
            betas=(0.9, 0.95),
        )

        updates_per_epoch = max(1, len(train_ds) // args.grad_accum)
        total_updates = args.epochs * updates_per_epoch
        warmup_updates = max(20, int(total_updates * 0.06))

        def lr_fn(u: int) -> float:
            if u < warmup_updates:
                return float(u + 1) / float(warmup_updates)
            prog = min(1.0, (u - warmup_updates) / max(1, total_updates - warmup_updates))
            return 0.05 + 0.95 * 0.5 * (1.0 + math.cos(math.pi * prog))

        sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_fn)

        best_val_loss = float("inf")
        history: list[dict[str, Any]] = []
        global_update = 0
        start_epoch = 1
        resume_step_i = 0

        if resuming and resume_state_path is not None:
            restored = _load_train_state(resume_state_path, opt, sched)
            start_epoch = restored["start_epoch"]
            resume_step_i = restored["resume_step_i"]
            global_update = restored["global_update"]
            best_val_loss = restored["best_val_loss"]
            history = restored["history"]
            if is_main:
                print(
                    f"Resumed Spot state from {resume_state_path}: "
                    f"start_epoch={start_epoch} resume_step_i={resume_step_i} "
                    f"global_update={global_update} best_val_loss={best_val_loss:.4f}",
                    flush=True,
                )

        if warm_started:
            if is_main:
                # Seed baseline best_adapter and starting val_loss before fine-tuning
                if hasattr(model, "gradient_checkpointing_disable"):
                    model.gradient_checkpointing_disable()
                model.config.use_cache = True
                init_val_loss, init_by_task = _eval_val_loss_by_task(
                    model, processor, val_ds, device, args.max_pixels, args.max_seq_len, max_items=90
                )
                if hasattr(model, "gradient_checkpointing_enable"):
                    model.gradient_checkpointing_enable(
                        gradient_checkpointing_kwargs={"use_reentrant": False}
                    )
                best_val_loss = init_val_loss
                model.save_pretrained(args.out / "best_adapter")
                processor.save_pretrained(args.out / "best_adapter")
                init_rec: dict[str, Any] = {
                    "epoch": 0,
                    "train_loss": None,
                    "val_loss": round(init_val_loss, 4),
                    **{f"val_loss_{t}": v for t, v in init_by_task.items()},
                    "init_from": str(args.init_from),
                }
                history.append(init_rec)
                task_parts = " ".join(f"val_loss_{t}={v:.4f}" for t, v in init_by_task.items())
                print(
                    f"=== [INIT EVAL] val_loss={init_val_loss:.4f}"
                    + (f" ({task_parts})" if task_parts else "")
                    + " (seeded best_adapter) ===",
                    flush=True,
                )
            if is_ddp:
                dist.barrier()

        def _prepare_items(items: list[dict[str, Any]]) -> dict[str, torch.Tensor] | None:
            return _prepare_batch(processor, items, args.max_pixels, args.max_seq_len)

        def _maybe_log_and_checkpoint(
            *,
            epoch: int,
            samples_processed: int,
            t0: float,
            running_loss: float,
            n_used: int,
            n_skipped: int,
        ) -> None:
            if not is_main:
                return
            if global_update % 25 == 0:
                elapsed = time.time() - t0
                cur_lr = opt.param_groups[0]["lr"]
                print(
                    f"  [ep {epoch} upd {global_update}/{total_updates}] "
                    f"loss={running_loss / max(1, n_used):.4f} lr={cur_lr:.2e} "
                    f"used={n_used} skip={n_skipped} ({elapsed:.0f}s)",
                    flush=True,
                )
            if args.save_every_updates > 0 and global_update % args.save_every_updates == 0:
                model.save_pretrained(args.out / "last_adapter")
                processor.save_pretrained(args.out / "last_adapter")
                _save_train_state(
                    args.out / "train_state.pt",
                    epoch=epoch,
                    step_i=samples_processed,
                    global_update=global_update,
                    optimizer=opt,
                    scheduler=sched,
                    best_val_loss=best_val_loss,
                    history=history,
                )
                (args.out / "history.json").write_text(json.dumps(history, indent=2))
                if gcs_syncer is not None:
                    gcs_syncer.submit()

        for epoch in range(start_epoch, args.epochs + 1):
            model.train()
            if ddp_model is not None:
                ddp_model.train()
            model.config.use_cache = False
            skip_steps = resume_step_i if epoch == start_epoch else 0
            full_steps = _epoch_indices(len(train_ds), epoch, 0)
            all_micro_batches = _plan_micro_batches(
                train_ds.records,
                full_steps,
                max_batch_tokens=max_batch_tokens,
                max_micro_batch=max_micro_batch,
            )
            remaining_mbs, samples_processed = _skip_planned_steps(all_micro_batches, skip_steps)

            t0 = time.time()
            opt.zero_grad(set_to_none=True)
            accum = 0
            running_loss = 0.0
            n_used = 0
            n_skipped = 0

            if is_ddp and ddp_model is not None:
                n_per_rank = len(remaining_mbs) // world_size
                rank_mbs = [remaining_mbs[i * world_size + rank] for i in range(n_per_rank)]
                step_group_sizes = [
                    sum(len(remaining_mbs[i * world_size + r]) for r in range(world_size))
                    for i in range(n_per_rank)
                ]
                loader = _PrefetchBatchLoader(
                    train_ds,
                    rank_mbs,
                    _prepare_items,
                    num_workers=prefetch_workers,
                )
                for mb_idx, (mb, batch) in enumerate(loader):
                    samples_processed += step_group_sizes[mb_idx]
                    local_n = _count_valid_samples(batch) if batch is not None else 0
                    missing_flag = 1 if (batch is None or local_n == 0) else 0
                    meta = torch.tensor([local_n, missing_flag], dtype=torch.long, device=device)
                    dist.all_reduce(meta, op=dist.ReduceOp.SUM)
                    global_n = int(meta[0].item())
                    any_missing = int(meta[1].item()) > 0
                    if any_missing or global_n == 0:
                        n_skipped += len(mb)
                        continue

                    next_accum = accum + global_n
                    will_step = (next_accum >= args.grad_accum) or (mb_idx + 1 == n_per_rank)
                    sync_ctx = nullcontext() if will_step else ddp_model.no_sync()
                    batch_dev = {
                        k: v.to(device, non_blocking=True) if hasattr(v, "to") else v
                        for k, v in batch.items()
                    }
                    with sync_ctx:
                        with torch.autocast(
                            device_type="cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"
                        ):
                            raw_loss = ddp_model(batch_dev)
                            loss = raw_loss * (float(local_n * world_size) / float(args.grad_accum))
                        loss.backward()
                    loss_val = float(raw_loss.detach().item())
                    del batch_dev, raw_loss, loss

                    running_loss += loss_val * local_n
                    n_used += local_n
                    n_skipped += max(0, len(mb) - local_n)
                    accum = next_accum

                    if will_step:
                        _finish_optimizer_step(
                            trainable_params,
                            opt,
                            sched,
                            accum=accum,
                            grad_accum=args.grad_accum,
                        )
                        accum = 0
                        global_update += 1
                        _maybe_log_and_checkpoint(
                            epoch=epoch,
                            samples_processed=samples_processed,
                            t0=t0,
                            running_loss=running_loss,
                            n_used=n_used,
                            n_skipped=n_skipped,
                        )

                if accum > 0:
                    for p in trainable_params:
                        if p.grad is not None:
                            dist.all_reduce(p.grad, op=dist.ReduceOp.AVG)
                    _finish_optimizer_step(
                        trainable_params,
                        opt,
                        sched,
                        accum=accum,
                        grad_accum=args.grad_accum,
                    )
                    accum = 0
                    global_update += 1
            else:
                loader = _PrefetchBatchLoader(
                    train_ds,
                    remaining_mbs,
                    _prepare_items,
                    num_workers=prefetch_workers,
                )
                for mb, batch in loader:
                    samples_processed += len(mb)
                    if batch is None:
                        n_skipped += len(mb)
                        continue

                    n_batch_samples = _count_valid_samples(batch)
                    if n_batch_samples == 0:
                        n_skipped += len(mb)
                        continue

                    raw_loss: torch.Tensor | None = None
                    loss: torch.Tensor | None = None
                    batch_dev: dict[str, Any] | None = None
                    oom_fallback = False
                    try:
                        batch_dev = {
                            k: v.to(device, non_blocking=True) if hasattr(v, "to") else v
                            for k, v in batch.items()
                        }
                        with torch.autocast(
                            device_type="cuda", dtype=torch.bfloat16, enabled=device.type == "cuda"
                        ):
                            raw_loss = _chunked_causal_lm_loss(model, batch_dev)
                            loss = raw_loss * (float(n_batch_samples) / float(args.grad_accum))
                        if not torch.isfinite(loss):
                            del batch_dev, raw_loss, loss
                            n_skipped += len(mb)
                            continue
                        loss.backward()
                        loss_val = float(raw_loss.detach().item())
                        del batch_dev, raw_loss, loss
                        running_loss += loss_val * n_batch_samples
                        n_used += n_batch_samples
                        n_skipped += max(0, len(mb) - n_batch_samples)
                        accum += n_batch_samples
                    except torch.cuda.OutOfMemoryError:
                        del batch_dev, raw_loss, loss
                        if torch.cuda.is_available():
                            torch.cuda.empty_cache()
                        if len(mb) > 1:
                            oom_fallback = True
                            print(
                                f"  [WARN] CUDA OOM on micro-batch of {len(mb)} at ep={epoch} "
                                f"pos={samples_processed}; splitting to single-sample fallback",
                                flush=True,
                            )
                        else:
                            print(
                                f"  [WARN] CUDA OOM at ep={epoch} step={mb[0][0]}; skipping sample and clearing cache",
                                flush=True,
                            )
                            n_skipped += 1
                            continue

                    if oom_fallback:
                        for single_step_i, single_idx in mb:
                            try:
                                s_item = train_ds[single_idx]
                                s_batch = _prepare_sample(
                                    processor,
                                    s_item["image"],
                                    s_item["prompt"],
                                    s_item["target"],
                                    args.max_pixels,
                                    args.max_seq_len,
                                )
                            except Exception:
                                n_skipped += 1
                                continue
                            if s_batch is None:
                                n_skipped += 1
                                continue
                            s_dev: dict[str, Any] | None = None
                            s_raw: torch.Tensor | None = None
                            s_loss: torch.Tensor | None = None
                            try:
                                s_dev = {
                                    k: v.to(device, non_blocking=True) if hasattr(v, "to") else v
                                    for k, v in s_batch.items()
                                }
                                with torch.autocast(
                                    device_type="cuda",
                                    dtype=torch.bfloat16,
                                    enabled=device.type == "cuda",
                                ):
                                    s_raw = _chunked_causal_lm_loss(model, s_dev)
                                    s_loss = s_raw / args.grad_accum
                                if not torch.isfinite(s_loss):
                                    del s_dev, s_raw, s_loss
                                    n_skipped += 1
                                    continue
                                s_loss.backward()
                                s_val = float(s_raw.detach().item())
                                del s_dev, s_raw, s_loss
                                running_loss += s_val
                                n_used += 1
                                accum += 1
                            except torch.cuda.OutOfMemoryError:
                                del s_dev, s_raw, s_loss
                                if torch.cuda.is_available():
                                    torch.cuda.empty_cache()
                                print(
                                    f"  [WARN] CUDA OOM at ep={epoch} step={single_step_i}; skipping sample and clearing cache",
                                    flush=True,
                                )
                                n_skipped += 1
                                continue

                    if accum >= args.grad_accum:
                        _finish_optimizer_step(
                            trainable_params,
                            opt,
                            sched,
                            accum=accum,
                            grad_accum=args.grad_accum,
                        )
                        accum = 0
                        global_update += 1
                        _maybe_log_and_checkpoint(
                            epoch=epoch,
                            samples_processed=samples_processed,
                            t0=t0,
                            running_loss=running_loss,
                            n_used=n_used,
                            n_skipped=n_skipped,
                        )

                if accum > 0:
                    _finish_optimizer_step(
                        trainable_params,
                        opt,
                        sched,
                        accum=accum,
                        grad_accum=args.grad_accum,
                    )
                    global_update += 1

            if is_ddp:
                dist.barrier()

            if is_main:
                # End-of-epoch validation (disable gradient checkpointing during eval for faster decode)
                if hasattr(model, "gradient_checkpointing_disable"):
                    model.gradient_checkpointing_disable()
                model.config.use_cache = True
                val_loss, val_by_task = _eval_val_loss_by_task(
                    model, processor, val_ds, device, args.max_pixels, args.max_seq_len, max_items=90
                )
                gen_metrics = _eval_val_generation(
                    model, processor, val_ds, device, args.max_pixels, max_tables=6
                )
                if hasattr(model, "gradient_checkpointing_enable"):
                    model.gradient_checkpointing_enable(
                        gradient_checkpointing_kwargs={"use_reentrant": False}
                    )
                dt = time.time() - t0
                rec = {
                    "epoch": epoch,
                    "train_loss": round(running_loss / max(1, n_used), 4),
                    "val_loss": round(val_loss, 4),
                    **{f"val_loss_{t}": v for t, v in val_by_task.items()},
                    "val_gen": {
                        k: round(v, 4) if isinstance(v, float) else v for k, v in gen_metrics.items()
                    },
                    "n_used": n_used,
                    "n_skipped": n_skipped,
                    "sec": round(dt, 1),
                }
                history.append(rec)
                print(f"=== [EPOCH {epoch}/{args.epochs}] {rec} ===", flush=True)

                model.save_pretrained(args.out / "last_adapter")
                processor.save_pretrained(args.out / "last_adapter")
                if val_loss < best_val_loss:
                    best_val_loss = val_loss
                    model.save_pretrained(args.out / "best_adapter")
                    processor.save_pretrained(args.out / "best_adapter")

                _save_train_state(
                    args.out / "train_state.pt",
                    epoch=epoch + 1,
                    step_i=0,
                    global_update=global_update,
                    optimizer=opt,
                    scheduler=sched,
                    best_val_loss=best_val_loss,
                    history=history,
                )
                (args.out / "history.json").write_text(json.dumps(history, indent=2))
                if gcs_syncer is not None:
                    gcs_syncer.submit()

            if is_ddp:
                dist.barrier()
    finally:
        if gcs_syncer is not None:
            gcs_syncer.close()
        if ddp_initialized and dist.is_initialized():
            dist.destroy_process_group()


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--init-from", type=Path, default=None)
    ap.add_argument("--base-model", type=str, default=DEFAULT_BASE_MODEL)
    ap.add_argument("--gcs-out", type=str, default=None)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--grad-accum", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1.5e-4)
    ap.add_argument("--lora-r", type=int, default=64)
    ap.add_argument("--lora-alpha", type=int, default=128)
    ap.add_argument("--max-pixels", type=int, default=2_200_000)
    ap.add_argument("--max-seq-len", type=int, default=8192)
    ap.add_argument("--max-batch-tokens", type=int, default=0)
    ap.add_argument("--max-micro-batch", type=int, default=4)
    ap.add_argument("--prefetch-workers", type=int, default=None)
    ap.add_argument("--no-kernels", action="store_true")
    ap.add_argument("--max-train-samples", type=int, default=None)
    ap.add_argument("--save-every-updates", type=int, default=100)
    ap.add_argument("--stage2-focus", action="store_true")
    ap.add_argument("--v3-focus", action="store_true")
    ap.add_argument("--focus-books", type=str, default=None)
    ap.add_argument("--resume", action="store_true")
    return ap


if __name__ == "__main__":
    train(build_arg_parser().parse_args())
