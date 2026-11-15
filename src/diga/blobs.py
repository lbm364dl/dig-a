"""The original files of the library's sources (library/blobs/<sha256>.pdf, not in git) kept in the store beside the site's tree, so the
project is self-contained: any machine gets every registered book back by its hash (docs/online.md "The originals").

The store is any rclone remote or a local folder: `nc-csic:agents/dig-a-online` (Nextcloud), `r2:BUCKET` (Cloudflare R2), `/some/dir`.
Files are `blobs/<sha256>.pdf` there, as in the library. Pushing never replaces a file; pulling keeps a file only when its sha256 is
the one the source records. The site's function never serves blobs/ (only images/): some books are not free to publish."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import lib


def registered() -> list[dict]:
    """Every source with the hash of its original, and whether it is here (a linked source points at a file outside the library)."""
    out = []
    for f in sorted((lib.home() / "sources").glob("*/source.json")):
        s = lib.read_json(f) or {}
        if not s.get("sha256"):
            continue
        here = lib.home() / "blobs" / f"{s['sha256']}.pdf"
        linked = s.get("link") and Path(os.path.expanduser(str(s["link"]))).is_file()
        out.append({"slug": s["slug"], "sha256": s["sha256"], "here": here.is_file(), "linked": bool(linked),
                    "path": str(here) if here.is_file() else (os.path.expanduser(str(s["link"])) if linked else None),
                    "bytes": s.get("bytes")})
    return out


def _remote(store: str) -> bool:
    return ":" in store.split("/")[0] and not os.path.isabs(store)


def _list(store: str) -> set[str]:
    if _remote(store):
        got = subprocess.run(["rclone", "lsf", f"{store.rstrip('/')}/blobs/"], capture_output=True, text=True, timeout=600)
        return {x.strip() for x in got.stdout.splitlines() if x.strip().endswith(".pdf")}
    d = Path(store) / "blobs"
    return {p.name for p in d.glob("*.pdf")} if d.is_dir() else set()


def sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def push(store: str, say=print) -> dict:
    """Copy into the store every original that is here and not there yet (by name: its hash). Never replaces a file."""
    there = _list(store)
    n = {"copied": 0, "there": 0, "missing_here": 0}
    for s in registered():
        name = f"{s['sha256']}.pdf"
        if name in there:
            n["there"] += 1
            continue
        if not s["path"]:
            n["missing_here"] += 1
            say(f"{s['slug']}: its original is not on this machine (dig-a blobs pull, or dig-a add it again)")
            continue
        if _remote(store):
            r = subprocess.run(["rclone", "copyto", "-L", "--ignore-existing", s["path"], f"{store.rstrip('/')}/blobs/{name}"],
                               capture_output=True, text=True, timeout=7200)
            if r.returncode:
                raise lib.FolioError(f"{s['slug']}: copying to {store} failed: {r.stderr.strip()[-300:]}")
        else:
            d = Path(store) / "blobs"
            d.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(s["path"], d / name)
        n["copied"] += 1
        say(f"{s['slug']}: copied ({(s.get('bytes') or os.path.getsize(s['path'])) / 1e6:.0f} MB)")
    return n


def pull(store: str, say=print) -> dict:
    """Bring back from the store every original registered here and missing, keeping it only when its sha256 is the recorded one."""
    there = _list(store)
    n = {"pulled": 0, "here": 0, "not_in_store": 0, "bad": 0}
    dest = lib.home() / "blobs"
    dest.mkdir(parents=True, exist_ok=True)
    for s in registered():
        if s["here"] or s["linked"]:
            n["here"] += 1
            continue
        name = f"{s['sha256']}.pdf"
        if name not in there:
            n["not_in_store"] += 1
            say(f"{s['slug']}: not in the store")
            continue
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            t = Path(tmp) / name
            if _remote(store):
                r = subprocess.run(["rclone", "copyto", f"{store.rstrip('/')}/blobs/{name}", str(t)], capture_output=True, text=True, timeout=7200)
                if r.returncode:
                    raise lib.FolioError(f"{s['slug']}: copying from {store} failed: {r.stderr.strip()[-300:]}")
            else:
                shutil.copyfile(Path(store) / "blobs" / name, t)
            if sha256(t) != s["sha256"]:
                n["bad"] += 1
                say(f"{s['slug']}: the store's file does not have the recorded hash: not kept")
                continue
            os.replace(t, dest / name)
        n["pulled"] += 1
        say(f"{s['slug']}: pulled and checked")
    return n
