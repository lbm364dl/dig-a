"""Test-wide settings. The test suite acts as the maintainer (R57): commands that change a book need a harness run's token
(DIGA_RUN) or the maintainer's escape; fixtures build books directly, so they take the escape. Tests of the gate itself unset it."""
import pytest


@pytest.fixture(autouse=True)
def _as_maintainer(monkeypatch):
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")
    monkeypatch.delenv("DIGA_RUN", raising=False)
