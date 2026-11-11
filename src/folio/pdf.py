"""Looking at the source file: page images, crops, and the text layer.

Pages are numbered from 1, as a PDF viewer shows them. Boxes are in permille
of the page (x0, y0, x1, y1), so they hold at any resolution.
"""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from . import lib


def _page(doc, page: int):
    if not 1 <= page <= doc.page_count:
        raise lib.FolioError(f"pdf page {page} is outside 1..{doc.page_count}")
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


def render(path: Path, page: int, out: Path, dpi: int = 120, box=None) -> Path:
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        pix = pg.get_pixmap(dpi=dpi, clip=_clip(pg, box))
        out.parent.mkdir(parents=True, exist_ok=True)
        pix.save(out)
    return out


def jpeg_under(path: Path, page: int, box=None, max_bytes: int = 700_000) -> tuple[bytes, int]:
    """The sharpest JPEG of a page or region that fits a request-size limit."""
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        for dpi in (300, 250, 200, 170, 150, 120, 100, 80):
            data = pg.get_pixmap(dpi=dpi, clip=_clip(pg, box), colorspace=pymupdf.csGRAY).tobytes("jpeg", jpg_quality=80)
            if len(data) <= max_bytes:
                return data, dpi
    raise lib.FolioError("page does not fit the image size limit even at 80 dpi")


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


def locate(path: Path, page: int, value: str, label: str | None = None) -> dict | None:
    """Where on the page a value is printed, as far as the text layer can tell.

    Tries the value itself (digits may be split by thousands gaps) near the
    row's label; failing that, the band of the row's label. The answer is a
    place to look, with how it was found: it is not proof of what is there.
    """
    with pymupdf.open(path) as doc:
        pg = _page(doc, page)
        r = pg.rect
        words = [(x0, y0, x1, y1, w, b, l) for x0, y0, x1, y1, w, b, l, _ in pg.get_text("words")]

    def permille(x0, y0, x1, y1, pad=6):
        return [max(0, round((x0 - r.x0) / r.width * 1000 - pad, 1)), max(0, round((y0 - r.y0) / r.height * 1000 - pad, 1)),
                min(1000, round((x1 - r.x0) / r.width * 1000 + pad, 1)), min(1000, round((y1 - r.y0) / r.height * 1000 + pad, 1))]

    label_y = None
    if label:
        key = re.sub(r"\W", "", label.split()[0] if label.split() else "").lower()
        if len(key) >= 3:
            hits = [w for w in words if re.sub(r"\W", "", w[4]).lower().startswith(key[:6])]
            if len(hits) == 1:
                label_y = (hits[0][1] + hits[0][3]) / 2

    target = _digits(value) if _digits(value) else None
    cands = []
    if target:
        by_line: dict[tuple, list] = {}
        for w in words:
            by_line.setdefault((w[5], w[6]), []).append(w)
        for ws in by_line.values():
            ws.sort()
            for i in range(len(ws)):
                for j in range(i, min(i + 3, len(ws))):
                    if "".join(_digits(w[4]) for w in ws[i:j + 1]) == target and all(_digits(w[4]) for w in ws[i:j + 1]):
                        cands.append((ws[i][0], min(w[1] for w in ws[i:j + 1]), ws[j][2], max(w[3] for w in ws[i:j + 1])))
    if cands and label_y is not None:
        best = min(cands, key=lambda c: abs((c[1] + c[3]) / 2 - label_y))
        if abs((best[1] + best[3]) / 2 - label_y) < r.height * 0.012:
            return {"box": permille(*best), "how": "text layer: this value on the row's line"}
    if len(cands) == 1:
        return {"box": permille(*cands[0]), "how": "text layer: the only place this value appears on the page"}
    if label_y is not None:
        h = r.height * 0.008
        return {"box": permille(r.x0, label_y - h, r.x1, label_y + h, pad=4), "how": "text layer: the band of the row's label"}
    return None
