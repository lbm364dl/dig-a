"""The close-ups `dig-a pin` reads are kept by their pixels: a pin of the same page again reads no crop twice (Indisch pdf 360/t265:
75 s a call, all of it RapidOCR and Paddle on the same 250 crops; 4 s with them kept), and what it gives is the same."""
import numpy as np

from diga import words


def _reader(tmp_path, monkeypatch, calls):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setattr(words.lib, "cache_dir", lambda slug: tmp_path / "cache" / slug)
    g = np.full((1000, 800), 255, dtype=np.uint8)
    g[100:140, 100:300] = 0
    g[500:540, 400:700] = 0
    monkeypatch.setattr(words, "page_gray", lambda slug, page, dpi: g)
    monkeypatch.setattr(words, "rapid_models", lambda slug=None: "v4")

    def rapid(im):
        calls.append("rapid")
        return [["12", 10.0, 20.0, 900.0, 980.0, 0.97]], []

    def paddle(self, imgs):
        calls.append(("paddle", len(imgs)))
        return [[["12", 1.0, 2.0, 30.0, 20.0, 0.99]] for _ in imgs]
    monkeypatch.setattr(words, "_rapid_tokens", rapid)
    monkeypatch.setattr(words.CropReader, "_paddle", paddle)
    return words.CropReader("book", 3, dpi=100)


def test_a_crop_read_before_is_not_read_again(tmp_path, monkeypatch):
    calls = []
    boxes = [[100, 90, 400, 150], [480, 490, 900, 560]]
    first = _reader(tmp_path, monkeypatch, calls).read(boxes, white=0.2)
    assert calls == [("paddle", 2), "rapid", "rapid"]
    calls.clear()
    again = _reader(tmp_path, monkeypatch, calls).read(boxes, white=0.2)        # another process, later: from the file
    assert calls == []
    assert again == first
    calls.clear()
    third = _reader(tmp_path, monkeypatch, calls).read(boxes + [[100, 90, 450, 150]], white=0.2)   # one new crop: only it is read
    assert calls == [("paddle", 1), "rapid"]
    assert third[:2] == first


def test_the_cache_can_be_turned_off(tmp_path, monkeypatch):
    calls = []
    _reader(tmp_path, monkeypatch, calls).read([[100, 90, 400, 150]])
    monkeypatch.setenv("DIGA_CROP_CACHE", "0")
    calls.clear()
    _reader(tmp_path, monkeypatch, calls).read([[100, 90, 400, 150]])
    assert calls == [("paddle", 1), "rapid"]


def test_read_images_kept_too(tmp_path, monkeypatch):
    calls = []
    im = np.full((40, 60), 255, dtype=np.uint8)
    a = _reader(tmp_path, monkeypatch, calls).read_images([im])
    calls.clear()
    b = _reader(tmp_path, monkeypatch, calls).read_images([im])
    assert calls == [] and a == b == [{"paddle": "12", "rapid": "12"}]
