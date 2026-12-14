from __future__ import annotations

import itertools
import math
import re
import threading
from fractions import Fraction

from . import checks, lib, numfmt

HELD = re.compile(r"\?")


def _part(el, part: str, memo: dict | None = None):
    if memo is not None and part in memo:
        return memo[part]
    from .element import Element
    e = Element(lib.Ref.parse(f"{el.ref.slug}/{part}")).must_exist()
    got = (e, e.state())
    if memo is not None:
        memo[part] = got
    return got


def _cell(el, st: dict, ref: str, memo: dict | None = None):
    parts = [p for p in str(ref).strip().split("/") if p]
    if len(parts) == 2:
        e, s, (row, col) = el, st, parts
    elif len(parts) == 4:
        e, s = _part(el, f"{parts[0]}/{parts[1]}", memo)
        if e.ref == el.ref:
            s = st
        row, col = parts[2], parts[3]
    else:
        raise lib.DigaError(f"'{ref}': a cell is rNNN/col (this table) or pN/part/rNNN/col (another part of the book)")
    if row not in s["rows"] or col not in s["rows"][row]:
        raise lib.DigaError(f"{e.ref} has no cell {row}/{col}")
    return e, s, row, col, str(s["rows"][row][col] or "")


def fits_print(printed: str, use: str, fmt=None) -> bool:
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt
    seps = "".join(re.escape(m) for m in (fmt.thousands or ())) or "."
    rx = "".join(rf"[^\s][{seps}]?" if ch == "?" else r"\s+" if ch.isspace() else re.escape(ch)
                 for ch in re.sub(r"\s+", " ", str(printed or "").strip()))
    return re.fullmatch(rx, re.sub(r"\s+", " ", str(use or "").strip()), re.I) is not None


AGAINST = ("otherwise", "table", "looked", "printed")
UNTOLD_DPI = 600
_SCAN: dict = {}


def scan_dpi(slug: str, page: int) -> int | None:
    key = (slug, page)
    if key not in _SCAN:
        out = None
        try:
            import pymupdf
            with pymupdf.open(str(lib.blob(slug))) as doc:
                best = 0.0
                for info in doc[page - 1].get_image_info():
                    w_in = (info["bbox"][2] - info["bbox"][0]) / 72.0
                    if w_in > 0 and info.get("width"):
                        best = max(best, info["width"] / w_in)
                out = int(round(best)) or None
        except Exception:
            out = None
        _SCAN[key] = out
    return _SCAN[key]


def untold_dpi(slug: str, page: int) -> int:
    return max(UNTOLD_DPI, scan_dpi(slug, page) or 0)


def _support(whos: list, fam: dict) -> list:
    from . import aligned, glyphs
    fs = {fam.get(w) or (aligned.VISION if str(w).startswith(aligned.THE_TABLE) else None) for w in whos} - {None}
    if glyphs.FAMILY in fs and aligned.OCR in fs:
        fs.discard(glyphs.FAMILY)
    return sorted(fs)


def _recorded(whos: list, fam: dict) -> bool:
    return len(_support(whos, fam)) >= 2


def _family_words(whos: list, fam: dict) -> str:
    return " and ".join(_support(whos, fam)) or "no reader"


def print_says(el, st: dict, row: str, col: str, use: str | None, seen: list | None = None, C=None, own: dict | None = None) -> dict | None:
    from . import aligned, glyphs
    printed = str((st["rows"].get(row) or {}).get(col) or "")
    if "?" not in printed or not re.search(r"\d", printed):
        return None
    fam: dict = {}
    try:
        C = C or aligned.evidence(el, st)
        got = aligned.at_place(printed, use, aligned.readings_of(el, st, row, col, C, fam))
    except Exception:
        got, fam = aligned.at_place(printed, use, []), {}
    if got is None:
        return None
    fam = {w: f for (w, _v), f in fam.items()}
    try:
        got["own"] = glyphs.at_held(C.glyph(row, col), got["at"]) if glyphs.usable(el.ref.slug) else {"state": "none"}
    except Exception:
        got["own"] = {"state": "none"}
    kept = isinstance(own, dict) and bool(own.get("state"))
    if kept:
        got["own_now"], got["own"] = got["own"], own
    own = got["own"]
    against = [d for d, whos in got["other"].items() if _recorded(whos, fam)]
    s_read, s_rec = any(fam.get(w) for w in got["same"]), _recorded(got["same"], fam)
    got["on_record"] = against[0] if len(against) == 1 and not s_rec else None
    got["families"] = {d: _family_words(whos, fam) for d, whos in got["other"].items()}
    if use is None:
        return got
    u = re.findall(r"\d", str(use))
    lk = {"same": [], "other": []}
    named: dict = {}
    untold: dict = {}
    need = untold_dpi(el.ref.slug, el.ref.page)
    for x in aligned.looks_at(el, st, row, col, seen):
        for k in (x.get("untold") or set()) & set(got["at"]):
            if (x.get("dpi") or 0) >= need:
                untold[k] = x
        at = {k: d for k, d in x["digits"].items() if k in got["at"]}
        if not at:
            continue
        if any(d != u[k] for k, d in at.items()):
            lk["other"].append(x)
        else:
            lk["same"].append(x)
            named.update(at)
    got["looked"] = lk
    if untold and all(k in named or k in untold for k in got["at"]):
        got["untold"] = {"at": sorted(untold), "dpi": max(x.get("dpi") or 0 for x in untold.values()),
                         "by": list(dict.fromkeys(x["how"] for x in untold.values()))}
    rec = got["on_record"]
    sure = own.get("state") == "sure"
    if rec is not None:
        m_ = glyphs.usable(el.ref.slug)
        got["confused"] = glyphs.confusion(m_, got["gives"], rec, _support(got["other"][rec], fam))
        got["kind"] = 1 if sure and own["reads"] == got["gives"] else 2 if sure and own["reads"] == rec else 3 if own.get("state") in glyphs.NOT_TOLD else None
        got["gate"] = {"confused": bool(got["confused"]["measured"]), "line": glyphs.line_measured(m_, own.get("cut"))}
        got["contested"] = glyphs.contested_words(m_)
    if lk["other"]:
        got["verdict"] = "looked"
    elif not got["other"]:
        got["verdict"] = "free"
    elif all(k in named for k in got["at"]):
        got["verdict"] = "seen"
    elif rec is not None and got.get("kind") == 1 and (kept or all(got["gate"].values())):
        got["verdict"] = "own"
    elif rec is not None and got.get("kind") == 2:
        got["verdict"] = "printed"
    elif rec is not None and own.get("state") == "unsure" and got.get("untold") and (kept or got["confused"]["measured"]):
        got["verdict"] = "nobody"
    elif rec is not None:
        got["verdict"] = "table" if s_read else "otherwise"
    elif got.get("untold"):
        got["verdict"] = "untold"
    else:
        got["verdict"] = "split" if s_read else "otherwise"
    return got


def _who_reads(by: dict) -> str:
    return "; ".join(f"{d}: {', '.join(dict.fromkeys(who))}" for d, who in by.items())


def print_words(ps: dict) -> str:
    if ps["verdict"] == "looked":
        x = ps["looked"]["other"][0]
        return (f"a look recorded on the cell reads otherwise ({x['how']}: "
                f"{x.get('value') or ', '.join(f'[{k}]={d}' for k, d in x['digits'].items() if k in ps['at'])})")
    if ps["verdict"] == "seen":
        return f"a look named the {ps['gives']} where readings read otherwise ({_who_reads(ps['other'])})"
    if ps["verdict"] == "untold":
        return (f"a look recorded that it cannot be told on a crop at {ps['untold']['dpi']} dpi, where readings read "
                f"{_who_reads(ps['other'])}: no digit is on record there")
    if ps["verdict"] == "own":
        from . import glyphs
        return (f"{glyphs.held_words(ps['own'])}: arithmetic and a reader taught by this book's sums agree, where readings read "
                f"{_who_reads(ps['other'])}, and {(ps.get('confused') or {}).get('words') or 'those readers mix up the two digits in this book'}"
                + (f" ({ps['contested']})" if ps.get("contested") else ""))
    if ps["verdict"] == "nobody":
        from . import glyphs
        return (f"a look recorded that it cannot be told on a crop at {ps['untold']['dpi']} dpi, {glyphs.held_words(ps['own'])}, and "
                f"the {ps['on_record']} on record ({ps['families'][ps['on_record']]}) is no evidence between the two: "
                f"{ps['confused']['words']}. Nobody can tell on this copy")
    if ps["verdict"] == "printed":
        from . import glyphs
        return (f"{ps['on_record']} is on record ({ps['families'][ps['on_record']]}: {_who_reads(ps['other'])}) and "
                f"{glyphs.held_words(ps['own'])}: the print shows {ps['on_record']}" + (f" ({ps['contested']})" if ps.get("contested") else ""))
    rec = ps.get("on_record")
    record = (f": {rec} is on record ({ps['families'][rec]})" if rec is not None else
              ": no digit is on record there (no two families of readers agree on one: one model's readings are one family however "
              "many, and the table's own figure is the family it came from)"
              if ps["verdict"] in AGAINST else "")
    if ps["same"]:
        return f"the readers differ ({ps['gives']}: {', '.join(dict.fromkeys(ps['same']))}; {_who_reads(ps['other'])}){record}"
    if ps["other"] and len(ps["other"]) > 1:
        return f"no reading of the cell reads it ({_who_reads(ps['other'])}){record}"
    if ps["other"]:
        return f"every reading of the cell reads otherwise ({_who_reads(ps['other'])}){record}"
    return "nothing reads another digit"


def put_back(printed: str, ps: dict) -> str | None:
    back = ps.get("on_record") or (next(iter(ps["other"])) if len(ps.get("other") or {}) == 1 else None)
    if not back:
        return None
    d = iter(back)
    return "".join(next(d) if ch == "?" else ch for ch in str(printed))


def not_against_print(el, st: dict, row: str, col: str, use: str, claim: str = "", seen: list | None = None, own: dict | None = None) -> dict | None:
    got = print_says(el, st, row, col, use, seen, own=own)
    if not got or got["verdict"] not in AGAINST:
        return got
    printed = str(st["rows"][row][col])
    ref = f"{el.ref}/{row}/{col}"
    place = "digit " + ", ".join(f"[{k}]" for k in got["at"]) + f" of '{printed}'"
    crop = " ".join(f"[{k}]={use_d}" for k, use_d in zip(got["at"], got["gives"]))
    q = " ".join(f"[{k}]=?" for k in got["at"])
    rec = got.get("on_record")
    back = put_back(printed, got)
    rule = "A sum gives a digit only where the print shows none: it says which figure is true, not which is printed."
    need = untold_dpi(el.ref.slug, el.ref.page)
    if got["verdict"] == "looked":
        raise lib.DigaError(
            f"{ref}: the evidence gives {got['gives']} at {place}, and {print_words(got)}, by {got['looked']['other'][0].get('by')}. "
            f"{rule} Two looks at the print would disagree here, and arithmetic does not choose between them. Keep what the look "
            f"read, or look again and correct the cell with what you see (dig-a fix {ref} --to … --seen \"…\" --crop \"DPI:{crop} …\"); "
            "the gap the sum is left with is recorded on its total.")
    from . import glyphs
    own = got.get("own") or {"state": "none"}
    if got["verdict"] == "printed":
        raise lib.DigaError(
            f"{ref}: the evidence gives {got['gives']} at {place}, and {print_words(got)}. {rule} Three kinds of reader read the "
            f"{rec} (the book's own digits were taught by its closing sums and do not share the other readers' confusions), so no "
            f"look is asked: the cell keeps its ? with the digit on record to use, dig-a decide {ref} --use {back} --settled-by read: "
            f"; dig-a records the sum's gap on its total, with {use} named as what would close it. Only a look that names the "
            f"{got['gives']} on a crop at {need} dpi or more makes the sum's digit a correction (--settled-by {claim or 'sum:…'} "
            f"--crop \"DPI:{crop} what the crop shows\").")
    look = (f"Look at a crop at {need} dpi or more (dig-a view {ref} --dpi {need}). If it shows the {got['gives']}: record that look "
            f"with the claim, dig-a decide {ref} --use {use} --settled-by {claim or 'sum:…'} --crop \"DPI:{crop} what the crop shows\" (a "
            f"look that names the digit is what makes it a correction).")
    see = (f"If you see {'the ' + rec if rec is not None else 'another digit'} on it: the cell takes what is printed (dig-a fix {ref} --to "
           f"{back if rec is not None and back else 'WHAT IS PRINTED'} --seen \"what the crop shows\").")
    cf = got.get("confused") or {}
    if rec is not None and got.get("kind") == 1:
        g = got.get("gate") or {}
        look = (f"{glyphs.held_words(own)[0].upper() + glyphs.held_words(own)[1:]}, as the sum gives it; that spares the look only "
                "where this book's readers are measured to mix up exactly these two digits and its sure line is measured on the book: "
                + ("; ".join(x for x in ((f"{cf.get('words')}: no measured confusion" if not g.get("confused") else ""),
                                         ("its sure line is the floor, the book has too few digits to measure it" if not g.get("line") else "")) if x))
                + (f" ({got['contested']})" if got.get("contested") else "") + ". " + look)
    if rec is not None and own.get("state") == "unsure" and cf.get("measured"):
        cannot = (f"{glyphs.held_words(own)[0].upper() + glyphs.held_words(own)[1:]}, and {cf['words']}: the {rec} on record is "
                  f"what those readers read where the print has {got['gives']}, too. If the digit cannot be told on the crop either, "
                  f"nobody can tell on this copy and the sum gives the value to use, as a stated uncertainty that waits on nobody: "
                  f"dig-a decide {ref} --use {use} --settled-by {claim or 'sum:…'} --crop \"DPI:{q} what is there\" (the cell keeps "
                  "its ?; both digits and who reads which stay on the claim).")
        undone = ""
    elif rec is not None:
        cannot = (f"If the digit cannot be told there: the cell keeps its ? and the digit on record is its value to use, dig-a decide "
                  f"{ref} --use {back} --settled-by read: --crop \"DPI:{q} what is there\" (the readings stay on the claim; nobody "
                  f"writes a digit as seen that nobody saw). Either way dig-a records the sum's gap on its total, with {use} named as "
                  "what would close it."
                  + (f" ({glyphs.held_words(own)[0].upper() + glyphs.held_words(own)[1:]}; {cf.get('words')}: that is no measured "
                     "confusion of the readers on record, so their digit stands.)" if own.get("state") == "unsure" and cf.get("words") else
                     f" ({glyphs.held_words(own)[0].upper() + glyphs.held_words(own)[1:]}: that backs nothing either way.)"
                     if got.get("kind") == 3 else ""))
        undone = (f" The look that could not tell it (a crop at {got['untold']['dpi']} dpi) does not undo that: what is on record is "
                  "what the print shows as far as anyone can read it, and \"cannot tell\" lets no sum, rate or ratio put another "
                  "digit there." if got.get("untold") else "")
    else:
        cannot = (f"If the digit cannot be told there (a blot, a cut, glyphs the scan does not separate): say so with the claim, --crop "
                  f"\"DPI:{q} what is there\": no digit is on record for the place, so the sum then gives it, the cell keeps the ? and "
                  "what was read stays on the claim.")
        undone = ""
    raise lib.DigaError(f"{ref}: the evidence gives {got['gives']} at {place}, and {print_words(got)}."
                         + (" The sum would correct what was read, and a correction takes a look." if got["verdict"] == "table" else "")
                         + f"{undone} {rule} {look} {see} {cannot}")


def _read(el, st: dict, row: str, col: str, use: str, seen: list | None = None, kept: dict | None = None) -> dict:
    from . import aligned, limits
    printed = str(st["rows"][row][col] or "")
    ref = f"{el.ref}/{row}/{col}"
    lim = limits.cells_of(el, st).get((row, col))
    if lim:
        raise lib.DigaError(
            f"read: {ref} is under a stated limit of the source ({limits.describe(lim)}): no reading supplies a digit the scan lost, "
            f"so the cell keeps what is printed ('{printed}') and has no value to use; it is asked of nobody. A crop that shows the "
            f"figure printed whole says so: dig-a limit {el.ref} --whole {row} --seen \"…\", then dig-a fix {ref} --to … "
            "--seen \"…\"")
    got = print_says(el, st, row, col, None, own=kept) if "?" in printed else None
    if not got or not got["other"]:
        raise lib.DigaError(f"read: {ref} ('{printed}') has no digit held that a reading of the cell reads: nothing is on record to use")
    fam: dict = {}
    aligned.readings_of(el, st, row, col, None, fam)
    fam = {w: f for (w, _v), f in fam.items()}
    on = [d for d, whos in got["other"].items() if _recorded(whos, fam)]
    q = " ".join(f"[{k}]=?" for k in got["at"])
    need = untold_dpi(el.ref.slug, el.ref.page)
    if len(on) != 1:
        raise lib.DigaError(
            f"read: no one digit is on record at {', '.join(f'[{k}]' for k in got['at'])} of '{printed}' ({_who_reads(got['other'])}): two "
            "readings of different families must agree on it (the vision model; the OCR engines; another model reader): one model's "
            "readings are one family however many, and the table's own figure is the family it came from. Where the place cannot "
            "be told and nothing is on record, a sum may give the digit: "
            f"--settled-by sum:… --crop \"DPI:{q} what is there\"")
    u = re.findall(r"\d", str(use))
    if "?" in str(use) or len(u) != got["n"] or "".join(u[k] for k in got["at"]) != on[0]:
        raise lib.DigaError(f"read: {_family_words(got['other'][on[0]], fam)} read {on[0]} there "
                             f"({_who_reads({on[0]: got['other'][on[0]]})}), "
                             f"and '{use}' is another value: --use {put_back(printed, {'on_record': on[0]})}")
    untold, other = {}, None
    for x in aligned.looks_at(el, st, row, col, seen):
        for k in (x.get("untold") or set()) & set(got["at"]):
            if (x.get("dpi") or 0) >= need:
                untold[k] = x
        other = other or next((x for k, d in x["digits"].items() if k in got["at"] and d != u[k]), None)
    if other:
        raise lib.DigaError(f"read: a look recorded on the cell reads another digit there ({other['how']}): two readings of the "
                             "print disagree, and neither is taken on the readers' word")
    own = got.get("own") or {}
    backed = own.get("state") == "sure" and own.get("reads") == on[0]
    if not backed and not all(k in untold for k in got["at"]):
        from . import glyphs
        raise lib.DigaError(
            f"read: takes the look that says the digit cannot be told, on a crop at {need} dpi or more: --crop \"DPI:{q} what is "
            f"there\" ({glyphs.held_words(own or {'state': 'none'})}: where they read the digit on record, sure, in the cell's own "
            f"box, no look is asked). If you see the digit on the crop, the cell takes it instead (dig-a fix {ref} --to … --seen "
            "\"what the crop shows\")")
    return {"kind": "read", "cell": ref, "use": str(use), "at": got["at"], "digit": on[0], "families": _family_words(got["other"][on[0]], fam),
            "readers": {d: list(dict.fromkeys(w)) for d, w in got["other"].items()},
            **({"own": _stamped(el, own)} if backed else {}),
            **({"untold": {"at": sorted(untold), "dpi": max(x.get("dpi") or 0 for x in untold.values()),
                           "by": list(dict.fromkeys(x["how"] for x in untold.values()))}} if untold else {})}


def _untold(el, st: dict, row: str, col: str, use: str, seen: list | None = None, kept: dict | None = None) -> dict:
    from . import aligned, glyphs
    printed = str(st["rows"][row][col] or "")
    ref = f"{el.ref}/{row}/{col}"
    if "?" not in printed or re.sub(r"\s+", " ", str(use).strip()) != re.sub(r"\s+", " ", printed.strip()):
        raise lib.DigaError(f"untold: is for a cell that holds a digit nobody can tell, with the cell as it stands as its value: "
                             f"--use \"{printed}\" (it gives no digit; where evidence gives one, name that evidence)")
    C = aligned.evidence(el, st)
    got = print_says(el, st, row, col, None, C=C, own=kept)
    if not got:
        raise lib.DigaError(f"untold: {ref} ('{printed}') holds no digit of a figure")
    q = " ".join(f"[{k}]=?" for k in got["at"])
    need = untold_dpi(el.ref.slug, el.ref.page)
    own = got.get("own") or {"state": "none"}
    if own.get("state") != "unsure":
        raise lib.DigaError(f"untold: {glyphs.held_words(own)}" + (
            ": a reader reads the digit, so it is not one nobody can tell (dig-a readings shows what the evidence makes of it)"
            if own.get("state") == "sure" else ": that backs nothing, and a look that cannot tell the digit stands on the agent's word "
            "alone: it stays a question (the doubt stays open, with what was tried)"))
    if got.get("on_record") is not None:
        back = put_back(printed, got)
        raise lib.DigaError(f"untold: {got['on_record']} is on record at that place ({got['families'][got['on_record']]}): the cell "
                             f"keeps its ? with that digit to use, --use {back} --settled-by read: --crop \"DPI:{q} what is there\"")
    ev = C.cell(row, col)
    g = ev.get("given") or ev.get("against")
    if g:
        raise lib.DigaError(f"untold: a sum of the cell's evidence gives {g['value']} ({g.get('sum')}): that is its value to use, "
                             f"--use {g['value']} --settled-by " + (next((x.get('claim') for x in g['sums'] if x.get('claim')), None) or "sum:…")
                             + f" --crop \"DPI:{q} what is there\"")
    untold, other = {}, None
    for x in aligned.looks_at(el, st, row, col, seen):
        for k in (x.get("untold") or set()) & set(got["at"]):
            if (x.get("dpi") or 0) >= need:
                untold[k] = x
        other = other or next((x for k, d in x["digits"].items() if k in got["at"]), None)
    if other:
        raise lib.DigaError(f"untold: a look recorded on the cell reads a digit there ({other['how']}): the cell takes what was seen")
    if not all(k in untold for k in got["at"]):
        raise lib.DigaError(f"untold: takes the look that says the digit cannot be told, on a crop at {need} dpi or more: --crop "
                             f"\"DPI:{q} what is there\"")
    return {"kind": "untold", "cell": ref, "use": str(use), "at": got["at"], "own": _stamped(el, own),
            "readers": {d: list(dict.fromkeys(w)) for d, w in got["other"].items()},
            "untold": {"at": sorted(untold), "dpi": max(x.get("dpi") or 0 for x in untold.values()),
                       "by": list(dict.fromkeys(x["how"] for x in untold.values()))}}


def print_items(slug: str, pages=None) -> list[dict]:
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
        except lib.DigaError:
            continue
        if st.get("kind") != "table" or st.get("retired"):
            continue
        said, ids = [], []
        for i in st["issues"].values():
            r, c = i.get("row"), i.get("col")
            if not (i.get("open") and r and c and i.get("use") is not None and "?" in str((st["rows"].get(r) or {}).get(c) or "")):
                continue
            if not any(isinstance(x, dict) and x.get("kind") in ARITHMETIC and not (x.get("kind") == "same" and not x.get("scale"))
                       for x in i.get("settles") or []):
                continue
            try:
                ps = print_says(el, st, r, c, str(i["use"]))
            except Exception:
                continue
            if ps and ps["verdict"] in AGAINST:
                back = put_back(str(st["rows"][r][c]), ps)
                said.append(f"{i['id']} {r}/{c} '{st['rows'][r][c]}' to use {i['use']}: at that digit {print_words(ps)}"
                            + (f"; the look that could not tell it (a crop at {ps['untold']['dpi']} dpi) does not undo it: the cell "
                               f"keeps its ? with {back} to use (--use {back} --settled-by read:)"
                               if ps.get("untold") and ps.get("on_record") is not None else ""))
                ids.append(i["id"])
        if said:
            out.append(dict(kind="print", where=str(el.ref),
                            what=f"{len(said)} restorations give, on arithmetic alone, a digit that is read otherwise at its place (a sum "
                                 "says which figure is true, not which is printed): " + "; ".join(said[:4]) + (" …" if len(said) > 4 else ""),
                            fix=f"look at each on a crop at {untold_dpi(slug, el.ref.page)} dpi or more (dig-a view {el.ref}/ROW/COL --dpi "
                                f"{untold_dpi(slug, el.ref.page)}). You see the digit the sum gives: decide it again with the look (dig-a "
                                "decide …/ROW/COL --issue iNNN --use VALUE --settled-by sum:… --crop \"DPI:[k]=d what the crop shows\"). "
                                "You see another digit: the cell takes it (dig-a fix … --to … --seen \"what the crop shows\"). The digit "
                                "cannot be told: the cell keeps its ?; where a digit is on record (two families of readers agree) "
                                "that digit is the value to use (dig-a decide …/ROW/COL --issue iNNN "
                                "--use THAT --settled-by read: --crop \"DPI:[k]=? what is there\") and the sum's gap goes on its total; "
                                "where none is, the sum gives it (the same --crop with the sum's claim)",
                            cells=ids, every=said, show_every=True))
    return out


ARITHMETIC = ("sum", "rate", "ratio", "same")


def _doubted(e, s: dict, r: str, c: str) -> list[str]:
    return [i["id"] for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]


_LOCAL = threading.local()


def _checking() -> list:
    if not hasattr(_LOCAL, "stack"):
        _LOCAL.stack, _LOCAL.memo, _LOCAL.cycles = [], {}, 0
    return _LOCAL.stack


class _Top:
    def __enter__(self):
        self.top = not _checking()
        if self.top:
            _LOCAL.memo, _LOCAL.cycles = {}, 0

    def __exit__(self, *exc):
        if self.top:
            _LOCAL.memo = {}


def restored(e, s: dict, r: str, c: str):
    key = (str(e.ref), r, c)
    with _Top():
        if key in _checking():
            _LOCAL.cycles += 1
            return None
        if key in _LOCAL.memo:
            return _LOCAL.memo[key]
        mine = [i for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]
        uses = {str(i.get("use")) for i in mine}
        if not mine or any(i.get("use") is None or not i.get("settles") for i in mine) or len(uses) != 1:
            _LOCAL.memo[key] = None
            return None
        use, cycles = uses.pop(), _LOCAL.cycles
        _checking().append(key)
        try:
            out = use if all(holds(e, s, r, c, use, cl) for i in mine for cl in i["settles"]) else None
        finally:
            _checking().pop()
        if out is not None or _LOCAL.cycles == cycles:
            _LOCAL.memo[key] = out
        return out


def _sum_doubt_of(e, s: dict, r: str, c: str, total: tuple, parts: set) -> bool:
    mine = [i for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]
    if not mine:
        return False
    for i in mine:
        d = i.get("detail") or {}
        if d.get("cells") and i.get("found_by") in ("block sum", "line sum") and (str(e.ref), r, c) == total:
            if {tuple(str(x).rsplit("/", 2)) for x in d["cells"]} != parts:
                return False
            continue
        if i.get("found_by") != "check:sum" or (str(e.ref), r, c) != total or not d.get("members"):
            return False
        if d.get("axis") == "rows":
            lines = {(str(e.ref), m, d.get("member_col") or c) for m in d["members"]}
        elif d.get("axis") == "columns":
            lines = {(str(e.ref), r, m) for m in d["members"]}
        else:
            return False
        if lines != parts:
            return False
    return True


def _assignments(cells: list, fmt, limit: dict | None = None) -> tuple[int, list, dict]:
    if sum(str(p).count("?") for _s, _k, p, v in cells if v is None) > _JOINT_MAX:
        raise lib.DigaError(f"sum: more than {_JOINT_MAX} digits unread in the cells restored together: too many to try; restore some "
                             f"cells first (on their own, or by another claim) and count them as restored")
    fixed, var, shown = Fraction(0), [], {}
    for sign, key, printed, v in cells:
        if v is not None:
            fixed += sign * _num(v)
            continue
        bits, opts = printed.split("?"), {}
        for combo in itertools.product("0123456789", repeat=len(bits) - 1):
            t = bits[0] + "".join(d + b for d, b in zip(combo, bits[1:]))
            x = numfmt.value(t, fmt)
            if x is not None and (key not in (limit or {}) or 0 <= _num(x) < limit[key]):
                opts.setdefault(_num(x), t)
        shown[key] = opts
        var.append((sign, key, list(opts)))
    den = 1
    for x in [fixed] + [x for _s, _k, o in var for x in o]:
        den = den * x.denominator // math.gcd(den, x.denominator)
    reach: dict = {0: (1, [{}])}
    for sign, key, opts in var:
        nxt: dict = {}
        for acc, (n, ways) in reach.items():
            for x in opts:
                a = acc + sign * int(x * den)
                m, w = nxt.get(a, (0, []))
                nxt[a] = (m + n, w + [{**y, key: x} for y in ways[:6 - len(w)]] if len(w) < 6 else w)
        reach = nxt
    fixed = int(fixed * den)
    n, some = reach.get(-fixed, (0, []))
    return n, some, shown


def _fold(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().rstrip(".").casefold()


def _kept_own(stored: dict | None) -> dict | None:
    k = (stored or {}).get("own") or ((stored or {}).get("nobody") or {}).get("own")
    return k if isinstance(k, dict) and k.get("state") else None


def _stamped(el, own: dict) -> dict:
    from . import glyphs
    m = glyphs.usable(el.ref.slug) or {}
    return own if own.get("taught") else {**own, "taught": m.get("at"), "stamp": m.get("stamp")}


def check(el, st: dict, row: str, col: str, use: str, claim: str, together: dict | None = None, seen: list | None = None,
          kept: dict | None = None) -> dict:
    out = _check(el, st, row, col, use, claim, together, seen, _kept_own(kept))
    printed = str((st["rows"].get(row) or {}).get(col) or "")
    if "?" in printed and (out.get("kind") in ("sum", "rate", "ratio") or (out.get("kind") == "same" and out.get("scale"))):
        ps = not_against_print(el, st, row, col, use, str(claim).strip(), seen, own=_kept_own(kept))
        if ps and ps["verdict"] == "seen":
            out["seen"] = {"at": ps["at"], "gives": ps["gives"], "other": ps["other"],
                           "by": [x["how"] for x in ps["looked"]["same"]][:3]}
        elif ps and ps["verdict"] in ("split", "untold", "own", "nobody"):
            out["readers"] = {"at": ps["at"], "gives": ps["gives"], "same": list(dict.fromkeys(ps["same"])), "other": ps["other"],
                              **({"untold": ps["untold"]} if ps["verdict"] in ("untold", "nobody") else {})}
            if ps["verdict"] == "own":
                out["own"] = {**_stamped(el, ps["own"]), "on_record": ps.get("on_record"),
                              "families": (ps.get("families") or {}).get(ps.get("on_record")),
                              "confused": ps["confused"]["words"], "contested": ps.get("contested")}
            elif ps["verdict"] == "nobody":
                out["nobody"] = {"own": _stamped(el, ps["own"]), "on_record": ps["on_record"], "families": ps["families"][ps["on_record"]],
                                 "confused": ps["confused"]["words"]}
    return out


def _check(el, st: dict, row: str, col: str, use: str, claim: str, together: dict | None = None, seen: list | None = None,
           own: dict | None = None) -> dict:
    if together and not str(claim).strip().lower().startswith("sum:"):
        raise lib.DigaError("cells restored together (--with) go with a sum: claim only")
    fmt = numfmt.of(el.ref.slug, el.ref)
    kind, _, spec = str(claim).partition(":")
    kind, spec = kind.strip().lower(), spec.strip()
    here = (str(el.ref), row, col)
    printed = str(st["rows"][row][col] or "")
    if printed.strip() and not fits_print(printed, use, fmt):
        raise lib.DigaError(f"'{use}' does not fit what the cell shows ('{printed}'): every printed character must be there, "
                             f"each ? one character the print does not show")
    _not_over_person(el, st, row, col, use)
    if kind == "same":
        cell_s, at, srcs = spec.partition("@")
        bits = [b for b in cell_s.strip().split("/") if b]
        if len(bits) in (3, 5):
            return _same_scaled(el, st, use, "/".join(bits[:-1]), bits[-1], srcs if at else "", fmt, here)
        if at:
            raise lib.DigaError("same: with @SOURCE names where a scale is printed: give the scale, same:CELL/SCALE@SOURCE (e.g. "
                                 "same:p69/poultry/r004/1936/1000@head:Thousand head)")
        e, _s, r, c, text = _cell(el, st, spec)
        if (str(e.ref), r, c) == here:
            raise lib.DigaError("same: names the doubted cell itself; it must be another place where the same is printed whole")
        if HELD.search(text) or _doubted(e, _s, r, c):
            raise lib.DigaError(f"same:{spec} holds '{text}', itself not clear or doubted: it settles nothing")
        if _fold(text) != _fold(use):
            raise lib.DigaError(f"same:{spec} prints '{text}', not '{use}'")
        out_ = {"kind": "same", "cell": f"{e.ref}/{r}/{c}", "text": text}
        if str(e.ref) == str(el.ref) and r == row and c != col:
            return _same_line(el, st, row, col, c, use, fmt, here, f"same:{spec}")
        return out_
    if kind == "sum":
        if not together:
            t_ref, parts_, _tol = sum_refs(el, st, spec)
            one = [_cell(el, st, t_ref), _cell(el, st, parts_[0])] if len(parts_) == 1 else None
            if one and all(str(x[0].ref) == str(el.ref) and x[2] == row for x in one) and one[0][3] != one[1][3] \
                    and col in (one[0][3], one[1][3]):
                return _same_line(el, st, row, col, one[1][3] if one[0][3] == col else one[0][3], use, fmt, here, f"sum:{spec}")
        return _sum(el, st, use, spec, fmt, here, together or {})
    if kind == "read":
        return _read(el, st, row, col, use, seen, own)
    if kind == "untold":
        return _untold(el, st, row, col, use, seen, own)
    if kind == "person":
        raise lib.DigaError("person: is no claim an agent gives: a person's reading of the print is recorded by the viewer when a "
                             "reviewer takes a value there (R122)")
    if kind == "rate":
        return _rate(el, st, row, col, use, spec, fmt, here)
    if kind == "ratio":
        return _ratio(el, st, use, spec, fmt, here)
    raise lib.DigaError("a claim is sum:TOTAL=PART+PART+…, same:CELL, same:CELL/SCALE@SOURCE, rate:CELL=BASE*RATE@SOURCE, "
                         "ratio:CELL=A÷B*SCALE@SOURCE, read: or untold: (docs/review.md, settled by evidence)")


_WITHIN = re.compile(r"\s*(?:±|\+/-|\+-)\s*(\d+(?:[.,]\d+)?)\s*$")
# print-fact: a line that has no figure in a column prints it blank, as leader dots or as a dash
_NO_FIGURE = re.compile(r"[\s.…·—–\-]*")


def sum_refs(el, st: dict, spec: str, memo: dict | None = None) -> tuple[str, list[str], Fraction]:
    total_ref, eq, parts_s = str(spec).partition("=")
    tol = Fraction(0)
    m = _WITHIN.search(parts_s)
    if m:
        tol, parts_s = Fraction(m.group(1).replace(",", ".")), parts_s[:m.start()]
    refs = []
    for p in (x.strip() for x in parts_s.split("+")):
        if not p:
            continue
        if ".." not in p:
            refs.append(p)
            continue
        a, b = p.split("..", 1)
        ca, cb = [x for x in a.split("/") if x], [x for x in b.split("/") if x]
        part = ""
        if len(ca) >= 3 and re.fullmatch(r"p0*\d+", ca[0]):
            part, ca = "/".join(ca[:2]) + "/", ca[2:]
        e, s = _part(el, part.rstrip("/"), memo) if part else (el, st)
        col = ca[1] if len(ca) == 2 else (cb[1] if len(cb) == 2 else None)
        rows = [str(r) for r in s["rows"]]
        if len(ca) > 2 or len(cb) > 2 or not col or col not in {c["id"] for c in s["columns"]} or ca[0] not in rows or cb[0] not in rows \
                or rows.index(cb[0]) < rows.index(ca[0]):
            raise lib.DigaError(f"sum: '{p}' is not a range of lines: rA/col..rB of this table, or pN/part/rA/col..rB of another part "
                                 f"({e.ref} has the columns {', '.join(c['id'] for c in s['columns'])})")
        for r in rows[rows.index(ca[0]):rows.index(cb[0]) + 1]:
            if not _NO_FIGURE.fullmatch(str(s["rows"][r].get(col) or "")):
                refs.append(f"{part}{r}/{col}")
    return total_ref.strip(), refs, tol


def _same_line(el, st: dict, row: str, col: str, c: str, use: str, fmt, here: tuple, given: str) -> dict:
    backed = line_sum(el, st, row, col, c, use, fmt, here, given)
    if backed:
        return backed
    tw = twin_columns(el, st, col, c, fmt, skip=row)
    where = "of this table" + (" and the parts beside it" if len(tw["parts"]) > 1 else "")
    nxt = (f"dig-a believes no sum of this table's columns in which one is the total of the other and every other part prints "
           f"nothing on this line, so `same:` and a `sum:` of the two are refused alike. What is true instead: your look at the cell "
           f"(dig-a confirm … --seen \"what is printed\" --cites {row}/{c}); the figure printed again on another line or in another "
           f"table (a recapitulation: same:ROW/COL; dig-a map {el.ref.slug} --for p{el.ref.page}/{el.ref.element}/{row}/{col}); a rate "
           "the table prints (rate:…)")
    if tw["differ"]:
        x = tw["examples"][0]
        raise lib.DigaError(
            f"{given}: {c} and {col} differ on {tw['differ']} of {tw['lines']} lines {where} (e.g. {x[0]}: {x[1]} / "
            f"{x[2]}): two {'figures that are often equal' if tw['differ'] * 5 <= tw['lines'] else 'different figures'}, not one "
            f"figure printed twice; what it shows is where to look. {nxt}")
    raise lib.DigaError(
        f"{given}: {c} and {col} are two columns of one line, and no sum of the line dig-a believes makes one the total of "
        "the other: "
        + (f"they are equal on {'all ' + str(tw['lines']) + ' lines' if tw['lines'] > 1 else 'the one line'} {where} dig-a can "
           "compare, which two statistics that agree here are too (a total and its only part, a general and a special trade)"
           if tw["lines"] else "no line of the table holds both as whole, undoubted figures")
        + f"; what it shows is where to look, not one figure printed twice. {nxt}")


def line_sum(el, st: dict, row: str, col: str, other: str, use: str, fmt, here: tuple, given: str | None = None) -> dict | None:
    from . import aligned
    rows = dict(st["rows"])
    for (r_, c_), x in (st.get("restored") or {}).items():
        own = [s for s in x.get("settles") or [] if isinstance(s, dict) and s.get("kind") == "same" and not s.get("scale")
               and str(s.get("cell") or "").startswith(f"{el.ref}/{r_}/")]
        if own or r_ not in rows or HELD.search(str(x.get("use") or "")):
            continue
        rows[r_] = {**rows[r_], c_: str(x["use"])}
    counted = {**st, "rows": rows}
    try:
        rels = checks.table_sums(counted, fmt)
    except Exception:
        return None
    for rel in rels:
        if rel.get("axis") != "columns" or rel.get("of") == "mean" or rel.get("unbelieved") or rel.get("kind") or rel.get("terms"):
            continue
        members = [m for m in rel.get("members") or [] if isinstance(m, str)]
        if rel["total"] not in (col, other) or not ({col, other} <= {rel["total"], *members}) or not aligned._believed(rel, counted):
            continue
        rest = [m for m in members if m not in (col, other)]
        if any(not _NO_FIGURE.fullmatch(str(st["rows"][row].get(m) or "")) or _doubted(el, st, row, m) for m in rest):
            continue
        part = other if rel["total"] == col else col
        out = _sum(el, st, use, f"{row}/{rel['total']}={row}/{part}", fmt, here, {})
        out["line"] = {"given_as": given or f"same:{row}/{other}", "total": rel["total"], "parts": members, "nothing": rest,
                       "holds": [rel.get("matches"), rel.get("comparable")]}
        return out
    return None


def _instead(el, st: dict, row: str, col: str, use: str) -> str | None:
    want = _fold(use)
    for r2, cells in st["rows"].items():
        if r2 == row or "?" in str(cells.get(col) or "") or _doubted(el, st, r2, col):
            continue
        for c2, v in cells.items():
            if v and _fold(str(v)) == want and not _doubted(el, st, r2, c2):
                try:
                    check(el, st, row, col, use, f"same:{r2}/{c2}")
                    return f"same:{r2}/{c2}"
                except lib.DigaError:
                    continue
    try:
        got = rate_claim(el, st, row, col, use)
        if got:
            return got
        for rc, _b, c, rates in rate_tables(el, st):
            if row in rates and col not in (rc, c):
                n, _f, src_r, _t = rates[row]
                claim = f"rate:{row}/{c}={row}/{col}*{_rate_words(n)}@{src_r}/{rc}"
                try:
                    check(el, st, row, col, use, claim)
                    return claim
                except lib.DigaError:
                    continue
    except Exception:
        return None
    return None


def same_items(slug: str, pages=None) -> list[dict]:
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages) if pages is not None else None):
        try:
            st = el.state()
        except lib.DigaError:
            continue
        if st.get("kind") != "table" or st.get("retired"):
            continue
        said, ids = [], []
        for i in st["issues"].values():
            r, c = i.get("row"), i.get("col")
            if not (i.get("open") and r and c and i.get("use") is not None):
                continue
            for s in i.get("settles") or []:
                if not isinstance(s, dict):
                    continue
                given = None
                if s.get("kind") == "same" and not s.get("scale") and str(s.get("cell") or "").startswith(f"{el.ref}/{r}/"):
                    given = "same:" + "/".join(str(s["cell"]).split("/")[-2:])
                elif s.get("kind") == "sum" and len(s.get("parts") or []) == 1 and not s.get("together") \
                        and str(s.get("total")).rsplit("/", 1)[0] == str(s["parts"][0]).rsplit("/", 1)[0] == f"{el.ref}/{r}":
                    given = "sum:" + "/".join(str(s["total"]).split("/")[-2:]) + "=" + "/".join(str(s["parts"][0]).split("/")[-2:])
                if not given:
                    continue
                try:
                    check(el, st, r, c, str(i["use"]), given)
                except lib.DigaError as e:
                    why = ("the two columns differ on other lines" if "differ on" in str(e) else "no sum of the line makes one the "
                           "total of the other" if "no sum of the line" in str(e) else str(e)[:80])
                    alt = _instead(el, st, r, c, str(i["use"]))
                    said.append(f"{i['id']} {r}/{c} to use {i['use']}, {given}: {why}"
                                + (f"; dig-a's check takes --settled-by {alt}" if alt else ""))
                    ids.append(i["id"])
        if said:
            out.append(dict(kind="same", where=str(el.ref),
                            what=f"{len(said)} restorations rest on another column of their own line (`same:`, or a `sum:` of one part), "
                                 "which dig-a takes only where the line's own sum backs it (a believed total = parts of the table's "
                                 "columns, the other parts printing nothing on the line): " + "; ".join(said[:4])
                                 + (" …" if len(said) > 4 else ""),
                            fix=f"each is decided again with the claim that is true (dig-a decide {el.ref}/ROW/COL --issue iNNN --use VALUE "
                                "--settled-by …): the one named above where dig-a found one its check takes (a rate the table prints for the "
                                "line; the figure printed whole on another line, if that line is the same figure, a recapitulation or "
                                "a total carried over, not another statistic that is equal here); the figure printed again in another "
                                "table: same:pN/PART/ROW/COL (dig-a map "
                                f"{slug} --for …); two held cells of one sum of several lines together: sum:… --with CELL=VALUE; else your "
                                f"look at the cell, the other column cited: dig-a confirm {el.ref}/ROW/COL --issue iNNN --seen \"what is "
                                "printed\" --cites ROW/OTHER",
                            cells=ids, every=said, show_every=True))
    return out


def twin_columns(el, st: dict, col_a: str, col_b: str, fmt=None, skip: str | None = None, extend: bool = True) -> dict:
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    out = {"lines": 0, "differ": 0, "equal": 0, "examples": [], "parts": []}

    def count(e, s, a, b, skip_row=None):
        from .structure import NOT_DATA
        rec = {r: v.get("role") for r, v in (s.get("roles") or {}).items()}
        dbt = {(i.get("row"), i.get("col")) for i in s["issues"].values() if i.get("open")}
        n0 = out["lines"]
        for rid, cells in s["rows"].items():
            if rid == skip_row or rec.get(rid) in NOT_DATA or (rid, a) in dbt or (rid, b) in dbt:
                continue
            ta, tb = str(cells.get(a) or "").strip(), str(cells.get(b) or "").strip()
            if HELD.search(ta) or HELD.search(tb):
                continue
            va, vb = numfmt.value(ta, fmt), numfmt.value(tb, fmt)
            if va is None or vb is None:
                continue
            out["lines"] += 1
            if va == vb:
                out["equal"] += 1
            else:
                out["differ"] += 1
                if len(out["examples"]) < 3:
                    out["examples"].append((rid, ta, tb))
        if out["lines"] > n0 or e is el:
            out["parts"].append(f"p{e.ref.page}/{e.ref.element}")
    count(el, st, col_a, col_b, skip)
    if out["differ"] or not extend:
        return out
    try:
        from . import across
        cols = [c["id"] for c in st["columns"]]
        pa, pb = cols.index(col_a), cols.index(col_b)
        seen = {str(el.ref)}
        for step in (across.before, across.after):
            cur = (el, st)
            for _ in range(3):
                nxt = step(*cur)
                if not nxt:
                    break
                cur = (nxt[0][0], nxt[0][1])
                if str(cur[0].ref) in seen:
                    break
                seen.add(str(cur[0].ref))
                ids = [c["id"] for c in cur[1]["columns"]]
                if len(ids) == len(cols):
                    count(cur[0], cur[1], ids[pa], ids[pb])
                if out["differ"]:
                    return out
    except Exception:
        pass
    return out


def sum_cells(el, st: dict, claim: str, taken: bool = False) -> list[str]:
    kind, _, spec = str(claim).partition(":")
    if kind.strip().lower() != "sum":
        return []
    memo: dict = {}
    total_ref, parts_, _tol = sum_refs(el, st, spec.strip(), memo)
    out, more, fmt, subs = [], [], numfmt.of(el.ref.slug, el.ref), {}
    for ref in [total_ref] + parts_:
        e, _s, r, c, _t = _cell(el, st, ref, memo)
        out.append(f"{e.ref}/{r}/{c}")
        q = _quantity(e, _s, r, c, fmt, subs) if taken else None
        if q:
            more.append(f"{e.ref}/{r}/{q[1] if c == q[0] else q[0]}")
    return out + [m for m in more if m not in out]


def _quantity(e, s: dict, r: str, c: str, fmt, cache: dict):
    if not fmt.sub_units:
        return None
    if str(e.ref) not in cache:
        cache[str(e.ref)] = checks.sub_columns(s, fmt)
    subs = cache[str(e.ref)]
    sub = c if c in subs else next((k for k, v in subs.items() if v["main"] == c), None)
    if sub is None:
        return None
    return subs[sub]["main"], sub, subs[sub]["radix"].get(r), subs[sub]["mark"]


# print-fact: a quantity printed over two columns leaves one of them blank or prints a dash there for none of that unit
_NOTHING = re.compile(r"[\s—–\-.]*")


def _qty_text(x, radix: int | None) -> str:
    if not radix:
        return str(_fig(_num(x)))
    x = _num(x)
    if x.denominator == 1:
        return checks.compound_text(int(x), radix)
    a, b = divmod(abs(x), radix)
    return ("-" if x < 0 else "") + f"{int(a):,}".replace(",", ".") + f" + {_fig(b)}/{radix}"


def _sum(el, st: dict, use: str, spec: str, fmt, here: tuple, together: dict) -> dict:
    memo: dict = {}
    total_ref, refs, within = sum_refs(el, st, spec, memo)
    if "=" not in spec or not refs:
        raise lib.DigaError("sum: is TOTAL=PART+PART+… (cells; a run of lines as rA/col..rB, of another part pN/part/rA/col..rB; ±N "
                             "where the figures are rounded), one of them the doubted cell")
    if within and together:
        raise lib.DigaError("sum: cells restored together (--with) need a sum that closes exactly: with ±N several readings fit")
    cells = []
    for ref in [total_ref] + refs:
        e, _s, r, c, text = _cell(el, st, ref, memo)
        full = f"{e.ref}/{r}/{c}"
        if any(x[2] == full for x in cells):
            raise lib.DigaError(f"sum: {ref} is named twice: each printed cell counts once")
        cells.append((ref.strip(), (str(e.ref), r, c), full, e, _s, r, c, text))
    weight, taken, limit, radix, mark, qcache = {x[1]: 1 for x in cells}, [], {}, None, None, {}
    pair, mains = {}, {}
    named_q = [(x, _quantity(x[3], x[4], x[5], x[6], fmt, qcache)) for x in cells]
    if any(q for _x, q in named_q):
        plain = [x[0] for x, q in named_q if not q]
        if plain:
            x0, q0 = next((x, q) for x, q in named_q if q)
            raise lib.DigaError(f"sum: {x0[0]} is a quantity printed over two columns ({q0[0]} | {q0[1]}, {q0[3]}) and "
                                 f"{', '.join(plain)} {'is' if len(plain) == 1 else 'are'} not: a sum adds like quantities")
        lines = {}
        for x, (main, sub, R, mk) in named_q:
            line = (x[1][0], x[5], main)
            if line in lines:
                raise lib.DigaError(f"sum: {lines[line]} and {x[0]} are the two columns of one quantity: name it once (either "
                                     f"column; the other is taken with it)")
            lines[line] = x[0]
            if R is None:
                raise lib.DigaError(f"sum: {x[0]}: no unit is printed for column {sub} on this line (no units line above it on its "
                                     f"page, nor a column head): the quantity cannot be added")
            if radix is not None and R != radix:
                raise lib.DigaError(f"sum: {x[0]} counts {R} to one and another cell of the claim {radix}: a sum adds like quantities")
            radix, mark = R, mk
            other = sub if x[6] == main else main
            e, s_, r = x[3], x[4], x[5]
            key = (str(e.ref), r, other)
            ref_o = "/".join(x[0].split("/")[:-1] + [other])
            taken.append((ref_o, key, f"{e.ref}/{r}/{other}", e, s_, r, other, str(s_["rows"][r].get(other) or "")))
            weight[(str(e.ref), r, main)], weight[(str(e.ref), r, sub)] = R, 1
            limit[(str(e.ref), r, sub)] = R
            pair[x[1]], pair[key] = key, x[1]
            mains[x[1]] = mains[key] = (str(e.ref), r, main)
    named, cells = cells, cells + taken
    if sum(x[1] == here for x in cells) != 1:
        raise lib.DigaError("sum: the doubted cell must be in the sum exactly once (as the total or as one of its parts)")
    with_ = {}
    for ref, u in together.items():
        e, _s, r, c, text = _cell(el, st, ref)
        key = (str(e.ref), r, c)
        if key == here:
            raise lib.DigaError(f"sum: {ref} is the doubted cell itself; --with names the other cells restored with it")
        if key not in {x[1] for x in cells}:
            raise lib.DigaError(f"sum: {ref} is not a cell of this sum: cells restored together are cells of the claim")
        if not fits_print(text, u, fmt):
            raise lib.DigaError(f"sum: '{u}' does not fit what {ref} shows ('{text}'): every printed character must be there, "
                                 f"each ? one character the print does not show")
        if numfmt.value(u, fmt) is None:
            raise lib.DigaError(f"sum: {ref} to use '{u}' is not a figure in this book's format")
        with_[key] = (ref, str(u))
    total_key = mains.get(cells[0][1], cells[0][1])
    part_keys = {mains.get(x[1], x[1]) for x in cells[1:]} - {total_key}
    on_total = {cells[0][1], pair.get(cells[0][1])}
    terms, rest, sum_doubt = [], {}, False
    top = _Top()
    top.__enter__()
    _checking().append(here)
    try:
        for ref, key, full, e, _s, r, c, text in cells:
            sign = (-1 if key in on_total else 1) * weight[key]
            if key == here or key in with_:
                u = use if key == here else with_[key][1]
                v = numfmt.value(u, fmt)
                if v is None:
                    raise lib.DigaError(f"sum: {ref} holds '{u}', not a figure in this book's format")
                if key in limit and not 0 <= _num(v) < limit[key]:
                    raise lib.DigaError(f"sum: {ref} to use '{u}' is the small unit of a quantity: {limit[key]} of it make one of "
                                         f"the column on its left, so it is under {limit[key]}")
                terms.append((sign, key, (str(st["rows"][here[1]][here[2]] or "") if key == here else text), v, u))
                continue
            if key in pair and _NOTHING.fullmatch(text) and not _doubted(e, _s, r, c) and \
                    not _NOTHING.fullmatch(str(_s["rows"][r].get(pair[key][2]) or "")):
                v = 0
            elif key in pair and _NOTHING.fullmatch(text) and pair[key] in (here, *with_) and not _doubted(e, _s, r, c):
                v = 0
            elif not HELD.search(text) and not _doubted(e, _s, r, c):
                v = numfmt.value(text, fmt)
            elif (u := restored(e, _s, r, c)) is not None and not HELD.search(u):
                v = numfmt.value(u, fmt)
                rest[full] = u
            elif not HELD.search(text) and _sum_doubt_of(e, _s, r, c, total_key, part_keys):
                v, sum_doubt = numfmt.value(text, fmt), True
            else:
                raise lib.DigaError(f"sum: {ref} holds '{text}', itself not clear or doubted: a sum with two unknowns settles neither"
                                     + (f" (restore it with this cell: --with {ref}=VALUE, or first on its own)" if HELD.search(text) else ""))
            if v is None:
                raise lib.DigaError(f"sum: {ref} holds '{rest.get(full, text)}', not a figure in this book's format")
            terms.append((sign, key, text, v, None))
    finally:
        _checking().pop()
        top.__exit__()
    out = {"kind": "sum", "total": named[0][2], "parts": [x[2] for x in named[1:]]}
    if rest:
        out["restored"] = rest
    if sum_doubt:
        out["total_doubted"] = True
    if radix:
        out["sub_units"] = {"radix": radix, "mark": mark, "taken": [x[2] for x in taken]}
    if not with_ and within:
        from . import across
        n_add = len(named) - 1
        ok_, why_not = across.rounding(named[0][3], named[0][4], named[0][6], fmt)
        if not ok_:
            raise lib.DigaError(f"sum: ±{_fig(within)} is for a sum of rounded figures, and {why_not}. Without ±N the sum closes exactly "
                                 "or not at all")
        if within > Fraction(n_add + 1, 2):
            raise lib.DigaError(f"sum: ±{_fig(within)} is more than rounding can make of {n_add} figures and their total (half a unit "
                                 f"each): at most ±{_fig(Fraction(n_add + 1, 2))}")
        tot = -sum(_num(s) * _num(v) for s, _k, _p, v, _u in terms if s < 0)
        parts = sum(_num(s) * _num(v) for s, _k, _p, v, _u in terms if s > 0)
        if abs(tot - parts) > within:
            raise lib.DigaError(f"sum: with '{use}' the parts add to {_fig(parts)} and the total is {_fig(tot)}: off by {_fig(tot - parts)}, "
                                 f"more than the ±{_fig(within)} claimed")
        printed = str(st["rows"][here[1]][here[2]] or "")
        mine = next(s for s, k, _p, _v, _u in terms if k == here)
        if HELD.search(printed):
            fit = [t for t, x in readings(printed, fmt) if abs((tot - parts) + mine * (_num(numfmt.value(use, fmt)) - _num(x))) <= within]
            if len({_num(numfmt.value(t, fmt)) for t in fit}) != 1:
                raise lib.DigaError(f"sum: within ±{_fig(within)} {len(fit)} readings of '{printed}' close the sum ({', '.join(fit[:6])}"
                                     f"{' …' if len(fit) > 6 else ''}): rounded figures do not fix that digit; a person is asked")
        else:
            u_ = _num(numfmt.value(use, fmt))
            try:
                from . import aligned
                ev = aligned.evidence(el, st).cell(here[1], here[2]) or {}
            except Exception:
                ev = {}
            alts = {}
            for w in [ev.get("now"), *(ev.get("read") or [])]:
                x = numfmt.value(str(w or ""), fmt) if "?" not in str(w or "") else None
                if x is not None and _num(x) != u_:
                    alts.setdefault(_num(x), str(w))
            if not alts:
                raise lib.DigaError(f"sum: ±{_fig(within)} on a figure the print shows whole ('{printed}') settles nothing by itself: "
                                     "rounded figures only say it is within that of what the sum leaves. It settles it against another "
                                     "value named for the cell (a reading, the readers on a crop, a candidate on its doubt), and none is")
            close = [w for x, w in alts.items() if abs((tot - parts) + mine * (u_ - x)) <= within]
            if close:
                raise lib.DigaError(f"sum: within ±{_fig(within)} the sum closes with {', '.join(close[:4])} too, named for the cell: "
                                     "rounded figures do not tell them apart")
        out["within"] = str(_fig(within))
        return out
    if not with_:
        tot = -sum(_num(s) * _num(v) for s, _k, _p, v, _u in terms if s < 0)
        parts = sum(_num(s) * _num(v) for s, _k, _p, v, _u in terms if s > 0)
        if tot != parts:
            if radix:
                raise lib.DigaError(f"sum: with '{use}' the parts add to {_qty_text(parts, radix)} and the total is "
                                     f"{_qty_text(tot, radix)} ({mark} counted {radix} to one, carried into the column on its left): "
                                     f"it does not close (off by {_qty_text(tot - parts, radix)})"
                                     + _carried_left_out(cells, tot - parts, fmt, pair, weight))
            vals = [t[3] for t in terms]
            raise lib.DigaError(f"sum: with '{use}' the parts add to {sum(vals[1:])} and the total is {vals[0]}: it does not close "
                                 f"(off by {vals[0] - sum(vals[1:])})" + _carried_left_out(cells, _num(vals[0]) - sum(_num(v) for v in vals[1:]), fmt))
        return out
    name = {x[1]: x[0] for x in cells}
    n, some, shown = _assignments([(s, k, p, None if u is not None else v) for s, k, p, v, u in terms], fmt, limit)
    given = {k: _num(v) for _s, k, _p, v, u in terms if u is not None}
    show = lambda a: ", ".join(f"{name[k]} {shown[k][a[k]]}" for k in name if k in a)
    if n == 0:
        off = -sum(s * _num(v) for s, _k, _p, v, _u in terms)
        raise lib.DigaError(f"sum: no reading of the unread digits closes the sum (with the values given it is off by "
                             f"{_qty_text(off, radix) if radix else _fig(off)}"
                             f"{_carried_left_out(cells, off, fmt, pair, weight)}): the evidence leaves none; a person is asked")
    if n > 1:
        raise lib.DigaError(f"sum: {n} assignments of the unread digits close the sum ({'; '.join(show(a) for a in some)}"
                             f"{' …' if n > len(some) else ''}): the evidence leaves more than one reading; a person is asked")
    if some[0] != given:
        raise lib.DigaError(f"sum: the one assignment that closes is {show(some[0])}, not the values given")
    out["together"] = {next(x[2] for x in cells if x[1] == k): u for k, (_r, u) in with_.items()}
    out["assignments"] = 1
    return out


def _carried_left_out(cells: list, off, fmt, pair: dict | None = None, weight: dict | None = None) -> str:
    if not off:
        return ""
    named = {x[1] for x in cells}
    seen, hits, qcache = set(), [], {}
    for ref_w, key, _full, e, s, _r, col, _t in cells:
        if (str(e.ref), col) in seen or (pair and key in pair and weight.get(key) == 1):
            continue
        seen.add((str(e.ref), col))
        for rid, role in (s.get("roles") or {}).items():
            if (role or {}).get("role") != "carried" or (str(e.ref), rid, col) in named or rid not in s["rows"]:
                continue
            text = str(s["rows"][rid].get(col) or "")
            v = numfmt.value(text, fmt) if text and not HELD.search(text) else None
            q = _quantity(e, s, rid, col, fmt, qcache) if pair and key in pair else None
            if q:
                sub_t = str(s["rows"][rid].get(q[1]) or "")
                b = 0 if _NOTHING.fullmatch(sub_t) else numfmt.value(sub_t, fmt) if not HELD.search(sub_t) else None
                v = None if q[2] is None or b is None or (v is None and not _NOTHING.fullmatch(text)) else \
                    _num(v or 0) * q[2] + _num(b)
            if v is not None and _num(v) == off:
                hits.append((rid, col, text, ref_w.count("/") == 1, e))
    if not hits:
        return ""
    rid, col, text, here, e = hits[0]
    ref = f"{rid}/{col}" if here else f"p{e.ref.page}/{e.ref.element}/{rid}/{col}"
    return (f"; the carried line {rid} ('{text}', role carried) of column {col} is not among the terms, and with it the sum "
            f"closes: name it as a part (+{ref})")


def _fig(x: Fraction):
    return x.numerator if x.denominator == 1 else float(x)


_FRAC = {"½": Fraction(1, 2), "¼": Fraction(1, 4), "¾": Fraction(3, 4), "⅓": Fraction(1, 3), "⅔": Fraction(2, 3), "⅛": Fraction(1, 8),
         "⅜": Fraction(3, 8), "⅝": Fraction(5, 8), "⅞": Fraction(7, 8)}
_FRAC_RX = "|".join(map(re.escape, _FRAC)) + r"|[1-7]/[248]"
_RATE = re.compile(r"(?:(\d+(?:[.,]\d+)?)\s*(" + _FRAC_RX + r")?|(" + _FRAC_RX + r"))\s*(%|‰)?")
_PERCENT = re.compile(r"%|‰|\bcent|\bp\.\s*c\b|\bpct\b|\bprocent|\bv\.\s*h\b", re.I)
_TOO_MANY = 300_000
_JOINT_MAX = 6


def _frac(n: str | None, f: str | None) -> Fraction:
    out = Fraction(n.replace(",", ".")) if n else Fraction(0)
    if f:
        out += _FRAC[f] if f in _FRAC else Fraction(f)
    return out


def _rate_of(text: str) -> tuple[Fraction, Fraction, str]:
    m = _RATE.fullmatch(str(text).strip())
    if not m or not (m.group(1) or m.group(3)):
        raise lib.DigaError(f"rate: '{text}' is not a rate: a number, with % or ‰ when the print gives it so (7%, 1½%, 0.015)")
    n = _frac(m.group(1), m.group(2) or m.group(3))
    return n, n / {"%": 100, "‰": 1000}.get(m.group(4) or "", 1), str(text).strip()


def _states(text: str, number: Fraction, factor: Fraction) -> bool:
    pct = _PERCENT.search(text or "")
    for m in _RATE.finditer(text or ""):
        if not (m.group(1) or m.group(3)):
            continue
        n = _frac(m.group(1), m.group(2) or m.group(3))
        if n == number or n == factor or (pct and n / (1000 if "‰" in pct.group(0) else 100) == factor):
            return True
    return False


def _unit(text: str, fmt) -> Fraction:
    v = numfmt.value(text, fmt)
    if isinstance(v, float):
        mark = fmt.decimal if fmt.decimal and fmt.decimal in text else ("," if "," in text and "." not in text else ".")
        return Fraction(1, 10 ** len(re.sub(r"\D", "", text.rsplit(mark, 1)[-1])))
    return Fraction(1)


def _num(v) -> Fraction:
    return Fraction(str(v)) if isinstance(v, float) else Fraction(v)


def readings(printed: str, fmt) -> list[tuple[str, object]]:
    held = printed.count("?")
    marks = [*dict.fromkeys([*(fmt.thousands or ()), *([fmt.decimal] if fmt.decimal else []), *(m for m, _ in fmt.parts)])]
    alts = [*"0123456789", *(d + m for d in "0123456789" for m in (fmt.thousands or ())), *marks]
    if len(alts) ** held > _TOO_MANY:
        raise lib.DigaError(f"rate: '{printed}' has {held} characters unread: too many readings to try each one")
    bits = printed.split("?")
    out, seen = [], set()
    for combo in itertools.product(alts, repeat=held):
        t = bits[0] + "".join(c + b for c, b in zip(combo, bits[1:]))
        v = numfmt.value(t, fmt)
        if v is not None and t not in seen and fits_print(printed, t, fmt):
            seen.add(t)
            out.append((t, v))
    return out


def _source(el, st: dict, spec: str) -> tuple[str, str]:
    if spec.lower().startswith(("head:", "header:")):
        from . import cite
        c = cite.parse(el.ref, st, spec)
        return spec, str(c.get("text") or "")
    e, s, r, c, text = _cell(el, st, spec)
    if HELD.search(text) or _doubted(e, s, r, c):
        raise lib.DigaError(f"rate: the rate's source {spec} holds '{text}', itself not clear or doubted: it settles nothing")
    return f"{e.ref}/{r}/{c}", text


# print-fact: a figure printed with its part mark ('11.952$600') is printed to the book's smallest unit, so it is exact
def _exact(text: str, fmt) -> bool:
    return bool(fmt.parts) and isinstance(numfmt.value(text, fmt), int) and any(m in text for m, _r in fmt.parts)


def _product(text: str, value, factor: Fraction, fmt) -> tuple[Fraction, Fraction]:
    b = _num(value)
    if _exact(text, fmt):
        return b * factor, b * factor
    h = _unit(text, fmt) / 2
    return sorted(((b - h) * factor, (b + h) * factor))


def _cuts_to(lo: Fraction, hi: Fraction, c: Fraction, u: Fraction, rule: str | None) -> bool:
    if hi <= 0 and c <= 0 and (lo < 0 or c < 0):
        lo, hi, c = -hi, -lo, -c
    a = c if rule == "truncated" else c - u / 2
    b = c + u / 2 if rule == "rounded" else c + u
    return a <= hi and lo < b


def cut(cell_text: str, base_text: str, factor: Fraction, fmt) -> str:
    c, u = _num(numfmt.value(cell_text, fmt)), _unit(cell_text, fmt)
    lo, hi = _product(base_text, numfmt.value(base_text, fmt), factor, fmt)
    t, r = _cuts_to(lo, hi, c, u, "truncated"), _cuts_to(lo, hi, c, u, "rounded")
    return "both" if t and r else "truncated" if t else "rounded" if r else "neither"


def rate_column(el, st: dict, col: str, rep: dict | None = None) -> dict:
    if rep is None:
        from . import repeats
        rep = repeats.of(el, st)
    out = {}
    for r, cells in st["rows"].items():
        v = str(cells.get(col) or "")
        src_r, txt = r, v
        if (r, col) in rep:
            x = rep[(r, col)]
            if x.get("value") is None or x.get("part") or not x.get("from"):
                continue
            src_r, txt = x["from"], str(x["value"])
        if not txt.strip() or HELD.search(txt) or not _PERCENT.search(txt):
            continue
        m = next((m for m in _RATE.finditer(txt) if m.group(1) or m.group(3)), None)
        if not m:
            continue
        n = _frac(m.group(1), m.group(2) or m.group(3))
        if 0 < n < 100:
            out[r] = (n, n / (1000 if "‰" in txt else 100), src_r, txt)
    return out


def _rate_words(n: Fraction) -> str:
    w, f = divmod(n, 1)
    inv = {v: k for k, v in _FRAC.items()}
    if f == 0:
        return f"{w}%"
    return f"{w or ''}{inv[f]}%" if f in inv else f"{float(n):g}%"


def rate_tables(el, st: dict) -> list[tuple[str, str, str, dict]]:
    if st.get("kind") != "table":
        return []
    fmt = numfmt.of(el.ref.slug, el.ref)
    cols = [c["id"] for c in st.get("columns") or []]
    clear = lambda t: bool(t.strip()) and not HELD.search(t) and numfmt.value(t, fmt) is not None
    if not any(_PERCENT.search(str(v or "")) for cells in st["rows"].values() for v in cells.values()):
        return []
    from . import repeats
    rep, out = repeats.of(el, st), []
    for rc in cols:
        rates = rate_column(el, st, rc, rep)
        if len(rates) < 3:
            continue
        best = None
        for b in cols:
            for c in cols:
                if len({b, c, rc}) < 3:
                    continue
                n = 0
                for r, (_n, f, _sr, _t) in rates.items():
                    tb, tc = str(st["rows"][r].get(b) or ""), str(st["rows"][r].get(c) or "")
                    n += clear(tb) and clear(tc) and cut(tc, tb, f, fmt) != "neither"
                if n >= 3 and (best is None or n > best[0]):
                    best = (n, b, c)
        if best:
            out.append((rc, best[1], best[2], rates))
    return out


def rate_claim(el, st: dict, row: str, col: str, use: str) -> str | None:
    for rc, b, c, rates in rate_tables(el, st):
        if col not in (b, c) or row not in rates:
            continue
        n, _f, src_r, _t = rates[row]
        claim = f"rate:{row}/{c}={row}/{b}*{_rate_words(n)}@{src_r}/{rc}"
        try:
            check(el, st, row, col, use, claim)
        except lib.DigaError:
            continue
        return claim
    return None


def relations(el, st: dict) -> list[dict]:
    if st.get("kind") != "table" or not st.get("rows"):
        return []
    return checks.table_sums(st, numfmt.of(el.ref.slug, el.ref))


def _claims_of(el, st: dict, rel: dict, row: str, col: str, fmt, qcache: dict) -> tuple[str | None, bool]:
    axis, total, members = rel.get("axis"), rel.get("total"), list(rel.get("members") or [])
    if not members:
        return None, False
    if axis == "rows":
        at = rel.get("at")
        sure = at is not None and not rel.get("unbelieved")
        at = at or col
        mc = rel.get("member_col") or at
        if row != total and row not in members:
            return None, False
        want = {at if row == total else mc}
        if fmt.sub_units:
            q = _quantity(el, st, row, col, fmt, qcache)
            if q:
                want = {q[0], q[1]} if (at if row == total else mc) in (q[0], q[1]) else want
        if col not in want:
            return None, False
        cells = [(total, at)] + [(m, mc) for m in members]
    elif axis == "columns":
        if col != total and col not in members:
            return None, False
        sure = True
        cells = [(row, total)] + [(row, m) for m in members]
    else:
        return None, False
    if any(r not in st["rows"] for r, _c in cells):
        return None, False
    keep = [cells[0]]
    for r, c in cells[1:]:
        t = str(st["rows"][r].get(c) or "")
        if (r, c) != (row, col) and _NOTHING.fullmatch(t) and not _doubted(el, st, r, c) and \
                not (fmt.sub_units and _quantity(el, st, r, c, fmt, qcache)):
            continue
        keep.append((r, c))
    if len(keep) < 2:
        return None, False
    if (row, col) not in keep and not (fmt.sub_units and _quantity(el, st, row, col, fmt, qcache)):
        return None, False
    return f"sum:{keep[0][0]}/{keep[0][1]}=" + "+".join(f"{r}/{c}" for r, c in keep[1:]), sure


def sum_claims(el, st: dict, row: str, col: str, use: str, rels: list | None = None) -> list[str]:
    if not use or HELD.search(str(use)):
        return []
    fmt = numfmt.of(el.ref.slug, el.ref)
    if rels is None:
        rels = relations(el, st)
    out, qcache = [], {}
    for rel in rels:
        claim, sure = _claims_of(el, st, rel, row, col, fmt, qcache)
        if not claim or claim in out:
            continue
        try:
            check(el, st, row, col, use, claim)
        except lib.DigaError as e:
            if sure and "does not close" in str(e):
                return []
            continue
        except (KeyError, ValueError, ZeroDivisionError):
            continue
        out.append(claim)
    return out


def sum_claim(el, st: dict, row: str, col: str, use: str, rels: list | None = None) -> str | None:
    found = sum_claims(el, st, row, col, use, rels)
    return found[0] if found else None


def _like(x: Fraction, like: str, fmt) -> str:
    whole, frac = divmod(abs(x), 1)
    sign, like = "-" if x < 0 else "", str(like).replace("?", "0")
    if fmt.parts and any(mk in like for mk, _r in fmt.parts):
        return sign + numfmt.regroup(str(int(whole)), like, fmt) + (f" and {float(frac):.4g} of a unit" if frac else "")
    return sign + str(int(whole)) + (f"{float(frac):.6f}".rstrip("0")[1:] if frac else "")


def _near(printed: str, lo: Fraction, hi: Fraction, fmt) -> list[tuple[str, object]]:
    like = printed.replace("?", "0")
    if not isinstance(numfmt.value(like, fmt), int) or _unit(like, fmt) != 1:
        raise lib.DigaError(f"rate: '{printed}' has {printed.count('?')} characters unread: too many readings to try each one")
    width = len(re.sub(r"\D", "", like))
    out = []
    for c in range(math.floor(min(lo, hi)) - 1, math.ceil(max(lo, hi)) + 2):
        t = numfmt.regroup(str(abs(c)), like, fmt)
        texts = [("-" if c < 0 else "") + t]
        digits = re.sub(r"\D", "", t)
        if len(digits) < width:
            padded, it = digits.rjust(width, "0"), None
            it = iter(padded)
            texts.append(("-" if c < 0 else "") + "".join(next(it) if ch.isdigit() else ch for ch in like))
        for x in texts:
            if fits_print(printed, x, fmt) and numfmt.value(x, fmt) == c:
                out.append((x, c))
                break
    return out


def _rate(el, st: dict, row: str, col: str, use: str, spec: str, fmt, here) -> dict:
    m = re.fullmatch(r"([^=*@]+)=([^=*@]+)\*([^@]+)@(.+)", spec)
    if not m:
        raise lib.DigaError("rate: is CELL=BASE*RATE@SOURCE: CELL the figure computed, BASE the figure it is computed from, one of them "
                             "the doubted cell; RATE the rate (7%, 1½%, 0.015) and SOURCE where it is printed (rNNN/col, head:TEXT)")
    number, factor, rate_text = _rate_of(m.group(3))
    if factor <= 0:
        raise lib.DigaError(f"rate: '{rate_text}' is no rate to compute a figure by")
    src, src_text = _source(el, st, m.group(4).strip())
    if not _states(src_text, number, factor):
        raise lib.DigaError(f"rate: the source {m.group(4).strip()} prints '{src_text}', which does not state {rate_text}: cite where the "
                             f"rate is printed (a ditto mark under it is not the rate)")
    sides, rest = [], {}
    top = _Top()
    top.__enter__()
    _checking().append(here)
    try:
        for ref in (m.group(1), m.group(2)):
            e, _s, r, c, text = _cell(el, st, ref)
            full = f"{e.ref}/{r}/{c}"
            mine = (str(e.ref), r, c) == here
            shown = use if mine else text
            if not mine and (HELD.search(text) or _doubted(e, _s, r, c)):
                if (u := restored(e, _s, r, c)) is None or HELD.search(u):
                    raise lib.DigaError(f"rate: {ref.strip()} holds '{text}', itself not clear or doubted: a rate with two unknowns "
                                         f"settles neither (restore it first, by a claim of its own, and it counts by its value to use)")
                rest[full], shown = u, u
            if numfmt.value(shown, fmt) is None:
                raise lib.DigaError(f"rate: {ref.strip()} holds '{shown}', not a figure in this book's format")
            sides.append((full, mine, shown))
    finally:
        _checking().pop()
        top.__exit__()
    if sides[0][0] == sides[1][0]:
        raise lib.DigaError("rate: CELL and BASE are the same cell")
    if sum(s[1] for s in sides) != 1:
        raise lib.DigaError("rate: the doubted cell must be CELL or BASE")
    (cell_ref, cell_mine, cell_text), (base_ref, _bm, base_text) = sides
    printed = str(st["rows"][row][col] or "")
    rule = getattr(fmt, "by_rate", None)
    tol_abs, tol_rel = checks.tolerance(lib.source(el.ref.slug).get("sum_tolerance"))

    def fits(t_cell, t_base) -> bool:
        c_, u_ = _num(numfmt.value(t_cell, fmt)), _unit(t_cell, fmt)
        lo, hi = _product(t_base, numfmt.value(t_base, fmt), factor, fmt)
        w = max(_num(tol_abs or 0), _num(tol_rel or 0) * abs(c_))
        return _cuts_to(lo - w, hi + w, c_, u_, rule)

    try:
        tried = readings(printed, fmt)
    except lib.DigaError:
        if not cell_mine:
            raise
        tried = _near(printed, *_product(base_text, numfmt.value(base_text, fmt), factor, fmt), fmt)
    fit = [(t, v) for t, v in tried if (fits(t, base_text) if cell_mine else fits(cell_text, t))]
    values = list(dict.fromkeys(_num(v) for _t, v in fit))
    if cell_mine:
        lo, hi = _product(base_text, numfmt.value(base_text, fmt), factor, fmt)
        rel = f"{base_text} x {rate_text} = " + (_like(lo, printed, fmt) if lo == hi else f"{_like(lo, printed, fmt)} to {_like(hi, printed, fmt)}")
    else:
        rel = f"{rate_text} of it {'is' if cell_ref not in rest else 'is, restored,'} {cell_text}"
    how = {"truncated": "truncated (the book's by_rate)", "rounded": "rounded (the book's by_rate)"}.get(rule, "rounded or truncated")
    u = numfmt.value(use, fmt)
    if u is None:
        raise lib.DigaError(f"rate: '{use}' is not a figure in this book's format")
    if not values:
        raise lib.DigaError(f"rate: no reading of '{printed}' fits ({rel}, {how} to the last printed place): the evidence leaves none; "
                             f"a person is asked")
    if len(values) > 1:
        raise lib.DigaError(f"rate: {len(values)} readings of '{printed}' fit ({rel}, {how} to the last printed place: "
                             f"{', '.join(t for t, _v in fit[:6])}{' …' if len(fit) > 6 else ''}): the evidence leaves more than one "
                             f"reading; a person is asked" + ("" if rule else " (a book whose clear cells show how it cuts may declare "
                                                                "it: dig-a numbers BOOK --rates)"))
    if _num(u) != values[0]:
        raise lib.DigaError(f"rate: with '{use}' it does not hold ({rel}, {how} to the last printed place); the reading that fits is "
                             f"{fit[0][0]}")
    out = {"kind": "rate", "cell": cell_ref, "base": base_ref, "rate": rate_text, "source": src, "source_text": src_text[:80],
           "rule": rule or "rounded or truncated"}
    if cell_mine:
        out["is"] = _like(lo, printed, fmt) if lo == hi else f"{_like(lo, printed, fmt)} to {_like(hi, printed, fmt)}"
    if rest:
        out["restored"] = rest
    return out


_SCALE_WORDS = [
    (re.compile(r"\b(?:milliards?|milliarden?|mil\s+millones|thousand\s+millions?)\b", re.I), Fraction(10**9)),
    (re.compile(r"\b(?:millions?|millones|mill[oó]n|milh(?:ões|oes|ão|ao)|million(?:en|i)|miljoen(?:en)?|miljon(?:er)?|mio|mill|mln)\b\.?", re.I),
     Fraction(10**6)),
    (re.compile(r"\b(?:thousands?|milliers?|mille|mil(?:es|har(?:es)?)?|tausend|duizend(?:en)?|tusen|tusind|migliaia)\b|'000\b|\(000\)|\b000'?s\b",
                re.I), Fraction(1000)),
    (re.compile(r"\b(?:hundreds?|centaines?|hundert|honderd(?:en)?|centenas?|centinaia)\b", re.I), Fraction(100)),
    (re.compile(r"\b(?:tens|dizaines?|zehner|decenas?)\b", re.I), Fraction(10)),
    (re.compile(r"%|\bper\s*cent|\bpour\s*cent|\bpor\s*cien|\bpor\s*cento|\bprocent|\bprozent|\bp\.\s*c\.", re.I), Fraction(100)),
    (re.compile(r"‰|\bper\s*mill?e\b|\bpour\s*mille\b", re.I), Fraction(1000)),
]
_SCALE_FIG = re.compile(r"(?<![\d.,])1(?:(?:[ .,'’ ]000)+|0{2,9})(?![\d.,]*\d)")
_KEY_END = re.compile(r"(?:\s+|(?<=[)\]]))[(\[]?(?:\d{1,2}|[*†‡§]+|[a-z])\)\]?$|\s*[*†‡§]+$|[¹²³⁴⁵⁶⁷⁸⁹⁰]+$")


_WORD = {Fraction(10): "ten", Fraction(100): "hundred", Fraction(1000): "thousand", Fraction(10**6): "million", Fraction(10**9): "thousand million"}


def _scale_of(text: str, kind: str, one: bool = False) -> Fraction:
    t = str(text or "").strip().replace(" ", "")
    try:
        x = (Fraction(100) if t == "%" else Fraction(1000) if t == "‰" else
             Fraction(t.split("/")[0]) / Fraction(t.split("/")[1]) if t.count("/") == 1 else Fraction(t))
    except (ValueError, ZeroDivisionError):
        raise lib.DigaError(f"{kind}: '{text}' is not a scale: a power of ten (10, 100, 1000, 1e6; 1/1000 the other way)") from None
    k = 0
    y = x
    while y > 1 and y.denominator == 1 and y.numerator % 10 == 0:
        y, k = y / 10, k + 1
    while 0 < y < 1 and y.numerator == 1 and y.denominator % 10 == 0:
        y, k = y * 10, k - 1
    if y != 1 or not -12 <= k <= 12 or (k == 0 and not one):
        raise lib.DigaError(f"{kind}: '{text}' is not a scale: a power of ten other than 1 (10, 100, 1000, 1e6; 1/1000 the other way)"
                             + ("; the same figure at the same scale is same:CELL" if kind == "same" and x == 1 else ""))
    return x


def _scales_in(text: str) -> set:
    out = {f for rx, f in _SCALE_WORDS if rx.search(text or "")}
    for m in _SCALE_FIG.finditer(text or ""):
        out.add(Fraction(int(re.sub(r"\D", "", m.group(0)))))
    return out


def _stated(scale: Fraction, found: list) -> bool:
    if scale == 1:
        return True
    reach = {Fraction(1)}
    for scales in found:
        reach = {r * f for r in reach for f in [Fraction(1), *scales, *(1 / x for x in scales)]}
    return scale in reach


# print-fact: a figure may be printed in brackets or parentheses, or with a footnote key after it ('1)', '*)', '*', '¹')
def bare(text: str) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    while True:
        u = _KEY_END.sub("", t).strip()
        if len(u) >= 2 and (u[0], u[-1]) in (("(", ")"), ("[", "]")):
            u = u[1:-1].strip()
        if u == t:
            return t
        t = u


# print-fact: a printed figure stands for half a unit of its last printed place either way
# print-fact: a figure computed from others (a quotient, a total in thousands) may be printed rounded or truncated
def _span(text: str, fmt, computed: bool = False) -> tuple[Fraction, Fraction, Fraction]:
    v = _num(numfmt.value(text, fmt))
    u = _unit(text, fmt)
    if not computed:
        return v, v - u / 2, v + u / 2
    return (v, v - u / 2, v + u) if v >= 0 else (v, v - u, v + u / 2)


def _show(x: Fraction) -> str:
    return f"{float(x):.6g}" if x.denominator != 1 or abs(x) >= 10**15 else str(x.numerator)


def _sources(el, st: dict, spec: str, kind: str, cells: list) -> list:
    from . import cite
    out = []
    for one in [x.strip() for x in str(spec or "").split("&") if x.strip()]:
        if one.lower().startswith(("head:", "header:")):
            c = cite.parse(el.ref, st, one)
            over = [k for k in cells if k[0] == c.get("ref") and k[2] in (c.get("cols") or [])]
            if not over:
                raise lib.DigaError(f"{kind}: the head {one} ('{c.get('text')}') stands over no cell of the claim: cite the head over "
                                     f"the column of one of its cells (head:TEXT@pN/part for another part)")
            out.append((one, str(c.get("text") or ""), over))
            continue
        e, s, r, c, text = _cell(el, st, one)
        if HELD.search(text) or _doubted(e, s, r, c):
            raise lib.DigaError(f"{kind}: the source {one} holds '{text}', itself not clear or doubted: it settles nothing")
        out.append((f"{e.ref}/{r}/{c}", text, [k for k in cells if k[0] == str(e.ref) and k[1] == r]))
    return out


def _readable(e, s, r, c, text, ref: str, kind: str, fmt) -> str:
    if HELD.search(text) or _doubted(e, s, r, c):
        raise lib.DigaError(f"{kind}: {ref.strip()} holds '{text}', itself not clear or doubted: it settles nothing")
    b = bare(text)
    if numfmt.value(b, fmt) is None:
        raise lib.DigaError(f"{kind}: {ref.strip()} holds '{text}', not a figure in this book's format")
    return b


def _one_reading(kind: str, printed: str, use: str, lo: Fraction, hi: Fraction, rel: str, fmt) -> None:
    fit = []
    for t, v in readings(printed, fmt):
        x, u = _num(v), _unit(t, fmt)
        a, b = (x - u / 2, x + u) if x >= 0 else (x - u, x + u / 2)
        if a <= hi and lo <= b:
            fit.append((t, x))
    values = list(dict.fromkeys(x for _t, x in fit))
    span = f"{rel}: between {_show(lo)} and {_show(hi)}"
    if not values:
        raise lib.DigaError(f"{kind}: no reading of '{printed}' fits {span}: the evidence leaves none; a person is asked")
    u = numfmt.value(use, fmt)
    if u is None:
        raise lib.DigaError(f"{kind}: '{use}' is not a figure in this book's format")
    if len(values) > 1:
        raise lib.DigaError(f"{kind}: {len(values)} readings of '{printed}' fit {span} ({', '.join(t for t, _x in fit[:6])}"
                             f"{' …' if len(fit) > 6 else ''}; a figure is printed rounded or truncated): the evidence leaves more than one "
                             f"reading; a person is asked")
    if _num(u) != values[0]:
        raise lib.DigaError(f"{kind}: with '{use}' it does not hold ({span}); the reading that fits is {fit[0][0]}")


def _same_scaled(el, st: dict, use: str, cell_ref: str, scale_s: str, src_s: str, fmt, here: tuple) -> dict:
    scale = _scale_of(scale_s, "same")
    e, s, r, c, text = _cell(el, st, cell_ref)
    there = (str(e.ref), r, c)
    if there == here:
        raise lib.DigaError("same: names the doubted cell itself; it must be another place where the same is printed whole")
    if not src_s.strip():
        raise lib.DigaError(f"same: a scale ({scale_s}) is stated by the print: name where, same:CELL/SCALE@SOURCE (head:TEXT, or a cell)")
    b = _readable(e, s, r, c, text, cell_ref, "same", fmt)
    srcs = _sources(el, st, src_s, "same", [here, there])
    if not _stated(scale, [_scales_in(t) for _k, t, _o in srcs]):
        raise lib.DigaError(f"same: the source {src_s.strip()} prints {' / '.join(repr(t) for _k, t, _o in srcs)}, which does not state "
                             f"a scale of {scale_s} (thousand, milliers, 1.000; million …): cite where the scale is printed")
    v, lo, hi = _span(b, fmt, computed=scale < 1)
    printed = str(st["rows"][here[1]][here[2]] or "")
    _one_reading("same", printed, use, lo / scale, hi / scale, f"{text} {'/ ' + scale_s if scale > 1 else 'x ' + _show(1 / scale)}", fmt)
    return {"kind": "same", "cell": f"{e.ref}/{r}/{c}", "text": text, "scale": scale_s.strip(), "sources": [k for k, _t, _o in srcs],
            "source_texts": [t[:80] for _k, t, _o in srcs], "use": use, "is": _show(v / scale)}


def _quotient_cells(el, st: dict, ab: str) -> tuple[str, str]:
    if "÷" in ab:
        a, _, b = ab.partition("÷")
        return a.strip(), b.strip()
    toks = [t for t in ab.strip().split("/") if t]
    ok = []
    for k in (2, 4):
        if len(toks) - k in (2, 4):
            a, b = "/".join(toks[:k]), "/".join(toks[k:])
            try:
                _cell(el, st, a), _cell(el, st, b)
            except lib.DigaError:
                continue
            ok.append((a, b))
    if len(ok) != 1:
        raise lib.DigaError(f"ratio: '{ab}' is not two cells A÷B (rNNN/col or pN/part/rNNN/col each)")
    return ok[0]


def _ratio(el, st: dict, use: str, spec: str, fmt, here: tuple) -> dict:
    head, at, src_s = spec.partition("@")
    m = re.fullmatch(r"\s*([^=*]+?)\s*=\s*([^=*]+?)\s*(?:\*\s*([^=*]+?)\s*)?", head)
    if not m or not at:
        raise lib.DigaError("ratio: is CELL=A÷B*SCALE@SOURCE: CELL the quotient printed, A and B the figures it is computed from (one of "
                             "the three the doubted cell), SCALE a power of ten when the units differ (left out: 1), SOURCE the head "
                             "that says what CELL is and where the scale is printed (head:TEXT[@pN/part], cells; joined by &)")
    a_ref, b_ref = _quotient_cells(el, st, m.group(2))
    scale = _scale_of(m.group(3), "ratio", one=True) if m.group(3) else Fraction(1)
    terms = {}
    for name, ref in (("cell", m.group(1)), ("a", a_ref), ("b", b_ref)):
        e, s, r, c, text = _cell(el, st, ref)
        key = (str(e.ref), r, c)
        if key in [t[0] for t in terms.values()]:
            raise lib.DigaError(f"ratio: {ref.strip()} is named twice")
        terms[name] = (key, ref.strip(), e, s, r, c, text)
    mine = [n for n, t in terms.items() if t[0] == here]
    if len(mine) != 1:
        raise lib.DigaError("ratio: the doubted cell must be CELL, A or B")
    unknown = mine[0]
    srcs = _sources(el, st, src_s, "ratio", [t[0] for t in terms.values()])
    cell_key = terms["cell"][0]
    if not any(cell_key in o for _k, _t, o in srcs):
        raise lib.DigaError(f"ratio: the source {src_s.strip()} does not stand over {terms['cell'][1]}: cite the head over its column that "
                             f"says what it is (per hen, per hectare), or a cell of its line")
    if not _stated(scale, [_scales_in(t) for _k, t, _o in srcs]):
        raise lib.DigaError(f"ratio: the sources print {' / '.join(repr(t) for _k, t, _o in srcs)}, which do not state a scale of "
                             f"{m.group(3)} (thousand, milliers, 1.000, million …, one for each figure): cite the heads that print the units")
    spans, texts = {}, {}
    for n, (key, ref, e, s, r, c, text) in terms.items():
        texts[n] = text
        if n == unknown:
            continue
        b = _readable(e, s, r, c, text, ref, "ratio", fmt)
        spans[n] = _span(b, fmt, computed=(n == "cell"))
        if spans[n][1] <= 0:
            raise lib.DigaError(f"ratio: {ref} holds '{text}': a quotient of figures above nought is claimed")
    if unknown == "cell":
        (_a, alo, ahi), (_b, blo, bhi) = spans["a"], spans["b"]
        lo, hi, mid = alo / bhi * scale, ahi / blo * scale, _a / _b * scale
        rel = f"{texts['a']} ÷ {texts['b']}" + (f" x {m.group(3).strip()}" if scale != 1 else "")
    elif unknown == "a":
        (_c, clo, chi), (_b, blo, bhi) = spans["cell"], spans["b"]
        lo, hi, mid = clo * blo / scale, chi * bhi / scale, _c * _b / scale
        rel = f"{texts['cell']} x {texts['b']}" + (f" ÷ {m.group(3).strip()}" if scale != 1 else "")
    else:
        (_c, clo, chi), (_a, alo, ahi) = spans["cell"], spans["a"]
        lo, hi, mid = alo * scale / chi, ahi * scale / clo, _a * scale / _c
        rel = f"{texts['a']}" + (f" x {m.group(3).strip()}" if scale != 1 else "") + f" ÷ {texts['cell']}"
    printed = str(st["rows"][here[1]][here[2]] or "")
    _one_reading("ratio", printed, use, lo, hi, rel, fmt)
    full = lambda n: f"{terms[n][2].ref}/{terms[n][4]}/{terms[n][5]}"
    return {"kind": "ratio", "cell": full("cell"), "a": full("a"), "b": full("b"), "scale": (m.group(3) or "1").strip(),
            "sources": [k for k, _t, _o in srcs], "source_texts": [t[:80] for _k, t, _o in srcs], "unknown": unknown,
            "texts": {n: texts[n] for n in ("cell", "a", "b") if n != unknown}, "use": use, "is": f"{float(mid):.4g}",
            "between": [_show(lo), _show(hi)]}


def _not_over_person(el, st: dict, row: str, col: str, use: str) -> None:
    from .element import refuse_over_person
    for i in st["issues"].values():
        if i["open"] and i.get("row") == row and i.get("col") == col:
            refuse_over_person(el, st, i, use, by_claim=True)


def _person_holds(el, st: dict, row: str, col: str, use: str, stored: dict) -> bool:
    if not stored.get("by") or str(stored.get("use", use)) != str(use):
        return False
    printed = str((st["rows"].get(row) or {}).get(col) or "")
    return not printed.strip() or fits_print(printed, use, numfmt.of(el.ref.slug, el.ref))


def stated(claims) -> str | None:
    cl = [x for x in claims or [] if isinstance(x, dict)]
    if any(x.get("kind") == "person" and x.get("untold") for x in cl):
        return "a reviewer looked at the print: not told on this copy, a stated uncertainty: no figure is given"
    if any(x.get("kind") == "untold" for x in cl):
        return "not told on this copy, a stated uncertainty: no figure was restored and none is given"
    if any(x.get("nobody") for x in cl):
        return "a stated uncertainty: the digit is given by arithmetic where nobody can tell it on this copy, and no reader read it"
    return None


def rests_on(claims) -> str:
    if stated(claims):
        return stated(claims)
    person = any(isinstance(s, dict) and s.get("kind") == "person" for s in claims or [])
    checked = any(isinstance(s, dict) and s.get("kind") != "person" for s in claims or [])
    if person and checked:
        return "restored from evidence dig-a checked and by a person's reading"
    return "restored by a person's reading" if person else "restored from evidence dig-a checked"


def holds(el, st: dict, row: str, col: str, use: str, stored: dict) -> bool:
    return lapsed(el, st, row, col, use, stored) is None


def lapsed(el, st: dict, row: str, col: str, use: str, stored: dict) -> str | None:
    if stored.get("kind") == "person":
        return None if _person_holds(el, st, row, col, use, stored) else f"a person's value {stored.get('use', use)} does not fit the cell now"
    slug = el.ref.slug
    check = lambda *a, **k: globals()["check"](*a, kept=stored, **k)
    short = lambda full: full[len(slug) + 1:] if str(full).startswith(slug + "/") else full
    here = lambda full: "/".join(short(full).split("/")[2:]) if short(full).split("/")[:2] == str(el.ref).split("/")[1:3] else short(full)
    try:
        src = lambda x: x if str(x).lower().startswith(("head:", "header:")) else here(x)
        if stored.get("kind") == "same" and stored.get("scale"):
            check(el, st, row, col, use, f"same:{here(stored['cell'])}/{stored['scale']}@" + "&".join(src(x) for x in stored["sources"]))
        elif stored.get("kind") == "same":
            check(el, st, row, col, use, "same:" + here(stored["cell"]))
        elif stored.get("kind") == "sum":
            check(el, st, row, col, use, "sum:" + here(stored["total"]) + "=" + "+".join(here(p) for p in stored["parts"])
                  + (f"±{stored['within']}" if stored.get("within") else ""),
                  together={here(k): v for k, v in (stored.get("together") or {}).items()})
        elif stored.get("kind") == "read":
            check(el, st, row, col, use, "read:")
        elif stored.get("kind") == "untold":
            check(el, st, row, col, use, "untold:")
        elif stored.get("kind") == "rate":
            src = stored["source"]
            check(el, st, row, col, use, f"rate:{here(stored['cell'])}={here(stored['base'])}*{stored['rate']}@"
                  + (src if src.lower().startswith(("head:", "header:")) else here(src)))
        elif stored.get("kind") == "ratio":
            check(el, st, row, col, use, f"ratio:{here(stored['cell'])}={here(stored['a'])}÷{here(stored['b'])}*{stored['scale']}@"
                  + "&".join(src(x) for x in stored["sources"]))
        else:
            return f"a claim of a kind dig-a does not check ({stored.get('kind')!r})"
        return None
    except lib.DigaError as e:
        return str(e)


def say(s: dict) -> str:
    out = _say(s)
    if s.get("seen"):
        x = s["seen"]
        out += (f"; the {x.get('gives')} it gives was named at a look ({', '.join(x.get('by') or []) or 'a crop'}) where readings read "
                f"otherwise ({_who_reads(x.get('other') or {})})")
    elif s.get("own") and s.get("readers") and s.get("kind") != "read":
        from . import glyphs
        x = s["readers"]
        out += (f"; the {x.get('gives')} it gives is what {glyphs.WHO} read there too, sure, in the cell's own box: a correction that "
                f"rests on both, with no look; the readings read {_who_reads(x.get('other') or {})}")
    elif s.get("nobody"):
        from . import glyphs
        x, nb = s["readers"], s["nobody"]
        out += (f"; nobody can tell the {x.get('gives')} it gives on this copy: a look could not (a crop at {x['untold'].get('dpi')} dpi), "
                f"{glyphs.held_words(nb.get('own') or {})}, and the {nb.get('on_record')} on record ({nb.get('families')}) is no "
                f"evidence between the two ({nb.get('confused')}). A stated uncertainty: the value is given by arithmetic, the cell "
                f"keeps its ?; the readings read {_who_reads(x.get('other') or {})}")
    elif (s.get("readers") or {}).get("untold"):
        x = s["readers"]
        out += (f"; the {x.get('gives')} it gives cannot be told on the print (a crop at {x['untold'].get('dpi')} dpi: "
                f"{', '.join(x['untold'].get('by') or [])}); the readings read {_who_reads(x.get('other') or {})}"
                + (f", {x.get('gives')}: {', '.join(x['same'])}" if x.get("same") else ""))
    elif s.get("readers") and s["readers"].get("gives") is not None:
        x = s["readers"]
        out += (f"; at the digit it gives the readers differ ({x.get('gives')}: {', '.join(x.get('same') or [])}; "
                f"{_who_reads(x.get('other') or {})})")
    return out


def _say(s: dict) -> str:
    if s.get("kind") == "untold":
        from . import glyphs
        rd = s.get("readers") or {}
        return (f"not told: nobody can tell the digit on this copy: a look could not (a crop at {(s.get('untold') or {}).get('dpi')} dpi), "
                f"{glyphs.held_words(s.get('own') or {})}, no digit is on record and no sum gives one"
                + (f"; the readings read {_who_reads(rd)}" if rd else "") + ". A stated uncertainty that waits on nobody: the cell "
                "keeps its ?, and a better copy would show it")
    if s.get("kind") == "read" and s.get("own"):
        from . import glyphs
        return (f"{s.get('families')} read {s.get('digit')} at the place ({_who_reads(s.get('readers') or {})}) "
                f"and {glyphs.held_words(s['own'])}: the print shows it. That is the value to use, and the cell keeps its ?")
    if s.get("kind") == "read":
        return (f"the print does not show the digit (a crop at {(s.get('untold') or {}).get('dpi')} dpi could not tell it); "
                f"{s.get('families')} read {s.get('digit')} at the place ({_who_reads(s.get('readers') or {})}): that is "
                "the value to use, and the cell keeps its ?")
    if s.get("kind") == "person" and s.get("untold"):
        from .element import reviewer_words
        when = str(s.get("at") or "")[:10]
        pr = s.get("proposal") or {}
        return (f"a person looked at the print ({reviewer_words(s.get('by'))}{', ' + when if when else ''}) and could not tell it: "
                f"not told on this copy, kept as {s.get('use')}" + (f" ({s['note']})" if s.get("note") else "")
                + (f"; it held {s.get('held')!r} before" if s.get("held") not in (None, s.get("use")) else "")
                + (f"; {pr.get('use')} proposed by {reviewer_words(pr.get('by'))} was not taken" if pr.get("use") not in (None, "") else ""))
    if s.get("kind") == "person":
        from .element import reviewer_words
        when = str(s.get("at") or "")[:10]
        return f"read at the print by a person ({reviewer_words(s.get('by'))}{', ' + when if when else ''}): {s.get('use')}"
    where = lambda full: " ".join(full.split("/", 1)[1].rsplit("/", 2)[:2]) + "/" + full.rsplit("/", 1)[1]
    if s.get("kind") == "same" and s.get("scale"):
        x = Fraction(s["scale"].replace(" ", "")) if "/" not in s["scale"] else Fraction(*map(int, s["scale"].split("/")))
        word = lambda f: _WORD.get(f, f"{_show(f)} times")
        if x > 1:
            return (f"printed whole at {where(s['cell'])}: {s.get('text', '')} = {s.get('use', '')} {word(x)} "
                    f"(the scale printed at {'; '.join(s.get('source_texts') or [])}); of the readings of the hidden digits only this one fits")
        return (f"printed in {word(1 / x)}s at {where(s['cell'])}: {s.get('text', '')} {word(1 / x)} = {s.get('use', '')} "
                f"(the scale printed at {'; '.join(s.get('source_texts') or [])}); of the readings of the hidden digits only this one fits")
    if s.get("kind") == "ratio":
        t, sc = s.get("texts") or {}, "" if s.get("scale") in (None, "1") else f" x {s['scale']}"
        u = s.get("unknown", "cell")
        calc = (f"{t.get('a')} ÷ {t.get('b')}{sc} = {s.get('is')}" if u == "cell" else
                f"{t.get('cell')} x {t.get('b')}{' ÷ ' + s['scale'] if sc else ''} = {s.get('is')}" if u == "a" else
                f"{t.get('a')}{sc} ÷ {t.get('cell')} = {s.get('is')}")
        return (f"{where(s['cell'])} is {where(s['a'])} ÷ {where(s['b'])}{sc} ({'; '.join(s.get('source_texts') or [])}): {calc}; "
                f"of the readings of the hidden digits only {s.get('use')} fits")
    if s.get("kind") == "same":
        return f"the same is printed whole at {s['cell'].split('/', 1)[1]} (‘{s.get('text', '')}’)"
    if s.get("kind") == "sum" and s.get("line"):
        short = lambda k: k.split("/", 1)[1]
        ln = s["line"]
        return (f"the total at {short(s['total'])} is the sum of the line's {', '.join(ln.get('parts') or [])}, and {short(s['parts'][0])} "
                f"is the only one of them printed on this line ({', '.join(ln.get('nothing') or []) or 'no other part'} print"
                f"{'s' if len(ln.get('nothing') or []) == 1 else ''} nothing): the total is that figure (the sum holds on "
                f"{(ln.get('holds') or [0])[0]} lines of the table)")
    if s.get("kind") == "sum":
        short = lambda k: k.split("/", 1)[1]
        out = f"the total at {short(s['total'])} is the sum of {len(s['parts'])} printed cells and closes only with this value"
        if s.get("within"):
            over = sorted({"/".join(short(p).split("/")[:2]) for p in s["parts"]})
            out = (f"the total at {short(s['total'])} is the sum of {len(s['parts'])} printed cells"
                   + (f" over {', '.join(over)}" if len(over) > 1 else "") + f", rounded figures: it closes within {s['within']} with this value")
        if s.get("sub_units"):
            q = s["sub_units"]
            out += (f" (each a quantity over two columns, with its {q.get('mark')} column, {q.get('radix')} {q.get('mark')} to one of the "
                    f"column on its left: the small unit carries)")
        if s.get("together"):
            out += (", together with " + ", ".join(f"{short(k)} = {v}" for k, v in s["together"].items())
                    + " (of every reading of their hidden digits, only this one closes)")
        if s.get("restored"):
            out += ", counting " + ", ".join(f"{short(k)} as restored ({v})" for k, v in s["restored"].items())
        return out
    if s.get("kind") == "rate":
        src = s["source"] if str(s["source"]).lower().startswith(("head:", "header:")) else s["source"].split("/", 1)[1]
        if not s.get("rule"):
            return (f"{s['cell'].split('/', 1)[1]} is {s['rate']} of {s['base'].split('/', 1)[1]} (the rate printed at {src}, "
                    f"‘{s.get('source_text', '')}’), within {s.get('tolerance', '1')}: only this reading fits")
        out = (f"{s['cell'].split('/', 1)[1]} is {s['rate']} of {s['base'].split('/', 1)[1]} (the rate printed at {src}, "
               f"‘{s.get('source_text', '')}’)" + (f" = {s['is']}" if s.get("is") else "")
               + f", {s['rule']} to its last printed place: only this reading fits")
        if s.get("restored"):
            out += ", counting " + ", ".join(f"{k.split('/', 1)[1]} as restored ({v})" for k, v in s["restored"].items())
        return out
    return str(s)
