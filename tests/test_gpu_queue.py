"""R134: one fair queue for everything that uses the GPU (lib.device, words.gpu_lock, words.Worker).

On 2026-11-26 a step run of one book ran `dig-a ocr` over 530 pages in chunks of 20, each chunk holding the GPU lock for all its
pages (about 104 s), and four units of another book spent 39 to 50 of their 45 to 51 minutes waiting: the lock went to whoever
polled first ("N of M other waiters came first (not served in order)"). Measured on this machine before the change: a request of
9 s of work from another run waited 110 s behind one chunk. Here the same shapes, scaled down, with no model and no GPU: a batch
of 20 pages in one run and single requests arriving meanwhile from another. The real measurement is in docs/readers.md ("The one
GPU"): the requests waited 0 to 67 s out of order before, under 2 s each in order now."""
import json
import os
import re
import sys
import threading
import time

import pytest

from diga import filelock, lib, readers, words

PAGE = 0.06          # a page of the batch, in seconds (2.2 to 4.9 s for real)
QUANTUM = 0.15       # what a holder may be ahead of a waiting run before it gives way (10 s for real: two to four pages)


def dev(tmp_path, run, **kw):
    return lib.device(tmp_path / "gpu.lock", "the test device", say=kw.pop("say", lambda s: None), poll=0.005, run=run,
                      **{"quantum": QUANTUM, **kw})


def batch(d, pages, log, give_way=True, page=PAGE):
    """A batch as `words._paddle_batch` runs it: at each page boundary the device goes to a run that is owed it."""
    d.take()
    for p in range(pages):
        if give_way and d.wanted():
            d.give()
            d.take()
        log.append(("batch", p, time.time()))
        time.sleep(page)
    d.give()


def requests(tmp_path, run, n, every, work, waits, start):
    """Single requests of another run, one every `every` seconds: each one's wait for the device, in the order they were served."""
    def one(i):
        d = dev(tmp_path, run)
        t = time.time()
        d.take()
        waits.append((i, time.time() - t))
        time.sleep(work)
        d.give()
    ts = []
    start.wait()
    for i in range(n):
        time.sleep(every)
        t = threading.Thread(target=one, args=(i,))
        t.start()
        ts.append(t)
    for t in ts:
        t.join()


def run_together(tmp_path, give_way):
    log, waits, start = [], [], threading.Event()
    b = threading.Thread(target=batch, args=(dev(tmp_path, "book-a-read"), 20, log, give_way))
    r = threading.Thread(target=requests, args=(tmp_path, "book-b-unit", 5, 0.15, 0.02, waits, start))
    t0 = time.time()
    b.start()
    r.start()
    start.set()
    b.join()
    total = time.time() - t0
    r.join()
    return waits, total


def test_single_requests_of_another_run_wait_about_a_page_not_the_batch(tmp_path):
    held, total_held = run_together(tmp_path / "held", give_way=False)          # as before: the batch keeps the device to its end
    fair, total_fair = run_together(tmp_path / "fair", give_way=True)
    assert max(w for _i, w in held) > 8 * PAGE                                   # the first request waited for most of the batch
    assert max(w for _i, w in fair) < 2 * PAGE + 0.1, fair                       # now: at most about a page (and the looks in between)
    assert [i for i, _w in fair] == sorted(i for i, _w in fair)                  # served in the order they came
    assert total_fair < total_held + 5 * 0.02 + 0.5                              # the batch pays the requests' own time, little more


def test_the_run_that_had_the_device_least_goes_first_and_within_a_run_the_first_to_come(tmp_path):
    d0 = dev(tmp_path, "holder").take()
    order, ts = [], []

    def one(run, tag):
        d = dev(tmp_path, run)
        d.take()
        order.append(tag)
        time.sleep(0.03)
        d.give()
    # run "busy" had the device for a while just now; "new" had not: its two requests go first although they came later, in order
    lib.device(tmp_path / "gpu.lock", "x", run="busy")._record(time.time() - 5, time.time() - 1)
    for run, tag in (("busy", "busy-1"), ("busy", "busy-2"), ("new", "new-1"), ("new", "new-2")):
        t = threading.Thread(target=one, args=(run, tag))
        t.start()
        ts.append(t)
        time.sleep(0.05)
    d0.give()
    for t in ts:
        t.join()
    assert order[0] == "new-1" and order.index("new-1") < order.index("new-2") and order.index("busy-1") < order.index("busy-2"), order
    assert order.index("new-2") < order.index("busy-2")


def test_two_runs_that_both_wait_get_equal_time_whatever_the_length_of_their_turns(tmp_path):
    """One run in long turns that cannot be cut (a local reader: a minute a page), one a batch of short pages (words: 4 s a page), both
    always wanting the device: about half its time each, not a share by the number of turns (one page for each reading)."""
    got, stop = {"long": 0.0, "short": 0.0}, time.time() + 2.5

    def reader():
        d = dev(tmp_path, "long", window=1.0, quantum=0.05)
        while time.time() < stop:
            d.take()
            time.sleep(0.2)
            d.give()
            got["long"] += 0.2 if time.time() > stop - 2.0 else 0

    def pages():
        d = dev(tmp_path, "short", window=1.0, quantum=0.05).take()
        while time.time() < stop:
            if d.wanted():              # between two pages: only when the other run is owed the device
                d.give()
                d.take()
            time.sleep(0.02)
            got["short"] += 0.02 if time.time() > stop - 2.0 else 0
        d.give()
    ts = [threading.Thread(target=f) for f in (reader, pages)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    share = got["short"] / (got["short"] + got["long"])
    assert 0.3 < share < 0.7, got
    assert got["short"] + got["long"] > 0.75 * 2.0                              # and the device was in use nearly all the time


def test_two_batches_at_once_change_places_every_quantum_not_at_every_page(tmp_path):
    """Giving the device up costs a model start (2.2 to 3.5 s measured, about a page of words): two runs that both read a batch do
    not change places at every page, each paying a start for every page, but when one is a quantum ahead of the other."""
    logs = {"a": [], "b": []}

    def one(run, quantum):
        d = dev(tmp_path / f"q{quantum}", run, quantum=quantum).take()
        gave = 0
        for p in range(20):
            if d.wanted():
                d.give()
                gave += 1
                d.take()
            time.sleep(0.03)
        d.give()
        logs[run].append(gave)
    for quantum in (0.0, 0.15):
        ts = [threading.Thread(target=one, args=(r, quantum)) for r in ("a", "b")]
        [t.start() for t in ts]
        [t.join() for t in ts]
    every_page, by_quantum = logs["a"][0] + logs["b"][0], logs["a"][1] + logs["b"][1]
    assert every_page >= 20 and 1 <= by_quantum <= 10, (every_page, by_quantum)


def test_a_waiter_that_is_gone_or_stopped_does_not_block(tmp_path):
    q = tmp_path / "gpu.lock.queue"
    q.mkdir(parents=True)
    dead = q / "ghost~999999999~1~1"                                            # its process is gone: the file is removed
    dead.write_text(f"ghost\n{time.time() - 100:.6f}")
    stopped = q / f"stuck~{os.getpid()}~1~2"                                    # a live process that stopped looking long ago
    stopped.write_text(f"stuck\n{time.time() - 100:.6f}")
    os.utime(stopped, (time.time() - 60, time.time() - 60))
    said = []
    t = time.time()
    with dev(tmp_path, "me", say=said.append, after=0.05):
        pass
    assert time.time() - t < 1 and said == [] and not dead.exists()


def test_the_device_is_never_free_while_a_request_waits(tmp_path):
    """Three runs, each asking again as soon as it is served: from the first take to the last give the device is held nearly all
    the time (the gaps are the waiters' looks, a few milliseconds each)."""
    holds, lock = [], threading.Lock()

    def user(run, turn, n):
        d = dev(tmp_path, run)
        for _ in range(n):
            d.take()
            a = time.time()
            time.sleep(turn)
            b = time.time()
            d.give()
            with lock:
                holds.append((a, b))
    ts = [threading.Thread(target=user, args=a) for a in (("a", 0.05, 8), ("b", 0.03, 8), ("c", 0.04, 8))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    holds.sort()
    assert all(b0 <= a1 + 1e-6 for (_a0, b0), (a1, _b1) in zip(holds, holds[1:]))        # one at a time
    busy, span = sum(b - a for a, b in holds), holds[-1][1] - holds[0][0]
    assert busy > 0.8 * span, (busy, span)


def test_the_wait_says_who_holds_the_device_and_the_order_of_the_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_BY", "agent A")
    d0 = lib.device(tmp_path / "gpu.lock", "the test device", run="run-holder", note="page OCR of 20 pages").take()
    said, done = [], []

    def other():
        with dev(tmp_path, "run-first", say=lambda s: None):
            done.append("first")
    t = threading.Thread(target=other)
    t.start()
    time.sleep(0.1)
    threading.Timer(0.5, d0.give).start()
    with dev(tmp_path, "run-me", say=said.append, after=0.05, every=0.2):
        done.append("me")
    t.join()
    assert said[0].startswith("waiting for the test device; held by pid") and "agent A" in said[0]
    assert "[run run-holder]: page OCR of 20 pages" in said[0]
    assert "2 runs wait, served in this order" in said[0] and said[0].index("run run-first (since") < said[0].index("this run (since")
    assert said[-1].startswith("got the test device after") and done == ["first", "me"]
    assert (tmp_path / "gpu.lock.holder").read_text() == "" and not list((tmp_path / "gpu.lock.queue").iterdir())


def test_another_program_that_holds_the_lock_file_keeps_dig_a_out_and_is_kept_out(tmp_path, monkeypatch):
    """whep-extract takes the same file with a plain flock: a dig-a user waits for it, and while dig-a uses the device the file is held."""
    lock = tmp_path / "gpu.lock"
    monkeypatch.setenv("DIGA_GPU_LOCK", str(lock))
    fd = os.open(lock, os.O_RDWR | os.O_CREAT)
    filelock.lock(fd)
    threading.Timer(0.3, lambda: filelock.unlock(fd)).start()
    said, t = [], time.time()
    with words.gpu_lock(said.append, poll=0.01, after=0.05):
        assert time.time() - t >= 0.25
        with pytest.raises(OSError):
            filelock.lock(fd, blocking=False)
    filelock.lock(fd, blocking=False)                                           # given up: the other program can take it
    os.close(fd)
    assert "another model (not dig-a)" in said[0] and "nobody else waits" in said[0]


def test_a_local_reader_waits_in_the_same_queue_as_the_page_ocr(tmp_path, monkeypatch):
    lock = tmp_path / "gpu.lock"
    monkeypatch.setenv("DIGA_GPU_LOCK", str(lock))
    r = readers.device_of("paddle-vl", {"lock": str(lock), "command": ["x"]}, "book/p3")
    g = words.gpu_lock()
    assert r.path == g.path and readers.device_of("textual", {"command": ["x"]}) is None
    g.take()
    try:
        assert "reader paddle-vl" not in (tmp_path / "gpu.lock.holder").read_text()
        got = []
        t = threading.Thread(target=lambda: (r.take(), got.append(1), r.give()))
        t.start()
        time.sleep(0.2)
        assert got == [] and g.waited()                                         # the reader waits behind the holder, and the holder sees it
    finally:
        g.give()
    t.join(5)
    assert got == [1]


# ---- the worker: a model on the device only in its run's turn ---------------------------------------------------------------------

FAKE = r'''
import json, os, sys, time
log = sys.argv[1]
def say(what):
    with open(log, "a") as f:
        f.write(f"{what} {time.time():.4f} {os.getpid()}\n")
if os.environ.get("DIGA_WORKER_WAIT") == "1":
    print(json.dumps({"imported": True}), flush=True)
    if not sys.stdin.readline():
        sys.exit(0)
say("load")
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    job = json.loads(line)
    time.sleep(job.get("sleep", 0))
    if "out" in job:
        with open(job["out"], "w") as f:
            json.dump({"tokens": [], "regions": [], "sec": 0.0}, f)
    print(json.dumps({"done": job.get("n"), "crops": [[] for _ in job.get("crops", [])]}), flush=True)
say("unload")
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script, log = tmp_path / "fake_worker.py", tmp_path / "models.log"
    script.write_text(FAKE)
    log.write_text("")
    monkeypatch.setenv("DIGA_GPU_LOCK", str(tmp_path / "gpu.lock"))
    monkeypatch.setenv("DIGA_PADDLE_DEVICE", "gpu")

    def worker(run, **kw):
        return words.Worker([sys.executable, script, log], say=lambda s: None,
                            device=words.gpu_lock(lambda s: None, poll=0.005, run=run, quantum=QUANTUM), **kw)
    worker.log, worker.script = log, script
    return worker


def loads(log):
    """[(loaded at, unloaded at)] of every model start in the log, in order."""
    by, out = {}, []
    for line in log.read_text().splitlines():
        what, t, pid = line.split()
        if what == "load":
            by[pid] = float(t)
        else:
            out.append((by.pop(pid), float(t)))
    assert not by
    return sorted(out)


def test_a_command_with_many_requests_pays_one_model_start_while_nobody_else_waits(fake):
    w = fake("unit")
    for n in range(5):
        assert json.loads(w.ask(json.dumps({"n": n})))["done"] == n
        time.sleep(0.1)                 # busy on the CPU in between: the model stays, nobody waits for the device
    w.close()
    assert w.starts == 1 and len(loads(fake.log)) == 1 and w.gave == 0


def test_an_idle_worker_gives_the_device_up_as_soon_as_anyone_waits(fake, monkeypatch):
    monkeypatch.setattr(words.Worker, "IDLE", 0.1)
    w = fake("unit-a")
    w.ask(json.dumps({"n": 0}))
    other = words.gpu_lock(lambda s: None, poll=0.005, run="unit-b")
    t = time.time()
    other.take()                        # unit-a sits idle between two requests: unit-b has the device in well under a second
    waited = time.time() - t
    time.sleep(0.05)
    other.give()
    assert waited < 1.0 and not w.loaded
    assert json.loads(w.ask(json.dumps({"n": 1})))["done"] == 1                  # the next request takes a turn and starts the model again
    w.close()
    assert w.starts == 2
    ls = loads(fake.log)
    assert len(ls) == 2 and ls[0][1] <= ls[1][0]                                # never two models at once


def test_a_batch_of_pages_gives_the_gpu_to_another_run_between_two_pages(fake, tmp_path, monkeypatch):
    """`words._paddle_batch` (the page OCR and the layout) with 20 pages, and another run's single requests meanwhile: each waits at
    most about a page and a model stop, and the batch's model is off the device whenever the other's is on it."""
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / "book.pdf")
    monkeypatch.setattr(lib, "cache_dir", lambda slug: tmp_path)
    monkeypatch.setattr(words, "_render", lambda blob, p, png, dpi, gray=False: png.write_text("page"))
    monkeypatch.setattr(words, "_paddle_python", lambda: sys.executable)
    monkeypatch.setattr(words, "WORKER", fake.script)
    monkeypatch.setenv("DIGA_RUN", "book-a-read")
    monkeypatch.setattr(lib.device, "QUANTUM", QUANTUM)
    real = words.Worker.send
    monkeypatch.setattr(words.Worker, "send", lambda self, line: real(self, json.dumps({"sleep": PAGE, **json.loads(line)})))    # a page takes PAGE
    done, said, waits = [], [], []

    def other():
        time.sleep(3 * PAGE)
        for i in range(3):
            w = fake("book-b-unit")
            t = time.time()
            w.ask(json.dumps({"n": i, "sleep": 0.02}))
            waits.append(time.time() - t)
            w.close()
            time.sleep(2 * PAGE)
    t = threading.Thread(target=other)
    t.start()
    words._paddle_batch("book", list(range(1, 21)), str(fake.log), [], 200, lambda p, res: done.append(p), said.append)
    t.join()
    assert done == list(range(1, 21))
    ls = loads(fake.log)
    assert all(b0 <= a1 for (_a0, b0), (a1, _b1) in zip(ls, ls[1:])), ls         # one model on the device at a time
    assert len(ls) >= 5                                                          # the batch started again after the requests it gave way to
    assert max(waits) < 2.0, waits                                               # a page, a stop and a start of this toy worker: not the batch
    assert said and re.search(r"the GPU was given up [23] times between pages to another run that was owed it", said[-1]), said


def test_character_confidence_asks_for_its_crops_some_at_a_time_and_gives_way_between(fake, tmp_path, monkeypatch):
    """`charconf.read` (PaddleOCR-VL on every figure cell of a page: one process held the lock for all of them): the crops go CHUNK at
    a time to one worker, the model loaded once while nobody is owed the GPU, and another run's request gets in between two requests."""
    from diga import charconf
    script = tmp_path / "fake_chars.py"
    script.write_text(FAKE.replace('print(json.dumps({"done": job.get("n"), "crops": [[] for _ in job.get("crops", [])]}), flush=True)',
                                   'time.sleep(0.05); print(json.dumps({"readings": [{"text": os.path.basename(p), "tokens": []} for p in job]}), flush=True)')
                      .replace('time.sleep(job.get("sleep", 0))', "pass").replace('if "out" in job:', "if False:"))
    monkeypatch.setattr(charconf, "WORKER", fake.log)                           # the fake takes its log where the real one takes the model
    monkeypatch.setattr(charconf, "python", lambda: sys.executable)
    monkeypatch.setattr(charconf, "missing", lambda: None)
    monkeypatch.setattr(charconf, "_png", lambda slug, page, crop, path: path.write_text("crop"))
    monkeypatch.setattr(charconf, "_cache", lambda slug, page: tmp_path / "chars.json")
    monkeypatch.setattr(charconf, "CHUNK", 4)
    monkeypatch.setattr(lib.device, "QUANTUM", 0.1)
    monkeypatch.setenv("DIGA_RUN", "unit-a")
    real = words.Worker.__init__
    monkeypatch.setattr(words.Worker, "__init__", lambda self, argv, *a, **k: real(self, [sys.executable, script, fake.log], *a, **k))
    crops = [[10.0 * i, 10.0, 10.0 * i + 8, 14.0] for i in range(18)]
    got = charconf.read("book", 3, crops)
    assert [g["text"] for g in got] == [f"c{i:04d}.png" for i in range(18)] and len(loads(fake.log)) == 1     # 5 requests, one model start
    fake.log.write_text("")
    (tmp_path / "chars.json").unlink()
    waited = []

    def other():
        time.sleep(0.12)
        d = words.gpu_lock(lambda s: None, poll=0.005, run="unit-b")
        t = time.time()
        d.take()
        waited.append(time.time() - t)
        time.sleep(0.03)
        d.give()
    t = threading.Thread(target=other)
    t.start()
    again = charconf.read("book", 3, crops)
    t.join()
    assert again == got and waited[0] < 1.0 and len(loads(fake.log)) == 2       # given up between two requests, then started again
    assert charconf.read("book", 3, crops) == got and len(loads(fake.log)) == 2  # kept: a second ask costs nothing
