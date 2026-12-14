"""Loaded by every Python process a recorded dig-a computation starts (diga.track.child_env puts this folder first on PYTHONPATH):
when DIGA_TRACK_READS names a folder, the files this process opens, the paths it asks about and the folders it lists are written
there when it ends, as JSON, with each file's signature when it was first seen; a program it starts that is not Python is named
(`untracked`): what that one reads is not known. Self-contained: it imports nothing of dig-a."""
import os

_DIR = os.environ.get("DIGA_TRACK_READS")

if _DIR:
    import atexit
    import hashlib
    import json
    import stat as _st
    import sys

    _files, _dirs, _wrote, _untracked = {}, {}, set(), []
    _real_stat = os.stat
    _skip = tuple(p for p in {sys.prefix, sys.base_prefix, sys.exec_prefix} if p)

    def _sig(p):
        try:
            s = _real_stat(p)
        except (OSError, ValueError):
            return None
        return ["dir"] if _st.S_ISDIR(s.st_mode) else [s.st_ino, s.st_size, s.st_mtime_ns]

    def _abs(x):
        try:
            p = os.fsdecode(x) if isinstance(x, (str, bytes, os.PathLike)) else None
        except (TypeError, ValueError):
            return None
        if p is None or p.endswith(".pyc"):
            return None
        p = os.path.abspath(p)
        return None if p.startswith(_skip) else p

    def _file(x, write=False):
        p = _abs(x)
        if p is None:
            return
        if write:
            _wrote.add(p)
        elif p not in _files:
            _files[p] = _sig(p)

    import threading
    _tl = threading.local()

    def _hook(event, args):
        if getattr(_tl, "busy", False):        # what this hook does itself (a folder's listing) is not recorded
            return
        _tl.busy = True
        try:
            _record(event, args)
        except Exception:          # noqa: BLE001  (recording never breaks the program)
            pass
        finally:
            _tl.busy = False

    def _record(event, args):
        if event == "open":
            mode, flags = args[1], (args[2] if len(args) > 2 else 0)
            write = (any(c in str(mode) for c in "wax+") if mode is not None
                     else bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC)))
            _file(args[0], write)
        elif event in ("os.listdir", "os.scandir"):
            p = _abs(args[0] if args and args[0] is not None else ".")
            if p and p not in _dirs:
                try:
                    _dirs[p] = hashlib.sha1("\0".join(sorted(os.listdir(p))).encode()).hexdigest()[:16]
                except (OSError, ValueError):
                    _dirs[p] = None
        elif event in ("subprocess.Popen", "os.posix_spawn", "os.exec", "os.system", "os.spawn"):
            prog = args[0] if event != "subprocess.Popen" else (args[0] or (args[1][0] if isinstance(args[1], (list, tuple)) and args[1] else args[1]))
            name = os.path.basename(os.fsdecode(prog)) if isinstance(prog, (str, bytes, os.PathLike)) else str(prog)
            if event == "os.system" or not name.startswith(("python", "dig-a")):
                _untracked.append(str(prog)[:200])

    def _stat(path, *a, **k):
        if not getattr(_tl, "busy", False):
            _tl.busy = True
            try:
                _file(path)
            except Exception:      # noqa: BLE001
                pass
            finally:
                _tl.busy = False
        return _real_stat(path, *a, **k)

    def _dump():
        try:
            out = os.path.join(_DIR, f"{os.getpid()}.json")
            with open(out + ".tmp", "w") as f:
                json.dump({"files": _files, "dirs": _dirs, "wrote": sorted(_wrote),
                           "untracked": _untracked[0] if _untracked else None}, f)
            os.replace(out + ".tmp", out)
        except Exception:          # noqa: BLE001
            pass

    sys.addaudithook(_hook)
    os.stat = _stat
    atexit.register(_dump)
