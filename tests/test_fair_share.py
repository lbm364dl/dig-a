"""Runs that share the model service's budget get fair shares of it (lib.fair_turn in lib.slots and lib.per_minute): three units and
their reviews read at once on 2026-11-23, each `crossread --parallel 6`, on the CSIC gateway's 50 requests a minute and 12 calls at
a time; whoever polled first took the turn, so the run with more threads took most of them. Measured here on a simulation of the
two gates and on the real per-minute gate with a short window, without spending calls on the gateway."""
import random
import threading
import time

from diga import lib


def simulate(threads: dict, fair: bool, per_minute=50, parallel=12, minutes=20, seed=1, tick=0.25, dur=(5, 40)):
    """Every thread of every run asks again as soon as its call ends (a call lasts 5 to 40 s). Each tick the waiting threads try in
    random order (the order processes wake up in); a thread takes a turn when a slot is free and the minute has room, and, when `fair`,
    when fair_turn gives it one over the other runs waiting. Returns ({run: calls started}, calls a minute)."""
    rng = random.Random(seed)
    busy_until = {(r, i): 0.0 for r, n in threads.items() for i in range(n)}
    starts: list[tuple[float, str]] = []
    holding: dict = {}
    t = 0.0
    while t < minutes * 60:
        recent = [(s, r) for s, r in starts if t - s < 60]
        holding = {k: v for k, v in holding.items() if v > t}
        waiting = [k for k, until in busy_until.items() if until <= t]
        rng.shuffle(waiting)
        for k in waiting:
            run = k[0]
            if len(recent) >= per_minute or len(holding) >= parallel:
                break
            if fair:          # as the gates do: (what the run uses, since when it waits), against the other runs waiting
                others: dict = {}
                for w in waiting:
                    if w[0] != run and busy_until[w] <= t:
                        others[w[0]] = min(others.get(w[0], busy_until[w]), busy_until[w])
                used = {}
                for _s, r in recent:
                    used[r] = used.get(r, 0) + 1
                held = {}
                for (r, _i) in holding:
                    held[r] = held.get(r, 0) + 1
                since = busy_until[k]
                if not lib.fair_turn(per_minute, per_minute - len(recent), (used.get(run, 0), since), [(used.get(o, 0), s) for o, s in others.items()]):
                    continue
                if not lib.fair_turn(parallel, parallel - len(holding), (held.get(run, 0), since), [(held.get(o, 0), s) for o, s in others.items()]):
                    continue
            d = rng.uniform(*dur)
            busy_until[k] = t + d
            holding[k] = t + d
            starts.append((t, run))
            recent.append((t, run))
        t += tick
    got = {r: sum(1 for _s, x in starts if x == r) for r in threads}
    return got, len(starts) / minutes


def test_simulated_three_runs_get_fair_shares_and_the_budget_is_used():
    threads = {"unit-a+review": 18, "unit-b": 6, "unit-c": 6}
    unfair, rate_u = simulate(threads, fair=False)
    fair, rate_f = simulate(threads, fair=True)
    share_u = {r: n / sum(unfair.values()) for r, n in unfair.items()}
    share_f = {r: n / sum(fair.values()) for r, n in fair.items()}
    # before: the run with 18 threads took about 60% (18 of 30 threads), the others a fifth each
    assert share_u["unit-a+review"] > 0.5
    # after: each run about a third, and the gates still give as many calls a minute as before
    assert all(abs(s - 1 / 3) < 0.05 for s in share_f.values()), share_f
    assert rate_f >= 0.97 * rate_u


def test_simulated_a_lone_run_still_uses_everything():
    alone, rate_alone = simulate({"only": 30}, fair=True)
    _, rate_free = simulate({"only": 30}, fair=False)
    assert rate_alone == rate_free


def test_simulated_a_small_run_is_not_held_back_by_a_big_one():
    fair, _ = simulate({"big": 24, "small": 2}, fair=True)
    unfair, _ = simulate({"big": 24, "small": 2}, fair=False)
    # the small run is limited by its own two threads, not by the big one's: it gets at least what it got before
    assert fair["small"] >= unfair["small"]


def test_fair_turn():
    assert lib.fair_turn(12, 1, (0, 1.0), [])
    assert not lib.fair_turn(12, 0, (0, 1.0), [])
    assert not lib.fair_turn(12, 1, (5, 1.0), [(3, 2.0)])        # the other run, using less, is owed the free one
    assert lib.fair_turn(12, 3, (5, 1.0), [(3, 2.0)])            # what its share leaves goes to anyone
    assert lib.fair_turn(12, 1, (3, 1.0), [(3, 2.0)])            # as much, waited longer
    assert not lib.fair_turn(12, 1, (3, 2.0), [(3, 1.0)])
    # all 12 free at once (the window turned over): a run takes its share of 4, not all its threads' worth
    assert lib.fair_turn(12, 9, (3, 1.0), [(0, 2.0), (0, 3.0)])
    assert not lib.fair_turn(12, 8, (4, 1.0), [(0, 2.0), (0, 3.0)])


def test_real_per_minute_gate_shares_between_runs(tmp_path, monkeypatch):
    """The gate itself, with a window of a second and 12 turns in it: a run with 9 threads and two with 3 each; the turns of seconds
    1 to 4 are counted (the first second is everyone's rush at the start)."""
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    got = {"a": 0, "b": 0, "c": 0}
    lock = threading.Lock()
    t0 = time.time()

    def worker(run):
        pm = lib.per_minute("svc", 12, say=lambda s: None, window=1.0)
        while time.time() < t0 + 4:
            pm.take(run=run)
            if t0 + 1 <= time.time() < t0 + 4:
                with lock:
                    got[run] += 1
    ts = [threading.Thread(target=worker, args=(r,)) for r, n in (("a", 9), ("b", 3), ("c", 3)) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    total = sum(got.values())
    assert 30 <= total <= 40, got                   # 12 a second for 3 s, never more
    assert all(n >= 0.27 * total for n in got.values()), got


def test_simulated_short_calls_meet_the_minute_and_share_it():
    """Short calls (3 to 10 s): the 50 a minute binds, not the 12 at a time; still each run a third, and 50 a minute in all."""
    threads = {"unit-a+review": 18, "unit-b": 6, "unit-c": 6}
    fair, rate = simulate(threads, fair=True, dur=(3, 10))
    unfair, rate_u = simulate(threads, fair=False, dur=(3, 10))
    assert rate >= 0.97 * rate_u and rate >= 48
    assert all(abs(n / sum(fair.values()) - 1 / 3) < 0.05 for n in fair.values()), fair


def test_within_a_run_the_slots_go_in_the_order_they_were_asked_for(tmp_path, monkeypatch):
    """2026-11-26, fao-crops-1953 t07-08 (`crossread --parallel 10` on its share of the gateway's 12 slots): the thread that had
    waited longest ('0 of 12 other waiters came first') got its slot after 127 s while later threads of its run got theirs after 3
    and 11 s: among a run's own waiters whoever looked first took the slot. Now the one that asked first."""
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    got, ts = [], []
    first = lib.slots("svc", 1, poll=0.01, say=lambda s: None, run="unit")
    first.__enter__()

    def one(k):
        with lib.slots("svc", 1, poll=0.005 * (6 - k), say=lambda s: None, run="unit"):      # the later it asks, the more often it looks
            got.append(k)
            time.sleep(0.02)
    for k in range(5):
        t = threading.Thread(target=one, args=(k,))
        t.start()
        ts.append(t)
        time.sleep(0.04)
    first.__exit__()
    for t in ts:
        t.join(10)
    assert got == [0, 1, 2, 3, 4]
    assert not list((tmp_path / "svc.queue").iterdir())


def test_a_run_s_order_does_not_wait_for_another_run_or_a_waiter_that_is_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    q = tmp_path / "svc.queue"
    q.mkdir()
    (q / "unit~999999999~1~1").write_text(f"unit\n{time.time() - 50:.6f}")         # an earlier waiter of this run whose process is gone
    (q / f"other~{__import__('os').getpid()}~1~2").write_text("")               # another run's, being written this instant
    t = time.time()
    with lib.slots("svc", 2, poll=0.01, say=lambda s: None, run="unit"):
        pass
    assert time.time() - t < 1


def test_a_stopped_earlier_waiter_of_a_run_does_not_keep_its_later_ones_from_a_free_slot(tmp_path, monkeypatch):
    """Judge 20261126T171801-judge-7a48: the order within a run looked only at whether an earlier waiter's process was there. With a
    holder of another run, a first waiter of run A stopped (SIGSTOP) and a second waiter of run A, the second got its slot only when
    the first was resumed (12.8 s; the slot was free from 3 s). Now every waiter says at each look that it still waits, and one
    silent for STALE seconds is passed over, as on the GPU's queue (lib.device); resumed, it takes its slot after."""
    import os
    import signal
    import subprocess
    import sys
    if not hasattr(signal, "SIGSTOP"):
        return
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    monkeypatch.setattr(lib.slots, "STALE", 0.6)
    holder = lib.slots("svc", 1, poll=0.01, say=lambda s: None, run="other-run")
    holder.__enter__()
    code = ("import sys, time\nfrom diga import lib\n"
            "with lib.slots('svc', 1, poll=0.02, say=lambda s: None, run='unit'):\n    print('first got it', flush=True)\n")
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(lib.__file__)), "DIGA_SLOTS": str(tmp_path)}
    first = subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True)
    try:
        q = tmp_path / "svc.queue"
        t = time.time()
        while not (q.is_dir() and any(f.name.startswith("unit~") for f in q.iterdir())) and time.time() - t < 20:
            time.sleep(0.02)
        assert any(f.name.startswith("unit~") for f in q.iterdir())            # the run's first waiter waits
        os.kill(first.pid, signal.SIGSTOP)
        got = []

        def second():
            with lib.slots("svc", 1, poll=0.01, say=lambda s: None, run="unit"):
                got.append(time.time())
                time.sleep(0.05)
        th = threading.Thread(target=second)
        th.start()
        time.sleep(0.2)
        freed = time.time()
        holder.__exit__()
        th.join(10)
        assert got and got[0] - freed < 3.0, got                                # not held back by the stopped one (12.8 s before)
        assert first.poll() is None                                             # which is still stopped, its place kept
    finally:
        os.kill(first.pid, signal.SIGCONT)
    assert first.stdout.readline().strip() == "first got it" and first.wait(10) == 0
    assert not list(q.iterdir())


def test_a_waiter_that_still_looks_keeps_its_place_in_its_run(tmp_path, monkeypatch):
    """The stale guard passes over only a waiter that stopped looking: one that waits long, and says so at each look, is still
    served before the later ones of its run."""
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    monkeypatch.setattr(lib.slots, "STALE", 0.2)
    holder = lib.slots("svc", 1, poll=0.01, say=lambda s: None, run="other-run")
    holder.__enter__()
    got, ts = [], []

    def one(k):
        with lib.slots("svc", 1, poll=0.01 * (3 - k), say=lambda s: None, run="unit"):
            got.append(k)
            time.sleep(0.02)
    for k in range(3):
        t = threading.Thread(target=one, args=(k,))
        t.start()
        ts.append(t)
        time.sleep(0.05)
    time.sleep(0.6)                                                             # three times STALE: all of them still look
    holder.__exit__()
    for t in ts:
        t.join(10)
    assert got == [0, 1, 2]
