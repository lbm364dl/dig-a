"""R54: folio is the old name of diga; `import folio`, `folio.X` and `python -m folio` still work, on the same modules."""
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def test_folio_modules_are_diga_modules():
    import diga.cli
    import diga.element
    import folio
    import folio.cli
    from folio import lib
    from folio.element import Element
    assert folio.cli is diga.cli and lib is diga.lib and Element is diga.element.Element
    assert diga.cli.__spec__.name == "diga.cli"


def test_python_m_folio_and_diga_run_the_cli():
    env = dict(os.environ, PYTHONPATH=str(SRC))
    for name in ("folio", "diga"):
        r = subprocess.run([sys.executable, "-m", name, "--help"], capture_output=True, text=True, env=env)
        assert r.returncode == 0 and "usage: dig-a" in r.stdout


def test_diga_env_aliases_folio_env():
    env = dict(os.environ, PYTHONPATH=str(SRC), DIGA_BY="someone")
    env.pop("FOLIO_BY", None)
    r = subprocess.run([sys.executable, "-c", "import diga.lib as l; print(l.who(None))"], capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "someone"
