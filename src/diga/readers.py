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
from pathlib import Path

from . import lib, numfmt, pdf
from .element import table

table_ = table

PROMPT_VERSION = "2026-11-17a"   # a: R81 cell rules only in cells; running text keeps the print's own characters (dashes, leaders, spacing)
#                                  2026-11-14a: pictures printed among the text (drawn character forms, seals, symbols) are ▣, never a look-alike

# R81: what every reading is told (BASE), then what holds for the cells of a table only (CELL_RULES) or for running text only
# (TEXT_RULES). A cell is a value to be read as data ('2 496' -> '2496', a dash for nothing -> '-'); running text is a transcription,
# written with the print's own characters. No prompt for running text carries a cell rule (tests/test_r81_prompts.py).
BASE = """You are transcribing a printed page for a record that other people will rely on and check against the page.
Write what is printed, not what should have been printed: never compute, complete, correct or translate.
A picture printed among the text or in a cell (a drawn or ancient form of a character, a seal, a symbol or small drawing that no character
of the type writes faithfully) is a picture, not text: never write a look-alike character for it, and never describe it in its place.
Write ▣ exactly where it stands."""

CELL_RULES = """
Keep every digit exactly. Write a number's thousands groups without the gap (2 496 -> 2496), and keep a printed decimal mark.
An empty cell is "". A printed dash or dots standing for a value are "-". Something you cannot read is "?".
Footnote keys and marks (1), 2), a), *, **, §) are part of what is printed: keep each one exactly where it stands, in the cell of the figure or label it is printed beside (for example "2) 20.217", "74.761 2)", "Belgique 2)"). They are separated from the figures afterwards; never drop one."""

RULES = BASE + CELL_RULES        # the rules of a table's cells (the text of every table prompt since 2026-11-14a, unchanged)

PRINTED_RULES = """
Running text (sentences, headings, notes, captions, lines of a list) is written with the print's own characters, never normalised:
- dashes as printed: an em dash — (as in "as follows :—", "1884—1887", "Angles.—Let"), an en dash –, a hyphen -; never one written for
  another, never two hyphens for a dash;
- leader dots as printed ("Revenue . . . . . . £5,800,000"): never dropped, never made an ellipsis;
- figures as printed in the sentence, their spaces, commas, points and fractions too (2 496 stays 2 496; £3½);
- quotation marks and apostrophes as printed (“ ” ‘ ’ „ « » " ');
- letters as printed: æ œ and accented letters as they are; a ligature of the type (ﬁ, ﬂ) as its letters.
Keep every digit exactly. Something you cannot read is "?".
Footnote keys and marks (1), 2), a), *, **, †, §) are part of what is printed: keep each one exactly where it stands; never drop one."""

TEXT_RULES = BASE + PRINTED_RULES        # the rules of running text (TEXT, blocks.PROMPT)

TABLE = RULES + """
Return only JSON: {"columns": ["..."], "rows": [["...", "..."]], "notes": "..."}.
One array per printed row, top to bottom, every row the same length as "columns". Include total and average rows.
The first column holds the row's printed label. Name the other columns by their printed headings, shortened.
If the table is printed in side-by-side panels that repeat the same headings, read the panels one after another as rows of one table."""

TEXT = TEXT_RULES + """
Return only JSON: {"lines": ["..."], "notes": "..."} with one string per printed line, top to bottom, in reading order.
Each line is written as it ends on the page: a word broken at the line's end keeps its hyphen, and its rest begins the next line."""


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


# Vision-model providers (docs/readers.md "Vision models"). `--reader vlm` uses the default one (FOLIO_VLM_PROVIDER, else csic);
# `--reader vlm:NAME` picks one, `vlm:NAME:MODEL` also its model. A library adds or overrides providers in readers.toml under
# [vlm.NAME]; keys never go there: each person names where their key is (key_env, key_file). Who has no key for a provider
# simply does not use it (`dig-a readers` says which are available).
VLM_PROVIDERS = {
    "csic": {"api": "anthropic", "url": "https://llm.iiia.es/v1/messages", "url_env": "FOLIO_VLM_URL",
             "model": "default/llm", "model_env": "FOLIO_VLM_MODEL",
             "key_env": ["FOLIO_VLM_KEY", "CSIC_LLM_API_KEY", "CSIC_API_KEY", "ANTHROPIC_API_KEY"],
             "note": "the CSIC gateway (Anthropic messages API)"},
    "gemini": {"api": "gemini", "url": "https://generativelanguage.googleapis.com/v1beta", "url_env": "FOLIO_GEMINI_URL",
               "model": "gemini-3.8-flash", "model_env": "FOLIO_GEMINI_MODEL", "family": "gemini", "thinking": "low",
               "key_env": ["FOLIO_GEMINI_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"], "key_file": "~/.config/dig-a/keys/gemini",
               "note": "Google Gemini API"},
    # Gemma (open weights, Google) through the same Gemini API key: a second model family on a machine that has only the Gemini key
    # (docs/readers.md "Without a GPU"); same maker as Gemini, so its agreement with Gemini is weaker evidence than another maker's
    "gemma": {"api": "gemini", "url": "https://generativelanguage.googleapis.com/v1beta", "url_env": "FOLIO_GEMINI_URL",
              "model": "gemma-4-31b-it", "model_env": "FOLIO_GEMMA_MODEL", "family": "gemma", "json_mode": False,
              "key_env": ["FOLIO_GEMINI_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"], "key_file": "~/.config/dig-a/keys/gemini",
              "note": "Gemma open-weights model on the Gemini API (the Gemini key)"},
}
APIS = ("anthropic", "openai", "gemini")
_PROVIDER: str | None = None       # set by `use` for the length of one read; None = the default


def providers() -> dict:
    """The vision-model providers known here: the built-in ones, with readers.toml [vlm.NAME] added or overriding fields."""
    out = {k: dict(v) for k, v in VLM_PROVIDERS.items()}
    for name, cfg in (_toml().get("vlm") or {}).items():
        if isinstance(cfg, dict):
            out[name] = {**out.get(name, {}), **cfg}
    for name, cfg in out.items():
        if cfg.get("api") not in APIS:
            raise lib.FolioError(f"vlm provider '{name}': api must be one of {', '.join(APIS)} (readers.toml)")
    return out


def default_provider() -> str:
    return os.environ.get("FOLIO_VLM_PROVIDER") or "csic"


def parse_reader(reader: str) -> tuple[str, str | None] | None:
    """'vlm' / 'vlm:NAME' / 'vlm:NAME:MODEL' → (provider, model or None); anything else → None."""
    if reader != "vlm" and not reader.startswith("vlm:"):
        return None
    _, _, rest = reader.partition(":")
    name, _, model = rest.partition(":")
    name = name or default_provider()
    if name not in providers():
        raise lib.FolioError(f"unknown vision-model provider '{name}' (known: {', '.join(providers())}; dig-a readers)")
    return name, model or None


class use:
    """Read with one provider (and model) for a while: `with readers.use("gemini"): ...`."""

    def __init__(self, provider: str | None, model: str | None = None):
        self.provider, self.model, self.old = provider, model, None

    def __enter__(self):
        global _PROVIDER
        self.old = _PROVIDER
        _PROVIDER = f"{self.provider}:{self.model}" if self.model else self.provider
        return self

    def __exit__(self, *exc):
        global _PROVIDER
        _PROVIDER = self.old


def provider_cfg(spec: str | None = None) -> tuple[str, dict]:
    """(name, settings with url and model resolved) of the provider in use."""
    name, _, model = (spec or _PROVIDER or default_provider()).partition(":")
    ps = providers()
    if name not in ps:
        raise lib.FolioError(f"unknown vision-model provider '{name}' (known: {', '.join(ps)})")
    cfg = dict(ps[name])
    cfg["url"] = os.environ.get(cfg.get("url_env") or "", "") or cfg.get("url")
    cfg["model"] = model or os.environ.get(cfg.get("model_env") or "", "") or cfg.get("model")
    if not cfg.get("url") or not cfg.get("model"):
        raise lib.FolioError(f"vlm provider '{name}' needs a url and a model (readers.toml [vlm.{name}])")
    return name, cfg


def family(cfg: dict) -> str | None:
    """The model family, so votes know which readings are independent: set in the provider, else guessed from the model name."""
    if cfg.get("family"):
        return cfg["family"]
    m = str(cfg.get("model", "")).lower()
    for f in ("qwen", "gemini", "gemma", "claude", "gpt", "llama", "mistral", "paddle", "hunyuan", "glm", "internvl"):
        if f in m:
            return f
    return None


def _key_of(cfg: dict) -> str | None:
    envs = cfg.get("key_env") or []
    for name in [envs] if isinstance(envs, str) else envs:
        if os.environ.get(name):
            return os.environ[name]
    if cfg.get("key_file"):
        p = os.path.expanduser(cfg["key_file"])
        if os.path.isfile(p):
            got = open(p, encoding="utf-8").read().strip()
            if got:
                return got
    return None


def _key(spec: str | None = None) -> str:
    name, cfg = provider_cfg(spec)
    got = _key_of(cfg)
    if got:
        return got
    where = ", ".join(([cfg["key_env"]] if isinstance(cfg.get("key_env"), str) else cfg.get("key_env") or [])
                      + ([cfg["key_file"]] if cfg.get("key_file") else []))
    raise lib.FolioError(f"no key for the vision-model provider '{name}' (looked in {where or 'nothing: set key_env or key_file'})")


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


def vlm(slug: str, page: int, kind: str, box=None, hint: str | None = None, rotate: float = 0, head=None):
    """Read a region; an unusable answer is asked again once before failing (French c070-c076: agents re-ran `read` by hand)."""
    try:
        return _vlm(slug, page, kind, box, hint, rotate, head)
    except Unusable as e:
        print(f"  {e}; asking once more", file=sys.stderr, flush=True)
        return _vlm(slug, page, kind, box, hint, rotate, head)


def _vlm(slug: str, page: int, kind: str, box=None, hint: str | None = None, rotate: float = 0, head=None):
    # `head`: the table's column heads stacked above `box` (R116: a band read with the table's header)
    image, dpi = pdf.jpeg_stacked(lib.blob(slug), page, head, box) if head else pdf.jpeg_under(lib.blob(slug), page, box, rotate=rotate)
    prompt = TABLE if kind == "table" else TEXT
    notes = lib.source_dir(slug) / "notes.md"
    if notes.exists() and notes.read_text().strip():
        prompt += "\n\nWhat earlier readers learned about this book:\n" + notes.read_text()[:6000]
    markup = MARKUP
    if markup:
        rules = RULES if kind == "table" else TEXT_RULES
        prompt = prompt.replace(rules, rules + MARKUP_RULES, 1)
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
        _sides: dict = {}
        marks = unmark(cols, rows, _sides, numfmt.of(slug))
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
        sd = locals().get("_sides") or {}
        if sd.get("before") or sd.get("after"):
            method["footnote_keys_side"] = max(("before", "after"), key=lambda k: sd.get(k, 0))      # where the table prints them
    return cols, rows, method, got.get("notes") or None


def ask_page(reader: str, slug: str, page: int, prompt: str, box=None, hint: str | None = None, max_tokens: int = 32000,
             retry_note: str | None = None) -> tuple[dict, dict]:
    """One vision-model call with any prompt over a page or region (R56: `read --blocks`), with the book's notes and markup rules
    as for a table. Returns (the JSON answer, the method: reader, provider, model, usage, dpi, markup). A reply that is not JSON is
    asked once more; an answer cut off by the length limit is asked once more for compact JSON (with `retry_note`, the caller's own
    words on what to shorten)."""
    chosen = parse_reader(reader)
    if not chosen:
        raise lib.FolioError(f"reading blocks needs a vision model (--reader vlm or vlm:PROVIDER), not '{reader}'")
    image, dpi = pdf.jpeg_under(lib.blob(slug), page, box)
    if MARKUP:
        prompt = prompt.replace("{MARKUP}", MARKUP_RULES)
    else:
        prompt = prompt.replace("{MARKUP}", "")
    notes = lib.source_dir(slug) / "notes.md"
    if notes.exists() and notes.read_text().strip():
        prompt += "\n\nWhat earlier readers learned about this book:\n" + notes.read_text()[:6000]
    if hint:
        prompt += "\n\nFor this page: " + hint
    with use(*chosen):
        try:
            got, meta = _ask(image, prompt, max_tokens)
        except Unusable as e:
            if "stop: max_tokens" in str(e):      # Fao c048: the answer ran out of room (indented JSON, a number a line), not a bad page
                print(f"  the answer ran past the model's length limit ({max_tokens} tokens) before it was complete; asking once more "
                      f"for compact JSON", file=sys.stderr, flush=True)
                prompt += "\n\nAnswer in compact JSON: no indentation and no line breaks inside the JSON, every box on one line." + (retry_note or "")
            else:
                print(f"  {e}; asking once more", file=sys.stderr, flush=True)
            try:
                got, meta = _ask(image, prompt, max_tokens)
            except Unusable as e2:
                if "stop: max_tokens" in str(e2):     # censo-ejidal c017, c020: a page of two full tables does not fit one answer
                    raise lib.FolioError(
                        f"the answer ran past the model's length limit ({max_tokens} tokens) twice: this region holds more than one "
                        f"answer can carry. Ask for less at a time: the page in parts (--box X0 Y0 X1 Y1, or --box region:N from "
                        f"dig-a layout {slug} {page}), one table each, and put the parts together") from e2
                raise
    method = {"reader": "vlm", **meta, "dpi": dpi, "hint": hint, **({"markup": markup_version()} if MARKUP else {})}
    return got, method


_KEY = r"(?:\(?[0-9a-z]{1,2}\)|[¹²³⁴⁵⁶⁷⁸⁹]+\)?|\*+\)?|†+\)?|§\)?)"
_FIGURE = numfmt.keyed_figure_rx()          # the default; a book's parted figures by numfmt.keyed_figure_rx(fmt)


def unmark(cols: list[dict], rows: list[dict], sides: dict | None = None, fmt=None) -> dict:
    """Take footnote keys off figures. A reader is told to leave them out and
    often does not ('74.761 2)', 'a 71 159'). Where a cell is a figure with a
    key before or after it, the figure stays and the key is returned apart, so
    nothing printed is lost and no one has to correct it by hand."""
    out: dict = {}
    for r in rows:
        for c in cols[1:]:
            raw = r["cells"].get(c["id"]) or ""
            got = split_key(raw, fmt)
            if got:
                r["cells"][c["id"]] = got[0]
                out.setdefault(r["id"], {})[c["id"]] = got[1]
                if sides is not None:       # which side of the figure the mark is printed on: kept, so it is shown there
                    m = _split_re(fmt).match(raw)
                    side = "before" if m and m.group("a") and not m.group("b") else "after" if m and m.group("b") and not m.group("a") else "both"
                    sides[side] = sides.get(side, 0) + 1
    return out


_SPLITS: dict = {}


def _split_re(fmt=None) -> re.Pattern:
    fig = numfmt.keyed_figure_rx(fmt)
    if fig not in _SPLITS:
        _SPLITS[fig] = re.compile(rf"^\s*(?:(?P<a>{_KEY}|[a-z])\s*)?(?P<fig>{fig})\s*(?P<b>{_KEY})?\s*$")
    return _SPLITS[fig]


_SPLIT = _split_re()


def split_key(v: str, fmt=None) -> tuple[str, str] | None:
    """A figure with a footnote key before or after it: (figure, key), else None ('2) 20.217' -> ('20.217', '2)'))."""
    m = _split_re(fmt).match(v or "")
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


def _request(api: str, cfg: dict, key: str, image: bytes, prompt: str, max_tokens: int):
    """The HTTP request for one image and prompt, in the provider's API."""
    b64, model, url = base64.b64encode(image).decode(), cfg["model"], cfg["url"]
    if api == "anthropic":
        body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}}, {"type": "text", "text": prompt}]}]}
        headers = {"authorization": f"Bearer {key}", "x-api-key": key, "anthropic-version": "2023-06-01"}
    elif api == "openai":
        body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}, {"type": "text", "text": prompt}]}]}
        headers = {"authorization": f"Bearer {key}"}
    else:       # gemini
        gen = {"maxOutputTokens": max_tokens}
        if cfg.get("json_mode", True):          # Gemma on the Gemini API has no JSON mode: the answer's JSON is found in its text
            gen["responseMimeType"] = "application/json"
        if cfg.get("thinking"):
            gen["thinkingConfig"] = {"thinkingLevel": cfg["thinking"]}
        body = {"contents": [{"role": "user", "parts": [{"inline_data": {"mime_type": "image/jpeg", "data": b64}}, {"text": prompt}]}],
                "generationConfig": gen}
        url = f"{url.rstrip('/')}/models/{model}:generateContent"
        headers = {"x-goog-api-key": key}
    return urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json", **headers})


def _answer(api: str, out: dict) -> tuple[str, str | None, str | None, dict | None]:
    """(text, stop reason, model that answered, usage as input_tokens/output_tokens) from the provider's answer."""
    if api == "anthropic":
        return ("".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text"), out.get("stop_reason"),
                out.get("model"), out.get("usage"))
    if api == "openai":
        ch = (out.get("choices") or [{}])[0]
        u = out.get("usage")
        return ((ch.get("message") or {}).get("content") or "", ch.get("finish_reason"), out.get("model"),
                {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"), "raw": u} if u else None)
    cand = (out.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
    u = out.get("usageMetadata")
    usage = {"input_tokens": u.get("promptTokenCount"),
             "output_tokens": (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0), "raw": u} if u else None
    return text, cand.get("finishReason") or (out.get("promptFeedback") or {}).get("blockReason"), out.get("modelVersion"), usage


def _ask(image: bytes, prompt: str, max_tokens: int = 16000) -> tuple[dict, dict]:
    name, cfg = provider_cfg()
    api, model, url = cfg["api"], cfg["model"], cfg["url"]
    # a pool per provider, over every process of this machine: many units and books read at once, and the service is shared (its
    # 429s are retried, but each retry waits 15 to 90 s). `parallel` in readers.toml [vlm.NAME] sets how many calls go at a time
    with lib.slots("vlm-" + name, int(cfg.get("parallel") or os.environ.get("DIGA_VLM_PARALLEL") or 6)):
        out = _post(_request(api, cfg, _key(), image, prompt, max_tokens))
    text, stop, answered, usage = _answer(api, out)
    meta = {"model": answered or model, "requested_model": model, "service": url, "usage": usage,
            "provider": name, "api": api, "family": family(cfg)}
    a, b = text.find("{"), text.rfind("}")
    bare = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    if bare.startswith("["):        # the model sometimes answers with the rows alone, as a bare list
        try:
            rows = json.loads(bare)
            if rows and all(isinstance(r, list) for r in rows):
                return {"columns": None, "rows": rows, "notes": "the reader returned rows without column names"}, meta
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
            raise Unusable(f"the model did not return JSON (stop: {stop}): {text[:300]!r}")
    return got, meta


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
    return {k: v for k, v in _toml().items() if k != "vlm"}


def missing(cfg: dict) -> str | None:
    """What an outside reader's command needs and this machine lacks (its program, or a script it is given), or None when it is all
    here. The four readers of the GPU machine (PaddleOCR-VL, HunyuanOCR, OXR, TeleOCR) are not on a CPU-only one."""
    import shutil
    cmd = [os.path.expanduser(str(a)) for a in cfg.get("command") or []]
    if not cmd:
        return "no command"
    prog = cmd[0]
    if not (os.path.exists(prog) if os.sep in prog else shutil.which(prog)):
        return prog
    for a in cmd[1:]:          # a script or model file the program is given
        if a != "{image}" and os.sep in a and not a.startswith("-") and re.search(r"\.(py|sh|pl|js|onnx|gguf|bin)$", a) and not os.path.exists(a):
            return a
    return None


def _toml() -> dict:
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
    gone = missing(cfg)
    if gone:
        raise lib.FolioError(f"reader '{name}' is not installed here ({gone} is not there); `dig-a readers` lists what can read on "
                             "this machine (a second reading by another family: --reader vlm:NAME, docs/readers.md)")
    img = pdf.render(lib.blob(slug), page, lib.cache_dir(slug) / f"_{name}_p{page:04d}.png", cfg.get("dpi", 200), box)
    argv = [str(img) if a == "{image}" else os.path.expanduser(a) for a in cfg["command"]]
    held = None
    if cfg.get("lock"):
        held = os.open(os.path.expanduser(cfg["lock"]), os.O_RDWR | os.O_CREAT)
        w = lib.waiting(Path(os.path.expanduser(cfg["lock"])), f"the device of reader '{name}' (its lock {cfg['lock']})")
        while True:              # a wait is said, never silent (c018, c073)
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                w.tick()
                import time as _time
                _time.sleep(0.5)
        w.done()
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


def read(reader: str, slug: str, page: int, kind: str, box=None, hint=None, rotate: float = 0, head=None):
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
    chosen = parse_reader(reader)
    if chosen:
        with use(*chosen):
            try:
                return vlm(slug, page, kind, box, hint, rotate, head)
            except lib.FolioError as e:
                if "did not return JSON" not in str(e):
                    raise
                return vlm(slug, page, kind, box, hint, rotate, head)       # a cut-off answer: ask once more
    raise lib.FolioError(f"unknown reader '{reader}' (textlayer, ocr, vlm, vlm:PROVIDER[:MODEL]" + "".join(f", {n}" for n in cfg) + ")")
