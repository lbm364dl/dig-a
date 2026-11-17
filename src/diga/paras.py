"""The blocks of a text: its paragraphs, headings and other printed blocks, each made of the element's rows (R72, docs/blocks.md).

Most text in the library was read one row per printed line, so a text element is a stack of lines with nothing above them. A reader
sees blocks: a paragraph, a heading, a running head, a note. This module says which rows make which block, for any text element of
any book, from what dig-a already holds about the page. Nothing is stored and no row is changed: it is derived when asked.

A block is found, in this order of trust:
  reading  the reading itself gives blocks (`read --blocks`): every row is a block with the role the reading gave it;
  layout   the page's layout regions (`dig-a layout`, a layout model's blocks): consecutive rows placed inside the same region are
           one block, with the role the region's label stands for;
  type     where no region holds a row: the print's own typography, as measured when the rows were placed (lines.py): a new block
           starts at a first-line indent, after a line that stops short, at a centred line, or after a gap wider than the leading;
  row      a row with no place on the scan is a block of its own (nothing is known about what it belongs to).
A row placed inside what the layout sees as a table or a picture is never joined into a paragraph (role `line`).

Each block: {id, rows, role, how, label?, region?, box, text}. A block of a blocks reading that is a recorded part of the page (a table,
the notes, some lines of the head) stands where that part's own cells or lines are (`box_how` "part", `boxes` its lines, `box_read` the
reading's box), not where the reading said: the part's record is the place (R78). `text` is the rows joined as running text (a word broken by a hyphen
at a line's end is joined when the next line goes on in lower case); the rows keep the print line by line.
"""
from __future__ import annotations

from . import lib, words

CODE = 1
# what a layout model's label stands for; a label not listed is a paragraph (the label is kept on the block as `label`)
ROLE_OF = {"header": "running-head", "header_image": "running-head", "number": "page-number", "footer": "running-foot",
           "paragraph_title": "heading", "doc_title": "heading", "figure_title": "heading", "footnote": "footnote",
           "display_formula": "display", "formula_number": "display", "aside_text": "aside"}
NOT_TEXT = ("table", "image", "chart", "figure", "picture", "seal")     # regions that hold no running text: a row inside is not grouped by them
INDENT_EM = 0.6            # a first line set in by this much (ems) starts a paragraph
GAP = 1.7                  # … or a gap to the line above wider than this many times the usual step between lines


def _inside(b, r, pad=3.0) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return r[0] - pad <= cx <= r[2] + pad and r[1] - pad <= cy <= r[3] + pad


def _region_of(box, regions) -> dict | None:
    hit = [r for r in regions if _inside(box, r["box"])]
    return min(hit, key=lambda r: (r["box"][2] - r["box"][0]) * (r["box"][3] - r["box"][1])) if hit else None


def _step(boxes: list[list[float]]) -> float | None:
    """The usual step from one line to the next (permille), from the rows that follow each other closely."""
    d = sorted(b[1] - a[1] for a, b in zip(boxes, boxes[1:]) if 0 < b[1] - a[1])
    return d[len(d) // 4] if d else None         # the lower quartile: line steps, not the jumps over a table or between blocks


def same_words(a: str, b: str) -> bool:
    """Whether two texts spell the same words, whatever their punctuation, dashes, spacing or line ends (letters and digits compared:
    a letter or two may differ, as a misread does): a block and the part's lines it names, before the lines' characters are shown for
    the block's ('as follows:-' and 'as follows :—' do; '90' and 'table | 90', 'title_en | Survey …', lines typed with a key, do not)."""
    import difflib
    from .coverage import fold
    fa, fb = fold(a), fold(b)
    return bool(fa) and bool(fb) and abs(len(fa) - len(fb)) <= 2 and difflib.SequenceMatcher(None, fa, fb, autojunk=False).ratio() >= 0.95


def part_disagrees(bl: list[dict]) -> list[dict]:
    """The blocks shown with their part's lines (`text_read` kept) where the two read otherwise in letters or digits, not only in dashes,
    spacing or line ends (Mulhall pdf 665 b019 read '£1,900,000', its part '£1,990,000'): [{block, part, rows, read, part_says,
    read_all, part_all}], `read` and `part_says` the words around the first place they differ. Two readings that disagree: the print says."""
    import difflib
    from .coverage import fold
    out = []
    for b in bl:
        if "text_read" not in b or fold(b["text_read"]) == fold(b["text"]):
            continue
        a, c = b["text_read"].split(), b["text"].split()
        sm = difflib.SequenceMatcher(None, [fold(w) for w in a], [fold(w) for w in c], autojunk=False)
        op = next((o for o in sm.get_opcodes() if o[0] != "equal"), None)
        i0, i1, j0, j1 = (op[1], op[2], op[3], op[4]) if op else (0, len(a), 0, len(c))
        out.append({"block": b["rows"][0], "part": b["part"], "rows": b["part_rows"],
                    "read": " ".join(a[max(0, i0 - 2):i1 + 2]), "part_says": " ".join(c[max(0, j0 - 2):j1 + 2]),
                    "read_all": b["text_read"], "part_all": b["text"]})
    return out


def part_text(ref: str, rows: list[str], lines_apart: bool = False) -> str | None:
    """The lines `rows` of the part `ref` (a text, or a table of one column), joined as running text (`lines_apart`: one line each, as a
    reading that kept them apart, a list with leaders); None when the part is not there, is no such part, or lacks one of the lines."""
    from .element import Element
    try:
        pel = Element(lib.Ref.parse(ref))
        if not pel.exists():
            return None
        pst = pel.state()
    except Exception:          # noqa: BLE001
        return None
    if pst.get("retired") or not (pst["kind"] == "text" or (pst["kind"] == "table" and len(pst["columns"]) == 1)):
        return None
    col = pst["columns"][0]["id"] if pst["columns"] else "text"
    if any(r not in pst["rows"] for r in rows):
        return None
    got = [str(pst["rows"][r].get(col) or "").strip() for r in rows]
    return "\n".join(got) if lines_apart else join(got)


def join(texts: list[str]) -> str:
    out = ""
    for t in texts:
        t = (t or "").strip()
        if not t:
            continue
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and t[0].islower():
            out = out[:-1] + t                   # a word broken at the line's end
        else:
            out = f"{out} {t}" if out else t
    return out


def by_type(rows: list[str], boxes: dict, types: dict) -> list[list[str]]:
    """Rows grouped by the print's typography alone: [[row, …], …]."""
    placed = [boxes[r] for r in rows if boxes.get(r)]
    step = _step(placed)
    groups: list[list[str]] = []
    prev = None
    for r in rows:
        b, t = boxes.get(r), types.get(r) or {}
        new = not groups
        if not new and b and prev:
            pb, pt = boxes.get(prev), types.get(prev) or {}
            if t.get("align") == "centred" or pt.get("align") == "centred":
                new = True                       # a centred line stands alone (a heading), and so does what follows it
            elif (t.get("indent_em") or 0) >= INDENT_EM:
                new = True
            elif pt.get("align") == "left":      # the line above stops short of the measure: its paragraph ended
                new = True
            elif pb and step and b[1] - pb[1] > GAP * step:
                new = True
        elif not new and (not b or not boxes.get(prev)):
            new = True
        if new:
            groups.append([r])
        else:
            groups[-1].append(r)
        prev = r
    return groups


def blocks(el, st: dict, placed: dict | None = None, regions: list[dict] | None = None) -> list[dict]:
    """The element's blocks in reading order (docstring above). `placed`: lines.view(el, st); `regions`: the page's layout regions."""
    from . import lines
    if st["kind"] != "text" and not (st["kind"] == "table" and len(st["columns"]) == 1):
        return []
    col = st["columns"][0]["id"] if st["columns"] else "text"
    rows = list(st["rows"])
    text = {r: str(st["rows"][r].get(col) or "") for r in rows}
    placed = lines.view(el, st) if placed is None else placed
    pb = placed.get("blocks") or {}
    boxes = {r: (pb.get(r) or {}).get("box") or (st.get("boxes") or {}).get(r) for r in rows}
    types = {r: (pb.get(r) or {}).get("type") or {} for r in rows}
    out: list[dict] = []

    def add(rs, role, how, **kw):
        bs = [boxes[r] for r in rs if boxes.get(r)]
        out.append({"id": f"g{len(out) + 1:03d}", "rows": rs, "role": role, "how": how, **kw,
                    "box": [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)] if bs else None,
                    "text": join([text[r] for r in rs])})

    base = {}
    try:
        base = el.reading(st["base"]) if st.get("base") else {}
    except Exception:          # noqa: BLE001
        pass
    from .blocks import is_blocks_reading
    if is_blocks_reading(base):                                  # the reading's rows are blocks already
        extra = {r["id"]: r for r in base.get("rows") or []}
        said = st.get("struct") or {}        # what an agent said of a block stands over what the reading gave
        for r in rows:
            x = {**(extra.get(r) or {}), **said.get(r, {})}
            if "path" in said.get(r, {}):
                x["path"] = [{"label": g, "box": None} if isinstance(g, str) else g for g in said[r]["path"]]
                x.pop("column", None)
            add([r], ((st["roles"].get(r) or {}).get("role") or x.get("role") or ("table" if x.get("part") else "paragraph")), "reading",
                **({"path": x["path"]} if x.get("path") else {"path": [{"label": f"column {x['column']}", "box": None}]} if x.get("column") else {}),
                **({"part": x["part"]} if x.get("part") else {}), **({"part_rows": x["part_rows"]} if x.get("part") and x.get("part_rows") else {}))
        from .blocks import part_boxes, _hull
        for b in out:           # a block that is a recorded part stands where the part's own cells or lines are, not where the reading said
            if b.get("part"):
                bs = part_boxes(b["part"], b.get("part_rows"))
                if bs:
                    b.update(box_read=b["box"], box=_hull(bs), boxes=bs, box_how="part")
        for b in out:           # R81: a block that is some lines of a part read line by line, and spells what they spell, is written with
            if b.get("part") and b.get("part_rows") and b["text"].strip() not in ("", "▦"):      # the lines' own characters (the record)
                got = part_text(b["part"], b["part_rows"], lines_apart=len(b["part_rows"]) > 1 and "\n" in b["text"])
                if got is not None and got != b["text"] and same_words(got, b["text"]):
                    b.update(text_read=b["text"], text=got)
        return out
    regions = words.regions(el.ref.slug, el.ref.page) if regions is None else regions
    reg = {r: (_region_of(boxes[r], regions) if boxes.get(r) else None) for r in rows}
    held = {r for r, g in reg.items() if g is not None and str(g.get("label")) in NOT_TEXT}     # printed inside a table or a picture
    reg = {r: (None if r in held else g) for r, g in reg.items()}
    run: list[str] = []         # consecutive rows with no region: grouped by type when the run ends

    def flush():
        for g in by_type(run, boxes, types) if run else ():
            if not boxes.get(g[0]):
                add(g, "paragraph", "row")
            else:
                t = types.get(g[0]) or {}
                add(g, "heading" if len(g) == 1 and t.get("align") == "centred" else "paragraph", "type")
        run.clear()
    cur = None
    for r in rows:
        g = reg[r]
        if r in held:               # a line of a table or a picture: never joined into a paragraph of running text
            flush()
            cur = None
            add([r], "line", "layout", label="table")
            continue
        if g is None:
            run.append(r)
            cur = None
            continue
        flush()
        if cur is not None and cur == g["n"] and out and out[-1].get("region") == cur:
            last = out.pop()
            add(last["rows"] + [r], last["role"], "layout", label=last["label"], region=cur)
        else:
            add([r], ROLE_OF.get(str(g.get("label")), "paragraph"), "layout", label=str(g.get("label")), region=g["n"])
        cur = g["n"]
    flush()
    for i, b in enumerate(out):
        b["id"] = f"g{i + 1:03d}"
    return out


def counts(bl: list[dict]) -> dict:
    n: dict = {}
    for b in bl:
        n[b["role"]] = n.get(b["role"], 0) + 1
    return n


def agreement(el, st: dict, placed: dict | None = None) -> dict | None:
    """How far the two independent groupings agree on this element: the layout model's regions against the print's typography.
    {rows, boundaries_layout, boundaries_type, both, only_layout, only_type}; None when the page has no layout or the rows no place."""
    from . import lines
    placed = lines.view(el, st) if placed is None else placed
    bl = blocks(el, st, placed)
    if not bl or not any(b["how"] == "layout" for b in bl):
        return None
    rows = list(st["rows"])
    pb = placed.get("blocks") or {}
    boxes = {r: (pb.get(r) or {}).get("box") for r in rows}
    types = {r: (pb.get(r) or {}).get("type") or {} for r in rows}
    lay = {b["rows"][0] for b in bl[1:]}
    typ = {g[0] for g in by_type(rows, boxes, types)[1:]}
    return {"rows": len(rows), "boundaries_layout": len(lay), "boundaries_type": len(typ), "both": len(lay & typ),
            "only_layout": len(lay - typ), "only_type": len(typ - lay)}


# ---- lines the print sets apart inside a block the build calls one paragraph (R78) ----------------------------------------------

RUNNING = ("paragraph", "list-item", "other", "example", "answer", "aside")     # roles of running text (a heading or note is not asked)


def _block_lines(el, st: dict, b: dict, cache: dict) -> list[tuple[str, list[float], str]]:
    """[(row, box, text)] of the printed lines a block of the page's build holds, as placed: its own lines, or the lines of the text
    part (or of the part's rows) it is."""
    from . import lines, pin
    from .element import Element
    if b.get("part"):
        ref = b["part"]
        if ref not in cache:
            cache[ref] = None
            try:
                pel = Element(lib.Ref.parse(ref))
                if pel.exists():
                    pst = pel.state()
                    if pst["kind"] == "text" or (pst["kind"] == "table" and pin.text_like(pel, pst)):
                        cache[ref] = (pst, lines.view(pel, pst).get("lines") or {})
            except Exception:          # noqa: BLE001
                cache[ref] = None
        if not cache[ref]:
            return []
        pst, lv = cache[ref]
        rows = b.get("part_rows") or list(pst["rows"])
    else:
        key = ("own", str(el.ref))
        if key not in cache:
            cache[key] = lines.view(el, st).get("lines") or {}
        lv, rows = cache[key], b["rows"]
    return [(r, L["box"], str(L.get("text") or "")) for r in rows for L in lv.get(r) or [] if L.get("box")]


def set_apart(ls: list) -> list[tuple[str, str]]:
    """Of a block's printed lines, those the print sets apart: a line centred in the block's measure, well short of it and well in from
    its left edge, in a block of three lines or more with at least one line of full measure (a heading or a displayed line set in the
    middle of running text). The measure is the lines' hull, but a left edge far out to the left of every other line (more than 15% of
    the measure) is a line placed off and is left out (Mulhall pdf 648: a line placed half a column to the left made a paragraph's short
    last line look centred)."""
    if len(ls) < 3:
        return []
    lefts = sorted(b[0] for _, b, _ in ls)
    x1 = max(b[2] for _, b, _ in ls)
    x0 = lefts[1] if lefts[1] - lefts[0] > 0.15 * (x1 - lefts[0]) else lefts[0]
    W = x1 - x0
    if W <= 0 or not any(b[2] - b[0] >= 0.9 * W for _, b, _ in ls):
        return []
    return [(r, t) for r, b, t in ls if "|" not in t and sum(ch.isalnum() for ch in t) >= 2 and b[2] - b[0] < 0.7 * W and abs((b[0] + b[2]) / 2 - (x0 + x1) / 2) < 0.04 * W
            and b[0] - x0 > 0.08 * W]


def lines_set_apart(el, st: dict, bl: list[dict] | None = None) -> list[dict]:
    """[{block, part, row, text}]: lines the print sets apart (set_apart) inside a block of running text of the page's build. A fact for
    the agent: a heading or a displayed line the build swallowed into a paragraph, or a line placed off its print."""
    bl = blocks(el, st) if bl is None else bl
    cache: dict = {}
    out = []
    for b in bl:
        if b.get("role") not in RUNNING:
            continue
        try:
            got = set_apart(_block_lines(el, st, b, cache))
        except Exception:          # noqa: BLE001  (a block whose lines cannot be placed says nothing)
            continue
        for r, t in got:
            out.append({"block": b["rows"][0], "part": b.get("part"), "row": r, "text": t})
    return out
