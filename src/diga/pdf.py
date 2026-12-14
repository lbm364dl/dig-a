"""Looking at the source file: page images, crops, and the text layer.

Pages are numbered from 1, as a PDF viewer shows them. Boxes are in permille
of the page (x0, y0, x1, y1), so they hold at any resolution.
"""
from __future__ import annotations

import re
from pathlib import Path

class _LazyPyMuPDF:
    _mod = None

    def __getattr__(self, name):
        if self._mod is None:
            import pymupdf as _m
            self._mod = _m
        return getattr(self._mod, name)


pymupdf = _LazyPyMuPDF()

from . import lib, words as _words


def _page(doc, page: int):
    if not 1 <= page <= doc.page_count:
        raise lib.DigaError(f"pdf page {page} is outside 1..{doc.page_count}")
    return doc[page - 1]


def _clip(pg, box):
    if not box:
        return None
    r = pg.rect
    x0, y0, x1, y1 = box
    return pymupdf.Rect(r.x0 + r.width * x0 / 1000, r.y0 + r.height * y0 / 1000,
                        r.x0 + r.width * x1 / 1000, r.y0 + r.height * y1 / 1000)


def describe(path: Path) -> dict:
    with pymupdf.open(path) as doc:
        n = doc.page_count
        sample = sorted({1, max(1, n // 4), max(1, n // 2), max(1, 3 * n // 4), n})
        with_text = sum(1 for p in sample if len(doc[p - 1].get_text("words")) > 20)
        return {"pdf_pages": n, "text_layer": with_text >= max(1, len(sample) // 2),
                "bookmarks": [{"level": l, "title": t, "pdf_page": p} for l, t, p in doc.get_toc()]}


def render(path: Path, page: int, out: Path, dpi: int = 120, box=None, doc=None) -> Path:
    if doc is not None:
        pg = _page(doc, page)
        pix = pg.get_pixmap(dpi=dpi, clip=_clip(pg, box))
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)
        return out
    with pymupdf.open(path) as d:
        pg = _page(d, page)
        pix = pg.get_pixmap(dpi=dpi, clip=_clip(pg, box))
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)
    return out


def size_at(path: Path, page: int, dpi: int, box=None) -> tuple[int, int]:
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        r = _clip(pg, box) or pg.rect
    return round(r.width * dpi / 72), round(r.height * dpi / 72)


def jpeg_under(path: Path, page: int, box=None, max_bytes: int = 700_000, rotate: float = 0) -> tuple[bytes, int]:
    """The sharpest JPEG of a page or region that fits a request-size limit; `rotate` (degrees, as dig-a view
    --rotate) straightens a skewed scan before a reader sees it."""
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        for dpi in (300, 250, 200, 170, 150, 120, 100, 80):
            pix = pg.get_pixmap(dpi=dpi, clip=_clip(pg, box), colorspace=pymupdf.csGRAY)
            if rotate:
                import io
                from PIL import Image
                img = Image.frombytes("L", (pix.width, pix.height), pix.samples).rotate(rotate, expand=True, fillcolor=255,
                                                                                        resample=Image.BICUBIC)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=80)
                data = buf.getvalue()
            else:
                data = pix.tobytes("jpeg", jpg_quality=80)
            if len(data) <= max_bytes:
                return data, dpi
    raise lib.DigaError("page does not fit the image size limit even at 80 dpi")


def jpeg_stacked(path: Path, page: int, head, box, max_bytes: int = 700_000) -> tuple[bytes, int]:
    """A region with the table's head stacked above it and a thin white gap between (R116: a band read with the column headings,
    as Uihlein et al. 2026 read theirs): the sharpest JPEG that fits."""
    import io
    from PIL import Image
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        for dpi in (300, 250, 200, 170, 150, 120, 100, 80):
            parts = []
            for b in (head, box):
                pix = pg.get_pixmap(dpi=dpi, clip=_clip(pg, b), colorspace=pymupdf.csGRAY)
                parts.append(Image.frombytes("L", (pix.width, pix.height), pix.samples))
            gap = max(6, dpi // 25)
            img = Image.new("L", (max(x.width for x in parts), sum(x.height for x in parts) + gap), 255)
            img.paste(parts[0], (0, 0))
            img.paste(parts[1], (0, parts[0].height + gap))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=80)
            if len(buf.getvalue()) <= max_bytes:
                return buf.getvalue(), dpi
    raise lib.DigaError("region and head do not fit the image size limit even at 80 dpi")


def lines(path: Path, page: int, box=None) -> list[dict]:
    """Text-layer lines, top to bottom, each with its box."""
    with pymupdf.open(path) as doc:
        return _lines(_page(doc, page), box)


def _lines(pg, box=None) -> list[dict]:
    r = pg.rect
    groups: dict[tuple, list] = {}
    for x0, y0, x1, y1, w, b, l, _ in pg.get_text("words", clip=_clip(pg, box)):
        groups.setdefault((b, l), []).append((x0, y0, x1, y1, w))
    out = []
    for ws in groups.values():
        ws.sort()
        bx = [min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws)]
        out.append({"text": " ".join(w[4] for w in ws),
                    "box": [round((bx[0] - r.x0) / r.width * 1000, 1), round((bx[1] - r.y0) / r.height * 1000, 1),
                            round((bx[2] - r.x0) / r.width * 1000, 1), round((bx[3] - r.y0) / r.height * 1000, 1)]})
    out.sort(key=lambda d: (round(d["box"][1] / 4), d["box"][0]))
    return out


def survey(slug: str) -> dict[str, list[str]]:
    """The whole text layer, page by page: free, rough, good for finding one's
    way. Built once and cached; never the record of what a page says."""
    cache = lib.cache_dir(slug) / "textlayer.json"
    got = lib.read_json(cache)
    if got is None:
        with pymupdf.open(lib.blob(slug)) as doc:
            got = {str(i + 1): [l["text"] for l in _lines(pg)] for i, pg in enumerate(doc)}
        lib.write_json(cache, got)
    return got


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


# ---- the rough layer: words and where they are ------------------------------
# For a PDF with a text layer it is that layer. For a bare scan it is local OCR,
# run on the pages someone asks about and cached. Either way it is for finding
# one's way and for placing things on the page; it is never the record.

_ENGINE = None


def _ocr_one(args):
    path, page, out = args
    global _ENGINE
    if _ENGINE is None:
        import logging
        logging.disable(logging.WARNING)
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)   # several pages at once, a few threads each
    import numpy as np
    with pymupdf.open(path) as doc:
        pix = doc[page - 1].get_pixmap(dpi=130, colorspace=pymupdf.csGRAY)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    res, _ = _ENGINE(img)
    words, slopes = [], []
    for box, text, conf in res or []:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        words.append({"text": text, "conf": round(float(conf), 2),
                      "box": [round(min(xs) / pix.width * 1000, 1), round(min(ys) / pix.height * 1000, 1),
                              round(max(xs) / pix.width * 1000, 1), round(max(ys) / pix.height * 1000, 1)]})
        if box[1][0] - box[0][0] > 0.12 * pix.width:   # a long piece of a line shows how the page is tilted
            slopes.append(((box[1][1] - box[0][1]) / pix.height) / ((box[1][0] - box[0][0]) / pix.width))
    slopes.sort()
    lib.write_json(Path(out), {"skew": round(slopes[len(slopes) // 2], 4) if slopes else 0.0, "words": words})
    return page, len(words)


def ocr_have(slug: str) -> set[int]:
    have = {int(f.stem[1:]) for f in (lib.cache_dir(slug) / "ocr").glob("p*.json")}
    if lib.source(slug).get("word_ocr"):        # a book that chose word OCR (source.json word_ocr): its stored words are the rough layer
        have |= {int(f.stem[1:]) for f in (lib.cache_dir(slug) / "words").glob("p*.json")}
    return have


def _use_words(slug: str) -> bool:
    return bool(lib.source(slug).get("word_ocr"))


def _stored_words(slug: str, page: int):
    """The page's words from `dig-a ocr` (engines the book chose), as rough-layer words with the scan's tilt taken out of `y`."""
    toks = _words.tokens(slug, page, _words.book_engines(slug))
    if toks is None:
        return None
    sk = _words.skew(slug, page)
    out = [{"text": t["text"], "box": list(t["box"]), "conf": t.get("conf")} for t in toks if t["text"]]
    for w in out:
        w["y"] = (w["box"][1] + w["box"][3]) / 2 - sk * (w["box"][0] + w["box"][2]) / 2
    out.sort(key=lambda w: (w["y"], w["box"][0]))
    line, last = 0, None
    for w in out:
        if last is not None and w["y"] - last > 4:
            line += 1
        if last is None or w["y"] - last > 4:
            last = w["y"]
        w["line"] = line
    return out


def ocr_run(slug: str, pages: list[int], workers: int = 8, progress=None) -> int:
    """OCR the pages not done yet, several at once. Returns how many were done."""
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        raise lib.DigaError("local OCR is not installed: pip install rapidocr-onnxruntime")
    import os
    from concurrent.futures import ProcessPoolExecutor
    out = lib.cache_dir(slug) / "ocr"
    out.mkdir(exist_ok=True)
    todo = [p for p in pages if p not in ocr_have(slug)]
    if not todo:
        return 0
    os.environ.setdefault("OMP_NUM_THREADS", "3")
    path = str(lib.blob(slug))
    with ProcessPoolExecutor(min(workers, len(todo))) as pool:
        for i, (page, n) in enumerate(pool.map(_ocr_one, [(path, p, str(out / f"p{p:04d}.json")) for p in todo])):
            if progress and (i + 1) % 25 == 0:
                progress(i + 1, len(todo))
    return len(todo)


def page_words(slug: str, page: int) -> list[dict] | None:
    """The rough layer of one page as [{text, box (permille), y, line}], or None
    if there is none yet. `y` is the height of the piece on the page once the
    scan's tilt is taken out, so pieces of one printed line share a `y`."""
    if _use_words(slug):
        got = _stored_words(slug, page)
        if got is not None:
            return got
    if lib.source(slug)["text_layer"] and lib.source(slug).get("rough_layer") != "ocr":     # a book whose own text layer is junk can say to use local OCR
        with pymupdf.open(lib.blob(slug)) as doc:
            pg = _page(doc, page)
            r = pg.rect
            out = [{"text": w, "line": (b, l),
                    "box": [(x0 - r.x0) / r.width * 1000, (y0 - r.y0) / r.height * 1000, (x1 - r.x0) / r.width * 1000, (y1 - r.y0) / r.height * 1000]}
                   for x0, y0, x1, y1, w, b, l, _ in pg.get_text("words")]
        for w in out:
            w["y"] = (w["box"][1] + w["box"][3]) / 2
        return out
    got = lib.read_json(lib.cache_dir(slug) / "ocr" / f"p{page:04d}.json")
    if got is None:
        return None
    skew, words = got["skew"], got["words"]
    for w in words:
        w["y"] = (w["box"][1] + w["box"][3]) / 2 - skew * (w["box"][0] + w["box"][2]) / 2
    words.sort(key=lambda w: (w["y"], w["box"][0]))
    line, last = 0, None
    for w in words:   # pieces at about the same height are one printed line
        if last is not None and w["y"] - last > 4:
            line += 1
        if last is None or w["y"] - last > 4:
            last = w["y"]
        w["line"] = line
    return words


def tilt(slug: str, page: int) -> float:
    if _use_words(slug) and _words.load_words(slug, page):
        return _words.skew(slug, page)
    got = lib.read_json(lib.cache_dir(slug) / "ocr" / f"p{page:04d}.json")
    return got["skew"] if got else 0.0


def rough_tilt(slug: str, page: int) -> float:
    """The tilt to put back when drawing a place the rough layer gave: none for a text layer, the scan's for OCR and stored words."""
    src = lib.source(slug)
    if _use_words(slug) and _words.load_words(slug, page):
        return _words.skew(slug, page)
    return 0.0 if src["text_layer"] and src.get("rough_layer") != "ocr" else tilt(slug, page)


def page_lines(slug: str, page: int, box=None) -> list[str] | None:
    words = page_words(slug, page)
    if words is None:
        return None
    if box:      # only the words whose centre falls inside the region
        x0, y0, x1, y1 = box
        words = [w for w in words if x0 <= (w["box"][0] + w["box"][2]) / 2 <= x1 and y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1]
    lines: dict = {}
    for w in words:
        lines.setdefault(w["line"], []).append(w)
    return [" ".join(w["text"] for w in sorted(ws, key=lambda w: w["box"][0]))
            for _, ws in sorted(lines.items(), key=lambda kv: min(w["y"] for w in kv[1]))]


def _label_y(words: list[dict], label: str | None) -> float | None:
    key = re.sub(r"\W", "", (label or "").split()[0] if (label or "").split() else "").lower()
    if len(key) < 3:
        return None
    hits = [w for w in words if re.sub(r"\W", "", w["text"]).lower().startswith(key[:12])]
    return hits[0]["y"] if len(hits) == 1 else None


def _label_last_y(words: list[dict], label: str | None) -> float | None:
    """Where a label that wraps over several printed lines ends: its last word, found once on the page."""
    parts = (label or "").split()
    if len(parts) < 3:
        return None
    key = re.sub(r"\W", "", parts[-1]).lower()
    if len(key) < 4:
        return None
    hits = [w for w in words if re.sub(r"\W", "", w["text"]).lower().startswith(key[:12])]
    return hits[0]["y"] if len(hits) == 1 else None


def _value_places(words: list[dict], value: str) -> list[dict]:
    """Every place the digits of a value appear, alone or split over up to three neighbouring pieces."""
    target = _digits(value)
    out = []
    if not target:
        return out
    by_line: dict = {}
    for w in words:
        by_line.setdefault(w["line"], []).append(w)
    # each piece's digits once (slips.measure asks hundreds of values of one page: 2.6 million digit strippings a unit)
    dig = _digits_of
    for ws in by_line.values():
        ws.sort(key=lambda w: w["box"][0])
        dg = [dig(w["text"]) for w in ws]
        for i in range(len(ws)):
            if not dg[i] or not target.startswith(dg[i]):
                continue
            for j in range(i, min(i + 3, len(ws))):
                if not dg[j]:
                    break
                got = "".join(dg[i:j + 1])
                if got == target:
                    run = ws[i:j + 1]
                    out.append({"box": [run[0]["box"][0], min(w["box"][1] for w in run), run[-1]["box"][2], max(w["box"][3] for w in run)],
                                "y": sum(w["y"] for w in run) / len(run)})
                if len(got) >= len(target):
                    break
    return out


_DIGITS_OF: dict = {}


def _digits_of(s: str) -> str:
    d = _DIGITS_OF.get(s)
    if d is None:
        if len(_DIGITS_OF) > 200_000:
            _DIGITS_OF.clear()
        d = _DIGITS_OF[s] = _digits(s)
    return d


LOCATE_PAD = 6        # locate's padding round a word it found
LOCATE_WORD = ("rough layer: this value on the row's line", "rough layer: the only place this value appears on the page")


def locate(slug: str, page: int, value: str, label: str | None = None) -> dict | None:
    """Where on the page a value is printed, as far as the rough layer can tell.

    Tries the value itself (digits may be split by thousands gaps) near the
    row's label; failing that, the band of the row's label. The answer is a
    place to look, with how it was found: it is not proof of what is there.
    """
    words = page_words(slug, page)
    if not words:
        return None

    def pad(b, by=LOCATE_PAD):
        return [max(0, round(b[0] - by, 1)), max(0, round(b[1] - by, 1)), min(1000, round(b[2] + by, 1)), min(1000, round(b[3] + by, 1))]

    label_y = _label_y(words, label)
    cands = _value_places(words, value)
    if cands and label_y is not None:
        best = min(cands, key=lambda c: abs(c["y"] - label_y))
        if abs(best["y"] - label_y) < 6:
            return {"box": pad(best["box"]), "how": LOCATE_WORD[0]}
    if len(cands) == 1:
        return {"box": pad(cands[0]["box"]), "how": LOCATE_WORD[1]}
    if label_y is not None:
        t = rough_tilt(slug, page)
        lo, hi = sorted((label_y, label_y + t * 1000))    # the line's band, widened by the scan's tilt
        return {"box": pad([0, lo - 8, 1000, hi + 8], 4), "how": "rough layer: the band of the row's label"}
    return None


def _fold(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(ch for ch in t.lower() if ch.isalnum())


def place_rows(slug: str, page: int, rows: list[tuple[str, str, dict]], box=None, skip_cols: set | None = None) -> dict[str, dict]:
    """Where each row of a table is printed, as {row id: {"y": permille, "how": ...}} (rows nothing could be said of are left out).

    Every row offers candidate places: the words of its label (accents and case folded, so 'Pierres ouvrées' finds 'Pierres ouvrees')
    and every figure of 4+ digits it holds. Rows are in printed order, so the true places form a chain that only goes down the
    page: the heaviest such chain (a label counts 3, a figure 2) is kept and a candidate that breaks it (the same word in the other
    half of a two-halves page, a figure that repeats elsewhere) is dropped. Rows with no place are put between their neighbours by
    their position in the table, and past the ends at the table's own line pitch. `box` limits the words to the region the element
    was read from. A place to look, never proof (French c035: row crops came out above their neighbours)."""
    words = page_words(slug, page)
    if not words or not rows:
        return {}
    if box:
        x0, y0, x1, y1 = box
        words = [w for w in words if x0 - 5 <= (w["box"][0] + w["box"][2]) / 2 <= x1 + 5 and y0 - 5 <= (w["box"][1] + w["box"][3]) / 2 <= y1 + 5]
    folded = [(_fold(w["text"]), w) for w in words]
    cands = []          # (row index, y, weight, how)
    for i, (rid, label, cells) in enumerate(rows):
        seen_y = set()
        toks = [t for t in (_fold(x) for x in (label or "").split()) if len(t) >= 4][:3]
        for t in toks:
            key = t[:9]
            for f, w in folded:
                if f.startswith(key) or (len(f) >= 5 and len(key) >= 5 and f[:len(key)] != key and sum(a == b for a, b in zip(f, key)) >= len(key) - 1 and abs(len(f) - len(t)) <= 2 and f[:3] == key[:3]):
                    if round(w["y"]) not in seen_y:
                        seen_y.add(round(w["y"]))
                        cands.append((i, w["y"], 3.0, "label"))
        for col, v in cells.items():
            if (skip_cols and col in skip_cols) or len(_digits(v or "")) < 4:
                continue
            for pl in _value_places(words, v):
                cands.append((i, pl["y"], 2.0, "figure"))
    if not cands:
        return {}
    cands.sort(key=lambda c: (c[0], c[1]))
    hits = {}
    for i, y, wt, how in cands:
        hits[i] = hits.get(i, 0) + (how == "label")
    # a label word that matches many places is weak evidence (the same word 'Europa' in two rows): its weight is shared
    cands = [(i, y, wt / max(1, hits[i] ** 0.5) if how == "label" else wt, how) for i, y, wt, how in cands]

    def heaviest(pitch0=None):
        best, prev = [], []
        for k, (i, y, wt, how) in enumerate(cands):
            b, pj = wt, -1
            for j in range(k):
                if cands[j][0] < i and cands[j][1] < y - 1.0:
                    gain = best[j] + wt
                    if pitch0:         # lines are about one pitch apart: a jump of several pitches over one row is unlikely
                        gain -= 0.6 * min(2.0, abs((y - cands[j][1]) / (i - cands[j][0]) - pitch0) / pitch0)
                    if gain > b:
                        b, pj = gain, j
            best.append(b)
            prev.append(pj)
        k = max(range(len(cands)), key=lambda k: best[k])
        chain = []
        while k >= 0:
            chain.append(cands[k])
            k = prev[k]
        chain.reverse()
        return chain
    chain = heaviest()
    if len(chain) >= 4:
        steps = sorted((b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(chain, chain[1:]) if b[0] > a[0])
        chain = heaviest(steps[len(steps) // 2])        # second pass: with the pitch the first chain shows
    anchors = {}
    for i, y, wt, how in chain:
        anchors[i] = (y, how)
    idx = sorted(anchors)
    out: dict[str, dict] = {}
    pitches = [(anchors[b][0] - anchors[a][0]) / (b - a) for a, b in zip(idx, idx[1:])]
    pitch = sorted(pitches)[len(pitches) // 2] if pitches else 10.0
    for i, (rid, label, cells) in enumerate(rows):
        if i in anchors:
            out[rid] = {"y": anchors[i][0], "how": f"its {anchors[i][1]} found in the rough layer, in line with the rows around it"}
            continue
        lo = max((a for a in idx if a < i), default=None)
        hi = min((b for b in idx if b > i), default=None)
        if lo is not None and hi is not None:
            y = anchors[lo][0] + (anchors[hi][0] - anchors[lo][0]) * (i - lo) / (hi - lo)
        elif lo is not None:
            y = anchors[lo][0] + pitch * (i - lo)
        elif hi is not None:
            y = anchors[hi][0] - pitch * (hi - i)
        else:
            continue
        if 0 <= y <= 1000:
            out[rid] = {"y": y, "how": "between its neighbours' places, by its position in the table (not found in the rough layer itself)"}
    for v in out.values():
        v["pitch"] = pitch
    return out


def offsets(slug: str, page: int, rows: list[tuple[str, str, dict]]) -> list[dict]:
    """How many printed lines each figure sits from its row's label, according
    to the rough layer. `rows` is [(row id, label, {column: value})], in order.
    Only labels and values that occur once on the page are measured."""
    words = page_words(slug, page)
    if not words:
        return []
    ys = sorted({round(w["y"]) for w in words})
    gaps = sorted(b - a for a, b in zip(ys, ys[1:]) if b - a >= 5)
    pitch = gaps[len(gaps) // 4] if gaps else 10      # a typical distance between printed lines
    # a row may say how many lines below it its label is printed down (c010: a goods name printed once beside a brace over its
    # block, centred on it in TDC, on its first line in Indisch): its figure may stand that many lines above the label's line
    rows = [(r[0], r[1], r[2], int(r[3]) if len(r) > 3 and r[3] else 0) for r in rows]
    lys = [_label_y(words, label) for _, label, _, _ in rows]
    out = []
    for i, (rid, label, cells, slack) in enumerate(rows):
        ly = lys[i]
        if ly is None:
            continue
        lly = _label_last_y(words, label)
        nxt = next((y for y in lys[i + 1:] if y is not None and y > ly + pitch / 2), None)    # where the next row's label starts
        mine = {}
        for col, v in cells.items():
            if len(_digits(v or "")) < 3 or re.search(r"\d\)|[¹²³⁴⁵⁶⁷⁸⁹⁰]", v or ""):
                continue        # a raised footnote key lifts the measured box (FAO p74: 3 false doubts); key_form checks keep these
            places = _value_places(words, v)
            if len(places) == 1:
                mine[col] = (v, places[0])
        if not mine:
            continue
        left = min(p["box"][0] for _, p in mine.values())
        wraps = len(label.split()) >= 3     # a label of one or two words does not wrap: a figure below it belongs to another row (IIA p320, p328)
        cont = [] if not wraps else sorted({w["y"] for w in words if w["box"][2] <= left + 1 and w["y"] > ly + pitch / 2 and (nxt is None or w["y"] < nxt - pitch / 2)})
        for col, (v, place) in mine.items():
            # `lines_off` is measured from the label's first line, or its last when it wraps; `alt` from any continuation line of
            # the label (Indisch p340: labels of three lines whose code lines the rough layer garbled, figures on the middle one).
            # misplaced() uses alt only to clear a figure the plain measure would flag, never to flag one.
            ys = [ly] + ([lly] if lly is not None and 0 < lly - ly <= 4 * pitch else [])
            ref_y = min(ys, key=lambda y: abs(place["y"] - y))
            alt_ys = ys + [y for y in cont if y - ly <= 4 * pitch and abs(y - place["y"]) <= pitch / 2 + 1]
            alt_y = min(alt_ys, key=lambda y: abs(place["y"] - y))
            out.append({"i": i, "row": rid, "col": col, "value": v, "lines_off": round((place["y"] - ref_y) / pitch, 2),
                        "alt": round((place["y"] - alt_y) / pitch, 2), **({"slack": slack} if slack else {})})
    return out


def misplaced(measured: list[dict]) -> tuple[list[dict], float]:
    """Figures that do not sit where their neighbours say they should.

    On a flat page a figure is on its label's line. On a curved or tilted page
    it drifts, but smoothly down the page; so a straight line is fitted to the
    drift (robustly) and a figure is out of place when it is more than
    three-quarters of a line from it. Returns those, and the largest drift the
    fit itself implies: a drift of more than two lines is not curvature."""
    measured = [m for m in measured if abs(m["lines_off"]) <= 6]    # farther than that, the label was found somewhere else on the page

    def off(m, at, tol):
        """Out of place by more than tol from `at`; a label printed down `slack` lines below its first (c010) may stand that far
        below the figure."""
        d = m["lines_off"] - at
        return (d > tol or d < -tol - m.get("slack", 0)) and abs(m.get("alt", m["lines_off"]) - at) > tol
    plain = [m for m in measured if not m.get("slack")]      # the page's drift: from lines whose label is printed on them
    if len(plain) < 6:
        return [m for m in measured if off(m, 0.0, 1.5)], 0.0
    pts = [(m["i"], m["lines_off"]) for m in plain]
    slopes = sorted((y2 - y1) / (x2 - x1) for k, (x1, y1) in enumerate(pts) for x2, y2 in pts[k + 1::3] if x2 != x1)
    slope = slopes[len(slopes) // 2] if slopes else 0.0
    rest = sorted(y - slope * x for x, y in pts)
    base = rest[len(rest) // 2]
    bad = [m for m in measured if off(m, base + slope * m["i"], 0.75)]    # alt: not explained by a middle line of a wrapped label
    drift = max(abs(base + slope * x) for x, _ in pts)
    return bad, round(drift, 1)


def sheet(path: Path, pages: list[int], out: Path, cols: int = 6, dpi: int = 40) -> Path:
    """Many pages side by side, small: enough to tell a title page from a
    contents page from a table, and to see where a book's parts begin."""
    with pymupdf.open(path) as doc:
        pix = [_page(doc, p).get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY) for p in pages]
        w, h = max(p.width for p in pix), max(p.height for p in pix) + 14
        big = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, w * cols, h * ((len(pix) + cols - 1) // cols)))
        big.clear_with(255)
        for i, p in enumerate(pix):
            p.set_origin((i % cols) * w, (i // cols) * h + 14)
            big.copy(p, p.irect)
        out.parent.mkdir(parents=True, exist_ok=True)
        big.save(out)
    # page numbers above each thumbnail
    with pymupdf.open() as tmp:
        pg = tmp.new_page(width=big.width, height=big.height)
        pg.insert_image(pg.rect, filename=str(out))
        for i, p in enumerate(pages):
            pg.insert_text(((i % cols) * w + 3, (i // cols) * h + 11), f"pdf {p}", fontsize=10, color=(0.8, 0, 0))
        pg.get_pixmap(dpi=72).save(out)
    return out
