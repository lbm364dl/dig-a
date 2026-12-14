from __future__ import annotations

import base64
import http.client
import http.server
import itertools
import json
import os
import re
import select
import socket
import socketserver
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from . import lib

PROVIDER = "csic"
RUN_HEADER = "x-diga-run"
CAP_HEADER = "x-diga-cap"
WAIT_HEADER = "x-relay-wait"
MODEL_HEADER = "x-litellm-model-name"
LEFT_REQUESTS = "x-ratelimit-api_key-remaining-requests"
LEFT_TOKENS = "x-ratelimit-api_key-remaining-tokens"
LIMIT_REQUESTS = "x-ratelimit-api_key-limit-requests"
LIMIT_TOKENS = "x-ratelimit-api_key-limit-tokens"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEFAULTS = {"relay_port": 18790, "per_minute": 50, "parallel": 12, "tokens_per_minute": 6_000_000, "relay_deadline_s": 300,
            "relay_pause_s": 60, "relay_gap_s": 0, "relay_window_s": 62, "key_file": "~/.config/dig-a/keys/csic"}
BYTES_PER_TOKEN = 3
OUT_GUESS = 2000
IMAGE_GUESS = 8000
PIXELS_PER_TOKEN = 784
KEEP_LEFT_REQUESTS = 1
KEEP_LEFT_TOKENS = 0.02
PAUSE_MAX = 600.0
OTHER_FAILURE_PAUSE = 15.0
NOT_SENT_ON = {"host", "authorization", "x-api-key", "content-length", "connection", "accept-encoding", "proxy-authorization",
               "keep-alive", "transfer-encoding", "te", "upgrade", RUN_HEADER, CAP_HEADER, WAIT_HEADER}
NOT_PASSED_BACK = {"content-length", "transfer-encoding", "connection", "content-encoding", "keep-alive"}
BUSY = re.compile(r"overload|rate.?limit|too many requests|throttl|over capacity|try again later|bad gateway|gateway time-?out"
                  r"|temporarily unavailable|no healthy upstream|upstream connect error|service ?unavailable|no server is available", re.I)
MISSING = re.compile(r"disabled|not supported|unsupported|not implemented", re.I)
ALWAYS_BUSY = (429, 529)
COUNT_MARGIN = 1.15
SHARED_RETRY_S = 0.1
FORWARDED = {("POST", "/v1/messages")}
COUNT_TOKENS = ("POST", "/v1/messages/count_tokens")
MODELS = "/v1/models"
KEPT_OF_ANSWER = 4_000_000
_SEQ = itertools.count(1)


def settings() -> dict:
    from . import readers
    cfg = {**DEFAULTS, **(readers.providers().get(PROVIDER) or {})}
    if not cfg.get("upstream"):
        raise lib.DigaError(f"provider '{PROVIDER}' names no upstream for the relay (readers.toml [vlm.{PROVIDER}] upstream)")
    return {"upstream": str(cfg["upstream"]).rstrip("/"), "port": int(cfg["relay_port"]), "per_minute": int(cfg["per_minute"]),
            "parallel": int(cfg["parallel"]), "tokens_per_minute": int(cfg["tokens_per_minute"]),
            "deadline_s": float(cfg["relay_deadline_s"]), "pause_s": float(cfg["relay_pause_s"]), "gap_s": float(cfg["relay_gap_s"]),
            "window_s": float(cfg["relay_window_s"]), "key_file": os.path.expanduser(str(cfg["key_file"])),
            "models": list(dict.fromkeys([str(cfg.get("model") or "default/llm"), *[str(m) for m in cfg.get("relay_models") or []]])),
            "key_env": [cfg["key_env"]] if isinstance(cfg.get("key_env"), str) else list(cfg.get("key_env") or [])}


def post_messages(endpoint: str, api_key: str, headers_extra: dict[str, str], payload: dict, timeout_s: float) -> dict:
    """POST a JSON payload to a Messages-compatible endpoint with retry on transient errors."""
    url_ = endpoint.rstrip("/") + "/v1/messages"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "content-type": "application/json",
        "anthropic-version": "2023-06-01",
        "x-api-key": api_key or "none",
        **headers_extra,
    }
    last_err = None
    for attempt in range(5):
        req = urllib.request.Request(url_, data=data, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=min(240.0, max(30.0, timeout_s))) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:400]
            last_err = f"HTTP {e.code}: {body}"
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < 4:
                ra = e.headers.get("Retry-After")
                wait = float(ra) if ra and ra.replace(".", "", 1).isdigit() else min(30.0, 2.0 * (2 ** attempt))
                time.sleep(min(wait, 60.0))
                continue
            raise lib.DigaError(last_err) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = f"{type(e).__name__}: {e}"
            if attempt < 4:
                time.sleep(min(20.0, 2.0 * (2 ** attempt)))
                continue
            raise lib.DigaError(last_err) from e
    raise lib.DigaError(str(last_err))


def url() -> str:
    got = (os.environ.get("DIGA_RELAY_URL") or f"http://127.0.0.1:{settings()['port']}").rstrip("/")
    if urllib.parse.urlparse(got).hostname not in LOOPBACK:
        raise lib.DigaError(f"the gateway relay is on this computer only: DIGA_RELAY_URL={got} is not a loopback address")
    return got


def gateway_hosts() -> set:
    from . import readers
    return {urllib.parse.urlparse(str(c["upstream"])).hostname for c in readers.providers().values() if c.get("relay") and c.get("upstream")}


def key_names() -> set:
    from . import readers
    out = set()
    for c in readers.providers().values():
        if c.get("relay"):
            names = [c["key_env"]] if isinstance(c.get("key_env"), str) else list(c.get("key_env") or [])
            for n in names:
                out.add(n)
    return out


def caller_headers(run: str | None = None, wait: float | None = None) -> dict:
    out = {RUN_HEADER: run or lib.run_id()}
    if wait is not None:
        out[WAIT_HEADER] = str(max(1, int(wait)))
    return out


def state_dir() -> Path:
    return Path(os.environ.get("DIGA_RELAY_DIR") or Path.home() / ".cache" / "dig-a" / "relay")


def log_path(day: float | None = None) -> Path:
    return state_dir() / f"log-{time.strftime('%Y%m%d', time.localtime(day or time.time()))}.jsonl"


def stamp(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t))


def image_size(raw: bytes):
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
        return struct.unpack(">II", raw[16:24])
    if raw[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(raw):
        if raw[i] != 0xFF:
            i += 1
            continue
        m = raw[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        n = struct.unpack(">H", raw[i + 2:i + 4])[0]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", raw[i + 5:i + 9])
            return w, h
        i += 2 + n
    return None


def image_tokens(data: str) -> int:
    head = data[:262144]
    try:
        raw = base64.b64decode(head[:len(head) - len(head) % 4] or b"", validate=False)
    except ValueError:
        return IMAGE_GUESS
    size = image_size(raw)
    return max(1, size[0] * size[1] // PIXELS_PER_TOKEN) if size else IMAGE_GUESS


def estimate(body: bytes) -> tuple[int, dict]:
    try:
        j = json.loads(body) if body else {}
    except ValueError:
        return max(1, len(body) // BYTES_PER_TOKEN), {}
    if not isinstance(j, dict):
        return max(1, len(body) // BYTES_PER_TOKEN), {}
    images: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            src = x.get("source")
            if x.get("type") == "image" and isinstance(src, dict) and src.get("type") == "base64":
                images.append(str(src.get("data") or ""))
                return
            iu = x.get("image_url")
            if isinstance(iu, dict) and str(iu.get("url", "")).startswith("data:"):
                images.append(str(iu["url"]).split(",", 1)[-1])
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(j)
    text = max(0, len(body) - sum(len(d) for d in images))
    out = min(int(j.get("max_tokens") or OUT_GUESS), OUT_GUESS) if j.get("messages") else 0
    given = max(1, text // BYTES_PER_TOKEN + sum(image_tokens(d) for d in images))
    return given + out, {"model": j.get("model"), "stream": bool(j.get("stream")), "input": given}


def usage_of(text: str) -> tuple[dict | None, str | None]:
    try:
        j = json.loads(text)
        if isinstance(j, dict):
            return j.get("usage"), j.get("model")
    except ValueError:
        pass
    u, model = {}, None
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            e = json.loads(line[5:].strip())
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("type") == "message_start":
            u.update((e.get("message") or {}).get("usage") or {})
            model = (e.get("message") or {}).get("model") or model
        elif e.get("type") == "message_delta":
            u.update({k: v for k, v in (e.get("usage") or {}).items() if v is not None})
        elif e.get("usage"):
            u.update(e["usage"])
    return u or None, model


def tokens_of(u: dict | None) -> int | None:
    if not u:
        return None
    keys = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "prompt_tokens", "completion_tokens")
    got = [int(u[k]) for k in keys if isinstance(u.get(k), (int, float))]
    return sum(got) if got else None


def retry_after(headers) -> float | None:
    v = (headers.get("retry-after") or headers.get("Retry-After") or "").strip() if headers else ""
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        pass
    try:
        import email.utils
        return max(0.0, email.utils.parsedate_to_datetime(v).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def parse_cap(text: str | None) -> dict:
    out = {}
    for part in re.split(r"[;,]", text or ""):
        k, _, v = part.partition("=")
        k = k.strip()
        if k in ("requests_per_minute", "tokens_per_minute"):
            try:
                out[k] = int(float(v))
            except ValueError:
                pass
    return out


class Refused(Exception):
    pass


class Gone(Exception):
    pass


class Ticket:
    def __init__(self, run: str, est: int, deadline: float, gone=None, since: float | None = None):
        self.run, self.est, self.deadline, self.gone = run, max(1, int(est)), deadline, gone or (lambda: False)
        self.since = time.time() if since is None else since
        self.seq = next(_SEQ)
        self.granted = None
        self.entry = None


class Gate:
    def __init__(self, limits: dict, clock=time.time):
        self.l, self.clock = dict(limits), clock
        self.cond = threading.Condition()
        self.waiting: list[Ticket] = []
        self.inflight: dict[int, Ticket] = {}
        self.starts: list = []
        self.paused_until, self.pause_why, self.probing, self.strikes = 0.0, None, False, 0
        self.seen = None
        self.caps: dict[str, dict] = {}
        self.last_start = 0.0

    def _trim(self, now: float) -> None:
        self.starts = [e for e in self.starts if e[0] is None or now - e[0] < self.l["window_s"]]

    def used(self, run: str | None = None, after: float | None = None) -> tuple[int, int]:
        n = tok = 0
        for t, r, k in self.starts:
            if (run is None or r == run) and (after is None or t is None or t > after):
                n += 1
                tok += k
        return n, tok

    def remember(self, t: float, run: str, tokens: int) -> None:
        with self.cond:
            self.starts.append([t, run, int(tokens)])
            self.last_start = max(self.last_start, t)

    def set_cap(self, run: str, cap: dict) -> None:
        if cap:
            with self.cond:
                self.caps[run] = cap

    def blocked(self, t: Ticket, now: float):
        l = self.l
        if now < self.paused_until:
            return "all", f"forwarding is paused until {stamp(self.paused_until)} ({self.pause_why})"
        if self.probing and self.inflight:
            return "all", "after a pause one request goes at a time until the gateway answers again"
        if len(self.inflight) >= l["parallel"]:
            return "all", f"{len(self.inflight)} of {l['parallel']} requests in flight"
        n, tok = self.used()
        if n >= l["per_minute"]:
            return "all", f"{n} of {l['per_minute']} requests in the last {l['window_s']:g} s"
        if tok and tok + t.est > l["tokens_per_minute"]:
            return "all", f"{tok:,} of {l['tokens_per_minute']:,} tokens in the last {l['window_s']:g} s and this request needs about {t.est:,}"
        if l.get("gap_s") and now - self.last_start < l["gap_s"]:
            return "all", f"{l['gap_s']:g} s between two requests"
        if self.seen and now - self.seen["t"] < l["window_s"]:
            after = self.seen["t"]
            n2, tok2 = self.used(after=after)
            tok2 += sum(x.est for x in self.inflight.values() if x.granted is not None and x.granted <= after)
            if self.seen.get("requests") is not None and n2 + 1 > self.seen["requests"] - KEEP_LEFT_REQUESTS:
                return "all", f"the gateway said {self.seen['requests']} requests were left at {stamp(after)}"
            limit = self.seen.get("token_limit") or l["tokens_per_minute"]
            if self.seen.get("tokens") is not None and tok2 + t.est > self.seen["tokens"] - KEEP_LEFT_TOKENS * limit:
                return "all", f"the gateway said {self.seen['tokens']:,} tokens were left at {stamp(after)}"
        cap = self.caps.get(t.run)
        if cap:
            rn, rt = self.used(run=t.run)
            if cap.get("requests_per_minute") and rn >= cap["requests_per_minute"]:
                return "run", f"run {t.run} has its cap of {cap['requests_per_minute']} requests a minute"
            if cap.get("tokens_per_minute") and rt and rt + t.est > cap["tokens_per_minute"]:
                return "run", f"run {t.run} has its cap of {cap['tokens_per_minute']:,} tokens a minute"
        return None

    def _grant(self) -> None:
        now = self.clock()
        self._trim(now)
        while self.waiting:
            heads: dict[str, Ticket] = {}
            for t in self.waiting:
                heads.setdefault(t.run, t)
            order = sorted(heads.values(), key=lambda t: (self.used(run=t.run)[0], t.since, t.seq))
            for t in order:
                why = self.blocked(t, now)
                if why is None:
                    self.waiting.remove(t)
                    t.granted = now
                    t.entry = [None, t.run, t.est]
                    self.starts.append(t.entry)
                    self.inflight[t.seq] = t
                    self.last_start = now
                    break
                if why[0] == "all":
                    return
            else:
                return

    def wait(self, t: Ticket) -> None:
        with self.cond:
            t.granted = None
            self.waiting.append(t)
            self.waiting.sort(key=lambda x: (x.since, x.seq))
            try:
                while True:
                    self._grant()
                    if t.granted is not None:
                        return
                    now = self.clock()
                    if now >= t.deadline:
                        raise Refused(self.describe(t, now))
                    if t.gone():
                        raise Gone()
                    self.cond.wait(timeout=0.05)
            finally:
                if t.granted is None and t in self.waiting:
                    self.waiting.remove(t)
                    self.cond.notify_all()

    def sent(self, t: Ticket) -> float:
        with self.cond:
            if t.entry is not None and t.entry[0] is None:
                t.entry[0] = self.clock()
            self.cond.notify_all()
            return t.entry[0] if t.entry is not None else self.clock()

    def unsend(self, t: Ticket) -> None:
        with self.cond:
            self.inflight.pop(t.seq, None)
            if t.entry is not None and t.entry[0] is None:
                self.starts = [e for e in self.starts if e is not t.entry]
            t.entry = None
            self.cond.notify_all()

    def finish(self, t: Ticket, tokens: int | None = None, status: int | None = None, pause: float | None = None, why: str | None = None) -> None:
        with self.cond:
            if t.entry is not None and t.entry[0] is None:
                t.entry[0] = self.clock()
            self.inflight.pop(t.seq, None)
            if tokens is not None and t.entry is not None:
                t.entry[2] = int(tokens)
            if pause:
                if self.clock() >= self.paused_until:
                    self.strikes += 1
                self.pause(min(PAUSE_MAX, pause * (2 ** (max(1, self.strikes) - 1))), why or f"the gateway answered {status}")
            elif status is not None and status < 400:
                self.probing, self.strikes = False, 0
            self.cond.notify_all()

    def pause(self, seconds: float, why: str, until: float | None = None) -> None:
        with self.cond:
            until = until or self.clock() + max(1.0, seconds)
            if until > self.paused_until:
                self.paused_until, self.pause_why = until, why
            self.probing = True
            self.cond.notify_all()

    def observe(self, headers) -> None:
        def num(k):
            try:
                return int(float(headers.get(k)))
            except (TypeError, ValueError):
                return None
        left_r, left_t = num(LEFT_REQUESTS), num(LEFT_TOKENS)
        if left_r is None and left_t is None:
            return
        with self.cond:
            self.seen = {"t": self.clock(), "requests": left_r, "tokens": left_t, "request_limit": num(LIMIT_REQUESTS),
                         "token_limit": num(LIMIT_TOKENS)}

    def describe(self, t: Ticket | None = None, now: float | None = None) -> str:
        now = now or self.clock()
        self._trim(now)
        by = Counter(x.run for x in self.waiting)
        n, tok = self.used()
        words = [f"{len(self.waiting)} waiting" + (f" ({', '.join(f'{r} {k}' for r, k in by.most_common(6))})" if by else ""),
                 f"{len(self.inflight)} of {self.l['parallel']} in flight",
                 f"{n} of {self.l['per_minute']} requests and {tok:,} of {self.l['tokens_per_minute']:,} tokens in the last {self.l['window_s']:g} s"]
        if now < self.paused_until:
            words.append(f"paused until {stamp(self.paused_until)} ({self.pause_why})")
        head = ""
        if t is not None:
            why = self.blocked(t, now)
            head = f"dig-a relay: waited {now - t.since:.0f} s in the queue and its deadline came first" + (f"; held by: {why[1]}" if why else "") + "; "
        return head + "the queue: " + "; ".join(words)

    def status(self) -> dict:
        with self.cond:
            now = self.clock()
            self._trim(now)
            n, tok = self.used()
            return {"limits": self.l, "in_flight": dict(Counter(x.run for x in self.inflight.values())),
                    "waiting": dict(Counter(x.run for x in self.waiting)), "last_window": {"requests": n, "tokens": tok},
                    "paused_until": self.paused_until if now < self.paused_until else None, "pause_why": self.pause_why if now < self.paused_until else None,
                    "gateway_said": self.seen, "caps": self.caps, "describe": self.describe(None, now)}


def busy(status: int, text: str) -> bool:
    head = text[:4000]
    if status in ALWAYS_BUSY:
        return True
    if status < 400 or MISSING.search(head):
        return False
    return bool(BUSY.search(head)) or (status >= 500 and not head.strip()) or status == 503


def retried(status: int, text: str) -> bool:
    return busy(status, text) and status not in (502, 504) and (status in (429, 503, 529) or bool(BUSY.search(text[:4000])))


class Relay:
    def __init__(self, limits: dict, upstream: str, key: str, logdir: Path | None = None, shared_minute: bool = True):
        self.limits, self.upstream, self.key = dict(limits), upstream.rstrip("/"), key
        self.models = list(self.limits.get("models") or ["default/llm"])
        self.gate = Gate(self.limits)
        self.logdir = Path(logdir) if logdir else state_dir()
        self.logdir.mkdir(parents=True, exist_ok=True)
        self.shared_minute = shared_minute
        self.loglock = threading.Lock()
        self.t0 = time.time()
        self._reload()

    def log_file(self, t: float | None = None) -> Path:
        return self.logdir / f"log-{time.strftime('%Y%m%d', time.localtime(t or time.time()))}.jsonl"

    def log(self, rec: dict) -> None:
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self.loglock:
            with open(self.log_file(rec.get("t")), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def _reload(self) -> None:
        now = time.time()
        for rec in read_log(self.logdir, now - max(self.limits["window_s"], PAUSE_MAX)):
            if rec.get("t_sent") and now - rec["t_sent"] < self.limits["window_s"]:
                self.gate.remember(rec["t_sent"], rec.get("run") or "?", rec.get("tokens") or rec.get("est") or 1)
            if rec.get("paused_until") and rec["paused_until"] > now:
                self.gate.pause(0, rec.get("why") or "a pause the relay set before it restarted", until=rec["paused_until"])

    def take_shared_minute(self, t: Ticket) -> bool:
        if not self.shared_minute:
            return True
        return lib.per_minute("vlm-" + PROVIDER, self.limits["per_minute"], say=lambda s: None,
                              window=self.limits["window_s"]).take(until=time.time(), run=t.run)

    def connect(self):
        u = urllib.parse.urlparse(self.upstream)
        cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        return cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=900), u

    def status(self) -> dict:
        return {"up": True, "pid": os.getpid(), "since": self.t0, "upstream": urllib.parse.urlparse(self.upstream).hostname,
                **self.gate.status()}


def model_entry(name: str) -> dict:
    return {"type": "model", "id": name, "display_name": name, "created_at": "2026-01-01T00:00:00Z"}


def caller_of(headers) -> tuple[str, dict, str]:
    run = (headers.get(RUN_HEADER) or "").strip()
    auth = (headers.get("authorization") or "").strip()
    if not run and auth.lower().startswith("bearer run:"):
        run = auth[len("bearer run:"):].strip()
    ua = (headers.get("user-agent") or "").strip()
    who = "claude-code" if "claude" in ua.lower() else "dig-a" if "urllib" in ua.lower() else (ua.split("/")[0][:30] or "?")
    return re.sub(r"[^A-Za-z0-9_.:-]+", "_", run)[:120] or f"unnamed {who}", parse_cap(headers.get(CAP_HEADER)), who


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "dig-a-relay"

    def log_message(self, *a):
        pass

    def _gone(self) -> bool:
        try:
            r, _, _ = select.select([self.connection], [], [], 0)
            if not r:
                return False
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _json(self, code: int, obj: dict, extra: dict | None = None) -> None:
        b = json.dumps(obj, default=str).encode()
        try:
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(b)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)
        except OSError:
            pass

    def refuse(self, code: int, message: str, kind: str = "rate_limit_error", wait: int = 30) -> None:
        self._json(code, {"type": "error", "error": {"type": kind, "message": message}}, {"retry-after": str(wait)})

    def do_GET(self):
        self.route(None)

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.route(self.rfile.read(n) if n else b"")

    def do_PUT(self):
        self.do_POST()

    def do_DELETE(self):
        self.route(None)

    def do_PATCH(self):
        self.do_POST()

    def do_HEAD(self):
        self.route(None)

    def do_OPTIONS(self):
        self.route(None)

    def route(self, body: bytes | None) -> None:
        R: Relay = self.server.relay
        raw, _, query = self.path.partition("?")
        path = raw.rstrip("/") or "/"
        if self.command == "GET" and path == "/relay/status":
            return self._json(200, R.status())
        sent = self.requestline.split(" ")
        if (self.command, raw) in FORWARDED and "#" not in self.path and len(sent) == 3 and sent[1] == self.path:
            self.target = raw + ("?" + urllib.parse.urlencode(urllib.parse.parse_qsl(query, keep_blank_values=True)) if query else "")
            return self.forward(body)
        run, _cap, who = caller_of(self.headers)
        rec = {"t": time.time(), "run": run, "caller": who, "method": self.command, "path": self.path, "bytes": len(body or b""), "beta": self.headers.get("anthropic-beta")}
        if (self.command, path) == COUNT_TOKENS:
            _est, info = estimate(body or b"")
            rec.update(outcome="answered here: count_tokens", est=info.get("input"), asked=info.get("model"))
            R.log(rec)
            return self._json(200, {"input_tokens": int((info.get("input") or 1) * COUNT_MARGIN) + 1})
        if self.command == "GET" and (path == MODELS or path.startswith(MODELS + "/")):
            names = R.models
            if path != MODELS:
                name = urllib.parse.unquote(path[len(MODELS) + 1:])
                rec["outcome"] = "answered here: model"
                R.log(rec)
                if name in names:
                    return self._json(200, model_entry(name))
                return self._json(404, {"type": "error", "error": {"type": "not_found_error",
                                                                   "message": f"dig-a relay: no model {name} (known: {', '.join(names)})"}})
            rec["outcome"] = "answered here: models"
            R.log(rec)
            return self._json(200, {"data": [model_entry(n) for n in names], "has_more": False,
                                    "first_id": names[0] if names else None, "last_id": names[-1] if names else None})
        rec["outcome"] = "refused here: not a path the relay sends on"
        R.log(rec)
        return self._json(404, {"type": "error", "error": {"type": "not_found_error", "message":
                                f"dig-a relay sends on only {', '.join(f'{m} {p}' for m, p in sorted(FORWARDED))} to the gateway; "
                                f"{self.command} {path} is not sent on (answered here: {COUNT_TOKENS[0]} {COUNT_TOKENS[1]}, GET {MODELS})"}})

    def forward(self, body: bytes | None) -> None:
        R: Relay = self.server.relay
        run, cap, who = caller_of(self.headers)
        est, info = estimate(body or b"")
        try:
            wait_s = float(self.headers.get(WAIT_HEADER) or R.limits["deadline_s"])
        except ValueError:
            wait_s = R.limits["deadline_s"]
        t0 = time.time()
        t = Ticket(run, est, t0 + wait_s, gone=self._gone, since=t0)
        R.gate.set_cap(run, cap)
        rec = {"t": t0, "run": run, "caller": who, "method": self.command, "path": self.path, "asked": info.get("model"),
               "stream": info.get("stream"), "bytes": len(body or b""), "est": est, "beta": self.headers.get("anthropic-beta")}
        for attempt in range(2):
            try:
                while True:
                    R.gate.wait(t)
                    if R.take_shared_minute(t):
                        break
                    R.gate.unsend(t)
                    if time.time() >= t.deadline:
                        raise Refused("dig-a relay: the machine's shared minute (lib.per_minute, which other relays and older dig-a "
                                      "processes also take) stayed full until this request's deadline; " + R.gate.describe())
                    time.sleep(SHARED_RETRY_S)
            except Refused as e:
                rec.update(outcome="refused", why=str(e), wait_s=round(time.time() - t0, 2))
                R.log(rec)
                return self.refuse(429, str(e))
            except Gone:
                rec.update(outcome="caller gone while waiting", wait_s=round(time.time() - t0, 2))
                R.log(rec)
                return
            rec["wait_s"] = round(time.time() - t0, 2)
            try:
                again = self.send_on(R, body, t, rec, may_retry=attempt == 0) == "again"
            except Exception as e:
                R.gate.finish(t, tokens=t.est)
                rec.update(outcome="relay error", why=f"{type(e).__name__}: {e}")
                self.refuse(502, f"dig-a relay failed on this request ({type(e).__name__}: {e})", kind="api_error", wait=15)
                break
            if not again:
                break
        R.log(rec)

    def send_on(self, R: Relay, body: bytes | None, t: Ticket, rec: dict, may_retry: bool) -> str:
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in NOT_SENT_ON}
        conn, u = R.connect()
        hdrs.update({"authorization": f"Bearer {R.key}", "x-api-key": R.key, "host": u.hostname, "accept-encoding": "identity"})
        if body is not None:
            hdrs["content-length"] = str(len(body))
        t1 = time.time()
        try:
            conn.request(self.command, self.target, body=body, headers=hdrs)
            rec["t_sent"] = R.gate.sent(t)
            rec["send_lag_s"] = round(rec["t_sent"] - (t.granted or rec["t_sent"]), 3)
            r = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            rec["t_sent"] = R.gate.sent(t)
            R.gate.finish(t, tokens=t.est)
            rec.update(outcome="gateway not reached", why=f"{type(e).__name__}: {e}", latency_s=round(time.time() - t1, 2))
            self.refuse(502, f"dig-a relay could not reach the gateway ({type(e).__name__}: {e})", kind="api_error", wait=15)
            return "done"
        rec["status"] = r.status
        rec["model"] = r.getheader(MODEL_HEADER)
        R.gate.observe(r.headers)
        rec["gateway_left"] = {k: r.getheader(h) for k, h in (("requests", LEFT_REQUESTS), ("tokens", LEFT_TOKENS)) if r.getheader(h)}
        if r.status >= 400:
            text = r.read().decode(errors="replace")
            conn.close()
            if busy(r.status, text):
                pause = retry_after(r.headers) or (R.limits["pause_s"] if retried(r.status, text) else OTHER_FAILURE_PAUSE)
                R.gate.finish(t, tokens=t.est, status=r.status, pause=pause, why=f"the gateway answered {r.status} at {stamp(time.time())}")
                rec["paused_until"] = R.gate.paused_until
                if may_retry and retried(r.status, text):
                    R.log({**rec, "outcome": f"gateway {r.status}: held and asked again after the pause", "error": text[:300],
                           "latency_s": round(time.time() - t1, 2)})
                    for k in ("status", "model", "paused_until", "gateway_left"):
                        rec.pop(k, None)
                    return "again"
            else:
                R.gate.finish(t, tokens=t.est, status=r.status)
            rec.update(outcome=f"gateway {r.status}", error=text[:300], latency_s=round(time.time() - t1, 2))
            self._pass(r, text.encode())
            return "done"
        kept, size, gone = [], 0, False
        try:
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in NOT_PASSED_BACK:
                    self.send_header(k, v)
            self.end_headers()
        except OSError:
            gone = True
        while True:
            try:
                ch = r.read1(65536)
            except (OSError, http.client.HTTPException) as e:
                rec["why"] = f"the answer broke off: {type(e).__name__}: {e}"
                break
            if not ch:
                break
            if size < KEPT_OF_ANSWER:
                kept.append(ch)
                size += len(ch)
            if not gone:
                try:
                    self.wfile.write(ch)
                    self.wfile.flush()
                except OSError:
                    gone = True
                    break
        conn.close()
        usage, _m = usage_of(b"".join(kept).decode(errors="replace"))
        tokens = tokens_of(usage)
        R.gate.finish(t, tokens=tokens if tokens is not None else t.est, status=r.status)
        rec.update(outcome="caller gone during the answer" if gone else "ok", latency_s=round(time.time() - t1, 2), usage=usage,
                   tokens=tokens if tokens is not None else t.est, tokens_estimated=tokens is None)
        return "done"

    def _pass(self, r, data: bytes) -> None:
        try:
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in NOT_PASSED_BACK:
                    self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256


def read_key(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        raise lib.DigaError(f"the gateway's key is not in {p}: store it once with `dig-a relay key` (from the environment, or --stdin)")
    if p.stat().st_mode & 0o077:
        raise lib.DigaError(f"{p} can be read by others: chmod 600 {p}")
    got = p.read_text(encoding="utf-8").strip()
    if not got:
        raise lib.DigaError(f"{p} is empty: store the key with `dig-a relay key`")
    return got


def store_key(key: str, path: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key.strip() + "\n")
    os.chmod(p, 0o600)
    return p


def start(limits: dict, upstream: str, key: str, port: int, logdir: Path | None = None, shared_minute: bool = True) -> Server:
    srv = Server(("127.0.0.1", port), Handler)
    srv.relay = Relay(limits, upstream, key, logdir, shared_minute)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def limits_of(s: dict) -> dict:
    return {k: s[k] for k in ("per_minute", "parallel", "tokens_per_minute", "deadline_s", "pause_s", "gap_s", "window_s", "models")}


def serve(say=print) -> None:
    s = settings()
    key = read_key(s["key_file"])
    for k in key_names():
        os.environ.pop(k, None)
    from . import filelock
    state_dir().mkdir(parents=True, exist_ok=True)
    held = open(state_dir() / "relay.lock", "a+", encoding="utf-8")
    try:
        filelock.lock(held, blocking=False)
    except OSError:
        raise lib.DigaError(f"a relay is already running (it holds {state_dir() / 'relay.lock'}): `dig-a relay status`")
    try:
        srv = Server(("127.0.0.1", s["port"]), Handler)
    except OSError as e:
        raise lib.DigaError(f"port {s['port']} is taken ({e}): a relay is already running? `dig-a relay status`")
    srv.relay = Relay(limits_of(s), s["upstream"], key)
    say(f"dig-a relay on http://127.0.0.1:{s['port']} -> {urllib.parse.urlparse(s['upstream']).hostname}: {s['per_minute']} requests a minute, "
        f"{s['parallel']} in flight, {s['tokens_per_minute']:,} tokens a minute; log in {srv.relay.logdir}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def down_words() -> str:
    return (f"the gateway relay is not running (nothing answers at {url()}): start it with `dig-a relay install` (once: it then runs "
            "under systemd --user and starts again by itself) or `dig-a relay serve`; `dig-a relay status` says when it is up")


def need_up(what: str, *, reader: str | None = None) -> None:
    from . import readers
    target = reader if reader is not None else readers.default_reader("table")
    if readers.is_custom(target):
        return
    spec: str | None = None
    if target != "vlm":
        try:
            chosen = readers.parse_reader(target)
        except lib.DigaError:
            return
        if chosen is None:
            return
        spec = chosen[0]
    try:
        _n, cfg = readers.provider_cfg(spec)
    except lib.DigaError:
        return
    if cfg.get("relay") and live() is None:
        raise lib.DigaError(f"{what} refused before it starts anything: " + down_words())


UNIT_NAME = "dig-a-relay.service"


def unit_text(exe: list[str], home: Path, repo: Path) -> str:
    keys = sorted(key_names() | {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"})
    return "\n".join([
        "[Unit]", "Description=dig-a relay: the one way to the CSIC gateway (docs/readers.md)", "",
        "[Service]", f"ExecStart={' '.join(exe)} relay serve", f"WorkingDirectory={repo}", f"Environment=DIGA_HOME={home}",
        f"UnsetEnvironment={' '.join(keys)}", "Restart=always", "RestartSec=5", "",
        "[Install]", "WantedBy=default.target", ""])


def unit_dir() -> Path:
    return Path(os.environ.get("DIGA_SYSTEMD_DIR") or Path.home() / ".config" / "systemd" / "user")


def install(say=print, run=None, wait: float = 15.0) -> Path:
    import subprocess
    import sys
    run = run or (lambda argv: subprocess.run(argv, capture_output=True, text=True))
    repo = Path(__file__).resolve().parents[2]
    exe = Path(sys.executable).with_name("dig-a")
    argv = [str(exe)] if exe.is_file() else [sys.executable, "-m", "diga"]
    read_key(settings()["key_file"])
    text = unit_text(argv, lib.home(), repo)
    path = unit_dir() / UNIT_NAME
    changed = not path.is_file() or path.read_text(encoding="utf-8") != text
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    steps = [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", UNIT_NAME],
             ["systemctl", "--user", "restart" if changed else "start", UNIT_NAME]]
    for argv_ in steps:
        done = run(argv_)
        if getattr(done, "returncode", 0):
            raise lib.DigaError(f"`{' '.join(argv_)}` failed: {(getattr(done, 'stderr', '') or '').strip()[-300:]}")
    say(f"{'wrote' if changed else 'kept'} {path}; enabled and {'restarted' if changed else 'started'} {UNIT_NAME} (systemd --user, Restart=always)")
    t0 = time.time()
    while time.time() - t0 < wait:
        st = live(timeout=1.0)
        if st:
            say(f"relay up at {url()} (pid {st['pid']}): {st['limits']['per_minute']} requests a minute, {st['limits']['parallel']} in flight, "
                f"{st['limits']['tokens_per_minute']:,} tokens a minute")
            return path
        time.sleep(0.5)
    raise lib.DigaError(f"{UNIT_NAME} was started but nothing answers at {url()} after {wait:g} s: "
                         f"journalctl --user -u {UNIT_NAME} -n 30 says why")


def live(timeout: float = 3.0) -> dict | None:
    try:
        with urllib.request.urlopen(url() + "/relay/status", timeout=timeout) as resp:
            return json.load(resp)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def read_log(logdir: Path, since: float) -> list[dict]:
    out = []
    day = since
    files = []
    while day <= time.time() + 86400:
        f = Path(logdir) / f"log-{time.strftime('%Y%m%d', time.localtime(day))}.jsonl"
        if f not in files:
            files.append(f)
        day += 86400
    for f in files:
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and (rec.get("t") or 0) >= since:
                out.append(rec)
    return out


def summary(recs: list[dict]) -> list[dict]:
    by: dict[str, dict] = {}
    for r in recs:
        s = by.setdefault(r.get("run") or "?", {"run": r.get("run") or "?", "requests": 0, "sent": 0, "tokens": 0, "in": 0, "out": 0,
                                                "wait_max": 0.0, "wait_sum": 0.0, "refused": 0, "failed": 0, "models": Counter()})
        s["requests"] += 1
        if r.get("t_sent"):
            s["sent"] += 1
            s["tokens"] += int(r.get("tokens") or r.get("est") or 0)
            u = r.get("usage") or {}
            s["in"] += int(u.get("input_tokens") or 0)
            s["out"] += int(u.get("output_tokens") or 0)
        w = float(r.get("wait_s") or 0)
        s["wait_max"], s["wait_sum"] = max(s["wait_max"], w), s["wait_sum"] + w
        if r.get("outcome") == "refused":
            s["refused"] += 1
        elif r.get("outcome") not in ("ok", None):
            s["failed"] += 1
        if r.get("model"):
            s["models"][r["model"]] += 1
    return sorted(by.values(), key=lambda s: -s["sent"])


def report(minutes: list[int] = (10, 60), say=print) -> None:
    st = live()
    s = settings()
    if st:
        say(f"relay up at {url()} (pid {st['pid']}, since {time.strftime('%Y-%m-%d %H:%M', time.localtime(st['since']))}), "
            f"to {st['upstream']}")
        say("  now: " + st["describe"])
        g = st.get("gateway_said")
        if g:
            say(f"  the gateway said at {stamp(g['t'])}: {g.get('requests')} requests and {g.get('tokens') or 0:,} tokens left "
                f"(its limits {g.get('request_limit')} and {g.get('token_limit') or 0:,} a minute)")
        if st.get("caps"):
            say("  run caps: " + "; ".join(f"{r}: {c}" for r, c in st["caps"].items()))
    else:
        say(f"relay DOWN: nothing answers at {url()}. Start it: dig-a relay serve (docs/readers.md, \"The gateway relay\")")
    lim = (st or {}).get("limits") or s
    say(f"  limits{' it holds' if st else ''}: {lim['per_minute']} requests a minute, {lim['parallel']} in flight, {lim['tokens_per_minute']:,} tokens "
        f"a minute (readers.toml [vlm.{PROVIDER}]); a caller waits at most {lim['deadline_s']:g} s")
    now = time.time()
    recs = read_log(state_dir(), now - max(minutes) * 60)
    for m in minutes:
        part = [r for r in recs if r.get("t", 0) >= now - m * 60]
        sent = [r for r in part if r.get("t_sent")]
        say(f"last {m} min: {len(part)} requests, {len(sent)} sent on, {sum(int(r.get('tokens') or r.get('est') or 0) for r in sent):,} tokens"
            + (f"; gateway errors {sum(1 for r in part if str(r.get('outcome', '')).startswith('gateway '))}" if part else ""))
        for x in summary(part)[:15]:
            say(f"  {x['run'][:48]:48} {x['sent']:4} sent {x['tokens']:>12,} tok  wait mean {x['wait_sum'] / max(1, x['requests']):5.1f} s "
                f"max {x['wait_max']:5.0f} s" + (f"  refused {x['refused']}" if x["refused"] else "") + (f"  failed {x['failed']}" if x["failed"] else "")
                + ("  " + ", ".join(f"{k} x{v}" for k, v in x["models"].most_common(3)) if x["models"] else ""))


def key_from_env() -> tuple[str, str] | None:
    for k in settings()["key_env"]:
        if os.environ.get(k):
            return k, os.environ[k]
    return None
