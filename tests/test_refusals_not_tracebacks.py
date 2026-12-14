"""Calls agents made that ended in a Python traceback instead of a refusal saying what to do (run transcripts since 2026-11-15):
`show REF@READING` (ValueError in Ref.parse, 5 runs), `crossread --box X0 Y0 X1 Y1 REF` (the box took the REF: TypeError on an empty
reference, 10 calls in 4 runs; view said the REF was missing), `export --out FOLDER` (IsADirectoryError, tdc c086)."""
import pytest

from diga import cli, lib
from diga.lib import Ref
from tests.test_head_view_and_build_show import run
from tests.test_runner import book  # noqa: F401  (the fixture: book/p1/t7, book/p2/t8)


def test_a_reading_id_after_at_is_refused_with_how_to_name_a_reading(book, capsys):
    assert Ref.parse("book/p1/t7@2").version == 2
    with pytest.raises(lib.DigaError, match=r"'@vlm-1a2b' is not a version \(ELEMENT@N, a number\).*--reading ID"):
        Ref.parse("book/p1/t7@vlm-1a2b")
    assert run("show", "book/p1/t7@vlm-1a2b") == 1
    assert "dig-a show REF --reading ID" in capsys.readouterr().err


def test_an_empty_reference_names_what_is_missing(book):
    for s in ("", " ", "/"):
        with pytest.raises(lib.DigaError, match="no source named"):
            Ref.parse(s)
    with pytest.raises(lib.DigaError, match="no source named"):
        lib.source("")


def test_the_box_leaves_the_reference_after_it_to_the_command():
    f = cli._one_box
    assert f(["crossread", "--box", "0", "215", "1000", "470", "book/p3"]) == ["crossread", "--box=0 215 1000 470", "book/p3"]
    assert f(["view", "book/p3", "--box", "region:2", "--dpi", "300"]) == ["view", "book/p3", "--box=region:2", "--dpi", "300"]
    assert f(["view", "book/p3", "--box", "0 1 2 3"]) == ["view", "book/p3", "--box=0 1 2 3"]
    assert f(["view", "book/p3", "--box", "0,", "1,", "2,", "3"]) == ["view", "book/p3", "--box=0, 1, 2, 3"]
    # what was refused before is still refused by the box's own reading: three numbers, two boxes
    assert f(["view", "book/p3", "--box", "0", "1", "2"]) == ["view", "book/p3", "--box=0 1 2"]
    assert f(["view", "--box", *"0 1 2 3 4 5 6 7".split(), "book/p3"]) == ["view", "--box=0 1 2 3 4 5 6 7", "book/p3"]
    assert f(["view", "book/p3", "--box"]) == ["view", "book/p3", "--box"]


def test_a_view_with_the_reference_after_the_box(book, capsys):
    assert run("view", "--box", "0", "0", "500", "500", "book/p1") == 0
    out = capsys.readouterr().out
    assert "box [0.0, 0.0, 500.0, 500.0] (the box given)" in out
    assert run("view", "--box", "0", "0", "500", "book/p1") == 1
    assert "--box" in capsys.readouterr().err


def test_export_to_a_folder_is_refused_with_a_file_to_name(book, tmp_path, capsys):
    folder = tmp_path / "out"
    folder.mkdir()
    assert run("export", "book/p1/t7", "--out", str(folder)) == 1
    err = capsys.readouterr().err
    assert "is a folder: name the file" in err and str(folder / "t7.csv") in err
    assert not any(folder.iterdir())
    assert run("export", "book/p1/t7", "--out", str(folder / "t7.csv")) == 0
    assert (folder / "t7.csv").is_file()
