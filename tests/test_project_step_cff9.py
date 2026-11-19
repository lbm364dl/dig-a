"""Project step run 20261118T163639-project-cff9: a comment can be answered under a run's own long signature (Mappas c021)."""
import pytest

from diga import viewer

from test_folio import library  # noqa: F401  (the fixture)


def test_a_runs_own_long_signature_answers_a_comment(library):
    cm = viewer.add_comment("book", {"text": "is this figure right?", "page": 1, "by": "maintainer"})
    by = "claude subagent (sonnet, mappas-brasil-1841-42 mg-import-26-31, run 20261117T123456-mg-import-26-31-ab12)"
    assert len(by) > 100
    viewer.answer_comment("book", cm["id"], "Fixed.", by)
    with pytest.raises(viewer.Bad, match=r"not '\{'"):
        viewer.answer_comment("book", cm["id"], "Fixed.", "agent {x}")
    with pytest.raises(viewer.Bad, match="at most 200 characters"):
        viewer.answer_comment("book", cm["id"], "Fixed.", "a" * 201)


def test_hold_says_one_question_mark_per_hidden_character(capsys):
    # Mappas c021: the rule was told only by the refusal after the attempt
    from diga import cli
    with pytest.raises(SystemExit):
        cli.main(["hold", "--help"])
    assert "one ? for" in capsys.readouterr().out


def test_trial_box_says_when_the_table_has_no_box():
    # Mappas c037: 'pad:15' is valid; the table had no box, and the message spoke of the spec
    from diga import cli, lib
    assert cli._trial_box([10, 10, 20, 20], "pad:5") == [5, 5, 25, 25] and cli._trial_box([1, 2, 3, 4], "page") is None
    with pytest.raises(lib.FolioError, match="no box of its own"):
        cli._trial_box(None, "pad:15")
    with pytest.raises(lib.FolioError, match="'page' .*or 'pad:N'"):
        cli._trial_box([1, 2, 3, 4], "pad15")


def test_harness_done_dry_run_lists_and_records_nothing(library, tmp_path, capsys):
    # Censo c003: done was the only way to see what hand-in lacks, and it accepted at once with a placeholder report
    from diga import harness as H, lib
    from test_folio import run
    from test_progress import HARNESS
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    n = len(lib.read_jsonl(H.log_path("book"))) if hasattr(H, "log_path") else None
    rc = run("harness", "done", "book", "u1", "--dry-run")
    out = capsys.readouterr().out
    assert "nothing recorded (--dry-run)" in out and rc in (0, 1)
    assert H.state("book")[1]["u1"]["state"] != "done"
    if n is not None:
        assert len(lib.read_jsonl(H.log_path("book"))) == n
