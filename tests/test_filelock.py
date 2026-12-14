"""diga.filelock: whole-file locks on POSIX (fcntl) and Windows (msvcrt), with the semantics the callers rely on."""
import os
import subprocess
import sys
import textwrap

from diga import filelock


def test_lock_unlock_same_process(tmp_path):
    p = tmp_path / "a.lock"
    with open(p, "a+", encoding="utf-8") as f:
        filelock.lock(f)
        f.seek(0)
        f.truncate()
        f.write("holder\n")
        f.flush()
        filelock.unlock(f)
    assert p.read_text(encoding="utf-8") == "holder\n"      # the lock never moves or wipes the content


def test_nonblocking_refused_while_another_process_holds_it(tmp_path):
    p = tmp_path / "b.lock"
    holder = textwrap.dedent(f"""
        import sys, time
        from diga import filelock
        f = open({str(p)!r}, "a+", encoding="utf-8")
        filelock.lock(f, blocking=False)
        f.seek(0); f.truncate(); f.write("other run"); f.flush()
        print("held", flush=True)
        time.sleep(float(sys.argv[1]))
        filelock.unlock(f); f.close()
    """)
    proc = subprocess.Popen([sys.executable, "-c", holder, "3"], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "held"
        with open(p, "a+", encoding="utf-8") as f:
            try:
                filelock.lock(f, blocking=False)
            except OSError:
                pass
            else:
                raise AssertionError("a non-blocking lock was granted while another process held the file")
            f.seek(0)
            assert f.read().strip() == "other run"            # the holder's line can still be read (what `locked` does)
    finally:
        proc.wait(timeout=30)
    with open(p, "a+", encoding="utf-8") as f:                 # released with the other process: granted now
        filelock.lock(f, blocking=False)
        filelock.unlock(f)


def test_descriptor_and_file_object_both_work(tmp_path):
    p = tmp_path / "c.lock"
    fd = os.open(p, os.O_RDWR | os.O_CREAT)
    try:
        filelock.lock(fd, blocking=False)
        filelock.unlock(fd)
    finally:
        os.close(fd)
