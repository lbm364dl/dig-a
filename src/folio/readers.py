"""Ways of reading a page. Each returns columns, rows, the method that
produced them (enough to know what to distrust, and to run it again) and any
remarks the reader made."""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

from . import lib, pdf
from .element import table

PROMPT_VERSION = "2026-11-11"

RULES = """You are transcribing a printed page for a record that other people will rely on and check against the page.
Write what is printed, not what should have been printed: never compute, complete, correct or translate.
Keep every digit exactly. Write a number's thousands groups without the gap (2 496 -> 2496), and keep a printed decimal mark.
An empty cell is "". A printed dash or dots standing for a value are "-". Something you cannot read is "?".
Footnote markers such as (1) or a) are not part of a value: leave them out of the cell and mention them in "notes"."""

TABLE = RULES + """
Return only JSON: {"columns": ["..."], "rows": [["...", "..."]], "notes": "..."}.
One array per printed row, top to bottom, every row the same length as "columns". Include total and average rows.
The first column holds the row's printed label. Name the other columns by their printed headings, shortened.
If the table is printed in side-by-side panels that repeat the same headings, read the panels one after another as rows of one table."""

TEXT = RULES + """
Return only JSON: {"lines": ["..."], "notes": "..."} with one string per printed line, top to bottom, in reading order."""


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


def vlm(slug: str, page: int, kind: str, box=None, hint: str | None = None):
    image, dpi = pdf.jpeg_under(lib.blob(slug), page, box)
    prompt = TABLE if kind == "table" else TEXT
    notes = lib.source_dir(slug) / "notes.md"
    if notes.exists() and notes.read_text().strip():
        prompt += "\n\nWhat earlier readers learned about this book:\n" + notes.read_text()[:6000]
    if hint:
        prompt += "\n\nFor this page: " + hint
    got, meta = _ask(image, prompt)
    if kind == "table":
        cols, rows = table(got["columns"], got["rows"])
    else:
        cols, rows = table(["text"], [[l] for l in got["lines"]], prefix="l")
    method = {"reader": "vlm", **meta, "prompt_version": PROMPT_VERSION, "dpi": dpi, "hint": hint}
    return cols, rows, method, got.get("notes") or None


SKIM = """Look at this page of a scanned book and return only JSON:
{"kind": "title" | "contents" | "index" | "text" | "table" | "blank" | "plate" | "other",
 "printed_page": the page number printed on the page, exactly as printed (arabic or roman numerals), or null if none is printed,
 "heading": the running head, chapter heading or table title, in the page's own words, at most 15 words, or null}
"contents" is a table of contents or list of tables; "index" is an alphabetical index. Do not guess a page number that is not printed."""


def _ask(image: bytes, prompt: str, max_tokens: int = 16000) -> tuple[dict, dict]:
    url = os.environ.get("FOLIO_VLM_URL", "https://llm.iiia.es/v1/messages")
    model = os.environ.get("FOLIO_VLM_MODEL", "default/llm")
    body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(image).decode()}},
        {"type": "text", "text": prompt}]}]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "authorization": f"Bearer {_key()}", "x-api-key": _key(), "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            out = json.load(resp)
    except urllib.error.HTTPError as e:
        raise lib.FolioError(f"the model service answered {e.code}: {e.read()[:300].decode(errors='replace')}")
    text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    a, b = text.find("{"), text.rfind("}")
    try:
        got = json.loads(text[a:b + 1])
    except ValueError:
        import re
        # a common slip: the list of rows opened with one bracket instead of two
        mended = re.sub(r'("(?:rows)"\s*:\s*)\[(?!\s*\[)', r"\1[[", text[a:b + 1])
        try:
            got = json.loads(mended)
        except ValueError:
            raise lib.FolioError(f"the model did not return JSON (stop: {out.get('stop_reason')}): {text[:300]!r}")
    return got, {"model": out.get("model", model), "requested_model": model, "service": url, "usage": out.get("usage")}


def skim(slug: str, page: int) -> dict:
    """A quick look at one page: what kind of page it is, the number printed on
    it, its heading. Cheap, and only as reliable as a glance."""
    image, dpi = pdf.jpeg_under(lib.blob(slug), page, None, 220_000)
    got, meta = _ask(image, SKIM, 400)
    printed = got.get("printed_page")
    return {"pdf_page": page, "kind": got.get("kind"), "printed": None if printed in (None, "", "null") else str(printed),
            "heading": got.get("heading"), "by": f"vlm skim ({meta['model']}, {dpi} dpi)", "at": lib.now()}


def read(reader: str, slug: str, page: int, kind: str, box=None, hint=None):
    if reader == "textlayer":
        if kind != "text":
            raise lib.FolioError("the text layer gives lines of text, not tables; use --reader vlm, or folio import a CSV")
        return textlayer(slug, page, box)
    if reader == "ocr":
        if kind != "text":
            raise lib.FolioError("local OCR gives lines of text, not tables; use --reader vlm")
        pdf.ocr_run(slug, [page])
        cols = [{"id": "text", "name": "text"}]
        rows = [{"id": f"l{i + 1:03d}", "cells": {"text": l}} for i, l in enumerate(pdf.page_lines(slug, page))]
        return cols, rows, {"reader": "ocr", "model": "rapidocr-onnxruntime", "note": "local OCR at 130 dpi: rough"}, None
    if reader == "vlm":
        return vlm(slug, page, kind, box, hint)
    raise lib.FolioError(f"unknown reader '{reader}' (textlayer, ocr, vlm)")
