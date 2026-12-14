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

from contextlib import contextmanager
import datetime
from . import filelock
import hashlib
import json
import os
import re
import sys
import threading
from pathlib import Path


class DigaError(Exception):
    pass


_HOME_LOCAL = threading.local()


@contextmanager
def home_override(path: str | Path | None):
    """Temporarily override `home()` in the current thread without mutating `os.environ`."""
    if not path:
        yield
        return
    prev = getattr(_HOME_LOCAL, "path", None)
    _HOME_LOCAL.path = Path(path)
    try:
        yield
    finally:
        if prev is None:
            try:
                delattr(_HOME_LOCAL, "path")
            except AttributeError:
                pass
        else:
            _HOME_LOCAL.path = prev


def home() -> Path:
    local = getattr(_HOME_LOCAL, "path", None)
    if local is not None:
        return local
    env = os.environ.get("DIGA_HOME")
    if env:
        return Path(env)
    for d in [Path.cwd(), *Path.cwd().parents]:
        if (d / "library" / "sources").is_dir():
            return d / "library"
    return Path(__file__).resolve().parents[2] / "library"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def who(by: str | None) -> str:
    by = by or os.environ.get("DIGA_BY")
    if not by:
        raise DigaError("say who is writing: --by NAME (or set DIGA_BY)")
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


_SHARED_JSON_LOCK = threading.Lock()
_SHARED_JSON: dict = {}


def read_json_shared(path: Path, default=None):
    """read_json kept in memory while the file is unchanged (its inode, size and time): for a large cache file read many times in one
    process (holding.json: 17 MB read 158 times by one review listing). The object is shared between callers: never change it."""
    try:
        s = path.stat()
    except OSError:
        return default
    key = (s.st_ino, s.st_size, s.st_mtime_ns)
    with _SHARED_JSON_LOCK:
        hit = _SHARED_JSON.get(str(path))
        if hit is not None and hit[0] == key:
            return hit[1]
    obj = json.loads(path.read_text(encoding="utf-8"))
    with _SHARED_JSON_LOCK:
        if len(_SHARED_JSON) >= 16:
            _SHARED_JSON.pop(next(iter(_SHARED_JSON)), None)
        _SHARED_JSON[str(path)] = (key, obj)
    return obj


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
    if not str(slug or "").strip():
        raise DigaError(f"no source named: '{slug or ''}' (a reference starts with the book's slug: SLUG/pN/…)")
    root = home() / "sources"
    if (root / slug).is_dir():
        return root / slug
    hits = [d for d in root.glob("*") if d.is_dir() and d.name.startswith(slug)] if root.is_dir() else []
    if len(hits) == 1:
        return hits[0]
    raise DigaError(f"no source '{slug}'" if not hits else f"'{slug}' is ambiguous: {[h.name for h in hits]}")


def source(slug: str) -> dict:
    return read_json(source_dir(slug) / "source.json")


def blob(slug: str) -> Path:
    src = source(slug)
    p = home() / "blobs" / f"{src['sha256']}.pdf"
    if not p.exists():
        raise DigaError(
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
                raise DigaError(f"bad reference '{s}': expected slug/p<pdf page>/...")
            r.page = int(m.group(1))
        if len(parts) > 2:
            el, _, v = parts[2].partition("@")
            if v and not v.isdigit():       # '@' takes a version number; a reading is named by its own option
                raise DigaError(f"bad reference '{s}': '@{v}' is not a version (ELEMENT@N, a number); a reading is named apart from "
                                 "the reference, e.g. dig-a show REF --reading ID (dig-a readings REF lists them)")
            r.element, r.version = el, int(v) if v else None
        if len(parts) > 3:
            r.row = parts[3]
        if len(parts) > 4:
            r.col = parts[4]
        if len(parts) > 5:
            raise DigaError(f"bad reference '{s}': too many parts")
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
                raise DigaError(f"'{self}' names no {lv}; expected slug/p<page>/<element>/<row>/<column>")
        return self


def holder_line() -> str:
    """Who this process is, for a lock it holds: pid, the agent (DIGA_BY) or the command, and since when."""
    import sys
    import time as _time
    who = os.environ.get("DIGA_BY") or " ".join(Path(sys.argv[0]).name.split()[:1] + sys.argv[1:4])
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

    def __init__(self, base: Path, what: str, holders=None, say=None, after: float = 2.0, every: float = 60.0, order=None,
                 how: str = "not served in order"):
        import time as _time
        self.how = how          # how the waiters are served, said beside their count
        self.dir, self.what, self.holders, self.after, self.every = Path(str(base) + ".waiting"), what, holders, after, every
        self.order = order      # a queue served in order (lib.device) says who waits before this caller itself: () -> its words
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
        if self.mine is None and self.order is None:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                self.mine = self.dir / f"{self.t0:017.6f}-{os.getpid()}"
                self.mine.write_text(holder_line(), encoding="utf-8")
            except OSError:
                pass
        if self.told is not None and now - self.told < self.every:
            return
        if self.order is not None:
            queue = "; " + self.order()
        else:
            before, total = self.others()
            queue = f"; {before} of {total} other waiters came first ({self.how})" if total else "; nobody else waits"
        held = [h for h in (self.holders() if self.holders else []) if h]
        line = (f"waiting for {self.what}" + (f" ({int(now - self.t0)} s so far)" if self.told is not None else "")
                + (f"; held by {'; '.join(held[:3])}" + (f" and {len(held) - 3} more" if len(held) > 3 else "") if held else "")
                + queue + " …")
        self.say(line)
        self.told = now

    def done(self) -> None:
        import time as _time
        if self.mine is not None:
            self.mine.unlink(missing_ok=True)
        if self.told is not None:
            self.say(f"got {self.what} after {int(_time.time() - self.t0)} s of waiting")


def run_id() -> str:
    """Whose turn a shared service's call is, for a fair share (lib.slots, lib.per_minute): the harness run (DIGA_RUN) that every
    command of one agent carries, else this command's process group (one shell command and what it starts)."""
    return os.environ.get("DIGA_RUN") or f"pg{os.getpgrp()}"


def fair_turn(n: int, free: int, mine, others: list) -> bool:
    """May a waiter take one of `free` turns (of `n` in all) now, while other runs wait? `mine` and `others` say what each run uses,
    as (slots it holds or turns of the last minute, since when it waits). Each run waiting is owed an equal share of the `n`: a run
    under its share takes a turn in its order (who uses less, or as much and has waited longer, first); a run at or past its share
    takes only what the others' shares leave. So a run with 18 threads waiting does not take 18 of every 30 turns from two runs with 6
    (three units of 2026-11-23, each crossread --parallel 6, on the gateway's 50 a minute); a run that does not wait is owed nothing,
    so no turn is left unused while anyone waits."""
    if free <= 0:
        return False
    if not others:
        return True
    share = n / (len(others) + 1)
    if mine[0] < share and free > sum(1 for o in others if o < mine and o[0] < share):
        return True
    owed = sum(max(0, -(-share // 1) - o[0]) for o in others)       # what the others lack of their shares, rounded up
    return free > owed


STALE = 15.0          # a waiter that has not said it still waits (_queue.beat) for this long is passed over by a queue served in order


class _queue:
    """This thread's place among the waiters for a shared service, by run (a file `RUN~PID~THREAD~N` in `<base>.queue/`, there while
    it waits). `others()`: the other runs that wait now (a waiter whose process is gone is not counted, and its file is removed)."""
    _n = 0

    def __init__(self, base: Path, run: str):
        import re as _re
        import threading
        self.dir, self.run = Path(str(base) + ".queue"), run
        _queue._n += 1
        self.f = self.dir / f"{_re.sub(r'[^A-Za-z0-9_.-]+', '_', run)}~{os.getpid()}~{threading.get_ident()}~{_queue._n}"

    def __enter__(self):
        import time as _time
        self.dir.mkdir(parents=True, exist_ok=True)
        self.since = _time.time()
        self.f.write_text(f"{self.run}\n{self.since:.6f}")
        return self

    def __exit__(self, *exc):
        self.f.unlink(missing_ok=True)
        return False

    behind = False

    def others(self, stale: float | None = None) -> dict[str, float]:
        """{run: since when its longest waiter waits} of the other runs waiting. Sets `behind`: an earlier waiter of this thread's own
        run still waits, so that within a run the waiters are served in the order they came (2026-11-26, fao-crops-1953 t07-08,
        crossread --parallel 10: the thread that had waited longest, '0 of 12 other waiters came first', got its slot after 127 s
        while later threads of its run got theirs after 3 and 11 s). With `stale`, an earlier waiter of the run that has not said
        it still waits (`beat`) for that many seconds does not hold this one back: a stopped process is passed over, as lib.device
        does (judge 20261126T171801-judge-7a48: a SIGSTOPped first waiter kept its run's second from a free slot until resumed)."""
        import time as _time
        out: dict[str, float] = {}
        mine = self.f.name.split("~", 1)[0]
        self.behind, now = False, _time.time()
        for f in self.dir.iterdir() if self.dir.is_dir() else []:
            parts = f.name.split("~")
            if len(parts) != 4 or f.name == self.f.name:
                continue
            try:
                if not _alive(int(parts[1])):
                    f.unlink(missing_ok=True)
                    continue
                run, _, since = f.read_text().partition("\n")
                if not since:           # being written this instant: seen at the next look
                    continue
                run, since = run or parts[0], float(since)
            except (ValueError, OSError):
                continue
            if parts[0] == mine:
                try:
                    silent = stale is not None and now - f.stat().st_mtime > stale
                except OSError:         # gone meanwhile
                    continue
                self.behind = self.behind or (not silent and (since, f.name) < (round(self.since, 6), self.f.name))
            else:
                out[run] = min(out.get(run, since), since)
        return out

    def beat(self) -> None:
        """Still waiting: said by touching the file at every look. A queue served in order (lib.device, and lib.slots within a run)
        passes over a waiter that has not said so for a while (a process stopped, or gone with its file left and its number taken
        by another)."""
        try:
            os.utime(self.f)
        except OSError:
            try:
                self.f.write_text(f"{self.run}\n{self.since:.6f}")
            except OSError:
                pass


def _waiters(base: Path, stale: float | None = None) -> list[tuple[str, float, str]]:
    """Every waiter in `<base>.queue/` now, as (run, since when it waits, its file's name). A waiter whose process is gone is not
    counted (and its file is removed); with `stale`, neither is one that has not said it still waits (`_queue.beat`) for that many
    seconds."""
    import time as _time
    out, now, d = [], _time.time(), Path(str(base) + ".queue")
    for f in d.iterdir() if d.is_dir() else []:
        parts = f.name.split("~")
        if len(parts) != 4:
            continue
        try:
            if not _alive(int(parts[1])):
                f.unlink(missing_ok=True)
                continue
            if stale is not None and now - f.stat().st_mtime > stale:
                continue
            run, _, since = f.read_text().partition("\n")
            if since:                   # (empty: being written this instant, seen at the next look)
                out.append((run or parts[0], float(since), f.name))
        except (ValueError, OSError):
            continue
    return out


class per_minute:
    """At most `n` starts of `name` in any 60 seconds, across every process on this machine (a service that limits requests per
    minute: the CSIC gateway allows 60). The starts of the last minute are kept in one file, read and written under a lock;
    a caller that finds the minute full waits until its oldest start is a minute old. `per_minute("vlm-csic", 50).take()`
    The turns are shared fairly between the runs that wait (fair_turn: by the turns each took in the last minute, kept beside the
    starts in `<name>.minute.runs`), so a run that asks with more threads does not starve the others."""

    def __init__(self, name: str, n: int, say=None, after: float = 5.0, every: float = 60.0, window: float = 60.0):
        import re as _re
        self.name, self.n = name, max(1, int(n))
        self.path = Path(os.environ.get("DIGA_SLOTS") or Path.home() / ".cache" / "dig-a" / "slots") / (_re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".minute")
        self.say, self.after, self.every, self.window = say, after, every, window

    def take(self, until: float | None = None, clock=None, run: str | None = None) -> bool:
        """Wait for a turn; False (no turn taken) when `until` (on `clock`, e.g. time.monotonic) would pass first."""
        import time as _time
        self.path.parent.mkdir(parents=True, exist_ok=True)
        run = run or run_id()
        runs_path = Path(str(self.path) + ".runs")
        w = None
        with _queue(self.path, run) as q:
            while True:
                with open(self.path, "a+", encoding="utf-8") as fh:
                    filelock.lock(fh)
                    fh.seek(0)
                    now = _time.time()
                    ts = [float(x) for x in fh.read().split() if x.replace(".", "", 1).isdigit() and now - float(x) < self.window]
                    try:          # whose each start was: "TIME RUN" a line (a start no line names counts for nobody)
                        took = [(float(t), r) for t, _, r in (l.partition(" ") for l in runs_path.read_text().splitlines())
                                if t.replace(".", "", 1).isdigit() and now - float(t) < self.window]
                    except OSError:
                        took = []
                    used = {}
                    for _t, r in took:
                        used[r] = used.get(r, 0) + 1
                    others = q.others()
                    if fair_turn(self.n, self.n - len(ts), (used.get(run, 0), q.since), [(used.get(r, 0), t) for r, t in others.items()]):
                        ts.append(now)
                        fh.seek(0)
                        fh.truncate()
                        fh.write(" ".join(f"{t:.3f}" for t in ts))
                        fh.flush()
                        runs_path.write_text("".join(f"{t:.3f} {r}\n" for t, r in took + [(now, run)]))
                        if w is not None:
                            w.done()
                        return True
                    # the minute is full: wait for its oldest start to leave it; a turn owed to another run: a moment, then look again
                    wait = max(0.05, min(ts) + self.window - now) if len(ts) >= self.n else 0.05
                if until is not None and (clock or _time.time)() + wait > until:
                    return False
                if w is None:
                    w = waiting(self.path, f"a turn at {self.name} ({self.n} requests a minute, all used)", None, self.say, self.after, self.every,
                                how="each run its share of the turns")
                w.tick()
                _time.sleep(min(wait, 1.0))


class slots:
    """At most `n` holders of `name` at a time, across every process on this machine (a pool for a shared service: a model gateway).
    Each slot is a lock file; a caller takes a free one, or waits for the first to be given back. `with slots("vlm-csic", 6): …`
    The runs that wait share the slots fairly (fair_turn), and within a run the waiters are served in the order they came (one that
    stopped looking for STALE seconds is passed over).
    A wait longer than a few seconds is said (lib.waiting): who holds the slots and how many wait. (One device taken in turn, the
    GPU: lib.device.)"""

    def __init__(self, name: str, n: int, poll: float = 0.25, say=None, after: float = 2.0, every: float = 60.0, run: str | None = None):
        import re as _re
        self.name = name
        self.dir = Path(os.environ.get("DIGA_SLOTS") or Path.home() / ".cache" / "dig-a" / "slots") / _re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        self.n, self.poll, self.fh = max(1, int(n)), poll, None
        self.say, self.after, self.every = say, after, every
        self.run = run or run_id()

    STALE = STALE

    def held_by_run(self) -> dict[str, int]:
        """How many slots each run holds now (the `[run …]` of the holders' lines; a holder whose process is gone is not counted)."""
        import re as _re
        out: dict[str, int] = {}
        for line in self.holders():
            m, p = _re.search(r"\[run (.+?)\]", line), _re.match(r"pid (\d+)", line)
            if m and (not p or _alive(int(p.group(1)))):
                out[m.group(1)] = out.get(m.group(1), 0) + 1
        return out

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
        w = waiting(self.dir, f"a slot of {self.name} (all {self.n} taken)", self.holders, self.say, self.after, self.every,
                    how="each run its share of the slots, a run's own requests in the order they came")
        with _queue(self.dir, self.run) as q:
            while True:
                # shared fairly between the runs that wait (fair_turn, by the slots each holds): a run with more threads waiting does
                # not take every slot given back
                q.beat()
                others = q.others(self.STALE)
                ok = not q.behind           # within a run, in the order they came
                if ok and others:
                    held = self.held_by_run()
                    free = self.n - sum(held.values())
                    ok = fair_turn(self.n, free, (held.get(self.run, 0), q.since), [(held.get(r, 0), t) for r, t in others.items()])
                if not ok:
                    w.tick()
                    _time.sleep(self.poll)
                    continue
                for i in range(self.n):
                    fh = open(self.dir / f"{i}.lock", "a+", encoding="utf-8")        # not "w": opening must not wipe the holder's line
                    try:
                        filelock.lock(fh, blocking=False)
                        fh.seek(0)
                        fh.truncate()
                        fh.write(holder_line() + f" [run {self.run}]")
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


class device:
    """One user at a time of a device that programs share through a lock file (the GPU: `words.gpu_lock`), dig-a's users served by
    run in fair order (R134), as the model service's slots are. Before, whoever polled first took the lock ("N of M other waiters came
    first (not served in order)") and kept it for a whole batch: on 2026-11-26 four units of one book waited 39 to 50 of their 45 to
    51 minutes behind another book's page OCR and each other's readings.

    - The lock file is the exclusion, as before: whoever uses the device holds it (flock), dig-a or not (whep-extract takes the same
      file), for as long as its model is on the device.
    - A dig-a user that waits is a file in `<path>.queue/` (`_queue`: its run, its process, since when). When the lock is free it goes
      to the waiting run that had the device least in the last `window` seconds (equal: the one that waits longest), and within a run
      to the waiter that came first. So each run that waits is owed an equal share of the device's time; a run that does not wait is
      owed nothing, and the device is never left free while a dig-a user waits. A waiter whose process is gone, or that stopped
      looking, is passed over.
    - Who had it: `<path>.use`, a line "START END RUN" for each hold of the window, written by the holder as it gives the device up.
    - A holder with more to do asks at each natural boundary (a page of a batch, a request of a worker) whether another run is owed
      the device now (`wanted()`: one that waits and did not have it at all in the window, or had it at least `quantum` seconds
      less than this run, this hold counted); then it gives it up (its model off the device) and takes its place in the queue
      again. So a run that comes is served at the holder's next boundary, and two runs that both want the device all the time
      change places every 2 x `quantum` seconds of work, not at every page (giving it up costs a model start: 2.2 to 3.5 s
      measured, about a page of words). A holder that sits idle gives it up as soon as anyone waits (`waited()`).

    `with lib.device(path, "the GPU"): …`, or `take()` … `give()`."""
    WINDOW = 120.0        # the seconds of use compared: twice the longest turn that still gets an equal share (a local reader: a minute a page)
    QUANTUM = 10.0        # a holder gives way to a run that had the device this much less (two busy runs: a model start every 20 s of work)
    STALE = STALE         # a waiter that has not looked for this long is passed over

    def __init__(self, path, what: str, say=None, poll: float = 0.1, after: float = 2.0, every: float = 60.0, run: str | None = None,
                 note: str | None = None, unknown: str = "another program", window: float | None = None, quantum: float | None = None):
        self.path = Path(os.path.expanduser(str(path)))
        self.what, self.say, self.poll, self.after, self.every = what, say, poll, after, every
        self.run, self.note, self.unknown, self.window = run or run_id(), note, unknown, window or self.WINDOW
        self.quantum = self.QUANTUM if quantum is None else quantum
        self.fd, self.t0, self.waited_s, self.takes = None, None, 0.0, 0

    def _beside(self, suffix: str) -> Path:
        return Path(str(self.path) + suffix)

    def holders(self) -> list[str]:
        """Who holds the lock, as dig-a wrote it beside the lock (another program that holds it writes nothing: then `unknown`; so does
        a line left by a dig-a process that is gone)."""
        try:
            line = self._beside(".holder").read_text(encoding="utf-8").strip()
        except OSError:
            return [f"{self.unknown} (not dig-a)"]
        m = re.match(r"pid (\d+)", line)
        return [line if line and (not m or _alive(int(m.group(1)))) else self.unknown]

    def use(self, now: float | None = None) -> dict[str, float]:
        """{run: the seconds it held the device in the last `window` seconds} (holds that ended; a holder adds its own running one)."""
        import time as _time
        now, out = now or _time.time(), {}
        try:
            lines = self._beside(".use").read_text(encoding="utf-8").splitlines()
        except OSError:
            return out
        for l in lines:
            p = l.split(" ", 2)
            try:
                sec = min(float(p[1]), now) - max(float(p[0]), now - self.window)
            except (ValueError, IndexError):
                continue
            if sec > 0 and len(p) == 3:
                out[p[2]] = out.get(p[2], 0.0) + sec
        return out

    def _record(self, t0: float, t1: float) -> None:
        """This hold added to `<path>.use` (holds wholly older than the window dropped). Written while the lock is still held, so one
        writer at a time; whole and atomically, so a reader never sees half of it."""
        p, keep = self._beside(".use"), []
        try:
            for l in p.read_text(encoding="utf-8").splitlines():
                q = l.split(" ", 2)
                try:
                    if len(q) == 3 and float(q[1]) > t1 - self.window:
                        keep.append(l)
                except ValueError:
                    pass
        except OSError:
            pass
        keep.append(f"{t0:.3f} {t1:.3f} {self.run}")
        try:
            tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
            tmp.write_text("\n".join(keep) + "\n", encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass

    def queue(self, waiters: list | None = None) -> list[tuple[str, float, int, float]]:
        """The runs that wait, in the order they are served: [(run, since when its first waiter waits, how many of it wait, the
        seconds it had the device in the window)]."""
        runs: dict[str, list] = {}
        for run, since, _name in (_waiters(self.path, self.STALE) if waiters is None else waiters):
            r = runs.setdefault(run, [since, 0])
            r[0], r[1] = min(r[0], since), r[1] + 1
        use = self.use()
        return sorted(((r, v[0], v[1], use.get(r, 0.0)) for r, v in runs.items()), key=lambda x: (x[3], x[1], x[0]))

    def _place(self, q: "_queue") -> tuple[list, int]:
        """One look at the queue for a waiter: (the runs that wait, in the order they are served; how many waiters of its own run came
        before it). It is the next to be served when its run is the first and none of its run came before it."""
        ws = _waiters(self.path, self.STALE)
        me = (round(q.since, 6), q.f.name)
        return self.queue(ws), sum(1 for run, since, name in ws if run == self.run and name != q.f.name and (since, name) < me)

    def _said(self, q: "_queue") -> str:
        import time as _time
        order, mine = self._place(q)
        if not mine and not [o for o in order if o[0] != self.run]:
            return "nobody else waits"
        at = lambda t: _time.strftime("%H:%M:%S", _time.localtime(t))
        turn = [("this run" if r == self.run else f"run {r}") + f" (since {at(since)}" + (f", {n} requests" if n > 1 else "") + ")"
                for r, since, n, _u in order[:5]]
        return (f"{len(order)} run{'s' if len(order) != 1 else ''} wait{'' if len(order) != 1 else 's'}, served in this order (each in "
                f"turn, the one that had it least in the last {int(self.window)} s first): " + ", ".join(turn)
                + (f" and {len(order) - 5} more" if len(order) > 5 else "")
                + (f"; {mine} earlier request{'s' if mine != 1 else ''} of this run come{'' if mine != 1 else 's'} first" if mine else ""))

    def take(self) -> "device":
        """Wait for this run's turn and take the device (the lock file held from here to `give`)."""
        import time as _time
        if self.fd is not None:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        t = _time.time()
        try:
            with _queue(self.path, self.run) as q:
                # a wait is said, never silent (c018, c073): who holds the device, which runs wait and in what order, every minute
                w = waiting(self.path, self.what, self.holders, self.say, self.after, self.every, order=lambda: self._said(q))
                while True:
                    q.beat()
                    order, ahead = self._place(q)
                    if not ahead and (not order or order[0][0] == self.run):       # this waiter's turn: the lock, when it is free
                        try:
                            filelock.lock(fd, blocking=False)
                            break
                        except OSError:
                            pass
                    w.tick()
                    _time.sleep(self.poll)
                w.done()
        except BaseException:
            os.close(fd)
            raise
        self.fd, self.t0 = fd, _time.time()
        self.waited_s, self.takes = self.waited_s + self.t0 - t, self.takes + 1
        try:
            self._beside(".holder").write_text(holder_line() + f" [run {self.run}]" + (f": {self.note}" if self.note else ""), encoding="utf-8")
        except OSError:
            pass
        return self

    def give(self) -> None:
        """Give the device up (the caller's model is off it already): the hold is recorded, the lock file freed."""
        import time as _time
        if self.fd is None:
            return
        self._record(self.t0, _time.time())
        try:
            self._beside(".holder").write_text("", encoding="utf-8")
        except OSError:
            pass
        fd, self.fd = self.fd, None
        filelock.unlock(fd)
        os.close(fd)

    def wanted(self) -> bool:
        """For the holder, at a natural boundary of its work: does another run wait that did not have the device in the window, or
        had it at least `quantum` seconds less than this run (this hold counted)? Then it is that run's turn: give the device up
        and take it again in this run's turn."""
        import time as _time
        if self.fd is None:
            return False
        order = [o for o in self.queue() if o[0] != self.run]
        if not order:
            return False
        now = _time.time()
        mine = self.use(now).get(self.run, 0.0) + min(now - self.t0, self.window)
        return any(u == 0 or u + self.quantum < mine for _r, _since, _n, u in order)

    def waited(self) -> bool:
        """For a holder that sits idle: does anyone wait for the device (another run or this one)?"""
        return bool(_waiters(self.path, self.STALE))

    def __enter__(self):
        return self.take()

    def __exit__(self, *exc):
        self.give()
        return False
