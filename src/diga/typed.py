"""R111: figures come from the readers; an agent's eye only where the readers disagree, and then with what it saw (`--seen`).

The order of evidence: (1) a reader on the whole table; (2) where a figure is in doubt or the readers disagree, the readers again on a
small crop of the cell (`dig-a crossread`, R108); (3) the agent's own eyes only where they still disagree, saying what is printed.
Typing a whole table by eye is no method for figures: `import` of a table refuses figures that neither the element's content nor any
reading by a reader gives, unless the file says what is printed for each (`// @COL seen: TEXT`) or `--no-reader WHY` says why no reader
can read the table (handwriting, a drawing, a layout every reader fails on after the crops were tried), recorded with the reading.
Text and structure stay editable (`show --lines` and back, `structure`, `role`, `header`, `fix --seen`): figures the record already
holds pass the gate (`new_figures`).

A typed table (reader `import`) carries one note for the whole table. Where it differs from every reading by a vision model, the
typing is in effect a correction of the model's reading, and a correction says what is printed. So, per such cell:

- `disagreements(el)` finds them: the cells of a typed base, not corrected since, whose value differs from the value every vision
  model reading of the element gives for that cell, where either holds a figure (a label, dots, a dash or a unit typed otherwise is
  not asked about). Lines are paired by the figures they share, in order (`match_lines`: not by labels, which a model reading may slide
  a line against its figures, and a table repeats in every block); within a pair of lines, values by the better of position and the
  sequence of values, so a line read shifted by a column (a label read into a figure column, a dropped cell) is paired by its values.
  A line no model line shares a figure with is not compared (`unpaired`).
- `import` (and `adopt` of a typed reading) raises an open doubt `check:typed` on each, unless the file says what is printed there
  (`// @COL seen: TEXT` after the line, recorded as a check against the print). The agent answers each with what is printed:
  `dig-a confirm REF/ROW/COL --seen "…"` (the typing stands), `dig-a fix … --seen "…"`, or leaves it open with a decision.
- `status(el, cell)`: checked against the print (a correction, a check or a settled doubt with what was seen), an open doubt, read
  alike by the readers on a crop, or nothing.
- The typed figures already in the books (R64): the refresh kind `typed` lists those with nothing; `dig-a typed REF --crossread`
  puts the readers on a crop of each first (`catch_up`): where both families read the typed figure a note says what they read (their
  agreement is no check against the print, R108) and a `check:typed` doubt on it closes; where they do not, a doubt `check:typed`
  says what they read, for the agent's eye. Without crossread in this dig-a, `--flag` raises the doubts at once.
"""
from __future__ import annotations

import difflib
import re

from . import lib, numfmt, printed

TYPED = ("import", "agent", "typed")             # an agent typed it from the scan
NOT_MODEL = TYPED + ("ocr", "textlayer")         # every other reader is a vision model (vlm, a local VLM-OCR such as paddle-vl)
FOUND_BY = "check:typed"
SEEN_PREFIX = "seen:"                            # `// @c03 seen: 1.734, the last figure a clear 4` in a lines file
CROSSREAD_NOTE = "R111, the readers on a crop of the cell:"
READERS_NOTE = "R111, both reader families on a crop of the cell read the typed figure:"


def is_model(method: dict) -> bool:
    return (method.get("reader") or "") not in NOT_MODEL


_KEY = re.compile(r"(?:(?<=\s)|^)(?:\(?\d{1,2}\)|\(?[a-z]\)|\*+|[†‡§])(?=\s|$)|\[[^\[\]]*\]|[⁽(]?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2}(?:,[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})*[⁾)]?(?![⁰¹²³⁴⁵⁶⁷⁸⁹]*\s*[/⁄])|\^[^^\s]{1,12}\^(?!\s*/)")


def bare(v: str) -> str:
    """A value without the footnote keys printed beside its figure ('17) 184', '6) 4', '184 *', '20.217[2)]'): the figure."""
    return " ".join(_KEY.sub(" ", (v or "").strip()).split())


def tokens(v: str, fmt) -> set[str]:
    """The keys of what a cell holds, whole and in parts (split on spaces and on lines: two figures read into one cell, two lines of a
    reading merged into one cell, '33 180\\n31 150' in FAO 1952 p96), and without its footnote keys."""
    v = (v or "").strip()
    if not v:
        return set()
    parts = [v, bare(v), *v.split(), *v.splitlines(), *_LEADER.split(v)]
    parts += [p.strip(_EDGE) for p in parts]
    parts += [p.rstrip(_DASH + _EDGE) for p in parts if has_figure(p) and not p.lstrip(_EDGE)[:1] in _DASH]     # a dash printed after a figure ('10.520-', tabgencom's margin rates); not a page number between dashes ('-59-')
    return {numfmt_key(t, fmt) for t in parts if t.strip()}


_DASH = "-–—"
_EDGE = " .,;:'\"”’»«…"         # leader dots and stray quotes at a figure's edge ('...85,000', '64,—"', '7,400 .')
_LEADER = re.compile(r"\s*(?:\.\s*){3,}|…+")     # leader dots between a label and its figure, spaced or not ('1846......142.0')


def held_in(v: str, got: set, fmt) -> bool:
    """Is the figure of a cell among a line's keys (`tokens`): whole, without its keys or edge marks, or every figure in it ('£ 4,500,000',
    '40 to 1', '1846 . . . . 142.0', '0.3 0.9': a label and its figure typed in one cell, two figures in one)?"""
    v = (v or "").strip()
    if any(numfmt_key(x, fmt) in got for x in (v, bare(v), v.strip(_EDGE)) if x):
        return True
    parts = [p.strip(_EDGE) for q in _LEADER.split(v) for p in q.split() if has_figure(p)]
    return bool(parts) and all(numfmt_key(p, fmt) in got for p in parts)


def _held_keys(v: str, fmt) -> tuple[list[str], list[str]]:
    """What `held_in` looks for, worked out once: the keys of the value whole (as is, bare, without edge marks) and of its figures."""
    v = (v or "").strip()
    alts = [numfmt_key(x, fmt) for x in (v, bare(v), v.strip(_EDGE)) if x]
    parts = [numfmt_key(p.strip(_EDGE), fmt) for q in _LEADER.split(v) for p in q.split() if has_figure(p)]
    return alts, parts


def _pair_cells(mine: list[str], theirs: list[str], fmt) -> dict[int, int]:
    """Which value of the model's line is each value of ours: by position, or by aligning the two sequences of values (a line read
    shifted by a column), whichever pairs more equal values; position wins a tie. Only values in the same place of an aligned run
    are paired: what one reading has and the other lacks is paired with nothing."""
    pos = {i: i for i in range(min(len(mine), len(theirs)))}
    a = [numfmt_key(v, fmt) for v in mine]
    b = [numfmt_key(v, fmt) for v in theirs]
    seq = {}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("equal", "replace"):         # between two runs that agree, the values in the same order (as many as both have)
            seq.update((i1 + k, j1 + k) for k in range(min(i2 - i1, j2 - j1)))
    agree = lambda m: sum(1 for i, j in m.items() if printed.same_number(mine[i], theirs[j], fmt) and (mine[i] or "").strip())
    return seq if agree(seq) > agree(pos) else pos


_NKEY: dict = {}         # (value, id of the format) -> (the format, its key): alignments ask the same cells many times


def numfmt_key(v: str, fmt) -> str:
    """A value reduced so that two readings of the same print compare equal in an alignment."""
    k = (v, id(fmt))
    got = _NKEY.get(k)
    if got is not None and got[0] is fmt:
        return got[1]
    from .checks import number
    from .element import _norm
    w = (v or "").strip()
    if w and set(w) <= set("-—–"):
        out = "-"
    else:
        n = number(w, fmt)
        out = f"#{n}" if n is not None else _norm(w)
    if len(_NKEY) > 200_000:
        _NKEY.clear()
    _NKEY[k] = (fmt, out)
    return out


def has_figure(v: str) -> bool:
    """A cell that states a figure, or part of one ('?' for a digit the print does not show): what a disagreement is about. A label,
    leader dots, a dash or a unit typed otherwise than the model read them is no figure changed."""
    v = (v or "").strip()
    return any(ch.isdigit() for ch in v) or bool(v and "?" in v and set(v) <= set("?.,'  $-"))


def figure_cell(v: str, i: int, fmt=None) -> bool:
    """A figure in column `i` of a line: in the label column (0) only a value that reads as a number (a rate, a year printed as the
    line's label); a label with a figure in its words ('75 ter. — Pain spécial', 'over 2 years') is text."""
    from .checks import number
    if re.search(r"[^\W\d_]{3}", v or ""):
        return False                    # words: a heading or a label, wherever it stands ('381 bis B. — Filés …' in a column of its own)
    return has_figure(v) and (i > 0 or number(v, fmt) is not None or set((v or "").strip()) <= set("?.,'  $-0123456789"))


def match_lines(mine: list[list[str]], theirs: list[list[str]], fmt, ordered: bool = True, extra=None) -> dict[int, int]:
    """Which line of another reading is each line of ours, by the figures they share, in order. Labels alone do not pair lines: a
    model reading may slide its labels a line against the figures (tabgencom p66 exp: 'Papiers' beside the figures of 'Tissus de
    laine'), and a table repeats its labels in every block (p113 'Aéronefs' under each country). Two lines score the figures of ours
    printed anywhere on theirs (a cell, or a part of a cell split on spaces: a line read shifted by a column, two figures read into one
    cell), plus a half for the same label; the best order-keeping pairing wins (an alignment, as of two sequences). A pair needs one
    figure alike, or the same label on a line of at most two figures (one figure misread leaves nothing else to pair it by)."""
    km = [[numfmt_key(v, fmt) for v in row] for row in mine]
    kt = [[numfmt_key(v, fmt) for v in row] for row in theirs]
    tt = [{k for v in (row[1:] if len(row) > 1 else row) for k in tokens(v, fmt)} for row in theirs]   # a text reading: its one column
    fm = [[has_figure(v) for v in row] for row in mine]
    hk = [[_held_keys(v, fmt) if f else None for v, f in zip(row, fr)] for row, fr in zip(mine, fm)]     # held_in's keys, once a cell

    def held(x, got):
        alts, parts = x
        return any(k in got for k in alts) or (bool(parts) and all(k in got for k in parts))

    def score(i, j):
        a, b, f = km[i], kt[j], fm[i]
        best = sum(1 for p in range(1, len(a)) if f[p] and (a[p] in tt[j] or held(hk[i][p], tt[j])))
        lab = bool(a and b and a[0] and a[0] == b[0])
        if best == 0 and not (lab and sum(f[1:]) <= 2):
            return 0.0
        return best + (0.5 if lab else 0.0)
    n, m = len(mine), len(theirs)
    if not n or not m:
        return {}
    sc = [[score(i, j) for j in range(m)] for i in range(n)]
    if extra is not None:       # more a caller knows of two lines alike (aligned.py: their labels), added where it is not nothing
        sc = [[s + (extra(i, j) or 0.0) for j, s in enumerate(row)] for i, row in enumerate(sc)]
    if not ordered:         # each line to the line that shares most with it, wherever it stands (lines put back in their order)
        best = {i: max(range(m), key=lambda j: sc[i][j]) for i in range(n)}
        return {i: j for i, j in best.items() if sc[i][j] > 0}
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = max(dp[i + 1][j], dp[i][j + 1], (sc[i][j] + dp[i + 1][j + 1]) if sc[i][j] > 0 else 0.0)
    out, i, j = {}, 0, 0
    while i < n and j < m:
        if sc[i][j] > 0 and dp[i][j] == sc[i][j] + dp[i + 1][j + 1]:
            out[i] = j
            i, j = i + 1, j + 1
        elif dp[i][j] == dp[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def _typed_cells(el, st: dict, evs: list) -> dict[tuple, str]:
    """The cells whose value is the typed base's own: not corrected since, still what the base reading holds there."""
    base = st.get("base")
    if not base:
        return {}
    try:
        rd = el.reading(base)
    except lib.DigaError:
        return {}
    if (rd.get("method") or {}).get("reader") not in TYPED:
        return {}
    at = max((e["n"] for e in evs if e["event"] == "adopt" and e.get("reading") == base), default=0)
    fixed = {(e.get("row"), e.get("col")) for e in evs if e["event"] == "correct" and e["n"] > at}
    own = {r["id"]: r["cells"] for r in rd["rows"]}
    out = {}
    for rid, cells in st["rows"].items():
        for c, v in cells.items():
            if (rid, c) not in fixed and rid in own and (own[rid].get(c) or "") == (v or ""):
                out[(rid, c)] = v or ""
    return out


def _lines(columns: list[dict], rows) -> list[list[str]]:
    """A reading's lines as lists of values in column order (rows: reading rows with `cells`, or the content's {row: cells})."""
    ids = [c["id"] for c in columns]
    cells = rows.values() if isinstance(rows, dict) else [r["cells"] for r in rows]
    return [[c.get(k) or "" for k in ids] for c in cells]


def model_readings(el, evs: list, typed_too: bool = False) -> list[tuple[str, dict]]:
    """The element's readings by a vision model (with `typed_too`: by any reader that is not an agent typing), in the order they were
    made, each once."""
    out, seen = [], set()
    for e in evs:
        if e["event"] != "reading" or e["reading"] in seen:
            continue
        seen.add(e["reading"])
        try:
            rd = el.reading(e["reading"])
        except lib.DigaError:
            continue
        m = rd.get("method") or {}
        if rd.get("rows") and (m.get("reader") not in TYPED if typed_too else is_model(m)):
            out.append((e["reading"], rd))
    return out


def paired(mine: list[list[str]], refs: list[tuple[str, list[list[str]]]], fmt) -> dict[tuple[int, int], list[dict]]:
    """For each cell (line, column index) of `mine`, the value each reference (name, lines) gives for it: lines paired by `match_lines`,
    values within a line by `_pair_cells`. A cell no reference pairs is absent."""
    said: dict[tuple[int, int], list] = {}
    for name, theirs in refs:
        keys = [{k for v in line[1:] for k in tokens(v, fmt)} for line in theirs]
        for i_r, j_r in match_lines(mine, theirs, fmt).items():
            parts = {k for t in theirs[j_r][1:] for k in tokens(t, fmt)}
            near = set().union(*keys[max(0, j_r - NEAR):j_r + NEAR + 1])
            for i, j in _pair_cells(mine[i_r], theirs[j_r], fmt).items():
                said.setdefault((i_r, i), []).append({"reading": name, "value": theirs[j_r][j], "parts": parts, "near": near})
    return said


NEAR = 3            # lines either side where a figure a reading sets on another line than the typing still counts as read


def agrees(v: str, m: dict, fmt=None, mine_near: set | None = None) -> bool:
    """A typed value agrees with a reading's value for its cell (`paired`): the same; or, where the reading read two figures into one
    cell, a figure it has on that line (a merged cell the agent split); or, where the reading left the cell blank, a figure it has on
    that line or a few lines off (a figure it set on the next line, a block's total it put a line early: Mappas p226); or, where the
    typing left the cell blank, the reading's figure is typed a few lines off (`mine_near`). A figure changed is none of these."""
    if printed.same_number(v, m["value"], fmt):
        return True
    w, v = (m["value"] or "").strip(), (v or "").strip()
    if v and len(w.split()) > 1 and numfmt_key(v, fmt) in m.get("parts", ()):
        return True
    words = lambda s: bool(re.search(r"[^\W\d_]{3}", s))
    if v and (not w or not has_figure(w) or (words(w) and not words(v))):
        # the reading has no figure in the cell (blank; dots or a dash: at least three digits typed) or words where the typing has a
        # figure (a label read a column over, iia p401 'India 7)' beside 1,1): read when it has the figure on that line or a few off
        return (not w or words(w) or sum(ch.isdigit() for ch in v) >= 3) and numfmt_key(v, fmt) in m.get("near", ())
    if w and not v and mine_near is not None:
        return numfmt_key(w, fmt) in mine_near
    return False


def disagreements(el, st: dict | None = None, evs: list | None = None) -> dict:
    """The typed cells that differ from every vision model reading of the element, and how many were compared.
    {"cells": [{"row", "col", "typed", "model": [{"reading", "value"}]}], "compared": n, "unpaired": n, "typed": n, "models": [ids]}.
    Only cells where either side holds a figure: a blank typed cell against a figure the model read counts (the agent left out what
    the model saw), and so does a figure typed where the model read nothing."""
    evs = evs if evs is not None else el.events()
    st = st if st is not None else el.state(events=evs)
    fmt = numfmt.of(el.ref.slug, el.ref)
    typed = _typed_cells(el, st, evs)
    out = {"cells": [], "compared": 0, "unpaired": 0, "typed": len(typed), "models": []}
    if not typed:
        return out
    models = model_readings(el, evs)
    out["models"] = [m[0] for m in models]
    if not models:
        out["unpaired"] = len(typed)
        return out
    cols, rids = [c["id"] for c in st["columns"]], list(st["rows"])
    mine = _lines(st["columns"], st["rows"])
    said = paired(mine, [(rid, _lines(rd["columns"], rd["rows"])) for rid, rd in models], fmt)
    mkeys = [{k for v in line[1:] for k in tokens(v, fmt)} for line in mine]
    for i_r, r in enumerate(rids):
        mine_near = set().union(*mkeys[max(0, i_r - NEAR):i_r + NEAR + 1])
        for i, c in enumerate(cols):
            if (r, c) not in typed:
                continue
            v, ms = typed[(r, c)], said.get((i_r, i))
            if not ms:
                out["unpaired"] += 1
                continue
            out["compared"] += 1
            if not figure_cell(v, i, fmt) and not any(figure_cell(m["value"], i, fmt) for m in ms):
                continue                # no figure on either side: a label, dots, a dash or a unit typed otherwise
            if not any(agrees(v, m, fmt, mine_near) for m in ms):
                out["cells"].append({"row": r, "col": c, "typed": v, "model": [{"reading": m["reading"], "value": m["value"]} for m in ms]})
    return out


def _head_line(columns: list[dict], header: list | None) -> list[str]:
    """A reading's printed column heads as one line: a line of periods the agent moves from the head into the body (a block's own
    periods, iia-1938-39 p338-p340) holds the reader's figures, not the agent's."""
    heads = [str(c.get("name") or "") for c in columns] + [str(h.get("text") or "") for h in header or []]
    return [""] + [h.replace(" / ", " ") for h in heads if h.strip()]


def reference_lines(el, sources: list | None = None) -> list[list[list[str]]]:
    """What the readers read that an import may take its figures from: the content and every reading not typed by an agent, with their
    printed heads, of the element itself, of the other elements of its page (mulhall-dictionary-1899 splits the reading of a page column,
    p22/rawL, into its tables by `import`), and of `sources`, elements on other pages the import names (`import --from`)."""
    from .element import Element, all_elements
    els = [el] if el.exists() else []
    try:
        els += [e for e in all_elements(el.ref.slug, retired=True, pages={el.ref.page}) if str(e.ref) != str(el.ref)]
    except Exception:          # noqa: BLE001  (a page with no other parts)
        pass
    els += [s for s in sources or [] if isinstance(s, Element) and str(s.ref) not in {str(e.ref) for e in els}]
    out = []
    for e in els:
        try:
            evs = e.events()
            st = e.state(events=evs)
        except Exception:      # noqa: BLE001
            continue
        if st.get("columns"):
            out.append(_lines(st["columns"], st["rows"]) + [_head_line(st["columns"], st.get("header"))])
        for _, rd in model_readings(e, evs, typed_too=True):
            out.append(_lines(rd["columns"], rd["rows"]) + [_head_line(rd["columns"], rd.get("header"))])
    return out


def new_figures(el, cols: list[dict], rows: list[dict], seen: dict | None = None, sources: list | None = None) -> list[dict]:
    """The figures of a table about to be imported that the record does not hold: cells of the file with a figure that is printed
    on the same line of nothing the readers read (`reference_lines`: the element's content and readings not typed by an agent, those of
    the other elements of its page, of the elements the import names, with their printed heads), and for which the file does not say
    what is printed (`seen`, {(file row id, column id): text}). [{"row", "col", "value"}] in the file's ids: figures written by eye.

    Rebuilding a table's structure is the agent's and passes: a line slid back to its place (lines are paired by the figures they share,
    `match_lines`), a merged cell split (each part is a figure of that line: cells are split on spaces too), a figure moved to another
    column of its line, a heading or a role added, a line of periods moved from the head into the body, a table split out of the reading
    of a page or column. A line the readers missed is new: its figures come from a reader on that line's crop first (`dig-a reread REF
    --box …`, kept as a reading), and then pass."""
    seen = seen or {}
    fmt = numfmt.of(el.ref.slug, el.ref)
    ids = [c["id"] for c in cols]
    mine = _lines(cols, rows)
    refs = reference_lines(el, sources)
    held: dict[int, set] = {}
    for theirs in refs:
        for i_r, j_r in match_lines(mine, theirs, fmt, ordered=False).items():
            got = held.setdefault(i_r, set())
            for cell in theirs[j_r]:
                got.update(tokens(cell, fmt))
    out = []
    for i_r, r in enumerate(rows):
        for i, c in enumerate(ids):
            v = mine[i_r][i]
            if not figure_cell(v, i, fmt) or (seen.get((r["id"], c)) or "").strip():
                continue
            got = held.get(i_r, set())
            if not held_in(v, got, fmt):      # '£ 4,500,000', '40 to 1', '7,400 .', '1860 . . 90 " "'
                out.append({"row": r["id"], "col": c, "value": v})
    return out


def status(el, st: dict, cell: tuple, checked: dict | None = None) -> str:
    """What the record says of a typed cell: 'checked' (what is printed was said: a correction, a check, a settled doubt),
    'doubt' (an open doubt on the cell), 'readers' (both reader families on the cell's crop read the typed figure: R108, no check
    against the print), or 'nothing'."""
    from .viewer import _checked, _k
    checked = checked if checked is not None else _checked(el, st)
    if checked.get(_k(*cell)):
        return "checked"
    if any(i["open"] and i.get("row") == cell[0] and i.get("col") == cell[1] for i in st["issues"].values()):
        return "doubt"
    if any(n.get("row") == cell[0] and n.get("col") == cell[1] and str(n.get("text") or "").startswith(READERS_NOTE) for n in st["notes"]):
        return "readers"
    if by_sum(el, st, cell[0], cell[1]):
        return "sum"
    return "nothing"


def by_sum(el, st: dict, row: str, col: str, extra: list | None = None) -> dict | None:
    """R132: the typed figure closes a believed sum of its table (or of its block over pages) that no other value named for the cell
    closes: arithmetic settles it, whoever typed it; nothing is asked of a reader or an eye. The evidence's `stands`, or None."""
    from . import aligned
    try:
        ev = aligned.evidence(el, st).cell(row, col, extra)
    except Exception:          # noqa: BLE001  (readings that cannot be aligned: no say)
        return None
    return (ev or {}).get("stands") if ev and (ev.get("settled") or {}).get("how") == "sum" else None


def unanswered(el, st: dict | None = None) -> list[dict]:
    """The typed cells that differ from the vision model and say nothing of the print: no check, no correction, no open doubt, and
    no sum that settles the typed figure (R132: status 'sum')."""
    from .viewer import _checked
    evs = el.events()
    st = st if st is not None else el.state(events=evs)
    d = disagreements(el, st, evs)
    if not d["cells"]:
        return []
    chk = _checked(el, st, evs)
    return [x for x in d["cells"] if status(el, st, (x["row"], x["col"]), chk) == "nothing"]


def say(x: dict) -> str:
    models = "; ".join(f"'{m['value']}'" for m in x["model"])
    return f"{x['row']}/{x['col']} typed '{x['typed']}', the vision model read {models}"


def raise_doubts(el, by: str, seen: dict | None = None, out=print) -> dict:
    """After a typed reading became the base: each cell that differs from the vision model is recorded as checked against the print
    when the file said what is printed there (`seen`, {(row, col): text}), else gets an open doubt `check:typed`. Returns counts."""
    seen = seen or {}
    d = disagreements(el)
    n_seen, n_sum, raised = 0, 0, []
    for x in d["cells"]:
        key = (x["row"], x["col"])
        if (seen.get(key) or "").strip():
            el.check_cell(x["row"], x["col"], by, seen[key], note=f"typed from the scan where the vision model read "
                          + ", ".join(f"'{m['value']}'" for m in x["model"]), evidence=["close-look"])
            n_seen += 1
            continue
        if by_sum(el, el.state(), x["row"], x["col"]):          # R132: arithmetic settles it: no doubt is opened
            n_sum += 1
            continue
        said, _ev = _evidence_said(el, x["row"], x["col"])
        iss = el.issue(x["row"], x["col"], f"typed '{x['typed']}' where the vision model read "
                       + ", ".join(f"'{m['value']}' ({m['reading']})" for m in x["model"])
                       + f". {said}A typed figure that differs from the model's is a correction of it, and says what is printed. The "
                       f"readers first, on a crop of the cell (dig-a typed {el.ref} --crossread); where they still disagree, look at the "
                       f"print (dig-a view {el.ref}/{x['row']}/{x['col']}): as typed, dig-a confirm {el.ref}/{x['row']}/{x['col']} "
                       f"--seen \"what is printed\"; otherwise dig-a fix … --seen …", by, found_by=FOUND_BY, why=["readers-differ"],
                       detail={"typed": x["typed"], "model": x["model"]})
        if iss:
            raised.append(x)
    for key in seen:
        if key not in {(x["row"], x["col"]) for x in d["cells"]} and (seen[key] or "").strip():
            r, c = key
            if r in el.state()["rows"] and c in el.state()["rows"][r]:
                el.check_cell(r, c, by, seen[key], evidence=["close-look"])     # said of a cell that agrees: kept all the same
                n_seen += 1
    if d["cells"] or n_seen:
        out(f"  {len(d['cells'])} typed cells differ from every vision model reading ({d['compared']} compared, {d['unpaired']} not paired): "
            f"{n_seen} say what is printed (checked), " + (f"{n_sum} settled by a sum that closes with the typed figure and with no "
                                                             f"other value read (no doubt), " if n_sum else "")
            + f"{len(raised)} doubts raised (check:typed)")
        for x in raised[:12]:
            out(f"    {say(x)}")
        if len(raised) > 12:
            out(f"    … and {len(raised) - 12} more (dig-a typed {el.ref})")
        if raised:
            out(f"  answer each with what is printed: dig-a confirm {el.ref}/ROW/COL --seen \"…\" (or fix); or say it in the file next time: "
                f"`// @COL seen: what is printed` after the line")
    return {"differ": len(d["cells"]), "seen": n_seen, "raised": len(raised), "sum": n_sum}


def _evidence_said(el, row: str, col: str, extra: list | None = None, issue: str | None = None) -> tuple[str, dict | None]:
    """The cell's evidence as a doubt says it before any look (aligned.at_doubt), ready to stand in a reason: 'Before any look: …. '."""
    from . import aligned
    text, ev = aligned.at_doubt(el, row, col, extra, issue)
    return (f"Before any look: {text}. " if text else ""), ev


def crossread_available():
    """dig-a's `crossread` (R108: the readers on a crop of each cell); one place to reach it, so tests can stand in for the readers."""
    from . import crossread
    return crossread


def _model_said(x: dict) -> str:
    return ", ".join(f"'{m['value']}'" for m in x["model"])


def catch_up(el, by: str, use_crossread: bool = True, flag: bool = False, provider: str | None = None, cells=None) -> dict:
    """The typed figures of an element that differ from the vision model and say nothing of the print (`unanswered`), put to the
    readers before any eye (R111). With crossread: each is read on a crop of its own by both reader families; where they read the
    typed figure (verdict agree) a note on the cell says what each family read (no check against the print: R108) and a `check:typed`
    doubt on it closes ('closes now'); everywhere else a doubt `check:typed` says what they read, for the agent's eye. Without crossread (or with
    `use_crossread` off) and `flag`: a doubt on each at once. Otherwise nothing is written. Returns the counts and the cells."""
    open_typed = {(i["row"], i["col"]): i for i in el.open_issues() if i.get("found_by") == FOUND_BY and i.get("row") and i.get("col")}
    if cells is None:
        todo = unanswered(el)
        if use_crossread:       # a doubt raised at import (or by --flag) the readers have not been asked about yet
            asked = {(n.get("row"), n.get("col")) for n in el.state()["notes"] if str(n.get("text") or "").startswith(CROSSREAD_NOTE)}
            todo += [x for x in disagreements(el)["cells"] if (x["row"], x["col"]) in open_typed and (x["row"], x["col"]) not in asked
                     and not (open_typed[(x["row"], x["col"])].get("detail") or {}).get("crossread")]
    else:
        todo = cells
    res = {"cells": todo, "agree": 0, "look": 0, "flagged": 0, "crossread": False, "sum": 0}
    # R132: the sums first, whoever typed the figure: one that closes with it and with no other value named settles it. No reader is
    # asked, no doubt is opened, and a check:typed doubt already open on it closes with the relation it rests on
    rest = []
    st0 = el.state()
    sums = {(x["row"], x["col"]): by_sum(el, st0, x["row"], x["col"]) for x in todo}       # all of them before anything is written
    for x in todo:
        key = (x["row"], x["col"])
        sd = sums[key]
        if not sd:
            rest.append(x)
            continue
        if key in open_typed:
            try:
                from . import facts
                fact = facts.build(el, el.state(), x["row"], x["col"], "kept", x["typed"], {"relation": [sd["relation"]]})
                el.resolve(open_typed[key]["id"], "closes now", by, note=f"R132 arithmetic: {sd['why']}"[:400], evidence=["column-sum"], fact=fact)
            except lib.DigaError:
                rest.append(x)
                continue
        x["sum"] = sd["why"]
        res["sum"] += 1
    todo = rest
    if not todo:
        return res
    X = crossread_available() if use_crossread else None
    if X is not None:
        res["crossread"] = True
        got = X.crossread([(el, x["row"], x["col"]) for x in todo], provider=provider)
        by_cell = {(it["row"], it["col"]): it for it in got}
        for x in todo:
            it = by_cell.get((x["row"], x["col"])) or {}
            v = (it.get("vlm") or {}).get("text")
            o = {k: t for k, t in (it.get("ocr") or {}).items() if isinstance(t, str)}
            read = "; ".join([f"the vision model on the crop '{v}'" if v is not None else "the vision model gave nothing"]
                             + [f"{k} '{t}'" for k, t in o.items()])
            x["crossread"] = {"verdict": it.get("verdict"), "why": it.get("why"), "read": read}
            key = (x["row"], x["col"])
            why_note = (f"R111: typed '{x['typed']}' where the vision model on the whole table read {_model_said(x)}; "
                        "both reader families on the cell's crop read the typed figure")
            if it.get("verdict") == "agree":
                # the readers' agreement is no check against the print and is not recorded as one (R108): a note says what they read,
                # and a doubt R111 raised closes as a check closes it ('closes now'), not 'as printed'
                el.note(x["row"], x["col"], f"{READERS_NOTE} {read}. {why_note}", by)
                if key in open_typed:
                    el.resolve(open_typed[key]["id"], "closes now", by, note=f"{READERS_NOTE} {read}", evidence=["readings"])
                res["agree"] += 1
            elif key in open_typed:
                el.note(x["row"], x["col"], f"{CROSSREAD_NOTE} {read} ({it.get('why') or 'not judged'}); "
                        "they do not settle it: the agent's look, with what is printed", by)
                res["look"] += 1
            else:
                said, ev = _evidence_said(el, x["row"], x["col"], [t for t in [v, *o.values()] if t])
                el.issue(x["row"], x["col"], f"typed '{x['typed']}' where the vision model on the whole table read {_model_said(x)}; "
                         f"on a crop of the cell: {read} ({it.get('why') or 'not judged'}). {said}The readers do not settle it: look at the print "
                         f"(dig-a view {el.ref}/{x['row']}/{x['col']}); as typed: dig-a confirm {el.ref}/{x['row']}/{x['col']} --seen \"what is "
                         f"printed\"; otherwise dig-a fix … --seen …; cannot tell: dig-a decide",
                         by, found_by=FOUND_BY, why=["readers-differ"], evidence=["readings"],
                         detail={"typed": x["typed"], "model": x["model"], "crossread": x["crossread"]})
                res["look"] += 1
    elif flag:
        for x in todo:
            said, _ev = _evidence_said(el, x["row"], x["col"])
            iss = el.issue(x["row"], x["col"], f"typed '{x['typed']}' where the vision model read {_model_said(x)}; nothing records what "
                           f"is printed. {said}The readers first, on a crop of the cell (dig-a crossread {el.ref}/{x['row']}/{x['col']}); where they "
                           f"still disagree, look at the print: as typed, dig-a confirm {el.ref}/{x['row']}/{x['col']} --seen \"what is printed\"; "
                           f"otherwise dig-a fix … --seen …", by, found_by=FOUND_BY, why=["readers-differ"],
                           detail={"typed": x["typed"], "model": x["model"]})
            res["flagged"] += bool(iss)
    return res
