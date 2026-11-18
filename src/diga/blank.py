"""A page with nothing printed on it: one recorded statement (`dig-a blank SLUG/pN --seen "…"`), checked against the page.

A blank leaf (the back of a plate, a page left empty between sections) holds no element, and hand-in asks every page of a unit to hold
one. Before this, agents made one up to pass: a line typed "[blank page: nothing printed]", or a blocks reading whose blocks the model
invented, each then asking for boxes, a review, a name and an item (iia-1938-39 pdf 416 c025/c035/c039/c041; Mulhall pdf 24).

The statement says what the page shows (`--seen`), and is refused when
- the scan has not been read by an OCR (`dig-a ocr`'s word boxes, or the local OCR): nothing checks it. A PDF's text layer alone does
  not: it is empty on a page printed as a picture (censo-ejidal-mx-1935 pdf 291, a back cover with a seal, a bar code and an imprint;
  Mulhall 1899 pdf 147, a plate turned sideways: both have an empty text layer and no OCR);
- a reading of its words (the OCR's word boxes, the local OCR, the text layer, each judged alone) finds words on it: more than
  MAX_WORDS, or any read with confidence CONFIDENT or more, or from a text layer (it has no confidence): a divider page with three
  words is not blank (fao-crops-1949 pdf 104);
- the scan shows ink inside the page: more than MAX_INK pieces of ink of a speck's size or more, the scan's edges (gutter, the cut of
  the leaf) left out. Measured over every page of a unit whose words pass the test above: the 11 empty leaves have none; of the 1 418 pages
  holding an element, the fewest with print have 7 (a logo and an imprint 39, a chart 342), so a drawing, a seal or a rule the OCR reads no word in is print;
- a live part on the page holds content (it is either print, and the page is not blank, or made up, and is retired first).
It is kept in sources/SLUG/blank.jsonl and holds while the page stays so: words found by a later OCR, or a part made on it later, undo
it (`holds` says why). It is withdrawn with `--withdraw "why"`.

Where it holds, hand-in takes the page as complete with no element (no build, placement, coverage or unclaimed-lines question arises on
a page that holds nothing and prints nothing)."""
from __future__ import annotations

from . import lib

MAX_WORDS = 2           # OCR specks on an empty leaf (Mulhall pdf 24: one '0' at confidence 0.21); a word more is print to look at
CONFIDENT = 0.5         # a word the OCR reads with this confidence or more is printed (LIVESTOCK at 1.0 on a divider page)
MAX_INK = 2             # pieces of ink inside the page: dust; a piece more is print to look at
INK_DPI, INK_EDGE, INK_MIN = 100, 0.06, 6     # the scan at 100 dpi, 6% of each side left out, pieces of 6 pixels or more (0.4 mm²)


def path(slug: str):
    return lib.source_dir(slug) / "blank.jsonl"


def statements(slug: str) -> dict[int, dict]:
    """{pdf page: the statement standing for it} (the last said, not withdrawn since)."""
    out: dict[int, dict] = {}
    for e in lib.read_jsonl(path(slug)):
        if e.get("event") == "blank":
            out[int(e["page"])] = e
        elif e.get("event") == "withdrawn":
            out.pop(int(e["page"]), None)
    return out


def said(slug: str, page: int) -> dict | None:
    return statements(slug).get(int(page))


SCAN = ("words", "ocr")         # the readings of the scan itself; the text layer can refuse a page, never accept it


def layers(slug: str, page: int) -> dict[str, list[dict]]:
    """Every machine reading of the page's words there is, each on its own: 'words' (the word boxes read on the scan, `dig-a ocr`),
    'ocr' (the local OCR the rough layer takes), 'text layer' (the PDF's own, unless the book says it is junk). A reading never made is
    left out. Each is judged alone: a page whose scan words are empty and whose text layer holds a title is not blank."""
    from . import pdf, words
    out = {}
    toks = words.tokens(slug, page, None)
    if toks is not None:
        out["words"] = [{"text": t.get("text"), "conf": t.get("conf")} for t in toks if str(t.get("text") or "").strip()]
    if int(page) in pdf.ocr_have(slug):
        got = lib.read_json(lib.cache_dir(slug) / "ocr" / f"p{int(page):04d}.json")
        if got is not None:
            out["ocr"] = [{"text": w.get("text"), "conf": w.get("conf")} for w in got.get("words") or [] if str(w.get("text") or "").strip()]
    s = lib.source(slug)
    if s.get("text_layer") and s.get("rough_layer") != "ocr":
        try:
            import pymupdf
            with pymupdf.open(lib.blob(slug)) as doc:
                ws = doc[int(page) - 1].get_text("words")
            out["text layer"] = [{"text": w[4], "conf": None} for w in ws if str(w[4] or "").strip()]
        except Exception:          # noqa: BLE001  (a layer that cannot be read is not one to check by)
            pass
    return out


_INK: dict = {}


def ink(slug: str, page: int) -> dict | None:
    """The pieces of ink inside the page's scan: {pieces, largest (pixels at INK_DPI)}; None where the scan cannot be read."""
    try:
        key = (slug, int(page), lib.blob(slug).stat().st_mtime_ns)
    except Exception:              # noqa: BLE001
        return None
    if key in _INK:
        return _INK[key]
    from . import words
    try:
        import numpy as np
        g = words.page_gray(slug, int(page), INK_DPI)
    except Exception:              # noqa: BLE001
        return None
    h, w = g.shape
    inner = g[int(h * INK_EDGE):int(h * (1 - INK_EDGE)), int(w * INK_EDGE):int(w * (1 - INK_EDGE))]
    dark = inner < min(128, 0.6 * float(np.median(inner)))
    try:
        import cv2
        _n, _lab, stats, _c = cv2.connectedComponentsWithStats(dark.astype(np.uint8), connectivity=8)
        sizes = [int(a) for a in stats[1:, 4] if a >= INK_MIN]
    except ImportError:            # no cv2: every INK_MIN dark pixels counted as a piece
        sizes = [INK_MIN] * (int(dark.sum()) // INK_MIN)
    out = {"pieces": len(sizes), "largest": max(sizes, default=0)}
    if len(_INK) > 64:
        _INK.clear()
    _INK[key] = out
    return out


def printed_words(slug: str, page: int) -> list[dict] | None:
    """The page's words by the reading that finds most to doubt (the one `_too_many` speaks of first): None when the scan was never read."""
    got = layers(slug, page)
    if not any(k in got for k in SCAN):
        return None
    return max(got.values(), key=lambda ws: (_too_many(ws) is not None, len(ws)))


def _too_many(toks: list[dict]) -> str | None:
    conf = [t for t in toks if t.get("conf") is None or float(t["conf"]) >= CONFIDENT]
    if len(toks) > MAX_WORDS or conf:
        shown = ", ".join(f"'{t.get('text')}'" + (f" ({float(t['conf']):.2f})" if t.get("conf") is not None else "") for t in (conf or toks)[:8])
        return (f"a reading of its words finds {len(toks)} word{'s' if len(toks) != 1 else ''} on it" + (f", {len(conf)} read with confidence" if conf else "")
                + f": {shown}")
    return None


def live_parts(slug: str, page: int) -> list[str]:
    """The live elements on the page that hold content (retired and working ones left out)."""
    from . import items as I
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages={int(page)}):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001  (an element that cannot be read holds nothing to weigh)
            continue
        if st.get("retired") or not st.get("rows") or I.working(el, st):
            continue
        if any(str(v or "").strip() for cs in st["rows"].values() for v in cs.values()):
            out.append(str(el.ref))
    return out


def why_not(slug: str, page: int) -> str | None:
    """Why the page may not be called blank now; None when it may."""
    got = layers(slug, page)
    if not any(k in got for k in SCAN):
        return (f"the scan has not been read by an OCR, so nothing checks that it prints nothing (a text layer does not: it is empty on "
                f"a page printed as a picture): dig-a ocr {slug} {page}, then say it again")
    for name, toks in got.items():
        many = _too_many(toks)
        if many:
            return f"{many} (the {name}). A page with words on it is not blank: extract what it prints (dig-a view {slug}/p{page})"
    k = ink(slug, page)
    if k is None:
        return "its scan cannot be read, so nothing checks that it prints nothing"
    if k["pieces"] > MAX_INK:
        return (f"the scan shows {k['pieces']} pieces of ink inside the page (the largest {k['largest']} pixels at {INK_DPI} dpi): a "
                f"drawing, a seal, a rule or print the OCR reads no word in is print. Look at it (dig-a view {slug}/p{page}) and extract it")
    parts = live_parts(slug, page)
    if parts:
        return (f"{len(parts)} part{'s' if len(parts) > 1 else ''} on the page hold{'s' if len(parts) == 1 else ''} content ({', '.join(parts[:6])}): if it is print, the page "
                f"is not blank; if it was made up (a line saying the page is blank, blocks the model invented), retire it first "
                f"(dig-a retire REF --reason \"…\")")
    return None


def holds(slug: str, page: int) -> bool:
    """A blank statement stands for the page and the page is still as it said (no words found since, no part made on it)."""
    return said(slug, page) is not None and why_not(slug, page) is None


def say(slug: str, page: int, seen: str, by: str) -> dict:
    seen = (seen or "").strip()
    if len(seen) < 8:
        raise lib.FolioError("--seen \"…\" says what the page shows (an empty leaf, show-through of the other side, a stain), in a few words")
    n = lib.source(slug).get("pdf_pages")
    if int(page) < 1 or (n and int(page) > n):
        raise lib.FolioError(f"pdf {page} is outside the book ({n} pages)")
    why = why_not(slug, page)
    if why:
        raise lib.FolioError(f"{slug} pdf {page} may not be called blank: {why}")
    toks = printed_words(slug, page) or []
    return lib.append_jsonl(path(slug), lambda ex: {"event": "blank", "page": int(page), "seen": seen, "by": by, "at": lib.now(),
                                                    "ocr_words": [[t.get("text"), t.get("conf")] for t in toks],
                                                    "ink": ink(slug, page)})


def withdraw(slug: str, page: int, why: str, by: str) -> dict:
    if said(slug, page) is None:
        raise lib.FolioError(f"{slug} pdf {page} has no blank statement to withdraw")
    if len((why or "").strip()) < 8:
        raise lib.FolioError("--withdraw \"…\" says why the page is not blank after all")
    return lib.append_jsonl(path(slug), lambda ex: {"event": "withdrawn", "page": int(page), "why": why.strip(), "by": by, "at": lib.now()})
