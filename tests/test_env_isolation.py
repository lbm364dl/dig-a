"""Tests do not depend on the environment of the run that starts them (tests/conftest.py `_copies_of_code_in_tmp`): a settle loop runs
the suite with every variable of its run but DIGA_RUN, so DIGA_WAVE (harness.wave), DIGA_PARALLEL (settling) and FOLIO_VLM_PROVIDER
(readers.provider_cfg) must be unset for each test, or the harness test fails on unchanged code whenever a run sets them, or a test
that monkeypatches the default provider's own transport is steered at a different one it never touched."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_run_variables_are_unset_in_every_test():
    for k in ("DIGA_RUN", "DIGA_WAVE", "DIGA_PARALLEL", "FOLIO_VLM_PROVIDER"):
        assert k not in os.environ, k


def test_harness_test_passes_with_diga_wave_set(tmp_path):
    env = {**os.environ, "DIGA_WAVE": "10", "DIGA_PARALLEL": "3"}
    env.pop("PYTEST_XDIST_WORKER", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:xdist", "-p", "no:cacheprovider",
                        "tests/test_folio.py", "-k", "hands_out_units_checks_them"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]
