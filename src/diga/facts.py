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
       'ranges rA..rB, a digit rNNN[-1], numbers as the book prints them; dig-a checks it), --same CELL (the same figure printed there), '
       '--crop "700:[2]=9 the bowl of a 9" (dpi, the digits it shows by place, and what it shows), --read "vlm=59.067" (what a reader read), --candidates "6|0" '
       '(the readings the print leaves), --settled-by, --cites, --why/--evidence codes; or all of them in --fact-file FILE (JSON: '
       '{"relation": [...], "same": [...], "crop": [{"dpi": 700, "saw": "..."}], "read": {"vlm": "..."}, "candidates": [...], "text": "..."})')


def short(text: str | None, flag: str) -> str | None:
    """A free text an agent gives beside the fields: refused when longer than MAX_TEXT, with the fields that hold the rest."""
    if text is None:
        return None
    t = " ".join(str(text).split())
    if len(t) > MAX_TEXT:
        raise lib.FolioError(f"{flag} is {len(t)} characters; at most {MAX_TEXT} (R114). Say it in fields, and keep the text for what no "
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
            raise lib.FolioError(f"--fact-file {path}: not JSON ({e}); {HOW}") from None
        if not isinstance(got, dict) or set(got) - set(KEYS):
            raise lib.FolioError(f"--fact-file {path}: keys are {', '.join(KEYS)}" + (f" (not {', '.join(sorted(set(got) - set(KEYS)))})"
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
        raise lib.FolioError(f"--read '{x}': give READER=VALUE, e.g. vlm=59.067 or ocr=59.667 (what that reader read in this cell)")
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
        raise lib.FolioError(f"--crop '{x}': give DPI:WHAT, e.g. \"700:the hundreds digit has the pinch of a 9\" (the dpi of the crop, "
                             "then what it shows)") from None
    if not 30 <= dpi <= 4800:
        raise lib.FolioError(f"--crop '{x}': {dpi} dpi is no crop's resolution (30 to 4800)")
    # the digits the crop shows, named first: '[2]=9 the bowl of a 9' (digit 2 of the value, from 0; [-1] the last). Only a digit named
    # so counts as seen: 'cannot make it out' marks none (judge cfee)
    named = list(x.get("digits") or []) if isinstance(x, dict) else []
    if not isinstance(x, dict):
        m = re.match(r"\s*((?:\[-?\d+\]\s*=\s*\d\s*[,;]?\s*)+)", saw or "")
        if m:
            named = [{"at": int(a), "char": c} for a, c in re.findall(r"\[(-?\d+)\]\s*=\s*(\d)", m.group(1))]
            saw = saw[m.end():]
    try:
        named = [{"at": int(d["at"]), "char": str(d["char"])} for d in named]
    except (KeyError, TypeError, ValueError):
        raise lib.FolioError(f"--crop '{x}': digits seen are [{{\"at\": 2, \"char\": \"9\"}}] in a fact file, or '[2]=9' before the words") from None
    if any(not re.fullmatch(r"\d", d["char"]) for d in named):
        raise lib.FolioError(f"--crop '{x}': a digit seen is one digit, e.g. [2]=9")
    saw = short(saw.strip(" ,;"), f"--crop '{dpi}:…'")
    if not saw:
        raise lib.FolioError(f"--crop '{x}': say what the crop shows after the colon (and before it the digits it shows: \"700:[2]=9 the "
                             "bowl of a 9\")")
    return {"id": f"e{i}", "kind": "crop", "dpi": dpi, "saw": saw, **({"digits": named} if named else {})}


# ---- a relation: an equation over cells and digits of cells --------------------------------------------------------------------------

_TERM = re.compile(r"\s*([+\-−–])?\s*(?:(\d+(?:[.,]\d+)?)\s*[*×]\s*)?"
                   r"((?:p\d+/[\w.\-]+/)?r\d+(?:/\w+)?(?:\.\.(?:r\d+)(?:/\w+)?)?(?:\[-?\d+\])?|\(?[\d][\d.,$ ]*\d\)?|\d)\s*", re.U)


def _side(text: str, side: str) -> list[dict]:
    out, pos, text = [], 0, text.strip()
    if not text:
        raise lib.FolioError(f"--relation: the {side} side is empty")
    while pos < len(text):
        m = _TERM.match(text, pos)
        if not m or m.end() == pos or (out and not m.group(1)):
            bad = text[pos:pos + 20]
            raise lib.FolioError(f"--relation: cannot read '{bad}' on the {side} side. Terms are cells (r016, r016/lota_o, "
                                 "p72/mappa/r061/valor), ranges of lines (r019..r024), a digit of a cell (r017[-1], the last; r018[0], "
                                 "the first), numbers as the book prints them (5.244), a factor (32*r005), joined by + and -")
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
    this element as it will stand (a correction checked before it is written). Raises FolioError, with the numbers, when it does not."""
    from . import settles
    fmt = numfmt.of(el.ref.slug)
    if str(expr).count("=") != 1:
        raise lib.FolioError(f"--relation '{expr}': one '=' between two sides, e.g. \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\"")
    lhs, rhs = str(expr).split("=")
    sides = {"left": _side(lhs, "left"), "right": _side(rhs, "right")}
    hrow, hcol = here or (None, None)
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
            if len(ca) > 2 or dig is not None:
                raise lib.FolioError(f"--relation '{token}': a range is rA..rB of this table (rA/col..rB), with no digit")
            col = ca[1] if len(ca) == 2 else (cb[1] if len(cb) == 2 else hcol)
            if not col:
                raise lib.FolioError(f"--relation '{token}': name the column (rA/col..rB)")
            if ca[0] not in order or cb[0] not in order:
                raise lib.FolioError(f"--relation '{token}': {el.ref} has no row {ca[0] if ca[0] not in order else cb[0]}")
            i, j = order.index(ca[0]), order.index(cb[0])
            if j < i:
                raise lib.FolioError(f"--relation '{token}': {cb[0]} comes before {ca[0]}")
            return [(f"{r}/{col}", None) for r in order[i:j + 1]]
        if "/" not in token:
            if not hcol:
                raise lib.FolioError(f"--relation '{token}': name the column (rNNN/col)")
            token = f"{token}/{hcol}"
        return [(token, dig)]

    for name, terms in sides.items():
        out = []
        for t in terms:
            tok = t["token"]
            if re.fullmatch(r"\(?[\d][\d.,$ ]*\d\)?|\d", tok):
                v = numfmt.value(tok.strip("()"), fmt)
                if v is None:
                    raise lib.FolioError(f"--relation: '{tok}' is not a figure as this book prints them")
                out.append({**t, "number": tok, "value": Fraction(str(v)) if isinstance(v, float) else Fraction(v)})
                continue
            for ref, dig in cell(tok):
                e, s, r, c, text = settles._cell(el, st, ref)
                full = f"{e.ref}/{r}/{c}"
                if e.ref == el.ref and overrides and (r, c) in overrides:
                    text = str(overrides[(r, c)])
                if full not in cells:
                    use = settles.restored(e, s, r, c) if "?" in text and not (e.ref == el.ref and (r, c) == (hrow, hcol)) else None
                    cells[full] = {"text": text, "row": r, "col": c, "restored": use}
                out.append({**t, "ref": full, "cell": _short_ref(el, full), "digit": dig})
        sides[name] = out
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
                raise lib.FolioError(f"--relation: two figures the print does not show at all ({_short_ref(el, free)}, "
                                     f"{_short_ref(el, full)}): one equation cannot give both; hold one in its printed form first")
            free = full
            continue
        if "?" in text:
            rs = _readings(text, fmt)
            if not rs:
                raise lib.FolioError(f"--relation: {_short_ref(el, full)} '{text}' reads as no figure whatever its held digits are")
            var[full] = rs
            continue
        v = numfmt.value(text, fmt)
        if v is None:
            if text in _BLANK or text in set(getattr(fmt, "none", ()) or ()):
                fixed[full] = (Fraction(0), text, "blank")
                continue
            raise lib.FolioError(f"--relation: {_short_ref(el, full)} reads '{text}', not a figure (a blank or a dash counts as nothing)")
        fixed[full] = (Fraction(str(v)) if isinstance(v, float) else Fraction(v), text, "clear")
    for t in (x for s in sides.values() for x in s):
        if t.get("digit") is not None and t["ref"] == free:
            raise lib.FolioError(f"--relation: {t['cell']}[{t['digit']}]: the cell shows no digit at all; name the whole cell")
        if t.get("digit") is not None:
            txt = cells[t["ref"]]["text"]
            ds = _digits_of(txt)
            if not -len(ds) <= t["digit"] < len(ds):
                raise lib.FolioError(f"--relation: {t['cell']} '{txt}' has {len(ds)} digits; [{t['digit']}] is none of them")
    keys = list(var)
    tries = 1
    for k in keys:
        tries *= len(var[k])
    if tries > _MAX_TRIES:
        raise lib.FolioError(f"--relation: {tries} readings of the held digits ({', '.join(_short_ref(el, k) + ' ' + repr(cells[k]['text']) for k in keys)}) "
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
        raise lib.FolioError(f"--relation: {_short_ref(el, free)} stands on both sides and cancels out")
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
        if free:
            fv = -tot / free_coef
            if fv < 0 or fv.denominator != 1:
                continue
            pick = {**pick, free: numfmt.regroup(str(int(fv)), like, fmt)}
        elif tot != 0:
            continue
        nsol += 1
        if len(sols) < 5000:
            sols.append(pick)
    if not nsol:
        raise lib.FolioError(_false(el, sides, fixed, var, free, cells, fmt, expr))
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
           "holds": True, "solutions": nsol}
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


def _false(el, sides, fixed, var, free, cells, fmt, expr) -> str:
    """Why a relation does not hold, with the numbers."""
    def total(side, pick_lo):
        t = Fraction(0)
        for x in sides[side]:
            if "number" in x:
                t += x["sign"] * x["factor"] * x["value"]
            elif x.get("ref") in fixed and x.get("digit") is None:
                t += x["sign"] * x["factor"] * fixed[x["ref"]][0]
            elif x.get("ref") in fixed:
                txt = fixed[x["ref"]][1]
                t += x["sign"] * x["factor"] * int(txt[_digits_of(txt)[x["digit"]]])
        return t
    if not var and not free:
        lo, hi = total("left", True), total("right", True)
        return (f"--relation '{expr}' does not hold: with the cells as stored the left side is {_show(lo, fmt)} and the right side "
                f"{_show(hi, fmt)} (left - right = {_show(lo - hi, fmt)})"
                + (f", counting {', '.join(_short_ref(el, k) for k, v in fixed.items() if v[2] == 'blank')} as nothing (blank: is the figure "
                   "in another column? name it rNNN/col)" if any(v[2] == "blank" for v in fixed.values()) else "")
                + ". A sum that is off is a relation too: say by how much "
                f"(e.g. 'r001..r010 - r011 = 10'), or look again at the cells")
    held = ", ".join(f"{_short_ref(el, k)} '{cells[k]['text']}'" for k in list(var) + ([free] if free else []))
    blank = [_short_ref(el, k) for k, v in fixed.items() if v[2] == "blank"]
    return (f"--relation '{expr}' does not hold for any reading of the held digits ({held}); the clear cells give the left side "
            f"{_show(total('left', True), fmt)} and the right {_show(total('right', True), fmt)} before them"
            + (f", counting {', '.join(blank)} as nothing (blank: is the figure in another column? name it rNNN/col)" if blank else "")
            + ". Look again at the cells, or at which lines the relation takes")


# ---- the fact ----------------------------------------------------------------------------------------------------------------------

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
    fmt = numfmt.of(el.ref.slug)
    ev: list[dict] = []
    for x in spec.get("relation") or []:
        ev.append({"id": f"e{len(ev) + 1}", **relation(el, st, x, (row, col), overrides)})
    for x in spec.get("same") or []:
        ref, eq, want = str(x).partition("=")
        e_, s_, r_, c_, text = settles._cell(el, st, ref.strip())
        if (e_.ref, r_, c_) == (el.ref, row, col):
            raise lib.FolioError("--same names the cell itself; name another place where the same figure is printed")
        want = want.strip() or value
        if want is not None and "?" not in text and not settles.fits_print(want, text, fmt) and settles._fold(text) != settles._fold(want):
            raise lib.FolioError(f"--same {ref.strip()}: that cell prints '{text}', not '{want}'")
        ev.append({"id": f"e{len(ev) + 1}", "kind": "same", "cell": _short_ref(el, f"{e_.ref}/{r_}/{c_}"), "ref": f"{e_.ref}/{r_}/{c_}",
                   "text": text, "holds": "?" not in text})
    for x in spec.get("crop") or []:
        ev.append(_crop(x, len(ev) + 1))
    for r, v in (spec.get("read") or {}).items():
        ev.append({"id": f"e{len(ev) + 1}", "kind": "read", "reader": str(r), "value": str(v)})
    cands = [str(c) for c in spec.get("candidates") or []]
    if cands:
        if len(cands) < 2:
            raise lib.FolioError("--candidates: two readings or more, joined by | (\"139.381|130.381\")")
        if printed and printed.strip() != "?":
            nd = len(_digits_of(printed))
            for c in cands:
                if len(_digits_of(c)) != nd or not settles.fits_print(printed, c, fmt) and len(c) != len(printed):
                    raise lib.FolioError(f"--candidates: '{c}' is not a reading of what the cell shows ('{printed}'): the same digits "
                                         "and marks, a held or look-alike digit read otherwise")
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
                raise lib.FolioError(f"{me}: the crop {e['id']} names digit [{d['at']}], and '{value}' has {len(vd)} digits (0 to {len(vd) - 1}, "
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
                raise lib.FolioError(f"{me}: the relation {e['id']} leaves {lo} to {hi}, figures of different lengths; '{value}' says "
                                     "how many digits: hold it as the print shows it")
            if u.get("digits") is not None and len(u["digits"]) != len(vd):
                raise lib.FolioError(f"{me}: the relation '{e['expr']}' leaves {u['from']} to {u['to']} ({len(u['digits'])} digits); "
                                     f"'{value}' has {len(vd)}")
            if u.get("digits") is not None:
                allowed = u["digits"][i]
                if ch != "?" and ch not in allowed:
                    raise lib.FolioError(f"{me}: digit {i} of '{value}' is {ch}, and the relation '{e['expr']}' leaves "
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
                raise lib.FolioError(f"{me}: the crop {cid} saw {c} at digit {i}, and '{value}' has {ch} there")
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
            except lib.FolioError:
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
            bits.append("reads " + " or ".join(e["values"]))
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
