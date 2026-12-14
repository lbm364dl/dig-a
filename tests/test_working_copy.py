"""Which elements are working copies is said once, by diga.items.working_copy(name); every other place calls it."""
import ast
import re
from pathlib import Path

import pytest

from diga import items as I, viewer
from diga.element import Element
from diga.lib import Ref
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)

CODE = Path(__file__).resolve().parents[1] / "src" / "diga"
WORDS = ("raw", "scratch", "trial", "tmp", "scan")
OWNER = ("items.py", "_WORKING_COPY")
NEAR = re.compile(rf"(?i)\b(?:{'|'.join(WORDS)})\w*\s*\|\s*\^?(?:{'|'.join(WORDS)})")


def copies(path: Path, src: str) -> list[str]:
    tree = ast.parse(src)
    allowed = set()
    if (path.name, ) == OWNER[:1]:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == OWNER[1] for t in node.targets):
                allowed |= {id(n) for n in ast.walk(node)}
    out = []
    for node in ast.walk(tree):
        if id(node) in allowed:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and NEAR.search(node.value):
            out.append(f"{path.name}:{node.lineno}: {node.value!r}")
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            words = [e.value.lower() for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if sum(w in WORDS for w in words) >= 2:
                out.append(f"{path.name}:{node.lineno}: {words}")
    return out


def test_the_working_copy_rule_is_written_once():
    found = [c for p in sorted(CODE.rglob("*.py")) for c in copies(p, p.read_text(encoding="utf-8"))]
    found += [f"{p.name}: {m.group(0)!r}" for p in sorted(CODE.rglob("*.js")) for m in NEAR.finditer(p.read_text(encoding="utf-8"))]
    assert not found, ("the names of working copies are written again; call diga.items.working_copy(name) instead:\n  "
                       + "\n  ".join(found))


@pytest.mark.parametrize("src", [
    'import re\nskip = re.compile(r"raw|scratch|trial|tmp", re.I)\n',
    'import re\nok = not re.match(r"scratch|trial", name)\n',
    'ok = name.startswith(("trial", "tmp"))\n',
    'ok = name.split("_")[0] in {"raw", "scan"}\n',
])
def test_a_planted_copy_is_found(src):
    assert copies(Path("pin.py"), src)
    assert not copies(Path("pin.py"), 'ok = name in ("head", "footnotes", "raw")\n')


def test_the_owner_alone_may_write_it():
    src = (CODE / "items.py").read_text(encoding="utf-8")
    assert not copies(CODE / "items.py", src)
    assert copies(Path("viewer.py"), src)


@pytest.mark.parametrize("name, copy", [
    ("scan", True),            # ziyuan-2012 p1108-p1115: a whole page read again by the vision model beside the page's entries
    ("trial_ix1", True),       # mulhall-dictionary-1899 p862
    ("rawR", True), ("cR", False),
    ("trial-wide-a", True), ("trialOld", True), ("tmp", True), ("scratch2", True), ("Trial_old", True),
    ("t35trial", False),       # indisch-verslag-1940 p95: a word inside the name is not a working copy (contents.py searched for it)
    ("trybrace", False), ("trE", False), ("tA", False), ("t01", False), ("text", False), ("table", False),
])
def test_working_copy_from_real_names(name, copy):
    assert I.working_copy(name) is copy


def test_a_page_read_again_whole_is_scratch_in_the_viewer(book, tmp_path):
    from diga import cli
    f = tmp_path / "scan.txt"
    f.write_text("Table 7 page 1\nBantam 120\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/scan", str(f), "--kind", "text", "--method", "the page read again whole"]) == 0
    els = {e["element"]: e for e in viewer.page_view("book", 1)["elements"]}
    assert els["scan"]["scratch"] and not els["t7"]["scratch"]
    assert I.working(Element(Ref.parse("book/p1/scan")))
