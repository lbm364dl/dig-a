"""R113: which characters of a figure a reader could not make out, from the reader's own certainty: `dig-a unsure`.

Two sources, both only where a reader gives them:
- a local model's probability of each character it wrote, and the others it weighed (PaddleOCR-VL 1.6 on a crop of the cell, its
  HF copy run with transformers: workers/vl_chars.py). Digits are one token each, so a digit's probability is the model's own.
- the page OCR's confidence in the word it read for the cell (PP-OCRv5 or RapidOCR, kept by `dig-a pin` as the cell's `conf`).

Only what would change the figure counts: another digit, or a mark in a digit's place. Whether a thousands gap is written is not a
doubt about the figure (it was most of the model's hesitation on right cells: '2.111 748' with 7 at 46% for the gap).

What it says is where to look, never what to write: a cell it names is reread on a smaller crop and then looked at (R112's order).
Measured on 492 figure cells of 14 books (docs/readers.md "Characters a reader could not make out").
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import lib

AT_LEAST = 0.10        # the other characters the model weighed at one place add up to this much: the place is unsure
WORD_CONF = 0.80       # the page OCR's confidence in the cell's word under this: unsure (under 0.90 it flagged 13% of right cells)
READER = "PaddleOCR-VL"
MODEL_DIR = "~/.paddlex/official_models/PaddleOCR-VL-1.6"
PROMPT = "OCR:"
# interpreters with torch and transformers >= 5, first found (FOLIO_CHARS_PYTHON first): the venv HunyuanOCR runs in on the GPU machine
PYTHONS = ("~/hunyuan-venv/bin/python",)
WORKER = Path(__file__).parent / "workers" / "vl_chars.py"
MIN_PX, MAX_DPI = 110, 1200     # a crop at least this many pixels high (a digit about 40 px), as the crops of `crossread`

ORD = {1: "first", 2: "second", 3: "third"}
DIGIT = re.compile(r"\d")


# ---- what is unsure -----------------------------------------------------------------------------------------------------------------

def changes(chosen: str, alt: str, nxt: str = "") -> bool:
    """Would writing `alt` where the model wrote `chosen` change the figure's digits? Another digit, or a mark in a digit's place, does.
    A gap before the same digit, or the next digit written without the gap ('2.111 748': ' ' or '7'), does not."""
    a, c = alt.strip(), chosen.strip()
    if a == c:
        return False
    if DIGIT.search(c):
        return a != ""
    if a and a.isdigit():
        return a != nxt.strip()[:1]
    return False


def places(tokens: list, at_least: float = AT_LEAST) -> list[dict]:
    """The places of a reading where the characters the model weighed instead (those that would change the figure) add up to
    `at_least`: [{at (character offset in the text), char, p, alts [(char, p)], doubt, digit (its number among the digits, 1-based,
    or None), digits_before}], least sure first."""
    out, at, nd = [], 0, 0
    for i, (t, p, alts) in enumerate(tokens):
        nxt = tokens[i + 1][0] if i + 1 < len(tokens) else ""
        other = [(a, q) for a, q in alts if changes(t, a, nxt)]
        d = sum(q for _, q in other)
        isd = bool(DIGIT.fullmatch(t.strip() or "x"))
        if d >= at_least:
            out.append({"at": at, "char": t, "p": p, "alts": other, "doubt": round(d, 4), "digit": nd + 1 if isd else None,
                        "digits_before": nd})
        nd += len(DIGIT.findall(t))
        at += len(t)
    for x in out:
        x["digits"] = nd
    return sorted(out, key=lambda x: -x["doubt"])


def _nth(n: int, of: int) -> str:
    if n == of and of > 1:
        return "the last digit"
    if of == 1:
        return "the digit"
    return f"the {ORD.get(n, f'{n}th')} digit"


def _ch(c: str) -> str:
    if c == "</s>":
        return "nothing more"         # the model weighed ending the figure there
    c = c.strip()
    return c if DIGIT.fullmatch(c or "x") else f"'{c}'" if c else "a gap"


def where(pl: dict) -> str:
    """A place in words: 'the last digit 6', 'the third digit 5', ''.' after the second digit'."""
    if pl["digit"]:
        return f"{_nth(pl['digit'], pl['digits'])} {pl['char'].strip()}"
    n = pl["digits_before"]
    at = "before the first digit" if n == 0 else "after the last digit" if n == pl["digits"] else f"after {_nth(n, pl['digits'])[4:]}"
    return f"{_ch(pl['char'])} {at}"


def say(text: str, pls: list[dict], reader: str = READER) -> str:
    """One line: "PaddleOCR-VL read '1 945 159': the fifth digit 5 at 83%, 3 at 16%"."""
    parts = []
    for pl in pls[:3]:
        alts = ", ".join(f"{_ch(a)} at {q:.0%}" for a, q in pl["alts"][:2] if q >= 0.01)
        parts.append(f"{where(pl)} at {pl['p']:.0%}, {alts}")
    return f"{reader} read '{text}': " + "; ".join(parts)


def word_says(cell: dict, below: float = WORD_CONF) -> str | None:
    """The page OCR's word for a pinned cell when it was unsure of it, in words; None when it was sure or read nothing."""
    conf, tok = cell.get("conf"), cell.get("token")
    if conf is None or tok is None or conf >= below:
        return None
    eng = "/".join(cell.get("engines") or []) or "the OCR"
    return f"the page OCR ({eng}) read '{tok}' at {conf:.0%}"


# ---- reading crops ------------------------------------------------------------------------------------------------------------------

def python() -> str | None:
    for p in [os.environ.get("FOLIO_CHARS_PYTHON") or os.environ.get("DIGA_CHARS_PYTHON"), *PYTHONS]:
        if p and os.path.exists(os.path.expanduser(p)):
            return os.path.expanduser(p)
    return None


def missing() -> str | None:
    """Why the model cannot run here (one line), or None."""
    if not python():
        return f"no interpreter with torch and transformers >= 5 ({', '.join(PYTHONS)}; or set FOLIO_CHARS_PYTHON)"
    if not Path(os.path.expanduser(os.environ.get("FOLIO_CHARS_MODEL", MODEL_DIR))).is_dir():
        return f"no PaddleOCR-VL weights at {MODEL_DIR} (FOLIO_CHARS_MODEL)"
    return None


def tight(box) -> list:
    """The crop round a cell box: a little room for a digit the box cut off, not enough to take in the next column."""
    w, h = box[2] - box[0], box[3] - box[1]
    px, py = max(2.0, 0.08 * w), max(1.5, 0.15 * h)
    return [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]


def _png(slug: str, page: int, crop: list, path: Path) -> None:
    import pymupdf
    from . import pdf
    with pymupdf.open(lib.blob(slug)) as doc:
        pg = doc[page - 1]
        hin = (crop[3] - crop[1]) / 1000 * pg.rect.height / 72
        dpi = int(min(MAX_DPI, max(300, MIN_PX / max(hin, 1e-6))))
        pg.get_pixmap(dpi=dpi, clip=pdf._clip(pg, crop), colorspace=pymupdf.csGRAY).save(str(path))


def _cache(slug: str, page: int) -> Path:
    return lib.cache_dir(slug) / "chars" / f"p{page:04d}.json"


def read(slug: str, page: int, crops: list[list], say=None) -> list[dict]:
    """PaddleOCR-VL on each crop of one page, under the GPU lock: [{text, tokens}]. Kept in the book's cache by crop and model, so a
    second ask costs nothing."""
    from . import words
    cpath = _cache(slug, page)
    model = os.environ.get("FOLIO_CHARS_MODEL", MODEL_DIR)
    kept = lib.read_json(cpath) or {}
    key = lambda c: f"{model}|{PROMPT}|" + ",".join(f"{x:.1f}" for x in c)
    todo = [c for c in crops if key(c) not in kept]
    if todo:
        gone = missing()
        if gone:
            raise lib.FolioError(f"{READER} cannot run here: {gone}")
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, c in enumerate(todo):
                p = Path(tmp) / f"c{i:04d}.png"
                _png(slug, page, c, p)
                paths.append(str(p))
            with words.gpu_lock(say):
                done = subprocess.run([python(), str(WORKER), model, PROMPT], input=json.dumps(paths), capture_output=True, text=True,
                                      timeout=1800)
        if done.returncode:
            raise lib.FolioError(f"{READER} failed: {done.stderr.strip()[-300:]}")
        got = json.loads(done.stdout[done.stdout.find("["):])
        for c, g in zip(todo, got):
            kept[key(c)] = g
        cpath.parent.mkdir(parents=True, exist_ok=True)
        lib.write_json(cpath, kept)
    return [kept[key(c)] for c in crops]


# ---- cells --------------------------------------------------------------------------------------------------------------------------

def cells(el, which: list[tuple[str, str]] | None = None, model: bool = True, at_least: float = AT_LEAST, below: float = WORD_CONF,
          say_=None) -> list[dict]:
    """Each figure cell of `el` (a digit and no word in it; or the (row, col) in `which`) that has a pinned box: {ref, row, col, stored, box, word (the page
    OCR's line or None), vl {text, tokens} or None, places, says [lines], unsure}. Nothing is written to the book."""
    from . import pin
    st = el.state()
    side = pin.load(el, st)
    if not side or side.get("stale"):
        raise lib.FolioError(f"{el.ref} is not pinned (or its pin is stale): `dig-a pin {el.ref}` first, the cells need their boxes")
    want = set(which) if which else None
    out = []
    for c in side["cells"]:
        r, k = c["row"], c["col"]
        if not c.get("box") or (want is not None and (r, k) not in want):
            continue
        v = str((st["rows"].get(r) or {}).get(k) or "")
        if want is None and (not DIGIT.search(v) or re.search(r"[^\W\d_]{2}", v)):     # a figure, not a label with a key
            continue
        out.append({"ref": f"{el.ref}/{r}/{k}", "row": r, "col": k, "stored": v, "box": c["box"], "word": word_says(c, below),
                    "vl": None, "places": [], "says": []})
    if model and out:
        got = read(el.ref.slug, el.ref.page, [tight(x["box"]) for x in out], say_)
        for x, g in zip(out, got):
            x["vl"] = g
            x["places"] = places(g.get("tokens") or [], at_least)
    for x in out:
        if x["places"]:
            x["says"].append(say(x["vl"]["text"], x["places"]))
        if x["word"]:
            x["says"].append(x["word"])
        x["unsure"] = bool(x["says"])
    return out
