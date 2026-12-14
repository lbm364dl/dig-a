"""words.CropReader.read on boxes that lie partly or wholly off the page (Indisch c151/c160)."""
import numpy as np

from diga import words


def test_a_slot_above_the_page_reads_nothing_and_does_not_crash(monkeypatch):
    # a right panel's rows interpolated above the page: the slot's bottom was negative, numpy took it from the end of the image
    # (a crop of most of the page) and the white margin came out negative: cv2.copyMakeBorder failed and the whole pin stopped
    r = words.CropReader.__new__(words.CropReader)
    r.slug, r.page, r.dpi, r.say = "book", 1, 300, None
    r.g, r.proc, r.lock, r.failed, r.sec, r.crops, r.engine_sec = np.full((400, 300), 255, np.uint8), None, None, {}, 0.0, 0, {}
    seen = []
    monkeypatch.setattr(r, "_paddle", lambda imgs: seen.extend(im.shape for im in imgs) or [[] for _ in imgs])
    monkeypatch.setattr(words, "_rapid_tokens", lambda im: ([], None))
    out = r.read([[100, -80, 200, -40], [100, 990, 200, 1100], [100, 100, 200, 150]], white=0.6)
    assert len(out) == 3 and all(o.get("paddle") == [] for o in out)
    assert seen and all(h < 100 for h, w in seen)            # no crop of most of the page: only the slot on the page, with its margin
