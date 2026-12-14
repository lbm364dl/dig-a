"""judge 20261124T175035-judge-d56f: runner.run_wave runs units' checks in threads; two recordings at once could clear each other's
module caches and swap sys.stdout, keeping a stale result. Recordings in one process now run one at a time."""
import threading
import time

from diga import track


def test_two_threads_never_record_at_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_MEMO", "1")
    monkeypatch.setattr(track, "enabled", lambda: True)
    monkeypatch.setattr(track, "_entry_path", lambda slug, kind, key: tmp_path / f"{slug}-{kind}-{key}.memo")
    inside, most, out = [0], [0], {}

    def work(k):
        def compute():
            inside[0] += 1
            most[0] = max(most[0], inside[0])
            time.sleep(0.05)
            inside[0] -= 1
            return k * 2
        out[k] = track.cached("book", "check", k, compute)

    ts = [threading.Thread(target=work, args=(k,)) for k in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == {0: 0, 1: 2, 2: 4, 3: 6}
    assert most[0] == 1
