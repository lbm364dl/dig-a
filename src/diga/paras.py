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

Each block: {id, rows, role, how, label?, region?, box, text}. `text` is the rows joined as running text (a word broken by a hyphen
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
