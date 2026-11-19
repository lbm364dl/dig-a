"""`dig-a over SCRIPT`: each(el, st) over every element, in parallel; numbers summed per book."""
import json

from diga import cli, over
from test_runner import book  # noqa: F401  (fixture)


def test_each_runs_over_every_table_and_numbers_are_summed(book, tmp_path, capsys):
    s = tmp_path / "m.py"
    s.write_text("def each(el, st):\n    if el.ref.page == 2:\n        raise ValueError('no')\n    return {'rows': len(st['rows']), 'big': [r for r in st['rows']]}\n", encoding="utf-8")
    res, info = over.run(str(s), workers=2)
    assert info["elements"] == 2 and dict(res)["book/p1/t7"]["rows"] == 2 and "ValueError" in dict(res)["book/p2/t8"]["error"]
    assert over.totals(res)["book"] == {"elements": 2, "rows": 2, "big": 2, "error": 1}
    assert cli.main(["over", str(s), "--workers", "1"]) == 0
    assert "2 elements" in capsys.readouterr().out
    assert json.loads((tmp_path / "m.results.jsonl").read_text(encoding="utf-8").splitlines()[0])["ref"] == "book/p1/t7"


def test_slots_let_only_n_in_at_a_time(tmp_path, monkeypatch):
    import threading, time
    from diga import lib
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    inside, peak = [0], [0]
    def work():
        with lib.slots("svc", 2, poll=0.01):
            inside[0] += 1; peak[0] = max(peak[0], inside[0]); time.sleep(0.05); inside[0] -= 1
    ts = [threading.Thread(target=work) for _ in range(7)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] == 2


def test_a_wait_for_a_slot_is_said_with_its_holder(tmp_path, monkeypatch):
    """c018/c073: a read waited 451 s and a pin 10-60 minutes with nothing said. Now the wait is said, with who holds the slot."""
    import threading, time
    from diga import lib
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    monkeypatch.setenv("FOLIO_BY", "agent A")
    said, go = [], threading.Event()
    def hold():
        with lib.slots("svc", 1, poll=0.01):
            go.set(); time.sleep(0.3)
    t = threading.Thread(target=hold); t.start(); go.wait()
    with lib.slots("svc", 1, poll=0.01, say=said.append, after=0.05, every=0.1):
        pass
    t.join()
    assert said[0].startswith("waiting for a slot of svc (all 1 taken); held by pid") and "agent A" in said[0]
    assert "nobody else waits" in said[0] and said[-1].startswith("got a slot of svc") and len(said) >= 3
    assert not list((tmp_path / "svc.waiting").glob("*"))          # the waiter's file is gone once it got the slot
    said.clear()
    with lib.slots("svc", 1, poll=0.01, say=said.append, after=0.05):   # no wait: nothing said
        pass
    assert said == [] and (tmp_path / "svc" / "0.lock").read_text(encoding="utf-8") == ""


def test_the_gpu_lock_says_who_holds_it(tmp_path, monkeypatch):
    import os, threading, time
    from diga import filelock
    from diga import words
    lock = tmp_path / "gpu.lock"
    monkeypatch.setenv("FOLIO_GPU_LOCK", str(lock))
    fd = os.open(lock, os.O_RDWR | os.O_CREAT)
    filelock.lock(fd)           # another program holds it and writes nothing beside it
    threading.Timer(0.3, lambda: filelock.unlock(fd)).start()
    said = []
    with words.gpu_lock(said.append, poll=0.02, after=0.05):
        assert "pid" in (tmp_path / "gpu.lock.holder").read_text(encoding="utf-8")
    os.close(fd)
    assert said[0].startswith("waiting for the GPU lock") and "another model (not dig-a)" in said[0] and said[-1].startswith("got the GPU lock")
    assert (tmp_path / "gpu.lock.holder").read_text(encoding="utf-8") == ""
