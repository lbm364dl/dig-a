"""A fake of the CSIC gateway (LiteLLM in front of vLLM) for the relay's tests and dry runs: Anthropic messages answers, plain or
streamed, with its model and remaining-count headers; it holds its own limits and answers 429 past them, as the real one does, and
records every request it got. Nothing here talks to the real gateway."""
import http.client
import http.server
import json
import socketserver
import threading
import time
import uuid

import pytest

from diga import relay

MODEL = "hosted_vllm/Qwen/Qwen3.8-Flash-Next-FP8"
NET = 0.1


class Fake:
    def __init__(self, per_window=60, tokens_per_window=10_000_000, window=60.0, delay=0.0, stream_gap=0.0, key="k",
                 left_requests=None, script=None):
        self.per_window, self.tokens_per_window, self.window = per_window, tokens_per_window, window
        self.delay, self.stream_gap, self.key, self.left_requests = delay, stream_gap, key, left_requests
        self.script = script
        self.lock = threading.Lock()
        self.arrivals, self.too_many, self.inflight, self.peak, self.bad_key = [], 0, 0, 0, 0
        self.answer_429 = 0
        self.fail = []
        self.retry_after = "1"
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def do_GET(self):
                self.handle_one(b"")

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                self.handle_one(self.rfile.read(n) if n else b"")

            def handle_one(self, body):
                fake.serve(self, body)

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            request_queue_size = 512

        self.srv = S(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()

    usage_in = None

    def reported(self, j, tok):
        return self.usage_in(j) if self.usage_in else tok

    def tokens(self, body):
        return max(1, len(body) // 4)

    def serve(self, h, body):
        now = time.time()
        if h.headers.get("x-api-key") != self.key or h.headers.get("authorization") != f"Bearer {self.key}":
            with self.lock:
                self.bad_key += 1
            return self.send(h, 401, {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}})
        try:
            j = json.loads(body) if body else {}
        except ValueError:
            j = {}
        tok = self.tokens(body)
        with self.lock:
            recent = [a for a in self.arrivals if now - a["t"] < self.window and a["status"] == 200]
            self.arrivals.append({"t": now, "path": h.path, "tokens": tok, "run": h.headers.get("x-diga-run"),
                                  "tag": (j.get("metadata") or {}).get("tag"), "status": 200, "headers": dict(h.headers)})
            me = self.arrivals[-1]
            over = len(recent) >= self.per_window or sum(a["tokens"] for a in recent) + tok > self.tokens_per_window
            failing = self.fail.pop(0) if self.fail else None
            if failing:
                me["status"] = failing[0]
            if self.answer_429 > 0:
                self.answer_429 -= 1
                over = True
            if over:
                self.too_many += 1
                me["status"] = 429
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
        try:
            if failing:
                return self.send(h, failing[0], failing[1])
            if over:
                return self.send(h, 429, {"type": "error", "error": {"type": "rate_limit_error", "message": "Rate limit exceeded"}},
                                 {"retry-after": self.retry_after})
            if self.delay:
                time.sleep(self.delay)
            reply = self.script(j) if self.script else {"type": "text", "text": "ok"}
            out_tok = 5
            if j.get("stream"):
                return self.stream(h, j, tok, reply, out_tok)
            with self.lock:
                used = sum(1 for a in self.arrivals if now - a["t"] < self.window and a["status"] == 200)
            left = {} if self.left_requests is None else {"x-ratelimit-api_key-remaining-requests": str(max(0, self.left_requests - used)),
                                                        "x-ratelimit-api_key-remaining-tokens": "9000000",
                                                        "x-ratelimit-api_key-limit-requests": "60",
                                                        "x-ratelimit-api_key-limit-tokens": "10000000"}
            self.send(h, 200, {"id": "msg_" + uuid.uuid4().hex[:16], "type": "message", "role": "assistant", "model": j.get("model") or "default/llm",
                               "content": [reply], "stop_reason": "tool_use" if reply.get("type") == "tool_use" else "end_turn",
                               "usage": {"input_tokens": self.reported(j, tok), "output_tokens": out_tok}}, {"x-litellm-model-name": MODEL, **left})
        finally:
            with self.lock:
                self.inflight -= 1

    def send(self, h, code, obj, extra=None):
        b = obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
        h.send_response(code)
        h.send_header("content-type", "application/json")
        h.send_header("content-length", str(len(b)))
        for k, v in (extra or {}).items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(b)

    def stream(self, h, j, tok, reply, out_tok):
        h.send_response(200)
        h.send_header("content-type", "text/event-stream")
        h.send_header("x-litellm-model-name", MODEL)
        h.end_headers()
        model = j.get("model") or "default/llm"
        if reply.get("type") == "tool_use":
            blocks = [("content_block_start", {"type": "content_block_start", "index": 0,
                                               "content_block": {"type": "tool_use", "id": reply["id"], "name": reply["name"], "input": {}}}),
                      ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "input_json_delta", "partial_json": json.dumps(reply["input"])}})]
            stop = "tool_use"
        else:
            blocks = [("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})]
            blocks += [("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": w}})
                       for w in (reply.get("text") or "ok").split(" ")]
            stop = "end_turn"
        events = [("message_start", {"type": "message_start", "message": {"id": "msg_" + uuid.uuid4().hex[:16], "type": "message", "role": "assistant",
                                                                          "model": model, "content": [], "stop_reason": None,
                                                                          "usage": {"input_tokens": self.reported(j, tok), "output_tokens": 1}}})]
        events += blocks + [("content_block_stop", {"type": "content_block_stop", "index": 0}),
                            ("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                               "usage": {"output_tokens": out_tok}}),
                            ("message_stop", {"type": "message_stop"})]
        for name, data in events:
            h.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
            h.wfile.flush()
            if self.stream_gap:
                time.sleep(self.stream_gap)

    def sent(self):
        with self.lock:
            return [a for a in self.arrivals]

    def most_in_window(self, window=None, key=lambda a: 1):
        w = window or self.window
        ts = sorted((a["t"], key(a)) for a in self.sent())
        best = 0
        for i, (t, _) in enumerate(ts):
            best = max(best, sum(k for u, k in ts[i:] if u - t < w))
        return best


def limits(**kw):
    base = {"per_minute": 50, "parallel": 12, "tokens_per_minute": 6_000_000, "deadline_s": 30, "pause_s": 1.0, "gap_s": 0, "window_s": 1.1}
    return {**base, **kw}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path / "slots"))
    made = []

    def go(fake_kw=None, **lim):
        fake = Fake(**{"window": round(lim.get("window_s", 1.1) - NET, 3), **(fake_kw or {})})
        srv = relay.start(limits(**lim), f"http://127.0.0.1:{fake.port}", "k", 0, tmp_path / "relaylog", shared_minute=False)
        made.append((fake, srv))
        return fake, srv, srv.server_address[1]
    yield go
    for fake, srv in made:
        srv.shutdown()
        fake.close()


def post(port, body=None, headers=None, timeout=60):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    data = json.dumps(body if body is not None else {"model": "default/llm", "max_tokens": 10,
                                                    "messages": [{"role": "user", "content": "hi"}]}).encode()
    c.request("POST", "/v1/messages", body=data, headers={"content-type": "application/json", **(headers or {})})
    r = c.getresponse()
    out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    c.close()
    return out


def many(n, fn):
    got = [None] * n
    ts = [threading.Thread(target=lambda i=i: got.__setitem__(i, fn(i))) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
    return got


def sent_runs(srv):
    return [r["run"] for r in sorted((r for r in log_lines(srv) if r.get("t_sent") and r.get("outcome") == "ok"), key=lambda r: r["t_sent"])]


def most_of_run(srv, run, window=1.0):
    ts = sorted(r["t_sent"] for r in log_lines(srv) if r.get("t_sent") and r["run"] == run)
    return max((sum(1 for u in ts[i:] if u - t < window) for i, t in enumerate(ts)), default=0)


def log_lines(srv):
    return [json.loads(l) for f in sorted(srv.relay.logdir.glob("log-*.jsonl")) for l in f.read_text().splitlines()]


@pytest.fixture
def relayed(tmp_path, monkeypatch, make):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    (tmp_path / "library").mkdir()
    for v in ("DIGA_VLM_PROVIDER", "DIGA_VLM_URL", "DIGA_VLM_MODEL"):
        monkeypatch.delenv(v, raising=False)
    fake, srv, port = make()
    monkeypatch.setenv("DIGA_RELAY_URL", f"http://127.0.0.1:{port}")
    fake.script = lambda j: {"type": "text", "text": '{"lines": ["a"]}'}
    return fake, srv, port


def _run(tmp_path, kind="refresh", **extra):
    return {"id": "20261128T000000-u1-abcd", "kind": kind, "slug": "b", "unit": "u1", "model": "sonnet", "by": "x", "dir": str(tmp_path),
            "session_id": "s", **extra}
