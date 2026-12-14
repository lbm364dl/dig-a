"""A result kept by what it read (diga.track): given again while every library file and folder it read is as it was, computed again
when one changes, appears or goes; never kept when it wrote to the library or ran a program whose reads are unknown. `harness status`
and `harness improve` checked every accepted unit from scratch on every call (600-900 s on tabgencom and Indisch)."""
import json
import os
import subprocess
import sys

import pytest

from diga import lib, track


@pytest.fixture
def book(tmp_path, monkeypatch):
    home = tmp_path / "library"
    (home / "sources" / "bk" / "pages" / "0001").mkdir(parents=True)
    (home / "sources" / "bk" / "source.json").write_text(json.dumps({"slug": "bk", "pdf_pages": 1, "text_layer": False}))
    monkeypatch.setenv("DIGA_HOME", str(home))
    monkeypatch.delenv("DIGA_MEMO", raising=False)
    return home / "sources" / "bk"


def counter(fn):
    calls = []

    def compute():
        calls.append(1)
        return fn()
    return compute, calls


def test_kept_while_unchanged_and_again_when_a_file_changes(book):
    f = book / "pages" / "0001" / "a.txt"
    f.write_text("one")
    compute, calls = counter(lambda: f.read_text().upper())
    assert track.cached("bk", "t", "k", compute) == "ONE"
    assert track.cached("bk", "t", "k", compute) == "ONE"
    assert len(calls) == 1
    f.write_text("two!")
    assert track.cached("bk", "t", "k", compute) == "TWO!"
    assert len(calls) == 2
    assert track.cached("bk", "t", "other key", compute) == "TWO!" and len(calls) == 3


def test_a_file_that_appears_where_one_was_asked_about(book):
    f = book / "pages" / "0001" / "b.txt"
    compute, calls = counter(lambda: f.read_text() if f.exists() else None)
    assert track.cached("bk", "t", "k", compute) is None
    f.write_text("now")
    assert track.cached("bk", "t", "k", compute) == "now"
    assert len(calls) == 2


def test_a_folder_listed_gets_a_new_name(book):
    d = book / "pages"
    compute, calls = counter(lambda: sorted(p.name for p in d.iterdir()))
    assert track.cached("bk", "t", "k", compute) == ["0001"]
    assert track.cached("bk", "t", "k", compute) == ["0001"] and len(calls) == 1
    (d / "0002").mkdir()
    assert track.cached("bk", "t", "k", compute) == ["0001", "0002"] and len(calls) == 2


def test_what_it_printed_is_printed_again(book, capsys):
    def compute():
        print("a line it says")
        print("on stderr", file=sys.stderr)
        return 1
    track.cached("bk", "t", "k", compute)
    first = capsys.readouterr()
    track.cached("bk", "t", "k", compute)
    again = capsys.readouterr()
    assert first.out == again.out == "a line it says\n" and again.err == "on stderr\n"


def test_not_kept_when_it_writes_to_the_library(book):
    f = book / "pages" / "0001" / "log.jsonl"
    compute, calls = counter(lambda: f.write_text("x") and 1)
    track.cached("bk", "t", "k", compute)
    track.cached("bk", "t", "k", compute)
    assert len(calls) == 2


def test_pure_caches_do_not_count(book):
    c = lib.cache_dir("bk") / "holding.json"
    c.write_text("{}")
    compute, calls = counter(lambda: (c.read_text(), c.write_text('{"a": 1}'))[0])
    track.cached("bk", "t", "k", compute)
    track.cached("bk", "t", "k", compute)
    assert len(calls) == 1


def test_a_value_held_in_memory_before_is_read_again_and_counted(book):
    """dig-a's in-memory caches are emptied when a recording starts: what one holds was read before it (and is then not recorded)."""
    from diga import harness
    f = book / "pages" / "0001" / "c.txt"
    f.write_text("v1")
    harness._REFRESH_CACHE["x"] = "stale"
    track.cached("bk", "t", "k", lambda: f.read_text())
    assert "x" not in harness._REFRESH_CACHE


def test_a_python_program_it_starts_says_what_it_read(book, tmp_path):
    f = book / "pages" / "0001" / "d.txt"
    f.write_text("1")
    script = tmp_path / "check.py"
    script.write_text(f"print(open({str(f)!r}).read())")
    cmd = f"{sys.executable} {script}"

    def compute():
        env, d = track.child_env()
        try:
            out = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=env).stdout
        finally:
            track.merge_children(d, cmd)
        return out.strip()
    compute2, calls = counter(compute)
    assert track.cached("bk", "t", "k", compute2) == "1"
    assert track.cached("bk", "t", "k", compute2) == "1" and len(calls) == 1
    f.write_text("22")
    assert track.cached("bk", "t", "k", compute2) == "22" and len(calls) == 2


def test_a_program_that_is_not_python_is_not_kept(book):
    def compute():
        env, d = track.child_env()
        cmd = "cat /dev/null"
        subprocess.run(cmd, shell=True, env=env)
        track.merge_children(d, cmd)
        return 0
    compute2, calls = counter(compute)
    track.cached("bk", "t", "k", compute2)
    track.cached("bk", "t", "k", compute2)
    assert len(calls) == 2


def test_turned_off(book, monkeypatch):
    monkeypatch.setenv("DIGA_MEMO", "0")
    compute, calls = counter(lambda: 1)
    track.cached("bk", "t", "k", compute)
    track.cached("bk", "t", "k", compute)
    assert len(calls) == 2


def test_recording_is_per_thread(book):
    import threading
    other = book / "pages" / "0001" / "e.txt"
    other.write_text("x")
    with track.recording() as r:
        t = threading.Thread(target=other.read_text)
        t.start()
        t.join()
    assert str(other) not in r.files


def first_line(path: str) -> str:
    return open(path).read().splitlines()[0]


def test_a_value_counts_by_what_it_gives_not_by_its_files(book):
    """A unit's events out of the book's whole log: a line about another unit does not make the kept result stale; one about it does."""
    log = book / "harness-log.jsonl"
    log.write_text("mine\n")
    compute, calls = counter(lambda: track.value(first_line, str(log)))
    assert track.cached("bk", "t", "k", compute) == "mine"
    log.write_text("mine\nsomeone else's\n")
    assert track.cached("bk", "t", "k", compute) == "mine" and len(calls) == 1
    log.write_text("changed\n")
    assert track.cached("bk", "t", "k", compute) == "changed" and len(calls) == 2
