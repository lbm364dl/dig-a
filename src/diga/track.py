"""Results kept by what they read: a unit's hand-in check (`harness.verify`) and its refresh list (`refresh.checklist`) are kept with
the signature of every library file and folder they read (each file's inode, size and time; each folder's names), dig-a's code and
its settings; while all of those are as they were, the kept result (and what it printed) is given again instead of computing it.
`harness status` and `harness improve` checked every accepted unit from scratch on every call: 600-900 s on tabgencom (121 units)
and Indisch (137), three times in a book step.

What a computation reads is recorded as it runs (`recording`): every file opened (an audit hook), every path asked about (os.stat)
and every folder listed, in this thread, and in the book's own check scripts it starts (`child_env`: Python processes record theirs
through `track_site/sitecustomize.py`). Only the library's files count (dig-a's code is in the key; the pdf blobs never change), and
not its pure caches (a cache gives the same answer whatever it holds). The in-memory caches of dig-a are emptied when a recording
starts, so nothing read before it is missed. A computation that writes to the library, starts a program that is not Python, or
reads a file that changes while it runs is not kept. DIGA_MEMO=0 keeps nothing and reads nothing kept."""
from __future__ import annotations

import hashlib
import io
import json
import os
import pickle
import stat as _stat_mod
import sys
import tempfile
import threading
from pathlib import Path

from . import lib

_local = threading.local()
_lock = threading.Lock()
# one recording at a time in a process (judge 20261124T175035-judge-d56f): a wave's threads share the module caches that
# forget_memory clears and sys.stdout that a recording tees, so a second recording beside the first could keep a stale result
_compute_lock = threading.RLock()
_installed = False
_real_stat = os.stat
_real_lstat = os.lstat
PURE_CACHES = ("holding.json", "crops", "memo", "recheck.json", "repin.json", "viewer", "tmp_paddle", "run-looks.json", "transcripts",
               "glyph-reads")          # (R135: a table's reads by the book's own digits; the reader itself, glyphs/meta.json, counts)
# settings that say who or where, not what a check finds
ENV_IGNORED = {"DIGA_RUN", "DIGA_BY", "DIGA_SLOTS", "DIGA_RECHECK_WORKERS", "DIGA_COPIES", "DIGA_WAVE",
               "DIGA_PARALLEL", "DIGA_MEMO", "DIGA_MEMO_DEBUG", "DIGA_TRACK_READS", "DIGA_MAINTAINER", "DIGA_HOME"}
SITE = Path(__file__).parent / "track_site"


def enabled() -> bool:
    return os.environ.get("DIGA_MEMO") != "0"


def sig(p: str):
    """What says a file is unchanged: (inode, size, time); ("dir",) for a folder; None when nothing is there."""
    try:
        s = _real_stat(p)
    except (OSError, ValueError):
        return None
    if _stat_mod.S_ISDIR(s.st_mode):
        return ("dir",)
    return (s.st_ino, s.st_size, s.st_mtime_ns)


def listing(p: str):
    try:
        return hashlib.sha1("\0".join(sorted(os.listdir(p))).encode()).hexdigest()[:16]
    except (OSError, ValueError):
        return None


class Reads:
    def __init__(self, home: str):
        self.homes = tuple({os.path.abspath(home).rstrip("/") + "/", os.path.realpath(home).rstrip("/") + "/"})
        self.files: dict[str, object] = {}
        self.dirs: dict[str, object] = {}
        self.values: dict[tuple, str] = {}         # (function, its arguments pickled) -> hash of what it gave
        self.impure: str | None = None

    def counts(self, p: str) -> bool:
        h = next((h for h in self.homes if p.startswith(h)), None)
        if h is None:
            return False
        rest = p[len(h):].split("/")
        if rest[0] == "blobs":                        # content-addressed: a blob never changes
            return False
        return not (rest[0] == "cache" and len(rest) > 2 and rest[2] in PURE_CACHES)

    def file(self, p: str, write: bool = False):
        p = os.path.abspath(p)
        if not self.counts(p):
            return
        if write:
            self.impure = self.impure or f"wrote {p}"
        elif p not in self.files:
            self.files[p] = sig(p)

    def dir(self, p: str):
        p = os.path.abspath(p)
        if self.counts(p) and p not in self.dirs:
            self.dirs[p] = listing(p)


def _stack() -> list:
    return getattr(_local, "stack", None) or []


def _path(x):
    if isinstance(x, (str, bytes, os.PathLike)):
        try:
            x = os.fsdecode(x)
        except (TypeError, ValueError):
            return None
        return x
    return None


_WRITES = [0]          # files this process opened to write (a value worked out before one is not used again: _value_now)


def _hook(event, args):
    if event == "open" and (any(c in str(args[1]) for c in "wax+") if args[1] is not None else
                            bool((args[2] if len(args) > 2 else 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))):
        _WRITES[0] += 1
    st = getattr(_local, "stack", None)
    if not st or getattr(_local, "busy", False):
        return
    _local.busy = True               # what recording does itself (a folder's listing) is not recorded
    try:
        _record(st, event, args)
    finally:
        _local.busy = False


def _record(st, event, args):
    if event == "open":
        p = _path(args[0])
        if p is None:
            return
        mode, flags = args[1], args[2] if len(args) > 2 else 0
        write = (any(c in str(mode) for c in "wax+") if mode is not None
                 else bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC)))
        for r in st:
            r.file(p, write)
    elif event in ("os.listdir", "os.scandir"):
        p = _path(args[0]) if args and args[0] is not None else "."
        if p is not None:
            for r in st:
                r.dir(p)
    elif event == "stat":
        p = _path(args[0])
        if p is not None:
            for r in st:
                r.file(p)


def _stat_rec(path, *a, **k):
    st = getattr(_local, "stack", None)
    if st and not getattr(_local, "busy", False):
        _hook("stat", (path,))
    return _real_stat(path, *a, **k)


def _lstat_rec(path, *a, **k):
    st = getattr(_local, "stack", None)
    if st and not getattr(_local, "busy", False):
        _hook("stat", (path,))
    return _real_lstat(path, *a, **k)


def _install():
    global _installed
    with _lock:
        if _installed:
            return
        sys.addaudithook(_hook)
        os.stat = _stat_rec
        os.lstat = _lstat_rec
        _installed = True


KEEP_CACHES = ("LOCK", "STARTED", "TOCHECK", "ENGINE")
_EMPTY_AT_START: dict = {}


def _caches_of(mod) -> list[str]:
    """The module's caches: its dicts that start empty (`_NAME: dict = {}` or `_NAME = {}` at the top level of its file)."""
    import re
    f = getattr(mod, "__file__", None)
    if f not in _EMPTY_AT_START:
        try:
            src = Path(f).read_text(encoding="utf-8")
        except (OSError, TypeError):
            src = ""
        _EMPTY_AT_START[f] = [n for n in re.findall(r"^(_[A-Z][A-Z0-9_]*)\s*(?::\s*dict[^=]*)?=\s*\{\}", src, re.M)
                              if not any(k in n for k in KEEP_CACHES)]
    return _EMPTY_AT_START[f]


def forget_memory():
    """Empty dig-a's in-memory caches (each module's dicts that start empty): a value one holds was read before the recording."""
    for name, mod in list(sys.modules.items()):
        if not name.startswith("diga.") or mod is None or name == "diga.track":
            continue
        for attr in _caches_of(mod):
            v = getattr(mod, attr, None)
            if isinstance(v, dict):
                try:
                    v.clear()
                except Exception:          # noqa: BLE001
                    pass


class recording:
    """`with recording() as r:` records into r what this thread reads of the library (r.files, r.dirs) until the block ends."""

    def __init__(self):
        self.r = Reads(str(lib.home()))

    def __enter__(self) -> Reads:
        _install()
        forget_memory()
        if not hasattr(_local, "stack"):
            _local.stack = []
        _local.stack.append(self.r)
        return self.r

    def __exit__(self, *exc):
        _local.stack.remove(self.r)
        return False


# ---- a value read whole, instead of the files it comes from -------------------------------------------------------------------

def _fname(fn) -> str:
    return f"{fn.__module__}:{fn.__qualname__}"


def _digest(v) -> str:
    return hashlib.sha1(pickle.dumps(v, protocol=4)).hexdigest()[:20]


def value(fn, *args):
    """fn(*args), and what the computation being recorded depends on is its result, not the files fn read: a unit's events out of the
    book's whole harness log, the book's index of equations and figures out of every element of the book. The kept result stands
    while fn gives the same again (fn must be a module's function, its arguments picklable)."""
    st = _stack()
    if not st:
        return fn(*args)
    _local.stack = []                  # what fn reads is not recorded: its result is
    try:
        got = fn(*args)
    finally:
        _local.stack = st
    try:
        k = (_fname(fn), pickle.dumps(args, protocol=4))
        d = _digest(got)
    except Exception as e:          # noqa: BLE001  (a value that cannot be named: the computation is not kept)
        for r in st:
            r.impure = r.impure or f"a value of {fn.__name__} that cannot be kept ({type(e).__name__})"
        return got
    for r in st:
        if r.values.setdefault(k, d) != d:
            r.impure = r.impure or f"{fn.__name__} gave two answers"
    return got


def _call(name: str, args: bytes):
    import importlib
    mod, _, qual = name.partition(":")
    fn = importlib.import_module(mod)
    for part in qual.split("."):
        fn = getattr(fn, part)
    return fn(*pickle.loads(args))


# ---- programs the computation starts (the book's own checks) ------------------------------------------------------------------

def child_env(base: dict | None = None) -> tuple[dict, str | None]:
    """The environment for a program the recorded computation starts, and the folder its Python processes write what they read to
    (None when nothing is being recorded)."""
    env = dict(os.environ if base is None else base)
    if not _stack():
        return env, None
    d = tempfile.mkdtemp(prefix="diga-reads-")
    env["DIGA_TRACK_READS"] = d
    env["PYTHONPATH"] = str(SITE) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env, d


PYTHONISH = ("python", "dig-a")


def is_python_cmd(cmd: str) -> bool:
    import shlex
    try:
        first = shlex.split(cmd)[0]
    except (ValueError, IndexError):
        return False
    return os.path.basename(first).startswith(PYTHONISH)


def merge_children(d: str | None, cmd: str):
    """What the started programs read, into the recordings under way; a program that is not Python (or wrote nothing down) makes the
    computation one that is not kept."""
    import shutil
    if d is None:
        return
    try:
        got = []
        for f in Path(d).glob("*.json"):
            try:
                got.append(json.loads(f.read_text()))
            except (OSError, ValueError):
                pass
        for r in _stack():
            if not is_python_cmd(cmd) or not got:
                r.impure = r.impure or f"started a program whose reads are not known: {cmd[:80]}"
            for g in got:
                if g.get("untracked"):
                    r.impure = r.impure or f"a check started {g['untracked'][:80]}"
                for p, s in (g.get("files") or {}).items():
                    p = os.path.abspath(p)
                    if r.counts(p):
                        s = tuple(s) if isinstance(s, list) else s
                        if p not in r.files:
                            r.files[p] = s
                        elif r.files[p] != s:
                            r.impure = r.impure or f"{p} changed while it was read"
                for p in g.get("wrote") or []:
                    if r.counts(os.path.abspath(p)):
                        r.impure = r.impure or f"a check wrote {p}"
                for p, s in (g.get("dirs") or {}).items():
                    p = os.path.abspath(p)
                    if r.counts(p) and p not in r.dirs:
                        r.dirs[p] = s
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---- the kept results ------------------------------------------------------------------------------------------------------------

_CODE: list = []


def code_version() -> str:
    """dig-a's code as it is in this process (every .py and .toml of the package: a change to a check reruns every unit)."""
    if not _CODE:
        root = Path(__file__).resolve().parent
        h = hashlib.sha1()
        for p in sorted(list(root.rglob("*.py")) + list(root.rglob("*.toml"))):
            if "__pycache__" in p.parts:
                continue
            try:
                h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes())
            except OSError:
                pass
        h.update(sys.version.encode())
        _CODE.append(h.hexdigest()[:16])
    return _CODE[0]


def env_version() -> str:
    keep = sorted((k, v) for k, v in os.environ.items() if k.startswith("DIGA_") and k not in ENV_IGNORED)
    return hashlib.sha1(repr(keep).encode()).hexdigest()[:12]


def _store(slug: str, kind: str) -> Path:
    return lib.home() / "cache" / lib.source(slug)["slug"] / "memo" / kind


def changed(entry: dict) -> str | None:
    """The first of what the kept result read that is not as it was (None: all as it was)."""
    deps = entry.get("deps") or {}
    for p, s in (deps.get("files") or {}).items():
        if sig(p) != s:
            return p
    for p, s in (deps.get("dirs") or {}).items():
        if listing(p) != s:
            return p + "/"
    for (name, args), d in (deps.get("values") or {}).items():
        try:
            if _value_now(name, args) != d:
                return name
        except Exception:          # noqa: BLE001
            return name
    return None


VALUE_FRESH = 5.0       # seconds a value worked out to check kept results serves the next ones (a book's index, 121 units)
_VALUES_NOW: dict = {}


def _value_now(name: str, args: bytes) -> str:
    """A value's digest now; one worked out in the last few seconds serves again unless this process wrote a file since (what other
    processes change meanwhile is as if this command had looked a moment earlier)."""
    import time
    _install()
    k = (name, args)
    hit = _VALUES_NOW.get(k)
    if hit and time.monotonic() - hit[0] < VALUE_FRESH and hit[2] == _WRITES[0]:
        return hit[1]
    d = _digest(_call(name, args))
    if len(_VALUES_NOW) > 5000:
        _VALUES_NOW.clear()
    _VALUES_NOW[k] = (time.monotonic(), d, _WRITES[0])
    return d


def valid(entry: dict) -> bool:
    return changed(entry) is None


class _Tee(io.TextIOBase):
    def __init__(self, out):
        self.out, self.buf = out, io.StringIO()

    def write(self, s):
        self.buf.write(s)
        return self.out.write(s)

    def flush(self):
        self.out.flush()

    def isatty(self):
        return False


STATS = {"hit": 0, "miss": 0, "kept": 0, "not_kept": 0}


def _entry_path(slug: str, kind: str, key) -> Path:
    name = hashlib.sha1(pickle.dumps((key, code_version(), env_version()), protocol=4)).hexdigest()[:24]
    return _store(slug, kind) / f"{name}.pkl"


def _load(path: Path):
    try:
        return pickle.loads(path.read_bytes()) if path.exists() else None
    except Exception:          # noqa: BLE001
        return None


def kept(slug: str, kind: str, key):
    """The result kept for `key` when all it read is as it was, as (result,); None when there is none (or it printed something,
    which `cached` says again)."""
    if not enabled():
        return None
    try:
        e = _load(_entry_path(slug, kind, key))
    except Exception:          # noqa: BLE001
        return None
    if e is None or e.get("out") or e.get("err") or not valid(e):
        return None
    STATS["hit"] += 1
    return (pickle.loads(e["result"]),)


def cached(slug: str, kind: str, key, compute):
    """compute() once for `key` while what it read is unchanged; the result and what it printed (stdout, stderr) given again after.
    `key` is what the call is given (a unit, its flags): with dig-a's code and settings it names the kept result."""
    if not enabled():
        return compute()
    try:
        path = _entry_path(slug, kind, key)
    except Exception:          # noqa: BLE001  (a key that cannot be named: computed as always)
        return compute()
    entry = _load(path)
    if entry is not None and os.environ.get("DIGA_MEMO_DEBUG"):
        print(f"memo {kind}: {changed(entry) or 'unchanged'}", file=sys.stderr)
    if entry is not None and valid(entry):
        STATS["hit"] += 1
        if entry.get("out"):
            sys.stdout.write(entry["out"])
            sys.stdout.flush()
        if entry.get("err"):
            sys.stderr.write(entry["err"])
            sys.stderr.flush()
        return pickle.loads(entry["result"])
    with _compute_lock:
        return _compute_and_keep(path, kind, compute)


def _compute_and_keep(path, kind, compute):
    """The miss of `cached`, under the process's one recording lock."""
    STATS["miss"] += 1
    out, err = sys.stdout, sys.stderr
    to, te = _Tee(out), _Tee(err)
    sys.stdout, sys.stderr = to, te
    try:
        with recording() as r:
            result = compute()
    finally:
        sys.stdout, sys.stderr = out, err
    # what changed while it was read (by another process, or by the computation itself) is not kept
    if r.impure is None:
        for p, s in r.files.items():
            if sig(p) != s:
                r.impure = f"{p} changed while it was read"
                break
    if r.impure is None:
        for p, s in r.dirs.items():
            if listing(p) != s:
                r.impure = f"{p} changed while it was listed"
                break
    if r.impure is not None:
        STATS["not_kept"] += 1
        return result
    try:
        blob = pickle.dumps({"deps": {"files": r.files, "dirs": r.dirs, "values": r.values}, "result": pickle.dumps(result, protocol=4),
                             "out": to.buf.getvalue(), "err": te.buf.getvalue(), "at": lib.now(), "kind": kind}, protocol=4)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)
        STATS["kept"] += 1
    except Exception:          # noqa: BLE001  (a result that cannot be kept is only slower next time)
        pass
    return result
