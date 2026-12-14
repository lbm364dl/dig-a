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
    parts: tuple = ()
    none: tuple = ()
    sub_units: tuple = ()
    by_rate: str | None = None
    parens: str | None = None

    def __str__(self):
        return describe(self)


DEFAULT = Format()
DECIMAL_COMMA = Format(decimal=",")


def declared(src: dict) -> Format:
    d = dict(src.get("numbers") or {})
    if "decimal" not in d and src.get("decimal"):
        d["decimal"] = src["decimal"]
    bad = sorted(set(d) - set(KEYS))
    if bad:
        raise lib.DigaError(f"source.json \"numbers\" has keys dig-a does not know: {bad}; known: {list(KEYS)} (docs/numbers.md)")
    if not d:
        return DEFAULT
    parts = []
    for p in d.get("parts") or []:
        if not isinstance(p, dict) or not p.get("mark") or int(p.get("radix") or 0) < 2:
            raise lib.DigaError(f"source.json \"numbers\".parts: each part is {{\"mark\": \"$\", \"radix\": 1000}}, not {p!r}")
        parts.append((str(p["mark"]), int(p["radix"])))
    subs = []
    for p in d.get("sub_units") or []:
        if not isinstance(p, dict) or not str(p.get("mark") or "").strip() or int(p.get("radix") or 0) < 2:
            raise lib.DigaError(f"source.json \"numbers\".sub_units: each is {{\"mark\": \"lb.\", \"radix\": 32}}, not {p!r}")
        subs.append((str(p["mark"]).strip(), int(p["radix"])))
    th = d.get("thousands", list(DEFAULT.thousands))
    marks = [m for m, _ in parts]
    if set(marks) & (set(th) | {d.get("decimal")}):
        raise lib.DigaError("source.json \"numbers\": a part mark cannot also be a thousands or decimal mark (not built, docs/numbers.md)")
    by_rate = d.get("by_rate") or None
    if by_rate is not None and by_rate not in BY_RATE:
        raise lib.DigaError(f"source.json \"numbers\".by_rate is one of {list(BY_RATE)}, not {by_rate!r}")
    parens = d.get("parens") or None
    if parens is not None and parens not in PARENS:
        raise lib.DigaError(f"source.json \"numbers\".parens is one of {list(PARENS)} (what a figure printed in parentheses states), "
                             f"not {parens!r}")
    return Format(decimal=d.get("decimal") or None, thousands=tuple(th), parts=tuple(parts),
                  none=tuple(d.get("none") or ()), sub_units=tuple(subs), by_rate=by_rate, parens=parens)


_CACHE: dict = {}


def _stamp(p) -> tuple | None:
    try:
        s = os.stat(p)
    except OSError:
        return None
    return (s.st_mtime_ns, s.st_size)


def of(slug: str, ref=None) -> Format:
    d = lib.source_dir(slug)
    p = d / "source.json"
    here = _stamp(p)
    if here is None:
        return DEFAULT
    from . import legend
    key = (str(p), here, _stamp(legend.path(slug)))
    if key not in _CACHE:
        fmt = declared(lib.read_json(p) or {})
        said = legend.book_parens(slug)
        _CACHE[key] = fmt if said is False else _with_parens(fmt, said)
    book = _CACHE[key]
    if ref is None or key[2] is None:
        return book
    tkey = (key, str(ref))
    if tkey not in _CACHE:
        from .element import Element
        said = legend.element_parens(Element(lib.Ref(ref.slug, ref.page, ref.element)))
        _CACHE[tkey] = book if said is False else _with_parens(book, said)
    return _CACHE[tkey]


def _with_parens(fmt: Format, parens: str | None) -> Format:
    from dataclasses import replace
    return replace(fmt, parens=parens)


def coerce(fmt) -> Format:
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


_SPACE = re.compile("[\\s   ]")


def _alt(marks) -> str:
    return "(?:" + "|".join(re.escape(m) for m in sorted(marks, key=len, reverse=True)) + ")" if marks else "(?!)"


def _group(fmt: Format) -> str:
    return r"\d{1,3}(?:" + _alt(fmt.thousands) + r"\d{3})+"


def _parted(t: str, fmt: Format):
    # print-fact: a parted figure prints nothing before its mark for none of the large unit: '$640' is 640 of the small unit
    rx = "(" + _group(fmt) + r"|\d*)"
    for mark, radix in fmt.parts:
        w = len(str(radix - 1))
        # print-fact: a part with a decimal radix prints all its digits: '0$800', never '0$8'
        exact = 10 ** w == radix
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


# print-fact: an OCR engine has no glyph for a part mark such as the cifrão: it reads '484.136$480' as '484.136480' or '484.136.480'
def as_a_word(v: str, fmt=None) -> list[str]:
    fmt = coerce(fmt)
    out = [v]
    marks = [m for m, _ in fmt.parts if m and m in (v or "")]
    if marks:
        gone, dot = v, v
        for m in marks:
            gone, dot = gone.replace(m, ""), dot.replace(m, ".")
        out += [gone, dot]
    return out


# print-fact: an OCR engine reads a part mark it has no glyph for as nothing, a point, or the character it most looks like
# ('25.595$771' read '25.5958771')
def reads_parts(v: str, word: str, fmt=None, held: bool = False) -> bool:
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
            rx += r"[^\s]"
        elif ch in marks:
            rx += r"[^\s]?"
        elif ch in (fmt.thousands or ()) or ch in ".,· ":
            rx += sep + "?"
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
        # print-fact: a round figure may print a dash for its decimal part: '27,—'
        m = re.fullmatch(r"(\d+)[.,]" + _alt(fmt.none) + "+", t)
        if m:
            return int(m.group(1))
    if fmt.decimal and re.fullmatch(r"\d+" + re.escape(fmt.decimal) + r"\d+", t):
        return float(t.replace(fmt.decimal, "."))
    if fmt.thousands and re.fullmatch(_group(fmt), t):
        return int(re.sub(_alt(fmt.thousands), "", t))
    # print-fact: a point or comma before other than three digits is a decimal point
    if re.fullmatch(r"\d+[.,]\d+", t):
        return float(t.replace(",", "."))
    # print-fact: a figure with thousands and a decimal part prints the decimal mark last, the other mark than the one that groups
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
PARENTHESIZED = re.compile(r"\(\s*([^()\s][^()]*?)\s*\)")
_FRACTION = re.compile(r"^(?P<whole>.*?\d)?\s*(?:(?P<vulgar>[" + "".join(VULGAR) + r"])|(?<=\d)\s+(?P<num>\d)/(?P<den>[248]))$")


_SUPS, _SUBS = "⁰¹²³⁴⁵⁶⁷⁸⁹", "₀₁₂₃₄₅₆₇₈₉"
_TO_DIGIT = str.maketrans(_SUPS + _SUBS, "0123456789" * 2)
# print-fact: a fraction printed small has a raised numerator, a slash or the fraction slash, and a lowered or plain denominator
# ('¹/₄', '³⁄₈', '³/4'), or plain digits around the fraction slash ('1⁄2')
_SMALL_FRACTION = re.compile(rf"\s*([{_SUPS}]+)\s*[/⁄]\s*([{_SUBS}]+|\d+)|\s*(?<!\d)(\d+)⁄(\d+)")


# print-fact: a raised digit with no slash after it is a footnote key or an exponent, not a fraction
def fold_fractions(s: str) -> str:
    import unicodedata
    s = str(s)

    def small(m):
        if m.group(1):
            return " " + m.group(1).translate(_TO_DIGIT) + "/" + m.group(2).translate(_TO_DIGIT)
        return " " + m.group(3) + "/" + m.group(4)
    s = _SMALL_FRACTION.sub(small, s)
    out = []
    for ch in s:
        if unicodedata.category(ch) == "No" and "⁄" in unicodedata.normalize("NFKC", ch):
            out.append(" " + unicodedata.normalize("NFKC", ch).replace("⁄", "/"))
        else:
            out.append(ch)
    return "".join(out)


_SPACED = re.compile(r"(?<=\d)[ \u00a0\u2009\u202f]+(\d+)(?![\d/\u2044\u2215])")


# print-fact: a space groups thousands in threes; a space before other than three digits ('1 98') is a raised key, a figure run
# into the next, or a lost decimal point
def odd_space_group(s) -> bool:
    for line in str(s or "").split("\n"):
        for m in _SPACED.finditer(line):
            if len(m.group(1)) != 3:
                return True
    return False


def same_spacing(a, b) -> bool:
    oa, ob = odd_space_group(a), odd_space_group(b)
    if not oa and not ob:
        return True
    if oa and ob:
        return re.sub(r"\s+", " ", str(a).strip()) == re.sub(r"\s+", " ", str(b).strip())
    return False


_VALUES: dict = {}


def value(s, fmt=None):
    if s is None:
        return None
    fmt = coerce(fmt)
    key = (type(s), s, fmt)
    try:
        return _VALUES[key]
    except KeyError:
        pass
    except TypeError:
        return _value(s, fmt)
    n = _value(s, fmt)
    if len(_VALUES) > 500000:
        _VALUES.clear()
    _VALUES[key] = n
    return n


def _value(s, fmt: Format):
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
        if _FRACTION.match(m.group("whole").strip()):
            return None
        whole = value(m.group("whole"), fmt)
        if isinstance(whole, (int, float)) and not isinstance(whole, bool):
            return whole - frac if whole < 0 else whole + frac
        return None
    t = _SPACE.sub("", s)
    t = re.sub(r"(?<=\d)\[\(\d+\)\]$", "", t)
    t = re.sub(r"^\+", "", t).replace("−", "-").replace("–", "-")
    neg = t.startswith("-")
    n = _unsigned(t[1:] if neg else t, fmt)
    if n is None:
        return None
    return -n if neg else n


_FIG_CHARS = r"\s\d.,\-–—‒−()\[\]/?¹²³⁴*+%'’:;"
FIG = re.compile(f"[{_FIG_CHARS}]*\\d[{_FIG_CHARS}]*")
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
    return bool(figure_re(fmt).fullmatch(v or ""))


# print-fact: a vision reader that does not make out a digit may write a character that looks like it: '78!' for 781
STRAY_DIGIT = {"!": "1", "¡": "1", "|": "1", "l": "1", "I": "1", "O": "0", "o": "0", "S": "5", "B": "8", "Z": "2", "G": "6",
               "b": "6", "g": "9", "q": "9"}
# print-fact: a code ('10B') or a word prints letters beside digits, never '!', '¡' or '|'
STRAY_SYMBOLS = "!¡|"


def stray_figure(v, fmt=None) -> dict | None:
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
        j, k = i, i
        while j > 0 and body(s[j - 1]):
            j -= 1
        while k < len(s) - 1 and body(s[k + 1]):
            k += 1
        run = s[j:k + 1]
        if not re.search(r"\d", run):
            # print-fact: a lone 'I' or 'O' beside a figure ('I 1937') is a word or a numeral, not a digit
            return None
        if s[i] not in STRAY_SYMBOLS:
            letters = True
            if i == j or i == k:
                edge = True
    reads = []
    whole = "".join(STRAY_DIGIT.get(ch, ch) for ch in s)
    dropped = "".join(ch for i, ch in enumerate(s) if i not in at or ch not in STRAY_SYMBOLS or not (
        i == 0 or i == len(s) - 1 or _SPACE.match(s[i - 1]) or _SPACE.match(s[i + 1])))
    dropped = "".join(STRAY_DIGIT.get(ch, ch) for ch in dropped).strip()
    # print-fact: a '|' at a figure's edge is a printed rule read in as often as a 1
    rule_edge = any(s[i] == "|" and (i == 0 or i == len(s) - 1) for i in at)
    for r in ([dropped, whole] if rule_edge else [whole, dropped]):
        if r and r not in reads and value(r, fmt) is not None and re.search(r"\d", r):
            reads.append(r)
    if not reads:
        return None
    return {"text": s, "stray": "".join(s[i] for i in at), "reads": reads, "values": [value(r, fmt) for r in reads],
            "letters": letters, "edge_letter": edge}


def not_a_figure(v, fmt=None) -> bool:
    s = str(v or "").strip()
    if not s or "?" in s or not re.search(r"\d", s):
        return False
    return value(s, fmt) is None


_RUN = r"\d{1,3}(?:[.,'   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_RUNS: dict = {}


def runs_re(fmt=None) -> re.Pattern:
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
    fmt = coerce(fmt)
    extra = "".join(sorted({ch for m in [*fmt.thousands, fmt.decimal or "", *(m for m, _ in fmt.parts)] for ch in m} - set(".,")))
    return bool(re.fullmatch(r"[\d\s.,()*\-" + re.escape(extra) + "]+", v or "x")) and bool(re.search(r"\d", v or ""))


_CLEAN = r"\d{1,3}(?:[ .,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_CLEANS: dict = {}


def _parted_rx(fmt: Format) -> str:
    head = r"(?:" + _group(fmt) + r"|\d*)"
    return head + "".join(re.escape(m) + r"\d{%d}" % len(str(r - 1)) for m, r in fmt.parts)


def clean_re(fmt=None) -> re.Pattern:
    fmt = coerce(fmt)
    key = (fmt.thousands, fmt.parts)
    if key not in _CLEANS:
        _CLEANS[key] = re.compile((_parted_rx(fmt) + "|" if fmt.parts else "") + _CLEAN)
    return _CLEANS[key]


_KEYED = r"\(?-?\d+(?:[., \u2009\u00a0]\d{3})*(?:[.,]\d{1,2})?\)?|-|—|\.\.\."


def keyed_figure_rx(fmt=None) -> str:
    fmt = coerce(fmt)
    return (r"-?" + _parted_rx(fmt) + "|" if fmt.parts else "") + _KEYED


def regroup(digits: str, like: str, fmt=None) -> str:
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
        # a comma groups thousands too where the book's way says so and it is not its decimal mark ('11,433,823')
        marks = "    ." + ("," if "," in fmt.thousands and fmt.decimal != "," else "")
        m = re.search(r"\d([\s" + re.escape(marks) + r"])\d{3}", like)
        sep = m.group(1) if m else None
    if not sep:
        return digits + tail
    out = ""
    while len(digits) > 3:
        out, digits = sep + digits[-3:] + out, digits[:-3]
    return digits + out + tail
