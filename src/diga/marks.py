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
_SEP = re.compile(r"[\s,;()]*")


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
