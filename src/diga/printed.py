from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass

from . import marks as M

PARTS = ("figure", "separators", "key-or-digit", "key", "mark", "bracket", "apart", "text")
FIGURE_PARTS = ("figure", "separators", "key-or-digit")
SYMBOLS = "*†‡§"
SUP = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789"))
FRACTIONS = "½¼¾⅛⅜⅝⅞"
DASHES = "-‐‑–—−‒―_"
DASH = "—"
DOTS = "..."
DITTO = "〃"
WRAPPED = re.compile(r"\(\s*[*†‡§]*\s*[-−]?\d[^()]*\)|\[\s*[-−]?\d[^\[\]]*\]")
APART = re.compile(r"\[\(\s*(\d[^()]*)\)\]")
_DOTS = re.compile(r"(?:[.·•]\s*){2,}|[…⋯]+")
DITTOS = "»”\"„〃"
_DITTO = re.compile(r"[»”\"„〃]+|[Dd]o\.*|[Ii]d(?:em)?\.*")
_SPACES = re.compile(r"[\s\u00a0\u2009\u202f]+")
_R0, _R1 = "\x01", "\x02"
_SYM = re.escape(SYMBOLS)
# print-fact: a footnote key printed before a figure is one or two digits or a letter closed by a bracket ('2)', '(1)', '2,4)'), a run of one symbol ('*', '**)'), or a number glued to a symbol before the figure ('2 *750')
_LEAD = re.compile(r"\s*(?:" + _R0 + r"([^" + _R1 + r"]*)" + _R1 + r"|\(\s*(\d{1,2}|[a-z]|[" + _SYM + r"]+)\s*\)(?=\s*\S)|(\d{1,2}(?:\s*,\s*\d{1,2})*)\)"
                   r"|([a-z])\)|([" + _SYM + r"]+\)?)|(\d{1,2})(?=\s?[" + _SYM + r"]\s?\d))")
# print-fact: a footnote key printed after a figure stands apart from it by a space ('125 1)', '20.217 2)'), or is a symbol, glued or not ('125*')
_TRAIL = re.compile(r"(?:" + _R0 + r"([^" + _R1 + r"]*)" + _R1 + r"|(?<=\s)\(?(\d{1,2}(?:\s*,\s*\d{1,2})*|[a-z])\)|([" + _SYM + r"]+\)?))\s*$")
_CARET = re.compile(r"^\^(?=\(?\d{1,2}(?:\s*,\s*\d{1,2})*\))")
_AFTER_KEY = re.compile(r"^[.,;:]\s+(?=\S)")
_TYPE_SPAN = re.compile(r"(?<![*\w])(\*{1,2})([^\W\d_][^*]*?[^\s*])\1(?![*\w])")
VULGAR = {"1/2": "½", "1/4": "¼", "3/4": "¾", "1/8": "⅛", "3/8": "⅜", "5/8": "⅝", "7/8": "⅞"}
_SLASHED = re.compile(r"(?<![\d/])\s*\b(" + "|".join(VULGAR) + r")\b(?![\d/])")
RAISED_SUP = SUP | {"⁽": "(", "⁾": ")"}
WRAPS = ("", ")", "( )", "[ ]")
_LEADERS = re.compile(r"^(?:\.\s*){2,}|^[…⋯]+\s*|\s+(?:\.\s*)+$|(?:\.\s*){2,}$|[…⋯]+$")


@dataclass(frozen=True)
class Printed:
    text: str
    figure: str = ""
    keys: tuple = ()
    marks: tuple = ()
    bracket: str = ""
    apart: str = ""
    rest: str = ""
    type: str | None = None
    markup: tuple = ()
    where: tuple = ()
    looked: bool = False
    own: tuple = ()
    forms: tuple = ()

    @property
    def digits(self) -> str:
        return re.sub(r"[^\d?" + FRACTIONS + r"]", "", self.figure)

    @property
    def sign(self) -> str:
        return "-" if self.figure.startswith("-") else ""

    @property
    def words(self) -> str:
        t = unicodedata.normalize("NFKD", self.rest)
        t = "".join(DITTO if ch in DITTOS else ch for ch in t)
        return "".join(ch for ch in t if not unicodedata.combining(ch) and (ch.isalnum() or ch in "%‰#№" + DITTO or unicodedata.category(ch)[0] == "S")).casefold()

    def view(self) -> dict:
        out = {"figure": self.figure}
        for k in ("keys", "marks", "bracket", "apart", "rest", "type", "markup", "where"):
            v = getattr(self, k)
            if v:
                out[k] = list(v) if isinstance(v, tuple) else v
        if self.forms:
            out["forms"] = [{"key": k, "raised": r, "wrap": w} for k, r, w in self.forms]
        return out


def _raised(tok: str) -> str:
    return f" {_R0}{tok}{_R1} "


def _math(s: str, mk: list, parts: tuple) -> str:
    if "$" in parts:
        if "\\" not in s and "^{" not in s:
            return s
    elif not (re.search(r"\$[^$]*\$", s) or "\\" in s or "^{" in s):
        return s
    mk.append("math")
    if "$" not in parts:
        s = s.replace("$", " ")
    s = re.sub(r"\\(?:ast|star)\b", "*", s)
    s = re.sub(r"\\(?:mathrm|text|mathbf|textit|mathit|textbf)\s*\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\[,;: !]", " ", s)
    s = re.sub(r"\^\s*\{+\s*([^{}]*?)\s*\}+", lambda m: _raised(m.group(1)), s)
    s = re.sub(r"\^\s*([0-9a-z*†])", lambda m: _raised(m.group(1)), s)
    s = re.sub(r"_\s*\{+\s*([^{}]*?)\s*\}+", r" \1 ", s)
    return s.replace("{", " ").replace("}", " ")


def _split(tok: str) -> list[str]:
    return M.tokens(tok) or [tok.strip()]


def _sort(toks, keys: list, marks: list) -> None:
    for k in toks:
        k = str(k).strip()
        if k:
            (marks if set(k) <= set(SYMBOLS) else keys).append(k)


def _wrap_of(raw: str) -> str:
    t = "".join(RAISED_SUP.get(ch, ch) if ch in "⁽⁾" else ch for ch in str(raw).replace("^", "").strip())
    if t.startswith("(") and t.endswith(")"):
        return "( )"
    if t.startswith("[") and t.endswith("]"):
        return "[ ]"
    return ")" if t.endswith(")") else ""


def _take(raw: str, raised: bool, keys: list, marks: list, forms: list, wrap: str | None = None) -> None:
    _sort(_split(raw), keys, marks)
    for group in re.split(r"(?<![,˒‚])\s+", str(raw).strip()):
        up = raised or "^" in group or any(ch in RAISED_SUP for ch in group)
        for k in M.tokens(group) or ([group.strip()] if group.strip() and not M.tokens(raw) else []):
            forms.append((str(k).strip(), up, _wrap_of(group) if wrap is None else wrap))


def _figure(core: str, fmt) -> tuple[str, str]:
    t = _SPACES.sub(" ", core).strip()
    if not t:
        return "", ""
    if set(t) <= set(DASHES):
        return DASH, ""
    if _DOTS.fullmatch(t):
        return DOTS, ""
    if _DITTO.fullmatch(t):
        return DITTO, ""
    if not re.search(r"[\d" + FRACTIONS + r"]", t) and not ("?" in t and set(t) <= set("?.,'  $-")):
        return "", t
    t = _LEADERS.sub("", t).strip()
    t = _SLASHED.sub(lambda m: VULGAR[m.group(1)], t)
    own = set(".,·' ?" + FRACTIONS) | {ch for m, _ in fmt.parts for ch in m} | {ch for m in fmt.none for ch in m}
    first = re.search(r"[\d?" + FRACTIONS + r"]", t)
    last = max(i for i, ch in enumerate(t) if ch.isdigit() or ch in "?" + FRACTIONS)
    start = first.start()
    while start and t[start - 1] in own - {" ", "?"}:
        start -= 1
    sign = re.search(r"([-−+])\s*$", t[:start])
    if sign and not t[:sign.start()].strip():
        start = sign.start()
    span = t[start:last + 1]
    while last + 1 < len(t) and t[last + 1] in {ch for m in fmt.none for ch in m}:
        last += 1
        span = t[start:last + 1]
    sign = "-" if span[0] in "-−" else ""
    body = span[1:].lstrip() if span[0] in "-−+" else span
    if not re.search(r"[^\W\d_]", span):
        own |= set(DASHES) - {"_"}
    fig = sign + "".join(ch for ch in body if ch.isdigit() or ch in own)
    rest = t[:start] + "".join(ch for ch in body if not (ch.isdigit() or ch in own)) + t[last + 1:]
    fig = re.sub(f"[{DASHES[1:-1]}]", "-", fig[:1]) + re.sub(f"[{DASHES}]", "-", fig[1:])
    fig = fig.replace("·", ".")
    fig = re.sub(r"\s*([.,'-])\s*", r"\1", fig.strip())
    fig = re.sub(r"(?<=\d) (?=\d{3}(?!\d))", "", fig)
    fig = re.sub(r" +", " ", fig)
    fig = re.sub(r"\s+(?=[" + FRACTIONS + r"])", "", fig)
    return fig, " ".join(rest.split())


def _unwrap(s: str, bracket: str) -> tuple[str, str]:
    if not bracket and WRAPPED.fullmatch(s):
        return s[1:-1].strip(), "[ ]" if s.startswith("[") else "( )"
    return s, bracket


@functools.lru_cache(maxsize=200_000)
def _read(text: str, set_aside: str | None, marked: str | None, fmt, looked: bool) -> Printed:
    s = str(text or "").strip()
    keys: list = []
    mks: list = []
    forms: list = []
    mk: list = []
    where: list = []
    apart = ""
    parts = tuple(m for m, _ in fmt.parts)
    m = re.search(r"\[([^\[\]]*)\]\s*$", s)
    if m and re.search(r"\d", s[:m.start()]):
        inner = m.group(1).strip()
        a = APART.fullmatch(f"[{inner}]")
        if a:
            apart = re.sub(r"\D", "", a.group(1))
            s = s[:m.start()].strip()
        elif M.tokens(inner):
            _take(inner, False, keys, mks, forms)
            where.append("set aside")
            s = s[:m.start()].strip()
    s = _math(s, mk, parts)
    if re.search(r"\^[^\^\s][^\^]*\^", s):
        mk.append("raised")
        s = re.sub(r"\^([^\^]+)\^", lambda x: _raised(x.group(1)), s)
    ty = None
    w = re.fullmatch(r"(\*{1,2})([^*].*?[^*]|[^*])\1", s.strip())
    if w and re.search(r"\d", w.group(2)):
        ty = "bold" if len(w.group(1)) == 2 else "italic"
        mk.append(ty)
        s = w.group(2)
    if re.search(r"[^\W\d_]", s):
        s, n = _TYPE_SPAN.subn(r"\2", s)
        if n:
            mk.append("italic")
    if any(ch in SUP for ch in s):
        mk.append("superscript")
        s = re.sub(r"([⁽(]?)([⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:\s*[˒,‚]\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*)([⁾)]?)",
                   lambda x: _raised("(" * bool(x.group(1)) + "".join(SUP.get(c, ",") for c in x.group(2) if c in SUP or c in "˒,‚")
                                     + ")" * bool(x.group(3))), s)
    s = " ".join(s.split())
    bracket = ""
    s, bracket = _unwrap(s, bracket)
    while True:
        s0 = s
        s = _CARET.sub("", s)
        x = _LEAD.match(s)
        if x and x.end():
            g = next(i for i, g in enumerate(x.groups()) if g is not None)
            raw = x.group(g + 1)
            _take(raw, g == 0, keys, mks, forms, None if g in (0, 4) else ("( )", ")", ")", None, "")[g - 1])
            where.append("raised" if x.group(1) is not None else "before")
            s = _AFTER_KEY.sub("", s[x.end():].strip())
        x = _TRAIL.search(s)
        if x and x.start() < len(s):
            g = next(i for i, g in enumerate(x.groups()) if g is not None)
            _take(x.group(g + 1), g == 0, keys, mks, forms, None if g != 1 else "( )" if x.group(0).lstrip().startswith("(") else ")")
            where.append("raised" if x.group(1) is not None else "after")
            s = s[:x.start()].strip()
        s, bracket = _unwrap(s, bracket)
        if s == s0:
            break
    if _R0 in s:
        for t in re.findall(_R0 + r"([^" + _R1 + r"]*)" + _R1, s):
            _take(t, True, keys, mks, forms)
        where.append("raised")
        s = re.sub(_R0 + r"[^" + _R1 + r"]*" + _R1, " ", s).strip()
    if set_aside and str(set_aside).strip():
        _take(str(set_aside), False, keys, mks, forms)
        where.append("set aside")
    fig, rest = _figure(s, fmt)
    if marked:
        from . import legend
        ty = legend.type_of(marked) or ty
        up = {k for k, r, _ in _read(str(marked), None, None, fmt, False).forms if r} if marked != text else set()
        forms = [(k, r or k in up, w) for k, r, w in forms]
    return Printed(text=str(text or ""), figure=fig, keys=tuple(keys), marks=tuple(mks), bracket=bracket, apart=apart, rest=rest,
                   type=ty, markup=tuple(dict.fromkeys(mk)), where=tuple(dict.fromkeys(where)), looked=bool(looked and (keys or mks)),
                   own=tuple(ch for m in parts for ch in m), forms=tuple(forms))


def read(text, set_aside: str | None = None, marked: str | None = None, fmt=None, looked: bool = False) -> Printed:
    from . import numfmt
    return _read(str(text if text is not None else ""), set_aside or None, marked or None, numfmt.coerce(fmt), bool(looked))


def _glue(x: Printed, y: Printed) -> str | None:
    if y.keys or x.digits == y.digits or not (x.digits or x.words):
        return None
    ks = [k for k in x.keys if k.isdigit()]
    for g in dict.fromkeys(["".join(ks), "".join(reversed(ks)), *ks]):
        if g and y.digits == g + x.digits:
            return "spelled" if not x.digits and x.words and x.words == y.words else "glued"
    pre = y.digits[:len(y.digits) - len(x.digits)]
    if x.digits and (x.keys or x.marks) and not y.marks and y.digits.endswith(x.digits) and 0 < len(pre) <= 3:
        return "read as a digit"
    return None


def _mark_read(a: Printed, b: Printed) -> bool:
    own = set(a.own) | set(b.own)
    if not own or len(a.figure) != len(b.figure):
        return False
    off = [(x, y) for x, y in zip(a.figure, b.figure) if x != y]
    return bool(off) and all((x in own) != (y in own) and "?" not in (x, y) for x, y in off)


def differ(a: Printed, b: Printed) -> tuple:
    out = set()
    run, holder = None, None
    for x, y in ((a, b), (b, a)):
        run = _glue(x, y)
        if run:
            holder = x
            break
    if run:
        if run != "spelled" and not holder.looked:
            out.add("key-or-digit")
        elif run == "read as a digit":
            out.add("key")
        if run != "read as a digit" and sorted(set(a.marks)) != sorted(set(b.marks)):
            out.add("mark")
    else:
        if a.figure != b.figure:
            out.add("separators" if (a.digits and a.digits == b.digits and a.sign == b.sign) or _mark_read(a, b) else "figure")
        if sorted(set(a.keys)) != sorted(set(b.keys)):
            out.add("key")
        if sorted(set(a.marks)) != sorted(set(b.marks)):
            out.add("mark")
    if a.bracket != b.bracket:
        out.add("bracket")
    if a.apart != b.apart:
        out.add("apart")
    if a.words != b.words:
        out.add("text")
    return tuple(p for p in PARTS if p in out)


def same(a, b, fmt=None) -> bool:
    return not differ(read(a, fmt=fmt), read(b, fmt=fmt))


def same_figure(a, b, fmt=None) -> bool:
    return not set(differ(read(a, fmt=fmt), read(b, fmt=fmt))) & set(FIGURE_PARTS)


def _fits(held: Printed, other: Printed) -> bool:
    if "?" not in held.digits or not other.digits:
        return False
    return re.fullmatch("".join(r"\d?" if ch == "?" else re.escape(ch) for ch in held.digits), other.digits) is not None


def doubt(current: Printed, other: Printed) -> tuple:
    silent = {"key"} if not other.keys else set()
    silent |= {"mark"} if not other.marks else set()
    if _fits(current, other):
        silent |= {"figure", "separators"}
    return tuple(p for p in differ(current, other) if p not in silent)


def same_number(a, b, fmt=None) -> bool:
    from . import numfmt
    pa, pb = read(a, fmt=fmt), read(b, fmt=fmt)
    every = set(differ(pa, pb))
    if not pa.digits or not pb.digits:
        return not every
    if pa.words != pb.words:
        return False
    parts = every & set(FIGURE_PARTS)
    if not parts:
        return True
    if parts != {"separators"} or not numfmt.same_spacing(a, b):
        return False
    x = numfmt.value(a, fmt)
    return x is not None and x == numfmt.value(b, fmt)


def agree(a: Printed, b: Printed) -> bool:
    return not doubt(a, b) or not doubt(b, a)


def form_of(p: Printed) -> dict:
    return {k: (r, w) for k, r, w in p.forms if not set(k) <= set(SYMBOLS)}


def forms_differ(a: Printed, b: Printed) -> tuple:
    fa, fb = form_of(a), form_of(b)
    return tuple(k for k in fa if k in fb and fa[k] != fb[k])


def form_name(raised: bool, wrap: str) -> str:
    return ("raised " if raised else "on the line ") + (wrap or "bare")


FORM_NAMES = {form_name(r, w): (r, w) for r in (True, False) for w in WRAPS}


def parse_form(text) -> tuple | None:
    return FORM_NAMES.get(" ".join(str(text or "").split()))


def convention(slug: str) -> tuple | None:
    from . import lib
    return parse_form(((lib.source(slug).get("facts") or {}).get("keys") or {}).get("value"))


def off_convention(p: Printed, conv: tuple | None) -> tuple:
    if not conv:
        return ()
    return tuple(k for k, f in form_of(p).items() if f != tuple(conv))


_KEYRUN = r"\^[^^\s]{1,12}\^|[⁽(]?[\d⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2}(?:\s*,\s*[\d⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})*[⁾)]?|\(?[a-z]\)"
_TEXT_KEY = re.compile(r"^\s*(?P<a>" + _KEYRUN + r")(?=\s*[" + _SYM + r"]*\s*[-−(]?\d)|(?<=[^\W\d_]|\s)(?P<b>" + _KEYRUN + r")(?=[\s.…·]*$)")
_SUP_RUN = re.compile(r"[⁽]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[˒,‚][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*[⁾]?")


def as_markup(key: str | None) -> str | None:
    if key is None:
        return None
    return _SUP_RUN.sub(lambda m: "^" + "".join(RAISED_SUP.get(c, ",") for c in m.group(0)) + "^", str(key))


def respell(key: str, form: tuple) -> str | None:
    raised, wrap = form
    out = []
    for group in re.split(r"(?<![,˒‚])\s+", str(key or "").strip()):
        toks = M.tokens(group)
        if not toks:
            return None
        pieces, run = [], []

        def flush():
            if run:
                body = ",".join(run)
                w = {"": body, ")": body + ")", "( )": f"({body})", "[ ]": f"[{body}]"}[wrap]
                pieces.append(f"^{w}^" if raised else w)
                run.clear()
        for t in toks:
            if set(t) <= set(SYMBOLS):
                flush()
                pieces.append(t)
            else:
                run.append(t)
        flush()
        out.append("".join(pieces))
    return " ".join(out) or None


def respell_text(text: str, form: tuple, fmt=None) -> str | None:
    s = str(text or "")
    m = _TEXT_KEY.search(s)
    if not m:
        return None
    g = "a" if m.group("a") else "b"
    new = respell(m.group(g), form)
    if new is None:
        return None
    out = s[:m.start(g)] + new + s[m.end(g):]
    if out == s:
        return None
    a, b = read(s, fmt=fmt), read(out, fmt=fmt)
    if differ(a, b) or sorted(a.keys) != sorted(b.keys):
        return None
    return out
