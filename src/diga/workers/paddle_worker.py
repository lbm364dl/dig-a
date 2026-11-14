"""Runs in the PaddleOCR virtualenv (not diga's): reads jobs from stdin, one JSON per line, writes one JSON line per job.

  job    {"png": path, "out": path}
  modes  words   PP-OCRv5 word boxes, the page cut into tiles (a whole tall page silently loses its top quarter)
         layout  PP-DocLayout region boxes
Boxes leave as permille of the page. Self-contained on purpose: it must not import diga."""
import json
import os
import sys
import time

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
# "gpu" (the default) or "cpu": dig-a sets it to cpu when the machine has no GPU (FOLIO_PADDLE_DEVICE); on the CPU the mobile
# models can be asked for instead of the server ones (FOLIO_PADDLE_MODELS=mobile), a third of the time
DEVICE = os.environ.get("FOLIO_PADDLE_DEVICE", "gpu")
SIZE = os.environ.get("FOLIO_PADDLE_MODELS", "server")
# the close-ups of `pin` on the CPU: mobile by default (Crockett pdf 200, 57 cells looked at: the same cells traced as with server, 102 s
# against 195 s); FOLIO_PADDLE_CROP_MODELS says otherwise
CROP_SIZE = os.environ.get("FOLIO_PADDLE_CROP_MODELS") or ("mobile" if DEVICE == "cpu" else SIZE)


def _ocr(size=SIZE):
    from paddleocr import PaddleOCR
    return PaddleOCR(text_detection_model_name=f"PP-OCRv5_{size}_det", text_recognition_model_name=f"PP-OCRv5_{size}_rec",
                     use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False, device=DEVICE,
                     **({"enable_mkldnn": False} if DEVICE == "cpu" and os.environ.get("FOLIO_PADDLE_MKLDNN") == "0" else {}))


def words_engine(tile_h, overlap):
    import numpy as np
    from PIL import Image
    ocr = _ocr()

    def run(png):
        im = Image.open(png).convert("RGB")
        W, H = im.size
        starts = [0]
        while starts[-1] + tile_h < H:
            starts.append(starts[-1] + tile_h - overlap)
        toks, slopes = [], []
        for si, y0 in enumerate(starts):
            y1 = min(H, y0 + tile_h)
            r = ocr.predict(np.array(im.crop((0, y0, W, y1))), return_word_box=True)[0]
            lo = y0 + (overlap // 2 if si > 0 else 0)
            hi = y1 - (overlap // 2 if si < len(starts) - 1 else 0)
            texts, polys, scores = r["rec_texts"], r["rec_polys"], r["rec_scores"]
            tw = r.get("text_word") or [None] * len(texts)
            twr = r.get("text_word_region") or [None] * len(texts)
            for i, txt in enumerate(texts):
                p = np.array(polys[i], dtype=float)
                if not (lo <= y0 + p[:, 1].mean() < hi):
                    continue
                conf = float(scores[i])
                if p[:, 0].max() - p[:, 0].min() > 0.12 * W and len(p) >= 2 and p[1][0] != p[0][0]:
                    slopes.append(((p[1][1] - p[0][1]) / H) / ((p[1][0] - p[0][0]) / W))   # a long line shows the page's tilt
                ws = tw[i] if i < len(tw) else None
                wr = twr[i] if i < len(twr) else None
                if not (ws and wr and len(ws) == len(wr)):
                    xs, ys = p[:, 0], p[:, 1] + y0
                    toks.append([txt, xs.min() / W * 1000, ys.min() / H * 1000, xs.max() / W * 1000, ys.max() / H * 1000, conf])
                    continue
                pos, cur, curt = 0, [], ""

                def flush():
                    nonlocal cur, curt
                    if curt:
                        xs_ = [q[0] for b in cur for q in b]
                        ys_ = [q[1] + y0 for b in cur for q in b]
                        toks.append([curt, min(xs_) / W * 1000, min(ys_) / H * 1000, max(xs_) / W * 1000, max(ys_) / H * 1000, conf])
                    cur, curt = [], ""
                for w, b in zip(ws, wr):
                    w = str(w)
                    if not w.strip():
                        flush()
                        pos += len(w)
                        continue
                    j = txt.find(w, pos)
                    if j < 0:
                        j = pos
                    if " " in txt[pos:j]:
                        flush()
                    cur.append(b)
                    curt += w
                    pos = j + len(w)
                flush()
        slopes.sort()
        return {"tokens": toks, "skew": slopes[len(slopes) // 2] if slopes else 0.0, "tiles": len(starts), "device": DEVICE, "size": SIZE}
    return run


def crops_engine():
    """The second look: PP-OCRv5 on small crops cut from a high-dpi page (a cell's slot, an unclaimed line), sent in the job as base64
    PNG; word boxes leave in the crop's pixels."""
    import base64
    import io
    import numpy as np
    from PIL import Image
    ocr = _ocr(CROP_SIZE)

    def one(b64):
        im = np.array(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
        r = ocr.predict(im, return_word_box=True)[0]
        texts, polys, scores = r["rec_texts"], r["rec_polys"], r["rec_scores"]
        tw = r.get("text_word") or [None] * len(texts)
        twr = r.get("text_word_region") or [None] * len(texts)
        toks = []
        for i, txt in enumerate(texts):
            p = np.array(polys[i], dtype=float)
            conf = float(scores[i])
            ws = tw[i] if i < len(tw) else None
            wr = twr[i] if i < len(twr) else None
            if not (ws and wr and len(ws) == len(wr)):
                toks.append([txt, p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max(), conf])
                continue
            pos, cur, curt = 0, [], ""

            def flush():
                nonlocal cur, curt
                if curt:
                    xs_ = [q[0] for bb in cur for q in bb]
                    ys_ = [q[1] for bb in cur for q in bb]
                    toks.append([curt, min(xs_), min(ys_), max(xs_), max(ys_), conf])
                cur, curt = [], ""
            for w, b in zip(ws, wr):
                w = str(w)
                if not w.strip():
                    flush()
                    pos += len(w)
                    continue
                j = txt.find(w, pos)
                if j < 0:
                    j = pos
                if " " in txt[pos:j]:
                    flush()
                cur.append(b)
                curt += w
                pos = j + len(w)
            flush()
        return [[t[0], round(float(t[1]), 1), round(float(t[2]), 1), round(float(t[3]), 1), round(float(t[4]), 1), round(t[5], 3)] for t in toks]

    def run(crops):
        return {"crops": [one(c) for c in crops]}
    return run


def layout_engine(model):
    import paddleocr
    from PIL import Image
    m = paddleocr.LayoutDetection(model_name=model, device="gpu:0" if DEVICE == "gpu" else DEVICE)

    def run(png):
        W, H = Image.open(png).size
        r = list(m.predict(png))[0].json
        r = r.get("res", r)
        regs = []
        for b in r["boxes"]:
            x0, y0, x1, y1 = b["coordinate"]
            regs.append({"label": b["label"], "score": round(float(b["score"]), 3),
                         "box": [round(1000 * x0 / W, 1), round(1000 * y0 / H, 1), round(1000 * x1 / W, 1), round(1000 * y1 / H, 1)]})
        return {"regions": regs}
    return run


def main():
    mode = sys.argv[1]
    run = (words_engine(int(sys.argv[2]), int(sys.argv[3])) if mode == "words" else crops_engine() if mode == "crops"
           else layout_engine(sys.argv[2]))
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        if not line.strip():
            continue
        job = json.loads(line)
        t = time.time()
        if mode == "crops":           # in memory both ways: the crops come in the job, the words go back on the reply line
            try:
                res = run(job["crops"])
            except Exception as e:
                res = {"error": f"{type(e).__name__}: {e}"}
            res["sec"] = round(time.time() - t, 2)
            print(json.dumps(res), flush=True)
            continue
        try:
            res = run(job["png"])
            res["sec"] = round(time.time() - t, 2)
        except Exception as e:     # one page failing must not lose the batch
            res = {"error": f"{type(e).__name__}: {e}"}
        with open(job["out"], "w") as f:
            json.dump(res, f)
        print(json.dumps({"done": job["out"], **({"error": res["error"]} if "error" in res else {})}), flush=True)


if __name__ == "__main__":
    main()
