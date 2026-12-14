"""The gateway relay (src/diga/relay.py) against a fake gateway (tests/fake_gateway.py): the limits hold under many callers at once,
runs share them fairly, a 429 stops forwarding with no storm after it, streams pass as they come, a caller that waits too long
gets a refusal that says why, and every request is logged with the model that answered. Windows are a second or two long."""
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


def test_requests_a_minute_hold_under_many_callers(make):
    fake, srv, port = make({"per_window": 6}, per_minute=5)
    got = many(30, lambda i: post(port, headers={relay.RUN_HEADER: f"run{i % 3}"}))
    assert all(s == 200 for s, _, _ in got)
    assert fake.too_many == 0 and fake.bad_key == 0
    assert fake.most_in_window() <= 5


def test_requests_in_flight_hold(make):
    fake, srv, port = make({"delay": 0.2}, parallel=3)
    got = many(20, lambda i: post(port))
    assert all(s == 200 for s, _, _ in got)
    assert fake.peak <= 3


def test_tokens_a_minute_hold_and_are_corrected_from_the_answer(make):
    fake, srv, port = make({"tokens_per_window": 40_000}, tokens_per_minute=30_000)
    big = {"model": "m", "max_tokens": 10, "messages": [{"role": "user", "content": "x" * 24_000}]}
    got = many(12, lambda i: post(port, big))
    assert all(s == 200 for s, _, _ in got)
    assert fake.too_many == 0
    assert fake.most_in_window(key=lambda a: a["tokens"]) <= 30_000
    sent = [r for r in log_lines(srv) if r.get("t_sent")]
    assert sent and all(r["tokens"] == r["usage"]["input_tokens"] + r["usage"]["output_tokens"] for r in sent)
    assert all(r["est"] > r["tokens"] for r in sent)


def test_two_runs_share_the_minute_fairly(make):
    fake, srv, port = make(per_minute=4)
    a = threading.Thread(target=lambda: many(16, lambda i: post(port, headers={relay.RUN_HEADER: "big"})))
    a.start()
    time.sleep(0.3)
    many(4, lambda i: post(port, headers={relay.RUN_HEADER: "small"}))
    a.join(120)
    order = sent_runs(srv)
    small = [i for i, r in enumerate(order) if r == "small"]
    assert len(small) == 4 and max(small) < 12, order


def test_a_run_cap_holds_that_run_only(make):
    fake, srv, port = make(per_minute=40)
    capped = threading.Thread(target=lambda: many(8, lambda i: post(port, headers={relay.RUN_HEADER: "unit",
                                                                                   relay.CAP_HEADER: "requests_per_minute=2"})))
    capped.start()
    many(8, lambda i: post(port, headers={relay.RUN_HEADER: "other"}))
    capped.join(120)
    assert most_of_run(srv, "unit") <= 2
    other = [r for r in log_lines(srv) if r["run"] == "other"]
    unit = [r["t_sent"] for r in log_lines(srv) if r["run"] == "unit" and r.get("t_sent")]
    assert len(other) == 8 and all(r["outcome"] == "ok" and r["wait_s"] < 2 for r in other), other
    assert max(r["t_sent"] for r in other) < max(unit) - 1.0


def test_a_429_stops_forwarding_for_its_time_and_the_caller_still_gets_its_answer(make):
    fake, srv, port = make({"delay": 0.0}, pause_s=5)
    fake.answer_429, fake.retry_after = 1, "1"
    s, h, b = post(port)
    assert s == 200 and json.loads(b)["content"][0]["text"] == "ok"
    t = [a["t"] for a in fake.sent()]
    assert len(t) == 2 and t[1] - t[0] >= 0.95
    lines = log_lines(srv)
    assert any("gateway 429" in str(r.get("outcome")) for r in lines) and lines[-1]["outcome"] == "ok"


def test_no_retry_storm_while_the_gateway_says_429(make):
    fake, srv, port = make(pause_s=1)
    fake.answer_429, fake.retry_after = 10 ** 6, "1"

    def stubborn(i):
        out = []
        for _ in range(4):
            s, _h, _b = post(port, headers={relay.WAIT_HEADER: "2"})
            out.append(s)
        return out
    t0 = time.time()
    got = many(8, stubborn)
    assert all(s == 429 for g in got for s in g)
    took = time.time() - t0
    ts = sorted(a["t"] for a in fake.sent())
    later = [t for t in ts if t - ts[0] > 0.2]
    assert len(ts) - len(later) <= 8 and all(t - ts[0] >= 0.95 for t in later)
    assert len(later) <= took / 0.95, (len(later), took)
    assert all(b - a >= 0.95 for a, b in zip(later, later[1:]))


def test_answers_of_one_burst_do_not_lengthen_the_pause():
    g = relay.Gate(limits(pause_s=1))
    ts = [relay.Ticket("r", 1, time.time() + 5) for _ in range(5)]
    for t in ts:
        g.wait(t)
    for t in ts:
        g.finish(t, status=429, pause=1.0)
    assert g.paused_until - time.time() <= 1.05 and g.strikes == 1


def test_after_a_pause_one_request_goes_first(make):
    fake, srv, port = make({"delay": 0.3}, pause_s=1)
    fake.answer_429, fake.retry_after = 1, "1"
    first = threading.Thread(target=lambda: post(port))
    first.start()
    time.sleep(0.15)
    many(5, lambda i: post(port))
    first.join(30)
    ts = sorted(a["t"] for a in fake.sent())
    assert len(ts) == 7 and ts[1] - ts[0] >= 0.95 and ts[2] - ts[1] >= 0.29


def test_a_stream_passes_as_it_comes(make):
    fake, srv, port = make({"stream_gap": 0.2, "script": lambda j: {"type": "text", "text": "one two three four"}})
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("POST", "/v1/messages?beta=true", body=json.dumps({"model": "m", "max_tokens": 5, "stream": True,
                                                                  "messages": [{"role": "user", "content": "hi"}]}),
              headers={"content-type": "application/json"})
    r = c.getresponse()
    t0, first, chunks = time.time(), None, []
    while True:
        ch = r.read1(65536)
        if not ch:
            break
        first = first or time.time()
        chunks.append(ch)
    total = time.time() - t0
    text = b"".join(chunks).decode()
    assert r.status == 200 and r.getheader("x-litellm-model-name") == MODEL
    assert first - t0 < total - 0.6
    assert text.count("event: content_block_delta") == 4 and "message_stop" in text
    rec = log_lines(srv)[-1]
    assert rec["stream"] is True and rec["model"] == MODEL and rec["usage"]["output_tokens"] == 5 and rec["tokens_estimated"] is False


def test_a_caller_past_its_deadline_is_refused_with_the_queue_state(make):
    fake, srv, port = make({"delay": 2.0}, parallel=1)
    th = threading.Thread(target=lambda: post(port, headers={relay.RUN_HEADER: "first"}))
    th.start()
    time.sleep(0.3)
    s, h, b = post(port, headers={relay.RUN_HEADER: "second", relay.WAIT_HEADER: "1"})
    th.join(30)
    msg = json.loads(b)["error"]["message"]
    assert s == 429 and h.get("retry-after")
    assert "deadline" in msg and "1 of 1 in flight" in msg and "held by" in msg, msg
    assert len(fake.sent()) == 1
    assert any(r["outcome"] == "refused" and r["run"] == "second" for r in log_lines(srv))


def test_a_caller_that_hangs_up_while_waiting_is_never_sent_on(make):
    fake, srv, port = make({"delay": 1.5}, parallel=1)
    th = threading.Thread(target=lambda: post(port))
    th.start()
    time.sleep(0.2)
    s = socket.create_connection(("127.0.0.1", port))
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "gone"}]}).encode()
    s.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%s" % (len(body), body))
    time.sleep(0.3)
    s.close()
    th.join(30)
    time.sleep(0.3)
    assert len(fake.sent()) == 1
    assert any(r["outcome"] == "caller gone while waiting" for r in log_lines(srv))


def test_the_gateways_own_remaining_count_is_obeyed_when_lower(make):
    fake, srv, port = make({"left_requests": 3}, per_minute=100, parallel=1)
    many(6, lambda i: post(port))
    assert fake.too_many == 0 and fake.most_in_window() <= 2


def test_one_log_line_a_request_with_run_model_tokens_wait_and_outcome(make):
    fake, srv, port = make()
    post(port, headers={relay.RUN_HEADER: "20261128T000000-u1-abcd", "user-agent": "claude-cli/2.1"})
    (rec,) = log_lines(srv)
    assert rec["run"] == "20261128T000000-u1-abcd" and rec["caller"] == "claude-code" and rec["model"] == MODEL
    assert rec["outcome"] == "ok" and rec["tokens"] > 0 and rec["wait_s"] >= 0 and rec["status"] == 200
    assert "k" not in json.dumps(rec.get("headers", {})) and "Bearer" not in json.dumps(rec)


def test_a_restarted_relay_counts_the_minute_it_had(make, tmp_path):
    fake, srv, port = make(per_minute=3, window_s=30)
    for _ in range(3):
        post(port)
    again = relay.Relay(limits(per_minute=3, window_s=30), "http://127.0.0.1:1", "k", srv.relay.logdir, shared_minute=False)
    assert again.gate.used()[0] == 3
    assert again.gate.blocked(relay.Ticket("x", 1, time.time() + 1), time.time())[0] == "all"


def test_the_shared_minute_counts_the_relays_requests_for_older_processes(make, tmp_path, monkeypatch):
    fake = Fake(window=1.0)
    srv = relay.start(limits(per_minute=4), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "rl2", shared_minute=True)
    try:
        port = srv.server_address[1]
        many(4, lambda i: post(port))
        stamps = (Path(os.environ["DIGA_SLOTS"]) / "vlm-csic.minute").read_text().split()
        assert len(stamps) == 4
    finally:
        srv.shutdown()
        fake.close()


def test_the_estimate_counts_an_image_by_its_pixels():
    import base64
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (560, 280)).save(buf, "JPEG")
    body = json.dumps({"model": "m", "max_tokens": 100, "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}},
        {"type": "text", "text": "read"}]}]}).encode()
    est, info = relay.estimate(body)
    assert 200 + 100 <= est <= 200 + 100 + 150 and info["model"] == "m"


def test_a_burst_of_callers_connecting_at_once_is_queued_not_reset(make):
    fake, srv, port = make({"per_window": 10_000}, per_minute=10_000, parallel=50)
    assert relay.Server.request_queue_size >= 256
    n = 300
    gate = threading.Barrier(n)

    def one(i):
        s = socket.socket()
        s.settimeout(60)
        gate.wait()
        try:
            s.connect(("127.0.0.1", port))
            body = json.dumps({"model": "m", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}).encode()
            s.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%s"
                      % (len(body), body))
            got = b""
            while True:
                ch = s.recv(65536)
                if not ch:
                    break
                got += ch
            return got.split(b" ", 2)[1]
        except OSError as e:
            return type(e).__name__
        finally:
            s.close()
    got = many(n, one)
    assert got.count(b"200") == n, sorted(set(map(str, got)))


def test_a_plain_500_goes_back_to_its_caller_and_nobody_waits(make):
    fake, srv, port = make(pause_s=5)
    fake.fail = [(500, {"error": {"message": "litellm.InternalServerError: Hosted_vllmException - list index out of range",
                                  "type": None, "param": None, "code": "500"}})]
    s, h, b = post(port)
    assert s == 500 and "InternalServerError" in b.decode()
    t0 = time.time()
    s2, _h, _b = post(port)
    assert s2 == 200 and time.time() - t0 < 0.5
    assert srv.relay.gate.paused_until < time.time() and len(fake.sent()) == 2


def test_a_500_that_says_overloaded_pauses_everyone(make):
    fake, srv, port = make(pause_s=1)
    fake.fail = [(500, {"error": {"message": "litellm.InternalServerError: Hosted_vllmException - the engine is overloaded",
                                  "code": "500"}})]
    t0 = time.time()
    s, h, b = post(port)
    ts = sorted(a["t"] for a in fake.sent())
    assert s == 200 and len(ts) == 2 and ts[1] - ts[0] >= 0.95
    assert any("held and asked again" in str(r.get("outcome")) for r in log_lines(srv))


def test_a_gateway_that_is_not_there_502_pauses_everyone(make):
    fake, srv, port = make(pause_s=60)
    fake.fail = [(502, {"error": "Bad Gateway"})]
    s, h, b = post(port)
    assert s == 502 and srv.relay.gate.paused_until > time.time()



def call(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers={"content-type": "application/json"})
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def test_count_tokens_is_answered_here_and_never_sent_on(make):
    fake, srv, port = make()
    body = {"model": "default/llm", "messages": [{"role": "user", "content": "x" * 3000}], "system": "s", "tools": []}
    s, b = call(port, "POST", "/v1/messages/count_tokens?beta=true", body)
    got = json.loads(b)
    est = relay.estimate(json.dumps(body).encode())[1]["input"]
    assert s == 200 and set(got) == {"input_tokens"} and got["input_tokens"] == int(est * 1.15) + 1
    assert fake.sent() == []
    assert log_lines(srv)[-1]["outcome"] == "answered here: count_tokens"


def test_the_models_list_is_answered_here(make):
    fake, srv, port = make()
    s, b = call(port, "GET", "/v1/models?limit=1000")
    assert s == 200 and [m["id"] for m in json.loads(b)["data"]] == ["default/llm"]
    s, b = call(port, "GET", "/v1/models/default%2Fllm")
    assert s == 200 and json.loads(b)["id"] == "default/llm"
    s, _b = call(port, "GET", "/v1/models/claude-opus-5-5")
    assert s == 404 and fake.sent() == []


@pytest.mark.parametrize("method,path", [("GET", "/v1/files"), ("POST", "/v1/files"), ("POST", "/v1/messages/batches"),
                                         ("GET", "/v1/messages/batches/x"), ("POST", "/v1/chat/completions"), ("DELETE", "/v1/files/f1"),
                                         ("POST", "/v1/complete"), ("GET", "/"), ("POST", "/v1/messages/count_tokens/extra"),
                                         ("PUT", "/v1/messages"), ("GET", "/v1/messages"), ("POST", "/v1/messages/../files"),
                                         ("POST", "/v1/messages/"), ("POST", "/v1/messages///"), ("POST", "/v1/messages#frag"),
                                         ("POST", "/v1/messages?beta=true#frag"), ("POST", "/v1/messages;x=1"),
                                         ("POST", "http://other.host/v1/messages"), ("POST", "http://127.0.0.1/v1/messages"),
                                         ("POST", "//v1/messages"), ("POST", "/V1/messages"), ("POST", "/v1/Messages"),
                                         ("POST", "/v1/messages%2F"), ("POST", "/v1%2Fmessages"), ("POST", "/v1/%6dessages"),
                                         ("POST", "/v1/./messages"), ("POST", "/v1/messages/."), ("POST", "/./v1/messages"),
                                         ("POST", "/v1/messages%00"), ("POST", "/v1/messages%23"), ("POST", "/v1/messages%3Fx"),
                                         ("HEAD", "/v1/messages"), ("OPTIONS", "/v1/messages"), ("DELETE", "/v1/messages"),
                                         ("PATCH", "/v1/messages")])
def test_a_path_the_relay_does_not_know_is_refused_here(make, method, path):
    fake, srv, port = make()
    s, b = call(port, method, path, {"model": "m", "messages": []} if method in ("POST", "PUT") else None)
    assert s == 404 and (method == "HEAD" or "sends on only POST /v1/messages" in json.loads(b)["error"]["message"])
    assert fake.sent() == []
    assert log_lines(srv)[-1]["outcome"].startswith("refused here")


TOKEN_COUNTING_OFF = {"type": "error", "error": {"type": "api_error", "message": "Token counting is disabled and no provider API result available"}}


def test_a_503_for_a_feature_the_gateway_lacks_pauses_nobody_and_is_not_asked_again(make):
    fake, srv, port = make(pause_s=30)
    fake.fail = [(503, TOKEN_COUNTING_OFF)]
    s, h, b = post(port)
    assert s == 503 and "Token counting is disabled" in b.decode()
    t0 = time.time()
    s2, _h, _b = post(port)
    assert s2 == 200 and time.time() - t0 < 0.5 and len(fake.sent()) == 2
    assert srv.relay.gate.paused_until < time.time() and srv.relay.gate.strikes == 0


def test_a_503_that_says_overloaded_pauses_and_is_asked_again(make):
    fake, srv, port = make(pause_s=1)
    fake.fail = [(503, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})]
    s, h, b = post(port)
    ts = sorted(a["t"] for a in fake.sent())
    assert s == 200 and len(ts) == 2 and ts[1] - ts[0] >= 0.95


def test_only_the_canonical_path_and_a_rebuilt_query_are_sent_on(make):
    fake, srv, port = make()
    for path in ("/v1/messages", "/v1/messages?beta=true", "/v1/messages?x=/../files", "/v1/messages?a=1;b=2&c"):
        s, _b = call(port, "POST", path, {"model": "m", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]})
        assert s == 200, path
    got = [a["path"] for a in fake.sent()]
    assert got == ["/v1/messages", "/v1/messages?beta=true", "/v1/messages?x=%2F..%2Ffiles", "/v1/messages?a=1%3Bb%3D2&c="], got


def test_methods_and_headers_that_are_not_a_request_are_refused_or_dropped(make):
    fake, srv, port = make()
    for method in ("CONNECT", "TRACE"):
        s = socket.create_connection(("127.0.0.1", port))
        s.sendall(f"{method} /v1/messages HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        assert s.recv(200).split(b" ")[1] in (b"404", b"501")
        s.close()
    s, h, b = post(port, headers={"Upgrade": "websocket", "Connection": "Upgrade"})
    assert s == 200
    sent = fake.sent()[-1]["headers"]
    assert not {k.lower() for k in sent} & {"upgrade", "transfer-encoding"} and sent.get("Connection", "close").lower() != "upgrade"
    assert all(a["path"] == "/v1/messages" for a in fake.sent())


LITELLM_UNAVAILABLE = {"error": {"message": "litellm.ServiceUnavailableError: Hosted_vllmException - Service Unavailable",
                                 "type": None, "param": None, "code": "503"}}
HAPROXY_503 = "<html><body><h1>503 Service Unavailable</h1>\nNo server is available to handle this request.\n</body></html>"


@pytest.mark.parametrize("status,body", [(503, LITELLM_UNAVAILABLE), (503, HAPROXY_503), (503, ""), (500, ""), (502, ""),
                                         (503, {"type": "error", "error": {"type": "api_error", "message": "upstream down"}})])
def test_the_gateways_real_outages_pause_everyone(status, body):
    text = body if isinstance(body, str) else json.dumps(body)
    assert relay.busy(status, text), (status, text)


@pytest.mark.parametrize("status,body", [(503, TOKEN_COUNTING_OFF), (501, {"error": {"message": "not implemented"}}),
                                         (503, {"error": {"message": "Feature not supported by this provider"}}),
                                         (500, {"error": {"message": "litellm.InternalServerError: list index out of range"}}),
                                         (400, {"error": {"message": "prompt is too long"}})])
def test_an_error_that_is_not_an_outage_pauses_nobody(status, body):
    assert not relay.busy(status, json.dumps(body)) and not relay.retried(status, json.dumps(body))


def test_an_empty_503_from_the_gateway_pauses_and_is_asked_again(make):
    fake, srv, port = make(pause_s=1)
    fake.fail = [(503, "")]
    s, h, b = post(port)
    ts = sorted(a["t"] for a in fake.sent())
    assert s == 200 and len(ts) == 2 and ts[1] - ts[0] >= 0.95



def _slow_sends(monkeypatch, seconds):
    import random
    real = relay.Relay.connect
    rnd = random.Random(7)

    def connect(self):
        time.sleep(rnd.uniform(0, seconds))
        return real(self)
    monkeypatch.setattr(relay.Relay, "connect", connect)


def test_the_window_counts_what_is_sent_however_long_a_granted_request_waits(make, monkeypatch):
    _slow_sends(monkeypatch, 0.4)
    fake, srv, port = make({"per_window": 10_000}, per_minute=5)
    got = many(25, lambda i: post(port, headers={relay.RUN_HEADER: f"r{i % 2}"}))
    assert all(s == 200 for s, _, _ in got)
    assert fake.most_in_window(1.0) <= 5, fake.most_in_window(1.0)


def test_tokens_and_a_run_cap_count_what_is_sent_too(make, monkeypatch):
    _slow_sends(monkeypatch, 0.4)
    fake, srv, port = make({"per_window": 10_000}, per_minute=1000, tokens_per_minute=30_000)
    big = {"model": "m", "max_tokens": 10, "messages": [{"role": "user", "content": "x" * 24_000}]}
    many(10, lambda i: post(port, big))
    assert fake.most_in_window(1.0, key=lambda a: a["tokens"]) <= 30_000
    fake2, srv2, port2 = make({"per_window": 10_000}, per_minute=1000)
    many(10, lambda i: post(port2, headers={relay.RUN_HEADER: "unit", relay.CAP_HEADER: "requests_per_minute=2"}))
    assert fake2.most_in_window(1.0) <= 2, fake2.most_in_window(1.0)


def test_a_granted_request_waits_for_nothing_but_its_own_send(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path / "slots"))
    fake = Fake(window=1.0)
    srv = relay.start(limits(per_minute=5), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "lag", shared_minute=True)
    try:
        other = lib.per_minute("vlm-" + relay.PROVIDER, 5, window=1.1)
        for _ in range(5):
            other.take(run="another relay")
        t0 = time.time()
        got = many(5, lambda i: post(srv.server_address[1]))
        lags = [r["send_lag_s"] for r in log_lines(srv) if r.get("t_sent")]
    finally:
        srv.shutdown()
        fake.close()
    assert all(s == 200 for s, _, _ in got) and min(a["t"] for a in fake.sent()) - t0 >= 1.0
    assert len(lags) == 5 and max(lags) < 0.25, lags


def test_two_relays_sharing_one_minute_stay_within_it_when_one_was_paused(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path / "slots"))
    fake = Fake(per_window=10_000, window=1.0)
    a = relay.start(limits(per_minute=5), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "a", shared_minute=True)
    b = relay.start(limits(per_minute=5), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "b", shared_minute=True)
    try:
        a.relay.gate.pause(1.2, "a 429 just before")
        first = threading.Thread(target=lambda: many(5, lambda i: post(a.server_address[1])))
        first.start()
        time.sleep(1.15)
        got = many(5, lambda i: post(b.server_address[1]))
        first.join(60)
    finally:
        a.shutdown()
        b.shutdown()
        fake.close()
    assert all(s == 200 for s, _, _ in got) and len(fake.sent()) == 10
    assert fake.most_in_window(1.0) <= 5, fake.most_in_window(1.0)


def test_the_relays_window_is_the_gateways_minute_and_the_way_there():
    assert relay.DEFAULTS["relay_window_s"] >= 61 and relay.DEFAULTS["per_minute"] <= 50

