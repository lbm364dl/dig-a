"""docs/library.md: a book pushed to the shared place and pulled into another library; one owner per book at a time."""
import json
import shutil

import pytest

from diga import lib, libsync
from tests.test_diga import library, run  # noqa: F401  (the fixture)


def _book(home, slug="bk"):
    d = home / "sources" / slug
    (d / "pages" / "0001" / "t").mkdir(parents=True)
    (d / "pages" / "0001" / "t" / "events.jsonl").write_text('{"n": 1}\n')
    (d / "source.json").write_text(json.dumps({"slug": slug, "sha256": "ab" * 32}))
    (home / "runs" / slug / "r1").mkdir(parents=True)
    (home / "runs" / slug / "r1" / "report.md").write_text("done\n")
    (home / "blobs").mkdir(exist_ok=True)
    (home / "blobs" / ("ab" * 32 + ".pdf")).write_bytes(b"%PDF-1.4 x")
    return d


def test_push_then_pull_into_another_library(tmp_path, monkeypatch):
    a, b, at = tmp_path / "a", tmp_path / "b", tmp_path / "shared"
    for h in (a, b):
        h.mkdir()
    at.mkdir()
    monkeypatch.setenv("DIGA_HOME", str(a))
    _book(a)
    libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)
    assert (at / "books" / "bk.tar.gz").exists() and (at / "runs" / "bk.tar.gz").exists() and (at / "blobs" / ("ab" * 32 + ".pdf")).exists()
    monkeypatch.setenv("DIGA_HOME", str(b))
    libsync.pull(["bk"], str(at), say=lambda *_: None)
    assert (b / "sources" / "bk" / "pages" / "0001" / "t" / "events.jsonl").read_text() == '{"n": 1}\n'
    assert (b / "runs" / "bk" / "r1" / "report.md").exists() and (b / "blobs" / ("ab" * 32 + ".pdf")).exists()
    assert libsync.listing(str(at))[0]["here"] == "as shared"


def test_one_owner_at_a_time(tmp_path, monkeypatch):
    a, b, at = tmp_path / "a", tmp_path / "b", tmp_path / "shared"
    for h in (a, b, at):
        h.mkdir()
    monkeypatch.setenv("DIGA_HOME", str(a))
    _book(a)
    libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)
    monkeypatch.setenv("DIGA_HOME", str(b))
    libsync.pull(["bk"], str(at), say=lambda *_: None)
    ev = b / "sources" / "bk" / "pages" / "0001" / "t" / "events.jsonl"
    ev.write_text(ev.read_text() + '{"n": 2}\n')
    libsync.push(["bk"], str(at), by="juan", say=lambda *_: None)            # b's work is shared now
    monkeypatch.setenv("DIGA_HOME", str(a))
    ea = a / "sources" / "bk" / "pages" / "0001" / "t" / "events.jsonl"
    ea.write_text(ea.read_text() + '{"n": 3}\n')                              # a worked meanwhile without pulling
    with pytest.raises(lib.DigaError, match="changed since this library last pulled"):
        libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)    # would overwrite juan's push
    with pytest.raises(lib.DigaError, match="changed since it was last pulled"):
        libsync.pull(["bk"], str(at), say=lambda *_: None)                # would overwrite a's unpushed work
    libsync.pull(["bk"], str(at), force=True, say=lambda *_: None)
    assert '{"n": 2}' in ea.read_text()
    kept = list((a / ".replaced").glob("bk-book-*"))
    assert kept and '{"n": 3}' in (kept[0] / "pages" / "0001" / "t" / "events.jsonl").read_text()     # nothing is lost


def test_shared_logs_merge_and_runs_cannot_push(tmp_path, monkeypatch):
    a, b, at = tmp_path / "a", tmp_path / "b", tmp_path / "shared"
    for h in (a, b, at):
        h.mkdir()
    (a / "progress.jsonl").write_text('{"x": 1}\n{"x": 2}\n')
    monkeypatch.setenv("DIGA_HOME", str(a))
    libsync.push_shared(str(at), say=lambda *_: None)
    (b / "progress.jsonl").write_text('{"x": 1}\n{"y": 9}\n')
    monkeypatch.setenv("DIGA_HOME", str(b))
    libsync.pull_shared(str(at), say=lambda *_: None)
    assert (b / "progress.jsonl").read_text().splitlines() == ['{"x": 1}', '{"y": 9}', '{"x": 2}']
    monkeypatch.setenv("DIGA_RUN", "r1")
    assert run("library", "push", "bk", "--at", str(at)) != 0          # an agent never swaps a whole book


def test_at_and_auto_push(tmp_path, monkeypatch):
    a, at = tmp_path / "a", tmp_path / "shared"
    a.mkdir(); at.mkdir()
    monkeypatch.setenv("DIGA_HOME", str(a))
    monkeypatch.delenv("DIGA_RUN", raising=False)
    monkeypatch.delenv("DIGA_LIBRARY_AT", raising=False)
    assert libsync.configured() is None
    libsync.auto_push("bk", say=lambda *_: None)                        # no shared place: nothing happens
    libsync.set_at(str(at))
    assert libsync.configured() == str(at)
    _book(a)
    calls = []
    monkeypatch.setattr(libsync.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
    libsync.auto_push("bk", say=lambda *_: None)
    assert calls and calls[0][-4:] == ["push", "bk", "--at", str(at)]
    monkeypatch.setenv("DIGA_RUN", "r1")                               # never from inside an agent's run
    libsync.auto_push("bk", say=lambda *_: None)
    assert len(calls) == 1


def test_a_push_that_fails_midway_does_not_lock_out_the_next(tmp_path, monkeypatch):
    a, at = tmp_path / "a", tmp_path / "shared"
    a.mkdir()
    at.mkdir()
    monkeypatch.setenv("DIGA_HOME", str(a))
    _book(a)
    libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)
    ev = a / "sources" / "bk" / "pages" / "0001" / "t" / "events.jsonl"
    ev.write_text(ev.read_text() + '{"n": 2}\n')
    (a / "runs" / "bk" / "r1" / "report.md").write_text("again\n")
    put = libsync._put

    def broken(at_, src, name):
        if name.startswith("runs/"):
            raise lib.DigaError("could not write")
        put(at_, src, name)
    monkeypatch.setattr(libsync, "_put", broken)
    with pytest.raises(lib.DigaError, match="could not write"):
        libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)
    monkeypatch.setattr(libsync, "_put", put)
    libsync.push(["bk"], str(at), by="anna", say=lambda *_: None)
    assert json.loads((at / "manifest.json").read_text())["bk"]["book"]["sha256"] == libsync.signature(a / "sources" / "bk")["sha256"]


def test_who_is_writing_is_settled_before_anything_is_written(tmp_path, monkeypatch):
    a, at = tmp_path / "a", tmp_path / "shared"
    a.mkdir()
    at.mkdir()
    monkeypatch.setenv("DIGA_HOME", str(a))
    _book(a)
    monkeypatch.setattr(lib, "who", lambda by="": (_ for _ in ()).throw(lib.DigaError("say who is writing")))
    with pytest.raises(lib.DigaError, match="say who"):
        libsync.push(["bk"], str(at), say=lambda *_: None)
    assert not (at / "books" / "bk.tar.gz").exists()
