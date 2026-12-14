from __future__ import annotations

import argparse
import re
import unicodedata

from . import lib

ROW_ID = r"[a-z]{1,2}\d+"
RANGE_SEP = re.compile(r"\s*(?:\.\.\.?|…|:|–|—|-)\s*")

FORMS = {
    "rows": "lines rA..rB (also rA:rB, rA-rB), one line rA, several joined by commas: r004..r009,r012",
    "box": "X0 Y0 X1 Y1 in permille of the page (spaces or commas: 60 140 960 900, 60,140,960,900), or region:N",
    "pages": "pdf pages 90 91, 90,91 or 98-101 (ranges and lists mixed: 90,95-97)",
    "span": "pdf pages FIRST LAST, FIRST-LAST, or one page",
    "cells": "cells REF/rNNN/col, then rNNN/col of the same element: one command is run for each",
    "column": "a column by its id or by its printed name, when exactly one column bears it",
}


def _err(msg: str):
    raise argparse.ArgumentTypeError(msg)


def rows(text: str) -> str:
    s = RANGE_SEP.sub("..", str(text).strip())
    pieces = [p for p in re.split(r"[,\s]+", s) if p]
    out = []
    for p in pieces:
        m = re.fullmatch(rf"({ROW_ID})(?:\.\.({ROW_ID}))?", p)
        if not m:
            _err(f"'{text}': {FORMS['rows']}")
        out.append(m[1] if not m[2] or m[2] == m[1] else f"{m[1]}..{m[2]}")
    if not out:
        _err(f"no lines given: {FORMS['rows']}")
    return ",".join(out)


def expand_rows(spec: str, order: list[str], flag: str = "--rows", one: bool = False) -> list[str]:
    try:
        canon = rows(spec)
    except argparse.ArgumentTypeError as e:
        raise lib.DigaError(f"{flag} {e}") from None
    pos = {r: i for i, r in enumerate(order)}
    got: set[str] = set()
    ranges = canon.split(",")
    if one and len(ranges) > 1:
        raise lib.DigaError(f"{flag} {spec}: one run of lines here, rA..rB (several runs: one call each)")
    for piece in ranges:
        a, _, b = piece.partition("..")
        b = b or a
        for r in (a, b):
            if r not in pos:
                raise lib.DigaError(f"{flag} {spec}: no line {r}" + (f" (lines {order[0]}…{order[-1]})" if order else ""))
        i, j = sorted((pos[a], pos[b]))
        got.update(order[i:j + 1])
    return sorted(got, key=pos.__getitem__)


def _tokens(values) -> list[str]:
    vals = values if isinstance(values, (list, tuple)) else [values]
    return [t for t in re.split(r"[\s,;]+", " ".join(map(str, vals)).strip()) if t]


def box_of(values, flag: str = "--box") -> list[float]:
    toks = _tokens(values)
    if len(toks) == 4 and all(re.fullmatch(r"-?\d+(?:\.\d+)?", t) for t in toks):
        return [float(t) for t in toks]
    raise lib.DigaError(f"{flag} {' '.join(toks)}: {FORMS['box']}")


class Box(argparse.Action):

    def __call__(self, parser, namespace, values, option_string=None):
        toks = _tokens(values)
        if len(toks) == 4 and all(re.fullmatch(r"-?\d+(?:\.\d+)?", t) for t in toks):
            toks = [float(t) for t in toks]
        setattr(namespace, self.dest, toks)


def _page_numbers(toks: list[str], span: bool, flag: str) -> list[int]:
    out: list[int] = []
    for t in toks:
        m = re.fullmatch(r"(?:pdf|p)?(\d+)(?:(?:\.\.|[-–:])(\d+))?", t)
        if not m:
            _err(f"'{t}': {FORMS['span' if span else 'pages']}")
        a, b = int(m[1]), int(m[2] or m[1])
        if b < a:
            _err(f"'{t}' runs backwards")
        out += [a, b] if span else list(range(a, b + 1))
    return out


class Pages(argparse.Action):

    def __call__(self, parser, namespace, values, option_string=None):
        toks = _tokens(values)
        try:
            got = _page_numbers(toks, False, option_string or self.dest)
        except argparse.ArgumentTypeError as e:
            parser.error(f"argument {option_string or self.dest}: {e}")
        setattr(namespace, self.dest, sorted(dict.fromkeys(got)))


class Span(argparse.Action):

    def __call__(self, parser, namespace, values, option_string=None):
        toks = _tokens(values)
        try:
            got = _page_numbers(toks, True, option_string or self.dest)
        except argparse.ArgumentTypeError as e:
            parser.error(f"argument {option_string or self.dest}: {e}")
        setattr(namespace, self.dest, [min(got), max(got)] if len(got) > 1 else got)


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def column_exact(token: str, columns: list[dict]) -> list[str]:
    t = fold(token)
    return [c["id"] for c in columns if t and (fold(c["id"]) == t or fold(c.get("name") or "") == t)]


def column_near(token: str, columns: list[dict]) -> list[str]:
    words = fold(token).split()

    def starts(text: str) -> bool:
        have = text.split()
        return bool(words) and len(have) >= len(words) and all(h.startswith(w) for h, w in zip(have, words))
    return [c["id"] for c in columns if starts(fold(c.get("name") or "")) or starts(fold(c["id"]))]


def column(token: str, columns: list[dict], where: str = "") -> str:
    from . import structure
    got = structure.resolve_column(token, columns)
    if got:
        return got
    ids = [c["id"] for c in columns]
    many = column_exact(token, columns)
    if len(many) > 1:
        raise lib.DigaError(f"column '{token}'{' of ' + where if where else ''} could be {', '.join(many)}: name one by its id")
    near = column_near(token, columns)
    raise lib.DigaError(f"no column '{token}'{' in ' + where if where else ''}" + (f": did you mean {', '.join(near)}? (name it by its id)"
                         if near else "") + f" (columns: {', '.join(ids)})")
