"""Agents on the gateway, prepared and off by default: a kind of run turned on goes through the relay with its own cap and
--autocompact."""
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


def test_a_run_on_the_gateway_goes_through_the_relay_with_its_cap(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGA_AGENT_ENDPOINT", raising=False)
    monkeypatch.setenv("DIGA_RELAY_URL", "http://127.0.0.1:18799")
    cfg = runner.config()
    assert runner.settings_for("refresh", cfg)["gateway"] is None
    monkeypatch.setenv("DIGA_AGENT_GATEWAY", "refresh")
    s = runner.settings_for("refresh", cfg)
    assert s["model"] == "default/llm" and s["gateway"]["autocompact"] == 200000 and runner.settings_for("unit", cfg)["gateway"] is None
    run = _run(tmp_path, model=s["model"], gateway=s["gateway"])
    env = runner.child_env(run)
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:18799" and env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "default/llm"
    assert f"{relay.RUN_HEADER}: {run['id']}" in env["ANTHROPIC_CUSTOM_HEADERS"]
    assert relay.parse_cap(env["ANTHROPIC_CUSTOM_HEADERS"].split(relay.CAP_HEADER + ":")[1]) == {"requests_per_minute": 30,
                                                                                                "tokens_per_minute": 4_000_000}
    monkeypatch.setattr(runner, "_only_known_options", lambda exe, cmd: cmd)
    monkeypatch.setattr(runner, "writable", lambda run: [str(tmp_path)])
    cmd = runner.command(run, cfg)
    assert cmd[cmd.index("--autocompact") + 1] == "200000"
