"""`dig-a --help` is the map of commands: every command is registered with its purpose, and the list is read from there."""
import argparse
import re

import pytest

from diga import cli, purpose
from test_comments_say_what_code_does import history


def _sub(p):
    return next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))


def _listed(text):
    """The command names the top-level help lists, in order, with the group title above each."""
    out, group = [], None
    for line in text.splitlines():
        m = re.match(r"^([* ]) ([a-z][a-z-]*) {2,}\S", line)
        if m:
            out.append((group, m.group(2), m.group(1) == "*"))
        elif line.split(": ", 1)[0] in {g.title for g in purpose.ORDER}:
            group = line.split(": ", 1)[0]
    return out


def test_every_command_has_a_purpose_from_the_fixed_set():
    missing = [n for n, sp in _sub(cli.parser()).choices.items()
               if not isinstance(getattr(sp, "purpose", None), purpose.Purpose) or purpose.group_of(sp.purpose) not in purpose.ORDER]
    assert not missing, missing


def test_top_level_help_names_every_command_exactly_once(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    names = [n for _, n, _ in _listed(capsys.readouterr().out)]
    assert sorted(names) == sorted(_sub(cli.parser()).choices), set(names) ^ set(_sub(cli.parser()).choices)


def test_groups_come_from_the_registration_common_first_retired_last():
    sub = _sub(cli.parser())
    listed = _listed(cli.parser().format_help())
    for group, name, starred in listed:
        p = sub.choices[name].purpose
        assert (group, starred) == (p.title, p.common), name
    titles = [g for g, _, _ in listed]
    assert titles[-1] == purpose.RETIRED.title
    assert [t for i, t in enumerate(titles) if t not in titles[:i]] == [g.title for g in purpose.ORDER]
    for g in purpose.ORDER:
        stars = [s for t, _, s in listed if t == g.title]
        assert stars == sorted(stars, reverse=True), g.title


def test_a_command_registered_with_a_purpose_shows_under_it():
    p = cli.Commands(prog="x", description="d")
    sub = p.add_subparsers(dest="cmd", parser_class=argparse.ArgumentParser)
    for name, use in (("b-one", purpose.SEE), ("a-two", purpose.common(purpose.SEE)), ("c-three", purpose.TOOL)):
        sub.add_parser(name, help=f"{name} line").purpose = use
    assert _listed(p.format_help()) == [("See the page", "a-two", True), ("See the page", "b-one", False),
                                         ("dig-a itself", "c-three", False)]


def test_a_command_with_no_purpose_cannot_be_listed():
    p = cli.Commands(prog="x", description="d")
    sub = p.add_subparsers(dest="cmd", parser_class=argparse.ArgumentParser)
    sub.add_parser("lost", help="no purpose")
    with pytest.raises(AttributeError):
        p.format_help()


def test_a_subcommand_help_is_not_the_map(capsys):
    with pytest.raises(SystemExit):
        cli.main(["show", "--help"])
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("required: REF") and out[1].startswith("usage: dig-a show ")


def test_one_line_helps_carry_no_history():
    found = {c.dest: h for c in _sub(cli.parser())._choices_actions if (h := history(c.help))}
    assert not found, found
