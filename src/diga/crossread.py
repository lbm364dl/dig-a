"""R108: ask the readers, not the agent's eye, about given cells: `dig-a crossread`.

Each cell is cropped from the scan by its pinned box and read on its own by two reader families: the vision model (the default
provider, one call a cell, told nothing of the stored value) and the local OCR (PP-OCRv5 on the GPU and RapidOCR on the CPU, the second
look of `dig-a pin`). Beside them, what costs nothing: the page OCR's word the pin found for the cell, and the kept readings of the
element. The table's arithmetic (its sums, printed percentages and rates, as `dig-a check` finds them) is recomputed with each value
read in the cell's place: a value that closes more of them than the stored one is said.

Per cell one verdict, as text: `agree` when both families read the stored figure and the arithmetic does not favour another; else
`look` and why (the families differ, they agree on another value, the arithmetic favours another, a family read nothing, the cell has no
box of its own). Nothing is written to the book: what the readers say is evidence for the agent's decision, not a correction.
"""
from __future__ import annotations

import concurrent.futures as cf
import io
import re
import time

from . import checks, lib, numfmt, pdf, pin, readers, words
from .element import Element

PROMPT = """This image is a crop of a scanned printed page around one cell of a table{framed}.
Write exactly what is printed in that cell, character by character: digits, the marks between them (point, comma, space, a currency
or unit sign), a sign, a dash or dots standing for a value, a footnote mark beside the figure. Do not correct, complete, compute or
reformat anything. A character you cannot make out is '?'. Leave out the cut parts of other cells at the image's edges.
Answer JSON only: {{"text": "...", "sure": true or false}}. An empty cell: {{"text": "", "sure": true}}."""

# R108, the maintainer: "give back all context from the image that an agent would want to use … not just digits". One call a place;
# the answer is what the agent would otherwise open the picture to see.
DESCRIBE = """This image is a crop of a scanned printed page. A thin red frame marks one place: a cell of a table.
Describe that place as printed, for someone who cannot see the image. Do not correct, complete, compute or reformat anything.
Answer compact JSON only, these keys:
"text": what is printed inside the frame, character by character: digits with the points, commas and spaces between them as
  printed, a sign, brackets, a dash or leader dots standing for a value, a repeat mark (» " idem) as printed; "" if nothing is
  printed; a character you cannot make out is ?. Not the small marks of "marks".
"marks": the footnote keys, asterisks, daggers or small letters printed beside the figure but not part of it, each
  {{"text": the mark's characters exactly as printed, a bracket only where one is printed ("2", "2)", "(2)", "*"), "side": "left" or
  "right", "raised": true or false}}; [] if none. Look closely: a small raised key right before a
  figure is easy to take for its first digit.
"unclear": each character of "text" you are not sure of, {{"at": its position from 0, "could_be": ["3","5"], "why": "faint" or
  "smudge" or "broken type" or "cut by the edge" or "cut by a rule" or "show-through" or "other"}}; [] if none.
"kind": "print", "handwriting", "pencil", "stamp" or "corrected on the page".
"left", "right", "above", "below": what is printed just beside the frame on each side ("" if nothing, "?" if cut off).
"on_line": true if the figure sits on the same printed line as its neighbours left and right, false if it is higher or lower.
"rule": true if a printed rule or line crosses the figure.
"sure": from 0 to 1, how sure you are that "text" and "marks" are exactly what is printed."""

SURE = 0.8      # a description less sure than this is a look

FRAMED = ": the cell is the one inside the thin red frame"
NO_FRAME = ": the cell is the one in the middle of the image"

MIN_PX = 110            # the crop's height at least this many pixels (a digit about 40 px high), whatever the dpi
MAX_DPI = 1200
CELL_PX = 72            # the framed cell at least this many pixels high
DASH = re.compile(r"[\s\-–—‒−_.…·:,'\"]*")


# ---- comparing what was read ----------------------------------------------------------------------------------------------------------

_SUP = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789"))
_SUB = dict(zip("₀₁₂₃₄₅₆₇₈₉", "0123456789"))


def chars(s: str) -> str:
    """A cell's text with the characters of a figure that are not plain digits written out, so they count: a raised digit as '^1', a
    lowered one as '_8', a vulgar fraction as its parts ('½' -> '1/2', so '16½' and '16 1/2' are one figure and '2½' is not '2¼'). The
    R108 judge: Indisch p351 t253 '0,05¹/₈' against '0,05¹/₄', Mappas '2½' against '2¼', both read alike before. A fraction printed
    small is one fraction however a reader writes it ('100¹/₈', '100 1/8', '1001/8': numfmt.fold_fractions; Indisch p360 t265 was
    LOOK on every fraction cell); a raised digit with no slash after it (a key) stays '^1'."""
    out = []
    for ch in numfmt.fold_fractions(s):
        if ch in _SUP:
            out.append("^" + _SUP[ch])
        elif ch in _SUB:
            out.append("_" + _SUB[ch])
        else:
            out.append(ch)
    return "".join(out)


def has_letters(v) -> bool:
    """Does the cell hold words or letters beside its digits ('Cameroon français 1)', 'Vénésucla 1)', '16½ por %'), not a figure alone?
    What dig-a holds apart in [ ] and a footnote key before the figure are left out."""
    s = pin.KEY_LEAD.sub("", re.sub(r"\[[^\[\]]*\]", "", str(v or "")))
    return bool(re.search(r"[^\W\d_]", chars(s)))


def key(v, text: bool | None = None) -> str:
    """What two readings of a cell must share to agree: the digits, fraction parts ('/', a raised '^' or lowered '_' digit) and held
    marks ('?') in order; for a cell of words (`text`, by default whether `v` holds letters) or with no digit, also its letters (case
    and accents kept, spaces and punctuation dropped): the R108 judge found 128 letter corrections in cells with a digit that compared
    alike. A dash, dots or nothing standing for a value is '-' (an empty cell is '')."""
    s = str(v if v is not None else "").strip()
    s = re.sub(r"\[[^\[\]]*\]", "", s)            # what dig-a holds apart in [ ] (a footnote key, a bracketed count) is not the figure
    s = numfmt.fold_fractions(s).strip()           # a lone '½' is a figure too
    if re.search(r"\d", s):
        s = pin.KEY_LEAD.sub("", s)
        if text is None:
            text = has_letters(s)
        s = re.sub(r"\s*(" + readers.RAISED_KEY + r")\s*$", lambda m: m.group(1).strip("^") if text else "", s)
        s = chars(s)
        if text:
            return re.sub(r"[^\w?/^]|_(?!\d)", "", s)
        return re.sub(r"[^\d?/^_]", "", s)
    if not s:
        return ""
    if DASH.fullmatch(s):
        return "-"
    return re.sub(r"\s+", "", s)


def stand_in(stored, read, fmt=None) -> str | None:
    """The one character a reading gave where the book prints its mark inside the figure (the cifrão), when the reading agrees with
    the stored figure only through it: 'D' for '117.658D224' against '117.658$224'; '' when the reading left the mark out; None when
    the reading gives the mark itself, or does not agree. The digits are confirmed, the mark is not."""
    if fmt is None or not same(stored, read, fmt):
        return None
    s = re.sub(r"\[[^\[\]]*\]", "", str(stored or ""))
    r = str(read or "")
    for m in [m for m, _ in numfmt.coerce(fmt).parts if m]:
        if m not in s:
            continue
        if m in r:
            return None                    # the reader gave the mark itself
        left, _, right = s.partition(m)
        L, R = re.sub(r"\D", "", left), re.sub(r"\D", "", right)
        body = re.sub(r"[^\dA-Za-z%&§#@]", "", re.sub(r"\s+", "", r))
        if body.startswith(L) and body.endswith(R) and len(body) == len(L) + len(R) + 1:
            return body[len(L)]
        return ""
    return None


def same(stored, read, fmt=None) -> bool:
    """Does a reading agree with the stored value? Their keys are equal (letters compared too where the stored cell holds words);
    or the book prints a mark inside its figures (a cifrão '4.589$870', numfmt "parts") and the reading has the stored digits with
    one character, any, where the mark stands: readers take the mark for a digit or a letter ('4.5898870', '117.658D224'), which is
    no other figure."""
    text = has_letters(stored)
    a, b = key(stored, text), key(read, text)
    if a == b:
        return True
    marks_ = [m for m, _ in numfmt.coerce(fmt).parts if m] if fmt is not None else []
    s = re.sub(r"\[[^\[\]]*\]", "", str(stored or ""))
    for m in marks_:
        if m in s and "?" not in a:
            left, _, right = s.partition(m)
            L, R = re.sub(r"\D", "", left), re.sub(r"\D", "", right)
            raw = re.sub(r"\s+", "", str(read or ""))
            # the reading's characters with only digits and one stand-in for the mark: what lies between L and R must be one character
            body = re.sub(r"[^\dA-Za-z$%&§#@]", "", raw)
            if len(L) + len(R) and re.fullmatch(rf"{re.escape(L)}.{re.escape(R)}", body):
                return True
            if b == L + R:          # the mark left out
                return True
    return False


SEPARATORS = ".,·'’"
_SIGN = re.compile(r"^[\-−–—]")


def shape(v) -> str:
    """A figure as its digits, held marks and the points and commas between them, in place, with its sign: '1.050' -> '1.050',
    '-55,8' -> '-55,8', '19 560' -> '19560'. What dig-a holds apart in [ ], a footnote key before the figure ('2) '), a closing key
    or star after it and a trailing point (no separator) are left out."""
    lines = str(v if v is not None else "").split("\n")
    if len(lines) > 1:          # figures printed on several lines of one cell: each its own shape
        return "\n".join(shape(x) for x in lines)
    s = re.sub(r"\[[^\[\]]*\]", "", lines[0]).strip()
    s = chars(re.sub(r"\s*" + readers.RAISED_KEY + r"\s*$", "", pin.KEY_LEAD.sub("", s))).strip()
    opened = s.startswith("(")              # a figure in parentheses: a negative or a figure apart, in some books (numfmt parens)
    s = re.sub(r"[\s*)]+$", "", s)
    s = re.sub(r"[.,]+$", "", s).strip()
    star = "*" if re.match(r"^\(?\s*[*★•]", s) else ""        # a star printed before the figure (a mark of its own: FAO)
    sign = "-" if _SIGN.match(s.lstrip("(*★• ")) else ""
    return ("(" if opened else "") + star + sign + re.sub(rf"[^\d?/^_{re.escape(SEPARATORS)}]", "", s).lstrip(SEPARATORS)


def marks(v) -> str:
    """The separators of a figure in order ('1.234,5' -> '.,')."""
    return re.sub(r"[^.,·'’]", "", shape(v))


def agrees(stored, read, fmt=None) -> bool:
    """Does a reading print the stored figure? Its digits agree (`same`), and so do its separators, their places and its sign
    (shape): '8.37' is not '837', '1,050' not '1.050', '55,8' not '-55,8' (the judge of R108: 68 corrections of this kind in 7
    books). A reading that stands any one character in for a mark the book prints inside its figures (the cifrão) agrees when its
    shape is the stored one without the mark, that character left out. A cell with no digit agrees by its key. What dig-a holds
    apart in [ ] beside a figure ('8[(1)]') is printed beside it: a reading that gives it there ('8 (1)') agrees."""
    s = str(stored or "")
    if "[" in s:
        printed = re.sub(r"\[([^\[\]]*)\]", r" \1", s)
        if _agrees(printed, read, fmt):
            return True
    return _agrees(stored, read, fmt)


def _agrees(stored, read, fmt=None) -> bool:
    if not same(stored, read, fmt):
        return False
    if not numfmt.same_spacing(re.sub(r"\[[^\[\]]*\]", "", str(stored or "")), read):
        return False          # c004: a reading '1 98' of a stored '198' (or the other way) is a key run in or read apart, not the figure
    if not re.search(r"\d", str(stored or "")):
        return True
    a, b = shape(stored), shape(read)
    if a == b:
        return True
    for m in ([m for m, _ in numfmt.coerce(fmt).parts if m] if fmt is not None else []):
        if m in str(stored):
            bare = shape(str(stored).replace(m, ""))
            if b == bare or any(b[:i] + b[i + 1:] == bare for i in range(len(b))):
                return True
    return False


# ---- where a cell is printed --------------------------------------------------------------------------------------------------------

def cell_box(el: Element, st: dict, row: str, col: str, side=None) -> tuple[list | None, str]:
    """(box in permille of the page, how) of a cell: its pinned word, a box given by hand or by a reading, or the slot of the pin's grid
    (its column across its row's line). None when the element is not pinned (or its pin is stale) or the cell is not in it."""
    side = side if side is not None else pin.load(el, st)
    if not side:
        return None, "the element is not pinned (dig-a pin): no cell box"
    if side.get("stale"):
        return None, "the pin is stale (dig-a pin): no cell box"
    c = next((c for c in side["cells"] if c["row"] == row and c["col"] == col and c.get("box")), None)
    if not c:
        return None, "the pin holds no box for this cell"
    how = {"token": "its word", "crop": "its word (second look)", "agent": "a box given by hand", "reading": "the reading's box",
           "grid": "its slot in the grid", "ink": "its ink"}.get(c.get("how"), c.get("how") or "pinned")
    return list(c["box"]), how


def padded(box, grid: bool = False) -> list:
    """The crop around a cell box: room for a digit the box cut off (c111, c112), less where the box is a grid slot already."""
    w, h = box[2] - box[0], box[3] - box[1]
    px, py = (max(2.0, 0.08 * w), max(1.5, 0.15 * h)) if grid else (max(5.0, 0.25 * w), max(3.0, 0.45 * h))
    return [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]


def crop_jpeg(slug: str, page: int, crop: list, frame: list | None = None, pg=None) -> tuple[bytes, int]:
    """The crop as a grey JPEG at a dpi that makes it at least MIN_PX high and the framed cell at least CELL_PX high (a raised key
    two thirds of a digit high was lost at 25 px: FAO 1949 p61 '2) 4'); with `frame`, a thin red frame round that box."""
    import pymupdf
    from PIL import Image, ImageDraw
    def _render(p):
        hin = (crop[3] - crop[1]) / 1000 * p.rect.height / 72
        need = MIN_PX / max(hin, 1e-6)
        if frame:
            need = max(need, CELL_PX / max((frame[3] - frame[1]) / 1000 * p.rect.height / 72, 1e-6))
        dpi = int(min(MAX_DPI, max(300, need)))
        pix = p.get_pixmap(dpi=dpi, clip=pdf._clip(p, crop), colorspace=pymupdf.csGRAY)
        return Image.frombytes("L", (pix.width, pix.height), pix.samples).convert("RGB"), dpi
    if pg is not None:
        img, dpi = _render(pg)
    else:
        with pymupdf.open(lib.blob(slug)) as doc:
            img, dpi = _render(doc[page - 1])
    if frame:
        sx, sy = img.width / max(1e-9, crop[2] - crop[0]), img.height / max(1e-9, crop[3] - crop[1])
        r = [(frame[0] - crop[0]) * sx - 2, (frame[1] - crop[1]) * sy - 2, (frame[2] - crop[0]) * sx + 2, (frame[3] - crop[1]) * sy + 2]
        ImageDraw.Draw(img).rectangle([max(0, r[0]), max(0, r[1]), min(img.width - 1, r[2]), min(img.height - 1, r[3])],
                                      outline=(230, 0, 0), width=1)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue(), dpi


# ---- the readers -------------------------------------------------------------------------------------------------------------------

def context_box(box) -> list:
    """The crop a description is asked on: the cell with its neighbours left, right, above and below in view."""
    w, h = box[2] - box[0], box[3] - box[1]
    px, py = max(15.0, 0.7 * w), max(8.0, 1.6 * h)
    return [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]


def _marks_of(desc: dict) -> list[dict]:
    out = []
    for m in desc.get("marks") or []:
        if isinstance(m, dict) and str(m.get("text") or "").strip():
            out.append({"text": str(m["text"]).strip(), "side": "left" if str(m.get("side")).lower() == "left" else "right",
                        "raised": bool(m.get("raised"))})
        elif isinstance(m, str) and m.strip():
            out.append({"text": m.strip(), "side": "right", "raised": True})
    return out


def _raised_text(t: str) -> str:
    return "^" + t.strip("^") + "^"


def as_read(desc: dict) -> str:
    """A description as one reading, in dig-a's notation: the marks on the left, then the figure, then the marks on the right."""
    ms = [dict(m, text=_raised_text(m["text"]) if m["raised"] else m["text"]) for m in _marks_of(desc)]
    left = " ".join(m["text"] for m in ms if m["side"] == "left")
    right = " ".join(m["text"] for m in ms if m["side"] == "right")
    return " ".join(x for x in (left, str(desc.get("text") or "").strip(), right) if x)


def _sure(v) -> float | None:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _resolve_vlm_provider(provider: str | None, describe: bool) -> tuple[str, tuple[str | None, str | None] | None]:
    """Resolve how a VLM crop call runs: ('local_explicit' | 'local_auto' | 'cloud', parsed_reader)."""
    if provider is not None:
        if readers.is_custom(provider):
            if describe:
                raise lib.DigaError(
                    f"crossread with describe=True requires a vision-model provider (vlm or vlm:PROVIDER), "
                    f"not '{provider}'; pass describe=False for local DigaVLM crop reading"
                )
            return "local_explicit", None
        chosen = readers.parse_reader(provider)
        if chosen is None:
            raise lib.DigaError(f"crossread requires a vision-model provider (vlm or vlm:PROVIDER), not '{provider}'")
        return "cloud", chosen
    if not describe and readers.is_custom(readers.default_reader()):
        return "local_auto", None
    return "cloud", readers.parse_reader("vlm")


def _llama_server_props(timeout: float = 1.5) -> tuple[str, str]:
    """Return (base_url, media_marker) for the live local llama-server."""
    from .models import diga_bridge

    return diga_bridge.llama_server_props(timeout=timeout)


def _prepare_local_crop_jpeg(img) -> bytes:
    """Upscale a cell crop to DigaVLM's minimum arbitration geometry and encode as RGB JPEG."""
    import math
    from PIL import Image

    c = img.convert("RGB")
    cw, ch = max(1, c.width), max(1, c.height)
    min_area = 65_536
    scale = 1.0
    if ch < 84:
        scale = max(scale, 84.0 / ch)
    if cw * ch * scale * scale < min_area:
        scale = max(scale, (min_area / float(cw * ch)) ** 0.5)
    if scale > 1.0:
        nw = min(1024, max(64, int(math.ceil(cw * scale))))
        nh = min(512, max(84, int(math.ceil(ch * scale))))
        if nw * nh < min_area:
            if nh < 512:
                nh = min(512, int(math.ceil(min_area / float(nw))))
            if nw * nh < min_area:
                nw = min(1024, int(math.ceil(min_area / float(nh))))
        c = c.resize((nw, nh), Image.Resampling.LANCZOS)
    max_pixels = 262_144
    if c.width * c.height > max_pixels:
        s = (max_pixels / float(c.width * c.height)) ** 0.5
        c = c.resize((max(32, int(c.width * s)), max(32, int(c.height * s))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    c.save(buf, format="JPEG", quality=92, optimize=False)
    return buf.getvalue()


def _ask_llama_crop(base_url: str, media_marker: str, jpeg_bytes: bytes, timeout: float = 60.0) -> tuple[str, int]:
    """Read one cell crop JPEG via local llama-server using DigaVLM's cell arbitration prompt."""
    from .models import diga_bridge

    return diga_bridge.ask_llama_crop(base_url, media_marker, jpeg_bytes, timeout=timeout)


def _render_batch_crops(chunk: list[dict], describe: bool, *, with_frame: bool = True) -> tuple[list[tuple[object, list, list | None]], list[int]]:
    """Render each crop in a batch to RGB PIL images, reusing one page render per multi-crop page."""
    import pymupdf
    from PIL import Image

    rendered: list[tuple[object, list, list | None]] = []
    dpis: list[int] = []
    docs: dict[str, object] = {}
    try:
        items_meta = []
        page_counts: dict[tuple[str, int], int] = {}
        for it in chunk:
            slug, page = it["el"].ref.slug, it["el"].ref.page
            doc = docs.get(slug)
            if doc is None:
                doc = pymupdf.open(lib.blob(slug))
                docs[slug] = doc
            pg = doc[page - 1]
            frame = it.get("frame")
            crop = context_box(frame) if (describe and frame) else it["crop"]
            dpi = _need_dpi(pg, crop, frame)
            items_meta.append((slug, page, pg, crop, frame, dpi))
            page_counts[(slug, page)] = page_counts.get((slug, page), 0) + 1

        page_imgs: dict[tuple[str, int], tuple[object, int]] = {}
        for (slug, page), cnt in page_counts.items():
            if cnt >= 2:
                pg_dpi = max(m[5] for m in items_meta if m[0] == slug and m[1] == page)
                pg = docs[slug][page - 1]
                pix = pg.get_pixmap(dpi=pg_dpi, colorspace=pymupdf.csGRAY)
                page_imgs[(slug, page)] = (Image.frombytes("L", (pix.width, pix.height), pix.samples), pg_dpi)

        for slug, page, pg, crop, frame, dpi in items_meta:
            cached = page_imgs.get((slug, page))
            if cached is not None:
                pg_im, pg_dpi = cached
                w, h = pg_im.size
                x0 = max(0, int(crop[0] * w / 1000))
                y0 = max(0, int(crop[1] * h / 1000))
                x1 = max(x0 + 1, min(w, int(crop[2] * w / 1000)))
                y1 = max(y0 + 1, min(h, int(crop[3] * h / 1000)))
                im = pg_im.crop((x0, y0, x1, y1)).convert("RGB")
                dpi = pg_dpi
            else:
                pix = pg.get_pixmap(dpi=dpi, clip=pdf._clip(pg, crop), colorspace=pymupdf.csGRAY)
                im = Image.frombytes("L", (pix.width, pix.height), pix.samples).convert("RGB")
            rendered.append((im, crop, frame if with_frame else None))
            dpis.append(dpi)
    finally:
        for doc in docs.values():
            doc.close()
    return rendered, dpis


def ask_local_batch(chunk: list[dict], provider: str | None = None) -> list[dict]:
    """Read a batch of cell crops locally via DigaVLM on llama-server without cloud API or Paddle GPU calls."""
    t0 = time.time()
    base_url, media_marker = _llama_server_props()
    rendered, dpis = _render_batch_crops(chunk, describe=False, with_frame=False)
    jpegs = [_prepare_local_crop_jpeg(im) for im, _crop, _frame in rendered]
    if len(jpegs) > 1:
        with cf.ThreadPoolExecutor(max_workers=min(4, len(jpegs))) as ex:
            replies = list(ex.map(lambda jb: _ask_llama_crop(base_url, media_marker, jb), jpegs))
    else:
        replies = [_ask_llama_crop(base_url, media_marker, jb) for jb in jpegs]
    sec = round((time.time() - t0) / max(1, len(chunk)), 1)
    spec = str(provider or readers.default_reader() or "")
    model_name = "diga-vlm:4bit" if ":4bit" in spec else "diga-vlm"
    out: list[dict] = []
    for (text, tokens), dpi in zip(replies, dpis):
        sure = "?" not in text
        out.append({
            "text": text,
            "desc": None,
            "sure": sure,
            "certainty": 1.0 if sure else 0.0,
            "sec": sec,
            "model": model_name,
            "family": "diga-vlm",
            "dpi": dpi,
            "tokens": tokens,
            "cost": 0.0,
        })
    return out


def ask_vlm(slug: str, page: int, crop: list, frame: list | None, provider: str | None = None, describe: bool = True) -> dict:
    """One vision-model call on one place: with `describe` (the default) its description (DESCRIBE: text, marks, unclear characters,
    kind, neighbours, line, rule, certainty) on a crop that shows the neighbours, else its text alone (PROMPT). {text (the reading in
    dig-a's notation), desc, sure, sec, model, tokens} or {error}."""
    import types
    mode, chosen = _resolve_vlm_provider(provider, describe)
    if mode in ("local_explicit", "local_auto"):
        from .models import diga_bridge
        stub = [{"el": types.SimpleNamespace(ref=lib.Ref(slug, page, "_")), "crop": crop, "frame": frame}]
        if diga_bridge._vlm_server_live():
            try:
                return ask_local_batch(stub, provider=provider)[0]
            except Exception as e:          # noqa: BLE001
                if mode == "local_explicit":
                    raise lib.DigaError(f"local reader '{provider}' failed: {e}") from e
        elif mode == "local_explicit":
            raise lib.DigaError(f"local reader '{provider}' requires a live DigaVLM llama-server")
        chosen = readers.parse_reader("vlm")
    t0 = time.time()
    try:
        image, dpi = crop_jpeg(slug, page, context_box(frame) if (describe and frame) else crop, frame)
        with readers.use(*(chosen or (None, None))):
            got, meta = readers._ask(image, DESCRIBE if describe else PROMPT.format(framed=FRAMED if frame else NO_FRAME), 900 if describe else 400)
        if describe:
            text, desc = as_read(got), {k: got.get(k) for k in ("text", "marks", "unclear", "kind", "left", "right", "above", "below",
                                                                 "on_line", "rule", "sure")}
        else:
            text, desc = got.get("text"), None
            if text is None and isinstance(got.get("rows"), list):        # a bare list came back
                text = " ".join(str(x) for r in got["rows"] for x in (r if isinstance(r, list) else [r]))
        u = meta.get("usage") or {}
        s = _sure(got.get("sure"))
        return {"text": "" if text is None else str(text).strip(), "desc": desc, "sure": None if s is None else s >= SURE,
                "certainty": s, "sec": round(time.time() - t0, 1), "model": meta.get("model"), "family": meta.get("family"), "dpi": dpi,
                "tokens": (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)}
    except Exception as e:         # noqa: BLE001  (a reader that fails is said, never stops the others)
        return {"error": f"{type(e).__name__}: {str(e)[:160]}", "sec": round(time.time() - t0, 1)}


_DEFAULT_ASK_VLM = ask_vlm
VLM_BATCH_SIZE = 6


def _parse_vlm_item(got: dict, describe: bool, meta: dict, dpi: int, sec: float, tokens: int) -> dict:
    if describe:
        text, desc = as_read(got), {k: got.get(k) for k in ("text", "marks", "unclear", "kind", "left", "right", "above", "below",
                                                             "on_line", "rule", "sure")}
    else:
        text, desc = got.get("text"), None
        if text is None and isinstance(got.get("rows"), list):
            text = " ".join(str(x) for r in got["rows"] for x in (r if isinstance(r, list) else [r]))
    s = _sure(got.get("sure"))
    return {"text": "" if text is None else str(text).strip(), "desc": desc, "sure": None if s is None else s >= SURE,
            "certainty": s, "sec": sec, "model": meta.get("model"), "family": meta.get("family"), "dpi": dpi,
            "tokens": tokens}


def _need_dpi(pg, crop: list, frame: list | None) -> int:
    hin = (crop[3] - crop[1]) / 1000 * pg.rect.height / 72
    need = MIN_PX / max(hin, 1e-6)
    if frame:
        need = max(need, CELL_PX / max((frame[3] - frame[1]) / 1000 * pg.rect.height / 72, 1e-6))
    return int(min(MAX_DPI, max(300, need)))


def _encode_crop_jpeg(img, crop: list, frame: list | None) -> bytes:
    from PIL import ImageDraw
    if frame:
        sx, sy = img.width / max(1e-9, crop[2] - crop[0]), img.height / max(1e-9, crop[3] - crop[1])
        r = [(frame[0] - crop[0]) * sx - 2, (frame[1] - crop[1]) * sy - 2, (frame[2] - crop[0]) * sx + 2, (frame[3] - crop[1]) * sy + 2]
        ImageDraw.Draw(img).rectangle([max(0, r[0]), max(0, r[1]), min(img.width - 1, r[2]), min(img.height - 1, r[3])],
                                      outline=(230, 0, 0), width=1)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def ask_vlm_batch(chunk: list[dict], provider: str | None = None, describe: bool = True) -> list[dict]:
    """Read a batch of cell crops in one multi-image VLM request; fall back per cell on missing entries."""
    mode, chosen = _resolve_vlm_provider(provider, describe)
    if mode in ("local_explicit", "local_auto"):
        from .models import diga_bridge
        if diga_bridge._vlm_server_live():
            try:
                return ask_local_batch(chunk, provider=provider)
            except Exception as e:          # noqa: BLE001
                if mode == "local_explicit":
                    raise lib.DigaError(f"local reader '{provider}' failed: {e}") from e
        elif mode == "local_explicit":
            raise lib.DigaError(f"local reader '{provider}' requires a live DigaVLM llama-server")
        chosen = readers.parse_reader("vlm")
    t0 = time.time()
    rendered, dpis = _render_batch_crops(chunk, describe, with_frame=True)
    images = [(f"Crop {idx}:", _encode_crop_jpeg(im, crop, frame)) for idx, (im, crop, frame) in enumerate(rendered, 1)]
    schema = DESCRIBE if describe else PROMPT.format(framed=FRAMED if any(it["frame"] for it in chunk) else NO_FRAME)
    prompt = (f"You are given {len(chunk)} independent crops of a scanned printed table, numbered 1 to {len(chunk)}. "
              "Describe each crop independently using the schema below.\n\n"
              + schema
              + '\n\nAnswer compact JSON ONLY as a single object mapping each crop number string ("1", "2", ...) to its object.')
    cloud_provider = provider or "vlm"
    try:
        with readers.use(*(chosen or (None, None))):
            got, meta = readers._ask_many(images, prompt, (900 if describe else 400) * len(chunk))
    except Exception:          # noqa: BLE001
        return [ask_vlm(it["el"].ref.slug, it["el"].ref.page, it["crop"], it["frame"], cloud_provider, describe) for it in chunk]
    sec = round((time.time() - t0) / max(1, len(chunk)), 1)
    u = meta.get("usage") or {}
    tok_each = ((u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)) // max(1, len(chunk))
    out: list[dict] = []
    for idx, (it, dpi) in enumerate(zip(chunk, dpis), 1):
        entry = got.get(str(idx)) if isinstance(got, dict) else None
        if isinstance(entry, dict) and ("text" in entry or "rows" in entry):
            out.append(_parse_vlm_item(entry, describe, meta, dpi, sec, tok_each))
        else:
            out.append(ask_vlm(it["el"].ref.slug, it["el"].ref.page, it["crop"], it["frame"], cloud_provider, describe))
    return out


def _inside(t: dict, cell) -> bool:
    """Is an OCR word the cell's: its middle within the cell's box, widened a little (a word the crop's padding caught from the
    next column or line is not)."""
    if not cell:
        return True
    b = t["box"]
    w, h = cell[2] - cell[0], cell[3] - cell[1]
    mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return cell[0] - 0.15 * w - 2 <= mx <= cell[2] + 0.15 * w + 2 and cell[1] - 0.35 * h - 1 <= my <= cell[3] + 0.35 * h + 1


def ask_ocr(slug: str, page: int, crops: list[list], reader=None, cells: list | None = None) -> tuple[list[dict], dict]:
    """The local OCR on each crop of one page (PP-OCRv5 under the GPU lock, RapidOCR on the CPU): per crop {engine: text read},
    the words of the cell (`cells`: each crop's cell box) joined left to right; and {sec, failed}."""
    own = reader is None
    reader = reader or words.CropReader(slug, page)
    t0 = time.time()
    try:
        got = reader.read(crops, white=0.3)
    finally:
        if own:
            reader.close()
    out = []
    for i, g in enumerate(got):
        o = {}
        for en, toks in g.items():
            cell = cells[i] if cells else None
            # an engine gives a line of words as one token ('221.8260277 4.589870'): cut into words, keep the cell's
            toks = sorted([t for t in words._split(toks) if _inside(t, cell)], key=lambda t: (round(t["box"][1] / 8), t["box"][0]))
            o[en] = " ".join(str(t["text"]).strip() for t in toks if str(t["text"]).strip())
        out.append(o)
    return out, {"sec": round(time.time() - t0, 1), "failed": dict(reader.failed)}


_DEFAULT_ASK_OCR = ask_ocr


# ---- the arithmetic ----------------------------------------------------------------------------------------------------------------

def _failures(st: dict, fmt, tol) -> int:
    """How many places of the table's own arithmetic fail: sums down and across, printed percentages, rates (as dig-a check)."""
    n = sum(len(r.get("bad") or []) for r in checks.table_sums(st, fmt, tol))
    try:
        n += sum(len(r.get("bad") or []) for r in checks.percent_relations(st, fmt))
    except Exception:      # noqa: BLE001
        pass
    try:
        n += sum(len(r.get("bad") or []) for r in checks.rate_relations(st, fmt))
    except Exception:      # noqa: BLE001
        pass
    return n


HELD = "?"     # the key under which arithmetic() keeps the failures with the cell taken out (held: no sum through it is checked)


def arithmetic(st: dict, row: str, col: str, values: list[str], fmt, tol=None) -> dict:
    """The table's failing places with each value in the cell, and under HELD with the cell held (a held cell takes the sums
    through it out of the check): a value failing more places than HELD sits in a sum that does not close. Values held with '?' are
    not tried. {value: failures}; empty when the cell is no figure of a table."""
    out = {}
    if st.get("kind") != "table" or row not in st["rows"]:
        return out

    def fails(v):
        rows = dict(st["rows"])
        rows[row] = {**rows[row], col: v}
        try:
            return _failures({**st, "rows": rows}, fmt, tol)
        except Exception:      # noqa: BLE001
            return None
    for v in values:
        if v in out or "?" in str(v) or checks.number(str(v), fmt) is None:
            continue
        n = fails(v)
        if n is not None:
            out[v] = n
    if out:
        n = fails("1?")
        if n is not None:
            out[HELD] = n
    return out


# ---- one cell, judged ----------------------------------------------------------------------------------------------------------------

def _holds_mark(stored: str, mark: str, apart: str | None) -> bool:
    """Does the stored value (or what the reading held apart for the cell, `apart`) carry this mark printed beside the figure?"""
    core = re.sub(r"[\s()]", "", mark)
    if not core:
        return True
    s = str(stored or "")
    held = " ".join(re.findall(r"\[([^\[\]]*)\]", s)) + " " + str(apart or "")
    if core in re.sub(r"[\s()]", "", held):
        return True
    if re.search(r"\d", core):          # a key of digits: written as a key ('2) 8.1', 'Inde 14)'), never inside the figure's digits
        return pin.lead_key(s) == re.sub(r"\D", "", core) or bool(re.search(rf"(?<!\d){re.escape(core)}\)", s.replace(" ", "")))
    return core in s


def described(stored: str, desc: dict | None, differs: bool, apart: str | None = None) -> list[str]:
    """What a description says that sends the agent to look, beyond its text: a mark beside the figure the stored value does not
    carry (or one it carries that the reader does not see), characters the reader is unsure of with what they could be, a hand or
    a stamp rather than print, a figure off its line or crossed by a rule, a reading less sure than SURE, and, where the reading
    differs, a stored value that is what the neighbouring line prints (a figure slid from there)."""
    if not desc:
        return []
    why = []
    ms = _marks_of(desc)
    loose = [m for m in ms if not _holds_mark(stored, m["text"], apart)]
    if loose:
        why.append("printed beside the figure and not in the stored value: " + ", ".join(
            f"{m['text']!r} ({'raised, ' if m['raised'] else ''}{m['side']})" for m in loose))
    has_key = bool(pin.lead_key(stored) or re.search(r"\[[^\[\]]+\]", str(stored or "")))
    if has_key and not ms:
        why.append("the stored value holds a key or a mark the reader does not see beside the figure")
    un = [u for u in desc.get("unclear") or [] if isinstance(u, dict)]
    if un:
        why.append("unclear: " + ", ".join(
            f"character {u.get('at')} could be {'/'.join(map(str, u.get('could_be') or [])) or '?'} ({u.get('why') or 'no reason given'})" for u in un))
    kind = str(desc.get("kind") or "print").lower()
    if kind not in ("print", "printed"):
        why.append(f"not print: {kind}")
    if desc.get("on_line") is False:
        why.append("the figure sits off its line")
    if desc.get("rule") is True:
        why.append("a rule crosses the figure")
    s = _sure(desc.get("sure"))
    if s is not None and s < SURE:
        why.append(f"the reader's certainty is {s:g}")
    if differs:
        sk = key(stored)
        for side in ("above", "below"):
            if sk and sk not in ("-", "") and key(desc.get(side)) == sk:
                why.append(f"the stored value is what the line {side} prints ({desc.get(side)!r}): slid?")
    return why


def judge(stored: str, vlm: dict | None, ocr: dict | None, sums: dict, own_box: bool = True, fmt=None,
          lookalikes: dict | None = None, slot: bool = False, apart: str | None = None) -> tuple[str, str]:
    """('agree' | 'look', why) for one cell from what the two families read and the arithmetic.

    agree: the vision model and the local OCR (either engine) read the stored figure (digits, points and commas in place, sign:
    `agrees`), no reading of either family reads other digits
    than the stored ones except an OCR engine that read nothing, no value read closes more of the table's arithmetic than the
    stored one, the figure holds no digit the book's own corrections often found misread (`lookalikes`), and a figure is placed by
    its own word, not only by its slot in the pin's grid (`slot`: a slot can sit on the next line, and a figure slid from that line
    is then read back as if it were this cell's: IIA 1938-39 p389, FAO 1949 p27). Everything else is a look, said why."""
    sk = key(stored)
    v = None if not vlm or vlm.get("error") else vlm.get("text")
    o = {en: t for en, t in (ocr or {}).items() if isinstance(t, str)}
    def rk(t):      # the stored key when the reading prints the stored figure, marks and sign included; else what sets it apart
        if agrees(stored, t, fmt):
            return sk
        return "marks:" + shape(t) if same(stored, t, fmt) else key(t)
    vk = None if v is None else rk(v)
    ok = {en: rk(t) for en, t in o.items()}
    why = []
    if not own_box:
        return "look", "the cell has no box of its own: the readers cannot be pointed at it"
    if "?" in sk:
        why.append("the stored value is held (?)")
    if vk is None:
        why.append("the vision model gave no answer")
    elif vk != sk:
        why.append(f"the vision model reads {v!r}")
    elif vlm.get("sure") is False:
        why.append("the vision model is not sure")
    hits = [en for en, k in ok.items() if k == sk]
    others = {en: o[en] for en, k in ok.items() if k != sk and k != ""}
    if others:
        why.append("the OCR reads " + ", ".join(f"{t!r} ({en})" for en, t in others.items()))
    if not hits and sk not in ("", "-"):
        why.append("the OCR reads nothing there" if not others else "no OCR engine reads the stored digits")
    if any(str(k).startswith("marks:") for k in [vk, *ok.values()]):
        why.append("the digits agree but a point, a comma, their place or the sign differs from the stored value")
    if sums and stored in sums:
        tried = {x: n for x, n in sums.items() if x != HELD}
        best = min(tried.values())
        if sums[stored] > best:
            better = [x for x, n in tried.items() if n == best]
            why.append(f"the arithmetic favours {', '.join(repr(x) for x in better)} ({best} failing against {sums[stored]} as stored)")
        elif HELD in sums and sums[stored] > sums[HELD]:
            why.append(f"a sum through this cell does not close as stored ({sums[stored] - sums[HELD]} failing places)")
    why += described(stored, (vlm or {}).get("desc"), vk is not None and vk != sk, apart)
    if slot and re.search(r"\d", sk) and not why:
        why.append("the figure has no word of its own on the page, only its slot in the grid (which can sit on the next line): look")
    risky = [d for d in dict.fromkeys(sk) if d in (lookalikes or {})]
    if risky and not why:
        why.append("the book's own corrections often found " + ", ".join(
            f"a {d} misread (" + ", ".join(f"{d}→{to} {n}" for to, n in lookalikes[d][:2]) + ")" for d in risky)
            + " where the readers agreed: look at that digit")
    if why:
        return "look", "; ".join(why)
    said = "both families read the stored figure" + (", and the arithmetic does not favour another" if sums else "")
    reads = [t for t in [v, *(t for en, t in o.items() if ok.get(en) == sk)] if t]
    ins = [stand_in(stored, t, fmt) for t in reads]
    if reads and all(x is not None for x in ins):       # no reader gave the book's mark itself: its digits agree, the mark is unconfirmed
        gave = sorted({x for x in ins if x})
        said = ("digits agree; the reader gave " + (" or ".join(repr(x) for x in gave) if gave else "nothing")
                + " where the book prints its mark (not confirmed)" + (", and the arithmetic does not favour another" if sums else ""))
    return "agree", said


LOOKALIKE_MIN = 20        # a digit is the book's look-alike when its corrections replaced it this many times or more …
LOOKALIKE_SHARE = 0.2    # … and that is at least this share of the book's one-digit corrections


_NON_FIGURE_ELS = {"head", "footnotes", "text", "build", "contents", "marks"}
_ALPHA_OR_KEY = re.compile(r"[A-Za-zÀ-ɏ^]")


def _lookalikes_raw(slug: str) -> tuple[dict[str, list[tuple[str, int]]], int]:
    from collections import Counter, defaultdict
    from .element import all_elements
    subs: dict = defaultdict(Counter)
    total = 0
    for el in all_elements(slug):
        if el.ref.element in _NON_FIGURE_ELS:
            continue
        try:
            st = el.state()
            if st.get("kind") != "table":
                continue
        except Exception:      # noqa: BLE001
            continue
        for e in el.events():
            if e.get("event") != "correct" or e.get("marking_only"):
                continue
            raw_b, raw_a = str(e.get("before") or ""), str(e.get("after") or "")
            if _ALPHA_OR_KEY.search(raw_b) or _ALPHA_OR_KEY.search(raw_a):
                continue
            a, z = re.sub(r"[^\d?]", "", raw_b), re.sub(r"[^\d?]", "", raw_a)
            if "?" in a or "?" in z or len(a) != len(z) or a == z or not a:
                continue
            diff = [(p, q) for p, q in zip(a, z) if p != q]
            if len(diff) == 1:
                subs[diff[0][0]][diff[0][1]] += 1
                total += 1
    return {d: c.most_common() for d, c in subs.items()}, total


def lookalikes(slug: str) -> dict:
    """The digits this book's readers misread most, from its own corrections: every `correct` event on a figure that changed
    exactly one digit (no '?'), counted by the digit replaced. {digit: [(replaced by, times), …]} for the digits replaced at least
    LOOKALIKE_MIN times and in at least LOOKALIKE_SHARE of them."""
    from . import track as T
    subs, total = T.cached(slug, "lookalikes", (), lambda: _lookalikes_raw(slug))
    out = {}
    for d, pairs in subs.items():
        n = sum(cnt for _, cnt in pairs)
        if n >= LOOKALIKE_MIN and total and n / total >= LOOKALIKE_SHARE:
            out[d] = [tuple(p) for p in pairs]
    return out


def _moved_out(el: Element, st: dict, row: str, col: str) -> str | None:
    """The footnote key the reading held apart from this cell's figure (its method's footnote_keys_moved_out), or None."""
    try:
        mo = (el.reading(st["base"]).get("method") or {}).get("footnote_keys_moved_out") or {}
    except Exception:      # noqa: BLE001
        return None
    k = (mo.get(row) or {}).get(col)
    try:          # c034: a key set with `dig-a key` (key_edits) is set aside too, not only the base reading's
        k = el.keys(st).get((row, col))          # (a key taken back with `dig-a key` is gone)
    except Exception:      # noqa: BLE001
        pass
    return str(k) if k else None


def crossread(cells: list[tuple[Element, str, str]], provider: str | None = None, ocr: bool = True, vlm: bool = True,
              frame: bool = True, states: dict | None = None, parallel: int = 8, say=None, describe: bool = True,
              ocr_given: dict | None = None) -> list[dict]:
    """Read each (element, row, col) with both families and judge it. `describe`: the vision model describes the place (DESCRIBE),
    else reads its text (PROMPT). `states`: {(element ref, row, col): state} to judge against a state other than the current one (the
    measurement: the content as it stood before a correction); the cell's box is the current pin's. `ocr_given`: {cell ref: OCR
    readings} already made (the measurement reuses them)."""
    t0 = time.time()
    if vlm:
        _resolve_vlm_provider(provider, describe)
    items = []
    fmts: dict = {}
    looks: dict = {}
    el_states: dict = {}
    el_sides: dict = {}
    for el, row, col in cells:
        er = str(el.ref)
        if er not in el_states:
            el_states[er] = el.state()
            el_sides[er] = pin.load(el, el_states[er])
        st_now, side = el_states[er], el_sides[er]
        st = (states or {}).get((er, row, col)) or st_now
        box, how = cell_box(el, st_now, row, col, side)
        stored = str(st["rows"].get(row, {}).get(col) or "") if row in st["rows"] else None
        tok = next((c.get("token") for c in (side or {}).get("cells") or [] if c["row"] == row and c["col"] == col), None) if side else None
        grid = how == "its slot in the grid"
        items.append({"el": el, "ref": f"{el.ref}/{row}/{col}", "row": row, "col": col, "stored": stored, "box": box, "how": how,
                      "crop": padded(box, grid) if box else None, "frame": box if (box and frame and (describe or not grid)) else None,
                      "page_ocr": tok, "st": st, "apart": _moved_out(el, st, row, col)})
    for it in items:
        if (ocr_given or {}).get(it["ref"]) is not None:
            it["ocr"] = ocr_given[it["ref"]]

    def _run_vlm():
        todo = [it for it in items if it["crop"]]
        if not todo:
            return
        if ask_vlm is _DEFAULT_ASK_VLM and len(todo) >= 2:
            chunks = [todo[i:i + VLM_BATCH_SIZE] for i in range(0, len(todo), VLM_BATCH_SIZE)]
            with cf.ThreadPoolExecutor(max_workers=max(1, min(parallel, len(chunks)))) as ex:
                futs = {ex.submit(ask_vlm_batch, ch, provider, describe): ch for ch in chunks}
                for f in cf.as_completed(futs):
                    for it, res in zip(futs[f], f.result()):
                        it["vlm"] = res
        else:
            with cf.ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
                futs = {ex.submit(ask_vlm, it["el"].ref.slug, it["el"].ref.page, it["crop"], it["frame"], provider, describe): it for it in todo}
                for f in cf.as_completed(futs):
                    futs[f]["vlm"] = f.result()

    def _run_ocr():
        by_page: dict = {}
        for it in items:
            if it["crop"] and it.get("ocr") is None:
                by_page.setdefault((it["el"].ref.slug, it["el"].ref.page), []).append(it)
        shared_worker = None
        reuse = ask_ocr is _DEFAULT_ASK_OCR and len(by_page) >= 2
        try:
            for (slug, page), its in by_page.items():
                reader = None
                if reuse:
                    reader = words.CropReader(slug, page)
                    if shared_worker is not None:
                        reader.worker = shared_worker
                try:
                    got, meta = ask_ocr(slug, page, [padded(it["box"], True) for it in its], reader=reader, cells=[it["box"] for it in its])
                    if reuse and reader is not None:
                        shared_worker = reader.worker
                        reader.worker = None
                except Exception as e:     # noqa: BLE001
                    got, meta = [{} for _ in its], {"sec": 0, "failed": {"ocr": str(e)[:160]}}
                finally:
                    if reader is not None:
                        reader.close()
                for it, g in zip(its, got):
                    it["ocr"], it["ocr_meta"] = g, meta
                    it["ocr_sec"] = round(meta["sec"] / max(1, len(its)), 2)
        finally:
            if shared_worker is not None:
                shared_worker.close()

    if vlm and ocr:
        with cf.ThreadPoolExecutor(max_workers=2) as ex:
            fv, fo = ex.submit(_run_vlm), ex.submit(_run_ocr)
            fv.result()
            fo.result()
    elif vlm:
        _run_vlm()
    elif ocr:
        _run_ocr()
    for it in items:
        el, st = it["el"], it["st"]
        slug = el.ref.slug
        fmt = fmts.setdefault(slug, numfmt.of(slug))
        if it["stored"] is None:
            it.update(verdict="look", why=f"no row {it['row']} in {el.ref}", sums={}, readings={})
            continue
        vals = [it["stored"]] + [x for x in [(it.get("vlm") or {}).get("text"), *((it.get("ocr") or {}).values())] if x]
        it["sums"] = arithmetic(st, it["row"], it["col"], vals, fmt, lib.source(slug).get("sum_tolerance"))
        try:
            kept = el.readings_of_cell(it["row"], it["col"], st)
        except Exception:      # noqa: BLE001
            kept = {}
        it["readings"] = {r: v for r, v in kept.items() if r != st.get("base")}
        it["verdict"], it["why"] = judge(it["stored"], it.get("vlm"), it.get("ocr"), it["sums"], own_box=bool(it["box"]), fmt=fmt, slot=it["how"] == "its slot in the grid", apart=it.get("apart"),
                                          lookalikes=looks[slug] if slug in looks else looks.setdefault(slug, lookalikes(slug)))
    for it in items:
        it.pop("st", None)
    if say:
        say(f"{len(items)} cells in {time.time() - t0:.0f} s")
    return items


REGION_PROMPT = """This image is a region of a scanned printed page. Write what is printed in it, line by line, exactly as printed
(letters, digits, marks and spacing of figures as printed; do not correct, complete or reformat). A character you cannot make out is
'?'. Answer JSON only: {"lines": ["...", "..."], "sure": true or false}."""


def _fold(s: str) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def region(slug: str, page: int, box: list, provider: str | None = None, ocr: bool = True) -> dict:
    """A region (a heading, a note, a label, a line of figures) read by both families as text: {vlm: [lines], ocr: {engine: text},
    agree: the vision model's text and an OCR engine's are the same characters, spaces aside}."""
    chosen = readers.parse_reader(provider or "vlm")
    if chosen is None:
        raise lib.DigaError(f"crossread --box requires a vision-model provider (vlm or vlm:PROVIDER), not '{provider}'")
    t0 = time.time()
    out: dict = {"box": box}
    try:
        image, dpi = pdf.jpeg_under(lib.blob(slug), page, box)
        with readers.use(*chosen):
            got, meta = readers._ask(image, REGION_PROMPT, 4000)
        out["vlm"] = {"lines": [str(x) for x in got.get("lines") or []], "sure": got.get("sure"), "model": meta.get("model")}
    except Exception as e:         # noqa: BLE001
        out["vlm"] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
    if ocr:
        try:
            reader = words.CropReader(slug, page)
            try:
                got = reader.read([box], white=0.1)[0]
            finally:
                reader.close()
            out["ocr"] = {en: " ".join(t["text"] for t in sorted(toks, key=lambda t: (round(t["box"][1] / 8), t["box"][0]))) for en, toks in got.items()}
        except Exception as e:     # noqa: BLE001
            out["ocr"] = {"error": str(e)[:160]}
    v = _fold(" ".join((out.get("vlm") or {}).get("lines") or []))
    out["agree"] = bool(v) and any(_fold(t) == v for en, t in (out.get("ocr") or {}).items() if en != "error")
    out["sec"] = round(time.time() - t0, 1)
    return out


def line(it: dict) -> str:
    """One cell's result as one or two lines of text."""
    v = it.get("vlm") or {}
    o = it.get("ocr") or {}
    parts = [f"stored {it['stored']!r}"]
    if v:
        parts.append(f"vlm {v['text']!r}" + ("?" if v.get("sure") is False else "") if "text" in v else f"vlm failed ({v.get('error', '')[:60]})")
    if o:
        parts.append("ocr " + " ".join(f"{en} {t!r}" for en, t in o.items()))
    if it.get("page_ocr") is not None:
        parts.append(f"page-ocr {it['page_ocr']!r}")
    if it.get("readings"):
        parts.append("kept " + " ".join(f"{r.split('-')[0]} {x!r}" for r, x in list(it["readings"].items())[:3]))
    if it.get("sums"):
        sm = it["sums"]
        parts.append("sums failing: " + ", ".join(f"{x!r} {n}" for x, n in sm.items() if x != HELD)
                     + (f" (without this cell {sm[HELD]})" if HELD in sm else ""))
    head = f"{it['verdict'].upper():5} {it['ref']}"
    return head + "  " + "  ".join(parts) + f"\n      {it['why']}"
