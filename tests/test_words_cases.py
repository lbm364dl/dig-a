"""Cases of words.py that only a comment held, as tests. No OCR engine or model is started: the workers are small scripts, the
engines stand-ins.

- tests/data/words_cases/indisch_p102_paddle.json: indisch-verslag-1940 pdf 102, its stored Paddle record (fit v2, 'regrown' 0: it
  was fitted by version 1 and mended by refit_page) with 12 of its figure tokens. Paddle reads that page from a grey render: the
  same scan in RGB lost about a third of the words (1137 against 1529).
- tests/data/words_cases/crockett_p69_layout.json: crockett-trig-1896 pdf 69, its stored PP-DocLayoutV3 layout, the first three
  regions. Tables were read from PP-DocLayoutV3 boxes padded by 8 permille.
- crockett-trig-1896 pdf 69: RapidOCR's angle classifier turned its bold display upside down; rapidocr 3 runs without it.
"""
import json
import sys
import types
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from diga import lib, words

D = Path(__file__).parent / "data" / "words_cases"


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(lib, "cache_dir", lambda slug: tmp_path / "cache" / slug)
    return tmp_path


def test_paddle_reads_the_words_of_a_page_from_a_grey_render(cache, monkeypatch):
    rec = json.loads((D / "indisch_p102_paddle.json").read_text(encoding="utf-8"))["paddle"]
    seen = {}

    def batch(slug, pages, mode, args, dpi, on_result, say=None, gray=False):
        seen["gray"] = gray
        for p in pages:
            on_result(p, {"tokens": rec["tokens"], "sec": rec["sec"], "skew": rec["skew"]})
    monkeypatch.setattr(words, "_paddle_batch", batch)
    monkeypatch.setattr(words, "fit_record", lambda slug, page, record, g=None: None)
    assert words.run_paddle_words("indisch", [102]) == {102: 12}
    assert seen["gray"] is True
    assert [t[0] for t in words.load_words("indisch", 102)["engines"]["paddle"]["tokens"]] == [t[0] for t in rec["tokens"]]


def test_refit_page_mends_a_record_fitted_by_an_earlier_version_and_fits_one_never_fitted(cache, monkeypatch):
    real = json.loads((D / "indisch_p102_paddle.json").read_text(encoding="utf-8"))
    old = dict(real["paddle"], fit={"dpi": 300, "moved": 1076, "of": 1529, "v": 1})        # as it stood before version 2
    raw = {k: v for k, v in real["paddle"].items() if k != "fit"}                           # stored before fitting existed
    boxes = [list(t) for t in old["tokens"]]
    words._write_compact(words.words_path("indisch", 102), {"dpi": real["dpi"], "engines": {"paddle": old, "rapid": raw}})
    monkeypatch.setattr(words, "page_gray", lambda slug, page, dpi=words.FIT_DPI: np.full((1000, 1000), 230, np.uint8))
    assert words.refit_page("indisch", 102) == 2
    got = words.load_words("indisch", 102)["engines"]
    assert got["paddle"]["fit"] == {"dpi": 300, "moved": 1076, "of": 1529, "v": 2, "regrown": 0}
    assert got["paddle"]["tokens"] == boxes
    assert got["rapid"]["fit"] == {"dpi": 300, "moved": 0, "of": 12, "v": 2}
    assert words.refit_page("indisch", 102) == 0


def test_a_region_box_is_padded_by_8_permille(cache):
    lay = json.loads((D / "crockett_p69_layout.json").read_text(encoding="utf-8"))
    words._write_compact(words.layout_path("crockett", 69), lay)
    assert words.region_box("crockett", 69, 1) == [243.1, 43.7, 752.7, 76.7]
    assert words.region_box("crockett", 69, 3, pad=0.0) == [75.7, 86.4, 924.3, 134.1]
    with pytest.raises(lib.DigaError, match="no region 9.*it has 3"):
        words.region_box("crockett", 69, 9)


def test_rapidocr_3_reads_without_the_angle_classifier(monkeypatch):
    made = []
    fake = types.ModuleType("rapidocr")
    fake.OCRVersion = types.SimpleNamespace(PPOCRV5="v5", PPOCRV6="v6")
    fake.ModelType = types.SimpleNamespace(MOBILE="mobile", SERVER="server", SMALL="small")
    fake.RapidOCR = lambda params: made.append(params) or params
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    for m in ("v5", "v6"):
        words._rapid3(m)
    assert [p["Global.use_cls"] for p in made] == [False, False]
    assert (made[0]["Det.model_type"], made[0]["Rec.model_type"], made[1]["Det.ocr_version"]) == ("mobile", "server", "v6")


def test_rapidocr_models_are_v4_unless_the_book_or_the_environment_says(monkeypatch):
    monkeypatch.delenv("DIGA_RAPID_MODELS", raising=False)
    monkeypatch.setattr(lib, "source", lambda slug: {"rapid_models": "V6"} if slug == "ziyuan" else {})
    assert words.rapid_models() == "v4" and words.rapid_models("crockett") == "v4" and words.rapid_models("ziyuan") == "v6"
    monkeypatch.setenv("DIGA_RAPID_MODELS", "v5")
    assert words.rapid_models("ziyuan") == "v5"
    monkeypatch.setenv("DIGA_RAPID_MODELS", "v7")
    with pytest.raises(lib.DigaError, match="one of v4, v5, v6"):
        words.rapid_models()


def test_one_page_the_onnx_layout_fails_on_loses_none_of_the_others(tmp_path, monkeypatch):
    regs = json.loads((D / "crockett_p69_layout.json").read_text(encoding="utf-8"))["regions"]
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=100, height=200)
    doc.save(tmp_path / "book.pdf")
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / "book.pdf")

    class Layout:
        def __init__(self, model_type, conf_thresh):
            self.n = 0

        def __call__(self, img):
            self.n += 1
            if self.n == 2:
                raise RuntimeError("onnxruntime: bad input")
            H, W = img.shape[:2]
            return types.SimpleNamespace(boxes=[[r["box"][0] * W / 1000, r["box"][1] * H / 1000, r["box"][2] * W / 1000, r["box"][3] * H / 1000]
                                                for r in regs],
                                         class_names=[r["label"] for r in regs], scores=[r["score"] for r in regs])
    monkeypatch.setitem(sys.modules, "rapid_layout", types.SimpleNamespace(RapidLayout=Layout))
    got = {}
    words._onnx_layout("crockett", [1, 2, 3], "PP-DocLayoutV3", 72, got.__setitem__)
    assert sorted(got) == [1, 2, 3]
    assert got[2] == {"error": "RuntimeError: onnxruntime: bad input"}
    assert [r["label"] for r in got[1]["regions"]] == [r["label"] for r in got[3]["regions"]] == ["header", "number", "text"]


RESTART_FAILS = r'''
import json, os, sys
mark = sys.argv[-1] + ".started"
if os.path.exists(mark):
    print("RuntimeError: CUDA error: out of memory", file=sys.stderr, flush=True)
    sys.exit(2)
open(mark, "w").close()
if os.environ.get("DIGA_WORKER_WAIT") == "1":
    print(json.dumps({"imported": True}), flush=True)
    if not sys.stdin.readline():
        sys.exit(0)
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    job = json.loads(line)
    with open(job["out"], "w") as f:
        json.dump({"tokens": [["page", 1, 1, 2, 2, 0.9]], "sec": 0.0}, f)
    print(json.dumps({"done": job["out"]}), flush=True)
'''


class OwedEachTime:
    waited_s, takes = 0.0, 0

    def take(self):
        return self

    def give(self):
        pass

    def wanted(self):
        return True

    def waited(self):
        return False


def test_a_page_read_before_the_worker_will_not_start_again_is_kept(tmp_path, monkeypatch):
    script = tmp_path / "worker.py"
    script.write_text(RESTART_FAILS)
    monkeypatch.setattr(words, "WORKER", script)
    monkeypatch.setattr(lib, "blob", lambda slug: tmp_path / "book.pdf")
    monkeypatch.setattr(lib, "cache_dir", lambda slug: tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    monkeypatch.setattr(words, "_render", lambda blob, p, png, dpi, gray=False: png.write_text(f"page {p}"))
    monkeypatch.setattr(words, "_paddle_python", lambda: sys.executable)
    monkeypatch.setattr(words, "_device_lock", lambda say=None, note=None: OwedEachTime())
    monkeypatch.setenv("DIGA_WORKER_LOGS", str(tmp_path / "deaths"))
    got = {}
    with pytest.raises(lib.DigaError, match="did not start.*out of memory"):
        words._paddle_batch("book", [7, 8], "words", [str(tmp_path / "w")], 200, got.__setitem__)
    assert list(got) == [7] and got[7]["tokens"][0][0] == "page"


def test_a_reader_of_close_ups_for_a_book_this_library_does_not_hold_reads_with_the_default_models(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.delenv("DIGA_RAPID_MODELS", raising=False)
    monkeypatch.setattr(words, "_RAPID_MODELS", None)
    r = words.CropReader("no-such-book", 1)
    assert r.failed == {} and words._RAPID_MODELS is None


def test_a_slot_whose_top_is_on_the_page_and_bottom_above_it_reads_no_crop_of_most_of_the_page(monkeypatch):
    r = words.CropReader.__new__(words.CropReader)
    r.slug, r.page, r.dpi, r.say = "book", 1, 300, None
    r.g, r.worker, r.failed, r.sec, r.crops, r.engine_sec = np.full((400, 300), 255, np.uint8), None, {}, 0.0, 0, {}
    seen = []
    monkeypatch.setattr(r, "_paddle", lambda imgs: seen.extend(im.shape for im in imgs) or [[] for _ in imgs])
    monkeypatch.setattr(r, "_path", lambda: None)
    monkeypatch.setattr(words, "_rapid_tokens", lambda im: ([], None))
    out = r.read([[100, 0, 200, -40]], white=0.6)
    assert len(out) == 1 and seen == []


def test_a_figure_whose_digits_the_scan_breaks_is_fitted_to_the_height_of_its_whole_digits():
    """Rebuilt from tabgencom-fr-1928 pdf 62 '22.889': both its stored records say `regrown` (14 and 9 figures mended), but the page
    as rendered now no longer breaks that figure, so the break is drawn: each 2 a top and a bottom stroke, the 8s and the 9 whole."""
    g = np.full((1000, 1000), 230, np.uint8)
    for x in (300, 322):
        g[500:511, x:x + 18] = 20
        g[512:521, x:x + 18] = 20
    g[518:521, 344:348] = 20
    for x in (352, 374, 396):
        g[500:520, x:x + 18] = 20
    toks = [["22.889", 300.0, 490.0, 414.0, 531.0, 0.9]]
    assert words.fit_boxes(g, toks) == 1
    assert toks[0][2] == 500.0 and toks[0][4] >= 520.0


def test_a_lone_1_is_fitted_though_its_ink_is_a_fifth_of_its_box():
    g = np.full((1000, 1000), 230, np.uint8)
    g[500:521, 308:312] = 20
    toks = [["1", 302.0, 490.0, 318.0, 531.0, 0.9]]
    assert words.fit_boxes(g, toks) == 1
    assert toks[0][1:5] == [308.0, 500.0, 312.0, 521.0]


def test_a_figure_run_into_a_short_rule_still_counts_by_its_width():
    g = np.full((1000, 1000), 230, np.uint8)
    for x in (300, 322, 344):
        g[500:521, x:x + 18] = 20
    g[495:536, 362:365] = 20
    toks = [["123", 300.0, 490.0, 365.0, 531.0, 0.9]]
    words.fit_boxes(g, toks)
    assert toks[0][1] == 300.0 and toks[0][3] >= 362.0 and (toks[0][2], toks[0][4]) == (500.0, 521.0)
