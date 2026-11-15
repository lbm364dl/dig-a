"""Test-wide settings. The test suite acts as the maintainer (R57): commands that change a book need a harness run's token
(DIGA_RUN) or the maintainer's escape; fixtures build books directly, so they take the escape. Tests of the gate itself unset it."""
import pytest


@pytest.fixture(autouse=True)
def _as_maintainer(monkeypatch):
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")
    monkeypatch.delenv("DIGA_RUN", raising=False)


def pytest_configure(config):
    config.addinivalue_line("markers", "structure: the test holds units to the structure check at hand-in (R61), as dig-a does")


@pytest.fixture(autouse=True)
def _structure_only_where_tested(request, monkeypatch):
    """R61: every unit handed in has every element part of an item. Fixture books are built for other checks and put nothing in
    items, so the structure check is left out of hand-in except in the tests marked `structure` (tests/test_items.py)."""
    if request.node.get_closest_marker("structure"):
        return
    from diga import items
    monkeypatch.setattr(items, "problems", lambda els: [])
