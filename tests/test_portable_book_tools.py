"""A book's own scripts and briefs run on any machine: no absolute home path (/home/<user>/), no session scratchpad
(/tmp/claude-<uid>/), no `.venv/bin/folio` (the alias is gone, R54). Scripts find the repository from their own place
(<root>/library/sources/<slug>/...) instead. Two trial units on 2026-11-14 had to copy or patch scripts written on another machine."""
import re
from pathlib import Path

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
        for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
            if BAD.search(line) and not any(rel == a and s in line for a, s in ALLOWED):
                out.append(f"library/sources/{rel}:{n}: {line.strip()[:160]}")
    return out


def test_book_tools_have_no_machine_paths():
    bad = offending()
    assert not bad, ("machine-bound path in a book's script or brief (find the root from the script's own place, "
                     "call <root>/.venv/bin/dig-a):\n" + "\n".join(bad))


def test_allow_list_entries_still_match():
    """An allowed path that is gone from its file is dropped from ALLOWED, so the list stays short."""
    for (rel, s), why in ALLOWED.items():
        assert s in (SOURCES / rel).read_text(), f"{rel}: {s!r} no longer there ({why}): drop it from ALLOWED"
