"""R54: the project is dig-a (package diga); the old name folio is gone; DIGA_* environment variables alias FOLIO_*."""
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_folio_is_gone():
    env = dict(os.environ, PYTHONPATH=str(SRC))
    r = subprocess.run([sys.executable, "-c", "import folio"], capture_output=True, text=True, env=env)
    assert r.returncode != 0


def test_python_m_diga_runs_the_cli():
    env = dict(os.environ, PYTHONPATH=str(SRC))
    r = subprocess.run([sys.executable, "-m", "diga", "--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "usage: dig-a" in r.stdout


def test_diga_env_aliases_folio_env():
    env = dict(os.environ, PYTHONPATH=str(SRC), DIGA_BY="someone")
    env.pop("FOLIO_BY", None)
    r = subprocess.run([sys.executable, "-c", "import diga.lib as l; print(l.who(None))"], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "someone"
