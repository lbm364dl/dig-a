"""The CSIC gateway allows 60 requests a minute and wrote (2026-11-23) that dig-a went over: a limit per minute over every process."""
import time

from diga import lib


def test_the_minute_full_waits_until_its_oldest_start_is_a_minute_old(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    pm = lib.per_minute("vlm-test", 3, say=lambda s: None)
    for _ in range(3):
        pm.take()
    f = tmp_path / "vlm-test.minute"
    old = time.time() - 59.5                     # the oldest start nearly a minute ago: the fourth waits about half a second
    ts = f.read_text().split()
    f.write_text(" ".join([f"{old:.3f}"] + ts[1:]))
    t0 = time.time()
    pm.take()
    assert 0.2 < time.time() - t0 < 3
    assert len(f.read_text().split()) == 3       # a start older than a minute is forgotten


def test_each_retry_takes_its_turn(monkeypatch):
    from diga import readers
    import urllib.error
    calls, turns = [], []

    def fail(req, timeout=None):
        calls.append(1)
        if len(calls) < 2:
            raise urllib.error.HTTPError("u", 429, "busy", {}, None)
        raise urllib.error.HTTPError("u", 400, "bad", {}, None)
    monkeypatch.setattr(readers.urllib.request, "urlopen", fail)
    monkeypatch.setattr(readers, "RETRY_WAITS", (0, 0, 0))
    try:
        readers._post(object(), before=lambda: turns.append(1))
    except lib.DigaError:
        pass
    assert len(turns) == len(calls) == 2


def test_a_wall_time_limit_comes_before_a_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    pm = lib.per_minute("vlm-test", 1, say=lambda s: None)
    assert pm.take() is True
    assert pm.take(until=time.time() + 2) is False             # the minute is full for another ~60 s: no wait past the limit
