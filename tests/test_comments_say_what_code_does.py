"""Comments and docstrings of src/diga say what the code does, or a fact about printed pages the code relies on.

History (a request, complaint, judge or run number, a book of the library or a page of one, a date, a measurement of a past run,
a before/now story) is refused in lines a change adds. Lines that stood both at FROZEN and where this branch left main are let be,
counted by their text over all of src/diga: a line cleaned on main cannot come back, and nothing is stored that two changes
could both edit."""
import ast
import io
import re
import subprocess
import tarfile
import tokenize
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CODE = "src/diga"
FROZEN = "300ec86a58693d6dfd4eb694530a38fceeba5d06"     # the most history lines that may stand; fewer once main is cleaned
MAIN = "main"

BOOKS = ("anuario-es|censo-ejidal|crockett|fao|hertslet|iia|indisch|mappas|mulhall|tabgencom|tdc|ziyuan"
         "|french (?:book|pdf|p\\d|c\\d|wave)")
HISTORY = {
    "a request number": r"(?<!Cloudflare )\bR\d{1,3}\b|(?i:\brequest \d{2,3}\b)",
    "a complaint number": r"\bc\d{3}\b|(?i:\bcomplaint \d{2,3}\b)",
    "a judge or run id": r"\bjudges? [0-9a-f]{4}\b|\bproject step (?:[0-9a-f]{4}|\d+)\b|\b20\d{6}T\d{4,6}\b|\bwave \d+\b",
    "a book of the library": rf"(?i)\b(?:{BOOKS})\b",
    "a page of a book": r"(?i)(?<![\'\"`])\bpdf (?:p\.? ?)?\d+\b|\bp\d+ r\d{3}\b",
    "a date": r"\b20\d\d-\d\d-\d\d\b|(?<![\'\"`])\b\d{1,2} (?:Sep|Oct|Nov|Dec)[a-z]*\b",
    "a count from a past run": r"\b\d+ of (?:the )?(?!10\b|100\b|1000\b)\d{2,}\b(?! \d{3})",
    "a before/now story": r"(?i)\b(?:formerly|previously|until now)\b"
                          r"|(?<!\bis )(?<!\bare )(?<!\bbe )(?<!\bbeen )(?<!\bnever )(?<!\band )(?<!\bwas )(?<!\bwere )(?<!\bnot )\bused to\b"
                          r"|(?:^|[.;(]\s*)Before, ",
}
HISTORY_RX = {what: re.compile(rx) for what, rx in HISTORY.items()}

FIX = """
A comment or docstring says what the code does, or a fact about printed pages that the code relies on. Rewrite each line above
without the history it names: no request (R12), complaint (c048), judge or run id, book or page of the library, date, count from
a past run, or before/now story. Put the real case in a test (the test may name the book and page it came from) and the story in
the commit message. The same history in other words (the request spelled out, a book described and not named, a month, "until
this change") is still history: say the rule, not how it came about. A line you only moved, rewrapped or touched counts as added:
rewrite it the same way."""


def history(text):
    """What history a line of comment or docstring holds, in words, with the words that hold it; '' when none."""
    for what, rx in HISTORY_RX.items():
        m = rx.search(text)
        if m:
            return f"{what} ({m.group(0).strip()!r})"
    return ""


def comment_lines(src):
    """(line number, text) of every comment and docstring line of a module, the text with its marks and spacing taken off."""
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            out.append((tok.start[0], tok.string.lstrip("#")))
    lines = src.splitlines()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            d = n.body[0]
            if isinstance(d, ast.Expr) and isinstance(d.value, ast.Constant) and isinstance(d.value.value, str):
                out += [(i, lines[i - 1]) for i in range(d.lineno, d.end_lineno + 1)]
    return [(i, " ".join(re.sub(r'^[rRbBuU]*"""|"""$|^#+', "", t.strip()).split())) for i, t in out]


def history_lines(src):
    return [(i, t, h) for i, t in comment_lines(src) if (h := history(t))]


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


PLACES = (CODE, CODE + "/workers")


def code_at(commit):
    """{path under src/diga: source} of the modules of src/diga and its workers at a commit."""
    tar = tarfile.open(fileobj=io.BytesIO(_git("archive", commit, CODE)))
    return {Path(m.name).relative_to(CODE).as_posix(): tar.extractfile(m).read().decode("utf-8") for m in tar.getmembers()
            if m.isfile() and Path(m.name).parent.as_posix() in PLACES and m.name.endswith(".py")}


def code_now():
    return {p.relative_to(ROOT / CODE).as_posix(): p.read_text(encoding="utf-8") for d in PLACES for p in (ROOT / d).glob("*.py")}


def added_history(now, *before):
    """The history lines of `now` ({file: source}) that are more, by their text, than the fewest of any of `before` holds:
    [(file, line, text, what)]. Files alike in every tree are left out: they add as much to each side."""
    names = set(now).union(*before)
    changed = [n for n in names if len({t.get(n) for t in (now, *before)}) > 1]
    count = lambda tree: Counter(t for n in changed if n in tree for _, t, _ in history_lines(tree[n]))
    allowed = count(before[0])
    for tree in before[1:]:
        allowed &= count(tree)
    extra = count(now) - allowed
    return sorted((n, i, t, h) for n in changed if n in now for i, t, h in history_lines(now[n]) if extra[t])


def test_no_history_added_to_comments():
    try:
        base = _git("merge-base", "HEAD", MAIN).decode().strip()
    except (OSError, subprocess.CalledProcessError):
        base = "HEAD"
    try:
        frozen, at_base = code_at(FROZEN), code_at(base)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"not a git checkout that holds {FROZEN[:9]}: nothing to tell an added line by")
    added = added_history(code_now(), frozen, at_base)
    assert not added, "\nThese comment and docstring lines tell history:\n" + "\n".join(
        f"  {CODE}/{n}:{i}: {what}: {t[:110]}" for n, i, t, what in added) + "\n" + FIX


def test_a_history_line_added_back_is_refused():
    old = 'def f():\n    """Sum the column."""\n    return 1\n'
    new = old.replace("return 1", "return 1  # c048: TDC pdf 42 lost its 17 braces to a second import")
    assert added_history({"m.py": new}, {"m.py": old}) == [
        ("m.py", 3, "c048: TDC pdf 42 lost its 17 braces to a second import", "a complaint number ('c048')")]
    assert added_history({"m.py": old}, {"m.py": new}) == []


def test_a_line_moved_between_files_is_not_added_but_a_copy_is():
    line = "    # R131: the bulk settle\n"
    a, b = "x = 1\n" + line, "y = 2\n"
    assert added_history({"a.py": "x = 1\n", "b.py": b + line}, {"a.py": a, "b.py": b}) == []
    assert [r[:2] for r in added_history({"a.py": a, "b.py": b + line}, {"a.py": a, "b.py": b})] == [("b.py", 2)]


def test_a_line_cleaned_on_main_cannot_come_back():
    dirty, clean = "x = 1  # judge 22f2: kept\n", "x = 1  # kept\n"
    assert added_history({"m.py": dirty}, {"m.py": dirty}, {"m.py": clean})


def test_every_book_of_the_library_is_told_as_one():
    books = ROOT / "library" / "sources"
    if not books.is_dir():
        pytest.skip("no library here to compare the list of books with")
    untold = [b.name for b in books.iterdir() if b.is_dir() and not HISTORY_RX["a book of the library"].search(b.name)]
    assert not untold, f"add these books to BOOKS in {Path(__file__).name}: {untold}"


@pytest.mark.parametrize("line", [
    "# request 134: keep the device between requests",
    "# complaint 113: a head read from another page",
    "# kept between pages. Before, a batch held the device for all its pages",
])
def test_history_in_other_words(line):
    assert history(line)


@pytest.mark.parametrize("line", [
    "# a title such as 'Tableau 12' or 'Cuadro 3' heads the table",
    "# a space as thousands separator, as French tables print",
    "# the forms a page is named in: 'pdf 12', 'p12'",
    "# a column is odd when fewer than 8 of 10 lines agree",
    "# a heading printed 'Censo de 1930' is the table's title",
    "# a date printed '31 Dec.' in a head is a label, not a figure",
    "# the store is a Cloudflare R2 bucket",
    "# before, after or between two figures a dash stands for nil",
    "# the lock is shared with whep-extract",
    "# a reference is printed as 'p. 12' or 'pp. 12-14'",
    "# the figure stands now, as the print gives it",
    "# a cell that no longer holds it",
    "# the page before, the last in reading order",
    "# never used to find a relation",
    "# retried after 15, 45 and 90 s",
])
def test_what_is_not_history(line):
    assert history(line) == ""
