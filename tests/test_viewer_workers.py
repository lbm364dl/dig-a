"""The viewer's worker processes end with their server (2026-11-25: 324 orphaned workers held 45 GB and a run was stopped)."""
import multiprocessing
import os
import subprocess
import sys
import textwrap
import time

from diga import viewer


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    with open(f"/proc/{pid}/stat") as f:
        return f.read().split(") ")[-1][0] != "Z"


def test_stop_workers_ends_the_pool_before_a_restart():
    viewer._POOL.clear()
    pool = viewer._review_pool()
    assert pool.submit(os.getpid).result() != os.getpid()
    kids = [k.pid for k in multiprocessing.active_children()]
    assert kids
    viewer._stop_workers()
    assert not any(_alive(k) for k in kids)
    assert viewer._POOL == []


def test_a_worker_ends_when_its_server_is_killed(tmp_path):
    code = textwrap.dedent("""
        import os, sys, time
        from diga import viewer
        if __name__ == "__main__":
            print(viewer._review_pool().submit(os.getpid).result(), flush=True)
            time.sleep(60)
    """)
    script = tmp_path / "srv.py"
    script.write_text(code)
    p = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    worker = int(p.stdout.readline())
    assert _alive(worker)
    p.kill()
    p.wait()
    for _ in range(40):
        if not _alive(worker):
            break
        time.sleep(0.25)
    assert not _alive(worker)
