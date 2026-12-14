"""The library's shared copy (docs/library.md): books and their runs as one archive each, the PDFs as they are.

The library is tens of thousands of small files; Nextcloud takes each file as one upload, so the shared copy holds one archive a
book instead. `push` packs a book (its `sources/BOOK` and `runs/BOOK`, its PDF) into the shared place; `pull` brings it back.

The shared place (`--at`, or DIGA_LIBRARY_AT) is a folder on this computer (a Nextcloud folder synced by the
desktop client) or an rclone remote (`REMOTE:path`). Its layout:

    manifest.json            {book: {book: {sha256, bytes, at, by, files}, runs: {...}, pdf: SHA256}}
    books/BOOK.tar.gz        library/sources/BOOK
    runs/BOOK.tar.gz         library/runs/BOOK
    blobs/SHA256.pdf         the book's PDF
    shared.tar.gz            readers.toml, progress.jsonl, project-log.jsonl, answers/, gazetteer/

One owner per book at a time: a push is refused when the shared copy changed since this library last pulled or pushed that book (someone
else pushed), and a pull is refused when the book here changed since then (work not pushed yet). `--force` overrides either, saying
what it overwrites. A pull never deletes: the book it replaces is kept in library/.replaced/.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from . import lib

SHARED = ("readers.toml", "progress.jsonl", "project-log.jsonl", "harness-run.toml", "answers", "gazetteer", "runs/maintainer.jsonl")
_LOGS = (".jsonl",)          # append-only logs: a pull adds the shared lines this library lacks, in their order
_SKIP = re.compile(r"(^|/)(\.locks|__pycache__)(/|$)|\.lock$")


def configured() -> str | None:
    """The shared place this library pushes to by itself: DIGA_LIBRARY_AT, else `at` in library/shared.toml (`dig-a library at`)."""
    at = os.environ.get("DIGA_LIBRARY_AT")
    if at:
        return at
    p = lib.home() / "shared.toml"
    if p.exists():
        import tomllib
        return (tomllib.loads(p.read_text(encoding="utf-8")).get("at") or None)
    return None


def set_at(at: str) -> Path:
    p = lib.home() / "shared.toml"
    p.write_text(f'# where this library pushes its books by itself (dig-a library, docs/library.md)\nat = "{at}"\n', encoding="utf-8")
    return p


def auto_push(slug: str, by: str = "", say=print) -> None:
    """After a run on a book is accepted, and after a publish: push the book to the shared place, in the background (the run does not
    wait), when this library has one (`dig-a library at`). Pushes one at a time (a lock); an unchanged book costs a comparison. A push
    the one-owner rule refuses is written to runs/library-push.log and said, never forced."""
    at = configured()
    if not at or os.environ.get("DIGA_RUN") or os.environ.get("DIGA_NO_AUTO_PUSH"):
        return
    import sys
    log = lib.home() / "runs" / "library-push.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "DIGA_BY": by or os.environ.get("DIGA_BY") or "dig-a (automatic push)"}
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"{lib.now()} push {slug} -> {at}\n")
        fh.flush()
        subprocess.Popen([sys.executable, "-m", "diga.cli", "library", "push", slug, "--at", at], stdout=fh, stderr=fh, env=env,
                         start_new_session=True)
    say(f"{slug}: pushing to the shared library in the background ({log})")


def where(at: str | None) -> str:
    at = at or configured()
    if not at:
        raise lib.DigaError("say where the shared library is: --at FOLDER or REMOTE:path, or DIGA_LIBRARY_AT (docs/library.md)")
    return at


def _remote(at: str) -> bool:
    return ":" in at and not re.match(r"^[A-Za-z]:[\\/]", at)       # rclone REMOTE:path, not a Windows drive


def _get(at: str, name: str, dst: Path) -> bool:
    """Fetch one file of the shared place; False when it is not there."""
    if _remote(at):
        r = subprocess.run(["rclone", "copyto", f"{at.rstrip('/')}/{name}", str(dst)], capture_output=True, text=True)
        return r.returncode == 0 and dst.exists()
    src = Path(at) / name
    if not src.exists():
        return False
    shutil.copyfile(src, dst)
    return True


def _put(at: str, src: Path, name: str) -> None:
    if _remote(at):
        r = subprocess.run(["rclone", "copyto", str(src), f"{at.rstrip('/')}/{name}"], capture_output=True, text=True)
        if r.returncode:
            raise lib.DigaError(f"could not write {name} to {at}: {r.stderr.strip()[-400:]}")
        return
    dst = Path(at) / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


def _manifest(at: str) -> dict:
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "manifest.json"
        return json.loads(p.read_text(encoding="utf-8")) if _get(at, "manifest.json", p) else {}


def signature(d: Path) -> dict:
    """What a folder holds, independent of times: a hash of every file's path and content (locks left out)."""
    h, n, size = hashlib.sha256(), 0, 0
    if d.exists():
        for f in sorted(p for p in d.rglob("*") if p.is_file()):
            rel = f.relative_to(d).as_posix()
            if _SKIP.search(rel):
                continue
            h.update(rel.encode() + b"\0")
            with f.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            n += 1
            size += f.stat().st_size
    return {"sha256": h.hexdigest(), "files": n, "bytes": size}


def _synced_path() -> Path:
    return lib.home() / ".synced.json"


def _synced() -> dict:
    p = _synced_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _mark(book: str, part: str, sig: dict) -> None:
    s = _synced()
    s.setdefault(book, {})[part] = sig["sha256"]
    _synced_path().write_text(json.dumps(s, indent=1, sort_keys=True), encoding="utf-8")


def _pack(d: Path, out: Path) -> None:
    with tarfile.open(out, "w:gz", compresslevel=6) as t:
        for f in sorted(p for p in d.rglob("*") if p.is_file()):
            rel = f.relative_to(d).as_posix()
            if not _SKIP.search(rel):
                t.add(f, arcname=rel)


def _unpack(arch: Path, d: Path, keep: Path) -> None:
    """Unpack into d; whatever d held moves to `keep` first (never deleted)."""
    new = d.with_name(f".{d.name}.incoming")
    if new.exists():
        shutil.rmtree(new)
    new.mkdir(parents=True)
    with tarfile.open(arch, "r:gz") as t:
        t.extractall(new, filter="data")
    if d.exists():
        keep.parent.mkdir(parents=True, exist_ok=True)
        os.replace(d, keep)
    os.replace(new, d)


def _parts(book: str) -> dict:
    home = lib.home()
    return {"book": home / "sources" / book, "runs": home / "runs" / book}


def push(books: list[str], at: str | None = None, by: str = "", force: bool = False, say=print) -> dict:
    at = where(at)
    from . import filelock
    lk = (lib.home() / ".library-push.lock").open("w", encoding="utf-8")
    filelock.lock(lk)          # one push at a time from this library: the manifest is read and written whole
    who = lib.who(by)
    man = _manifest(at)
    synced = _synced()
    out = {}
    for book in books:
        parts = _parts(book)
        done = []
        if not parts["book"].is_dir():
            raise lib.DigaError(f"no book {book!r} in {lib.home() / 'sources'}")
        theirs = man.get(book, {})
        for part, d in parts.items():
            mine_last = synced.get(book, {}).get(part)
            there = (theirs.get(part) or {}).get("sha256")
            if there and there != mine_last and not force:
                raise lib.DigaError(
                    f"{book}: the shared {part} changed since this library last pulled or pushed it (pushed by {theirs[part].get('by')} "
                    f"at {theirs[part].get('at')}): pull it first, or --force to overwrite their work")
        entry = dict(theirs)
        with tempfile.TemporaryDirectory() as t:
            for part, d in parts.items():
                if not d.exists():
                    continue
                sig = signature(d)
                if sig["sha256"] == (theirs.get(part) or {}).get("sha256"):
                    say(f"{book}: {part} unchanged")
                    done.append((part, sig))
                    continue
                arch = Path(t) / f"{book}-{part}.tar.gz"
                _pack(d, arch)
                _put(at, arch, f"{'books' if part == 'book' else 'runs'}/{book}.tar.gz")
                entry[part] = {**sig, "archive_bytes": arch.stat().st_size, "at": lib.now(), "by": who}
                done.append((part, sig))
                say(f"{book}: {part} pushed ({sig['files']} files, {arch.stat().st_size / 1e6:.1f} MB packed)")
            try:
                pdf = lib.blob(book)
                sha = lib.source(book)["sha256"]
                if (entry.get("pdf") != sha) or not _has(at, f"blobs/{sha}.pdf"):
                    _put(at, pdf, f"blobs/{sha}.pdf")
                    say(f"{book}: PDF pushed")
                entry["pdf"] = sha
            except lib.DigaError as e:
                say(f"{book}: no PDF pushed ({e})")
        man = _manifest(at)               # read again just before writing: another book's push may have landed meanwhile
        man[book] = entry
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "manifest.json"
            p.write_text(json.dumps(man, indent=1, sort_keys=True), encoding="utf-8")
            _put(at, p, "manifest.json")
        for part, sig in done:
            _mark(book, part, sig)
        out[book] = entry
    return out


def _has(at: str, name: str) -> bool:
    if _remote(at):
        r = subprocess.run(["rclone", "lsf", f"{at.rstrip('/')}/{name}"], capture_output=True, text=True)
        return r.returncode == 0 and bool(r.stdout.strip())
    return (Path(at) / name).exists()


def pull(books: list[str], at: str | None = None, force: bool = False, say=print) -> dict:
    at = where(at)
    man = _manifest(at)
    home = lib.home()
    synced = _synced()
    if not books:
        books = sorted(man)
    out = {}
    for book in books:
        entry = man.get(book)
        if not entry:
            raise lib.DigaError(f"{book!r} is not in the shared library at {at} (dig-a library list)")
        parts = _parts(book)
        for part, d in parts.items():
            if part not in entry or not d.exists():
                continue
            last = synced.get(book, {}).get(part)
            here = signature(d)["sha256"]
            if here != entry[part]["sha256"] and here != last and not force:
                raise lib.DigaError(
                    f"{book}: the {part} here changed since it was last pulled or pushed: push it first, or --force (what is here is "
                    f"kept in {home / '.replaced'})")
        with tempfile.TemporaryDirectory() as t:
            for part, d in parts.items():
                if part not in entry:
                    continue
                if d.exists() and signature(d)["sha256"] == entry[part]["sha256"]:
                    _mark(book, part, entry[part])
                    say(f"{book}: {part} already as shared")
                    continue
                arch = Path(t) / f"{book}-{part}.tar.gz"
                if not _get(at, f"{'books' if part == 'book' else 'runs'}/{book}.tar.gz", arch):
                    raise lib.DigaError(f"{book}: the shared {part} archive is missing at {at}")
                stamp = time.strftime("%Y%m%dT%H%M%S")
                _unpack(arch, d, home / ".replaced" / f"{book}-{part}-{stamp}")
                _mark(book, part, entry[part])
                say(f"{book}: {part} pulled ({entry[part]['files']} files, pushed by {entry[part].get('by')} at {entry[part].get('at')})")
            sha = entry.get("pdf")
            if sha:
                dst = home / "blobs" / f"{sha}.pdf"
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if _get(at, f"blobs/{sha}.pdf", dst):
                        say(f"{book}: PDF pulled")
                    else:
                        say(f"{book}: the PDF is not in the shared library (blobs/{sha}.pdf)")
        out[book] = entry
    return out


def push_shared(at: str | None = None, say=print) -> None:
    """The library's own files (readers, progress, project log, answers, gazetteer, the maintainer's overrides) as one archive, and the
    project's runs (changes to dig-a, judges) as another."""
    at = where(at)
    home = lib.home()
    with tempfile.TemporaryDirectory() as t:
        arch = Path(t) / "shared.tar.gz"
        with tarfile.open(arch, "w:gz") as tf:
            for name in SHARED:
                p = home / name
                if p.exists():
                    tf.add(p, arcname=name)
        _put(at, arch, "shared.tar.gz")
        proj = home / "runs" / "_project"
        if proj.is_dir():
            pa = Path(t) / "project.tar.gz"
            _pack(proj, pa)
            _put(at, pa, "runs/_project.tar.gz")
    say("shared files and the project's runs pushed")


def pull_shared(at: str | None = None, say=print) -> None:
    at = where(at)
    home = lib.home()
    with tempfile.TemporaryDirectory() as t:
        arch = Path(t) / "shared.tar.gz"
        if not _get(at, "shared.tar.gz", arch):
            raise lib.DigaError(f"no shared.tar.gz at {at}")
        home.mkdir(parents=True, exist_ok=True)
        with tarfile.open(arch, "r:gz") as tf:
            for m in tf.getmembers():
                here = home / m.name
                if here.exists() and m.isfile():
                    if m.name.endswith(_LOGS):     # a log: the shared lines this library lacks are added, in their order
                        mine = here.read_text(encoding="utf-8").splitlines()
                        have = set(mine)
                        theirs = tf.extractfile(m).read().decode("utf-8").splitlines()
                        new = [x for x in theirs if x.strip() and x not in have]
                        if new:
                            with here.open("a", encoding="utf-8") as fh:
                                fh.write(("" if not mine or here.read_text(encoding="utf-8").endswith("\n") else "\n") + "\n".join(new) + "\n")
                    continue                       # any other file here is kept: the shared one only fills what is missing
                tf.extract(m, home, filter="data")
        pa = Path(t) / "project.tar.gz"
        if not (home / "runs" / "_project").exists() and _get(at, "runs/_project.tar.gz", pa):
            _unpack(pa, home / "runs" / "_project", home / ".replaced" / "project")
    say("shared files pulled (logs merged; other files already here kept)")


def listing(at: str | None = None) -> list[dict]:
    at = where(at)
    man = _manifest(at)
    synced = _synced()
    rows = []
    for book, e in sorted(man.items()):
        b = e.get("book") or {}
        here = _parts(book)["book"]
        state = "not here"
        if here.exists():
            sig = signature(here)["sha256"]
            state = ("as shared" if sig == b.get("sha256") else
                     "changed here" if synced.get(book, {}).get("book") == b.get("sha256") else
                     "changed here and there" if synced.get(book, {}).get("book") else "differs")
        rows.append({"book": book, "files": b.get("files"), "mb": round((b.get("archive_bytes") or 0) / 1e6, 1), "by": b.get("by"),
                     "at": b.get("at"), "here": state})
    return rows
