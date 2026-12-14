"""A strip whose answer runs past the model's length limit is asked again in two halves, not again whole (Indisch p361/t265a: the
same 16000-token answer twice, 454 s); a strip whose answer cannot fit one answer is cut before asking; the answer's limit is
sized to the strip, so a model that runs on stops early."""
import pymupdf
import pytest

from diga import bands, cli, lib, readers
from diga.element import table

ROWS = [(n, str(100 + 7 * i), str(500 + 11 * i)) for i, n in enumerate(
    ["Alderney", "Bantam", "Cheribon", "Djokja", "Elmina", "Fernando", "Guernsey", "Hobart", "Ivrea", "Jaffna", "Kandy", "Lombok"])]


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "test")
    doc = pymupdf.open()
    pg = doc.new_page()
    for i, (l, x, y) in enumerate(ROWS):
        pg.insert_text((72, 120 + 20 * i), l)
        pg.insert_text((300, 120 + 20 * i), x)
        pg.insert_text((400, 120 + 20 * i), y)
    pdfp = tmp_path / "book.pdf"
    doc.save(pdfp)
    assert cli.main(["add", str(pdfp), "--slug", "book", "--from", "made for the test"]) == 0
    return "book"


def _lines(box):
    return [r for i, r in enumerate(ROWS) if box[1] <= (120 + 20 * i - 4) / 842 * 1000 <= box[3]]


def _reader(calls, too_many):
    def read(reader, slug, page, kind, box, hint=None, rotate=0, head=None, max_tokens=None, retry_overflow=True):
        lines = _lines(box)
        calls.append((len(lines), max_tokens, retry_overflow))
        if len(lines) > too_many:
            raise readers.Overflow("the model did not return JSON (stop: max_tokens): '{\"rows\": [[\"Mrt. . . . . . . . . . .'")
        cols, rows = table(["label", "a", "b"], [list(t) for t in lines])
        return cols, rows, {"reader": reader, "model": "m", "usage": {"input_tokens": 1, "output_tokens": 1}}, None
    return read


def test_overflowing_strip_is_read_in_two_halves(book, monkeypatch):
    calls = []
    monkeypatch.setattr(readers, "read", _reader(calls, too_many=6))
    cols, rows, method, _ = bands.read("vlm", book, 1, [0, 100, 1000, 460], ["label", "a", "b"], n=10, overlap=2)
    assert [r["cells"]["label"] for r in rows] == [r[0] for r in ROWS]          # every line, once, in order
    assert [r["cells"]["a"] for r in rows] == [r[1] for r in ROWS]
    cut = [m for m in method["bands"]["asked"] if m.get("split")]
    assert cut and "cut off" in cut[0]["failed"]
    assert all(not ro for _, _, ro in calls)                       # never the same strip whole again
    assert all(mt and mt <= bands.ANSWER_CAP for _, mt, _ in calls)
    assert not any(n > 6 for n, _, _ in calls[1:] if n != calls[0][0])   # after the overflow only the halves


def test_strip_too_big_for_one_answer_is_cut_before_asking(book, monkeypatch):
    calls = []
    monkeypatch.setattr(readers, "read", _reader(calls, too_many=99))
    monkeypatch.setattr(bands, "ANSWER_CAP", 300)       # one answer holds less than a strip of 10 lines of 3 columns
    cols, rows, method, _ = bands.read("vlm", book, 1, [0, 100, 1000, 460], ["label", "a", "b"], n=10, overlap=2)
    assert [r["cells"]["label"] for r in rows] == [r[0] for r in ROWS]
    assert any("split before asking" in (m.get("failed") or "") for m in method["bands"]["asked"])
    assert max(n for n, _, _ in calls) < 10


def test_too_small_to_cut_is_asked_once_more_compact(book, monkeypatch):
    calls, hints = [], []
    real = _reader(calls, too_many=99)

    def read(*a, **k):
        hints.append(a[5] if len(a) > 5 else k.get("hint"))
        if len(hints) == 1:
            raise readers.Overflow("the model did not return JSON (stop: max_tokens): '...'")
        return real(*a, **k)
    monkeypatch.setattr(readers, "read", read)
    cols, rows, method, _ = bands.read("vlm", book, 1, [0, 100, 1000, 200], ["label", "a", "b"], n=10, overlap=2)
    assert len(hints) == 2 and bands.COMPACT in hints[1]
    assert rows


def test_budget_is_sized_to_the_strip():
    assert bands.answer_budget(500) == bands.ANSWER_FLOOR
    assert bands.answer_budget(2000) == 8000
    assert bands.answer_budget(10 ** 6) == bands.ANSWER_CAP


def test_overflow_is_told_from_other_unusable_answers(monkeypatch):
    monkeypatch.setattr(readers, "provider_cfg", lambda spec=None: ("x", {"api": "anthropic", "model": "m", "url": "u"}))
    monkeypatch.setattr(readers, "_key", lambda: "k")
    monkeypatch.setattr(readers, "_request", lambda *a: None)
    monkeypatch.setattr(readers, "_post", lambda req: {})
    monkeypatch.setattr(readers.lib, "slots", lambda *a, **k: __import__("contextlib").nullcontext())
    for stop, kind in (("max_tokens", readers.Overflow), ("length", readers.Overflow), ("end_turn", readers.Unusable)):
        monkeypatch.setattr(readers, "_answer", lambda api, out, s=stop: ('{"rows": [["a", ', s, "m", None))
        with pytest.raises(readers.Unusable) as e:
            readers._ask(b"", "p")
        assert type(e.value) is kind
