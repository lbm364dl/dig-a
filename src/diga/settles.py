"""What the print does not show but other print settles (R82).

A digit under a blot, two letters worn away: the cell keeps what is printed (`14.081$26?`), a doubt says why, and a decision says what
to use. Where other print leaves one reading only, that is not a question for a person: the agent restores the value and says what it
rests on, as a claim dig-a can check. Two kinds of claim:

  sum:TOTAL=PART+PART+…   the printed total is the sum of these printed cells, one of which is the doubted cell: with the value to use
                          in its place the sum closes exactly. One unknown in a sum has one answer, so nothing else fits.
  same:CELL               the same words (or the same figure) are printed whole in another cell: the value to use is what stands there.

A cell is `rNNN/col` of the same table, or `pN/part/rNNN/col` of another part of the book. Every other cell of the claim must be
readable (no `?`); a claim that does not hold is refused with the numbers, and the doubt stays a question for a person. The checked
claim is kept on the decision (`settles`); the cell itself is not changed (docs/faithful.md): exports carry the value to use.

An agent cannot use this to make a doubt go away: without a claim that holds, a decision is a suggestion and a person is asked.
"""
from __future__ import annotations

import re

from . import lib, numfmt

HELD = re.compile(r"\?")


def _cell(el, st: dict, ref: str):
    """(element, state, row, col, text) of `rNNN/col` here or `pN/part/rNNN/col` elsewhere in the book."""
    parts = [p for p in str(ref).strip().split("/") if p]
    if len(parts) == 2:
        e, s, (row, col) = el, st, parts
    elif len(parts) == 4:
        from .element import Element
        e = Element(lib.Ref.parse(f"{el.ref.slug}/{parts[0]}/{parts[1]}")).must_exist()
        s, row, col = e.state(), parts[2], parts[3]
    else:
        raise lib.FolioError(f"'{ref}': a cell is rNNN/col (this table) or pN/part/rNNN/col (another part of the book)")
    if row not in s["rows"] or col not in s["rows"][row]:
        raise lib.FolioError(f"{e.ref} has no cell {row}/{col}")
    return e, s, row, col, str(s["rows"][row][col] or "")


def fits_print(printed: str, use: str, fmt=None) -> bool:
    """Does the value to use agree with what the cell shows? Every character the print shows must be there, in order; each `?` stands
    for one character the print does not show (a digit with the thousands mark beside it, a letter). '?815$277' fits '1.815$277',
    not '815$277' (a digit is there, unread) and not '395.686$677'; 'Estados do R?? da Prata' fits 'Estados do Rio da Prata', not
    'Hespanha'."""
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt
    seps = "".join(re.escape(m) for m in (fmt.thousands or ())) or "."
    rx = "".join(rf"[^\s][{seps}]?" if ch == "?" else r"\s+" if ch.isspace() else re.escape(ch)
                 for ch in re.sub(r"\s+", " ", str(printed or "").strip()))
    return re.fullmatch(rx, re.sub(r"\s+", " ", str(use or "").strip()), re.I) is not None


def _doubted(e, s: dict, r: str, c: str) -> list[str]:
    return [i["id"] for i in s["issues"].values() if i["open"] and i.get("row") == r and i.get("col") == c]


def _fold(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().rstrip(".").casefold()


def check(el, st: dict, row: str, col: str, use: str, claim: str) -> dict:
    """The claim, checked: what is kept on the decision. Raises FolioError with the reason when it does not hold."""
    fmt = numfmt.of(el.ref.slug)
    kind, _, spec = str(claim).partition(":")
    kind, spec = kind.strip().lower(), spec.strip()
    here = (str(el.ref), row, col)
    printed = str(st["rows"][row][col] or "")
    if not fits_print(printed, use, fmt):          # the evidence may settle what is NOT shown; it may not contradict what is
        raise lib.FolioError(f"'{use}' does not fit what the cell shows ('{printed}'): every printed character must be there, "
                             f"each ? one character the print does not show")
    if kind == "same":
        e, _s, r, c, text = _cell(el, st, spec)
        if (str(e.ref), r, c) == here:
            raise lib.FolioError("same: names the doubted cell itself; it must be another place where the same is printed whole")
        if HELD.search(text) or _doubted(e, _s, r, c):
            raise lib.FolioError(f"same:{spec} holds '{text}', itself not clear or doubted: it settles nothing")
        if _fold(text) != _fold(use):
            raise lib.FolioError(f"same:{spec} prints '{text}', not '{use}'")
        return {"kind": "same", "cell": f"{e.ref}/{r}/{c}", "text": text}
    if kind == "sum":
        total_ref, eq, parts_s = spec.partition("=")
        refs = [p for p in parts_s.split("+") if p.strip()]
        if not eq or not refs:
            raise lib.FolioError("sum: is TOTAL=PART+PART+… (cells), one of them the doubted cell")
        seen_here, vals, named = 0, [], []
        for i, ref in enumerate([total_ref] + refs):
            e, _s, r, c, text = _cell(el, st, ref)
            mine = (str(e.ref), r, c) == here
            seen_here += mine
            if f"{e.ref}/{r}/{c}" in named:
                raise lib.FolioError(f"sum: {ref} is named twice: each printed cell counts once")
            if not mine and (HELD.search(text) or _doubted(e, _s, r, c)):
                raise lib.FolioError(f"sum: {ref} holds '{text}', itself not clear or doubted: a sum with two unknowns settles neither")
            v = numfmt.value(use if mine else text, fmt)
            if v is None:
                raise lib.FolioError(f"sum: {ref} holds '{use if mine else text}', not a figure in this book's format")
            vals.append(v)
            named.append(f"{e.ref}/{r}/{c}")
        if seen_here != 1:
            raise lib.FolioError("sum: the doubted cell must be in the sum exactly once (as the total or as one of its parts)")
        if vals[0] != sum(vals[1:]):
            raise lib.FolioError(f"sum: with '{use}' the parts add to {sum(vals[1:])} and the total is {vals[0]}: it does not close "
                                 f"(off by {vals[0] - sum(vals[1:])})")
        return {"kind": "sum", "total": named[0], "parts": named[1:]}
    raise lib.FolioError("a claim is sum:TOTAL=PART+PART+… or same:CELL (docs/review.md, settled by evidence)")


def holds(el, st: dict, row: str, col: str, use: str, stored: dict) -> bool:
    """Does a claim kept on a decision still hold against the cells as they are now? (the viewer before it lists a cell as restored,
    `harness done`): a cell of the claim corrected or doubted since takes the restoration back to a person."""
    slug = el.ref.slug
    short = lambda full: full[len(slug) + 1:] if str(full).startswith(slug + "/") else full
    here = lambda full: "/".join(short(full).split("/")[2:]) if short(full).split("/")[:2] == str(el.ref).split("/")[1:3] else short(full)
    try:
        if stored.get("kind") == "same":
            check(el, st, row, col, use, "same:" + here(stored["cell"]))
        elif stored.get("kind") == "sum":
            check(el, st, row, col, use, "sum:" + here(stored["total"]) + "=" + "+".join(here(p) for p in stored["parts"]))
        else:
            return False
        return True
    except lib.FolioError:
        return False


def say(s: dict) -> str:
    """One checked claim in a reader's words."""
    if s.get("kind") == "same":
        return f"the same is printed whole at {s['cell'].split('/', 1)[1]} (‘{s.get('text', '')}’)"
    if s.get("kind") == "sum":
        return f"the total at {s['total'].split('/', 1)[1]} is the sum of {len(s['parts'])} printed cells and closes only with this value"
    return str(s)
