"""The viewer's one focus, in a real browser: every way of pointing at one thing (each Review kind, a comment's Show, a deep link,
clicking a cell in the table or a box on the scan, a printed line no cell holds) lights it the same way on both sides: a ring with the
scan dimmed around it on the left (#xpLink .fxring / .fxdim), the cell or row outlined and tinted on the right (.fx / .fxr), and
none of the old faint marks (the yellow or red bands, the comment-only spotlight, the amber multi-select outline).

Runs only where Playwright and its Chromium are installed (`.venv/bin/python -m pip install playwright` and
`.venv/bin/python -m playwright install chromium-headless-shell`); skipped otherwise. DIGA_TEST_VIEWER_HTML=<file> runs it against
another page, one HTML file (to show that it fails on an older one)."""
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from diga import lib, pin, viewer
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_pin import ROWS, grid_tokens, store

sync_api = pytest.importorskip("playwright.sync_api")

FOCUS = """() => { const f = S.focus, vis = q => { const e = document.querySelector(q); return !!e && getComputedStyle(e).display !== 'none' };
  const tag = document.querySelector('#fxTag');
  return { id: f && f.id, rings: document.querySelectorAll('#xpLink .fxring').length, dim: document.querySelectorAll('#xpLink .fxdim').length,
    fx: [...document.querySelectorAll('.fx')].map(e => e.dataset.cell || e.dataset.row || e.dataset.id || e.className),
    fxr: [...document.querySelectorAll('.fxr')].map(e => e.dataset.row), tag: !!tag && !tag.hidden ? tag.textContent.trim() : null,
    old: { band: vis('#band'), cband: vis('#cband'), spot: !!document.querySelector('#notes .spot'), msel: document.querySelectorAll('#tw .msel').length } } }"""


@pytest.fixture
def served(library, tmp_path, monkeypatch):
    """A pinned table with every kind of thing to review: a row printed but left out (Madioen: a printed line no cell holds),
    a held digit, an open doubt, a misprint kept, comments on a cell, on several things, and on a region."""
    if os.environ.get("DIGA_TEST_VIEWER_HTML"):
        monkeypatch.setattr(viewer, "page_html", lambda: Path(os.environ["DIGA_TEST_VIEWER_HTML"]).read_text(encoding="utf-8"))
    rows = [r for r in ROWS if r[0] != "Madioen"]
    text = "\n".join(f"{label} | " + " | ".join(f"{v:,}".replace(",", ".") for v in vals) for label, *vals in rows)
    text = text.replace("6.789 | 12", "6.78? | 12")          # Batavia's rice: a digit held
    f = tmp_path / "t9.txt"
    f.write_text(text, encoding="utf-8")
    assert run("import", "book/p1/t9", str(f), "--lines", "--columns", "region,maize,rice,cassava,cotton", "--method", "typed") == 0
    assert run("name", "book/p1/t9", "--printed", "Table 9 · Made up") == 0
    store("book", 1, grid_tokens())                          # the page prints all eight rows
    pin.pin_element(Element(lib.Ref.parse("book/p1/t9")))
    run("check", "book/p1/t9")                               # Madioen stays a line the page's coverage lists (Review: unclaimed)
    assert run("flag", "book/p1/t9/r001/maize", "--reason", "looks like 1284", "--why", "look-alike") == 0
    assert run("confirm", "book/p1/t9/r003/cassava", "--outcome", "misprint kept", "--note", "the parts give 132", "--seen", "123",
               "--why", "misprint", "--evidence", "column-sum") == 0
    R = "book/p1/t9"
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "ref": R, "row": "r004", "col": "rice", "text": "one cell", "by": "ana"})
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "text": "several things", "by": "ana",
                                       "targets": [{"ref": R, "row": "r002", "col": "maize"}, {"ref": R, "row": "r006", "col": "cotton"}, {"ref": R, "row": "r007"}]})
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "box": [80, 40, 300, 80], "text": "a region", "by": "ana"})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), viewer.handler())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/"
    finally:
        srv.shutdown()


@pytest.fixture
def page():
    try:
        p = sync_api.sync_playwright().start()
    except Exception as e:      # noqa: BLE001
        pytest.skip(f"no Playwright: {e}")
    try:
        b = p.chromium.launch()
    except Exception as e:      # noqa: BLE001
        p.stop()
        pytest.skip(f"no Chromium for Playwright: {e}")
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    b.close()
    p.stop()


def wait_focus(pg, prefix):
    try:
        pg.wait_for_function("p => S.focus && S.focus.id.startsWith(p) && document.querySelectorAll('#xpLink .fxring').length > 0", arg=prefix, timeout=15000)
    except sync_api.TimeoutError:
        pytest.fail(f"no focus {prefix!r} on both sides: {pg.evaluate(FOCUS)}")
    pg.mouse.move(3, 890)                  # off the table: the row band under the pointer is hover, not focus
    pg.wait_for_timeout(250)
    return pg.evaluate(FOCUS)


def same_focus(st, cells=(), rows=(), tag=None):
    """The one focus on both sides, nothing in the old style."""
    assert st["rings"] >= 1 and st["dim"] == 1, st                    # left: ringed, the scan dimmed around it
    for k in cells:
        assert k in st["fx"], st                                       # right: the cell outlined and tinted
    for r in rows:
        assert r in st["fxr"], st                                      # right: the row
    assert st["fx"] or st["fxr"], st
    if tag:
        assert st["tag"] and tag in st["tag"], st                      # labelled with what it is
    assert st["old"] == {"band": False, "cband": False, "spot": False, "msel": 0}, st


def review(pg, base, kind, text=None):
    pg.goto(base + "#book/p1")
    pg.wait_for_function("() => S.pv && S.page === 1", timeout=15000)
    pg.evaluate("reviewOpen()")
    pg.wait_for_selector(f"#rvTabs button[data-k='{kind}']", timeout=20000)
    pg.click(f"#rvTabs button[data-k='{kind}']")
    rows = pg.locator("#rvB .ri", has_text=text) if text else pg.locator("#rvB .ri")
    rows.first.click()


def test_every_entry_point_gives_the_same_focus(served, page):
    pg, base = page, served
    # Review, each kind
    review(pg, base, "unclaimed")
    st = wait_focus(pg, "rv:unclaimed")
    same_focus(st, rows=["r005"], tag="printed, not held: ")
    assert "6.789" in st["tag"] or "Madioen" in st["tag"]
    review(pg, base, "doubt", "looks like 1284")
    same_focus(wait_focus(pg, "rv:doubt"), cells=["r001|maize"], tag="open doubt")
    review(pg, base, "held")
    same_focus(wait_focus(pg, "rv:held"), cells=["r002|rice"], tag="held digit: 6.78?")
    review(pg, base, "misprint")
    same_focus(wait_focus(pg, "rv:misprint"), cells=["r003|cassava"], tag="misprint kept")
    review(pg, base, "comment", "one cell")
    same_focus(wait_focus(pg, "cm:"), cells=["r004|rice"], tag="comment")
    review(pg, base, "comment", "several things")
    same_focus(wait_focus(pg, "cm:"), cells=["r002|maize", "r006|cotton"], rows=["r007"], tag="comment on 2 cells and 1 line")
    # Esc ends it on both sides; Esc again goes back to Review
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    st = pg.evaluate(FOCUS)
    assert st["id"] is None and st["rings"] == 0 and not st["fx"] and not st["fxr"] and st["tag"] is None
    pg.keyboard.press("Escape")
    pg.wait_for_function("() => document.body.classList.contains('review')", timeout=5000)
    pg.keyboard.press("Escape")
    # a comment on a region: its spot on the scan, its card in Comments
    review(pg, base, "comment", "a region")
    st = wait_focus(pg, "cm:")
    assert st["rings"] == 1 and st["dim"] == 1 and st["fx"] == [st["id"][3:]], st      # the comment card itself
    # a comment's Show
    pg.evaluate("setTab('cm')")
    pg.locator("#tabCm .cm", has_text="one cell").first.click()
    pg.locator("#tabCm .cm", has_text="one cell").locator("button[data-a=show]").click()
    same_focus(wait_focus(pg, "cm:"), cells=[])
    # a deep link to one cell
    pg.goto(base + "#book/p1/t9/r006/maize")            # followed from the page already open (hashchange)
    same_focus(wait_focus(pg, "cell:book/p1/t9/r006|maize"), cells=["r006|maize"])
    # a click on a cell in the table, then on a box on the scan
    pg.locator('#tw td[data-cell="r007|rice"]').click()
    same_focus(wait_focus(pg, "cell:book/p1/t9/r007|rice"), cells=["r007|rice"])
    pg.wait_for_timeout(700)                               # the view's glide to the figure ends first
    pg.evaluate("fitPage()")
    pg.wait_for_timeout(300)
    bb = pg.locator('#cells .cb[data-cell="r001|cotton"]').bounding_box()
    pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    same_focus(wait_focus(pg, "cell:book/p1/t9/r001|cotton"), cells=["r001|cotton"])
    # a click on the printed line no cell holds
    pg.wait_for_timeout(700)                               # the view's glide to the figure ends first
    pg.evaluate("fitPage()")
    pg.wait_for_timeout(300)
    bb = pg.locator("#cells .ub").first.bounding_box()
    pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    same_focus(wait_focus(pg, "line:"), rows=["r005"], tag="printed, not held")
    # hovering the table's target lights the scan's ring
    pg.locator(".fxr").first.hover()
    assert pg.evaluate("document.querySelector('#xpLink').classList.contains('hov')")
    assert not pg.errors, pg.errors
