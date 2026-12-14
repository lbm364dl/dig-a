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
import tempfile
from pathlib import Path

from . import lib

AT_LEAST = 0.10        # the other characters the model weighed at one place add up to this much: the place is unsure
WORD_CONF = 0.80       # the page OCR's confidence in the cell's word under this: unsure (under 0.90 it flagged 13% of right cells)
READER = "PaddleOCR-VL"
DIGA_CELL_READER = "DigaCellNet"
MODEL_DIR = "~/.paddlex/official_models/PaddleOCR-VL-1.6"
PROMPT = "OCR:"
# interpreters with torch and transformers >= 5, first found (DIGA_CHARS_PYTHON first): the venv HunyuanOCR runs in on the GPU machine
PYTHONS = ("~/hunyuan-venv/bin/python",)
WORKER = Path(__file__).parent / "workers" / "vl_chars.py"
MIN_PX, MAX_DPI = 110, 1200     # a crop at least this many pixels high (a digit about 40 px), as the crops of `crossread`
CHUNK = 24                      # crops asked for in one request: between two requests the GPU can go to another run (R134)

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
    for p in [os.environ.get("DIGA_CHARS_PYTHON"), *PYTHONS]:
        if p and os.path.exists(os.path.expanduser(p)):
            return os.path.expanduser(p)
    return None


def _paddle_missing() -> str | None:
    if not python():
        return f"no interpreter with torch and transformers >= 5 ({', '.join(PYTHONS)}; or set DIGA_CHARS_PYTHON)"
    if not Path(os.path.expanduser(os.environ.get("DIGA_CHARS_MODEL", MODEL_DIR))).is_dir():
        return f"no PaddleOCR-VL weights at {MODEL_DIR} (DIGA_CHARS_MODEL)"
    return None


def _diga_cell_available() -> bool:
    if os.environ.get("DIGA_CHARCONF_BACKEND", "").strip().lower() == "paddle":
        return False
    try:
        from .models import diga_bridge
        return bool(diga_bridge.is_available("diga-suite:4bit"))
    except Exception:          # noqa: BLE001
        return False


def missing() -> str | None:
    """Why the model cannot run here (one line), or None."""
    if _diga_cell_available():
        return None
    return _paddle_missing()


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
    """PaddleOCR-VL on each crop of one page, on the GPU in this run's turn: [{text, tokens}]. Kept in the book's cache by crop and
    model, so a second ask costs nothing. The crops are asked for CHUNK at a time of one worker (`words.Worker`): the model stays
    loaded from one request to the next while no other run is owed the GPU, and between two requests the GPU goes to a run that is
    (R134; before, one process held the lock for all the page's crops)."""
    from . import words
    cpath = _cache(slug, page)
    model = os.environ.get("DIGA_CHARS_MODEL", MODEL_DIR)
    kept = lib.read_json(cpath) or {}
    key = lambda c: f"{model}|{PROMPT}|" + ",".join(f"{x:.1f}" for x in c)
    todo = [c for c in crops if key(c) not in kept]
    if todo:
        gone = missing()
        if gone:
            raise lib.DigaError(f"{READER} cannot run here: {gone}")
        w = words.Worker([python(), WORKER, model, PROMPT, "--serve"], say=say,
                         device=words.gpu_lock(say, note=f"{READER} on {len(todo)} cells of {slug}/p{page}"))
        got = []
        with tempfile.TemporaryDirectory() as tmp:
            try:
                w.prepare()                 # its imports while the crops are cut
                paths = []
                for i, c in enumerate(todo):
                    p = Path(tmp) / f"c{i:04d}.png"
                    _png(slug, page, c, p)
                    paths.append(str(p))
                for i in range(0, len(paths), CHUNK):
                    try:
                        r = json.loads(w.ask(json.dumps(paths[i:i + CHUNK])) or "{}")
                    except ValueError:
                        r = {}
                    if "readings" not in r:
                        raise lib.DigaError(f"{READER} failed: {str(r.get('error') or 'its worker gave no answer')[:300]}"
                                             + (f" (its worker: {w.died})" if w.died else ""))
                    got += r["readings"]
            finally:
                w.close()
        for c, g in zip(todo, got):
            kept[key(c)] = g
        cpath.parent.mkdir(parents=True, exist_ok=True)
        lib.write_json(cpath, kept)
    return [kept[key(c)] for c in crops]


_paddle_read = read


def _use_diga_cell() -> bool:
    backend = os.environ.get("DIGA_CHARCONF_BACKEND", "").strip().lower()
    if backend == "paddle":
        return False
    if backend != "diga-cell" and read is not _paddle_read:
        return False
    return _diga_cell_available()


def _norm_diga_alt(ch: str) -> str | None:
    s = str(ch)
    if s in ("<EOS>", "</s>"):
        return "</s>"
    if s in ("<PAD>", "<BOS>"):
        return None
    if s == "<UNK>":
        return "?"
    return s


def _diga_cell_reading(info: dict) -> dict:
    """Map one DigaCellNet cell verification entry into charconf's {text, tokens} reading schema."""
    text = str(info.get("diga_cell") if info.get("diga_cell") is not None else info.get("text") or "")
    char_confs = [float(p) for p in (info.get("char_confs") or [])]
    raw_runners = info.get("runner_ups") or []
    tokens = []
    for idx, ch in enumerate(text):
        p = round(char_confs[idx], 4) if idx < len(char_confs) else 1.0
        alts = []
        if idx < len(raw_runners):
            r_item = raw_runners[idx]
            if isinstance(r_item, (list, tuple)) and len(r_item) == 2 and isinstance(r_item[0], str) and isinstance(r_item[1], (int, float)):
                pairs = [r_item]
            elif isinstance(r_item, (list, tuple)):
                pairs = [x for x in r_item if isinstance(x, (list, tuple)) and len(x) == 2 and isinstance(x[0], str) and isinstance(x[1], (int, float))]
            else:
                pairs = []
            for a_raw, q_raw in pairs:
                a = _norm_diga_alt(a_raw)
                q = round(float(q_raw), 4)
                if a is not None and a != ch and q > 0:
                    alts.append([a, q])
        elif not raw_runners and DIGIT.fullmatch(ch) and 1.0 - p >= 0.005:
            alts.append(["?", round(max(0.0, 1.0 - p), 4)])
        tokens.append([ch, p, alts])
    min_cc = info.get("min_char_conf")
    if min_cc is None and char_confs:
        min_cc = min(char_confs)
    conf = info.get("confidence")
    return {
        "text": text,
        "tokens": tokens,
        "reader": DIGA_CELL_READER,
        "diga_cell": text,
        "confidence": round(float(conf), 4) if conf is not None else None,
        "min_char_conf": round(float(min_cc), 4) if min_cc is not None else None,
        "char_confs": [round(p, 4) for p in char_confs],
        "runner_ups": [list(r) if isinstance(r, tuple) else r for r in raw_runners],
    }


def _index_diga_cells(res: dict) -> dict[tuple[str, str], dict]:
    indexed: dict[tuple[str, str], dict] = {}
    raw_cells = (res or {}).get("cells") or {}
    if isinstance(raw_cells, dict):
        for k, info in raw_cells.items():
            if not isinstance(info, dict):
                continue
            r, c = info.get("row"), info.get("col")
            if (not r or not c) and isinstance(k, str) and "/" in k:
                kr, kc = k.split("/", 1)
                r = r or kr
                c = c or kc
            elif (not r or not c) and isinstance(k, tuple) and len(k) == 2:
                r, c = k
            if r and c:
                indexed[(str(r), str(c))] = info
    return indexed


def _pinned_cells(el, which: list[tuple[str, str]] | None = None, below: float = WORD_CONF) -> list[dict]:
    from . import pin
    st = el.state()
    side = pin.load(el, st)
    if not side or side.get("stale"):
        raise lib.DigaError(f"{el.ref} is not pinned (or its pin is stale): `dig-a pin {el.ref}` first, the cells need their boxes")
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
    return out


def _apply_diga_cell(el, out: list[dict], at_least: float = AT_LEAST, *, dpi: int = 300, use_cache: bool = True) -> None:
    from .models import diga_bridge
    res = diga_bridge.verify_cells(el.ref.slug, el.ref.page, el.ref.element, dpi=dpi, use_cache=use_cache)
    cell_map = _index_diga_cells(res)
    for x in out:
        info = cell_map.get((x["row"], x["col"]))
        if info is None:
            continue
        g = _diga_cell_reading(info)
        x["vl"] = g
        x["places"] = places(g.get("tokens") or [], at_least)


def _finalize(out: list[dict], reader: str = READER) -> list[dict]:
    for x in out:
        if x["places"] and x["vl"]:
            x["says"].append(say(x["vl"]["text"], x["places"], reader=x["vl"].get("reader") or reader))
        if x["word"]:
            x["says"].append(x["word"])
        x["unsure"] = bool(x["says"])
    return out


def score_with_diga_cell(
    el,
    which: list[tuple[str, str]] | None = None,
    at_least: float = AT_LEAST,
    below: float = WORD_CONF,
    *,
    dpi: int = 300,
    use_cache: bool = True,
) -> list[dict]:
    """Score pinned figure cells of `el` in one batched DigaCellNet pass via `diga_bridge.verify_cells`,
    returning charconf's exact cell schema."""
    out = _pinned_cells(el, which, below)
    if out:
        _apply_diga_cell(el, out, at_least, dpi=dpi, use_cache=use_cache)
    return _finalize(out, reader=DIGA_CELL_READER)


# ---- cells --------------------------------------------------------------------------------------------------------------------------

def cells(el, which: list[tuple[str, str]] | None = None, model: bool = True, at_least: float = AT_LEAST, below: float = WORD_CONF,
          say_=None) -> list[dict]:
    """Each figure cell of `el` (a digit and no word in it; or the (row, col) in `which`) that has a pinned box: {ref, row, col, stored, box, word (the page
    OCR's line or None), vl {text, tokens} or None, places, says [lines], unsure}. Nothing is written to the book."""
    out = _pinned_cells(el, which, below)
    reader = READER
    if model and out:
        if _use_diga_cell():
            try:
                _apply_diga_cell(el, out, at_least)
                reader = DIGA_CELL_READER
            except (lib.DigaError, FileNotFoundError, OSError):
                if os.environ.get("DIGA_CHARCONF_BACKEND", "").strip().lower() == "diga-cell" or _paddle_missing() is not None:
                    raise
                got = read(el.ref.slug, el.ref.page, [tight(x["box"]) for x in out], say_)
                for x, g in zip(out, got):
                    x["vl"] = g
                    x["places"] = places(g.get("tokens") or [], at_least)
        else:
            got = read(el.ref.slug, el.ref.page, [tight(x["box"]) for x in out], say_)
            for x, g in zip(out, got):
                x["vl"] = g
                x["places"] = places(g.get("tokens") or [], at_least)
    return _finalize(out, reader=reader)
