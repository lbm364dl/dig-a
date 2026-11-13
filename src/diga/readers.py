"""Ways of reading a page. Each returns columns, rows, the method that
produced them (enough to know what to distrust, and to run it again) and any
remarks the reader made."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request

from . import lib, pdf
from .element import table

table_ = table

PROMPT_VERSION = "2026-11-11b"   # b: footnote keys are kept in the cell, then moved out by unmark

RULES = """You are transcribing a printed page for a record that other people will rely on and check against the page.
Write what is printed, not what should have been printed: never compute, complete, correct or translate.
Keep every digit exactly. Write a number's thousands groups without the gap (2 496 -> 2496), and keep a printed decimal mark.
An empty cell is "". A printed dash or dots standing for a value are "-". Something you cannot read is "?".
Footnote keys and marks (1), 2), a), *, **, §) are part of what is printed: keep each one exactly where it stands, in the cell of the figure or label it is printed beside (for example "2) 20.217", "74.761 2)", "Belgique 2)"). They are separated from the figures afterwards; never drop one."""

TABLE = RULES + """
Return only JSON: {"columns": ["..."], "rows": [["...", "..."]], "notes": "..."}.
One array per printed row, top to bottom, every row the same length as "columns". Include total and average rows.
The first column holds the row's printed label. Name the other columns by their printed headings, shortened.
If the table is printed in side-by-side panels that repeat the same headings, read the panels one after another as rows of one table."""

TEXT = RULES + """
Return only JSON: {"lines": ["..."], "notes": "..."} with one string per printed line, top to bottom, in reading order."""


# R53: the reader also writes the printed formatting as markup (docs/markup.md); the plain values are derived from it (markup.plain)
MARKUP_RULES = """
Formatting is part of what is printed. Write every cell and heading with these marks, exactly where the print uses them:
*italic*, **bold**, [text]{.smallcaps} for small capitals, [text]{.spaced} for letter-spaced text, ^text^ for raised (superscript) text, ~text~ for lowered (subscript) text, and $...$ for a mathematical formula (LaTeX).
A footnote key printed raised is a superscript, as printed: ^(1)^, ^1)^, ^*^. A key printed on the line stays plain: 2) 20.217.
Mark only what differs from the table's ordinary type; a cell in ordinary type has no marks. A whole cell in italics is wrapped whole: *1251*, *Outer Provinces*.
Never use other Markdown (no headings, links or code); a printed * or ^ that is not formatting is written as printed."""
# R53 trial (2026-11-13): values not worse (Indisch 15 vs 14 of 1202 wrong, noise 44; French p155 12 vs 12 of 193), formatting kept
# 211 of 223 marks right; so vlm reads ask for markup unless FOLIO_MARKUP=0 (docs/markup.md)
MARKUP = os.environ.get("FOLIO_MARKUP", "1").strip() not in ("0", "no", "off", "false")


class markup_on:
    """`with markup_on(True):` vlm reads in the block ask for markup (R53 trial arm)."""
    def __init__(self, on: bool):
        self.on = on

    def __enter__(self):
        global MARKUP
        self.old, MARKUP = MARKUP, self.on or MARKUP

    def __exit__(self, *exc):
        global MARKUP
        MARKUP = self.old


def demark(names: list | None, body: list[list]) -> tuple[list | None, list[list], list[str | None] | None, list[dict]]:
    """A marked answer split into plain names and rows (what sums and checks read) and the marked text where it differs:
    (names, rows, marked names or None, [{column index: marked}] per row)."""
    from . import markup as M
    mnames = None
    if names:
        mnames = [str(n) if M.has_markup(str(n)) else None for n in names]
        names = [M.plain(str(n)) for n in names]
        mnames = mnames if any(mnames) else None
    rows, marked = [], []
    for r in body:
        pr, mr = [], {}
        for j, v in enumerate(r):
            v = "" if v is None else str(v)
            p = M.plain(v)
            pr.append(p)
            if p != v:
                mr[j] = v.strip()
        rows.append(pr)
        marked.append(mr)
    return names, rows, mnames, marked


def markup_version() -> str:
    from . import markup as M
    return M.VERSION


def attach_marked(cols: list[dict], rows: list[dict], mnames: list | None, marked: list[dict]) -> None:
    """Put the marked text beside the plain cells: a column's `marked` name, a row's `marked` {column id: text} (only where the print
    is formatted). Rows and columns are in the order `table` made them."""
    for j, c in enumerate(cols):
        if mnames and j < len(mnames) and mnames[j]:
            c["marked"] = mnames[j]
    for r, mr in zip(rows, marked):
        got = {cols[j]["id"]: v for j, v in mr.items() if j < len(cols)}
        if got:
            r["marked"] = got


def textlayer(slug: str, page: int, box=None):
    ls = pdf.lines(lib.blob(slug), page, box)
    cols = [{"id": "text", "name": "text"}]
    rows = [{"id": f"l{i + 1:03d}", "cells": {"text": l["text"]}, "box": l["box"]} for i, l in enumerate(ls)]
    return cols, rows, {"reader": "textlayer", "model": None, "note": "the text embedded in the PDF, as its maker's OCR left it"}, None


def _key() -> str:
    for name in ("FOLIO_VLM_KEY", "CSIC_LLM_API_KEY", "CSIC_API_KEY", "ANTHROPIC_API_KEY"):
        if os.environ.get(name):
            return os.environ[name]
    raise lib.FolioError("no model key in the environment (FOLIO_VLM_KEY)")


def degenerate(cols, rows, nlines: int | None = None) -> str | None:
    """Why a model answer for a table is not a reading, or None. Two shapes, both measured on every first vlm reading in the library
    (818): a page read as one character per cell (French p69 2715 cells, 100% single characters; the real tables stay under 0.80 even
    with vertical heads, Indisch t41), and a row count several times what the page's text layer or OCR has lines (5 French pages at
    5.1-6.8 times; the largest real reading is 2.75 times, and most stay under 1.5)."""
    filled = [v for r in rows for c in cols if (v := (r["cells"].get(c["id"]) or "").strip())]
    if len(filled) >= 200 and sum(len(v) == 1 for v in filled) >= 0.95 * len(filled):
        return f"{len(filled)} cells and {sum(len(v) == 1 for v in filled)} of them one character"
    if nlines and nlines >= 15 and len(rows) >= 100 and len(rows) > 4 * nlines:
        return f"{len(rows)} rows where the page has about {nlines} printed lines"
    return None


class Unusable(lib.FolioError):
    """An answer that came back but cannot be used (not JSON, no rows, degenerate): worth one more ask."""


def vlm(slug: str, page: int, kind: str, box=None, hint: str | None = None, rotate: float = 0):
    """Read a region; an unusable answer is asked again once before failing (French c070-c076: agents re-ran `read` by hand)."""
    try:
        return _vlm(slug, page, kind, box, hint, rotate)
    except Unusable as e:
        print(f"  {e}; asking once more", file=sys.stderr, flush=True)
        return _vlm(slug, page, kind, box, hint, rotate)


def _vlm(slug: str, page: int, kind: str, box=None, hint: str | None = None, rotate: float = 0):
    image, dpi = pdf.jpeg_under(lib.blob(slug), page, box, rotate=rotate)
    prompt = TABLE if kind == "table" else TEXT
    notes = lib.source_dir(slug) / "notes.md"
    if notes.exists() and notes.read_text().strip():
        prompt += "\n\nWhat earlier readers learned about this book:\n" + notes.read_text()[:6000]
    markup = MARKUP
    if markup:
        prompt = prompt.replace(RULES, RULES + MARKUP_RULES, 1)
    if hint:
        prompt += "\n\nFor this page: " + hint
    got, meta = _ask(image, prompt)
    marks, ragged, mnames, marked = {}, {}, None, None
    if kind == "table":
        if not got.get("rows"):          # an empty answer: say so instead of crashing (French p181 right)
            raise Unusable("the model returned no rows for this region: check the box (`dig-a view … --ys`), or type the table from crops")
        names = got.get("columns") or ["label"] + [f"c{i:02d}" for i in range(1, max(len(r) for r in got["rows"]))]
        ragged = {f"r{i + 1:03d}": len(r) for i, r in enumerate(got["rows"]) if len(r) != len(names)}
        body = got["rows"]
        if markup:
            names, body, mnames, marked = demark(names, body)
        cols, rows = table(names, body)
        try:
            lines = pdf.page_lines(slug, page, box)
        except Exception:
            lines = None
        why = degenerate(cols, rows, len(lines) if lines else None)
        if why:
            raise Unusable(f"the reading is degenerate ({why}) and was not stored: narrow the box (`dig-a view … --ys`), read the table in bands, or type it")
        marks = unmark(cols, rows)
    else:
        body = [[l] for l in got["lines"]]
        if markup:
            _n, body, _m, marked = demark(None, body)
        cols, rows = table(["text"], body, prefix="l")
    if marked:
        attach_marked(cols, rows, mnames, marked)
    method = {"reader": "vlm", **meta, "prompt_version": PROMPT_VERSION, "dpi": dpi, "hint": hint, **({"rotate": rotate} if rotate else {}),
              **({"markup": markup_version()} if markup else {})}
    if ragged:
        # rows that came back shorter or longer than the column list are padded or cut by `table`: a dropped last cell would
        # otherwise vanish into a blank (Indisch c009); dig-a read says so and dig-a check raises a doubt on each short row
        method["ragged_rows"] = ragged
        method["columns_declared"] = len(names)
    if marks:
        method["footnote_keys_moved_out"] = marks     # {row: {column: key}}: what stood beside the figure
    return cols, rows, method, got.get("notes") or None


_KEY = r"(?:\(?[0-9a-z]{1,2}\)|[¹²³⁴⁵⁶⁷⁸⁹]+\)?|\*+\)?|†+\)?|§\)?)"
_FIGURE = r"\(?-?\d+(?:[., \u2009\u00a0]\d{3})*(?:[.,]\d{1,2})?\)?|-|—|\.\.\."


def unmark(cols: list[dict], rows: list[dict]) -> dict:
    """Take footnote keys off figures. A reader is told to leave them out and
    often does not ('74.761 2)', 'a 71 159'). Where a cell is a figure with a
    key before or after it, the figure stays and the key is returned apart, so
    nothing printed is lost and no one has to correct it by hand."""
    out: dict = {}
    for r in rows:
        for c in cols[1:]:
            got = split_key(r["cells"].get(c["id"]) or "")
            if got:
                r["cells"][c["id"]] = got[0]
                out.setdefault(r["id"], {})[c["id"]] = got[1]
    return out


_SPLIT = re.compile(rf"^\s*(?:(?P<a>{_KEY}|[a-z])\s*)?(?P<fig>{_FIGURE})\s*(?P<b>{_KEY})?\s*$")


def split_key(v: str) -> tuple[str, str] | None:
    """A figure with a footnote key before or after it: (figure, key), else None ('2) 20.217' -> ('20.217', '2)'))."""
    m = _SPLIT.match(v or "")
    if m and (m.group("a") or m.group("b")) and m.group("fig") != v.strip():
        return m.group("fig").strip(), " ".join(k for k in (m.group("a"), m.group("b")) if k)
    return None


SKIM = """Look at this page of a scanned book and return only JSON:
{"kind": "title" | "contents" | "index" | "text" | "table" | "blank" | "plate" | "other",
 "printed_page": the page number printed on the page, exactly as printed (arabic or roman numerals), or null if none is printed,
 "heading": the running head, chapter heading or table title, in the page's own words, at most 15 words, or null}
"contents" is a table of contents or list of tables; "index" is an alphabetical index. Do not guess a page number that is not printed."""


RETRY_WAITS = (15, 45, 90)     # seconds before each retry when the shared service is busy (429) or failing (5xx)


class ServiceBusy(lib.FolioError):
    """The model service did not answer within the wall-time limit set by `DEADLINE` (a benchmark must not block a step)."""


class ServiceFailing(lib.FolioError):
    """The model service kept answering with errors (429, 5xx, no answer) after every retry."""


DEADLINE = None     # time.monotonic() value after which _post gives up with ServiceBusy; None = no limit


def _post(req) -> dict:
    """POST to the model service; a 429 or 5xx answer, a dropped connection or a timeout is retried after 15, 45 and 90 s before
    failing (French dev-160-161: parallel reads failed on 429 and the halves had to be typed). Every failure ends as a FolioError
    that says what happened, never a bare traceback."""
    import time
    for attempt in range(len(RETRY_WAITS) + 1):
        left = None if DEADLINE is None else DEADLINE - time.monotonic()
        if left is not None and left <= 0:
            raise ServiceBusy("the model service is busy: the wall-time limit is used up")
        try:
            with urllib.request.urlopen(req, timeout=600 if left is None else max(5, min(600, left))) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if (e.code == 429 or 500 <= e.code < 600) and attempt < len(RETRY_WAITS):
                wait, why = RETRY_WAITS[attempt], f"answered {e.code}"
            else:
                raise ServiceFailing(f"the model service answered {e.code}" + (f" after {attempt} retries" if attempt else "")
                                     + f": {e.read()[:300].decode(errors='replace')}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:      # no answer at all: busy, dropped, timed out
            if attempt < len(RETRY_WAITS):
                wait, why = RETRY_WAITS[attempt], f"did not answer ({type(e).__name__}: {getattr(e, 'reason', e)})"
            else:
                raise ServiceFailing(f"the model service did not answer after {attempt} retries ({type(e).__name__}: {getattr(e, 'reason', e)}): "
                                     "check the network (and FOLIO_VLM_URL), or read again later")
        if DEADLINE is not None and time.monotonic() + wait > DEADLINE:
            raise ServiceBusy(f"the model service {why} and the wall-time limit is used up")
        print(f"  the model service {why}; retrying in {wait} s ({attempt + 1} of {len(RETRY_WAITS)})", file=sys.stderr, flush=True)
        time.sleep(wait)


def _ask(image: bytes, prompt: str, max_tokens: int = 16000) -> tuple[dict, dict]:
    url = os.environ.get("FOLIO_VLM_URL", "https://llm.iiia.es/v1/messages")
    model = os.environ.get("FOLIO_VLM_MODEL", "default/llm")
    body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(image).decode()}},
        {"type": "text", "text": prompt}]}]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "authorization": f"Bearer {_key()}", "x-api-key": _key(), "anthropic-version": "2023-06-01"})
    out = _post(req)
    text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    a, b = text.find("{"), text.rfind("}")
    bare = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    if bare.startswith("["):        # the model sometimes answers with the rows alone, as a bare list
        try:
            rows = json.loads(bare)
            if rows and all(isinstance(r, list) for r in rows):
                return {"columns": None, "rows": rows, "notes": "the reader returned rows without column names"}, {
                    "model": out.get("model", model), "requested_model": model, "service": url, "usage": out.get("usage")}
        except ValueError:
            pass
    try:
        got = json.loads(text[a:b + 1])
    except ValueError:
        import re
        # a common slip: the list of rows opened with one bracket instead of two
        mended = re.sub(r'("(?:rows)"\s*:\s*)\[(?!\s*\[)', r"\1[[", text[a:b + 1])
        # R53: a markup answer may escape a printed mark the Markdown way ('\*', '\^', '\$'), which is no JSON escape: keep the backslash
        mended = re.sub(r'\\(?=[^"\\/bfnrtu])', r"\\\\", mended)
        try:
            got = json.loads(mended)
        except ValueError:
            raise Unusable(f"the model did not return JSON (stop: {out.get('stop_reason')}): {text[:300]!r}")
    return got, {"model": out.get("model", model), "requested_model": model, "service": url, "usage": out.get("usage")}


def skim(slug: str, page: int) -> dict:
    """A quick look at one page: what kind of page it is, the number printed on
    it, its heading. Cheap, and only as reliable as a glance."""
    image, dpi = pdf.jpeg_under(lib.blob(slug), page, None, 220_000)
    got, meta = _ask(image, SKIM, 400)
    printed = got.get("printed_page")
    return {"pdf_page": page, "kind": got.get("kind"), "printed": None if printed in (None, "", "null") else str(printed),
            "heading": got.get("heading"), "by": f"vlm skim ({meta['model']}, {dpi} dpi)", "at": lib.now()}


def configured() -> dict:
    """Readers set up for this library in readers.toml: outside programs that
    take a page image and print the tables they find."""
    import tomllib
    path = lib.home() / "readers.toml"
    return tomllib.loads(path.read_text()) if path.exists() else {}


def command(name: str, cfg: dict, slug: str, page: int, kind: str, box=None, table: int | None = None):
    """Run an outside reader on an image of the page or region.

    The program gets the image path in place of {image} and prints JSON:
    {"tables": [{"title", "headers": [[...]], "rows": [[...]]}]}. If the reader
    shares a device with other work, `lock` names a file it holds meanwhile."""
    import fcntl
    import subprocess
    if kind != "table":
        raise lib.FolioError(f"reader '{name}' reads tables")
    img = pdf.render(lib.blob(slug), page, lib.cache_dir(slug) / f"_{name}_p{page:04d}.png", cfg.get("dpi", 200), box)
    argv = [str(img) if a == "{image}" else os.path.expanduser(a) for a in cfg["command"]]
    held = None
    if cfg.get("lock"):
        held = os.open(os.path.expanduser(cfg["lock"]), os.O_RDWR | os.O_CREAT)
        fcntl.flock(held, fcntl.LOCK_EX)
    try:
        done = subprocess.run(argv, input="", capture_output=True, text=True, timeout=cfg.get("timeout_s", 1800))
    finally:
        if held is not None:
            os.close(held)
    a, b = done.stdout.find('{"tables"'), done.stdout.rfind("}")
    if done.returncode or a < 0:
        raise lib.FolioError(f"reader '{name}' failed: {(done.stderr or done.stdout).strip()[-300:]}")
    tables = [t for t in json.loads(done.stdout[a:b + 1])["tables"] if t.get("rows")]
    if not tables:
        raise lib.FolioError(f"reader '{name}' found no table in this region")
    t = tables[table - 1] if table else max(tables, key=lambda t: len(t["rows"]))
    width = max(len(r) for r in t["rows"])
    head = (t.get("headers") or [[]])[-1]
    names = [(head[i] if i < len(head) and head[i] else f"c{i + 1:02d}") for i in range(width)]
    cols, rows = table_(names, t["rows"])
    method = {"reader": name, "model": cfg.get("model", name), "family": cfg.get("family"), "command": cfg["command"],
              "dpi": cfg.get("dpi", 200), "tables_found": len(tables), "table_taken": table or "the largest"}
    return cols, rows, method, cfg.get("note")


def read(reader: str, slug: str, page: int, kind: str, box=None, hint=None, rotate: float = 0):
    cfg = configured()
    if reader in cfg:
        return command(reader, cfg[reader], slug, page, kind, box)
    if reader == "textlayer":
        if kind != "text":
            raise lib.FolioError("the text layer gives lines of text, not tables; use --reader vlm, or dig-a import a CSV")
        return textlayer(slug, page, box)
    if reader == "ocr":
        if kind != "text":
            raise lib.FolioError("local OCR gives lines of text, not tables; use --reader vlm")
        pdf.ocr_run(slug, [page])
        cols = [{"id": "text", "name": "text"}]
        rows = [{"id": f"l{i + 1:03d}", "cells": {"text": l}} for i, l in enumerate(pdf.page_lines(slug, page, box))]
        return cols, rows, {"reader": "ocr", "model": "rapidocr-onnxruntime", "note": "local OCR at 130 dpi: rough"}, None
    if reader == "vlm":
        try:
            return vlm(slug, page, kind, box, hint, rotate)
        except lib.FolioError as e:
            if "did not return JSON" not in str(e):
                raise
            return vlm(slug, page, kind, box, hint, rotate)       # a cut-off answer: ask once more
    raise lib.FolioError(f"unknown reader '{reader}' (textlayer, ocr, vlm" + "".join(f", {n}" for n in cfg) + ")")
