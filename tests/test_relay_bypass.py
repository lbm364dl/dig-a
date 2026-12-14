"""Nothing on this machine reaches the CSIC gateway but through the relay: readers go to it whatever a provider's url says,
runs start without the gateway's key, and no module but the relay opens a connection to it."""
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


def test_readers_reach_the_gateway_only_through_the_relay(relayed, monkeypatch, tmp_path):
    fake, srv, port = relayed
    monkeypatch.setenv("DIGA_VLM_URL", "https://llm.iiia.es/v1/messages")
    monkeypatch.setenv("CSIC_API_KEY", "real-looking-key")
    (tmp_path / "library" / "readers.toml").write_text('[vlm.direct]\napi = "anthropic"\nurl = "https://llm.iiia.es/v1/messages"\n'
                                                       'model = "Qwen/Qwen3.8-27B"\nkey_env = "CSIC_API_KEY"\n', encoding="utf-8")
    seen = []
    real = socket.socket.connect

    def connect(self, addr):
        seen.append(addr)
        return real(self, addr)
    monkeypatch.setattr(socket.socket, "connect", connect)
    readers._ask(b"img", "p", 100)
    with readers.use("direct"):
        readers._ask(b"img", "p", 100)
    assert (("127.0.0.1", port) in seen) and all(a[0] == "127.0.0.1" for a in seen), seen
    assert all("real-looking-key" not in json.dumps(a["headers"]) for a in fake.sent())
    assert all(a["headers"].get("x-api-key") == "k" for a in fake.sent())


def test_a_relay_that_is_down_is_said_at_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    (tmp_path / "library").mkdir()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    monkeypatch.setenv("DIGA_RELAY_URL", f"http://127.0.0.1:{free}")
    t0 = time.time()
    with pytest.raises(readers.ServiceFailing, match="relay is not running"):
        readers._ask(b"img", "p", 100)
    assert time.time() - t0 < 5


def test_the_relay_url_is_this_computer_only(monkeypatch):
    monkeypatch.setenv("DIGA_RELAY_URL", "https://llm.iiia.es")
    with pytest.raises(lib.DigaError, match="loopback"):
        relay.url()


def test_no_code_under_src_diga_talks_to_the_gateway_but_the_relay():
    src = ROOT / "src" / "diga"
    host = next(iter(relay.gateway_hosts()))
    for f in src.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        rel = f.relative_to(src).as_posix()
        if host in text:
            assert f.name == "readers.py" and text.count(host) == 1 and f'"upstream": "https://{host}"' in text, f
        if re.search(r"\[[\"']upstream[\"']\]|\.get\([\"']upstream[\"']\)", text):
            assert f.name == "relay.py", f
        if re.search(r"HTTPS?Connection\(|create_connection\(|\bsocket\.socket\(", text):
            if rel == "models/diga_bridge.py":
                assert not re.search(r"HTTPS?Connection\(|create_connection\(", text), f
                sock_calls = re.findall(r"\bsocket\.socket\([^)]*\)", text)
                assert sock_calls and all("AF_UNIX" in c for c in sock_calls), f
            else:
                assert f.name == "relay.py", f
        if "urlopen(" in text:
            if rel in ("models/diga_bridge.py", "models/vlm_reader.py"):
                assert 'DEFAULT_VLM_SERVER_URL = "http://127.0.0.1:' in text, f
                assert not re.search(r"https?://(?!127\.0\.0\.1\b|localhost\b)", text), f
            else:
                assert f.name in ("readers.py", "online.py", "live.py", "relay.py"), f


def test_runs_start_without_the_gateways_key(tmp_path, monkeypatch):
    for k in ("CSIC_API_KEY", "CSIC_LLM_API_KEY", "DIGA_VLM_KEY", "DIGA_VLM_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(k, "secret-" + k)
    env = runner.child_env(_run(tmp_path))
    assert not [k for k, v in env.items() if v.startswith("secret-")]
    assert "CSIC_API_KEY" in relay.key_names() and "DIGA_VLM_KEY" in relay.key_names()


def test_an_agent_endpoint_at_the_gateway_itself_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_AGENT_ENDPOINT", "https://llm.iiia.es")
    with pytest.raises(lib.DigaError, match="only through the relay"):
        runner.child_env(_run(tmp_path))


def test_the_key_file_is_stored_for_its_owner_only(tmp_path):
    p = relay.store_key("abc\n", str(tmp_path / "keys" / "csic"))
    assert oct(p.stat().st_mode & 0o777) == "0o600" and relay.read_key(str(p)) == "abc"
    p.chmod(0o644)
    with pytest.raises(lib.DigaError, match="chmod 600"):
        relay.read_key(str(p))


@pytest.mark.relay_check
def test_bulk_commands_refuse_to_start_while_the_relay_is_down(tmp_path, monkeypatch):
    from diga import cli
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    (tmp_path / "library").mkdir()
    monkeypatch.setattr(lib, "source", lambda slug: {"slug": slug})
    started = []
    monkeypatch.setattr(runner, "run_unit", lambda *a, **k: started.append(a), raising=False)
    with pytest.raises(lib.DigaError, match="harness run bk refused before it starts anything: the gateway relay is not running"):
        cli._harness_run(cli._parse(["harness", "run", "bk", "u1"]), "bk")
    assert not started
    with pytest.raises(lib.DigaError, match="relay install"):
        relay.need_up("dig-a stream bk")
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: {"pid": 1})
    relay.need_up("dig-a stream bk")
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: None)
    monkeypatch.setenv("DIGA_VLM_PROVIDER", "gemini")
    relay.need_up("dig-a stream bk")


def test_install_writes_the_unit_enables_and_starts_it_and_again_changes_nothing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(relay, "read_key", lambda path: "k")
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: {"pid": 7, "limits": {"per_minute": 50, "parallel": 12, "tokens_per_minute": 6000000}})

    class Done:
        returncode = 0
    said = []
    path = relay.install(said.append, run=lambda argv: calls.append(argv) or Done())
    text = path.read_text()
    assert path == tmp_path / "systemd-user" / relay.UNIT_NAME
    assert "Restart=always" in text and " relay serve" in text and "CSIC_API_KEY" in text.split("UnsetEnvironment=")[1].splitlines()[0]
    assert calls[-2:] == [["systemctl", "--user", "enable", relay.UNIT_NAME], ["systemctl", "--user", "restart", relay.UNIT_NAME]]
    assert said[0].startswith("wrote") and "relay up" in said[-1]
    calls.clear()
    relay.install(said.append, run=lambda argv: calls.append(argv) or Done())
    assert path.read_text() == text and calls[-1] == ["systemctl", "--user", "start", relay.UNIT_NAME] and said[-2].startswith("kept")

