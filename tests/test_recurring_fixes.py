"""check and issues --help point to each other's page selector."""
import pytest

from diga import cli


def test_check_and_issues_help_cross_reference_each_other(capsys):
    with pytest.raises(SystemExit):
        cli.main(["check", "--help"])
    assert "dig-a issues SLUG --page N" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["issues", "--help"])
    assert "dig-a check SLUG/pN/ELEMENT" in capsys.readouterr().out
