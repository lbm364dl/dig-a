"""Slipped lines (R115): a run of figures a reading put one line (or more) off their labels, found with evidence anyone can
check, and raised as one doubt per run naming the lines, the columns and the shift (`check:slip`).

What shows a slip:

- **the page** (the rough layer: OCR words or the text layer): each row's label is found on its printed line (labels matched in
  order down the page), each figure where it is printed in its column; the figures' height against their labels' is fitted over
  the whole table (tilt and curve of the page, a column printed half a line low), so a figure that sits on another row's line is
  measured in rows, not in points. A run of two or more figures in a column that all sit k rows away, while the rest sit on their
  own rows, is a slip; what the page prints on each line of the run in that column is named.
- **another reading** of the element that holds the run's figures moved by the same k (the figures one line away);
- **the sums** of the table that fail as stored and close when the run is moved back.

`check:place` judges single figures against their labels' lines; on a skewed page with wrapped labels that is noise (Indisch:
435 doubts settled 'not an error', 1 correction). Here a lone figure off its line is never raised, only runs, and position is
counted in rows of the table fitted to the page, so a skewed or curved page does not move every figure.

Nothing is written here: `find` returns the runs; `dig-a check` raises them, `dig-a slips` shows them (also for a reading not
adopted).
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from . import checks, lib, numfmt, pdf
from .element import label_of

MIN_FIGS = 3          # a run is raised when it moves at least this many figures (two rows in two columns, or three in one)
MAX_SHIFT = 3        # a reading slips a line or a few; farther, the label was found in another place
# measured 2026-11-20 (R115) on the survey's 53 slipped readings and the 4,393 tables of the library: a run is raised when the page
# prints, on at least MOVED of its lines, the figure the table holds that many lines off (the figures one line away), and when
# AGREE of the page's other figures sit on their own rows (a page the rough layer places badly raises nothing)
MOVED = 0.3
AGREE = 0.8
NEAR = 0.45           # a figure is on a line when within this share of the line pitch of it
PAD = 15              # permille round the table's region in which its words are looked for


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower()


def _letters(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(re.sub(r"\(?\b[0-9a-z]\)", " ", s or "")))


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


_KEY = re.compile(r"\(\d+\)|(?<![\d.,])\d\)|[¹²³⁴⁵⁶⁷⁸⁹⁰*†§]")


def _fig(v: str | None, fmt) -> str | None:
    """The digits of a figure cell (footnote keys taken out), when the cell is a figure of two digits or more."""
    v = _KEY.sub("", v or "").strip()
    if not v or checks.number(v, fmt) is None:
        return None
    d = _digits(v)
    return d if len(d) >= 2 else None


def _pitch(words: list[dict]) -> float:
    """The distance between printed lines: the pieces' heights clustered (pieces within 2.5 permille are one line), the
    median gap between neighbouring lines."""
    ys = sorted(w["y"] for w in words)
    lines, cur = [], [ys[0]] if ys else []
    for y in ys[1:]:
        if y - cur[-1] > 2.5:
            lines.append(sum(cur) / len(cur))
            cur = [y]
        else:
            cur.append(y)
    if cur:
        lines.append(sum(cur) / len(cur))
    gaps = sorted(b - a for a, b in zip(lines, lines[1:]))
    return max(gaps[len(gaps) // 2], 4.0) if gaps else 10.0


def _within(words: list[dict], box) -> list[dict]:
    if not box:
        return words
    x0, y0, x1, y1 = box
    return [w for w in words if x0 - PAD <= (w["box"][0] + w["box"][2]) / 2 <= x1 + PAD and y0 - PAD <= w["y"] <= y1 + PAD]


def _label_lines(rows: list[tuple[str, str]], words: list[dict], pitch: float) -> dict[str, dict]:
    """Each row's label found on the page, in order down the page: {row: {y, x}}. A label is looked for by its first words
    (letters and digits only, accents folded); the rows are matched to the hits by a monotone alignment, so a label printed
    several times ('Total', 'Other') takes the hit between its neighbours'."""
    pieces = []
    for w in words:
        t = _letters(w["text"])
        if t:
            pieces.append((w["y"], w["box"][0], t, w["box"][2]))
    pieces.sort()
    ys = [p[0] for p in pieces]
    import bisect
    cands = []
    words_of = [label.split() for _, label in rows]

    def shared(a, b):
        n = 0
        while n < min(len(a), len(b)) and _letters(a[n]) == _letters(b[n]):
            n += 1
        return n

    for i, (rid, label) in enumerate(rows):
        ws = words_of[i]
        # lines that begin alike ('Colis postaux : contenant des tissus…', '… des articles…') print the shared words once, set
        # against the group (a brace): such a line is looked for by the words that are its own (Tabgencom pdf 93)
        common = max([shared(ws, words_of[j]) for j in (i - 1, i + 1) if 0 <= j < len(rows)] or [0])
        own = ws[common:] if common >= 2 and len(_letters(" ".join(ws[common:]))) >= 4 else ws
        inner = own is not ws
        key = _letters(" ".join(own[:4]))[:20]
        first = _letters(own[0]) if own else ""
        hits = []
        if len(key) >= 3:
            for y, x, t, _ in pieces:
                # the first letters alike, one misread allowed ('Tolals' for 'Totals')
                if not (sum(a != b for a, b in zip(t[:3], key[:3])) <= (1 if len(key) >= 6 else 0) and len(t) >= min(3, len(key))):
                    continue
                lo, hi = bisect.bisect_left(ys, y - pitch / 3), bisect.bisect_right(ys, y + pitch / 3)
                # a label starts its words: a word with letters just left of it on its line means the hit is inside another
                # label ('NORTH. HEMIS. — Totals' is not the line of 'Totals', IIA pdf 337)
                if not inner and any(x - 25 < x1 <= x + 1 and x0 < x and re.search(r"[a-z]", t2) for y2, x0, t2, x1 in pieces[lo:hi]):
                    continue
                # the word and the words right of it on its line, as far as the key goes
                right = sorted((x2, t2) for y2, x2, t2, _ in pieces[lo:hi] if x2 > x)
                run, last = t, None
                for x2, t2 in right:
                    if len(run) >= len(key):
                        break
                    if t2 == last:       # the same word twice (two OCR engines)
                        continue
                    run += t2
                    last = t2
                s = difflib.SequenceMatcher(None, key, run[:len(key)]).ratio()
                if s >= 0.75 if len(key) >= 6 else s == 1.0:
                    hits.append((y, x, s - 0.5))
        cands.append((rid, hits))
    def align(cands):
        """Monotone alignment: maximise the summed score, each row on at most one hit, hits down the page a line apart."""
        state = [(-1e9, 0.0, [])]
        for rid, hits in cands:
            new = list(state)
            for y, x, s in hits:
                prev = [st for st in state if st[0] < y - 0.6 * pitch]
                if prev:
                    p = max(prev, key=lambda st: st[1])
                    new.append((y, p[1] + s, p[2] + [(rid, y, x)]))
            # keep, for each last y, the best; and prune dominated states
            new.sort(key=lambda st: (st[0], -st[1]))
            kept, top = [], -1.0
            for st in new:
                if st[1] > top:
                    kept.append(st)
                    top = st[1]
            state = kept
        return max(state, key=lambda st: st[1])[2]

    picks = align(cands)
    if len(picks) >= 4:
        # labels stand in one column: a page that prints them on both sides (FAO 1949 pdf 37, tilted) takes the side most
        # rows were found on, and the alignment is made again with those hits only
        xs = sorted(x for _, _, x in picks)
        mx = xs[len(xs) // 2]
        near = [(rid, [h for h in hits if abs(h[1] - mx) <= 80]) for rid, hits in cands]
        picks = align(near)
    return {rid: {"y": y, "x": x} for rid, y, x in picks}


def _untilt(st: dict, words: list[dict], fmt) -> list[dict]:
    """A text layer gives each word's height as printed, tilt and all (Anuario 1923 pdf 22: a line falls 11 permille across the
    page, more than a line's spacing in a brace group). The tilt is read from the table's own lines: the figures of one row found
    once on the page, the median slope between pairs of them far apart; the words' heights are then taken level."""
    slopes = []
    label_col = st["columns"][0]["id"] if st["columns"] else None
    for cells in st["rows"].values():
        pts = []
        for c, v in cells.items():
            d = _fig(v, fmt) if c != label_col else None
            if d and len(d) >= 3:
                ps = pdf._value_places(words, d)
                if len(ps) == 1:
                    pts.append(((ps[0]["box"][0] + ps[0]["box"][2]) / 2, ps[0]["y"]))
        for i, (x1, y1) in enumerate(pts):
            for x2, y2 in pts[i + 1:]:
                if abs(x2 - x1) <= 150:
                    continue
                slopes.append((y2 - y1) / (x2 - x1))
    if len(slopes) < 8:
        return words
    slopes.sort()
    s = slopes[len(slopes) // 2]
    if abs(s) < 0.003:
        return words
    return [dict(w, y=w["y"] - s * ((w["box"][0] + w["box"][2]) / 2 - 500)) for w in words]


def _fit(points: list[tuple[float, float, float]], pitch: float):
    """d = a + b*x + c*y fitted to (x, y, d), trimming what is half a line or more off, three rounds."""
    import numpy as np
    if len(points) < 6:
        med = sorted(p[2] for p in points)[len(points) // 2] if points else 0.0
        return lambda x, y: med
    P = np.array(points, dtype=float)
    coef = np.array([float(np.median(P[:, 2])), 0.0, 0.0])
    keep = np.abs(P[:, 2] - coef[0]) < pitch        # start from the median: a figure found far off must not tilt the fit
    for _ in range(5):
        A = np.c_[np.ones(keep.sum()), P[keep, 0], P[keep, 1]]
        if keep.sum() >= 6:
            coef = np.linalg.lstsq(A, P[keep, 2], rcond=None)[0]
        res = np.abs(P[:, 2] - (coef[0] + coef[1] * P[:, 0] + coef[2] * P[:, 1]))
        new = res < pitch / 2
        if new.sum() < 6 or (new == keep).all():
            break
        keep = new
    a, b, c = (float(v) for v in coef)
    return lambda x, y: a + b * x + c * y


def measure(st: dict, words: list[dict] | None, fmt=None, box=None) -> dict:
    """Where on the page each figure of a table (or a reading laid out as one) is printed, in rows of the table.

    Returns {"rows": [ids in order], "found": {row: y} labels found, "pitch", "figs": {(row, col): {"digits", "at": owner row or
    None, "shift": rows away or None, "y", "x"}}, "line": {(row, col): digits the page prints in that column on that row's line}}."""
    out = {"rows": list(st["rows"]), "found": {}, "pitch": None, "figs": {}, "line": {}}
    if not words:
        return out
    words = _within(words, box)
    if len(words) < 10:
        return out
    words = _untilt(st, words, fmt)
    pitch = _pitch(words)
    out["pitch"] = pitch
    cols = st["columns"]
    order = list(st["rows"])
    pos = {r: i for i, r in enumerate(order)}
    labels = [(r, label_of(cols, cells, fmt)) for r, cells in st["rows"].items()]
    found = _label_lines([(r, l) for r, l in labels if l and checks.number(l, fmt) is None], words, pitch)
    label_col = cols[0]["id"]
    # every figure's places on the page
    places = {}
    for r, cells in st["rows"].items():
        for c in cols:
            if c["id"] == label_col:
                continue
            d = _fig(cells.get(c["id"]), fmt)
            if d:
                ps = pdf._value_places(words, d)
                places[(r, c["id"])] = (d, [{"x": (p["box"][0] + p["box"][2]) / 2, "y": p["y"]} for p in ps])
    # each column's middle, from the figures found once
    mids = {}
    for c in cols:
        xs = sorted(ps[0]["x"] for (r, col), (d, ps) in places.items() if col == c["id"] and len(ps) == 1)
        if len(xs) >= 3:
            mids[c["id"]] = xs[len(xs) // 2]
    if not mids:
        return out
    ms = sorted(mids.values())
    gaps = [b - a for a, b in zip(ms, ms[1:]) if b - a > 3]
    band = 0.5 * min(gaps) if gaps else 40.0
    band = max(8.0, min(band, 60.0))

    def in_band(col, p):
        return col in mids and abs(p["x"] - mids[col]) <= band

    anchors = sorted(found, key=lambda r: pos[r])     # rows whose label is found, in table order
    nxt_of = dict(zip(anchors, anchors[1:]))
    # a row whose label is one printed line (the next row's label one line below) shows where figures sit against labels:
    # the fit is made on those, so labels that wrap with their figures on the last line do not pull it a line down
    single = {r for r, n in nxt_of.items() if pos[n] == pos[r] + 1 and found[n]["y"] - found[r]["y"] <= 1.5 * pitch}
    pts, allpts = [], []
    for (r, col), (d, ps) in places.items():
        ps = [p for p in ps if in_band(col, p)]
        if len(ps) == 1 and r in found:
            pt = (ps[0]["x"], found[r]["y"], ps[0]["y"] - found[r]["y"])
            allpts.append(pt)
            if r in single:
                pts.append(pt)
    off = _fit(pts if len(pts) >= 6 else allpts, pitch)

    # a row whose label is not found (none printed in the region read, a band of figures; or not made out) is placed by its
    # own figures when most of them, in two columns or more, sit on one line: then a column whose figures sit on another
    # row's line has slipped against the rest (Anuario 1943 pdf 118: one column a line up)
    for r in order:
        if r in found:
            continue
        ps1 = sorted((ps[0]["y"], ps[0]["x"]) for (rr, col), (d, ps0) in places.items() if rr == r
                     for ps in [[p for p in ps0 if in_band(col, p)]] if len(ps) == 1)
        if len(ps1) < 2:
            continue
        best = max(([(y, x) for y, x in ps1 if abs(y - y0) <= NEAR * pitch] for y0, _ in ps1), key=len)
        if len(best) >= 2 and len(best) * 2 > len(ps1):
            y, x = sum(b[0] for b in best) / len(best), sum(b[1] for b in best) / len(best)
            found[r] = {"y": y - off(x, y), "x": None, "by": "figures"}
    # keep the anchors in order down the page: drop those placed by figures that break it
    for _ in range(3):
        seq = sorted(found, key=lambda r: pos[r])
        bad = [b for a, b, c in zip([None] + seq[:-1], seq, seq[1:] + [None]) if found[b].get("by") == "figures"
               and ((a and found[a]["y"] >= found[b]["y"] - pitch / 3) or (c and found[c]["y"] <= found[b]["y"] + pitch / 3))]
        for b in bad:
            found.pop(b)
    out["found"] = {r: v["y"] for r, v in found.items()}
    if len(found) < max(4, len(order) // 3):
        return out
    anchors = sorted(found, key=lambda r: pos[r])

    def at_y(r, x):
        return found[r]["y"] + off(x, found[r]["y"])
    out["y_at"], out["words"] = at_y, words         # a row's printed line at x, and the words as measured (R119: moves.page_says)

    def owner(x, y, strict=False):
        """The row whose printed lines the place is on, fitted to this column: from its label's first line down to the next
        row's label (a label that wraps, its figures on a later line). None when not sure (a row not found stands between)."""
        pred = [(r, at_y(r, x)) for r in anchors]
        above = [(i, r, py) for i, (r, py) in enumerate(pred) if py <= y + NEAR * pitch]
        if not above:
            return None
        i, r, py = max(above, key=lambda t: t[2])
        if abs(y - py) <= NEAR * pitch:
            return r
        if strict:          # another row than its own is told only by a figure on that row's line itself
            return None
        if i + 1 < len(pred):
            r2, py2 = pred[i + 1]
            if pos[r2] == pos[r] + 1 and y < py2 - NEAR * pitch and y - py <= 4 * pitch:
                return r
            return None
        return r if y - py <= 1.6 * pitch else None

    with_figs = {rr for (rr, _c) in places}
    for (r, col), (d, ps) in places.items():
        ps = [p for p in ps if in_band(col, p)]
        if not ps:
            continue
        own = [p for p in ps if owner(p["x"], p["y"]) == r]
        if own:
            p, at = own[0], r
        elif len(ps) == 1:
            p = ps[0]
            at = owner(p["x"], p["y"], strict=True)
            if at is not None and at not in with_figs:
                # a line the table holds no figure on (a heading, a label set against a group of lines: IIA pdf 370 'Indes
                # néerlandaises' centred on its three lines) is not where a slipped figure is told from
                at = None
            if at is not None and r in found and at != r:
                # clearly on the other line, by the lines' own spacing there (a brace group's lines sit closer than the page's:
                # Anuario 1923 pdf 22, 'Aragón { Zaragoza / Huesca / Teruel', 10 permille apart where the page's pitch is 12)
                ya, yr = at_y(at, p["x"]), at_y(r, p["x"])
                lp = abs(ya - yr) / max(1, abs(pos[at] - pos[r]))
                if abs(p["y"] - ya) > 0.3 * lp or abs(p["y"] - yr) < 0.7 * lp * abs(pos[at] - pos[r]):
                    at = None
        else:
            continue
        out["figs"][(r, col)] = {"digits": d, "at": at, "shift": None if at is None else pos[at] - pos[r], "x": p["x"], "y": p["y"]}
    # A row's figures are traced along their printed line: a figure a column away that sits on the same line as one placed on its
    # own row (less than a third of a line up or down) is on its own row too, however the fit puts it. A page that bends or tilts
    # under a text layer moves the far columns a line against the labels (Anuario 1923 pdf 22: 589 at the left, 578 at the right
    # of Huesca's line, Zaragoza's label 10 above); a reading that slipped some columns leaves a jump of a whole line between two.
    by_row: dict = {}
    for (r, col), f in out["figs"].items():
        by_row.setdefault(r, []).append(f)
    for r, fs in by_row.items():
        fs.sort(key=lambda f: f["x"])
        for _ in range(2):
            for seq in (fs, fs[::-1]):
                for a, b in zip(seq, seq[1:]):
                    if a["shift"] == 0 and b["shift"] != 0 and abs(b["x"] - a["x"]) <= 150 and abs(b["y"] - a["y"]) < pitch / 3:
                        b["shift"], b["at"] = 0, r
    told = [f["shift"] for f in out["figs"].values() if f["shift"] is not None]
    out["agree"] = round(sum(k == 0 for k in told) / len(told), 3) if told else None
    # what the page prints on each found row's line, in each figure column: the words in the band at the row's fitted height
    for col, mx in mids.items():
        for r in anchors:
            py = at_y(r, mx)
            ws = sorted((w for w in words if abs((w["box"][0] + w["box"][2]) / 2 - mx) <= band and abs(w["y"] - py) <= NEAR * pitch
                         and _digits(w["text"])), key=lambda w: w["box"][0])
            if ws:
                out["line"][(r, col)] = "".join(_digits(w["text"]) for w in ws)
    return out


def runs_of(m: dict, st: dict) -> list[dict]:
    """Runs of figures that sit the same k rows away from their own, k not 0: per column first, then joined across columns
    with the same shift over overlapping rows. Each: {rows, cols, shift, figs: [(row, col, digits, at)]}."""
    order = m["rows"]
    pos = {r: i for i, r in enumerate(order)}
    per_col: dict = {}
    for (r, col), f in m["figs"].items():
        per_col.setdefault(col, []).append((pos[r], r, f))
    runs = []
    for col, xs in per_col.items():
        xs.sort()
        cur = []
        for i, r, f in xs:
            k = f["shift"]
            # a run goes on while its figures sit off the same way, by the same rows or one more or less (a line the reading
            # skipped inside the run: IIA pdf 311, Brazil's figures on Chile's line and Chile's two lines down, past Peru)
            if cur and (k is None or k == 0 or k * cur[-1][2]["shift"] < 0 or abs(k - cur[-1][2]["shift"]) > 1 or i - cur[-1][0] > 2):
                if len(cur) >= 2:
                    runs.append((col, cur))
                cur = []
            if k:
                cur.append((i, r, f))
        if len(cur) >= 2:
            runs.append((col, cur))
    # join runs of several columns: same shift, overlapping rows
    joined: list[dict] = []
    for col, cur in runs:
        ks = [f["shift"] for _, _, f in cur]
        k = max(set(ks), key=ks.count)
        lo, hi = cur[0][0], cur[-1][0]
        for j in joined:
            if j["shift"] * k > 0 and not (hi < j["lo"] or lo > j["hi"]):
                j["cols"].append(col)
                j["lo"], j["hi"] = min(j["lo"], lo), max(j["hi"], hi)
                j["figs"] += [(r, col, f["digits"], f["at"]) for _, r, f in cur]
                break
        else:
            joined.append({"shift": k, "cols": [col], "lo": lo, "hi": hi, "figs": [(r, col, f["digits"], f["at"]) for _, r, f in cur]})
    for j in joined:
        ks = [pos[at] - pos[r] for r, _c, _d, at in j["figs"]]
        j["shift"] = max(set(ks), key=ks.count)
        j["rows"] = order[j["lo"]:j["hi"] + 1]
        # a run that is only one figure a column, or that moves fewer figures than MIN_FIGS, is not raised
        j["n"] = len(j["figs"])
    return [j for j in joined if abs(j["shift"]) <= MAX_SHIFT and j["n"] >= MIN_FIGS and len({r for r, *_ in j["figs"]}) >= 2]


def _other_readings(el, st: dict, run: dict, fmt) -> list[str]:
    """Kept readings of the element that hold the run's figures moved back by the shift: at each row of the run they read
    what the table has k rows on (where the page prints it)."""
    if el is None:
        return []
    from .viewer import _compare
    out = []
    k = run["shift"]
    order = list(st["rows"])
    pos = {r: i for i, r in enumerate(order)}
    rids = []
    for e in el.events():
        if e["event"] == "reading" and e["reading"] != st.get("base") and e["reading"] not in rids:
            rids.append(e["reading"])
    for rid in rids[-6:]:
        try:
            rd = el.reading(rid)
            if rd.get("kind") != "table":
                continue
            c = _compare(st, rd, fmt)
        except Exception:
            continue
        theirs = {r["id"]: r["cells"] for r in rd["rows"]}
        agree = tried = 0
        for r, col, d, at in run["figs"]:
            # the page prints the table's figure of r on row `at`; so the figure printed on r is the table's at r - k
            src = 2 * pos[r] - pos[at]
            if not 0 <= src < len(order):
                continue
            want = _fig(st["rows"][order[src]].get(col), fmt)
            orow, ocol = c["rowmap"].get(r), c["colmap"].get(col)
            got = _fig(theirs.get(orow, {}).get(ocol), fmt) if orow and ocol else None
            if want and got:
                tried += 1
                agree += got == want
        if tried >= 2 and agree >= max(2, 0.7 * tried):
            out.append(rid)
    return out


def _sums(st: dict, run: dict, fmt) -> dict:
    """The table's sums through the run's cells: how many fail as stored, and how many close once the run's figures are put on
    the rows the page prints them on (the rows they leave count as unread)."""
    from . import explain
    try:
        rels = checks.table_sums(st, fmt)
    except Exception:
        return {"fail": 0, "close": 0}
    grid = explain._grid(st, fmt)
    moved = {}
    for r, col, d, at in run["figs"]:
        moved.setdefault((r, col), None)
    for r, col, d, at in run["figs"]:
        if at:
            moved[(at, col)] = grid.get((r, col))
    cells = set(moved)
    fail = close = 0
    for rel in rels:
        for at in explain._positions(rel, st):
            t, ms = explain._cells_of(rel, at) if not rel.get("terms") else (None, [])
            through = ({t, *ms} if t else set()) & cells
            if not through:
                continue
            before = explain.gap(grid, rel, at)
            after = explain.gap(grid, rel, at, moved)
            if before is not None and abs(before) > 1e-6:
                fail += 1
                if after is not None and abs(after) <= 1e-6:
                    close += 1
    return {"fail": fail, "close": close}


def find(el, st: dict, words: list[dict] | None, fmt=None, box=None, others: bool = True, every: bool = False) -> list[dict]:
    """The slipped runs of a table (or of a reading laid out as one: {"columns", "rows": {id: cells}}), with their evidence."""
    m = measure(st, words, fmt, box)
    runs = runs_of(m, st)
    inrun = {(r, c) for run in runs for r, c, _, _ in run["figs"]}
    runcols = {c for run in runs for c in run["cols"]}
    # the figures of the columns no run touches (a reading that slipped several runs in one column, IIA pdf 236, would
    # otherwise count its own slips against itself); every figure outside the runs when every column has one
    rest = [f["shift"] for (r, c), f in m["figs"].items() if c not in runcols and f["shift"] is not None]
    if len(rest) < 10:
        rest = [f["shift"] for key, f in m["figs"].items() if key not in inrun and f["shift"] is not None]
    # how well the page places the figures outside the runs: on a page whose rough layer misplaces many figures (a junk text
    # layer, a skew no fit models) a run is noise like the rest
    m["agree_rest"] = round(sum(k == 0 for k in rest) / len(rest), 3) if rest else None
    out = []
    order = m["rows"]
    pos = {r: i for i, r in enumerate(order)}
    for run in runs:
        k = run["shift"]
        # what the page prints on the run's lines, against what the table has there
        page, same = [], 0
        for r, col, d, at in run["figs"]:
            src = 2 * pos[r] - pos[at]
            printed = m["line"].get((r, col))
            other = _fig(st["rows"][order[src]].get(col), fmt) if 0 <= src < len(order) else None
            # the figures one line away: what the page prints on this row's line is what the table holds k rows off
            same += bool(printed and other and printed == other)
            page.append({"row": r, "col": col, "table": d, "printed_on": at, "page_here": printed,
                         "table_from": order[src] if 0 <= src < len(order) else None, "moved": bool(printed and printed == other)})
        run["page"] = page
        run["moved"] = same
        run["agree"] = m.get("agree")
        run["agree_rest"] = m.get("agree_rest")
        run["placed"] = len(rest)
        run["readings"] = _other_readings(el, st, run, fmt) if others else []
        run["sums"] = _sums(st, run, fmt) if "base" in st else {"fail": 0, "close": 0}
        run["key"] = f"{run['rows'][0]}-{run['rows'][-1]}:{k:+d}"
        run["raised"] = bool(same >= MOVED * run["n"] and (m["agree_rest"] or 0) >= AGREE)
        out.append(run)
    return out if every else [r for r in out if r["raised"]]


def text(st: dict, run: dict) -> str:
    """The doubt's words: which lines, which columns, which way, and what showed it."""
    k = run["shift"]
    rows = run["rows"]
    span = rows[0] if len(rows) == 1 else f"{rows[0]}–{rows[-1]}"
    cols = ", ".join(run["cols"][:4]) + (f" and {len(run['cols']) - 4} more" if len(run["cols"]) > 4 else "")
    way = "below" if k > 0 else "above"
    lines = "one line" if abs(k) == 1 else f"{abs(k)} lines"
    ex = next((p for p in run["page"] if p["printed_on"]), None)
    said = f"slipped lines {span}, {cols}: {len(run['figs'])} figures printed {lines} {way} their own rows"
    if ex:
        said += f" ({ex['row']}'s {ex['table']} on {ex['printed_on']}'s line)"
    more = [f"on {run['moved']} lines the page prints the figure the table has {abs(k)} line{'s' if abs(k) > 1 else ''} off"]
    if run.get("readings"):
        more.append(f"reading {run['readings'][0]} has them where the page does")
    if run.get("sums", {}).get("close"):
        more.append(f"{run['sums']['close']} of {run['sums']['fail']} failing sums close once moved")
    return (said + "; " + "; ".join(more) + ". Check the print on one of these lines (dig-a crossread), then move the reader's "
            "figures (dig-a slips … --move iNNN --crop \"DPI: rNNN/col=FIG\"), reread in bands, or confirm the table as it stands")


def detail(run: dict) -> dict:
    """The doubt's fields (R114): the lines, columns and shift; per figure where the page prints it; what the page prints on each
    line of the run and which line of the table holds that figure; the other readings and the sums that agree."""
    return {"key": run["key"], "shift": run["shift"], "rows": run["rows"], "cols": run["cols"],
            "figs": [{"row": r, "col": c, "digits": d, "printed_on": at} for r, c, d, at in run["figs"]],
            "page": [p for p in run["page"] if p["page_here"]][:60], "moved": run.get("moved"), "agree_rest": run.get("agree_rest"),
            "readings": run.get("readings", []), "sums": run.get("sums")}


def moves(st: dict, det: dict) -> list[tuple[str, str, str, str, str]]:
    """The structure fix a slip doubt's fields allow: on each line of the run where the page prints the figure the table holds
    on another line (`page_here` equals that cell), that cell's value moves here, as the reader read it (nothing typed).
    Returns [(row, col, value now, value moved in, from row)]; lines the page does not confirm are left for the agent."""
    out = []
    for p in det.get("page") or []:
        r, col, src = p["row"], p["col"], p.get("table_from")
        if not (p.get("moved") and src and src in st["rows"] and r in st["rows"]):
            continue
        new = st["rows"][src].get(col) or ""
        if _digits(_KEY.sub("", new)) != (p.get("page_here") or "") or new == st["rows"][r].get(col):
            continue
        out.append((r, col, st["rows"][r].get(col) or "", new, src))
    return out


def as_table(rd: dict) -> dict:
    """A reading laid out like a table's state, to look for slips in it before it is adopted."""
    return {"columns": rd["columns"], "rows": {r["id"]: r["cells"] for r in rd["rows"]}}


def table_box(el, st: dict):
    """The region the table was read from: its base reading's box, else the latest box of any reading."""
    try:
        b = el.reading(st["base"]).get("box")
    except Exception:
        b = None
    if b:
        return b
    for e in reversed(el.events()):
        if e["event"] == "reading":
            try:
                b = el.reading(e["reading"]).get("box")
            except Exception:
                continue
            if b:
                return b
    return None


WHOLE_SHARE = 0.8        # a reading that read this share of the table's lines read the whole table: its box is the table's region


def _bx(b) -> str:
    return " ".join(f"{v:g}" for v in b)


def strips_region(el, st: dict) -> tuple:
    """(box, words) of the region the strips of a whole table cover, and which box that is:
    1. the base reading's box;
    2. else the box of a reading that read the whole table: the element's first reading (`dig-a read` was given or found the
       table's region; a typed import adopted later has no box) or one that read WHOLE_SHARE of the table's lines or more; of
       these the one that read the most lines (a later reading of a wider box got the lines the first one cut), the earliest on a tie;
    3. else the whole page (None), said as such, with the other tables of the page the strips then take in.
    Only a reread with `--box` over a part of the table (fewer lines, not the first reading) is passed over: strips cut from its
    box would leave the rest of the table out with nothing said. Not simply the latest whole reading: a `--box` over one column
    reads every line too, and the earliest on a tie keeps the table's own region."""
    try:
        b = el.reading(st["base"]).get("box")
    except Exception:          # noqa: BLE001
        b = None
    if b:
        return b, f"the region the table was read from, its base reading's box ({_bx(b)})"
    n = len(st.get("rows") or {})
    first, parts, whole = True, [], None
    for e in el.events():
        if e["event"] != "reading":
            continue
        try:
            rd = el.reading(e["reading"])
        except Exception:      # noqa: BLE001
            continue
        was_first, first = first, False
        b, got = rd.get("box"), len(rd.get("rows") or [])
        if not b:
            continue
        if was_first or (n and got >= WHOLE_SHARE * n):
            if whole is None or got > whole[1]:          # the one that read the most lines; the earliest on a tie
                whole = (rd, got, was_first)
        else:
            parts.append(f"{_bx(b)} ({got} of {n} lines)")
    if whole:
        rd, got, was_first = whole
        who = (rd.get("method") or {}).get("reader") or "a reader"
        why = ("the table's first reading, " if was_first else "") + f"it read {got} of the table's {n} lines"
        return rd["box"], (f"the table's region, the box of reading {rd['id']} by {who} ({why}: {_bx(rd['box'])}); "
                           "the base reading has none")
    words = "the whole page: no reading of this table read it whole from a region"
    if parts:
        words += f"; the boxes of rereads of a part are not used: {'; '.join(parts)}"
    try:
        from .element import all_elements
        others = [o.ref.element for o in all_elements(el.ref.slug, pages=[el.ref.page])
                  if o.ref.element != el.ref.element and o.state().get("kind") == "table"]
    except Exception:          # noqa: BLE001
        others = []
    if others:
        words += (f". This page holds other tables too ({', '.join(others)}): the strips take them in. Give the table's region: "
                  f"dig-a reread {el.ref} --bands N --box X0 Y0 X1 Y1")
    return None, words


def of_element(el, st: dict | None = None, reading: str | None = None, others: bool = True) -> list[dict]:
    """The slipped runs of an element's table as it stands (or of one of its readings), looked for on its page."""
    st = st or el.state()
    fmt = numfmt.of(el.ref.slug, el.ref)
    words = pdf.page_words(el.ref.slug, el.ref.page)
    if reading:
        rd = el.reading(reading)
        return find(el, as_table(rd), words, fmt, rd.get("box") or table_box(el, st), others=False)
    return find(el, st, words, fmt, table_box(el, st), others=others)


# ---- a diagnosis: what an agent judged wrong in a reading, as fields dig-a checks (R115) ---------------------------------------

KINDS = {
    # kind: (what it says, why code, what of the table it is about)
    "shift": ("the figures of these lines are printed --shift lines on", "slipped-lines", "cells"),
    "merged": ("printed lines the reader made one", "slipped-lines", "rows"),
    "split-line": ("one printed line the reader made two", "slipped-lines", "rows"),
    "lost": ("figures printed on these lines the reader left out", "slipped-lines", "cells"),
    "missing-rows": ("printed lines the reading does not have (next to these)", "shape", "rows"),
    "extra-rows": ("lines the reading has that the print does not (a line twice, made up)", "shape", "rows"),
    "cut": ("the region read cut off printed lines or columns at its edge (a clipped edge)", "shape", "rows"),
    "lost-column": ("a printed column the reading does not have", "shape", "cols"),
    "extra-column": ("a column the reading has that the print does not", "shape", "cols"),
    "split-column": ("one printed column read as two, or two as one (a wrong column split)", "shape", "cols"),
    "misplaced-column": ("figures in another column than the one they are printed in", "misplaced", "cells"),
    "header-as-data": ("lines of the column heads taken as data, or data taken as heads", "shape", "rows"),
    "labels": ("labels read otherwise or set on other lines than printed (a year, a heading, a total line)", "shape", "rows"),
    "marks": ("keys, marks, dots, dashes or separators written otherwise than printed (a key run into a figure, dots left blank)", "misread", "cells"),
    "misread": ("figures or words read otherwise than printed", "misread", "cells"),
}
# a cell named and the figure seen there: the figure may be quoted ('2 811'), or printed with thousands spaces, its digit groups
# after the first taken with it until the next cell named
_CROPFIG = re.compile(r"(r\d{3,})/([\w.-]+)=(?:'([^']*)'|\"([^\"]*)\"|(\S+(?:\s+(?:\d[\d.,]*\d|\d)(?![\w/=]))*))")


def crop_figs(crop: str) -> list[tuple[str, str, str]]:
    """The cells a --crop names and what was seen in each, [(row, col, figure)]: 'DPI: r012/c03=2 811 r013/c03=5'."""
    return [(r, c, (q1 or q2 or bare).strip()) for r, c, q1, q2, bare in _CROPFIG.findall(crop or "")]
_ROWCOUNT = re.compile(r"\b(\d+)\s+(?:lines|rows)\b")


def diagnosis(el, st: dict, kind: str, rows: list[str], cols: list[str], shift: int | None, fmt=None, issue: str | None = None,
              crop: str | None = None, relation: str | None = None, reading: str | None = None, seen: str | None = None) -> dict:
    """What an agent judged wrong in a reading (R115), as fields, each piece of evidence checked where dig-a can check it; raises
    DigaError, with the numbers, when one says otherwise. `kind` from KINDS; `rows`, `cols` where (a column the reading lost has
    no id: its printed name). Evidence, one at least, every one checked for every kind:

    - `issue`: a doubt with fields on these lines or columns (a check's, a disagreement, another diagnosis);
    - `crop` 'DPI: rNNN/col=FIG …': what the print shows in named cells. A shift: each is the reader's figure the shift puts there.
      Any other kind: at least one named cell differs from what the table holds there (else the crop shows the table right); lost:
      the figure is nowhere on its line in the table; misplaced-column: it is on its line, in another column;
    - `relation`: a sum over cells. With a shift or named crop figures it must close with them in place and not as the table stands;
      otherwise it must fail as the table stands (the fault shows in the arithmetic);
    - `reading`: another kept reading that differs from the table where the diagnosis says: a shift's figures where the shift puts
      them; for missing, extra or cut lines more or fewer lines, for a lost or extra column more or fewer columns, else other
      values in these cells."""
    from . import facts
    if kind not in KINDS:
        raise lib.DigaError(f"--kind {kind}: one of {', '.join(KINDS)}")
    if not (issue or crop or relation or reading):
        raise lib.DigaError("a diagnosis says what showed it: --from-issue iNNN (a doubt with fields), --crop \"DPI: rNNN/col=FIG …\", "
                             "--sum \"RELATION\", or --from-reading RID")
    if kind == "shift" and not shift:
        raise lib.DigaError("a shift says how many lines: --shift +1 (printed a line lower than the reading has them) or -1")
    if not (rows or cols):
        raise lib.DigaError("say where: --rows rA..rB and/or --cols C[,C]")
    order = list(st["rows"])
    pos = {r: i for i, r in enumerate(order)}
    colids = [c["id"] for c in st["columns"]]
    k = shift or 0
    moved = {}          # a shift: the cells as the print has them, on line r+k the reading's figure of line r
    if kind == "shift":
        for r in rows:
            j = pos[r] + k
            if 0 <= j < len(order):
                for c in cols:
                    moved[(order[j], c)] = st["rows"][r].get(c) or ""
    ev, checked = {}, []
    named = []
    shows = set()       # the cells the evidence itself shows wrong: what the diagnosis covers when it is answered (judge c355)
    if crop:
        m = re.match(r"\s*(\d+)\s*:\s*(.*)", crop)
        named = crop_figs(crop)
        if not m or not named:
            raise lib.DigaError(f"--crop '{crop}': 'DPI: rNNN/col=FIG …', what you saw printed in named cells (R114: only a figure named counts)")
        for r, c, fig in named:
            if r not in st["rows"]:
                raise lib.DigaError(f"--crop: {el.ref} has no row {r}")
        if kind == "shift":
            bad = [f"{r}/{c}: you saw {fig}, the shift puts {moved[(r, c)] or 'nothing'} there" for r, c, fig in named
                   if (r, c) in moved and _digits(moved[(r, c)]) != _digits(fig)]
            if bad:
                raise lib.DigaError("--crop does not bear out the shift: " + "; ".join(bad))
            said = "where the shift puts them"
        else:
            now = lambda r, c: st["rows"][r].get(c) if c in colids else None
            differ = [(r, c, f) for r, c, f in named if _digits(now(r, c) or "") != _digits(f) or (not _digits(f) and (now(r, c) or "") != f)]
            if not differ:
                raise lib.DigaError(f"--crop: every cell you name holds what you saw ({', '.join(f'{r}/{c}={f}' for r, c, f in named)}): it "
                                     f"shows the table right there, not a {kind}")
            if kind == "lost":
                there = [f"{r}/{c}={f}" for r, c, f in named if any(_digits(v or "") == _digits(f) for v in st["rows"][r].values())]
                if there:
                    raise lib.DigaError(f"--crop: {', '.join(there)} is on its line in the table already: not lost (misplaced-column?)")
            if kind == "misplaced-column":
                nowhere = [f"{r}/{c}={f}" for r, c, f in named
                           if not any(_digits(v or "") == _digits(f) for cc, v in st["rows"][r].items() if cc != c)]
                if nowhere:
                    raise lib.DigaError(f"--crop: {', '.join(nowhere)} is in no other column of its line: not misplaced (misread or lost?)")
            said = f"{len(differ)} differ from the table"
            shows |= {(r, c) for r, c, _f in differ}
        ev["crop"] = {"dpi": int(m.group(1)), "saw": {f"{r}/{c}": f for r, c, f in named}, "text": m.group(2)[:140]}
        checked.append(f"crop at {m.group(1)} dpi: {len(named)} cells named, {said}")
    if relation:
        over = dict(moved) or {(r, c): f for r, c, f in named if c in colids}
        if over:
            try:
                after = facts.relation(el, st, relation, overrides=over)
            except lib.DigaError as e:
                raise lib.DigaError(f"--sum '{relation}' does not close with {'the figures moved' if moved else 'the figures you saw'}: {e}")
            try:
                facts.relation(el, st, relation)
                closes_now = True
            except lib.DigaError:
                closes_now = False
            if closes_now:
                raise lib.DigaError(f"--sum '{relation}' closes as the table stands too: it shows nothing about the {kind}")
            ev["sum"] = {"relation": relation, "reduced": after.get("reduced")}
            checked.append(f"the sum {relation} closes only with {'the figures moved' if moved else 'the figures seen'}")
        else:
            try:
                facts.relation(el, st, relation)
                raise lib.DigaError(f"--sum '{relation}' closes as the table stands: it shows nothing wrong")
            except lib.DigaError as e:
                if "closes as the table stands" in str(e):
                    raise
            ev["sum"] = {"relation": relation, "fails": True}
            checked.append(f"the sum {relation} fails as the table stands")
    if reading:
        from .viewer import _compare
        rd = el.reading(reading)
        c = _compare(st, rd, fmt)
        theirs = {x["id"]: x["cells"] for x in rd["rows"]}
        if kind == "shift":
            agree = tried = 0
            for (r, col), v in moved.items():
                orow, ocol = c["rowmap"].get(r), c["colmap"].get(col)
                got = theirs.get(orow, {}).get(ocol) if orow and ocol else None
                if got is not None and _digits(v):
                    tried += 1
                    agree += _digits(got) == _digits(v)
            if tried < 2 or agree < 0.6 * tried:
                raise lib.DigaError(f"--from-reading {reading}: it has the shifted figures on {agree} of {tried} cells: it does not show this shift")
            checked.append(f"reading {reading} has {agree} of {tried} figures where the shift puts them")
        elif kind in ("missing-rows", "cut", "extra-rows", "merged", "split-line"):
            more = len(rd["rows"]) - len(st["rows"])
            want = {"missing-rows": more > 0, "cut": more > 0, "merged": more > 0, "extra-rows": more < 0, "split-line": more < 0}[kind]
            if not want:
                raise lib.DigaError(f"--from-reading {reading}: it has {len(rd['rows'])} lines, the table {len(st['rows'])}: that is no {kind}")
            checked.append(f"reading {reading} has {len(rd['rows'])} lines, the table {len(st['rows'])}")
        elif kind in ("lost-column", "extra-column", "split-column"):
            more = len(rd["columns"]) - len(st["columns"])
            if (kind == "lost-column" and more <= 0) or (kind == "extra-column" and more >= 0) or (kind == "split-column" and more == 0):
                raise lib.DigaError(f"--from-reading {reading}: it has {len(rd['columns'])} columns, the table {len(st['columns'])}: that is no {kind}")
            checked.append(f"reading {reading} has {len(rd['columns'])} columns, the table {len(st['columns'])}")
        else:
            diff = [d for d in c["diffs"] if (not rows or d["row"] in rows) and (not cols or d["col"] in cols)]
            if not diff:
                raise lib.DigaError(f"--from-reading {reading}: it reads these cells as the table does: it shows no {kind} here")
            checked.append(f"reading {reading} differs on {len(diff)} of these cells")
            shows |= {(d["row"], d["col"]) for d in diff}
        ev["reading"] = reading
    if issue:
        iss = st["issues"].get(issue)
        if not iss or not fields_of(iss):
            raise lib.DigaError(f"--from-issue {issue}: no doubt with fields of that id on {el.ref} (a check's doubt, a disagreement, a doubt "
                                 f"recorded with --relation/--crop/--same/--read)")
        d = iss.get("detail") or {}
        where_rows = set(d.get("rows") or ([iss["row"]] if iss.get("row") else []))
        where_cols = set(d.get("cols") or ([iss["col"]] if iss.get("col") else []))
        if (rows and where_rows and not where_rows & set(rows)) or (cols and where_cols and not where_cols & set(cols)) or \
                (kind == "shift" and str(iss.get("found_by", "")).endswith(":slip") and (d.get("shift") or 0) * k <= 0):
            raise lib.DigaError(f"--from-issue {issue} is about {', '.join(sorted(where_rows)) or 'the table'} "
                                 f"({', '.join(sorted(where_cols)) or 'every column'}): not these lines, columns or way")
        ev["issue"] = issue
        checked.append(f"{issue} ({iss.get('found_by')}) is about these lines")
    # R119: a diagnosis over many lines is shown in more than one place (moves.spread): the lines its checked evidence speaks for
    whole = bool(reading) and kind in ("missing-rows", "cut", "extra-rows", "merged", "split-line", "lost-column", "extra-column", "split-column")
    run = rows or ([r for r in order if any((st["rows"][r].get(c) or "").strip() for c in cols if c in colids)]
                   if KINDS[kind][2] == "cols" else [])
    if run and not whole:
        from . import moves as M
        lines = {r for r, _c in shows} | ({r for r, _c, _f in named} if kind == "shift" else set())
        if reading and kind == "shift":         # another reading holds the shifted figures where the shift puts them (checked above)
            lines |= {r for (r, _c) in moved}
        if relation and (moved or named):
            lines |= set(re.findall(r"r\d{3,}", relation)) & ({r for (r, _c) in moved} | {r for r, _c, _f in named})
        if issue:
            d_ = (st["issues"].get(issue) or {}).get("detail") or {}
            lines |= {f["row"] for f in d_.get("figs") or []} | ({st["issues"][issue]["row"]} if st["issues"][issue].get("row") else set())
        why = M.spread(lines, run, order, sum_ok=kind == "shift")
        if why:
            raise lib.DigaError(f"--kind {kind} over {why}".replace("REF/", f"{el.ref}/"))
    has = {f"{r}/{c}": st["rows"][r].get(c) or "" for r in rows for c in cols if r in st["rows"] and c in colids}
    return {"key": f"{(rows or ['-'])[0]}-{(rows or ['-'])[-1]}:{kind}" + (f":{k:+d}" if kind == "shift" else "") + f":{','.join(cols)}:agent",
            "kind": kind, "says": KINDS[kind][0], "shift": k if kind == "shift" else None, "rows": rows, "cols": cols, "has": has,
            "shows": sorted(f"{r}/{c}" for r, c in shows) if kind != "shift" else None,
            "evidence": ev, "checked": checked, "moves": [{"row": r, "col": col, "to": v} for (r, col), v in moved.items()],
            "seen": (seen or "")[:140] or None}


def fields_of(iss: dict) -> bool:
    """A doubt that says what it rests on as fields (R114): a check's or a comparison's (its detail), a diagnosis, or one recorded
    with --relation, --crop, --same, --read or --candidates. A doubt in words only is not."""
    fb = str(iss.get("found_by", ""))
    if fb.startswith(("check:", "disagreement:", "identity", "adopt:", "batch:")) or fb.endswith((":slip", ":diagnosis")):
        return True
    return bool((iss.get("fact") or {}).get("evidence"))


def check_move(el, st: dict, todo: list[tuple], crop: str | None = None, relation: str | None = None) -> dict:
    """What lets figures be moved (R115, judge 59b1): the print seen on a line of the run, a crop naming a figure there, the
    figure the move puts on that line; or a sum over cells that closes only once they are moved. A crop that names another figure
    refuses the move (a correct table the check misread: Anuario 1923 pdf 22's brace group). Returns the evidence as fields."""
    from . import facts
    target = {(r, c): new for r, c, _now, new, _src in todo}
    if crop:
        m = re.match(r"\s*(\d+)\s*:\s*(.*)", crop)
        named = crop_figs(crop)
        on = [(r, c, f) for r, c, f in named if (r, c) in target]
        if not m or not on:
            raise lib.DigaError(f"--crop '{crop}': name a figure you saw printed on a line the move changes (\"DPI: rNNN/col=FIG\"; it "
                                 f"changes {', '.join(f'{r}/{c}' for r, c in list(target)[:6])})")
        bad = [f"{r}/{c}: you saw {f}, the move would put {target[(r, c)]}" for r, c, f in on if _digits(f) != _digits(target[(r, c)])]
        if bad:
            raise lib.DigaError("the print you saw does not bear out the move: " + "; ".join(bad) +
                                 ". Not moved: the table may be right where the check saw a slip; confirm it (dig-a confirm … --issue iNNN "
                                 "--outcome \"not an error\" --why false-alarm --seen \"…\")")
        return {"crop": {"dpi": int(m.group(1)), "saw": {f"{r}/{c}": f for r, c, f in on}}}
    if relation:
        overrides = {(r, c): new for (r, c), new in target.items()}
        try:
            facts.relation(el, st, relation, overrides=overrides)
        except lib.DigaError as e:
            raise lib.DigaError(f"--sum '{relation}' does not close with the figures moved: {e}")
        try:
            facts.relation(el, st, relation)
        except lib.DigaError:
            return {"sum": relation}
        raise lib.DigaError(f"--sum '{relation}' closes as the table stands too: it shows nothing about the move")
    raise lib.DigaError("check the print before moving: --crop \"DPI: rNNN/col=FIG\" naming a figure you saw on a line of the run "
                         "(dig-a crossread or dig-a view that line first), or --sum \"RELATION\" that closes only once moved")


def answered(el, st: dict, answers: list[str] | None, what: str, rid: str | None = None) -> list[dict]:
    """R115: replacing a table's reading (adopt, an import or reread adopted over it) or correcting many of its cells at once names
    what it answers: a recorded diagnosis (dig-a diagnose), or any doubt that says what it rests on as fields (a check's, a
    disagreement, one recorded with --relation/--crop/--same/--read; fields_of). Refused without one, except for the maintainer
    (DIGA_MAINTAINER). A diagnosis whose evidence is `rid`, the very reading being adopted, answers nothing (judge c355: circular).
    Returns those doubts."""
    import os
    if not answers:
        if os.environ.get("DIGA_MAINTAINER") and not os.environ.get("DIGA_RUN"):
            return []
        raise lib.DigaError(f"missing: --answers (e.g. --answers i004): {what} replaces what the reader read on {el.ref}: say what it answers: a doubt with fields "
                             f"(dig-a issues {el.ref}), or your diagnosis, recorded first: dig-a diagnose {el.ref} --kind "
                             f"{'|'.join(KINDS)} --rows … --cols … with --crop, --sum, --from-issue or --from-reading. Why a reading is "
                             f"judged wrong is a record, not a sentence (R115)")
    out = []
    for a in answers:
        iss = st["issues"].get(a)
        if not iss or not fields_of(iss):
            raise lib.DigaError(f"--answers {a}: no doubt with fields of that id on {el.ref} (a diagnosis, a check's doubt, a disagreement, "
                                 f"or one recorded with --relation/--crop/--same/--read: dig-a issues {el.ref})")
        evid = (iss.get("detail") or {}).get("evidence") or {}
        if rid and evid.get("reading") == rid:
            raise lib.DigaError(f"--answers {a}: its evidence is reading {rid}, the one being adopted: a reading is no evidence for "
                                 f"itself. Show the fault another way (a crop naming what is printed, a sum, another reading)")
        out.append(iss)
    return out


def covered(issues: list[dict], st: dict | None = None) -> set:
    """The cells (row, col) the doubts answered speak for (judge c355: no wider than the evidence): a shift's lines x columns and
    the cells its figures move to; any other diagnosis the cells its evidence shows (the crop's named cells that differ, the
    cells where an independent reading differs); a run of check:slip its figures; any other doubt its own cell (a doubt on a
    line or a column: that line or column)."""
    out = set()
    allrows = list((st or {}).get("rows") or [])
    allcols = [c["id"] for c in (st or {}).get("columns") or []]
    for iss in issues:
        d = iss.get("detail") or {}
        if d.get("kind") == "shift":
            for r in d.get("rows") or []:
                for c in d.get("cols") or []:
                    out.add((r, c))
            for m in d.get("moves") or []:
                out.add((m["row"], m["col"]))
            continue
        if d.get("kind") in KINDS:
            out |= {tuple(x.split("/", 1)) for x in d.get("shows") or []}
            continue
        if d.get("figs"):
            for f in d["figs"]:
                out.add((f["row"], f["col"]))
                if f.get("printed_on"):
                    out.add((f["printed_on"], f["col"]))
            continue
        if iss.get("row") and iss.get("col"):
            out.add((iss["row"], iss["col"]))
        elif iss.get("row"):
            out |= {(iss["row"], c) for c in allcols}
        elif iss.get("col"):
            out |= {(r, iss["col"]) for r in allrows}
    return out
