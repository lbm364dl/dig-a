"""R133, the first part: reading as dig-a's own job. The plan writes how each kind of page is read, in a form dig-a can run, and dig-a
reads what is missing with no agent in between; it says which units have all their pages read (a unit can be handed out then).

The reading plan, `method/read.toml` of the book (or a file given with --spec):

    [[read]]
    pages = "25-36, 40-41, 44"           # pdf pages
    as = "crops"                         # the element each page's reading goes to (SLUG/pN/AS)
    hint = "hint-crop-tables.txt"        # a hint file in the book's folder (optional)
    reader = "diga-suite:4bit"           # default: dig-a's own model when available (else vlm), or vlm:PROVIDER[:MODEL], or readers.toml
    times = 2                            # readings of this reader the page needs (1 by default)
    kind = "table"                       # table (default) or text
    box = "40 120 960 520"               # one region of the page (permille, or region:N of dig-a layout), as `read --box` (optional)
    role = "witness"                     # base or witness (optional: the first entry naming a page and element is its base)
    doubts = false                       # a witness: whether its differences open doubts (false by default: kept and compared, `--trial`)

An entry may come twice for the same pages with another reader (a second reader of another family where the book's trial found it
useful). A page is read when every entry that names it has its readings: kept readings of the element by that reader, whatever
their hint (the hint is not compared: a page already read with another hint counts; read it again by hand if the hint changed).
A page's readers are read one after the other in the plan's order, its base first: the base makes the element and is what the
others are compared with. A witness is added as a trial reading unless its entry says `doubts = true`: kept, compared and counted,
`dig-a readings` aligns it with the others, and it opens no doubt by itself. A witness whose base could not be read waits: it
never becomes the base. Two panels or two tables of one page are two entries with their own `as` and `box`.

`dig-a stream SLUG --dry-run` lists what is missing, by unit; `dig-a stream SLUG` reads it, side by side (`--parallel`, one
`dig-a read` process a page and entry: the gateway's pool and the GPU's queue share the turns with every other run), holding only
the pages it is reading, and writes one line a reading done to the book's cache (`stream.jsonl`). Not built yet: the runner starting
it by itself and handing a unit out when `ready` says so; a page lock that units' own `read` respects.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent import futures as cf
from pathlib import Path

from . import lib, readers
from .element import Element


def spec_path(slug: str, given: str | None = None) -> Path:
    return Path(given) if given else lib.source_dir(slug) / "method" / "read.toml"


def pages_of(text) -> list[int]:
    """'25-36, 40-41, 44' (or a list of numbers) -> [25, …, 36, 40, 41, 44]."""
    if isinstance(text, list):
        return [int(x) for x in text]
    out: list[int] = []
    for part in str(text).replace(";", ",").split(","):
        part = part.strip().lower().removeprefix("pdf").strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def load(slug: str, given: str | None = None) -> list[dict]:
    """The reading plan's entries: [{pages, as, hint, reader, times, kind}]."""
    import tomllib
    p = spec_path(slug, given)
    if not p.exists():
        raise lib.DigaError(f"{slug} has no reading plan ({p}): the plan writes how each kind of page is read, in [[read]] entries "
                             f"(pages, as, hint, reader, times, kind: docs/commands.md `stream`)")
    d = tomllib.loads(p.read_text(encoding="utf-8"))
    out = []
    known = {"pages", "as", "hint", "reader", "times", "kind", "box", "role", "doubts"}
    for i, e in enumerate(d.get("read") or []):
        if not e.get("pages") or not e.get("as"):
            raise lib.DigaError(f"{p}: entry {i + 1} needs pages and as")
        if set(e) - known:
            raise lib.DigaError(f"{p}: entry {i + 1}: {', '.join(sorted(set(e) - known))} is not a key of a reading-plan entry "
                                 f"({', '.join(sorted(known))})")
        hint = e.get("hint")
        if hint and not (lib.source_dir(slug) / hint).exists():
            raise lib.DigaError(f"{p}: entry {i + 1}: no hint file {hint} in the book's folder")
        role = e.get("role")
        if role not in (None, "base", "witness"):
            raise lib.DigaError(f"{p}: entry {i + 1}: role {role!r}: base or witness")
        kind = str(e.get("kind") or "table")
        reader = str(e.get("reader") or readers.default_reader(kind))
        out.append({"pages": pages_of(e["pages"]), "as": str(e["as"]), "hint": hint, "reader": reader,
                    "times": int(e.get("times") or 1), "kind": kind, "box": _box_of(p, i, e.get("box")),
                    "role": role, "doubts": bool(e.get("doubts", False)), "order": i})
    return out


def _box_of(p, i: int, box) -> list[str] | None:
    """An entry's box as `read --box` takes it: four numbers (permille of the page) or region:N[+PAD]."""
    import re
    if box is None:
        return None
    given = [str(t) for t in box] if isinstance(box, list) else [t for t in re.split(r"[\s,;]+", str(box).strip()) if t]
    if len(given) == 1 and re.fullmatch(r"region:\d+(\+\d+(\.\d+)?)?", given[0]):
        return given
    if len(given) == 4 and all(re.fullmatch(r"\d+(\.\d+)?", t) and float(t) <= 1000 for t in given):
        return given
    raise lib.DigaError(f"{p}: entry {i + 1}: box {box!r}: x0 y0 x1 y1 in permille of the page, or region:N of dig-a layout")


LOCAL_MODEL_MAX_PARALLEL = 4          # matches llama-server -np 4 so local streams do not stampede the GPU lock


def _family(reader: str) -> str:
    """Canonical reader identity for matching kept readings: 'vlm' for vlm*, 'diga-suite' for diga-suite*, 'diga-vlm' for diga-vlm*, else the reader's own name."""
    head = str(reader or "").split(":")[0]
    if head in ("vlm", "diga-suite", "diga-vlm"):
        return head
    return str(reader or "")


def _is_local_reader(reader: str) -> bool:
    """Whether `reader` is one of dig-a's local neural readers (`diga-*`)."""
    return readers.is_custom(reader) or str(reader or "").startswith("diga-")


def _effective_parallel(tasks: list[dict], parallel: int, max_local_parallel: int | None = None) -> int:
    """Worker count for `run`: caps all-local `diga-*` streams to `min(parallel, 4)` unless overridden."""
    workers = max(1, int(parallel))
    if not tasks or not all(_is_local_reader(t.get("reader") or "") for t in tasks):
        return workers
    if max_local_parallel is not None:
        return workers if max_local_parallel <= 0 else min(workers, max_local_parallel)
    override = os.environ.get("DIGA_LOCAL_STREAM_PARALLEL", "").strip()
    if override:
        if override.lower() in ("0", "off", "none", "false", "no"):
            return workers
        try:
            return min(workers, max(1, int(override)))
        except ValueError:
            pass
    return min(workers, LOCAL_MODEL_MAX_PARALLEL)


def have(slug: str, page: int, element: str, reader: str) -> int:
    """Kept readings (not retired) of SLUG/pN/ELEMENT by this reader."""
    el = Element(lib.Ref(lib.source(slug)["slug"], page, element))
    if not el.exists():
        return 0
    gone = el.retired_readings()
    want = _family(reader)
    n = 0
    for e in el.events():          # each read is an event: two identical readings share one file (c021) and still count twice
        if e["event"] != "reading" or e["reading"] in gone:
            continue
        r = e.get("reader") or (el.reading(e["reading"]).get("method") or {}).get("reader") or ""
        n += _family(r) == want
    return n


def todo(slug: str, entries: list[dict], pages: set | None = None) -> list[dict]:
    """[{page, as, reader, hint, kind, have, need}] for every page and entry, in page order."""
    want: dict = {}
    for e in entries:          # two entries naming one page, element and reader count the same readings: the larger number holds
        for p in e["pages"]:
            if pages and p not in pages:
                continue
            k = (p, e["as"], e["reader"])
            if k not in want or e["times"] > want[k]["times"]:
                want[k] = e
    roles: dict = {}           # (page, element) -> its base reader: the one an entry calls base, else the first entry naming it
    for (p, el, reader), e in sorted(want.items(), key=lambda kv: kv[1].get("order", 0)):
        if e.get("role") == "base":
            if roles.get((p, el), (None, False))[1] and roles[(p, el)][0] != reader:
                raise lib.DigaError(f"the reading plan names two bases for pdf {p} {el}: {roles[(p, el)][0]} and {reader} (one base a page)")
            roles[(p, el)] = (reader, True)
        elif (p, el) not in roles and e.get("role") != "witness":
            roles[(p, el)] = (reader, False)
    out = []
    for (p, el, reader), e in want.items():
        n = have(slug, p, el, reader)
        base = roles.get((p, el), (None,))[0] == reader
        out.append({"page": p, "as": el, "reader": reader, "hint": e["hint"], "kind": e["kind"], "have": n, "need": max(0, e["times"] - n),
                    "box": e.get("box"), "role": "base" if base else "witness", "doubts": base or bool(e.get("doubts")),
                    "order": e.get("order", 0)})
    return sorted(out, key=lambda t: (t["page"], t["as"], t["role"] != "base", t["order"], t["reader"]))


def ready(slug: str, entries: list[dict]) -> list[dict]:
    """Per unit of the book's harness: {id, state, pages, missing: [page …]}: a unit whose pages the plan names and that has every
    reading the plan asks of them is ready to be handed out."""
    from . import harness as H
    tasks = todo(slug, entries)
    missing: dict = {}
    named = set()
    for t in tasks:
        named.add(t["page"])
        if t["need"]:
            missing.setdefault(t["page"], []).append(f"{t['as']}/{t['reader']} {t['have']}/{t['have'] + t['need']}")
    out = []
    for u in H.load(slug).get("unit") or []:
        if u.get("kind") == "plan":
            continue
        ps = list(u.get("pages") or [])
        out.append({"id": u["id"], "pages": ps, "in_plan": [p for p in ps if p in named], "missing": [p for p in ps if p in missing],
                    "why": {p: missing[p] for p in ps if p in missing}})
    return out


def _argv(slug: str, t: dict, k: int) -> list[str]:
    """`read` makes the element; on one that exists (read before, or by an entry of another reader just now) `reread` adds readings."""
    if Element(lib.Ref(slug, t["page"], t["as"])).exists():
        argv = [sys.executable, "-m", "diga.cli", "reread", f"{slug}/p{t['page']}/{t['as']}", "--reader", t["reader"]]
        if not t.get("doubts", True):
            argv.append("--trial")          # a witness: kept and compared, no doubt opened by it alone
    else:
        argv = [sys.executable, "-m", "diga.cli", "read", f"{slug}/p{t['page']}/{t['as']}", "--as", t["as"], "--kind", t["kind"],
                "--reader", t["reader"]]
    if t.get("box"):
        argv += ["--box", *t["box"]]
    if t["hint"]:
        argv += ["--hint-file", str(lib.source_dir(slug) / t["hint"])]
    if k > 1:
        argv += ["--times", str(k)]
    return argv


def run(slug: str, entries: list[dict], parallel: int = 6, pages: set | None = None, say=print,
        max_local_parallel: int | None = None) -> dict:
    """Read what is missing. One `dig-a read` process a page and entry (its readings at once, `--times`), `parallel` at a time.
    All-local `diga-*` streams are capped at `min(parallel, 4)` (matching `llama-server -np 4`) unless overridden.
    Returns {done, failed, secs}. Each reading done (or failed) is one line of the book's cache stream.jsonl."""
    tasks = [t for t in todo(slug, entries, pages) if t["need"]]
    log = lib.cache_dir(slug) / "stream.jsonl"
    t0 = time.time()
    done = failed = 0

    import threading
    lock = threading.Lock()

    def chain(ts):          # one page and element: its readers one after the other (the first makes the element), pages side by side
        nonlocal done, failed
        for t in ts:
            if t.get("role") == "witness" and not Element(lib.Ref(slug, t["page"], t["as"])).exists():
                with lock:                  # its base was not read: a witness never becomes the base
                    failed += 1
                    with open(log, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"at": lib.now(), "page": t["page"], "as": t["as"], "reader": t["reader"], "readings": t["need"],
                                             "ok": False, "error": "waits for its base reading"}, ensure_ascii=False) + "\n")
                    say(f"  p{t['page']}/{t['as']} {t['reader']}: not read: a witness, and the page's base reading is not there yet")
                continue
            s = time.time()
            r = subprocess.run(_argv(slug, t, t["need"]), capture_output=True, text=True, env=os.environ.copy(), timeout=3600)
            ok, tail, secs = r.returncode == 0, (r.stderr or r.stdout).strip()[-300:], time.time() - s
            with lock:
                done += t["need"] if ok else 0
                failed += 0 if ok else 1
                with open(log, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"at": lib.now(), "page": t["page"], "as": t["as"], "reader": t["reader"], "readings": t["need"],
                                         "ok": ok, "secs": round(secs, 1), **({} if ok else {"error": tail})}, ensure_ascii=False) + "\n")
                say(f"  p{t['page']}/{t['as']} {t['reader']}: " + (f"{t['need']} read ({secs:.0f} s)" if ok else f"failed: {tail}"))

    groups: dict = {}
    for t in tasks:
        groups.setdefault((t["page"], t["as"]), []).append(t)
    workers = _effective_parallel(tasks, parallel, max_local_parallel=max_local_parallel)
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for f in cf.as_completed([ex.submit(chain, ts) for ts in groups.values()]):
            f.result()
    return {"done": done, "failed": failed, "secs": round(time.time() - t0)}
