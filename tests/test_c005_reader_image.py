"""fao-crops-1953 c005: a command reader (PaddleOCR-VL) got the page image under one name per reader and page whatever the region, so
three panels of one page read side by side all read the crop rendered last. Each call now renders its own image, and removes it."""
import threading

from diga import lib, readers

from test_diga import library  # noqa: F401  (the fixture)


def test_side_by_side_regions_each_read_their_own_crop(library, monkeypatch, tmp_path):
    seen, gate = {}, threading.Barrier(3)

    def fake_run(argv, **kw):
        img = argv[-1]
        gate.wait(timeout=10)          # all three rendered before any is read
        seen[img] = open(img, "rb").read()

        class R:
            returncode, stderr = 0, ""
            stdout = '{"tables": [{"rows": [["a", "1"]]}]}'
        return R()

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    cfg = {"command": ["true", "{image}"], "dpi": 50}
    boxes = [[0, 0, 300, 300], [300, 0, 700, 300], [0, 300, 1000, 1000]]
    ts = [threading.Thread(target=readers.command, args=("fakevl", cfg, "book", 1, "table", b)) for b in boxes]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(seen) == 3 and len(set(seen.values())) == 3              # three images, three crops
    assert not list(lib.cache_dir("book").glob("_fakevl_*"))             # each removed when read
