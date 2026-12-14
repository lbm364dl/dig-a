"""Coverage by place: every printed line is held by the part that stands where it is printed (docs/coverage.md).

The page's words (as read on the scan, else the rough layer) say what is printed and where. Each is held by a unit of a part (a text's
printed line, a table's cell, a recorded header cell) whose place holds the word and whose text spells it. A word no unit at its
place holds is not held there, however often the same words are printed elsewhere on the page.

A unit's place, from the tightest known:
  own      its own box (a cell as pinned or boxed by hand, a text row's lines as placed, a header cell's box);
  region   no box of its own, but its part was read from a known region (the reading's box, or the column it was cut from);
  none     no place known (and the part of a placed unit's text that no word at its place spells): it may hold any line piece that
           spells it, words in order. That is said ("by text only, place unknown"): a weaker statement, nothing better being known.
A picture holds the print inside its box without typing it (a figure's box, a ▣ cell, a boxed ▣ inside a text). Footnote keys a
reading set aside are held by text, also when the OCR ran them into the figure.

Words not held at their place form runs along their printed line (held words end a run). A run of two real words is reported:
  nothing    no unit of the page spells it;
  elsewhere  units placed elsewhere spell it: no part holds it where it is printed;
  misboxed   its words are a table's (its head, or one row's cells) boxed away from their print: that table's placement fault (R118);
  misplaced  a unit that spells it stands on print another unit holds too: two parts claim one printing, this one has none (a place
             to check, the content is there).
Tools state facts; the hand-in gate (harness.verify, `refused`) decides what it refuses.
"""
from __future__ import annotations

import collections
import difflib
import re
import statistics

from . import lib, numfmt, pdf, pin, refresh
from .element import Element, all_elements

GENERIC_COL = re.compile(r"(c\d+|label|text|col\d*|unnamed.*)", re.I)     # a column name dig-a made up holds nothing printed
NEAR = 0.72          # a misread word is near enough to a held word (difflib ratio): the rough layer misspells
SURE = 0.8           # an OCR word every engine read with less confidence than this is not taken as printed (measured: garbles 0.4-0.75, print 0.85+)
WIDE = 3.0           # a printed letter is about as wide as half to one and a half line heights; a box three times wider per letter is no reading
FEW = 8              # a cell or head of at most this many words is a place for one word misread (one_off); a long text is not
INSIDE = 0.5         # share of a word's box that must lie in a unit's place (its box widened by half a line) for the unit to hold it


LIGATURES = str.maketrans({"œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE"})     # unicode does not decompose them; the OCR reads them apart


def fold(t: str) -> str:
    """Letters and digits, lower case, ligatures written out (Œ = OE: Tableau pdf 159 '34.—ŒUFS' read 'OEUFS'), with the letters a figure
    is misread as made figures (o = 0, l i = 1: old-style figures)."""
    return pin.shape(str(t or "").translate(LIGATURES))


def _meaningful(f: str) -> bool:
    """A word a reader could hold: two letters or digits at least, not one character repeated ('1111', '———' read as figures)."""
    return len(f) >= 2 and len(set(f)) > 1


def _real(fs: list[str]) -> bool:
    """A run worth reporting: two meaningful words, one a word of three letters or a figure of three digits."""
    m = [f for f in fs if _meaningful(f)]
    return len(m) >= 2 and any(len(f) >= 3 for f in m)


# ---- the printed lines -----------------------------------------------------------------------------------------------------

def rough(slug: str, page: int, run_ocr: bool = False) -> tuple[list[dict], dict] | None:
    """The words printed on the page, as tokens {text, f, box, y}, in the frame the parts' places are measured in: the word boxes read
    on the scan (`dig-a ocr`, what pin and lines place by) when the page has them, else the rough layer (the PDF's text layer, or the
    local OCR; a text layer is a machine's guess laid over the scan and can stand lines off). A piece read as several words is cut
    into them, each its share of the piece's width. `y` is the height with the scan's tilt taken out. With the words set aside, by why
    (`_once`)."""
    from . import words as W
    toks = W.tokens(slug, page)
    if toks:
        sk = W.skew(slug, page)
        ws = [{"text": t["text"], "box": list(t["box"]), "y": (t["box"][1] + t["box"][3]) / 2 - sk * (t["box"][0] + t["box"][2]) / 2,
               "conf": t.get("conf")} for t in toks if str(t.get("text") or "").strip()]
    else:
        s = lib.source(slug)
        if (not s["text_layer"] or s.get("rough_layer") == "ocr") and page not in pdf.ocr_have(slug):
            if not run_ocr:
                return None
            pdf.ocr_run(slug, [page])
        ws = pdf.page_words(slug, page)
        if ws is None:
            return None
    out = []
    for w in ws:
        parts = [p for p in re.split(r"\s+", str(w["text"] or "")) if p]
        if not parts or not w.get("box"):
            continue
        b, n = w["box"], sum(len(p) for p in parts) + len(parts) - 1
        at = 0
        for p in parts:
            x0 = b[0] + (b[2] - b[0]) * at / max(1, n)
            at += len(p)
            x1 = b[0] + (b[2] - b[0]) * at / max(1, n)
            at += 1
            out.append({"text": p, "f": fold(p), "box": [x0, b[1], x1, b[3]], "y": w.get("y", (b[1] + b[3]) / 2), "conf": w.get("conf")})
    return _once(out)


def _once(toks: list[dict]) -> tuple[list[dict], dict]:
    """One token per printed word: where two engines read the same word (boxes over each other) and spelt it differently, the first
    stands and the others are kept as its alternatives (`alts`, folded): the word is held when any reading of it is. Returns the words
    and the count of those set aside, by why: {unsure, upright, summed}."""
    kept: list[dict] = []
    bands: dict[int, list[tuple[int, dict]]] = {}
    step = 20.0
    for t in toks:
        b = t["box"]
        by = t["y"]
        bh = b[3] - b[1]
        bw = b[2] - b[0]
        r = int(max(1.0, bh) // step) + 1
        bi = int(by // step)
        best_idx = None
        twin = None
        seen_ids = set()
        for bk in range(bi - r, bi + r + 1):
            for idx, k in bands.get(bk, ()):
                if idx in seen_ids or (best_idx is not None and idx > best_idx):
                    continue
                seen_ids.add(idx)
                kb = k["box"]
                over = min(b[2], kb[2]) - max(b[0], kb[0])
                if over >= 0.6 * max(1e-6, min(bw, kb[2] - kb[0])) and abs(k["y"] - by) < 0.5 * max(1.0, bh, kb[3] - kb[1]):
                    best_idx, twin = idx, k
        if twin is None:
            idx = len(kept)
            rec = {**t, "alts": [t["f"]]}
            kept.append(rec)
            lo = int((by - max(1.0, bh)) // step)
            hi = int((by + max(1.0, bh)) // step)
            for bk in range(lo, hi + 1):
                bands.setdefault(bk, []).append((idx, rec))
        else:
            if t["f"] not in twin["alts"]:
                twin["alts"].append(t["f"])
            if t.get("conf") is not None and (twin.get("conf") is None or t["conf"] > twin["conf"]):
                twin["conf"] = t["conf"]
    # a word every engine that read it doubts says nothing about what is printed there (a smudge, a rule, show-through), nor does a
    # "word" that is no reading of the print (_summed): it is neither held nor unheld
    aside = {"unsure": 0, "upright": 0, "summed": 0}
    out = []
    for k in kept:
        why = "unsure" if k.get("conf") is not None and k["conf"] < SURE else _summed(k)
        if why:
            aside[why] += 1
        else:
            out.append(k)
    return out, aside


def _summed(t: dict) -> str | None:
    """Why the word is no reading of the print, or None: 'summed', a box that would hold several times its letters (small print the
    OCR summed up); 'upright', a word of three letters or more standing taller than wide (print across the grain, a column head set
    upright: the OCR reads it as letters across)."""
    b, n = t["box"], len(t["f"])
    if n < 3 or b[3] <= b[1]:
        return None
    if (b[2] - b[0]) > WIDE * n * (b[3] - b[1]):
        return "summed"
    return "upright" if (b[3] - b[1]) > (b[2] - b[0]) else None


def printed_lines(toks: list[dict]) -> tuple[list[list[dict]], float]:
    """Tokens grouped into printed lines by their height (tilt taken out), left to right; and the page's line height."""
    hs = [t["box"][3] - t["box"][1] for t in toks if t["box"][3] > t["box"][1]]
    H = statistics.median(hs) if hs else 10.0
    lines: list[list[dict]] = []
    for t in sorted(toks, key=lambda t: (t["y"], t["box"][0])):
        if lines and abs(t["y"] - lines[-1][0]["y"]) < max(0.6 * H, 2.0):
            lines[-1].append(t)
        else:
            lines.append([t])
    return [sorted(ln, key=lambda t: t["box"][0]) for ln in lines], H


# ---- the holders -----------------------------------------------------------------------------------------------------------

def _region(el: Element, st: dict):
    """Where the part was read from, when a reading says: its own read box, else the region it was cut from."""
    from . import viewer
    b, _ = viewer.region(el, st)
    if b:
        return list(b)
    par = viewer._parent(el)
    b = viewer._any_box(par) if par else None
    return list(b) if b else None


def holders(slug: str, page: int, ignore=()) -> dict:
    """{parts: [ref], not_counted: [ref], units: [{ref, row, col, text, f, boxes, bound, kind}], pictures: [{ref, box}], keys: [{ref, f}]}.
    kind: cell (a table's cell), header (a recorded header cell), line (a text's row, a one-column table's row: placed by its printed
    lines, or its block), column (a column's name).
    `ignore`: element names left out (to ask what the page would say without them)."""
    from . import items as I, witness
    units, pictures, keys, parts, rough_, seen = [], [], [], [], [], []
    for el in all_elements(slug, pages=[page]):
        if el.ref.element in ignore:
            continue
        st = el.state()
        if not st.get("base"):
            continue
        if I.working(el, st):          # the rough layer copied, a scratch read: a copy would always "hold" the rough layer
            rough_.append(str(el.ref))
            continue
        parts.append(str(el.ref))
        ref = str(el.ref)
        bound = _region(el, st)
        if st["kind"] == "figure" and (st.get("figure") or {}).get("box"):
            pictures.append({"ref": ref, "box": list(st["figure"]["box"])})
        try:
            us = witness._units(el, st)
        except Exception:          # noqa: BLE001  (a part that cannot be placed holds by its region or its text)
            us = [{"row": r, "col": c, "text": str(v), "boxes": []} for r, cs in st["rows"].items() for c, v in cs.items() if str(v or "").strip()]
        kind = "line" if st["kind"] == "text" or len(st["columns"]) == 1 else "cell"      # as witness._units places them
        for u in us:
            if "▣" in u["text"] and u["boxes"]:
                pictures += [{"ref": f"{ref}/{u['row']}/{u['col']}", "box": list(b)} for b in u["boxes"]]
            units.append({"ref": ref, "row": u["row"], "col": u["col"], "text": u["text"], "f": fold(u["text"]),
                          "boxes": [list(b) for b in u["boxes"] if b], "bound": bound, "kind": kind})
        for (r, c), h in pin.agent_boxes(el, st).items():          # ▣ inside a text, boxed (pin --from-file "figures")
            pictures += [{"ref": f"{ref}/{r}/{c}", "box": list(b)} for b in h.get("figures") or [] if b]
        side = pin.load(el, st) if st["kind"] == "table" and pin.sidecar_path(el).exists() else None
        side_head = [h for h in (side or {}).get("header") or [] if h.get("box")] if side and not side["stale"] else []
        for lab in (side or {}).get("labels") or [] if side and not side["stale"] else []:
            units.append({"ref": ref, "row": lab["row"], "col": pin.LABEL_KEY + lab["gather"], "text": lab["text"], "f": fold(lab["text"]),
                          "boxes": [list(lab["box"])] if lab.get("box") else [], "bound": bound, "kind": "label"})
        settled = {(i.get("detail") or {}).get("key") for i in st["issues"].values()
                   if i.get("found_by") == "check:unclaimed" and not i["open"] and i.get("outcome") != "closes now"}
        for ln in (side or {}).get("unclaimed", {}).get("lines") or [] if side and not side["stale"] else []:
            if not ln.get("weak") and ln.get("boxes") and ln.get("key") not in settled:
                seen.append({"ref": ref, "text": ln["text"], "y": ln["y"], "boxes": sorted({tuple(b) for b in ln["boxes"]})})
        boxed = {fold(h["text"]) for h in side_head}
        for h in side_head:
            units.append({"ref": ref, "row": "header", "col": ",".join(map(str, h.get("cols") or [])), "text": h["text"], "f": fold(h["text"]),
                          "boxes": [list(h["box"])], "bound": bound, "kind": "header"})
        for h in st.get("header") or []:      # recorded after the reading, often from the print above its box: no region bounds it
            t = str(h.get("text") or "")
            if not fold(t) or (fold(t) in boxed and not h.get("box")):
                continue
            units.append({"ref": ref, "row": "header", "col": ",".join(map(str, h.get("cols") or [])), "text": t, "f": fold(t),
                          "boxes": [list(h["box"])] if h.get("box") else [], "bound": None, "kind": "header"})
        for c in st["columns"]:        # a column's name is the printed head when no header is recorded (old tables)
            name = str(c.get("name") or "").strip()
            if name and not GENERIC_COL.fullmatch(name) and not st.get("header"):
                units.append({"ref": ref, "row": "column", "col": c["id"], "text": name, "f": fold(name), "boxes": [], "bound": None, "kind": "column"})
        for e in el.events():
            if e["event"] == "reading":
                for marks in (el.reading(e["reading"])["method"].get("footnote_keys_moved_out") or {}).values():
                    keys += [{"ref": ref, "f": fold(k)} for k in marks.values() if fold(k)]
        try:          # c039: keys set with `dig-a key` (key_edits) are set aside too, not only those of a reading
            keys += [{"ref": ref, "f": fold(k)} for k in el.keys(st).values() if fold(k)]
        except Exception:          # noqa: BLE001
            pass
    return {"parts": parts, "not_counted": rough_, "units": [u for u in units if u["f"]], "pictures": pictures, "keys": keys, "pin_lines": seen}


# ---- spelling --------------------------------------------------------------------------------------------------------------

def spells(f: str, F: str, slack: int = 2) -> bool:
    """A unit's folded text F spells the printed word f, the rough layer's slips allowed: the word in it; a footnote key the rough
    layer ran into the next word ('31939.' for '3) 1939.'); a word misread by a letter or two: most of its letters, in order, where it
    stands in F (`slack`: how many letters of F may lie between, for a line whose words the OCR dropped or ran together)."""
    if not f or f in F:
        return True
    if len(f) >= 4 and f[0].isdigit() and any(f[k:] in F for k in (1, 2) if f[k:k + 1].isdigit()):
        return True
    if len(f) >= 4:
        m = difflib.SequenceMatcher(None, f, F, autojunk=False).find_longest_match(0, len(f), 0, len(F))
        if m.size < 3:
            return False
        lo = max(0, m.b - m.a - slack)
        win = F[lo:m.b - m.a + len(f) + slack]
        got = sum(b.size for b in difflib.SequenceMatcher(None, f, win, autojunk=False).get_matching_blocks())
        return got >= NEAR * len(f)
    return False


def one_off(f: str, text: str) -> str | None:
    """The word of a unit's text (folded) the printed word f misreads by one character, or None: the same length, three characters
    or more, one character other; a figure only for a figure: a digit for a digit, any digit (fold reads a word's o and l as 0 and 1,
    so a word is not asked letter by letter: 'not.' is 'n0t' for 'net') (tabgencom-fr-1928-p1
    p81 '431 431' read for the cells 434 | 434, p216 'au brat.' for the head 'au brut.'). Asked only where a table's cell or a header
    cell stands (its own box): `spells` takes a word under 4 characters only as itself and one of 4 only with 3 letters in a row, so
    the misread short word at its own place was listed as print nobody holds. Shorter words and the other units are left out, by
    measure: a two-digit figure is one digit off one in five others ('18' and '19'), and a text row's block, or a cell of a long text,
    covers print it does not hold (indisch-verslag-1940 p87: 141 figures of the table under its head paragraph were taken, '40' for
    'n0', '18' for '1s'; a note cell boxed over the whole page took '1969' for its '1939'). The caller asks it of a cell or header
    cell of FEW words at most."""
    if len(f) < 3:
        return None
    figure = f.isdigit()
    for w in (fold(x) for x in re.split(r"[\s|/—–_()-]+", str(text or ""))):
        if len(w) != len(f) or w == f or w.isdigit() != figure:
            continue
        d = [(a, b) for a, b in zip(f, w) if a != b]
        if len(d) == 1:
            return w
    return None


MARK = re.compile(r"[*†‡§¶#⁰¹²³⁴⁵⁶⁷⁸⁹]")


class _Bag:
    """The words of a set of units, for asking whether any of them spells a printed word (no place asked)."""

    def __init__(self, us: list[dict]):
        self.whole = {u["f"] for u in us}
        self.words = set(self.whole)
        for u in us:
            self.words.update(fold(t) for t in re.split(r"[\s|/—–_()-]+", u["text"]) if fold(t))
        self.blob = " ".join(sorted(self.whole))
        self.near: dict = {}
        for w in self.words:
            self.near.setdefault(w[0], []).append(w)
        self.by: dict = {}
        for u in us:
            self.by.setdefault(u["f"], u)

    def spells(self, f: str) -> bool:
        if not f or f in self.words or f in self.blob:
            return True
        if len(f) >= 4 and f[0].isdigit() and any(f[k:] in self.words for k in (1, 2) if f[k:k + 1].isdigit()):
            return True
        return bool(difflib.get_close_matches(f, self.near.get(f[0], ()), 1, NEAR))

    def who(self, f: str) -> str | None:
        """A unit that spells it (for saying where the words are held), the first found."""
        for F, u in self.by.items():
            if f in F:
                return _uref(u)
        return None


def _uref(u: dict) -> str:
    return f"{u['ref']}/{u['row']}/{u['col']}"


def _inside(b: list, box: list, m: float) -> float:
    """The share of box b that lies in `box` widened by m."""
    x0, y0, x1, y1 = box[0] - m, box[1] - m, box[2] + m, box[3] + m
    w = max(0.0, min(b[2], x1) - max(b[0], x0))
    h = max(0.0, min(b[3], y1) - max(b[1], y0))
    area = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / area


# ---- the page --------------------------------------------------------------------------------------------------------------

def page(slug: str, page: int, ignore=(), run_ocr: bool = False) -> dict:
    """Per printed line of the page: its text, box and how it is held.
    {slug, page, available, why?, parts, not_counted, words, held_words, left_out: [entries of method/ naming the page],
     lines: [{y, box, text, held: [{text, box, how, by}]}]   how: place | region | picture | key | text | elsewhere | nothing,
     unheld: [{y, box, text, how, by?, with?, left_out}]: runs of two words or more no unit holds where printed. how: nothing (no unit
       spells them), elsewhere (`by`, placed elsewhere, spells them), misplaced (`by` spells them in order but stands on print that
       `with` holds too: a place to check), misboxed (`held_by`: the cells or head cells of one row of one table that spell it, each
       word over its cell's columns, inside the table's region or extent, figures as printed or through the OCR's known misreadings,
       boxed where no word spells them and not confirmed there: that table's placement fault, pin.placement, not a person's question,
       R118); left_out: a left_out entry names the page,
     text_only: [{y, box, text, by}]: runs held only by the text of a unit whose place is not known,
     set_aside: {unsure, upright, summed}: words not taken as printed; unsure: most of the page's words were set aside, so the page is
       not checked (stated, never passed as covered nor refused)}.
    Each unheld run has a `key` (line_key): what an agent's answer (`dig-a looked`) is recorded under."""
    from . import viewer
    s = lib.source(slug)
    slug = s["slug"]
    out = {"slug": slug, "page": page, "left_out": viewer.left_out(slug, page)}
    got = rough(slug, page, run_ocr=run_ocr)
    if got is None:
        return {**out, "available": False, "why": "no rough layer for this page yet (dig-a ocr), so nothing can be compared"}
    toks, aside = got
    hold = holders(slug, page, ignore)
    _slots().clear()                 # the column windows of the page's tables, read again for this run
    lines, H = printed_lines(toks)
    m = 0.5 * H
    U = hold["units"]
    own = [u for u in U if u["boxes"]]
    flat = [(u, b) for u in own for b in u["boxes"]]
    fstep = 20.0
    fbands: dict[int, list[int]] = {}
    for fi, (_u, bx) in enumerate(flat):
        for bk in range(int((bx[1] - m) // fstep), int((bx[3] + m) // fstep) + 1):
            fbands.setdefault(bk, []).append(fi)
    bounded = [u for u in U if not u["boxes"] and u["bound"]]
    keys = {k["f"] for k in hold["keys"]}
    used: dict = {}           # id(unit) -> the words printed at its place that it spells
    misread: list = []        # words held at their unit's own place one character off its text (one_off)
    all_bag = _Bag(U)
    for ln in lines:          # a footnote key the reading set aside, printed raised before or after a figure, read as a digit of it ('⁷7.4' as '77.4', '36 4)' as '364')
        for t in ln:
            t["alts"] += [f[len(k):] for f in list(t["alts"]) for k in keys if f.startswith(k) and len(f) > len(k) and f[len(k):] not in t["alts"]]
            t["alts"] += [f[:-len(k)] for f in list(t["alts"]) for k in keys if f.endswith(k) and len(f) > len(k) and f[:-len(k)] not in t["alts"]]

    def forms(t, u):
        """The ways the word may be read for this unit: a unit whose text carries a mark ('*72', '12.4†') may have it read as a letter
        or a figure before or after its own."""
        if MARK.search(u["text"]):
            return t["alts"] + [f[1:] for f in t["alts"] if len(f) > 1] + [f[:-1] for f in t["alts"] if len(f) > 1]
        return t["alts"]

    def at_place(t):
        """(how, by) when a unit standing where the word is printed holds it, else None."""
        b = t["box"]
        for p in hold["pictures"]:
            if _inside(b, p["box"], 1.0) >= INSIDE:
                return "picture", p["ref"]
        cand_idx: list[int] = []
        seen_f: set[int] = set()
        for bk in range(int(b[1] // fstep), int(b[3] // fstep) + 1):
            for fi in fbands.get(bk, ()):
                if fi not in seen_f:
                    seen_f.add(fi)
                    cand_idx.append(fi)
        near = []
        for fi in cand_idx:
            u, bx = flat[fi]
            if bx[1] - m <= b[3] and bx[3] + m >= b[1]:
                sh = _inside(b, bx, m)
                if sh > 0:
                    near.append((u, bx, sh))
        got = None
        for u, bx, share in sorted(near, key=lambda x: -x[2]):
            f = next((f for f in forms(t, u) if spells(f, u["f"])), None) if share >= INSIDE else None
            if f is not None:           # each unit that stands here and spells the word has it at its place (one holds it)
                used.setdefault(id(u), []).append(f)
                got = got or ("place", _uref(u))
        if got:
            return got
        if near and sum(x[2] for x in near) >= INSIDE:     # a word the OCR ran across two cells ('1,2345,678'): the cells in order
            joined = "".join(u["f"] for u, bx, _ in sorted(near, key=lambda x: x[1][0]))
            if any(spells(f, joined) for f in t["alts"]):
                return "place", _uref(near[0][0])
        # a short word misread by one character, in the unit's own box; not a word some unit of the page writes as printed: that is
        # its print, placed elsewhere (crockett-trig-1896 p200: '10.8' of r024's proportional parts under r025's box, its '14.8')
        for u, bx, share in sorted(near, key=lambda x: -x[2]) if not set(t["alts"]) & all_bag.words else ():
            if share < INSIDE or u.get("kind") not in ("cell", "header") or len(u["text"].split()) > FEW:
                continue
            w = next((w for f in forms(t, u) if (w := one_off(f, u["text"]))), None)
            if w is not None:           # held, and said (one_off): a cell's disagreement is the pin's, listed by its OCR item
                used.setdefault(id(u), []).append(w)
                misread.append({"text": t["text"], "as": w, "by": _uref(u), "y": round(t["y"]), "box": [round(v, 1) for v in b]})
                return "place", _uref(u)
        for u in bounded:
            if _inside(b, u["bound"], m) >= INSIDE and any(spells(f, u["f"]) for f in forms(t, u)):
                return "region", _uref(u)
        if set(t["alts"]) & keys:
            return "key", None
        return None

    how_of = {id(t): at_place(t) for ln in lines for t in ln}
    # What has no known place: a unit with no box and no region, and the text of a placed unit that no word at its place spells (a
    # line of it its placement missed). Each may hold, by its text alone, a run printed where nothing holds it (inside its part's
    # region when that is known).
    loose = [{**u, "of": id(u)} for u in U if not u["boxes"] and not u["bound"]]
    astray = []              # a table's cell or head cell boxed where no word spells most of it: its box is not on its print
    whole: dict = {}
    page_words = [t for ln in lines for t in ln]
    for u in U:
        if u["boxes"]:
            got = collections.Counter(used.get(id(u), []))
            rest = ""
            for w in re.split(r"\s+", u["text"]):
                f = fold(w)
                if got[f] > 0:
                    got[f] -= 1
                else:
                    rest += f
            if len(rest) >= 2:
                loose.append({**u, "f": rest, "boxes": [], "of": id(u), "own": u["boxes"]})
            ws = [f for f in (fold(w) for w in u["text"].split()) if _meaningful(f)]
            seen_ = [f for f in used.get(id(u), []) if _meaningful(f)]
            run_ = "".join(seen_)
            if _real(ws) and (all(any((f == w or (len(f) >= 4 and spells(f, w))) and not seen_.remove(f) for f in list(seen_)) for w in ws)
                              or (len(u["f"]) >= 4 and (u["f"] in run_ or spells(u["f"], run_)))):
                whole.setdefault(_uref(u), []).extend(u["boxes"])
            if u["kind"] in ("cell", "header") and len(rest) >= 3 and 2 * len(rest) >= len(u["f"]) and not _glued_here(u, page_words, m, numfmt.of(slug)):
                astray.append(u)
    streams: dict = {}               # a part's loose text in its order (a table's row is its cells one after another)
    order = {id(u): i for i, u in enumerate(U)}
    for u in sorted(loose, key=lambda u: order.get(u.get("of"), -1)):
        st_ = streams.setdefault((u["ref"], tuple(u["bound"] or ())), {"f": "", "bound": u["bound"], "at": []})
        st_["at"].append((len(st_["f"]), u))
        st_["f"] += u["f"]

    def on_line(bx, b):
        """Is a line piece printed on the line where a unit is placed, beside its box (the end of a label its box cut short)? A region
        read from a piece of a table (a crop) does not bound the rest of it where its own cells are placed (tabgencom-fr-1928-p1 pdf 71
        imp: read from y 580-960, its row r002 placed at y 226; 'le malt.', past the label's short box and run by the OCR into
        'Qˡ mét.', was "printed where no part holds it")."""
        over = min(bx[3], b[3]) - max(bx[1], b[1])
        gap = max(b[0] - bx[2], bx[0] - b[2], 0)          # beside it: no wider a gap than one that parts two texts on a line
        return over > 0 and over >= 0.5 * min(bx[3] - bx[1], b[3] - b[1]) and gap <= 2 * H

    def by_text(piece):
        """The loose unit whose text spells this piece of a line, its words in order, where its part may be printed; else None."""
        bx = _hull([t["box"] for t in piece])
        for ref, st_ in streams.items():
            if st_["bound"] and _inside(bx, st_["bound"], m) < INSIDE and not any(on_line(bx, b) for _, u in st_["at"] for b in u.get("own") or []):
                continue          # outside the part's region, and on no line where one of its units is placed
            f = "".join(next((a for a in t["alts"] if a in st_["f"]), t["f"]) for t in piece if _meaningful(t["f"]))
            if not f:
                return None
            k = st_["f"].find(f)
            if k < 0 and len(f) >= 6 and not f.isdigit() and spells(f, st_["f"], slack=len(f) // 2):     # a misread figure is another figure
                mm = difflib.SequenceMatcher(None, f, st_["f"], autojunk=False).find_longest_match(0, len(f), 0, len(st_["f"]))
                k = mm.b
            if k >= 0:
                u = [u for at, u in st_["at"] if at <= k][-1]
                return _uref(u)
        return None

    def twins(f):
        """(a unit that spells f, another unit standing on the same print that spells it too), or None."""
        for u in own:
            if not (f in u["f"] or spells(f, u["f"], slack=len(f) // 2)):
                continue
            for v in own:
                if v is not u and any(_inside(a, b, m) >= INSIDE or _inside(b, a, m) >= INSIDE for a in u["boxes"] for b in v["boxes"]) \
                        and any(spells(w, v["f"]) for w in (fold(x) for x in u["text"].split()) if len(w) >= 3):
                    return _uref(u), _uref(v)
        return None

    def twin_of(run):
        """Units that spell this run (its words in order, or word by word) placed on print another unit holds too: two parts claim
        one place and this printing has none, so one of them may stand on the other's twin (a phrase printed twice, a heading on the
        running head, a table boxed on another table with the same names). Its place is the question, not its text."""
        f = "".join(t["f"] for t in run if _meaningful(t["f"]))
        if len(f) >= 4 and (both := twins(f)):
            return both
        ws = [t["f"] for t in run if _meaningful(t["f"]) and len(t["f"]) >= 3]
        found = [x for x in (twins(w) for w in ws) if x]
        return found[0] if ws and 2 * len(found) > len(ws) else None

    n_words = n_held = 0
    res_lines, unheld, text_only = [], [], []
    for ln in lines:
        runs, cur = [], []                # runs of words no unit holds at their place, between held words
        for t in ln:
            if how_of[id(t)] is None:
                cur.append(t)
            elif cur:
                runs.append(cur)
                cur = []
        if cur:
            runs.append(cur)
        for run in runs:
            fs = [t["f"] for t in run]
            pieces, cur = [], [run[0]]       # a run cut where the line has a wide gap: two columns are two texts
            for t in run[1:]:
                if t["box"][0] - cur[-1]["box"][2] > 2 * H:
                    pieces.append(cur)
                    cur = []
                cur.append(t)
            pieces.append(cur)
            for piece in pieces:
                who = by_text(piece)
                for t in piece:
                    how_of[id(t)] = ("text", who) if who else \
                        ("elsewhere", all_bag.who(t["f"])) if any(all_bag.spells(f) for f in t["alts"]) else ("nothing", None)
            lost = [t["f"] for t in run if _meaningful(t["f"]) and how_of[id(t)][0] != "text"]
            if not _real(lost):
                if _real(fs):
                    text_only.append({"y": round(min(t["y"] for t in run)), "box": _hull([t["box"] for t in run]),
                                      "text": " ".join(t["text"] for t in run), "by": next((how_of[id(t)][1] for t in run if how_of[id(t)][1]), None)})
                continue
            nowhere = [t for t in run if how_of[id(t)][0] == "nothing" and _meaningful(t["f"])]
            how = "nothing" if 2 * len(nowhere) >= len(lost) else "elsewhere"
            by = None if how == "nothing" else next((how_of[id(t)][1] for t in run if how_of[id(t)][0] == "elsewhere" and how_of[id(t)][1]), None)
            twin = twin_of(run) if how == "elsewhere" else None
            held_by = []
            if twin:
                how, by = "misplaced", twin[0]
            elif how == "elsewhere" and lost and astray:
                who = _misboxed_by(run, how_of, astray, U, m, H, slug)
                if who:
                    how, held_by = "misboxed", who
                    by = held_by[0]
            unheld.append({"y": round(min(t["y"] for t in run)), "box": _hull([t["box"] for t in run]),
                           "text": " ".join(t["text"] for t in run), "how": how, **({"by": by} if by else {}),
                           **({"held_by": held_by} if how == "misboxed" else {}),
                           **({"with": twin[1]} if twin else {}), "left_out": bool(out["left_out"]),
                           "words": [[t["text"], [round(v, 1) for v in t["box"]]] for t in run]})
        segs = []
        for t in ln:
            how, by = how_of[id(t)]
            if _meaningful(t["f"]):
                n_words += 1
                n_held += how not in ("elsewhere", "nothing")
            if segs and segs[-1]["how"] == how and segs[-1]["by"] == by:
                segs[-1]["text"] += " " + t["text"]
                segs[-1]["box"] = _hull([segs[-1]["box"], t["box"]])
            else:
                segs.append({"text": t["text"], "box": [round(v, 1) for v in t["box"]], "how": how, "by": by})
        res_lines.append({"y": round(min(t["y"] for t in ln)), "box": _hull([t["box"] for t in ln]), "text": " ".join(t["text"] for t in ln), "held": segs})
    flat_toks = [t for ln in lines for t in ln]
    for pl in hold.get("pin_lines") or []:
        free = [list(b) for b in pl["boxes"] if not any(how_of[id(t)][0] not in ("nothing", "elsewhere") for t in flat_toks
                                                        if min(t["box"][2], b[2]) > max(t["box"][0], b[0])
                                                        and min(t["box"][3], b[3]) - max(t["box"][1], b[1]) > 0.5 * min(t["box"][3] - t["box"][1], b[3] - b[1]))]
        free = [b for b in free if not any(min(w[2], b[2]) > max(w[0], b[0]) and min(w[3], b[3]) > max(w[1], b[1])
                                           for u in unheld if u["how"] in GATE for w in [x[1] for x in u.get("words") or []] or [u["box"]])]
        bx = _hull(free)
        if len(free) >= 2:
            unheld.append({"y": round(pl["y"]), "box": bx, "text": pl["text"], "how": "nothing", "left_out": bool(out["left_out"]),
                           "words": [], "seen_by": pl["ref"]})
    where = f"{slug}/p{page}"
    seen: collections.Counter = collections.Counter()
    for u in sorted(unheld, key=lambda u: u["y"]):          # each line its own key, made of what it says (see line_key)
        t = line_text(u["text"])
        seen[(u["how"] == "misplaced", t)] += 1
        u["key"] = line_key(where, u["text"], seen[(u["how"] == "misplaced", t)], misplaced=u["how"] == "misplaced")
    n_aside = sum(aside.values())
    return {**out, "available": True, "parts": hold["parts"], "not_counted": hold["not_counted"], "words": n_words, "held_words": n_held,
            "set_aside": aside, "unsure": n_aside > 0 and n_aside >= len(toks),
            "lines": res_lines, "unheld": unheld, "text_only": text_only, "one_off": misread, "whole": whole, "line_h": H}


def _glued_here(u: dict, words_: list[dict], m: float, fmt=None) -> bool:
    """A cell a word at its own place prints, so its box is on its print and it is not astray: its figure glued to more ('1989' read
    in '19891988', a key or a rule run into it: judge on R118, indisch pdf 344 t247), or read through a misreading dig-a knows (a '?'
    the cell holds standing for the one character read there: tabgencom pdf 97 imp r055 '3.7?5' on '3.785', judge e45c). What can
    credit a line to a cell holds the cell at its place too."""
    here = [t for t in words_ if any(_inside(t["box"], b, m) > 0 for b in u["boxes"])]
    if any(u["f"] in f and u["f"] != f for t in here for f in t["alts"]):
        return True
    return u.get("kind") == "cell" and any(pin.dg(t["text"]) and misread_as(t["text"], [u], fmt) is not None for t in here)


import threading as _threading

_SLOTS_TLS = _threading.local()


def _slots() -> dict:
    d = getattr(_SLOTS_TLS, "slots", None)
    if d is None:
        d = {}
        _SLOTS_TLS.slots = d
    return d


class _ThreadLocalDict:
    def clear(self): _slots().clear()
    def __getitem__(self, k): return _slots()[k]
    def __setitem__(self, k, v): _slots()[k] = v
    def __contains__(self, k): return k in _slots()
    def get(self, k, default=None): return _slots().get(k, default)


_SLOTS = _ThreadLocalDict()


def _col_range(ref: str, cols: list[str], U: list[dict], astray_ids: set) -> tuple[float, float] | None:
    """The x-range of a table's columns on the page: the pin's column windows (half way to the neighbours' centres), else where the
    column's cells that stand on their own print are boxed. None when no column of them is known."""
    _pinned(ref)
    slots = _slots()
    rs = []
    for c in cols:
        bs = [b for u in U if u["ref"] == ref and u["col"] == c and u["kind"] == "cell" and id(u) not in astray_ids for b in u["boxes"]]
        if c in slots[ref]["slots"] and len(bs) < 2:
            rs.append(slots[ref]["slots"][c])
        elif bs:                     # where its cells stand on their print (a label column has no window of figures)
            rs.append((min(b[0] for b in bs), max(b[2] for b in bs)))
        elif c in slots[ref]["slots"]:
            rs.append(slots[ref]["slots"][c])
    return (min(r[0] for r in rs), max(r[1] for r in rs)) if rs else None


def _pinned(ref: str) -> dict:
    """What a table's pin says of where it stands: {slots: its column windows, head: its head cells traced on the page}."""
    slots = _slots()
    if ref not in slots:
        got = {"slots": {}, "head": [], "how": {}}
        try:
            el = Element(lib.Ref.parse(ref))
            st = el.state()
            side = pin.load(el, st)
            if side and not side.get("stale"):
                got = {"slots": pin.column_slots(side, st),
                       "head": [h["box"] for h in side.get("header") or [] if h.get("box") and h.get("how") in ("token", "crop", "agent")],
                       # how each cell and head cell was placed: on its words (token, crop) or by estimate, a hand
                       "how": {**{(c["row"], c["col"]): c.get("how") for c in side.get("cells") or []},
                               **{("header", ",".join(map(str, h.get("cols") or []))): h.get("how") for h in side.get("header") or []}}}
        except Exception:          # noqa: BLE001
            pass
        slots[ref] = got
    return slots[ref]


def confirmed_cells(el: Element, st: dict, side: dict | None = None) -> set:
    """{(row, col)} of an element's cells and head cells (row 'header', col its columns joined) a hand box confirmed where it stands."""
    out = {k for k, h in pin.agent_boxes(el, st).items() if h.get("confirmed")}
    side = side if side is not None else pin.load(el, st)
    if side and side.get("header"):
        hand = pin.agent_boxes(el, st, header=True, side=side)
        for hc in side["header"]:
            if (hand.get(("header", pin.side_header_key(hc, st, side))) or {}).get("confirmed"):
                out.add(("header", ",".join(map(str, hc.get("cols") or []))))
    return out


def _misboxed_by(run: list[dict], how_of: dict, astray: list[dict], U: list[dict], m: float, H: float, slug: str) -> list[str]:
    """The units a line not held at its place is the box fault of (R118), or []: one row of one table (its head, or one row's cells),
    boxed away from their print (`astray`), each word taken by one of them (a word printed twice needs two), every word over the
    columns of the cell that takes it, the line inside the table's region or extent; a figure as printed or through the OCR's known
    misreadings, never spelled loosely; and not every one of them confirmed where it is boxed (then the line is the gate's again).
    Judge on R118: tabgencom pdf 149 (a units line over the wrong columns), anuario-es-1943 p424 g3 (a figure spelled loosely) and
    indisch p344 t247 (a figure glued at its own place) stay lines; pdf 311 left's top head is misboxed."""
    fmt = numfmt.of(slug)
    astray_ids = {id(u) for u in astray}
    rem = {id(u): u["f"] for u in astray}
    who = []
    for t in run:
        if not _meaningful(t["f"]) or how_of[id(t)][0] == "text":
            continue
        hit = None
        for u in astray:
            f = next((f for f in t["alts"] if f and f in rem[id(u)]), None)
            if f is not None:
                rem[id(u)] = rem[id(u)].replace(f, "", 1)
                hit = u
                break
        if hit is None and pin.dg(t["text"]):         # a figure through a misreading dig-a knows (the cifrão read as 8, O for 0)
            hit = next((u for u in astray if rem[id(u)] and misread_as(t["text"], [u], fmt) is not None), None)
            if hit is not None:
                rem[id(hit)] = ""
        elif hit is None:                              # a word read otherwise ('REGADJO'): letters only, from what is left
            hit = next((u for u in astray if len(rem[id(u)]) >= 2 and any(spells(f, rem[id(u)]) for f in t["alts"])), None)
        if hit is None:
            return []
        rng = _col_range(hit["ref"], str(hit["col"]).split(",") if hit["row"] == "header" else [hit["col"]], U, astray_ids)
        x = (t["box"][0] + t["box"][2]) / 2
        if rng is None or not rng[0] - H <= x <= rng[1] + H:
            return []
        who.append(hit)
    if not who or len({(u["ref"], u["row"]) for u in who}) != 1:
        return []
    # a cell the pin placed on its words is short of its print at most: only a line next to its box is its fault. A line far from it
    # that spells it is a second printing (a table printed in panels repeats its head: indisch p98 t37, judge e45c)
    bx = _hull([t["box"] for t in run])
    for u in who:
        if _pinned(u["ref"])["how"].get((u["row"], str(u["col"]))) in ("token", "crop"):
            near = any(max(0.0, b[0] - bx[2], bx[0] - b[2]) <= 1.5 * H and max(0.0, b[1] - bx[3], bx[1] - b[3]) <= 1.5 * H for b in u["boxes"])
            if not near:
                return []
    ref = who[0]["ref"]
    # the table's extent: its cells on their print and its head cells traced on the page; a line may stand up to three line heights
    # off it (a top head over the head lines found, R118 pdf 311 left: y 67-74 over 'QUANTITÉS' at y 89)
    own = [b for u in U if u["ref"] == ref and id(u) not in astray_ids for b in u["boxes"]] + _pinned(ref)["head"]
    ext = [min(b[0] for b in own), min(b[1] for b in own), max(b[2] for b in own), max(b[3] for b in own)] if own else None
    bx = _hull([t["box"] for t in run])
    cx, cy = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
    reg = who[0].get("bound")
    in_region = reg is not None and reg[0] - m <= cx <= reg[2] + m and reg[1] - m <= cy <= reg[3] + m
    in_extent = ext is not None and ext[0] - 3 * H <= cx <= ext[2] + 3 * H and bx[3] >= ext[1] - 3 * H and bx[1] <= ext[3] + 3 * H
    if not (in_region or in_extent):
        return []
    try:
        el = Element(lib.Ref.parse(ref))
        conf = confirmed_cells(el, el.state())
    except Exception:          # noqa: BLE001
        conf = set()
    if all((u["row"], u["col"]) in conf for u in who):
        return []
    return list(dict.fromkeys(_uref(u) for u in who))


_CACHED_LOCK = _threading.Lock()
_CACHED: dict = {}


def page_cached(slug: str, page_: int, run_ocr: bool = False) -> dict:
    """`page`, kept while the page's words, its elements' logs and their pins stay as they are."""
    from . import words
    sig = []
    for f in [words.words_path(slug, page_)] + sorted((lib.source_dir(slug) / "pages" / f"{page_:04d}").glob("*/*.json*")):
        try:
            st = f.stat()
            sig.append((str(f), st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    key = (slug, page_)
    with _CACHED_LOCK:
        hit = _CACHED.get(key)
        if hit and hit[0] == sig and (not run_ocr or hit[1].get("available")):
            return hit[1]
    _slots().clear()
    r = page(slug, page_, run_ocr=run_ocr)
    if run_ocr:
        sig = []
        for f in [words.words_path(slug, page_)] + sorted((lib.source_dir(slug) / "pages" / f"{page_:04d}").glob("*/*.json*")):
            try:
                st = f.stat()
                sig.append((str(f), st.st_mtime_ns, st.st_size))
            except OSError:
                continue
    with _CACHED_LOCK:
        if len(_CACHED) > 64:
            _CACHED.clear()
        _CACHED[key] = (sig, r)
    return r


def misboxed(slug: str, page_: int, ref: str) -> list[dict]:
    """The printed lines of the page that are this table's box fault (R118): [unheld entries with how misboxed, `held_by` its units]."""
    try:
        r = page_cached(slug, page_)
    except Exception:          # noqa: BLE001  (no words, no layout: nothing said)
        return []
    if not r.get("available") or r.get("unsure"):
        return []
    return [u for u in r.get("unheld") or [] if u["how"] == "misboxed" and any(str(w).startswith(ref + "/") for w in u.get("held_by") or [])]


def line_text(text: str) -> str:
    """What a line says, as the key holds it: its words folded (case, accents, punctuation, ligatures, o/0 and l/1 one)."""
    return " ".join(f for f in (fold(w) for w in str(text or "").split()) if f)


def line_key(where: str, text: str, nth: int = 1, misplaced: bool = False) -> str:
    """The key of one line no part holds: the page (`where`) and what the line says, and which printing of it when the page prints the
    same words twice and both are unheld (counted top down). No coordinates: the OCR run again, a box fitted, moves a line by a
    permille or two, and an answer must stand while the line says the same; a line that reads otherwise asks again."""
    from . import looked
    return looked.key_of("twin" if misplaced else "held", where, [line_text(text) + (f"#{nth}" if nth > 1 else "")])


def spelled_by(slug: str, page: int, text: str, refs: list[str], units: list[dict] | None = None) -> dict:
    """Whether the named units, together, spell a printed line: the claim "this line is held by these" checked, place and spacing aside
    (the OCR runs words together and splits them). A ref names a part's row (all its cells) or one cell, whole (`slug/pN/part/row[/col]`)
    or from the part (`part/row[/col]`). The units are read in the order named, else in either reading order of their places (across
    the lines, or down the columns: one-digit cells stacked in three rows are read by the OCR as one line '860 850 850'); failing
    that, every word of the line spelled by them in any order (an OCR line joining pieces of upright print), a figure only as itself.
    {ok, line: what the line says folded, units: [(id, text)], unknown: [refs naming nothing], why}."""
    units = holders(slug, page)["units"] if units is None else units
    base = f"{lib.source(slug)['slug']}/p{page}/"
    named, unknown = [], []
    for r in refs:
        r = r.strip().strip("/")
        full = r if r.startswith(base) else base + r
        if len(full[len(base):].split("/")) < 2:     # a whole part is no answer: it would hold its words anywhere, the bag again
            unknown.append(r)
            continue
        got = [u for u in units if _uref(u) == full or _uref(u).startswith(full + "/")]
        (named.extend(u for u in got if u not in named) if got else unknown.append(r))
    f = "".join(w for w in (fold(x) for x in str(text or "").split()) if _meaningful(w) or w.isdigit())
    out = {"line": f, "units": [(_uref(u), u["text"]) for u in named], "unknown": unknown, "ok": False}
    if unknown:
        return {**out, "why": f"no unit of the page is {', '.join(unknown)} (name a row as part/row, a cell as part/row/col, a head cell as part/header/COLS as `dig-a coverage --json` names it)"}
    if not named or not f:
        return {**out, "why": "name the unit or units that hold the line"}
    at = lambda u: (u["boxes"] or [u["bound"] or [0, 0, 0, 0]])[0]

    def bands(i):
        """Each unit's band along axis i (0: columns, 1: lines): units whose spans overlap share one, numbered in order."""
        out, end, k = {}, None, -1
        for u in sorted(named, key=lambda u: at(u)[i]):
            if end is None or at(u)[i] >= end:
                k += 1
                end = at(u)[i + 2]
            end = max(end, at(u)[i + 2])
            out[id(u)] = k
        return out
    col, row = bands(0), bands(1)
    orders = [named, sorted(named, key=lambda u: (row[id(u)], at(u)[0])), sorted(named, key=lambda u: (col[id(u)], at(u)[1]))]

    def spelt(text):
        f = "".join(w for w in (fold(x) for x in str(text or "").split()) if _meaningful(w) or w.isdigit())
        for us in orders:
            F = "".join(u["f"] for u in us)
            if f in F or (len(f) >= 6 and not f.isdigit() and spells(f, F)):
                return "the named units spell the line"
        ws = [w for w in (fold(x) for x in str(text or "").split()) if _meaningful(w)]
        if ws and _words_near(ws, [fold(x) for u in named for x in WORD_SPLIT.split(u["text"]) if fold(x)]):
            return ("the named units spell every word of the line, each once, close together (the OCR joined pieces of print into "
                    "one line)")
        return None
    why = spelt(text)
    if why:
        return {**out, "ok": True, "why": why}
    # the OCR's known misreadings of a figure (misread_as): each word that reads a named unit's figure so stands for that figure
    fmt, words, read = numfmt.of(slug), str(text or "").split(), []
    for i, w in enumerate(words):
        got = misread_as(w, named, fmt)
        if got is not None:
            read.append(f"'{w}' for {got}")
            words[i] = fold(got)
    why = spelt(" ".join(words)) if read else None
    if why:
        return {**out, "ok": True, "why": f"{why}, the OCR's word read as the figure it misreads ({'; '.join(read)})", "misread": read}
    return {**out, "why": "the named units do not spell the line"}


def _named(slug: str, page: int, refs: list[str]) -> list[str]:
    base = f"{lib.source(slug)['slug']}/p{page}/"
    return [r if r.startswith(base) else base + r.strip().strip("/") for r in refs if r.strip().strip("/")]


def own_printing(slug: str, r: dict, line: dict, refs: list[str]) -> list[tuple[str, list]]:
    whole, lb = r.get("whole") or {}, line.get("box")
    if not lb:
        return []
    h = float(r.get("line_h") or (lb[3] - lb[1]) or 1.0)
    out = []
    for full in _named(slug, r["page"], refs):
        got = [(k, bs) for k, bs in whole.items() if k == full or k.startswith(full + "/")]
        if got and all(not any(b[1] - h <= lb[3] and b[3] + h >= lb[1] for b in bs) for _, bs in got):
            out += got
    return out


def printed_twice_why(twice: list[tuple[str, list]], line: dict) -> str:
    at = "; ".join(f"{k.split('/', 2)[-1]} at y≈{min(b[1] for b in bs):.0f}-{max(b[3] for b in bs):.0f}‰" for k, bs in twice)
    return (f"{at} holds its own words where it is placed, so this line at y≈{line['y']}‰ is another printing of them, which no part "
            f"holds: record it where it is printed (a line over several columns of a table: dig-a header TABLE --set \"^N TEXT = "
            f"FIRST..LAST\", then box it where printed: dig-a pin TABLE/header/FIRST,…,LAST --box …)")


def _at_line(b: list, y: float) -> bool:
    return b[1] - 8 <= y <= b[3] + 8


def on_the_line(slug: str, r: dict, line: dict, units: list[dict] | None = None) -> list[dict]:
    units = holders(slug, r["page"])["units"] if units is None else units
    lb, y = line.get("box"), float(line.get("y") or 0)
    if not lb:
        return []
    out, seen = [], set()
    for u in units:
        for b in u["boxes"]:
            if _at_line(b, y) and min(b[2], lb[2]) > max(b[0], lb[0]) and _uref(u) not in seen:
                seen.add(_uref(u))
                out.append({"ref": _uref(u), "text": u["text"], "kind": u["kind"], "d": abs((b[1] + b[3]) / 2 - (lb[1] + lb[3]) / 2)})
    return sorted(out, key=lambda x: x["d"])


def over_cells(r: dict, line: dict, units: list[dict]) -> dict | None:
    h, ws = float(r.get("line_h") or 10.0), line.get("words") or []
    got = []
    for w, b in ws:
        near = [(abs(b[1] + b[3] - bx[1] - bx[3]), u) for u in units if u["kind"] == "cell" for bx in u["boxes"]
                if min(b[2], bx[2]) - max(b[0], bx[0]) > 0.5 * min(b[2] - b[0], bx[2] - bx[0]) and max(bx[1] - b[3], b[1] - bx[3], 0) <= h]
        if near:
            got.append((w, min(near, key=lambda x: x[0])[1]))
    rows = collections.Counter(f"{u['ref']}/{u['row']}" for _, u in got)
    if not rows:
        return None
    row, n = rows.most_common(1)[0]
    if n < 2 or n < 0.6 * len(ws):
        return None
    return {"row": row.split("/", 2)[-1], "n": n, "of": len(ws),
            "cells": [(w, u["col"], u["text"]) for w, u in got if f"{u['ref']}/{u['row']}" == row]}


def standing_hint(slug: str, r: dict, line: dict, units: list[dict] | None = None, few: int = 4) -> str:
    units = holders(slug, r["page"])["units"] if units is None else units
    over = over_cells(r, line, units)
    said = (f"{over['n']} of its {over['of']} words sit over the cells of {over['row']}, column by column: "
            + ", ".join(f"'{w}' over {c} '{t[:20]}'" for w, c, t in over["cells"][:8])
            + f". Look at the print: where the row's cells print what these words garble (its raised note keys, the tops of its figures, "
              f"figures misread or upside down) it is --garbled-of {over['row']}; a cell that does not print what is there is corrected "
              f"(--seen); a row the record lacks is added. ") if over else ""
    on = on_the_line(slug, r, line, units)[:few]
    if not on:
        return said.strip()
    names = [x["ref"].split("/", 2)[-1] for x in on]
    like = difflib.SequenceMatcher(None, fold(line.get("text") or ""), fold(" ".join(x["text"] for x in on))).ratio()
    return said + ("standing on it: " + "; ".join(f"{n} '{x['text'][:40]}'" for n, x in zip(names, on))
            + f" (alike {like:.0%}). Only if the OCR garbled print they hold: " + " ".join(f"--garbled-of {n}" for n in names)
            + "; print they do not hold (a units line, a title, a second printing) is recorded where printed, never answered")


HEAD_UNBOXED = ("a cell of the table's printed head is placed by its box: box it where it is printed (dig-a pin {ref} --box x0 y0 x1 y1, "
                "over every line it is printed on), and name it again; a line it does not hold (a units line, a sub-head) is recorded with "
                "dig-a header TABLE --set and boxed with pin, never answered")


def misread_as(word: str, named: list[dict], fmt=None) -> str | None:
    """The figure of a named unit that an OCR word prints through the misreadings dig-a knows from matching words to figures, else
    None: a letter read for a figure (O for 0, l I | for 1: pin.fixdigits), a part mark of the book read as nothing, a point or one
    more character ('334.370$893' read '334.3708893'), punctuation at the word's edges (refresh._parts_read), and a '?' the unit
    holds standing for the one character read there (numfmt.reads_parts, held). Every digit the figure states must be read as
    itself: a digit read otherwise is no misreading known here (Mappas pdf 2: '37.3868530' for Fructas' 37.336$539 is refused, as
    the cell may be the misread). A figure stating fewer digits than it holds ('?.??1') is not matched: it would take any word."""
    if not pin.dg(word):
        return None
    w = refresh._parts_read(pin.fixdigits({"text": word})["text"])
    for u in named:
        for v in pin.figures_of(u["text"], fmt):
            v = v.strip()
            if "?" in v and len(pin.dg(v)) <= v.count("?"):
                continue
            if numfmt.reads_parts(v, w, fmt, held=True):
                return v
    return None


WORD_SPLIT = re.compile(r"[\s|/—–_()-]+")


def _words_near(ws: list[str], U: list[str]) -> bool:
    """Every word of the line (`ws`) is a word of the units (`U`, in their order), each word of the units used once, all within a
    stretch of the units' text not much longer than the line (2 words per word of the line, and 2 more). Counting stops one printed
    '358' holding '358 358'; nearness stops a short generic line ('and 1939.') from being held by a long note that says both
    somewhere. A word the OCR ran together ('194C.See') may use two or three words of the units together; a word the OCR cut
    at a line end ('panies' of 'companies') is the start or end of one, never a piece from inside ('and' is not in 'landbouw'); a
    figure is only itself."""
    def fits(w, u):
        if w == u or (not w.isdigit() and len(w) >= 3 and (u.startswith(w) or u.endswith(w))):
            return True
        return not any(ch.isdigit() for ch in w) and len(w) >= 4 and spells(w, u)
    cands = []          # per word of the line: [(first index, count)] of words of the units it may be
    for w in ws:
        c = [(i, k) for i in range(len(U)) for k in (1, 2, 3) if i + k <= len(U) and fits(w, "".join(U[i:i + k]))
             and (k == 1 or len("".join(U[i:i + k - 1])) < len(w))]
        if not c:
            return False
        cands.append(c)
    span = 2 * len(ws) + 2
    for start in sorted({i for c in cands for i, _ in c}):
        used: set = set()
        ok = True
        for c in sorted(cands, key=len):            # the scarcest word first
            got = next(((i, k) for i, k in c if start <= i and i + k <= start + span and not used & set(range(i, i + k))), None)
            if got is None:
                ok = False
                break
            used |= set(range(got[0], got[0] + got[1]))
        if ok:
            return True
    return False


def garbled(slug: str, page: int, u: dict, refs: list[str], units: list[dict] | None = None) -> dict:
    """c005 (TDC): a line no part holds that is the OCR's garbled reading of a printed line the named units hold ('Astios poy...' for
    'Autres pays'): checked by place (the units stand where the line is, within a line's height), its likeness said, never a test of
    spelling (garbled is what it is). {ok, why, units: [(id, text)], like}."""
    import difflib
    units = holders(slug, page)["units"] if units is None else units
    base = f"{lib.source(slug)['slug']}/p{page}/"
    named = []
    for g in refs:
        full = g if g.startswith(base) else base + g.strip().strip("/")
        got = [x for x in units if _uref(x) == full or _uref(x).startswith(full + "/")]
        if not got or len(full[len(base):].split("/")) < 2:
            return {"ok": False, "units": [], "like": 0.0,
                    "why": f"no unit of pdf {page} is {g} (name a row as part/row, a cell as part/row/col, a head cell as part/header/COLS as `dig-a coverage --json` names it)"}
        named += [x for x in got if x not in named]
    ys = [b for x in named for b in (x.get("boxes") or [x.get("bound")]) if b]
    y = float(u.get("y") or 0)
    like = difflib.SequenceMatcher(None, fold(u.get("text") or ""), fold(" ".join(x["text"] for x in named))).ratio()
    out = {"units": [(_uref(x), x["text"]) for x in named], "like": round(like, 2)}
    if not ys or not any(_at_line(b, y) for b in ys):
        heads = [_uref(x) for x in named if x["kind"] == "header"]
        return {**out, "ok": False, "why": f"the line stands at y≈{y:.0f}‰ and {', '.join(refs)} "
                + (f"at y≈{min(b[1] for b in ys):.0f}-{max(b[3] for b in ys):.0f}‰" if ys else "has no place on the page")
                + ": not where the line is" + (f"; {HEAD_UNBOXED.format(ref=heads[0])}" if heads else "")}
    return {**out, "ok": True, "why": ""}


def judge_answer(slug: str, r: dict, u: dict, ans: dict, units: list[dict] | None = None) -> str | None:
    """None when a recorded answer to a refused line stands; else why it does not. An answer says one of two checkable things: the line
    is held by named units (`held_by`: checked again now, so it lapses when they no longer spell it), or it is not print (`not_print`:
    show-through, a stain, an OCR invention; recorded as that claim). An answer that says neither is not honoured."""
    if ans.get("not_print") or ans.get("untold"):
        return None
    if ans.get("person") and not ans.get("held_by"):      # R123.2: a person looked at the print and answered (held already, not the table's)
        return None
    if ans.get("held_by"):
        got = spelled_by(slug, r["page"], u["text"], ans["held_by"], units)
        if not got["ok"]:
            return f"the units it names ({', '.join(ans['held_by'])}) no longer spell the line"
        twice = own_printing(slug, r, u, ans["held_by"])
        return printed_twice_why(twice, u) if twice else None
    if ans.get("garbled_of"):
        got = garbled(slug, r["page"], u, ans["garbled_of"], units)
        return None if got["ok"] else f"the units it names ({', '.join(ans['garbled_of'])}) no longer stand where the line is"
    return "answered before without naming what holds it"


def answered(slug: str, r: dict) -> tuple[list[dict], list[tuple[dict, dict]]]:
    """The page's refused lines split: (those still standing, [(line, answer)] those an agent answered with `dig-a looked` and whose
    answer stands: judge_answer). A standing line an answer no longer covers says why (`asked_again`)."""
    from . import looked
    a = looked.answers(slug)
    where = f"{r['slug']}/p{r['page']}"
    stand, done, units = [], [], None
    for u in refused(r):
        got = a.get((where, u.get("key")))
        if got:
            if units is None and (got.get("held_by") or got.get("garbled_of")):
                units = holders(slug, r["page"])["units"]
            why = judge_answer(slug, r, u, got, units)
            if why is None:
                done.append((u, got))
                continue
            u = {**u, "asked_again": f"{why} ({got.get('by')})"}
        stand.append(u)
    return stand, done


def asking(slug: str, r: dict) -> list[dict]:
    stand, done = answered(slug, r)
    return stand + [{**u, "untold": a["untold"], "untold_by": a.get("by")} for u, a in done if a.get("untold")]


GATE = ("nothing", "elsewhere")      # what hand-in refuses: a line no unit holds at its place, and none whose place is unknown spells


def refused(r: dict) -> list[dict]:
    """The lines of a page's coverage that hand-in refuses (unless a left_out entry names the page): held by nothing where printed."""
    return [u for u in r.get("unheld") or [] if u["how"] in GATE] if r.get("available") else []


def _hull(bs):
    bs = [b for b in bs if b]
    return [round(min(b[0] for b in bs), 1), round(min(b[1] for b in bs), 1), round(max(b[2] for b in bs), 1), round(max(b[3] for b in bs), 1)] if bs else None
