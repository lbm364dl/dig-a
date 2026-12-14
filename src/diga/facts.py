"""What an agent records about a figure, as data with fields (R114).

A decision, a settlement, a correction, a check or a held digit used to be a paragraph ('first digit settled as 1: r016 = 194 - x - y
with x, y the held last digits of r017 and r018, so 176 to 194; other digits held. shared constraint: …', Mappas pdf 87). Nobody reads
that, and the viewer cannot draw it. Here it is a fact:

  {"act": "held", "value": "1??", "printed": "?",
   "digits": [{"at": 0, "char": "1", "status": "settled", "by": ["e1"]},
              {"at": 1, "char": "?", "status": "held", "can": "789"}, {"at": 2, "char": "?", "status": "held", "can": "0123456789"}],
   "evidence": [{"id": "e1", "kind": "relation", "expr": "r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024",
                 "reduced": "r016 + r017[-1] + r018[-1] = 194", "holds": true, "solutions": 171, "left": [...], "right": [...],
                 "unknowns": {...}, "pins": {"r016/lota_o[0]": "1", "r018/lota_o[0]": "1"}}],
   "text": null}

act       held | settled | kept | corrected | checked | seen | suggested | doubted: what the agent did (derived from the command, never typed)
value     the value used, kept or corrected to; `printed` what the cell holds (the print, `?` for what it does not show)
digits    each digit of the value: sure (the print shows it), settled (the print does not show it; `by` names the evidence that
          does), seen (a crop that names it: '700:[2]=9 …'), guessed (given, nothing settles it: the act is then suggested), held (`?`; `can`: the digits the evidence still leaves)
evidence  typed items, each with an id, naming cells by reference:
            relation    an equation over cells and digits of cells, checked against the stored cells (every reading of their held
                        digits tried); `reduced` is the same equation with the clear cells summed and the settled digits put in
            same        the same figure printed in another cell (checked: that cell holds it)
            crop        what was seen on a crop, at what dpi (an agent's eyes: not checked)
            read        what a reader read (vlm, ocr, …): not checked
            candidates  the readings the print leaves (look-alike digits): checked against what the cell shows
            claim       a claim of `--settled-by` (settles.py), checked there
text      at most MAX_TEXT characters, for what no field holds

dig-a refuses a fact that is false (an equation the stored cells do not satisfy, a digit given that the evidence does not give, a
cell elsewhere that does not print the figure) and a text longer than MAX_TEXT, with the fields to use.
"""
from __future__ import annotations

import itertools
import json
import re
from fractions import Fraction

from . import lib, numfmt

MAX_TEXT = 140
ACTS = ("held", "settled", "kept", "corrected", "checked", "seen", "suggested", "doubted")
KEYS = ("relation", "same", "crop", "read", "candidates", "text")
_MAX_TRIES = 200_000            # readings of the held digits of one relation tried at most
_BLANK = {"", "-", "—", "–", "...", "…", "..", "·"}

HOW = ('--relation "r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024" (an equation over cells: rNNN, rNNN/col, pN/part/rNNN/col, '
       'ranges rA..rB, also of another part: pN/part/rA/col..rB, a digit rNNN[-1], numbers as the book prints them; dig-a checks it), --same CELL (the same figure printed there), '
       '--crop "700:[2]=9 the bowl of a 9" (dpi, the digits it shows by place, and what it shows), --read "vlm=59.067" (what a reader read), --candidates "6|0" '
       '(the readings the print leaves; of another cell, the line that would close a total: "r044/cs_val=20.375|29.375"), --settled-by, --cites, --why/--evidence codes; or all of them in --fact-file FILE (JSON: '
       '{"relation": [...], "same": [...], "crop": [{"dpi": 700, "saw": "..."}], "read": {"vlm": "..."}, "candidates": [...], "text": "..."})')


def short(text: str | None, flag: str) -> str | None:
    """A free text an agent gives beside the fields: refused when longer than MAX_TEXT, with the fields that hold the rest."""
    if text is None:
        return None
    t = " ".join(str(text).split())
    if len(t) > MAX_TEXT:
        raise lib.DigaError(f"{flag} is {len(t)} characters; at most {MAX_TEXT} (R114). Say it in fields, and keep the text for what no "
                             f"field holds: {HOW}. Your text began: '{t[:90]}…'")
    return t


# ---- the command line ---------------------------------------------------------------------------------------------------------------

def spec_of(a) -> dict | None:
    """The fields an agent gave on the command line (and in --fact-file), as {relation, same, crop, read, candidates, text}; None
    when none was given."""
    spec: dict = {}
    path = getattr(a, "fact_file", None)
    if path:
        try:
            got = json.loads(open(path, encoding="utf-8").read())
        except (OSError, ValueError) as e:
            raise lib.DigaError(f"--fact-file {path}: not JSON ({e}); {HOW}") from None
        if not isinstance(got, dict) or set(got) - set(KEYS):
            raise lib.DigaError(f"--fact-file {path}: keys are {', '.join(KEYS)}" + (f" (not {', '.join(sorted(set(got) - set(KEYS)))})"
                                                                                       if isinstance(got, dict) else ""))
        spec = {k: v for k, v in got.items() if v not in (None, [], {}, "")}
        for k in ("relation", "same", "candidates"):
            if isinstance(spec.get(k), str):
                spec[k] = [spec[k]]
        if isinstance(spec.get("crop"), (dict, str)):
            spec["crop"] = [spec["crop"]]
        if isinstance(spec.get("read"), list):
            spec["read"] = dict(_reader_value(x) for x in spec["read"])
    for k in ("relation", "same"):
        if getattr(a, k, None):
            spec[k] = list(spec.get(k) or []) + list(getattr(a, k))
    if getattr(a, "crop", None):
        spec["crop"] = list(spec.get("crop") or []) + list(a.crop)
    if getattr(a, "read", None):
        spec["read"] = {**(spec.get("read") or {}), **dict(_reader_value(x) for x in a.read)}
    if getattr(a, "candidates", None):
        spec["candidates"] = [x.strip() for x in str(a.candidates).split("|") if x.strip()]
    elif isinstance(spec.get("candidates"), list) and len(spec["candidates"]) == 1 and "|" in str(spec["candidates"][0]):
        spec["candidates"] = [x.strip() for x in str(spec["candidates"][0]).split("|") if x.strip()]
    if spec.get("text") is not None:
        spec["text"] = short(spec["text"], "the fact's text")
    return spec or None


def _reader_value(x: str) -> tuple[str, str]:
    r, eq, v = str(x).partition("=")
    if not eq or not r.strip() or not re.fullmatch(r"[\w:.\-]+", r.strip()):
        raise lib.DigaError(f"--read '{x}': give READER=VALUE, e.g. vlm=59.067 or ocr=59.667 (what that reader read in this cell)")
    return r.strip(), v.strip()


def _crop(x, i: int) -> dict:
    if isinstance(x, dict):
        dpi, saw = x.get("dpi"), x.get("saw")
    else:
        d, colon, saw = str(x).partition(":")
        dpi = re.sub(r"\s*dpi\s*$", "", d.strip(), flags=re.I)
        if not colon:
            dpi, saw = None, str(x)
    try:
        dpi = int(dpi)
    except (TypeError, ValueError):
        raise lib.DigaError(f"--crop '{x}': give DPI:WHAT, e.g. \"700:the hundreds digit has the pinch of a 9\" (the dpi of the crop, "
                             "then what it shows)") from None
    if not 30 <= dpi <= 4800:
        raise lib.DigaError(f"--crop '{x}': {dpi} dpi is no crop's resolution (30 to 4800)")
    # the digits the crop shows, named first: '[2]=9 the bowl of a 9' (digit 2 of the value, from 0; [-1] the last). Only a digit named
    # so counts as seen: 'cannot make it out' marks none (judge cfee)
    # '[2]=?': the crop was looked at and that digit cannot be told (a blot, a cut, look-alike glyphs the scan does not separate):
    # kept apart from the digits seen (`untold`: the places); a sum may then give it (R132: settles.print_says), at UNTOLD_DPI or more
    named = list(x.get("digits") or []) if isinstance(x, dict) else []
    untold = list(x.get("untold") or []) if isinstance(x, dict) else []
    if not isinstance(x, dict):
        m = re.match(r"\s*((?:\[-?\d+\]\s*=\s*[\d?]\s*[,;]?\s*)+)", saw or "")
        if m:
            got = re.findall(r"\[(-?\d+)\]\s*=\s*([\d?])", m.group(1))
            named = [{"at": int(a), "char": c} for a, c in got if c != "?"]
            untold = [int(a) for a, c in got if c == "?"]
            saw = saw[m.end():]
    try:
        named = [{"at": int(d["at"]), "char": str(d["char"])} for d in named]
        untold = [int(a) for a in untold]
    except (KeyError, TypeError, ValueError):
        raise lib.DigaError(f"--crop '{x}': digits seen are [{{\"at\": 2, \"char\": \"9\"}}] in a fact file (\"untold\": [2] for one "
                             "that cannot be told), or '[2]=9' / '[2]=?' before the words") from None
    if any(not re.fullmatch(r"\d", d["char"]) for d in named):
        raise lib.DigaError(f"--crop '{x}': a digit seen is one digit, e.g. [2]=9 (one that cannot be told: [2]=?)")
    if set(untold) & {d["at"] for d in named}:
        raise lib.DigaError(f"--crop '{x}': a digit is seen ([k]=9) or cannot be told ([k]=?), not both")
    saw = short(saw.strip(" ,;"), f"--crop '{dpi}:…'")
    if not saw:
        raise lib.DigaError(f"--crop '{x}': say what the crop shows after the colon (and before it the digits it shows: \"700:[2]=9 the "
                             "bowl of a 9\"; one that cannot be told: \"700:[2]=? a blot covers it\")")
    return {"id": f"e{i}", "kind": "crop", "dpi": dpi, "saw": saw, **({"digits": named} if named else {}), **({"untold": untold} if untold else {})}


# ---- a relation: an equation over cells and digits of cells --------------------------------------------------------------------------

MEAN_WORDS = re.compile(r"\b(mean|average|moyennes?|moy|m[eé]dias?|medio|m[eé]dio|promedios?|gemiddeld\w*|durchschnitt\w*|平均)\b", re.I)

_TERM = re.compile(r"\s*([+\-−–])?\s*(?:(\d+(?:[.,]\d+)?)\s*[*×]\s*)?"
                   r"((?:p\d+/[\w.\-]+/)?r\d+(?:/\w+)?(?:\.\.(?:r\d+)(?:/\w+)?)?(?:\[-?\d+\])?|\(?[\d][\d.,$ ]*\d\)?|\d)\s*", re.U)


def _side(text: str, side: str) -> list[dict]:
    out, pos, text = [], 0, text.strip()
    if not text:
        raise lib.DigaError(f"--relation: the {side} side is empty")
    while pos < len(text):
        m = _TERM.match(text, pos)
        if not m or m.end() == pos or (out and not m.group(1)):
            bad = text[pos:pos + 20]
            raise lib.DigaError(f"--relation: cannot read '{bad}' on the {side} side. Terms are cells (r016, r016/lota_o, "
                                 "p72/mappa/r061/valor), ranges of lines (r019..r024), a digit of a cell (r017[-1], the last; r018[0], "
                                 "the first), numbers as the book prints them (5.244), a factor (32*r005), joined by + and -; '±N' at the end of the right "
                                 "side: the sides may be N apart (a rounded mean: r002/1867 + … + r002/1876 = 10*r002/moy ±5)")
        sign = -1 if m.group(1) in ("-", "−", "–") else 1
        out.append({"sign": sign, "factor": Fraction(m.group(2).replace(",", ".")) if m.group(2) else Fraction(1), "token": m.group(3).strip()})
        pos = m.end()
    return out


def _digits_of(text: str) -> list[int]:
    """Positions of the digits (and ?) of a printed figure."""
    return [i for i, ch in enumerate(text) if ch.isdigit() or ch == "?"]


def _readings(text: str, fmt) -> list[tuple[str, Fraction]]:
    """Each `?` one digit: the readings that are figures of the book's format, a figure not starting with a nought before more digits."""
    n = text.count("?")
    thou = "".join(re.escape(m) for m in (fmt.thousands or ()))
    lead = re.compile(rf"^[-+]?0[\d{thou}]")
    out, bits = [], text.split("?")
    for combo in itertools.product("0123456789", repeat=n):
        t = bits[0] + "".join(d + b for d, b in zip(combo, bits[1:]))
        v = numfmt.value(t, fmt)
        if v is None or isinstance(v, bool) or lead.match(t.strip()):
            continue
        out.append((t, Fraction(str(v)) if isinstance(v, float) else Fraction(v)))
    return out


def _short_ref(el, full: str) -> str:
    """A cell named as an agent names it: rNNN/col on this element, pN/part/rNNN/col elsewhere in the book."""
    me = str(el.ref) + "/"
    if full.startswith(me):
        return full[len(me):]
    return full.split("/", 1)[1] if full.startswith(el.ref.slug + "/") else full


def relation(el, st: dict, expr: str, here: tuple | None = None, overrides: dict | None = None) -> dict:
    """The relation, checked: every reading of the held digits of its cells is tried, and the relation holds when at least one closes it
    exactly. `here` (row, col): the cell the record is about (a bare rNNN takes its column). `overrides` {(row, col): text}: a cell of
    this element as it will stand (a correction checked before it is written). Raises DigaError, with the numbers, when it does not."""
    from . import settles
    fmt = numfmt.of(el.ref.slug, el.ref)
    if str(expr).count("=") != 1:
        raise lib.DigaError(f"--relation '{expr}': one '=' between two sides, e.g. \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\"")
    lhs, rhs = str(expr).split("=")
    # c012 (TDC: a printed decade mean is the ten years' sum over ten, rounded): '… ±N' says how far the two sides may be apart, in
    # the units the cells print; said in the relation, kept with it, and never more than the agent writes
    tol = Fraction(0)
    mt = re.search(r"\s*(?:±|\+/-|\+-)\s*(\d+(?:[.,]\d+)?)\s*$", rhs)
    if mt:
        tol = Fraction(mt.group(1).replace(",", "."))
        rhs = rhs[:mt.start()]
    sides = {"left": _side(lhs, "left"), "right": _side(rhs, "right")}
    hrow, hcol = here or (None, None)
    far: dict = {}              # other parts of the book the relation names, read once each
    cells: dict = {}            # full ref -> {text, el, row, col, state}
    order = [str(r) for r in st["rows"]]

    def cell(token: str) -> list[tuple[str, int | None]]:
        dig = None
        m = re.search(r"\[(-?\d+)\]$", token)
        if m:
            dig, token = int(m.group(1)), token[:m.start()]
        if ".." in token:
            a, b = token.split("..")
            ca = a.split("/")
            cb = b.split("/")
            # R132: a block goes on over pages: a range of lines of another part of the book, pN/part/rA/col..rB
            part, where, rows_, cols_ = "", el.ref, order, [c["id"] for c in st["columns"]]
            if len(ca) >= 3 and re.fullmatch(r"p0*\d+", ca[0]):
                part, ca = "/".join(ca[:2]) + "/", ca[2:]
                e_ = settles._part(el, part.rstrip("/"), far)
                where, rows_, cols_ = e_[0].ref, [str(r) for r in e_[1]["rows"]], [c["id"] for c in e_[1]["columns"]]
            if len(ca) > 2 or dig is not None:
                raise lib.DigaError(f"--relation '{token}': a range is rA..rB (rA/col..rB) of this table, or of another part of the "
                                     "book (pN/part/rA/col..rB), with no digit")
            col = ca[1] if len(ca) == 2 else (cb[1] if len(cb) == 2 else hcol)
            if not col or col not in cols_:
                at = [c["id"] for c in st["columns"]].index(hcol) if hcol in [c["id"] for c in st["columns"]] else None
                like = f"; the one in the place of {hcol} is {cols_[at]}" if part and at is not None and at < len(cols_) else ""
                raise lib.DigaError(f"--relation '{token}': name the column (rA/col..rB)" + (f": {where} has {', '.join(cols_)}{like}"
                                                                                               if col or part else ""))
            if ca[0] not in rows_ or cb[0] not in rows_:
                raise lib.DigaError(f"--relation '{token}': {where} has no row {ca[0] if ca[0] not in rows_ else cb[0]}")
            i, j = rows_.index(ca[0]), rows_.index(cb[0])
            if j < i:
                raise lib.DigaError(f"--relation '{token}': {cb[0]} comes before {ca[0]}")
            return [(f"{part}{r}/{col}", None) for r in rows_[i:j + 1]]
        if "/" not in token:
            if not hcol:
                raise lib.DigaError(f"--relation '{token}': name the column (rNNN/col)")
            token = f"{token}/{hcol}"
        return [(token, dig)]

    for name, terms in sides.items():
        out = []
        for t in terms:
            tok = t["token"]
            if re.fullmatch(r"\(?[\d][\d.,$ ]*\d\)?|\d", tok):
                v = numfmt.value(tok.strip("()"), fmt)
                if v is None:
                    raise lib.DigaError(f"--relation: '{tok}' is not a figure as this book prints them")
                out.append({**t, "number": tok, "value": Fraction(str(v)) if isinstance(v, float) else Fraction(v)})
                continue
            for ref, dig in cell(tok):
                e, s, r, c, text = settles._cell(el, st, ref, far)
                full = f"{e.ref}/{r}/{c}"
                stored = None
                if e.ref == el.ref and overrides and (r, c) in overrides:
                    stored, text = text, str(overrides[(r, c)])
                if full not in cells:
                    use = settles.restored(e, s, r, c) if "?" in text and not (e.ref == el.ref and (r, c) == (hrow, hcol)) else None
                    cells[full] = {"text": text, "row": r, "col": c, "restored": use, "_e": e, "_s": s,
                                   **({"stored": stored} if stored is not None and stored != text else {})}
                out.append({**t, "ref": full, "cell": _short_ref(el, full), "digit": dig})
        sides[name] = out
    if tol:
        # judge 0338: how far the sides may be apart is dig-a's to bound. A printed figure is uncertain by half a unit of its last
        # place where it is rounded: a mean the relation multiplies back by its count (10*moy), or one printed in a stated
        # multiple unit whose sums hereabouts do not close to the unit (across.rounding, asked of the total where the right side is
        # one cell: a block and its total are rounded or exact together). A plain sum of figures printed as they stand is exact.
        # judge 35f2: a factor alone grants nothing (an exact figure doubled would have got ±1): the term is a mean when its factor
        # is the number of figures on the other side (a mean times its count), or its column's head or its line says mean
        from . import across
        terms_ = [t for s_ in sides.values() for t in s_ if "ref" in t]
        right = [t for t in sides["right"] if "ref" in t]
        anchor = cells[right[0]["ref"]] if len(right) == 1 and len(sides["right"]) == 1 else None
        memo_r: dict = {}

        def rounded(full):
            c_ = anchor or cells[full]
            k_ = (str(c_["_e"].ref), c_["col"])
            if k_ not in memo_r:
                try:
                    memo_r[k_] = across.rounding(c_["_e"], c_["_s"], c_["col"], fmt)
                except Exception:          # noqa: BLE001  (a part that cannot be judged: not rounded)
                    memo_r[k_] = (False, "it cannot be told whether its figures are rounded")
            return memo_r[k_]
        allowed = Fraction(0)
        plain = {name: [t for t in side if "ref" in t and t.get("digit") is None and abs(t["factor"]) == 1] for name, side in sides.items()}

        def is_mean(t, side):
            c_ = cells[t["ref"]]
            if abs(t["factor"]) == len(plain["right" if side == "left" else "left"]):
                return True
            s_ = c_["_s"]
            head = [str(x.get("name") or "") for x in s_.get("columns") or [] if x["id"] == c_["col"]]
            head += [str(h.get("text") or "") for h in s_.get("header") or [] if c_["col"] in (h.get("cols") or [])]
            line = [str(v) for v in (s_["rows"].get(c_["row"]) or {}).values() if v and not re.search(r"\d", str(v))]
            return any(MEAN_WORDS.search(x) for x in head + line)
        for name, side in sides.items():
            for t in side:
                if "ref" not in t or t.get("digit") is not None:
                    continue
                u_ = settles._unit(cells[t["ref"]]["text"].replace("?", "0"), fmt)
                if abs(t["factor"]) != 1:
                    if is_mean(t, name) or rounded(t["ref"])[0]:
                        allowed += abs(t["factor"]) * u_ / 2
                elif rounded(t["ref"])[0]:
                    allowed += u_ / 2
        if tol > allowed:
            why_not = next((w for ok_, w in memo_r.values() if not ok_), "")
            raise lib.DigaError(f"--relation '{expr}': ±{_num(tol)} is more than rounding can make here: at most ±{_num(allowed)} (half a "
                                 "unit of its last place for each figure that is rounded: a mean the relation multiplies back by its "
                                 "count, the factor being the number of figures on the other side, or its head or line saying mean; one "
                                 "printed in a stated multiple unit whose sums do not close to the unit hereabouts)"
                                 + (f"; {why_not}" if why_not else "") + ". A sum that is off is said so: \"… = TOTAL + 30\"")
    # each cell: a fixed value, a list of readings (held digits), or free (a figure the print does not show at all: '?')
    fixed, var, free = {}, {}, None
    for full, c in cells.items():
        text = c["text"].strip()
        if c["restored"] is not None and "?" not in str(c["restored"]):
            v = numfmt.value(str(c["restored"]), fmt)
            if v is not None:
                fixed[full] = (Fraction(str(v)) if isinstance(v, float) else Fraction(v), str(c["restored"]), "restored")
                continue
        if text == "?":
            if free is not None:
                raise lib.DigaError(f"--relation: two figures the print does not show at all ({_short_ref(el, free)}, "
                                     f"{_short_ref(el, full)}): one equation cannot give both; hold one in its printed form first")
            free = full
            continue
        if "?" in text:
            rs = _readings(text, fmt)
            if not rs:
                raise lib.DigaError(f"--relation: {_short_ref(el, full)} '{text}' reads as no figure whatever its held digits are")
            var[full] = rs
            continue
        v = numfmt.value(text, fmt)
        if v is None:
            if text in _BLANK or text in set(getattr(fmt, "none", ()) or ()) or re.fullmatch(r"[.\s…·]+", text):     # leader dots: no figure
                fixed[full] = (Fraction(0), text, "blank")
                continue
            raise lib.DigaError(f"--relation: {_short_ref(el, full)} reads '{text}', not a figure (a blank or a dash counts as nothing)")
        fixed[full] = (Fraction(str(v)) if isinstance(v, float) else Fraction(v), text, "clear")
    for t in (x for s in sides.values() for x in s):
        if t.get("digit") is not None and t["ref"] == free:
            raise lib.DigaError(f"--relation: {t['cell']}[{t['digit']}]: the cell shows no digit at all; name the whole cell")
        if t.get("digit") is not None:
            txt = cells[t["ref"]]["text"]
            ds = _digits_of(txt)
            if not -len(ds) <= t["digit"] < len(ds):
                raise lib.DigaError(f"--relation: {t['cell']} '{txt}' has {len(ds)} digits; [{t['digit']}] is none of them")
    keys = list(var)
    tries = 1
    for k in keys:
        tries *= len(var[k])
    if tries > _MAX_TRIES:
        raise lib.DigaError(f"--relation: {tries} readings of the held digits ({', '.join(_short_ref(el, k) + ' ' + repr(cells[k]['text']) for k in keys)}) "
                             "are too many to try; settle some cells first (on their own, or by another relation) and they count as settled")

    def val_of(t: dict, pick: dict, fv: Fraction | None) -> Fraction | None:
        if "number" in t:
            return t["value"]
        ref = t["ref"]
        if t.get("digit") is not None:
            txt = pick.get(ref) or fixed[ref][1]
            ch = txt[_digits_of(txt)[t["digit"]]]
            return Fraction(int(ch))
        if ref == free:
            return None
        if ref in pick:
            return dict(var[ref])[pick[ref]]
        return fixed[ref][0]

    sign = {"left": 1, "right": -1}
    free_coef = sum(sign[s] * t["sign"] * t["factor"] for s, ts in sides.items() for t in ts if t.get("ref") == free and t.get("digit") is None) if free else 0
    if free and free_coef == 0:
        raise lib.DigaError(f"--relation: {_short_ref(el, free)} stands on both sides and cancels out")
    sols: list[dict] = []
    nsol = 0
    like = _like_of(el, st, cells[free]["col"]) if free else None
    for combo in itertools.product(*[[r for r, _v in var[k]] for k in keys]):
        pick = dict(zip(keys, combo))
        tot = Fraction(0)
        for s, ts in sides.items():
            for t in ts:
                v = val_of(t, pick, None)
                if v is not None:
                    tot += sign[s] * t["sign"] * t["factor"] * v
        if free and tol:
            raise lib.DigaError(f"--relation '{expr}': with ±{_num(tol)} the relation does not fix {_short_ref(el, free)}; it can only back a "
                                 "value given, not find one (hold the cell, or give its value)")
        if free:
            fv = -tot / free_coef
            if fv < 0 or fv.denominator != 1:
                continue
            pick = {**pick, free: numfmt.regroup(str(int(fv)), like, fmt)}
        elif abs(tot) > tol:
            continue
        nsol += 1
        if len(sols) < 5000:
            sols.append(pick)
    if not nsol:
        raise lib.DigaError(_false(el, sides, fixed, var, free, cells, fmt, expr))
    unknown = keys + ([free] if free else [])
    unknowns, pins = {}, {}
    for k in unknown:
        texts = sorted({p[k] for p in sols}, key=lambda t: (len(t), t))
        u: dict = {"cell": _short_ref(el, k), "printed": cells[k]["text"], "count": len(texts)}
        if len(texts) <= 12:
            u["values"] = texts
        vals = sorted(texts, key=lambda t: numfmt.value(t, fmt) or 0)
        u["from"], u["to"] = vals[0], vals[-1]
        widths = {len(_digits_of(t)) for t in texts}
        if len(widths) == 1:
            n = widths.pop()
            per = [sorted({t[_digits_of(t)[i]] for t in texts}) for i in range(n)]
            u["digits"] = ["".join(p) for p in per]
            shown = cells[k]["text"]
            for i, p in enumerate(per):
                hidden = k == free or shown[_digits_of(shown)[i]] == "?"
                if hidden and len(p) == 1:
                    pins[f"{_short_ref(el, k)}[{i}]"] = p[0]
        unknowns[_short_ref(el, k)] = u
    view = lambda t: ({"number": t["number"], "value": _num(t["value"])} if "number" in t else
                      {"cell": t["cell"], "ref": t["ref"], **({"digit": t["digit"]} if t.get("digit") is not None else {}),
                       "printed": cells[t["ref"]]["text"],
                       "state": ("free" if t["ref"] == free else "held" if t["ref"] in var else fixed[t["ref"]][2]),
                       **({"value": fixed[t["ref"]][1]} if t["ref"] in fixed and fixed[t["ref"]][2] == "restored" else {})})
    out = {"kind": "relation", "expr": " ".join(str(expr).split()),
           "left": [{"sign": t["sign"], **({"factor": _num(t["factor"])} if t["factor"] != 1 else {}), **view(t)} for t in sides["left"]],
           "right": [{"sign": t["sign"], **({"factor": _num(t["factor"])} if t["factor"] != 1 else {}), **view(t)} for t in sides["right"]],
           "holds": True, "solutions": nsol, **({"within": _num(tol)} if tol else {})}
    if unknowns:
        out["unknowns"] = unknowns
        out["reduced"] = _reduced(el, sides, sign, fixed, var, free, cells, pins, fmt, like, hcol)
    if pins:
        out["pins"] = pins
    return out


def _num(x: Fraction):
    return x.numerator if x.denominator == 1 else float(x)


def _like_of(el, st: dict, col: str) -> str:
    """A clear figure of the column, longest first, to write a computed figure the way the column prints them."""
    best = ""
    for cells in st["rows"].values():
        t = str(cells.get(col) or "")
        if "?" not in t and re.search(r"\d", t) and len(t) > len(best):
            best = t
    return best or "0"


def _show(x: Fraction, fmt, like: str | None = None) -> str:
    if x.denominator != 1:
        return f"{float(x):g}"
    n = abs(x.numerator)
    if like:
        s = numfmt.regroup(str(n), like, fmt)
    elif fmt.parts:            # a parted figure (réis: 2.390$520) in its smallest unit, written in its marks
        sep = (fmt.thousands or (".",))[0]
        s = numfmt.regroup(str(n), "1" + sep + "000" + "".join(m + "0" * len(str(r - 1)) for m, r in fmt.parts), fmt)
    else:                      # grouped as the book prints its figures (a point, a space, a comma)
        sep, s = (fmt.thousands or ("",))[0], str(n)
        if sep and n >= 1000:
            g = []
            while len(s) > 3:
                g.insert(0, s[-3:])
                s = s[:-3]
            s = sep.join([s] + g)
    return ("-" if x < 0 else "") + s


def _reduced(el, sides, sign, fixed, var, free, cells, pins, fmt, like, hcol=None) -> str:
    """The relation as the held digits and the figure not shown stand in it: the clear cells summed, the digits settled put in.
    'r016 + r017[-1] + r018[-1] = 194' for Mappas pdf 87."""
    const = Fraction(0)
    coef: dict = {}
    for s, ts in sides.items():
        for t in ts:
            f = sign[s] * t["sign"] * t["factor"]
            if "number" in t:
                const += f * t["value"]
                continue
            ref = t["ref"]
            if ref == free and t.get("digit") is None:
                coef[(ref, None)] = coef.get((ref, None), 0) + f
                continue
            if ref in var:
                txt = cells[ref]["text"]
                ds = _digits_of(txt)
                if t.get("digit") is not None:
                    i = t["digit"] % len(ds)
                    if txt[ds[i]] == "?" and f"{_short_ref(el, ref)}[{i}]" not in pins:
                        coef[(ref, i)] = coef.get((ref, i), 0) + f
                    else:
                        const += f * int(pins.get(f"{_short_ref(el, ref)}[{i}]", txt[ds[i]]))
                    continue
                # the cell as its digits: the shown and settled ones in the constant, each held one a term of its place value
                base = list(txt)
                for i, p in enumerate(ds):
                    if txt[p] == "?":
                        base[p] = pins.get(f"{_short_ref(el, ref)}[{i}]", "0")
                b = numfmt.value("".join(base), fmt)
                const += f * (Fraction(str(b)) if isinstance(b, float) else Fraction(b or 0))
                for i, p in enumerate(ds):
                    if txt[p] == "?" and f"{_short_ref(el, ref)}[{i}]" not in pins:
                        one = list(base)
                        one[p] = "1"
                        o = numfmt.value("".join(one), fmt)
                        place = (Fraction(str(o)) if isinstance(o, float) else Fraction(o or 0)) - (Fraction(str(b)) if isinstance(b, float) else Fraction(b or 0))
                        coef[(ref, i)] = coef.get((ref, i), 0) + f * place
                continue
            v = fixed[ref][0] if t.get("digit") is None else int(fixed[ref][1][_digits_of(fixed[ref][1])[t["digit"]]])
            const += f * v
    terms = [(k, c) for k, c in coef.items() if c != 0]
    if terms and terms[0][1] < 0:
        terms = [(k, -c) for k, c in terms]
        const = -const
    parts = []
    cols = {cells[r]["col"] for r in cells}
    for n, ((ref, i), c) in enumerate(terms):
        nm = _short_ref(el, ref)
        if nm.count("/") == 1 and (nm.split("/")[1] == hcol or len(cols) == 1):     # a cell of the record's column: its row names it
            nm = nm.split("/")[0]
        if i is not None:
            nd = len(_digits_of(cells[ref]["text"]))
            nm += f"[{i - nd}]"
        mag = abs(c)
        word = (nm if mag == 1 else f"{_num(mag)}×{nm}")
        parts.append(word if n == 0 else (" + " if c > 0 else " - ") + word)
    return "".join(parts) + " = " + _show(-const, fmt, like)


def _cells_arg(el, refs: list, first) -> str:
    """Cells as `dig-a crossread` takes them: the first in full, the next of the same element as rNNN/col; proposed cells first."""
    refs = sorted(refs, key=lambda k: (k not in first, refs.index(k)))
    out, prev = [], None
    for k in refs:
        here = k.rsplit("/", 2)[0]
        out.append(k if prev != here else "/".join(k.rsplit("/", 2)[1:]))
        prev = here
    return " ".join(out)


def _false(el, sides, fixed, var, free, cells, fmt, expr) -> str:
    """Why a relation does not hold, with the numbers and the values it used: a cell a correction proposes is counted as proposed (its
    stored figure said beside), the others as stored (Indisch 1940 XII-1-b: a fix's refusal said "as stored" for the new figure)."""
    from . import guide

    def total(side, values):
        t = Fraction(0)
        for x in sides[side]:
            if "number" in x:
                t += x["sign"] * x["factor"] * x["value"]
            elif x.get("ref") in values and x.get("digit") is None:
                t += x["sign"] * x["factor"] * values[x["ref"]][0]
            elif x.get("ref") in values:
                txt = values[x["ref"]][1]
                t += x["sign"] * x["factor"] * int(txt[_digits_of(txt)[x["digit"]]])
        return t
    proposed = {k: c for k, c in cells.items() if "stored" in c}
    used = ("with " + ", ".join(f"{_short_ref(el, k)} as proposed ('{c['text']}'; stored '{c['stored']}')" for k, c in proposed.items())
            + " and the other cells as stored") if proposed else "with the cells as stored"
    rule = ("a relation is checked over the cells as they will stand"
            + (" (the figure you propose in place of the stored one)" if proposed else "") + ": it must close exactly (R114)")
    blank = [_short_ref(el, k) for k, v in fixed.items() if v[2] == "blank"]
    blanks = (f", counting {', '.join(blank)} as nothing (blank: is the figure in another column? name it rNNN/col)" if blank else "")
    if not var and not free:
        lo, hi = total("left", fixed), total("right", fixed)
        why = (f"--relation '{expr}' does not hold {used}: the left side is {_show(lo, fmt)} and the right side {_show(hi, fmt)} "
               f"(left - right = {_show(lo - hi, fmt)}){blanks}")
        before = dict(fixed)
        for k, c in proposed.items():
            v = numfmt.value(c["stored"], fmt)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and k in before:
                before[k] = (Fraction(str(v)) if isinstance(v, float) else Fraction(v), c["stored"], "clear")
            else:
                before = None
                break
        if proposed and before is not None:
            blo, bhi = total("left", before), total("right", before)
            why += (f"; with the stored figure{'s' if len(proposed) > 1 else ''} it is {_show(blo, fmt)} and {_show(bhi, fmt)} "
                    f"(left - right = {_show(blo - bhi, fmt)})")
        lhs, _, rhs = " ".join(str(expr).split()).partition("=")
        d = lo - hi
        nxt = [f"a sum that is off is a relation too, by how much: --relation \"{lhs.strip()} = {rhs.strip()} "
               f"{'+' if d > 0 else '-'} {_show(abs(d), fmt)}\"",
               "or look again at the cells it takes: dig-a crossread " + _cells_arg(el, [k for k in fixed if fixed[k][2] != "blank"], proposed)]
        return guide.teach(rule, why, nxt)
    held = ", ".join(f"{_short_ref(el, k)} '{cells[k]['text']}'" for k in list(var) + ([free] if free else []))
    why = (f"--relation '{expr}' does not hold for any reading of the held digits ({held}), {used}; the clear cells give the left "
           f"side {_show(total('left', fixed), fmt)} and the right {_show(total('right', fixed), fmt)} before them{blanks}")
    return guide.teach(rule, why, ["look again at the cells, or at which lines the relation takes (rA..rB, rNNN/col)"])


# ---- the fact ----------------------------------------------------------------------------------------------------------------------

def key_candidates(el, st: dict, row: str | None, col: str | None, text: str | None, cands: list[str], fmt=None) -> str | None:
    """--candidates that are readings of a footnote key, not of the figure (a raised key blob that may be 4 or 5): each candidate a key
    or mark alone ('^4^|^5^', '4)|5)', '^*^|^4^'), or the cell's whole print with only its key read otherwise ('^4^ 123|^5^ 123'). Checked
    against the cell: a key must be set aside there or written in its text. Returns the key as it stands, or None when the
    candidates are not key readings (they are then checked as the figure's)."""
    from . import printed as P
    if not (row and col) or len(cands) < 2:
        return None
    rd = [P.read(c, fmt=fmt) for c in cands]
    here = P.read(text or "", fmt=fmt)
    alone = all((x.keys or x.marks) and not x.figure and not x.words for x in rd)
    whole = all((x.keys or x.marks) and x.figure == here.figure and x.words == here.words for x in rd) and bool(here.figure)
    if not (alone or whole):
        return None
    key = el.keys(st).get((row, col)) or "".join(f"^{k}^" for k in (*here.keys, *here.marks))
    if not key:
        raise lib.DigaError(f"--candidates '{'|'.join(cands)}' are readings of a footnote key, and {row}/{col} has none set aside or "
                             f"written ('{text}'): set the key as it shows first (dig-a key {el.ref}/{row}/{col} --set \"^?^\" --seen …), "
                             f"then name what it may be")
    return key


def build(el, st: dict, row: str | None, col: str | None, act: str, value: str | None, spec: dict | None,
          claims: list | None = None, overrides: dict | None = None, uses: bool = False) -> dict | None:
    """The fact an agent records, checked against the stored cells. None when the agent gave no field and no claim, except with `uses`
    (a value to use, decide/hold): a value that gives digits where the cell shows `?` always gets its digits recorded, the same rule
    with fields or words alone (judge cfee): a digit nothing settles is `guessed`, and the act `suggested`."""
    from . import settles
    printed = str((st["rows"].get(row) or {}).get(col) or "") if row and col else None
    if overrides and (row, col) in overrides:
        printed = str(overrides[(row, col)])
    if not spec and not claims and not (uses and printed and "?" in printed and value and value != printed and re.search(r"\d", value)):
        return None
    spec = dict(spec or {})
    assert act in ACTS, act
    fmt = numfmt.of(el.ref.slug, el.ref)
    ev: list[dict] = []
    for x in spec.get("relation") or []:
        ev.append({"id": f"e{len(ev) + 1}", **relation(el, st, x, (row, col), overrides)})
    for x in spec.get("same") or []:
        ref, eq, want = str(x).partition("=")
        e_, s_, r_, c_, text = settles._cell(el, st, ref.strip())
        if (e_.ref, r_, c_) == (el.ref, row, col):
            raise lib.DigaError("--same names the cell itself; name another place where the same figure is printed")
        want = want.strip() or value
        if want is not None and "?" not in text and not settles.fits_print(want, text, fmt) and settles._fold(text) != settles._fold(want):
            raise lib.DigaError(f"--same {ref.strip()}: that cell prints '{text}', not '{want}'")
        ev.append({"id": f"e{len(ev) + 1}", "kind": "same", "cell": _short_ref(el, f"{e_.ref}/{r_}/{c_}"), "ref": f"{e_.ref}/{r_}/{c_}",
                   "text": text, "holds": "?" not in text})
    for x in spec.get("crop") or []:
        ev.append(_crop(x, len(ev) + 1))
        if ev[-1].get("untold"):           # "cannot be told" is said from a crop that can show a digit of this scan (settles.untold_dpi)
            need = settles.untold_dpi(el.ref.slug, el.ref.page)
            if ev[-1]["dpi"] < need:
                raise lib.DigaError(f"--crop '{x}': a digit cannot be told ([k]=?) only on a crop at {need} dpi or more"
                                     + (f" (this page's scan is about {settles.scan_dpi(el.ref.slug, el.ref.page)} dpi)"
                                        if settles.scan_dpi(el.ref.slug, el.ref.page) else "")
                                     + f", and this one is at {ev[-1]['dpi']}: dig-a view {el.ref}" + (f"/{row}/{col}" if row and col else "")
                                     + f" --dpi {need}, then say what that crop shows")
    for r, v in (spec.get("read") or {}).items():
        ev.append({"id": f"e{len(ev) + 1}", "kind": "read", "reader": str(r), "value": str(v)})
    cands = [str(c) for c in spec.get("candidates") or []]
    other = None
    m = re.match(r"\s*((?:p0*\d+/[\w.\-]+/)?r\d+/\w+)\s*=\s*(.*)$", cands[0]) if cands else None
    if m:
        # R132 (ratio-62-110: a total's doubt could not name the line that would close it): the readings the print leaves of ANOTHER
        # cell, `--candidates "r044/cs_val=20.375|29.375"`: checked against what that cell shows, kept with its name; that cell's own
        # evidence then takes them as values named for it (aligned.named_values) and says what each does to its sums
        e_, _s, r_, c_, text_o = settles._cell(el, st, m.group(1))
        other = {"cell": _short_ref(el, f"{e_.ref}/{r_}/{c_}"), "ref": f"{e_.ref}/{r_}/{c_}", "printed": text_o}
        cands = [m.group(2).strip(), *cands[1:]]
        if len(cands) < 2:
            raise lib.DigaError("--candidates: two readings or more, joined by | (\"r044/cs_val=20.375|29.375\")")
        nd = len(_digits_of(text_o))
        for c in cands:
            if text_o.strip() != "?" and (len(_digits_of(c)) != nd or not settles.fits_print(text_o, c, fmt) and len(c) != len(text_o)):
                raise lib.DigaError(f"--candidates: '{c}' is not a reading of what {other['cell']} shows ('{text_o}'): the same digits "
                                     "and marks, a held or look-alike digit read otherwise")
        ev.append({"id": f"e{len(ev) + 1}", "kind": "candidates", "values": cands, **other})
        cands = []
    kc = key_candidates(el, st, row, col, printed, cands, fmt) if cands else None
    if kc:
        ev.append({"id": f"e{len(ev) + 1}", "kind": "candidates", "of": "key", "values": cands, "key": kc})
        cands = []
    if cands:
        if len(cands) < 2:
            raise lib.DigaError("--candidates: two readings or more, joined by | (\"139.381|130.381\")")
        if printed and printed.strip() != "?":
            nd = len(_digits_of(printed))
            for c in cands:
                if len(_digits_of(c)) != nd or not settles.fits_print(printed, c, fmt) and len(c) != len(printed):
                    whole = [_filled(printed, x) for x in cands]
                    raise lib.DigaError(f"--candidates: '{c}' is not a reading of what the cell shows ('{printed}'): the same digits "
                                         "and marks, a held or look-alike digit read otherwise"
                                         + (f" (each the whole figure: --candidates \"{'|'.join(whole)}\")" if all(whole) else ""))
        ev.append({"id": f"e{len(ev) + 1}", "kind": "candidates", "values": cands,
                   **({"chosen": value} if value in cands else {})})
    for c in claims or []:
        ev.append({"id": f"e{len(ev) + 1}", "kind": "claim", "claim": c, "says": settles.say(c)})
    fact = {"act": act, "value": value, "printed": printed, "evidence": ev, "text": spec.get("text")}
    if row and col:
        d = _digit_status(el, row, col, printed, value, ev, cands, act)
        if d:
            fact["digits"] = d
            if any(x["status"] == "guessed" for x in d) and act in ("held", "settled", "kept", "checked"):
                fact["act"] = "suggested"          # a value to use meanwhile with a digit nothing settles: a suggestion, said so
            elif any(x["status"] == "seen" for x in d) and act in ("held", "settled"):
                fact["act"] = "seen"               # a digit only the agent's eyes give (a crop it named), no print settles it (R112)
    return fact


def _filled(printed: str, digits: str) -> str | None:
    if not digits.isdigit() or len(digits) != printed.count("?"):
        return None
    it = iter(digits)
    return re.sub(r"\?", lambda _m: next(it), printed)


def _digit_status(el, row, col, printed: str | None, value: str | None, ev: list, cands: list, act: str) -> list | None:
    """Each digit of the value: sure, settled (by), seen (by a crop that names it), guessed (given where the print shows none, and
    nothing given settles it), held (can). Refuses a digit a relation or a crop says is otherwise."""
    if not value or not re.search(r"[\d?]", value) or printed is None:
        return None
    me = f"{row}/{col}"
    free = printed.strip() == "?"
    if "?" not in printed and "?" not in value and not cands:
        return None
    vd = _digits_of(value)
    if not free:
        pd = _digits_of(printed)
        if len(pd) != len(vd):          # another figure than the print's shape (a correction, a suggestion): no digit lines up
            return None
    rel = [e for e in ev if e["kind"] == "relation"]
    whole = [e["id"] for e in ev if e["kind"] in ("same", "claim")]
    seen_at: dict = {}            # digit -> [(crop id, the digit it saw)]: only digits a crop names
    for e in ev:
        for d in e.get("digits") or [] if e["kind"] == "crop" else []:
            if not -len(vd) <= d["at"] < len(vd):
                raise lib.DigaError(f"{me}: the crop {e['id']} names digit [{d['at']}], and '{value}' has {len(vd)} digits (0 to {len(vd) - 1}, "
                                     "or -1 for the last)")
            seen_at.setdefault(d["at"] % len(vd), []).append((e["id"], d["char"]))
    out = []
    for i, p in enumerate(vd):
        ch = value[p]
        shown = None if free else printed[_digits_of(printed)[i]]
        can = None
        by = []
        for e in rel:
            u = (e.get("unknowns") or {}).get(me)
            if not u:
                continue
            if free and u.get("digits") is None:
                lo, hi = u["from"], u["to"]
                raise lib.DigaError(f"{me}: the relation {e['id']} leaves {lo} to {hi}, figures of different lengths; '{value}' says "
                                     "how many digits: hold it as the print shows it")
            if u.get("digits") is not None and len(u["digits"]) != len(vd):
                raise lib.DigaError(f"{me}: the relation '{e['expr']}' leaves {u['from']} to {u['to']} ({len(u['digits'])} digits); "
                                     f"'{value}' has {len(vd)}")
            if u.get("digits") is not None:
                allowed = u["digits"][i]
                if ch != "?" and ch not in allowed:
                    raise lib.DigaError(f"{me}: digit {i} of '{value}' is {ch}, and the relation '{e['expr']}' leaves "
                                         f"{'/'.join(allowed)} there ({u['from']} to {u['to']})")
                if len(allowed) == 1:
                    by.append(e["id"])
                can = allowed if can is None else "".join(x for x in can if x in allowed)
        if cands:
            cd = sorted({c[_digits_of(c)[i]] for c in cands if len(_digits_of(c)) == len(vd)})
            if len(cd) > 1:
                can = "".join(cd) if can is None else "".join(x for x in can if x in cd)
        crops = []
        for cid, c in seen_at.get(i, []):
            if ch != "?" and c != ch:
                raise lib.DigaError(f"{me}: the crop {cid} saw {c} at digit {i}, and '{value}' has {ch} there")
            crops.append(cid)
        if shown not in (None, "?"):
            out.append({"at": i, "char": ch, "status": "sure"})
            continue
        if ch == "?":
            out.append({"at": i, "char": "?", "status": "held", **({"can": can} if can is not None else {})})
            continue
        if by or whole:
            out.append({"at": i, "char": ch, "status": "settled", "by": by + whole})
        elif crops:
            out.append({"at": i, "char": ch, "status": "seen", "by": crops})
        else:             # given where the print shows none and nothing settles it: kept as a guess, said so (judge cfee: not refused)
            out.append({"at": i, "char": ch, "status": "guessed", **({"can": can} if can is not None else {})})
    return out


def recheck(el, st: dict, fact: dict | None, row: str | None = None, col: str | None = None) -> dict | None:
    """The fact as it is shown now: each relation checked again against the cells as they are (`holds_now`)."""
    if not fact:
        return fact
    out = dict(fact)
    evs = []
    for e in fact.get("evidence") or []:
        if e.get("kind") == "relation":
            try:
                relation(el, st, e["expr"], (row, col))
                e = {**e, "holds_now": True}
            except lib.DigaError:
                e = {**e, "holds_now": False}
            except Exception:          # noqa: BLE001 (a cell renamed or gone: shown as it was recorded)
                e = {**e, "holds_now": None}
        evs.append(e)
    out["evidence"] = evs
    return out


def say(fact: dict | None) -> str:
    """The fact in a few words, for a line of text (a decision with no text of its own, the timeline, a terminal)."""
    if not fact:
        return ""
    bits = []
    for e in fact.get("evidence") or []:
        k = e.get("kind")
        if k == "relation":
            bits.append(e.get("reduced") or e.get("expr"))
        elif k == "same":
            bits.append(f"same at {e['cell']} ({e['text']})")
        elif k == "crop":
            bits.append(f"{e['dpi']} dpi: {e['saw']}")
        elif k == "read":
            bits.append(f"{e['reader']} read {e['value']}")
        elif k == "candidates":
            bits.append((f"{e['cell']} " if e.get("cell") else "") + (f"key {e.get('key')} " if e.get("of") == "key" else "")
                        + "reads " + " or ".join(e["values"]))
        elif k == "claim":
            c = e.get("claim") or {}
            bits.append(f"{c.get('kind')} claim checked")
    count = lambda s: sum(1 for d in fact.get("digits") or [] if d["status"] == s)
    settled, seen, guessed, held = count("settled"), count("seen"), count("guessed"), count("held")
    head = f"{fact.get('act')} {fact.get('value')}" if fact.get("value") not in (None, "") else str(fact.get("act"))
    if settled or seen or guessed or held:
        head += " (" + ", ".join(x for x in (f"{settled} digit{'s' * (settled != 1)} settled" if settled else "",
                                              f"{seen} seen" if seen else "", f"{guessed} guessed" if guessed else "",
                                              f"{held} held" if held else "") if x) + ")"
    out = head + (": " + "; ".join(bits) if bits else "")
    if fact.get("text"):
        out += f". {fact['text']}"
    return out
