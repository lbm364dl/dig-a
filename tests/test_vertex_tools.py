"""Unit tests for Vertex AI monitoring, v2 launcher/deploy scripts, and benchmark promotion gates."""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import types
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"


def _load_tool_module(name: str, filename: str) -> types.ModuleType:
    path = TOOLS_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def check_jobs_mod() -> types.ModuleType:
    return _load_tool_module("_diga_check_vertex_jobs", "check_vertex_jobs.py")


@pytest.fixture(scope="module")
def launch_v2_mod() -> types.ModuleType:
    return _load_tool_module("_diga_launch_vertex_v2", "launch_vertex_v2.py")


@pytest.fixture()
def benchmark_mod(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Import diga.models.benchmark cleanly in both lightweight .venv and .venv-ml."""
    try:
        return importlib.import_module("diga.models.benchmark")
    except ModuleNotFoundError:
        pass

    class _Stub:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    stubs: dict[str, dict[str, Any]] = {
        "diga.models.cell_ocr": {"DigaCellRecognizer": _Stub},
        "diga.models.degrade": {"degrade_cell": lambda img, **kw: img},
        "diga.models.metrics": {
            "TableScore": _Stub,
            "cer": lambda a, b: 0.0,
            "expected_calibration_error": lambda p, c: 0.0,
            "norm_figure_canonical": lambda s: s,
            "score_table": lambda *a, **kw: _Stub(),
        },
        "diga.models.restore": {"DigaRestorer": _Stub},
        "diga.models.suite": {"DigaSuite": _Stub},
        "diga.models.vlm_reader": {
            "DEFAULT_BASE_MODEL": "datalab-to/chandra-ocr-2",
            "DigaVLM": _Stub,
        },
    }
    for mod_name, attrs in stubs.items():
        if mod_name not in sys.modules:
            stub_mod = types.ModuleType(mod_name)
            for k, v in attrs.items():
                setattr(stub_mod, k, v)
            monkeypatch.setitem(sys.modules, mod_name, stub_mod)

    monkeypatch.delitem(sys.modules, "diga.models.benchmark", raising=False)
    mod = importlib.import_module("diga.models.benchmark")
    monkeypatch.setitem(sys.modules, "diga.models.benchmark", mod)
    return mod


# ---------------------------------------------------------------------------
# 1. tools/check_vertex_jobs.py: log filtering, metric parsing & GCS checks
# ---------------------------------------------------------------------------


def test_check_vertex_jobs_filters_noise_and_parses_cellnet_logs(check_jobs_mod: types.ModuleType):
    # Cloud Logging returns entries newest-first; parser must normalize chronologically.
    raw_entries = [
        {
            "timestamp": "2026-12-13T16:10:00Z",
            "textPayload": "TRAINING_COMPLETE",
        },
        {
            "timestamp": "2026-12-13T16:09:50Z",
            "textPayload": "=== SYNCING FINAL ARTIFACTS TO GCS ===",
        },
        {
            "timestamp": "2026-12-13T16:09:40Z",
            "textPayload": (
                "FINAL CALIBRATED VAL: "
                "clean={'n': 7075, 'exact_acc': 0.9625, 'canon_acc': 0.9740, "
                "'cer': 0.0112, 'key_exact_acc': 0.9410, 'ece': 0.012} "
                "phone={'n': 7075, 'exact_acc': 0.9280, 'canon_acc': 0.9420, 'cer': 0.024}"
            ),
        },
        {
            "timestamp": "2026-12-13T16:04:00Z",
            "textPayload": (
                "[epoch 02/20] loss=0.5120 clean_acc=0.9410 (canon=0.9520, key=0.9010) "
                "phone_acc=0.9020 (canon=0.9180) (240.0s)"
            ),
        },
        {
            "timestamp": "2026-12-13T16:00:00Z",
            "textPayload": (
                "[epoch 01/20] loss=1.9151 clean_acc=0.6862 (canon=0.6920, key=0.3896) "
                "phone_acc=0.6704 (canon=0.6763) (220.0s)"
            ),
        },
        {
            "timestamp": "2026-12-13T15:56:00Z",
            "textPayload": "DigaCellNet: train=200995 val=7075 vocab=218 head_lr=6.00e-04 bb_lr=1.80e-04 grad_accum=1 device=cuda",
        },
        {
            "timestamp": "2026-12-13T15:55:10Z",
            "textPayload": "ModuleNotFoundError: No module named 'pythonjsonlogger'",
        },
        {
            "timestamp": "2026-12-13T15:55:09Z",
            "textPayload": "Error in sitecustomize; set PYTHONVERBOSE for traceback:",
        },
        {
            "timestamp": "2026-12-13T15:55:08Z",
            "textPayload": (
                "CommandException: arg (gs://test-diga-bucket/weights/diga_cell_v2) "
                "does not name a directory, bucket, or bucket subdir."
            ),
        },
        {
            "timestamp": "2026-12-13T15:55:05Z",
            "textPayload": "ydata-profiling 4.6.0 requires numpy<1.26,>=1.16.0, but you have numpy 2.2.6 which is incompatible.",
        },
        {
            "timestamp": "2026-12-13T15:55:00Z",
            "textPayload": "|   0  NVIDIA A100-SXM4-40GB          Off |   00000000:00:04.0 Off |                    0 |",
        },
    ]

    entries = check_jobs_mod.extract_log_entries(raw_entries)
    joined = "\n".join(e.text for e in entries)
    assert "pythonjsonlogger" not in joined
    assert "sitecustomize" not in joined
    assert "ydata-profiling" not in joined
    assert "CommandException" not in joined
    assert "NVIDIA A100-SXM4-40GB" not in joined

    # Mid-training snapshot (before FINAL CALIBRATED VAL) computes epoch ETA accurately.
    mid_entries = check_jobs_mod.extract_log_entries(raw_entries[3:])
    mid_snap = check_jobs_mod.parse_training_logs(mid_entries, display_name="diga-cell-v2-a100")
    assert mid_snap.model_kind == "cell"
    assert mid_snap.phase == "training"
    assert mid_snap.epoch == 2
    assert mid_snap.total_epochs == 20
    assert mid_snap.train_loss == pytest.approx(0.5120)
    assert mid_snap.exact_acc == pytest.approx(0.9410)
    assert mid_snap.canon_acc == pytest.approx(0.9520)
    assert mid_snap.key_exact_acc == pytest.approx(0.9010)
    assert mid_snap.phone_exact_acc == pytest.approx(0.9020)
    assert mid_snap.eta_sec == pytest.approx(18 * 230.0)  # avg(220, 240) * 18 remaining epochs

    # Final snapshot captures calibrated exact/CER/char_acc and completion checkpoint events.
    final_snap = check_jobs_mod.parse_training_logs(entries, display_name="diga-cell-v2-a100")
    assert final_snap.phase == "completed"
    assert final_snap.exact_acc == pytest.approx(0.9625)
    assert final_snap.phone_exact_acc == pytest.approx(0.9280)
    assert final_snap.cer == pytest.approx(0.0112)
    assert final_snap.char_acc == pytest.approx(1.0 - 0.0112)
    assert final_snap.eta_sec == 0.0
    assert any("SYNCING FINAL ARTIFACTS" in ev for ev in final_snap.checkpoint_events)
    assert any("TRAINING_COMPLETE" in ev for ev in final_snap.checkpoint_events)


def test_check_vertex_jobs_parses_vlm_step_loss_epoch_and_checkpoints(check_jobs_mod: types.ModuleType):
    raw_entries = [
        {
            "timestamp": "2026-12-13T16:00:00Z",
            "textPayload": "=== LAUNCHING TRAINING ===",
        },
        {
            "timestamp": "2026-12-13T16:00:30Z",
            "textPayload": "DigaVLM SFT: train=8000 val=250 grad_accum=16 max_seq_len=8192 stage2=True focus_books=None",
        },
        {
            "timestamp": "2026-12-13T16:01:00Z",
            "textPayload": "=== [INIT EVAL] val_loss=0.3910 (seeded best_adapter) ===",
        },
        {
            "timestamp": "2026-12-13T16:16:00Z",
            "textPayload": "  [ep 1 upd 50/500] loss=0.3650 lr=4.50e-05 used=800 skip=12 (900s)",
        },
        {
            "timestamp": "2026-12-13T16:32:40Z",
            "textPayload": "  [ep 1 upd 100/500] loss=0.3125 lr=4.20e-05 used=1600 skip=24 (1900s)",
        },
        {
            "timestamp": "2026-12-13T16:33:00Z",
            "textPayload": "Copying file:///work/out/train_state.pt [Content-Type=application/octet-stream]...",
        },
        {
            "timestamp": "2026-12-13T16:33:05Z",
            "textPayload": "ModuleNotFoundError: No module named 'pythonjsonlogger'",
        },
    ]

    entries = check_jobs_mod.extract_log_entries(raw_entries)
    snap = check_jobs_mod.parse_training_logs(entries, display_name="diga-vlm-v2-a100")
    assert snap.model_kind == "vlm"
    assert snap.phase == "training"
    assert snap.epoch == 1
    assert snap.step == 100
    assert snap.total_steps == 500
    assert snap.train_loss == pytest.approx(0.3125)
    assert snap.val_loss == pytest.approx(0.3910)
    assert snap.lr == pytest.approx(4.20e-5)
    # 50 updates took 1000s -> 20s/upd * 400 remaining updates = 8000s
    assert snap.eta_sec == pytest.approx(8000.0)
    assert any("seeded best_adapter" in ev for ev in snap.checkpoint_events)
    assert any("Copying file:///work/out/train_state.pt" in ev for ev in snap.checkpoint_events)

    # End-of-epoch VLM summary updates val_loss, exact/canon acc, CER, and char_acc.
    epoch_entries = entries + [
        check_jobs_mod.LogEntry(
            timestamp="2026-12-13T18:00:00Z",
            text=(
                "=== [EPOCH 1/2] {'epoch': 1, 'train_loss': 0.2450, 'val_loss': 0.2190, "
                "'val_gen': {'cell_canon_acc': 0.8920, 'cell_strict_acc': 0.8750, 'label_cer': 0.0410}, "
                "'n_used': 7800, 'n_skipped': 200, 'sec': 7200.0} ==="
            ),
        )
    ]
    ep_snap = check_jobs_mod.parse_training_logs(epoch_entries, display_name="diga-vlm-v2-a100")
    assert ep_snap.epoch == 1
    assert ep_snap.total_epochs == 2
    assert ep_snap.train_loss == pytest.approx(0.2450)
    assert ep_snap.val_loss == pytest.approx(0.2190)
    assert ep_snap.exact_acc == pytest.approx(0.8750)
    assert ep_snap.canon_acc == pytest.approx(0.8920)
    assert ep_snap.cer == pytest.approx(0.0410)
    assert ep_snap.char_acc == pytest.approx(0.9590)
    assert ep_snap.eta_sec == pytest.approx(7200.0)


def test_check_vertex_jobs_parses_restore_progress(check_jobs_mod: types.ModuleType):
    entries = [
        check_jobs_mod.LogEntry(
            timestamp="2026-12-13T16:00:00Z",
            text="DigaRestoreNet: train=11900 val=632 device=cuda batch=12 grad_accum=2",
        ),
        check_jobs_mod.LogEntry(
            timestamp="2026-12-13T16:03:00Z",
            text=(
                "[epoch 05/25] {'epoch': 5, 'train_loss': 0.0312, 'val_loss': 0.0285, "
                "'val_psnr_in': 18.4, 'val_psnr_out': 27.65, 'psnr_gain': 9.25, 'sec': 180.0}"
            ),
        ),
    ]
    snap = check_jobs_mod.parse_training_logs(entries, display_name="diga-restore-v2-a100")
    assert snap.model_kind == "restore"
    assert snap.phase == "training"
    assert snap.epoch == 5
    assert snap.total_epochs == 25
    assert snap.train_loss == pytest.approx(0.0312)
    assert snap.val_loss == pytest.approx(0.0285)
    assert snap.psnr_out == pytest.approx(27.65)
    assert snap.psnr_gain == pytest.approx(9.25)
    assert snap.eta_sec == pytest.approx(20 * 180.0)


def test_check_vertex_jobs_parses_layout_progress_and_formats_compact(
    check_jobs_mod: types.ModuleType,
):
    raw_entries = [
        {
            "timestamp": "2026-12-13T16:12:00Z",
            "textPayload": (
                "[epoch 02/30] loss=0.4120 map5=0.8120 table_f1=0.9140 "
                "multi_split=0.8500 line_f1=0.8830 (110.0s)"
            ),
        },
        {
            "timestamp": "2026-12-13T16:10:00Z",
            "textPayload": (
                "[epoch 01/30] loss=0.6840 map5=0.7310 table_f1=0.8650 "
                "multi_split=0.7500 line_f1=0.8210 (130.0s)"
            ),
        },
        {
            "timestamp": "2026-12-13T16:08:00Z",
            "textPayload": (
                "[epoch 00/30] loss=0.0000 map5=0.1200 table_f1=0.1500 "
                "multi_split=0.0000 line_f1=0.1000 (0.0s)"
            ),
        },
        {
            "timestamp": "2026-12-13T16:07:30Z",
            "textPayload": "Resuming DigaLayoutNet from /work/out/last.pt",
        },
        {
            "timestamp": "2026-12-13T16:07:00Z",
            "textPayload": (
                "DigaLayoutNet: train=2100 samples/ep=2100 val=180 input=1024 "
                "batch=8 grad_accum=1 lr=3.00e-04 device=cuda"
            ),
        },
    ]

    entries = check_jobs_mod.extract_log_entries(raw_entries)
    snap = check_jobs_mod.parse_training_logs(entries, display_name="diga-layout-v1-a100")
    assert snap.model_kind == "layout"
    assert snap.phase == "training"
    assert snap.epoch == 2
    assert snap.total_epochs == 30
    assert snap.train_loss == pytest.approx(0.4120)
    assert snap.map5 == pytest.approx(0.8120)
    assert snap.table_f1 == pytest.approx(0.9140)
    assert snap.multi_split == pytest.approx(0.8500)
    assert snap.line_f1 == pytest.approx(0.8830)
    assert snap.last_epoch_sec == pytest.approx(110.0)
    # avg(130, 110) = 120s * 28 remaining epochs = 3360s (epoch 0 has 0.0s and is excluded)
    assert snap.eta_sec == pytest.approx(28 * 120.0)
    assert any("Resuming DigaLayoutNet" in ev for ev in snap.checkpoint_events)

    compact = check_jobs_mod._fmt_progress_compact(snap, active=True)
    assert "ep 2/30" in compact
    assert "loss=0.4120" in compact
    assert "map5=0.8120" in compact
    assert "table_f1=0.9140" in compact
    assert "multi_split=0.8500" in compact
    assert "line_f1=0.8830" in compact
    assert "ETA 56m00s" in compact


def test_check_vertex_jobs_gcs_missing_present_and_error_handling(
    check_jobs_mod: types.ModuleType, monkeypatch: pytest.MonkeyPatch
):
    bucket = "gs://test-diga-bucket"
    vlm_items = [
        {"type": "prefix", "url": f"{bucket}/weights/diga_vlm_v2/"},
        {"type": "prefix", "url": f"{bucket}/weights/diga_vlm_v2/best_adapter/"},
        {
            "type": "cloud_object",
            "url": f"{bucket}/weights/diga_vlm_v2/best_adapter/adapter_model.safetensors#111",
            "metadata": {"size": "592000000", "updated": "2026-12-13T17:00:00Z"},
        },
        {
            "type": "cloud_object",
            "url": f"{bucket}/weights/diga_vlm_v2/best_adapter/adapter_config.json#112",
            "metadata": {"size": "1316", "updated": "2026-12-13T17:00:00Z"},
        },
        {"type": "prefix", "url": f"{bucket}/weights/diga_vlm_v2/last_adapter/"},
        {
            "type": "cloud_object",
            "url": f"{bucket}/weights/diga_vlm_v2/train_state.pt#113",
            "metadata": {"size": "1234567", "updated": "2026-12-13T17:01:00Z"},
        },
        {
            "type": "cloud_object",
            "url": f"{bucket}/weights/diga_vlm_v2/history.json#114",
            "metadata": {"size": "4096", "updated": "2026-12-13T17:01:00Z"},
        },
        {
            "type": "cloud_object",
            "url": f"{bucket}/weights/diga_vlm_v2/DONE.txt#115",
            "metadata": {"size": "18", "updated": "2026-12-13T17:02:00Z"},
        },
    ]

    def fake_run(cmd: list[str], *, timeout: int = 45) -> subprocess.CompletedProcess[str]:
        uri = cmd[-1]
        if "diga_cell_v2" in uri:
            return subprocess.CompletedProcess(
                cmd, 1, "", "ERROR: (gcloud.storage.ls) One or more URLs matched no objects.\n"
            )
        if "diga_vlm_v2" in uri:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(vlm_items), "")
        return subprocess.CompletedProcess(cmd, 1, "", "ERROR: PERMISSION_DENIED\n")

    monkeypatch.setattr(check_jobs_mod, "_run_cmd", fake_run)

    missing = check_jobs_mod.check_gcs_directory(
        project="proj-test", bucket=bucket, target="diga_cell_v2", rel_dir="weights/diga_cell_v2"
    )
    assert missing.exists is False
    assert missing.error is None
    assert missing.total_objects == 0
    for art_name in check_jobs_mod.GCS_EXPECTED_ARTIFACTS:
        assert missing.artifacts[art_name].present is False

    present = check_jobs_mod.check_gcs_directory(
        project="proj-test", bucket=bucket, target="diga_vlm_v2", rel_dir="weights/diga_vlm_v2"
    )
    assert present.exists is True
    assert present.error is None
    assert present.total_objects == 5
    assert present.artifacts["DONE.txt"].present is True
    assert present.artifacts["best.pt"].present is False
    assert present.artifacts["best_adapter/"].present is True
    assert present.artifacts["best_adapter/"].ready is True
    assert present.artifacts["best_adapter/"].file_count == 2
    assert present.artifacts["last_adapter/"].present is True
    assert present.artifacts["last_adapter/"].ready is False  # no adapter_model.safetensors yet
    assert present.artifacts["train_state.pt"].size_bytes == 1234567
    assert present.artifacts["history.json"].size_bytes == 4096

    errored = check_jobs_mod.check_gcs_directory(
        project="proj-test", bucket=bucket, target="diga_restore_v2", rel_dir="weights/diga_restore_v2"
    )
    assert errored.exists is False
    assert errored.error is not None and "PERMISSION_DENIED" in errored.error


def test_check_vertex_jobs_cli_json_and_human_output(
    check_jobs_mod: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    recorded_cmds: list[list[str]] = []

    eu_jobs = [
        {
            "name": "projects/123/locations/europe-west4/customJobs/999001",
            "displayName": "diga-cell-v2-a100",
            "state": "JOB_STATE_RUNNING",
            "createTime": "2026-12-13T15:40:00Z",
            "startTime": "2026-12-13T15:43:00Z",
            "jobSpec": {
                "scheduling": {"strategy": "SPOT"},
                "workerPoolSpecs": [
                    {"machineSpec": {"machineType": "a2-highgpu-1g", "acceleratorType": "NVIDIA_TESLA_A100", "acceleratorCount": 1}}
                ],
            },
        },
        {
            "name": "projects/123/locations/europe-west4/customJobs/999002",
            "displayName": "unrelated-other-job",
            "state": "JOB_STATE_RUNNING",
            "createTime": "2026-12-13T15:50:00Z",
        },
    ]
    us_jobs = [
        {
            "name": "projects/123/locations/us-central1/customJobs/888001",
            "displayName": "diga-vlm-v2-a100",
            "state": "JOB_STATE_SUCCEEDED",
            "createTime": "2026-12-13T12:00:00Z",
            "startTime": "2026-12-13T12:02:00Z",
            "endTime": "2026-12-13T14:02:00Z",
            "jobSpec": {
                "scheduling": {"strategy": "SPOT"},
                "workerPoolSpecs": [
                    {"machineSpec": {"machineType": "a2-ultragpu-1g", "acceleratorType": "NVIDIA_A100_80GB", "acceleratorCount": 1}}
                ],
            },
        }
    ]
    logs_by_id = {
        "999001": [
            {"timestamp": "2026-12-13T15:48:00Z", "textPayload": "ModuleNotFoundError: No module named 'pythonjsonlogger'"},
            {
                "timestamp": "2026-12-13T15:49:00Z",
                "textPayload": "[epoch 03/20] loss=0.4100 clean_acc=0.9510 (canon=0.9600, key=0.9200) phone_acc=0.9150 (canon=0.9250) (210.0s)",
            },
        ],
        "888001": [
            {"timestamp": "2026-12-13T14:01:00Z", "textPayload": "TRAINING_COMPLETE"},
        ],
    }

    def fake_run(cmd: list[str], *, timeout: int = 45) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(cmd))
        if cmd[:4] == ["gcloud", "ai", "custom-jobs", "list"]:
            if "--region=europe-west4" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(eu_jobs), "Using endpoint [eu]\n")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(us_jobs), "Using endpoint [us]\n")
        if cmd[:4] == ["gcloud", "ai", "custom-jobs", "describe"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(eu_jobs[0]), "")
        if cmd[:3] == ["gcloud", "logging", "read"]:
            flt = cmd[3]
            for jid, payload in logs_by_id.items():
                if f'job_id="{jid}"' in flt:
                    return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        if cmd[:3] == ["gcloud", "storage", "ls"]:
            return subprocess.CompletedProcess(cmd, 1, "", "One or more URLs matched no objects.\n")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(check_jobs_mod, "_run_cmd", fake_run)

    # 1. Machine-readable --json output
    rc = check_jobs_mod.main(
        ["--project", "my-proj", "--bucket", "gs://my-bucket", "--regions", "europe-west4,us-central1", "--json"]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["project"] == "my-proj"
    assert data["bucket"] == "gs://my-bucket"
    assert [j["display_name"] for j in data["jobs"]] == ["diga-cell-v2-a100", "diga-vlm-v2-a100"]
    assert data["jobs"][0]["progress"]["epoch"] == 3
    assert data["jobs"][0]["progress"]["exact_acc"] == pytest.approx(0.9510)
    assert len(data["gcs_outputs"]) == len(check_jobs_mod.GCS_WEIGHT_TARGETS)
    assert [g["target"] for g in data["gcs_outputs"]] == [
        "diga_cell_v2",
        "diga_vlm_v2",
        "diga_vlm_v3",
        "diga_restore_v2",
        "diga_layout_v1",
    ]
    assert all(g["exists"] is False and g["error"] is None for g in data["gcs_outputs"])
    assert any("--project=my-proj" in c for c in recorded_cmds)

    # 2. Human-readable output via explicit project & bucket
    rc2 = check_jobs_mod.main(
        ["--job-id", "999001", "--project", "test-gcp-project", "--bucket", "gs://test-diga-bucket"]
    )
    assert rc2 == 0
    out_txt = capsys.readouterr().out
    assert "diga-cell-v2-a100" in out_txt
    assert "ep 3/20" in out_txt
    assert "exact=0.9510" in out_txt
    assert "pythonjsonlogger" not in out_txt
    assert "GCS WEIGHT ARTIFACTS" in out_txt
    assert "DONE.txt" in out_txt
    assert "diga_layout_v1" in out_txt

    # 3. Missing project/bucket fails cleanly with exit code 2
    monkeypatch.delenv("DIGA_GCP_PROJECT", raising=False)
    monkeypatch.delenv("DIGA_GCS_BUCKET", raising=False)
    monkeypatch.setattr(check_jobs_mod, "DEFAULT_PROJECT", "")
    monkeypatch.setattr(check_jobs_mod, "DEFAULT_BUCKET", "")
    rc_missing = check_jobs_mod.main(["--job-id", "999001"])
    assert rc_missing == 2
    assert "DIGA_GCP_PROJECT" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 2. tools/launch_vertex_v2.py & tools/deploy_vlm_v2.sh contracts
# ---------------------------------------------------------------------------


def _assert_valid_bash(script: str) -> None:
    proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
    assert proc.returncode == 0, f"Invalid bash syntax:\n{proc.stderr}\n---\n{script}"


def test_launch_vertex_v2_cell_dry_run(
    launch_v2_mod: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    monkeypatch.delenv("CLOUDSDK_CORE_PROJECT", raising=False)
    rc = launch_v2_mod.main(
        [
            "--job",
            "cell",
            "--dry-run",
            "--project",
            "test-gcp-project",
            "--bucket",
            "gs://test-diga-bucket",
        ]
    )
    assert rc == 0
    assert os.environ.get("CLOUDSDK_CORE_PROJECT") == "test-gcp-project"
    out = capsys.readouterr().out

    assert "diga-cell-v2-a100" in out
    assert "--project=test-gcp-project" in out
    assert "--region=europe-west4" in out
    assert "a2-highgpu-1g" in out
    assert "NVIDIA_TESLA_A100" in out
    assert "gs://test-diga-bucket/data/cell_crops_v2.tar" in out
    assert "gs://test-diga-bucket/weights/diga_cell_v2" in out
    assert "python3 -m diga.models.train_cell" in out
    assert "--resume" in out
    assert "--no-gpu-lock" in out
    assert "weights/diga_cell_v2/DONE.txt" in out

    # Validate rendered container script bash syntax directly.
    args = launch_v2_mod.build_arg_parser().parse_args(
        ["--job", "cell", "--bucket", "gs://test-diga-bucket", "--dry-run"]
    )
    specs = launch_v2_mod.build_job_specs(args)
    assert len(specs) == 1
    assert specs[0].key == "cell"
    assert specs[0].uv_python is None
    assert launch_v2_mod.resolve_image_uri(specs[0].region).startswith("europe-docker.pkg.dev/")
    script = launch_v2_mod.render_vertex_script(
        code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
        data_tar_gcs=specs[0].data_tar_gcs,
        gcs_out=specs[0].gcs_out,
        train_cmd=specs[0].train_cmd,
        extra_pip=specs[0].extra_pip,
        init_weights_gcs=specs[0].init_weights_gcs,
        uv_python=specs[0].uv_python,
        uv_torch_index=specs[0].uv_torch_index,
    )
    _assert_valid_bash(script)
    assert "uv venv" not in script
    assert "pip install -q --upgrade pip" in script


def test_launch_vertex_v2_layout_dry_run_and_env_resolution(
    launch_v2_mod: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    # Missing project/bucket fails cleanly with exit code 2.
    monkeypatch.delenv("DIGA_GCP_PROJECT", raising=False)
    monkeypatch.delenv("DIGA_GCS_BUCKET", raising=False)
    monkeypatch.setattr(launch_v2_mod, "DEFAULT_PROJECT", "")
    monkeypatch.setattr(launch_v2_mod, "DEFAULT_BUCKET", "")
    rc_err = launch_v2_mod.main(["--job", "layout", "--dry-run"])
    assert rc_err == 2
    assert "DIGA_GCP_PROJECT" in capsys.readouterr().err

    # Env vars resolve project & bucket cleanly.
    monkeypatch.setenv("DIGA_GCP_PROJECT", "test-gcp-project")
    monkeypatch.setenv("DIGA_GCS_BUCKET", "gs://test-diga-bucket")
    rc = launch_v2_mod.main(["--job", "layout", "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "diga-layout-v1-a100" in out
    assert "--project=test-gcp-project" in out
    assert "--region=europe-west4" in out
    assert "a2-highgpu-1g" in out
    assert "NVIDIA_TESLA_A100" in out
    assert "gs://test-diga-bucket/data/layout_v1.tar" in out
    assert "gs://test-diga-bucket/weights/diga_layout_v1" in out
    assert "pymupdf" in out
    assert "python3 -m diga.models.train_layout" in out
    assert "--samples-per-epoch" not in out

    # Custom hyperparameters including --layout-samples-per-epoch > 0.
    args = launch_v2_mod.build_arg_parser().parse_args(
        [
            "--job",
            "layout",
            "--layout-region",
            "us-central1",
            "--layout-epochs",
            "40",
            "--layout-batch-size",
            "12",
            "--layout-lr",
            "2e-4",
            "--layout-samples-per-epoch",
            "2500",
            "--dry-run",
        ]
    )
    specs = launch_v2_mod.build_job_specs(args)
    assert len(specs) == 1
    spec = specs[0]
    assert spec.key == "layout"
    assert spec.region == "us-central1"
    assert "--epochs 40" in spec.train_cmd
    assert "--batch-size 12" in spec.train_cmd
    assert "--samples-per-epoch 2500" in spec.train_cmd
    assert "--resume" in spec.train_cmd
    assert "--no-gpu-lock" in spec.train_cmd
    script = launch_v2_mod.render_vertex_script(
        code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
        data_tar_gcs=spec.data_tar_gcs,
        gcs_out=spec.gcs_out,
        train_cmd=spec.train_cmd,
        extra_pip=spec.extra_pip,
        init_weights_gcs=spec.init_weights_gcs,
    )
    _assert_valid_bash(script)

    # --job all schedules cell + vlm + layout.
    all_specs = launch_v2_mod.build_job_specs(
        launch_v2_mod.build_arg_parser().parse_args(["--job", "all", "--dry-run"])
    )
    assert [s.key for s in all_specs] == ["cell", "vlm", "layout"]


def test_launch_vertex_v2_vlm_dry_run_quoting_and_gpu_overrides(
    launch_v2_mod: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    # Default VLM preset: a100-40 (a2-highgpu-1g / NVIDIA_TESLA_A100) in europe-west4,
    # Python 3.12 uv venv bootstrap, max_seq_len=10240, timeout_sec=57600.
    rc = launch_v2_mod.main(
        [
            "--job",
            "vlm",
            "--dry-run",
            "--project",
            "custom-proj-123",
            "--bucket",
            "gs://custom-diga-bucket/",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out

    assert "diga-vlm-v2-a100" in out
    assert "--project=custom-proj-123" in out
    assert "--region=europe-west4" in out
    assert "a2-highgpu-1g" in out
    assert "NVIDIA_TESLA_A100" in out
    assert "timeout_sec:      57600" in out
    assert "europe-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest" in out
    assert "gs://custom-diga-bucket/data/vlm_sft_v2.tar" in out
    assert "gs://custom-diga-bucket/weights/diga_vlm_v2" in out
    assert "gs://custom-diga-bucket/weights/diga_vlm_v1/last_adapter" in out
    assert "/work/venv/bin/python -m diga.models.train_vlm" in out
    assert "--max-seq-len 10240" in out
    assert "--stage2-focus" in out
    assert "--save-every-updates 50" in out

    # Crucial shell-quoting & Python 3.12 uv bootstrap checks.
    monkeypatch.setenv("DIGA_GCP_PROJECT", "test-gcp-project")
    monkeypatch.setenv("DIGA_GCS_BUCKET", "gs://test-diga-bucket")
    args_def = launch_v2_mod.build_arg_parser().parse_args(["--job", "vlm", "--dry-run"])
    vlm_spec = launch_v2_mod.build_job_specs(args_def)[0]
    assert vlm_spec.region == "europe-west4"
    assert vlm_spec.machine_type == "a2-highgpu-1g"
    assert vlm_spec.accelerator_type == "NVIDIA_TESLA_A100"
    assert vlm_spec.timeout_sec == 57600
    assert vlm_spec.uv_python == "3.12"
    assert vlm_spec.uv_torch_index == "https://download.pytorch.org/whl/cu128"

    script = launch_v2_mod.render_vertex_script(
        code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
        data_tar_gcs=vlm_spec.data_tar_gcs,
        gcs_out=vlm_spec.gcs_out,
        train_cmd=vlm_spec.train_cmd,
        extra_pip=vlm_spec.extra_pip,
        init_weights_gcs=vlm_spec.init_weights_gcs,
        uv_python=vlm_spec.uv_python,
        uv_torch_index=vlm_spec.uv_torch_index,
    )
    _assert_valid_bash(script)
    assert "pip install -q uv" in script
    assert "uv venv /work/venv --python 3.12" in script
    assert (
        "uv pip install --python /work/venv/bin/python -q torch torchvision "
        "--index-url https://download.pytorch.org/whl/cu128"
    ) in script
    assert "pip install -q --upgrade pip" not in script

    uv_pkg_lines = [
        ln
        for ln in script.splitlines()
        if ln.startswith("uv pip install --python /work/venv/bin/python -q ")
        and "transformers" in ln
    ]
    assert len(uv_pkg_lines) == 1
    for spec in ("transformers>=5.0", "peft>=0.15", "accelerate>=1.0"):
        assert f"'{spec}'" in uv_pkg_lines[0] or f'"{spec}"' in uv_pkg_lines[0]
    parsed_tokens = shlex.split(uv_pkg_lines[0])
    for pkg in (
        "transformers>=5.0",
        "peft>=0.15",
        "accelerate>=1.0",
        "safetensors",
        "kernels",
        "qwen-vl-utils",
        "rapidfuzz",
        "pillow",
        "numpy",
        "opencv-python-headless",
    ):
        assert pkg in parsed_tokens

    # Optional override: --vlm-gpu a100-80 --vlm-region us-central1.
    rc80 = launch_v2_mod.main(
        ["--job", "vlm", "--vlm-gpu", "a100-80", "--vlm-region", "us-central1", "--dry-run"]
    )
    assert rc80 == 0
    out80 = capsys.readouterr().out
    assert "--region=us-central1" in out80
    assert "a2-ultragpu-1g" in out80
    assert "NVIDIA_A100_80GB" in out80
    assert "NVIDIA_TESLA_A100" not in out80
    assert "us-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest" in out80


def test_launch_vertex_v2_restore_job_and_vertex_contract(
    launch_v2_mod: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    from diga.models.vertex import render_vertex_script, submit_vertex_job

    parser = launch_v2_mod.build_arg_parser()
    job_action = next(a for a in parser._actions if "--job" in a.option_strings)

    if "restore" in (job_action.choices or ()):
        rc = launch_v2_mod.main(["--job", "restore", "--dry-run"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "train_restore" in out
        assert "weights/diga_restore_v2" in out
        assert "NVIDIA_TESLA_A100" in out
        specs = launch_v2_mod.build_job_specs(parser.parse_args(["--job", "restore", "--dry-run"]))
        assert any(s.key == "restore" for s in specs)
    else:
        # Base launcher currently exposes cell/vlm/both; confirm clean CLI rejection of --job restore
        # and verify the underlying vertex.py restore v2 submission & script contract directly.
        with pytest.raises(SystemExit) as exc_info:
            launch_v2_mod.main(["--job", "restore", "--dry-run"])
        assert exc_info.value.code == 2

    captured: dict[str, Any] = {}

    def fake_check_output(cmd: list[str], text: bool = True) -> str:
        captured["cmd"] = list(cmd)
        cfg_arg = next(a for a in cmd if a.startswith("--config="))
        cfg_path = Path(cfg_arg.split("=", 1)[1])
        captured["cfg"] = json.loads(cfg_path.read_text(encoding="utf-8"))
        return json.dumps({"name": "projects/123456789000/locations/europe-west4/customJobs/777123"})

    monkeypatch.setattr(subprocess, "check_output", fake_check_output)

    restore_cmd = (
        "python3 -m diga.models.train_restore "
        "--data /work/data/restoration "
        "--out /work/out "
        "--epochs 24 "
        "--batch-size 12 "
        "--grad-accum 2 "
        "--no-gpu-lock "
        "--gcs-out gs://test-diga-bucket/weights/diga_restore_v2"
    )
    job_name = submit_vertex_job(
        display_name="diga-restore-v2-a100",
        train_cmd=restore_cmd,
        data_tar_gcs="gs://test-diga-bucket/data/restoration_v2.tar",
        data_dir_name="restoration",
        gcs_out="gs://test-diga-bucket/weights/diga_restore_v2",
        extra_pip="opencv-python-headless pillow scipy rapidfuzz",
        project="test-gcp-project",
        region="europe-west4",
        bucket="gs://test-diga-bucket",
        machine_type="a2-highgpu-1g",
        accelerator_type="NVIDIA_TESLA_A100",
        strategy="SPOT",
    )
    assert job_name.endswith("/777123")
    assert "--project=test-gcp-project" in captured["cmd"]
    assert "--region=europe-west4" in captured["cmd"]
    assert "--display-name=diga-restore-v2-a100" in captured["cmd"]
    pool_spec = captured["cfg"]["workerPoolSpecs"][0]
    assert pool_spec["machineSpec"]["machineType"] == "a2-highgpu-1g"
    assert pool_spec["machineSpec"]["acceleratorType"] == "NVIDIA_TESLA_A100"
    assert captured["cfg"]["scheduling"]["strategy"] == "SPOT"

    script = render_vertex_script(
        code_gcs="gs://test-diga-bucket/code/diga_models_code.tar.gz",
        data_tar_gcs="gs://test-diga-bucket/data/restoration_v2.tar",
        gcs_out="gs://test-diga-bucket/weights/diga_restore_v2",
        train_cmd=restore_cmd,
        extra_pip="opencv-python-headless pillow scipy rapidfuzz",
    )
    _assert_valid_bash(script)
    assert "weights/diga_restore_v2/DONE.txt" in script
    assert "train_restore" in script


def test_deploy_vlm_v2_script_contract():
    script_path = TOOLS_DIR / "deploy_vlm_v2.sh"
    assert script_path.is_file()

    # 1. Valid bash syntax
    syntax = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True, check=False)
    assert syntax.returncode == 0, syntax.stderr

    # 2. --help exits 0 and documents expected CLI contract and defaults
    help_proc = subprocess.run(
        ["bash", str(script_path), "--help"], capture_output=True, text=True, check=False
    )
    assert help_proc.returncode == 0
    for expected in (
        "--gcs-adapter",
        "--stage-dir",
        "--converter-dir",
        "--activate",
        "--project",
        "--force",
        "DIGA_GCP_PROJECT",
        "DIGA_GCS_BUCKET",
        "weights/diga_vlm_v2/best_adapter",
        "last_adapter",
    ):
        assert expected in help_proc.stdout

    # 3. Unknown argument & missing option value fail cleanly with exit 2
    bad_arg = subprocess.run(
        ["bash", str(script_path), "--bogus-flag"], capture_output=True, text=True, check=False
    )
    assert bad_arg.returncode == 2
    missing_val = subprocess.run(
        ["bash", str(script_path), "--gcs-adapter"], capture_output=True, text=True, check=False
    )
    assert missing_val.returncode == 2


# ---------------------------------------------------------------------------
# 3. src/diga/models/benchmark.py: --compare-baseline promotion gate logic
# ---------------------------------------------------------------------------


def test_benchmark_compare_baseline_promote_when_improved(benchmark_mod: types.ModuleType):
    baseline = {
        "diga-suite__clean": {
            "reader": "diga-suite",
            "condition": "clean",
            "n_tables": 20,
            "mean_sec": 8.50,
            "disagreements_total": 45,
            "overall": {
                "cell_canon_acc": 0.9100,
                "cell_strict_acc": 0.8800,
                "figure_canon_acc": 0.9250,
                "footnote_key_f1": 0.8400,
                "label_cer": 0.0450,
                "row_shift_rate": 0.0320,
                "box_iou": 0.7800,
                "n_gt_cells": 2400,
            },
            "by_book": {
                "anuario-es-1908": {
                    "cell_canon_acc": 0.9000,
                    "figure_canon_acc": 0.9100,
                    "pos_strict_acc": 0.8500,
                    "box_iou": 0.7600,
                }
            },
        }
    }
    candidate_improved = {
        "reader": "diga-suite",
        "condition": "clean",
        "n_tables": 20,
        "mean_sec": 7.90,  # lower is better -> improved
        "disagreements_total": 30,  # count key -> info
        "overall": {
            "cell_canon_acc": 0.9350,  # higher -> improved
            "cell_strict_acc": 0.8800,  # unchanged
            "figure_canon_acc": 0.9480,  # higher -> improved
            "footnote_key_f1": 0.8950,  # higher -> improved
            "label_cer": 0.0310,  # lower -> improved
            "row_shift_rate": 0.0190,  # lower -> improved
            "box_iou": 0.8150,  # higher -> improved
            "n_gt_cells": 2405,  # count key -> info
        },
        "by_book": {
            "anuario-es-1908": {
                "cell_canon_acc": 0.9300,
                "figure_canon_acc": 0.9400,
                "pos_strict_acc": 0.8850,
                "box_iou": 0.8000,
            }
        },
    }

    diff = benchmark_mod.compare_with_baseline(candidate_improved, baseline, "diga-suite__clean")
    assert diff["found"] is True
    assert diff["regressed"] == []
    assert set(diff["improved"]) == {
        "cell_canon_acc",
        "figure_canon_acc",
        "footnote_key_f1",
        "label_cer",
        "row_shift_rate",
        "box_iou",
        "mean_sec",
    }
    assert diff["unchanged"] == ["cell_strict_acc"]
    assert diff["deltas"]["n_gt_cells"]["status"] == "info"
    assert diff["deltas"]["disagreements_total"]["status"] == "info"
    assert diff["by_book"]["anuario-es-1908"]["figure_canon_acc"]["delta"] == pytest.approx(0.03)

    table = benchmark_mod.format_baseline_comparison(diff, Path("runs/baseline.json"))
    assert "=== BASELINE COMPARISON [diga-suite__clean] vs runs/baseline.json ===" in table
    assert "7 improved, 0 regressed, 1 unchanged" in table
    assert "regressions:" not in table
    assert "anuario-es-1908" in table


def test_benchmark_compare_baseline_hold_when_regressed(benchmark_mod: types.ModuleType):
    baseline = {
        "diga-suite__phone_photo": {
            "mean_sec": 9.20,
            "overall": {
                "cell_canon_acc": 0.8700,
                "figure_canon_acc": 0.8850,
                "label_cer": 0.0620,
                "row_shift_rate": 0.0410,
                "box_iou": 0.7200,
            },
        }
    }
    candidate_regressed = {
        "mean_sec": 9.20,
        "overall": {
            "cell_canon_acc": 0.8750,  # improved
            "figure_canon_acc": 0.8610,  # regressed (higher is better)
            "label_cer": 0.0790,  # regressed (lower is better)
            "row_shift_rate": 0.0550,  # regressed (lower is better)
            "box_iou": 0.7200,  # unchanged
        },
    }

    diff = benchmark_mod.compare_with_baseline(
        candidate_regressed, baseline, "diga-suite__phone_photo"
    )
    assert diff["found"] is True
    assert diff["improved"] == ["cell_canon_acc"]
    assert set(diff["regressed"]) == {"figure_canon_acc", "label_cer", "row_shift_rate"}
    assert set(diff["unchanged"]) == {"box_iou", "mean_sec"}

    table = benchmark_mod.format_baseline_comparison(diff)
    assert "1 improved, 3 regressed, 2 unchanged" in table
    assert "| regressions:" in table
    assert "figure_canon_acc" in table
    assert "label_cer" in table
    assert "row_shift_rate" in table


def test_benchmark_compare_baseline_cells_and_restore_polarity(benchmark_mod: types.ModuleType):
    # Cell head-to-head benchmark: exact_acc higher=better, cer & ece lower=better.
    cell_base = {
        "cells__clean": {
            "n_cells": 2000,
            "diga_cell": {"exact_acc": 0.9400, "canon_acc": 0.9550, "cer": 0.0210, "ece": 0.0180},
        }
    }
    cell_better = {
        "n_cells": 2000,
        "diga_cell": {"exact_acc": 0.9610, "canon_acc": 0.9710, "cer": 0.0120, "ece": 0.0110},
    }
    cell_worse_cal = {
        "n_cells": 2000,
        "diga_cell": {"exact_acc": 0.9610, "canon_acc": 0.9710, "cer": 0.0120, "ece": 0.0490},
    }

    diff_ok = benchmark_mod.compare_with_baseline(cell_better, cell_base, "cells__clean")
    assert diff_ok["regressed"] == []
    assert set(diff_ok["improved"]) == {
        "diga_cell.exact_acc",
        "diga_cell.canon_acc",
        "diga_cell.cer",
        "diga_cell.ece",
    }

    diff_hold = benchmark_mod.compare_with_baseline(cell_worse_cal, cell_base, "cells__clean")
    assert diff_hold["regressed"] == ["diga_cell.ece"]

    # Restoration benchmark: PSNR/SSIM higher=better, sec_per_page lower=better.
    restore_base = {
        "restore-psnr__clean": {
            "n_pages": 24,
            "psnr_restored_db": 26.80,
            "ssim_restored": 0.9120,
            "sec_per_page": 0.45,
        }
    }
    restore_worse = {
        "n_pages": 24,
        "psnr_restored_db": 26.10,
        "ssim_restored": 0.9050,
        "sec_per_page": 0.62,
    }
    diff_rest = benchmark_mod.compare_with_baseline(restore_worse, restore_base, "restore-psnr__clean")
    assert set(diff_rest["regressed"]) == {"psnr_restored_db", "ssim_restored", "sec_per_page"}


def test_benchmark_cli_compare_baseline_end_to_end_and_missing_paths(
    benchmark_mod: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    baseline_path = tmp_path / "baseline.json"
    out_path = tmp_path / "candidate.json"
    baseline_path.write_text(
        json.dumps(
            {
                "diga-suite__clean": {
                    "mean_sec": 8.0,
                    "overall": {"cell_canon_acc": 0.90, "figure_canon_acc": 0.91, "label_cer": 0.05},
                }
            }
        ),
        encoding="utf-8",
    )

    # 1. Missing baseline file fails fast before running benchmark
    with pytest.raises(FileNotFoundError):
        benchmark_mod.main(
            [
                "--mode",
                "diga-suite",
                "--condition",
                "clean",
                "--out",
                str(out_path),
                "--compare-baseline",
                str(tmp_path / "does_not_exist.json"),
            ]
        )

    # 2. Improved candidate via CLI prints promotion-ready zero-regression table
    monkeypatch.setattr(
        benchmark_mod,
        "benchmark_diga_vlm_or_suite",
        lambda *a, **kw: {
            "mean_sec": 7.4,
            "overall": {"cell_canon_acc": 0.94, "figure_canon_acc": 0.95, "label_cer": 0.03},
        },
    )
    benchmark_mod.main(
        [
            "--mode",
            "diga-suite",
            "--condition",
            "clean",
            "--out",
            str(out_path),
            "--compare-baseline",
            str(baseline_path),
            "--no-gpu-lock",
        ]
    )
    out_improved = capsys.readouterr().out
    assert "4 improved, 0 regressed, 0 unchanged" in out_improved
    assert "regressions:" not in out_improved
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["diga-suite__clean"]["overall"]["figure_canon_acc"] == 0.95

    # 3. Regressed candidate via CLI flags regressions for HOLD gate
    monkeypatch.setattr(
        benchmark_mod,
        "benchmark_diga_vlm_or_suite",
        lambda *a, **kw: {
            "mean_sec": 8.0,
            "overall": {"cell_canon_acc": 0.92, "figure_canon_acc": 0.87, "label_cer": 0.08},
        },
    )
    benchmark_mod.main(
        [
            "--mode",
            "diga-suite",
            "--condition",
            "clean",
            "--out",
            str(out_path),
            "--compare-baseline",
            str(baseline_path),
            "--no-gpu-lock",
        ]
    )
    out_regressed = capsys.readouterr().out
    assert "1 improved, 2 regressed, 1 unchanged" in out_regressed
    assert "regressions: figure_canon_acc, label_cer" in out_regressed

    # 4. Missing key in baseline reports available keys cleanly instead of crashing
    diff_missing = benchmark_mod.compare_with_baseline(
        {"overall": {"cell_canon_acc": 0.9}},
        json.loads(baseline_path.read_text(encoding="utf-8")),
        "diga-suite__extreme",
    )
    assert diff_missing["found"] is False
    assert diff_missing["available_keys"] == ["diga-suite__clean"]
    msg = benchmark_mod.format_baseline_comparison(diff_missing, baseline_path)
    assert "not found in baseline" in msg
    assert "diga-suite__clean" in msg


# ---------------------------------------------------------------------------
# 4. src/diga/models/train_vlm.py: chunked CE loss & atomic GCS sync
# ---------------------------------------------------------------------------


def test_chunked_causal_lm_loss_matches_full_ce_and_gradients():
    torch = pytest.importorskip("torch")
    import torch.nn as nn
    import torch.nn.functional as F
    from diga.models.train_vlm import _chunked_causal_lm_loss

    class _TinyBackbone(nn.Module):
        def __init__(self, vocab: int, d_model: int) -> None:
            super().__init__()
            self.embed = nn.Embedding(vocab, d_model)
            self.proj = nn.Linear(d_model, d_model)
            self.norm = nn.LayerNorm(d_model)

        def forward(
            self,
            input_ids: torch.Tensor,
            attention_mask: torch.Tensor | None = None,
            use_cache: bool = False,
        ) -> types.SimpleNamespace:
            assert use_cache is False
            h = self.norm(torch.tanh(self.proj(self.embed(input_ids))))
            return types.SimpleNamespace(last_hidden_state=h)

    class _TinyCausalLM(nn.Module):
        def __init__(self, vocab: int, d_model: int) -> None:
            super().__init__()
            self.model = _TinyBackbone(vocab, d_model)
            self.lm_head = nn.Linear(d_model, vocab, bias=False)

        def forward(self, input_ids: torch.Tensor, labels: torch.Tensor, **kwargs: Any) -> types.SimpleNamespace:
            h = self.model(input_ids=input_ids, use_cache=False).last_hidden_state
            logits = self.lm_head(h)
            loss = F.cross_entropy(
                logits[:, :-1, :].reshape(-1, logits.shape[-1]).float(),
                labels[:, 1:].reshape(-1),
                ignore_index=-100,
            )
            return types.SimpleNamespace(loss=loss, logits=logits)

    class _FakePeftWrapper:
        def __init__(self, base: nn.Module) -> None:
            self._base = base

        def get_base_model(self) -> nn.Module:
            return self._base

    torch.manual_seed(1234)
    vocab, d_model, seq_len = 64, 16, 37
    tiny = _TinyCausalLM(vocab, d_model)
    peft_wrapped = _FakePeftWrapper(tiny)

    input_ids = torch.randint(0, vocab, (1, seq_len))
    labels = input_ids.clone()
    labels[:, :12] = -100  # masked user/system/image prompt prefix
    labels[:, 20] = -100   # internal masked token -> 23 valid assistant tokens (5 chunks at chunk_size=5)
    batch = {
        "input_ids": input_ids,
        "attention_mask": torch.ones_like(input_ids),
        "labels": labels,
    }

    # 1. Reference full-vocab Cross-Entropy loss + gradients
    tiny.train()
    tiny.zero_grad(set_to_none=True)
    ref_loss = tiny(**batch).loss
    ref_loss.backward()
    ref_grads = {name: p.grad.detach().clone() for name, p in tiny.named_parameters()}

    # 2. Chunked Cross-Entropy loss + gradients via PEFT wrapper (chunk_size=5 -> multi-chunk)
    tiny.zero_grad(set_to_none=True)
    chunked_loss = _chunked_causal_lm_loss(peft_wrapped, batch, chunk_size=5)
    chunked_loss.backward()
    chunked_grads = {name: p.grad.detach().clone() for name, p in tiny.named_parameters()}

    assert abs(float(chunked_loss.item()) - float(ref_loss.item())) < 1e-5
    for name, ref_g in ref_grads.items():
        got_g = chunked_grads[name]
        assert got_g is not None
        assert float(got_g.abs().max().item()) > 0.0
        assert float((got_g - ref_g).abs().max().item()) < 1e-5, f"grad mismatch in {name}"

    # 3. Eval mode under torch.inference_mode() (no checkpointing) matches exactly
    tiny.eval()
    with torch.inference_mode():
        eval_loss = _chunked_causal_lm_loss(peft_wrapped, batch, chunk_size=5)
    assert abs(float(eval_loss.item()) - float(ref_loss.item())) < 1e-5

    # 4. All-masked labels return 0.0 tensor with grad cleanly
    tiny.train()
    tiny.zero_grad(set_to_none=True)
    masked_batch = {**batch, "labels": torch.full_like(labels, -100)}
    zero_loss = _chunked_causal_lm_loss(peft_wrapped, masked_batch, chunk_size=5)
    assert float(zero_loss.item()) == 0.0
    assert zero_loss.requires_grad is True
    zero_loss.backward()

    # 5. Fallback for mock models without .model / .lm_head
    class _MinimalMockModel:
        def __call__(self, **kw: Any) -> types.SimpleNamespace:
            return types.SimpleNamespace(loss=torch.tensor(1.2345))

    fb_loss = _chunked_causal_lm_loss(_MinimalMockModel(), batch, chunk_size=5)
    assert float(fb_loss.item()) == pytest.approx(1.2345)


def test_train_vlm_sync_gcs_atomic_ordering_and_failure_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    pytest.importorskip("torch")
    from diga.models.train_vlm import _sync_gcs

    (tmp_path / "best_adapter").mkdir()
    (tmp_path / "best_adapter" / "adapter_model.safetensors").write_bytes(b"best")
    (tmp_path / "last_adapter").mkdir()
    (tmp_path / "last_adapter" / "adapter_model.safetensors").write_bytes(b"last")
    (tmp_path / "train_state.pt").write_bytes(b"state")
    (tmp_path / "history.json").write_text("[]", encoding="utf-8")

    calls: list[list[str]] = []

    def fake_run_ok(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run_ok)
    _sync_gcs(tmp_path, "gs://test-diga-bucket/weights/diga_vlm_v2/")

    assert len(calls) == 4
    assert calls[0][:4] == ["gsutil", "-m", "rsync", "-r"]
    assert calls[0][-1] == "gs://test-diga-bucket/weights/diga_vlm_v2/best_adapter"
    assert calls[1][:4] == ["gsutil", "-m", "rsync", "-r"]
    assert calls[1][-1] == "gs://test-diga-bucket/weights/diga_vlm_v2/last_adapter"
    assert calls[2][:2] == ["gsutil", "cp"]
    assert calls[2][-1] == "gs://test-diga-bucket/weights/diga_vlm_v2/train_state.pt"
    assert calls[3][:2] == ["gsutil", "cp"]
    assert calls[3][-1] == "gs://test-diga-bucket/weights/diga_vlm_v2/history.json"

    # If last_adapter rsync fails, log warning and DO NOT upload train_state.pt / history.json.
    fail_calls: list[list[str]] = []

    def fake_run_fail_last(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        fail_calls.append(list(cmd))
        if cmd[-1].endswith("/last_adapter"):
            return subprocess.CompletedProcess(cmd, 1, "", "AccessDeniedException: 403\n")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run_fail_last)
    _sync_gcs(tmp_path, "gs://test-diga-bucket/weights/diga_vlm_v2")
    out = capsys.readouterr().out
    assert "[WARN]" in out
    assert "last_adapter" in out
    assert "AccessDeniedException" in out
    assert not any(c[-1].endswith("train_state.pt") for c in fail_calls)
    assert not any(c[-1].endswith("history.json") for c in fail_calls)
