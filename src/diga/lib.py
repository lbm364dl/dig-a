"""The library on disk: where things live, and the small file primitives.

library/
  blobs/<sha256>.pdf          source files by content hash (not in git)
  cache/<slug>/               rendered pages, text-layer survey (derived, not in git)
  sources/<slug>/
    source.json               identity, where it came from, facts with their basis
    map.jsonl                 what the book holds and where (append-only)
    anchors.jsonl             pdf page <-> printed page label, each one observed
    notes.md                  what readers have learned about this book
    pages/0279/<element>/
      events.jsonl            everything that happened to this element, in order
      readings/<id>.json      one reading by one method; never edited
      evidence/<hash>.png     crops cited by corrections
"""
from __future__ import annotations

import datetime
from . import filelock
import hashlib
import json
import os
import re
import sys
from pathlib import Path


class FolioError(Exception):
    pass


def home() -> Path:
    env = os.environ.get("FOLIO_HOME")
    if env:
        return Path(env)
    for d in [Path.cwd(), *Path.cwd().parents]:
        if (d / "library" / "sources").is_dir():
            return d / "library"
    return Path(__file__).resolve().parents[2] / "library"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def who(by: str | None) -> str:
    by = by or os.environ.get("FOLIO_BY")
    if not by:
        raise FolioError("say who is writing: --by NAME (or set FOLIO_BY)")
    return by


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def append_jsonl(path: Path, make) -> dict:
    """Append one record under a lock. `make(existing)` builds it, so sequence
    numbers and stale-value checks see what other writers already appended."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as f:
        filelock.lock(f)
        f.seek(0)
        existing = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        rec = make(existing)
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
    return rec


def slugify(s: str, fallback: str = "x", limit: int = 24) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(s).strip()).strip("_").lower()
    return s[:limit].strip("_") or fallback


# ---- sources -------------------------------------------------------------

def source_dir(slug: str) -> Path:
    root = home() / "sources"
    if (root / slug).is_dir():
        return root / slug
    hits = [d for d in root.glob("*") if d.is_dir() and d.name.startswith(slug)] if root.is_dir() else []
    if len(hits) == 1:
        return hits[0]
    raise FolioError(f"no source '{slug}'" if not hits else f"'{slug}' is ambiguous: {[h.name for h in hits]}")


def source(slug: str) -> dict:
    return read_json(source_dir(slug) / "source.json")


def blob(slug: str) -> Path:
    src = source(slug)
    p = home() / "blobs" / f"{src['sha256']}.pdf"
    if not p.exists():
        raise FolioError(
            f"the file for '{src['slug']}' is not in {p.parent} (sha256 {src['sha256']}); "
            f"it came from: {src.get('obtained_from')}")
    return p


def cache_dir(slug: str) -> Path:
    d = home() / "cache" / source(slug)["slug"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_map(slug: str, everything: bool = False) -> list[dict]:
    """The map as it stands: a later line with the same id replaces the earlier one. An item dropped as the duplicate of another
    (`map-set mNNN --same-as mMMM`, or `--drop "why"`: a version with `dropped`) is left out, and an item that sat in it is shown in
    the item it duplicated (`parent` is that item; `parent_dropped` the one recorded). `everything`: every item's last line as
    stored, the dropped ones too (to write a new version, or to see what the map ever held)."""
    out: dict[str, dict] = {}
    for m in read_jsonl(source_dir(slug) / "map.jsonl"):
        out[m["id"]] = m
    if everything:
        return list(out.values())
    gone = {i: m.get("same_as") for i, m in out.items() if m.get("dropped")}
    if not gone:
        return list(out.values())
    res = []
    for m in out.values():
        if m["id"] in gone:
            continue
        if m.get("parent") in gone:
            m = {**m, "parent_dropped": m["parent"]}
            m.pop("parent")
            to = live_item(m["parent_dropped"], gone)
            if to:
                m["parent"] = to
        res.append(m)
    return res


def live_item(item: str | None, gone: dict) -> str | None:
    """The item a dropped one stands for now: its `same_as`, followed while that was dropped too (None: dropped with no other)."""
    seen = set()
    while item in gone and item not in seen:
        seen.add(item)
        item = gone[item]
    return None if item in gone else item


_DROPPED: dict = {}


def next_map_id(existing: list[dict]) -> str:
    """The id of a new map entry: the highest numeric id stored (`m364` -> 364) + 1, three digits at least. Counting lines or distinct
    ids gave a live id again once the map had a gap or a later version of an item (iia-1938-39 c056: 45 entries of one map-from all
    written as m364, over a section item). Called inside append_jsonl's lock, so every writer sees what the others appended."""
    top = max((int(m.group(1)) for e in existing if (m := re.fullmatch(r"m(\d+)", str(e.get("id") or "")))), default=0)
    return f"m{top + 1:03d}"


def map_id_clashes(slug: str) -> dict[str, list[dict]]:
    """{id: its stored lines} for ids whose lines were made from different contents lines (`from`; none is a value too): entries
    written under an id that was already taken (c056). Only the last line of an id stands in the map; the others are hidden."""
    by: dict[str, list[dict]] = {}
    for m in read_jsonl(source_dir(slug) / "map.jsonl"):
        by.setdefault(m["id"], []).append(m)
    return {i: ls for i, ls in by.items() if len({l.get("from") for l in ls}) > 1}


def map_dropped(slug: str) -> dict[str, str | None]:
    """{dropped item: the item it was the same as, or None}, read once while map.jsonl is unchanged (asked for every element)."""
    p = source_dir(slug) / "map.jsonl"
    try:
        sig = (p.stat().st_mtime_ns, p.stat().st_size)
    except OSError:
        return {}
    if _DROPPED.get(str(p), (None,))[0] != sig:
        last: dict = {}
        for m in read_jsonl(p):
            last[m["id"]] = m
        _DROPPED[str(p)] = (sig, {i: m.get("same_as") for i, m in last.items() if m.get("dropped")})
    return _DROPPED[str(p)][1]


def page_facts(slug: str) -> dict[int, dict]:
    """What a quick look at each page found (kind, printed number, heading); the latest look wins."""
    return {r["pdf_page"]: r for r in read_jsonl(source_dir(slug) / "skims.jsonl")}


ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def page_number(label) -> tuple[str, int] | None:
    """A printed page label as (series, number): arabic and roman run separately."""
    t = re.sub(r"[^0-9a-z]", "", str(label or "").lower())
    if t.isdigit():
        return ("arabic", int(t))
    if t and all(c in ROMAN for c in t):
        vals = [ROMAN[c] for c in t]
        return ("roman", sum(-v if i + 1 < len(vals) and v < vals[i + 1] else v for i, v in enumerate(vals)))
    return None


# ---- references ----------------------------------------------------------
# slug/p279                    a page
# slug/p279/t193               an element on it (a table, the page text, ...)
# slug/p279/t193/r012          a row            slug/p279/t193/r012/mais   a cell
# slug/p279/t193@4/r012/mais   the same cell as it stood at version 4

class Ref:
    def __init__(self, slug, page=None, element=None, version=None, row=None, col=None):
        self.slug, self.page, self.element = slug, page, element
        self.version, self.row, self.col = version, row, col

    @classmethod
    def parse(cls, s: str) -> "Ref":
        parts = s.strip().strip("/").split("/")
        r = cls(parts[0])
        if len(parts) > 1:
            m = re.fullmatch(r"p0*(\d+)", parts[1])
            if not m:
                raise FolioError(f"bad reference '{s}': expected slug/p<pdf page>/...")
            r.page = int(m.group(1))
        if len(parts) > 2:
            el, _, v = parts[2].partition("@")
            r.element, r.version = el, int(v) if v else None
        if len(parts) > 3:
            r.row = parts[3]
        if len(parts) > 4:
            r.col = parts[4]
        if len(parts) > 5:
            raise FolioError(f"bad reference '{s}': too many parts")
        r.slug = source(r.slug)["slug"]
        return r

    def __str__(self) -> str:
        s = self.slug
        if self.page is not None:
            s += f"/p{self.page}"
        if self.element:
            s += f"/{self.element}" + (f"@{self.version}" if self.version is not None else "")
        if self.row:
            s += f"/{self.row}"
        if self.col:
            s += f"/{self.col}"
        return s

    def need(self, *levels: str) -> "Ref":
        for lv in levels:
            if getattr(self, lv) is None:
                raise FolioError(f"'{self}' names no {lv}; expected slug/p<page>/<element>/<row>/<column>")
        return self


def holder_line() -> str:
    """Who this process is, for a lock it holds: pid, the agent (FOLIO_BY) or the command, and since when."""
    import sys
    import time as _time
    who = os.environ.get("FOLIO_BY") or os.environ.get("DIGA_BY") or " ".join(Path(sys.argv[0]).name.split()[:1] + sys.argv[1:4])
    return f"pid {os.getpid()} ({who[:80]}) since {_time.strftime('%H:%M:%S')}"


def _alive(pid: int) -> bool:
    """Is process `pid` running? On Windows os.kill(pid, 0) is not a probe: 0 is CTRL_C_EVENT, so it raises WinError 87 for every pid
    (a live runner read as dead) or, for a console process group id, sends it Ctrl+C. There, ask the OS with OpenProcess."""
    if sys.platform == "win32":
        return _alive_windows(int(pid))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _alive_windows(pid: int) -> bool:
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenProcess(0x1000, 0, pid)               # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5           # access denied: it exists
    try:
        code = ctypes.c_uint32()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


class waiting:
    """Says that a caller waits for a shared lock or a pool slot, so a long wait is never silent (c018: a read waited 451 s, c073: a pin
    10 to 60 minutes, with nothing said). Nothing is said for a wait shorter than `after` seconds; then one line with who holds it and how
    many wait besides, one more every `every` seconds, and one when it is taken. Said on stderr unless `say` is given (stdout stays the
    command's answer). Each waiter is a file in `<base>.waiting/` named by its pid and start, so the others can count it."""

    def __init__(self, base: Path, what: str, holders=None, say=None, after: float = 2.0, every: float = 60.0):
        import time as _time
        self.dir, self.what, self.holders, self.after, self.every = Path(str(base) + ".waiting"), what, holders, after, every
        self.say = say or (lambda s: print(s, file=__import__("sys").stderr, flush=True))
        self.t0, self.told, self.mine = _time.time(), None, None

    def others(self) -> tuple[int, int]:
        """(waiting before me, waiting in all besides me); a waiter whose process is gone is not counted (and its file is removed)."""
        before = total = 0
        mine = self.mine.name if self.mine else ""
        for f in self.dir.glob("*-*") if self.dir.is_dir() else []:
            if f.name == mine:
                continue
            try:
                t, pid = f.name.split("-", 1)
                if not _alive(int(pid)):
                    f.unlink(missing_ok=True)
                    continue
            except (ValueError, OSError):
                continue
            total += 1
            before += f.name < mine
        return before, total

    def tick(self) -> None:
        import time as _time
        now = _time.time()
        if self.told is None and now - self.t0 < self.after:
            return
        if self.mine is None:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                self.mine = self.dir / f"{self.t0:017.6f}-{os.getpid()}"
                self.mine.write_text(holder_line(), encoding="utf-8")
            except OSError:
                pass
        if self.told is not None and now - self.told < self.every:
            return
        before, total = self.others()
        held = [h for h in (self.holders() if self.holders else []) if h]
        line = (f"waiting for {self.what}" + (f" ({int(now - self.t0)} s so far)" if self.told is not None else "")
                + (f"; held by {'; '.join(held[:3])}" + (f" and {len(held) - 3} more" if len(held) > 3 else "") if held else "")
                + (f"; {before} of {total} other waiters came first (not served in order)" if total else "; nobody else waits") + " …")
        self.say(line)
        self.told = now

    def done(self) -> None:
        import time as _time
        if self.mine is not None:
            self.mine.unlink(missing_ok=True)
        if self.told is not None:
            self.say(f"got {self.what} after {int(_time.time() - self.t0)} s of waiting")


class slots:
    """At most `n` holders of `name` at a time, across every process on this machine (a pool for a shared service: a model gateway,
    a GPU). Each slot is a lock file; a caller takes a free one, or waits for the first to be given back. `with slots("vlm-csic", 6): …`
    A wait longer than a few seconds is said (lib.waiting): who holds the slots and how many wait."""

    def __init__(self, name: str, n: int, poll: float = 0.25, say=None, after: float = 2.0, every: float = 60.0):
        import re as _re
        self.name = name
        self.dir = Path(os.environ.get("DIGA_SLOTS") or Path.home() / ".cache" / "dig-a" / "slots") / _re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        self.n, self.poll, self.fh = max(1, int(n)), poll, None
        self.say, self.after, self.every = say, after, every

    def holders(self) -> list[str]:
        out = []
        for i in range(self.n):
            try:
                out.append((self.dir / f"{i}.lock").read_text(encoding="utf-8").strip())
            except OSError:
                pass
        return out

    def __enter__(self):
        import time as _time
        self.dir.mkdir(parents=True, exist_ok=True)
        w = waiting(self.dir, f"a slot of {self.name} (all {self.n} taken)", self.holders, self.say, self.after, self.every)
        while True:
            for i in range(self.n):
                fh = open(self.dir / f"{i}.lock", "a+", encoding="utf-8")        # not "w": opening must not wipe the holder's line
                try:
                    filelock.lock(fh, blocking=False)
                    fh.seek(0)
                    fh.truncate()
                    fh.write(holder_line())
                    fh.flush()
                    self.fh = fh
                    w.done()
                    return self
                except OSError:
                    fh.close()
            w.tick()
            _time.sleep(self.poll)

    def __exit__(self, *exc):
        if self.fh:
            try:
                self.fh.seek(0)
                self.fh.truncate()
            except OSError:
                pass
            filelock.unlock(self.fh)
            self.fh.close()
            self.fh = None
        return False
