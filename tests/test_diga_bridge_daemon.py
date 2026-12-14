"""Tests for persistent ML worker daemon, reading metadata preservation, and cell_check caching.

Runs cleanly in BOTH the lean dig-a virtualenv (no torch/timm/rapidfuzz) and the ML virtualenv.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import threading
import time
import types
from typing import Any

from PIL import Image
import pymupdf
import pytest

from diga import cli, lib, pin
from diga.element import Element
from diga.models import cell_check, diga_bridge


def _make_mock_worker_python(tmp_path: Path) -> Path:
    """Create a runnable Python launcher that runs the real diga_bridge --worker with mock inference."""
    script = tmp_path / "mock_ml_worker.py"
    script.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "from PIL import Image\n"
        "# Strip '-m diga.models.diga_bridge' inserted by diga_bridge client\n"
        "argv = list(sys.argv[1:])\n"
        "if len(argv) >= 2 and argv[0] == '-m' and argv[1] == 'diga.models.diga_bridge':\n"
        "    argv = argv[2:]\n"
        "sys.argv = ['diga_bridge'] + argv\n"
        "# Emit noisy banners to both stdout and stderr to prove socket framing is immune\n"
        "print('WARNING: noisy startup banner on stdout', flush=True)\n"
        "print('UserWarning: noisy startup banner on stderr', file=sys.stderr, flush=True)\n"
        "from diga.models import cell_check, diga_bridge\n"
        "state = {'suite_loads': 0, 'calls': 0, 'recog_loads': 0}\n"
        "class _FakeResult:\n"
        "    def __init__(self, call_n):\n"
        "        self.call_n = call_n\n"
        "    def to_diga_reading(self, model_name='diga-suite:4bit-v1', region_box=None):\n"
        "        return {\n"
        "            'columns': [{'id': 'label', 'name': 'Country'}, {'id': 'c01', 'name': '1850'}],\n"
        "            'rows': [{\n"
        "                'id': 'r001',\n"
        "                'cells': {'label': 'France', 'c01': '1 234'},\n"
        "                'cell_boxes': {'label': [50.0, 100.0, 260.0, 130.0], 'c01': [300.0, 100.0, 422.0, 132.0]},\n"
        "                'cell_polys': {'c01': [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]},\n"
        "            }],\n"
        "            'method': {\n"
        "                'model': model_name,\n"
        "                'worker_pid': os.getpid(),\n"
        "                'suite_loads': state['suite_loads'],\n"
        "                'call_n': self.call_n,\n"
        "            },\n"
        "            'roles': {'r001': 'data'},\n"
        "            'head_texts': ['Country', '1850'],\n"
        "            'confidence': {'r001/c01': 0.97},\n"
        "            'verified_by': {'r001/c01': 'both_families_agree'},\n"
        "            'disagreements': [{'row': 0, 'col': 1, 'vlm': '1 234', 'cell': '1 235', 'chosen': '1 234', 'how': 'zoom_confirmed_vlm'}],\n"
        "            'boxes_reliable': (self.call_n % 2 == 0),\n"
        "            'notes': '1) provisional',\n"
        "        }\n"
        "class _FakeSuite:\n"
        "    def __init__(self):\n"
        "        self.restorer = None\n"
        "        self.cell_ocr = None\n"
        "    def extract_table(self, img_200, hi_res_img=None, hint=None):\n"
        "        print('NOISY INFERENCE LOG ON STDOUT', flush=True)\n"
        "        state['calls'] += 1\n"
        "        return _FakeResult(state['calls'])\n"
        "def _fake_get_suite(reader):\n"
        "    if reader not in diga_bridge._CACHED_SUITE:\n"
        "        state['suite_loads'] += 1\n"
        "        diga_bridge._CACHED_SUITE[reader] = _FakeSuite()\n"
        "    return diga_bridge._CACHED_SUITE[reader]\n"
        "def _fake_render(slug, page, **kw):\n"
        "    if int(page) == 999:\n"
        "        raise RuntimeError('simulated bad page')\n"
        "    return Image.new('RGB', (400, 600), 'white')\n"
        "class _FakePred:\n"
        "    def __init__(self, text, conf=0.95):\n"
        "        self.text = text\n"
        "        self.confidence = conf\n"
        "        self.min_char_conf = conf\n"
        "        self.char_confs = [conf]\n"
        "        self.runner_ups = []\n"
        "        self.category = 'fig'\n"
        "        self.has_key_prob = 0.0\n"
        "class _FakeRecog:\n"
        "    def __init__(self):\n"
        "        self.pid = os.getpid()\n"
        "        self.batch_calls = 0\n"
        "    def predict_batch(self, crops, batch_size=128):\n"
        "        self.batch_calls += 1\n"
        "        return [_FakePred(f'1234', 0.96) for _ in crops]\n"
        "def _fake_get_recog(checkpoint=None):\n"
        "    if cell_check._CACHED_CELL_RECOG is None:\n"
        "        state['recog_loads'] += 1\n"
        "        cell_check._CACHED_CELL_RECOG = _FakeRecog()\n"
        "    return cell_check._CACHED_CELL_RECOG\n"
        "_orig_verify = cell_check.verify_element_cells\n"
        "def _wrapped_verify(*args, **kwargs):\n"
        "    out = _orig_verify(*args, **kwargs)\n"
        "    out['recog_loads'] = state['recog_loads']\n"
        "    return out\n"
        "diga_bridge._get_suite = _fake_get_suite\n"
        "diga_bridge.render_page_rgb = _fake_render\n"
        "cell_check._get_cell_recognizer = _fake_get_recog\n"
        "cell_check.verify_element_cells = _wrapped_verify\n"
        "diga_bridge.main()\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _stop_pid(pid: int | None) -> None:
    if not pid or pid == os.getpid():
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        try:
            done_pid, _ = os.waitpid(pid, os.WNOHANG)
            if done_pid == pid:
                return
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.02)


def test_daemon_roundtrip_reuses_warm_pid_and_preserves_reading_fields(monkeypatch, tmp_path):
    sock_path = tmp_path / "w.sock"
    worker_py = _make_mock_worker_python(tmp_path)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "15")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: worker_py)

    worker_pid: int | None = None
    try:
        cols1, rows1, method1, note1 = diga_bridge.read_element(
            "diga-suite:4bit", "demo-book", 1, "table", box=[10.0, 20.0, 990.0, 980.0]
        )
        cols2, rows2, method2, note2 = diga_bridge.read_element(
            "diga-suite:4bit", "demo-book", 2, "table", box=[10.0, 20.0, 990.0, 980.0]
        )

        worker_pid = method1["worker_pid"]
        assert worker_pid != os.getpid()
        assert method2["worker_pid"] == worker_pid
        assert method1["suite_loads"] == 1
        assert method2["suite_loads"] == 1
        assert method1["call_n"] == 1
        assert method2["call_n"] == 2

        pong = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)
        assert pong == {"ok": True, "pid": worker_pid}

        assert [c["id"] for c in cols1] == ["label", "c01"]
        assert rows1[0]["cells"] == {"label": "France", "c01": "1 234"}
        assert rows1[0]["cell_boxes"]["c01"] == [300.0, 100.0, 422.0, 132.0]
        assert rows1[0]["cell_polys"]["c01"] == [[300.0, 102.0], [420.0, 100.0], [422.0, 130.0], [302.0, 132.0]]
        assert method1["disagreements"] == [
            {"row": 0, "col": 1, "vlm": "1 234", "cell": "1 235", "chosen": "1 234", "how": "zoom_confirmed_vlm"}
        ]
        # Verify both False and True values of boxes_reliable are preserved losslessly
        assert method1["boxes_reliable"] is False
        assert method2["boxes_reliable"] is True
        assert note1 == "1) provisional"
        assert note2 == "1) provisional"

        # Worker error must return clean DigaError without killing the persistent daemon
        with pytest.raises(lib.DigaError, match="simulated bad page"):
            diga_bridge.read_element("diga-suite:4bit", "demo-book", 999, "table")

        _, _, method3, _ = diga_bridge.read_element("diga-suite:4bit", "demo-book", 3, "table")
        assert method3["worker_pid"] == worker_pid
    finally:
        _stop_pid(worker_pid)


def test_daemon_idle_timeout_exits_cleanly_and_removes_socket(tmp_path):
    sock_path = tmp_path / "idle.sock"
    # Pre-create a stale dead file at sock_path to verify stale-socket recovery too
    sock_path.write_text("stale", encoding="utf-8")

    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = f"{src_dir}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir

    proc = subprocess.Popen(
        [sys.executable, "-m", "diga.models.diga_bridge", "--worker", "--sock", str(sock_path), "--idle-timeout", "0.4"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        deadline = time.monotonic() + 5.0
        pong = None
        while time.monotonic() < deadline:
            try:
                pong = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=0.5)
                if pong.get("ok"):
                    break
            except diga_bridge._DaemonTransportError:
                time.sleep(0.05)
        assert pong == {"ok": True, "pid": proc.pid}
        assert sock_path.exists()

        rc = proc.wait(timeout=5.0)
        assert rc == 0
        assert not sock_path.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=3.0)


def test_fallback_to_oneshot_when_daemon_disabled_or_stub_unsupported(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")

    stub_py = tmp_path / "stub_oneshot.py"
    stub_py.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "assert '--internal-read' in sys.argv\n"
        "out_path = pathlib.Path(sys.argv[sys.argv.index('--out') + 1])\n"
        "req = json.loads(sys.stdin.read())\n"
        "payload = {\n"
        "    'cols': [{'id': 'label', 'name': 'Item'}, {'id': 'c01', 'name': 'Val'}],\n"
        "    'rows': [{'id': 'r001', 'cells': {'label': 'Wheat', 'c01': '42'}}],\n"
        "    'method': {'reader': req['reader'], 'family': 'diga-multi-family', 'mode': 'oneshot'},\n"
        "    'note': None,\n"
        "}\n"
        "out_path.write_text(json.dumps(payload), encoding='utf-8')\n",
        encoding="utf-8",
    )
    stub_py.chmod(stub_py.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: stub_py)

    # Case 1: DIGA_ML_DAEMON=0 skips daemon entirely
    sock_disabled = tmp_path / "disabled.sock"
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_disabled))
    monkeypatch.setenv("DIGA_ML_DAEMON", "0")
    cols, rows, method, note = diga_bridge.read_element("diga-suite:4bit", "demo", 1, "table")
    assert [c["id"] for c in cols] == ["label", "c01"]
    assert rows[0]["cells"]["c01"] == "42"
    assert method["mode"] == "oneshot"
    assert note is None
    assert not sock_disabled.exists()

    # Case 2: DIGA_ML_DAEMON=1 with a stub that does not support --worker falls back cleanly
    sock_stub = tmp_path / "stub.sock"
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_stub))
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    cols2, rows2, method2, _ = diga_bridge.read_element("diga-suite:4bit", "demo", 1, "table")
    assert [c["id"] for c in cols2] == ["label", "c01"]
    assert rows2[0]["cells"]["c01"] == "42"
    assert method2["mode"] == "oneshot"
    assert not sock_stub.exists()


def test_worker_socket_path_distinguishes_venv_symlinks(monkeypatch, tmp_path):
    monkeypatch.delenv("DIGA_ML_WORKER_SOCK", raising=False)
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    real_py = tmp_path / "python3"
    real_py.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_a = tmp_path / "venv_a" / "bin" / "python"
    venv_b = tmp_path / "venv_b" / "bin" / "python"
    venv_a.parent.mkdir(parents=True)
    venv_b.parent.mkdir(parents=True)
    venv_a.symlink_to(real_py)
    venv_b.symlink_to(real_py)

    sock_a = diga_bridge._worker_socket_path(venv_a)
    sock_b = diga_bridge._worker_socket_path(venv_b)
    assert sock_a != sock_b
    assert sock_a.name.startswith("diga-ml-worker-")
    assert sock_a.suffix == ".sock"


def test_read_element_inproc_preserves_disagreements_and_boxes_reliable(monkeypatch):
    monkeypatch.setattr(diga_bridge, "render_page_rgb", lambda *a, **kw: Image.new("RGB", (200, 300), "white"))

    class _FakeRes:
        def __init__(self, payload: dict[str, Any], attr_reliable: bool | None = None):
            self._payload = payload
            if attr_reliable is not None:
                self.boxes_reliable = attr_reliable

        def to_diga_reading(self, model_name: str = "", region_box=None):
            return dict(self._payload)

    class _FakeSuite:
        def __init__(self, res):
            self._res = res

        def extract_table(self, img_200, hi_res_img=None, hint=None):
            return self._res

    disagreements = [{"row": 0, "col": 1, "vlm": "10", "cell": "11", "chosen": "10", "how": "zoom_confirmed_vlm"}]

    # Top-level boxes_reliable=False and disagreements
    res1 = _FakeRes(
        {
            "columns": [{"id": "label", "name": "L"}, {"id": "c01", "name": "V"}],
            "rows": [{"id": "r001", "cells": {"label": "A", "c01": "10"}}],
            "method": {"model": "m1"},
            "disagreements": disagreements,
            "boxes_reliable": False,
        }
    )
    monkeypatch.setattr(diga_bridge, "_get_suite", lambda reader: _FakeSuite(res1))
    _, _, method1, _ = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "table")
    assert method1["disagreements"] == disagreements
    assert method1["boxes_reliable"] is False

    # Nested method["boxes_reliable"]=True
    res2 = _FakeRes(
        {
            "columns": [{"id": "label", "name": "L"}],
            "rows": [{"id": "r001", "cells": {"label": "A"}}],
            "method": {"model": "m1", "boxes_reliable": True},
        }
    )
    monkeypatch.setattr(diga_bridge, "_get_suite", lambda reader: _FakeSuite(res2))
    _, _, method2, _ = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "table")
    assert method2["boxes_reliable"] is True

    # Attribute fallback on SuiteResult
    res3 = _FakeRes(
        {
            "columns": [{"id": "label", "name": "L"}],
            "rows": [{"id": "r001", "cells": {"label": "A"}}],
            "method": {"model": "m1"},
        },
        attr_reliable=False,
    )
    monkeypatch.setattr(diga_bridge, "_get_suite", lambda reader: _FakeSuite(res3))
    _, _, method3, _ = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "table")
    assert method3["boxes_reliable"] is False


@dataclass
class _MockPred:
    text: str
    confidence: float = 0.96
    min_char_conf: float = 0.94
    char_confs: list[float] | None = None
    runner_ups: list[tuple[str, float]] | None = None
    category: str = "fig"
    has_key_prob: float = 0.0

    def __post_init__(self) -> None:
        if self.char_confs is None:
            self.char_confs = [self.confidence]
        if self.runner_ups is None:
            self.runner_ups = []


class _MockRecognizer:
    def __init__(self, texts: list[str]):
        self.texts = texts
        self.calls = 0
        self.crop_sizes: list[tuple[int, int]] = []

    def predict_batch(self, crops: list[Image.Image], batch_size: int = 128) -> list[_MockPred]:
        self.calls += 1
        self.crop_sizes = [im.size for im in crops]
        return [_MockPred(self.texts[i % len(self.texts)]) for i in range(len(crops))]


def _setup_book_element(tmp_path: Path, slug: str = "cc-book") -> tuple[lib.Ref, Element]:
    pdf_path = tmp_path / f"{slug}.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=500, height=700)
    pg.insert_text((60, 100), "France  1234")
    doc.save(str(pdf_path))
    doc.close()

    assert cli.main(["add", str(pdf_path), "--slug", slug, "--from", "test"]) == 0
    ref = lib.Ref(slug, 1, "t1")
    el = Element(ref)
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "Value"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234"},
            "cell_boxes": {"label": [100.0, 100.0, 220.0, 120.0], "c01": [300.0, 100.0, 350.0, 120.0]},
        }
    ]
    ev = el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit", "family": "diga-multi-family"}, "tester")
    el.adopt(ev["id"], "adopt test", "tester")
    return ref, el


def test_cell_check_single_padding_agent_box_overlay_and_versioned_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")

    ref, el = _setup_book_element(tmp_path)
    # Fixed 1000x1000 render makes permille -> pixel math exact (1 pm == 1 px)
    render_calls = {"n": 0}

    def _fake_render(slug: str, page: int, *, dpi: int = 300, **kw) -> Image.Image:
        render_calls["n"] += 1
        return Image.new("RGB", (1000, 1000), "white")

    monkeypatch.setattr(diga_bridge, "render_page_rgb", _fake_render)
    # Sorted coords order is (r001, c01) then (r001, label)
    recog = _MockRecognizer(texts=["1234", "France"])

    # 1) Reading-box fallback + exact dataset.py single padding (bw=50 -> pad_x=5.0, bh=20 -> pad_y=4.4)
    res1 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert res1["n_checked"] == 2
    assert res1["n_agree"] == 2
    assert res1["n_flagged"] == 0
    assert recog.calls == 1
    assert render_calls["n"] == 1
    # Sorted order: (r001, c01) box [300, 100, 350, 120] -> x: [295, 355] (w=60), y: [floor(95.6)=95, ceil(124.4)=125] (h=30)
    # (r001, label) box [100, 100, 220, 120] -> bw=120 -> pad_x=min(8.0, 12.0)=8.0 -> x: [92, 228] (w=136), y: [95, 125] (h=30)
    assert recog.crop_sizes == [(60, 30), (136, 30)]

    cache_file = lib.cache_dir(ref.slug) / "diga_cell" / "p0001_t1.json"
    assert cache_file.exists()

    # 2) Repeat call hits disk cache without rendering or calling recognizer
    res2 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert res2 == res1
    assert recog.calls == 1
    assert render_calls["n"] == 1

    # 3) Write valid non-stale pin.json -> invalidates cache (pin_mtime + boxes changed)
    pin_path = el.dir / "pin.json"
    st_cur = el.state()
    pin_path.write_text(
        json.dumps(
            {
                "version": st_cur["version"],
                "fp": pin.fingerprint(st_cur),
                "cells": [
                    {"row": "r001", "col": "c01", "status": "traced", "how": "token", "box": [310.0, 110.0, 360.0, 130.0]},
                    {"row": "r001", "col": "label", "status": "text", "how": "token", "box": [100.0, 100.0, 220.0, 120.0]},
                ],
            }
        ),
        encoding="utf-8",
    )
    res3 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 2
    assert res3["cells"]["r001/c01"]["box"] == [310.0, 110.0, 360.0, 130.0]

    # 4) Overlay pin.agent_boxes on top of pin.json -> invalidates cache & picks up manual pinbox edit!
    pin.set_agent_box(el, "r001", "c01", [325.0, 115.0, 375.0, 135.0], "tester", src="agent")
    res4 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 3
    assert res4["cells"]["r001/c01"]["box"] == [325.0, 115.0, 375.0, 135.0]
    assert res4["cells"]["r001/label"]["box"] == [100.0, 100.0, 220.0, 120.0]

    # 5) Touching pin.json mtime invalidates cache even with unchanged boxes
    st_now = pin_path.stat()
    os.utime(pin_path, ns=(st_now.st_atime_ns, st_now.st_mtime_ns + 1_000_000_000))
    cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 4

    # 6) Element content edit (version bump) invalidates cache
    el.correct("r001", "c01", "1235", "tester", "print shows 1235", "1235")
    res6 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 5
    assert res6["cells"]["r001/c01"]["table_value"] == "1235"
    assert res6["n_agree"] == 1
    assert res6["n_flagged"] == 1

    # 7) Changing min_flag_conf or dpi invalidates cache
    res7 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.99)
    assert recog.calls == 6
    assert res7["n_flagged"] == 0

    cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=350, min_flag_conf=0.99)
    assert recog.calls == 7

    # 8) use_cache=False bypasses cache
    cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=350, min_flag_conf=0.99, use_cache=False)
    assert recog.calls == 8


def test_daemon_verify_roundtrip_reuses_worker_and_cache(monkeypatch, tmp_path):
    sock_path = tmp_path / "v.sock"
    worker_py = _make_mock_worker_python(tmp_path)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "15")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: worker_py)

    ref, _ = _setup_book_element(tmp_path, slug="v-book")
    worker_pid: int | None = None
    try:
        res1 = diga_bridge.verify_cells(ref.slug, 1, "t1", dpi=300, min_flag_conf=0.78)
        pong1 = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)
        worker_pid = pong1["pid"]

        # Cached repeat hits disk cache on the same daemon without loading a second recognizer
        res2 = diga_bridge.verify_cells(ref.slug, 1, "t1", dpi=300, min_flag_conf=0.78)
        # Uncached repeat runs inference again while reusing _CACHED_CELL_RECOG (recog_loads stays 1)
        res3 = diga_bridge.verify_cells(ref.slug, 1, "t1", dpi=300, min_flag_conf=0.78, use_cache=False)
        pong2 = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)

        assert pong2["pid"] == worker_pid
        assert res1["n_checked"] == 2
        assert res1["cells"]["r001/c01"]["diga_cell"] == "1234"
        assert res1["cells"]["r001/c01"]["agree"] is True
        assert res1["recog_loads"] == 1
        assert res2["cells"] == res1["cells"]
        assert res3["recog_loads"] == 1
    finally:
        _stop_pid(worker_pid)


def test_daemon_concurrent_spawn_is_serialized_by_lockfile(tmp_path):
    sock_path = tmp_path / "race.sock"
    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = f"{src_dir}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir

    cmd = [sys.executable, "-m", "diga.models.diga_bridge", "--worker", "--sock", str(sock_path), "--idle-timeout", "0.5"]
    p1 = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    p2 = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    try:
        deadline = time.monotonic() + 5.0
        pong = None
        while time.monotonic() < deadline:
            try:
                pong = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=0.5)
                if pong.get("ok"):
                    break
            except diga_bridge._DaemonTransportError:
                time.sleep(0.03)
        assert pong is not None and pong["ok"] is True
        assert pong["pid"] in (p1.pid, p2.pid)

        rc1 = p1.wait(timeout=5.0)
        rc2 = p2.wait(timeout=5.0)
        assert rc1 == 0 and rc2 == 0
        assert not sock_path.exists()
    finally:
        for p in (p1, p2):
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=3.0)


def test_handle_worker_request_restores_diga_home(monkeypatch, tmp_path):
    seen_homes: list[str] = []
    seen_env_homes: list[str | None] = []

    def _fake_read(reader, slug, page, kind, **kw):
        seen_homes.append(str(lib.home()))
        seen_env_homes.append(os.environ.get("DIGA_HOME"))
        if int(page) == 500:
            raise RuntimeError("boom")
        return [{"id": "text", "name": "text"}], [], {"reader": reader}, None

    monkeypatch.setattr(diga_bridge, "_read_element_inproc", _fake_read)

    # Case 1: DIGA_HOME was set -> thread-local lib.home() overridden without mutating os.environ, restored after success & error
    orig_home = str(tmp_path / "orig_lib")
    req_home = str(tmp_path / "req_lib")
    monkeypatch.setenv("DIGA_HOME", orig_home)

    ok_resp = diga_bridge._handle_worker_request(
        json.dumps({"op": "read", "diga_home": req_home, "reader": "diga-vlm:4bit", "slug": "b", "page": 1, "kind": "text"})
    )
    assert ok_resp["ok"] is True
    assert seen_homes[-1] == req_home
    assert seen_env_homes[-1] == orig_home
    assert str(lib.home()) == orig_home
    assert os.environ.get("DIGA_HOME") == orig_home

    err_resp = diga_bridge._handle_worker_request(
        json.dumps({"op": "read", "diga_home": req_home, "reader": "diga-vlm:4bit", "slug": "b", "page": 500, "kind": "text"})
    )
    assert err_resp["ok"] is False
    assert seen_homes[-1] == req_home
    assert seen_env_homes[-1] == orig_home
    assert str(lib.home()) == orig_home
    assert os.environ.get("DIGA_HOME") == orig_home

    # Case 2: DIGA_HOME was unset -> stays unset after request and lib.home() returns default
    monkeypatch.delenv("DIGA_HOME", raising=False)
    default_home = lib.home()
    ok_resp2 = diga_bridge._handle_worker_request(
        json.dumps({"op": "read", "diga_home": req_home, "reader": "diga-vlm:4bit", "slug": "b", "page": 2, "kind": "text"})
    )
    assert ok_resp2["ok"] is True
    assert seen_homes[-1] == req_home
    assert seen_env_homes[-1] is None
    assert "DIGA_HOME" not in os.environ
    assert lib.home() == default_home


def test_worker_socket_path_changes_with_vlm_server_and_backend(monkeypatch, tmp_path):
    monkeypatch.delenv("DIGA_ML_WORKER_SOCK", raising=False)
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    ml_py = tmp_path / "venv" / "bin" / "python"
    ml_py.parent.mkdir(parents=True)
    ml_py.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)
    monkeypatch.delenv("DIGA_VLM_SERVER", raising=False)
    sock_default = diga_bridge._worker_socket_path(ml_py)

    # Trailing slash normalizes to the same socket path
    monkeypatch.setenv("DIGA_VLM_SERVER", f"{diga_bridge.DEFAULT_VLM_SERVER_URL}/")
    assert diga_bridge._worker_socket_path(ml_py) == sock_default

    # Changing DIGA_VLM_SERVER changes the socket hash
    monkeypatch.setenv("DIGA_VLM_SERVER", "http://127.0.0.1:19999")
    sock_other_port = diga_bridge._worker_socket_path(ml_py)
    assert sock_other_port != sock_default

    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    sock_off = diga_bridge._worker_socket_path(ml_py)
    assert sock_off not in (sock_default, sock_other_port)

    # Changing DIGA_VLM_BACKEND changes the socket hash even with the same server URL
    monkeypatch.delenv("DIGA_VLM_SERVER", raising=False)
    monkeypatch.setenv("DIGA_VLM_BACKEND", "pytorch")
    sock_pytorch = diga_bridge._worker_socket_path(ml_py)
    assert sock_pytorch != sock_default
    assert sock_pytorch != sock_other_port


def _proc_zombie_children(parent_pid: int) -> list[int]:
    """Return PIDs of any defunct ('Z') direct children of parent_pid on Linux."""
    zombies: list[int] = []
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return zombies
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rparen = stat_txt.rfind(")")
        if rparen == -1:
            continue
        fields = stat_txt[rparen + 2 :].split()
        if len(fields) >= 2 and fields[0] == "Z" and int(fields[1]) == parent_pid:
            zombies.append(int(entry.name))
    return zombies


def test_detached_daemon_exits_with_zero_zombies(monkeypatch, tmp_path):
    sock_path = tmp_path / "detached.sock"
    worker_py = _make_mock_worker_python(tmp_path)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "0.4")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: worker_py)

    _, _, method, _ = diga_bridge.read_element("diga-suite:4bit", "demo-book", 1, "table")
    worker_pid = method["worker_pid"]
    assert worker_pid != os.getpid()

    # Detached via short-lived launcher: NOT a direct child of this process
    with pytest.raises(ChildProcessError):
        os.waitpid(worker_pid, os.WNOHANG)

    # Wait for idle exit WITHOUT reaping in parent -> PID 1 reaps cleanly with zero zombies
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if not diga_bridge._pid_is_alive(worker_pid) and not sock_path.exists():
            break
        time.sleep(0.05)

    assert not diga_bridge._pid_is_alive(worker_pid)
    assert not sock_path.exists()
    # Give PID 1 a brief moment if /proc entry is mid-reap, then assert completely gone & zero zombies
    gone_deadline = time.monotonic() + 2.0
    while time.monotonic() < gone_deadline and Path(f"/proc/{worker_pid}").exists():
        time.sleep(0.02)
    assert not Path(f"/proc/{worker_pid}").exists()
    assert _proc_zombie_children(os.getpid()) == []


def test_spawn_timeout_terminates_hung_worker_without_leak(monkeypatch, tmp_path):
    sock_path = tmp_path / "hung.sock"
    pid_file = tmp_path / "hung.pid"
    hung_py = tmp_path / "hung_worker.py"
    hung_py.write_text(
        f"#!{sys.executable}\n"
        f"import os, pathlib, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    hung_py.chmod(hung_py.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "5")

    with pytest.raises(diga_bridge._DaemonTransportError, match="did not become ready"):
        diga_bridge._spawn_ml_daemon(hung_py, sock_path, start_timeout_s=0.4)

    if pid_file.exists():
        hung_pid = int(pid_file.read_text(encoding="utf-8").strip())
        assert not diga_bridge._pid_is_alive(hung_pid)
    assert _proc_zombie_children(os.getpid()) == []


def test_live_busy_daemon_does_not_fallback_to_oneshot(monkeypatch, tmp_path):
    sock_path = tmp_path / "busy.sock"
    slow_py = tmp_path / "slow_worker.py"
    slow_py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "argv = list(sys.argv[1:])\n"
        "if len(argv) >= 2 and argv[0] == '-m' and argv[1] == 'diga.models.diga_bridge':\n"
        "    argv = argv[2:]\n"
        "sys.argv = ['diga_bridge'] + argv\n"
        "from diga.models import diga_bridge\n"
        "def _slow_read(reader, slug, page, kind, **kw):\n"
        "    if int(page) == 1:\n"
        "        time.sleep(1.5)\n"
        "    return [{'id': 'text', 'name': 'text'}], [], {'reader': reader, 'worker_pid': os.getpid()}, None\n"
        "diga_bridge._read_element_inproc = _slow_read\n"
        "diga_bridge.main()\n",
        encoding="utf-8",
    )
    slow_py.chmod(slow_py.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKERS", "1")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "15")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: slow_py)

    oneshot_calls: list[Any] = []
    monkeypatch.setattr(diga_bridge, "_run_ml_json", lambda *a, **kw: oneshot_calls.append((a, kw)))

    worker_pid: int | None = None
    try:
        # Warm up daemon first so worker_pid is known
        _, _, m0, _ = diga_bridge.read_element("diga-vlm:4bit", "demo", 2, "text")
        worker_pid = m0["worker_pid"]

        # Occupy the live daemon with a 1.5s request on a background thread
        bg_out: dict[str, Any] = {}

        def _run_slow() -> None:
            bg_out["res"] = diga_bridge._read_element_subprocess(
                slow_py, "diga-vlm:4bit", "demo", 1, "text", timeout_s=10
            )

        t = threading.Thread(target=_run_slow)
        t.start()
        time.sleep(0.25)

        # Second caller with short timeout MUST fail cleanly with DigaError and NEVER spawn one-shot GPU fallback
        with pytest.raises(lib.DigaError, match="live ML worker busy"):
            diga_bridge._read_element_subprocess(slow_py, "diga-vlm:4bit", "demo", 3, "text", timeout_s=0.3)

        assert oneshot_calls == []
        t.join(timeout=5.0)
        assert "res" in bg_out
    finally:
        _stop_pid(worker_pid)


def test_shared_suite_cache_and_text_timings_and_lazy_restorer(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)
    monkeypatch.delenv("DIGA_VLM_SERVER", raising=False)
    (tmp_path / "weights" / "diga_cell").mkdir(parents=True)
    (tmp_path / "weights" / "diga_cell" / "best.pt").write_bytes(b"cell-v1")
    (tmp_path / "weights" / "diga_restore").mkdir(parents=True)
    (tmp_path / "weights" / "diga_restore" / "best.pt").write_bytes(b"restore-v1")

    counts = {"suite_init": 0, "cell_init": 0, "restorer_init": 0, "restore_calls": 0}

    class _StubCellRecog:
        def __init__(self, checkpoint=None, device=None):
            counts["cell_init"] += 1
            self.checkpoint = checkpoint

    class _StubRestorer:
        def __init__(self, checkpoint=None, device=None):
            counts["restorer_init"] += 1
            self.checkpoint = checkpoint

        def restore_image(self, img, rectify=True):
            counts["restore_calls"] += 1
            return img, {"restored": True}

    class _StubVLM:
        def __init__(self, load_in_4bit):
            self.load_in_4bit = load_in_4bit

        def read_text(self, img, hint=None):
            return {"lines": ["Heading 1"], "line_boxes": [[10.0, 50.0]]}

    class _StubDigaSuite:
        def __init__(
            self,
            *,
            restore_ckpt=None,
            cell_ckpt=None,
            vlm_adapter=None,
            load_vlm_4bit=False,
            enable_restore=True,
            enable_cell=True,
            enable_arbitration=True,
            device=None,
        ):
            counts["suite_init"] += 1
            self.enable_restore = enable_restore
            self.enable_cell = enable_cell
            self.enable_arbitration = enable_arbitration
            self.enable_box_refine = True
            self.max_arbitrate_cells = 24
            self._restore_ckpt = restore_ckpt
            self._device = device
            self.restorer = None
            self.cell_ocr = None
            self.vlm = _StubVLM(load_vlm_4bit)

        def _get_restorer(self):
            if not self.enable_restore:
                return None
            if self.restorer is None:
                self.restorer = _StubRestorer(checkpoint=self._restore_ckpt, device=self._device)
            return self.restorer

    suite_mod = types.ModuleType("diga.models.suite")
    suite_mod.DigaSuite = _StubDigaSuite  # type: ignore[attr-defined]
    cell_mod = types.ModuleType("diga.models.cell_ocr")
    cell_mod.DigaCellRecognizer = _StubCellRecog  # type: ignore[attr-defined]
    restore_mod = types.ModuleType("diga.models.restore")
    restore_mod.DigaRestorer = _StubRestorer  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "diga.models.suite", suite_mod)
    monkeypatch.setitem(sys.modules, "diga.models.cell_ocr", cell_mod)
    monkeypatch.setitem(sys.modules, "diga.models.restore", restore_mod)
    monkeypatch.setattr(diga_bridge, "_CACHED_SUITE", {})
    monkeypatch.setattr(diga_bridge, "_CACHED_CELL_RECOG", None)
    monkeypatch.setattr(diga_bridge, "_CACHED_CELL_CKPT", None)
    monkeypatch.setattr(diga_bridge, "_CACHED_RESTORER", None)
    monkeypatch.setattr(diga_bridge, "_CACHED_RESTORE_CKPT", None)

    # Calling diga-vlm:4bit then diga-suite:4bit shares ONE DigaVLM instance!
    s_vlm = diga_bridge._get_suite("diga-vlm:4bit")
    assert counts["suite_init"] == 1
    assert counts["cell_init"] == 0
    assert s_vlm.enable_restore is False
    assert s_vlm.enable_cell is False
    assert s_vlm.cell_ocr is None
    assert s_vlm._get_restorer() is None

    s_full = diga_bridge._get_suite("diga-suite:4bit")
    assert counts["suite_init"] == 1
    assert counts["cell_init"] == 1
    assert s_full.vlm is s_vlm.vlm
    assert s_full.enable_restore is True
    assert s_full.cell_ocr is not None
    assert s_full.torch_lock is diga_bridge._TORCH_GPU_LOCK
    assert s_vlm.torch_lock is diga_bridge._TORCH_GPU_LOCK

    # Full bf16 suite gets its own VLM key but shares the SAME DigaCellRecognizer & DigaRestorer
    s_bf16 = diga_bridge._get_suite("diga-suite")
    assert counts["suite_init"] == 2
    assert counts["cell_init"] == 1
    assert s_bf16.cell_ocr is s_full.cell_ocr
    assert s_bf16._get_restorer() is s_full._get_restorer()
    assert counts["restorer_init"] == 1

    # Text mode records method["timings"]["total_s"] and uses lazy _get_restorer() only on degraded scans
    monkeypatch.setattr(diga_bridge, "render_page_rgb", lambda *a, **kw: Image.new("RGB", (200, 300), "white"))

    @dataclass
    class _Q:
        illum_std: float
        bg_median: float

    # Clean scan -> skips restorer
    monkeypatch.setattr(diga_bridge, "_assess_scan_quality", lambda img: _Q(illum_std=0.04, bg_median=0.90))
    cols_c, rows_c, method_c, note_c = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "text")
    assert cols_c == [{"id": "text", "name": "text"}]
    assert rows_c[0]["cells"]["text"] == "Heading 1"
    assert note_c is None
    assert method_c["restored"] is False
    assert counts["restore_calls"] == 0
    assert isinstance(method_c["timings"]["total_s"], float) and method_c["timings"]["total_s"] >= 0.0

    # Degraded scan (high illum_std) with suite.restorer reset to lazy None -> invokes _get_restorer()!
    s_full.restorer = None
    monkeypatch.setattr(diga_bridge, "_assess_scan_quality", lambda img: _Q(illum_std=0.22, bg_median=0.75))
    _, _, method_d, _ = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "text")
    assert method_d["restored"] is True
    assert counts["restore_calls"] == 1
    assert isinstance(method_d["timings"]["total_s"], float) and method_d["timings"]["total_s"] >= 0.0

    # Degraded scan (dark bg_median <= 0.45) -> also invokes _get_restorer()
    monkeypatch.setattr(diga_bridge, "_assess_scan_quality", lambda img: _Q(illum_std=0.05, bg_median=0.40))
    _, _, method_dark, _ = diga_bridge._read_element_inproc("diga-suite:4bit", "demo", 1, "text")
    assert method_dark["restored"] is True
    assert counts["restore_calls"] == 2


def test_cell_check_ckpt_mtime_invalidation_stale_pin_and_blank_grid_skip(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_BY", "tester")
    wdir = tmp_path / "weights"
    ckpt = wdir / "diga_cell" / "best.pt"
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b"weights-v1")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(wdir))

    pdf_path = tmp_path / "blank-book.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=500, height=700)
    pg.insert_text((60, 100), "France  1234")
    doc.save(str(pdf_path))
    doc.close()

    assert cli.main(["add", str(pdf_path), "--slug", "blank-book", "--from", "test"]) == 0
    ref = lib.Ref("blank-book", 1, "t1")
    el = Element(ref)
    cols = [{"id": "label", "name": "Country"}, {"id": "c01", "name": "1850"}, {"id": "c02", "name": "1851"}]
    rows = [
        {
            "id": "r001",
            "cells": {"label": "France", "c01": "1234", "c02": ""},
            "cell_boxes": {"label": [100.0, 100.0, 220.0, 120.0], "c01": [300.0, 100.0, 360.0, 120.0]},
        },
        {
            "id": "r002",
            "cells": {"label": "Spain", "c01": "-", "c02": ""},
            "cell_boxes": {"label": [100.0, 140.0, 220.0, 160.0], "c01": [300.0, 140.0, 360.0, 160.0]},
        },
    ]
    ev = el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit", "family": "diga-multi-family"}, "tester")
    el.adopt(ev["id"], "adopt test", "tester")

    monkeypatch.setattr(diga_bridge, "render_page_rgb", lambda *a, **kw: Image.new("RGB", (1000, 1000), "white"))

    st_now = el.state()
    pin_path = el.dir / "pin.json"
    pin_path.write_text(
        json.dumps(
            {
                "version": st_now["version"],
                "fp": pin.fingerprint(st_now),
                "cells": [
                    {"row": "r001", "col": "label", "status": "text", "how": "token", "box": [100.0, 100.0, 220.0, 120.0]},
                    {"row": "r001", "col": "c01", "status": "traced", "how": "token", "box": [310.0, 100.0, 370.0, 120.0]},
                    {"row": "r001", "col": "c02", "status": "blank", "how": "grid", "box": [420.0, 100.0, 480.0, 120.0]},
                    {"row": "r002", "col": "label", "status": "text", "how": "token", "box": [100.0, 140.0, 220.0, 160.0]},
                    {"row": "r002", "col": "c01", "status": "dash", "how": "grid", "box": [310.0, 140.0, 370.0, 160.0]},
                    {"row": "r002", "col": "c02", "status": "no_token", "how": "grid", "box": [420.0, 140.0, 480.0, 160.0]},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Mock returns "9999" for everything — if blank slots were NOT skipped they would produce false flags!
    recog = _MockRecognizer(texts=["1234", "France", "-", "Spain"])
    res1 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 1
    assert res1["n_checked"] == 4
    assert "r001/c02" not in res1["cells"]  # status == "blank" skipped
    assert "r002/c02" not in res1["cells"]  # empty cur_val with how == "grid" skipped
    assert "r002/c01" in res1["cells"]      # non-empty dash grid slot kept
    assert res1["cells"]["r001/c01"]["box"] == [310.0, 100.0, 370.0, 120.0]

    # Repeat call hits cache
    res2 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert res2 == res1
    assert recog.calls == 1

    # Retraining diga_cell/best.pt (mtime bump) invalidates cache automatically!
    st_ckpt = ckpt.stat()
    os.utime(ckpt, ns=(st_ckpt.st_atime_ns, st_ckpt.st_mtime_ns + 2_000_000_000))
    res3 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 2
    assert res3["n_checked"] == 4

    # Stale pin.json (mismatched version/fp) is ignored -> falls back cleanly to reading_cell_boxes!
    pin_path.write_text(
        json.dumps(
            {
                "version": 999,
                "fp": "deadbeef0000",
                "cells": [
                    {"row": "r001", "col": "c01", "status": "traced", "how": "token", "box": [900.0, 900.0, 950.0, 950.0]},
                ],
            }
        ),
        encoding="utf-8",
    )
    res4 = cell_check.verify_element_cells(ref.slug, 1, "t1", recognizer=recog, dpi=300, min_flag_conf=0.78)
    assert recog.calls == 3
    assert res4["cells"]["r001/c01"]["box"] == [300.0, 100.0, 360.0, 120.0]  # reading_cell_boxes, NOT stale [900..]
    assert "r001/label" in res4["cells"]


def test_worker_socket_path_changes_with_server_liveness(monkeypatch, tmp_path):
    monkeypatch.delenv("DIGA_ML_WORKER_SOCK", raising=False)
    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    ml_py = tmp_path / "venv" / "bin" / "python"
    ml_py.parent.mkdir(parents=True)
    ml_py.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: False)
    sock_down = diga_bridge._worker_socket_path(ml_py)
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    sock_up = diga_bridge._worker_socket_path(ml_py)
    assert sock_down != sock_up


def test_daemon_concurrent_workers_home_isolation_fast_ping_and_overlap(monkeypatch, tmp_path):
    sock_path = tmp_path / "conc.sock"
    conc_py = tmp_path / "conc_worker.py"
    conc_py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, threading, time\n"
        "argv = list(sys.argv[1:])\n"
        "if len(argv) >= 2 and argv[0] == '-m' and argv[1] == 'diga.models.diga_bridge':\n"
        "    argv = argv[2:]\n"
        "sys.argv = ['diga_bridge'] + argv\n"
        "from diga import lib\n"
        "from diga.models import diga_bridge\n"
        "def _conc_read(reader, slug, page, kind, **kw):\n"
        "    t0 = time.monotonic()\n"
        "    h0 = str(lib.home())\n"
        "    time.sleep(0.45)\n"
        "    h1 = str(lib.home())\n"
        "    t1 = time.monotonic()\n"
        "    return (\n"
        "        [{'id': 'text', 'name': 'text'}],\n"
        "        [{'id': 'r001', 'cells': {'text': f'p{page}'}}],\n"
        "        {\n"
        "            'reader': reader,\n"
        "            'worker_pid': os.getpid(),\n"
        "            'tid': threading.get_ident(),\n"
        "            'home_before': h0,\n"
        "            'home_after': h1,\n"
        "            't0': t0,\n"
        "            't1': t1,\n"
        "        },\n"
        "        None,\n"
        "    )\n"
        "diga_bridge._read_element_inproc = _conc_read\n"
        "diga_bridge.main()\n",
        encoding="utf-8",
    )
    conc_py.chmod(conc_py.stat().st_mode | stat.S_IXUSR)

    lib_a = str(tmp_path / "lib_a")
    lib_b = str(tmp_path / "lib_b")
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib_default"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKERS", "4")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "15")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: conc_py)

    worker_pid: int | None = None
    try:
        # Spawn daemon cleanly via a quick ping-able warmup
        diga_bridge._spawn_ml_daemon(conc_py, sock_path, start_timeout_s=10.0)
        pong0 = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)
        assert pong0["ok"] is True
        worker_pid = pong0["pid"]

        results: dict[str, Any] = {}
        errors: list[BaseException] = []

        def _worker_call(key: str, home_path: str, page: int) -> None:
            try:
                resp = diga_bridge._send_daemon_request(
                    sock_path,
                    {
                        "op": "read",
                        "diga_home": home_path,
                        "reader": "diga-suite:4bit",
                        "slug": "demo",
                        "page": page,
                        "kind": "table",
                    },
                    timeout_s=10.0,
                )
                results[key] = resp
            except BaseException as exc:
                errors.append(exc)

        t_wall0 = time.monotonic()
        ta = threading.Thread(target=_worker_call, args=("a", lib_a, 1))
        tb = threading.Thread(target=_worker_call, args=("b", lib_b, 2))
        ta.start()
        tb.start()

        # While both table requests are sleeping in worker threads, ping MUST return immediately
        time.sleep(0.10)
        t_ping0 = time.monotonic()
        pong_busy = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)
        ping_dt = time.monotonic() - t_ping0
        assert pong_busy == {"ok": True, "pid": worker_pid}
        assert ping_dt < 0.20, f"ping waited on busy workers ({ping_dt:.3f}s)"

        ta.join(timeout=5.0)
        tb.join(timeout=5.0)
        wall_dt = time.monotonic() - t_wall0

        assert errors == []
        assert results["a"]["ok"] is True and results["b"]["ok"] is True
        ma = results["a"]["result"]["method"]
        mb = results["b"]["result"]["method"]

        # Strict per-thread diga_home isolation across concurrent threads
        assert ma["home_before"] == lib_a and ma["home_after"] == lib_a
        assert mb["home_before"] == lib_b and mb["home_after"] == lib_b
        assert ma["tid"] != mb["tid"]
        assert ma["worker_pid"] == worker_pid and mb["worker_pid"] == worker_pid

        # True wall-time overlap (2 x 0.45s = 0.90s sequential; concurrent finishes well under 0.85s)
        assert max(ma["t0"], mb["t0"]) < min(ma["t1"], mb["t1"])
        assert wall_dt < 0.85, f"expected concurrent overlap, took {wall_dt:.3f}s"
    finally:
        _stop_pid(worker_pid)


def test_daemon_idle_timeout_does_not_exit_during_inflight_request(monkeypatch, tmp_path):
    sock_path = tmp_path / "inflight.sock"
    slow_py = tmp_path / "inflight_worker.py"
    slow_py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "argv = list(sys.argv[1:])\n"
        "if len(argv) >= 2 and argv[0] == '-m' and argv[1] == 'diga.models.diga_bridge':\n"
        "    argv = argv[2:]\n"
        "sys.argv = ['diga_bridge'] + argv\n"
        "from diga.models import diga_bridge\n"
        "def _slow_read(reader, slug, page, kind, **kw):\n"
        "    time.sleep(0.55)\n"
        "    return [{'id': 'text', 'name': 'text'}], [], {'reader': reader, 'worker_pid': os.getpid()}, None\n"
        "diga_bridge._read_element_inproc = _slow_read\n"
        "diga_bridge.main()\n",
        encoding="utf-8",
    )
    slow_py.chmod(slow_py.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKERS", "2")
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "0.25")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: slow_py)

    # Request takes 0.55s (> 0.25s idle timeout): daemon must stay alive until request finishes, then exit cleanly
    _, _, method, _ = diga_bridge.read_element("diga-vlm:4bit", "demo", 1, "text")
    worker_pid = method["worker_pid"]
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not diga_bridge._pid_is_alive(worker_pid) and not sock_path.exists():
            break
        time.sleep(0.05)
    assert not diga_bridge._pid_is_alive(worker_pid)
    assert not sock_path.exists()


def test_vlm_server_client_cache_prompt_and_http_semaphore(monkeypatch):
    pytest.importorskip("torch")
    from diga.models import vlm_reader

    seen_payloads: list[dict[str, Any]] = []
    active = {"cur": 0, "peak": 0}
    lock = threading.Lock()

    class _FakeResp:
        def __init__(self, body: bytes):
            self._lines = [body]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            return iter(self._lines)

        def read(self) -> bytes:
            return self._lines[0]

    def _fake_urlopen(req, timeout=30):
        if isinstance(req, str) and req.endswith("/props"):
            return _FakeResp(
                json.dumps({"modalities": {"vision": True}, "media_marker": "<IMG>", "total_slots": 2}).encode("utf-8")
            )
        payload = json.loads(req.data.decode("utf-8"))
        with lock:
            seen_payloads.append(payload)
            active["cur"] += 1
            active["peak"] = max(active["peak"], active["cur"])
        try:
            time.sleep(0.15)
            return _FakeResp(b'data: {"content": "42", "stop": true}\n')
        finally:
            with lock:
                active["cur"] -= 1

    monkeypatch.setattr(vlm_reader.urllib.request, "urlopen", _fake_urlopen)
    client = vlm_reader._LlamaServerClient.connect("http://127.0.0.1:18795")
    assert client is not None
    assert client.total_slots == 2

    img = Image.new("RGB", (100, 100), "white")
    outs: list[str] = []

    def _call(cp: bool) -> None:
        outs.append(client.generate(img, "read", cache_prompt=cp))

    threads = [threading.Thread(target=_call, args=(i == 0,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert len(outs) == 4 and all(o == "42" for o in outs)
    assert active["peak"] == 2
    assert any(p["cache_prompt"] is False for p in seen_payloads)
    assert any(p["cache_prompt"] is True for p in seen_payloads)

    # arbitrate_cell MUST pass cache_prompt=False
    vlm = object.__new__(vlm_reader.DigaVLM)
    vlm.server_client = client
    vlm.max_pixels = 2_200_000
    seen_payloads.clear()
    assert vlm.arbitrate_cell(img) == "42"
    assert seen_payloads[-1]["cache_prompt"] is False


def test_read_element_caller_gpu_lock_split_on_live_vlm_server(monkeypatch, tmp_path):
    ml_py = tmp_path / "ml_py"
    ml_py.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: ml_py)

    lock_entries: list[str] = []
    daemon_calls: list[dict[str, Any]] = []

    from contextlib import contextmanager

    @contextmanager
    def _fake_gpu_lock(what: str = ""):
        lock_entries.append(what)
        yield

    def _fake_call_daemon(py, payload, *, label, timeout_s=900.0, server_live=None, skip_daemon_gpu_lock=True):
        daemon_calls.append(
            {
                "payload": dict(payload),
                "server_live": server_live,
                "skip_daemon_gpu_lock": skip_daemon_gpu_lock,
            }
        )
        return {"cols": [{"id": "text", "name": "text"}], "rows": [], "method": {}, "note": None}

    monkeypatch.setattr(diga_bridge, "_gpu_lock", _fake_gpu_lock)
    monkeypatch.setattr(diga_bridge, "_call_ml_daemon", _fake_call_daemon)

    # Server live -> caller skips _gpu_lock and delegates fine-grained torch locking to daemon
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    diga_bridge.read_element("diga-suite:4bit", "demo", 1, "table")
    assert lock_entries == []
    assert daemon_calls[-1]["server_live"] is True
    assert daemon_calls[-1]["skip_daemon_gpu_lock"] is False
    assert daemon_calls[-1]["payload"]["acquire_gpu_lock"] is True

    # Server down -> caller holds _gpu_lock and daemon skips re-locking
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: False)
    diga_bridge.read_element("diga-suite:4bit", "demo", 2, "table")
    assert len(lock_entries) == 1
    assert daemon_calls[-1]["server_live"] is False
    assert daemon_calls[-1]["skip_daemon_gpu_lock"] is True
    assert daemon_calls[-1]["payload"]["acquire_gpu_lock"] is False

    # Server live but DIGA_VLM_BACKEND=pytorch -> caller holds _gpu_lock
    monkeypatch.setattr(diga_bridge, "_vlm_server_live", lambda *a, **kw: True)
    monkeypatch.setenv("DIGA_VLM_BACKEND", "pytorch")
    diga_bridge.read_element("diga-suite:4bit", "demo", 3, "table")
    assert len(lock_entries) == 2
    assert daemon_calls[-1]["server_live"] is False
    assert daemon_calls[-1]["skip_daemon_gpu_lock"] is True
    assert daemon_calls[-1]["payload"]["acquire_gpu_lock"] is False


def test_daemon_table_semaphore_reserves_fast_lane(monkeypatch, tmp_path):
    sock_path = tmp_path / "lane.sock"
    lane_py = tmp_path / "lane_worker.py"
    lane_py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "argv = list(sys.argv[1:])\n"
        "if len(argv) >= 2 and argv[0] == '-m' and argv[1] == 'diga.models.diga_bridge':\n"
        "    argv = argv[2:]\n"
        "sys.argv = ['diga_bridge'] + argv\n"
        "from diga.models import diga_bridge\n"
        "def _lane_read(reader, slug, page, kind, **kw):\n"
        "    t0 = time.monotonic()\n"
        "    time.sleep(0.45 if kind == 'table' else 0.15)\n"
        "    t1 = time.monotonic()\n"
        "    return [{'id': 'text', 'name': 'text'}], [], {'worker_pid': os.getpid(), 'kind': kind, 't0': t0, 't1': t1}, None\n"
        "diga_bridge._read_element_inproc = _lane_read\n"
        "diga_bridge.main()\n",
        encoding="utf-8",
    )
    lane_py.chmod(lane_py.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "lib"))
    monkeypatch.setenv("DIGA_SKIP_GPU_LOCK", "1")
    monkeypatch.setenv("DIGA_FORCE_ML_SUBPROCESS", "1")
    monkeypatch.setenv("DIGA_ML_DAEMON", "1")
    monkeypatch.setenv("DIGA_ML_WORKERS", "2")  # table_cap = max(1, 2-1) = 1; fast lane = 1
    monkeypatch.setenv("DIGA_ML_WORKER_SOCK", str(sock_path))
    monkeypatch.setenv("DIGA_ML_IDLE_TIMEOUT", "15")
    monkeypatch.setattr(diga_bridge, "resolve_ml_python", lambda: lane_py)

    worker_pid: int | None = None
    try:
        diga_bridge._spawn_ml_daemon(lane_py, sock_path, start_timeout_s=10.0)
        worker_pid = diga_bridge._send_daemon_request(sock_path, {"op": "ping"}, timeout_s=2.0)["pid"]

        out: dict[str, Any] = {}
        errs: list[BaseException] = []

        def _req(key: str, reader: str, page: int, kind: str) -> None:
            try:
                out[key] = diga_bridge._send_daemon_request(
                    sock_path,
                    {
                        "op": "read",
                        "diga_home": str(tmp_path / "lib"),
                        "reader": reader,
                        "slug": "demo",
                        "page": page,
                        "kind": kind,
                    },
                    timeout_s=10.0,
                )
            except BaseException as exc:
                errs.append(exc)

        t1 = threading.Thread(target=_req, args=("tbl1", "diga-suite:4bit", 1, "table"))
        t2 = threading.Thread(target=_req, args=("tbl2", "diga-suite:4bit", 2, "table"))
        tf = threading.Thread(target=_req, args=("fast", "diga-vlm:4bit", 3, "text"))
        t1.start()
        t2.start()
        time.sleep(0.08)
        tf.start()
        for th in (t1, t2, tf):
            th.join(timeout=5.0)

        assert errs == []
        m1 = out["tbl1"]["result"]["method"]
        m2 = out["tbl2"]["result"]["method"]
        mf = out["fast"]["result"]["method"]

        # With W=2, table_cap=1 serializes the two heavy tables
        first_t, second_t = sorted([m1, m2], key=lambda m: m["t0"])
        assert second_t["t0"] >= first_t["t1"] - 0.03
        # Fast text job runs concurrently in the reserved fast slot while first heavy table is active
        assert mf["t0"] < first_t["t1"] and mf["t1"] < second_t["t1"]
    finally:
        _stop_pid(worker_pid)


def test_get_suite_passes_torch_lock_and_preserves_extra_attrs_on_vlm_view(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "weights"))
    monkeypatch.delenv("DIGA_VLM_BACKEND", raising=False)
    monkeypatch.delenv("DIGA_VLM_SERVER", raising=False)

    received: dict[str, Any] = {}

    class _LockAwareSuite:
        def __init__(
            self,
            *,
            restore_ckpt=None,
            cell_ckpt=None,
            vlm_adapter=None,
            load_vlm_4bit=False,
            enable_restore=True,
            enable_cell=True,
            enable_arbitration=True,
            torch_lock=None,
        ):
            received["torch_lock"] = torch_lock
            self.enable_restore = enable_restore
            self.enable_cell = enable_cell
            self.enable_arbitration = enable_arbitration
            self._restore_ckpt = restore_ckpt
            self._device = None
            self.restorer = None
            self.cell_ocr = None
            self.vlm = object()
            self._torch_lock = torch_lock
            self.custom_attr = "kept-on-view"

    suite_mod = types.ModuleType("diga.models.suite")
    suite_mod.DigaSuite = _LockAwareSuite  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "diga.models.suite", suite_mod)
    monkeypatch.setattr(diga_bridge, "_CACHED_SUITE", {})

    view = diga_bridge._get_suite("diga-vlm:4bit")
    assert received["torch_lock"] is diga_bridge._TORCH_GPU_LOCK
    assert view.torch_lock is diga_bridge._TORCH_GPU_LOCK
    assert view._torch_lock is diga_bridge._TORCH_GPU_LOCK
    assert view.custom_attr == "kept-on-view"
    assert view.enable_restore is False
    assert view.enable_cell is False
    assert view.enable_arbitration is False
