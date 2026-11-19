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
    for t in toks:
        b = t["box"]
        def same(k):        # over each other: most of the narrower one's width, and heights within half the taller box
            kb = k["box"]
            over = min(b[2], kb[2]) - max(b[0], kb[0])
            return over >= 0.6 * max(1e-6, min(b[2] - b[0], kb[2] - kb[0])) and \
                abs(k["y"] - t["y"]) < 0.5 * max(1.0, b[3] - b[1], kb[3] - kb[1])
        twin = next((k for k in kept if same(k)), None)
        if twin is None:
            kept.append({**t, "alts": [t["f"]]})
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
    units, pictures, keys, parts, rough_ = [], [], [], [], []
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
    return {"parts": parts, "not_counted": rough_, "units": [u for u in units if u["f"]], "pictures": pictures, "keys": keys}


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
       `with` holds too: a place to check); left_out: a left_out entry names the page,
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
    lines, H = printed_lines(toks)
    m = 0.5 * H
    U = hold["units"]
    own = [u for u in U if u["boxes"]]
    flat = [(u, b) for u in own for b in u["boxes"]]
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
        near = [(u, bx, _inside(b, bx, m)) for u, bx in flat if bx[1] - m <= b[3] and bx[3] + m >= b[1]]
        near = [x for x in near if x[2] > 0]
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
                loose.append({**u, "f": rest, "boxes": [], "of": id(u)})
    streams: dict = {}               # a part's loose text in its order (a table's row is its cells one after another)
    order = {id(u): i for i, u in enumerate(U)}
    for u in sorted(loose, key=lambda u: order.get(u.get("of"), -1)):
        st_ = streams.setdefault((u["ref"], tuple(u["bound"] or ())), {"f": "", "bound": u["bound"], "at": []})
        st_["at"].append((len(st_["f"]), u))
        st_["f"] += u["f"]

    def by_text(piece):
        """The loose unit whose text spells this piece of a line, its words in order, where its part may be printed; else None."""
        bx = _hull([t["box"] for t in piece])
        for ref, st_ in streams.items():
            if st_["bound"] and _inside(bx, st_["bound"], m) < INSIDE:
                continue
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
            if twin:
                how, by = "misplaced", twin[0]
            unheld.append({"y": round(min(t["y"] for t in run)), "box": _hull([t["box"] for t in run]),
                           "text": " ".join(t["text"] for t in run), "how": how, **({"by": by} if by else {}),
                           **({"with": twin[1]} if twin else {}), "left_out": bool(out["left_out"])})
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
    where = f"{slug}/p{page}"
    seen: collections.Counter = collections.Counter()
    for u in sorted(unheld, key=lambda u: u["y"]):          # each line its own key, made of what it says (see line_key)
        t = line_text(u["text"])
        seen[(u["how"] == "misplaced", t)] += 1
        u["key"] = line_key(where, u["text"], seen[(u["how"] == "misplaced", t)], misplaced=u["how"] == "misplaced")
    n_aside = sum(aside.values())
    return {**out, "available": True, "parts": hold["parts"], "not_counted": hold["not_counted"], "words": n_words, "held_words": n_held,
            "set_aside": aside, "unsure": n_aside > 0 and n_aside >= len(toks),
            "lines": res_lines, "unheld": unheld, "text_only": text_only, "one_off": misread}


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
        return {**out, "why": f"no unit of the page is {', '.join(unknown)} (name a row as part/row or a cell as part/row/col)"}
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


def judge_answer(slug: str, r: dict, u: dict, ans: dict, units: list[dict] | None = None) -> str | None:
    """None when a recorded answer to a refused line stands; else why it does not. An answer says one of two checkable things: the line
    is held by named units (`held_by`: checked again now, so it lapses when they no longer spell it), or it is not print (`not_print`:
    show-through, a stain, an OCR invention; recorded as that claim). An answer that says neither is not honoured."""
    if ans.get("not_print"):
        return None
    if ans.get("held_by"):
        got = spelled_by(slug, r["page"], u["text"], ans["held_by"], units)
        return None if got["ok"] else f"the units it names ({', '.join(ans['held_by'])}) no longer spell the line"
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
            if units is None and got.get("held_by"):
                units = holders(slug, r["page"])["units"]
            why = judge_answer(slug, r, u, got, units)
            if why is None:
                done.append((u, got))
                continue
            u = {**u, "asked_again": f"{why} ({got.get('by')})"}
        stand.append(u)
    return stand, done


GATE = ("nothing", "elsewhere")      # what hand-in refuses: a line no unit holds at its place, and none whose place is unknown spells


def refused(r: dict) -> list[dict]:
    """The lines of a page's coverage that hand-in refuses (unless a left_out entry names the page): held by nothing where printed."""
    return [u for u in r.get("unheld") or [] if u["how"] in GATE] if r.get("available") else []


def _hull(bs):
    bs = [b for b in bs if b]
    return [round(min(b[0] for b in bs), 1), round(min(b[1] for b in bs), 1), round(max(b[2] for b in bs), 1), round(max(b[3] for b in bs), 1)] if bs else None
