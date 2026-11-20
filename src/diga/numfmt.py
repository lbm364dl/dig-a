"""How a book prints its figures, in one place (R80). Every part of dig-a that asks "is this printed string a figure, and what number
does it state" asks here, with the book's format: checks (sums, identities, percentages), pin (a table of figures or of words; which
cells are figures), coverage and lines (through pin), items, witness, readings compared, the viewer.

A book declares its format once, in source.json, only when it prints figures in a way the default does not read:

    "numbers": {
      "decimal": ",",                          the mark that is always a decimal point, even before three digits ('0,975' = 0.975)
      "thousands": [".", ","],                 marks between groups of three digits (spaces always are)
      "parts": [{"mark": "$", "radix": 1000}], a sign that splits a figure into parts, left to right, each worth `radix` of the next:
                                               '14.081$260' = 14081 * 1000 + 260; the figure is stated in its smallest unit (réis)
      "none": ["—", "-"]                       what stands for none of the small unit after a decimal or part mark ('27,—' = 27)
      "sub_units": [{"mark": "lb.", "radix": 32}]   a quantity printed over two columns: a column whose unit is printed as `mark` (a units
                                               line of the table, or its column head) counts in units of which `radix` make one of
                                               the column to its left ('6.309 | 16' under 'Arrobas | lb.' = 6309 * 32 + 16 lb). The
                                               cells stay two cells as printed; sums add them as one quantity (checks.sub_columns)
      "by_rate": "truncated"                   how the book cuts a figure it computed by a printed rate (a duty at 20 per cent of a value):
                                               "truncated" or "rounded" (half a unit up); left out, either (a rate: claim tries both).
                                               Declared only from a measurement on the book's clear cells: dig-a numbers BOOK --rates
                                               CELL=BASE*RATE (settles.py, docs/review.md)
      "parens": "value"                        a figure printed in parentheses, the whole cell, states a number: "value" the number
                                               inside ('(1 182)' = 1182: the FAO crop yearbooks' component of a country's total,
                                               fao-crops-1952 explanatory notes pdf 6), "negative" its negative (an account's
                                               '(43)' = -43). Left out, such a cell states no number, as always: a book may print
                                               it for other things (a count held apart, a reference, a figure of another year)
    }

Declaring nothing reads as dig-a always did: '.' and ',' both group thousands before three digits and are a decimal point before any
other count; spaces group thousands; a leading '+' and a typographic minus are signs; a bracketed count held apart in dig-a's own
notation ('95[(39)]') is not part of the figure. The older key "decimal": "," (top level of source.json) is still read.

Not built: parts whose marks are the same as the thousands or decimal marks, or are spaces (£ 3 4 6, £3.4.6): the radices can be
declared (radix 20, 12), but such a figure cannot be told from a figure with thousands without its column; no book needs it yet.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import lib

KEYS = ("decimal", "thousands", "parts", "none", "sub_units", "by_rate", "parens")
BY_RATE = ("truncated", "rounded")
PARENS = ("value", "negative")


@dataclass(frozen=True)
class Format:
    decimal: str | None = None
    thousands: tuple = (".", ",")
    parts: tuple = ()              # ((mark, radix), ...)
    none: tuple = ()
    sub_units: tuple = ()          # ((mark, radix), ...): a column of the small unit beside the column of the large one
    by_rate: str | None = None     # "truncated" | "rounded": how a figure computed by a printed rate is cut (None: either)
    parens: str | None = None      # "value" | "negative": what a whole cell in parentheses states (None: no number)

    def __str__(self):
        return describe(self)


DEFAULT = Format()
DECIMAL_COMMA = Format(decimal=",")


def declared(src: dict) -> Format:
    """The format a source.json declares (DEFAULT when it declares none). Raises FolioError on a key or value it does not know."""
    d = dict(src.get("numbers") or {})
    if "decimal" not in d and src.get("decimal"):
        d["decimal"] = src["decimal"]         # the older place of the decimal mark
    bad = sorted(set(d) - set(KEYS))
    if bad:
        raise lib.FolioError(f"source.json \"numbers\" has keys dig-a does not know: {bad}; known: {list(KEYS)} (docs/numbers.md)")
    if not d:
        return DEFAULT
    parts = []
    for p in d.get("parts") or []:
        if not isinstance(p, dict) or not p.get("mark") or int(p.get("radix") or 0) < 2:
            raise lib.FolioError(f"source.json \"numbers\".parts: each part is {{\"mark\": \"$\", \"radix\": 1000}}, not {p!r}")
        parts.append((str(p["mark"]), int(p["radix"])))
    subs = []
    for p in d.get("sub_units") or []:
        if not isinstance(p, dict) or not str(p.get("mark") or "").strip() or int(p.get("radix") or 0) < 2:
            raise lib.FolioError(f"source.json \"numbers\".sub_units: each is {{\"mark\": \"lb.\", \"radix\": 32}}, not {p!r}")
        subs.append((str(p["mark"]).strip(), int(p["radix"])))
    th = d.get("thousands", list(DEFAULT.thousands))
    marks = [m for m, _ in parts]
    if set(marks) & (set(th) | {d.get("decimal")}):
        raise lib.FolioError("source.json \"numbers\": a part mark cannot also be a thousands or decimal mark (not built, docs/numbers.md)")
    by_rate = d.get("by_rate") or None
    if by_rate is not None and by_rate not in BY_RATE:
        raise lib.FolioError(f"source.json \"numbers\".by_rate is one of {list(BY_RATE)}, not {by_rate!r}")
    parens = d.get("parens") or None
    if parens is not None and parens not in PARENS:
        raise lib.FolioError(f"source.json \"numbers\".parens is one of {list(PARENS)} (what a figure printed in parentheses states), "
                             f"not {parens!r}")
    return Format(decimal=d.get("decimal") or None, thousands=tuple(th), parts=tuple(parts),
                  none=tuple(d.get("none") or ()), sub_units=tuple(subs), by_rate=by_rate, parens=parens)


_CACHE: dict = {}


def of(slug: str) -> Format:
    """The book's format, from its source.json (read again when the file changes)."""
    p = lib.source_dir(slug) / "source.json"
    try:
        key = (str(p), os.stat(p).st_mtime_ns)
    except OSError:
        return DEFAULT
    if key not in _CACHE:
        _CACHE[key] = declared(lib.read_json(p) or {})
    return _CACHE[key]


def coerce(fmt) -> Format:
    """A Format from what a caller holds: a Format, None (the default), or the older bool decimal_comma."""
    if isinstance(fmt, Format):
        return fmt
    return DECIMAL_COMMA if fmt is True else DEFAULT


def describe(fmt) -> str:
    fmt = coerce(fmt)
    if fmt == DEFAULT:
        return "default (. and , group thousands before three digits, else a decimal point)"
    bits = []
    if fmt.decimal:
        bits.append(f"decimal mark '{fmt.decimal}'")
    bits.append("thousands " + " ".join(f"'{m}'" for m in fmt.thousands) if fmt.thousands else "no thousands mark")
    bits += [f"'{m}' splits off a part of {r}" for m, r in fmt.parts]
    if fmt.none:
        bits.append("none of the small unit " + " ".join(f"'{m}'" for m in fmt.none))
    bits += [f"a column headed '{m}' counts {r} to one of the column on its left" for m, r in fmt.sub_units]
    if fmt.by_rate:
        bits.append(f"a figure computed by a printed rate is printed {fmt.by_rate}")
    if fmt.parens:
        bits.append("a figure in parentheses states " + ("its number (a component)" if fmt.parens == "value" else "its negative"))
    return ", ".join(bits)


# ---- what number a printed figure states --------------------------------------------------------------------------------------------

_SPACE = re.compile("[\\s   ]")


def _alt(marks) -> str:
    return "(?:" + "|".join(re.escape(m) for m in sorted(marks, key=len, reverse=True)) + ")" if marks else "(?!)"


def _group(fmt: Format) -> str:
    return r"\d{1,3}(?:" + _alt(fmt.thousands) + r"\d{3})+"


def _parted(t: str, fmt: Format):
    """A figure of several parts ('14.081$260'), in its smallest unit; None when it is not one."""
    rx = "(" + _group(fmt) + r"|\d*)"          # nothing before the mark is none of the large unit: '$640' = 640 réis (Mappas pdf 34)
    for mark, radix in fmt.parts:
        w = len(str(radix - 1))
        exact = 10 ** w == radix                      # a decimal radix prints all its digits: '0$800', never '0$8'
        rx += re.escape(mark) + "(" + (r"\d{%d}" % w if exact else r"\d{1,%d}" % w) + "|" + _alt(fmt.none) + "+)"
    m = re.fullmatch(rx, t)
    if not m:
        return None
    n = int(re.sub(r"\D", "", m.group(1)) or 0)
    for (mark, radix), g in zip(fmt.parts, m.groups()[1:]):
        p = int(g) if g.isdigit() else 0
        if p >= radix:
            return None
        n = n * radix + p
    return n


def as_a_word(v: str, fmt=None) -> list[str]:
    """How a printed figure may stand as a word of the page's OCR when the book's own part marks are not read: the figure itself,
    and, where it has a declared part mark (a cifrão, R80), the same digits with each mark left out and with a point in its place.
    An OCR engine has no glyph for such a mark, so its word for '484.136$480' is '484.136480' or '484.136.480' at best: every digit
    read, the mark not. That is the figure's format as an OCR word can show it, not another format (pin.format_agrees).
    A book that declares no part marks gets only the figure."""
    fmt = coerce(fmt)
    out = [v]
    marks = [m for m, _ in fmt.parts if m and m in (v or "")]
    if marks:
        gone, dot = v, v
        for m in marks:
            gone, dot = gone.replace(m, ""), dot.replace(m, ".")
        out += [gone, dot]
    return out


def reads_parts(v: str, word: str, fmt=None, held: bool = False) -> bool:
    """Does the OCR word print every digit of every part of the parted figure `v`, in order, with nothing or ONE character where
    each of the book's part marks stands? An engine that has no glyph for the mark reads it as nothing, as a point or as the one
    character it most looks like ('25.595$771' read '25.5958771', Mappas pdf 187: 45 figures; pdf 9: 99). The digits of the parts
    are what the figure states; the character at the mark's place is not a digit of it.
    Strict otherwise: the word's points stand where the figure's thousands marks stand ('255.958771' is not '25.595$771'), and a
    figure with a digit the print does not show (`?`) is never matched this way. False for a figure with no declared mark.
    `held`: a '?' of the figure stands for any one character of the word, and a figure with a '?' and no part mark is matched too
    (coverage.spelled_by: an agent's claim that named units hold a line, where the figure's '?' is what the print does not show and
    the word is the OCR's guess at it; never for placing a figure, where pin keeps the default)."""
    fmt = coerce(fmt)
    marks = [m for m, _ in fmt.parts if m and m in (v or "")]
    if not word or ("?" in (v or "") and not held) or not (marks or (held and "?" in (v or ""))):
        return False
    sep = r"[.,·]"
    rx = ""
    for ch in v.strip():
        if ch.isdigit():
            rx += ch
        elif ch == "?" and held:
            rx += r"[^\s]"                      # the held digit: the one character the OCR read there, whatever it is
        elif ch in marks:
            rx += r"[^\s]?"                     # the mark: not read, a point, or one character in its place
        elif ch in (fmt.thousands or ()) or ch in ".,· ":
            rx += sep + "?"                     # a thousands mark: where the figure has it, read or dropped
        else:
            return False
    w = re.sub(r"\s", "", word).strip("()[]*'\"|-–—_")
    return re.fullmatch(rx, w) is not None


def _unsigned(t: str, fmt: Format):
    if fmt.parts and any(m in t for m, _ in fmt.parts):
        return _parted(t, fmt)
    if re.fullmatch(r"\d+", t):
        return int(t)
    if fmt.none:
        m = re.fullmatch(r"(\d+)[.,]" + _alt(fmt.none) + "+", t)     # '27,—': a round figure printed with a dash for its cents
        if m:
            return int(m.group(1))
    if fmt.decimal and re.fullmatch(r"\d+" + re.escape(fmt.decimal) + r"\d+", t):
        return float(t.replace(fmt.decimal, "."))
    if fmt.thousands and re.fullmatch(_group(fmt), t):
        return int(re.sub(_alt(fmt.thousands), "", t))
    if re.fullmatch(r"\d+[.,]\d+", t):          # a point or comma before other than three digits: a decimal point
        return float(t.replace(",", "."))
    # thousands and a decimal part together ('1.182,63' in a book whose decimal mark is the comma, anuario-es-1943 pdf 126: 5 sums
    # counted such lines as nothing). Declared: the decimal mark ends the grouped figure. Default: the other mark than the one that
    # groups, before other than three digits ('1,182.63', '1.182,63'; '66.320,000' stays grouped thousands)
    if fmt.decimal:
        th = tuple(m for m in fmt.thousands if m != fmt.decimal)
        m = re.fullmatch(r"(\d{1,3}(?:" + _alt(th) + r"\d{3})+)" + re.escape(fmt.decimal) + r"(\d+)", t) if th else None
        if m:
            return float(re.sub(_alt(th), "", m.group(1)) + "." + m.group(2))
    else:
        m = re.fullmatch(r"(\d{1,3}(?:([.,])\d{3})+)([.,])(\d+)", t)
        if m and m.group(2) != m.group(3) and len(m.group(4)) != 3 and m.group(2) in fmt.thousands:
            return float(re.sub(r"[.,]", "", m.group(1)) + "." + m.group(4))
    return None


VULGAR = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875}
# a whole cell in parentheses: '(1 182)', '( 791 )'; not '(12) 345', not '95[(39)]', not '((5))'
PARENTHESIZED = re.compile(r"\(\s*([^()\s][^()]*?)\s*\)")
_FRACTION = re.compile(r"^(?P<whole>.*?\d)?\s*(?:(?P<vulgar>[" + "".join(VULGAR) + r"])|(?<=\d)\s+(?P<num>\d)/(?P<den>[248]))$")


def value(s, fmt=None):
    """The number a printed cell states, or None if it is not one, read with the book's format (`of(slug)`). A figure ending in a
    printed fraction ('122½', '3.555½', a lone '½', or '53 1/2' with the space printed) states the whole and the fraction: 122.5
    (Mappas 603 cells, Mulhall 85: mappas c051, c060, sums of quantities could not close). Halves, quarters and eighths only: a
    third has no exact value to add. A whole cell in parentheses ('(1 182)') states a number only where the book declares what it
    means ("parens": the number, or its negative); else none, as always."""
    if s is None:
        return None
    fmt = coerce(fmt)
    if fmt.parens:
        p = PARENTHESIZED.fullmatch(s.strip())
        if p:
            n = value(p.group(1), fmt)
            return None if n is None or (isinstance(n, (int, float)) and n < 0) else n if fmt.parens == "value" else -n
    m = _FRACTION.match(s.strip()) if any(ch in s for ch in VULGAR) or "/" in s else None
    if m and (m.group("vulgar") or int(m.group("num")) < int(m.group("den"))):
        frac = VULGAR[m.group("vulgar")] if m.group("vulgar") else int(m.group("num")) / int(m.group("den"))
        if m.group("whole") is None:
            return frac
        if _FRACTION.match(m.group("whole").strip()):      # '16 1/2 1/2' (Mappas p105): two fractions are no one figure (judge 2bca)
            return None
        whole = value(m.group("whole"), fmt)
        if isinstance(whole, (int, float)) and not isinstance(whole, bool):
            return whole - frac if whole < 0 else whole + frac
        return None
    t = _SPACE.sub("", s)
    t = re.sub(r"(?<=\d)\[\(\d+\)\]$", "", t)       # '95[(39)]': a bracketed count held apart beside the figure (dig-a's notation)
    t = re.sub(r"^\+", "", t).replace("−", "-").replace("–", "-")     # a printed plus sign and a typographic minus
    neg = t.startswith("-")
    n = _unsigned(t[1:] if neg else t, fmt)
    if n is None:
        return None
    return -n if neg else n


# ---- is it a figure at all (a cell or an OCR word) ----------------------------------------------------------------------------------

_FIG_CHARS = r"\s\d.,\-–—‒−()\[\]/?¹²³⁴*+%'’:;"
FIG = re.compile(f"[{_FIG_CHARS}]*\\d[{_FIG_CHARS}]*")       # the default: digits among marks only, no letters
_FIGS: dict = {}


def figure_re(fmt=None) -> re.Pattern:
    fmt = coerce(fmt)
    extra = "".join(m for m in [*fmt.thousands, fmt.decimal or "", *(m for m, _ in fmt.parts), *fmt.none])
    extra = "".join(sorted({ch for ch in extra if not re.match(f"[{_FIG_CHARS}]", ch)}))
    if not extra:
        return FIG
    if extra not in _FIGS:
        cls = _FIG_CHARS + re.escape(extra)
        _FIGS[extra] = re.compile(f"[{cls}]*\\d[{cls}]*")
    return _FIGS[extra]


def is_figure(v, fmt=None) -> bool:
    """Is the printed string a figure (digits among the marks a figure is printed with: dashes, brackets, a held '?', the book's own
    marks), not words? Loose on purpose: a figure read wrong is still a figure."""
    return bool(figure_re(fmt).fullmatch(v or ""))


# ---- a cell that is not a figure because of a stray character a reader put for a digit ---------------------------------------------
# A vision reader that does not make out a digit sometimes writes a character that looks like it: '78!' for 781 (anuario-es-1943 pdf
# 65, Barcelona 1942), '1!.445' for 11.445 (anuario-es-1932 pdf 126, Cádiz). Such a cell states no number, and a sum it is in counted it
# as nothing. The characters and the digits they most likely stand for:
STRAY_DIGIT = {"!": "1", "¡": "1", "|": "1", "l": "1", "I": "1", "O": "0", "o": "0", "S": "5", "B": "8", "Z": "2", "G": "6",
               "b": "6", "g": "9", "q": "9"}
STRAY_SYMBOLS = "!¡|"           # never a letter: a code ('10B') or a word cannot hold them


def stray_figure(v, fmt=None) -> dict | None:
    """A cell that is a figure but for characters a reader put for digits it did not make out ('78!', '1!.445', '3.4O5'), read with
    the book's format: {text, stray, reads: [readings that state a number, likeliest first], values, letters, edge_letter}. None when
    the cell is a figure, holds a '?', has no digit, or has anything else in it (words, a footnote key, a unit, a percent sign), or
    when no reading of it states a number. A symbol ('!', '|') may stand anywhere beside a digit; a letter only beside one, and
    `edge_letter` says one stands at the figure's edge, where a code ('10B') also prints letters: the caller weighs that by the
    column (checks.stray_cells)."""
    fmt = coerce(fmt)
    s = str(v or "").strip()
    if not s or "?" in s or not re.search(r"\d", s) or value(s, fmt) is not None:
        return None
    marks = {ch for m in [*fmt.thousands, fmt.decimal or "", *(m for m, _ in fmt.parts), *fmt.none] for ch in m} | set(".,")
    for i, ch in enumerate(s):
        if not (ch.isdigit() or ch in STRAY_DIGIT or ch in marks or _SPACE.match(ch) or (i == 0 and ch in "+-−–")):
            return None
    at = [i for i, ch in enumerate(s) if ch in STRAY_DIGIT]
    if not at:
        return None
    body = lambda ch: ch.isdigit() or ch in STRAY_DIGIT or ch in marks
    edge, letters = False, False
    for i in at:
        j, k = i, i                 # the run of figure characters (no space) the stray stands in
        while j > 0 and body(s[j - 1]):
            j -= 1
        while k < len(s) - 1 and body(s[k + 1]):
            k += 1
        run = s[j:k + 1]
        if not re.search(r"\d", run):
            return None             # a lone 'I' or 'O' beside a figure ('I 1937'): a word or a numeral, not a digit
        if s[i] not in STRAY_SYMBOLS:
            letters = True
            if i == j or i == k:
                edge = True
    reads = []
    whole = "".join(STRAY_DIGIT.get(ch, ch) for ch in s)
    dropped = "".join(ch for i, ch in enumerate(s) if i not in at or ch not in STRAY_SYMBOLS or not (
        i == 0 or i == len(s) - 1 or _SPACE.match(s[i - 1]) or _SPACE.match(s[i + 1])))      # a symbol at the edge may be no digit at all
    dropped = "".join(STRAY_DIGIT.get(ch, ch) for ch in dropped).strip()
    rule_edge = any(s[i] == "|" and (i == 0 or i == len(s) - 1) for i in at)     # '|' at the edge: a rule read in as often as a 1
    for r in ([dropped, whole] if rule_edge else [whole, dropped]):
        if r and r not in reads and value(r, fmt) is not None and re.search(r"\d", r):
            reads.append(r)
    if not reads:
        return None
    return {"text": s, "stray": "".join(s[i] for i in at), "reads": reads, "values": [value(r, fmt) for r in reads],
            "letters": letters, "edge_letter": edge}


def not_a_figure(v, fmt=None) -> bool:
    """A cell with digits in it that states no number as the book prints figures (a stray character, a footnote key, a figure in
    parentheses the book does not declare, a misgrouped figure). Blanks, dashes and other marks with no digit, and a held '?', are
    not this: they stay what they are."""
    s = str(v or "").strip()
    if not s or "?" in s or not re.search(r"\d", s):
        return False
    return value(s, fmt) is None


# a run of a figure inside text: groups of three digits after a separator belong to it ('1,367', '1 367 000'); any other space ends it
_RUN = r"\d{1,3}(?:[.,'   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_RUNS: dict = {}


def runs_re(fmt=None) -> re.Pattern:
    """The figures inside a piece of text (witness), with the book's part marks joining a figure's parts ('14.081$260' is one)."""
    fmt = coerce(fmt)
    key = (fmt.thousands, fmt.parts)
    if key not in _RUNS:
        rx = _RUN
        if fmt.parts:
            head = r"(?:" + _group(fmt) + r"|\d*)"
            rx = head + "".join(re.escape(m) + r"\d+" for m, _ in fmt.parts) + "|" + _RUN
        _RUNS[key] = re.compile(rx)
    return _RUNS[key]


def plain_figure(v, fmt=None) -> bool:
    """A cell that is only a figure (or figures): digits, spaces, brackets, a star, a minus and the book's own marks; stricter than
    is_figure (no held '?', no percent, no dash for a figure)."""
    fmt = coerce(fmt)
    extra = "".join(sorted({ch for m in [*fmt.thousands, fmt.decimal or "", *(m for m, _ in fmt.parts)] for ch in m} - set(".,")))
    return bool(re.fullmatch(r"[\d\s.,()*\-" + re.escape(extra) + "]+", v or "x")) and bool(re.search(r"\d", v or ""))


# ---- the forms other tools write or match: a clean figure among OCR words (pin), a figure a footnote key stands beside (readers),
# a figure written again with other digits (explain) --------------------------------------------------------------------------------

_CLEAN = r"\d{1,3}(?:[ .,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_CLEANS: dict = {}


def _parted_rx(fmt: Format) -> str:
    """A figure of the book's parts ('14.081$260') as a pattern."""
    head = r"(?:" + _group(fmt) + r"|\d*)"
    return head + "".join(re.escape(m) + r"\d{%d}" % len(str(r - 1)) for m, r in fmt.parts)


def clean_re(fmt=None) -> re.Pattern:
    """A clean figure and nothing else (an OCR word, a cell's part): '1 367', '3.9', and the book's parted figures ('14.081$260')."""
    fmt = coerce(fmt)
    key = (fmt.thousands, fmt.parts)
    if key not in _CLEANS:
        _CLEANS[key] = re.compile((_parted_rx(fmt) + "|" if fmt.parts else "") + _CLEAN)
    return _CLEANS[key]


_KEYED = r"\(?-?\d+(?:[., \u2009\u00a0]\d{3})*(?:[.,]\d{1,2})?\)?|-|—|\.\.\."


def keyed_figure_rx(fmt=None) -> str:
    """The figure in a cell that may carry a footnote key ('2) 20.217', '14.081$260 a)'), as a pattern string."""
    fmt = coerce(fmt)
    return (r"-?" + _parted_rx(fmt) + "|" if fmt.parts else "") + _KEYED


def regroup(digits: str, like: str, fmt=None) -> str:
    """Digits written the way a printed figure was (spaces or points in thousands, the book's part marks): '1234' like '5 678' is
    '1 234'; '14081260' like '1.262$000' is '14.081$260'."""
    fmt = coerce(fmt)
    digits = digits.lstrip("0") or "0"
    tail = ""
    if fmt.parts and any(m in like for m, _ in fmt.parts):
        for m, r in reversed(fmt.parts):
            w = len(str(r - 1))
            digits = digits.rjust(w + 1, "0")
            tail = m + digits[-w:] + tail
            digits = digits[:-w].lstrip("0") or "0"
        head = re.split("|".join(re.escape(m) for m, _ in fmt.parts), like)[0]
        sep = next((ch for ch in head if ch in fmt.thousands), None) if re.search(r"\d\D\d{3}", head) else None
    else:
        sep = next((ch for ch in like if ch in "    ."), None) if re.search(r"\d[\s   .]\d{3}", like) else None
    if not sep:
        return digits + tail
    out = ""
    while len(digits) > 3:
        out, digits = sep + digits[-3:] + out, digits[:-3]
    return digits + out + tail
