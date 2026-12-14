"""R130: every reading of a table, aligned to the table (or to one reading) line by line, by what the lines hold.

A page read several times gives readings of different shapes: one has a title line the others leave out, one sets TOTAUX on a line
of its own, one slid its figures a column on some lines. Each still read most of the table, and each has a say on every cell it read.
This lays them side by side for the agent who reconciles them: first the structure (which lines and columns the print has, what
only some readings have, lines merged or split, a line whose figures slid), then per cell what each reading said, with the
witnesses dig-a has (the page's other machine readings on the line, the sums that close or not). Nothing here decides or writes:
where the evidence points one way it says so, why, and how sure; the agent judges.

How lines and columns are paired (dig-a's own alignment, extended, not duplicated):

- lines by the figures they share and their labels together, in order (`typed.match_lines`: a figure of ours anywhere on their
  line, so a line read shifted by a column still pairs; alike labels add LABEL_WEIGHT); by position where both have as many lines
  and the labels and most pairs agree in place; the lines left between two paired ones by their words where alike (a title, a
  heading);
- columns by the equal figures they hold on paired lines (`moves._col_map`, in order, or out of order where clearly better); a
  column of words by its id, else by its place;
- then line by line: where the reading's figures pair better a column or two over (more equal figures that way than in place), the
  line slid and is read under that shift. The content decides, never the column count.
"""
from __future__ import annotations

import collections
import difflib
import re

from . import lib, numfmt, printed
from .element import _norm, label_of
from .structure import held_labels, says_total

MAX_SHIFT = 2           # a line's figures slid this many columns at most
_ALIGNED: dict = {}     # in-memory: (element log, its size, the spine's content) -> the alignment


# ---- pairing ---------------------------------------------------------------------------------------------------------------------

def lines_of(columns: list[dict], rows) -> list[list[str]]:
    from . import typed as T
    return T._lines(columns, rows)


def _words(line: list[str], columns: list[dict], fmt) -> str:
    return _norm(label_of(columns, dict(zip([c["id"] for c in columns], line)), fmt))


def _fill_by_words(mine, theirs, mcols, tcols, pairs: dict[int, int], fmt) -> dict[int, int]:
    """Lines no shared figure pairs, between two paired lines, paired by their words where alike (a title, a heading, a line of words
    only, a label read with its figures lost)."""
    out = dict(pairs)
    anchors = [(-1, -1)] + sorted(pairs.items()) + [(len(mine), len(theirs))]
    for (i0, j0), (i1, j1) in zip(anchors, anchors[1:]):
        gi, gj = list(range(i0 + 1, i1)), list(range(j0 + 1, j1))
        if not gi or not gj:
            continue
        a = [_words(mine[i], mcols, fmt) for i in gi]
        b = [_words(theirs[j], tcols, fmt) for j in gj]
        for tag, x1, x2, y1, y2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if tag == "equal":
                out.update((gi[x1 + k], gj[y1 + k]) for k in range(x2 - x1) if a[x1 + k])
            elif tag == "replace":
                for k in range(min(x2 - x1, y2 - y1)):
                    s, t = a[x1 + k], b[y1 + k]
                    if s and t and difflib.SequenceMatcher(None, s, t).ratio() >= 0.6:
                        out[gi[x1 + k]] = gj[y1 + k]
    return out


LABEL_SAME = 0.85       # two labels this alike (difflib ratio of their letters and digits) name the same line
LABEL_WEIGHT = 2.0      # what two alike labels add to a pair of lines, beside the figures they share (each counts 1)
POSITION_SHARE = 0.8    # as many lines, this share of the labelled lines alike in place and of the lines paired in place: by position


def _like(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if m.real_quick_ratio() < LABEL_SAME or m.quick_ratio() < LABEL_SAME:
        return 0.0
    return m.ratio()


def _pair_lines(mine, theirs, mcols, tcols, fmt) -> dict[int, int]:
    """Lines of ours to lines of theirs, in order, scored by the figures they share and their labels together (judge
    20261125T111754-judge-bfd5: figures alone paired mappas p11 one line off where the reader set a run of one line's figures on the
    line above; labels alone, or by position, put iia p236 one line off where a reading's labels and figures part). A pair of alike
    labels (LABEL_SAME, three letters at least) adds LABEL_WEIGHT; the best order-keeping pairing wins (typed.match_lines); the lines
    left between two pairs are paired by their words where alike."""
    from . import typed as T
    lm = [_words(x, mcols, fmt) for x in mine]
    lt = [_words(x, tcols, fmt) for x in theirs]

    def labels(i, j):
        a, b = lm[i], lt[j]
        return LABEL_WEIGHT if len(a) >= 3 and len(b) >= 3 and _like(a, b) >= LABEL_SAME else 0.0
    pairs = T.match_lines(mine, theirs, fmt, extra=labels)
    if len(mine) == len(theirs):
        # as many lines, the labels alike in place and most lines paired in place: the few the figures put elsewhere are a run of
        # figures the reader set on another line (mappas p11), not lines of their own; position pairs them
        labelled = sum(1 for a, b in zip(lm, lt) if len(a) >= 3 or len(b) >= 3)
        alike = sum(1 for a, b in zip(lm, lt) if len(a) >= 3 and _like(a, b) >= LABEL_SAME)
        inplace = sum(1 for i, j in pairs.items() if i == j)
        if labelled >= 3 and alike >= POSITION_SHARE * labelled and inplace >= POSITION_SHARE * len(mine):
            return {i: i for i in range(len(mine))}
    return _fill_by_words(mine, theirs, mcols, tcols, pairs, fmt)


def _col_map(mine, theirs, mcols, tcols, pairs, fmt) -> dict[int, int]:
    """Which column of the reading each of ours is: columns of figures by the equal figures they hold on paired lines; the others
    (words, or figures nothing pairs) by id, else by place where both have as many columns."""
    from .moves import _col_map as by_content
    cm = {a: b for a, b in by_content(mine, theirs, pairs, fmt).items() if a < len(mcols) and b < len(tcols)}
    used = set(cm.values())
    tid = {c["id"]: q for q, c in enumerate(tcols)}
    tname = {_norm(c.get("name") or c["id"]): q for q, c in enumerate(tcols)}
    for a, c in enumerate(mcols):
        if a in cm:
            continue
        q = tid.get(c["id"])
        if q is None:
            q = tname.get(_norm(c.get("name") or c["id"]))
        if q is None and len(mcols) == len(tcols):
            q = a
        if q is not None and q not in used:
            cm[a] = q
            used.add(q)
    # columns still unpaired that sit between two paired ones, as many on each side: by their place between them
    order = sorted(cm.items())
    for (a0, b0), (a1, b1) in zip(order, order[1:]):
        if a1 - a0 == b1 - b0 > 1:
            for k in range(1, a1 - a0):
                if a0 + k not in cm and b0 + k not in used:
                    cm[a0 + k] = b0 + k
                    used.add(b0 + k)
    return dict(sorted(cm.items()))


def _keys(v, fmt) -> str:
    from . import typed as T
    return T.numfmt_key(v, fmt)


def _line_shift(line: list[str], their: list[str], cm: dict[int, int], fmt) -> int:
    """How many columns this line of the reading slid against the column map: the shift under which most of our figures stand in
    their paired cells (at least two more than in place, and two at least). 0: it did not slide."""
    from . import typed as T
    figs = [a for a, v in enumerate(line) if a in cm and T.figure_cell(v, a, fmt)]
    if len(figs) < 2:
        return 0

    def hits(k):
        n = 0
        for a in figs:
            q = cm[a] + k
            if 0 <= q < len(their) and T.has_figure(their[q]) and _keys(line[a], fmt) == _keys(their[q], fmt):
                n += 1
        return n
    at0 = hits(0)
    best = max(((hits(k), -abs(k), k) for k in range(-MAX_SHIFT, MAX_SHIFT + 1) if k), default=(0, 0, 0))
    return best[2] if best[0] >= max(2, at0 + 2) else 0


def _figs(line: list[str], fmt) -> set[str]:
    from . import typed as T
    return {_keys(v, fmt) for a, v in enumerate(line) if T.figure_cell(v, a, fmt)}


def align_one(mine: list[list[str]], mcols: list[dict], rd: dict, fmt, identity: bool = False) -> dict:
    """One reading against the spine's lines. {"pairs": {i: j}, "cols": {a: b}, "shift": {i: k}, "values": {(i, a): value},
    "own": [j: lines no line of ours pairs], "missing": [i], "merged": {i: j}, "split": {j: i}, "slid_cols": k or 0}."""
    from . import typed as T
    tcols = rd["columns"]
    theirs = lines_of(tcols, rd["rows"])
    if identity:
        pairs = {i: i for i in range(min(len(mine), len(theirs)))}
        cm = {a: a for a in range(min(len(mcols), len(tcols)))}
    else:
        pairs = _pair_lines(mine, theirs, mcols, tcols, fmt)
        cm = _col_map(mine, theirs, mcols, tcols, pairs, fmt)
    shift = {} if identity else {i: k for i, j in pairs.items() if (k := _line_shift(mine[i], theirs[j], cm, fmt))}
    figcols = {a for a in cm if any(T.figure_cell(line[a], a, fmt) for line in mine if a < len(line))}
    values, held = {}, {}
    moved = (rd.get("method") or {}).get("footnote_keys_moved_out") or {}
    for i, j in pairs.items():
        k = shift.get(i, 0)
        for a, b in cm.items():
            q = b + k if a in figcols else b
            if 0 <= q < len(theirs[j]):
                values[(i, a)] = theirs[j][q]
                key = (moved.get(rd["rows"][j]["id"]) or {}).get(tcols[q]["id"])
                if key:
                    held[(i, a)] = key
    paired_j = set(pairs.values())
    own = [j for j in range(len(theirs)) if j not in paired_j]
    missing = [i for i in range(len(mine)) if i not in pairs]
    merged, split = {}, {}
    for i in missing:           # our line's figures on a line of theirs that pairs with our line next to it: two lines read as one
        f = _figs(mine[i], fmt)
        for n in (i - 1, i + 1):
            j = pairs.get(n)
            if j is not None and f and len(f & {k for v in theirs[j] for k in T.tokens(v, fmt)}) >= max(1, len(f) // 2):
                merged[i] = j
                break
    for j in own:               # a line of theirs whose figures are those of a line of ours paired elsewhere: one line read as two
        f = _figs(theirs[j], fmt)
        if not f:
            continue
        near = [i for i, jj in pairs.items() if abs(jj - j) <= 3]
        best = max(near, key=lambda i: len(f & _figs(mine[i], fmt)), default=None)
        if best is not None and len(f & _figs(mine[best], fmt)) >= max(1, len(f) // 2):
            split[j] = best
    # the reading's columns of figures stand under other heads than ours by a constant offset: a slid reading as a whole
    nominal = {}
    tid = {c["id"]: q for q, c in enumerate(tcols)}
    for a, c in enumerate(mcols):
        if c["id"] in tid:
            nominal[a] = tid[c["id"]]
        elif len(mcols) == len(tcols):
            nominal[a] = a
    offs = collections.Counter(cm[a] - nominal[a] for a in figcols if a in cm and a in nominal)
    slid = 0
    if offs:
        k, n = offs.most_common(1)[0]
        slid = k if k and n * 2 > sum(offs.values()) else 0
    return {"pairs": pairs, "cols": cm, "shift": shift, "values": values, "held": held, "own": own, "missing": missing, "merged": merged,
            "split": split, "slid_cols": slid, "lines": theirs, "tcols": tcols}


# ---- the whole element ----------------------------------------------------------------------------------------------------------

def reading_ids(el) -> list[str]:
    out = []
    for e in el.events():
        if e["event"] == "reading" and e["reading"] not in out:
            out.append(e["reading"])
    return out


def as_state(rd: dict) -> dict:
    return {"columns": rd["columns"], "rows": {r["id"]: dict(r["cells"]) for r in rd["rows"]},
            "roles": {r["id"]: {"role": r["role"]} for r in rd["rows"] if r.get("role")}, "spans": {}, "kind": rd.get("kind", "table")}


def align(el, st: dict | None = None, against: str | None = None, retired: set | None = None, fmt=None) -> dict:
    """Every kept reading of the element aligned to the table (`st`, the current content by default) or to one reading (`against`).
    {"spine": {"what", "rows", "cols", "lines"}, "readings": {rid: align_one(...) + reader, model, role}, "order": [rid]}.
    Retired readings are aligned too and said to be set aside (they have no say)."""
    st = st or el.state()
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    if against:
        sp = as_state(el.reading(against))
        spine_what = against
    else:
        sp, spine_what = st, "table"
    try:
        size = el.log.stat().st_size
    except OSError:
        size = 0
    retired = el.retired_readings() if retired is None else retired
    key = (str(el.log), size, spine_what, hash(repr([[c["id"] for c in sp["columns"]], list(sp["rows"].items())])), tuple(sorted(retired)))
    if key in _ALIGNED:
        return _ALIGNED[key]
    mcols = sp["columns"]
    rows = list(sp["rows"])
    mine = lines_of(mcols, sp["rows"])
    out = {"spine": {"what": spine_what, "rows": rows, "cols": [c["id"] for c in mcols], "lines": mine}, "readings": {}, "order": []}
    for rid in reading_ids(el):
        if rid == against:
            continue
        try:
            rd = el.reading(rid)
        except lib.DigaError:
            continue
        if (rd.get("kind") or "table") != (sp.get("kind") or st.get("kind") or "table") or not rd.get("rows"):
            continue            # a reading of another kind (a page's text beside its table) is no reading of this one
        # the reading the table stands on, its rows still the table's: the same lines, by id (what it read there, before any fix)
        ident = (not against and rid == st.get("base") and [r["id"] for r in rd["rows"]] == rows
                 and [c["id"] for c in rd["columns"]] == out["spine"]["cols"])
        got = align_one(mine, mcols, rd, fmt, identity=ident)
        m = rd.get("method") or {}
        from . import typed as T
        got.update(typed=m.get("reader") in T.TYPED, reader=m.get("reader"), model=m.get("model"), n_lines=len(rd["rows"]), n_cols=len(rd["columns"]),
                   bands=len(((m.get("bands") or {}).get("strips") or [])) if isinstance(m.get("bands"), dict) else 0, box=rd.get("box"))
        got["role"] = ("table" if not against and rid == st.get("base") else "set aside" if rid in retired
                       else "compared" if got["values"] else "not aligned")
        out["readings"][rid] = got
        out["order"].append(rid)
    if len(_ALIGNED) > 256:
        _ALIGNED.clear()
    _ALIGNED[key] = out
    return out


def said(al: dict, i: int, a: int, with_retired: bool = False, readers_only: bool = False) -> dict[str, str]:
    """What every reading with a say said for cell (line i, column a) of the spine: {rid: value}. `readers_only`: not a table an
    agent typed (an import holds what the readings or the agent's eye gave: it is no reading of its own)."""
    return {rid: g["values"][(i, a)] for rid in al["order"] for g in (al["readings"][rid],)
            if (i, a) in g["values"] and g["role"] not in ("not aligned",) and (with_retired or g["role"] != "set aside")
            and not (readers_only and g.get("typed"))}


def held_said(al: dict, row: str, col: str) -> dict[str, str]:
    sp = al.get("spine") or {}
    if row not in sp.get("rows", ()) or col not in sp.get("cols", ()):
        return {}
    at = (sp["rows"].index(row), sp["cols"].index(col))
    return {rid: g["held"][at] for rid, g in (al.get("readings") or {}).items() if at in g.get("held", {})}


def plain_readers(al: dict, i: int) -> set[str]:
    """The readings that read line i of the spine alone and in place: a line of their own paired with it, not read together with a
    line beside it, its figures not slid a column. What a count may rest on (judge bfd5: `vote` must not count a reading whose
    value for the cell came through a merge or a shift)."""
    out = set()
    for rid in al["order"]:
        g = al["readings"][rid]
        j = g["pairs"].get(i)
        if j is None or i in g["shift"] or any(jj == j for jj in g["merged"].values()) or j in g["split"]:
            continue
        out.add(rid)
    return out


# ---- witnesses --------------------------------------------------------------------------------------------------------------------

def _digits(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def page_witnesses(slug: str, page: int) -> dict[str, list[dict]]:
    """The page's other machine readings (witness.witnesses: each OCR engine, the PDF text layer), their pieces grouped into printed
    lines: {name: [{"y", "digits": [the digits of each run of pieces]}]}."""
    from . import witness
    try:
        W = witness.witnesses(slug, page)
    except Exception:          # noqa: BLE001  (no witness: said as none)
        return {}
    out = {}
    for name, toks in W.items():
        toks = sorted(({"text": t["text"], "y": (t["box"][1] + t["box"][3]) / 2, "x": t["box"][0], "h": t["box"][3] - t["box"][1]}
                       for t in toks if t.get("box")), key=lambda t: (t["y"], t["x"]))
        hh = sorted(t["h"] for t in toks) or [8.0]
        tol = max(2.0, 0.5 * hh[len(hh) // 2])
        lines, cur = [], []
        for t in toks:
            if cur and t["y"] - cur[0]["y"] > tol:
                lines.append(cur)
                cur = []
            cur.append(t)
        if cur:
            lines.append(cur)
        rows = []
        for ln in lines:
            ln.sort(key=lambda t: t["x"])
            dg = [_digits(t["text"]) for t in ln]
            runs = set()
            for s in range(len(ln)):         # a figure read in up to three pieces ('1 367', '2,782, 71')
                acc = ""
                for e in range(s, min(s + 3, len(ln))):
                    if not dg[e]:
                        break
                    acc += dg[e]
                    runs.add(acc)
            rows.append({"y": sum(t["y"] for t in ln) / len(ln), "digits": runs, "h": tol * 2})
        out[name] = rows
    return out


def line_places(al: dict, W: dict, fmt) -> dict[str, dict[int, int]]:
    """For each witness, which of its printed lines is each line of the spine: the one holding most of the figures the readings
    agree on there (three digits or more), in order. {name: {i: index into W[name]}}."""
    from . import typed as T
    out = {}
    mine = al["spine"]["lines"]
    for name, wl in W.items():
        pl = {}
        last = -1
        for i, line in enumerate(mine):
            figs = {_digits(v) for a, v in enumerate(line) if T.figure_cell(v, a, fmt) and len(_digits(v)) >= 3}
            if len(figs) < 1:
                continue
            best, hit = None, 0
            for k in range(max(0, last - 2), len(wl)):
                n = len(figs & wl[k]["digits"])
                if n > hit:
                    best, hit = k, n
            if best is not None and hit >= min(2, len(figs)):
                pl[i] = best
                last = best
        out[name] = pl
    return out


def _num(v, fmt):
    from .checks import number
    return number(str(v or "").strip(), fmt)


def sums_of(sp: dict, fmt, el=None) -> list[dict]:
    """The sums the cells of a table are in: the table's own (checks.table_sums) and, with the element, those of its totals whose
    block began on a part before (R132: across.continued, their far cells named pN/part/rNNN)."""
    from . import checks
    try:
        rels = list(checks.table_sums(sp, fmt))
    except Exception:          # noqa: BLE001  (no sum found: said as none)
        rels = []
    if el is not None:
        from . import across
        try:
            over = across.continued(el, sp, fmt, local=True)
            # (a block on its own part under a total no role is recorded on: only where the table's own sums have none for that line)
            mined = {r.get("total") for r in rels if r.get("axis") == "rows" and r.get("of") != "mean"}
            over = [r for r in over if not (r.get("local") and r["total"] in mined)]
            # a total whose block is cut by the top of the table: the lines of this part alone are not its sum
            cut = {(r["total"], r["at"]) for r in over}
            rels = [r for r in rels if not (r.get("terms") and (r.get("total"), r.get("at")) in cut)]
            # a block the print marks whose kind does not close exactly in this table, in a column of rounded figures (a head in
            # thousands): it closes within its rounding like a block over pages, or not at all
            memo: dict = {"exact": across.exact_kind(el, sp, fmt)}
            for k, r in enumerate(rels):
                if r.get("terms") and r.get("unbelieved") and r.get("of") == "block" and r.get("at"):
                    tol = across._tolerance(sp, r["at"], len(r["terms"]["members"]), fmt, memo)
                    if tol:
                        rels[k] = {**r, "tol": tol}
            rels += over + across.continuing(el, sp, fmt)
        except Exception:      # noqa: BLE001  (a part before or after that cannot be read: no sum over pages, said as none)
            pass
    return rels


def _blank(v, fmt) -> bool:
    from .facts import _BLANK
    t = str(v or "").strip()
    return t in _BLANK or t in set(getattr(fmt, "none", ()) or ())


MILLI = 1_000_000      # a joint sum is worked out in millionths of a unit, as integers
JOINT_CAP = 50_000     # sums of the other cells' read values tried at most for one sum (more: said unknown, never strong)


MIN_HOLDS = 5          # a sum found in the figures alone settles a cell only where it holds in this many places


def _believed(rel: dict, sp: dict) -> bool:
    """Judge 36ea (indisch p182 t108e: a 'sum' of separate occupations' lines, holding by coincidence over dashes): a sum settles a
    cell only when the print says it is one, or the figures say it often. Said by the print: a total recorded in the structure (a role,
    a block of recorded totals) or a total line or column whose label says total. Said by the figures: it holds in MIN_HOLDS places."""
    if rel.get("over"):             # R132, a block that goes on over parts: said by the print or closing in a column (across.continued)
        return bool(rel.get("believed"))
    if rel.get("terms"):
        return True
    tot = rel.get("total")
    if rel.get("axis") == "rows" and tot in sp.get("rows", {}):
        if ((sp.get("roles") or {}).get(tot) or {}).get("role") in ("total", "subtotal"):
            return True
        words = " ".join([str(v) for v in sp["rows"][tot].values() if v and not any(ch.isdigit() for ch in str(v))]
                         + (held_labels(sp, tot) if sp.get("gathers") and sp.get("columns") else []))
        if says_total(words, anywhere=True):
            return True
    elif rel.get("axis") == "columns":
        name = next((str(c.get("name") or c["id"]) for c in sp.get("columns") or [] if c["id"] == tot), str(tot))
        if says_total(name, anywhere=True):
            return True
    return (rel.get("matches") or 0) >= MIN_HOLDS


def _sum_terms(rel: dict, sp: dict, row: str, col: str) -> list[tuple[tuple[str, str], float]] | None:
    """The cells of one sum the cell (row, col) takes part in, each with its coefficient (the total's +1, a line's -1; a sum over two
    columns, numbers.sub_units, its factor): the equation is that they add to nothing. None where the cell is not in it, or the sum is
    no exact one: a mean (rounded), a yield, a kind too few of which close in the table to believe it, a cell spanned from another."""
    if rel.get("of") == "mean" or rel.get("kind"):
        return None
    if rel.get("unbelieved") and not (rel.get("terms") and rel.get("of") == "block" and (
            (sp.get("roles") or {}).get(rel.get("total")) or {}).get("role") in ("total", "subtotal")):
        # a kind of sum too few of which close in the table: no doubt is raised from it and no correction rests on it. A block the
        # print itself marks (a recorded total under its lines) is still shown at a doubt, and a value that stands may close it (`weak`)
        return None
    if any(isinstance(b, dict) and (b.get("row"), b.get("col")) == (row, col) for b in rel.get("rate") or []):
        return None
    if not _believed(rel, sp):
        return None
    if rel.get("terms"):
        t = rel["terms"]
        cells = [((r, c), float(f)) for r, c, f in t.get("total") or []] + [((r, c), -float(f)) for r, c, f in t.get("members") or []]
    elif rel.get("axis") == "rows":
        if col not in [c["id"] for c in sp["columns"]]:
            return None
        cells = [((rel["total"], col), 1.0)] + [((m, col), -1.0) for m in rel["members"]]
    else:
        cells = [((row, rel["total"]), 1.0)] + [((row, m), -1.0) for m in rel["members"] if isinstance(m, str)]
    if (row, col) not in [k for k, _ in cells]:
        return None
    covered = set()
    for r, ss in (sp.get("spans") or {}).items():
        for x in ss:
            covered |= {(r, c) for c in x.get("cols") or [] if c != x.get("anchor")}
            covered |= {(d, c) for d in x.get("down") or [] for c in x.get("cols") or []}
    if any(k in covered for k, _ in cells):
        return None
    return cells


def _sum_name(rel: dict, cells: list, row: str, col: str) -> str:
    if rel.get("terms") and not rel.get("over") and rel.get("axis") == "rows" and len(rel.get("members") or []) > 3 \
            and all(abs(f) == 1 for _k, f in cells) and len({k[1] for k, _f in cells}) == 1:
        return (f"the block {rel['members'][0]}..{rel['members'][-1]}, {len([1 for _k, f in cells if f < 0])} lines = {rel['total']} in "
                f"{cells[0][0][1]}" + (f" (rounded figures: within {rel['tol']:g})" if rel.get("tol") else ""))
    if rel.get("over"):
        return (f"the block {'over ' + ' and '.join(rel['over']) + ' ' if len(rel['over']) > 1 else ''}from {rel['start']}, {rel['n']} lines = {rel['total']} in {rel['at']}"
                + (f" (rounded figures: within {rel['tol']:g})" if rel.get("tol") else ""))
    if rel.get("terms"):
        return relation_of(cells)
    if rel.get("axis") == "rows":
        return f"the lines {rel['members'][0]}..{rel['members'][-1]} = {rel['total']} in {col}"
    return f"{' + '.join(c for (_, c), f in cells if f < 0)} = {rel['total']} on {row}"


def relation_of(cells: list) -> str:
    """A sum's cells as the equation `fix --relation` takes (facts.relation): its lines = its total, every cell named rNNN/col."""
    def term(rc, f):
        return (f"{abs(f):g}*" if abs(f) != 1 else "") + f"{rc[0]}/{rc[1]}"
    return " + ".join(term(k, f) for k, f in cells if f < 0) + " = " + " + ".join(term(k, f) for k, f in cells if f > 0)


def relation_short(cells: list, order: dict, tol: float = 0.0) -> str:
    """The same equation with runs of lines as ranges (`r002/cg_val..r018`, `p63/imp/r019/c03..r049`: facts.relation reads them, a
    line with no figure in the column adding nothing), and `±N` where its figures are rounded. `order`: {part ('' this table, 'pN/part'
    another): {(row, column): the row's place in its table}}; a run is rows of one part and column with no line of figures left out
    between them (`gaps`: {part: {(row, column): True where the next rows down to the next member hold no figure}})."""
    def split(rc):
        r, c = rc
        part, _, row = r.rpartition("/")
        return part, row, c
    lines = [(split(k), f) for k, f in cells if f < 0]
    out, i = [], 0
    while i < len(lines):
        (part, row, c), f = lines[i]
        j = i
        nxt = (order.get(part) or {})
        while j + 1 < len(lines) and lines[j + 1][1] == f and lines[j + 1][0][0] == part and lines[j + 1][0][2] == c \
                and nxt.get((lines[j][0][1], c)) == lines[j + 1][0][1]:
            j += 1
        pre = (f"{abs(f):g}*" if abs(f) != 1 else "") + (part + "/" if part else "")
        out.append(f"{pre}{row}/{c}" + (f"..{lines[j][0][1]}" if j > i else ""))
        i = j + 1
    tot = " + ".join((f"{abs(f):g}*" if abs(f) != 1 else "") + f"{k[0]}/{k[1]}" for k, f in cells if f > 0)
    return " + ".join(out) + " = " + tot + (f" ±{tol:g}" if tol else "")


def _next_figure(rows: dict, fmt) -> dict:
    """{(row, column): the next row down that holds a figure or a held form in that column} of a table's rows: what lets a run of
    a sum's lines be written as a range (no line of figures is left out between two of them)."""
    out, last = {}, {}
    for rid, cells in rows.items():
        for c, v in cells.items():
            t = str(v or "")
            if any(ch.isdigit() for ch in t) or "?" in t:
                if c in last:
                    out[(last[c], c)] = rid
                last[c] = rid
    return out


def print_off(st: dict) -> dict[tuple, str]:
    """Cells on which someone recorded that the print's own sum is off there, while the cell holds the value it was said of:
    {(row, col): what says so}. A doubt about a sum, or a misprint, settled as printed, not an error or misprint kept, or decided
    so; a note on the print (R83). A sum through such a cell settles nothing: the print does not keep it (tabgencom p209: Colonies
    prints 103 where 713 + 193 = 906, kept as a misprint on the total; a reading's 193 closes the sum and is not what is printed)."""
    out = {}
    held = lambda a, b: "?" in str((st["rows"].get(a) or {}).get(b) or "")      # noqa: E731
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if not (r and c) or str((st["rows"].get(r) or {}).get(c)) != str(i.get("value")):
            continue
        # R132: not where the doubt says nothing of the print's sum: a cell not fully read ('?': its value is what is unknown), a
        # cell restored by a checked claim (the sum closes with its value to use), a sum doubt whose sum takes in a cell not fully
        # read (it "did not close" by that cell counted as nothing: tabgencom p96, off by exactly the held 317.713)
        d = i.get("detail") or {}
        lines = ([(m, d.get("member_col") or c) for m in d.get("members") or []] if d.get("axis") == "rows" else
                 [(r, m) for m in d.get("members") or []] if d.get("axis") == "columns" else [])
        if held(r, c) or i.get("settles") or any(held(a, b) for a, b in lines if isinstance(a, str) and isinstance(b, str)):
            continue
        about_sum = bool({"sum-off", "misprint"} & set(i.get("why") or [])) or str(i.get("found_by") or "").startswith("check:sum")
        if about_sum and ((not i["open"] and i.get("outcome") in LOOK_OUTCOMES) or (i["open"] and i.get("decision"))):
            out[(r, c)] = f"{i['id']} ({i.get('outcome') or 'decided'})"
    for n in st.get("notes") or []:
        if n.get("about") == "print" and n.get("row") and n.get("col"):
            out[(n["row"], n["col"])] = "a note on the print"
    return out


def _val(v, fmt):
    """A cell's figure as a sum counts it: a blank or a dash is nothing (0), as dig-a check and facts.relation count it."""
    x = _num(v, fmt)
    return 0 if x is None and _blank(v, fmt) else x


def _conv(a: set | None, b: set | None) -> set | None:
    if a is None or b is None:
        return None
    out = {x + y for x in a for y in b}
    return None if len(out) > JOINT_CAP else out


def _reach_without(cells: list, nums: dict, cell: tuple, read, fmt, memo: dict | None, tol: float = 0.0):
    """Can the other cells of a sum (each its coefficient times the table's value or any value a reading gave there), the cell left
    out, add to s? A test hits(s), or None when there are too many sums to tell. Worked out once per sum (its prefix and suffix sums
    kept in `memo`), not once per cell; a cell's test looks each prefix sum up among the suffix sums, never multiplies them out."""
    key = relation_of(cells)
    J = memo.get(key) if memo is not None else None
    if J is None:
        terms = []
        for k, f in cells:
            xs = {y for y in [nums[k], *(_val(v, fmt) for v in read(*k))] if y is not None}     # the cell itself may be held ('?')
            terms.append({round(f * x * MILLI) for x in xs})     # in millionths, as integers: no rounding at each step
        pre, suf = [{0}], [{0}]
        for t in terms:
            pre.append(_conv(pre[-1], t))
        for t in reversed(terms):
            suf.append(_conv(suf[-1], t))
        J = {"pre": pre, "suf": suf[::-1], "at": {k: i for i, (k, _) in enumerate(cells)}}
        if memo is not None:
            memo[key] = J
    i = J["at"][cell]
    a, b = J["pre"][i], J["suf"][i + 1]
    if a is None or b is None:
        return None
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    if not tol:
        return lambda s: any(s - p in big for p in small)
    import bisect
    srt = sorted(big)
    t = round(tol * MILLI)

    def near(s):
        for p in small:
            k = bisect.bisect_left(srt, s - p - t)
            if k < len(srt) and srt[k] <= s - p + t:
                return True
        return False
    return near


PAIRS_CAP = 4000        # assignments of named values to the cells in question of one sum tried at most


def _nothing(v, fmt) -> bool:
    """A cell that prints no figure: blank, a dash, leader dots (it adds nothing to a sum, and is no term of a claim)."""
    t = str(v or "").strip()
    return _blank(t, fmt) or bool(re.fullmatch(r"[\s.…·—–\-]*", t))


def _claim(rel: dict, cells: list, text: dict, sp: dict, fmt, me: tuple) -> str | None:
    """The sum as the claim `--settled-by` takes (settles.check): its total and its lines, the lines that print nothing (a dash,
    blank, leader dots) left out, as `dig-a check` counts them and as the checker refuses them as terms (judge 0338: tabgencom p78/imp
    r061, p318/right r014). None for a sum the checker cannot take so: a quantity over two columns (a factor: named by hand), several
    totals, a total that prints nothing."""
    tot = [k for k, f in cells if f > 0]
    if any(abs(f) != 1 for _k, f in cells) or len(tot) != 1 or _nothing(text.get(tot[0]), fmt):
        return None
    keep = [(k, f) for k, f in cells if f > 0 or k == me or not _nothing(text.get(k), fmt)]
    if not any(f < 0 for _k, f in keep):
        return None
    return claim_of(_relation(rel, keep, sp, fmt))


def _pairs(cells: list, nums: dict, text: dict, me: tuple, values: list[str], unknown: list[tuple], read, fmt, tol: float) -> list | None:
    """The assignments of named values to the cells in question of one sum (the cell and the other cells of it that are doubted)
    that close it, every other cell as the table holds it: [{cell: value}]. For the cell its named values; for each other doubted
    cell the table's value and what is named for it (`read`). None where there are too many to try."""
    import itertools
    q = [me, *unknown]
    opts = []
    for k in q:
        vs = values if k == me else [text.get(k), *(read(*k) if read is not None else [])]
        seen, o = set(), []
        for v in vs:
            x = _val(v, fmt)
            if x is None or "?" in str(v or "") or x in seen:
                continue
            seen.add(x)
            o.append((str(v), x))
        opts.append(o)
    n = 1
    for o in opts:
        n *= max(1, len(o))
    if n > PAIRS_CAP or any(not o for o in opts):
        return None
    coef = dict(cells)
    fixed = sum(f * nums[k] for k, f in cells if k not in q)
    out = []
    for combo in itertools.product(*opts):
        if abs(fixed + sum(coef[k] * x for k, (_v, x) in zip(q, combo))) <= tol + 1e-6:
            out.append({f"{k[0]}/{k[1]}": v for k, (v, _x) in zip(q, combo)})
    return out


def sum_says(rels: list[dict], sp: dict, row: str, col: str, values: list[str], fmt, read=None, off: dict | None = None,
             memo: dict | None = None, question=None) -> list[dict]:
    """What the sums say of the cell's candidate values: for each sum the cell takes part in (the table's own, and one whose block
    began on a part before, R132), which values close it with every other cell as the table holds it (`closes`), and (R131) which
    close it with some value a reading gave for the other cells (`joint`: for each of them the table's value or any reading's; None
    when too many to try). `read(row, col)`: the values the readings gave for a cell (None: the table's values only). A value
    closes a sum exactly or not at all; a sum of rounded figures (`tol`: across.continued) within its rounding. `relation` is the
    sum as `fix --relation` takes it; `claim` as `--settled-by` takes it (_claim); `gaps` what each value leaves the sum off by;
    `held`: another cell of it is not fully read.

    `question(cells, key)` (Cells.in_question): R82's rule, as settles.check applies it: another cell of the sum that carries an open
    doubt (and is not restored by a claim that holds) is a second unknown, and a sum with two unknowns settles neither (judge 0338:
    tabgencom p312/right, a line 7.685 and its total 8.933 both doubted; 7.085 with 8.333 closes too and fits the crops). Such a sum
    is said with `unknown` (why) and `pairs` (the assignments of the values named for the cells in question that close it: evidence
    for whoever looks, never a settlement); it backs no `stands`, `given` or `strong`."""
    out = []
    for rel in rels:
        cells = _sum_terms(rel, sp, row, col)
        if cells is None:
            continue
        name = _sum_name(rel, cells, row, col)
        far = rel.get("far") or {}
        tol = float(rel.get("tol") or 0.0)
        text = {k: (far[k[0]].get(k[1]) if k[0] in far else sp["rows"].get(k[0], {}).get(k[1])) for k, _ in cells}
        nums = {k: _val(text[k], fmt) for k, _ in cells}     # a line or a total left blank or a dash adds nothing, as dig-a check counts it
        others = [(k, f) for k, f in cells if k != (row, col)]
        if any(nums[k] is None for k, _ in others):
            if not any(x["sum"] == name for x in out) and rel.get("over"):
                held = [f"{k[0]}/{k[1]}" for k, _ in others if nums[k] is None]
                out.append({"sum": name, "closes": [], "joint": [], "relation": _relation(rel, cells, sp, fmt), "held": held, "over": rel["over"]})
            continue
        lines_blank = not any(f < 0 and not _blank(text[k], fmt) for k, f in cells if k != (row, col))
        me_line = any(f < 0 and k == (row, col) for k, f in cells)
        total_printed = any(f > 0 and not _blank(text[k], fmt) for k, f in cells)
        if lines_blank and not me_line and total_printed:
            continue                # a printed total over lines all blank: no sum printed here (tabgencom p275: 6 over two blank lines)
        if me_line and not lines_blank and all(not str(text[k] or "").strip(" .…·") for k, f in cells if f > 0):
            continue                # the total's line prints nothing in this column (not even a dash): no total of these lines is
                                    # printed (tabgencom p95: TOTAUX gives values only, the quantities are in units of their own)
        # (indisch p182: a total printed '-' over lines '-' is a sum of nothing: it takes part, and refutes a line read '1')
        gone = next((f"{k[0]}/{k[1]}: {(off or {})[k]}" for k, _ in cells if k in (off or {})), None)
        if gone:                    # the print's own sum is known to be off: it settles nothing
            if not any(x["sum"] == name for x in out):
                out.append({"sum": name, "closes": [], "joint": [], "relation": _relation(rel, cells, sp, fmt), "off": gone})
            continue
        me = next(f for k, f in cells if k == (row, col))
        rest = sum(f * nums[k] for k, f in others)
        gaps = {v: me * x + rest for v in values if (x := _val(v, fmt)) is not None}
        closes = [v for v, g in gaps.items() if abs(g) <= tol + 1e-6]
        joint: list | None = list(closes)
        if read is not None:
            hits = _reach_without(cells, nums, (row, col), read, fmt, memo, tol)
            joint = None if hits is None else [v for v in values if (x := _val(v, fmt)) is not None and hits(round(-me * x * MILLI))]
        unknown = [(k, why) for k, _f in others if question is not None and (why := question(cells, k))]
        two = {"unknown": [w for _k, w in unknown], "unknown_cells": [f"{k[0]}/{k[1]}" for k, _w in unknown],
               "pairs": _pairs(cells, nums, text, (row, col), values, [k for k, _w in unknown], read, fmt, tol)} if unknown else {}
        if not any(x["sum"] == name for x in out):          # one sum found several ways (blocks, spans) is said once
            out.append({"sum": name, "closes": closes, "joint": joint, "relation": _relation(rel, cells, sp, fmt), "gaps": gaps,
                        "claim": None if unknown else _claim(rel, cells, text, sp, fmt, (row, col)), **two,
                        **({"weak": True} if rel.get("unbelieved") and not tol else {}),
                        "totals": [k for k, f in cells if f > 0], "of": rel.get("of"), "holds": [rel.get("matches"), rel.get("comparable")],
                        "terms": [(k, f) for k, f in cells], "axis": rel.get("axis"),
                        **({"tol": tol} if tol else {}), **({"over": rel["over"], "cells": [(k, f) for k, f in cells]} if rel.get("over") else {})})
    return out


def _relation(rel: dict, cells: list, sp: dict, fmt) -> str:
    """The sum as `--relation` takes it: every cell named, or (a block over parts: 30 lines and more) its runs of lines as ranges."""
    if not rel.get("over") and (len(cells) <= 12 or any(abs(f) != 1 for _k, f in cells)):
        return relation_of(cells) + (f" ±{rel['tol']:g}" if rel.get("tol") else "")
    order = {"": _next_figure(sp["rows"], fmt)}
    by_part: dict = {}
    for k, cells_ in (rel.get("far") or {}).items():
        part, _, row = k.rpartition("/")
        by_part.setdefault(part, {})[row] = cells_
    for part in by_part:
        rows = _far_rows(sp, part, rel) or by_part[part]
        order[part] = _next_figure(rows, fmt)
    return relation_short(cells, order, float(rel.get("tol") or 0.0))


def _far_rows(sp: dict, part: str, rel: dict) -> dict | None:
    """Every row of another part of the book, in its order (a range must not run over a line of figures the sum leaves out)."""
    slug = rel.get("slug")
    if not slug:
        return None
    try:
        from .element import Element
        return Element(lib.Ref.parse(f"{slug}/{part}")).state()["rows"]
    except Exception:          # noqa: BLE001
        return None


# ---- a cell's evidence -----------------------------------------------------------------------------------------------------------

def groups(vals: dict[str, str], fmt) -> list[tuple[str, list[str]]]:
    """The readings' values for a cell grouped by the number they say (printed.same_number): [(value, [rids])], the most said first."""
    from . import typed as T
    out: list[list] = []
    for rid, v in vals.items():
        for g in out:
            if printed.same_number(g[0], v, fmt):
                g[1].append(rid)
                break
        else:
            out.append([v, [rid]])
    out.sort(key=lambda g: -len(g[1]))
    return [(v, r) for v, r in out]


def cut_short(gs: list[tuple[str, list[str]]]) -> bool:
    """Do the readings differ only by digits one has and another lacks at the figure's end ('2,782,71' / '2,782,710' / '2,782,711'):
    the edge of the print may be cut, or a digit faint: the scan, not a vote, says which."""
    ds = [_digits(v) for v, _ in gs if _digits(v)]
    if len(ds) < 2:
        return False
    short = min(ds, key=len)
    return any(len(d) > len(short) for d in ds) and all(d.startswith(short) for d in ds)


def _reader(al: dict):
    """read(row, col): the values the readings gave for a cell of the spine (not blank), for the sums' joint test; kept with the
    alignment, each cell asked once."""
    if "_read" in al:
        return al["_read"]
    ri = {r: k for k, r in enumerate(al["spine"]["rows"])}
    ci = {c: k for k, c in enumerate(al["spine"]["cols"])}

    got: dict = {}

    def read(r, c):
        if (r, c) not in got:
            got[(r, c)] = [] if r not in ri or c not in ci else \
                [v for v in said(al, ri[r], ci[c], readers_only=True).values() if (v or "").strip()]
        return got[(r, c)]
    al["_read"] = read
    return read


HELD_MAX = 3            # the digits a cell does not show ('?') that the sums are tried for: each one digit, 1000 readings at most


def cell_evidence(al: dict, i: int, a: int, fmt, W=None, places=None, rels=None, sp=None, fixes=None, extra=None, look=None,
                  off=None, read=None, question=None) -> dict:
    """Everything dig-a knows about one cell of the spine: what each reading said (grouped), the table's value, what each witness
    has on the line, what the sums say; and, where it points one way, a suggestion with why and how sure; and whether the cell is
    settled (R131: `settled`, by a sum or by someone who looked at the print). Decides nothing. `extra`: values read elsewhere (a
    new reading compared by another alignment, the readers on a crop, the candidates a doubt names) taken as candidates too; `look`:
    the cell's last look at the print (looks()).

    R132, what arithmetic says whoever gave the table's value (typed, imported, read): `stands`, the table's value closes a believed
    sum and no other value read closes one; `given`, the cell does not show every digit ('?') and one reading of them closes a
    believed sum (the value the sum gives); `strong` (R131) stays the one value READ that closes, which a bulk correction may rest on."""
    every = said(al, i, a, readers_only=True)
    vals = {r: v for r, v in every.items() if (v or "").strip()}
    blank = [r for r in every if r not in vals]
    gs = groups(vals, fmt)
    row, col = al["spine"]["rows"][i], al["spine"]["cols"][a]
    now = al["spine"]["lines"][i][a] if a < len(al["spine"]["lines"][i]) else ""
    cands = [v for v, _ in gs]
    from . import typed as T
    for v in [now, *(extra or [])]:
        if (v or "").strip() and not any(printed.same_number(v, x, fmt) for x in cands):
            cands.append(v)
    held = "?" in now
    tries = list(cands)
    if held and rels and now.count("?") <= HELD_MAX:
        from . import facts
        have = {_val(x, fmt) for x in tries}
        tries += [t for t, x in facts._readings(now, fmt) if float(x) not in have and x not in have]
    ev = {"row": row, "col": col, "now": now, "said": vals, "groups": [{"value": v, "readings": r} for v, r in gs], "witness": {},
          "sums": [], "cut": cut_short(gs), "blank": blank, "read": [*vals.values(), *(x for x in extra or [] if (x or "").strip())],
          "extra": [x for x in extra or [] if (x or "").strip()], "held": held}
    for name, pl in (places or {}).items():
        k = pl.get(i)
        if k is None:
            continue
        have_ = W[name][k]["digits"]
        ev["witness"][name] = [v for v in cands if _digits(v) and _digits(v) in have_]
    if rels and sp is not None:
        ev["sums"] = sum_says(rels, sp, row, col, tries, fmt, read=read or _reader(al), off=print_off(sp) if off is None else off,
                             memo=al.setdefault("_joint", {}), question=question)
    # readings that read this line together with a line beside it (its values may be the other line's)
    ev["merged"] = {rid: al["spine"]["rows"][k] for rid in vals for g in (al["readings"][rid],)
                    for k, j in g["merged"].items() if g["pairs"].get(i) == j}
    ev["corrected"] = (fixes or {}).get((row, col))
    ev["strong"] = _strong(ev, cands, fmt)
    ev["stands"] = _alone(ev, cands, now, fmt) if now.strip() and not held else None
    ev["given"] = _given(ev, tries, fmt) if held else None
    ev["suggests"] = _with_history(_suggest(ev, cands, fmt), ev, fmt)
    ev["settled"] = settled(ev, cands, look, fmt)
    return ev


def _apart(a: str, b: str) -> float:
    """The place value of the lowest digit two printed figures differ at ('3.958' and '2.958': 1000; '1.494' and '1.491': 1); the
    lowest place of all when they have not as many digits (nothing says which digit is which)."""
    da, db = _digits(a), _digits(b)
    unit = 1.0
    for v in (a, b):
        m = re.search(r"[.,](\d{1,2})\s*$", str(v or ""))
        if m and len(m.group(1)) != 3:
            unit = min(unit, 10.0 ** -len(m.group(1)))
    if len(da) != len(db) or not da:
        return unit
    for k in range(1, len(da) + 1):
        if da[-k] != db[-k]:
            return unit * 10 ** (k - 1)
    return float("inf")


def _alone(ev: dict, cands: list[str], v: str, fmt, weak: bool = True) -> dict | None:
    """Does arithmetic leave `v` alone among the values named for the cell? A believed sum through the cell closes with it, every
    other cell as the table holds it; no sum through the cell closes with any other value, even with what the readings gave for its
    other cells (`joint`: R131); and where the sum is one of rounded figures (it closes within `tol`, across.continued), every other
    value read differs from it at a digit the rounding cannot reach (a place above twice `tol`: the sum then fixes that digit, and the
    digits the readings agree on are not in question). {value, why, relation, sum, sums} or None; `ev['rivals']` says what else
    would close where that is why not."""
    from . import typed as T
    x = _val(v, fmt)
    if x is None:
        return None
    # (`weak`: a block the print marks whose kind too few close in the table, checks.block_sums: it may back a value that stands,
    # never a correction; either way one that closes with another value speaks against this one)
    # (R82, judge 0338: a sum in which another cell is doubted too has two unknowns and settles neither: it backs nothing)
    live = [s for s in ev["sums"] if not s.get("off") and not s.get("held")]
    closing = [s for s in live if s["closes"]]
    mine = [s for s in closing if any(printed.same_number(w, v, fmt) for w in s["closes"]) and (weak or not s.get("weak")) and not s.get("unknown")]
    if not mine or any(not printed.same_number(w, v, fmt) and _val(w, fmt) != x for s in closing for w in s["closes"]):
        return None
    rivals = []
    for s in live:
        for w in (s["joint"] if s.get("joint") is not None else cands):
            if not printed.same_number(w, v, fmt) and _val(w, fmt) != x and w not in rivals:
                rivals.append(w)
    if rivals:
        ev["rivals"], ev["closes_with"] = rivals, v      # said in the view: the sum would close with these too, other lines read otherwise
        return None
    exact = [s for s in mine if not s.get("tol")]
    if not exact:
        tol = min(s["tol"] for s in mine)
        near = [w for w in cands if _val(w, fmt) is not None and _val(w, fmt) != x and _apart(v, w) <= 2 * tol]
        if near or not ev.get("held") and len([w for w in cands if _val(w, fmt) is not None]) < 2:
            # a sum of rounded figures says nothing of a digit under its rounding; and with no other value read it only says the
            # figure is within it, which settles nothing
            ev["loose"] = {"tol": tol, "near": near}
            return None
    first = (exact or mine)[0]
    why = (f"the sum {first['sum']} closes with {v} and with no other value read" if exact else
           f"the sum {first['sum']} closes with {v} within its rounding ({first['tol']:g}) and every other value read is further off than "
           "the rounding can explain")
    return {"value": v, "why": why, "relation": first["relation"], "sum": first["sum"], "sums": mine, **({} if exact else {"tol": first["tol"]})}


def _strong(ev: dict, cands: list[str], fmt) -> dict | None:
    """Arithmetic (R131): a sum through the cell closes with one value read, with every other cell as the table holds it, and no sum
    through the cell closes with any other value read, even with what the readings gave for its other cells (`joint`: a total read
    otherwise could close it with this line read otherwise too). {value, why, relation} or None. Witnesses never come into it. The
    value is one a reading gave: one only the table holds (typed) is `stands` (R132), which settles it and changes nothing."""
    from . import typed as T
    only = {w for s in ev["sums"] if not s.get("off") and not s.get("held") and not s.get("weak") for w in s["closes"]}
    if len(only) != 1:
        return None
    v = next(iter(only))
    if "?" in ev["now"] or not any(printed.same_number(v, w, fmt) for w in ev.get("read") or []):
        return None             # a value no reading gave (the table's own, typed; a reading of a held digit): no reading's (R111)
    return _alone(ev, cands, v, fmt, weak=False)


def _given(ev: dict, tries: list[str], fmt) -> dict | None:
    """R132: the value a believed sum gives for a cell that does not show every digit ('181.73?': its line's total closes with
    181.736 and with no other reading of the digit). One reading of the held digits closes, it fits what the cell shows, and nothing
    else closes any sum through the cell. {value, why, relation, sum, sums} or None."""
    from . import settles
    only = {w for s in ev["sums"] if not s.get("off") and not s.get("held") for w in s["closes"]}
    if len({_val(w, fmt) for w in only}) != 1:
        return None
    v = next(iter(only))
    if "?" in v or not settles.fits_print(ev["now"], v, fmt):
        return None
    return _alone(ev, tries, v, fmt)


LOOK_OUTCOMES = ("as printed", "not an error", "misprint kept")


def looks(el, st: dict | None = None) -> dict[tuple, dict]:
    """Who looked at the print of each cell, last: {(row, col): {value, by, at, how, seen}}. A look is a correction made with what is
    seen (fix, amend), a figure checked against the print (confirm --no-doubt), a doubt settled as printed, not an error or misprint
    kept with what is seen, a person's reading taken in the viewer (R122). It holds while the cell holds `value` (the caller compares).
    A correction with no `seen` (a vote, a sum settled in bulk) is no look: arithmetic is tested afresh each time."""
    from .element import is_person
    st = st or el.state()
    out: dict = {}
    resolves = {}
    for e in el.events():
        k = e["event"]
        if k == "adopt" and e.get("rowmap"):            # looks follow their lines, as doubts do (c011)
            rm = e["rowmap"]
            out = {(rm.get(r, r), c): v for (r, c), v in out.items()}
        elif k == "rename":
            out = {((r, e["new"]) if c == e["old"] else (r, c)): v for (r, c), v in out.items()}
        elif k == "drop":
            out = {rc: v for rc, v in out.items() if rc[0] != e.get("row")}
        elif k == "correct" and str(e.get("seen") or "").strip() and e.get("row") and e.get("col"):
            out[(e["row"], e["col"])] = {"value": e.get("after"), "by": e.get("by"), "at": e.get("at"), "n": e.get("n"),
                                         "how": "corrected after a look", "seen": e["seen"]}
        elif k == "checked" and str(e.get("seen") or "").strip() and e.get("row") and e.get("col"):
            out[(e["row"], e["col"])] = {"value": e.get("value"), "by": e.get("by"), "at": e.get("at"), "n": e.get("n"),
                                         "how": "checked against the print", "seen": e["seen"]}
        elif k in ("resolve", "resettle") and str(e.get("seen") or "").strip() and e.get("outcome") in LOOK_OUTCOMES:
            resolves[e["issue"]] = e
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if not (r and c):
            continue
        e = resolves.get(i["id"])
        if e and not i["open"] and i.get("outcome") in LOOK_OUTCOMES and (out.get((r, c)) or {}).get("n", -1) < e.get("n", 0):
            out[(r, c)] = {"value": i.get("value"), "by": e.get("by"), "at": e.get("at"), "n": e.get("n"), "how": i["outcome"], "seen": e["seen"]}
        if is_person(i.get("settles")):
            out[(r, c)] = {"value": (st["rows"].get(r) or {}).get(c), "by": i.get("decided_by"), "at": i.get("decided_at"),
                           "how": "a person's reading of the print", "seen": str(i.get("use"))}
    return out


def settled(ev: dict, cands: list[str], look: dict | None, fmt) -> dict | None:
    """R131, R132: is the cell settled, so that a reading that differs there adds evidence and opens no doubt? Settled by arithmetic:
    a believed sum closes with the table's value and with no other value named for the cell, even with the other lines' read values
    (`stands`: whoever gave the table's value, a reader or an agent's typing). Settled by a look: someone looked at the print and read
    the value the cell holds, and no value read (the new one among them) closes a sum through the cell where it does not, even
    jointly: a look gives way to arithmetic only. A held figure ('?') is never settled here (the sum gives its value to use: `given`).
    None where not settled: the difference is a doubt as before."""
    from . import typed as T
    now = ev["now"]
    if not now.strip() or "?" in now:
        return None
    sd = ev.get("stands")
    if sd:
        return {"how": "sum", "why": sd["why"], "relation": sd["relation"]}
    if look and (look.get("value") == now or printed.same_number(str(look.get("value") or ""), now, fmt)):
        x = _val(now, fmt)
        rivals = [w for s in ev["sums"] for w in (s["joint"] or s["closes"]) if not printed.same_number(w, now, fmt) and _val(w, fmt) != x]
        if not rivals:
            return {"how": "look", "why": f"{look['by']} looked at the print ({look['how']}; seen: {str(look.get('seen'))[:80]})",
                    "by": look["by"], "at": look.get("at")}
    return None


def corrections(el) -> dict[tuple, dict]:
    """Each cell's last correction: {(row, col): {to, before, by, seen, reason}} (the table's own history of that cell)."""
    out = {}
    for e in el.events():
        if e["event"] == "correct" and e.get("row") and e.get("col"):
            out[(e["row"], e["col"])] = {"to": e.get("after"), "before": e.get("before"), "by": e.get("by"), "seen": e.get("seen"),
                                         "reason": e.get("reason")}
    return out


def _with_history(sg: dict | None, ev: dict, fmt) -> dict | None:
    """A suggestion against the cell's own history (judge bfd5: FAO 1949 p21 r025, '3) 4 557' corrected from the readings' '34 557'
    after a look; the view suggested the old value back): where the table was corrected to its value, a suggestion of another value
    from the readings or the witnesses is replaced by what the correction says; one a sum makes keeps the correction beside it."""
    from . import typed as T
    fx = ev.get("corrected")
    if not sg or not fx or sg.get("value") is None or printed.same_number(sg["value"], ev["now"], fmt):
        return sg
    said = f"the table was corrected to {fx['to']} by {fx['by']}" + (f" (from {fx['before']}" if fx.get("before") else " (") \
        + (f"; seen: {fx['seen']}" if fx.get("seen") else "") + (f"; {fx['reason']}" if fx.get("reason") else "") + ")"
    if sg["how"] == "strong":
        return dict(sg, why=f"{sg['why']}; but {said}")
    return {"value": fx["to"], "how": "corrected", "why": f"{said}; the readings' {sg['value']} ({sg['how']}) is what was corrected, "
            "no evidence against that look"}


def _suggest(ev: dict, cands: list[str], fmt) -> dict | None:
    """Where the evidence points to one value: which, why, how sure. A sum that closes with one value only is strong; the page's
    other readings on the line, with one value only, fair; most readings alone weak (one model family shares its misreads). None
    where nothing points one way, or the figure may be cut (the scan says)."""
    from . import typed as T
    if len(cands) < 2:
        return None
    if ev["cut"]:
        return {"value": None, "how": "look", "why": "the readings differ by digits at the figure's end: the print may be cut or faint there; the scan says, not a vote"}
    sg = ev.get("strong") if "strong" in ev else _strong(ev, cands, fmt)
    if sg:
        return {"value": sg["value"], "how": "strong", "why": sg["why"], "relation": sg["relation"]}
    wit =[w for w in ev["witness"].values() if len(w) == 1]
    if wit and len({_key(w[0], fmt) for w in wit}) == 1 and not any(len(w) > 1 for w in ev["witness"].values()):
        v = wit[0][0]
        names = [n for n, w in ev["witness"].items() if len(w) == 1]
        n = next((len(g["readings"]) for g in ev["groups"] if printed.same_number(g["value"], v, fmt)), 0)
        return {"value": v, "how": "fair", "why": f"{' and '.join(names)} {'have' if len(names) > 1 else 'has'} {v} on the line, no other value read; "
                f"{n} of {len(ev['said'])} readings"}
    alone = {r: x for r, x in ev["said"].items() if r not in (ev.get("merged") or {})}      # a merged line's values may be its neighbour's
    gs = groups(alone, fmt)
    if gs and len(alone) >= 3 and len(gs[0][1]) * 3 >= 2 * len(alone):
        v, rs = gs[0]
        return {"value": v, "how": "weak", "why": f"{len(rs)} of {len(alone)} readings that read the line alone, no sum or witness tells "
                "(readings of one model family share their misreads)"}
    return None


def _key(v, fmt):
    return _keys(v, fmt)


# ---- the structure, in words -----------------------------------------------------------------------------------------------------

def structure(al: dict, fmt) -> dict:
    """Lines not every reading has: {"lines": [{i, have, lack, merged: {rid: j}}], "own": [{after, words, figs, readings, split}]}.
    Readings set aside have no say here either."""
    say = [rid for rid in al["order"] if al["readings"][rid]["role"] not in ("set aside",)]
    lines = []
    for i in range(len(al["spine"]["rows"])):
        have = [r for r in say if i in al["readings"][r]["pairs"]]
        lack = [r for r in say if r not in have]
        merged = {r: al["readings"][r]["merged"][i] for r in lack if i in al["readings"][r]["merged"]}
        lines.append({"i": i, "have": have, "lack": lack, "merged": merged})
    own: dict = {}
    for rid in say:
        g = al["readings"][rid]
        inv = sorted(g["pairs"].items(), key=lambda x: x[1])
        for j in g["own"]:
            after = max((i for i, jj in inv if jj < j), default=-1)
            line = g["lines"][j]
            words = _words(line, g["tcols"], fmt)
            figs = tuple(sorted(_figs(line, fmt)))
            k = (after, words[:12] if words else figs[:3])
            x = own.setdefault(k, {"after": after, "words": label_of(g["tcols"], dict(zip([c["id"] for c in g["tcols"]], line)), fmt),
                                   "figs": [v for v in line if any(ch.isdigit() for ch in v)][:6], "readings": [], "split": {}})
            x["readings"].append(rid)
            if j in g["split"]:
                x["split"][rid] = g["split"][j]
    return {"lines": lines, "own": sorted(own.values(), key=lambda x: x["after"])}


# ---- the view ---------------------------------------------------------------------------------------------------------------------

def _letters(order: list[str], base: str | None) -> dict[str, str]:
    """A short name a reading: T the one the table stands on, A, B, C … the others in the order they were made."""
    out, n = {}, 0
    for rid in order:
        if rid == base:
            out[rid] = "T"
            continue
        if chr(ord("A") + n) == "T":
            n += 1
        out[rid] = chr(ord("A") + n) if n < 26 else f"R{n}"
        n += 1
    return out


def _runs(ids: list[str], every: list[str]) -> str:
    """'r002..r007, r010' for a list of row ids, in table order."""
    pos = {r: k for k, r in enumerate(every)}
    ks = sorted(pos[r] for r in ids if r in pos)
    out, s, prev = [], None, None
    for k in ks + [None]:
        if s is not None and (k is None or k != prev + 1):
            out.append(every[s] if s == prev else f"{every[s]}..{every[prev]}")
            s = None
        if k is not None and s is None:
            s = k
        prev = k
    return ", ".join(out)


def label_of_line(al: dict, i: int) -> str:
    line = al["spine"]["lines"][i]
    return " ".join(v for v in line if v and not any(ch.isdigit() for ch in v))[:60] or " ".join(line)[:60]


def view(el, st: dict | None = None, against: str | None = None, rows: list[str] | None = None, every: bool = False) -> dict:
    """The whole evidence, for the text and the --json: alignment, structure, and the figure cells the readings differ on, a doubt
    is open on or the print does not show in full (every figure cell with `every`), each with its witnesses, its sums (those over
    parts too) and what is named on its doubts (R132: evidence(), the same for every path)."""
    from . import typed as T
    st = st or el.state()
    fmt = numfmt.of(el.ref.slug, el.ref)
    if against:
        C = None
        al = align(el, st, against, fmt=fmt)
        sp = as_state(el.reading(against))
        W = page_witnesses(el.ref.slug, el.ref.page)
        places = line_places(al, W, fmt)
        rels = sums_of(sp, fmt)
    else:
        C = evidence(el, st, witnesses=True)
        al, sp, W, places, rels = C.al, st, C.W, C.places, C.rels
    struct = structure(al, fmt)
    rids = al["spine"]["rows"]
    keep = set(rows) if rows else None
    doubted = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i.get("open") and i.get("row") and i.get("col")} if C else set()
    cells, count = [], collections.Counter()
    for i, line in enumerate(al["spine"]["lines"]):
        for a in range(len(al["spine"]["cols"])):
            vals = said(al, i, a, readers_only=True)
            now = line[a] if a < len(line) else ""
            if not (T.figure_cell(now, a, fmt) or any(T.figure_cell(v, a, fmt) for v in vals.values())):
                continue
            filled = {r: x for r, x in vals.items() if (x or "").strip()}
            count["figure cells"] += 1
            count[f"read by {len(filled)}"] += 1
            gs = groups(filled, fmt)
            differ = len(gs) > 1 or bool(gs and now.strip() and not printed.same_number(now, gs[0][0], fmt))
            count["differ" if differ else "alike"] += 1
            if keep is not None and rids[i] not in keep:
                continue
            col = al["spine"]["cols"][a]
            if differ or every or (rids[i], col) in doubted or (C is not None and "?" in now):
                if C is not None:
                    ev = C.cell(rids[i], col)
                else:
                    ev = cell_evidence(al, i, a, fmt, W, places, rels, sp, {}, look=None, off={})
                    ev["label"] = label_of_line(al, i)
                ev["differ"] = differ
                cells.append(ev)
                if differ and ev["settled"]:
                    count["differ, settled"] += 1
    return {"ref": str(el.ref), "version": st.get("version"), "against": against, "align": al, "structure": struct, "cells": cells,
            "count": count, "witnesses": list(W), "sums": len(rels), "base": st.get("base"), "fmt": fmt, "evidence": C}


def _own_kind(o: dict, rids: list[str]) -> str:
    if o["split"]:
        return f"the figures of {rids[next(iter(o['split'].values()))]} again (one line read as two, or read twice)"
    figs = [f for f in o["figs"] if any(ch.isdigit() for ch in f)]
    if not figs or all(re.fullmatch(r"\D*1[5-9]\d\d\D*", f) or re.search(r"1[5-9]\d\d\D+1[5-9]\d\d", f) for f in figs):
        return "words only (a title, a head, a label on a line of its own)"
    return "figures no line of the spine holds"


def _two_said(x: dict) -> str:
    """A sum with a second unknown, in the view's few words (R82: it settles neither; the combinations of named values that close it)."""
    ps = x.get("pairs")
    return (f"two unknowns ({', '.join(x['unknown_cells'][:2])} doubted too), it settles neither; of the values named "
            + ("too many to try together" if ps is None else "no combination closes it" if not ps else
               ("only " if len(ps) == 1 else f"{len(ps)} combinations close it: ")
               + "; ".join(" with ".join(f"{k} {w}" for k, w in p.items()) for p in ps[:2]) + (" closes it" if len(ps) == 1 else "")))


def render(v: dict, say) -> None:
    """The view as text: readings, structure, then the cells that differ, each with its evidence (and a suggestion where it points
    away from the table's value)."""
    from . import typed as T
    al, st_ = v["align"], v["structure"]
    order = al["order"]
    L = _letters(order, v["base"] if not v["against"] else None)
    rids, cols = al["spine"]["rows"], al["spine"]["cols"]
    spine = "the table" if not v["against"] else f"reading {v['against']}"
    say(f"{v['ref']}@{v['version']}: {len(order)} readings aligned to {spine} ({len(rids)} lines x {len(cols)} columns): lines paired by "
        "the figures they share (by their words where none), columns by the figures they hold; a line whose figures pair better a column "
        "or two over slid and is read under that shift. Every reading has a say on the cells it read.")
    say("readings")
    for rid in order:
        g = al["readings"][rid]
        what = [f"{g['n_lines']} lines"]
        if g["role"] == "set aside":
            what.append("set aside (retired): no say")
        elif g["role"] == "not aligned":
            what.append("no line of it pairs with a line of the spine: no say")
        else:
            what.append(f"{len(g['pairs'])} on the spine's lines" + (f", {len(g['own'])} of its own" if g["own"] else ""))
            if g["missing"]:
                what.append(f"lacks {_runs([rids[i] for i in g['missing']], rids)}")
            if g["slid_cols"]:
                what.append(f"its figures stand {abs(g['slid_cols'])} column{'s' * (abs(g['slid_cols']) > 1)} "
                            f"{'right' if g['slid_cols'] > 0 else 'left'} of their heads (read where the figures pair)")
            by = collections.defaultdict(list)
            for i, k in g["shift"].items():
                by[k].append(rids[i])
            for k, ls in sorted(by.items()):
                what.append(f"{len(ls)} line{'s' * (len(ls) > 1)} slid {abs(k)} column{'s' * (abs(k) > 1)} {'right' if k > 0 else 'left'} "
                            f"({_runs(ls, rids)}): read under that shift")
        how = f", in {g['bands']} strips" if g.get("bands") else ""
        tag = ", the table stands on it (as read, before fixes)" if g["role"] == "table" else ""
        if g.get("typed"):
            tag += "; typed by an agent, not counted as a reading below"
        say(f"  {L[rid]} {rid} ({g.get('reader') or '?'}{how}{tag}): " + "; ".join(what))
    full = sum(1 for x in st_["lines"] if not x["lack"])
    say(f"structure: {full} of {len(rids)} lines in every reading" + (": lines some readings lack or add" if full < len(rids) or st_["own"] else ""))
    by_after = collections.defaultdict(list)
    for o in st_["own"]:
        by_after[o["after"]].append(o)

    def own_line(o):
        txt = (o["words"] or " ".join(o["figs"]))[:44]
        where = f"after {rids[o['after']]}" if o["after"] >= 0 else f"before {rids[0]}"
        return f"  + {where:12s} {txt!r:46s} {' '.join(L[r] for r in o['readings'])}: {_own_kind(o, rids)}"
    for o in by_after.get(-1, []):
        say(own_line(o))
    for x in st_["lines"]:
        i = x["i"]
        if x["lack"]:
            mg = "; ".join(f"{L[r]} reads it in one line with " + next((rids[n] for n in (i - 1, i + 1) if 0 <= n < len(rids)
                                                                       and al["readings"][r]["pairs"].get(n) == j), "a line beside it")
                           for r, j in x["merged"].items())
            say(f"  {rids[i]:14s} {label_of_line(al, i)[:44]!r:46s} in {' '.join(L[r] for r in x['have']) or 'no reading'}; "
                f"not in {' '.join(L[r] for r in x['lack'])}" + (f" ({mg})" if mg else ""))
        for o in by_after.get(i, []):
            say(own_line(o))
    c = v["count"]
    reads = ", ".join(f"{k.split()[-1]}: {n}" for k, n in sorted(((k, n) for k, n in c.items() if k.startswith("read by")),
                                                                  key=lambda x: -int(x[0].split()[-1])))
    say(f"cells: {c['figure cells']} figure cells; readings that read each: {reads}; alike {c['alike']}, differ {c['differ']}"
        + (f" ({c['differ, settled']} of them settled: by a sum or a look, evidence only)" if c.get("differ, settled") else "")
        + (f"; witnesses on the line: {', '.join(v['witnesses'])}" if v["witnesses"] else "; no other machine reading of the page (dig-a ocr SLUG PAGE)")
        + f"; {v['sums']} sums found")
    for ev in v["cells"]:
        parts = " · ".join([f"{g['value']} {''.join(L[r] for r in g['readings'])}" for g in ev["groups"]]
                           + ([f"blank {''.join(L[r] for r in ev['blank'])}"] if ev.get("blank") else []))
        w = "; ".join(f"{n}: {', '.join(x) if x else '–'}" for n, x in ev["witness"].items())
        s = "; ".join(f"sum {x['sum']}: " + (f"the print's own sum is off ({x['off']}), it settles nothing" if x.get("off")
                                             else f"not tried ({', '.join(x['held'][:3])} not fully read)" if x.get("held")
                                             else _two_said(x) if x.get("unknown")
                                             else f"closes with {', '.join(x['closes'][:4]) or 'none'}") for x in ev["sums"])
        named = [x for x in ev.get("extra") or [] if not printed.same_number(x, ev["now"], v.get("fmt")) and not any(printed.same_number(x, g["value"], v.get("fmt")) for g in ev["groups"])]
        if named:
            parts += " · named on its doubts or read on a crop: " + ", ".join(dict.fromkeys(named))
        mg = collections.defaultdict(list)
        for r, other in (ev.get("merged") or {}).items():
            mg[other].append(L[r])
        m = "; ".join(f"{''.join(x)} read it in one line with {o}" for o, x in mg.items())
        say(f"  {ev['row'] + '/' + ev['col']:22s} {ev['label'][:14]:14s} table {ev['now'] or '(blank)'} | {parts}"
            + (f" | {m}" if m else "") + (f" | {w}" if w else "") + (f" | {s}" if s else ""))
        gl = ev.get("glyphs") or {}
        if gl.get("says"):
            say(f"  {'':22s}   {gl['says']}")          # R135
        sg = ev.get("suggests")
        if sg and (sg["how"] in ("look", "corrected") or not printed.same_number(sg["value"].replace("(blank)", ""), ev["now"], v.get("fmt"))):     # where it points away from the table
            say(f"  {'':22s} → " + (f"look at the scan: {sg['why']}" if sg["how"] == "look" else sg["why"] if sg["how"] == "corrected" else f"{sg['value']} ({sg['how']}): {sg['why']}"))
        if ev.get("settled"):           # R131: the readings that differ here are evidence beside it, not a doubt
            st_ = ev["settled"]
            say(f"  {'':22s} = settled by {'a sum' if st_['how'] == 'sum' else 'a look at the print'}: {st_['why']}; a reading that differs here opens no doubt")
        elif ev.get("given"):           # R132: the digit the print does not show, given by the sum
            say(f"  {'':22s} = the sum gives {ev['given']['value']} for what the print does not show: {ev['given']['why']}")
        elif ev.get("against"):         # a digit the sum would give where a reading reads another: the print decides
            from . import settles as _S
            say(f"  {'':22s} = the sum would give {ev['against']['value']}, and at that digit {_S.print_words(ev['against']['print'])}: "
                "a look at a crop decides, not the sum")
        elif ev.get("rivals"):
            say(f"  {'':22s}   a sum closes with {ev['closes_with']} as the table holds its other lines, and would close with "
                f"{', '.join(ev['rivals'][:3])} too with other lines of it as a reading gave them: arithmetic does not settle it alone")
        elif (ev.get("loose") or {}).get("near"):
            say(f"  {'':22s}   a sum of rounded figures (within {ev['loose']['tol']:g}) cannot tell {ev['now']} from "
                f"{', '.join(ev['loose']['near'][:3])}: it fixes only the digits above twice its rounding")
        if v.get("evidence") is not None and not ev.get("settled") and not ev.get("given") and (ev.get("differ") or ev.get("held")):
            for ln in v["evidence"].elsewhere_lines(ev):
                say(f"  {'':22s}   {ln}")
    strong = sum(1 for ev in v["cells"] if ev.get("strong") or ev.get("given") or (ev.get("stands") and ev.get("open")))
    if strong and not v["against"]:
        say(f"{strong} cells arithmetic settles (a sum closes with one value and no other named for the cell): dig-a readings {v['ref']} "
            "--settle-strong lists what settling them all in one call would do (--apply does it)")
    say("Readings agreeing is not the print (one model family shares its misreads). Structure first: which lines and columns the print "
        "has. Then the figures that differ: a sum, the page's other readings, the readers on a crop (dig-a crossread CELL), your eye last. "
        "T is the reading the table stands on; --against RID aligns to a reading instead; --json for all of it.")


def _abbr(name: str) -> str:
    """A witness's name in a word: 'OCR (paddle)' -> paddle, 'PDF text layer' -> text."""
    m = re.search(r"\(([^)]+)\)", name)
    if m:
        return m.group(1)
    return "text" if "text layer" in name.lower() else name.split()[0].lower()


def _own_brief(gl: dict) -> str:
    """The book's own digits (R135) in a few characters: what they read and the digits they are not sure of, or why they cannot."""
    if not gl:
        return ""
    if gl.get("refused"):
        return "own –"
    d = gl.get("otherwise") or gl.get("reads") or gl.get("digits")
    if not d:
        return ""
    unsure = [i for i, x in enumerate(gl.get("sure") or []) if x != "sure"]
    return f"own {d}" + (f" ?[{','.join(str(i) for i in unsure)}]" if unsure else " sure")


def render_brief(v: dict, say, every: bool = False) -> None:
    """c041 (TDC: 170 KB for one page): the same view, one line a cell. The readings by letter; the lines only some readings have;
    each differing cell as `rNNN/col  TABLE | value READINGS · … | witness value … | own digits | sums | what settles it`. A cell
    settled already (a sum or a look on record) is counted and left out unless every (--all). The words of each part are in the
    long form (dig-a readings REF without --brief) and in --json."""
    from . import typed as T
    al, st_ = v["align"], v["structure"]
    order = al["order"]
    L = _letters(order, v["base"] if not v["against"] else None)
    rids = al["spine"]["rows"]
    say(f"{v['ref']}@{v['version']}: " + " · ".join(f"{L[r]} {r}" + (" (table)" if al["readings"][r]["role"] == "table" else "")
                                                   + (" typed" if al["readings"][r].get("typed") else "") for r in order))
    for o in st_["own"]:
        where = f"after {rids[o['after']]}" if o["after"] >= 0 else f"before {rids[0]}"
        say(f"  + {where}: {(o['words'] or ' '.join(o['figs']))[:40]!r} {''.join(L[r] for r in o['readings'])}")
    for x in st_["lines"]:
        if x["lack"]:
            say(f"  - {rids[x['i']]} {label_of_line(al, x['i'])[:30]!r} lacks in {''.join(L[r] for r in x['lack'])}")
    left = 0
    for ev in v["cells"]:
        if ev.get("settled") and not every:
            left += 1
            continue
        parts = " · ".join([f"{g['value']} {''.join(L[r] for r in g['readings'])}" for g in ev["groups"]]
                           + ([f"blank {''.join(L[r] for r in ev['blank'])}"] if ev.get("blank") else []))
        named = [x for x in ev.get("extra") or [] if not printed.same_number(x, ev["now"], v.get("fmt")) and not any(printed.same_number(x, g["value"], v.get("fmt")) for g in ev["groups"])]
        if named:
            parts += " · named " + ",".join(dict.fromkeys(named))
        w = " ".join(f"{_abbr(n)} {','.join(x) if x else '–'}" for n, x in ev["witness"].items())
        sums = []
        for x in ev["sums"]:
            if x.get("off") or x.get("held") or x.get("unknown"):
                continue
            sums.append(f"closes {','.join(x['closes'][:3])}" if x.get("closes") else "no sum closes")
        sm = "; ".join(dict.fromkeys(sums))
        if ev.get("settled"):
            tail = f"= {'sum' if ev['settled']['how'] == 'sum' else 'look'}"
        elif ev.get("given"):
            tail = f"= sum gives {ev['given']['value']}"
        elif ev.get("against"):
            tail = f"! sum would give {ev['against']['value']}: a crop decides"
        elif ev.get("rivals"):
            tail = f"~ {ev['closes_with']} closes, {','.join(ev['rivals'][:3])} too with other lines"
        elif (ev.get("loose") or {}).get("near"):
            tail = f"~ rounded sum cannot tell {','.join(ev['loose']['near'][:3])}"
        else:
            tail = ""
        sg = ev.get("suggests")
        if sg and not ev.get("settled") and sg["how"] == "look":
            tail += " → look"
        elif sg and not ev.get("settled") and sg["how"] != "corrected" and sg.get("value") is not None \
                and not printed.same_number(str(sg["value"]).replace("(blank)", ""), ev["now"], v.get("fmt")):
            tail += f" → {sg['value']} ({sg['how']})"
        own = _own_brief(ev.get("glyphs") or {})
        say(f"  {ev['row'] + '/' + ev['col']:20s} {ev['now'] or '(blank)'} | {parts}" + (f" | {w}" if w else "") + (f" | {own}" if own else "")
            + (f" | {sm}" if sm else "") + (f" | {tail.strip()}" if tail.strip() else ""))
    if left:
        say(f"  ({left} cells the readings differ on are settled already, by a sum or a look on record: --all lists them)")
    say("A-Z: readings (T the table's own); witness: the page's other readings on the line; own: the book's own digits (?[k]: not sure "
        "of digit k); = settled, ~ arithmetic does not settle it alone, ! the print decides, → where the evidence points. Without "
        "--brief: each part in words.")


# ---- R131: settling in bulk what arithmetic settles --------------------------------------------------------------------------------

def settles_words(ps: dict) -> str:
    from . import settles
    return settles.print_words(ps)


def _crop_named(el, st: dict, row: str, col: str) -> list[tuple[str, str]]:
    """What the readers read on a close crop of the cell, each with who read it: [(who, value)], as recorded with its open doubts (a
    first look, a crossread) or the cell's first look while it holds the value it was made on. [] where nobody asked them."""
    from . import firstlook
    said_ = []
    for i in el.open_issues(row, col):
        if i.get("col") != col:
            continue
        fl = firstlook.looked(st, i) or {}
        said_.append(fl.get("read"))
        said_.append(((i.get("detail") or {}).get("crossread") or {}).get("read"))
        said_.append(((i.get("detail") or {}).get("first_look") or {}).get("read"))
    said_.append((firstlook.looked(st, None, row, col) or {}).get("read"))
    out = []
    for x in said_:
        if isinstance(x, dict):
            out += [(f"{k} on a crop", str(w)) for k, w in x.items() if str(w or "").strip()]
        elif isinstance(x, str):
            for who, w in re.findall(r"([^;']*)'([^']*)'", x):
                who = who.strip(" ,:;") or "a reader"
                if w.strip():
                    out.append((who if "crop" in who else f"{who} on the crop", w))
    return out


def _crop_reads(el, st: dict, row: str, col: str) -> list[str]:
    """The values of _crop_named."""
    return [w for _who, w in _crop_named(el, st, row, col)]


READER_SAYS = {
    "vlm": "the vision model",
    "diga-suite": "dig-a suite",
    "diga-suite:4bit": "dig-a suite",
    "diga-vlm": "dig-a VLM",
    "diga-vlm:4bit": "dig-a VLM",
    "ocr": "the OCR",
    "textlayer": "the text layer",
}
THE_TABLE = "the table as it was "          # how readings_of names the table's own figure


VISION, OCR = "the vision model", "the OCR engines"
VISION_FAMILIES = (VISION, "diga-multi-family", "diga-vlm")
OCR_NAMES = ("ocr", "paddle", "rapid", "tesseract", "easyocr", "doctr")


def family_of(reader: str | None) -> str | None:
    """The family of readers a reading comes from: readings of one family fail alike, so only two of different families agreeing
    say what the print shows (judge 89c1). The vision model is one family wherever it read (the whole table, a crop); the OCR
    engines are one (paddle and rapid run the same recognition models; the pinned word and their crops); the text layer one;
    another model reader (a local VLM-OCR) one of its own. An imported or typed figure is no reader: None."""
    r = str(reader or "").strip().lower()
    if not r or r in ("import", "agent", "typed"):
        return None
    if r == "vlm" or r.startswith("vlm:") or "vision model" in r:
        return VISION
    if r in OCR_NAMES:
        return OCR
    if r in ("diga-vlm", "digavlm") or r.startswith(("diga-vlm:", "digavlm:")):
        return "diga-vlm"
    if r in ("diga-suite", "digasuite") or r.startswith(("diga-suite:", "digasuite:")):
        return "diga-multi-family"
    if r in ("diga-cell", "digacell", "digacellnet") or r.startswith(("diga-cell:", "digacell:", "digacellnet:")):
        return "diga-cell"
    return "the text layer" if r == "textlayer" else r


def _crop_family(who: str) -> str | None:
    """Family for a crop-reading label produced by `_crop_named`; never defaults non-VLM readers to OCR."""
    base = re.sub(r"\s+on\s+(?:a|the)\s+crop$", "", str(who or "").strip(), flags=re.I).strip()
    low = base.lower()
    if not low or low in ("a reader", "reader"):
        return None
    if "vision model" in low or low.startswith("vlm"):
        return VISION
    if (
        low in OCR_NAMES
        or low.startswith(("the ocr", "ocr ", "ocr(", "pp-ocr", "ppocr", "rapidocr", "paddleocr"))
        or any(low.startswith((n + " ", n + "(", n + ":")) for n in OCR_NAMES)
    ):
        return OCR
    return family_of(base)


def readings_of(el, st: dict, row: str, col: str, C=None, families: dict | None = None) -> list[tuple[str, str]]:
    """Every reading of one cell with who gave it, [(who, value)], each once: the kept readings of the table, the readers on a close
    crop of the cell, the OCR's word at its place (the pin's), and what an agent recorded a reader read (--read) where nothing else
    gives that value. Not the candidates a doubt names nor a value to use: those are questions, not readings. What the print shows
    as far as readers go (R132: a sum does not overrule the print).

    The table's own figure is named so (`who` starts with THE_TABLE): what the reading the table stands on read or typed there,
    before any fix; and what the cell held just before it was held ('1.734' before '1.73?'). A sum that gives another digit than
    that corrects the table; one that gives a digit where the table never held one restores it.
    `families` (a dict to fill): {(who, value): family_of the reading, None for a figure imported or typed and for what an agent
    recorded a reader read}."""
    C = C or evidence(el, st)
    out: list[tuple[str, str]] = []

    fam = {} if families is None else families

    def add(who, v, family=None):
        v = str(v or "").strip()
        if v and (who, v) not in out:
            out.append((who, v))
            fam[(who, v)] = family
    if row in C.ri and col in C.ci:
        for rid, v in said(C.al, C.ri[row], C.ci[col]).items():
            g = C.al["readings"][rid]
            name = READER_SAYS.get(g.get("reader"), g.get("reader") or rid)
            if g.get("role") == "table":
                add(THE_TABLE + ("typed" if g.get("reader") in ("agent", "typed") else "imported" if g.get("typed") else f"read ({name})"), v,
                    None if g.get("typed") else family_of(g.get("reader")))
            elif g.get("typed"):
                add("an earlier import of the table", v)
            else:
                add(f"{name} on the table", v, family_of(g.get("reader")))
    held_from = None
    for e in el.events():
        if e.get("event") == "correct" and e.get("row") == row and e.get("col") == col:
            if "?" in str(e.get("after") or "") and "?" not in str(e.get("before") or ""):
                held_from = e.get("before")
            elif "?" not in str(e.get("after") or ""):
                held_from = None
    if held_from and not any(w.startswith(THE_TABLE) and _digits(v) == _digits(held_from) for w, v in out):
        add(THE_TABLE + "before it was held", held_from)
    for who, v in _crop_named(el, st, row, col):
        add(who, v, _crop_family(who))
    now = str((st["rows"].get(row) or {}).get(col) or "")
    c = C.pins().get((row, col))
    if c and re.search(r"\d", now):
        for who, x in [("the OCR's word" + (f" ({', '.join(c['engines'])})" if c.get("engines") else ""), c.get("token"))] + \
                [(f"{k} on the pin's crop", v) for k, v in (c.get("crop") or {}).items() if k != "dpi"]:
            d = _digits(x)
            if d:
                add(who, numfmt.regroup(d, now.replace("?", "0"), C.fmt), OCR)
    try:                # R135: the book's own digits, a reader of a family of its own; a digit it is not sure of is a '?' of its reading
        from . import glyphs
        gv = glyphs.value(C.glyph(row, col) if hasattr(C, "glyph") else glyphs.at(el, st, row, col))
        if gv and re.search(r"\d", gv):
            add(glyphs.WHO, gv, glyphs.FAMILY)
    except Exception:          # noqa: BLE001  (a reader that cannot be asked says nothing)
        pass
    have = {_digits(v) for _w, v in out}
    for i in st["issues"].values():
        if i.get("row") != row or i.get("col") != col:
            continue
        for e in (i.get("fact") or {}).get("evidence") or []:
            if e.get("kind") == "read" and _digits(e.get("value")) and _digits(e.get("value")) not in have:
                add(f"{e.get('reader')}, as recorded on {i['id']}", e.get("value"))
    return out


def at_place(printed: str, use: str | None, readings: list[tuple[str, str]]) -> dict | None:
    """Where a cell shows no digit ('?') and `use` gives one: what each reading has there. {at: the hidden places (digits of the
    figure, from 0), gives: the digits `use` puts there, same: [who reads them], other: {digits: [who reads those]}}. A reading says
    something of the place only when it lines up with what the cell shows: as many digits, every shown one the same. None where
    `use` gives no hidden digit, or does not line up with the cell itself (a figure not shown at all, '?', has no place to compare).
    With no `use` (a cell being held): every reading's digits at the places held are `other`."""
    p, u = re.findall(r"[\d?]", str(printed or "")), re.findall(r"\d", str(use or ""))
    if use is None:
        u = None
    if "?" not in p or len(p) < 2 or (u is not None and ("?" in str(use) or len(p) != len(u) or any(a != "?" and a != b for a, b in zip(p, u)))):
        return None
    hid = [k for k, ch in enumerate(p) if ch == "?"]
    gives = "".join(u[k] for k in hid) if u is not None else None
    same, other = [], {}
    for who, w in readings:
        d = re.findall(r"\d", str(w or ""))
        if "?" in str(w or "") or len(d) != len(p) or any(a != "?" and a != b for a, b in zip(p, d)):
            continue
        got = "".join(d[k] for k in hid)
        (same if got == gives else other.setdefault(got, [])).append(who)
    return {"at": hid, "gives": gives, "same": same, "other": other, "n": len(p)}


def looks_at(el, st: dict, row: str, col: str, more: list | None = None) -> list[dict]:
    """The looks at the print recorded on one cell that say a digit: [{by, at, how, digits: {place: digit}, untold: {places},
    value?}]. A crop that names a digit ('700:[2]=9 …') or says it cannot be told ('700:[2]=? …': `untold`), a fact of a decision,
    a settlement, a correction or a check on the cell (`more`: those given in the call being checked), and a whole figure read at a look (a correction with what was seen, a figure checked against the
    print, a doubt settled as printed with what was seen): its digits, where it lines up with what the cell shows now."""
    p = re.findall(r"[\d?]", str((st["rows"].get(row) or {}).get(col) or ""))
    mine = {i["id"]: i for i in st["issues"].values() if i.get("row") == row and i.get("col") == col}
    out = []

    def crops(fact, by, at, how):
        val = re.findall(r"[\d?]", str((fact or {}).get("value") or ""))
        for e in (fact or {}).get("evidence") or []:
            if e.get("kind") == "crop" and (e.get("digits") or e.get("untold")) and len(val) == len(p):
                out.append({"by": by, "at": at, "how": f"{how}, on a crop at {e.get('dpi')} dpi", "dpi": e.get("dpi"),
                            "digits": {int(d["at"]) % len(p): str(d["char"]) for d in e.get("digits") or [] if -len(p) <= int(d["at"]) < len(p)},
                            "untold": {int(k) % len(p) for k in e.get("untold") or [] if -len(p) <= int(k) < len(p)}})

    def whole(value, by, at, how):
        d = re.findall(r"\d", str(value or ""))
        if "?" not in str(value or "") and len(d) == len(p) and all(a == "?" or a == b for a, b in zip(p, d)):
            out.append({"by": by, "at": at, "how": how, "value": str(value), "digits": dict(enumerate(d))})
    for e in el.events():
        k = e.get("event")
        here = e.get("row") == row and e.get("col") == col
        if e.get("fact") and (here or e.get("issue") in mine):
            crops(e["fact"], e.get("by"), e.get("at"), {"decide": "a decision", "resolve": "a doubt settled", "resettle": "a doubt settled",
                                                         "correct": "a correction", "checked": "a check against the print"}.get(k, k))
        if k == "correct" and here and str(e.get("seen") or "").strip():
            whole(e.get("after"), e.get("by"), e.get("at"), "corrected after a look")
        elif k == "checked" and here and str(e.get("seen") or "").strip():
            whole(e.get("value"), e.get("by"), e.get("at"), "checked against the print")
        elif k in ("resolve", "resettle") and e.get("issue") in mine and str(e.get("seen") or "").strip() and e.get("outcome") in LOOK_OUTCOMES:
            whole(mine[e["issue"]].get("value"), e.get("by"), e.get("at"), f"settled {e.get('outcome')} after a look")
    for x in more or []:
        if (x.get("digits") or x.get("untold")) and all(-len(p) <= int(d["at"]) < len(p) for d in x.get("digits") or []):
            out.append({"by": "this call", "at": None, "how": f"this call's crop at {x.get('dpi')} dpi", "dpi": x.get("dpi"),
                        "digits": {int(d["at"]) % len(p): str(d["char"]) for d in x.get("digits") or []},
                        "untold": {int(k) % len(p) for k in x.get("untold") or [] if -len(p) <= int(k) < len(p)}})
    return out


def _on_run(L: list, d: list, shorter: bool) -> dict:
    if len(d) > len(L) and any(d[o:o + len(L)] == L for o in range(len(d) - len(L) + 1)):
        return dict(enumerate(L))
    at = [o for o in range(len(L) - len(d) + 1) if d and L[o:o + len(d)] == d] if shorter and len(d) < len(L) else []
    return {at[0] + j: x for j, x in enumerate(d)} if len(at) == 1 else {}


def look_backing(el, st: dict, row: str, col: str, value: str, crops: list | None = None, C=None) -> dict | None:
    from . import settles
    L = re.findall(r"\d", str(value or ""))
    if not L or "?" in str(value):
        return None
    fam: dict = {}
    rs = [(w, v) for w, v in readings_of(el, st, row, col, C, families=fam) if fam.get((w, v))]
    if len({"".join(re.findall(r"[\d?]", v)) for _w, v in rs}) < 2:
        return None
    same = [(w, dict(enumerate(re.findall(r"[\d?]", v)))) for w, v in rs if len(re.findall(r"[\d?]", v)) == len(L)]
    same += [(w, run) for w, v in rs if (run := _on_run(L, re.findall(r"[\d?]", v), not same))]
    need = settles.untold_dpi(el.ref.slug, el.ref.page)
    named = {int(d["at"]) % len(L) for x in crops or [] if int(x.get("dpi") or 0) >= need
             for d in x.get("digits") or [] if -len(L) <= int(d["at"]) < len(L) and str(d["char"]) == L[int(d["at"]) % len(L)]}
    at, open_ = {}, []
    for k in range(len(L)):
        if any(k in d for _w, d in same) and {d[k] for _w, d in same if k in d} == {L[k]}:
            continue
        reads: dict = {}
        for w, d in same:
            if k in d:
                reads.setdefault(d[k], []).append(w)
        at[k] = reads
        if not reads.get(L[k]) and k not in named:
            open_.append(k)
    return {"value": str(value), "at": at, "open": open_, "dpi": need, "readers": rs}


def _by_value(readers: list) -> list:
    out: dict = {}
    for w, vv in readers:
        out.setdefault(vv, set()).add(w)
    return list(out.items())


def look_refusal(el, row: str, col: str, b: dict, cell: str) -> str:
    v = b["value"]
    pos = [m.start() for m in re.finditer(r"\d", v)]
    held = "".join("?" if i in {pos[k] for k in b["open"]} else ch for i, ch in enumerate(v))
    who = "; ".join(f"[{k}] " + (", ".join(f"{d} by {' and '.join(sorted(set(ws)))[:90]}" for d, ws in sorted(b["at"][k].items())) or "no reader lines up")
                    for k in b["open"][:4])
    alts = [x for x in dict.fromkeys(re.sub(r"[^\d,.\s]", "", vv).strip() for _w, vv in b["readers"]) if len(re.findall(r"\d", x)) == len(pos)]
    alts = [x for x in alts if x != v]
    cands = "|".join(dict.fromkeys([v] + alts))
    ref = f"{el.ref}/{row}/{col}"
    head = (f"{ref}: '{v}' puts a digit where the readers of this cell disagree that none of them reads there: digit "
            + ", ".join(f"[{k}]" for k in b["open"]) + f" of '{v}' ({who}{'; …' if len(b['open']) > 4 else ''}). A look is evidence there "
            f"when it names that digit on a crop that can show it: dig-a view {ref} --dpi {b['dpi']}, then fix again with --crop "
            f"\"{b['dpi']}:" + "".join(f"[{k}]={re.findall(r'[0-9]', v)[k]}" for k in b["open"]) + " what the crop shows\".")
    if alts and re.search(r"\d", held):
        return (head + " Where it cannot be told on that crop, the cell keeps what the print shows with the readings as candidates: "
                f"dig-a hold {ref} --to \"{held}\" --candidates \"{cands}\" --use … --why readers-differ --evidence … --seen … "
                f"(the cell holds '{cell}' now)")
    return (head + " The readers read: " + "; ".join(f"'{vv}' by {' and '.join(sorted(ws))[:90]}" for vv, ws in _by_value(b["readers"]))
            + f". None of them has these digits where the look puts them (the cell holds '{cell}' now).")


FIGURE_WHY = {"not-printed", "binding", "edge-cut", "faint", "rule-hides", "damaged", "smudge", "look-alike", "misread", "readers-differ",
              "reader-unsure", "ocr-differs"}      # reasons.toml: a doubt with only these asks which figure the cell prints


def about_figure(i: dict, held: bool = False) -> bool:
    """Does this doubt ask which figure its cell prints, and nothing else? One raised because readings differ (the OCR, a reader, a
    typed figure against the model: firstlook.disagreement), or an agent's own whose reasons are all of the print or the reading
    (faint, a smudge, look-alike digits, readers differ). Not a sum that is off, a misprint, a line misplaced, anything said 'other',
    a reviewer's own doubt or one a person's reading settled: arithmetic on the figure does not answer those. `held`: on a cell that
    does not show every digit, 'sum-off' is how agents said "the sum would give the digit" (tabgencom p67 '90?': "904 closes the
    column"): it asks for the figure too."""
    from . import firstlook
    from .element import is_person
    if not (i.get("row") and i.get("col")) or is_person(i.get("settles")) or str(i.get("found_by") or "") in ("person", "check:sum"):
        return False
    if firstlook.disagreement(i):
        return True
    why = set(i.get("why") or [])
    return bool(why) and why <= (FIGURE_WHY | {"sum-off"} if held else FIGURE_WHY)


def named_values(el, st: dict, row: str, col: str, pins: dict | None = None) -> list[str]:
    """The values named for a cell beside what the kept readings gave: what the readers read on a close crop (a first look, a
    crossread kept on its doubt), the typed figure and the model's of a check:typed doubt, the OCR's word (a check:pin doubt, the
    pin's own), the reads and candidates an agent recorded as fields (R114), a reviewer's candidate, a value to use. Whole figures
    only (no '?'): each is a candidate the sums are asked about, none is evidence by itself."""
    out = list(_crop_reads(el, st, row, col))
    for i in st["issues"].values():
        if not i.get("open") or i.get("row") != row or i.get("col") != col:
            continue
        d = i.get("detail") or {}
        out += [d.get("typed"), d.get("token"), d.get("candidate"), i.get("use")]
        out += [m.get("value") for m in d.get("model") or [] if isinstance(m, dict)]
        for e in (i.get("fact") or {}).get("evidence") or []:
            if e.get("kind") == "read":
                out.append(e.get("value"))
            elif e.get("kind") == "candidates" and not e.get("ref") and e.get("of") != "key":      # a key's readings are no figure
                out += list(e.get("values") or [])
    me = f"{el.ref}/{row}/{col}"
    for i in st["issues"].values():         # candidates another doubt of the table names for this cell (a total's, of the line that would close it)
        if i.get("open"):
            out += [v for e in (i.get("fact") or {}).get("evidence") or [] if e.get("kind") == "candidates" and e.get("ref") == me
                    for v in e.get("values") or []]
    now = str((st["rows"].get(row) or {}).get(col) or "")
    c = (pins or {}).get((row, col))
    if c and re.search(r"\d", now):
        for x in [c.get("token")] + [v for k, v in (c.get("crop") or {}).items() if k != "dpi"]:
            d = _digits(x)
            if d:
                out.append(numfmt.regroup(d, now.replace("?", "0"), numfmt.of(el.ref.slug, el.ref)))
    seen, res = set(), []
    for x in out:
        x = str(x or "").strip()
        if x and "?" not in x and re.search(r"\d", x) and x not in seen:
            seen.add(x)
            res.append(x)
    return res


# ---- R132: one evidence for a cell, for every path that raises, words, lists, holds or closes a doubt on a figure ------------------

_CELLS: dict = {}       # (element log, its size, witnesses) -> Cells


class _OffOver(dict):
    """print_off of a table, and of every other part a sum of it reaches (a key `pN/PART/rNNN`): a total on the next page whose gap
    was settled after a look (as printed, not an error, a misprint kept) stops the sum as one on this page does."""

    def __init__(self, own: dict, C):
        super().__init__(own)
        self._C, self._parts = C, {}

    def __bool__(self) -> bool:
        return True

    def _far(self, k) -> str | None:
        rk = k[0] if isinstance(k, tuple) and k and isinstance(k[0], str) else ""
        if "/" not in rk:
            return None
        part, _, row = rk.rpartition("/")
        if part not in self._parts:
            try:
                self._parts[part] = print_off(self._C._where(rk)[1])
            except Exception:          # noqa: BLE001  (a part that cannot be read: nothing is on record there)
                self._parts[part] = {}
        got = self._parts[part].get((row, k[1]))
        return f"{part}/{got}" if got else None

    def __contains__(self, k) -> bool:
        return dict.__contains__(self, k) or self._far(k) is not None

    def __getitem__(self, k):
        return dict.__getitem__(self, k) if dict.__contains__(self, k) else self._far(k) or dict.__getitem__(self, k)

    def get(self, k, default=None):
        return self[k] if k in self else default


class Cells:
    """The evidence of the cells of one table, worked out once: every kept reading aligned to it, its sums (those whose block
    began on a part before too), who looked, where the print's own sum is off, the values named on its doubts. `cell(row, col)` is
    cell_evidence with all of it; `lines(ev)` the same short lines for every command that words a doubt."""

    def __init__(self, el, st: dict | None = None, witnesses: bool = False):
        self.el, self.st = el, st or el.state()
        self.fmt = numfmt.of(el.ref.slug, el.ref)
        self.table = self.st.get("kind") == "table"
        self.al = align(el, self.st, fmt=self.fmt)
        self.ri = {r: k for k, r in enumerate(self.al["spine"]["rows"])}
        self.ci = {c: k for k, c in enumerate(self.al["spine"]["cols"])}
        self.rels = sums_of(self.st, self.fmt, el) if self.table else []
        self.lk = looks(el, self.st)
        self.off = _OffOver(print_off(self.st), self)
        self.fixes = corrections(el)
        self.W = page_witnesses(el.ref.slug, el.ref.page) if witnesses else {}
        self.places = line_places(self.al, self.W, self.fmt) if witnesses else {}
        self._pins = None
        self._far: dict = {}
        self._own = _reader(self.al)
        self._twins: dict = {}
        self._glyphs = None

    def glyph(self, row: str, col: str) -> dict | None:
        """R135: the cell as the book's own digits read it (glyphs.reads, once a table), or None: the book has no such reader, the
        table is not of figures, or the cell prints none."""
        if self._glyphs is None:
            try:
                from . import glyphs
                self._glyphs = glyphs.reads(self.el, self.st) if self.table else {}
            except Exception:          # noqa: BLE001
                self._glyphs = {}
        return self._glyphs.get((row, col))

    def glyph_otherwise(self, row: str, col: str) -> dict | None:
        """Where the book's own digits read another digit than the cell shows, sure (glyphs.otherwise), or None."""
        try:
            from . import glyphs
            return glyphs.otherwise(self.glyph(row, col))
        except Exception:          # noqa: BLE001
            return None

    def pins(self) -> dict:
        if self._pins is None:
            try:
                from . import explain, pin
                self._pins = explain.pin_cells(pin.load(self.el, self.st)) if pin.sidecar_path(self.el).exists() else {}
            except Exception:          # noqa: BLE001  (no pin, or one made before the table changed: no word of the OCR's to name)
                self._pins = {}
        return self._pins

    def read(self, r: str, c: str) -> list[str]:
        """The values in question for a cell of a sum (the joint test, R131): what the kept readings gave, and what is named on the
        cell's own open doubts (the readers on a crop, a typed figure and the model's, candidates): two doubted cells of one sum do
        not each stand on the other being right. Of this table, or of another part a block runs over (pN/part/rNNN). The OCR's word on
        a cell nobody doubts is information (R41), not a value in question."""
        if "/" not in r:
            if "open" not in self._far:
                self._far["open"] = {(i.get("row"), i.get("col")) for i in self.st["issues"].values() if i.get("open")}
            more = named_values(self.el, self.st, r, c, None) if (r, c) in self._far["open"] else []
            o = self.glyph_otherwise(r, c)      # R135: a figure the book's own digits read otherwise, sure, is a value in question too:
            return [*self._own(r, c), *more, *([o["value"]] if o else [])]     # a sum that closes on it as well settles nothing alone
        part, _, row = r.rpartition("/")
        if part not in self._far:
            try:
                from .element import Element
                e = Element(lib.Ref.parse(f"{self.el.ref.slug}/{part}"))
                st_ = e.state()
                rd = _reader(align(e, st_, fmt=self.fmt))
                opn = {(i.get("row"), i.get("col")) for i in st_["issues"].values() if i.get("open")}
                self._far[part] = lambda row_, c_, e=e, st_=st_, rd=rd, opn=opn: [
                    *rd(row_, c_), *(named_values(e, st_, row_, c_, None) if (row_, c_) in opn else [])]
            except Exception:          # noqa: BLE001
                self._far[part] = lambda *_: []
        return self._far[part](row, c)

    def named(self, row: str, col: str) -> list[str]:
        o = self.glyph_otherwise(row, col)
        return [*named_values(self.el, self.st, row, col, self.pins()), *([o["value"]] if o else [])]

    def _where(self, rk: str) -> tuple:
        """(element, state, row) of a row of a sum: of this table, or pN/part/rNNN of another part."""
        if "/" not in rk:
            return self.el, self.st, rk
        part, _, row = rk.rpartition("/")
        got = self._far.get(("part", part))
        if got is None:
            from .element import Element
            e = Element(lib.Ref.parse(f"{self.el.ref.slug}/{part}"))
            got = self._far[("part", part)] = (e, e.state())
        return got[0], got[1], row

    def in_question(self, cells: list, k: tuple) -> str | None:
        """Is another cell of a sum a second unknown, as dig-a's claim check has it (settles._sum, R82)? Not fully read, or carrying
        an open doubt, unless it is restored by a claim that holds (it then counts by its value) or its only doubt is the sum doubt on
        this very sum. The reason in a few words, or None."""
        from . import settles
        try:
            e, s, r = self._where(k[0])
            c = k[1]
            text = str((s["rows"].get(r) or {}).get(c) or "")
            held = "?" in text
            doubts = settles._doubted(e, s, r, c)
            if not held and not doubts:
                return None
            rv = settles.restored(e, s, r, c)
            if rv is not None and "?" not in str(rv):
                return None
            if not held:
                full = lambda kk: (str(self._where(kk[0])[0].ref), self._where(kk[0])[2], kk[1])      # noqa: E731
                total = next((full(x) for x, f in cells if f > 0), None)
                if total and settles._sum_doubt_of(e, s, r, c, total, {full(x) for x, f in cells if f < 0}):
                    return None
        except Exception:          # noqa: BLE001  (a part that cannot be read: its cell is not known to be clear)
            return f"{k[0]}/{k[1]} cannot be read"
        return f"{k[0]}/{k[1]} " + ("is not fully read" if held else f"is doubted too ({', '.join(doubts)})")

    def checked(self, ev: dict, value: str, sums: list) -> tuple[list[str], str | None]:
        """The claims of these sums that dig-a's checker takes for the cell with `value` (settles.check, run now): what a line may
        tell an agent to record, and what the bulk settle rests on. (claims, why the first one refused is refused)."""
        from . import settles
        ok, why = [], None
        for cl in dict.fromkeys(s.get("claim") for s in sums):
            if not cl:
                continue
            try:
                settles.check(self.el, self.st, ev["row"], ev["col"], value, cl)
                ok.append(cl)
            except lib.DigaError as e:
                why = why or str(e)[:200]
        return ok, why

    def cell(self, row: str, col: str, extra: list | None = None) -> dict | None:
        """The cell's evidence (cell_evidence), the values named on its doubts and `extra` taken as candidates; None for a cell the
        table does not have."""
        if row not in self.ri or col not in self.ci:
            return None
        ev = cell_evidence(self.al, self.ri[row], self.ci[col], self.fmt, self.W, self.places, self.rels, self.st, self.fixes,
                           extra=[*self.named(row, col), *(extra or [])], look=self.lk.get((row, col)), off=self.off, read=self.read,
                           question=self.in_question)
        ev["label"] = label_of_line(self.al, self.ri[row])
        ev["open"] = [i["id"] for i in self.st["issues"].values() if i.get("open") and i.get("row") == row and i.get("col") == col]
        g = self.glyph(row, col)
        if g:                           # R135: the book's own digits, one more reader of the cell (evidence, never a decision)
            from . import glyphs
            o = glyphs.otherwise(g)
            ev["glyphs"] = {"says": glyphs.says(g, glyphs.usable(self.el.ref.slug)), "reads": glyphs.value(g), "otherwise": o,
                            "refused": g.get("refused"), **({k: g["read"][k] for k in ("digits", "conf", "runner", "sure", "off", "held", "cut")}
                                                            if g.get("read") else {})}
            if o or g.get("read", {}).get("held"):
                # what is measured of it at this kind of place (never its share right on held-out digits: those are easy cells)
                from . import typed as T_
                same_ = lambda a, b: printed.same_number(a, b, self.fmt)      # noqa: E731
                live = [s for s in ev["sums"] if not s.get("off") and not s.get("held") and not s.get("unknown")]
                kind = ("held" if not o else
                        "pair" if any(same_(w, o["value"]) for w in ev.get("rivals") or []) else
                        "mends" if any(any(same_(w, o["value"]) for w in s["closes"]) for s in live) else
                        "sum" if any(s["closes"] for s in live) else "readings")
                ev["glyphs"]["kind"] = kind
                ctx = glyphs.context(kind, glyphs.usable(self.el.ref.slug), self.el.ref.slug)
                if ctx and ev["glyphs"]["says"] and (o or any(g["read"]["sure"][j] != "unsure" for j in g["read"]["held"])):
                    ev["glyphs"]["says"] += ". " + ctx
            if o and (ev.get("settled") or {}).get("how") == "sum":
                # a sum that closes is no proof of what is printed (a line and its total misread alike close too; a misprint closes
                # nothing and stays): where a reader of another family reads another digit there, sure, the value is not settled
                # in silence. A look at the print that read the table's figure settles it, as before
                from . import typed as T
                lk = self.lk.get((row, col))
                now = ev["now"]
                ev["glyphs"]["against_sum"] = True
                ev["settled"] = ({"how": "look", "why": f"{lk['by']} looked at the print ({lk['how']}; seen: {str(lk.get('seen'))[:80]})",
                                  "by": lk["by"], "at": lk.get("at")}
                                 if lk and (lk.get("value") == now or printed.same_number(str(lk.get("value") or ""), now, self.fmt)) else None)
        if ev.get("given"):
            # R132, a sum does not overrule the print: where a reading of the cell or a look recorded on it reads another digit at
            # the place the sum would fill, the sum gives nothing by itself (`against`: what it would give, and who reads what there)
            from . import settles
            try:
                ps = settles.print_says(self.el, self.st, row, col, ev["given"]["value"], C=self)
            except Exception:          # noqa: BLE001
                ps = None
            if ps and ps["verdict"] in settles.AGAINST:
                ev["against"], ev["given"] = {**ev["given"], "print": ps}, None
            elif ps:
                ev["given"]["print"] = ps
        return ev

    def elsewhere(self, ev: dict, limit: int = 3) -> dict:
        """The lines of other parts of the book that print what this cell's line prints (across.elsewhere), the values named for the
        cell as the candidates a line may hold."""
        from . import across
        cands = [ev["now"], *ev.get("read", []), *([ev["given"]["value"]] if ev.get("given") else [])]
        try:
            return across.elsewhere(self.el, self.st, ev["row"], [c for c in cands if c and "?" not in c], limit, self.fmt)
        except Exception:          # noqa: BLE001  (a book whose other parts cannot be read: no other place, said as none)
            return {"label": "", "head": "", "lines": [], "more": 0}

    def elsewhere_lines(self, ev: dict, limit: int = 3) -> list[str]:
        from . import across
        got = self.elsewhere(ev, limit)
        ref = f"{self.el.ref}/{ev['row']}/{ev['col']}"
        n = len(got["lines"]) + got["more"]
        if n > ELSEWHERE_MANY:          # a name many lines carry ('Autres pays' under one heading) points at no one place
            return [f"elsewhere in the book: {n} lines are named like this one, too many to be one place: dig-a map {self.el.ref.slug} "
                    f"--for {ref} lists them with their figures"]
        out = ["elsewhere in the book: " + across.say_line(x) for x in got["lines"]]
        if got["lines"]:
            hold = any(x["holds"] for x in got["lines"])
            out.append((f"  ({got['more']} more lines named so: dig-a map {self.el.ref.slug} --for {ref}) " if got["more"] else "  ")
                       + ("if it is the same figure printed again (the same thing counted, not another statistic that is equal), it "
                          "settles it: --settled-by same:pN/PART/ROW/COL" if hold else
                          "if they are the items this line adds up, their sum settles it: --settled-by sum:THIS=pN/PART/ROW/COL+…"))
        return out

    def twins(self, col: str) -> list[dict]:
        """The other columns of the table that hold the same figure as this one on most of its clean lines: [{col, lines, differ}].
        Two statistics that are often equal (a general and a special trade), or one figure printed twice (settles.twin_columns)."""
        if col not in self._twins:
            from . import settles
            out = []
            for c in [x["id"] for x in self.st["columns"]][1:]:
                if c == col:
                    continue
                try:
                    tw = settles.twin_columns(self.el, self.st, col, c, self.fmt, extend=False)
                except Exception:          # noqa: BLE001
                    continue
                if tw["lines"] >= TWIN_LINES and tw["equal"] >= TWIN_SHARE * tw["lines"]:
                    out.append({"col": c, "lines": tw["lines"], "differ": tw["differ"]})
            self._twins[col] = sorted(out, key=lambda t: t["differ"] / t["lines"])[:2]
        return self._twins[col]

    def twin_lines(self, ev: dict) -> list[str]:
        """What the other column of the line shows, as a witness (judges 1725, 35f2): a column that is equal to this one on most
        lines of the table says where to look; it is no `same:`, however many lines agree."""
        out = []
        for t in self.twins(ev["col"]):
            v = str((self.st["rows"].get(ev["row"]) or {}).get(t["col"]) or "").strip()
            if not v or "?" in v or _nothing(v, self.fmt):
                continue
            out.append(f"the line's {t['col']} prints {v}: a witness, not proof (that column is equal to this one on "
                       f"{t['lines'] - t['differ']} of {t['lines']} clean lines of the table"
                       + (": two figures often equal, not one printed twice" if t["differ"] else
                          ", which a total and its only part or two statistics that agree here are too") + "): it says where to look")
        return out

    def lines(self, ev: dict, issue: str | None = None, places: bool = True, max_sums: int = 3) -> list[str]:
        """What the evidence says of one cell, in short lines, the same wherever a doubt on it is raised, worded, listed, held or
        closed: each sum it is in with what each value named does to it; what arithmetic settles, with the claim to record; the other
        places of the book that print its line. [] where there is nothing to say (no sum through it, no other place)."""
        return lines(ev, self, issue, places, max_sums)


def evidence(el, st: dict | None = None, witnesses: bool = False) -> Cells:
    """The table's Cells, kept while its log is as it was."""
    try:
        size = el.log.stat().st_size
    except OSError:
        size = 0
    st = st or el.state()
    key = (str(el.log), size, st.get("version"), witnesses)
    if key not in _CELLS:
        if len(_CELLS) > 64:
            _CELLS.clear()
        _CELLS[key] = Cells(el, st, witnesses)
    return _CELLS[key]


NOTHING = "no sum runs through the cell and no other part of the book is found to print its line"
ELSEWHERE_MANY = 6      # more lines elsewhere named like the cell's line than this: no one place, said as a count
TWIN_LINES = 10         # clean lines two columns must share, and the share of them on which they are equal, before one is shown as a
TWIN_SHARE = 0.75       # witness of the other on the line in doubt


def at_doubt(el, row: str, col: str, extra: list | None = None, issue: str | None = None, st: dict | None = None,
             limit: int = 700, cells=None) -> tuple[str, dict | None]:
    """What a doubt on a figure says before any look (R132): the cell's evidence lines as one text (the sums it is in and what each
    value named does to them, the other places of the book that print its line), and the evidence itself. ('', None) for a cell
    that is no figure of a table."""
    try:
        C = cells if cells is not None else evidence(el, st)
        ev = C.cell(row, col, extra) if C.table else None
    except Exception:          # noqa: BLE001  (a table whose readings cannot be aligned: the doubt is worded without them)
        return "", None
    if ev is None:
        return "", None
    ls = [x.strip() for x in C.lines(ev, issue)]
    text = "; ".join(ls) if ls else NOTHING
    return (text[:limit] + (" …" if len(text) > limit else "")), ev


def tell(el, row: str, col: str, issue: str | None = None, extra: list | None = None) -> list[str]:
    """What a command says at once to an agent that holds or decides a figure and leaves it open (R132, told not refused): the
    evidence lines where arithmetic or another place of the book separates the values named for the cell; [] where they do not."""
    try:
        C = evidence(el)
        ev = C.cell(row, col, extra) if C.table else None
    except Exception:          # noqa: BLE001
        return []
    if ev is None:
        return []
    if not (ev.get("stands") or ev.get("given") or ev.get("against") or ev.get("strong") or ev.get("rivals")
            or (ev.get("loose") or {}).get("near")):
        got = C.elsewhere(ev)
        if not any(x["holds"] for x in got["lines"]) and not got["lines"]:
            return []
    return C.lines(ev, issue)


def claim_of(relation: str) -> str | None:
    """A sum's equation (`A + B..C = T ±N`) as the claim `--settled-by` takes (`sum:T=A+B..C±N`); None for one with a factor (a
    quantity over two columns: named by hand, docs/review.md)."""
    if "*" in relation or relation.count("=") != 1:
        return None
    lhs, rhs = relation.split("=")
    m = re.search(r"\s*±\s*([\d.,]+)\s*$", rhs)
    tol = ""
    if m:
        tol, rhs = "±" + m.group(1), rhs[:m.start()]
    if "+" in rhs or not rhs.strip():
        return None
    return "sum:" + rhs.strip() + "=" + "+".join(x.strip() for x in lhs.split("+")) + tol


def _off(g: float) -> str:
    from . import explain
    return explain.fmt(abs(round(g, 6)))


def lines(ev: dict, C: Cells | None = None, issue: str | None = None, places: bool = True, max_sums: int = 3) -> list[str]:
    """Cells.lines."""
    from . import typed as T
    fmt = C.fmt if C is not None else None
    now = ev["now"]
    ref = f"{C.el.ref}/{ev['row']}/{ev['col']}" if C is not None else f"{ev['row']}/{ev['col']}"
    shown = []
    for v in [now, *[g["value"] for g in ev["groups"]], *ev.get("extra", [])]:
        if v and "?" not in v and not any(printed.same_number(v, x, fmt) for x in shown):
            shown.append(v)
    out = []
    gl = ev.get("glyphs") or {}
    if gl.get("says"):
        out.append(gl["says"])          # R135: the book's own digits on the cell, a reader of another family
    for s in ev["sums"][:max_sums]:
        if s.get("off"):
            out.append(f"sum {s['sum']}: the print's own sum is off ({s['off']}), it settles nothing")
            continue
        if s.get("held"):
            out.append(f"sum {s['sum']}: not tried, {', '.join(s['held'][:3])} not fully read (restore it first, or together: --with)")
            continue
        if s.get("unknown"):            # R82: two unknowns; what the values named for them leave together is evidence, not a settlement
            me = f"{ev['row']}/{ev['col']}"
            say_pair = lambda p: " with ".join(f"{k} {v}" if k != me else str(v) for k, v in p.items())      # noqa: E731
            ps = s.get("pairs")
            txt = ("too many values are named for them to try together" if ps is None else
                   "no combination of the values named for them closes it" if not ps else
                   f"of the values named for them only one combination closes it: {say_pair(ps[0])}" if len(ps) == 1 else
                   f"{len(ps)} combinations of the values named for them close it: " + "; ".join(say_pair(p) for p in ps[:3])
                   + (" …" if len(ps) > 3 else ""))
            out.append(f"sum {s['sum']}: two unknowns, it settles neither: {'; '.join(s['unknown'][:2])}"
                       + (f" and {len(s['unknown']) - 2} more" if len(s["unknown"]) > 2 else "") + f". {txt[0].upper() + txt[1:]}. A value "
                       "nobody named may close it too: settle one of them on the print (dig-a crossread, then your eye), the sum then "
                       "gives the other")
            continue
        gaps = s.get("gaps") or {}
        closes = s["closes"]
        rest = [v for v in shown if v in gaps and v not in closes]
        if closes:
            txt = "closes with " + ", ".join(v + (" (the table's)" if printed.same_number(v, now, fmt) else "") for v in closes[:3])
            if s.get("tol"):
                txt += f", within its rounding ({s['tol']:g})"
            if rest:
                txt += "; " + ", ".join(f"{v} leaves it off by {_off(gaps[v])}" for v in rest[:3])
        else:
            txt = "closes with none of the values named" + (": " + ", ".join(f"{v} leaves it off by {_off(gaps[v])}" for v in rest[:3]) if rest else "")
        out.append(f"sum {s['sum']}: {txt}")
    if len(ev["sums"]) > max_sums:
        out.append(f"({len(ev['sums']) - max_sums} more sums through the cell: dig-a readings {ref.rsplit('/', 2)[0]} --rows {ev['row']} --all)")
    table_ref = ref.rsplit("/", 2)[0]
    how = (f"dig-a decide {ref}" + (f" --issue {issue}" if issue else "") + " --use {v} {claims}; every such cell of the table at once: "
           f"dig-a readings {table_ref} --settle-strong --apply")
    def told(value, sums):          # only a claim dig-a's checker takes now is told (judge 0338)
        ok = C.checked(ev, value, sums)[0] if C is not None else [c for c in dict.fromkeys(x.get("claim") for x in sums) if c]
        return " ".join(f"--settled-by {c}" for c in ok)
    if ev.get("stands") and gl.get("against_sum") and not ev.get("settled"):
        o = gl["otherwise"]
        out.append(f"{now} closes its sum and no other value named does, and the book's own digits read {o['value']} here, sure: a sum "
                   "says which figure is true, not which is printed (a misprint stays as printed), and a reader can be wrong. It is not "
                   f"settled without a look: dig-a view {ref} --dpi 600, then record what the crop shows (dig-a confirm {ref} --no-doubt "
                   f"--seen \"…\" where it shows {now}; dig-a fix {ref} --to {o['value']} --seen \"…\" where it shows the other)")
    elif ev.get("stands"):
        claims = told(now, ev["stands"]["sums"])
        out.append(f"arithmetic settles it: {now} closes and no other value named does. No look is needed"
                   + (": " + how.format(v=now, claims=claims) if claims else
                      f": dig-a readings {table_ref} --settle-strong --apply closes its doubt with the relation"))
    elif ev.get("given"):
        g = ev["given"]
        claims = told(g["value"], g["sums"])
        vd = (g.get("print") or {}).get("verdict")
        seen = (" A look named that digit on a crop: a correction made by a look, which the sum backs." if vd == "seen" else
                f" At that digit {settles_words(g['print'])}: a correction that rests on both, no look is needed; who reads otherwise "
                "stays on the claim." if vd == "own" else
                f" At that digit {settles_words(g['print'])}: a stated uncertainty that waits on nobody; the cell keeps the ?, both "
                "digits and who reads which stay on the claim." if vd == "nobody" else
                f" At that digit {settles_words(g['print'])}: the sum picks among what was read; a look that names it on a crop "
                "(--crop \"DPI:[k]=d …\") makes it seen too." if vd == "split" else
                f" At that digit {settles_words(g['print'])}: the sum gives it, the cell keeps the ?, and what the readings read stays "
                "on the claim." if vd == "untold" else "")
        out.append(f"arithmetic gives what the print does not show: {g['value']} (the cell keeps {now}, the value to use is the sum's)."
                   + seen + (" " + how.format(v=g["value"], claims=claims) if claims else ""))
    elif ev.get("against"):
        from . import settles
        g = ev["against"]
        ps = g["print"]
        claims = " ".join(f"--settled-by {c}" for c in dict.fromkeys(x.get("claim") for x in g["sums"]) if c) or "--settled-by sum:…"
        crop = " ".join(f"[{k}]={d}" for k, d in zip(ps["at"], ps["gives"]))
        crop_untold = " ".join(f"[{k}]=?" for k in ps["at"])
        back = settles.put_back(now, ps)
        need = settles.untold_dpi(C.el.ref.slug, C.el.ref.page)
        rec = ps.get("on_record")
        cf = ps.get("confused") or {}
        if ps["verdict"] == "printed":          # R138 (2): the book's own digits back the digit on record: no look is asked
            out.append(f"arithmetic would give {g['value']} where the cell shows no digit, and at that digit {settles.print_words(ps)}. A "
                       f"sum says which figure is true, not which is printed: the cell keeps its ? with {back} to use, and no look is "
                       f"asked (dig-a decide {ref}" + (f" --issue {issue}" if issue else "") + f" --use {back} --settled-by read:); the "
                       f"sum's gap goes on its total with {g['value']} named as what would close it")
        elif rec is not None and (ps.get("own") or {}).get("state") == "unsure" and cf.get("measured"):      # R138 (3): nobody can tell, the record no evidence
            from . import glyphs
            out.append(f"arithmetic would give {g['value']} where the cell shows no digit, and at that digit {settles.print_words(ps)}. "
                       f"{glyphs.held_words(ps['own'])[0].upper() + glyphs.held_words(ps['own'])[1:]}, and {cf['words']}: the {rec} on "
                       f"record is what those readers read where the print has {ps['gives']}, too. Look at a crop at {need} dpi or more "
                       f"(dig-a view {ref} --dpi {need}). If you see a digit, say it (the {ps['gives']}: dig-a decide {ref}"
                       + (f" --issue {issue}" if issue else "") + f" --use {g['value']} {claims} --crop \"DPI:{crop} what the crop shows\"; "
                       f"the {rec}: dig-a fix {ref} --to {back} --seen \"what the crop shows\"). If it cannot be told there either, "
                       f"nobody can tell on this copy and the sum gives the value to use, a stated uncertainty that waits on nobody: "
                       f"the same decide with --crop \"DPI:{crop_untold} what is there\"")
        else:
          note = ""
          if rec is not None and ps.get("kind") == 1:      # R138 (1) without its two measures: a look comes first (judge df69)
            from . import glyphs
            gate = ps.get("gate") or {}
            note = (f" {glyphs.held_words(ps['own'])[0].upper() + glyphs.held_words(ps['own'])[1:]}, as the sum gives it; that spares "
                    "the look only where this book's readers are measured to mix up exactly these two digits and its sure line is "
                    "measured on the book (" + "; ".join(x for x in (
                        f"{cf.get('words')}: no measured confusion" if not gate.get("confused") else "",
                        "its sure line is the floor" if not gate.get("line") else "") if x) + ").")
          out.append(f"arithmetic would give {g['value']} where the cell shows no digit, and at that digit {settles.print_words(ps)}.{note} A sum "
                   f"gives a digit only where the print shows none: it says which figure is true, not which is printed. Look at a crop "
                   f"at {need} dpi or more (dig-a view {ref} --dpi {need}). If it shows the {ps['gives']}: dig-a decide {ref}"
                   + (f" --issue {issue}" if issue else "") + f" --use {g['value']} {claims} --crop \"DPI:{crop} what the crop shows\". If "
                   f"you see {'the ' + rec if rec is not None else 'another digit'} on it: dig-a fix {ref} --to "
                   f"{back if rec is not None and back else 'WHAT IS PRINTED'} --seen \"what the crop shows\". If the digit cannot be "
                   "told there: the cell keeps its ?; "
                   + (f"{rec} is on record, so it is the value to use (dig-a decide {ref}" + (f" --issue {issue}" if issue else "")
                      + f" --use {back} --settled-by read: --crop \"DPI:{crop_untold} what is there\"), and the sum's gap goes on its "
                      f"total with {g['value']} named as what would close it" if rec is not None else
                      f"no digit is on record, so the sum then gives it (the claim above with --crop \"DPI:{crop_untold} what is "
                      "there\"), and what was read stays on the claim"))
    elif ev.get("strong") and not printed.same_number(ev["strong"]["value"], now, fmt):
        out.append(f"arithmetic points away from the table: a sum closes with {ev['strong']['value']}, a value read, and with no other; "
                   f"not with {now}. dig-a readings {table_ref} --settle-strong says what a correction would rest on")
    elif ev.get("rivals"):
        out.append(f"arithmetic does not settle it alone: the sum closes with {ev['closes_with']}, and would close with "
                   f"{', '.join(ev['rivals'][:3])} too with other lines of it as a reading gave them")
    elif (away := next((w for s in ev["sums"] if not s.get("off") and not s.get("held") for w in s["closes"] if not printed.same_number(w, now, fmt)), None)):
        out.append(f"arithmetic points away from the table: a sum closes with {away}, not with {now or 'a blank'}. The print decides: "
                   f"dig-a crossread {ref} (the readers on a close crop), then your eye; the sum is the evidence to record with a fix "
                   "(--relation)")
    elif (ev.get("loose") or {}).get("near"):
        out.append(f"the sum is one of rounded figures (within {ev['loose']['tol']:g}): it cannot tell {now} from "
                   f"{', '.join(ev['loose']['near'][:3])} (it fixes only the digits above twice its rounding)")
    if places and C is not None and not ev.get("stands") and not ev.get("given"):
        out += C.twin_lines(ev)
        out += C.elsewhere_lines(ev)
    return out


# ---- R132: a sum that does not close keeps a record on its total, whatever happens to the doubts on its lines ---------------------

GAP_FOUND = {"rows": "block sum", "columns": "line sum"}
# how a gap recorded on a total is found (reasons.toml: both are the sum check, why sum-off). Not `check:sum`: a doubt found so is
# closed 'closes now' wherever the table's own sums (checks.table_sums) do not show it failing, by dig-a check and by the viewer
# after a correction, and those do not know a block that goes over parts or one too few of whose kind close in the table


def _about_sum(i: dict) -> bool:
    return bool({"sum-off", "misprint"} & set(i.get("why") or [])) or str(i.get("found_by") or "").startswith("check:sum")


def gap_recorded(C: Cells, s: dict) -> str | None:
    """How the gap of one sum (an entry of ev['sums']) is already on record, or None: a doubt about a sum open on its total, or
    settled there after a look with the total as it is (as printed, not an error, misprint kept); a note on the print at the total;
    a doubt about the sum (why sum-off or misprint) open on one of its lines. Records dig-a keeps: a list a book keeps for a script
    of its own is not read (judge 22f2). (A line or a total on which the print's own sum is
    recorded as off makes the sum `off` in the evidence already: sum_says.)"""
    try:
        for tk in s.get("totals") or []:
            e_t, s_t, r_t = C._where(tk[0])
            now = str((s_t["rows"].get(r_t) or {}).get(tk[1]))
            for i in s_t["issues"].values():
                if i.get("row") != r_t or i.get("col") != tk[1] or not _about_sum(i):
                    continue
                if i.get("open"):
                    return f"{i['id']} on the total, open"
                if i.get("outcome") in LOOK_OUTCOMES and str(i.get("value")) == now:
                    return f"{i['id']} on the total, settled {i['outcome']}"
            if any(n.get("about") == "print" and (n.get("row"), n.get("col")) == (r_t, tk[1]) for n in s_t.get("notes") or []):
                return "a note on the print at the total"
        for (rk, c), f in s.get("terms") or []:
            if f > 0:
                continue
            e, s_, r = C._where(rk)
            i = next((i for i in s_["issues"].values() if i.get("open") and i.get("row") == r and i.get("col") == c
                      and "sum-off" in (i.get("why") or [])), None)
            if i:
                return f"{i['id']} on its line {rk}/{c}, open (sum-off)"
    except Exception:          # noqa: BLE001  (a part that cannot be read: nothing is known to record it)
        return None
    return None


def _claim_gap(C: Cells, claim: dict, row: str, col: str, now: str) -> dict | None:
    """The gap of a sum a restoration of the cell was checked on (a stored `sum:` claim: its total and parts by full name), with the
    cell at `now`: an entry like sum_gaps', or None where it closes, a cell of it is not fully read, or it cannot be read. For a sum
    an agent named that dig-a's own relations do not find (tabgencom's items: every country line = Total): the claim closed to the
    unit with one reading of the held digit, which says its lines are the total's."""
    slug, me = C.el.ref.slug, f"{C.el.ref}/{row}/{col}"
    try:
        terms, vals = [], {}
        for full, f in [(claim["total"], 1.0)] + [(p_, -1.0) for p_ in claim.get("parts") or []]:
            part, r_, c_ = str(full).rsplit("/", 2)
            rk = r_ if part == str(C.el.ref) else f"{part[len(slug) + 1:]}/{r_}"
            e_, s_, rr = C._where(rk)
            text = now if str(full) == me else str((s_["rows"].get(rr) or {}).get(c_) or "")
            if "?" in text:
                return None
            v = _val(text, C.fmt)
            terms.append(((rk, c_), f))
            vals[(rk, c_)] = 0.0 if v is None else v
        if not any(k == (row, col) for k, _f in terms):
            return None
        g = sum(f * vals[k] for k, f in terms)
        if abs(g) < 1e-6:
            return None
        tk = terms[0][0]
        e_t, s_t, r_t = C._where(tk[0])
        me_f = next(f for k, f in terms if k == (row, col))
        x, cand = _val(now, C.fmt), None
        want = x - g / me_f
        if want >= 0 and float(want).is_integer() and float(x).is_integer():
            w = numfmt.regroup(str(int(want)), now, C.fmt)
            a, b = _digits(now), _digits(w)
            cand = w if len(a) == len(b) and sum(1 for p_, q_ in zip(a, b) if p_ != q_) == 1 else None
        who = list(dict.fromkeys(w_ for w_, v_ in readings_of(C.el, C.st, row, col, C) if cand and _digits(v_) == _digits(cand)))
        entry = {"totals": [tk], "terms": terms}
        rec = gap_recorded(C, entry)
        over = sorted({k[0].rsplit("/", 1)[0] for k, _f in terms if "/" in k[0]})
        return {"sum": f"the sum the cell was restored by ({len(terms) - 1} cells = {tk[0]}/{tk[1]})", "relation": None, "gap": g,
                "printed": vals[tk], "lines": vals[tk] - g, "total": (e_t, r_t, tk[1]), "terms": terms, "over": None,
                "axis": "columns" if len({k[0] for k, _f in terms}) == 1 else "rows", "unknown": [], "closes_with": cand,
                "closes_read": who, "recorded": rec,
                "relied": None if rec else ("the sum the cell was restored by closes to the unit with one reading of its digit" if cand and not over else None)}
    except Exception:          # noqa: BLE001  (a cell renamed or gone: nothing is said of that sum)
        return None


def sum_gaps(C: Cells, row: str, col: str, value: str | None = None, claims: list | None = None) -> list[dict]:
    """The sums dig-a believes through a cell, on its part or over parts (a block the print marks under a recorded total counts,
    also where too few of its kind close in the table), that do NOT close with what the table holds: [{sum, relation, gap (the
    total less its lines), printed, lines, total: (element, row, col), terms, over, unknown, closes_with, recorded}]. `closes_with`:
    the one figure of THIS cell that would close it, when it is a figure one digit from what the cell holds (a look-alike: 931 and
    971), else None. `recorded`: gap_recorded. Not a sum with a line not fully read (nothing can be said of it), nor one the print's
    own sum is already recorded as off for (it is on record: said with `recorded` and no gap)."""
    ev = C.cell(row, col)
    out = []
    now = (value if value is not None else ev["now"]) if ev is not None else ""
    if ev is None or "?" in now or not now.strip():
        return out
    from . import typed as T
    x = _val(now, C.fmt)
    for s in ev["sums"]:
        if s.get("held"):
            continue
        if s.get("off"):
            out.append({"sum": s["sum"], "recorded": f"the print's own sum is on record as off ({s['off']})", "gap": None})
            continue
        gaps = s.get("gaps") or {}
        g = gaps.get(now, next((v for k, v in gaps.items() if printed.same_number(k, now, C.fmt)), None))
        if g is None or abs(g) <= float(s.get("tol") or 0.0) + 1e-6 or not s.get("totals"):
            continue
        tk = s["totals"][0]
        try:
            e_t, s_t, r_t = C._where(tk[0])
        except Exception:          # noqa: BLE001
            continue
        me = next((f for k, f in s["terms"] if k == (row, col)), None)
        cand = None
        if me and x is not None:
            want = x - g / me
            if want >= 0 and float(want).is_integer() and float(x).is_integer():
                w = numfmt.regroup(str(int(want)), now, C.fmt)
                a, b = _digits(now), _digits(w)
                if len(a) == len(b) and sum(1 for p_, q_ in zip(a, b) if p_ != q_) == 1:
                    cand = w
        who = []
        if cand:
            try:
                who = list(dict.fromkeys(w_ for w_, v_ in readings_of(C.el, C.st, row, col, C) if _digits(v_) == _digits(cand)))
            except Exception:          # noqa: BLE001
                who = []
        stated = _val(str((s_t["rows"].get(r_t) or {}).get(tk[1]) or ""), C.fmt)
        rec = gap_recorded(C, s)
        out.append({"sum": s["sum"], "relation": s.get("relation"), "gap": g, "printed": stated,
                    "lines": None if stated is None else stated - g, "total": (e_t, r_t, tk[1]), "terms": s["terms"],
                    "over": s.get("over"), "axis": s.get("axis"), "unknown": s.get("unknown_cells") or [], "closes_with": cand,
                    "closes_read": who, "recorded": rec, "relied": None if rec else relied_on(s, e_t, s_t, r_t, tk[1], C.fmt, g, C)})
    # the sums the cell's own restoration was checked on: where dig-a's relations have one on that total that it does not rely on,
    # the restoration's having closed to the unit with one reading of the digit is what it is relied on for; where they have none
    # (an agent named the sum), the claim itself gives the gap
    have = {(str(g_["total"][0].ref), g_["total"][1], g_["total"][2]) for g_ in out if g_.get("total")}
    for cl in claims or []:
        if not (isinstance(cl, dict) and cl.get("kind") == "sum" and cl.get("total")):
            continue
        if tuple(str(cl["total"]).rsplit("/", 2)) in have:
            for g_ in out:
                if g_.get("total") and (str(g_["total"][0].ref), g_["total"][1], g_["total"][2]) == tuple(str(cl["total"]).rsplit("/", 2)) \
                        and not g_.get("recorded") and not g_.get("relied") and g_.get("closes_with"):
                    g_["relied"] = "the sum the cell was restored by closes to the unit with one reading of its digit"
            continue
        g_ = _claim_gap(C, cl, row, col, now)
        if g_:
            out.append(g_)
            have.add((str(g_["total"][0].ref), g_["total"][1], g_["total"][2]))
    return out


GAP_SHARE = 0.01        # where only the block sums hereabouts say a block is an exact sum: a gap this share of its total at most is
                        # one a misread digit or a misprint leaves; lines that are not the total's leave more. Measured on one book
                        # (tabgencom's 70 open gaps over parts: 0.002% to 0.6%; Indisch t128, not a sum: 4% and up)


def relied_on(s: dict, e_t, s_t: dict, r_t: str, c_t: str, fmt, gap: float | None = None, C: "Cells | None" = None) -> str | None:
    """Is a sum (an entry of ev['sums'], its total at r_t/c_t of e_t) sure enough that a doubt may be raised on the total from its
    not closing? Why, or None.

    The evidence believes more sums than anyone should be asked about: it shows them at a doubt, and a value that stands may close
    one (R132). Measured over the library (20261126): of the blocks over parts it believes, 75 close and 70 do not in tabgencom;
    none closes and 538 do not in Mulhall's dictionary (their lines are not the total's); and a sum mined down the rows is tried in
    every column of its group, yields and percentages among them. So a doubt is raised only from:
      - a sum of the part that the table's own check raises its doubt from (checks.table_sums: a kind enough of which close in the
        table, not a yield, not within the book's tolerance): what `dig-a check` would raise itself;
      - a block under a recorded total that the table's own check does not know or does not rely on (it goes over parts; too few of
        its kind close in this table), where the lines are surely the total's: the same lines add to the same total line in
        another column to the unit; or the column's head states a multiple unit, the block sums of the parts hereabouts add to
        the unit (across.exact_kind: the book's own figures say such blocks are exact sums) and the gap is GAP_SHARE of the total
        at most."""
    from . import across, checks, typed as T
    try:
        over = bool(s.get("over"))
        if not over:
            own = {(b["row"], b["col"]) for r in checks.table_sums(s_t, fmt, lib.source(e_t.ref.slug).get("sum_tolerance")) for b in r["bad"]}
            if (r_t, c_t) in own:
                return "the table's own check relies on it"
        recorded_total = ((s_t.get("roles") or {}).get(r_t) or {}).get("role") in ("total", "subtotal")
        stated = _val(str((s_t["rows"].get(r_t) or {}).get(c_t) or ""), fmt)
        if not (over or s.get("of") == "block") or not recorded_total or not stated or gap is None:
            return None
        if abs(gap) <= GAP_SHARE * abs(stated) and across.rounded_column(s_t, c_t) and across.exact_kind(e_t, s_t, fmt):
            return "the block sums of the parts hereabouts add to the unit"
        C = C if C is not None and str(C.el.ref) == str(e_t.ref) else evidence(e_t, s_t)
        rows_ = [k[0] for k, f in s["terms"] if f < 0]
        for c2 in [c["id"] for c in s_t["columns"][1:] if c["id"] != c_t]:
            ev2 = C.cell(r_t, c2)
            if ev2 is None or "?" in ev2["now"] or not _val(ev2["now"], fmt):
                continue
            for s2 in ev2["sums"]:
                r2 = [k[0] for k, f in (s2.get("terms") or []) if f < 0]
                if (r_t, c2) in (s2.get("totals") or []) and (bool(s2.get("over")) == over) and len(r2) > 1 and rows_ \
                        and (r2[0], r2[-1]) == (rows_[0], rows_[-1]) \
                        and any(printed.same_number(k, ev2["now"], fmt) and abs(g_) < 1e-6 for k, g_ in (s2.get("gaps") or {}).items()):
                    return f"the same lines add to the total in {c2}"
    except Exception:          # noqa: BLE001  (it cannot be judged: not relied on)
        return None
    return None


def record_gap(C: Cells, g: dict, by: str, kept: tuple | None = None) -> dict | None:
    """The doubt on the total of a sum that does not close (an entry of sum_gaps), worded as dig-a's check words a sum doubt, one per
    sum (Element.issue raises none where the same is open, or was looked at and left as printed with the same gap). `kept`: (row,
    col, how) of the line whose doubt was just closed with its figure kept: named, with the figure a digit away that would close the
    sum where there is one. None when it is there already."""
    from . import explain
    e_t, r_t, c_t = g["total"]
    lines, cells_, cols = [], [], set()
    for (rk, c), f in g["terms"]:
        if f > 0:
            continue
        e, s_, r = C._where(rk)
        if _nothing(str((s_["rows"].get(r) or {}).get(c) or ""), C.fmt):
            continue                    # a line that prints nothing adds nothing: a claim on this sum leaves it out too
        cells_.append(f"{e.ref}/{r}/{c}")
        cols.add(c)
        lines.append((r if str(e.ref) == str(e_t.ref) else f"p{e.ref.page}/{e.ref.element}/{r}", c))
    if not lines:
        return None
    same_row = len({m for m, _c in lines}) == 1 and lines[0][0] == r_t
    axis = "columns" if same_row else "rows"
    members = [c for _m, c in lines] if same_row else [m for m, _c in lines]
    span = ("+".join(members) if same_row else f"{len(members)} lines, {members[0]}..{members[-1]}"
            + (f" over {' and '.join(g['over'])}" if g.get("over") and len(g["over"]) > 1 else ""))
    text = (f"states {explain.fmt(g['printed'])}, but the sum of {span} is {explain.fmt(g['lines'])} ({off_words(g['gap'])}); the "
            "slip may be here or in any line of the sum")
    detail = {"members": members, "axis": axis, "printed": g["printed"], "sum": g["lines"], "cells": cells_,
              **({"member_col": next(iter(cols))} if axis == "rows" and len(cols) == 1 and next(iter(cols)) != c_t else {}),
              **({"over": g["over"]} if g.get("over") else {})}
    if kept:
        row, col, how = kept[:3]
        now = str(kept[3] if len(kept) > 3 else (C.st["rows"].get(row) or {}).get(col) or "")
        text += (f". Recorded when {row}/{col} was {how} with {now}"
                 + (f": {g['closes_with']} there would close the sum"
                    + (f" (read so by {', '.join(g['closes_read'][:3])})" if g.get("closes_read") else ", which no reading of the cell gives")
                    if g.get("closes_with") else ""))
        detail["kept"] = {"cell": f"{C.el.ref}/{row}/{col}", "value": now, **({"closes_with": g["closes_with"]} if g.get("closes_with") else {}),
                          **({"closes_read": g["closes_read"]} if g.get("closes_read") else {})}
    if g.get("unknown"):
        text += f". Still in question in it: {', '.join(g['unknown'][:3])}"
    # a sum the table's own check shows failing at this total is its doubt (check:sum: raised once whoever comes first, closed by the
    # check when it closes); one it does not know (over parts, a kind too few of which close in the table) is found as GAP_FOUND
    try:
        from . import checks
        s_t = e_t.state()
        own = {(b["row"], b["col"]) for r in checks.table_sums(s_t, C.fmt, lib.source(e_t.ref.slug).get("sum_tolerance")) for b in r["bad"]}
    except Exception:          # noqa: BLE001
        own = set()
    return e_t.issue(r_t, c_t, text, by, found_by="check:sum" if (r_t, c_t) in own and not g.get("over") else GAP_FOUND[axis], detail=detail)


def off_words(gap: float) -> str:
    """A gap (the total less its lines) in words."""
    from . import explain
    return f"the lines add to {explain.fmt(abs(gap))} {'less' if gap > 0 else 'more'} than the total"


def keep_gaps(el, row: str, col: str, by: str, how: str = "settled as printed", write: bool = True, value: str | None = None,
              claims: list | None = None) -> list[str]:
    """R132: a doubt on a cell was closed with the cell's figure kept (settled as printed, not an error, a misprint kept, decided
    kept). Each believed sum through the cell that still does not close is said, in the same breath, and its total keeps or gets
    the doubt that names the gap: one per sum, none where the gap is on record already. The lines to say. `value`: a cell that
    keeps its ? and takes this value to use (`read:`); `claims`: the sum claims its doubts carried before (sum_gaps)."""
    _CELLS.clear()
    st = el.state()
    if st.get("kind") != "table" or not row or not col:
        return []
    try:
        C = evidence(el, st)
        gs = sum_gaps(C, row, col, value, claims)
    except Exception:          # noqa: BLE001  (no sum can be worked out: nothing to say)
        return []
    kept = value if value is not None else st["rows"][row][col]
    from . import explain
    out = []
    for g in gs:
        if g["gap"] is None:
            out.append(f"sum {g['sum']}: {g['recorded']}")
            continue
        e_t, r_t, c_t = g["total"]
        head = (f"sum {g['sum']} still does not close with {kept} {'to use' if value is not None else 'kept'}: the total {e_t.ref}/{r_t}/{c_t} prints "
                f"{explain.fmt(g['printed'])}, its lines add to {explain.fmt(g['lines'])} ({off_words(g['gap'])})"
                + (f"; {g['closes_with']} here, one digit away, would close it"
                   + (f" ({', '.join(g['closes_read'][:3])} read it)" if g.get("closes_read") else "") if g.get("closes_with") else ""))
        if g["recorded"]:
            out.append(f"{head}. The gap is on record: {g['recorded']}")
            continue
        if not g.get("relied"):
            out.append(f"{head}. No doubt is raised on the total from it: the table's own check does not rely on this sum, and "
                       "nothing shows these lines are the total's (no other column adds to its total on them to the unit; the block "
                       f"sums hereabouts are not known to add to the unit, or the gap is over {GAP_SHARE:.0%} of the total); if they "
                       f"are, record the gap yourself (dig-a flag {e_t.ref}/{r_t}/{c_t} --why sum-off --reason \"…\")")
            continue
        iss = record_gap(C, g, by, (row, col, how, kept)) if write else None
        if iss:
            out.append(f"{head}. So that the gap is not lost with this doubt, {iss['id']} is raised on the total (one per sum): look "
                       f"for the line (dig-a readings {e_t.ref} --rows {r_t} --all), or decide it kept (dig-a decide {e_t.ref}/{r_t}/{c_t} "
                       f"--issue {iss['id']} --decision \"…\" --why sum-off --evidence …)")
        else:
            out.append(f"{head}. " + ("A doubt on the total would record it (dry run)" if not write else
                                      "The total already carries this doubt, or it was looked at and left as printed"))
    _CELLS.clear()
    return out


def closing_totals(el, st: dict | None = None) -> set:
    """The totals of this table (row, col) carrying a gap recorded as GAP_FOUND whose sums now close to the unit with what the table
    holds, every line of them fully read: where the gap is gone."""
    st = st or el.state()
    from . import typed as T
    out = set()
    if not any(i.get("open") and i.get("found_by") in GAP_FOUND.values() for i in st["issues"].values()):
        return out
    C = Cells(el, st)
    C.off = {}                  # the record itself (once decided) marks its sum as off: the arithmetic is asked without it
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if not (i.get("open") and r and c and i.get("found_by") in GAP_FOUND.values()):
            continue
        ev = C.cell(r, c)
        if ev is None or "?" in ev["now"]:
            continue
        mine = [s for s in ev["sums"] if (r, c) in (s.get("totals") or []) and not s.get("held") and not s.get("off")]
        ok = [s for s in mine if any(printed.same_number(w, ev["now"], C.fmt) for w in s["closes"]) and not s.get("tol")]
        if mine and len(ok) == len(mine):
            out.add((r, c))
    return out


def open_gaps(el, st: dict | None = None, C: Cells | None = None) -> list[dict]:
    """The totals of this table whose believed sum does not close with what the table holds: sum_gaps of each total cell, the
    entries in which that cell is the total. For dig-a check (it raises the doubt for a block over parts under a recorded total) and
    the catch-up list (gap_items)."""
    st = st or el.state()
    C = C or evidence(el, st)
    out, seen = [], set()
    for rel in C.rels:
        if rel.get("axis") != "rows" or rel.get("of") == "mean" or rel.get("kind"):
            continue
        tot = rel.get("total")
        cols = [rel["at"]] if rel.get("at") else [c["id"] for c in st["columns"][1:]]
        if not isinstance(tot, str) or tot not in st["rows"]:
            continue
        for c in cols:
            if (tot, c) in seen:
                continue
            seen.add((tot, c))
            try:
                gs = sum_gaps(C, tot, c)
            except Exception:          # noqa: BLE001
                continue
            for g in gs:
                if g["gap"] is not None and g["total"][1:] == (tot, c) and str(g["total"][0].ref) == str(el.ref):
                    out.append({**g, "row": tot, "col": c,
                                "recorded_total": ((st.get("roles") or {}).get(tot) or {}).get("role") in ("total", "subtotal")})
    return out


def gap_items(slug: str, pages=None) -> list[dict]:
    """R64 catch-up for the gaps of blocks that go over parts, as the refresh list's add() arguments, per table of these pages: the
    totals (a recorded total, its block begun on a part before, a sum dig-a relies on: relied_on) whose lines do not add to them and
    on which nothing records it. dig-a check raises the doubt on each from now on; before, it only said so."""
    from .element import all_elements
    from . import explain
    out = []
    for el in all_elements(slug, pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
            if st.get("kind") != "table" or st.get("retired"):
                continue
            gs = [g for g in open_gaps(el, st) if g.get("over") and len(g["over"]) > 1 and g["recorded_total"] and not g["recorded"]
                  and g.get("relied")]
        except Exception:          # noqa: BLE001
            continue
        if not gs:
            continue
        said = [f"{g['row']}/{g['col']} prints {explain.fmt(g['printed'])}, its {sum(1 for _k, f in g['terms'] if f < 0)} lines over "
                f"{' and '.join(g['over'])} add to {explain.fmt(g['lines'])} ({off_words(g['gap'])})" for g in gs]
        out.append(dict(kind="gap", where=str(el.ref),
                        what=f"{len(gs)} totals of blocks that go over parts do not close, and no doubt records it: " + "; ".join(said[:4])
                             + (" …" if len(said) > 4 else ""),
                        fix=f"dig-a check {el.ref} raises the doubt on each total; then look for the line (dig-a readings {el.ref} --rows "
                            "ROW --all shows each line's evidence over the parts), or decide the gap kept (dig-a decide …/ROW/COL --issue "
                            "iNNN --decision \"…\" --why sum-off --evidence …): a gap nobody explains stays recorded on the total",
                        cells=[f"{g['row']}/{g['col']}" for g in gs], every=said, show_every=True))
    return out


def beside_same(st: dict, r: str, c: str, val: str, fmt=None, reach: int = 2) -> str | None:
    """The line within `reach` lines of r whose cell in column c holds `val`, where r's own cell is blank (no digit, no dash), or a
    figure held for several lines covers it: then a value read for r is that figure, put on r by a reading, not r's own."""
    if str((st["rows"].get(r) or {}).get(c) or "").strip() not in ("", "_"):
        return None
    if st.get("holds") and st.get("columns"):
        from .structure import held_for
        h = held_for(st).get((r, c))
        if h and h["row"] != r:
            return h["row"]
    order = list(st["rows"])
    i = order.index(r)
    for k in range(1, reach + 1):
        for j in (i - k, i + k):
            if 0 <= j < len(order) and printed.same_number(str(st["rows"][order[j]].get(c) or ""), val, fmt):
                return order[j]
    return None


def _alone_line(sg: dict, st: dict, r: str, c: str) -> bool:
    """Every sum that settles the value has the cell as its only line printing anything (the other lines blank): such a sum says the
    line equals its total, whatever is printed there."""
    sums = [s for s in sg.get("sums") or [] if s.get("terms")]
    if not sums:
        return False
    for s in sums:
        lines = [k for k, f in s["terms"] if f < 0 and k != (r, c)]
        if not lines or any("/" in str(k[0]) or str((st["rows"].get(k[0]) or {}).get(k[1]) or "").strip() for k in lines):
            return False
    return True


def _with_others(el, st: dict, v: dict, others: dict) -> tuple:
    """The evidence again with what readers of other families read at each cell (reconcile.sources) as values named for it: (Cells,
    the cells to settle: those the view lists, and those another family reads otherwise). The other cells of a sum keep only what
    the kept readings and their doubts name (the joint test): every value another family reads there would count its misreads too."""
    fmt = v["fmt"]
    C = v["evidence"]
    keys = {(ev["row"], ev["col"]) for ev in v["cells"]}
    for (r, c), xs in others.items():
        now = str((st["rows"].get(r) or {}).get(c) or "")
        if any(not printed.same_number(w, now, fmt) for _f, _who, w in xs):
            keys.add((r, c))
    order = {r: k for k, r in enumerate(C.al["spine"]["rows"])}
    cells = []
    for r, c in sorted(keys, key=lambda k: (order.get(k[0], 1 << 30), C.ci.get(k[1], 1 << 30))):
        ev = C.cell(r, c, extra=[w for _f, _who, w in others.get((r, c), [])])
        if ev is not None:
            cells.append(ev)
    return C, cells


def settle_plan(el, st: dict | None = None) -> list[dict]:
    """Every cell arithmetic settles, and what settling it means: {row, col, now, value, relation, sum, act, why, doubts}. act:

      fix      (R131) the table holds another value than the one value read a sum closes with: corrected to it, its doubts closed
               by the correction;
      close    the table holds the value a sum closes with and no other value named for the cell closes one, whoever gave the
               table's value (a reader, an agent's typing: R132): its open doubts that ask which figure is printed are closed, the
               relation recorded;
      restore  (R132) the cell does not show every digit ('181.73?') and a sum gives the one reading of them that closes: decided with
               that value to use and the sum as its checked claim (R82: restored from evidence), the cell keeping what is printed;
      none     nothing to do (the value stands with nothing open; the held digit is restored already);
      skip     not done, `why` says what to do instead.

    A value that would be CHANGED keeps every guard of R131 (no correction against the readers on a crop, a look, a decision to keep
    a misprint, from a slid or lone reading, of a figure whose end may be cut or under a stated limit); a value that stands and
    closes needs none of them: nothing is changed. Writes nothing. (Corrections from every family's readings: reconcile.proposals.)"""
    from . import limits, settles, typed as T
    st = st or el.state()
    v = view(el, st)
    fmt = v["fmt"]
    C = v["evidence"]
    cells = v["cells"]
    lk = C.lk
    try:
        lim = limits.cells_of(el, st)
    except Exception:          # noqa: BLE001  (no limits recorded: none)
        lim = {}
    al = v["align"]
    ri, ci = C.ri, C.ci
    out = []
    for ev in cells:
        sg, sd, gv = ev.get("strong"), ev.get("stands"), ev.get("given")
        if not (sg or sd or gv or ev.get("against")):
            continue
        r, c, now = ev["row"], ev["col"], ev["now"]
        mine = [i for i in el.open_issues(r, c) if i.get("col") == c]
        if ev.get("against") and not gv:
            # R132, a sum does not overrule the print (tabgencom p311/left r046: '9?1', every reading 931, the sum 971, the print
            # a 3; p62/imp r060: '1.73?', the sum and the vision model 1.731, the print a 4): no bulk restoration
            ag = ev["against"]
            try:
                have = settles.restored(el, st, r, c)
            except Exception:          # noqa: BLE001
                have = None
            out.append({"row": r, "col": c, "now": now, "value": ag["value"], "relation": ag["relation"], "sum": ag["sum"],
                        "claims": list(dict.fromkeys(s.get("claim") for s in ag["sums"])), "doubts": [i["id"] for i in mine],
                        "read": "the one reading of the digits the cell does not show that closes", "act": "skip",
                        "print": ag["print"]["verdict"],
                        "why": f"the sum would give {ag['value']}, and at that digit {settles.print_words(ag['print'])}: a sum gives a digit "
                               "only where the print shows none. Look at a crop: the sum's digit named on it (dig-a decide … --settled-by "
                               "sum:… --crop \"DPI:[k]=d …\") makes it a correction; another digit seen there goes into the cell; "
                               "a place that cannot be told keeps its ? (with the digit on record to use, read:, where two families "
                               "of readers or the table's figure and a reader agree; else the sum gives it with the look, [k]=?)" + ("" if have is None else f" (the cell is restored with {have} now: that "
                                                           "restoration no longer holds)")})
            continue
        if gv:                          # a held cell: the value the sum gives, restored from evidence
            val = gv["value"]
            claims = list(dict.fromkeys(s.get("claim") for s in gv["sums"]))
            x = {"row": r, "col": c, "now": now, "value": val, "relation": gv["relation"], "sum": gv["sum"], "claims": claims,
                 "doubts": [i["id"] for i in mine], "read": "the one reading of the digits the print does not show that closes"}
            from .element import is_person, is_untold_person
            try:
                have = settles.restored(el, st, r, c)
            except Exception:          # noqa: BLE001
                have = None
            if any(is_untold_person(i.get("settles")) for i in mine):
                x.update(act="skip", why="a person looked at the print here and could not tell it (R155): the sum's value goes in by hand "
                                         "with its claim (dig-a decide … --settled-by sum:…), never in bulk over a person's answer")
            elif any(is_person(i.get("settles")) for i in mine):
                x.update(act="skip", why="a person read the print here (R122): nothing overrides that in silence")
            elif have is not None and printed.same_number(str(have), val, fmt):
                x.update(act="none", why="restored already with this value")
            elif None in claims:
                x.update(act="skip", why="the sum is of quantities over two columns: name it by hand (dig-a decide --settled-by sum:…)")
            elif not re.search(r"\d", now) and not _val(val, fmt):
                # anuario-es-1923 p26: '?' typed for a broken '»' (the book's mark for nothing); the sum leaves 0 for it
                x.update(act="skip", why="the cell shows no digit and the sum leaves nothing for it: the print most likely has a dash or "
                         "the book's mark for nothing there; type what is printed (dig-a fix … --seen), a figure is not restored")
            elif any(not about_figure(i, held=True) for i in mine):
                x.update(act="skip", why=f"{', '.join(i['id'] for i in mine if not about_figure(i, held=True))} asks something else than "
                         f"which figure is printed: decide it yourself (the sum gives {val})")
            else:
                try:                    # the claim as `decide --settled-by` checks it (R82: no other cell of it unread or doubted)
                    for cl in claims:
                        settles.check(el, st, r, c, val, cl)
                    x.update(act="restore", why=gv["why"])
                except lib.DigaError as e:
                    x.update(act="skip", why=f"the sum gives {val}, and the claim is refused: {str(e)[:200]}")
            out.append(x)
            continue
        if sd:                          # the table's value stands: whoever gave it
            doubts = [i["id"] for i in mine if about_figure(i) and not i.get("settles")]
            x = {"row": r, "col": c, "now": now, "value": now, "relation": sd["relation"], "sum": sd["sum"], "doubts": doubts,
                 "read": "the table's value"}
            other = next((i for i in mine if i.get("settles") and i.get("use") is not None and not printed.same_number(str(i["use"]), now, fmt)), None)
            ok, refused = C.checked(ev, now, sd["sums"])
            x["claims"] = ok
            if (ev.get("glyphs") or {}).get("against_sum") and not ev.get("settled"):
                # R135: the sum closes with the table's figure, and a reader of another family reads another digit there, sure (a
                # misprint the sum corrects, or the reader's own misread): a look decides, never the bulk settle
                o = ev["glyphs"]["otherwise"]
                x.update(act="skip" if doubts else "none", glyphs=o["value"],
                         why=f"the sum closes with {now}, and the book's own digits read {o['value']} here, sure: a sum says which "
                             "figure is true, not which is printed. Look at the print (dig-a view the cell), then record what it shows")
            elif other:                 # a claim dig-a checked gives the cell another value to use: the sum and the claim disagree
                x.update(act="skip", why=f"{other['id']} carries a checked claim for {other['use']} where the sum closes with {now}: two "
                         "pieces of evidence disagree; look at both")
            elif doubts and not ok and any(s.get("claim") for s in sd["sums"]):
                # judge 0338: a close rests on a claim dig-a's own checker takes, as a restore does (R82)
                x.update(act="skip", why=f"the sum closes with {now}, and dig-a's claim check refuses it: {refused}")
            else:
                x.update(act="close" if doubts else "none", why=sd["why"])
            out.append(x)
            continue
        val = sg["value"]
        same = printed.same_number(val, now, fmt)
        doubts = [i["id"] for i in mine if about_figure(i)]
        i, a = ri[r], ci[c]
        every = {k: w for k, w in said(al, i, a).items() if (w or "").strip()}         # the table's own reading counted too
        giving = [k for k, w in every.items() if printed.same_number(w, val, fmt)]
        own = (al["readings"].get(st.get("base")) or {}).get("values", {}).get((i, a))
        giving_fams = sorted({family_of(al["readings"][k].get("reader")) for k in giving} - {None})
        x = {"row": r, "col": c, "now": now, "value": val, "relation": sg["relation"], "sum": sg["sum"], "doubts": doubts,
             "read": f"{len(giving)} of {len(every)} readings, the table's own {own if (own or '').strip() else '(none)'}",
             "families": giving_fams or ([VISION] if giving else []), "by_family": {}}
        look = lk.get((r, c))
        crop = _crop_reads(el, st, r, c)
        plain = plain_readers(al, i)
        if same:                        # (a value read that closes and is the table's: `stands` has it; kept for a sum `stands` leaves)
            x.update(act="close" if doubts else "none", why=sg["why"])
        elif sg.get("tol"):
            x.update(act="skip", why=f"a sum of rounded figures (within {sg['tol']:g}) fits {val} and not {now}: it says where to look, "
                     "it does not correct a figure (dig-a crossread the cell, or look)")
        elif (r, c) in lim:
            x.update(act="skip", why=f"under a stated limit of the scan ({lim[(r, c)].get('id')}): the cell keeps what the scan shows")
        elif _alone_line(sg, st, r, c):
            x.update(act="skip", why=f"the other lines of the sum print nothing in {c}: the total equals this line alone, and a reading that "
                     f"put the total's figure on this line gives {val} too (a mean or figure set beside several lines?): look")
        elif ev.get("cut"):
            x.update(act="skip", why="the readings differ by digits at the figure's end: the print may be cut there (dig-a view the cell; a limit or a held form if so)")
        elif look and (look.get("value") == now or printed.same_number(str(look.get("value") or ""), now, fmt)):
            x.update(act="skip", why=f"{look['by']} looked at the print and read {now} ({look['how']}): the sum closes with {val}; look again (fix, or confirm the misprint)")
        elif any(n.get("about") == "print" and (n.get("row"), n.get("col")) == (r, c) for n in st.get("notes") or []):
            x.update(act="skip", why="a note on the print says the print disagrees with itself here (R83): what is printed stays")
        elif (kept := next((i for i in mine if i.get("decision") and (
                printed.same_number(str(i.get("use") or ""), now, fmt) or "misprint" in (i.get("why") or []))), None)):
            # someone decided the print keeps this figure (a misprint the sum does not close with): arithmetic gives the true sum, not
            # what is printed; that is a look at the print, not a bulk change (TDC p20 r042/1871: 186 printed where 181 + 7 = 188)
            x.update(act="skip", why=f"{kept.get('decided_by')} decided on {kept['id']} to keep {now} ('{str(kept.get('decision'))[:60]}'): "
                     f"the sum closes with {val}; look at the print (fix, or confirm the misprint)")
        elif crop and all(printed.same_number(w, now, fmt) for w in crop):
            # the readers on a close crop of the cell read the table's figure (tabgencom p111 r015: 695 by the vision model, paddle and
            # rapid on the crop; only the whole-table reading gave 693): the sum is off elsewhere, or the print is
            x.update(act="skip", why=f"the readers on a close crop read {now} ({len(crop)} of them): the sum is off elsewhere or in the print; look")
        elif (nb := beside_same(st, r, c, val, fmt)):
            x.update(act="skip", why=f"the cell is blank and {nb}/{c} holds {val}: a figure printed beside this line (a mean set between "
                     "two lines, a figure printed once for several), not a misread of this one; dig-a readings shows the lines (move it "
                     "here only if the print sets it on this line)")
        else:
            # the kept readings' rule: a kept reading gives the value (not only slid ones, not one alone against the table's own reading)
            old = (f"no reading gives {val} (a value named on a doubt or read on a crop: dig-a reconcile weighs every reader)"
                   + ": arithmetic points there, the print decides (dig-a crossread the cell, or look)" if not giving else
                   f"only readings that read this line slid or merged with a line beside it give {val}: it may be another cell's figure "
                   "(dig-a readings shows the line)" if not any(k in plain for k in giving) else
                   f"one reading alone gives {val}, against the table's own reading {own}: arithmetic points there, the print decides "
                   "(dig-a crossread the cell, or look)" if len(giving) == 1 and (own or "").strip() and not printed.same_number(own, val, fmt)
                   else None)
            if old:
                x.update(act="skip", why=old)
            else:
                x.update(act="fix", why=sg["why"], basis="reconciled")
        out.append(x)
    return out


def settle_items(slug: str, pages=None) -> list[dict]:
    """R132 catch-up (R64), as the refresh list's add() arguments, per table of these pages: the cells the bulk settle would close
    (the table's value stands by a sum no other value named closes) or restore (a held digit a sum gives): what an accepted unit
    left for a person that arithmetic settles. Nothing is refused at hand-in for it; the unit's refresh runs the one command."""
    from .element import all_elements
    from .items import working
    out = []
    for el in all_elements(slug, pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
            if st.get("kind") != "table" or not st.get("base") or st.get("retired") or not st.get("rows") or working(el, st):
                continue
            if not any(i.get("open") and i.get("row") and i.get("col") for i in st["issues"].values()) and \
                    not any("?" in str(v or "") for cells in st["rows"].values() for v in cells.values()):
                continue                # nothing doubted, nothing held: nothing to settle
            todo = [x for x in settle_plan(el, st) if x["act"] in ("close", "restore")]
        except Exception:      # noqa: BLE001  (a table whose readings cannot be aligned: not listed)
            continue
        if not todo:
            continue
        said = [f"{x['row']}/{x['col']} {x['now']}" + (f" (to use {x['value']})" if x["act"] == "restore" else " stands")
                + (f", closes {', '.join(x['doubts'])}" if x["act"] == "close" else "") for x in todo]
        out.append(dict(kind="settle", where=str(el.ref),
                        what=f"{len(todo)} cells arithmetic settles (a sum closes with one value and no other named for the cell): " + "; ".join(said[:4])
                             + (" …" if len(said) > 4 else ""),
                        fix=f"dig-a readings {el.ref} --settle-strong (what it would do, with each relation), then --apply --by NAME; "
                            f"then dig-a check {el.ref}", cells=[f"{x['row']}/{x['col']}" for x in todo], every=said, show_every=True))
    return out


def as_json(v: dict) -> dict:
    al = v["align"]
    rids, cols = al["spine"]["rows"], al["spine"]["cols"]
    rd = {}
    for rid in al["order"]:
        g = al["readings"][rid]
        rd[rid] = {"reader": g.get("reader"), "model": g.get("model"), "role": g["role"], "lines": g["n_lines"], "columns": g["n_cols"],
                   "lines_paired": {rids[i]: j for i, j in g["pairs"].items()},
                   "columns_paired": {cols[a]: g["tcols"][b]["id"] for a, b in g["cols"].items()},
                   "slid_lines": {rids[i]: k for i, k in g["shift"].items()}, "slid_columns": g["slid_cols"],
                   "lacks": [rids[i] for i in g["missing"]], "merged": {rids[i]: j for i, j in g["merged"].items()},
                   "own_lines": g["own"], "split": {j: rids[i] for j, i in g["split"].items()}}
    st_ = v["structure"]
    return {"ref": v["ref"], "version": v["version"], "spine": v["against"] or "table", "rows": rids, "columns": cols, "readings": rd,
            "lines": [{"row": rids[x["i"]], "in": x["have"], "not_in": x["lack"], "merged": x["merged"]} for x in st_["lines"]],
            "own_lines": [dict(o, after=(rids[o["after"]] if o["after"] >= 0 else None), split={r: rids[i] for r, i in o["split"].items()})
                          for o in st_["own"]],
            "count": dict(v["count"]), "witnesses": v["witnesses"], "sums": v["sums"], "cells": v["cells"]}
