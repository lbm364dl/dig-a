"""Statements in the docs and help texts that can be checked against the code mechanically."""
import argparse
import ast
import difflib
import inspect
import re
import textwrap
from pathlib import Path

from diga import cli, element, harness, refresh, runner, settles

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "diga"


def test_every_refresh_kind_is_listed_in_harness_doc():
    text = (ROOT / "docs" / "harness.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^  - `([a-z_]+)`[ :]", text, re.M))
    assert set(refresh.KINDS) <= listed, sorted(set(refresh.KINDS) - listed)


def _sub(name):
    p = cli.parser()
    act = next(a for a in p._actions if getattr(a, "choices", None) and name in a.choices)
    return act.choices[name]


def test_decide_help_names_the_claims_dig_a_checks():
    src = inspect.getsource(settles._check)
    kinds = set(re.findall(r'kind == "([a-z]+)"', src)) - {"person"}      # person: written by the viewer, refused from an agent
    assert kinds >= {"sum", "same", "rate", "ratio"}, kinds
    act = next(a for a in _sub("decide")._actions if a.dest == "settled_by")
    named = set(re.findall(r"(?:checks: |\bor |\bOr )([a-z]+):(?=[A-Z]| \()", act.help)) - {"head"}     # head:TEXT: a SOURCE
    assert named == kinds, named


def test_element_docstring_names_every_event_kind():
    text = "\n".join(f.read_text(encoding="utf-8") for f in SRC.glob("*.py"))
    written = set(re.findall(r'_append\(\s*"([a-z_]+)"', text)) | {"retire_reading"}
    replayed = set(re.findall(r'\bk == "([a-z_]+)"', (SRC / "element.py").read_text(encoding="utf-8")))
    doc = element.__doc__
    missing = sorted(k for k in written | replayed if not re.search(rf"\b{k}\b", doc))
    assert not missing, missing


# ---- docs/model.md: the lists that mirror a list in the code ----

def _model_section(title):
    text = (ROOT / "docs" / "model.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert m, f"docs/model.md has no section '{title}'"
    return m.group(1)


def _first_column(section):
    """The `names` in the first cell of a section's table rows."""
    return re.findall(r"^\| `([^`]+)` \|", section, re.M)


def _tree(obj=None):
    """The AST of one function, or of every module of src/diga."""
    if obj is not None:
        return [ast.parse(textwrap.dedent(inspect.getsource(obj)))]
    return [ast.parse(f.read_text(encoding="utf-8")) for f in SRC.glob("*.py")]


def _str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def test_model_lists_every_kind_of_run():
    assert _first_column(_model_section("Kinds of run")) == list(runner.KINDS)


def test_model_lists_every_unit_state():
    """Every state harness.state gives a unit: the values of `state` in its dicts and `update(state=...)` calls, both branches of a
    conditional included."""
    code = set()
    for t in _tree(harness.state):
        for n in ast.walk(t):
            vals = []
            if isinstance(n, ast.keyword) and n.arg == "state":
                vals.append(n.value)
            if isinstance(n, ast.Dict):
                vals += [v for k, v in zip(n.keys, n.values) if _str(k) == "state"]
            for v in vals:
                code |= {x for x in map(_str, [v.body, v.orelse] if isinstance(v, ast.IfExp) else [v]) if x}
    assert code, "no state found in harness.state"
    assert set(_first_column(_model_section("States of a unit"))) == code


def test_model_lists_every_outcome_that_closes_a_doubt():
    """Every literal outcome passed to `.resolve(ISSUE, OUTCOME, ...)` anywhere in src/diga, and confirm's --outcome choices."""
    act = next(a for a in _sub("confirm")._actions if a.dest == "outcome")
    code = set(act.choices)
    for t in _tree():
        for n in ast.walk(t):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "resolve":
                out = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "outcome"), None)
                if _str(out):
                    code.add(_str(out))
    assert set(_first_column(_model_section("States of a doubt"))) == code


def test_model_names_every_event_group():
    """The groups of element.py's docstring: each line of its event list that is not a continuation starts with the group's name,
    followed by the first event kind of the group (a kind dig-a writes or replays)."""
    text = "\n".join(f.read_text(encoding="utf-8") for f in SRC.glob("*.py"))
    kinds = set(re.findall(r'_append\(\s*"([a-z_]+)"', text)) | set(re.findall(r'\bk == "([a-z_]+)"', text))
    body = element.__doc__.split("The events, by what they touch:")[1].strip("\n").split("\n\n")[0].splitlines()
    least = min(len(l) - len(l.lstrip()) for l in body)
    groups = []
    for l in body:
        if len(l) - len(l.lstrip()) != least:
            continue
        words = l.split()
        cut = next(i for i, w in enumerate(words) if w.strip(",(") in kinds)
        groups.append(" ".join(words[:cut]))
    line = next(l for l in _model_section("Stored things").splitlines() if "groups of" in l)
    assert re.findall(r"`([a-z ]+)`", line) == groups


def test_model_names_every_claim_kind():
    """The kinds settles._check takes: every string `kind` is compared to there."""
    kinds = set()
    for t in _tree(settles._check):
        for n in ast.walk(t):
            if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "kind":
                kinds |= {x for x in map(_str, n.comparators) if x}
    row = next(l for l in _model_section("Stored things").splitlines() if l.startswith("| claim |"))
    assert set(re.findall(r"`([a-z]+):?`", row.split("|")[2].split("checks:")[1])) == kinds
# Every `dig-a NAME` written as a command names a subcommand that exists, with options that command has.

DOC_FILES = ("docs/*.md", "AGENTS.md", "CLAUDE.md", "README.md", ".claude/skills/*/SKILL.md")
NOT_A_MANUAL = {"docs/requests.md"}                       # a ledger of what was asked, quoted as it was asked
GLOBAL_OPTIONS = {"--as-maintainer"}                      # taken off the command line before parsing (runner.pop_maintainer)
SPAN = re.compile(r"(`+)(.+?)\1", re.S)
IN_SPAN = re.compile(r"(?:^|(?<=&& )|(?<=; )|(?<=\| )|(?<=\$\()|(?<=\())dig-a ([a-z][a-z0-9-]*)((?:(?!dig-a ).)*)", re.S)
CLAUSE_END = re.compile(r",\s|\.\s|:\s|;|\)|\n|\b(?:then|or|and)\b|dig-a ")


def _commands():
    act = next(a for a in cli.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return act.choices


def _placeholders(cmds):
    """The upper-case words the parser itself uses for an argument (REF, SLUG, FILE, …)."""
    out = set()
    for sp in cmds.values():
        for a in sp._actions:
            out |= set(re.findall(r"[A-Z][A-Z_]+", str(a.metavar or "")))
            if not a.option_strings:
                out.add(a.dest.upper())
    return out


def _texts(root):
    """(where, text, is_code_block) for every string literal of src/diga and every line of the docs that holds `dig-a`."""
    for f in sorted((root / "src" / "diga").glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        parts = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
        for n in ast.walk(tree):
            if isinstance(n, ast.JoinedStr):
                t = "".join(v.value if isinstance(v, ast.Constant) else "<VALUE>" for v in n.values)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in parts:
                t = n.value
            else:
                continue
            if "dig-a" in t:
                yield f"{f.relative_to(root)}:{n.lineno}", t, False
    for f in sorted({p for g in DOC_FILES for p in root.glob(g)}):
        if str(f.relative_to(root)) in NOT_A_MANUAL:
            continue
        fence = False
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("```"):
                fence = not fence
            elif "dig-a" in line:
                yield f"{f.relative_to(root)}:{i}", line, fence


def named_commands(root, cmds):
    """(where, name, rest) for each `dig-a NAME` written as a command: in a code span or code block, at its start or after a shell
    separator; or in running text with an argument after it (an option, a quote, a path, a placeholder such as REF; a `…` or an
    f-string value only when an argument or the end of the clause follows it)."""
    words = "|".join(sorted(_placeholders(cmds), key=len, reverse=True))
    arg = re.compile(r" (?:--?[a-z]|\[|\"|'|[\w.-]+/|(?:%s)\b|(?:…|<VALUE>)(?=/| --| …|\)|$))" % words)
    for where, t, code in _texts(root):
        for s in [t] if code else [m.group(2) for m in SPAN.finditer(t)]:
            for m in IN_SPAN.finditer(s.strip()):
                yield where, m.group(1), m.group(2)
        if code:
            continue
        prose = SPAN.sub("``", t)
        for m in re.finditer(r"dig-a ([a-z][a-z0-9-]*)", prose):
            rest = prose[m.end():]
            if arg.match(rest):
                rest = re.sub(r'"[^"]*"', '""', rest)
                yield where, m.group(1), rest[:CLAUSE_END.search(rest + "\n").start()]


def wrong_commands(root):
    """What the texts under `root` name as a dig-a command, subcommand word or option that the parser does not have."""
    cmds = _commands()
    out = []
    for where, name, rest in named_commands(root, cmds):
        if name not in cmds:
            near = difflib.get_close_matches(name, cmds, n=3)
            out.append(f"{where}: `dig-a {name}` is not a dig-a command" + (f" (close: {', '.join(near)})" if near else ""))
            continue
        sp = cmds[name]
        have = {o for a in sp._actions for o in a.option_strings} | GLOBAL_OPTIONS
        for o in re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", rest):
            if not any(h.startswith(o) for h in have):
                out.append(f"{where}: `dig-a {name}` has no option {o}")
        first = next((a for a in sp._actions if not a.option_strings and a.choices), None)
        word = re.match(r" ([a-z][a-z-]*)\b(?![/.])", rest)
        if first is not None and word and word.group(1) not in first.choices:
            out.append(f"{where}: `dig-a {name} {word.group(1)}`: its first word is one of {', '.join(first.choices)}")
    return sorted(set(out))


def test_every_command_named_to_agents_exists():
    wrong = wrong_commands(ROOT)
    assert not wrong, (
        "\nThese texts tell an agent to run a dig-a command or option that does not exist:\n  " + "\n  ".join(wrong) +
        "\n\nName a command and options that exist (`dig-a --help` and `dig-a COMMAND --help` list them). When the text is not a "
        "command (dig-a as the subject of a sentence, a name recorded in the log), write it without backticks and without an "
        "argument after it.")


def test_global_options_are_taken_before_parsing():
    from diga import runner
    for o in GLOBAL_OPTIONS:
        assert runner.pop_maintainer(["show", o, "why"]) == (["show"], "why")
