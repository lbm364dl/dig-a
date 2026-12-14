"""R132: sums and lines across the parts of a book.

A statistical table goes on over pages: a block's heading on one page, its total two pages on ('SUÈDE', 'SUÈDE (Suite)', 'TOTAUX').
And a book prints the same line in more than one table (a country's goods in one, a good's countries in another). Neither is in the
table a doubt sits on, so neither was at the doubt. Both are evidence a cell has (aligned.py), found here from the book's own record:

- `before(el)`: the parts this table may go on from, in reading order: what the book declares (`part_of … --continues-from`), the
  table with as many columns printed before it on its page (to its left, or above it), the last such table of the page before, the
  table of its own name there. Which one it is, the print says (a '(Suite)' heading names the block) or the figures do (the sum).
- `continued(el, st)`: for each total line whose block is cut by the top of the table (no heading that starts a block and no total
  above it), the block's lines on the parts before, back to the heading or total that starts it. A relation like those of
  checks.block_sums, its far cells named `pN/part/rNNN` with their own column ids. Believed when the print says it (a recorded
  total, the heading it goes on from) or the figures do (it closes in a column). Figures printed in a stated multiple unit ('mille
  fr.', thousands) are rounded, each by half a unit at most: n of them add to their total within (n + 1) / 2 (`tol`), unless the
  table's own sums in that column close exactly.
- `book_lines(slug)`: every line with figures of the book's live tables, with its label, the heading it stands under and its
  figures; `elsewhere(el, st, row, cands)`: the lines of other parts that print the same thing: the label under the same heading, or
  label and heading the other way round (a country's goods table against a good's countries table). Lines, never a verdict: adding
  several of them up is the agent's.
- `resting(slug)`: the records (a claim, a relation) that name cells of another part, by that part: a correction there says who
  rests on it.

Nothing here writes. Nothing is a book's layout: headings, totals and continuation marks are read from the recorded roles and the
labels, in the languages the library holds."""
from __future__ import annotations

import functools
import re

from . import lib, numfmt
from .structure import label_cells, reach, wrapped_cells

# a heading printed again where a block goes on ('SUÈDE (Suite)', 'Table 12 (continued)', 'Vervolg', '— Suite et fin')
CONT = re.compile(r"\(\s*(?:suite(?:\s+et\s+fin)?|fin|continued|concluded|cont(?:inu(?:ed|ación|ação|a))?\.?|cont['’]d|conclus(?:ion|ão)|"
                  r"vervolg|slot|fortsetzung|forts\.?|schlu(?:ss|ß)|segue|seguito|continuaci[oó]n|continua[cç][aã]o)\s*\.?\s*\)"
                  r"|[—–-]\s*(?:suite(?:\s+et\s+fin)?|continued|vervolg|fortsetzung)\s*\.?\s*$", re.I)
MAX_PARTS = 4           # a block is followed back over this many parts at most
MAX_LINES = 400         # and over this many lines
_PAGES: dict = {}       # (slug, page) -> [(element, state)] of its live tables
_LINES: dict = {}       # slug -> (signature, lines)
_BEFORE: dict = {}      # element ref -> its candidate predecessors
_RESTING: dict = {}     # slug -> (signature, {far part: [records]})


# ---- the parts of a book, in reading order ---------------------------------------------------------------------------------------

def _tables(slug: str, page: int) -> list[tuple]:
    """The live tables of a page: [(element, state)], not retired, not scratch, with rows."""
    key = (slug, page)
    sig = _page_sig(slug, page)
    hit = _PAGES.get(key)
    if hit is None or hit[0] != sig:
        from .element import all_elements
        from .items import working
        out = []
        if page >= 1 and sig:
            for el in all_elements(slug, pages={page}):
                try:
                    st = el.state()
                except lib.DigaError:
                    continue
                if st.get("kind") == "table" and st.get("base") and st.get("rows") and not st.get("retired") and not working(el, st):
                    out.append((el, st))
        if len(_PAGES) > 4000:
            _PAGES.clear()
        hit = _PAGES[key] = (sig, out)
    return hit[1]


def _page_sig(slug: str, page: int) -> tuple:
    """What says a page's parts are as they were: each event log's size."""
    if page < 1:
        return ()
    try:
        return tuple(sorted((str(p), p.stat().st_size) for p in (lib.source_dir(slug) / "pages" / f"{page:04d}").glob("*/events.jsonl")))
    except OSError:
        return ()


def _place(el, st):
    try:
        return el.region(st)[0]
    except Exception:          # noqa: BLE001  (no reading with a box: no place known)
        return None


def _natural(name: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]


def _in_order(parts: list[tuple]) -> list[tuple]:
    """Tables of one page in reading order: one to the left of another before it, else the upper one first; by name where a place
    is not known."""
    boxes = {str(e.ref): _place(e, s) for e, s in parts}

    def cmp(a, b):
        A, B = boxes[str(a[0].ref)], boxes[str(b[0].ref)]
        if A and B:
            overlap = min(A[2], B[2]) - max(A[0], B[0])
            if overlap < 0.3 * min(A[2] - A[0], B[2] - B[0]):          # side by side
                return -1 if A[0] < B[0] else 1
            if abs(A[1] - B[1]) > 1:
                return -1 if A[1] < B[1] else 1
        x, y = _natural(a[0].ref.element), _natural(b[0].ref.element)
        return -1 if x < y else 1 if x > y else 0
    return sorted(parts, key=functools.cmp_to_key(cmp))


def before(el, st: dict | None = None) -> list[tuple]:
    """The parts this table may go on from, the likeliest first: [(element, state, how said)]. As many columns as it has (a table
    continued over pages keeps its columns). The declared one (`part_of … --continues-from`); the one printed before it on its page;
    else, on the page before, the last in reading order and the one of its own name."""
    key = str(el.ref)
    st = st or el.state()
    slug, page, n = el.ref.slug, el.ref.page, len(st.get("columns") or [])
    sig = (_page_sig(slug, page), _page_sig(slug, page - 1), _page_sig(slug, page - 2))
    if key in _BEFORE and _BEFORE[key][0] == sig:
        return _BEFORE[key][1]
    out: list[tuple] = []

    def add(e, s, how):
        if str(e.ref) != key and str(e.ref) not in [str(x[0].ref) for x in out]:
            out.append((e, s, how))
    try:
        from . import items
        po = items.part_of(el) or {}
    except Exception:          # noqa: BLE001
        po = {}
    if po.get("continues_from"):
        cands = [(e, s) for e, s in _tables(slug, int(po["continues_from"])) if len(s["columns"]) == n]
        named = [x for x in cands if x[0].ref.element == el.ref.element]
        for e, s in (named or _in_order(cands)[-1:]):
            add(e, s, f"declared: it goes on from pdf {po['continues_from']}")
    same = [(e, s) for e, s in _tables(slug, page) if len(s["columns"]) == n]
    order = _in_order(same)
    i = next((k for k, x in enumerate(order) if str(x[0].ref) == key), 0)
    if i > 0:
        add(*order[i - 1], "printed before it on its page")
    else:
        for p in (page - 1, page - 2):
            cands = [(e, s) for e, s in _tables(slug, p) if len(s["columns"]) == n]
            if cands:
                last = _in_order(cands)[-1]
                add(*last, f"the last table of pdf {p} with its columns")
                for e, s in cands:
                    if e.ref.element == el.ref.element:
                        add(e, s, f"the table of its name on pdf {p}")
                break
            if _tables(slug, p):
                break               # the page before holds tables of another make: nothing to go on from
    if len(_BEFORE) > 4000:
        _BEFORE.clear()
    _BEFORE[key] = (sig, out)
    return out


def after(el, st: dict | None = None) -> list[tuple]:
    """The parts that may go on from this table: [(element, state)]: those of its page and of the next two that name it among the
    parts they may go on from (`before`)."""
    st = st or el.state()
    slug, page, n = el.ref.slug, el.ref.page, len(st.get("columns") or [])
    out = []
    for p in (page, page + 1, page + 2):
        for e, s in _tables(slug, p):
            if str(e.ref) != str(el.ref) and len(s["columns"]) == n and any(str(x[0].ref) == str(el.ref) for x in before(e, s)):
                out.append((e, s))
        if out and p > page:
            break
    return out


# ---- a block that goes on over parts ---------------------------------------------------------------------------------------------

def _short(el) -> str:
    return f"p{el.ref.page}/{el.ref.element}"


def far_key(el, row: str) -> str:
    """A row of another part as a relation names it: pN/part/rNNN."""
    return f"{_short(el)}/{row}"


def _roles(st: dict) -> dict:
    from . import structure
    try:
        return structure.roles(st)
    except Exception:          # noqa: BLE001
        return {}


def heading_name(text: str) -> str:
    """A heading without its continuation mark: 'SUÈDE (Suite)' is 'SUÈDE'."""
    return " ".join(CONT.sub(" ", str(text or "")).split()).strip(" .:—–-")


def _words_of(st: dict, rid: str) -> str:
    cells = st["rows"].get(rid) or {}
    return " ".join(str(v).strip() for v in cells.values() if v and not any(ch.isdigit() for ch in str(v)) and re.search(r"[^\W\d_]{2}", str(v)))


def _heading_text(st: dict, rid: str) -> str:
    """A heading row's words (its figures, a tariff rate printed before the item's name, left out)."""
    cells = st["rows"].get(rid) or {}
    vals = [str(v).strip() for v in cells.values() if v and re.search(r"[^\W\d_]{2}", str(v))]
    return max(vals, key=len) if vals else ""


def _walk(st: dict, roles: dict, upto: int, pos: int, fmt) -> dict:
    """The lines above row index `upto` that have a figure in the column at `pos`, going up to where their block starts.
    {members: [row ids, top down], end: 'heading' | 'total' | 'carried' | 'top', at: the row that ends it, name: the heading's name,
    cont: the name of a continuation heading met ('SUÈDE' of 'SUÈDE (Suite)'), soft: [(row, how many members are below it, name)] for
    lines of words no role is recorded on (they may start the block, or be a line of it)}."""
    from .structure import NOT_DATA
    rows = list(st["rows"])
    cols = [c["id"] for c in st["columns"]]
    col = cols[pos] if pos < len(cols) else None
    out = {"members": [], "end": "top", "at": None, "name": None, "cont": None, "soft": []}
    heads = reach(st)["heads"]
    last = next((rows[k] for k in range(upto - 1, -1, -1) if (roles.get(rows[k]) or {}).get("role") not in NOT_DATA), None)
    for k in range(upto - 1, -1, -1):
        rid = rows[k]
        r = roles.get(rid) or {}
        role, rec = r.get("role") or "data", bool(r.get("recorded"))
        v = str((st["rows"][rid] or {}).get(col) or "").strip() if col else ""
        if role in NOT_DATA:
            continue
        if role in ("total", "subtotal"):
            out.update(end="total", at=rid)
            break
        if role == "carried":
            out["members"].insert(0, rid)
            out.update(end="carried", at=rid)
            break
        if role in ("section", "item"):
            text = _heading_text(st, rid)
            if CONT.search(text):
                out["cont"] = out["cont"] or heading_name(text)
                continue
            got = heads.get(rid)
            if rec and got and got["how"] != "assumed" and last != rid and last not in got["rows"]:
                continue
            if rec:
                out.update(end="heading", at=rid, name=heading_name(text))
                break
            out["soft"].append((rid, len(out["members"]), heading_name(text)))
            continue
        if v and (("?" in v and re.search(r"[\d?]", v)) or numfmt.value(v, fmt) is not None):
            out["members"].insert(0, rid)
    return out


def _alike(a: str, b: str) -> bool:
    from .element import _norm
    a, b = _norm(a or ""), _norm(b or "")
    return bool(a) and bool(b) and (a == b or a.startswith(b) or b.startswith(a))


def _total_rows(st: dict, roles: dict) -> list[str]:
    return [r for r in st["rows"] if (roles.get(r) or {}).get("role") in ("total", "subtotal")]


def rounded_column(st: dict, col: str) -> bool:
    """Does the column's printed head state a multiple unit (mille fr., thousands, 1.000 kg, millions)? Its figures are then rounded."""
    from . import settles
    c = next((c for c in st.get("columns") or [] if c["id"] == col), None)
    if c is None:
        return False
    texts = [str(c.get("name") or "")] + [str(h.get("text") or "") for h in st.get("header") or [] if col in (h.get("cols") or [])]
    text = " ".join(texts)
    if re.search(r"%|‰|per\s*cent|pour\s*cent|por\s*cien|procent|prozent", text, re.I):
        return False
    return any(f >= 10 for f in settles._scales_in(text))


def _exact_here(st: dict, col: str, fmt, memo: dict | None = None) -> bool:
    """Do the table's own sums down the lines close exactly in this column, twice or more? Then its totals are sums of the printed
    figures, not rounded apart from them."""
    from . import checks
    memo = memo if memo is not None else {}
    if "rels" not in memo:
        try:
            memo["rels"] = checks.table_sums(st, fmt)
        except Exception:          # noqa: BLE001
            memo["rels"] = []
    rels = memo["rels"]
    n = 0
    for rel in rels:
        if rel.get("axis") != "rows" or rel.get("of") == "mean" or rel.get("unbelieved") or (rel.get("at") and rel["at"] != col):
            continue
        mc = rel.get("member_col") or col
        t = numfmt.value(str(st["rows"].get(rel["total"], {}).get(col) or ""), fmt)
        ms = [numfmt.value(str(st["rows"].get(m, {}).get(mc) or ""), fmt) for m in rel["members"]]
        ms = [m for m in ms if m is not None]
        if t is not None and len(ms) >= 2 and abs(t - sum(ms)) < 1e-9:
            n += 1
    return n >= 2


def continued(el, st: dict | None = None, fmt=None, local: bool = False) -> list[dict]:
    """The sums of the table's totals whose block began on a part before (module docstring). One relation per total line and column
    it has a figure in: {axis rows, total, members (far rows as pN/part/rNNN), of 'block over pages', at, terms, far: {far row:
    cells}, over: the parts, start: where the block starts, tol, n, closes_in: the columns it closes in, believed, bad: [{row, col,
    printed, sum}] where it does not close and nothing in it is held}. [] where no total's block is cut by the top of the table.

    `local`: also the block of a total line that no role is recorded on (its label says total: 'TOTAUX') and that starts on its own
    part, from the heading or total above it: the table's own sums take recorded totals only (checks.block_sums), so such a block was
    in no sum (tabgencom p70: 'POLOGNE' … 'TOTAUX'). Given only where the figures say it is one (it closes in a column); marked
    `local`."""
    st = st or el.state()
    if st.get("kind") != "table" or not st.get("rows"):
        return []
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    return _continued(el, st, fmt, {"exact": exact_kind(el, st, fmt)}, local)


def _continued(el, st: dict, fmt, memo: dict, local: bool = False) -> list[dict]:
    roles = _roles(st)
    rows = list(st["rows"])
    cols = [c["id"] for c in st["columns"]]
    out = []
    for T in _total_rows(st, roles):
        ti = rows.index(T)
        figs = [p for p, c in enumerate(cols) if p > 0 and _fig(st["rows"][T].get(c), fmt)]
        if not figs:
            continue
        probe = _walk(st, roles, ti, figs[0], fmt)
        if probe["end"] != "top":       # the block starts on this part: the table's own sums have it where its total is recorded
            if local and not (roles.get(T) or {}).get("recorded") and probe["end"] in ("heading", "total"):
                one = {"parts": [(el, st, probe["members"])], "end": probe["end"], "name": probe["name"], "at": (el, probe["at"]),
                       "cont": probe["cont"], "soft": [(el, rid, below, nm) for rid, below, nm in probe["soft"]], "how": [],
                       "n": len(probe["members"]), "near_soft": bool(probe["soft"])}
                out += [dict(r, local=True) for r in _block(el, st, roles, T, ti, figs, fmt, memo, [one]) if r["closes_in"]]
            continue
        got = _block(el, st, roles, T, ti, figs, fmt, memo)
        if local:                       # a block that turns out to start on this part, at a heading no role is recorded on
            got = [dict(r, local=True) if len(r["over"]) == 1 else r for r in got if len(r["over"]) > 1 or r["closes_in"]]
        else:
            got = [r for r in got if len(r["over"]) > 1]
        if got:
            out += got
    return out


_GAPS: dict = {}        # element ref -> (signature, the gaps of its block sums in columns of a stated multiple unit)
EXACT_MIN = 3           # block sums of the neighbourhood that close to the unit before its figures are taken as adding exactly


def gaps_of(el, st: dict, fmt) -> list[float]:
    """What each block sum of the part is off by (the total less its lines), in its columns whose head states a multiple unit: the
    blocks that start on the part and those that began on a part before. A sum with a cell not fully read is left out."""
    key = str(el.ref)
    sig = (_page_sig(el.ref.slug, el.ref.page), _page_sig(el.ref.slug, el.ref.page - 1), _page_sig(el.ref.slug, el.ref.page - 2))
    if key in _GAPS and _GAPS[key][0] == sig:
        return _GAPS[key][1]
    roles = _roles(st)
    rows = list(st["rows"])
    cols = [c["id"] for c in st["columns"]]
    rounded = {p for p, c in enumerate(cols) if rounded_column(st, c)}
    out = []
    if rounded:
        for r in _continued(el, st, fmt, {"exact": False}):
            if cols.index(r["at"]) in rounded and not r.get("unchecked"):
                b = (r["bad"] or r["near"] or [None])[0]
                out.append(float(b["printed"] - b["sum"]) if b else 0.0)
        for T in _total_rows(st, roles):
            ti = rows.index(T)
            for p in sorted(rounded):
                v = str(st["rows"][T].get(cols[p]) or "").strip()
                t = numfmt.value(v, fmt) if v and "?" not in v else None
                if t is None:
                    continue
                w = _walk(st, roles, ti, p, fmt)
                if w["end"] in ("top", "carried") or len(w["members"]) < 2:
                    continue
                vals = [str(st["rows"][m].get(cols[p]) or "") for m in w["members"]]
                if any("?" in x for x in vals):
                    continue
                out.append(float(t - sum(numfmt.value(x, fmt) or 0 for x in vals)))
    if len(_GAPS) > 4000:
        _GAPS.clear()
    _GAPS[key] = (sig, out)
    return out


def exact_kind(el, st: dict, fmt) -> bool:
    """Do the figures printed in a multiple unit add to their totals exactly hereabouts? A head in thousands says the figures are
    rounded, not how the totals were made: a book that adds its printed lines (a residual line 'other articles' among them) closes to
    the unit; one that rounds each figure from its own full value misses by one or two as often as not. Read from the book's own
    sums: those of this part, of the two it goes on from and of the two that go on from it. Exact when EXACT_MIN of them close to the
    unit and more than twice as many as miss by one or two (misreads miss by 3, 30, 300: they say nothing either way)."""
    parts, seen = [(el, st)], {str(el.ref)}
    cur = (el, st)
    for _ in range(2):
        nxt = before(*cur)
        if not nxt:
            break
        cur = (nxt[0][0], nxt[0][1])
        if str(cur[0].ref) not in seen:
            seen.add(str(cur[0].ref))
            parts.append(cur)
    cur = (el, st)
    for _ in range(2):
        nxt = after(*cur)
        if not nxt:
            break
        cur = nxt[0]
        if str(cur[0].ref) not in seen:
            seen.add(str(cur[0].ref))
            parts.append(cur)
    gaps = [g for e, s in parts for g in gaps_of(e, s, fmt)]
    exact = sum(1 for g in gaps if abs(g) < 1e-9)
    small = sum(1 for g in gaps if 1e-9 <= abs(g) <= 2 + 1e-9)
    return exact >= EXACT_MIN and exact > 2 * small


def continuing(el, st: dict | None = None, fmt=None) -> list[dict]:
    """The sums the table's lines are in whose total stands on a part after it (a block whose heading is here and whose TOTAUX is a
    page or two on): `continued` of the parts that go on from this one, each relation that takes lines of this table, named from
    here: this table's rows by their ids, every other part's as pN/part/rNNN (the total among them)."""
    st = st or el.state()
    if st.get("kind") != "table" or not st.get("rows"):
        return []
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    me = _short(el) + "/"
    out, seen, todo = [], {str(el.ref)}, [(e, s, 1) for e, s in after(el, st)]
    while todo:
        e, s, depth = todo.pop(0)
        if str(e.ref) in seen:
            continue
        seen.add(str(e.ref))
        there = _short(e) + "/"
        for rel in continued(e, s, fmt):
            if not any(str(k).startswith(me) for k in rel["members"]):
                continue
            name = lambda k: k[len(me):] if str(k).startswith(me) else k if "/" in str(k) else there + k      # noqa: E731
            far = {k: v for k, v in (rel.get("far") or {}).items() if not k.startswith(me)}
            for k in [rel["total"], *rel["members"]]:
                if "/" not in str(k):
                    far[there + k] = dict(s["rows"][k])
            out.append({**rel, "total": name(rel["total"]), "members": [name(k) for k in rel["members"]], "far": far,
                        "terms": {"total": [[name(r), c, w] for r, c, w in rel["terms"]["total"]],
                                  "members": [[name(r), c, w] for r, c, w in rel["terms"]["members"]]},
                        "bad": [dict(b, row=name(b["row"])) for b in rel.get("bad") or []],
                        "near": [dict(b, row=name(b["row"])) for b in rel.get("near") or []]})
        if depth < MAX_PARTS - 1:
            todo += [(e2, s2, depth + 1) for e2, s2 in after(e, s)]
    return out


def _fig(v, fmt) -> bool:
    v = str(v or "").strip()
    return bool(v) and (numfmt.value(v, fmt) is not None or ("?" in v and bool(re.search(r"\d", v))))


def _chain(el, st, roles, ti: int, pos: int, fmt, first: tuple | None) -> dict | None:
    """One way back from a total line: its lines on this part, then on the parts before (`first`: the part it goes on from; after it
    each part's own likeliest), to the block's start. {parts: [(element, state, [member rows])] nearest last, end, name, cont, soft:
    [(element, row, lines of the block from there on, name)], how}."""
    here = _walk(st, roles, ti, pos, fmt)
    parts = [(el, st, here["members"])]
    soft = [(el, rid, below, nm) for rid, below, nm in here["soft"]]      # the block may start on this part, at a heading with no role
    cont = here["cont"]
    cur, how, n = first, [], len(here["members"])
    end, name, at = "top", None, None
    for _ in range(MAX_PARTS):
        if cur is None:
            break
        e, s, said = cur
        how.append(f"{_short(e)} ({said})")
        w = _walk(s, _roles(s), len(s["rows"]), pos, fmt)
        for rid, below, nm in w["soft"]:
            soft.append((e, rid, n + below, nm))
        parts.insert(0, (e, s, w["members"]))
        n += len(w["members"])
        cont = cont or w["cont"]
        if w["end"] != "top" or n > MAX_LINES:
            end, name, at = w["end"], w["name"], (e, w["at"])
            break
        nxt = before(e, s)
        cur = nxt[0] if nxt else None
    return {"parts": parts, "end": end, "name": name, "at": at, "cont": cont, "soft": soft, "how": how, "n": n,
            "near_soft": bool(here["soft"])}


def _block(el, st, roles, T: str, ti: int, figs: list[int], fmt, memo: dict | None = None, chains: list | None = None) -> list[dict]:
    """The relations of one total line over the parts before, by the way back the print names or the figures close on. `chains`:
    the ways back to try (a block on its own part: the one); else one from each part the table may go on from."""
    cols = [c["id"] for c in st["columns"]]
    memo = memo if memo is not None else {}
    best = None
    for ch in (chains if chains is not None else [_chain(el, st, roles, ti, figs[0], fmt, first) for first in before(el, st)]):
        if ch is None or (chains is None and len(ch["parts"]) < 2):
            continue
        # the starts to try: where the walk ended (a recorded heading, a total), then each line of words no role is recorded on
        starts = [(None, ch["n"], ch["name"], ch["end"])] + [((e, rid), n_, nm, "soft") for e, rid, n_, nm in ch["soft"]]
        for start, n_lines, name, kind in starts:
            cells = _cells(ch, start, figs, fmt)
            if cells is None:
                continue
            cells = _with_total(cells, st, T, figs, fmt)
            closes, gaps = [], {}
            for p in figs:
                t, vals, held = cells[p]
                if held or t is None or len(vals) < 1:
                    continue
                g = t - sum(v for _k, _c, v in vals)
                tol = _tolerance(st, cols[p], len(vals), fmt, memo)
                gaps[p] = (g, tol)
                if abs(g) <= tol + 1e-9:
                    closes.append(p)
            named = bool(ch["cont"] and name and _alike(ch["cont"], name))
            # said by the print: the heading a '(Suite)' names, or (no heading printed again) the recorded heading or total the lines
            # run back to; not where a line of words with no role stands between (it may start a block of its own)
            declared = not ch["near_soft"] and (kind == "heading" and (named or not ch["cont"]) or kind == "total")
            score = (len(closes), 2 if named else 1 if declared else 0, -n_lines)
            if best is None or score > best[0]:
                best = (score, ch, start, name, kind, cells, closes, gaps, named, declared)
        if best and best[0][0] and best[8]:
            break                       # named by the print and closing: no other way back is tried
    if best is None:
        return []
    score, ch, start, name, kind, cells, closes, gaps, named, declared = best
    if not closes and not declared:
        return []                       # neither the print nor the figures say these lines are its block
    role_T = (roles.get(T) or {})
    said_total = role_T.get("role") in ("total", "subtotal")
    where = (f"the heading '{name}'" if name else "the total before it" if kind == "total" else "the top of the part") + \
        (f" ({_short(start[0])}/{start[1]})" if start else f" ({_short(ch['at'][0])}/{ch['at'][1]})" if ch.get("at") and ch["at"][1] else "")
    out = []
    for p in figs:
        t, vals, held = cells[p]
        if not vals:
            continue
        col = cols[p]
        tol = _tolerance(st, col, len(vals), fmt, memo)
        members = [k for k, _c, _v in vals] + [k for k, _c in held if k != T]
        order = [k for part in _keys(ch, start) for k in part if k in set(members)]
        far = {}
        for e, s, _m in ch["parts"]:
            if e is el:
                continue
            for rid in s["rows"]:
                k = far_key(e, rid)
                if k in order:
                    far[k] = dict(s["rows"][rid])
        colof = {k: c for k, c, _v in vals} | {k: c for k, c in held}
        rel = {"axis": "rows", "total": T, "members": order, "of": "block over pages", "at": col, "comparable": 1, "matches": 0, "bad": [],
               "near": [], "terms": {"total": [[T, col, 1]], "members": [[k, colof[k], 1] for k in order]}, "far": far,
               "over": [_short(e) for e, _s, m in ch["parts"] if any(far_key(e, r) in order or (e is el and r in order) for r in m)],
               "start": where, "how": "; ".join(ch["how"]), "tol": tol, "n": len(order), "closes_in": [cols[q] for q in closes],
               "believed": bool(said_total and (closes or declared)), "named": named, "slug": el.ref.slug}
        if held:
            rel["unchecked"] = True
        elif t is not None:
            s_ = sum(v for _k, _c, v in vals)
            if abs(t - s_) <= tol + 1e-9:
                rel["matches"] = 1
                if abs(t - s_) > 1e-9:
                    rel["near"].append({"row": T, "col": col, "printed": t, "sum": s_})
            else:
                rel["bad"].append({"row": T, "col": col, "printed": t, "sum": s_})
        out.append(rel)
    return out


def rounding(el, st: dict, col: str, fmt=None) -> tuple[bool, str]:
    """(are the figures of this column rounded, as a sum counts it; why not). Rounded: its printed head states a multiple unit
    (thousands, mille fr.) and nothing shows its figures add exactly: not the table's own sums in the column (`_exact_here`), not the
    block sums of this part and its neighbours (`exact_kind`). The one answer behind a block's `tol`, and the only ground on which a
    claim or a relation may say `±N` for a figure printed as it stands (judge 0338)."""
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    if not rounded_column(st, col):
        return False, f"the head over {col} states no multiple unit (thousands, mille fr.): its figures are not rounded"
    if _tolerance(st, col, 1, fmt, {"exact": exact_kind(el, st, fmt)}) <= 0:
        return False, f"the sums of this part of the book close to the unit in such columns: the figures of {col} add exactly"
    return True, ""


def _tolerance(st: dict, col: str, n: int, fmt, memo: dict | None = None) -> float:
    """How far n printed lines may add from their printed total in this column: nothing; or, where the column's head states a
    multiple unit and nothing shows that its figures add exactly (the table's own sums there, `_exact_here`; the block sums of the
    neighbourhood, `exact_kind`: memo['exact']), half a unit a figure, the total's own with them."""
    memo = memo if memo is not None else {}
    k = ("rounded", col)
    if k not in memo:
        memo[k] = rounded_column(st, col) and not memo.get("exact") and not _exact_here(st, col, fmt, memo)
    return (n + 1) / 2 if memo[k] else 0.0


def _keys(ch: dict, start) -> list[list[str]]:
    """The member rows of a chain as relation keys, part by part top down, from `start` (a soft heading: only the lines after it)."""
    out, on = [], start is None
    for e, s, members in ch["parts"]:
        ks = []
        rows = list(s["rows"])
        for rid in members:
            if not on and start is not None and e is start[0] and rows.index(rid) > rows.index(start[1]):
                on = True
            if on:
                ks.append(rid if e is ch["parts"][-1][0] else far_key(e, rid))
        if start is not None and e is start[0]:
            on = True
        out.append(ks)
    return out


def _cells(ch: dict, start, figs: list[int], fmt) -> dict | None:
    """{column position: (None, [(member key, its column id, value)], [(key, column id) of cells not fully read])}: the lines of a
    way back from `start`, each part's column at the same place. None where a part has fewer columns or the block has under two lines."""
    out = {}
    keys = _keys(ch, start)
    if sum(len(k) for k in keys) < 2:
        return None
    for p in figs:
        vals, held = [], []
        for (e, s, _members), ks in zip(ch["parts"], keys):
            cols = [c["id"] for c in s["columns"]]
            if p >= len(cols):
                return None
            c = cols[p]
            for k in ks:
                rid = k.rsplit("/", 1)[-1]
                v = str((s["rows"].get(rid) or {}).get(c) or "").strip()
                if "?" in v:
                    held.append((k, c))
                    continue
                x = numfmt.value(v, fmt)
                if x is not None:
                    vals.append((k, c, x))
        out[p] = (None, vals, held)
    return out


def _with_total(cells: dict, st: dict, T: str, figs: list[int], fmt) -> dict:
    cols = [c["id"] for c in st["columns"]]
    out = {}
    for p in figs:
        _t, vals, held = cells[p]
        v = str(st["rows"][T].get(cols[p]) or "").strip()
        if "?" in v:
            out[p] = (None, vals, list(held) + [(T, cols[p])])
        else:
            out[p] = (numfmt.value(v, fmt), vals, held)
    return out


# ---- the same line elsewhere in the book -----------------------------------------------------------------------------------------

def _sig(slug: str):
    """What says the book's tables are as they were: the newest event log's time and how many there are."""
    root = lib.source_dir(slug) / "pages"
    n, newest = 0, 0
    try:
        for log in root.glob("*/*/events.jsonl"):
            n += 1
            newest = max(newest, log.stat().st_mtime_ns)
    except OSError:
        pass
    return n, newest


def book_lines(slug: str) -> list[dict]:
    """Every line with figures of the book's live tables: {ref: pN/part, page, row, label, lw: its words, head: the heading it stands
    under ('SUÈDE'; '29. — POIL DE MESSINE'), hw, figs: {column: text}}. Kept in memory while no table of the book changes."""
    sig = _sig(slug)
    hit = _LINES.get(slug)
    if hit and hit[0] == sig:
        return hit[1]
    from . import track
    if track.enabled():
        out = _kept_lines(slug)
    else:
        out = _stitch([_part_lines(el, st, numfmt.of(slug)) for el, st in _live_tables(slug)])
    if len(_LINES) > 6:
        _LINES.clear()
    _LINES[slug] = (sig, out)
    return out


_UP = "\0up"


def _live(el, st: dict) -> bool:
    from .items import working
    return bool(st.get("kind") == "table" and st.get("base") and st.get("rows") and not st.get("retired") and not working(el, st))


def _live_tables(slug: str) -> list[tuple]:
    from .element import all_elements
    els = []
    for el in all_elements(slug):
        try:
            st = el.state()
        except lib.DigaError:
            continue
        if _live(el, st):
            els.append((el, st))
    els.sort(key=lambda x: (x[0].ref.page, _natural(x[0].ref.element)))
    return els


def _part_lines(el, st: dict, fmt) -> dict:
    from .element import label_of
    roles = _roles(st)
    cols = st["columns"]
    head = None
    first = True
    need = False
    R = reach(st)
    named: dict = {}
    inwrap = {r for w in R["wraps"] for r in w["rows"] if r != w["figures"]}
    lines = []
    for rid, cells in st["rows"].items():
        if rid in inwrap:
            continue
        role = (roles.get(rid) or {}).get("role") or "data"
        up = R["under"].get(rid)
        while up and up not in named and up in R["under"]:
            up = R["under"][up]
        if up in named:
            head = named[up]
        if role in ("section", "item"):
            text = _heading_text(st, rid)
            if CONT.search(text) or not text:
                head = heading_name(text) or head
            else:
                head = text
            named[rid] = head
            first = False
            continue
        if role in ("note", "units", "head"):
            continue
        figs = {c["id"]: str(cells.get(c["id"]) or "").strip() for c in cols[1:]
                if _fig(cells.get(c["id"]), fmt) and not re.search(r"[^\W\d_]{3}", str(cells.get(c["id"]) or ""))}
        if not figs:
            continue
        if head is None and first:
            head, need = _UP, True
        first = False
        label = label_of(cols, label_cells({**st, "rows": {**st["rows"], rid: wrapped_cells(st, rid, R["wraps"])}}, rid, R["gathers"]), fmt)
        lines.append({"ref": _short(el), "page": el.ref.page, "row": rid, "label": label, "lw": _name_words(label),
                      "head": head, "hw": None if head == _UP else _name_words(head or ""), "figs": figs})
    pred = None
    if need:
        for e, _s, _how in before(el, st)[:1]:
            pred = str(e.ref)
    return {"ref": str(el.ref), "lines": lines, "last": head, "pred": pred}


def _stitch(parts: list[dict]) -> list[dict]:
    out = []
    last_head: dict = {}
    for p in parts:
        h0 = last_head.get(p["pred"]) if p["pred"] else None
        for x in p["lines"]:
            if x["head"] == _UP:
                x = {**x, "head": h0 or "", "hw": _name_words(h0 or "")}
            elif x["head"] is None:
                x = {**x, "head": ""}
            out.append(x)
        last_head[p["ref"]] = h0 if p["last"] == _UP else p["last"]
    return out


def _file_sig(p) -> tuple | None:
    try:
        s = p.stat()
    except OSError:
        return None
    return (s.st_ino, s.st_size, s.st_mtime_ns)


_INDEX: dict = {}


def lines_path(slug: str):
    return lib.cache_dir(slug) / "memo" / "lines" / "book-lines.pkl"


def _kept_lines(slug: str) -> list[dict]:
    import os
    import pickle
    from . import items, track
    from .element import Element
    name = lib.source(slug)["slug"]
    fmt = numfmt.of(slug)
    code = (track.code_version(), track.env_version(), repr(fmt))
    root = lib.source_dir(slug) / "pages"
    path = lines_path(slug)
    mem = _INDEX.get(slug)
    if mem is not None and mem[0] == (code, _file_sig(path)):
        kept = mem[1]
    else:
        try:
            index = pickle.loads(path.read_bytes())
            kept = index["parts"] if index.get("code") == code else {}
        except Exception:
            kept = {}
    pages: dict = {}

    def page_sig(n):
        if n not in pages:
            pages[n] = _page_sig(slug, n)
        return pages[n]
    map_sig = _file_sig(lib.source_dir(slug) / "map.jsonl")
    now, fresh, live = {}, 0, []
    for log in sorted(root.glob("*/*/events.jsonl")):
        el = Element(lib.Ref(name, int(log.parent.parent.name), log.parent.name))
        key = str(el.ref)
        own = (_file_sig(log), _file_sig(log.parent / "pin.json"))
        e = kept.get(key)
        if not (e is not None and e["own"] == own and (e.get("pages") is None or (
                e["map"] == map_sig and all(page_sig(n) == v for n, v in e["pages"].items())))):
            st = el.state()
            e = {"own": own, "live": _live(el, st)}
            if e["live"]:
                p0 = el.ref.page
                near = {p0, p0 - 1, p0 - 2}
                try:
                    cf = (items.part_of(el) or {}).get("continues_from")
                    if cf:
                        near.add(int(cf))
                except Exception:
                    pass
                sigs = {n: page_sig(n) for n in sorted(near)}
                e["part"] = _part_lines(el, st, fmt)
                if e["part"]["pred"] is not None or any(x["head"] == _UP for x in e["part"]["lines"]):
                    e.update(pages=sigs, map=map_sig)
            if _file_sig(log) != own[0]:
                e = dict(e, own=None)
            fresh += 1
        now[key] = e
        if e["live"]:
            live.append((el.ref.page, _natural(el.ref.element), e["part"]))
    live.sort(key=lambda x: (x[0], x[1]))
    if fresh or len(now) != len(kept):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_bytes(pickle.dumps({"code": code, "parts": now}, protocol=pickle.HIGHEST_PROTOCOL))
            os.replace(tmp, path)
        except OSError:
            pass
    if len(_INDEX) > 6:
        _INDEX.clear()
    _INDEX[slug] = ((code, _file_sig(path)), now)
    return _stitch([p for _pg, _nat, p in live])


def _name_words(text: str) -> frozenset:
    """The words that name a line or a heading (waits.words: accents folded, a plural's ending dropped, no stop words); a name
    printed as letters set apart ('U. R. S. S.') is its letters."""
    from .waits import STOP, fold, words
    w = set(words(text))
    if not w:
        t = re.sub(r"[^a-z]", "", fold(text))
        if 3 <= len(t) <= 12:
            w = {t}
    else:               # and a name of three words or more is also its initials ('Union des Républiques Socialistes Soviétiques': urss)
        ws = [x for x in re.findall(r"[a-z]{3,}", fold(text)) if x not in STOP]
        if len(ws) >= 3 and len(ws) == len(w):
            w.add("".join(x[0] for x in ws))
    return frozenset(w)


SAME_WORDS = 0.7        # the share of a label's (a heading's) words, weighed by how rare each is in the book, another line must have
_WEIGHTS: dict = {}     # slug -> (how many lines, {word: weight})


def _weights(slug: str, every: list[dict]) -> dict:
    """{word: how much it names a line}: the fewer lines of the book carry it (in their label or their heading), the more."""
    import math
    hit = _WEIGHTS.get(slug)
    if hit and hit[0] == len(every):
        return hit[1]
    df: dict = {}
    for x in every:
        for w in x["lw"] | x["hw"]:
            df[w] = df.get(w, 0) + 1
    n = max(2, len(every))
    wt = {w: math.log(n / k) + 0.1 for w, k in df.items()}
    if len(_WEIGHTS) > 6:
        _WEIGHTS.clear()
    _WEIGHTS[slug] = (len(every), wt)
    return wt


def heading_above(el, st: dict, row: str) -> str:
    """The heading the row stands under in its own table ('NORVÈGE' above 'Peaux de phoque …'), the continuation mark left out; the
    one of the part before where the block began there. '' when none."""
    roles = _roles(st)
    rows = list(st["rows"])
    if row not in rows:
        return ""
    up = reach(st)["under"]
    h = up.get(row)
    while h:
        if (roles.get(h) or {}).get("role") in ("section", "item"):
            t = _heading_text(st, h)
            if t:
                return heading_name(t)
        h = up.get(h)
    if any((roles.get(r) or {}).get("role") in ("section", "item") for r in rows[:rows.index(row)]):
        return ""
    for e, s, _how in before(el, st)[:1]:
        r2, rs = _roles(s), list(s["rows"])
        for k in range(len(rs) - 1, -1, -1):
            if (r2.get(rs[k]) or {}).get("role") in ("section", "item"):
                t = _heading_text(s, rs[k])
                if t:
                    return heading_name(t)
    return ""


_ELSEWHERE_IDX: dict = {}


def _elsewhere_index(slug: str, every: list[dict]):
    key = (slug, id(every))
    hit = _ELSEWHERE_IDX.get(key)
    if hit is not None:
        return hit
    by_lw: dict[str, list[int]] = {}
    by_hw: dict[str, list[int]] = {}
    for idx, x in enumerate(every):
        for w in x["lw"]:
            by_lw.setdefault(w, []).append(idx)
        for w in x["hw"]:
            by_hw.setdefault(w, []).append(idx)
    if len(_ELSEWHERE_IDX) > 6:
        _ELSEWHERE_IDX.clear()
    _ELSEWHERE_IDX[key] = (by_lw, by_hw)
    return by_lw, by_hw


def elsewhere(el, st: dict, row: str, cands: list[str] | None = None, limit: int = 4, fmt=None) -> dict:
    """The lines of other parts of the book that print what this row prints: {label, head, lines: [{ref, row, label, head, figs,
    holds: the candidates it prints, how: 'the same line' | 'label and heading the other way round'}], more: how many are left
    out}. A line that holds a candidate comes first. Evidence only: a line that is one of several items of the row is the agent's to
    add up."""
    from .element import label_of
    from .waits import words
    fmt = fmt if fmt is not None else numfmt.of(el.ref.slug, el.ref)
    if row not in st["rows"]:
        return {"label": "", "head": "", "lines": [], "more": 0}
    label = label_of(st["columns"], st["rows"][row], fmt)
    head = heading_above(el, st, row)
    L, H = _name_words(label), _name_words(head)
    out = {"label": label, "head": head, "lines": [], "more": 0}
    if not L or not H:
        return out                      # a line with no heading over it is named by its label alone: too many lines are called so
    me = _short(el)
    want = {numfmt.value(str(c), fmt) for c in cands or [] if "?" not in str(c)} - {None}
    hits = []
    every = book_lines(el.ref.slug)
    wt = _weights(el.ref.slug, every)
    by_lw, by_hw = _elsewhere_index(el.ref.slug, every)
    cand_ids: set[int] = set()
    l_in_hw = set().union(*(by_hw.get(w, ()) for w in L))
    h_in_lw = set().union(*(by_lw.get(w, ()) for w in H))
    cand_ids.update(l_in_hw & h_in_lw)
    l_in_lw = set().union(*(by_lw.get(w, ()) for w in L))
    h_in_hw = set().union(*(by_hw.get(w, ()) for w in H))
    cand_ids.update(l_in_lw & h_in_hw)

    def share(mine: frozenset, theirs: frozenset) -> float:
        """How much of what names this line the other has: its words weighed by how few lines of the book carry each ('phoque'
        names a line, 'peaux' and 'brutes' a hundred)."""
        tot = sum(wt.get(w, 1.0) for w in mine)
        return sum(wt.get(w, 1.0) for w in mine & theirs) / tot if tot else 0.0
    for idx in cand_ids:
        x = every[idx]
        if x["ref"] == me:
            continue
        if not (L & x["hw"] and H & x["lw"]) and not (L & x["lw"] and H & x["hw"]):
            continue
        # either way round: a line that names two items ('Peaux de phoque et de chien de mer') holds each item's whole name
        # the other way round: one of the two names may hold the other whole (a line that names two items, 'Peaux de phoque et de
        # chien de mer', holds each item's name), the other pair is alike both ways (the country); the same line: both alike both ways
        a1, a2, b1, b2 = share(L, x["hw"]), share(x["hw"], L), share(H, x["lw"]), share(x["lw"], H)
        c, d = min(share(L, x["lw"]), share(x["lw"], L)), min(share(H, x["hw"]), share(x["hw"], H))
        if max(a1, a2) >= SAME_WORDS and max(b1, b2) >= SAME_WORDS and max(min(a1, a2), min(b1, b2)) >= SAME_WORDS:
            how, score = "label and heading the other way round", max(a1, a2) * max(b1, b2)
        elif c >= SAME_WORDS and d >= SAME_WORDS and x["page"] != el.ref.page:
            # (not a part beside it on its page: the imports and the exports of a country stand side by side under the same names)
            how, score = "the same line", c * d
        else:
            continue
        holds = sorted({t for t in x["figs"].values() if numfmt.value(t, fmt) in want}) if want else []
        hits.append((bool(holds), score, x, how, holds))
    hits.sort(key=lambda h: (-h[0], -h[1], h[2]["page"]))
    for _h, _s, x, how, holds in hits[:limit]:
        out["lines"].append({"ref": x["ref"], "row": x["row"], "label": x["label"], "head": x["head"], "figs": x["figs"], "holds": holds,
                             "how": how})
    out["more"] = max(0, len(hits) - limit)
    return out


def say_line(x: dict) -> str:
    """One line found elsewhere, short: where, what it is called, its figures."""
    figs = " · ".join(f"{c} {v}" for c, v in list(x["figs"].items())[:7])
    return (f"{x['ref']}/{x['row']} '{x['label'][:28]}' under '{x['head'][:44]}': {figs}"
            + (f"  [prints {', '.join(x['holds'])}]" if x.get("holds") else ""))


# ---- who rests on a cell of another part -----------------------------------------------------------------------------------------

def resting(slug: str) -> dict[str, list[dict]]:
    """Every record of the book that names cells of another part: {far part 'pN/part': [{ref, issue, row, col, open, kind: claim |
    relation, expr, rows: the far rows it names}]}. A claim is a checked `--settled-by` of an open doubt; a
    relation one a doubt's or a settlement's fact holds."""
    from .element import all_elements
    sig = _sig(slug)
    hit = _RESTING.get(slug)
    if hit and hit[0] == sig:
        return hit[1]
    out: dict = {}
    for el in all_elements(slug):
        try:
            st = el.state()
        except lib.DigaError:
            continue
        me = f"{slug}/{_short(el)}/"
        for i in st["issues"].values():
            recs = []
            for s in i.get("settles") or []:
                if isinstance(s, dict) and s.get("kind") == "sum":
                    cells = [s.get("total")] + list(s.get("parts") or [])
                    far = [c for c in cells if c and not str(c).startswith(me)]
                    if far:
                        recs.append(("claim", "sum:" + str(s.get("total", "")).split("/", 1)[-1] + "=…", [c.split("/", 1)[1] for c in far]))
                elif isinstance(s, dict) and s.get("kind") in ("same", "rate", "ratio"):
                    far = [str(s[k]) for k in ("cell", "base", "a", "b") if s.get(k) and not str(s[k]).startswith(me)]
                    if far:
                        recs.append(("claim", s["kind"], [c.split("/", 1)[1] for c in far]))
            facts_ = [i.get("fact")] + [x.get("fact") for x in i.get("settlements") or []]
            for f in facts_:
                for e in (f or {}).get("evidence") or []:
                    if e.get("kind") != "relation":
                        continue
                    far = [str(t["ref"]).split("/", 1)[1] for t in (e.get("left") or []) + (e.get("right") or [])
                           if t.get("ref") and not str(t["ref"]).startswith(me)]          # every cell it takes, a range's lines each
                    if far:
                        recs.append(("relation", e["expr"], far))
            for kind, expr, far in recs:
                parts = {"/".join(c.split("/")[:2]) for c in far}
                for part in parts:
                    out.setdefault(part, []).append({"ref": str(el.ref), "issue": i["id"], "row": i.get("row"), "col": i.get("col"),
                                                     "open": bool(i.get("open")), "kind": kind, "expr": expr,
                                                     "rows": sorted({c.split("/")[2] for c in far if c.startswith(part + "/") and len(c.split("/")) > 2})})
    if len(_RESTING) > 6:
        _RESTING.clear()
    _RESTING[slug] = (sig, out)
    return out
