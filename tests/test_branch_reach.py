"""tools/branch_reach.py on a library of one small book: the census reads every record, a scratch folder inside the library is
refused, and (where `coverage` is installed) a replay and its report say which book reaches which function."""
import importlib.util
import json
import sys
from pathlib import Path

import pymupdf
import pytest

from diga import cli

TOOL = Path(__file__).resolve().parents[1] / "tools" / "branch_reach.py"


def tool():
    spec = importlib.util.spec_from_file_location("branch_reach", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(["Table 1 Wheat", "North 120 30", "South 200 45", "Total 320 75"]):
        page.insert_text((72, 100 + 20 * i), line)
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "made for the test"]) == 0
    table = tmp_path / "t1.csv"
    table.write_text("region,wheat,rye\nNorth,120,30\nSouth,200,45\nTotal,330,75\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t1", str(table), "--method", "typed by hand"]) == 0
    return tmp_path / "library"


def run_tool(*argv):
    T = tool()
    sys.argv = ["branch_reach.py", *map(str, argv)]
    return T.main()


def test_the_census_counts_the_events_of_every_record(library, capsys):
    assert run_tool("census", "--library", library) == 0
    out = capsys.readouterr().out
    assert "adopt" in out and "written by nobody" in out


def test_a_scratch_folder_inside_the_library_is_refused(library, capsys):
    assert run_tool("run", "--library", library, "--scratch", library / "scratch", "--books", "book") == 2
    assert "inside the library" in capsys.readouterr().err
    assert not (library / "scratch").exists()


def test_functions_are_looked_up_in_a_saved_map(tmp_path, capsys):
    m = tmp_path / "map"
    m.mkdir()
    rows = [{"module": "numfmt.py", "function": "_parted", "from": 158, "to": 159, "n": 1, "books": ["a"], "commands": ["check"]},
            {"module": "numfmt.py", "function": "_parted", "from": 158, "to": 162, "n": 3, "books": ["a", "b", "c"], "commands": ["show"]}]
    (m / "arcs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert run_tool("report", "--functions", "numfmt._parted", "settles:nothing_here", "--map", m) == 0
    out = capsys.readouterr().out
    assert "numfmt.py:_parted: 2 branch arcs; none 0, one 1, two 0, three+ 1" in out
    assert "line 158->159: only a (check)" in out
    assert "nothing_here: entered by no book" in out


def test_a_replay_says_which_book_reaches_what(library, tmp_path, capsys):
    pytest.importorskip("coverage")
    scratch, out = tmp_path / "scratch", tmp_path / "map"
    assert run_tool("run", "--library", library, "--scratch", scratch, "--books", "book", "--jobs", "1",
                    "--max-elements", "1", "--max-units", "0", "--max-refresh-units", "0") == 0
    assert run_tool("report", "--scratch", scratch, "--out", out, "--library", library) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["books"] == ["book"] and summary["arcs_one"] > 0
    capsys.readouterr()
    assert run_tool("report", "--functions", "checks:table_sums", "--map", out) == 0
    assert "books: book" in capsys.readouterr().out
