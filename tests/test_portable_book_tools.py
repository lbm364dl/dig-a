"""A book's own scripts and briefs run on any machine: no absolute home path (/home/<user>/), no session scratchpad
(/tmp/claude-<uid>/), no `.venv/bin/folio` (the alias is gone, R54). Scripts find the repository from their own place
(<root>/library/sources/<slug>/...) instead. Two trial units on 2026-11-14 had to copy or patch scripts written on another machine."""
import re
from pathlib import Path

import pytest

SOURCES = Path(__file__).resolve().parents[1] / "library" / "sources"
SUFFIXES = {".sh", ".py", ".txt", ".md"}
BAD = re.compile(r"/home/[A-Za-z0-9._-]+/|/tmp/claude-\d+/|\.venv/bin/folio\b")

# (file under library/sources, text the line contains): why the path may stay. Keep it short and explicit.
ALLOWED = {
    ("ziyuan-2012/method/digital_entry.py", "/home/catalin/hanzi-etymology-books/"):
        "input data outside the repo: the digital edition in the sibling hanzi-etymology-books checkout",
    ("ziyuan-2012/brief-entries.txt", "/home/catalin/hanzi-etymology-books/"):
        "input data outside the repo: the first-pass OCR in the sibling hanzi-etymology-books checkout",
    ("indisch-verslag-1940/README.md", "local copy at /home/usuario/whep-indonesia-data/"):
        "provenance: where the PDF was obtained (source.json obtained_from, shown in the README)",
    ("hertslet-africa-1896-v3/maps/tools/ai/flatfield.py", "/scratchpad/maps-ai/../maps/ne/ne_10m_coastline.geojson"):
        "Natural Earth coastline from the other machine's session scratchpad, never in the repo: records where it was",
}


def offending():
    out = []
    for f in sorted(SOURCES.rglob("*")):
        rel = f.relative_to(SOURCES).as_posix()
        if f.suffix not in SUFFIXES or not f.is_file() or "/pages/" in f"/{rel}" or "jsonl" in f.name:
            continue
        for n, line in enumerate(f.read_text(errors="replace", encoding="utf-8").splitlines(), 1):
            if BAD.search(line) and not any(rel == a and s in line for a, s in ALLOWED):
                out.append(f"library/sources/{rel}:{n}: {line.strip()[:160]}")
    return out


def test_book_tools_have_no_machine_paths():
    bad = offending()
    assert not bad, ("machine-bound path in a book's script or brief (find the root from the script's own place, "
                     "call <root>/.venv/bin/dig-a):\n" + "\n".join(bad))


def test_allow_list_entries_still_match():
    """An allowed path that is gone from its file is dropped from ALLOWED, so the list stays short. A copy of dig-a's code with no
    library (the settle loop's copy holds src, docs, tests and AGENTS.md only) has no file to look in: skipped there."""
    if not SOURCES.is_dir():
        pytest.skip(f"no {SOURCES} in this copy of the code")
    for (rel, s), why in ALLOWED.items():
        assert s in (SOURCES / rel).read_text(encoding="utf-8"), f"{rel}: {s!r} no longer there ({why}): drop it from ALLOWED"


def test_allow_list_skips_only_without_the_library(monkeypatch, tmp_path):
    """The settle loop's copy of the code has no library/sources: the allow-list check is skipped there. Where the folder
    exists it checks every entry as before (an entry gone from its file still fails)."""
    import sys
    me = sys.modules[__name__]
    monkeypatch.setattr(me, "SOURCES", tmp_path / "no-library" / "sources")
    with pytest.raises(pytest.skip.Exception):
        test_allow_list_entries_still_match()
    src = tmp_path / "library" / "sources"
    for rel, s in ALLOWED:
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(f"x = '{s}'\n", encoding="utf-8")
    monkeypatch.setattr(me, "SOURCES", src)
    test_allow_list_entries_still_match()
    (src / next(iter(ALLOWED))[0]).write_text("gone\n", encoding="utf-8")
    with pytest.raises(AssertionError):
        test_allow_list_entries_still_match()
