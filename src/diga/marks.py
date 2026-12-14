"""The footnote marks a key prints: one parser for every place a key is read.

A key is what a reading set aside beside a figure (`3)`, `(1)`, `*`), a notes element's key cell, or the `[key]` that
`dig-a show --lines` writes after a figure, a label or a heading and `dig-a import --lines` reads back. A key can print several
marks at once: '3) *' (the note 3 and the asterisk note), '6,7)', '12) 13)', '3,4) *', 'b *)', '(7) (1)'. Each leads to its own
note (R36), so a key is read as all of its marks, in the order printed. Before this parser, footnote_links split on ',' and ';' only
(fao-crops-1952: 168 keys such as '14) *' gave no mark, so their cells linked to no note) and import --lines took one mark ('269[4) *]'
stayed text in the cell).

A mark is a number of one or two digits, a run of one symbol (`*`, `**`, `†`, `††`, `‡`, `§`: a doubled symbol is a mark of its own,
the note `**` is not the note `*`), a run of superscript digits (read as the number: '¹²' is 12), or one lower-case letter standing
alone. Marks are set apart by spaces, commas, semicolons and brackets. A key with anything else in it (a word, 'NOTE', a number of
three digits, a full stop) is not read as marks at all: [] (a note keyed by a word is a general note, which no mark leads to).

The same mark printed twice in one key ('† †', two daggers set apart) is given twice, as printed; whoever links marks to notes
links each note once (viewer.footnote_links).
"""
from __future__ import annotations

import re

SUP = str.maketrans("¹²³⁴⁵⁶⁷⁸⁹⁰", "1234567890")
_DIG = "0-9¹²³⁴⁵⁶⁷⁸⁹⁰"
_TOKEN = re.compile(rf"(?<![{_DIG}])\d{{1,2}}(?![{_DIG}])|\*+|†+|‡+|§+|(?<![{_DIG}])[¹²³⁴⁵⁶⁷⁸⁹⁰]{{1,2}}(?![{_DIG}])"
                    r"|(?<![A-Za-zÀ-ɏ])[a-z](?![A-Za-zÀ-ɏ])")
_SEP = re.compile(r"[\s,;()⁽⁾^]*")


def tokens(key: str | None) -> list[str]:
    """Every mark a key prints, in order: '3) *' -> ['3', '*'], '6,7)' -> ['6', '7'], '12) 13)' -> ['12', '13'], '(1)' -> ['1'],
    '10,13)' -> ['10', '13'], '**)' -> ['**'], '† †' -> ['†', '†'], '⁵' -> ['5'], 'NOTE' -> []."""
    s = (key or "").strip()
    out, at = [], 0
    for m in _TOKEN.finditer(s):
        if not _SEP.fullmatch(s[at:m.start()]):
            return []                      # something between the marks that is not a separator: not a key of marks
        out.append(m.group(0).translate(SUP))
        at = m.end()
    if not out or not _SEP.fullmatch(s[at:]):
        return []
    return out


# ---- R103: marks printed in a label, a cell, a header cell or a heading line, in the forms the notes' own keys use -------------

_STOP = set(" \t\n()[]{}.,;:!?'\"«»—–-/\\|=<>…·_")        # characters that are never a symbol mark of their own


def _token(s: str, i: int) -> tuple[str, str, int] | None:
    """One mark printed at s[i]: (inner, form, end). Forms: 'B' '(a)', 'C' 'a)' or '* )', 'bare' '*' (a symbol only)."""
    n = len(s)
    if i >= n:
        return None
    raised = re.match(r"⁽?([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})⁾?", s[i:])
    if raised:
        return raised.group(1).translate(SUP), "S", i + raised.end()
    if s[i] == "(":
        j = i + 1
        while j < n and s[j] in " \t":
            j += 1
        k = j
        while k < n and s[k] not in _STOP:
            k += 1
        inner, e = s[j:k], k
        while e < n and s[e] in " \t":
            e += 1
        if inner and e < n and s[e] == ")":
            return inner, "B", e + 1
        return None
    if s[i].isalnum():
        k = i
        while k < n and s[k].isalnum():
            k += 1
    elif s[i] not in _STOP:
        k = i
        while k < n and s[k] == s[i]:
            k += 1                                   # a run of one symbol: '**' is a mark of its own, not '*' twice
    else:
        return None
    inner, e = s[i:k], k
    while e < n and s[e] in " \t":
        e += 1
    if e < n and s[e] == ")":
        return inner, "C", e + 1
    if not s[i].isalnum():
        return inner, "bare", k
    return None


# print-fact: a raised 2 or 3 glued to a unit of length is its square or cube (m², km³), not a footnote key
_UNIT = re.compile(r"(?<![^\W\d_])(?:[kcdm]?m|sq\.? ?[a-z]+|ft|in|yd|mi)\.?$")
# print-fact: a raised character glued to a word in capitals, or followed by a point, belongs to an abbreviation ('Hect¹.', 'B.H¹.I.K.', 'MERCU¹')
_ABBREV = re.compile(r"(?:\b[A-ZÀ-Þ]{2,}\.?)$")


def _abbreviation(prev: str, after: str) -> bool:
    return bool(prev[-1:].isalpha() and (after[:1] == "." or _ABBREV.search(prev)))


_CARETS = re.compile(r"(?<!\\)\^([^^\s][^^]{0,11})(?<!\\)\^")
_TAIL = re.compile(r"(?:\s*\([^()]*\)|[\s.,;:)\]…·])*")                     # '3).', '6))', '5) (concluded)', 'b) . . . .'
_FIGURE_AFTER = re.compile(r"\s+(?:[-+−(]?\s*\d|\.\.\.|…|-\s*$)")           # 'a) 1.234', '§) ...': a key before the figure
_TEXT_AFTER = re.compile(r"\s*(?:$|[.,;:)\]—–\-]|\n)")


def printed(text: str | None, keys, mode: str = "label") -> list[str]:
    """R103: the footnote marks printed in a label, a cell or a heading line, of the keys the table's notes print (`keys`: the
    marks of the notes it can lead to, as cite.note_keys gives them). Whatever the keys are ('a', 'b', '§', '*', '**', '1', a
    symbol of the book's own), in any of their printed forms: 'a)', '(a)', '* )', a symbol bare; several on one label
    ('États-Unis ** a)'); a label that is only a mark ('b)'). The page's keys decide which letters or symbols are marks; the form
    decides that it is printed as one:

      - a letter or a number is a mark only set apart by a space (never glued to a word or a figure: 'person(s)', '12a)' are not)
        and closed by a bracket ('a)', '(a)'); a number only after a word ('Zone 2)', never '(1950 2)': numbers in other places are
        found as before), a 'k)' not when it closes a bracket opened before it ('(Annam a)');
      - a symbol may be glued ('Totaux§)', 'Hawaii*') and stand bare, but bare and set apart only at the end;
      - `mode` 'label' (a table's label or cell): the marks end the text, then only punctuation, leader dots, closing brackets or
        a remark in brackets ('Belgique 2) . . .', 'AGAVES 5) (concluded)'); or they open a cell before its figure ('a) 1.234');
        'text' (a heading, a line of running text, a page's head): wherever they stand, followed by the end, punctuation or a
        dash ('SUPERFICIE *), PRODUCTION'); a symbol closed by a bracket also before a word. A letter followed by a word is an
        item of a list ('a) le blé'), never a mark.
    In the order printed, each once."""
    s = str(text or "")
    keys = {str(k) for k in keys or () if k}
    if not s.strip() or not keys:
        return []
    out: list[str] = []
    for m in _CARETS.finditer(s):
        toks = tokens(m.group(1))
        prev = s[:m.start()]
        if toks and all(t in keys for t in toks) and not prev[-1:].isdigit() \
                and not (m.group(1).strip() in ("2", "3") and _UNIT.search(prev)) and not _abbreviation(prev, s[m.end():]) and (prev.strip() or re.match(r"\s*[-+−(]?\d", s[m.end():])):
            out += [t for t in toks if t not in out]
            s = s[:m.start()] + " " * (m.end() - m.start()) + s[m.end():]
    i, n = 0, len(s)
    while i < n:
        t = _token(s, i)
        prev = s[:i]
        if not t or t[0] not in keys or (i and s[i - 1] == s[i] and not s[i].isalnum()) or (i and s[i - 1].isalnum() and s[i].isalnum() and t[1] != "S"):
            i += 1
            continue
        inner, form, end = t
        alnum = inner.isalnum()
        last = prev.split()[-1] if prev.split() else ""
        ok = True
        if alnum and form == "S":
            ok = (not prev or not prev[-1].isdigit()) and not (inner in ("2", "3") and _UNIT.search(prev)) and not _abbreviation(prev, s[end:])
        elif alnum:
            ok = (not prev or prev[-1].isspace()) and form in ("B", "C")
            if inner.isdigit():
                ok = ok and bool(re.search(r"[^\W\d_]", last))
            if form == "C" and prev.count("(") > prev.count(")"):
                ok = False                      # 'k)' closing a bracket opened before it: '(Annam a)', '(1950 2)'
        if not ok:
            i += 1
            continue
        run = [t]
        j = end
        while True:                              # more marks on the same label: 'États-Unis ** a)', '2) *', '5) . . . b)'
            k = j
            while k < n and s[k] in " \t,.":
                k += 1
            u = _token(s, k)
            if not u or u[0] not in keys or (u[0].isalnum() and u[1] == "bare"):
                break
            run.append(u)
            j = u[2]
        rest = s[j:]
        first_bare_apart = run[0][1] == "bare" and prev[-1:].isspace()
        if run[0][1] == "bare" and not re.search(r"\w", prev) and all(u[1] == "bare" for u in run):
            good = False                        # '* * *', a lone '*': bare symbols with no word before them are an ornament
        elif mode == "label":
            good = bool(_TAIL.fullmatch(rest)) or (not prev.strip() and bool(_FIGURE_AFTER.match(rest)) and not first_bare_apart)
            good = good or (not prev.strip() and run[-1][1] == "S" and bool(re.match(r"\s*[-+−(]?\d", rest)))
            # marks before the label's words, as a stub printed on the right sets them ('**) Chine', '**a) United States'): only
            # with a symbol among them and closed by a bracket; a letter alone there is an item of a list ('a) permanently …')
            good = good or (not prev.strip() and any(not u[0].isalnum() for u in run) and run[-1][1] in ("B", "C")
                            and bool(re.match(r"\s*[^\W\d_]", rest)))
        else:
            good = bool(_TEXT_AFTER.match(rest)) and (not first_bare_apart or not rest.strip(" \t.,;:"))
            if not good and not first_bare_apart and not run[-1][0].isalnum() and rest[:1].isspace():
                good = True                    # 'SUPERFICIE *) PRODUCTION': a symbol is a mark before a word too
        if not good:
            i += 1
            continue
        for u in run:
            if u[0] not in out:
                out.append(u[0])
        i = j
    return out


def is_key(key: str | None) -> bool:
    """A string that is a key of marks, all of it: what `figure[key]` in a lines file may hold."""
    return bool(tokens(key))


# `figure[key]`: a figure, a label or a heading with the footnote key set aside beside it, as show --lines writes it
_AFTER = re.compile(r"^(?P<fig>.*\S)\[(?P<key>[^\[\]]+)\]$")


def key_after(v: str | None) -> tuple[str, str] | None:
    """(text, key) of a cell typed `text[key]` whose key is footnote marks ('4[3) *]', '5[6,7)]', 'Chile[2)]'); None otherwise
    ('12[sic]', '66[±]', '95[(125)]': the cell as typed). An empty cell with a key is typed `_[key]`: its text is ''."""
    m = _AFTER.match((v or "").strip())
    if not m or not is_key(m.group("key")):
        return None
    return ("" if m.group("fig") == "_" else m.group("fig")), m.group("key")


def text_key(v: str | None) -> str | None:
    """The key of marks a cell's own text ends in, in show --lines notation ('269[4) *]' -> '4) *'), or None."""
    k = key_after(v)
    return k[1] if k else None


def for_lines(v: str, key: str | None = None) -> str:
    """A cell as `show --lines` writes it so that `import --lines` gives it back whole: its key set aside as `[key]` (an empty cell
    with a key as `_[key]`); a cell whose own text ends in what reads as a key, or is a lone `_`, closed with an empty `[]`
    ('95[(39)]' is written '95[(39)][]': the bracket is the print's, not a key dig-a set aside)."""
    v = (v or "").strip()
    if key:
        return f"{v or '_'}[{key}]"
    if key_after(v) or v == "_" or v.endswith("[]"):
        v += "[]"
    return v


def from_lines_cell(v: str) -> tuple[str, str | None]:
    """The reverse of for_lines: (text, key or None). `95[(39)][]` -> ('95[(39)]', None); `4[3) *]` -> ('4', '3) *');
    `_[4)]` -> ('', '4)'); `269[4) *][4) *]` -> ('269[4) *]', '4) *')."""
    v = (v or "").strip()
    if v.endswith("[]") and len(v) > 2:
        return v[:-2], None
    k = key_after(v)
    if k:
        return k
    return v, None
