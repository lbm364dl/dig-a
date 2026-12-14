"""A reading through the relay names the model that answered (the gateway's x-litellm-model-name); one from before says the
model was not recorded."""
import http.client
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

import pytest

from diga import lib, readers, relay, runner
from fake_gateway import MODEL, Fake, _run, limits, log_lines, make, many, most_of_run, post, relayed, sent_runs  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def test_a_reading_names_the_model_that_answered(relayed, monkeypatch):
    fake, srv, port = relayed
    monkeypatch.setenv("DIGA_RUN", "20261128T000000-u2-beef")
    got, meta = readers._ask(b"img", "p", 100)
    assert got == {"lines": ["a"]}
    assert meta["answered_by"] == MODEL and meta["model"] == MODEL and meta["requested_model"] == "default/llm"
    assert meta["family"] == "qwen" and meta["provider"] == "csic"
    assert sent_runs(srv) == ["20261128T000000-u2-beef"]
    assert readers.model_of(meta) == MODEL
    assert readers.model_of({"reader": "vlm", "model": "default/llm", "provider": "csic"}) == "model not recorded (default/llm asked)"
    assert readers.model_of({"reader": "vlm", "model": "Qwen/Qwen3.8-27B"}).startswith("model not recorded")
    assert readers.model_of({"reader": "vlm", "model": "gemini-3.8-flash", "provider": "gemini"}) == "gemini-3.8-flash"


def test_cost_counts_readings_by_the_model_that_answered(tmp_path, monkeypatch):
    from diga import cost
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    d = tmp_path / "library" / "sources" / "bk" / "pages" / "p0001" / "t1" / "readings"
    d.mkdir(parents=True)
    for i, m in enumerate([{"reader": "vlm", "model": MODEL, "answered_by": MODEL, "provider": "csic"},
                           {"reader": "vlm", "model": "default/llm", "provider": "csic"}]):
        (d / f"r{i}.json").write_text(json.dumps({"method": {**m, "usage": {"input_tokens": 1}}, "made": "2026-11-28T00:00:00+00:00",
                                                  "by": "x", "pdf_pages": [1]}), encoding="utf-8")
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(cost, "cache_dir", lambda: tmp_path / "cache")
    got = sorted(r["model"] for r in cost.vlm_readings())
    assert got == [MODEL, "model not recorded (default/llm asked)"]
    assert cost._models({"models": {MODEL: 2}}) == f" by {MODEL} x2"
