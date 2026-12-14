"""Unit tests for training performance optimizations (CPU-only, no GPU required)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
from typing import Any

from PIL import Image
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"


def _load_launch_v2() -> types.ModuleType:
    path = TOOLS_DIR / "launch_vertex_v2.py"
    spec = importlib.util.spec_from_file_location("_diga_launch_v2_perf", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_diga_launch_v2_perf"] = mod
    spec.loader.exec_module(mod)
    return mod


def _assert_valid_bash(script: str) -> None:
    proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
    assert proc.returncode == 0, f"Invalid bash syntax:\n{proc.stderr}\n---\n{script}"


# ---------------------------------------------------------------------------
# 1. Length-bucketed micro-batch planning, determinism & Spot resume cursor
# ---------------------------------------------------------------------------


def test_plan_micro_batches_bucketing_determinism_and_resume():
    pytest.importorskip("torch")
    from diga.models.train_vlm import (
        _epoch_indices,
        _estimate_total_tokens,
        _plan_micro_batches,
        _skip_planned_steps,
    )

    # Construct 300 records spanning short (~1300 tok), medium (~2600 tok), long (~5000 tok),
    # and oversized (~9000 tok > max_batch_tokens) samples.
    records: list[dict[str, Any]] = []
    for i in range(300):
        bucket = i % 4
        if bucket == 0:
            n_tok = 1300 + (i % 7) * 20
        elif bucket == 1:
            n_tok = 2500 + (i % 5) * 30
        elif bucket == 2:
            n_tok = 4800 + (i % 3) * 100
        else:
            n_tok = 9000
        records.append({"n_tokens": n_tok, "prompt": "p", "target": "t"})

    steps = _epoch_indices(len(records), epoch=1, resume_step_i=0)

    # Legacy mode (max_batch_tokens=0) returns singletons in exact step order.
    legacy = _plan_micro_batches(records, steps, max_batch_tokens=0, max_micro_batch=4)
    assert len(legacy) == len(steps)
    assert all(len(mb) == 1 for mb in legacy)
    assert [mb[0] for mb in legacy] == steps

    # Dynamic micro-batching is strictly deterministic and preserves every sample exactly once.
    plan1 = _plan_micro_batches(records, steps, max_batch_tokens=8192, max_micro_batch=4)
    plan2 = _plan_micro_batches(records, steps, max_batch_tokens=8192, max_micro_batch=4)
    assert plan1 == plan2
    assert len(plan1) < len(steps)

    flat = [pair for mb in plan1 for pair in mb]
    assert len(flat) == len(steps)
    assert sorted(flat) == sorted(steps)

    # Every multi-sample micro-batch respects both max_micro_batch and padded token budget,
    # while oversized single samples are still emitted as singletons.
    saw_multi = False
    saw_oversized_singleton = False
    for mb in plan1:
        assert 1 <= len(mb) <= 4
        lens = [_estimate_total_tokens(records[idx]) for _, idx in mb]
        if len(mb) > 1:
            saw_multi = True
            assert max(lens) * len(mb) <= 8192
            # Length bucketing keeps samples inside each micro-batch closely matched.
            assert max(lens) - min(lens) <= 1500
        elif lens[0] > 8192:
            saw_oversized_singleton = True
    assert saw_multi and saw_oversized_singleton

    # Spot resume skipping exact processed sample cursor splits with zero overlap and zero drops.
    cut_batches = plan1[:17]
    cut_samples = sum(len(mb) for mb in cut_batches)
    remaining, skipped = _skip_planned_steps(plan1, cut_samples)
    assert skipped == cut_samples
    assert remaining == plan1[17:]
    assert [p for mb in cut_batches for p in mb] + [p for mb in remaining for p in mb] == flat

    # Mid-micro-batch cursor slice still covers 100% of samples cleanly.
    mid_cut = cut_samples + 1
    rem_mid, skipped_mid = _skip_planned_steps(plan1, mid_cut)
    assert skipped_mid == mid_cut
    assert len([p for mb in rem_mid for p in mb]) == len(steps) - mid_cut


def test_plan_micro_batches_enforces_max_pad_ratio_and_task_vision_estimates():
    pytest.importorskip("torch")
    from diga.models.train_vlm import _estimate_total_tokens, _plan_micro_batches

    # Small crop tasks (arbitrate/band) estimate far fewer vision tokens than full-page tables.
    arb = {"task": "arbitrate", "prompt": "p" * 100, "target": "t" * 40}
    tbl = {"task": "table", "prompt": "p" * 100, "target": "t" * 40}
    assert _estimate_total_tokens(arb) < _estimate_total_tokens(tbl) - 500

    # Mixed short/long samples must not be packed together when ratio exceeds max_pad_ratio.
    records = [
        {"task": "arbitrate", "prompt": "p" * 100, "target": "t" * 50},
        {"task": "arbitrate", "prompt": "p" * 100, "target": "t" * 80},
        {"task": "table", "prompt": "p" * 100, "target": "t" * 600},
        {"task": "table", "prompt": "p" * 100, "target": "t" * 700},
    ]
    steps = list(enumerate(range(len(records))))
    plan = _plan_micro_batches(
        records, steps, max_batch_tokens=8192, max_micro_batch=4, max_pad_ratio=1.25
    )
    assert len(plan) == 2
    for mb in plan:
        lens = [_estimate_total_tokens(records[idx]) for _, idx in mb]
        assert max(lens) <= min(lens) * 1.25 + 1e-6


# ---------------------------------------------------------------------------
# 2. _prepare_batch: right-padding, -100 masking & vision tensor collation
# ---------------------------------------------------------------------------


def test_prepare_batch_padding_masking_and_filtering():
    torch = pytest.importorskip("torch")
    from diga.models.train_vlm import _count_valid_samples, _prepare_batch

    class _FakeTokenizer:
        pad_token_id = 99
        eos_token_id = 2

    class _FakeProcessor:
        tokenizer = _FakeTokenizer()

        def apply_chat_template(
            self,
            msgs: list[dict[str, Any]],
            *,
            tokenize: bool = True,
            add_generation_prompt: bool = False,
            return_dict: bool = True,
            return_tensors: str = "pt",
        ) -> dict[str, torch.Tensor]:
            assert tokenize and return_dict and return_tensors == "pt"
            user_text = next(c["text"] for c in msgs[0]["content"] if c["type"] == "text")
            img = next(c["image"] for c in msgs[0]["content"] if c["type"] == "image")
            # Deterministic token sequence: [10, 11] image tokens + prompt chars (+ target chars if assistant present)
            prompt_ids = [10, 11] + [20 + (ord(ch) % 30) for ch in user_text]
            if len(msgs) == 1:
                ids = prompt_ids
            else:
                asst_text = msgs[1]["content"][0]["text"]
                ids = prompt_ids + [50 + (ord(ch) % 30) for ch in asst_text] + [2]
            t_ids = torch.tensor([ids], dtype=torch.long)
            mm_types = torch.zeros_like(t_ids)
            mm_types[:, :2] = 1
            n_patches = 4 if img.width <= 32 else 6
            return {
                "input_ids": t_ids,
                "attention_mask": torch.ones_like(t_ids),
                "mm_token_type_ids": mm_types,
                "pixel_values": torch.full((n_patches, 8), float(n_patches)),
                "image_grid_thw": torch.tensor([[1, 2, n_patches // 2]], dtype=torch.long),
            }

    proc = _FakeProcessor()
    img_small = Image.new("RGB", (32, 32), (240, 240, 240))
    img_wide = Image.new("RGB", (64, 32), (220, 220, 220))

    items = [
        {"image": img_small, "prompt": "abc", "target": "xy"},       # prompt=5, full=8 (3 target toks)
        {"image": img_wide, "prompt": "abcdef", "target": "123456"}, # prompt=8, full=15 (7 target toks)
        {"image": img_small, "prompt": "a" * 40, "target": "z" * 40},  # full=83 > max_seq_len=32 -> skipped
    ]
    batch = _prepare_batch(proc, items, max_pixels=100_000, max_seq_len=32)
    assert batch is not None
    assert batch["input_ids"].shape == (2, 15)
    assert batch["attention_mask"].shape == (2, 15)
    assert batch["labels"].shape == (2, 15)
    assert batch["mm_token_type_ids"].shape == (2, 15)
    assert batch["pixel_values"].shape == (10, 8)
    assert batch["image_grid_thw"].shape == (2, 3)
    assert _count_valid_samples(batch) == 2

    # Row 0: prompt [:5] masked (-100), assistant [5:8] unmasked, pad [8:15] masked (-100) & pad_id=99.
    assert torch.all(batch["labels"][0, :5] == -100)
    assert torch.all(batch["labels"][0, 5:8] == batch["input_ids"][0, 5:8])
    assert torch.all(batch["labels"][0, 8:] == -100)
    assert torch.all(batch["input_ids"][0, 8:] == 99)
    assert torch.all(batch["attention_mask"][0, :8] == 1)
    assert torch.all(batch["attention_mask"][0, 8:] == 0)
    assert torch.all(batch["mm_token_type_ids"][0, 8:] == 0)

    # Row 1: prompt [:8] masked (-100), assistant [8:15] unmasked, zero padding.
    assert torch.all(batch["labels"][1, :8] == -100)
    assert torch.all(batch["labels"][1, 8:15] == batch["input_ids"][1, 8:15])
    assert torch.all(batch["attention_mask"][1] == 1)

    # Single-sample path preserves shapes cleanly without padding.
    single = _prepare_batch(proc, [items[0]], max_pixels=100_000, max_seq_len=32)
    assert single is not None
    assert single["input_ids"].shape == (1, 8)
    assert _count_valid_samples(single) == 1

    # All-filtered items return None cleanly.
    assert _prepare_batch(proc, [items[2]], max_pixels=100_000, max_seq_len=32) is None


# ---------------------------------------------------------------------------
# 3. Exact gradient/loss equivalence: bs=1 accumulation vs bs=2 unequal-length
# ---------------------------------------------------------------------------


def test_chunked_loss_exact_gradient_equivalence_unequal_lengths():
    torch = pytest.importorskip("torch")
    import torch.nn as nn
    from diga.models.train_vlm import _chunked_causal_lm_loss, _count_valid_samples

    class _CausalAttentionBackbone(nn.Module):
        """Tiny causal transformer layer that strictly respects causal + padding attention_mask."""

        def __init__(self, vocab: int, d_model: int) -> None:
            super().__init__()
            self.embed = nn.Embedding(vocab, d_model)
            self.qkv = nn.Linear(d_model, d_model * 3, bias=False)
            self.out_proj = nn.Linear(d_model, d_model, bias=False)
            self.norm = nn.LayerNorm(d_model)

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor | None = None,
            use_cache: bool = False,
        ) -> types.SimpleNamespace:
            assert use_cache is False
            bsz, seqlen = input_ids.shape
            x = self.embed(input_ids)
            q, k, v = self.qkv(x).chunk(3, dim=-1)
            scores = torch.matmul(q, k.transpose(-2, -1)) / (x.shape[-1] ** 0.5)
            causal = torch.triu(torch.ones((seqlen, seqlen), dtype=torch.bool), diagonal=1)
            scores = scores.masked_fill(causal.unsqueeze(0), -1e9)
            if attention_mask is not None:
                key_pad = (attention_mask == 0).unsqueeze(1)
                scores = scores.masked_fill(key_pad, -1e9)
            attn = torch.softmax(scores, dim=-1)
            h = self.norm(x + self.out_proj(torch.matmul(attn, v)))
            return types.SimpleNamespace(last_hidden_state=h)

    class _TinyCausalLM(nn.Module):
        def __init__(self, vocab: int, d_model: int) -> None:
            super().__init__()
            self.model = _CausalAttentionBackbone(vocab, d_model)
            self.lm_head = nn.Linear(d_model, vocab, bias=False)

    torch.manual_seed(77)
    vocab, d_model = 48, 16
    model = _TinyCausalLM(vocab, d_model)
    model.train()

    # Sample 0: short sequence (len=11, prompt=6, only 5 valid assistant tokens -> 4 shifted targets).
    ids0 = torch.randint(1, vocab, (1, 11))
    lbl0 = ids0.clone()
    lbl0[:, :7] = -100
    s0 = {"input_ids": ids0, "attention_mask": torch.ones_like(ids0), "labels": lbl0}

    # Sample 1: long sequence (len=31, prompt=5, 26 valid assistant tokens -> 25 shifted targets).
    ids1 = torch.randint(1, vocab, (1, 31))
    lbl1 = ids1.clone()
    lbl1[:, :6] = -100
    s1 = {"input_ids": ids1, "attention_mask": torch.ones_like(ids1), "labels": lbl1}

    grad_accum = 4

    # Path A: legacy batch_size=1 accumulation over (s0, s1) with loss / grad_accum.
    model.zero_grad(set_to_none=True)
    l0 = _chunked_causal_lm_loss(model, s0, chunk_size=7, use_liger=False)
    (l0 / grad_accum).backward()
    l1 = _chunked_causal_lm_loss(model, s1, chunk_size=7, use_liger=False)
    (l1 / grad_accum).backward()
    expected_mean_loss = 0.5 * (float(l0.item()) + float(l1.item()))
    grads_bs1 = {name: p.grad.detach().clone() for name, p in model.named_parameters()}

    # Path B: dynamic micro-batch batch_size=2 with right-padding on sample 0.
    max_len = 31
    b_ids = torch.zeros((2, max_len), dtype=torch.long)
    b_mask = torch.zeros((2, max_len), dtype=torch.long)
    b_lbl = torch.full((2, max_len), -100, dtype=torch.long)
    b_ids[0, :11] = ids0[0]
    b_mask[0, :11] = 1
    b_lbl[0, :11] = lbl0[0]
    b_ids[1, :31] = ids1[0]
    b_mask[1, :31] = 1
    b_lbl[1, :31] = lbl1[0]
    batched = {"input_ids": b_ids, "attention_mask": b_mask, "labels": b_lbl}

    model.zero_grad(set_to_none=True)
    n_valid_samples = _count_valid_samples(batched)
    assert n_valid_samples == 2
    b_loss = _chunked_causal_lm_loss(model, batched, chunk_size=7, use_liger=False)
    (b_loss * (n_valid_samples / grad_accum)).backward()
    grads_bs2 = {name: p.grad.detach().clone() for name, p in model.named_parameters()}

    assert abs(float(b_loss.item()) - expected_mean_loss) < 1e-5
    for name, g1 in grads_bs1.items():
        g2 = grads_bs2[name]
        assert g2 is not None
        assert float(g1.abs().max().item()) > 0.0
        max_diff = float((g1 - g2).abs().max().item())
        assert max_diff < 1e-5, f"grad mismatch in {name}: max_diff={max_diff}"


# ---------------------------------------------------------------------------
# 4. _PrefetchBatchLoader: ordering, bounded lookahead & error resilience
# ---------------------------------------------------------------------------


def test_prefetch_batch_loader_preserves_order_and_handles_errors():
    pytest.importorskip("torch")
    from diga.models.train_vlm import _PrefetchBatchLoader

    class _FakeDataset:
        def __getitem__(self, idx: int) -> dict[str, Any]:
            if idx == 3:
                raise OSError("corrupt jpeg")
            return {"idx": idx}

    in_flight = 0
    max_in_flight = 0
    lock = threading.Lock()

    def _prepare(items: list[dict[str, Any]]) -> dict[str, Any] | None:
        nonlocal in_flight, max_in_flight
        with lock:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
        try:
            idxs = [it["idx"] for it in items]
            # Deliberately vary sleep so later batches finish earlier if ordering were broken.
            time.sleep(0.015 if (idxs[0] % 2 == 0) else 0.002)
            if 7 in idxs:
                raise RuntimeError("processor boom")
            return {"idxs": idxs}
        finally:
            with lock:
                in_flight -= 1

    mbs = [[(i, i)] for i in range(12)]
    # Mix a two-item batch containing the bad dataset index 3 plus a valid index 4.
    mbs[3] = [(3, 3), (4, 4)]
    mbs.pop(4)

    loader = _PrefetchBatchLoader(_FakeDataset(), mbs, _prepare, num_workers=2)
    results = list(loader)
    assert len(results) == len(mbs)
    assert [mb for mb, _ in results] == mbs
    assert max_in_flight <= 2  # ThreadPoolExecutor(max_workers=2)

    # Batch 3 drops corrupt idx=3 while keeping idx=4; batch with idx=7 returns None without crashing.
    by_first = {mb[0][0]: batch for mb, batch in results}
    assert by_first[0] == {"idxs": [0]}
    assert by_first[3] == {"idxs": [4]}
    assert by_first[7] is None
    assert by_first[11] == {"idxs": [11]}

    # Synchronous mode (num_workers=0) yields identical results.
    sync_results = list(_PrefetchBatchLoader(_FakeDataset(), mbs, _prepare, num_workers=0))
    assert sync_results == results


# ---------------------------------------------------------------------------
# 5. _AsyncGcsSyncer: snapshot isolation, atomic ordering, join & cleanup
# ---------------------------------------------------------------------------


def test_async_gcs_syncer_snapshot_isolation_ordering_and_join(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    pytest.importorskip("torch")
    from diga.models.train_vlm import _AsyncGcsSyncer

    out_dir = tmp_path / "run_out"
    (out_dir / "best_adapter").mkdir(parents=True)
    (out_dir / "last_adapter").mkdir(parents=True)
    (out_dir / "best_adapter" / "adapter_model.safetensors").write_bytes(b"best_v1")
    (out_dir / "last_adapter" / "adapter_model.safetensors").write_bytes(b"last_v1")
    (out_dir / "train_state.pt").write_bytes(b"state_v1")
    (out_dir / "history.json").write_text('[{"epoch": 1}]', encoding="utf-8")

    started = threading.Event()
    release = threading.Event()
    recorded: list[tuple[list[str], bytes | None]] = []
    rec_lock = threading.Lock()

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[-1].endswith("/best_adapter") and len(recorded) == 0:
            started.set()
            release.wait(timeout=5.0)
        src_arg = Path(cmd[-2])
        payload: bytes | None = None
        if src_arg.is_file():
            payload = src_arg.read_bytes()
        elif (src_arg / "adapter_model.safetensors").is_file():
            payload = (src_arg / "adapter_model.safetensors").read_bytes()
        with rec_lock:
            recorded.append((list(cmd), payload))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    syncer = _AsyncGcsSyncer(out_dir, "gs://test-diga-bucket/weights/diga_vlm_v3")
    syncer.submit()
    assert started.wait(timeout=3.0)

    # Mutate live out_dir while snapshot 1 is still uploading on the background thread.
    (out_dir / "last_adapter" / "adapter_model.safetensors").write_bytes(b"last_v2")
    (out_dir / "train_state.pt").write_bytes(b"state_v2")
    release.set()

    # Second submit() must join snapshot 1 first, then snapshot v2 cleanly.
    syncer.submit()
    syncer.close()

    # Staging directory must be completely cleaned up after close().
    assert not (out_dir / ".gcs_stage").exists()

    # Total 8 calls: 4 for snap 1 (v1 payloads) followed strictly by 4 for snap 2 (v2 payloads).
    assert len(recorded) == 8
    snap1 = recorded[:4]
    snap2 = recorded[4:]
    for snap, expected_last, expected_state in (
        (snap1, b"last_v1", b"state_v1"),
        (snap2, b"last_v2", b"state_v2"),
    ):
        dests = [cmd[-1].rsplit("/", 1)[-1] for cmd, _ in snap]
        assert dests == ["best_adapter", "last_adapter", "train_state.pt", "history.json"]
        assert snap[1][1] == expected_last
        assert snap[2][1] == expected_state


# ---------------------------------------------------------------------------
# 6. Perf helpers: TF32, kernel/attention fallback & AdamW construction
# ---------------------------------------------------------------------------


def test_cuda_perf_helpers_kernel_fallbacks_and_adamw():
    torch = pytest.importorskip("torch")
    from diga.models import train_cell, train_layout, train_vlm

    for mod in (train_vlm, train_layout, train_cell):
        mod._configure_cuda_perf()
        assert torch.backends.cuda.matmul.allow_tf32 is True
        assert torch.backends.cudnn.allow_tf32 is True
        assert torch.backends.cudnn.benchmark is True
        p = torch.nn.Parameter(torch.zeros(4))
        opt = mod._build_adamw([p], device=torch.device("cpu"), lr=1e-3)
        assert isinstance(opt, torch.optim.AdamW)

    assert train_vlm._select_attn_implementation({"flash_attn": True}, cuda=True) == "flash_attention_2"
    assert train_vlm._select_attn_implementation({"flash_attn": False}, cuda=True) == "sdpa"
    assert train_vlm._select_attn_implementation({"flash_attn": True}, cuda=False) == "sdpa"
    assert train_vlm._resolve_prefetch_workers(None, torch.device("cuda")) == 4
    assert train_vlm._resolve_prefetch_workers(None, torch.device("cpu")) == 0
    assert train_vlm._resolve_prefetch_workers(0, torch.device("cuda")) == 0

    # _load_base_vlm falls back cleanly when use_kernels=True raises TypeError.
    calls: list[dict[str, Any]] = []

    class _FakeModelCls:
        @staticmethod
        def from_pretrained(name: str, **kwargs: Any) -> str:
            calls.append(dict(kwargs))
            if kwargs.get("use_kernels"):
                raise TypeError("unexpected keyword argument 'use_kernels'")
            return "loaded_model"

    loaded, status = train_vlm._load_base_vlm(
        _FakeModelCls,
        "dummy/model",
        device=torch.device("cuda"),
        local_rank=1,
        no_kernels=False,
        is_main=False,
    )
    assert loaded == "loaded_model"
    assert len(calls) == 2
    assert calls[0]["use_kernels"] is True
    assert calls[0]["device_map"] == {"": 1}
    assert "use_kernels" not in calls[1]
    assert status["use_kernels"] is False


# ---------------------------------------------------------------------------
# 7. Vertex launcher multi-GPU, H100, optional_pip & VLM performance flags
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gpu_key", "expected_machine", "expected_accel", "expected_count", "expect_torchrun"),
    [
        ("a100-40", "a2-highgpu-1g", "NVIDIA_TESLA_A100", 1, False),
        ("a100-40x2", "a2-highgpu-2g", "NVIDIA_TESLA_A100", 2, True),
        ("a100-40x4", "a2-highgpu-4g", "NVIDIA_TESLA_A100", 4, True),
        ("h100-80", "a3-highgpu-1g", "NVIDIA_H100_80GB", 1, False),
    ],
)
def test_launch_vertex_v2_gpu_skus_ddp_and_optional_pip(
    gpu_key: str,
    expected_machine: str,
    expected_accel: str,
    expected_count: int,
    expect_torchrun: bool,
    capsys: pytest.CaptureFixture[str],
):
    launch_mod = _load_launch_v2()
    for job_kind in ("vlm", "vlm_v3"):
        rc = launch_mod.main(
            [
                "--job",
                job_kind,
                "--vlm-gpu",
                gpu_key,
                "--dry-run",
                "--project",
                "test-gcp-project",
                "--bucket",
                "gs://test-diga-bucket",
            ]
        )
        assert rc == 0
        out = capsys.readouterr().out

        assert f"machine_type:     {expected_machine}" in out
        assert f"accelerator:      {expected_count}x {expected_accel}" in out
        assert "--max-batch-tokens 8192" in out
        assert "--max-micro-batch 4" in out
        assert "--prefetch-workers 4" in out
        assert "--save-every-updates 50" in out
        assert (
            "uv pip install --python /work/venv/bin/python -q flash-linear-attention || true"
            in out
        )
        assert "uv pip install --python /work/venv/bin/python -q liger-kernel || true" in out

        if expect_torchrun:
            assert (
                f"/work/venv/bin/torchrun --standalone --nproc_per_node={expected_count} "
                "-m diga.models.train_vlm"
            ) in out
        else:
            assert "/work/venv/bin/python -m diga.models.train_vlm" in out
            assert "torchrun" not in out

        args = launch_mod.build_arg_parser().parse_args(
            ["--job", job_kind, "--vlm-gpu", gpu_key, "--bucket", "gs://test-diga-bucket", "--dry-run"]
        )
        spec = launch_mod.build_job_specs(args)[0]
        assert spec.accelerator_count == expected_count
        assert spec.optional_pip == "flash-linear-attention liger-kernel"
        script = launch_mod.render_vertex_script(
            code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
            data_tar_gcs=spec.data_tar_gcs,
            gcs_out=spec.gcs_out,
            train_cmd=spec.train_cmd,
            extra_pip=spec.extra_pip,
            optional_pip=spec.optional_pip,
            init_weights_gcs=spec.init_weights_gcs,
            uv_python=spec.uv_python,
            uv_torch_index=spec.uv_torch_index,
        )
        _assert_valid_bash(script)


def test_render_vertex_script_optional_pip_non_uv_mode():
    from diga.models.vertex import render_vertex_script

    script = render_vertex_script(
        code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
        data_tar_gcs="gs://test-diga-bucket/data/x.tar",
        gcs_out="gs://test-diga-bucket/weights/x",
        train_cmd="python3 -m diga.models.train_cell",
        extra_pip="timm",
        optional_pip="flash-linear-attention liger-kernel",
    )
    _assert_valid_bash(script)
    assert "pip install -q timm" in script
    assert "pip install -q flash-linear-attention || true" in script
    assert "pip install -q liger-kernel || true" in script
