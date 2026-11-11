"""The project harness: runs a book harness.

A book harness (library/sources/<slug>/harness.toml) is written by the agent that did the
"decide how" step for that book. It names the units of work (one table, one section), the
method and the checks. This module is the same for every book. It hands out one unit per
agent with its brief, accepts a unit only when mechanical checks pass, and between waves
refuses new work until the improvement step has been recorded.

State lives beside the harness in harness-log.jsonl (append-only): claimed, done, rejected,
improved. Nothing here reads a page or calls a model.
"""
from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

from . import lib
from .element import Element, all_elements

TEMPLATE = '''# Book harness for {slug}. Written after the "decide how" step (docs/method.md). Short.

[book]
slug = "{slug}"
purpose = "what the data is for, so 'good enough' can be judged"
wave = 4                         # units handed out before the improvement step is required

[method]                         # how a unit is read; the agent may deviate and must say why
summary = "one line"
brief = "brief-<kind>.txt"       # beside the source: what an agent needs for one unit
readings = 1

[done]                           # checked mechanically before a unit is accepted
no_open_issues_without_decision = true
coverage_no_unheld_lines = true
checks = []                      # extra shell commands, {{slug}} {{first}} {{last}} {{name}} substituted; must exit 0

[[unit]]
id = "t000"
title = "Table 0, name"
pages = [1, 2]                   # pdf pages
element = "crops"
'''


def path(slug):
    return lib.source_dir(slug) / "harness.toml"


def log_path(slug):
    return lib.source_dir(slug) / "harness-log.jsonl"


def load(slug):
    p = path(slug)
    if not p.exists():
        raise lib.FolioError(f"{slug} has no harness: folio harness init {slug}, after the 'decide how' step")
    return tomllib.loads(p.read_text())


def events(slug):
    return lib.read_jsonl(log_path(slug))


def state(slug):
    """Each unit's state from the log: todo, claimed (by whom), done, or rejected (back to todo)."""
    h = load(slug)
    st = {u["id"]: {"unit": u, "state": "todo"} for u in h["unit"]}
    waves_done, since_improve = 0, 0
    for e in events(slug):
        u = st.get(e.get("unit"))
        if e["event"] == "claimed" and u:
            u.update(state="claimed", by=e["by"], at=e["at"])
        elif e["event"] == "done" and u:
            u.update(state="done", by=e["by"], at=e["at"], report=e.get("report"))
            since_improve += 1
        elif e["event"] == "rejected" and u:
            u.update(state="todo", why=e["why"])
        elif e["event"] == "released" and u:
            u.update(state="todo")
        elif e["event"] == "improved":
            waves_done += 1
            since_improve = 0
    return h, st, since_improve


def gate(slug):
    """None if new work may be handed out, else why not."""
    h, st, since = state(slug)
    wave = h["book"].get("wave", 4)
    if since >= wave:
        return (f"{since} units done since the last improvement step (wave = {wave}). Before more work: run "
                f"`folio quality {slug}`, read the reports in harness-log.jsonl, try one improvement or answer one open "
                f"entry in method/experiments.toml, then `folio harness improve {slug} --what \"…\" --result \"…\"`.")
    return None


def brief(slug, unit, h):
    src = lib.source_dir(slug)
    b = src / h["method"].get("brief", "")
    pages = unit["pages"]
    lines = [f"You own one unit of work in the book `{slug}`, with the tool folio (repository {lib.home().parent}).",
             f"Unit {unit['id']}: {unit.get('title', '')}; pdf pages {pages[0]}-{pages[-1]}; element name `{unit.get('element', 'crops')}`.",
             "Read first: AGENTS.md and the docs it points to; this book's method/ files; `folio notes " + slug + "`.",
             f"Method for this book: {h['method'].get('summary', '')}"]
    if b.is_file():
        lines += ["", f"The book's brief ({b.name}):", b.read_text().strip()]
    d = h.get("done", {})
    lines += ["", "The unit is accepted only if, when you finish, `folio harness done` finds:"]
    if d.get("no_open_issues_without_decision", True):
        lines.append("- no open issue on your pages without a suggestion (`folio decide`) explaining what to use;")
    if d.get("coverage_no_unheld_lines", True):
        lines.append("- `folio coverage` showing no whole line unheld on your pages, or a `left_out` entry in method/ saying why;")
    for c in d.get("checks", []):
        lines.append(f"- this command exiting 0: {c}")
    lines += ["- a report: what you did, errors in the first reading by kind and how found, what you did not verify, what you improved "
              "or tried (an entry in method/experiments.toml), counts of model calls, images and tool calls.",
              "",
              f"Finish with: folio harness done {slug} {unit['id']} --report <file> --by <you>. If it refuses, fix what it says and run it again.",
              "Do not edit events.jsonl or readings by hand, do not change folio's code, do not commit."]
    return "\n".join(lines)


def verify(slug, unit, h):
    """What stops a unit from being accepted; empty when it may be."""
    from .cli import _quiet, cmd_coverage
    import argparse
    import io
    import contextlib
    problems = []
    d = h.get("done", {})
    pages = set(unit["pages"])
    els = [e for e in all_elements(slug) if e.ref.page in pages]
    if not any(e.ref.element == unit.get("element", "crops") or e.ref.element.startswith("t") for e in els):
        problems.append("no table element on these pages")
    if d.get("no_open_issues_without_decision", True):
        for el in els:
            for i in el.open_issues():
                if not i.get("decision"):
                    problems.append(f"open issue {i['id']} on {el.ref} ({i['found_by']}) has no suggestion: settle it or `folio decide` it")
    if d.get("coverage_no_unheld_lines", True):
        left_out = " ".join(p.read_text() for p in (lib.source_dir(slug) / "method").glob("*.toml"))
        for p in sorted(pages):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cmd_coverage(argparse.Namespace(ref=f"{slug}/p{p}"))
            unheld = [l for l in buf.getvalue().splitlines() if "not held" in l]
            if unheld and f"p{p}" not in left_out and str(p) not in left_out:
                problems.append(f"pdf {p}: {len(unheld)} lines no element holds (folio coverage {slug}/p{p})")
    for c in d.get("checks", []):
        cmd = c.format(slug=slug, first=min(pages), last=max(pages), name=unit.get("name", unit["id"]))
        done = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=lib.home().parent)
        if done.returncode:
            problems.append(f"check failed: {cmd}: {(done.stdout + done.stderr).strip()[-200:]}")
    return problems
