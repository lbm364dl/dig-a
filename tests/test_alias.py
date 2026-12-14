"""Package identity and DIGA_* environment variable checks."""
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_python_m_diga_runs_the_cli():
    env = dict(os.environ, PYTHONPATH=str(SRC))
    r = subprocess.run([sys.executable, "-m", "diga", "--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "usage: dig-a" in r.stdout


def test_diga_env_sets_by():
    env = dict(os.environ, PYTHONPATH=str(SRC), DIGA_BY="someone")
    r = subprocess.run([sys.executable, "-c", "import diga.lib as l; print(l.who(None))"], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "someone"
