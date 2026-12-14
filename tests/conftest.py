"""Test-wide settings. The test suite acts as the maintainer (R57): commands that change a book need a harness run's token
(DIGA_RUN) or the maintainer's escape; fixtures build books directly, so they take the escape. Tests of the gate itself unset it."""
import os

import pytest


@pytest.fixture(autouse=True)
def _as_maintainer(monkeypatch):
    monkeypatch.setenv("DIGA_MAINTAINER", "test suite")


@pytest.fixture(autouse=True)
def _copies_of_code_in_tmp(tmp_path, monkeypatch):
    """A test never touches the copies of dig-a's code that real runs are working in (settling.copies_dir)."""
    monkeypatch.setenv("DIGA_COPIES", str(tmp_path / "copies-of-code"))
    monkeypatch.delenv("DIGA_RUN", raising=False)
    monkeypatch.delenv("DIGA_WAVE", raising=False)
    monkeypatch.delenv("DIGA_PARALLEL", raising=False)
    # a vision-model provider set in the run's own environment (readers.provider_cfg) must not steer a test that monkeypatches the
    # default provider's own urlopen/_post and expects to be asked nothing of a real service (test_diga, test_markup)
    monkeypatch.delenv("DIGA_VLM_PROVIDER", raising=False)
    # a relay running on this machine (dig-a relay serve) is the way to the real gateway: no test reaches it unless it starts its own
    monkeypatch.setenv("DIGA_RELAY_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("DIGA_RELAY_DIR", str(tmp_path / "relay"))
    monkeypatch.setenv("DIGA_SYSTEMD_DIR", str(tmp_path / "systemd-user"))
    # local dig-a neural models (llama-server, weights/, .venv-ml) are isolated from unit tests that mock readers.vlm;
    # tests of the custom models explicitly override these env vars
    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    monkeypatch.setenv("DIGA_MODELS_DIR", str(tmp_path / "no-models"))
    monkeypatch.setenv("DIGA_MODELS_PYTHON", "off")
    monkeypatch.delenv("DIGA_DEFAULT_READER", raising=False)


@pytest.fixture(autouse=True)
def _relay_up_unless_tested(request, monkeypatch):
    """Commands that start runs or readings in bulk refuse while the relay is down (relay.need_up). Tests launch fake runs with no
    relay, so the check is held only in the tests marked `relay_check` (tests/test_relay_bypass.py)."""
    if request.node.get_closest_marker("relay_check"):
        return
    from diga import relay
    monkeypatch.setattr(relay, "need_up", lambda what, **k: None)
    # results kept by what they read (diga.track) see the files, not a function a test patches in their place (a test that swaps
    # words.tokens between two checks of one unit); tests/test_track.py turns it on. The suite passes with it on too (2026-11-24,
    # all but that one test)
    if os.environ.get("DIGA_TEST_MEMO") != "1":          # DIGA_TEST_MEMO=1: the whole suite with it on
        monkeypatch.setenv("DIGA_MEMO", "0")


@pytest.fixture(autouse=True)
def _typed_figures_only_where_tested(request, monkeypatch):
    """R111: `import` refuses figures no reader read. Fixture tables are typed straight into a book with no reading for other checks,
    so the gate is held only in the tests marked `typed` (tests/test_typed.py)."""
    if request.node.get_closest_marker("typed"):
        return
    from diga import typed
    monkeypatch.setattr(typed, "new_figures", lambda *a, **k: [])


def pytest_configure(config):
    config.addinivalue_line("markers", "relay_check: the test holds bulk commands to a running relay, as dig-a does")
    config.addinivalue_line("markers", "typed:the test holds imports to R111 (figures come from the readers), as dig-a does")
    config.addinivalue_line("markers", "faithful: the test holds units to the faithful record at hand-in (R68), as dig-a does")
    config.addinivalue_line("markers", "placement: the test holds units to placement at hand-in (R24), as dig-a does")
    config.addinivalue_line("markers", "structure: the test holds units to the structure check at hand-in (R61), as dig-a does")
    config.addinivalue_line("markers", "legend: the test holds units to the book's legend at hand-in, as dig-a does")
    config.addinivalue_line("markers", "build: the test holds units to the page's build at hand-in (R74), as dig-a does")


@pytest.fixture(autouse=True)
def _legend_only_where_tested(request, monkeypatch):
    """Every mark a unit's tables print (a figure in parentheses, dots, a dash, italic type) has a meaning from the book's legend, or is
    said once to be explained nowhere. Fixture tables print dashes and dots for other checks, so this is held only in the tests marked
    `legend` (tests/test_legend.py)."""
    if request.node.get_closest_marker("legend"):
        return
    from diga import legend
    monkeypatch.setattr(legend, "problems", lambda els: [])


@pytest.fixture(autouse=True)
def _structure_only_where_tested(request, monkeypatch):
    """R61: every unit handed in has every element part of an item. Fixture books are built for other checks and put nothing in
    items, so the structure check is left out of hand-in except in the tests marked `structure` (tests/test_items.py)."""
    if request.node.get_closest_marker("structure"):
        return
    from diga import items
    monkeypatch.setattr(items, "problems", lambda els: [])


@pytest.fixture(autouse=True)
def _placement_only_where_asked(request, monkeypatch):
    """R24: every unit handed in has its cells placed and looked at. Fixture books are built for other checks, so in tests placement is
    held only where the fixture's harness says `placed = true` (tests/test_placement.py) or the test is marked `placement`."""
    if request.node.get_closest_marker("placement"):
        return
    from diga import harness
    monkeypatch.setattr(harness, "placement_bound", _placed_in_fixture)


def _placed_in_fixture(slug, unit, fresh):
    from diga import harness
    try:
        return bool((harness.load(slug).get("done") or {}).get("placed"))
    except Exception:          # noqa: BLE001  (a fixture with no harness)
        return False


@pytest.fixture(autouse=True)
def _faithful_only_where_tested(request, monkeypatch):
    """R68: every table handed in has its printed header recorded and its lines with no figure given a role. Fixture tables are typed
    bare for other checks, so this is held only in the tests marked `faithful`."""
    if request.node.get_closest_marker("faithful"):
        return
    from diga import harness
    monkeypatch.setattr(harness, "faithful_bound", lambda slug, unit, fresh: False)


@pytest.fixture(autouse=True)
def _build_only_where_tested(request, monkeypatch):
    """R74: every page handed in with parts has its build read. Fixture pages are typed for other checks and have none, so this is
    held only in the tests marked `build` (tests/test_build_at_hand_in.py)."""
    if request.node.get_closest_marker("build"):
        return
    from diga import harness
    monkeypatch.setattr(harness, "build_bound", lambda slug, unit, fresh: False)
