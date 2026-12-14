"""R52: explanations connected to the print they rest on; R36: footnote marks linked to their footnotes.

A doubt's settlement, a decision, a reason recode, a note (and a flag or hold) can cite what it relies on:

  fn:MARK[@pN]          the footnote with that mark, on the page of the citing element, else the next, else the one before
                        (or on page N); e.g. fn:1
  fn:REF                a footnote line by its element row, e.g. p47/footnotes/r006
  head:TEXT[@REF]       a header cell of this table (or of the table REF): by its printed text ('Tot. (1)'), or by a column id
                        (the cell over that column at the lowest header line; with no header recorded, the column itself)
  REF                   another cell, row or table: r019/col (this table), t8b (this page), p49/t8b/r020/col, slug/p49/t8b

A target is checked when cited (it must exist) and stored structured on the event:
  {kind: footnote|header|cell|row|table, ref: slug/pN/element, row?, col?, mark?, cols?, levels?, text: short snapshot}.
The viewer gets each citation resolved server-side (`resolve`): the target's current text, a label and its box on the scan (in the
same page coordinates as the pinned cells of /api/cells).
"""
from __future__ import annotations

import re

from . import lib, numfmt
from .element import Element, label_of

KINDS = ("footnote", "header", "cell", "row", "table", "page")
FN_EL = re.compile(r"^(foot|fn|notes?\b)", re.I)
# a header text's footnote marks: 'Tot. (1)', 'Total 1)', 'Tot.¹', '(a)'
_SUP = {"¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁰": "0"}
# a superscript right after a letter is an abbreviation or a unit ('Quint¹ métr.', 'm²'), not a mark; a bracketed letter only at the end
# ('Savings (s) / Deposits (d)' names abbreviations)
HEAD_MARK = re.compile(r"\(\s*(\d{1,2}|[*†‡§])\s*\)|\(([a-z])\)\s*$|(?<![\w(\-–—/.,])(\d{1,2})\)(?=\s|$)|(?<![A-Za-zÀ-ɏ])([¹²³⁴⁵⁶⁷⁸⁹⁰]+)|([*†‡§])\s*$")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\s*/\s*", " ", str(s or ""))).strip().lower()


def head_marks(text: str) -> list[str]:
    """Footnote marks printed in a header cell's text."""
    out = []
    for m in HEAD_MARK.finditer(text or ""):
        g = next(i for i in range(1, 6) if m.group(i))
        if g == 2 and len(re.findall(r"\([a-z]\)", text)) > 1:
            continue           # several bracketed letters: abbreviations defined in the head, not a mark
        out.append("".join(_SUP[c] for c in m.group(g)) if g == 4 else m.group(g))
    return list(dict.fromkeys(out))


# ---- the footnotes of a page ----------------------------------------------------------------------------------------------------

# the table and the mark set apart by a space or a bracket ('12C (1)', '12C 1)'): '10)' is the mark 10, not table 1's mark 0
_KEY_SCOPED = re.compile(r"^\s*(?P<tab>[0-9]{1,3}[A-Za-z]?)(?:\s+\(?|\s*\()\s*(?P<m>\d{1,2}|[a-z*†‡§])\s*\)\s*$")


def key_marks(key: str) -> tuple[list[str], str | None]:
    """The marks of a footnote element's key cell, and the table it is scoped to: '(1)' -> (['1'], None); '12C (1)' -> (['1'], '12C')."""
    from .marks import tokens
    m = _KEY_SCOPED.match(key or "")
    if m:
        return [m.group("m")], m.group("tab").upper()
    return tokens(key), None


def _row_box(side: dict | None, row: str, col: str | None = None) -> list | None:
    if not side:
        return None
    bs = [c["box"] for c in side.get("cells") or [] if c["row"] == row and c.get("box") and (col is None or c["col"] == col)
          and (col is not None or c.get("how") in ("token", "crop", "agent") or side.get("kind") == "text")]
    if not bs:
        return None
    return [round(min(b[0] for b in bs), 1), round(min(b[1] for b in bs), 1), round(max(b[2] for b in bs), 1), round(max(b[3] for b in bs), 1)]


def _row_places(side: dict | None, row: str) -> list:
    if not side:
        return []
    bs = sorted(c["box"] for c in side.get("cells") or [] if c["row"] == row and c.get("box")
                and (c.get("how") in ("token", "crop", "agent") or side.get("kind") == "text"))
    out: list = []
    for b in bs:
        last = out[-1] if out else None
        if last and b[0] - last[2] <= max(15.0, 2 * (last[3] - last[1])):
            out[-1] = [min(last[0], b[0]), min(last[1], b[1]), max(last[2], b[2]), max(last[3], b[3])]
        else:
            out.append(list(b))
    return [[round(v, 1) for v in b] for b in out]


_FN_CACHE: dict = {}
_NOTE_LINE = re.compile(r"\n(?=[ \t]*\(\s*(?:\d{1,2}|[*†‡§]|[a-z])\s*\))")


def split_notes(text: str) -> list[str]:
    """The footnotes one block of text holds, each from its mark to the next: '(1) … (2) …' run on in a line, and notes set one
    under another, each line opening with its bracketed mark whatever follows it ('(2).—No se incluye…', Censo ejidal pdf 27: three
    notes read as one block, so every mark led to the whole block and (2), (3) to nothing of their own). Lines are split only when
    the marks they open with are all different (a wrapped line that happens to open with '(2)' of a sentence is not a note)."""
    from .viewer import _FN_LEAD, _FN_SPLIT
    by_line = [p for p in _NOTE_LINE.split(text) if p.strip()]
    marks = [(_FN_LEAD.match(p).group(1) or _FN_LEAD.match(p).group(2)) if _FN_LEAD.match(p) else None for p in by_line]
    if len(by_line) < 2 or None in marks[1:] or len({m for m in marks if m}) != len([m for m in marks if m]):
        by_line = [text]
    return [q for p in by_line for q in _FN_SPLIT.split(p) if q.strip()]


def block_notes(el: Element, b: dict, toks=None) -> list[dict]:
    """[{mark, text, box}] of a footnote block of a page's text: its notes (split_notes), each with its own place on the scan: where
    its words are among the page's words inside the block (lines.locate), the block's box where they cannot be told apart."""
    from .viewer import _FN_LEAD
    parts = []
    for p in split_notes(b.get("text") or ""):
        mm = _FN_LEAD.match(p)
        if mm:
            parts.append({"mark": mm.group(1) or mm.group(2), "text": p.strip(), "box": b.get("box")})
    if len(parts) < 2 or not b.get("box"):
        return parts
    try:
        import statistics
        from . import lines as _L
        toks = _L.page_tokens(el.ref.slug, el.ref.page) if toks is None else toks
        x0, y0, x1, y1 = b["box"]
        inside = [t for t in toks or [] if x0 - 3 <= (t["box"][0] + t["box"][2]) / 2 <= x1 + 3 and y0 - 3 <= (t["box"][1] + t["box"][3]) / 2 <= y1 + 3]
        if inside:
            H = statistics.median([t["box"][3] - t["box"][1] for t in inside]) or 4
            got = _L.locate([(str(k), p["text"]) for k, p in enumerate(parts)], inside, H)
            boxes = {}
            for k, p in enumerate(parts):
                ws = [w for w, _, _ in got.get(str(k)) or []]
                if ws:
                    boxes[k] = [round(min(w["box"][0] for w in ws), 1), round(min(w["box"][1] for w in ws), 1),
                                round(max(w["box"][2] for w in ws), 1), round(max(w["box"][3] for w in ws), 1)]
            if len(boxes) == len(parts):          # every note found: else the block's box for all (half-placed notes would mislead)
                for k, p in enumerate(parts):
                    p["box"] = boxes[k]
    except Exception:          # noqa: BLE001  (no words for the page: the block's box)
        pass
    return parts


def _table_blocks(el: Element, st: dict) -> set:
    """The rows of a notes text read as blocks that are a table printed among the notes (the block's role: table), whose lines
    are cells (' | '), not notes. A note typed with its key in a cell of its own ('(1) | Incl. …', Indisch) is a note: what is
    tested is the block's role, not a ' | ' in the line."""
    if st.get("kind") != "text":
        return set()
    try:
        from .blocks import build_said, is_blocks_reading
        base = el.reading(st["base"])
        if not is_blocks_reading(base):
            return set()
        return {r for r, x in build_said(st, base).items() if x["role"] == "table"}
    except Exception:          # noqa: BLE001  (no reading to say it: every line as before)
        return set()


def page_footnotes(slug: str, page: int) -> list[dict]:
    """Every footnote line printed on one page: [{mark, text, ref, row, page, scope, box}] (box from the footnote element's pin)."""
    from . import pin
    from .viewer import _FN_LEAD, _FN_SPLIT, _element
    d = lib.source_dir(slug) / "pages" / f"{page:04d}"
    if not d.is_dir():
        return []
    sig = tuple((str(l), l.stat().st_mtime) for l in sorted(d.glob("*/events.jsonl")))
    ck = (slug, page)
    if ck in _FN_CACHE and _FN_CACHE[ck][0] == sig:
        return _FN_CACHE[ck][1]
    out = []
    for log in sorted(d.glob("*/events.jsonl")):
        try:
            el = _element(slug, log)
            st = el.state()
        except Exception:          # noqa: BLE001  (an unreadable element holds no footnote)
            continue
        if st.get("retired") or not st.get("base"):
            continue
        if not FN_EL.match(log.parent.name):
            # A footnote is a line that is a footnote, wherever it is held: an element of notes (above), or a block of the page's
            # text that the reading, or an agent, says is a footnote. Its place is where the text's lines were found on the scan.
            if st.get("kind") != "text":
                continue
            try:
                from . import lines as _L, paras as _P
                bl = [b for b in _P.blocks(el, st, _L.view(el, st)) if b["role"] == "footnote"]
            except Exception:          # noqa: BLE001
                bl = []
            for b in bl:
                # 'held_by': the block is a part held by an element of its own (→ footnote: part footnotes), the same notes again
                held = b.get("part") if isinstance(b.get("part"), str) and FN_EL.match(lib.Ref.parse(b["part"]).element or "") else None
                for n in block_notes(el, b):
                    out.append({"mark": n["mark"], "text": n["text"], "ref": str(el.ref), "row": b["rows"][0],
                                "page": page, "scope": None, "box": n["box"], "path": [g.get("label") for g in b.get("path") or []],
                                **({"held_by": held} if held else {})})
            continue
        try:
            side = pin.load(el, st)
        except Exception:          # noqa: BLE001
            side = None
        cols = [c["id"] for c in st["columns"]]
        tables = _table_blocks(el, st)
        for rid, cells in st["rows"].items():
            if rid in tables:
                continue                # a table printed among the notes (FAO 1952 pdf 186: '(1) Vetch | …' is a row of it, no note)
            box = _row_box(side, rid)
            places = _row_places(side, rid)
            if "key" in cols and (cells.get("key") or "").strip():
                text = " / ".join(v.strip() for c, v in cells.items() if c != "key" and (v or "").strip())
                ms, scope = key_marks(cells["key"])
                for m in dict.fromkeys(ms):          # '† †': the note once
                    out.append({"mark": m, "text": text, "ref": str(el.ref), "row": rid, "page": page, "scope": scope, "box": box,
                                **({"places": places} if len(places) > 1 else {})})
                continue
            line = " ".join(v.strip() for v in cells.values() if (v or "").strip())
            for part in _FN_SPLIT.split(line):
                mm = _FN_LEAD.match(part)
                if mm:
                    out.append({"mark": mm.group(1) or mm.group(2), "text": part.strip(), "ref": str(el.ref), "row": rid, "page": page,
                                "scope": None, "box": box})
    _FN_CACHE[ck] = (sig, out)
    return out


def _scope_ok(n: dict, el_ref: lib.Ref | None, name: str | None) -> bool:
    """A footnote keyed to a table ('12C (1)') belongs to that table only: its number in the element's id (t12c) or name (Table 12C)."""
    if not n.get("scope") or el_ref is None:
        return True
    want = re.escape(n["scope"].lower())
    hay = f"{el_ref.element} {name or ''}".lower()
    return bool(re.search(rf"(?<![0-9a-z])t?{want}(?![0-9a-z])", hay))


def find_footnote(slug: str, page: int, mark: str, el_ref: lib.Ref | None = None, name: str | None = None,
                  pages: tuple | None = None) -> dict | None:
    """The footnote a mark points to. With the citing element known and no page asked: where its notes are recorded to be (R69:
    `dig-a refs REF --add --kind note --to pN/footnotes`), then the notes of its item (the footnotes that are part of the same table),
    then this page, the next, the one before (FAO notes face the table, Indisch notes close it on its last page). A footnote scoped to
    another table is skipped when one for this table (or unscoped) is there."""
    if pages is None and el_ref is not None and el_ref.element:
        el = Element(lib.Ref(el_ref.slug, el_ref.page, el_ref.element))
        if el.exists():
            got = resolve_mark(el, mark)
            return None if got.get("missing") else got
    return _near(slug, page, mark, el_ref, name, pages)


def _near(slug: str, page: int, mark: str, el_ref: lib.Ref | None = None, name: str | None = None, pages: tuple | None = None) -> dict | None:
    for p in pages or (page, page + 1, page - 1):
        hits = [n for n in page_footnotes(slug, p) if n["mark"] == mark]
        good = [n for n in hits if _scope_ok(n, el_ref, name)]
        scoped = [n for n in good if n.get("scope")]
        if scoped or good:
            return dict((scoped or good)[0])
    return None


def lines_for(el: Element | None, notes_ref: str) -> set | None:
    """Which lines of a notes part are this table's, by the build of the page the notes are on: the lines placed in the same group
    as a part of the table (the table itself, or the same table going on there: a part of the same item). None when the build does
    not say (no build read; the notes placed whole; the table not in a group there)."""
    if el is None:
        return None
    try:
        from . import items as _I, lines as _L, paras as _P
        from .element import all_elements
        r = lib.Ref.parse(notes_ref)
        mine = (_I.part_of(el) or {}).get("item")
        out, said = set(), False
        for t in all_elements(r.slug, pages={r.page}):
            tst = t.state()
            if tst.get("kind") != "text" or tst.get("retired") or not tst.get("base"):
                continue
            bl = _P.blocks(t, tst, _L.view(t, tst))
            groups = set()
            for b in bl:
                if not b.get("part") or not b.get("path") or b["part"] == notes_ref:
                    continue
                if b["part"] == str(el.ref):
                    groups.add(tuple(g.get("label") for g in b["path"]))
                elif mine:
                    try:
                        if (_I.part_of(Element(lib.Ref.parse(b["part"]))) or {}).get("item") == mine and not FN_EL.match(lib.Ref.parse(b["part"]).element or ""):
                            groups.add(tuple(g.get("label") for g in b["path"]))
                    except Exception:          # noqa: BLE001
                        pass
            for b in bl:
                if b.get("part") == notes_ref and b.get("part_rows"):
                    said = True
                    if tuple(g.get("label") for g in b.get("path") or []) in groups:
                        out.update(b["part_rows"])
        return out if said and out else None
    except Exception:          # noqa: BLE001
        return None


def _line_in(ref: str, mark: str, row: str | None = None, el: Element | None = None) -> dict | None:
    """The footnote line with this mark in one element (or its line `row`, whatever its mark). A notes part can hold the notes of
    several tables, each with a '*' and a '1)': `el` (the table the mark is in) picks its own lines where the page's build says which
    they are (lines_for); where it does not and the mark is there more than once, the first is given with `among`: how many there are."""
    r = lib.Ref.parse(ref)
    notes = [n for n in page_footnotes(r.slug, r.page) if n["ref"] == ref]
    if row:          # a line that holds several notes: the one with this mark; a line with one note, whatever its mark
        hit = next((n for n in notes if n["row"] == row and n["mark"] == mark), None) or next((n for n in notes if n["row"] == row), None)
        if hit:
            return dict(hit, mark=mark)
    else:
        same = [n for n in notes if n["mark"] == mark]
        own = lines_for(el, ref) if len(same) > 1 else None
        if own is not None:
            same = [n for n in same if n["row"] in own] or same
        if same:
            # several lines with the mark, all of them this table's (the build says so): the note printed more than once (in two
            # languages): the mark leads to all of them. Where the build does not say whose they are, the first, and it is said.
            if len(same) > 1 and own is not None and all(n["row"] in own for n in same):
                return dict(same[0], mark=mark, also=[{k: n.get(k) for k in ("ref", "row", "page", "text", "box")} for n in same[1:]])
            return dict(same[0], mark=mark, **({"among": len(same)} if len(same) > 1 else {}))
    if row:            # a line of an element not named like footnotes: its text
        el = Element(r)
        if el.exists():
            cells = el.state()["rows"].get(row)
            if cells:
                return {"mark": mark, "text": " ".join((v or "").strip() for v in cells.values() if (v or "").strip()), "ref": ref,
                        "row": row, "page": r.page, "scope": None, "box": None}
    return None


def resolve_mark(el: Element, mark: str, row: str | None = None, col: str | None = None, st: dict | None = None,
                 recs: list | None = None) -> dict:
    """Where one footnote mark of a table leads (R36, R69): {mark, ref, row, page, text, box, via: recorded|item|near[, n]}; or
    {mark, missing: True, why?} when it leads nowhere yet; or {mark, missing: True, none: True, because, looked, why, n} when it is
    recorded to have no note (the book prints none; not a mark); or {mark, missing: True, external, why, n}."""
    from . import printrefs
    recs = printrefs.recorded(el) if recs is None else recs
    rec = printrefs.note_record(recs, mark, row, col)
    fall = None
    if rec:
        t = rec.get("target") or {}
        if t.get("type") == "none" and printrefs.status_of(t, el.ref.slug) == "unresolved":
            return {"mark": mark, "missing": True, "why": printrefs.NOT_WHOLE, "n": rec["n"]}      # said of a book only partly searched
        if t.get("type") == "none":
            return {"mark": mark, "missing": True, "none": True, "because": t.get("because"), "looked": t.get("looked"),
                    "why": rec.get("why"), "n": rec["n"]}
        if t.get("type") == "external":
            return {"mark": mark, "missing": True, "external": t.get("text"), "why": rec.get("why"), "n": rec["n"]}
        if t.get("type") == "element":
            hit = _line_in(t["ref"], mark, t.get("row"), el)
            if hit:
                # the same printed line, as the page's reading holds it now (the note was recorded on a text typed line by line
                # that the page's reading has since taken in): the link leads to the line that is shown
                live = _as_read(el, mark, row)
                fold = lambda x: re.sub(r"[^0-9a-z]+", "", str(x or "").lower())
                a_, b_ = fold(live["text"]) if live else "", fold(hit.get("text"))
                n_ = min(len(a_), len(b_), 60)
                if live and live["ref"] != hit.get("ref") and n_ >= 12 and a_[:n_] == b_[:n_]:
                    return {**live, "via": "recorded", "n": rec["n"]}
                return {**hit, "via": "recorded", "n": rec["n"]}
            tr = lib.Ref.parse(t["ref"])
            if not Element(tr).exists():
                fall = f"its notes are recorded to be {tr.element} on pdf {tr.page}, not extracted yet: extract it there"
            else:
                fall = f"{tr.element} on pdf {tr.page} has no line ({mark})"
            if rec.get("mark") or rec.get("row"):
                return {"mark": mark, "missing": True, "why": fall, "n": rec["n"]}
            # a link for all the table's marks: a mark it does not hold may still be printed where marks usually are
    st = el.state() if st is None else st
    hit = _as_read(el, mark, row)              # where the page's build puts the note for this place: more exact than "the item's notes"
    if hit:
        return {**hit, "via": "read"}
    # the item's notes, the citing page's first, then the nearest (the facing page before the one behind): where each page of a table
    # numbers its own notes from 1, another page's note (1) is another note; where they run through the table the number is printed
    # once and the order does not matter
    item = sorted((r for r in printrefs.item_notes(el) if r != str(el.ref)), key=lambda r: _from_page(r, el.ref.page))
    own = [r for r in item if lib.Ref.parse(r).page == el.ref.page]
    for ref in item:
        hit = _line_in(ref, mark, None, el)
        if hit:
            return {**hit, "via": "item", **_lacks(own, hit)}
    hit = _near(el.ref.slug, el.ref.page, mark, el.ref, st.get("name"))
    if hit:
        return {**hit, "via": "near", **_lacks(own, hit)}
    return {"mark": mark, "missing": True, **({"why": fall} if fall else {})}


def _from_page(ref: str, page: int) -> tuple:
    """How near a notes part is printed to the page a mark is on: the page, the next, the one before, then farther (as _near looks)."""
    p = lib.Ref.parse(ref).page
    return (abs(p - page), p < page, p)


def _lacks(own: list[str], hit: dict) -> dict:
    """{lacks: [refs]}: the notes of the item printed on the mark's own page, when the mark was led to another page's note: that page
    prints no note with the mark (a misread key or note number, or notes numbered through the table). {} otherwise."""
    return {"lacks": own} if own and hit.get("ref") not in own else {}


_TEXT_BLOCKS: dict = {}          # (slug, page) -> (signature of the page's files, [(text element, its blocks)])


def _page_text_blocks(slug: str, page: int) -> list:
    """The page's text elements with their blocks in reading order (lines.view, paras.blocks), kept while no file of the page's
    elements and no word of the page changes. Every mark of a page asks for them: a table of forty marked cells placed the page's
    text forty times (`harness status` on a book of 46 units: four minutes, most of it here)."""
    from . import lines as _L, paras as _P, words as _W
    from .element import all_elements
    d = lib.source_dir(slug) / "pages" / f"{page:04d}"
    try:
        files = sorted(d.glob("*/*.json*")) + [_W.words_path(slug, page)]
        sig = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files if p.exists())
    except OSError:
        sig = None
    hit = _TEXT_BLOCKS.get((slug, page))
    if hit and sig is not None and hit[0] == sig:
        return hit[1]
    out = []
    for t in all_elements(slug, pages={page}):
        try:
            tst = t.state()
            if tst.get("kind") != "text" or tst.get("retired") or not tst.get("base"):
                continue
            out.append((t, _P.blocks(t, tst, _L.view(t, tst))))
        except Exception:          # noqa: BLE001
            continue
    if len(_TEXT_BLOCKS) > 256:
        _TEXT_BLOCKS.clear()
    _TEXT_BLOCKS[(slug, page)] = (sig, out)
    return out


def _as_read(el: Element, mark: str, row: str | None = None) -> dict | None:
    """The footnote a mark leads to, by how the page was read: the first footnote with that mark that follows, in the page's reading
    order, the place where the mark is printed (a table, some lines of a heading, a paragraph), in the same group first (a page of two
    columns prints a '*' note under each column; a page of two tables a '(1)' under each). A footnote is a footnote block of the
    page's text, or a line of a notes part placed in the build. None when no reading of the page places where the mark stands."""
    from . import lines as _L, paras as _P
    from .element import all_elements
    from .viewer import _FN_LEAD, _FN_SPLIT
    me = str(el.ref)
    notes = [n for n in page_footnotes(el.ref.slug, el.ref.page) if n["mark"] == mark]
    for t, bl in _page_text_blocks(el.ref.slug, el.ref.page):
        if str(t.ref) == me:
            at = next((i for i, b in enumerate(bl) if row in b["rows"]), None) if row else None
        else:
            at = next((i for i, b in enumerate(bl) if b.get("part") == me and (not row or not b.get("part_rows") or row in b["part_rows"])), None)
        if at is None:
            continue
        mine = [g.get("label") for g in bl[at].get("path") or []]
        after = []
        for b in bl[at + 1:]:
            same = [g.get("label") for g in b.get("path") or []] == mine
            if b.get("part"):                   # some lines (or all) of a notes part, placed here
                for n in notes:
                    if n["ref"] == b["part"] and (not b.get("part_rows") or n["row"] in b["part_rows"]):
                        after.append({**{k: n[k] for k in ("mark", "text", "ref", "row", "page", "box", "places") if k in n}, "same": same})
                continue
            if b["role"] != "footnote":
                continue
            for n in block_notes(t, b):
                if n["mark"] == mark:
                    after.append({"mark": mark, "text": n["text"], "ref": str(t.ref), "row": b["rows"][0], "page": el.ref.page,
                                  "box": n["box"], "same": same})
        # inside a group (a column, a table with its notes) the note of that group; standing in no group, the first that follows
        hit = (next((h for h in after if h["same"]), None) if mine else None) or (after[0] if after else None)
        if hit:
            hit = dict(hit)
            hit.pop("same", None)
            return hit
    return None


_MARK_IN_TEXT = re.compile(r"(?<=\S)\s?\((\d{1,2}|[a-z]|[*†‡§])\)|(?<=[^\s*†‡§])([*†‡§]|[¹²³⁴⁵⁶⁷⁸⁹]+)(?=[\s.,;:)]|$)")
# A key closed by a bracket after a word ('FIGS 1)', 'VIGNOBLE) 1).'), at the end of a line or before punctuation or a dash
_KEY_IN_TEXT = re.compile(r"(?:(?<=[^\W\d_])|(?<=[^\W\d_]\)))[ \t]+(\d{1,2})\)(?=[ \t]*(?:[.,;:—–-]|$))", re.M)


def _keys_in_text(v: str) -> list[str]:
    """The '1)' keys of a line of text after a word (_KEY_IN_TEXT), not a bracket that closes one opened before it ('(see Table
    2).', '(1950 2)'): a figure in brackets, not a key."""
    out = []
    for m in _KEY_IN_TEXT.finditer(v):
        line = v[v.rfind("\n", 0, m.start()) + 1:m.start()]
        if line.count("(") <= line.count(")"):
            out.append(m.group(1))
    return out


def marks_in_text(el: Element, st: dict) -> dict:
    """Footnote marks printed in running text (a title, a heading, a paragraph, a note that points on), wherever the text is held:
    {"row|col": [link]}. A '(1)' or '*' in a line is a mark when the page it is on, or the place its notes are recorded to be, has a
    note with that mark (so a figure in brackets, or '(a)' in a list, is not taken for one). Where it leads is where a table's mark
    would lead (resolve_mark): as recorded, as the page was read, then near."""
    if st.get("kind") not in ("text", "table"):
        return {}
    from . import printrefs
    from .marks import printed
    sup = str.maketrans("¹²³⁴⁵⁶⁷⁸⁹", "123456789")
    have = {n["mark"] for p in (el.ref.page, el.ref.page + 1, el.ref.page - 1) for n in page_footnotes(el.ref.slug, p)} if el.ref.page else set()
    if not have:
        return {}
    roles = {r: (v or {}).get("role") for r, v in (st.get("roles") or {}).items()}
    try:
        base = el.reading(st["base"])
        for r in base.get("rows") or []:
            roles.setdefault(r["id"], r.get("role"))
    except Exception:          # noqa: BLE001
        pass
    recs = printrefs.recorded(el)
    out: dict = {}
    for rid, cells in st["rows"].items():
        if roles.get(rid) == "footnote" or FN_EL.match(el.ref.element or ""):
            continue                            # the notes themselves: their leading mark is their own
        for cid, v in cells.items():
            marks = []
            for k in [(m.group(1) or m.group(2)).translate(sup) for m in _MARK_IN_TEXT.finditer(str(v or ""))] + (
                    _keys_in_text(str(v or "")) if st["kind"] == "text" else []) + printed(str(v or ""), have, "text"):
                # a table's 'Kenya 13)': its label key; R103: any key the notes print, in its printed form ('SUPERFICIE *), …')
                if k in have and k not in marks:
                    marks.append(k)
            if marks:
                out[f"{rid}|{cid or ''}"] = [_link(resolve_mark(el, k, rid, cid, st=st, recs=recs)) for k in marks]
    return out


# ---- printed notes no mark reaches ----------------------------------------------------------------------------------------------

# a note keyed by a number, a symbol or a letter (R103: 'a)', 'b)' are keys like '1)'); one keyed by a word ('NOTE') is a general note
NOTE_MARK = re.compile(r"\d{1,2}|[*†‡§]+|[a-z]")


def _recorded_reach(el: Element, st: dict | None = None) -> set:
    """{(notes ref, row, mark)}: the printed notes the element's recorded note links lead to (`refs … --add --kind note --to …`):
    an agent who linked a mark by hand has said where it leads, whether or not the mark is read as one. A link to a line reaches
    that line (its note with the recorded mark where the line holds several); a link to an element with a mark reaches the note
    with that mark there, as resolve_mark takes it (_line_in). A link with neither a line nor a mark says where the marks are,
    not which note they reach."""
    from . import printrefs
    out: set = set()
    for rec in printrefs.recorded(el):
        t = rec.get("target") or {}
        if rec.get("kind") != "note" or t.get("type") != "element" or not t.get("ref"):
            continue
        try:
            r = lib.Ref.parse(t["ref"])
            notes = [n for n in page_footnotes(r.slug, r.page) if n["ref"] == t["ref"]]
        except Exception:          # noqa: BLE001  (a target not extracted: no note there yet)
            continue
        mark = printrefs.mark_key(rec.get("mark")) if rec.get("mark") else None
        if t.get("row"):
            line = [n for n in notes if n["row"] == t["row"]]
            hit = [n for n in line if mark and n["mark"] == mark] or line
        elif mark:
            got = _line_in(t["ref"], mark, None, el)
            hit = [got] + list(got.get("also") or []) if got else []
            hit = [n for h in hit for n in notes if n["row"] == h.get("row") and n["mark"] == mark]
        else:
            hit = []
        out |= {(n["ref"], n["row"], n["mark"]) for n in hit}
    return out


def reached_by(el: Element, st: dict | None = None) -> set:
    """{(notes ref, row, mark)}: the printed notes the element's marks lead to (a table's cells and header cells, marks in its text),
    as resolve_mark finds them, and the notes its recorded note links lead to (_recorded_reach)."""
    st = el.state() if st is None else st
    if st.get("retired") or not st.get("base"):
        return set()
    links: list = []
    if st.get("kind") == "table" and not FN_EL.match(el.ref.element or ""):
        tm = table_marks(el, st)
        links += [L for ls in tm["cells"].values() for L in ls] + [L for h in tm["header"] for L in h["marks"]]
    links += [L for ls in marks_in_text(el, st).values() for L in ls]
    out = _recorded_reach(el, st)
    item = None
    for L in links:
        if L.get("missing"):
            continue
        for x in [L] + list(L.get("also") or []):
            if x.get("ref") and x.get("row"):
                out.add((x["ref"], x["row"], L["mark"]))
        if L.get("via") == "item":
            # led to the first of the item's notes with that mark: the item's other notes with it are the same note printed again
            # (IIA prints a table's notes on each of its pages, in French and in English)
            from . import printrefs
            item = printrefs.item_notes(el) if item is None else item
            for ref in item:
                r = lib.Ref.parse(ref)
                out |= {(n["ref"], n["row"], n["mark"]) for n in page_footnotes(r.slug, r.page) if n["ref"] == ref and n["mark"] == L["mark"]}
    return out


def _citing_pages(slug: str, pages: set, notes_refs: set) -> set:
    """The pages whose marks can lead to a note printed on `pages`, as resolve_mark looks: the page, the one before and the next; the
    pages of the item the notes are part of (a table over pages shares its notes: printrefs.item_notes); a page whose element records
    its notes there. Not the pages of a container the item sits in (FAO 1952: the part CROPS spans pdf 23-104)."""
    from . import items as _I
    out = {q for p in pages for q in (p - 1, p, p + 1) if q > 0}
    try:
        live = _I.items(slug)
        for ref in notes_refs:
            p = _I.part_of(Element(lib.Ref.parse(ref)))
            m = live.get(p["item"]) if p else None
            if m:
                out |= {int(x) for x in m.get("pdf_pages") or []}
    except Exception:          # noqa: BLE001  (a book with no map: its pages and the ones around them)
        pass
    from .element import all_elements
    from . import printrefs
    for e in all_elements(slug):
        if e.ref.page in out:
            continue
        try:
            recs = printrefs.recorded(e)
        except Exception:          # noqa: BLE001
            continue
        for r in recs:
            t = r.get("target") or {}
            if t.get("type") == "element" and t.get("ref"):
                try:
                    if lib.Ref.parse(t["ref"]).page in pages:
                        out.add(e.ref.page)
                except Exception:          # noqa: BLE001
                    pass
    return out


def unreached_notes(slug: str, pages=None) -> list[dict]:
    """The printed notes no mark leads to: [{ref, row, mark, page, text}], a line of a notes element (footnotes, notes…) keyed by a
    number or a symbol that no mark of a table, a header or a text reaches (resolve_mark: as recorded, as the page was read, the
    item's notes, this page, the next, the one before). A note keyed by a word ('NOTE') is general and not listed. Such a note is a
    question, not a fault: a mark not read as one (a key '4) *' read as no mark, a label typed 'France 2' with its mark run in), or
    a note the book prints for a table on another page. `pages`: only the notes printed there (the whole book: None)."""
    from .element import all_elements
    want = None if pages is None else {int(p) for p in pages}
    allp = sorted({int(p.name) for p in (lib.source_dir(slug) / "pages").glob("[0-9]*") if p.is_dir()}) if want is None else None
    note_pages = set(allp) if want is None else want
    notes = [n for p in sorted(note_pages) for n in page_footnotes(slug, p)
             if FN_EL.match(lib.Ref.parse(n["ref"]).element or "") and NOTE_MARK.fullmatch(n["mark"] or "")]
    if not notes:
        return []
    cite_pages = None if want is None else _citing_pages(slug, {n["page"] for n in notes}, {n["ref"] for n in notes})
    reached: set = set()
    for e in all_elements(slug, pages=cite_pages):
        try:
            reached |= reached_by(e)
        except Exception:          # noqa: BLE001  (an element that cannot be read leads nowhere)
            continue
    out, seen = [], set()
    for n in notes:
        k = (n["ref"], n["row"], n["mark"])
        if k in reached or k in seen:
            continue
        seen.add(k)
        out.append({"ref": n["ref"], "row": n["row"], "mark": n["mark"], "page": n["page"], "text": n["text"]})
    return out


def _link(hit: dict) -> dict:
    keep = (("mark", "missing", "why", "none", "because", "looked", "external", "n") if hit.get("missing")
            else ("mark", "ref", "row", "page", "text", "box", "places", "via", "n", "among", "also", "lacks"))
    return {k: hit[k] for k in keep if hit.get(k) is not None}


# ---- parsing a target ------------------------------------------------------------------------------------------------------------

def _ref_of(base: lib.Ref, st: dict, text: str) -> lib.Ref:
    """A target reference, absolute or relative to the citing element: slug/pN/…, pN/…, an element of this page, a row of this table."""
    t = text.strip().strip("/")
    parts = t.split("/")
    if re.fullmatch(r"p0*\d+", parts[0]):
        return lib.Ref.parse(f"{base.slug}/{t}")
    if len(parts) >= 2 and re.fullmatch(r"p0*\d+", parts[1]):
        return lib.Ref.parse(t)
    if parts[0] in st["rows"]:
        if len(parts) > 2:
            raise lib.DigaError(f"'{text}': a row of this table is ROW or ROW/COL")
        return lib.Ref(base.slug, base.page, base.element, None, parts[0], parts[1] if len(parts) > 1 else None)
    page_dir = lib.source_dir(base.slug) / "pages" / f"{base.page:04d}" / parts[0]
    if (page_dir / "events.jsonl").exists():
        return lib.Ref.parse(f"{base.slug}/p{base.page}/{t}")
    raise lib.DigaError(f"cannot cite '{text}': not a row of {base}, an element of p{base.page}, nor a reference (pN/element[/row[/col]])")


def _target_el(ref: lib.Ref) -> tuple[Element, dict]:
    el = Element(lib.Ref(ref.slug, ref.page, ref.element))
    if not el.exists():
        raise lib.DigaError(f"cannot cite {ref}: no element {ref.element} on p{ref.page}")
    st = el.state()
    if st.get("retired"):
        raise lib.DigaError(f"cannot cite {ref}: that element is retired")
    return el, st


def _short(s, n=200) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _header_cell(el: Element, st: dict, want: str) -> dict:
    """A header cell of a table by its printed text (exact, else contained, else the same words without marks) or by a column id."""
    hs = st.get("header") or []
    w = _norm(want)
    cols = {c["id"]: c for c in st["columns"]}
    for test in (lambda h: _norm(h["text"]) == w, lambda h: w and w in _norm(h["text"]),
                 lambda h: w and re.sub(r"[^\w]", "", w) == re.sub(r"[^\w]", "", _norm(h["text"]))):
        got = [h for h in hs if test(h)]
        if len(got) == 1:
            h = got[0]
            return {"kind": "header", "ref": str(el.ref), "cols": list(h["cols"]), "levels": list(h["levels"]), "text": _short(h["text"])}
        if len(got) > 1:
            raise lib.DigaError(f"head:{want} matches {len(got)} header cells of {el.ref} ("
                                 + "; ".join(f"'{h['text']}' over {h['cols'][0]}..{h['cols'][-1]}" for h in got[:5])
                                 + "): give a column id instead, head:COLUMN")
    if want in cols:
        over = sorted((h for h in hs if want in h["cols"]), key=lambda h: -max(h["levels"]))
        if over:
            h = over[0]
            return {"kind": "header", "ref": str(el.ref), "col": want, "cols": list(h["cols"]), "levels": list(h["levels"]), "text": _short(h["text"])}
        return {"kind": "header", "ref": str(el.ref), "col": want, "cols": [want], "text": _short(cols[want].get("name") or want),
                "unrecorded": True}
    raise lib.DigaError(f"head:{want}: no header cell of {el.ref} reads so" + (
        f" (header cells: {'; '.join(repr(h['text']) for h in hs[:12])})" if hs else
        f" and no header is recorded there (dig-a structure {el.ref} --propose); cite the column by id: head:COLUMN ({', '.join(list(cols)[:8])} …)"))


def parse(base: lib.Ref, st: dict, text: str, name: str | None = None) -> dict:
    """One --cites target, checked, as stored on the event."""
    t = (text or "").strip()
    if not t:
        raise lib.DigaError("an empty --cites target")
    low = t.lower()
    if low.startswith(("fn:", "footnote:")):
        arg = t.split(":", 1)[1].strip()
        arg, _, at = arg.partition("@")
        arg = arg.strip().strip("()").strip()
        if "/" in arg:            # a footnote line by its element row
            ref = _ref_of(base, st, arg)
            el, fst = _target_el(ref)
            if not ref.row or ref.row not in fst["rows"]:
                raise lib.DigaError(f"fn:{arg}: {el.ref} has no line {ref.row!r} (lines: {', '.join(list(fst['rows'])[:10])})")
            line = " ".join((v or "").strip() for v in fst["rows"][ref.row].values() if (v or "").strip())
            hit = next((n for n in page_footnotes(ref.slug, ref.page) if n["ref"] == str(el.ref) and n["row"] == ref.row), None)
            return {"kind": "footnote", "ref": str(el.ref), "row": ref.row, "mark": hit["mark"] if hit else None, "page": ref.page,
                    "text": _short(line)}
        if not re.fullmatch(r"\d{1,2}|[a-z*†‡§]", arg):
            raise lib.DigaError(f"fn:{arg}: a footnote is cited by its mark (fn:1, fn:a, fn:*) or its line (fn:p47/footnotes/r006)")
        pages = None
        if at:
            m = re.fullmatch(r"p?0*(\d+)", at.strip())
            if not m:
                raise lib.DigaError(f"fn:{arg}@{at}: the page is pN")
            pages = (int(m.group(1)),)
        hit = find_footnote(base.slug, base.page, arg, base, name, pages)
        if not hit:
            where = f"p{pages[0]}" if pages else f"p{base.page}, p{base.page + 1} or p{base.page - 1}"
            raise lib.DigaError(f"fn:{arg}: no footnote ({arg}) found on {where}: the footnotes must be an element (named footnotes, fn…, notes) "
                                 f"whose line starts with its mark; or cite the line itself, fn:pN/footnotes/rNNN")
        return {"kind": "footnote", "ref": hit["ref"], "row": hit["row"], "mark": arg, "page": hit["page"], "text": _short(hit["text"])}
    if low.startswith(("head:", "header:")):
        arg = t.split(":", 1)[1].strip()
        want, _, at = arg.rpartition("@") if "@" in arg and re.search(r"@(\w+/)?p?\d|@t\w", arg) else (arg, "", "")
        if at:
            ref = _ref_of(base, st, at)
            el, hst = _target_el(ref)
        else:
            el, hst = Element(lib.Ref(base.slug, base.page, base.element)), st
        if hst["kind"] != "table":
            raise lib.DigaError(f"head:{want}: {el.ref} is a {hst['kind']}, not a table")
        return {**_header_cell(el, hst, want.strip()), "page": el.ref.page}
    ref = _ref_of(base, st, t)
    if not ref.element:
        # a whole page, extracted or not (Mappas c002 pdf 109, 160; Crockett c002): the same figure printed on a page nobody has read
        # yet is evidence too; what it shows there is said in the decision's own words
        n = lib.source(ref.slug).get("pdf_pages")
        if n and not 1 <= ref.page <= n:
            raise lib.DigaError(f"cannot cite p{ref.page}: the book has {n} pdf pages")
        return {"kind": "page", "ref": f"{ref.slug}/p{ref.page}", "page": ref.page, "text": f"pdf page {ref.page}"}
    el, tst = _target_el(ref)
    if el.ref.element and FN_EL.match(el.ref.element) and ref.row:
        return parse(base, st, f"fn:{ref}", name)
    if ref.col:
        if ref.row not in tst["rows"] or ref.col not in {c["id"] for c in tst["columns"]}:
            raise lib.DigaError(f"cannot cite {ref}: no such cell")
        return {"kind": "cell", "ref": str(el.ref), "row": ref.row, "col": ref.col, "page": ref.page,
                "text": _short(tst["rows"][ref.row].get(ref.col), 80)}
    if ref.row:
        if ref.row not in tst["rows"]:
            raise lib.DigaError(f"cannot cite {ref}: {el.ref} has no row {ref.row}")
        return {"kind": "row", "ref": str(el.ref), "row": ref.row, "page": ref.page,
                "text": _short(label_of(tst["columns"], tst["rows"][ref.row], numfmt.of(el.ref.slug, el.ref)), 80)}
    return {"kind": "table", "ref": str(el.ref), "page": ref.page, "text": _short(tst.get("name") or el.ref.element, 80)}


def parse_many(base: lib.Ref, st: dict, texts: list[str] | None) -> list[dict]:
    if not texts:
        return []
    name = st.get("name")
    out = []
    for t in texts:
        c = parse(base, st, t, name)
        if c not in out:
            out.append(c)
    return out


# ---- resolving for the viewer ----------------------------------------------------------------------------------------------------

def resolve(c: dict, cache: dict | None = None) -> dict:
    """A stored citation with its target as it stands now: {kind, ref, row, col, mark, page, text, label, box, missing?}. `box` is in the
    page coordinates of the pinned cells (/api/cells)."""
    from . import pin
    cache = {} if cache is None else cache
    out = {k: c.get(k) for k in ("kind", "ref", "row", "col", "mark", "page", "cols", "levels") if c.get(k) is not None}
    out.setdefault("page", None)
    try:
        ref = lib.Ref.parse(c["ref"])
    except Exception:          # noqa: BLE001
        return {**out, "text": c.get("text"), "label": c.get("text"), "box": None, "missing": True}
    out["page"] = ref.page
    if c.get("kind") == "page":         # a whole page: no box; said whether anything on it is extracted yet
        d = lib.source_dir(ref.slug) / "pages" / f"{ref.page:04d}"
        read = d.exists() and any((x / "events.jsonl").exists() for x in d.iterdir())
        return {**out, "text": c.get("text"), "label": f"pdf page {ref.page}" + ("" if read else " (not extracted yet)"), "box": None}
    key = c["ref"]
    if key not in cache:
        el = Element(ref)
        if not el.exists():
            cache[key] = None
        else:
            st = el.state()
            try:
                side = pin.load(el, st)
            except Exception:      # noqa: BLE001
                side = None
            cache[key] = (el, st, side)
    got = cache[key]
    if got is None:
        return {**out, "text": c.get("text"), "label": c.get("text"), "box": None, "missing": True}
    el, st, side = got
    usable = side if side and not side.get("stale") else None
    k = c.get("kind")
    tname = st.get("name") or el.ref.element
    where = f"p{ref.page}" + ("" if k == "footnote" else f" {tname}")
    if k == "footnote":
        cells = st["rows"].get(c.get("row"))
        text = " ".join((v or "").strip() for v in (cells or {}).values() if (v or "").strip()) if cells else c.get("text")
        out.update(text=_short(text, 400), box=_row_box(side, c.get("row")) if side else None,
                   label=f"footnote ({c['mark']}), p{ref.page}" if c.get("mark") else f"footnote, p{ref.page}",
                   **({"missing": True} if cells is None else {}))
    elif k == "header":
        h = next((h for h in st.get("header") or [] if h["cols"] == c.get("cols") and (not c.get("levels") or h["levels"] == c.get("levels"))), None)
        text = h["text"] if h else c.get("text")
        box = None
        if side:
            hb = [x for x in side.get("header") or [] if x.get("cols") == c.get("cols") and x.get("box")]
            box = hb[0]["box"] if hb else None
            if box is None and c.get("col") and usable:       # the column's own cells give at least its x-range
                cb = [x["box"] for x in usable["cells"] if x["col"] == c["col"] and x.get("how") in ("token", "crop", "agent")]
                box = [min(b[0] for b in cb), min(b[1] for b in cb), max(b[2] for b in cb), max(b[3] for b in cb)] if cb else None
        out.update(text=_short(text, 200), box=box, label=(f"column {c.get('col')} (no printed header recorded), {where}" if c.get("unrecorded") and not h
                                                           else f"heading '{_short(text, 40)}', {where}"))
    elif k == "cell":
        v = (st["rows"].get(c.get("row")) or {}).get(c.get("col"))
        from .timeline import _where
        out.update(text=v, box=_row_box(usable, c["row"], c["col"]) if usable else None,
                   label=f"{_where(st, c.get('row'), c.get('col'), numfmt.of(el.ref.slug, el.ref))} ({where})", **({"missing": True} if v is None else {}))
    elif k == "row":
        cells = st["rows"].get(c.get("row"))
        lab = label_of(st["columns"], cells, numfmt.of(el.ref.slug, el.ref)) if cells else c.get("text")
        out.update(text=_short(lab, 120), box=_row_box(usable, c["row"]) if usable else (st.get("boxes") or {}).get(c.get("row")),
                   label=f"line '{_short(lab, 40)}' ({where})", **({"missing": True} if cells is None else {}))
    else:
        out.update(text=_short(tname, 120), box=pin.hull(usable) if usable else None, label=f"table {_short(tname, 50)}, p{ref.page}")
    return out


def view(cites: list | None, cache: dict | None = None) -> list[dict]:
    return [resolve(c, cache) for c in cites or []]


# ---- footnote marks of a table (R36) ---------------------------------------------------------------------------------------------

def note_keys(el: Element, st: dict | None = None, recs: list | None = None) -> set:
    """R103: the keys the notes of an element print ('1', 'a', '§', '*', '**'…): the notes its marks can lead to, where resolve_mark
    looks (where its notes are recorded to be, its item's notes, this page, the next, the one before; a note scoped to another
    table left out), and the marks an agent recorded a note link for. These decide which letters and symbols printed in its
    labels, cells, header and heading lines are marks (marks.printed): no list of marks is fixed beforehand."""
    from . import printrefs
    recs = printrefs.recorded(el) if recs is None else recs
    out: set = set()
    refs: set = set()
    for rec in recs:
        t = rec.get("target") or {}
        if rec.get("kind") != "note":
            continue
        if rec.get("mark"):
            out.add(printrefs.mark_key(rec["mark"]))
        if t.get("type") == "element" and t.get("ref"):
            refs.add(t["ref"])
    try:
        refs |= set(printrefs.item_notes(el))
    except Exception:          # noqa: BLE001  (no map of items: the pages around it)
        pass
    for ref in refs:
        try:
            r = lib.Ref.parse(ref)
            out |= {n["mark"] for n in page_footnotes(r.slug, r.page) if n["ref"] == ref and n.get("mark")}
        except Exception:          # noqa: BLE001
            continue
    name = (st or {}).get("name")
    for p in (el.ref.page, el.ref.page + 1, el.ref.page - 1):
        if p and p > 0:
            out |= {n["mark"] for n in page_footnotes(el.ref.slug, p) if n.get("mark") and _scope_ok(n, el.ref, name)}
    out.discard(None)
    return out


def table_marks(el: Element, st: dict, keys: dict | None = None) -> dict:
    """Every footnote mark of a table with its footnote: {"cells": {"row|col": [link]}, "header": [{cols, levels, text, marks: [link]}]},
    a link being {mark, ref, row, page, text, box, via} or {mark, missing: True, why?, none?…} (resolve_mark). Cells: keys dig-a set aside, '(1)' in a heading line, '6) 5.4',
    'Kenya 13)' (viewer.footnote_links); header: marks printed in a recorded header cell ('Tot. (1)')."""
    from .viewer import footnote_links
    if st["kind"] != "table":
        return {"cells": {}, "header": []}
    from . import printrefs
    keys = el.keys(st) if keys is None else keys
    recs = printrefs.recorded(el)
    cells = footnote_links(el, st, keys, recs)
    hdr = []
    nk = None
    for h in st.get("header") or []:
        ms = head_marks(h.get("text"))
        if re.search(r"[^\w\s.,]", h.get("text") or ""):
            # R103: a mark in the form the table's notes print it ('SUPERFICIE *)', 'Area a)', 'Tot. §)'), as in running text
            from .marks import printed
            nk = note_keys(el, st, recs) if nk is None else nk
            ms = ms + [t for t in printed(h.get("text"), nk, "text") if t not in ms]
        if not ms:
            continue
        links = [_link(resolve_mark(el, m, st=st, recs=recs)) for m in ms]
        hdr.append({"cols": list(h["cols"]), "levels": list(h["levels"]), "text": h["text"], "marks": links})
    return {"cells": cells, "header": hdr}


def coverage(slug: str) -> dict:
    """R36: per book, the footnote marks of tables (cells and header cells) linked to a footnote (and how: `via`), those recorded to have
    none (`said_none`: not printed, not a mark), and those leading nowhere (`unlinked`)."""
    from .element import all_elements
    n = {"tables": 0, "with_marks": 0, "cell_marks": 0, "cell_linked": 0, "head_marks": 0, "head_linked": 0, "unlinked": [],
         "said_none": 0, "via": {}}
    for el in all_elements(slug):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st["kind"] != "table" or not st["base"] or FN_EL.match(el.ref.element):
            continue
        n["tables"] += 1
        tm = table_marks(el, st)
        any_m = False
        for rc, links in tm["cells"].items():
            for L in links:
                any_m = True
                n["cell_marks"] += 1
                if L.get("none") or L.get("external"):
                    n["said_none"] += 1
                elif L.get("missing"):
                    n["unlinked"].append(f"{el.ref}/{rc.replace('|', '/')} ({L['mark']})")
                else:
                    n["cell_linked"] += 1
                    n["via"][L.get("via")] = n["via"].get(L.get("via"), 0) + 1
        for h in tm["header"]:
            for L in h["marks"]:
                any_m = True
                n["head_marks"] += 1
                if L.get("none") or L.get("external"):
                    n["said_none"] += 1
                elif L.get("missing"):
                    n["unlinked"].append(f"{el.ref} head '{h['text']}' ({L['mark']})")
                else:
                    n["head_linked"] += 1
                    n["via"][L.get("via")] = n["via"].get(L.get("via"), 0) + 1
        n["with_marks"] += any_m
    return n


# ---- backfill: explanations that name a footnote ---------------------------------------------------------------------------------

BACKFILL = "backfill-cites-v1"
# 'footnote 1', 'footnote (1)', 'fn 1', 'note (1)', 'noot 1', 'Tot. (1)'; a letter mark only after a word for a note and a space
# ('note (a)'), never 'person(s)' or 'total(s)'
FN_TEXT = re.compile(r"(?:foot\s*-?\s*notes?|\bfn\.?|\bnoot|\bnote|\bTot\.?|\bTotal|\bTotaal)\s*\(\s*(\d{1,2})\s*\)", re.I)
FN_TEXT2 = re.compile(r"\bfoot\s*-?\s*notes?\s+(\d{1,2})\b|\b(?:foot\s*-?\s*notes?|noot|note)\s+\(([a-z*†])\)", re.I)
# 'footnote key (4)', 'key 2)', "key '3)'", 'mark (1)', 'printed with 5) before the figure', "printed with '*)'"
FN_TEXT3 = re.compile(r"\b(?:(?:foot\s*-?\s*note\s+)?(?:key|mark)|printed\s+with)\s*['‘]?\(?(\d{1,2}|\*)\)", re.I)


NEGATED = re.compile(r"\bno (?:foot\s*-?\s*)?note|prints no|not printed|is not found|geen noot", re.I)


def text_marks(text: str) -> list[str]:
    """Footnote marks an explanation names in words."""
    out = ([m.group(1) for m in FN_TEXT.finditer(text or "")] + [m.group(1) or m.group(2) for m in FN_TEXT2.finditer(text or "")]
           + [m.group(1) for m in FN_TEXT3.finditer(text or "")])
    return list(dict.fromkeys(x.lower() for x in out))


# an explanation resting on the print elsewhere: a footnote, a heading quoted ("the head 'Tot. (1)'"), another table by number.
# Not 'heading rows' or 'heading fragments', nor 'footnote rows/lines moved out' (how a table was typed: tabgencom c219/c259/c263, 21
# adopted disagreements on p79/imp flagged for a citation they do not rest on)
NAMES_PRINT = re.compile(r"foot\s*-?\s*note(?!\s+keys\b)(?!s?\s+(?:rows?|lines?)\s+(?:were\s+|are\s+)?(?:moved|typed|split|taken|put|kept)\b)|\bnoot\b|\b(?:column\s+)?head(?:ing|er)?\s+['‘\"(]|\bTot(?:aal|al)?\.?\s*\(\d|\b(?:table|tabel|tableau)\s+\d", re.I)


def uncited(el: Element, st: dict, evs: list | None = None) -> list[str]:
    """Explanations (a doubt's settlement, decision or note) whose words name a footnote, a heading or another table but cite nothing:
    ['i022', 'n77', …]. For the refresh checklist (R51/R52)."""
    out = []
    for i in st["issues"].values():
        if i.get("cites"):
            continue
        texts = [s.get("note") or "" for s in i.get("settlements") or []] + [i.get("decision") or "", i.get("other_text") or ""]
        if any(NAMES_PRINT.search(t) and not NEGATED.search(t) for t in texts if t):
            out.append(i["id"])
    for nt in st["notes"]:
        if not nt.get("cites") and NAMES_PRINT.search(nt.get("text") or "") and not NEGATED.search(nt.get("text") or ""):
            out.append(f"n{nt['n']}")
    return out


def backfill(slug: str, write: bool = False, by: str = "dig-a cite --backfill") -> dict:
    """Link the explanations written before citations to the footnote they name ('footnote 1', 'Tot. (1)'), where that footnote is found
    for the element's page (this page, next, before) with that mark. Deterministic; one `cite` event per doubt or note (source BACKFILL).
    {"doubts": n, "notes": n, "named": n (explanations naming a mark), "unfound": [...], "linked": [...]}"""
    from .element import all_elements
    res = {"doubts": 0, "notes": 0, "named": 0, "unfound": [], "linked": []}
    for el in all_elements(slug):
        evs = el.events()
        if not any(e["event"] in ("note", "resolve", "decide", "reasons", "resettle") for e in evs):
            continue
        st = el.state(events=evs)
        if not st["base"] or FN_EL.match(el.ref.element):      # a note on the footnotes themselves names its own lines
            continue

        def link(texts, have):
            ms = []
            for t in texts:
                if NEGATED.search(t or ""):
                    continue
                ms += [m for m in text_marks(t) if m not in ms]
            if not ms:
                return None, []
            got, miss = [], []
            for m in ms:
                # strict: a page that prints footnotes of its own is not linked to a neighbour's ("the page prints no footnote (2)")
                own = page_footnotes(el.ref.slug, el.ref.page)
                hit = find_footnote(el.ref.slug, el.ref.page, m, el.ref, st.get("name"), (el.ref.page,) if own else None)
                if hit:
                    c = {"kind": "footnote", "ref": hit["ref"], "row": hit["row"], "mark": m, "page": hit["page"], "text": _short(hit["text"])}
                    if not any(h.get("kind") == "footnote" and h.get("ref") == c["ref"] and h.get("row") == c["row"] for h in have):
                        got.append(c)
                else:
                    miss.append(m)
            return got, miss

        for i in st["issues"].values():
            texts = [s.get("note") or "" for s in i.get("settlements") or []] + [i.get("decision") or "", i.get("other_text") or ""]
            got, miss = link(texts, i.get("cites") or [])
            if got is None:
                continue
            res["named"] += 1
            for m in miss:
                res["unfound"].append(f"{el.ref} {i['id']} ({m})")
            if got:
                res["doubts"] += 1
                res["linked"].append(f"{el.ref} {i['id']} -> " + ", ".join(f"{c['ref']}/{c['row']} ({c['mark']})" for c in got))
                if write:
                    el.cite(got, by, issue=i["id"], source=BACKFILL, auto=True)
        for nt in st["notes"]:
            got, miss = link([nt.get("text") or ""], nt.get("cites") or [])
            if got is None:
                continue
            res["named"] += 1
            for m in miss:
                res["unfound"].append(f"{el.ref} n{nt['n']} ({m})")
            if got:
                res["notes"] += 1
                res["linked"].append(f"{el.ref} n{nt['n']} -> " + ", ".join(f"{c['ref']}/{c['row']} ({c['mark']})" for c in got))
                if write:
                    el.cite(got, by, note=nt["n"], source=BACKFILL, auto=True)
    return res


_YEARS = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?:\s*[-–/]\s*(\d{2,4}))?(?!\d)")


def periods(text) -> list[tuple[int, int]]:
    out = []
    for m in _YEARS.finditer(str(text or "")):
        a, b = int(m[1]), m[2]
        hi = a if not b else int(b) if len(b) == 4 else int(str(a)[:4 - len(b)] + b)
        if hi >= a and hi - a <= 30:
            out.append((a, hi))
        elif not b:
            out.append((a, a))
    return out


def column_periods(st: dict, col: str) -> list[tuple[int, int]]:
    heads = sorted((h for h in st.get("header") or [] if col in (h.get("cols") or [])), key=lambda h: len(h.get("cols") or []))
    for h in heads:
        p = periods(h.get("text"))
        if p:
            return p
    name = next((c.get("name") for c in st.get("columns") or [] if c["id"] == col), None)
    return periods(re.sub(r"_", "-", str(name or ""))) or periods(re.sub(r"_", "-", col))


def _overlap(a: list, b: list) -> bool:
    return any(x0 <= y1 and y0 <= x1 for x0, x1 in a for y0, y1 in b)


def key_periods(el: Element, st: dict | None = None, only: set | None = None) -> list[dict]:
    st = el.state() if st is None else st
    try:
        keys = el.keys(st)
    except Exception:          # noqa: BLE001
        return []
    notes = None
    out, cache = [], {}
    allp = {c["id"]: column_periods(st, c["id"]) for c in st.get("columns") or []}
    for (row, col), key in keys.items():
        if only is not None and (row, col) not in only:
            continue
        cp = allp.get(col) or column_periods(st, col)
        if not cp or row not in st["rows"]:
            continue
        marks, _ = key_marks(str(key or "").replace("^", " "))
        for m in marks:
            if not re.fullmatch(r"\d{1,2}|[a-z]", m):
                continue
            if (m, row) not in cache:
                cache[(m, row)] = resolve_mark(el, m, row, col, st)
            hit = cache[(m, row)]
            if hit.get("missing"):
                continue
            np_ = periods(hit.get("text"))
            if not np_ or _overlap(np_, cp) or max(len(re.sub(r"[^A-Za-zÀ-ÿ]", "", _YEARS.sub("", x)))
                                                    for x in str(hit.get("text") or "").split(" / ")) > 12:
                continue
            other = [k for k, p in allp.items() if k != col and p and set(p) != set(cp) and _overlap(np_, p)]
            if not other:
                continue
            if notes is None:
                notes = list({n["mark"]: n for n in reversed(page_footnotes(el.ref.slug, el.ref.page))
                              if n.get("mark") and not n.get("missing")}.values())[::-1]
            fit = [n for n in notes if n["mark"] != m and periods(n.get("text")) and _overlap(periods(n["text"]), cp)]
            none = [n for n in notes if n["mark"] != m and not periods(n.get("text"))]
            out.append({"row": row, "col": col, "key": key, "mark": m, "text": str(hit.get("text") or "")[:80],
                        "note_years": np_, "column_years": cp, "fits_columns": other,
                        "fit": [(n["mark"], str(n.get("text") or "")[:40]) for n in fit],
                        "no_year": [n["mark"] for n in none]})
    return out


def say_period(p: dict) -> str:
    span = lambda ps: ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in ps)
    alt = ("; notes on the page whose years fall in it: " + ", ".join(f"{m} '{t}'" for m, t in p["fit"])) if p["fit"] else \
        "; no note on the page names years in it"
    return (f"{p['row']}/{p['col']} key {p['key']}: note {p['mark']} ('{p['text']}') names {span(sorted(set(p['note_years'])))}, outside the "
            f"column's {span(p['column_years'])} and within {', '.join(p['fits_columns'][:3])}'s{alt}" + (f"; notes naming no year: {', '.join(p['no_year'])}" if p["no_year"] else ""))
