"""Which books' data reach each branch of dig-a's deterministic code.

Replays the library's stored elements through dig-a's read-only commands (in process, one process per book or per shard of a
book), with branch coverage on and one coverage context per (book, command). Then says, per branch arc of src/diga, how many
books reach it and which: no book (dead on real data, or not driven), one book (a special case in a general tool: a candidate),
three or more (general on the evidence).

The real library is never written: each book is copied (its sources, its runs without transcripts, its non-image caches, its
PDF) into a scratch library and DIGA_HOME points there; an audit hook refuses any write under the real library or the
repository, any subprocess and any network connection, so no reader, OCR engine or agent can start. A book's own [done] shell
checks (harness.toml) are taken as passing, unrun. Commands that change a book run on the copy only, as the maintainer.

Per book: the book-wide listings (BOOK_CMDS), the copy's writing backfills (WRITING_BOOK_CMDS), hand-in verify of up to
--max-units accepted units, the refresh checklist of up to --max-refresh-units, coverage of the sampled elements' pages, and the
per-element commands (ELEMENT_CMDS, plus `trace` on its first cell) on up to --max-elements elements spread evenly over the book.

  python tools/branch_reach.py run --scratch DIR [--books a,b] [--jobs 6] [--max-elements 200] [--max-units 30]
  python tools/branch_reach.py report --scratch DIR [--tests TESTS.cov] [--out MAP]
  python tools/branch_reach.py report --functions NAME... [--map MAP]   (from the last map: which books reach these functions)
  python tools/branch_reach.py compare DIR_A DIR_B --books a,b      (reproducibility: same arcs per book)
  python tools/branch_reach.py census                              (event kinds per book in every stored record)

--scratch (the books' working copies and the coverage data) must be outside the library and the repository: run refuses one
inside either. The map (report's output) goes to MAP, by default a new run folder library/runs/_project/<time>-branch-reach/,
never the repository; it is regenerated on demand (a full run: hours) and `report --functions` reads the newest one. In it:
arcs.jsonl (every branch arc of a function some book entered: books, commands, tested), no_book.json and one_book.json (groups
by function, and by book, with their lines and arcs), modules.json / modules.tsv (shares per module), unentered.json (functions
no book entered, with how often their name is written elsewhere), summary.json.

`coverage` is not one of dig-a's dependencies: pip install -e ".[reach]" (or pip install coverage) in the Python that runs this,
or a venv of its own with coverage and a .pth file naming dig-a's site-packages.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PKG = SRC / "diga"
PURE = {"holding.json", "crops", "memo", "recheck.json", "repin.json", "viewer", "tmp_paddle", "run-looks.json", "transcripts",
        "glyph-reads"}
SHARED_FILES = ["readers.toml", "shared.toml", "progress.jsonl", "project-log.jsonl"]
SHARED_DIRS = ["answers", "gazetteer", "geo"]
BOOK_CMDS = [
    ("status", ["status", "{slug}"]),
    ("numbers", ["numbers", "{slug}"]),
    ("issues", ["issues", "{slug}", "--all"]),
    ("issues-weight", ["issues", "{slug}", "--by-weight"]),
    ("quality", ["quality", "{slug}"]),
    ("waits", ["waits", "{slug}"]),
    ("contents", ["contents", "{slug}"]),
    ("explain-sums", ["explain-sums", "{slug}", "--list"]),
    ("cite-uncited", ["cite", "{slug}", "--uncited"]),
    ("reasons-coverage", ["reasons", "{slug}", "--coverage"]),
    ("reasons-other", ["reasons", "{slug}", "--other"]),
    ("refs-book", ["refs", "{slug}", "--list"]),
    ("refs-unexplained", ["refs", "{slug}", "--unexplained"]),
    ("waits-said", ["waits", "{slug}", "--said"]),
    ("structure-backfill", ["structure", "{slug}", "--backfill"]),
]
WRITING_BOOK_CMDS = [
    ("w:explain-sums", ["explain-sums", "{slug}", "--write"]),
    ("w:reasons-backfill", ["reasons", "{slug}", "--backfill"]),
    ("w:cite-backfill", ["cite", "{slug}", "--backfill"]),
    ("w:cite-marks", ["cite", "{slug}", "--marks"]),
    ("w:waits-backfill", ["waits", "{slug}", "--backfill", "--write"]),
]
UNIT_CMDS = [("handin-verify", ["harness", "done", "{slug}", "{unit}", "--dry-run"])]
REFRESH_CMDS = [("refresh-list-unit", ["harness", "refresh-list", "{slug}", "{unit}"])]
PAGE_CMDS = [("coverage", ["coverage", "{page}"])]
ELEMENT_CMDS = [
    ("show", ["show", "{ref}"]),
    ("check", ["check", "{ref}", "--dry-run"]),
    ("structure", ["structure", "{ref}"]),
    ("structure-propose", ["structure", "{ref}", "--propose"]),
    ("readings", ["readings", "{ref}"]),
    ("refs", ["refs", "{ref}"]),
    ("slips", ["slips", "{ref}"]),
    ("first-look-list", ["first-look", "{ref}", "--list"]),
    ("export", ["export", "{ref}", "--out", "{out}"]),
]


def library_default() -> Path:
    if os.environ.get("BRANCH_REACH_LIBRARY"):
        return Path(os.environ["BRANCH_REACH_LIBRARY"])
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    return ((REPO / common).resolve().parent if common else REPO) / "library"


def books_with_elements(library: Path) -> list[str]:
    out = []
    for d in sorted((library / "sources").iterdir()):
        if (d / "source.json").exists() and any((d / "pages").glob("*/*/events.jsonl")):
            out.append(d.name)
    return out


def _copy_tree(src: Path, dst: Path, skip_top=(), keep=lambda p: True):
    for root, dirs, files in os.walk(src):
        r = Path(root)
        rel = r.relative_to(src)
        if rel == Path("."):
            dirs[:] = [d for d in dirs if d not in skip_top]
            files = [f for f in files if f not in skip_top]
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in files:
            p = r / f
            if keep(p):
                shutil.copy2(p, dst / rel / f)


def prepare(library: Path, home: Path, slug: str) -> None:
    if home.exists():
        shutil.rmtree(home)
    (home / "sources").mkdir(parents=True)
    _copy_tree(library / "sources" / slug, home / "sources" / slug)
    if (library / "cache" / slug).exists():
        _copy_tree(library / "cache" / slug, home / "cache" / slug, skip_top=PURE, keep=lambda p: p.suffix != ".png")
    if (library / "runs" / slug).exists():
        _copy_tree(library / "runs" / slug, home / "runs" / slug,
                   keep=lambda p: p.suffix != ".jsonl" and p.stat().st_size < (2 << 20))
    for f in SHARED_FILES:
        if (library / f).exists():
            shutil.copy2(library / f, home / f)
    for d in SHARED_DIRS:
        if (library / d).exists():
            _copy_tree(library / d, home / d)
    src = json.loads((library / "sources" / slug / "source.json").read_text(encoding="utf-8"))
    blob = library / "blobs" / f"{src.get('sha256')}.pdf"
    if blob.exists():
        (home / "blobs").mkdir(exist_ok=True)
        shutil.copy2(blob, home / "blobs" / blob.name)


def guard(forbidden: list[str], blocked: list) -> None:
    roots = [os.path.realpath(f) + os.sep for f in forbidden]
    wflags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def bad(p) -> bool:
        if isinstance(p, int) or p is None:
            return False
        try:
            rp = os.path.realpath(os.fsdecode(p)) + os.sep
        except Exception:
            return False
        return any(rp.startswith(r) for r in roots)

    def hook(event, args):
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & wflags)
            if writing and bad(path):
                raise PermissionError(f"branch_reach: write refused under the real library or repository: {path}")
        elif event in ("os.rename", "os.replace", "os.link", "os.symlink"):
            if bad(args[0]) or bad(args[1]):
                raise PermissionError(f"branch_reach: {event} refused: {args[:2]}")
        elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.utime", "shutil.rmtree", "os.chown"):
            if bad(args[0]):
                raise PermissionError(f"branch_reach: {event} refused: {args[0]}")
        elif event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "pty.spawn"):
            blocked.append(event)
            raise PermissionError(f"branch_reach: {event} refused (no subprocess in a replay)")
        elif event in ("socket.connect", "socket.getaddrinfo", "urllib.Request", "http.client.connect"):
            blocked.append(event)
            raise PermissionError(f"branch_reach: {event} refused (no network in a replay)")

    sys.addaudithook(hook)


def spread(xs: list, n: int) -> list:
    if n <= 0 or len(xs) <= n:
        return list(xs)
    return [xs[(i * len(xs)) // n] for i in range(n)]


def drive(slug: str, home: Path, data_file: Path, shard: int, shards: int, library: Path, log: Path,
          max_elements: int = 0, max_units: int = 0, max_refresh_units: int = 0) -> dict:
    os.environ.update({"DIGA_HOME": str(home), "DIGA_MEMO": os.environ.get("BRANCH_REACH_MEMO", "1"), "DIGA_RECHECK_WORKERS": "1",
                       "PYTHONDONTWRITEBYTECODE": "1"})
    for k in ("DIGA_RUN", "DIGA_BY", "DIGA_MAINTAINER"):
        os.environ.pop(k, None)
    os.chdir(home)
    blocked: list = []
    guard([str(library), str(REPO)], blocked)
    import coverage
    if data_file.exists():
        data_file.unlink()
    cov = coverage.Coverage(data_file=str(data_file), branch=True, source=[str(PKG)], config_file=False)
    cov.start()
    cov.switch_context(f"{slug}|import")
    from diga import cli, harness
    stubbed: list = []
    real_run = subprocess.run

    def book_check_passes(cmd, *args, **kw):
        if kw.get("shell"):
            stubbed.append(str(cmd)[:160])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, *args, **kw)

    subprocess.run = book_check_passes
    from diga.element import all_elements
    out = open(log, "w", encoding="utf-8", buffering=1)
    import faulthandler, signal
    faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True)
    counts: dict = defaultdict(lambda: [0, 0, 0.0])

    def run(ctx: str, argv: list[str]) -> None:
        cov.switch_context(f"{slug}|{ctx}")
        t = time.time()
        buf = io.StringIO()
        rc = None
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                rc = cli.main(argv)
            except SystemExit as e:
                rc = e.code
            except BaseException as e:
                rc = f"{type(e).__name__}: {str(e)[:200]}"
        counts[ctx][0] += 1
        counts[ctx][1] += rc not in (0, None)
        counts[ctx][2] += time.time() - t
        out.write(f"### {' '.join(argv)} -> {rc} [{time.time() - t:.1f} s]\n{buf.getvalue()[-4000:]}\n")

    all_els = all_elements(slug)
    els = spread(all_els, max_elements)
    pages = sorted({e.ref.page for e in els})
    try:
        _h, st, _x = harness.state(slug)
        all_units = [uid for uid, u in st.items() if u["state"] == "done"]
    except Exception:
        all_units = []
    units = spread(all_units, max_units)
    refresh_units = spread([u for u in all_units if st[u]["unit"].get("kind") != "plan"], max_refresh_units)
    xdir = home / "exports"
    xdir.mkdir(exist_ok=True)
    if shard == 0:
        for ctx, argv in BOOK_CMDS:
            run(ctx, [a.format(slug=slug) for a in argv])
    for i, uid in enumerate(units):
        if i % shards == shard:
            os.environ["DIGA_MAINTAINER"] = "branch_reach replay on a scratch copy"
            for ctx, argv in UNIT_CMDS:
                run(ctx, [a.format(slug=slug, unit=uid) for a in argv])
            os.environ.pop("DIGA_MAINTAINER", None)
    for i, uid in enumerate(refresh_units):
        if i % shards == shard:
            for ctx, argv in REFRESH_CMDS:
                run(ctx, [a.format(slug=slug, unit=uid) for a in argv])
    for i, p in enumerate(pages):
        if i % shards == shard:
            for ctx, argv in PAGE_CMDS:
                run(ctx, [a.format(page=f"{slug}/p{p}") for a in argv])
    for i, e in enumerate(els):
        if i % shards == shard:
            ref = str(e.ref)
            for ctx, argv in ELEMENT_CMDS:
                run(ctx, [a.format(ref=ref, out=str(xdir / f"{ref.replace('/', '_')}.csv")) for a in argv])
            cell = first_cell(e)
            if cell:
                run("trace", ["trace", f"{ref}/{cell[0]}/{cell[1]}"])
    if shard == 0:
        os.environ.update({"DIGA_MAINTAINER": "branch_reach replay on a scratch copy", "DIGA_BY": "branch_reach"})
        for ctx, argv in WRITING_BOOK_CMDS:
            run(ctx, [a.format(slug=slug) for a in argv])
    cov.stop()
    cov.save()
    out.close()
    return {"slug": slug, "shard": shard, "elements": len(els), "elements_in_book": len(all_els), "units": len(units),
            "units_done_in_book": len(all_units), "refresh_units": len(refresh_units), "pages": len(pages),
            "commands": {k: {"n": v[0], "nonzero": v[1], "sec": round(v[2], 1)} for k, v in counts.items()},
            "blocked": sorted(set(blocked)), "book_checks_stubbed": len(stubbed), "book_checks": sorted(set(stubbed))[:20]}


def first_cell(e):
    try:
        st = e.state()
    except Exception:
        return None
    for rid, row in (st.get("rows") or {}).items():
        for cid, v in (row or {}).items():
            if str(v or "").strip():
                return rid, cid
    return None


def cmd_drive(a) -> int:
    res = drive(a.slug, Path(a.home), Path(a.data), a.shard, a.shards, Path(a.library), Path(a.log), a.max_elements, a.max_units,
                a.max_refresh_units)
    Path(a.meta).write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0


def _inside(p: Path, root: Path) -> bool:
    p, root = p.resolve(), root.resolve()
    return p == root or root in p.parents


def cmd_run(a) -> int:
    library = Path(a.library)
    scratch = Path(a.scratch)
    for root, what in ((library, "the library"), (REPO, "the repository")):
        if _inside(scratch, root):
            print(f"--scratch {scratch} is inside {what} ({root}): give a folder outside both (the copies are written there)",
                  file=sys.stderr)
            return 2
    books = a.books.split(",") if a.books else books_with_elements(library)
    (scratch / "data").mkdir(parents=True, exist_ok=True)
    (scratch / "logs").mkdir(parents=True, exist_ok=True)
    jobs = []
    for slug in books:
        n = sum(1 for _ in (library / "sources" / slug / "pages").glob("*/*/events.jsonl"))
        n = min(n, a.max_elements) if a.max_elements > 0 else n
        shards = max(1, -(-n // a.shard_size))
        for k in range(shards):
            jobs.append((n, slug, k, shards))
    jobs.sort(key=lambda j: -j[0] / j[3])
    t0 = time.time()

    def one(job):
        _n, slug, k, shards = job
        home = scratch / "homes" / f"{slug}.{k}"
        prepare(library, home, slug)
        tag = f"{slug}.{k}"
        cmd = [a.python, str(Path(__file__).resolve()), "drive", "--slug", slug, "--home", str(home), "--library", str(library),
               "--data", str(scratch / "data" / f"{tag}.cov"), "--shard", str(k), "--shards", str(shards),
               "--max-elements", str(a.max_elements), "--max-units", str(a.max_units),
               "--max-refresh-units", str(a.max_refresh_units),
               "--log", str(scratch / "logs" / f"{tag}.out"), "--meta", str(scratch / "logs" / f"{tag}.json")]
        env = {**os.environ, "PYTHONPATH": str(SRC), "BRANCH_REACH_MEMO": "0" if a.no_memo else "1"}
        t = time.time()
        p = subprocess.run(cmd, env=env, capture_output=True, text=True)
        (scratch / "logs" / f"{tag}.err").write_text(p.stdout + p.stderr, encoding="utf-8")
        if not a.keep_homes:
            shutil.rmtree(home, ignore_errors=True)
        print(f"{tag}: rc {p.returncode} in {time.time() - t:.0f} s ({time.time() - t0:.0f} s in all)", flush=True)
        return p.returncode

    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        rcs = list(ex.map(one, jobs))
    print(f"{len(jobs)} processes, {sum(1 for r in rcs if r)} failed, {time.time() - t0:.0f} s")
    return 0


def functions_of(path: Path) -> list[tuple[str, int, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{ch.name}"
                if not isinstance(ch, ast.ClassDef):
                    out.append((name, ch.body[0].lineno, ch.end_lineno))
                walk(ch, name + ".")
            else:
                walk(ch, prefix)

    walk(tree, "")
    return out


def innermost(funcs, line):
    best = None
    for name, a, b in funcs:
        if a <= line <= b and (best is None or a >= best[1]):
            best = (name, a, b)
    return best or ("<module>", 1, 0)


def load_reach(scratch: Path, books: list[str] | None = None):
    import coverage
    arcs: dict = defaultdict(lambda: defaultdict(set))
    lines: dict = defaultdict(lambda: defaultdict(set))
    cmds: dict = defaultdict(lambda: defaultdict(set))
    for f in sorted((scratch / "data").glob("*.cov")):
        slug = f.name.split(".")[0]
        if books and slug not in books:
            continue
        d = coverage.CoverageData(basename=str(f))
        d.read()
        for path in d.measured_files():
            rel = os.path.relpath(path, PKG)
            for ctx in d.measured_contexts():
                if not ctx:
                    continue
                d.set_query_context(ctx)
                b, c = ctx.split("|", 1)
                for arc in d.arcs(path) or []:
                    arcs[rel][arc].add(b)
                    cmds[rel][arc].add(c)
                for ln in d.lines(path) or []:
                    lines[rel][ln].add(b)
    return arcs, lines, cmds


def load_tests(data: Path | None):
    import coverage
    arcs: dict = defaultdict(set)
    lines: dict = defaultdict(set)
    if not data or not data.exists():
        return None, None
    d = coverage.CoverageData(basename=str(data))
    d.read()
    for path in d.measured_files():
        rel = os.path.relpath(path, PKG)
        arcs[rel] |= set(d.arcs(path) or [])
        lines[rel] |= set(d.lines(path) or [])
    return arcs, lines


def _name_counts() -> dict:
    import re
    out = {"src": defaultdict(int), "tests": defaultdict(int)}
    for key, root in (("src", PKG), ("tests", REPO / "tests")):
        for f in list(root.rglob("*.py")) + list(root.rglob("*.html")) + list(root.rglob("*.js")) + list(root.rglob("*.toml")):
            if "__pycache__" in f.parts:
                continue
            for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", f.read_text(encoding="utf-8", errors="replace")):
                out[key][w] += 1
    return out


def parse(path: Path):
    from coverage.parser import PythonParser
    pp = PythonParser(filename=str(path))
    pp.parse_source()
    exits = pp.exit_counts()
    return pp, set(pp.statements), {a for a in pp.arcs() if exits.get(a[0], 0) > 1}


def _band(k: int) -> str:
    return "none" if k == 0 else "one" if k == 1 else "two" if k == 2 else "general"


def _group(groups: dict, key, base: dict) -> dict:
    return groups.setdefault(key, {**base, "lines": [], "arcs": []})


def _maps(library: Path) -> list[Path]:
    return sorted(d for d in (library / "runs" / "_project").glob("*-branch-reach") if (d / "arcs.jsonl").exists())


def _matches(m: str, f: str, mod: str, fn: str) -> bool:
    return (not mod or m == mod) and (f == fn or f.endswith("." + fn))


def cmd_functions(a) -> int:
    mapd = Path(a.map) if a.map else (_maps(Path(a.library)) or [None])[-1]
    if mapd is None or not (mapd / "arcs.jsonl").exists():
        print("no map: run `branch_reach.py run` and `report` first (or give --map DIR)", file=sys.stderr)
        return 2
    want = []
    for n in a.functions:
        mod, _, fn = n.rpartition(":")
        if not mod and "." in fn and (PKG / (fn.split(".")[0] + ".py")).exists():
            mod, fn = fn.split(".", 1)
        want.append((mod and (mod if mod.endswith(".py") else mod + ".py"), fn))
    hit: dict = defaultdict(list)
    with open(mapd / "arcs.jsonl", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if any(_matches(r["module"], r["function"], mod, fn) for mod, fn in want):
                hit[(r["module"], r["function"])].append(r)
    print(f"map {mapd}")
    for mod, fn in want:
        if not any(_matches(m, f, mod, fn) for m, f in hit):
            print(f"{mod + ':' if mod else ''}{fn}: entered by no book in this map (not driven, or no book's data comes here)")
    for (m, f), rs in sorted(hit.items()):
        books: dict = defaultdict(int)
        band: dict = defaultdict(int)
        for r in rs:
            band[_band(r["n"])] += 1
            for b in r["books"]:
                books[b] += 1
        print(f"{m}:{f}: {len(rs)} branch arcs; none {band['none']}, one {band['one']}, two {band['two']}, three+ {band['general']}")
        print("  books: " + (", ".join(f"{b} ({k})" for b, k in sorted(books.items(), key=lambda kv: -kv[1])) or "none"))
        for r in rs:
            if r["n"] <= 1:
                print(f"  line {r['from']}->{r['to']}: " + (f"only {r['books'][0]} ({', '.join(r['commands'][:4])}{' …' if len(r['commands']) > 4 else ''})" if r["n"] else
                                                          "no book" + (" (tested)" if r.get("tested") else "")))
    return 0


def cmd_report(a) -> int:
    if a.functions:
        return cmd_functions(a)
    if not a.scratch:
        print("report needs --scratch DIR (or --functions NAME...)", file=sys.stderr)
        return 2
    scratch = Path(a.scratch)
    outd = Path(a.out) if a.out else Path(a.library) / "runs" / "_project" / (time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-branch-reach")
    if _inside(outd, REPO):
        print(f"--out {outd} is inside the repository: the map names books and stays out of it", file=sys.stderr)
        return 2
    outd.mkdir(parents=True, exist_ok=True)
    arcs, lines, cmds = load_reach(scratch)
    t_arcs, t_lines = load_tests(Path(a.tests) if a.tests else None)
    books = sorted({b for m in lines.values() for s in m.values() for b in s})
    per_arc, per_module, unentered = [], {}, []
    no_groups: dict = {}
    one_groups: dict = {}
    for path in sorted(PKG.glob("*.py")):
        rel = path.name
        pp, stmts, branches = parse(path)
        funcs = functions_of(path)
        got_arcs: dict = defaultdict(set)
        got_cmds: dict = defaultdict(set)
        for arc, bs in arcs.get(rel, {}).items():
            for t in pp.translate_arcs([arc]):
                got_arcs[t] |= bs
                got_cmds[t] |= cmds.get(rel, {}).get(arc, set())
        got_lines: dict = defaultdict(set)
        for ln, bs in lines.get(rel, {}).items():
            for t in pp.translate_lines([ln]):
                got_lines[t] |= bs
        tested_arcs = set(pp.translate_arcs(t_arcs.get(rel, set()))) if t_arcs is not None else set()
        tested_lines = set(pp.translate_lines(t_lines.get(rel, set()))) if t_lines is not None else set()
        fn_of = {ln: innermost(funcs, ln) for ln in stmts}
        entered = {fn_of[ln][0] for ln in got_lines if ln in fn_of} - {"<module>"}
        mod = {"statements": len(stmts), "branch_arcs": len(branches), "functions": len(funcs), "imported": bool(got_lines),
               "entered_functions": 0, "driven_statements": 0, "driven_branch_arcs": 0}
        for b in ("none", "one", "two", "general"):
            mod[f"stmts_{b}"] = 0
            mod[f"arcs_{b}"] = 0
        fsize: dict = defaultdict(int)
        for ln in stmts:
            fsize[fn_of[ln][0]] += 1
        for name, s, _e in funcs:
            if name in entered:
                mod["entered_functions"] += 1
            else:
                unentered.append({"module": rel, "function": name, "line": s, "statements": fsize[name], "module_imported": bool(got_lines)})
        for ln in sorted(stmts):
            fn, fs, _fe = fn_of[ln]
            if fn not in entered:
                continue
            bs = sorted(got_lines.get(ln, ()))
            mod["driven_statements"] += 1
            mod[f"stmts_{_band(len(bs))}"] += 1
            base = {"module": rel, "function": fn, "start": fs, "size": fsize[fn]}
            if not bs:
                g = _group(no_groups, (rel, fn), base)
                g["lines"].append(ln)
                g["tested_lines"] = g.get("tested_lines", 0) + (ln in tested_lines)
            elif len(bs) == 1:
                _group(one_groups, (rel, fn, bs[0]), {**base, "book": bs[0]})["lines"].append(ln)
        for arc in sorted(branches):
            fn, fs, _fe = fn_of.get(arc[0]) or innermost(funcs, arc[0])
            if fn not in entered:
                continue
            bs = sorted(got_arcs.get(arc, ()))
            mod["driven_branch_arcs"] += 1
            mod[f"arcs_{_band(len(bs))}"] += 1
            per_arc.append({"module": rel, "function": fn, "from": arc[0], "to": arc[1], "n": len(bs), "books": bs,
                            "commands": sorted(got_cmds.get(arc, ())), "tested": arc in tested_arcs})
            base = {"module": rel, "function": fn, "start": fs, "size": fsize[fn]}
            if not bs:
                g = _group(no_groups, (rel, fn), base)
                g["arcs"].append(list(arc))
                g["tested_arcs"] = g.get("tested_arcs", 0) + (arc in tested_arcs)
            elif len(bs) == 1:
                _group(one_groups, (rel, fn, bs[0]), {**base, "book": bs[0]})["arcs"].append(list(arc))
        per_module[rel] = mod
    for g in list(no_groups.values()) + list(one_groups.values()):
        g["n_lines"], g["n_arcs"] = len(g["lines"]), len(g["arcs"])
    key = lambda g: (-(g["n_lines"] + g["n_arcs"]), g["module"], g["start"])
    no_list = sorted(no_groups.values(), key=key)
    one_list = sorted(one_groups.values(), key=key)
    with open(outd / "arcs.jsonl", "w", encoding="utf-8") as f:
        for r in per_arc:
            f.write(json.dumps(r) + "\n")
    (outd / "no_book.json").write_text(json.dumps(no_list, indent=0), encoding="utf-8")
    (outd / "one_book.json").write_text(json.dumps(one_list, indent=0), encoding="utf-8")
    (outd / "modules.json").write_text(json.dumps(per_module, indent=1), encoding="utf-8")
    names = _name_counts()
    for u in unentered:
        short = u["function"].split(".")[-1]
        u["mentions_in_code"] = names["src"].get(short, 0) - 1
        u["mentions_in_tests"] = names["tests"].get(short, 0)
    (outd / "unentered.json").write_text(json.dumps(sorted(unentered, key=lambda u: -u["statements"]), indent=0), encoding="utf-8")
    tot: dict = defaultdict(int)
    for m in per_module.values():
        for k, v in m.items():
            if not isinstance(v, bool):
                tot[k] += v
    summary = {"books": books, **dict(tot), "modules": len(per_module),
               "modules_imported": sum(1 for m in per_module.values() if m["imported"])}
    (outd / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    with open(outd / "modules.tsv", "w", encoding="utf-8") as f:
        f.write("module\tstatements\tdriven_stmts\tdriven_branch_arcs\tnone%\tone%\ttwo%\tgeneral%\tstmts_none%\tstmts_one%\tstmts_general%\n")
        for rel, m in sorted(per_module.items(), key=lambda kv: -kv[1]["driven_branch_arcs"]):
            d = m["driven_branch_arcs"] or 1
            ds = m["driven_statements"] or 1
            f.write(f"{rel}\t{m['statements']}\t{m['driven_statements']}\t{m['driven_branch_arcs']}\t{100 * m['arcs_none'] / d:.0f}\t"
                    f"{100 * m['arcs_one'] / d:.0f}\t{100 * m['arcs_two'] / d:.0f}\t{100 * m['arcs_general'] / d:.0f}\t"
                    f"{100 * m['stmts_none'] / ds:.0f}\t{100 * m['stmts_one'] / ds:.0f}\t{100 * m['stmts_general'] / ds:.0f}\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "books"}, indent=1))
    return 0


def cmd_census(a) -> int:
    library = Path(a.library)
    kinds: dict = defaultdict(set)
    count: dict = defaultdict(int)
    for f in sorted((library / "sources").glob("*/pages/*/*/events.jsonl")):
        book = f.relative_to(library / "sources").parts[0]
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                k = json.loads(line).get("event")
            except ValueError:
                continue
            kinds[k].add(book)
            count[k] += 1
    import re
    whole = (PKG / "element.py").read_text(encoding="utf-8")
    node = next(n for n in ast.walk(ast.parse(whole)) if isinstance(n, ast.FunctionDef) and n.name == "state")
    src = ast.get_source_segment(whole, node) or ""
    replayed = set(re.findall(r'(?:if|elif) k == "([a-z_]+)"', src)) | {x for g in re.findall(r"(?:if|elif) k in \(([^)]*)\)", src)
                                                             for x in re.findall(r'"([a-z_]+)"', g)}
    for k, v in sorted(kinds.items(), key=lambda kv: (len(kv[1]), kv[0])):
        print(f"{k:24} books {len(v):2}  events {count[k]:7}  {', '.join(sorted(v)) if len(v) <= 2 else ''}")
    print("replayed by Element.state, written by nobody:", ", ".join(sorted(replayed - set(kinds))) or "none")
    return 0


def cmd_compare(a) -> int:
    books = a.books.split(",")
    ra, _la, _ = load_reach(Path(a.a), books)
    rb, _lb, _ = load_reach(Path(a.b), books)
    diff = 0
    total = 0
    for rel in sorted(set(ra) | set(rb)):
        for arc in set(ra.get(rel, {})) | set(rb.get(rel, {})):
            total += 1
            x, y = ra.get(rel, {}).get(arc, set()), rb.get(rel, {}).get(arc, set())
            if x != y:
                diff += 1
                if diff <= 40:
                    print(f"{rel} {arc}: {sorted(x)} vs {sorted(y)}")
    print(f"{total} arcs reached by {books} in either run; {diff} differ")
    return 0 if diff == 0 else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--scratch", required=True, help="working copies and coverage data: outside the library and the repository")
    r.add_argument("--library", default=str(library_default()))
    r.add_argument("--books")
    r.add_argument("--jobs", type=int, default=6)
    r.add_argument("--shard-size", type=int, default=400)
    r.add_argument("--python", default=sys.executable)
    r.add_argument("--keep-homes", action="store_true")
    r.add_argument("--no-memo", action="store_true",
                   help="DIGA_MEMO=0: a book-wide result asked again is worked out again (slower; the first time runs the same code)")
    r.add_argument("--max-elements", type=int, default=200, help="per book, evenly spread over its elements (0: all)")
    r.add_argument("--max-units", type=int, default=30, help="per book, accepted units whose hand-in is verified (0: all)")
    r.add_argument("--max-refresh-units", type=int, default=6,
                   help="per book, accepted units whose refresh checklist is worked out (0: all; 1 to 4 minutes each)")
    r.set_defaults(fn=cmd_run)
    d = sub.add_parser("drive")
    for k in ("slug", "home", "library", "data", "log", "meta"):
        d.add_argument(f"--{k}", required=True)
    d.add_argument("--shard", type=int, default=0)
    d.add_argument("--shards", type=int, default=1)
    d.add_argument("--max-elements", type=int, default=0)
    d.add_argument("--max-units", type=int, default=0)
    d.add_argument("--max-refresh-units", type=int, default=0)
    d.set_defaults(fn=cmd_drive)
    rp = sub.add_parser("report")
    rp.add_argument("--scratch", help="the folder `run` used")
    rp.add_argument("--out", help="where the map goes (default: a new library/runs/_project/<time>-branch-reach/)")
    rp.add_argument("--library", default=str(library_default()))
    rp.add_argument("--functions", nargs="+", metavar="NAME", help="[module:]function: which books reach them, from the map")
    rp.add_argument("--map", help="the map folder to read with --functions (default: the newest one)")
    rp.add_argument("--tests", help="a coverage data file of the test suite: says which arcs no book reaches are tested")
    rp.set_defaults(fn=cmd_report)
    cs = sub.add_parser("census", help="event kinds in every stored element record, by book (read only)")
    cs.add_argument("--library", default=str(library_default()))
    cs.set_defaults(fn=cmd_census)
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--books", required=True)
    c.set_defaults(fn=cmd_compare)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
