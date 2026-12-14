"""'The PaddleOCR worker died at pdf N' (2026-11-27): in one wave six units of fao-crops-1953 met it 3 to 16 times each, on `pin` of pages
with no stored words, and nobody saw why: the worker's error output went to DEVNULL. The cause, reproduced on a copy of a page: every
batch of a book rendered its pages into the book's one `tmp_paddle/` and removed that folder whole when it ended, so a unit whose batch
ended took away the page another unit of the same book had rendered and was waiting for the GPU to read; that worker then could not
write its result and ended with a FileNotFoundError. The more runs wait for the GPU, the longer a rendered page waits, the likelier.
Here: two batches of one book, one ending in the middle of the other; the worker's own error kept and said when it dies; the real
worker answering an error, not dying, when it cannot write its result."""
import json
import os
import sys
from pathlib import Path

import pytest

from diga import lib, words

# a worker that behaves as paddle_worker.py did before: a page it cannot open is an error answered, a result it cannot write ends it
OLD_WORKER = r'''
import json, os, sys
if os.environ.get("DIGA_WORKER_WAIT") == "1":
    print(json.dumps({"imported": True}), flush=True)
    if not sys.stdin.readline():
        sys.exit(0)
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    job = json.loads(line)
    try:
        res = {"tokens": [[open(job["png"]).read(), 1, 1, 2, 2, 0.9]], "sec": 0.0}
    except Exception as e:
        res = {"error": f"{type(e).__name__}: {e}"}
    with open(job["out"], "w") as f:
        json.dump(res, f)
    print(json.dumps({"done": job["out"]}), flush=True)
'''

DYING_WORKER = r'''
import json, os, sys
if os.environ.get("DIGA_WORKER_WAIT") == "1":
    print(json.dumps({"imported": True}), flush=True)
    if not sys.stdin.readline():
        sys.exit(0)
print("\x1b[32mCreating model: ('PP-OCRv5_server_det', None, None)\x1b[0m", file=sys.stderr, flush=True)
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    print("Traceback (most recent call last):", file=sys.stderr)
    print("RuntimeError: CUDA error: out of memory", file=sys.stderr, flush=True)
    sys.exit(3)
'''


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / "book.pdf")
    monkeypatch.setattr(lib, "cache_dir", lambda slug: tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(words, "_render", lambda blob, p, png, dpi, gray=False: png.write_text(f"page {p}"))
    monkeypatch.setattr(words, "_paddle_python", lambda: sys.executable)
    monkeypatch.setenv("DIGA_PADDLE_DEVICE", "cpu")          # no device to share: the folders are what is tested
    monkeypatch.setenv("DIGA_WORKER_LOGS", str(tmp_path / "deaths"))
    return tmp_path


def test_a_batch_of_another_unit_of_the_same_book_ending_meanwhile_takes_none_of_its_pages(book, monkeypatch):
    script = book / "old_worker.py"
    script.write_text(OLD_WORKER)
    monkeypatch.setattr(words, "WORKER", script)
    got_a, got_b = {}, {}

    def a_result(p, res):
        got_a[p] = res
        if p == 11:          # page 12 is rendered and sent already: the other unit's batch starts and ends now
            words._paddle_batch("book", [21, 22], "words", [], 200, lambda q, r: got_b.__setitem__(q, r))
    words._paddle_batch("book", [11, 12, 13], "words", [], 200, a_result)
    assert sorted(got_a) == [11, 12, 13] and sorted(got_b) == [21, 22]
    assert all("error" not in r for r in [*got_a.values(), *got_b.values()]), (got_a, got_b)
    assert got_a[12]["tokens"][0][0] == "page 12"
    assert not [p for p in (book / "cache" / "tmp_paddle").iterdir()]          # each batch took away its own folder, and only that


def test_a_worker_that_dies_says_why_and_its_error_output_is_kept(book, monkeypatch):
    script = book / "dying_worker.py"
    script.write_text(DYING_WORKER)
    monkeypatch.setattr(words, "WORKER", script)
    with pytest.raises(lib.DigaError) as e:
        words._paddle_batch("book", [7, 8], "words", [], 200, lambda p, r: None)
    msg = str(e.value)
    assert "the PaddleOCR worker died at pdf 7" in msg and "exit 3" in msg and "CUDA error: out of memory" in msg
    assert "\x1b[" not in msg
    logs = list((book / "deaths").iterdir())
    assert len(logs) == 1 and str(logs[0]) in msg
    assert "Creating model" in logs[0].read_text() and "exit 3" in logs[0].read_text()


def test_a_worker_that_will_not_start_says_why(book, monkeypatch):
    script = book / "broken_worker.py"
    script.write_text("import sys\nprint('ModuleNotFoundError: No module named paddle', file=sys.stderr)\nsys.exit(1)\n")
    monkeypatch.setattr(words, "WORKER", script)
    with pytest.raises(lib.DigaError) as e:
        words._paddle_batch("book", [7], "words", [], 200, lambda p, r: None)
    assert "did not start" in str(e.value) and "exit 1" in str(e.value) and "No module named paddle" in str(e.value)


def test_the_paddle_worker_answers_an_error_when_it_cannot_write_its_result_and_goes_on(tmp_path):
    """The real workers/paddle_worker.py (layout mode, a stand-in paddleocr): a job whose folder is gone is answered with its error,
    and the next job is read."""
    import subprocess
    from PIL import Image
    fake = tmp_path / "site" / "paddleocr"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text(
        "class _R:\n    json = {'res': {'boxes': [{'label': 'table', 'score': 0.9, 'coordinate': [1, 1, 5, 5]}]}}\n"
        "class LayoutDetection:\n    def __init__(self, **kw):\n        pass\n    def predict(self, png):\n        return [_R()]\n")
    png = tmp_path / "p.png"
    Image.new("L", (10, 10), 255).save(png)
    env = {**os.environ, "PYTHONPATH": str(tmp_path / "site"), "DIGA_PADDLE_DEVICE": "cpu"}
    jobs = [{"png": str(png), "out": str(tmp_path / "gone" / "p.json")}, {"png": str(png), "out": str(tmp_path / "p.json")}]
    r = subprocess.run([sys.executable, str(words.WORKER), "layout", "PP-DocLayoutV3"], input="".join(json.dumps(j) + "\n" for j in jobs),
                       capture_output=True, text=True, env=env, timeout=60)
    lines = [json.loads(l) for l in r.stdout.splitlines()]
    assert r.returncode == 0, r.stderr
    assert lines[0] == {"ready": True}
    assert "could not be written" in lines[1]["error"] and "FileNotFoundError" in lines[1]["error"]
    assert "error" not in lines[2] and json.loads(Path(jobs[1]["out"]).read_text())["regions"][0]["label"] == "table"
