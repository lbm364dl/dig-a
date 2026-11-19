"""A process-alive probe that works on Windows: os.kill(pid, 0) there is not a probe (0 is CTRL_C_EVENT: WinError 87 for every pid),
so the runner read its own live harness run as dead and refused every command that changes a book."""
import os
import subprocess
import sys

from diga import lib, runner, settling


def test_alive_for_self_and_dead_for_an_ended_child():
    assert lib._alive(os.getpid())
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not lib._alive(p.pid)


def test_the_runner_and_settling_use_the_same_probe():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert runner._alive(p.pid) and settling._process_alive(p.pid)
        assert not runner._alive("not-a-pid") and not runner._alive(None) and not settling._process_alive(None)
    finally:
        p.kill()
        p.wait()
    assert not runner._alive(p.pid) and not settling._process_alive(p.pid)


def test_a_live_pid_is_not_sent_a_signal_on_windows():
    """The probe must not call os.kill at all on Windows (it would send Ctrl+C to a process group)."""
    if sys.platform != "win32":
        return
    real = os.kill
    os.kill = lambda *a, **k: (_ for _ in ()).throw(AssertionError("os.kill called"))
    try:
        assert lib._alive(os.getpid())
    finally:
        os.kill = real
