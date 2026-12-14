"""R53: transcribed text keeps its printed formatting as markup (docs/markup.md).

One markup for every book, a subset of Pandoc Markdown's inline syntax:

    *italic*   **bold**   [x]{.smallcaps}   [x]{.spaced}   ^sup^   ~sub~   $latex$

A footnote mark printed raised is a superscript holding the key as printed: `^(1)^`, `^1)^`, `^\\*^`.
A literal `* ^ ~ $ [ ] \\` is escaped with a backslash. Inside `$…$` nothing is parsed (LaTeX source).

A cell keeps its plain `value` (sums, checks, exports) and, where the print is formatted, `marked`. The plain text is
`plain(marked)`: the markup taken off, every printed character kept (math keeps its LaTeX source without the dollars).
"""
from __future__ import annotations

import re

VERSION = "markup-1"
CLASSES = ("smallcaps", "spaced", "underline")     # bracketed spans: [text]{.class}
KINDS = ("italic", "bold", "smallcaps", "spaced", "underline", "sup", "sub", "math")
_ESCAPABLE = set("\\*^~$[]{}_`")
_SPAN = re.compile(r"\]\{\.([A-Za-z][\w-]*)\}")
# a reader that writes another class name for the same thing ('[Java]{.italics}', Indisch p346): the class is read as its kind, and any
# other class is kept as its own kind (the text is never left with the braces in it)
_SYNONYM = {"italics": "italic", "emph": "italic", "em": "italic", "i": "italic", "strong": "bold", "b": "bold",
            "small-caps": "smallcaps", "sc": "smallcaps", "smallcap": "smallcaps", "letterspaced": "spaced", "spacing": "spaced",
            "letter-spaced": "spaced", "superscript": "sup", "subscript": "sub", "underlined": "underline"}


def _parse(s: str, i: int, close: str | None) -> tuple[list, int] | None:
    """Nodes from s[i:] up to the closing delimiter `close` (None: the end). Returns (nodes, index after the closer), or None when the
    closer never comes (the opener is then literal text). A node is a str or (kind, [nodes]) or ("math", source)."""
    out: list = []
    buf: list[str] = []

    def flush():
        if buf:
            out.append("".join(buf))
            buf.clear()
    n = len(s)
    while i < n:
        c = s[i]
        if close is not None and s.startswith(close, i) and (close != "*" or not s.startswith("**", i) or _closes_italic(s, i)):
            if close in ("*", "**") and i > 0 and s[i - 1] == " ":
                pass            # '* ' is not a closer (Pandoc: the closer follows a non-space)
            else:
                flush()
                return out, i + len(close)
        if c == "\\" and i + 1 < n and s[i + 1] in _ESCAPABLE | {" "}:
            buf.append(s[i + 1])
            i += 2
            continue
        if close == "]" and c == "]":
            return None          # a bracket closed without its {.class}: not a span
        got = None
        if c == "$" and s.startswith("$$", i):
            got = _display(s, i)
        elif c == "$":
            got = _math(s, i)
        elif c == "*" and s.startswith("**", i) and i + 2 < n and s[i + 2] not in " *":
            r = _parse(s, i + 2, "**")
            got = (("bold", r[0]), r[1]) if r and r[0] else None
        elif c == "*" and i + 1 < n and s[i + 1] not in " ":
            r = _parse(s, i + 1, "*")
            got = (("italic", r[0]), r[1]) if r and r[0] else None
        elif c in "^~" and i + 1 < n and s[i + 1] not in " " + c:
            r = _parse_flat(s, i + 1, c)
            got = (("sup" if c == "^" else "sub", r[0]), r[1]) if r else None
        elif c == "[":
            r = _parse(s, i + 1, "]")
            if r is not None:
                m = _SPAN.match(s, r[1] - 1)
                if m:
                    cls = m.group(1).lower()
                    got = ((_SYNONYM.get(cls, cls), r[0]), m.end())
        if got:
            flush()
            out.append(got[0])
            i = got[1]
            continue
        buf.append(c)
        i += 1
    if close is not None:
        return None
    flush()
    return out, i


def _closes_italic(s: str, i: int) -> bool:
    """At '**' while an italic is open: it closes the italic only when no bold could open here (no later '**')."""
    return s.find("**", i + 2) < 0


def _parse_flat(s: str, i: int, close: str) -> tuple[list, int] | None:
    """Super- or subscript up to `close` on the same line; may hold italic/bold/escapes, never itself."""
    j = i
    while j < len(s):
        if s[j] == "\\" and j + 1 < len(s):
            j += 2
            continue
        if s[j] == "\n":
            return None
        if s[j] == close:
            inner = _parse(s[i:j], 0, None)
            return (inner[0], j + 1) if inner and inner[0] and s[j - 1] != " " else None
        j += 1
    return None


def _math(s: str, i: int):
    """`$…$`: opened by '$' followed by a non-space, closed by '$' after a non-space and not before a digit (Pandoc), so '$ 5' and
    'US$ 3' stay text."""
    if i + 1 >= len(s) or s[i + 1] in " $":
        return None
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "$":
            if s[j - 1] != " " and not (j + 1 < len(s) and s[j + 1].isdigit()):
                return ("math", s[i + 1:j]), j + 1
            return None
        j += 1
    return None


def _display(s: str, i: int):
    """`$$…$$`: a displayed formula (R56), set on its own line; `\\tag{n}` in it is the equation number printed beside it."""
    j = s.find("$$", i + 2)
    while j > 0 and s[j - 1] == "\\":
        j = s.find("$$", j + 2)
    if j < 0 or j == i + 2:
        return None
    return ("display", s[i + 2:j]), j + 2


TAG = re.compile(r"\s*\\tag\*?\{([^}]*)\}")


def display_plain(src: str) -> str:
    """A display's plain text: its LaTeX source with the equation number written as printed, '(3)' for \\tag{3}."""
    m = TAG.search(src)
    return (TAG.sub("", src).strip() + (f" ({m.group(1)})" if m else "")).strip()


def parse(marked: str) -> list:
    """The node tree of a marked text (see the module doc)."""
    return _parse(marked or "", 0, None)[0]


def _plain(nodes) -> str:
    out = []
    for nd in nodes:
        if isinstance(nd, str):
            out.append(nd)
        elif nd[0] == "math":
            out.append(nd[1])
        elif nd[0] == "display":
            out.append(display_plain(nd[1]))
        else:
            out.append(_plain(nd[1]))
    return "".join(out)


def plain(marked: str | None) -> str:
    """The text with the markup taken off and every printed character kept: '*Manado* (m,p)' -> 'Manado (m,p)',
    'Tot. ^(1)^' -> 'Tot. (1)', '$x^2$' -> 'x^2', '5 \\* 3' -> '5 * 3'."""
    if marked is None:
        return ""
    return _plain(parse(marked))


def spans(marked: str) -> list[tuple[str, str]]:
    """Every formatted run as (kind, its plain text), outermost first: '**Tot. ^(1)^**' -> [('bold', 'Tot. (1)'), ('sup', '(1)')]."""
    out: list = []

    def walk(nodes):
        for nd in nodes:
            if isinstance(nd, str):
                continue
            if nd[0] in ("math", "display"):
                out.append(("math", nd[1]))
            else:
                out.append((nd[0], _plain(nd[1])))
                walk(nd[1])
    walk(parse(marked or ""))
    return out


_MARK = re.compile(r"^\(?(?:\d{1,2}|[a-z]|\*{1,3}|†{1,2}|§)\)?$")


def marks(marked: str) -> list[dict]:
    """Footnote marks: superscripts that hold a key ('(1)', '1)', '*', 'a)', '†'), with where they stand in the plain text
    ({mark, start, end}), so they can be linked to their footnote (R36, R52). A raised '2' in 'km^2^' is a mark too by shape; a caller
    that knows the cell is a unit can tell them apart."""
    out: list = []
    pos = 0

    def walk(nodes):
        nonlocal pos
        for nd in nodes:
            if isinstance(nd, str):
                pos += len(nd)
            elif nd[0] == "math":
                pos += len(nd[1])
            elif nd[0] == "display":
                pos += len(display_plain(nd[1]))
            else:
                start = pos
                walk(nd[1])
                text = _plain(nd[1])
                if nd[0] == "sup" and _MARK.match(text.strip()):
                    out.append({"mark": text.strip(), "start": start, "end": pos})
    walk(parse(marked or ""))
    return out


def has_markup(text: str | None) -> bool:
    """True when the text holds any markup (a formatted run or an escape), i.e. plain(text) != text."""
    return bool(text) and plain(text) != text


def escape(text: str) -> str:
    """Plain text made safe to stand in marked text (every markup character escaped)."""
    return re.sub(r"([\\*^~$\[\]])", r"\\\1", text or "")


def agrees(marked: str, value: str) -> bool:
    """Whether a marked text still stands for a cell's value: the same plain text, or the same figure once a footnote key beside it
    is set apart (a reading moves '2) 20.217' to '20.217' and keeps the key: readers.unmark). Spaces in figures are ignored."""
    p = plain(marked).strip()
    v = (value or "").strip()
    if p == v:
        return True
    from .readers import split_key
    fig = split_key(p)
    sq = lambda x: re.sub(r"[   ]", "", x)
    return sq(p) == sq(v) or (fig is not None and sq(fig[0]) == sq(v))
