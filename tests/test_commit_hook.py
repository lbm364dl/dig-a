import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "tools" / "git-hooks" / "pre-commit"
TURN_ON = 'git config core.hooksPath "$(git rev-parse --show-toplevel)/tools/git-hooks"'


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def test_the_commit_hook_can_run():
    assert HOOK.is_file() and os.access(HOOK, os.X_OK), f"{HOOK} must be an executable file"
    for check in ("tests/test_comments_say_what_code_does.py", "tests/test_docs_match_code.py"):
        assert check in HOOK.read_text(encoding="utf-8") and (ROOT / check).is_file(), f"the hook names {check}: it must exist"


def test_the_commit_hook_is_turned_on_in_this_checkout():
    if _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("not a git checkout: nothing is committed from here")
    where = _git("config", "core.hooksPath").stdout.strip()
    assert where, f"commits here are not checked. Turn the hook on once, in the main checkout:\n  {TURN_ON}"
    hook = (Path(where) if os.path.isabs(where) else ROOT / where) / "pre-commit"
    assert hook.is_file() and os.access(hook, os.X_OK), (
        f"core.hooksPath is {where!r}, which holds no executable pre-commit. Point it at this repository's hooks:\n  {TURN_ON}")
