"""Reconcile a table's readings: the reconstruction that best explains every reading and the page's sums, proposed, never decided.

A family is a kind of reader whose misreads go together: the vision model wherever it read (three readings of one model are one
witness), the OCR engines, the PDF's text layer, another model reader, the book's own digits. A proposal is a cell where one value
read closes an exact sum and no other value read does, even with another cell of the sum read otherwise; it says who reads it,
the sums, and what speaks against it. How often two families shared a misread is measured on the book's own settled cells. The
agent accepts a proposal as its judgement, recorded as reconciled with a claim dig-a checks again; a value no reader gives is never
proposed, and a figure the print is known to show is never overwritten by one.
"""
from __future__ import annotations

import collections
import itertools
import re

from . import aligned, glyphs, numfmt, printed
from .aligned import OCR, VISION, _digits

TEXT = "the text layer"
DIGA_CELL = "diga-cell"
DIGA_CELL_WHO = "DigaCellNet"
DIGA_CELL_MIN_CONF = 0.78       # minimum calibrated confidence for DigaCellNet evidence in reconcile
NEAR = 2                # a line witness's figure is a reading of the cell where it differs from the table's at this many digits or fewer
SHORT = 3               # a figure on the line with fewer digits than this is not taken from a witness of the line (too many coincide)
PAIRS = 400             # value pairs tried a failing sum, at most
LINE_MIN, LINE_OFF = 4, 1       # a figure on the line supports a correction with no look from 4 digits, one digit off
STRIPS_OPEN = 0.07      # the share of a table's figures left open above which the listing suggests one strip reading
STRIPS_LINES = 20       # … of this many lines a strip


def supports(who: str, value: str, now: str) -> bool:
    """Is a reader's value a reading of the cell itself? Not a figure found on the cell's line (the OCR, the text layer) where the
    table's figure has fewer than LINE_MIN digits or the two are more than LINE_OFF digits apart: on the line such a figure is too
    often another of its figures or a misread of it (a proposal resting on it alone is contested, and says so). Nor the book's own
    digits where they read another figure than the table's: their box is the cell's own word only where the OCR's word in it reads
    the table's figure (glyphs.box_words), so with the value read put in the cell they count for nothing, and a claim naming them
    would lapse by its own correction."""
    if who == glyphs.WHO:
        return _digits(value) == _digits(now)
    if "on the line" not in who:
        return True
    a, b = _digits(value), _digits(now)
    return len(b) >= LINE_MIN and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= LINE_OFF


def _family(witness_name: str) -> str:
    return TEXT if "text" in witness_name.lower() else OCR


def _near(a: str, b: str) -> bool:
    return len(a) == len(b) and 0 < sum(x != y for x, y in zip(a, b)) <= NEAR


def _as_printed(digits: str, like: str, fmt) -> str:
    """The digits written as the cell writes its figure (its separators kept) where they are as many; else grouped by the book's way.
    A digit here is what `_digits` keeps: a superscript or subscript ('31¹', a note's call) is no digit of the figure and stays as it
    is (str.isdigit counts it)."""
    if len(digits) == len(_digits(like)):
        it = iter(digits)
        return "".join(next(it) if _digits(ch) else ch for ch in like)
    return numfmt.regroup(digits, like, fmt)


def shaped(value: str, now: str, fmt, peers=()) -> str:
    """A correction written as the cell writes its figure: a value read as bare digits ('11438823', an OCR word) for a cell that
    groups them ('11,433,823') takes the cell's separators, so a correction never drops a mark the print shows. Where the cell
    shows no mark, the value is written as read: a mark the cell does not print is never guessed from its column."""
    value, now = str(value or ""), str(now or "")
    if re.fullmatch(r"\d+", value) and re.search(r"\d\D+\d", now):
        return _as_printed(value, now, fmt)
    return value


def _diga_cell_cached(C) -> list[tuple[str, str, str]]:
    """Read-only load of cached DigaCellNet predictions for this element when the cached table version matches."""
    import json
    from . import lib
    st_ver = C.st.get("version")
    if st_ver is None:
        return []
    path = lib.cache_dir(C.el.ref.slug) / "diga_cell" / f"p{int(C.el.ref.page):04d}_{C.el.ref.element}.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    key = data.get("key") if isinstance(data.get("key"), dict) else {}
    cached_ver = key.get("version") if "version" in key else data.get("version")
    try:
        if cached_ver is None or int(cached_ver) != int(st_ver):
            return []
    except (TypeError, ValueError):
        return []
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    entries: list[tuple[str | None, dict]] = []
    if isinstance(res.get("cells"), dict):
        entries = [(k, info) for k, info in res["cells"].items() if isinstance(info, dict)]
    elif isinstance(res.get("disagreements"), list):
        entries = [(None, info) for info in res["disagreements"] if isinstance(info, dict)]
    out: list[tuple[str, str, str]] = []
    for k, info in entries:
        try:
            conf = float(info.get("confidence") if info.get("confidence") is not None else 0.0)
        except (TypeError, ValueError):
            continue
        if conf < DIGA_CELL_MIN_CONF:
            continue
        val = str(info.get("diga_cell") or "").strip()
        if not val:
            continue
        r, c = info.get("row"), info.get("col")
        if (not r or not c) and isinstance(k, str) and "/" in k:
            kr, kc = k.split("/", 1)
            r = r or kr
            c = c or kc
        if r and c:
            out.append((str(r), str(c), val))
    return out


def _diga_cell_disagreements(C, rows: list[str], cols: list[str]) -> list[tuple[str, str, str, str]]:
    """Extract independent DigaCellNet readings embedded in a reading's method['disagreements'] (cell_conf >= DIGA_CELL_MIN_CONF)."""
    out: list[tuple[str, str, str, str]] = []
    for rid in C.al.get("order") or []:
        g = (C.al.get("readings") or {}).get(rid) or {}
        if g.get("typed") or g.get("role") in ("set aside", "not aligned"):
            continue
        try:
            rd = C.el.reading(rid)
        except Exception:          # noqa: BLE001
            continue
        if not isinstance(rd, dict):
            continue
        method = rd.get("method") or {}
        if "boxes_reliable" in method and method["boxes_reliable"] is False:
            continue
        raw_dis = method.get("disagreements") if method.get("disagreements") is not None else rd.get("disagreements")
        if not isinstance(raw_dis, list) or not raw_dis:
            continue
        rd_rows = rd.get("rows") or []
        rd_cols = rd.get("columns") or []
        j_to_i = {j: i for i, j in (g.get("pairs") or {}).items()}
        b_to_a = {b: a for a, b in (g.get("cols") or {}).items()}
        shifts = g.get("shift") or {}
        rid_to_j = {str(r["id"]): j for j, r in enumerate(rd_rows) if isinstance(r, dict) and r.get("id")}
        cid_to_b: dict[str, int] = {}
        for b, col in enumerate(rd_cols):
            if not isinstance(col, dict):
                continue
            if col.get("id") is not None:
                cid_to_b.setdefault(str(col["id"]), b)
            nm = str(col.get("name") or "")
            if nm:
                cid_to_b.setdefault(nm, b)
                cid_to_b.setdefault(nm.strip(), b)
        for d in raw_dis:
            if not isinstance(d, dict):
                continue
            try:
                conf = float(d.get("cell_conf") if d.get("cell_conf") is not None else 0.0)
            except (TypeError, ValueError):
                continue
            if conf < DIGA_CELL_MIN_CONF:
                continue
            val = str(d.get("cell") or "").strip()
            if not val:
                continue
            j = None
            raw_rid = d.get("row_id")
            if raw_rid is not None and str(raw_rid) in rid_to_j:
                j = rid_to_j[str(raw_rid)]
            else:
                raw_r = d.get("row")
                if isinstance(raw_r, int) and not isinstance(raw_r, bool) and 0 <= raw_r < len(rd_rows):
                    j = raw_r
                elif raw_r is not None and str(raw_r) in rid_to_j:
                    j = rid_to_j[str(raw_r)]
            if j is None or j not in j_to_i:
                continue
            i = j_to_i[j]
            q = None
            raw_cid = d.get("col_id")
            if raw_cid is not None:
                if isinstance(raw_cid, int) and not isinstance(raw_cid, bool) and 0 <= raw_cid < len(rd_cols):
                    q = raw_cid
                elif str(raw_cid) in cid_to_b:
                    q = cid_to_b[str(raw_cid)]
                elif str(raw_cid).strip() in cid_to_b:
                    q = cid_to_b[str(raw_cid).strip()]
            if q is None:
                raw_c = d.get("col")
                if isinstance(raw_c, int) and not isinstance(raw_c, bool) and 0 <= raw_c < len(rd_cols):
                    q = raw_c
                elif raw_c is not None and str(raw_c) in cid_to_b:
                    q = cid_to_b[str(raw_c)]
                elif raw_c is not None and str(raw_c).strip() in cid_to_b:
                    q = cid_to_b[str(raw_c).strip()]
            if q is None:
                continue
            b = q - shifts.get(i, 0)
            if b not in b_to_a:
                continue
            a = b_to_a[b]
            out.append((rows[i], cols[a], rid, val))
    return out


def _primary_family(al: dict) -> str:
    """The primary vision family of this table: the base reading's family when it is a vision family, else the first kept vision
    family on the table, else VISION."""
    readings = al.get("readings") or {}
    for rid in al.get("order") or ():
        g = readings.get(rid) or {}
        if g.get("role") == "table" and not g.get("typed"):
            f = aligned.family_of(g.get("reader"))
            if f in aligned.VISION_FAMILIES:
                return f
    for rid in al.get("order") or ():
        g = readings.get(rid) or {}
        if g.get("typed") or g.get("role") in ("set aside", "not aligned"):
            continue
        f = aligned.family_of(g.get("reader"))
        if f in aligned.VISION_FAMILIES:
            return f
    return VISION


def sources(C) -> dict:
    """{(row, col): [(family, who, value)]}: what readers of families other than the table's primary model read at each figure cell
    of the table, each reader once: another model reader among the kept readings, the OCR engines and the text layer on the cell's
    line (a figure near the table's that no other cell of the line holds) or at its box (the pin's word), the readers on a close
    crop, and the book's own digits where they are sure of every digit. Also where they read the table's own figure: that is support
    too."""
    from . import typed as T
    al, fmt = C.al, C.fmt
    rows, cols, lines = al["spine"]["rows"], al["spine"]["cols"], al["spine"]["lines"]
    base_id = C.st.get("base")
    primary = _primary_family(al)
    out: dict = collections.defaultdict(list)

    def add(k, fam, who, v):
        v = str(v or "").strip()
        if v and "?" not in v and _digits(v) and not any(f == fam and w == who and printed.same_number(x, v, fmt) for f, w, x in out[k]):
            out[k].append((fam, who, v))

    vals: dict = {}
    for i, line in enumerate(lines):
        for a, c in enumerate(cols):
            now = line[a] if a < len(line) else ""
            got = aligned.said(al, i, a, readers_only=True)
            if not (T.figure_cell(now, a, fmt) or any(T.figure_cell(v, a, fmt) for v in got.values())):
                continue
            vals[(i, a)] = (now, got)
            for rid, v in got.items():
                if rid == base_id:
                    continue
                f = aligned.family_of(al["readings"][rid].get("reader"))
                if f and f != primary and (v or "").strip():
                    add((rows[i], c), f, f"{aligned.READER_SAYS.get(al['readings'][rid].get('reader'), f)} ({rid})", v)
    for name, pl in (C.places or {}).items():
        fam = _family(name)
        for i, k in pl.items():
            runs = C.W[name][k]["digits"]
            here = {a: (now, got) for (ii, a), (now, got) in vals.items() if ii == i}
            for a, (now, got) in here.items():
                if "?" in now or not now.strip():
                    continue
                d = _digits(now)
                mine = {d, *(_digits(v) for v in got.values())}
                other = {_digits(x) for b, (n2, g2) in here.items() if b != a for x in (n2, *g2.values())} - mine
                for run in runs:
                    if run in mine and run == d:
                        add((rows[i], cols[a]), fam, f"{name} on the line", now)
                    elif len(d) >= SHORT and run not in other and any(_near(run, m) for m in mine if m):
                        add((rows[i], cols[a]), fam, f"{name} on the line", _as_printed(run, now, fmt))
    for (r, c), p in C.pins().items():
        now = str((C.st["rows"].get(r) or {}).get(c) or "")
        if not _digits(now):
            continue
        d = _digits(now)
        for who, x in [("the OCR's word at the cell", p.get("token"))] + [(f"{k} on the pin's crop", v) for k, v in (p.get("crop") or {}).items() if k != "dpi"]:
            if _digits(x) == d or "?" not in now and _near(_digits(x), d):
                add((r, c), OCR, who, _as_printed(_digits(x), now, fmt))
    for i in C.st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if i.get("open") and r and c:
            for who, v in aligned._crop_named(C.el, C.st, r, c):
                fam = aligned._crop_family(who)
                if fam:
                    add((r, c), fam, who, v)
    for (i, a) in vals:
        r, c = rows[i], cols[a]
        try:
            g = C.glyph(r, c)
            v = glyphs.value(g) if g else None
        except Exception:          # noqa: BLE001  (a reader that cannot be asked says nothing)
            v = None
        if v and "?" not in v:
            add((r, c), glyphs.FAMILY, glyphs.WHO, v)
    row_idx = {r: i for i, r in enumerate(rows)}
    col_idx = {c: a for a, c in enumerate(cols)}
    for r, c, v in _diga_cell_cached(C):
        if r in row_idx and c in col_idx and T.figure_cell(v, col_idx[c], fmt):
            add((r, c), DIGA_CELL, f"{DIGA_CELL_WHO} on the cell crop", v)
    for r, c, rid, v in _diga_cell_disagreements(C, rows, cols):
        if r in row_idx and c in col_idx and T.figure_cell(v, col_idx[c], fmt):
            add((r, c), DIGA_CELL, f"{DIGA_CELL_WHO} ({rid})", v)
    return dict(out)


def _cells_of_sums(C) -> list[list]:
    """Each believed exact sum of the table once, as [((row, col), coefficient)], its cells all on this table."""
    st = C.st
    cols = [c["id"] for c in st["columns"]]
    out, seen = [], set()
    for rel in C.rels:
        probes = []
        if rel.get("terms"):
            t = rel["terms"].get("total") or []
            if t:
                probes.append((t[0][0], t[0][1]))
        elif rel.get("axis") == "rows":
            probes += [(rel["total"], c) for c in cols]
        else:
            probes += [(r, rel["total"]) for r in st["rows"]]
        for row, col in probes:
            try:
                cells = aligned._sum_terms(rel, st, row, col)
            except Exception:          # noqa: BLE001
                cells = None
            if not cells or rel.get("tol") or any("/" in rk for (rk, _c), _f in cells):
                continue
            key = tuple(sorted(cells))
            if key not in seen:
                seen.add(key)
                out.append(cells)
    return out


def failing_sums(C, srcs: dict, weak_too: bool = False) -> list[dict]:
    """Every believed exact sum that does not close with the table's values: {cells, gap, single: [(cell, value, who)], pairs:
    [((cell, value), (cell, value))]}: the one value read for a cell, or two values read for two cells, that close it. Read only.
    `weak_too`: also the failing sums dig-a does not hold the print to because too few of their kind close (`weak`: True, nothing
    named for them): on a page whose readings are bad nearly every sum is such a one, and the listing counts them to say how much
    is open."""
    fmt, st = C.fmt, C.st
    out = []
    said: dict = {}
    for cells in _cells_of_sums(C):
        tot = next((k for k, f in cells if f > 0), None)
        if tot is None:
            continue
        if tot not in said:
            ev = C.cell(*tot)
            said[tot] = (ev or {}).get("sums") or []
        mine = next((x for x in said[tot] if sorted(x.get("terms") or []) == sorted(cells)), None)
        weak = bool(mine and mine.get("weak"))
        if mine is None or any(mine.get(k) for k in ("off", "held", "tol", "unknown")) or weak and not weak_too:
            continue                    # a sum dig-a does not hold the print to here (too few of its kind close, the print's own
                                        # sum is off, a cell of it not fully read or doubted, rounded figures)
        nums, ok = {}, True
        for (rk, c), _f in cells:
            text = str((st["rows"].get(rk) or {}).get(c) or "")
            if not text.strip():
                ok = False              # nothing printed at the cell (a figure set between two lines): the sum is not judged here
                break
            n = aligned._num(text, fmt)
            if n is None:
                if aligned._blank(text, fmt) or not _digits(text):
                    n = 0.0
                else:
                    ok = False
                    break
            nums[(rk, c)] = n
        if not ok:
            continue
        gap = sum(f * nums[k] for k, f in cells)
        if abs(gap) < 1e-6:
            continue
        if weak:
            out.append({"cells": cells, "gap": gap, "single": [], "pairs": [], "weak": True})
            continue
        cand: dict = {}
        for k, f in cells:
            got = {}
            for v in [*C.read(*k), *(w for _fam, _who, w in srcs.get(k, []))]:
                n = aligned._num(v, fmt)
                if n is not None and abs(n - nums[k]) > 1e-9:
                    got.setdefault(n, v)
            cand[k] = got
        coef = dict(cells)
        single = [(k, v) for k in cand for n, v in cand[k].items() if abs(gap + coef[k] * (n - nums[k])) < 1e-6]
        pairs = []
        if not single:
            tried = 0
            for k1, k2 in itertools.combinations([k for k in cand if cand[k]], 2):
                for (n1, v1), (n2, v2) in itertools.product(cand[k1].items(), cand[k2].items()):
                    tried += 1
                    if abs(gap + coef[k1] * (n1 - nums[k1]) + coef[k2] * (n2 - nums[k2])) < 1e-6:
                        pairs.append(((k1, v1), (k2, v2)))
                if tried > PAIRS:
                    break
        out.append({"cells": cells, "gap": gap, "single": single, "pairs": pairs[:4]})
    return out


FEW = 10                # cells under which a measure of shared misreads is too few to say
GRADES = ("plain", "contested", "known")


def _same(a, b, fmt) -> bool:
    return printed.same_number(str(a or ""), str(b or ""), fmt)


def _kind(now: str, value: str) -> tuple | None:
    a, b = _digits(now), _digits(value)
    diff = [(x, y) for x, y in zip(a, b) if x != y] if len(a) == len(b) else []
    return diff[0] if len(diff) == 1 else None


def _unoff(C, r: str, c: str, extra: list):
    keep = C.off
    C.off = {}
    try:
        return C.cell(r, c, extra=extra)
    finally:
        C.off = keep


def _who(f: str, ws: list) -> str:
    named = [w for w in dict.fromkeys(ws) if w != f]
    return f"{f} ({', '.join(named)})" if named else f


def _unnamed(who: str, val: str, now: str) -> str:
    if who == glyphs.WHO:
        return (f"read in a box that is the cell's own word only while the cell holds {now}, which the OCR's word in it reads: with "
                f"{val} there it counts for nothing")
    return ("a figure on the line " + ("of fewer than 4 digits" if len(_digits(now)) < LINE_MIN else "two digits or more off the table's")
            + ": often another figure of the line")


def _vision(al: dict, k: str) -> bool:
    g = al["readings"][k]
    return aligned.family_of(g.get("reader")) == _primary_family(al) and not g.get("typed")


def _known(st: dict, C, r: str, c: str, now: str, lim: dict) -> str | None:
    from .element import is_person, is_untold_person
    fmt = C.fmt
    look = C.lk.get((r, c))
    if look and _same(look.get("value"), now, fmt):
        return f"{look['by']} looked at the print and read {now} ({look['how']})"
    mine = [i for i in st["issues"].values() if i.get("row") == r and i.get("col") == c and _same(i.get("value", now), now, fmt)]
    if any(is_person(i.get("settles")) or is_untold_person(i.get("settles")) for i in mine):
        return "a person answered on the print here"
    kept = next((i for i in mine if i.get("decision") and (_same(i.get("use"), now, fmt) or "misprint" in (i.get("why") or []))), None)
    if kept:
        return f"{kept.get('decided_by')} decided on {kept['id']} to keep {now}"
    if any(n.get("about") == "print" and (n.get("row"), n.get("col")) == (r, c) for n in st.get("notes") or []):
        return "a note on the print says the print disagrees with itself here"
    if (r, c) in lim:
        return f"under a stated limit of the scan ({lim[(r, c)].get('id')}): the cell keeps what the scan shows"
    return None


def _proposal(el, st: dict, C, srcs: dict, ev: dict, sg: dict, off: list, lim: dict) -> dict | None:
    fmt, al = C.fmt, C.al
    primary = _primary_family(al)
    r, c, now, val = ev["row"], ev["col"], ev["now"], sg["value"]
    i, a = C.ri[r], C.ci[c]
    every = {k: w for k, w in aligned.said(al, i, a).items() if (w or "").strip()}
    vision = [k for k, w in every.items() if _vision(al, k) and _same(w, val, fmt)]
    plain = [k for k in vision if k in aligned.plain_readers(al, i)]
    own = (al["readings"].get(st.get("base")) or {}).get("values", {}).get((i, a))
    fams: dict = {}
    weak: dict = {}
    mine_too: dict = {}
    for f, who, w in srcs.get((r, c), []):
        if not f or f == primary:
            continue
        if _same(w, val, fmt):
            (fams if supports(who, w, now) else weak).setdefault(f, []).append(who)
        elif now.strip() and _same(w, now, fmt):
            mine_too.setdefault(f, []).append(who)
    if not (vision or fams or weak):
        return None
    support = ([f"{len(vision)} of {sum(1 for k in every if _vision(al, k))} readings of {primary}"] if plain else [])
    support += [_who(f, ws) for f, ws in fams.items()]
    support += [f"{glyphs.WHO} (not in the claim: {_unnamed(glyphs.WHO, val, now)})"] if glyphs.FAMILY in weak and (plain or fams) else []
    support += [f"the sum {s['sum']} closes only with it" for s in sg["sums"][:2]]
    against = []
    if off:
        against.append(f"the print's own sum is off there ({'; '.join(dict.fromkeys(off))}): a misread can close a misprinted sum")
    if sg.get("tol"):
        against.append(f"a sum of rounded figures (within {sg['tol']:g}): it says where to look, not which digit")
    if not plain and not fams:
        against.append("only " + "; ".join(f"{w} reads {val}, {_unnamed(w, val, now)}" for ws in weak.values() for w in ws) if weak else
                       f"only readings that read this line slid or merged with a line beside it give {val}")
    elif not fams and len(plain) == 1 and (own or "").strip() and not _same(own, val, fmt):
        against.append(f"one reading of {primary} alone gives {val}, against the table's own reading {own}")
    for f, ws in mine_too.items():
        against.append(f"{_who(f, sorted(ws, key=lambda w: 'on the line' in w)[:1])} reads the table's {now}")
    crop = aligned._crop_reads(el, st, r, c)
    if crop and all(_same(w, now, fmt) for w in crop):
        against.append(f"the readers on a close crop read {now} ({len(crop)} of them)")
    if ev.get("cut"):
        against.append("the readings differ by digits at the figure's end: the print may be cut there")
    if aligned._alone_line(sg, st, r, c):
        against.append(f"the other lines of the sum print nothing in {c}: the total equals this line alone")
    if (nb := aligned.beside_same(st, r, c, val, fmt)):
        against.append(f"the cell is blank and {nb}/{c} holds {val}: a figure printed beside this line, not a misread of this one")
    known = _known(st, C, r, c, now, lim)
    claims = list(dict.fromkeys(s["claim"] for s in sg["sums"] if s.get("claim")))
    by_family = {**({primary: plain} if plain else {}), **fams}
    if (refused := why_not(el, st, C, srcs, r, c, shaped(val, now, fmt), {"read": by_family, "claims": claims})):
        against.append(f"dig-a's claim check refuses it: {refused}")
    return {"row": r, "col": c, "now": now, "value": shaped(val, now, fmt), "relation": sg["relation"], "sum": sg["sum"],
            "claims": claims, "families": ([primary] if plain else []) + sorted(fams), "by_family": by_family,
            "for": support, "against": against, "known": known, "shared": sorted(mine_too), "kind": _kind(now, val),
            "grade": "known" if known else "contested" if against else "plain"}


def proposals(el, st: dict, C, srcs: dict, cells: list | None = None) -> list[dict]:
    from . import limits
    fmt = C.fmt
    if cells is None:
        _C, cells = aligned._with_others(el, st, aligned.view(el, st), srcs)
    try:
        lim = limits.cells_of(el, st)
    except Exception:          # noqa: BLE001
        lim = {}
    out = []
    for ev in cells:
        r, c, now = ev["row"], ev["col"], ev["now"]
        if "?" in now:
            continue
        sg, off = ev.get("strong"), []
        if not (sg and not _same(sg["value"], now, fmt)):
            off = [s["off"] for s in ev.get("sums") or [] if s.get("off")]
            if not off:
                continue
            sg = _unoff(C, r, c, [w for _f, _w, w in srcs.get((r, c), [])]).get("strong")
            if not (sg and not _same(sg["value"], now, fmt)):
                continue
        x = _proposal(el, st, C, srcs, ev, sg, off, lim)
        if x:
            out.append(x)
    out.sort(key=lambda x: (GRADES.index(x["grade"]), len(x["against"]) - len(x["families"]), C.ri.get(x["row"], 0), C.ci.get(x["col"], 0)))
    return out


def plan(el, st: dict | None = None) -> dict:
    st = st or el.state()
    C = aligned.evidence(el, st, witnesses=True)
    srcs = sources(C)
    _C, cells = aligned._with_others(el, st, aligned.view(el, st), srcs)
    props = proposals(el, st, C, srcs, cells)
    remember(el, st, observe(st, C, srcs, cells))
    proposed = {(x["row"], x["col"]) for x in props}
    sp = aligned.settle_plan(el, st)
    fmt = C.fmt
    sums = failing_sums(C, srcs, weak_too=True)
    weak = [s_ for s_ in sums if s_.get("weak")]
    sums = [s_ for s_ in sums if not s_.get("weak")]
    left: dict = {}
    blocks = []
    for s_ in sums:
        if any(k in proposed for k, _f in s_["cells"]):
            continue
        named = {k for k, _v in s_["single"]} | {k for p in s_["pairs"] for k, _v in p}
        if not named:
            blocks.append(s_)
        for k in named:
            left.setdefault(k, []).append("a value read here closes a failing sum: " + ", ".join(
                sorted({v for kk, v in s_["single"] if kk == k} | {v for p in s_["pairs"] for kk, v in p if kk == k})))
    for x in sp:
        k = (x["row"], x["col"])
        if k in proposed:
            continue
        if x["act"] == "skip":
            left.setdefault(k, []).append(x["why"])
        elif x["act"] == "fix":
            left.setdefault(k, []).append(f"the kept readings and a sum give {x['value']}, and a value another reader gives closes a sum too")
    settled = proposed | {(x["row"], x["col"]) for x in sp if x["act"] in ("restore", "close", "none")}
    differs: dict = {}
    for (r, c), xs in srcs.items():
        now = str((st["rows"].get(r) or {}).get(c) or "")
        if (r, c) not in settled and (r, c) not in left and any(not _same(w, now, fmt) for _f, _w, w in xs):
            differs[(r, c)] = "another family reads " + ", ".join(sorted({w for _f, _w, w in xs if not _same(w, now, fmt)}))
    primary = _primary_family(C.al)
    fams = collections.Counter(f for xs in srcs.values() for f, _w, _v in xs if f != primary)
    vis = sum(1 for rid in C.al["order"] if _vision(C.al, rid))
    figures = sum(1 for cells_ in st["rows"].values() for v in cells_.values() if _digits(v))
    fam_counts = {primary: vis, **dict(fams)} if primary != VISION and VISION in fams else {VISION: vis, **dict(fams)}
    return {"proposals": props, "stands": [x for x in sp if x["act"] in ("close", "restore")], "sources": srcs, "sums": sums,
            "open": left, "blocks": blocks, "differs": differs, "families": fam_counts, "evidence": C, "weak": weak,
            "strips": strips(el, st, left, blocks + weak, figures, STRIPS_OPEN), "measure": measure(el.ref.slug)}


def why_not(el, st: dict, C, srcs: dict, r: str, c: str, value: str, ev: dict) -> str | None:
    from . import lib, settles
    fmt, al = C.fmt, C.al
    primary = _primary_family(al)
    for f in ev.get("read") or {}:
        if f == primary:
            got = r in C.ri and c in C.ci and any(
                _vision(al, k) and _same(w, value, fmt) for k, w in aligned.said(al, C.ri[r], C.ci[c]).items())
        else:
            got = any(ff == f and _same(w, value, fmt) for ff, _who, w in srcs.get((r, c), []))
        if not got:
            return f"{f} does not read {value} at the cell"
    there = {**st, "rows": {**st["rows"], r: {**(st["rows"].get(r) or {}), c: value}}}
    for cl in ev.get("claims") or []:
        try:
            settles.check(el, there, r, c, value, cl)
        except lib.DigaError as e:
            return f"{cl}: {str(e)[:240]}"
    return None


def accept(el, which: str, by: str, because: str | None = None) -> tuple[list[dict], dict]:
    from . import facts, lib
    st = el.state()
    P = plan(el, st)
    props = {(x["row"], x["col"]): x for x in P["proposals"]}
    if which.strip() == "plain":
        todo = [x for x in P["proposals"] if x["grade"] == "plain"] + [x for x in P["stands"]]
    else:
        todo = []
        for name in re.split(r"[\s,]+(?=[^\s,=/]+/)", which.strip()):
            cell, _, want = name.partition("=")
            r, _, c = cell.partition("/")
            x = props.get((r, c))
            if x is None:
                raise lib.DigaError(f"--accept {name}: no proposal at {cell} now (dig-a reconcile {el.ref} lists them; a cell is ROW/COL)")
            if want and not _same(want, x["value"], P["evidence"].fmt):
                raise lib.DigaError(f"--accept {name}: the proposal at {cell} is {x['value']}, not {want}: what you saw goes in with "
                                     f"dig-a fix {el.ref}/{cell} --to … --seen …")
            if x["grade"] == "known":
                raise lib.DigaError(f"--accept {cell}: the print is known here ({x['known']}): a proposal does not overwrite it. A new "
                                     f"look decides (dig-a fix {el.ref}/{cell} --to … --seen …)")
            if x["grade"] == "contested" and not (because or "").strip():
                raise lib.DigaError(f"--accept {cell}: contested ({'; '.join(x['against'])}): accept it with --because \"why you take it "
                                     f"all the same\", or send it to the readers on a crop (dig-a crossread {el.ref}/{cell}), or look")
            todo.append(x)
    from .cli import _settle_one
    done = []
    for x in todo:
        if "act" in x:
            try:
                _settle_one(el, x, by)
                done.append(x)
            except lib.DigaError as e:
                P.setdefault("skipped", []).append((x, str(e)[:240]))
            continue
        now = el.state()
        why = why_not(el, now, P["evidence"], P["sources"], x["row"], x["col"], x["value"], {"read": x["by_family"], "claims": x["claims"]})
        if why:
            P.setdefault("skipped", []).append((x, f"the claim no longer holds after the cells accepted before it: {why}"))
            continue
        fact = facts.build(el, now, x["row"], x["col"], "corrected", x["value"], {"relation": [x["relation"]]},
                           overrides={(x["row"], x["col"]): x["value"]})
        evid = {"basis": "reconciled", "families": x["families"], "read": x["by_family"], "relation": x["relation"],
                "claims": x["claims"], "looked": False, **({"against": x["against"], "because": because} if x["against"] else {})}
        el.correct(x["row"], x["col"], x["value"], by, f"reconciled: {'; '.join(x['for'])}"[:400], None, evid, x["now"], fact=fact)
        done.append(x)
    aligned._CELLS.clear()
    return done, P


def unheld(el, st: dict | None = None) -> list[tuple[dict, str]]:
    st = st or el.state()
    last: dict = {}
    for e in el.events():
        if e["event"] == "correct" and e.get("row") and e.get("col"):
            last[(e["row"], e["col"])] = e
    lk = aligned.looks(el, st)
    todo = [e for (r, c), e in last.items() if (e.get("evidence") or {}).get("claims") is not None
            and not ((r, c) in lk and _digits(lk[(r, c)].get("value")) == _digits(e.get("after")))
            and (e.get("evidence") or {}).get("basis") == "reconciled" and not str(e.get("seen") or "").strip()
            and str((st["rows"].get(r) or {}).get(c)) == str(e.get("after"))]
    if not todo:
        return []
    C = aligned.evidence(el, st, witnesses=True)
    srcs = sources(C)
    out = []
    for e in todo:
        why = why_not(el, st, C, srcs, e["row"], e["col"], str(e["after"]), e["evidence"])
        if why:
            out.append((e, why))
    return out


def observe(st: dict, C, srcs: dict, cells: list) -> list[dict]:
    fmt, al = C.fmt, C.al
    primary = _primary_family(al)
    out = []
    for ev in cells:
        r, c, now = ev["row"], ev["col"], ev["now"]
        if "?" in now or not _digits(now) or r not in C.ri or c not in C.ci:
            continue
        look = C.lk.get((r, c))
        how = "look" if look and _same(look.get("value"), now, fmt) else "sum" if ev.get("stands") else None
        if not how:
            continue
        read = collections.defaultdict(set)
        for k, w in aligned.said(al, C.ri[r], C.ci[c], readers_only=True).items():
            f = aligned.family_of(al["readings"][k].get("reader"))
            if f and _digits(w):
                read[f].add(_digits(w))
        for f, _who, w in srcs.get((r, c), []):
            if f and _digits(w):
                read[f].add(_digits(w))
        if len({d for ds in read.values() for d in ds}) > 1:
            out.append({"cell": f"{r}/{c}", "truth": _digits(now), "how": how, "primary": primary,
                        "read": {f: sorted(ds) for f, ds in read.items()}})
    return out


def _cache(slug: str):
    from . import lib
    return lib.cache_dir(slug) / "reconcile"


def remember(el, st: dict, obs: list) -> None:
    import json
    d = _cache(el.ref.slug)
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"p{el.ref.page:04d}-{el.ref.element}.json").write_text(
            json.dumps({"version": st.get("version"), "obs": obs}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def count(obs: list, stats: collections.Counter | None = None) -> collections.Counter:
    stats = stats if stats is not None else collections.Counter()
    for o in obs:
        t, read = o["truth"], o["read"]
        primary = o.get("primary") or next((f for f in aligned.VISION_FAMILIES if f in read), VISION)
        vis = set(read.get(primary) or [])
        for f, vals in read.items():
            if f == primary:
                continue
            for v in vis & set(vals):
                others = {w for ws in read.values() for w in ws if w != v}
                if not others:
                    continue
                wrong = int(v != t)
                stats[(f, None)] += 1
                stats[(f, None, "wrong")] += wrong
                for k in {k for w in others if (k := _kind(v, w))}:
                    stats[(f, k)] += 1
                    stats[(f, k, "wrong")] += wrong
    return stats


def measure(slug: str) -> dict:
    import json
    d = _cache(slug)
    stats: collections.Counter = collections.Counter()
    tables = 0
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            obs = json.loads(p.read_text(encoding="utf-8"))["obs"]
        except (OSError, ValueError, KeyError):
            continue
        tables += 1
        count(obs, stats)
    return {"tables": tables, "stats": stats}


def measure_book(slug: str, say=lambda *_: None) -> dict:
    from .element import all_elements
    for el in all_elements(slug):
        try:
            st = el.state()
            if st.get("kind") != "table" or not st.get("rows") or st.get("retired"):
                continue
            C = aligned.evidence(el, st, witnesses=True)
            srcs = sources(C)
            _C, cells = aligned._with_others(el, st, aligned.view(el, st), srcs)
            obs = observe(st, C, srcs, cells)
        except Exception as e:          # noqa: BLE001  (a table whose readings cannot be aligned: measured as nothing)
            say(f"  {el.ref}: not measured ({str(e)[:80]})")
            continue
        remember(el, st, obs)
        aligned._CELLS.clear()
    return measure(slug)


def shared_words(M: dict, f: str, kind: tuple | None) -> str:
    st = M["stats"]
    m, n = st[(f, None)], st[(f, None, "wrong")]
    if m < FEW:
        return (f"too few settled cells on this book to say how often the vision model and {f} share a misread ({n} of {m} where they "
                f"read alike and another reader read otherwise, over {M['tables']} tables reconciled)")
    out = (f"on this book the vision model and {f}, reading alike where another reader read otherwise, were wrong in {n} of {m} "
           f"settled cells")
    if kind:
        mk, nk = st[(f, kind)], st[(f, kind, "wrong")]
        out += f"; reading {kind[0]} where another read {kind[1]}: " + (f"{nk} of {mk}" if mk >= FEW else f"too few to say ({nk} of {mk})")
    if f == glyphs.FAMILY:
        out += " (they were taught on settled cells and repeat there what they were taught: this overstates how apart they read)"
    return out


def strips(el, st: dict, left: dict, blocks: list, figures: int, share: float) -> dict | None:
    """One strip reading suggested where the listing leaves more than `share` of the table's figures open (a cell on the short list,
    or a failing sum no value read closes, held or too few of its kind closing: at least one wrong figure each): {open, figures,
    share, command, kept}, or None. A strip reading beside whole readings of one model (one witness) helps where those misread much
    and adds nothing where they are clean ([readers](../../docs/readers.md) "Reconcile first"). It informs; the agent decides."""
    n = len(left) + len(blocks)
    if not figures or n <= share * figures or len(st["rows"]) <= STRIPS_LINES:
        return None                     # (a table of one strip's lines or fewer: a strip reading is a whole reading again)
    try:
        kept = next((e["reading"] for e in el.events() if e["event"] == "reading"
                     and (el.reading(e["reading"]).get("method") or {}).get("bands")), None)
    except Exception:          # noqa: BLE001
        kept = None
    return {"open": n, "figures": figures, "share": share, "kept": kept,
            "command": f"dig-a reread {el.ref} --bands {STRIPS_LINES}"}


SAMPLE = 6              # reconciled corrections a review looks at on a unit, beside every contested one accepted


def _reconciled(slug: str, pages=None) -> list[dict]:
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=pages):
        rec: dict = {}
        for e in el.events():
            k, r, c = e["event"], e.get("row"), e.get("col")
            if not (r and c) or k not in ("correct", "checked"):
                continue
            seen = str(e.get("seen") or "").strip()
            if k == "correct" and not seen and (e.get("evidence") or {}).get("basis") == "reconciled":
                rec[(r, c)] = {"ref": f"{el.ref}/{r}/{c}", "value": str(e.get("after")), "looked": None,
                               "contested": bool((e.get("evidence") or {}).get("because"))}
            elif seen and (r, c) in rec and rec[(r, c)]["looked"] is None:
                rec[(r, c)]["looked"] = _digits(e.get("after") if k == "correct" else e.get("value")) == _digits(rec[(r, c)]["value"])
        out += rec.values()
    return out


def audit(slug: str, pages=None) -> dict:
    xs = _reconciled(slug, pages)
    looked = [x for x in xs if x["looked"] is not None]
    return {"reconciled": len(xs), "looked": len(looked), "wrong": sum(1 for x in looked if not x["looked"]),
            "wrong_refs": [x["ref"] for x in looked if not x["looked"]][:12]}


def sample(slug: str, pages) -> list[dict]:
    xs = sorted((x for x in _reconciled(slug, pages) if x["looked"] is None), key=lambda x: x["ref"])
    hard = [x for x in xs if x["contested"]]
    rest = [x for x in xs if not x["contested"]]
    step = max(1, len(rest) // SAMPLE)
    return hard + rest[::step][:SAMPLE]


def audit_words(A: dict) -> str:
    if not A["reconciled"]:
        return "no correction reconciled with no look on this book yet"
    return (f"{A['reconciled']} corrections reconciled with no look on this book; {A['looked']} looked at after (a review, a person, "
            f"a later look): {A['wrong']} found wrong" + (f" ({A['wrong'] / A['looked']:.1%}: {', '.join(A['wrong_refs'][:6])})"
                                                          if A["wrong"] else ""))
